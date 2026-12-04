import json
import unittest
from types import SimpleNamespace

from ournotes_bot.application.chat_context import ChatContext
from ournotes_bot.application.chat_jobs import summary_candidate, validate_summary
from ournotes_bot.application.chat_tasks import TaskContexts


class ChatRetentionTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.scope = {"instance": "demo", "conversation": "group"}
        self.context = ChatContext(clock=lambda: self.now)
        self.tasks = TaskContexts(clock=lambda: self.now)

    def request(self, message_id, user_id="user"):
        return SimpleNamespace(scope=self.scope, user_id=user_id, message_id=str(message_id),
                               timestamp_ms=self.now * 1000, reference=None, sender_name="")

    def visible_ids(self):
        return [json.loads(message["content"])["message_id"]
                for message in self.context.messages(self.request("reader"))]

    def remember(self, request, goal):
        task = self.tasks.begin(request, lambda *_: True)
        task.goal = goal
        self.assertTrue(self.tasks.commit(request, task, "delivery"))

    def test_context_discards_complete_oldest_exchange_at_message_limit(self):
        request = self.request("old-question")
        self.context.trigger(request, "旧问题")
        self.context.delivered(request, "old-answer", "已送达")
        for i in range(46):
            self.context.trigger(self.request(i), "问题")
        self.assertEqual(self.visible_ids()[:2], ["old-question", "old-answer"])
        self.assertEqual(len(self.visible_ids()), 48)
        self.context.trigger(self.request(46), "下一条")
        self.assertEqual(self.visible_ids(), [str(i) for i in range(47)])

    def test_context_byte_limit_and_expiry_are_inclusive_at_their_own_boundary(self):
        self.context.trigger(self.request(1), "界" * 8192)
        self.assertEqual(self.visible_ids(), ["1"])
        self.context.trigger(self.request(2), "x")
        self.assertEqual(self.visible_ids(), ["2"])
        self.now += 899
        self.assertEqual(self.visible_ids(), ["2"])
        self.now += 1
        self.assertEqual(self.visible_ids(), [])

    def test_group_count_evicts_the_least_recently_used_scope(self):
        from ournotes_bot.domain.chat import ChatMessage

        for i in range(1024):
            self.context.add((str(i),), ChatMessage(str(i), "user", "x", self.now * 1000))
        self.context.add(("0",), ChatMessage("again", "user", "y", self.now * 1000))
        self.context.add(("new",), ChatMessage("new", "user", "z", self.now * 1000))
        self.assertEqual(len(self.context.scopes), 1024)
        self.assertIn(("0",), self.context.scopes)
        self.assertNotIn(("1",), self.context.scopes)
        self.assertEqual(self.context.max_bytes, 8 * 1024 * 1024)

    def test_shared_byte_budget_evicts_whole_scopes(self):
        from ournotes_bot.domain.chat import ChatMessage

        row = ChatMessage("same", "u", "界" * 100, self.now * 1000)
        self.context.add(("first",), row)
        one_group = self.context.retained_bytes()
        bounded = ChatContext(clock=lambda: self.now, max_bytes=one_group * 2)
        for scope in ["first", "second", "third"]:
            bounded.add((scope,), row)
        self.assertEqual(list(bounded.scopes), [("second",), ("third",)])
        self.assertEqual(bounded.retained_bytes(), one_group * 2)

    def test_status_and_clearing_respect_the_actor_and_scope(self):
        for actor in ("a", "b"):
            self.remember(self.request(actor, actor), "原来的任务")
        other_scope = {"instance": "demo", "conversation": "other"}
        other = self.request("other", "a")
        other.scope = other_scope
        self.remember(other, "另一群的任务")
        self.assertEqual(self.tasks.status(self.scope),
                         dict(active_tasks=2, waiting_tasks=2, partial_tasks=0, completed_tasks=0, window_seconds=900))
        self.tasks.clear(self.scope, "a")
        self.assertEqual(self.tasks.status(self.scope)["active_tasks"], 1)
        self.assertEqual(self.tasks.begin(self.request("next", "b"), lambda *_: True).goal, "原来的任务")
        self.tasks.clear(self.scope)
        self.assertEqual(self.tasks.status(self.scope)["active_tasks"], 0)
        self.assertEqual(self.tasks.status(other_scope)["active_tasks"], 1)

    def test_fortieth_source_starts_a_new_task_on_next_turn(self):
        for i in range(40):
            request = self.request(i)
            task = self.tasks.begin(request, lambda *_: True)
            self.assertEqual(task.goal, "查歌曲" if i else "")
            task.goal = "查歌曲"
            self.assertTrue(self.tasks.commit(request, task, "sent"))
        fresh = self.tasks.begin(self.request(40), lambda *_: True)
        self.assertEqual(fresh.goal, "")
        self.assertEqual(fresh.source_messages, {"40": self.now * 1000})

    def test_default_task_capacity_and_expiry(self):
        for i in range(1024):
            self.remember(self.request(i, str(i)), str(i))
        self.assertEqual(self.tasks.status(self.scope)["active_tasks"], 1024)
        self.remember(self.request(1024, "1024"), "latest")
        self.assertEqual(self.tasks.status(self.scope)["active_tasks"], 1024)
        self.assertEqual(self.tasks.begin(self.request("next", "1024"), lambda *_: True).goal, "latest")
        self.assertEqual(self.tasks.begin(self.request("next", "0"), lambda *_: True).goal, "")
        self.now += 899
        self.assertGreater(self.tasks.status(self.scope)["active_tasks"], 0)
        self.now += 1
        self.assertEqual(self.tasks.status(self.scope)["active_tasks"], 0)


