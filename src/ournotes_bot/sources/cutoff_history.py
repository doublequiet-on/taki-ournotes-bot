# L3
# Input: Captured challenge boards, explicit source/configuration and independent v1/v2/v3 paths.
# Output: Observed scores and same-position public player identities, event metadata, latest usable snapshots and bounded history views.
# Pos: Data / Sources history and source composition; see L2-2.md and docs/META_OPEN.md.
# Effects: Lazy SQLite, source/minute-state composition without requests; no credentials-file, worker or platform imports.
"""Append-only observed scores. Never reconstruct unobserved game history."""
from __future__ import annotations

import bisect
import base64
import hashlib
import json
import logging
import shutil
import sqlite3
import threading
import time
import zlib
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from itertools import islice
from pathlib import Path

from . import history_compression as compressed
from .cutoff_score_projection import MAX_BATCH_ROWS, score_projector

SCHEMA = """
CREATE TABLE IF NOT EXISTS boards (
 server TEXT, event TEXT, challenge TEXT, music TEXT NOT NULL,
 PRIMARY KEY(server,event,challenge));
CREATE TABLE IF NOT EXISTS observations (
 id INTEGER PRIMARY KEY, server TEXT, event TEXT, challenge TEXT, music TEXT,
 source_ms INTEGER NOT NULL, server_ms INTEGER, received_ms INTEGER NOT NULL,
 scores TEXT NOT NULL, digest TEXT NOT NULL, quality TEXT NOT NULL, collect_status TEXT,
 UNIQUE(server,event,challenge,source_ms,digest));
CREATE INDEX IF NOT EXISTS observation_time ON observations(server,event,challenge,source_ms);
CREATE TABLE IF NOT EXISTS gaps (
 server TEXT, event TEXT, challenge TEXT, received_ms INTEGER, code TEXT,
 UNIQUE(server,event,challenge,received_ms,code));
CREATE INDEX IF NOT EXISTS gap_time ON gaps(server,event,challenge,received_ms);
CREATE TABLE IF NOT EXISTS health (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Additive table, deliberately retaining schema versions and old reader compatibility.
EVENT_METADATA = "CREATE TABLE IF NOT EXISTS event_metadata (server TEXT, event TEXT, payload TEXT NOT NULL, PRIMARY KEY(server,event))"
PLAYER_SCHEMA = "CREATE TABLE IF NOT EXISTS observation_players (observation_id INTEGER PRIMARY KEY, players TEXT NOT NULL, quality TEXT NOT NULL)"
DETAIL_SCHEMA = "CREATE TABLE IF NOT EXISTS observation_player_details (observation_id INTEGER PRIMARY KEY, details TEXT NOT NULL, digest TEXT NOT NULL, quality TEXT NOT NULL)"
QUARANTINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS clock_quarantine (
 server TEXT, event TEXT, challenge TEXT, music TEXT, received_ms INTEGER,
 source_ms INTEGER, server_ms INTEGER, http_date_ms INTEGER, scores TEXT,
 source TEXT, time_kind TEXT, contract_version TEXT, quality TEXT, collect_status TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS clock_quarantine_identity ON clock_quarantine
 (server,event,challenge,received_ms,coalesce(source_ms,-1),coalesce(server_ms,-1),coalesce(http_date_ms,-1),scores);
CREATE TABLE IF NOT EXISTS clock_pending (
 server TEXT, event TEXT, challenge TEXT, first_ms INTEGER, last_ms INTEGER,
 PRIMARY KEY(server,event,challenge));
"""
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class HistoryPoint:
    time_ms: int
    scores: tuple[int | None, ...]
    received_ms: int
    break_before: bool = False
    quality: str = "valid"
    source: str = "tracker"
    time_kind: str = "tracker_observed"
    provider: str | None = None
    normalization_version: str = "legacy/1"


@dataclass(frozen=True)
class HistoryView:
    points: tuple[HistoryPoint, ...] = ()
    warning: str = ""
    total: int = 0


def _valid_stored_scores(values):
    return (isinstance(values, list) and len(values) <= 100
            and all(n is None or type(n) is int and n >= 0 for n in values))


def _selected_history_rows(rows, music_id):
    previous = None
    for stamp, received, encoded, quality, music in rows:
        if music == music_id and stamp != previous:
            yield stamp, received, encoded, quality
            previous = stamp  # Conflicting rows were all marked unusable during insertion.


def _python_history_scores(rows, ranks):
    for stamp, received, encoded, quality in rows:
        raw = json.loads(encoded)
        if not _valid_stored_scores(raw):
            quality, raw = 'invalid', []
        scores = tuple(raw[r - 1] if quality == "valid" and r <= len(raw) else None for r in ranks)
        yield stamp, received, scores, quality


def _history_scores(rows, music_id, ranks):
    selected = _selected_history_rows(rows, music_id)
    project = score_projector(ranks)
    if project is None:
        yield from _python_history_scores(selected, ranks)
        return
    missing = (None,) * len(ranks)
    while batch := tuple(islice(selected, MAX_BATCH_ROWS)):
        scores = project(tuple(row[2] for row in batch))
        if scores is None:
            yield from _python_history_scores(batch, ranks)
        else:
            for (stamp, received, _, quality), projected in zip(batch, scores):
                yield stamp, received, projected if quality == "valid" else missing, quality


