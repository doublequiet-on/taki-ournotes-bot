"""Check the actual query drawing surface using only synthetic catalog rows and artwork."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from ournotes_bot.data import Chart, Song
from ournotes_bot.rendering import card_detail_layout, catalog_layout, chart_layout
from ournotes_bot.rendering.haneoka_theme import Canvas
from ournotes_bot.sources.haneoka.catalog_records import song_reference_metrics
import test_card_list_reference_layout as cards_fixture


class QueryVisualClaimsTests(unittest.TestCase):
    def test_member_and_snap_stats_keep_labels_above_their_fixed_scales(self):
        fixture = cards_fixture.ReferenceLayoutTests()
        for base, stats, endpoints, expected in (
            (fixture.member(), (22000, 44000, 66000), (522, 850, 850), ("22,000", "44,000", "66,000")),
            (fixture.memory(), (2250, 4500, 5000), (547, 900, 900), ("22.5%", "45%", "50%")),
        ):
            with self.subTest(card=type(base).__name__):
                card = replace(base, performance=stats[0], technic=stats[1], visual=stats[2])
                draws, labels = [], []
                box, text = Canvas.box, Canvas.text

                def capture_box(canvas, rect, fill="#f0edf1", *args, **kwargs):
                    if fill in ("#d2518b", "#248ba6", "#b97913"):
                        draws.append(rect[2])
                    return box(canvas, rect, fill, *args, **kwargs)

                def capture_text(canvas, x, y, value, *args, **kwargs):
                    labels.append(str(value))
                    return text(canvas, x, y, value, *args, **kwargs)

                with patch.object(Canvas, "box", capture_box), patch.object(Canvas, "text", capture_text):
                    card_detail_layout.render(card, load=lambda *args: None)
                self.assertEqual(tuple(draws), endpoints)
                self.assertTrue(set(expected).issubset(labels), labels)

    def test_snap_identity_group_is_sorted_and_centered_once_across_two_color_rows(self):
        fixture = cards_fixture.ReferenceLayoutTests()
        people = [dict(fixture.person(1, 1), band=2), fixture.person(9, 1), fixture.person(7, 3)]
        base = replace(fixture.memory(), catalog={"people": people, "detail_loaded": True})
        second = replace(base, id=52, card_type=2, catalog={**base.catalog, "people": list(reversed(people))})
        labels, portraits, card_tops, separators = [], [], [], []
        text, paste, face, line = Canvas.text, Canvas.paste, catalog_layout.card_face, Canvas.line

        def collect_text(canvas, x, y, value, *args, **kwargs):
            if str(value).startswith("角色"):
                labels.append((x, y, str(value)))
            return text(canvas, x, y, value, *args, **kwargs)

        def collect_paste(canvas, art, x, y, w, h, *args, **kwargs):
            if w == h == 56:
                portraits.append((x, y))
            return paste(canvas, art, x, y, w, h, *args, **kwargs)

        def collect_face(canvas, card, x, y, *args, **kwargs):
            card_tops.append(y)
            return face(canvas, card, x, y, *args, **kwargs)

        def collect_line(canvas, x, y, *args, **kwargs):
            if x == 32:
                separators.append(y)
            return line(canvas, x, y, *args, **kwargs)

        with patch.object(Canvas, "text", collect_text), patch.object(Canvas, "paste", collect_paste), \
                patch.object(Canvas, "line", collect_line), patch.object(catalog_layout, "card_face", collect_face):
            catalog_layout.render_list((second, base), "", load=lambda *args: None)
        self.assertEqual([name for _, _, name in labels], ["角色7", "角色9", "角色1"])
        self.assertEqual([(x, y) for x, y, _ in labels], [(x+28, y+76) for x, y in portraits])
        self.assertTrue(all(x < 260 for x, _ in portraits))
        self.assertEqual(len(card_tops), 2)
        group_start, group_end = min(card_tops)-14, separators[-1]
        heading_top = portraits[0][1]
        self.assertLessEqual(abs((heading_top-group_start) - (group_end-heading_top-102)), 1)

    def test_chart_requires_a_score_and_keeps_reference_metrics_out_of_live_timings(self):
        from PIL import Image
        chart = Chart("EXPERT", 25, 25, 7, "")
        song = Song(1, "合成曲", ("合成曲",), "合成乐队", "", "", "", "", "cover", (chart,))
        metric = {"referenceId": "legacy-normal-theory-relative-v1", "reference": {"downtimeSeconds": 30},
                  "sr": 0.25, "score": 0.5, "eff": 0.75, "metaWarnings": ["canonical-full-combo-mismatch"]}
        for data in (metric, None, {**metric, "referenceId": "future"}):
            with self.subTest(model=data and data["referenceId"]):
                docs = {"song-meta": {"1": {"3": {"chart": data}}}} if data else {}
                projected = song_reference_metrics({"musicId": 1}, docs)
                if data is metric:
                    self.assertEqual(projected, {"EXPERT": dict(sr=.25, score=.5, eff=.75,
                        warnings=metric["metaWarnings"], reference_id=metric["referenceId"], downtime_seconds=30)})
                else:
                    self.assertEqual(projected, {})
                row = replace(song, catalog={"reference_metrics": projected})
                labels = []
                text = Canvas.text
                def collect(canvas, x, y, value, *args, **kwargs):
                    labels.append(str(value))
                    return text(canvas, x, y, value, *args, **kwargs)
                score = {"events": {"bpm": [{"t": 0, "bpm": 120}], "skill": [1920]},
                         "notes": [{"type": "tap", "pos": 3, "size": 4, "t": 11520}]}
                def cover(key, size):
                    return Image.new("RGB", size)
                with patch.object(Canvas, "text", collect), patch.object(chart_layout, "draw_note"):
                    self.assertEqual(chart_layout.render(row, row.charts, None, "EXPERT", load=cover), ())
                    self.assertEqual(labels, [])
                    self.assertEqual(len(chart_layout.render(row, row.charts, score, "EXPERT", load=cover)), 1)
                self.assertIn("0:02.0", labels)
                self.assertIn("120", labels)
                self.assertTrue({"25%", "50%", "75%"}.isdisjoint(labels))
                self.assertNotIn("参考", "".join(labels))

    def test_encoder_attempt_bytes_and_parameters_match_independent_encodes(self):
        import io
        import random
        from PIL import Image
        from ournotes_bot.rendering import image_output

        with Image.frombytes("RGB", (80, 90), random.Random(3).randbytes(80*90*3)) as source:
            attempts = [("PNG", {})] + [("JPEG", dict(quality=q, subsampling=0, optimize=True)) for q in (95, 80)]
            expected = []
            for codec, params in attempts:
                with io.BytesIO() as output:
                    source.save(output, format=codec, **params)
                    expected.append((codec, params, len(output.getvalue())))
            with patch.object(image_output, "MAX_IMAGE_BYTES", expected[-1][-1]):
                result = image_output.encode_image_result(source, strategy="png-first", preserve_size=True,
                                                          quality_steps=(95, 80))
        self.assertEqual([(a.format, dict(a.parameters), a.bytes) for a in result.attempts], expected)
        self.assertEqual(tuple(a.failure for a in result.attempts), ("byte_budget", "byte_budget", None))
        self.assertEqual((result.format, result.mime, result.size, len(result.data)),
                         ("JPEG", "image/jpeg", (80, 90), expected[-1][-1]))

    def test_member_detail_preserves_two_effects_of_the_same_skill_kind(self):
        from PIL import ImageDraw
        from ournotes_bot.data import Skill
        from ournotes_bot.rendering.member_detail_visuals import render

        base = cards_fixture.ReferenceLayoutTests().member()
        skill = (Skill("liveSkill", "效果甲", "得分提升35%，持续4秒。"),
                 Skill("liveSkill", "效果乙", "LIFE回复550。"))
        values = []
        draw_text = ImageDraw.ImageDraw.text
        def capture(canvas, xy, value, **kwargs):
            values.append(str(value))
            return draw_text(canvas, xy, value, **kwargs)
        with patch("ournotes_bot.visuals._asset", return_value=None), patch.object(ImageDraw.ImageDraw, "text", capture):
            render(replace(base, skills=skill))
        written = "".join(values)
        for term in ("效果甲", "效果乙", "得分提升35%，持续4秒。", "LIFE回复550。"):
            self.assertEqual(written.count(term), 1)

    def test_unavailable_member_summary_and_unknown_snap_effect_keep_thumbnail_and_id(self):
        from PIL import Image, ImageDraw
        from ournotes_bot.data import Skill
        from ournotes_bot.rendering import member_list_visuals, support_visuals

        fixtures = cards_fixture.ReferenceLayoutTests()
        member = replace(fixtures.member(), id=123, thumbnail_url="synthetic-thumb")
        snap = replace(fixtures.memory(), id=456, thumbnail_url="synthetic-thumb",
                       skills=(Skill("supportSkill", "未知", "新的未审核说明与数值1234%"),))
        for card, renderer in ((member, member_list_visuals.render), (snap, support_visuals.render_list)):
            with self.subTest(card=card.id):
                drawn, pasted = [], []
                text = ImageDraw.ImageDraw.text
                with Image.new("RGBA", (12, 12), "red") as thumbnail:
                    def load(url, *args, **kwargs):
                        return thumbnail if url == "synthetic-thumb" else None
                    def capture(draw, xy, value, **kwargs):
                        drawn.append(str(value))
                        return text(draw, xy, value, **kwargs)
                    module = member_list_visuals if card is member else support_visuals
                    paste = module._paste
                    def capture_paste(image, art, box, *args, **kwargs):
                        if art is thumbnail:
                            pasted.append(box)
                        return paste(image, art, box, *args, **kwargs)
                    with patch("ournotes_bot.visuals._asset", side_effect=load), \
                            patch.object(member_list_visuals, "get_snapshot", return_value=None), \
                            patch.object(ImageDraw.ImageDraw, "text", capture), patch.object(module, "_paste", capture_paste):
                        self.assertTrue(renderer([card], ""))
                self.assertTrue(pasted)
                joined = "".join(drawn)
                self.assertIn(str(card.id), joined)
                if card is member:
                    self.assertEqual(drawn.count("—"), 3)
                    self.assertNotIn("稍后重试", joined)
                else:
                    self.assertIn("摘要未确认", joined)
                    self.assertNotIn("按 ID 查看完整效果", joined)
                    self.assertNotIn("1234", joined)

    def test_song_renderer_does_not_write_images_or_shared_cache_to_disk(self):
        import builtins
        import io
        from PIL import Image
        from ournotes_bot.rendering import song_layout
        from test_song_asset_reuse import SongAssetReuseTests

        songs = SongAssetReuseTests().songs(["same"]*2)
        fetched = []
        def image(url, size):
            fetched.append(url)
            return Image.new("RGBA", size, "red")
        def readonly(opener):
            def guarded(name, mode="r", *args, **kwargs):
                self.assertFalse(set(mode) & set("wax+"), (name, mode))
                return opener(name, mode, *args, **kwargs)
            return guarded
        with patch.object(builtins, "open", side_effect=readonly(builtins.open)), \
                patch.object(io, "open", side_effect=readonly(io.open)), \
                patch("os.replace", side_effect=AssertionError("renderer attempted to replace shared files")):
            first, _ = song_layout.render_list(songs, "", load=image)
            second, _ = song_layout.render_list(songs, "", load=image)
        self.assertEqual(first, second)
        self.assertTrue(first[0].image)
        self.assertEqual(fetched, ["same", "same"])

    def test_information_lists_and_details_share_the_native_rarity_anchor(self):
        from ournotes_bot.query.contracts.info import InfoAnswer, InfoRow, InfoView, info_text
        from ournotes_bot.rendering import info_layout

        calls = []
        original = Canvas.rarity_badge
        def capture(canvas, rarity, right, bottom, width, height):
            calls.append((rarity, right, bottom, width, height))
            return original(canvas, rarity, right, bottom, width, height)
        sources = cards_fixture.ReferenceLayoutTests()
        with patch.object(Canvas, "rarity_badge", capture):
            for card, badge_size in ((sources.member(), (126, 92)), (sources.memory(), (100, 70))):
                with self.subTest(card=card.id):
                    calls.clear()
                    catalog_layout.render_list((card,), "", load=lambda *args: None)
                    self.assertEqual([c[0] for c in calls], [card.rarity])
                    calls.clear()
                    card_detail_layout.render(card, load=lambda *args: None)
                    self.assertEqual([(c[0], c[3:]) for c in calls], [(card.rarity, badge_size)])
            row = InfoRow("合成卡", kind="card", image_url="synthetic:wide", image_kind="wide", rarity=4)
            for layout, presentation in (("detail", "gacha"), ("activity-summary", "activity"), ("character", "character")):
                with self.subTest(presentation=presentation):
                    calls.clear()
                    view = InfoView("关联资料", rows=(row,), layout=layout, presentation=presentation)
                    pages = info_layout.render_info(InfoAnswer(info_text((view,)), views=(view,)), load=lambda *args: None)
                    self.assertTrue(pages)
                    self.assertEqual([c[0] for c in calls], [4])
