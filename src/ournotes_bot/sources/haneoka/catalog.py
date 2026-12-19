# L3
# Input: Public cache path, TTL and anonymous or authorized release-pinned Catalog responses.
# Output: Bounded validated JP/intl derivatives, captured persistence facts and same-release Meta inputs.
# Pos: Sources / Haneoka main Catalog orchestration; see ../L2-2.md.
# Effects/Dependencies: Fixed-release GET; persists public snapshots only; authorized snapshots stay in memory.

from __future__ import annotations

import base64
import hashlib
from copy import deepcopy
from functools import partial
from pathlib import Path
import json
import logging
import math
import os
import re
import sys
import threading
import time
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from dataclasses import dataclass, field, fields, is_dataclass, replace
from urllib.parse import urlencode

from ...data import DataError, SongNameIndex
from .catalog_access import check_access
from .catalog_records import convert, integer, song_reference_metrics
from .gacha_details import compact_pool
from .info_catalog import character_flags, convert_characters, convert_info
from .song_release import availability
from ..json_validation import decode_json
from .transport import ORIGIN, public_get, public_http_scope
from .identity import resource_identity as identity, check_headers

logger = logging.getLogger(__name__)

SOURCE = ORIGIN + "/api/v1/servers/jp/"
ENTITIES = {"songs": "musicId", "cards": "cardId", "support-cards": "supportCardId",
            "characters": "characterId", "bands": "bandId"}
MAX_BYTES = 24_000_000
ENVELOPE_BYTES = len(b'{"sha256":"","snapshot":}') + 64
DERIVED_CACHE_BYTES = 64 * 1024 * 1024
# A complete public refresh also downloads visibility pages and batch envelopes.
# The 2026-12-09 release pair needed over 42 MB on this path. Keep the separate
# on-disk limit so earlier releases can still read the cache after rollback.
MAX_DOWNLOAD_BYTES = 64_000_000
# Event details can be much larger than ordinary collection entities.
EVENT_BATCH_SIZE = 8
GACHA_BATCH_SIZE = 40
GACHA_TIMEOUT = 16
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, OverflowError, AttributeError)


def _failure_reason(exc):
    """Keep upstream payloads, credential paths and request URLs out of logs."""
    message = str(exc)
    if re.fullmatch(r"Haneoka (?:resource )?HTTP [1-5][0-9]{2}", message):
        return message
    if message in {
        "Catalog download budget",
        "Catalog refresh deadline",
        "Catalog cache size limit",
        "Haneoka resource access was not verified",
        "Haneoka response identity mismatch",
        "Haneoka response is too large",
        "Invalid Haneoka resource credential",
    }:
        return message
    reason = type(exc).__name__
    if exc.__cause__ is not None:
        reason += "/" + type(exc.__cause__).__name__
    return reason


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


_EVENT_BANNER = re.compile(r"/assets/jp/Assets/AddressableResources/Image/Event/[0-9]+/Banner/[A-Za-z0-9_-]+\.(?:png|webp)")


def persistent_snapshot(saved):
    """Keep the shared cache readable by versions predating event banner support."""
    documents = saved["documents"]
    jp = documents["jp"]
    events = jp.get("events", {})
    banners = {key: {**event, "image": ""} for key, event in events.items()
               if isinstance(event.get("image"), str) and _EVENT_BANNER.fullmatch(event["image"])}
    if not banners:
        return saved
    # Callers serialize or compare this projection while holding the owner lock.
    # Old readers require a blank image. Store only already approved JP banners,
    # alongside the same publication so a restart can still render the directory.
    art = {"identity": saved["identities"]["jp"], "entries": {k: events[k]["image"] for k in banners}}
    projected = {**jp, "events": {**events, **banners}, "event-banners": art}
    return {**saved, "documents": {**documents, "jp": projected}}


_PACKED_GACHA_LIMIT = 1_000_000


# The full chart profiles are several MiB per server. Readers predating
# this projection use only these columns via normalize_song and song_reference_metrics.
_LEGACY_CHART = ("metaStatus", "reference", "referenceId", "time", "metaWarnings", "metadataQuality",
                 "r", "displayLevel", "playLevel", "n", "nps", "firstBpm", "minBpm", "maxBpm", "sr", "score", "eff")
_PACKED_META_LIMIT = 8_000_000


def _legacy_metrics(meta):
    reduced = {}
    for key, row in meta.items():
        charts = reduced[key] = {}
        for difficulty in ("0", "1", "2", "3"):
            chart = row.get(difficulty, {}).get("chart")
            if isinstance(chart, dict):
                charts[difficulty] = {"chart": {name: chart[name] for name in _LEGACY_CHART if name in chart}}
    return reduced


def _pack_metrics(document, ident):
    meta = document.get("song-meta")
    if not meta:
        return document
    payload = encoded(meta)
    if len(payload) > _PACKED_META_LIMIT:
        return document
    packed = base64.b64encode(zlib.compress(payload)).decode("ascii")
    legacy = _legacy_metrics(meta)
    if len(encoded(legacy)) + len(packed) >= len(payload):
        return document
    return {**document, "song-meta": legacy, "song-meta-zlib": {"identity": ident, "data": packed}}


def _unpack(packed, limit):
    if not isinstance(packed, str) or len(packed) > 2 * limit:
        raise ValueError("invalid packed catalog field")
    stream = zlib.decompressobj()
    try:
        data = stream.decompress(base64.b64decode(packed, validate=True), limit + 1)
    except zlib.error as exc:
        raise ValueError("invalid packed catalog data") from exc
    if len(data) > limit or not stream.eof or stream.unused_data:
        raise ValueError("invalid packed catalog size")
    return decode_json(data)


def _restore_metrics(snapshot):
    for server in ("jp", "intl"):
        doc = snapshot["documents"][server]
        if "song-meta-zlib" not in doc:
            continue
        field = doc.pop("song-meta-zlib")
        if not isinstance(field, dict) or field.get("identity") != snapshot["identities"][server]:
            raise ValueError("packed song metadata identity mismatch")
        meta = _unpack(field["data"], _PACKED_META_LIMIT)
        if (not isinstance(meta, dict) or not meta.keys() <= doc["songs"].keys()
                or _legacy_metrics(meta) != doc["song-meta"]):
            raise ValueError("packed song metadata mismatch")
        doc["song-meta"] = meta


def _cache_body(saved):
    """Keep all static metrics while retaining the old readers' query fields."""
    snapshot = persistent_snapshot(saved)
    documents = {server: _pack_metrics(doc, snapshot["identities"][server])
                 for server, doc in snapshot["documents"].items()}
    snapshot = {**snapshot, "documents": documents}
    body = encoded(snapshot)
    jp = documents["jp"]
    data = jp.get("gacha-details")
    if (len(body) + ENVELOPE_BYTES <= MAX_BYTES or not isinstance(data, dict)
            or not data.get("pools") or data.get("identity") != saved["identities"]["jp"]):
        return body
    payload = encoded(data)
    if len(payload) > _PACKED_GACHA_LIMIT:
        return body
    packed = base64.b64encode(zlib.compress(payload)).decode("ascii")
    compressed = {**jp, "gacha-details": {}, "gacha-details-zlib": packed}
    return encoded({**snapshot, "documents": {**documents, "jp": compressed}})


