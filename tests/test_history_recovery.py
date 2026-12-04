import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from ournotes_bot.sources.history_retention import check_recovery, journal_digest, read_current_authority


class AuthorityFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.backup = self.root / 'backup'
        self.backup.mkdir()
        self.path = self.root / 'current.json'
        journal = [{'generation': 3, 'scope': 'SYNTHETIC-only'}]
        authority = dict(contract_version=1, binding='synthetic-instance', policy_generation=2,
                         deletion_generation=3, journal_sha256=journal_digest(journal),
                         evidence_version='synthetic-approval-1',
                         replicas={name: dict(generation=3, sha256='a'*64)
                                   for name in ('db', 'dictionary', 'wal', 'frozen', 'export', 'backup')})
        self.record = dict(authority=authority, journal=journal)
        self.candidate = copy.deepcopy(authority)
        for row in self.candidate['replicas'].values():
            row['state'] = 'verified'
        self.publish()

    def publish(self, raw=None):
        raw = raw if raw is not None else json.dumps(self.record).encode()
        self.path.write_bytes(raw)
        self.approved = hashlib.sha256(raw).hexdigest()

    def read(self):
        return read_current_authority(self.path, excluded_roots=[self.backup],
                                      read_approved_sha256=lambda: self.approved)

    def decision(self):
        return check_recovery(self.candidate, self.read)


