# L3
# Input: Haneoka HTTPS URL, response cap, total timeout and optional resource-read credential.
# Output: public_get bytes/headers; public_response status/bytes/headers, or ChartDataError.
# Pos: Data / Sources Haneoka public HTTP facility; see ../L2-2.md.
# Effects/Dependencies: Scoped connections; HTTPS only, no redirects; only public requests may use a proxy.
"""Same-origin transport for public requests and authenticated resource reads."""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, contextmanager
import os
import re
from threading import local
from urllib.parse import urlsplit

from ..errors import ChartDataError

ORIGIN = "https://haneoka.org"
_connections = local()


@contextmanager
def public_http_scope():
    """Reuse connections within one synchronous operation, isolated per thread.

    Nested callers share the outer scope. Sessions/loops are created lazily and
    always closed here, including failed reads; no process-lifetime HTTP worker.
    """
    if getattr(_connections, 'scope', None) is not None:
        yield
        return
    state = _connections.scope = {'loop': None, 'stack': None, 'session': None}
    try:
        yield
    finally:
        try:
            if state['loop'] is not None:
                try:
                    state['loop'].run_until_complete(state['stack'].aclose())
                    state['loop'].run_until_complete(state['loop'].shutdown_asyncgens())
                finally:
                    state['loop'].close()
        finally:
            del _connections.scope


def public_proxy_options():
    """Opt-in route for public downloads; never consume ambient proxy credentials."""
    value = os.environ.get('OURNOTES_PUBLIC_HTTP_PROXY', '').strip()
    if not value:
        return {}
    try:
        parts = urlsplit(value)
        valid = (parts.scheme in ('http', 'https') and parts.hostname and parts.port != 0
                 and parts.username is None and parts.password is None
                 and parts.path in ('', '/') and not parts.query and not parts.fragment
                 and not any(ch.isspace() for ch in value))
    except ValueError:
        valid = False
    if not valid:
        raise ChartDataError('Invalid public HTTP proxy configuration')
    return {'proxy': value}


def public_get(url, limit, timeout, *, retry_http_500=False):
    status, body, headers = public_response(url, limit, timeout, retry_http_500=retry_http_500)
    if status != 200:
        raise ChartDataError(f"Haneoka HTTP {status}")
    return body, headers


def public_response(url, limit, timeout, *, header_retry=True, error_body=False, retry_http_500=False,
                    if_none_match=None):
    """Bounded anonymous response, including pending and rate-limit status."""
    return _response(url, limit, timeout, header_retry=header_retry, error_body=error_body,
                     retry_http_500=retry_http_500, if_none_match=if_none_match)


def authorized_get(url, limit, timeout, token, *, header_retry=False, retry_http_500=False):
    """Send the resource credential directly to the validated Haneoka origin."""
    if not re.fullmatch(r"hnk_[A-Za-z0-9_-]{43}", token):
        raise ChartDataError("Invalid Haneoka resource credential")
    status, body, headers = _response(url, limit, timeout, header_retry=header_retry, error_body=False,
                                      retry_http_500=retry_http_500, token=token)
    if status != 200:
        raise ChartDataError(f"Haneoka resource HTTP {status}")
    return body, headers


def _response(url, limit, timeout, *, header_retry, error_body, retry_http_500, token=None,
              if_none_match=None):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "haneoka.org" or parts.fragment:
        raise ChartDataError("Invalid Haneoka URL")

    request_headers = {"User-Agent": "Taki-chart/1", "Accept-Encoding": "gzip"}
    if token is not None:
        request_headers["Authorization"] = "Bearer " + token
    elif if_none_match is not None:
        if not re.fullmatch(r'"[0-9a-f]{32}"', if_none_match):
            raise ChartDataError("Invalid public artwork validator")
        request_headers["If-None-Match"] = if_none_match

    async def read():
        import aiohttp
        async def request():
            state = _connections.scope
            if state['session'] is None:
                state['session'] = await state['stack'].enter_async_context(aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=timeout), trust_env=False,
                    cookie_jar=aiohttp.DummyCookieJar()))
            session = state['session']
            for attempt in range(2 if header_retry or retry_http_500 else 1):
                received_headers = False
                try:
                    async with AsyncExitStack() as stack:
                        # Reserve half the total budget for one new connection.
                        response = await asyncio.wait_for(stack.enter_async_context(session.get(
                            url, allow_redirects=False,
                            timeout=aiohttp.ClientTimeout(total=timeout),
                            headers=request_headers,
                            **(public_proxy_options() if token is None else {}),
                        )), timeout / 2 if header_retry and attempt == 0 else None)
                        received_headers = True
                        if retry_http_500 and attempt == 0 and response.status == 500:
                            # Give a transient upstream failure one retry under the same deadline.
                            response.release()
                            await asyncio.sleep(0.25)
                            continue
                        if response.status != 200 and not error_body:
                            # Existing public_get rejects these at headers; public
                            # queries need status/Retry-After, never an error body.
                            return response.status, b'', {
                                key.lower(): value for key, value in response.headers.items()}
                        chunks, size = [], 0
                        async for chunk in response.content.iter_chunked(65536):
                            size += len(chunk)
                            if size > (min(limit, 65536) if response.status != 200 else limit):
                                raise ChartDataError("Haneoka response is too large")
                            chunks.append(chunk)
                        return response.status, b"".join(chunks), {
                            key.lower(): value for key, value in response.headers.items()}
                except (aiohttp.ClientConnectionError, asyncio.TimeoutError, ConnectionResetError) as exc:
                    if not header_retry or attempt or received_headers or isinstance(exc, aiohttp.ClientSSLError):
                        raise
        try:
            # Both attempts, response bodies and cleanup share the caller's deadline.
            return await asyncio.wait_for(request(), timeout)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            raise ChartDataError("Haneoka request failed") from exc

    with public_http_scope():
        state = _connections.scope
        if state['loop'] is None:
            state['loop'], state['stack'] = asyncio.new_event_loop(), AsyncExitStack()
        return state['loop'].run_until_complete(read())


def response_failure(status, body, headers):
    """Records APIs may return pending at 404/503; only explicit absence is final."""
    from ..json_validation import decode_json
    import re
    kind, retry = None, None
    try:
        value = decode_json(body) if body else {}
        error = value.get('error') if isinstance(value, dict) else None
        if isinstance(error, dict):
            kind = error.get('kind') if isinstance(error.get('kind'), str) else None
            retry = error.get('retryAfter')
    except (ValueError, UnicodeError, RecursionError):
        pass  # Malformed error bodies retain HTTP failure, never become success.
    if type(retry) is not int or not 0 <= retry <= 86400:
        retry = None
    header = headers.get('retry-after', '')
    if isinstance(header, str) and re.fullmatch(r'[0-9]{1,5}', header):
        retry = min(int(header), 86400)
    code = ('rate_limited' if status == 429 else 'pending' if status == 202 else
            kind if kind in {'pending', 'rate_limited', 'not_found'} else 'data_unavailable')
    return code, retry
