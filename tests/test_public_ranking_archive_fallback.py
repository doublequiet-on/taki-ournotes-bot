from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest

from ournotes_bot.commands import resolve_command
from ournotes_bot.domain.regions import CURRENT_REGION, REGIONS
from ournotes_bot.query.event_cutoff_query import execute_cutoff, parse_cutoff
from ournotes_bot.sources.haneoka.event_cutoffs import decode_event
from ournotes_bot.sources.haneoka.total_history import TotalArchive
from ournotes_bot.sources.player_observations import PlayerObservations

START, END, OBS = 1795932000000, 1796709599000, 1797141569257


class PublicArchiveFallbackTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {'region':'tw', 'events':[{
            'id':'7', 'startAtMs':START, 'endAtMs':END, 'status':'result', 'totalRankingEnabled':True,
            'challenges':[{'id':str(i), 'musicId':str(100000+i), 'enabled':True, 'status':'archived',
                           'startAtMs':START, 'endAtMs':END} for i in range(20,23)],
        }]}
        remote = decode_event(self.catalog['events'][0], 'tw')
        self.saved_song = replace(remote, start_ms=None)
        self.saved_total = remote
        self.calls = Counter()
        self.no_board = set()
        self.ar = TotalArchive(clock=lambda: OBS/1000+3, monotonic=lambda: 0, fetch=self.fetch)
        history = SimpleNamespace(active='haneoka', events=lambda region:(self.saved_song,),
            writer=SimpleNamespace(events=lambda r:(self.saved_song,)), latest=self.no_local, stores={})
        totals = SimpleNamespace(history=SimpleNamespace(events=lambda r:(self.saved_total,),
                                 latest=self.no_local), archive=self.ar, connected=True)
        self.source=SimpleNamespace(history=history,total_rankings=totals,foreground=nullcontext,
                                    deadline=lambda: 12,monotonic=lambda: 0)
        self.source.player_observations=PlayerObservations(self.source)
        self.source.player_observations._local=self.no_local
        self.repo=SimpleNamespace(event_cutoffs=self.source)

    def no_local(self, *a, **kw):
        raise AssertionError('unverified local record must not be read')

    def fetch(self, url, *_args, **_kw):
        self.calls[url]+=1
        if url.endswith('/events/archive'):
            payload=self.catalog
        else:
            section=url.split('/tw/events/7/')[-1]
            if section in self.no_board:
                return 503,b'{"error":{"kind":"unavailable"}}',{}
            total = section == 'total/latest'
            if not total and section not in {f'challenges/{n}/ranking' for n in range(20,23)}:
                raise AssertionError(url)
            payload={'region':'tw','eventId':'7','provider':'official','snapshotId':section,'stale':True,
                     'observedAtMs':OBS,'fetchedAtMs':OBS,'serverTimeMs':OBS,
                     'rows':[{'rank':n,'profileId':str(55500000000+n),'score':20_000_000-n,
                              'scoreExact': str(20_000_000-n)} for n in range(1,101)]}
            if not total:
                payload['challengeId']=section.split('/')[1]
        return 200,json.dumps(payload).encode(),{}

    def test_default_hk_command_uses_independent_archive_for_all_four_boards(self):
        token = CURRENT_REGION.set(REGIONS['tw'])
        try:
            answer = resolve_command('/查榜线 id7', self.repo).cutoff
        finally:
            CURRENT_REGION.reset(token)
        self.assertEqual(answer.status,'success',answer.message)
        self.assertTrue(answer.historical)
        self.assertIsNotNone(answer.total)
        self.assertEqual([b.song.challenge_id for b in answer.boards], ['20','21','22'])
        self.assertEqual(answer.total.score(1),19_999_999)
        self.assertIn('不拼接本地历史', answer.text)
        self.assertEqual(len(self.calls),5)

    def test_missing_one_board_does_not_block_the_others(self):
        self.no_board.add('challenges/21/ranking')
        answer=execute_cutoff(parse_cutoff('hk id7'),self.repo)
        self.assertEqual(answer.status,'success',answer.message)
        self.assertEqual([b.song.challenge_id for b in answer.boards], ['20','22'])
        self.assertTrue(answer.missing)

    def test_known_time_conflict_still_requires_explicit_scope(self):
        self.saved_song=replace(self.saved_total,start_ms=START+1)
        answer=execute_cutoff(parse_cutoff('hk id7'),self.repo)
        self.assertEqual(answer.status,'data_unavailable')
        self.assertIn('请分开查询',answer.message)
        self.assertFalse(self.calls)

    def test_incomplete_remote_time_does_not_weaken_join(self):
        self.catalog['events'][0]['startAtMs']=None
        answer=execute_cutoff(parse_cutoff('hk id7'),self.repo)
        self.assertEqual(answer.status,'data_unavailable')
        self.assertIn('请分开查询',answer.message)
        self.assertEqual(len(self.calls),1)

    def test_rendered_partial_reply_discloses_missing_board_with_or_without_image(self):
        from unittest.mock import patch
        from ournotes_bot.application.replies import render_prepared

        self.no_board.add('challenges/21/ranking')
        result = resolve_command('/查榜线 hk id7', self.repo)
        answer = result.cutoff
        self.assertIn('歌曲 ID 100021  暂无可核对的归档观测', answer.text)
        self.assertEqual(answer.source_label, 'Haneoka 公开归档')
        with patch('ournotes_bot.sources.haneoka.game_assets.asset_bytes', return_value=None), \
                patch('ournotes_bot.rendering.event_cutoff_visuals.load_artwork', return_value={}):
            prepared = render_prepared(answer.text, result, self.repo, 'zh')
            self.assertTrue(prepared.image)
            self.assertFalse(prepared.pages)
            self.assertIn(answer.missing[0], prepared.text)
            with patch('ournotes_bot.rendering.ranking_layout.render', side_effect=ValueError('render failure')):
                fallback = render_prepared(answer.text, result, self.repo, 'zh')
            self.assertEqual(fallback.text, prepared.text)
            self.assertFalse(fallback.image)

    def test_only_total_available_keeps_missing_songs_and_archive_notice(self):
        self.no_board.update(f'challenges/{n}/ranking' for n in range(20, 23))
        answer = execute_cutoff(parse_cutoff('hk id7'), self.repo)
        self.assertEqual(answer.status, 'success')
        self.assertIsNotNone(answer.total)
        self.assertFalse(answer.boards)
        self.assertTrue(all(note in answer.text for note in answer.missing))
        self.assertIn('不拼接本地历史', answer.text)
