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
import struct
import time
import zlib

from ..domain.arena_history import ArenaPage, ArenaRow, ArenaSlot
from ..domain.player_watch import Entry, Frame, player_detail
from ..domain.public_queries import PublicQueryError
from . import arena_blocks
from .history_compression import unenvelope


_IDENTITY_MS = 30 * 86_400_000
_APP = 0x54414B41
PAUSE_BYTES = 4 * 1024**3
WARN_BYTES = 5 * 1024**3


def arena_free_bytes(path):
    folder = Path(path).parent
    try:
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        return shutil.disk_usage(folder).free
    except OSError as exc:
        raise PublicQueryError("storage_error", "无法检查激奏历史磁盘空间。") from exc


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
    # Limit the time a foreground write holds the writer lock after downtime.
    due = db.execute("""SELECT board,first_pos,observed,CASE WHEN first_pos=-1 THEN players END
                        FROM observations WHERE players IS NOT NULL AND received<=?
                        ORDER BY received LIMIT 32""", (cutoff_ms,)).fetchall()
    for board, first, stamp, roster in due:
        if first == -1:
            arena_blocks.prune_roster(db, board, stamp, roster, cutoff_ms)
        else:
            db.execute("UPDATE observations SET players=NULL WHERE board=? AND first_pos=? AND observed=?",
                       (board, first, stamp))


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
            while db.execute("SELECT 1 FROM observations WHERE players IS NOT NULL AND received<=? LIMIT 1",
                             (cutoff,)).fetchone():
                db.execute("BEGIN IMMEDIATE")
                _prune(db, cutoff)
                db.commit()
    except (sqlite3.Error, OSError, ValueError, struct.error, zlib.error) as exc:
        logging.getLogger(__name__).warning("Arena player expiry failed type=%s", type(exc).__name__)


@contextmanager
def _transaction(path, now, *, readonly=False, timeout=0.15):
    try:
        if not readonly:
            path.parent.mkdir(parents=True, exist_ok=True)
        target = path.absolute().as_uri() + "?mode=ro" if readonly else path
        with closing(sqlite3.connect(target, uri=readonly, timeout=timeout)) as db, db:
            db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
            secret = _open(db)
            if not readonly:
                _prune(db, now - _IDENTITY_MS)
            yield db, secret
    except PublicQueryError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError, struct.error, zlib.error) as exc:
        if isinstance(exc, sqlite3.OperationalError) and str(exc) == "database is locked":
            raise PublicQueryError("storage_busy", "本地激奏历史正忙，请稍后重试。") from exc
        raise PublicQueryError("storage_error", "本地激奏历史暂不可用。") from exc


def _board(secret, scope, region, band, sid):
    key = hmac.digest(secret, _encode((*scope, region, band, sid)).encode(), "sha256")
    return hashlib.sha256(key).hexdigest(), key


def _samples(instance, app):
    # A different tuple length makes this disjoint from every conversation/permission scope.
    return "arena-samples-v1", instance, app


def _token(key, profile):
    return hmac.digest(key, profile.encode("ascii"), "sha256").hex()


def _text(value):
    return unenvelope(value).decode() if isinstance(value, bytes) else value


def _snapshot(page):
    # Keep a digest for v1 readers. On rollback they treat a repeated digest
    # at another observation time as a contradiction, even for unchanged AP.
    if page.snapshot_id:
        return hashlib.sha256(_encode((page.observed_ms, page.snapshot_id)).encode()).hexdigest()


def _fields(key, page, sampled=False):
    scores, players = [], []
    for slot in page.slots:
        row = slot.row
        scores.append((row.rank, row.ap, row.state))
        if page.first == 1:
            token = _token(key, slot.profile) if slot.profile else None
            players.append((token, row.name if not sampled and row.position <= 10 else None))
    return _snapshot(page), _encode(scores), _encode(players) if players else None


def _record(db, board, key, page, now, *, sampled=False):
    where = board, page.first, page.observed_ms
    row = db.execute("""SELECT scores,players,conflict FROM observations
                        WHERE board=? AND first_pos=? AND observed=?""", where).fetchone()
    if sampled and not row:
        tokens = [_token(key, s.profile) if s.profile else None for s in page.slots] if page.first == 1 else []
        return arena_blocks.record(db, board, page, now, _snapshot(page), tokens)

    # Both direct queries and an earlier sampler used individual v1 rows.
    snapshot, scores, players = _fields(key, page, sampled)
    if not row:
        db.execute("""INSERT INTO observations (board, first_pos, observed, received, snapshot, scores, players)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (*where, now, snapshot, scores, players))
        return "stored"
    if row[2]:
        return "conflict"
    if _text(row[0]) == scores:
        if row[1] is None or _text(row[1]) == players:
            return "duplicate"
        prior, current = json.loads(_text(row[1])), json.loads(players or "[]")
        if not arena_blocks.tokens_disagree((t for t, _ in prior), (t for t, _ in current)):
            filled = [b if b[0] and not a[0] else a for a, b in zip(prior, current, strict=True)]
            if filled != prior:
                db.execute("UPDATE observations SET players=? WHERE board=? AND first_pos=? AND observed=?",
                           (_encode(filled), *where))
            return "duplicate"
    db.execute("UPDATE observations SET conflict=1 WHERE board=? AND first_pos=? AND observed=?", where)
    return "conflict"


def _record_decks(db, board, page, now):
    if page.first != 1 or not any(slot.cards and slot.profile for slot in page.slots):
        return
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
        AND received>? AND received<=?
        ON CONFLICT(board,observed) DO UPDATE SET cards=NULL WHERE cards<>excluded.cards""",
               (decks, board, page.observed_ms, now - _IDENTITY_MS, now))


