# L3
# Input: Explicit normalized total-ranking snapshots from a verified adapter; full event identity.
# Output: Independent captured totals, persistent current cache and sampled history with gaps.
# Pos: Sources / Total event rankings; see L2-2.md and docs/EVENT_CUTOFFS.md.
# Effects: Lazy SQLite; offline build and sampling maintain an optional score projection.
"""Independent total-ranking transport and history."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zlib
from contextlib import closing, nullcontext
from dataclasses import asdict, replace
from email.utils import parsedate_to_datetime
from pathlib import Path
from weakref import WeakValueDictionary

from ..domain.total_rankings import TotalRankingSnapshot
from .cutoff_history import HistoryPoint, HistoryView
from .moenotes_events import (API, EventSnapshot, EventSong, SERVERS, SourceError,
                              source_timestamp, ranking_player_detail, valid_ranking_detail, player_identity)
from .json_validation import decode_json
from .haneoka.arena_profiles import ranking_profile_pages, with_ranking_profiles
from .haneoka.event_cutoffs import player_detail as haneoka_player_detail

CONTRACT = 'taki:total-ranking/1'
_MAX_SAFE_SCORE = 2**53 - 1
MAX_SCORE = 2**63 - 1  # Exact signed 64-bit decimal scores from Haneoka.
_HISTORY_LIMIT = 20000
_HISTORY_BATCH = 16
_CLOCK_PREFIX = 4096
_WIDE_CLOCK_PREFIX = 32768
_CLOCK_FIELDS = frozenset(('fetched_ms', 'server_ms', 'received_ms', 'http_date_ms'))
_PROJECTION_APP_ID = 1414485075
_PROJECTION_VERSION = 1
_LOGGER = logging.getLogger(__name__)


def event_window(event):
    if event.api_start_ms is not None or event.api_end_ms is not None:
        return event.api_start_ms, event.api_end_ms
    return event.start_ms, event.end_ms


def event_key(event):
    start, end = event_window(event)
    if (event.server not in SERVERS or not isinstance(event.event_id, str) or not event.event_id.isdecimal()
            or any(type(t) is not int or not 0 < t < 253402300799000 for t in (start, end))
            or start >= end or len(event.songs) > 16
            or any(not isinstance(value,str) or not value.isdecimal() for s in event.songs for value in (s.challenge_id,s.music_id))
            or len({s.challenge_id for s in event.songs}) != len(event.songs)):
        raise SourceError('invalid_total_identity')
    identity = [event.server, event.event_id, start, end,
                sorted((s.challenge_id, s.music_id) for s in event.songs)]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def validate(event, snapshot, source):
    limit = MAX_SCORE if source == "haneoka" else _MAX_SAFE_SCORE
    if (not isinstance(snapshot, TotalRankingSnapshot) or snapshot.event_key != event_key(event)
            or snapshot.source != source or event.source != source or snapshot.contract != CONTRACT
            or type(snapshot.stale) is not bool or not isinstance(snapshot.scores,tuple) or len(snapshot.scores) > 100
            or not isinstance(snapshot.player_ids,tuple) or not isinstance(snapshot.player_names,tuple)
            or not isinstance(snapshot.display_ranks, tuple)
            or any(r is not None and (type(r) is not int or not 1 <= r <= i)
                   for i, r in enumerate(snapshot.display_ranks, 1))
            or not isinstance(snapshot.player_details,tuple)
            or any(detail is not None and not valid_ranking_detail(detail, event.server) for detail in snapshot.player_details)
            or snapshot.http_date_ms is not None and source_timestamp(snapshot.http_date_ms) != snapshot.http_date_ms
            or snapshot.snapshot_id is not None and (not isinstance(snapshot.snapshot_id, str)
                or not 0 < len(snapshot.snapshot_id) <= 1024)
            or snapshot.source_read_ms is not None and source_timestamp(snapshot.source_read_ms) != snapshot.source_read_ms
            or type(snapshot.received_ms) is not int or not 0 <= snapshot.received_ms < 253402300799000
            or not isinstance(snapshot.quality,str) or snapshot.quality not in {'valid','conflict','stale','clock_unknown','outside_period'}
            or not isinstance(snapshot.status,str) or len(snapshot.status)>300
            or not isinstance(snapshot.notes,tuple) or any(not isinstance(n,str) or len(n)>300 for n in snapshot.notes)
            or any(s is not None and (type(s) is not int or not 0 <= s <= limit) for s in snapshot.scores)
            or any(type(t) is not int or not 0 < t < 253402300799000 for t in (snapshot.fetched_ms, snapshot.server_ms))
            or any(values and len(values) != len(snapshot.scores) for values in (snapshot.player_ids, snapshot.player_names, snapshot.player_details, snapshot.display_ranks))):
        raise SourceError('invalid_total_snapshot')
    for i, score in enumerate(snapshot.scores):
        ident = snapshot.player_ids[i] if snapshot.player_ids else None
        name = snapshot.player_names[i] if snapshot.player_names else None
        detail = snapshot.player_details[i] if snapshot.player_details else None
        if player_identity(ident, name) != (ident, name) or score is None and (ident is not None or name is not None or detail is not None):
            raise SourceError('invalid_total_players')
    return snapshot


def observation_time(snapshot):
    """Keep upstream timestamps unchanged; derive graph time only from a fresh HTTP Date."""
    return _observation_time(snapshot.fetched_ms, snapshot.server_ms, snapshot.received_ms, snapshot.http_date_ms)


def _observation_time(fetched, server, received, http_date):
    if abs(server - received) <= 60000:
        return fetched
    if http_date is None or abs(http_date - received) > 5000 or fetched > server + 1000:
        return None
    return fetched + http_date - server


def quality(event, snapshot, now_ms):
    if snapshot.quality == 'conflict':
        return 'conflict'
    observed = observation_time(snapshot)
    if (observed is None or snapshot.fetched_ms > snapshot.server_ms+1000 or now_ms < snapshot.received_ms):
        return 'clock_unknown'
    start, end = event_window(event)
    if observed < start or (observed > end and event.status not in {'aggregation', 'result', 'end'}):
        return 'outside_period'
    if snapshot.stale or snapshot.server_ms-snapshot.fetched_ms+now_ms-snapshot.received_ms > 600000:
        return 'stale'
    return 'valid'


def _snapshot_text(payload):
    if isinstance(payload, bytes):
        try:
            unpacker = zlib.decompressobj()
            raw = unpacker.decompress(payload, 262145)
            if len(raw) > 262144 or not unpacker.eof or unpacker.unused_data:
                raise ValueError('invalid compressed total snapshot')
            return raw.decode('utf-8')
        except (zlib.error, UnicodeError) as exc:
            raise ValueError('invalid compressed total snapshot') from exc
    if not isinstance(payload, str) or len(payload.encode('utf-8')) > 262144:
        raise ValueError('total snapshot size limit')
    return payload


def decode(payload):
    row = decode_json(_snapshot_text(payload))
    for key in ('scores', 'player_ids', 'player_names', 'notes'):
        row[key] = tuple(row[key])
    if 'player_details' in row:
        row['player_details'] = tuple(row['player_details'])
    if row.get('observed_scores') is not None:
        row['observed_scores'] = tuple(row['observed_scores'])
    return TotalRankingSnapshot(**row)


def _clock_header(prefix, *, inflate_limit=32768):
    # The writer serializes dataclass fields in order, with player_details last.
    # Limit the inflate even if the whole compressed value fits in the prefix.
    if isinstance(prefix, bytes):
        prefix = zlib.decompressobj().decompress(prefix, inflate_limit)
        header, marker, _ = prefix.partition(b', "player_details": ')
        row = decode_json((header + b'}').decode('utf-8')) if marker else None
    elif isinstance(prefix, str):
        header, marker, _ = prefix.partition(', "player_details": ')
        row = decode_json(header + '}') if marker else None
    else:
        raise ValueError('invalid total snapshot payload')
    return row if row is not None and _CLOCK_FIELDS <= row.keys() else None


def _sample_count(db, key, limit):
    return db.execute('SELECT COUNT(*) FROM (SELECT 1 FROM samples WHERE key=? LIMIT ?)',
                      (key, limit)).fetchone()[0]


class _HistoryChanged(Exception):
    pass


class _HistoryInterrupted(Exception):
    pass


def _check_history_stop(should_stop):
    if should_stop is not None and should_stop():
        raise _HistoryInterrupted


def _data_version(db):
    return db.execute('PRAGMA data_version').fetchone()[0]


def _check_data_version(db, version):
    if _data_version(db) != version:
        raise _HistoryChanged


def _sample_pages(db, key, version, should_stop, *, clocks=False):
    query = """SELECT stamp,digest,
                 CASE WHEN ? THEN substr(payload,1,?) ELSE payload END,quality
               FROM samples WHERE key=? AND (NOT ? OR quality='valid')"""
    params = (clocks, _CLOCK_PREFIX, key, clocks)
    after = ()
    while True:
        _check_history_stop(should_stop)
        suffix = ' AND (stamp,digest)>(?,?)' if after else ''
        with closing(db.execute(query + suffix + ' ORDER BY stamp,digest LIMIT ?',
                                (*params, *after, _HISTORY_BATCH))) as rows:
            page = rows.fetchall()
        _check_data_version(db, version)
        if not page:
            return
        yield page
        if len(page) < _HISTORY_BATCH:
            return
        after = page[-1][:2]
        if type(after[0]) is not int or not isinstance(after[1], str):
            raise ValueError('invalid total sample key')
        del page


def _sample_payload(db, key, sample_key, prefix_size=None):
    if prefix_size is None:
        sql = 'SELECT payload FROM samples WHERE key=? AND stamp=? AND digest=?'
        params = (key, *sample_key)
    else:
        sql = 'SELECT substr(payload,1,?) FROM samples WHERE key=? AND stamp=? AND digest=?'
        params = (prefix_size, key, *sample_key)
    with closing(db.execute(sql, params)) as rows:
        row = rows.fetchone()
    if row is None:
        raise _HistoryChanged
    return row[0]


def _sample_clock(db, key, sample_key, prefix):
    row = _clock_header(prefix)
    if row is None:
        wide = _sample_payload(db, key, sample_key, _WIDE_CLOCK_PREFIX)
        row = _clock_header(wide, inflate_limit=131072)
    if row is None:
        text = _snapshot_text(_sample_payload(db, key, sample_key))
        # Wide canonical records may need more inflate, but their details are
        # still excluded from JSON parsing. Older layouts can take the full path.
        row = _clock_header(text)
        if row is None:
            row = decode_json(text)
    return row


def _open_projection(path, *, write=False):
    mode = 'rw' if write else 'ro'
    db = sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True, timeout=0.1)
    try:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        app = db.execute('PRAGMA application_id').fetchone()[0]
        if (app, version) != (_PROJECTION_APP_ID, _PROJECTION_VERSION):
            raise ValueError('foreign total-ranking projection')
        return db
    except (sqlite3.Error, ValueError):
        db.close()
        raise


def _point_fingerprint(key, source, payload, point):
    raw = payload if isinstance(payload, bytes) else payload.encode('utf-8')
    fingerprint = hashlib.sha256(f'{source}:{key}'.encode('ascii'))
    fingerprint.update(len(raw).to_bytes(8, 'big'))
    fingerprint.update(raw)
    fingerprint.update(point.encode('utf-8'))
    return fingerprint.digest()


def _store_projection(db, key, stamp, digest, payload, board):
    point = json.dumps((board.fetched_ms, board.received_ms, observation_time(board), board.scores),
                       separators=(',', ':'))
    db.execute('INSERT OR REPLACE INTO score_points VALUES (?,?,?,?,?)',
               (key, stamp, digest, point, _point_fingerprint(key, board.source, payload, point)))


def _projected_point(db, key, source, stamp, digest, payload):
    with closing(db.execute(
        'SELECT point,fingerprint FROM score_points WHERE key=? AND stamp=? AND digest=?',
        (key, stamp, digest),
    )) as rows:
        row = rows.fetchone()
    if row is not None:
        point, fingerprint = row
        if (isinstance(payload, (str, bytes)) and isinstance(point, str)
                and fingerprint == _point_fingerprint(key, source, payload, point)):
            fields = decode_json(point)
            if isinstance(fields, list) and len(fields) == 4:
                fetched, received, observed, scores = fields
                if (type(fetched) is int and 0 < fetched < 253402300799000
                        and type(received) is int and 0 <= received < 253402300799000
                        and (observed is None or type(observed) is int)
                        and isinstance(scores, list) and len(scores) <= 100
                        and all(score is None or type(score) is int and 0 <= score <= MAX_SCORE for score in scores)):
                    return fetched, received, observed, scores
    return None


def fetch_moenotes_total(source, event, deadline):
    """Read one Moenotes public snapshot, preserving its position and source time."""
    if event.source != 'tracker' or event.server not in SERVERS:
        raise SourceError('invalid_total_identity')
    event_key(event)
    data, headers = source._json(
        f"{API}/{event.server}/events/{event.event_id}/challenge-total-ranking", deadline)
    if headers.get('x-position-source') != 'responseOrder':
        raise SourceError('unknown_position')
    if headers.get('x-collect-status') not in {'collecting', 'finalizing', 'archived'}:
        raise SourceError('pending')
    fetched, server = source_timestamp(headers.get('x-fetched-at')), source_timestamp(headers.get('x-server-time'))
    if not fetched or not server:
        raise SourceError('invalid_total_time')
    players = data.get('players')
    if not isinstance(players, list) or len(players) > 100:
        raise SourceError('invalid_total_snapshot')
    scores, ids, names, details = [], [], [], []
    for row in players:
        item = row if isinstance(row, dict) else {}
        score = item.get('score')
        score = score if type(score) is int and 0 <= score <= _MAX_SAFE_SCORE else None
        player = item.get('playerData') if isinstance(item.get('playerData'), dict) else {}
        ident, name = player_identity(player.get('id'), player.get('name')) if score is not None else (None, None)
        scores.append(score)
        ids.append(ident)
        names.append(name)
        details.append(ranking_player_detail(item, event.server) if score is not None else None)
    return TotalRankingSnapshot(
        event_key(event), 'tracker', tuple(scores), fetched, server,
        received_ms=int(source.clock()*1000), player_ids=tuple(ids), player_names=tuple(names),
        stale=headers.get('x-stale', '').lower() in {'true', '1'},
        http_date_ms=_http_date(headers), player_details=tuple(details))


def _http_date(headers):
    try:
        parsed = parsedate_to_datetime(headers.get('date', ''))
        if parsed.tzinfo is not None:
            return source_timestamp(int(parsed.timestamp() * 1000))
    except (ValueError, TypeError, OverflowError):
        return None
    return None


def fetch_haneoka_total(source, event, deadline):
    """Adapt the official public total board without mixing point or song boards."""
    if event.source != 'haneoka':
        raise SourceError('invalid_total_identity')
    event_key(event)
    data, headers = source._json(
        f'https://haneoka.org/api/v1/game/records/{event.server}/events/{event.event_id}/total/latest', deadline)
    return decode_haneoka_total(event, data, headers, int(source.clock()*1000))


def decode_haneoka_total(event, data, headers, received_ms, *, include_details=True):
    key = event_key(event)
    if (data.get('region') != event.server or data.get('eventId') != event.event_id
            or data.get('provider') != 'official' or 'challengeId' in data
            or type(data.get('stale')) is not bool):
        raise SourceError('invalid_total_identity')
    observed = source_timestamp(data.get('observedAtMs'))
    fetched = source_timestamp(data.get('fetchedAtMs'))
    server = source_timestamp(data.get('serverTimeMs'))
    if not observed or not fetched or not server or observed > fetched + 1000 or fetched > server + 1000:
        raise SourceError('invalid_total_time')
    snapshot_id = data.get('snapshotId')
    if snapshot_id is not None and (not isinstance(snapshot_id, str) or not 0 < len(snapshot_id) <= 1024):
        raise SourceError('invalid_total_identity')
    rows = data.get('rows')
    if not isinstance(rows, list) or not 0 < len(rows) <= 100:
        raise SourceError('invalid_total_snapshot')

    scores, ids, names, details = [], [], [], []
    previous = 0
    ranks = []
    invalid_scores = False
    for position, row in enumerate(rows, 1):
        if row is not None and not isinstance(row, dict):
            raise SourceError('invalid_total_snapshot')
        item = row or {}
        rank = item.get('rank')
        if rank is not None:
            if type(rank) is not int or not max(1, previous) <= rank <= position:
                raise SourceError('unknown_position')
            previous = rank
        ranks.append(rank)
        raw = item.get('scoreExact', item.get('score'))
        if 'scoreExact' in item:
            score = int(raw) if isinstance(raw, str) and re.fullmatch(r'[0-9]{1,19}', raw) else None
            score = score if score is not None and score <= MAX_SCORE else None
        else:
            score = raw if type(raw) is int and 0 <= raw <= _MAX_SAFE_SCORE else None
        invalid_scores |= score is None and raw is not None
        ident, name = player_identity(item.get('profileId'), item.get('name')) if score is not None else (None, None)
        ids.append(ident)
        names.append(name)
        scores.append(score)
        details.append(haneoka_player_detail(item) if score is not None and include_details else None)

    notes = ('提供者：官方快照 · 名次按响应位置。',)
    if invalid_scores:
        notes += ('部分分数无法精确核对，保留原位空槽。',)
    return TotalRankingSnapshot(key, 'haneoka', tuple(scores), observed, server,
        received_ms=received_ms, player_ids=tuple(ids), player_names=tuple(names),
        stale=data['stale'], notes=notes, http_date_ms=_http_date(headers), snapshot_id=snapshot_id,
        source_read_ms=fetched, player_details=tuple(details), display_ranks=tuple(ranks),
        ranking_profiles=ranking_profile_pages(event.server, rows) if include_details else ())


class TotalRankingHistory:
    """Separate source/schema file: rollback never needs to read the v2 database."""
    def __init__(self, path, source, *, enabled=True, min_free_mb=512, clock=time.time,
                 disk_usage=shutil.disk_usage, compressed=False):
        if source not in {'tracker', 'open', 'haneoka'}:
            raise ValueError('invalid total-ranking source')
        self.path, self.source = Path(path).resolve(), source
        self.projection_path = self.path.with_suffix('.scores.sqlite3')
        self.enabled, self.min_free_bytes = enabled, max(0, min_free_mb)*1024*1024
        self.clock, self.disk_usage, self.lock = clock, disk_usage, threading.RLock()
        self.version = 2 if compressed else 1
        self.compressed = compressed
        self.last_error = ''

    def writable(self):
        if not self.enabled:
            return False
        parent = self.path.parent
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        try:
            if self.disk_usage(parent).free < self.min_free_bytes:
                self.last_error = 'low_disk'
                return False
        except OSError:
            self.last_error = 'disk_unavailable'
            return False
        return True

    def _connect(self, write=False, *, timeout=1):
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path if write else self.path.as_uri()+'?mode=ro', uri=not write, timeout=timeout)
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            app = db.execute('PRAGMA application_id').fetchone()[0]
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if (version != self.version or app != 1414485068) and (not write or version != 0 or tables or app):
                raise ValueError('foreign total-ranking database')
            if write and version == 0:
                db.executescript('''
                    CREATE TABLE total_identity (source TEXT NOT NULL, contract TEXT NOT NULL);
                    CREATE TABLE events (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
                    CREATE TABLE current_totals (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
                    CREATE TABLE samples (key TEXT, stamp INTEGER, digest TEXT, payload TEXT, quality TEXT,
                        PRIMARY KEY(key,stamp,digest));
                    CREATE TABLE gaps (key TEXT, stamp INTEGER, code TEXT);
                    CREATE INDEX gap_times ON gaps(key,stamp);
                    PRAGMA application_id=1414485068;
                ''')
                db.execute(f'PRAGMA user_version={self.version}')
                db.execute('INSERT INTO total_identity VALUES (?,?)',(self.source,CONTRACT))
            identity=db.execute('SELECT source,contract FROM total_identity').fetchmany(2)
            if identity != [(self.source,CONTRACT)]:
                raise ValueError('foreign total-ranking source')
            return db
        except BaseException:
            db.close()
            raise

    def save_current(self, event, snapshot):
        return self._write(event, snapshot, current=True)

    def record(self, event, snapshot):
        return self._write(event, snapshot, current=False)

    def _write(self, event, snapshot, *, current):
        raw = replace(snapshot, scores=snapshot.observed_scores if snapshot.observed_scores is not None else snapshot.scores,
                      observed_scores=None)
        validate(event, raw, self.source)
        if type(raw.received_ms) is not int or not 0 < raw.received_ms < 253402300799000:
            raise SourceError('invalid_total_time')
        if not self.writable():
            return self.last_error or 'disabled'
        fields = asdict(raw)
        # Existing v2 readers pass stored keys straight to the pre-display_ranks constructor.
        del fields['display_ranks'], fields['ranking_profiles']
        if self.source != 'haneoka':
            # Legacy tracker/open readers pass their stored fields directly to the old constructor.
            del fields['snapshot_id'], fields['source_read_ms']
        payload = json.dumps(fields, ensure_ascii=False, allow_nan=False)
        encoded = payload.encode('utf-8')
        if len(encoded) > 262144:
            raise SourceError('invalid_total_snapshot')
        if self.compressed:
            payload = zlib.compress(encoded)
        key = event_key(event)
        try:
            with self.lock, closing(self._connect(True)) as db, db:
                db.execute('INSERT OR REPLACE INTO events VALUES (?,?)', (key,json.dumps(asdict(event),ensure_ascii=False)))
                if current:
                    db.execute('INSERT OR REPLACE INTO current_totals VALUES (?,?)', (key,payload))
                    return 'cached'
                digest = hashlib.sha256(json.dumps((raw.scores, raw.player_ids, raw.player_names, raw.player_details)).encode()).hexdigest()
                conflict = db.execute('SELECT 1 FROM samples WHERE key=? AND stamp=? AND digest<>?',
                                      (key,raw.fetched_ms,digest)).fetchone()
                state = 'conflict' if conflict else quality(event,raw,raw.received_ms)
                added = db.execute('INSERT OR IGNORE INTO samples VALUES (?,?,?,?,?)',
                                   (key,raw.fetched_ms,digest,payload,state)).rowcount
                if state == 'valid' and raw.display_ranks:
                    # Keep the v2 JSON readable by previous releases. Conflicting display ranks
                    # are unknown and must not replace the placement from a different sample.
                    db.execute('CREATE TABLE IF NOT EXISTS sample_display_ranks (key TEXT, stamp INTEGER, '
                               'digest TEXT, ranks TEXT, PRIMARY KEY(key, stamp, digest))')
                    db.execute('INSERT INTO sample_display_ranks VALUES (?,?,?,?) '
                               'ON CONFLICT(key,stamp,digest) DO UPDATE SET ranks=NULL WHERE ranks<>excluded.ranks',
                               (key, raw.fetched_ms, digest, json.dumps(raw.display_ranks)))
                if state == 'conflict':
                    db.execute("UPDATE samples SET quality='conflict' WHERE key=? AND stamp=?",(key,raw.fetched_ms))
                if state != 'valid':
                    db.execute('INSERT INTO gaps VALUES (?,?,?)',(key,raw.received_ms,state))
            if added:
                self._update_projection(key, raw.fetched_ms, digest, payload, raw)
            return state if added or conflict else 'duplicate'
        except (sqlite3.Error, OSError, ValueError):
            self.last_error = 'storage_error'
            return self.last_error

    def _update_projection(self, key, stamp, digest, payload, board):
        try:
            if self.projection_path.is_file():
                with closing(_open_projection(self.projection_path, write=True)) as db, db:
                    _store_projection(db, key, stamp, digest, payload, board)
        except (sqlite3.Error, OSError, ValueError):
            _LOGGER.warning('综合榜分数投影更新失败，已保留原始样本。')

    def build_projection(self):
        """Build an optional score cache beside an isolated, consistent raw database."""
        if self.projection_path.exists():
            with closing(_open_projection(self.projection_path)):
                pass
        fd, name = tempfile.mkstemp(prefix=f'.{self.projection_path.name}.', dir=self.path.parent)
        os.close(fd)
        try:
            with closing(self._connect()) as source, closing(sqlite3.connect(name)) as cache:
                cache.executescript(f'''
                    CREATE TABLE score_points (
                        key TEXT, stamp INTEGER, digest TEXT, point TEXT, fingerprint BLOB,
                        PRIMARY KEY(key,stamp,digest)
                    );
                    PRAGMA application_id={_PROJECTION_APP_ID};
                    PRAGMA user_version={_PROJECTION_VERSION};
                ''')
                version = _data_version(source)
                expected = source.execute('SELECT COUNT(*) FROM samples').fetchone()[0]
                count = 0
                with cache:
                    for server in SERVERS:
                        for event in self.events(server):
                            key = event_key(event)
                            for page in _sample_pages(source, key, version, None):
                                for stamp, digest, payload, _ in page:
                                    board = validate(event, decode(payload), self.source)
                                    _store_projection(cache, key, stamp, digest, payload, board)
                                    count += 1
                                    del board
                                del page, payload
                    _check_data_version(source, version)
                    if count != expected:
                        raise ValueError('total-ranking projection input has samples without a valid event')
            os.replace(name, self.projection_path)
            return count
        except _HistoryChanged as exc:
            raise ValueError('total-ranking source changed during projection build') from exc
        finally:
            Path(name).unlink(missing_ok=True)

    def failure(self, event, code):
        if not self.writable():
            return
        try:
            with self.lock, closing(self._connect(True)) as db, db:
                db.execute('INSERT INTO gaps VALUES (?,?,?)',(event_key(event),int(self.clock()*1000),code))
        except (sqlite3.Error, OSError, ValueError):
            self.last_error = 'storage_error'

    def failure_for_server(self, server, code):
        """A sampler can mark a known active board when discovery is unavailable."""
        try:
            now=int(self.clock()*1000)
            for event in self.events(server):
                start, end = event_window(event)
                if start <= now <= end:
                    self.failure(event,code)
        except SourceError:
            self.last_error='storage_error'

    def cached(self, event):
        if not self.path.exists():
            return None
        try:
            with self.lock, closing(self._connect()) as db:
                row = db.execute('SELECT payload FROM current_totals WHERE key=?',(event_key(event),)).fetchone()
                return validate(event,decode(row[0]),self.source) if row else None
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, SourceError):
            self.last_error = 'storage_error'
            return None

    def events(self, server):
        if not self.enabled or not self.path.exists():
            return ()
        try:
            with self.lock, closing(self._connect()) as db:
                result=[]
                for key,payload in db.execute('SELECT key,payload FROM events WHERE key IN (SELECT key FROM samples)'):
                    row=json.loads(payload)
                    if row['server'] != server:
                        continue
                    row['songs']=tuple(EventSong(**{**s,'names':tuple(s['names'])}) for s in row['songs'])
                    event=EventSnapshot(**row)
                    if event_key(event) != key:
                        raise ValueError('foreign total event')
                    result.append(event)
                return tuple(result)
        except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,SourceError) as exc:
            raise SourceError('total_history_unavailable') from exc

    def player_frames(self, event, *, players, details, latest, stop):
        """Use the v2 payload and optional same-digest display ranks, never a sorted reconstruction."""
        from ..domain.player_watch import project

        if not self.enabled or not self.path.exists() or stop():
            return ()
        result = []
        try:
            with closing(self._connect(timeout=0.15)) as db:
                for stamp, payload, stored in self._player_rows(db, event_key(event), latest, stop):
                    if stop():
                        break
                    try:
                        board = decode(payload)
                        if stored is not None:
                            board = replace(board, display_ranks=tuple(decode_json(stored)))
                        validate(event, board, self.source)
                        at = observation_time(board)
                        if at is None or stamp != board.fetched_ms or not board.player_ids:
                            continue
                    except (ValueError, KeyError, TypeError, SourceError):
                        self.last_error = 'invalid_player_history'
                        continue
                    frame = project(at, board, players=players, details=details)
                    if latest:
                        return (frame,)
                    result.append(((at, board.received_ms), frame))
            result.sort(key=lambda item: item[0])
            return tuple(frame for _, frame in result)
        except _HistoryInterrupted:
            return ()
        except (sqlite3.Error, OSError, ValueError, _HistoryChanged) as exc:
            self.last_error = 'storage_error'
            raise SourceError('total_history_unavailable') from exc

    def _player_rows(self, db, key, latest, stop):
        ranks = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sample_display_ranks'").fetchone()
        extra = 'r.ranks' if ranks else 'NULL'
        join = 'LEFT JOIN sample_display_ranks r USING (key, stamp, digest)' if ranks else ''
        query = f"SELECT s.stamp, s.payload, {extra} FROM samples s {join} WHERE s.key=? AND s.quality='valid'"
        if not latest:
            yield from db.execute(query + ' ORDER BY s.stamp DESC LIMIT ?', (key, _HISTORY_LIMIT))
            return

        # HTTP Date can reverse raw stamp order. Read clocks first, then fetch full
        # rows in corrected order until we find one with valid player data.
        version = _data_version(db)
        if _sample_count(db, key, _HISTORY_LIMIT + 1) > _HISTORY_LIMIT:
            raise ValueError('total history budget')
        candidates = []
        for page in _sample_pages(db, key, version, stop, clocks=True):
            for stamp, digest, prefix, _ in page:
                _check_history_stop(stop)
                try:
                    row = _sample_clock(db, key, (stamp, digest), prefix)
                    if not isinstance(row, dict):
                        raise ValueError('invalid total snapshot')
                    received = row.get('received_ms', 0)
                    at = _observation_time(row['fetched_ms'], row['server_ms'], received, row.get('http_date_ms'))
                    if at is not None and row.get('player_ids') and stamp == row['fetched_ms']:
                        candidates.append(((at, received), stamp, digest))
                except (ValueError, KeyError, TypeError, zlib.error):
                    self.last_error = 'invalid_player_history'
        candidates.sort(key=lambda item: item[0], reverse=True)
        for _, stamp, digest in candidates:
            _check_history_stop(stop)
            row = db.execute(query + ' AND s.stamp=? AND s.digest=?', (key, stamp, digest)).fetchone()
            _check_data_version(db, version)
            if row is not None:
                yield row

    def _read_consistent(self, event, should_stop, read, *args):
        _check_history_stop(should_stop)
        key = event_key(event)
        # Read-only statements finish before decoding. A concurrent commit
        # invalidates the whole attempt, including its gap and budget checks.
        with closing(self._connect(timeout=0.1 if should_stop is not None else 1)) as db:
            for attempt in range(2):
                _check_history_stop(should_stop)
                version = _data_version(db)
                try:
                    result = read(db, event, key, version, should_stop, *args)
                    consistent = _data_version(db) == version
                    _check_history_stop(should_stop)
                    if consistent:
                        return result
                    del result
                    raise _HistoryChanged
                except _HistoryChanged:
                    if attempt:
                        raise

    def latest(self, event, *, should_stop=None):
        try:
            if not self.enabled or not self.path.exists():
                return None
            return self._read_consistent(event, should_stop, self._latest)
        except _HistoryInterrupted as exc:
            raise SourceError('total_history_interrupted') from exc
        except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,SourceError,zlib.error,_HistoryChanged) as exc:
            raise SourceError('total_history_unavailable') from exc

    def _latest(self, db, event, key, version, should_stop):
        if _sample_count(db, key, _HISTORY_LIMIT + 1) > _HISTORY_LIMIT:
            raise ValueError('total history budget')
        best = None
        # HTTP Date correction can reverse the ordering of raw source stamps.
        for page in _sample_pages(db, key, version, should_stop, clocks=True):
            for stamp, digest, prefix, _ in page:
                _check_history_stop(should_stop)
                row = _sample_clock(db, key, (stamp, digest), prefix)
                if (row['event_key'] != key or row['source'] != self.source or event.source != self.source
                        or row.get('contract', CONTRACT) != CONTRACT):
                    raise ValueError('invalid total snapshot identity')
                received = row.get('received_ms', 0)
                observed = _observation_time(row['fetched_ms'], row['server_ms'], received, row.get('http_date_ms'))
                if observed is not None and (best is None or (observed, received) > best):
                    best = (observed, received)
                    best_key = (stamp, digest)
                del row
            del page
        if best is None:
            return None
        _check_history_stop(should_stop)
        board = validate(event, decode(_sample_payload(db, key, best_key)), self.source)
        if (observation_time(board), board.received_ms) != best:
            _check_data_version(db, version)
            raise ValueError('invalid total observation time')
        return replace(board, status='综合榜最后有效观测，非确认终榜')

    def read(self, event, ranks, *, max_points=_HISTORY_LIMIT, should_stop=None):
        try:
            if not self.enabled or not self.path.exists():
                return HistoryView()
            _check_history_stop(should_stop)
            projection = None
            try:
                if self.projection_path.is_file():
                    projection = _open_projection(self.projection_path)
            except (sqlite3.Error, OSError, ValueError):
                _LOGGER.warning('综合榜分数投影不可用，改读原始样本。')
            with closing(projection) if projection is not None else nullcontext():
                return self._read_consistent(event, should_stop, self._read, ranks, max_points, projection)
        except _HistoryInterrupted:
            return HistoryView(warning='综合榜历史查询达到时间预算或已取消；原始记录保留。')
        except _HistoryChanged:
            return HistoryView(warning='综合榜历史正在更新，请稍后重试。')
        except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,SourceError):
            return HistoryView(warning='综合榜历史暂不可用，未改查单曲历史。')

    def _read(self, db, event, key, version, should_stop, ranks, max_points, projection):
        total = _sample_count(db, key, max_points + 1)
        if total > max_points:
            return HistoryView(warning='综合榜历史超出绘图预算；原始记录保留。', total=total)
        if total and event.source != self.source:
            raise ValueError('invalid total snapshot identity')

        timeline = []
        calibrated = False
        for page in _sample_pages(db, key, version, should_stop):
            for raw_stamp, digest, payload, state in page:
                _check_history_stop(should_stop)
                cached = None
                if projection is not None:
                    try:
                        cached = _projected_point(projection, key, self.source, raw_stamp, digest, payload)
                    except (sqlite3.Error, ValueError):
                        _LOGGER.warning('综合榜分数投影不可用，改读原始样本。')
                        projection = None
                if cached is None:
                    board = validate(event, decode(payload), self.source)
                    fetched, received, observed, scores = (board.fetched_ms, board.received_ms,
                                                           observation_time(board), board.scores)
                    del board
                else:
                    fetched, received, observed, scores = cached
                stamp = observed if state == 'valid' else None
                if stamp is not None:
                    calibrated |= stamp != fetched
                    point = HistoryPoint(stamp, tuple(scores[r - 1] if 1 <= r <= len(scores) else None for r in ranks),
                                         received,
                                         source=self.source, time_kind='total_ranking_observed')
                    timeline.append((stamp, point))
                else:
                    timeline.append((received, None))
            del page, payload
        _check_data_version(db, version)
        if len(timeline) != total:
            raise ValueError('invalid total sample order')

        # Stable sorting keeps source-stamp order for equal corrected times.
        timeline.sort(key=lambda item: item[0])
        points = []
        broken = False
        previous = None
        for stamp, point in timeline:
            _check_history_stop(should_stop)
            if point is None:
                broken = True
                continue
            if not broken and previous is not None:
                with closing(db.execute(
                    'SELECT 1 FROM gaps WHERE key=? AND stamp>? AND stamp<=? LIMIT 1',
                    (key, previous, stamp),
                )) as rows:
                    broken = rows.fetchone() is not None
            points.append(replace(point, break_before=True) if broken else point)
            previous = stamp
            broken = False
        warnings = ['综合榜异常时间或冲突观测已排除，缺口断线。'] if len(points) != total else []
        if calibrated:
            warnings.append('部分历史时间按 HTTP Date 与来源相对年龄校准，含秒精度及网络误差。')
        return HistoryView(tuple(points), '；'.join(warnings), total)


class TotalRankingRepository:
    """fetch(event, deadline) must return the internal normalized contract above.

    Queries update only current cache;
    sample() is the sole history writer, called at the existing sampler cadence.
    """
    def __init__(self, history, *, fetch=None, clock=time.time, archive=None):
        if fetch is not None and not callable(fetch):
            raise ValueError('total-ranking adapter must be callable')
        self.history,self.fetch,self.clock=history,fetch,clock
        self.archive = archive
        self._locks_guard = threading.Lock()
        self._locks = WeakValueDictionary()
        self.current = {}
        self.retry = {}
        self.last_errors = {}
        self._rejected = {}

    @property
    def connected(self):
        return self.fetch is not None

    def unavailable_status(self, event):
        try:
            code = self.last_errors.get(event_key(event))
        except SourceError:
            return '综合榜活动身份或时间不可核验。'
        reason = {'upstream': '上游错误', 'pending': '来源仍在采集', 'not_found': '来源暂无快照',
                  'rate_limited': '来源限流', 'network': '来源网络暂不可用',
                  'unknown_position': '来源排名顺序不可核验', 'invalid_total_time': '来源时间不可核验',
                  'total_time_regression': '来源时间倒退', 'total_conflict': '来源快照冲突',
                  'clock_unknown': '来源时间不可核验', 'outside_period': '快照不在有效活动期内'}.get(code, '来源暂不可用')
        return f'综合榜{reason}，暂无可信快照；未改查单曲榜。'

    def _event_lock(self, key):
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            return lock

    def capture(self, event, deadline):
        if not self.connected:
            return None
        board, _, _ = self._capture(event, deadline)
        return with_ranking_profiles(board, board.ranking_profiles) if board is not None else None

    def _capture(self, event, deadline):
        key = event_key(event)
        with self._event_lock(key):
            cached = self.current.get(key) or self.history.cached(event)
            now = int(self.clock() * 1000)
            if cached and quality(event, cached, now) in {'clock_unknown', 'outside_period'}:
                cached = None
            raw = cached
            if self.retry.get(key, 0) <= now and not (cached and 0 <= now-cached.received_ms < 60000):
                self._rejected.pop(key, None)
                try:
                    incoming = validate(event, self.fetch(event, deadline), self.history.source)
                    now = int(self.clock() * 1000)
                    incoming = replace(incoming, received_ms=now, observed_scores=None, quality='valid')
                    state = quality(event, incoming, now)
                    if state in {'clock_unknown', 'outside_period'}:
                        self._rejected[key] = replace(incoming, quality=state)
                        raise SourceError(state)
                    if cached and incoming.fetched_ms < cached.fetched_ms:
                        raise SourceError('total_time_regression')
                    if cached and incoming.fetched_ms == cached.fetched_ms and (
                        (incoming.scores, incoming.player_ids, incoming.player_names, incoming.player_details)
                        != (cached.scores, cached.player_ids, cached.player_names, cached.player_details)
                        or cached.quality == 'conflict'
                    ):
                        # Both versions at this timestamp are untrustworthy.
                        raw = replace(incoming, quality='conflict')
                        self.history.save_current(event, raw)
                        self.current[key] = raw
                        raise SourceError('total_conflict')
                    saved = self.history.save_current(event, incoming)
                    raw = incoming
                    if saved not in {'cached', 'disabled'}:
                        raw = replace(raw, notes=(*raw.notes, '综合榜当前缓存保存失败；本次结果仍可查看。'))
                    self.current[key] = raw
                    self.retry.pop(key, None)
                    self.last_errors.pop(key, None)
                except SourceError as exc:
                    now = int(self.clock() * 1000)
                    self.retry[key] = now + max(60000, exc.retry_after * 1000)
                    self.last_errors[key] = exc.code
            failure = self.last_errors.get(key)
            rejected = self._rejected.get(key)
            if raw is None:
                return None, rejected, failure
            state = quality(event, raw, now)
            old_official = self.history.source == 'haneoka' and state == 'stale'
            usable = state == 'valid' or old_official
            fallback = failure is not None and state != 'conflict'
            if usable:
                status = ('综合榜刷新失败，显示最后可用观测' if fallback else
                          '综合榜旧快照，显示最后可用观测' if old_official else '综合榜当前观测')
            else:
                status = '综合榜快照时间异常或过期，暂无可信当前值'
            board = replace(raw, scores=raw.scores if usable else (), observed_scores=raw.scores,
                            quality=state, status=status,
                            notes=raw.notes+(('综合榜来源暂不可用，暂用同源缓存。',) if fallback else ()))
            return board, rejected, failure

    def archived(self, event, deadline):
        """Read an explicitly known ended official board without publishing a partial event identity."""
        if not self.connected or self.history.source != 'haneoka' or event.status != 'end':
            return None
        board = validate(event, self.fetch(event, deadline), self.history.source)
        observed = observation_time(board)
        if observed is None or observed < event.start_ms or board.fetched_ms > board.server_ms + 1000:
            raise SourceError('invalid_total_time')
        return with_ranking_profiles(board, board.ranking_profiles)

    def sample(self, event, deadline):
        if not self.connected:
            return 'not_connected'
        board, rejected, failure = self._capture(event, deadline)
        if rejected is not None and (board is None or rejected.fetched_ms != board.fetched_ms):
            return self.history.record(event, rejected)
        if board is None:
            code = failure or 'unavailable'
            self.history.failure(event, 'total_' + code)
            return code
        if failure and board.quality != 'conflict':
            self.history.failure(event, 'total_source_fallback')
            return 'source_fallback'
        stored = self.history.record(event, board)
        return board.quality if board.quality != 'valid' and stored in {'duplicate', 'valid'} else stored
