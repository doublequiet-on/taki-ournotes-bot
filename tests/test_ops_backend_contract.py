import json
import tempfile
import unittest
from pathlib import Path

from ournotes_bot.application.backend_protocol import ProtocolError, Request, event
from ournotes_bot.application.delivery_ledger import Ledger


FIXTURE = Path(__file__).resolve().parents[1] / "koishi/scripts/fixtures/http-v2.json"


class BackendContractTests(unittest.TestCase):
    def setUp(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))["ts_to_python"]
        self.request = fixture["request"]
        self.ack = fixture["events"]["ack"]

    def parse(self, **updates):
        raw = {**self.request, **updates}
        return Request.parse(raw, self.request["instance_id"], self.request["app_id"], 0)

    def test_paired_wire_rejects_older_requests_and_accepts_only_the_legacy_receipt(self):
        self.assertEqual(self.parse().capability, "qq-query-chat-v6")
        for version in ({"major": 2, "minor": 0}, {"major": 1, "minor": 1}, {"major": 2, "minor": 1}):
            with self.subTest(version=version), self.assertRaises(ProtocolError) as error:
                self.parse(protocol=version)
            self.assertEqual((error.exception.status, error.exception.code), (409, "protocol_version"))
        with self.assertRaises(ProtocolError) as error:
            self.parse(capability="qq-query-chat-v5")
        self.assertEqual((error.exception.status, error.exception.code), (409, "capability_profile"))
        legacy = {**self.ack, "protocol": {"major": 1, "minor": 1}, "allow_context": True}
        self.assertFalse(event(legacy)["allow_context"])
        with self.assertRaisesRegex(ProtocolError, "protocol_version"):
            event({**legacy, "event": "intent"})

    def test_receipt_requires_result_and_only_success_can_carry_a_message_id(self):
        for result in ("success", "failure", "uncertain", "aborted"):
            expected = "synthetic-id" if result == "success" else None
            receipt = {**self.ack, "result": result, "message_id": expected}
            self.assertEqual(event(receipt), receipt)
            for invalid in ("", None) if result == "success" else ("wrong-id",):
                with self.subTest(result=result, invalid=invalid), self.assertRaisesRegex(ProtocolError, "receipt_message"):
                    event({**receipt, "message_id": invalid})
        for missing in ("result", "message_id"):
            with self.assertRaisesRegex(ProtocolError, "event_shape"):
                event({k: v for k, v in self.ack.items() if k != missing})

    def test_body_size_identity_and_policy_revision_boundaries(self):
        body = "字" * 5461 + "a"
        self.assertEqual(len(self.parse(body=body).body.encode()), 16384)
        with self.assertRaisesRegex(ProtocolError, "body_size"):
            self.parse(body=body + "a")
        for update, reason in (({"platform": "other"}, "conversation_kind"),
                               ({"kind": "channel"}, "conversation_kind"),
                               ({"kind": "c2c"}, "c2c_identity"),
                               ({"trigger": "button", "interaction": {"name": "fake"}}, "interaction_profile")):
            with self.subTest(update=update), self.assertRaisesRegex(ProtocolError, reason):
                self.parse(**update)
        for mode in ("off", "local", "model"):
            policy = {**self.request["policy"], "natural_query": mode, "group_revision": 2**53-1}
            self.assertEqual(self.parse(policy=policy).policy.group_revision, 2**53-1)
            for key in ("global_revision", "group_revision"):
                for invalid in (-1, True, 2**53):
                    with self.subTest(key=key, invalid=invalid), self.assertRaisesRegex(ProtocolError, "policy_revision"):
                        self.parse(policy={**policy, key: invalid})

    def test_restarted_ledger_keeps_single_intent_and_late_fact_without_reopening(self):
        raw = self.parse()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite3"
            ledger = Ledger(path, "synthetic", "r1", 0)
            try:
                ledger.register(raw.gateway_epoch)
                ledger.admit(raw, "r1", "d", 0)
                ledger.prepared("d", 2)
                self.assertEqual(ledger.intent("d", "0", "a"), "granted")
                self.assertEqual(ledger.intent("d", "0", "a"), "existing")
                with self.assertRaisesRegex(ProtocolError, "attempt_conflict"):
                    ledger.intent("d", "0", "other")
                self.assertTrue(ledger.has_unknown("d"))
            finally:
                ledger.close()
            ledger = Ledger(path, "synthetic", "r2", 0)
            try:
                self.assertFalse(ledger.active(raw.gateway_epoch))
                self.assertEqual(ledger.request(raw.request_id)["status"], "expired")
                self.assertEqual([p["status"] for p in ledger.parts("d")], ["uncertain", "expired"])
                with self.assertRaisesRegex(ProtocolError, "attempt_mismatch"):
                    ledger.ack("d", "0", "other", "failure", None)
                self.assertTrue(ledger.ack("d", "0", "a", "failure", None))
                self.assertFalse(ledger.has_unknown("d"))
                self.assertFalse(ledger.ack("d", "0", "a", "failure", None))
                with self.assertRaisesRegex(ProtocolError, "receipt_conflict"):
                    ledger.ack("d", "0", "a", "success", "another")
                self.assertEqual(ledger.request(raw.request_id)["status"], "expired")
                self.assertEqual([p["status"] for p in ledger.parts("d")], ["failure", "expired"])
            finally:
                ledger.close()
