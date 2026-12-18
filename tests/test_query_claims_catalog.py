"""Public query and data boundaries, using versioned or synthetic offline records."""

import hashlib
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from ournotes_bot.commands import resolve_command
from ournotes_bot.config import Settings
from ournotes_bot.data import Skill
from ournotes_bot.domain.public_queries import ArenaRequest, PublicQueryError
from ournotes_bot.natural_query.query_capabilities import CAPABILITIES
from ournotes_bot.query import entity_lexicon
from ournotes_bot.query.event_cutoff_query import parse_cutoff, parse_natural_cutoff
from ournotes_bot.sources.haneoka import catalog_access
from ournotes_bot.sources.haneoka.catalog import validate
from ournotes_bot.sources.haneoka.public_queries import PublicQueries
from ournotes_bot.sources.moenotes_events import SourceError
from ournotes_bot.sources.moenotes_open import OpenClient
from test_info_queries import Repository, catalog, person
import test_query_spec as query_fixture


class CatalogFieldClaimsTests(unittest.TestCase):
    setUp = query_fixture.QuerySpecificationTests.setUp

    def ask(self, text):
        with patch.object(self.parser, "_request", side_effect=AssertionError("local question called model")), \
             patch.object(self.parser._quota, "reserve", side_effect=AssertionError("local question reserved quota")):
            return self.parser.answer_with_outcome("/问 " + text, self.repo)

    def test_note_level_and_skill_source_follow_the_owning_catalog(self):
        skill = Skill("liveSkill", "合成演出", "夹具技能。")
        self.repo.cards = [replace(self.repo.cards[0], skills=(skill,), catalog={"detail_loaded": True})]
        self.repo.support_cards = [replace(self.repo.support_cards[0], skills=(replace(skill, kind="supportSkill"),),
                                           catalog={"detail_loaded": True})]
        for source, number, label in (("yume", "100001", "Project Yume"), ("haneoka", "100014", "Haneoka")):
            if source == "haneoka":
                fixture = Path(__file__).parent / "fixtures/haneoka_catalog.json"
                snapshot = json.loads(fixture.read_bytes())["snapshot"]
                self.repo.data_source = source
                self.repo.songs, self.repo.cards, self.repo.support_cards = validate(snapshot, 1100)[0]
            questions = (number + " HD Note", number + " EX 等级",
                         f"成员卡 {self.repo.cards[0].id} LIVE技能", f"SNAP {self.repo.support_cards[0].id} 支援技能")
            for question in questions:
                with self.subTest(source=source, question=question):
                    answer = self.ask(question)
                    self.assertEqual(answer.code.value, "success", answer.text)
                    self.assertIn("来源：" + label, answer.text)
            # Legacy catalogs enrich color/mission fields through the Haneoka traits adapter.
            traits = self.ask(number + "的颜色是什么")
            self.assertIn("来源：Haneoka", traits.text)
            self.assertNotIn("Haneoka 日服", traits.text)

    def test_omitted_difficulty_missing_chart_and_unknown_song_stay_distinct(self):
        all_levels = self.ask("100001等级")
        self.assertEqual(all_levels.code.value, "success", all_levels.text)
        self.assertIn("HARD：Lv.20", all_levels.text)
        self.assertIn("EXPERT：Lv.25", all_levels.text)
        for question, code, text in (
            ("100001 EZ 等级", "data_unavailable", "该难度暂无资料"),
            ("陌生歌曲 EX 等级", "unknown_entity", "未找到"),
        ):
            with self.subTest(question=question):
                result = self.ask(question)
                self.assertEqual(result.code.value, code, result.text)
                self.assertIn(text, result.text)

    def test_counts_deduplicate_across_pages_and_distinguish_zero_for_each_kind(self):
        for attr in ("songs", "cards", "support_cards"):
            seed = getattr(self.repo, attr)[0]
            records = [replace(seed, id=seed.id + i) for i in range(34)]
            setattr(self.repo, attr, records + [records[-1]])
        for term, unit in (("歌曲", "首"), ("成员卡", "张"), ("留影卡", "张")):
            with self.subTest(term=term):
                matches = self.ask("蓝色" + term + "有多少" + unit)
                self.assertEqual(matches.code.value, "success", matches.text)
                self.assertIn("34 " + unit, matches.text)
                empty = self.ask("黄色" + term + "有多少" + unit)
                self.assertEqual(empty.code.value, "empty", empty.text)
                self.assertIn("0 " + unit, empty.text)

    def test_changing_alias_bytes_or_path_changes_the_sha256_identity(self):
        path = Path(os.environ["OURNOTES_ALIAS_FILE"]).resolve()
        for target in (path, path.with_name("second.json")):
            with patch.dict(os.environ, {"OURNOTES_ALIAS_FILE": str(target)}):
                for raw in (b'{"card":{"a":"1"}}', b'{"card": {"a": "1"}}'):
                    target.write_bytes(raw)
                    expected = hashlib.sha256(str(target).encode() + b"\0" + raw).digest()
                    self.assertEqual(entity_lexicon.alias_version(), int.from_bytes(expected, "big"))

    def test_fenced_model_output_never_executes_a_query(self):
        question = "/问 展示迷星叫 EXPERT 完整谱面资料呀"
        output = '```json\n{"action":"call_tool","capability":"chart.get","arguments":{"query":"迷星叫","difficulty":"EXPERT"}}\n```'
        with patch.object(self.parser, "_request", return_value=output) as model:
            self.parser.answer(question, self.repo)
        state = self.parser.state_for(question)
        self.assertEqual((model.call_count, state.repairs, state.tool_executions), (1, 0, 0))
        self.assertEqual(state.final_code.value, "invalid_output")

    def test_omitted_filter_arrays_equal_explicit_empty_arrays(self):
        from ournotes_bot.natural_query.query_validation import validate_capability_action
        from ournotes_bot.query.song_query import parse_filter

        for name, question, args, optional in (
            ("song.search", "蓝色的歌曲", {"colors": [2]}, ("missions",)),
            ("song.search", "纯JUST的歌曲", {"mission_mode": "pure", "missions": ["JUST"]}, ("colors",)),
            ("member_card.search", "蓝色成员卡", {"colors": [2]},
             ("rarities", "live_categories", "gekisou_categories", "tags", "characters", "bands")),
            ("support_card.search", "EX SNAP有哪些", {"rarities": [10]},
             ("colors", "live_categories", "gekisou_categories", "characters", "bands")),
        ):
            with self.subTest(name=name, question=question):
                results = []
                for defaults in ({}, dict.fromkeys(optional, [])):
                    action = {"action": "call_tool", "capability": name, "arguments": {"query": "", **args, **defaults}}
                    checked = validate_capability_action(action, CAPABILITIES[name], question,
                                                         self.repo, allow_empty_subject=True)
                    self.assertIsNotNone(checked.spec, checked.invalid_fields)
                    results.append(checked.spec)
                self.assertEqual(results[0], results[1])
                if name == "song.search":
                    parsed = parse_filter(results[0].song_query, self.repo, force=True)
                    for key in optional:
                        self.assertEqual(getattr(parsed, key), ())
                else:
                    expected = {"type"} if "colors" in args else {"rarity"}
                    self.assertEqual({k for k, _ in results[0].card_request.filters.conditions()}, expected)

    def test_model_skill_types_and_keywords_must_be_grounded_independently(self):
        from ournotes_bot.natural_query.query_validation import validate_capability_action

        name = "member_card.search"
        for kind, word in (("leader", "队长"), ("live", "LIVE"), ("gekisou", "激奏")):
            args = {"query": "", "skill_query": "得分提升", "skill_kind": kind}
            action = {"action": "call_tool", "capability": name, "arguments": args}
            for question, expected in ((word+"技能得分提升的成员卡", True), ("技能得分提升的成员卡", False),
                                       (word+"技能回复的成员卡", False)):
                with self.subTest(kind=kind, question=question):
                    checked = validate_capability_action(action, CAPABILITIES[name], question, self.repo,
                                                         allow_empty_subject=True)
                    self.assertEqual(checked.spec is not None, expected, checked)

    def test_double_bounds_exclusions_and_two_song_questions_cannot_be_narrowed_by_the_model(self):
        from ournotes_bot.natural_query.query_validation import validate_capability_action

        for question, args in (
            ("蓝色至少25级并且低于27级的歌曲", {"colors": [2], "level_operator": "gte", "level": 25}),
            ("蓝色25至27级的歌曲", {"colors": [2]}), ("蓝色而且排除红色的歌曲", {"colors": [2]}),
            ("不是红色的歌", {"colors": [2]}),
        ):
            action = {"action": "call_tool", "capability": "song.search", "arguments": {"query": "", **args}}
            result = validate_capability_action(action, CAPABILITIES["song.search"], question, self.repo,
                                                allow_empty_subject=True)
            self.assertIsNone(result.spec, question)
            self.assertEqual(result.code.value, "invalid_arguments", question)
        for question in ("迷星叫和合成乙 EXPERT", "100001 / 100002 EXPERT"):
            for proposed in ("迷星叫", "合成乙"):
                action = {"action": "call_tool", "capability": "chart.get",
                          "arguments": {"query": proposed, "difficulty": "EXPERT"}}
                result = validate_capability_action(action, CAPABILITIES["chart.get"], question, self.repo)
                self.assertIsNone(result.spec)
                self.assertEqual(result.code.value, "ambiguous", (question, proposed))

    def test_song_names_matching_color_difficulty_or_comparison_still_resolve_as_names(self):
        for name in ("蓝色", "EX", "至少", "红色EX以上", "至少25级"):
            with self.subTest(name=name):
                self.repo.songs[0] = replace(self.repo.songs[0], title=name, titles=(name,), localized={})
                result = self.ask(name + " HD Note")
                self.assertEqual(result.code.value, "success", result.text)
                self.assertIn(name + "（ID 100001）", result.text)
                self.assertIn("HARD：0 Notes", result.text)

    def test_model_cannot_smuggle_direct_commands_or_raw_query_parameters(self):
        from ournotes_bot.natural_query.query_validation import validate_capability_action

        for name, question in (("song.search", "蓝色的歌"), ("member_card.search", "蓝色成员卡"),
                               ("support_card.search", "蓝色留影卡")):
            for extra in ("song_query", "card_query", "command"):
                with self.subTest(capability=name, extra=extra):
                    args = {"query": "", "colors": [2], extra: "/查曲 全部"}
                    action = {"action": "call_tool", "capability": name, "arguments": args}
                    checked = validate_capability_action(action, CAPABILITIES[name], question, self.repo,
                                                         allow_empty_subject=True)
                    self.assertIsNone(checked.spec)
                    self.assertIn(extra, checked.invalid_fields)


