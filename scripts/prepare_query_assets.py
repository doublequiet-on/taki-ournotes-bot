"""Prepare public query artwork, or capture a private deployment-only artwork plan."""
import argparse
from collections.abc import Callable
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ournotes_bot.sources.haneoka.catalog import CatalogRepository
from ournotes_bot.sources.haneoka.catalog_assets import is_catalog_asset
from ournotes_bot.sources.haneoka.identity import release_identity
from ournotes_bot.sources.haneoka.prepare_catalog_assets import (
    atomic_write, catalog_urls, prepare_urls, ranking_urls,
)
from ournotes_bot.sources.haneoka.game_assets import MANIFEST, prepare_note_assets
from ournotes_bot.sources.haneoka.transport import public_get
from ournotes_bot.sources.json_validation import decode_json

RELEASE_PLAN_NAME = 'release-query-artwork-plan.json'
MAX_PLAN_BYTES = 2_000_000
MAX_PLAN_URLS = 10_000
MAX_AGE = 7 * 24 * 3600
COMMIT = re.compile(r'[0-9a-f]{40}')
HTTP_ERROR = re.compile(r'Haneoka HTTP ([45][0-9]{2})')
CATALOG_REQUESTS = re.compile(r'/api/v1/servers/(jp|intl)/([a-z-]{1,40})(?:/[^/]*)?')
SAFE_ERRORS = {'ChartDataError', 'DataError', 'ValueError', 'OSError', 'PermissionError',
               'TimeoutError', 'FileNotFoundError'}


def _error_kind(exc):
    seen = set()
    request = None
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        request = request or getattr(exc, '_taki_artwork_request', None)
        message = str(exc)
        if message.startswith('Note artwork checksum mismatch: '):
            return 'ChecksumMismatch', request
        match = HTTP_ERROR.fullmatch(message)
        kind = 'HTTP' + match[1] if match else type(exc).__name__
        if exc.__cause__ is None or id(exc.__cause__) in seen:
            return (kind if match or kind in SAFE_ERRORS else 'UnexpectedError'), request
        exc = exc.__cause__
    return 'UnexpectedError', request


def _failed(stage, exc):
    kind, request = _error_kind(exc)
    if stage == 'snapshot' and kind == 'ValueError':
        kind = 'SnapshotRejected'
    marker = f'TAKI_QUERY_PREFLIGHT_FAILURE stage={stage} error={kind}'
    if request:
        marker += f' request={request}'
    print(marker, file=sys.stderr, flush=True)


def step(stage: str, action: Callable, *args, **kwargs):
    try:
        return action(*args, **kwargs)
    except Exception as exc:
        _failed(stage, exc)
        raise


def diagnostic_fetch(*, retry_http_500=False):
    def fetch(url, limit, timeout):
        try:
            return public_get(url, limit, timeout, retry_http_500=retry_http_500)
        except Exception as exc:
            match = CATALOG_REQUESTS.fullmatch(urlsplit(url).path)
            if match:
                exc._taki_artwork_request = '/'.join(match.groups())
            raise
    return fetch


def _validate_plan(plan, commit, now):
    if (not isinstance(commit, str) or not COMMIT.fullmatch(commit)
            or not isinstance(plan, dict)
            or set(plan) != {'schema', 'commit', 'capturedAt', 'identities', 'urls'}
            or type(plan['schema']) is not int or plan['schema'] != 1 or plan['commit'] != commit
            or type(plan['capturedAt']) is not int or not 0 <= now - plan['capturedAt'] <= MAX_AGE):
        raise ValueError('Invalid or expired query artwork plan')
    identities, urls = plan['identities'], plan['urls']
    if not isinstance(identities, dict) or set(identities) != {'jp', 'intl'}:
        raise ValueError('Incomplete query artwork plan identities')
    for server, value in identities.items():
        release_identity(value, server)
        if set(value) != {'schema', 'server', 'releaseId', 'sourceId'}:
            raise ValueError('Unexpected query artwork plan identity fields')
    if (not isinstance(urls, list) or not 0 < len(urls) <= MAX_PLAN_URLS
            or not all(isinstance(url, str) and len(url) <= 1024 for url in urls)
            or len(set(urls)) != len(urls)):
        raise ValueError('Invalid query artwork plan URLs')
    seen = set()
    for url in urls:
        if not is_catalog_asset(url):
            raise ValueError('Unapproved query artwork plan URL')
        path, query = urlsplit(url).path, urlsplit(url).query
        server = path.split('/')[2]
        if server not in identities or query != 'release=' + identities[server]['releaseId']:
            raise ValueError('Query artwork plan URL belongs to another release')
        seen.add(server)
    if seen != set(identities):
        raise ValueError('Artwork plan has no URL for a resource server')
    return plan


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def plan_envelope(plan):
    return encode({'sha256': hashlib.sha256(encode(plan)).hexdigest(), 'plan': plan})


