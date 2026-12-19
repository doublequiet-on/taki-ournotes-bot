"""Deployment artwork plans use pinned local metadata without relaxing image checks."""
from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image

from deploy.linux_backend import extract_archive
from scripts.build_offline_release import archive_source
from scripts import prepare_query_assets as cli
from ournotes_bot.sources.errors import ChartDataError
from ournotes_bot.sources.haneoka import prepare_catalog_assets as assets


class StagedArtworkTests(unittest.TestCase):
    commit = 'a' * 40

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.identities = {
            server: {'schema': 'haneoka-resource-release-identity-v1', 'server': server,
                     'releaseId': 'r-' + char * 20, 'sourceId': 'fixture-' + server}
            for server, char in (('jp', '1'), ('intl', '2'))
        }
        self.urls = [
            f"https://haneoka.org/assets/{server}/Assets/AddressableResources/"
            f"Image/Jacket/small/jkt_123.png?release={self.identities[server]['releaseId']}"
            for server in ('jp', 'intl')
        ]
        self.plan = {'schema': 1, 'commit': self.commit, 'capturedAt': int(time.time()),
                     'identities': self.identities, 'urls': self.urls}

    def build_plan(self):
        path = self.root / 'plan.json'
        path.write_bytes(cli.plan_envelope(self.plan))
        return path

    def test_capture_then_prepare_from_verified_warm_cache_no_metadata_network(self):
        plan, cache = self.root / 'plan.json', self.root / 'cache'
        with patch.object(cli, 'CatalogRepository') as repo, \
                patch.object(cli, 'catalog_urls', return_value=self.urls[:1]), \
                patch.object(cli, 'ranking_urls', return_value=self.urls[1:]):
            repo.return_value.state = 'fresh'
            repo.return_value.saved = {'identities': self.identities}
            cli.main(['--capture-plan', str(plan), '--commit', self.commit,
                      '--catalog', str(self.root / 'capture.json')])
            repo.return_value.load.assert_called_once_with(refresh=True)
        actual = cli.read_plan(plan, self.commit, time.time())
        self.assertEqual(actual['urls'], sorted(self.urls))
        self.assertEqual(actual['identities'], self.identities)
        images = cache / 'haneoka-asset-cache'
        images.mkdir(parents=True)
        png = io.BytesIO()
        Image.new('RGB', (3, 4)).save(png, 'PNG')
        for url in self.urls:
            (images / (hashlib.sha256(url.encode()).hexdigest() + '.png')).write_bytes(png.getvalue())
        with patch.object(cli, 'CatalogRepository', side_effect=AssertionError('metadata network')), \
                patch.object(cli, 'ranking_urls', side_effect=AssertionError('ranking network')), \
                patch.object(assets, 'download_asset', side_effect=AssertionError('artwork network')), \
                patch.object(cli, 'prepare_note_assets') as fixed:
            cli.main(['--prepared-plan', str(plan), '--commit', self.commit, '--cache-dir', str(cache)])
            self.assertEqual(fixed.call_count, len(cli.MANIFEST))
        report = json.loads((images / 'prepared-artwork-v1.json').read_bytes())
        self.assertEqual(set(report['assets']), set(self.urls))
        self.assertEqual(report['identities'], self.identities)

    def test_wrong_commit_and_corruption_fail_before_any_image_io(self):
        path = self.build_plan()
        with self.assertRaisesRegex(ValueError, 'Invalid or expired'):
            cli.read_plan(path, 'b'*40, time.time())
        payload = json.loads(path.read_bytes())
        payload['plan']['urls'].pop()
        path.write_bytes(json.dumps(payload).encode())
        with patch.object(cli, 'prepare_note_assets', side_effect=AssertionError('image I/O')), \
                redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaisesRegex(ValueError, 'checksum'):
                cli.main(['--prepared-plan', str(path), '--commit', self.commit, '--cache-dir', str(self.root)])
        self.assertIn('stage=snapshot error=SnapshotRejected', stderr.getvalue())

    def test_wrong_region_release_and_expiry_rejected_even_with_correct_checksum(self):
        self.assertEqual(cli.read_plan(self.build_plan(), self.commit, time.time()), self.plan)
        with self.assertRaisesRegex(ValueError, 'Invalid or expired'):
            cli.read_plan(self.build_plan(), self.commit, self.plan['capturedAt'] + cli.MAX_AGE + 1)
        self.plan['urls'][0] = self.urls[0].replace('r-'+'1'*20, 'r-'+'2'*20)
        with self.assertRaisesRegex(ValueError, 'another release'):
            cli.read_plan(self.build_plan(), self.commit, time.time())

    def test_missing_image_still_fails_without_publishing_manifest(self):
        path = self.build_plan()
        with patch.object(cli, 'prepare_note_assets'), \
                patch.object(assets, 'download_asset', side_effect=ChartDataError('Haneoka HTTP 500')) as fetch, \
                redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(ChartDataError):
                cli.main(['--prepared-plan', str(path), '--commit', self.commit, '--cache-dir', str(self.root)])
        self.assertGreaterEqual(fetch.call_count, 2)
        self.assertFalse((self.root / 'haneoka-asset-cache' / 'prepared-artwork-v1.json').exists())
        self.assertIn('stage=artwork error=HTTP500', stderr.getvalue())

    def test_catalog_diagnostics_retain_only_safe_route_and_underlying_error(self):
        def broken(*a, **kw):
            raise ChartDataError('opaque credentials not logged') from TimeoutError()
        fetch = cli.diagnostic_fetch()
        url = 'https://haneoka.org/api/v1/servers/jp/cards?hidden=DO-NOT-LOG'
        with patch.object(cli, 'public_get', side_effect=broken), redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(ChartDataError):
                cli.step('catalog', fetch, url, 200, 1)
        self.assertEqual(stderr.getvalue(), 'TAKI_QUERY_PREFLIGHT_FAILURE stage=catalog error=TimeoutError request=jp/cards\n')


    def test_release_archive_contains_only_pinned_plan_and_compat_extractor_reads_it(self):
        import subprocess
        source = self.root / 'synthetic-repo'
        source.mkdir()
        def git(*args):
            return subprocess.check_output(['git', '-C', str(source), *args], text=True)
        git('init', '-q')
        (source / 'application.txt').write_text('tracked')
        git('add', 'application.txt')
        git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
            'commit', '-qm', 'fixture')
        commit = git('rev-parse', 'HEAD').strip()
        self.plan['commit'] = commit
        plan = self.root / cli.RELEASE_PLAN_NAME
        plan.write_bytes(cli.plan_envelope(self.plan))
        (self.root / 'private-catalog.json').write_text('must not be archived')
        archive = self.root / 'source.tar.gz'
        archive_source(archive, commit, artwork_plan=plan, cwd=source)
        candidate = self.root / commit
        candidate.mkdir()
        code = candidate / 'code'
        extract_archive(archive, code, commit)
        self.assertEqual({p.name for p in code.iterdir()}, {'application.txt', cli.RELEASE_PLAN_NAME})
        embedded, expected = cli._bundled_plan(code)
        self.assertEqual(expected, commit)
        self.assertEqual(cli.read_plan(embedded, expected, time.time()), self.plan)
        with self.assertRaisesRegex(ValueError, 'commit-bound'):
            cli._bundled_plan(self.root)
