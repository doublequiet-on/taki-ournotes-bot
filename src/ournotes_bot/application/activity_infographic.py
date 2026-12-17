# L3: Background lifecycle for regional activity infographics. Reply readers only access the store.
from dataclasses import replace
from functools import partial
from pathlib import Path
import logging
import time

from ..config import runtime_data_dir
from ..domain.activity_infographic import source_name
from ..domain.activity_guide import Window
from ..domain.regions import REGIONS
from ..domain.query_policy import public_query_access
from ..rendering.activity_infographic import render_infographic
from ..rendering.image_output import encode_query_image, MAX_IMAGE_BYTES
from ..rendering.haneoka_theme import game_assets
from ..rendering.song_detail_layout import judged_times
from ..sources.activity_infographic_store import ActivityInfographicStore, ActivityPeriod
from ..sources.haneoka.activity_infographic import InfographicSource, ScoreUnavailable, check_cancelled, event_display_period
from ..sources.haneoka.game_assets import asset_bytes
from ..sources.haneoka.schedule_notices import event_opening_unconfirmed
from ..sources.haneoka.transport import public_http_scope
from ..sources.errors import ChartDataError
from ..sources.moenotes_events import SourceError
from .replies import visual_asset


logger = logging.getLogger(__name__)


class ActivityInfographic:
    def __init__(self, repository, *, directory=None, source=None, clock=time.time, render=render_infographic):
        self.repository = repository
        self.data_root = runtime_data_dir() if directory is None else Path(directory)
        self.stores = {code: ActivityInfographicStore(self.data_root / 'activity-infographic', code)
                       for code in REGIONS}
        self.store = self.stores['jp']
        self.retry_after = {}
        self.openings = {}
        self.source = source or InfographicSource(
            self.store.directory, judged_times=judged_times,
        )
        self.clock, self.render = clock, render

    def refresh_all(self, *, rebuild=False):
        results, captures = {}, {}
        for code in REGIONS:
            check_cancelled()
            try:
                results[code] = self.refresh(server=code, rebuild=rebuild, captures=captures)
            except (ChartDataError, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                check_cancelled()
                logger.error('Activity image failed region=%s type=%s', code, type(exc).__name__)
                results[code] = {'code': 'failed'}
        codes = {result['code'] for result in results.values()}
        if codes <= {'cached', 'ready', 'empty'}:
            status = 'ready' if 'ready' in codes else 'cached' if 'cached' in codes else 'empty'
        elif codes.intersection({'ready', 'cached', 'preview', 'incomplete'}):
            status = 'partial'
        else:
            status = 'failed'
        return {'code': status, 'regions': results}

    @public_query_access()
    def refresh(self, *, server='jp', rebuild=False, captures=None):
        store = self.stores[server]
        region = store.region
        repository = self.repository
        if getattr(repository, 'data_source', None) == 'haneoka':
            repository = repository.for_query_access(False)
        source = repository.event_cutoffs
        if source.foreground_active:
            return {'code': 'foreground_yield'}
        try:
            event = source.event(server, source.deadline())
        except SourceError as exc:
            return {'code': 'empty' if exc.code == 'not_found' else exc.code}
        check_cancelled()
        if getattr(event, 'server', server) != server:
            raise ChartDataError('foreign live activity')
        start, end = event.start_ms, event.end_ms
        needs_confirmation = start is None or end is None
        if needs_confirmation:
            # Tracker hides boundaries that conflict with the timezone-less Master.
            # Only capture against the pinned intl release can confirm the API pair.
            if region.catalog != 'intl' or event.source != 'tracker' or event.stale:
                return {'code': 'pending'}
            start, end = event.api_start_ms, event.api_end_ms
            if (event.start_ms not in (None, start) or event.end_ms not in (None, end)
                    or not start or not end or start >= end):
                return {'code': 'pending'}
        period = ActivityPeriod(event.event_id, event.title, start, end, server)
        schedule = (period.image_name, event.metadata_version)
        confirmed, opening = self.openings.get(server, (None, None))
        if period.start / 1000 > self.clock() or (confirmed == schedule and opening > self.clock()):
            return {'code': 'empty'}
        wait_for_notice = event_opening_unconfirmed(
            region.catalog, int(period.event_id), start / 1000, end / 1000, self.clock())
        try:
            last = store.period()
        except (ValueError, TypeError):
            last = None  # A verified current event can replace a malformed manifest.
        if last and period.start < last.start:
            return {'code': 'stale'}
        if last and last.image_name == period.image_name and store.ready(last) and not rebuild:
            if store.current_layout(last) or self.retry_after.get(server, 0) > self.clock():
                return {'code': 'cached', 'event_id': period.event_id}
            # Refresh a previous layout once, keeping its complete JPEG if the
            # new capture fails. Avoid retrying the solver at every worker tick.
            self.retry_after[server] = self.clock() + 900
        elif (not rebuild and last and last.image_name == period.image_name
                and self.retry_after.get(server, 0) > self.clock() and store.ready(period, preview=True)):
            return {'code': 'preview', 'event_id': period.event_id}
        changed = last is None or (last.event_id, last.start) != (period.event_id, period.start)
        if changed and not needs_confirmation and not wait_for_notice:
            store.observe(period)
        song_ids = tuple(dict.fromkeys(song.music_id for song in event.songs if song.enabled))
        with public_http_scope(), game_assets(partial(asset_bytes, cache_dir=self.data_root / 'game-assets')):
            # Only share a capture within this pass when all live inputs agree.
            key = region.catalog, period.event_id, period.start, period.end, song_ids, event.metadata_version
            if captures is not None and key in captures:
                data, preview = captures[key]
            else:
                try:
                    data, preview = self.source.capture(period, song_ids), False
                except ScoreUnavailable as exc:
                    data, preview = exc.preview, True
                    logger.warning('Activity simulation pending region=%s type=%s', server, type(exc.__cause__).__name__)
                if captures is not None:
                    captures[key] = data, preview
            check_cancelled()
            title = source_name(data.event.get('title'))
            if title and event.metadata_version != data.identity['releaseId']:
                titles = data.event.get('title')
                localized = source_name(titles[3]) if isinstance(titles, list) and len(titles) > 3 else ''
                period = replace(period, title=localized or title)
            raw = Window('event', period.event_id, period.start, period.end)
            display = event_display_period(raw, data.event.get('eventType'), title, region.catalog)
            if display.start_ms / 1000 > self.clock():
                self.openings[server] = schedule, display.start_ms / 1000
                return {'code': 'empty'}
            self.openings.pop(server, None)
            if changed and wait_for_notice and not needs_confirmation:
                store.observe(period)
            if preview and store.ready(period):
                return {'code': 'incomplete', 'event_id': period.event_id}
            missing_art = getattr(getattr(data, 'extras', None), 'pending', False) is True

            def load(url, size):
                nonlocal missing_art
                check_cancelled()
                art = visual_asset(url, size)
                if art is None and '/Item/' not in url:
                    # Item names, counts and prices remain complete without
                    # decorative icons. Do not repeat a solver run for them.
                    missing_art = True
                return art

            image = self.render(replace(period, start=display.start_ms, end=display.end_ms), data, load=load)
            preview = preview or missing_art
        check_cancelled()
        if len(image) > MAX_IMAGE_BYTES:
            image = encode_query_image(image)
            check_cancelled()
        if preview:
            if store.ready(period) or (last and last.event_id == period.event_id
                                       and last.start == period.start and store.ready(last)):
                return {'code': 'incomplete', 'event_id': period.event_id}
            store.publish(period, image, preview=True)
            self.retry_after[server] = self.clock() + 900
        else:
            store.publish(period, image)
            self.retry_after.pop(server, None)
        if store.period() != period:
            store.observe(period)
        return {'code': 'preview' if preview else 'ready', 'event_id': period.event_id, 'size': len(image)}
