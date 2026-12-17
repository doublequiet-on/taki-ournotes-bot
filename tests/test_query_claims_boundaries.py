"""Offline checks for the public ranking syntax and card-pool directory."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ournotes_bot.application.replies import DeliveryCursor, PreparedReply
from ournotes_bot.commands import resolve_command
from ournotes_bot.query.continuation import ContextKey, ContextStore
from ournotes_bot.query.event_cutoff_query import parse_cutoff
from ournotes_bot.sources.cutoff_history import CutoffHistory
from ournotes_bot.sources.moenotes_events import EventCutoffRepository
from test_event_cutoffs import PublicFixture
from test_info_queries import NOW, Repository, catalog, gacha


class QueryClaimsTests(unittest.TestCase):
    def test_pending_replies_evict_oldest_only_above_128_megabytes(self):
        store = ContextStore()
        keys = [ContextKey("qq", "group", "sample", str(i)) for i in range(3)]
        # Reuse a 1 MB byte buffer. Every queued page still contributes its full delivery size.
        page = PreparedReply("", image=bytes(1_000_000))
        batch = DeliveryCursor(None, (page,) * 64, 0, 64)
        for key in keys[:2]:
            self.assertTrue(store.commit(store.begin(key), batch, confirmed=True))
        self.assertEqual(store.retained_contexts(), (batch, batch))
        extra = DeliveryCursor(None, (PreparedReply("X"),), 0, 1)
        self.assertTrue(store.commit(store.begin(keys[2]), extra, confirmed=True))
        self.assertIsNone(store.get(keys[0]))
        self.assertIs(store.get(keys[1]), batch)
        self.assertIs(store.get(keys[2]), extra)

    def test_rank_errors_explain_how_to_keep_the_requested_selection(self):
        for query, hint in (
            ("40-20", "较小排名写在前面"),
            ("1,10,37,51,52,53,54", "六个"),
            ("20-40 T10", "冲突"),
        ):
            with self.subTest(query=query):
                request = parse_cutoff("/查榜线 " + query)
                self.assertIn(hint, request.error)
                self.assertEqual(request.ranks, ())

        for query, ranks in (
            ("1,10,37", (1, 10, 37)),
            ("T37 T1 T10 T1", (1, 10, 37)),
            ("1-100", tuple(range(1, 101))),
        ):
            request = parse_cutoff("/查榜线 " + query)
            self.assertFalse(request.error)
            self.assertEqual(request.ranks, ranks)

    def test_pool_directory_includes_all_time_states_in_start_and_id_order(self):
        repo = Repository(catalog(gachas=(
            gacha(11, "已结束", start=NOW - 20, end=NOW),
            gacha(12, "刚开放", start=NOW, end=NOW + 10),
            gacha(13, "同刻开放", start=NOW, end=NOW + 20),
            gacha(14, "未开放", start=NOW + 1, end=NOW + 30),
            gacha(90, "日期未知", start=None, end=None),
        )))
        with patch("ournotes_bot.query.gacha_query.time.time", return_value=NOW):
            for query, expected in (
                ("", (13, 12)),
                ("列表", (14, 13, 12, 11, 90)),
                ("all", (14, 13, 12, 11, 90)),
                ("全部", (14, 13, 12, 11, 90)),
                ("当前", (13, 12)),
                ("最近", (13, 12)),
                ("历史", (11,)),
            ):
                with self.subTest(query=query):
                    answer = resolve_command(("/查卡池 " + query).strip(), repo).info
                    view = answer.views[0]
                    self.assertEqual(tuple(record.id for record in view.gacha_sheet.records), expected)
                    if len(expected) == 1:
                        self.assertEqual(view.layout, "detail")
                    else:
                        self.assertEqual(view.layout, "list")
                        commands = tuple(row.command for row in view.rows)
                        self.assertEqual(commands, tuple(f"/查卡池 {i}" for i in expected))


class TrackerRowClaimsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.feed = PublicFixture()
        self.feed.players = [
            {"score": 10_000 - rank, "playerData": {"id": str(rank), "name": f"观测{rank}"}}
            for rank in range(1, 102)
        ]
        self.restart()

    def restart(self):
        self.source = EventCutoffRepository(
            self.path, transport=self.feed, clock=lambda: self.feed.now, monotonic=lambda: self.feed.now
        )

    def query(self):
        result = resolve_command("/查榜线 100-100", SimpleNamespace(event_cutoffs=self.source)).cutoff
        return result.boards[0]

    def test_tracker_caps_scores_names_and_ids_at_same_hundredth_row(self):
        board = self.query()
        self.assertEqual((len(board.scores), len(board.player_ids), len(board.player_names)), (100, 100, 100))
        self.assertEqual((board.score(100), board.player_id(100), board.player_name(100)), (9900, "100", "观测100"))
        self.assertEqual((board.score(101), board.player_id(101), board.player_name(101)), (None, None, None))

    def test_untrusted_or_conflicting_score_hides_both_owner_fields(self):
        self.source.history = CutoffHistory(self.path / 'history.sqlite3', min_free_mb=0)
        for reason, headers in (
            ("unknown position", {"x-position-source": "unknown"}),
            ("expired", {"x-fetched-at": str(int(self.feed.now * 1000) - 700_000)}),
            ("history conflict", {}),
        ):
            with self.subTest(reason=reason):
                self.feed.now += 61
                self.feed.headers = headers
                with patch.object(self.source.history, "record", return_value="conflict" if not headers else "valid"):
                    board = self.query()
                self.assertEqual((board.score(100), board.player_id(100), board.player_name(100)), (None, None, None))

    def test_old_score_and_id_caches_gain_missing_fields_only_after_refresh(self):
        self.query()
        path = self.source._path("board:jp:1:1")
        for has_ids in (False, True):
            with self.subTest(has_ids=has_ids):
                document = json.loads(path.read_bytes())
                del document["payload"]["player_names"]
                if not has_ids:
                    del document["payload"]["player_ids"]
                path.write_text(json.dumps(document), encoding="utf8")
                self.restart()
                old = self.query()
                self.assertEqual(old.score(100), 9900)
                self.assertEqual(old.player_id(100), "100" if has_ids else None)
                self.assertIsNone(old.player_name(100))
                self.feed.now += 61
                current = self.query()
                self.assertEqual((current.score(100), current.player_id(100), current.player_name(100)),
                                 (9900, "100", "观测100"))
