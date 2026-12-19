from __future__ import annotations

import asyncio
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from ournotes_bot.ai_query import AIQueryParser
from ournotes_bot.commands import card_matches, support_card_matches
from ournotes_bot.config import Settings
from ournotes_bot.data import Card, Chart, Song, SongRepository, SupportCard
from ournotes_bot.platforms.qq.qq import PreparedReply, _deliver_reply, _prepare_reply, run_bot
from ournotes_bot.structured_query import songs_for
from ournotes_bot.sources.yatta import BASE
from ournotes_bot.rendering.readable_pages import ImagePart


def chart_score(count=5):
    return {"notes": [{"t": 48000}], "events": {
        "skill": [9600 * i for i in range(count)], "bpm": [{"t": 0, "bpm": 120}]}}


class ReplyPipelineTests(unittest.TestCase):
    def test_chart_note_fallback_uses_captured_none_zero_and_positive(self):
        from ournotes_bot.data import note_text
        from ournotes_bot.structured_query import QuerySpec, resolve_query, answer_for
        from ournotes_bot.query.entity_lexicon import EntityRef
        for notes in (None,0,768):
            song = self.repo.songs[0]
            self.repo.songs = [replace(song,charts=(replace(song.charts[0],notes=notes),))]
            # Natural-language model boundary is replaced with an already
            # validated QueryResult. No model call, refresh or second selection.
            result = resolve_query(QuerySpec('chart',subject=EntityRef('song',100001),difficulty='EXPERT'),self.repo)
            for command in ('/查谱面 100001 EXPERT','/问 展示迷星叫 EXPERT 完整谱面资料'):
                for failure in ('upload','draw'):
                    with self.subTest(notes=notes,command=command,failure=failure), \
                         patch.object(self.parser,'answer_with_outcome',return_value=SimpleNamespace(text=answer_for(result.spec,self.repo,result=result),result=result,state=SimpleNamespace(parse_origin='model',processing_route='model'))), \
                         patch('ournotes_bot.application.replies.load_chart_score',return_value={'notes':[]}) as score, \
                         patch('ournotes_bot.rendering.chart_layout.render',return_value=(b'chart',),
                               side_effect=ValueError('fixture render failure') if failure=='draw' else None):
                        reply = _prepare_reply(command,self.repo,self.parser)
                        self.assertEqual(score.call_count,1)
                        message = self.message(upload_error=TimeoutError('fixture'))
                        message._api.post_group_message.return_value={'id':'ack'}
                        with patch('ournotes_bot.application.replies.load_chart_score',side_effect=AssertionError('re-fetch')):
                            asyncio.run(_deliver_reply(message,'fixture',True,reply))
                        text = message._api.post_group_message.await_args.kwargs['content']
                        self.assertNotIn('None Notes',text)
                        self.assertIn(note_text(notes), text)

    def test_chart_failure_keeps_captured_difficulty_and_options(self):
        from ournotes_bot.rendering.image_output import ImageBudgetError
        from ournotes_bot.sources.chart_data import ChartDataError
        song = self.repo.songs[0]
        hard = Chart("HARD", 20, 20.0, 0, "")
        expert = song.charts[0]
        self.repo.songs = [replace(song, charts=(hard, expert))]
        command = "/查谱面 100001 镜像 5/6.5/8/5/5 EX"
        for source_error, draw_error, reason in (
            (None, ImageBudgetError("fixture"), "EXPERT 谱面图超出图片大小限制"),
            (None, ValueError("fixture"), "EXPERT 谱面图生成失败"),
            (ChartDataError("fixture"), None, "EXPERT 的谱面文件暂不可用"),
        ):
            with self.subTest(reason=reason), \
                 patch("ournotes_bot.application.replies.load_chart_score",
                       return_value=chart_score(), side_effect=source_error) as read, \
                 patch("ournotes_bot.rendering.chart_layout.render", side_effect=draw_error) as draw:
                reply = _prepare_reply(command, self.repo, self.parser)
                read.assert_called_once_with(self.repo.songs[0], expert)
                self.assertEqual(draw.call_count, int(source_error is None))
                if source_error:
                    self.assertEqual(reply.text, "暂无资料")
                    self.assertIsNone(reply.image)
                    self.assertTrue(reply.context.query.chart_mirror)
                    self.assertEqual(reply.context.query.chart_coverage, (5, 6.5, 8, 5, 5))
                    continue
                self.assertIsNone(reply.image)
                self.assertIn("迷星叫 · ID 100001", reply.text)
                self.assertIn("EXPERT Lv.25 · 768 Notes", reply.text)
                self.assertNotIn("HARD", reply.text)
                self.assertIn("镜像谱面", reply.text)
                self.assertIn("5/6.5/8/5/5", reply.text)
                self.assertIn(reason, reply.text)
                self.assertEqual("未能应用" in reply.text, source_error is not None)
                self.assertTrue(reply.context.query.chart_mirror)
                self.assertEqual(reply.context.query.chart_coverage, (5, 6.5, 8, 5, 5))

        with patch("ournotes_bot.application.replies.load_chart_score") as read, \
             patch("ournotes_bot.rendering.chart_layout.render") as draw:
            reply = _prepare_reply(command.replace("EX", "NM"), self.repo, self.parser)
        read.assert_not_called()
        draw.assert_not_called()
        self.assertIsNone(reply.image)
        self.assertIn("本曲资料中没有 NORMAL 难度", reply.text)
        self.assertIn("镜像谱面", reply.text)
        self.assertIn("5/6.5/8/5/5", reply.text)
        self.assertIn("未能应用", reply.text)

        with patch("ournotes_bot.application.replies.load_chart_score",
                   return_value=chart_score()) as read, \
             patch("ournotes_bot.rendering.chart_layout.render", return_value=(b"chart",)):
            reply = _prepare_reply(command, self.repo, self.parser)
            message = self.message(upload_error=TimeoutError("fixture"))
            message._api.post_group_message.return_value = {"id": "ack"}
            asyncio.run(_deliver_reply(message, "fixture", True, reply))
        read.assert_called_once_with(self.repo.songs[0], expert)
        message._api.post_group_message.assert_awaited_once()
        delivered = message._api.post_group_message.await_args.kwargs["content"]
        self.assertEqual(delivered, reply.text)
        self.assertIn("EXPERT Lv.25 · 768 Notes", delivered)
        self.assertNotIn("HARD", delivered)
        self.assertIn("镜像谱面", delivered)
        self.assertIn("5/6.5/8/5/5", delivered)

        with patch("ournotes_bot.application.replies.load_chart_score",
                   return_value={"events": {"skill": []}}) as read, \
             patch("ournotes_bot.rendering.chart_layout.render", side_effect=ImageBudgetError("fixture")):
            reply = _prepare_reply("/查谱面 100001", self.repo, self.parser)
        read.assert_called_once_with(self.repo.songs[0], expert)
        self.assertNotIn("HARD Lv.20 · 0 Notes", reply.text)
        self.assertIn("EXPERT Lv.25 · 768 Notes", reply.text)
        self.assertIn("EXPERT 谱面图超出图片大小限制", reply.text)

    def test_chart_default_and_difficulty_aliases_reach_the_renderer(self):
        song = self.repo.songs[0]
        easy = Chart("EASY", 9, 9.0, None, "")
        normal = Chart("NORMAL", 13, 13.0, 408, "")
        hard = Chart("HARD", 20, 20.0, 0, "")
        expert = song.charts[0]
        charts = (easy, normal, hard, expert)
        cases = (
            ("100001", charts, "EXPERT", False, ()),
            ("100001 hd 反转", charts, "HARD", True, ()),
            ("100001 镜像 ＨＤ 5/6.5/8/5/5", charts, "HARD", True, (5, 6.5, 8, 5, 5)),
            ("100001 ＥＸ", charts, "EXPERT", False, ()),
            ("100001 ex", charts, "EXPERT", False, ()),
            ("100001 Ez", charts, "EASY", False, ()),
            ("100001 nm", charts, "NORMAL", False, ()),
        )
        for suffix, entries, difficulty, mirror, coverage in cases:
            with self.subTest(suffix=suffix, difficulty=difficulty), \
                 patch("ournotes_bot.application.replies.load_chart_score",
                       return_value=chart_score()) as read, \
                 patch("ournotes_bot.rendering.chart_layout.render", return_value=(b"chart",)) as draw:
                self.repo.songs = [replace(song, charts=entries)]
                reply = _prepare_reply("/查谱面 " + suffix, self.repo, self.parser)
                selected = next(chart for chart in entries if chart.difficulty == difficulty)
                read.assert_called_once_with(self.repo.songs[0], selected)
                self.assertEqual(draw.call_args.args[1], (selected,))
                self.assertEqual(draw.call_args.args[3], difficulty)
                self.assertEqual(draw.call_args.kwargs["mirror"], mirror)
                self.assertEqual(draw.call_args.kwargs["skill_durations"], coverage)
                self.assertEqual(reply.image, b"chart")
                if suffix == "100001":
                    self.assertNotIn("EASY Lv.9 · Note：暂无资料", reply.text)
                    self.assertNotIn("HARD Lv.20 · 0 Notes", reply.text)
        self.repo.songs = [replace(song, charts=charts[:-1])]
        with patch("ournotes_bot.application.replies.load_chart_score") as read:
            reply = _prepare_reply("/查谱面 100001", self.repo, self.parser)
        self.assertIsNone(reply.image)
        self.assertIn("本曲资料中没有 EXPERT 难度", reply.text)
        read.assert_not_called()

    def test_chart_option_permutations_prepare_the_same_reply(self):
        from itertools import permutations
        from ournotes_bot.commands import resolve_command

        song = self.repo.songs[0]
        expert = song.charts[0]
        durations = (5, 6.5, 8, 5, 5)
        cases = (
            ("/查谱面 100001", "ex", "镜像", "5/6.5/8/5/5"),
            ("/查谱面 迷星叫", "ＥＸ", "反转", "覆盖=5/6.5/8/5/5"),
            ("/譜面 100001", "エキスパート", "镜像", "5/6.5/8/5/5"),
            ("/chart 100001", "专家", "反转", "覆盖=5/6.5/8/5/5"),
        )
        for prefix, *options in cases:
            for order in permutations(options):
                command = prefix + " " + " ".join(order)
                with self.subTest(command=command), \
                     patch("ournotes_bot.application.replies.load_chart_score",
                           return_value=chart_score()) as read, \
                     patch("ournotes_bot.rendering.chart_layout.render", return_value=(b"chart",)) as draw:
                    result = resolve_command(command, self.repo)
                    self.assertEqual(result.songs, (song,))
                    self.assertEqual(result.parsed[2], "EXPERT")
                    self.assertTrue(result.chart_mirror)
                    self.assertEqual(result.chart_coverage, durations)
                    reply = _prepare_reply(command, self.repo, self.parser)
                    read.assert_called_once_with(song, expert)
                    self.assertEqual(draw.call_args.args[:2], (song, (expert,)))
                    self.assertEqual(draw.call_args.args[3], "EXPERT")
                    self.assertTrue(draw.call_args.kwargs["mirror"])
                    self.assertEqual(draw.call_args.kwargs["skill_durations"], durations)
                    self.assertEqual(reply.image, b"chart")

    def test_chart_three_han_candidate_retry_uses_the_original_chart_options(self):
        from ournotes_bot.commands import resolve_command

        song = self.repo.songs[0]
        second = replace(song, id=100002, title="迷星吼", titles=("迷星吼",), localized={})
        third = replace(song, id=100003, title="迷月咬", titles=("迷月咬",), localized={})
        cases = (
            ("迷星咬 ex 镜像 5/6.5/8/5/5", (5, 6.5, 8, 5, 5), [song]),
            ("迷星咬 覆盖=5/6.500000000000001/8/5/5 反转 ＥＸ", (5, 6.500000000000001, 8, 5, 5), [song]),
            ("迷星咬 5/6.5/8/5/5 EXP 镜像", (5, 6.5, 8, 5, 5), [song, second, third]),
        )
        for suffix, durations, candidates in cases:
            self.repo.songs = candidates
            with self.subTest(suffix=suffix), \
                 patch("ournotes_bot.application.replies.load_chart_score",
                       return_value=chart_score()) as read, \
                 patch("ournotes_bot.rendering.chart_layout.render", return_value=(b"chart",)) as draw:
                reply = _prepare_reply("/查谱面 " + suffix, self.repo, self.parser)
                self.assertEqual(reply.business_status, "ambiguous")
                self.assertIsNone(reply.image)
                self.assertIn(f"{song.title} · {song.band} · ID {song.id}", reply.text)
                read.assert_not_called()
                draw.assert_not_called()

                rows = reply.text.splitlines()[1:]
                self.assertEqual(len(rows), len(candidates))
                for row, candidate in zip(rows, candidates):
                    retry = row.split("→ ", 1)[1]
                    result = resolve_command(retry, self.repo)
                    self.assertEqual(result.songs, (candidate,))
                    self.assertEqual(result.parsed[2], "EXPERT")
                    self.assertTrue(result.chart_mirror)
                    self.assertEqual(result.chart_coverage, durations)
                    confirmed = _prepare_reply(retry, self.repo, self.parser)
                    self.assertEqual(confirmed.business_status, "success")
                    self.assertEqual(confirmed.image, b"chart")
                    read.assert_called_once_with(candidate, candidate.charts[0])
                    read.reset_mock()
                    self.assertEqual(draw.call_args.args[0], candidate)
                    self.assertTrue(draw.call_args.kwargs["mirror"])
                    self.assertEqual(draw.call_args.kwargs["skill_durations"], durations)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = SongRepository(BASE, Path(self.temp.name) / "cache.json")
        self.repo.songs = [Song(
            id=100001, title="迷星叫", titles=("迷星叫",), band="MyGO!!!!!",
            composer="", lyricist="", arranger="", start_at="", jacket_url="",
            charts=(Chart("EXPERT", 25, 25.0, 768, ""),),
            localized={"title": {"zh": "迷星叫"}},
        )]
        self.repo.cards = [Card(
            id=1, asset_id=1, title="我们现在就在这里", character="高松灯", band="MyGO!!!!!",
            rarity=2, card_type=0, performance=0, technic=0, visual=0, start_at="",
            skill_name="", full_url="", thumbnail_url="", localized={},
        )]
        self.repo.support_cards = [SupportCard(
            id=1, title="并肩前行", character="高松灯", characters=("高松灯",),
            rarity=3, card_type=5, performance=0, technic=0, visual=0, start_at="",
            full_url="", thumbnail_url="", localized={},
        )]
        self.repo.metadata = {"cached_at": "test"}
        settings = Settings("", "", BASE, self.repo.cache_file, 6,
                            "test-key", "test-model", "https://ai.example", 100)
        self.parser = AIQueryParser(settings)

    def tearDown(self):
        self.temp.cleanup()

    def test_direct_and_natural_text_images_share_one_selection(self):
        with patch("ournotes_bot.application.replies.load_chart_score", return_value=None), \
             patch("ournotes_bot.rendering.song_detail_layout.render", return_value=b"image") as render:
            result = _prepare_reply("/查曲 迷星叫", self.repo, self.parser)
        self.assertEqual(result.image, b"image")
        self.assertIn("100001", result.text)
        render.assert_called_once()
        self.assertEqual(render.call_args.args[0].id, 100001)

        with patch("ournotes_bot.structured_query.songs_for", wraps=songs_for) as select, \
             patch.object(self.parser, "_request", side_effect=AssertionError("AI should not be called")), \
             patch("ournotes_bot.rendering.song_layout.render_list", return_value=((ImagePart(b"natural image",0,1),),((0,1),))) as render:
            result = _prepare_reply("/问 MyGO的歌有哪些", self.repo, self.parser)
        self.assertEqual(result.image, b"natural image")
        self.assertIn("100001", result.text)
        self.assertEqual(select.call_count, 1)
        self.assertEqual([song.id for song in render.call_args.args[0]], [100001])

    def test_filtered_song_detail_keeps_missing_metadata_notice(self):
        from ournotes_bot.sources.haneoka.song_traits import SongTraits
        song = self.repo.songs[0]
        self.repo.songs = [replace(song, traits=SongTraits(2, ("JUST",))), replace(song, id=100002)]
        with patch("ournotes_bot.application.replies.load_chart_score", return_value=None), \
             patch("ournotes_bot.rendering.song_detail_layout.render", return_value=b"detail") as render:
            reply = _prepare_reply("/查曲 蓝 EX25", self.repo, self.parser)
        self.assertEqual(reply.image, b"detail")
        self.assertNotIn("notice", render.call_args.kwargs)
        self.assertFalse(reply.image_caption.strip())
        self.assertIn("1 首歌曲缺少所需颜色资料", reply.text)

    def test_mirror_chart_options_reach_the_renderer(self):
        from ournotes_bot.commands import resolve_command
        for command in ("/查谱面 100001 镜像", "/查谱面 100001 反转 EX", "/查谱面 100001 EX 镜像"):
            with self.subTest(command=command), \
                 patch("ournotes_bot.application.replies.load_chart_score", return_value={"notes": []}), \
                 patch("ournotes_bot.rendering.chart_layout.render", return_value=(b"chart",)) as render:
                result = resolve_command(command, self.repo)
                self.assertTrue(result.chart_mirror)
                self.assertEqual(result.songs[0].id, 100001)
                reply = _prepare_reply(command, self.repo, self.parser)
                self.assertTrue(render.call_args.kwargs["mirror"])
                self.assertIn("镜像谱面", reply.text)

    def test_custom_chart_coverage_reaches_render_and_rejects_wrong_event_count(self):
        from ournotes_bot.commands import resolve_command
        command = "/查谱面 100001 覆盖=5/6.5/8/5/5 EX 镜像"
        expected = (5,6.5,8,5,5)
        result = resolve_command(command, self.repo)
        self.assertEqual(result.chart_coverage, expected)
        self.assertTrue(result.chart_mirror)
        self.assertEqual(result.parsed, ("chart", "100001", "EXPERT"))
        for count in (5,4):
            with patch("ournotes_bot.application.replies.load_chart_score",
                       return_value=chart_score(count)), \
                 patch("ournotes_bot.rendering.chart_layout.render",return_value=(b"chart",)) as render:
                reply = _prepare_reply(command,self.repo,self.parser)
                if count == 5:
                    self.assertEqual(render.call_args.kwargs["skill_durations"],expected)
                    self.assertIn("5/6.5/8/5/5",reply.text)
                else:
                    render.assert_not_called()
                    self.assertIsNone(reply.image)
                    self.assertIn("4 个技能点位",reply.text)
                    self.assertIn("无法应用五段覆盖时间", reply.text)
                    self.assertIn("5/6.5/8/5/5", reply.text)
                    self.assertIn("镜像谱面", reply.text)
        for value in ("5/5", "0/5/5/5/5", "-1/5/5/5/5", "nan/5/5/5/5", "5/5/5/5/inf"):
            result = resolve_command("/查谱面 100001 覆盖="+value,self.repo)
            self.assertEqual(result.status,"invalid_arguments")
            self.assertIn("五个正数",result.hint)

    def test_bare_skill_windows_match_named_option(self):
        from ournotes_bot.commands import resolve_command
        for command in ("/查谱面 100001 ex 镜像 5/6.5/8/5/5",
                        "/查谱面 100001 ex 5/6.5/8/5/5"):
            named=command.replace("5/6.5/8/5/5","覆盖=5/6.5/8/5/5")
            self.assertEqual(resolve_command(command,self.repo),resolve_command(named,self.repo))
        with patch("ournotes_bot.application.replies.load_chart_score",
                   return_value=chart_score()), \
             patch("ournotes_bot.rendering.chart_layout.render",return_value=(b"chart",)) as render:
            reply=_prepare_reply("/查谱面 100001 ex 镜像 5/5/5/5/5",self.repo,self.parser)
            self.assertEqual(reply.image,b"chart")
            self.assertTrue(render.call_args.kwargs["mirror"])
            self.assertEqual(render.call_args.kwargs["skill_durations"],(5,5,5,5,5))
        for suffix in ("5/5/5","0/5/5/5/5","-1/5/5/5/5","覆盖=5/5/5/5/5 5/5/5/5/5"):
            self.assertEqual(resolve_command("/查谱面 100001 "+suffix,self.repo).status,"invalid_arguments")
        from dataclasses import replace
        self.repo.songs=[replace(self.repo.songs[0],title="Test 24/7",titles=("Test 24/7",),localized={})]
        result=resolve_command("/查谱面 Test 24/7",self.repo)
        self.assertEqual(result.status,"success")
        self.assertFalse(result.chart_coverage)

    def test_chart_and_card_text_images_share_one_selection(self):
        from ournotes_bot.query.song_identity import direct_song_names
        with patch("ournotes_bot.commands.direct_song_names", wraps=direct_song_names) as select, \
             patch("ournotes_bot.application.replies.load_chart_score", return_value={"notes": []}), \
             patch("ournotes_bot.rendering.chart_layout.render", return_value=(b"chart",)) as render:
            result = _prepare_reply("/查谱面 100001 EXPERT", self.repo, self.parser)
        self.assertIn("768 Notes", result.text)
        self.assertEqual(result.image, b"chart")
        self.assertEqual(select.call_count, 1)
        self.assertEqual(render.call_args.args[0].id, 100001)

        for command, title, load in (
            ("/查卡 高松灯", "我们现在就在这里", "card_with_detail"),
            ("/查支援卡 高松灯", "并肩前行", "support_card_with_detail"),
        ):
            with self.subTest(command=command), \
                 patch.object(self.repo, load, side_effect=lambda card: card), \
                 patch("ournotes_bot.rendering.card_detail_layout.render", return_value=(ImagePart(b"card", 0, 1),)) as render:
                result = _prepare_reply(command, self.repo, self.parser)
                self.assertIn(title, result.text)
                self.assertEqual(result.image, b"card")
                render.assert_called_once()
                self.assertEqual(render.call_args.args[0].id, 1)

    def test_member_title_list_uses_one_image_and_preserves_ids_on_render_failure(self):
        self.repo.cards.append(replace(self.repo.cards[0], id=2, title="我们现在的约定"))
        result_pages = ((ImagePart(b"cards", 0, 2),), tuple(self.repo.cards), ((0, 2),))
        with patch("ournotes_bot.rendering.catalog_layout.render_list", return_value=result_pages):
            reply = _prepare_reply("/查卡 我们现在", self.repo, self.parser)
        self.assertEqual(reply.image, b"cards")
        self.assertFalse(reply.pages)
        self.assertEqual(reply.visible_indices, (1, 2))
        with patch("ournotes_bot.rendering.catalog_layout.render_list", side_effect=ValueError("test render failure")):
            reply = _prepare_reply("/查卡 我们现在", self.repo, self.parser)
        self.assertIsNone(reply.image)
        self.assertIn("ID 1 我们现在就在这里", reply.text)
        self.assertIn("ID 2 我们现在的约定", reply.text)

    def test_long_member_list_preserves_all_ids_on_render_and_upload_fallback(self):
        from ournotes_bot.application.replies import expand_replies, fallback_cursor, prepare_followup
        from ournotes_bot.query.continuation import Operation

        base = self.repo.cards[0]
        self.repo.cards = [
            replace(base, id=card_id, title=f"压力样本 {card_id} " + "长" * (2200 if card_id == 100 else 30),
                    localized={})
            for card_id in range(100, 150)
        ]
        expected = list(range(100, 150))

        def drain(parts, *, limit=1800):
            while True:
                yield from parts
                cursor = parts[-1].context
                if not getattr(cursor, "remaining", ()):
                    break
                parts = expand_replies([prepare_followup(cursor, Operation("continue"), self.repo)], text_limit=limit)

        def candidate_ids(parts):
            return [int(card_id) for part in parts if not part.image for card_id in
                    re.findall(r"^\d+\. ID (\d+) ", part.text, re.M)]

        with patch("ournotes_bot.application.replies.visual_asset", return_value=None), \
             patch("ournotes_bot.sources.haneoka.game_assets.asset_bytes", return_value=None):
            rendered = _prepare_reply("/查卡 压力样本", self.repo, self.parser)
            for limit in (1500, 1800):
                with self.subTest(text_limit=limit):
                    parts = list(drain(expand_replies([rendered], text_limit=limit), limit=limit))
                    self.assertEqual(len(parts), 1)
                    self.assertTrue(parts[0].image)
                    self.assertEqual([v.entity_id for v in parts[0].context.visible], expected)

            with patch("ournotes_bot.rendering.catalog_layout.render_list", side_effect=ValueError("synthetic failure")):
                text_only = _prepare_reply("/查卡 压力样本", self.repo, self.parser)
            self.assertEqual(candidate_ids(drain(expand_replies([text_only]))), expected)

        image = expand_replies([rendered])[0]
        send = AsyncMock(return_value={"id": "fixture-message"})
        message = SimpleNamespace(id="in", _api=SimpleNamespace(post_group_message=send))
        with patch("ournotes_bot.platforms.qq.qq._upload_image", side_effect=OSError("synthetic upload failure")):
            delivery = _deliver_reply(message, "fixture-group", True, image)
            with self.assertRaises(StopIteration) as stopped:
                delivery.send(None)
        self.assertEqual(stopped.exception.value.status, "fallback_pending")
        self.assertIn("/继续", send.await_args.kwargs["content"])
        resume = prepare_followup(fallback_cursor(image), Operation("continue"), self.repo)
        self.assertEqual(candidate_ids(drain(expand_replies([resume]))), expected)

    def test_member_list_image_uses_the_same_copy_for_every_live_filter(self):
        from ournotes_bot.data import Skill
        from ournotes_bot.rendering.catalog_layout import Canvas, INK

        summary = "PERFECT及以上得分+145%\n出现 GOOD 或更低判定前+155%"
        copy = "+155%P 无GOOD及以下"
        card = self.repo.cards[0]
        self.repo.cards = [replace(card, skills=(Skill("liveSkill", "演出得分", summary),),
                                   catalog={**card.catalog, "live_score_summary": summary,
                                            "member_list_skill_copy": {"liveSkill": copy},
                                            "live_score_bands": [{"value": 14500, "condition": "perfect"},
                                                                 {"value": 15500, "condition": "perfect"}]})]
        self.repo.cards.append(replace(self.repo.cards[0], id=2))
        painted = []
        original = Canvas.text

        def record(canvas, x, y, text, size=28, color=INK, bold=False, align="left", stroke=0):
            painted.append(text)
            return original(canvas, x, y, text, size, color, bold, align, stroke)

        with patch.object(Canvas, "text", record), \
             patch("ournotes_bot.application.replies.visual_asset", return_value=None), \
             patch("ournotes_bot.sources.haneoka.game_assets.asset_bytes", return_value=None):
            for command in ("/查卡 高松灯", "/查卡 基础145%", "/查卡 155%", "/查卡 PERFECT加分"):
                with self.subTest(command=command):
                    painted.clear()
                    reply = _prepare_reply(command, self.repo, self.parser)
                    pages = reply.pages or (reply,)
                    self.assertTrue(pages[0].image)
                    drawn = "".join(painted)
                    self.assertIn(copy, drawn)
                    self.assertNotIn("命中", drawn)
                    self.assertNotIn("+145%", drawn)

    def test_mixed_media_caption_requests_continue_only_beyond_current_budget(self):
        from ournotes_bot.application.replies import expand_replies, prepare_followup, reserve_progress_slot
        from ournotes_bot.query.continuation import Operation

        image = PreparedReply("图的备用文字", b"image")
        choices = PreparedReply("候选 · ID 51 · /查卡 51")
        reply = PreparedReply("", pages=(image, choices))
        send = AsyncMock(return_value={"id": "fixture-message"})
        message = SimpleNamespace(id="in", _api=SimpleNamespace(post_group_message=send))

        def caption(part):
            with patch("ournotes_bot.platforms.qq.qq._upload_image", return_value={"file_info": "fixture"}):
                delivery = _deliver_reply(message, "fixture-group", True, part)
                with self.assertRaises(StopIteration) as stopped:
                    delivery.send(None)
            self.assertTrue(stopped.exception.value.confirmed)
            return send.await_args.kwargs["content"]

        with patch("ournotes_bot.application.replies.QQ_PASSIVE_REPLY_LIMIT", 2):
            batch = expand_replies([reply])
            self.assertEqual(caption(batch[0]), "结果 1/2")
            self.assertNotIn("/继续", batch[1].text)
            reserved = reserve_progress_slot(batch)
            self.assertEqual(len(reserved), 1)
            self.assertEqual(caption(reserved[0]), "结果 1/2；/继续 发送剩余结果。")
            tail = expand_replies([prepare_followup(reserved[0].context, Operation("continue"), self.repo)])
            self.assertEqual(tail[0].text, "候选 · ID 51 · /查卡 51\n结果 2/2")
            self.assertFalse(tail[0].context.remaining)

            extra_image = expand_replies([PreparedReply("", pages=(image, choices, image))])
            self.assertEqual(caption(extra_image[0]), "结果 1/3")
            self.assertIn("/继续", extra_image[1].text)
            tail = expand_replies([prepare_followup(extra_image[1].context, Operation("continue"), self.repo)])
            self.assertEqual(caption(tail[0]), "结果 3/3；本次已全部发送。")

            pictures = expand_replies([PreparedReply("", pages=(image, image, image))])
            self.assertEqual(caption(pictures[-1]), "图片 2/3；/继续 发送其余图片。")

    def test_ai_timeout_returns_safe_text_without_image(self):
        with patch.object(self.parser, "_request", side_effect=TimeoutError("Bearer secret-value")):
            result = _prepare_reply("/问 展示迷星叫 EXPERT 完整谱面资料", self.repo, self.parser)
        self.assertIn("自然语言解析暂不可用", result.text)
        self.assertIsNone(result.image)
        self.assertNotIn("secret-value", result.text)

    def test_answer_and_render_failures_do_not_leak_raw_errors(self):
        with patch("ournotes_bot.application.replies.handle_command", side_effect=RuntimeError("Bearer secret-value")), \
             self.assertLogs("ournotes_bot.replies", level="ERROR") as log:
            result = _prepare_reply("/查曲 迷星叫", self.repo, self.parser)
        self.assertEqual(result.text, "查询暂时失败，请稍后重试。")
        self.assertIsNone(result.image)
        self.assertNotIn("secret-value", " ".join(log.output))

        with patch("ournotes_bot.rendering.song_detail_layout.render", side_effect=RuntimeError("Bearer secret-value")), \
             self.assertLogs("ournotes_bot.replies", level="WARNING") as log:
            result = _prepare_reply("/查曲 迷星叫", self.repo, self.parser)
        self.assertIn("迷星叫", result.text)
        self.assertIsNone(result.image)
        self.assertNotIn("secret-value", " ".join(log.output))

    @staticmethod
    def message(*, upload_error=None, send_error=None):
        http = SimpleNamespace(request=AsyncMock(
            side_effect=upload_error, return_value={"file_info": "fake-upload"},
        ))
        api = SimpleNamespace(
            _http=http,
            post_group_message=AsyncMock(side_effect=send_error),
            post_c2c_message=AsyncMock(side_effect=send_error),
        )
        return SimpleNamespace(id="fake-message", _api=api)

    def test_help_delivers_one_chart_or_its_matching_text(self):
        reply = _prepare_reply("/帮助 查激奏榜线", None, None)
        for group, failure in ((False, None), (True, None), (True, TimeoutError("offline"))):
            with self.subTest(group=group):
                message = self.message(upload_error=failure)
                asyncio.run(_deliver_reply(message, "target", group, reply))
                send = message._api.post_group_message if group else message._api.post_c2c_message
                send.assert_awaited_once()
                self.assertEqual(send.await_args.kwargs["msg_type"], 0 if failure else 7)
                if failure:
                    self.assertEqual(send.await_args.kwargs["content"], reply.text)
                    self.assertIn("/查激奏榜线 MyGO T10", reply.text)
                else:
                    self.assertFalse(send.await_args.kwargs["content"].strip())

    def test_upload_failure_sends_only_one_text_fallback(self):
        message = self.message(upload_error=TimeoutError("Bearer secret-value"))
        with self.assertLogs("ournotes_bot.qq", level="WARNING") as log:
            asyncio.run(_deliver_reply(message, "fake-group", True, PreparedReply("安全文字", b"image")))
        send = message._api.post_group_message
        self.assertEqual(send.await_count, 1)
        self.assertEqual(send.await_args.kwargs["msg_type"], 0)
        self.assertEqual(send.await_args.kwargs["content"], "安全文字")
        self.assertNotIn("secret-value", " ".join(log.output))

    def test_missing_upload_receipt_also_falls_back_to_text(self):
        message = self.message()
        message._api._http.request.return_value = {"error": "Bearer secret-value"}
        with self.assertLogs("ournotes_bot.qq", level="WARNING") as log:
            asyncio.run(_deliver_reply(message, "fake-group", True, PreparedReply("安全文字", b"image")))
        self.assertEqual(message._api.post_group_message.await_count, 1)
        self.assertEqual(message._api.post_group_message.await_args.kwargs["msg_type"], 0)
        self.assertNotIn("secret-value", " ".join(log.output))

    def test_private_media_success_uses_one_media_message(self):
        message = self.message()
        asyncio.run(_deliver_reply(message, "fake-user", False, PreparedReply("安全文字", b"image")))
        send = message._api.post_c2c_message
        self.assertEqual(send.await_count, 1)
        self.assertEqual(send.await_args.kwargs["msg_type"], 7)
        self.assertEqual(send.await_args.kwargs["openid"], "fake-user")
        self.assertEqual(send.await_args.kwargs["content"], " ")

    def test_media_send_timeout_is_not_blindly_retried_as_text(self):
        message = self.message(send_error=TimeoutError("Bearer secret-value"))
        with self.assertLogs("ournotes_bot.qq", level="ERROR") as log:
            asyncio.run(_deliver_reply(message, "fake-group", True, PreparedReply("安全文字", b"image")))
        send = message._api.post_group_message
        self.assertEqual(send.await_count, 1)
        self.assertEqual(send.await_args.kwargs["msg_type"], 7)
        self.assertIn("结果不确定", " ".join(log.output))
        self.assertNotIn("secret-value", " ".join(log.output))

    def test_final_text_failure_is_logged_without_retry(self):
        message = self.message(send_error=RuntimeError("Bearer secret-value"))
        with self.assertLogs("ournotes_bot.qq", level="ERROR") as log:
            asyncio.run(_deliver_reply(message, "fake-user", False, PreparedReply("安全文字")))
        send = message._api.post_c2c_message
        self.assertEqual(send.await_count, 1)
        self.assertEqual(send.await_args.kwargs["msg_type"], 0)
        self.assertEqual(send.await_args.kwargs["openid"], "fake-user")
        self.assertNotIn("secret-value", " ".join(log.output))


class CatalogRefreshScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def test_conversation_reaper_runs_without_queries_and_ready_is_idempotent(self):
        instances=[]
        class FakeClient:
            def __init__(self,**kwargs):
                self.robot=SimpleNamespace(name='Taki')
                self._refresh_task=Mock()
                self._song_traits_task=Mock(done=Mock(return_value=False))
                instances.append(self)
            def run(self,**kwargs): pass
        repository=SimpleNamespace(songs=[],event_cutoffs=SimpleNamespace(history=True))
        with tempfile.TemporaryDirectory() as folder:
            settings=Settings('fixture','',BASE,Path(folder)/'cache.json',6,qq_gateway_host='',update_notices=False)
            with patch('botpy.Client',FakeClient), patch('ournotes_bot.platforms.qq.qq.ContextStore') as contexts, \
                 patch('ournotes_bot.platforms.qq.qq.AIQueryParser') as parser, \
                 patch('ournotes_bot.platforms.qq.qq.asyncio.sleep',side_effect=[None,asyncio.CancelledError]) as sleep:
                run_bot('fixture','',repository,settings)
                client=instances[-1]
                await client.on_ready();task=client._context_expiry_task
                await client.on_ready();self.assertIs(client._context_expiry_task,task)
                with self.assertRaises(asyncio.CancelledError):await task
                contexts.return_value.sweep.assert_called_once()
                parser.return_value.sweep.assert_called_once()
                self.assertEqual([c.args for c in sleep.await_args_list],[(1,),(1,)])

    async def check_schedule(self, start, durations, expected, *, fail_first=False):
        from datetime import datetime

        clock = [datetime.fromisoformat(start).timestamp()]
        waits = []
        instances = []

        class FakeClient:
            def __init__(self, **kwargs):
                self.robot = SimpleNamespace(name="Taki")
                self._song_traits_task = Mock(done=Mock(return_value=False))
                # This fixture advances the refresh clock only; the independent
                # one-second conversation reaper has its own lifecycle tests.
                self._context_expiry_task = Mock(done=Mock(return_value=False))
                instances.append(self)

            def run(self, **kwargs):
                pass

        async def sleep(seconds):
            waits.append(seconds)
            if len(waits) == len(expected):
                raise asyncio.CancelledError
            clock[0] += seconds

        def refresh():
            clock[0] += durations.pop(0)
            if fail_first and repository.refresh.call_count == 1:
                raise OSError("synthetic refresh failure")

        async def to_thread(func):
            return func()

        repository = SimpleNamespace(songs=[], refresh=Mock(side_effect=refresh),
                                     event_cutoffs=SimpleNamespace(history=True),
                                     capture_catalog=lambda: SimpleNamespace(songs=[], cache_state="fresh"))
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings("test-app", "", BASE, Path(folder)/"cache.json", 6,
                                qq_gateway_host="", update_notices=False)
            with patch("botpy.Client", FakeClient), \
                 patch("ournotes_bot.platforms.qq.qq.time", SimpleNamespace(time=lambda: clock[0])), \
                 patch("ournotes_bot.platforms.qq.qq.asyncio.sleep", side_effect=sleep), \
                 patch("ournotes_bot.platforms.qq.qq.asyncio.to_thread", side_effect=to_thread):
                run_bot("test-app", "", repository, settings)
                client = instances[-1]
                await client.on_ready()
                task = client._refresh_task
                await client.on_ready()
                self.assertIs(client._refresh_task, task)
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertEqual(waits, expected)
        self.assertEqual(repository.refresh.call_count, len(expected) - 1)

    async def test_refresh_duration_does_not_shift_half_hour_slots(self):
        await self.check_schedule("2026-10-09T14:12:00+08:00", [60, 1900], [1080, 1740, 1700])

    async def test_boundary_and_midnight_wait_for_next_slot(self):
        for start, delay in (("2026-10-09T14:00:00+08:00", 1800),
                             ("2026-10-09T14:30:00+08:00", 1800),
                             ("2026-10-09T23:59:59.500+08:00", .5)):
            with self.subTest(start=start):
                await self.check_schedule(start, [0], [delay, 1800])

    async def test_failed_refresh_resumes_at_next_boundary(self):
        with self.assertLogs("ournotes_bot.qq", level="ERROR"):
            await self.check_schedule("2026-10-09T14:12:00+08:00", [60, 0],
                                      [1080, 1740, 1800], fail_first=True)


