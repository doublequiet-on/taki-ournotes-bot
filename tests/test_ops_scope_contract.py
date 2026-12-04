import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

from deploy.product_identity import check_scope_binding
from ournotes_bot.application.model_config import ConfigSnapshot, group_subject
from ournotes_bot.domain.model_calls import ModelError
import test_offline_release_build as identity_fixtures


class ScopeContractTests(unittest.TestCase):
    def test_explicit_group_binding_precedes_group_admission_without_opening_private_use(self):
        member = SimpleNamespace(kind="group", conversation_id="a", user_id="speaker")
        snapshot = ConfigSnapshot(None, (("group","a","speaker","reviewed-user"),),
                                  group_admissions=("a",), identity_namespace=("instance","app"))
        self.assertEqual(snapshot.subject(member), "reviewed-user")
        self.assertNotEqual(snapshot.subject(member), group_subject("instance","app","a","speaker"))
        self.assertEqual(snapshot.subject(SimpleNamespace(kind="group",conversation_id="a",user_id="other")),
                         group_subject("instance","app","a","other"))
        with self.assertRaisesRegex(ModelError, "identity_unverified"):
            snapshot.subject(SimpleNamespace(kind="c2c",conversation_id="a",user_id="speaker"))

    def test_identity_decisions_cross_into_scope_store_without_running_approval_on_denial(self):
        root = Path(__file__).resolve().parents[1]
        node = shutil.which("node")
        if not node:
            self.skipTest("requires the supported Koishi Node runtime")
        version = subprocess.check_output([node,"-p","process.versions.node"], text=True).strip()
        major, minor, *_ = map(int,version.split("."))
        if major != 24 or minor < 19:
            self.skipTest("requires Koishi's Node 24.19+ runtime")
        fixture = identity_fixtures.ProductIdentityTests()
        fixture.setUp()
        binding = {"contract_version":1,"manifest_sha256":fixture.e["manifest_sha256"]}
        cases = []
        for candidate, expected, reason in ((fixture.c, fixture.e, "identity_verified"),
                ({**fixture.c,"instance":"foreign"},fixture.e,"identity_mismatch"),
                (fixture.c,{**fixture.e,"schemas":{"ledger":0}},"schema_incompatible"),
                ({},fixture.e,"malformed_contract")):
            decision = check_scope_binding(binding,candidate,expected,fixture.o)
            self.assertEqual(decision["reason"], reason)
            if reason == "malformed_contract":
                self.assertEqual(decision,{"outcome":"deny","reason":reason,"evidence":""})
            cases.append(decision)
        source = """
import {readFileSync} from 'node:fs';
const [adapter,store,dir]=process.argv.slice(1);
const {productIdentityAdapter,productIdentityChecker}=await import(adapter);
const {ScopeStore}=await import(store);
const {binding,cases}=JSON.parse(readFileSync(0,'utf8'));
const results=cases.map(decision=>{
  let approved=0;
  const authority={identity:productIdentityAdapter(()=>({binding,decision,checkerCommit:productIdentityChecker})),
    approval(){approved++;return {outcome:'manual',reason:'human_review',evidence:'fixture'};}};
  return [new ScopeStore(dir,authority).recovery(),approved];
});
process.stdout.write(JSON.stringify(results));
"""
        with tempfile.TemporaryDirectory() as folder:
            document = dict(schema=1,generation=1,approval="fixture",binding=binding,groups={"kind":"all"},
                            announcements={"kind":"none"},c2c={"kind":"none"})
            (Path(folder)/"approved-scope.v1.json").write_text(json.dumps(document), encoding="utf8")
            result = subprocess.run([node,"--experimental-transform-types","--input-type=module","-e",source,
                                     (root/"koishi/src/scope-identity.ts").as_uri(),
                                     (root/"koishi/src/scope-authority.ts").as_uri(),folder],
                                    text=True,input=json.dumps(dict(binding=binding,cases=cases)),capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
        first,*others = json.loads(result.stdout)
        self.assertEqual(first,[{"outcome":"manual","reason":"human_review","evidence":"fixture",
                                 "identity_evidence":cases[0]["evidence"]},1])
        self.assertEqual(others,[[case,0] for case in cases[1:]])