def _fit_cache(candidate):
    def fits():
        return len(_cache_body(candidate)) + ENVELOPE_BYTES <= MAX_BYTES

    if fits():
        return
    documents = candidate["documents"]
    intl, jp = documents["intl"], documents["jp"]
    # Exhaust the new optional fields before applying the old JP fallback.
    # Keep every metric consumed by the legacy reader if that is enough.
    if intl.get("song-meta"):
        intl["song-meta"] = _legacy_metrics(intl["song-meta"])
        if fits():
            return
    for field in ("song-meta", "gacha-details"):
        if intl.pop(field, None) is not None:
            logger.warning("公开目录接近缓存上限，跳过国际服 %s", field)
            if fits():
                return
    if "gacha-details" in jp:
        for doc in documents.values():
            doc.pop("event-shops", None)
        jp["gacha-details"] = {}
        if not fits():
            del jp["gacha-details"]
        logger.warning("公开目录接近缓存上限，跳过卡池详情")


def _restore_gacha(saved):
    """Expand only after the on-disk size and envelope checksum have been verified."""
    jp = saved["documents"]["jp"]
    if "gacha-details-zlib" not in jp:
        return
    packed = jp.pop("gacha-details-zlib")
    if jp.get("gacha-details") != {}:
        raise ValueError("invalid packed gacha cache")
    details = _unpack(packed, _PACKED_GACHA_LIMIT)
    if not isinstance(details, dict) or details.get("identity") != saved["identities"]["jp"]:
        raise ValueError("packed gacha identity mismatch")
    jp["gacha-details"] = details


class CatalogRecords(tuple):
    """Records owned by one validated publication, with a content-derived digest."""
    def __new__(cls, records):
        result = super().__new__(cls, records)
        digest = hashlib.sha256()
        for collection in records:
            digest.update(repr(collection).encode("utf-8"))
        result.fingerprint = digest.hexdigest()
        result.song_name_index = SongNameIndex(result[0])
        return result


class CatalogResult(tuple):
    """Keep the existing records/metadata unpacking contract and its matching info."""
    def __new__(cls, records, metadata, info):
        result = super().__new__(cls, (records, metadata))
        result.info = info
        return result


@dataclass
class CatalogPublication:
    snapshot: dict
    fingerprint: str
    variants: dict
    authorized: bool
    # In-memory proof only. A restart must establish the guest view again.
    guest_version: int | None = None
    disk_digest: bytes | None = None


@dataclass(frozen=True)
class AuthorizedCatalog:
    token_file: Path
    access_key: tuple[int, str, bytes]
    publication: CatalogPublication
    result: CatalogResult
    resources: dict[str, bytes] = field(default_factory=dict, repr=False, compare=False)


def retained_size(*roots):
    """Estimate the retained Python object graph once per cache change, sharing once."""
    seen, pending, total = set(), list(roots), 0
    while pending:
        value = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        total += sys.getsizeof(value)
        if isinstance(value, dict):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, (list, tuple, set, frozenset)):
            pending.extend(value)
            if hasattr(value, "__dict__"):
                pending.append(vars(value))
        elif is_dataclass(value) and not isinstance(value, type):
            pending.extend(getattr(value, item.name) for item in fields(value))
            if hasattr(value, "__dict__"):
                pending.append(vars(value))
    return total


def validate_timestamp(saved, now):
    fetched = saved["fetched_at"]
    if type(fetched) not in (int, float) or not math.isfinite(fetched) or not 0 < fetched <= now + 300:
        raise ValueError("invalid Catalog timestamp")
    return fetched


