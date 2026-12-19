# L3
# Input: server, public MoeNotes endpoints, an isolated cache directory and injectable transport/clocks.
# Output: captured scores and public player/profile/deck fields preserve response positions.
# Pos: Data / MoeNotes challenge rankings; see L2-2.md.
# Effects: bounded anonymous HTTPS GETs and isolated cache writes; configured tracker writes history only from sampling; no startup I/O or QQ.
"""On-demand challenge rankings. Event points and permanent song records are never read."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

API = "https://api.bdon.moe/api/v1"
META = "https://metadata.bdon.moe"
ASSETS = "https://assets.bdon.moe"
# Internal keys follow the upstream API/assets/cache; public hk maps to tw at query entry.
SERVERS = {"jp": ("日服", 9, "jp", "ja"), "tw": ("国服", 8, "hk-tw-mo", "zh-Hant"),
           "kr": ("韩服", 9, "kr", "ko"), "en": ("英服", 0, "en", "en")}
_NETWORK_SLOTS = threading.BoundedSemaphore(3)
_TABLES = ("MasterEvent", "MasterChallengeMusic", "MasterLiveMusic", "MasterText", "MasterStoryChapter")
ACTIVITY_STALE_NOTE = "当前活动使用同源旧快照，活动状态可能变化。"
_TRACKER_ACTIVITY_FALLBACK = "当前活动接口暂不可用，使用短期旧快照"
_TRACKER_ACTIVITY_STALE = "来源将活动快照标记为陈旧"


class SourceError(Exception):
    def __init__(self, code: str, retry_after: float = 30):
        super().__init__(code)
        self.code, self.retry_after = code, max(1, retry_after)


def _retry_after(value: str, now: float) -> float:
    try:
        seconds = float(value)
        return seconds if math.isfinite(seconds) else 30
    except ValueError:
        try:
            return max(1, parsedate_to_datetime(value).timestamp() - now)
        except (ValueError, TypeError, OverflowError):
            return 30


def public_get(url: str, timeout: float) -> tuple[bytes, dict[str, str]]:
    """No credentials, redirects or retries. Total timeout includes the body."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {"api.bdon.moe", "metadata.bdon.moe", "assets.bdon.moe"}:
        raise SourceError("invalid_url")
    async def get():
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout),
                                         trust_env=False) as session:
            async with session.get(url, allow_redirects=False) as response:
                headers = {k.lower(): v for k, v in response.headers.items()}
                if response.status != 200:
                    code = "not_found" if response.status == 404 else "rate_limited" if response.status == 429 else "upstream"
                    if response.status not in {404, 429}:
                        try:
                            error = json.loads(await response.content.read(65536)).get("error", {})
                            if isinstance(error, dict) and error.get("kind") == "pending":
                                code = "pending"
                        except (ValueError, AttributeError, UnicodeError):
                            pass
                    raise SourceError(code, _retry_after(headers.get("retry-after", "30"), time.time()))
                chunks, size = [], 0
                async for chunk in response.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > 8_000_000:
                        raise SourceError("too_large")
                    chunks.append(chunk)
                return b"".join(chunks), headers
    try:
        return asyncio.run(get())
    except SourceError:
        raise
    except Exception as exc:
        raise SourceError("network") from exc


def _id(value) -> str:
    result = str(value)
    if not re.fullmatch(r"[0-9]{1,20}", result):
        raise SourceError("invalid_identity")
    return result


def _ms(value) -> int | None:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    return value if type(value) is int and 0 < value < 253402300799000 else None


def source_timestamp(value) -> int | None:
    return _ms(value)


def _player_id(value) -> str | None:
    """Keep the public decimal ID losslessly, never coerce floats or booleans."""
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value) and int(value) > 0 else None


def _player_name(value) -> str | None:
    """Accept a bounded public name; neutralize line/control injection without guessing."""
    if not isinstance(value, str) or len(value) > 80:
        return None
    value = ''.join(' ' if ch.isspace() else ch for ch in value
                    if unicodedata.category(ch) not in {'Cs'} and unicodedata.bidirectional(ch) not in
                    {'LRE','RLE','LRO','RLO','PDF','LRI','RLI','FSI','PDI'}
                    and (ch.isspace() or unicodedata.category(ch) != 'Cc'))
    return re.sub(r'\s+', ' ', value).strip() or None


def player_identity(ident, name) -> tuple[str | None, str | None]:
    """Normalize the public ID/name pair for live snapshots and persisted observations."""
    return _player_id(ident), _player_name(name)


def _ranking_number(value, *, identifier=False):
    if identifier and isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value):
        value = int(value)
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        return None
    return value if not identifier or value > 0 else None


_PROFILE_HOSTS = {
    "jp": "static.bang-dream-on.jp",
    "tw": "l14-prod-hk-patch-sirius.gamerfusiontech.com",
    "en": "l14-prod-sg-patch-sirius.bilibiligame.net",
    "kr": "l14-prod-sg-patch-sirius.bilibiligame.net",
}


