# L3
# Input: a verified event identity and missing positions in a local total score history.
# Output: independent public observations for a query, never a sampler or a history writer.
# Pos: Sources / Haneoka Game Records; see ../L2-2.md and docs/EVENT_CUTOFFS.md.
# Effects: bounded anonymous HTTPS reads and a short in-memory response cache.
"""Read public ranking archives. Total-score timelines are indexed by response position."""
from __future__ import annotations

import asyncio
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import replace
import re
from threading import Condition
import time

from ...domain.query_cancellation import thread_cancel_event
from ...domain.total_rankings import TotalHistorySelection
from ..cutoff_history import HistoryPoint, HistoryView
from ..errors import ChartDataError
from ..json_validation import decode_json
from ..moenotes_events import SERVERS, SourceError
from ..total_rankings import MAX_SCORE, decode_haneoka_total, event_key, event_window
from .event_cutoffs import decode_event, identifier, timestamp
from .transport import ORIGIN, public_http_scope, public_response, response_failure


_MILESTONES = (*range(1, 11), *range(20, 101, 10))
_GAP_MS = 900_000
_MAX_PAGES = 12
# Player archives use smaller cursor pages than the sparse tier timeline.
# The query deadline and cancellation apply to every page and observation.
_MAX_PLAYER_PAGES = 256
_REQUEST_TIMEOUT = 4


def _check_time(deadline, monotonic):
    stop = thread_cancel_event.get()
    left = deadline - monotonic()
    if left <= 0 or stop is not None and stop.is_set():
        raise SourceError('total_history_interrupted')
    return left


def _score(raw):
    if raw is None:
        return None
    if not isinstance(raw, str) or not re.fullmatch(r'0|[1-9][0-9]{0,18}', raw) or int(raw) > MAX_SCORE:
        raise SourceError('invalid_total_score')
    # A Haneoka zero has no confirmed score meaning.
    return int(raw) or None


def _page(data, before, positions):
    rows = data.get('samples')
    if not isinstance(rows, list) or len(rows) > 256 or 'nextBefore' not in data:
        raise SourceError('invalid_total_history')
    previous = before
    result = []
    for row in rows:
        if not isinstance(row, dict) or not (stamp := timestamp(row.get('atMs'))):
            raise SourceError('invalid_total_time')
        if previous is not None and stamp >= previous:
            raise SourceError('invalid_total_order')
        previous = stamp
        if len(positions) == 1 and 'score' in row:
            scores = (_score(row['score']),)
        elif len(positions) > 1 and isinstance(row.get('scores'), list) and len(row['scores']) == len(_MILESTONES):
            scores = tuple(_score(row['scores'][_MILESTONES.index(r)]) for r in positions)
        else:
            raise SourceError('invalid_total_history')
        result.append((stamp, scores))
    cursor = timestamp(data['nextBefore'])
    if cursor is not None and (not result or cursor != previous):
        raise SourceError('invalid_total_cursor')
    return result, cursor


def missing_intervals(view, ranks, start, end):
    """Open intervals per position. Never replace a valid local observation."""
    missing = {}
    if not start or not end or end < start or view.total > 20_000:
        return missing
    for i, rank in enumerate(ranks):
        last = None
        broken = False
        intervals = []
        for point in view.points:
            if not start <= point.time_ms <= end:
                continue
            score = point.scores[i] if i < len(point.scores) else None
            if (point.quality != 'valid' or score is None or score == 0 and point.source == 'haneoka'):
                broken = True
                continue
            left = last if last is not None else start - 1
            if broken or point.break_before or point.time_ms - max(left, start) > _GAP_MS:
                intervals.append((left, point.time_ms))
            last, broken = point.time_ms, False
        if last is None or broken or end - last > _GAP_MS:
            intervals.append((start - 1 if last is None else last, end + 1))
        if intervals:
            missing[rank] = intervals
    return missing


