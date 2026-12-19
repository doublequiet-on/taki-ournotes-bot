import copy
import hashlib
import io
import json
import os
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import uuid
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from ournotes_bot.config import Settings
from ournotes_bot.domain.query_policy import CURRENT_POLICY
from ournotes_bot.commands import _catalog_unknowns, handle_command
from ournotes_bot.data import DataError, SongRepository, regional_catalog
from ournotes_bot.domain.regions import REGIONS
from ournotes_bot.query.card_catalog import query_cards, detail_text
from ournotes_bot.query.continuation import catalog_version
from ournotes_bot.sources.haneoka import catalog as source
from ournotes_bot.sources.haneoka.catalog_assets import asset_url, is_catalog_asset, download_asset
from ournotes_bot.sources.haneoka.catalog_records import skill_record
from ournotes_bot.sources.haneoka.catalog_text import description, references

FIXTURE = Path(__file__).parent / "fixtures/haneoka_catalog.json"


class CatalogTests(unittest.TestCase):
    def test_authorized_prefetch_is_private_and_bound_to_live_catalog(self):
        from ournotes_bot.application.runtime_tasks import RuntimeTasks
        from ournotes_bot.domain.query_policy import CURRENT_PRIVATE_RESOURCE, public_query_access
        from ournotes_bot.sources.haneoka import authorized_assets as assets
        from ournotes_bot.sources.haneoka.chart_data import load_chart
        from ournotes_bot.visuals import encoded_visual_asset

        for doc in self.saved["documents"].values():
            for entry in doc["songs"]["100014"]["difficulty"]:
                entry["scoreId"] = 1400 + entry["difficulty"]
        public = copy.deepcopy(self.saved)
        for doc in public["documents"].values():
            for entry in doc["songs"]["100014"]["difficulty"]:
                entry.pop("file", None)
            for name in ("cards", "support-cards"):
                del doc[name]["51"]
        self.repo.saved = public
        token_file = self.path.with_name("resource-token")
        secret = "hnk_" + "x" * 43
        token_file.write_text(secret, encoding="ascii")
        self.repo.token_file = token_file
        publication, result = self.repo._new_publication(self.saved, authorized=True)
        key = (1, "admin", hashlib.sha256(secret.encode()).digest())
        catalog = source.AuthorizedCatalog(token_file, key, publication, result)
        self.repo._authorized = catalog
        bot = self.main_repo()
        bot.haneoka_token_file = token_file
        image = io.BytesIO()
        Image.new("RGB", (3, 3)).save(image, "PNG")
        score = b'{"meta":{"version":100},"score":{"notes":[{}],"events":{}}}'

        def fetch(url, limit, timeout, token, **kwargs):
            self.assertEqual(token, secret)
            ident = self.saved["identities"][urlsplit(url).path.split("/")[2]]
            data = score if "MusicScore" in url else image.getvalue()
            return data, {"x-haneoka-release-id": ident["releaseId"], "x-haneoka-source-id": ident["sourceId"]}

        with patch.object(assets, "authorized_get", side_effect=fetch) as get:
            with patch.object(bot, "refresh"), patch.object(bot, "capture_catalog", return_value=SimpleNamespace(
                    cache_state="fresh", songs=[], metadata={}, last_successful_sync_at=None)):
                RuntimeTasks.refresh_catalog(SimpleNamespace(repository=bot, _catalog_pool=True))
            self.assertEqual(get.call_count, 16)
            assets.prefetch(bot)
            self.assertEqual(get.call_count, 16)
        self.assertEqual(len(catalog.resources), 16)
        url = next(iter(catalog.resources))
        del catalog.resources[url]
        with patch.object(assets, "authorized_get", return_value=(score, {})):
            assets.prefetch(bot)
        self.assertNotIn(url, catalog.resources)
        timed_out = assets.ChartDataError("request failed")
        timed_out.__cause__ = TimeoutError()
        with patch.object(assets, "authorized_get", side_effect=[timed_out, fetch(url, 0, 0, secret)]) as retry:
            assets.prefetch(bot)
            self.assertEqual(retry.call_count, 2)
            self.assertEqual(retry.call_args.args[2], 45)
        self.assertIn(url, catalog.resources)
        card = next(c for c in result[0][1] if c.id == 51)
        song = next(s for s in result[0][0] if s.id == 100014)
        scope = CURRENT_PRIVATE_RESOURCE.set(lambda url: assets.cached_resource(bot, url))
        self.addCleanup(CURRENT_PRIVATE_RESOURCE.reset, scope)
        policy = CURRENT_POLICY.set(replace(CURRENT_POLICY.get(), haneoka_unpublished=True))
        self.addCleanup(CURRENT_POLICY.reset, policy)
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected download")):
            self.assertEqual(encoded_visual_asset(card.full_url), image.getvalue())
            for chart in song.charts:
                self.assertEqual(load_chart(song, chart, self.path.parent).score["notes"], [{}])
        self.assertEqual(list(self.path.parent.iterdir()), [token_file])
        with public_query_access(), patch("ournotes_bot.visuals.runtime_data_dir", return_value=self.path.parent), \
                patch("ournotes_bot.sources.haneoka.catalog_assets.download_asset",
                      side_effect=assets.ChartDataError("public denied")):
            self.assertIsNone(assets.cached_resource(bot, card.full_url))
            self.assertIsNone(encoded_visual_asset(card.full_url))
            with patch("ournotes_bot.sources.haneoka.chart_data.public_get",
                       side_effect=assets.ChartDataError("public denied")), self.assertRaises(assets.ChartDataError):
                load_chart(song, song.charts[0], self.path.parent)
        token_file.write_text("hnk_" + "y" * 43, encoding="ascii")
        self.assertIsNone(assets.cached_resource(bot, card.full_url))
        token_file.write_text(secret, encoding="ascii")
        self.now += self.repo.ttl
        self.assertIsNone(assets.cached_resource(bot, card.full_url))

    def test_thumbnail_previews_are_not_complete_cards(self):
        from ournotes_bot.sources.haneoka.ranking_art import cards_for

        for resource, index in (("cards", 1), ("support-cards", 2)):
            key, row = next(iter(self.saved["documents"]["jp"][resource].items()))
            row["__contentPreview"] = True
            del row["raw"], row["assetId"]
            row["images"] = {"thumbnail": row["images"]["thumbnail"]}
            records, _ = source.validate(self.saved, self.now)
            self.assertNotIn(int(key), [card.id for card in records[index]])
            self.assertNotIn(int(key), cards_for(self.saved, "jp")[index - 1])
            row["__contentPreview"] = False
            with self.assertRaisesRegex(ValueError, "card raw identity mismatch"):
                source.validate(self.saved, self.now)
            row["__contentPreview"] = True

    def test_public_card_preview_with_extra_views_stays_out_of_queries_and_ranking_art(self):
        from ournotes_bot.sources.haneoka.ranking_art import cards_for

        for resource, index, views in (
            ("cards", 1, ("full", "character", "background", "skill")),
            ("support-cards", 2, ("full", "skill")),
        ):
            with self.subTest(resource=resource):
                _, baseline = next(iter(self.saved["documents"]["jp"][resource].items()))
                key = str(baseline["cardId" if index == 1 else "supportCardId"])
                original = dict(baseline)
                try:
                    baseline["__contentPreview"] = True
                    del baseline["raw"], baseline["assetId"]
                    baseline["images"] = {**original["images"], **{
                        view: original["images"]["thumbnail"] for view in views
                    }}
                    records, _ = source.validate(self.saved, self.now)
                    self.assertNotIn(int(key), [card.id for card in records[index]])
                    self.assertNotIn(int(key), cards_for(self.saved, "jp")[index - 1])

                    baseline["assetId"] = original["assetId"]
                    with self.assertRaisesRegex(ValueError, "card raw identity mismatch"):
                        source.validate(self.saved, self.now)
                    del baseline["assetId"]
                    baseline["raw"] = original["raw"]
                    with self.assertRaisesRegex(ValueError, "card raw identity mismatch"):
                        source.validate(self.saved, self.now)
                    del baseline["raw"]
                    del baseline["images"]["thumbnail"]
                    with self.assertRaisesRegex(ValueError, "card raw identity mismatch"):
                        source.validate(self.saved, self.now)
                finally:
                    baseline.clear()
                    baseline.update(original)

    def test_public_preview_retains_levels_without_a_playable_chart(self):
        from ournotes_bot.sources.errors import ChartDataError
        from ournotes_bot.sources.haneoka.chart_data import load_chart

        row = next(iter(self.saved["documents"]["jp"]["songs"].values()))
        row["__contentPreview"] = True
        for entry in row["difficulty"]:
            for key in ("scoreId", "noteCount", "file"):
                entry.pop(key, None)
        records, _ = source.validate(self.saved, self.now)
        song = next(s for s in records[0] if s.id == row["musicId"])
        self.assertEqual([c.level for c in song.charts], [e["playLevel"] for e in row["difficulty"]])
        self.assertTrue(all(c.notes is None and not c.chart_file for c in song.charts))
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected request")), self.assertRaises(ChartDataError):
            load_chart(song, song.charts[-1], Path(self.temp.name))
        row["difficulty"][0]["file"] = "/invalid"
        with self.assertRaises(ChartDataError):
            source.validate(self.saved, self.now)
        del row["difficulty"][0]["file"]
        del row["__contentPreview"]
        with self.assertRaises(ChartDataError):
            source.validate(self.saved, self.now)

    def test_public_song_analysis_pins_profiles_rates_and_preserves_independent_fallbacks(self):
        import gzip
        import base64
        from ournotes_bot.sources.haneoka.song_metrics import SongMetricsRepository
        from ournotes_bot.sources.haneoka.chart_rates import decode_rates
        from ournotes_bot.sources.haneoka.catalog import _legacy_metrics
        from ournotes_bot.query.song_analysis import deck_score
        from ournotes_bot.query.song_analysis_intent import Deck

        ident = dict(server='jp', schema='haneoka-resource-release-identity-v1',
                     releaseId='r-' + 'a' * 20, sourceId='source-v1')
        reference = dict(downtimeSeconds=30, durationBasis='maximum-last-judged-note-time-across-song-difficulties')
        estimate = dict(target='fc-operation-load', estimatedConstant=26.8, sourceId='source-v1',
                        quality=dict(status='low-confidence', confidence='low', canonicalJudgedCount=4))
        normal = dict(metaStatus='available', referenceId='legacy-normal-theory-relative-v1',
                      scoreKind='chart-relative-factor', reference=reference, n=4, r=28, playLevel=28,
                      nps=8.028, time=93.3, score=7.43108845, eff=3.61610144, sr=.55354001,
                      difficultyEstimate=estimate)
        gek = dict(metaStatus='available', referenceId='legacy-gekisou-fixed-rank3-chronological-v2',
                   reference=dict(reference, segmentRank=3), scoreKind='gekisou-relative', score=12.21412555,
                   eff=5.94361341, justableKind='type-eligible-not-mission-achievable', justableTotal=2)
        meta = {'100027': {'3': dict(chart=normal, gekisou=gek)}}
        documents = {'catalog': dict(server='jp', sourceId='source-v1', resources={
            name: {'count': 1} for name in ('songs', 'song-meta', 'bands')}), 'song-meta': _legacy_metrics(meta),
            'songs': {'100027': dict(musicId=100027, musicTitle=['KiLLKiSS'], bandIds=[2],
                                     difficulty=[dict(difficulty=3, playLevel=28)])},
            'bands': {'2': dict(bandId=2, bandName=['Ave Mujica'])}}
        before = copy.deepcopy(documents)
        # 0, 0, 1999 and 2000 ms. The right endpoint is excluded; simultaneous judgments count.
        packed = bytes((0, 0, 0, 0, 255, 208, 13, 0, 1, 0))
        timeline = dict(format='gzip-delta-v1', noteTypes=[[1, 1]], index=[['100027:3', len(packed), []]],
                        data=base64.b64encode(gzip.compress(packed)).decode())
        rate = dict(notes=4, base=4.0588, windows=[[.13197, .21547, .244, .21612, .28393]] * 25,
                    ranks=[[7, 8645281, 14346675]])
        table = dict(schema='haneoka-chart-rates-v12', releaseId=ident['releaseId'], sourceId='source-v1',
                     charts={'100027:3': rate}, greatFactor=.8, scoreTimelines=timeline)
        calls = []
        def fetch(url, limit, timeout):
            name = urlsplit(url).path.rsplit('/', 1)[1]
            calls.append(name)
            headers = {'x-haneoka-release-id': ident['releaseId'], 'x-haneoka-source-id': ident['sourceId']}
            if name == 'song-meta':
                self.assertEqual(parse_qs(urlsplit(url).query), {'release': [ident['releaseId']]})
            if name == 'jp.json':
                self.assertEqual(url, 'https://haneoka.org/data/chart-rates/jp.json')
                return source.encoded(table), {}
            return source.encoded({'release': ident, 'song-meta': meta}[name]), headers

        metrics = SongMetricsRepository(fetch=fetch, documents=lambda *_: documents)
        snap = metrics.current('jp')
        self.assertEqual(calls, ['release'])
        self.assertIsNone(snap.songs[0].references[3].fc)
        enriched, rows = metrics.analysis(snap, references=True)
        self.assertEqual(calls, ['release', 'song-meta', 'jp.json'])
        ref = enriched.songs[0].references[3]
        self.assertEqual((ref.fc, ref.justable, ref.gekisou_score), ((26.8, '低'), 2, 12.21412555))
        row = rows['100027:3']
        self.assertEqual((row.peak, row.solo_ss, row.five_player_ss), ((0, 3), 8645281, 71733375))
        # The JS table floors the mean over 120 orders, including floating point error.
        self.assertEqual(deck_score(row, Deck(), 93.3), (5150289, 2506223))
        self.assertEqual(metrics.analysis(metrics.current('jp'), references=True)[1], rows)
        self.assertEqual(calls, ['release', 'song-meta', 'jp.json', 'release'])
        self.assertEqual(documents, before)
        for override in (dict(releaseId='stale'), dict(sourceId='wrong'), dict(schema='unknown')):
            with self.assertRaises(ValueError):
                decode_rates(source.encoded(dict(table, **override)), snap)
        for override in (dict(data='%%%'), dict(index=timeline['index'] * 2), dict(index=[['100027:3', 2, []]]),
                         dict(data=base64.b64encode(gzip.compress(packed[:-1])).decode())):
            broken = dict(table, scoreTimelines=dict(timeline, **override))
            bad = decode_rates(source.encoded(broken), snap)['100027:3']
            self.assertIsNone(bad.peak)
            self.assertEqual(deck_score(bad, Deck(), 93.3), (5150289, 2506223))
        rate['notes'] = 5
        self.assertEqual(decode_rates(source.encoded(table), snap), {})
        ident['releaseId'] = 'r-' + 'b' * 20
        estimate['sourceId'] = 'wrong'
        gek['referenceId'] = 'unknown'
        new, rows = metrics.analysis(metrics.current('jp'), references=True)
        self.assertFalse(rows)
        self.assertIsNone(new.songs[0].references[3].fc)
        self.assertIsNone(new.songs[0].references[3].gekisou_score)
        self.assertEqual(new.songs[0].references[3].score, normal['score'])
        self.assertFalse(metrics.analysis(snap)[1])

    def test_metrics_reuses_only_valid_published_resources_and_fetches_missing_at_same_release(self):
        from ournotes_bot.sources.haneoka.song_metrics import SongMetricsRepository
        from ournotes_bot.domain.meta_query import MetaError

        self.repo.load(refresh=True)
        ident = self.saved["identities"]["jp"]
        before = copy.deepcopy(self.repo.saved)
        disk = self.path.read_bytes()
        calls = []
        invalid_songs = False
        song_ids = before["documents"]["jp"]["songs"]

        def fetch(url, limit, timeout):
            parts = urlsplit(url)
            resource = parts.path.rsplit("/", 1)[1]
            calls.append((resource, parse_qs(parts.query)))
            value = {"release": ident, "song-meta": {key: {} for key in song_ids}}[resource]
            return source.encoded(value), {"x-haneoka-release-id": ident["releaseId"],
                                           "x-haneoka-source-id": ident["sourceId"]}

        def capture(server, identity):
            self.assertEqual(server, "jp")
            self.assertEqual(identity, ident)
            with patch.object(self.repo, "lock", Mock()):
                publication = self.repo.metrics_documents(server, identity)
            self.assertIsNotNone(publication)
            resources = {name: {"count": len(rows)} for name, rows in publication.items()
                         if name in ("songs", "bands")}
            resources["song-meta"] = {"count": len(song_ids)}
            return {**publication, "catalog": {**publication["catalog"], "resources": resources},
                    "songs": {"1": {}} if invalid_songs else publication["songs"]}

        metrics = SongMetricsRepository(fetch=fetch, documents=capture)
        self.assertEqual(len(metrics.current("jp").songs), len(song_ids))
        self.assertEqual(calls, [("release", {"projection": ["identity"]}),
                                 ("song-meta", {"release": [ident["releaseId"]]})])
        invalid_songs = True
        calls.clear()
        with self.assertRaises(MetaError) as bad:
            SongMetricsRepository(fetch=fetch, documents=capture).current("jp")
        self.assertEqual(bad.exception.status, "source_incomplete")
        self.assertEqual([name for name, _ in calls], ["release"])
        self.assertEqual(self.repo.saved, before)
        self.assertEqual(self.path.read_bytes(), disk)

    def test_backend_can_start_from_validated_public_cache_without_authorization(self):
        self.repo.load(refresh=True)
        self.now += self.repo.ttl + 1
        token_file = self.path.with_name("resource-token")
        repository = self.main_repo()
        repository.haneoka_token_file = token_file
        repository._catalog_repository = source.CatalogRepository(
            self.path, clock=lambda: self.now, token_file=token_file,
            fetch=Mock(side_effect=AssertionError("startup made a public request")),
        )

        with patch.object(source, "check_access", side_effect=AssertionError("startup checked authorization")):
            repository.load(prefer_public_cache=True)
        self.assertEqual(repository.cache_state, "stale")
        self.assertEqual(len(repository.songs), len(self.saved["documents"]["jp"]["songs"]))

    def test_cold_public_cache_validates_once_with_zero_derived_budget(self):
        self.repo.load(refresh=True)
        for age, state in ((0, "cached"), (self.repo.ttl + 1, "stale")):
            with self.subTest(state=state):
                offline = Mock(side_effect=AssertionError("startup made a public request"))
                cold = source.CatalogRepository(
                    self.path, clock=lambda: self.now + age, fetch=offline, derived_cache_bytes=0,
                )
                with patch.object(source, "validate", wraps=source.validate) as validate:
                    records, metadata, info = cold.load_with_info(prefer_public_cache=True)
                validate.assert_called_once()
                offline.assert_not_called()
                expected = source.validate(self.repo.saved, self.now + age, stale=state == "stale")
                self.assertEqual((records, info), (expected[0], expected.info))
                self.assertEqual(cold.state, state)
                self.assertIsNotNone(metadata["last_successful_sync_at"])
                self.assertEqual(cold.cache_metrics()["retained_bytes"], 0)

    def test_song_name_index_stays_with_the_captured_catalog(self):
        from ournotes_bot.commands import resolve_command

        bot = self.main_repo()
        bot.load(refresh=True)
        previous = bot.capture_query_view()
        song = previous.songs[0]
        query = f"/查曲 {song.title}"
        self.assertEqual(resolve_command(query, previous).songs[0].id, song.id)
        self.assertIs(previous.song_name_index.exact[str(song.id)][0], song)

        new_title = "Published replacement song title"
        for server in ("jp", "intl"):
            self.saved["documents"][server]["songs"][str(song.id)]["musicTitle"] = [new_title, "", "", "", ""]
        bot.load(refresh=True)
        current = bot.capture_query_view()
        self.assertEqual(previous.metadata["data_version"], current.metadata["data_version"])
        self.assertIsNot(previous.song_name_index, current.song_name_index)
        self.assertEqual(resolve_command(query, previous).songs[0].title, song.title)
        self.assertEqual(resolve_command(f"/查曲 {new_title}", current).songs[0].title, new_title)
        self.assertNotEqual(resolve_command(query, current).songs, (song,))

    def test_current_cache_reuses_verified_conversion_and_bounds_shared_slot(self):
        self.repo.load(refresh=True)
        original_size = self.repo.cache_metrics()['retained_bytes']
        self.repo.fetch = Mock(side_effect=self.probe_responses())
        with patch.object(source, 'convert', wraps=source.convert) as convert, \
             patch.object(source, 'convert_info', wraps=source.convert_info) as info, \
             patch.object(source, 'retained_size', wraps=source.retained_size) as size:
            first = self.repo.current_with_info()
            measured = size.call_count
            second = self.repo.current_with_info()
        self.assertIs(first[0], second[0])
        self.assertIs(first[2], second[2])
        self.assertIsNot(first[1], second[1])
        self.assertEqual((convert.call_count, info.call_count, self.repo.fetch.call_count), (0, 0, 4))
        self.assertEqual(size.call_count, measured, 'hot hits must not walk the retained graph')
        self.assertEqual(self.repo.cache_metrics()['retained_bytes'], original_size)
        self.assertEqual(self.repo.cache_metrics()['publications'], 1)
        first[1]['info_catalog_available']['gachas'] = not second[1]['info_catalog_available']['gachas']
        self.assertNotEqual(first[1]['info_catalog_available'], second[1]['info_catalog_available'])
        self.assertEqual(self.repo.current_with_info()[1], second[1])
        self.now += 1
        latest = self.repo.current_with_info()[1]
        self.assertEqual((second[1]['identity_checked_at'], latest['identity_checked_at']),
                         (self.now - 1, self.now))

    def test_shared_guide_preserves_source_and_separates_operations(self):
        from ournotes_bot.commands import resolve_command

        original = copy.deepcopy(self.saved)
        for server, resource, key in (("intl", "songs", "100091"), ("jp", "cards", "51"),
                                      ("jp", "support-cards", "51"), ("jp", "characters", "15")):
            doc = self.saved["documents"][server]
            del doc[resource][key]
            doc["catalog"]["resources"][resource]["count"] -= 1
        bot = self.main_repo()
        bot.load(refresh=True)
        for region in REGIONS.values():
            with self.subTest(region=region.code):
                view = bot.for_query_region(region)
                self.assertEqual([s.id for s in view.songs], [100014, 100091])
                self.assertEqual(sum(c.id == 15 for c in view.characters), 1)
                self.assertEqual(resolve_command("/查角色 15", view).status, "success")
                for command in ("/查卡 51", "/查卡面 51", "/查留影卡 51", "/查留影卡面 51"):
                    card, = resolve_command(command, view).catalog.cards
                    self.assertEqual(card.catalog["server"], "intl")
                    self.assertIn("/assets/intl/", card.full_url)
                local = regional_catalog(view.capture_catalog())
                self.assertEqual(51 in {c.id for c in local.cards}, region.catalog == "intl")
                self.assertEqual(51 in {c.id for c in local.support_cards}, region.catalog == "intl")
                self.assertEqual(15 in {c.id for c in local.characters}, region.catalog == "intl")
                self.assertEqual(100091 in {s.id for s in local.songs}, region.catalog == "jp")
                self.assertEqual(view.songs[0].catalog["chart_source"]["identity"]["server"], region.catalog)
                self.assertEqual(view.songs[1].catalog["chart_source"]["identity"]["server"], "jp")
                if region.catalog != "jp":
                    self.assertFalse(view.songs[1].catalog["available_at"])
                    self.assertFalse(view.songs[1].catalog["song_events"])
                    self.assertFalse(view.songs[1].start_at)
        # The second edition catching up does not add the same item twice.
        added = source.added_since(self.saved, original)
        self.assertFalse(any(added["ids"].values()))

    def test_legacy_intl_card_without_progression_keeps_public_cache_readable(self):
        saved = json.loads(FIXTURE.read_bytes())["snapshot"]
        intl = saved["documents"]["intl"]
        intl.pop("progression", None)
        jp = saved["documents"]["jp"]
        for resource in ("cards", "support-cards"):
            del jp[resource]["51"]
            jp["catalog"]["resources"][resource]["count"] -= 1
        self.repo._write(saved)
        bot = self.main_repo()
        with patch.object(self.repo, "_collect", side_effect=AssertionError("unexpected refresh")):
            bot.load(prefer_public_cache=True)
            for view in (bot, bot.for_query_region(REGIONS["tw"])):
                for cards in (view.cards, view.support_cards):
                    card = next(c for c in cards if c.id == 51)
                    self.assertEqual(card.catalog["server"], "intl")
                    self.assertIsNone(card.catalog["stats_level1"])
                    self.assertFalse(card.catalog["level_curve"])
        self.assertNotIn("progression", self.repo.saved["documents"]["intl"])

    def test_normal_card_commands_include_authorized_catalog_and_fall_back_to_public(self):
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.sources.errors import ChartDataError

        authorized = copy.deepcopy(self.saved)
        # A song visible only on the authorized international release.
        for doc in (*self.saved["documents"].values(), authorized["documents"]["jp"]):
            del doc["songs"]["100014"]
            doc["catalog"]["resources"]["songs"]["count"] -= 1
        authorized["documents"]["intl"]["songs"]["100014"]["musicTitle"] = ["Fixture Solo"] * 5
        for server in ("jp", "intl"):
            documents = self.saved["documents"][server]
            for resource in ("cards", "support-cards"):
                del documents[resource]["51"]
                documents["catalog"]["resources"][resource]["count"] -= 1
        bot = self.main_repo()
        bot.load(refresh=True)
        self.assertNotIn("51", self.repo._read()["documents"]["jp"]["cards"])
        token_file = self.path.with_name("resource-token")
        token_file.write_text("hnk_" + "x" * 43, encoding="ascii")
        self.repo.token_file = token_file
        bot.haneoka_token_file = token_file
        calls = []

        def authenticated(url, limit, timeout, token, *, header_retry=False, retry_http_500=False):
            self.assertEqual(token, "hnk_" + "x" * 43)
            parts = urlsplit(url)
            self.assertEqual(parts.netloc, "haneoka.org")
            calls.append(parts.path)
            self.assertEqual(header_retry, parts.path != "/api/v1/content-visibility")
            self.assertEqual(retry_http_500, header_retry)
            if parts.path == "/api/v1/content-visibility":
                return source.encoded({"group": "admin", "version": 5}), {}
            server, resource = parts.path.split("/")[-2:]
            ident = authorized["identities"][server]
            query = parse_qs(parts.query)
            self.assertEqual(query["release"], [ident["releaseId"]])
            docs = authorized["documents"][server]
            value = {"entries": {}} if resource in {"events", "gacha"} else docs[resource]
            if "id" in query:
                value = {"items": {key: value[key] for key in query["id"]}, "missing": []}
            return source.encoded(value), {
                "x-haneoka-release-id": ident["releaseId"], "x-haneoka-source-id": ident["sourceId"],
            }

        with patch("ournotes_bot.sources.haneoka.catalog_access.authorized_get", side_effect=authenticated):
            bot.refresh()
        self.assertIn("/api/v1/servers/jp/cards", calls)
        self.assertIn("/api/v1/servers/intl/support-cards", calls)
        public_bytes = self.path.read_bytes()
        self.assertNotIn("51", self.repo._read()["documents"]["jp"]["cards"])
        self.assertFalse(resolve_command("/查卡 51", bot).catalog.cards)
        self.assertFalse(resolve_command("/查卡 51", bot.for_query_access(True)).catalog.cards)
        token = CURRENT_POLICY.set(SimpleNamespace(haneoka_unpublished=True))
        self.addCleanup(CURRENT_POLICY.reset, token)
        selected = bot.for_query_access(True)
        for region in REGIONS.values():
            private = selected.for_query_region(region)
            public = selected.for_query_access(False).for_query_region(region)
            for head in ("查卡", "查支援卡", "查卡面", "查SNAP卡面"):
                command = f"/{head} 51 20260924 {region.code}"
                self.assertEqual([c.id for c in resolve_command(command, private).catalog.cards], [51])
                self.assertFalse(resolve_command(command, public).catalog.cards)
            common = next(s for s in private.songs if s.id == 100091)
            self.assertFalse(common.catalog["chart_source"].get("memory_only"))
            for command in ("/查曲 Fixture Solo", "/查谱面 Fixture Solo EX"):
                song, = resolve_command(command, private).songs
                self.assertEqual(song.catalog["chart_source"]["identity"], authorized["identities"]["intl"])
                self.assertTrue(song.catalog["chart_source"]["memory_only"])
                self.assertFalse(resolve_command(command, public).songs)
        self.assertNotIn(b"Fixture Solo", self.path.read_bytes())
        self.assertNotIn(100014, {s.id for s in regional_catalog(selected.capture_catalog()).songs})
        self.assertFalse(resolve_command("/查卡 51", selected.for_query_access(False)).catalog.cards)
        self.assertEqual([card.id for card in resolve_command("/查卡 51", selected).catalog.cards], [51])
        self.assertEqual([card.id for card in resolve_command("/查留影卡 51", selected).catalog.cards], [51])
        for command, kind, ident in (("/查卡 id", "leaderSkill", 49), ("/查留影卡 id", "supportSkill", 11)):
            for allowed in (False, True, False):
                table = resolve_command(command, selected.for_query_access(allowed)).skill_table
                ids = {n for s in table.sections if s.kind == kind for col in s.columns for row in col for n in row.ids}
                self.assertEqual(ident in ids, allowed)
        art = resolve_command("/查卡面 51", selected).catalog
        self.assertEqual(art.request.mode, "art")
        self.assertEqual([card.id for card in art.cards], [51])
        self.assertEqual(self.path.read_bytes(), public_bytes)
        self.assertNotIn("51", bot.capture_source_snapshot()["documents"]["jp"]["cards"])
        self.assertNotIn("51", self.repo.metrics_documents("jp", authorized["identities"]["jp"])["cards"])
        with patch.object(self.repo, "_read_public_snapshot", return_value=None):
            artwork = bot.capture_source_snapshot()
        self.assertNotIn("51", artwork["documents"]["jp"]["cards"])
        self.assertEqual(self.path.read_bytes(), public_bytes)

        identities = self.saved["identities"]
        self.repo.fetch = lambda url, limit, timeout: (
            self.probe_responses(identities)(url, limit, timeout) if limit == 512000
            else self.respond(url, limit, timeout)
        )
        with patch("ournotes_bot.sources.haneoka.catalog_access.authorized_get", side_effect=authenticated):
            current = bot.for_query_access(True).current_query_view()
            self.assertEqual(resolve_command("/查谱面 Fixture Solo EX", current).status, "success")
            self.assertEqual([card.id for card in resolve_command("/查卡 51", current).catalog.cards], [51])
        self.assertNotIn("51", self.repo.metrics_documents("jp", authorized["identities"]["jp"])["cards"])

        captured = current.capture_query_view()
        public = captured.capture_source_snapshot()
        self.assertNotIn("51", public["documents"]["jp"]["cards"])
        newer = copy.deepcopy(public)
        newer["identities"]["jp"]["releaseId"] = "r-" + "b" * 20
        self.repo._write(newer)
        self.assertEqual(self.repo._read()["identities"], newer["identities"])
        self.assertIsNone(captured.capture_source_snapshot())
        self.assertEqual([card.id for card in resolve_command("/查卡 51", captured).catalog.cards], [51])
        self.path.write_bytes(public_bytes)

        authorized["documents"]["jp"]["progression"]["memberCardLevels"] = None
        with patch("ournotes_bot.sources.haneoka.catalog_access.authorized_get", side_effect=authenticated):
            report = bot.synchronize_catalog(force=True)
        self.assertNotIn(51, [card.id for card in bot.for_query_access(True).cards])
        self.assertTrue(report["persisted"])
        self.assertEqual(report["added_counts"]["cards"], 0)
        self.assertNotIn("51", self.repo.metrics_documents("jp", identities["jp"])["cards"])

        authorized["documents"]["jp"]["progression"]["memberCardLevels"] = self.saved["documents"]["jp"]["progression"]["memberCardLevels"]
        with patch("ournotes_bot.sources.haneoka.catalog_access.authorized_get", side_effect=authenticated):
            bot.refresh()

        with patch("ournotes_bot.sources.haneoka.catalog_access.authorized_get",
                   side_effect=ChartDataError("Haneoka resource HTTP 401")):
            current = bot.for_query_access(True).current_query_view()
            self.assertFalse(resolve_command("/查曲 Fixture Solo", current).songs)
            self.assertNotIn(51, [card.id for card in current.cards])
            self.assertNotIn(51, [card.id for card in bot.for_query_access(True).cards])
            with patch.object(self.repo, "_collect", side_effect=OSError("public origin unavailable")):
                bot.refresh()
        self.assertEqual(bot.cache_state, "stale")
        self.assertNotIn(51, [card.id for card in bot.cards])

    def test_authorized_card_image_stays_out_of_public_disk_cache(self):
        from ournotes_bot.sources.errors import ChartDataError
        from ournotes_bot.visuals import _asset

        url = asset_url("/assets/jp/Assets/AddressableResources/MemberCard/51/member_full.png",
                        self.saved["identities"]["jp"]["releaseId"])
        token_file = self.path.with_name("resource-token")
        payload = io.BytesIO()
        Image.new("RGB", (32, 32), "red").save(payload, "PNG")
        token = CURRENT_POLICY.set(SimpleNamespace(haneoka_unpublished=True))
        self.addCleanup(CURRENT_POLICY.reset, token)
        with patch.dict(os.environ, {"OURNOTES_HANEOKA_TOKEN_FILE": str(token_file)}), \
             patch("ournotes_bot.visuals.runtime_data_dir", return_value=self.path.parent), \
             patch("ournotes_bot.sources.haneoka.catalog_assets.download_asset",
                   side_effect=[ChartDataError("Haneoka HTTP 403"), payload.getvalue()]) as download:
            image = _asset(url, (16, 16))
        self.assertIsNotNone(image)
        image.close()
        self.assertEqual(download.call_args.kwargs, {"token_file": token_file})
        self.assertEqual(list((self.path.parent / "haneoka-asset-cache").glob("*.png")), [])

    def test_old_public_art_does_not_bypass_new_visibility_or_cache_private_bytes(self):
        from ournotes_bot import visuals
        from ournotes_bot.domain.query_policy import ExecutionPolicy
        from ournotes_bot.sources.haneoka import catalog_assets, transport

        path = "/assets/jp/Assets/AddressableResources/MemberCard/51/member_full.png"
        old, new = "r-" + "3" * 20, "r-" + "4" * 20
        previous, current = (asset_url(path, release) for release in (old, new))
        cache = self.path.parent / "haneoka-asset-cache"
        cache.mkdir()
        public_file = cache / (hashlib.sha256(previous.encode()).hexdigest() + ".png")
        with io.BytesIO() as stream, Image.new("RGB", (12, 12), "red") as image:
            image.save(stream, "PNG")
            public = stream.getvalue()
        with io.BytesIO() as stream, Image.new("RGB", (12, 12), "blue") as image:
            image.save(stream, "PNG")
            private = stream.getvalue()
        public_file.write_bytes(public)
        row = {"file": public_file.name, "bytes": len(public), "sha256": hashlib.sha256(public).hexdigest()}
        (cache / "prepared-artwork-v1.json").write_text(json.dumps({
            "schema": 1, "identities": {"jp": {"releaseId": old}}, "assets": {previous: row}}))
        headers = {"x-haneoka-release-id": new, "x-haneoka-source-id": "fixture"}
        with patch.object(visuals, "runtime_data_dir", return_value=cache.parent), \
             patch.object(visuals, "haneoka_token_file", return_value=self.path), \
             patch.object(catalog_assets, "public_response", return_value=(403, b"", {})) as check, \
             patch("ournotes_bot.sources.haneoka.catalog_access.read_token", return_value="fixture"), \
             patch.object(transport, "authorized_get", return_value=(private, headers)) as authorized:
            self.assertIsNone(visuals.encoded_visual_asset(current))
            authorized.assert_not_called()
            token = CURRENT_POLICY.set(ExecutionPolicy(haneoka_unpublished=True))
            try:
                self.assertEqual(visuals.encoded_visual_asset(current), private)
            finally:
                CURRENT_POLICY.reset(token)
            self.assertIsNone(visuals.encoded_visual_asset(current))
            authorized.assert_called_once_with(current, 6_000_000, 12, "fixture")
            self.assertEqual(check.call_count, 3)
            self.assertEqual(list(cache.glob("*.png")), [public_file])
            self.assertEqual(public_file.read_bytes(), public)

    def test_derived_budget_bypass_preserves_queries(self):
        self.repo.derived_cache_bytes = 0
        self.repo.load(refresh=True)
        self.repo.fetch = Mock(side_effect=self.probe_responses())
        with patch.object(source, 'convert', wraps=source.convert) as convert, \
             patch.object(source, 'convert_info', wraps=source.convert_info) as info:
            first = self.repo.current_with_info()
            second = self.repo.current_with_info()
        self.assertEqual(first, second)
        self.assertIsNot(first[0], second[0])
        self.assertEqual((convert.call_count, info.call_count), (2, 2))
        metrics = self.repo.cache_metrics()
        self.assertEqual((metrics['retained_bytes'], metrics['variants']), (0, 0))
        self.assertGreater(metrics['bypasses'], 0)

    def test_two_distinct_slots_share_one_derived_byte_budget(self):
        self.repo.load(refresh=True)
        saved = self.repo.saved
        before = self.repo.cache_metrics()['retained_bytes']
        self.repo.derived_cache_bytes = before + before // 4
        candidate = copy.deepcopy(saved)
        candidate['identities']['jp']['releaseId'] = 'r-' + 'b' * 20
        candidate['identities']['jp']['sourceId'] = 'new-query-source'
        candidate['documents']['jp']['catalog']['sourceId'] = 'new-query-source'
        self.repo.fetch = Mock(side_effect=self.probe_responses(candidate['identities']))
        with patch.object(self.repo, '_collect', return_value=candidate):
            current = self.repo.current_with_info()
        metrics = self.repo.cache_metrics()
        self.assertIs(self.repo.saved, saved)
        self.assertEqual(metrics['publications'], 2)
        self.assertEqual(metrics['variants'], 1)
        self.assertLessEqual(metrics['retained_bytes'], metrics['byte_limit'])
        self.assertEqual(current[1]['data_version'], candidate['identities']['jp']['releaseId'])
        self.repo.fetch = Mock(side_effect=self.probe_responses(saved['identities']))
        original = self.repo.current_with_info()
        self.assertEqual(original[1]['data_version'], saved['identities']['jp']['releaseId'])
        self.assertLessEqual(self.repo.cache_metrics()['retained_bytes'], self.repo.derived_cache_bytes)

    def test_derived_publication_keeps_old_metadata_after_persistence_recovery(self):
        with patch.object(self.repo, '_write', side_effect=OSError('fixture disk full')):
            self.repo.load(refresh=True)
        self.repo.fetch = Mock(side_effect=self.probe_responses())
        _, old, _ = self.repo.current_with_info()
        before = copy.deepcopy(old)
        _, new, _, report = self.repo.synchronize_with_info()
        self.assertTrue(report['persisted'])
        self.assertEqual(old, before)
        self.assertIsNone(old['last_successful_sync_at'])
        self.assertEqual(new['last_successful_sync_at'], new['cached_at'])
        self.assertIsNot(old, new)

    def test_cached_snapshot_still_checks_time_and_failed_probe(self):
        self.repo.load(refresh=True)
        self.repo.fetch = Mock(side_effect=self.probe_responses())
        self.repo.current_with_info()
        self.now -= 400
        with self.assertRaisesRegex(ValueError, 'timestamp'):
            self.repo.current_with_info()
        self.repo.fetch = Mock(side_effect=OSError('fixture offline'))
        with self.assertRaises(OSError):
            self.repo.current_with_info()

    def test_same_label_new_content_replaces_records_fingerprint(self):
        bot = self.main_repo()
        bot.load(refresh=True)
        old = bot.capture_catalog()
        old_version = catalog_version(bot)
        candidate = copy.deepcopy(self.repo.saved)
        song = next(iter(candidate['documents']['jp']['songs'].values()))
        song['composer'][0] += ' fixture replacement'
        with patch.object(self.repo, '_collect', return_value=candidate):
            bot.refresh()
        current = bot.capture_catalog()
        self.assertEqual(current.metadata['data_version'], old.metadata['data_version'])
        self.assertNotEqual(current.records_version, old.records_version)
        self.assertNotEqual(catalog_version(bot), old_version)
        self.assertNotIn('fixture replacement', old.songs[0].composer)

    def test_stale_variant_does_not_modify_fresh_records(self):
        bot = self.main_repo()
        bot.load(refresh=True)
        old = bot.capture_catalog()
        captured = copy.deepcopy(old)
        with patch.object(self.repo, 'fetch', side_effect=OSError('fixture offline')):
            bot.refresh()
        stale = bot.capture_catalog()
        self.assertEqual(stale.cache_state, 'stale')
        self.assertTrue(stale.cards[0].catalog['detail_stale'])
        self.assertNotEqual(stale.records_version, old.records_version)
        self.repo.fetch = Mock(side_effect=self.probe_responses())
        recovered = bot.current_query_view().capture_catalog()
        self.assertFalse(recovered.cards[0].catalog['detail_stale'])
        self.assertEqual(recovered.records_version, old.records_version)
        self.assertEqual(old, captured)
        self.assertLessEqual(self.repo.cache_metrics()['variants'], 2)

    def test_many_publications_do_not_retain_history(self):
        self.repo.load(refresh=True)
        for index in range(8):
            candidate = copy.deepcopy(self.repo.saved)
            self.now += 1
            candidate['fetched_at'] = self.now
            with patch.object(self.repo, '_collect', return_value=candidate):
                self.repo.load(refresh=True)
            self.repo.fetch = Mock(side_effect=self.probe_responses(candidate['identities']))
            self.repo.current_with_info()
            metrics = self.repo.cache_metrics()
            self.assertLessEqual(metrics['publications'], 2)
            self.assertLessEqual(metrics['variants'], 4)
            self.assertLessEqual(metrics['retained_bytes'], metrics['byte_limit'])
        self.assertEqual(metrics['publications'], 1)

    def test_natural_current_view_checks_release_and_never_falls_back(self):
        self.repo.load(refresh=True)
        before=copy.deepcopy(self.repo.saved)
        self.repo.fetch=Mock(side_effect=self.probe_responses())
        with patch.object(self.repo,'_collect',side_effect=AssertionError('unchanged release redownload')):
            records,metadata,info=self.repo.current_with_info()
        self.assertTrue(records[0]);self.assertEqual(self.repo.fetch.call_count,2)
        self.assertEqual(self.repo.saved,before)
        self.repo.fetch=Mock(side_effect=OSError('fixture network failure'))
        with self.assertRaises(OSError): self.repo.current_with_info()
        self.assertEqual(self.repo.saved,before)

    def probe_responses(self, versions=None):
        identities = versions or self.saved['identities']
        def respond(url,limit,timeout):
            self.assertEqual(limit,512000)
            server=urlsplit(url).path.split('/')[-2]
            ident=identities[server]
            return source.encoded(ident),{'x-haneoka-release-id':ident['releaseId'],'x-haneoka-source-id':ident['sourceId']}
        return respond

    def test_current_new_release_does_not_consume_legacy_refresh_or_persistence(self):
        self.repo.load(refresh=True)
        before=copy.deepcopy(self.repo.saved);disk=self.path.read_bytes();state=self.repo.state
        candidate=copy.deepcopy(before);candidate['identities']['jp']['releaseId']='r-'+'b'*20
        candidate['identities']['jp']['sourceId']='new-query-source'
        candidate['documents']['jp']['catalog']['sourceId']='new-query-source'
        self.repo.fetch=Mock(side_effect=self.probe_responses(candidate['identities']))
        with patch.object(self.repo,'_collect',return_value=candidate) as collect:
            self.repo.current_with_info();self.repo.current_with_info()
        collect.assert_called_once()
        self.assertEqual(self.repo.saved,before)
        self.assertEqual(self.path.read_bytes(),disk)
        self.assertEqual(self.repo.state,state)

    def test_admin_sync_unchanged_checks_both_versions_without_full_download(self):
        self.repo.load(refresh=True)
        self.repo.fetch=Mock(side_effect=self.probe_responses())
        with patch.object(self.repo,'_collect',side_effect=AssertionError('full refresh')):
            *_,report=self.repo.synchronize_with_info()
        self.assertEqual(report['code'],'upstream_unchanged')
        self.assertEqual(self.repo.fetch.call_count,2)
        self.assertTrue(report['persisted'])
        self.assertEqual(set(report['added_counts'].values()),{0})

    def test_admin_sync_text_version_and_unsaved_result(self):
        self.repo.load(refresh=True)
        candidate=copy.deepcopy(self.repo.saved)
        candidate['identities']['intl']['releaseId']='r-'+'b'*20
        candidate['fetched_at']=self.now+1
        self.now+=2
        self.repo.fetch=Mock(side_effect=self.probe_responses(candidate['identities']))
        with patch.object(self.repo,'_collect',return_value=candidate),patch.object(self.repo,'_write',side_effect=OSError('disk full')):
            *_,report=self.repo.synchronize_with_info()
        self.assertEqual(report['code'],'updated_unsaved')
        self.assertTrue(report['published']);self.assertFalse(report['persisted'])
        self.assertNotEqual(report['before_version']['intl'],report['after_version']['intl'])

    def test_admin_sync_failure_retains_cache_and_does_not_claim_publication(self):
        self.repo.load(refresh=True)
        with patch.object(self.repo,'_collect',side_effect=OSError('offline')):
            *_,report=self.repo.synchronize_with_info(True)
        self.assertEqual(report['code'],'refresh_failed_cached')
        self.assertFalse(report['published']);self.assertTrue(report['data_available'])

    def test_admin_sync_without_valid_cache_reports_unavailable(self):
        with patch.object(self.repo,'_collect',side_effect=OSError('offline')):
            records,_,_,report=self.repo.synchronize_with_info(True)
        self.assertIsNone(records)
        self.assertEqual(report['code'],'no_available_data')

    def test_admin_sync_retries_unsaved_snapshot_without_fetching_catalog(self):
        self.repo.load(refresh=True)
        self.repo._durable_fetched_at=None
        self.repo.state='unsaved'
        self.repo.fetch=Mock(side_effect=self.probe_responses())
        with patch.object(self.repo,'_collect',side_effect=AssertionError('catalog refetch')):
            *_,report=self.repo.synchronize_with_info()
        self.assertTrue(report['persisted']);self.assertEqual(report['code'],'upstream_unchanged')

    def test_admin_sync_repairs_corrupt_disk_from_valid_same_version_memory(self):
        self.repo.load(refresh=True)
        self.path.write_text('broken',encoding='utf-8')
        self.repo.fetch=Mock(side_effect=self.probe_responses())
        with patch.object(self.repo,'_collect',side_effect=AssertionError('catalog refetch')):
            *_,report=self.repo.synchronize_with_info()
        self.assertTrue(report['persisted']);self.assertEqual(self.repo._read(),self.repo.saved)

    def setUp(self):
        fixture = json.loads(FIXTURE.read_bytes())
        self.saved, self.expected = fixture["snapshot"], fixture["expected_yume"]
        self.saved["documents"]["jp"].setdefault("ui-marks", {})
        self.saved["documents"]["intl"].setdefault("ui-marks", {})
        self.saved["documents"]["intl"].setdefault("progression", {k:[] for k in ("memberCardLevels","memberCardRanks","supportCardLevels","supportCardRanks")})
        self.now, self.calls = 1100, []
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "haneoka-catalog-jp-v1.json"
        self.fetch = Mock(side_effect=self.respond)
        self.repo = source.CatalogRepository(self.path, fetch=self.fetch, clock=lambda: self.now)

    def respond(self, url, limit, timeout):
        self.calls.append(url)
        parts = urlsplit(url)
        self.assertEqual(parts.netloc, "haneoka.org")
        server, resource = parts.path.split("/")[-2:]
        self.assertLessEqual(timeout, 20)
        self.assertEqual(limit, 8_000_000)
        ident = self.saved["identities"][server]
        query = parse_qs(parts.query)
        if resource == "release":
            self.assertEqual(query, {"projection": ["identity"]})
            value = ident
        else:
            self.assertEqual(query["release"], [ident["releaseId"]])
            value = self.saved["documents"][server].get(resource, {})
            if resource in {"events", "gacha"} and "id" not in query:
                value = {"entries": value}
            if "id" in query:
                self.assertLessEqual(len(query["id"]), 100)
                value = {"items": {k: value[k] for k in query["id"]}, "missing": []}
        return source.encoded(value), {"x-haneoka-release-id": ident["releaseId"], "x-haneoka-source-id": ident["sourceId"]}

    def records(self):
        return source.validate(self.saved, self.now)[0]

    def test_ticket_rates_and_exchange_come_from_the_captured_pool(self):
        from ournotes_bot.commands import resolve_command

        jp = self.saved["documents"]["jp"]
        jp["catalog"]["resources"]["gacha"] = {"count": 2}
        jp["gacha"] = {key: {"id": key, "kind": "gacha", "title": ["同名"], "featured": [],
                             "category": "ticket"} for key in ("71", "72")}
        calls = []

        def fetch(url, limit, timeout):
            resource = urlsplit(url).path.split("/")[-1]
            ids = parse_qs(urlsplit(url).query).get("id", [])
            if resource == "gacha" and ids:
                value = {"items": {key: dict(jp["gacha"][key], ticketItem={"id": int(key)+100},
                    rewards=[{"resourceType": 2, "resourceId": 51, "rarity": 4, "rate": rate, "pickup": False},
                             {"resourceType": 3, "resourceId": 51, "rarity": 4, "rate": 1-rate, "pickup": False}])
                    for key, rate in (("71", 0.25), ("72", 0.5))}, "missing": []}
            elif resource == "exchange":
                entry = {"category": ["SPシール交換所"], "id": "91"}
                shop = dict(entry, currency={"resourceType": 1, "resourceId": 543},
                            products=[{"cost": 42, "limit": 1, "resetType": 1, "reward": {
                                "resourceType": 1, "resourceId": 171, "count": 1}}])
                value = {"items": {"91": shop}, "missing": []} if ids else {"entries": {"91": entry}}
            else:
                return self.respond(url, limit, timeout)
            calls.append(resource)
            ident = self.saved["identities"]["jp"]
            return source.encoded(value), {"x-haneoka-release-id": ident["releaseId"],
                                           "x-haneoka-source-id": ident["sourceId"]}

        self.repo.fetch = fetch
        bot = self.main_repo()
        bot.load(refresh=True)
        first = resolve_command("/查卡池 71", bot).info.text
        second = resolve_command("/查卡池 72", bot).info.text
        self.assertIn("可抽 · 25%", first)
        self.assertIn("可抽 · 75%", first)
        self.assertIn("42 SP 贴纸", first)
        self.assertEqual(second.count("可抽 · 50%"), 2)
        self.assertNotIn("42 SP 贴纸", second)
        bot.load(refresh=True)
        self.assertEqual(calls, ["gacha", "exchange", "exchange"])

    def test_acquisition_uses_jp_type_for_both_card_catalogs(self):
        documents = self.saved["documents"]
        for resource, kind in (("cards", "event"), ("support-cards", "gift")):
            documents["jp"][resource]["1"]["type"] = kind
            documents["intl"][resource]["1"]["type"] = "permanent"
        _, members, snaps = self.records()
        for collection, expected in ((members, "event"), (snaps, "gift")):
            self.assertEqual(next(c for c in collection if c.id == 1).catalog["acquisition"], expected)

    def test_guest_index_matches_complete_same_release_pagination(self):
        for server in ("jp", "intl"):
            docs = self.saved["documents"][server]
            spec = docs["catalog"]["resources"]["support-cards"]
            total = len(docs["support-cards"]) + 1
            spec.update(count=total, access="api/v1/catalog/support-cards/access.json",
                        entities={"algorithm": "fnv1a32-mod-256", "count": total})

        def respond(url, limit, timeout):
            parts = urlsplit(url)
            query = parse_qs(parts.query)
            if "limit" not in query:
                return self.respond(url, limit, timeout)
            server, resource = parts.path.split("/")[-2:]
            self.assertEqual(resource, "support-cards")
            ident = self.saved["identities"][server]
            self.assertEqual(query["release"], [ident["releaseId"]])
            rows = self.saved["documents"][server][resource]
            second_page = query.get("cursor") == ["page-two"]
            page = dict(total=len(rows)+1, release=ident, nextCursor=None if second_page else "page-two",
                        items=[dict(id=key, value=row) for key, row in rows.items()] if second_page else [])
            if second_page and broken:
                page["items"].pop()
            return source.encoded(page), {"x-haneoka-release-id": ident["releaseId"],
                                         "x-haneoka-source-id": ident["sourceId"]}

        self.fetch.side_effect = respond
        broken = True
        with self.assertRaisesRegex(ValueError, "incomplete Catalog public index"):
            self.repo._collect()
        broken = False
        snapshot = self.repo._collect()
        self.repo._write(snapshot)
        saved = self.repo._read()
        for docs in saved["documents"].values():
            spec = docs["catalog"]["resources"]["support-cards"]
            self.assertEqual(spec["count"], len(docs["support-cards"]))
            self.assertEqual(spec["entities"]["count"], len(docs["support-cards"])+1)

    def test_song_metadata_follows_verified_guest_song_projection(self):
        docs = self.saved["documents"]["jp"]
        resources = docs["catalog"]["resources"]
        songs = docs["songs"]
        total = len(songs) + 1
        resources["song-meta"] = {"count": 2}
        public_id = next(iter(songs))
        docs["song-meta"] = {public_id: {"musicId": int(public_id)}, "970000": {"musicId": 970000}}

        def respond(url, limit, timeout):
            query = parse_qs(urlsplit(url).query)
            if "limit" not in query:
                return self.respond(url, limit, timeout)
            ident = self.saved["identities"]["jp"]
            self.assertEqual(query["release"], [ident["releaseId"]])
            page = dict(total=total, release=ident, nextCursor=None,
                        items=[dict(id=key, value=row) for key, row in songs.items()])
            return source.encoded(page), {"x-haneoka-release-id": ident["releaseId"],
                                          "x-haneoka-source-id": ident["sourceId"]}

        self.fetch.side_effect = respond
        with self.assertRaisesRegex(ValueError, "Incomplete song metadata"):
            self.repo._collect()
        resources["songs"].update(count=total, access="api/v1/catalog/songs/access.json",
                                  entities={"algorithm": "fnv1a32-mod-256", "count": total})
        candidate = self.repo._collect()
        self.repo._write(candidate)
        saved = self.repo._read()["documents"]["jp"]
        self.assertEqual(saved["song-meta"], {public_id: docs["song-meta"][public_id]})
        self.assertEqual(saved["catalog"]["resources"]["song-meta"]["count"], 1)
        docs["song-meta"]["970001"] = {"musicId": 970001}
        resources["song-meta"]["count"] = 3
        with self.assertRaisesRegex(ValueError, "Incomplete song metadata"):
            self.repo._collect()

    def test_event_details_use_release_pinned_small_batches(self):
        rows = self.saved["documents"]["jp"]["events"] = {
            str(i): {"id": str(i), "kind": "game-event"}
            for i in range(1, source.EVENT_BATCH_SIZE + 2)
        }
        rows["99"] = {"id": "99", "kind": "campaign"}
        expected = {key: row for key, row in rows.items() if key != "99"}
        observed = []

        def respond(url, limit, timeout):
            raw, headers = self.respond(url, limit, timeout)
            parts = urlsplit(url)
            ids = parse_qs(parts.query).get("id")
            if parts.path.endswith("/events") and ids:
                observed.append(ids)
                if missing:
                    data = json.loads(raw)
                    data["missing"] = [ids[0]]
                    return source.encoded(data), headers
            return raw, headers

        self.repo.fetch = respond
        missing = False
        snapshot = self.repo._collect()
        self.assertEqual(snapshot["documents"]["jp"]["events"], expected)
        self.assertEqual([len(ids) for ids in observed], [source.EVENT_BATCH_SIZE, 1])
        missing = True
        with self.assertRaisesRegex(ValueError, "incomplete Catalog batch"):
            self.repo._collect()

    def test_download_budget_counts_all_decoded_responses_at_exact_boundary(self):
        sizes = []

        def measured(url, limit, timeout):
            raw, headers = self.respond(url, limit, timeout)
            sizes.append(len(raw))
            return raw, headers

        self.repo.fetch = measured
        candidate = self.repo._collect()
        total = sum(sizes)
        with patch.object(source, "MAX_DOWNLOAD_BYTES", total):
            self.assertEqual(self.repo._collect(), candidate)
        with patch.object(source, "MAX_DOWNLOAD_BYTES", total - 1):
            with self.assertRaisesRegex(ValueError, "Catalog download budget"):
                self.repo._collect()

    def test_download_budget_does_not_expand_persisted_cache_limit(self):
        candidate = self.repo._collect()
        self.repo._write(candidate)
        original = self.path.read_bytes()
        with patch.object(source, "MAX_BYTES", len(original) - 1):
            with self.assertRaisesRegex(ValueError, "Catalog cache size limit"):
                self.repo._write(candidate)
            with self.assertRaisesRegex(ValueError, "Catalog cache size limit"):
                self.repo._read()
        self.assertEqual(self.path.read_bytes(), original)

    def test_automatic_summary_refreshes_same_id_and_survives_restart(self):
        from ournotes_bot.rendering.catalog_layout import summaries
        bot, candidate = self.status_sequence()
        for version, value in enumerate((12300, 17600), 1):
            for server in ('jp', 'intl'):
                skill = candidate['documents'][server]['cards']['51']['resolvedSkills']['live']
                skill['description'] = [f'新版机制{version}：{{effects[0].value/100}}%', '', '',
                    f'新机制{version}：得分提升{{effects[0].value/100}}%，仅LIFE≥700时，最多2次']
                for effect in skill['effects']:
                    effect['effectValue'] = value
                    effect['raw']['_effectValue'] = value
            with patch.object(self.repo, '_collect', return_value=copy.deepcopy(candidate)):
                bot.refresh()
            card = next(c for c in bot.cards if c.id == 51)
            i = next(i for i,s in enumerate(card.skills) if s.kind == 'liveSkill')
            brief = card.catalog['compact_skills'][i]
            self.assertTrue(brief['automatic'])
            self.assertEqual(brief['levels']['5'], f'新机制{version}：得分+{value/100:g}%，仅LIFE≥700时，最多2次')
            self.assertIn(brief['levels']['5'], [s[2] for s in summaries(card)])
        with patch.object(self.repo, '_collect', side_effect=OSError('offline')):
            bot.refresh()
        self.assertEqual(bot.cache_state, 'stale')
        restarted = source.CatalogRepository(self.path, clock=lambda: self.now)
        records, _ = restarted.load()
        card = next(c for c in records[1] if c.id == 51)
        self.assertEqual(card.catalog['compact_skills'][i], brief)

    def test_automatic_summary_does_not_hide_unknown_parameters(self):
        for server in ('jp', 'intl'):
            skill = self.saved['documents'][server]['cards']['51']['resolvedSkills']['live']
            skill['description'] = ['新机制{unknown.parameter}']
        card = next(c for c in self.records()[1] if c.id == 51)
        i = next(i for i,s in enumerate(card.skills) if s.kind == 'liveSkill')
        self.assertIsNone(card.catalog['compact_skills'][i])
        self.assertFalse(card.catalog['compact_summary_complete'])
        self.assertIn('参数未确认', card.skills[i].description)

    def test_new_card_and_skill_ids_generate_without_registered_fingerprint(self):
        for server in ('jp', 'intl'):
            docs = self.saved['documents'][server]
            card = copy.deepcopy(docs['cards']['51'])
            card['cardId'] = card['raw']['_id'] = 999
            card['raw']['_liveSkillID'] = 999
            skill = card['resolvedSkills']['live']
            skill['id'] = 999
            skill['description'] = ['新机制：{effects[0].value/100}%']
            for effect in skill['effects']:
                effect['raw']['_liveSkillID'] = 999
            docs['cards']['999'] = card
            docs['catalog']['resources']['cards']['count'] += 1
        card = next(c for c in self.records()[1] if c.id == 999)
        i = next(i for i,s in enumerate(card.skills) if s.kind == 'liveSkill')
        self.assertTrue(card.catalog['compact_skills'][i]['automatic'])
        self.assertEqual(card.catalog['compact_skills'][i]['levels']['5'], card.skills[i].description)
        self.assertTrue(card.catalog['compact_summary_complete'])

    def main_repo(self):
        repo = SongRepository("", self.path.with_name("old.json"), data_source="haneoka")
        repo._catalog_repository = self.repo
        return repo

    def test_calendar_unions_ranges_and_ambiguous_numbers(self):
        from datetime import date
        from ournotes_bot.domain.query_dates import extract_dates

        today = date(2026, 12, 17)

        def check(text, start, end, remaining=""):
            with self.subTest(text=text):
                rest, dates = extract_dates(text, today)
                self.assertEqual(rest, remaining)
                self.assertEqual(dates.ranges, ((start, end),))

        nov, last = date(2026, 11, 1), date(2026, 11, 30)
        day = date(2026, 11, 29)
        for text in ("上个月", "11月", "26年11月", "2026-11", "２０２６／１１", "202611"):
            check(text, nov, last)
        for text in ("11.29", "11/29", "11月29号", "20261129", "2026年11月29日",
                     "2026.11.29", "2026/11/29", "2026-11-29"):
            check(text, day, day)
        for text in ("11月1日至15日", "11月1-15日", "11.1~11.15"):
            check(text, nov, date(2026, 11, 15))
        for text in ("10~12月", "10月-12月", "10月至12月", "Q4", "2026年第四季度"):
            check(text, date(2026, 10, 1), date(2026, 12, 31))
        check("本周", date(2026, 12, 14), date(2026, 12, 20))
        check("爱音11月", nov, last, "爱音")
        check("MyGO今年", date(2026, 1, 1), date(2026, 12, 31), "MyGO")
        check("去年下半年", date(2025, 7, 1), date(2025, 12, 31))
        check("11月至2月", nov, date(2027, 2, 28))
        check("2027年12月31日到2月29日", date(2027, 12, 31), date(2028, 2, 29))
        check("11月以前", None, date(2026, 10, 31))
        check("11月之后", date(2026, 12, 1), None)
        check("截至11月", None, last)
        check("11月起", nov, None)
        rest, dates = extract_dates('"13月  11月" １０月、12月 和 10月', today)
        self.assertEqual(rest, '"13月  11月"')
        self.assertEqual(len(dates.ranges), 2)
        self.assertFalse(dates.contains(nov))
        self.assertFalse(dates.overlaps(nov, last))
        self.assertTrue(dates.overlaps(last, today))
        for text in ("#100091", "id7", "EX25.7", "11-15名", "5/6.5/8/5/5", "202611", "“13月”"):
            self.assertEqual(extract_dates(text, today, reserved_ids={202611}), (text, None))
        for text in ("13月", "20260229", "2月30日", "11月12日至1日", "2026年12月到2026年1月", "近3个月"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                extract_dates(text, today)

    def test_calendar_direct_commands_preserve_art_id_scope_and_local_days(self):
        from ournotes_bot.commands import resolve_command
        from ournotes_bot.rendering.card_rows import rows

        bot = self.main_repo()
        self.repo.saved = copy.deepcopy(self.saved)
        bot.load()

        def query(text):
            return resolve_command("/" + text, bot)

        self.assertEqual(query("查曲 13月").status, "invalid_arguments")
        self.assertNotEqual(query('查曲 "13月"').status, "invalid_arguments")
        for head in ("曲", "譜面"):
            quoted = query(f"{head} 「13月」 20260924 jp")
            self.assertNotEqual(quoted.status, "invalid_arguments")
            self.assertEqual(quoted.status, query(f'{head} "13月" 20260924 jp').status)
        self.assertEqual(query("查曲 100091 20260924").songs[0].id, 100091)
        self.assertEqual(len(query("查曲MyGO2026年9月").songs), 1)
        self.assertEqual(len(query("查谱面 20260924 HARD 6.5").songs), 2)
        self.assertEqual(query("查谱面 10.5 EX 20260924").query_spec.chart_coverage, (10.5,) * 5)
        for head in ("查卡面", "查留影卡面", "查支援卡面", "查SNAP卡面"):
            self.assertEqual(query(f"{head} 2026年9月").status, "invalid_arguments")
            self.assertEqual(query(f"{head} 1 20260924").status, "success")
            self.assertEqual(query(f"{head} 1 202610").status, "empty")
            self.assertEqual(query(f"{head} 1 20260924 英服").status, "success")
            self.assertEqual(query(f"{head} 20260924 英服").status, "invalid_arguments")
        for head in ("查支援卡", "查SNAP", "查角色卡", "查曲", "查谱", "查谱面", "曲", "譜面",
                     "song", "songs", "chart", "card", "カード", "support", "サポート"):
            with self.subTest(head=head):
                expected = query(f"{head} 英服 20260924")
                self.assertEqual(expected.status, "success")
                for alias in (f"{head} 20260924 英服", f"{head}20260924 英服"):
                    actual = query(alias)
                    self.assertEqual(actual, expected)
                self.assertEqual(query(f"{head} 英服 20260924 日服").status, "invalid_arguments")
        self.assertEqual(query("查卡 20261003 英服 64").cards[0].id, 64)
        self.assertEqual(query("查卡 日服 20261003 64").status, "empty")
        for head in ("查卡", "查留影卡"):
            self.assertEqual({c.id for c in query(f"{head} 1/26 20260924").catalog.cards}, {1, 26})
            self.assertEqual(query(f"{head} 日期= 1/26").status, "empty")
            self.assertEqual(query(f"{head} 1/26 至 9/24"), query(f"{head} 1月26日至9月24日"))
        self.assertEqual(query("查卡 1/26 202610").status, "empty")
        self.assertEqual([c.id for c in query("查留影卡 基础延时2.5 202609").support_cards], [62, 51])
        self.assertEqual(query("查留影卡 延长3.5 202609").status, "empty")
        for term in ('9.2', '９．２', 'EX 9.2', '9.2 EX', 'lv 9.2', '9.2以上', '等级25.5', '25.5及以上',
                     'EX 25.0', '9.2 20260924', 'EX 9.24级', '等级=9.2', '25.5级及以上', 'lv25.5级及以下'):
            with self.subTest(term=term):
                result = query('查曲 ' + term)
                self.assertEqual((result.status, result.hint), ('invalid_arguments', '仅支持整数等级查询。'))
        self.assertEqual(query('song9.2 jp').hint, '仅支持整数等级查询。')
        for term in ('9/24', '日期=9.24', '日期= 9.24', '日期 = 9.24', '时间 =9.24', '時間： 9.24'):
            with self.subTest(date=term):
                self.assertEqual(query('查曲 ' + term).date_label, query('查曲 9月24日').date_label)
        for term in ('日期= 9.24', '日期 = 9.24', '时间： 9.24'):
            with self.subTest(chart_date=term):
                self.assertEqual(query('查谱面 EX 6.5 ' + term), query('查谱面 EX 6.5 9月24日'))
        for head in ('查曲', '查谱面', '查卡', '查留影卡'):
            with self.subTest(head=head):
                self.assertEqual(query(head + ' 日期 = 20260924'), query(head + ' 20260924'))
        self.assertEqual(query('查曲 2026.9.24').date_label, query('查曲 20260924').date_label)
        self.assertEqual(query("查卡 20261004 64").cards[0].id, 64)
        self.assertEqual(query("查卡 日服 2026年9月 英服").status, "invalid_arguments")
        self.assertEqual(len(query("查留影卡20260924").support_cards), 5)
        result = query("查卡 202609 202610")
        days = result.catalog.release_days
        self.assertEqual(result.cards[0].id, 64)
        order = [days[c.id] for row in rows(result.cards, release_days=days) for c in row.cards]
        self.assertEqual(order, sorted(order, reverse=True))
        self.assertEqual(len(order), 7)

    def test_calendar_early_track_and_separate_difficulty_only_from_matching_region(self):
        from datetime import date
        from ournotes_bot.sources.haneoka.catalog_dates import release_days

        bot = self.main_repo()
        self.repo.saved = copy.deepcopy(self.saved)
        bot.load()
        view = copy.deepcopy(bot.capture_catalog())
        jp = view.source_snapshot["documents"]["jp"]
        song = jp["songs"]["100014"]
        start, end, normal, later = 1795932000000, 1796709599000, 1796796000000, 1797573600000
        song.update(publishedAt=[normal], eventPublishedAt=start, challengeEvents=[dict(id=300, startAt=start)])
        jp["events"] = {"300": dict(id=300, kind="game-event", eventType=1, title=["Example"],
                                    musicId=100014, startAt=[start], endAt=[end])}

        def day(level=""):
            return release_days(view, "songs", view.songs, REGIONS["jp"], level).get(100014)

        self.assertEqual(day(), date(2026, 11, 29))
        song["difficulty"][0]["publishedAt"] = [later]
        self.assertEqual(day("easy"), date(2026, 12, 18))
        self.assertEqual(day("expert"), date(2026, 11, 29))
        song["difficulty"][0]["publishedAt"] = [None]
        self.assertIsNone(day("easy"))
        song["challengeEvents"][0]["startAt"] += 1
        self.assertEqual(day(), date(2026, 12, 9))
        jp["cards"]["64"]["releasedAt"] = [1767193200000]
        self.assertNotIn(64, release_days(view, "cards", view.cards, REGIONS["jp"]))
        # The only remaining release at 15:00 UTC is still October 3 in UTC+8.
        self.assertEqual(release_days(view, "cards", view.cards, None)[64], date(2026, 10, 3))

    def test_status_counts_explicit_unknowns_and_reports_latest_additions(self):
        bot = self.main_repo()
        self.repo.saved = copy.deepcopy(self.saved)
        bot.load()
        initial = handle_command('/数据状态', bot)
        self.assertIn('最近新增：暂无可比的上次主资料快照', initial)
        self.assertIn('可统计的未确认项：', initial)
        previous = copy.deepcopy(self.saved)
        candidate = copy.deepcopy(self.saved)
        candidate['fetched_at'] = 1100
        candidate['documents']['jp']['characters']['999'] = {'characterId': 999}
        summary = source.added_since(previous, candidate)
        self.assertEqual(summary['ids']['characters'], [999])
        candidate['change_summary'] = summary
        self.assertEqual(source.added_since(candidate, candidate), summary)
        self.repo.saved['change_summary'] = summary
        # Model a cache reload, rather than mutating an already published snapshot.
        reloaded_source = source.CatalogRepository(self.path, clock=lambda: self.now)
        reloaded_source.saved = copy.deepcopy(self.repo.saved)
        bot._catalog_repository = reloaded_source
        bot.load()
        reply = handle_command('/数据状态', bot)
        self.assertIn('最近记录新增（1970-01-01 08:18 UTC+08:00）', reply)
        self.assertIn('人物 1：999', reply)

    def test_first_comparison_without_new_ids_is_not_claimed_as_first_load(self):
        previous = copy.deepcopy(self.saved)
        current = copy.deepcopy(self.saved)
        self.assertIsNone(source.added_since(None, current))
        summary = source.added_since(previous, current)
        self.assertTrue(all(not ids for ids in summary['ids'].values()))
        self.assertEqual(source.added_since({**previous, 'change_summary': summary}, current), summary)

    def test_status_unknown_counts_follow_explicit_fields(self):
        bot = self.main_repo()
        self.repo.saved = copy.deepcopy(self.saved)
        bot.load()
        view = bot.capture_catalog()
        song = view.songs[0]
        card = view.cards[0]
        support = view.support_cards[0]
        known = replace(view,
                        songs=[replace(song, charts=(replace(song.charts[0], notes=0), *song.charts[1:])),
                               *view.songs[1:]],
                        cards=[replace(card, catalog={**card.catalog, 'skill_index_complete': True,
                                                      'compact_summary_complete': True,
                                                      'member_summary_complete': True, 'tags_complete': True}),
                               *view.cards[1:]],
                        support_cards=[replace(support, catalog={**support.catalog, 'skill_index_complete': True}),
                                       *view.support_cards[1:]])
        before = _catalog_unknowns(known)
        changed = replace(known,
                          songs=[replace(known.songs[0], charts=(replace(known.songs[0].charts[0], notes=None),
                                                                *known.songs[0].charts[1:])), *known.songs[1:]],
                          cards=[replace(known.cards[0], catalog={**known.cards[0].catalog,
                                                                  'skill_index_complete': False,
                                                                  'member_summary_complete': False,
                                                                  'compact_summary_complete': False,
                                                                  'tags_complete': False}), *known.cards[1:]],
                          support_cards=[replace(known.support_cards[0], catalog={**known.support_cards[0].catalog,
                                                                                   'skill_index_complete': False}),
                                         *known.support_cards[1:]])
        after = _catalog_unknowns(changed)
        for key in ('notes', 'member_skills', 'member_summaries', 'member_tags', 'support_skills'):
            self.assertEqual(after[key], before[key] + 1, key)
        legacy = {k: v for k, v in changed.cards[0].catalog.items() if k != 'compact_summary_complete'}
        self.assertEqual(_catalog_unknowns(replace(changed, cards=[replace(changed.cards[0], catalog=legacy),
                                                                 *changed.cards[1:]])), after)

    def test_addition_survives_cache_reload_and_failed_refresh(self):
        # Windows sandbox Temp can deny os.replace; use the writable checkout.
        self.path = Path.cwd() / 'runtime' / f'status-{uuid.uuid4().hex}.json'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: self.path.unlink(missing_ok=True))
        self.repo = source.CatalogRepository(self.path, clock=lambda: self.now)
        bot = self.main_repo()
        self.repo.saved = copy.deepcopy(self.saved)
        bot.load()
        candidate = copy.deepcopy(self.saved)
        self.now = candidate['fetched_at'] + 100
        candidate['fetched_at'] = self.now
        people = candidate['documents']['jp']['characters']
        added = copy.deepcopy(next(iter(people.values())))
        added['characterId'] = 999
        added['characterName'] = ['追加人物']
        people['999'] = added
        candidate['documents']['jp']['catalog']['resources']['characters']['count'] = len(people)
        with patch.object(self.repo, '_collect', return_value=candidate):
            bot.refresh()
        self.assertEqual(bot.cache_state, 'fresh')
        self.assertIn('人物 1：999 追加人物', handle_command('/数据状态', bot))
        with patch.object(self.repo, '_collect', side_effect=OSError('offline')):
            bot.refresh()
        self.assertEqual(bot.cache_state, 'stale')
        self.assertIn('人物 1：999 追加人物', handle_command('/数据状态', bot))
        unsaved = copy.deepcopy(candidate)
        self.now += 100
        unsaved['fetched_at'] = self.now
        another = copy.deepcopy(added)
        another['characterId'] = 1000
        another['characterName'] = ['未保存人物']
        unsaved['documents']['jp']['characters']['1000'] = another
        unsaved['documents']['jp']['catalog']['resources']['characters']['count'] += 1
        with patch.object(self.repo, '_collect', return_value=unsaved), \
             patch.object(self.repo, '_write', side_effect=OSError('disk full')):
            bot.refresh()
        self.assertEqual(bot.cache_state, 'unsaved')
        self.assertIn('已取得但尚未保存的新增', handle_command('/数据状态', bot))
        reloaded = self.main_repo()
        reloaded._catalog_repository = source.CatalogRepository(self.path, clock=lambda: self.now)
        reloaded.load()
        self.assertIn('人物 1：999 追加人物', handle_command('/数据状态', reloaded))
        self.assertNotIn('1000 未保存人物', handle_command('/数据状态', reloaded))

    def status_sequence(self):
        self.path = Path.cwd() / 'runtime' / f'status-{uuid.uuid4().hex}.json'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: self.path.unlink(missing_ok=True))
        self.repo = source.CatalogRepository(self.path, clock=lambda: self.now)
        self.repo._write(self.saved)
        bot = self.main_repo()
        bot.load()
        candidate = copy.deepcopy(self.saved)
        self.now += 100
        candidate['fetched_at'] = self.now
        people = candidate['documents']['jp']['characters']
        person = copy.deepcopy(next(iter(people.values())))
        person.update(characterId=999, characterName=['连续刷新测试人物'])
        people['999'] = person
        candidate['documents']['jp']['catalog']['resources']['characters']['count'] = len(people)
        return bot, candidate

    def test_saved_additions_stay_saved_after_identical_refresh_save_failure(self):
        bot, candidate = self.status_sequence()
        with patch.object(self.repo, '_collect', return_value=candidate):
            bot.refresh()
        successful = bot.last_successful_sync_at
        summary = bot.metadata['change_summary']
        repeated = copy.deepcopy(candidate)
        self.now += 100
        repeated['fetched_at'] = self.now
        with patch.object(self.repo, '_collect', return_value=repeated), \
             patch.object(self.repo, '_write', side_effect=OSError('disk full')):
            bot.refresh()
        self.assertEqual(bot.cache_state, 'unsaved')
        self.assertEqual(bot.metadata['change_summary'], summary)
        self.assertTrue(bot.metadata['change_summary_saved'])
        self.assertNotIn('尚未保存的新增', handle_command('/数据状态', bot))
        self.assertEqual(bot.last_successful_sync_at, successful)
        with patch.object(self.repo, '_collect', side_effect=OSError('offline')):
            bot.refresh()
        self.assertTrue(bot.metadata['change_summary_saved'])
        self.assertEqual(bot.last_successful_sync_at, successful)

    def test_unsaved_additions_remain_pending_after_network_failure_and_recover(self):
        bot, candidate = self.status_sequence()
        successful = bot.last_successful_sync_at
        with patch.object(self.repo, '_collect', return_value=candidate), \
             patch.object(self.repo, '_write', side_effect=OSError('disk full')):
            bot.refresh()
        for operation in ('refresh', 'load'):
            with patch.object(self.repo, '_collect', side_effect=OSError('offline')):
                getattr(bot, operation)()
            self.assertFalse(bot.metadata['change_summary_saved'])
            self.assertIn('已取得但尚未保存的新增', handle_command('/数据状态', bot))
            self.assertEqual(bot.last_successful_sync_at, successful)
        restarted = self.main_repo()
        restarted._catalog_repository = source.CatalogRepository(self.path, clock=lambda: self.now)
        restarted.load()
        self.assertIsNone(restarted.metadata['change_summary'])
        self.assertEqual(restarted.last_successful_sync_at, successful)
        with patch.object(self.repo, '_collect', return_value=candidate):
            bot.refresh()
        self.assertTrue(bot.metadata['change_summary_saved'])
        self.assertNotIn('尚未保存的新增', handle_command('/数据状态', bot))
        self.assertNotEqual(bot.last_successful_sync_at, successful)

    def test_independent_reference_text_values_units_and_floor(self):
        songs, cards, supports = self.records()
        self.assertEqual(len(songs), 2)
        self.assertEqual(next(s for s in songs if s.id == 100091).band, "CRYCHIC")
        self.assertTrue(all(s.traits.color for s in songs))
        for name, rows in (("member", cards), ("support", supports)):
            for card in rows:
                expected = self.expected[name][str(card.id)]
                self.assertEqual([card.performance, card.technic, card.visual], expected["stats"])
                self.assertEqual(card.catalog["stats_level1"], expected["level1"])
                self.assertTrue(card.catalog["detail_loaded"])
                self.assertEqual(len(card.skills), len(expected["skills"]))
                for skill, old in zip(card.skills, expected["skills"]):
                    self.assertEqual(skill.kind, old["kind"])
                    for locale in ("ja", "zh"):
                        self.assertEqual(skill.localized["description"][locale], old[locale])
        self.assertEqual(cards[0].catalog["member_summary"][1], ("得分 +70%", "5秒 · 无额外条件"))
        snap = next(c for c in supports if c.id == 61)
        self.assertEqual(snap.catalog["skill_slots"]["gekisouSupportSkill"], [0, 0])
        self.assertEqual(snap.catalog["categories"]["gekisou"], ["not_applicable"])
        self.assertEqual(len(snap.characters), 5)

    def test_detail_ids_preserve_skill_kinds_and_ex_slot_order(self):
        from ournotes_bot.domain.skill_facts import skill_ids
        from ournotes_bot.rendering.support_detail_html import build_support_detail

        _, cards, snaps = self.records()
        member = next(c for c in cards if c.id == 62)
        self.assertEqual(skill_ids(member), (54, 3, 3))
        for title in ("队长技能 ID 54", "LIVE技能 ID 3", "击奏技能 ID 3"):
            self.assertIn(title, detail_text(member))

        snap = next(c for c in snaps if c.id == 61)
        evidence = snap.catalog["skill_evidence"]
        # The reduced fixture stores only the last skill level and the first rank.
        levels = [[{"zh": s.description.replace(value, str(n))} for n in range(1, 5)]
                  + [{"zh": s.description}] for s, value in zip(snap.skills, ("3.00", "550"))]
        limits = [dict(snap.catalog["level_limits"][0], _rank=i) for i in range(1, 6)]
        snap = replace(snap, catalog={**snap.catalog, "acquisition": "gift", "skill_levels": levels,
                                      "level_limits": limits})
        for locale in ("zh", "ja", "en"):
            sheet = build_support_detail(snap, lambda _: b"art", locale)
            self.assertEqual([s["skillId"] for s in sheet.model["skills"]], [71, 73])
        text = detail_text(snap)
        self.assertIn("留影卡详情 · ID 61", text)
        self.assertIn("LIVE支援 ID 71 · 演出技能延长", text)
        self.assertIn("LIVE支援 ID 73 · LIFE回复", text)
        partial = replace(snap, catalog={**snap.catalog, "skill_evidence": evidence[1:]})
        self.assertEqual(skill_ids(partial), (None, None))
        self.assertNotIn("LIVE支援 ID", detail_text(partial))

    def test_skill_table_commands_and_text_fallback_keep_visible_ids(self):
        from ournotes_bot.application import replies
        from ournotes_bot.commands import resolve_command

        bot = self.main_repo()
        bot.load(refresh=True)
        for q in ("/查卡 id51", "/查留影卡 技能id1", "/查卡面 id", "/查留影卡面 id"):
            self.assertIsNone(resolve_command(q, bot).skill_table)
        for q, title, cards in (("/查卡 ＩＤ", "成员卡技能 ID 表", bot.cards),
                                ("/查SNAP Id", "留影卡技能 ID 表", bot.support_cards)):
            table = resolve_command(q, bot).skill_table
            self.assertEqual(table.title, title)
            expected = {(e["kind"], e["id"]) for c in cards for e in c.catalog["skill_evidence"]}
            self.assertCountEqual(((s.kind, n) for s in table.sections for col in s.columns
                                   for row in col for n in row.ids), expected)
            with patch.object(replies.html_sheet, "enabled", return_value=True), \
                 patch.object(replies, "_art_bytes", return_value=None), \
                 patch("ournotes_bot.sources.haneoka.game_assets.asset_bytes", return_value=None), \
                 patch.object(replies, "_capture", side_effect=[b"image", ValueError("offline")]) as capture:
                image = replies.prepare_reply(q, bot, None)
                self.assertEqual(image.image, b"image")
                self.assertIsNone(image.context)
                model = capture.call_args.args[0].model
                self.assertEqual(model["view"], "skill-table")
                self.assertEqual(model["title"], title)
                self.assertCountEqual(((s["kind"], n) for s in model["sections"] for col in s["columns"]
                                       for row in col["rows"] for n in row["ids"]), expected)
                failed = replies.prepare_reply(q, bot, None)
                self.assertIsNone(failed.image)
                self.assertTrue(failed.complete_text)
                self.assertEqual(image.text, failed.text)
                self.assertEqual(failed.text, table.text())

    def test_skill_table_merges_only_equal_readings_across_visible_editions(self):
        from ournotes_bot.query.skill_table import skill_table
        from ournotes_bot.rendering.skill_table import build_sheet

        bot = self.main_repo()
        bot.load(refresh=True)
        catalog = bot.capture_catalog()
        card = next(c for c in catalog.cards if c.id == 1)
        index = next(i for i, s in enumerate(card.skills) if s.kind == "liveSkill")
        skill = card.skills[index]
        entry = card.catalog["skill_evidence"][index]
        icon = card.catalog["skill_icons"][index]

        def example(server, ident, maximum):
            fact = replace(entry["fact"], id=ident, maximum=maximum) if maximum else None
            return replace(card, skills=(skill,), catalog={
                "server": server, "skill_icons": [icon.replace("/jp/", f"/{server}/")],
                "skill_evidence": [dict(entry, id=ident, fact=fact)],
            })

        cards = [example("intl", 1, None), example("jp", 1, 70), example("intl", 2, 70),
                 example("intl", 3, 90), example("intl", 3, None)]
        for order in (cards, cards[::-1]):
            table = skill_table(replace(catalog, cards=order), support=False, locale="zh")
            rows = table.sections[0].columns[0]
            self.assertEqual([(r.ids, r.value) for r in rows], [((1, 2), "70%"), ((3,), "90%")])
            loader = Mock(return_value=None)
            build_sheet(table, "zh", load=loader)
            loader.assert_called_once_with(icon, (54, 54))

    def install_parameterized_leader(self, card_key, sample_key):
        sample = json.loads((FIXTURE.parent / "haneoka_leader_parameters.json").read_text(encoding="utf8"))
        jp = self.saved["documents"]["jp"]
        skill = sample["leaders"][sample_key]
        skill["skillName"] = ["合成测试队长技能"]
        card = jp["cards"][card_key]
        card["resolvedSkills"]["leader"] = skill
        card["raw"]["_leaderSkillID"] = card["leaderSkillId"] = skill["id"]
        targets = {r["raw"]["_id"]: r for r in jp["skill-reference"]["targets"]}
        targets.update({r["raw"]["_id"]: r for r in sample["targets"]})
        jp["skill-reference"]["targets"] = list(targets.values())
        jp["bands"].update(sample["bands"])
        jp["catalog"]["resources"]["bands"]["count"] = len(jp["bands"])
        return skill

    def test_data_refresh_automatically_rebuilds_summaries_in_the_same_snapshot(self):
        bot = self.main_repo()
        bot.load(refresh=True)
        previous = bot.cards[0]
        skill = self.install_parameterized_leader(str(previous.id), "65")
        self.now += 1800
        bot.refresh()
        current = next(c for c in bot.cards if c.id == previous.id)
        self.assertEqual(current.catalog["member_summary"][0],
                         ("表现值提升", "红色成员 +102%\nmillsage成员 +48%"))
        self.assertNotEqual(previous.catalog["member_summary"][0], current.catalog["member_summary"][0])
        skill["effects"][0]["effectValue"] = skill["effects"][0]["raw"]["_effectValue"] = 11000
        self.now += 1800
        bot.refresh()
        current = next(c for c in bot.cards if c.id == previous.id)
        self.assertIn("红色成员 +110%", current.catalog["member_summary"][0][1])
        self.assertEqual(current.catalog["release"], bot.metadata["data_version"])

    def test_startup_rebuilds_new_summary_from_raw_cache_without_network(self):
        key = next(iter(self.saved["documents"]["jp"]["cards"]))
        self.install_parameterized_leader(key, "66")
        self.repo.load(refresh=True)
        fresh = source.CatalogRepository(self.path, fetch=Mock(side_effect=AssertionError("no download")), clock=lambda: self.now)
        bot = self.main_repo()
        bot._catalog_repository = fresh
        bot.load()
        current = next(c for c in bot.cards if c.id == int(key))
        self.assertEqual(current.catalog["member_summary"][0],
                         ("技巧值提升", "millsage成员 +132%\nCOMBO激奏成员 +18%"))

    def test_failed_refresh_keeps_last_verified_summary_and_marks_stale(self):
        key = next(iter(self.saved["documents"]["jp"]["cards"]))
        self.install_parameterized_leader(key, "65")
        bot = self.main_repo()
        bot.load(refresh=True)
        before = next(c for c in bot.cards if c.id == int(key)).catalog["member_summary"]
        old_cache = self.path.read_bytes()
        self.now += 1800
        self.fetch.side_effect = OSError("offline")
        bot.refresh()
        current = next(c for c in bot.cards if c.id == int(key))
        self.assertEqual(current.catalog["member_summary"], before)
        self.assertTrue(current.catalog["detail_stale"])
        self.assertEqual(self.path.read_bytes(), old_cache)

    def test_fresh_stale_and_unsaved_cache_never_overwrite_old_source(self):
        old = self.path.with_name("old.json")
        old.write_bytes(b"old source cache")
        self.repo.load()
        raw = self.path.read_bytes()
        self.assertEqual(self.repo.state, "fresh")
        self.fetch.side_effect = OSError("offline")
        self.repo.load()
        self.assertEqual(self.repo.state, "cached")
        self.now += 21601
        records, metadata = self.repo.load()
        self.assertEqual(self.repo.state, "stale")
        self.assertTrue(records[0][0].traits.stale)
        self.assertTrue(records[1][0].catalog["detail_stale"])
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(old.read_bytes(), b"old source cache")
        self.fetch.side_effect = self.respond
        self.saved["identities"]["jp"]["releaseId"] = "r-" + "a" * 20
        with patch.object(source.os, "replace", side_effect=PermissionError("read only")):
            records, metadata = self.repo.load(True)
        self.assertEqual(self.repo.state, "unsaved")
        self.assertEqual(metadata["data_version"], "r-" + "a" * 20)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
        self.repo.load()
        self.assertEqual(self.repo.state, "unsaved")

    def test_failed_new_release_retains_whole_previous_snapshot(self):
        before, meta = self.repo.load()
        self.saved["identities"]["jp"]["releaseId"] = "r-" + "b" * 20
        self.saved["documents"]["intl"]["catalog"]["sourceId"] = "wrong"
        after, later = self.repo.load(True)
        self.assertEqual(self.repo.state, "stale")
        self.assertEqual(meta, later)
        self.assertEqual(before[1][0].title, after[1][0].title)
        self.assertEqual(after[1][0].catalog["release"], meta["data_version"])

    def test_restart_validates_cache_without_network(self):
        expected, meta = self.repo.load()
        fetch = Mock(side_effect=AssertionError("fresh disk cache must be offline"))
        repo = source.CatalogRepository(self.path, fetch=fetch, clock=lambda: self.now + 1)
        records, metadata = repo.load()
        self.assertEqual(records, expected)
        self.assertEqual(metadata, meta)
        self.assertEqual(repo.state, "cached")
        fetch.assert_not_called()

    def test_more_than_one_batch_is_complete_and_bounded(self):
        for server in ("jp", "intl"):
            docs = self.saved["documents"][server]
            rows = docs["songs"]
            for key in range(200000, 200101):
                rows[str(key)] = {**rows["100014"], "musicId": key}
            docs["catalog"]["resources"]["songs"]["count"] = len(rows)
        records, _ = self.repo.load()
        self.assertEqual(len(records[0]), 103)
        batches = [url for url in self.calls if "/songs?" in url and "&id=" in url]
        self.assertEqual(sorted(len(parse_qs(urlsplit(url).query)["id"]) for url in batches), [3,3,100,100])

    def test_missing_lv5_growth_and_character_links_remain_unknown(self):
        jp = self.saved["documents"]["jp"]
        del jp["characters"]["1"]
        jp["catalog"]["resources"]["characters"]["count"] -= 1
        jp["progression"]["memberCardLevels"] = []
        jp["cards"]["1"]["resolvedSkills"]["live"]["effects"] = []
        card = self.records()[1][0]
        self.assertFalse(card.catalog["character_links_complete"])
        self.assertFalse(card.catalog["skill_index_complete"])
        self.assertIsNone(card.catalog["stats_level1"])
        self.assertIn("参数未确认", card.skills[1].description)

    def test_bad_headers_counts_batches_and_json_fail_closed(self):
        original = self.respond
        for kind in ("headers", "count", "batch", "duplicate", "nan", "oversized"):
            def bad(url, limit, timeout):
                raw, headers = original(url, limit, timeout)
                if kind == "headers": headers["x-haneoka-release-id"] = "wrong"
                if kind == "count" and "/catalog?" in url:
                    value = json.loads(raw); value["resources"]["songs"]["count"] += 1; raw = source.encoded(value)
                if kind == "batch" and "&id=" in url: raw = b'{"items":{},"missing":[]}'
                if kind == "duplicate": raw = b'{"a":1,"a":2}'
                if kind == "nan": raw = b'{"a":NaN}'
                if kind == "oversized": raw = b" " * 8_000_001
                return raw, headers
            with self.subTest(kind=kind):
                self.fetch.side_effect = bad
                with self.assertRaises(DataError): self.repo.load(True)
                self.assertFalse(self.path.exists())

    def test_corrupt_cache_is_not_accepted_offline(self):
        self.repo.load()
        valid = json.loads(self.path.read_bytes())
        variants = [{**valid, "sha256": "0" * 64}, {"snapshot": None, "sha256": "bad"}]
        for changes in ({"source": "yume"}, {"schema": 4}, {"fetched_at": self.now + 1000}, {"fetched_at": True}):
            snapshot = {**valid["snapshot"], **changes}
            variants.append({"snapshot": snapshot, "sha256": source.hashlib.sha256(source.encoded(snapshot)).hexdigest()})
        for value in variants:
            self.path.write_bytes(source.encoded(value))
            repo = source.CatalogRepository(self.path, fetch=Mock(side_effect=OSError()), clock=lambda: self.now)
            with self.assertRaises(DataError): repo.load()

    def test_entity_and_image_identity_and_duplicate_effect_rejected(self):
        original = copy.deepcopy(self.saved)
        for field, value in (("cardId", 2), ("assetId", 2), ("stat", {"performance": 1,"technique": 1,"visual": 1})):
            self.saved = copy.deepcopy(original)
            self.saved["documents"]["jp"]["cards"]["1"][field] = value
            with self.assertRaises(ValueError): self.records()
        self.saved = original
        row = self.saved["documents"]["jp"]["cards"]["1"]
        row["resolvedSkills"]["live"]["effects"].append(copy.deepcopy(row["resolvedSkills"]["live"]["effects"][-1]))
        self.assertFalse(self.records()[1][0].catalog["skill_index_complete"])

    def test_chinese_requires_same_japanese_entity_and_referenced_mechanics(self):
        jp = self.saved["documents"]["jp"]
        intl = self.saved["documents"]["intl"]
        intl["cards"]["1"]["prefix"][0] = "different Japanese title"
        self.assertEqual(self.records()[1][0].title, jp["cards"]["1"]["prefix"][0])
        live = intl["cards"]["1"]["resolvedSkills"]["live"]
        live["effects"][-1]["effectValue"] += 1
        skills = self.records()[1][0].skills
        self.assertEqual(skills[1].description, skills[1].localized["description"]["ja"])
        leader = jp["cards"]["1"]["resolvedSkills"]["leader"]
        peer = intl["cards"]["1"]["resolvedSkills"]["leader"]
        target = leader["effects"][-1]["targetIds"][0]
        next(t for t in intl["skill-reference"]["targets"] if t["raw"]["_id"] == target)["raw"]["_bandID"] = 999
        result, _, _ = skill_record("leaderSkill", leader, peer, references(jp["skill-reference"]), references(intl["skill-reference"]))
        self.assertEqual(result.description, result.localized["description"]["ja"])

    def test_member_perfect_score_bands_use_the_published_sum_and_release_condition(self):
        from ournotes_bot.sources.haneoka.catalog_text import description, effect_context
        from ournotes_bot.sources.haneoka.live_score import member_live_projection

        refs = {
            "targets": {key: {"raw": {"_skillTargetType": 4, "_judgement": judge}}
                        for key, judge in ((41, 5), (46, 6), (43, 3))},
            "conditionSets": {13: {"raw": {"_group": 13, "_conditionIds": [17]}}},
            "conditions": {17: {"raw": {"_conditionType": 1020, "_isPositive": True,
                                        "_conditionValues": [], "_conditionTargetIDs": [43]}}},
        }
        base = {"level": 5, "effectId": 55, "effectType": 2004, "effectValue": 14500,
                "activationTimeSecond": 5, "targetIds": [41, 46]}
        template = "PERFECT 得分{effects[0].value/100:F1}%\nGOOD以下を出すまでは{(effects[0].value + effects[1].value)/100:F1}%"
        skill = {"description": [template],
                 "effects": [base, {**base, "effectId": 60, "effectValue": 1000, "releaseConditionGroup": 13}]}
        text, complete = description(template, effect_context(skill, refs, "ja"))
        self.assertTrue(complete)
        self.assertIn("155.0%", text)
        categories, bands, summary = member_live_projection(skill, refs)
        self.assertEqual(categories, ["score"])
        self.assertEqual(bands, [{"value": 14500, "condition": "perfect"},
                                 {"value": 15500, "condition": "perfect"}])
        self.assertIn("出现 GOOD 或更低判定前+155%", summary)

        # The same pair of raw values cannot imply a sum without the published formula.
        skill["description"] = [template.replace("(effects[0].value + effects[1].value)", "effects[1].value")]
        self.assertEqual(member_live_projection(skill, refs), (["score"], None, ""))

    def test_cumulative_perfect_score_is_a_snap_live_category(self):
        from ournotes_bot.sources.haneoka.catalog_records import category

        effects = [{"level": 5, "effectType": 2001}, {"level": 5, "effectType": 2001}]
        self.assertEqual(category("supportSkill", {"effects": effects}), "score")
        self.assertIsNone(category("liveSkill", {"effects": effects}))
        self.assertIsNone(category("supportSkill", {"effects": [*effects, {"level": 5, "effectType": 99999}]}))

    def test_snap_life_guard_does_not_block_or_match_recovery(self):
        for docs in self.saved["documents"].values():
            skill = docs["support-cards"]["1"]["resolvedSkills"]["support"][0]
            for effect in skill["effects"]:
                effect["effectType"] = effect["raw"]["_skillEffectType"] = 3003
        repo = self.main_repo()
        repo.support_cards = self.records()[2]
        for query, expected in (("奶卡", [61]), ("LIVE=LIFE减少无效", [1])):
            with self.subTest(query=query):
                answer = query_cards(query, repo, support=True, direct_command=True)
                self.assertEqual(answer.status, "success")
                self.assertEqual([card.id for card in answer.cards], expected)

    def test_unknown_templates_are_explicit_and_never_executed(self):
        for template in ('{__import__("os").system("whoami")}', '{effects[0].__class__}', '{effects[0].value/0}', '{broken}', '{unclosed'):
            text, complete = description(template, {"effects": [{"value": 123}]})
            self.assertFalse(complete)
            self.assertIn("参数未确认", text)
        self.assertEqual(description('{effects[0].value/100:F1}', {"effects": [{"value": 123}]}), ("1.2", True))

    def test_unknown_slots_tags_and_categories_do_not_become_empty_skills(self):
        row = self.saved["documents"]["jp"]["support-cards"]["61"]
        del row["raw"]["_gekisouSupportSkillId01"]
        repo = self.main_repo(); repo.load()
        card = next(c for c in repo.support_cards if c.id == 61)
        self.assertFalse(card.catalog["detail_loaded"])
        self.assertEqual(card.catalog["categories"]["gekisou"], [None])
        self.assertIn("映射不完整", query_cards("得意=MyGO!!!!!", repo).error)

    def test_main_wiring_details_and_traits_never_call_legacy_network(self):
        repo = self.main_repo()
        with patch("ournotes_bot.sources.yatta.fetch_json", side_effect=AssertionError("old network")), patch.object(repo.song_traits,"refresh",side_effect=AssertionError("mixed release")):
            repo.load()
            repo.card_with_detail(replace(repo.cards[0], skills=()))
            repo.support_card_with_detail(replace(repo.support_cards[0], skills=(),catalog={}))
            repo.refresh_song_traits()
        self.assertTrue(repo.member_skill_index_ready())
        text = detail_text(repo.cards[0])
        self.assertEqual(repo.cards[0].catalog["server"], "jp")
        self.assertIn("资料与完整卡面：Haneoka", text)
        self.assertNotIn("Haneoka JP", text)
        self.assertIn("得意乐曲：映射未确认", text)
        self.assertNotIn("Project Yume", text)
        from ournotes_bot.commands import handle_command
        status = handle_command("/数据状态", repo)
        self.assertIn("Haneoka JP + INTL", str(status))
        self.assertNotIn("Project Yume", str(status))
        self.assertEqual(repo.cache_state, "fresh")
        self.assertFalse(repo.cache_file.exists())
        before = catalog_version(repo)
        repo.data_source = "yume"
        self.assertNotEqual(before, catalog_version(repo))

    def test_missing_second_snap_skill_keeps_category_filter_incomplete(self):
        row = self.saved["documents"]["jp"]["support-cards"]["1"]
        for missing in (999999, None):
            with self.subTest(slot=missing):
                row["raw"]["_supportSkillId02"] = missing
                repo = self.main_repo()
                repo.support_cards = [c for c in self.records()[2] if c.id == 1]
                self.assertFalse(repo.support_cards[0].catalog["detail_loaded"])
                answer = query_cards("LIVE=分数提升", repo, support=True)
                self.assertEqual(answer.status, "data_unavailable")
                self.assertIn("索引不完整", answer.error)
                # The separate, fully resolved gekisou slot remains usable.
                self.assertEqual(len(query_cards("击奏=LUCK", repo, support=True).cards), 1)

    def test_snap_list_copy_keeps_explicit_target_when_same_band_is_unverified(self):
        from ournotes_bot.rendering.catalog_layout import summaries

        def card():
            return next(c for c in self.records()[2] if c.id == 1)

        same_band, = card().catalog["bands"]
        for target, suffix in ((same_band, ""), ("另一乐队", ""), (same_band, "，仅LIFE≥700时")):
            with self.subTest(target=target, suffix=suffix):
                source_text = (f"装配此技能的成员的演出技能发动时间延长2.50秒\n"
                               f"若为「{target}」成员，\n则演出技能发动时间延长5.00秒{suffix}")
                for docs in self.saved["documents"].values():
                    skill = docs["support-cards"]["1"]["resolvedSkills"]["support"][0]
                    skill["description"] = ["日本語の説明", "English description", "", source_text]
                record = card()
                self.assertEqual(record.skills[0].description, source_text)
                self.assertEqual(summaries(record, "en")[0][2], "English description")
                text = summaries(record)[0][2]
                if target == same_band and not suffix:
                    self.assertEqual(text, "演出延长+2.5s\n同队+5s")
                else:
                    self.assertIn(target, text)
                    self.assertIn(suffix, text)
                    self.assertNotIn("同队", text)

    def test_snap_just_window_index_reads_the_level_five_effect(self):
        for effect_type, expected in ((4004, [1]), (2001, [])):
            with self.subTest(effect_type=effect_type):
                for docs in self.saved["documents"].values():
                    skill = docs["support-cards"]["1"]["resolvedSkills"]["gekisouSupport"][0]
                    skill["gekisouMissionType"] = 3
                    for effect in skill["effects"]:
                        # Earlier levels cannot determine the Lv.5 effect.
                        value = effect_type if effect["level"] == 5 else 4004
                        effect["effectType"] = effect["raw"]["_skillEffectType"] = value
                repo = self.main_repo()
                repo.support_cards = [c for c in self.records()[2] if c.id == 1]
                answer = query_cards("扩判", repo, support=True, direct_command=True)
                self.assertEqual([c.id for c in answer.cards], expected)
                self.assertEqual(answer.status, "success" if expected else "empty")

    def test_config_defaults_and_switches_are_independent(self):
        with patch("ournotes_bot.config.load_dotenv"), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Settings.from_env().data_source, "haneoka")
            os.environ["OURNOTES_DATA_SOURCE"] = "haneoka"
            settings = Settings.from_env()
            self.assertEqual((settings.data_source,settings.chart_source,settings.cutoff_source), ("haneoka","haneoka","haneoka"))
            os.environ["OURNOTES_DATA_SOURCE"] = "unknown"
            with self.assertRaises(ValueError): Settings.from_env()

    def test_member_render_uses_captured_summary_and_preserves_bytes(self):
        from ournotes_bot.rendering.member_list_visuals import render
        cards = self.records()[1][:1]
        captured = cards[0].catalog["member_summary"]
        old_card = replace(cards[0],catalog={**cards[0].catalog,"source":"yume"})
        snapshot = Mock(stale=False); snapshot.for_card.return_value = captured
        with patch("ournotes_bot.visuals._asset",return_value=None), patch("ournotes_bot.rendering.member_list_visuals.get_snapshot",return_value=snapshot) as get:
            before = render([old_card], "")
            get.reset_mock()
            after = render(cards, "")
            get.assert_not_called()
        self.assertEqual(before, after)
        self.assertLessEqual(len(after), 3_000_000)

    def test_event_banner_asset_is_pinned_and_narrowly_allowlisted(self):
        release = "r-c7a157f812ca79b3a593"
        path = "/assets/jp/Assets/AddressableResources/Image/Event/04/Banner/event_banner_00004.png"
        url = asset_url(path, release)
        self.assertTrue(is_catalog_asset(url))
        for bad in (path.replace("/04/", "/../"), path.replace("/04/", "/event/"),
                    path.replace("/Banner/", "/Other/"), path.replace("/04/Banner/", "/Banner/"),
                    path.replace(".png", ".svg"), path + "?x=1"):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                asset_url(bad, release)
        for bad in (url.replace("haneoka.org", "evil.invalid"), url + "&release=" + release,
                    url + "#fragment", url.replace(release, "r-invalid")):
            self.assertFalse(is_catalog_asset(bad))

    def test_event_banner_cache_preserves_facts_and_offline_restart(self):
        candidate = copy.deepcopy(self.saved)
        path = "/assets/jp/Assets/AddressableResources/Image/Event/04/Banner/event_banner_00004.png"
        candidate["documents"]["jp"]["events"] = {"4": {
            "id": "4", "kind": "game-event", "title": ["Event 4"], "image": path,
            "effects": [{"raw": {"_memberCardId": 1}}]}}
        with patch.object(self.repo, "_collect", return_value=candidate):
            records, meta = self.repo.load(refresh=True)
        relation = next(r for c in records[1] if c.id == 1 for r in c.catalog["relations"] if r["id"] == "4")
        self.assertIn(path, relation["image"])
        self.assertEqual(candidate["documents"]["jp"]["events"]["4"]["image"], path)
        envelope = json.loads(self.path.read_bytes())
        self.assertEqual(envelope["sha256"], hashlib.sha256(source.encoded(envelope["snapshot"])).hexdigest())
        event = envelope["snapshot"]["documents"]["jp"]["events"]["4"]
        self.assertEqual(event, {**candidate["documents"]["jp"]["events"]["4"], "image": ""})
        with patch.object(self.repo, "probe_identities", return_value=candidate["identities"]), \
                patch.object(self.repo, "_write", side_effect=AssertionError("unchanged cache rewritten")):
            self.repo.synchronize_with_info()
        invalid = copy.deepcopy(candidate)
        invalid["documents"]["jp"]["events"]["4"]["image"] = path.replace("/04/", "/../")
        self.assertEqual(source.persistent_snapshot(invalid), invalid)
        with self.assertRaises(ValueError):
            source.validate(invalid, self.now)
        restarted = source.CatalogRepository(self.path, fetch=Mock(side_effect=OSError("offline")), clock=lambda: self.now)
        records, restarted_meta = restarted.load(refresh=True)
        self.assertEqual(restarted.state, "stale")
        relation = next(r for c in records[1] if c.id == 1 for r in c.catalog["relations"] if r["id"] == "4")
        self.assertEqual(relation["image"], "")
        self.assertEqual(restarted_meta["data_version"], meta["data_version"])

    def test_images_are_pinned_bounded_isolated_and_do_not_fall_back(self):
        from ournotes_bot.visuals import _asset
        url = self.records()[1][0].full_url
        self.assertTrue(is_catalog_asset(url))
        for bad in (url.replace("haneoka.org", "evil.invalid"), url+"&release=bad", url+"#x", url.replace("/MemberCard/1/", "/MemberCard/../")):
            self.assertFalse(is_catalog_asset(bad))
        buf = io.BytesIO(); Image.new("RGB", (20,20),"red").save(buf,format="PNG")
        raw = buf.getvalue()
        with ExitStack() as stack:
            stack.enter_context(patch("ournotes_bot.visuals.runtime_data_dir", return_value=self.path.parent))
            old = stack.enter_context(patch("ournotes_bot.visuals.urlopen", side_effect=AssertionError("legacy downloader")))
            download = stack.enter_context(patch("ournotes_bot.sources.haneoka.catalog_assets.download_asset",return_value=raw))
            image = _asset(url,(10,10)); self.assertEqual(image.size,(10,10)); image.close()
            download.side_effect = OSError("offline")
            image = _asset(url,(10,10)); self.assertIsNotNone(image); image.close()
            self.assertEqual(download.call_count,1)
            cached = next((self.path.parent/"haneoka-asset-cache").glob("*.png")); cached.write_bytes(b"bad")
            self.assertIsNone(_asset(url,(10,10)))
            old.assert_not_called()
        with patch("ournotes_bot.sources.haneoka.catalog_assets.public_get",return_value=(raw,{"x-haneoka-release-id":"wrong","x-haneoka-source-id":"x"})):
            with self.assertRaises(ValueError): download_asset(url)


if __name__ == "__main__":
    unittest.main()