class CatalogDirectoryAndSourceClaimsTests(unittest.TestCase):
    def test_character_directory_orders_band_then_member_order_then_id(self):
        people = (person(7, "四宫宁月", band="乙", order=1), person(4, "峰月律", order=2),
                  person(8, "丙", order=2), person(9, "甲", order=1))
        repo = Repository(catalog(characters=people))
        directory = resolve_command("/查角色", repo).info
        self.assertEqual([row.command for row in directory.views[0].rows],
                         ["/查角色 9", "/查角色 4", "/查角色 8", "/查角色 7"])
        choices = resolve_command("/查角色 月", repo).info
        self.assertIn("角色候选", choices.text)
        self.assertEqual([row.command for row in choices.views[0].rows], ["/查角色 4", "/查角色 7"])

    def test_explicit_total_region_event_and_table_ignore_legacy_numeric_flag(self):
        direct = parse_cutoff("/查榜线 hk id1 总榜 20-40")
        local = parse_natural_cutoff("查榜线 hk id1 总榜 20-40")
        self.assertEqual(direct, local)
        self.assertEqual((direct.error, direct.server, direct.event_id, direct.board_scope, direct.mode, direct.ranks),
                         ("", "tw", "1", "total", "range", tuple(range(20, 41))))
        self.assertFalse(direct.numeric_only)
        self.assertEqual(parse_cutoff("/查榜线 hk id1 总榜 20-40 仅数值"), direct)
        self.assertEqual(parse_natural_cutoff("查榜线 hk id1 总榜 20-40 仅数值"), direct)

    def test_source_default_and_cache_ttl_allow_explicit_override(self):
        with patch.dict(os.environ, {}, clear=True), patch("ournotes_bot.config.load_dotenv"):
            settings = Settings.from_env()
            self.assertEqual((settings.data_source, settings.cache_ttl_hours), ("haneoka", 0.5))
            os.environ["OURNOTES_DATA_SOURCE"] = "yume"
            os.environ["OURNOTES_CACHE_TTL_HOURS"] = "6"
            settings = Settings.from_env()
            self.assertEqual((settings.data_source, settings.cache_ttl_hours), ("yume", 6.0))

    def test_token_replacement_at_same_path_changes_next_access_request(self):
        access = b'{"version":1,"group":"fixture"}'
        with tempfile.TemporaryDirectory() as folder, patch.object(catalog_access, "authorized_get",
                                                                  return_value=(access, {})) as fetch:
            path = Path(folder) / "synthetic-token"
            for value in ("first-fixture", "second-fixture"):
                path.write_text(value, encoding="ascii")
                catalog_access.check_access(path)
            self.assertEqual([item.args[-1] for item in fetch.call_args_list],
                             ["first-fixture", "second-fixture"])

    def test_open_not_found_keeps_region_and_challenge_and_minute_limit_is_shared(self):
        transport = Mock(return_value=(b'{"players":[]}', {}))
        client = OpenClient("fixture", transport=transport, monotonic=lambda: 10)
        for i in range(100):
            client.get(("jp", "tw", "kr", "en")[i % 4], "7", 12)
        with self.assertRaises(SourceError) as limited:
            client.get("jp", "9", 12)
        self.assertEqual(limited.exception.code, "minute_limit")
        self.assertEqual(transport.call_count, 100)

        transport = Mock(side_effect=SourceError("not_found"))
        client = OpenClient("fixture", transport=transport, monotonic=lambda: 10)
        with self.assertRaises(SourceError) as missing:
            client.get("tw", "37", 12)
        self.assertEqual(missing.exception.code, "not_found")
        paths = [call.args[0].split("/moenotes/")[1] for call in transport.call_args_list]
        self.assertEqual(paths, ["tw/event/challenge-ranking?challengeMusicId=37"])

    def test_arena_refuses_more_than_100_positions_in_request_or_response(self):
        data = {"region": "jp", "seasonId": "1", "bandId": "1", "start": 1, "end": 100,
                "rows": [{"rank": 1, "point": 0}] * 101}
        valid = {**data, "rows": [{"rank": 1, "point": 19, "name": "sample"}]}
        fetch = Mock(side_effect=[(200, json.dumps(obj).encode(), {}) for obj in (data, valid)])
        source = PublicQueries(fetch=fetch, clock=lambda: 2000)
        with self.assertRaises(PublicQueryError):
            source.board(ArenaRequest(band=1, mode="榜单", first=1, last=101), 1)
        fetch.assert_not_called()
        with self.assertRaises(PublicQueryError):
            source.board(ArenaRequest(band=1, mode="榜单", first=1, last=100), 1)
        fetch.assert_called_once()
        retry = source.board(ArenaRequest(band=1, mode="榜单", first=1, last=100), 1)
        self.assertEqual(json.loads(retry.body)["rows"][0]["point"], 19)
        self.assertEqual(fetch.call_count, 2)

    def test_bad_arena_refresh_preserves_the_last_good_time_and_recovers_on_next_query(self):
        for mode, ttl, thresholds in (("榜单", 60, ()), ("人数", 1800, (0,))):
            with self.subTest(mode=mode):
                request = ArenaRequest(band=1, mode=mode)
                valid = {"region": "jp", "seasonId": "1", "bandId": "1", "observedAtMs": 1000,
                         "serverTimeMs": 2000, "rows": [{"rank": 1, "point": 7, "name": "sample"}],
                         "tiers": [{"threshold": 0, "count": 5}]}
                bad = {**valid, "stale": "false"}
                recovered = {**valid, "observedAtMs": 1500}
                fetch = Mock(side_effect=[(200, json.dumps(row).encode(), {}) for row in (valid, bad, recovered)])
                now = 2000
                source = PublicQueries(fetch=fetch, clock=lambda: now)
                first = source.board(request, 1, thresholds)
                now += ttl - 0.01
                hit = source.board(request, 1, thresholds)
                self.assertEqual(hit.fetched_at, first.fetched_at)
                self.assertAlmostEqual(hit.age_seconds, 1 + ttl - 0.01)
                fetch.assert_called_once()
                now = 2000 + ttl
                with self.assertRaises(PublicQueryError) as err:
                    source.board(request, 1, thresholds)
                self.assertEqual(err.exception.status, "invalid_source")
                cached = source.cache[first.resource]
                self.assertEqual((cached.fetched_at, json.loads(cached.body)), (2000, valid))
                healthy = source.board(request, 1, thresholds)
                self.assertEqual((healthy.fetched_at, healthy.observed_ms, fetch.call_count), (now, 1500, 3))

    def test_concurrent_reads_coalesce_by_path_without_sharing_a_callers_projection(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        first, release = Event(), Event()
        calls = []

        def fetch(url, limit, timeout):
            calls.append(url)
            if url.endswith('/shared'):
                first.set()
                self.assertTrue(release.wait(5))
            return 200, b'{"value":1}', {}

        source = PublicQueries(fetch=fetch, clock=lambda: 2000)
        with ThreadPoolExecutor(3) as threads:
            owner = threads.submit(source.read, '/shared', project=lambda raw, data: ('en', data.pop('value')))
            self.assertTrue(first.wait(5))
            try:
                waiter = threads.submit(source.read, '/shared', project=lambda raw, data: ('tw', data['value']))
                other = threads.submit(source.read, '/another')
                self.assertEqual(other.result(timeout=3).resource, '/another')
            finally:
                release.set()
            self.assertEqual(owner.result(), ('en', 1))
            self.assertEqual(waiter.result(), ('tw', 1))
        self.assertEqual(len(calls), 2)
        self.assertFalse(source.pending)

    def test_arena_batch_stops_new_transfers_on_rate_limit_or_cancellation(self):
        from threading import Event
        from ournotes_bot.domain.query_cancellation import thread_cancel_event

        requests = [ArenaRequest(region='jp', band=b, mode='榜单', first=p, last=p+99)
                    for p in (1, 101, 401, 901) for b in range(1, 6)]
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                stop = Event()

                def fetch(url, limit, timeout):
                    self.assertGreater(timeout, 0)
                    self.assertLessEqual(timeout, 25)
                    if cancel:
                        stop.set()
                        return 502, b'', {}
                    return 429, b'', {'retry-after': '60'}

                transport = Mock(side_effect=fetch)
                source = PublicQueries(fetch=transport, clock=lambda: 2000)
                token = thread_cancel_event.set(stop)
                try:
                    pages = source.board_pages(requests, 2)
                finally:
                    thread_cancel_event.reset(token)
                self.assertEqual(len(pages), 20)
                self.assertTrue(1 <= transport.call_count <= 3)
                self.assertFalse(source.pending)
                code = 'data_unavailable' if cancel else 'rate_limited'
                self.assertTrue(all(isinstance(p, PublicQueryError) and p.status == code for p in pages.values()))

    def test_arena_recovers_after_wrong_release_or_malformed_directory(self):
        identity = dict(server="jp", releaseId="r-" + "e" * 20, sourceId="fixture")
        release = dict(schema="haneoka-resource-release-identity-v1", **identity)
        season = dict(seasonId=1, title="sample", startAt=100, endAt=200, leagues=[])
        arena = dict(schema="haneoka-arena-v1", identity=identity, entries={"1": season})
        fixtures = (dict(release, server="intl"), release, dict(arena, entries=[]), arena)
        fetch = Mock(side_effect=[(200, json.dumps(obj).encode(), {}) for obj in fixtures])
        source = PublicQueries(fetch=fetch, clock=lambda: 2000)
        for expected_reads in (1, 3):
            with self.assertRaises(PublicQueryError) as err:
                source.arena("jp")
            self.assertEqual(err.exception.status, "invalid_source")
            self.assertEqual(fetch.call_count, expected_reads)
        snapshot = source.arena("jp")
        self.assertEqual((snapshot.game_region, snapshot.source_id, fetch.call_count), ("jp", "fixture", 4))
        paths = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual(paths[0], paths[1])
        self.assertEqual(paths[2], paths[3])

    def test_default_continuation_expires_at_ten_minutes_without_sliding_on_read(self):
        from ournotes_bot.query.continuation import ContextStore

        now = 1000
        store = ContextStore(clock=lambda: now)
        key = ("qq", "group", "user")
        ticket = store.begin(key)
        context = object()
        self.assertTrue(store.commit(ticket, context, confirmed=True))
        now += 599.999
        self.assertIs(store.get(key), context)
        now = 1600
        self.assertIsNone(store.get(key))
        self.assertFalse(store.active(ticket))

    def test_live_event_cutoffs_enforce_both_freshness_boundaries(self):
        from ournotes_bot.sources.haneoka.event_cutoffs import HaneokaEventCutoffRepository
        from test_haneoka_cutoffs import Fixture

        for age, freshness, score in ((120000, "fresh", 100), (120001, "stale", 100),
                                      (600000, "stale", 100), (600001, "stale", None)):
            with self.subTest(age_ms=age), tempfile.TemporaryDirectory() as folder:
                feed = Fixture()
                feed.fetched -= age
                source = HaneokaEventCutoffRepository(Path(folder), transport=feed,
                                                      clock=lambda: feed.now, monotonic=lambda: feed.now)
                event = source.event("jp", source.deadline())
                board = source.board(event, event.songs[0], source.deadline())
                self.assertEqual((board.freshness, board.score(1)), (freshness, score))

    def test_activity_directory_orders_by_start_and_id_before_undated(self):
        from test_info_queries import NOW, activity
        activities = (activity(11, "早", start=NOW - 2), activity(20, "缺日期", start=None, end=None),
                      activity(12, "同刻甲", start=NOW - 1), activity(17, "同刻乙", start=NOW - 1))
        repo = Repository(catalog(activities=activities))
        for command in ("/查活动 全部", "/查活动 列表", "/查活动ALL"):
            rows = resolve_command(command, repo).activity.views[0].rows
            self.assertEqual([row.command for row in rows], ["/查活动 17", "/查活动 12", "/查活动 11", "/查活动 20"])

    def test_cutoff_provider_switch_and_failed_refresh_keep_one_complete_snapshot(self):
        from ournotes_bot.sources.haneoka.event_cutoffs import HaneokaEventCutoffRepository
        from test_haneoka_cutoffs import Fixture

        feed = Fixture()
        provider = None

        def transport(url, timeout):
            raw, headers = feed(url, timeout)
            body = json.loads(raw)
            if "rows" in body and provider:
                body["provider"] = provider
            return json.dumps(body).encode(), headers

        with tempfile.TemporaryDirectory() as folder:
            source = HaneokaEventCutoffRepository(Path(folder), transport=transport,
                                                  clock=lambda: feed.now, monotonic=lambda: feed.now)
            event = source.event("jp", source.deadline())
            song = event.songs[0]
            def board():
                return source.board(event, song, source.deadline())
            first = board()
            self.assertEqual((first.time_kind, first.raw_ranks), ("tracker_observed_via_haneoka", (None,) * 3))
            provider = "official"
            feed.now += 61
            official = board()
            self.assertEqual((official.time_kind, official.contract_version),
                             ("official_observed_via_haneoka", "haneoka:challenge-ranking/2"))
            provider = "moenotes"
            feed.now += 61
            feed.fetched -= 1000
            feed.rows = [{"rank": 1, "score": 7}, None]
            bridge = board()
            self.assertEqual((bridge.provider, bridge.time_kind, bridge.scores, bridge.raw_ranks),
                             ("moenotes", "bridge_fetched_via_haneoka", (7, None), (None, None)))
            feed.now += 61
            feed.failure = True
            fallback = board()
            self.assertEqual((fallback.provider, fallback.time_kind, fallback.scores, fallback.fetched_ms),
                             (bridge.provider, bridge.time_kind, bridge.scores, bridge.fetched_ms))

    def test_pre_provider_disk_cache_cannot_infer_raw_ranks_from_row_positions(self):
        from ournotes_bot.sources.haneoka.event_cutoffs import HaneokaEventCutoffRepository, decode_board, event_identity
        from ournotes_bot.sources.moenotes_events import _Entry
        from test_haneoka_cutoffs import Fixture

        with tempfile.TemporaryDirectory() as folder:
            feed = Fixture()
            source = HaneokaEventCutoffRepository(Path(folder), transport=feed,
                                                  clock=lambda: feed.now, monotonic=lambda: feed.now)
            event = source.event("jp", source.deadline())
            song = event.songs[0]
            wire, _ = feed("https://fixture.invalid/api/v1/game/records/jp/events/1/challenges/11/ranking", 1)
            payload = decode_board(json.loads(wire), event, song)
            for field in ("provider", "snapshot_id", "display_ranks", "value_states", "observed_ms", "normalization_version"):
                payload.pop(field)
            ident = event_identity(event)
            digest = hashlib.sha256(json.dumps(ident[:4] + ident[5:]).encode()).hexdigest()
            old_key = f"board:jp:1:11:{digest}:avatar-v2"
            source._save(old_key, _Entry(payload, source._time_headers(payload), feed.now, feed.now))
            original = source._path(old_key).read_bytes()
            source.transport = Mock(side_effect=AssertionError("new fetch hides legacy read"))
            board = source.board(event, song, source.deadline())
            self.assertEqual((board.scores, board.raw_ranks, board.time_kind),
                             ((100, None, 0), (None, None, None), "tracker_observed_via_haneoka"))
            self.assertEqual(source._path(old_key).read_bytes(), original)

    def test_unknown_skill_mechanic_is_unconfirmed_without_model_generation(self):
        from ournotes_bot.ai_client import AIClient
        from ournotes_bot.sources.haneoka.haneoka_members import parse, UNKNOWN
        from test_haneoka_members import HaneokaMemberTests

        fixture = HaneokaMemberTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        skill = fixture.saved["documents"]["skills"]["7"]
        with patch.object(AIClient, "request", side_effect=AssertionError("model must not generate effects")) as model:
            known = parse(fixture.saved).summaries["51"]
            self.assertIn("120", known[1][0])
            skill["effects"][0]["triggerType"] = 999
            unknown = parse(fixture.saved).summaries["51"]
            self.assertEqual(unknown[1], UNKNOWN)
            self.assertEqual(unknown[0], known[0])
            model.assert_not_called()

    def test_legacy_board_positional_fields_and_new_defaults(self):
        from ournotes_bot.sources.moenotes_events import BoardSnapshot, EventSong

        song = EventSong("fixture", "1", "fixture")
        values = (song, (0,), 1000, 1100, 1200, 0.1, "status", ("note",), (0,), "quality",
                  ("123",), ("user",), "legacy", "legacy_time", "legacy_contract", (None,), 1300)
        board = BoardSnapshot(*values)
        old_names = ("song", "scores", "fetched_ms", "server_ms", "received_ms", "age_seconds", "status",
                     "notes", "observed_scores", "quality", "player_ids", "player_names", "source", "time_kind",
                     "contract_version", "player_details", "http_date_ms")
        self.assertEqual(tuple(getattr(board, name) for name in old_names), values)
        self.assertEqual((board.display_ranks, board.raw_ranks, board.value_states, board.provider,
                          board.snapshot_id, board.normalization_version, board.freshness, board.error_code,
                          board.game_region, board.observed_ms), ((), (), (), None, None, "legacy/1", "unknown", None, None, None))

    def test_declared_song_and_card_model_filter_values(self):
        song = CAPABILITIES["song.search"]
        for op in ("eq", "gte", "gt", "lte", "lt"):
            for difficulty in ("EASY", "NORMAL", "HARD", "EXPERT", "ALL"):
                args = dict(query="", level_operator=op, level=25, difficulty=difficulty,
                            colors=[1, 2, 3, 4, 5], integer_level=True,
                            mission_mode="exact", missions=["JUST", "COMBO", "LUCK"])
                self.assertEqual(song.invalid_fields(args), (), (op, difficulty))
        self.assertIn("level_operator", song.invalid_fields(dict(level_operator="between", level=25)))
        self.assertIn("missions", song.invalid_fields(dict(missions=["future"])))
        for name, rarities, invalid in (("member_card.search", [2, 3, 4, 20], 10),
                                        ("support_card.search", [2, 3, 4, 10], 20)):
            cap = CAPABILITIES[name]
            self.assertEqual(cap.invalid_fields(dict(rarities=rarities, gekisou_categories=["JUST","COMBO","LUCK"])), ())
            self.assertIn("rarities", cap.invalid_fields(dict(rarities=[invalid])))

    def test_static_jp_catalog_and_public_snapshot_show_respective_clock_offsets(self):
        from ournotes_bot.domain.public_queries import PublicSnapshot
        from ournotes_bot.query.public_queries import quality_lines
        from test_info_queries import activity, gacha

        repo = Repository(catalog(gachas=(gacha(7, "卡池", start=86400, end=172800),),
                                  activities=(activity(8, "活动", start=86400, end=172800),)))
        for command in ("/查卡池 7", "/查活动 8"):
            result = resolve_command(command, repo)
            text = (result.info or result.activity).text
            self.assertIn("1970-01-02 09:00", text)
            self.assertIn("UTC+9", text)
        snapshot = PublicSnapshot(b"{}", 86400, "fixture", observed_ms=86400000, server_ms=86400000)
        labels = quality_lines(snapshot)
        self.assertIn("来源观测：1970-01-02 08:00:00", labels)
        self.assertIn("本机接收：1970-01-02 08:00:00", labels)
        self.assertTrue(any("北京时间 UTC+8" in label for label in labels))

    def test_current_activity_commands_select_region_and_display_both_challenge_ids(self):
        from types import SimpleNamespace
        from test_info_queries import CurrentSource, NOW
        from ournotes_bot.sources.moenotes_events import EventSnapshot, EventSong

        for command, internal in (("jp", "jp"), ("hk", "tw"), ("kr", "kr"), ("en", "en")):
            event = EventSnapshot(internal, "42", "合成活动", "nowOn", (NOW-100)*1000, (NOW+100)*1000,
                                  (EventSong("8", "888", "曲名", collect_status="collecting"),), source="haneoka")
            feed = CurrentSource(event)
            repo = SimpleNamespace(event_cutoffs=feed, capture_catalog=lambda: catalog())
            result = resolve_command("/查活动 " + command + " 当前", repo).activity
            self.assertEqual(feed.calls, [internal])
            self.assertEqual(result.status, "success")
            for expected in ("合成活动", "活动 ID 42", "进行中", "开始：", "结束：", "歌曲 ID 888", "挑战 ID 8"):
                self.assertIn(expected, result.text)

    def test_catalog_freshness_rechecked_on_capture_at_configured_boundary(self):
        from test_haneoka_catalog import CatalogTests

        fixture = CatalogTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        repo = fixture.main_repo()
        repo.cache_ttl_hours = 0.5
        repo.load(refresh=True)
        fresh = repo.capture_catalog()
        self.assertEqual(fresh.cache_state, "fresh")
        checked = fixture.now
        count = fixture.fetch.call_count
        fixture.now = checked + 1799.999
        self.assertEqual(repo.capture_catalog().cache_state, "fresh")
        fixture.now = checked + 1800
        self.assertEqual(repo.capture_catalog().cache_state, "stale")
        self.assertEqual(fixture.fetch.call_count, count)
        self.assertEqual(fresh.cache_state, "fresh")

class ModelBoundaryClaimsTests(unittest.TestCase):
    def setUp(self):
        from test_query_refactor import QueryRefactorTests
        QueryRefactorTests.setUp(self)

    def test_repair_stops_at_midquery_quota_and_same_question_recovers(self):
        from ournotes_bot.ai_query import AIQueryParser

        parser = AIQueryParser(self.settings)
        question = "/问 展示迷星叫 EXPERT 完整谱面资料"
        invalid = {"action": "call_tool", "capability": "chart.get",
                   "arguments": {"query": "迷星叫", "difficulty": "MASTER"}}
        valid = {**invalid, "arguments": {"query": "迷星叫", "difficulty": "EXPERT"}}
        with patch.object(parser._quota, "reserve", side_effect=(True, False, True)) as reserve, \
                patch.object(parser, "_request", side_effect=(invalid, valid)) as model:
            first = parser.answer_with_outcome(question, self.repo)
            self.assertEqual(first.code.value, "quota_exhausted")
            self.assertIn("额度已用完", first.text)
            self.assertEqual((model.call_count, reserve.call_count, first.state.tool_executions), (1, 2, 0))
            recovered = parser.answer_with_outcome(question, self.repo)
            self.assertEqual(recovered.code.value, "success")
            self.assertIn("768 Notes", recovered.text)
            cached = parser.answer_with_outcome(question, self.repo)
            self.assertEqual(cached.text, recovered.text)
            self.assertEqual((model.call_count, reserve.call_count, cached.state.model_calls), (2, 3, 0))

    def test_cache_hit_and_debug_command_leave_the_real_quota_file_unchanged(self):
        from ournotes_bot.ai_query import AIQueryParser
        from ournotes_bot.commands import handle_command
        from ournotes_bot.ai_client import AIClient

        parser = AIQueryParser(self.settings)
        question = "/问 展示迷星叫 EXPERT 完整谱面资料"
        valid = {"action": "call_tool", "capability": "chart.get",
                 "arguments": {"query": "迷星叫", "difficulty": "EXPERT"}}
        with patch.object(parser, "_request", return_value=valid) as model, \
                patch.object(AIClient, "request", side_effect=AssertionError("debug called model")):
            self.assertIn("768 Notes", parser.answer(question, self.repo))
            original = self.settings.ai_quota_file.read_bytes()
            self.assertEqual(json.loads(original)["used"], 1)
            self.assertIn("768 Notes", parser.answer(question, self.repo))
            self.assertIn("成功 API 调用", handle_command("/调试数据", self.repo))
            self.assertEqual(self.settings.ai_quota_file.read_bytes(), original)
            model.assert_called_once()

    def test_provider_5xx_takes_one_http_attempt_per_question_and_never_caches_failure(self):
        from urllib.error import HTTPError
        from ournotes_bot.ai_query import AIQueryParser

        question = "/问 展示迷星叫 EXPERT 完整谱面资料"
        parser = AIQueryParser(self.settings)
        for status in (500, 501, 502, 503, 504, 599):
            with self.subTest(status=status), patch("ournotes_bot.ai_client.urlopen",
                         side_effect=HTTPError("https://fixture.invalid", status, "fixture", {}, None)) as http:
                result = parser.answer_with_outcome(question, self.repo)
                self.assertEqual((result.code.value, result.state.model_calls, result.state.tool_executions),
                                 ("temporary_failure", 1, 0))
                http.assert_called_once()

    def test_success_and_deterministic_failure_invalidate_on_each_catalog_or_alias_change(self):
        from itertools import cycle
        from ournotes_bot.ai_query import AIQueryParser

        parser = AIQueryParser(self.settings)
        success = "/问 展示迷星叫 EXPERT 完整谱面资料"
        reject = "/问 帮我分析高松灯相关的成员卡内容"
        good = {"action": "call_tool", "capability": "chart.get",
                "arguments": {"query": "迷星叫", "difficulty": "EXPERT"}}
        bad = {"action": "reject", "reason": "unsupported"}
        alias = Path(self.temp.name) / "aliases.json"
        alias.write_text('{"song":{}}', encoding="utf-8")
        def skill_index_ready():
            self.repo.cards = [replace(c, skills=(Skill("liveSkill", "fixture", "fixture"),)) for c in self.repo.cards]
            self.assertTrue(self.repo.member_skill_index_ready())
        self.assertFalse(self.repo.member_skill_index_ready())
        changes = (
            ("initial queries", lambda: None),
            ("cached_at", lambda: self.repo.metadata.update(cached_at="new")),
            ("data_version", lambda: self.repo.metadata.update(data_version="r-next")),
            ("song count", lambda: self.repo.songs.append(replace(self.repo.songs[0], id=500, title="曲二", titles=("曲二",)))),
            ("member count", lambda: self.repo.cards.append(replace(self.repo.cards[0], id=501))),
            ("SNAP count", lambda: self.repo.support_cards.append(replace(self.repo.support_cards[0], id=502))),
            ("skill index", skill_index_ready),
            ("alias content", lambda: alias.write_text('{"song":{"曲别名":"100001"}}', encoding="utf-8")),
        )
        with patch.dict(os.environ, {"OURNOTES_ALIAS_FILE": str(alias)}), \
                patch.object(parser, "_request", side_effect=cycle((good, bad))) as model:
            for i, (dimension, change) in enumerate(changes, 1):
                with self.subTest(dimension=dimension):
                    change()
                    for _ in range(2):
                        self.assertEqual(parser.answer_with_outcome(success, self.repo).code.value, "success")
                        self.assertEqual(parser.answer_with_outcome(reject, self.repo).code.value, "unsupported")
                    self.assertEqual(model.call_count, 2*i)

    def test_debug_logs_and_persisted_metrics_exclude_query_identity_key_and_model_payload(self):
        import io
        import logging
        from ournotes_bot.ai_query import AIQueryParser

        markers = ("问句PRIVATEZZ123", "userPRIVATEZZ456", "groupPRIVATEZZ789",
                   "keyPRIVATEZZabc", "responsePRIVATEZZdef")
        parser = AIQueryParser(replace(self.settings, ai_api_key=markers[3]))
        sink = io.StringIO()
        handler = logging.StreamHandler(sink)
        root = logging.getLogger()
        previous = root.level
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, previous)
        from ournotes_bot.domain.query_policy import CURRENT_QUERY_SCOPE
        from unittest.mock import MagicMock
        question = "/问 " + markers[0]
        token = CURRENT_QUERY_SCOPE.set(("fixture-instance", markers[1], markers[2]))
        self.addCleanup(CURRENT_QUERY_SCOPE.reset, token)
        response = MagicMock()
        model_payload = {"action": "invalid", "payload": markers[4]}
        response.__enter__.return_value.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps(model_payload)}}]}).encode()
        with patch("ournotes_bot.ai_client.urlopen", return_value=response) as http:
            outcome = parser.answer_with_outcome(question, self.repo)
        self.assertEqual(outcome.code.value, "invalid_output")
        http.assert_called_once()
        wire = http.call_args.args[0]
        self.assertEqual(wire.get_header("Authorization"), "Bearer " + markers[3])
        self.assertIn(markers[0], str(json.loads(wire.data)["messages"]))
        metrics = parser._metrics.path.read_text(encoding="utf-8")
        self.assertIn("ask_total", metrics)
        logged = sink.getvalue()
        for secret in markers:
            self.assertNotIn(secret, metrics)
            self.assertNotIn(secret, logged)

    def test_cache_lock_remains_available_during_model_executor_and_rendering(self):
        from concurrent.futures import ThreadPoolExecutor
        from ournotes_bot.ai_query import AIQueryParser
        from ournotes_bot.application.replies import prepare_reply
        from ournotes_bot.rendering.readable_pages import ImagePart

        parser = AIQueryParser(self.settings)
        seen = []
        cap = CAPABILITIES["chart.get"]
        with ThreadPoolExecutor(max_workers=1) as other:
            def probe(stage):
                def take_lock():
                    acquired = parser._agent._lock.acquire(blocking=False)
                    if acquired:
                        parser._agent._lock.release()
                    return acquired
                self.assertTrue(other.submit(take_lock).result(timeout=3), stage)
                seen.append(stage)
            def model(*args):
                probe("model")
                return {"action": "call_tool", "capability": "chart.get",
                        "arguments": {"query": "迷星叫", "difficulty": "EXPERT"}}
            def executor(spec, repo):
                probe("executor")
                return cap.executor(spec, repo)
            def render(cards, *args, **kwargs):
                probe("render")
                return ((ImagePart(b"fixture-image", 0, 1),), tuple(cards), ((0, len(cards)),))
            with patch.dict(CAPABILITIES, {"chart.get": replace(cap, executor=executor)}), \
                    patch.object(parser, "_request", side_effect=model):
                self.assertIn("768 Notes", parser.answer("/问 展示迷星叫 EXPERT 完整谱面资料", self.repo))
            with patch("ournotes_bot.rendering.catalog_layout.render_list", side_effect=render):
                reply = prepare_reply("/问 tmr的支援卡有哪些", self.repo, parser)
                self.assertEqual(reply.image, b"fixture-image")
            self.assertEqual(seen, ["model", "executor", "render"])

    def test_each_deterministic_model_terminal_has_a_bounded_cache_lifetime(self):
        from ournotes_bot.ai_query import AIQueryParser
        from ournotes_bot.natural_query.query_agent import AgentState, TerminalOutcome, TERMINAL_CACHE_TTL_SECONDS
        from ournotes_bot.natural_query.query_validation import OutcomeCode

        agent = AIQueryParser(self.settings)._agent
        for code in (OutcomeCode.UNSUPPORTED, OutcomeCode.UNKNOWN_ENTITY,
                     OutcomeCode.AMBIGUOUS, OutcomeCode.INVALID_ARGUMENTS):
            with self.subTest(code=code):
                now = 1000
                agent.clock = lambda: now
                question = "fixture-" + code.value
                agent._finish_model_terminal(AgentState(question, now, now + 30, parse_origin="model"),
                                             TerminalOutcome(code, "fixture"))
                now += TERMINAL_CACHE_TTL_SECONDS - 0.001
                self.assertEqual(agent._cache_get(question).code, code)
                now = 1000 + TERMINAL_CACHE_TTL_SECONDS
                self.assertIsNone(agent._cache_get(question))

    def test_concurrent_queries_charge_and_record_once_per_real_attempt(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from ournotes_bot.ai_query import AIQueryParser

        parser = AIQueryParser(self.settings)
        ready = Barrier(4)
        def provider(*args):
            ready.wait(timeout=5)
            return {"action": "reject", "reason": "unsupported"}
        questions = ["/问 帮我分析高松灯相关的成员卡内容" + "呀"*i for i in range(4)]
        with patch.object(parser, "_request", side_effect=provider) as model, ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(lambda question: parser.answer_with_outcome(question, self.repo), questions))
        self.assertEqual([outcome.code.value for outcome in outcomes], ["unsupported"]*4)
        self.assertEqual(model.call_count, 4)
        self.assertEqual(json.loads(self.settings.ai_quota_file.read_bytes())["used"], 4)
        bucket = next(iter(json.loads(parser._metrics.path.read_bytes())["days"].values()))
        self.assertEqual((bucket["ask_total"], bucket["outcome_unsupported"]), (4, 4))