class TotalArchive:
    """One instance per repository. Only query paths may ask for supplemental history."""

    # Share a connection from event lookup through the final page of this query.
    query_scope = staticmethod(public_http_scope)

    def __init__(self, *, clock=time.time, monotonic=time.monotonic, fetch=public_response):
        self.clock, self.monotonic, self.fetch = clock, monotonic, fetch
        self.cache = OrderedDict()
        self.ready = Condition()
        self.loading = set()
        self.retry_at = 0

    def _read(self, path, deadline):
        with self.ready:
            # Only callers waiting for the same resource need to wait on its I/O.
            while path in self.loading:
                self.ready.wait(min(_check_time(deadline, self.monotonic), 0.1))
            left = _check_time(deadline, self.monotonic)
            now = self.monotonic()
            saved = self.cache.get(path)
            if saved and now < saved[0]:
                self.cache.move_to_end(path)
                if isinstance(saved[1], SourceError):
                    raise SourceError(saved[1].code, saved[0] - now)
                return saved[1]
            if now < self.retry_at:
                raise SourceError('rate_limited', self.retry_at - now)
            self.loading.add(path)

        try:
            try:
                # Slow first headers must not spend half the budget on a second connection.
                limit = 8_388_608 if path.startswith('/api/v2/') and '/history?' in path else 524_288
                status, raw, headers = self.fetch(ORIGIN + path, limit, min(left, _REQUEST_TIMEOUT),
                                                  header_retry=False, error_body=True)
            except (OSError, ChartDataError) as exc:
                # A caller's short deadline is not evidence of an outage for the next user.
                _check_time(deadline, self.monotonic)
                if left < _REQUEST_TIMEOUT and isinstance(exc.__cause__ or exc, (TimeoutError, asyncio.TimeoutError)):
                    raise SourceError('total_history_interrupted') from exc
                with self.ready:
                    self._remember(path, 30, SourceError('total_archive_unavailable'))
                raise SourceError('total_archive_unavailable') from exc
            if status != 200:
                code, retry = response_failure(status, raw, headers)
                with self.ready:
                    if code == 'rate_limited':
                        self.retry_at = max(self.retry_at, self.monotonic() + (retry or 30))
                    self._remember(path, retry or 30, SourceError(code))
                raise SourceError(code, retry or 30)
            _check_time(deadline, self.monotonic)
            # Cache bounded bytes, not a tree of player details or connection headers.
            result = raw, {'date': headers.get('date', '')}, int(self.clock() * 1000)
            with self.ready:
                self._remember(path, 30, result)
            return result
        finally:
            with self.ready:
                self.loading.remove(path)
                self.ready.notify_all()

    def _get(self, path, deadline):
        raw, headers, received = self._read(path, deadline)
        try:
            data = decode_json(raw)
        except (ValueError, RecursionError) as exc:
            raise SourceError('invalid_total_history') from exc
        if not isinstance(data, dict) or 'error' in data:
            raise SourceError('invalid_total_history')
        return data, headers, received

    def _remember(self, path, seconds, result):
        self.cache[path] = self.monotonic() + seconds, result
        self.cache.move_to_end(path)
        # History pages can include many decks. Retain the previous 16 MiB total cache bound.
        while len(self.cache) > 32 or sum(len(v[1][0]) for v in self.cache.values()
                                         if not isinstance(v[1], SourceError)) > 16_777_216:
            self.cache.popitem(last=False)

    def event(self, server, event_id, deadline):
        if server not in SERVERS:
            raise SourceError('invalid_server')
        identifier(event_id)
        data, _, _ = self._get(f'/api/v1/game/records/{server}/events/archive', deadline)
        rows = data.get('events')
        if data.get('region') != server or not isinstance(rows, list):
            raise SourceError('invalid_total_identity')
        matched = [r for r in rows if isinstance(r, dict) and r.get('id') == event_id]
        if not matched:
            raise SourceError('not_found')
        if len(matched) != 1:
            raise SourceError('invalid_total_identity')
        event = decode_event(matched[0], server)
        event_key(event)
        return event

    def player_events(self, server, deadline):
        """Event identities from the public, region-bound archive, without reading players."""
        if server not in SERVERS:
            raise SourceError('invalid_server')
        data, _, _ = self._get(f'/api/v1/game/records/{server}/events/archive', deadline)
        rows = data.get('events')
        if data.get('region') != server or not isinstance(rows, list):
            raise SourceError('invalid_total_identity')
        result = {}
        for row in rows:
            try:
                event = decode_event(row, server, provider_name='official')
                event_key(event)
            except SourceError:
                continue
            if event.event_id in result:
                raise SourceError('invalid_total_identity')
            result[event.event_id] = event
        return tuple(result.values())

    def player_snapshots(self, event, song, *, deadline, latest):
        """Yield verified raw official payloads. Never accept the bridge as official history."""
        key = event_key(event)
        server, eid = event.server, identifier(event.event_id)
        archived = self.event(server, eid, deadline)
        if key != event_key(archived):
            raise SourceError('invalid_total_identity')
        cid = identifier(song.challenge_id) if song else ''
        archived_song = next((s for s in archived.songs
                              if song and s.challenge_id == cid and s.music_id == song.music_id), None)
        if song and archived_song is None:
            raise SourceError('invalid_identity')
        if not song and archived.total_ranking_enabled is False:
            return
        section = f'challenges/{cid}' if cid else 'total'
        path = f'game/records/{server}/events/{eid}/{section}'
        if latest:
            endpoint = 'ranking' if cid else 'latest'
            data, headers, received = self._get(f'/api/v2/{path}/{endpoint}', deadline)
            # Old Haneoka challenge archives have a real ranking page, but no
            # provider or snapshot identifier. Never feed them into official history.
            legacy_challenge = (archived_song is not None and archived_song.enabled
                                and archived_song.collect_status == 'archived'
                                and archived.status in {'result', 'end'}
                                and data.get('provider') is None and data.get('snapshotId') is None)
            if data.get('provider') == 'official' or legacy_challenge:
                yield data, headers, received
            return
        cursor = 0
        for _ in range(_MAX_PLAYER_PAGES):
            _check_time(deadline, self.monotonic)
            data, headers, received = self._get(f'/api/v2/{path}/history?after={cursor}', deadline)
            rows = data.get('observations')
            if (data.get('provider') != 'official' or data.get('region') != server
                    or data.get('eventId') != eid or data.get('challengeId') != cid
                    or data.get('kind') != ('challenge' if cid else 'total')
                    or not isinstance(rows, list) or len(rows) > 100
                    or type(data.get('nextCursor')) is not int):
                raise SourceError('invalid_total_history')
            if not rows:
                return
            for row in rows:
                _check_time(deadline, self.monotonic)
                if (not isinstance(row, dict) or type(row.get('cursor')) is not int
                        or not cursor < row['cursor'] <= data['nextCursor'] < 2**53):
                    raise SourceError('invalid_total_history')
                cursor = row['cursor']
                item = row.get('ranking')
                if (isinstance(item, dict) and item.get('provider') == 'official'
                        and isinstance(row.get('snapshotId'), str) and row['snapshotId']
                        and row['snapshotId'] == item.get('snapshotId')
                        and row.get('observedAtMs') == item.get('observedAtMs')):
                    yield item, headers, received
            if data['nextCursor'] != cursor:
                raise SourceError('invalid_total_history')
        raise SourceError('player_history_incomplete')

    def latest(self, event, deadline):
        data, headers, received = self._get(
            f'/api/v1/game/records/{event.server}/events/{event.event_id}/total/latest', deadline)
        board = decode_haneoka_total(event, data, headers, received)
        if board.fetched_ms < event.start_ms or not any(v is not None for v in board.scores):
            raise SourceError('invalid_total_snapshot')
        status = 'Haneoka 活动结束后观测' if board.fetched_ms > event.end_ms else 'Haneoka 历史观测'
        return replace(board, status=status, source='haneoka_archive')

    def fill(self, event, ranks, board, view, *, historical, deadline, overview=False):
        """Only add missing history. A missing current board keeps its scores empty."""
        start, end = event_window(event)
        if not start or not end:
            raise SourceError('invalid_total_identity')
        through = min(end, int(self.clock() * 1000))
        # A local board anchors both the overview and its 24-hour delta. A sparse
        # archive without a board may still need the full event for its overview.
        if overview and board is not None and board.fetched_ms and board.fetched_ms >= start:
            # A result board may be observed after the event has already closed.
            start = max(start, min(board.fetched_ms, through) - 86_400_000)
        missing = missing_intervals(view, ranks, start, through) if ranks else {}
        if not missing and (not historical or board is not None):
            return board, view
        deadline = min(deadline, self.monotonic() + 5)
        with public_http_scope():
            saved = self.event(event.server, event.event_id, deadline)
            if event_key(saved) != event_key(event):
                raise SourceError('invalid_total_identity')
            if saved.total_ranking_enabled is not True:
                raise SourceError('total_disabled' if saved.total_ranking_enabled is False else 'not_found')
            if missing:
                view = self.supplement(saved, ranks, view, missing, deadline)
            if board is None:
                last = next((p for p in reversed(view.points) if p.source == 'haneoka_archive'), None)
                if last and historical:
                    # Don't assemble a table from different timestamps or attach players to sparse scores.
                    scores = [None] * max(ranks)
                    for rank, value in zip(ranks, last.scores):
                        scores[rank - 1] = value
                    board = TotalHistorySelection(tuple(scores), last.time_ms, 'Haneoka 期内历史观测')
                elif historical:
                    board = self.latest(saved, deadline)
                elif last:
                    board = TotalHistorySelection((), None, '当前综合榜不可用，仅展示历史走势')
            return board, view

    def supplement(self, event, ranks, view, missing, deadline):
        """Read milestones together, and only the requested non-milestone positions."""
        groups = [tuple(r for r in missing if r in _MILESTONES)]
        groups.extend((r,) for r in missing if r not in _MILESTONES)
        slots = {rank: i for i, rank in enumerate(ranks)}
        extra = {}
        pages = 0
        partial = ''
        try:
            for positions in filter(None, groups):
                earliest = min(missing[r][0][0] for r in positions)
                query = 'milestones=1' if len(positions) > 1 else f'rank={positions[0]}'
                path = f'/api/v2/game/records/{event.server}/events/{event.event_id}/total/timeline?{query}'
                before = None
                while True:
                    if pages >= _MAX_PAGES:
                        raise SourceError('total_history_interrupted')
                    pages += 1
                    data, _, _ = self._get(path + (f'&before={before}' if before else ''), deadline)
                    if (data.get('region', event.server) != event.server
                            or data.get('eventId', event.event_id) != event.event_id or 'challengeId' in data):
                        raise SourceError('invalid_total_identity')
                    rows, before = _page(data, before, positions)
                    for stamp, scores in rows:
                        for rank, score in zip(positions, scores):
                            intervals = missing[rank]
                            index = bisect_right(intervals, (stamp,)) - 1
                            if score is not None and index >= 0 and stamp < intervals[index][1]:
                                extra.setdefault(stamp, [None] * len(ranks))[slots[rank]] = score
                    if not before or before <= earliest:
                        break
            _check_time(deadline, self.monotonic)
        except SourceError as exc:
            stop = thread_cancel_event.get()
            if (not extra or stop is not None and stop.is_set()
                    or exc.code not in {'total_history_interrupted', 'total_archive_unavailable',
                                        'rate_limited', 'pending', 'data_unavailable'}):
                raise
            partial = 'Haneoka 限流，仅展示已取回的部分历史。' if exc.code == 'rate_limited' else '只取回了部分历史。'
        if not extra:
            return view
        if view.total + len(extra) > 20_000:
            raise SourceError('total_history_interrupted')
        points = list(view.points)
        points.extend(HistoryPoint(stamp, tuple(scores), 0, break_before=True, source='haneoka_archive',
                                   time_kind='total_ranking_observed') for stamp, scores in extra.items())
        points.sort(key=lambda p: p.time_ms)
        note = '综合榜缺口由 Haneoka 按观测时间补充，补录点不连线。'
        return HistoryView(tuple(points), ' '.join(filter(None, (view.warning, note, partial))), view.total + len(extra))