def record_arena_sample(path, instance, app, region, band, page, now):
    """Only the background task writes this namespace. Never persist public names or raw IDs."""
    # A background commit may wait for a foreground season read without delaying the user.
    if arena_free_bytes(path) < PAUSE_BYTES:
        raise PublicQueryError("low_disk", "激奏历史剩余空间不足 4 GiB，暂停采样。")
    with _transaction(path, now, timeout=2) as (db, secret):
        board, key = _board(secret, _samples(instance, app), region, band, page.season_id)
        return _record(db, board, key, page, now, sampled=True)


def _race_conflicts(rows, shared, aliases):
    # Detect disagreements before selecting a namespace or projecting the finishers.
    # A conflicted sample may no longer carry any usable player identity.
    conflicts = {row[0] for row in rows if row[4]}
    local = {row[0]: row for row in rows if row[5] != shared}
    finishers = set(aliases.values())
    for stamp, _, scores, players, _, board in rows:
        if board == shared and stamp in local:
            values = _text(scores)
            if isinstance(values, arena_blocks.Scores):
                values = _encode(list(values))
            direct = local[stamp]
            if values != _text(direct[2]):
                conflicts.add(stamp)
            elif aliases and players and direct[3]:
                # The end page is the only bridge between the two token namespaces.
                public = players if isinstance(players, list) else json.loads(_text(players))
                private = json.loads(_text(direct[3]))
                for (left, _), (right, _) in zip(public, private):
                    if left and right and (left in aliases or right in finishers) and aliases.get(left) != right:
                        conflicts.add(stamp)
                        break
    return conflicts