class CutoffHistory:
    source = "tracker"

    def __init__(self, path: Path, *, enabled=True, min_free_mb=512,
                 disk_usage=shutil.disk_usage, clock=time.time):
        self.path = Path(path).resolve()
        self.enabled = enabled
        self.min_free_bytes = max(0, int(min_free_mb)) * 1024 * 1024
        self.disk_usage, self.clock = disk_usage, clock
        self.last_error = ""
        self._lock = threading.RLock()

    def writable(self):
        if not self.enabled:
            return False
        ancestor = self.path.parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        try:
            if self.disk_usage(ancestor).free < self.min_free_bytes:
                self.last_error = "low_disk"
                return False
        except OSError:
            self.last_error = "disk_unavailable"
            return False
        if self.last_error in {"low_disk", "disk_unavailable"}:
            self.last_error = ""
        return True

    def _connect(self, *, write=False):
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=0.15)
        else:
            connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.15)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == compressed.VERSION:
                connection.close()
                return compressed.open_store(self.path, write=write, legacy_version=1)
            if version not in {0, 1}:
                raise sqlite3.DatabaseError("unsupported history version")
            if write:
                connection.executescript(SCHEMA)
                connection.execute("PRAGMA user_version=1")
            return connection
        except BaseException:
            connection.close()
            raise

    @staticmethod
    def _key(event, song):
        return (event.server, str(event.event_id), str(song.challenge_id))

    @staticmethod
    def _ms(value):
        return value if type(value) is int and 0 < value < 253402300799000 else None

    @staticmethod
    def _players(board, scores):
        from .moenotes_events import player_identity
        size = len(board.observed_scores if board.observed_scores is not None else board.scores)
        ids = board.player_ids if len(board.player_ids) == size else ()
        names = board.player_names if len(board.player_names) == size else ()
        return [list(player_identity(ids[i] if i < len(ids) else None,
                                     names[i] if i < len(names) else None)) if score is not None else [None, None]
                for i, score in enumerate(scores)]

    @staticmethod
    def _read_players(encoded, scores):
        from .moenotes_events import player_identity
        players = json.loads(encoded)
        if (not isinstance(players, list) or len(players) != len(scores)
                or any(not isinstance(p, list) or len(p) != 2 or
                       player_identity(*p) != tuple(p) or
                       (score is None and p != [None, None]) for p, score in zip(players, scores))):
            raise ValueError('invalid stored player positions')
        return players

    def _save_players(self, db, ident, board, scores):
        players = self._players(board, scores)
        if not any(any(p) for p in players):
            return 'no_players'
        if not isinstance(db, compressed.Connection):
            db.execute(PLAYER_SCHEMA)
        player_table = compressed.physical_table(db, 'observation_players')
        old = db.execute('SELECT players,quality FROM observation_players WHERE observation_id=?', (ident,)).fetchone()
        if old:
            previous = self._read_players(old[0], scores)
            if old[1] != 'valid' or any(a and b and a != b for p, q in zip(previous, players) for a, b in zip(p, q)):
                db.execute(f"UPDATE {player_table} SET quality='conflict' WHERE observation_id=?", (ident,))
                return 'player_conflict'
            players = [[a or b for a, b in zip(p, q)] for p, q in zip(previous, players)]
        db.execute(f'INSERT OR REPLACE INTO {player_table} VALUES(?,?,?)',
                   (ident, compressed.encode(db, 'observation_players', json.dumps(players, ensure_ascii=False, separators=(',', ':'))), 'valid'))
        return 'saved'

    @staticmethod
    def _read_details(encoded, digest, scores, server):
        from .moenotes_events import valid_ranking_detail
        try:
            body = base64.b64decode(encoded, validate=True)
            decoder = zlib.decompressobj()
            raw = decoder.decompress(body, 1048577)
            if len(raw) > 1048576 or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                raise ValueError('invalid player details compression')
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError('player details checksum mismatch')
            details = json.loads(raw)
        except (zlib.error, UnicodeError) as exc:
            raise ValueError('invalid player details') from exc
        if (not isinstance(details, list) or len(details) != len(scores)
                or any(detail is not None and (score is None or not valid_ranking_detail(detail, server))
                       for detail, score in zip(details, scores))):
            raise ValueError('invalid player details positions')
        return details

    def _save_details(self, db, ident, board, scores, server):
        from .moenotes_events import valid_ranking_detail
        values = board.player_details
        if (self.source != 'tracker' and getattr(self, 'schema_version', None) != 4) or not values:
            return
        size = len(board.observed_scores if board.observed_scores is not None else board.scores)
        if len(values) != size:
            _LOGGER.warning('Misaligned history player details excluded; scores and public identity retained')
            return
        details = [values[i] if i < size and score is not None else None for i, score in enumerate(scores)]
        if any(detail is not None and not valid_ranking_detail(detail, server) for detail in details):
            _LOGGER.warning('Invalid history player details excluded; scores and public identity retained')
            return
        if not any(detail is not None for detail in details):
            return
        db.execute(DETAIL_SCHEMA)
        old = db.execute('SELECT details,digest,quality FROM observation_player_details WHERE observation_id=?', (ident,)).fetchone()
        if old:
            previous = self._read_details(old[0], old[1], scores, server)
            if old[2] != 'valid' or any(a is not None and b is not None and a != b for a, b in zip(previous, details)):
                db.execute("UPDATE observation_player_details SET quality='conflict' WHERE observation_id=?", (ident,))
                return
            details = [a if a is not None else b for a, b in zip(previous, details)]
        raw = json.dumps(details, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > 1048576:
            raise ValueError('player details exceed storage budget')
        db.execute('INSERT OR REPLACE INTO observation_player_details VALUES(?,?,?,?)',
                   (ident, base64.b64encode(zlib.compress(raw)).decode('ascii'), hashlib.sha256(raw).hexdigest(), 'valid'))

    def backfill_players(self, event, board, *, apply=False):
        """Attach only to an existing identical source/time/music/score vector; never insert observations."""
        if board.source != self.source or not self.path.exists() or not self.enabled:
            return 'wrong_source_or_missing'
        raw = board.observed_scores if board.observed_scores is not None else board.scores
        if (not raw or len(raw) > 100 or not self._ms(board.fetched_ms)
                or any(n is not None and (type(n) is not int or n < 0) for n in raw)):
            return 'invalid_snapshot'
        scores = tuple(raw) + (None,) * (100 - len(raw))
        digest = hashlib.sha256(json.dumps(scores, separators=(',', ':')).encode()).hexdigest()
        with self._lock, closing(self._connect(write=apply)) as db, db:
            stamp = board.fetched_ms
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clock_calibrations'").fetchone():
                calibrated = db.execute('SELECT DISTINCT source_ms FROM clock_calibrations WHERE server=? AND event=? AND challenge=? AND raw_source_ms=? AND raw_server_ms=? AND received_ms=?',
                                        (*self._key(event, board.song), stamp, board.server_ms, board.received_ms)).fetchall()
                if len(calibrated) == 1:
                    stamp = calibrated[0][0]
            rows = db.execute('SELECT id,music,digest FROM observations WHERE server=? AND event=? AND challenge=? AND source_ms=?',
                              (*self._key(event, board.song), stamp)).fetchall()
            if len(rows) != 1 or rows[0][1:] != (board.song.music_id, digest):
                return 'no_exact_observation'
            if not any(any(p) for p in self._players(board, scores)):
                return 'no_players'
            return self._save_players(db, rows[0][0], board, scores) if apply else 'matched'

    def record(self, event, board, *, _clock_provenance=None):
        if getattr(board, "source", "tracker") != self.source:
            return "wrong_source"
        if not self.writable():
            return "disabled" if not self.enabled else self.last_error
        if not self._lock.acquire(timeout=0.15):
            self.last_error = "busy"
            return "busy"
        try:
            key = self._key(event, board.song)
            if key[0] not in {"jp", "tw", "kr", "en"}:
                return "invalid_identity"
            raw = getattr(board, "observed_scores", None)
            raw = board.scores if raw is None else raw
            scores = tuple(n if type(n) is int and n >= 0 else None for n in raw[:100])
            scores += (None,) * (100 - len(scores))
            encoded = json.dumps(scores, separators=(",", ":"))
            digest = hashlib.sha256(encoded.encode()).hexdigest()
            source = self._ms(board.fetched_ms)
            server = self._ms(board.server_ms)
            received = self._ms(board.received_ms) or int(self.clock() * 1000)
            quality = getattr(board, "quality", "valid")
            if not source:
                quality = "unknown_time"
            elif not server or source > server + 60000:
                quality = "clock_unknown"
            elif ((board.song.effective_start_ms and source < board.song.effective_start_ms)
                  or (board.song.effective_end_ms and source > board.song.effective_end_ms
                      and board.song.collect_status not in {"finalizing", "archived"})):
                quality = "outside_period"
            with closing(self._connect(write=True)) as db, db:
                db.execute(EVENT_METADATA)
                event_metadata = asdict(event)
                # The legacy schema remains readable by the previous Taki version.
                event_metadata.pop("api_start_ms", None)
                event_metadata.pop("api_end_ms", None)
                db.execute("INSERT OR REPLACE INTO event_metadata VALUES(?,?,?)",
                           (event.server, str(event.event_id), json.dumps(event_metadata, ensure_ascii=False)))
                identity = db.execute("SELECT music FROM boards WHERE server=? AND event=? AND challenge=?", key).fetchone()
                if identity and identity[0] != str(board.song.music_id):
                    quality = "identity_conflict"
                db.execute("INSERT OR IGNORE INTO boards VALUES(?,?,?,?)", (*key, str(board.song.music_id)))
                previous = db.execute("SELECT digest FROM observations WHERE server=? AND event=? AND challenge=? AND source_ms=?",
                                      (*key, source or -1)).fetchall()
                if any(row[0] != digest for row in previous) and source:
                    quality = "conflict"
                    table = compressed.physical_table(db, "observations")
                    db.execute(f"UPDATE {table} SET quality='conflict' WHERE server=? AND event=? AND challenge=? AND source_ms=?",
                               (*key, source))
                duplicate = any(row[0] == digest for row in previous)
                table = compressed.physical_table(db, "observations")
                payload = compressed.encode(db, "observations", encoded)
                db.execute(f"INSERT OR IGNORE INTO {table}(server,event,challenge,music,source_ms,server_ms,received_ms,scores,digest,quality,collect_status) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (*key, str(board.song.music_id), source or -1, server, received, payload, digest, quality, board.song.collect_status))
                ident = db.execute('SELECT id FROM observations WHERE server=? AND event=? AND challenge=? AND source_ms=? AND digest=?',
                                   (*key, source or -1, digest)).fetchone()[0]
                self._save_players(db, ident, board, scores)
                self._save_details(db, ident, board, scores, event.server)
                self._save_provenance(db, ident, board)
                if _clock_provenance is not None:
                    db.execute("CREATE TABLE IF NOT EXISTS clock_calibrations (server TEXT, event TEXT, challenge TEXT, source_ms INTEGER, received_ms INTEGER, raw_source_ms INTEGER, raw_server_ms INTEGER, http_date_ms INTEGER, PRIMARY KEY(server,event,challenge,source_ms,received_ms))")
                    db.execute("INSERT OR IGNORE INTO clock_calibrations VALUES(?,?,?,?,?,?,?,?)",
                               (*key, source, received, *_clock_provenance))
                if quality != "valid":
                    db.execute("INSERT OR IGNORE INTO gaps VALUES(?,?,?,?,?)", (*key, received, quality))
                db.execute("INSERT OR REPLACE INTO health VALUES(?,?)", ("last_success" if quality == "valid" else "last_failure", str(received)))
                db.execute("INSERT OR REPLACE INTO health VALUES('last_quality',?)", (quality,))
                if quality == "valid" and db.execute("SELECT 1 FROM sqlite_master WHERE name='clock_pending' AND type='table'").fetchone():
                    recovered = db.execute("DELETE FROM clock_pending WHERE server=? AND event=? AND challenge=? AND last_ms<=?",
                                           (*key, received)).rowcount
                else:
                    recovered = 0
            self.last_error = ""
            if recovered:
                _LOGGER.warning("History clock sampling recovered: server=%s event=%s challenge=%s; quarantined records retained", *key)
            return quality if quality == "conflict" else "duplicate" if duplicate else quality
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            self.last_error = "storage_error"
            return "storage_error"
        finally:
            self._lock.release()

    def _save_provenance(self, db, ident, board):
        """Partition stores persist C3/C4 metadata in the observation transaction."""

    def _restore_provenance(self, db, ident, board):
        return board

    def _save_quarantine_provenance(self, db, event, board):
        """Partition stores retain rejected C3/C4 payloads beside clock evidence."""

    def failure(self, server, event="", challenge="", code="source_error"):
        """Record a missing collection attempt, without fabricating a score/time point."""
        if not self.writable():
            return
        if not self._lock.acquire(timeout=0.15):
            self.last_error = "busy"
            return
        try:
            with closing(self._connect(write=True)) as db, db:
                now = int(self.clock() * 1000)
                db.execute("INSERT OR IGNORE INTO gaps VALUES(?,?,?,?,?)", (server, str(event), str(challenge), now, code))
                db.execute("INSERT OR REPLACE INTO health VALUES('last_failure',?)", (str(now),))
                db.execute("INSERT OR REPLACE INTO health VALUES('last_quality',?)", (code,))
        except (sqlite3.Error, OSError):
            self.last_error = "storage_error"
        finally:
            self._lock.release()

    def read(self, event, song, ranks, *, max_points=20000, gap_ms=900000):
        if not self.enabled:
            return HistoryView(warning="历史记录未启用。")
        if not self.path.exists():
            return HistoryView(warning="暂无本地历史；从启用采集后逐步积累。")
        try:
            with closing(self._connect()) as db:
                key = self._key(event, song)
                total = db.execute("SELECT count(*) FROM observations WHERE server=? AND event=? AND challenge=?", key).fetchone()[0]
                if not total:
                    return HistoryView(warning="暂无本曲历史；从启用采集后逐步积累。")
                if total > max_points:
                    return HistoryView(warning="历史点超出本次绘图预算，仅展示当前值；原始历史完整保留。", total=total)
                failures = [row[0] for row in db.execute("SELECT received_ms FROM gaps WHERE server=? AND (event=? OR event='') AND (challenge=? OR challenge='') ORDER BY received_ms LIMIT ?", (*key, max_points + 1))]
                if len(failures) > max_points:
                    return HistoryView(warning="缺口记录超出本次绘图预算；原始历史完整保留。", total=total)
                points = []
                rows = db.execute(
                    "SELECT source_ms,received_ms,scores,quality,music FROM observations WHERE server=? AND event=? AND challenge=? AND source_ms>0 ORDER BY source_ms,id", key)
                for stamp, received, scores, quality in _history_scores(rows, str(song.music_id), ranks):
                    previous = points[-1] if points else None
                    cut = bool(previous and (stamp - previous.time_ms > gap_ms or
                        bisect.bisect_right(failures, received) > bisect.bisect_right(failures, previous.received_ms)))
                    points.append(HistoryPoint(stamp, scores, received, cut, quality))
                warning = "" if points else "暂无可用历史时间点；当前值与历史分开显示。"
                if any(p.quality != "valid" for p in points):
                    warning = "历史含不可用观测，已在相应时间断线；无效分数不入图。"
                return HistoryView(tuple(points), warning, total)
        except (sqlite3.Error, OSError, ValueError, TypeError, IndexError):
            self.last_error = "storage_error"
            return HistoryView(warning="历史库暂不可用；当前榜线仍可查询。")

    def status(self):
        result = {"enabled": self.enabled, "error": self.last_error, "bytes": 0, "points": 0,
                  "first_ms": None, "last_ms": None, "last_success": None, "last_failure": None}
        if not self.path.exists():
            return result
        try:
            result["bytes"] = self.path.stat().st_size
            with closing(self._connect()) as db:
                count, first, last = db.execute("SELECT count(*), min(nullif(source_ms,-1)), max(nullif(source_ms,-1)) FROM observations").fetchone()
                result.update(points=count, first_ms=first, last_ms=last)
                result.update(dict(db.execute("SELECT key,value FROM health")))
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='clock_pending' AND type='table'").fetchone():
                    result['clock_pending'] = db.execute("SELECT server,event,challenge,first_ms,last_ms FROM clock_pending ORDER BY server,event,challenge").fetchall()
                    result['quarantined'] = db.execute("SELECT count(*) FROM clock_quarantine").fetchone()[0]
        except (sqlite3.Error, OSError):
            result["error"] = "storage_error"
        return result

    def events(self, server):
        """Read recorded identities, including pre-metadata databases, without creating files."""
        from .moenotes_events import EventSnapshot, EventSong, SourceError
        if not self.enabled or not self.path.exists():
            return ()
        try:
            with closing(self._connect()) as db:
                has_metadata = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_metadata'").fetchone()
                result = []
                identities = db.execute("SELECT event,challenge,music FROM boards WHERE server=? ORDER BY event,challenge", (server,)).fetchall()
                grouped = {}
                for ident, challenge, music in identities:
                    grouped.setdefault(ident, []).append(EventSong(challenge, music, f'歌曲 ID {music}'))
                for ident, songs in grouped.items():
                    row = db.execute("SELECT payload FROM event_metadata WHERE server=? AND event=?", (server, ident)).fetchone() if has_metadata else None
                    event = EventSnapshot(server, ident, f'活动 {ident}', 'historical', None, None,
                                          tuple(songs), source=self.source, challenge_order_verified=False)
                    if row:
                        data = json.loads(row[0])
                        saved_songs = {s['challenge_id']: EventSong(**{**s, 'names': tuple(s['names'])}) for s in data['songs']}
                        if (data['server'] != server or data['event_id'] != ident or not isinstance(data['title'], str)
                                or any(not isinstance(s.title, str) or not isinstance(s.music_id, str)
                                       or any(not isinstance(n, str) for n in s.names) for s in saved_songs.values())):
                            raise ValueError('foreign event metadata')
                        enabled = data.get('total_ranking_enabled')
                        event = replace(event, title=data['title'], start_ms=data['start_ms'], end_ms=data['end_ms'],
                                        total_ranking_enabled=enabled if type(enabled) is bool else None,
                                        songs=tuple(saved_songs[s.challenge_id] if s.challenge_id in saved_songs
                                                    and saved_songs[s.challenge_id].music_id == s.music_id else s for s in songs),
                                        banner=data['banner'], metadata_version=data['metadata_version'])
                    result.append(event)
                return tuple(result)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
            self.last_error = 'storage_error'
            raise SourceError('history_unavailable') from None

    def player_frames(self, event, song, *, players, details, latest, stop):
        """Read the same board and identity partition as latest(), without one query per timestamp."""
        from ..domain.player_watch import project
        from .moenotes_events import BoardSnapshot, SourceError

        if not self.enabled or not self.path.exists() or stop():
            return ()
        result = []
        try:
            with closing(self._connect()) as db:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
                if 'observation_players' not in tables:
                    return ()
                with_decks = details and 'observation_player_details' in tables
                optional = 'd.details, d.digest' if with_decks else 'NULL, NULL'
                join = ("LEFT JOIN observation_player_details d ON d.observation_id=o.id AND d.quality='valid'"
                        if with_decks else '')
                # Curves use calibrated source_ms. Official player archives identify a frame by
                # its original observation time, so latest must be selected on that same clock.
                stamp_sql = 'o.source_ms'
                if getattr(self, 'provider', None) == 'official':
                    join += " JOIN observation_provenance v ON v.observation_id=o.id"
                    stamp_sql = ("CASE WHEN json_valid(v.payload) THEN "
                                 "coalesce(json_extract(v.payload, '$.observed_ms'), o.source_ms) END")
                cursor = db.execute(
                    f"SELECT o.id, o.source_ms, {stamp_sql} AS player_ms, o.scores, p.players, {optional} "
                    "FROM observations o "
                    f"JOIN observation_players p ON p.observation_id=o.id AND p.quality='valid' {join} "
                    "WHERE o.server=? AND o.event=? AND o.challenge=? AND o.music=? "
                    "AND o.quality='valid' AND o.source_ms>0 ORDER BY player_ms DESC LIMIT 20000",
                    (*self._key(event, song), song.music_id))
                for ident, source_ms, stamp, scores_raw, saved, encoded, digest in cursor:
                    if stop():
                        break
                    try:
                        scores = json.loads(scores_raw)
                        if not _valid_stored_scores(scores) or not self._ms(source_ms) or not self._ms(stamp):
                            continue
                        pairs = self._read_players(saved, scores)
                        board = BoardSnapshot(song, scores=tuple(scores), fetched_ms=source_ms, source=self.source,
                                              player_ids=tuple(p[0] for p in pairs),
                                              player_names=tuple(p[1] for p in pairs))
                        board = self._restore_provenance(db, ident, board)
                        if board.game_region not in (None, event.server):
                            continue
                    except (ValueError, TypeError):
                        self.last_error = 'invalid_player_history'
                        continue
                    if encoded is not None and (players is None or not players.isdisjoint(board.player_ids)):
                        try:
                            data = self._read_details(encoded, digest, scores, event.server)
                            board = replace(board, player_details=tuple(data[:len(board.scores)]))
                        except (ValueError, TypeError):
                            self.last_error = 'invalid_player_details'
                    frame = project(stamp, board, players=players, details=details)
                    # HTTP Date rounding can save the same observation under two curve times.
                    if not result or frame != result[-1]:
                        result.append(frame)
                    if latest:
                        break
            return tuple(reversed(result))
        except (sqlite3.Error, OSError) as exc:
            self.last_error = 'storage_error'
            raise SourceError('history_unavailable') from exc

    def latest(self, event, song, *, before_ms=None):
        """Newest usable whole observation; excluded attempts remain explicit."""
        from .moenotes_events import BoardSnapshot, SourceError, display_time, zone_label
        empty = BoardSnapshot(song, source=self.source, time_kind=getattr(self, 'time_kind', 'tracker_observed'),
                              contract_version=getattr(self, 'contract_version', ''), status='暂无本曲历史观测')
        if not self.enabled or not self.path.exists():
            return empty
        try:
            skipped = []
            reasons = {'outside_period': '超出榜单有效期', 'conflict': '同一时间分数冲突',
                       'identity_conflict': '曲目身份冲突', 'unknown_time': '采集时间未知',
                       'clock_unknown': '来源时钟不可核实', 'clock_skew': '来源时钟偏差'}
            with closing(self._connect()) as db:
                has_players = db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name='observation_players'").fetchone()
                has_details = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_player_details'").fetchone()
                rows = db.execute("SELECT source_ms,received_ms,quality,music,id,"
                                  "count(*) OVER (PARTITION BY source_ms) FROM observations "
                                  "WHERE server=? AND event=? AND challenge=? AND (? IS NULL OR source_ms<?) "
                                  "ORDER BY source_ms DESC,id DESC",
                                  (*self._key(event, song), before_ms, before_ms))
                for stamp, received, quality, music, ident, count in rows:
                    reason = ('同一时间分数冲突' if count != 1 else '曲目身份冲突' if music != song.music_id
                              else '采集时间未知' if stamp <= 0 else reasons.get(quality, quality) if quality != 'valid' else '')
                    scores = []
                    if not reason:
                        try:
                            encoded = db.execute('SELECT scores FROM observations WHERE id=?', (ident,)).fetchone()[0]
                            scores = json.loads(encoded)
                        except (ValueError, TypeError):
                            reason = '分数记录损坏'
                        if not _valid_stored_scores(scores):
                            reason = '分数记录损坏'
                        elif not reason and not any(n is not None for n in scores):
                            reason = '没有可用分数'
                    if reason:
                        if not skipped:
                            skipped.append(f'末次采集 {display_time(stamp if stamp > 0 else None, event.server)} '
                                           f'{zone_label(event.server)} 不可用：{reason}；已跳过，原始记录保留。')
                        continue
                    saved = db.execute('SELECT players,quality FROM observation_players WHERE observation_id=?', (ident,)).fetchone() if has_players else None
                    try:
                        players = self._read_players(saved[0], scores) if saved and saved[1] == 'valid' else []
                    except (ValueError, TypeError):
                        players, saved = [], ('', 'corrupt')
                    player_note = ('该次观测的玩家身份记录损坏，未显示身份。' if saved and saved[1] == 'corrupt'
                                   else '该次观测的玩家身份冲突，未选择其中一份。' if saved and saved[1] != 'valid'
                                   else '该次观测未保存玩家身份。' if not players else '')
                    details, detail_note = (), ''
                    stored = db.execute('SELECT details,digest,quality FROM observation_player_details WHERE observation_id=?', (ident,)).fetchone() if has_details else None
                    if stored and (not saved or saved[1] == 'valid'):
                        if stored[2] != 'valid':
                            detail_note = '该次观测的玩家资料冲突，未选择其中一份。'
                        else:
                            try:
                                details = tuple(self._read_details(stored[0], stored[1], scores, event.server))
                            except (ValueError, TypeError):
                                detail_note = '该次观测的玩家资料记录损坏，未显示资料。'
                    return self._restore_provenance(db, ident, replace(empty, scores=tuple(scores), fetched_ms=stamp, received_ms=received,
                                   player_ids=tuple(p[0] for p in players), player_names=tuple(p[1] for p in players),
                                   player_details=details,
                                   value_states=('legacy_unknown',) * len(scores),
                                   status='最近一次有效观测',
                                   notes=(*skipped, *(note for note in (player_note, detail_note) if note), '不是确认终榜。')))
            return replace(empty, quality='unusable', status='暂无有效历史观测', notes=tuple(skipped))
        except (sqlite3.Error, OSError, ValueError, TypeError):
            self.last_error = 'storage_error'
            raise SourceError('history_unavailable') from None

    def status_text(self):
        from .moenotes_events import display_time
        state = self.status()
        label = {"low_disk": "磁盘不足，暂停历史写入与周期采样", "disk_unavailable": "磁盘状态不可用，已暂停采样",
                 "storage_error": "历史库不可用，当前查询仍可使用", "busy": "历史库繁忙"}.get(state["error"], "正常")
        pending = state.get('clock_pending', ())
        if pending:
            label = (label + " · " if state['error'] else "") + "告警：时钟异常，历史观测隔离待核验"
        details = ''.join(f"\n时钟异常：{server} 活动 {event} 挑战 {challenge} · 自 {display_time(first, 'tw')} 至 {display_time(last, 'tw')} UTC+08:00"
                          for server, event, challenge, first, last in pending)
        if state.get('quarantined'):
            details += f"\n隔离保留：{state['quarantined']} 条原始观测，不入曲线；恢复采样不自动回填。"
        return (f"榜线历史：{'启用' if self.enabled else '关闭'} · {label} · {state['bytes'] / 1048576:.2f} MiB · {state['points']} 条观测\n"
                f"覆盖：{display_time(state['first_ms'], 'tw')} ～ {display_time(state['last_ms'], 'tw')} UTC+08:00\n"
                f"最近成功：{display_time(int(state['last_success']) if state['last_success'] else None, 'tw')}；"
                f"最近失败：{display_time(int(state['last_failure']) if state['last_failure'] else None, 'tw')} UTC+08:00" + details)


class OpenCutoffHistory(CutoffHistory):
    """Independent schema2 file; old code continues to use its untouched v1 file."""
    source = "open"
    time_kind = "upstream_fetched"
    contract_version = "moenotes:challenge-ranking/1"
    schema_version = 2

    def _initialize_store(self, db):
        """Initialize subclass identity inside the schema transaction, before any data."""

    def _connect(self, *, write=False):
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=.15)
        else:
            db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=.15)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == compressed.VERSION:
                db.close()
                return compressed.open_store(self.path, write=write, legacy_version=self.schema_version)
            if version not in ({0, self.schema_version} if write else {self.schema_version}):
                raise sqlite3.DatabaseError("unsupported formal history version")
            if write:
                if version == 0:
                    # This happens only in the independent file. A v1 file is
                    # rejected before DDL and is never migrated in place.
                    db.execute("BEGIN IMMEDIATE")
                    # Another writer may have initialized while this one waited.
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    if version not in {0, self.schema_version}:
                        raise sqlite3.DatabaseError("unsupported formal history version")
                    if version == 0:
                        self._initialize_store(db)
                        # executescript would commit the identity transaction first.
                        for statement in SCHEMA.split(';'):
                            if statement.strip():
                                db.execute(statement)
                        if db.execute("SELECT count(*) FROM observations").fetchone()[0]:
                            raise sqlite3.DatabaseError("unidentified existing observations")
                        columns = {r[1] for r in db.execute("PRAGMA table_info(observations)")}
                        for name, default in (("source", self.source), ("time_kind", self.time_kind),
                                              ("contract_version", self.contract_version)):
                            if name not in columns:
                                db.execute(f"ALTER TABLE observations ADD COLUMN {name} TEXT NOT NULL DEFAULT '{default}'")
                    db.execute(f"PRAGMA user_version={self.schema_version}")
                    db.commit()
                columns = {r[1] for r in db.execute("PRAGMA table_info(observations)")}
                if not {"source", "time_kind", "contract_version"} <= columns:
                    raise sqlite3.DatabaseError("missing formal provenance")
            return db
        except BaseException:
            db.close()
            raise

    def record(self, event, board, *, _clock_provenance=None):
        if (getattr(board, "source", "") != self.source or getattr(board, "time_kind", "") != self.time_kind
                or getattr(board, "contract_version", "") != self.contract_version):
            return "wrong_source"
        if not self._ms(board.fetched_ms):
            self.failure(event.server, event.event_id, board.song.challenge_id, "unknown_time")
            return "unknown_time"
        return super().record(event, board, _clock_provenance=_clock_provenance)

    def read(self, event, song, ranks, **kwargs):
        view = super().read(event, song, ranks, **kwargs)
        return replace(view, points=tuple(replace(p, source=self.source, time_kind=self.time_kind) for p in view.points))