class CatalogRefreshClaimsTests(unittest.TestCase):
    def test_immediate_catalog_refresh_returns_to_half_hour_alignment(self):
        import asyncio
        from types import SimpleNamespace
        from ournotes_bot.application import runtime_tasks

        runs, sleeps = [], []
        now = 1100
        def refresh():
            runs.append(now)
        repo = SimpleNamespace(refresh=refresh, refresh_song_traits=lambda: None,
                               capture_catalog=lambda: SimpleNamespace(cache_state="fresh", songs=(1,)))
        owner = runtime_tasks.RuntimeTasks(repo, SimpleNamespace(cutoff_sampling_enabled=False),
                                           refresh_catalog_on_start=True)
        async def skip_thread(operation):
            return operation()
        async def delay(seconds):
            nonlocal now
            sleeps.append(seconds)
            if len(sleeps) == 2:
                raise asyncio.CancelledError()
            now += seconds
        actual_loop = owner.loop
        async def catalog_only(function, *args, **kwargs):
            if function == owner.refresh_catalog:
                await actual_loop(function, *args, **kwargs)
        def run_scheduled(coroutine):
            try:
                coroutine.send(None)
            except (StopIteration, asyncio.CancelledError):
                return
            self.fail("scheduler unexpectedly waited for external I/O")
        with patch.object(owner, "loop", catalog_only), patch.object(runtime_tasks, "finish_thread", skip_thread), \
                patch.object(runtime_tasks.time, "time", lambda: now), patch.object(asyncio, "sleep", delay), \
                patch.object(asyncio, "create_task", run_scheduled):
            owner.start()
        self.assertEqual(runs, [1100, 1800])
        self.assertEqual(sleeps, [700, 1800])
