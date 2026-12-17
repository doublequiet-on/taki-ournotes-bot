# L3
# Input: Validated official Arena pages from the current foreground query.
# Output: Scope-bound observations for requested seasons and windows.
# Pos: Sources / optional local Arena history, separate from event databases.
# Effects: Foreground observations and local expiry only when explicitly enabled.
from contextlib import closing
import hashlib
import hmac
import json
import logging
from pathlib import Path
import secrets
import shutil
import sqlite3
import time

from ..domain.arena_history import ArenaPage, ArenaRow, ArenaSlot
from ..domain.player_watch import Entry, Frame, player_detail
from ..domain.public_queries import PublicQueryError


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


def _record(db, board, key, page, now):
    scores, players = [], []
    for slot in page.slots:
        row = slot.row
        scores.append((row.rank, row.ap, row.state))
        if page.first == 1:
            token = hmac.digest(key, slot.profile.encode("ascii"), "sha256").hex() if slot.profile else None
            players.append((token, row.name if row.position <= 10 else None))
    snapshot = hashlib.sha256(page.snapshot_id.encode()).hexdigest() if page.snapshot_id else None
    db.execute("""INSERT INTO observations (board, first_pos, observed, received, snapshot, scores, players)
                  VALUES (?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(board,first_pos,observed) DO UPDATE SET conflict=1
                  WHERE scores <> excluded.scores
                     OR (players IS NOT NULL AND players IS NOT excluded.players)""",
               (board, page.first, page.observed_ms, now, snapshot, _encode(scores),
                _encode(players) if players else None))
    if players and any(slot.cards and slot.profile for slot in page.slots):
        # Keep v1 players as (HMAC, top-ten name). A previous version pruning those rows
        # must also erase the corresponding compact deck identities.
        db.execute("""CREATE TABLE IF NOT EXISTS arena_decks (
            board TEXT, observed INTEGER, cards TEXT, PRIMARY KEY(board,observed)) WITHOUT ROWID""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS expire_arena_decks AFTER UPDATE OF players ON observations
            WHEN NEW.first_pos=1 AND NEW.players IS NULL BEGIN
            DELETE FROM arena_decks WHERE board=OLD.board AND observed=OLD.observed; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS delete_arena_decks AFTER DELETE ON observations
            WHEN OLD.first_pos=1 BEGIN
            DELETE FROM arena_decks WHERE board=OLD.board AND observed=OLD.observed; END""")
        decks = _encode([slot.cards if slot.profile else () for slot in page.slots])
        db.execute("""INSERT INTO arena_decks SELECT board, observed, ? FROM observations
            WHERE board=? AND first_pos=1 AND observed=? AND players IS NOT NULL AND conflict=0
            ON CONFLICT(board,observed) DO UPDATE SET cards=NULL WHERE cards<>excluded.cards""",
                   (decks, board, page.observed_ms))
    if snapshot:
        db.execute("""UPDATE observations SET conflict=1
                      WHERE board=? AND first_pos=? AND snapshot=? AND EXISTS (
                          SELECT 1 FROM observations WHERE board=? AND first_pos=? AND snapshot=? AND observed<>?
                      )""", (board, page.first, snapshot, board, page.first, snapshot, page.observed_ms))


def _decode(sid, first, record, positions, race):
    observed, snapshot, values, identities, conflict = record
    scores = json.loads(values)
    players = json.loads(identities) if identities is not None else None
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
        slots.append(ArenaSlot(ArenaRow(p, rank, name, ap, observed, state), player))
    return ArenaPage(sid, first, observed, snapshot, tuple(slots))


def _player_frame(page, matches, encoded):
    rows, seen = {}, set()
    decks = json.loads(encoded) if encoded is not None else []
    if not isinstance(decks, list) or decks and len(decks) != len(page.slots):
        raise ValueError("invalid stored Arena decks")
    for index, slot in enumerate(page.slots):
        if slot.profile is None or slot.score is None:
            continue
        if slot.profile in seen:
            raise ValueError("duplicate stored Arena player")
        seen.add(slot.profile)
        profile = matches.get(slot.profile)
        if profile is None:
            continue
        detail = None
        if decks and decks[index]:
            if not isinstance(decks[index], list) or len(decks[index]) > 5:
                raise ValueError("invalid stored Arena deck")
            detail = player_detail({"cards": [
                {"slot": pos, "memberCardId": member, "supportCardId": support}
                for pos, member, support in decks[index]]})
        row = slot.row
        rows[profile] = Entry(row.position, row.rank, slot.score, row.name, detail)
    return Frame(page.observed_ms, rows, len(seen) == 100)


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

    def _key(self, secret, region, band, sid):
        scope = _encode((*self._scope, region, band, sid)).encode()
        key = hmac.digest(secret, scope, "sha256")
        return key, hashlib.sha256(key).hexdigest()

    def player_frames(self, region, band, season, players):
        """Resolve only requested public IDs against the scoped first-page tokens still in retention."""
        if not self.enabled or not players or not self.path.is_file() or self.path.is_symlink():
            return ()
        sid = season["seasonId"]
        try:
            with closing(sqlite3.connect(self.path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                key, board = self._key(_open(db), region, band, sid)
                matches = {hmac.digest(key, p.encode("ascii"), "sha256").hex(): p for p in players}
                now = int(self._clock() * 1000)
                decks = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='arena_decks'").fetchone()
                extra = "d.cards" if decks else "NULL"
                join = "LEFT JOIN arena_decks d USING (board,observed)" if decks else ""
                records = db.execute(f"""SELECT o.observed,o.snapshot,o.scores,o.players,o.conflict,{extra}
                    FROM observations o {join} WHERE o.board=? AND o.first_pos=1 AND o.conflict=0
                    AND o.observed BETWEEN ? AND ? AND o.players IS NOT NULL AND o.received>? AND o.received<=?
                    ORDER BY o.observed""", (board, season["startAt"], season["endAt"], now - _IDENTITY_MS, now))
                return tuple(_player_frame(_decode(sid, 1, rec[:5], (), True), matches, rec[5]) for rec in records)
        except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError) as exc:
            raise PublicQueryError("storage_error", "本地激奏历史暂不可用。") from exc

    def exchange(self, region, band, seasons, positions, pages, *, race, start_ms, end_ms):
        if not self.enabled:
            return pages
        if not pages and not self.path.exists():
            return ()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.path.parent).free < self._min_bytes:
                raise PublicQueryError("low_disk", "本地空间不足，激奏历史暂不可用。")
            with closing(sqlite3.connect(self.path, timeout=0.15)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                secret = _open(db)
                now = int(self._clock() * 1000)
                _prune(db, now - _IDENTITY_MS)
                result = []
                for season in seasons:
                    sid = season["seasonId"]
                    key, board = self._key(secret, region, band, sid)
                    for page in pages:
                        if page.season_id == sid:
                            _record(db, board, key, page, now)
                    lower = start_ms if start_ms is not None else season["startAt"]
                    upper = end_ms if end_ms is not None else season["endAt"]
                    for first in sorted({(p - 1) // 100 * 100 + 1 for p in positions}):
                        records = db.execute("""SELECT observed,snapshot,scores,
                            CASE WHEN ? AND received<=? THEN players END, conflict
                            FROM observations WHERE board=? AND first_pos=? AND observed BETWEEN ? AND ?
                            ORDER BY observed""", (race, now, board, first, lower, upper))
                        result.extend(_decode(sid, first, row, positions, race) for row in records)
                return result
        except PublicQueryError:
            raise
        except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError) as exc:
            raise PublicQueryError("storage_error", "本地激奏历史暂不可用。") from exc
