"""Captured replies and drawing source boundaries without QQ transport."""
import sys
import subprocess
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from PIL import Image
from ournotes_bot.data import Song, Chart
from ournotes_bot.application import replies
from ournotes_bot.application.reply_preparation import prepare_chart_reply, prepare_song_reply
from ournotes_bot.domain.query_policy import CURRENT_POLICY, ExecutionPolicy
from ournotes_bot.rendering import haneoka_theme as theme, chart_layout, song_detail_layout, html_sheet
from ournotes_bot.sources.chart_data import ChartData
from ournotes_bot.sources.errors import ChartDataError

class ReplyPreparationTests(unittest.TestCase):
    def song(self):
        return Song(1,'歌曲',('歌曲',),'乐队','','','','','jacket',(Chart('EXPERT',25,25,None,'chart'),))

    def test_capture_once_and_source_failure_remains_distinct(self):
        song=self.song(); score={'events':{'bpm':[{'bpm':120,'tick':0}], 'skill':[]}}
        load=Mock(return_value=score)
        chart=prepare_chart_reply(song,song.charts,'moenotes','zh',load_score=load)
        self.assertIs(chart.score,score); self.assertIn('Note：暂无资料',chart.text)
        load.assert_called_once_with(song,song.charts[0])
        load.reset_mock()
        detail=prepare_song_reply(song,'moenotes','zh',load_score=load)
        self.assertIs(detail.score,score); self.assertIn('? Note',detail.text)
        load.assert_called_once_with(song,song.charts[0])
        failed=prepare_chart_reply(song,song.charts,'moenotes','zh',load_score=Mock(side_effect=ChartDataError('offline')))
        self.assertIsNone(failed.score);self.assertEqual(failed.notice,'谱面暂不可用')

    def test_chart_identity_requires_a_current_release_and_source(self):
        song = self.song()
        chart = ChartData({}, "haneoka", "release", "source", "cached", "intl")
        for data, expected in ((chart, ("intl", "release", "source")),
                               (replace(chart, cache_state="stale"), None),
                               (replace(chart, source_id=""), None)):
            with self.subTest(data=data):
                load = Mock(return_value=data)
                result = prepare_chart_reply(song, song.charts, "haneoka", "zh", load_data=load)
                self.assertEqual(result.chart_version, expected)
                load.assert_called_once()

    def test_shared_capture_checks_snapshot_artwork_and_public_access(self):
        sheet = html_sheet.HtmlSheet("song", {}, {"cover": b"one"}, 800)
        gate = replies.QueryGate(2, 4)
        options = dict(candidate=SimpleNamespace(version=("v1", "")), locale="zh",
                       catalog=SimpleNamespace(cache_state="cached"), chart_version=("jp", "r", "s"))
        socket_path = str(Path.cwd() / "unconnected.sock")
        with patch.dict(os.environ, OURNOTES_HTML_SOCKET=socket_path), \
             patch.object(html_sheet, "_render", side_effect=lambda *args: object()) as draw, \
             gate.public_render_batch(("group",)):
            initial = replies._capture(sheet, **options)
            self.assertIs(replies._capture(sheet, **options), initial)
            self.assertEqual(draw.call_count, 1)
            for changed in (replace(sheet, assets={"cover": b"two"}), replace(sheet, model={"id": 1}),
                            replace(sheet, scale=2)):
                self.assertIsNot(replies._capture(changed, **options), initial)
            for fields in (dict(candidate=SimpleNamespace(version=("v2", ""))), dict(locale="en"),
                           dict(chart_version=("jp", "r", "new")), dict(chart_version=None),
                           dict(catalog=SimpleNamespace(cache_state="stale")), dict(candidate=None)):
                self.assertIsNot(replies._capture(sheet, **(options | fields)), initial)
            for variable, value in ((CURRENT_POLICY, ExecutionPolicy(haneoka_unpublished=True)),
                                    (replies.PRIVATE_IMAGE_OUTPUT, True)):
                token = variable.set(value)
                try:
                    self.assertIsNot(replies._capture(sheet, **options), initial)
                finally:
                    variable.reset(token)
        self.assertFalse(gate._render_batches)

    def test_failed_owner_does_not_fail_waiting_or_queued_requests(self):
        batch = html_sheet.RenderBatch()
        started, waiting = threading.Event(), threading.Event()
        original_wait = batch._changed.wait
        end = time.monotonic() + 5

        def wait(timeout):
            waiting.set()
            return original_wait(timeout)

        def fail():
            started.set()
            self.assertTrue(waiting.wait(3))
            raise TimeoutError("first request expired")

        retry = Mock(return_value=b"complete")
        with patch.object(batch._changed, "wait", wait), ThreadPoolExecutor(2) as pool:
            first = pool.submit(batch.capture, "same", fail, end)
            self.assertTrue(started.wait(3))
            second = pool.submit(batch.capture, "same", retry, end)
            with self.assertRaisesRegex(TimeoutError, "first request expired"):
                first.result(5)
            self.assertEqual(second.result(5), b"complete")
        self.assertEqual(batch.capture("same", retry, end), b"complete")
        with self.assertRaises(TimeoutError):
            batch.capture("same", retry, time.monotonic() - 1)
        retry.assert_called_once_with()

    def test_help_routes_aliases_to_one_offline_chart_and_the_same_text(self):
        from io import BytesIO
        from ournotes_bot.commands import handle_command
        from ournotes_bot.domain.query_images import PRIVATE_IMAGE_BYTES

        for request, sample in (("<@!123> ／帮助　／查曲", "/查曲 MyGO 绿 EX24"),
                                ("/help SONGS", "/song MyGO green EX24"),
                                ("/ヘルプ 譜面", "/譜面 迷星叫"),
                                ("/菜单 查支援卡", "/查留影卡 灯+爱音"),
                                ("/帮助 查榜線 查崗", "/查榜线 查岗 T10"),
                                ("/帮助 切换服务器", "/主服务器 重置"),
                                ("/帮助 /3", "/2 HD 5")):
            with self.subTest(request=request):
                self.assertTrue(replies.recognizes_message(request))
                reply = replies.prepare_reply(request, None, None)
                self.assertEqual(reply.processing_route, "direct")
                self.assertEqual(reply.text, handle_command(request, None))
                self.assertIn(sample, reply.text)
                self.assertIsNone(reply.context)
                self.assertLess(len(reply.image), PRIVATE_IMAGE_BYTES)
                with Image.open(BytesIO(reply.image)) as image:
                    self.assertEqual(image.width, 1080)
                    image.verify()

    def test_player_help_illustrates_the_requested_watch_example(self):
        from ournotes_bot.rendering.help_diagram import Statechart

        for board in ("查榜线", "查激奏榜线"):
            parent = replies.prepare_reply("/帮助 " + board, None, None)
            with patch.object(Statechart, "command", autospec=True, side_effect=Statechart.command) as draw:
                replies.render_guide.cache_clear()
                focused = replies.prepare_reply(f"/帮助 {board} 查岗", None, None)
            self.assertEqual(focused.text, parent.text)
            self.assertNotEqual(focused.image, parent.image)
            self.assertEqual(draw.call_count, 1)
            self.assertIn(f"/{board} 查岗 ", draw.call_args.args[2])

    def test_guide_examples_fit_one_line_and_use_live_command_heads(self):
        from ournotes_bot.domain.command_help import GUIDES, Guide
        from ournotes_bot.rendering.help_chart import _DRAW
        from ournotes_bot.rendering.help_diagram import Statechart

        # Exercise the artwork-free installation too. The renderer rejects text
        # that cannot fit a single line at the minimum mobile type size.
        draw_command = Statechart.command
        with patch("ournotes_bot.rendering.help_diagram.icon", return_value=None), \
                patch("socket.socket.connect", side_effect=AssertionError("network")):
            for locale, topics in GUIDES.items():
                self.assertEqual(set(_DRAW), {key for key, item in topics.items() if isinstance(item, Guide)})
                for guide in topics.values():
                    if not isinstance(guide, Guide):
                        continue
                    with self.subTest(locale=locale, command=guide.command):
                        with patch.object(Statechart, "command", autospec=True, side_effect=draw_command) as draw:
                            chart = _DRAW[guide.topic](guide)
                            chart.add_options(guide)
                        with chart.image:
                            self.assertEqual(chart.width, 1080)
                            self.assertLessEqual(chart.height, 1600)
                        rendered = [call.args[2] for call in draw.call_args_list]
                        self.assertTrue(rendered)
                        self.assertTrue(all(line in guide.text() for line in rendered), rendered)
                        for example in guide.examples:
                            self.assertTrue(replies.recognizes_message(example), example)

    def test_help_index_unknown_topics_and_art_instructions_only_use_text(self):
        index = replies.prepare_reply("/帮助", None, None)
        self.assertIsNone(index.image)
        for arg in ("无此指令", "/查曲 25.5", "/聊 帮我查", "查分数表", "预测线"):
            self.assertEqual(replies.prepare_reply("/帮助 " + arg, None, None), index)
        for arg, sample in (("查卡面", "/查卡面 65"), ("查留影卡面", "/查留影卡面 51"),
                            ("查支援卡面", "/查留影卡面 51"), ("查SNAP卡面", "/查留影卡面 51")):
            reply = replies.prepare_reply("/帮助 " + arg, None, None)
            self.assertIsNone(reply.image)
            self.assertIn(sample, reply.text)
            self.assertEqual(len(reply.text.splitlines()), 1)

    def test_help_drawing_failure_preserves_examples_without_retrying_the_query(self):
        from ournotes_bot.commands import handle_command

        with patch.object(replies, "render_guide", side_effect=OSError("missing font")), \
             self.assertLogs("ournotes_bot.replies", level="WARNING"):
            reply = replies.prepare_reply("/帮助 查曲", None, None)
        self.assertIsNone(reply.image)
        self.assertEqual(reply.text, handle_command("/帮助 查曲", None))
        self.assertIn("整数", reply.text)
        self.assertIn("条件可乱序，英文不分大小写", reply.text)
        self.assertIn("/查曲 ex24 绿 mygo", reply.text)
        self.assertIn("25-27", reply.text)
        self.assertIn("11月", reply.text)
        self.assertIn("/查曲 迷 叫", reply.text)

    def test_shared_entry_recognition_is_read_only_and_leaves_other_plugins(self):
        from ournotes_bot.application.replies import recognizes_message
        for text in ('/帮助', '／查曲 MyGO', '/song a', '/查角色 1', '/查卡池', '/查活动',
                     '/查榜线', '/问 下一页', '/继续', '/问 MyGO的歌曲', '/other\n/查SNAP EX'):
            self.assertTrue(recognizes_message(text), text)
        for text in ('普通聊天', '/other-plugin hello', '', '帮我看看最适合什么队伍'):
            self.assertFalse(recognizes_message(text), text)

    def test_long_page_text_keeps_continuation_suffix_inside_budget(self):
        from ournotes_bot.application.replies import PreparedReply, expand_replies
        pages = expand_replies([PreparedReply('', pages=(PreparedReply('字'*1790), PreparedReply('尾')))])
        self.assertTrue(all(len(page.text) <= 1800 for page in pages))
        self.assertEqual(sum(page.text.count('字') for page in pages), 1790)

    def test_module_import_does_not_load_qq(self):
        run=subprocess.run([sys.executable,'-B','-c',
            'import sys; import ournotes_bot.application.reply_preparation; import ournotes_bot.application.replies; import ournotes_bot.application.backend_bootstrap; assert "botpy" not in sys.modules; assert "ournotes_bot.platforms.qq.qq" not in sys.modules'],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)

    def test_capture_game_bytes_once_and_close_owned_art_on_failure(self):
        art=Image.new('RGB',(10,10)); source=Mock(return_value=b'captured')
        with theme.game_assets(source):
            with self.assertRaisesRegex(RuntimeError,'paint'):
                with theme.prepared_render_assets([('x',(10,10))],lambda *a:art,['icon']) as assets:
                    source.side_effect=AssertionError('late source access')
                    self.assertEqual(theme.game_asset('icon'),b'captured')
                    self.assertEqual(theme.game_asset('icon'),b'captured')
                    with self.assertRaises(KeyError):theme.game_asset('unprepared')
                    raise RuntimeError('paint')
        source.assert_called_once_with('icon')
        with self.assertRaises(ValueError):art.getpixel((0,0))

    def test_renderers_cannot_load_after_canvas_allocation(self):
        for module in (chart_layout,song_detail_layout):
            with self.subTest(renderer=module.__name__):
                started=False
                def load(*args):
                    self.assertFalse(started,'drawing performed source access')
                    return Image.new('RGBA',args[1]) if len(args)>1 else None
                from ournotes_bot.rendering import song_art
                original=song_art.Canvas
                def canvas(*args,**kwargs):
                    nonlocal started
                    started=True
                    return original(*args,**kwargs)
                with theme.game_assets(load), patch.object(song_art,'Canvas',canvas), patch.object(chart_layout,'draw_note'), patch('socket.socket.connect',side_effect=AssertionError('network')):
                    song=self.song()
                    score={'events':{'bpm':[{'t':0,'bpm':120}]},'notes':[{'type':'tap','pos':3,'size':4,'t':9600}]}
                    if module is chart_layout:result=module.render(song,song.charts,score,'EXPERT',load=load)
                    else:result=module.render(song,score,load=load)
                    self.assertTrue(result)
