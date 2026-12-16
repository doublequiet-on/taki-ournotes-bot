"""Shared facilities preserve transport caps, identities and adapter permissions."""
from __future__ import annotations

import asyncio
import copy
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import threading
import time
import unittest
from unittest.mock import patch

import aiohttp

from ournotes_bot.sources.errors import ChartDataError
from ournotes_bot.sources.chart_data import ChartDataError as ExistingChartDataError
from ournotes_bot.sources.json_validation import decode_json
from ournotes_bot.sources.haneoka import chart_data, catalog, identity, transport
from ournotes_bot.sources.haneoka.chart_paths import ASSET_PREFIX, chart_asset_url
from ournotes_bot.sources.haneoka.event_cutoffs import decode_current
from ournotes_bot.sources.moenotes_events import SourceError


def release(server="jp"):
    return dict(schema="haneoka-resource-release-identity-v1", server=server,
                releaseId="r-0123456789abcdef0123", sourceId="synthetic-source.1")


class NoticeContractTests(unittest.TestCase):
    def notice(self):
        return dict(server='jp',available=True,fetchedAt='2026-10-25T08:00:00Z',actualSourceLocale='ja',
                    id=71,title='合成公告',startAt=100,endAt=200,updatedAt=0,
                    html='<head>hidden</head><p>正文 &amp; 说明</p><script>secret()</script><img src="https://evil.invalid/track">')

    def reader(self, value):
        import json
        from datetime import datetime
        from ournotes_bot.sources.haneoka.notices import Notices
        self.calls=[]
        def fetch(url,limit,timeout):
            self.calls.append((url,limit,timeout))
            return json.dumps(value).encode(),{'x-haneoka-announcement-fetched-at':value.get('fetchedAt')}
        return Notices(fetch=fetch,clock=lambda:datetime.fromisoformat('2026-10-25T09:00:00+00:00').timestamp())

    def test_notice_html_is_text_and_images_never_fetched(self):
        result=self.reader(self.notice()).read('jp',time.monotonic()+5,71)
        self.assertEqual(result['rows'][0]['text'],'正文 & 说明')
        self.assertTrue(result['rows'][0]['images_not_read']);self.assertEqual(len(self.calls),1)
        self.assertTrue(self.calls[0][0].startswith('https://haneoka.org/api/v1/announcements/71?'))
        self.assertLessEqual(self.calls[0][2],5)

    def test_notice_identity_unavailable_stale_and_language_fail_closed(self):
        for change in (dict(server='intl'),dict(available=False),dict(id=72),dict(actualSourceLocale='en'),
                       dict(fetchedAt='2026-10-23T08:00:00Z'),dict(fetchedAt='2026-10-25T12:00:00Z'),
                       dict(startAt=200,endAt=100),dict(id=True),dict(html=None)):
            with self.subTest(change=change),self.assertRaises((ChartDataError,ValueError)):
                self.reader({**self.notice(),**change}).read('jp',time.monotonic()+5,71)

    def test_notice_budget_expiry_and_truncation_are_explicit(self):
        reader=self.reader(self.notice())
        with self.assertRaises(ChartDataError):reader.read('jp',time.monotonic()-1,71)
        self.assertEqual(self.calls,[])
        value=self.notice();value['html']='<p>'+'长'*2600+'</p>'
        row=self.reader(value).read('jp',time.monotonic()+5,71)['rows'][0]
        self.assertEqual(len(row['text']),2400);self.assertTrue(row['text_truncated'])

    def test_notice_duplicate_and_foreign_header_rejected(self):
        value=self.notice();value['announcements']=[dict(value),dict(value)]
        with self.assertRaises(ChartDataError):self.reader(value).read('jp',time.monotonic()+5)
        from ournotes_bot.sources.haneoka.notices import Notices
        import json
        reader=Notices(fetch=lambda *args:(json.dumps(self.notice()).encode(),{}))
        with self.assertRaises(ChartDataError):reader.read('jp',time.monotonic()+5,71)

    def test_catalog_probe_checks_both_releases_and_deadline(self):
        import json
        from ournotes_bot.sources.haneoka.notices import verify_catalog
        calls=[]
        def fetch(url,limit,timeout):
            server='jp' if '/jp/' in url else 'intl';ident=release(server)
            calls.append((server,timeout))
            return json.dumps(ident).encode(),{'x-haneoka-release-id':ident['releaseId'],
                                              'x-haneoka-source-id':ident['sourceId']}
        metadata=dict(data_version=release()['releaseId'],text_version=release()['releaseId'])
        verify_catalog(metadata,time.monotonic()+5,fetch)
        self.assertEqual([row[0] for row in calls],['jp','intl'])
        self.assertTrue(all(0<row[1]<=5 for row in calls))
        with self.assertRaises(ChartDataError):
            verify_catalog({**metadata,'text_version':'different'},time.monotonic()+5,fetch)
        size=len(calls)
        with self.assertRaises(ChartDataError):verify_catalog(metadata,time.monotonic()-1,fetch)
        self.assertEqual(len(calls),size)


