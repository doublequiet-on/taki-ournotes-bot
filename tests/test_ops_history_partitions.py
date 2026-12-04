from contextlib import closing
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ournotes_bot.sources.cutoff_history import HaneokaCutoffHistory
from ournotes_bot.sources.history_archive import migrate
from ournotes_bot.sources.history_partitions import CONTRACT, ProviderHistory, identity
from ournotes_bot.sources.moenotes_events import BoardSnapshot, EventSnapshot, EventSong


class ProviderHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.history = ProviderHistory(HaneokaCutoffHistory(self.root/"legacy.sqlite3", min_free_mb=0))
        self.song = EventSong("11", "101", "Synthetic song")
        self.event = EventSnapshot("jp", "1", "Synthetic event", "nowOn", None, None, (self.song,), source="haneoka")
        self.now = 1791388500000
        self.board = BoardSnapshot(self.song, (100, 0, None), self.now, self.now, self.now,
                                   observed_scores=(100, 0, None), provider="official", source="haneoka", game_region="jp",
                                   contract_version=CONTRACT, normalization_version=CONTRACT,
                                   time_kind="official_observed_via_haneoka", observed_ms=self.now,
                                   raw_ranks=(None,)*3, display_ranks=(1,2,None), value_states=("value","source_zero","missing"))

    def test_region_missing_observation_time_and_all_missing_scores(self):
        self.assertEqual(self.history.record(self.event, replace(self.board, game_region="hk")), "wrong_source")
        bridge = replace(self.board, provider="moenotes", time_kind="bridge_fetched_via_haneoka", observed_ms=None)
        self.assertEqual(self.history.record(self.event, bridge), "valid")
        store = self.history.store(identity(bridge))
        recovered = store.latest(self.event, self.song)
        self.assertIsNone(recovered.observed_ms)
        self.assertEqual(recovered.received_ms, self.now)
        missing = replace(bridge, scores=(None,)*3, observed_scores=(None,)*3, value_states=("missing",)*3,
                          display_ranks=(None,)*3, server_ms=self.now + 1000, fetched_ms=self.now + 1000,
                          received_ms=self.now + 1000)
        self.assertNotEqual(self.history.record(self.event, missing), "valid")
        self.assertEqual(store.latest(self.event, self.song).scores[:3], (100,0,None))

    def test_partition_lookup_requires_region_event_challenge_and_song(self):
        self.assertEqual(self.history.record(self.event, self.board), "valid")
        store = self.history.store(identity(self.board))
        for event, song in ((replace(self.event, server="hk"), self.song),
                            (replace(self.event, event_id="2"), self.song),
                            (self.event, replace(self.song, challenge_id="12")),
                            (self.event, replace(self.song, music_id="102"))):
            with self.subTest(event=event, song=song):
                self.assertFalse(store.latest(event, song).scores)
        self.assertEqual(store.latest(self.event, self.song).scores, (100, 0, None))

    def test_clock_quarantine_preserves_the_rejected_event_and_board(self):
        skewed = replace(self.board, server_ms=self.now+130000, fetched_ms=self.now+130000)
        self.assertEqual(self.history.record(self.event, skewed), "clock_skew")
        store = self.history.store(identity(skewed))
        with closing(sqlite3.connect(store.path)) as db:
            count, = db.execute("SELECT COUNT(*) FROM clock_quarantine").fetchone()
            snapshot, = db.execute("SELECT payload FROM quarantine_provenance").fetchone()
        self.assertEqual(count, 1)
        self.assertEqual(json.loads(snapshot), json.loads(json.dumps({"event":asdict(self.event), "board":asdict(skewed)})))

    def test_failed_archive_retains_source_and_resumable_partial(self):
        self.assertEqual(self.history.record(self.event, self.board), "valid")
        source = self.history.store(identity(self.board)).path
        before = source.read_bytes()
        target = self.root/"archive.sqlite3"
        with patch("ournotes_bot.sources.history_archive.c.put", side_effect=sqlite3.OperationalError("synthetic full disk")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "synthetic full disk"):
                migrate(source, target)
        self.assertFalse(target.exists())
        self.assertTrue(target.with_suffix(".sqlite3.partial").is_file())
        self.assertEqual(before, source.read_bytes())
        migrate(source, target)
        self.assertTrue(target.is_file())
        self.assertEqual(before, source.read_bytes())
