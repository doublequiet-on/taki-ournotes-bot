"""Offline Linux backend contracts: no real network, service, or credentials."""
from dataclasses import asdict
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import sys
import unittest
from unittest.mock import Mock, patch

from deploy.linux_backend import (GIB, JOBS, LinuxBackend, Rejected, Deferred,
                                 extract_archive, fingerprints, tree_digest)
from deploy.linux_backend import environment_digest, recover_engine, validate_config
from deploy.linux_backend import run_bounded, freeze_release, status_document, human_status, main
from deploy.linux_backend import knowledge_bundle_spec, backup_file_budget, offline_ci_artifact_name
from deploy.linux_updater import Engine, Release, RunResult, atomic_json


A, B = "a" * 40, "b" * 40


class LinuxBackendTests(unittest.TestCase):
    def test_migrate_cli_requires_explicit_target_and_reports_unsuccessful_exit(self):
        from types import SimpleNamespace
        config = self.root / 'cli-config.json'
        config.write_text(json.dumps(self.config))
        marker = self.root / 'installation.json'
        marker.write_text(json.dumps({'phase': 'installed'}))
        def selected_path(value):
            return marker if value == '/usr/local/lib/taki-updater/installation.json' else Path(value)
        backend = Mock(koishi=None)
        engine = Mock(backend=backend)
        with patch('deploy.linux_backend.os', SimpleNamespace(name='posix', geteuid=lambda: 0)), \
             patch('deploy.linux_backend.trusted'), patch('deploy.linux_backend.validate_config'), \
             patch('deploy.linux_backend.Path', side_effect=selected_path), \
             patch('deploy.linux_backend.LinuxBackend', return_value=backend), \
             patch('deploy.linux_backend.Engine', return_value=engine) as factory, patch('builtins.print'):
            for status in ('updated', 'up_to_date', 'paused', 'rejected', 'deferred', 'busy'):
                engine.run.return_value = RunResult(status, B)
                self.assertEqual(main(['--config', str(config), 'migrate', '--target-commit', B]),
                                 0 if status in ('updated', 'up_to_date') else 1)
                self.assertEqual(factory.call_args.kwargs['migration_target'], B)
                self.assertEqual(backend.migration_target, B)
            self.assertEqual(main(['--config', str(config), 'migrate']), 1)
            self.assertEqual(main(['--config', str(config), 'check', '--target-commit', B]), 1)
            marker.write_text(json.dumps({'phase': 'preparing'}))
            self.assertEqual(main(['--config', str(config), 'migrate', '--target-commit', B]), 1)

    @unittest.skipUnless(sys.version_info>=(3,11),'controller runs on CPython 3.12')
    def test_knowledge_cannot_override_a_base_lock_pin(self):
        self.config['knowledge_bundle']={'commit':B,'sha256':'c'*64}
        release=self.candidate();root=Path(release.code_dir).parent
        (Path(release.code_dir)/'pyproject.toml').write_text('[project.optional-dependencies]\nknowledge=["onnxruntime==1.23.2","tokenizers==0.22.2","numpy==2.2.6"]\n')
        payload=root/'payload';payload.mkdir();(payload/'requirements.lock').write_text('packaging==1 --hash=sha256:'+'f'*64+'\n')
        archive=self.backend.state/'knowledge-bundles'/(B+'.zip');archive.parent.mkdir();archive.write_bytes(b'fixture')
        roots={'onnxruntime':'1.23.2','tokenizers':'0.22.2','numpy':'2.2.6'}
        def unpack(path,destination,commit,expected):
            destination.mkdir();text='\n'.join(k+'=='+v+' --hash=sha256:'+'f'*64 for k,v in dict(roots,packaging='2').items())
            (destination/'requirements.lock').write_text(text+'\n');return {'roots':roots}
        with patch('deploy.linux_backend.trusted'),patch('deploy.linux_backend.unpack_dependency_bundle',side_effect=unpack):
            with self.assertRaisesRegex(Rejected,'knowledge_base_lock_conflict'):self.backend._prepare_knowledge_payload(release)

    def test_knowledge_sandbox_exposes_only_cpuinfo_with_host_proc_replaced(self):
        self.config['knowledge_bundle']={'commit':B,'sha256':'c'*64}
        release=self.candidate()
        with patch.object(self.backend,'_sandbox_cpuinfo',return_value=self.root/'cpuinfo'):
            self.backend._sandbox(release,['python','-c','pass'],'knowledge-imports')
        argv=self.calls[-1][0]
        for value in ('PrivateNetwork=yes','User=ubuntu','NoNewPrivileges=yes','MemoryMax=768M',
                      'TemporaryFileSystem=/proc:ro,size=1M',
                      'BindReadOnlyPaths='+str(self.root/'cpuinfo')+':/proc/cpuinfo'):
            self.assertIn(value,argv)
        hidden=next(a for a in argv if a.startswith('InaccessiblePaths='))
        self.assertIn('-'+str(self.base/'config'),hidden)
        self.assertIn('ProtectHome=tmpfs',argv)

    def test_successful_knowledge_prepare_is_sealed_after_import_and_catches_drift(self):
        self.state(transaction=dict(phase='preparing',commit=B,previous=asdict(self.baseline),candidate=None))
        self.backend.current_release=lambda:self.baseline
        self.config['knowledge_bundle']={'commit':B,'sha256':'c'*64}
        roots={'onnxruntime':'1.23.2','numpy':'2.2.6','tokenizers':'0.22.2'}
        timeline=[]
        def unpack(archive,payload,commit,expected):payload.mkdir()
        def extract(archive,code,commit):code.mkdir();(code/'critical.py').write_text('original')
        def sandbox(release,args,step,**kwargs):
            timeline.append(step)
            if step=='knowledge-install':(Path(release.venv_dir)/'dependency').write_text('installed')
        with patch('deploy.linux_backend.require_target'),patch('deploy.linux_backend.get_bundle',return_value=(self.root/'x','f'*64)), \
             patch('deploy.linux_backend.unpack_bundle',side_effect=unpack),patch('deploy.linux_backend.extract_archive',side_effect=extract), \
             patch.object(self.backend,'_check_reviewed_fingerprints'), \
             patch.object(self.backend,'_prepare_knowledge_payload',return_value={'roots':roots}), \
             patch.object(self.backend,'_sandbox',side_effect=sandbox), \
             patch('deploy.linux_backend.freeze_release',side_effect=lambda _:timeline.append('freeze')):
            release=self.backend.prepare(B)
        self.assertLess(timeline.index('knowledge-install'),timeline.index('knowledge-imports'))
        self.assertLess(timeline.index('knowledge-imports'),timeline.index('dependencies'))
        self.assertLess(timeline.index('tests'),timeline.index('freeze'))
        record=self.backend._manifest(release)
        self.assertEqual(record['knowledge_bundle'],dict(self.config['knowledge_bundle'],roots=roots))
        (Path(release.venv_dir)/'dependency').unlink()
        with self.assertRaisesRegex(Rejected,'release_environment_drift'):self.backend._manifest(release)

    def test_knowledge_configuration_is_optional_and_commit_pinned(self):
        self.assertIsNone(knowledge_bundle_spec({}))
        self.assertEqual(knowledge_bundle_spec({'knowledge_bundle':{'mode':'release'}}),{'mode':'release'})
        spec={'commit':B,'sha256':'c'*64}
        self.assertEqual(knowledge_bundle_spec({'knowledge_bundle':spec}),spec)
        for value in (None,{},dict(spec,path='/tmp/untrusted'),dict(spec,commit='main')):
            with self.assertRaisesRegex(Rejected,'configuration_invalid'):
                knowledge_bundle_spec({'knowledge_bundle':value})

    @unittest.skipUnless(sys.version_info>=(3,11),'controller runs on CPython 3.12')
    def test_release_knowledge_resolves_exact_commit_without_rewriting_config(self):
        self.config['knowledge_bundle']={'mode':'release'}
        release=self.candidate(); root=Path(release.code_dir).parent
        roots={'onnxruntime':'1.23.2','tokenizers':'0.22.2','numpy':'2.2.6'}
        (Path(release.code_dir)/'pyproject.toml').write_text('[project.optional-dependencies]\nknowledge='+json.dumps([k+'=='+v for k,v in roots.items()])+'\n')
        payload=root/'payload';payload.mkdir();(payload/'requirements.lock').write_text('')
        def unpack(path,destination,commit,sha):
            self.assertEqual((commit,sha),(B,'f'*64));destination.mkdir()
            (destination/'requirements.lock').write_text('\n'.join(k+'=='+v+' --hash=sha256:'+'f'*64 for k,v in roots.items()))
            return {'roots':roots}
        with patch.object(self.backend,'_knowledge_archive',return_value=(self.root/'archive','f'*64)) as fetch, \
             patch('deploy.linux_backend.trusted'),patch('deploy.linux_backend.unpack_dependency_bundle',side_effect=unpack), \
             patch.object(Path,'exists',return_value=True):
            row=self.backend._prepare_knowledge_payload(release)
        fetch.assert_called_once_with(B)
        self.assertEqual(row['resolved_spec'],{'commit':B,'sha256':'f'*64})
        self.assertEqual(self.config['knowledge_bundle'],{'mode':'release'})

    def test_combination_auto_stage_is_opt_in_and_always_verifies_existing_pair(self):
        from deploy.koishi_control import KoishiControl
        control=KoishiControl(self.backend); release=self.candidate()
        control.combination=Mock(return_value=('verified',{}))
        with patch('deploy.offline_bundle.get_bundle') as download:
            self.assertIsNone(control.prefetch(B))
            self.assertEqual(control.prepare(release),('verified',{}))
            download.assert_not_called()
        self.config.update(koishi_auto_stage=True,koishi_combinations=str(self.root/'combinations'))
        (self.root/'combinations'/B).mkdir(parents=True)
        with patch('deploy.linux_backend.trusted'),patch.object(control,'prefetch') as download:
            self.assertEqual(control.prepare(release),('verified',{}))
            download.assert_not_called()
        self.assertEqual(control.combination.call_count,2)

    def test_configured_sidecar_cannot_silently_skip_for_another_commit(self):
        self.backend.config['knowledge_bundle']={'commit':A,'sha256':'c'*64}
        with self.assertRaisesRegex(Rejected,'knowledge_bundle_commit_mismatch'):
            self.backend._prepare_knowledge_payload(Release(B,'/candidate/code','/candidate/venv'))

    def test_knowledge_install_is_offline_before_digest_and_failure_never_seals(self):
        self.state(transaction=dict(phase='preparing',commit=B,previous=asdict(self.baseline),candidate=None))
        self.backend.current_release=lambda:self.baseline
        self.backend.config['knowledge_bundle']={'commit':B,'sha256':'c'*64}
        def unpack(archive,payload,commit,expected):payload.mkdir()
        def extract(archive,code,commit):code.mkdir();(code/'critical.py').write_text('original')
        calls=[]
        def sandbox(release,args,step,**kwargs):
            calls.append((step,args,kwargs))
            if step=='knowledge-install':raise Rejected('command_failed')
        with patch('deploy.linux_backend.require_target'),patch('deploy.linux_backend.get_bundle',return_value=(self.root/'x','f'*64)), \
             patch('deploy.linux_backend.unpack_bundle',side_effect=unpack),patch('deploy.linux_backend.extract_archive',side_effect=extract), \
             patch.object(self.backend,'_check_reviewed_fingerprints'), \
             patch.object(self.backend,'_prepare_knowledge_payload',return_value={'roots':{'numpy':'2.2.6'}}), \
             patch.object(self.backend,'_sandbox',side_effect=sandbox),patch('deploy.linux_backend.freeze_release') as freeze:
            with self.assertRaisesRegex(Rejected,'command_failed'):self.backend.prepare(B)
        freeze.assert_not_called()
        self.assertFalse(json.loads((self.backend.manifests/(B+'.json')).read_text())['prepared'])
        step,args,opts=calls[-1]
        self.assertEqual(step,'knowledge-install');self.assertTrue(opts['offline'])
        for flag in ('--no-index','--no-deps','--require-hashes'):self.assertIn(flag,args)
        self.assertFalse(any(s=='installed' for s,_,_ in calls))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.base = self.root / "taki"
        self.baseline_code = self.base / "releases" / "baseline-snapshot"
        self.baseline_code.mkdir(parents=True)
        (self.baseline_code / "critical.py").write_text("original")
        self.baseline = Release(A, str(self.baseline_code), str(self.base / "venv"))
        self.config = {"base": str(self.base), "state_dir": str(self.root / "state"),
            "baseline": asdict(self.baseline), "baseline_digest": tree_digest(self.baseline_code),
            "health_seconds": 6, "stable_seconds": 2,
            "credential_paths": [str(self.base / "config")]}
        self.backend = LinuxBackend(self.config)
        self.calls = []
        self.backend.run = self.runner

    def runner(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return ""

    def candidate(self, sha=B):
        root = self.base / "releases" / sha
        (root / "code").mkdir(parents=True)
        (root / "venv").mkdir()
        (root / "code" / "critical.py").write_text("original")
        release = Release(sha, str(root / "code"), str(root / "venv"))
        atomic_json(self.backend.manifests / (sha + ".json"), {
            "release": asdict(release), "owner": "taki-linux-updater-v1", "prepared": True,
            "digest": tree_digest(root / "code"), "environment_digest": environment_digest(root / "venv")})
        return release

    def test_read_only_status_includes_progress_without_backend_or_state_writes(self):
        self.state(transaction=dict(phase="preparing", commit=B, previous=asdict(self.baseline), candidate=None))
        cache = self.backend.state / "bundle-cache"
        cache.mkdir()
        row = dict(version=1, commit=B, stage="downloading", route="asset_api",
                   received_bytes=1048576, expected_bytes=4194304, at="2026-10-04T00:00:00+00:00")
        atomic_json(cache / (B + ".download.json"), row)
        before = (self.backend.state / "state.json").read_bytes()
        backend = Mock()
        with patch("deploy.linux_backend.trusted"):
            result = status_document(Engine(self.backend.state, backend))
        backend.assert_not_called()
        self.assertFalse(backend.mock_calls)
        self.assertEqual((self.backend.state / "state.json").read_bytes(), before)
        self.assertEqual(result["observed_target"], B)
        self.assertEqual(result["download"]["received_bytes"], 1048576)
        output = human_status(result)
        self.assertIn("1.00 MB / 4.00 MB", output)
        self.assertIn("官方资产 API", output)
        self.assertIn("准备候选版本", output)
        self.assertIn("实际进程版本和 QQ 功能另行核验", output)

    def test_status_explains_waiting_for_retry_and_preserves_legacy_failure(self):
        self.state(download_retries={B: dict(attempts=3, after=1791073800)},
                   events=[dict(status="deferred", commit=B, reason="bundle_network_unavailable")])
        engine = Engine(self.backend.state, backend=None)
        output = human_status(status_document(engine))
        self.assertIn("等待下次重试，旧版未切换", output)
        self.assertIn("最早再次尝试（UTC）", output)
        self.state(failed={B: dict(reason="bundle_retry_exhausted")},
                   events=[dict(status="rejected", commit=B)])
        self.assertIn("该版本被阻止", human_status(status_document(engine)))
        self.assertIn(B, engine.load_state()["failed"])

    def test_status_invalid_or_symlink_progress_is_rejected_without_mutation(self):
        self.state(events=[dict(status="deferred", commit=B)])
        cache = self.backend.state / "bundle-cache"
        cache.mkdir()
        path = cache / (B + ".download.json")
        atomic_json(path, dict(version=1, commit=B, stage="downloading", route="untrusted",
                              received_bytes=0, expected_bytes=10, at="2026-10-04T00:00:00Z"))
        before = path.read_bytes()
        with patch("deploy.linux_backend.trusted"):
            with self.assertRaisesRegex(Rejected, "download_progress_invalid"):
                status_document(Engine(self.backend.state, backend=None))
        self.assertEqual(path.read_bytes(), before)
        with patch("deploy.linux_backend.trusted", side_effect=Rejected("controller_path_not_trusted")):
            with self.assertRaisesRegex(Rejected, "controller_path_not_trusted"):
                status_document(Engine(self.backend.state, backend=None))

    def test_human_option_cannot_trigger_update_and_uninitialized_is_clear(self):
        self.assertIn("尚未初始化", human_status({"status": "uninitialized"}))
        with patch("deploy.linux_backend.LinuxBackend") as backend, patch("builtins.print") as printer:
            self.assertEqual(main(["check", "--human"]), 1)
        backend.assert_not_called()
        self.assertIn("human_status_only", printer.call_args.args[0])

    def ci_rows(self):
        repo = {"id": 1388384844, "full_name": "doublequiet-on/taki-ournotes-bot"}
        return {"workflow_runs": [{"repository": repo, "head_repository": repo, "id": 123, "run_number": 12, "run_attempt": 2,
            "head_sha": B, "head_branch": "main", "event": "push", "name": "Checks",
            "path": ".github/workflows/checks.yml", "status": "completed", "conclusion": "success"}]}, {
            "total_count": 2, "jobs": [{"name": name, "head_sha": B, "run_id": 123,
            "status": "completed", "conclusion": "success"} for name in JOBS]}

    def policy(self):
        paths = ["critical.py", "absent.py"]
        policy = self.root / "policy.json"
        policy.write_text(json.dumps({"version": 2, "critical_paths": paths, "reviews": [{
            "fingerprints": fingerprints(self.baseline_code, paths),
            "forward_and_rollback_data_compatible": True, "schema_contract": "schema1",
            "evidence": "explicit operator review"}]}))
        self.config.update(compatibility_paths=paths, compatibility_policy=str(policy))
        for field in ("compatibility_gate", "compatibility_fixture"):
            path = self.root / field
            path.write_text("frozen")
            self.config[field] = str(path)
            self.config[field + "_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        return policy

    def test_ci_requires_exact_push_main_and_both_python_jobs(self):
        runs, jobs = self.ci_rows()
        with patch.object(self.backend, "_json", side_effect=[runs, jobs]) as api:
            self.backend.check_ci(B)
        self.assertIn("head_sha=" + B, api.call_args_list[0].args[0])
        self.assertIn("/attempts/2/jobs", api.call_args_list[1].args[0])
        jobs["jobs"].pop()
        with patch.object(self.backend, "_json", side_effect=[runs, jobs]):
            with self.assertRaisesRegex(Rejected, "ci_required_jobs_missing"):
                self.backend.check_ci(B)

    def test_ci_read_interruption_never_permanently_blocks_target(self):
        class Broken(io.BytesIO):
            def read(self, *args):
                raise http.client.IncompleteRead(b"", 30)
        self.state()
        engine = Engine(self.backend.state, self.backend)
        with patch.object(self.backend, "current_release", return_value=self.baseline), \
             patch.object(self.backend, "resolve_main", return_value=B), \
             patch.object(self.backend, "prepare", side_effect=Deferred("bundle_not_published")) as prepare, \
             patch("deploy.linux_backend.urllib.request.urlopen", side_effect=lambda *a, **k: Broken()) as fetch:
            for _ in range(2):
                result = engine.run()
                self.assertEqual((result.status, result.reason), ("deferred", "github_unavailable"))
                self.assertNotIn(B, engine.load_state()["failed"])
            self.assertEqual(fetch.call_count, 2)
            prepare.assert_not_called()
            runs, jobs = self.ci_rows()
            fetch.side_effect = [io.BytesIO(json.dumps(runs).encode()), io.BytesIO(json.dumps(jobs).encode())]
            result = engine.run()
            self.assertEqual((result.status, result.reason), ("deferred", "bundle_not_published"))
            prepare.assert_called_once_with(B)
            self.assertNotIn(B, engine.load_state()["failed"])

    def test_actual_failed_ci_stays_blocked_after_transport_fix(self):
        runs, _ = self.ci_rows()
        runs["workflow_runs"][0]["conclusion"] = "failure"
        self.state()
        engine = Engine(self.backend.state, self.backend)
        with patch.object(self.backend, "current_release", return_value=self.baseline), \
             patch.object(self.backend, "resolve_main", return_value=B), \
             patch.object(self.backend, "prepare") as prepare, \
             patch("deploy.linux_backend.urllib.request.urlopen", return_value=io.BytesIO(json.dumps(runs).encode())) as fetch:
            self.assertEqual(engine.run().reason, "ci_failed")
            self.assertEqual(engine.run().status, "blocked")
            fetch.assert_called_once()
            prepare.assert_not_called()

    def test_ci_rejects_other_sha_even_if_workflow_green(self):
        runs, jobs = self.ci_rows()
        jobs["jobs"][0]["head_sha"] = A
        with patch.object(self.backend, "_json", side_effect=[runs, jobs]):
            with self.assertRaisesRegex(Rejected, "ci_required_job_failed"):
                self.backend.check_ci(B)

    def test_transferred_repository_is_accepted_only_with_original_id(self):
        runs, jobs = self.ci_rows()
        repo = {"id": 1388384844, "full_name": "haneoka-gakuen/taki-ournotes-bot"}
        runs["workflow_runs"][0].update(repository=repo, head_repository=repo)
        with patch.object(self.backend, "_json", side_effect=[runs, jobs]) as api:
            self.backend.check_ci(B)
        self.assertIn("/repositories/1388384844/", api.call_args_list[0].args[0])
        runs["workflow_runs"][0]["head_repository"] = dict(repo, id=42)
        with patch.object(self.backend, "_json", side_effect=[runs]):
            with self.assertRaisesRegex(Deferred, "ci_missing"):
                self.backend.check_ci(B)

    def sole_run_evidence(self):
        runs, jobs = self.ci_rows()
        repo = {"id": 1388384844, "full_name": "haneoka-gakuen/taki-ournotes-bot"}
        run = dict(runs["workflow_runs"][0], repository=repo, head_repository=repo,
                   workflow_id=91, check_suite_id=71)
        suite = {"id": 71, "head_sha": B, "head_branch": "main", "app": {"slug": "github-actions"},
                 "repository": repo, "status": "completed", "conclusion": "success"}
        return {"total_count": 0, "workflow_runs": []}, {"workflow_runs": [run]}, {
            "total_count": 1, "check_suites": [suite]}, run, jobs

    def test_missing_index_uses_only_latest_attempt_from_sole_commit_suite(self):
        empty, recent, suites, run, jobs = self.sole_run_evidence()
        current = dict(run, run_attempt=3)
        publish = dict(jobs["jobs"][0], name="publish-linux-bundle")
        jobs = {"total_count": len(jobs["jobs"]) + 1, "jobs": jobs["jobs"] + [publish]}
        with patch.object(self.backend, "_json", side_effect=[empty, recent, suites, current, jobs, suites, current]) as api:
            self.backend.check_ci(B)
        self.assertIn("/attempts/3/jobs", api.call_args_list[4].args[0])
        self.assertEqual(self.backend._published_ci_run, (B, run["id"]))

    def test_missing_index_requires_unambiguous_run_and_stable_attempt(self):
        empty, recent, suites, run, jobs = self.sole_run_evidence()
        another_suite = dict(suites, total_count=2, check_suites=suites["check_suites"] * 2)
        wrong_suite = dict(suites, check_suites=[dict(suites["check_suites"][0], id=72)])
        wrong_repo = {"full_name": "other/taki-ournotes-bot"}
        for responses in ([empty, {"workflow_runs": []}], [empty, {"workflow_runs": [run, run]}],
                          [empty, recent, another_suite], [empty, recent, wrong_suite],
                          [empty, recent, suites, dict(run, event="pull_request")],
                          [empty, recent, suites, dict(run, head_sha=A)],
                          [empty, recent, suites, dict(run, head_branch="side")],
                          [empty, recent, suites, dict(run, repository=wrong_repo)],
                          [empty, recent, suites, dict(run, head_repository=wrong_repo)],
                          [empty, recent, suites, dict(run, workflow_id=92)],
                          [empty, recent, suites, dict(run, path=".github/workflows/other.yml")],
                          [empty, recent, suites, run, jobs, another_suite],
                          [empty, recent, suites, run, jobs, suites, dict(run, run_attempt=3)]):
            with self.subTest(last=responses[-1]), patch.object(self.backend, "_json", side_effect=responses):
                with self.assertRaises(Deferred):
                    self.backend.check_ci(B)
                self.assertIsNone(self.backend._published_ci_run)

    def test_sole_run_preserves_pending_failure_and_job_gates(self):
        empty, recent, suites, run, jobs = self.sole_run_evidence()
        for status, conclusion, error in [("in_progress", None, Deferred), ("completed", "failure", Rejected)]:
            with self.subTest(status=status):
                current = dict(run, run_attempt=3, status=status, conclusion=conclusion)
                suite = dict(suites["check_suites"][0], status=status, conclusion=conclusion)
                with patch.object(self.backend, "_json", side_effect=[empty, recent, dict(suites, check_suites=[suite]), current]):
                    with self.assertRaises(error):
                        self.backend.check_ci(B)
        for invalid in (dict(jobs, jobs=jobs["jobs"][1:]),
                        dict(jobs, jobs=[dict(job, head_sha=A) for job in jobs["jobs"]])):
            with patch.object(self.backend, "_json", side_effect=[empty, recent, suites, run, invalid]):
                with self.assertRaises(Rejected):
                    self.backend.check_ci(B)
                self.assertIsNone(self.backend._published_ci_run)

    def test_pending_latest_ci_does_not_fall_back_to_old_green(self):
        runs, _ = self.ci_rows()
        newer = dict(runs["workflow_runs"][0], run_attempt=3, status="in_progress")
        runs["workflow_runs"].append(newer)
        with patch.object(self.backend, "_json", return_value=runs):
            with self.assertRaisesRegex(Deferred, "ci_pending"):
                self.backend.check_ci(B)

    def test_pull_request_checks_do_not_qualify(self):
        runs, _ = self.ci_rows()
        runs["workflow_runs"][0]["event"] = "pull_request"
        with patch.object(self.backend, "_json", return_value=runs):
            with self.assertRaisesRegex(Deferred, "ci_missing"):
                self.backend.check_ci(B)

    def test_network_failure_is_transient_without_service_calls(self):
        with patch("deploy.linux_backend.urllib.request.urlopen", side_effect=OSError):
            with self.assertRaisesRegex(Deferred, "github_unavailable"):
                self.backend.resolve_main()
        self.assertFalse(self.calls)

    def test_missing_policy_blocks_even_prepared_candidate(self):
        with self.assertRaisesRegex(Rejected, "compatibility_review_required"):
            self.backend.verify_compatibility(self.baseline, self.candidate())
        self.assertFalse(self.calls)

    def test_review_is_hash_based_and_runs_frozen_gate_offline(self):
        candidate = self.candidate()
        self.policy()
        with patch("deploy.linux_backend.trusted"):
            self.backend.verify_compatibility(self.baseline, candidate)
        command = self.calls[0][0]
        self.assertIn("PrivateNetwork=yes", command)
        self.assertIn("ProtectHome=tmpfs", command)
        self.assertIn(self.config["compatibility_gate"], command)
        self.assertIn("--repo", command)
        self.assertNotIn("--record-only", command)

    def test_changed_critical_source_requires_new_review(self):
        candidate = self.candidate()
        self.policy()
        (Path(candidate.code_dir) / "critical.py").write_text("schema2")
        manifest = self.backend.manifests / (B + ".json")
        record = json.loads(manifest.read_text())
        record["digest"] = tree_digest(Path(candidate.code_dir))
        atomic_json(manifest, record)
        with patch("deploy.linux_backend.trusted"):
            with self.assertRaisesRegex(Rejected, "compatibility_review_required"):
                self.backend.verify_compatibility(self.baseline, candidate)
        self.assertFalse(self.calls)

    def test_gate_digest_changes_block_before_execution(self):
        candidate = self.candidate()
        self.policy()
        Path(self.config["compatibility_gate"]).write_text("unreviewed")
        with patch("deploy.linux_backend.trusted"):
            with self.assertRaisesRegex(Rejected, "compatibility_gate_untrusted"):
                self.backend.verify_compatibility(self.baseline, candidate)
        self.assertFalse(self.calls)

    def test_baseline_drift_prevents_activation(self):
        (self.baseline_code / "critical.py").write_text("changed")
        with self.assertRaisesRegex(Rejected, "baseline_code_drift"):
            self.backend.activate(self.baseline)
        self.assertFalse(self.calls)

    def test_arbitrary_release_paths_not_accepted(self):
        release = Release(B, str(self.root / "outside"), str(self.root / "outside-venv"))
        with self.assertRaisesRegex(Rejected, "release_path_not_allowed"):
            self.backend._manifest(release)

    def test_digest_ignores_runtime_data_but_includes_nested_source_data(self):
        root = self.baseline_code
        before = tree_digest(root)
        (root / "data").mkdir()
        (root / "data" / "cache.json").write_text("private runtime data")
        self.assertEqual(tree_digest(root), before)
        (root / "src" / "data").mkdir(parents=True)
        (root / "src" / "data" / "reader.py").write_text("source")
        self.assertNotEqual(tree_digest(root), before)

    def test_candidate_runner_has_no_live_environment_and_restricted_resources(self):
        release = self.candidate()
        self.backend._sandbox(release, ["/usr/bin/python3.12", "-m", "unittest"], "tests", offline=True)
        command, options = self.calls[0]
        for item in ("User=ubuntu", "NoNewPrivileges=yes", "PrivateNetwork=yes", "MemoryMax=768M",
                     "CPUQuota=50%", "ProtectHome=tmpfs", "QQ_APP_ID=", "QQ_APP_SECRET=", "AI_API_KEY=", "-i"):
            self.assertIn(item, command)
        self.assertIn("InaccessiblePaths=/proc -/run/user -/run/dbus -" + str(self.base / "config"), command)
        self.assertIn("SystemCallFilter=~ptrace process_vm_readv process_vm_writev", command)
        self.assertEqual(len(self.calls), 1)  # Collected successful units need no second stop.
        self.assertEqual(options["budget_root"], Path(release.code_dir).parent)

    def test_note_preparation_exposes_only_persistent_artwork_not_other_shared_data(self):
        release = self.candidate()
        self.config['credential_paths'] = [str(self.base / 'config'), str(self.base / 'data'), str(self.base / 'logs')]
        self.backend._prepare_note_assets(release)
        command = next(argv for argv, _ in self.calls if argv[0] == '/usr/bin/systemd-run')
        mounted = next(v for v in command if v.startswith('BindPaths=')).split('=',1)[1].split()
        writable = next(v for v in command if v.startswith('ReadWritePaths=')).split('=',1)[1].split()
        self.assertEqual(mounted, [str(Path(release.code_dir).parent), str(self.base / 'data/game-assets')])
        self.assertEqual(writable, mounted)
        self.assertNotIn('BindPaths=' + str(self.base / 'data'), command)
        hidden = next(v for v in command if v.startswith('InaccessiblePaths='))
        self.assertIn(str(self.base / 'config'), hidden)
        self.assertIn(str(self.base / 'logs'), hidden)
        self.assertNotIn('-' + str(self.base / 'data'), hidden.split())
        self.assertIn('ProtectHome=tmpfs', command)
        self.assertIn('User=ubuntu', command)
        for option in ('QQ_APP_ID=', 'QQ_APP_SECRET=', 'AI_API_KEY='):
            self.assertIn(option, command)
        self.assertNotIn('PrivateNetwork=yes', command)
        self.assertFalse(any(argv[:2] == ['/usr/bin/systemctl', 'stop'] for argv, _ in self.calls))

    def test_different_release_preparations_keep_the_same_persistent_note_cache(self):
        cache=self.base/'data/game-assets'
        cache.mkdir(parents=True)
        existing=cache/'old-version-hash.png'
        existing.write_bytes(b'previous verified version')
        for sha in (B,'c'*40):
            self.backend._prepare_note_assets(self.candidate(sha))
        commands=[argv for argv,_ in self.calls if argv[0]=='/usr/bin/systemd-run']
        self.assertEqual(len(commands),2)
        self.assertTrue(all(argv[-2:]==['--cache-dir',str(cache)] for argv in commands))
        self.assertEqual(existing.read_bytes(),b'previous verified version')

    def test_failed_note_preparation_aborts_update_before_service_stop(self):
        self.state()
        release = self.candidate()
        with patch.object(self.backend, 'current_release', return_value=self.baseline), \
             patch.object(self.backend, 'resolve_main', return_value=B), \
             patch.object(self.backend, 'check_ci'), \
             patch.object(self.backend, 'prepare', side_effect=Rejected('note_assets_unavailable')), \
             patch.object(self.backend, 'stop') as stop, \
             patch.object(self.backend, 'activate') as activate:
            result = Engine(self.backend.state, self.backend).run()
        self.assertEqual(result.status, 'rejected')
        self.assertEqual(result.reason, 'note_assets_unavailable')
        stop.assert_not_called()
        activate.assert_not_called()

    def test_query_asset_sandbox_exposes_only_candidate_and_two_cache_directories(self):
        release = self.candidate()
        self.config['credential_paths'] = [str(self.base / 'config'), str(self.base / 'data')]
        self.backend._sandbox(release, ['python', 'prepare_query_assets.py'], 'query-assets', offline=False, query_cache=True)
        argv = self.calls[-1][0]
        allowed = str(Path(release.code_dir).parent) + ' ' + str(self.base / 'data/game-assets') + ' ' + str(self.base / 'data/haneoka-asset-cache')
        self.assertIn('BindPaths=' + allowed, argv)
        self.assertIn('ReadWritePaths=' + allowed, argv)
        self.assertIn('ProtectHome=tmpfs', argv)
        self.assertNotIn('PrivateNetwork=yes', argv)
        hidden = next(v for v in argv if v.startswith('InaccessiblePaths='))
        self.assertIn(str(self.base / 'config'), hidden)
        self.assertIn('QQ_APP_ID=', argv)
        self.assertIn('QQ_APP_SECRET=', argv)

    def test_query_preflight_failure_preserves_bounded_summary_after_log_prune(self):
        release = self.candidate()
        calls = []

        def failure(argv, **kwargs):
            calls.append(argv)
            if argv[0].endswith("systemd-run"):
                kwargs["log"].write_bytes(
                    b"Authorization: Bearer private-value\n"
                    b"TAKI_QUERY_PREFLIGHT_FAILURE stage=catalog error=TimeoutError request=jp/songs\n"
                    b"TAKI_QUERY_PREFLIGHT_FAILURE stage=catalog error=TimeoutError request=jp/songs?secret=x\n"
                )
                raise Rejected("command_failed")

        self.backend.run = failure
        with self.assertRaisesRegex(Rejected, "command_failed"):
            self.backend._sandbox(release, ["python"], "query-assets", query_cache=True)
        self.assertTrue(calls[-1][0].endswith("systemctl"))
        for log in self.backend.logs.glob(release.commit + "-*.log"):
            log.unlink()  # Candidate retention removes files matching this pattern.
        report = self.backend.state / "query-assets-last-failure.json"
        raw = report.read_bytes()
        self.assertLess(len(raw), 512)
        self.assertNotIn(b"Bearer", raw)
        self.assertNotIn(b"secret", raw)
        facts = json.loads(raw)
        self.assertEqual(
            (facts["commit"], facts["step"], facts["stage"], facts["error"], facts["request"], facts["reason"]),
            (B, "query-assets", "catalog", "TimeoutError", "jp/songs", "command_failed"),
        )

    def test_query_preflight_failure_does_not_reuse_previous_attempt_marker(self):
        log = self.backend.logs / (B + "-query-assets.log")
        log.write_bytes(b"TAKI_QUERY_PREFLIGHT_FAILURE stage=catalog error=TimeoutError request=jp/songs\n")

        def failure(argv, **kwargs):
            if argv[0].endswith("systemd-run"):
                raise Rejected("command_timeout")

        self.backend.run = failure
        with self.assertRaisesRegex(Rejected, "command_timeout"):
            self.backend._sandbox(self.candidate(), ["python"], "query-assets", query_cache=True)
        facts = json.loads((self.backend.state / "query-assets-last-failure.json").read_text())
        self.assertEqual(facts["reason"], "command_timeout")
        self.assertNotIn("error", facts)
        self.assertNotIn("stage", facts)
        self.assertNotIn("request", facts)

    def test_failed_sandbox_stops_transient_service_and_keeps_original_failure(self):
        self.backend.run = lambda *args, **kwargs: (_ for _ in ()).throw(Rejected("command_timeout"))
        with self.assertRaisesRegex(Rejected, "command_timeout"):
            self.backend._sandbox(self.candidate(), ["/usr/bin/python3.12"], "tests", offline=True)

    def health_runner(self, *, error=False, ready=True, stale_pid=False, restart=False):
        state = {"ActiveState": "active", "SubState": "running", "MainPID": "42",
                 "InvocationID": "c" * 32, "NRestarts": "0"}
        now = [0]
        self.backend.clock = lambda: now[0]
        self.backend.sleep = lambda delay: now.__setitem__(0, now[0] + delay)
        self.backend.current_release = lambda: self.baseline
        def runner(command, **kwargs):
            self.calls.append((command, kwargs))
            if command[0].endswith("systemctl"):
                row = dict(state)
                if restart and now[0]:
                    row["MainPID"] = "43"
                return "\n".join(f"{key}={value}" for key, value in row.items())
            if any(arg.startswith("--grep=") for arg in command):
                return json.dumps({"_PID": "41" if stale_pid else "42", "_SYSTEMD_INVOCATION_ID": "c" * 32,
                    "MESSAGE": "INFO ournotes_bot.qq: 机器人 Taki 已上线"}) if ready else ""
            return json.dumps({"_PID": "42", "_SYSTEMD_INVOCATION_ID": "c" * 32,
                               "MESSAGE": "ERROR startup failed"}) if error else ""
        self.backend.run = runner

    def test_health_requires_current_process_ready_then_stability(self):
        self.health_runner()
        self.assertTrue(self.backend.healthy(self.baseline))
        journal = [call[0] for call in self.calls if call[0][0].endswith("journalctl")]
        self.assertTrue(all("_PID=42" in command for command in journal))
        self.assertTrue(any(any(arg.startswith("--since=@") for arg in command) for command in journal))

    def test_old_process_ready_does_not_qualify(self):
        self.health_runner(stale_pid=True)
        self.assertFalse(self.backend.healthy(self.baseline))

    def test_missing_ready_is_bounded(self):
        self.health_runner(ready=False)
        self.assertFalse(self.backend.healthy(self.baseline))
        self.assertLessEqual(len(self.calls), 12)

    def test_current_start_error_or_restart_fails_health(self):
        for scenario in ({"error": True}, {"restart": True}):
            self.health_runner(**scenario)
            self.assertFalse(self.backend.healthy(self.baseline))

    def test_koishi_stop_closes_gateway_before_backend(self):
        order=[]
        self.backend.koishi=Mock()
        self.backend.koishi.stop.side_effect=lambda:order.append('gateway')
        self.backend.run=lambda *args,**kw:order.append('backend')
        self.backend._service=lambda:{'MainPID':'0','ActiveState':'inactive'}
        self.backend._snapshot_stopped_data=Mock()
        self.backend.stop()
        self.assertEqual(order,['gateway','backend'])

    def test_koishi_health_uses_both_pids_and_exact_combination(self):
        from deploy.koishi_control import health_matches
        row=dict(ready=True,release_sha=B,pid=12,backend_pid=11,backend_code_digest='digest',
                 qq_online=True,handshake=True,backend_ready=True)
        self.assertTrue(health_matches(row,B,'11','12','digest'))
        for field,value in [('pid',13),('backend_pid',10),('release_sha',A),('handshake',False),('qq_online',False)]:
            self.assertFalse(health_matches({**row,field:value},B,'11','12','digest'))
        self.backend.koishi=Mock();self.backend.koishi.healthy.return_value=False
        self.assertFalse(self.backend.healthy(self.baseline))
        self.assertEqual(self.calls,[])

    def test_koishi_start_handles_unloaded_stopped_and_failed_units(self):
        from deploy.koishi_control import KoishiControl
        for initial in ('inactive', 'failed', 'active', 'activating'):
            with self.subTest(state=initial):
                control = KoishiControl(self.backend)
                control.combination = Mock()
                self.backend.current_release = lambda: self.baseline
                state = {'ActiveState': initial}
                commands = []
                def runner(argv, **kwargs):
                    action = argv[1]
                    if action == 'show':
                        return 'ActiveState=' + state['ActiveState'] + '\nMainPID=0\n'
                    commands.append(action)
                    if action == 'reset-failed':
                        if state['ActiveState'] != 'failed':
                            raise Rejected('unit_not_loaded')
                        state['ActiveState'] = 'inactive'
                    elif action == 'start':
                        state['ActiveState'] = 'active'
                    return ''
                self.backend.run = runner
                control.start()
                self.assertEqual(state['ActiveState'], 'active')
                self.assertEqual(commands, ['reset-failed', 'start'] if initial == 'failed' else ['start'])
                control.combination.assert_called_once_with(self.baseline)

    def test_koishi_start_preserves_validation_reset_and_start_failures(self):
        from deploy.koishi_control import KoishiControl
        for failure in ('combination', 'reset-failed', 'start'):
            with self.subTest(failure=failure):
                control = KoishiControl(self.backend)
                control.combination = Mock(side_effect=ValueError('invalid_combination') if failure == 'combination' else None)
                control.state = Mock(return_value={'ActiveState': 'failed' if failure == 'reset-failed' else 'inactive'})
                self.backend.current_release = lambda: self.baseline
                def runner(argv, **kwargs):
                    if argv[1] == failure: raise Rejected('command_failed')
                    return ''
                self.backend.run = Mock(side_effect=runner)
                with self.assertRaises((ValueError, Rejected)):
                    control.start()
                if failure == 'combination': self.backend.run.assert_not_called()
                if failure == 'reset-failed':
                    self.assertFalse(any(c.args[0][1] == 'start' for c in self.backend.run.call_args_list))

    def test_backend_start_resets_only_failed_and_keeps_permit_before_processes(self):
        original_path = Path
        boot = self.root / 'boot-id'
        boot.write_text('test-boot')
        for initial in ('inactive', 'failed', 'active'):
            with self.subTest(state=initial):
                runtime = self.root / ('run-' + initial)
                def selected_path(value):
                    if value == '/run/taki-updater': return runtime
                    if value == '/proc/sys/kernel/random/boot_id': return boot
                    return original_path(value)
                self.backend.current_release = lambda: self.baseline
                self.backend._service = Mock(return_value={'ActiveState': initial})
                commands = []
                def runner(argv, **kwargs):
                    if argv[1] == 'reset-failed' and initial != 'failed': raise Rejected('unit_not_loaded')
                    permit = json.loads((runtime / 'allowed.json').read_text())
                    self.assertEqual(permit, {'release': asdict(self.baseline), 'boot_id': 'test-boot',
                                             'policy_guard': {'state':'fixture'}})
                    self.assertEqual((runtime / 'allowed.json').stat().st_mode & 0o777, 0o644 if os.name != 'nt' else 0o666)
                    commands.append(argv[1])
                    return ''
                self.backend.run = runner
                self.backend.koishi = Mock()
                self.backend.koishi.prepare_start.return_value={'state':'fixture'}
                self.backend.koishi.start.side_effect = lambda: commands.append('gateway')
                with patch('deploy.linux_backend.Path', side_effect=selected_path), patch('deploy.linux_backend.trusted'):
                    self.backend.start()
                expected = ['reset-failed'] if initial == 'failed' else []
                self.assertEqual(commands, expected + ['start', 'gateway'])

    @unittest.skipUnless(os.name == 'posix', 'root CLI and POSIX directory permissions')
    def test_recover_cli_initializes_missing_runtime_before_notice_and_start(self):
        from deploy.koishi_control import KoishiControl
        self.state()
        runtime=self.root/'run'
        boot=self.root/'boot-id';boot.write_text('fixture-boot')
        config=self.root/'config.json';config.write_text(json.dumps(self.config))
        self.backend.current_release=lambda:self.baseline
        self.backend._service=Mock(return_value={'MainPID':'0','ActiveState':'inactive'})
        self.backend.healthy=Mock(return_value=True)
        self.backend.koishi=KoishiControl(self.backend)
        self.backend.koishi.start=Mock()
        self.backend.koishi.prepare_start=Mock(return_value={'state':'fixture'})
        def selected_path(value):
            return runtime if value=='/run/taki-updater' else boot if value=='/proc/sys/kernel/random/boot_id' else Path(value)
        def runner(argv,**kwargs):
            self.assertEqual(json.loads((runtime/'notice.json').read_text()),{'rejected':True})
            self.assertEqual(json.loads((runtime/'allowed.json').read_text()),
                             {'release':asdict(self.baseline),'boot_id':'fixture-boot','policy_guard':{'state':'fixture'}})
            self.assertEqual(runtime.stat().st_mode&0o777,0o755)
            self.assertEqual((runtime/'notice.json').stat().st_mode&0o777,0o644)
            return ''
        self.backend.run=runner
        with patch('deploy.linux_backend.os.geteuid',return_value=0), \
             patch('deploy.linux_backend.trusted'),patch('deploy.linux_backend.validate_config'), \
             patch('deploy.linux_backend.LinuxBackend',return_value=self.backend), \
             patch('deploy.linux_backend.Path',side_effect=selected_path),patch('builtins.print') as printer:
            previous=os.umask(0o077)
            try:code=main(['--config',str(config),'recover'])
            finally:os.umask(previous)
        self.assertEqual(code,0)
        self.assertEqual(json.loads(printer.call_args.args[0])['reason'],'known_good_restarted')
        self.backend.koishi.start.assert_called_once()

    def test_runtime_directory_rejects_untrusted_existing_path_before_notice(self):
        from deploy.koishi_control import KoishiControl
        runtime=self.root/'run';runtime.mkdir()
        marker=runtime/'notice.json';marker.write_text('unchanged')
        with patch('deploy.linux_backend.Path',return_value=runtime), \
             patch('deploy.linux_backend.trusted',side_effect=Rejected('controller_path_not_trusted')):
            with self.assertRaisesRegex(Rejected,'controller_path_not_trusted'):
                KoishiControl(self.backend).publish_notice(None)
        self.assertEqual(marker.read_text(),'unchanged')
        self.assertFalse((runtime/'allowed.json').exists())

    def test_stop_confirms_pid_zero_before_activation(self):
        with patch.object(self.backend, "_service", return_value={"MainPID": "42", "ActiveState": "active"}):
            with self.assertRaisesRegex(Rejected, "service_not_stopped"):
                self.backend.stop()
            with self.assertRaisesRegex(Rejected, "activation_requires_stopped_service"):
                self.backend.activate(self.baseline)

    def test_cleanup_does_not_touch_baseline_or_unowned_folders(self):
        unknown = self.base / "releases" / "operator-backup"
        unknown.mkdir()
        releases = [self.candidate(str(number) * 40) for number in range(1, 5)]
        self.backend.cleanup((releases[0],))
        self.assertTrue(self.baseline_code.exists())
        self.assertTrue(unknown.exists())
        self.assertTrue(Path(releases[0].code_dir).exists())

    def test_cleanup_rejects_manifest_path_escape(self):
        release = self.candidate()
        manifest = self.backend.manifests / (B + ".json")
        record = json.loads(manifest.read_text())
        record["release"]["code_dir"] = str(self.root)
        atomic_json(manifest, record)
        with self.assertRaisesRegex(Rejected, "(?:cleanup|preparation)_path_not_owned"):
            self.backend.cleanup(())
        self.assertTrue(self.root.exists())

    def retention_fixture(self):
        self.config.update(runtime_mode='koishi', koishi_combinations=str(self.root / 'combinations'))
        combos = self.root / 'combinations'
        combos.mkdir()
        releases = []
        for number in range(1, 7):
            sha = str(number) * 40
            release = self.candidate(sha); releases.append(release)
            root = combos / sha; root.mkdir()
            (root / 'node').write_bytes(b'node fixture')
            manifest = dict(schema=1, commit=sha, python_sha256='e'*64,
                node=dict(version='v24.19.0',platform='linux',arch='x64'),
                protocol=dict(major=2,minor=0), capabilities=['group_policies_v1','query_chat_contract_v1'],
                files={'node':hashlib.sha256(b'node fixture').hexdigest()})
            (root / 'combination.json').write_text(json.dumps(manifest))
            path = self.backend.manifests / (sha + '.json')
            row = json.loads(path.read_text()); row['bundle_sha256'] = 'e'*64
            atomic_json(path, row); os.utime(path, (number, number))
        self.state(previous=releases[4], current=asdict(releases[5]))
        return combos, releases

    def test_paired_retention_plans_without_writes_and_protects_pins_processes(self):
        from deploy.release_retention import plan, execute
        combos, releases = self.retention_fixture()
        self.config['retention_pins'] = ['1'*40]
        unknown = combos / ('8'*40); unknown.mkdir()
        stage = combos / '.unknown-stage'; stage.mkdir()
        before = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch('deploy.release_retention.process_paths', return_value=({str(combos / ('2'*40) / 'node')}, True)):
            report = plan(self.config)
            self.assertEqual([r['commit'] for r in report['entries'] if r['action']=='delete'], ['3'*40])
            self.assertGreater(report['reclaim_bytes'], 0)
            self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
            execute(self.config)
        self.assertFalse((combos / ('3'*40)).exists())
        self.assertFalse(Path(releases[2].code_dir).exists())
        self.assertTrue(unknown.exists()); self.assertTrue(stage.exists())
        self.assertTrue(self.baseline_code.exists())
        self.assertTrue((self.backend.state/'cleanup-plan.json').exists())

    def test_retention_protects_transaction_and_unknown_process_inventory(self):
        from deploy.release_retention import plan
        combos, releases = self.retention_fixture()
        self.state(current=asdict(releases[5]), previous=releases[4],
                   transaction=dict(commit='1'*40, previous=asdict(releases[1]), candidate=asdict(releases[2])))
        report = plan(self.config, references=(set(), True))
        self.assertTrue(all(r['action']=='keep' for r in report['entries']))
        self.state(current=asdict(releases[5]), previous=releases[4],
                   transaction=dict(commit='6'*40, repair_from=asdict(releases[0])))
        row = next(r for r in plan(self.config, references=(set(), True))['entries'] if r['commit']=='1'*40)
        self.assertEqual(row['action'], 'keep')
        self.assertIn('transaction_repair_from', row['reasons'])
        self.state(current=asdict(releases[5]), previous=releases[4])
        report = plan(self.config, references=(set(), False))
        self.assertTrue(all(r['action']=='keep' for r in report['entries']))
        self.assertTrue(all('process_references_unknown' in r['reasons'] for r in report['entries']))

    def test_interrupted_combination_stage_does_not_consume_recent_pair_slot(self):
        from deploy import release_retention as retention
        combos, releases = self.retention_fixture()
        sha = '7'*40
        candidate = self.candidate(sha)  # Python is sealed before Koishi staging.
        stage = combos / ('.'+sha+'-interrupted'); stage.mkdir()
        (stage/'partial').write_text('interrupted extraction')
        owners = self.backend.state/'combinations'; owners.mkdir()
        owner = owners/(sha+'.json')
        atomic_json(owner, dict(owner=retention.OWNER, commit=sha, destination=str(combos/sha),
            phase='staging', stage=str(stage), python_sha256='e'*64, manifest_sha256='f'*64))
        self.state(current=asdict(releases[5]), previous=releases[4],
            transaction=dict(commit=sha,previous=asdict(releases[5]),candidate=asdict(candidate)))
        report = retention.plan(self.config, references=(set(),True))
        pending = next(row for row in report['entries'] if row['commit']==sha)
        self.assertEqual(pending['action'],'keep')
        self.assertIn('transaction',pending['reasons'])
        self.assertNotIn('recent',pending['reasons'])
        # Recovery clears the abandoned transaction before invoking cleanup.
        self.state(current=asdict(releases[5]), previous=releases[4])
        report = retention.plan(self.config, references=(set(),True))
        self.assertEqual([row['commit'] for row in report['entries'] if 'recent' in row['reasons']],
                         [str(number)*40 for number in (4,5,6)])
        self.assertEqual(next(row for row in report['entries'] if row['commit']==sha)['action'],'delete')
        live = retention.plan(self.config, references=({str(stage/'partial')},True))
        self.assertIn('active_process',next(row for row in live['entries'] if row['commit']==sha)['reasons'])
        self.config['retention_pins']=[sha]
        pinned = retention.plan(self.config, references=(set(),True))
        self.assertIn('pinned',next(row for row in pinned['entries'] if row['commit']==sha)['reasons'])
        self.config['retention_pins']=[]
        with patch.object(retention,'process_paths',return_value=(set(),True)):
            retention.execute(self.config)
        self.assertFalse(owner.exists())
        self.assertFalse(stage.exists())
        self.assertFalse(Path(candidate.code_dir).parent.exists())

    def test_interrupted_delete_cannot_adopt_a_later_unowned_combination(self):
        from deploy import release_retention as retention
        combos, _ = self.retention_fixture()
        root = combos/('1'*40)
        (root/'node').unlink();(root/'combination.json').unlink();root.rmdir()
        report = retention.plan(self.config,references=(set(),True))
        entry = next(row for row in report['entries'] if row['commit']=='1'*40)
        intents = self.backend.state/'cleanup-intents';intents.mkdir()
        journal = intents/('1'*40+'.json')
        atomic_json(journal,{key:entry[key] for key in ('commit','paths','records','identities')} |
                    {'owner':retention.OWNER})
        root.mkdir();(root/'unknown').write_text('arrived after deletion intent')
        with patch.object(retention,'process_paths',return_value=(set(),True)):
            resumed = next(row for row in retention.plan(self.config)['entries'] if row['commit']=='1'*40)
            self.assertEqual(resumed['action'],'keep')
            self.assertIn('cleanup_ownership_changed',resumed['reasons'])
            retention.execute(self.config)
        self.assertTrue((root/'unknown').exists())
        self.assertTrue(journal.exists())
        self.assertTrue(Path(entry['paths'][0]).exists())

    def test_retention_skips_invalid_pair_and_resumes_partial_delete(self):
        from deploy import release_retention as retention
        combos, releases = self.retention_fixture()
        (combos / ('1'*40) / 'node').write_bytes(b'tampered')
        with patch.object(retention, 'process_paths', return_value=(set(), True)):
            report = retention.plan(self.config)
            self.assertIn('combination_invalid', next(r for r in report['entries'] if r['commit']=='1'*40)['reasons'])
            def partial(path):
                (Path(path) / 'node').unlink()
                raise OSError('fixture interruption')
            with patch.object(retention.shutil, 'rmtree', side_effect=partial):
                with self.assertRaises(OSError): retention.execute(self.config)
            journal = self.backend.state/'cleanup-intents'/('2'*40+'.json')
            self.assertTrue(journal.exists())
            retention.execute(self.config)
        self.assertFalse(journal.exists())
        self.assertFalse((combos / ('2'*40)).exists())
        self.assertFalse(Path(releases[1].code_dir).exists())
        self.assertTrue((combos / ('1'*40)).exists())

    def test_owned_stage_cleanup_preserves_unowned_stage_and_rejects_escape(self):
        from deploy import release_retention as retention
        combos, _ = self.retention_fixture()
        sha = '7'*40; stage = combos / ('.'+sha+'-fixture'); stage.mkdir()
        (stage/'part').write_text('partial')
        unknown = combos / ('.'+'8'*40+'-fixture'); unknown.mkdir()
        owners = self.backend.state/'combinations'; owners.mkdir()
        path = owners/(sha+'.json')
        record = dict(owner=retention.OWNER, commit=sha, destination=str(combos/sha),
                      phase='staging', stage=str(stage), python_sha256='e'*64, manifest_sha256='f'*64)
        atomic_json(path, record)
        with patch.object(retention, 'process_paths', return_value=(set(), True)):
            retention.execute(self.config)
        self.assertFalse(stage.exists()); self.assertFalse(path.exists()); self.assertTrue(unknown.exists())
        atomic_json(path, dict(record, stage=str(self.root)))
        with self.assertRaisesRegex(Rejected, 'combination_stage_invalid'):
            retention.plan(self.config, references=(set(), True))

    def test_retention_rechecks_active_references_before_delete(self):
        from deploy import release_retention as retention
        combos, releases = self.retention_fixture()
        calls = 0
        def references():
            nonlocal calls
            calls += 1
            return (set() if calls == 1 else {str(combos/('1'*40)/'node')}, True)
        with patch.object(retention, 'process_paths', side_effect=references):
            retention.execute(self.config)
        self.assertTrue((combos/('1'*40)).exists()); self.assertTrue(Path(releases[0].code_dir).exists())

    def test_cleanup_plan_cli_does_not_construct_backend_or_write_notice(self):
        from types import SimpleNamespace
        self.retention_fixture()
        config = self.root/'config.json'; config.write_text(json.dumps(self.config))
        before = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch('deploy.linux_backend.os', SimpleNamespace(name='posix', geteuid=lambda:0)), \
             patch('deploy.linux_backend.trusted'), patch('deploy.linux_backend.validate_config'), \
             patch('deploy.linux_backend.LinuxBackend') as backend, patch('builtins.print') as printer, \
             patch('deploy.release_retention.process_paths', return_value=(set(), True)):
            self.assertEqual(main(['--config',str(config),'cleanup-plan']),0)
        backend.assert_not_called()
        self.assertTrue(json.loads(printer.call_args.args[0])['read_only'])
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_retention_does_not_delete_replacement_after_interruption(self):
        from deploy import release_retention as retention
        combos, _ = self.retention_fixture()
        with patch.object(retention, 'process_paths', return_value=(set(), True)):
            report = retention.plan(self.config)
            entry = next(r for r in report['entries'] if r['commit']=='1'*40)
            intents=self.backend.state/'cleanup-intents';intents.mkdir()
            intent={k:entry[k] for k in ('commit','paths','records','identities')}
            intent['owner']=retention.OWNER
            # A replacement object is distinguishable even when it has the same
            # approved payload; do not inherit the interrupted delete's ownership.
            intent['identities'][str(combos/('1'*40))]=[-1,-1]
            atomic_json(intents/('1'*40+'.json'),intent)
            with self.assertRaisesRegex(Rejected,'cleanup_directory_replaced'):
                retention.execute(self.config)
        self.assertTrue((combos/('1'*40)/'node').exists())

    def test_material_contract_rejects_skipped_bridge_before_switch(self):
        # The controller's existing pairwise contract comparison also covers
        # material readers: no new protocol or candidate-executed gate is needed.
        previous = self.baseline
        candidate = self.candidate()
        self.policy()
        policy_path = Path(self.config['compatibility_policy'])
        policy = json.loads(policy_path.read_text())
        policy['reviews'][0]['schema_contract'] = 'materials-v1'
        (Path(candidate.code_dir)/'critical.py').write_text('schema2 writer')
        policy['reviews'].append(dict(fingerprints=fingerprints(Path(candidate.code_dir), self.config['compatibility_paths']),
            forward_and_rollback_data_compatible=True, evidence='compiled bridge/read-write fixture',
            schema_contract='materials-v2'))
        atomic_json(policy_path, policy)
        with patch('deploy.linux_backend.trusted'):
            with self.assertRaisesRegex(Rejected, 'persistence_contract_changed'):
                self.backend._check_reviewed_fingerprints(previous, candidate)

    def test_migration_requires_exact_review_and_repair_keeps_new_schema(self):
        candidate = self.candidate()
        policy_path = self.policy()
        policy = json.loads(policy_path.read_text())
        (Path(candidate.code_dir)/'critical.py').write_text('new reader')
        policy['reviews'].append(dict(fingerprints=fingerprints(Path(candidate.code_dir), self.config['compatibility_paths']),
            forward_and_rollback_data_compatible=True, evidence='new reader reviewed', schema_contract='schema2'))
        plan = dict(previous=A, candidate=B, from_contract='schema1', to_contract='schema2',
            failure_mode='stop_and_repair_forward', evidence='isolated migration', authorization='explicit owner choice')
        policy['forward_only_migration'] = plan
        atomic_json(policy_path, policy)
        with patch('deploy.linux_backend.trusted'):
            with self.assertRaisesRegex(Rejected, 'persistence_contract_changed'):
                self.backend._check_reviewed_fingerprints(self.baseline, candidate)
            self.backend.migration_target = B
            self.backend._check_reviewed_fingerprints(self.baseline, candidate)
            for field in plan:
                bad = dict(plan);bad[field] = ''
                policy['forward_only_migration'] = bad;atomic_json(policy_path, policy)
                with self.subTest(field=field), self.assertRaisesRegex(Rejected, 'persistence_contract_changed'):
                    self.backend._check_reviewed_fingerprints(self.baseline, candidate)
            policy['forward_only_migration'] = plan;atomic_json(policy_path, policy)
            with self.assertRaisesRegex(Rejected, 'persistence_contract_changed'):
                self.backend._check_reviewed_fingerprints(self.baseline, candidate, allow_migration=False)
            self.backend._check_reviewed_fingerprints(candidate, candidate, allow_migration=False)
            self.backend.migration_target = A
            with self.assertRaisesRegex(Rejected, 'persistence_contract_changed'):
                self.backend._check_reviewed_fingerprints(self.baseline, candidate)

    def test_environment_changes_are_rejected_before_activation(self):
        release = self.candidate()
        (Path(release.venv_dir) / "injected.py").write_text("changed")
        with self.assertRaisesRegex(Rejected, "release_environment_drift"):
            self.backend.activate(release)
        self.assertFalse(self.calls)

    def state(self, *, previous=None, transaction=None, **fields):
        state = dict(version=1, current=asdict(self.baseline),
                     previous=asdict(previous) if previous else None, transaction=transaction,
                     paused=None, failed={}, events=[])
        state.update(fields)
        atomic_json(self.backend.state / "state.json", state)

    def test_explicit_retry_rebuilds_only_owned_unprotected_candidate(self):
        release = self.candidate()
        self.state()
        self.backend.current_release = lambda: self.baseline
        self.backend._discard_candidate(B)
        self.assertFalse(Path(release.code_dir).parent.exists())
        self.assertTrue(self.baseline_code.exists())

    def test_retry_protects_previous_release_and_unknown_folders(self):
        release = self.candidate()
        self.state(previous=release)
        self.backend.current_release = lambda: self.baseline
        with self.assertRaisesRegex(Rejected, "candidate_is_protected"):
            self.backend._discard_candidate(B)
        self.assertTrue(Path(release.code_dir).exists())
        self.state()
        record = self.backend.manifests / (B + ".json")
        row = json.loads(record.read_text())
        row["owner"] = "operator"
        atomic_json(record, row)
        with self.assertRaisesRegex(Rejected, "candidate_path_not_owned"):
            self.backend._discard_candidate(B)
        self.assertTrue(Path(release.code_dir).exists())

    def test_code_backup_scopes_budget_to_its_own_archive(self):
        release = self.candidate()
        def runner(argv, **kwargs):
            self.calls.append((argv, kwargs))
            Path(next(v.removeprefix('--file=') for v in argv if v.startswith('--file='))).write_bytes(b'code archive')
        self.backend.run = runner
        with patch('deploy.linux_backend.shutil.disk_usage', return_value=Mock(free=8 * GIB)):
            archive = Path(self.backend.backup(self.baseline, release))
        self.assertEqual(archive.read_bytes(), b'code archive')
        self.assertEqual(self.calls[0][1]['budget_root'], self.backend.backups)
        self.assertEqual(self.calls[0][1]['budget_file'], archive)
        self.assertEqual(self.calls[0][1]['file_budget_bytes'], 2 * GIB)

    def test_backup_file_budget_is_explicit_and_strict(self):
        self.assertEqual(backup_file_budget({}), 2 * GIB)
        for value in (2 * GIB, 3 * GIB, 4 * GIB, 5 * GIB, 5 * GIB + 1, 6 * GIB, 6 * GIB + 1, 8 * GIB):
            self.assertEqual(backup_file_budget({'backup_file_budget_bytes': value}), value)
        for value in (None, True, '3221225472', 3.0 * GIB, 0, 2 * GIB - 1, 8 * GIB + 1, {}):
            with self.subTest(value=value):
                config = dict(self.config, backup_file_budget_bytes=value)
                with self.assertRaisesRegex(Rejected, 'backup_file_budget_configuration_invalid'):
                    LinuxBackend(config)
                with self.assertRaisesRegex(Rejected, 'backup_file_budget_configuration_invalid'):
                    validate_config(config)

    def test_backup_retention_policy(self):
        self.assertEqual(self.backend.backup_keep_sets, 2)
        for value in (True, False, None, 0, -1, 1.0, "1", 3):
            config = dict(self.config, backup_keep_sets=value)
            for validate in (validate_config, LinuxBackend):
                with self.subTest(value=value, validate=validate):
                    with self.assertRaisesRegex(Rejected, "backup_keep_sets_invalid"):
                        validate(config)

    def backup_pair(self, number, previous, candidate):
        stamp = str(1700000000000000000 + number) + "-" + previous.commit
        manifest = self.backend.backups / (stamp + ".json")
        code = self.backend.backups / (stamp + ".tar")
        data = self.backend.backups / (stamp + "-data.tar")
        for path, names in ((code, (previous.code_dir, previous.venv_dir)), (data, ("data",))):
            with tarfile.open(path, "w") as archive:
                for name in names:
                    member = tarfile.TarInfo(name.lstrip("/") + "/item")
                    member.size = 1
                    archive.addfile(member, io.BytesIO(b"x"))
        atomic_json(manifest, {
            "owner": "taki-linux-updater-v1", "archive": code.name, "data_archive": data.name,
            "previous": {"release": asdict(previous)}, "candidate": {"release": asdict(candidate)},
            "shared_data_restore": False,
        })
        return code, data, manifest

    def test_cleanup_requires_a_complete_current_pair_before_discarding_older_sets(self):
        current = self.candidate()
        old = self.backup_pair(1, self.baseline, current)
        new = self.backup_pair(2, self.baseline, current)
        protected = (current, self.baseline)
        with patch("deploy.linux_backend.trusted"), patch("deploy.release_retention.execute"):
            self.backend.cleanup(protected)
            one = LinuxBackend(dict(self.config, backup_keep_sets=1))
            one.cleanup((self.baseline, current))  # rolled back, newer attempt is not current
            one.cleanup((current, current))  # wrong source
            self.assertTrue(all(p.is_file() for p in old + new))
            os.utime(old[2], None)  # mtime is not the generation
            one.cleanup(protected)
            self.assertTrue(all(p.is_file() for p in new))
            self.assertFalse(any(p.exists() for p in old))

    def test_cleanup_counts_complete_pairs_and_resumes_an_interrupted_prune(self):
        current = self.candidate()
        old = self.backup_pair(1, self.baseline, current)
        partial = self.backup_pair(2, self.baseline, current)
        new = self.backup_pair(3, self.baseline, current)
        record = json.loads(partial[2].read_text())
        partial[1].unlink()
        del record["data_archive"]
        atomic_json(partial[2], record)
        with patch("deploy.linux_backend.trusted"), patch("deploy.release_retention.execute"):
            self.backend.cleanup((current, self.baseline))
            self.assertTrue(all(p.is_file() for p in old + new))
            self.assertFalse(any(p.exists() for p in partial))
            old[0].unlink()
            LinuxBackend(dict(self.config, backup_keep_sets=1)).cleanup((current, self.baseline))
            self.assertFalse(any(p.exists() for p in old))
            self.assertTrue(all(p.is_file() for p in new))

    def test_cleanup_rejects_partial_and_aliased_sets_before_deleting_anything(self):
        current = self.candidate()
        old = self.backup_pair(1, self.baseline, current)
        other = self.backup_pair(2, self.baseline, current)
        new = self.backup_pair(3, self.baseline, current)
        protected = (current, self.baseline)
        one = LinuxBackend(dict(self.config, backup_keep_sets=1))
        with patch("deploy.linux_backend.trusted"), patch("deploy.release_retention.execute"):
            record = json.loads(new[2].read_text())
            atomic_json(new[2], {k: v for k, v in record.items() if k != "data_archive"})
            one.cleanup(protected)
            atomic_json(new[2], record)
            content = new[1].read_bytes()
            new[1].write_bytes(content[:1024])
            with self.assertRaisesRegex(Rejected, "backup_archive_incomplete"):
                one.cleanup(protected)
            new[1].write_bytes(content)
            atomic_json(old[2], dict(json.loads(old[2].read_text()), data_archive=new[1].name))
            with self.assertRaisesRegex(Rejected, "backup_path_not_owned"):
                one.cleanup(protected)
            self.assertTrue(all(p.is_file() for p in old + other + new))

    def test_configured_budget_reaches_code_and_data_tar(self):
        self.backend = LinuxBackend(dict(self.config, backup_file_budget_bytes=8 * GIB))
        release = self.candidate()
        (self.base / 'data').mkdir()
        def runner(argv, **kwargs):
            self.calls.append((argv, kwargs))
            kwargs['budget_file'].write_bytes(b'synthetic archive')
        self.backend.run = runner
        archive = Path(self.backend.backup(self.baseline, release))
        self.state(transaction=dict(phase='stopping', backup=str(archive)))
        self.backend._snapshot_stopped_data()
        self.assertEqual([c[1]['file_budget_bytes'] for c in self.calls], [8 * GIB, 8 * GIB])

    def test_expanded_backup_budget_accepts_growth_and_keeps_disk_reserve(self):
        from deploy.linux_backend import minimum_data_archive_bytes

        unit = 64 * 1024
        data = self.base / 'data'
        data.mkdir()
        (data / 'history').write_bytes(b'x' * (5 * unit + 512))
        minimum = minimum_data_archive_bytes(data)
        with patch('deploy.linux_backend.GIB', unit), \
                patch('deploy.linux_backend.shutil.disk_usage') as disk_usage:
            disk_usage.return_value = Mock(free=minimum + 2 * unit)
            with self.assertRaisesRegex(Rejected, 'data_backup_file_budget'):
                LinuxBackend(dict(self.config, backup_file_budget_bytes=5 * unit))._preflight_data_backup()
            backend = LinuxBackend(dict(self.config, backup_file_budget_bytes=6 * unit))
            backend._preflight_data_backup()
            disk_usage.return_value = Mock(free=minimum + 2 * unit - 1)
            with self.assertRaisesRegex(Rejected, 'insufficient_backup_disk'):
                backend._preflight_data_backup()

    def test_data_preflight_rejects_before_backup_is_published(self):
        unit = 64 * 1024
        release = self.candidate()
        (self.base / 'data').mkdir()
        (self.base / 'data/history').write_bytes(b'x' * (2 * unit))
        def runner(argv, **kwargs):
            kwargs['budget_file'].write_bytes(b'code')
        with patch('deploy.linux_backend.GIB', unit):
            self.backend = LinuxBackend(self.config)
            self.backend.run = runner
            with self.assertRaisesRegex(Rejected, 'data_backup_file_budget'):
                self.backend.backup(self.baseline, release)
        self.assertEqual(list(self.backend.backups.iterdir()), [])
        self.assertEqual((self.base / 'data/history').stat().st_size, 2 * unit)

    def test_injected_snapshot_runner_cannot_bypass_final_size_limit(self):
        unit = 64 * 1024
        with patch('deploy.linux_backend.GIB', unit):
            self.backend = LinuxBackend(self.config)
            archive = self.backend.backups / 'owned.tar'
            archive.write_bytes(b'preserved code')
            atomic_json(archive.with_suffix('.json'), dict(owner='taki-linux-updater-v1', archive=archive.name))
            (self.base / 'data').mkdir()
            self.state(transaction=dict(phase='stopping', backup=str(archive)))
            def runner(argv, **kwargs):
                kwargs['budget_file'].write_bytes(b'x' * (2 * unit + 1))
            self.backend.run = runner
            with self.assertRaisesRegex(Rejected, 'backup_disk_budget'):
                self.backend._snapshot_stopped_data()
        self.assertEqual(archive.read_bytes(), b'preserved code')
        self.assertNotIn('data_archive', json.loads(archive.with_suffix('.json').read_text()))
        self.assertFalse(archive.with_name('owned-data.tar').exists())

    def test_snapshot_budget_failure_rolls_back_code_but_not_forward_only_data(self):
        release = self.candidate()
        (self.base / 'data').mkdir()
        original = b'x' * (128 * 1024)
        (self.base / 'data/history').write_bytes(original)
        archive = self.backend.backups / 'owned.tar'
        archive.write_bytes(b'preserved code')
        atomic_json(archive.with_suffix('.json'), dict(owner='taki-linux-updater-v1', archive=archive.name))
        for forward_only in (False, True):
            with self.subTest(forward_only=forward_only), patch('deploy.linux_backend.GIB', 64 * 1024):
                self.backend = LinuxBackend(self.config)
                self.backend.run = self.runner
                self.backend._service = Mock(return_value=dict(MainPID='0', ActiveState='inactive'))
                self.backend.activate = Mock()
                self.backend.start = Mock()
                self.backend.healthy = Mock(return_value=True)
                self.backend.cleanup = Mock()
                self.state(version=2 if forward_only else 1, transaction=dict(commit=B, phase='backing_up', previous=asdict(self.baseline),
                    candidate=asdict(release), compatible=True, backup=str(archive),
                    forward_only=forward_only, migration_backup=str(archive)))
                engine = Engine(self.backend.state, self.backend)
                result = engine._switch(engine.load_state(), self.baseline, release)
                self.assertEqual(result.status, 'paused' if forward_only else 'rolled_back')
                if forward_only:
                    self.backend.activate.assert_not_called()
                    self.backend.start.assert_not_called()
                else:
                    self.backend.activate.assert_called_once_with(self.baseline)
                    self.backend.start.assert_called_once()
                self.assertIn(B, engine.load_state()['failed'])
                self.assertEqual((self.base / 'data/history').read_bytes(), original)

    def test_stopped_data_snapshot_is_separate_and_never_restored(self):
        archive = self.backend.backups / "owned.tar"
        archive.write_bytes(b"code and venv")
        atomic_json(archive.with_suffix('.json'), dict(owner="taki-linux-updater-v1", archive=archive.name))
        (self.base / "data").mkdir()
        (self.base / "data/cache.json").write_text("live data")
        self.state(transaction=dict(phase="stopping", backup=str(archive)))
        def runner(argv, **kwargs):
            self.calls.append((argv, kwargs))
            Path(next(v.removeprefix('--file=') for v in argv if v.startswith('--file='))).write_bytes(b"data snapshot")
        self.backend.run = runner
        self.backend._snapshot_stopped_data()
        row = json.loads(archive.with_suffix('.json').read_text())
        self.assertEqual(row['data_archive'], 'owned-data.tar')
        self.assertFalse(row['shared_data_restore'])
        self.assertEqual(row['excluded_rebuildable_paths'], ['data/haneoka-asset-cache'])
        self.assertEqual((self.base / 'data/cache.json').read_text(), 'live data')
        self.assertNotIn('--extract', self.calls[0][0])
        self.assertEqual(self.calls[0][1]['budget_file'], self.backend.backups / 'owned-data.tar')
        self.assertEqual(self.calls[0][1]['file_budget_bytes'], 2 * GIB)
        self.state(transaction=dict(phase="rollback_stopping", backup=str(archive)))
        self.backend._snapshot_stopped_data()
        self.assertEqual(len(self.calls), 1)

    @unittest.skipUnless(os.name == 'posix', 'requires native GNU tar')
    def test_data_snapshot_excludes_only_root_query_art_and_preserves_business_data(self):
        archive = self.backend.backups / 'owned.tar'
        archive.write_bytes(b'code')
        atomic_json(archive.with_suffix('.json'), dict(owner='taki-linux-updater-v1', archive=archive.name))
        retained = ('cache.json', 'ai-quota.json', 'ai-metrics.json', 'ai-metrics.v2.json',
                    'history.sqlite3', 'update-notices.sqlite3',
                    'nested/haneoka-asset-cache/keep.png', 'haneoka-asset-cache-other/keep.png',
                    'game-assets/notes.png')
        original = {}
        for name in (*retained, 'haneoka-asset-cache/art.png', '.env'):
            path = self.base / 'data' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            original[name] = name.encode()
            path.write_bytes(original[name])
        self.state(transaction=dict(phase='stopping', backup=str(archive)))
        self.backend.run = run_bounded
        self.backend._snapshot_stopped_data()
        snapshot = archive.with_name('owned-data.tar')
        with tarfile.open(snapshot) as saved:
            names = saved.getnames()
            self.assertFalse(any(n == 'data/haneoka-asset-cache' or n.startswith('data/haneoka-asset-cache/') for n in names))
            self.assertNotIn('data/.env', names)
            for name in retained:
                self.assertEqual(saved.extractfile('data/' + name).read(), original[name])
        for name, content in original.items():
            self.assertEqual((self.base / 'data' / name).read_bytes(), content)

    def test_data_snapshot_failure_leaves_original_data_and_no_partial_archive(self):
        archive = self.backend.backups / "owned.tar"
        archive.write_bytes(b"code")
        atomic_json(archive.with_suffix('.json'), dict(owner="taki-linux-updater-v1", archive=archive.name))
        (self.base / "data").mkdir()
        self.state(transaction=dict(phase="stopping", backup=str(archive)))
        def runner(argv, **kwargs):
            Path(next(v.removeprefix('--file=') for v in argv if v.startswith('--file='))).write_bytes(b"partial")
            raise Rejected("backup_disk_budget")
        self.backend.run = runner
        with self.assertRaisesRegex(Rejected, "backup_disk_budget"):
            self.backend._snapshot_stopped_data()
        self.assertFalse((self.backend.backups / 'owned-data.tar').exists())
        self.assertTrue((self.base / "data").exists())

    def test_boot_recovery_restarts_gated_baseline_after_abandoned_preparation(self):
        self.state(transaction=dict(phase="preparing", commit=B, previous=asdict(self.baseline), candidate=None))
        self.backend.current_release = lambda: self.baseline
        self.backend._service = lambda: dict(MainPID="0", ActiveState="failed")
        self.backend.start = Mock()
        self.backend.healthy = Mock(return_value=True)
        engine = Engine(self.backend.state, self.backend)
        result = recover_engine(engine)
        self.assertEqual(result.reason, "known_good_restarted")
        self.backend.start.assert_called_once()
        self.assertIsNone(engine.load_state()['transaction'])
        self.assertIn(B, engine.load_state()['failed'])

    def test_boot_recovery_does_not_restart_active_service_and_pauses_failed_start(self):
        self.state()
        self.backend.current_release = lambda: self.baseline
        self.backend._service = lambda: dict(MainPID="42", ActiveState="active")
        self.backend.start = Mock()
        engine = Engine(self.backend.state, self.backend)
        self.assertEqual(recover_engine(engine).status, 'no_transaction')
        self.backend.start.assert_not_called()
        self.backend._service = lambda: dict(MainPID="0", ActiveState="failed")
        self.backend.start.side_effect = Rejected("command_failed")
        self.assertEqual(recover_engine(engine).status, 'paused')
        self.assertEqual(engine.load_state()['paused'], 'command_failed')

    def test_configuration_cannot_redirect_root_actions(self):
        with self.assertRaisesRegex(Rejected, 'controller_configuration_out_of_scope'):
            validate_config(self.config)

    def test_policy_path_set_cannot_omit_a_configured_shared_reader(self):
        candidate = self.candidate()
        path = self.policy()
        row = json.loads(path.read_text())
        row['critical_paths'].pop()
        path.write_text(json.dumps(row))
        with patch('deploy.linux_backend.trusted'):
            with self.assertRaises(Rejected):
                self.backend.verify_compatibility(self.baseline, candidate)
        self.assertFalse(self.calls)

    def _preverified_switch_fixture(self):
        release = self.candidate()
        self.backend._prepared_release = release

        def identity(path):
            info = path.lstat()
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

        # Ownership is exercised on Linux. Keep the real inode fingerprint in Windows tests.
        for context in (patch('deploy.linux_backend.trusted'),
                        patch('deploy.linux_backend._sealed_identity', side_effect=identity),
                        patch.object(self.backend, '_check_backup_file')):
            context.start()
            self.addCleanup(context.stop)
        backup = self.backend.backup(self.baseline, release)
        transaction = dict(phase="activating", commit=B, previous=asdict(self.baseline),
                           candidate=asdict(release), backup=backup)
        self.state(transaction=transaction)
        return release, transaction

    def test_preverified_activation_rejects_payload_changes_before_switch(self):
        release, _ = self._preverified_switch_fixture()
        Path(release.code_dir, "critical.py").write_text("tampered after proof")
        with self.assertRaisesRegex(Rejected, "candidate_changed_since_preverification"):
            self.backend.activate(release)
        self.assertFalse(self.backend._switch_proof.checked)

    def test_preverified_manifest_is_bound_to_activation_and_transaction(self):
        release, transaction = self._preverified_switch_fixture()
        proof = self.backend._switch_proof
        with patch('deploy.linux_backend.tree_digest', wraps=tree_digest) as content:
            self.backend._manifest(release)
            self.assertEqual(content.call_count, 1)
            proof.checked = True
            transaction['phase'] = 'starting'
            self.state(transaction=transaction)
            self.assertIs(self.backend._manifest(release), proof.manifest)
            self.assertEqual(content.call_count, 1)
            transaction['phase'] = 'rollback_activating'
            self.state(transaction=transaction)
            self.backend._manifest(release)
            self.assertEqual(content.call_count, 2)
            transaction['phase'] = 'activating'
            transaction['backup'] += '.different'
            self.state(transaction=transaction)
            self.backend._manifest(release)
            self.assertEqual(content.call_count, 3)

    def test_successor_requires_current_main_and_successful_publish(self):
        with patch.object(self.backend, 'resolve_main', return_value=B), \
                patch.object(self.backend, 'check_ci', side_effect=Deferred('ci_pending')) as ci:
            self.assertIsNone(self.backend.ready_successor(B, set()))
            self.assertIsNone(self.backend.ready_successor(A, {B}))
            ci.assert_not_called()
            self.assertIsNone(self.backend.ready_successor(A, set()))
            ci.assert_called_once_with(B)
        runs, jobs = self.ci_rows()
        with patch.object(self.backend, 'resolve_main', return_value=B), \
                patch.object(self.backend, '_json', side_effect=[runs, jobs]):
            self.assertIsNone(self.backend.ready_successor(A, set()))
        jobs['jobs'].append(dict(jobs['jobs'][0], name='publish-linux-bundle'))
        for status in ('ahead', 'behind', 'diverged'):
            relation = dict(status=status, merge_base_commit={'sha': A})
            with self.subTest(status=status), patch.object(self.backend, 'resolve_main', return_value=B), \
                    patch.object(self.backend, '_json', side_effect=[runs, jobs, relation]):
                expected = B if status == 'ahead' else None
                self.assertEqual(self.backend.ready_successor(A, set()), expected)

    def test_watch_ready_wakes_only_exact_published_main_and_deduplicates(self):
        self.state()
        engine = Engine(self.backend.state, self.backend)
        runs, jobs = self.ci_rows()
        jobs['jobs'].append(dict(jobs['jobs'][0], name='publish-linux-bundle'))
        self.backend.run = Mock(return_value='inactive')
        with patch.object(self.backend, '_json', side_effect=[runs, runs, jobs, runs]), \
                patch.object(self.backend, 'resolve_main', return_value=B) as resolve, \
                patch.object(self.backend, 'runtime_directory', return_value=self.root), \
                patch('deploy.linux_backend.trusted'):
            self.assertEqual(self.backend.watch_ready(engine), RunResult('watch_triggered', B))
            self.assertEqual(self.backend.watch_ready(engine), RunResult('watch_idle', B))
            resolve.assert_called_once()
        starts = [call for call in self.backend.run.call_args_list if '--no-block' in call.args[0]]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0].args[0][-1], 'taki-updater.service')
        self.assertEqual(json.loads((self.root/'release-wakeup.json').read_text())['commit'], B)

    def test_watch_ready_avoids_an_older_success_and_active_transaction(self):
        self.state()
        engine = Engine(self.backend.state, self.backend)
        runs, _ = self.ci_rows()
        self.backend.run = Mock(return_value='inactive')
        with patch.object(self.backend, '_json', return_value=runs) as api, \
                patch.object(self.backend, 'resolve_main', return_value='c'*40), \
                patch.object(self.backend, 'runtime_directory', return_value=self.root):
            self.assertEqual(self.backend.watch_ready(engine), RunResult('watch_idle', B))
            self.state(transaction=dict(phase='preparing', commit=B, previous=asdict(self.baseline),
                                        candidate=None))
            self.assertEqual(self.backend.watch_ready(engine), RunResult('watch_idle'))
            api.assert_called_once()
        self.assertFalse(any('--no-block' in call.args[0] for call in self.backend.run.call_args_list))

    def test_offline_ci_reuse_requires_a_published_run_and_exact_archive_proof(self):
        runs, jobs = self.ci_rows()
        publish = dict(name="publish-linux-bundle", head_sha=B, run_id=123,
                       status="completed", conclusion="success")
        knowledge = {"resolved_spec": {"sha256": "d" * 64}}
        bundle_hash = "f" * 64
        name = offline_ci_artifact_name(bundle_hash, "d" * 64)
        artifact = dict(name=name, expired=False, workflow_run=dict(id=123, head_sha=B, head_branch="main"))
        result = dict(total_count=1, artifacts=[artifact])
        with patch.object(self.backend, "_json", side_effect=[runs, jobs, result]) as api:
            self.backend.check_ci(B)
            self.assertIsNone(self.backend._offline_ci_run(B, bundle_hash, knowledge))
            self.assertEqual(api.call_count, 2)

        jobs["jobs"].append(publish)
        with patch.object(self.backend, "_json", side_effect=[runs, jobs, result]) as api:
            self.backend.check_ci(B)
            self.assertIsNone(self.backend._offline_ci_run(A, bundle_hash, knowledge))
            self.assertIsNone(self.backend._offline_ci_run(B, bundle_hash, None))
            self.assertEqual(self.backend._offline_ci_run(B, bundle_hash, knowledge), 123)
            self.assertTrue(api.call_args.args[0].endswith(f"/actions/runs/123/artifacts?name={name}&per_page=2"))

        invalid_proofs = [
            dict(total_count=0, artifacts=[]),
            dict(total_count=2, artifacts=[artifact, artifact]),
            dict(total_count=1, artifacts=[dict(artifact, expired=True)]),
            dict(total_count=1, artifacts=[dict(artifact, workflow_run=dict(id=456, head_sha=B, head_branch="main"))]),
            dict(total_count=1, artifacts=[dict(artifact, workflow_run=dict(id=123, head_sha=A, head_branch="main"))]),
        ]
        for proof in invalid_proofs:
            with self.subTest(proof=proof), patch.object(self.backend, "_json", return_value=proof):
                self.assertIsNone(self.backend._offline_ci_run(B, bundle_hash, knowledge))
        with patch.object(self.backend, "_json", return_value=result):
            self.assertIsNone(self.backend._offline_ci_run(B, "e" * 64, knowledge))
            self.assertIsNone(self.backend._offline_ci_run(B, bundle_hash, {"resolved_spec": {"sha256": "e" * 64}}))
        with patch.object(self.backend, "_json", side_effect=Deferred("github_unavailable")):
            self.assertIsNone(self.backend._offline_ci_run(B, bundle_hash, knowledge))

    def test_candidate_preparation_keeps_install_offline_and_prepares_note_cache_before_freeze(self):
        self._check_candidate_preparation()

    def test_candidate_with_ci_proof_skips_only_duplicate_test_suite(self):
        self._check_candidate_preparation(offline_ci_run=123)

    def _check_candidate_preparation(self, offline_ci_run=None):
        self.state(transaction=dict(phase="preparing", commit=B, previous=asdict(self.baseline), candidate=None))
        self.backend.current_release = lambda: self.baseline
        def unpack(archive, payload, commit, expected):
            self.assertEqual(json.loads((self.backend.state / "state.json").read_text())["transaction"]["preparation_step"],
                             "offline_preparation")
            payload.mkdir()
        def extract(archive, code, commit):
            code.mkdir()
            (code / 'critical.py').write_text('original')
        def bundle(*args, **kwargs):
            self.assertEqual(json.loads((self.backend.state / "state.json").read_text())["transaction"]["preparation_step"],
                             "downloading")
            return self.root / 'bundle.zip', 'f' * 64
        with patch('deploy.linux_backend.require_target'), \
                patch('deploy.linux_backend.get_bundle', side_effect=bundle), \
                patch('deploy.linux_backend.unpack_bundle', side_effect=unpack), \
                patch('deploy.linux_backend.extract_archive', side_effect=extract), \
                patch('deploy.linux_backend.freeze_release'), \
                patch.object(self.backend, '_check_reviewed_fingerprints') as compatibility, \
                patch.object(self.backend, '_offline_ci_run', return_value=offline_ci_run), \
                patch.object(self.backend, '_sandbox') as sandbox:
            release = self.backend.prepare(B)
        compatibility.assert_called_once_with(self.baseline, release)
        stages = [call.args[2] for call in sandbox.call_args_list]
        expected = ['venv', 'install', 'installed', 'dependencies', 'help', 'wheel', 'sdist', 'artifacts',
                    'note-assets', 'query-assets']
        if offline_ci_run is None:
            expected.insert(4, 'tests')
        self.assertEqual(stages, expected)
        note_step = next(call for call in sandbox.call_args_list if call.args[2] == 'note-assets')
        self.assertEqual(note_step.kwargs, {'offline': False, 'note_cache': True})
        self.assertEqual(note_step.args[1][-2:], ['--cache-dir', str(self.base / 'data/game-assets')])
        self.assertTrue(all(call.kwargs.get('offline') is True for call in sandbox.call_args_list
                            if call.args[2] not in ('note-assets','query-assets')))
        query_step = next(call for call in sandbox.call_args_list if call.args[2] == 'query-assets')
        self.assertEqual(query_step.kwargs, {'offline': False, 'query_cache': True})
        self.assertIn(str(self.base / 'data'), query_step.args[1])
        install = next(call.args[1] for call in sandbox.call_args_list if call.args[2] == 'install')
        for option in ('--no-index', '--require-hashes', '--no-deps', '--find-links'):
            self.assertIn(option, install)
        self.assertNotIn('-e', install)
        self.assertEqual(release.commit, B)
        manifest = json.loads((self.backend.manifests / (B + '.json')).read_text())
        self.assertEqual(manifest['bundle_sha256'], 'f' * 64)
        validation = ({"source": "host"} if offline_ci_run is None else
                      {"source": "github_actions", "run_id": offline_ci_run})
        self.assertEqual(manifest['offline_validation'], validation)

    def test_interrupted_transient_units_stop_before_another_candidate(self):
        self.candidate()
        unit = 'taki-prepare-' + B + '-tests.service'
        self.backend.run = Mock(side_effect=[unit + ' loaded active running candidate', ''])
        self.backend._quiesce_preparations()
        self.assertEqual(self.backend.run.call_args_list[1].args[0], ['/usr/bin/systemctl', 'stop', unit])
        self.backend.run = Mock(side_effect=[unit + ' loaded active running candidate', Rejected('command_timeout')])
        with self.assertRaisesRegex(Rejected, 'command_timeout'):
            self.backend.prepare('c' * 40)
        self.assertFalse((self.base / 'releases' / ('c' * 40)).exists())

    def test_quiescing_rejects_unrelated_unit_names(self):
        self.candidate()
        self.backend.run = Mock(return_value='xbot.service loaded active running')
        with self.assertRaisesRegex(Rejected, 'preparation_unit_not_owned'):
            self.backend._quiesce_preparations()
        self.assertEqual(self.backend.run.call_count, 1)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.archive = self.root / "source.tar.gz"

    def create(self, entries):
        with tarfile.open(self.archive, "w:gz") as archive:
            for name, kind in entries:
                item = tarfile.TarInfo(name)
                item.type = kind
                item.linkname = "/etc/passwd"
                item.size = 1 if kind == tarfile.REGTYPE else 0
                archive.addfile(item, io.BytesIO(b"x") if item.size else None)

    def test_regular_single_root_archive_extracts(self):
        self.create([("repo/src/app.py", tarfile.REGTYPE)])
        extract_archive(self.archive, self.root / "target")
        self.assertEqual((self.root / "target/src/app.py").read_bytes(), b"x")

    def test_unsafe_archives_rejected_before_any_extraction(self):
        scenarios = [
            [("repo/../../escape", tarfile.REGTYPE)], [("/absolute", tarfile.REGTYPE)],
            [("repo/link", tarfile.SYMTYPE)], [("repo/hard", tarfile.LNKTYPE)],
            [("repo/fifo", tarfile.FIFOTYPE)], [("repo/.env", tarfile.REGTYPE)],
            [("repo/file", tarfile.REGTYPE), ("other/file", tarfile.REGTYPE)],
            [("repo/file", tarfile.REGTYPE), ("repo/file", tarfile.REGTYPE)],
        ]
        for entries in scenarios:
            with self.subTest(entries=entries):
                self.create(entries)
                with self.assertRaises(Rejected):
                    extract_archive(self.archive, self.root / "target")
                self.assertFalse((self.root / "target").exists())

    def test_expanded_size_bound(self):
        self.create([("repo/file", tarfile.REGTYPE)])
        with patch("deploy.linux_backend.MAX_EXTRACTED", 0):
            with self.assertRaisesRegex(Rejected, "archive_size_limit"):
                extract_archive(self.archive, self.root / "target")