class SDKStartupLoopTests(unittest.TestCase):
    def setUp(self):
        policy = asyncio.get_event_loop_policy()
        self.addCleanup(asyncio.set_event_loop_policy, policy)
        asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.settings = Settings("test-app", "", BASE, Path(self.temp.name)/"cache.json", 6,
                                 qq_gateway_host="", update_notices=False)
        self.repository = SimpleNamespace(event_cutoffs=SimpleNamespace(history=True))
        self.seen = []

    def start_without_login(self, *, fail=False):
        def run(client, **kwargs):
            self.seen.append(client.loop)
            self.assertFalse(client.loop.is_closed())
            self.assertIs(asyncio.get_event_loop(), client.loop)
            client.loop.run_until_complete(asyncio.sleep(0))
            if fail:
                raise RuntimeError("synthetic SDK failure")

        # Keep the actual SDK constructor. Block network/login and SDK log files.
        with patch("botpy.Client.run", autospec=True, side_effect=run) as run_mock, \
             patch("botpy.Client.start", side_effect=AssertionError("login forbidden")), \
             patch("botpy.logging.configure_logging"), \
             patch("aiohttp.ClientSession", side_effect=AssertionError("network forbidden")):
            run_bot("test-app", "", self.repository, self.settings)
            run_mock.assert_called_once()

    def test_actual_sdk_starts_after_asyncio_run_and_releases_owned_loop(self):
        asyncio.run(asyncio.sleep(0))
        self.start_without_login()
        self.assertTrue(self.seen[0].is_closed())
        with self.assertRaises(RuntimeError):
            asyncio.get_event_loop()

    def test_actual_sdk_replaces_a_closed_current_loop(self):
        closed = asyncio.new_event_loop()
        asyncio.set_event_loop(closed)
        closed.close()
        self.start_without_login()
        self.assertIsNot(self.seen[0], closed)
        self.assertTrue(self.seen[0].is_closed())

    def test_actual_sdk_preserves_an_existing_usable_loop(self):
        existing = asyncio.new_event_loop()
        self.addCleanup(existing.close)
        asyncio.set_event_loop(existing)
        self.start_without_login()
        self.assertIs(self.seen[0], existing)
        self.assertFalse(existing.is_closed())
        self.assertIs(asyncio.get_event_loop(), existing)

    def test_sdk_failure_releases_only_the_owned_loop(self):
        asyncio.set_event_loop(None)
        with self.assertRaisesRegex(RuntimeError, "synthetic SDK failure"):
            self.start_without_login(fail=True)
        self.assertTrue(self.seen[0].is_closed())
        with self.assertRaises(RuntimeError):
            asyncio.get_event_loop()


