# L3
# Input: Validated public Arena windows, with ranks and AP bounded by the source contract.
# Output: Hourly score and expiring identity blocks inside the v1 history store.
# Pos: Sources / public sampling only. Caller owns the SQLite transaction.
from dataclasses import dataclass
from struct import Struct

from .history_compression import envelope, unenvelope


HOUR = 3_600_000
_LIMIT = 12
_HEADER = Struct(">QQBB")  # observation, receipt, count, flags (snapshot, conflict)
_SLOT = Struct(">HBQ")  # position - rank + 1 (0 if unknown), state, AP
_STATES = ("missing", "null", "source_zero", "value")
_ROSTER = Struct(">QQB")


@dataclass
class Scores:
    first: int
    raw: bytes

    def __len__(self):
        return len(self.raw) // _SLOT.size

    def __getitem__(self, index):
        if not 0 <= index < len(self):
            raise IndexError(index)
        delta, state, ap = _SLOT.unpack_from(self.raw, index * _SLOT.size)
        position = self.first + index
        if delta > position or state >= len(_STATES) or (state == 3) != bool(ap):
            raise ValueError("invalid sampled Arena row")
        return position + 1 - delta if delta else None, ap if state >= 2 else None, _STATES[state]


def _scores(page):
    raw = bytearray()
    for slot in page.slots:
        row = slot.row
        delta = row.position - row.rank + 1 if row.rank is not None else 0
        raw.extend(_SLOT.pack(delta, _STATES.index(row.state), row.ap or 0))
    return Scores(page.first, bytes(raw))


def _frames(body, first, hour):
    raw = unenvelope(body)
    pos = 0
    frames = {}
    while pos < len(raw):
        stamp, received, count, flags = _HEADER.unpack_from(raw, pos)
        pos += _HEADER.size
        if (not hour <= stamp < hour + HOUR or stamp in frames or count > 100
                or len(frames) >= _LIMIT or flags > 3):
            raise ValueError("invalid Arena frame")
        snapshot = None
        if flags & 1:
            snapshot = raw[pos:pos+32].hex()
            pos += 32
        end = pos + count * _SLOT.size
        if end > len(raw):
            raise ValueError("truncated Arena frame")
        unpacked = bytearray(end-pos)
        for offset in range(_SLOT.size):
            start = pos + offset * count
            unpacked[offset::_SLOT.size] = raw[start:start+count]
        frames[stamp] = (received, snapshot, Scores(first, bytes(unpacked)), bool(flags & 2))
        pos = end
    return frames


def _encode_frames(frames):
    raw = bytearray()
    for stamp, (received, snapshot, scores, conflict) in frames.items():
        flags = int(bool(snapshot)) | (int(conflict) << 1)
        raw.extend(_HEADER.pack(stamp, received, len(scores), flags))
        if snapshot:
            raw.extend(bytes.fromhex(snapshot))
        # Adjacent ranks and AP share high bytes. Group bytes by significance
        # so zlib can compress repeated runs across the whole page.
        for offset in range(_SLOT.size):
            raw.extend(scores.raw[offset::_SLOT.size])
    return envelope(bytes(raw))


def _rosters(body):
    raw = unenvelope(body) if body is not None else b""
    pos = 0
    players = {}
    while pos < len(raw):
        stamp, received, count = _ROSTER.unpack_from(raw, pos)
        pos += _ROSTER.size
        if count > 100 or stamp in players or len(players) >= _LIMIT:
            raise ValueError("invalid Arena roster")
        tokens = []
        for _ in range(count):
            if pos >= len(raw) or raw[pos] > 1:
                raise ValueError("invalid Arena token")
            present = raw[pos]
            pos += 1
            tokens.append(raw[pos:pos+32].hex() if present else None)
            pos += 32 * present
        if pos > len(raw):
            raise ValueError("truncated Arena token")
        players[stamp] = received, tokens
    return players


def _encode_rosters(players):
    raw = bytearray()
    for stamp, (received, tokens) in players.items():
        raw.extend(_ROSTER.pack(stamp, received, len(tokens)))
        for token in tokens:
            raw.extend(b"\1" + bytes.fromhex(token) if token else b"\0")
    return envelope(bytes(raw))


def prune(db, cutoff):
    # Negative windows are invisible to v1 queries. The oldest receipt in the row
    # lets even the v1 maintenance loop discard identities on rollback.
    while True:
        due = db.execute("""SELECT board, observed, players FROM observations
                            WHERE first_pos=-1 AND players IS NOT NULL AND received<=? LIMIT 64""",
                         (cutoff,)).fetchall()
        if not due:
            return
        for board, anchor, body in due:
            keep = {t: item for t, item in _rosters(body).items() if item[0] > cutoff}
            if keep:
                db.execute("""UPDATE observations SET players=?, received=?
                              WHERE board=? AND first_pos=-1 AND observed=?""",
                           (_encode_rosters(keep), min(r for r, _ in keep.values()), board, anchor))
            else:
                db.execute("DELETE FROM observations WHERE board=? AND first_pos=-1 AND observed=?",
                           (board, anchor))


