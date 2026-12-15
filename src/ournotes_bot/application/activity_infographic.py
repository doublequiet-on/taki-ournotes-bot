# L3: Background lifecycle for JP activity infographics. Reply readers only access the store.
from dataclasses import replace
from functools import partial
from pathlib import Path
import time

from ..config import runtime_data_dir
from ..domain.activity_infographic import source_name
from ..domain.activity_guide import Window
from ..domain.info_catalog import TRIAL_EVENT
from ..domain.query_policy import public_query_access
from ..rendering.activity_infographic import render_infographic
from ..rendering.image_output import encode_query_image, MAX_IMAGE_BYTES
from ..rendering.haneoka_theme import game_assets
from ..rendering.song_detail_layout import judged_times
from ..sources.activity_infographic_store import ActivityInfographicStore, ActivityPeriod
from ..sources.haneoka.activity_infographic import InfographicSource, check_cancelled, jp_event_display_period
from ..sources.haneoka.game_assets import asset_bytes
from ..sources.haneoka.transport import public_http_scope
from ..sources.moenotes_events import SourceError
from .replies import visual_asset


class ActivityInfographic:
    def __init__(self, repository, *, directory=None, source=None, clock=time.time, render=render_infographic):
        self.repository = repository
        self.data_root = runtime_data_dir() if directory is None else Path(directory)
        self.store = ActivityInfographicStore(self.data_root / 'activity-infographic')
        self.source = source or InfographicSource(
            self.store.directory, judged_times=judged_times, challenge_only=True,
        )
        self.clock, self.render = clock, render

    @public_query_access()
    def refresh(self, *, rebuild=False):
        repository = self.repository
        if getattr(repository, 'data_source', None) == 'haneoka':
            repository = repository.for_query_access(False)
        source = repository.event_cutoffs
        if source.foreground_active:
            return {'code': 'foreground_yield'}
        try:
            event = source.event('jp', source.deadline())
        except SourceError as exc:
            return {'code': 'empty' if exc.code == 'not_found' else exc.code}
        check_cancelled()
        if not event.start_ms or not event.end_ms:
            return {'code': 'pending'}
        period = ActivityPeriod(event.event_id, event.title, event.start_ms, event.end_ms)
        if period.start / 1000 > self.clock():
            return {'code': 'empty'}
        try:
            last = self.store.period()
        except (ValueError, TypeError):
            last = None  # A verified current event can replace a malformed manifest.
        if last and period.start < last.start:
            return {'code': 'stale'}
        if last and last.image_name == period.image_name and self.store.ready(last) and not rebuild:
            return {'code': 'cached', 'event_id': period.event_id}
        if last is None or (last.event_id, last.start) != (period.event_id, period.start):
            self.store.observe(period)
        song_ids = tuple(dict.fromkeys(song.music_id for song in event.songs if song.enabled))
        with public_http_scope(), game_assets(partial(asset_bytes, cache_dir=self.data_root / 'game-assets')):
            data = self.source.capture(period, song_ids)
            check_cancelled()
            title = source_name(data.event.get('title'))
            if title and event.metadata_version != data.identity['releaseId']:
                period = ActivityPeriod(period.event_id, title, period.start, period.end)
            if data.event.get('eventType') == TRIAL_EVENT:
                data = replace(data, event={**data.event, 'effects': []}, scores=())
            raw = Window('event', period.event_id, period.start, period.end)
            display = jp_event_display_period(raw, data.event.get('eventType'), title)
            if display.start_ms / 1000 > self.clock():
                return {'code': 'empty'}
            image = self.render(replace(period, start=display.start_ms, end=display.end_ms), data, load=visual_asset)
        check_cancelled()
        if len(image) > MAX_IMAGE_BYTES:
            image = encode_query_image(image)
            check_cancelled()
        self.store.publish(period, image)
        if self.store.period() != period:
            self.store.observe(period)
        return {'code': 'ready', 'event_id': period.event_id, 'size': len(image)}
