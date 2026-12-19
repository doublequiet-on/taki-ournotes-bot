"""Information queries select one captured catalog and never request player data."""
import unittest
from contextlib import nullcontext
from types import SimpleNamespace

from ournotes_bot.domain.info_catalog import ActivityInfo, CardRef, CharacterInfo, GachaInfo
from ournotes_bot.query.activity_query import execute_activity
from ournotes_bot.query.character_query import execute_character
from ournotes_bot.query.contracts.info import info_text
from ournotes_bot.query.gacha_query import execute_gacha
from ournotes_bot.query.info_query import named_matches
from ournotes_bot.sources.moenotes_events import EventSnapshot, EventSong

NOW = 1_790_000_000


def card(identity, name='高松灯', *, support=False, people=(1,), complete=True, title=None):
    return SimpleNamespace(id=identity, title=title or f'卡牌{identity}', character=name,
        characters=(name,), band='MyGO!!!!!', localized={'character': {'zh': name}, 'band': {'zh': 'MyGO!!!!!'}},
        thumbnail_url=f'https://example.invalid/{"support" if support else "member"}/{identity}.png', rarity=3,
        catalog={'character_ids': list(people), 'character_links_complete': complete})


def person(identity, name, band='MyGO!!!!!', **kwargs):
    return CharacterInfo(identity, name, {'zh': name}, band_id=1 if band == 'MyGO!!!!!' else 2,
                         band=band, band_names={'zh': band}, **kwargs)


def gacha(identity, title, start=NOW - 100, end=NOW + 100, **kwargs):
    return GachaInfo(identity, title, {'zh': title}, start_at=start, end_at=end, **kwargs)


def activity(identity, title, start=NOW - 100, end=NOW + 100, **kwargs):
    return ActivityInfo(identity, title, {'zh': title}, start_at=start, end_at=end, **kwargs)


def catalog(**kwargs):
    values = dict(characters=(), gachas=(), activities=(), songs=(), cards=(), support_cards=(),
        metadata={'info_catalog_available': dict(characters=True, gachas=True, activities=True),
                  'data_version': 'r-test-release', 'cached_at': '2026-10-15T00:00:00+00:00'},
        cache_state='fresh', last_successful_sync_at='2026-10-15T00:00:00+00:00')
    values.update(kwargs)
    return SimpleNamespace(**values)


class Repository:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.captures = 0

    def capture_catalog(self):
        self.captures += 1
        return self.snapshot

    @property
    def event_cutoffs(self):
        raise AssertionError('Static information must not request current events or rankings')


class CurrentSource:
    def __init__(self, event):
        self.value = event
        self.calls = []

    def foreground(self):
        return nullcontext()

    def deadline(self):
        return 0

    def event(self, server, deadline):
        self.calls.append(server)
        return self.value

    def board(self, *args, **kwargs):
        raise AssertionError('Activity information must never read player rankings')


