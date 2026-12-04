import copy
from itertools import combinations
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from deploy.instance_preflight import inspect_local_paths, plan_instances, read_document
from deploy.recovery_preflight import REVISION_FIELDS, recovery_preflight


def inspect_bind_mount(source, target, config):
    subprocess.run(["mount", "--bind", source, target], check=True)
    try:
        inventory = read_document(Path(config))
        assert os.path.samefile(source, target)
        result = plan_instances(inventory, inspect_local_paths(inventory))
        print(json.dumps(result))
    finally:
        subprocess.run(["umount", target], check=True)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.inventory = read_document(Path(__file__).parents[1] / "deploy/instance-plan.example.json")

    def test_nested_paths_collide_between_instances_and_between_state_roles(self):
        left, right = self.inventory["instances"]
        right["paths"]["history"] = left["paths"]["backups"] + "/nested"
        result = plan_instances(self.inventory)
        self.assertIn({"reason": "cross_instance_path_overlap",
                       "resources": [left["instance"], "backups", right["instance"], "history"]}, result["conflicts"])
        for first, second in combinations(("console_state", "ledger", "history"), 2):
            with self.subTest(first=first, second=second):
                inventory = copy.deepcopy(self.inventory)
                paths = inventory["instances"][0]["paths"]
                paths[second] = paths[first] + "/nested"
                self.assertIn({"reason": "state_roles_overlap", "resources": [left["instance"], first, second]},
                              plan_instances(inventory)["conflicts"])

    @unittest.skipUnless(os.name == "posix", "Linux path ownership and inode observation")
    def test_alias_ancestors_and_hardlinked_files_are_read_only_observations(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "untrusted"
            root.mkdir()
            root.chmod(0o777)
            a, b = self.inventory["instances"]
            for row in (a, b):
                row["paths"] = {role: str(root / row["instance"] / role) for role in row["paths"]}
                for path in row["paths"].values():
                    Path(path).mkdir(mode=0o700, parents=True)
            shared = Path(a["paths"]["history"])
            linked = root / "linked"
            linked.symlink_to(shared, target_is_directory=True)
            b["paths"]["history"] = str(linked / "missing-leaf")
            left_file, right_file = root / "left-db", root / "right-db"
            left_file.write_bytes(b"preserved")
            os.link(left_file, right_file)
            a["paths"]["ledger"], b["paths"]["ledger"] = str(left_file), str(right_file)
            result = plan_instances(self.inventory, inspect_local_paths(self.inventory))
            conflicts = [(c["reason"], c["resources"]) for c in result["conflicts"]]
            for role in ("ledger", "history"):
                self.assertIn(("cross_instance_path_overlap", [a["instance"], role, b["instance"], role]), conflicts)
            self.assertIn(("path_alias_requires_canonical_plan", [b["instance"], "history"]), conflicts)
            self.assertIn(("controller_path_not_trusted", [a["instance"], "controller"]), conflicts)
            self.assertEqual(right_file.read_bytes(), b"preserved")
            self.assertFalse((shared / "missing-leaf").exists())
            self.assertEqual(result["operations"], [])

    @unittest.skipUnless(sys.platform == "linux", "requires a private Linux mount namespace")
    def test_bind_mount_and_owner_mismatch_are_observed_inside_a_private_namespace(self):
        if not all(shutil.which(program) for program in ("unshare", "mount", "umount")):
            self.skipTest("requires util-linux mount namespace tools")
        namespace = ["unshare", "--user", "--map-root-user", "--mount", "--propagation", "private"]
        if subprocess.run([*namespace,"true"], capture_output=True).returncode:
            self.skipTest("a private user/mount namespace is unavailable")
        repository = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a,b = self.inventory["instances"]
            for row in (a,b):
                row["paths"] = {role:str(root / row["instance"] / role) for role in row["paths"]}
                for directory in row["paths"].values():
                    Path(directory).mkdir(parents=True)
            source,target = Path(a["paths"]["history"]),Path(b["paths"]["history"])
            (source/"sentinel").write_bytes(b"fixture")
            document=root/"plan.json"
            document.write_text(json.dumps(self.inventory), encoding="utf8")
            script = "import sys; from test_ops_instance_inventory import inspect_bind_mount; inspect_bind_mount(*sys.argv[1:])"
            paths = os.pathsep.join(map(str,(repository,repository/"tests")))
            run = subprocess.run([*namespace,sys.executable,"-B","-c",script,str(source),str(target),str(document)],
                                 cwd=repository, env={**os.environ,"PYTHONPATH":paths}, text=True, capture_output=True)
            self.assertEqual(run.returncode,0,run.stderr)
            report=json.loads(run.stdout)
            self.assertIn({"reason":"cross_instance_path_overlap",
                           "resources":[a["instance"],"history",b["instance"],"history"]},report["conflicts"])
            self.assertIn({"reason":"data_owner_mismatch","resources":[a["instance"],"history"]},report["conflicts"])
            self.assertEqual(report["operations"],[])
            self.assertEqual((source/"sentinel").read_bytes(), b"fixture")
            self.assertFalse((target/"sentinel").exists())

    def test_current_checkers_accept_empty_evidence_only_for_non_allow_decisions(self):
        proof = {k: True for k in ("writers_stopped", "triggers_inhibited", "controller_exclusive", "outbound_isolated")}
        proof["revisions"] = dict.fromkeys(REVISION_FIELDS, "1" * 64)
        allow = dict(contract_version=1, status="allow", reason="accepted", evidence="identity")
        args = dict(read_isolation=lambda: proof, check_identity=lambda: allow, current_authority=lambda: {},
                    check_scope=lambda: dict(outcome="allow", reason="reviewed", evidence="scope", identity_evidence="identity"),
                    check_deletion=lambda *_: allow)
        for stage in ("identity", "scope", "deletion"):
            for status in ("allow", "manual", "reject"):
                for evidence in (None, ""):
                    with self.subTest(stage=stage, status=status, evidence=evidence):
                        decision = dict(allow, status=status, evidence=evidence, reason="observed")
                        if stage == "scope":
                            decision = dict(outcome="deny" if status == "reject" else status, evidence=evidence,
                                            reason="observed", identity_evidence="identity")
                        report = recovery_preflight({}, **{**args, "check_" + stage: lambda *_: decision})
                        self.assertEqual(report["status"], "reject" if status == "allow" else status)
                        self.assertEqual(report["reason"], stage + ("_decision_invalid" if status == "allow" else ":observed"))
                        self.assertFalse(report["activation_permitted"])
        for stage in ("identity", "deletion"):
            for version in (True, 2, None):
                bad = dict(allow, contract_version=version)
                report = recovery_preflight({}, **{**args, "check_" + stage: lambda *_: bad})
                self.assertEqual(report["reason"], stage + "_decision_invalid")
        for error in (OSError(), TimeoutError()):
            def unavailable(*_):
                raise error
            for callback in ("read_isolation", "check_identity", "check_scope", "check_deletion"):
                report = recovery_preflight({}, **{**args, callback: unavailable})
                self.assertEqual((report["status"], report["reason"]),
                                 ("manual", "current_authority_or_measurement_unavailable"))
