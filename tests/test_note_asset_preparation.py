"""Preparation verifies persistent assets without starting QQ."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ournotes_bot.sources.errors import ChartDataError
from ournotes_bot.sources.haneoka import game_assets


class NoteAssetPreparationTests(unittest.TestCase):
    def test_public_preparation_revalidates_exact_path_and_uses_changed_response(self):
        from PIL import Image
        from ournotes_bot.sources.haneoka import catalog_assets, prepare_catalog_assets

        def png(color):
            with Image.new('RGB', (12, 12), color) as image, io.BytesIO() as stream:
                image.save(stream, 'PNG')
                return stream.getvalue()

        first, changed = png('red'), png('blue')
        tag = '"' + hashlib.md5(first, usedforsecurity=False).hexdigest() + '"'
        old, new = 'r-' + '1' * 20, 'r-' + '2' * 20
        path = '/assets/jp/Assets/AddressableResources/Image/Jacket/test.png'
        previous, current = (catalog_assets.asset_url(path, version) for version in (old, new))
        saved = {'identities': {'jp': {'releaseId': old}}}
        headers = {'etag': tag, 'x-haneoka-release-id': new, 'x-haneoka-source-id': 'source'}
        with patch.object(prepare_catalog_assets, 'catalog_urls', return_value=(previous,)):
            prior = prepare_catalog_assets.prepare(saved, self.root, 0, download=lambda *a, **k: first)
        old_file = self.root / prior['assets'][previous]['file']
        with patch.object(catalog_assets, 'public_response', return_value=(304, b'', headers)) as check:
            self.assertEqual(catalog_assets.download_asset(current, cache_dir=self.root), first)
            check.assert_called_once_with(current, 6_000_000, 12, if_none_match=tag)
            for invalid in ({'etag': 'W/' + tag}, {'etag': ''}, {'x-haneoka-release-id': old},
                            {'x-haneoka-source-id': ''}):
                check.return_value = 304, b'', {**headers, **invalid}
                with self.assertRaises(ValueError):
                    catalog_assets.download_asset(current, cache_dir=self.root)
            for status in (403, 404, 500):
                check.return_value = status, b'', headers
                with self.assertRaises(ChartDataError):
                    catalog_assets.download_asset(current, cache_dir=self.root)
            check.return_value = 200, changed, {k: v for k, v in headers.items() if k != 'etag'}
            self.assertEqual(catalog_assets.download_asset(current, cache_dir=self.root), changed)
            check.return_value = 304, b'', headers
            saved['identities']['jp']['releaseId'] = new
            with patch.object(prepare_catalog_assets, 'catalog_urls', return_value=(current,)):
                result = prepare_catalog_assets.prepare(saved, self.root, 0)
            self.assertEqual((self.root / result['assets'][current]['file']).read_bytes(), first)
            self.assertEqual(old_file.read_bytes(), first)

    def test_untrusted_or_missing_prior_art_cannot_supply_an_image(self):
        from ournotes_bot.sources.haneoka import catalog_assets
        path = '/assets/jp/Assets/AddressableResources/MemberCard/51/member_full.png'
        old, new = 'r-' + '1' * 20, 'r-' + '2' * 20
        previous, current = (catalog_assets.asset_url(path, version) for version in (old, new))
        file = self.root / (hashlib.sha256(previous.encode()).hexdigest() + '.png')
        data = b'prior'
        row = {'bytes': len(data), 'file': file.name, 'sha256': hashlib.sha256(data).hexdigest()}
        manifest = self.root / 'prepared-artwork-v1.json'
        manifest.write_text(json.dumps({'schema': 1, 'assets': {previous: row},
                                        'identities': {'jp': {'releaseId': old}}}))
        headers = {'x-haneoka-release-id': new, 'x-haneoka-source-id': 'source'}
        with patch.object(catalog_assets, 'public_get', return_value=(b'new', headers)), \
             patch.object(catalog_assets, 'public_response', side_effect=AssertionError('invalid candidate')):
            self.assertEqual(catalog_assets.download_asset(current, cache_dir=self.root), b'new')
            file.write_bytes(b'wrong')
            self.assertEqual(catalog_assets.download_asset(current, cache_dir=self.root), b'new')
            file.write_bytes(data)
            for other in (current.replace('/jp/', '/intl/'), current.replace('/51/', '/52/')):
                self.assertEqual(catalog_assets.download_asset(other, cache_dir=self.root), b'new')
            manifest.write_text('{')
            self.assertEqual(catalog_assets.download_asset(current, cache_dir=self.root), b'new')

    def test_preparation_covers_the_public_guide_on_each_catalog(self):
        from ournotes_bot.sources.haneoka import catalog_assets, prepare_catalog_assets
        saved = json.loads((Path(__file__).parent/'fixtures/haneoka_catalog.json').read_text('utf-8'))['snapshot']
        urls = set(prepare_catalog_assets.catalog_urls(saved, saved['fetched_at'] + 1))
        for server, identity in saved['identities'].items():
            for leaf in ('Character/Skill/icon_skill_just_count.png',
                         'Image/Jacket/jkt_001_100014.png'):
                url = catalog_assets.asset_url(f'/assets/{server}/Assets/AddressableResources/{leaf}',
                                               identity['releaseId'])
                self.assertIn(url, urls)
                self.assertNotIn(url.replace(identity['releaseId'], 'r-' + 'f'*20), urls)

    def test_cold_preparation_shares_only_verified_identical_bytes(self):
        from PIL import Image
        from ournotes_bot.sources.haneoka import catalog_assets, prepare_catalog_assets
        def png(color):
            with Image.new('RGB', (8, 8), color) as image, io.BytesIO() as out:
                image.save(out, 'PNG')
                return out.getvalue()
        common, different = png('red'), png('blue')
        identities = {server: {'releaseId': 'r-' + char*20}
                      for server, char in (('jp', '1'), ('intl', '2'))}
        def icon(server, name):
            return catalog_assets.asset_url(
                f'/assets/{server}/Assets/AddressableResources/Character/Skill/icon_skill_{name}.png',
                identities[server]['releaseId'])
        urls = (icon('jp','luck_point'), icon('intl','luck_point'), icon('intl','just_count'))
        payloads = {url: (different if url == urls[-1] else common) for url in urls}
        real_store = prepare_catalog_assets.store_artwork
        with patch.object(prepare_catalog_assets, 'store_artwork', wraps=real_store) as store, \
             patch.object(prepare_catalog_assets, 'download_asset', side_effect=lambda url, **_: payloads[url]) as get:
            assets = prepare_catalog_assets.prepare_urls(identities, urls, self.root, workers=3)['assets']
        self.assertCountEqual([call.args[0] for call in get.call_args_list], urls)
        files = [self.root/assets[url]['file'] for url in urls]
        self.assertEqual([file.read_bytes() for file in files], [common, common, different])
        self.assertEqual(len(set(files)), 3)  # Lookups still use distinct pinned URLs.
        shared = [call for call in store.call_args_list if call.args[2] is not None]
        self.assertEqual(len(shared), 1)
        target, raw, source = shared[0].args
        self.assertEqual({target, source}, set(files[:2]))
        self.assertEqual(raw, common)
        if os.name == 'posix':
            self.assertTrue(files[0].samefile(files[1]))
            self.assertFalse(files[0].samefile(files[2]))
        with patch.object(prepare_catalog_assets, 'download_asset', side_effect=AssertionError('warm cache')):
            self.assertEqual(prepare_catalog_assets.prepare_urls(identities, urls, self.root)['assets'], assets)

        manifest = self.root/'prepared-artwork-v1.json'
        saved_manifest = manifest.read_bytes()
        missing = icon('intl', 'combo')
        with patch.object(prepare_catalog_assets, 'download_asset', side_effect=ChartDataError('Haneoka HTTP 404')):
            with self.assertRaisesRegex(ChartDataError, '404'):
                prepare_catalog_assets.prepare_urls(identities, (*urls, missing), self.root)
        self.assertEqual(manifest.read_bytes(), saved_manifest)

    def test_verified_hard_link_preserves_old_release_after_atomic_replacement(self):
        from ournotes_bot.sources.haneoka.prepare_catalog_assets import atomic_write, store_artwork
        source = self.root/'old.png'
        target = self.root/'new.png'
        source.write_bytes(b'first')
        store_artwork(target, b'first', source)
        self.assertTrue(target.samefile(source))
        atomic_write(target, b'other')
        self.assertEqual(source.read_bytes(), b'first')
        store_artwork(target, b'other', source)
        self.assertFalse(target.samefile(source))
        self.assertEqual(target.read_bytes(), b'other')

    def test_partial_download_retains_failure_and_retry_only_repairs_that_snapshot(self):
        import io,json
        from types import SimpleNamespace
        from PIL import Image
        from ournotes_bot.application.operations_sources import SourceOperations
        from ournotes_bot.sources.haneoka import prepare_catalog_assets as artwork
        saved=json.loads((Path(__file__).parent/'fixtures/haneoka_catalog.json').read_text('utf-8'))['snapshot']
        versions={k:saved['identities'][s]['releaseId'] for k,s in (('data_version','jp'),('text_version','intl'))}
        repository=SimpleNamespace(capture_catalog=lambda:SimpleNamespace(metadata=versions),capture_source_snapshot=lambda:saved)
        ops=SourceOperations(SimpleNamespace(repository=repository))
        url='https://haneoka.org/assets/jp/Assets/AddressableResources/Image/Jacket/retry.png?release='+versions['data_version']
        stream=io.BytesIO();Image.new('RGB',(8,8),'blue').save(stream,format='PNG')
        with patch('ournotes_bot.application.operations_sources.runtime_data_dir',return_value=self.root),patch.object(artwork,'catalog_urls',return_value=(url,)),patch.dict(game_assets.MANIFEST,{},clear=True):
            with patch.object(artwork,'download_asset',side_effect=ChartDataError('offline')):
                report=ops.assets({'snapshot':versions},repair=True)
            self.assertEqual(report['_state'],'partial');self.assertEqual(report['failed'],1)
            with patch.object(artwork,'download_asset',return_value=stream.getvalue()) as download:
                report=ops.assets({'snapshot':versions},repair=True,retry=True)
            self.assertEqual(report['repaired'],1);self.assertEqual(download.call_count,1)

    def test_verified_local_assets_clear_negative_cache_without_network_or_warm_eviction(self):
        import time
        from types import SimpleNamespace
        from ournotes_bot.application.operations_sources import SourceOperations
        from ournotes_bot.sources.haneoka import prepare_catalog_assets as artwork
        cache = self.root/'game-assets'
        cache.mkdir()
        for name, raw in self.payloads.items():
            (cache/self.filename(name)).write_bytes(raw)
        ops = SourceOperations(SimpleNamespace(repository=None))
        warm = self.payloads['skin001.json']
        with patch.object(ops, 'snapshot', return_value={'identities':{}}), \
             patch('ournotes_bot.application.operations_sources.runtime_data_dir', return_value=self.root), \
             patch.object(artwork, 'catalog_urls', return_value=()), \
             patch.object(game_assets, '_fetch', side_effect=AssertionError('network')), \
             patch.dict(game_assets._MEMORY, {'skin001.json':warm}, clear=True), \
             patch.dict(game_assets._FAILED, {'skin001.png':time.monotonic()+100}, clear=True):
            report = ops.assets({'snapshot':{}}, repair=True)
            self.assertEqual(report['failed'], 0)
            self.assertEqual(report['repaired'], 0)
            self.assertNotIn('skin001.png', game_assets._FAILED)
            self.assertIs(game_assets._MEMORY['skin001.json'], warm)
            self.assertEqual(game_assets.asset_bytes('skin001.png', cache), self.payloads['skin001.png'])

    def test_runtime_artwork_repair_clears_negative_cache_and_renders(self):
        self.check_runtime_artwork_repair(reuse=False)

    def test_runtime_artwork_reuse_clears_negative_cache_and_renders(self):
        self.check_runtime_artwork_repair(reuse=True)

    def check_runtime_artwork_repair(self, *, reuse):
        import io,json,time
        from types import SimpleNamespace
        from PIL import Image
        from ournotes_bot.application.operations_sources import SourceOperations
        from ournotes_bot.sources.haneoka import prepare_catalog_assets as artwork
        from ournotes_bot import visuals
        saved=json.loads((Path(__file__).parent/'fixtures/haneoka_catalog.json').read_text('utf-8'))['snapshot']
        versions={'data_version':saved['identities']['jp']['releaseId'],'text_version':saved['identities']['intl']['releaseId']}
        repository=SimpleNamespace(capture_catalog=lambda:SimpleNamespace(metadata=versions),capture_source_snapshot=lambda:saved)
        ops=SourceOperations(SimpleNamespace(repository=repository))
        url='https://haneoka.org/assets/jp/Assets/AddressableResources/Image/Jacket/example.png?release='+versions['data_version']
        image=Image.new('RGB',(16,16),'purple');stream=io.BytesIO();image.save(stream,format='PNG');raw=stream.getvalue()
        cache=self.root/'haneoka-asset-cache';cache.mkdir()
        (cache/(hashlib.sha256(url.encode()).hexdigest()+'.png')).write_bytes(raw if reuse else b'broken')
        visuals._NATIVE_ASSET_FAILED[url]=time.monotonic()+100
        with patch('ournotes_bot.application.operations_sources.runtime_data_dir',return_value=self.root),patch.object(artwork,'catalog_urls',return_value=(url,)),patch.object(artwork,'download_asset',side_effect=AssertionError('network') if reuse else None,return_value=raw),patch.dict(game_assets.MANIFEST,{},clear=True):
            report=ops.assets({'snapshot':versions},repair=True)
        self.assertEqual(report['repaired'],0 if reuse else 1);self.assertEqual(report['failed'],0)
        self.assertEqual(report['reused'],1 if reuse else 0)
        self.assertNotIn(url,visuals._NATIVE_ASSET_FAILED)
        with patch.object(visuals,'runtime_data_dir',return_value=self.root),patch.object(artwork,'download_asset',side_effect=AssertionError('network')):
            rendered=visuals.load_visual_asset(url,(8,8))
        self.assertEqual(rendered.size,(8,8));rendered.close();visuals.invalidate_visual_assets((url,))

    def setUp(self):
        self.payloads = {'skin001.json': b'{"notes":{}}', 'skin001.png': b'fixed-test-atlas'}
        self.manifest = {name: {'url': 'https://example.invalid/' + name,
                               'sha256': hashlib.sha256(raw).hexdigest()}
                         for name, raw in self.payloads.items()}
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        manifest_patch = patch.dict(game_assets.MANIFEST, self.manifest, clear=True)
        manifest_patch.start()
        self.addCleanup(manifest_patch.stop)

    def filename(self, name):
        return self.manifest[name]['sha256'] + Path(name).suffix

    def test_offline_import_and_repeated_preparation_use_valid_local_bytes(self):
        source, cache = self.root / 'source', self.root / 'cache'
        source.mkdir()
        for name, raw in self.payloads.items():
            (source / self.filename(name)).write_bytes(raw)
        with patch.object(game_assets, '_fetch', side_effect=AssertionError('network attempted')):
            paths = game_assets.prepare_note_assets(cache, source)
            self.assertEqual([p.read_bytes() for p in paths], list(self.payloads.values()))
            for path in source.iterdir():
                path.unlink()
            self.assertEqual(game_assets.prepare_note_assets(cache), paths)
        self.assertEqual(sorted(p.name for p in cache.iterdir()), sorted(self.filename(n) for n in self.payloads))

    def test_wrong_or_missing_import_fails_without_network_or_installing_wrong_bytes(self):
        source, cache = self.root / 'source', self.root / 'cache'
        source.mkdir()
        for name in self.payloads:
            (source / self.filename(name)).write_bytes(b'wrong')
        with patch.object(game_assets, '_fetch', side_effect=AssertionError('network attempted')):
            with self.assertRaises(ChartDataError):
                game_assets.prepare_note_assets(cache, source)
            self.assertFalse(cache.exists())
            (source / self.filename('skin001.json')).unlink()
            with self.assertRaises(OSError):
                game_assets.prepare_note_assets(cache, source)

    def test_preparation_budget_is_separate_and_wrong_hash_cannot_replace_cache(self):
        cache = self.root / 'cache'
        game_assets.MANIFEST['skin001.png']['prepare_url']='https://api.github.com/fixed-blob'
        with patch.object(game_assets, '_fetch', side_effect=self.payloads.values()) as fetch:
            paths = game_assets.prepare_note_assets(cache)
        self.assertEqual(len(paths), 2)
        self.assertEqual(fetch.call_args_list[1].args[0], 'https://api.github.com/fixed-blob')
        self.assertTrue(all(call.kwargs == {'timeout': 180} for call in fetch.call_args_list))
        paths[0].write_bytes(b'corrupt previous cache')
        with patch.object(game_assets, '_fetch', return_value=b'wrong'):
            with self.assertRaises(ChartDataError):
                game_assets.prepare_note_assets(cache)
        self.assertEqual(paths[0].read_bytes(), b'corrupt previous cache')