class Response:
    status = 200
    headers = {"X-Haneoka-Release-Id": release()["releaseId"]}
    chunks = (b"12", b"34")

    async def __aenter__(self): return self
    async def __aexit__(self, *args): return False
    def release(self): pass
    @property
    def content(self): return self
    async def iter_chunked(self, size):
        for chunk in self.chunks:
            yield chunk


class Session(Response):
    def get(self, url, **kwargs):
        self.url, self.options = url, kwargs
        return self


class HaneokaFacilityTests(unittest.TestCase):
    def test_direct_chart_routes_keep_server_and_release_on_connection_fallback(self):
        version = "?release=r-" + "a" * 20
        for server in ("jp", "intl"):
            base = f"/api/v1/servers/{server}/"
            assets = f"/assets/{server}/Assets/AddressableResources/"
            for path in (base + "release?projection=identity", base + "songs/100121" + version,
                         assets + "Live/MusicScore/0121/0121_03.bytes" + version,
                         assets + "Image/Jacket/jkt_002_100121.png" + version):
                session = Session()
                with self.subTest(path=path), patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": ""}), \
                        patch("aiohttp.ClientSession", return_value=session), \
                        patch.object(session, "get", side_effect=[ConnectionResetError(), session]) as get:
                    raw, _ = transport.public_get(transport.ORIGIN + path, 4, 2)
                    self.assertEqual(raw, b"1234")
                    self.assertEqual([c.args[0] for c in get.call_args_list],
                                     ["https://haneoka.com" + path, transport.ORIGIN + path])
                    for call in get.call_args_list:
                        self.assertFalse(call.kwargs["allow_redirects"])
                        self.assertNotIn("Authorization", call.kwargs["headers"])
                        self.assertNotIn("proxy", call.kwargs)

    def test_direct_route_is_limited_to_public_reads_and_preserves_image_validator(self):
        session = Session()
        tag = '"' + "a" * 32 + '"'
        url = transport.ORIGIN + "/assets/intl/Assets/AddressableResources/Image/Jacket/jkt.png?release=r-" + "a" * 20
        token = "hnk_" + "x" * 43
        with patch("aiohttp.ClientSession", return_value=session), transport.public_http_scope(), \
                patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": ""}):
            transport.public_response(url, 4, 2, header_retry=False)
            self.assertEqual(session.url, url)
            transport.authorized_get(url, 4, 2, token, header_retry=True)
            self.assertEqual(session.url, url)
            self.assertEqual(session.options["headers"]["Authorization"], "Bearer " + token)
            with patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": "http://localhost:1234"}):
                transport.public_get(url, 4, 2)
                self.assertEqual(session.url, url)
                self.assertEqual(session.options["proxy"], "http://localhost:1234")
            for other in (url.split("?")[0], url + "&other=1", url.replace("/intl/", "/tw/"),
                          url.replace("Image/Jacket/jkt", "MemberCard/1/member_full"),
                          transport.ORIGIN + "/api/v1/servers/jp/release",
                          transport.ORIGIN + "/api/v1/game/records/jp/events/current"):
                transport.public_get(other, 4, 2)
                self.assertEqual(session.url, other)
            session.status = 304
            session.headers = {"ETag": tag}
            with patch.object(session, "get", side_effect=[asyncio.TimeoutError(), session]) as get:
                self.assertEqual(transport.public_response(url, 4, 2, if_none_match=tag), (304, b"", {"etag": tag}))
                self.assertEqual([c.args[0] for c in get.call_args_list], [url.replace(".org/", ".com/"), url])
                for call in get.call_args_list:
                    self.assertEqual(call.kwargs["headers"]["If-None-Match"], tag)
                    self.assertNotIn("Authorization", call.kwargs["headers"])

    def test_stalled_public_download_discards_partial_data_and_still_has_only_one_retry(self):
        class Stalled(Response):
            async def iter_chunked(self, size):
                yield b"ab"
                raise asyncio.TimeoutError()

        url = transport.ORIGIN + ASSET_PREFIX + "0001/0001_03.bytes?release=r-" + "a" * 20
        session = Session()
        with patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": ""}), \
                patch("aiohttp.ClientSession", return_value=session):
            with patch.object(session, "get", side_effect=[Stalled(), session]) as get:
                self.assertEqual(transport.public_get(url, 4, 12)[0], b"1234")
                first, second = get.call_args_list
                self.assertEqual(first.args[0], url.replace(".org/", ".com/"))
                self.assertEqual(first.kwargs["timeout"].total, 6)
                self.assertEqual(second.args[0], url)
            with patch.object(session, "get", return_value=Stalled()) as get:
                with self.assertRaises(ChartDataError):
                    transport.public_get(url, 4, 12)
                self.assertEqual(get.call_count, 2)

    def test_public_chart_route_does_not_retry_rejections_or_tls_failures(self):
        url = transport.ORIGIN + "/api/v1/servers/jp/release?projection=identity"
        session = Session()
        with patch("aiohttp.ClientSession", return_value=session), \
                patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": ""}):
            for status in (301, 401, 403, 404, 429, 500, 503):
                session.status = status
                with self.subTest(status=status), patch.object(session, "get", return_value=session) as get:
                    with self.assertRaisesRegex(ChartDataError, f"HTTP {status}"):
                        transport.public_get(url, 4, 2)
                    get.assert_called_once()
            session.status = 500
            with patch.object(session, "get", side_effect=[session, Response()]) as get:
                self.assertEqual(transport.public_get(url, 4, 2, retry_http_500=True)[0], b"1234")
                self.assertEqual([c.args[0] for c in get.call_args_list], [url.replace(".org/", ".com/"), url])
            with patch.object(session, "get", side_effect=aiohttp.ClientSSLError(None, OSError("TLS"))) as get:
                with self.assertRaises(ChartDataError):
                    transport.public_get(url, 4, 2)
                get.assert_called_once()

    def test_public_image_condition_is_request_local_and_304_has_no_body(self):
        session = Session()
        session.status = 304
        tag = '"' + 'a' * 32 + '"'
        session.headers = {'ETag': tag}
        url = transport.ORIGIN + '/assets/jp/fixture'
        with patch('aiohttp.ClientSession', return_value=session), transport.public_http_scope():
            self.assertEqual(transport.public_response(url, 100, 2, if_none_match=tag),
                             (304, b'', {'etag': tag}))
            self.assertEqual(session.options['headers']['If-None-Match'], tag)
            self.assertNotIn('Authorization', session.options['headers'])
            session.status = 200
            transport.public_get(url, 100, 2)
            self.assertNotIn('If-None-Match', session.options['headers'])
            transport.authorized_get(url, 100, 2, 'hnk_' + 'x' * 43)
            self.assertNotIn('If-None-Match', session.options['headers'])
            with self.assertRaises(ChartDataError):
                transport.public_response(url, 100, 2, if_none_match='*')

    def test_haneoka_credential_bypasses_proxy_and_never_reaches_other_origins(self):
        import os

        token = "hnk_" + "x" * 43
        session = Session()
        with patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": "http://proxy.example:3128"}), \
             patch("aiohttp.ClientSession", return_value=session) as opened:
            transport.authorized_get(transport.ORIGIN + "/api/v1/content-visibility", 100, 2, token)
            self.assertEqual(session.options["headers"]["Authorization"], "Bearer " + token)
            self.assertNotIn("proxy", session.options)
            self.assertFalse(session.options["allow_redirects"])
            with self.assertRaises(ChartDataError):
                transport.authorized_get("https://outside.example/cards", 100, 2, token)
            opened.assert_called_once()
            transport.public_get(transport.ORIGIN + "/api/v1/servers/jp/cards", 100, 2)
            self.assertNotIn("Authorization", session.options["headers"])
            self.assertEqual(session.options["proxy"], "http://proxy.example:3128")

    def test_authorized_catalog_retries_a_connection_reset_but_not_a_401(self):
        from ournotes_bot.sources.haneoka.catalog_access import CatalogAccess

        token = "hnk_" + "x" * 43
        fetch = CatalogAccess((1, "admin", b""), token).fetcher()
        url = transport.ORIGIN + "/api/v1/servers/jp/cards"
        session = Session()
        with patch("aiohttp.ClientSession", return_value=session), \
             patch.object(session, "get", side_effect=[ConnectionResetError(), session]) as get:
            fetch(url, 100, 2)
            self.assertEqual(get.call_count, 2)
            for call in get.call_args_list:
                self.assertEqual(call.args, (url,))
                self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer " + token)
                self.assertFalse(call.kwargs["allow_redirects"])
                self.assertNotIn("proxy", call.kwargs)

        session.status = 401
        with patch("aiohttp.ClientSession", return_value=session), \
             patch.object(session, "get", return_value=session) as get:
            with self.assertRaisesRegex(ChartDataError, "Haneoka resource HTTP 401"):
                fetch(url, 100, 2)
            get.assert_called_once()

    def test_catalog_retries_http_500_once_for_each_view(self):
        from ournotes_bot.sources.haneoka.catalog import CatalogRepository
        from ournotes_bot.sources.haneoka.catalog_access import CatalogAccess

        fetchers = (CatalogRepository(Path("unused.json")).fetch,
                    CatalogAccess((1, "admin", b""), "hnk_" + "x" * 43).fetcher())
        url = transport.ORIGIN + "/api/v1/servers/jp/cards"
        failed = Response()
        failed.status = 500
        for fetch in fetchers:
            with self.subTest(fetch=fetch.func.__name__):
                session = Session()
                with patch("aiohttp.ClientSession", return_value=session), \
                     patch.object(session, "get", side_effect=[failed, Response()]) as get:
                    fetch(url, 100, 2)
                    self.assertEqual(get.call_count, 2)
                with patch("aiohttp.ClientSession", return_value=session), \
                     patch.object(session, "get", return_value=failed) as get:
                    with self.assertRaisesRegex(ChartDataError, "HTTP 500"):
                        fetch(url, 100, 2)
                    self.assertEqual(get.call_count, 2)

    def test_records_error_body_is_bounded_and_legacy_get_still_rejects(self):
        response = Session()
        response.status = 503
        response.chunks = (b'{"error":{"kind":"pending","retryAfter":3}}',)
        with patch('aiohttp.ClientSession', return_value=response):
            status, body, headers = transport.public_response(transport.ORIGIN + '/test', 100000, 2, error_body=True)
        self.assertEqual(transport.response_failure(status, body, headers), ('pending', 3))
        with patch('aiohttp.ClientSession', return_value=response), self.assertRaises(ChartDataError):
            transport.public_get(transport.ORIGIN + '/test', 100000, 2)
        for status, message, expected in ((404, b'{"error":{"kind":"pending"}}', "pending"),
                                          (404, b'{"error":{"kind":"not_found"}}', "not_found"),
                                          (404, b"unknown", "data_unavailable")):
            response.status = status
            response.chunks = (message.ljust(65536, b" "),)
            with self.subTest(status=status, expected=expected), patch("aiohttp.ClientSession", return_value=response):
                status, body, headers = transport.public_response(transport.ORIGIN + "/test", 100000, 2, error_body=True)
                self.assertEqual(len(body), 65536)
                self.assertEqual(transport.response_failure(status, body, headers)[0], expected)
        response.chunks = (b'x' * 65537,)
        with patch('aiohttp.ClientSession', return_value=response), self.assertRaisesRegex(ChartDataError, 'too large'):
            transport.public_response(transport.ORIGIN + '/test', 100000, 2, error_body=True)

    def test_scoped_connections_reuse_tcp_and_close_after_success_or_failure(self):
        clients, cookies, sessions = [], [], []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def do_GET(self):
                clients.append(self.client_address)
                cookies.append(self.headers.get('Cookie'))
                self.send_response(200)
                self.send_header('Content-Length', '2')
                self.send_header('Set-Cookie', 'unexpected=value')
                self.end_headers()
                self.wfile.write(b'ok')
            def log_message(self, *args): pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        real_session = aiohttp.ClientSession
        def local_session(**kwargs):
            session = real_session(**kwargs)
            sessions.append(session)
            real_get = session.get
            session.get = lambda url, **options: real_get(
                f'http://127.0.0.1:{server.server_port}/', **options)
            return session
        try:
            with patch.dict(os.environ, {'OURNOTES_PUBLIC_HTTP_PROXY': ''}), \
                    patch('aiohttp.ClientSession', side_effect=local_session):
                with transport.public_http_scope():
                    transport.public_get(transport.ORIGIN + '/test', 2, 1)
                    with transport.public_http_scope():
                        transport.public_get(transport.ORIGIN + '/test', 2, .5)
                    self.assertFalse(sessions[0].closed)
                self.assertTrue(sessions[0].closed)
                self.assertTrue(sessions[0]._loop.is_closed())
                self.assertEqual(clients[0], clients[1])
                with self.assertRaises(ChartDataError), transport.public_http_scope():
                    transport.public_get(transport.ORIGIN + '/test', 1, 1)
                self.assertTrue(sessions[1].closed)
                self.assertTrue(sessions[1]._loop.is_closed())
                self.assertNotEqual(clients[1], clients[2])
                self.assertEqual(cookies, [None, None, None])
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_scopes_are_thread_local_and_keep_each_request_timeout(self):
        from concurrent.futures import ThreadPoolExecutor
        barrier = threading.Barrier(2)
        def worker():
            with transport.public_http_scope():
                barrier.wait(timeout=3)
                scope = transport._connections.scope
                with transport.public_http_scope():
                    self.assertIs(transport._connections.scope, scope)
                return scope
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = list(pool.map(lambda _: worker(), range(2)))
        self.assertIsNot(a, b)
        response = Session()
        with patch('aiohttp.ClientSession', return_value=response) as create, transport.public_http_scope():
            transport.public_get(transport.ORIGIN + '/test', 4, 20)
            transport.public_get(transport.ORIGIN + '/test', 4, .1)
            self.assertEqual(response.options['timeout'].total, .1)
        self.assertEqual(create.call_count, 1)

    def test_public_proxy_is_explicit_and_preserves_request_security(self):
        response=Session()
        with patch.dict(os.environ,{'OURNOTES_PUBLIC_HTTP_PROXY':'http://127.0.0.1:7890'}),patch('aiohttp.ClientSession',return_value=response) as create:
            self.assertEqual(transport.public_get(transport.ORIGIN+'/test',4,2)[0],b'1234')
        self.assertEqual(response.options['proxy'],'http://127.0.0.1:7890')
        self.assertIs(response.options['allow_redirects'],False)
        self.assertIs(create.call_args.kwargs['trust_env'],False)

    def test_ambient_proxy_is_not_implicitly_used(self):
        with patch.dict(os.environ,{'OURNOTES_PUBLIC_HTTP_PROXY':'','HTTPS_PROXY':'http://user:private@ambient.invalid'}):
            self.assertEqual(transport.public_proxy_options(),{})

    def test_public_proxy_rejects_credentials_paths_and_unsupported_routes(self):
        for value in ('socks5://localhost:1080','http://user:private@proxy','http://user@proxy',
                      'http://proxy/path','http://proxy?token=private','http://proxy/#private',
                      'http://proxy:0','http://proxy:65536','http://','http://bad host'):
            with self.subTest(proxy=value),patch.dict(os.environ,{'OURNOTES_PUBLIC_HTTP_PROXY':value}):
                with self.assertRaises(ChartDataError) as caught:transport.public_proxy_options()
                self.assertNotIn('private',str(caught.exception))

    def test_fixed_note_skin_uses_same_explicit_proxy_without_redirects(self):
        from ournotes_bot.sources.haneoka.game_assets import _fetch,MANIFEST
        response=Session()
        with patch.dict(os.environ,{'OURNOTES_PUBLIC_HTTP_PROXY':'http://127.0.0.1:7890'}),patch('aiohttp.ClientSession',return_value=response) as create:
            self.assertEqual(_fetch(MANIFEST['skin001.json']['url'],timeout=180),b'1234')
        self.assertEqual(response.options['proxy'],'http://127.0.0.1:7890')
        self.assertIs(response.options['allow_redirects'],False)
        self.assertIs(create.call_args.kwargs['trust_env'],False)
        self.assertEqual(create.call_args.kwargs['timeout'].total,180)

    def test_note_preparation_blob_route_requests_raw_bytes_without_credentials_or_redirects(self):
        from ournotes_bot.sources.haneoka.game_assets import _fetch,MANIFEST
        response=Session()
        with patch.dict(os.environ,{'OURNOTES_PUBLIC_HTTP_PROXY':''}),patch('aiohttp.ClientSession',return_value=response) as create:
            self.assertEqual(_fetch(MANIFEST['skin001.png']['prepare_url'],timeout=180),b'1234')
        self.assertEqual(response.options['headers']['Accept'],'application/vnd.github.raw+json')
        self.assertNotIn('Authorization',response.options['headers'])
        self.assertIs(response.options['allow_redirects'],False)
        self.assertIs(create.call_args.kwargs['trust_env'],False)
        self.assertEqual(create.call_args.kwargs['timeout'].total,180)

    def test_public_get_preserves_budget_headers_redirect_and_proxy_policy(self):
        response = Session()
        with patch("aiohttp.ClientSession", return_value=response) as create:
            raw, headers = transport.public_get(transport.ORIGIN + "/api/test", 4, 2.75)
        self.assertEqual(raw, b"1234")
        self.assertEqual(headers, {"x-haneoka-release-id": release()["releaseId"]})
        self.assertEqual(create.call_args.kwargs["timeout"].total, 2.75)
        self.assertIs(create.call_args.kwargs["trust_env"], False)
        self.assertIs(response.options["allow_redirects"], False)
        self.assertEqual(response.options["headers"], {"User-Agent": "Taki-chart/1", "Accept-Encoding": "gzip"})
        self.assertIs(ExistingChartDataError, ChartDataError)
        self.assertIs(chart_data.ChartDataError, ChartDataError)
        self.assertIs(chart_data.public_get, transport.public_get)

    def test_gzip_transport_checks_decoded_size_and_rejects_broken_stream(self):
        body = b'{"data":"' + b"x" * 131072 + b'"}'
        compressed = gzip.compress(body)
        served = [compressed]

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(served[0])))
                self.end_headers()
                self.wfile.write(served[0])

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        real_session = aiohttp.ClientSession

        def local_session(**kwargs):
            session = real_session(**kwargs)
            real_get = session.get
            session.get = lambda url, **options: real_get(
                f"http://127.0.0.1:{server.server_port}/", **options)
            return session

        try:
            with patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": ""}), \
                    patch("aiohttp.ClientSession", side_effect=local_session):
                self.assertEqual(transport.public_get(transport.ORIGIN + "/test", len(body), 2)[0], body)
                with self.assertRaisesRegex(ChartDataError, "too large"):
                    transport.public_get(transport.ORIGIN + "/test", len(body) - 1, 2)
                served[0] = b"invalid gzip stream"
                with self.assertRaisesRegex(ChartDataError, "request failed"):
                    transport.public_get(transport.ORIGIN + "/test", len(body), 2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_url_permissions_are_checked_before_any_http(self):
        for url in ("https://haneoka.com/api/test", "http://haneoka.org/api/test", "https://haneoka.org.evil/test",
                    "https://haneoka.org:443/test", "https://user@haneoka.org/test",
                    "https://haneoka.org/test#fragment", "https://Haneoka.org/test"):
            with self.subTest(url=url), patch("aiohttp.ClientSession", side_effect=AssertionError("HTTP attempted")):
                with self.assertRaises(ChartDataError):
                    transport.public_get(url, 10, 1)

    def test_header_retry_and_body_share_one_real_http_deadline(self):
        scenario, calls, hosts = ["headers_once"], [], []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                mode, number = scenario[0], len(calls)
                if mode == "headers_always" or (mode == "headers_once" and number == 1):
                    time.sleep(.8)
                if mode == "disconnect_once" and number == 1:
                    self.close_connection = True
                    return
                self.send_response(503 if mode == "http_error" else 200)
                if mode == "short_chunked" and number == 1:
                    self.send_header("Transfer-Encoding", "chunked")
                else:
                    self.send_header("Content-Length", "2")
                if mode == "broken_gzip" and number == 1:
                    self.send_header("Content-Encoding", "gzip")
                self.end_headers()
                if mode in ("slow_body", "stalled_body"):
                    time.sleep(.4 if mode == "slow_body" else .8)
                try:
                    if mode == "short_chunked" and number == 1:
                        self.wfile.write(b"1\r\nx\r\n")
                    elif mode == "short_body" and number == 1:
                        self.wfile.write(b"x")
                    elif mode == "partial_once" and number == 1:
                        self.wfile.write(b"x")
                        time.sleep(.42)
                        self.wfile.write(b"x")
                    else:
                        self.wfile.write(b"ok")
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        real_session = aiohttp.ClientSession

        def local_session(**kwargs):
            session = real_session(**kwargs)
            real_get = session.get
            def local_get(url, **options):
                hosts.append(url)
                return real_get(f"http://127.0.0.1:{server.server_port}/", **options)
            session.get = local_get
            return session

        try:
            with patch.dict(os.environ, {"OURNOTES_PUBLIC_HTTP_PROXY": ""}), \
                    patch("aiohttp.ClientSession", side_effect=local_session):
                for mode, expected_calls, success in (
                    ("headers_once", 2, True), ("disconnect_once", 2, True),
                    ("headers_always", 2, False), ("slow_body", 1, True),
                    ("stalled_body", 1, False), ("http_error", 1, False), ("short_body", 1, False),
                ):
                    with self.subTest(mode=mode):
                        scenario[0], calls[:] = mode, []
                        started = time.monotonic()
                        if success:
                            self.assertEqual(transport.public_get(transport.ORIGIN + "/test", 2, .6)[0], b"ok")
                        else:
                            with self.assertRaises(ChartDataError):
                                transport.public_get(transport.ORIGIN + "/test", 2, .6)
                        self.assertLess(time.monotonic() - started, .85)
                        self.assertEqual(len(calls), expected_calls)
                path = ASSET_PREFIX + "0001/0001_03.bytes?release=r-" + "a" * 20
                for mode in ("partial_once", "short_body", "short_chunked"):
                    with self.subTest(mode=mode, route="public chart"):
                        scenario[0], calls[:], hosts[:] = mode, [], []
                        self.assertEqual(transport.public_get(transport.ORIGIN + path, 2, .6)[0], b"ok")
                        self.assertEqual(hosts, ["https://haneoka.com" + path, transport.ORIGIN + path])
                scenario[0], calls[:], hosts[:] = "broken_gzip", [], []
                with self.assertRaises(ChartDataError):
                    transport.public_get(transport.ORIGIN + path, 2, .6)
                self.assertEqual(hosts, ["https://haneoka.com" + path])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_tls_failure_is_not_retried(self):
        class TLSFailure(Response):
            async def __aenter__(self):
                raise aiohttp.ClientSSLError(None, OSError("TLS failed"))
        session = Session()
        with patch("aiohttp.ClientSession", return_value=session), \
                patch.object(session, "get", return_value=TLSFailure()) as get:
            with self.assertRaises(ChartDataError):
                transport.public_get(transport.ORIGIN + "/test", 4, 1)
        self.assertEqual(get.call_count, 1)

    def test_redirect_status_and_stream_overflow_never_return_partial_bytes(self):
        response = Session()
        with patch("aiohttp.ClientSession", return_value=response):
            for status in (301, 302, 307, 404, 500):
                response.status = status
                with self.subTest(status=status), self.assertRaises(ChartDataError):
                    transport.public_get(transport.ORIGIN + "/test", 4, 1)
            response.status = 200
            with self.assertRaises(ChartDataError):
                transport.public_get(transport.ORIGIN + "/test", 3, 1)

    def test_timeouts_and_transport_errors_keep_old_catch_contract(self):
        for error in (asyncio.TimeoutError(), aiohttp.ClientError("offline"), OSError("offline")):
            with self.subTest(error=type(error)), patch("aiohttp.ClientSession", side_effect=error):
                with self.assertRaises(ExistingChartDataError) as caught:
                    transport.public_get(transport.ORIGIN + "/test", 4, .1)
                self.assertIs(caught.exception.__cause__, error)

    def test_strict_json_rejects_duplicates_nonfinite_and_invalid_documents(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}',
                    b'{"a":-Infinity}', b'{"a":1e999}', b'{', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                decode_json(raw)
        self.assertEqual(decode_json(b'{"a":[0,null,1.5]}'), {"a": [0, None, 1.5]})

    def test_static_jp_intl_require_exact_server_and_valid_release_source(self):
        for server in ("jp", "intl"):
            value = release(server)
            before = copy.deepcopy(value)
            self.assertIs(identity.release_identity(value, server), value)
            self.assertIs(catalog.identity(value, server), value)
            self.assertEqual(value, before)
            for wrong in ("jp" if server == "intl" else "intl", "en", "hk", "tw", "kr", "bogus", "JP", None, []):
                with self.subTest(server=server, expected=wrong), self.assertRaises(ChartDataError):
                    identity.release_identity(value, wrong)
            for key, wrong in (("schema", "foreign"), ("releaseId", "r-z" * 20),
                               ("sourceId", "../source"), ("sourceId", "")):
                with self.subTest(key=key), self.assertRaises(ChartDataError):
                    identity.release_identity({**value, key: wrong}, server)
        with self.assertRaises(ValueError):
            identity.resource_identity(release("intl"), "jp")

    def test_every_pinned_response_requires_both_exact_headers(self):
        value = release()
        good = {"x-haneoka-release-id": value["releaseId"], "x-haneoka-source-id": value["sourceId"]}
        identity.check_headers(good, value)
        for headers in ({}, {"x-haneoka-release-id": value["releaseId"]},
                        {**good, "x-haneoka-source-id": "foreign"},
                        {**good, "x-haneoka-release-id": "r-aaaaaaaaaaaaaaaaaaaa"}):
            with self.subTest(headers=headers), self.assertRaises(ChartDataError):
                identity.check_headers(headers, value)

    def test_four_live_regions_cannot_mix_static_intl_or_other_region(self):
        for expected in ("jp", "tw", "kr", "en"):
            self.assertTrue(identity.matches_game_region(expected, expected))
            for actual in ("jp", "tw", "kr", "en", "hk", "intl", "bogus", None):
                if actual == expected:
                    continue
                with self.subTest(expected=expected, actual=actual):
                    self.assertFalse(identity.matches_game_region(actual, expected))
                    with self.assertRaises(SourceError) as caught:
                        decode_current({"region": actual, "stale": False}, expected)
                    self.assertEqual(caught.exception.code, "invalid_event")
        with self.assertRaises(SourceError):
            decode_current({"region": "bogus", "stale": False}, "bogus")

    def test_chart_paths_remain_resource_specific(self):
        label = release()["releaseId"]
        valid = ASSET_PREFIX + "0001/0001_03.bytes"
        self.assertEqual(chart_asset_url(valid, label), transport.ORIGIN + valid + "?release=" + label)
        for path in (valid.replace("/jp/", "/intl/"), valid + "?other=1", valid.replace("0001_03.bytes", "../x.bytes"),
                     "/api/v1/servers/jp/songs", "/assets/jp/Assets/AddressableResources/MemberCard/1/member_full.png"):
            with self.subTest(path=path), self.assertRaises(ExistingChartDataError):
                chart_asset_url(path, label)

    def test_common_facilities_import_without_catalog_or_chart_adapters(self):
        probe = textwrap.dedent('''
            import importlib.abc, sys
            class NoAdapters(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname in {'ournotes_bot.data', 'ournotes_bot.sources.chart_data',
                        'ournotes_bot.sources.haneoka.chart_data', 'ournotes_bot.sources.haneoka.catalog',
                        'ournotes_bot.sources.haneoka.event_cutoffs', 'botpy'}:
                        raise AssertionError('common facility imported adapter: ' + fullname)
            sys.meta_path.insert(0, NoAdapters())
            from ournotes_bot.sources.haneoka import transport, identity
            from ournotes_bot.sources.json_validation import decode_json
            assert decode_json(b'{"ok":true}') == {'ok': True}
        ''')
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, "-B", "-c", probe], cwd=root,
                                env={**os.environ, "PYTHONPATH": str(root / "src")},
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