class HaneokaCutoffHistory(OpenCutoffHistory):
    """Schema3 history with auditable HTTP-Date clock calibration; old readers remain compatible."""
    source = "haneoka"
    time_kind = "tracker_observed_via_haneoka"
    contract_version = "haneoka:challenge-ranking/1"
    schema_version = 3

    def _quarantine_clock(self, event, board):
        """Keep rejected observations separately; never reinterpret their timestamps."""
        if not self.writable():
            return "disabled" if not self.enabled else self.last_error
        if not self._lock.acquire(timeout=0.15):
            self.last_error = "busy"
            return "busy"
        try:
            key = self._key(event, board.song)
            if key[0] not in {"jp", "tw", "kr", "en"}:
                return "invalid_identity"
            received = self._ms(board.received_ms) or int(self.clock() * 1000)
            raw = board.observed_scores if board.observed_scores is not None else board.scores
            scores = json.dumps([n if type(n) is int and n >= 0 else None for n in raw[:100]], separators=(',', ':'))
            with closing(self._connect(write=True)) as db, db:
                db.executescript(QUARANTINE_SCHEMA)
                db.execute("INSERT OR IGNORE INTO clock_quarantine VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (*key, str(board.song.music_id), received, board.fetched_ms, board.server_ms,
                            board.http_date_ms, scores, board.source, board.time_kind, board.contract_version,
                            board.quality, board.song.collect_status))
                self._save_quarantine_provenance(db, event, board)
                db.execute("INSERT INTO clock_pending VALUES(?,?,?,?,?) ON CONFLICT(server,event,challenge) DO UPDATE SET first_ms=min(first_ms,excluded.first_ms),last_ms=max(last_ms,excluded.last_ms)",
                           (*key, received, received))
                db.execute("INSERT OR IGNORE INTO gaps VALUES(?,?,?,?,?)", (*key, received, 'clock_skew'))
                db.execute("INSERT OR REPLACE INTO health VALUES('last_failure',?)", (str(received),))
                db.execute("INSERT OR REPLACE INTO health VALUES('last_quality','clock_skew')")
            self.last_error = ""
            _LOGGER.warning("History clock_skew: server=%s event=%s challenge=%s; raw observation quarantined, excluded from trends", *key)
            return "clock_skew"
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            self.last_error = "storage_error"
            _LOGGER.error("History clock quarantine storage failed: server=%s event=%s challenge=%s", *key)
            return "storage_error"
        finally:
            self._lock.release()

    def record(self, event, board):
        if (getattr(board, "source", "") != self.source or getattr(board, "time_kind", "") != self.time_kind
                or getattr(board, "contract_version", "") != self.contract_version):
            return "wrong_source"
        server, received = self._ms(board.server_ms), self._ms(board.received_ms)
        if server and received and abs(server - received) > 60000:
            date, fetched = self._ms(board.http_date_ms), self._ms(board.fetched_ms)
            # Only the same HTTPS response's Date, independently close to local
            # receipt, may anchor the source-relative age. Never hard-code 130s.
            if not date or abs(date - received) > 5000 or not fetched or fetched > server + 1000:
                return self._quarantine_clock(event, board)
            adjusted = replace(board, fetched_ms=fetched + date - server, server_ms=date)
            return super().record(event, adjusted, _clock_provenance=(fetched, server, date))
        return super().record(event, board)

    def read(self, event, song, ranks, **kwargs):
        view = super().read(event, song, ranks, **kwargs)
        if not view.points:
            return view
        try:
            with closing(self._connect()) as db:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clock_calibrations'").fetchone()
                calibrated = exists and db.execute("SELECT 1 FROM clock_calibrations WHERE server=? AND event=? AND challenge=? AND source_ms<>raw_source_ms LIMIT 1",
                                                  self._key(event, song)).fetchone()
            if calibrated:
                return replace(view, warning="；".join(filter(None, (view.warning,
                    "部分历史时间按 HTTP Date 与来源相对年龄校准，含秒精度及网络误差。"))))
        except (sqlite3.Error, OSError):
            return replace(view, warning="；".join(filter(None, (view.warning, "时钟校准记录暂不可读。"))))
        return view