def read_plan(path, commit, now):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Missing query artwork plan')
    with path.open('rb') as stream:
        raw = stream.read(MAX_PLAN_BYTES + 1)
    if len(raw) > MAX_PLAN_BYTES:
        raise ValueError('Query artwork plan size limit')
    envelope = decode_json(raw)
    if (not isinstance(envelope, dict) or set(envelope) != {'sha256', 'plan'}
            or hashlib.sha256(encode(envelope['plan'])).hexdigest() != envelope['sha256']):
        raise ValueError('Query artwork plan checksum mismatch')
    return _validate_plan(envelope['plan'], commit, now)


def collect_plan(catalog, *, snapshot=False, commit=None):
    repository = CatalogRepository(catalog, fetch=diagnostic_fetch(retry_http_500=True))

    def read_catalog():
        if snapshot:
            return repository._read()
        repository.load(refresh=True)
        if repository.state != 'fresh':
            raise RuntimeError('Catalog preparation did not obtain a fresh snapshot')
        return repository.saved

    saved = step('catalog', read_catalog)
    extra = step('ranking_index', ranking_urls, saved, fetch=diagnostic_fetch())
    urls = step('catalog', catalog_urls, saved, time.time())
    keys = ('schema', 'server', 'releaseId', 'sourceId')
    identities = saved['identities'] if commit is None else {
        server: {key: value[key] for key in keys}
        for server, value in saved['identities'].items()
    }
    return {'schema': 1, 'commit': commit, 'capturedAt': int(time.time()),
            'identities': identities, 'urls': sorted(set(urls) | set(extra))}


def _bundled_plan(source_root):
    path = source_root / RELEASE_PLAN_NAME
    if not path.exists() and not path.is_symlink():
        return None, None
    # The existing controller has already verified the exact source archive and
    # extracts it as <full candidate SHA>/code; never trust a SHA from this plan itself.
    parent = source_root.parent.name
    if source_root.name != 'code' or not COMMIT.fullmatch(parent):
        raise ValueError('Query artwork plan has no commit-bound candidate directory')
    return path, parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache-dir', type=Path)
    parser.add_argument('--catalog', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--snapshot', action='store_true', help='Use the specified validated Catalog; still reads artwork indexes')
    mode.add_argument('--capture-plan', type=Path, help='Capture a plan for this commit without downloading or exporting images')
    mode.add_argument('--prepared-plan', type=Path, help='Use a staged plan; no live Catalog or artwork-index request')
    parser.add_argument('--commit', help='Exact Taki commit for capturing or consuming a staged plan')
    args = parser.parse_args(argv)
    if args.capture_plan or args.prepared_plan:
        if not args.commit or not COMMIT.fullmatch(args.commit):
            parser.error('a full --commit is required for plan mode')
    if not args.prepared_plan and args.catalog is None:
        parser.error('--catalog is required unless using --prepared-plan')
    if args.capture_plan:
        plan = collect_plan(args.catalog, commit=args.commit)
        step('snapshot', _validate_plan, plan, args.commit, time.time())
        raw = plan_envelope(plan)
        if len(raw) > MAX_PLAN_BYTES:
            raise ValueError('Query artwork plan size limit')
        args.capture_plan.parent.mkdir(parents=True, exist_ok=True)
        step('snapshot', atomic_write, args.capture_plan, raw)
        print(f"Captured {len(plan['urls'])} pinned artwork URLs for {args.commit}")
        return
    if args.cache_dir is None:
        parser.error('--cache-dir is required for preparation')
    path, commit = args.prepared_plan, args.commit
    if path is None and not args.snapshot:
        path, commit = step('snapshot', _bundled_plan, Path(__file__).resolve().parents[1])
    plan = step('snapshot', read_plan, path, commit, time.time()) if path is not None else None
    for name in MANIFEST:
        step('fixed_assets', prepare_note_assets, args.cache_dir / 'game-assets', names=(name,))
    if plan is None:
        plan = collect_plan(args.catalog, snapshot=args.snapshot)
    report = step('artwork', prepare_urls, plan['identities'], plan['urls'],
                  args.cache_dir / 'haneoka-asset-cache')
    print(f"Prepared {len(report['assets'])} catalog images and {len(MANIFEST)} game assets")


if __name__ == '__main__':
    main()
