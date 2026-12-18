"""Focused offline tests for the staged natural-query refactor."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from ournotes_bot.ai_query import AIQueryParser, UNKNOWN_ENTITY
from ournotes_bot.config import Settings
from ournotes_bot.data import Card, Chart, Song, SongRepository, SupportCard
from ournotes_bot.natural_query.query_capabilities import CAPABILITIES, local_route, route_prompt
from ournotes_bot.natural_query.query_validation import OutcomeCode, validate_capability_action


class QueryRefactorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        folder = Path(self.temp.name)
        self.repo = SongRepository("https://bdon.yatta.moe", folder / "cache.json")
        self.repo.songs = [Song(
            id=100001, title="迷星叫", titles=("迷星叫",), band="MyGO!!!!!",
            composer="", lyricist="", arranger="", start_at="", jacket_url="",
            charts=(Chart("EXPERT", 25, 25.0, 768, ""),), localized={},
        )]
        self.repo.cards = [Card(
            id=1, asset_id=1, title="我们现在就在这里", character="高松灯", band="MyGO!!!!!",
            rarity=4, card_type=0, performance=0, technic=0, visual=0, start_at="",
            skill_name="", full_url="", thumbnail_url="", localized={},
        )]
        self.repo.support_cards = [SupportCard(
            id=1, title="并肩前行", character="高松灯", characters=("高松灯",),
            rarity=3, card_type=0, performance=0, technic=0, visual=0, start_at="",
            full_url="", thumbnail_url="", localized={},
        )]
        self.repo.metadata = {"cached_at": "refactor", "schema": 4}
        self.metrics_path = folder / "metrics.json"
        self.settings = Settings(
            "", "", self.repo.data_base, self.repo.cache_file, 6,
            "test-key", "test-model", "https://ai.example", 20,
            ai_quota_file=folder / "quota.json", ai_metrics_file=self.metrics_path,
        )

    def test_slow_model_request_does_not_block_local_query(self) -> None:
        parser = AIQueryParser(self.settings)
        started = threading.Event()
        release = threading.Event()

        def slow_request(*_args, **_kwargs):
            started.set()
            release.wait(timeout=5)
            return {"intent": "chart", "query": "迷星叫", "difficulty": "EXPERT"}

        with patch.object(parser, "_request", side_effect=slow_request), \
             ThreadPoolExecutor(max_workers=2) as executor:
            slow = executor.submit(parser.answer, "/问 展示迷星叫 EXPERT 完整谱面资料", self.repo)
            self.assertTrue(started.wait(timeout=1))
            local = executor.submit(parser.answer, "/问 MyGO的歌有哪些", self.repo)
            try:
                self.assertIn("迷星叫", local.result(timeout=1))
                self.assertFalse(slow.done())
            finally:
                release.set()
            self.assertIn("768 Notes", slow.result(timeout=1))

    def test_metrics_are_classified_without_query_text(self) -> None:
        parser = AIQueryParser(self.settings)
        secret = "私人内容-13800000000"
        with patch.object(parser, "_request", side_effect=[
            {"action": "route", "capability": "song.search"},
            {
                "action": "call_tool", "capability": "song.search",
                "arguments": {"query": "不存在", "difficulty": "",
                              "level_operator": "", "level": None},
            },
        ]):
            self.assertEqual(parser.answer(f"/问 {secret}", self.repo), UNKNOWN_ENTITY)
        parser.answer("/问 MyGO的歌有哪些", self.repo)
        payload = parser._metrics.path.read_text(encoding="utf-8")
        self.assertNotIn(secret, payload)
        record = json.loads(payload)
        bucket = next(iter(record["days"].values()))
        self.assertEqual(bucket["ask_total"], 2)
        self.assertEqual(bucket["ai_route_requested"], 1)
        self.assertEqual(bucket["ai_parse_requested"], 1)
        self.assertEqual(bucket["ai_unknown_entity"], 1)
        self.assertEqual(bucket["local_success"], 1)
        self.assertEqual(parser.outcome_code_for(f"/问 {secret}"), OutcomeCode.UNKNOWN_ENTITY)

    def test_model_cannot_drop_an_unknown_subject_to_expand_scope(self) -> None:
        cases = (
            (
                "/问 不存在乐队的25级以上歌曲",
                {
                    "action": "call_tool", "capability": "song.search",
                    "arguments": {
                        "query": "", "difficulty": "", "level_operator": "gte",
                        "level": 25, "page": 1,
                    },
                },
            ),
            (
                "/问 不存在角色的得分提升技能成员卡",
                {
                    "action": "call_tool", "capability": "member_card.search",
                    "arguments": {
                        "query": "", "skill_query": "得分提升", "skill_kind": "",
                        "rarity": None, "page": 1,
                    },
                },
            ),
            (
                "/问 不存在角色有哪些支援卡",
                {
                    "action": "call_tool", "capability": "support_card.search",
                    "arguments": {"query": "", "rarity": None, "page": 1},
                },
            ),
        )
        for question, action in cases:
            with self.subTest(question=question):
                parser = AIQueryParser(replace(
                    self.settings,
                    ai_quota_file=Path(self.temp.name) / (str(abs(hash(question))) + "-quota.json"),
                    ai_metrics_file=Path(self.temp.name) / (str(abs(hash(question))) + "-metrics.json"),
                ))
                with patch.object(parser, "_request", return_value=action) as request:
                    answer, result = parser.answer_with_plan(question, self.repo)
                self.assertEqual(answer, UNKNOWN_ENTITY)
                self.assertIsNone(result)
                self.assertEqual(request.call_count, 1)
                self.assertEqual(parser.outcome_code_for(question), OutcomeCode.UNKNOWN_ENTITY)

    def test_explicit_all_scope_queries_remain_local(self) -> None:
        samples = (
            "/问 25级以上歌曲",
            "/问 得分提升技能的成员卡有哪些",
            "/问 SSR成员卡有哪些",
            "/问 支援卡有哪些",
        )
        for question in samples:
            with self.subTest(question=question):
                parser = AIQueryParser(self.settings)
                with patch.object(
                    parser, "_request", side_effect=AssertionError("unexpected AI call"),
                ):
                    _, result = parser.answer_with_plan(question, self.repo)
                self.assertIsNotNone(result)
                self.assertIsNone(result.spec.subject)

    def test_corrupt_metrics_do_not_break_or_repeat_model_calls(self) -> None:
        parser = AIQueryParser(self.settings)
        parser._metrics.path.write_text("{broken", encoding="utf-8")
        with patch.object(parser, "_request", return_value={
            "intent": "chart", "query": "迷星叫", "difficulty": "EXPERT",
        }) as request:
            self.assertIn("768 Notes", parser.answer("/问 展示迷星叫 EXPERT 完整谱面资料", self.repo))
        self.assertEqual(request.call_count, 1)
        self.assertFalse(parser._metrics.available)

    def test_capability_catalog_generates_router_and_scoped_prompts(self) -> None:
        router = route_prompt()
        for capability_id in CAPABILITIES:
            self.assertIn(capability_id, router)
        self.assertNotIn("skill_query", router)
        self.assertNotIn("level_operator", router)

        song_prompt = CAPABILITIES["song.search"].prompt()
        self.assertIn("song.search", song_prompt)
        self.assertIn("level_operator", song_prompt)
        self.assertNotIn("skill_query", song_prompt)
        self.assertNotIn("rarity", song_prompt)
        self.assertNotIn("support_card.search", song_prompt)

        member_prompt = CAPABILITIES["member_card.search"].prompt()
        self.assertIn("skill_query", member_prompt)
        self.assertIn("rarity", member_prompt)
        self.assertNotIn("level_operator", member_prompt)
        self.assertNotIn("difficulty", member_prompt)

    def test_explicit_capability_uses_one_scoped_model_call(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 MyGO专家谱面中级数不大于25的歌曲"
        self.assertEqual(local_route(question), "song.search")
        action = {
            "action": "call_tool", "capability": "song.search",
            "arguments": {
                "query": "MyGO", "difficulty": "EXPERT",
                "level_operator": "lte", "level": 25,
            },
        }
        with patch.object(parser, "_request", return_value=action) as request:
            self.assertIn("迷星叫", parser.answer(question, self.repo))
        self.assertEqual(request.call_count, 1)
        prompt = request.call_args.args[1]
        self.assertIn("song.search", prompt)
        self.assertNotIn("skill_query", prompt)
        self.assertNotIn("support_card.search", prompt)

    def test_unknown_capability_routes_then_parses(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 迷星叫的完整信息请展开"
        self.assertIsNone(local_route(question))
        responses = [
            {"action": "route", "capability": "chart.get"},
            {
                "action": "call_tool", "capability": "chart.get",
                "arguments": {"query": "迷星叫", "difficulty": ""},
            },
        ]
        with patch.object(parser, "_request", side_effect=responses) as request:
            self.assertIn("768 Notes", parser.answer(question, self.repo))
        self.assertEqual(request.call_count, 2)
        self.assertIn("只判断能力", request.call_args_list[0].args[1])
        self.assertIn("chart.get", request.call_args_list[1].args[1])
        self.assertNotIn("skill_query", request.call_args_list[1].args[1])
        quota = json.loads(self.settings.ai_quota_file.read_text(encoding="utf-8"))
        self.assertEqual(quota["used"], 2)

    def test_invalid_structured_arguments_are_repaired_once(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 展示迷星叫 EXPERT 完整谱面资料"
        responses = [
            {
                "action": "call_tool", "capability": "chart.get",
                "arguments": {"query": "迷星叫", "difficulty": "MASTER"},
            },
            {
                "action": "call_tool", "capability": "chart.get",
                "arguments": {"query": "迷星叫", "difficulty": "EXPERT"},
            },
        ]
        with patch.object(parser, "_request", side_effect=responses) as request:
            self.assertIn("768 Notes", parser.answer(question, self.repo))
        state = parser.state_for(question)
        self.assertEqual(request.call_count, 2)
        self.assertEqual((state.model_calls, state.repairs, state.tool_executions), (2, 1, 1))
        repair_prompt = request.call_args_list[1].args[1]
        self.assertIn('"code":"INVALID_ARGUMENTS"', repair_prompt)
        self.assertIn('"invalid_fields":["difficulty"]', repair_prompt)
        self.assertNotIn("Traceback", repair_prompt)

    def test_model_must_preserve_page_and_rarity_from_question(self) -> None:
        capability = CAPABILITIES["support_card.search"]
        cases = (
            ("高松灯的支援卡有哪些", 4, 1, "rarity"),
            ("高松灯的支援卡有哪些 4星", None, 1, "rarity"),
            ("高松灯的支援卡有哪些", None, 3, "page"),
            ("高松灯的支援卡有哪些 页2", None, 1, "page"),
        )
        for question, rarity, page, field in cases:
            with self.subTest(question=question, rarity=rarity, page=page):
                action = {
                    "action": "call_tool", "capability": capability.id,
                    "arguments": {"query": "高松灯", "rarity": rarity, "page": page},
                }
                validated = validate_capability_action(
                    action, capability, question, self.repo,
                )
                self.assertIsNone(validated.spec)
                self.assertEqual(validated.code, OutcomeCode.INVALID_ARGUMENTS)
                self.assertEqual(validated.invalid_fields, (field,))
                self.assertTrue(validated.repairable)

        action = {
            "action": "call_tool", "capability": capability.id,
            "arguments": {"query": "高松灯", "rarity": 4, "page": 2},
        }
        validated = validate_capability_action(
            action, capability, "高松灯的支援卡有哪些 4星 页2", self.repo,
        )
        self.assertEqual(validated.code, OutcomeCode.SUCCESS)
        self.assertEqual((validated.spec.rarity, validated.spec.page), (4, 2))

    def test_model_cannot_drop_skill_filter_from_empty_subject_query(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 哪些成员卡的技能效果带有得分提升"
        action = {
            "action": "call_tool", "capability": "member_card.search",
            "arguments": {"query": "", "skill_query": "", "skill_kind": "",
                          "rarity": None, "page": 1},
        }
        with patch.object(parser, "_request", side_effect=[action, action]) as request:
            answer, result = parser.answer_with_plan(question, self.repo)
        self.assertIsNone(result)
        self.assertIn("目前只能查询", answer)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(parser.outcome_code_for(question), OutcomeCode.INVALID_ARGUMENTS)

    def test_router_parse_and_repair_obey_three_call_hard_limit(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 迷星叫的完整信息请展开"
        responses = [
            {"action": "route", "capability": "chart.get"},
            {
                "action": "call_tool", "capability": "chart.get",
                "arguments": {"query": "迷星叫", "difficulty": "MASTER"},
            },
            {
                "action": "call_tool", "capability": "chart.get",
                "arguments": {"query": "迷星叫", "difficulty": "EXPERT"},
            },
            AssertionError("fourth model call"),
        ]
        with patch.object(parser, "_request", side_effect=responses) as request:
            self.assertIn("768 Notes", parser.answer(question, self.repo))
        state = parser.state_for(question)
        self.assertEqual(request.call_count, 3)
        self.assertEqual((state.model_calls, state.repairs, state.tool_executions), (3, 1, 1))

    def test_total_time_budget_prevents_a_late_repair(self) -> None:
        parser = AIQueryParser(self.settings)
        now = [0.0]
        parser._agent.clock = lambda: now[0]
        invalid = {
            "action": "call_tool", "capability": "chart.get",
            "arguments": {"query": "迷星叫", "difficulty": "MASTER"},
        }

        def late_response(*_args, **_kwargs):
            now[0] = 19.0
            return invalid

        question = "/问 展示迷星叫 EXPERT 完整谱面资料"
        with patch.object(parser, "_request", side_effect=late_response) as request:
            self.assertIn("目前只能查询", parser.answer(question, self.repo))
        state = parser.state_for(question)
        self.assertEqual(request.call_count, 1)
        self.assertEqual((state.model_calls, state.repairs, state.tool_executions), (1, 0, 0))

    def test_second_invalid_output_stops_without_another_repair(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 展示迷星叫 EXPERT 完整谱面资料"
        invalid = {
            "action": "call_tool", "capability": "chart.get",
            "arguments": {"query": "迷星叫", "difficulty": "MASTER"},
        }
        with patch.object(parser, "_request", side_effect=[invalid, invalid]) as request:
            self.assertIn("目前只能查询", parser.answer(question, self.repo))
        state = parser.state_for(question)
        self.assertEqual(request.call_count, 2)
        self.assertEqual((state.model_calls, state.repairs, state.tool_executions), (2, 1, 0))
        self.assertEqual(state.final_code, OutcomeCode.INVALID_ARGUMENTS)

    def test_empty_result_is_terminal_and_cached_without_relaxing_filters(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 MyGO专家谱面中级数至少要到26的歌曲"
        action = {
            "action": "call_tool", "capability": "song.search",
            "arguments": {
                "query": "MyGO", "difficulty": "EXPERT",
                "level_operator": "gte", "level": 26,
            },
        }
        with patch.object(parser, "_request", return_value=action) as request:
            first = parser.answer(question, self.repo)
            second = parser.answer(question, self.repo)
        self.assertIn("没有找到", first)
        self.assertEqual(first, second)
        self.assertEqual(request.call_count, 1)
        state = parser.state_for(question)
        self.assertEqual(state.final_code, OutcomeCode.EMPTY)
        self.assertEqual(state.repairs, 0)
        self.assertEqual(state.model_calls, 0)  # The most recent run was a cache hit.
        self.assertEqual(state.tool_executions, 1)

    def test_deterministic_failure_is_cached_but_provider_failure_is_not(self) -> None:
        parser = AIQueryParser(self.settings)
        rejected = "/问 帮我分析高松灯相关的成员卡内容"
        with patch.object(parser, "_request", return_value={
            "action": "reject", "reason": "unsupported",
        }) as request:
            self.assertIn("目前只能查询", parser.answer(rejected, self.repo))
            self.assertIn("目前只能查询", parser.answer(rejected, self.repo))
        self.assertEqual(request.call_count, 1)
        self.assertIsNone(parser.command_for(rejected))

        transient_parser = AIQueryParser(replace(
            self.settings,
            ai_quota_file=Path(self.temp.name) / "transient-quota.json",
            ai_metrics_file=Path(self.temp.name) / "transient-metrics.json",
        ))
        with patch.object(transient_parser, "_request", side_effect=TimeoutError("secret")) as request:
            self.assertIn("暂不可用", transient_parser.answer("/问 展示迷星叫 EXPERT 完整谱面资料", self.repo))
            self.assertIn("暂不可用", transient_parser.answer("/问 展示迷星叫 EXPERT 完整谱面资料", self.repo))
        self.assertEqual(request.call_count, 2)

    def test_source_change_invalidates_terminal_cache(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 帮我分析高松灯相关的成员卡内容"
        with patch.object(parser, "_request", return_value={
            "action": "reject", "reason": "unsupported",
        }) as request:
            parser.answer(question, self.repo)
            parser.answer(question, self.repo)
            self.repo.metadata["cached_at"] = "refactor-2"
            parser.answer(question, self.repo)
        self.assertEqual(request.call_count, 2)

    def test_free_text_extra_fields_and_unknown_tool_are_terminal(self) -> None:
        cases = (
            "这里是自然语言答案",
            {
                "action": "call_tool", "capability": "chart.get",
                "arguments": {"query": "迷星叫", "difficulty": "EXPERT"},
                "extra": True,
            },
            {
                "action": "call_tool", "capability": "unknown.tool",
                "arguments": {"query": "迷星叫"},
            },
        )
        for index, response in enumerate(cases):
            with self.subTest(index=index):
                parser = AIQueryParser(replace(
                    self.settings,
                    ai_quota_file=Path(self.temp.name) / f"strict-quota-{index}.json",
                    ai_metrics_file=Path(self.temp.name) / f"strict-metrics-{index}.json",
                ))
                question = f"/问 展示迷星叫 EXPERT 完整谱面资料{'呀' * index}"
                with patch.object(parser, "_request", return_value=response) as request:
                    self.assertIn("目前只能查询", parser.answer(question, self.repo))
                state = parser.state_for(question)
                self.assertEqual(request.call_count, 1)
                self.assertEqual(state.model_calls, 1)
                self.assertEqual(state.repairs, 0)
                self.assertEqual(state.tool_executions, 0)
                self.assertEqual(state.final_code, OutcomeCode.INVALID_OUTPUT)

    def test_second_tool_execution_only_follows_explicit_repair(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 展示迷星叫 EXPERT 完整谱面资料"
        original = CAPABILITIES["chart.get"]
        attempts = 0

        def flaky_executor(spec, repository):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ValueError("private detail")
            return original.executor(spec, repository)

        action = {
            "action": "call_tool", "capability": "chart.get",
            "arguments": {"query": "迷星叫", "difficulty": "EXPERT"},
        }
        with patch.dict(CAPABILITIES, {"chart.get": replace(original, executor=flaky_executor)}), \
             patch.object(parser, "_request", side_effect=[action, action]) as request:
            self.assertIn("768 Notes", parser.answer(question, self.repo))
        state = parser.state_for(question)
        self.assertEqual(request.call_count, 2)
        self.assertEqual((state.model_calls, state.repairs, state.tool_executions), (2, 1, 2))
        self.assertEqual(attempts, 2)

    def test_concurrent_cache_and_metrics_updates_remain_valid(self) -> None:
        parser = AIQueryParser(self.settings)
        question = "/问 MyGO的歌有哪些"
        with patch.object(parser, "_request", side_effect=AssertionError("model called")), \
             ThreadPoolExecutor(max_workers=8) as executor:
            replies = list(executor.map(
                lambda _: parser.answer(question, self.repo), range(32),
            ))
        self.assertTrue(all("迷星叫" in reply for reply in replies))
        self.assertLessEqual(len(parser._agent._cache), 128)
        record = json.loads(parser._metrics.path.read_text(encoding="utf-8"))
        bucket = next(iter(record["days"].values()))
        self.assertEqual(bucket["ask_total"], 32)
        self.assertEqual(
            bucket.get("local_success", 0) + bucket.get("cache_hit_success", 0), 32,
        )

    def test_meta_local_route_rechecks_source_and_never_calls_model(self):
        from ournotes_bot.domain.meta_query import MetaSource, MetaSnapshot, MetaSong, MetaError
        song = MetaSong('100080', 'fixture', (5,), '一家Dumb Rock!', '', 101.132, ((),)*4)
        snapshot = MetaSnapshot(MetaSource('intl', 'fixture-release', 'fixture-source', 1), (song,))
        parser = AIQueryParser(self.settings)
        with patch.object(self.repo.song_metrics, 'current', return_value=snapshot) as source, \
             patch.object(parser, '_request', side_effect=AssertionError('must stay local')):
            for _ in range(2):
                result = parser.answer_with_outcome('/问 国际服家团最短的歌是哪首', self.repo)
                self.assertEqual(result.result.meta.rows[0].song.song_id, '100080')
                self.assertEqual(result.state.processing_route, 'local')
            self.assertEqual(source.call_count, 2)
            source.assert_called_with('intl')
            source.side_effect = MetaError('source_unavailable', 'fixture outage')
            result = parser.answer_with_outcome('/问 国际服家团最短的歌是哪首', self.repo)
            self.assertEqual(result.code, OutcomeCode.DATA_UNAVAILABLE)
            self.assertFalse(result.result.meta.rows)

    def test_chat_level_comparisons_keep_difficulty_and_scope(self):
        from ournotes_bot.domain.regions import CURRENT_REGION, REGIONS
        from ournotes_bot.query.song_conditions import extract_song_conditions
        from ournotes_bot.query.song_metrics import LevelComparison, parse_chat_ranking_question, parse_meta_question

        question = '你评估下哪首28最简单'
        self.assertFalse(extract_song_conditions(question).has_difficulty)
        self.assertEqual(extract_song_conditions('简单难度').difficulty, 'EASY')
        self.assertEqual(extract_song_conditions('EX 28 哪首最困难').difficulty, 'EXPERT')
        self.assertIsNone(parse_meta_question(question, self.repo))
        token = CURRENT_REGION.set(REGIONS['tw'])
        try:
            for text, expected in (
                (question, LevelComparison('intl', '', '28', False)),
                ('哪一首28的歌最简单', LevelComparison('intl', '', '28', False)),
                ('28最简单的歌是哪首', LevelComparison('intl', '', '28', False)),
                ('28级最简单的谱面是哪一张', LevelComparison('intl', '', '28', False)),
                ('Taki你觉得ON的28难度哪首最简单', LevelComparison('intl', '', '28', False)),
                ('Taki，请问 Our Notes 日服 EX 28 里哪张谱最难？', LevelComparison('jp', 'EXPERT', '28', True)),
                ('立希，日服最简单的 HARD 21 是哪首？', LevelComparison('jp', 'HARD', '21', False)),
                ('28.0级里最简单的是哪首', LevelComparison('intl', '', '28.0', False)),
                ('哪首25.50最简单', LevelComparison('intl', '', '25.50', False)),
            ):
                self.assertEqual(parse_chat_ranking_question(text), expected, text)
        finally:
            CURRENT_REGION.reset(token)
        for text in ('哪首28最简单，限 MyGO', '这28首歌哪首最简单', '28首里哪一首最水', '28首歌里哪首最简单',
                     '28号哪首新歌最简单', '哪首28最容易FC', '哪首28最简单？再看看活动',
                     'PJSK哪首28最简单', '哪首28最简单的钢琴谱', '28级任务哪一个最简单',
                     '日服和国际服28哪首最简单', 'EX 28以上哪首最简单', '哪首128最容易', '哪首2 8最容易'):
            self.assertIsNone(parse_chat_ranking_question(text), text)

    def test_chat_song_analysis_keeps_conditions_modes_and_score_settings(self):
        from ournotes_bot.query.song_analysis_intent import Deck, parse_analysis, tool_analysis
        for question, focus, modes, difficulty, titles in (
            ('日服EX28哪首密度最高', 'hard', (), 'EXPERT', ()),
            ('日服EX28哪首密度最低', 'easy', (), 'EXPERT', ()),
            ('日服EX28哪首最容易FC', 'fc', (), 'EXPERT', ()),
            ('28级哪首最难全连', 'fc_high', (), '', ()),
            ('别看定数，哪首28最简单', 'easy', (), '', ()),
            ('EX哪首歌激奏效率最高', 'efficiency', ('gekisou',), 'EXPERT', ()),
            ('请分析一下迷星叫 EX', 'analysis', ('normal', 'gekisou'), 'EXPERT', ('迷星叫',)),
            ('迷星叫普通和激奏的参考分数和效率分别是多少', 'efficiency', ('normal', 'gekisou'), '', ('迷星叫',)),
            ('《迷星叫》NORMAL 普通模式算分', 'score', ('normal',), 'NORMAL', ('迷星叫',)),
            ('《迷星叫》普通难度激奏倍率', 'factor', ('gekisou',), 'NORMAL', ('迷星叫',)),
            ('《迷星叫》EX的难点在哪里', 'peak', (), 'EXPERT', ('迷星叫',)),
            ('迷星叫 EX有什么难点', 'peak', (), 'EXPERT', ('迷星叫',)),
            ('歌曲id 100001和《第二首》EX哪首更好打', 'easy', (), 'EXPERT', ('100001', '第二首')),
        ):
            with self.subTest(question=question):
                result = parse_analysis(question, self.repo)
                self.assertIsNotNone(result)
                self.assertEqual((result.focus, result.modes, result.difficulty, result.titles),
                                 (focus, modes, difficulty, titles))
        for question in ('那激奏呢', 'HARD呢', '定数呢', 'PJSK哪首28最容易FC', '日服和国际服28哪首简单',
                         '哪首28最简单，限 MyGO', '28首歌里哪首最简单', '哪首28最容易AP', '哪首28最简单？再看看活动',
                         '迷星叫 EX和HARD哪首好打', '迷星叫 120%活动加成效率', '迷星叫综合力0算分',
                         '迷星叫 EX技能120/100/130算分', '28级以上哪首效率最高', '激奏活动截止时间',
                         '迷星叫是谁写的', '乐曲分析页面在哪', '给我推荐配队', '我昨天FC了迷星叫'):
            self.assertIsNone(parse_analysis(question, self.repo), question)
        req = parse_analysis('日服 迷星叫 EX 综合力120万 技能100/110/120/130/140 GREAT10% 间隔20秒算分', self.repo)
        self.assertEqual(req.deck, Deck(1200000, tuple((n, 0, 0) for n in (100, 110, 120, 130, 140)), 10, 20))
        self.assertEqual(parse_analysis('那激奏呢', self.repo, req).modes, ('gekisou',))
        self.assertEqual(parse_analysis('换成国际服呢', self.repo, req).resource_server, 'intl')
        self.assertEqual(parse_analysis('改成综合力123456呢', self.repo, req).deck.power, 123456)
        self.assertEqual(parse_analysis('换成HARD呢', self.repo, req).deck, req.deck)
        hard = parse_analysis('日服 EX 28 哪首密度最高', self.repo)
        estimate = parse_analysis('那全连定数呢', self.repo, hard)
        self.assertEqual(estimate.focus, 'fc_high')
        self.assertEqual(parse_analysis('那哪首最容易全连', self.repo, hard).focus, 'fc')
        self.assertEqual(parse_analysis('那普通效率呢', self.repo, estimate).focus, 'efficiency')
        self.assertIsNone(tool_analysis('别看定数，迷星叫简单吗', 'jp', [100001], 'EXPERT', 'fc'))
        self.assertIsNone(tool_analysis('迷星叫好打吗', 'jp', [100001], 'EXPERT', 'fc'))
        self.assertIsNone(tool_analysis('昨天FC了迷星叫，聊聊这歌的难点', 'jp', [100001], 'EXPERT', 'fc'))

    def test_song_analysis_single_character_titles_do_not_capture_ordinary_verbs(self):
        from dataclasses import replace
        from ournotes_bot.query.song_analysis_intent import parse_analysis
        song = self.repo.songs[0]
        self.repo.songs = [replace(song, id=song.id+i, title=name, titles=(name,))
                           for i, name in enumerate(('唱', '顔', '合唱'))]
        for text, titles in (
            ('分析一下日服 唱 EX', ('唱',)), ('分析一下国际服 顔 EX', ('顔',)),
            ('分析下唱EX', ('唱',)), ('分析下合唱EX', ('合唱',)),
            ('分析下《唱》和《顔》EX', ('唱', '顔')),
        ):
            self.assertEqual(parse_analysis(text, self.repo).titles, titles)
        for text in ('能唱首歌吗', '分析一下唱歌怎么样', '谁唱歌更好听', '分析一下我的唱功'):
            self.assertIsNone(parse_analysis(text, self.repo), text)

    def test_meta_ties_unknowns_and_filter_conjunction(self):
        from ournotes_bot.domain.meta_query import MetaSource, MetaSnapshot, MetaSong, MetaQuerySpec, MetaFilter, MetaOrder
        from ournotes_bot.query.song_metrics import select_meta
        rows = tuple(MetaSong(key, key, band, '', '', seconds, ((),)*4) for key, band, seconds in (
            ('10', (5,), 90), ('2', (5,), 90), ('3', None, 70), ('4', (1,), None), ('5', (5,), None)))
        snap = MetaSnapshot(MetaSource('jp','r','s',1),rows)
        spec = MetaQuerySpec(band_ids=(5,), order_by=(MetaOrder('duration_seconds'),))
        result = select_meta(spec,snap)
        self.assertEqual([r.song.song_id for r in result.rows], ['2','10','5'])
        self.assertEqual((result.status,result.coverage.unknown), ('partial',2))
        result = select_meta(replace(spec, filters=(MetaFilter('duration_seconds','lte',80),)), snap)
        self.assertFalse(result.rows)
        self.assertEqual(result.status,'partial')

    def test_meta_unknown_conditions_and_contract_limits_are_terminal(self):
        from ournotes_bot.domain.meta_query import MetaError, MetaQuerySpec, MetaOrder
        from ournotes_bot.query.song_metrics import parse_meta_question
        self.assertEqual(parse_meta_question('请问母鸡卡最短的歌是哪首',self.repo).band_ids,(2,))
        self.assertIsNone(parse_meta_question('四星5秒技能的成员卡',self.repo))
        self.assertIsNone(parse_meta_question('这首歌的最高难度是多少',self.repo))
        ranking = parse_meta_question('鸡团哪一首歌难度最高', self.repo)
        self.assertEqual(ranking.order_by[0], MetaOrder('max_level', 'desc'))
        for question in ('家团最短的0首', '最短的前51首', '韩服最短的歌', '家团最短但红色的歌', 'NPS最高的歌'):
            with self.subTest(question=question), self.assertRaises(MetaError):
                parse_meta_question(question,self.repo)
        with self.assertRaises(MetaError):
            MetaQuerySpec(difficulty='expert', order_by=tuple(MetaOrder(f) for f in ('notes','nps','level')))
        with self.assertRaises(MetaError):
            MetaQuerySpec.from_dict({'filters':[{'field':'score','op':'eq','value':1}]})

    def test_metrics_path_can_be_configured_independently(self) -> None:
        metrics = Path(self.temp.name) / "custom" / "metrics.json"
        with patch("ournotes_bot.config.load_dotenv"), patch.dict(os.environ, {
            "OURNOTES_CACHE_FILE": str(Path(self.temp.name) / "cache-2.json"),
            "OURNOTES_AI_METRICS_FILE": str(metrics),
        }, clear=True):
            settings = Settings.from_env()
        self.assertEqual(settings.ai_metrics_file, metrics)
        self.assertNotEqual(settings.ai_metrics_file, settings.ai_quota_file)


if __name__ == "__main__":
    unittest.main()