class TrackerCutoffHistory(HaneokaCutoffHistory):
    """Preserve tracker history format while recording same-response clock provenance."""
    source = "tracker"
    time_kind = "tracker_observed"
    contract_version = "tracker/1"
    schema_version = 1
    supports_clock_calibration = True
    _connect = CutoffHistory._connect

    def record(self, event, board):
        if (getattr(board, "source", "") != self.source or getattr(board, "time_kind", "") != self.time_kind
                or getattr(board, "contract_version", "") != self.contract_version):
            return "wrong_source"
        server, received = self._ms(board.server_ms), self._ms(board.received_ms)
        date, fetched = self._ms(board.http_date_ms), self._ms(board.fetched_ms)
        if not server or not received or not fetched:
            return CutoffHistory.record(self, event, board)
        skewed = abs(server - received) > 60000
        if skewed:
            if not date or abs(date - received) > 5000 or not fetched or fetched > server + 1000:
                return self._quarantine_clock(event, board)
        estimated = fetched + date - server if skewed else fetched
        try:
            with self._lock:
                if self.path.exists():
                    with closing(self._connect()) as db:
                        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clock_calibrations'").fetchone()
                        previous = db.execute(
                            "SELECT DISTINCT source_ms FROM clock_calibrations WHERE server=? AND event=? AND challenge=? AND raw_source_ms=?",
                            (*self._key(event, board.song), fetched)).fetchall() if exists else []
                    if len(previous) > 1:
                        return self._quarantine_clock(event, board)
                    if previous:
                        estimated = previous[0][0]
                adjusted = replace(board, fetched_ms=estimated, server_ms=date if skewed else server)
                return CutoffHistory.record(self, event, adjusted, _clock_provenance=(fetched, server, date))
        except (sqlite3.Error, OSError, ValueError):
            self.last_error = "storage_error"
            return "storage_error"