def _profile_image_url(value, server=None):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parts = urlsplit(value)
        hosts = {_PROFILE_HOSTS[server]} if server in _PROFILE_HOSTS else set(_PROFILE_HOSTS.values())
        if (parts.scheme != "https" or parts.hostname not in hosts or parts.username or parts.password
                or parts.port is not None or parts.query or parts.fragment or not parts.path.startswith("/")
                or "\\" in parts.path or ".." in parts.path.split("/")):
            return None
        return value
    except ValueError:
        return None


def ranking_player_detail(row, server=None):
    """Project public same-row profile and high-score deck fields."""
    if not isinstance(row, dict):
        return None
    player = row.get("playerData") if isinstance(row.get("playerData"), dict) else {}
    favorite = player.get("favoriteMemberCard") if isinstance(player.get("favoriteMemberCard"), dict) else {}
    deck = row.get("highScoreDeck") if isinstance(row.get("highScoreDeck"), dict) else {}
    def growth(value):
        number = _ranking_number(value)
        return number if number is not None and number <= 5 else None
    detail = {
        "rankExp": _ranking_number(player.get("rankExp")),
        "favoriteMemberCardId": _ranking_number(favorite.get("cardId"), identifier=True),
        "favoriteMemberExp": _ranking_number(favorite.get("exp")),
        "favoriteMemberAwakeCount": growth(favorite.get("awakeCount")),
        "favoriteMemberRank": growth(favorite.get("cardRank")),
        "totalPower": _ranking_number(deck.get("totalPower")),
        "cards": [],
        "profileId": _player_id(player.get("profileId")),
        "profileCard": None,
    }
    profile = player.get("profileCard")
    if isinstance(profile, dict):
        urls = profile.get("thumbnailUrl", [])
        if not isinstance(urls, list) or len(urls) > 10:
            urls = []
        detail["profileCard"] = {
            "name": _player_name(profile.get("name")),
            "slot": _ranking_number(profile.get("slot")),
            "thumbnailUrls": [_profile_image_url(url, server) for url in urls],
        }
    cards = deck.get("cards")
    if not isinstance(cards, list) or len(cards) > 5:
        return detail
    slots = set()
    for card in cards:
        if not isinstance(card, dict):
            detail["cards"] = []
            return detail
        slot = card.get("slotIndex", 0)
        if type(slot) is not int or slot not in range(5) or slot in slots:
            detail["cards"] = []
            return detail
        slots.add(slot)
        member = card.get("memberCard") if isinstance(card.get("memberCard"), dict) else {}
        support = card.get("supportCard") if isinstance(card.get("supportCard"), dict) else {}
        detail["cards"].append({
            "slot": slot,
            "memberCardId": _ranking_number(member.get("cardId"), identifier=True),
            "memberExp": _ranking_number(member.get("exp")),
            "memberAwakeCount": growth(member.get("awakeCount")),
            "memberRank": growth(member.get("cardRank")),
            "supportCardId": _ranking_number(support.get("cardId"), identifier=True),
            "supportExp": _ranking_number(support.get("exp")),
            "supportRank": growth(support.get("rank")),
        })
    detail["cards"].sort(key=lambda card: card["slot"])
    return detail


def valid_ranking_detail(detail, server=None):
    if not isinstance(detail, dict):
        return False
    scalar = {"rankExp", "favoriteMemberCardId", "favoriteMemberExp", "favoriteMemberAwakeCount",
              "favoriteMemberRank", "totalPower"}
    card_keys = {"slot", "memberCardId", "memberExp", "memberAwakeCount", "memberRank",
                 "supportCardId", "supportExp", "supportRank"}
    if set(detail) - (scalar | {"cards", "profileId", "profileCard"}):
        return False
    def valid_number(key, value):
        if value is None:
            return True
        if type(value) is not int or not 0 <= value <= 2**53 - 1:
            return False
        if key.endswith("Id") and value == 0:
            return False
        return not (key.endswith("Rank") or key.endswith("AwakeCount")) or value <= 5
    if any(not valid_number(key, value) for key, value in detail.items() if key in scalar):
        return False
    profile_id = detail.get("profileId")
    if profile_id is not None and _player_id(profile_id) != profile_id:
        return False
    profile = detail.get("profileCard")
    if profile is not None:
        if not isinstance(profile, dict) or set(profile) != {"name", "slot", "thumbnailUrls"}:
            return False
        if profile["name"] is not None and _player_name(profile["name"]) != profile["name"]:
            return False
        if not valid_number("slot", profile["slot"]):
            return False
        urls = profile["thumbnailUrls"]
        if not isinstance(urls, list) or len(urls) > 10 or any(url is not None and _profile_image_url(url, server) != url for url in urls):
            return False
    cards = detail.get("cards", [])
    if not isinstance(cards, list) or len(cards) > 5:
        return False
    slots = []
    for card in cards:
        if not isinstance(card, dict) or set(card) - card_keys or type(card.get("slot")) is not int or card["slot"] not in range(5):
            return False
        if any(not valid_number(key, value) for key, value in card.items() if key != "slot"):
            return False
        slots.append(card["slot"])
    return slots == sorted(set(slots))


def display_time(value: int | None, server: str, *, date: bool = True) -> str:
    if value is None:
        return "未知"
    zone = timezone(timedelta(hours=SERVERS[server][1]))
    return datetime.fromtimestamp(value / 1000, zone).strftime("%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S")