class UpdateNoticeLifecycleTests(unittest.IsolatedAsyncioTestCase):

    async def test_ready_reconnect_events_and_disable_switch(self):
        from ournotes_bot.sources.moenotes_events import EventCutoffRepository
        instances = []
        class FakeClient:
            def __init__(self, **kwargs):
                self.robot = SimpleNamespace(name="Taki")
                self.api = SimpleNamespace()
                instances.append(self)

            def run(self, **kwargs):
                pass

        with tempfile.TemporaryDirectory() as folder:
            settings = Settings("test-app", "", BASE, Path(folder) / "cache.json", 6, qq_gateway_host="")
            notifier = Mock()
            notifier.run = AsyncMock(side_effect=lambda api: asyncio.sleep(0))
            # Keep the worker alive so a second READY cannot create a duplicate.
            stopped = asyncio.Event()
            async def worker(api):
                await stopped.wait()
            notifier.run.side_effect = worker
            with patch("botpy.Client", FakeClient), patch("ournotes_bot.platforms.qq.qq.UpdateNotifier", return_value=notifier):
                run_bot("test-app", "", SimpleNamespace(refresh_song_traits=Mock(), event_cutoffs=EventCutoffRepository(Path(folder)/'cutoffs')), settings)
                client = instances[-1]
                try:
                    await client.on_ready()
                    await asyncio.sleep(0)
                    first = client._notice_task
                    first_traits = client._song_traits_task
                    await client.on_ready()
                    self.assertIs(first, client._notice_task)
                    self.assertIs(first_traits, client._song_traits_task)
                    notifier.run.assert_awaited_once_with(client.api)
                    event = SimpleNamespace(group_openid="group", timestamp=123)
                    for name, expected in (("add_robot", "add"), ("del_robot", "remove"),
                                           ("msg_receive", "allow"), ("msg_reject", "reject")):
                        await getattr(client, "on_group_" + name)(event)
                        notifier.observe.assert_called_with("group", event=expected, timestamp=123)
                finally:
                    client._refresh_task.cancel()
                    client._notice_task.cancel()
                    client._song_traits_task.cancel()
                    await asyncio.gather(client._refresh_task, client._notice_task, client._song_traits_task, return_exceptions=True)
            with patch("botpy.Client", FakeClient), patch("ournotes_bot.platforms.qq.qq.UpdateNotifier") as constructor:
                settings = Settings("test-app", "", BASE, Path(folder) / "cache.json", 6,
                                    qq_gateway_host="", update_notices=False)
                run_bot("test-app", "", SimpleNamespace(refresh_song_traits=Mock(), event_cutoffs=EventCutoffRepository(Path(folder)/'cutoffs')), settings)
                client = instances[-1]
                await client.on_ready()
                self.assertFalse(hasattr(client, "_notice_task"))
                constructor.assert_not_called()
                client._refresh_task.cancel()
                client._song_traits_task.cancel()
                await asyncio.gather(client._refresh_task, client._song_traits_task, return_exceptions=True)


