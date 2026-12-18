"""Public identities belong to one complete observation, including after restart and cache recovery."""
from contextlib import closing
from dataclasses import replace
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ournotes_bot.sources.cutoff_history import CutoffHistory, OpenCutoffHistory, HaneokaCutoffHistory, SourceHistory
from test_cutoff_history import event, board, NOW


class PlayerHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = CutoffHistory(self.root / 'history.sqlite3', min_free_mb=0)
        self.event = event()
        self.board = board(self.event, scores=(100, None, 0), player_ids=('12345678901234567890', '2', '3'),
                           player_names=('合成🌸名字', '缺分不展示', '零分玩家'))

    def test_restart_preserves_time_rank_score_and_public_identity_only(self):
        self.store.record(self.event, self.board)
        restored = CutoffHistory(self.store.path).latest(self.event, self.event.songs[0])
        self.assertEqual(restored.fetched_ms, NOW)
        self.assertEqual(restored.scores[:3], (100, None, 0))
        self.assertEqual(tuple(restored.player_id(r) for r in (1, 2, 3)), ('12345678901234567890', None, '3'))
        self.assertEqual(restored.player_name(1), '合成🌸名字')
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertEqual(len(db.execute('PRAGMA table_info(observations)').fetchall()), 12)
            players = json.loads(db.execute('SELECT players FROM observation_players').fetchone()[0])
            self.assertEqual(players[1], [None, None])

    def test_later_same_score_does_not_replace_earlier_owner_or_fill_rank_holes(self):
        self.store.record(self.event, self.board)
        later = replace(self.board, fetched_ms=NOW+1000, server_ms=NOW+1000,
                        player_ids=('9', None, None), player_names=('后来玩家', None, None))
        self.store.record(self.event, later)
        current = self.store.latest(self.event, self.event.songs[0])
        self.assertEqual(current.player_id(1), '9')
        self.assertIsNone(current.player_id(3))
        previous = self.store.latest(self.event, self.event.songs[0], before_ms=NOW+1000)
        self.assertEqual(previous.player_id(1), '12345678901234567890')

    def test_duplicate_can_fill_missing_identity_but_conflicting_identity_is_explicit(self):
        self.store.record(self.event, replace(self.board, player_ids=(), player_names=()))
        self.store.record(self.event, self.board)
        self.assertEqual(self.store.latest(self.event, self.event.songs[0]).player_name(1), '合成🌸名字')
        self.store.record(self.event, replace(self.board, player_ids=('9', None, None)))
        latest = self.store.latest(self.event, self.event.songs[0])
        self.assertEqual(latest.score(1), 100)
        self.assertIsNone(latest.player_id(1))
        self.assertIn('身份冲突', ' '.join(latest.notes))

    def test_backfill_requires_exact_source_time_vector_and_identity(self):
        self.store.record(self.event, replace(self.board, player_ids=(), player_names=()))
        for changed in (replace(self.board, fetched_ms=NOW+1), replace(self.board, scores=(101, None, 0)),
                        replace(self.board, song=replace(self.board.song, music_id='999'))):
            self.assertEqual(self.store.backfill_players(self.event, changed, apply=True), 'no_exact_observation')
        self.assertEqual(self.store.backfill_players(self.event, self.board), 'matched')
        self.assertFalse(self.store.latest(self.event, self.event.songs[0]).player_ids)
        self.assertEqual(self.store.backfill_players(self.event, self.board, apply=True), 'saved')
        self.assertEqual(self.store.latest(self.event, self.event.songs[0]).player_name(1), '合成🌸名字')
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM observations').fetchone()[0], 1)

    def test_three_source_versions_keep_players_with_calibrated_time(self):
        for cls, source, kind, contract, version in (
                (OpenCutoffHistory, 'open', 'upstream_fetched', 'moenotes:challenge-ranking/1', 2),
                (HaneokaCutoffHistory, 'haneoka', 'tracker_observed_via_haneoka', 'haneoka:challenge-ranking/1', 3)):
            with self.subTest(source=source):
                store = cls(self.root / (source+'.sqlite3'), min_free_mb=0)
                b = replace(self.board, source=source, time_kind=kind, contract_version=contract)
                if source == 'haneoka':
                    b = replace(b, server_ms=NOW+130000, fetched_ms=NOW+129000, http_date_ms=NOW)
                self.assertEqual(store.record(self.event, b), 'valid')
                latest = store.latest(self.event, self.event.songs[0])
                self.assertEqual(latest.player_name(1), '合成🌸名字')
                self.assertEqual(latest.fetched_ms, NOW-1000 if source == 'haneoka' else NOW)
                self.assertEqual(store.backfill_players(self.event, b), 'matched')
                with closing(sqlite3.connect(store.path)) as db:
                    self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], version)

    def test_corrupt_players_do_not_hide_valid_scores(self):
        self.store.record(self.event, self.board)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE observation_players SET players='{}'")
        latest = self.store.latest(self.event, self.event.songs[0])
        self.assertEqual(latest.score(1), 100)
        self.assertFalse(latest.player_ids)

    def test_cross_source_player_conflict_keeps_scores_without_choosing_an_owner(self):
        formal = OpenCutoffHistory(self.root/'open.sqlite3', min_free_mb=0)
        self.store.record(self.event, self.board)
        formal.record(self.event, replace(self.board, source='open', time_kind='upstream_fetched',
                                         contract_version='moenotes:challenge-ranking/1', player_ids=('9', None, '3')))
        latest=SourceHistory(self.store, formal).latest(self.event, self.event.songs[0])
        self.assertEqual(latest.score(1), 100)
        self.assertFalse(latest.player_ids)
        self.assertIn('多来源玩家身份冲突', ' '.join(latest.notes))

    def test_misaligned_arrays_and_invalid_fields_do_not_shift_or_store_private_details(self):
        b=replace(self.board, player_ids=('1',), player_names=('保留名字', None, '零分玩家'),
                  player_details=({'private':'secret'},))
        self.store.record(self.event, b)
        latest=self.store.latest(self.event, self.event.songs[0])
        self.assertIsNone(latest.player_id(1))
        self.assertEqual(latest.player_name(1),'保留名字')
        with closing(sqlite3.connect(self.store.path)) as db:
            encoded=db.execute('SELECT players FROM observation_players').fetchone()[0]
        self.assertNotIn('private',encoded)
        self.assertNotIn('secret',encoded)

    def test_recovery_tool_backs_up_and_never_modifies_observations(self):
        self.store.record(self.event, replace(self.board, player_ids=(), player_names=()))
        spec = importlib.util.spec_from_file_location('backfill_players', Path(__file__).parents[1]/'scripts/backfill_cutoff_players.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        key = 'board:jp:1:1'
        cache = self.root/'cache'; cache.mkdir()
        data = {'schema': 1, 'key': key, 'received': NOW/1000,
                'headers': {'x-position-source': 'responseOrder', 'x-fetched-at': str(NOW), 'x-server-time': str(NOW)},
                'payload': {'scores': list(self.board.scores), 'player_ids': list(self.board.player_ids), 'player_names': list(self.board.player_names)}}
        (cache/(hashlib.sha256(key.encode()).hexdigest()+'.json')).write_text(json.dumps(data), encoding='utf-8')
        result = module.run(cache, self.store.path, 'tracker', apply=True, backup_dir=self.root/'backups')
        self.assertEqual(result['counts'], {'saved': 1})
        with closing(sqlite3.connect(result['backup'])) as backup, closing(sqlite3.connect(self.store.path)) as current:
            self.assertEqual(backup.execute('SELECT * FROM observations').fetchall(), current.execute('SELECT * FROM observations').fetchall())
            self.assertIsNone(backup.execute("SELECT 1 FROM sqlite_master WHERE name='observation_players'").fetchone())
        self.assertEqual(module.run(cache, self.store.path, 'tracker')['counts'], {'matched': 1})

    def test_haneoka_recovery_accepts_old_and_avatar_v2_cache_keys(self):
        spec = importlib.util.spec_from_file_location('backfill_haneoka_players', Path(__file__).parents[1]/'scripts/backfill_cutoff_players.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for suffix in ('', ':avatar-v2'):
            with self.subTest(suffix=suffix):
                root = self.root / ('old' if not suffix else 'avatar-v2')
                root.mkdir()
                store = HaneokaCutoffHistory(root/'history.sqlite3', min_free_mb=0)
                b = replace(self.board, source='haneoka', time_kind='tracker_observed_via_haneoka',
                            contract_version='haneoka:challenge-ranking/1')
                self.assertEqual(store.record(self.event, replace(b, player_ids=(), player_names=())), 'valid')
                key = 'board:jp:1:1:' + 'a'*64 + suffix
                cache = root/'cache'; cache.mkdir()
                data = {'schema': 1, 'key': key, 'received': NOW/1000,
                        'payload': {'scores': list(b.scores), 'player_ids': list(b.player_ids),
                                    'player_names': list(b.player_names), 'unsafe': False,
                                    'fetched': NOW, 'server': NOW}}
                (cache/(hashlib.sha256(key.encode()).hexdigest()+'.json')).write_text(json.dumps(data), encoding='utf-8')
                self.assertEqual(module.run(cache, store.path, 'haneoka')['counts'], {'matched': 1})
                self.assertFalse(store.latest(self.event, self.event.songs[0]).player_ids)
                result = module.run(cache, store.path, 'haneoka', apply=True, backup_dir=root/'backups')
                self.assertEqual(result['counts'], {'saved': 1})
                self.assertEqual(store.latest(self.event, self.event.songs[0]).player_name(1), '合成🌸名字')
                with closing(sqlite3.connect(result['backup'])) as backup, closing(sqlite3.connect(store.path)) as current:
                    self.assertEqual(backup.execute('SELECT * FROM observations').fetchall(),
                                     current.execute('SELECT * FROM observations').fetchall())
                self.assertEqual(module.run(cache, store.path, 'haneoka')['counts'], {'matched': 1})
                for invalid in (key+':unknown', key.replace('a'*64, 'a'*63)):
                    with self.subTest(invalid=invalid):
                        invalid_cache = root/'invalid'; invalid_cache.mkdir(exist_ok=True)
                        data['key'] = invalid
                        path = invalid_cache/(hashlib.sha256(invalid.encode()).hexdigest()+'.json')
                        path.write_text(json.dumps(data), encoding='utf-8')
                        with self.assertRaisesRegex(ValueError, 'invalid board cache identity'):
                            module.run(invalid_cache, store.path, 'haneoka')
                        path.unlink()

    def test_tracker_watch_keeps_saved_players_when_official_index_lists_the_same_event(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.sources.cutoff_history import configure_sources
        from ournotes_bot.sources.moenotes_events import EventCutoffRepository

        source = EventCutoffRepository(self.root / 'cache', clock=lambda: NOW / 1000, monotonic=lambda: 0)
        repo = SimpleNamespace(event_cutoffs=source)
        configure_sources(repo, SimpleNamespace(
            cutoff_source='tracker', cache_file=self.root / 'data.json', cutoff_history_file=None,
            moenotes_open_history_file=None, cutoff_history_enabled=True, cutoff_history_min_free_mb=0,
            cutoff_score_display_limit=30_000_000))
        sample = replace(event(ident='7'), start_ms=NOW - 600000, end_ms=NOW + 600000)
        saved = board(sample, scores=(100,), player_ids=('55094686404',))
        self.assertEqual(source.history.writer.record(sample, saved), 'valid')
        reader = source.player_observations
        official = replace(sample, source='haneoka', provider='official')
        reader.archive.player_events = Mock(return_value=(official, replace(official, event_id='8')))
        reader.archive.player_snapshots = Mock(return_value=())
        indexed = {e.event_id: e.source for e in reader.events('jp', 10)}
        self.assertEqual(indexed, {'7': 'tracker', '8': 'haneoka'})
        answer = resolve_command('/查榜线 查岗 id7 单曲 T1', repo).watch
        self.assertEqual(answer.status, 'success')
        self.assertEqual(answer.sections[0].entry.score, 100)
        reader.archive.player_snapshots.assert_not_called()
        from ournotes_bot.query.event_cutoff_query import execute_cutoff, parse_cutoff
        for total in (True, False):
            reader.archive.event = Mock(return_value=replace(official, event_id='8', total_ranking_enabled=total))
            with self.subTest(total=total):
                unavailable = execute_cutoff(parse_cutoff('id8 单曲'), repo)
                self.assertEqual(unavailable.status, 'data_unavailable')
                self.assertIn('未采集或无法核对该曲的历史', unavailable.message)
        reader.archive.player_snapshots.assert_not_called()
        reader.archive.player_events.return_value = (replace(official, start_ms=NOW - 1),)
        self.assertFalse(reader.events('jp', 10))

    def test_player_frames_filter_without_reassigning_rank_or_playing_gaps(self):
        self.store.record(self.event, self.board)
        records = self.store.player_frames(self.event, self.event.songs[0], players={'12345678901234567890'},
                                          details=False, latest=False, stop=lambda: False)
        self.assertEqual(len(records), 1)
        self.assertFalse(records[0].complete)
        entry = records[0].rows['12345678901234567890']
        self.assertEqual((entry.position, entry.rank, entry.score), (1, None, 100))
        self.assertEqual(self.store.player_frames(self.event, self.event.songs[0], players=None,
                                                 details=True, latest=False, stop=lambda: True), ())


class PersonalStandingTests(unittest.TestCase):
    def test_mandatory_subcommand_and_disjoint_period_filters(self):
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.query.ranking_periods import period_matches
        from ournotes_bot.query.watch_request import parse_watch

        self.assertIsNone(resolve_command('/查岗 T10', object()))
        self.assertEqual(resolve_command('/查榜线 查岗', object()).status, 'invalid_arguments')
        self.assertEqual(resolve_command('/查激奏榜线 查岗 昵称', object()).status, 'invalid_arguments')
        r = parse_watch('第7期 日服 T10 历史 id1-3 5，id7 2026年11月')
        self.assertEqual((r.anchor, r.position, r.profile, r.mode), (7, 10, None, 'history'))
        self.assertEqual([i for i in range(1, 9) if period_matches(r.ranges, i)], [1, 2, 3, 5, 7])
        self.assertIsNotNone(r.dates)
        self.assertIsNone(r.anchor_dates)
        r = parse_watch('日服 55094686404 单曲 记录')
        self.assertEqual((r.profile, r.scope, r.mode), ('55094686404', 'song', 'records'))
        for extra in ('曲ID=100119', '歌名="总榜"', '迷星叫'):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, '全部课题曲'):
                parse_watch('T10 单曲 ' + extra)
        r = parse_watch('赛季=2 Ave Mujica T134 记录', arena=True)
        self.assertEqual((r.anchor, r.position, r.band), (2, 134, 2))
        for value in ('T0', 'T101', 'T10 记录 历史', 'T1 T2', 'T10 昵称', 'T10 2026年13月'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_watch(value)

    def test_watch_unavailable_boards_return_empty_before_reading_players(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from ournotes_bot.commands import resolve_command

        events = (replace(event(ident='8'), songs=(), total_ranking_enabled=False),
                  replace(event(ident='3'), total_ranking_enabled=False))
        observations = SimpleNamespace(events=lambda region, deadline: events)
        source = SimpleNamespace(foreground=nullcontext, deadline=lambda: 10, player_observations=observations)
        repository = SimpleNamespace(event_cutoffs=source)
        for selection, message in (('id8', '本期没有歌榜。'), ('id3 总榜', '本期没有开放所选榜单。')):
            for suffix in ('', ' 记录', ' 历史'):
                command = f'/查榜线 查岗 T10 {selection}{suffix}'
                with self.subTest(command=command):
                    answer = resolve_command(command, repository).watch
                    self.assertEqual((answer.status, answer.message), ('empty', message))

    def test_history_keeps_positions_period_filters_and_quarters_separate(self):
        from ournotes_bot.query.watch_request import parse_watch

        for arena in (False, True):
            profile = parse_watch('id7 55094686404 历史', arena=arena)
            self.assertEqual((profile.anchor, profile.ranges), (None, ((7, 7),)))
            dated = parse_watch('T10 历史 id1-3 2025Q4', arena=arena)
            self.assertEqual(dated.ranges, ((1, 3),))
            self.assertEqual(dated.dates.ranges[0][0].isoformat(), '2025-10-01')
            ranked = parse_watch('202611 历史 id1-3 10', arena=arena)
            self.assertEqual((ranked.position, ranked.ranges), (10, ((1, 3),)))
            self.assertEqual(ranked.anchor_dates.ranges[0][0].isoformat(), '2026-11-01')

    def test_history_separates_adjacent_period_ids_from_abbreviated_dates(self):
        from ournotes_bot.query.watch_request import parse_watch
        for arena in (False, True):
            for sep in ('~', '至', '-', '到', '～'):
                months = f'10{sep}12月'
                for order in (f'id1-3 5-6 {months}', f'{months} id1-3 5-6'):
                    with self.subTest(arena=arena, order=order):
                        parsed = parse_watch('T10 历史 ' + order, arena=arena)
                        self.assertEqual(parsed.ranges, ((1, 3), (5, 6)))
                        self.assertEqual(parsed.dates.ranges[0][0].month, 10)
                        self.assertEqual(parsed.dates.ranges[0][1].month, 12)
        self.assertEqual(parse_watch('总排名 T10').scope, 'total')
        self.assertEqual(parse_watch('歌曲榜 T10').scope, 'song')

    def test_watch_caps_transport_and_never_restarts_after_deadline(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from ournotes_bot.query.watch_arena import arena_latest
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries, PublicQueryError

        client = PublicQueries(fetch=Mock(side_effect=OSError('timeout')))
        with patch('time.monotonic', return_value=40.0):
            with self.assertRaises(PublicQueryError):
                client.read('/probe', deadline=42.5)
            self.assertEqual(client.fetch.call_args.args[-1], 2.5)
        client.arena_player = Mock()
        with patch('time.monotonic', return_value=43.0):
            frame = arena_latest(SimpleNamespace(public_queries=client), 'jp', {'seasonId': 1}, 1,
                                 deadline=42.5, profile='90000000101')
            self.assertIsNone(frame)
            client.arena_player.assert_not_called()
            client.fetch.assert_called_once()

    def test_optional_media_obeys_content_deadline_and_cancellation(self):
        from threading import Event
        from unittest.mock import Mock, patch
        from ournotes_bot.domain.query_cancellation import thread_cancel_event
        from ournotes_bot.domain.query_policy import CURRENT_CONTENT_DEADLINE
        from ournotes_bot.rendering.ranking_html_assets import artwork_time, resolve

        stop = Event()
        cancel = thread_cancel_event.set(stop)
        due = CURRENT_CONTENT_DEADLINE.set(55)
        try:
            with patch('time.monotonic', return_value=52):
                self.assertEqual(artwork_time(6), 1)
                stop.set()
                load = Mock()
                resolve({}, {'portrait': (80, 80)}, load)
                load.assert_not_called()
            stop.clear()
            with patch('time.monotonic', return_value=55):
                self.assertEqual(artwork_time(6), 0)
        finally:
            CURRENT_CONTENT_DEADLINE.reset(due)
            thread_cancel_event.reset(cancel)

    def test_player_report_keeps_first_change_and_only_verified_exits(self):
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.watch_records import Board, Period, summarize
        key = '55094686404'

        def frame(index, rank=None, score=None, members=(), complete=False):
            detail = {'cards': [{'slot': i, 'memberCardId': member, 'supportCardId': i+1, 'memberExp': index}
                               for i, member in enumerate(members)]}
            rows = {key: Entry(rank, rank, score, '玩家', detail)} if rank else {}
            return Frame(NOW + index*3600000, rows, complete)

        before = (1, 2, 3, 4, 5)
        after = (2, 1, 3, 4, 5)
        frames = (frame(0, 6, 100, before), frame(1), frame(2, 7, 120, before),
                  frame(3, complete=True), frame(4, 6, 140, after), frame(5, 6, 140, before),
                  frame(6, 8, 147), frame(7, complete=True))
        result = summarize(Board('总榜'), frames, key, Period(7, '一期', NOW, NOW+8*3600000),
                           mode='records', region='jp', arena=False)
        self.assertEqual((result.state, result.best, result.entry.rank), ('榜外', 6, 8))
        self.assertEqual([r.delta for r in result.records], [7, 0, 20, 20, None])
        self.assertIsNone(result.records[0].changes)
        self.assertEqual(len(result.records[1].changes), 2)
        self.assertTrue(result.records[2].crossed)
        self.assertFalse(result.records[3].crossed)
        self.assertEqual(result.records[3].changes, ())
        self.assertNotIn((NOW + 3600000, None), result.points)
        for field, value in (('memberCardId', None), ('supportCardId', 'invalid')):
            incomplete = frame(1, 6, 100, before)
            incomplete.rows[key].detail['cards'][2][field] = value
            history = [frames[0], incomplete, frames[2]]
            row = summarize(Board('总榜'), history, key, Period(7, '一期', NOW, NOW+8*3600000),
                            mode='records', region='jp', arena=False)
            self.assertEqual([r.delta for r in row.records], [20, None])
            self.assertFalse(row.deck_changed)
            self.assertIsNone(row.records[0].changes)

    def test_movement_keeps_post_close_peaks_and_known_top100_positions(self):
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.ranking_changes import board_changes, DAY
        from ournotes_bot.domain.watch_records import Board, Period, summarize

        key = '55094686404'
        current = Frame(NOW+DAY, {key: Entry(3, 3, 140, 'A')}, True)
        at_close = Frame(NOW, {key: Entry(2, 2, 135, 'A')}, True)
        for frame in (at_close, replace(at_close, stamp=NOW+1)):
            with self.subTest(closed=frame.stamp):
                normal = board_changes((frame,), current, 'jp', end=NOW)
                self.assertEqual((normal.observed, normal.rows[3].best), (NOW, 2))
        frames = (Frame(NOW-DAY, {key: Entry(1, None, 100, 'A')}, True), Frame(NOW, {}, True), current)
        normal = board_changes(frames, current, 'jp')
        watch = summarize(Board('总榜'), frames, key, Period(7, '一期', NOW-DAY, NOW+DAY),
                          mode='main', region='jp', arena=False)
        self.assertEqual((normal.rows[3].entry, watch.marker), ('RE', 'RE'))
        self.assertEqual((normal.rows[3].best, watch.best), (3, 3))

    def test_movement_does_not_compare_across_partial_history_or_corrected_scores(self):
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.ranking_changes import board_changes, DAY
        from ournotes_bot.domain.watch_records import Board, Period, summarize

        key = '55094686404'
        def sample(at, score):
            return Frame(at, {key: Entry(1, 1, score, 'A')}, True)

        current = sample(NOW, 180)
        for previous in (sample(NOW-DAY, 150), Frame(NOW-DAY, {}, True)):
            frames = (replace(previous, truncated=True), current)
            normal = board_changes(frames, current, 'jp')
            watch = summarize(Board('总榜'), frames, key, Period(7, '一期', NOW-DAY, NOW),
                              mode='main', region='jp', arena=False)
            with self.subTest(previous=bool(previous.rows)):
                self.assertEqual((normal.prior_stamp, watch.prior_stamp), (None, None))
                self.assertEqual((normal.rows[1].entry, watch.marker), ('', ''))
                self.assertEqual((normal.rows[1].gains[-1], watch.gains[-1][1]), (None, None))
        frames = (sample(NOW-2*DAY, 200), sample(NOW-DAY, 150), current)
        self.assertEqual(board_changes(frames, current, 'jp').rows[1].gains[-2:], (None, None))
        self.assertEqual(board_changes(frames, current, 'jp', arena=True).rows[1].gains[-2:], (-50, 30))

    def test_watch_and_leaderboard_share_last_local_frame_and_return_marker(self):
        from datetime import datetime
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.ranking_changes import board_changes
        from ournotes_bot.domain.regions import REGIONS
        from ournotes_bot.domain.watch_records import Board, Period, summarize

        key = '55094686404'
        for region in ('jp', 'tw'):
            midnight = int(datetime(2026, 12, 17, tzinfo=REGIONS[region].tz).timestamp() * 1000)
            period = Period(7, '活动', midnight - 86400000, midnight + 86400000)
            early = Frame(midnight - 60000, {key: Entry(48, 48, 330, '同名')}, False)
            current = Frame(midnight + 60000, {key: Entry(4, 4, 430, '同名')}, True)
            other = {'55094686405': Entry(4, 4, 440, '同名')}
            for complete, present, marker in ((True, True, 'RE'), (False, True, ''), (True, False, 'NEW')):
                with self.subTest(region=region, complete=complete, present=present):
                    final = Frame(midnight - 1, other, complete)
                    frames = (early, final, current) if present else (final, current)
                    normal = board_changes(frames, current, region)
                    watch = summarize(Board('总榜'), frames, key, period, mode='main', region=region, arena=False)
                    self.assertEqual((watch.prior_stamp, normal.prior_stamp), (final.stamp, final.stamp))
                    self.assertEqual((watch.prior, normal.rows[4].previous), (None, None))
                    self.assertEqual((watch.marker, normal.rows[4].entry), (marker, marker))
                    self.assertIsNone(watch.gains[-1][1])
                    if present:
                        self.assertEqual((watch.records[0].delta, watch.records[0].crossed), (100, complete))
                        self.assertEqual((final.stamp, None) in watch.points, complete)

    def test_player_index_accepts_sampled_song_subset_but_not_different_event_keys(self):
        from types import SimpleNamespace
        from ournotes_bot.query.event_cutoff_query import _archive_join_issue
        from ournotes_bot.sources.player_observations import PlayerObservations

        sample = replace(event(), start_ms=NOW, end_ms=NOW + 10000, source='haneoka')
        extra = replace(sample.songs[0], challenge_id='2', music_id='102')
        full = replace(sample, songs=(extra, *sample.songs))

        def index(local, total, public=()):
            singles = SimpleNamespace(events=lambda region: (local,))
            archive = SimpleNamespace(player_events=lambda region, deadline: public)
            totals = SimpleNamespace(history=SimpleNamespace(events=lambda region: (total,)), archive=archive)
            return PlayerObservations(SimpleNamespace(history=SimpleNamespace(writer=singles),
                                                      total_rankings=totals, monotonic=lambda: 0)).events('jp', 10)

        self.assertEqual(index(sample, full), (full,))
        self.assertEqual(index(replace(sample, server='tw'), full), (full,))
        for bad in (replace(sample, songs=(extra,)), replace(sample, start_ms=NOW+1),
                    replace(sample, songs=(replace(extra, challenge_id='1'),)),
                    replace(sample, start_ms=None), replace(sample, end_ms=None)):
            with self.subTest(bad=bad):
                self.assertTrue(_archive_join_issue(bad, sample))
                self.assertFalse(index(bad, sample, (sample,)))
        # Two complete indices must agree. Additional challenges change the total history key.
        self.assertFalse(index(sample, sample, (full,)))
        self.assertFalse(index(replace(sample, api_start_ms=NOW, api_end_ms=NOW+10000),
                               replace(sample, api_start_ms=NOW+1, api_end_ms=NOW+10000)))

    def test_watch_arena_decorates_only_the_selected_season_catalog(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from ournotes_bot.application.watch_reply import render_watch
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.domain.public_queries import PublicSnapshot
        from ournotes_bot.sources.haneoka.arena_profiles import arena_entry

        season = dict(seasonId=2, startAt=NOW-1000, endAt=NOW+1000, leagues=[dict(bandId=1)])
        catalog = PublicSnapshot(json.dumps({'entries': {'2': season}}).encode(), NOW/1000, 'intl',
                                 release='release-A', game_region='tw', source_id='source-A')
        player = dict(position=1, rank=1, point=123, pointState='value', profileId='55094686404',
                      rankExp=60, favoriteMemberCardId=85, name='玩家')
        data = dict(region='tw', seasonId='2', bandId='1', start=1, end=100, provider='official',
                    rows=[player], observedAtMs=NOW)
        page = PublicSnapshot(json.dumps(data).encode(), NOW/1000, 'arena-board', provider='official',
                              observed_ms=NOW, server_ms=NOW, game_region='tw', time_kind='source_observed',
                              freshness='fresh')
        source = SimpleNamespace(arena=lambda region, **kwargs: catalog, board=lambda *a, **kw: page,
                                 clock=lambda: NOW/1000, arena_entry=arena_entry)
        repository = SimpleNamespace(public_queries=source)
        answer = resolve_command('/查激奏榜线 查岗 台服 MyGO T1', repository).watch
        self.assertEqual(answer.status, 'success')
        for release, source_id, accepted in (('release-B', 'source-A', False), ('release-A', 'source-B', False),
                                              ('release-A', 'source-A', True)):
            identities = {'jp': dict(releaseId='release-A', sourceId='source-A'),
                          'intl': dict(releaseId=release, sourceId=source_id)}
            saved = {'identities': identities}
            repository.capture_catalog = lambda: SimpleNamespace(source_snapshot=saved)
            with self.subTest(release=release, source_id=source_id), patch(
                    'ournotes_bot.application.watch_reply.cards_for', return_value=({}, {})) as select:
                pages = list(render_watch(answer, repository, load=lambda *_: None, capture=lambda sheet: sheet.model))
                select.assert_called_once_with(saved if accepted else None, 'tw')
                self.assertEqual(pages[0][1]['sections'][0]['score'], 123)

    def test_missing_tracker_history_never_splices_another_observation_clock(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ournotes_bot.sources.player_observations import PlayerObservations

        archive = Mock()
        reader = PlayerObservations(SimpleNamespace(monotonic=lambda: 0, history=SimpleNamespace(stores={}),
                                                   total_rankings=SimpleNamespace(archive=archive)))
        for source in ('tracker', 'moenotes_open'):
            sample = replace(event(), source=source)
            self.assertEqual(reader.read(sample, sample.songs[0], deadline=10), ())
            self.assertIsNone(reader.latest(sample, sample.songs[0], deadline=10))
        archive.player_snapshots.assert_not_called()

    def test_history_cursor_continues_past_twelve_pages_and_marks_real_interruptions(self):
        from unittest.mock import Mock
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.watch_records import Board, Period, summarize
        from ournotes_bot.sources.haneoka.total_history import TotalArchive

        sample = replace(event(), event_id='7', songs=(), start_ms=NOW, end_ms=NOW + 1000, total_ranking_enabled=True)
        archive = TotalArchive(monotonic=lambda: 0)
        archive.event = Mock(return_value=sample)

        def page(path, deadline):
            start = int(path.split('after=')[1])
            end = min(start + 10, 130)
            rows = [dict(cursor=i, snapshotId=str(i), observedAtMs=NOW+i,
                         ranking=dict(snapshotId=str(i), observedAtMs=NOW+i, provider="official"))
                    for i in range(start+1, end+1)]
            return dict(provider='official', region=sample.server, eventId='7', challengeId='',
                        kind='total', observations=rows, nextCursor=end), {}, NOW

        archive._get = Mock(side_effect=page)
        records = tuple(archive.player_snapshots(sample, None, deadline=12, latest=False))
        self.assertEqual((len(records), archive._get.call_count), (130, 14))
        key = '90000000001'
        frames = tuple(Frame(NOW+i, {key: Entry(1, 1, i, 'A')}, True, truncated=i == 120)
                       for i in (119, 120, 130))
        result = summarize(Board('总榜'), frames, key, Period(7, '一期', NOW, NOW+1000),
                           mode='records', region='jp', arena=False)
        self.assertEqual(result.entry.score, 130)
        self.assertEqual([item.delta for item in result.records], [1, None])

    def test_watch_uses_song_period_when_the_event_outlasts_its_song(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.domain.player_watch import Entry, Frame

        day = 86_400_000
        key = '55094686404'
        song = replace(event().songs[0], effective_start_ms=NOW, effective_end_ms=NOW+day)
        sample = replace(event(ident='7'), start_ms=NOW-day, end_ms=NOW+4*day, songs=(song,))
        frames = (Frame(NOW, {key: Entry(1, 9, 100, 'A')}, True),
                  Frame(NOW+3*day, {key: Entry(1, 7, 130, 'A')}, True, truncated=True))
        observations = SimpleNamespace(events=lambda *args: (sample,),
                                       latest=lambda *args, **kw: replace(frames[-1], truncated=False),
                                       read=lambda *args, **kw: frames)
        source = SimpleNamespace(foreground=nullcontext, deadline=lambda: 10, monotonic=lambda: 0,
                                 player_observations=observations)
        answer = resolve_command('/查榜线 查岗 id7 单曲 T1', SimpleNamespace(event_cutoffs=source)).watch
        self.assertEqual(answer.status, 'success')
        row = answer.sections[0]
        self.assertEqual((row.prior, row.gains), (9, ((NOW+day, 30),)))
        self.assertIn('部分记录', answer.filter_label)

    def test_partial_archive_does_not_bridge_newer_local_records(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.watch_records import Board, Period, summarize
        from ournotes_bot.sources.moenotes_events import SourceError
        from ournotes_bot.sources.player_observations import PlayerObservations

        day = 86_400_000
        player = '55094686404'
        def frame(at, score, member):
            cards = [dict(slot=i, memberCardId=member, supportCardId=1) for i in range(5)]
            return Frame(at, {player: Entry(1, 1, score, 'A', dict(cards=cards))}, True)

        def interrupted(*args, **kwargs):
            yield frame(NOW, 100, 1)
            raise SourceError('player_history_incomplete')

        source = SimpleNamespace(history=None, monotonic=lambda: 0,
                                 total_rankings=SimpleNamespace(archive=SimpleNamespace(player_snapshots=interrupted)))
        reader = PlayerObservations(source)
        local = (Frame(NOW + 10, {}, False), frame(NOW + day, 300, 2), frame(NOW + day + 10, 310, 2))
        sample = replace(event(), source='haneoka', provider='official')
        with patch.object(reader, '_local', return_value=local), patch(
                'ournotes_bot.sources.player_observations._public_frame', side_effect=lambda *args: args[2]):
            frames = reader.read(sample, deadline=10)
        self.assertTrue(frames[0].truncated)
        result = summarize(Board('总榜'), frames, player, Period(7, '一期', NOW, NOW + 2*day),
                           mode='records', region='jp', arena=False)
        self.assertEqual([r.delta for r in result.records], [10, None])
        self.assertIsNone(result.gains[-1][1])
        self.assertIsNone(result.prior)
        self.assertFalse(result.deck_changed)

    def test_song_score_corrections_do_not_report_a_false_gain(self):
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.watch_records import Board, Period, summarize
        key = '55094686404'
        frames = tuple(Frame(NOW+i, {key: Entry(1, 1, score, 'A')}, True)
                       for i, score in enumerate((200, 150, 180, 220)))
        for arena, expected in ((False, [20, None]), (True, [40, 30, -50, None])):
            result = summarize(Board('榜'), frames, key, Period(7, '一期', NOW, NOW + 100),
                               mode='records', region='jp', arena=arena)
            self.assertEqual([r.delta for r in result.records], expected)

    def test_player_deltas_skip_source_zeros_and_outliers_without_hiding_rows(self):
        from ournotes_bot.domain.player_watch import project
        from ournotes_bot.domain.watch_records import Board, Period, summarize
        from ournotes_bot.rendering.watch_pillow import _section_height

        key = '55094686404'
        period = Period(7, '一期', NOW, NOW + 3600000)
        for ident, missing in (('', 0), ('5', 0), ('5', 30000001)):
            frames = tuple(project(NOW + i * 60000, replace(
                board(event(), scores=(score,), player_ids=(key,)), source='haneoka'))
                for i, score in enumerate((100, missing, 120)))
            partial = summarize(Board('榜', ident), frames[:2], key, period, mode='main', region='jp', arena=False)
            self.assertEqual(partial.entry.score, missing)
            self.assertFalse(partial.records)
            row = summarize(Board('榜', ident), frames, key, period, mode='main', region='jp', arena=False)
            self.assertEqual([r.delta for r in row.records], [20])
            self.assertEqual(row.points, ())
            self.assertGreater(_section_height({'points': (), 'player': True, 'records': row.records}, False),
                               _section_height({'points': (), 'player': True, 'records': ()}, False))

    def test_complete_board_is_checked_before_filter_and_duplicate_ids_do_not_confirm_exits(self):
        from ournotes_bot.domain.player_watch import project

        ids = tuple(str(i+1) for i in range(100))
        sample = board(event(), scores=(100,)*100, player_ids=ids, display_ranks=(1,)*100)
        result = project(NOW, sample, players={'10'})
        self.assertTrue(result.complete)
        self.assertEqual(list(result.rows), ['10'])
        self.assertEqual((result.rows['10'].rank, result.rows['10'].position), (1, 10))
        duplicate = project(NOW, replace(sample, player_ids=ids[:-1]+('10',)))
        self.assertFalse(duplicate.complete)
        self.assertNotIn('10', duplicate.rows)

    def test_arena_watch_keeps_response_positions_and_newer_local_observations(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.public_queries import PublicSnapshot
        from ournotes_bot.sources.haneoka.arena_profiles import arena_entry

        key = '55094686404'
        season = dict(seasonId=2, startAt=NOW-10000, endAt=NOW+10000, leagues=[dict(bandId=1)])
        snapshot = PublicSnapshot(json.dumps({'entries': {'2': season}}).encode(), NOW/1000, 'jp', game_region='jp')
        public = SimpleNamespace(arena=lambda *args, **kw: snapshot, clock=lambda: NOW/1000,
                                 arena_entry=arena_entry, arena_player=Mock(return_value=None))
        repository = SimpleNamespace(public_queries=public)
        selected = Frame(NOW, {key: Entry(150, 148, 100, 'A')}, False)
        with patch('ournotes_bot.query.watch_arena._current', return_value=selected) as read:
            result = resolve_command('/查激奏榜线 查岗 MyGO T150 历史', repository).watch
            row = result.histories[0].periods[0][1][0]
            self.assertEqual((row.entry.position, row.entry.rank), (150, 148))
            self.assertEqual([call.args[4] for call in read.call_args_list], [101])
        recent = Frame(NOW+20, {key: Entry(1, 1, 200, 'A')}, False)
        public.arena_player.return_value = (NOW+5, dict(rank=148, profileId=key, point=100, name='A'))
        command = '/查激奏榜线 查岗 MyGO ' + key
        with patch('ournotes_bot.query.watch_arena._current', return_value=Frame(NOW, {}, True)):
            row = resolve_command(command, repository).watch.sections[0]
            self.assertEqual((row.entry.position, row.entry.rank), (None, 148))
            with patch('ournotes_bot.query.player_watch.arena_frames', return_value=(recent,)):
                for suffix in ('', ' 记录', ' 历史'):
                    result = resolve_command(command + suffix, repository).watch
                    row = result.sections[0] if result.sections else result.histories[0].periods[0][1][0]
                    self.assertEqual(row.entry.score, 200)

    def test_arena_changes_expire_with_scope_tokens_and_preserve_position_scores(self):
        from ournotes_bot.domain.arena_history import ArenaPage, ArenaRow, ArenaSlot
        from ournotes_bot.domain.watch_records import Board, Period, summarize
        from ournotes_bot.sources.arena_store import ArenaHistory, expire_arena_players

        key = '90000001010'
        season = dict(seasonId=2, startAt=NOW-10000, endAt=NOW+10000)
        pages = []
        for i, score in enumerate((81, 74)):
            row = ArenaRow(1, 1, '测试', score, NOW+i, 'value')
            cards = tuple((slot, 10+slot+i, 20+slot) for slot in range(5))
            pages.append(ArenaPage(2, 1, NOW+i, str(i), (ArenaSlot(row, key, cards),)))
        with tempfile.TemporaryDirectory() as root:
            store = ArenaHistory(Path(root)/'arena.sqlite3', scope=('a', 'b', 'c', 'd', 'e'), access='public',
                                 enabled=True, min_free_mb=0, clock=lambda: NOW/1000+1)
            store.exchange('jp', 1, [season], (), pages, race=False, start_ms=None, end_ms=None)
            self.assertNotIn(key.encode(), store.path.read_bytes())
            self.assertFalse(store.player_frames('tw', 1, season, {key}))
            frames = store.player_frames('jp', 1, season, {key})
            result = summarize(Board('MyGO!!!!!'), frames, key, Period(2, '联赛', NOW-10000, NOW+10000),
                               mode='records', region='jp', arena=True)
            self.assertEqual(result.records[0].delta, -7)
            self.assertEqual(len(result.records[0].changes), 5)
            expire_arena_players(store.path, NOW/1000 + 31*86400)
            self.assertFalse(store.player_frames('jp', 1, season, {key}))
            with closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM arena_decks').fetchone(), (0,))
                self.assertEqual(db.execute('SELECT count(*) FROM observations').fetchone(), (2,))
