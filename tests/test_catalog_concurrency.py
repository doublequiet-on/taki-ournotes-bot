"""Catalog publication must not make hot status reads wait for source I/O."""

import asyncio
import copy
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from ournotes_bot.commands import handle_command, resolve_command
from ournotes_bot.data import DataError, SongRepository
from ournotes_bot.query.continuation import catalog_version
from ournotes_bot.query.continuation import capture_context, Operation, CHANGED
from ournotes_bot.query.entity_lexicon import alias_version
from ournotes_bot.sources.haneoka import catalog
from ournotes_bot.application import replies
from ournotes_bot.application.runtime_tasks import RuntimeTasks
from ournotes_bot.domain.query_cancellation import thread_cancel_event
from ournotes_bot.domain.query_policy import CURRENT_POLICY
from ournotes_bot.query import card_catalog


class ObservedLock:
    """Signal a named worker's lock attempt before it can wait on the real lock."""

    def __init__(self, lock, attempts):
        self.lock, self.attempts = lock, attempts

    def __enter__(self):
        event = self.attempts.get(threading.current_thread().name)
        if event is not None:
            event.set()
        self.lock.acquire()
        return self

    def __exit__(self, *args):
        self.lock.release()


class CatalogConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.saved = json.loads((Path(__file__).parent / "fixtures/haneoka_catalog.json").read_bytes())["snapshot"]
        self.saved["documents"]["jp"].setdefault("ui-marks", {})
        for doc in self.saved['documents'].values():
            doc.setdefault('ui-marks', {})
            doc.setdefault('progression', {key: [] for key in ('memberCardLevels','memberCardRanks','supportCardLevels','supportCardRanks')})
            doc.setdefault('events', {'entries': {}})
            doc.setdefault('gacha', {'entries': {}})
        self.now = 1100.
        self.visibility = {"version": 1, "group": "guest"}
        self.catalog_calls, self.meta_calls = [], []
        self.source = catalog.CatalogRepository(Path(self.temp.name) / "catalog.json",
                                                fetch=self.fetch_catalog, clock=lambda: self.now)
        self.repo = SongRepository("", Path(self.temp.name) / "main.json",
                                   data_source="haneoka")
        self.repo._catalog_repository = self.source

    def fetch_catalog(self, url, limit, timeout):
        self.catalog_calls.append(url)
        if urlsplit(url).path == "/api/v1/content-visibility":
            return catalog.encoded(self.visibility), {}
        server, resource = urlsplit(url).path.split("/")[-2:]
        identity = self.saved["identities"][server]
        value = identity if resource == "release" else self.saved["documents"][server][resource]
        ids = parse_qs(urlsplit(url).query).get("id")
        if ids:
            value = {"items": {key: value[key] for key in ids}, "missing": []}
        return catalog.encoded(value), {"x-haneoka-release-id": identity["releaseId"],
                                        "x-haneoka-source-id": identity["sourceId"]}


    def test_scheduled_reuse_preserves_persistence_and_forced_refresh(self):
        self.repo.refresh(scheduled=True)
        published = self.source.saved_publication
        before = self.repo.capture_catalog()
        disk = self.source.path.read_bytes()
        self.catalog_calls.clear()
        self.now += 1760
        with patch.object(self.source, '_collect', side_effect=AssertionError), \
                patch.object(self.source, '_read', side_effect=AssertionError), \
                patch.object(self.source, '_write', side_effect=AssertionError):
            self.repo.refresh(scheduled=True)
        after = self.repo.capture_catalog()
        self.assertIs(self.source.saved_publication, published)
        self.assertIs(before.songs, after.songs)
        self.assertEqual(after.cache_state, 'cached')
        self.assertEqual(after.metadata['identity_checked_at'], self.now)
        self.assertNotIn('identity_checked_at', before.metadata)
        self.assertEqual(after.last_successful_sync_at, before.last_successful_sync_at)
        self.assertEqual(self.source.path.read_bytes(), disk)
        self.assertEqual([urlsplit(u).path for u in self.catalog_calls], [
            '/api/v1/content-visibility', '/api/v1/servers/jp/release', '/api/v1/servers/intl/release'])
        self.now += 1800
        self.repo.refresh(scheduled=True)
        self.assertIsNot(self.source.saved_publication, published)
        self.assertEqual(self.repo.cache_state, 'fresh')
        current = self.source.saved_publication
        self.repo.refresh()
        self.assertIsNot(self.source.saved_publication, current)

    def test_scheduled_reuse_needs_a_live_proof_and_obeys_shorter_ttl(self):
        self.repo.refresh(scheduled=True)
        cold = catalog.CatalogRepository(self.source.path, ttl_hours=0.25, fetch=self.fetch_catalog,
                                         clock=lambda: self.now)
        self.repo._catalog_repository = cold
        self.repo.load(prefer_public_cache=True)
        disk_copy = cold.saved_publication
        self.assertIsNotNone(disk_copy)
        self.repo.refresh(scheduled=True)
        self.assertIsNot(cold.saved_publication, disk_copy)
        self.now += 901
        self.repo.refresh(scheduled=True)
        self.assertEqual(cold.state, 'fresh')
        cold.ttl = 0
        self.repo.refresh(scheduled=True)
        self.assertEqual(cold.state, 'fresh')

    def test_full_refresh_releases_borrowed_query_slot_without_mutating_readers(self):
        self.repo.refresh(scheduled=True)
        borrowed, result = self.source.current_query_publication()
        self.assertIs(borrowed, self.source.saved_publication)
        self.repo.refresh()
        self.assertIsNot(self.source.saved_publication, borrowed)
        self.assertEqual(self.source.cache_metrics()['publications'], 1)
        self.assertIs(self.source.metrics_documents('jp', borrowed.snapshot['identities']['jp']),
                      self.source.saved['documents']['jp'])
        self.assertEqual(result[0][0], self.repo.songs)
        self.assertIsNot(result[0][0], self.repo.songs)

    def test_admin_same_version_checks_file_and_access_without_redecoding(self):
        self.repo.haneoka_token_file = self.source.token_file = self.source.path.with_name('dummy')
        access = SimpleNamespace(key=(1, 'member', b'fixture'), fetcher=lambda: self.fetch_catalog)
        with patch.object(self.source, '_access', return_value=access) as check:
            self.repo.refresh()
            before = self.source.authorized_catalog()
            self.now += 12
            with patch.object(self.source, '_read', side_effect=AssertionError), \
                    patch.object(self.source, '_collect', side_effect=AssertionError), \
                    patch.object(self.source, '_write', side_effect=AssertionError):
                self.assertEqual(self.repo.synchronize_catalog()['code'], 'upstream_unchanged')
            self.assertIs(self.source.authorized_catalog(), before)
            self.assertEqual(check.call_count, 2)
            self.repo.synchronize_catalog(force=True)
            self.assertIsNot(self.source.authorized_catalog(), before)

    def test_schedule_rechecks_public_scope_disk_and_both_servers(self):
        self.repo.refresh(scheduled=True)
        def full():
            self.now += 5
            previous = self.source.saved_publication
            self.repo.refresh(scheduled=True)
            self.assertEqual(self.repo.cache_state, 'fresh')
            self.assertIsNot(self.source.saved_publication, previous)
        self.saved['identities']['intl']['releaseId'] = 'r-' + 'a' * 20
        full()
        self.saved['identities']['jp']['sourceId'] = 'updated-jp'
        self.saved['documents']['jp']['catalog']['sourceId'] = 'updated-jp'
        full()
        self.visibility['version'] += 1
        full()
        raw = self.source.path.read_bytes()
        self.source.path.write_bytes(raw[:-1] + b'?')
        full()
        self.assertEqual(self.source._read()['fetched_at'], self.now)
        self.visibility['group'] = 'not-guest'
        full()
        self.visibility['group'] = 'guest'
        full()
        with patch.object(self.source, 'probe_identities', side_effect=OSError('offline')), \
                patch.object(self.source, '_collect', side_effect=OSError('offline')):
            self.repo.refresh(scheduled=True)
        self.assertEqual(self.repo.cache_state, 'stale')
        full()

    def test_scheduled_reuse_revalidates_authorization_and_expires(self):
        self.source.ttl = 1800
        self.repo.cache_ttl_hours = 0.5
        policy = CURRENT_POLICY.set(SimpleNamespace(haneoka_unpublished=True))
        self.addCleanup(CURRENT_POLICY.reset, policy)
        self.repo.haneoka_token_file = self.source.token_file = self.source.path.with_name('dummy')
        access = SimpleNamespace(key=(1, 'member', b'fixture'), fetcher=lambda: self.fetch_catalog)
        with patch.object(self.source, '_access', return_value=access) as check:
            self.repo.refresh(scheduled=True)
            auth = self.source.authorized_catalog()
            self.assertIsNotNone(auth)
            self.assertIsNot(self.source.saved_publication, auth.publication)
            self.now += 1760
            self.repo.refresh(scheduled=True)
            self.assertIs(self.source.authorized_catalog().publication, auth.publication)
            self.now += 41
            self.assertIs(self.source.authorized_catalog().publication, auth.publication)
            view = self.repo.for_query_access(True).capture_catalog()
            self.assertEqual(view.cache_state, 'fresh')
            self.assertEqual(view.metadata['identity_checked_at'], self.now - 41)
            self.assertNotIn('identity_checked_at', auth.result[1])
            self.assertNotIn('authorized_snapshot', self.repo.for_query_access(False).metadata)
            self.now += 1760
            self.assertIsNone(self.source.authorized_catalog())
            self.repo.refresh(scheduled=True)
            prior = self.source.authorized_catalog()
            access.key = (2, 'member', b'rotated')
            self.repo.refresh(scheduled=True)
            self.assertIsNot(self.source.authorized_catalog().publication, prior.publication)
            check.return_value = None
            self.repo.refresh(scheduled=True)
            self.assertIsNone(self.source.authorized_catalog())
            self.assertEqual(check.call_count, 5)

    def advance(self):
        self.saved = copy.deepcopy(self.saved)
        self.now += 100
        # The later publication deliberately has a lexically smaller release.
        self.saved["identities"]["jp"]["releaseId"] = "r-00000000000000000000"
        for server in ("jp", "intl"):
            songs = self.saved["documents"][server]["songs"]
            songs.pop(next(reversed(songs)))
            self.saved["documents"][server]["catalog"]["resources"]["songs"]["count"] = len(songs)

    def start(self, action, *, name=None):
        done, outcome = threading.Event(), {}

        def run():
            try:
                outcome["result"] = action()
            except BaseException as exc:
                outcome["error"] = exc
            finally:
                done.set()

        thread = threading.Thread(target=run, daemon=True, name=name)
        thread.start()
        return thread, done, outcome

    def finish(self, worker):
        thread, done, outcome = worker
        thread.join(5)
        self.assertFalse(thread.is_alive(), "worker did not stop")
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("result")

    def cleanup_workers(self, release, *workers):
        release.set()
        for worker in workers:
            if worker is not None:
                worker[0].join(5)
        self.assertFalse(any(worker[0].is_alive() for worker in workers if worker is not None))
        for worker in workers:
            if worker is not None and "error" in worker[2]:
                raise worker[2]["error"]

    def previous_version(self):
        # Original hash contract: list repr, metadata, both source settings, aliases.
        digest = hashlib.sha256()
        for value in (self.repo.metadata, self.repo.songs, self.repo.cards, self.repo.support_cards,
                      self.repo.chart_source, self.repo.data_source):
            digest.update(repr(value).encode("utf-8"))
        digest.update(str(alias_version()).encode("ascii"))
        return digest.hexdigest()

    def test_hot_status_completes_while_refresh_http_is_paused(self):
        self.repo.load()
        expected = handle_command("/数据状态", self.repo)
        entered, release = threading.Event(), threading.Event()

        def paused(url, limit, timeout):
            if "/jp/release?" in url:
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("refresh fixture was not released")
            return self.fetch_catalog(url, limit, timeout)

        reader = None
        with patch.object(self.source, "fetch", side_effect=paused):
            writer = self.start(self.repo.refresh)
            try:
                self.assertTrue(entered.wait(3), "refresh did not reach HTTP")
                reader = self.start(lambda: handle_command("/数据状态", self.repo))
                self.assertTrue(reader[1].wait(1), "hot status waited for unrelated catalog HTTP")
                self.assertFalse(writer[1].is_set())
                actual = self.finish(reader)
                self.assertEqual(actual, expected)
            finally:
                self.cleanup_workers(release, writer, reader)

    def test_hot_catalog_reads_do_not_wait_for_cache_write(self):
        self.repo.load()
        before = self.repo.capture_catalog()
        old_status, old_version = handle_command("/数据状态", self.repo), catalog_version(self.repo)
        self.advance()
        entered, release = threading.Event(), threading.Event()
        original = self.source._write

        def paused(candidate):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("cache write fixture was not released")
            original(candidate)

        reader = None
        with patch.object(self.source, "_write", side_effect=paused):
            writer = self.start(self.repo.refresh)
            try:
                self.assertTrue(entered.wait(3))
                reader = self.start(lambda: (self.repo.capture_catalog(),
                                            handle_command("/数据状态", self.repo), catalog_version(self.repo)))
                self.assertTrue(reader[1].wait(1), "hot read waited for disk I/O")
                self.assertEqual(self.finish(reader), (before, old_status, old_version))
                self.assertFalse(writer[1].is_set())
            finally:
                self.cleanup_workers(release, writer, reader)
        after = self.repo.capture_catalog()
        self.assertEqual((len(after.songs), after.metadata["data_version"], after.cache_state),
                         (1, "r-00000000000000000000", "fresh"))
        self.assertEqual(after.last_successful_sync_at, after.metadata["cached_at"])

    def test_related_readers_wait_for_complete_publication(self):
        self.repo.load()
        self.advance()
        entered, release = threading.Event(), threading.Event()
        readers = []
        names = ("view", "version", "status")
        attempts = {name: threading.Event() for name in names}
        self.repo._song_lock = ObservedLock(self.repo._song_lock, attempts)
        original = SongRepository.__setattr__

        def paused(repo, name, value):
            original(repo, name, value)
            if repo is self.repo and name == "songs":
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("publication fixture was not released")

        actions = (self.repo.capture_catalog, lambda: catalog_version(self.repo),
                   lambda: handle_command("/数据状态", self.repo))
        with patch.object(SongRepository, "__setattr__", paused):
            writer = self.start(self.repo.refresh)
            try:
                self.assertTrue(entered.wait(3))
                for name, action in zip(names, actions):
                    worker = self.start(action, name=name)
                    readers.append(worker)
                    self.assertTrue(attempts[name].wait(1), f"{name} did not capture publication")
                    self.assertFalse(worker[1].is_set(), f"{name} consumed partial publication")
            finally:
                self.cleanup_workers(release, writer, *readers)
        expected = tuple(action() for action in actions)
        self.assertEqual(tuple(self.finish(worker) for worker in readers), expected)
        self.assertIsNotNone(expected[0].records_version)

    def test_refresh_is_serialized_through_publication(self):
        self.repo.load()
        entered, release, second_attempt = threading.Event(), threading.Event(), threading.Event()
        self.repo._catalog_refresh_lock = ObservedLock(self.repo._catalog_refresh_lock,
                                                      {"second-refresh": second_attempt})
        original = self.source.load
        calls = []

        def paused(refresh=False):
            result = original(refresh)
            calls.append(result[1]["data_version"])
            if len(calls) == 1:
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("first load fixture was not released")
            return result

        second = None
        with patch.object(self.source, "load", side_effect=paused):
            first = self.start(self.repo.refresh)
            try:
                self.assertTrue(entered.wait(3))
                self.advance()
                second = self.start(self.repo.refresh, name="second-refresh")
                self.assertTrue(second_attempt.wait(1))
                self.assertEqual(len(calls), 1, "second preparation overtook first publication")
                self.assertFalse(second[1].is_set())
            finally:
                self.cleanup_workers(release, first, second)
        self.assertEqual(calls, ["r-2d7fe14470e2e90b2aae", "r-00000000000000000000"])
        self.assertEqual(self.repo.metadata["data_version"], calls[-1])
        self.assertEqual(self.source._read()["identities"]["jp"]["releaseId"], calls[-1])

    def test_failed_refresh_keeps_verified_facts_and_recovers(self):
        self.repo.load()
        before = self.repo.capture_catalog()
        with patch.object(self.source, "fetch", side_effect=OSError("offline")):
            self.repo.refresh()
        stale = self.repo.capture_catalog()
        self.assertEqual(stale.cache_state, "stale")
        self.assertEqual(stale.metadata, before.metadata)
        self.assertEqual([s.id for s in stale.songs], [s.id for s in before.songs])
        self.assertEqual(stale.last_successful_sync_at, before.last_successful_sync_at)
        self.advance()
        self.repo.refresh()
        self.assertEqual(self.repo.cache_state, "fresh")
        self.assertEqual(len(self.repo.songs), 1)

    def test_unsaved_publication_keeps_last_success_and_disk_recovers(self):
        self.repo.load()
        old = self.repo.capture_catalog()
        old_disk = self.source.path.read_bytes()
        self.advance()
        with patch.object(self.source, "_write", side_effect=OSError("disk full")):
            self.repo.refresh()
        current = self.repo.capture_catalog()
        self.assertEqual((current.cache_state, len(current.songs)), ("unsaved", 1))
        self.assertEqual(current.last_successful_sync_at, old.last_successful_sync_at)
        self.assertNotEqual(current.metadata["cached_at"], old.metadata["cached_at"])
        self.assertEqual(self.source.path.read_bytes(), old_disk)
        self.repo.load()  # Hot unsaved state must not claim a successful save.
        self.assertEqual(self.repo.cache_state, "unsaved")
        self.repo.refresh()
        self.assertEqual(self.repo.cache_state, "fresh")
        self.assertEqual(self.repo.last_successful_sync_at, self.repo.metadata["cached_at"])
        self.assertNotEqual(self.source.path.read_bytes(), old_disk)

    def test_cold_failure_and_unexpected_exception_release_refresh_lock(self):
        with patch.object(self.source, "fetch", side_effect=OSError("offline")):
            with self.assertRaises(DataError):
                self.repo.load()
        empty = self.repo.capture_catalog()
        self.assertEqual((empty.songs, empty.metadata, empty.cache_state), ([], {}, "unknown"))
        self.repo.load()
        old = self.repo.capture_catalog()
        with patch.object(self.source, "load", side_effect=LookupError("unexpected")):
            with self.assertRaises(LookupError):
                self.repo.refresh()
        self.assertEqual(self.repo.capture_catalog(), old)
        worker = self.start(self.repo.refresh)
        self.finish(worker)
        self.assertEqual(self.repo.cache_state, "fresh")

    def test_captured_records_survive_later_refresh_including_nested_mappings(self):
        self.repo.load()
        view = self.repo.capture_catalog()
        expected = copy.deepcopy(view)
        original_version = catalog_version(self.repo)
        self.advance()
        self.repo.refresh()
        self.assertEqual(view, expected)
        current = self.repo.capture_catalog()
        self.assertIsNot(current.songs, view.songs)
        self.assertIsNot(current.metadata, view.metadata)
        self.assertIsNot(current.cards[0].catalog, view.cards[0].catalog)
        self.assertIsNot(current.cards[0].localized, view.cards[0].localized)
        self.assertNotEqual(catalog_version(self.repo), original_version)

    def test_direct_query_uses_one_publication_through_parse_text_and_render(self):
        for stage in ('execute', 'text', 'render'):
            with self.subTest(stage=stage):
                for docs in self.saved['documents'].values():
                    docs['cards']['1']['prefix'] = ['NeedleTitle', '', '', '', '']
                    docs['cards']['26']['prefix'] = ['OtherTitle', '', '', '', '']
                self.repo.synchronize_catalog(force=True)
                before = self.repo.capture_catalog()
                old_source = before.source_snapshot
                rendered = []

                def publish():
                    self.saved = copy.deepcopy(self.saved)
                    for docs in self.saved['documents'].values():
                        docs['cards']['1']['prefix'] = ['DifferentTitle', '', '', '', '']
                        docs['cards']['26']['prefix'] = ['NeedleTitle', '', '', '', '']
                    # Keep release labels unchanged: publication content still changes.
                    writer = self.start(lambda: self.repo.synchronize_catalog(force=True))
                    self.assertTrue(writer[1].wait(2), 'query held publication lock')
                    self.finish(writer)

                execute = card_catalog.execute_card_request
                text = replies.handle_command

                def execute_after_refresh(request, view):
                    if stage == 'execute':
                        publish()
                    return execute(request, view)

                def text_after_refresh(content, view, **kwargs):
                    if stage == 'text':
                        publish()
                    return text(content, view, **kwargs)

                def render_after_refresh(reply, result, view, locale, candidate):
                    if stage == 'render':
                        publish()
                    rendered.append(tuple((c.id, c.title) for c in result.catalog.cards))
                    self.assertIs(view.capture_source_snapshot(), old_source)
                    self.assertIs(view.capture_catalog().source_snapshot, old_source)
                    self.assertEqual(view.capture_catalog().metadata, before.metadata)
                    self.assertEqual(view.search_cards('NeedleTitle')[0].id, 1)
                    self.assertIsNotNone(candidate)
                    return replies.PreparedReply(reply, context=candidate)

                with patch.object(card_catalog, 'execute_card_request', side_effect=execute_after_refresh), \
                     patch.object(replies, 'handle_command', side_effect=text_after_refresh), \
                     patch.object(replies, 'render_prepared', side_effect=render_after_refresh):
                    prepared = replies.prepare_reply('/查卡 NeedleTitle', self.repo, None)
                self.assertEqual(rendered, [((1, 'NeedleTitle'),)])
                self.assertIn('NeedleTitle', prepared.text)
                self.assertNotIn('DifferentTitle', prepared.text)
                self.assertEqual([c.id for c in card_catalog.query_cards('NeedleTitle', self.repo).cards], [26])
                self.assertIsNot(self.repo.capture_catalog().source_snapshot, old_source)

    def test_query_view_has_no_source_io_and_keeps_methods_bound_to_capture(self):
        self.repo.load()
        calls = len(self.catalog_calls)
        view = self.repo.capture_query_view()
        self.assertIs(view.capture_query_view(), view)
        self.assertIs(view.cards, self.repo.cards)
        self.assertIsNot(view.metadata, self.repo.metadata)
        before = copy.deepcopy(view.capture_catalog())
        self.assertEqual(len(self.catalog_calls), calls)
        self.advance()
        self.repo.refresh()
        self.assertEqual(view.capture_catalog(), before)
        self.assertIs(view.search.__self__, view)
        self.assertIs(view.card_with_detail.__self__, view)
        self.assertEqual(len(view.search('', 20)), 0)
        self.assertEqual(len(view.songs), 2)
        self.assertEqual(len(self.repo.songs), 1)
        legacy = SongRepository('', Path(self.temp.name) / 'legacy.json')
        self.assertIs(legacy.capture_query_view(), legacy)

    def test_direct_query_keeps_alias_snapshot_until_text_and_context_finish(self):
        self.repo.load()
        aliases = Path(self.temp.name) / 'aliases.json'
        aliases.write_text(json.dumps({'card': {'probe-alias': '1'}}), encoding='utf-8')
        text = replies.handle_command

        def change_alias(content, view, **kwargs):
            aliases.write_text(json.dumps({'card': {'probe-alias': '26'}}), encoding='utf-8')
            return text(content, view, **kwargs)

        def render(reply, result, view, locale, candidate):
            self.assertIsNotNone(candidate)
            self.assertEqual(candidate.version[0], catalog_version(view))
            return replies.PreparedReply(str(result.catalog.cards[0].id), context=candidate)

        with patch.dict(os.environ, {'OURNOTES_ALIAS_FILE': str(aliases)}), \
             patch.object(replies, 'render_prepared', side_effect=render):
            with patch.object(replies, 'handle_command', side_effect=change_alias):
                first = replies.prepare_reply('/查卡 probe-alias', self.repo, None)
            second = replies.prepare_reply('/查卡 probe-alias', self.repo, None)
        self.assertEqual((first.text, second.text), ('1', '26'))
        self.assertNotEqual(first.context.version, second.context.version)

    def test_followup_reads_captured_catalog_while_owner_refreshes(self):
        self.repo.load()
        old_cards = self.repo.cards
        context = capture_context(resolve_command('/查卡 1', self.repo), self.repo)
        followup = replies.execute_followup

        def refresh_then_execute(context, operation, view):
            self.advance()
            self.repo.refresh()
            self.assertIs(view.cards, old_cards)
            return followup(context, operation, view)

        with patch.object(replies, 'execute_followup', side_effect=refresh_then_execute), \
             patch.object(replies, 'render_prepared', side_effect=lambda text, *args: replies.PreparedReply(text)):
            reply = replies.prepare_followup(context, Operation('detail', ''), self.repo)
        self.assertIn(old_cards[0].title, reply.text)
        self.assertNotEqual(reply.text, CHANGED)
        self.assertEqual(replies.prepare_followup(context, Operation('detail', ''), self.repo).text, CHANGED)

    def test_cli_direct_query_uses_the_same_local_capture_contract(self):
        from ournotes_bot import main
        self.repo.load()
        token_file = self.repo.cache_file.with_name('haneoka-token')
        settings = SimpleNamespace(data_base='', cache_file=self.repo.cache_file,
                                   cache_ttl_hours=6, chart_source='moenotes', data_source='haneoka',
                                   haneoka_token_file=token_file)
        args = SimpleNamespace(mode='query', message=['/查曲'])

        def answer(content, view):
            self.advance()
            self.repo.refresh()
            self.assertIsNot(view, self.repo)
            self.assertEqual((len(view.songs), len(self.repo.songs)), (2, 1))
            return handle_command(content, view)

        with patch.object(main, 'SongRepository', return_value=self.repo) as factory, \
             patch.object(main, 'AIQueryParser'), patch.object(self.repo, 'load'), \
             patch('ournotes_bot.sources.cutoff_history.configure_sources'), \
             patch.object(main, 'handle_command', side_effect=answer), patch('builtins.print') as output:
            main.run_local(args, settings)
        self.assertEqual(factory.call_args.kwargs['haneoka_token_file'], token_file)
        self.assertTrue(output.called)

    def test_version_hash_uses_captured_references_without_holding_publication_lock(self):
        self.repo.load()
        entered, release = threading.Event(), threading.Event()

        class PausedMetadata(dict):
            def __repr__(metadata):
                if threading.current_thread().name == "hash-reader":
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("hash fixture was not released")
                return dict.__repr__(metadata)

        self.repo.metadata = PausedMetadata(self.repo.metadata)
        expected = catalog_version(self.repo)
        reader = self.start(lambda: catalog_version(self.repo), name="hash-reader")
        writer = None
        try:
            self.assertTrue(entered.wait(1))
            self.advance()
            writer = self.start(self.repo.refresh)
            self.assertTrue(writer[1].wait(1), "publication waited for catalog hashing")
            self.finish(writer)
            self.assertFalse(reader[1].is_set())
        finally:
            self.cleanup_workers(release, reader, writer)
        self.assertEqual(self.finish(reader), expected)
        self.assertNotEqual(catalog_version(self.repo), expected)

    def test_unowned_records_use_legacy_content_fingerprint(self):
        self.repo.load()
        self.repo.songs = list(reversed(self.repo.songs))
        self.assertIsNone(self.repo.capture_catalog().records_version)
        self.assertEqual(catalog_version(self.repo), self.previous_version())

    def test_metadata_and_alias_changes_invalidate_cached_records_version(self):
        self.repo.load()
        before = catalog_version(self.repo)
        records_version = self.repo.capture_catalog().records_version
        self.repo.metadata = {**self.repo.metadata, 'last_successful_sync_at': 'fixture-new-sync'}
        self.assertEqual(self.repo.capture_catalog().records_version, records_version)
        self.assertNotEqual(catalog_version(self.repo), before)
        current = catalog_version(self.repo)
        with patch('ournotes_bot.query.continuation.alias_version', return_value=-123):
            self.assertNotEqual(catalog_version(self.repo), current)

    def test_concurrent_cold_loads_initialize_one_source(self):
        entered, release, second_attempt = threading.Event(), threading.Event(), threading.Event()
        self.repo._catalog_repository = None
        self.repo._catalog_refresh_lock = ObservedLock(self.repo._catalog_refresh_lock,
                                                      {"second-load": second_attempt})

        def construct(path, ttl_hours, *, token_file):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("constructor fixture was not released")
            return self.source

        second = None
        with patch.object(catalog, "CatalogRepository", side_effect=construct) as factory:
            first = self.start(self.repo.load)
            try:
                self.assertTrue(entered.wait(1))
                second = self.start(self.repo.load, name="second-load")
                self.assertTrue(second_attempt.wait(1))
                self.assertEqual(factory.call_count, 1)
                self.assertFalse(second[1].is_set())
            finally:
                self.cleanup_workers(release, first, second)
            self.assertEqual(factory.call_count, 1)
        self.assertEqual(self.repo.cache_state, "cached")
        self.assertEqual(len(self.repo.songs), 2)


class CatalogWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_and_recurring_refresh_share_one_worker_and_copy_context(self):
        marker = ContextVar('catalog_test')
        seen = []
        def record():
            seen.append((threading.current_thread(), marker.get()))
            marker.set('worker-local')
        repo = SimpleNamespace(data_source='haneoka', refresh_song_traits=lambda: None,
                               synchronize_catalog=lambda *args: record(),
                               capture_catalog=lambda: SimpleNamespace(cache_state='cached', songs=[],
                                                                       metadata={}, last_successful_sync_at=None))
        owner = RuntimeTasks(repo, SimpleNamespace(cutoff_sampling_enabled=False))
        loop = asyncio.get_running_loop()
        completed = asyncio.Event()
        def refresh(*, scheduled):
            self.assertTrue(scheduled)
            record()
            loop.call_soon_threadsafe(completed.set)
        repo.refresh = refresh
        try:
            marker.set('scheduled')
            task = asyncio.create_task(owner.loop(owner.refresh_catalog, 1800, True, immediate=True))
            owner.tasks.append(task)
            await asyncio.wait_for(completed.wait(), 3)
            marker.set('manual')
            await asyncio.to_thread(owner.synchronize_catalog, True, None)
            self.assertEqual(owner.observations['refresh_catalog']['consecutive_failures'], 0)
            self.assertIs(seen[0][0], seen[1][0])
            self.assertEqual([value for _, value in seen], ['scheduled', 'manual'])
            self.assertEqual(marker.get(), 'manual')
        finally:
            await owner.close()
        with self.assertRaises(RuntimeError):
            owner.synchronize_catalog(False, None)

    async def test_shutdown_waits_for_worker_and_signals_cancellation(self):
        started, release, done = threading.Event(), threading.Event(), threading.Event()
        signals = []
        def refresh(*, scheduled):
            signals.append(thread_cancel_event.get())
            started.set()
            release.wait(5)
            done.set()
        repo = SimpleNamespace(data_source='haneoka', refresh=refresh, refresh_song_traits=lambda: None,
                               capture_catalog=lambda: SimpleNamespace(cache_state='fresh', songs=[],
                                                                       metadata={}, last_successful_sync_at=None))
        owner = RuntimeTasks(repo, SimpleNamespace(cutoff_sampling_enabled=False), refresh_catalog_on_start=True)
        owner.start()
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 3))
            owner.request_stop()
            self.assertTrue(await asyncio.to_thread(signals[0].wait, 2))
            self.assertFalse(done.is_set())
            self.assertFalse(owner.named_tasks['catalog'].done())
        finally:
            release.set()
            await owner.close()
        self.assertTrue(done.is_set())


if __name__ == "__main__":
    unittest.main()
