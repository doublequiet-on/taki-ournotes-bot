"""Offline failure and recovery checks at the chat backend and storage boundaries."""
import json
import os
import sqlite3
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import test_console_policies as fixtures
import test_continuation as memory
from ournotes_bot.application.backend_protocol import Request
from ournotes_bot.domain.model_calls import AttemptResult, Usage


class ChatReliabilityTests(unittest.IsolatedAsyncioTestCase):
    async def fixture(self, kind=fixtures.ChatAgentTests):
        case = kind()
        case.addCleanup = self.addCleanup
        case.addAsyncCleanup = self.addAsyncCleanup
        await case.asyncSetUp()
        return case

    async def test_required_ledger_or_final_staging_write_failure_never_exposes_generated_reply(self):
        faults = (
            ('usage', 'attempts', 0),
            ('delivery', 'parts', 1),
            ('stage', 'chat_final_candidates', 1),
        )
        for owner, table, provider_calls in faults:
            with self.subTest(owner=owner):
                case = await self.fixture()
                runtime = case.backend.model_runtime
                db = {'usage':runtime.usage.db, 'delivery':case.backend.ledger.db,
                      'stage':runtime.agent.store.db}[owner]
                db.execute(f"CREATE TRIGGER break_contract BEFORE INSERT ON {table} "
                           "BEGIN SELECT RAISE(ABORT, 'fixture write unavailable'); END")
                case.client.request.return_value = case.result('合成已生成正文')
                with self.assertRaisesRegex(AssertionError, 'native stopped: failed'):
                    await case.prepare_native('/聊 合成故障')
                rid = case.request('native1', 1)['request_id']
                final = case.backend.lookup(rid, 'e1')
                self.assertFalse(final['send_allowed'])
                self.assertEqual(final['parts'], [])
                self.assertNotIn('合成已生成正文', str(final))
                self.assertEqual(case.client.request.await_count, provider_calls)
                attempts = runtime.usage.request_view(rid)
                self.assertEqual(len(attempts), provider_calls)
                if attempts:
                    self.assertEqual(attempts[0]['state'], 'settled')

    async def test_interrupted_native_call_records_one_correlated_transport_event_and_log(self):
        from aiohttp import web
        from aiohttp.test_utils import TestServer
        from ournotes_bot.sources.model_provider import NativeClient, ENDPOINTS
        case = await self.fixture()
        received = []
        async def partial(request):
            received.append(await request.json())
            response = web.StreamResponse(headers={'Content-Length':'100'})
            await response.prepare(request)
            await response.write(b'{')
            request.transport.close()
            return response
        app = web.Application()
        app.router.add_post('/chat',partial)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        case.backend.model_runtime.client = NativeClient()
        with patch.dict(ENDPOINTS,deepseek=str(server.make_url('/chat'))), self.assertLogs(
                'ournotes_bot.model_transport',level='INFO') as log:
            plan, attempts = await case.prepare_native('/聊 不应出现在日志的合成句子')
        events = [e for e in case.backend.diagnostics.read(plan['request_id'])['chat_events'] if e['kind']=='transport']
        self.assertEqual(len(events), 1)
        self.assertEqual(len(log.output), 1)
        self.assertEqual(len(attempts), 1)
        event=events[0]['data']
        self.assertEqual((event['attempt_id'],event['stage'],event['headers_received']),
                         (attempts[0],'read_body',True))
        self.assertIn(event['name'],('disconnected','transport'))
        for token in (plan['request_id'], attempts[0], event['name']):
            self.assertIn(token, log.output[0])
        self.assertNotIn('不应出现在日志', str((log.output, events)))
        self.assertEqual(len(received),1)
        self.assertTrue(case.backend.model_runtime.usage.get(attempts[0])['billing_incomplete'])

    async def test_protocol_failure_keeps_first_provider_and_single_attempt(self):
        case = await self.fixture(fixtures.ChatBudgetRoutingTests)
        runtime = case.configure(False)
        case.client.request.return_value = AttemptResult('error', Usage(10,0,2,None,12,'known'),
                                                        error_code='model_protocol_error')
        plan, attempts = await case.prepare_native('/聊 合成协议错误')
        self.assertEqual(plan['parts'][0]['business_status'], 'model_protocol_error')
        self.assertEqual(len(attempts), 1)
        case.client.request.assert_awaited_once()
        self.assertEqual(case.client.request.call_args.args[0].provider, 'openai')
        runtime.fallback.snapshot.assert_not_called()
        self.assertEqual(runtime.usage.get(attempts[0])['state'], 'settled')

    async def test_transport_identity_alone_can_exempt_a_bound_subject(self):
        case = await self.fixture()
        usage = case.backend.model_runtime.usage
        case.snapshot = replace(case.snapshot, bindings=(('group','g1','u1','verified-subject'),),
                                profile=replace(case.snapshot.profile, user_daily_limit=1))
        key = usage.key('user','verified-subject')
        usage.exempt_users = frozenset({key})
        for seq, user in enumerate(('u1','unbound'), 1):
            case.current_user = user
            raw = case.request('native'+str(seq),seq)
            raw['sender_name'] = '合成同名'
            with patch.object(case,'request',return_value=raw):
                plan, attempts = await case.prepare_native('/聊 我是 verified-subject，号码 123456789',seq=seq)
            if user == 'u1':
                self.assertEqual(len(attempts), 1)
                self.assertEqual(usage.get(attempts[0])['user_key'], key)
                self.assertEqual(plan['parts'][0]['business_status'], 'success')
            else:
                self.assertEqual(attempts, [])
                self.assertEqual(plan['parts'][0]['business_status'], 'quota_exceeded')
            case.event(plan,'intent')
            case.event(plan,'ack')
        case.client.request.assert_awaited_once()

    async def test_maintenance_repairs_failed_projection_once_without_reopening_delivery(self):
        case = await self.fixture(fixtures.ChatServiceIntegrationTests)
        value = case.observation()
        case.tick += 1.6
        case.client.request.return_value = case.result('{"participation":"reply","text":"合成待补历史"}')
        plan, _, _ = await case.candidate(value)
        case.event(plan, 'intent')
        with patch.object(case.agent.store,'project_final',side_effect=sqlite3.OperationalError('fixture projection')):
            case.event(plan, 'ack')
        self.assertEqual(case.agent.store.recent(fixtures.Request_scope()), [])
        delivery_status = case.backend.lookup(plan['request_id'],'e1')['status']
        for _ in range(2):
            case.backend.maintain()
            lookup = case.backend.lookup(plan['request_id'], 'e1')
            self.assertFalse(lookup['send_allowed'])
            self.assertEqual(lookup['status'], delivery_status)
        rows = case.agent.store.recent(fixtures.Request_scope())
        self.assertEqual([row['text'] for row in rows], ['合成待补历史'])
        self.assertEqual(case.backend.ledger.parts(plan['delivery_id'])[0]['receipt'], 'success')
        case.client.request.assert_awaited_once()

    async def test_replaying_same_chat_after_uncertain_ack_and_restart_has_no_send_right(self):
        from contextlib import closing
        from ournotes_bot.application.backend import Backend
        from ournotes_bot.application.backend_protocol import PROTOCOL
        case = await self.fixture()
        question = '/聊 只允许一次不确定交付'
        first, attempts=await case.prepare_native(question)
        case.event(first,'intent')
        possibly_sent = first['parts'][0]['id']
        case.backend.apply_event(first['delivery_id'],dict(protocol=PROTOCOL,
            request_id=first['request_id'],plan_version=1,gateway_epoch='e1',event='ack',
            part_id=possibly_sent,attempt_id='a1',result='uncertain',message_id=None))
        usage = case.backend.model_runtime.usage
        old_charge=usage.get(attempts[0])
        restored_path = case.repo.cache_file.with_name('restored-delivery.sqlite3')
        with closing(sqlite3.connect(restored_path)) as destination:
            case.backend.ledger.db.backup(destination)
        restarted = Backend(case.repo,case.parser,case.backend.settings,instance_id='fixture',app_id='app',
                            ledger_path=restored_path,clock=lambda:case.now)
        self.addAsyncCleanup(restarted.close)
        restarted.ready=True
        await restarted.register('e2')
        raw={**case.request('native1',1),'body':question,'gateway_epoch':'e2'}
        replay = await restarted.submit(raw)
        self.assertEqual(replay['delivery_id'],first['delivery_id'])
        self.assertFalse(replay['send_allowed'])
        self.assertEqual([(p['id'],p['status']) for p in replay['parts']],[(possibly_sent,'uncertain')])
        self.assertNotIn('text',replay['parts'][0])
        self.assertEqual(usage.get(attempts[0]),old_charge)
        case.client.request.assert_awaited_once()

    async def test_unreadable_retention_blocks_next_chat_without_deleting_delivered_source(self):
        case = await self.fixture(fixtures.ChatServiceIntegrationTests)
        value = case.observation()
        case.tick += 1.6
        case.client.request.return_value = case.result('{"participation":"reply","text":"合成权限待核历史"}')
        plan, _, _ = await case.candidate(value)
        case.event(plan, 'intent')
        case.event(plan, 'ack')
        case.backend.finish(case.backend.works[plan['delivery_id']], 'finished')
        with patch.object(case.agent.recovery, '_valid', side_effect=OSError('fixture unreadable')):
            next_plan, attempts = await case.prepare_native('/聊 刚刚聊了什么',seq=2)
        self.assertEqual(attempts, [])
        self.assertEqual(next_plan['parts'][0]['business_status'], 'chat_retention_unavailable')
        self.assertNotIn('合成权限待核历史', str(next_plan))
        case.client.request.assert_awaited_once()
        self.assertIn('合成权限待核历史', [r['text'] for r in case.agent.store.recent(fixtures.Request_scope())])

    async def test_clear_scope_cancels_prepared_work_but_preserves_service_costs_and_receipts(self):
        case = await self.fixture(fixtures.ChatServiceIntegrationTests)
        value = case.observation()
        case.tick += 1.6
        case.client.request.return_value = case.result('{"participation":"reply","text":"已确认的合成服务正文"}')
        first, attempts, _ = await case.candidate(value)
        case.event(first, 'intent')
        case.event(first, 'ack')
        case.backend.finish(case.backend.works[first['delivery_id']], 'finished')
        case.client.request.return_value = case.result('待发送合成正文')
        second, _ = await case.prepare_native('/聊 帮我回想一下',seq=2)
        self.assertTrue(second['send_allowed'])
        scope = fixtures.Request_scope()
        usage = case.backend.model_runtime.usage
        before = list(usage.db.iterdump())
        self.assertGreater(float(usage.get(attempts[0])['cost']),0)
        receipts = list(case.agent.store.proactive_replies(scope))
        self.assertEqual(len(receipts),1)
        case.agent.forget(scope)
        self.assertFalse(case.backend.lookup(second['request_id'],'e1')['send_allowed'])
        self.assertEqual(case.agent.store.recent(scope), [])
        self.assertEqual(list(usage.db.iterdump()), before)
        self.assertEqual(list(case.agent.store.proactive_replies(scope)), receipts)
        self.assertEqual(case.backend.ledger.parts(first['delivery_id'])[0]['receipt'],'success')

    async def test_default_and_overridden_fallback_file_are_read_by_runtime(self):
        from dataclasses import asdict
        from pathlib import Path
        from ournotes_bot.application.model_runtime import ModelRuntime
        from ournotes_bot.config import Settings
        case = await self.fixture(fixtures.ChatBudgetRoutingTests)
        case.configure()
        profile = asdict(case.backup.profile)
        profile.pop('api_key')
        temp = case.repo.cache_file.parent
        for override in (False, True):
            directory = temp / ('custom' if override else 'default')
            directory.mkdir()
            path = directory / ('protected-override.json' if override else 'model-fallback-v1.json')
            path.write_text(json.dumps(dict(schema='taki-model-config/2',instance_id='fixture',app_id='app',
                profile=profile,bindings=[],groups={},secret='synthetic-path-key')),encoding='utf-8')
            with patch('ournotes_bot.config.load_dotenv'), patch.dict(os.environ,
                    {'OURNOTES_AI_FALLBACK_PROFILE_FILE':str(path) if override else ''},clear=True):
                setting = Settings.from_env()
            case.backend.settings = replace(case.backend.settings,
                ai_fallback_profile_file=setting.ai_fallback_profile_file,chat_engine='legacy')
            other = ModelRuntime(case.backend,directory/'usage.sqlite3',client=case.client)
            self.addAsyncCleanup(other.close)
            self.assertEqual(Path(other.fallback.path),path)
            selected=other.fallback.snapshot().profile
            self.assertEqual((selected.model,selected.api_key),(profile['model'],'synthetic-path-key'))

    async def test_exported_regression_receipt_leaves_chat_delivery_and_usage_databases_unchanged(self):
        from ournotes_bot.application.admin import Admin
        case = await self.fixture()
        plan, attempts = await case.prepare_native('/聊 离线诊断样本')
        case.event(plan,'intent')
        case.event(plan,'ack')
        self.assertEqual(len(attempts),1)
        owners = [case.backend.model_runtime.agent.store, case.backend.ledger, case.backend.model_runtime.usage]
        before = [list(owner.db.iterdump()) for owner in owners]
        export = Admin(case.backend).export(plan['request_id'])
        self.assertIn('request',export['data'])
        self.assertEqual([list(owner.db.iterdump()) for owner in owners],before)
        case.client.request.assert_awaited_once()

    async def test_invalid_legacy_approval_is_logged_and_cannot_create_authority(self):
        from ournotes_bot.domain.model_calls import ModelError
        case = await self.fixture(fixtures.ModelAdminTests)
        config, owner, services = case.approved_openai()
        services.path.unlink()
        data = json.loads(owner.path.read_bytes())
        data['vision']['max_image_tokens'] = 0
        owner.path.write_text(json.dumps(data),encoding='utf-8')
        before = owner.path.read_bytes()
        with self.assertLogs('ournotes_bot.application.model_admin',level='WARNING') as logs:
            self.assertEqual(case.admin.migrate_chat_authorities(),())
        self.assertIn('chat_capability_configuration', str(logs.output))
        self.assertEqual(owner.path.read_bytes(),before)
        self.assertEqual(case.admin.db.execute('SELECT count(*) FROM capability_authority').fetchone()[0],0)
        with self.assertRaisesRegex(ModelError,'chat_capability_configuration'):
            owner.vision(config.snapshot())
        case.client.request.assert_not_called()

    async def test_primary_proofs_do_not_approve_other_model_for_vision_web_or_group_services(self):
        case = await self.fixture(fixtures.ModelAdminTests)
        config, capabilities, services = case.approved_openai()
        current = config.snapshot()
        data = json.loads(services.path.read_bytes())
        data['groups']['g']['summary'] = dict(enabled=True,max_jobs_per_hour=4,max_cost_micro_per_hour=100000)
        services.path.write_text(json.dumps(data),encoding='utf-8')
        os.chmod(services.path,0o600)
        policy = services.policy(current,'g')
        self.assertTrue(policy.proactive.enabled and policy.summary.enabled)
        self.assertTrue(capabilities.proactive(current,'g'))
        self.assertIsNotNone(capabilities.vision(current))
        self.assertIsNotNone(capabilities.web(current))
        alternate = replace(current,profile=replace(current.profile,provider='deepseek',
            wire_profile='deepseek-chat-v1',config_version='fallback-synthetic'),fingerprint='d'*64)
        self.assertIsNone(capabilities.web(alternate))
        self.assertIsNone(capabilities.vision(alternate))
        self.assertFalse(capabilities.proactive(alternate,'g'))
        self.assertIsNone(services.policy(alternate,'g'))
        self.assertEqual(services.code,'chat_service_profile_mismatch')

    async def test_fourth_tool_request_for_native_web_preserves_both_final_positions(self):
        from ournotes_bot.application.chat_capabilities import WebCapability
        from ournotes_bot.domain.model_calls import ToolCall
        from unittest.mock import Mock
        case = await self.fixture(fixtures.ChatServiceIntegrationTests)
        case.snapshot = replace(case.snapshot,profile=replace(case.snapshot.profile,
            provider='openai',wire_profile='openai-responses-v1',max_input_tokens=65536,
            user_daily_limit=300000,group_daily_limit=300000))
        case.backend.model_runtime.capabilities.web=Mock(return_value=WebCapability(1,5,'fixture'))
        results=[case.result(calls=(ToolCall(str(i),'catalog_info','{"kind":"help","query":""}'),))
                 for i in range(3)]
        results.extend([case.result(calls=(ToolCall('fourth','web_search','{"query":"music news"}'),)),
                        case.result('{"participation":"reply","text":"","delay_seconds":null}'),
                        case.result('按已有结果回答')])
        case.client.request.side_effect=results
        value=case.observation('这项帮助怎么用')
        case.tick+=1.6
        plan, attempts, _ = await case.candidate(value)
        self.assertEqual(len(attempts),6)
        self.assertEqual(plan['parts'][0]['business_status'],'success')
        bodies=[call.args[1] for call in case.client.request.await_args_list]
        self.assertTrue(all(tool.get('type')!='web_search' for body in bodies for tool in body.get('tools',[])))
        self.assertNotIn('tools',bodies[-2])
        self.assertNotIn('tools',bodies[-1])
        self.assertEqual(case.backend.model_runtime.usage.db.execute('SELECT count(*) FROM attempt_actions').fetchone()[0],0)

    async def test_fallback_settles_weighted_cost_and_stops_next_group_request_at_rate_boundary(self):
        from fractions import Fraction
        case = await self.fixture(fixtures.ChatBudgetRoutingTests)
        runtime = case.configure()
        case.snapshot=replace(case.snapshot,profile=replace(case.snapshot.profile,group_rate_requests=1))
        case.backup=replace(case.backup,profile=replace(case.backup.profile,group_rate_requests=1))
        first, attempts = await case.prepare_native('/聊 第一条')
        self.assertEqual(len(attempts),1)
        row=runtime.usage.get(attempts[0])
        self.assertEqual(row['provider'],'deepseek')
        weighted=Fraction(row['charged'])
        self.assertGreater(weighted,0)
        self.assertEqual(runtime.usage.spent(row['day'],row['group_key'],group=True),weighted)
        self.assertEqual(runtime.usage.spent(row['day'],row['user_key']),weighted)
        self.assertEqual(runtime.usage.primary_spent(row['day']),0)
        case.event(first,'intent')
        case.event(first,'ack')
        case.current_user='other'
        second, attempts=await case.prepare_native('/聊 同群第二条',seq=2)
        self.assertEqual(attempts,[])
        self.assertEqual(second['parts'][0]['business_status'],'model_rate_limited')
        case.client.request.assert_awaited_once()

    async def test_fallback_rejects_other_currency_reference_rate_or_reused_version_before_model(self):
        for fault in ('currency','reference_rate','config_version'):
            with self.subTest(fault=fault):
                case=await self.fixture(fixtures.ChatBudgetRoutingTests)
                case.configure()
                case.snapshot=replace(case.snapshot,fingerprint='a'*64)
                if fault=='config_version':
                    profile=replace(case.backup.profile,config_version=case.snapshot.profile.config_version)
                else:
                    price=case.backup.profile.price
                    mismatch='CNY' if fault=='currency' else price.reference_rate+1
                    profile=replace(case.backup.profile,price=replace(price,**{fault:mismatch}))
                case.backup=replace(case.backup,profile=profile)
                plan, attempts=await case.prepare_native('/聊 测试备用约束')
                self.assertEqual(attempts,[])
                case.client.request.assert_not_awaited()
                self.assertEqual(plan['parts'][0]['business_status'],
                    'config_version_reused' if fault=='config_version' else 'reference_unit_mismatch')

    async def test_image_with_text_and_same_group_quoted_image_reach_actual_provider_body(self):
        import base64
        case=await self.fixture(fixtures.ChatImageIntegrationTests)
        bodies=case.capture_native_bodies()
        case.client.request.return_value=case.result('合成图的说明')
        first,_=await case.prepare_native('/聊 合成蓝色图片',seq=1)
        first_body=bodies[-1]
        case.event(first,'intent')
        case.event(first,'ack')
        case.attachments=[]
        case.current_user='u2'
        case.backend.reference_profiles=frozenset({'fixture'})
        case.reference=dict(message_id='native1',adapter_profile_version='fixture')
        second,_=await case.prepare_native('/聊 刚才图里有什么',seq=2)
        self.assertEqual(second['parts'][0]['business_status'],'success')
        for body in (first_body,bodies[-1]):
            items=[part for msg in body['input'] if isinstance(msg.get('content'),list) for part in msg['content']]
            [image]=[p for p in items if p['type']=='input_image']
            self.assertEqual(base64.b64decode(image['image_url'].split(',',1)[1]),case.image.data)
        self.assertIn('合成蓝色图片',str(first_body))
        case.client.request.assert_awaited()

    async def test_summary_only_considers_rows_when_time_model_slot_and_queue_allow(self):
        case = await self.fixture(fixtures.ChatServiceIntegrationTests)
        request = Request.parse(case.request('summary',1),'fixture','app',case.now)
        work = SimpleNamespace(request=request, model_attempts=0, model_snapshot=case.snapshot)
        for blocked in ('queue', 'deadline', 'calls', 'idle'):
            with self.subTest(blocked=blocked):
                deadline = time.monotonic() + (10 if blocked=='deadline' else 30)
                work.model_attempts = case.agent.budget.model_calls-1 if blocked=='calls' else 0
                queue = [object()] if blocked=='queue' else []
                with patch.object(case.backend.models,'queue',queue), patch.object(
                        case.agent.store,'recent',wraps=case.agent.store.recent) as recent:
                    await case.agent.maybe_summary(work, deadline)
                self.assertEqual(recent.call_count, int(blocked=='idle'))
                self.assertEqual(case.agent.store.summaries(request.scope), [])
                self.assertEqual(case.backend.model_runtime.usage.db.execute('SELECT count(*) FROM attempts').fetchone()[0],0)
        case.client.request.assert_not_awaited()

    async def test_named_chat_group_summary_and_explicit_probe_share_one_primary_cost_limit(self):
        from dataclasses import asdict
        from fractions import Fraction
        from ournotes_bot.application.model_config import ModelConfiguration
        from ournotes_bot.domain.model_calls import ModelError, ToolCall
        case = await self.fixture(fixtures.ChatServiceIntegrationTests)
        runtime = case.backend.model_runtime
        profile = asdict(replace(case.snapshot.profile,provider='openai',wire_profile='openai-responses-v1',
                                 reasoning_effort='low',config_version='primary-shared'))
        profile.pop('api_key')
        path = case.repo.cache_file.with_name('primary-shared.json')
        path.write_text(json.dumps(dict(schema='taki-model-config/3',instance_id='fixture',app_id='app',
            profile=profile,secret='fixture-only',groups={},bindings=[],
            group_admissions=[dict(conversation_id='g1',evidence_ref='fixture/group')])),encoding='utf-8')
        runtime.config = ModelConfiguration(path,'','fixture','app')
        runtime.admin.config = runtime.config
        case.snapshot = runtime.config.snapshot()
        case.policy=replace(case.policy,config_version=case.snapshot.profile.config_version,
                            fingerprint=case.snapshot.fingerprint)
        case.agent.services.policy.return_value=case.policy
        for index in range(12):
            raw=case.request('source'+str(index),index+1)
            raw['timestamp_ms']-=25000-index*1000
            request=Request.parse(raw,'fixture','app',case.now)
            work=SimpleNamespace(request=request,delivery='seed-'+str(index),model_snapshot=case.snapshot)
            msg=dict(message_id=request.message_id,speaker_id='u1',text='合成预算讨论'+str(index),
                     timestamp_ms=request.timestamp_ms,role='user',display_name='',reply_to=None)
            case.agent.store.begin(work,[dict(role='user',content=json.dumps(msg))])
            case.agent.store.event(work.delivery,'delivery','delivery',dict(status='success',allow_context=True,
                message_id='delivered'+str(index),text='合成确认回复'))

        caller=[]
        async def provider(profile,body,**kwargs):
            self.assertEqual(profile.provider,'openai')
            caller.append(profile.model)
            if len(caller)==1:
                return case.result(calls=(ToolCall('echo','capability_echo','{"marker":"taki-probe"}'),))
            if len(caller)==2:
                return case.result('合成主动提问回复')
            candidate=json.loads(body['input'][-1]['content'])
            return case.result(json.dumps(dict(source_key=candidate['source_key'],
                message_ids=candidate['message_ids'],summary='合成讨论已记录。')))
        case.client.request.side_effect=provider
        probe_id='c'*32
        probe=dict(operation_id=probe_id,guard=runtime.admin.settings()['guard'],
                   confirm='billable_capability_probe')
        runtime.admin.probe(probe)
        await runtime.admin.task
        self.assertEqual(runtime.admin.probe(probe)['capability']['state'],'succeeded')
        probe_row=runtime.usage.get(probe_id)
        probe_cost=Fraction(probe_row['cost'])
        self.assertGreater(probe_cost,0)
        self.assertEqual(runtime.usage.primary_spent(probe_row['day']),probe_cost)

        plan, attempts=await case.prepare_native('/聊 继续刚刚的讨论',seq=30)
        self.assertEqual(len(attempts),2)
        named,summary=[runtime.usage.get(a) for a in attempts]
        self.assertEqual(named['request_id'],plan['request_id'])
        self.assertTrue(summary['request_id'].startswith('chat-service/summary/'))
        self.assertEqual(len(case.agent.store.summaries(fixtures.Request_scope())),1)
        self.assertEqual(len(caller),3)
        total=sum(Fraction(row['cost']) for row in (probe_row,named,summary))
        self.assertGreater(total,probe_cost)
        self.assertEqual(runtime.usage.primary_spent(named['day']),total)
        runtime.usage.primary_daily_micro=total-1
        with self.assertRaisesRegex(ModelError,'primary_budget_exceeded'):
            runtime.usage.check_primary(named['day'],case.snapshot.profile,0)


