# L3
# Input: A live verified publication and its matching anonymous catalog.
# Output: Publication-local, memory-only card and score bytes.
# Pos: Haneoka sources, see ../L2-2.md.
# Effects: Authorized release-pinned GETs. Never writes files or changes query policy.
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
from .transport import authorized_get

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
    failed = 0
    deadline = time.monotonic() + 180
    stop = thread_cancel_event.get()
    try:
        resources = list(_resources(snapshot, public))
    except (ValueError, KeyError, TypeError, AttributeError, ChartDataError):
        logger.warning("Invalid authorized resource index")
        return
    for url, identity, score in resources:
        if stop is not None and stop.is_set():
            return
        if url in cache:
            continue
        if source.authorized_catalog() is not catalog:
            return
        if time.monotonic() >= deadline or used >= MAX_BYTES:
            logger.warning("Authorized artwork and score preparation budget reached")
            break
        try:
            limit = MAX_CHART_BYTES if score else 6_000_000
            raw, headers = authorized_get(url, limit, 12, _token(catalog), retry_http_500=True)
            check_headers(headers, identity)
            if score:
                validate_score(raw)
            else:
                check_asset(raw)
        except (OSError, ValueError, ChartDataError, RecursionError):
            failed += 1
            continue
        if source.authorized_catalog() is not catalog:
            return
        if used + len(raw) <= MAX_BYTES:
            cache[url] = raw
            used += len(raw)
        else:
            failed += 1
    if failed:
        logger.warning("Authorized asset preparation incomplete count=%d", failed)