class SummaryInputTests(unittest.TestCase):
    def messages(self, count):
        return [{"message_id": str(i), "speaker_id": "member" if i % 2 else "Taki",
                 "role": "user" if i % 2 else "assistant", "text": "x", "timestamp_ms": i}
                for i in range(count)]

    def test_latest_48_selected_before_validation_and_deduplication(self):
        rows = self.messages(49)
        rows[0]["message_id"] = rows[1]["message_id"]
        candidate = summary_candidate(rows)
        self.assertEqual(candidate.source_ids, tuple(str(i) for i in range(1, 49)))
        rows[-1]["message_id"] = rows[1]["message_id"]
        self.assertIsNone(summary_candidate(rows))

    def test_byte_limit_counts_all_selected_rows_as_utf8(self):
        rows = self.messages(24)
        rows[0]["text"] = "界" * 8184 + "x"
        self.assertEqual(sum(len(r["text"].encode()) for r in rows), 24 * 1024)
        self.assertIsNotNone(summary_candidate(rows))
        rows[-1]["text"] += "x"
        self.assertIsNone(summary_candidate(rows))

    def test_summary_requires_exact_fields_ordered_sources_and_at_most_2000_characters(self):
        candidate = summary_candidate(self.messages(24))
        result = dict(source_key=candidate.source_key, message_ids=list(candidate.source_ids), summary="歌" * 2000)
        self.assertEqual(validate_summary(json.dumps(result), candidate), result["summary"])
        for patch in ({"summary": "歌" * 2001}, {"extra": True}, {"message_ids": list(reversed(candidate.source_ids))},
                      {"source_key": "another"}, {"summary": "data:image/png;base64,fixture"}):
            with self.subTest(fields=list(patch)):
                self.assertIsNone(validate_summary(json.dumps(dict(result, **patch)), candidate))
        duplicate = '{"summary":"重复",' + json.dumps(result)[1:]
        self.assertIsNone(validate_summary(duplicate, candidate))

    def test_optional_identity_fields_are_allowed_but_extra_fields_and_tool_role_are_rejected(self):
        rows = self.messages(24)
        rows[1].update(reply_to="0", display_name="群友")
        self.assertEqual(summary_candidate(rows).original_messages[1], rows[1])
        for change in ({"role": "tool"}, {"debug": True}):
            with self.subTest(change=change):
                changed = [dict(rows[0], **change), *rows[1:]]
                self.assertIsNone(summary_candidate(changed))