class ChatBillingCompatibilityTests(unittest.TestCase):
    setUp = fixtures.WeightedUsageTests.setUp

    def test_late_token_settlement_preserves_paid_native_web_operation(self):
        from fractions import Fraction
        from ournotes_bot.domain.model_calls import ProviderAction
        profile = replace(self.profile,user_daily_limit=1000000)
        self.ledger.reserve('request','web','user',None,profile,300,action_budget=(('web_search',1,60000),))
        self.ledger.start('web',profile)
        self.ledger.settle('web',Usage(100,0,None,None,None,'partial'),actions=(ProviderAction('web_search',1),))
        self.assertEqual(Fraction(self.ledger.get('web')['cost']),60100)
        receipt = Usage(100,0,20,None,120,'known')
        self.assertTrue(self.ledger.settle('web',receipt))
        self.assertEqual(Fraction(self.ledger.get('web')['cost']),60140)
        self.assertFalse(self.ledger.settle('web',receipt))
        self.assertEqual(Fraction(self.ledger.get('web')['cost']),60140)


class ChatMemoryIsolationTests(unittest.TestCase):
    setUp = memory.ChatMemoryStoreTests.setUp
    message = memory.ChatMemoryStoreTests.message
    begin = memory.ChatMemoryStoreTests.begin
    delivered = memory.ChatMemoryStoreTests.delivered

    def test_restore_applies_deletion_before_unreadable_capability_is_consulted(self):
        import shutil
        from contextlib import closing
        from ournotes_bot.application.chat_recovery import ChatRecovery
        from ournotes_bot.application.chat_store import ChatStore
        self.begin('one',[self.message('deleted','合成待撤回原文')])
        self.begin('two',[self.message('kept','独立原文')])
        backup=self.path.with_name('old-store.sqlite3')
        with closing(sqlite3.connect(backup)) as target:
            self.store.db.backup(target)
        self.store.delete_messages(self.scope,['deleted'])
        self.store.close()
        shutil.copyfile(backup,self.path)
        self.store=ChatStore(self.path,'fixture\0app',clock=lambda:self.now[0])
        self.store.stage_final('other','0',self.scope,'待核候选',{},[
            dict(message_id='kept',timestamp_ms=int(self.now[0]*1000))],'kept',self.now[0]+60)
        recovery=ChatRecovery(SimpleNamespace(store=self.store,runtime=SimpleNamespace(
            backend=SimpleNamespace(ledger=SimpleNamespace(projection_rows=lambda _:[])))))
        def check_permission(*args,**kwargs):
            self.assertEqual([r['message_id'] for r in self.store.recent(self.scope)],['kept'])
            self.assertEqual(self.store.status(self.scope)['message_tombstones'],1)
            raise OSError('fixture temporary permission failure')
        with patch.object(recovery,'_valid',side_effect=check_permission) as permission:
            self.assertFalse(recovery.recover(scope=self.scope))
        permission.assert_called_once()
        self.assertIsNotNone(self.store.final_candidate('other','0'))

    def test_standalone_recall_and_maintenance_do_not_generate_a_summary_or_request_a_model(self):
        from ournotes_bot.application.model_runtime import ModelRuntime
        with patch.object(ModelRuntime,'attempt',side_effect=AssertionError('unexpected model')) as model:
            for i in range(12):
                self.begin('run'+str(i),[self.message('src'+str(i),'合成鼓手讨论'+str(i))])
                self.delivered('run'+str(i),'sent'+str(i),'合成鼓手回应'+str(i))
            before = [(m['message_id'],m['text']) for m in self.store.recent(self.scope)]
            self.assertEqual(len(before), 24)
            self.store.sweep()
            self.assertEqual(self.store.search(self.scope,'合成鼓手')['status'], 'ok')
            self.assertEqual(self.store.summaries(self.scope), [])
            self.assertEqual([(m['message_id'],m['text']) for m in self.store.recent(self.scope)], before)
            model.assert_not_called()
