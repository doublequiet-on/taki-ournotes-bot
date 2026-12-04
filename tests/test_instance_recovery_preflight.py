import copy
import io
import json
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

from deploy.instance_preflight import PATHS, main as plan_main, plan_instances, read_document
from deploy.recovery_preflight import REVISION_FIELDS, recovery_preflight
from ournotes_bot.sources.history_retention import check_recovery


ROOT = Path(__file__).resolve().parents[1]


class RecoveryPreflightTests(unittest.TestCase):
    def setUp(self):
        self.document = read_document(ROOT / 'deploy/instance-plan.example.json')
        self.proof = dict(outbound_isolated=True, writers_stopped=True, triggers_inhibited=True, controller_exclusive=True,
                          revisions={k: 'a' * 64 for k in REVISION_FIELDS})
        self.calls = []
        self.authority = dict(contract_version=1, binding='opaque09', policy_generation=2, deletion_generation=3,
                              journal_sha256='b' * 64, replicas={'history': dict(generation=3, sha256='c' * 64)}, evidence_version='current-3')
        self.candidate = copy.deepcopy(self.authority)
        self.candidate['replicas']['history']['state'] = 'verified'

    def identity(self):
        self.calls.append('identity')
        return dict(status='allow', reason='identity_verified', contract_version=1, evidence='c1')

    def scope(self):
        self.calls.append('scope')
        return dict(outcome='allow', reason='approved', evidence='scope-v2', identity_evidence='c1')

    def authority_read(self):
        self.calls.append('authority')
        return copy.deepcopy(self.authority)

    def run_gate(self, **overrides):
        args = dict(read_isolation=lambda: self.proof, check_identity=self.identity, check_scope=self.scope,
                    check_deletion=check_recovery, current_authority=self.authority_read)
        args.update(overrides)
        return recovery_preflight(self.candidate, **args)

    def test_two_instances_pure_no_writes_or_controls(self):
        old = copy.deepcopy(self.document)
        with patch('builtins.open', side_effect=AssertionError('file access')), patch('subprocess.run', side_effect=AssertionError('process')):
            result = plan_instances(self.document)
        self.assertEqual(self.document, old)
        self.assertEqual(result['conflicts'], [])
        self.assertFalse(result['activation_permitted'])
        self.assertEqual(result['operations'], [])
        self.assertEqual(result['status'], 'manual')

    def test_resource_collisions(self):
        for field in ('instance', 'user', 'uid', 'app_id'):
            with self.subTest(field=field):
                doc = copy.deepcopy(self.document)
                doc['instances'][1][field] = doc['instances'][0][field]
                self.assertIn(field + '_collision', [x['reason'] for x in plan_instances(doc)['conflicts']])
        for kind in ('service', 'timer', 'socket'):
            doc = copy.deepcopy(self.document)
            doc['instances'][0]['units'][kind] = ['same.' + kind]
            doc['instances'][1]['units'][kind] = ['same.' + kind]
            self.assertIn('unit_collision', [x['reason'] for x in plan_instances(doc)['conflicts']])
        self.document['instances'][1]['ports']['backend'] = 18765
        self.assertIn('port_collision', [x['reason'] for x in plan_instances(self.document)['conflicts']])
        self.document['instances'][1]['controller_uid'] = self.document['instances'][0]['uid']
        self.assertIn('cross_instance_controller_user', [x['reason'] for x in plan_instances(self.document)['conflicts']])

    def test_all_path_roles_isolated(self):
        for role in PATHS:
            doc = copy.deepcopy(self.document)
            doc['instances'][1]['paths'][role] = doc['instances'][0]['paths'][role]
            self.assertEqual(plan_instances(doc)['status'], 'reject', role)

    def test_plan_cli_reports_manual_or_reject_with_no_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "inventory.json"
            for raw, status, code in ((json.dumps(self.document), "manual", 2),
                                      ('{"instances":[],"instances":[]}', "reject", 1),
                                      ('{"unexpected":NaN}', "reject", 1)):
                with self.subTest(status=status, raw=raw[:20]):
                    path.write_text(raw, encoding="utf-8")
                    stdout = io.StringIO()
                    with redirect_stdout(stdout):
                        self.assertEqual(plan_main(["--inventory", str(path)]), code)
                    report = json.loads(stdout.getvalue())
                    self.assertEqual(report["status"], status)
                    self.assertFalse(report["activation_permitted"])
                    self.assertEqual(report["operations"], [])
                    self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_scope_must_name_the_identity_that_just_passed(self):
        def scope():
            return dict(outcome="allow", reason="approved", evidence="scope-v2", identity_evidence="other")

        report = self.run_gate(check_scope=scope)
        self.assertEqual((report["status"], report["reason"]), ("reject", "scope_identity_evidence_mismatch"))
        self.assertFalse(report["activation_permitted"])
        self.assertEqual(self.calls, ["identity"])

    def test_changes_seen_only_at_the_final_observation_also_require_manual_review(self):
        original = self.proof
        changed = copy.deepcopy(original)
        changed["revisions"]["candidate"] = "b" * 64
        checks = iter([original, original, original, original, changed])
        report = self.run_gate(read_isolation=lambda: next(checks))
        self.assertEqual(self.calls, ["identity", "scope", "authority"])
        self.assertEqual((report["status"], report["reason"]), ("manual", "preflight_evidence_invalidated"))
        self.assertFalse(report["activation_permitted"])

    def test_wrong_product_channel(self):
        self.document['instances'][1]['channel'] = 'personal'
        self.assertIn('product_channel_mismatch', [x['reason'] for x in plan_instances(self.document)['conflicts']])

    def test_sequence_real07_callback(self):
        result = self.run_gate()
        self.assertEqual(result['status'], 'checked')
        self.assertEqual(self.calls, ['identity', 'scope', 'authority'])
        self.assertFalse(result['activation_permitted'])
        self.assertEqual(result['steps'][-1]['evidence'], 'current-3')

    def test_missing_policy_not_approved(self):
        for field in ('read_isolation', 'check_identity', 'check_scope', 'check_deletion', 'current_authority'):
            with self.subTest(field=field):
                result = self.run_gate(**{field: None})
                self.assertEqual(result['status'], 'manual')
                self.assertFalse(result['activation_permitted'])

    def test_all_isolation_facts_required(self):
        for field in ('outbound_isolated', 'writers_stopped', 'triggers_inhibited', 'controller_exclusive'):
            self.proof[field] = False
            self.assertEqual(self.run_gate()['reason'], 'isolation_not_proven')
            self.proof[field] = True
        self.assertEqual(self.calls, [])

    def test_identity_reject_short_circuits(self):
        result = self.run_gate(check_identity=lambda: dict(status='reject', reason='identity_mismatch', contract_version=1, evidence='x'))
        self.assertEqual(result['status'], 'reject')
        self.assertEqual(self.calls, [])

    def test_scope_denied_or_manual_short_circuits(self):
        for outcome in ('deny', 'manual'):
            self.calls = []
            result = self.run_gate(check_scope=lambda: dict(outcome=outcome, reason='policy_pending', evidence=None))
            self.assertEqual(result['status'], 'reject' if outcome == 'deny' else 'manual')
            self.assertEqual(self.calls, ['identity'])

    def test_old_db_and_journal_cannot_self_approve(self):
        self.candidate['deletion_generation'] = 1
        self.candidate['journal_sha256'] = 'd' * 64
        self.assertEqual(self.run_gate()['reason'], 'deletion:deletion_authority_mismatch')

    def test_missing_backup_coverage(self):
        self.authority['replicas']['other'] = dict(generation=3, sha256='e' * 64)
        self.assertEqual(self.run_gate()['reason'], 'deletion:replica_coverage_incomplete')

    def test_authority_outage(self):

        def unavailable():
            raise OSError('synthetic')
        self.assertEqual(self.run_gate(current_authority=unavailable)['reason'], 'deletion:current_deletion_authority_unavailable')

    def test_each_revision_invalidates(self):
        for field in REVISION_FIELDS:
            self.proof["revisions"] = dict.fromkeys(REVISION_FIELDS, "a" * 64)

            def changed():
                self.proof['revisions'][field] = 'f' * 64
                return self.scope()
            self.assertEqual(self.run_gate(check_scope=changed)['reason'], 'preflight_evidence_invalidated', field)

    def test_malformed_decisions_and_no_silent_programming_error(self):
        for value in (None, {}, {'status': []}, dict(status='allow', reason='ok', contract_version=1, evidence=None)):
            self.assertEqual(self.run_gate(check_identity=lambda: value)['reason'], 'identity_decision_invalid')

        def broken():
            raise TypeError('bug')
        with self.assertRaises(TypeError):
            self.run_gate(check_identity=broken)