def zone_label(server: str) -> str:
    offset = SERVERS[server][1]
    return f"UTC+{offset:02d}:00" if offset else "UTC"


@dataclass(frozen=True)
class EventSong:
    challenge_id: str
    music_id: str
    title: str
    names: tuple[str, ...] = ()
    jacket: str = ""
    enabled: bool = True
    collect_status: str = "unknown"
    position_source: str = ""
    effective_start_ms: int | None = None
    effective_end_ms: int | None = None


@dataclass(frozen=True)
class EventSnapshot:
    server: str
    event_id: str
    title: str
    status: str
    start_ms: int | None
    end_ms: int | None
    songs: tuple[EventSong, ...]
    banner: str = ""
    metadata_version: str = "unknown"
    asset_version: str = "unknown"
    catalog: tuple[tuple[str, tuple[str, ...]], ...] = ()
    notes: tuple[str, ...] = ()
    source: str = "tracker"
    challenge_order_verified: bool = True
    total_ranking_enabled: bool | None = None  # Explicit normalized capability; never inferred from raw flags.
    api_start_ms: int | None = None
    api_end_ms: int | None = None
    provider: str | None = None

    @property
    def stale(self) -> bool:
        return any(note in self.notes for note in (
            ACTIVITY_STALE_NOTE, _TRACKER_ACTIVITY_FALLBACK, _TRACKER_ACTIVITY_STALE))


@dataclass(frozen=True)
class EventRankingFormat:
    """Verified per-event capability, independent of ranking transport availability."""
    total_enabled: bool | None = None

    @property
    def total_status(self):
        if self.total_enabled is True:
            return '本期设有综合分数榜；综合榜数据暂未接入。'
        if self.total_enabled is False:
            return '该期未开放综合分数榜。'
        return '该期是否开放综合分数榜尚未确认；当前仅支持已接入的单曲榜。'


def event_ranking_format(event: EventSnapshot) -> EventRankingFormat:
    """Reviewed JP rules; never infer total ranking from eventType/disabled flags.

    Evidence: JP 1.1.0 notice 75, Halloween notice 77, MasterEvent,
    MasterChallengeMusic and MasterChallengeMusicTotalRankingReward at
    1.1.0.100/374f6731b9e37377975ad5fad0e6f56a (2026-10-28).
    Match the entire identity so reused IDs/changed song sets remain unknown.
    These declarations do not manufacture a total-ranking endpoint or scores.
    """
    if type(event.total_ranking_enabled) is bool:
        return EventRankingFormat(event.total_ranking_enabled)
    profiles = {
        '1': (1790758800000, 1791460799000, (('1','100109'),('2','100056'),('3','100063')), False),
        '2': (1791525600000, 1792216799000, (('4','100111'),('5','100110'),('6','100076')), False),
        '3': (1792303200000, 1792994399000, (('7','100114'),('8','100081'),('9','100104')), False),
        '4': (1793156400000, 1794031199000, (('10','100118'),('11','100115'),('12','100005'),('13','100029')), True),
    }
    profile = profiles.get(event.event_id) if event.server == 'jp' else None
    if profile and (event.start_ms, event.end_ms, frozenset((s.challenge_id, s.music_id) for s in event.songs)) == (
            profile[0], profile[1], frozenset(profile[2])) and len(event.songs) == len(profile[2]):
        return EventRankingFormat(profile[3])
    return EventRankingFormat()


@dataclass(frozen=True)
class BoardSnapshot:
    song: EventSong
    scores: tuple[int | None, ...] = ()
    fetched_ms: int | None = None
    server_ms: int | None = None
    received_ms: int | None = None
    age_seconds: float | None = None
    status: str = "暂无数据"
    notes: tuple[str, ...] = ()
    observed_scores: tuple[int | None, ...] | None = None
    quality: str = "valid"
    player_ids: tuple[str | None, ...] = ()
    player_names: tuple[str | None, ...] = ()
    source: str = "tracker"
    time_kind: str = "tracker_observed"
    contract_version: str = "tracker/1"
    player_details: tuple[dict | None, ...] = ()
    http_date_ms: int | None = None
    # All arrays retain response positions (1-based accessors). Raw ranks are not inferred.
    display_ranks: tuple[int | None, ...] = ()
    raw_ranks: tuple[int | None, ...] = ()
    value_states: tuple[str, ...] = ()
    provider: str | None = None
    snapshot_id: str | None = None
    normalization_version: str = 'legacy/1'
    freshness: str = 'unknown'
    error_code: str | None = None
    game_region: str | None = None
    observed_ms: int | None = None

    @property
    def has_values(self):
        return any(value is not None for value in self.scores)

    @property
    def positions(self) -> tuple[int, ...]:
        observed = self.observed_scores if self.observed_scores is not None else self.scores
        return tuple(range(1, len(observed) + 1))

    def player_detail(self, rank: int) -> dict | None:
        if self.score(rank) is None or not 1 <= rank <= len(self.player_details):
            return None
        return self.player_details[rank - 1]

    def score(self, rank: int) -> int | None:
        return self.scores[rank - 1] if 1 <= rank <= len(self.scores) else None

    def player_id(self, rank: int) -> str | None:
        # An untrusted/expired/missing score must not expose a seemingly current owner.
        if self.score(rank) is None or not 1 <= rank <= len(self.player_ids):
            return None
        return _player_id(self.player_ids[rank - 1])

    def player_name(self, rank: int) -> str | None:
        if self.score(rank) is None or not 1 <= rank <= len(self.player_names):
            return None
        return _player_name(self.player_names[rank - 1])


