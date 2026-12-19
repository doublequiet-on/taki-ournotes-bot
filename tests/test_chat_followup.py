import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from ournotes_bot.application.chat_followup import Followups, Question
from ournotes_bot.application.chat_proactive_runtime import ProactiveChat
from ournotes_bot.application.chat_store import ChatStore
from ournotes_bot.application.chat_tasks import (
    ResearchTask,
    TaskContexts,
    explicit_entities,
    read_entity_fields,
)
from ournotes_bot.data import SongRepository
from ournotes_bot.domain.chat import ChatMessage
from ournotes_bot.sources.yatta import BASE, build_data, build_support_cards
from test_query import CARDS, CHARACTERS, META, SONGS, SUPPORTS


class FollowupTests(unittest.TestCase):
    def setUp(self):
        self.now=0
        self.scheduled=[]
        def schedule(delay,callback):
            class Timer:
                cancelled=False
                def cancel(self):self.cancelled=True
            timer=Timer();self.scheduled.append((self.now+delay,callback,timer));return timer
        self.tracker=Followups(clock=lambda:self.now,window=45,capacity=2,schedule=schedule)
        self.scope=('group','one')

    def delivered(self,text='你说哪个方面？'):
        generation=self.tracker.changed(self.scope)
        self.tracker.delivered(self.scope,generation,'u1','source','原问题',None,'',100,1,'epoch','sent',text,200)

    def test_same_person_can_submit_multiple_related_messages(self):
        self.delivered()
        self.tracker.observe(self.scope,'u1','answer',201,2,'epoch')
        self.assertEqual(self.tracker.match(self.scope,'answer').text,'你说哪个方面？')
        self.tracker.observe(self.scope,'u1','next',202,3,'epoch')
        self.assertIsNotNone(self.tracker.match(self.scope,'next'))

    def test_intervening_user_does_not_close_original_window(self):
        self.delivered();self.tracker.observe(self.scope,'u2','other',201,2,'epoch')
        self.assertIsNone(self.tracker.match(self.scope,'other'))
        self.tracker.observe(self.scope,'u1','answer',202,3,'epoch')
        self.assertIsNotNone(self.tracker.match(self.scope,'answer'))

    def test_platform_clock_skew_is_not_used_for_order(self):
        self.delivered();self.tracker.observe(self.scope,'u1','answer',101,2,'epoch')
        self.assertIsNotNone(self.tracker.match(self.scope,'answer'))

    def test_equal_timestamp_uses_strict_ingress_order(self):
        self.delivered();self.tracker.observe(self.scope,'u1','answer',100,2,'epoch')
        self.assertIsNotNone(self.tracker.match(self.scope,'answer'))

    def test_expiry_and_late_ack_after_new_activity(self):
        self.delivered();self.now+=45
        self.tracker.observe(self.scope,'u1','answer',201,2,'epoch')
        self.assertIsNone(self.tracker.match(self.scope,'answer'))
        old=self.tracker.changed(self.scope);self.tracker.changed(self.scope)
        self.tracker.delivered(self.scope,old,'u1','source','原问题',None,'',100,1,'epoch','sent','问题？',200)
        self.assertIsNone(self.tracker.match(self.scope,'answer'))

    def test_non_question_and_bounded_scopes(self):
        self.delivered('说完了')
        self.tracker.observe(self.scope,'u1','answer',201,2,'epoch')
        self.assertIsNotNone(self.tracker.match(self.scope,'answer'))
        for index in range(3):self.tracker.changed(('group',str(index)))
        self.assertLessEqual(len(self.tracker.generations),2)

    def test_old_sequence_or_gateway_restart_rejects_uncertain_order(self):
        for seq,epoch in ((1,'epoch'),(2,'new-epoch')):
            with self.subTest(seq=seq,epoch=epoch):
                self.delivered()
                self.tracker.observe(self.scope,'u1','answer',201,seq,epoch)
                self.assertIsNone(self.tracker.match(self.scope,'answer'))

    def test_cleared_and_recreated_scope_cannot_revive_old_ack(self):
        old=self.tracker.changed(self.scope)
        self.tracker.clear(self.scope);self.tracker.changed(self.scope)
        self.tracker.delivered(self.scope,old,'u1','source','原问题',None,'',100,1,'epoch','sent','问题？',200)
        self.assertFalse(self.tracker.questions)

    def test_idle_expiration_runs_without_new_messages(self):
        self.delivered();self.now=45
        for at,callback,timer in self.scheduled:
            if at<=self.now and not timer.cancelled:callback()
        self.assertFalse(self.tracker.questions)
        self.assertFalse(self.tracker.timers)

    def test_two_users_keep_independent_windows(self):
        for user in ('u1','u2'):
            generation=self.tracker.changed(self.scope,user)
            self.tracker.delivered(self.scope,generation,user,'source-'+user,'原问题',None,'',100,1,'epoch','sent-'+user,'回答',200)
        self.tracker.observe(self.scope,'u1','answer1',201,3,'epoch')
        self.tracker.observe(self.scope,'u2','answer2',202,4,'epoch')
        self.assertEqual(self.tracker.match(self.scope,'answer1').user_id,'u1')
        self.assertEqual(self.tracker.match(self.scope,'answer2').user_id,'u2')
        self.tracker.clear(self.scope,'u1')
        self.assertIsNotNone(self.tracker.match(self.scope,'answer2'))

    def test_observation_does_not_refresh_expiry(self):
        self.delivered('普通回答')
        self.now=44
        self.tracker.observe(self.scope,'u1','answer',201,5,'epoch')
        self.now=45
        self.assertIsNone(self.tracker.match(self.scope,'answer'))

    def test_settings_resize_does_not_renew_existing_window(self):
        self.delivered();self.now=30
        self.tracker.resize(self.scope,20)
        self.assertFalse(self.tracker.questions)


class ChatTaskContinuityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = SongRepository(BASE, Path(self.temp.name) / 'cache.json')
        self.repo.data_source = 'haneoka'
        self.repo.songs, cards = build_data(CHARACTERS, CARDS, SONGS, META)
        supports = build_support_cards(CHARACTERS, SUPPORTS)
        self.repo.cards = [
            replace(cards[0], id=31, title='晴空成员', localized={}, band='MyGO!!!!!',
                    catalog={'bands': ['MyGO!!!!!'], 'detail_loaded': True}),
            replace(cards[0], id=32, title='星河成员', localized={}, band='Ave Mujica',
                    catalog={'detail_loaded': True}),
        ]
        self.repo.support_cards = [
            replace(supports[0], id=31, title='晴空快照', localized={},
                    catalog={'bands': ['MyGO!!!!!', 'Ave Mujica'], 'just_window_expand': True, 'detail_loaded': True}),
            replace(supports[0], id=32, title='星河留影', localized={},
                    catalog={'bands': ['MyGO!!!!!'], 'just_window_expand': False, 'detail_loaded': True}),
            replace(supports[0], id=33, title='晨光留影', localized={},
                    catalog={'detail_loaded': True}),
        ]
        self.repo.metadata = {'source': BASE, 'data_source': 'haneoka', 'schema': 4}

    @staticmethod
    def request(mid, stamp, user_id='u1'):
        return SimpleNamespace(
            scope={'instance_id': 'i', 'app_id': 'a', 'platform': 'qq', 'kind': 'group', 'conversation_id': 'g1'},
            user_id=user_id,
            message_id=mid,
            timestamp_ms=stamp,
        )

    def test_explicit_entities_recognizes_snapshot_liuying_and_mixed_card_queries(self):
        snap = explicit_entities(self.repo, '快照31的技能是什么')
        self.assertEqual(list(snap), ['support_card:31'])

        liuying = explicit_entities(self.repo, '留影32的属性怎么样')
        self.assertEqual(list(liuying), ['support_card:32'])

        mixed_ids = explicit_entities(self.repo, '比较成员卡31和快照32')
        self.assertEqual(set(mixed_ids), {'card:31', 'support_card:32'})

        mixed_role_liuying = explicit_entities(self.repo, '对比角色卡31与留影卡32')
        self.assertEqual(set(mixed_role_liuying), {'card:31', 'support_card:32'})

        mixed_titles = explicit_entities(self.repo, '对比角色卡和快照，晴空成员、星河留影')
        self.assertEqual(set(mixed_titles), {'card:31', 'support_card:32'})

    def test_read_entity_fields_card_summary_includes_bands_and_just_window_expand(self):
        card_catalog_bands = read_entity_fields(self.repo, {'kind': 'card', 'id': 31}, ['summary'])
        self.assertEqual(
            card_catalog_bands['fields']['summary'],
            {'id': 31, 'title': '晴空成员', 'character': '高松灯', 'rarity': 2, 'bands': ['MyGO!!!!!']},
        )

        card_fallback_band = read_entity_fields(self.repo, {'kind': 'card', 'id': 32}, ['summary'])
        self.assertEqual(card_fallback_band['fields']['summary']['bands'], ['Ave Mujica'])
        self.assertNotIn('just_window_expand', card_fallback_band['fields']['summary'])

        snap_expand = read_entity_fields(self.repo, {'kind': 'support_card', 'id': 31}, ['summary'])
        self.assertEqual(
            snap_expand['fields']['summary'],
            {
                'id': 31, 'title': '晴空快照', 'character': '高松灯', 'rarity': 3,
                'bands': ['MyGO!!!!!', 'Ave Mujica'], 'just_window_expand': True,
            },
        )

        snap_no_expand = read_entity_fields(self.repo, {'kind': 'support_card', 'id': 32}, ['summary'])
        self.assertEqual(snap_no_expand['fields']['summary']['bands'], ['MyGO!!!!!'])
        self.assertIs(snap_no_expand['fields']['summary']['just_window_expand'], False)

        snap_plain = read_entity_fields(self.repo, {'kind': 'support_card', 'id': 33}, ['summary'])
        self.assertNotIn('bands', snap_plain['fields']['summary'])
        self.assertNotIn('just_window_expand', snap_plain['fields']['summary'])

    def test_session_findings_persist_without_research_task_set_and_enforce_bounds(self):
        now = [10.0]
        contexts = TaskContexts(clock=lambda: now[0])
        req1 = self.request('m1', 1000)
        task = contexts.begin(req1, lambda *_: True, catalog_version='v1')
        task.last_question = '   先查一下晴空成员和晴空快照，还有最新卡池   '
        self.assertEqual(task.record_entity('card', 31, '晴空成员', server='jp'), 'card:31')
        self.assertEqual(task.record_entity('support_card', 31, '晴空快照', server='jp'), 'support_card:31')
        self.assertEqual(task.record_entity('gacha', 9, '测试卡池', server='intl'), 'gacha:9')
        self.assertEqual(task.record_entity('notice', 'n1', '维护公告', server=''), 'notice:n1')
        task.record_read('site_read', 'card:31', '', server='jp')
        task.record_read('site_read', 'card:31', '晴空成员', server='jp')
        task.record_read('site_read', 'card:31', '晴空成员', server='jp')
        task.record_gap('未确认国际服还是日服')
        task.record_gap('未确认国际服还是日服')
        task.readings['card:31'] = {'summary'}
        task.knowledge_chunks.add('chunk-1')

        self.assertTrue(task.has_findings())
        self.assertEqual(len(task.read_items), 1)
        self.assertEqual(task.read_items[0]['label'], '晴空成员')
        self.assertEqual(task.open_gaps, ['未确认国际服还是日服'])
        self.assertTrue(contexts.commit(req1, task, 'ack1'))
        self.assertEqual(contexts.status(req1.scope)['active_tasks'], 0)

        req2 = self.request('m2', 2000)
        continued = contexts.begin(req2, lambda *_: True, catalog_version='v1')
        self.assertEqual(continued.last_question, '先查一下晴空成员和晴空快照，还有最新卡池')
        self.assertEqual(set(continued.discovered_entities), {'card:31', 'support_card:31', 'gacha:9', 'notice:n1'})
        self.assertEqual(set(continued.entities), {'card:31', 'support_card:31'})
        self.assertEqual(continued.read_items, [dict(tool='site_read', ref='card:31', label='晴空成员', server='jp')])
        self.assertEqual(continued.open_gaps, ['未确认国际服还是日服'])
        self.assertEqual(continued.readings, {})
        self.assertEqual(continued.knowledge_chunks, set())

        summary = continued.session_context()
        self.assertEqual(set(summary), {'last_question', 'discovered_entities', 'read_items', 'open_gaps'})
        self.assertLess(len(json.dumps(summary, ensure_ascii=False)), 800)

        # Saturate every collection past its cap and verify deterministic bounding.
        saturated = ResearchTask(last_question='问' * 300)
        for index in range(15):
            saturated.record_entity('card', index, f'超长卡片名称{index}' + '字' * 60, server='jp')
        for index in range(20):
            saturated.record_read('site_read', f'card:{index}', f'已读说明{index}' + '文' * 60, server='jp')
        for index in range(9):
            saturated.record_gap(f'缺口{index}:' + '待确认参数' * 30)
        self.assertEqual(len(saturated.discovered_entities), 12)
        self.assertNotIn('card:0', saturated.discovered_entities)
        self.assertIn('card:14', saturated.discovered_entities)
        self.assertEqual(len(saturated.read_items), 16)
        self.assertEqual(saturated.read_items[0]['ref'], 'card:4')
        self.assertEqual(len(saturated.open_gaps), 6)
        self.assertTrue(all(len(gap) <= 120 for gap in saturated.open_gaps))
        bounded = saturated.session_context()
        self.assertLess(len(json.dumps(bounded, ensure_ascii=False)), 800)

        # Clearing the only finding removes the findings-only task on commit.
        req_gap = self.request('m3', 3000, user_id='u2')
        gap_only = contexts.begin(req_gap, lambda *_: True)
        gap_only.record_gap('还缺难度')
        self.assertTrue(contexts.commit(req_gap, gap_only, 'ack3'))
        req_clear = self.request('m4', 4000, user_id='u2')
        resolved = contexts.begin(req_clear, lambda *_: True)
        resolved.clear_gaps()
        self.assertEqual(resolved.session_context(), {})
        self.assertFalse(contexts.commit(req_clear, resolved, 'ack4'))
        self.assertFalse(contexts.begin(self.request('m5', 5000, user_id='u2'), lambda *_: True).has_findings())

    def test_catalog_version_change_invalidates_stale_catalog_entities_only(self):
        contexts = TaskContexts(clock=lambda: 10.0)
        req1 = self.request('m1', 1000)
        task = contexts.begin(req1, lambda *_: True, catalog_version='cat-v1')
        task.last_question = '对比一下新卡和公告'
        for kind, ident, title in (
            ('song', 100001, '迷星叫'),
            ('card', 31, '晴空成员'),
            ('support_card', 31, '晴空快照'),
            ('gacha', 5, '精选卡池'),
            ('event', 8, '巡演活动'),
            ('character', 1, '高松灯'),
            ('notice', 'n-42', '系统维护公告'),
        ):
            task.record_entity(kind, ident, title, server='jp' if kind != 'notice' else '')
        task.record_read('site_read', 'card:31', '晴空成员', server='jp')
        task.record_read('knowledge_search', 'rule:luck', 'LUCK规则', server='jp')
        task.record_gap('未确认是否算国际服')
        self.assertTrue(contexts.commit(req1, task, 'ack1'))

        same_version = contexts.begin(self.request('m2', 2000), lambda *_: True, catalog_version='cat-v1')
        self.assertEqual(len(same_version.discovered_entities), 7)
        self.assertEqual(set(same_version.entities), {'song:100001', 'card:31', 'support_card:31'})

        updated = contexts.begin(self.request('m3', 3000), lambda *_: True, catalog_version='cat-v2')
        self.assertEqual(set(updated.discovered_entities), {'notice:n-42'})
        self.assertEqual(updated.entities, {})
        self.assertEqual(updated.read_items, [dict(tool='knowledge_search', ref='rule:luck', label='LUCK规则', server='jp')])
        self.assertEqual(updated.last_question, '对比一下新卡和公告')
        self.assertEqual(updated.open_gaps, ['未确认是否算国际服'])

    def test_topic_switch_clears_findings_and_deleted_source_drops_inherited_session(self):
        contexts = TaskContexts(clock=lambda: 10.0)
        req1 = self.request('m1', 1000)
        task = contexts.begin(req1, lambda *_: True, catalog_version='cat-v1')
        task.last_question = '查晴空快照'
        task.record_entity('support_card', 31, '晴空快照')
        task.record_read('site_read', 'support_card:31', '晴空快照', server='jp')
        task.record_gap('缺等级')
        self.assertTrue(contexts.commit(req1, task, 'ack1'))

        req_switch = self.request('m2', 2000)
        switched = contexts.begin(req_switch, lambda *_: True, transition='switch', catalog_version='cat-v1')
        self.assertFalse(switched.has_findings())
        self.assertEqual(switched.last_question, '')
        self.assertEqual(switched.discovered_entities, {})
        self.assertEqual(switched.read_items, [])
        self.assertEqual(switched.open_gaps, [])
        self.assertEqual(switched.session_context(), {})
        self.assertFalse(contexts.commit(req_switch, switched, 'ack2'))

        # Next turn stays clean after switch until explicit resume.
        after_switch = contexts.begin(self.request('m3', 3000), lambda *_: True, catalog_version='cat-v1')
        self.assertFalse(after_switch.has_findings())

        # Explicit resume restores Turn 1 findings and still checks catalog staleness.
        resumed = contexts.begin(self.request('m4', 4000), lambda *_: True, transition='resume', catalog_version='cat-v2')
        self.assertEqual(resumed.last_question, '查晴空快照')
        self.assertEqual(resumed.open_gaps, ['缺等级'])
        self.assertEqual(resumed.discovered_entities, {})

        # Invalid source drops inherited session findings completely.
        req_valid = self.request('m5', 5000, user_id='u3')
        owned = contexts.begin(req_valid, lambda *_: True)
        owned.record_entity('card', 31, '晴空成员')
        owned.record_gap('待确认')
        self.assertTrue(contexts.commit(req_valid, owned, 'ack5'))
        invalidated = contexts.begin(self.request('m6', 6000, user_id='u3'), lambda *_: False)
        self.assertFalse(invalidated.has_findings())


class ProactiveFollowupHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 10_000.0
        self.scope = {
            'instance_id': 'inst',
            'app_id': 'app',
            'platform': 'qq',
            'kind': 'group',
            'conversation_id': 'g1',
        }
        self.other_scope = {**self.scope, 'conversation_id': 'g2'}
        self.store = ChatStore(Path(self.temp.name) / 'chat.sqlite', 'inst\0app', clock=lambda: self.now)
        self.addCleanup(self.store.close)
        self.tasks = TaskContexts(clock=lambda: self.now)
        self.bound_ids = []
        self.agent = SimpleNamespace(
            store=self.store,
            tasks=self.tasks,
            images=SimpleNamespace(get=lambda *_: None),
            image_scope=lambda req: tuple(req.scope.values()),
            runtime=SimpleNamespace(backend=SimpleNamespace(clock=lambda: self.now)),
            bind_memory=lambda work, rows: self.bound_ids.extend(row['message_id'] for row in rows),
        )
        self.proactive = ProactiveChat.__new__(ProactiveChat)
        self.proactive.agent = self.agent
        self.proactive.settings = lambda group_id: {
            'followup_enabled': True,
            'followup_window_seconds': 180,
            'coalesce_seconds': 1.5,
            'excluded_users': [],
        }

    def record_exchange(self, delivery_id, user_mid, user_text, reply_mid, reply_text, *,
                        user_id='u1', stamp_ms=None, reply_ms=None, scope=None, ack=True):
        target_scope = scope or self.scope
        user_stamp = int(self.now * 1000) if stamp_ms is None else stamp_ms
        work = SimpleNamespace(
            delivery=delivery_id,
            request=SimpleNamespace(scope=target_scope, timestamp_ms=user_stamp, trigger='mention'),
            model_snapshot=SimpleNamespace(profile=SimpleNamespace(config_version='v1')),
        )
        user_msg = ChatMessage(user_mid, user_id, user_text, user_stamp, display_name=user_id)
        self.store.begin(work, [{'role': 'user', 'content': json.dumps(asdict(user_msg), ensure_ascii=False)}])
        if ack:
            prev_now = self.now
            if reply_ms is not None:
                self.now = reply_ms / 1000.0
            try:
                self.store.event(
                    delivery_id,
                    'delivery/0',
                    'delivery',
                    {'message_id': reply_mid, 'status': 'success', 'text': reply_text, 'allow_context': True},
                )
            finally:
                self.now = prev_now

    def make_followup_work(self, followup, current_mid, current_text, current_ms, *, user_id='u1'):
        current = ChatMessage(current_mid, user_id, current_text, current_ms, display_name=user_id)
        request = SimpleNamespace(
            scope=self.scope,
            conversation_id='g1',
            user_id=user_id,
            message_id=current_mid,
            timestamp_ms=current_ms,
            quoted_text='',
        )
        proactive = SimpleNamespace(
            followup=followup,
            lightweight=False,
            evidence_route='',
            messages=(current,),
            addressed_message_ids=(),
            image_boundary_id='',
            context_gap_ms=None,
        )
        return SimpleNamespace(request=request, proactive=proactive, chat_context_cuts=set())

    def test_multi_turn_continuations_retain_up_to_two_preceding_same_user_exchanges(self):
        base_ms = int(self.now * 1000)
        self.record_exchange('d1', 'm1', '第一轮问题', 'r1', '第一轮回复', stamp_ms=base_ms - 60_000, reply_ms=base_ms - 59_000)
        self.record_exchange('du2', 'u2_m', '其他群友的问题', 'u2_r', '其他群友的回复',
                             user_id='u2', stamp_ms=base_ms - 50_000, reply_ms=base_ms - 49_000)
        self.record_exchange('d2', 'm2', '第二轮追问', 'r2', '第二轮回复', stamp_ms=base_ms - 40_000, reply_ms=base_ms - 39_000)
        self.record_exchange('d3', 'm3', '第三轮追问', 'r3', '第三轮回复', stamp_ms=base_ms - 20_000, reply_ms=base_ms - 19_000)
        self.record_exchange('d4', 'm4', '第四轮追问', 'r4', '第四轮回复', stamp_ms=base_ms - 10_000, reply_ms=base_ms - 9_000)

        # Turn 3 continuation (after Turn 1 + Turn 2) keeps Turn 1 and excludes u2.
        q3 = Question('u1', 'm2', '第二轮追问', None, 'u1', base_ms - 40_000, 2, 'e1',
                      'r2', '第二轮回复', self.now, 'g1', base_ms - 39_000, observed_ids=('m_cur',))
        self.bound_ids.clear()
        history3 = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(q3, 'm_cur', '第三轮输入', base_ms - 30_000))]
        self.assertEqual([row['message_id'] for row in history3], ['m1', 'r1', 'm2', 'r2', 'm_cur'])
        self.assertEqual(self.bound_ids, ['m1', 'r1'])

        # Turn 4 continuation retains 2 preceding exchanges (Turn 1 + Turn 2) before Turn 3.
        q4 = Question('u1', 'm3', '第三轮追问', None, 'u1', base_ms - 20_000, 3, 'e1',
                      'r3', '第三轮回复', self.now, 'g1', base_ms - 19_000, observed_ids=('m_cur',))
        history4 = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(q4, 'm_cur', '第四轮输入', base_ms - 15_000))]
        self.assertEqual([row['message_id'] for row in history4], ['m1', 'r1', 'm2', 'r2', 'm3', 'r3', 'm_cur'])

        # Turn 5 continuation caps preceding exchanges at the 2 most recent (Turn 2 + Turn 3).
        q5 = Question('u1', 'm4', '第四轮追问', None, 'u1', base_ms - 10_000, 4, 'e1',
                      'r4', '第四轮回复', self.now, 'g1', base_ms - 9_000, observed_ids=('m_cur',))
        history5 = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(q5, 'm_cur', '第五轮输入', base_ms))]
        self.assertEqual([row['message_id'] for row in history5], ['m2', 'r2', 'm3', 'r3', 'm4', 'r4', 'm_cur'])

    def test_followup_history_never_resurrects_deleted_unacked_expired_or_other_scope_messages(self):
        base_ms = int(self.now * 1000)
        # Expired (> 15m ago)
        self.record_exchange('d_exp', 'exp_m', '超时旧问题', 'exp_r', '超时旧回复',
                             stamp_ms=base_ms - 905_000, reply_ms=base_ms - 904_000)
        # Deleted user source (cascades to assistant reply)
        self.record_exchange('d_del', 'del_m', '已删除问题', 'del_r', '已删除回复',
                             stamp_ms=base_ms - 80_000, reply_ms=base_ms - 79_000)
        self.store.delete_messages(self.scope, ['del_m'])
        # Un-ACKed turn (user message saved, no assistant delivery)
        self.record_exchange('d_unack', 'unack_m', '未送达问题', 'unack_r', '不会写入',
                             stamp_ms=base_ms - 70_000, ack=False)
        # Assistant reply deleted (incomplete pair)
        self.record_exchange('d_part', 'part_m', '仅删回复的问题', 'part_r', '被删的回复',
                             stamp_ms=base_ms - 60_000, reply_ms=base_ms - 59_000)
        self.store.delete_messages(self.scope, ['part_r'])
        # Another group scope
        self.record_exchange('d_other', 'other_m', '别群的问题', 'other_r', '别群的回复',
                             stamp_ms=base_ms - 50_000, reply_ms=base_ms - 49_000, scope=self.other_scope)
        # Valid recent same-user exchange
        self.record_exchange('d_ok', 'ok_m', '有效上轮问题', 'ok_r', '有效上轮回复',
                             stamp_ms=base_ms - 40_000, reply_ms=base_ms - 39_000)
        # Active followup anchor
        self.record_exchange('d_cur', 'cur_m', '上一句追问', 'cur_r', '上一句回复',
                             stamp_ms=base_ms - 10_000, reply_ms=base_ms - 9_000)

        followup = Question('u1', 'cur_m', '上一句追问', None, 'u1', base_ms - 10_000, 2, 'e1',
                            'cur_r', '上一句回复', self.now, 'g1', base_ms - 9_000, observed_ids=('now_m',))
        history = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(followup, 'now_m', '再确认下', base_ms))]
        self.assertEqual([row['message_id'] for row in history], ['ok_m', 'ok_r', 'cur_m', 'cur_r', 'now_m'])

    def test_followup_history_respects_topic_shift_and_byte_budget(self):
        base_ms = int(self.now * 1000)
        self.record_exchange('d1', 'm1', '旧话题问题', 'r1', '旧话题回复',
                             stamp_ms=base_ms - 60_000, reply_ms=base_ms - 59_000)
        self.record_exchange('d2', 'm2', '换个话题，聊新曲', 'r2', '好的，聊新曲',
                             stamp_ms=base_ms - 20_000, reply_ms=base_ms - 19_000)

        shifted = Question('u1', 'm2', '换个话题，聊新曲', None, 'u1', base_ms - 20_000, 2, 'e1',
                           'r2', '好的，聊新曲', self.now, 'g1', base_ms - 19_000, observed_ids=('m3',))
        history_shifted = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(shifted, 'm3', '新曲物量多少', base_ms))]
        self.assertEqual([row['message_id'] for row in history_shifted], ['m2', 'r2', 'm3'])

        # Byte budget trims oldest preceding exchange first and does not bind trimmed rows.
        self.store.clear_scope(self.scope)
        self.now += 100
        base_ms = int(self.now * 1000)
        big_a = '甲' * 2800
        big_b = '乙' * 2800
        big_cur = '丙' * 2800
        self.record_exchange('b1', 'bm1', big_a, 'br1', '短回复一',
                             stamp_ms=base_ms - 40_000, reply_ms=base_ms - 39_000)
        self.record_exchange('b2', 'bm2', big_b, 'br2', '短回复二',
                             stamp_ms=base_ms - 30_000, reply_ms=base_ms - 29_000)
        self.record_exchange('b3', 'bm3', '当前问题', 'br3', '当前回复',
                             stamp_ms=base_ms - 10_000, reply_ms=base_ms - 9_000)
        q_big = Question('u1', 'bm3', '当前问题', None, 'u1', base_ms - 10_000, 3, 'e1',
                         'br3', '当前回复', self.now, 'g1', base_ms - 9_000, observed_ids=('bm4',))
        work = self.make_followup_work(q_big, 'bm4', big_cur, base_ms)
        self.bound_ids.clear()
        history_big = self.proactive.history(work)
        ids = [json.loads(item['content'])['message_id'] for item in history_big]
        total_bytes = sum(len(item['content'].encode()) for item in history_big)
        self.assertLessEqual(total_bytes, 24576)
        self.assertIn('history_budget', work.chat_context_cuts)
        self.assertEqual(ids, ['bm2', 'br2', 'bm3', 'br3', 'bm4'])
        self.assertEqual(self.bound_ids, ['bm2', 'br2'])

    def test_followup_history_excludes_excluded_user_and_pre_shift_prior_ids(self):
        base_ms = int(self.now * 1000)
        # Regression #7: excluded user gets no preceding exchanges at all.
        self.record_exchange('e1', 'em1', '旧问题', 'er1', '旧回复',
                             stamp_ms=base_ms - 50_000, reply_ms=base_ms - 49_000)
        self.record_exchange('e2', 'em2', '追问', 'er2', '回复',
                             stamp_ms=base_ms - 20_000, reply_ms=base_ms - 19_000)
        self.proactive.settings = lambda group_id: {
            'followup_enabled': True,
            'followup_window_seconds': 180,
            'coalesce_seconds': 1.5,
            'excluded_users': [{'user_id': 'u1'}],
        }
        q_excl = Question('u1', 'em2', '追问', None, 'u1', base_ms - 20_000, 2, 'ex1',
                          'er2', '回复', self.now, 'g1', base_ms - 19_000,
                          observed_ids=('em3',), prior_exchange_ids=('em1', 'er1'))
        history_excl = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(q_excl, 'em3', '再问', base_ms))]
        self.assertEqual([row['message_id'] for row in history_excl], ['em2', 'er2', 'em3'])

        # Regression #8: prior_exchange_ids before a topic shift are dropped.
        self.store.clear_scope(self.scope)
        self.now += 100
        base_ms = int(self.now * 1000)
        self.proactive.settings = lambda group_id: {
            'followup_enabled': True,
            'followup_window_seconds': 180,
            'coalesce_seconds': 1.5,
            'excluded_users': [],
        }
        self.record_exchange('s1', 'sm1', '旧话题', 'sr1', '旧回复',
                             stamp_ms=base_ms - 60_000, reply_ms=base_ms - 59_000)
        self.record_exchange('s2', 'sm2', '换个话题，聊新池', 'sr2', '好',
                             stamp_ms=base_ms - 30_000, reply_ms=base_ms - 29_000)
        q_shift = Question('u1', 'sm2', '换个话题，聊新池', None, 'u1', base_ms - 30_000, 2, 'ex2',
                           'sr2', '好', self.now, 'g1', base_ms - 29_000,
                           observed_ids=('sm3',), prior_exchange_ids=('sm1', 'sr1'))
        history_shift = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(q_shift, 'sm3', '当期UP是谁', base_ms))]
        self.assertEqual([row['message_id'] for row in history_shift], ['sm2', 'sr2', 'sm3'])

        # Mid-thread topic shift also drops older prior_exchange_ids.
        self.record_exchange('s3', 'sm4', '当期UP是谁', 'sr4', '双UP角色',
                             stamp_ms=base_ms - 10_000, reply_ms=base_ms - 9_000)
        q_after = Question('u1', 'sm4', '当期UP是谁', None, 'u1', base_ms - 10_000, 3, 'ex3',
                           'sr4', '双UP角色', self.now, 'g1', base_ms - 9_000,
                           observed_ids=('sm5',), prior_exchange_ids=('sm1', 'sr1'))
        history_after = [json.loads(item['content']) for item in self.proactive.history(
            self.make_followup_work(q_after, 'sm5', '概率呢', base_ms))]
        self.assertEqual([row['message_id'] for row in history_after], ['sm2', 'sr2', 'sm4', 'sr4', 'sm5'])

    def test_empty_to_versioned_catalog_evicts_entities_and_catalog_reads(self):
        # Regression #9: transitioning catalog_version "" -> "cat-v2" evicts stale
        # discovered_entities and catalog tool read_items (e.g. gachas:当前).
        contexts = TaskContexts(clock=lambda: 1000.0)
        req1 = ChatTaskContinuityTests().request('m1', 1000)
        t1 = contexts.begin(req1, lambda *_: True, catalog_version='')
        t1.record_entity('gacha', 77, '旧卡池')
        t1.record_read('site_search', 'gachas:当前', server='jp')
        t1.record_read('knowledge_read', 'jp110-just-window', server='jp')
        self.assertTrue(contexts.commit(req1, t1, 'ack1'))

        req2 = ChatTaskContinuityTests().request('m2', 2000)
        t2 = contexts.begin(req2, lambda *_: True, catalog_version='cat-v2')
        self.assertEqual(t2.discovered_entities, {})
        self.assertEqual([item['tool'] for item in t2.read_items], ['knowledge_read'])
        self.assertEqual(t2.catalog_version, 'cat-v2')