class InformationQueryTests(unittest.TestCase):
    def test_dated_info_reorders_unquoted_servers_only(self):
        from ournotes_bot.commands import split_commands

        cases = (('/查活动11月 韩服 挑战', '查活动 韩服 11月 挑战'),
                 ('/查卡池 爱音 202611 tw', '查卡池 tw 爱音 202611'),
                 ('/event 2026-11 jp', 'event jp 2026-11'),
                 ('/查活动 "夏日 jp 祭" 11月', '查活动 "夏日 jp 祭" 11月'),
                 ('/查卡池 「夏日 jp 祭」 11月', '查卡池 「夏日 jp 祭」 11月'),
                 ('/查卡池 今日 英服', '查卡池 英服 今日'),
                 ('/イベント 昨日 港服', 'イベント 港服 昨日'),
                 ('/查活动 本星期 kr', '查活动 kr 本星期'),
                 ('/eventMyGO11月 jp', 'event jp MyGO11月'),
                 ('/イベントMyGO11月 jp', 'イベント jp MyGO11月'),
                 ('/song上半年 英服', 'song 英服 上半年'),
                 ('/song第一季度 英服', 'song 英服 第一季度'),
                 ('/查卡池 近7天 英服', '查卡池 英服 近7天'),
                 ('/查活动日程 11月', '查活动日程 11月'),
                 ('/查活动下期 11月', '查活动下期 11月'),
                 ('/查活动时间', '查活动时间'),
                 ('/查卡池 当前 jp', '查卡池 当前 jp'))
        for command, expected in cases:
            with self.subTest(command=command):
                self.assertEqual(split_commands(command), [expected])

    def test_activity_default_detail_and_explicit_lists_omit_materials_and_missions(self):
        from unittest.mock import patch
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.sources.haneoka.activity_details import project_details

        details = project_details({
            'effects': [{'perRank': [{'rank': 1, 'percent': 10}], 'bonusType': 2}],
            'rewards': [{'reward': {'name': '夹具材料'}, 'resourceCount': 5}],
            'missions': [{'description': '完成一场演出'}],
            'recruitments': [{'id': '18', 'title': '关联池'}],
        })
        repo = Repository(catalog(activities=(activity(2, '旧活动', end=NOW),
                                               activity(5, '夹具活动', details=details)),
                                  gachas=(gacha(18, '关联池'),)))
        for command in ('/查活动', '/event', '/イベント'):
            with self.subTest(command=command), patch('time.time', return_value=NOW):
                result = resolve_command(command, repo).activity
                self.assertEqual(result.views[0].layout, 'activity-summary')
                self.assertEqual(result.views[0].title, '夹具活动')
        for command in ('/查活动 列表', '/event 全部', '/イベント aLL'):
            with self.subTest(command=command):
                result = resolve_command(command, repo).activity
                self.assertEqual(result.views[0].layout, 'list')
                self.assertEqual(tuple(row.command for row in result.views[0].rows), ('/查活动 5', '/查活动 2'))
        result = resolve_command('/查活动 5', repo).activity
        self.assertEqual(result.views[0].layout, 'activity-summary')
        for value in ('档位1：+10%', '/查卡池 18'):
            self.assertIn(value, result.text)
        self.assertNotIn('夹具材料', result.text)
        self.assertNotIn('完成一场演出', result.text)
        for suffix in ('加成', '奖励', '任务', '卡池'):
            for query in (suffix, '5 ' + suffix, 'hk ' + suffix):
                retired = execute_activity(query, repo, now=NOW)
                self.assertEqual(retired.status, 'invalid_arguments')
                self.assertIn('已合入活动详情', retired.text)
            self.assertNotIn(f'/查活动 5 {suffix}', result.text)

    def test_nearest_opening_and_latest_close_keep_correct_states(self):
        for execute, make, key in ((execute_activity, activity, 'activities'), (execute_gacha, gacha, 'gachas')):
            with self.subTest(kind=key):
                ended = (make(1, '较早', end=NOW-30), make(2, '刚结束', end=NOW))
                future = (make(3, '下期', start=NOW+5), make(4, '更晚', start=NOW+20))
                repo = Repository(catalog(**{key: (*ended, *future, make(5, '无日期', start=None, end=None))}))
                upcoming = execute('', repo, now=NOW)
                self.assertIn('下期', upcoming.text)
                self.assertIn('尚未开始', upcoming.text)
                self.assertNotIn('更晚', upcoming.text)
                self.assertNotIn('刚结束', upcoming.text)
                repo.snapshot = catalog(**{key: ended})
                recent = execute('', repo, now=NOW)
                self.assertIn('刚结束', recent.text)
                self.assertIn('已结束', recent.text)
                self.assertNotIn('较早', recent.text)

    def test_event_and_pool_share_ids_order_quoted_names_and_keywords(self):
        for execute, make, key in ((execute_activity, activity, 'activities'), (execute_gacha, gacha, 'gachas')):
            records = (make(1, '星空 告白'), make(5, '盛夏 星空 告白'), make(7, '13月'), make(9, '夜空'))
            repo = Repository(catalog(**{key: records}))
            for query in ('5', '#5', 'id5', 'id 5', 'ID=5', 'ＩＤ＝５', '告白 盛夏', '盛夏 告白'):
                with self.subTest(kind=key, query=query):
                    self.assertEqual(execute(query, repo, now=NOW).views[0].title, records[1].title)
            for query in ('#9 5 1 5 777', '９，５、１，７７７', '9 id5 id 1 777'):
                with self.subTest(kind=key, query=query):
                    answer = execute(query, repo, now=NOW)
                    view = answer.views[0]
                    self.assertEqual([row.title for row in view.rows], ['夜空', '盛夏 星空 告白', '星空 告白'])
                    self.assertIn('未找到', answer.text)
                    self.assertIn('777', (view.activity_sheet or view.gacha_sheet).missing[0])
            by_id = execute('1/5', repo, now=NOW)
            self.assertEqual([row.title for row in by_id.views[0].rows], ['星空 告白', '盛夏 星空 告白'])
            self.assertEqual(execute('1/5 至 9/24', repo, now=NOW), execute('1月5日至9月24日', repo, now=NOW))
            self.assertEqual(execute('日期= 1/5', repo, now=NOW).status, 'no_results')
            self.assertEqual(execute('星空 告白', repo, now=NOW).views[0].title, '星空 告白')
            self.assertEqual(execute('“13月”', repo, now=NOW).views[0].title, '13月')
            self.assertEqual(execute('"13月" 9月', repo, now=NOW).views[0].title, '13月')
            self.assertEqual(execute('2月30日', repo, now=NOW).status, 'invalid_arguments')

    def test_date_preserves_numeric_ranges_inside_full_titles(self):
        for execute, make, key in ((execute_activity, activity, 'activities'), (execute_gacha, gacha, 'gachas')):
            name = '琴平凪 Happy Birthday 26-27 招募'
            repo = Repository(catalog(**{key: (make(26, '另一项'), make(31, name))}))
            for query in (name + ' 9月', '9月 ' + name, '“' + name + '” 9月'):
                with self.subTest(query=query, kind=key):
                    answer = execute(query, repo, now=NOW)
                    self.assertEqual(answer.status, 'success')
                    self.assertEqual(answer.views[0].title, name)
                    self.assertIn('9月', answer.views[0].subtitle)
            self.assertEqual(execute(name + ' 12月', repo, now=NOW).status, 'no_results')
            self.assertEqual(execute('26-27 9月', repo, now=NOW).views[0].title, '另一项')

    def test_opening_dates_use_notice_region_and_exclusive_end(self):
        from datetime import datetime, timezone
        from ournotes_bot.domain.info_catalog import NoticePeriod
        from ournotes_bot.domain.regions import CURRENT_REGION, REGIONS
        midnight_jp = datetime(2026, 11, 28, 15, tzinfo=timezone.utc).timestamp()
        fix = NoticePeriod('jp', 1, midnight_jp-86400, midnight_jp+60)
        for execute, make, key in ((execute_activity, activity, 'activities'), (execute_gacha, gacha, 'gachas')):
            records = (make(1, '过零点', start=NOW, end=NOW+100, notice=fix),
                       make(2, '刚好到零点', start=midnight_jp-100, end=midnight_jp),
                       make(3, '时间未知', start=None, end=None))
            repo = Repository(catalog(**{key: records}))
            query = execute('11月29日', repo, now=NOW)
            self.assertEqual(query.views[0].title, '过零点')
            self.assertIn('2026-11-29', query.text)
            directory = execute('11月 11月29日', repo, now=NOW)
            self.assertEqual([r.title for r in directory.views[0].rows], ['刚好到零点', '过零点'])
            self.assertIn('时间未知', execute('all', repo, now=NOW).text)
            token = CURRENT_REGION.set(REGIONS['en'])
            try:
                repo.snapshot.metadata['catalog_server'] = 'intl'
                self.assertEqual(execute('11月29日', repo, now=NOW).status, 'no_results')
            finally:
                CURRENT_REGION.reset(token)

    def test_activity_bonus_filters_use_explicit_effects_and_keep_history_scope(self):
        from ournotes_bot.sources.haneoka.activity_details import project_details

        red = {'targets': {'band': {'name': ['MyGO!!!!!']}}, 'cardType': 1, 'bonusType': 2}
        blue = {**red, 'cardType': 2}
        first = activity(1, '活动 A', end=NOW, details=project_details({'effects': [red, blue]}))
        second = activity(2, '活动 B', end=NOW, details=project_details({'effects': [blue]}))
        active = activity(3, '活动 C', details=first.details)
        repo = Repository(catalog(activities=(first, second, active)))
        result = execute_activity('历史 属性＝紅色 乐队=MyGO', repo, now=NOW)
        self.assertEqual(result, execute_activity('历史 MyGO红色', repo, now=NOW))
        self.assertEqual(result.views[0].activity_sheet.records[0].id, 1)
        self.assertEqual(result.views[0].layout, 'activity-summary')
        self.assertIn('MyGO!!!!!', result.text)
        self.assertIn('绯红', result.text)
        self.assertEqual([fact.bonus_attribute for fact in first.details[0].facts], [1, 2])
        self.assertIn('绀碧', execute_activity('1', repo, now=NOW).text)
        self.assertEqual(execute_activity('历史 属性=未知', repo, now=NOW).status, 'invalid_arguments')

    def test_activity_rejects_ignored_sections_and_numeric_expressions(self):
        repo = Repository(catalog(activities=(activity(2, '重名甲'), activity(3, '重名乙'))))
        for query in ('列表 奖励', '历史 2 奖励', '日程 奖励', '加成 奖励', '-2', '３－２', '当前 jp'):
            with self.subTest(query=query):
                self.assertEqual(execute_activity(query, repo, now=NOW).status, 'invalid_arguments')
        self.assertEqual(repo.captures, 0)
        candidates = execute_activity('重名', repo, now=NOW)
        self.assertEqual({row.command for row in candidates.views[0].rows},
                         {'/查活动 2', '/查活动 3'})
        self.assertIn('活动 ID 2', execute_activity('２', repo, now=NOW).text)

    def test_history_matches_explicit_character_target_and_raw_type(self):
        from ournotes_bot.sources.haneoka.activity_details import project_details

        details = project_details({'effects': [{
            'targets': {'character': {'name': ['高松 燈', 'Tomori Takamatsu', '', '高松灯']}},
            'bonusType': 2,
        }]})
        repo = Repository(catalog(activities=(
            activity(1, '显式角色', end=NOW, details=details, event_type_id=2),
            activity(2, '只有角色奖励卡', end=NOW, reward_cards=(CardRef(2, 7),), event_type_id=2),
            activity(3, '不同类型', end=NOW, details=details, event_type_id=1),
        ), cards=(card(7),)))
        result = execute_activity('历史 角色=Tomori Takamatsu 类型id=２', repo, now=NOW)
        self.assertEqual(result.views[0].activity_sheet.records[0].id, 1)
        self.assertIn('高松灯', result.text)
        self.assertIn('演出试炼（类型 ID 2）', result.text)
        self.assertEqual(details[0].facts[0].group, '指定角色')

    def test_activity_shorthand_can_mix_known_aliases_colors_and_typed_values(self):
        from ournotes_bot.sources.haneoka.activity_details import project_details

        details = project_details({'effects': [{
            'targets': {'band': {'name': ['Ave Mujica']}, 'character': {'name': ['高松灯']}},
            'cardType': 1,
        }]})
        repo = Repository(catalog(activities=(
            activity(2, '夹具活动', end=NOW, details=details, event_type_id=2),
            activity(3, '红色', end=NOW),
        )))
        for query in ('历史 Ave Mujica tmr 红 类型2', '历史 角色 tmr 红色 乐队 Ave Mujica 类型 2',
                      '历史 tmr 乐队=Ave Mujica 红色 类型ID=2', '列表 Ave Mujica 红'):
            with self.subTest(query=query):
                result = execute_activity(query, repo, now=NOW)
                self.assertEqual(result.views[0].activity_sheet.records[0].id, 2)
        self.assertIn('活动 ID 3', execute_activity('红色', repo, now=NOW).text)
        self.assertEqual(execute_activity('历史 红 未知词', repo, now=NOW).status, 'no_results')
        self.assertEqual(execute_activity('历史 红 蓝', repo, now=NOW).views[0].title, '夹具活动')

    def test_activity_filter_counts_only_plausible_matches_with_missing_data(self):
        from ournotes_bot.sources.haneoka.activity_details import project_details

        records = (
            activity(1, '已匹配', end=NOW, event_type_id=2,
                     details=project_details({'effects': [{'targets': {'character': {'name': '高松灯'}}}]})),
            activity(2, '未知目标', end=NOW, event_type_id=2,
                     details=project_details({'effects': [{'raw': {'_characterId': 7}}]})),
            activity(3, '缺少效果', end=NOW, event_type_id=2, details=project_details({})),
            activity(4, '无加成', end=NOW, details=project_details({'effects': []})),
            activity(5, '类型不符', end=NOW, event_type_id=3),
            activity(6, '未来活动', event_type_id=2),
        )
        repo = Repository(catalog(activities=records))
        result = execute_activity('历史 tmr 类型2', repo, now=NOW)
        self.assertEqual(result.views[0].layout, 'activity-summary')
        self.assertEqual(result.views[0].title, '已匹配')
        self.assertIn('另有 2 期资料不足', result.text)
        self.assertIn('另有 2 期资料不足', result.views[0].subtitle)
        for record, expected in ((records[1], '没有确认匹配的活动'), (records[3], '没有找到符合条件的活动')):
            repo.snapshot = catalog(activities=(record,))
            self.assertIn(expected, execute_activity('历史 角色=高松灯', repo, now=NOW).text)

    def test_activity_choices_are_or_within_each_field_and_and_across_fields(self):
        from ournotes_bot.sources.haneoka.activity_details import project_details

        def past(ident, band, person, color, kind):
            return activity(ident, f'往期 {ident}', end=NOW, event_type_id=kind,
                            details=project_details({'effects': [{'cardType': color, 'targets': {
                                'band': {'name': band}, 'character': {'name': person},
                            }}]}))
        repo = Repository(catalog(activities=(
            past(2, 'MyGO!!!!!', '高松灯', 1, 1),
            past(3, 'Ave Mujica', '若叶睦', 2, 2),
            past(4, 'MyGO!!!!!', '高松灯', 3, 1),
            past(5, 'MyGO!!!!!', '高松灯', 1, 3),
            past(6, 'Afterglow', '若叶睦', 1, 1),
            past(7, 'MyGO!!!!!', '千早爱音', 1, 2),
        )))
        for query in (
            '历史 MyGO,Ave Mujica 红,蓝 tmr,若叶睦 类型 挑战演出,2',
            '历史 乐队 MyGO, Ave Mujica 属性=红/蓝 角色 tmr、若叶睦 类型1,2',
        ):
            with self.subTest(query=query):
                result = execute_activity(query, repo, now=NOW)
                self.assertEqual([row.command for row in result.views[0].rows], ['/查活动 3', '/查活动 2'])
                self.assertIn('加成属性 · 绀碧', result.text)
                self.assertIn('加成属性 · 绯红', result.text)
                self.assertIn('挑战演出活动（类型 ID 1）', result.text)
        self.assertEqual(execute_activity('历史 类型 对邦', repo, now=NOW).status, 'invalid_arguments')
        self.assertEqual(execute_activity('历史 红,未知', repo, now=NOW).status, 'invalid_arguments')

    def test_activity_id_interval_keeps_exact_ids_and_does_not_cross_history_scope(self):
        repo = Repository(catalog(activities=(activity(1, '过去甲', end=NOW), activity(2, '过去乙', end=NOW),
                                               activity(3, '活动三'), activity(5, '活动五'))))
        samples = {
            '历史 ID 2到5': ('/查活动 2',),
            '历史 ２－５': ('/查活动 2',),
            '列表 ID=2~3': ('/查活动 3', '/查活动 2'),
            '2 — 3': ('/查活动 3', '/查活动 2'),
            '列表 ID>=3': ('/查活动 5', '/查活动 3'),
            '列表 2以下': ('/查活动 2', '/查活动 1'),
            '列表 ID 小于3': ('/查活动 2', '/查活动 1'),
            '历史 ID 2-5 类型2': (),
        }
        for query, expected in samples.items():
            with self.subTest(query=query):
                result = execute_activity(query, repo, now=NOW)
                if len(expected) == 1:
                    self.assertEqual(result.views[0].layout, 'activity-summary')
                    self.assertEqual(result.views[0].activity_sheet.records[0].id, 2)
                else:
                    self.assertEqual(tuple(row.command for row in result.views[0].rows), expected)
        for query in ('列表 ID 0-3', '列表 ID 4到2', '列表 ID 1.2到3', '历史 ID 2-5 ID>=3',
                      '历史 ID 2-', '列表 类型 2-5', '列表 2到5 奖励', '历史 -2 红色'):
            with self.subTest(query=query):
                self.assertEqual(execute_activity(query, repo, now=NOW).status, 'invalid_arguments')
        for query in ('2', 'ID 2', '活动ID=2'):
            self.assertEqual(execute_activity(query, repo, now=NOW).views[0].layout, 'activity-summary')

    def test_calendar_limits_time_conflicts_to_the_requested_slot(self):
        current = activity(1, '当前唯一')
        next_a = activity(2, '未来甲', NOW + 200, NOW + 300)
        next_b = activity(3, '未来乙', NOW + 200, NOW + 400)
        repo = Repository(catalog(activities=(current, next_a, next_b)))
        self.assertEqual(execute_activity('日程', repo, now=NOW).calendar_time.title, '当前唯一')
        self.assertIsNone(execute_activity('下期', repo, now=NOW).calendar_time)
        repo.snapshot = catalog(activities=(activity(4, '过去甲', end=NOW),
                                            activity(5, '过去乙', end=NOW), next_a))
        self.assertEqual(execute_activity('下期', repo, now=NOW).calendar_time.title, '未来甲')
        self.assertIn('暂不能唯一确定最近一期', execute_activity('日程', repo, now=NOW).text)

    def test_activity_pool_links_require_jp_identity_and_local_pool(self):
        from ournotes_bot.domain.info_catalog import ActivityCalendar
        from ournotes_bot.sources.haneoka.activity_details import project_details

        details = project_details({'recruitments': [{'id': '18', 'title': '已确认卡池'},
                                                     {'id': '19', 'title': '本地缺少详情'}]})
        record = activity(1, '静态活动', details=details)
        repo, _ = self._current_repository(record)
        repo.capture_catalog = lambda: catalog(activities=(record,), gachas=(gacha(18, '已确认卡池'),),
                                               activity_calendars={'intl': ActivityCalendar((record,), '', '', '')})
        for query in ('jp', '1'):
            with self.subTest(query=query):
                result = execute_activity(query, repo, now=NOW)
                self.assertIn('/查卡池 18', result.text)
                self.assertNotIn('/查卡池 19', result.text)
        result = execute_activity('en', repo, now=NOW)
        self.assertIn('Haneoka intl', result.text)
        self.assertNotIn('/查卡池 18', result.text)

    def test_activity_keeps_disabled_song_without_link_and_stale_time_without_reminder(self):
        from dataclasses import replace
        from ournotes_bot.application.replies import activity_time_reply
        from ournotes_bot.sources.moenotes_events import ACTIVITY_STALE_NOTE

        repo, source = self._current_repository(activity(1, '活动'))
        source.value = replace(source.value, notes=(ACTIVITY_STALE_NOTE,),
                               songs=(replace(source.value.songs[0], enabled=False),))
        result = execute_activity('当前', repo)
        self.assertIn('歌曲 ID 101', result.text)
        self.assertIn('单曲榜未开放或尚未采集', result.text)
        self.assertNotIn('/查榜线 jp', result.text)
        self.assertNotIn('清 CP', activity_time_reply(result, 'end'))

    def test_activity_image_caption_exposes_real_links_and_keeps_continuation_progress(self):
        from dataclasses import replace
        from unittest.mock import patch

        from ournotes_bot.application.replies import expand_replies, render_prepared_inner
        from ournotes_bot.commands import resolve_command

        repo, source = self._current_repository(activity(1, '活动'))
        source.value = replace(source.value, title='/查卡池 999')
        result = resolve_command('/查活动 当前', repo)
        with patch('ournotes_bot.application.replies.visual_asset', return_value=None):
            prepared = render_prepared_inner(result.activity.text, result, repo, 'zh')
        self.assertTrue(prepared.image)
        self.assertEqual(prepared.image_caption, '/查榜线 jp 锁定活动1')
        batch = expand_replies([replace(prepared, image=None, pages=(prepared,) * 7)])
        self.assertEqual(len(batch), 5)
        self.assertIn('/查榜线 jp 锁定活动1', batch[-1].image_caption)
        self.assertIn('图片 5/7；/继续', batch[-1].image_caption)
        self.assertEqual(len(batch[-1].context.remaining), 2)

    def test_trial_aliases_and_cp_reminders_follow_type_not_ranking(self):
        from ournotes_bot.application.replies import activity_time_reply

        for kind in (1, 2, 99, None):
            record = activity(1, '活动', event_type_id=kind)
            repo, source = self._current_repository(record)
            with self.subTest(kind=kind):
                self.assertEqual('清 CP' in execute_activity('日程', repo, now=NOW).text, kind == 1)
                self.assertEqual('清 CP' in activity_time_reply(execute_activity('当前', repo), 'end'), kind == 1)
                if kind == 2:
                    for term in ('试炼演出', '演出试炼', '演出試煉', '类型 试炼演出', '类型2'):
                        reply = execute_activity(term, repo, now=NOW)
                        self.assertEqual(reply.status, 'success')
                        self.assertEqual(reply.views[0].activity_sheet.records[0].id, 1)
                        self.assertIn('演出试炼', reply.text)
                if kind == 99:
                    self.assertIn('类型名称未确认', execute_activity('1', repo, now=NOW).text)

    def test_trial_points_badges_and_power_keep_distinct_effects(self):
        from ournotes_bot.sources.haneoka.activity_details import project_details

        effects = [dict(bonusType=kind, resourceTypeConstraint=constraint,
                        targets={'band': {'name': ['MyGO!!!!!']}},
                        perRank=[{'rank': 1, 'percent': value}])
                   for kind, constraint, value in ((0, 2, 31), (2, 2, 17), (1, 3, 22), (2, 3, 12))]
        details = project_details(dict(eventType=2, effects=effects))
        record = activity(1, '活动', event_type_id=2, details=details)
        reply = execute_activity('1', Repository(catalog(activities=(record,))), now=NOW)
        self.assertIn('PT +31% · 徽章 +22%', info_text(reply.views[:1]))
        for label in ('活动 PT 加成：档位1：+31%', '徽章加成：档位1：+22%',
                      '战力加成：档位1：+17%', '战力加成：档位1：+12%'):
            self.assertIn(label, reply.text)

    def test_disabled_rankings_are_distinct_from_missing_source_flags(self):
        from ournotes_bot.sources.haneoka.info_catalog import convert_info

        identity = dict(releaseId='r-test', sourceId='s-test')
        event = dict(id=1, kind='game-event', eventType=2, title=['活动'],
                     rankingDisabled=True, musicRankingDisabled=True, totalMusicRankingDisabled=True)
        for known in (True, False):
            if not known:
                del event['musicRankingDisabled']
            info = convert_info({'jp': {'events': {'1': event}}, 'intl': {}}, identity, NOW)
            reply = execute_activity('1', Repository(catalog(activities=info.activities)), now=NOW)
            self.assertEqual(info.activities[0].ranking_modes, () if known else None)
            self.assertNotIn('本期不设排行榜', reply.text)
            self.assertEqual('开放榜制未获取' in reply.text, not known)

    def test_calendar_gap_boundary_next_and_missing_times(self):
        ended = activity(1, '上一期', NOW-100, NOW, display_end_at=NOW+500)
        repo = Repository(catalog(activities=(ended,)))
        result = execute_activity('日程', repo, now=NOW)
        self.assertEqual(result.calendar_time_status, 'related')
        self.assertIn('最近一期《上一期》已于', result.text)
        for metadata in ('资料来源', '资料版本', '本机获取', 'r-test-release'):
            self.assertNotIn(metadata, result.text)
        self.assertIn('还不能确定下一期', result.text)
        self.assertNotIn('清 CP', result.text)
        future = activity(2, '下一期', NOW+50, NOW+100, event_type_id=1)
        repo.snapshot = catalog(activities=(ended, future))
        self.assertIn('下一期《下一期》将于', execute_activity('日程', repo, now=NOW).text)
        self.assertIn('目前还没开始', execute_activity('日程', repo, now=NOW).text)
        current = execute_activity('日程', repo, now=NOW+50)
        self.assertIn('清 CP', current.text)
        self.assertEqual(current.calendar_time_status, 'exact')
        self.assertEqual((current.calendar_time.title,current.calendar_time.at),('下一期',NOW+100))
        self.assertIsNone(result.calendar_time)
        repo.snapshot = catalog(activities=(ended, future), cache_state='stale')
        self.assertNotIn('清 CP', execute_activity('日程', repo, now=NOW+50).text)
        self.assertIn('旧缓存', execute_activity('日程', repo, now=NOW+50).text)
        repo.snapshot = catalog(activities=(ended, future, activity(3, '时间未知', None, None)))
        self.assertIn('部分活动时间缺失', execute_activity('日程', repo, now=NOW).text)
        self.assertNotIn('下一期《', execute_activity('下期', repo, now=NOW).text)

    def test_calendar_keeps_intl_identity_and_rejects_ambiguous_schedules(self):
        from ournotes_bot.domain.info_catalog import ActivityCalendar
        jp = activity(1, '日服一期')
        intl = activity(2, '国际一期', NOW-200, NOW-100)
        repo = Repository(catalog(activities=(jp,), activity_calendars={
            'intl': ActivityCalendar((intl,), 'r-intl', 'intl-source', 'fixture')}))
        for alias in ('台服', '国际服', 'intl', 'tw', 'en', 'kr', '港服'):
            result = execute_activity(alias+' 日程', repo, now=NOW)
            self.assertIn('国际一期', result.text); self.assertNotIn('日服一期', result.text)
            label, zone = {'en': ('英服', 'UTC'), 'kr': ('韩服', 'UTC+9')}.get(alias, ('港澳台服', 'UTC+8'))
            self.assertIn(label, result.text)
            self.assertIn(f'（{zone}）', result.text)
            self.assertNotIn('r-intl', result.text)
        repo.snapshot = catalog(activities=(jp,))
        self.assertEqual(execute_activity('国际服 日程', repo, now=NOW).status, 'data_unavailable')
        repo.snapshot = catalog(activities=(jp, activity(3, '重叠')))
        ambiguous = execute_activity('日程', repo, now=NOW)
        self.assertIn('暂不能唯一确定', ambiguous.text)
        self.assertEqual(ambiguous.calendar_time_status, 'unavailable')
        self.assertTrue(ambiguous.calendar_time_withheld)

    def test_activity_merges_roles_by_card_type_and_id_and_keeps_known_partial_rewards(self):
        ref=CardRef(2,7)
        record=activity(1,'活动',bonus_cards=(ref,),reward_cards=(ref,CardRef(3,7)),pickup_cards=(ref,),
                        available_relations=frozenset({'bonus_cards','pickup_cards'}))
        repo=Repository(catalog(activities=(record,),cards=(card(7),),support_cards=(card(7,support=True),)))
        result=execute_activity('1',repo,now=NOW)
        self.assertEqual(result.text.count('/查卡 7'),1)
        self.assertEqual(result.text.count('/查留影卡 7'),1)
        member=next(r for r in result.views[0].rows if r.command=='/查卡 7')
        self.assertEqual(member.image_kind,'portrait')
        self.assertEqual(member.tags,('加成','奖励','展示'))
        self.assertEqual(member.label,'指定加成卡 · 卡牌奖励 · 活动展示卡')
        support=next(r for r in result.views[0].rows if r.command=='/查留影卡 7')
        self.assertEqual(support.image_kind,'wide')
        self.assertIn('卡牌奖励关联不完整',result.text)
        self.assert_same_text(result)

    def test_partly_known_up_cards_remain_visible_with_incomplete_notice(self):
        record=gacha(1,'卡池',pickup_cards=(CardRef(2,7),),available_relations=frozenset({'featured_cards'}))
        result=execute_gacha('1',Repository(catalog(gachas=(record,),cards=(card(7),))),now=NOW)
        self.assertIn('/查卡 7',result.text)
        self.assertIn('部分 UP 标记未确认',result.text)
        self.assertNotIn('没有标记 UP 卡',result.text)
        self.assert_same_text(result)

    def test_directory_captures_band_groups_and_profile_separates_prose(self):
        entry=person(1,'高松灯',fields={'height':{'zh':'155cm'},'description':{'zh':'完整简介'}})
        repo=Repository(catalog(characters=(entry,person(2,'三角初华','Ave Mujica'))))
        directory=execute_character('',repo).views[0]
        self.assertEqual(directory.layout,'directory')
        self.assertEqual([r.group for r in directory.rows],['MyGO!!!!!','Ave Mujica'])
        profile=execute_character('1',repo).views[0]
        self.assertEqual(next(r for r in profile.rows if r.title=='身高').kind,'fact')
        self.assertEqual(next(r for r in profile.rows if r.title=='简介').kind,'prose')
        self.assertEqual(next(r for r in profile.rows if r.title=='成员卡').kind,'links')

    def assert_same_text(self, result):
        self.assertEqual(result.text, info_text(result.views))

    def test_symbol_only_queries_are_invalid_before_catalog_reads(self):
        for execute, command in ((execute_character, '/查角色'), (execute_gacha, '/查卡池'), (execute_activity, '/查活动')):
            for term in ('!!!', '--', '??', '！ ？ -'):
                with self.subTest(command=command, term=term):
                    repo = Repository(catalog())
                    result = execute(term, repo)
                    self.assertEqual(result.status, 'invalid_arguments')
                    self.assertIn(command, result.text)
                    self.assertEqual(result.views, ())
                    self.assertEqual(repo.captures, 0)

    def test_history_symbol_only_terms_are_invalid_not_all_history(self):
        for execute in (execute_gacha, execute_activity):
            for term in ('历史 !!!', '历史 --', '历史 ??'):
                with self.subTest(execute=execute.__name__, term=term):
                    repo = Repository(catalog(gachas=(gacha(1, '旧池', end=NOW),),
                                              activities=(activity(1, '旧活动', end=NOW),)))
                    result = execute(term, repo, now=NOW)
                    self.assertEqual(result.status, 'invalid_arguments')
                    self.assertEqual(result.views, ())
                    self.assertEqual(repo.captures, 0)

    def test_jp_activity_symbol_term_does_not_request_current_event(self):
        result = execute_activity('jp !!!', Repository(catalog()))
        self.assertEqual(result.status, 'invalid_arguments')
        self.assertIn('/查活动', result.text)

    def test_name_matcher_rejects_empty_normalized_terms(self):
        records = (gacha(1, '当前池'), gacha(2, '未来池', start=NOW + 1))
        for term in ('', '  ', '!!!', '--', '??'):
            with self.subTest(term=term), self.assertRaises(ValueError):
                named_matches(records, term)

    def test_real_empty_arguments_use_roster_current_pools_and_current_activity(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'),),
                                  gachas=(gacha(1, '当前池'), gacha(2, '未来池', start=NOW + 1))))
        self.assertIn('/查角色 1', execute_character('  ', repo).text)
        result = execute_gacha('  ', repo, now=NOW)
        self.assertIn('/查卡池 1', result.text)
        self.assertNotIn('/查卡池 2', result.text)
        live, source = self._current_repository(activity(1, '当前活动'))
        result = execute_activity('  ', live, now=NOW)
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.views[0].layout, 'activity-summary')
        self.assertEqual(result.views[0].title, '当前活动')
        self.assertEqual(source.calls, [])
        self.assertIn('实时活动', execute_activity('当前', live).text)
        self.assertEqual(source.calls, ['jp'])

    def test_character_directory_groups_all_roster_even_without_cards(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'), person(2, '千早爱音'), person(3, '三角初华', 'Ave Mujica'))))
        result = execute_character('', repo)
        self.assertEqual(repo.captures, 1)
        self.assertEqual(len(result.views), 1)
        self.assertIn('/查角色 3', result.text)
        self.assert_same_text(result)

    def test_character_id_and_builtin_alias_use_same_profile(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'),), cards=(card(1),)))
        self.assertEqual(execute_character('1', repo).text, execute_character('tmr', repo).text)
        self.assertEqual(execute_character('灯', repo).views[0].layout, 'character')

    def test_character_custom_alias_and_band_alias_follow_existing_registry(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'), person(2, '千早爱音'))))
        self.assertEqual(execute_character('灯皇', repo).views[0].title, '高松灯')
        self.assertEqual(len(execute_character('卖狗', repo).views[0].rows), 2)

    def test_profile_only_shows_official_nickname_and_exact_name_wins(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'),
                                            person(2, '千早爱音', fields={'nickname': {'zh': 'tmr'}}))))
        profile = execute_character('tmr', repo)
        self.assertEqual(profile.views[0].title, '千早爱音')
        self.assertIn('昵称\ntmr', profile.text)
        for alias in ('灯皇', '羽丘诗人', '灯灯', '灯宝'):
            result = execute_character(alias, repo)
            self.assertEqual(result.views[0].title, '高松灯')
            self.assertNotIn('常用查名', result.text)
            self.assertNotIn(alias, result.text)

    def test_character_explicit_band_filter_and_alias(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'), person(2, '千早爱音'), person(3, '三角初华', 'Ave Mujica'))))
        for term in ('乐队=MyGO', '乐队=卖狗', '乐队＝MyGO!!!!!'):
            result = execute_character(term, repo)
            self.assertEqual([r.command for r in result.views[0].rows], ['/查角色 1', '/查角色 2'])
        self.assertEqual(execute_character('乐队=', repo).status, 'invalid_arguments')
        self.assertEqual(execute_character('乐队=不存在', repo).status, 'no_results')

    def test_character_mixed_profiles_union_then_intersection(self):
        def member(ident, name, part, band='MyGO!!!!!'):
            return person(ident, name, band, fields={'bandPart': {'ja': part}})
        repo = Repository(catalog(characters=(member(1, '高松灯', 'Vo.'), member(2, '千早爱音', 'Gt.'),
                                              member(3, '要乐奈', 'Gt.'), member(4, '椎名立希', 'Dr.'),
                                              member(5, '若叶睦', 'Gt.', 'Ave Mujica'))))
        for query in ('#2', 'id2', '灯 id2 MyGO guitar', '乐队=MyGO 担当=吉他 灯 爱音', 'Anon Tokyo'):
            with self.subTest(query=query):
                view = execute_character(query, repo).views[0]
                self.assertEqual((view.layout, view.title), ('character', '千早爱音'))
        for query in ('MyGO Ave Mujica 吉他', 'Gt.', 'GUITAR', '爱音 野猫 睦'):
            with self.subTest(query=query):
                view = execute_character(query, repo).views[0]
                self.assertEqual(view.layout, 'directory')
                self.assertEqual([p.id for p in view.characters], [2, 3, 5])
        for query in ('MyGO 鼓手', 'MyGO鼓手', 'MyGODr'):
            self.assertEqual(execute_character(query, repo).views[0].title, '椎名立希')

    def test_character_role_filter_covers_dual_roles_and_band_intersection(self):
        people = (
            person(1, '样例一', fields={'bandPart': {'ja': 'Gt.'}}),
            person(2, '样例二', 'Ave Mujica', fields={'bandPart': {'ja': 'Gt.&Vo.'}}),
            person(3, '样例三', 'Ave Mujica', fields={'bandPart': {'ja': 'DJ&Mp.'}}),
            person(4, '资料未确认'),
        )
        repo = Repository(catalog(characters=people))
        for query, expected in (
            ('担当=吉他', [1, 2]), ('乐队＝Ave Mujica 担当=Gt.', [2]),
            ('担当=ボーカル 乐队=Ave Mujica', [2]), ('担当=DJ', [3]), ('担当=操控', [3]),
        ):
            with self.subTest(query=query):
                result = execute_character(query, repo)
                self.assertEqual([p.id for p in result.views[0].characters], expected)
                self.assertEqual(result.views[0].layout, 'character' if len(expected) == 1 else 'directory')
        self.assertIn('担当未确认', execute_character('担当=吉他', repo).text)
        self.assertNotIn('担当未确认', execute_character('乐队=Ave Mujica 担当=吉他', repo).text)
        self.assertEqual(execute_character('担当=鼓', repo).status, 'no_results')
        for query in ('担当=吉他 担当=主唱', 'Guitar Vo', '吉他 主唱'):
            self.assertEqual([p.id for p in execute_character(query, repo).views[0].characters], [1, 2])
        for query in ('担当=', '担当=未知', '乐队= 担当=吉他'):
            self.assertEqual(execute_character(query, repo).status, 'invalid_arguments')

    def test_mujica_uses_civilian_title_and_preserves_stage_name_search(self):
        repo = Repository(catalog(characters=(person(7, 'Mortis / 若叶睦', 'Ave Mujica'),)))
        for term in ('7', 'Mortis', '若叶睦', '睦头'):
            result = execute_character(term, repo)
            self.assertEqual(result.views[0].title, '若叶睦')
            self.assertIn('艺名\nMortis', result.text)
            self.assertIn('/查卡 角色=若叶睦', result.text)

    def test_character_ambiguous_partial_keeps_candidates(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'), person(2, '高桥测试'))))
        result = execute_character('高', repo)
        self.assertIn('/查角色 1', result.text)
        self.assertIn('/查角色 2', result.text)
        self.assertEqual(result.views[0].layout, 'directory')
        self.assertTrue(all(row.group == 'MyGO!!!!!' for row in result.views[0].rows))

    def test_character_numeric_lookup_is_not_prefix_or_name(self):
        repo = Repository(catalog(characters=(person(11, '1'),)))
        self.assertEqual(execute_character('1', repo).status, 'no_results')

    def test_character_id_rejects_digits_joined_by_name_normalization(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'), person(12, '千早爱音'))))
        for term in ('-1', '－１', '1-2'):
            with self.subTest(term=term):
                self.assertEqual(execute_character(term, repo).status, 'invalid_arguments')
        self.assertEqual(execute_character(' １ ', repo).views[0].title, '高松灯')
        self.assertEqual(execute_character('01', repo).status, 'no_results')
        mixed = execute_character('1 2', repo)
        self.assertEqual(mixed.views[0].title, '高松灯')
        self.assertIn('未找到角色 ID 2', mixed.text)
        self.assertEqual(mixed.views[0].visual_footer, ('未找到角色 ID 2',))

    def test_single_latin_letter_requires_an_exact_name_or_alias(self):
        people = (person(1, 'Tomori', 'MyGO!!!!!'), person(2, 'Nyamu', 'Ave Mujica'))
        repo = Repository(catalog(characters=people))
        for term in ('m', '乐队=m'):
            with self.subTest(term=term):
                self.assertEqual(execute_character(term, repo).status, 'no_results')
        self.assertEqual(execute_character('Tomo', repo).views[0].title, 'Tomori')
        millsage = person(3, '伊沢なつめ', 'millsage')
        repo = Repository(catalog(characters=(*people, millsage)))
        for term in ('Ｍ', '乐队=m'):
            with self.subTest(term=term):
                result = execute_character(term, repo)
                self.assertEqual(result.views[0].title, '伊沢なつめ')

    def test_character_profile_keeps_lookup_links_without_card_statistics(self):
        member = card(1)
        support = card(1, support=True, people=(1, 1, 2))
        repo = Repository(catalog(characters=(person(1, '高松灯'),), cards=(member, member), support_cards=(support, support)))
        result = execute_character('1', repo)
        self.assertNotIn('张', result.text)
        self.assertIn('/查卡 角色=高松灯', result.text)
        self.assertIn('/查留影卡 角色=高松灯', result.text)
        self.assert_same_text(result)

    def test_character_incomplete_links_do_not_claim_exact_count(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'),), cards=(card(1, people=(), complete=False),)))
        self.assertNotIn('张', execute_character('1', repo).text)

    def test_character_missing_profile_fields_do_not_invent_facts(self):
        repo = Repository(catalog(characters=(person(1, '高松灯', fields={'height': {'ja': '155'}}),)))
        result = execute_character('1', repo)
        self.assertNotIn('生日', result.text)
        self.assertNotIn('155cm', result.text)
        self.assertIn('155', result.text)

    def test_missing_source_differs_from_confirmed_empty(self):
        missing = catalog(metadata={'info_catalog_available': {}})
        for execute in (execute_character, execute_gacha, execute_activity):
            term = '列表' if execute is execute_activity else ''
            self.assertEqual(execute(term, Repository(missing)).status, 'data_unavailable')
            self.assertEqual(execute(term, Repository(catalog())).status, 'no_results')

    def test_stale_cache_warning_present_for_results_and_empty_search(self):
        repo = Repository(catalog(characters=(person(1, '高松灯'),), cache_state='stale'))
        for term in ('1', '999'):
            self.assertIn('旧缓存', execute_character(term, repo).text)
        self.assertIn('旧缓存', execute_gacha('', repo, now=NOW).text)

    def test_gacha_current_uses_closed_open_interval_and_excludes_unknown_dates(self):
        records = (gacha(1, '刚开始', start=NOW), gacha(2, '刚结束', end=NOW),
                   gacha(3, '未来', start=NOW + 1), gacha(4, '未知', start=None, end=None))
        repo = Repository(catalog(gachas=records))
        result = execute_gacha('当前', repo, now=NOW)
        self.assertEqual(repo.captures, 1)
        self.assertEqual(result.views[0].layout, 'detail')
        self.assertEqual([g.id for g in result.views[0].gacha_sheet.records], [1])
        self.assertIn('实际抽取资格以游戏内为准', result.text)
        self.assert_same_text(result)

    def test_gacha_unknown_dates_are_not_1970_or_permanent(self):
        repo = Repository(catalog(gachas=(gacha(1, '未知', start=None, end=None),)))
        self.assertEqual(execute_gacha('当前', repo, now=NOW).status, 'no_results')
        detail = execute_gacha('1', repo, now=NOW)
        self.assertIn('开始：未确认', detail.text)
        self.assertIn('开放时间未确认', detail.text)
        self.assertNotIn('1970', detail.text)
        self.assertNotIn('永久', detail.text)

    def test_gacha_history_filters_and_numeric_id_wins(self):
        repo = Repository(catalog(gachas=(gacha(1, '旧池', end=NOW), gacha(2, '1'), gacha(3, '新池'))))
        history = execute_gacha('历史', repo, now=NOW)
        self.assertIn('旧池', history.text)
        self.assertNotIn('新池', history.text)
        self.assertEqual(execute_gacha('1', repo, now=NOW).views[0].title, '旧池')

    def test_gacha_directory_and_time_filters_keep_distinct_scopes(self):
        repo = Repository(catalog(gachas=(
            gacha(12, '已结束的池', end=NOW),
            gacha(13, '同日结束的池', start=NOW - 200, end=NOW),
            gacha(14, '未来池', start=NOW + 1),
            gacha(15, '未知时间池', start=None, end=None),
        )))
        def ids(query):
            return tuple(row.command for row in execute_gacha(query, repo, now=NOW).views[0].rows)
        self.assertEqual(ids(''), ('/查卡池 14',))
        self.assertEqual(ids('JP'), ids(''))
        self.assertEqual(ids('全部'), ids('列表'))
        self.assertEqual(ids('ALL'), ids('列表'))
        self.assertEqual(ids('最近'), ('/查卡池 12', '/查卡池 13'))
        self.assertEqual(execute_gacha('历史　１２', repo, now=NOW).views[0].title, '已结束的池')
        self.assertEqual(ids('ID １２到１４'), ('/查卡池 14', '/查卡池 12', '/查卡池 13'))
        for query in ('-12', '1-2-3', '012', 'ID 14到12', 'ID 0到12', 'hk 当前'):
            with self.subTest(query=query):
                self.assertEqual(execute_gacha(query, repo, now=NOW).status, 'invalid_arguments')
        self.assertEqual(execute_gacha('ID=12', repo, now=NOW).views[0].title, '已结束的池')

    def test_gacha_list_displays_deduplicated_up_and_only_links_explicit_activity(self):
        from ournotes_bot.domain.info_catalog import ActivityFact, ActivitySection

        picked = CardRef(2, 7)
        event = activity(4, '明确关联', details=(ActivitySection('卡池', (
            ActivityFact('已收录卡池', gacha_id='12'), ActivityFact('重复关联', gacha_id='12'),
        )),))
        coincident = activity(5, '仅时间重合')
        record = gacha(12, '限定池', category='fixture', limited=True,
                       display_condition=2, pickup_cards=(picked, picked))
        unknown = gacha(13, '标记缺失', available_relations=frozenset({'featured_cards'}))
        repo = Repository(catalog(gachas=(record, unknown), activities=(event, coincident)))
        listing = execute_gacha('', repo, now=NOW)
        self.assertIn('UP', listing.text)
        self.assertEqual(listing.text.count('成员卡 ID 7'), 1)
        self.assertIn('限定', listing.text)
        self.assertIn('已收录展示卡，UP 标记未确认', execute_gacha('13', repo, now=NOW).text)
        detail = execute_gacha('12', repo, now=NOW)
        self.assertIn('已确认 UP 卡 1 张，部分 UP 标记未确认', detail.text)
        self.assertIn('有展示条件', detail.text)
        self.assertEqual(detail.text.count('/查活动 4'), 1)
        self.assertNotIn('/查活动 5', detail.text)
        self.assertIn('来源分类：fixture', detail.text)
        stars = gacha(14, '星钻池', category='stars')
        tickets = gacha(15, '票券池', category='ticket')
        categorized = Repository(catalog(gachas=(record, stars, tickets)))
        result = execute_gacha('分类＝星钻 ID 12到15', categorized, now=NOW)
        self.assertIn('星钻招募', result.text)
        self.assertIn('卡池的分类未确认', result.text)
        self.assertEqual(result.views[0].title, '星钻池')
        self.assertEqual(result.views[0].layout, 'detail')
        self.assertIn('限定标记：是', detail.text)
        self.assertIn('当前快照缺少卡牌详情', detail.text)
        self.assert_same_text(detail)

    def test_gacha_up_includes_every_snap_guest_and_conjunction_spans_cards(self):
        members = (card(65, people=(1,)), card(66, people=(2,)))
        snaps = (card(65, support=True, people=(2, 3)),)
        a, b, snap = CardRef(2, 65), CardRef(2, 66), CardRef(3, 65)
        pools = (gacha(1, '同池', pickup_cards=(a, snap, snap), category='stars'),
                 gacha(2, '第二池', pickup_cards=(a,), category='ticket', end=NOW),
                 gacha(3, '第三池', pickup_cards=(b,), category='stars'),
                 gacha(4, '只有展示', featured_cards=(a, b, snap), category='bonus'))
        repo = Repository(catalog(gachas=pools, cards=members, support_cards=snaps,
                                   characters=(person(1, '高松灯'), person(2, '千早爱音'),
                                               person(3, '若叶睦', 'Ave Mujica'))))
        samples = {'灯 爱音': [3, 2, 1], '灯+爱音': [1], '灯 + 睦': [1], 'UP=灯': [2, 1],
                   'Ave Mujica': [1], '成员卡 爱音': [3], '留影卡 爱音': [1], 'MyGO': [3, 2, 1],
                   '成员卡65': [2, 1], '留影卡 65': [1], '留影卡#65': [1], '留影卡65+成员卡65': [1], '留影卡 65+成员卡 65': [1],
                   '成员卡 爱音+灯': [], '65': [], '历史 票券': [2], '星钻 进行中': [3, 1], '星钻进行中': [3, 1], '星钻灯': [1],
                   '当前 分类=stars': [3, 1], 'T.G.W 特典': [4], 'bonus': [4], '特典': [4]}
        for query, expected in samples.items():
            with self.subTest(query=query):
                reply = execute_gacha(query, repo, now=NOW)
                if expected:
                    view = reply.views[0]
                    self.assertEqual([p.id for p in view.gacha_sheet.records], expected)
                    self.assertEqual(view.layout, 'detail' if len(expected) == 1 else 'list')
                else:
                    self.assertEqual(reply.status, 'no_results')
        for bad in ('灯+', '灯+未知', '分类=未知', '+爱音', '成员卡-1', '留影卡0'):
            self.assertEqual(execute_gacha(bad, repo, now=NOW).status, 'invalid_arguments')
        from ournotes_bot.rendering.event_gacha_html import build_event_gacha
        view = execute_gacha('all', repo, now=NOW).views[0]
        sheet = build_event_gacha(view, lambda _: None)
        picked = {r['id']: [(c['kind'], c['id']) for c in r['picks']] for r in sheet.model['entries']}
        self.assertEqual(picked[1], [('MemberCard', 65), ('SupportCard', 65)])
        self.assertEqual(picked[4], [])

    def test_gacha_up_card_types_same_id_and_duplicates_remain_correct(self):
        refs = (CardRef(3, 7), CardRef(2, 7), CardRef(2, 7))
        repo = Repository(catalog(gachas=(gacha(1, '混合池', pickup_cards=refs),),
            cards=(card(7, title='成员标题'),), support_cards=(card(7, support=True, title='留影标题'),)))
        result = execute_gacha('1', repo, now=NOW)
        self.assertEqual(result.text.count('/查卡 7'), 1)
        self.assertEqual(result.text.count('/查留影卡 7'), 1)
        self.assertIn('成员标题', result.text)
        self.assertIn('留影标题', result.text)
        self.assertLess(result.text.index('/查卡 7'), result.text.index('/查留影卡 7'))

    def test_gacha_missing_up_mapping_differs_from_known_empty(self):
        missing = gacha(1, '缺字段')
        empty = gacha(2, '确认为空', available_relations=frozenset({'pickup_cards'}))
        repo = Repository(catalog(gachas=(missing, empty)))
        self.assertIn('未提供 UP 卡关联', execute_gacha('1', repo, now=NOW).text)
        self.assertIn('没有标记 UP 卡', execute_gacha('2', repo, now=NOW).text)

    def test_gacha_condition_does_not_decode_account_eligibility_or_pity(self):
        repo = Repository(catalog(gachas=(gacha(1, '条件池', display_condition=2, limited=True),)))
        result = execute_gacha('1', repo, now=NOW)
        self.assertIn('有展示条件', result.text)
        self.assertNotIn('必出', result.text)
        self.assertNotIn('概率', result.text)

    def test_long_gacha_lists_leave_actual_pagination_to_renderer(self):
        records = tuple(gacha(i, f'卡池{i}') for i in range(1, 15))
        result = execute_gacha('', Repository(catalog(gachas=records)), now=NOW)
        self.assertEqual(len(result.views), 1)
        self.assertEqual(sum(len(v.rows) for v in result.views), 14)
        self.assert_same_text(result)

    def test_activity_history_never_reads_current_source_or_gives_ranking_command(self):
        record = activity(1, '过去活动', end=NOW - 1, reward_cards=(CardRef(2, 7),),
                          available_relations=frozenset({'reward_cards'}), song_ids=(101,))
        repo = Repository(catalog(activities=(record,), cards=(card(7),)))
        result = execute_activity('1', repo, now=NOW)
        self.assertEqual(repo.captures, 1)
        self.assertIn('/查卡 7', result.text)
        self.assertIn('/查曲 101', result.text)
        self.assertNotIn('/查榜线', result.text)
        self.assertIn('关联歌曲', result.text)
        self.assertNotIn('不据此判断是否为挑战歌曲', result.text)
        self.assert_same_text(result)

    def test_activity_list_embeds_typed_card_strips_and_partial_relation_notice(self):
        record=activity(1,'活动',bonus_cards=(CardRef(2,8),),reward_cards=(CardRef(2,7),),
                        pt_cards=(CardRef(2,7),),exchange_cards=(CardRef(3,7),),
                        available_relations=frozenset({'bonus_cards'}))
        result=execute_activity('列表',Repository(catalog(activities=(record,),cards=(card(7),),
                                support_cards=(card(7,support=True),))),now=NOW)
        entry=result.views[0].rows[0]
        self.assertEqual(entry.kind,'banner')
        cards=[r for r in entry.children if r.kind=='card']
        self.assertEqual([r.image_kind for r in cards],['portrait','wide'])
        self.assertEqual([r.label for r in cards],['PT','兑换'])
        self.assertNotIn('/查卡 8',result.text)
        self.assertIn('/查卡 7',result.text)
        self.assertIn('/查留影卡 7',result.text)
        self.assertIn('卡牌奖励关联不完整',result.text)
        self.assert_same_text(result)

    def test_activity_history_uses_end_not_display_end(self):
        record = activity(1, '结算期', end=NOW - 1, display_end_at=NOW + 100)
        repo = Repository(catalog(activities=(record, activity(2, '正在进行'))))
        result = execute_activity('历史', repo, now=NOW)
        self.assertEqual(result.views[0].title, '结算期')
        self.assertEqual([r.id for r in result.views[0].activity_sheet.records], [1])

    def test_activity_foreign_history_is_invalid_without_network(self):
        self.assertEqual(execute_activity('hk 历史', Repository(catalog())).status, 'invalid_arguments')

    def _current_repository(self, static):
        event = EventSnapshot('jp', '1', '当前活动', 'nowOn', (NOW - 100) * 1000, (NOW + 100) * 1000,
                              (EventSong('5', '101', '挑战曲', collect_status='collecting'),), source='haneoka')
        source = CurrentSource(event)
        repo = SimpleNamespace(event_cutoffs=source, capture_catalog=lambda: catalog(activities=(static,), cards=(card(7),)))
        return repo, source

    def test_current_activity_links_confirmed_total_without_fetching_scores(self):
        from dataclasses import replace
        from unittest.mock import Mock
        from ournotes_bot.rendering.info_layout import render_info
        repo, source = self._current_repository(activity(1, '活动'))
        source.total_rankings = Mock(connected=True)
        self.assertNotIn('挑战歌曲总榜', execute_activity('当前', repo).text)
        source.value = replace(source.value, total_ranking_enabled=True)
        answer = execute_activity('当前', repo)
        self.assertIn('/查榜线 jp 锁定活动1 总榜', answer.text)
        self.assertNotIn('T100', answer.text)
        self.assertTrue(any(p.image and '挑战歌曲总榜' in p.text for p in render_info(answer)))
        self.assertNotIn('挑战歌曲总榜', execute_activity('加成', repo).text)
        source.total_rankings.capture.assert_not_called()

    def test_ended_activity_links_only_unambiguous_local_history_and_omits_scores(self):
        from dataclasses import replace
        from unittest.mock import Mock
        total = activity(4, '已结束有总榜', start=NOW - 2000, end=NOW - 100, ranking_modes=('挑战歌曲总榜',))
        old = activity(1, '旧榜制', start=NOW - 4000, end=NOW - 3000)
        source = CurrentSource(None)
        source.total_rankings = Mock(connected=True)
        source.total_rankings.history.events.return_value = ()
        repo = SimpleNamespace(event_cutoffs=source, capture_catalog=lambda: catalog(activities=(old, total)))
        self.assertNotIn('挑战歌曲总榜', execute_activity('1', repo, now=NOW).text)
        result = execute_activity('4', repo, now=NOW)
        self.assertIn('挑战歌曲总榜', result.text)
        self.assertNotIn('/查榜线', result.text)
        event = EventSnapshot('jp', '4', total.title, 'end', (NOW - 2000)*1000, (NOW - 100)*1000, ())
        source.total_rankings.history.events.return_value = (event,)
        self.assertIn('/查榜线 jp id4 总榜', execute_activity('4', repo, now=NOW).text)
        wrong = replace(event, start_ms=event.start_ms - 1000)
        for candidates in ((wrong,), (wrong, event), (event, event)):
            source.total_rankings.history.events.return_value = candidates
            self.assertNotIn('/查榜线', execute_activity('4', repo, now=NOW).text)
        self.assertEqual(source.calls, [])
        source.total_rankings.archived.assert_not_called()
        source.total_rankings.history.latest.assert_not_called()

    def test_current_activity_same_id_and_dates_can_attach_static_cards(self):
        record = activity(1, '静态标题', bonus_cards=(CardRef(2, 7),), available_relations=frozenset({'bonus_cards'}))
        repo, source = self._current_repository(record)
        result = execute_activity('当前', repo)
        self.assertEqual(source.calls, ['jp'])
        self.assertIn('/查榜线 jp 锁定活动1', result.text)
        self.assertIn('歌曲 ID 101', result.text)
        self.assertNotIn('歌曲ID=', result.text)
        self.assertIn('/查卡 7', result.text)
        self.assert_same_text(result)

    def test_current_activity_does_not_repeat_live_challenge_as_static_related_song(self):
        record = activity(1, '活动', song_ids=(101, 102))
        repo, _ = self._current_repository(record)
        result = execute_activity('当前', repo)
        self.assertEqual(result.text.count('歌曲 ID 101'), 1)
        self.assertIn('/查榜线 jp 锁定活动1', result.text)
        self.assertIn('歌曲 ID 101', result.text)
        self.assertNotIn('歌曲ID=', result.text)
        self.assertNotIn('/查曲 101', result.text)
        self.assertIn('/查曲 102', result.text)
        self.assert_same_text(result)

    def test_current_activity_uses_same_snapshot_art_only_after_event_identity_matches(self):
        from dataclasses import replace
        record=activity(1,'活动',image_url='verified:banner')
        repo,source=self._current_repository(record)
        source.value=replace(source.value,banner='tracker:banner',songs=(replace(source.value.songs[0],jacket='tracker:jacket'),))
        song=SimpleNamespace(id=101,title='静态歌曲',jacket_url='verified:jacket')
        repo.capture_catalog=lambda:catalog(activities=(record,),songs=(song,))
        answer=execute_activity('当前',repo)
        self.assertEqual(answer.views[0].hero_url,'verified:banner')
        self.assertEqual(next(r.image_url for r in answer.views[0].rows if r.kind=='song'),'verified:jacket')
        repo.capture_catalog=lambda:catalog(activities=(replace(record,end_at=NOW+1),),songs=(song,))
        answer=execute_activity('当前',repo)
        self.assertEqual(answer.views[0].hero_url,'tracker:banner')
        self.assertEqual(next(r.image_url for r in answer.views[0].rows if r.kind=='song'),'tracker:jacket')
        source.value=replace(source.value,server='en')
        repo.capture_catalog=lambda:catalog(activities=(record,),songs=(song,))
        self.assertEqual(next(r.image_url for r in execute_activity('en',repo).views[0].rows if r.kind=='song'),'tracker:jacket')

    def test_current_activity_mismatched_window_does_not_attach_wrong_cards(self):
        record = activity(1, '旧复刻', start=NOW - 1000, bonus_cards=(CardRef(2, 7),),
                          available_relations=frozenset({'bonus_cards'}))
        repo, _ = self._current_repository(record)
        self.assertNotIn('/查卡 7', execute_activity('当前', repo).text)

    def test_current_activity_matching_window_wrong_id_does_not_attach_cards(self):
        record = activity(2, '另一活动', bonus_cards=(CardRef(2, 7),), available_relations=frozenset({'bonus_cards'}))
        repo, _ = self._current_repository(record)
        self.assertNotIn('/查卡 7', execute_activity('当前', repo).text)


class ActivityAnnouncementTests(unittest.TestCase):
    def test_only_explicit_body_event_period_is_used(self):
        from ournotes_bot.sources.haneoka.activity_announcements import announced_time
        row = dict(title='イベント「次のステージ」開催予告！',
                   text='【イベント開催期間】\n2026/10/30(金) 15:00 ～ 2026/11/07(土) 14:59', text_truncated=False)
        name, stamp = announced_time(row, 'jp')
        from datetime import datetime, timezone
        self.assertEqual(name, '次のステージ')
        self.assertEqual(stamp, datetime(2026,10,30,6,tzinfo=timezone.utc).timestamp())
        decorated = '✦ 開催期間2026/10/30(金) 15:00 ～ 2026/11/07(土) 14:59'
        self.assertEqual(announced_time({**row, 'text':decorated}, 'jp'), (name, stamp))
        self.assertIsNone(announced_time({**row, 'text':'表示対象の開催期間2026/10/30(金) 15:00'}, 'jp'))
        self.assertIsNone(announced_time({**row, 'text':decorated+'\n'+row['text']}, 'jp'))

        for change in ({'text_truncated':True}, {'text':'【ランキング結果集計期間】\n2026/10/30(金) 15:00'},
                       {'text':'2026/10/30(金) 15:00'}, {'title':'イベント「次のステージ」延期のお知らせ'},
                       {'text':row['text']+'\n延期となります'}, {'text':'【イベント開催期間】\n2026/02/30 15:00'}):
            self.assertIsNone(announced_time({**row,**change},'jp'))
        self.assertIsNotNone(announced_time({**row,'text':row['text']+'\n内容は予告なく変更する場合がございます'},'jp'))
        en=dict(title='Challenge Live Event "Next" Coming Soon!',text='Event Period: 2026/10/30 06:00 - 2026/11/07 05:59 (UTC)',text_truncated=False)
        self.assertEqual(announced_time(en,'intl')[1],stamp)
        self.assertIsNone(announced_time({**en,'text':en['text'].replace(' (UTC)','')},'intl'))

    def test_notice_identity_change_missing_body_and_explicit_future(self):
        from unittest.mock import Mock
        from ournotes_bot.sources.haneoka.activity_announcements import ActivityAnnouncements
        from ournotes_bot.sources.errors import ChartDataError
        from datetime import datetime, timezone
        now = datetime(2026,10,26,tzinfo=timezone.utc).timestamp()
        row=dict(id=10,title='イベント「次のステージ」開催予告！',startAt=int(now-100),endAt=None,updatedAt=int(now-10))
        index=dict(observed_at='2026-10-26T00:00:00Z',rows=[row])
        full={**row,'text':'【イベント開催期間】\n2026/10/30(金) 15:00 ～ 2026/11/07(土) 14:59','text_truncated':False}
        notices=Mock();notices.read.side_effect=[index,{**index,'rows':[full]}]
        result,note,withheld=ActivityAnnouncements(notices).next('jp',now)
        self.assertFalse(withheld)
        self.assertEqual(result.title,'次のステージ');self.assertTrue(result.url.endswith('/jp/ja/announcements/10/'))
        self.assertEqual(notices.read.call_count,2)
        revision={**row,'id':11,'updatedAt':int(now),'title':'イベント「次のステージ」について'}
        revised={**revision,'text':'開催を中止します','text_truncated':False}
        revised_index={**index,'rows':[revision,row]}
        notices.read.side_effect=[revised_index,{**index,'rows':[revised]},{**index,'rows':[full]}]
        result,note,withheld=ActivityAnnouncements(notices).next('jp',now)
        self.assertTrue(withheld)
        self.assertIsNone(result);self.assertIn('延期或调整',note)
        notices.read.side_effect=[index,{**index,'observed_at':'different','rows':[full]}]
        result,_,withheld=ActivityAnnouncements(notices).next('jp',now)
        self.assertIsNone(result);self.assertTrue(withheld)
        notices.read.side_effect=[index,ChartDataError('missing body')]
        result,note,withheld=ActivityAnnouncements(notices).next('jp',now)
        self.assertFalse(withheld)
        self.assertIsNone(result);self.assertIn('暂不能确认',note)
        notices.read.side_effect=ChartDataError('unavailable')
        self.assertIn('读取失败',ActivityAnnouncements(notices).next('jp',now)[1])

    def test_gap_uses_verified_notice_when_next_calendar_entry_is_absent(self):
        from unittest.mock import Mock
        from ournotes_bot.domain.info_catalog import AnnouncedActivity
        repo=Repository(catalog(activities=(activity(1,'最近一期',NOW-100,NOW),)))
        repo.activity_announcements=Mock()
        repo.activity_announcements.next.return_value=(AnnouncedActivity('下一期公告',NOW+100,
             'https://haneoka.org/jp/ja/announcements/10/','fixture'),'',False)
        result=execute_activity('日程',repo,now=NOW)
        self.assertIn('最近一期',result.text);self.assertIn('公告预告《下一期公告》将于',result.text)
        self.assertIn('/announcements/10/',result.text);self.assertNotIn('清 CP',result.text)
        self.assertNotIn('还不能确定',result.text)
        repo.activity_announcements.next.assert_called_once_with('jp',NOW)
        announced, _, _ = repo.activity_announcements.next.return_value
        repo.activity_announcements.next.return_value = (announced, '公告列表未完全核对。', True)
        partial = execute_activity('下期', repo, now=NOW)
        self.assertIn('下一期公告', partial.text)
        self.assertEqual(partial.calendar_time_status, 'related')
        self.assertTrue(partial.calendar_time_withheld)
        self.assertIsNone(partial.calendar_time)


class PublicQueryContractTests(unittest.TestCase):

    def test_arena_timeline_validates_all_four_scores_before_caching(self):
        import json
        from ournotes_bot.domain.public_queries import PublicQueryError
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries

        calls, now = [], 1000
        values = ['123', '110', None, '0']
        sample = dict(atMs=900000, scores=values)

        def fetch(url, limit, timeout):
            calls.append(url)
            if response == 429:
                return 429, b'{}', {'retry-after': '90'}
            return 200, json.dumps(response).encode(), {}

        source = PublicQueries(fetch=fetch, clock=lambda: now)
        for response in ({}, {'cutoffs': [sample, sample]}, {'cutoffs': [sample, dict(sample, atMs=800000)]},
                         {'cutoffs': [sample], 'region': 'jp'}, {'cutoffs': [sample], 'seasonId': 8},
                         {'cutoffs': [dict(sample, atMs=True)]}, {'cutoffs': [dict(sample, scores=values[:-1])]},
                         *({'cutoffs': [dict(sample, scores=values[:3]+[bad])]}
                           for bad in (-1, True, 100, '-1', '00', '1.0', '9007199254740992'))):
            with self.subTest(response=response), self.assertRaises(PublicQueryError) as caught:
                source.arena_timeline('hk', 7, 1)
            self.assertEqual(caught.exception.status, 'invalid_source')
            self.assertFalse(source.cache)
        response = dict(cutoffs=[sample], standings={'atMs': 950000, 'points': [444]*100})
        self.assertEqual(source.arena_timeline('hk', 7, 1),
                         {1: {900000: 123}, 10: {900000: 110}, 50: {900000: None}, 100: {900000: None}})
        self.assertTrue(calls[-1].endswith('/tw/arena/seasons/7/leagues/1/timeline'))
        count = len(calls)
        response = 429
        now += 179
        self.assertEqual(source.arena_timeline('tw', 7, 1)[10], {900000: 110})
        self.assertEqual(len(calls), count)
        now += 1
        for _ in range(2):
            with self.assertRaises(PublicQueryError) as caught:
                source.arena_timeline('tw', 7, 1)
            self.assertEqual((caught.exception.status, caught.exception.retry_after), ('rate_limited', 90))
        self.assertEqual(len(calls), count + 1)
        response = dict(cutoffs=[])
        now += 90
        self.assertEqual(source.arena_timeline('tw', 7, 1)[1], {})

    def test_arena_timeline_maps_mixed_rows_by_declared_rank_and_rejects_bad_contracts(self):
        import json
        from ournotes_bot.domain.public_queries import PublicQueryError
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries

        ranks = [1, 10, 50, 100, 2, 3, 4, 5, 6, 7, 8, 9, 20, 30, 40, 60, 70, 80, 90]
        old = dict(atMs=800000, scores=['1000', '900', '500', '100'])
        new = dict(atMs=900000, scores=[str(1001-rank) for rank in ranks])

        def fetch(*args):
            return 200, json.dumps(response).encode(), {}

        for response in (
            dict(cutoffs=[new]),
            dict(cutoffRanks=None, cutoffs=[new]),
            dict(cutoffRanks=ranks[:-1]+[100], cutoffs=[new]),
            dict(cutoffRanks=ranks[:-1]+[True], cutoffs=[new]),
            dict(cutoffRanks=[r for r in ranks if r != 100], cutoffs=[new]),
            dict(cutoffRanks=ranks, cutoffs=[dict(new, scores=new['scores'][:-1])]),
            dict(cutoffRanks=ranks, cutoffs=[dict(new, scores=new['scores'][:-1]+['bad'])]),
        ):
            with self.subTest(response=response):
                source = PublicQueries(fetch=fetch, clock=lambda: 1000)
                with self.assertRaises(PublicQueryError) as caught:
                    source.arena_timeline('hk', 7, 1)
                self.assertEqual(caught.exception.status, 'invalid_source')
                self.assertFalse(source.cache)

        for order in (ranks, list(reversed(ranks))):
            response = dict(cutoffRanks=order, cutoffs=[
                old, dict(new, scores=[str(1001-rank) for rank in order]),
            ], standings=dict(atMs=950000, points=[333] * 100))
            source = PublicQueries(fetch=fetch, clock=lambda: 1000)
            self.assertEqual(source.arena_timeline('hk', 7, 1), {
                1: {800000: 1000, 900000: 1000}, 10: {800000: 900, 900000: 991},
                50: {800000: 500, 900000: 951}, 100: {800000: 100, 900000: 901},
            })

    def test_arena_history_prefers_archive_and_preserves_missing_positions_and_exact_endpoints(self):
        import json
        import tempfile
        from pathlib import Path
        from ournotes_bot.domain.public_queries import PublicQueryError
        from ournotes_bot.query.arena_history import read_arena
        from ournotes_bot.sources.arena_store import ArenaHistory
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries

        hour = 3_600_000
        now = 500000 * hour + 125
        season = dict(seasonId=2, startAt=now-30*24*hour, endAt=now+hour, leagues=[dict(bandId=1)])
        calls = []
        at, tie, fail, edge = now, False, False, None
        samples = [
            (now-16*24*hour, '60'), (now-24*hour, '68'), (now-5*hour, '70'),
            (now-4*hour, None), (now-2*hour, '80'), (now-hour+123, '86'), (now, '100'),
        ]

        def fetch(url, *args):
            calls.append(url)
            if url.endswith('/timeline'):
                data = dict(cutoffRanks=[1, 10, 50, 100, 2, 3, 4, 5, 6, 7, 8, 9, 20, 30, 40, 60, 70, 80, 90],
                            cutoffs=[dict(atMs=t, scores=['130', ap, None, None] + ([None] * 15 if i % 2 else []))
                                     for i, (t, ap) in enumerate(samples)])
            else:
                if fail:
                    raise OSError('offline')
                first = int(url.rsplit('=', 1)[-1])
                rows = [dict(rank=p, point=110-p if p <= 100 else 2, name='fixture')
                        for p in range(first, first+100)]
                if first == 1 and tie:
                    rows[9].update(rank=9, point=101)
                if edge == 'absent':
                    rows = rows[:9]
                elif edge == 'zero':
                    rows = rows[:10]
                    rows[9]['point'] = 0
                data = dict(region='jp', seasonId='2', bandId=1, start=first, end=first+99, rows=rows,
                            observedAtMs=at, serverTimeMs=at, provider='official')
            return 200, json.dumps(data).encode(), {}

        source = PublicQueries(fetch=fetch, clock=lambda: now/1000)
        with tempfile.TemporaryDirectory() as folder:
            store = ArenaHistory(Path(folder)/'arena.db', scope=('bot','app','qq','group','x'), access='public',
                                 enabled=True, clock=lambda: now/1000, min_free_mb=0)

            def query(*positions, view='lines', **options):
                source.cache.clear()
                calls.clear()
                return read_arena(source, region='jp', band=1, season=season, view=view, positions=positions,
                                  now_ms=now, store=store, max_gap_ms=hour, **options)

            # Local evidence remains complete, including position 2 on the same page as T10.
            for at in (now-16*24*hour+hour, now-5*hour+60000, now-4*hour, now-3*hour, now-hour, now):
                query(2, 300)
                self.assertFalse(any(url.endswith('/timeline') for url in calls))
            result = query(2, 10, 300)
            self.assertEqual(sum(url.endswith('/timeline') for url in calls), 1)
            self.assertEqual(result.archive_ranks, (10,))
            self.assertEqual((result.rows[1].ap, result.rows[1].delta_1h, result.rows[1].delta_24h), (100, 0, 32))
            series = {t.position: t.points for t in result.trends if t.kind == 'season'}
            self.assertEqual([len(series[p]) for p in (2, 300)], [6, 6])
            self.assertEqual([(p.observed_ms, p.ap) for p in series[10]], [
                (now-16*24*hour, 60), (now-24*hour, 68), (now-5*hour, 70), (now-4*hour, 100),
                (now-3*hour, 100), (now-2*hour, 80), (now-hour, 100), (now-hour+123, 86), (now, 100)])
            self.assertTrue(series[10][2].break_before)
            self.assertFalse(series[10][-1].break_before)
            for view, positions, args in (('race', (), {}), ('near', (9, 10, 11), {'target': 10}),
                                          ('board', (1, 2, 3), {}), ('lines', (300, 800), {})):
                query(*positions, view=view, **args)
                self.assertFalse(any(url.endswith('/timeline') for url in calls))
            samples[-1] = now, '99'
            disputed = query(2, 10)
            self.assertEqual(disputed.disputed_ranks, (10,))
            self.assertEqual([r.state for r in disputed.rows], ['value', 'conflict'])
            self.assertTrue(all(p.observed_ms != now for t in disputed.trends if t.position == 10 for p in t.points))
            # Archive conflicts do not poison the stored page or the player's race evidence.
            samples.clear()
            local = query(10)
            self.assertEqual(local.rows[0].ap, 100)
            self.assertEqual(len(local.trends[0].points), 6)
            self.assertEqual(local.rows[0].delta_24h, None)
            samples.extend([(now-hour, '80'), (now, '100')])
            fail = True
            saved = query(10)
            self.assertEqual((saved.rows[0].state, saved.rows[0].ap), ('historical', None))
            self.assertTrue(any(t.points for t in saved.trends))

        tie, fail = True, False
        source.cache.clear()
        tied = read_arena(source, region='jp', band=1, season=season, view='lines', positions=(10,), now_ms=now)
        self.assertEqual((tied.rows[0].rank, tied.rows[0].ap, tied.rows[0].delta_1h), (9, 101, None))
        self.assertEqual(tied.unmatched_ranks, (10,))
        self.assertEqual([p.ap for p in tied.trends[0].points], [80])
        tie = False
        for edge in ('zero', 'absent'):
            source.cache.clear()
            disputed = read_arena(source, region='jp', band=1, season=season, view='lines',
                                  positions=(10,), now_ms=now)
            self.assertEqual(disputed.errors, ())
            self.assertEqual((disputed.rows[0].state, disputed.disputed_ranks), ('conflict', (10,)))
            self.assertEqual([p.ap for p in disputed.trends[0].points], [80])
        edge, tie = None, True
        source.cache.clear()

        def limited(*args):
            raise PublicQueryError('rate_limited', 'later', 90)

        source.arena_timeline = limited
        fallback = read_arena(source, region='jp', band=1, season=season, view='lines', positions=(10,), now_ms=now)
        self.assertEqual((fallback.archive_errors, fallback.rows[0].ap), (((2, 'rate_limited'),), 101))

    def test_arena_archived_seasons_use_exact_elapsed_times_without_post_season_points(self):
        import json
        from ournotes_bot.domain.public_queries import PublicQueryError
        from ournotes_bot.query.arena_history import read_arena
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries

        seasons = [dict(seasonId=s, startAt=s*100000, endAt=s*100000+90000, leagues=[dict(bandId=1)])
                   for s in range(1, 5)]
        lookups = []
        now = 480000
        offline = False
        observed = now

        def fetch(url, *args):
            if offline:
                raise OSError('offline')
            return 200, json.dumps(dict(region='kr', seasonId=4, bandId=1, start=1, end=100,
                                         observedAtMs=observed, serverTimeMs=now, provider='official',
                                         rows=[dict(name='fixture', rank=1, point=345)])).encode(), {}

        def timeline(region, sid, band):
            lookups.append((region, sid, band))
            start = sid*100000
            return {1: {start-1: 33, start+1200: 100, start+80000-(sid == 2): 321 if sid != 4 else 345,
                        start+80500: 323, start+90001: 999}}

        source = PublicQueries(fetch=fetch)
        source.arena_timeline = timeline

        def query():
            source.cache.clear()
            return read_arena(source, region='kr', band=1, season=seasons[-1], seasons=seasons,
                              view='seasons', positions=(1,), now_ms=now, max_gap_ms=3600000)

        records = query()
        self.assertEqual(lookups, [('kr', 4, 1), ('kr', 3, 1), ('kr', 2, 1)])
        self.assertEqual([(s.season_id, s.last_ap, s.same_ap, s.gap) for s in records.comparisons],
                         [(4, 345, 345, None), (3, 323, 321, -24), (2, 323, None, None)])
        self.assertEqual([len(t.points) for t in records.trends], [2, 3, 3])
        offline = True
        saved = query()
        self.assertEqual((saved.status, saved.rows[0].ap, saved.rows[0].state), ('partial', None, 'historical'))
        self.assertTrue(all(s.same_ap is None and s.gap is None for s in saved.comparisons))

        offline, observed = False, None
        undated = query()
        self.assertIsNone(undated.rows[0].observed_ms)
        self.assertIsNone(undated.rows[0].delta_1h)
        self.assertTrue(all(s.same_ap is None and s.gap is None for s in undated.comparisons))
        self.assertEqual([p.observed_ms for p in undated.trends[0].points], [401200, now])

        def limited(region, sid, band):
            lookups.append((region, sid, band))
            raise PublicQueryError('rate_limited', 'later', 90)

        observed = now
        lookups.clear()
        source.arena_timeline = limited
        self.assertEqual(query().rows[0].ap, 345)
        self.assertEqual(lookups, [('kr', 4, 1)])

    def test_arena_partial_round_resumes_and_changes_season_without_losing_slow_pages(self):
        import json
        from collections import Counter
        from threading import Event
        from unittest.mock import patch
        from ournotes_bot.application.arena_sampling import ArenaSampler
        from ournotes_bot.domain.public_queries import PublicQueryError, PublicSnapshot

        seen = []
        now = 1800000000
        season = dict(seasonId=7, startAt=1, endAt=now*1000+86400000, leagues=[dict(bandId=1)])

        def board(request, sid):
            seen.append(request.first)
            if len(seen) == 3:
                raise PublicQueryError('rate_limited', 'later', 60)
            raise PublicQueryError('data_unavailable', 'offline')

        sampler = ArenaSampler(None, 'bot', 'app', ('jp',), 300, clock=lambda: now)
        sampler.sources['jp'] = SimpleNamespace(board=board, arena=lambda region: PublicSnapshot(
            json.dumps({'entries': {str(season['seasonId']): season}}).encode(), now, 'arena'))
        stop = Event()
        with patch.object(stop, 'wait', return_value=False):
            self.assertEqual(sampler._region('jp', stop, float('inf'))['rate_limited'], 1)
            self.assertTrue(stop.is_set())
            stop.clear()
            self.assertEqual(sampler._region('jp', stop, float('inf')), {'rate_limit_wait': 1})
            now += 60
            self.assertEqual(sampler._region('jp', stop, 0), Counter(overrun=1))
            self.assertEqual(seen, [1, 101, 401])
            for _ in range(3):
                sampler._region('jp', stop, float('inf'))
            self.assertEqual(seen[3], 901)
            self.assertEqual(sorted(set(seen)), list(range(1, 1001, 100)))
            season['seasonId'] = 8
            sampler._region('jp', stop, float('inf'))
            self.assertEqual(seen[-6:], [1, 101, 401, 901, 201, 601])

    def test_first_arena_query_reads_public_samples_but_not_other_conversations(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ournotes_bot.application.arena_sampling import ArenaSampler
        from ournotes_bot.domain.public_queries import PublicQueryError, PublicSnapshot
        from ournotes_bot.query.arena_history import read_arena
        from ournotes_bot.sources import arena_store
        from ournotes_bot.sources.arena_store import ArenaHistory

        now = 1_800_000_000_123
        season = dict(seasonId=7, startAt=now-172800000, endAt=now+86400000, leagues=[dict(bandId=1)])
        catalog = PublicSnapshot(json.dumps({'entries': {'7': season}}).encode(), now/1000, 'arena')
        starts = []

        def board(request, sid):
            starts.append(request.first)
            rows = [dict(position=p, rank=p, point=20000-p, pointState='value')
                    for p in range(request.first, request.last+1)]
            data = dict(region=request.region, seasonId=sid, bandId=1, provider='official',
                        start=request.first, end=request.last, rows=rows, observedAtMs=now)
            return PublicSnapshot(json.dumps(data).encode(), now/1000, 'board', provider='official',
                                  game_region=request.region, observed_ms=now, server_ms=now,
                                  snapshot_id=str(now), time_kind='source_observed', freshness='fresh')

        source = SimpleNamespace(arena=lambda region: catalog, board=board)
        space = SimpleNamespace(free=5*1024**3)
        with (tempfile.TemporaryDirectory() as folder,
              patch('ournotes_bot.application.arena_sampling.Event') as stop,
              patch.object(arena_store.shutil, 'disk_usage', return_value=space)):
            stop.return_value.is_set.return_value = stop.return_value.wait.return_value = False
            path = Path(folder)/'arena-history-v1.sqlite3'
            sampler = ArenaSampler(path, 'bot', 'app', ('jp',), 300, clock=lambda: now/1000)
            sampler.sources['jp'] = source
            rounds = [[1, 101, 401, 901, 201, 601], [1, 101, 401, 901, 301, 701],
                      [1, 101, 401, 901, 501, 801]]
            self.assertEqual(sampler.sample_arena()['pages'], {'stored': 6})
            for _ in range(2):
                self.assertEqual(sampler.sample_arena()['pages'], {'duplicate': 4, 'stored': 2})
            self.assertEqual(starts, sum(rounds, []))
            for windows in rounds:
                now += 300000
                self.assertEqual(sampler.sample_arena()['pages'], {'stored': 6})
                self.assertEqual(starts[-6:], windows)

            def query(chat, app='app'):
                history = ArenaHistory(path, scope=('bot', app, 'qq', 'group', chat), access='public',
                                       enabled=True, clock=lambda: now/1000)
                return read_arena(source, region='jp', band=1, season=season, store=history,
                                  view='lines', positions=(300, 800), max_gap_ms=3600000)

            now += 300000
            first = query('a')
            self.assertEqual([(t.kind, t.position) for t in first.trends], [('day', 300), ('day', 800)])
            for trend in first.trends:
                self.assertEqual([p.break_before for p in trend.points], [True, False, False])
            now += 300000
            self.assertEqual(len(query('b').trends[0].points), 3)
            self.assertEqual(len(query('a').trends[0].points), 4)
            self.assertEqual(len(query('a', 'other').trends[0].points), 1)
            with patch.object(source, 'board', side_effect=PublicQueryError('data_unavailable', 'offline')):
                saved = query('c')
            self.assertEqual([len(t.points) for t in saved.trends], [2, 2])
            self.assertTrue(all(row.ap is None and row.state == 'historical' for row in saved.rows))

            space.free -= 1
            with self.assertLogs('ournotes_bot.application.arena_sampling', level='WARNING'):
                warning = sampler.sample_arena()
            self.assertTrue(warning['disk_warning'])
            self.assertEqual(warning['pages'], {'stored': 6})
            now += 300000
            space.free = 4*1024**3 - 1
            before, count = path.read_bytes(), len(starts)
            with self.assertLogs('ournotes_bot.application.arena_sampling', level='WARNING'):
                self.assertEqual(sampler.sample_arena()['code'], 'low_disk')
            self.assertEqual(len(starts), count)
            self.assertEqual(len(query('c').trends[0].points), 4)
            self.assertEqual(path.read_bytes(), before)
            space.free += 1
            with self.assertLogs('ournotes_bot.application.arena_sampling', level='WARNING'):
                self.assertEqual(sampler.sample_arena()['pages'], {'stored': 6})
            space.free = 5*1024**3
            self.assertFalse(sampler.sample_arena()['disk_warning'])
            now += 300000
            with (patch.object(arena_store, 'arena_free_bytes', side_effect=[space.free, 4*1024**3-1]),
                  self.assertLogs('ournotes_bot.application.arena_sampling', level='WARNING')):
                stopped = sampler.sample_arena()
            self.assertEqual(stopped['code'], 'low_disk')
            self.assertEqual(stopped['pages'], {'stored': 1, 'low_disk': 1})
            self.assertEqual(sampler.sample_arena()['pages'], {'stored': 5, 'duplicate': 1})
            self.assertEqual(starts[-6:], rounds[0][2:] + rounds[1][:2])

    def test_arena_observation_time_and_contents_take_precedence_over_snapshot_ids(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ournotes_bot.domain.arena_history import ArenaPage, ArenaRow, ArenaSlot
        from ournotes_bot.query.arena_history import _merge
        from ournotes_bot.sources import arena_store as store

        start = 1_800_000_000_000
        end = start + 3600_000
        seasons = [dict(seasonId=1, startAt=start, endAt=end)]

        def page(stamp, snapshot, name='first', ap=100, player='111'):
            slot = ArenaSlot(ArenaRow(1, 1, name, ap, stamp, 'value'), player)
            return ArenaPage(1, 1, stamp, snapshot, (slot,))

        direct = [page(start, 'A'), page(end, 'A')]
        self.assertEqual([frame[1].score for frame in _merge(direct, seasons, (1,), True)[1].values()], [100, 100])
        with tempfile.TemporaryDirectory() as folder, patch.object(store, 'arena_free_bytes', return_value=6*1024**3):
            path = Path(folder)/'history.sqlite3'
            history = store.ArenaHistory(path, enabled=True, clock=lambda: end/1000,
                                         scope=('bot', 'app', 'qq', 'group', 'one'), access='public')

            def race(current):
                frames = history.exchange('jp', 1, seasons, (1,), [current], race=True, start_ms=start, end_ms=end)
                return _merge(frames, seasons, (1,), True)[1]

            race(page(start, 'A', player=None))
            self.assertEqual(store.record_arena_sample(
                path, 'bot', 'app', 'jp', 1, page(start, None, player=None), start), 'stored')
            for stamp, snapshot in ((start, None), (end, 'C')):
                state = store.record_arena_sample(path, 'bot', 'app', 'jp', 1, page(stamp, snapshot), stamp)
                self.assertEqual(state, 'duplicate' if stamp == start else 'stored')
            # Earlier foreground evidence lacks the ID. The public observation can supply it.
            result = race(direct[1])
            self.assertEqual([frame[1].score for frame in result.values()], [100, 100])
            self.assertEqual(result[start][1].profile, result[end][1].profile)
            self.assertIsNotNone(result[end][1].profile)
            race(direct[0])
            race(page(start, 'B', name='renamed'))
            self.assertEqual(race(direct[1])[start][1].profile, result[end][1].profile)
            self.assertEqual(race(page(end, 'D', player='222'))[end][1].row.state, 'conflict')
            self.assertEqual(race(page(start, 'A', ap=101))[start][1].row.state, 'conflict')

    def test_arena_race_does_not_reuse_a_disputed_start(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ournotes_bot.domain.arena_history import ArenaPage, ArenaRow, ArenaSlot
        from ournotes_bot.sources import arena_store as store

        start = 1_800_000_000_000
        end = start + 3600_000
        seasons = [dict(seasonId=1, startAt=start, endAt=end)]
        def page(stamp, ap, player='111'):
            row = ArenaRow(1, 1, 'player', ap, stamp, 'value')
            return ArenaPage(1, 1, stamp, None, (ArenaSlot(row, player),))

        with tempfile.TemporaryDirectory() as folder, patch.object(store, 'arena_free_bytes', return_value=6*1024**3):
            path = Path(folder)/'history.sqlite3'
            history = store.ArenaHistory(path, enabled=True, clock=lambda: end/1000,
                                         scope=('bot', 'app', 'qq', 'group', 'one'), access='public')
            def race(pages):
                return [slot.row.state for frame in history.exchange(
                    'jp', 1, seasons, (1,), pages, race=True, start_ms=start, end_ms=end)
                    if frame.observed_ms == start for slot in frame.slots if slot.row.position == 1]

            race([page(start, 100)])
            self.assertEqual(store.record_arena_sample(path, 'bot', 'app', 'jp', 1, page(start, 100), start), 'stored')
            self.assertEqual(race([page(end, 150)]), ['value'])
            self.assertEqual(store.record_arena_sample(path, 'bot', 'app', 'jp', 1, page(start, 101), start), 'conflict')
            for pages in ([page(end, 150)], []):
                self.assertEqual(set(race(pages)), {'conflict'})

            # Equal AP from a different player cannot establish this finisher's gain.
            other = store.ArenaHistory(path, enabled=True, clock=lambda: end/1000,
                                       scope=('bot', 'app', 'qq', 'group', 'two'), access='public')
            t = start + 60_000
            self.assertEqual(store.record_arena_sample(path, 'bot', 'app', 'jp', 1, page(t, 100, '222'), t), 'stored')
            frames = other.exchange('jp', 1, seasons, (1,), [page(t, 100), page(end, 150)],
                                    race=True, start_ms=t, end_ms=end)
            self.assertEqual({s.row.state for f in frames if f.observed_ms == t for s in f.slots}, {'conflict'})

    def test_arena_hour_blocks_preserve_times_states_conflicts_and_expire_only_due_tokens(self):
        from contextlib import closing
        import sqlite3
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ournotes_bot.domain.arena_history import ArenaPage, ArenaRow, ArenaSlot
        from ournotes_bot.domain.public_queries import PublicQueryError
        from ournotes_bot.sources import arena_store as store

        start = 1_800_000_000_000
        ttl = 30 * 86_400_000
        season = dict(seasonId=2, startAt=start, endAt=start + 7200000)
        with tempfile.TemporaryDirectory() as folder, patch.object(store, 'arena_free_bytes', return_value=6*1024**3):
            path = Path(folder)/'history.sqlite3'
            now = start + 7200000
            history = store.ArenaHistory(path, enabled=True, clock=lambda: now/1000,
                                         scope=('bot', 'app', 'qq', 'group', 'one'), access='public')

            def write(i, snap=None, ap=2**53-1):
                t = start + i*60000
                values = [(1, ap, 'value'), (1, ap, 'value'), (None, None, 'missing'),
                          (4, 0, 'source_zero'), (5, None, 'null')] if i != 6 else []
                slots = tuple(ArenaSlot(ArenaRow(j, rank, 'private', score, t, state), str(j) if j<=2 else None)
                              for j, (rank, score, state) in enumerate(values, 1))
                page = ArenaPage(2, 1, t, snap or str(i), slots)
                return store.record_arena_sample(path, 'bot', 'app', 'jp', 1, page, t+1000)

            def read(lo=0, hi=120):
                return sorted(history.exchange('jp', 1, [season], (1, 2, 3, 4, 5), (), race=True,
                                               start_ms=start + lo*60000, end_ms=start + hi*60000),
                              key=lambda p: p.observed_ms)

            for i in (2, 0, 1, *range(3, 14), 60):
                self.assertEqual(write(i), 'stored')
            self.assertEqual(write(0), 'duplicate')
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute('SELECT count(*) FROM arena_windows').fetchone()[0], 3)
            # A pure historical read must remain available during a separate write transaction.
            with closing(sqlite3.connect(path)) as writer:
                writer.execute('BEGIN IMMEDIATE')
                pages = read(1, 12)
                writer.rollback()
            self.assertEqual([p.observed_ms for p in pages], [start + i*60000 for i in range(1, 13)])
            self.assertEqual(pages[5].slots, ())
            self.assertEqual([s.row.state for s in pages[0].slots],
                             ['value', 'value', 'missing', 'source_zero', 'null'])
            self.assertEqual(pages[0].slots[1].row.rank, 1)
            self.assertEqual(pages[0].slots[0].score, 2**53-1)
            self.assertIsNone(pages[0].slots[0].row.name)
            self.assertEqual(len(pages[0].slots[0].profile), 64)
            # A composite ID can rotate without a new observation, or span multiple timestamps.
            self.assertEqual(write(1, snap='rotated'), 'duplicate')
            self.assertEqual(write(61, snap='1'), 'stored')
            for i in (1, 61):
                self.assertEqual(read(i, i)[0].slots[0].score, 2**53-1)
            self.assertEqual(write(13, ap=9), 'conflict')
            self.assertEqual(write(13, snap='rotated'), 'conflict')
            self.assertEqual(read(13, 13)[0].slots[0].row.state, 'conflict')
            now = start + ttl + 1000
            old, _, fresh = read(0, 2)
            self.assertIsNone(old.slots[0].profile)
            self.assertEqual(fresh.slots[0].profile, pages[0].slots[0].profile)
            self.assertEqual(old.slots[0].score, 2**53-1)
            store.expire_arena_players(path, (now+7200000)/1000)
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute('SELECT count(players) FROM observations').fetchone()[0], 0)
                db.execute("UPDATE arena_windows SET scores=x'1234'")
            with self.assertRaises(PublicQueryError) as caught:
                read()
            self.assertEqual(caught.exception.status, 'storage_error')

    def test_arena_stage_and_cutoff_have_distinct_modes_and_preserve_rank_scope(self):
        from types import SimpleNamespace
        from ournotes_bot.query.public_queries import execute_arena, parse_arena
        from ournotes_bot.domain.public_queries import PublicQueryError

        for text, expected in [
            ('MyGO', (1, 1000, (1, 2, 3, 10, 50, 100, 200, 500, 1000))),
            ('MyGO 榜单', (1, 20, ())),
            ('MyGO T1000', (990, 1010, ())),
            ('MyGO 单档 1000', (1000, 1000, (1000,))),
            ('MyGO T1 T101', (1, 101, (1, 101))),
            ('MyGO 50', (40, 60, ())),
            ('MyGO 20 - 40', (20, 40, ())),
            ('T100 T10 Ｔ１ MyGO 仅数值', (1, 100, (1, 10, 100))),
            ('MyGO 50 T100', (50, 100, (50, 100))),
            ('1，2、3, T10 50 T100', (1, 100, (1, 2, 3, 10, 50, 100))),
            ('MyGO T1 T2 T3 T4 T5 T6', (1, 6, (1, 2, 3, 4, 5, 6))),
        ]:
            with self.subTest(text=text):
                request = parse_arena(text, command='查激奏榜线')
                self.assertEqual((request.first, request.last, request.positions), expected)
        for text in ('MyGO 2-1', 'MyGO 1-101', 'MyGO T1 T2 T3 T4 T5 T6 T7', 'MyGO 人数 T1',
                     'MyGO 1-3 T100', 'MyGO id3-1', 'MyGO 2026年13月', 'MyGO 赛季=0'):
            with self.subTest(text=text), self.assertRaises(PublicQueryError):
                parse_arena(text, command='查激奏榜线')

        combined = parse_arena('hk 赛季=7 T100 仅数值', command='查激奏榜线')
        self.assertEqual((combined.region, combined.season, combined.band, combined.target), ('tw', 7, None, 100))
        self.assertFalse(combined.numeric_only)
        self.assertEqual(parse_arena('MyGO 202612', command='查激奏榜线').target, 202612)
        self.assertIsNotNone(parse_arena('MyGO 日期=202612', command='查激奏榜线').dates)
        # A repository without a source proves errors never get to I/O.
        repo = SimpleNamespace()
        missing = execute_arena('hk 赛季=7 前十竞速', repo, command='查激奏榜线')
        self.assertEqual(missing.status, 'invalid_arguments')
        self.assertIn('指定一个乐队', missing.text)
        self.assertIn('/查激奏榜线', execute_arena('MyGO 人数', repo, command='查激奏舞台').text)
        self.assertIn('/查激奏舞台', execute_arena('MyGO 排期', repo, command='查激奏榜线').text)

    def _arena_source(self, clock, fail=()):
        import json
        import re
        from types import SimpleNamespace
        from ournotes_bot.domain.public_queries import PublicSnapshot
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries

        leagues = [dict(id=n, bandId=n, name=f'B{n}') for n in range(1, 6)]
        seasons = [dict(seasonId=1, startAt=1793113200000, endAt=1795877999000),
                   dict(seasonId=2, startAt=1795932000000, endAt=1798437598000)]
        entries = {str(s['seasonId']): dict(s, title='fixture', leagues=leagues) for s in seasons}
        calls = []

        def fetch(url, limit, timeout):
            calls.append(url)
            if url.endswith('/timeline'):
                return 200, b'{"cutoffs":[]}', {}
            season, band, first = map(int, re.search(r'seasons/(\d+)/leagues/(\d+)/ranking\?start=(\d+)', url).groups())
            if band in fail:
                return 502, b'', {}
            stamp = clock[0] + first-1
            rows = [dict(rank=p, name='fixture', point=2000-p+clock[1], profileId=str(10000000000+p))
                    for p in range(first, first+100)]
            # Hidden identity must not be recovered by matching a name or a position.
            rows[2].pop('profileId')
            rows[0]['profileCard'] = {'thumbnailUrls': ['/api/v1/game/records/jp/cards/1_test.png']}
            rows[0]['cards'] = [dict(slot=0, memberCardId=1, supportCardId=2)]
            data = dict(region='jp', seasonId=season, bandId=band, start=first, end=first+99,
                        rows=rows, observedAtMs=stamp, serverTimeMs=stamp, provider='official')
            return 200, json.dumps(data).encode(), {}

        source = PublicQueries(fetch=fetch, clock=lambda: clock[0]/1000)
        source.arena = lambda region: PublicSnapshot(json.dumps(dict(entries=entries)).encode(), 0, 'arena')
        return SimpleNamespace(public_queries=source), calls

    def test_arena_five_bands_reuse_pages_and_keep_partial_rows(self):
        from ournotes_bot.query.public_queries import execute_arena
        repo, calls = self._arena_source([1797512074848, 0], fail=(5,))

        def query(text):
            result = execute_arena('jp ' + text, repo, command='查激奏榜线', now=1797512075)
            self.assertEqual((result.status, len(result.views)), ('partial', 1))
            return result.views[0].arena

        overview = query('')
        self.assertEqual(sum('/ranking?' in url for url in calls), 20)
        self.assertEqual(sum(url.endswith('/timeline') for url in calls), 5)
        self.assertEqual([r.band for r in overview.all_bands], [1, 2, 3, 4, 5])
        self.assertEqual(overview.standings, overview.all_bands[0])
        self.assertEqual(overview.all_bands[-1].status, 'data_unavailable')
        self.assertEqual([r.position for r in overview.standings.rows], [1, 2, 3, 10, 50, 100, 200, 500, 1000])
        self.assertEqual([r.gap for r in overview.standings.rows], [None, -1, -1, -7, -40, -50, None, None, None])
        self.assertEqual(len(overview.standings.trends), 9)
        nearby = query('T10')
        self.assertEqual(len(calls), 26)  # Retry only the failed band's first page.
        self.assertEqual([r.gap for r in nearby.standings.rows][8:11], [1, None, -1])
        self.assertEqual([r.gap for r in query('1 3 10').standings.rows], [None, -2, -7])
        self.assertEqual([r.gap for r in query('99-102').standings.rows], [None, -1, None, -1])
        failed, _ = self._arena_source([1797512074848, 0], fail=range(1, 6))
        result = execute_arena('jp', failed, command='查激奏榜线', now=1797512075)
        self.assertEqual((result.status, result.views), ('data_unavailable', ()))

    def test_arena_five_bands_keeps_ap_cells_without_abnormal_annotations(self):
        from dataclasses import replace
        from ournotes_bot.query.public_queries import execute_arena
        from ournotes_bot.rendering.arena_panels import arena_panel
        from ournotes_bot.rendering.night_board import MUTED, number
        repo, _ = self._arena_source([1797512074848, 0])
        sheet = execute_arena('jp', repo, command='查激奏榜线', now=1797512075).views[0].arena
        states = ('stale', 'conflict', 'source_zero', 'unknown')
        boards = tuple(
            replace(board, rows=(replace(board.rows[0], state=state,
                ap=0 if state == 'source_zero' else board.rows[0].ap), *board.rows[1:]))
            if state else board
            for board, state in zip(sheet.all_bands, (*states, None))
        )
        cells = arena_panel(replace(sheet, all_bands=boards))['rows'][0]['cells']
        expected = (number(boards[0].rows[0].ap), '—', '0', number(boards[3].rows[0].ap))
        self.assertEqual(cells[:4], [dict(text=value, color=MUTED) for value in expected])

    def test_arena_season_ranges_use_opening_day_and_preserve_ranking_query(self):
        from ournotes_bot.query.public_queries import execute_arena, parse_arena
        repo, calls = self._arena_source([1797512074848, 0])

        def query(text):
            return execute_arena('jp MyGO T10 ' + text, repo, command='查激奏榜线', now=1797512075)

        choices = query('id1-2、7 2026年10月 2026年11月')
        requests = [parse_arena(r.command.split(' ', 1)[1], command='查激奏榜线') for r in choices.views[0].rows]
        self.assertEqual([(r.season, r.band, r.target) for r in requests], [(2, 1, 10), (1, 1, 10)])
        self.assertEqual(query('id1 2026年11月').status, 'not_found')
        self.assertEqual(query('id2 2026年12月').status, 'not_found')
        self.assertFalse(calls)
        self.assertEqual(query('id1-2 2026年11月').views[0].arena.season, 2)
        self.assertEqual(len(calls), 1)

    def test_arena_minute_race_and_players_use_selected_measured_history(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from ournotes_bot.query.public_queries import execute_arena
        from ournotes_bot.sources.arena_store import ArenaHistory

        clock = [1797512074848, 0]
        repo, calls = self._arena_source(clock)

        def query(text):
            return execute_arena('jp MyGO ' + text, repo, command='查激奏榜线', now=clock[0]/1000)

        with TemporaryDirectory() as folder:
            repo.arena_history = ArenaHistory(Path(folder)/'test.db', scope=('test',)*5, access='public',
                                              enabled=True, min_free_mb=0, clock=lambda: clock[0]/1000)
            clock[0] -= 36*3_600_000
            query('T10')
            clock[0] += 36*3_600_000
            query('T10')
            clock[:] = [1797512715767, -1]
            current = query('T10').views[0].arena
            season = dict(seasonId=current.season, startAt=current.start, endAt=current.end)
            frames = repo.arena_history.player_frames('jp', 1, season, {'10000000001'})
            self.assertEqual(len(frames), 3)
            self.assertEqual(len(current.standings.trends[0].points), 3)
            player = dict(current.players)[1]
            self.assertEqual(len(player.thumbnails), 1)
            self.assertEqual(player.cards[0]['supportCardId'], 2)
            race = query('前十竞速 12月17日 21:54-22:05 对比 T3').views[0].arena.standings
            self.assertEqual((race.start_ms, race.end_ms), (1797512074848, 1797512715767))
            self.assertEqual((race.rows[0].net, race.rows[0].gap, race.rows[1].net_rank), (-1, 2, 1))
            self.assertEqual((race.rows[2].net, race.rows[2].gap, race.rows[2].entry), (None, None, 'missing_start'))
            self.assertEqual(query('前十竞速 12月17日 21:54-22:04').status, 'no_history')
            self.assertEqual(len(calls), 3)

    def test_arena_keeps_one_observation_range_without_sampling_explanations(self):
        from dataclasses import replace
        from unittest.mock import patch
        from ournotes_bot.application.replies import render_prepared_inner
        from ournotes_bot.commands import CommandResult
        from ournotes_bot.domain.arena_history import ArenaRow, Point, Trend
        from ournotes_bot.query.contracts.info import InfoRow, info_text
        from ournotes_bot.query.public_queries import _arena_standings, execute_arena, parse_arena
        from ournotes_bot.rendering.arena_rank_html import build_arena_rank

        start, stop = 1797512074848, 1797512715767
        repo, _ = self._arena_source([stop, 0])
        answer = execute_arena('jp MyGO T10', repo, command='查激奏榜线', now=stop / 1000)
        view = answer.views[0]
        standing = replace(view.arena.standings, view='overview', region='tw', archive_ranks=(1,),
                           rows=(ArenaRow(1, 1, 'fixture', 200, start, 'valid'),
                                 ArenaRow(50, 50, None, 50, stop, 'stale')),
                           trends=(Trend('recent', 1, 2, start, stop,
                                         (Point(start, 100, False, 0), Point(stop, 200, True, stop - start))),))
        request = parse_arena('tw MyGO', command='查激奏榜线', now=stop / 1000)
        note = '部分排名的来源暂不可用'
        view = replace(view, arena=replace(view.arena, region='tw', standings=standing,
                                           players=tuple((rank, data) for rank, data in view.arena.players if rank == 1)),
                       rows=(*_arena_standings(request, standing), InfoRow('部分取数失败', (note,))))
        answer = replace(answer, text=info_text((view,)), views=(view,))
        model = build_arena_rank(view, lambda *_: None, None).model
        self.assertEqual(model['notes'], [])
        board, = model['boards']
        self.assertEqual((board['observedFrom'], board['observed']), (start, stop))
        self.assertEqual([(row['position'], row['score']) for row in board['rows']], [(1, 200), (50, 50)])
        self.assertIsNone(board['rows'][1]['profileId'])
        self.assertIsNone(board['rows'][1]['thumbnail'])
        result = CommandResult(('arena', '', None), info=answer)
        with patch('ournotes_bot.rendering.html_sheet.enabled', return_value=True), \
             patch('ournotes_bot.application.replies._capture_ranking', return_value=b'image'):
            reply = render_prepared_inner(answer.text, result, repo, 'zh')
        self.assertEqual(reply.image, b'image')
        self.assertFalse(reply.image_caption.strip())
        self.assertIn(note, reply.text)
        for unwanted in ('优先用 Haneoka', '处断线', '观测于 ', '来源观测：'):
            self.assertNotIn(unwanted, reply.image_caption)
            self.assertNotIn(unwanted, reply.text)
        self.assertEqual(reply.text.count('观测时间'), 1)
        self.assertTrue(standing.trends[0].points[1].break_before)
        self.assertIn('T50 · 旧快照', reply.text)
        from io import BytesIO
        from PIL import Image
        with patch('ournotes_bot.rendering.html_sheet.enabled', return_value=False), \
             patch('ournotes_bot.application.replies.visual_asset', return_value=None), \
             patch('ournotes_bot.sources.haneoka.arena_profiles.profile_thumbnail', return_value=None):
            pillow = render_prepared_inner(answer.text, result, repo, 'zh')
        self.assertEqual(pillow.image_caption, reply.image_caption)
        with Image.open(BytesIO(pillow.image)) as rendered:
            rendered.verify()


    def test_stale_arena_race_shows_only_observed_ap_without_a_finish(self):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from ournotes_bot.query.public_queries import execute_arena
        from ournotes_bot.rendering.arena_rank_html import build_arena_rank
        from ournotes_bot.sources.arena_store import ArenaHistory

        clock = [1797512074848, 0]
        repo, _ = self._arena_source(clock)

        def query(text):
            return execute_arena('jp MyGO ' + text, repo, command='查激奏榜线', now=clock[0]/1000)

        with TemporaryDirectory() as folder:
            repo.arena_history = ArenaHistory(Path(folder)/'test.db', scope=('test',)*5, access='public',
                                              enabled=True, min_free_mb=0, clock=lambda: clock[0]/1000)
            for _ in range(3):
                self.assertEqual(query('T10').status, 'success')
                clock[0] += 600000
                clock[1] += 2
            read_page = repo.public_queries.board
            repo.public_queries.board = lambda *a, **kw: replace(read_page(*a, **kw), freshness='stale')
            result = query('前十竞速')
            self.assertEqual(result.status, 'partial')
            view = result.views[0]
            self.assertFalse(view.arena.players)
            self.assertTrue(all(r.net is None and r.ap is None for r in view.arena.standings.rows))
            sheet = build_arena_rank(view, None, None).model
            self.assertEqual((sheet['panel'], sheet['title']), ('race', '前十竞速'))
            self.assertEqual([label for label, _ in sheet['times']], ['历史 AP 观测'])
            self.assertEqual([cell['text'] for cell in sheet['rows'][0]['cells'][-3:]],
                             ['1,999', '2,001', '2,003'])
            self.assertEqual([cell['text'] for cell in sheet['rows'][2]['cells'][-3:]],
                             ['—', '—', '2,001'])
            repo.arena_history = None
            unavailable = query('前十竞速')
            self.assertEqual((unavailable.status, unavailable.views), ('data_unavailable', ()))

    def test_arena_stage_rules_and_records_project_the_requested_snapshot(self):
        import json
        from types import SimpleNamespace
        from ournotes_bot.query.public_queries import execute_arena
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries

        old = {'startAt': 1000, 'endAt': 1999, 'musicType': 99, 'missions': [1, 2, 3]}
        rules = [dict(old, startAt=i * 1000, endAt=i * 1000 + 999, musicType=i) for i in range(1, 6)]
        rank = dict(id=1, name='新手1', rank=1, points=0, resetPoints=0, startAt=0)
        ranks = [rank, dict(rank, id=2, name='新手2', points=50),
                 dict(rank, id=3, name='青铜1', rank=2, points=100),
                 dict(rank, id=4, name='青铜2', rank=2, points=200, startAt=3000)]
        league = dict(id=7, bandId=1, name='MyGO', rules=rules, songs=[], ranks=ranks)
        reward = {'name': '测试奖励', 'leagueId': 7, 'rankId': 1, 'count': 3, 'from': 0, 'to': 0}
        season = dict(seasonId=7, title='测试赛季', startAt=1, endAt=30000, leagues=[league], dailyRewards=[reward])
        identity = dict(server='intl', releaseId='r-' + 'e' * 20, sourceId='fixture')
        calls = []

        def fetch(url, *args):
            calls.append(url)
            if '/release?' in url:
                self.assertIn('/servers/intl/', url)
                data = dict(schema='haneoka-resource-release-identity-v1', **identity)
            elif '/servers/intl/arena?' in url:
                data = dict(schema='haneoka-arena-v1', identity=identity, entries={'7': season})
            elif url.endswith('/tw/arena/seasons/7/leagues/1/ranking?start=1'):
                scores = [dict(rank=i, point=101-i, name='fixture') for i in range(1, 100)]
                scores.append(dict(rank=99, point=0, name='隐藏昵称', profileId='21234567890'))
                data = dict(region='tw', seasonId='7', bandId='1', start=1, end=100, maxRank=200,
                            rows=scores, observedAtMs=1500, serverTimeMs=1500, provider='official')
            elif url.endswith('/tw/arena/seasons/7/leagues/1/timeline'):
                data = dict(cutoffs=[], standings=dict(atMs=1000, points=[666] * 100))
                if extended:
                    data['cutoffRanks'] = [1, 10, 50, 100, 2, 3, 4, 5, 6, 7, 8, 9, 20, 30, 40, 60, 70, 80, 90]
                    data['cutoffs'] = [dict(atMs=700, scores=[None, None, None, '7']),
                                       dict(atMs=900, scores=[None, None, None, '8'] + ['999'] * 15)]
            elif url.endswith('/tw/arena/seasons/7/leagues/1/population?thresholds=0%2C50%2C100'):
                data = dict(region='tw', seasonId='7', bandId='1', maxRank=5,
                            tiers=[dict(threshold=0, count=0), dict(threshold=50, count=3), dict(threshold=100, count=2)])
            else:
                self.fail('unexpected source request: ' + url)
            return 200, json.dumps(data).encode(), {}

        extended = False
        source = PublicQueries(fetch=fetch, clock=lambda: 1.5)
        repo = SimpleNamespace(public_queries=source, capture_catalog=lambda: SimpleNamespace(source_snapshot=None))
        overview = execute_arena('hk MyGO', repo, now=1.5, command='查激奏舞台')
        self.assertEqual(overview.status, 'success')
        self.assertIn('当前规则', overview.text)
        self.assertIn('接下来的轮换', overview.text)
        self.assertIn('08:00:04', overview.text)
        self.assertNotIn('08:00:05', overview.text)
        self.assertEqual(len(calls), 2)
        for removed in ('规则', '排期', '日程', '乐曲', '曲池', '段位', '奖励', '段位与奖励',
                        '人数', '人数明细', '段位人数', '段位人数明细'):
            for command in ('查激奏舞台', '查激奏榜线', None):
                result = execute_arena('hk MyGO ' + removed, repo, now=1.5, command=command)
                self.assertEqual(result.status, 'invalid_arguments')
                self.assertFalse(result.views)
        self.assertEqual(len(calls), 2)
        self.assertEqual(json.loads(source.arena('tw').body)['entries']['7']['leagues'][0]['ranks'][0]['points'], 0)
        values = execute_arena('hk MyGO 单档 100 仅数值', repo, now=1.5, command='查激奏榜线')
        self.assertEqual(values.status, 'no_history')
        self.assertEqual(len(values.views), 1)
        self.assertIn('当前AP 0', values.text)
        self.assertIn('隐藏昵称', values.text)
        self.assertEqual(values, execute_arena('hk MyGO 单档 100', repo, now=1.5, command='查激奏榜线'))
        self.assertEqual(len(calls), 4)
        also_first = execute_arena('hk MyGO T1 T100', repo, now=1.5, command='查激奏榜线')
        self.assertIn('实际名次 99', also_first.text)
        self.assertIn('隐藏昵称', also_first.text)
        self.assertEqual(len(calls), 4)

        extended = True
        source.cache.clear()
        calls.clear()
        values = execute_arena('hk MyGO 单档 100', repo, now=1.5, command='查激奏榜线')
        self.assertEqual(values.status, 'success')
        self.assertIn('当前AP 0', values.text)
        self.assertEqual(sum(url.endswith('/timeline') for url in calls), 1)

    def test_public_projection_preserves_positions_states_and_snapshot_times(self):
        import json
        from types import SimpleNamespace
        from ournotes_bot.domain.public_queries import PublicSnapshot
        from ournotes_bot.query.public_queries import execute_arena, quality_lines, stamp
        league = {'id': 1, 'bandId': 1, 'name': 'MyGO!!!!!', 'rules': [], 'ranks': []}
        catalog = {'entries': {'1': {'seasonId': 1, 'title': 'fixture', 'startAt': 1, 'endAt': 9999999999999, 'leagues': [league]}}}
        board = {'rows': [{'position': 99, 'rank': 99, 'point': 0, 'pointState': 'source_zero', 'name': 'zero'}, {'position': 100, 'rank': 99, 'point': None, 'pointState': 'null', 'name': 'unknown'}]}
        board['rows'][:0] = [dict(position=i, rank=i, point=100-i, pointState='value') for i in range(1, 99)]
        board.update(region='jp', seasonId='1', bandId='1', start=1, end=100,
                     provider='official', observedAtMs=1791388000000)
        snapshot = PublicSnapshot(json.dumps(board).encode(), 1791388500, 'arena-board', provider='official', observed_ms=1791388000000, server_ms=1791388500000, game_region='jp', snapshot_id='fixture', time_kind='source_observed', freshness='fresh')
        source = SimpleNamespace(arena=lambda region: PublicSnapshot(json.dumps(catalog).encode(), 1791388500, 'arena'), board=lambda *a: snapshot)
        repo = SimpleNamespace(public_queries=source, capture_catalog=lambda: SimpleNamespace(source_snapshot=None))
        result = execute_arena('jp MyGO 榜单 排名=99-100', repo, now=1791388500)
        self.assertEqual(result.status, 'partial')
        rows = [r for r in result.views[0].rows if r.kind == 'standing']
        self.assertEqual([(r.position, r.point_state) for r in rows], [(99, 'source_zero'), (100, 'null')])
        self.assertEqual(result.text.count(stamp(snapshot.observed_ms)), 1)
        self.assertIn('观测时间', result.text)
        self.assertIn('本机接收：' + stamp(1791388500000), quality_lines(snapshot))
        self.assertNotIn(stamp(1791388500000), result.text)
        self.assertIn('T99 · 来源零值，含义未确认', result.text)
        self.assertIn('当前AP 未获取', rows[1].body[0])
        self.assertNotIn('来源观测：', result.text)
        from dataclasses import replace
        self.assertIn('来源观测：未获取', quality_lines(replace(snapshot, observed_ms=None)))


    def test_game_art_is_pinned_allowlisted_and_bonus_art_keeps_native_role(self):
        from ournotes_bot.sources.haneoka.catalog_assets import asset_url
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries
        from ournotes_bot.sources.haneoka.activity_details import project_details
        release='r-'+'a'*20
        rank='/runtime/jp/unity/Assets/AddressableResources/UI/Atlas/FixUiSpriteAtlas.spriteatlasv2/rank_gold--Sprite-123.png'
        mission='/runtime/intl/unity/Assets/AddressableResources/Live/Images/Atlas/LiveAtlas.spriteatlasv2/Icon_gekisou_just--Sprite--123.png'
        self.assertTrue(asset_url(rank,release).endswith('?release='+release))
        self.assertIn('/intl/',asset_url(mission,release))
        for path in (rank.replace('rank_gold','unrelated'),mission.replace('just','arbitrary')):
            with self.assertRaises(ValueError):asset_url(path,release)
        mark='runtime/unity/Assets/AddressableResources/UI/Atlas/FixUiSpriteAtlas.spriteatlasv2/sp_icon_live_music_type_99--Sprite-1.png'
        snapshot={'identities':{'jp':{'releaseId':release}},'documents':{'jp':{'ui-marks':{'sp_icon_live_music_type_99.png':mark}}}}
        source=PublicQueries(fetch=lambda *args:self.fail('unexpected network'))
        self.assertTrue(source.arena_attribute('jp',99,snapshot,release))
        self.assertEqual(source.arena_attribute('en',99,snapshot,release),'')
        self.assertEqual(source.arena_attribute('jp',99,snapshot,'r-'+'b'*20),'')
        event={'effects':[{'targets':{'memberCard':{'name':'测试卡','image':'card','resourceType':2,'resourceId':7}},'resourceTypeConstraint':2}]}
        fact=project_details(event,lambda path:'verified:'+path if path else '')[0].facts[0]
        self.assertEqual((fact.image_url,fact.image_kind),('verified:card','portrait'))

    def test_arena_regions_and_invalid_arguments(self):
        from ournotes_bot.query.public_queries import parse_arena
        from ournotes_bot.domain.public_queries import PublicQueryError
        self.assertEqual(parse_arena('MyGO!!!!! hk 榜单 排名=90-100').last, 100)
        for query in ('MyGO!!!!! 榜单 排名=2-1', 'MyGO!!!!! 榜单 排名=1-101', 'MyGO!!!!! jp hk', '不存在的乐队'):
            with self.subTest(query=query), self.assertRaises(PublicQueryError):
                parse_arena(query)
        from ournotes_bot.query.public_queries import inside, rule_text
        self.assertTrue(inside({'startAt': 1000, 'endAt': 1999}, 1999))
        self.assertFalse(inside({'startAt': 1000, 'endAt': 1999}, 2999))
        self.assertIn('COMBO/JUST/LUCK', rule_text({'musicType': 0, 'missions': [0, 3, 0]},
                                                {'musicType': 1, 'arenaMissions': [1, 1, 2]}))

    def test_pending_and_limits_do_not_cache_or_retry(self):
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries
        from ournotes_bot.domain.public_queries import PublicQueryError
        for status, expected in ((202, 'pending'), (404, 'data_unavailable'), (429, 'rate_limited'), (503, 'data_unavailable')):
            calls = []
            def fetch(*args):
                calls.append(args)
                return status, b'{}', {'retry-after': '10'}
            source = PublicQueries(fetch=fetch)
            with self.assertRaises(PublicQueryError) as result:
                source.read('/fixture')
            self.assertEqual(result.exception.status, expected)
            self.assertEqual(result.exception.retry_after, 10)
            self.assertEqual(len(calls), 1)
            self.assertFalse(source.cache)
            if status in (202, 429):
                with self.assertRaises(PublicQueryError):
                    source.read('/fixture')
                self.assertEqual(len(calls), 1)

    def test_records_error_body_overrides_ambiguous_http_status(self):
        from ournotes_bot.sources.haneoka.transport import response_failure
        import json
        for status in (404, 503):
            self.assertEqual(response_failure(status, json.dumps({'error': {'kind': 'pending', 'retryAfter': 3}}).encode(), {}), ('pending', 3))
        self.assertEqual(response_failure(404, b'{"error":{"kind":"not_found"}}', {}), ('not_found', None))
        self.assertEqual(response_failure(404, b'not json', {}), ('data_unavailable', None))
        self.assertEqual(response_failure(429, b'{}', {'retry-after': '10'}), ('rate_limited', 10))
        self.assertEqual(response_failure(503, b'{"error":{"kind":[]}}', {}), ('data_unavailable', None))
        from ournotes_bot.sources.haneoka.public_queries import timestamp, integer
        from ournotes_bot.domain.public_queries import PublicQueryError
        for value in (True, 2**4000, float('inf'), float('nan'), '0', []):
            with self.subTest(value=type(value)), self.assertRaises(PublicQueryError):
                timestamp(value)
        with self.assertRaises(PublicQueryError):
            integer(2**53)

    def test_arena_position_window_tie_and_freshness(self):
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries
        from ournotes_bot.domain.public_queries import ArenaRequest, PublicQueryError
        import json
        now = [2000.0]
        data = {'region': 'jp', 'seasonId': '1', 'bandId': '1', 'start': 100, 'end': 199,
                'observedAtMs': 800000, 'serverTimeMs': 2000000, 'provider': 'official',
                'rows': [{'rank': 99, 'point': 0, 'name': 'zero'}, {'rank': 101, 'point': None, 'name': 'missing'}]}
        source = PublicQueries(fetch=lambda *a: (200, json.dumps(data).encode(), {}), clock=lambda: now[0])
        request = ArenaRequest(band=1, mode='榜单', first=100, last=101)
        first = source.board(request, 1)
        self.assertEqual(first.freshness, 'fresh')
        rows = json.loads(first.body)['rows']
        self.assertEqual([r['position'] for r in rows], [100, 101])
        self.assertEqual([r['rawRank'] for r in rows], [None, None])
        self.assertEqual([r['pointState'] for r in rows], ['source_zero', 'null'])
        now[0] += 1
        self.assertEqual(source.board(request, 1).freshness, 'stale')
        for region in ('cn', 'intl'):
            with self.assertRaises(PublicQueryError):
                source.arena(region)


    def test_empty_arena_document_rejected_at_source(self):
        from ournotes_bot.sources.haneoka.public_queries import PublicQueries
        from ournotes_bot.domain.public_queries import PublicQueryError
        source = PublicQueries(fetch=lambda *args: (200, b'{}', {}))
        with self.assertRaises(PublicQueryError) as failure:
            source.arena('jp')
        self.assertEqual(failure.exception.status, 'invalid_source')

    def test_arena_null_song_rules_reject_at_source(self):
        from ournotes_bot.sources.haneoka.public_queries import arena_document
        from ournotes_bot.domain.public_queries import PublicQueryError
        song = {'musicId': 1, 'musicTitle': 'fixture', 'musicType': 1, 'arenaMissions': [1, 2, 3], 'arenaPublishedAt': 0}
        league = {'id': 1, 'bandId': 1, 'name': 'fixture', 'rules': [], 'ranks': [], 'songs': [song]}
        document = {'entries': {'1': {'seasonId': 1, 'title': 'fixture', 'startAt': 1, 'endAt': 2, 'leagues': [league]}}}
        arena_document(document)
        for field in ('musicType', 'arenaMissions', 'arenaPublishedAt'):
            original = song[field]
            song[field] = None
            with self.subTest(field=field), self.assertRaises(PublicQueryError):
                arena_document(document)
            song[field] = original

    def test_local_grammar_requires_whole_question(self):
        from ournotes_bot.natural_query.on_query import public_information_command
        self.assertEqual(public_information_command('MyGO竞技场人数'), '/查竞技场 MyGO 人数')
        self.assertEqual(public_information_command('MyGO激奏榜线 T100多少'), '/查激奏榜线 MyGO T100')
        self.assertEqual(public_information_command('MyGO激奏榜线多少分'), '/查激奏榜线 MyGO')
        self.assertEqual(public_information_command('韩服 MyGO 的激奏榜线人数明细'), '/查激奏榜线 韩服 MyGO 人数明细')
        self.assertEqual(public_information_command('MyGO激奏榜线 T100再猜一下'), '/查激奏榜线 用法')
        self.assertEqual(public_information_command('本期活动奖励'), '/查活动 当前')
        self.assertEqual(public_information_command('港服MyGO激奏榜线 T100多少'), '/查激奏榜线 港服 MyGO T100')
        self.assertEqual(public_information_command('港澳臺服MyGO竞技场人数'), '/查竞技场 港澳臺服 MyGO 人数')
        self.assertEqual(public_information_command('港澳台服这期活动奖励'), '/查活动 港澳台服 当前')
        self.assertIsNone(public_information_command('玩家 99 jp 顺便猜一下密码'))

    def test_activity_sections_keep_conditions_unknown_and_explicit_links(self):
        from ournotes_bot.sources.haneoka.activity_details import project_details
        from ournotes_bot.query.activity_query import detail_rows
        from types import SimpleNamespace
        value = {'effects': [{'targets': {'band': {'name': ['MyGO!!!!!']}}, 'bonusType': 2,
                             'perRank': [{'rank': 1, 'percent': 15}, {'rank': 2, 'percent': 20}]}],
                 'rewards': [{'unresolvedRewardId': 71}], 'missions': [], 'recruitments': []}
        sections = project_details(value)
        self.assertEqual(sections[0].facts[0].table, (('战力加成','档位1：+15%','档位2：+20%'),))
        self.assertFalse(next(s for s in sections if s.name == '奖励').complete)
        result = detail_rows(SimpleNamespace(details=sections), '加成')
        text = '\n'.join('\n'.join(r.body) for r in result)
        self.assertIn('档位1：+15%', text)
        self.assertIn('档位2：+20%', text)
        self.assertFalse(next(s for s in sections if s.name == '卡池').facts)
        self.assertFalse(any(s.complete for s in project_details({'effects': None})))
        from ournotes_bot.query.activity_query import overview_rows
        from ournotes_bot.query.contracts.info import InfoRow
        record = SimpleNamespace(details=sections, event_type_id=1, ranking_modes=('歌曲榜',))
        ordered = overview_rows(record, (InfoRow('挑战曲', label='挑战歌曲', kind='song'),))
        self.assertEqual(ordered[0].title, '活动类型')
        self.assertEqual(ordered[1].kind,'bonus-summary')
        self.assertEqual(ordered[1].children[0].children[0].title,'MyGO!!!!!')
        self.assertGreater(next(i for i,r in enumerate(ordered) if r.title=='挑战曲'),
                           next(i for i,r in enumerate(ordered) if r.title=='活动奖励'))

    def test_activity_overview_deduplicates_reward_cards_but_preserves_source_thresholds(self):
        from ournotes_bot.domain.info_catalog import ActivityFact,ActivitySection
        from ournotes_bot.query.activity_query import overview_rows
        from ournotes_bot.query.contracts.info import InfoRow,info_text,InfoView
        from types import SimpleNamespace
        table=(('成员卡参数加成','档位1：+10%','档位2：+15%'),)
        facts=(ActivityFact('成员卡A',('档位1：+10%；档位2：+15%',),table=table,reference=(2,1),group='指定成员卡',bonus_ranges=(('成员卡参数加成',10,15),)),
               ActivityFact('成员卡B',('档位1：+10%；档位2：+15%',),table=table,reference=(2,2),group='指定成员卡',bonus_ranges=(('成员卡参数加成',10,15),)))
        rewards=tuple(ActivityFact('奖励卡',('累计积分','数量：'+str(count),f'所需积分：{point}'),
                    preview=True,group='奖励卡牌',reference=(2,3)) for count,point in ((1,100),(1,200),(2,300)))
        record=SimpleNamespace(event_type_id=1,ranking_modes=(),details=(ActivitySection('加成',facts,True),ActivitySection('奖励',rewards,True)))
        rows=overview_rows(record,(InfoRow('已投影卡',kind='card',reference=(2,1)),
                                  InfoRow('额外奖励关联',kind='card',reference=(2,1),tags=('奖励',))))
        bonuses=next(r for r in rows if r.group=='加成')
        self.assertEqual(len(bonuses.children),1)
        self.assertIn('+10～15%',bonuses.children[0].body[0])
        self.assertEqual(len(bonuses.children[0].children),2)
        reward=next(r for r in rows if r.title=='奖励卡牌')
        self.assertEqual(len(reward.children),1)
        self.assertEqual(reward.children[0].body, ('成员卡 ID 3',))
        self.assertEqual([f.lines[2] for f in record.details[1].facts], ['所需积分：100','所需积分：200','所需积分：300'])
        self.assertTrue(any(r.title=='已投影卡' for r in rows))
        self.assertTrue(any(r.title=='额外奖励关联' for r in rows))
        self.assertNotIn('所需积分：300',info_text((InfoView('活动',rows=rows),)))
        self.assertIn('档位1',info_text((InfoView('活动',rows=rows),)))
        from ournotes_bot.query.activity_query import detail_rows
        self.assertIn('档位1：+10%', '\n'.join(v for r in detail_rows(record,'加成') for v in r.body))


if __name__ == '__main__':
    unittest.main()