def _provenance(db, board, first, stamp, snapshot):
    # Keep score blocks in a rowid table. The v1 WITHOUT ROWID table sends
    # most compressed 100-position blocks to separate overflow pages.
    db.execute("""CREATE TABLE IF NOT EXISTS arena_windows (
        board BLOB, first_pos INTEGER, observed INTEGER, scores BLOB NOT NULL,
        PRIMARY KEY(board,first_pos,observed))""")
    # One digest per source snapshot. -1 marks a conflict across arbitrary query windows.
    db.execute("""CREATE TABLE IF NOT EXISTS arena_origins (
        board BLOB, first_pos INTEGER, digest BLOB, stamp INTEGER NOT NULL,
        PRIMARY KEY(board,first_pos,digest)) WITHOUT ROWID""")
    db.execute("""CREATE INDEX IF NOT EXISTS arena_conflicts ON arena_origins(board,first_pos)
                  WHERE stamp=-1""")
    if not snapshot:
        return False
    old = db.execute("""UPDATE observations SET conflict=1
                        WHERE board=? AND first_pos=? AND snapshot=? AND observed<>?""",
                     (board, first, snapshot, stamp)).rowcount
    key = bytes.fromhex(board), first, bytes.fromhex(snapshot)
    db.execute("""INSERT INTO arena_origins (board,first_pos,digest,stamp) VALUES(?,?,?,?)
                  ON CONFLICT(board,first_pos,digest) DO UPDATE SET stamp=-1
                  WHERE stamp<>excluded.stamp""", (*key, -1 if old else stamp))
    return db.execute("SELECT stamp FROM arena_origins WHERE board=? AND first_pos=? AND digest=?",
                      key).fetchone()[0] == -1


def _windows(db, board, first, lower, upper, race):
    return db.execute("""SELECT w.observed,w.scores,p.players FROM arena_windows w
                         LEFT JOIN observations p ON ? AND p.board=? AND p.first_pos=-1 AND p.observed=w.observed
                         WHERE w.board=? AND w.first_pos=? AND w.observed BETWEEN ? AND ?""",
                      (race and first == 1, board, bytes.fromhex(board), first, lower, upper)).fetchall()


def record(db, board, page, now, snapshot, tokens):
    first, stamp = page.first, page.observed_ms
    hour = stamp // HOUR * HOUR
    conflict = _provenance(db, board, first, stamp, snapshot)
    scores = _scores(page)
    anchor, frames, players = stamp, {}, {}
    for start, body, roster in _windows(db, board, first, hour, hour + HOUR - 1, True):
        chunk = _frames(body, first, hour)
        if start not in chunk:
            raise ValueError("missing Arena block anchor")
        if stamp in chunk:
            received, previous, saved, bad = chunk[stamp]
            known = _rosters(roster).get(stamp)
            if saved != scores or (known and known[1] != tokens) or previous != snapshot:
                chunk[stamp] = received, previous, saved, True
                db.execute("UPDATE arena_windows SET scores=? WHERE board=? AND first_pos=? AND observed=?",
                           (_encode_frames(chunk), bytes.fromhex(board), first, start))
                return "conflict"
            return "conflict" if conflict or bad else "duplicate"
        if len(chunk) < _LIMIT:
            anchor, frames, players = start, chunk, _rosters(roster)
    frames[stamp] = now, snapshot, scores, conflict
    db.execute("""INSERT INTO arena_windows (board,first_pos,observed,scores) VALUES(?,?,?,?)
                  ON CONFLICT(board,first_pos,observed) DO UPDATE SET scores=excluded.scores""",
               (bytes.fromhex(board), first, anchor, _encode_frames(frames)))
    if tokens:
        players[stamp] = now, tokens
        db.execute("""INSERT INTO observations (board,first_pos,observed,received,scores,players)
                      VALUES(?,-1,?,?,'[]',?) ON CONFLICT(board,first_pos,observed) DO UPDATE SET
                      received=excluded.received,players=excluded.players""",
                   (board, anchor, min(r for r, _ in players.values()), _encode_rosters(players)))
    return "conflict" if conflict else "stored"


def fetch(db, board, first, lower, upper, race):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='arena_windows'").fetchone():
        return (), set()
    blocks = _windows(db, board, first, lower // HOUR * HOUR, upper // HOUR * HOUR + HOUR - 1, race)
    conflicts = set()
    if blocks:
        conflicts = {r[0].hex() for r in db.execute(
            "SELECT digest FROM arena_origins INDEXED BY arena_conflicts WHERE board=? AND first_pos=? AND stamp=-1",
            (bytes.fromhex(board), first))}
    return blocks, conflicts


def observations(batch, board, first, lower, upper, now, ttl):
    blocks, conflicts = batch
    for anchor, body, roster in blocks:
        players = _rosters(roster)
        frames = _frames(body, first, anchor // HOUR * HOUR)
        if anchor not in frames or not players.keys() <= frames.keys():
            raise ValueError("inconsistent Arena block")
        for stamp, (received, snapshot, scores, conflict) in frames.items():
            if lower <= stamp <= upper:
                identities = None
                if stamp in players and now - ttl < received <= now:
                    if players[stamp][0] != received:
                        raise ValueError("inconsistent Arena receipt")
                    identities = [(token, None) for token in players[stamp][1]]
                yield stamp, snapshot, scores, identities, conflict or snapshot in conflicts, board
