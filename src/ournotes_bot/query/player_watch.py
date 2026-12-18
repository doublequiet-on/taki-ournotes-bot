# L3
# Input: Validated personal ranking request and the configured ranking repositories.
# Output: Board-independent player reports, records or dated histories for a single region.
# Pos: Query / 查榜线 查岗 and 查激奏榜线 查岗.
# Effects: Foreground ranking reads and the existing opt-in Arena history capture.
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime
import json
import time

from ..domain.public_queries import PublicQueryError
from ..domain.query_cancellation import thread_cancel_event
from ..domain.regions import REGIONS
from ..domain.watch_records import Board, Period, PlayerHistory, WatchAnswer, placement, summarize
from .entity_lexicon import BANDS
from .event_cutoff_query import SourceError, event_ranking_format
from .public_queries import _arena_season
from .ranking_periods import enrich_event, period_matches
from .watch_arena import arena_frames, arena_latest, arena_pages
from .watch_request import parse_watch


def _period(data, arena):
    if arena:
        return Period(data['seasonId'], '激奏舞台', data['startAt'], data['endAt'])
    return Period(int(data.event_id), data.title, data.start_ms, data.end_ms, data.banner,
                  data.server, data.source, data.metadata_version, data.asset_version)


def _boards(data, request):
    if request.arena:
        return [(Board(BANDS[l['bandId']], band=l['bandId']), l['bandId'])
                for l in data['leagues'] if l['bandId'] in BANDS and request.band in (None, l['bandId'])]
    result = []
    if request.scope != 'song' and event_ranking_format(data).total_enabled is not False:
        if data.songs or data.total_ranking_enabled:
            result.append((Board('总榜'), None))
    if request.scope != 'total':
        for song in data.songs:
            if not song.enabled:
                continue
            result.append((Board(song.title, song.music_id, song.jacket), song))
    return result


def _identity(frame, request):
    if request.profile:
        return request.profile
    if frame is not None:
        return next((k for k, v in frame.rows.items() if v.position == request.position), None)
    return None


def _matches(period, ranges, dates, region):
    if not period_matches(ranges, period.identity):
        return False
    if not dates:
        return True
    return bool(period.start and dates.contains(datetime.fromtimestamp(period.start / 1000, REGIONS[region].tz).date()))


