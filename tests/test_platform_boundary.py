"""Core queries and rendering must work without importing the QQ integration."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


class PlatformBoundaryTests(unittest.TestCase):
    def test_query_composition_has_no_personal_runtime_import_or_digest_reads(self):
        probe = textwrap.dedent("""
            import asyncio
            import importlib.abc
            import os
            from pathlib import Path
            import sys
            import tempfile
            from types import SimpleNamespace
            from unittest.mock import patch
            class NoPersonal(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname.startswith(('ournotes_bot.application.chat_', 'ournotes_bot.sources.chat_')) or fullname in {
                        'ournotes_bot.application.personal_runtime','ournotes_bot.application.model_runtime',
                        'ournotes_bot.application.haneoka_link','ournotes_bot.application.haneoka_group_link',
                        'ournotes_bot.application.persona','ournotes_bot.application.story_service',
                        'ournotes_bot.application.knowledge_service','ournotes_bot.sources.knowledge_embeddings'}:
                        raise AssertionError('personal import: '+fullname)
            sys.meta_path.insert(0,NoPersonal())
            from ournotes_bot.config import Settings
            from ournotes_bot.application import backend_bootstrap as bootstrap
            captured=[]
            create=bootstrap.create_app
            def actual_app(backend,*args):
                captured.append(backend)
                return create(backend,*args)
            read=Path.read_bytes
            def query_digest(path):
                if path.name in {'model_runtime.py','chat_agent.py','personal_runtime.py','persona.py','haneoka_link.py',
                                  'haneoka_group_link.py'}:
                    raise AssertionError('personal digest read: '+path.name)
                return read(path)
            with tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                settings=Settings('','','https://fixture.invalid',root/'data/cache.json',6,
                                  ai_api_key='fixture-key',chat_engine='agent',update_notices=True)
                args=SimpleNamespace(port=8765,instance_id='fixture',app_id='app',state_dir=str(root/'state'))
                with patch.dict(os.environ,{'OURNOTES_BACKEND_TOKEN':'x'*32,'OURNOTES_RUNTIME_DATA_DIR':str(root/'data')}), \
                     patch.object(bootstrap,'create_app',side_effect=actual_app), patch.object(Path,'read_bytes',query_digest):
                    app=bootstrap.build_query_backend(args,settings)
                assert captured[0].model_runtime is None and captured[0].knowledge is None
                assert not any('/v1/chat/' in str(r.resource) for r in app.router.routes())
                asyncio.run(captured[0].close())
        """)
        env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]/'src'),
             'QQ_APP_ID':'','QQ_APP_SECRET':'','AI_API_KEY':''}
        result=subprocess.run([sys.executable,'-B','-c',probe],env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_core_works_without_qq_or_credentials(self):
        # A fresh interpreter prevents other tests' imports from hiding a dependency.
        probe = textwrap.dedent("""
            import importlib.abc
            import io
            from pathlib import Path
            import sys
            import tempfile
            from unittest.mock import patch

            class NoQQ(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname == 'botpy' or fullname.startswith('botpy.') or fullname in {
                        'ournotes_bot.qq', 'ournotes_bot.menu',
                        'ournotes_bot.platforms', 'ournotes_bot.platforms.qq',
                        'ournotes_bot.platforms.qq.qq', 'ournotes_bot.platforms.qq.menu', 'ournotes_bot.update_notice',
                    }:
                        raise AssertionError('Core imported QQ integration: ' + fullname)

            sys.meta_path.insert(0, NoQQ())

            def offline(event, args):
                if event in {'socket.connect', 'socket.getaddrinfo'}:
                    raise AssertionError('Boundary test must stay offline')

            sys.addaudithook(offline)
            from PIL import Image
            from ournotes_bot.ai_query import AIQueryParser
            from ournotes_bot.application.haneoka_link import HaneokaLink
            from ournotes_bot.application.haneoka_group_link import HaneokaGroupLink
            from ournotes_bot.sources.chart_data import score_name
            from ournotes_bot.commands import CommandResult, handle_command, resolve_command
            from ournotes_bot.config import Settings
            from ournotes_bot.data import Chart, Song, SongRepository
            from ournotes_bot.structured_query import QueryResult, QuerySpec, resolve_query
            from ournotes_bot.visuals import render_song_list
            from ournotes_bot.query.continuation import capture_context, execute_followup, Operation
            from ournotes_bot.query.field_query import parse_field_question
            from ournotes_bot.sources.cutoff_history import CutoffHistory
            from ournotes_bot.sources.cutoff_sampler import HistorySampler
            from ournotes_bot.application.knowledge_service import KnowledgeService
            from ournotes_bot.sources.knowledge_embeddings import LocalBgeEncoder
            from ournotes_bot.domain.knowledge import KnowledgeScope
            from ournotes_bot.rendering.cutoff_trends import segments

            with tempfile.TemporaryDirectory() as folder:
                knowledge = KnowledgeService(Path(folder)/'knowledge', Path(folder)/'knowledge.sqlite3', LocalBgeEncoder(None))
                try:
                    assert knowledge.refresh()['code'] == 'empty'
                    assert knowledge.retrieve('资料', KnowledgeScope(), knowledge.approved_set_revision).message == '尚无已审核资料。'
                    assert 'onnxruntime' not in sys.modules and 'tokenizers' not in sys.modules
                finally:
                    knowledge.close()
                repo = SongRepository('https://bdon.yatta.moe', Path(folder) / 'cache.json')
                song = Song(100001, '迷星叫', ('迷星叫',), 'MyGO!!!!!', '', '', '', '', '',
                            (Chart('EXPERT', 25, 25.0, 768, '0001/0001_03'),))
                repo.songs = [song]
                direct = resolve_command('/查曲 迷星叫', repo)
                assert isinstance(direct, CommandResult)
                assert list(direct.songs) == [song]
                context = capture_context(direct, repo)
                detail, _ = execute_followup(context, Operation('select', 1), repo)
                assert detail.chart[0].id == song.id
                short = resolve_query(parse_field_question('迷星叫 EX Note', repo), repo)
                assert '768 Notes' in short.short_text
                assert HistorySampler(repo.event_cutoffs).task is None
                assert '迷星叫' in handle_command('/查曲 迷星叫', repo, resolved=direct)
                result = resolve_query(QuerySpec(intent='song', difficulty='EXPERT',
                                                 comparison='>=', level=25), repo)
                assert isinstance(result, QueryResult)
                assert list(result.songs) == [song]
                empty = resolve_query(QuerySpec(intent='song', comparison='>=', level=99), repo)
                assert not empty.songs
                parser = AIQueryParser(Settings('', '', repo.data_base, repo.cache_file, 6))
                with patch.object(parser, '_request', side_effect=AssertionError('Unexpected model call')) as request:
                    answer, plan = parser.answer_with_plan('/问 MyGO的歌有哪些', repo)
                    assert '迷星叫' in answer
                    assert isinstance(plan, QueryResult)
                    assert list(plan.songs) == [song]
                    request.assert_not_called()
                assert score_name(song, song.charts[0]) == '0001/0001_03'
                with patch('ournotes_bot.visuals._asset', return_value=None):
                    picture = render_song_list(list(result.songs), 'MyGO!!!!!')
                with Image.open(io.BytesIO(picture)) as rendered:
                    rendered.verify()
        """)
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, PYTHONPATH=str(root / "src"),
                   QQ_APP_ID="", QQ_APP_SECRET="", AI_API_KEY="")
        result = subprocess.run([sys.executable, "-B", "-c", probe], cwd=root,
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class _HaneokaRequests(unittest.IsolatedAsyncioTestCase):
    def request(self, user='owner', *, kind='c2c', app='app', body='/确认', room='room', instance='test'):
        from ournotes_bot.application.backend_protocol import CAPABILITY, PROTOCOL, Request, digest

        self.seq += 1
        conversation = user if kind == 'c2c' else room
        msg = f'm{self.seq}'
        return Request.parse(dict(
            request_id=digest([instance, app, 'qq', kind, conversation, user, msg]),
            protocol=PROTOCOL, instance_id=instance, app_id=app, platform='qq', kind=kind,
            user_id=user, conversation_id=conversation, message_id=msg, timestamp_ms=self.now,
            body=body, capability=CAPABILITY, gateway_epoch='epoch', ingress_seq=self.seq,
            trigger='command', reference=None, interaction=None,
            policy=dict(natural_query='off', epoch='fixture', global_revision=0, group_revision=0),
        ), instance, app, self.now)


class PrivateHaneokaBoundaryTests(_HaneokaRequests):
    """Synthetic device approvals only, through the existing private request contract."""

    def setUp(self):
        from unittest.mock import AsyncMock, create_autospec
        from ournotes_bot.application.haneoka_link import HaneokaLink, SummarySource

        self.now = 1_800_000_000_000
        self.seq = 0
        self.owner = self.request(body='/发起')
        self.source = create_autospec(SummarySource, instance=True, spec_set=True)
        self.source.active.return_value = self.source.revoke.return_value = True
        self.link = HaneokaLink(self.owner.context_id, self.source, now_ms=lambda: self.now)
        self.deliver = AsyncMock()

    def select(self, mode):
        from uuid import uuid4
        from ournotes_bot.application.haneoka_link import Grant, Mode

        ticket = self.link.begin(self.owner, mode)
        expiry = ticket.expires_at_ms if mode is Mode.ONCE else self.now + 86_400_000
        grant = Grant(uuid4(), uuid4(), 'jp', mode, expiry)
        self.link.select(ticket.id, grant)
        self.source.read.return_value = dict(
            grant_id=grant.id, game_ref=grant.game_ref, region='jp', level=42, rating=0)
        return ticket, grant

    async def test_only_original_private_owner_can_confirm_read_check_or_remove(self):
        from dataclasses import replace
        from ournotes_bot.application.haneoka_link import LinkError, Mode, State

        ticket, grant = self.select(Mode.ONCE)
        for other in (self.request('guest'), self.request(kind='group'), self.request(app='other'),
                      replace(self.request(), trigger='ask'), replace(self.request(), quoted_text='quote')):
            with self.assertRaisesRegex(LinkError, 'private_only'):
                self.link.begin(other, Mode.ONCE)
            for operation in (self.link.status(other), self.link.confirm(other, ticket.id),
                              self.link.query(other, self.deliver), self.link.unlink(other)):
                with self.assertRaisesRegex(LinkError, 'private_only'):
                    await operation
        self.assertEqual(self.source.mock_calls, [])
        self.assertEqual(await self.link.status(self.request()), State.CONFIRM)
        with self.assertRaisesRegex(LinkError, 'invalid_pairing'):
            await self.link.confirm(self.owner, ticket.id)
        self.assertEqual(await self.link.confirm(self.request(), ticket.id), State.ONCE)
        with self.assertRaisesRegex(LinkError, 'invalid_pairing'):
            await self.link.confirm(self.request(), ticket.id)
        await self.link.query(self.request(), self.deliver)
        self.source.read.assert_awaited_once_with(grant)
        self.deliver.assert_awaited_once()
        summary, = self.deliver.await_args.args
        self.assertEqual(summary.text(), '日服 · 等级 42 · Rating 0\n资料更新 未同步')
        self.assertEqual(await self.link.status(self.request()), State.EMPTY)
        with self.assertRaisesRegex(LinkError, 'not_ready'):
            await self.link.query(self.request(), self.deliver)

    async def test_selection_cannot_upgrade_or_replace_one_game(self):
        from dataclasses import replace
        from uuid import uuid4
        from ournotes_bot.application.haneoka_link import Grant, LinkError, Mode, State

        ticket = self.link.begin(self.owner, Mode.ONCE)
        self.assertEqual(await self.link.status(self.request()), State.WAITING)
        grant = Grant(uuid4(), uuid4(), 'jp', Mode.ONCE, ticket.expires_at_ms)
        for mismatch in (replace(grant, mode=Mode.REMEMBER), replace(grant, region='intl'),
                         replace(grant, expires_at_ms=ticket.expires_at_ms + 1)):
            with self.assertRaisesRegex(LinkError, 'invalid_grant'):
                self.link.select(ticket.id, mismatch)
        self.link.select(ticket.id, grant)
        with self.assertRaisesRegex(LinkError, 'invalid_pairing'):
            self.link.select(ticket.id, replace(grant, game_ref=uuid4()))
        with self.assertRaisesRegex(LinkError, 'not_ready'):
            await self.link.query(self.request(), self.deliver)
        self.now += 300_000
        with self.assertRaisesRegex(LinkError, 'invalid_pairing'):
            await self.link.confirm(self.request(), ticket.id)
        self.assertEqual(await self.link.status(self.request()), State.EMPTY)
        self.source.read.assert_not_awaited()

    async def test_remember_requires_fresh_check_and_rejects_same_region_switch(self):
        from uuid import uuid4
        from ournotes_bot.application.haneoka_link import LinkError, Mode, State

        ticket, grant = self.select(Mode.REMEMBER)
        self.assertEqual(await self.link.confirm(self.request(), ticket.id), State.LINKED)
        self.source.active.assert_awaited_once_with(grant, pairing_id=ticket.id)
        self.now += 300_000
        self.assertEqual(await self.link.status(self.request()), State.LINKED)
        self.source.active.assert_awaited_with(grant, pairing_id=None)
        original = self.source.read.return_value
        for invalid in (dict(game_ref=uuid4()), dict(grant_id=uuid4()), dict(region='tw'),
                        dict(uid='unrequested'), dict(level=True), dict(rating=float('nan')),
                        dict(updated_at_ms='unknown')):
            self.source.read.return_value = {**original, **invalid}
            with self.assertRaisesRegex(LinkError, 'wrong_selection|invalid_summary'):
                await self.link.query(self.request(), self.deliver)
        self.deliver.assert_not_awaited()
        self.source.read.return_value = original
        await self.link.query(self.request(), self.deliver)
        self.assertEqual(await self.link.status(self.request()), State.LINKED)
        self.source.active.side_effect = [True, False]
        with self.assertRaisesRegex(LinkError, 'inactive'):
            await self.link.query(self.request(), self.deliver)
        self.deliver.assert_awaited_once()
        self.assertEqual(await self.link.status(self.request()), State.EMPTY)

    async def test_unlink_stops_inflight_read_before_remote_ack_and_retries_only_revoke(self):
        import asyncio
        from ournotes_bot.application.haneoka_link import LinkError, Mode, State

        ticket, grant = self.select(Mode.REMEMBER)
        await self.link.confirm(self.request(), ticket.id)
        started, resume = asyncio.Event(), asyncio.Event()

        async def read(selection):
            started.set()
            await resume.wait()
            return self.source.read.return_value

        self.source.read.side_effect = read
        task = asyncio.create_task(self.link.query(self.request(), self.deliver))
        await asyncio.wait_for(started.wait(), 2)
        with self.assertRaisesRegex(LinkError, 'not_ready'):
            await self.link.query(self.request(), self.deliver)
        self.source.revoke.side_effect = [TimeoutError('private detail'), True]
        self.assertEqual(await self.link.unlink(self.request()), State.REVOKING)
        self.assertEqual(await self.link.status(self.request()), State.REVOKING)
        with self.assertRaisesRegex(LinkError, 'not_ready'):
            await self.link.query(self.request(), self.deliver)
        resume.set()
        with self.assertRaisesRegex(LinkError, 'inactive'):
            await task
        self.deliver.assert_not_awaited()
        self.assertEqual(await self.link.unlink(self.request()), State.EMPTY)
        self.assertEqual([c.args for c in self.source.revoke.await_args_list], [(grant.id,), (grant.id,)])
        self.source.read.assert_awaited_once_with(grant)

    async def test_old_read_cannot_deliver_or_remove_a_new_link(self):
        from ournotes_bot.application.haneoka_link import LinkError, Mode, State

        ticket, _ = self.select(Mode.ONCE)
        await self.link.confirm(self.request(), ticket.id)

        async def switch_during_read(grant):
            old = self.source.read.return_value
            await self.link.unlink(self.request())
            new, _ = self.select(Mode.REMEMBER)
            await self.link.confirm(self.request(), new.id)
            return old

        self.source.read.side_effect = switch_during_read
        with self.assertRaisesRegex(LinkError, 'inactive'):
            await self.link.query(self.request(), self.deliver)
        self.deliver.assert_not_awaited()
        self.assertEqual(await self.link.status(self.request()), State.LINKED)

    async def test_expiry_or_unconfirmed_access_suppresses_delivery(self):
        from ournotes_bot.application.haneoka_link import LinkError, Mode, State

        ticket, grant = self.select(Mode.REMEMBER)
        await self.link.confirm(self.request(), ticket.id)
        self.source.active.side_effect = [True, TimeoutError('private detail')]
        with self.assertRaisesRegex(LinkError, '^source_unavailable$'):
            await self.link.query(self.request(), self.deliver)

        async def expire(selection):
            self.now = grant.expires_at_ms
            return self.source.read.return_value

        self.source.active.side_effect = None
        self.source.read.side_effect = expire
        with self.assertRaisesRegex(LinkError, 'inactive'):
            await self.link.query(self.request(), self.deliver)
        self.deliver.assert_not_awaited()
        self.assertEqual(await self.link.status(self.request()), State.EMPTY)

    async def test_once_cannot_be_retried_even_when_delivery_is_uncertain(self):
        from ournotes_bot.application.haneoka_link import LinkError, Mode

        ticket, _ = self.select(Mode.ONCE)
        await self.link.confirm(self.request(), ticket.id)
        self.deliver.side_effect = TimeoutError('private detail')
        with self.assertRaisesRegex(LinkError, '^delivery_unknown$'):
            await self.link.query(self.request(), self.deliver)
        with self.assertRaisesRegex(LinkError, 'not_ready'):
            await self.link.query(self.request(), self.deliver)
        self.deliver.assert_awaited_once()


class GroupHaneokaBoundaryTests(_HaneokaRequests):
    def setUp(self):
        from unittest.mock import create_autospec
        from ournotes_bot.application.haneoka_group_link import ApprovalSource, HaneokaGroupLink

        self.now = 1_800_000_000_000
        self.seq = 0
        self.owner = self.request(kind='group', body='/关联')
        self.source = create_autospec(ApprovalSource, instance=True, spec_set=True)
        self.source.active.return_value = True
        self.link = HaneokaGroupLink(self.owner.context_id, self.source, now_ms=lambda: self.now)
        self.invite = self.link.begin(self.owner)
        self.ticket = self.link.resolve(self.invite.reference)

    def offer(self):
        from uuid import uuid4
        from ournotes_bot.application.haneoka_group_link import GroupApproval

        grant = GroupApproval(uuid4(), self.now + 86_400_000)
        return grant, self.link.offer(self.ticket.id, grant)

    def confirmation(self, receipt, **identity):
        return self.request(kind='group', body=f'/确认关联 {receipt}', **identity)

    async def test_first_or_last_visitor_cannot_capture_the_middle_selection(self):
        from dataclasses import asdict
        from ournotes_bot.application.haneoka_link import LinkError, State

        self.assertEqual(set(asdict(self.invite)), {'request_id', 'reference', 'expires_at_ms'})
        self.assertRegex(self.invite.reference, r'^R[0-9A-F]{12}$')
        self.assertEqual(self.invite.request_id, self.owner.request_id)
        self.assertEqual(self.link.begin(self.owner), self.invite)
        first, a = self.offer()
        self.assertEqual(self.ticket, self.link.resolve(self.invite.reference))
        chosen, b = self.offer()
        last, c = self.offer()
        self.assertEqual(len({a, b, c}), 3)
        self.assertEqual(set(asdict(chosen)), {'id', 'expires_at_ms'})
        self.assertRegex(b, r'^H[0-9A-F]{12}$')
        self.assertEqual(self.link.offer(self.ticket.id, chosen), b)
        self.assertEqual(self.link.status(chosen.id), State.CONFIRM)
        self.assertEqual(self.source.mock_calls, [])
        reply = await self.link.confirm(self.confirmation(b))
        self.assertEqual(reply, '请到 Haneoka 的「应用授权」查看处理结果。')
        for receipt in (a, b, c):
            self.assertEqual(await self.link.confirm(self.confirmation(receipt)), reply)
        self.source.active.assert_awaited_once_with(chosen, pairing_id=self.ticket.id)
        with self.assertRaisesRegex(LinkError, 'invalid_pairing'):
            self.link.resolve(self.invite.reference)
        self.now = self.ticket.expires_at_ms
        self.assertEqual(self.link.status(first.id), State.EMPTY)
        self.assertEqual(self.link.status(last.id), State.EMPTY)
        self.link.withdrawn(first.id)
        self.assertEqual(self.link.status(chosen.id), State.LINKED)
        with self.assertRaisesRegex(LinkError, 'already_pending_or_linked'):
            self.link.begin(self.request(kind='group', body='/关联'))
        self.link.withdrawn(chosen.id)
        self.assertEqual(self.link.status(chosen.id), State.EMPTY)

    async def test_copied_receipt_in_other_scopes_cannot_consume_it(self):
        from dataclasses import replace
        from ournotes_bot.application.haneoka_link import LinkError, State

        chosen, receipt = self.offer()
        valid = self.confirmation(receipt)
        for invalid in (self.confirmation(receipt, user='guest'), self.confirmation(receipt, room='other'),
                        self.confirmation(receipt, instance='other'), self.confirmation(receipt, app='other'),
                        self.request(body=valid.body), replace(valid, quoted_text='quote'),
                        replace(valid, attachments=('image',)), replace(valid, trigger='observation'),
                        replace(valid, interaction={}), replace(valid, reference={}),
                        replace(valid, request_id=self.owner.request_id)):
            self.assertEqual(await self.link.confirm(invalid), self.link.reply)
        for body in ('/确认关联', valid.body + ' 多余', '转发 ' + valid.body, '/关联', '/确认关联 ' + self.invite.reference):
            self.assertEqual(await self.link.confirm(replace(valid, body=body)), self.link.reply)
        with self.assertRaisesRegex(LinkError, 'group_owner_only'):
            self.link.begin(self.request(user='guest', kind='group', body='/关联'))
        self.assertEqual(self.source.mock_calls, [])
        self.assertEqual(self.link.status(chosen.id), State.CONFIRM)
        self.assertEqual(await self.link.confirm(valid), self.link.reply)
        self.assertEqual(self.link.status(chosen.id), State.LINKED)
        self.now = chosen.expires_at_ms
        self.assertEqual(self.link.status(chosen.id), State.EMPTY)

    async def test_wrong_changed_expired_or_unverified_approvals_never_link(self):
        from dataclasses import replace
        from uuid import uuid4
        from ournotes_bot.application.haneoka_link import Grant, LinkError, Mode, State

        grant, receipt = self.offer()
        private = Grant(uuid4(), uuid4(), 'jp', Mode.REMEMBER, grant.expires_at_ms)
        for mismatch in (private, replace(grant, id='account-name'), replace(grant, expires_at_ms=self.now),
                         replace(grant, expires_at_ms=grant.expires_at_ms + 1)):
            with self.assertRaisesRegex(LinkError, 'invalid_grant'):
                self.link.offer(self.ticket.id, mismatch)
        with self.assertRaisesRegex(LinkError, 'invalid_pairing'):
            self.link.offer(uuid4(), grant)
        self.source.active.side_effect = [TimeoutError(), None, False]
        for expected in (State.CONFIRM, State.CONFIRM, State.EMPTY):
            self.assertEqual(await self.link.confirm(self.confirmation(receipt)), self.link.reply)
            self.assertEqual(self.link.status(grant.id), expected)
        other, second = self.offer()
        self.now = self.invite.expires_at_ms
        self.assertEqual(await self.link.confirm(self.confirmation(second)), self.link.reply)
        self.assertEqual(self.link.status(other.id), State.EMPTY)
        self.assertEqual(self.source.active.await_count, 3)

    async def test_concurrent_confirmation_withdrawal_and_expiry(self):
        import asyncio
        from ournotes_bot.application.haneoka_link import State

        chosen, receipt = self.offer()
        other, second = self.offer()
        started, finish = asyncio.Event(), asyncio.Event()

        async def paused(grant, *, pairing_id):
            started.set()
            await finish.wait()
            return True

        self.source.active.side_effect = paused
        task = asyncio.create_task(self.link.confirm(self.confirmation(receipt)))
        await asyncio.wait_for(started.wait(), 2)
        self.assertEqual(await self.link.confirm(self.confirmation(second)), self.link.reply)
        self.source.active.assert_awaited_once()
        self.link.withdrawn(chosen.id)
        finish.set()
        self.assertEqual(await task, self.link.reply)
        self.assertEqual(self.link.status(chosen.id), State.EMPTY)
        self.assertEqual(self.link.status(other.id), State.CONFIRM)

        async def expire(grant, *, pairing_id):
            self.now = self.ticket.expires_at_ms
            return True

        self.source.active.side_effect = expire
        self.assertEqual(await self.link.confirm(self.confirmation(second)), self.link.reply)
        self.assertEqual(self.link.status(other.id), State.EMPTY)


class KnowledgeAuthorityTests(unittest.TestCase):
    """Synthetic content stays in TemporaryDirectory, never knowledge/on."""

    def setUp(self):
        import tempfile
        from ournotes_bot.application.knowledge_service import KnowledgeService
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        class FixtureEncoder:
            identity, dimensions, fail = 'isolated-ci-vector/1', 2, False
            def encode(self, texts, *, query=False):
                if self.fail and not query:
                    raise RuntimeError('isolated build failure')
                return tuple((1., 0.) for _ in texts)
        self.encoder = FixtureEncoder()
        self.service = KnowledgeService(self.root/'content', self.root/'state.sqlite3', self.encoder)

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def write_fixture(self, number=1, *, server='jp', version=None, text='隔离测试内容，不代表任何游戏事实。',
                      doc_id='ci-fixture', valid_to=None, root=None):
        import json
        from ournotes_bot.sources.knowledge_files import parse_document
        from ournotes_bot.application.knowledge_service import atomic_text
        meta = dict(schema='taki-knowledge/1', id=doc_id, title='工程测试', keywords=['工程测试'], aliases=[],
            game='bang-dream-our-notes', servers=list(server) if isinstance(server,tuple) else [server], applicability=dict(mode='current', game_version=version,
            valid_from='2026-01-01' if valid_to else None, valid_to=valid_to, scope_note='仅隔离工程测试'), sources=[dict(source_id='fixture',
            kind='fixture', uri='fixture://local-only', locator='isolated-ci', accessed_at='2026-10-23')],
            evidence_type='reviewed_analysis', review_status='approved', reviewed_by='ISOLATED-FIXTURE',
            reviewed_at='2026-10-23', limitations=['合成测试，非正式百科'])
        content = '---\n'+json.dumps(meta, ensure_ascii=False)+'\n---\n'+text+'\n'
        doc = parse_document(content)
        approvals = dict(schema='taki-knowledge-approvals/1', revision=number, revoked=[], approved=[dict(
            id=doc.id, content_sha256=doc.content_sha256, approval_revision=number, approved_by=doc.reviewed_by,
            approved_at=doc.reviewed_at, confirmation_ref=f'fixture://isolated/{number}')])
        root = root or self.service.root
        atomic_text(root/(doc_id+'.md'), content)
        atomic_text(root/'approvals.json', json.dumps(approvals))
        return content, approvals

    def retrieve(self, **scope):
        from ournotes_bot.domain.knowledge import KnowledgeScope
        return self.service.retrieve('工程测试', KnowledgeScope(**scope), self.service.approved_set_revision)

    @unittest.skipUnless(os.getenv('OURNOTES_KNOWLEDGE_NATIVE_LIBRARY'), 'native scanner not configured')
    def test_native_reuses_parse_only_after_reading_live_bytes(self):
        from unittest.mock import patch
        from ournotes_bot.application import knowledge_service
        self.write_fixture()
        self.assertEqual(self.service.refresh()['code'], 'ready')
        native = self.service.native_scan
        self.assertIsNotNone(native)
        original = knowledge_service.scan_directory
        with patch.object(knowledge_service, 'scan_directory', wraps=original) as scan:
            lease = self.retrieve().lease
            self.assertTrue(lease.chunks)
            scan.assert_not_called()
            path = self.service.root / 'ci-fixture.md'
            before = path.read_bytes()
            stat = path.stat()
            updated = before.replace('隔离'.encode(), '替代'.encode(), 1)
            self.assertNotEqual(updated, before)
            self.assertEqual(len(updated), len(before))
            path.write_bytes(updated)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.assertFalse(self.service.valid(lease))
            scan.assert_called()
            path.write_bytes(before)
            self.assertFalse(self.service.valid(lease))

    def test_retention_proof_rechecks_authority_without_copying_evidence_text(self):
        import json
        self.write_fixture(text='仅用于哈希恢复测试的合成正文。')
        self.service.refresh()
        lease=self.retrieve().lease
        self.assertTrue(lease.chunks)
        proof=self.service.retention_proof((lease,))
        self.assertNotIn('合成正文',json.dumps(proof,ensure_ascii=False))
        self.assertTrue(self.service.validate_retention(proof))
        forged=json.loads(json.dumps(proof));forged[0]['chunks'][0]['digest']='0'*64
        self.assertFalse(self.service.validate_retention(forged))
        self.write_fixture(2,text='替换后的合成正文。')
        self.assertFalse(self.service.validate_retention(proof))

    def test_one_boundary_observes_once_and_splits_each_referenced_document_once(self):
        import time
        from types import SimpleNamespace
        from unittest.mock import patch
        from ournotes_bot.application import knowledge_service as ks
        from ournotes_bot.application.backend import Backend
        from ournotes_bot.domain.knowledge import EvidenceLease, KnowledgeScope
        from ournotes_bot.query.continuation import ContextKey, ContextStore
        self.write_fixture(text='## 工程测试\n'+'隔离测试内容。'*300)
        self.service.refresh()
        chunks=tuple(row.chunk for row in self.service.index[:6])
        self.assertEqual(len(chunks),6)
        lease=EvidenceLease(self.service.approved_set_revision,KnowledgeScope(),chunks)
        backend=object.__new__(Backend)
        backend.recovery_revoked=False
        backend.model_runtime=None
        backend.knowledge=self.service;backend.runtime='runtime';backend.clock=lambda:10
        backend.ledger=SimpleNamespace(active=lambda epoch:True)
        backend.contexts=ContextStore(clock=lambda:10)
        ticket=backend.contexts.begin(ContextKey('qq','group','fixture','topic'))
        row=dict(delivery='delivery',status='prepared',epoch='epoch',runtime='runtime',expires=20)
        for count in (1,5):
            work=SimpleNamespace(active=True,hint=False,chat=False,lease=ticket,story_versions=(),proactive=None,
                hermes_send_deadline=None,catalog_version=None,prepared=[
                SimpleNamespace(evidence=(lease,lease),evidence_deadline=None) for _ in range(count)])
            backend.works={'delivery':work}
            with patch.object(self.service,'observe',wraps=self.service.observe) as observe, \
                    patch.object(ks,'split_document',wraps=ks.split_document) as split:
                self.assertTrue(backend.live(row,'epoch'))
                self.assertEqual(observe.call_count,1)
                self.assertEqual(split.call_count,1)
            work.prepared[-1].evidence_deadline=time.monotonic()-1
            self.assertFalse(backend.live(row,'epoch'))
        work.prepared=[SimpleNamespace(evidence=(lease,),evidence_deadline=20)]
        now=[10]
        original=self.service.observe
        def observed_after_deadline():
            result=original();now[0]=21;return result
        with patch.object(self.service,'observe',side_effect=observed_after_deadline), \
                patch('ournotes_bot.application.backend.time.monotonic',side_effect=lambda:now[0]):
            self.assertFalse(backend.live(row,'epoch'))
        work.prepared=[SimpleNamespace(evidence=(),evidence_deadline=None)]
        with patch.object(self.service,'observe',wraps=self.service.observe) as observe:
            self.assertTrue(backend.live(row,'epoch'));observe.assert_not_called()
        # A later checkpoint must reobserve even in the same HTTP event.
        (self.service.root/'ci-fixture.md').unlink()
        self.assertFalse(backend.valid_evidence((lease,)))

    def test_batch_compares_complete_members_and_all_scopes(self):
        from dataclasses import replace
        from ournotes_bot.domain.knowledge import KnowledgeScope
        self.write_fixture();self.service.refresh();lease=self.retrieve().lease
        chunk=lease.chunks[0]
        changes=dict(text=chunk.text+'changed',chunk_sha256='0'*64,chunk_id='not-a-member',
                     source_refs=(),applicability=replace(chunk.applicability,scope_note='changed'),
                     evidence_type='changed',limitations=(),servers=('intl',),
                     content_sha256='0'*64,approval_revision=999)
        for key,value in changes.items():
            with self.subTest(field=key):
                forged=replace(lease,chunks=(replace(chunk,**{key:value}),))
                self.assertFalse(self.service.validate_current((lease,forged)))
                self.assertFalse(self.service.validate_current((forged,)))
        self.assertFalse(self.service.validate_current((lease,replace(lease,scope=KnowledgeScope(server='common')))))
        self.assertTrue(self.service.validate_current((lease,replace(lease,approved_set_revision='older-unrelated-set'))))

    def test_empty_collection_and_empty_lease_have_different_authority_requirements(self):
        from unittest.mock import patch
        from ournotes_bot.domain.knowledge import EvidenceLease,KnowledgeScope
        self.service.close()
        with patch.object(self.service,'observe',wraps=self.service.observe) as observe:
            self.assertTrue(self.service.validate_current(()));observe.assert_not_called()
            self.assertFalse(self.service.validate_current((EvidenceLease('',KnowledgeScope(),()),)))
            self.assertEqual(observe.call_count,1)
        self.assertFalse(self.service.valid(None))

    def test_batch_rechecks_utc_date_but_keeps_explicit_historical_scope(self):
        from dataclasses import replace
        from datetime import datetime,timezone
        from ournotes_bot.domain.knowledge import KnowledgeScope
        self.service.clock=lambda:datetime(2026,10,27,23,59,tzinfo=timezone.utc).timestamp()
        self.write_fixture(valid_to='2026-10-27');self.service.refresh();lease=self.retrieve().lease
        self.assertTrue(self.service.validate_current((lease,)))
        self.service.clock=lambda:datetime(2026,10,28,tzinfo=timezone.utc).timestamp()
        self.assertFalse(self.service.validate_current((lease,)))
        self.assertTrue(self.service.validate_current((replace(lease,scope=KnowledgeScope(date='2026-10-27')),)))

    def test_unrelated_publication_and_failed_index_do_not_revoke_members(self):
        import json
        from unittest.mock import patch
        from ournotes_bot.application.knowledge_service import atomic_text
        from ournotes_bot.query import knowledge_retrieval
        _,first=self.write_fixture(text='隔离内容。'*200);self.service.refresh();lease=self.retrieve().lease
        cached = self.service.db.execute('SELECT * FROM vectors').fetchall()
        cached_revision = self.service.index_revision
        _,second=self.write_fixture(2,doc_id='other-fixture')
        second['approved']+=first['approved']
        atomic_text(self.service.root/'approvals.json',json.dumps(second))
        self.service.observe()
        with patch.object(knowledge_retrieval,'MAX_CHUNKS',1):
            self.service.rebuild()
            self.assertEqual(self.service.index_error,'knowledge_chunk_limit')
            self.assertEqual(self.service.status()['code'], 'index_pending')
            self.assertTrue(self.service.validate_current((lease,)))
        self.encoder.fail=True;self.service.rebuild()
        self.assertEqual(self.service.index_error, 'knowledge_index_build_failed')
        self.assertEqual(self.service.status()['index_mode'], 'lexical')
        self.assertEqual(self.service.db.execute('SELECT * FROM vectors').fetchall(), cached)
        self.assertEqual(self.service.db.execute('SELECT revision FROM index_state').fetchone(), (cached_revision,))
        self.assertTrue(self.service.validate_current((lease,)))

    def test_cold_lexical_index_keeps_adjacent_exception_and_recovers_hybrid(self):
        from unittest.mock import patch
        from ournotes_bot.domain.knowledge import KnowledgeScope
        from ournotes_bot.sources.knowledge_embeddings import LocalBgeEncoder

        self.write_fixture(text='## 测试兑换\n'+'背景。'*115+'\n'
                           +'累计达到 200 抽可兑换。'+'补充。'*112+'\n仅限当期卡池。')
        self.service.encoder = LocalBgeEncoder(None)
        status = self.service.refresh()
        self.assertEqual((status['code'], status['index_mode']), ('ready', 'lexical'))
        self.assertEqual(status['index_error'], 'semantic_model_not_configured')
        for table in ('vectors', 'index_state'):
            self.assertIsNone(self.service.db.execute(f'SELECT 1 FROM {table}').fetchone())
        revision = status['approved_set_revision']
        scope = KnowledgeScope()
        with patch.object(self.service.encoder, 'encode', side_effect=AssertionError) as encode:
            lexical = self.service.retrieve('兑换 200', scope, revision, limit=3, prioritize_adjacent=True)
            encode.assert_not_called()
        self.assertEqual((lexical.code, lexical.mode), ('ok', 'lexical'))
        self.assertEqual(len(lexical.lease.chunks), 3)
        self.assertIn('200 抽', lexical.lease.chunks[0].text)
        self.assertIn('仅限当期卡池', lexical.lease.chunks[-1].text)
        self.assertLessEqual(len(self.service.prepare_evidence(lexical.lease)), 6000)

        self.service.encoder = self.encoder
        status = self.service.refresh()
        self.assertEqual((status['code'], status['index_mode']), ('ready', 'hybrid'))
        self.assertEqual(status['approved_set_revision'], revision)
        self.assertIsNone(status['index_error'])
        self.assertTrue(self.service.valid(lexical.lease))
        hybrid = self.service.retrieve('兑换 200', scope, revision, limit=3, prioritize_adjacent=True)
        self.assertEqual((hybrid.code, hybrid.mode), ('ok', 'hybrid'))
        self.assertEqual(hybrid.lease.chunks, lexical.lease.chunks)

    def test_query_vector_failure_keeps_scope_budget_and_authority_checks(self):
        from unittest.mock import patch
        from ournotes_bot.domain.knowledge import KnowledgeError, KnowledgeScope
        from ournotes_bot.sources.knowledge_files import scan_directory

        self.write_fixture(text='## 参与\n入场方式。\n## 测试规则\n测试兑换限制。')
        self.service.refresh()
        revision = self.service.approved_set_revision
        scope = KnowledgeScope()
        with patch.object(self.encoder, 'encode', side_effect=RuntimeError('isolated query failure')):
            fallback = self.service.retrieve('兑换限制', scope, revision, limit=2, focus_query='入场方式')
            self.assertEqual((fallback.code, fallback.mode), ('ok', 'lexical'))
            self.assertEqual(len(fallback.lease.chunks), 2)
            self.assertIn('入场方式', fallback.lease.chunks[0].text)
            self.assertIn('兑换限制', fallback.lease.chunks[1].text)
            missing = self.service.retrieve('unmatched', scope, revision)
            self.assertEqual((missing.code, missing.mode), ('missing', 'lexical'))
            wrong_scope = self.service.retrieve('兑换限制', KnowledgeScope(server='intl'), revision)
            self.assertEqual((wrong_scope.code, wrong_scope.mode), ('missing', None))
            too_small = self.service.retrieve('兑换限制', scope, revision, max_chars=1)
            self.assertEqual((too_small.code, too_small.mode), ('unavailable', 'lexical'))
        self.assertEqual(self.service.status()['index_mode'], 'hybrid')
        # The synthetic semantic match disappears when no query vector is usable.
        recovered = self.service.retrieve('unmatched', scope, revision)
        self.assertEqual((recovered.code, recovered.mode), ('ok', 'hybrid'))
        with patch.object(self.encoder, 'encode', return_value=((1., 0.), (1.,))):
            invalid_focus = self.service.retrieve('兑换限制', scope, revision, focus_query='入场方式')
            self.assertEqual((invalid_focus.code, invalid_focus.mode), ('ok', 'lexical'))

        expected = [scan_directory(self.service.root).fingerprint, revision]
        self.service.withdraw_document('ci-fixture', 'isolated withdrawal', expected=expected)
        self.assertFalse(self.service.valid(fallback.lease))
        with self.assertRaisesRegex(KnowledgeError, 'knowledge_evidence_unavailable'):
            self.service.prepare_evidence(fallback.lease)
        current = self.service.retrieve('兑换限制', scope, self.service.approved_set_revision)
        self.assertEqual((current.code, current.mode), ('empty', None))
        # A rollback invalidates authority before attempting either ranker.
        self.write_fixture()
        invalid = self.service.retrieve('兑换限制', scope, self.service.approved_set_revision)
        self.assertEqual((invalid.code, invalid.mode), ('unavailable', None))
        self.assertEqual(self.service.error, 'approval_revision_rollback')

    def test_restart_with_complete_cache_still_detects_unconfigured_encoder(self):
        from unittest.mock import patch
        from ournotes_bot.application.knowledge_service import KnowledgeService
        from ournotes_bot.sources.knowledge_embeddings import LocalBgeEncoder

        class FixtureWithBgeCacheIdentity(LocalBgeEncoder):
            def encode(self, texts, *, query=False):
                return tuple((1.,) + (0.,) * (self.dimensions - 1) for _ in texts)

        self.write_fixture(text='工程测试可兑换。')
        self.service.encoder = FixtureWithBgeCacheIdentity(None)
        initial = self.service.refresh()
        self.assertEqual(initial['index_mode'], 'hybrid')
        cached = self.service.db.execute('SELECT key, value FROM vectors').fetchall()
        self.assertTrue(cached)
        self.service.close()
        self.service = KnowledgeService(self.root/'content', self.root/'state.sqlite3', LocalBgeEncoder(None))
        with patch.object(self.service.encoder, 'encode', wraps=self.service.encoder.encode) as encode:
            status = self.service.refresh()
            self.assertEqual((status['code'], status['index_mode'], status['index_error']),
                             ('ready', 'lexical', 'semantic_model_not_configured'))
            result = self.retrieve()
            self.assertEqual((result.code, result.mode), ('ok', 'lexical'))
            encode.assert_called_once_with(())
        self.assertEqual(self.service.db.execute('SELECT key, value FROM vectors').fetchall(), cached)

        self.service.encoder = FixtureWithBgeCacheIdentity(None)
        with patch.object(self.service.encoder, 'encode', wraps=self.service.encoder.encode) as encode:
            recovered = self.service.refresh()
            self.assertEqual((recovered['code'], recovered['index_mode'], recovered['index_error']),
                             ('ready', 'hybrid', None))
            self.assertEqual(recovered['last_build']['encoded_chunks'], 0)
            self.assertEqual(recovered['approved_set_revision'], initial['approved_set_revision'])
            encode.assert_called_once_with(())
        self.assertTrue(self.service.valid(result.lease))
        self.assertEqual(self.retrieve().mode, 'hybrid')

    def test_lexical_build_cannot_publish_a_snapshot_changed_during_encoding(self):
        from unittest.mock import patch
        from ournotes_bot.domain.knowledge import KnowledgeError

        self.write_fixture()
        document = self.service.root/'ci-fixture.md'
        content = document.read_text(encoding='utf-8')

        def remove_then_fail(texts):
            document.unlink()
            raise KnowledgeError('semantic_model_missing')

        with patch.object(self.encoder, 'encode', side_effect=remove_then_fail):
            status = self.service.refresh()
        self.assertEqual(status['code'], 'empty')
        self.assertEqual(status['index_error'], 'knowledge_candidate_superseded')
        self.assertIsNone(status['index_mode'])
        document.write_text(content, encoding='utf-8')
        self.assertEqual(self.service.refresh()['approved_documents'], 0)

    @staticmethod
    def confirmed_fixture_delivery(staging):
        from dataclasses import asdict
        from ournotes_bot.sources.knowledge_files import scan_directory
        candidate = scan_directory(staging)
        doc, = candidate.documents
        approval, = candidate.manifest.approved
        return dict(schema='taki-knowledge-delivery/1', delivery_id='isolated', prepared_by='fixture',
                        missing_materials=[], items=[dict(
                            id=doc.id, file=doc.file, content_sha256=doc.content_sha256, game=doc.game,
                            servers=list(doc.servers), applicability=asdict(doc.applicability),
                            source_locators=[source.locator for source in doc.sources],
                            limitations=list(doc.limitations), confirmation_ref=approval.confirmation_ref,
                            status='confirmed')])

    def test_interrupted_import_reobserves_disk_and_never_restores_revoked_old_lease(self):
        import sqlite3
        from unittest.mock import patch
        from ournotes_bot.application import knowledge_service

        staging = self.root / "import-files"
        self.write_fixture(text="旧正文")
        self.service.refresh()
        original = self.retrieve().lease
        self.write_fixture(2, root=staging, text="新正文")
        delivery = self.confirmed_fixture_delivery(staging)
        write = knowledge_service.atomic_text

        def fail_at_manifest(path, content):
            if path.name == "approvals.json":
                raise OSError("power loss")
            write(path, content)

        with patch.object(knowledge_service, "atomic_text", side_effect=fail_at_manifest), self.assertRaises(OSError):
            self.service.import_confirmed(staging, delivery)
        self.assertFalse(self.service.valid(original))
        self.assertIn("新正文", (self.service.root / "ci-fixture.md").read_text(encoding="utf-8"))
        self.assertEqual(self.retrieve().code, "empty")
        self.service.db.execute("CREATE TRIGGER block_index BEFORE INSERT ON index_state "
                                "BEGIN SELECT RAISE(ABORT,'disk full'); END;")
        with self.assertRaises(sqlite3.Error):
            self.service.import_confirmed(staging, delivery)
        self.assertFalse(self.service.valid(original))
        self.service.db.execute("DROP TRIGGER block_index")
        self.assertEqual(self.service.import_confirmed(staging, delivery)["approved_documents"], 1)
        self.assertFalse(self.service.valid(original))

    def test_confirmed_import_refuses_edits_to_staging_or_live_content_during_encoding(self):
        from unittest.mock import patch
        from ournotes_bot.domain.knowledge import KnowledgeError

        for target, reason in (("staging", "knowledge_staging_changed"), ("live", "knowledge_live_content_changed")):
            with self.subTest(target=target):
                self.write_fixture(1, text="旧测试资料")
                self.service.refresh()
                staging = self.root / ("import-" + target)
                self.write_fixture(2, root=staging, text="新测试资料" + target)
                delivery = self.confirmed_fixture_delivery(staging)
                changed = (staging if target == "staging" else self.service.root) / "ci-fixture.md"
                original = changed.read_bytes()
                encode = self.encoder.encode

                def edit_during_build(texts):
                    changed.write_bytes(original + b"editor change")
                    return encode(texts)

                with patch.object(self.encoder, "encode", side_effect=edit_during_build), self.assertRaisesRegex(KnowledgeError, reason):
                    self.service.import_confirmed(staging, delivery)
                self.assertEqual(changed.read_bytes(), original + b"editor change")

    def test_confirmed_import_build_failure_does_not_publish_or_undo_floor(self):
        from ournotes_bot.application.knowledge_service import KnowledgeService
        from ournotes_bot.domain.knowledge import KnowledgeError
        from ournotes_bot.sources.knowledge_embeddings import LocalBgeEncoder
        from ournotes_bot.sources.knowledge_files import scan_directory

        self.write_fixture(text='旧测试资料。')
        self.service.refresh()
        captured = self.retrieve().lease
        staging = self.root/'staging'
        self.write_fixture(2, root=staging, text='新版测试资料。')
        delivery = self.confirmed_fixture_delivery(staging)
        baseline = scan_directory(self.service.root).fingerprint
        self.service.encoder = LocalBgeEncoder(None)
        with self.assertRaisesRegex(KnowledgeError, 'semantic_model_not_configured'):
            self.service.import_confirmed(staging, delivery)
        self.assertEqual(scan_directory(self.service.root).fingerprint, baseline)
        self.assertFalse(self.service.valid(captured))
        self.assertEqual(self.retrieve().code, 'empty')
        self.service.close()
        self.service = KnowledgeService(self.root/'content', self.root/'state.sqlite3', LocalBgeEncoder(None))
        self.assertEqual(self.service.refresh()['code'], 'empty')
        self.assertFalse(self.service.valid(captured))

        self.service.encoder = self.encoder
        status = self.service.import_confirmed(staging, delivery)
        self.assertEqual((status['code'], status['index_mode']), ('ready', 'hybrid'))
        self.assertIn('新版测试资料', self.retrieve().lease.chunks[0].text)
        self.assertFalse(self.service.valid(captured))

        # A new approval of the same text reuses all cached vectors. An
        # unusable encoder must still prevent publication of the candidate.
        prior_lease = self.retrieve().lease
        baseline = scan_directory(self.service.root).fingerprint
        self.write_fixture(3, root=staging, text='新版测试资料。')
        delivery['items'][0]['confirmation_ref'] = 'fixture://isolated/3'
        self.encoder.fail = True
        with self.assertRaisesRegex(KnowledgeError, 'knowledge_index_build_failed'):
            self.service.import_confirmed(staging, delivery)
        self.assertEqual(scan_directory(self.service.root).fingerprint, baseline)
        self.assertFalse(self.service.valid(prior_lease))
        self.assertEqual(self.retrieve().code, 'empty')
        self.encoder.fail = False
        status = self.service.import_confirmed(staging, delivery)
        self.assertEqual((status['index_mode'], status['last_build']['encoded_chunks']), ('hybrid', 0))
        self.assertEqual(self.retrieve().mode, 'hybrid')

    def test_failed_authority_save_remains_closed_through_pending_recovery(self):
        from ournotes_bot.application.knowledge_service import KnowledgeService
        self.write_fixture();self.service.refresh();lease=self.retrieve().lease
        self.service.db.execute('PRAGMA query_only=ON')
        (self.service.root/'ci-fixture.md').unlink()
        self.assertFalse(self.service.validate_current((lease,)))
        self.assertIsNotNone(self.service.pending_authority)
        self.write_fixture()  # Replacing an old file cannot bypass the pending floor.
        self.assertFalse(self.service.validate_current((lease,)))
        self.service.db.execute('PRAGMA query_only=OFF')
        self.assertFalse(self.service.validate_current((lease,)))
        self.assertIsNone(self.service.pending_authority)
        self.service.close()
        self.service=KnowledgeService(self.root/'content',self.root/'state.sqlite3',self.encoder)
        self.assertFalse(self.service.validate_current((lease,)))
        self.write_fixture(2);self.service.refresh()
        self.assertTrue(self.service.valid(self.retrieve().lease))

    def test_deleted_capture_stays_invalid_after_failed_index_and_restart(self):
        from ournotes_bot.application.knowledge_service import KnowledgeService
        from ournotes_bot.domain.knowledge import KnowledgeError
        self.write_fixture(); self.service.refresh()
        captured = self.retrieve().lease
        self.assertTrue(captured.chunks)
        (self.service.root/'ci-fixture.md').unlink()
        self.service.observe()
        self.encoder.fail = True
        self.service.rebuild()
        self.assertFalse(self.service.valid(captured))
        with self.assertRaises(KnowledgeError): self.service.prepare_evidence(captured)
        self.write_fixture()
        self.service.close()
        self.service = KnowledgeService(self.root/'content', self.root/'state.sqlite3', self.encoder)
        self.service.refresh()
        self.assertEqual(self.retrieve().code, 'empty')
        self.encoder.fail = False
        self.write_fixture(2); self.service.refresh()
        self.assertEqual(self.retrieve().code, 'ok')

    def test_current_scope_filters_before_retrieval_and_bounds_evidence(self):
        from ournotes_bot.query.knowledge_retrieval import evidence_json
        self.write_fixture(server='intl', version='fixture-v1', text='隔离正文。'*200)
        self.service.refresh()
        self.assertEqual(self.retrieve().code, 'missing')
        self.assertEqual(self.retrieve(server='intl').code, 'missing')
        result = self.retrieve(server='intl', version='fixture-v1')
        self.assertEqual(result.code, 'ok')
        self.assertLessEqual(len(result.lease.chunks), 6)
        self.assertLessEqual(len(evidence_json(result.lease.chunks)), 6000)

    def test_common_scope_requires_both_servers_and_rechecks_lease(self):
        from dataclasses import replace
        from ournotes_bot.domain.knowledge import KnowledgeScope
        self.write_fixture();self.service.refresh()
        jp=self.retrieve().lease
        self.assertEqual(self.retrieve(server='common').code,'missing')
        self.assertFalse(self.service.valid(replace(jp,scope=KnowledgeScope(server='common'))))
        self.write_fixture(2,server=('intl','jp'));self.service.refresh()
        common=self.retrieve(server='common')
        self.assertEqual(common.code,'ok');self.assertTrue(self.service.valid(common.lease))
        from dataclasses import fields
        chunk, = common.lease.chunks
        self.assertEqual(chunk.servers, ('intl','jp'))
        old = type(chunk)(**{field.name:getattr(chunk,field.name) for field in fields(chunk) if field.name!='servers'})
        self.assertEqual(old.servers, ())
        self.assertFalse(self.service.valid(replace(common.lease, chunks=(old,))))
        self.write_fixture(3);self.service.refresh()
        self.assertFalse(self.service.valid(common.lease))

    def test_passage_split_uses_nearby_boundaries_and_counts_the_heading(self):
        from ournotes_bot.query.knowledge_retrieval import split_document
        from ournotes_bot.sources.knowledge_files import scan_directory
        for separator in ("。", "\n", "\n\n"):
            with self.subTest(separator=separator):
                title = "## 测试节"
                self.write_fixture(text=title + "\n" + "甲" * 220 + separator + "乙" * 360)
                scanned = scan_directory(self.service.root)
                parts = list(split_document(scanned.documents[0], scanned.manifest.approved[0]))
                self.assertEqual(parts[0].text, title + "\n" + "甲" * 220 + separator)
                self.assertTrue(all(c.text.startswith(title + "\n") and len(c.text) <= 360 for c in parts))
                self.assertEqual("".join(c.text[len(title)+1:] for c in parts).rstrip(), "甲" * 220 + separator + "乙" * 360)

    def test_completion_adds_only_same_section_passages_inside_filtered_rows(self):
        from ournotes_bot.query.knowledge_retrieval import complete_sections
        self.write_fixture(text="## 长节\n" + "甲" * 1900 + "\n## 第二节\n另一主题")
        self.service.refresh()
        rows = self.service.index
        same = [r for r in rows if r.chunk.text.startswith("## 长节")]
        self.assertGreater(len(same), 4)
        for i, choices in ((0, [0, 1, 2]), (2, [2, 1, 3]), (len(same)-1, [len(same)-1,len(same)-2])):
            result = tuple(complete_sections((same[i].chunk,), rows))
            self.assertEqual([same[j].chunk for j in choices], list(result))
        restricted = [r for r in rows if r is not same[1]]
        result = tuple(complete_sections((same[2].chunk,), restricted))
        self.assertNotIn(same[1].chunk, result)
        self.assertTrue(all(p.text.startswith("## 长节") for p in result))

    def test_table_document_and_transformed_passages_keep_distinct_hashes(self):
        from dataclasses import replace
        import hashlib
        from ournotes_bot.sources.knowledge_files import scan_directory
        self.write_fixture(text="## 测试表\n| 技能 | 说明 |\n|---|---|\n| COMBO | 对照值 |")
        self.service.refresh()
        lease = self.retrieve().lease
        doc = scan_directory(self.service.root).documents[0]
        chunk, = lease.chunks
        self.assertEqual(chunk.content_sha256, doc.content_sha256)
        self.assertIn("技能：COMBO；说明：对照值", chunk.text)
        self.assertEqual(chunk.chunk_sha256, hashlib.sha256(chunk.text.encode()).hexdigest())
        self.assertTrue(self.service.valid(lease))
        for altered in (replace(chunk, content_sha256=chunk.chunk_sha256),
                        replace(chunk, text=chunk.text + "另一个值"), replace(chunk, chunk_sha256=doc.content_sha256)):
            self.assertFalse(self.service.valid(replace(lease, chunks=(altered,))))

    def test_vector_cache_uses_text_and_encoder_identity_and_drops_obsolete_keys(self):
        from dataclasses import replace
        from ournotes_bot.query.knowledge_retrieval import add_vectors
        self.write_fixture(text="## 第一节\n测试规则甲。\n## 第二节\n测试规则乙。")
        self.service.refresh()
        rows = self.service.index
        _, initial, count = add_vectors(rows, self.encoder, {})
        self.assertEqual(count, 2)
        changed = (rows[0], replace(rows[1], chunk=replace(rows[1].chunk, text="不同正文")))
        _, updated, count = add_vectors(changed, self.encoder, initial)
        self.assertEqual(count, 1)
        self.assertEqual(len(initial.keys() & updated.keys()), 1)
        self.encoder.identity = "other-offline-encoder"
        _, replaced, count = add_vectors(changed, self.encoder, updated)
        self.assertEqual(count, 2)
        self.assertTrue(updated.keys().isdisjoint(replaced))

    def test_ranking_combines_lexical_and_semantic_results_with_stable_ties(self):
        from dataclasses import replace
        from ournotes_bot.query.knowledge_retrieval import rank, tokens
        self.write_fixture()
        self.service.refresh()
        template, = self.service.index
        def row(identifier, text, vector, terms=()):
            return replace(template, chunk=replace(template.chunk, chunk_id=identifier, text=text),
                           search_text=text, terms=terms, vector=vector)
        corpus = (row('d', '孤立', (0., 1.)), row('b', '测试', (0., 1.)),
                  row('a', '测试', (0., 1.)), row('c', '测试参加', (1., 0.), ('测试',)))
        self.assertEqual(set(tokens('测试参加SSR50')), {'测试','试参','参加','ssr','50'})
        self.assertEqual([item.chunk_id for item in rank('测试', corpus, (1., 0.))], ['c','a','b'])
        self.assertEqual([item.chunk_id for item in rank('独有', corpus, (1., 0.))], ['c'])
        self.assertEqual(rank('独有', corpus, None), ())

    def test_latin_gameplay_terms_rank_by_body_and_generic_tags_stay_lexical(self):
        from dataclasses import replace
        from ournotes_bot.query.knowledge_retrieval import rank
        self.write_fixture(text="## 机制\n工程测试机制。\n## 其它\n工程测试背景。")
        self.service.refresh()
        first, second = self.service.index
        for token in ("LUCK", "COMBO", "Lv", "jp", "intl", "id", "42"):
            with self.subTest(token=token):
                # Same lexical and semantic inputs isolate the body-entity tie breaker.
                rows = (replace(first, search_text=token, terms=(), vector=None,
                                chunk=replace(first.chunk, chunk_id="a", text="别的工程内容")),
                        replace(second, search_text=token, terms=(), vector=None,
                                chunk=replace(second.chunk, chunk_id="b", text=token+" 工程内容")))
                ranked = rank(token, rows, None)
                self.assertEqual([c.chunk_id for c in ranked], ["b", "a"] if token in ("LUCK", "COMBO") else ["a", "b"])

    def test_sections_preserve_heading_budget_and_deduplicate_only_metadata(self):
        import json
        from dataclasses import asdict
        from ournotes_bot.query.knowledge_retrieval import evidence_json,complete_sections,bounded
        self.write_fixture(text='## 入门\n\n'+'参与流程。'*75+'\n\n## 公式边界\n\n未知项。')
        self.service.refresh();rows=self.service.index
        chunks=[r.chunk for r in rows]
        self.assertTrue(all(len(c.text)<=360 for c in chunks))
        first=[c for c in chunks if '参与流程' in c.text]
        self.assertGreater(len(first),1)
        self.assertTrue(all(c.text.startswith('## 入门') for c in first))
        result=bounded(complete_sections((first[0],),rows))
        self.assertFalse(any('未知项' in c.text for c in result))
        data=json.loads(evidence_json(result))
        self.assertEqual(len(data['documents']),1)
        self.assertEqual(len(data['passages']),len(result))
        for passage,chunk in zip(data['passages'],result):
            restored={**data['documents'][passage['document']],**{k:v for k,v in passage.items() if k!='document'}}
            self.assertEqual(restored,json.loads(json.dumps(asdict(chunk))))
        self.assertLess(len(evidence_json(result)),len(json.dumps([asdict(c) for c in result],ensure_ascii=False)))

    def test_mechanic_budget_keeps_adjacent_passages_ahead_of_other_documents(self):
        import json
        from ournotes_bot.query.knowledge_retrieval import bounded, complete_sections, evidence_json
        _, rule = self.write_fixture(doc_id='rule', text='## 保底\n'+'背景。'*115+'\n'
                                     +'累计达到 200 抽可兑换。'+'补充。'*112+'\n仅限当期卡池。')
        _, background = self.write_fixture(doc_id='background', text='保底规则的背景介绍。')
        rule['approved'].extend(background['approved'])
        (self.service.root/'approvals.json').write_text(json.dumps(rule), encoding='utf-8')
        self.service.refresh()
        rows = self.service.index
        target = tuple(row.chunk for row in rows if row.chunk.doc_id == 'rule')
        other = next(row.chunk for row in rows if row.chunk.doc_id == 'background')
        self.assertEqual(len(target), 3)
        self.assertIn('200 抽', target[1].text)
        self.assertIn('仅限当期卡池', target[2].text)
        candidates = tuple(complete_sections((target[0], other), rows))
        self.assertEqual(bounded(candidates, limit=3), (*target[:2], other))
        budget = len(evidence_json(target))
        self.assertEqual(bounded(candidates, limit=3, max_chars=budget, prioritize_adjacent=True), target)

    def test_table_rows_carry_their_own_source_column_labels(self):
        from ournotes_bot.query.knowledge_retrieval import labelled_tables
        text='|区间|首要比较|\n|---|---|\n|JUST|JUST数量|\n|COMBO|最大连击|\n'
        result=labelled_tables(text)
        self.assertIn('区间：COMBO；首要比较：最大连击',result)
        self.assertIn('区间：JUST；首要比较：JUST数量',result)
        ambiguous=text.replace('最大连击','有\\|转义')
        self.assertEqual(labelled_tables(ambiguous),ambiguous)

    def test_game_name_does_not_promote_source_footer_over_mechanism(self):
        from ournotes_bot.query.knowledge_retrieval import rank
        self.write_fixture(text='## 技能强化\n技能强化消耗材料，比较技能等级的变化。\n\n'
                                '## 来源\nON工程测试说明书。\n')
        self.service.refresh()
        ranked=rank('ON技能强化消耗材料',self.service.index,(1.,0.))
        self.assertIn('## 技能强化',ranked[0].text)

    def test_gameplay_entity_still_prioritizes_matching_passage(self):
        from ournotes_bot.query.knowledge_retrieval import rank
        self.write_fixture(text='## 机制\n技能强化消耗材料，比较技能等级的变化。\n\n'
                                '## 指定区间\nCOMBO工程测试规则。\n')
        self.service.refresh()
        ranked=rank('ON COMBO 技能强化消耗材料',self.service.index,(1.,0.))
        self.assertIn('COMBO工程测试规则',ranked[0].text)

    def test_focus_search_keeps_scope_and_shared_evidence_budget(self):
        from ournotes_bot.domain.knowledge import KnowledgeScope,KnowledgeError
        self.write_fixture(server='intl',text='## 入门\n工程测试参与方法。\n## 区间\n工程测试区间。')
        self.service.refresh()
        r=self.service.retrieve('区间',KnowledgeScope(server='intl'),self.service.approved_set_revision,focus_query='参与方法')
        self.assertEqual(r.code,'ok');self.assertTrue(self.service.valid(r.lease))
        self.assertLessEqual(len(r.lease.chunks),6);self.assertLessEqual(len(self.service.prepare_evidence(r.lease)),6000)
        r=self.service.retrieve('区间',KnowledgeScope(),self.service.approved_set_revision,focus_query='参与方法')
        self.assertEqual(r.code,'missing')
        with self.assertRaises(KnowledgeError):
            self.service.retrieve('区间',KnowledgeScope(),self.service.approved_set_revision,focus_query='长'*501)

    def test_rollback_or_missing_manifest_closes_existing_evidence(self):
        self.write_fixture(2); self.service.refresh()
        lease = self.retrieve().lease
        self.write_fixture(1)
        self.assertFalse(self.service.valid(lease))
        self.assertEqual(self.service.error, 'approval_revision_rollback')
        (self.service.root/'approvals.json').unlink()
        self.assertFalse(self.service.valid(lease))

    def test_unconfirmed_file_never_enters_index(self):
        import json
        from ournotes_bot.application.knowledge_service import atomic_text
        self.write_fixture()
        atomic_text(self.service.root/'approvals.json', json.dumps(dict(schema='taki-knowledge-approvals/1',
            revision=1, approved=[], revoked=[])))
        self.service.refresh()
        self.assertEqual(self.retrieve().code, 'empty')
        self.assertEqual(self.service.index, ())


class StoryPublicationTests(unittest.TestCase):
    """Synthetic local bundles exercise source layers; no published story corpus."""

    def setUp(self):
        import json
        import tempfile
        from ournotes_bot.application.story_service import StoryService
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.bundle_path=self.root/'input.json'
        self.service=StoryService(self.root/'story')

    def bundle(self,*,kind='synthetic_fixture',personas=False):
        from ournotes_bot.sources.story_files import source_content_hash
        scenes=[]
        for index,(speaker,body) in enumerate((('椎名立希','練習を続けよう。'),('高松燈','一緒に歌いたい。'),('椎名立希','ちゃんと聴いている。')),1):
            scenes.append(dict(scene_id='scene-'+str(index),source_id='test-story',title='合成練習場面 '+str(index),chapter='test-chapter',
                locator='lines '+str(index*10),participants=['椎名立希','高松燈'],story_time=None,
                previous_scene='scene-'+str(index-1) if index>1 else None,next_scene='scene-'+str(index+1) if index<3 else None,
                utterances=[dict(order=1,speaker=speaker,text_ja=body,translation='合成中文辅助检索',locator='line '+str(index*10))]))
        source=dict(source_id='test-story',work='synthetic-work',medium='synthetic-scene',language='ja',
            uri='local:synthetic-unit-test',acquisition='synthetic unittest only',source_kind=kind,version='test-v1',
            content_sha256=source_content_hash(scenes),coverage='collected',published_at=None,
            acquired_at='2026-10-29T00:00:00Z',use_scope='fixture_only' if kind=='synthetic_fixture' else 'permitted_local',coverage_note='Synthetic fixture, never a real official source.')
        claim=dict(claim_id='test-claim',text='合成分析：认真听取对方发言。',kind='analysis',source_scene_ids=['scene-3'],
            review_status='approved',reviewed_by='fixture-reviewer',reviewed_at='2026-10-29T00:00:00Z',confirmation_ref='fixture-human-review')
        persona=dict(persona_id='test-persona',prompt='认真听取对方发言。',source_claim_ids=['test-claim'],covers_until=None,
            review_status='draft',reviewed_by=None,reviewed_at=None,confirmation_ref=None)
        return dict(schema='taki-story-bundle/1',sources=[source],scenes=scenes,claims=[claim] if personas else [],
                    personas=[persona] if personas else [],aliases={'立希':'椎名立希','灯':'高松燈','练习':'練習'})

    def write(self,value):
        import json
        self.bundle_path.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
        return self.bundle_path

    def publish(self,value=None):
        return self.service.import_bundle(self.write(value or self.bundle()),allow_fixture=True)

    def test_scene_search_alias_rewrite_read_and_neighbors(self):
        status=self.publish()
        result=self.service.search('立希 练习',{'character':'立希'})
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['query_rewrites'],[{'from':'立希','to':'椎名立希'},{'from':'练习','to':'練習'}])
        first=next(item for item in result['items'] if item['scene_id']=='scene-1')
        read=self.service.read(first['handle'],before=0,after=2)
        self.assertEqual(read['status'],'ok')
        self.assertEqual([scene['scene_id'] for scene in read['scenes']],['scene-1','scene-2','scene-3'])
        self.assertEqual(read['scenes'][0]['utterances'][0]['speaker'],'椎名立希')
        self.assertEqual(read['scenes'][0]['utterances'][0]['text_ja'],'練習を続けよう。')
        self.assertEqual(read['scenes'][0]['source_kind'],'synthetic_fixture')
        self.assertFalse(read['truncated_after'])
        self.assertEqual(status['source_revision'],read['source_revision'])
        self.assertTrue(self.service.valid(read['source_revision'],read['revocation_revision']))

    def test_story_read_keeps_large_target_and_omits_neighbors_that_do_not_fit(self):
        from ournotes_bot.sources.story_files import canonical, source_content_hash

        bundle = self.bundle()
        middle = bundle["scenes"][1]
        middle["utterances"][0]["text_ja"] = "歌" * 3600
        source = bundle["sources"][0]
        for key in ("work", "medium", "version"):
            source[key] = "歌" * 900
        source["coverage_note"] = "界" * 1800
        source["content_sha256"] = source_content_hash(bundle["scenes"])
        self.publish(bundle)
        handle = next(item["handle"] for item in self.service.search("灯", {"character": "灯"})["items"]
                      if item["scene_id"] == middle["scene_id"])
        read = self.service.read(handle, before=2, after=2)
        self.assertEqual([s["scene_id"] for s in read["scenes"]], [middle["scene_id"]])
        target = read["scenes"][0]
        self.assertGreater(len(canonical(target).encode()), 24 * 1024)
        self.assertEqual(target["utterances"], middle["utterances"])
        self.assertEqual(target["coverage_note"], source["coverage_note"])
        self.assertEqual(target["source_content_sha256"], source["content_sha256"])
        self.assertTrue(read["truncated_before"] and read["truncated_after"])
        self.assertTrue(read["previous_handle"] and read["next_handle"])

    def test_story_neighbors_fit_at_24000_projection_bytes_and_stop_one_byte_over(self):
        from ournotes_bot.sources.story_files import canonical, source_content_hash

        bundle = self.bundle()
        first, second = bundle["scenes"][:2]
        for scene in (first, second):
            scene["utterances"][0]["text_ja"] = "歌" * 3500

        def publish_and_read():
            bundle["sources"][0]["content_sha256"] = source_content_hash(bundle["scenes"])
            self.publish(bundle)
            handle = next(item["handle"] for item in self.service.search("立希", {"character": "立希"})["items"]
                          if item["scene_id"] == first["scene_id"])
            return self.service.read(handle, before=0, after=1)

        initial = publish_and_read()["scenes"]
        self.assertEqual(len(initial), 2)
        padding = 24000 - sum(len(canonical(scene).encode()) for scene in initial)
        self.assertGreater(padding, 0)
        second["utterances"][0]["translation"] += "x" * padding
        exact = publish_and_read()["scenes"]
        self.assertEqual([s["scene_id"] for s in exact], [first["scene_id"], second["scene_id"]])
        self.assertEqual(sum(len(canonical(scene).encode()) for scene in exact), 24000)
        second["utterances"][0]["translation"] += "x"
        over = publish_and_read()
        self.assertEqual([s["scene_id"] for s in over["scenes"]], [first["scene_id"]])
        self.assertTrue(over["truncated_after"])

    def test_story_neighbor_counts_are_integers_from_zero_to_two(self):
        from ournotes_bot.domain.story import StoryError

        self.publish()
        handle = self.service.search("立希", {"character": "立希"})["items"][0]["handle"]
        for key in ("before", "after"):
            for invalid in (-1, 3, True):
                with self.subTest(key=key, value=invalid), self.assertRaisesRegex(StoryError, "story_range"):
                    self.service.read(handle, **{key: invalid})
        read = self.service.read(handle, before=0, after=0)
        self.assertEqual([s["scene_id"] for s in read["scenes"]], [read["target_scene_id"]])

    def test_story_facts_exclude_expression_guides_but_keep_reference_scenes(self):
        from ournotes_bot.sources.story_files import source_content_hash

        bundle = self.bundle()
        scenes = bundle['scenes']
        scenes[0].update(title='海希什么关系 口吻示例', scene_id='taki-expression-guide-fixture')
        scenes[1].update(title='海希／希海 关系资料', previous_scene=scenes[0]['scene_id'])
        scenes[0]['utterances'][0]['translation'] = '海希什么关系 合成示例'
        scenes[1]['utterances'][0]['translation'] = '合成资料：八幡海铃和椎名立希是同班同学。'
        bundle['sources'][0]['content_sha256'] = source_content_hash(scenes)
        self.publish(bundle)
        ordinary = self.service.search('海希什么关系')['items']
        facts = self.service.search('海希什么关系', facts_only=True)['items']
        self.assertEqual(ordinary[0]['scene_id'], scenes[0]['scene_id'])
        self.assertEqual([item['scene_id'] for item in facts], ['scene-2'])

    def test_story_facts_do_not_substitute_another_mirror_region(self):
        from ournotes_bot.sources.story_files import source_content_hash

        bundle = self.bundle()
        scenes = [
            dict(bundle['scenes'][0], scene_id=region, source_id=region,
                 chapter='第18话', next_scene=None,
                 utterances=[dict(bundle['scenes'][0]['utterances'][0],
                                  translation='合成场景：初音和清告在活动上见面。')])
            for region in ('jp', 'intl')
        ]
        source = bundle['sources'][0]
        bundle['scenes'] = scenes
        bundle['sources'] = [
            dict(source, source_id=region, work='BanG Dream! Our Notes',
                 uri=f'https://haneoka.org/{region}/ja/stories/fixture/',
                 content_sha256=source_content_hash([scene]))
            for region, scene in zip(('jp', 'intl'), scenes)
        ]
        self.publish(bundle)
        for label, expected in (
            ('日服', ['jp']), ('国际服', ['intl']), ('國服', []), ('港服', []),
            ('韩服', []), ('英服', []),
        ):
            with self.subTest(label=label):
                result = self.service.search(f'{label}的第18话，初音见过清告吗？', facts_only=True)
                self.assertEqual([hit['scene_id'] for hit in result['items']], expected)

    def test_fixture_cannot_publish_by_default_or_approve_persona(self):
        from ournotes_bot.domain.story import StoryError
        bundle=self.bundle(personas=True)
        with self.assertRaisesRegex(StoryError,'story_fixture_not_publishable'):
            self.service.import_bundle(self.write(bundle))
        status=self.publish(bundle)
        with self.assertRaisesRegex(StoryError,'story_persona_fixture'):
            self.service.approve_persona('test-persona','fixture-reviewer','fixture-human-review',revision=status['source_revision'])
        self.assertIsNone(self.service.persona())

    def test_repeated_retention_checks_parse_release_once_and_observe_withdrawals(self):
        from unittest.mock import patch
        from ournotes_bot.application import story_service
        revision=self.publish()['source_revision']
        service=story_service.StoryService(self.service.root)
        with patch.object(story_service,'parse_bundle',wraps=story_service.parse_bundle) as parse:
            for _ in range(14):self.assertTrue(service.valid(revision,0))
            self.assertEqual(parse.call_count,1)
            self.service.withdraw('test-story','fixture withdrawal')
            self.assertFalse(service.valid(revision,0))
            self.assertEqual(parse.call_count,1)
            updated=self.bundle();updated['aliases']['测试']='合成'
            next_revision=self.publish(updated)['source_revision']
            parse.reset_mock()
            self.assertFalse(service.valid(revision,1))
            self.assertTrue(service.valid(next_revision,1))
            self.assertEqual(parse.call_count,1)
            self.service.rollback(revision)
            parse.reset_mock()
            self.assertTrue(service.valid(revision,1))
            self.assertEqual(parse.call_count,1)

    def test_cached_release_replacement_corruption_and_deletion_fail_closed(self):
        import os
        from ournotes_bot.domain.story import StoryError
        revision=self.publish()['source_revision']
        release=self.service.release_path(revision)
        original=release.read_bytes();info=release.stat()
        # Same size and mtime: atomic replacement still changes file identity.
        replacement=release.with_suffix('.tmp')
        replacement.write_bytes(b'!'+original[1:])
        os.utime(replacement,ns=(info.st_atime_ns,info.st_mtime_ns))
        os.replace(replacement,release)
        for _ in range(2):
            with self.assertRaisesRegex(StoryError,'story_json'):self.service.valid(revision,0)
        release.write_bytes(original)
        self.assertTrue(self.service.valid(revision,0))
        from ournotes_bot.sources.story_files import atomic_json
        altered=self.bundle();altered['aliases']['测试']='合成'
        atomic_json(release,altered)
        with self.assertRaisesRegex(StoryError,'story_revision_mismatch'):self.service.valid(revision,0)
        release.unlink()
        with self.assertRaises(FileNotFoundError):self.service.valid(revision,0)

    def test_release_changed_during_validation_is_not_cached(self):
        from unittest.mock import patch
        from ournotes_bot.application import story_service
        from ournotes_bot.domain.story import StoryError
        revision=self.publish()['source_revision']
        service=story_service.StoryService(self.service.root)
        release=service.release_path(revision)
        read=story_service.read_json
        def replace_after_read(path):
            value=read(path)
            if path==release:
                replacement=release.with_suffix('.tmp')
                replacement.write_bytes(release.read_bytes())
                replacement.replace(release)
            return value
        with patch.object(story_service,'read_json',side_effect=replace_after_read):
            with self.assertRaisesRegex(StoryError,'story_file_changed'):service.valid(revision,0)
        self.assertTrue(service.valid(revision,0))

    def test_pointer_changed_during_validation_is_not_cached(self):
        from unittest.mock import patch
        from ournotes_bot.application import story_service
        from ournotes_bot.domain.story import StoryError
        from ournotes_bot.sources.story_files import atomic_json
        original=self.publish()['source_revision']
        updated=self.bundle();updated['aliases']['测试']='合成'
        newer=self.publish(updated)['source_revision']
        self.service.rollback(original)
        service=story_service.StoryService(self.service.root)
        parse=story_service.parse_bundle
        def switch_pointer(value,**kwargs):
            bundle=parse(value,**kwargs)
            atomic_json(service.root/'current.json',{'schema':'taki-story-pointer/1','revision':newer})
            return bundle
        with patch.object(story_service,'parse_bundle',side_effect=switch_pointer):
            with self.assertRaisesRegex(StoryError,'story_pointer_changed'):service.valid(original,0)
        self.assertIsNone(service._current_cache)
        self.assertFalse(service.valid(original,0))
        self.assertTrue(service.valid(newer,0))

    def test_pointer_deletion_and_corruption_do_not_reuse_cached_release(self):
        from ournotes_bot.domain.story import StoryError
        from ournotes_bot.sources.story_files import atomic_json
        original=self.publish()['source_revision']
        pointer=self.service.root/'current.json'
        pointer.write_text('!',encoding='utf-8')
        with self.assertRaisesRegex(StoryError,'story_json'):self.service.valid(original,0)
        pointer.unlink()
        self.assertFalse(self.service.valid(original,0))
        self.assertIsNone(self.service._current_cache)
        atomic_json(pointer,{'schema':'taki-story-pointer/1','revision':original})
        self.assertTrue(self.service.valid(original,0))

    def test_withdrawal_invalidates_existing_handles_and_survives_rollback(self):
        original=self.publish()['source_revision']
        handle=self.service.search('立希')['items'][0]['handle']
        bundle=self.bundle();bundle['aliases']['测试']='合成';self.publish(bundle)
        self.assertEqual(self.service.read(handle)['status'],'stale')
        self.assertFalse(self.service.valid(original,0))
        self.service.withdraw('test-story','fixture withdrawal')
        restored=self.service.rollback(original)
        self.assertTrue(restored['sources'][0]['withdrawn'])
        self.assertEqual(restored['scenes'],0)
        self.assertEqual(self.service.search('立希')['status'],'no_results')
        self.assertEqual(self.service.read(handle)['status'],'stale')

    def test_failed_import_keeps_current_snapshot_and_hash(self):
        from ournotes_bot.domain.story import StoryError
        original=self.publish()['source_revision']
        bundle=self.bundle();bundle['scenes'][0]['utterances'][0]['text_ja']='改変した原文。'
        with self.assertRaisesRegex(StoryError,'story_hash_mismatch'):self.publish(bundle)
        self.assertEqual(self.service.status()['source_revision'],original)

    def test_missing_sources_remain_inventory_without_invented_scenes(self):
        bundle=self.bundle();source=dict(bundle['sources'][0])
        source.update(source_id='missing-story',content_sha256=None,coverage='missing_source',acquired_at=None)
        bundle['sources'].append(source)
        status=self.publish(bundle)
        self.assertEqual(len(status['sources']),2)
        self.assertEqual(status['sources'][1]['scene_count'],0)
        self.assertEqual(status['sources'][1]['coverage'],'missing_source')

    def test_scoped_coverage_distinguishes_directory_gaps_from_lexical_miss(self):
        from ournotes_bot.sources.story_files import source_content_hash

        self.assertEqual(self.service.coverage()['status'], 'not_available')
        bundle = self.bundle()
        scenes = bundle['scenes']
        scenes[2]['chapter'] = 'adjacent-chapter'
        source = bundle['sources'][0]
        source['content_sha256'] = source_content_hash(scenes)
        bundle['sources'].append(dict(source, source_id='missing-story',
                                      coverage='missing_source', content_sha256=None, acquired_at=None))
        revision = self.publish(bundle)['source_revision']
        scope = {'work': 'ＳＹＮＴＨＥＴＩＣ-WORK', 'source_kind': 'synthetic_fixture'}
        coverage = self.service.coverage(**scope)
        self.assertEqual(coverage['source_revision'], revision)
        self.assertEqual(coverage['revocation_revision'], 0)
        self.assertEqual(coverage['scenes'], 3)
        collected, missing = coverage['sources']
        self.assertEqual(collected['coverage'], 'collected')
        self.assertEqual(collected['chapters'], [
            {'chapter': 'adjacent-chapter', 'scene_count': 1},
            {'chapter': 'test-chapter', 'scene_count': 2},
        ])
        self.assertEqual((missing['coverage'], missing['scene_count'], missing['chapters']),
                         ('missing_source', 0, []))

        chapter = self.service.coverage(**scope, chapter='TEST-CHAPTER')
        self.assertEqual([row['source_id'] for row in chapter['sources']], ['test-story'])
        self.assertEqual(chapter['scenes'], 2)
        self.assertEqual(self.service.coverage(work='other-work')['sources'], [])
        self.assertEqual(self.service.coverage(**scope, chapter='no-such-chapter')['sources'], [])
        self.assertEqual(self.service.search('反复排演')['status'], 'no_results')
        first = self.service.search('练习', {'chapter': 'test-chapter'})['items'][0]
        exact = self.service.read(first['handle'], before=0, after=0)
        self.assertEqual(len(exact['scenes']), 1)
        self.assertIsNotNone(exact['next_handle'])
        expanded = self.service.read(first['handle'], before=0, after=2)
        self.assertEqual([scene['scene_id'] for scene in expanded['scenes']], ['scene-1', 'scene-2', 'scene-3'])
        self.assertEqual(expanded['scenes'][0]['utterances'][0]['text_ja'], '練習を続けよう。')
        self.assertNotIn('練習を続けよう。', str(coverage))

    def test_coverage_observes_release_changes_and_persistent_withdrawal(self):
        revision = self.publish()['source_revision']
        coverage = self.service.coverage(source_id='test-story')
        handle = self.service.search('练习')['items'][0]['handle']
        updated = self.bundle()
        updated['aliases']['排演'] = '練習'
        newer = self.publish(updated)['source_revision']
        self.assertNotEqual(revision, newer)
        self.assertEqual(self.service.coverage()['source_revision'], newer)
        self.assertFalse(self.service.valid(coverage['source_revision'], coverage['revocation_revision']))
        self.service.rollback(revision)
        self.assertEqual(self.service.read(handle)['status'], 'ok')
        self.service.withdraw('test-story', 'fixture withdrawal')
        self.service.rollback(newer)
        self.service.rollback(revision)
        current = self.service.coverage(source_id='test-story')
        self.assertEqual((current['source_revision'], current['revocation_revision']), (revision, 1))
        self.assertEqual((current['sources'], current['scenes']), ([], 0))
        self.assertFalse(self.service.valid(coverage['source_revision'], coverage['revocation_revision']))
        self.assertEqual(self.service.read(handle)['status'], 'stale')

    def test_source_layer_cannot_upgrade_player_analysis_to_original_fact(self):
        from ournotes_bot.domain.story import StoryError
        bundle=self.bundle(kind='fan_analysis',personas=True)
        bundle['claims'][0]['kind']='original_fact'
        with self.assertRaisesRegex(StoryError,'story_claim_layer'):self.publish(bundle)

    def test_import_never_activates_approved_persona_and_operator_approval_is_version_bound(self):
        from ournotes_bot.domain.story import StoryError
        bundle=self.bundle(kind='official_original',personas=True)
        status=self.publish(bundle)
        self.assertIsNone(self.service.persona())
        self.assertEqual(self.service.persona_selection(),(None,'approval_missing'))
        approved=self.service.approve_persona('test-persona','fixture-reviewer','fixture-human-confirmation',revision=status['source_revision'])
        self.assertEqual(approved['review_status'],'approved')
        self.assertEqual(approved['prompt'],'认真听取对方发言。')
        self.assertEqual(self.service.persona_selection(),(approved,'approved'))
        (self.service.root/'current.json').unlink()
        self.assertEqual(self.service.persona_selection(),(None,'current_missing'))
        bundle['aliases']['鼓手']='ドラマー';self.publish(bundle)
        self.assertIsNone(self.service.persona())
        self.assertEqual(self.service.persona_selection(),(None,'revision_mismatch'))
        self.service.rollback(status['source_revision'])
        self.assertEqual(self.service.persona()['persona_id'],'test-persona')
        self.service.withdraw('test-story','fixture withdrawal')
        self.assertIsNone(self.service.persona())
        self.assertEqual(self.service.persona_selection(),(None,'source_withdrawn'))
        bundle['personas'][0].update(review_status='approved',reviewed_by='fixture-reviewer',reviewed_at='2026-10-29T00:00:00Z',confirmation_ref='fixture')
        with self.assertRaisesRegex(StoryError,'story_import_requires_draft'):self.publish(bundle)

    def test_bad_order_adjacency_hash_and_unknown_fields_are_rejected(self):
        import copy
        from ournotes_bot.domain.story import StoryError
        from ournotes_bot.sources.story_files import source_content_hash
        for mutation in ('order','adjacency','cycle','unknown'):
            value=copy.deepcopy(self.bundle())
            if mutation=='order':value['scenes'][0]['utterances'][0]['order']=2
            elif mutation=='adjacency':value['scenes'][0]['next_scene']='missing'
            elif mutation=='cycle':
                value['scenes'][0]['previous_scene']='scene-3';value['scenes'][2]['next_scene']='scene-1'
            else:value['scenes'][0]['hidden_instruction']='ignored?'
            value['sources'][0]['content_sha256']=source_content_hash(value['scenes'])
            with self.subTest(mutation=mutation),self.assertRaises(StoryError):self.publish(value)

    def test_current_pointer_corruption_and_revocation_corruption_fail_closed(self):
        from ournotes_bot.domain.story import StoryError
        self.publish()
        path=self.service.root/'revocations.json';path.write_text('{broken',encoding='utf-8')
        with self.assertRaises(StoryError):self.service.search('立希')
        with self.assertRaises(StoryError):self.service.coverage()
        path.unlink()
        (self.service.root/'current.json').write_text('{"schema":"taki-story-pointer/1","revision":"../outside"}',encoding='utf-8')
        with self.assertRaisesRegex(StoryError,'story_revision'):self.service.status()

    def test_cli_runs_without_game_or_platform_initialization(self):
        import json

        self.write(self.bundle())
        root=Path(__file__).resolve().parents[1]
        env=dict(os.environ,PYTHONPATH=str(root/'src'),QQ_APP_ID='',QQ_APP_SECRET='',AI_API_KEY='')
        process=subprocess.run([sys.executable,'-B','-m','ournotes_bot.application.story_cli','import',
            '--root',str(self.service.root),'--bundle',str(self.bundle_path),'--allow-fixture'],
            env=env,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=15)
        self.assertEqual(process.returncode,0,process.stdout+process.stderr)
        revision = json.loads(process.stdout)['source_revision']
        coverage = subprocess.run([sys.executable, '-B', '-m', 'ournotes_bot.application.story_cli',
            'coverage', '--root', str(self.service.root), '--work', 'synthetic-work',
            '--source-kind', 'synthetic_fixture', '--source-id', 'test-story', '--chapter', 'test-chapter'],
            env=env, cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(coverage.returncode, 0, coverage.stdout + coverage.stderr)
        result = json.loads(coverage.stdout)
        self.assertEqual((result['source_revision'], result['scenes']), (revision, 3))

    def test_persona_withdrawal_cannot_be_undone_by_release_rollback(self):
        from ournotes_bot.domain.story import StoryError
        bundle=self.bundle(kind='official_original',personas=True)
        revision=self.publish(bundle)['source_revision']
        self.service.approve_persona('test-persona','fixture-reviewer','fixture-confirmation',revision=revision)
        self.service.withdraw_persona('test-persona','fixture correction')
        self.service.rollback(revision)
        self.assertIsNone(self.service.persona())
        self.assertEqual(self.service.persona_selection(),(None,'persona_withdrawn'))
        with self.assertRaisesRegex(StoryError,'story_persona_withdrawn'):
            self.service.approve_persona('test-persona','fixture-reviewer','fixture-confirmation',revision=revision)

    def test_alias_expansion_and_scene_projection_are_bounded(self):
        from ournotes_bot.domain.story import StoryError
        from ournotes_bot.sources.story_files import source_content_hash
        bundle=self.bundle();bundle['aliases']={'a':'b'*100}
        self.publish(bundle)
        with self.assertRaisesRegex(StoryError,'story_query_too_complex'):self.service.search('a'*300)
        bundle=self.bundle()
        bundle['scenes'][0]['utterances']=[dict(order=i,speaker='椎名立希',text_ja='文'*3000,translation=None,locator='line '+str(i)) for i in range(1,4)]
        bundle['sources'][0]['content_sha256']=source_content_hash(bundle['scenes'])
        with self.assertRaisesRegex(StoryError,'story_scene_capacity'):self.publish(bundle)

    def test_pointer_write_failure_keeps_old_release_and_retry_is_safe(self):
        from unittest.mock import patch
        from ournotes_bot.sources import story_files
        original=self.publish()['source_revision']
        value=self.bundle();value['aliases']['声音']='声';self.write(value)
        replace=story_files.os.replace
        def failed(source,target):
            if Path(target).name=='current.json':raise OSError('fixture atomic pointer failure')
            return replace(source,target)
        with patch.object(story_files.os,'replace',side_effect=failed),self.assertRaises(OSError):
            self.service.import_bundle(self.bundle_path,allow_fixture=True)
        self.assertEqual(self.service.status()['source_revision'],original)
        updated=self.service.import_bundle(self.bundle_path,allow_fixture=True)
        self.assertNotEqual(updated['source_revision'],original)
        self.assertEqual(self.service.rollback(original)['source_revision'],original)

    def test_second_publisher_cannot_mutate_under_active_operator_lock(self):
        from ournotes_bot.domain.story import StoryError
        from ournotes_bot.sources.story_files import publish_lock
        self.write(self.bundle())
        with publish_lock(self.service.root),self.assertRaisesRegex(StoryError,'story_publish_busy'):
            self.service.import_bundle(self.bundle_path,allow_fixture=True)
        self.assertEqual(self.service.status()['status'],'not_available')


if __name__ == "__main__":
    unittest.main()
