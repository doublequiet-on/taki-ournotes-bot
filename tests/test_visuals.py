"""Visual contracts: correct labels, bounded text and readable complete details."""
from __future__ import annotations

from dataclasses import replace
import io
import hashlib
import tempfile
from collections import OrderedDict
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageChops, ImageDraw

from ournotes_bot.data import Card, Chart, Skill, Song, SupportCard
from ournotes_bot import visuals
from ournotes_bot.domain.query_policy import CURRENT_POLICY, ExecutionPolicy
from ournotes_bot.rendering import song_html


class VisualTests(unittest.TestCase):
    @staticmethod
    def png(colour):
        with Image.new('RGB', (18, 12), colour) as image, io.BytesIO() as stream:
            image.save(stream, format='PNG')
            return stream.getvalue()

    def test_encoded_art_rechecks_changed_files_and_never_reuses_unpublished_decodes(self):
        first, second = self.png("red"), self.png("blue")
        url = "https://fixture.invalid/jacket"
        with tempfile.TemporaryDirectory() as tmp, patch.object(visuals, 'runtime_data_dir', return_value=Path(tmp)), \
             patch.object(visuals, '_VERIFIED_ART', OrderedDict()), patch.object(Image, 'open', wraps=Image.open) as decode:
            fetch = Mock(return_value=first)
            self.assertEqual(visuals.encoded_visual_asset(url, fetch=fetch), first)
            self.assertEqual(visuals.encoded_visual_asset(url, fetch=fetch), first)
            self.assertEqual(decode.call_count, 1)
            target, = (Path(tmp) / "asset-cache").glob("*.png")
            target.write_bytes(second)
            self.assertEqual(visuals.encoded_visual_asset(url, fetch=fetch), second)
            token = CURRENT_POLICY.set(ExecutionPolicy(haneoka_unpublished=True))
            try:
                self.assertEqual(visuals.encoded_visual_asset(url, fetch=fetch), second)
            finally:
                CURRENT_POLICY.reset(token)
            self.assertEqual(decode.call_count, 3)
            fetch.return_value = b"broken"
            target.write_bytes(b"broken")
            self.assertIsNone(visuals.encoded_visual_asset(url, fetch=fetch))
            self.assertEqual(len(visuals._VERIFIED_ART), 2)

    def test_song_thumbnail_budget_keys_on_original_bytes_and_size(self):
        red, blue = self.png("red"), self.png("blue")
        with patch.object(song_html, '_covers', OrderedDict()), patch.object(song_html, '_cover_bytes', 0):
            cover = song_html._cover_thumbnail
            first = cover(red, (9, 6))
            self.assertIs(cover(red, (9, 6)), first)
            self.assertNotEqual(cover(red, (6, 4)), first)
            with patch.object(song_html, '_COVER_BUDGET', len(first) + 10):
                last = cover(blue, (9, 6))
                self.assertNotEqual(last, first)
                self.assertEqual((len(song_html._covers), song_html._cover_bytes), (1, len(last)))
            with patch.object(song_html, '_COVER_BUDGET', 1):
                self.assertEqual(cover(red, (9, 6)), first)
                self.assertEqual(list(song_html._covers.values()), [last])

    def test_tracker_activity_art_is_admitted_by_application_and_cached_after_decode(self):
        from ournotes_bot.application.replies import visual_asset
        from ournotes_bot.sources import moenotes_events as source
        url=source.asset_url('jp','jacket','jkt_001_100001')
        banner=source.event_banner_url('jp','04/Banner/event_banner_00004.png')
        for region in ('jp','tw','kr','en'):
            self.assertTrue(source.is_event_artwork_url(source.asset_url(region,'jacket','jkt_001_100001'),region))
        self.assertFalse(source.is_event_artwork_url(url,'en'))
        raw=io.BytesIO();Image.new('RGB',(16,8),'red').save(raw,format='WEBP')
        with tempfile.TemporaryDirectory() as tmp,patch.object(visuals,'runtime_data_dir',return_value=Path(tmp)), \
             patch.object(source,'public_get',return_value=(raw.getvalue(),{'content-type':'image/webp'})) as fetch, \
             patch.object(visuals,'urlopen',side_effect=AssertionError('unscoped fallback')):
            # The generic loader alone rejects these regional URLs before I/O.
            self.assertIsNone(visuals._asset(url,(8,8)))
            fetch.assert_not_called()
            for value in (url,banner):
                image=visual_asset(value,(8,8));self.assertIsNotNone(image);image.close()
                image=visual_asset(value,(8,8));image.close()
            self.assertEqual(fetch.call_count,2)
            fetch.return_value=(b'<html>error</html>',{'content-type':'text/html'})
            self.assertIsNone(visual_asset(source.asset_url('jp','jacket','broken'),(8,8)))
            self.assertEqual(len(list((Path(tmp)/'asset-cache').glob('*.png'))),2)
            for value in (url.replace('/jp/ja/','/jp/en/'),url+'?other=1',url.replace('assets.bdon.moe','evil.invalid'),url.replace('100001.webp','100002.webp')):
                self.assertFalse(source.is_event_artwork_url(value))
                with self.assertRaises(source.SourceError):source.download_event_artwork(value)
            self.assertEqual(fetch.call_count,3)

    def test_fixed_icons_reject_redirects_status_and_excess_before_decode(self):
        from urllib.request import Request
        handler=visuals._NoAssetRedirect()
        for code in (301,302,303,307,308):
            with self.subTest(code=code),self.assertRaisesRegex(ValueError,'redirect forbidden'):
                handler.redirect_request(Request(visuals.BASE+'/images/CardType1.webp'),None,code,'',{},'http://127.0.0.1/private')
        for status,length,raw,reads in ((302,None,b'',0),(200,'6000001',b'',0),
                (200,'invalid',b'',0),(200,None,b'x'*6000001,1),(200,'6000000',b'x'*6000000,1)):
            response=Mock(status=status,headers={} if length is None else {'Content-Length':length})
            response.read.return_value=raw
            response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
            opener=Mock();opener.open.return_value=response
            with self.subTest(status=status,length=length),patch.object(visuals,'build_opener',return_value=opener) as build:
                if len(raw)==6000000:
                    self.assertEqual(visuals._fixed_icon_bytes(visuals.BASE+'/images/CardType1.webp',visuals.BASE+'/'),raw)
                else:
                    with self.assertRaises(ValueError):visuals._fixed_icon_bytes(visuals.BASE+'/images/CardType1.webp',visuals.BASE+'/')
                self.assertIsInstance(build.call_args.args[0],visuals._NoAssetRedirect)
                self.assertEqual(response.read.call_count,reads)
                if reads:response.read.assert_called_once_with(6000001)

    def test_fixed_icon_rejection_has_no_injected_or_legacy_fallback(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(visuals,'runtime_data_dir',return_value=Path(tmp)), \
             patch.object(visuals,'_fixed_icon_bytes',side_effect=ValueError('blocked')) as fixed, \
             patch.object(visuals,'urlopen') as legacy,patch.object(visuals.aiohttp,'ClientSession') as asynchronous:
            injected=Mock(side_effect=AssertionError('fixed icon bypass'))
            for url in (visuals.BASE+'/images/CardType1.webp',*visuals.MISSION_ICON_URLS.values()):
                self.assertIsNone(visuals._asset(url,(8,8),fetch=injected))
            self.assertIsNone(visuals._asset('https://evil.invalid/icon.webp',(8,8)))
            self.assertEqual(fixed.call_count,1+len(visuals.MISSION_ICON_URLS))
            injected.assert_not_called();legacy.assert_not_called();asynchronous.assert_not_called()
            self.assertFalse(list(Path(tmp).rglob('*.png')))

    def setUp(self):
        self.song = Song(100001, "迷星叫", ("迷星叫",), "MyGO!!!!!", "", "", "", "", "",
                         (Chart("EXPERT", 25, 25.5, 768, ""),))

    def test_invalid_download_is_not_cached_and_next_call_recovers(self):
        raw = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(raw, format="WEBP")
        url = visuals.ASSETS + "/MemberCard/1/member_full.webp"
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(visuals, "runtime_data_dir", return_value=Path(tmp)), \
             patch.object(visuals, "urlopen", side_effect=[io.BytesIO(b"<html>error</html>"), io.BytesIO(raw.getvalue())]) as fetch:
            self.assertIsNone(visuals._asset(url, (8, 8)))
            self.assertFalse(list((Path(tmp) / "asset-cache").iterdir()))
            image = visuals._asset(url, (8, 8))
            self.assertIsNotNone(image)
            image.close()
            cached = visuals._asset(url, (8, 8))
            cached.close()
            self.assertEqual(fetch.call_count, 2)

    def test_existing_bad_asset_is_retried_without_losing_transparency(self):
        raw = io.BytesIO()
        Image.new("RGBA", (8, 4), (255, 0, 0, 100)).save(raw, format="PNG")
        url = visuals.ASSETS + "/MemberCard/1/member_full.webp"
        with tempfile.TemporaryDirectory() as tmp, patch.object(visuals, "runtime_data_dir", return_value=Path(tmp)):
            cache = Path(tmp) / "asset-cache"
            cache.mkdir()
            path = cache / (hashlib.sha256(url.encode()).hexdigest() + ".png")
            path.write_bytes(b"<html>old error</html>")
            with patch.object(visuals, "urlopen", return_value=io.BytesIO(raw.getvalue())) as fetch:
                image = visuals._asset(url, (8, 8), contain=True)
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.size, (8, 4))
            self.assertEqual(image.getpixel((0, 0))[3], 100)
            image.close()
            self.assertEqual(path.read_bytes(), raw.getvalue())
            self.assertEqual(fetch.call_count, 1)
            self.assertFalse(list(cache.glob("*.tmp")))

    def test_truncated_image_does_not_publish_and_failed_replace_cleans_up(self):
        raw = io.BytesIO()
        Image.new("RGB", (16, 16), "red").save(raw, format="PNG")
        url = visuals.ASSETS + "/MemberCard/1/member_full.webp"
        with tempfile.TemporaryDirectory() as tmp, patch.object(visuals, "runtime_data_dir", return_value=Path(tmp)):
            with patch.object(visuals, "urlopen", return_value=io.BytesIO(raw.getvalue()[:45])):
                self.assertIsNone(visuals._asset(url, (8, 8)))
            with patch.object(visuals, "urlopen", return_value=io.BytesIO(raw.getvalue())), \
                 patch.object(visuals.os, "replace", side_effect=OSError("disk failure")):
                self.assertIsNone(visuals._asset(url, (8, 8)))
            self.assertFalse(list((Path(tmp) / "asset-cache").iterdir()))

    def capture(self, render):
        calls = []
        canvas_sizes = []
        original = ImageDraw.ImageDraw.text
        encoder = visuals._bytes

        def encode(image):
            canvas_sizes.append(image.size)
            return encoder(image)

        def text(draw, xy, value, *args, **kwargs):
            box = draw.textbbox(xy, value, font=kwargs["font"])
            calls.append((str(value), box))
            return original(draw, xy, value, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", text), patch.object(visuals, "_asset", return_value=None), \
             patch.object(visuals, "_bytes", side_effect=encode):
            raw = render()
        image = Image.open(io.BytesIO(raw))
        for value, (left, top, right, bottom) in calls:
            self.assertGreaterEqual(left, 0, value)
            self.assertGreaterEqual(top, 0, value)
            # Text coordinates belong to the drawing canvas, before the shared
            # upload encoder uniformly scales oversized images.
            self.assertLessEqual(right, canvas_sizes[-1][0], value)
            self.assertLessEqual(bottom, canvas_sizes[-1][1] - 32, value)
        image.close()
        return calls

    def test_filtered_or_reordered_charts_keep_difficulty_identity(self):
        normal = Chart("NORMAL", 13, 13, 408, "")
        with patch.object(visuals, "_asset", return_value=None), \
             patch.object(visuals, "_difficulty_badge", wraps=visuals._difficulty_badge) as badges:
            visuals.render_song_list([replace(self.song, charts=(*self.song.charts, normal))], "EX/NM")
        self.assertEqual([(c.args[1], c.args[2]) for c in badges.call_args_list],
                         [("EASY", "—"), ("NORMAL", "13"), ("HARD", "—"), ("EXPERT", "25")])
        with patch.object(visuals, "_asset", return_value=None), \
             patch.object(visuals, "_difficulty_badge", wraps=visuals._difficulty_badge) as badges:
            visuals.render_chart(self.song, self.song.charts)
        self.assertEqual(badges.call_args.args[1:3], ("EXPERT", "25"))

    def test_long_titles_and_full_page_do_not_overlap_badges_or_footer(self):
        songs = [replace(self.song, id=100001 + i, title="很长的标题LongTitle" * 20) for i in range(16)]
        calls = self.capture(lambda: visuals.render_song_list(songs, "长度检查", footer="第 1/6 页\n下一页：/查曲 页2"))
        self.assertIn("下一页：/查曲 页2", [text for text, _ in calls])
        title_boxes = [box for text, box in calls if "Long" in text or "很长" in text]
        self.assertTrue(title_boxes)
        self.assertTrue(all(box[2] < 1360 for box in title_boxes))
        self.assertEqual(sum(text == "EXPERT" for text, _ in calls), 16)

    def test_localized_headers_and_missing_assets_stay_in_canvas(self):
        for locale in ("zh", "en", "ja"):
            with self.subTest(locale=locale):
                self.capture(lambda: visuals.render_song_list([self.song], "MyGO!!!!!", locale))
                self.capture(lambda: visuals.render_song_list([], "MyGO!!!!!", locale))

    def test_song_header_hierarchy_and_native_mark_fallback(self):
        from ournotes_bot.sources.haneoka.song_traits import SongTraits
        song = replace(self.song, traits=SongTraits(2, ("JUST", "JUST", "COMBO")))
        for render in (lambda: visuals.render_song_list([song], "蓝色"),
                       lambda: visuals.render_chart(song, song.charts)):
            # With a real asset-shaped RGBA mark, no color words replace the icon.
            native = Image.new("RGBA", (76, 76), "blue")
            length = ImageDraw.ImageDraw.textlength
            def fractional(draw, text, *args, **kwargs):
                return length(draw, text, *args, **kwargs) + 0.25
            # Noto on Linux yields fractional advances; a rounded-down chip must not clip its last glyph.
            mission_native = Image.new("RGBA", (64, 64), "white")
            with patch.object(visuals, "_song_marks", return_value={2: native}), \
                 patch.object(visuals, "_mission_marks", return_value={
                     "JUST": mission_native, "COMBO": mission_native,
                 }), \
                 patch.object(ImageDraw.ImageDraw, "textlength", fractional), \
                 patch.object(visuals, "_mission_icon", wraps=visuals._mission_icon) as icons:
                calls = self.capture(render)
            title = next(box for text, box in calls if text == song.title)
            labels = [(text, box) for text, box in calls if text in {"JUST", "COMBO"}]
            self.assertEqual([text for text, _ in labels], ["JUST", "JUST", "COMBO"])
            self.assertEqual([call.args[2] for call in icons.call_args_list],
                             ["JUST", "JUST", "COMBO"])
            chip_top = min(box[1] for _, box in labels)
            chip_bottom = max(box[3] for _, box in labels)
            identity = next(box for text, box in calls if text.startswith("ID "))
            self.assertLess(title[3], chip_top)
            self.assertLess(chip_bottom, identity[1])
            self.assertFalse(any("属性：" in text or "颜色：" in text for text, _ in calls))
        missing = self.capture(lambda: visuals.render_chart(song, song.charts))
        self.assertTrue(any("绀碧（图标暂缺）" in text for text, _ in missing))

    def test_three_mission_marks_have_distinct_pixels_and_keep_labels(self):
        from ournotes_bot.sources.haneoka.song_traits import SongTraits

        sample = Image.new("RGB", (78, 26), visuals.SURFACE)
        draw = ImageDraw.Draw(sample)
        native = Image.new("RGBA", (64, 64), "white")
        for index, mission in enumerate(("JUST", "COMBO", "LUCK")):
            visuals._mission_icon(sample, draw, mission, native, index * 26, 2, 20)
        tiles = [sample.crop((index * 26, 2, index * 26 + 20, 22)).tobytes()
                 for index in range(3)]
        self.assertEqual(len(set(tiles)), 3)

        song = replace(self.song, traits=SongTraits(2, ("JUST", "COMBO", "LUCK")))
        marks = {kind: native for kind in ("JUST", "COMBO", "LUCK")}
        with patch.object(visuals, "_mission_marks", return_value=marks):
            calls = self.capture(lambda: visuals.render_song_list([song], "激奏"))
        self.assertEqual([text for text, _ in calls if text in {"JUST", "COMBO", "LUCK"}],
                         ["JUST", "COMBO", "LUCK"])

        for render in (lambda: visuals.render_chart(song, song.charts),):
            with patch.object(visuals, "_mission_marks", return_value=marks), \
                 patch.object(visuals, "_mission_icon", wraps=visuals._mission_icon) as icons:
                calls = self.capture(render)
            self.assertEqual([call.args[2] for call in icons.call_args_list],
                             ["JUST", "COMBO", "LUCK"])
            self.assertEqual([text for text, _ in calls if text in {"JUST", "COMBO", "LUCK"}],
                             ["JUST", "COMBO", "LUCK"])

    def test_mission_marks_use_game_assets_and_missing_icon_keeps_label(self):
        from ournotes_bot.sources.haneoka.song_traits import SongTraits

        song = replace(self.song, traits=SongTraits(2, ("JUST", "COMBO", "LUCK")))
        native = Image.new("RGBA", (64, 64), "white")

        def load(url, size, *, contain=False):
            self.assertIn(url, visuals.MISSION_ICON_URLS.values())
            self.assertTrue(url.endswith(("Icon_gekisou_just.png",
                                           "Icon_gekisou_combo.png",
                                           "Icon_gekisou_luck.png")))
            self.assertEqual(size, (64, 64))
            self.assertTrue(contain)
            return None if url.endswith("_luck.png") else native

        with patch.object(visuals, "_asset", side_effect=load) as assets:
            marks = visuals._mission_marks([song, song])
        self.assertEqual(assets.call_count, 3)
        self.assertIsNone(marks["LUCK"])
        with patch.object(visuals, "_mission_marks", return_value=marks), \
             patch.object(visuals, "_mission_icon", wraps=visuals._mission_icon) as icons:
            calls = self.capture(lambda: visuals.render_song_list([song], "激奏"))
        self.assertEqual([call.args[2] for call in icons.call_args_list], ["JUST", "COMBO"])
        self.assertEqual([text for text, _ in calls if text in {"JUST", "COMBO", "LUCK"}],
                         ["JUST", "COMBO", "LUCK"])

    def test_long_mission_sequence_and_title_keep_identity_below(self):
        from ournotes_bot.sources.haneoka.song_traits import SongTraits
        song = replace(self.song, title="长标题" * 20, traits=SongTraits(1, ("COMBO",) * 16, True))
        calls = self.capture(lambda: visuals.render_song_list([song], "激奏测试"))
        identity = next(box for text, box in calls if text.startswith("ID "))
        mission = [(text, box) for text, box in calls if "COMBO" in text or "旧缓存" in text]
        self.assertEqual("".join(text for text, _ in calls).count("COMBO"), 16)
        self.assertTrue(all(box[3] < identity[1] for _, box in mission))

    def test_compact_chart_header_keeps_credits_and_identity_separate(self):
        from ournotes_bot.sources.haneoka.song_traits import SongTraits
        for composer, lyricist in (("", ""), ("作者甲", ""), ("", "作者乙"), ("作者甲", "作者乙")):
            song = replace(self.song, title="长歌名" * 12, composer=composer,
                           lyricist=lyricist, traits=SongTraits(2, ("COMBO",) * 3))
            with self.subTest(composer=composer, lyricist=lyricist):
                calls = self.capture(lambda: visuals.render_chart(song, song.charts))
                identity = next(box for text, box in calls if text.startswith("ID "))
                credits = [(text, box) for text, box in calls if "作者" in text]
                self.assertEqual(len(credits), bool(composer) + bool(lyricist))
                labels = [box for text, box in calls if text == "COMBO" or "图标暂缺" in text]
                for _, box in credits:
                    self.assertLess(max(label[3] for label in labels), box[1])
                self.assertTrue(all(box[3] < identity[1] for _, box in credits))
                self.assertTrue(all(box[3] < identity[1] for box in labels))


    def test_tiny_text_area_terminates_without_overflow(self):
        draw = ImageDraw.Draw(Image.new("RGB", (50, 50)))
        with patch.object(draw, "text") as text:
            visuals._write(draw, "缺图", 0, 0, 1, 20)
        self.assertEqual(text.call_args.args[1], "")

    def test_reply_heading_has_no_brand_wordmark(self):
        calls = self.capture(lambda: visuals.render_song_list([self.song], "MyGO!!!!!"))
        self.assertNotIn("taki", [text.casefold() for text, _ in calls])
        self.assertIn("曲目检索", [text for text, _ in calls])

    def test_background_is_a_crop_of_one_fixed_pattern(self):
        large, _ = visuals._background(1500, 3600)
        for width, height in ((900, 760), (1100, 218), (1100, 2380)):
            small, _ = visuals._background(width, height)
            self.assertIsNone(ImageChops.difference(small, large.crop((0, 0, width, height))).getbbox())
        self.assertEqual({m[0] for m in visuals._decoration_layout(900, 760)},
                         {"meteor", "moon", "stone", "flower"})

    def test_badges_keep_color_and_text_padding_on_both_row_backgrounds(self):
        original = ImageDraw.ImageDraw.text
        for difficulty in visuals.DIFFICULTY_COLORS:
            for width, height in ((86, 66), (170, 78)):
                samples = []
                for background, label in (("#FFFFFF", difficulty), (visuals.SURFACE, difficulty.lower())):
                    canvas = Image.new("RGB", (width + 20, height + 20), background)
                    boxes = []
                    def record(draw, xy, text, *args, **kwargs):
                        boxes.append(draw.textbbox(xy, text, font=kwargs["font"]))
                        return original(draw, xy, text, *args, **kwargs)
                    with patch.object(ImageDraw.ImageDraw, "text", record):
                        visuals._difficulty_badge(ImageDraw.Draw(canvas), label, "25.5", (10, 10, width + 10, height + 10))
                    self.assertGreaterEqual(boxes[0][1], 15)
                    self.assertGreaterEqual(boxes[1][1] - boxes[0][3], 4)
                    self.assertLessEqual(boxes[1][3], height + 5)
                    samples.append(canvas.crop((34, 12, width - 14, height + 8)))
                self.assertIsNone(ImageChops.difference(*samples).getbbox())


    def test_rounded_art_preserves_center_and_source_pixels(self):
        source = Image.new("RGB", (80, 80), "#ff0000")
        canvas = Image.new("RGB", (100, 100), "#ffffff")
        visuals._paste_loaded_asset(canvas, ImageDraw.Draw(canvas), source, (10, 10, 90, 90))
        self.assertEqual(canvas.getpixel((10, 10)), (255, 255, 255))
        self.assertEqual(canvas.getpixel((50, 50)), (255, 0, 0))
        self.assertEqual(source.getpixel((0, 0)), (255, 0, 0))
        self.assertTrue(any(0 < canvas.getpixel((x, y))[1] < 255
                            for x in range(10, 35) for y in range(10, 35)))

    def test_shapes_have_smooth_edges_without_blurring_interiors_or_leaving_seams(self):
        canvas = Image.new("RGB", (120, 420), "white")
        draw = visuals._ScaledDraw(canvas, 1)
        draw.rounded_rectangle((10, 10, 110, 100), radius=24, fill="black")
        self.assertEqual(canvas.getpixel((60, 50)), (0, 0, 0))
        self.assertEqual(canvas.getpixel((0, 0)), (255, 255, 255))
        self.assertTrue(any(0 < canvas.getpixel((x, y))[0] < 255
                            for x in range(10, 40) for y in range(10, 40)))
        draw.line(((10, 110), (110, 410)), fill="black", width=2)
        for y in range(112, 409):
            values = [canvas.getpixel((x, y))[0] for x in range(120)]
            self.assertLess(min(values), 100, f"missing diagonal at row {y}")
            self.assertTrue(any(0 < value < 255 for value in values), y)

    def test_high_resolution_uses_source_detail_and_larger_glyphs(self):
        canvas, draw = visuals._canvas(900, 760, "高清")
        self.assertEqual(canvas.size, (1800, 1520))
        source = Image.new("RGB", (32, 32), "white")
        for x in range(0, 32, 2):
            ImageDraw.Draw(source).line((x, 0, x, 31), fill="black")
        with patch.object(visuals, "_asset", return_value=source) as asset:
            visuals._paste_asset(canvas, draw, "sample", (50, 200, 66, 216))
        asset.assert_called_once_with("sample", (32, 32))
        self.assertEqual(canvas.getpixel((110, 416)), (0, 0, 0))
        self.assertEqual(canvas.getpixel((111, 416)), (255, 255, 255))
        with patch.object(ImageDraw.ImageDraw, "text") as text:
            visuals._write(draw, "高清文字", 100, 240, 200, 28)
        self.assertEqual(text.call_args.kwargs["font"].size, 56)
        self.assertEqual(text.call_args.args[0], [200, 480])

    def test_detail_height_expands_without_dropping_skill_text(self):
        description = "在指定条件下演出效果提高，持续时间与实际技能资料一致。" * 8 + "末尾验证"
        skills = tuple(Skill("liveSkill", f"技能 {i}", description) for i in range(4))
        card = Card(1, 1, "很长的卡牌名称" * 15, "椎名立希", "MyGO!!!!!", 4, 1,
                    100, 100, 100, "", "", "", "", skills=skills)
        support = SupportCard(1, "很长的支援卡名称" * 10, "高松灯 / 千早爱音 / 要乐奈 / 长崎素世 / 椎名立希",
                              (), 4, 1, 100, 100, 100, "", "", "", skills=skills)
        for item, renderer in ((card, visuals.render_card), (support, visuals.render_support_card)):
            with self.subTest(renderer=renderer.__name__):
                calls = self.capture(lambda: renderer(item))
                joined = "".join(text for text, _ in calls)
                self.assertEqual(joined.count(description), len(skills))
                self.assertNotIn("…", joined)


if __name__ == "__main__":
    unittest.main()
