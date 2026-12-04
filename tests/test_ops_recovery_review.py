import copy
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from deploy.recovery_preflight import ManualRecoveryReview


def current_report():
    return {
        "contract_version": 1,
        "status": "checked",
        "activation_permitted": False,
        "revisions": {"scope": "synthetic-current"},
        "steps": [{"stage": name} for name in ("identity", "scope", "deletion")],
    }


def confirm(session, ticket):
    return session.confirm(ticket, current_permissions_confirmed=True, current_deletions_confirmed=True)


class ManualRecoveryReviewTests(unittest.TestCase):
    def test_only_checked_reports_create_a_ticket_and_begin_returns_a_copy(self):
        current = current_report()
        session = ManualRecoveryReview(lambda: current)
        for status in ("manual", "reject", "invalid"):
            with self.subTest(status=status):
                current["status"] = status
                ticket, report = session.begin()
                self.assertIsNone(ticket)
                self.assertEqual(report["status"], "reject" if status == "reject" else "manual")
                self.assertFalse(report["activation_permitted"])
        current["status"] = "checked"
        ticket, returned = session.begin()
        self.assertIsNotNone(ticket)
        returned["steps"].clear()
        self.assertEqual(current, current_report())
        self.assertEqual(confirm(session, ticket), {
            "status": "reviewed", "reason": "manual_review_current_activation_pending",
            "activation_permitted": False,
        })

    def test_each_confirmation_is_required_and_any_attempt_consumes_the_ticket(self):
        session = ManualRecoveryReview(current_report)
        for permissions, deletions in ((True, False), (False, True), (True, 1), (1, True)):
            with self.subTest(permissions=permissions, deletions=deletions):
                ticket, _ = session.begin()
                result = session.confirm(ticket, current_permissions_confirmed=permissions,
                                         current_deletions_confirmed=deletions)
                self.assertEqual(result, {"status": "reject", "reason": "current_permissions_and_deletions_not_confirmed",
                                          "activation_permitted": False})
                self.assertEqual(confirm(session, ticket)["reason"], "manual_review_missing_or_invalidated")

    def test_changed_evidence_and_different_session_cannot_confirm_a_prior_ticket(self):
        current = current_report()
        session = ManualRecoveryReview(lambda: copy.deepcopy(current))
        ticket, _ = session.begin()
        other = ManualRecoveryReview(lambda: copy.deepcopy(current))
        other.begin()
        self.assertEqual(confirm(other, ticket)["reason"], "manual_review_missing_or_invalidated")
        current["revisions"]["scope"] = "changed"
        self.assertEqual(confirm(session, ticket),
                         {"status": "manual", "reason": "manual_review_evidence_changed", "activation_permitted": False})
        self.assertEqual(confirm(session, ticket)["reason"], "manual_review_missing_or_invalidated")

    def test_invalidation_or_a_new_begin_overtakes_a_blocked_read(self):
        for phase in ("begin", "confirm"):
            for replacement in ("invalidate", "begin"):
                with self.subTest(phase=phase, replacement=replacement):
                    self.exercise_overlap(phase, replacement)

    def test_duplicate_confirmation_cannot_consume_an_in_flight_ticket(self):
        self.exercise_overlap("confirm", "duplicate")

    def exercise_overlap(self, phase, replacement):
        entered, resume = Event(), Event()
        block = Event()

        def check():
            if block.is_set():
                block.clear()
                entered.set()
                if not resume.wait(5):
                    raise RuntimeError("synthetic review stalled")
            return current_report()

        session = ManualRecoveryReview(check)
        old_ticket = session.begin()[0] if phase == "confirm" else None
        block.set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(session.begin) if phase == "begin" else pool.submit(confirm, session, old_ticket)
            try:
                self.assertTrue(entered.wait(3))
                if replacement == "begin":
                    new_ticket, _ = pool.submit(session.begin).result(timeout=3)
                elif replacement == "duplicate":
                    duplicate = pool.submit(confirm, session, old_ticket).result(timeout=3)
                    self.assertEqual(duplicate["reason"], "manual_review_missing_or_invalidated")
                else:
                    pool.submit(session.invalidate).result(timeout=3)
            finally:
                resume.set()
            result = pending.result(timeout=3)
        if phase == "begin":
            ticket, result = result
            self.assertIsNone(ticket)
        expected = "reviewed" if replacement == "duplicate" else "manual"
        self.assertEqual(result["status"], expected)
        self.assertFalse(result["activation_permitted"])
        if replacement == "begin":
            self.assertEqual(confirm(session, new_ticket)["status"], "reviewed")
