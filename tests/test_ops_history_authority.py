import copy
import unittest

from ournotes_bot.sources.history_retention import check_recovery, journal_digest
from test_history_recovery import AuthorityFixture


class VersionTwoEvidenceTests(AuthorityFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        authority = self.record["authority"]
        authority["contract_version"] = 2
        for row in authority["replicas"].values():
            row["disposition"] = "restorable"
        authority["replicas"]["backup"].update(disposition="quarantined", generation=1, isolation_sha256="a"*64)
        self.candidate = copy.deepcopy(authority)
        for row in self.candidate["replicas"].values():
            row["state"] = "quarantined" if row["disposition"] == "quarantined" else "verified"
        self.candidate["selection"] = ["db"]
        self.proof = dict(contract_version=2, binding=authority["binding"], evidence_version=authority["evidence_version"],
                          selection_sha256=journal_digest(["db"]), replicas={"backup":dict(
                              sha256="a"*64, isolation_sha256="a"*64, restore_denied=True, writers_denied=True)})
        self.publish()

    def test_v2_authority_exact_fields_and_current_isolation_decisions(self):
        authority = self.record["authority"]
        self.assertEqual(check_recovery(self.candidate, self.read, current_isolation=lambda: self.proof)["status"], "allow")
        self.assertEqual(set(authority), {"contract_version","binding","policy_generation","deletion_generation",
                                         "journal_sha256","evidence_version","replicas"})
        for extra_or_missing in [{"extra":True, **authority}] + [
                {k:v for k,v in authority.items() if k != field} for field in authority]:
            with self.subTest(fields=sorted(extra_or_missing)):
                result = check_recovery(self.candidate, lambda: extra_or_missing, current_isolation=lambda: self.proof)
                self.assertEqual((result["status"],result["reason"]), ("manual","current_deletion_authority_invalid"))
        for change, reason in (({"replicas":{}}, "isolation_coverage_incomplete"),
                               ({"replicas":{**self.proof["replicas"],"extra":{}}}, "isolation_coverage_incomplete"),
                               ({"extra":True}, "current_isolation_invalid"),
                               ({"binding":"other"}, "current_isolation_mismatch")):
            with self.subTest(change=change):
                result = check_recovery(self.candidate, self.read, current_isolation=lambda: {**self.proof,**change})
                self.assertEqual((result["status"],result["reason"]), ("manual",reason))

    def test_current_read_and_decision_preserve_files_and_approval_on_allow_and_revocation(self):
        def snapshot():
            return {p.relative_to(self.root): p.read_bytes() if p.is_file() else None
                    for p in self.root.rglob("*")}
        before = snapshot()
        approved = self.approved
        self.assertEqual(self.read(), self.record["authority"])
        allowed = check_recovery(self.candidate, self.read, current_isolation=lambda: self.proof)
        self.assertEqual((allowed["status"], self.approved), ("allow",approved))
        self.assertEqual(snapshot(), before)
        self.approved = None
        rejected = check_recovery(self.candidate, self.read, current_isolation=lambda: self.proof)
        self.assertEqual(rejected["status"], "manual")
        self.assertIsNone(self.approved)
        self.assertEqual(snapshot(), before)
