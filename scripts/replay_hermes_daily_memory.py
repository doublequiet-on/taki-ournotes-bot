"""Offline replay of a daily Hermes memory adapter against Taki's real chat entry."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

DAY = 86_400
HERMES_REVISION = "ae2a81ccc00e9b7c06301523e5bb09608397149c"
TOPIC = "候鸟配队轮转"
DETAIL = "先空一拍再换位"
UNACKNOWLEDGED = "琥珀开场"
PASSIVE = "没点名闲聊的铃鼓暗号"
QUESTION = "taki，上次候鸟配队轮转，第二拍又卡住了，你还记得当时怎么说的吗？"


def native_worker():
    """Run only the pinned Hermes scheduler and memory store, with no provider."""
    home, operation = sys.argv[2:]
    profile = Path(home).resolve(strict=True)
    if (profile.parent.name != "daily-probe" or len(profile.name) != 64
            or any(char not in "0123456789abcdef" for char in profile.name)):
        raise SystemExit("Hermes replay requires a disposable fixture profile")
    os.environ["HERMES_HOME"] = str(profile)
    payload = json.load(sys.stdin)
    if operation == "next":
        # Load the native job library without starting the Hermes gateway or its
        # scheduler runner, which would initialize tools and provider discovery.
        from importlib.machinery import ModuleSpec
        import types
        source = Path(os.environ["TAKI_HERMES_NATIVE_SOURCE"])
        package = types.ModuleType("cron")
        package.__path__ = [str(source / "cron")]
        package.__spec__ = ModuleSpec("cron", loader=None, is_package=True)
        sys.modules["cron"] = package
        from cron.jobs import compute_next_run
        value = compute_next_run(
            {"kind": "interval", "minutes": 24 * 60},
            payload["last_run_at"], timezone="Asia/Hong_Kong",
        )
    else:
        from tools.memory_tool_store import MemoryStore
        store = MemoryStore(user_profile_enabled=False)
        store.load_from_disk()
        if operation == "read":
            value = store.memory_entries
        elif operation == "save":
            value = store.add("memory", payload["entry"])
            if not value["success"]:
                raise ValueError(value["error"])
        elif operation == "delete":
            entry = next((text for text in store.memory_entries if text.partition(" ")[0] == payload["key"]), None)
            value = store.remove("memory", entry) if entry else {"success": True}
            if not value["success"]:
                raise ValueError(value["error"])
        else:
            raise ValueError(operation)
    print(json.dumps(value, ensure_ascii=False))


if len(sys.argv) > 1 and sys.argv[1] == "--hermes-native":
    native_worker()
    raise SystemExit


from ournotes_bot.application.chat_store import encoded, normalized
from ournotes_bot.application.proactive_chat import ProactivePolicy
from ournotes_bot.domain.chat import ChatMessage
from ournotes_bot.domain.chat_memory import search_terms
from ournotes_bot.domain.model_calls import ToolCall
import test_console_policies as fixtures


class DailyReplay:
    """Local opt-in adapter. Input discovery and write/delete proofs belong to Taki."""

    def __init__(self, store, base, scope, summarize, first_due):
        self.store, self.scope, self.summarize = store, scope, summarize
        self.scope_text = encoded(scope)
        self.root = base / hashlib.sha256(self.scope_text.encode()).hexdigest()
        self.root.mkdir(parents=True, exist_ok=True)
        self.index = self.root / "replay-index.json"
        self.state = (json.loads(self.index.read_text(encoding="utf-8")) if self.index.is_file()
                      else {"due": first_due, "cursor": [0, "", ""], "notes": []})

    def write_index(self):
        temp = self.index.with_suffix(".next")
        temp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.index)

    async def native(self, operation, **payload):
        def run():
            system = ("SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP", "TMPDIR")
            env = {key: os.environ[key] for key in system if key in os.environ}
            source = os.environ["TAKI_HERMES_NATIVE_SOURCE"]
            python_path = [
                str(Path(path).resolve())
                for path in os.environ.get("PYTHONPATH", "").split(os.pathsep) if path
            ]
            env.update(TAKI_HERMES_NATIVE_SOURCE=source, PYTHONPATH=os.pathsep.join([source, *python_path]))
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()),
                 "--hermes-native", str(self.root), operation],
                input=json.dumps(payload, ensure_ascii=False), encoding="utf-8",
                capture_output=True, check=False, timeout=20, env=env, cwd=self.root,
            )
            if result.returncode:
                raise RuntimeError(result.stderr.strip())
            return json.loads(result.stdout)
        return await asyncio.to_thread(run)

    def eligible(self, due):
        """Project only ACK-proved pairs, ordered by the durable delivery cursor."""
        self.store.sweep()
        derived = sorted({mid for note in self.state["notes"] for mid in note["derived"]})
        rows = self.store.db.execute("""
            SELECT p.created, p.delivery, p.part, r.message_id AS reply_id, r.text AS reply_text,
                   r.timestamp_ms AS reply_time, q.message_id AS prompt_id, q.text AS prompt_text,
                   q.timestamp_ms AS prompt_time
            FROM chat_projection_history p
            JOIN memory_messages r ON (r.scope, r.message_id) = (p.scope, p.message_id)
            JOIN memory_messages q ON (q.scope, q.message_id) = (r.scope, r.reply_to)
            WHERE p.scope = ? AND r.role = 'assistant' AND q.role = 'user'
                AND (p.created, p.delivery, p.part) > (?, ?, ?) AND p.created <= ?
                AND NOT EXISTS (SELECT 1 FROM json_each(?) d WHERE d.value = r.message_id)
            ORDER BY p.created, p.delivery, p.part LIMIT 24
        """, (self.scope_text, *self.state["cursor"], due, json.dumps(derived))).fetchall()
        return [dict(row) for row in rows]

    async def run_due(self, now):
        due = self.state["due"]
        if now < due:
            return False
        rows = self.eligible(due)
        if rows:
            sources = dict.fromkeys(
                pair for row in rows
                for pair in ((row["prompt_id"], row["prompt_time"]), (row["reply_id"], row["reply_time"]))
            )
            cursor = [rows[-1][field] for field in ("created", "delivery", "part")]
            digest = hashlib.sha256(encoded(list(sources)).encode()).hexdigest()[:16]
            summary = await self.summarize(rows)
            if summary:
                entry = f"{digest} {summary}"
                if entry not in await self.native("read"):
                    await self.native("save", entry=entry)
                self.state["notes"].append(
                    {"key": digest, "sources": list(sources),
                     "expires": due + 90 * DAY, "derived": []})
            self.state["cursor"] = cursor
        last_run = datetime.fromtimestamp(now, timezone.utc).isoformat()
        next_run = await self.native("next", last_run_at=last_run)
        self.state["due"] = datetime.fromisoformat(next_run).timestamp()
        self.write_index()
        return bool(rows)

    def valid(self, note, now):
        if now >= note["expires"]:
            return False
        tombstones = self.store.deletion_state()
        deleted_ids = {row["message_id"] for row in tombstones["messages"] if row["scope"] == self.scope}
        clears = [row["deleted_before_ms"] for row in tombstones["scopes"] if row["scope"] == self.scope]
        cutoff = max(clears, default=-1)
        return all(mid not in deleted_ids and stamp > cutoff for mid, stamp in note["sources"])

    async def recall(self, scope, query, now):
        terms = search_terms(query)
        if scope != self.scope or not terms:
            return []
        stored = await self.native("read")
        entries = {key: text for key, _, text in (entry.partition(" ") for entry in stored)}
        return [(note, entries[note["key"]]) for note in self.state["notes"]
                if note["key"] in entries and self.valid(note, now)
                and all(term in normalized(entries[note["key"]]) for term in terms)]

    async def purge_revoked(self, forget, now):
        revoked = [note for note in self.state["notes"] if not self.valid(note, now)]
        derived = sorted({mid for note in revoked for mid in note["derived"]})
        if derived:
            forget(self.scope, derived)
        for note in revoked:
            await self.native("delete", key=note["key"])
        self.state["notes"] = [note for note in self.state["notes"] if note not in revoked]
        self.write_index()


class OfflineReplay(fixtures.Fixture, unittest.IsolatedAsyncioTestCase):
    Helpers = fixtures.ChatAgentTests.Helpers
    asyncSetUp = fixtures.ChatAgentTests.asyncSetUp
    event = fixtures.ChatAgentTests.event
    prepare_native = fixtures.ChatAgentTests.prepare_native
    request = fixtures.ChatAgentTests.request
    result = fixtures.ChatAgentTests.result

    async def test_daily_memory_day_31_and_forget(self):
        agent = self.backend.model_runtime.agent
        agent.store.clock = agent.context.clock = lambda: self.now
        epoch_start = self.now = int(self.now) + 1
        base = self.repo.cache_file.parent / "daily-probe"

        async def summarize(rows):
            # Deterministic offline provider. Real scheduling, memory operations,
            # Taki's input/receipt provenance and the recall tool remain active.
            self.summary_input.extend(row["prompt_text"] for row in rows)
            self.assertTrue(all(UNACKNOWLEDGED not in row["prompt_text"] and PASSIVE not in row["prompt_text"]
                                for row in rows))
            self.assertEqual(len(rows), 1)
            self.assertIn(TOPIC, rows[0]["prompt_text"])
            self.assertIn(DETAIL, rows[0]["reply_text"])
            return f"{TOPIC}的第二拍约定是{DETAIL}。"

        self.summary_input = []
        scope = dict(instance_id="fixture", app_id="app", platform="qq", kind="group", conversation_id="g1")
        first_due = epoch_start + DAY
        daily = DailyReplay(agent.store, base, scope, summarize, first_due)
        self.client.request.return_value = self.result(f"第二拍{DETAIL}，省得两边打架。")
        seed, _ = await self.prepare_native(f"taki，{TOPIC}第二拍怎么排？", seq=1)
        self.event(seed, "intent")
        self.event(seed, "ack")
        pending, _ = await self.prepare_native(f"taki，{UNACKNOWLEDGED}怎么配？", seq=2)
        self.assertEqual(pending["status"], "prepared")
        controller = agent.proactive.controller
        scope_values = tuple(scope.values())
        controller.configure(scope_values, ProactivePolicy(True, "offline", "offline", 6, 3, 10000))
        self.assertTrue(controller.observe(scope_values, ChatMessage(
            "passive-1", "u1", PASSIVE, int(self.now * 1000))))
        self.assertFalse(await daily.run_due(epoch_start))
        self.now = first_due
        self.assertTrue(await daily.run_due(self.now))
        self.assertEqual(len(self.summary_input), 1)
        self.assertFalse(await daily.run_due(self.now))
        self.now += DAY
        self.assertFalse(await daily.run_due(self.now))
        self.assertEqual(len(self.summary_input), 1)
        self.assertEqual(daily.state["due"], self.now + DAY)
        other = DailyReplay(agent.store, base, {**scope, "conversation_id": "g2"}, summarize, self.now)
        self.assertEqual(await other.native("read"), [])
        self.assertEqual(await daily.recall(other.scope, TOPIC, self.now), [])
        print("DAILY runs=1 idle=skip duplicate=skip unacknowledged=excluded passive=excluded cross_group=empty", flush=True)

        self.now = epoch_start + 31 * DAY
        await self.backend.register("e1")
        self.assertFalse(agent.store.read(scope, ["native1"])["messages"])
        self.assertFalse(agent.store.search(scope, DETAIL)["messages"])
        # Reconstruct the adapter so day-31 retrieval uses only durable state.
        daily = DailyReplay(agent.store, base, scope, summarize, first_due)
        original_execute = agent.execute
        recalled = []

        async def execute(work, call, *args, **kwargs):
            output, leases = await original_execute(work, call, *args, **kwargs)
            if call.name == "group_memory_search":
                notes = await daily.recall(work.request.scope, json.loads(call.arguments)["query"], self.now)
                if notes:
                    recalled.extend(note for note, _ in notes)
                    output = {**output, "status": "ok", "daily_notes": [
                        {"note_id": note["key"], "text": text} for note, text in notes]}
            return output, leases

        self.last_answer_received = None

        async def provider(profile, body, **kwargs):
            results = [json.loads(message["content"]) for message in body["messages"] if message["role"] == "tool"]
            if not results:
                self.assertNotIn(DETAIL, json.dumps(body, ensure_ascii=False))
                return self.result(calls=(ToolCall("recent", "group_memory_search",
                                                   json.dumps({"query": TOPIC}, ensure_ascii=False)),))
            self.last_answer_received = results[-1]
            if any(DETAIL in item["text"] for item in results[-1].get("daily_notes", [])):
                return self.result("记得。第二拍先空一拍再换位，你先只练这一下，后面的动作等它顺了再接。")
            self.assertNotIn(DETAIL, json.dumps(body, ensure_ascii=False))
            return self.result("你把第二拍前后怎么换位的说一下，我跟你一起捋。")

        self.client.request.side_effect = provider
        with patch.object(agent, "execute", side_effect=execute):
            before, _ = await self.prepare_native(QUESTION, seq=3)
            recalled_text = before["parts"][0]["text"]
            self.assertIn(DETAIL, recalled_text)
            self.assertIn(DETAIL, self.last_answer_received["daily_notes"][0]["text"])
            self.event(before, "intent")
            self.event(before, "ack")
            accepted = "accepted-" + before["request_id"][:8]
            self.assertIn(DETAIL, agent.store.read(scope, [accepted])["messages"][0]["text"])
            self.assertEqual(len(recalled), 1)
            recalled[0]["derived"].append(accepted)
            daily.write_index()
            self.assertEqual(daily.eligible(self.now), [])
            print(f"DAY31 raw=expired reply={recalled_text}", flush=True)

            # The original raw user row has aged out. Deleting its source ID
            # must still revoke the note and the newly ACKed derived reply.
            self.assertEqual(await daily.recall(scope, TOPIC, epoch_start + 92 * DAY), [])
            agent.forget(scope, ["native1"])
            self.assertEqual(await daily.recall(scope, TOPIC, self.now), [])
            await daily.purge_revoked(agent.forget, self.now)
            self.assertEqual(await daily.native("read"), [])
            self.assertFalse(agent.store.read(scope, [accepted])["messages"])
            daily = DailyReplay(agent.store, base, scope, summarize, first_due)
            self.now += 1
            after, _ = await self.prepare_native(QUESTION, seq=4)
            self.assertNotIn(DETAIL, after["parts"][0]["text"])
            self.assertNotIn("daily_notes", self.last_answer_received)
            print(f"DELETE note=gone derived_reply=gone reply={after['parts'][0]['text']}", flush=True)
            self.now += DAY
            self.assertFalse(await daily.run_due(self.now))
            self.assertEqual(len(self.summary_input), 1)
            self.assertEqual(await daily.native("read"), [])
            print("AFTER_DELETE next_day=skip relearnt=none", flush=True)


def verify_hermes_source():
    configured = os.environ.get("TAKI_HERMES_NATIVE_SOURCE")
    if not configured:
        raise SystemExit("Set TAKI_HERMES_NATIVE_SOURCE to a checkout of Hermes v0.23.2")
    source = Path(configured).resolve()
    if not (source / "tools" / "memory_tool_store.py").is_file():
        raise SystemExit("The Hermes checkout must contain tools/memory_tool_store.py")
    result = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"],
        encoding="utf-8", capture_output=True, check=False, timeout=10,
    )
    if result.returncode or result.stdout.strip() != HERMES_REVISION:
        raise SystemExit(f"The offline replay requires Hermes commit {HERMES_REVISION}")
    os.environ["TAKI_HERMES_NATIVE_SOURCE"] = str(source)


if __name__ == "__main__":
    verify_hermes_source()
    with TemporaryDirectory(prefix="taki-hermes-replay-") as runtime, patch.dict(os.environ, {
        "OURNOTES_RUNTIME_DATA_DIR": runtime,
        "QQ_APP_ID": "", "QQ_APP_SECRET": "", "AI_API_KEY": "", "OPENAI_API_KEY": "",
    }):
        unittest.main()