@unittest.skipUnless(os.name == 'posix', 'Linux process groups and nonblocking pipes require POSIX')
class BoundedProcessTests(unittest.TestCase):
    def test_archive_budget_excludes_retained_backups_and_preserves_them(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            retained, current = root / 'retained.tar', root / 'current.tar'
            retained.write_bytes(b'old' * 1024)
            original = retained.read_bytes()
            with patch('deploy.linux_backend.GIB', 1024):
                run_bounded([sys.executable, '-c',
                    "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(b'new' * 128)", str(current)],
                    timeout=5, budget_root=root, budget_file=current)
            self.assertEqual(retained.read_bytes(), original)
            self.assertEqual(current.read_bytes(), b'new' * 128)

    def test_archive_size_and_free_space_limits_remain_enforced(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            current = root / 'current.tar'
            command = [sys.executable, '-c',
                       "import pathlib,sys,time; print('started',flush=True); time.sleep(.1); pathlib.Path(sys.argv[1]).write_bytes(b'x' * 4096)", str(current)]
            with patch('deploy.linux_backend.GIB', 1024):
                with self.assertRaisesRegex(Rejected, 'candidate_disk_budget'):
                    run_bounded(command, timeout=5, budget_root=root, budget_file=current)
            with patch('deploy.linux_backend.shutil.disk_usage', return_value=Mock(free=0)):
                with self.assertRaisesRegex(Rejected, 'candidate_disk_budget'):
                    run_bounded([sys.executable, '-c', 'pass'], timeout=5,
                                budget_root=root, budget_file=root / 'not-created.tar')

    def test_custom_archive_budget_does_not_expand_other_budgets(self):
        with tempfile.TemporaryDirectory() as folder, patch('deploy.linux_backend.GIB', 1024):
            root = Path(folder)
            archive = root / 'current.tar'
            command = [sys.executable, '-c',
                       "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(b'x' * 2500)", str(archive)]
            run_bounded(command, timeout=5, budget_root=root, budget_file=archive, file_budget_bytes=3072)
            with self.assertRaisesRegex(Rejected, 'candidate_disk_budget'):
                run_bounded(command, timeout=5, budget_root=root, budget_file=archive)
            with self.assertRaises(ValueError):
                run_bounded(command, budget_root=root, file_budget_bytes=3072)
            with patch('deploy.linux_backend.shutil.disk_usage', return_value=Mock(free=2047)):
                with self.assertRaisesRegex(Rejected, 'candidate_disk_budget'):
                    run_bounded(command, timeout=5, budget_root=root, budget_file=archive, file_budget_bytes=3072)

    def test_candidate_directory_still_has_a_total_size_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'large').write_bytes(b'x' * 4096)
            with patch('deploy.linux_backend.GIB', 1024):
                with self.assertRaisesRegex(Rejected, 'candidate_disk_budget'):
                    run_bounded([sys.executable, '-c', 'pass'], timeout=5, budget_root=root)

    def test_normal_output_and_nonzero_exit(self):
        self.assertEqual(run_bounded([sys.executable, '-c', "print('bounded')"], timeout=5).strip(), 'bounded')
        with self.assertRaisesRegex(Rejected, 'command_failed'):
            run_bounded([sys.executable, '-c', 'raise SystemExit(2)'], timeout=5)

    def test_output_and_timeout_limits(self):
        with patch('deploy.linux_backend.MAX_OUTPUT', 64):
            with self.assertRaisesRegex(Rejected, 'command_output_limit'):
                run_bounded([sys.executable, '-c', "print('x' * 10000)"], timeout=5)
        with self.assertRaisesRegex(Rejected, 'command_timeout'):
            run_bounded([sys.executable, '-c', 'import time; time.sleep(5)'], timeout=0.1)

    @unittest.skipUnless(getattr(os, 'geteuid', lambda: -1)() == 0, 'Root ownership check is for the installer validation')
    def test_freeze_owns_files_without_following_python_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'code').mkdir()
            (root / 'venv').mkdir()
            source = root / 'code/app.py'
            source.write_text('pass')
            executable = root / 'venv/python'
            executable.symlink_to(sys.executable)
            before = Path(sys.executable).stat()
            freeze_release(root)
            self.assertEqual(source.stat().st_mode & 0o777, 0o644)
            self.assertEqual((root / 'venv').stat().st_mode & 0o777, 0o755)
            self.assertEqual(source.stat().st_uid, 0)
            self.assertEqual(Path(sys.executable).stat().st_uid, before.st_uid)


