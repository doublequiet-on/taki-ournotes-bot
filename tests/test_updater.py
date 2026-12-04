"""Updater tests never connect to QQ, install tasks, or stop actual processes."""
import importlib.util
import base64
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import subprocess
import unittest
import asyncio
from types import SimpleNamespace
from unittest.mock import patch, Mock, AsyncMock

from ournotes_bot.ai_client import ModelResponse
from ournotes_bot.update_notice import NoticeStore, UpdateNotifier, committed_notice

SPEC = importlib.util.spec_from_file_location("taki_updater", Path(__file__).resolve().parents[1] / "scripts/update_bot.py")
u = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(u)
A, B = "a" * 40, "b" * 40


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.up = u.Updater(self.root)
        self.up.event = Mock()

    def test_corrupt_state_fails_closed(self):
        self.up.state_file.write_text("{broken", encoding="utf-8")
        with self.assertRaises(u.Paused):
            u.read_json(self.up.state_file)

    def test_saved_git_path_works_without_terminal_path(self):
        git = self.root / "git.exe"
        git.touch()
        u.atomic_json(self.up.folder / "settings.json", {"git_executable": str(git)})
        with patch.object(u.shutil, "which", return_value=None):
            self.assertEqual(self.up.git_path(), str(git))
            git.unlink()
            with self.assertRaises(u.Paused):
                self.up.git_path()

    def test_atomic_state_and_exclusive_lock(self):
        u.atomic_json(self.up.state_file, {"active": A})
        self.assertEqual(u.read_json(self.up.state_file), {"active": A})
        with u.exclusive(self.up.folder / "lock"):
            with self.assertRaises(u.Paused):
                with u.exclusive(self.up.folder / "lock"):
                    self.fail("must not acquire twice")
        with u.exclusive(self.up.folder / "lock"):
            pass

    def test_validation_environment_drops_credentials(self):
        with patch.dict(os.environ, {"QQ_APP_SECRET": "SECRET", "AI_API_KEY": "SECRET",
                                     "X_BEARER_TOKEN": "SECRET", "OURNOTES_CACHE_FILE": "PRIVATE",
                                     "PYTHONPATH": "PRIVATE"}):
            env = u.validation_env()
        self.assertNotIn("SECRET", env.values())
        self.assertNotIn("PRIVATE", env.values())
        self.assertEqual(env["QQ_APP_SECRET"], "")

    def test_ci_requires_exact_sha_and_both_jobs(self):
        run = {"id": 7, "head_sha": B, "event": "push", "head_branch": "main",
               "status": "completed", "conclusion": "success", "run_attempt": 2}
        jobs = [{"name": f"test-and-package ({v})", "conclusion": "success"} for v in ("3.10", "3.12")]
        get = Mock(side_effect=[{"workflow_runs": [run]}, {"jobs": jobs}])
        self.assertTrue(u.ci_passed(B, get))
        self.assertIn("/attempts/2/jobs", get.call_args.args[0])
        self.assertFalse(u.ci_passed(A, Mock(return_value={"workflow_runs": [run]})))
        self.assertFalse(u.ci_passed(B, Mock(side_effect=[{"workflow_runs": [run]}, {"jobs": jobs[:1]}])))

    def test_ci_latest_failed_run_blocks_older_success(self):
        common = {"head_sha": B, "event": "push", "head_branch": "main", "status": "completed"}
        get = Mock(return_value={"workflow_runs": [dict(common, id=1, conclusion="success"),
                                                   dict(common, id=2, conclusion="failure")]})
        self.assertFalse(u.ci_passed(B, get))
        self.assertEqual(get.call_count, 1)

    def test_archive_rejects_escape_links_and_runtime_data(self):
        for name, kind in [("../outside", tarfile.REGTYPE), ("/outside", tarfile.REGTYPE),
                           ("src/link", tarfile.SYMTYPE), (".env", tarfile.REGTYPE),
                           ("data/cache.json", tarfile.REGTYPE), ("a\\b", tarfile.REGTYPE)]:
            with self.subTest(name=name):
                blob = io.BytesIO()
                with tarfile.open(fileobj=blob, mode="w") as archive:
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    archive.addfile(entry)
                with self.assertRaises(u.Paused):
                    u.extract_snapshot(blob.getvalue(), self.root / "extract")

    def test_archive_accepts_example_and_aliases(self):
        blob = io.BytesIO()
        with tarfile.open(fileobj=blob, mode="w") as archive:
            for name in (".env.example", "data/.gitkeep", "query_aliases.json"):
                entry = tarfile.TarInfo(name)
                entry.size = 2
                archive.addfile(entry, io.BytesIO(b"{}"))
        u.extract_snapshot(blob.getvalue(), self.root / "extract")
        self.assertEqual((self.root / "extract/query_aliases.json").read_bytes(), b"{}")

    def test_dirty_worktree_never_fetches_or_stops(self):
        self.up.git = Mock(side_effect=["main", " M src/file.py"])
        self.up.prepare = Mock()
        with patch.object(u, "stop") as stop:
            with self.assertRaises(u.Paused):
                self.up.once()
            stop.assert_not_called()
        self.up.prepare.assert_not_called()
        self.assertEqual(self.up.git.call_count, 2)

    def configured(self):
        state = {"active": {"sha": A}, "rejected": None}
        u.atomic_json(self.up.state_file, state)
        self.up.clean = Mock(return_value=A)
        self.up.validate_release = Mock()
        self.up.git = Mock(side_effect=["", B, ""])
        self.up.start = Mock()
        self.up.prepare = Mock(return_value={"sha": B})
        return state

    def test_rejected_commit_is_not_retried(self):
        state = self.configured()
        state["rejected"] = B
        u.atomic_json(self.up.state_file, state)
        with patch.object(u, "processes", return_value=[{}]), patch.object(u, "ci_passed") as ci:
            with self.assertRaises(u.Paused):
                self.up.once()
        ci.assert_not_called()
        self.up.prepare.assert_not_called()

    def test_pending_ci_and_check_only_do_not_deploy(self):
        self.configured()
        self.up.deploy = Mock()
        with patch.object(u, "processes", return_value=[{}]), patch.object(u, "ci_passed", return_value=False):
            with self.assertRaises(u.Paused):
                self.up.once()
        self.up.prepare.assert_not_called()
        self.up.git = Mock(side_effect=["", B, ""])
        with patch.object(u, "ci_passed", return_value=True):
            self.up.once(check=True)
        self.up.start.assert_not_called()
        self.up.deploy.assert_not_called()

    def test_build_failure_does_not_stop_live_bot(self):
        self.configured()
        self.up.prepare.side_effect = TimeoutError("SECRET")
        with patch.object(u, "processes", return_value=[{}]), patch.object(u, "ci_passed", return_value=True), patch.object(u, "stop") as stop:
            with self.assertRaises(u.Paused) as error:
                self.up.once()
        stop.assert_not_called()
        self.assertNotIn("SECRET", str(error.exception))
        self.assertEqual(u.read_json(self.up.state_file)["rejected"], B)

    def test_start_failure_rolls_back_without_rewinding_git_or_data(self):
        state = self.configured()
        quota = self.root / "data/ai-quota.json"
        quota.write_text('{"used":42}', encoding="utf-8")
        self.up.start.side_effect = [u.Paused("failed"), None]
        with patch.object(u, "stop") as stop:
            with self.assertRaises(u.Paused):
                self.up.deploy({"sha": B}, state["active"], state, A)
        self.assertEqual(stop.call_count, 2)
        self.assertEqual(self.up.start.call_args.args[0]["sha"], A)
        self.up.git.assert_not_called()
        self.assertEqual(quota.read_text(), '{"used":42}')
        self.assertFalse(self.up.journal.exists())
        self.assertEqual(u.read_json(self.up.state_file)["active"]["sha"], A)

    def test_success_only_fast_forwards_after_ready(self):
        state = self.configured()
        self.up.git = Mock()
        with patch.object(u, "stop"):
            self.up.deploy({"sha": B}, state["active"], state, A)
        self.up.git.assert_called_once_with("merge", "--ff-only", "--no-overwrite-ignore", B)
        self.assertEqual(u.read_json(self.up.state_file)["active"]["sha"], B)

    def test_interrupted_transaction_restores_before_fetch(self):
        state = self.configured()
        u.atomic_json(self.up.journal, {"previous": state["active"], "candidate": {"sha": B}, "old_state": state})
        with patch.object(u, "stop"):
            self.up.once()
        self.up.git.assert_not_called()
        self.up.start.assert_called_once_with(state["active"])

    def test_start_only_reuses_existing_instance(self):
        self.configured()
        with patch.object(u, "processes", return_value=[{}]):
            self.up.once(start_only=True)
        self.up.start.assert_not_called()
        self.up.git.assert_not_called()

    def test_changed_head_cancels_switch(self):
        state = self.configured()
        self.up.clean.return_value = B
        with patch.object(u, "stop") as stop:
            with self.assertRaises(u.Paused):
                self.up.deploy({"sha": B}, state["active"], state, A)
        stop.assert_not_called()

    def test_process_selection_excludes_feed_and_other_checkout(self):
        rows = [dict(ProcessId=1, ParentProcessId=0, ExecutablePath=str(self.root / ".venv/Scripts/python.exe"),
                     CommandLine="legacy"),
                dict(ProcessId=2, ParentProcessId=1, ExecutablePath="base-python", CommandLine="legacy"),
                dict(ProcessId=3, ParentProcessId=0, ExecutablePath="pythonw", CommandLine="feed")]
        decode = lambda cmd: ["python", "-m", "ournotes_bot.main", "bot"] if cmd == "legacy" else ["python", "feed.py"]
        with patch.object(u, "windows_processes", return_value=rows), patch.object(u, "argv_windows", side_effect=decode):
            self.assertEqual([p["ProcessId"] for p in u.processes(self.root)], [1, 2])
            rows.append(dict(rows[0], ProcessId=4))
            with self.assertRaises(u.Paused):
                u.processes(self.root)

    def test_unknown_query_process_blocks_start(self):
        row = dict(ProcessId=6, ParentProcessId=0, ExecutablePath="unrelated-python", CommandLine="query")
        with patch.object(u, "windows_processes", return_value=[row]), patch.object(u, "argv_windows", return_value=["python", "-m", "ournotes_bot.main", "bot"]):
            with self.assertRaises(u.Paused):
                u.processes(self.root)

    def test_runtime_uses_separate_unlimited_task(self):
        python = self.root / "python.exe"
        python.with_name("pythonw.exe").touch()
        with patch.object(u, "run") as command:
            u.launch_runtime(self.root, {"python": str(python), "source": str(self.root / "source")}, "c" * 32)
        args = command.call_args.args[0]
        script = base64.b64decode(args[-1]).decode("utf-16-le")
        self.assertIn("Taki-OurNotes-Runtime", script)
        self.assertIn("([TimeSpan]::Zero)", script)
        self.assertIn("-LogonType Interactive -RunLevel Limited", script)
        self.assertNotIn("QQ_APP_SECRET", script)

    def test_git_snapshot_and_fast_forward_protect_ignored_file(self):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args], cwd=self.root, stderr=subprocess.DEVNULL).decode().strip()
        git("init", "-b", "main")
        (self.root / ".gitignore").write_text("data/\nlocal.txt\n", encoding="utf-8")
        git("add", ".gitignore")
        git("commit", "-m", "base")
        base = git("rev-parse", "HEAD")
        git("switch", "-c", "candidate")
        (self.root / "local.txt").write_text("incoming", encoding="utf-8")
        git("add", "-f", "local.txt")
        git("commit", "-m", "candidate")
        target = git("rev-parse", "HEAD")
        git("switch", "main")
        (self.root / "local.txt").write_text("private", encoding="utf-8")
        release = self.up.snapshot(target)
        self.assertEqual((Path(release["source"]) / "local.txt").read_text(), "incoming")
        with self.assertRaises(u.Paused):
            self.up.git("merge", "--ff-only", "--no-overwrite-ignore", target)
        self.assertEqual(git("rev-parse", "HEAD"), base)
        self.assertEqual((self.root / "local.txt").read_text(), "private")


class UpdateNoticeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "data/updater/releases/candidate/source"
        self.source.mkdir(parents=True)
        self.previous_source = self.root / "data/updater/releases/previous/source"
        self.previous_source.mkdir(parents=True)
        self.state_path = self.root / "data/updater/state.json"
        self.state = {"active": {"sha": B, "source": str(self.source)},
                      "previous": {"sha": A, "source": str(self.previous_source)}, "rejected": None}
        u.atomic_json(self.state_path, self.state)
        from ournotes_bot.application.notice_reports import release_facts
        self._original_facts = release_facts
        facts = patch("ournotes_bot.application.notice_reports.release_facts",
                      side_effect=lambda _root, _previous, revision:
                      json.dumps({"提交标题": revision}))
        self.addCleanup(facts.stop)
        facts.start()
        self.client = Mock()
        self.client.request.side_effect = lambda _system, query, **_kwargs: ModelResponse(
            {"notice": "Taki 更新：" + json.loads(query)["提交标题"][:8]}, {})
        self.notifier = self.worker()
        self.http = SimpleNamespace(request=AsyncMock(side_effect=self.respond))
        self.api = SimpleNamespace(_http=self.http)

    def worker(self):
        worker = UpdateNotifier(self.root, self.root / "data/update-notices.sqlite3", "app", self.source,
                                self.client)
        worker._pace = AsyncMock()
        return worker

    @staticmethod
    async def respond(route, **kwargs):
        return {"allow_proactive_msg": True} if route.method == "GET" else {"id": "receipt"}

    def posts(self):
        return [call for call in self.http.request.await_args_list if call.args[0].method == "POST"]

    async def test_commit_gate_blocks_candidate_transaction_and_rollback(self):
        self.notifier.observe("group")
        journal = self.root / "data/updater/transaction.json"
        journal.write_text("{}")
        await self.notifier.deliver(self.api)
        self.http.request.assert_not_called()
        journal.unlink()
        for state in (
            {**self.state, "active": {"sha": A, "source": str(self.root / "old")}},
            {**self.state, "rejected": A},
            {**self.state, "previous": None},
        ):
            with self.subTest(state=state):
                u.atomic_json(self.state_path, state)
                await self.notifier.deliver(self.api)
                self.http.request.assert_not_called()
        u.atomic_json(self.state_path, self.state)
        await self.notifier.deliver(self.api)
        self.assertEqual(len(self.posts()), 1)

    async def test_once_per_group_revision_across_concurrency_and_restart(self):
        for gid in ("one", "two"):
            self.notifier.observe(gid)
        await asyncio.gather(self.notifier.deliver(self.api), self.notifier.deliver(self.api))
        await self.worker().deliver(self.api)
        self.assertEqual(len(self.posts()), 2)
        self.assertEqual(self.client.request.call_count, 1)
        for call in self.posts():
            self.assertEqual(call.kwargs["retry_time"], 2)
            self.assertEqual(call.kwargs["json"], {"msg_type": 0, "content": "Taki 更新：bbbbbbbb"})
        self.state["active"]["sha"] = "c" * 40
        u.atomic_json(self.state_path, self.state)
        await self.worker().deliver(self.api)
        self.assertEqual(len(self.posts()), 4)
        self.assertEqual(self.client.request.call_count, 2)
        self.assertEqual(self.posts()[-1].kwargs["json"]["content"], "Taki 更新：cccccccc")
        other_app = NoticeStore(self.notifier.data_file, "other-app")
        self.assertEqual(other_app.pending(B), [])

    async def test_no_api_key_does_not_announce(self):
        self.notifier.observe("group")
        self.notifier.ai_client = None
        await self.notifier.deliver(self.api)
        self.http.request.assert_not_called()

    async def test_missing_model_reuses_only_completed_same_revision(self):
        self.notifier.ai_client = None
        self.notifier.observe("group")
        store = self.notifier.store
        store.reserve_report(A)
        store.finish_report(A, "ready", "上一版公告")
        await self.notifier.deliver(self.api)
        self.assertIsNone(store.report(B))
        self.http.request.assert_not_called()

        store.reserve_report(B)
        await self.notifier.deliver(self.api)
        self.http.request.assert_not_called()
        store.finish_report(B, "ready", "本版公告")
        await self.notifier.deliver(self.api)
        self.assertEqual([c.kwargs["json"]["content"] for c in self.posts()], ["本版公告"])
        self.client.request.assert_not_called()

    async def test_worker_continues_after_error_and_group_observation_is_best_effort(self):
        with patch.object(self.notifier.store, "observe", side_effect=OSError("private input")), \
             self.assertLogs("ournotes_bot.application.notice_reports", level="ERROR") as logs:
            self.notifier.observe("test-group")
        self.assertIn("OSError", " ".join(logs.output))
        self.assertNotIn("private input", " ".join(logs.output))

        deliver = AsyncMock(side_effect=[OSError("private input"), None])
        with patch.object(self.notifier, "deliver", deliver), \
             patch("ournotes_bot.update_notice.asyncio.sleep", side_effect=[None, asyncio.CancelledError]) as sleep, \
             self.assertLogs("ournotes_bot.update_notice", level="ERROR") as worker_logs:
            with self.assertRaises(asyncio.CancelledError):
                await self.notifier.run(self.api)
        self.assertEqual(deliver.await_count, 2)
        self.assertEqual([call.args for call in sleep.await_args_list], [(30,), (30,)])
        self.assertIn("OSError", " ".join(worker_logs.output))
        self.assertNotIn("private input", " ".join(worker_logs.output))

    async def test_notice_length_limit_is_measured_after_whitespace_normalization(self):
        self.client.request.side_effect = None
        for value, expected in (("喜" * 120, "喜" * 120), ("好   消息", "好 消息"),
                                ("喜" * 121, None), (42, None)):
            with self.subTest(value=value):
                self.client.request.return_value = ModelResponse({"notice": value}, {})
                if expected is None:
                    with self.assertRaises(ValueError):
                        self.notifier._generate_report(A, B)
                else:
                    self.assertEqual(self.notifier._generate_report(A, B), expected)

    async def test_deployment_change_while_waiting_stops_old_notice(self):
        self.notifier.observe("group")
        self.notifier.store.reserve_report(B)
        self.notifier.store.finish_report(B, "ready", "本版公告")
        journal = self.root / "data/updater/transaction.json"
        for stage in ("report", "permission", "last_pace"):
            with self.subTest(stage=stage):
                self.http.request.reset_mock()
                worker = self.worker()

                async def report(*args):
                    if stage == "report":
                        journal.write_text("{}")
                    return "本版公告"

                async def request(route, **kwargs):
                    if stage == "permission":
                        journal.write_text("{}")
                    return await self.respond(route, **kwargs)

                async def pace():
                    if stage == "last_pace" and self.http.request.await_count:
                        journal.write_text("{}")

                self.http.request.side_effect = request
                with patch.object(worker, "_report", side_effect=report), patch.object(worker, "_pace", side_effect=pace):
                    await worker.deliver(self.api)
                self.assertTrue(journal.is_file())
                self.assertEqual(self.posts(), [])
                self.assertEqual([g[0] for g in worker.store.pending(B)], ["group"])
                journal.unlink()

    async def test_delivery_records_attempt_before_network_and_checks_receipt_type(self):
        receipts = {"none": None, "empty": "", "number": 1, "ok": "receipt", "error": None}
        for gid in receipts:
            self.notifier.observe(gid)
        store = self.notifier.store

        def record(gid):
            from contextlib import closing
            with closing(store.connect()) as db:
                return db.execute("SELECT status,receipt FROM notices WHERE app=? AND gid=? AND revision=?",
                                  (store.app_id, gid, B)).fetchone()

        async def respond(route, **kwargs):
            if route.method == "GET":
                return {"allow_proactive_msg": True}
            gid = route.url.split("/")[-2]
            self.assertEqual(record(gid), ("sending", ""))
            if gid == "error":
                raise OSError("offline")
            return {"id": receipts[gid]}

        self.http.request.side_effect = respond
        with self.assertLogs("ournotes_bot.update_notice", level="WARNING"):
            await self.notifier.deliver(self.api)
        self.assertEqual(record("ok"), ("sent", "receipt"))
        self.assertEqual(record("error"), ("failed", ""))
        for gid in ("none", "empty", "number"):
            self.assertEqual(record(gid), ("uncertain", ""))
        await self.worker().deliver(self.api)
        self.assertEqual(len(self.posts()), len(receipts))

    async def test_repeated_generated_text_does_not_broadcast(self):
        self.notifier.observe("group")
        await self.notifier.deliver(self.api)
        self.state["previous"]["sha"] = B
        self.state["active"]["sha"] = "c" * 40
        u.atomic_json(self.state_path, self.state)
        self.client.request.side_effect = None
        self.client.request.return_value = ModelResponse({"notice": "Taki 更新：bbbbbbbb"}, {})
        with self.assertLogs("ournotes_bot.application.notice_reports", level="ERROR"):
            await self.worker().deliver(self.api)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.client.request.call_count, 2)

    async def test_internal_release_copy_is_rejected_before_sending(self):
        self.notifier.observe("group")
        self.client.request.side_effect = None
        self.client.request.return_value = ModelResponse(
            {"notice": "使用现有 DeepSeek API 配置，依据提交标题、变动文件和更新日志生成公告。"}, {})
        with self.assertLogs("ournotes_bot.application.notice_reports", level="ERROR"):
            await self.notifier.deliver(self.api)
        self.http.request.assert_not_called()
        self.assertEqual(self.notifier.store.report(B)[0], "failed")

    async def test_internal_only_release_is_skipped(self):
        self.notifier.observe("group")
        self.client.request.side_effect = None
        self.client.request.return_value = ModelResponse({"notice": ""}, {})
        await self.notifier.deliver(self.api)
        self.http.request.assert_not_called()
        self.assertEqual(self.notifier.store.report(B)[0], "skipped")
        await self.worker().deliver(self.api)
        self.assertEqual(self.client.request.call_count, 1)

    async def test_short_group_facing_copy_is_sent_without_heading(self):
        self.notifier.observe("group")
        self.client.request.side_effect = None
        self.client.request.return_value = ModelResponse(
            {"notice": "【更新公告】\n群公告现在更简短，重点说清大家能用到的变化。"}, {})
        await self.notifier.deliver(self.api)
        self.assertEqual(self.posts()[0].kwargs["json"]["content"],
                         "群公告现在更简短，重点说清大家能用到的变化。")

    async def test_group_permission_removal_and_out_of_order_events(self):
        for gid in ("removed", "disabled", "enabled"):
            self.notifier.observe(gid, event="add", timestamp=10)
        self.notifier.observe("removed", event="remove", timestamp=30)
        self.notifier.observe("removed", event="add", timestamp=20)
        self.notifier.observe("removed")
        self.notifier.observe("disabled", event="reject", timestamp=30)
        self.notifier.observe("disabled", event="allow", timestamp=20)
        self.notifier.observe("disabled")
        async def respond(route, **kwargs):
            if route.method == "GET":
                return {"allow_proactive_msg": not route.url.endswith("/disabled/bot_state")}
            return {"id": "receipt"}
        self.http.request.side_effect = respond
        await self.notifier.deliver(self.api)
        self.assertEqual(len(self.posts()), 1)
        self.assertIn("/enabled/messages", self.posts()[0].args[0].url)
        # A newly observed permission change wins against an in-flight stale GET.
        self.notifier.observe("race")
        async def race(route, **kwargs):
            self.notifier.observe("race", event="reject", timestamp=100)
            return {"allow_proactive_msg": True}
        self.http.request.side_effect = race
        await self.notifier.deliver(self.api)
        self.assertEqual(len(self.posts()), 1)

    async def test_whitelist_only_permission_endpoint_uses_true_proactive_post(self):
        self.notifier.observe("unknown")
        self.notifier.observe("disabled", event="reject", timestamp=10)
        async def respond(route, **kwargs):
            if route.method == "GET":
                raise RuntimeError("11253: private response")
            return {"id": "receipt"}
        self.http.request.side_effect = respond
        await self.notifier.deliver(self.api)
        self.assertEqual(len(self.posts()), 1)
        self.assertIn("/unknown/messages", self.posts()[0].args[0].url)
        self.assertNotIn("msg_id", self.posts()[0].kwargs["json"])
        self.assertNotIn("event_id", self.posts()[0].kwargs["json"])

    async def test_uncertain_sends_do_not_repeat_or_block_other_groups(self):
        for gid in ("a-timeout", "b-no-receipt", "c-ok"):
            self.notifier.observe(gid)
        async def respond(route, **kwargs):
            if route.method == "GET":
                return {"allow_proactive_msg": True}
            if "/a-timeout/" in route.url:
                raise TimeoutError("secret-response")
            return None if "/b-no-receipt/" in route.url else {"id": "receipt"}
        self.http.request.side_effect = respond
        with self.assertLogs("ournotes_bot.update_notice", level="WARNING") as logs:
            await self.notifier.deliver(self.api)
        self.assertNotIn("secret-response", " ".join(logs.output))
        await self.worker().deliver(self.api)
        self.assertEqual(len(self.posts()), 3)
        self.notifier.observe("d-interrupted")
        async def interrupted(route, **kwargs):
            if route.method == "GET":
                return {"allow_proactive_msg": True}
            raise asyncio.CancelledError()
        self.http.request.side_effect = interrupted
        with self.assertRaises(asyncio.CancelledError):
            await self.notifier.deliver(self.api)
        self.http.request.side_effect = self.respond
        await self.worker().deliver(self.api)
        self.assertEqual(len(self.posts()), 4)

    async def test_bad_state_report_and_storage_fail_without_sending(self):
        self.notifier.observe("group")
        self.state_path.write_text("{broken")
        with self.assertRaises(ValueError):
            await self.notifier.deliver(self.api)
        u.atomic_json(self.state_path, self.state)
        self.client.request.side_effect = None
        self.client.request.return_value = ModelResponse({"notice": "x" * 351}, {})
        with self.assertLogs("ournotes_bot.application.notice_reports", level="ERROR"):
            await self.notifier.deliver(self.api)
        await self.worker().deliver(self.api)
        self.assertEqual(self.client.request.call_count, 1)
        self.notifier.data_file.write_bytes(b"broken database")
        with self.assertRaises(Exception):
            await self.worker().deliver(self.api)
        self.http.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class NoticeGatewayTests(UpdateNoticeTests):
    """Shared schema and actual claim/intent/ACK state transitions, no platform calls."""
    def setUp(self):
        super().setUp()
        from ournotes_bot.application.notice_gateway import NoticeGateway
        self.epoch = 'gateway-one'
        self.backend = SimpleNamespace(instance_id='test', app_id='app', ready=True, closing=False,
            ledger=SimpleNamespace(active=lambda epoch: epoch == self.epoch))
        self.gateway = NoticeGateway(self.backend, self.notifier)
        self.serial = 0

    def base(self, **values):
        from ournotes_bot.application.backend_protocol import PROTOCOL
        if 'claim_request_id' in values and 'scope' not in values:
            values['scope']={'kind':'all','exclude_group_ids':[]}
        return dict(protocol=PROTOCOL,instance_id='test',app_id='app',gateway_epoch=self.epoch,**values)

    def group(self, kind='discover', stamp=None):
        self.serial += 1
        import time
        return self.gateway.group(self.base(event_id=str(self.serial),group_id='group',kind=kind,
            timestamp_ms=stamp if stamp is not None else time.time()*1000,ingress_seq=self.serial))

    async def claim(self):
        self.serial += 1
        return await self.gateway.claims(self.base(claim_request_id=str(self.serial),limit=1))

    def event(self, claim, kind, **values):
        self.serial += 1
        return self.gateway.event(claim['notice_id'],self.base(claim_id=claim['claim_id'],event_id=str(self.serial),
            event=kind,group_version=claim['group_version'],**values))

    async def test_gateway_revoke_during_permission_and_after_claim(self):
        import time
        from ournotes_bot.application.backend_protocol import ProtocolError
        self.group(); c=(await self.claim())['claims'][0]
        self.group('reject')
        with self.assertRaisesRegex(ProtocolError,'group_changed'):
            self.event(c,'permission',allowed=True,observed_at_ms=time.time()*1000)
        with self.assertRaisesRegex(ProtocolError,'group_changed'):
            self.event(c,'intent',attempt_id='a')
        self.assertEqual(self.notifier.store.pending(B)[0][1],0)

    async def test_gateway_intent_once_ack_retry_and_old_reader_rollback(self):
        self.group(); c=(await self.claim())['claims'][0]
        body=self.base(claim_id=c['claim_id'],event_id='intent',event='intent',group_version=c['group_version'],attempt_id='a')
        self.assertEqual(self.gateway.event(c['notice_id'],body)['permission'],'granted')
        self.assertEqual(self.gateway.event(c['notice_id'],body)['permission'],'existing')
        self.assertFalse(self.notifier.store.reserve('group',B))
        ack={**body,'event_id':'ack','event':'ack','result':'success','message_id':'receipt'}
        self.gateway.event(c['notice_id'],ack);self.gateway.event(c['notice_id'],ack)
        self.assertEqual((await self.claim())['claims'],[])
        await self.worker().deliver(self.api)
        self.assertEqual(len(self.posts()),0)

    async def test_gateway_restart_unknown_send_never_reclaimed_late_ack_recorded(self):
        from ournotes_bot.application.notice_gateway import NoticeGateway
        self.group(); c=(await self.claim())['claims'][0]
        self.event(c,'intent',attempt_id='a')
        self.gateway=NoticeGateway(self.backend,self.notifier)
        self.assertEqual((await self.claim())['claims'],[])
        self.event(c,'ack',attempt_id='a',result='success',message_id='late')
        self.assertEqual(self.notifier.store.pending(B),[])

    async def test_gateway_reload_claim_without_send_can_be_reclaimed(self):
        from ournotes_bot.application.backend_protocol import ProtocolError
        self.group(); c=(await self.claim())['claims'][0]
        self.epoch='gateway-two'
        new=(await self.claim())['claims'][0]
        self.assertNotEqual(c['claim_id'],new['claim_id'])
        with self.assertRaises(ProtocolError): self.event(c,'intent',attempt_id='old')
        self.assertEqual(self.event(new,'intent',attempt_id='new')['permission'],'granted')

    async def test_gateway_deployment_gate_and_same_claim_request(self):
        self.group()
        (self.root/'data/updater/transaction.json').write_text('{}')
        self.assertEqual((await self.claim())['claims'],[])
        (self.root/'data/updater/transaction.json').unlink()
        request=self.base(claim_request_id='stable',limit=1)
        first=await self.gateway.claims(request)
        self.assertEqual(await self.gateway.claims(request),first)
        self.assertEqual(self.client.request.call_count,1)

    async def test_gateway_claim_allowlist_filters_before_limit_and_retains_idempotency(self):
        import time
        from ournotes_bot.application.backend_protocol import ProtocolError
        for index, gid in enumerate(['a', 'b', 'c', 'd', 'e', 'z_allowed']):
            self.gateway.group(self.base(event_id='group-'+gid, group_id=gid, kind='discover',
                timestamp_ms=time.time()*1000, ingress_seq=index+1))
        request=self.base(claim_request_id='scoped', limit=1, scope={'kind':'selected','group_ids':['z_allowed']})
        first=await self.gateway.claims(request)
        self.assertEqual([c['group_id'] for c in first['claims']], ['z_allowed'])
        self.assertEqual(await self.gateway.claims(request), first)
        with self.assertRaisesRegex(ProtocolError, 'notice_conflict'):
            await self.gateway.claims({**request, 'scope':{'kind':'selected','group_ids':['a']}})
        for invalid in [None, 'a', ['a', 'a'], ['bad space'], ['a']*129, [{}]]:
            with self.assertRaisesRegex(ProtocolError, 'claim_groups'):
                await self.gateway.claims({**request, 'claim_request_id':'invalid', 'scope':{'kind':'selected','group_ids':invalid}})
        unscoped=await self.gateway.claims(self.base(claim_request_id='legacy',limit=1))
        self.assertEqual(unscoped['claims'][0]['group_id'], 'a')
        empty=await self.gateway.claims(self.base(claim_request_id='empty',limit=1,scope={'kind':'none'}))
        self.assertEqual(empty['claims'], [])
        with self.assertRaisesRegex(ProtocolError,'claim_scope_empty_selected'):
            await self.gateway.claims(self.base(claim_request_id='invalid-empty',limit=1,scope={'kind':'selected','group_ids':[]}))

    async def test_gateway_group_duplicate_conflict_and_old_timestamp(self):
        import time
        from ournotes_bot.application.backend_protocol import ProtocolError
        stamp=time.time()*1000
        body=self.base(event_id='same',group_id='group',kind='reject',timestamp_ms=stamp,ingress_seq=1)
        first=self.gateway.group(body)
        self.assertEqual(self.gateway.group(body),first)
        with self.assertRaises(ProtocolError): self.gateway.group({**body,'kind':'allow'})
        self.serial=2
        self.assertFalse(self.group('allow',stamp-1000)['applied'])
        self.assertEqual(self.notifier.store.pending(B)[0][1],0)

    async def test_linux_published_committed_state_and_facts_gate(self):
        import os
        from ournotes_bot.application.notice_reports import committed_notice,release_facts
        state=self.root/'notice.json'
        state.write_text(json.dumps({**self.state,'transaction':None,'facts':'public changes'}))
        with patch.dict(os.environ,OURNOTES_DEPLOYMENT_STATE=str(state)):
            self.assertEqual(committed_notice(self.root,self.source),(B,A))
            # Bypass the fixture patch only for this pure state-file read.
            import importlib
            module=importlib.import_module('ournotes_bot.application.notice_reports')
            with patch.object(module,'release_facts',self._original_facts):
                self.assertEqual(module.release_facts(self.root,A,B),'public changes')
            state.write_text(json.dumps({**self.state,'transaction':{'phase':'starting'}}))
            self.assertIsNone(committed_notice(self.root,self.source))