class EasterEggTests(unittest.TestCase):
    def test_no_car_question_replies_with_transparent_sticker(self):
        from io import BytesIO
        from PIL import Image
        from ournotes_bot.application.replies import recognizes_message

        image = (Path(__file__).resolve().parents[1] / "src/ournotes_bot/platforms/qq/assets/no-car.png").read_bytes()
        with Image.open(BytesIO(image)) as sticker:
            self.assertEqual(sticker.format, "PNG")
            alpha = sticker.getchannel("A")
            self.assertEqual(alpha.getpixel((0, 0)), 0)
            self.assertGreater(alpha.getpixel((sticker.width // 2, sticker.height // 2)), 240)
        repo = Mock(data_source="haneoka")
        for content in ("有车吗", "有车嘛？", "还有车么", "有没有车", "现在还有车吗？！", "有車嗎？",
                        "ycm", "YcM??", "/ycm", " <@!12345> ／YCM ？ "):
            with self.subTest(content=content):
                with patch("ournotes_bot.application.replies.files", side_effect=AssertionError("early file read")):
                    self.assertTrue(recognizes_message(content))
                reply = _prepare_reply(content, repo, None)
                self.assertEqual(reply.image, image)
                self.assertTrue(reply.original_size)
                self.assertEqual(reply.image_caption, " ")
                self.assertIsNone(reply.context)
        repo.capture_query_view.assert_not_called()

    def test_no_car_question_must_match_the_whole_command(self):
        from ournotes_bot.application.replies import easter_egg_reply, recognizes_message

        for content in ("没有车", "你有车吗", "有车吗是什么意思", "ycm123", "ycm 怎么用", "/ycmm"):
            with self.subTest(content=content):
                self.assertFalse(recognizes_message(content))
                self.assertIsNone(easter_egg_reply(content))
        for content in ("/问 有车吗", "/聊 ycm", "/查曲 ycm", "ycm\n/帮助"):
            self.assertIsNone(easter_egg_reply(content), content)

    def test_no_car_text_fallback(self):
        with patch("ournotes_bot.application.replies.files") as resources:
            resources.return_value.joinpath.return_value.read_bytes.side_effect = FileNotFoundError()
            reply = _prepare_reply("有车吗", None, None)
        self.assertIsNone(reply.image)
        self.assertEqual(reply.text, "没有车")
        message = ReplyPipelineTests.message(upload_error=TimeoutError())
        asyncio.run(_deliver_reply(message, "target", True, _prepare_reply("ycm", None, None)))
        self.assertEqual(message._api.post_group_message.await_args.kwargs["content"], "没有车")

    def test_original_image_without_repository_or_ai(self):
        import hashlib
        for content in ("/查卡 947", "查卡 947", "／查卡 947", "<@!12345> /查卡  947", " /查卡\t947 ",
                        "/查卡 港服 947", "/查卡 jp 947"):
            with self.subTest(content=content), patch(
                "ournotes_bot.application.replies.resolve_command", side_effect=AssertionError("normal query called")
            ), patch("ournotes_bot.application.replies.catalog_version", side_effect=AssertionError("catalog called")):
                reply = _prepare_reply(content, None, None)
                self.assertEqual(hashlib.sha256(reply.image).hexdigest(),
                                 "4f0d407c54f31f9ed3c590b221ab7aabd91ea9aee6f739cb8416c7603be8b9bd")
                self.assertIsNone(reply.context)

    def test_other_queries_keep_the_normal_route(self):
        from ournotes_bot.platforms.qq.qq import _easter_egg_reply
        for content in ("/查卡 1", "/查卡 9470", "/查卡 0947", "/查卡 947 SSR",
                        "/查卡面 947", "/查留影卡面 947", "/查留影卡 947", "/查角色卡 947", "/card 947", "/查支援卡 947",
                        "/问 查卡 947", "/查卡947", "/查卡 947\n/查曲 MyGO"):
            with self.subTest(content=content):
                self.assertIsNone(_easter_egg_reply(content))
        with patch("ournotes_bot.application.replies.resolve_command", side_effect=RuntimeError("normal route")) as resolve:
            reply = _prepare_reply("/查卡 947 SSR", None, None)
        resolve.assert_called_once()
        self.assertIsNone(reply.image)

    def test_missing_asset_does_not_fall_through_to_card_query(self):
        with patch("ournotes_bot.application.replies.files") as resources, patch(
            "ournotes_bot.application.replies.resolve_command", side_effect=AssertionError("normal query called")
        ):
            resources.return_value.joinpath.return_value.read_bytes.side_effect = FileNotFoundError()
            reply = _prepare_reply("/查卡 947", None, None)
        self.assertIn("彩蛋图片暂时不可用", reply.text)
        self.assertIsNone(reply.image)

    def test_media_delivery_and_upload_fallback(self):
        reply = _prepare_reply("/查卡 947", None, None)
        for group in (True, False):
            with self.subTest(group=group):
                message = ReplyPipelineTests.message()
                asyncio.run(_deliver_reply(message, "target", group, reply))
                send = message._api.post_group_message if group else message._api.post_c2c_message
                self.assertEqual(send.await_count, 1)
                self.assertEqual(send.await_args.kwargs["msg_type"], 7)
                self.assertEqual(send.await_args.kwargs["content"], " ")
        message = ReplyPipelineTests.message(upload_error=TimeoutError())
        asyncio.run(_deliver_reply(message, "target", True, reply))
        self.assertEqual(message._api.post_group_message.await_count, 1)
        self.assertEqual(message._api.post_group_message.await_args.kwargs["content"], reply.text)


if __name__ == "__main__":
    unittest.main()
