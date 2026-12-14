# L3
# Input: Validated official Arena pages from direct queries or the public sampler.
# Output: Private query history plus public observations for the same instance and app.
# Pos: Sources / optional local Arena history, separate from event databases.
# Effects: SQLite writes and local expiry only when explicitly enabled.
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import logging
from pathlib import Path
import secrets
import shutil
import sqlite3
import time
import zlib

from ..domain.arena_history import ArenaPage, ArenaRow, ArenaSlot
from ..domain.public_queries import PublicQueryError
from .history_compression import envelope, unenvelope


_IDENTITY_MS = 30 * 86_400_000
_APP = 0x54414B41


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _open(db):
    app = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not app and not version and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
        db.execute(f"PRAGMA application_id={_APP}")
        db.execute("PRAGMA user_version=1")
        db.execute("CREATE TABLE local_key (secret BLOB NOT NULL)")
        db.execute("INSERT INTO local_key VALUES (?)", (secrets.token_bytes(32),))
        db.execute("""CREATE TABLE observations (
            board TEXT, first_pos INTEGER, observed INTEGER, received INTEGER NOT NULL,
            snapshot TEXT, scores TEXT NOT NULL, players TEXT, conflict INTEGER DEFAULT 0,
            PRIMARY KEY(board,first_pos,observed)) WITHOUT ROWID""")
        db.execute("CREATE INDEX retention ON observations(received) WHERE players IS NOT NULL")
        db.execute("CREATE INDEX provenance ON observations(board,first_pos,snapshot) WHERE snapshot IS NOT NULL")
    elif app != _APP or version != 1:
        raise PublicQueryError("storage_error", "激奏历史库版本不匹配。")
    row = db.execute("SELECT secret FROM local_key").fetchone()
    if not row or not isinstance(row[0], bytes) or len(row[0]) != 32:
        raise PublicQueryError("storage_error", "激奏历史库缺少本地标识。")
    return row[0]


def _prune(db, cutoff_ms):
    db.execute("PRAGMA secure_delete=ON")
    db.execute("UPDATE observations SET players=NULL WHERE players IS NOT NULL AND received<=?",
               (cutoff_ms,))


