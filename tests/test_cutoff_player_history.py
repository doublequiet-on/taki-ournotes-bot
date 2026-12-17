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
        r = parse_watch('日服 55094686404 单曲 曲ID=100119 记录')
        self.assertEqual((r.profile, r.song_id, r.mode), ('55094686404', '100119', 'records'))
        r = parse_watch('赛季=2 Ave Mujica T134 记录', arena=True)
        self.assertEqual((r.anchor, r.position, r.band), (2, 134, 2))
        for value in ('T0', 'T101', 'T10 记录 历史', 'T1 T2', 'T10 昵称', 'T10 2026年13月'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_watch(value)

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
