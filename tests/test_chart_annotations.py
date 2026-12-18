"""Score clocks, half-open cuts, and full-height night rails."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from ournotes_bot.application.replies import prepare_reply
from ournotes_bot.data import Chart, Song, SongRepository
from ournotes_bot.rendering import chart_layout as layout
from ournotes_bot.rendering.haneoka_theme import font
from ournotes_bot.rendering.song_detail_layout import seconds_at


BPM = [{'t':0,'bpm':120}]
EVENTS = {'bpm':BPM,'sig':[{'t':0,'sig':[4,4]}]}


def tap(t):
    return {'type':'tap','t':t,'pos':0,'size':6}


class ChartClockTests(unittest.TestCase):
    def test_full_height_uses_only_whole_empty_count_in_measures(self):
        columns,bars = layout._columns(EVENTS,[tap(9600),tap(144000)],144000)
        self.assertEqual(len(columns),7)
        self.assertEqual(len(bars),70)
        self.assertEqual([c.lo for c in columns],[9600+i*19200 for i in range(7)])
        self.assertEqual(seconds_at(columns[0].lo,[{'t':0,'bpm':190}]),6.315)
        for col in columns:
            self.assertEqual((col.y(col.hi),col.y(col.lo)),(84,5844))
            self.assertEqual(col.y(col.lo)-col.y(col.lo+480),144)
        self.assertEqual(columns[-1].hi,144000)

    def test_first_guide_or_skill_prevents_trimming(self):
        before = {'type':'guide','node':[tap(7200),tap(9600)]}
        for events,notes in [(EVENTS,[before,tap(144000)]),
                             ({**EVENTS,'skill':[7200]},[tap(9600),tap(144000)]),
                             ({**EVENTS,'fever':[[7200,8800]]},[tap(9600),tap(144000)])]:
            columns,bars = layout._columns(events,notes,144000)
            self.assertEqual(len(bars),75)
            self.assertEqual(columns[0].lo,0)
            self.assertEqual(columns[-1].hi,144000)
            self.assertEqual(len({c.bottom for c in columns}),1)

    def test_positions_cross_tempo_changes_using_the_source_clock(self):
        bpms=[{'t':0,'bpm':120},{'t':9600,'bpm':240}]
        for tick,seconds in ((0,0),(19200,15),(48000,30),(59520,36)):
            self.assertEqual(seconds_at(tick,bpms),seconds)
        bpms=[{'t':0,'bpm':128.5399932861328},{'t':51840,'bpm':128.4499969482422}]
        self.assertEqual(layout._stamp(seconds_at(51840,bpms)),'0:50.4')

    def test_exact_final_tick_and_boundary_are_not_duplicated(self):
        n = [tap(t) for t in (0,480,960)]
        cols = [layout.Column(168,228,t,t+480) for t in (0,480)]
        with patch.object(layout,'draw_note') as note:
            for i,col in enumerate(cols):
                layout._notes(None,col,n,False,i==1)
            self.assertEqual([v.args[2] for v in note.call_args_list],[228,228,84])

    def test_missing_or_invalid_clock_never_invents_labels(self):
        for bpms in ([],[{'t':10,'bpm':120}],[{'t':0,'bpm':0}]):
            self.assertFalse(layout.score_present({'notes':[tap(0)],'events':{'bpm':bpms}}))

    def test_close_final_label_moves_but_its_tick_line_stays_exact(self):
        col=layout.Column(168,660,0,1920)
        rows=[(84,40),(90,40)]
        a,b=layout._positions(rows,col.bottom)
        self.assertGreaterEqual(b-a,40)
        self.assertEqual(col.y(1920),84)
        self.assertEqual(col.y(1900),90)

    def test_time_font_has_tabular_digits(self):
        self.assertEqual(len({font(28,False,True).getlength(str(i)) for i in range(10)}),1)


class ChartRequestLimitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = SongRepository("https://example.test", Path(tmp.name) / "cache.json")
        self.repo.songs = [Song(100001, "迷星叫", ("迷星叫",), "MyGO!!!!!", "", "", "", "", "jacket",
                                (Chart("EXPERT", 25, 25, 2, ""),))]
        self.score = {
            "events": {"skill": [40320, 5760, 54720, 15360, 23040],
                       "bpm": [{"t": 0, "bpm": 120}, {"t": 9600, "bpm": 240}]},
            "notes": [{"type": "long", "node": [tap(48000), tap(64320)]}, tap(0)],
        }

    def test_equal_limits_across_tempo_change_and_final_long_note_can_draw(self):
        with patch("ournotes_bot.application.replies.load_chart_score", return_value=self.score), \
             patch("ournotes_bot.rendering.chart_layout.render", return_value=(b"chart",)) as draw:
            reply = prepare_reply("/查谱面 迷星叫 7/4/9/7.5/5", self.repo, None)
        self.assertEqual(reply.image, b"chart")
        self.assertEqual(draw.call_args.kwargs["skill_durations"], (7, 4, 9, 7.5, 5))

    def test_only_the_exceeded_stages_are_reported_before_either_renderer(self):
        for html in (False, True):
            with self.subTest(html=html), \
                 patch("ournotes_bot.application.replies.load_chart_score", return_value=self.score) as load, \
                 patch("ournotes_bot.rendering.html_sheet.enabled", return_value=html), \
                 patch("ournotes_bot.rendering.song_html.build_chart") as build, \
                 patch("ournotes_bot.rendering.chart_layout.render") as draw:
                reply = prepare_reply("/查谱面 迷星叫 7.001/4/10/7.5/5.001", self.repo, None)
                self.assertIsNone(reply.image)
                self.assertEqual(reply.business_status, "invalid_arguments")
                self.assertIn("S1 7秒 / S3 9秒 / S5 5秒", reply.text)
                self.assertNotIn("S2", reply.text)
                self.assertNotIn("S4", reply.text)
                load.assert_called_once()
                draw.assert_not_called()
                build.assert_not_called()

    def test_implicit_and_explicit_five_seconds_share_the_same_limit(self):
        with patch("ournotes_bot.application.replies.load_chart_score", return_value=self.score), \
             patch("ournotes_bot.rendering.chart_layout.render") as draw:
            for suffix in ("", " EX 5", " 5 5 5 5 5"):
                reply = prepare_reply("/查谱面 迷星叫" + suffix, self.repo, None)
                self.assertIn("S2 4秒", reply.text)
                self.assertEqual(reply.business_status, "invalid_arguments")
            draw.assert_not_called()

    def test_unavailable_timing_never_draws_a_requested_coverage(self):
        self.score["events"]["bpm"] = []
        with patch("ournotes_bot.application.replies.load_chart_score", return_value=self.score), \
             patch("ournotes_bot.rendering.chart_layout.render") as draw:
            reply = prepare_reply("/查谱面 迷星叫 3", self.repo, None)
        self.assertIn("无法确认技能覆盖上限", reply.text)
        self.assertEqual(reply.business_status, "data_unavailable")
        draw.assert_not_called()


class IntervalEdgeTests(unittest.TestCase):
    def test_custom_skill_durations_use_chronological_order_and_cross_tempo(self):
        bpms=[{'t':0,'bpm':120},{'t':9600,'bpm':240}]
        durations=(5,6.5,8,5,5)
        for tick,duration in zip(sorted([30000,0,9000,20000,40000]),durations):
            end = layout.skill_end_tick(tick,bpms,duration)
            self.assertAlmostEqual(seconds_at(end,bpms)-seconds_at(tick,bpms),duration)
        self.assertAlmostEqual(layout.skill_end_tick(9000,bpms,6.5),20880)

    def setUp(self):
        self.c=layout.sheet(720,4776)
        self.cols=[layout.Column(168,4692,t,t+15360) for t in (0,15360)]

    def test_skill_and_fever_have_only_two_real_edges_across_columns(self):
        with patch.object(layout,'_slashes') as cuts, patch.object(self.c.draw,'line',wraps=self.c.draw.line) as strokes:
            for col in self.cols:
                for skill in (True,False):
                    layout._interval(self.c,col,skill,1,'5' if skill else 'COMBO',15000,19800,[])
        self.assertEqual(cuts.call_count,4)
        self.assertEqual(sum(v.kwargs.get('width')==4 and v.args[0][1]==v.args[0][3] for v in strokes.call_args_list),4)
        self.assertEqual(sum(v.kwargs.get('width')==9 for v in strokes.call_args_list),4)

    def test_exact_column_boundary_edges_are_drawn_once(self):
        with patch.object(layout,'_slashes') as cuts, patch.object(self.c.draw,'line',wraps=self.c.draw.line) as strokes:
            for col in self.cols:
                for i,(a,b) in enumerate(((10560,15360),(15360,20160))):
                    layout._interval(self.c,col,True,i+1,'5',a,b,[])
        cuts.assert_not_called()
        self.assertEqual(sum(v.kwargs.get('width')==9 for v in strokes.call_args_list),2)

    def test_song_end_cuts_intervals_without_fabricated_endpoints(self):
        with patch.object(layout,'_slashes') as cuts:
            for col in [self.cols[0],layout.Column(168,276,15360,16000)]:
                for skill in (True,False):
                    layout._interval(self.c,col,skill,1,'5' if skill else 'JUST',15000,19800,[])
        self.assertEqual(cuts.call_count,6)

    def test_short_skill_keeps_both_caps_and_avoids_the_time_label(self):
        occupied=[4614]
        with patch.object(self.c.draw,'line',wraps=self.c.draw.line) as strokes:
            layout._interval(self.c,self.cols[0],True,1,'0.1',0,96,occupied)
        self.assertGreaterEqual(abs(occupied[-1]-4614),58)
        self.assertIn((161,4692,161,4663),[v.args[0] for v in strokes.call_args_list])


class ChartAnnotationRenderTests(unittest.TestCase):
    def test_three_locales_keep_whole_song_and_single_sidebar(self):
        song=Song(1,'Test',('Test',),'Band','','','','','jacket',(Chart('EXPERT',25,25,2,''),))
        score={'events':EVENTS,'notes':[tap(0),tap(130000)]}
        for locale in ('zh','en','ja'):
            with patch.object(layout,'draw_note') as note,patch.object(layout,'_sidebar',wraps=layout._sidebar) as sidebar:
                pages=layout.render(song,song.charts,score,'EXPERT',locale,load=lambda *a:Image.new('RGB',(96,96)))
            self.assertEqual(len(pages),1)
            self.assertEqual(note.call_count,2)
            sidebar.assert_called_once()
            with Image.open(io.BytesIO(pages[0])) as im:
                self.assertEqual(im.width,864+7*720)
                self.assertLessEqual(im.width*im.height,layout.CHART_MAX_PIXELS)

    def test_unavailable_chart_has_no_time_axis_or_legend(self):
        song=Song(1,'Test',('Test',),'Band','','','','','',())
        with patch.object(layout,'_grid') as grid,patch.object(layout,'_sidebar') as sidebar:
            self.assertFalse(layout.render(song,(),None,None,load=lambda *a:None))
        grid.assert_not_called()
        sidebar.assert_not_called()