def expire_arena_players(path, now):
    """Prune an existing store even if users stop looking up the leaderboard."""
    try:
        if not path.is_file() or path.is_symlink():
            return
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=0.15)) as db, db:
            if (db.execute("PRAGMA application_id").fetchone()[0] != _APP
                    or db.execute("PRAGMA user_version").fetchone()[0] != 1):
                raise ValueError("arena_history_version")
            # Leave room for the next minute of local maintenance.
            cutoff = int(now * 1000) - _IDENTITY_MS + 120_000
            if db.execute("SELECT 1 FROM observations WHERE players IS NOT NULL AND received<=? LIMIT 1",
                          (cutoff,)).fetchone():
                _prune(db, cutoff)
    except (sqlite3.Error, OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("Arena player expiry failed type=%s", type(exc).__name__)


@contextmanager
def _transaction(path, min_bytes, now, *, timeout=0.15):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(path.parent).free < min_bytes:
            raise PublicQueryError("low_disk", "本地空间不足，激奏历史暂不可用。")
        with closing(sqlite3.connect(path, timeout=timeout)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            secret = _open(db)
            _prune(db, now - _IDENTITY_MS)
            yield db, secret
    except PublicQueryError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError) as exc:
        raise PublicQueryError("storage_error", "本地激奏历史暂不可用。") from exc


def _board(secret, scope, region, band, sid):
    key = hmac.digest(secret, _encode((*scope, region, band, sid)).encode(), "sha256")
    return hashlib.sha256(key).hexdigest(), key


def _samples(instance, app):
    # A different tuple length makes this disjoint from every conversation/permission scope.
    return "arena-samples-v1", instance, app


def _token(key, profile):
    return hmac.digest(key, profile.encode("ascii"), "sha256").hex()


def _payload(values, sampled):
    # Only the new public namespace uses checksummed compressed payloads. Keep v1 conversations
    # byte-compatible so an older backend can still read, append and expire player records.
    text = _encode(values)
    if not sampled:
        return text
    raw = text.encode()
    if len(raw) > 65536:
        raise PublicQueryError("invalid_source", "激奏榜页数据过大。")
    return envelope(raw)


def _text(value):
    return unenvelope(value).decode() if isinstance(value, bytes) else value


def _record(db, board, key, page, now, *, sampled=False):
    scores, players = [], []
    for slot in page.slots:
        row = slot.row
        scores.append((row.rank, row.ap, row.state))
        if page.first == 1:
            token = _token(key, slot.profile) if slot.profile else None
            players.append((token, row.name if not sampled and row.position <= 10 else None))
    snapshot = hashlib.sha256(page.snapshot_id.encode()).hexdigest() if page.snapshot_id else None
    written = db.execute("""INSERT INTO observations (board, first_pos, observed, received, snapshot, scores, players)
                  VALUES (?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(board,first_pos,observed) DO UPDATE SET conflict=1
                  WHERE scores <> excluded.scores
                     OR (players IS NOT NULL AND players IS NOT excluded.players)""",
               (board, page.first, page.observed_ms, now, snapshot, _payload(scores, sampled),
                _payload(players, sampled) if players else None)).rowcount
    if snapshot:
        db.execute("""UPDATE observations SET conflict=1
                      WHERE board=? AND first_pos=? AND snapshot=? AND EXISTS (
                          SELECT 1 FROM observations WHERE board=? AND first_pos=? AND snapshot=? AND observed<>?
                      )""", (board, page.first, snapshot, board, page.first, snapshot, page.observed_ms))
    if sampled:
        if db.execute("SELECT conflict FROM observations WHERE board=? AND first_pos=? AND observed=?",
                      (board, page.first, page.observed_ms)).fetchone()[0]:
            return "conflict"
        return "stored" if written else "duplicate"


def record_arena_sample(path, instance, app, region, band, page, now):
    """Only the background task writes this namespace. Never persist public names or raw IDs."""
    # A background commit may wait for a foreground season read without delaying the user.
    with _transaction(path, 512 * 1024 * 1024, now, timeout=2) as (db, secret):
        board, key = _board(secret, _samples(instance, app), region, band, page.season_id)
        return _record(db, board, key, page, now, sampled=True)


def _decode(sid, first, record, positions, race, aliases=None):
    observed, snapshot, values, identities, conflict = record
    scores = json.loads(values)
    players = json.loads(_text(identities)) if identities is not None else None
    if (not isinstance(scores, list) or len(scores) > 100 or type(observed) is not int
            or players is not None and (not isinstance(players, list) or len(players) != len(scores))):
        raise ValueError("invalid stored Arena page")
    slots = []
    for p in range(first, first + len(scores)) if race else positions:
        index = p - first
        if not 0 <= index < 100:
            continue
        rank = ap = player = name = None
        state = "absent"
        if conflict:
            state = "conflict"
        elif index < len(scores):
            rank, ap, state = scores[index]
            if (rank is not None and (type(rank) is not int or not 1 <= rank <= p)
                    or state not in ("value", "missing", "null", "source_zero")
                    or ap is not None and (type(ap) is not int or ap < 0)
                    or (state == "value") != (ap is not None and ap > 0)
                    or (state == "source_zero") != (ap == 0)):
                raise ValueError("invalid stored Arena values")
            if players:
                player, name = players[index]
                if (player is not None and (not isinstance(player, str) or len(player) != 64)
                        or name is not None and not isinstance(name, str)):
                    raise ValueError("invalid stored Arena identity")
                if aliases is not None:
                    player = aliases.get(player)
        # Long races can span thousands of first pages. Only the ten end players can
        # contribute to the result. Preserve even an empty frame so it breaks the line.
        if aliases is not None and player is None:
            continue
        slots.append(ArenaSlot(ArenaRow(p, rank, name, ap, observed, state), player))
    return ArenaPage(sid, first, observed, snapshot, tuple(slots))


class ArenaHistory:
    def __init__(self, path, *, scope, access, enabled=False, min_free_mb=512, clock=time.time):
        if (not isinstance(scope, tuple) or len(scope) != 5
                or not all(isinstance(s, str) and s.strip() for s in scope)
                or access not in ("public", "authorized")):
            raise ValueError("trusted Arena history scope required")
        self.path = Path(path)
        self.enabled = enabled is True
        self._scope = (*scope, access)
        self._min_bytes = max(0, min_free_mb) * 1024 * 1024
        self._clock = clock

    def exchange(self, region, band, seasons, positions, pages, *, race, start_ms, end_ms):
        if not self.enabled:
            return pages
        if not pages and not self.path.exists():
            return ()
        now = int(self._clock() * 1000)
        batches, scopes = [], []
        windows = sorted({(p - 1) // 100 * 100 + 1 for p in positions})
        with _transaction(self.path, self._min_bytes, now) as (db, secret):
            for season in seasons:
                sid = season["seasonId"]
                board, key = _board(secret, self._scope, region, band, sid)
                shared, public_key = _board(secret, _samples(*self._scope[:2]), region, band, sid)
                aliases = {}
                for page in pages:
                    if page.season_id == sid:
                        _record(db, board, key, page, now)
                        if race:
                            # Translate only identities actually present in this trusted end page.
                            aliases = {_token(public_key, s.profile): _token(key, s.profile)
                                       for s in page.slots if s.row.position <= 10 and s.profile}
                lower = start_ms if start_ms is not None else season["startAt"]
                upper = end_ms if end_ms is not None else season["endAt"]
                scopes.append((sid, board, shared, lower, upper, aliases))
            # Release the writer before fetching potentially several seasons. Each aligned
            # window has an independent source timestamp and needs only a short read lock.
            db.commit()
            for sid, board, shared, lower, upper, aliases in scopes:
                for first in windows:
                    rows = db.execute("""SELECT observed,snapshot,scores,
                        CASE WHEN ? AND received<=? THEN players END, conflict, board
                        FROM observations WHERE board IN (?,?) AND first_pos=? AND observed BETWEEN ? AND ?""",
                        (race, now, board, shared, first, lower, upper)).fetchall()
                    batches.append((sid, first, shared, rows, aliases))
        # Decode outside the write lock, particularly for full-season charts.
        result = []
        try:
            for sid, first, shared, rows, aliases in batches:
                if race and not pages:
                    # A historical-only race has no live IDs to bridge the two HMAC namespaces.
                    # Keep one complete source, preferring the one covering both requested ends.
                    def coverage(public):
                        times = {r[0] for r in rows if (r[5] == shared) == public and not r[4] and r[3]}
                        return (end_ms in times, len(times) > 1, start_ms in times, len(times), max(times, default=0))
                    public = coverage(True) > coverage(False)
                    rows = [r for r in rows if (r[5] == shared) == public]
                local = {r[0]: r for r in rows if r[5] != shared}
                private_aliases = {player: player for player in aliases.values()}
                for row in rows:
                    sampled = row[5] == shared
                    other = local.get(row[0])
                    scores = _text(row[2])
                    if sampled and other and (row[1], scores) == other[1:3] and not row[4]:
                        continue
                    record = (row[0], row[1], scores, row[3], row[4])
                    match = None
                    if race and pages and row[0] != end_ms:
                        match = aliases if sampled else private_aliases
                    result.append(_decode(sid, first, record, positions, race, match))
        except (ValueError, TypeError, RecursionError, zlib.error) as exc:
            raise PublicQueryError("storage_error", "本地激奏历史暂不可用。") from exc
        return result