def _check_visible_index(rows, total, ident, id_field, fetch_page):
    """Require the full index to agree with an independently traversed public collection."""
    query = [("limit", 100)]
    seen_ids, seen_cursors = set(), set()
    # A page can stop at the item limit or after scanning eight of 256 shards.
    for _ in range(32 + (total + 99) // 100):
        page = fetch_page(query)
        if (not isinstance(page, dict) or not isinstance(page.get("items"), list)
                or page.get("total") != total or page.get("release") != ident
                or "nextCursor" not in page or len(page["items"]) > 100):
            break
        for item in page["items"]:
            key = item.get("id") if isinstance(item, dict) else None
            if (not isinstance(key, str) or key not in rows or key in seen_ids
                    or key != str(integer(item["value"][id_field], 1))):
                raise ValueError("Catalog public page identity mismatch")
            seen_ids.add(key)
        cursor = page["nextCursor"]
        if cursor is None:
            if seen_ids == rows.keys():
                return
            break
        if not isinstance(cursor, str) or not 0 < len(cursor) <= 2048 or cursor in seen_cursors:
            break
        seen_cursors.add(cursor)
        query = [("limit", 100), ("cursor", cursor)]
    raise ValueError("incomplete Catalog public index")


def _visible_relations(documents):
    """Related IDs, embedded names and art must belong to the same server's visible index."""
    def visible_card(row):
        kind = row.get("resourceType")
        if kind not in (2, 3):
            return kind not in ("2", "3")
        key = row.get("resourceId")
        resource = "cards" if kind == 2 else "support-cards"
        return type(kind) is int and type(key) is int and key > 0 and str(key) in documents[resource]

    def visible_effect(row):
        targets = row.get("targets", {})
        if any(not visible_card(targets[key]) for key in ("memberCard", "supportCard") if key in targets):
            return False
        raw = row.get("raw")
        if not isinstance(raw, dict):
            return True
        return all(not raw.get(key) or str(raw[key]) in documents[resource]
                   for key, resource in (("_memberCardId", "cards"), ("_supportCardId", "support-cards"),
                                         ("_characterId", "characters"), ("_bandId", "bands")))

    def filtered(row, field, keep, project=None):
        items = row.get(field)
        if not isinstance(items, list):
            return row
        if len(items) > 20000 or any(not isinstance(item, dict) for item in items):
            raise ValueError("invalid information catalog relation")
        return {**row, field: [project(item) if project else item for item in items if keep(item)]}

    def pool(row):
        return filtered(row, "featured", visible_card)

    def mission(row):
        return filtered(row, "rewards", visible_card)

    def event(row):
        if row.get("musicId") is not None and str(integer(row["musicId"])) not in documents["songs"]:
            row = {**row, "musicId": None}
        row = filtered(row, "effects", visible_effect)
        row = filtered(row, "rewards", visible_card)
        row = filtered(row, "pickupCards", visible_card)
        row = filtered(row, "missions", lambda _: True, mission)
        return filtered(row, "recruitments", lambda item: str(item.get("id")) in documents.get("gacha", {}), pool)

    result = dict(documents)
    for name, project in (("gacha", pool), ("events", event)):
        if name in documents:
            result[name] = {key: project(row) for key, row in documents[name].items()}
    return result


def _visible_snapshot(snapshot):
    return {**snapshot, "documents": {key: _visible_relations(doc) for key, doc in snapshot["documents"].items()}}


def validate(saved, now, *, stale=False, public_snapshot=None, region=None):
    if not isinstance(saved, dict) or saved.get("schema") != 1 or saved.get("source") != SOURCE:
        raise ValueError("foreign Catalog cache")
    fetched = validate_timestamp(saved, now)
    for server in ("jp", "intl"):
        ident = identity(saved["identities"][server], server)
        catalog = saved["documents"][server]["catalog"]
        if catalog.get("server") != server or catalog.get("sourceId") != ident["sourceId"]:
            raise ValueError("Catalog identity mismatch")
        for resource, key in ENTITIES.items():
            rows = saved["documents"][server][resource]
            count = integer(catalog["resources"][resource]["count"], 1, 5000)
            if not isinstance(rows, dict) or len(rows) != count:
                raise ValueError("incomplete Catalog index")
            for k, row in rows.items():
                if k != str(integer(row[key], 1)):
                    raise ValueError("Catalog row identity mismatch")
    return _convert_publication(saved, fetched, stale=stale, public_snapshot=public_snapshot, region=region)


_RECORD_RESOURCES = ("songs", "cards", "support-cards")
_GUIDE_RESOURCES = (*_RECORD_RESOURCES, "characters")


def _shared_guide(saved, server, stamp, info, *, stale, zone):
    """Join only entities visible in this publication, keeping each source's own references."""
    documents, identities = saved["documents"], saved["identities"]
    records = convert(documents, identities[server], stamp, stale=stale, activities=info.activities, zone=zone)
    peer = "intl" if server == "jp" else "jp"
    local, other = documents[server], documents[peer]
    missing = {name: {k: row for k, row in other[name].items() if k not in local[name]}
               for name in _GUIDE_RESOURCES}
    if missing["characters"]:
        people = convert_characters(documents, identities[peer], stamp, missing["characters"])
        info = replace(info, characters=tuple(sorted((*info.characters, *people),
                                                     key=lambda c: (c.band_id or 0, c.order, c.id))))
    if any(missing[name] for name in _RECORD_RESOURCES):
        # Keep the full roster and skill tables for foreign cards, but never import
        # their event schedule or recruitment links into another server's guide.
        supplement = {**other, **{name: missing[name] for name in _RECORD_RESOURCES},
                      "events": {}, "gacha": {}}
        songs, cards, supports = convert({**documents, peer: supplement}, identities[peer], stamp,
                                        stale=stale, zone=zone)
        # A title in the other edition does not establish a local launch date.
        extra = ([replace(s, start_at="", catalog={**s.catalog, "available_at": ""}) for s in songs],
                 cards, supports)
        records = tuple(sorted((*rows, *more), key=lambda item: item.id)
                        for rows, more in zip(records, extra, strict=True))
    return records, info


def _convert_publication(saved, fetched, *, stale, region=None, public_snapshot=None):
    """Build a shared guide alongside the requested server's operations."""
    server = region.catalog if region else 'jp'
    ident = saved["identities"][server]
    stamp = datetime.fromtimestamp(fetched, timezone.utc).isoformat()
    info = convert_info(saved["documents"], ident, stamp, saved["identities"]["intl"])
    records, info = _shared_guide(saved, server, stamp, info, stale=stale, zone=region.tz if region else None)
    if public_snapshot is not None:
        # A publicly downloadable score can still carry a restricted title in
        # its cache envelope. Only persist rows verified in the public release.
        same_release = public_snapshot.get("identities") == saved["identities"]
        for song in records[0]:
            source = song.catalog["chart_source"]
            edition, key = source["identity"]["server"], str(song.id)
            if (not same_release or public_snapshot["documents"][edition]["songs"].get(key)
                    != saved["documents"][edition]["songs"][key]):
                source["memory_only"] = True
    records = CatalogRecords(records)
    return CatalogResult(records, {"source": f"{ORIGIN}/api/v1/servers/{server}/", "data_source": "haneoka",
                     "data_version": ident["releaseId"], "catalog_server": server,
                     "text_version": saved["identities"]["intl"]["releaseId"], "cached_at": stamp,
                     "song_count": len(records[0]), "card_count": len(records[1]), "support_card_count": len(records[2]),
                     "member_skill_index_complete": bool(records[1]) and all(c.catalog["skill_index_complete"] for c in records[1]),
                     "card_catalog_version": 1,
                     "info_catalog_available": {key: key in info.available
                                                for key in ("characters", "gachas", "activities")},
                     "change_summary": saved.get("change_summary")}, info)


CHANGE_RESOURCES = (*_GUIDE_RESOURCES, "gacha", "events")


def _catalog_ids(snapshot, name):
    docs = snapshot["documents"]
    keys = docs["jp"].get(name, {}).keys()
    return keys | docs["intl"][name].keys() if name in _GUIDE_RESOURCES else set(keys)


def added_since(previous, candidate):
    """Keep the latest observed additions across refreshes with unchanged IDs."""
    if previous is None:
        return None

    additions = {name: sorted(int(key) for key in _catalog_ids(candidate, name) - _catalog_ids(previous, name))
                 if name in previous["documents"]["jp"] and name in candidate["documents"]["jp"] else []
                 for name in CHANGE_RESOURCES}
    if any(additions.values()):
        return {"at": candidate["fetched_at"], "ids": additions}
    return previous.get("change_summary") or {"at": candidate["fetched_at"], "ids": additions}


def _needs_awake_upgrade(jp):
    """Old snapshots lack this table. Never take a broken prefix for the full progression."""
    groups = {card.get("memberCardAwakeGroup") for card in jp.get("cards", {}).values()}
    groups.discard(None)
    if not groups:
        return False
    stages = {group: [] for group in groups}
    for entry in jp.get("progression", {}).get("memberCardAwake") or ():
        raw = entry.get("raw", {})
        group = raw.get("_group")
        if group in stages:
            count = raw.get("_awakeCount")
            if type(count) is not int:
                return True
            stages[group].append(count)
    return any(sorted(counts) != [1, 2, 3, 4, 5] for counts in stages.values())


def _needs_gacha_upgrade(jp):
    previous = jp.get("gacha-details")
    return bool(jp.get("gacha") and "gacha" in jp["catalog"]["resources"]
                and (previous is None or previous and previous.get("schema") != 2))


def _valid_intl_awake(doc):
    try:
        return isinstance(doc["progression"].get("memberCardAwake"), list) and not _needs_awake_upgrade(doc)
    except (TypeError, AttributeError):
        return False


def _needs_intl_upgrade(doc):
    # Old public caches never stored this key. An explicit empty list records
    # missing optional data so it cannot trigger a full refresh on every query.
    if not doc:
        return False
    awake = doc.get("progression", {}).get("memberCardAwake")
    if awake is None:
        return ("song-meta" in doc["catalog"]["resources"] or _needs_gacha_upgrade(doc)
                or _needs_awake_upgrade(doc))
    return bool(awake) and not _valid_intl_awake(doc)


def _song_metadata(doc, storage_count, raw):
    spec = doc["catalog"]["resources"]["song-meta"]
    if not isinstance(raw, dict) or len(raw) != integer(spec["count"], 1, 5000):
        raise ValueError("Incomplete song metadata")
    songs = doc["songs"]
    # Manifest counts may include invisible storage rows. Never retain those.
    if len(raw.keys() - songs.keys()) > storage_count - len(songs):
        raise ValueError("Incomplete song metadata")
    visible = {key: value for key, value in raw.items() if key in songs}
    if doc["catalog"]["server"] == "intl":
        if visible.keys() != songs.keys():
            raise ValueError("Incomplete song metadata")
        for row in songs.values():
            song_reference_metrics(row, {"song-meta": visible})
    doc["song-meta"] = visible
    spec["count"] = len(visible)


def _intl_metrics(doc, previous, ident, storage_count, get):
    # A missing optional international field must not invalidate the JP publication.
    if not _valid_intl_awake(doc):
        doc["progression"]["memberCardAwake"] = previous.get("progression", {}).get("memberCardAwake", [])
        if not _valid_intl_awake(doc):
            doc["progression"]["memberCardAwake"] = []
            logger.warning("国际服角色觉醒资料不完整")
    if "song-meta" not in doc["catalog"]["resources"]:
        return
    try:
        cached = previous.get("song-meta")
        if cached and cached.keys() == doc["songs"].keys():
            doc["song-meta"] = cached
            doc["catalog"]["resources"]["song-meta"]["count"] = len(cached)
        else:
            _song_metadata(doc, storage_count, get("intl", "song-meta", ident))
    except ERRORS as exc:
        logger.warning("国际服曲目指标未获取；reason=%s", _failure_reason(exc))


def _gacha_details(ident, entries, history, get, previous=None, records=()):
    data = {"identity": ident, "pools": {}, "schema": 2}
    if isinstance(history, dict) and isinstance(history.get("exchanges"), dict):
        data["points"] = history["exchanges"].get("entries")
    if isinstance(previous, dict) and previous.get("identity") == ident and previous.get("schema") == 2:
        if isinstance(previous.get("pools"), dict):
            valid = ({str(r.id) for r in records if "detail" in r.available_relations}
                     if ident["server"] == "jp" else entries.keys())
            data["pools"].update((k, v) for k, v in previous["pools"].items() if k in valid)
        if "sp" in previous and (ident["server"] == "intl" or any("sp" in r.available_relations for r in records)):
            data["sp"] = previous["sp"]
    try:
        ids = sorted(entries.keys() - data["pools"].keys(), key=int, reverse=True)
        for start in range(0, len(ids), GACHA_BATCH_SIZE):
            requested = ids[start:start + GACHA_BATCH_SIZE]
            batch = get(ident["server"], "gacha", ident, requested)
            for key in requested:
                row = batch["items"].get(key)
                if row is None or key in batch["missing"]:
                    continue
                try:
                    if str(row["id"]) != key or any(row.get(field) != entries[key].get(field)
                                                    for field in ("category", "startAt", "endAt", "title")):
                        raise ValueError("gacha identity mismatch")
                    data["pools"][key] = compact_pool(row)
                except (ValueError, KeyError, TypeError, AttributeError):
                    logger.warning("卡池 %s 详情无效", key)
    except ERRORS as exc:
        logger.warning("卡池详情未完整获取；reason=%s", _failure_reason(exc))
    return data


def _exchange_details(documents, ident, get):
    server = ident["server"]
    data = documents.get("gacha-details", {})
    starts = {r["startAt"][0] for r in documents["events"].values()
              if r.get("eventItem") and r.get("startAt") and r["startAt"][0]}
    if not starts and (not data or "sp" in data):
        return
    shops = get(server, "exchange", ident)["entries"]
    if len(shops) > 1000:
        raise ValueError("exchange collection size limit")
    if data and "sp" not in data:
        _sp_offers(shops, ident, get, data)
    points = data.get("points") or {}
    ids = [key for key, row in shops.items()
           if row.get("category", [])[:1] == ["イベント交換所"] and row.get("startAt")
           and row["startAt"][0] in starts]
    ids.extend(key for key, shop in points.items() if key in shops and any(
        p.get("reward", {}).get("resourceType") == 17 for p in shop.get("products", ())))
    badges = []
    for offset in range(0, len(ids), GACHA_BATCH_SIZE):
        requested = ids[offset:offset + GACHA_BATCH_SIZE]
        batch = get(server, "exchange", ident, requested)
        for key in requested:
            shop = batch["items"].get(key)
            if not shop or key in batch["missing"] or str(shop["id"]) != key:
                continue
            if any(shop.get(k) != shops[key].get(k) for k in ("category", "startAt", "endAt")):
                continue
            if key in points:
                if (shop["currency"]["resourceType"] == 7 and
                        shop["currency"]["resourceId"] == points[key]["currency"]["resourceId"]):
                    stickers = {r["id"]: r["reward"] for r in shop["products"]
                                if r["reward"]["resourceType"] == 17 and r["reward"]["kind"] == "Degree"}
                    for product in points[key]["products"]:
                        reward = product["reward"]
                        full = stickers.get(product["id"])
                        if full and reward["resourceType"] == 17 and full["resourceId"] == reward["resourceId"]:
                            reward.update(name=full["name"], image=full["image"])
                continue
            if shop["currency"]["resourceType"] != 1 or not shop.get("products"):
                continue
            cards = sorted({integer(r["reward"]["resourceId"], 1) for r in shop["products"]
                            if r["reward"]["resourceType"] == 3 and r["reward"]["kind"] == "SupportCard"
                            and integer(r["reward"]["count"]) > 0})
            badges.append({"start": integer(shop["startAt"][0], 1),
                           "currency": integer(shop["currency"]["resourceId"], 1), "cards": cards})
    documents["event-shops"] = {"identity": ident, "entries": badges}


def _sp_offers(shops, ident, get, data):
    try:
        ids = [k for k, row in shops.items() if row.get("category", [])[:1] == ["SPシール交換所"]]
        if len(ids) > 100:
            raise ValueError("exchange collection size limit")
        if ids:
            batch = get(ident["server"], "exchange", ident, ids)
            if (batch["missing"] or set(batch["items"]) != set(ids)
                    or any(str(row["id"]) != key for key, row in batch["items"].items())
                    or any(row.get(field) != shops[key].get(field) for key, row in batch["items"].items()
                           for field in ("category", "startAt", "endAt"))):
                raise ValueError("incomplete SP exchange batch")
            data["sp"] = batch["items"]
        else:
            data["sp"] = {}
    except ERRORS as exc:
        logger.warning("SP 贴纸兑换详情未获取；reason=%s", _failure_reason(exc))


class CatalogRepository:
    def __init__(self, path, ttl_hours=6, *, fetch=partial(public_get, retry_http_500=True), clock=time.time,
                 derived_cache_bytes=DERIVED_CACHE_BYTES, token_file=None):
        self.path, self.ttl = path, ttl_hours * 3600
        self.fetch, self.clock = fetch, clock
        self.token_file = token_file
        self._authorized: AuthorizedCatalog | None = None
        self.saved = None
        self.saved_publication = None
        self._query_publication = None
        if type(derived_cache_bytes) is not int or derived_cache_bytes < 0:
            raise ValueError("invalid Catalog derived cache budget")
        self.derived_cache_bytes = derived_cache_bytes
        self._derived_hits = self._derived_builds = self._derived_bypasses = 0
        self._derived_bytes = 0
        self.lock = threading.RLock()
        self.state = "unknown"
        self._durable_initialized = False
        self._durable_summary = None
        self._durable_fetched_at = None

    def _publication(self, result):
        """Attach persistence facts independently of the latest refresh attempt."""
        metadata = deepcopy(result[1])
        metadata["change_summary_saved"] = metadata["change_summary"] == self._durable_summary
        metadata["last_successful_sync_at"] = (
            datetime.fromtimestamp(self._durable_fetched_at, timezone.utc).isoformat()
            if self._durable_fetched_at is not None else None)
        return CatalogResult(result[0], metadata, result.info)

    def _publications(self):
        publications = []
        for publication in (self.saved_publication, self._query_publication):
            if publication is not None and all(publication is not old for old in publications):
                publications.append(publication)
        return publications

    def _limit_derived(self, preferred):
        publications = self._publications()
        self._derived_bytes = retained_size(*(p.variants for p in publications if p.variants))
        # Keep the just-requested publication if it fits; old query snapshots may
        # still exist, but their reconstructible derivatives need not be retained.
        for publication in sorted(publications, key=lambda p: p is preferred):
            if self._derived_bytes <= self.derived_cache_bytes:
                break
            publication.variants.clear()
            self._derived_bypasses += 1
            self._derived_bytes = retained_size(*(p.variants for p in publications if p.variants))

    def _new_publication(self, snapshot, *, stale=False, authorized=False):
        snapshot = _visible_snapshot(snapshot)
        result = validate(snapshot, self.clock(), stale=stale,
                          public_snapshot=(self.saved or {}) if authorized else None)
        self._derived_builds += 1
        publication = CatalogPublication(snapshot, hashlib.sha256(encoded(snapshot)).hexdigest(),
                                         {} if authorized else {stale: result}, authorized)
        return publication, result

    def _derived(self, publication, *, stale=False):
        # Currentness still requires the caller's identity probe; the timestamp
        # check also remains live when a previously validated snapshot is reused.
        validate_timestamp(publication.snapshot, self.clock())
        if stale in publication.variants:
            self._derived_hits += 1
            return publication.variants[stale]
        result = validate(publication.snapshot, self.clock(), stale=stale)
        self._derived_builds += 1
        publication.variants[stale] = result
        self._limit_derived(publication)
        return result

    @staticmethod
    def _retime_songs(snapshot, region, sibling):
        # TW, KR and EN share the international catalog. Only song publication
        # dates are preformatted. Keep all other record graphs shared.
        records, metadata = sibling
        doc = snapshot['documents'][region.catalog]
        songs = []
        for song in records[0]:
            if str(song.id) not in doc['songs']:
                songs.append(song)
                continue
            dates = availability(doc['songs'][str(song.id)], song.charts, doc.get('events', {}),
                                 sibling.info.activities, zone=region.tz, server=region.catalog)
            songs.append(replace(song, catalog={**song.catalog, **dates}))
        return CatalogResult(CatalogRecords((songs, *records[1:])), metadata, sibling.info)

    def regional_result(self, publication, region, *, stale):
        """The publication is captured by the caller before leaving the access scope."""
        key = (region.code, stale)
        cached = publication.variants.get(key)
        if cached is not None:
            return cached
        snapshot = publication.snapshot
        sibling = publication.variants.get((region.catalog, stale))
        try:
            if sibling is None:
                result = _convert_publication(snapshot, snapshot["fetched_at"], stale=stale, region=region,
                                              public_snapshot=(self.saved or {}) if publication.authorized else None)
            else:
                result = self._retime_songs(snapshot, region, sibling)
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            raise DataError("Regional catalog unavailable") from exc
        # A background refresh can hold this lock across network I/O. Do not queue
        # local queries behind it or retain derivatives of a retired/private release.
        if not publication.authorized and self.lock.acquire(blocking=False):
            try:
                if any(p is publication for p in self._publications()):
                    publication.variants.setdefault((region.catalog, stale), result)
                    result = publication.variants.setdefault(key, result)
                    self._limit_derived(publication)
            finally:
                self.lock.release()
        return result

    def _saved_result(self, *, stale=False):
        publication = self.saved_publication
        if publication is None or publication.snapshot is not self.saved:
            publication, result = self._new_publication(self.saved, stale=stale)
            self.saved, self.saved_publication = publication.snapshot, publication
            self._limit_derived(publication)
            return result
        return self._derived(publication, stale=stale)

    def cache_metrics(self):
        with self.lock:
            publications = self._publications()
            return {"publications": len(publications),
                    "variants": sum(len(p.variants) for p in publications),
                    "retained_bytes": self._derived_bytes, "byte_limit": self.derived_cache_bytes,
                    "hits": self._derived_hits, "builds": self._derived_builds,
                    "bypasses": self._derived_bypasses}

    def _read_envelope(self):
        if self.path.stat().st_size > MAX_BYTES:
            raise ValueError("Catalog cache size limit")
        envelope = decode_json(self.path.read_bytes())
        saved = envelope["snapshot"]
        if hashlib.sha256(encoded(saved)).hexdigest() != envelope["sha256"]:
            raise ValueError("Catalog cache checksum mismatch")
        _restore_gacha(saved)
        _restore_metrics(saved)
        return saved

    def _read(self):
        saved = _visible_snapshot(self._read_envelope())
        validate(saved, self.clock())
        return saved

    def _restore_publication(self):
        try:
            saved = self._read_envelope()
            stale = self.state == "stale" or not 0 <= self.clock() - saved["fetched_at"] < self.ttl
            publication, _ = self._new_publication(saved, stale=stale)
        except ERRORS:
            return None
        self.saved, self.saved_publication = publication.snapshot, publication
        return publication

    def _read_public_snapshot(self):
        try:
            return self._read()
        except ERRORS:
            return None

    def public_snapshot(self, *, ensure_current=False):
        with self.lock:
            return self.saved

    def public_snapshot_for(self, publication, *, ensure_current=False):
        """Use only anonymous artwork sources matching this query's JP and intl identities."""
        if publication is None:
            return None
        if not publication.authorized:
            return publication.snapshot
        identities = publication.snapshot["identities"]
        cached = self._read_public_snapshot()
        if cached and cached["identities"] == identities:
            return cached
        if ensure_current:
            try:
                with self.lock:
                    candidate = _visible_snapshot(self._collect())
                if candidate["identities"] == identities:
                    validate(candidate, self.clock())
                    return candidate
            except ERRORS:
                pass
        return None

    def _write(self, saved):
        body = _cache_body(saved)
        checksum = hashlib.sha256(body).hexdigest().encode("ascii")
        prefix = b'{"sha256":"' + checksum + b'","snapshot":'
        if len(prefix) + len(body) + 1 > MAX_BYTES:
            raise ValueError("Catalog cache size limit")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(prefix)
                stream.write(body)
                stream.write(b"}")
            os.replace(temporary, self.path)
            digest = hashlib.sha256(prefix)
            digest.update(body)
            digest.update(b"}")
            return digest.digest()
        finally:
            temporary.unlink(missing_ok=True)

    def _disk_matches(self, expected):
        # Verify the exact public envelope without reconstructing the document tree.
        if expected is None or not self.path.is_file() or self.path.stat().st_size > MAX_BYTES:
            return False
        digest = hashlib.sha256()
        with self.path.open("rb") as stream:
            for block in iter(lambda: stream.read(256 * 1024), b""):
                digest.update(block)
        return digest.digest() == expected

    def _access(self):
        if self.token_file is None:
            return None
        try:
            return check_access(self.token_file)
        except ERRORS as exc:
            logger.warning("Haneoka 授权不可用，读取公开目录；reason=%s", _failure_reason(exc))
            return None

    def authorized_catalog(self):
        """Borrow the last verified in-memory view, never stale or from disk."""
        catalog = self._authorized
        if catalog is None or self.token_file != catalog.token_file:
            return None
        checked_at = catalog.result[1].get("identity_checked_at", catalog.publication.snapshot["fetched_at"])
        if 0 <= self.clock() - checked_at < self.ttl:
            return catalog
        return None

    def _invalidate_other_release(self, identities):
        if self._authorized is not None and self._authorized.publication.snapshot["identities"] != identities:
            self._authorized = None

    def refresh_authorized(self, *, current=None, renew=False):
        """Refresh independently of public storage; reuse only after a fresh access and release check."""
        with self.lock:
            access = self._access()
            if access is None:
                self._authorized = None
                return None
            prior = self.authorized_catalog()
            if prior is not None and prior.access_key != access.key:
                self._authorized = prior = None
            if (current is not None and prior is not None and prior.publication.snapshot["identities"] == current
                    and not _needs_intl_upgrade(prior.publication.snapshot["documents"]["intl"])):
                if renew:
                    # Only the scheduled owner renews, after a new access check.
                    # Never change the snapshot or its original fetch timestamp.
                    records, metadata = prior.result
                    refreshed = CatalogResult(records, {**metadata, "identity_checked_at": self.clock()},
                                              prior.result.info)
                    self._authorized = prior = replace(prior, result=refreshed)
                return prior
            try:
                candidate = self._collect(access.fetcher())
                if _needs_awake_upgrade(candidate["documents"]["jp"]):
                    raise ValueError("Incomplete member awakening data")
                if current is not None and candidate["identities"] != current:
                    raise ValueError("Haneoka response identity mismatch")
                candidate["change_summary"] = added_since(prior.publication.snapshot if prior else None, candidate)
                publication, result = self._new_publication(candidate, authorized=True)
            except ERRORS as exc:
                self._authorized = None
                logger.warning("Haneoka 授权目录刷新失败，读取公开目录；reason=%s", _failure_reason(exc))
                return None
            result[1].update(change_summary_saved=False, last_successful_sync_at=None,
                             authorized_snapshot=publication.fingerprint)
            self._authorized = AuthorizedCatalog(self.token_file, access.key, publication, result)
            return self._authorized

    def _character_roster(self, ident, people, get):
        server = ident["server"]
        for publication in self._publications():
            saved = publication.snapshot
            previous = saved["documents"][server]
            roster = previous.get("masterCharacterRoster")
            if saved["identities"][server] != ident or not roster:
                continue
            try:
                flags = character_flags(roster, ident)
            except ValueError:
                continue
            if people.keys() == {str(cid) for cid in flags}:
                return roster
        master = get(server, "team-builder", ident)
        if not isinstance(master, dict) or master.get("schema") != "haneoka-team-builder-data-v1":
            raise ValueError("invalid character master")
        roster = master.get("masterCharacterRoster")
        flags = character_flags(roster, ident)
        if master.get("identity") != roster["identity"]:
            raise ValueError("character master identity mismatch")
        rows = [{"id": cid, "isNonPlayable": flag} for cid, flag in flags.items() if str(cid) in people]
        if not rows:
            raise ValueError("no matching character availability")
        return {"identity": {k: ident[k] for k in ("server", "releaseId", "sourceId")},
                "sourceTable": "MasterCharacter", "status": "complete", "rows": rows}

    @public_http_scope()
    def _collect(self, authorized_fetch=None):
        started, total = time.monotonic(), 0
        optional_deadline = None
        budget_lock = threading.Lock()
        identities, documents, histories, song_counts = {}, {}, {}, {}

        def get(server, resource, ident=None, ids=(), *, page=()):
            nonlocal total
            if time.monotonic() - started > 150:
                raise ValueError("Catalog refresh deadline")
            query = [("release", ident["releaseId"])] if ident else [("projection", "identity")]
            query += [("id", key) for key in ids]
            query.extend(page)
            url = f"{ORIGIN}/api/v1/servers/{server}/{resource}?{urlencode(query)}"
            fetch = authorized_fetch if authorized_fetch is not None and ident else self.fetch
            timeout = 20 if optional_deadline is None else optional_deadline - time.monotonic()
            if resource == "team-builder":
                # This is always a separate public roster, never a resource-credential request.
                url = f"{ORIGIN}/api/v1/team-builder/{server}?" + urlencode({"release": ident["releaseId"], "v": 7})
                fetch = self.fetch
                timeout = min(12, started + 150 - time.monotonic())
            if timeout <= 0:
                raise ValueError("Catalog refresh deadline")
            limit = 8_000_000
            if optional_deadline is not None:
                limit = min(limit, MAX_DOWNLOAD_BYTES - total)
                if limit <= 0:
                    raise ValueError("Catalog download budget")
            raw, headers = fetch(url, limit, timeout)
            with budget_lock:
                total += len(raw)
                if len(raw) > limit or total > MAX_DOWNLOAD_BYTES:
                    raise ValueError("Catalog download budget")
            value = decode_json(raw)
            check_headers(headers, ident or identity(value, server))
            return value

        def fetch_entities(server, resource, ident, ids, batch_size):
            entities = {}
            for offset in range(0, len(ids), batch_size):
                requested = ids[offset:offset + batch_size]
                batch = get(server, resource, ident, requested)
                items = batch.get("items")
                if (batch.get("missing") != [] or not isinstance(items, dict)
                        or set(items) != set(requested)):
                    raise ValueError("incomplete Catalog batch")
                entities.update(items)
            return entities

        for server in ("jp", "intl"):
            ident = identities[server] = identity(get(server, "release"), server)
            catalog = get(server, "catalog", ident)
            if catalog.get("server") != server or catalog.get("sourceId") != ident["sourceId"]:
                raise ValueError("Catalog identity mismatch")
            song_counts[server] = integer(catalog["resources"]["songs"]["count"], 1, 5000)

            @public_http_scope()
            def collection(resource):
                spec = catalog["resources"][resource]
                count = integer(spec["count"], 1, 5000)
                rows = get(server, resource, ident)
                if not isinstance(rows, dict) or not 0 < len(rows) <= count:
                    raise ValueError("incomplete Catalog index")
                for key, row in rows.items():
                    if key != str(integer(row[ENTITIES[resource]], 1)):
                        raise ValueError("Catalog index identity mismatch")
                if len(rows) != count:
                    # The manifest counts storage rows. Guest visibility can filter
                    # both index and page results while leaving the storage total.
                    if (spec.get("access") != f"api/v1/catalog/{resource}/access.json"
                            or spec.get("entities", {}).get("algorithm") != "fnv1a32-mod-256"
                            or spec["entities"].get("count") != count):
                        raise ValueError("incomplete Catalog index")
                    _check_visible_index(
                        rows, count, ident, ENTITIES[resource],
                        lambda page: get(server, resource, ident, page=page),
                    )
                    # The shared snapshot's count describes its validated rows.
                    spec["count"] = len(rows)
                if resource in {"songs", "cards", "support-cards"}:
                    rows = fetch_entities(server, resource, ident, sorted(rows), 100)
                return resource, rows

            with ThreadPoolExecutor(max_workers=3) as pool:
                docs = dict(pool.map(collection, ENTITIES))
            docs["catalog"] = catalog
            if server == "jp" and "song-meta" in catalog["resources"]:
                _song_metadata(docs, song_counts[server], get(server, "song-meta", ident))
            docs["skill-reference"] = get(server, "skill-reference", ident)
            docs["ui-marks"] = get(server, "ui-marks", ident)
            progression = get(server, "progression", ident)
            docs["progression"] = {k: progression[k] for k in ("memberCardLevels", "memberCardRanks", "supportCardLevels", "supportCardRanks")}
            docs["progression"].update({k: progression.get(k,[]) for k in ("memberCardLevelLimits","playerRanks")})
            docs["progression"]["memberCardAwake"] = progression.get("memberCardAwake", [])
            events=get(server,'events',ident)
            event_ids=[str(integer(int(key),1)) for key,row in events['entries'].items() if row.get('kind')=='game-event']
            if len(event_ids)>5000:raise ValueError('Event collection size limit')
            docs['events'] = fetch_entities(server, 'events', ident, event_ids, EVENT_BATCH_SIZE)
            gacha = get(server, 'gacha', ident)
            docs['gacha'] = gacha['entries']
            histories[server] = gacha.get("history")
            documents[server] = docs
        snapshot = {"schema": 1, "source": SOURCE, "fetched_at": self.clock(), "identities": identities, "documents": documents}
        authorized = self.authorized_catalog() if authorized_fetch is not None else None
        # Access is checked before _collect. Never fill an anonymous collection
        # from an authorized one, even if the server's release has not changed.
        prior = self.saved if authorized_fetch is None else (authorized.publication.snapshot if authorized else None)
        for server, docs in documents.items():
            optional_deadline = min(started + 150, time.monotonic() + GACHA_TIMEOUT)
            ident = identities[server]
            previous = prior["documents"][server] if prior and prior["identities"][server] == ident else {}
            if server == "intl":
                _intl_metrics(docs, previous, ident, song_counts[server], get)
            if _needs_gacha_upgrade(docs):
                details = previous.get("gacha-details")
                if details and previous.get("gacha") != _visible_relations(docs)["gacha"]:
                    details = None
                records = ()
                if details and server == "jp":
                    records = (authorized.result if authorized else self._saved_result()).info.gachas
                docs["gacha-details"] = _gacha_details(ident, docs["gacha"], histories[server], get, details, records)
            try:
                _exchange_details(docs, ident, get)
            except ERRORS as exc:
                if previous.get("event-shops") and docs["events"].keys() == previous["events"].keys():
                    docs["event-shops"] = previous["event-shops"]
                logger.warning("%s 可选兑换资料未获取；reason=%s", server, _failure_reason(exc))
            try:
                docs["masterCharacterRoster"] = self._character_roster(ident, docs["characters"], get)
            except ERRORS as exc:
                logger.warning("%s 角色可用标志未获取；reason=%s", server, _failure_reason(exc))
        return snapshot

    def _can_reuse_scheduled(self, guest_version):
        publication = self.saved_publication
        if (guest_version is None or publication is None or publication.authorized
                or self.saved is not publication.snapshot or publication.guest_version != guest_version
                or self.state not in ("fresh", "cached") or self.ttl <= 0):
            return False
        if not 0 <= self.clock() - self.saved["fetched_at"] <= min(self.ttl, 1800):
            return False
        docs = self.saved["documents"]
        if (_needs_awake_upgrade(docs["jp"]) or _needs_gacha_upgrade(docs["jp"])
                or _needs_intl_upgrade(docs["intl"])):
            return False
        return (self._disk_matches(publication.disk_digest)
                and self.probe_identities() == self.saved["identities"])

    @public_http_scope()
    def _scheduled_load(self):
        """Reuse at most the next half-hour slot. Full fetch times stay truthful."""
        guest_version = None
        try:
            raw, _ = self.fetch(f"{ORIGIN}/api/v1/content-visibility", 131_072, 12)
            view = decode_json(raw)
            if (isinstance(view, dict) and view.get("group") == "guest"
                    and type(view.get("version")) is int):
                guest_version = view["version"]
            reusable = self._can_reuse_scheduled(guest_version)
        except ERRORS as exc:
            reusable = False
            logger.warning("Catalog revalidation failed; fetching full release reason=%s", _failure_reason(exc))
        if reusable:
            result = self._publication(self._saved_result())
            result[1]["identity_checked_at"] = self.clock()
            self.state = "cached"
            return result
        result = self.load(refresh=True)
        if self.state == "fresh":
            self.saved_publication.guest_version = guest_version
        return result

    def load_with_info(self, refresh=False, *, prefer_public_cache=False, scheduled=False):
        """Capture converted facts from the same committed source snapshot as cards."""
        with self.lock:
            if scheduled:
                result = self._scheduled_load()
            else:
                result = self.load(prefer_public_cache=True) if prefer_public_cache and not refresh else self.load(refresh)
            return result[0], result[1], result.info

    @public_http_scope()
    def probe_identities(self):
        with self.lock:
            current={}
            for server in ('jp','intl'):
                raw,headers=self.fetch(f'{ORIGIN}/api/v1/servers/{server}/release?projection=identity',512000,20)
                current[server]=identity(decode_json(raw),server)
                check_headers(headers,current[server])
            self._invalidate_other_release(current)
            return current

    def metrics_documents(self, server, current):
        """Capture already-published source documents for an independently checked identity.

        Published snapshots are replaced, never mutated. Capture references without
        waiting for a background refresh; the Meta consumer revalidates its contract.
        """
        for publication in (self._query_publication, self.saved_publication):
            if publication is None or publication.authorized:
                continue
            snapshot = publication.snapshot
            if snapshot['identities'][server] == current:
                return snapshot['documents'][server]
        return None

    def current_with_info(self):
        _, result = self.current_query_publication()
        return result[0], result[1], result.info

    @public_http_scope()
    def current_query_publication(self, *, allow_unpublished=False):
        """Return the verified publication together with records derived from that same snapshot."""
        with self.lock:
            try:
                current = self.probe_identities()
            except ERRORS:
                if allow_unpublished is True:
                    self._authorized = None
                raise
            if allow_unpublished is True and self.token_file is not None:
                catalog = self.refresh_authorized(current=current)
                if catalog is not None:
                    result = catalog.result
                    metadata = deepcopy(result[1])
                    metadata['identity_checked_at'] = self.clock()
                    return catalog.publication, CatalogResult(result[0], metadata, result.info)
            # A query-only refresh never updates the on-disk catalog. An incomplete
            # projection must not preempt a repaired result at the same release.
            def reusable(snapshot):
                return (snapshot is not None and snapshot["identities"] == current
                        and not _needs_awake_upgrade(snapshot["documents"]["jp"])
                        and not _needs_intl_upgrade(snapshot["documents"]["intl"]))

            if reusable(self.saved):
                result = self._saved_result()
                publication = self.saved_publication
            elif self._query_publication is not None and reusable(self._query_publication.snapshot):
                publication = self._query_publication
                result = self._derived(publication)
            else:
                publication, result = self._new_publication(self._collect())
            if self._query_publication is not publication:
                self._query_publication = publication
                self._limit_derived(publication)
            published = self._publication(result)
            published[1]['identity_checked_at'] = self.clock()
            return publication, published

    def synchronize_with_info(self, force=False):
        """Explicit administration refresh; separates publication from durable success."""
        with self.lock:
            if self.saved is None:
                try:
                    self.saved = self._read()
                except ERRORS:
                    pass
            before = self.saved
            prior_ids = {name: _catalog_ids(before, name) for name in CHANGE_RESOURCES} if before else None
            previous_version = {s: v['releaseId'] for s,v in before['identities'].items()} if before else None
            result_code = None
            stage = 'identity' if not force else 'catalog'
            try:
                if not force:
                    current = self.probe_identities()
                    same = before is not None and all(
                        all(before['identities'][s][k] == current[s][k] for k in ('releaseId','sourceId')) for s in ('jp','intl'))
                    # Older projections discarded awakening data. Refresh once, even if the
                    # upstream identity did not move, and keep the prior publication on error.
                    jp = before["documents"]["jp"] if before else {}
                    if (same and not _needs_awake_upgrade(jp) and not _needs_gacha_upgrade(jp)
                            and not _needs_intl_upgrade(before["documents"]["intl"])):
                        self._saved_result()
                        try:
                            disk_valid = (self._disk_matches(self.saved_publication.disk_digest)
                                          or self._read() == persistent_snapshot(before))
                        except ERRORS:
                            disk_valid = False
                        if not disk_valid:
                            stage = 'persistence'
                            self.saved_publication.disk_digest = self._write(before)
                        self._durable_fetched_at = before['fetched_at']
                        self._durable_summary = before.get('change_summary')
                        self.state, result_code = 'cached', 'upstream_unchanged'
                if result_code is None:
                    stage = 'catalog'
                    self.load(refresh=True)
                    result_code = {'fresh':'synchronized','unsaved':'updated_unsaved','stale':'refresh_failed_cached'}.get(self.state, 'no_available_data')
            except ERRORS:
                if stage == 'persistence' and self.saved is not None:
                    self.state, result_code = 'unsaved', 'updated_unsaved'
                else:
                    self.state, result_code = ('stale','refresh_failed_cached') if self.saved else ('unknown','no_available_data')
            summary = {'code':result_code,'stage':stage,'before_version':previous_version,
                       'after_version':{s:v['releaseId'] for s,v in self.saved['identities'].items()} if self.saved else None,
                       'persisted':self.saved is not None
                       and self._durable_fetched_at == self.saved['fetched_at'],
                       'published':result_code in ('synchronized','updated_unsaved'),'data_available':self.saved is not None,
                       'added_counts':None,'checked_at':self.clock()}
            if self.saved is None:
                return None, None, None, summary
            published = self._publication(self._saved_result(stale=self.state=='stale'))
            records, metadata = published
            info = published.info
            if prior_ids is not None:
                summary['added_counts'] = {name: len(_catalog_ids(self.saved, name) - prior_ids[name]) for name in CHANGE_RESOURCES}
            return records, metadata, info, summary

    def load(self, refresh=False, *, prefer_public_cache=False):
        with self.lock:
            restored = self._restore_publication() if self.saved is None else None
            if not self._durable_initialized:
                if self.saved is not None:
                    self._durable_summary = self.saved.get("change_summary")
                    self._durable_fetched_at = self.saved["fetched_at"]
                self._durable_initialized = True
            now = self.clock()
            public_start = prefer_public_cache and not refresh
            fresh = self.saved is not None and 0 <= now - self.saved["fetched_at"] < self.ttl
            if not refresh and self.saved and (public_start or
                    (fresh and not _needs_intl_upgrade(self.saved["documents"]["intl"]))):
                stale = self.state == "stale" or not fresh
                result = self._saved_result(stale=stale)
                if restored is not None:
                    self._limit_derived(restored)
                if stale:
                    self.state = "stale"
                if self.state not in {"unsaved", "stale"}:
                    self.state = "cached"
                return self._publication(result)
            if restored is not None:
                self._limit_derived(restored)
            try:
                candidate = self._collect()
                candidate["change_summary"] = added_since(self.saved, candidate)
                jp = candidate["documents"]["jp"]
                if _needs_awake_upgrade(jp):
                    raise ValueError("Incomplete member awakening data")
                _fit_cache(candidate)
                publication, result = self._new_publication(candidate)
                candidate = publication.snapshot
                self._invalidate_other_release(candidate["identities"])
                # A query may have borrowed the outgoing graph or fetched this
                # release first. Active readers already own their references.
                query = self._query_publication
                if query is self.saved_publication or (
                        query is not None and query.snapshot["identities"] == candidate["identities"]):
                    self._query_publication = None
                self.saved, self.saved_publication = candidate, publication
                self._limit_derived(publication)
            except ERRORS as exc:
                self._authorized = None
                logger.warning("Haneoka 公开目录刷新失败；reason=%s", _failure_reason(exc))
                if self.saved is None:
                    self.state = "unknown"
                    raise DataError("Haneoka 主资料同步失败，且无已验证缓存") from exc
                self.state = "stale"
                return self._publication(self._saved_result(stale=True))
            self.state = "fresh"
            try:
                publication.disk_digest = self._write(candidate)
            except ERRORS as exc:
                logger.warning("Haneoka 公开目录保存失败；reason=%s", _failure_reason(exc))
                self.state = "unsaved"
            else:
                self._durable_summary = candidate["change_summary"]
                self._durable_fetched_at = candidate["fetched_at"]
            return self._publication(result)