@dataclass(frozen=True)
class _Entry:
    payload: dict
    headers: dict[str, str]
    received: float
    tick: float
    fallback: bool = False
    late: _Entry | None = None
    ranking_profiles: tuple[tuple[str, ...], ...] = ()  # Never serialized by _save.


def asset_url(server: str, kind: str, name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", name):
        return ""
    path = "Story/Banner/Chapter" if kind == "banner" else "Image/Jacket"
    return f"{ASSETS}/{server}/{SERVERS[server][3]}/{path}/{name}/{name}.webp"


def event_banner_url(server: str, value) -> str:
    if not isinstance(value, str):
        return ""
    match = re.fullmatch(r"([0-9]{1,3})/Banner/([A-Za-z0-9_-]{1,120})(?:\.png)?", value)
    if not match:
        return ""
    group, name = match.groups()
    return f"{ASSETS}/{server}/{SERVERS[server][3]}/Image/Event/{group}/Banner/{name}/{name}.webp"


def is_event_artwork_url(url: str, server: str | None = None) -> bool:
    """Recognize only the regional artwork routes emitted by this adapter."""
    if not isinstance(url,str) or server is not None and server not in SERVERS:return False
    for region in SERVERS if server is None else (server,):
        prefix=f'{ASSETS}/{region}/{SERVERS[region][3]}/'
        if not url.startswith(prefix):continue
        path=url[len(prefix):]
        return bool(re.fullmatch(r'(?:Story/Banner/Chapter|Image/Jacket)/([A-Za-z0-9_-]{1,120})/\1\.webp',path)
                    or re.fullmatch(r'Image/Event/[0-9]{1,3}/Banner/([A-Za-z0-9_-]{1,120})/\1\.webp',path))
    return False


def download_event_artwork(url: str) -> bytes:
    if not is_event_artwork_url(url):raise SourceError('invalid_url')
    raw,headers=public_get(url,12)
    if not headers.get('content-type','').lower().startswith('image/'):
        raise SourceError('invalid_image')
    return raw


class EventCutoffRepository:
    """Lazy, isolated, per-key coalesced cache. Never changes the main data schema."""
    def __init__(self, cache_dir: Path, *, transport: Callable = public_get,
                 clock: Callable = time.time, monotonic: Callable = time.monotonic):
        self.cache_dir = cache_dir
        self.transport, self.clock, self.monotonic = transport, clock, monotonic
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._entries: dict[str, _Entry] = {}
        self._refresh_revisions: dict[str, int] = {}
        self._negative: dict[str, tuple[float, SourceError]] = {}
        self.history = None
        # Enabled by tracker composition; other adapters retain their own history policy.
        self.scheduled_history_only = False
        self._foreground = 0
        self._diagnostic_local = threading.local()

    @contextmanager
    def foreground(self):
        with self._guard:
            self._foreground += 1
        try:
            yield
        finally:
            with self._guard:
                self._foreground -= 1

    @property
    def foreground_active(self):
        with self._guard:
            return self._foreground > 0

    def deadline(self) -> float:
        return self.monotonic() + 12

    def _lock(self, key: str):
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def _note_retrieval(self, key, value):
        capture=getattr(self._diagnostic_local,'capture',None)
        if capture is not None:capture[key]=value

    def read_event_observed(self, server, deadline):
        previous=getattr(self._diagnostic_local,'capture',None)
        capture={};self._diagnostic_local.capture=capture
        try:
            event=self.event(server,deadline)
            return event,{'retrieval':capture.get('current:'+server,'unknown')}
        finally:self._diagnostic_local.capture=previous

    def read_board_observed(self, event, song, deadline):
        previous=getattr(self._diagnostic_local,'capture',None)
        capture={};self._diagnostic_local.capture=capture
        try:
            board=self.board(event,song,deadline)
            if self.scheduled_history_only and self.history and (board.provider is None or getattr(self.history, 'supports_provider_history', False)):
                if not getattr(self.history, 'supports_clock_calibration', False) and board.received_ms and (
                        (board.server_ms and abs(board.server_ms-board.received_ms) > 60000)
                        or (board.fetched_ms and board.fetched_ms > board.received_ms+1000)):
                    board = replace(board, quality='clock_unknown', scores=())
                stored = self.history.record(event, board)
                capture['history_result'] = stored
                if stored not in {'valid', 'duplicate'}:
                    board = replace(board, scores=(), quality=stored)
            choices=[value for key,value in capture.items() if key.startswith('board:')]
            return board,{'retrieval':choices[0] if len(choices)==1 else 'unknown','history_result':capture.get('history_result')}
        finally:self._diagnostic_local.capture=previous

    def _path(self, key: str) -> Path:
        return self.cache_dir / (hashlib.sha256(key.encode()).hexdigest() + ".json")

    def _load(self, key: str) -> _Entry | None:
        if key in self._entries:
            return self._entries[key]
        try:
            path = self._path(key)
            if path.stat().st_size > 16_000_000:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            age = self.clock() - data["received"]
            if (data["schema"] != 1 or data["key"] != key or age < 0 or not math.isfinite(age)
                    or not isinstance(data["payload"], dict) or not isinstance(data["headers"], dict)
                    or any(not isinstance(v, str) for v in data["headers"].values())
                    or not self._valid_payload(key, data["payload"])):
                return None
            entry = _Entry(data["payload"], data["headers"], data["received"], self.monotonic() - age)
            self._entries[key] = entry
            return entry
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def _valid_payload(key: str, payload: dict) -> bool:
        if key.startswith("current:"):
            try:
                _id(payload.get("eventId"))
                rows = payload["challengeRankings"]
                if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                    return False
                identities = [(_id(row.get("challengeMusicId")), _id(row.get("musicId"))) for row in rows]
                return len({challenge for challenge, _ in identities}) == len(identities)
            except (KeyError, SourceError):
                return False
        if key.startswith("board:"):
            scores, ids = payload.get("scores"), payload.get("player_ids")
            names = payload.get('player_names')
            details = payload.get('player_details')
            return (isinstance(scores, list) and len(scores) <= 100
                    and (ids is None or isinstance(ids, list) and len(ids) == len(scores)
                         and all(value is None or isinstance(value, str) and _player_id(value) == value for value in ids))
                    and (names is None or isinstance(names, list) and len(names) == len(scores)
                         and all(value is None or _player_name(value) == value for value in names))
                    and (details is None or isinstance(details, list) and len(details) == len(scores)
                         and all(value is None or valid_ranking_detail(value, key.split(":")[1]) for value in details)))
        if key.startswith("table:"):
            return isinstance(payload.get("rows"), list) and all(isinstance(row, dict) for row in payload["rows"])
        if key.startswith("metadata:"):
            return isinstance(payload.get("version"), str) and all(isinstance(payload.get(name), list) for name in _TABLES)
        return False

    def _save(self, key: str, entry: _Entry) -> None:
        temp = self._path(key).with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps({"schema": 1, "key": key, "received": entry.received,
                                        "payload": entry.payload, "headers": entry.headers},
                                       ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self._path(key))
        except OSError:
            pass  # Successful data remains usable in memory when disk is read-only/full.
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    def _cached(self, key: str, ttl: float, max_age: float, loader: Callable,
                deadline: float, *, ranking_profiles: Callable | None = None) -> _Entry:
        fresh_board = self.scheduled_history_only and key.startswith('board:')
        before_wait = self._refresh_revisions.get(key, 0)
        if fresh_board:
            ttl, max_age = 0, -1
        lock = self._lock(key)
        if not lock.acquire(timeout=max(0, deadline - self.monotonic())):
            raise SourceError("budget")
        try:
            if fresh_board and self._refresh_revisions.get(key, 0) != before_wait:
                self._note_retrieval(key, 'coalesced')
                return self._entries[key]
            old = self._load(key)
            age = self.monotonic() - old.tick if old else float("inf")
            if old and age < ttl:
                self._note_retrieval(key,'cache')
                return old
            negative = self._negative.get(key)
            try:
                if negative and negative[0] > self.monotonic():
                    raise negative[1]
                if self.monotonic() >= deadline:
                    raise SourceError("budget")
                payload, headers = loader()
                entry = _Entry(payload, headers, self.clock(), self.monotonic(),
                               ranking_profiles=ranking_profiles() if ranking_profiles else ())
                if key.startswith("board:") and old and old.payload.get('provider') == payload.get('provider'):
                    before, after = _ms(old.headers.get("x-fetched-at")), _ms(headers.get("x-fetched-at"))
                    if before and after and after < before:
                        if fresh_board:
                            raise SourceError('late_snapshot')
                        self._negative[key] = (self.monotonic() + 30, SourceError("late_snapshot"))
                        self._note_retrieval(key,'late_cache')
                        return replace(old, late=entry)
                self._entries[key] = entry
                self._refresh_revisions[key] = self._refresh_revisions.get(key, 0) + 1
                self._negative.pop(key, None)
                self._save(key, entry)
                self._note_retrieval(key,'upstream')
                return entry
            except SourceError as exc:
                if not negative or negative[0] <= self.monotonic():
                    self._negative[key] = (self.monotonic() + (60 if exc.code == "not_found" else exc.retry_after), exc)
                # A confirmed absence must not resurrect an old event/board.
                if old and age <= max_age and exc.code != "not_found":
                    self._note_retrieval(key,'fallback')
                    return replace(old, fallback=True)
                self._note_retrieval(key,'failed')
                raise
        finally:
            lock.release()

    def _get(self, url: str, deadline: float) -> tuple[bytes, dict]:
        if not _NETWORK_SLOTS.acquire(timeout=max(0, deadline - self.monotonic())):
            raise SourceError("budget")
        try:
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                raise SourceError("budget")
            raw, headers = self.transport(url, min(4, remaining))
            return raw, {k.lower(): str(v) for k, v in headers.items()}
        finally:
            _NETWORK_SLOTS.release()

    def _json(self, url: str, deadline: float) -> tuple[dict, dict]:
        raw, headers = self._get(url, deadline)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("object expected")
            if "error" in data:
                raise SourceError("pending" if "pending" in str(data["error"]).lower() else "upstream")
            return data, headers
        except (ValueError, UnicodeError) as exc:
            raise SourceError("invalid_json") from exc

    def _metadata(self, server: str, deadline: float) -> _Entry:
        def load():
            index, _ = self._json(META + "/index.json", deadline)
            try:
                region = index["regions"][SERVERS[server][2]]
                version = region["entry"]["version"]
                hashes = region["files"]
                if not isinstance(version, str) or len(version) > 160:
                    raise ValueError()
                def table(name):
                    filename = name + ".json"
                    key = f"table:{server}:{version}:{filename}:{hashes[filename]}"
                    def download():
                        raw, headers = self._get(f"{META}/{server}/master/{filename}?v={quote(version, safe='')}", deadline)
                        if hashlib.sha256(raw).hexdigest() != hashes[filename]:
                            raise SourceError("metadata_changed")
                        data = json.loads(raw)
                        if not isinstance(data, dict) or not isinstance(data.get("_allData"), list) or any(not isinstance(row, dict) for row in data["_allData"]):
                            raise ValueError()
                        return {"rows": [{k.lstrip("_"): v for k, v in row.items()} for row in data["_allData"]]}, headers
                    return name, self._cached(key, 86400 * 365, 0, download, deadline).payload["rows"]
                with ThreadPoolExecutor(max_workers=3) as pool:
                    tables = dict(pool.map(table, _TABLES))
                tables["version"] = version
                # Asset versions are independent of Master versions; absence only loses artwork.
                try:
                    assets, _ = self._json(ASSETS + "/versions/current_version.json", deadline)
                    release = assets["regions"][server]
                    locale = release["locales"][SERVERS[server][3]]
                    tables["asset_version"] = str(release["resource_version"]) + ":" + str(locale["snapshot"])
                except (SourceError, KeyError, TypeError):
                    tables["asset_version"] = "unknown"
                return tables, {}
            except (KeyError, TypeError, ValueError, UnicodeError) as exc:
                raise SourceError("invalid_metadata") from exc
        return self._cached(f"metadata:{server}", 3600, 86400, load, deadline)

    def event(self, server: str, deadline: float) -> EventSnapshot:
        if server not in SERVERS:
            raise SourceError("invalid_server")
        key = f"current:{server}"
        old = self._load(key)
        ttl = 300
        if old:
            boundaries = [_ms(old.payload.get(k)) for k in ("startAt", "endAt")]
            if any(t and abs(t / 1000 - self.clock()) < 600 for t in boundaries):
                ttl = 30
        def current():
            body, headers = self._json(f"{API}/{server}/events/current", deadline)
            _id(body.get("eventId"))
            if not self._valid_payload(key, body):
                raise SourceError("invalid_event")
            return body, headers
        entry = self._cached(key, ttl, 600, current, deadline)
        data = entry.payload
        event_id = _id(data.get("eventId"))
        songs = []
        for row in data["challengeRankings"]:
            if not isinstance(row, dict):
                raise SourceError("invalid_event")
            challenge, music = _id(row.get("challengeMusicId")), _id(row.get("musicId"))
            start, end = _ms(row.get("effectiveStartAt")), _ms(row.get("effectiveEndAt"))
            if start is not None and end is not None and start >= end:
                start = end = None
            songs.append(EventSong(challenge, music, f"歌曲 {music}", enabled=row.get("rankingEnabled") is True,
                                   collect_status=str(row.get("collectStatus", "unknown")),
                                   position_source=str(row.get("positionSource", "")),
                                   effective_start_ms=start, effective_end_ms=end))
        notes = []
        if entry.fallback:
            notes.append(_TRACKER_ACTIVITY_FALLBACK)
        if data.get("stale") is True:
            notes.append(_TRACKER_ACTIVITY_STALE)
        # Only the total board's own fresh declaration can turn off tracker discovery.
        # Old payloads, contradictory flags and stale fallbacks keep the unknown state.
        total = data.get("totalRanking")
        total_enabled = None
        if (isinstance(total, dict) and not entry.fallback and data.get("stale", False) is False
                and entry.headers.get("x-stale", "").lower() not in ("true", "1")):
            if total.get("rankingEnabled") is False and total.get("collectStatus") == "disabled":
                total_enabled = False
            elif total.get("rankingEnabled") is True and total.get("collectStatus") != "disabled":
                total_enabled = True
        event = EventSnapshot(server, event_id, f"活动 {event_id}", str(data.get("eventStatus", "unknown")),
                              _ms(data.get("startAt")), _ms(data.get("endAt")), tuple(songs), notes=tuple(notes),
                              total_ranking_enabled=total_enabled,
                              api_start_ms=_ms(data.get("startAt")), api_end_ms=_ms(data.get("endAt")))
        try:
            metadata = self._metadata(server, deadline)
            event = self._enrich(event, metadata.payload)
            if metadata.fallback:
                event = replace(event, notes=event.notes + ("元数据暂用旧版本",))
        except (SourceError, ValueError, TypeError, KeyError):
            event = replace(event, notes=event.notes + ("元数据暂不可用；名称、素材或时间校验不完整",))
        return event

    @staticmethod
    def _enrich(event: EventSnapshot, data: dict) -> EventSnapshot:
        texts = {str(row["id"]): row for row in data["MasterText"]}
        preferred = {"jp": "japanese", "tw": "traditionalChinese", "kr": "korean", "en": "english"}[event.server]
        def names(key):
            row = texts.get(str(key), {})
            values = [row.get(k) for k in (preferred, "japanese", "simplifiedChinese", "traditionalChinese", "korean", "english")]
            return tuple(dict.fromkeys(v for v in values if isinstance(v, str) and v.strip()
                                       and not re.match(r"(?:Music_|Event_|Story_)", v)))
        music = {str(row["id"]): row for row in data["MasterLiveMusic"]}
        master = next((row for row in data["MasterEvent"] if str(row["id"]) == event.event_id), {})
        chapter = next((row for row in data["MasterStoryChapter"] if row["id"] == master.get("storyChapterId")), {})
        identities = {str(row["id"]): str(row["liveMusicId"]) for row in data["MasterChallengeMusic"]
                      if str(row["eventId"]) == event.event_id}
        notes = list(event.notes)
        if identities != {s.challenge_id: s.music_id for s in event.songs}:
            notes.append("挑战歌曲与元数据尚未同步；身份以本次活动接口为准")
        songs = []
        for song in event.songs:
            row = music.get(song.music_id, {})
            titles = names(row.get("titleTextID"))
            songs.append(replace(song, title=titles[0] if titles else song.title, names=titles,
                                 jacket=asset_url(event.server, "jacket", str(row.get("jacketAssetName", "")))))
        times = [event.start_ms, event.end_ms]
        for i, field in enumerate(("startAt", "endAt")):
            raw = master.get(field)
            if raw:
                try:
                    # Source Master offsets are +9 for JP and +8 for TW/KR/EN, unlike display zones.
                    zone = timezone(timedelta(hours=9 if event.server == "jp" else 8))
                    stamp = int(datetime.strptime(raw, "%Y/%m/%d %H:%M:%S").replace(tzinfo=zone).timestamp() * 1000)
                    if times[i] != stamp:
                        notes.append(f"{'开始' if i == 0 else '结束'}时间待核实（API {display_time(times[i], event.server)}；Master {raw}）")
                        times[i] = None
                except (ValueError, TypeError):
                    notes.append("Master 活动时间格式未知")
        title = names(master.get("nameTextId"))
        # A song sharing a conflicted global boundary shares its unknown value as well.
        songs = [replace(song,
                         effective_start_ms=times[0] if song.effective_start_ms == event.start_ms else song.effective_start_ms,
                         effective_end_ms=times[1] if song.effective_end_ms == event.end_ms else song.effective_end_ms)
                 for song in songs]
        banner = (event_banner_url(event.server, master.get("bannerAsset"))
                  or asset_url(event.server, "banner", str(chapter.get("chapterBanner", chapter.get("banner", "")))))
        return replace(event, title=title[0] if title else event.title, songs=tuple(songs), start_ms=times[0], end_ms=times[1],
                       banner=banner,
                       metadata_version=data["version"], asset_version=data.get("asset_version", "unknown"),
                       catalog=tuple((key, names(row.get("titleTextID"))) for key, row in music.items()), notes=tuple(notes))

    def board(self, event: EventSnapshot, song: EventSong, deadline: float) -> BoardSnapshot:
        history = None if self.scheduled_history_only else self.history
        if not song.enabled or song.collect_status == "disabled":
            return BoardSnapshot(song, status="本曲挑战榜未开放")
        if song.collect_status not in {"collecting", "finalizing", "archived"}:
            return BoardSnapshot(song, status={"pending": "等待来源采集", "missed": "来源未采集到本曲"}.get(song.collect_status, "本曲采集状态未知"))
        def load():
            body, headers = self._json(f"{API}/{event.server}/events/{event.event_id}/challenges/{song.challenge_id}/ranking", deadline)
            players = body.get("players")
            if not isinstance(players, list):
                raise SourceError("invalid_board")
            scores = [p.get("score") if isinstance(p, dict) else None for p in players[:100]]
            ids = [_player_id(p["playerData"].get("id"))
                   if isinstance(p, dict) and isinstance(p.get("playerData"), dict) else None for p in players[:100]]
            names = [_player_name(p["playerData"].get("name"))
                     if isinstance(p, dict) and isinstance(p.get("playerData"), dict) else None for p in players[:100]]
            details = [ranking_player_detail(p, event.server) if type(score) is int and score >= 0 else None
                       for p, score in zip(players[:100], scores)]
            return {"scores": [n if type(n) is int and n >= 0 else None for n in scores],
                    "player_ids": ids, "player_names": names, "player_details": details}, headers
        try:
            entry = self._cached(f"board:{event.server}:{event.event_id}:{song.challenge_id}", 60, 600, load, deadline)
        except SourceError as exc:
            messages = {"pending": "来源采集中", "rate_limited": "来源限流，稍后重试", "not_found": "本曲暂无榜单", "budget": "本次查询预算已用尽"}
            if history:
                with self._board_history_writer():
                    history.failure(event.server, event.event_id, song.challenge_id, exc.code)
            return BoardSnapshot(song, status=messages.get(exc.code, "本曲来源暂不可用"))
        if history and entry.late:
            with self._board_history_writer():
                history.record(event, self._snapshot(event, song, entry.late))
        board = self._snapshot(event, song, entry)
        if history:
            if entry.fallback:
                with self._board_history_writer():
                    history.failure(event.server, event.event_id, song.challenge_id, "source_fallback")
            with self._board_history_writer():
                stored = history.record(event, board)
            self._note_retrieval('history_result',stored)
            if stored == "conflict":
                board = replace(board, scores=(), status="同一源时刻分数冲突，暂无可信当前值", quality="conflict")
            elif stored in {"storage_error", "busy", "low_disk", "disk_unavailable"}:
                board = replace(board, notes=board.notes + ("历史保存暂停或失败；当前分数仍可查询。",))
        return board

    def _snapshot(self, event, song, entry):
        headers = entry.headers
        fetched, server = _ms(headers.get("x-fetched-at")), _ms(headers.get("x-server-time"))
        elapsed = max(0, self.monotonic() - entry.tick)
        anchor = server if server else int(entry.received * 1000)
        age = max(0, (anchor - fetched) / 1000) + elapsed if fetched and anchor >= fetched else None
        notes = []
        if server and abs(server / 1000 - entry.received) > 60:
            notes.append("来源时钟与本机有偏差")
        position = headers.get("x-position-source", song.position_source)
        scores = tuple(n if type(n) is int and n >= 0 else None for n in entry.payload.get("scores", []))
        observed = scores
        quality = "valid" if position == "responseOrder" else "unknown_position"
        if headers.get("x-collect-status") == "disabled":
            quality = "disabled"
        if entry.fallback:
            quality = "fallback"
        status = "源榜单快照"
        if headers.get("x-collect-status") == "disabled":
            scores, status = (), "本曲挑战榜未开放"
        elif position != "responseOrder":
            scores, status = (), "来源名次依据未知"
        elif (headers.get("x-final-quality", "").lower() == "lastseen"
              or event.status in {"result", "end"} or song.collect_status == "archived"):
            status = "最后观测，非确认终榜"
        elif age is None:
            status = "源采集时间未知" if fetched is None else "新鲜度未知（源时钟异常）"
            if entry.fallback:
                scores = ()
        elif age > 600:
            scores, status = (), "快照过期，暂无当前分数"
        elif age > 120 or headers.get("x-stale", "").lower() in {"true", "1"}:
            status = "数据陈旧"
        elif song.collect_status == "finalizing":
            status = "结算采集中"
        if entry.fallback:
            if age is None or age > 600:
                scores, status = (), "旧缓存超限，暂无分数"
            else:
                status = "来源故障，暂用旧快照"
        freshness = ('unknown' if age is None else 'stale' if entry.fallback or age > 120
                     or headers.get('x-stale', '').lower() in {'true', '1'} else 'fresh')
        if not any(value is not None for value in scores) and status == '源榜单快照':
            status, quality = '榜单为空或没有可信分数', 'no_values'
        ids = entry.payload.get("player_ids")
        player_ids = tuple(_player_id(n) for n in ids) if isinstance(ids, list) and len(ids) == len(observed) else ()
        names = entry.payload.get('player_names')
        player_names = tuple(_player_name(n) for n in names) if isinstance(names, list) and len(names) == len(observed) else ()
        details = entry.payload.get('player_details')
        player_details = tuple(details) if isinstance(details, list) and len(details) == len(observed) else ()
        http_date = None
        try:
            date = parsedate_to_datetime(headers.get("date", ""))
            if date.tzinfo is not None:
                http_date = _ms(int(date.timestamp() * 1000))
        except (ValueError, TypeError, OverflowError):
            pass
        return BoardSnapshot(song, scores, fetched, server, int(entry.received * 1000), age, status, tuple(notes), observed, quality,
                             player_ids, player_names, player_details=player_details, http_date_ms=http_date,
                             freshness=freshness)

    def boards(self, event: EventSnapshot, songs: tuple[EventSong, ...], deadline: float) -> tuple[BoardSnapshot, ...]:
        # Fetch each board concurrently, then serialize sibling writes to their shared history.
        # The store keeps its bounded wait for other requests and processes.
        with ThreadPoolExecutor(max_workers=3, initializer=setattr,
                                initargs=(self._diagnostic_local, 'history_writer', threading.Lock())) as pool:
            return tuple(pool.map(lambda song: self.board(event, song, deadline), songs))

    def _board_history_writer(self):
        return getattr(self._diagnostic_local, 'history_writer', nullcontext())