class HistoryAuthorityTests(AuthorityFixture, unittest.TestCase):
    def test_current_full_record(self):
        self.assertEqual(self.decision()['status'], 'allow')

    def test_current_and_candidate_records_require_all_and_only_their_fields(self):
        authority = self.record["authority"]
        for side, record in (("authority", authority), ("candidate", self.candidate)):
            invalid = [{"extra": True, **record}] + [
                {k: v for k, v in record.items() if k != dropped} for dropped in record]
            for value in invalid:
                with self.subTest(side=side, keys=sorted(value)):
                    if side == "authority":
                        decision = check_recovery(self.candidate, lambda: value)
                        self.assertEqual((decision["status"], decision["reason"]),
                                         ("manual", "current_deletion_authority_invalid"))
                    else:
                        decision = check_recovery(value, lambda: authority)
                        self.assertEqual((decision["status"], decision["reason"]),
                                         ("reject", "malformed_deletion_evidence"))

    def test_record_types_and_external_evidence_version(self):
        for field, invalid in (("contract_version", True), ("binding", ""), ("evidence_version", ""),
                               ("deletion_generation", -1), ("policy_generation", True),
                               ("journal_sha256", "A" * 64), ("journal_sha256", "a" * 63),
                               ("replicas", {})):
            with self.subTest(field=field, invalid=invalid):
                candidate = dict(self.candidate, **{field: invalid})
                result = check_recovery(candidate, self.read)
                self.assertEqual((result["status"], result["reason"]), ("reject", "malformed_deletion_evidence"))
                self.assertEqual(result["evidence"], self.record["authority"]["evidence_version"])

    def test_journal_hash_uses_ordered_records_and_canonical_json(self):
        records = [{"范围": "组", "generation": 3}, {"generation": 4}]
        canonical = json.dumps(records, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(journal_digest(records), hashlib.sha256(canonical).hexdigest())
        self.assertNotEqual(journal_digest(records), journal_digest(records[::-1]))
        with self.assertRaises(ValueError):
            journal_digest([float("nan")])

    def test_v1_requires_a_verified_state_for_every_replica(self):
        for state in ("verified", "pending", "unavailable", "unknown"):
            with self.subTest(state=state):
                self.candidate["replicas"]["wal"]["state"] = state
                result = self.decision()
                if state == "verified":
                    self.assertEqual((result["status"], result["reason"]), ("allow", "deletion_state_verified"))
                elif state == "unknown":
                    self.assertEqual(result["reason"], "malformed_deletion_evidence")
                else:
                    self.assertNotEqual(result["status"], "allow")

    def test_missing_current_authority_cannot_supply_a_version_or_evidence(self):
        expected = ("manual", 1, None)
        for authority in (None, lambda: {}, lambda: None):
            result = check_recovery(self.candidate, authority)
            self.assertEqual((result["status"], result["contract_version"], result["evidence"]), expected)

    def test_absent_and_revoked(self):
        self.path.unlink()
        self.assertEqual(self.decision()['reason'], 'current_deletion_authority_unavailable')
        self.publish()
        self.approved = None
        self.assertEqual(self.decision()['status'], 'manual')

    def test_old_file_and_no_cached_success(self):
        self.assertEqual(self.decision()['status'], 'allow')
        self.approved = 'b'*64
        self.assertEqual(self.decision()['status'], 'manual')

    def test_mid_read_revocation(self):
        calls = iter([self.approved, None])
        read = lambda: read_current_authority(self.path, excluded_roots=[self.backup],
                                             read_approved_sha256=lambda: next(calls))
        self.assertEqual(check_recovery(self.candidate, read)['status'], 'manual')

    def test_backup_path_and_missing_exclusions(self):
        self.path = self.backup / 'current.json'
        self.publish()
        self.assertEqual(self.decision()['status'], 'manual')
        for roots in ([], str(self.backup), ['relative']):
            self.assertIsNone(read_current_authority(self.path, excluded_roots=roots,
                                                    read_approved_sha256=lambda: self.approved))

    def test_approved_but_malformed(self):
        for raw in (b'{', b'{"authority":{},"authority":{},"journal":[]}',
                    b'{"authority":{},"journal":[NaN]}', b'\xff'):
            with self.subTest(raw=raw):
                self.publish(raw)
                self.assertEqual(self.decision()['status'], 'manual')

    def test_journal_mismatch_and_nonfinite(self):
        self.record['journal'].append({'scope': 'other'})
        self.publish()
        self.assertEqual(self.decision()['status'], 'manual')
        self.record['journal'] = [float('nan')]
        self.publish()
        self.assertEqual(self.decision()['status'], 'manual')

    def test_missing_coverage_and_partial_propagation(self):
        del self.candidate['replicas']['wal']
        self.assertEqual(self.decision()['reason'], 'replica_coverage_incomplete')
        self.record['authority']['replicas']['db']['generation'] = 2
        self.publish()
        self.candidate = copy.deepcopy(self.record['authority'])
        for row in self.candidate['replicas'].values():
            row['state'] = 'verified'
        self.assertEqual(self.decision()['reason'], 'authority_propagation_incomplete')

    def test_generation_binding_and_evidence_version(self):
        for key, value, reason in (
            ('binding', 'other', 'deletion_binding_mismatch'),
            ('policy_generation', 1, 'deletion_authority_mismatch'),
            ('deletion_generation', 2, 'deletion_authority_mismatch'),
            ('evidence_version', 'old', 'deletion_evidence_version_mismatch')):
            before = self.candidate[key]
            self.candidate[key] = value
            with self.subTest(key=key):
                self.assertEqual(self.decision()['reason'], reason)
            self.candidate[key] = before

    def test_approval_io_unavailable(self):
        def unavailable():
            raise OSError('synthetic unavailable')
        read = lambda: read_current_authority(self.path, excluded_roots=[self.backup],
                                             read_approved_sha256=unavailable)
        self.assertEqual(check_recovery(self.candidate, read)['status'], 'manual')


class QuarantinedHistoryTests(AuthorityFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        a = self.record['authority']
        a['contract_version'] = 2
        for row in a['replicas'].values():
            row['disposition'] = 'restorable'
        a['replicas']['backup'].update(generation=1, disposition='quarantined', isolation_sha256='c'*64)
        self.candidate = copy.deepcopy(a)
        self.candidate['selection'] = ['db']
        for row in self.candidate['replicas'].values():
            row['state'] = 'quarantined' if row['disposition'] == 'quarantined' else 'verified'
        self.proof = dict(contract_version=2, binding=a['binding'], evidence_version=a['evidence_version'],
                          selection_sha256=journal_digest(['db']), replicas={
                              'backup': dict(sha256='a'*64, isolation_sha256='c'*64,
                                             restore_denied=True, writers_denied=True)})
        self.publish()

    def decision(self):
        return check_recovery(self.candidate, self.read, current_isolation=lambda: self.proof)

    def test_v2_valid(self):
        result = self.decision()
        self.assertEqual(result['status'], 'allow')
        self.assertEqual(result['contract_version'], 2)
        self.assertEqual(result['reason'], 'deletion_state_verified_with_quarantine')

    def test_select_old_backup_even_verified_rejected(self):
        self.candidate['selection'] = ['backup']
        for state in ('quarantined', 'verified'):
            self.candidate['replicas']['backup']['state'] = state
            self.assertEqual(self.decision()['reason'], 'quarantined_replica_selected')

    def test_omit_backup(self):
        del self.candidate['replicas']['backup']
        self.assertEqual(self.decision()['reason'], 'replica_coverage_incomplete')

    def test_claim_verified_or_restorable(self):
        self.candidate['replicas']['backup']['state'] = 'verified'
        self.assertEqual(self.decision()['reason'], 'quarantined_replica_mismatch')
        self.candidate['replicas']['backup']['disposition'] = 'restorable'
        del self.candidate['replicas']['backup']['isolation_sha256']
        self.assertEqual(self.decision()['reason'], 'replica_disposition_mismatch')

    def test_no_proof(self):
        self.assertEqual(check_recovery(self.candidate, self.read)['reason'], 'current_isolation_missing')

    def test_incomplete_proof(self):
        self.proof['replicas'] = {}
        self.assertEqual(self.decision()['reason'], 'isolation_coverage_incomplete')

    def test_bad_host_proof(self):
        for key, value in [('restore_denied', False), ('writers_denied', 1),
                           ('sha256', 'b'*64), ('isolation_sha256', 'd'*64)]:
            old = self.proof['replicas']['backup'][key]
            self.proof['replicas']['backup'][key] = value
            with self.subTest(key=key):
                self.assertEqual(self.decision()['status'], 'manual')
            self.proof['replicas']['backup'][key] = old

    def test_wrong_binding_version_selection(self):
        for key in ('binding', 'evidence_version', 'selection_sha256', 'contract_version'):
            old = self.proof[key]
            self.proof[key] = 'wrong'
            with self.subTest(key=key):
                self.assertEqual(self.decision()['status'], 'manual')
            self.proof[key] = old

    def test_proof_read_failure(self):
        def fail():
            raise OSError('synthetic')
        self.assertEqual(check_recovery(self.candidate, self.read, current_isolation=fail)['reason'],
                         'current_isolation_unavailable')

    def test_approval_revoked_during_host_check(self):
        def revoke():
            self.approved = None
            return self.proof
        self.assertEqual(check_recovery(self.candidate, self.read, current_isolation=revoke)['reason'],
                         'current_deletion_authority_changed')

    def test_old_restorable_still_fails(self):
        self.record['authority']['replicas']['db']['generation'] = 1
        self.candidate['replicas']['db']['generation'] = 1
        self.publish()
        self.assertEqual(self.decision()['reason'], 'authority_propagation_incomplete')

    def test_stale_quarantine_object(self):
        self.candidate['replicas']['backup']['sha256'] = 'd'*64
        self.assertEqual(self.decision()['reason'], 'quarantined_replica_mismatch')

    def test_invalid_selection(self):
        for selection in ([], ['db', 'db'], ['nonexistent']):
            self.candidate['selection'] = selection
            self.assertEqual(self.decision()['reason'], 'malformed_deletion_evidence')

    def test_v2_without_quarantine(self):
        for rows in (self.record['authority']['replicas'], self.candidate['replicas']):
            rows['backup'].update(generation=3, disposition='restorable')
            del rows['backup']['isolation_sha256']
        self.candidate['replicas']['backup']['state'] = 'verified'
        self.publish()
        result = check_recovery(self.candidate, self.read)
        self.assertEqual((result['status'], result['contract_version'], result['reason']),
                         ('allow', 2, 'deletion_state_verified'))

    def test_mixed_contract_versions(self):
        self.candidate['contract_version'] = 1
        del self.candidate['selection']
        for row in self.candidate['replicas'].values():
            row.pop('disposition')
            row.pop('isolation_sha256', None)
            row['state'] = 'verified'
        self.assertEqual(self.decision()['reason'], 'deletion_contract_version_mismatch')

    def test_future_quarantine_generation(self):
        self.record['authority']['replicas']['backup']['generation'] = 4
        self.candidate['replicas']['backup']['generation'] = 4
        self.publish()
        self.assertEqual(self.decision()['reason'], 'quarantine_generation_invalid')