def _decode(sid, first, record, positions, race, aliases=None):
    observed, snapshot, values, identities, conflict = record
    scores = values if isinstance(values, arena_blocks.Scores) else json.loads(_text(values))
    players = identities if isinstance(identities, list) or identities is None else json.loads(_text(identities))
    if (not isinstance(scores, (list, arena_blocks.Scores)) or len(scores) > 100 or type(observed) is not int
            or players is not None and (not isinstance(players, list) or len(players) != len(scores))):
        raise ValueError("invalid stored Arena page")
    slots = []
    count = 100 if conflict else len(scores)
    for p in range(first, first + count) if race else positions:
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
        if aliases is not None and player is None and not conflict:
            continue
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
            rows.pop(matches.get(slot.profile), None)
            continue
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
    def __init__(self, path, *, scope, access, enabled=False, min_free_mb=PAUSE_BYTES // 1024**2, clock=time.time):
        if (not isinstance(scope, tuple) or len(scope) != 5
                or not all(isinstance(s, str) and s.strip() for s in scope)
                or access not in ("public", "authorized")):
            raise ValueError("trusted Arena history scope required")
        self.path = Path(path)
        self.enabled = enabled is True
        self._scope = (*scope, access)
        self._min_bytes = max(0, min_free_mb) * 1024 * 1024
        self._clock = clock

    def player_frames(self, region, band, season, players):
        """Resolve only requested public IDs against the scoped first-page tokens still in retention."""
        if not self.enabled or not players or not self.path.is_file() or self.path.is_symlink():
            return ()
        sid = season["seasonId"]
        now = int(self._clock() * 1000)
        with _transaction(self.path, now, readonly=True) as (db, secret):
            board, key = _board(secret, self._scope, region, band, sid)
            matches = {_token(key, p): p for p in players}
            decks = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='arena_decks'").fetchone()
            extra = "d.cards" if decks else "NULL"
            join = "LEFT JOIN arena_decks d USING (board,observed)" if decks else ""
            records = db.execute(f"""SELECT o.observed,o.snapshot,o.scores,o.players,o.conflict,{extra}
                FROM observations o {join} WHERE o.board=? AND o.first_pos=1 AND o.conflict=0
                AND o.observed BETWEEN ? AND ? AND o.players IS NOT NULL AND o.received>? AND o.received<=?
                ORDER BY o.observed""", (board, season["startAt"], season["endAt"], now - _IDENTITY_MS, now))
            return tuple(_player_frame(_decode(sid, 1, rec[:5], (), True), matches, rec[5]) for rec in records)

    def exchange(self, region, band, seasons, positions, pages, *, race, start_ms, end_ms):
        if not self.enabled:
            return pages
        if not pages and not self.path.exists():
            return ()
        now = int(self._clock() * 1000)
        batches, scopes = [], []
        windows = sorted({(p - 1) // 100 * 100 + 1 for p in positions})
        readonly = not pages or arena_free_bytes(self.path) < self._min_bytes
        if readonly and not self.path.is_file():
            return pages
        with _transaction(self.path, now, readonly=readonly) as (db, secret):
            for season in seasons:
                sid = season["seasonId"]
                board, key = _board(secret, self._scope, region, band, sid)
                shared, public_key = _board(secret, _samples(*self._scope[:2]), region, band, sid)
                aliases, live = {}, {}
                for page in pages:
                    if page.season_id == sid:
                        if readonly:
                            live[page.first] = (page.observed_ms, *_fields(key, page), False, board)
                        else:
                            _record(db, board, key, page, now)
                            _record_decks(db, board, page, now)
                        if race:
                            # Translate only identities actually present in this trusted end page.
                            aliases = {_token(public_key, s.profile): _token(key, s.profile)
                                       for s in page.slots if s.row.position <= 10 and s.profile}
                lower = start_ms if start_ms is not None else season["startAt"]
                upper = end_ms if end_ms is not None else season["endAt"]
                scopes.append((sid, board, shared, lower, upper, aliases, live))
            # Release the writer before fetching potentially several seasons. Each aligned
            # window has an independent source timestamp and needs only a short read lock.
            db.commit()
            for sid, board, shared, lower, upper, aliases, live in scopes:
                for first in windows:
                    db.execute("BEGIN")
                    # The first SELECT pins this window. A concurrent sampler can have
                    # committed since the request began, so check TTL at read time.
                    blocks = arena_blocks.fetch(db, shared, first, lower, upper, race)
                    read_at = int(self._clock() * 1000) if race else now
                    rows = db.execute("""SELECT observed,snapshot,scores,
                        CASE WHEN ? AND received>? AND received<=? THEN players END, conflict, board
                        FROM observations WHERE board IN (?,?) AND first_pos=? AND observed BETWEEN ? AND ?""",
                        (race, read_at - _IDENTITY_MS, read_at, board, shared, first, lower, upper)).fetchall()
                    db.commit()
                    if first in live and lower <= live[first][0] <= upper:
                        rows.append(live[first])
                    batches.append((sid, first, shared, rows, aliases, blocks, lower, upper, read_at))
        # Decode outside the write lock, particularly for full-season charts.
        result = []
        try:
            for sid, first, shared, rows, aliases, blocks, lower, upper, read_at in batches:
                rows.extend(arena_blocks.observations(blocks, shared, first, lower, upper, read_at, _IDENTITY_MS))
                if race:
                    conflicts = _race_conflicts(rows, shared, aliases)
                    if conflicts:
                        rows = [(*r[:4], True, r[5]) if r[0] in conflicts else r for r in rows]
                if race and not pages:
                    # A historical-only race has no live IDs to bridge the two HMAC namespaces.
                    # Keep one complete source, preferring the one covering both requested ends.
                    def coverage(public):
                        times = {r[0] for r in rows if (r[5] == shared) == public and not r[4] and r[3]}
                        present = any((r[5] == shared) == public for r in rows)
                        return (end_ms in times, len(times) > 1, start_ms in times, len(times),
                                max(times, default=0), present)
                    public = coverage(True) > coverage(False)
                    rows = [r for r in rows if (r[5] == shared) == public]
                local = {r[0]: r for r in rows if r[5] != shared}
                private_aliases = {player: player for player in aliases.values()}
                for row in rows:
                    sampled = row[5] == shared
                    other = local.get(row[0])
                    scores = _text(row[2])
                    if sampled and other and not row[4] and not other[4]:
                        comparable = _encode(list(scores)) if isinstance(scores, arena_blocks.Scores) else scores
                        if comparable == _text(other[2]):
                            # Before the finish both sources are matched to the same end
                            # players. Keep the public evidence if a direct ID is missing.
                            if not race or row[0] == end_ms or (other[3] and all(
                                    player for player, _ in json.loads(_text(other[3])))):
                                continue
                    record = (row[0], row[1], scores, row[3], row[4])
                    match = None
                    if race and pages and row[0] != end_ms:
                        match = aliases if sampled else private_aliases
                    result.append(_decode(sid, first, record, positions, race, match))
        except (ValueError, TypeError, RecursionError, struct.error, zlib.error) as exc:
            raise PublicQueryError("storage_error", "本地激奏历史暂不可用。") from exc
        return result