if __name__ == "__main__":
    unittest.main()


class OpsSnapshotTests(unittest.TestCase):
    def test_controller_projection_excludes_paths_credentials_and_events(self):
        from deploy.ops_snapshot import project_controller,process_release
        row=project_controller({'current':{'commit':A,'code_dir':'SECRET_PATH'},'previous':{'commit':B},
            'observed_target':B,'events':[{'message':'SECRET'}],'token':'SECRET'})
        self.assertNotIn('SECRET',json.dumps(row));self.assertEqual(row['current_sha'],A)
        self.assertEqual(process_release('/opt/taki-combinations/'+B+'/gateway'),B)
        self.assertIsNone(process_release('/home/ubuntu/taki/current'))

    def test_existing_archive_is_not_checksum_or_restore_verification(self):
        from deploy.ops_snapshot import coverage,directory_size
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'old.tar').write_bytes(b'fixture')
            report=coverage([{'owner':'taki-linux-updater-v1','archive':'old.tar'}],root)
            code=next(r for r in report if r['object']=='code_environment')
            self.assertTrue(code['archive_exists']);self.assertIsNone(code['checksum_verified']);self.assertIsNone(code['restore_verified'])
            report=directory_size(root,0)
            self.assertFalse(report['complete'])

    def test_collector_only_runs_fixed_systemctl_show(self):
        from deploy import ops_snapshot as ops
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'releases').mkdir();(root/'backups').mkdir()
            with patch.object(ops.subprocess,'run',return_value=SimpleNamespace(stdout='Id=taki.service\nActiveState=active\nMainPID=0\n')) as command, \
                 patch.object(ops.os,'statvfs',return_value=SimpleNamespace(f_bavail=8,f_frsize=1024**3),create=True), \
                 patch.object(ops,'atomic_output'):
                result=ops.collect({'current':{'commit':A}},root,root,root)
            self.assertEqual(command.call_args.args[0][1],'show')
            self.assertTrue(result['disk']['releases']['meets_minimum'])
            self.assertNotIn('check',command.call_args.args[0])
