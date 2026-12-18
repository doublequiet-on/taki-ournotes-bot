# L3
# Input: A live verified publication and its matching anonymous catalog.
# Output: Publication-local, memory-only card and score bytes.
# Pos: Haneoka sources, see ../L2-2.md.
# Effects: Authorized release-pinned GETs. Never writes files or changes query policy.
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import hashlib
import logging
import time

from ...domain.query_cancellation import thread_cancel_event
from ...domain.query_policy import CURRENT_POLICY
from ..chart_data import MAX_CHART_BYTES
from .chart_data import validate_score
from ..errors import ChartDataError
from .catalog_access import read_token
from .catalog_assets import asset_url
from .chart_paths import chart_asset_url
from .identity import check_headers
from .prepare_catalog_assets import check_asset
from .transport import authorized_get, public_http_scope

MAX_BYTES = 96 * 1024 * 1024
logger = logging.getLogger(__name__)


def _resources(snapshot, public):
    for server, doc in snapshot["documents"].items():
        identity = snapshot["identities"][server]
        release = identity["releaseId"]
        guest = public["documents"][server]
        for key, song in doc["songs"].items():
            visible = {e.get("file") for e in guest["songs"].get(key, {}).get("difficulty", [])}
            for entry in song["difficulty"]:
                path = entry.get("file")
                if path and path not in visible:
                    yield chart_asset_url(path, release, server), identity, True
        for kind in ("cards", "support-cards"):
            for key, card in doc[kind].items():
                visible = guest[kind].get(key, {}).get("images", {})
                for size in ("full", "thumbnail"):
                    path = card.get("images", {}).get(size)
                    if not path or (path == visible.get(size) and "full" in visible):
                        continue
                    directory, prefix = (("MemberCard", "member") if kind == "cards"
                                         else ("SupportCard", "snap"))
                    expected = (f"/assets/{server}/Assets/AddressableResources/{directory}/"
                                f"{card.get('assetId')}/{prefix}_{size}.png")
                    if path == expected:
                        yield asset_url(path, release), identity, False


def _token(catalog):
    token = read_token(catalog.token_file)
    if hashlib.sha256(token.encode("ascii")).digest() != catalog.access_key[2]:
        raise ChartDataError("Haneoka resource credential changed")
    return token


def cached_resource(owner, url):
    if CURRENT_POLICY.get().haneoka_unpublished is not True:
        return None
    source = getattr(owner, "_catalog_repository", None)
    catalog = source.authorized_catalog() if source is not None else None
    if catalog is None or catalog.token_file != owner.haneoka_token_file:
        return None
    raw = catalog.resources.get(url)
    if raw is not None:
        try:
            _token(catalog)
        except (OSError, ValueError, ChartDataError):
            return None
        if source.authorized_catalog() is catalog:
            return raw
    return None


def prefetch(repository):
    source = getattr(repository, "_catalog_repository", None)
    catalog = source.authorized_catalog() if source is not None else None
    if catalog is None or catalog.token_file != repository.haneoka_token_file:
        return
    snapshot = catalog.publication.snapshot
    public = source.saved
    if not public or public["identities"] != snapshot["identities"]:
        return
    cache = catalog.resources
    used = sum(map(len, cache.values()))
    deadline = time.monotonic() + 600
    stop = thread_cancel_event.get()
    try:
        resources = {url: (identity, score) for url, identity, score in _resources(snapshot, public)}
    except (ValueError, KeyError, TypeError, AttributeError, ChartDataError):
        logger.warning("Invalid authorized resource index")
        return
    guard = Lock()

    def active():
        return (not (stop and stop.is_set()) and time.monotonic() < deadline
                and source.authorized_catalog() is catalog and used < MAX_BYTES)

    def prepare_server(server):
        nonlocal used
        with public_http_scope():
            for url, (identity, score) in resources.items():
                if identity["server"] != server or url in cache:
                    continue
                if not active():
                    return
                try:
                    limit = MAX_CHART_BYTES if score else 6_000_000
                    for attempt in range(2):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return
                        try:
                            raw, headers = authorized_get(url, limit, min(45, remaining),
                                                          _token(catalog), retry_http_500=True)
                            break
                        except ChartDataError as exc:
                            if attempt or not isinstance(exc.__cause__, TimeoutError) or not active():
                                raise
                    check_headers(headers, identity)
                    if score:
                        validate_score(raw)
                    else:
                        check_asset(raw)
                except (OSError, ValueError, ChartDataError, RecursionError):
                    continue
                with guard:
                    if not active():
                        return
                    if used + len(raw) <= MAX_BYTES:
                        cache[url] = raw
                        used += len(raw)

    if not resources.keys() <= cache.keys():
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="taki-assets") as pool:
            list(pool.map(prepare_server, ("jp", "intl")))
    missing = len(resources.keys() - cache.keys())
    log = logger.warning if missing else logger.info
    log("Authorized resource preparation total=%d missing=%d", len(resources), missing)
