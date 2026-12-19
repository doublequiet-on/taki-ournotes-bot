# L3
# Input: fixed ordered server events, synthetic boards and isolated history/network/QQ stubs.
# Output: A01-A28 cutoff view and flexible-parameter regressions, independent of current events.
# Pos: Tests / cutoff-query adjustment; see L2.md and docs/EVENT_CUTOFFS.md.
# Effects: temporary caches and offline image rendering; no real QQ, model or external network.
import io
import itertools
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

from PIL import Image

from ournotes_bot.query.event_cutoff_query import execute_cutoff, parse_cutoff
from ournotes_bot.sources.moenotes_events import EventCutoffRepository
from ournotes_bot.sources.cutoff_history import CutoffHistory
from ournotes_bot.structured_query import QuerySpec
from ournotes_bot.rendering.event_cutoff_visuals import render_cutoff
from ournotes_bot.platforms.qq.qq import PreparedReply, _expand_replies
from test_event_cutoffs import PublicFixture, encoded


class CutoffQueryV2Tests(unittest.TestCase):
    def halloween_event(self):
        from ournotes_bot.sources.moenotes_events import EventSnapshot, EventSong
        songs = tuple(EventSong(str(10+i), mid, '合成课题曲'+str(i+1), collect_status='collecting')
                      for i, mid in enumerate(('100118','100115','100005','100029')))
        return EventSnapshot('jp','4','万圣节 · 合成验收','nowOn',1793156400000,1794031199000,songs)

    def test_joined_ranking_and_help_are_recognized_without_stealing_chat(self):
        from ournotes_bot.application.replies import recognizes_message
        from ournotes_bot.commands import handle_command, split_commands
        from ournotes_bot.query.public_queries import RANK_COMMAND, parse_arena

        for joined, spaced in (
                ('/查榜线11月单曲T10', '11月 单曲 T10'), ('/查榜线id7T10', 'id7 T10'),
                ('/查榜线总榜11月英服T10', 'en 总榜 11月 T10'), ('/查榜线第7期', 'id7'),
                ('/查榜线日服11月 单档10', 'jp 11月 单档 10')):
            self.assertTrue(recognizes_message(joined), joined)
            request = parse_cutoff(split_commands(joined)[0])
            self.assertFalse(request.error, joined)
            self.assertEqual(request, parse_cutoff(spaced))
        self.assertEqual(parse_cutoff('活动="单曲T10 jp 11月"').event_name, '单曲T10 jp 11月')
        self.assertFalse(recognizes_message('榜线多久更新一次'))
        self.assertFalse(recognizes_message('查激奏榜线要多久'))
        self.assertIn('紧跟', parse_cutoff('日服 查岗 T10').error)
        self.assertEqual(split_commands('/查榜线查岗T10'), ['查榜线 查岗 T10'])
        for command in ('查榜线', '查激奏榜线', '查活动', '查角色', '查卡池', '一图流'):
            line = '/帮助 ' + command
            self.assertTrue(recognizes_message(line))
            self.assertIn('/' + command, handle_command(line, self.repo))
        line = '/查激奏榜线MyGO11月T10'
        self.assertTrue(recognizes_message(line))
        args = split_commands(line)[0].split(None, 1)[1]
        self.assertEqual(parse_arena(args, command=RANK_COMMAND),
                         parse_arena('MyGO 11月 T10', command=RANK_COMMAND))

    def test_song_movement_uses_observed_ranks_and_complete_previous_day(self):
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.domain.ranking_changes import board_changes, DAY, HOUR

        now = 1793782800000
        old = Frame(now - DAY * 2, {'back': Entry(4, 3, 81, 'A')}, True)
        previous = Frame(now - DAY, {'known': Entry(7, 5, 95, 'A')}, True)
        recent = Frame(now - HOUR // 2, {'known': Entry(4, 4, 96, 'B')}, True)
        current = Frame(now, {'known': Entry(2, 1, 101, 'C'), 'new': Entry(3, 3, 96, 'A'),
                              'back': Entry(8, 8, 83, 'A')}, True)
        def compare(*frames, end=now + HOUR):
            return board_changes(frames, current, 'jp', end=end)

        result = compare(old, previous, recent)
        self.assertEqual((result.prior_stamp, result.step), (previous.stamp, HOUR // 2))
        self.assertEqual((result.rows[2].previous, result.rows[2].best), (5, 1))
        self.assertEqual(result.rows[2].gains, (None,) * 11 + (5,))
        self.assertEqual((result.rows[3].entry, result.rows[8].entry, result.rows[8].best), ('NEW', 'RE', 3))
        self.assertFalse(compare(old, replace(previous, complete=False)).rows[3].entry)
        self.assertIsNone(compare(old).prior_stamp)
        self.assertEqual(compare(previous, end=now + 2 * DAY).step, DAY)
        self.assertEqual(compare(replace(recent, stamp=now - 2 * HOUR), end=now + DAY).step, 2 * HOUR)
        self.assertEqual(compare(previous).step, DAY)
        self.assertEqual(compare(previous, end=now - HOUR).observed, now - HOUR)
        for score, zero in ((0, True), (105, False), (10**10, False)):
            invalid = replace(recent, rows={'known': Entry(4, 4, score, 'C', source_zero=zero)})
            self.assertIsNone(board_changes((invalid,), current, 'jp', score_limit=1000).rows[2].gains[-1])

    def test_latest_archive_preserves_holes_and_only_attaches_identical_profiles(self):
        from ournotes_bot.domain.player_watch import Entry, Frame
        from ournotes_bot.query.event_cutoff_query import _attach_profiles
        from ournotes_bot.sources.player_observations import PlayerObservations

        event = self.halloween_event()
        row = Entry(2, 1, 123, 'A')
        current = Frame(event.start_ms + 4000, {'11': row, '22': Entry(4, 4, 0, 'A', source_zero=True)}, False)
        reader = Mock()
        reader.latest.return_value = current
        saved = PlayerObservations.latest_board(reader, event, event.songs[0], None)
        self.assertEqual(saved.scores, (None, 123, None, 0))
        self.assertEqual(saved.value_states, ('missing', 'value', 'missing', 'source_zero'))
        self.assertEqual(saved.player_id(2), '11')
        self.assertEqual(saved.display_ranks, (None, 1, None, 4))
        card = {'thumbnailUrls': ['example.png']}
        profile = replace(row, detail={'profileCard': card})
        timeline = replace(current, rows={'11': profile})
        updated = _attach_profiles(saved, current, (timeline,))
        self.assertEqual(updated.player_detail(2)['profileCard'], card)
        self.assertIsNone(saved.player_detail(2))
        for other in (replace(timeline, stamp=current.stamp - 1), replace(timeline, rows={'12': profile}),
                      *(replace(timeline, rows={'11': replace(profile, **diff)}) for diff in
                        ({'position': 3}, {'rank': 2}, {'score': 122}))):
            self.assertIs(_attach_profiles(saved, current, (other,)), saved)

    def test_start_date_and_period_filter_precede_board_choice(self):
        from datetime import datetime
        from ournotes_bot.domain.regions import REGIONS
        from ournotes_bot.query.event_cutoff_query import _choose_event, _matching_events

        event = self.halloween_event()
        earlier = replace(event, event_id='3', start_ms=event.start_ms - 10 * 86400000)
        other = replace(event, server='en')
        start = datetime.fromtimestamp(event.start_ms / 1000, REGIONS['jp'].tz).date()
        def match(args):
            return _matching_events(parse_cutoff(args), self.repo, (earlier, event, other), {}, None)

        self.assertEqual(match(f'id3-4 {start}'), (event,))
        self.assertFalse(match('id4 2026年11月'))
        self.assertEqual(match('id3-4'), (event, earlier))
        choices = _choose_event(parse_cutoff('id3-4 单曲 T10'), (event, earlier)).choices
        self.assertEqual([parse_cutoff(r.command).event_id for r in choices.views[0].rows], ['4', '3'])
        self.assertTrue(all(parse_cutoff(r.command).target_rank == 10 for r in choices.views[0].rows))

    def test_full_sheets_pack_columns_and_keep_partial_results(self):
        from ournotes_bot.query.event_cutoff_query import CutoffAnswer, _with_movements
        from ournotes_bot.rendering.cutoff_html import cutoff_notice, cutoff_sheets
        from ournotes_bot.sources.moenotes_events import BoardSnapshot

        event = self.halloween_event()
        boards = tuple(BoardSnapshot(s, tuple(range(200, 100, -1)), fetched_ms=event.start_ms + 1)
                       for s in event.songs)
        def sheets(answer):
            return tuple(cutoff_sheets(answer, assets={}, load=None, server_label='日服'))

        for count, columns in ((1, 1), (2, 2), (3, 3), (4, 2)):
            answer = CutoffAnswer(parse_cutoff('单曲 1-100'), event, boards[:count])
            sheet, = sheets(answer)
            self.assertEqual(sheet.model['columns'], columns)
            self.assertEqual(len(sheet.model['boards']), count)
            self.assertEqual(len(sheet.model['boards'][0]['rows']), 100)
            self.assertGreater(sheet.scale, 0)
            self.assertLessEqual(sheet.scale, 1)
            self.assertEqual(sheet.scale * 64, int(sheet.scale * 64))
        self.assertLess(sheet.scale, 1)
        first, second = sheets(replace(answer, boards=boards + boards[:1]))
        self.assertEqual([s.model['pages'] for s in (first, second)], ['1/2', '2/2'])
        short, = sheets(replace(answer, request=parse_cutoff('单曲 1-40')))
        self.assertEqual(short.model['columns'], 1)
        empty = replace(boards[1], scores=(None,) * 100)
        partial = _with_movements(replace(answer, boards=(boards[0], empty)), self.source, None)
        page, = sheets(partial)
        self.assertEqual(len(page.model['boards']), 1)
        self.assertEqual(page.model['notes'], [])
        self.assertIn(empty.song.title, cutoff_notice(partial))
        self.assertEqual(cutoff_notice(replace(answer, boards=(boards[0],))), '')
        stale_board = replace(boards[0], freshness="stale")
        stale = replace(answer, boards=(stale_board, boards[1]))
        stale_page, = sheets(stale)
        self.assertTrue(all(not board['status'] for board in stale_page.model['boards']))
        stale_note = cutoff_notice(stale)
        self.assertIn(f'{stale_board.song.title}：旧快照', stale_note)
        self.assertNotIn(boards[1].song.title, stale_note)
        self.assertEqual(_with_movements(replace(answer, boards=(empty,)), self.source, None).status, 'data_unavailable')

    def test_template_mismatch_falls_back_on_the_same_sheet_except_after_timeout(self):
        from ournotes_bot.application import replies
        from ournotes_bot.rendering.html_sheet import HtmlRenderError, HtmlSheet

        for mode, renderer in (('watch', 'watch_pillow.render'), ('list', 'ranking_layout.render_sheet')):
            sheet = HtmlSheet('cutoff', {'mode': mode}, {}, 1680)
            with patch.object(replies, '_capture', side_effect=HtmlRenderError('layout')), \
                    patch('ournotes_bot.rendering.' + renderer, return_value=b'ok') as render:
                self.assertEqual(replies._capture_ranking(sheet), b'ok')
                render.assert_called_once_with(sheet)
                token = replies.CURRENT_CONTENT_DEADLINE.set(0)
                try:
                    with self.assertRaises(HtmlRenderError):
                        replies._capture_ranking(sheet)
                finally:
                    replies.CURRENT_CONTENT_DEADLINE.reset(token)
                self.assertEqual(render.call_count, 1)
            with patch.object(replies, '_capture', side_effect=TimeoutError):
                with self.assertRaises(TimeoutError):
                    replies._capture_ranking(sheet)

    def test_ranking_scope_roundtrip_and_conflicts(self):
        for tokens in itertools.permutations(('总榜','100','jp','仅数值')):
            request = parse_cutoff(' '.join(tokens))
            self.assertFalse(request.error)
            self.assertEqual(request.board_scope, 'total')
            self.assertEqual(parse_cutoff(request.command_label()), request)
        for query in ('总榜 单曲', '总榜 歌曲1', '总榜 歌曲ID=100118', '总榜 歌名="总榜"', '总榜 abc'):
            self.assertTrue(parse_cutoff(query).error, query)
        self.assertTrue(parse_cutoff('歌名="总榜"').error)
        self.assertEqual(parse_cutoff('单曲 20-40').board_scope, 'song')

    def test_activity_link_uses_live_only_when_the_locked_event_matches(self):
        from ournotes_bot.sources.moenotes_events import ACTIVITY_STALE_NOTE, BoardSnapshot, SourceError

        event = self.halloween_event()
        song = event.songs[0]
        board = BoardSnapshot(song, (225,) * 100, fetched_ms=event.start_ms + 1000)
        from ournotes_bot.sources.cutoff_history import HistoryView
        archive = SimpleNamespace(events=Mock(return_value=(event,)), read=Mock(return_value=HistoryView()),
                                  latest=Mock(side_effect=lambda e, song: replace(board, song=song)))
        source = self.source
        repository = SimpleNamespace(event_cutoffs=source)
        request = parse_cutoff('锁定活动4 仅数值')
        self.assertTrue(request.lock_event)
        self.assertEqual(parse_cutoff(request.command_label()), request)
        self.assertTrue(parse_cutoff('锁定活动4 id4').error)
        with patch.object(source, 'event', return_value=event) as current, \
                patch.object(source, 'boards', return_value=tuple(replace(board, song=s) for s in event.songs)) as boards, \
                patch.object(source, 'history', archive):
            live = execute_cutoff(request, repository)
            self.assertFalse(live.historical)
            self.assertEqual(tuple(b.song for b in live.boards), event.songs)
            self.assertEqual(live.event.event_id, '4')
            boards.assert_called_once()
            archive.latest.assert_not_called()
            boards.reset_mock()
            current.return_value = replace(event, event_id='5')  # same selected song in a different event
            history = execute_cutoff(request, repository)
            self.assertTrue(history.historical)
            self.assertEqual(history.event.event_id, '4')
            self.assertEqual(history.boards[0].fetched_ms, board.fetched_ms)
            boards.assert_not_called()
            self.assertEqual([call.args[1] for call in archive.latest.call_args_list], list(event.songs))
            current.return_value = replace(event, notes=(ACTIVITY_STALE_NOTE,))
            self.assertTrue(execute_cutoff(request, repository).historical)
            boards.assert_not_called()
            archive.events.return_value = ()
            self.assertIn('未找到', execute_cutoff(request, repository).message)
            current.side_effect = SourceError('pending')
            self.assertIn('暂时无法确认当前活动', execute_cutoff(request, repository).message)
            boards.assert_not_called()

    def test_verified_format_is_scoped_to_complete_event_identity(self):
        from ournotes_bot.sources.moenotes_events import event_ranking_format
        event = self.halloween_event()
        self.assertTrue(event_ranking_format(event).total_enabled)
        self.assertTrue(event_ranking_format(replace(event, songs=event.songs[::-1])).total_enabled)
        for changed in (replace(event, server='tw'), replace(event, event_id='5'),
                        replace(event, start_ms=event.start_ms+1), replace(event, songs=event.songs[:3])):
            self.assertIsNone(event_ranking_format(changed).total_enabled)
        old = replace(event, event_id='1', start_ms=1790758800000, end_ms=1791460799000,
                      songs=tuple(replace(s, challenge_id=str(i+1),music_id=mid)
                                  for i,(s,mid) in enumerate(zip(event.songs,('100109','100056','100063')))))
        self.assertFalse(event_ranking_format(old).total_enabled)

    def test_tracker_total_switch_does_not_stop_five_minute_song_sampling(self):
        from ournotes_bot.sources.cutoff_sampler import HistorySampler
        from ournotes_bot.sources.moenotes_events import SourceError

        self.source.scheduled_history_only = True
        self.source.total_rankings = Mock(connected=True)
        self.source.total_rankings.sample.return_value = 'valid'
        original = self.source._json
        state = dict(rankingEnabled=False, collectStatus='disabled')
        songs = False

        def current(url, deadline):
            data, headers = original(url, deadline)
            if url.endswith('/events/current'):
                data.update(eventId='8', stale=False, totalRanking=state.copy())
                if not songs:
                    data['challengeRankings'] = []
            return data, headers

        sampler = HistorySampler(self.source, clock=lambda: self.fx.now)
        with patch.object(self.source, '_json', side_effect=current):
            result = sampler.sample_once()
            self.assertEqual(result['_state'], 'succeeded')
            self.assertEqual([r['code'] for r in result['regions']], ['no_collecting_songs'] * 4)
            self.assertEqual(self.ask('总榜').status, 'empty')
            self.source.total_rankings.capture.assert_not_called()
            self.source.total_rankings.sample.assert_not_called()
            self.fx.now += 900
            songs = True
            self.assertEqual(sampler.interval, 300)
            for _ in range(2):
                result = sampler.sample_once()
                self.assertEqual(result['new_valid_observations'], 12)
                self.assertEqual(result['regions'][0]['board_count'], 3)
                self.fx.now += sampler.interval
            self.source.total_rankings.sample.assert_not_called()
            event = self.source.event('jp', self.source.deadline())
            points = self.source.history.read(event, event.songs[0], (1,)).points
            self.assertEqual(points[1].time_ms - points[0].time_ms, 300_000)
            self.fx.now += 300
            self.fx.errors['/events/current'] = SourceError('network')
            self.assertIsNone(self.source.event('jp', self.source.deadline()).total_ranking_enabled)
            self.fx.errors.clear()
            state.update(rankingEnabled=True, collectStatus='finalizing')
            songs = False
            self.fx.status = 'aggregation'
            self.fx.now += 300
            sampler.sample_once()
            self.assertEqual(self.source.total_rankings.sample.call_count, 4)

    def test_tracker_never_infers_total_closure_from_other_flags_or_stale_data(self):
        rows = ((None, False), ({}, False), (dict(rankingEnabled=False), False),
                (dict(rankingEnabled=0, collectStatus='disabled'), False),
                (dict(rankingEnabled=False, collectStatus='collecting'), False),
                (dict(rankingEnabled=True, collectStatus='disabled'), False),
                (dict(rankingEnabled=False, collectStatus='disabled'), True))
        for total, stale in rows:
            self.fx.now += 300
            data = dict(eventId='8', eventStatus='nowOn', challengeRankings=[], stale=stale,
                        rankingDisabled=True, totalMusicRankingDisabled=True, totalRanking=total)
            with self.subTest(total=total, stale=stale), patch.object(self.source, 'transport',
                                                                     return_value=(encoded(data), {})):
                event = self.source.event('jp', self.source.deadline())
                self.assertIsNone(event.total_ranking_enabled)

    def test_total_query_never_reads_song_boards_or_writes_history(self):
        event = self.halloween_event()
        with patch.object(self.source, 'event', return_value=event), \
                patch.object(self.source, 'boards', side_effect=AssertionError('song read')), \
                patch.object(self.source.history, 'read', side_effect=AssertionError('history read')):
            answer = self.ask('总榜 100')
            self.assertIn('综合榜数据暂未接入', answer.text)
            self.assertEqual(answer.status, 'data_unavailable')
            self.assertFalse(answer.boards)
            self.assertFalse(render_cutoff(answer))

    def test_four_song_overview_and_outage_keep_total_capability(self):
        from ournotes_bot.sources.moenotes_events import BoardSnapshot
        event = self.halloween_event()
        boards = tuple(BoardSnapshot(song, tuple(20_000_000-r for r in range(100))) for song in event.songs)
        with patch.object(self.source, 'event', return_value=event), patch.object(self.source, 'boards', return_value=boards):
            answer = self.ask('100')
            self.assertEqual(len(answer.boards), 4)
            self.assertIn('综合榜数据暂未接入', answer.text)
            self.assertFalse(self.ask('单曲 100').ranking_notes)
            self.assertEqual(len(render_cutoff(answer)), 1)
            self.assertEqual(len(render_cutoff(self.ask())), 2)
        missing = tuple(BoardSnapshot(song, status='来源暂不可用') for song in event.songs)
        with patch.object(self.source, 'event', return_value=event), patch.object(self.source, 'boards', return_value=missing):
            answer = self.ask()
            self.assertIn('综合榜数据暂未接入', answer.text)
            self.assertFalse(render_cutoff(answer))
            self.assertIn('所选单曲榜暂无可用分数', answer.text)
        partial = (boards[0], *missing[1:])
        with patch.object(self.source, 'event', return_value=event), patch.object(self.source, 'boards', return_value=partial):
            self.assertEqual(self.ask().status, 'success')
            self.assertFalse(self.ask().message)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fx = PublicFixture()
        def transport(url, timeout):
            raw, headers = self.fx(url, timeout)
            if '/tw/events/current' in url:
                import json
                payload = json.loads(raw)
                payload['challengeRankings'].reverse()
                raw = encoded(payload)
            return raw, headers
        self.source = EventCutoffRepository(Path(self.tmp.name)/'current', transport=transport,
                                           clock=lambda: self.fx.now, monotonic=lambda: self.fx.now)
        self.source.history = CutoffHistory(Path(self.tmp.name)/'history.sqlite3', min_free_mb=0)
        self.repo = SimpleNamespace(event_cutoffs=self.source)

    def ask(self, text=''):
        return execute_cutoff(parse_cutoff('/查榜线 ' + text), self.repo)

    def test_server_scope_rank_all_six_orders_and_dedup(self):  # A11/A14/A17
        requests = []
        for groups in itertools.permutations(('hk', '单曲', '100')):
            answer = self.ask(' '.join(groups))
            self.assertEqual(answer.status, 'success', answer.text)
            self.assertEqual(answer.request.server, 'tw')
            self.assertEqual(answer.ranks, tuple(range(90, 101)))
            self.assertEqual(answer.request.target_rank, 100)
            self.assertEqual(answer.boards[0].song.music_id, '103')
            requests.append(answer.request)
        self.assertTrue(all(r == requests[0] for r in requests))
        self.assertEqual(self.ask('100 单曲 hk 国服 單曲 100').request, requests[0])
        self.assertEqual(sum(u.endswith('/ranking') for u in self.fx.calls), 3)

    def test_range_and_modifier_all_orders(self):  # A07/A12/A20
        canonical = self.ask('hk 单曲 20-40 仅数值')
        for groups in itertools.permutations(('hk', '单曲', '20—40', '仅数值')):
            with patch.object(self.source.history, 'read', side_effect=AssertionError('history read')):
                answer = self.ask(' '.join(groups))
            self.assertEqual(answer.request, canonical.request)
            self.assertEqual(answer.ranks, tuple(range(20, 41)))
            self.assertEqual(answer.request.mode, 'range')

    def test_near_boundaries_and_t_compatibility(self):  # A04/A06/A08/A10
        for n, first, last in ((1,1,11),(5,1,15),(50,40,60),(95,85,100),(100,90,100)):
            answers = [self.ask(token) for token in (str(n),f'T{n}',f't{n}')]
            self.assertTrue(all(a.ranks == tuple(range(first,last+1)) for a in answers))
            self.assertTrue(all(a.request.mode == 'near' and a.request.target_rank == n for a in answers))
        exact = self.ask('50-50')
        self.assertEqual(exact.ranks, (50,))
        self.assertEqual(exact.request.mode, 'range')
        self.assertIsNone(exact.request.target_rank)

    def test_old_song_selectors_fail_before_reading_any_source(self):
        for text in ('歌曲2', '歌曲二', '歌2', '第2首', '第二首', '歌曲ID=101',
                     '歌名="GO en 50-50 37"', '夢我夢中', '歌名="123"'):
            answer = self.ask('hk ' + text)
            self.assertEqual(answer.status, 'invalid_arguments', text)
            self.assertIn('榜线按活动查询', answer.text)
        self.assertFalse(self.fx.calls)
        self.assertEqual(len(self.ask('1').boards), 3)

    def test_conflicting_and_invalid_slots_never_guess(self):  # A17/A18
        for text in ('jp hk 歌曲1','歌曲1 歌曲2','50 40-60',
                     '40-20','0-110','-1','T1.5','101','T1 T2 T3 T4 T5 T6 T7',
                     '歌曲1 50 server=us','歌曲1 50 美服'):
            self.assertEqual(self.ask(text).status,'invalid_arguments',text)



    def test_ranked_queries_skip_trend_reads_and_still_record_boards(self):  # A20/A21
        # Even when one SQLite transaction exceeds the store's external-contention budget,
        # the other boards from this same response must still reach history.
        import time
        original_connect = self.source.history._connect
        def slow_write(*, write=False):
            if write:
                time.sleep(0.22)
            return original_connect(write=write)

        with patch.object(self.source.history, '_connect', side_effect=slow_write), \
                patch.object(self.source.history, 'read', wraps=self.source.history.read) as read:
            answer = self.ask('1-100')
        read.assert_not_called()
        self.assertEqual(answer.history_ranks, ())
        self.assertEqual(len(answer.ranks),100)
        for board in answer.boards:
            self.assertEqual(self.source.history.read(answer.event, board.song, (50,)).total, 1)
        self.assertEqual(sum(u.endswith('/ranking') for u in self.fx.calls),3)

    def test_command_labels_preserve_modes_and_target(self):  # A27
        for query in ('hk 单曲 100', '50-50', 'T1,T10,T37', '活动="长活动名 37" 仅数值'):
            answer = self.ask(query)
            label = QuerySpec('event_cutoff',cutoff_request=answer.request).command_label()
            again = self.ask(label.removeprefix('查榜线 '))
            self.assertEqual(answer.request,again.request,label)

    def test_default_three_songs_are_one_image_even_without_history(self):  # A01/A22
        for answer in (self.ask(), replace(self.ask(), histories=())):
            pages = render_cutoff(answer, preview_label='合成离线测试')
            self.assertEqual(len(pages),1)
            for number in range(1,4):
                self.assertIn(f'歌曲{number}',pages[0].text)
            with Image.open(io.BytesIO(pages[0].image)) as image:
                self.assertLessEqual(image.width*image.height,12_000_000)
            self.assertLessEqual(len(pages[0].image),3_000_000)

    def test_rank_table_does_not_enter_trend_renderer(self):  # A04/A05/A20
        with patch('ournotes_bot.rendering.cutoff_trends.render_trends',side_effect=AssertionError('trend drawing')):
            pages = render_cutoff(self.ask('50'))
        self.assertEqual(len(pages),1)
        self.assertIn('歌曲2',pages[0].text)
        self.assertIn('歌曲1',pages[0].text)
        for rank in range(40,61):
            self.assertIn(f'T{rank}：',pages[0].text)

    def test_full_100_rows_rank_pages_complete_before_budget(self):  # A09/A24
        import re
        answer = self.ask('1-100')
        pages = render_cutoff(answer)
        self.assertLessEqual(len(pages),5)
        rows = []
        for page in pages:
            per_rank = re.findall(r'^T(\d+)：',page.text,re.M)
            rows += list(map(int,per_rank))
            for line in page.text.splitlines():
                if re.match(r'^T\d+：',line):
                    self.assertEqual(len(line.split('：',1)[1].split('｜')),3)
            self.assertLessEqual(len(page.text),1800)
            for number in range(1,4):
                self.assertIn(f'歌曲{number}',page.text)
        self.assertEqual(rows,list(range(1,101)))
        expanded = _expand_replies([PreparedReply(answer.text,pages=tuple(PreparedReply(p.text,p.image) for p in pages))])
        self.assertEqual(len(expanded),len(pages))
        self.assertTrue(all(p.image for p in expanded))

    def test_render_failure_or_capacity_never_sends_a_truncated_table(self):  # A24
        from ournotes_bot.platforms.qq.qq import _render_prepared
        answer = self.ask('1-100')
        result = SimpleNamespace(cutoff=answer,catalog=None)
        with patch('ournotes_bot.rendering.ranking_layout.render',side_effect=ValueError('render')):
            prepared = _render_prepared(answer.text,result,self.repo,'zh')
        expanded = _expand_replies([prepared])
        self.assertLessEqual(len(expanded),5)
        self.assertIn('T100：','\n'.join(p.text for p in expanded + list(getattr(expanded[-1].context,"remaining",()))))
        self.assertTrue(all(len(p.text)<=1800 for p in expanded))
        pages = render_cutoff(answer)
        batch = [PreparedReply(answer.text,pages=tuple(PreparedReply(p.text,p.image) for p in pages))] + [PreparedReply('other')]*4
        constrained = _expand_replies(batch)
        self.assertEqual(len(constrained),5)
        self.assertTrue(constrained[0].image)
        self.assertTrue(constrained[-1].context.remaining)
        self.assertEqual(sum(p.text=='other' for p in constrained[-1].context.remaining),4)



    def test_repeated_music_id_preserves_both_challenge_boards(self):  # A15/A17
        import json
        original = self.source.transport
        def repeated(url, timeout):
            raw, headers = original(url, timeout)
            if url.endswith('/jp/events/current'):
                payload = json.loads(raw)
                payload['challengeRankings'][1]['musicId'] = '101'
                raw = encoded(payload)
            return raw, headers
        self.source.transport = repeated
        self.fx.table_rows['jp']['MasterChallengeMusic'][1]['liveMusicId'] = 101
        overview = self.ask('50-50')
        self.assertEqual([(b.song.challenge_id, b.song.music_id) for b in overview.boards],
                         [('1', '101'), ('2', '101'), ('3', '103')])
        self.assertIn('歌曲2 · 夢我夢中', overview.text)
        self.assertEqual(sum(u.endswith('/ranking') for u in self.fx.calls), 3)

    def test_supported_range_separators_and_invalid_chinese_numbers(self):  # A07/A18
        expected=self.ask('20-40').request
        for text in ('20—40','20 - 40','20～40','20到40','Ｔ２０－Ｔ４０','２０　～　４０'):
            self.assertEqual(self.ask(text).request,expected,text)
        for text in ('歌曲一二','歌曲十十','歌名="未闭合'):
            self.assertEqual(self.ask(text).status,'invalid_arguments',text)

    def test_local_natural_entry_shares_new_semantics_without_model(self):  # A26/A28
        from ournotes_bot.ai_query import AIQueryParser
        from ournotes_bot.config import Settings
        from ournotes_bot.data import SongRepository
        repo = SongRepository('https://offline.invalid',Path(self.tmp.name)/'main.json')
        repo.event_cutoffs = self.source
        parser = AIQueryParser(Settings('', '', 'https://offline.invalid',repo.cache_file,6,'','','https://offline.invalid',0))
        expected = self.ask('hk 100')
        with patch.object(parser,'_request',side_effect=AssertionError('model called')) as model:
            text,result = parser.answer_with_plan('/问 查榜線 100 hk',repo)
            self.assertEqual(result.cutoff.request,expected.request)
            self.assertEqual(text,expected.text)
            self.assertIn('不同服务器',parser.answer('/问 查榜线 hk jp 100',repo))
            from ournotes_bot.natural_query.native_tools import TOOLS, execute
            for question, direct in (('这期活动总榜多少', 'jp 总榜'), ('日服活动总榜现在多少', 'jp 总榜'),
                                     ('活動的綜合榜多少分', 'jp 总榜'), ('hk 活动榜线T100多少', 'hk T100')):
                expected = self.ask(direct)
                self.assertEqual(parser.answer_with_plan('/问 ' + question, repo)[1].cutoff.request, expected.request)
                receipt = execute(TOOLS['event_cutoff'], {}, question, repo)
                self.assertEqual(receipt.results[0].cutoff.request, expected.request)
                self.assertEqual(receipt.status, 'ok' if expected.status == 'success' else expected.status)
            for invalid in ('这期活动歌曲ID=101榜线多少', '活动夢我夢中榜线多少'):
                receipt = execute(TOOLS['event_cutoff'], {}, invalid, repo)
                self.assertEqual(receipt.status, 'invalid_arguments')
                self.assertIn('去掉歌名', receipt.texts[0])
            model.assert_not_called()

    def test_closed_song_and_holes_do_not_move_ordinal_or_rank(self):  # A15/A23
        import json
        original = self.source.transport
        def closed(url, timeout):
            raw,headers = original(url,timeout)
            if url.endswith('/events/current'):
                payload = json.loads(raw)
                payload['challengeRankings'][1]['rankingEnabled']=False
                raw=encoded(payload)
            return raw,headers
        self.source.transport=closed
        self.fx.players=[{'score':5},None,{'score':0}]+self.fx.players[3:]
        answer=self.ask('1-3')
        self.assertEqual([b.song.music_id for b in answer.boards],['101','102','103'])
        self.assertEqual(answer.boards[0].score(2),None)
        self.assertEqual(answer.boards[0].score(3),0)
        self.assertFalse(answer.boards[1].scores)
        self.assertIn('歌曲3',self.ask('3-3').text)
        pages=render_cutoff(answer)
        self.assertEqual(len(pages),1)
        self.assertIn('T2：暂无数据',pages[0].text)
        self.assertIn('T3：0',pages[0].text)

    def test_non_three_song_activity_is_complete_and_not_reindexed(self):  # A15
        answer=self.ask()
        songs=tuple(replace(answer.event.songs[i%3],challenge_id=str(i+1),music_id=str(201+i),title=f'合成歌曲 {i+1}') for i in range(5))
        answer=replace(answer,event=replace(answer.event,songs=songs),boards=tuple(replace(answer.boards[i%3],song=s) for i,s in enumerate(songs)),histories=())
        pages=render_cutoff(answer)
        text='\n'.join(p.text for p in pages)
        for n in range(1,6):
            self.assertIn(f'歌曲{n} · 合成歌曲 {n}',text)

    def test_flat_large_integer_overview_ticks_have_readable_signs(self):  # A22
        from ournotes_bot.rendering import cutoff_trends
        from ournotes_bot.sources.cutoff_history import HistoryPoint, HistoryView
        answer = self.ask()
        giant = 10**15
        points = tuple(HistoryPoint(answer.boards[0].fetched_ms + i * 300000, (giant,) * 5,
                                    answer.boards[0].received_ms + i * 300000) for i in range(2))
        # Explicitly include the synthetic large values to keep testing axis geometry.
        answer = replace(answer, score_display_limit=giant,
                         histories=tuple((b.song.challenge_id, HistoryView(points)) for b in answer.boards))
        with patch.object(cutoff_trends, '_text', wraps=cutoff_trends._text) as draw:
            pages = render_cutoff(answer)
        rendered = '\n'.join(line for call in draw.call_args_list for line in call.args[1])
        self.assertEqual(len(pages), 1)
        self.assertIn('-1', rendered)
        self.assertIn('+0', rendered)
        self.assertNotIn('+-', rendered)
        self.assertIn('T1 / T2 / T3 / T10 / T100', rendered)


class TotalRankingOfflineTests(unittest.TestCase):
    """Normalized adapter fixtures only; no claim about an upstream HTTP schema."""
    def setUp(self):
        from ournotes_bot.sources.total_rankings import TotalRankingHistory, TotalRankingRepository
        self.case=CutoffQueryV2Tests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.event=self.case.halloween_event()
        self.now=self.event.start_ms/1000+300
        self.history=TotalRankingHistory(Path(self.case.tmp.name)/'totals.sqlite3','tracker',
                                        min_free_mb=0,clock=lambda:self.now)
        self.calls=0
        def fetch(event,deadline):
            self.calls+=1
            return self.snapshot()
        self.totals=TotalRankingRepository(self.history,fetch=fetch,clock=lambda:self.now)
        self.case.source.total_rankings=self.totals

    def snapshot(self):
        from ournotes_bot.sources.total_rankings import TotalRankingSnapshot, event_key
        return TotalRankingSnapshot(event_key(self.event),'tracker',tuple(60_000_000-i*12345 for i in range(100)),
                                    int(self.now*1000)-1000,int(self.now*1000),
                                    player_ids=tuple(str(11000000001+i) for i in range(100)),
                                    player_names=tuple('合成玩家'+str(i+1) for i in range(100)))

    def ask(self,query='总榜'):
        with patch.object(self.case.source,'event',return_value=self.event):
            return self.case.ask(query)

    def test_disconnected_source_never_creates_files_or_calls_adapter(self):
        self.totals.fetch=None
        self.assertIn('暂未接入',self.ask().text)
        self.assertEqual(self.totals.sample(self.event,0),'not_connected')
        self.assertFalse(self.history.path.exists())
        self.assertEqual(self.calls,0)

    def test_current_queries_do_not_write_history_and_accept_large_totals(self):
        import sqlite3
        answer=self.ask()
        self.assertIn('60000000',answer.text)
        self.assertNotIn('异常分数',answer.text)
        self.assertFalse(answer.boards)
        self.assertEqual(answer.total.player_id(1),'11000000001')
        with sqlite3.connect(self.history.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM current_totals').fetchone()[0],1)
        with patch.object(self.history,'read',side_effect=AssertionError('numeric history read')):
            self.assertTrue(render_cutoff(self.ask('总榜 100 仅数值')))
        self.assertEqual(self.calls,1)
        import json
        self.assertEqual(self.totals.sample(self.event, 0), 'valid')
        with sqlite3.connect(self.history.path) as db:
            for table in ('current_totals', 'samples'):
                payload = db.execute(f'SELECT payload FROM {table}').fetchone()[0]
                fields = json.loads(payload)
                self.assertNotIn('snapshot_id', fields)
                self.assertNotIn('source_read_ms', fields)


    def test_full_overview_splits_total_and_four_songs_without_duplicate_text(self):
        from ournotes_bot.sources.moenotes_events import BoardSnapshot
        boards=tuple(BoardSnapshot(s,(10_000_000,)*100) for s in self.event.songs)
        with patch.object(self.case.source,'boards',return_value=boards):
            answer=self.ask('')
            pages=render_cutoff(answer,preview_label='合成离线验收')
            self.assertEqual(len(pages),3)
            self.assertIn('60000000',pages[0].text)
            self.assertNotIn('60000000',pages[1].text)
            self.assertTrue(all(len(p.text)<1800 for p in pages))
            self.assertFalse(self.ask('单曲').total)

    def test_total_only_event_can_sample_without_song_history(self):
        from ournotes_bot.sources.cutoff_sampler import HistorySampler
        self.event=replace(self.event,event_id='99',songs=(),total_ranking_enabled=True)
        self.case.source.history=None
        with patch.object(self.case.source,'event',return_value=self.event):
            sampler=HistorySampler(self.case.source,servers=('jp',),clock=lambda:self.now)
            self.assertEqual(sampler.sample_once()['new_valid_observations'],1)
            self.assertEqual(sampler.sample_once()['new_valid_observations'],0)
            self.now+=300
            self.assertEqual(sampler.sample_once()['new_valid_observations'],1)
        self.assertEqual(len(self.history.read(self.event,(1,)).points),2)
        self.assertEqual(self.history.events('jp')[0].event_id,'99')
        self.assertTrue(self.ask('').total)

    def test_validation_rejects_wrong_identity_source_precision_and_position(self):
        from ournotes_bot.sources.total_rankings import validate
        from ournotes_bot.sources.moenotes_events import SourceError
        base=self.snapshot()
        for changed in (replace(base,event_key='wrong'),replace(base,source='haneoka'),
                        replace(base,scores=(True,)),replace(base,scores=(2**53,)),
                        replace(base,scores=(0,),player_ids=base.player_ids),
                        replace(base,scores=(None,),player_ids=('11000000001',),player_names=('name',))):
            with self.assertRaises(SourceError):validate(self.event,changed,'tracker')
        self.assertNotEqual(base.event_key,__import__('ournotes_bot.sources.total_rankings',fromlist=['event_key']).event_key(
            replace(self.event,songs=self.event.songs[:3])))

    def test_restart_cache_fallback_expiry_conflict_and_recovery(self):
        from ournotes_bot.sources.total_rankings import TotalRankingRepository
        from ournotes_bot.sources.moenotes_events import SourceError
        board=self.totals.capture(self.event,0)
        self.now+=61
        restored=TotalRankingRepository(self.history,fetch=Mock(side_effect=SourceError('upstream')),clock=lambda:self.now)
        self.assertEqual(restored.capture(self.event,0).score(1),60_000_000)
        self.now+=600
        self.assertIsNone(restored.capture(self.event,0).score(1))
        self.now+=61
        self.totals.capture(self.event,0)
        cached=self.totals.current[board.event_key]
        self.now+=61
        self.totals.fetch=lambda e,d:replace(cached,scores=(99,)*100,server_ms=int(self.now*1000))
        self.assertEqual(self.totals.capture(self.event,0).quality,'conflict')
        self.assertEqual(self.totals.sample(self.event,0),'conflict')
        self.assertFalse(self.history.read(self.event,(1,)).points)
        self.now+=61
        self.totals.fetch=lambda e,d:self.snapshot()
        self.assertEqual(self.totals.sample(self.event,0),'valid')
        self.assertTrue(self.history.read(self.event,(1,)).points)

    def test_sampling_gaps_old_history_and_independent_database(self):
        import sqlite3
        self.assertEqual(self.totals.sample(self.event,0),'valid')
        self.now+=300
        self.history.failure(self.event,'offline')
        self.now+=300
        self.assertEqual(self.totals.sample(self.event,0),'valid')
        view=self.history.read(self.event,(1,100))
        self.assertTrue(view.points[1].break_before)
        answer=self.ask('id4 总榜')
        self.assertEqual(answer.total.score(1),60_000_000)
        self.assertIn('最后有效观测',answer.text)
        with patch.object(self.case.source,'event',side_effect=AssertionError('historical network')):
            self.assertTrue(self.case.ask('id4 总榜').total)
        with sqlite3.connect(self.history.path) as db:
            self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name='observations'").fetchone())

    def test_same_time_player_change_is_a_conflict_in_cache_and_history(self):
        from ournotes_bot.sources.total_rankings import TotalRankingRepository
        self.assertEqual(self.totals.sample(self.event,0),'valid')
        original=self.history.cached(self.event)
        changed=replace(original,player_ids=('11999999999',*original.player_ids[1:]))
        self.now+=61
        restarted=TotalRankingRepository(self.history,fetch=lambda e,d:replace(changed,server_ms=int(self.now*1000)),clock=lambda:self.now)
        self.assertEqual(restarted.capture(self.event,0).quality,'conflict')
        self.assertEqual(restarted.sample(self.event,0),'conflict')
        self.assertFalse(self.history.read(self.event,(1,)).points)
        self.assertIsNone(self.history.latest(self.event))

    def test_history_keeps_same_score_player_conflict_as_distinct_raw_rows(self):
        import sqlite3
        original=replace(self.snapshot(),received_ms=int(self.now*1000))
        self.assertEqual(self.history.record(self.event,original),'valid')
        changed=replace(original,player_names=('另一位合成玩家',*original.player_names[1:]))
        self.assertEqual(self.history.record(self.event,changed),'conflict')
        self.assertFalse(self.history.read(self.event,(1,)).points)
        with sqlite3.connect(self.history.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM samples WHERE quality='conflict'").fetchone()[0],2)

    def test_sampler_foreground_yield_marks_total_gap_without_fetching(self):
        from ournotes_bot.sources.cutoff_sampler import HistorySampler
        self.case.source.history=None
        with patch.object(self.case.source,'event',return_value=self.event):
            sampler=HistorySampler(self.case.source,servers=('jp',),clock=lambda:self.now)
            sampler.sample_once()
            self.now+=300
            with self.case.source.foreground():sampler.sample_once()
            self.assertEqual(self.calls,1)
            self.now+=300
            sampler.sample_once()
        self.assertTrue(self.history.read(self.event,(1,)).points[1].break_before)

    def test_past_combined_board_keeps_total_when_song_scores_are_missing(self):
        from ournotes_bot.sources.moenotes_events import BoardSnapshot
        board = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, board), 'valid')
        with patch.object(self.case.source.history, 'latest',
                          side_effect=lambda event, song: BoardSnapshot(song, status='未采集')):
            overview = self.case.ask('id4 100 仅数值')
            explicit = self.case.ask('id4 总榜 100 仅数值')
        self.assertEqual(overview.status, 'success')
        self.assertEqual(overview.total.score(100), explicit.total.score(100))
        self.assertIn('未采集', overview.text)

    def test_full_range_pagination_keeps_all_ranks(self):
        pages=render_cutoff(self.ask('总榜 1-100'))
        text='\n'.join(p.text for p in pages)
        for rank in range(1,101):self.assertIn(f'T{rank}：',text)
        self.assertTrue(all(len(p.text)<1800 for p in pages))

    @patch('ournotes_bot.sources.haneoka.game_assets.asset_bytes',return_value=None)
    def test_total_uses_real_command_and_reply_renderer_with_captured_fallback(self, _game_art):
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.application.replies import render_prepared
        from ournotes_bot.natural_query.query_agent import QueryAgent
        from ournotes_bot.structured_query import QueryResult
        with patch.object(self.case.source,'event',return_value=self.event):
            result=resolve_command('/查榜线 总榜 100',self.case.repo)
        with patch('ournotes_bot.rendering.event_cutoff_visuals.load_artwork',return_value={}):
            prepared=render_prepared(result.cutoff.text,result,self.case.repo,'zh')
        self.assertTrue(prepared.image)
        self.assertIn('58777845',prepared.text)
        self.assertIn('综合分数榜',prepared.text)
        self.assertEqual(self.calls,1)
        query_result=QueryResult(QuerySpec(intent='event_cutoff'),cutoff=result.cutoff)
        self.assertTrue(QueryAgent._has_useful_result(query_result))
        with patch('ournotes_bot.rendering.ranking_layout.render',side_effect=ValueError('synthetic render failure')):
            failed=render_prepared(result.cutoff.text,result,self.case.repo,'zh')
        self.assertFalse(failed.image)
        self.assertEqual(failed.text,prepared.text)
        self.assertIn(result.cutoff.text, failed.text)
        self.assertEqual(self.calls,1)
        from ournotes_bot.sources.moenotes_events import BoardSnapshot
        boards=tuple(BoardSnapshot(s,(10_000_000,)*100) for s in self.event.songs)
        with patch.object(self.case.source,'event',return_value=self.event),patch.object(self.case.source,'boards',return_value=boards):
            overview=resolve_command('/查榜线',self.case.repo)
        with patch('ournotes_bot.rendering.event_cutoff_visuals.load_artwork',return_value={}):
            prepared=render_prepared(overview.cutoff.text,overview,self.case.repo,'zh')
        self.assertTrue(prepared.image)
        self.assertFalse(prepared.pages)
        self.assertIn('60000000', prepared.text)
        self.assertLess(prepared.text.index('60000000'), prepared.text.index(boards[0].song.title))

    @patch('ournotes_bot.sources.haneoka.game_assets.asset_bytes', return_value=None)
    def test_current_qq_renderer_keeps_a_complete_overview_when_scaled(self, _game_art):
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.application.replies import render_prepared
        from ournotes_bot.sources.moenotes_events import BoardSnapshot
        boards = tuple(BoardSnapshot(song, (10_000_000,) * 100) for song in self.event.songs)
        with patch.object(self.case.source, 'event', return_value=self.event), \
                patch.object(self.case.source, 'boards', return_value=boards), \
                patch('ournotes_bot.rendering.event_cutoff_visuals.load_artwork', return_value={}):
            result = resolve_command('/查榜线 单曲', self.case.repo)
            full = render_prepared(result.cutoff.text, result, self.case.repo, 'zh')
            self.assertTrue(full.image)
            self.assertFalse(full.pages)
            self.assertNotIn('60000000', full.text)
            for board in boards:
                self.assertIn(board.song.title, full.text)
            with patch('ournotes_bot.rendering.readable_pages.MAX_IMAGE_PIXELS', 12_000_000), \
                    patch('ournotes_bot.rendering.readable_pages.MAX_IMAGE_EDGE', 8192):
                legacy = render_prepared(result.cutoff.text, result, self.case.repo, 'zh')
            self.assertTrue(legacy.image)
            self.assertFalse(legacy.pages)
            self.assertEqual(legacy.text, full.text)
            # A constrained canvas must still fit every board in one image.
            with patch('ournotes_bot.rendering.night_board.MAX_IMAGE_EDGE', 1800):
                prepared = render_prepared(result.cutoff.text, result, self.case.repo, 'zh')
        self.assertFalse(prepared.pages)
        self.assertTrue(prepared.image)
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(prepared.image)) as image:
            self.assertLessEqual(image.height, 1800)
        self.assertEqual(prepared.text, full.text)
        self.assertNotIn('60000000', prepared.text)
        for board in boards:
            self.assertIn(board.song.title, prepared.text)

    def test_concurrent_capture_coalesces_and_corrupt_cache_is_replaced(self):
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor
        from ournotes_bot.sources.total_rankings import TotalRankingRepository
        with ThreadPoolExecutor(max_workers=4) as pool:
            boards=list(pool.map(lambda _:self.totals.capture(self.event,0),range(4)))
        self.assertEqual(self.calls,1)
        self.assertTrue(all(b.scores==boards[0].scores for b in boards))
        with sqlite3.connect(self.history.path) as db:
            db.execute("UPDATE current_totals SET payload='{}'")
        restored=TotalRankingRepository(self.history,fetch=self.totals.fetch,clock=lambda:self.now)
        self.assertEqual(restored.capture(self.event,0).score(1),60_000_000)
        self.assertEqual(self.calls,2)

    def test_slow_region_does_not_block_cached_region_and_waiters_share_refresh(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from ournotes_bot.sources.total_rankings import event_key

        jp = self.event
        hk = replace(jp, server='tw')
        self.totals.capture(jp, 0)
        started, waiting, release = Event(), Event(), Event()
        lock = self.totals._event_lock
        fetches = []

        def fetch(event, deadline):
            fetches.append(event.server)
            started.set()
            self.assertTrue(release.wait(5))
            return replace(self.snapshot(), event_key=event_key(event))

        def wait_for_hk(key):
            waiting.set()
            return lock(key)

        self.totals.fetch = fetch
        with ThreadPoolExecutor(max_workers=3) as pool:
            first_hk = pool.submit(self.totals.capture, hk, 0)
            try:
                self.assertTrue(started.wait(5))
                warm_jp = pool.submit(self.totals.capture, jp, 0)
                self.assertEqual(warm_jp.result(timeout=3).score(1), 60_000_000)
                with patch.object(self.totals, '_event_lock', side_effect=wait_for_hk):
                    second_hk = pool.submit(self.totals.capture, hk, 0)
                    self.assertTrue(waiting.wait(5))
                    self.now += 2
                    release.set()
                    self.assertEqual(first_hk.result(timeout=5), second_hk.result(timeout=5))
            finally:
                release.set()
        self.assertEqual(fetches, ['tw'])

    def test_bad_clock_preserves_trusted_current_across_restart_and_is_quarantined(self):
        import sqlite3
        from ournotes_bot.sources.total_rankings import TotalRankingRepository

        original = self.totals.capture(self.event, 0)
        self.now += 61
        self.totals.fetch = lambda event, deadline: replace(
            self.snapshot(), scores=(99,) * 100,
            fetched_ms=int(self.now * 1000) + 119_000, server_ms=int(self.now * 1000) + 120_000)
        fallback = self.totals.capture(self.event, 0)
        self.assertEqual((fallback.score(1), fallback.fetched_ms), (original.score(1), original.fetched_ms))
        self.assertIn('最后可用观测', fallback.status)
        self.assertEqual(self.history.cached(self.event).fetched_ms, original.fetched_ms)
        self.assertEqual(self.totals.sample(self.event, 0), 'clock_unknown')
        with sqlite3.connect(self.history.path) as db:
            self.assertEqual(db.execute('SELECT quality FROM samples').fetchall(), [('clock_unknown',)])
        restored = TotalRankingRepository(self.history, fetch=self.totals.fetch, clock=lambda: self.now)
        self.assertEqual(restored.capture(self.event, 0).score(1), original.score(1))
        self.now += 61
        self.totals.fetch = lambda event, deadline: self.snapshot()
        self.assertGreater(self.totals.capture(self.event, 0).fetched_ms, original.fetched_ms)

    def test_foreign_legacy_database_and_low_disk_are_not_modified(self):
        import sqlite3
        from ournotes_bot.sources.total_rankings import TotalRankingHistory
        other=Path(self.case.tmp.name)/'legacy.sqlite3'
        with sqlite3.connect(other) as db:
            db.execute('CREATE TABLE observations (score INTEGER)')
            db.execute('INSERT INTO observations VALUES (123)')
            db.execute('PRAGMA user_version=7')
        before=other.read_bytes()
        foreign=TotalRankingHistory(other,'tracker',min_free_mb=0,clock=lambda:self.now)
        raw=replace(self.snapshot(),received_ms=int(self.now*1000))
        self.assertEqual(foreign.record(self.event,raw),'storage_error')
        self.assertEqual(other.read_bytes(),before)
        self.history.min_free_bytes=1
        self.history.disk_usage=lambda _:SimpleNamespace(free=0)
        self.assertEqual(self.history.record(self.event,raw),'low_disk')
        self.assertFalse(self.history.path.exists())

    def test_other_source_cannot_write_existing_total_database(self):
        from ournotes_bot.sources.total_rankings import TotalRankingHistory
        self.totals.sample(self.event,0)
        before=self.history.path.read_bytes()
        foreign=TotalRankingHistory(self.history.path,'haneoka',min_free_mb=0,clock=lambda:self.now)
        raw=replace(self.snapshot(),source='haneoka',received_ms=int(self.now*1000))
        self.assertEqual(foreign.record(replace(self.event,source='haneoka'),raw),'storage_error')
        self.assertEqual(self.history.path.read_bytes(),before)

    def test_clock_quarantine_and_recovery_preserve_raw_without_plotting(self):
        import sqlite3,json
        base=self.snapshot()
        self.totals.fetch=lambda e,d:replace(base,fetched_ms=base.fetched_ms+120000,server_ms=base.server_ms+120000)
        self.assertEqual(self.totals.sample(self.event,0),'clock_unknown')
        self.assertFalse(self.history.read(self.event,(1,)).points)
        with sqlite3.connect(self.history.path) as db:
            payload,state=db.execute('SELECT payload,quality FROM samples').fetchone()
            self.assertEqual(json.loads(payload)['scores'][0],60_000_000)
            self.assertEqual(state,'clock_unknown')
        self.now+=300
        self.totals.fetch=lambda e,d:self.snapshot()
        self.assertEqual(self.totals.sample(self.event,0),'valid')
        view=self.history.read(self.event,(1,))
        self.assertEqual(len(view.points),1)
        self.assertTrue(view.points[0].break_before)

    def test_latest_orders_by_corrected_time_and_only_decodes_the_winner(self):
        from ournotes_bot.sources import total_rankings as totals

        history = totals.TotalRankingHistory(self.history.path, 'tracker', compressed=True, min_free_mb=0)
        base = replace(self.snapshot(), received_ms=int(self.now * 1000))
        skew = 3 * 60 * 60 * 1000
        late = replace(base, received_ms=base.received_ms + skew, http_date_ms=base.server_ms + skew)
        self.assertEqual(history.record(self.event, late), 'valid')
        for step in range(1, 20):
            offset = step * 300_000
            newer_raw = replace(base, fetched_ms=base.fetched_ms + offset,
                                server_ms=base.server_ms + offset, received_ms=base.received_ms + offset)
            self.assertEqual(history.record(self.event, newer_raw), 'valid')
        quarantined = replace(newer_raw, fetched_ms=newer_raw.fetched_ms + skew, http_date_ms=None)
        self.assertEqual(history.record(self.event, quarantined), 'clock_unknown')
        with patch.object(totals, 'decode', wraps=totals.decode) as decode:
            latest = history.latest(self.event)
        decode.assert_called_once()
        self.assertEqual(latest.fetched_ms, late.fetched_ms)
        self.assertEqual(latest.received_ms, late.received_ms)
        self.assertEqual(latest.player_names, late.player_names)
        self.totals.history = history
        with patch.object(history, 'read', side_effect=AssertionError('numeric history read')):
            answer = self.case.ask('id4 总榜 1 仅数值')
        self.assertEqual(answer.total.received_ms, late.received_ms)
        self.assertEqual(answer.total.score(1), late.score(1))

    def test_total_player_history_orders_by_corrected_time_and_keeps_matching_rank(self):
        from ournotes_bot.sources import total_rankings as totals
        from ournotes_bot.sources.player_observations import PlayerObservations

        history = totals.TotalRankingHistory(self.history.path, 'tracker', compressed=True, min_free_mb=0)
        self.totals.history = history
        reader = PlayerObservations(self.case.source)
        base = replace(self.snapshot(), received_ms=int(self.now * 1000), display_ranks=tuple(range(1, 101)))
        player = base.player_ids[1]
        skew = 3 * 60 * 60 * 1000
        late = replace(base, received_ms=base.received_ms + skew, http_date_ms=base.server_ms + skew,
                       scores=(base.scores[0], base.scores[0], *base.scores[2:]),
                       display_ranks=(1, 1, *base.display_ranks[2:]))
        early = replace(base, fetched_ms=base.fetched_ms + 300_000, server_ms=base.server_ms + 300_000,
                        received_ms=base.received_ms + 300_000)
        for item in (late, early):
            self.assertEqual(history.record(self.event, item), 'valid')
        with patch.object(totals, 'decode', wraps=totals.decode) as decode:
            latest = reader.latest(self.event)
        decode.assert_called_once()
        self.assertEqual((latest.stamp, latest.rows[player].rank, latest.rows[player].score),
                         (late.fetched_ms + skew, 1, late.scores[1]))
        frames = reader.read(self.event, players={player})
        self.assertEqual([(f.stamp, f.rows[player].rank) for f in frames],
                         [(early.fetched_ms, 2), (late.fetched_ms + skew, 1)])

    def test_latest_accepts_legacy_json_and_validates_selected_full_payload(self):
        import json
        import sqlite3

        from ournotes_bot.sources.moenotes_events import SourceError
        from ournotes_bot.sources import total_rankings as totals

        snapshot = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, snapshot), 'valid')
        with sqlite3.connect(self.history.path) as db:
            payload = json.loads(db.execute('SELECT payload FROM samples').fetchone()[0])
            del payload['player_details']
            db.execute('UPDATE samples SET payload=?', (json.dumps(payload),))
        with patch.object(totals, '_snapshot_text', wraps=totals._snapshot_text) as full_payload:
            self.assertEqual(self.history.latest(self.event).scores, snapshot.scores)
        self.assertEqual(full_payload.call_count, 2)  # Legacy layout plus selected full validation.
        with sqlite3.connect(self.history.path) as db:
            payload['player_details'] = [{'invalid_detail': 1}] * 100
            db.execute('UPDATE samples SET payload=?', (json.dumps(payload),))
        with self.assertRaisesRegex(SourceError, 'total_history_unavailable'):
            self.history.latest(self.event)

    def test_latest_wide_headers_do_not_parse_every_full_payload(self):
        import random
        import string

        from ournotes_bot.sources import total_rankings as totals

        history = totals.TotalRankingHistory(self.history.path, 'tracker', compressed=True, min_free_mb=0)
        rng = random.Random(204)
        for _ in range(24):
            self.now += 300
            names = tuple(''.join(rng.choices(string.ascii_letters, k=80)) for _ in range(100))
            snapshot = replace(self.snapshot(), player_names=names, received_ms=int(self.now * 1000))
            self.assertEqual(history.record(self.event, snapshot), 'valid')
        with (patch.object(totals, '_snapshot_text', wraps=totals._snapshot_text) as inflate,
              patch.object(totals, 'decode_json', wraps=totals.decode_json) as parse):
            latest = history.latest(self.event)
        inflate.assert_called_once()
        self.assertEqual(sum('"player_details":' in call.args[0] for call in parse.call_args_list), 1)
        self.assertEqual(latest.player_names, names)

    def test_history_writer_can_commit_during_decode_and_reader_retries_conflict(self):
        from concurrent.futures import ThreadPoolExecutor

        from ournotes_bot.sources import total_rankings as totals

        first = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, first), 'valid')
        self.now += 300
        second = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, second), 'valid')
        conflicting = replace(first, scores=(first.scores[0] + 1, *first.scores[1:]))
        decode = totals.decode
        commits = []
        with ThreadPoolExecutor(max_workers=1) as pool:
            def write_during_decode(payload):
                if not commits:
                    commits.append(pool.submit(self.history.record, self.event, conflicting).result(timeout=3))
                return decode(payload)

            with (patch.object(totals, 'decode', side_effect=write_during_decode),
                  patch.object(totals, '_HISTORY_BATCH', 1)):
                view = self.history.read(self.event, (1,), max_points=3)
        self.assertEqual(commits, ['conflict'])
        self.assertEqual(view.total, 3)
        self.assertEqual([point.time_ms for point in view.points], [second.fetched_ms])
        self.assertTrue(view.points[0].break_before)

    def test_total_history_cooperates_with_entry_deadline(self):
        from ournotes_bot.sources import total_rankings as totals

        for _ in range(2):
            self.now += 300
            self.assertEqual(self.history.record(
                self.event, replace(self.snapshot(), received_ms=int(self.now * 1000))), 'valid')
        decode = totals.decode
        clock = [0]
        calls = []

        def advance_during_read(payload):
            calls.append(payload)
            if len(calls) == 2:  # The first decode belongs to latest().
                clock[0] = 12
            return decode(payload)

        with (patch.object(self.case.source, 'monotonic', side_effect=lambda: clock[0]),
              patch.object(totals, 'decode', side_effect=advance_during_read)):
            answer = self.case.ask('id4 总榜')
        self.assertIsNotNone(answer.total)
        self.assertFalse(answer.total_history.points)
        self.assertIn('时间预算', answer.total_history.warning)
        self.assertEqual(len(calls), 2)

    def test_total_history_stops_when_query_gate_cancels(self):
        import asyncio
        import threading

        from ournotes_bot.application.replies import QueryGate
        from ournotes_bot.domain.query_cancellation import thread_cancel_event
        from ournotes_bot.sources import total_rankings as totals

        for _ in range(2):
            self.now += 300
            self.assertEqual(self.history.record(
                self.event, replace(self.snapshot(), received_ms=int(self.now * 1000))), 'valid')
        entered = threading.Event()
        signal_seen = []
        calls = []
        decode = totals.decode

        def pause_during_read(payload):
            calls.append(payload)
            if len(calls) == 2:
                entered.set()
                signal_seen.append(thread_cancel_event.get().wait(2))
            return decode(payload)

        async def run():
            gate = QueryGate(1, 0)
            query = asyncio.create_task(gate.run(self.case.ask, 'id4 总榜'))
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            query.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await query
            self.assertEqual(gate._pending, 0)

        with patch.object(totals, 'decode', side_effect=pause_during_read):
            asyncio.run(run())
        self.assertEqual(signal_seen, [True])
        self.assertEqual(len(calls), 2)

    def test_total_history_budget_sort_and_gap_use_corrected_times(self):
        from ournotes_bot.sources import total_rankings as totals

        base = replace(self.snapshot(), received_ms=int(self.now * 1000))
        # Raw order is corrected, quarantined, base. Plot order starts with base.
        skew = 120_000
        later = replace(base, fetched_ms=base.fetched_ms - skew, server_ms=base.server_ms - skew,
                        received_ms=base.received_ms + 300_000, http_date_ms=base.server_ms + 300_000)
        bad = replace(base, fetched_ms=base.fetched_ms - 60_000, server_ms=base.server_ms - skew,
                      received_ms=base.received_ms + 150_000)
        self.assertEqual(self.history.record(self.event, later), 'valid')
        self.assertEqual(self.history.record(self.event, bad), 'clock_unknown')
        self.assertEqual(self.history.record(self.event, base), 'valid')
        self.now += 600
        final = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, final), 'valid')
        with patch.object(self.history, 'clock', return_value=final.fetched_ms / 1000):
            self.history.failure(self.event, 'offline')

        with patch.object(totals, 'decode', side_effect=AssertionError('budget decoded a payload')):
            over_budget = self.history.read(self.event, (100, 1), max_points=2)
        self.assertEqual(over_budget.total, 3)
        self.assertFalse(over_budget.points)
        self.assertIn('超出绘图预算', over_budget.warning)
        view = self.history.read(self.event, (100, 1), max_points=4)
        self.assertEqual(view.total, 4)
        self.assertEqual([point.time_ms for point in view.points],
                         [base.fetched_ms, base.fetched_ms + 300_000, final.fetched_ms])
        self.assertEqual([point.break_before for point in view.points], [False, True, True])
        self.assertEqual(view.points[1].scores, (base.score(100), base.score(1)))
        self.assertEqual(view.points[1].received_ms, later.received_ms)
        self.assertIn('冲突观测已排除', view.warning)
        self.assertIn('按 HTTP Date', view.warning)
        original_db = self.history.path.read_bytes()
        self.assertEqual(self.history.build_projection(), 4)
        self.assertEqual(self.history.path.read_bytes(), original_db)
        with patch.object(totals, 'decode', side_effect=AssertionError('valid projection decoded raw')):
            self.assertEqual(self.history.read(self.event, (100, 1), max_points=4), view)
            wrong_source = self.history.read(replace(self.event, source='open'), (100, 1))
        self.assertIn('暂不可用', wrong_source.warning)
        self.assertFalse(wrong_source.points)

    def test_projection_tracks_raw_conflict_and_ignores_stale_rows(self):
        import json
        import sqlite3

        from ournotes_bot.sources import total_rankings as totals

        first = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, first), 'valid')
        self.assertEqual(self.history.build_projection(), 1)
        conflict = replace(first, scores=(first.scores[0] + 1, *first.scores[1:]))
        self.assertEqual(self.history.record(self.event, conflict), 'conflict')
        self.now += 300
        second = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, second), 'valid')
        with patch.object(totals, 'decode', side_effect=AssertionError('record did not update projection')):
            view = self.history.read(self.event, (1,))
        self.assertEqual(view.total, 3)
        self.assertEqual([p.time_ms for p in view.points], [second.fetched_ms])
        self.assertTrue(view.points[0].break_before)

        self.now += 300
        older_writer_sample = replace(self.snapshot(), received_ms=int(self.now * 1000))
        with patch.object(self.history, '_update_projection', return_value=None):
            self.assertEqual(self.history.record(self.event, older_writer_sample), 'valid')
        with sqlite3.connect(self.history.projection_path) as db:
            db.execute("UPDATE score_points SET point='[]' WHERE stamp=?", (second.fetched_ms,))
        with patch.object(totals, 'decode', wraps=totals.decode) as decoded:
            view = self.history.read(self.event, (1,))
        self.assertEqual(decoded.call_count, 2)
        self.assertEqual([p.time_ms for p in view.points], [second.fetched_ms, older_writer_sample.fetched_ms])

        # A cached point cannot cover a corrupted original even at the same key.
        with sqlite3.connect(self.history.path) as db:
            payload = json.loads(db.execute('SELECT payload FROM samples WHERE stamp=?',
                                            (first.fetched_ms,)).fetchone()[0])
            payload['source'] = 'wrong'
            db.execute('UPDATE samples SET payload=? WHERE stamp=?',
                       (json.dumps(payload), first.fetched_ms))
        self.assertIn('暂不可用', self.history.read(self.event, (1,)).warning)

    def test_interrupted_projection_build_preserves_previous_cache(self):
        from ournotes_bot.sources import total_rankings as totals

        snapshot = replace(self.snapshot(), received_ms=int(self.now * 1000))
        self.assertEqual(self.history.record(self.event, snapshot), 'valid')
        self.assertEqual(self.history.build_projection(), 1)
        previous = self.history.projection_path.read_bytes()
        decode = totals.decode

        def change_raw(payload):
            self.history.failure(self.event, 'offline')
            return decode(payload)

        with patch.object(totals, 'decode', side_effect=change_raw):
            with self.assertRaisesRegex(ValueError, 'source changed'):
                self.history.build_projection()
        self.assertEqual(self.history.projection_path.read_bytes(), previous)


if __name__ == '__main__':
    unittest.main()