class _Reader:
    def __init__(self, repository, request):
        self.repository, self.request = repository, request
        self.source = getattr(repository, 'event_cutoffs', None) if request.arena else repository.event_cutoffs
        self.observations = getattr(self.source, 'player_observations', None)
        self.deadline = time.monotonic() + 12 if request.arena else self.source.deadline()
        self.catalog = None
        self.archive = None
        self.cache = {}
        self.preloaded = (None, {})
        self.current = None

    def active(self):
        stop = thread_cancel_event.get()
        clock = time.monotonic if self.request.arena else self.source.monotonic
        return clock() < self.deadline and (stop is None or not stop.is_set())

    def available(self):
        r = self.request
        if self.archive is None:
            if r.arena:
                self.archive = tuple(self.catalog['entries'].values())
            else:
                self.archive = self.observations.events(r.region, self.deadline)
        return self.archive

    def anchor(self):
        r = self.request
        if r.anchor is not None or r.anchor_dates:
            ids = ((r.anchor, r.anchor),) if r.anchor else ()
            matches = [d for d in self.available() if _matches(_period(d, r.arena), ids, r.anchor_dates, r.region)]
            if len(matches) > 1:
                choices = '、'.join(f'id{_period(d, r.arena).identity}' for d in matches[:12])
                raise PublicQueryError('ambiguous', f'找到多期，请指定其中一期。{choices}')
            return next(iter(matches), None)
        if r.arena:
            return _arena_season(self.catalog, None, self.repository.public_queries.clock() * 1000)
        self.current = self.source.event(r.region, self.deadline)
        return self.current

    def decorated(self, data):
        if self.request.arena:
            return data
        if data.server != self.request.region:
            raise PublicQueryError('invalid_source', '榜单区服不一致。')
        return enrich_event(self.repository, data, self.deadline)

    def preload(self, data, boards, *, anchor=False):
        r = self.request
        if r.arena and self.active():
            sid = data['seasonId']
            position = r.position if anchor else None
            bands = tuple(target for _, target in boards)
            self.preloaded = (sid, arena_pages(self.repository, r.region, data, bands, position, self.deadline))

    def latest(self, data, target, *, anchor=False, profile=None):
        r = self.request
        period = _period(data, r.arena)
        position = r.position if anchor else None
        board_key = (period.identity, period.start, period.end,
                     target if r.arena else (target.challenge_id, target.music_id) if target else None)
        key = (*board_key, profile if r.arena else None, position if r.arena else None)
        if key not in self.cache:
            if not self.active():
                return None
            if r.arena:
                sid, pages = self.preloaded
                frame = arena_latest(self.repository, r.region, data, target, position=position, profile=profile,
                                     pages=pages if sid == period.identity else None, deadline=self.deadline)
                if r.mode == 'history' and profile:
                    old = arena_frames(self.repository, r.region, data, target, {profile})
                    saved = next((f for f in reversed(old) if profile in f.rows or f.complete), None)
                    if saved and (frame is None or saved.stamp > frame.stamp):
                        frame = saved
                if anchor and r.mode == 'history' and (owner := _identity(frame, r)):
                    # Keep the selected position on this season and league, even beyond page one.
                    self.cache[(*board_key, owner, None)] = frame
            else:
                frame = self.observations.latest(data, target, deadline=self.deadline)
                if anchor and self.current is not None and (frame is None or data.source != 'haneoka'):
                    song = next((s for s in self.current.songs if s.challenge_id == target.challenge_id), None) if target else None
                    fresh = self.observations.current(self.current, song, deadline=self.deadline)
                    if fresh and (not frame or fresh.stamp >= frame.stamp):
                        frame = fresh
            self.cache[key] = frame
        return self.cache[key]

    def series(self, data, target, profile, latest):
        if latest and latest.legacy_archive:
            return (latest,)  # An old observation is not part of the official change series.
        r = self.request
        players = {profile} if profile else None
        if r.arena:
            frames = arena_frames(self.repository, r.region, data, target, players)
        elif self.active() and (profile or not latest):
            frames = self.observations.read(data, target, players=players, deadline=self.deadline, details=True)
        else:
            frames = ()
        if latest is None:
            return frames
        if any(f.stamp == latest.stamp and f.truncated for f in frames):
            latest = replace(latest, truncated=True)
        # A position locks the foreground observation. A profile lookup can lag local history.
        newer = tuple(f for f in frames if f.stamp > latest.stamp) if r.arena and r.profile else ()
        return tuple(f for f in frames if f.stamp < latest.stamp) + (latest,) + newer

    def history(self, answer, subjects, origins=None):
        r = self.request
        periods = []
        for data in self.available():
            period = _period(data, r.arena)
            if _matches(period, r.ranges, r.dates, r.region) and _boards(data, r):
                periods.append((period, data))
        if not periods:
            raise PublicQueryError('not_found', '筛选范围内没有可查的榜单。')
        periods.sort(key=lambda p: (p[0].start or 0, p[0].identity), reverse=True)
        rows = {key: [] for key in subjects}
        profiles = dict(subjects)
        legacy = False
        for period, data in periods:
            data = self.decorated(data)
            period = _period(data, r.arena)
            boards = _boards(data, r)
            self.preload(data, boards)
            for key in subjects:
                current = []
                for board, target in boards:
                    frame = self.latest(data, target, profile=key)
                    legacy |= bool(frame and frame.legacy_archive)
                    row = placement(board, frame, key)
                    current.append(row)
                    if row.entry and profiles[key] is None:
                        profiles[key] = row.entry
                if current:
                    rows[key].append((period, tuple(current)))
        histories = tuple(PlayerHistory(key, profiles[key], tuple(rows[key]),
                                        tuple((origins or {}).get(key, ()))) for key in subjects)
        if not any(row.observed for player in histories for _, items in player.periods for row in items):
            raise PublicQueryError('data_unavailable', '暂无可核对的历届战绩。')
        if legacy:
            answer = replace(answer, filter_label=(answer.filter_label + '  含旧档观测（非终榜）').strip())
        return replace(answer, histories=histories)

    def execute(self):
        r = self.request
        dates = r.dates if r.mode == 'history' else r.anchor_dates
        answer = WatchAnswer(r.region, r.arena, r.mode, filter_label=dates.label if dates else '')
        if r.arena:
            snapshot = self.repository.public_queries.arena(r.region, deadline=self.deadline)
            if snapshot.game_region != r.region:
                raise PublicQueryError('invalid_source', '赛季区服不一致。')
            self.catalog = json.loads(snapshot.body)
            answer = replace(answer, arena_release=snapshot.release, arena_source_id=snapshot.source_id)
        elif self.observations is None:
            raise PublicQueryError('data_unavailable', '玩家历史暂不可用。')
        if r.mode == 'history' and r.profile:
            return self.history(answer, {r.profile: None})
        data = self.anchor()
        if data is None:
            raise PublicQueryError('not_found', '没有找到指定赛季。' if r.arena else '没有找到指定活动。')
        data = self.decorated(data)
        period = _period(data, r.arena)
        boards = _boards(data, r)
        if not boards:
            if r.arena:
                raise PublicQueryError('empty', '该赛季没有对应的乐队联赛。')
            raise PublicQueryError('empty', '本期没有开放所选榜单。' if data.songs else '本期没有歌榜。')
        self.preload(data, boards, anchor=True)
        latest = [(board, target, self.latest(data, target, anchor=True, profile=r.profile))
                  for board, target in boards]
        if r.mode == 'history':
            players, origins = {}, {}
            for board, _, frame in latest:
                key = _identity(frame, r)
                if key:
                    players.setdefault(key, frame.rows[key])
                    origins.setdefault(key, []).append(f'#{period.identity}  {board.title}  T{r.position}')
            if not players:
                raise PublicQueryError('not_found', '未能在指定名次确认玩家 ID。')
            return self.history(answer, players, origins)
        sections = []
        incomplete = False
        for board, target, frame in latest:
            key = _identity(frame, r)
            series = self.series(data, target, key, frame)
            incomplete |= any(f.truncated for f in series)
            if not key and series:
                key = _identity(series[-1], r)
            window = period
            if target and not r.arena:
                window = replace(period, start=target.effective_start_ms or period.start,
                                 end=target.effective_end_ms or period.end)
            sections.append(summarize(board, series, key, window, mode=r.mode, region=r.region, arena=r.arena,
                                      score_limit=getattr(self.source, 'score_display_limit', 30_000_000)))
        if not any(s.entry for s in sections):
            if r.profile:
                raise PublicQueryError('not_found', f'本期没有查到该玩家的上榜记录，可用 {r.command} {r.region} {r.profile} 历史。')
            raise PublicQueryError('data_unavailable', '暂无该名次可核对的玩家记录。')
        if incomplete:
            answer = replace(answer, filter_label=(answer.filter_label + '  部分记录').strip())
        if any(frame and frame.legacy_archive for _, _, frame in latest):
            answer = replace(answer, filter_label=(answer.filter_label + '  含旧档观测（非终榜）').strip())
        return replace(answer, period=period, sections=tuple(sections))


def execute_watch(arguments, repository, *, arena=False, default='jp'):
    try:
        request = parse_watch(arguments, arena=arena, default=default)
    except ValueError as exc:
        return WatchAnswer(default, arena, 'main', status='invalid_arguments', message=str(exc))
    try:
        reader = _Reader(repository, request)
        archive = getattr(reader.observations, 'archive', None)
        with (reader.source.foreground() if not arena else nullcontext()), (
                archive.query_scope() if not arena and archive else nullcontext()):
            return reader.execute()
    except PublicQueryError as exc:
        return WatchAnswer(request.region, arena, request.mode, status=exc.status, message=str(exc))
    except SourceError as exc:
        message = '该服当前没有可查的活动。' if exc.code == 'not_found' else '榜单暂不可用，请稍后重试。'
        return WatchAnswer(request.region, arena, request.mode, status='data_unavailable', message=message)
