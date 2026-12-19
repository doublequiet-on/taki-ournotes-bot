"""Information queries share captured facts through rendering and continuation."""
import tempfile
import unittest
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from ournotes_bot.commands import handle_command, resolve_command
from ournotes_bot.data import SongRepository
from ournotes_bot.platforms.qq.qq import (
    DeliveryCursor, _deliver_reply, _expand_replies, _prepare_followup, _prepare_reply,
)
from ournotes_bot.query.contracts.info import InfoAnswer, InfoRow, InfoSchedule, InfoView, info_text
from ournotes_bot.query.continuation import parse_operation
from ournotes_bot.rendering.info_layout import InfoPage


class InfographicPipelineTests(unittest.TestCase):
    def test_guide_aggregates_different_quantities_and_keeps_loop_separate(self):
        from ournotes_bot.domain.activity_guide import guide_achievements, FIXED, LOOP

        def award(item, amount, threshold=None):
            return {'sourceTable': FIXED if threshold else LOOP, 'reward': {
                'resourceType': 1, 'kind': 'Item', 'resourceId': item, 'count': amount, 'name': ['道具']},
                'raw': {'_eventId': 8, '_eventPoint': threshold,
                        '_loopStartEventPoint': 2_000_000, '_loopEventPoint': 1_000_000}}

        event = {'id': '8', 'rewards': [award(28, 200, 675000), award(28, 40, 330000), award(28, 60, 375000),
                                        award(73, 400000, 2000000), award(73, 100000)]}
        awards, loops = guide_achievements(event)
        self.assertEqual(awards[0][1:], (300, (330000, 375000, 675000)))
        self.assertEqual(awards[1][1:], (400000, (2000000,)))
        self.assertEqual((loops[0].first_pt, loops[0].reward.count), (3000000, 100000))
        event['id'] = '7'
        with self.assertRaises(ValueError):
            guide_achievements(event)

    def test_trial_route_uses_mission_modes_and_the_exact_released_version(self):
        from ournotes_bot.domain.trial_route import trial_steps

        def song(key, level, published, diff=3):
            return {'musicId': key, 'musicTitle': ['同名曲'], 'publishedAt': [published], 'bandId': 1,
                    'musicType': 1, 'gekisou': {'missionTypes': [3, 1, 2]}, 'difficulty': [
                        {'scoreId': key*100+diff, 'difficulty': diff, 'playLevel': level, 'noteCount': 400,
                         'publishedAt': [published]}]}

        def stage(level, kind):
            mode = 'gekiso' if kind in ('gekiso-score', 'just', 'gekiso-combo', 'luck') else 'live'
            if level == 3 and kind in ('life', 'combo'):
                mode = 'trial'
            return {'eventId': 8, 'level': level, 'mode': mode, 'ex': level == 3,
                    'minimumDifficulty': 2, 'minimumLevel': 0, 'bandId': 0, 'musicType': 0,
                    'objective': {'kind': kind, 'target': 1000 if kind == 'life' else 1,
                                  'fullCombo': kind == 'combo'}}

        kinds = ('score', 'life', 'judgement', 'combo', 'gekiso-score', 'just', 'gekiso-combo', 'luck')
        event = {'id': '8', 'startAt': [1000]}
        master = {'songs': {'1': song(1, 15, 1100, 2), '2': song(2, 24, 990), '3': song(3, 18, 1001)},
                  'trialMusic': [{'eventId': 8, 'liveMusicId': key, 'musicType': 1} for key in (1, 2)],
                  'trialMissions': [stage(i, kind) for i in (1, 2, 3) for kind in kinds]}
        normal, ex = trial_steps(master, event)
        self.assertEqual((normal.first, normal.last, normal.plays[0].song_id), (1, 2, 2))
        self.assertEqual([(p.song_id, p.trial) for p in ex.plays], [(1, True), (2, False)])
        self.assertEqual(ex.plays[0].conditions, ('FC', 'LIFE ≥ 1,000'))
        master['songs']['4'] = song(4, 15, 990)
        other = master['songs']['4']['difficulty'][0]
        other['noteCount'] = None
        self.assertEqual(trial_steps(master, event), (normal, ex))
        del other['noteCount']
        self.assertEqual(trial_steps(master, event), (normal, ex))
        judgement = next(r for r in master['trialMissions']
                         if r['ex'] and r['objective']['kind'] == 'judgement')
        judgement['mode'] = 'trial'
        for grade, text in ((2, 'BAD及以下≤1'), (3, 'GOOD及以下≤1')):
            judgement['objective']['judgement'] = grade
            self.assertIn(text, trial_steps(master, event)[1].plays[0].conditions)
        master['songs']['2']['gekisou']['missionTypes'] = [1, 1, 3]
        self.assertFalse(trial_steps(master, event))
        master['trialMissions'].pop()
        with self.assertRaises(ValueError):
            trial_steps(master, event)

    def test_guide_stickers_and_banners_are_event_and_region_specific(self):
        from ournotes_bot.sources.haneoka.activity_infographic import InfographicData
        from ournotes_bot.sources.haneoka.catalog_assets import is_catalog_asset
        from ournotes_bot.sources.haneoka.guide_extras import guide_extras

        root = '/assets/intl/Assets/AddressableResources/'
        banner = root+'Gacha/Banner/gacha_banner_00026'
        link = {'id': '26', 'image': banner+'.png', 'startAt': [1000], 'endAt': [2000]}
        variants = {k: banner+f'({k}).png' for k in ('zh-Hant', 'ko', 'en')}
        pool = dict(link, imageVariants={link['image']: variants})
        event = {'id': '7', 'eventType': 1, 'title': ['光'], 'startAt': [1000], 'recruitments': [link]}
        path = root+'Image/Degree/Event/01_00007/degree_event_100071_07.png'
        sticker = {'stickerId': 121, 'degreeType': 4, 'image': path, 'releasedAt': [1000],
                   'name': ['[ステッカー]光/同名曲 TOP5000']}
        entries = {'121': sticker, '122': dict(sticker, stickerId=122, releasedAt=[1010]),
                   '123': dict(sticker, stickerId=123, image=path.replace('/intl/', '/jp/'))}
        identity = {'server': 'intl', 'releaseId': 'r-'+'a'*20}
        master = {'songs': {'100071': {'musicTitle': ['同名曲']}}}
        data = InfographicData(event, None, (), master, identity, {})
        result = guide_extras(data, Mock(side_effect=[{'entries': entries}, pool]), Mock())
        self.assertEqual(result.ranks, {(100071, 5000): path})
        for code, lang in (('en', 'en'), ('tw', 'zh-Hant'), ('kr', 'ko')):
            url = data.image(result.banners['26', code])
            self.assertIn(variants[lang], url)
            self.assertTrue(is_catalog_asset(url))
            self.assertFalse(is_catalog_asset(url.replace('/intl/', '/jp/')))
            self.assertFalse(is_catalog_asset(url.replace(f'({lang})', '(other)')))
        pending = guide_extras(data, Mock(side_effect=[OSError(), dict(pool, id='27')]), Mock())
        self.assertTrue(pending.pending)
        self.assertFalse(pending.banners)
        self.assertFalse(pending.ranks)

    def test_guide_upgrade_keeps_complete_jpeg_until_replacement_and_preserves_png(self):
        from ournotes_bot.application.activity_infographic import ActivityInfographic
        from ournotes_bot.sources.activity_infographic_store import ActivityPeriod
        from ournotes_bot.sources.haneoka.activity_infographic import InfographicData, ScoreUnavailable

        period = ActivityPeriod('7', '挑战', 100000, 200000)
        live = Mock(foreground_active=False)
        live.event.return_value = SimpleNamespace(event_id='7', title='挑战', start_ms=100000, end_ms=200000,
                                                 songs=(), metadata_version='r1')
        data = InfographicData({}, None, (), None, {'server': 'jp'}, {})
        source = Mock()
        source.capture.side_effect = [ScoreUnavailable(data), data]
        old, new = b'\xff\xd8old\xff\xd9', b'\xff\xd8new\xff\xd9'
        with tempfile.TemporaryDirectory() as directory:
            clock = Mock(return_value=210)
            worker = ActivityInfographic(SimpleNamespace(event_cutoffs=live), source=source, directory=directory,
                                         clock=clock, render=Mock(return_value=new))
            store = worker.store
            store.observe(period)
            (store.directory / period.image_name).write_bytes(old)
            self.assertFalse(store.current_layout(period))
            self.assertEqual(worker.refresh()['code'], 'incomplete')
            self.assertEqual(store.image(period), old)
            self.assertEqual(worker.refresh()['code'], 'cached')
            clock.return_value += 901
            self.assertEqual(worker.refresh()['code'], 'ready')
            self.assertEqual(store.image(period), new)
            self.assertTrue(store.current_layout(period))
            store.layout.unlink()
            png = b'\x89PNG\r\n\x1a\nimageIEND\xaeB\x60\x82'
            store.publish(period, png)
            self.assertEqual(worker.refresh()['code'], 'cached')
            self.assertEqual(store.image(period), png)
            self.assertEqual(source.capture.call_count, 2)

    def test_rescheduled_event_keeps_last_image_until_confirmed_opening(self):
        from ournotes_bot.application.activity_infographic import ActivityInfographic
        from ournotes_bot.sources.activity_infographic_store import ActivityPeriod
        from ournotes_bot.sources.haneoka.activity_infographic import InfographicData

        with tempfile.TemporaryDirectory() as directory:
            live = Mock(foreground_active=False)
            live.event.return_value = SimpleNamespace(
                event_id='8', server='tw', title='圣夜华灯下，迷途的孩子们', start_ms=1796785200000,
                end_ms=1797573599000, songs=(), metadata_version='fixture')
            event = dict(id='8', title=['聖なる灯の下、迷い子たちは'], eventType=2)
            source = Mock()
            source.capture.return_value = InfographicData(
                event, None, (), None, {'server': 'intl', 'releaseId': 'fixture'}, {})
            now = Mock(return_value=1796790000)
            worker = ActivityInfographic(SimpleNamespace(event_cutoffs=live), directory=directory,
                                         source=source, render=Mock(return_value=b'\xff\xd8new\xff\xd9'), clock=now)
            store = worker.stores['tw']
            previous = ActivityPeriod('7', '旧活动', 1795932000000, 1796709599000, 'tw')
            store.publish(previous, b'\xff\xd8old\xff\xd9')
            store.observe(previous)
            for _ in range(2):
                self.assertEqual(worker.refresh(server='tw')['code'], 'empty')
                self.assertEqual(store.period(), previous)
                self.assertEqual(store.lookup(now=now())[1], b'\xff\xd8old\xff\xd9')
            source.capture.assert_called_once()
            now.return_value = 1796796000
            self.assertEqual(worker.refresh(server='tw')['code'], 'ready')
            self.assertEqual(store.period().event_id, '8')
            self.assertEqual(worker.render.call_args.args[0].start, 1796796000000)

    def test_support_card_can_be_a_pt_milestone_without_an_exchange(self):
        from ournotes_bot.domain.activity_guide import FIXED, SUPPORT
        from ournotes_bot.rendering.guide_rewards import rewards

        item = dict(resourceType=SUPPORT, resourceId=77, count=1, rarity=3)
        event = dict(id='8', rewards=[dict(sourceTable=FIXED, raw={'_eventId': 8, '_eventPoint': 50000},
                                          reward=item)])
        canvas = Mock(y=0)
        canvas.data = SimpleNamespace(event=event, exchange=None, extras=SimpleNamespace(ticket=None))
        with patch('ournotes_bot.rendering.guide_rewards.wash'), patch('ournotes_bot.rendering.guide_rewards.fit'):
            rewards(canvas)
        self.assertIn('累计 PT', [call.args[2] for call in canvas.text.call_args_list])
        canvas.art.assert_not_called()

    def test_guide_render_keeps_public_rewards_when_illustration_and_scoring_are_pending(self):
        from io import BytesIO
        from PIL import Image
        from ournotes_bot.domain.query_images import PRIVATE_IMAGE_BYTES
        from ournotes_bot.rendering.activity_infographic import render_infographic
        from ournotes_bot.sources.activity_infographic_store import ActivityPeriod
        from ournotes_bot.sources.haneoka.activity_infographic import InfographicData

        prefix = '/assets/intl/Assets/AddressableResources/'
        period = ActivityPeriod('8', '长标题测试'*8, 1796796000000, 1797573599000, 'en')
        event = {'id': '8', 'title': [period.title], 'eventType': 2,
                 'backgroundImage': prefix+'Image/Event/08/Top/event_top_01_0008.png',
                 'image': prefix+'Image/Event/08/Banner/event_banner_01_0008.png',
                 'rewards': [{'sourceTable': 'MasterEventAchievementReward',
                              'raw': {'_eventId': 8, '_eventPoint': 900000},
                              'reward': {'resourceType': 1, 'resourceId': 1, 'count': 45,
                                         'image': prefix+'Item/common/item_icon_star.png'}}]}
        load = Mock(return_value=None)
        data = InfographicData(event, None, (), None, {'server': 'intl', 'releaseId': 'r-'+'f'*20}, {})
        image = render_infographic(period, data, load=load)
        self.assertLessEqual(len(image), PRIVATE_IMAGE_BYTES)
        self.assertEqual(load.call_count, 3)
        with Image.open(BytesIO(image)) as result:
            self.assertEqual((result.format, result.width), ('JPEG', 1080))
            result.verify()

    def test_scoreless_guides_omit_simulation_status_from_image(self):
        from ournotes_bot.domain.info_catalog import CHALLENGE_EVENT, TRIAL_EVENT
        from ournotes_bot.rendering.activity_infographic import _teams

        for event_type in (CHALLENGE_EVENT, TRIAL_EVENT):
            for tracks in ((), (object(),)):
                with self.subTest(event_type=event_type, has_tracks=bool(tracks)):
                    canvas = Mock()
                    canvas.data.scores = ()
                    canvas.data.event = {'eventType': event_type, 'musicRankingDisabled': False}
                    _teams(canvas, tracks)
                    self.assertEqual(canvas.method_calls, [])

    def test_scoring_process_uses_activity_directory_when_system_temp_is_unavailable(self):
        import hashlib
        import sys

        from ournotes_bot.sources.haneoka import activity_infographic as infographic
        from ournotes_bot.sources.errors import ChartDataError

        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / 'activity-infographic'
            directory.mkdir()
            # A real child process exchanges JSON through the same handles as Node.
            runner = Path(root) / 'activity_infographic_engine.cjs'
            runner.write_text("import json, sys\npayload = json.load(sys.stdin)\n"
                              "if payload.get('fail'): sys.exit(2)\n"
                              "json.dump([payload['eventId']], sys.stdout)\n", encoding='utf-8')
            wasm = b'fixture engine'
            checksum = hashlib.sha256(wasm).hexdigest()
            fetch = Mock(return_value=(wasm, {}))
            with (patch.dict('os.environ', {'OURNOTES_INFOGRAPHIC_NODE': sys.executable}),
                  patch.object(infographic, '__file__', str(runner)),
                  patch.object(infographic, 'ENGINE_SHA256', checksum),
                  patch.object(tempfile, 'tempdir', None),
                  patch.object(tempfile, '_get_default_tempdir', side_effect=FileNotFoundError('No usable temporary directory'))):
                self.assertEqual(infographic.run_engine({'eventId': 6}, directory, fetch), [6])
                with self.assertRaisesRegex(ChartDataError, 'activity scoring failed'):
                    infographic.run_engine({'fail': True}, directory, fetch)
            self.assertEqual(list(directory.iterdir()), [directory / (checksum + '.wasm')])
            fetch.assert_called_once()

    def test_engine_fallback_requires_verified_previous_file_and_transport_failure(self):
        import hashlib
        from ournotes_bot.sources.errors import ChartDataError
        from ournotes_bot.sources.haneoka import activity_infographic as infographic

        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            previous = b'previous verified version'
            checksum = hashlib.sha256(previous).hexdigest()
            file = directory / (checksum + '.wasm')
            offline = Mock(side_effect=ChartDataError('Haneoka HTTP 404'))
            with patch.object(infographic, 'PREVIOUS_ENGINE_SHA256', checksum):
                file.write_bytes(previous)
                self.assertEqual(infographic._engine_file(directory, offline), file)
                with self.assertRaisesRegex(ChartDataError, 'checksum mismatch'):
                    infographic._engine_file(directory, Mock(return_value=(b'invalid', {})))
                file.write_bytes(b'corrupt')
                with self.assertRaisesRegex(ChartDataError, 'HTTP 404'):
                    infographic._engine_file(directory, offline)

    def test_four_regions_share_only_matching_inputs_and_never_read_another_manifest(self):
        from ournotes_bot.application.activity_infographic import ActivityInfographic
        from ournotes_bot.application.replies import prepare_reply
        from ournotes_bot.domain.regions import CURRENT_REGION, REGIONS
        from ournotes_bot.sources.haneoka.activity_infographic import InfographicData, ScoreUnavailable

        def event(server, deadline):
            return SimpleNamespace(server=server, event_id='5', title='活动', start_ms=100_000,
                                   end_ms=250_000 if server == 'en' else 200_000,
                                   songs=(), metadata_version='fixture')

        def capture(period, songs):
            data = InfographicData({}, None, (), None, {'server': REGIONS[period.server].catalog}, {})
            if period.server == 'jp':
                raise OSError('unavailable')
            if period.server == 'en':
                raise ScoreUnavailable(data)
            return data

        def render(period, data, load):
            return b'\xff\xd8' + period.server.encode() + b'\xff\xd9'

        live = Mock(foreground_active=False)
        live.event.side_effect = event
        source = Mock()
        source.capture.side_effect = capture
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'OURNOTES_RUNTIME_DATA_DIR': directory}):
            worker = ActivityInfographic(SimpleNamespace(event_cutoffs=live), source=source,
                                         clock=lambda: 150, render=render)
            result = worker.refresh_all()
            self.assertEqual({code: row['code'] for code, row in result['regions'].items()},
                             {'jp': 'failed', 'tw': 'ready', 'kr': 'ready', 'en': 'preview'})
            self.assertEqual(source.capture.call_count, 3)
            self.assertEqual(result['code'], 'partial')
            from ournotes_bot.application.operations_runtime import RuntimeOperations
            tasks = Mock()
            tasks.refresh_activity_infographic.return_value = result
            self.assertEqual(RuntimeOperations(SimpleNamespace(runtime_tasks=tasks)).rebuild_infographic({})['_state'],
                             'partial')
            tasks.refresh_activity_infographic.assert_called_once_with(rebuild=True)
            token = CURRENT_REGION.set(REGIONS['kr'])
            try:
                korea = prepare_reply('/一图流', None, None)
                self.assertIn(b'kr', korea.image)
                self.assertIn(b'tw', prepare_reply('/一图流 港服', None, None).image)
                english = prepare_reply('/一图流 en', None, None)
                self.assertIn(b'en', english.image)
                self.assertIn('preview', english.infographic_name)
                self.assertIsNone(prepare_reply('/一图流 日服', None, None).image)
                self.assertEqual(prepare_reply('/一图流', None, None).image, korea.image)
                self.assertEqual(prepare_reply('/一图流 hk kr', None, None).business_status, 'invalid_arguments')
                worker.store.remember_delivery('group', 'hash', english.infographic_name, english.image)
                self.assertEqual(worker.store.delivered_image('group', 'hash'), english.image)
                self.assertIsNone(worker.store.delivered_image('other', 'hash'))
                self.assertEqual(worker.refresh(server='en')['code'], 'preview')
                self.assertEqual(source.capture.call_count, 3)
                source.capture.side_effect = None
                source.capture.return_value = InfographicData({}, None, (), None, {'server': 'intl'}, {})
                self.assertEqual(worker.refresh(server='en', rebuild=True)['code'], 'ready')
                self.assertNotIn('preview', prepare_reply('/一图流 en', None, None).infographic_name)
                worker.stores['kr'].manifest.write_bytes(worker.stores['tw'].manifest.read_bytes())
                self.assertIsNone(prepare_reply('/一图流', None, None).image)
            finally:
                CURRENT_REGION.reset(token)

    def test_infographic_chart_failure_never_drops_release(self):
        from ournotes_bot.sources.errors import ChartDataError
        from ournotes_bot.sources.haneoka.activity_infographic import InfographicSource

        path = "/assets/intl/Assets/AddressableResources/Live/MusicScore/0121/0121_03.bytes"
        expert = dict(difficulty=3, difficultyName="expert", scoreId=10012103, file=path)
        master = {"songs": {"100121": dict(musicId=100121, difficulty=[expert])}}
        identity = dict(server="intl", releaseId="r-" + "a" * 20)
        fetch = Mock(side_effect=ChartDataError("offline"))
        source = InfographicSource(".", judged_times=Mock(), fetch=fetch)
        with self.assertRaisesRegex(ChartDataError, "offline"):
            source._chart(master, 100121, identity)
        fetch.assert_called_once_with("https://haneoka.org" + path + "?release=" + identity["releaseId"],
                                      2_000_000, 12)

    def test_international_guide_rejects_foreign_data_and_uses_the_local_notice_time(self):
        from ournotes_bot.domain.activity_guide import Window
        from ournotes_bot.domain.regions import REGIONS
        from ournotes_bot.rendering.activity_infographic import InfographicCanvas
        from ournotes_bot.sources.activity_infographic_store import ActivityPeriod
        from ournotes_bot.sources.errors import ChartDataError
        from ournotes_bot.sources.haneoka.activity_infographic import InfographicData, InfographicSource, event_display_period

        identity = {'server': 'jp', 'releaseId': 'r-' + 'a' * 20, 'sourceId': 'source',
                    'schema': 'haneoka-resource-release-identity-v1'}
        period = ActivityPeriod('8', '聖なる灯の下、迷い子たちは', 1796785200000, 1797573599000, 'kr')
        headers = {'x-haneoka-release-id': identity['releaseId'], 'x-haneoka-source-id': identity['sourceId']}
        source = InfographicSource('.', judged_times=Mock())
        with patch.object(source, '_get', return_value=(identity, headers)) as fetch:
            with self.assertRaisesRegex(ChartDataError, 'release identity'):
                source.capture(period, ())
            fetch.assert_called_once_with('/api/v1/servers/intl/release?projection=identity', 8192)
        data = InfographicData({}, None, (), None, dict(identity, server='intl'), {})
        with self.assertRaisesRegex(ChartDataError, 'foreign activity artwork'):
            data.image('/assets/jp/Assets/other.png')
        raw = Window('event', period.event_id, period.start, period.end)
        display = event_display_period(raw, 2, period.title, 'intl')
        self.assertEqual(event_display_period(raw, 2, period.title, 'jp'), raw)
        self.assertEqual(display.start_ms, 1796796000000)
        for code, hour in (('tw', '14'), ('kr', '15'), ('en', '06')):
            clock = SimpleNamespace(region=REGIONS[code])
            self.assertEqual(InfographicCanvas.date(clock, display.start_ms), f'2026-12-09 {hour}:00:00')

    def test_intl_tracker_conflict_waits_for_verified_capture_before_replacing_the_image(self):
        from dataclasses import replace
        from ournotes_bot.application.activity_infographic import ActivityInfographic
        from ournotes_bot.sources.activity_infographic_store import ActivityPeriod
        from ournotes_bot.sources.errors import ChartDataError
        from ournotes_bot.sources.moenotes_events import ACTIVITY_STALE_NOTE, EventSnapshot

        event = EventSnapshot('tw', '8', '本期', 'nowOn', None, None, (),
                              api_start_ms=1796785200000, api_end_ms=1797573599000)
        live = Mock(foreground_active=False)
        source = Mock()
        jpg = b'\xff\xd8new\xff\xd9'
        with tempfile.TemporaryDirectory() as directory:
            worker = ActivityInfographic(SimpleNamespace(event_cutoffs=live), source=source, directory=directory,
                                         clock=lambda: 1797000000, render=Mock(return_value=jpg))
            store = worker.stores['tw']
            last = ActivityPeriod('7', '上期', 1796000000000, 1796700000000, 'tw')
            store.publish(last, b'\xff\xd8old\xff\xd9')
            store.observe(last)
            for changes in ({'server': 'jp'}, {'source': 'haneoka'}, {'notes': (ACTIVITY_STALE_NOTE,)},
                            {'api_start_ms': None}, {'api_end_ms': event.api_start_ms},
                            {'end_ms': event.api_end_ms + 1}):
                live.event.return_value = replace(event, **changes)
                self.assertEqual(worker.refresh(server=live.event.return_value.server)['code'], 'pending')
            source.capture.assert_not_called()

            live.event.return_value = event
            source.capture.side_effect = [ChartDataError('activity detail identity not ready'), SimpleNamespace(event={})]
            with self.assertRaises(ChartDataError):
                worker.refresh(server='tw')
            self.assertEqual(store.period(), last)
            self.assertEqual(store.lookup()[1], b'\xff\xd8old\xff\xd9')
            self.assertEqual(worker.refresh(server='tw')['code'], 'ready')
            current = ActivityPeriod('8', '本期', event.api_start_ms, event.api_end_ms, 'tw')
            source.capture.assert_called_with(current, ())
            self.assertEqual(store.period(), current)
            self.assertEqual(store.lookup()[1], jpg)
            self.assertEqual(worker.refresh(server='tw')['code'], 'cached')
            self.assertEqual(source.capture.call_count, 2)

    def test_repeated_cards_share_art_and_keep_attribute_and_badge_on_top(self):
        from io import BytesIO
        from PIL import Image
        from ournotes_bot.rendering.haneoka_theme import game_assets
        from ournotes_bot.domain.regions import REGIONS
        from ournotes_bot.rendering.activity_infographic import InfographicCanvas

        images = {}

        def load(url, size):
            images[url] = Image.new('RGB', size, 'red' if url == 'attribute' else 'blue')
            return images[url]

        data = SimpleNamespace(image=lambda path: path, attribute=lambda value: 'attribute')
        canvas = InfographicCanvas(data, Mock(side_effect=load), REGIONS['tw'])
        self.addCleanup(canvas.image.close)
        card = {'rarity': 4, 'image': 'member', 'attribute': 1}
        with BytesIO() as stream:
            with Image.new('RGBA', (25, 22), 'lime') as badge:
                badge.save(stream, 'PNG')
            with game_assets(lambda name: stream.getvalue() if name == 'RarityIconCenter_SSR.png' else None):
                for x in (20, 220):
                    self.assertEqual(canvas.draw_card(card, x, 20, 108, 144, '成员 87'), '成员 87')
        with game_assets(lambda name: None):
            self.assertEqual(canvas.draw_card(card, 420, 20, 108, 144, '成员 87'), '成员 87 SSR')
        canvas.paint_artwork()
        self.assertEqual(canvas.load.call_count, 2)
        self.assertEqual(canvas.image.getpixel((513, 149))[:3], (0, 0, 255))
        for x in (20, 220):
            self.assertEqual(canvas.image.getpixel((x+16, 36))[:3], (255, 0, 0))
            self.assertEqual(canvas.image.getpixel((x+54, 92))[:3], (0, 0, 255))
            self.assertEqual(canvas.image.getpixel((x+93, 149))[:3], (0, 255, 0))
        for image in images.values():
            with self.assertRaises(ValueError):
                image.getpixel((0, 0))

    def test_cold_start_populates_the_latest_ended_activity(self):
        from ournotes_bot.application.activity_infographic import ActivityInfographic

        event = SimpleNamespace(event_id='5', title='测试活动', start_ms=100_000,
                                end_ms=200_000, songs=(), metadata_version='fixture')
        live = Mock(foreground_active=False)
        live.event.return_value = event
        repository = SimpleNamespace(event_cutoffs=live)
        jpg = b'\xff\xd8data\xff\xd9'
        render = Mock(return_value=jpg)
        source = Mock()
        with tempfile.TemporaryDirectory() as directory:
            worker = ActivityInfographic(repository, directory=directory, source=source,
                                         clock=lambda: 201, render=render)
            self.assertEqual(worker.refresh()['code'], 'ready')
            self.assertEqual(worker.store.lookup(now=201), ('日服 · 《测试活动》 · 已结束', jpg, 'success'))
            restarted = ActivityInfographic(repository, directory=directory, source=source,
                                            clock=lambda: 202, render=render)
            self.assertEqual(restarted.refresh()['code'], 'cached')
            render.assert_called_once()

    def test_schedule_correction_retries_until_the_new_image_and_period_are_published(self):
        from ournotes_bot.application.activity_infographic import ActivityInfographic

        event = SimpleNamespace(event_id='5', title='测试活动', start_ms=100_000,
                                end_ms=200_000, songs=(), metadata_version='fixture')
        live = Mock(foreground_active=False)
        live.event.return_value = event
        repository = SimpleNamespace(event_cutoffs=live)
        original = b'\xff\xd8original\xff\xd9'
        corrected = b'\xff\xd8corrected\xff\xd9'
        render = Mock(return_value=original)
        with tempfile.TemporaryDirectory() as directory:
            worker = ActivityInfographic(repository, directory=directory, source=Mock(),
                                         clock=lambda: 150, render=render)
            self.assertEqual(worker.refresh()['code'], 'ready')
            old_period = worker.store.period()
            event.end_ms = 300_000
            render.return_value = corrected
            with patch.object(worker.store, 'publish', side_effect=OSError('image write failed')):
                with self.assertRaises(OSError):
                    worker.refresh()
            self.assertEqual(worker.store.period(), old_period)
            self.assertEqual(worker.store.lookup(now=250), ('日服 · 《测试活动》 · 已结束', original, 'success'))

            with patch.object(worker.store, 'observe', side_effect=OSError('manifest write failed')):
                with self.assertRaises(OSError):
                    worker.refresh()
            self.assertEqual(worker.store.period(), old_period)
            self.assertEqual(worker.store.lookup(now=250)[1], original)
            self.assertEqual(worker.refresh()['code'], 'ready')
            self.assertEqual(worker.store.lookup(now=250), ('日服 · 《测试活动》 · 进行中', corrected, 'success'))
            self.assertEqual(worker.refresh()['code'], 'cached')

    def test_background_retry_stores_once_and_command_reads_the_saved_jpeg(self):
        from ournotes_bot.application.activity_infographic import ActivityInfographic
        from ournotes_bot.application.replies import prepare_reply, recognizes_message
        from ournotes_bot.sources.errors import ChartDataError

        with tempfile.TemporaryDirectory() as directory, patch.dict(
                'os.environ', {'OURNOTES_RUNTIME_DATA_DIR': directory}):
            now = round(time.time() * 1000)
            event = SimpleNamespace(event_id='5', title='测试活动', start_ms=now-60_000,
                                    end_ms=now+60_000, songs=(), metadata_version='fixture')
            live = Mock(foreground_active=False)
            live.event.return_value = event
            repository = SimpleNamespace(event_cutoffs=live)
            data = SimpleNamespace(event={})
            source = Mock()
            source.capture.side_effect = [ChartDataError('pending rewards'), data]
            jpg = b'\xff\xd8data\xff\xd9'
            render = Mock(return_value=jpg)
            worker = ActivityInfographic(repository, directory=directory, source=source, render=render)
            self.assertTrue(recognizes_message('/一图流'))
            with self.assertRaises(ChartDataError):
                worker.refresh()
            pending = prepare_reply('/一图流', None, None)
            self.assertEqual(pending.business_status, 'pending')
            self.assertEqual(worker.refresh()['code'], 'ready')
            self.assertEqual(worker.refresh()['code'], 'cached')
            self.assertEqual(source.capture.call_count, 2)
            self.assertEqual(prepare_reply('／一图流', None, None).image, jpg)
            self.assertEqual(prepare_reply('/一图流 jp', None, None).image, jpg)
            other = prepare_reply('/一图流 港服', None, None)
            self.assertIsNone(other.image)
            self.assertEqual(other.business_status, 'pending')
            self.assertIn('港澳台服', other.text)
            self.assertEqual(prepare_reply('/一图流 jp 1', None, None).business_status, 'invalid_arguments')
            self.assertEqual(source.capture.call_count, 2)
            self.assertEqual(worker.store.lookup(now=(now+61_000)/1000)[0], '日服 · 《测试活动》 · 已结束')
            render.assert_called_once()

            restarted = ActivityInfographic(repository, directory=directory, source=source, render=render)
            self.assertEqual(restarted.refresh()['code'], 'cached')
            source.capture.side_effect = ChartDataError('rebuild failed')
            with self.assertRaises(ChartDataError):
                restarted.refresh(rebuild=True)
            self.assertEqual(prepare_reply('/一图流', None, None).image, jpg)

            live.event.return_value = SimpleNamespace(**{**vars(event), 'event_id': '6', 'start_ms': now-1000})
            with self.assertRaises(ChartDataError):
                restarted.refresh()
            self.assertIsNone(prepare_reply('/一图流', None, None).image)
            self.assertEqual(prepare_reply('/一图流', None, None).business_status, 'pending')


class InfoCommandPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = SongRepository('', Path(self.tmp.name) / 'cache.json', data_source='haneoka')
        self.parser = Mock()
        self.views = (InfoView('资料详情', rows=(InfoRow('同一份已捕获资料', ('正文',)),)),)
        self.answer = InfoAnswer(info_text(self.views), views=self.views)
        assets = patch('ournotes_bot.sources.haneoka.game_assets.asset_bytes', return_value=None)
        assets.start()
        self.addCleanup(assets.stop)

    def test_explicit_server_with_no_international_snapshot_never_uses_jp(self):
        with patch('ournotes_bot.query.activity_query.execute_activity') as execute:
            reply = _prepare_reply('/查活动 hk', self.repo, self.parser)
            self.assertEqual(reply.business_status, 'data_unavailable')
            self.assertIsNone(reply.image)
            self.assertIn('港澳台服', reply.text)
            execute.assert_not_called()

    def test_three_commands_select_once_and_render_the_identical_result_without_ai(self):
        for command, module, function, field in (
            ('/查角色 tmr', 'character_query', 'execute_character', 'info'),
            ('/查卡池 12', 'gacha_query', 'execute_gacha', 'info'),
            ('/查活动 hk', 'activity_query', 'execute_activity', 'activity'),
            ('/查竞技场 hk MyGO!!!!! 榜单', 'public_queries', 'execute_arena', 'info'),
            ('/查激奏舞台 hk MyGO!!!!! 排期', 'public_queries', 'execute_arena', 'info'),
            ('/查激奏榜线 hk MyGO!!!!! T100', 'public_queries', 'execute_arena', 'info'),
        ):
            with self.subTest(command=command), \
                 patch.object(self.repo, 'for_query_region', return_value=self.repo) as selected, \
                 patch(f'ournotes_bot.query.{module}.{function}', return_value=self.answer) as execute, \
                 patch('ournotes_bot.rendering.info_layout.render_info',
                       return_value=(InfoPage(self.answer.text, b'image'),)) as render:
                reply = _prepare_reply(command, self.repo, self.parser)
                self.assertEqual(reply.text, self.answer.text)
                self.assertEqual(reply.image, b'image')
                execute.assert_called_once()
                self.assertIs(render.call_args.args[0], self.answer)
                if command == '/查活动 hk':
                    selected.assert_called_once()
                    self.assertEqual(selected.call_args.args[0].code, 'tw')
        self.assertFalse(self.parser.mock_calls)

    def test_local_questions_reach_real_reply_pipeline_without_model(self):
        from ournotes_bot.ai_query import AIQueryParser
        from ournotes_bot.config import Settings
        parser = AIQueryParser(Settings('', '', '', self.repo.cache_file, 6, 'fixture-key'))
        for question, module, function in (
            ('/问 高松灯的生日是什么', 'character_query', 'execute_character'),
            ('/问 当前的卡池有哪些', 'gacha_query', 'execute_gacha'),
            ('/查 JP当前卡池有哪些', 'gacha_query', 'execute_gacha'),
            ('/问 历史活动有哪些', 'activity_query', 'execute_activity'),
            ('/问 本期卡池什么时候结束呢', 'gacha_query', 'execute_gacha'),
            ('/问 这期活动详情', 'activity_query', 'execute_activity'),
            ('/问 本期卡池啥时候结束', 'gacha_query', 'execute_gacha'),
            ('/查 MyGO竞技场人数', 'public_queries', 'execute_arena'),
            ('/查 MyGO 激奏舞台 排期', 'public_queries', 'execute_arena'),
            ('/问 韩服MyGO激奏榜线人数', 'public_queries', 'execute_arena'),
            ('/查 MyGO激奏榜线 T100多少', 'public_queries', 'execute_arena'),
            ('/问 MyGO激奏榜线多少分', 'public_queries', 'execute_arena'),
            ('/ask /查激奏榜线 MyGO T100', 'public_queries', 'execute_arena'),
            ('/查 本期活动奖励', 'activity_query', 'execute_activity'),
        ):
            with self.subTest(question=question), \
                 patch(f'ournotes_bot.query.{module}.{function}', return_value=self.answer) as execute, \
                 patch('ournotes_bot.rendering.info_layout.render_info', return_value=(InfoPage(self.answer.text, b'image'),)) as render, \
                 patch.object(parser, '_request', side_effect=AssertionError('model called')), \
                 patch.object(parser._quota, 'reserve', side_effect=AssertionError('quota used')):
                reply = _prepare_reply(question, self.repo, parser)
                self.assertEqual(reply.image, b'image')
                self.assertEqual(reply.text, self.answer.text)
                execute.assert_called_once()
                self.assertIs(render.call_args.args[0], self.answer)

    def test_local_ranking_commands_keep_region_and_joined_arguments(self):
        from contextlib import nullcontext
        from ournotes_bot.config import Settings
        from ournotes_bot.domain.public_queries import PublicQueryError
        from ournotes_bot.domain.regions import CURRENT_REGION, REGIONS
        from ournotes_bot.natural_query.parser import LocalQueryParser
        from ournotes_bot.query.event_cutoff_query import CutoffAnswer, SourceError, parse_cutoff

        parser = LocalQueryParser(Settings('', '', '', self.repo.cache_file, 6, ''))
        self.repo.event_cutoffs = SimpleNamespace(
            foreground=nullcontext, deadline=lambda: time.monotonic() + 1,
            player_observations=SimpleNamespace(events=lambda region, deadline: ()),
            event=Mock(side_effect=SourceError('not_found')))
        self.repo.public_queries = SimpleNamespace(
            arena=Mock(side_effect=PublicQueryError('not_found', '没有赛季资料')))
        self.addCleanup(CURRENT_REGION.reset, CURRENT_REGION.set(REGIONS['kr']))
        for question, region, arena, mode in (
                ('/问 查榜线 查岗 T10', 'kr', False, 'main'),
                ('/问 /查榜线查岗T10 记录', 'kr', False, 'records'),
                ('/查 榜線 查崗T10 id7 历史', 'kr', False, 'history'),
                ('/问 查激奏榜线 查岗 MyGO T10', 'kr', True, 'main'),
                ('/ask 查激奏榜线查岗T10 国际服', 'tw', True, 'main')):
            with self.subTest(question=question):
                result = parser.prepare_local(question, self.repo).result
                self.assertEqual((result.watch.region, result.watch.arena, result.watch.mode),
                                 (region, arena, mode))
        with patch('ournotes_bot.structured_query.execute_cutoff',
                   side_effect=lambda request, repo: CutoffAnswer(request, message='无观测')):
            for text in ('查榜线11月', '查榜線T10', '榜线英服T10'):
                with self.subTest(text=text):
                    result = parser.prepare_local('/问 ' + text, self.repo).result
                    self.assertEqual(result.cutoff.request, parse_cutoff(text))
        result = parser.prepare_local('/问 查激奏榜线MyGOT10', self.repo).result
        self.assertEqual(result.info.text, '没有赛季资料')
        self.repo.public_queries.arena.assert_called_with('kr')

    def test_local_ranking_statuses_preserve_available_standings(self):
        from ournotes_bot.config import Settings
        from ournotes_bot.natural_query.parser import LocalQueryParser
        from ournotes_bot.query.event_cutoff_query import CutoffAnswer

        parser = LocalQueryParser(Settings('', '', '', self.repo.cache_file, 6, ''))
        for status, views, expected in (('partial', self.views, 'success'),
                                        ('no_history', self.views, 'success'),
                                        ('no_history', (), 'empty')):
            answer = InfoAnswer('部分档位已有数据' if views else '暂无历史', status, views)
            with self.subTest(status=status, expected=expected), \
                 patch('ournotes_bot.query.public_queries.execute_arena', return_value=answer):
                outcome = parser.prepare_local('/问 查激奏榜线MyGO', self.repo)
                self.assertEqual(outcome.code.value, expected)
                self.assertIs(outcome.result.info, answer)
        with patch('ournotes_bot.structured_query.execute_cutoff',
                   side_effect=lambda request, repo: CutoffAnswer(request, message='无匹配记录', status='not_found')):
            outcome = parser.prepare_local('/问 查榜线11月', self.repo)
            self.assertEqual(outcome.code.value, 'unknown_entity')
            self.assertEqual(outcome.text, '无匹配记录')

    def test_help_for_watch_uses_the_parent_guide(self):
        for head in ('查榜线', '查激奏榜线'):
            with self.subTest(head=head):
                guide = handle_command('/帮助 ' + head, self.repo)
                self.assertIn('/' + head + ' 查岗', guide)
                self.assertEqual(handle_command('/帮助 ' + head + ' 查岗', self.repo), guide)
        self.assertEqual(handle_command('/帮助 无此指令', self.repo), handle_command('/帮助', self.repo))

    def test_current_activity_time_is_one_text_reply_on_local_and_cached_paths(self):
        from ournotes_bot.ai_query import AIQueryParser
        from ournotes_bot.config import Settings
        parser = AIQueryParser(Settings('', '', '', self.repo.cache_file, 6, 'fixture-key'))
        view = InfoView('夹具活动', '日服 · 当前／最近活动', rows=(InfoRow('时间', schedule=InfoSchedule(
            '活动 ID 1', '进行中', '2026-10-21 15:00:00', '2026-10-30 14:59:59', 'UTC+09:00')),),
            footer=('资料来源：夹具', '来源覆盖提示保留'))
        answer = InfoAnswer('2026-10-30 14:59:59（UTC+09:00）\n记得及时清 CP\n来源覆盖提示保留', views=(view,))
        for question in ('/问 这期活动啥时候结束啊', '/问 本期活动什么时候结束？',
                         '/问 国际服这次活动结束时间是什么', '/问 国际服这期活动什么时候结束呀？', '/问 这期活动结束了吗',
                         '/问 现在活动还在吗', '/问 下期活动什么时候开始', '/问 下一次活动什么时候开始'):
            with self.subTest(question=question), \
                 patch('ournotes_bot.query.activity_query.execute_activity', return_value=answer) as execute, \
                 patch('ournotes_bot.application.replies.render_prepared', side_effect=AssertionError('image rendered')), \
                 patch.object(parser, '_request', side_effect=AssertionError('model called')), \
                 patch.object(parser._quota, 'reserve', side_effect=AssertionError('quota used')):
                for _ in range(2):
                    reply = _prepare_reply(question, self.repo, parser)
                    self.assertIsNone(reply.image)
                    self.assertFalse(reply.pages)
                    self.assertIn('2026-10-30 14:59:59（UTC+09:00）', reply.text)
                    self.assertIn('记得及时清 CP', reply.text)
                    self.assertIn('来源覆盖提示保留', reply.text)
                self.assertEqual(execute.call_count, 2)  # Cached intent still refreshes facts.

    def test_activity_short_reply_preserves_errors_missing_time_and_inactive_states(self):
        from ournotes_bot.application.replies import activity_time_reply
        for status, end in (('已结束', '2026-10-20 20:00:00'), ('尚未开始', '2026-10-30 20:00:00'),
                            ('进行中', '未知')):
            view = InfoView('夹具', rows=(InfoRow('时间', schedule=InfoSchedule('ID 1', status, '开始时间', end)),))
            answer = InfoAnswer(info_text((view,)), views=(view,))
            self.assertNotIn('清 CP', activity_time_reply(answer, 'end'))
            self.assertNotIn('清 CP', activity_time_reply(answer, 'start'))
        self.assertIn('暂未提供', activity_time_reply(answer, 'end'))
        self.assertEqual(activity_time_reply(InfoAnswer('来源暂不可用', 'data_unavailable'), 'end'), '来源暂不可用')
        self.assertIn('不能确定', activity_time_reply(InfoAnswer('缺少结构化时间'), 'end'))

    def test_calendar_deixis_does_not_discard_history_or_other_conditions(self):
        from ournotes_bot.natural_query.on_query import information_command
        for question in ('上期活动什么时候结束','2020年这期活动什么时候结束',
                         '国际服本期卡池什么时候结束','日服和国际服这期活动什么时候结束',
                         '这期活动和下期活动有什么不同','这期活动什么时候结束并预测榜线',
                         '这期活动啥时候结束啊并预测榜线','2020年这期活动什么时候结束啊',
                         '日服和国际服这期活动什么时候结束呢'):
            with self.subTest(question=question):
                self.assertIsNone(information_command(question,self.repo))
        self.assertEqual(information_command('国际服这期活动啥时候结束',self.repo),'/查活动 国际服 日程')

    def test_announced_time_expiry_reaches_delivery_gate_without_extension(self):
        from ournotes_bot.application.replies import bind_info_expiry, PreparedReply
        from ournotes_bot.commands import CommandResult
        result=CommandResult(('activity','日程',None),activity=InfoAnswer('已确认预告',evidence_expires_at=1010))
        with patch('ournotes_bot.application.replies.time.time',return_value=1000), \
             patch('ournotes_bot.application.replies.time.monotonic',return_value=50):
            reply=bind_info_expiry(PreparedReply('预告'),result)
            self.assertEqual(reply.evidence_deadline,60)
            self.assertEqual(bind_info_expiry(PreparedReply('预告',evidence_deadline=55),result).evidence_deadline,55)
        with patch('ournotes_bot.application.replies.time.time',return_value=1020), \
             patch('ournotes_bot.application.replies.time.monotonic',return_value=70):
            self.assertEqual(bind_info_expiry(PreparedReply('预告'),result).evidence_deadline,70)

    def test_group_mention_reserve_preserves_complete_text_and_private_budget(self):
        from ournotes_bot.application.replies import expand_replies,fallback_cursor,reserve_progress_slot,PreparedReply
        text='首段正文。'*1700+'最终字符'
        reply=PreparedReply(text,parse_origin='direct')
        pages=expand_replies([reply],text_limit=1500)
        self.assertEqual(len(pages),5)
        cursor=pages[0].context
        first=pages[0].text.split('\n结果 ',1)[0]
        self.assertEqual(first+''.join(p.text for p in cursor.remaining),text)
        self.assertTrue(all(len(p.text)<=1500 for p in pages))
        with_hint=reserve_progress_slot(pages,text_limit=1500)
        self.assertEqual(len(with_hint),4)
        first=with_hint[0].text.split('\n结果 ',1)[0]
        self.assertEqual(first+''.join(p.text for p in with_hint[0].context.remaining),text)
        fallback=fallback_cursor(reply,text_limit=1500)
        self.assertEqual(''.join(p.text for p in fallback.remaining),text)
        continued=expand_replies([PreparedReply('',pages=fallback.remaining,context=fallback)],text_limit=1500)
        self.assertTrue(all(len(p.text)<=1500 for p in continued))
        private=expand_replies([PreparedReply('文'*1800)])
        self.assertEqual(len(private),1);self.assertEqual(private[0].text,'文'*1800)

    def test_render_failure_retains_all_text_and_can_continue_without_requery(self):
        complete = '人物简介和来源\n' * 2200 + '完整结果最后一行'
        answer = InfoAnswer(complete, views=self.views)
        with patch('ournotes_bot.query.character_query.execute_character', return_value=answer) as execute, \
             patch('ournotes_bot.rendering.info_layout.render_info', side_effect=ValueError('image budget')):
            reply = _prepare_reply('/查角色 tmr', self.repo, self.parser)
            self.assertEqual(reply.text, complete)
            self.assertIsNone(reply.image)
            first = _expand_replies([reply])
            self.assertIsInstance(first[-1].context, DeliveryCursor)
            cursor = first[-1].context
            self.assertTrue(cursor.remaining)
            captured_tail = ''.join(p.text for p in cursor.remaining)
            self.assertTrue(captured_tail.endswith('完整结果最后一行'))
            continued = _prepare_followup(cursor, parse_operation('/继续'), self.repo)
            self.assertEqual(continued.pages, cursor.remaining)
            execute.assert_called_once()

    def test_info_fallback_keeps_clickable_commands_whole_at_group_text_boundary(self):
        from ournotes_bot.application.replies import expand_replies, fallback_cursor

        cases = (
            ('/查活动 1', 'activity_query.execute_activity', '/查榜线 jp 锁定活动1 总榜'),
            ('/查角色 1', 'character_query.execute_character', '/查卡 角色=高松灯'),
            ('/查卡池 12', 'gacha_query.execute_gacha', '/查活动 123'),
        )
        for query, executor, command in cases:
            # The complete command straddles the first 1400-character group chunk.
            text = '文' * 1394 + '\n' + command + '\n' + '尾' * 200
            views = (InfoView('结果', rows=(InfoRow('相关查询', command=command),)),)
            answer = InfoAnswer(text, views=views)
            rendered = (InfoPage(text, b'image', (command,)),)
            for mode in ('upload_failure', 'render_failure', 'text_only'):
                with self.subTest(query=query, mode=mode), \
                     patch('ournotes_bot.query.' + executor, return_value=answer) as execute, \
                     patch('ournotes_bot.rendering.info_layout.render_info') as render:
                    if mode == 'render_failure':
                        render.side_effect = ValueError('image budget')
                    else:
                        render.return_value = rendered if mode == 'upload_failure' else ()
                    reply = _prepare_reply(query, self.repo, self.parser)
                    if mode == 'upload_failure':
                        self.assertEqual(reply.image, b'image')
                        parts = fallback_cursor(reply, text_limit=1500).remaining
                    else:
                        self.assertIsNone(reply.image)
                        parts = expand_replies([reply], text_limit=1500)
                    self.assertEqual(''.join(part.text for part in parts), text)
                    self.assertEqual(sum(part.text.splitlines().count(command) for part in parts), 1)
                    execute.assert_called_once()

    def test_image_pages_keep_complete_per_page_fallback_and_continue_saved_bytes(self):
        pages = tuple(SimpleNamespace(text=f'完整第{i}页', image=f'image{i}'.encode()) for i in range(8))
        with patch('ournotes_bot.query.gacha_query.execute_gacha', return_value=self.answer) as execute, \
             patch('ournotes_bot.rendering.info_layout.render_info', return_value=pages):
            reply = _prepare_reply('/查卡池 历史', self.repo, self.parser)
            expanded = _expand_replies([reply])
            cursor = expanded[-1].context
            self.assertIsInstance(cursor, DeliveryCursor)
            self.assertEqual([p.image for p in expanded] + [p.image for p in cursor.remaining],
                             [p.image for p in pages])
            self.assertEqual(cursor.remaining[-1].text, '完整第7页')
            next_reply = _prepare_followup(cursor, parse_operation('/继续'), self.repo)
            self.assertEqual(next_reply.pages, cursor.remaining)
            execute.assert_called_once()

    def test_gacha_image_captions_keep_only_confirmed_commands_on_their_pages(self):
        rows = (
            InfoRow('卡池', command='/查卡池 12'),
            InfoRow('UP 成员卡', command='/查卡 7'),
            InfoRow('UP 留影卡', command='/查留影卡 7'),
            InfoRow('关联活动', command='/查活动 4'),
        )
        views = (InfoView('卡池详情', rows=rows),)
        answer = InfoAnswer(info_text(views), views=views)
        pages = (SimpleNamespace(text='卡池\n/查卡池 12\n/查活动 99', image=b'page1'),
                 SimpleNamespace(text='UP\n/查卡 7\n/查留影卡 7\n/查活动 4', image=b'page2'))
        with patch('ournotes_bot.query.gacha_query.execute_gacha', return_value=answer), \
             patch('ournotes_bot.rendering.info_layout.render_info', return_value=pages):
            reply = _prepare_reply('/查卡池 12', self.repo, self.parser)
        first, last = _expand_replies([reply])
        self.assertEqual(first.image_commands, ('/查卡池 12',))
        self.assertEqual(last.image_commands, ('/查卡 7', '/查留影卡 7', '/查活动 4'))
        self.assertIn('图片 2/2', last.image_caption)
        self.assertNotIn('/查活动 99', first.image_caption)
        self.assertTrue(all(part.keep_text_lines for part in (first, last)))

    def test_errors_propagate_status_and_remain_text(self):
        answer = InfoAnswer('资料暂不可用', 'data_unavailable')
        with patch('ournotes_bot.query.gacha_query.execute_gacha', return_value=answer):
            result = resolve_command('/查卡池', self.repo)
            self.assertEqual(result.status, 'data_unavailable')
            self.assertEqual(handle_command('/查卡池', self.repo, resolved=result), answer.text)

    def test_joined_arguments_keep_command_region_and_avoid_chat_collisions(self):
        from ournotes_bot.application.replies import recognizes_message, regional_command
        from ournotes_bot.commands import split_commands
        for command in ('查活动', '查卡池', '查角色', 'event', 'イベント'):
            text = '/' + command + '12'
            self.assertEqual(split_commands(text), [command + ' 12'])
            self.assertTrue(recognizes_message(text))
            self.assertTrue(regional_command(text))
            self.assertEqual(resolve_command(text, self.repo), resolve_command('/' + command + ' 12', self.repo))
        for content in ('/查角色tmr', '／查角色乐队=MyGO', '/查卡池灯+爱音', '/查活动11月'):
            self.assertTrue(recognizes_message(content))
        self.assertEqual(split_commands('/查活动韩服11月'), ['查活动 韩服 11月'])
        self.assertEqual(split_commands('/查卡池 港服星钻'), ['查卡池 港服 星钻'])
        for state in ('下期', '尚未开始', '未开始'):
            self.assertEqual(split_commands('/查卡池' + state), ['查卡池 ' + state])
            self.assertEqual(split_commands('/查卡池港服' + state), ['查卡池 港服 ' + state])
        for phrase in ('/查活动下期', '/查活动日程', '/查活动日程开始', '/songbird 11月'):
            self.assertFalse(recognizes_message(phrase))
        for phrase in ('/查活动 下期', '/event 日程', '/イベント 日程开始'):
            self.assertEqual(resolve_command(phrase, self.repo).status, 'invalid_arguments')
        self.assertIsNone(resolve_command('/查活动时间', self.repo))
        self.assertFalse(regional_command('/查活动时间'))
        self.assertEqual(resolve_command('/查角色卡', self.repo).parsed[0], 'cards')

    def test_character_commands_reach_both_image_delivery_paths(self):
        from ournotes_bot.application.backend import Backend

        commands = ('/查卡 角色=高松灯', '/查留影卡 角色=高松灯')
        note = '部分角色资料尚未保存。'
        view = InfoView('高松灯', layout='character', presentation='character', footer=(note,),
                        rows=tuple(InfoRow(title, ('1 张',), kind='links', command=cmd)
                                   for title, cmd in zip(('成员卡', '留影卡'), commands)))
        answer = InfoAnswer(info_text((view,)), views=(view,))
        with patch('ournotes_bot.query.character_query.execute_character', return_value=answer):
            reply = _prepare_reply('/查角色 tmr', self.repo, self.parser)
        self.assertTrue(reply.image)
        self.assertEqual(reply.image_caption, '\n'.join((*commands, note)))
        from ournotes_bot.application.replies import fallback_cursor
        text_pages = fallback_cursor(reply).remaining
        self.assertIn(note, '\n'.join(page.text for page in text_pages))
        self.assertTrue(all(not page.image and not page.image_note for page in text_pages))
        send = AsyncMock(return_value={'id': 'sent'})
        message = SimpleNamespace(id='fixture', _api=SimpleNamespace(post_group_message=send))
        with patch('ournotes_bot.platforms.qq.qq._upload_image', new=AsyncMock(return_value={'file_info': 'fixture'})):
            with self.assertRaises(StopIteration):
                _deliver_reply(message, 'group', True, reply).send(None)
        self.assertEqual(send.await_args.kwargs['content'], reply.image_caption)

        row = {'delivery': 'fixture', 'id': 'request', 'status': 'ready', 'expires': 123}
        part = dict(id='0', position=0, mode='primary', status='pending', attempt=None, message=None)
        from ournotes_bot.application.backend import Work
        work = Work(request=SimpleNamespace(body='/查角色 tmr', kind='group'), delivery='fixture',
                    key=None, operation=None, lineage=None, lease=None, prepared=(reply,), active=False)
        backend = SimpleNamespace(live=lambda *_: True, works={'fixture': work},
                                  ledger=SimpleNamespace(parts=lambda *_: [part]))
        plan = Backend.snapshot(backend, row, 'epoch')
        self.assertEqual(plan['parts'][0]['text'], reply.image_caption)

    def test_character_caption_follows_its_saved_page_through_continuation(self):
        rendered = tuple(InfoPage(f'正文 {i}\n/查角色 {i}', b'image', (f'/查角色 {i}',)) for i in range(7))
        with patch('ournotes_bot.query.character_query.execute_character', return_value=self.answer) as execute, \
             patch('ournotes_bot.rendering.info_layout.render_info', return_value=rendered):
            reply = _prepare_reply('/查角色', self.repo, self.parser)
            first = _expand_replies([reply])
            self.assertEqual(len(first), 5)
            self.assertIn('/继续', first[-1].image_caption)
            remaining = _expand_replies([_prepare_followup(first[-1].context, parse_operation('/继续'), self.repo)])
            self.assertEqual([p.image_caption.splitlines()[0] for p in (*first, *remaining)],
                             [f'/查角色 {i}' for i in range(7)])
            execute.assert_called_once()

    def test_character_caption_over_budget_gets_a_text_reply(self):
        commands = tuple(f'/查角色 {i}' for i in range(200))
        page = InfoPage('\n'.join(commands), b'image', commands)
        with patch('ournotes_bot.query.character_query.execute_character', return_value=self.answer), \
             patch('ournotes_bot.rendering.info_layout.render_info', return_value=(page,)):
            reply = _prepare_reply('/查角色', self.repo, self.parser)
        image, companion = reply.pages
        self.assertEqual(image.image, b'image')
        self.assertEqual(image.image_commands, ())
        self.assertEqual(companion.text.splitlines(), list(commands))
        self.assertTrue(companion.keep_text_lines)


if __name__ == '__main__':
    unittest.main()
