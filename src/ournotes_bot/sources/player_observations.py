# L3
# Input: Configured song/total repositories, verified event and challenge, optional query deadline.
# Output: Whole board frames with public profile IDs, exact scores and optional same-row details.
# Pos: Sources / Player observations for regular and personal standings.
# Effects: Local history reads and explicitly configured, anonymous archive reads only.
from __future__ import annotations

import logging
from dataclasses import replace

from ..domain.player_watch import Frame, project
from ..domain.total_rankings import TotalRankingSnapshot, archive_join_issue, matches_public_archive
from ..domain.query_cancellation import thread_cancel_event
from .cutoff_history import ARCHIVE_IDENTITY_CONFLICT, ARCHIVE_WINDOW_UNKNOWN
from .haneoka.arena_profiles import profile_pages
from .haneoka.event_cutoffs import decode_board
from .moenotes_events import BoardSnapshot, SourceError
from .total_rankings import decode_haneoka_total, event_key, event_window

_LOG = logging.getLogger(__name__)


def _public_frame(event, song, payload, players, details, profile_stamp=None, *, legacy=False):
    data, headers, received = payload
    if song:
        item = decode_board(data, event, song, include_details=details)
        stamp = item['observed_ms']
        if (item['provider'] != (None if legacy else 'official')
                or not stamp or not item['fetched'] or not item['server']
                or stamp > item['fetched'] + 1000 or item['fetched'] > item['server'] + 1000):
            raise SourceError('invalid_time')
        if legacy and (item['snapshot_id'] is not None or item['unsafe']
                       or stamp > received + 300_000
                       or data.get('musicId') not in (None, song.music_id)):
            raise SourceError('invalid_time')
        board = BoardSnapshot(song, scores=tuple(item['scores']), player_ids=tuple(item['player_ids']),
                              player_names=tuple(item['player_names']), source='haneoka',
                              player_details=tuple(item['player_details']), display_ranks=tuple(item['display_ranks']))
    else:
        board = decode_haneoka_total(event, data, headers, received, include_details=details)
        stamp = board.fetched_ms
    start = (song and song.effective_start_ms) or event_window(event)[0]
    if not start or stamp < start or not any(v is not None for v in board.scores):
        raise SourceError('invalid_player_observation')
    result = project(stamp, board, players=players, details=details)
    if details or profile_stamp == stamp:
        for key, entry in result.rows.items():
            pages = profile_pages(event.server, data['rows'][entry.position - 1].get('profileCard'))
            if pages:
                card = {'name': None, 'slot': None, 'thumbnailUrls': list(pages)}
                result.rows[key] = replace(entry, detail={**(entry.detail or {}), 'profileCard': card})
    return replace(result, legacy_archive=True) if legacy else result


def _same_observation(a, b):
    """Do not combine a player's identity with another observation's score or appearance."""
    # A complete board cannot omit a player from the other frame at that instant.
    if (a.complete and b.rows.keys() - a.rows.keys()) or (b.complete and a.rows.keys() - b.rows.keys()):
        return False
    for key in a.rows.keys() & b.rows.keys():
        x, y = a.rows[key], b.rows[key]
        if (x.score != y.score or x.position != y.position
                or x.rank is not None and y.rank is not None and x.rank != y.rank):
            return False
    return True


