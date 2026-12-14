import asyncio
import re
from contextlib import closing
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp.test_utils import TestClient, TestServer

from ournotes_bot.application import replies
from ournotes_bot.application.backend import Backend, create_app
from ournotes_bot.application.backend_protocol import CAPABILITY, PROTOCOL, ProtocolError, digest
from ournotes_bot.application.notice_gateway import NoticeGateway
from ournotes_bot.application.notice_reports import NoticeStore
from ournotes_bot.application.replies import PreparedReply
from ournotes_bot.config import Settings
from ournotes_bot.domain.query_policy import ExecutionPolicy
from ournotes_bot.domain.regions import REGIONS
from ournotes_bot.query.continuation import QueryContext


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = 1700000000
        self.backend = Backend(SimpleNamespace(), SimpleNamespace(), Settings("", "", "fixture", self.root/"cache", 6),
                               instance_id="instance", app_id="app", ledger_path=self.root/"ledger.sqlite3",
                               clock=lambda: self.now)
        self.addAsyncCleanup(self.backend.close)
        self.backend.ready = True
        await self.backend.register("epoch")
        self.backend.gate.prepare = AsyncMock(return_value=PreparedReply("synthetic answer", business_status="success"))

    def request(self, seq, age_ms=0):
        msg = str(seq)
        return dict(protocol=PROTOCOL, request_id=digest(["instance","app","qq","group","group1","speaker",msg]),
                    instance_id="instance", app_id="app", platform="qq", kind="group", conversation_id="group1",
                    user_id="speaker", message_id=msg, timestamp_ms=self.now*1000-age_ms, body="/帮助",
                    capability=CAPABILITY, gateway_epoch="epoch", ingress_seq=seq, trigger="command",
                    reference=None, interaction=None,
                    policy=dict(natural_query="local", epoch="policy", global_revision=0, group_revision=0))

    async def wait_prepared(self, request_id):
        async def wait_for_status_change():
            while self.backend.ledger.request(request_id)["status"] == "preparing":
                await asyncio.sleep(.005)
        await asyncio.wait_for(wait_for_status_change(), timeout=3)
        self.assertEqual(self.backend.ledger.request(request_id)["status"], "prepared")

    async def test_only_the_same_pending_public_queries_share_a_capture(self):
        gate = self.backend.gate = replies.QueryGate(1, 5)

        async def query(group="one", region="jp", revision=0, grant=None):
            request = SimpleNamespace(kind="group", trigger="command", catalog_grant=grant,
                                      scope={"group": group}, gateway_epoch="e",
                                      policy=ExecutionPolicy(group_revision=revision))
            work = SimpleNamespace(request=request, query_region=REGIONS[region],
                                   chat=False, preference_reply=None)
            return await self.backend.prepare_command(work, "查卡 88")

        def prepare(*args):
            batch = replies._RENDER_BATCH.get()
            return object() if batch is None else batch.capture("same", object, time.monotonic() + 3)

        with patch.object(replies.html_sheet, "enabled", return_value=True), \
             patch.object(replies, "prepare_reply", prepare):
            async with gate._workers:
                tasks = [asyncio.create_task(coro) for coro in (
                    query(), query(), query(group="other"), query(region="tw"),
                    query(revision=1), query(grant="authorized"))]
                await asyncio.sleep(0)
                self.assertEqual(gate._pending, len(tasks))
                self.assertIn("稍后重试", (await query()).text)
                tasks[1].cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await tasks[1]
                tasks[1] = asyncio.create_task(query())
                await asyncio.sleep(0)
            first, queued, *others = await asyncio.gather(*tasks)
            self.assertIs(first, queued)
            self.assertEqual(len({first, *others, await query()}), 6)
            self.assertEqual(gate._render_batches, {})

    async def test_freshness_edges_stale_arrival_and_reread_execute_only_first_admission(self):
        for seq, age in ((1, -1), (2, 298000)):
            raw = self.request(seq, age)
            with self.subTest(age=age), self.assertRaisesRegex(ProtocolError, "message_expired"):
                await self.backend.submit(raw)
            self.assertIsNone(self.backend.ledger.request(raw["request_id"]))
        near_expiry = self.request(3, 297999)
        await self.backend.submit(near_expiry)
        self.assertIsNotNone(self.backend.ledger.request(near_expiry["request_id"]))
        self.backend.finish(next(iter(self.backend.works.values())), "expired")
        await asyncio.gather(*self.backend.tasks, return_exceptions=True)
        self.backend.gate.prepare.reset_mock()
        latest = self.request(5)
        with patch.object(self.backend.contexts, "begin", wraps=self.backend.contexts.begin) as begin:
            result = await self.backend.submit(latest)
            again = await self.backend.submit(latest)
            self.assertEqual((again["request_id"], again["delivery_id"]), (latest["request_id"], result["delivery_id"]))
            stale = self.request(4)
            with self.assertRaisesRegex(ProtocolError, "stale_admission"):
                await self.backend.submit(stale)
            self.assertIsNone(self.backend.ledger.request(stale["request_id"]))
            self.assertEqual(begin.call_count, 1)
            await self.wait_prepared(latest["request_id"])
            self.assertEqual(self.backend.gate.prepare.await_count, 1)
            self.now += 300
            self.assertFalse((await self.backend.submit(latest))["send_allowed"])
            self.assertEqual(begin.call_count, 1)
            self.assertEqual(self.backend.gate.prepare.await_count, 1)

    async def test_authenticated_classification_keeps_ledger_and_query_untouched(self):
        client = TestClient(TestServer(create_app(self.backend, "x"*32)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        headers = {"Authorization": "Bearer "+"x"*32, "X-Taki-Instance": "instance"}
        routes = {(route.method,route.resource.canonical) for route in client.server.app.router.routes()}
        for route in ("overview","requests","requests/{rid}","sources","notices","groups","query-metrics","model/proactive"):
            self.assertIn(("GET","/v1/admin/"+route), routes)
        for route in ("telemetry","model/proactive","model/proactive/probe","model/budget"):
            self.assertIn(("POST","/v1/admin/"+route), routes)
        for route in client.server.app.router.routes():
            if route.method == "HEAD":
                continue
            path = re.sub(r"\{[^}]+\}", "1", route.resource.canonical)
            for omitted, status in (("Authorization", 401), ("X-Taki-Instance", 403)):
                with self.subTest(method=route.method, path=path, omitted=omitted):
                    response = await client.request(route.method, path, headers={k:v for k,v in headers.items() if k != omitted})
                    self.assertEqual(response.status, status)
                    self.assertEqual((await response.json())["error"], "unauthorized" if status == 401 else "instance_mismatch")
        before = list(self.backend.ledger.db.iterdump())
        with patch.object(self.backend.contexts, "begin", side_effect=AssertionError("classification wrote context")):
            response = await client.post("/v1/classify", headers=headers, json={"body":"/帮助"})
            self.assertEqual(response.status, 200)
            self.assertTrue((await response.json())["recognized"])
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            response = await client.post("/v1/classify", headers=headers, data=b" "*32768+b"{}",
                                         skip_auto_headers={"Content-Type"})
            self.assertEqual(response.status, 413)
            response = await client.post("/v1/notices/claims", headers=headers, json={})
            self.assertEqual(response.status, 503)
            self.assertEqual((await response.json())["error"], "notifications_disabled")
        self.assertEqual(list(self.backend.ledger.db.iterdump()), before)
        self.backend.gate.prepare.assert_not_awaited()
        for invalid in ({}, {"body":"/帮助", "extra":1}, {"body":False}):
            response = await client.post("/v1/classify", headers=headers, json=invalid)
            self.assertEqual(response.status, 400)
            self.assertEqual((await response.json())["error"], "classify_shape")


    async def test_http_body_size_exception_and_gateway_epoch_on_chat_and_budget_writes(self):
        client = TestClient(TestServer(create_app(self.backend, "x"*32)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        headers = {"Authorization": "Bearer "+"x"*32, "X-Taki-Instance": "instance",
                   "X-Taki-Epoch": "epoch", "Content-Type":"application/json"}
        owner = Mock()
        owner.hermes_route.return_value = False
        owner.save_chat_settings.return_value = {"settings":{"hermes_enabled":False}}
        owner.save_budget.return_value = {"saved":True}
        with patch.object(self.backend, "model_runtime", SimpleNamespace(admin=owner)):
            chat = "/v1/admin/chat/groups/group1/settings"
            money = "/v1/admin/model/budget"
            for path in (chat, money):
                response = await client.post(path, headers={**headers, "X-Taki-Epoch":"old"}, json={})
                self.assertEqual((response.status, (await response.json())["error"]), (409,"ops_gateway_epoch"))
            owner.save_chat_settings.assert_not_called()
            owner.save_budget.assert_not_called()
            for path, limit in ((chat,131072), (money,32768)):
                for size in (limit-1,limit,limit+1):
                    body = b" "*(size-2) + b"{}"
                    response = await client.post(path, headers=headers, data=body)
                    self.assertEqual(response.status, 200 if size <= limit else 413, (path,size))
            self.assertEqual(owner.save_chat_settings.call_count, 2)
            self.assertEqual(owner.save_budget.call_count, 2)
            owner.save_chat_settings.assert_called_with("group1",{})
            owner.save_budget.assert_called_with({})

    async def test_http_epoch_controls_real_image_and_lookup_content(self):
        image = bytes.fromhex("89504e470d0a1a0a") + b"fixture"
        self.backend.gate.prepare.return_value = PreparedReply("private synthetic", image=image)
        raw = self.request(1)
        plan = await self.backend.submit(raw)
        await self.wait_prepared(raw["request_id"])
        client = TestClient(TestServer(create_app(self.backend, "x"*32)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        headers = {"Authorization":"Bearer "+"x"*32, "X-Taki-Instance":"instance"}
        for epoch in (None,"unknown","epoch"):
            current = headers if epoch is None else {**headers,"X-Taki-Epoch":epoch}
            state = await client.get("/v1/requests/"+raw["request_id"], headers=current)
            self.assertEqual(state.status,200)
            facts = await state.json()
            self.assertEqual(facts["send_allowed"], epoch=="epoch")
            self.assertEqual("kind" in facts["parts"][0], epoch=="epoch")
            data = await client.get("/v1/deliveries/"+plan["delivery_id"]+"/parts/0/image", headers=current)
            if epoch == "epoch":
                self.assertEqual((data.status,data.headers["Cache-Control"],data.content_type), (200,"no-store","image/png"))
                self.assertEqual(await data.read(), image)
            else:
                self.assertEqual((data.status, (await data.json())["error"]), (409,"inactive_delivery"))

    async def test_idle_lifetime_prunes_after_sixty_ticks_and_reads_do_not_prune(self):
        jobs = self.backend.operations
        jobs.clock = lambda: self.now
        jobs.register("fixture", lambda params: None, lambda params: {"code":"done"})
        item = await jobs.submit(dict(operation_id="a"*32, action="fixture", params={}))
        await jobs.worker
        self.now += 7*86400 + 1
        before = list(jobs.db.iterdump())
        self.assertEqual(jobs.listing()["items"][0]["id"], item["id"])
        self.assertEqual(jobs.detail(item["id"])["state"], "succeeded")
        self.assertEqual(before, list(jobs.db.iterdump()))
        flushes = []
        maintenance = []
        loop = asyncio.get_running_loop()
        cleaned = asyncio.Event()
        original_maintenance = jobs.housekeeping
        original_flush = jobs.flush_notices
        def flush():
            original_flush()
            flushes.append(1)
        def housekeeping():
            original_maintenance()
            maintenance.append(len(flushes))
            loop.call_soon_threadsafe(cleaned.set)
        async def fast_tick(seconds):
            await asyncio.sleep(0 if seconds == 1 else seconds)
        backend_asyncio = SimpleNamespace(**vars(asyncio))
        backend_asyncio.sleep = fast_tick
        with patch("ournotes_bot.application.backend.asyncio", backend_asyncio), \
                patch.object(jobs, "housekeeping", housekeeping), patch.object(jobs, "flush_notices", flush):
            client = TestClient(TestServer(create_app(self.backend,"x"*32)))
            await client.start_server()
            try:
                await asyncio.wait_for(cleaned.wait(), timeout=10)
                self.assertEqual(maintenance[0], 60)
                self.assertEqual(jobs.listing()["items"], [])
            finally:
                await client.close()

    async def test_unrelated_epoch_reads_only_facts_and_finished_event_requires_all_receipts(self):
        raw = self.request(1)
        plan = await self.backend.submit(raw)
        await self.wait_prepared(raw["request_id"])
        d = plan["delivery_id"]
        private = self.backend.lookup(raw["request_id"], "another-epoch")
        self.assertFalse(private["send_allowed"])
        self.assertTrue(all("text" not in part and "kind" not in part for part in private["parts"]))
        self.assertNotIn("synthetic answer", str(private))
        with self.assertRaisesRegex(ProtocolError, "inactive_delivery"):
            self.backend.image(d, "0", "another-epoch")
        base = dict(protocol=PROTOCOL, request_id=raw["request_id"], plan_version=1, gateway_epoch="epoch")
        finish = {**base, "event":"batch_finished", "part_id":"batch", "attempt_id":"none"}
        with self.assertRaisesRegex(ProtocolError, "batch_incomplete"):
            self.backend.apply_event(d, finish)
        part = {**base, "part_id":"0", "attempt_id":"attempt"}
        self.assertEqual(self.backend.apply_event(d, {**part, "event":"intent"})["permission"], "granted")
        ack = {**part, "event":"ack", "result":"success", "message_id":"platform-fact"}
        with self.assertRaises(ProtocolError):
            self.backend.apply_event(d, {**ack, "gateway_epoch":"someone-else"})
        self.assertEqual(self.backend.apply_event(d, ack)["status"], "finished")
        self.assertEqual(self.backend.apply_event(d, finish)["status"], "finished")
        self.assertEqual(self.backend.apply_event(d, finish)["status"], "finished")

    async def test_capacity_conflicts_and_expiry_keep_the_requested_status(self):
        raw = self.request(1)
        for field, value, reason in (("ready", False, "not_ready"), ("plan_capacity", 0, "plan_capacity"),
                                     ("byte_capacity", 0, "byte_capacity")):
            with patch.object(self.backend, field, value), self.assertRaises(ProtocolError) as rejected:
                await self.backend.submit(raw)
            self.assertEqual((rejected.exception.code, rejected.exception.status), (reason,503))
        with patch.object(self.backend.ledger, "request_capacity", 0), self.assertRaises(ProtocolError) as rejected:
            await self.backend.submit(raw)
        self.assertEqual((rejected.exception.code, rejected.exception.status), ("ledger_capacity",503))
        self.assertIsNone(self.backend.ledger.request(raw["request_id"]))
        await self.backend.submit(raw)
        with self.assertRaises(ProtocolError) as conflict:
            await self.backend.submit({**raw, "body":"/查曲"})
        self.assertEqual((conflict.exception.code, conflict.exception.status), ("request_conflict",409))
        with self.assertRaises(ProtocolError) as expired:
            await self.backend.submit(self.request(2, 298000))
        self.assertEqual((expired.exception.code, expired.exception.status), ("message_expired",409))

    async def test_upload_fallback_requires_the_current_pending_unattempted_image(self):
        self.backend.gate.prepare.return_value = PreparedReply("", pages=tuple(
            PreparedReply("captured-"+str(i), image=b"fixture image") for i in range(2)))
        raw = self.request(1)
        plan = await self.backend.submit(raw)
        await self.wait_prepared(raw["request_id"])
        delivery = plan["delivery_id"]
        event = dict(protocol=PROTOCOL, request_id=raw["request_id"], plan_version=1, gateway_epoch="epoch",
                     attempt_id="try", event="upload_failed", part_id="1")
        def apply(**updates):
            return self.backend.apply_event(delivery, {**event, **updates})
        with self.assertRaises(ProtocolError) as order:
            apply()
        self.assertEqual((order.exception.code, order.exception.status), ("part_order",409))
        apply(part_id="0", event="intent")
        with self.assertRaises(ProtocolError) as transition:
            apply(part_id="0")
        self.assertEqual((transition.exception.code, transition.exception.status), ("fallback_transition",409))
        for update, reason in (({"part_id":"missing"}, "attempt_mismatch"), ({"attempt_id":"wrong"}, "attempt_mismatch"),
                               ({"gateway_epoch":"wrong"}, "owner_epoch")):
            with self.subTest(update=update), self.assertRaises(ProtocolError) as rejected:
                apply(**{**dict(event="ack",part_id="0",result="success",message_id="receipt"), **update})
            self.assertEqual(rejected.exception.code, reason)
        apply(part_id="0", event="ack", result="success", message_id="receipt")
        applied = apply()
        fallback = applied["parts"][1]
        self.assertEqual(fallback["id"], "1:f")
        self.assertIn("captured-1", fallback["text"])
        self.assertEqual(apply()["parts"][1], fallback)
        self.assertFalse(any(p["attempt"] for p in self.backend.ledger.parts(delivery) if p["position"]==1))

    async def test_private_payload_and_images_stay_out_of_durable_ledger_after_ack_and_retire(self):
        raw = self.request(1)
        raw["body"] = "/查曲 private-body-only"
        context = QueryContext("private-context-only", (), 0, 1, ("private-version-only",""))
        self.backend.gate.prepare.return_value = PreparedReply("private-reply-only", context=context, image=b"\xff\xd8\xffprivate-image-only")
        result = await self.backend.submit(raw)
        await self.wait_prepared(raw["request_id"])
        delivery = result["delivery_id"]
        self.assertEqual(self.backend.image(delivery, "0", "epoch"), b"\xff\xd8\xffprivate-image-only")
        event = dict(protocol=PROTOCOL, request_id=raw["request_id"], plan_version=1,
                     gateway_epoch="epoch", part_id="0", attempt_id="try")
        self.backend.apply_event(delivery, {**event, "event":"intent"})
        self.backend.apply_event(delivery, {**event, "event":"ack", "result":"success", "message_id":"receipt-fact"})
        await self.backend.register("next")
        row, = self.backend.ledger.parts(delivery)
        self.assertEqual((row["receipt"],row["message"]), ("success","receipt-fact"))
        sql = "\n".join(self.backend.ledger.db.iterdump()).lower()
        for marker in ("private-body-only", "private-reply-only", "private-image-only", "private-context-only", "private-version-only"):
            self.assertNotIn(marker, sql)
            self.assertNotIn(marker.encode().hex(), sql)
        self.assertFalse(self.backend.lookup(raw["request_id"],"next")["send_allowed"])

    async def test_followup_binds_the_topic_at_admission_and_keeps_its_lock_until_ack_or_expiry(self):
        self.backend.reference_profiles = frozenset({"fixture"})
        query = QueryContext("fixture-topic", (), 0, 1, ("version",""))
        self.backend.gate.prepare.return_value = PreparedReply("文"*1600, image=b"photo", parse_origin="direct", context=query)
        for seq, termination in ((1,"ack"), (3,"expiry")):
            raw = self.request(seq)
            first = await self.backend.submit(raw)
            await self.wait_prepared(raw["request_id"])
            delivery = first["delivery_id"]
            base = dict(protocol=PROTOCOL, request_id=raw["request_id"], plan_version=1, gateway_epoch="epoch",
                        part_id="0", attempt_id="first")
            fallback = self.backend.apply_event(delivery, {**base,"event":"upload_failed"})
            base["part_id"] = fallback["parts"][0]["id"]
            self.backend.apply_event(delivery, {**base,"event":"intent"})
            self.backend.apply_event(delivery, {**base,"event":"ack","result":"success","message_id":"sent-"+str(seq)})
            await asyncio.gather(*self.backend.tasks)
            follow = {**self.request(seq+1), "body":"/继续", "trigger":"quoted_reply",
                      "reference":{"message_id":"sent-"+str(seq), "adapter_profile_version":"fixture"}}
            accepted = await self.backend.submit(follow)
            current = self.backend.works[accepted["delivery_id"]]
            self.assertIsNotNone(current.anchor)
            self.assertEqual((current.key,current.lineage), (current.anchor.key,current.anchor.lineage))
            await self.wait_prepared(follow["request_id"])
            self.assertTrue(current.lock_acquired)
            self.assertTrue(current.lock.locked())
            self.assertIs(current.lock, self.backend.contexts.lock(current.key))
            if termination == "ack":
                for part in self.backend.ledger.parts(current.delivery):
                    event = {**base, "request_id":follow["request_id"], "part_id":part["id"], "attempt_id":"last"}
                    self.backend.apply_event(current.delivery,{**event,"event":"intent"})
                    self.assertTrue(current.lock.locked())
                    self.backend.apply_event(current.delivery,{**event,"event":"ack","result":"success",
                                                              "message_id":"part-"+str(part["position"])})
            else:
                self.now += 300
                self.backend.expire()
            await asyncio.gather(*self.backend.tasks, return_exceptions=True)
            self.assertFalse(current.lock.locked())
            self.assertNotIn(current.delivery, self.backend.works)

    async def test_confirmed_long_fallback_preserves_complete_text_then_original_remaining_images(self):
        text = "甲" * 1600
        images = (b"picture-one", b"picture-two")
        query = QueryContext("captured-topic", (), 0, 1, ("version",""))
        pages = (PreparedReply(text, image=b"failed-picture", context=query),
                 PreparedReply("one", image=images[0], context=query),
                 PreparedReply("two", image=images[1], context=query))
        self.backend.gate.prepare.return_value = PreparedReply("", pages=pages, context=query, parse_origin="direct")
        request = self.request(1)
        plan = await self.backend.submit(request)
        await self.wait_prepared(request["request_id"])
        delivery = plan["delivery_id"]
        base = dict(protocol=PROTOCOL, request_id=request["request_id"], plan_version=1,
                    gateway_epoch="epoch", attempt_id="attempt", part_id="0")
        result = self.backend.apply_event(delivery, {**base,"event":"upload_failed"})
        notice = result["parts"][0]
        self.assertIn("/继续", notice["text"])
        self.assertFalse(self.backend.conversations.anchors)
        base["part_id"] = notice["id"]
        self.backend.apply_event(delivery, {**base,"event":"intent"})
        self.backend.apply_event(delivery, {**base,"event":"ack","result":"success","message_id":"sent"})
        follow = {**self.request(2), "body":"/继续"}
        continued = await self.backend.submit(follow)
        await self.wait_prepared(follow["request_id"])
        current = self.backend.works[continued["delivery_id"]]
        self.assertEqual([part.image for part in current.prepared], [None,None,*images], [part.text[:160] for part in current.prepared])
        parts = [part.text.removesuffix(part.context.text_progress) for part in current.prepared]
        self.assertEqual("".join(parts[:2]), text)
        self.assertEqual(parts[2:], ["one","two"])
        self.assertEqual(self.backend.gate.prepare.await_count, 1)

    async def test_uncertain_long_fallback_cannot_publish_continuation(self):
        text = "文" * 1600
        self.backend.gate.prepare.return_value = PreparedReply(text, image=b"fixture image", parse_origin="direct")
        raw = self.request(1)
        result = await self.backend.submit(raw)
        await self.wait_prepared(raw["request_id"])
        delivery = result["delivery_id"]
        base = dict(protocol=PROTOCOL, request_id=raw["request_id"], plan_version=1,
                    gateway_epoch="epoch", part_id="0", attempt_id="try")
        fallback = self.backend.apply_event(delivery, {**base, "event":"upload_failed"})
        part, = fallback["parts"]
        self.assertIn("/继续", part["text"])
        base["part_id"] = part["id"]
        self.backend.apply_event(delivery, {**base,"event":"intent"})
        self.backend.apply_event(delivery, {**base,"event":"ack","result":"uncertain","message_id":None})
        self.assertTrue(self.backend.ledger.has_unknown(delivery))
        self.assertFalse(self.backend.conversations.anchors)
        await asyncio.gather(*self.backend.tasks)
        self.assertFalse(self.backend.works)
        follow = {**self.request(2), "body":"/继续"}
        retry = await self.backend.submit(follow)
        for _ in range(100):
            retry = self.backend.lookup(follow["request_id"],"epoch")
            if retry["status"] != "preparing":
                break
            await asyncio.sleep(.005)
        self.assertNotIn(text[:32], str(retry["parts"]))
        self.assertEqual(self.backend.gate.prepare.await_count, 1)
        self.assertNotEqual(retry["status"], "preparing")

    async def test_notice_claim_intent_and_late_ack_remain_single_after_restart(self):
        reports = SimpleNamespace(store=NoticeStore(self.root/"notices.sqlite3","app"),
                                  project_root=self.root, source=self.root,
                                  _report=AsyncMock(return_value="synthetic changes"))
        gateway = NoticeGateway(self.backend, reports)
        common = dict(protocol=PROTOCOL, app_id="app", instance_id="instance", gateway_epoch="epoch")
        group = {**common, "group_id":"group1", "kind":"allow", "event_id":"join", "timestamp_ms":time.time()*1000, "ingress_seq":1}
        gateway.group(group)
        claim = {**common, "claim_request_id":"first", "limit":1, "scope":{"kind":"all","exclude_group_ids":[]}}
        with patch("ournotes_bot.application.notice_gateway.committed_notice", return_value=("a"*40,"b"*40)):
            original = await gateway.claims(claim)
            self.assertEqual(await gateway.claims(claim), original)
            with self.assertRaises(ProtocolError) as conflict:
                await gateway.claims({**claim, "limit":2})
            self.assertEqual((conflict.exception.code, conflict.exception.status), ("notice_conflict",409))
            one, = original["claims"]
            self.assertEqual((await gateway.claims({**claim,"claim_request_id":"other"}))["claims"], [])
            event = {**common, "claim_id":one["claim_id"], "group_version":one["group_version"], "attempt_id":"try"}
            intent = {**event, "event":"intent", "event_id":"start"}
            notice_id = one["notice_id"]
            with self.assertRaisesRegex(ProtocolError, "notice_shape"):
                gateway.event(notice_id, {k:v for k,v in intent.items() if k != "attempt_id"})
            self.assertEqual(gateway.event(notice_id, intent), {"permission":"granted"})
            self.assertEqual(gateway.event(notice_id, intent), {"permission":"existing"})
            with self.assertRaises(ProtocolError) as conflict:
                gateway.event(notice_id, {**intent, "attempt_id":"other"})
            self.assertEqual((conflict.exception.code, conflict.exception.status), ("notice_conflict",409))
            restored = NoticeGateway(self.backend, reports)
            with closing(reports.store.connect()) as db:
                state = db.execute("SELECT status,attempt FROM gateway_notice_claims").fetchone()
                self.assertEqual(tuple(state), ("uncertain","try"))
            self.assertEqual((await restored.claims({**claim,"claim_request_id":"after-restart"}))["claims"], [])
            ack = {**event,"event":"ack","event_id":"receipt","result":"success","message_id":"platform-fact"}
            for key in ("attempt_id", "result", "message_id"):
                with self.subTest(key=key), self.assertRaisesRegex(ProtocolError, "notice_shape"):
                    restored.event(notice_id, {k:v for k,v in ack.items() if k != key})
            self.assertEqual(restored.event(notice_id, ack), {"recorded":True})
            self.assertEqual(restored.event(notice_id, ack), {"recorded":True})
            with closing(reports.store.connect()) as db:
                facts = db.execute("SELECT status,receipt FROM notices").fetchall()
                self.assertEqual([tuple(row) for row in facts], [("sent","platform-fact")])
            self.assertEqual((await restored.claims({**claim,"claim_request_id":"after-receipt"}))["claims"], [])

    async def test_new_group_revocation_invalidates_old_claim_permission(self):
        reports = SimpleNamespace(store=NoticeStore(self.root/"notices.sqlite3","app"),
                                  project_root=self.root, source=self.root,
                                  _report=AsyncMock(return_value="synthetic changes"))
        gateway = NoticeGateway(self.backend, reports)
        common = dict(protocol=PROTOCOL, app_id="app", instance_id="instance", gateway_epoch="epoch")
        group = dict(group_id="group1", timestamp_ms=time.time()*1000, ingress_seq=1, kind="allow", event_id="allow")
        gateway.group({**common, **group})
        claim = {**common, "claim_request_id":"first", "limit":1, "scope":{"kind":"selected","group_ids":["group1"]}}
        with patch("ournotes_bot.application.notice_gateway.committed_notice", return_value=("a"*40,"b"*40)):
            one, = (await gateway.claims(claim))["claims"]
            gateway.group({**common, **group, "ingress_seq":2, "kind":"reject", "event_id":"revoke"})
            permit = {**common,"event":"permission","event_id":"old","claim_id":one["claim_id"],
                      "group_version":one["group_version"],"allowed":True,"observed_at_ms":time.time()*1000}
            for key in ("allowed", "observed_at_ms"):
                with self.subTest(key=key), self.assertRaisesRegex(ProtocolError, "notice_shape"):
                    gateway.event(one["notice_id"], {k:v for k,v in permit.items() if k != key})
            with self.assertRaisesRegex(ProtocolError, "group_changed"):
                gateway.event(one["notice_id"], permit)
            with closing(reports.store.connect()) as db:
                self.assertEqual(db.execute("SELECT allowed FROM groups").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM notices").fetchone()[0], 0)