ARCHIVE_IDENTITY_CONFLICT = '单曲榜各来源保存的活动时间或挑战曲关联不同'
ARCHIVE_WINDOW_UNKNOWN = '部分单曲榜来源缺少可核对的完整活动时间'


def merge_archive_events(previous, event, *, prefer_new=False):
    """Keep the evidence from every song store, including conflicts and missing dates."""
    if previous is None:
        return event
    notes = [*previous.notes, *event.notes]
    bounds = ((previous.start_ms, event.start_ms), (previous.end_ms, event.end_ms))
    if any(a != b for a, b in bounds if a is not None and b is not None):
        notes.append(ARCHIVE_IDENTITY_CONFLICT)
    if any(None in pair for pair in bounds):
        notes.append(ARCHIVE_WINDOW_UNKNOWN)
    songs = {song.challenge_id: song for song in previous.songs}
    for song in event.songs:
        saved = songs.get(song.challenge_id)
        if saved and saved.music_id != song.music_id:
            notes.append(ARCHIVE_IDENTITY_CONFLICT)
        if prefer_new or saved is None or song.names:
            songs[song.challenge_id] = song
    base = event if prefer_new or event.metadata_version != 'unknown' else previous
    return replace(base, songs=tuple(songs.values()), notes=tuple(dict.fromkeys(notes)),
                   start_ms=previous.start_ms if previous.start_ms is not None else event.start_ms,
                   end_ms=previous.end_ms if previous.end_ms is not None else event.end_ms)