class PlayerObservations:
    """Scope a query to a single server, board, provider and observation clock."""

    def __init__(self, source):
        self.source = source
        self.history = source.history
        self.totals = source.total_rankings
        self.archive = self.totals.archive

    def _stop(self, deadline):
        cancel = thread_cancel_event.get()
        return (cancel is not None and cancel.is_set()
                or deadline is not None and self.source.monotonic() >= deadline)

    def events(self, region, deadline=None):
        """Newest first. Unavailable stores are omitted, conflicting identities are excluded."""
        grouped, conflicts = {}, set()
        # Only the local song archive may describe a subset of the event's challenges.
        readers = [(self.history.writer.events, True, False), (self.totals.history.events, False, False)]
        if deadline is not None and self.archive is not None:
            readers.append((lambda server: self.archive.player_events(server, deadline), False, True))
        for reader, sampled, public in readers:
            if self._stop(deadline):
                break
            try:
                for event in reader(region):
                    key = event.event_id
                    if event.server != region or key in conflicts:
                        continue
                    previous = grouped.get(key)
                    if (previous and public and previous[0].source in {'tracker', 'open'}
                            and event.status in {'result', 'end'}
                            and ARCHIVE_IDENTITY_CONFLICT not in previous[0].notes
                            and ARCHIVE_IDENTITY_CONFLICT not in event.notes
                            and matches_public_archive(previous[0], event)):
                        # A confirmed disabled total is not a missing local board. Keep
                        # all local identity and clock fields; never infer an open total.
                        if previous[0].total_ranking_enabled is None and event.total_ranking_enabled is False:
                            grouped[key] = replace(previous[0], total_ranking_enabled=False), previous[1]
                        continue
                    if ARCHIVE_IDENTITY_CONFLICT in event.notes or previous and (
                            ARCHIVE_WINDOW_UNKNOWN in previous[0].notes or ARCHIVE_WINDOW_UNKNOWN in event.notes
                            or archive_join_issue(previous[0], event, sampled=previous[1])):
                        conflicts.add(key)
                        grouped.pop(key, None)
                        continue
                    # A matching public index does not move local observations to another source.
                    if previous and previous[0].source != event.source:
                        continue
                    # Keep the complete source's order and event key, never a union of unlike boards.
                    grouped[key] = event, sampled
            except SourceError as exc:
                _LOG.info('player archive index incomplete: %s', exc.code)
        return tuple(sorted((event for event, _ in grouped.values()),
                            key=lambda e: (e.start_ms or 0, e.event_id), reverse=True))

    def read(self, event, song=None, *, players: set[str] | None = None, deadline: float | None = None,
             details=False, profile_stamp=None) -> tuple[Frame, ...]:
        """Ascending verified frames for one board. None as deadline confines reads to local history.

        The player's absence is meaningful only in a complete frame. A deadline, invalid upstream
        row or unavailable store may leave a partial result, or () if there is no verified evidence.
        Programming errors propagate. No extrapolation, rank inference or write-back.
        """
        return self._read(event, song, players, deadline, details, False, profile_stamp)

    def latest_board(self, event, song, deadline, *, public_only=False):
        """Reconstruct one public observation without splicing missing positions."""
        if public_only:
            frames = self._read(event, song, None, deadline, True, True, public_only=True)
            frame = frames[-1] if frames else None
        else:
            frame = self.latest(event, song, deadline=deadline)
        if not frame or not frame.rows:
            return None
        n = max(r.position for r in frame.rows.values())
        ids, names, scores, details, ranks = ([None] * n for _ in range(5))
        for profile, row in frame.rows.items():
            i = row.position - 1
            ids[i], names[i], scores[i] = profile, row.name, row.score
            details[i], ranks[i] = row.detail, row.rank
        fields = dict(scores=tuple(scores), player_ids=tuple(ids), player_names=tuple(names),
                      player_details=tuple(details), display_ranks=tuple(ranks), fetched_ms=frame.stamp,
                      source='haneoka_archive',
                      status='Haneoka 旧档观测（非终榜）' if frame.legacy_archive else 'Haneoka 历史观测')
        if song is None:
            return TotalRankingSnapshot(event_key(event), server_ms=frame.stamp, **fields)
        states = tuple('source_zero' if score == 0 else 'value' if score is not None else 'missing'
                       for score in scores)
        return BoardSnapshot(song, observed_ms=frame.stamp, game_region=event.server,
                             provider='legacy_archive' if frame.legacy_archive else 'official',
                             value_states=states, **fields)

    def latest(self, event, song=None, *, deadline: float | None = None) -> Frame | None:
        """Newest available whole observation with details, or None if absent or timed out before one.

        A failed archive read leaves valid local evidence available. No deadline means local-only.
        As in read(), conflicts are skipped and unexpected errors propagate.
        """
        result = self._read(event, song, None, deadline, True, True)
        return result[-1] if result else None

    def current(self, event, song=None, *, deadline):
        """Read an already resolved live event when no verified archive frame is available."""
        if self._stop(deadline) or event.stale or event.source != self.history.active:
            return None
        try:
            if song is None:
                board = self.totals.capture(event, deadline)
                stamp = board and board.fetched_ms
            else:
                board = self.source.board(event, song, deadline)
                stamp = board.fetched_ms
                if board.provider == 'official' and board.observed_ms is not None:
                    stamp = board.observed_ms
            if board and board.quality == 'valid' and stamp and board.scores:
                return project(stamp, board, details=True)
        except SourceError as exc:
            _LOG.info('foreground player observation unavailable: %s', exc.code)
        return None

    def _local(self, event, song, **options):
        if song is None:
            if self.totals.history.source != event.source:
                return ()
            return self.totals.history.player_frames(event, **options)
        store = self.history.stores.get(event.source)
        if store is None:
            return ()
        if event.source == 'haneoka':
            provider = event.provider or 'official'
            chosen = next((p for p in store.partitions() if p.key[0] == provider), None)
            if chosen is None:
                return ()
            store = chosen
        return store.player_frames(event, song, **options)

    def _read(self, event, song, players, deadline, details, latest, profile_stamp=None, *, public_only=False):
        if (self._stop(deadline) or song and not any(
                s.challenge_id == song.challenge_id and s.music_id == song.music_id for s in event.songs)):
            return ()
        local = ()
        if not public_only:
            try:
                local = self._local(event, song, players=players, details=details, latest=latest,
                                    stop=lambda: self._stop(deadline))
            except SourceError as exc:
                _LOG.info('local player observations unavailable: %s', exc.code)
        if self.archive is None or deadline is None or self._stop(deadline):
            return local
        # Legacy tracker events retain their own source and may lack times. Bind a separate
        # public event for a latest-only fallback; never merge its clock into a local series.
        separate_source = event.source != 'haneoka' or event.provider not in (None, 'official')
        rebind = (latest and song is not None and
                  (separate_source or not all(event_window(event)) or ARCHIVE_WINDOW_UNKNOWN in event.notes))
        if separate_source and not rebind:
            return local
        if rebind:
            if any(f.rows for f in local) or ARCHIVE_IDENTITY_CONFLICT in event.notes:
                return local
            try:
                remote = self.archive.event(event.server, event.event_id, deadline)
            except SourceError:
                return local
            if remote.status not in {'result', 'end'} or not matches_public_archive(event, remote):
                return local
            remote_song = next((s for s in remote.songs
                                if (s.challenge_id, s.music_id) == (song.challenge_id, song.music_id)), None)
            if remote_song is None:
                return local
            event, song = remote, remote_song
        frames = {f.stamp: f for f in local}
        conflicts = set()
        last_public = None
        try:
            for payload in self.archive.player_snapshots(event, song, deadline=deadline, latest=latest):
                if self._stop(deadline):
                    raise SourceError('player_history_incomplete')
                try:
                    legacy = latest and song is not None and payload[0].get('provider') is None
                    if rebind and not legacy:
                        continue  # Do not join official observations onto another source's clock.
                    if legacy and any(frame.rows for frame in frames.values()):
                        continue  # Keep a local observation with verified player identities.
                    if legacy:
                        current = _public_frame(event, song, payload, players, details, profile_stamp, legacy=True)
                    else:
                        current = _public_frame(event, song, payload, players, details, profile_stamp)
                    if legacy:
                        if not current.rows:
                            continue
                        frames.clear()  # Score-only cache is not a player observation.
                except SourceError as exc:
                    _LOG.info('skipped invalid player observation: %s', exc.code)
                    continue
                last_public = current.stamp
                if current.stamp in conflicts:
                    continue
                old = frames.get(current.stamp)
                if old and not _same_observation(old, current):
                    conflicts.add(current.stamp)
                    del frames[current.stamp]
                elif old is None or (current.complete, len(current.rows)) >= (old.complete, len(old.rows)):
                    frames[current.stamp] = current
        except SourceError as exc:
            _LOG.info('player history incomplete: %s', exc.code)
            if not latest and last_public in frames:
                frames[last_public] = replace(frames[last_public], truncated=True)
        return tuple(frames[k] for k in sorted(frames))