class SourceHistory:
    """Route new writes by source, read bounded segments across independent files."""
    def __init__(self, legacy, formal, *, active="tracker", haneoka=None):
        self.stores = {"tracker": legacy, "open": formal}
        if haneoka is not None:
            self.stores["haneoka"] = haneoka
        if len({h.path.resolve() for h in self.stores.values()}) != len(self.stores) or active not in self.stores:
            raise ValueError("history source paths must be independent")
        self.legacy, self.formal, self.active = legacy, formal, active

    @property
    def writer(self):
        return self.stores[self.active]

    @property
    def enabled(self):
        return self.writer.enabled

    @property
    def last_error(self):
        return self.writer.last_error

    def writable(self):
        return self.writer.writable()

    @property
    def supports_clock_calibration(self):
        return bool(getattr(self.writer, "supports_clock_calibration", False))

    @property
    def supports_provider_history(self):
        return bool(getattr(self.writer, 'supports_provider_history', False))

    def read_board(self, event, board, ranks, **kwargs):
        store = self.stores.get(board.source)
        if store is None:
            return HistoryView(warning='该来源没有历史存储。')
        if board.provider is not None:
            if not getattr(store, 'supports_provider_history', False):
                return HistoryView(warning='provider历史分区未接线。')
            return store.read_board(event, board, ranks, **kwargs)
        view = store.read(event, board.song, ranks, **kwargs)
        if board.source == "tracker" and store.enabled:
            return self._with_archive(event, board.song, ranks, view, max_points=kwargs.get("max_points", 20000))
        return view

    def _with_archive(self, event, song, ranks, view, *, max_points):
        path = self.legacy.path.with_name("haneoka-cutoff-archive-v1.sqlite3")
        if view.total > max_points or not path.is_file():
            return view
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                if db.execute("PRAGMA user_version").fetchone() != (1,):
                    raise ValueError("unsupported archive schema")
                rows = db.execute(
                    "SELECT observed_ms,scores FROM observations WHERE server=? AND event=? AND challenge=? AND music=? "
                    "ORDER BY observed_ms LIMIT ?",
                    (event.server, str(event.event_id), str(song.challenge_id), str(song.music_id), max_points + 1),
                ).fetchall()
            if len(rows) > max_points:
                raise ValueError("archive exceeds point budget")
            stamps, breaks = [], []
            previous_valid = False
            for point in view.points:
                valid = point.quality == "valid"
                if valid:
                    stamps.append(point.time_ms)
                    breaks.append(point.break_before or not previous_valid)
                previous_valid = valid
            archive = []
            for stamp, encoded in rows:
                slot = bisect.bisect_left(stamps, stamp)
                if slot < len(stamps) and (stamp == stamps[slot] or not breaks[slot]):
                    continue
                scores = json.loads(encoded)
                if (type(stamp) is not int or stamp <= 0 or not isinstance(scores, list) or not 0 < len(scores) <= 100
                        or any(type(score) is not int or score < 0 for score in scores)):
                    raise ValueError("invalid archive observation")
                values = tuple(scores[rank - 1] if rank <= len(scores) else None for rank in ranks)
                if any(value is not None for value in values):
                    # No Taki receipt time exists for these observations.
                    archive.append(HistoryPoint(stamp, values, 0, break_before=True, source="haneoka_archive",
                                                time_kind="official_observed_via_haneoka", provider="official"))
            if view.total + len(archive) > max_points:
                raise ValueError("combined history exceeds point budget")
        except (OSError, sqlite3.Error, ValueError, TypeError, IndexError):
            return replace(view, warning=" ".join(filter(None, (view.warning, "Haneoka 补录暂不可用。"))))
        if not archive:
            return view
        points = []
        for point in sorted((*view.points, *archive), key=lambda point: point.time_ms):
            if points and point.source != points[-1].source and not point.break_before:
                point = replace(point, break_before=True)
            points.append(point)
        note = "Haneoka 补录按实际观测时间显示，缺测处留空。"
        return HistoryView(tuple(points), " ".join(filter(None, (view.warning, note))), view.total + len(archive))

    def record(self, event, board):
        source = getattr(board, "source", "tracker")
        if source != self.active:
            return "wrong_source"
        return self.writer.record(event, board)

    def failure(self, *args, **kwargs):
        return self.writer.failure(*args, **kwargs)

    def events(self, server):
        events = {}
        for store in self.stores.values():
            for event in store.events(server):
                events[event.event_id] = merge_archive_events(events.get(event.event_id), event)
        return tuple(events.values())

    def latest(self, event, song):
        from .moenotes_events import display_time, zone_label
        boards = {key: store.latest(event, song) for key, store in self.stores.items()}
        partitioned = [b for b in boards.values() if b.provider is not None and b.has_values]
        if partitioned:
            # Source clocks are not comparable. Select a whole received observation;
            # read_board subsequently selects only its exact partition.
            return max(partitioned, key=lambda b: b.received_ms or -1)
        notes = [n for b in boards.values() for n in b.notes]
        while True:
            latest = max(boards.values(), key=lambda b: (b.fetched_ms or -1, b.received_ms or -1))
            tied = [key for key, b in boards.items() if b.fetched_ms is not None and b.fetched_ms == latest.fetched_ms]
            if not any(boards[key].scores != latest.scores for key in tied):
                if any(a and b and a != b for key in tied for field in ('player_ids', 'player_names')
                       for a, b in zip(getattr(latest, field), getattr(boards[key], field))):
                    return replace(latest, player_ids=(), player_names=(), player_details=(),
                                   notes=tuple(dict.fromkeys((*notes, '同一时间的多来源玩家身份冲突，分数保留，身份未选择。'))))
                return replace(latest, notes=tuple(dict.fromkeys((*notes, *latest.notes))))
            notes.append(f'{display_time(latest.fetched_ms, event.server)} {zone_label(event.server)} '
                         '同一时间的多来源历史冲突，已跳过该时间点。')
            for key in tied:
                boards[key] = self.stores[key].latest(event, song, before_ms=latest.fetched_ms)
                notes.extend(boards[key].notes)

    def read(self, event, song, ranks, *, max_points=20000, **kwargs):
        views = [h.read(event, song, ranks, max_points=max_points, **kwargs) for h in self.stores.values()]
        total = sum(view.total for view in views)
        if total > max_points:
            return HistoryView(warning="多来源历史点超出本次绘图预算，仅展示当前值；原始历史完整保留。", total=total)
        ordered = sorted((p for view in views for p in view.points), key=lambda p: (p.time_ms, p.source))
        points, switched = [], False
        for p in ordered:
            change = bool(points and points[-1].source != p.source)
            switched |= change
            points.append(replace(p, break_before=p.break_before or change))
        warnings = [v.warning for v in views if v.warning and (v.points or not ordered)]
        if switched:
            warnings.append("历史包含不同来源段（" + "、".join(sorted({p.source for p in points})) + "），切换处断线，时间口径不可等同。")
        return HistoryView(tuple(points), " ".join(dict.fromkeys(warnings)), total)

    def status(self):
        return self.writer.status()

    def status_text(self):
        return f"当前历史来源：{self.active}；旧库保留，新旧来源查询时断线。\n" + self.writer.status_text()


def configure_sources(repository, settings):
    """Composition only. No secret-file access, source requests or sampler start."""
    from .moenotes_open import OpenClient, OpenEventCutoffRepository
    from .haneoka.event_cutoffs import HaneokaEventCutoffRepository
    source = repository.event_cutoffs
    if settings.cutoff_source == "haneoka":
        if not isinstance(source, HaneokaEventCutoffRepository):
            from .haneoka.event_metadata import EventMetadataRepository
            metadata = EventMetadataRepository(settings.cache_file.parent / "haneoka-event-metadata-v1")
            source = repository.event_cutoffs = HaneokaEventCutoffRepository(
                settings.cache_file.parent / "haneoka-cutoff-v1", metadata=metadata)
    elif settings.cutoff_source == "open" and not isinstance(source, OpenEventCutoffRepository):
        source = OpenEventCutoffRepository(settings.cache_file.parent / "moenotes-open-cutoff-v1",
                                          client=OpenClient(settings.moenotes_open_secret,
                                                            state_file=settings.cache_file.with_name("moenotes-open-admission-v1.json")))
        repository.event_cutoffs = source
    elif settings.cutoff_source == "open":
        source.client.configure(settings.moenotes_open_secret)
    elif isinstance(source, (OpenEventCutoffRepository, HaneokaEventCutoffRepository)):
        from .moenotes_events import EventCutoffRepository
        source = repository.event_cutoffs = EventCutoffRepository(settings.cache_file.parent / "moenotes-cutoff-v1")
    source.scheduled_history_only = settings.cutoff_source == "tracker"
    legacy = TrackerCutoffHistory(settings.cutoff_history_file or settings.cache_file.with_name("moenotes-history-v1.sqlite3"),
                          enabled=settings.cutoff_history_enabled, min_free_mb=settings.cutoff_history_min_free_mb)
    formal = OpenCutoffHistory(settings.moenotes_open_history_file or settings.cache_file.with_name("moenotes-open-history-v2.sqlite3"),
                              enabled=settings.cutoff_history_enabled, min_free_mb=settings.cutoff_history_min_free_mb)
    haneoka = HaneokaCutoffHistory(settings.cache_file.with_name("haneoka-cutoff-history-v3.sqlite3"),
                                  enabled=settings.cutoff_history_enabled, min_free_mb=settings.cutoff_history_min_free_mb)
    from .history_partitions import ProviderHistory
    haneoka = ProviderHistory(haneoka)
    source.history = SourceHistory(legacy, formal, active=settings.cutoff_source, haneoka=haneoka)
    source.score_display_limit = settings.cutoff_score_display_limit
    from .total_rankings import TotalRankingHistory, TotalRankingRepository, fetch_haneoka_total, fetch_moenotes_total
    from .haneoka.total_history import TotalArchive
    total_file = ('tracker-total-rankings-v2.sqlite3' if settings.cutoff_source == 'tracker'
                  else 'haneoka-total-rankings-v2.sqlite3' if settings.cutoff_source == 'haneoka'
                  else 'open-total-rankings-v1.sqlite3')
    total_adapter = {'tracker': fetch_moenotes_total, 'haneoka': fetch_haneoka_total}.get(settings.cutoff_source)
    total_fetch = (lambda event, deadline: total_adapter(source, event, deadline)) if total_adapter else None
    source.total_rankings = TotalRankingRepository(TotalRankingHistory(
        settings.cache_file.with_name(total_file),
        settings.cutoff_source, enabled=settings.cutoff_history_enabled,
        min_free_mb=settings.cutoff_history_min_free_mb,
        compressed=settings.cutoff_source in {'tracker', 'haneoka'}), fetch=total_fetch,
        archive=TotalArchive(clock=source.clock, monotonic=source.monotonic) if total_adapter else None,
        clock=source.clock if total_fetch is not None else time.time)
    from .player_observations import PlayerObservations
    source.player_observations = PlayerObservations(source)
