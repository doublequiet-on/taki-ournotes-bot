"""Information images retain full text, complete rows and the established font scale."""
import io
import unittest
from unittest.mock import patch

from PIL import Image

from ournotes_bot.query.contracts.info import InfoAnswer, InfoRow, InfoView, info_text
from ournotes_bot.rendering import info_layout, readable_pages
from ournotes_bot.rendering.image_output import MAX_IMAGE_BYTES, MAX_IMAGE_PIXELS


class InformationLayoutTests(unittest.TestCase):
    def test_song_metrics_keeps_scope_and_pagination_without_source_footer(self):
        from ournotes_bot.domain.meta_query import MetaCoverage, MetaQuerySpec, MetaResult, MetaRow, MetaSong, MetaSource
        from ournotes_bot.rendering import song_metrics_layout as layout
        song = MetaSong('100019', 'シャルル', (1,), 'MyGO!!!!!', '', 120, ())
        row = MetaRow(song, (('duration_seconds', 120),))
        result = MetaResult(MetaQuerySpec(), 'partial', MetaSource('jp', 'private-test-release', 'src', 0),
                            (row,), MetaCoverage(2, 1, 1))
        drawn = []
        original = layout.Canvas.text
        def capture(canvas, x, y, value, *args, **kwargs):
            drawn.append(str(value))
            return original(canvas, x, y, value, *args, **kwargs)
        with patch.object(layout.Canvas, 'text', capture):
            pages = layout.render(result, load=lambda *_: None)
        self.assertEqual(len(pages), 1)
        self.assertIn('1–1 / 1', drawn)
        self.assertIn('ID 100019', drawn)
        visible = ' '.join(drawn)
        self.assertIn('已知数据中', visible)
        for label in ('待确认', '指标完整', 'private-test-release'):
            self.assertNotIn(label, visible)

    def test_standing_uses_captured_position_and_value_state_without_parsing_title(self):
        rows=tuple(InfoRow('不可推断位置的标题',('积分：'+point,'公开ID：未获取'),kind='standing',
            table=(('显示 99','完整姓名 Long Alias'),),position=position,point_state=state)
            for position,point,state in ((99,'0','source_zero'),(100,'未获取','null')))
        view=InfoView('竞技场边界并列',rows=rows,presentation='arena',footer=('新鲜度：未知',))
        drawn=[];original=info_layout.Canvas.text
        def capture(canvas,x,y,value,*args,**kwargs):
            drawn.append(str(value));return original(canvas,x,y,value,*args,**kwargs)
        with patch.object(info_layout.Canvas,'text',capture):pages=info_layout.render_info(self.answer(view))
        visible=''.join(drawn);text='\n'.join(page.text for page in pages)
        for token in ('T99','T100','来源零，业务含义未确认','source_zero','来源为空','null','新鲜度：未知'):
            self.assertIn(token,visible);self.assertIn(token,text)
        self.assertEqual(drawn.count('显示 99'),2)
        self.assertIn('积分：0',visible);self.assertIn('积分：未获取',visible)

    def test_roster_keeps_band_headers_and_names_but_commands_only_in_text(self):
        rows=tuple(InfoRow(f'角色{i}',(f'角色 ID {i}',),image_url=f'synthetic:{i}',
                          command=f'/查角色 {i}',group=f'乐队{i//5}') for i in range(25))
        view=InfoView('角色目录',rows=rows,layout='directory',presentation='character')
        drawn=[];original=info_layout.Canvas.text
        def capture(canvas,x,y,value,*args,**kwargs):
            drawn.append(str(value));return original(canvas,x,y,value,*args,**kwargs)
        with patch.object(info_layout.Canvas,'text',capture):pages=info_layout.render_info(self.answer(view))
        self.assertEqual(len(pages),1)
        with Image.open(io.BytesIO(pages[0].image)) as im:self.assertLess(im.height,3000)
        for group in range(5):self.assertEqual(drawn.count(f'乐队{group}'),1)
        for row in rows:
            self.assertEqual(pages[0].text.splitlines().count(row.command),1)
            self.assertNotIn(row.command,drawn)
            self.assertIn(row.title,drawn)
        with patch.object(readable_pages,'MAX_IMAGE_EDGE',1200):parts=info_layout.render_info(self.answer(view))
        self.assertGreater(len(parts),1)
        for row in rows:self.assertEqual(sum(p.text.splitlines().count(row.command) for p in parts),1)
        self.assertEqual(tuple(cmd for page in parts for cmd in page.commands), tuple(row.command for row in rows))
        for page in parts:
            self.assertTrue(set(page.commands).issubset(page.text.splitlines()))

    def test_profile_places_portrait_beside_facts_and_prose_below(self):
        rows=tuple(InfoRow(f'字段{i}',(f'资料{i}',),kind='fact') for i in range(10))+(InfoRow('简介',('完整介绍。',),kind='prose'),)
        view=InfoView('角色详情',hero_url='synthetic:portrait',rows=rows,layout='character')
        calls=[]
        def load(url,size):calls.append((url,size));return Image.new('RGBA',(300,900),'red')
        pages=info_layout.render_info(self.answer(view),load=load)
        self.assertEqual(calls,[('synthetic:portrait',(330,860))])
        with Image.open(io.BytesIO(pages[0].image)) as im:self.assertLess(im.height,1600)
        self.assertIn('完整介绍。',pages[0].text)
        for row in rows:self.assertEqual(pages[0].text.splitlines().count(row.title),1)

    def test_profile_hides_card_links_and_prose_commands_without_losing_text(self):
        rows=(InfoRow('成员卡',('3张',),kind='links',command='/查卡 高松灯'),
              InfoRow('留影卡',('5张',),kind='links',command='/查留影卡 高松灯'),
              InfoRow('角色介绍',('完整资料。'*180,),kind='prose',command='/查角色 1'))
        drawn=[];original=info_layout.Canvas.text
        def capture(canvas,x,y,value,*args,**kw):
            drawn.append(str(value));return original(canvas,x,y,value,*args,**kw)
        with patch.object(readable_pages,'MAX_IMAGE_EDGE',1300),patch.object(info_layout.Canvas,'text',capture):
            pages=info_layout.render_info(self.answer(InfoView('高松灯',rows=rows,layout='character')))
        self.assertGreater(len(pages),1)
        combined='\n'.join(p.text for p in pages)
        for row in rows:
            self.assertNotIn(row.command,drawn)
            self.assertEqual(combined.splitlines().count(row.command),1)
            self.assertIn(row.title,drawn)
        self.assertIn('3张',drawn)
        self.assertIn('5张',drawn)

    def test_character_candidates_hide_commands_and_keep_names_and_ids(self):
        rows=tuple(InfoRow(f'候选角色{i}',(f'角色 ID {i}',),command=f'/查角色 {i}') for i in range(3))
        drawn=[];original=info_layout.Canvas.text
        def capture(canvas,x,y,value,*args,**kw):
            drawn.append(str(value));return original(canvas,x,y,value,*args,**kw)
        with patch.object(info_layout.Canvas,'text',capture):
            pages=info_layout.render_info(self.answer(InfoView('角色候选',rows=rows,layout='list',presentation='character')))
        for row in rows:
            self.assertIn(row.title,drawn)
            self.assertIn(row.body[0],drawn)
            self.assertNotIn(row.command,drawn)
            self.assertIn(row.command,pages[0].text)
        self.assertEqual(pages[0].commands, tuple(row.command for row in rows))

    def test_profile_without_source_art_uses_full_width_instead_of_an_empty_column(self):
        view=InfoView('角色',rows=(InfoRow('基本资料',('角色 ID 1',),kind='fact'),),layout='character')
        pages=info_layout.render_info(self.answer(view))
        with Image.open(io.BytesIO(pages[0].image)) as im:self.assertLess(im.height,500)
        self.assertIn('角色 ID 1',pages[0].text)

    def test_support_art_preserves_landscape_ratio_and_native_rarity_mark(self):
        from ournotes_bot.rendering.haneoka_theme import game_assets
        row=InfoRow('留影卡',image_url='synthetic:wide',image_kind='wide',rarity=4)
        names=[]
        def game(name):names.append(name);return None
        calls=[]
        def load(url,size):calls.append((url,size));return Image.new('RGBA',size,'red')
        with game_assets(game):info_layout.render_info(self.answer(InfoView('卡池',rows=(row,),layout='detail')),load=load)
        self.assertIn(('synthetic:wide',(290,164)),calls)
        self.assertIn('RarityIconCenter_SSR.png',names)

    def answer(self, *views):
        return InfoAnswer(info_text(views), views=views)

    def test_text_contract_keeps_labels_paragraphs_commands_and_notes(self):
        view = InfoView('活动列表', '日服', rows=(InfoRow('活动一', ('首段', '第二段'),
            label='进行中', command='/查活动 1'),), footer=('资料来源 Haneoka',))
        self.assertEqual(info_text((view,)), '活动列表\n日服\n活动一\n进行中\n首段\n第二段\n/查活动 1\n资料来源 Haneoka')

    def test_three_layouts_keep_original_width_and_fit_transport_budgets(self):
        for layout in ('list', 'detail', 'character'):
            view = InfoView('资料详情', '名称与时间 · 日本时间', hero_url='synthetic:hero',
                rows=(InfoRow('信息', ('第一段介绍。', '第二段介绍。'), image_url='synthetic:row',
                command='/查角色 1', rarity=4),), footer=('缺失资料明确显示未知。',), layout=layout)
            pages = info_layout.render_info(self.answer(view))
            self.assertEqual(len(pages), 1)
            self.assertLessEqual(len(pages[0].image), MAX_IMAGE_BYTES)
            with Image.open(io.BytesIO(pages[0].image)) as im:
                self.assertEqual(im.width, 1080)
                self.assertLessEqual(im.width * im.height, MAX_IMAGE_PIXELS)
            self.assertIn('第二段介绍。', pages[0].text)
            self.assertIn('/查角色 1', pages[0].text)

    def test_overflow_preserves_every_complete_list_row_once(self):
        rows = tuple(InfoRow(f'条目 {i:02d}', (f'说明 {i:02d}',), command=f'/查卡池 {i:02d}') for i in range(30))
        with patch.object(readable_pages, 'MAX_IMAGE_EDGE', 1800):
            pages = info_layout.render_info(self.answer(InfoView('卡池列表', rows=rows)))
        self.assertGreater(len(pages), 1)
        for row in rows:
            owners = [p for p in pages if row.title in p.text]
            self.assertEqual(len(owners), 1)
            self.assertIn(row.body[0], owners[0].text)
            self.assertIn(row.command, owners[0].text)

    def test_long_biography_splits_at_paragraphs_without_losing_text_or_shrinking(self):
        paragraphs = tuple(f'第{i:02d}段：这是角色资料中的完整介绍，包含足够长的文字用于验证分页。' * 3 for i in range(12))
        view = InfoView('角色详情', rows=(InfoRow('角色简介', paragraphs),), layout='character')
        drawn = []
        original = info_layout.Canvas.text
        def capture(canvas, x, cy, value, size=28, *args, **kwargs):
            drawn.append((str(value), size))
            return original(canvas, x, cy, value, size, *args, **kwargs)
        with patch.object(readable_pages, 'MAX_IMAGE_EDGE', 1800), patch.object(info_layout.Canvas, 'text', capture):
            pages = info_layout.render_info(self.answer(view))
        self.assertGreater(len(pages), 1)
        combined = ''.join(p.text.replace('\n', '') for p in pages)
        for paragraph in paragraphs:
            self.assertIn(paragraph, combined)
        body = [(value, size) for value, size in drawn if '角色资料' in value]
        self.assertTrue(body)
        self.assertEqual({size for _, size in body}, {28})

    def test_one_unbroken_paragraph_is_wrapped_completely(self):
        value = ''.join(f'编号{i:03d}的内容。' for i in range(400))
        with patch.object(readable_pages, 'MAX_IMAGE_EDGE', 1800):
            pages = info_layout.render_info(self.answer(InfoView('角色详情', rows=(InfoRow('介绍', (value,)),))))
        combined = ''.join(p.text.replace('\n', '').replace('角色详情', '').replace('介绍', '') for p in pages)
        self.assertEqual(combined, value)

    def test_art_loader_is_injected_cached_and_owned(self):
        calls, assets = [], []
        def load(url, size):
            calls.append((url, size))
            image = Image.new('RGB', size, '#8174b7')
            assets.append(image)
            return image
        row = InfoRow('同一头像', image_url='synthetic:face')
        view = InfoView('角色目录', rows=(row, row))
        with patch('socket.create_connection', side_effect=AssertionError('network forbidden')):
            pages = info_layout.render_info(self.answer(view), load=load)
        self.assertEqual(len(pages), 1)
        self.assertEqual(calls, [('synthetic:face', (152, 152))])
        with self.assertRaises(ValueError):
            assets[0].getpixel((0, 0))

    def test_missing_art_keeps_a_placeholder_and_never_calls_loader_with_empty_url(self):
        values = []
        original = info_layout.Canvas.text
        def capture(canvas, x, cy, value, *args, **kwargs):
            values.append(str(value))
            return original(canvas, x, cy, value, *args, **kwargs)
        with patch.object(info_layout.Canvas, 'text', capture):
            pages = info_layout.render_info(self.answer(InfoView('角色目录', rows=(InfoRow('角色一'),))),
                load=lambda *args: self.fail('missing URL must not be loaded'))
        self.assertEqual(len(pages), 1)
        self.assertIn('暂无图片', values)

    def test_loader_failure_closes_previously_loaded_art_and_propagates(self):
        images = []
        def load(url, size):
            if url == 'synthetic:broken':
                raise OSError('synthetic failure')
            value = Image.new('RGB', size)
            images.append(value)
            return value
        view = InfoView('目录', rows=(InfoRow('正常', image_url='synthetic:ok'),
            InfoRow('失败', image_url='synthetic:broken')))
        with self.assertRaisesRegex(OSError, 'synthetic failure'):
            info_layout.render_info(self.answer(view), load=load)
        self.assertEqual(len(images), 1)
        with self.assertRaises(ValueError):
            images[0].getpixel((0, 0))

    def test_failed_answers_stay_text_only(self):
        self.assertEqual(info_layout.render_info(InfoAnswer('暂不可用', 'data_unavailable')), ())

    def test_public_layout_long_names_ids_and_bonus_table_keep_all_text_in_bounds(self):
        from ournotes_bot.rendering.haneoka_theme import font
        name='很长的中日文玩家昵称とLongPlayerName'*5
        standing=InfoRow('第999999999名 · '+name, ('积分：999999999999999','公开ID：9223372036854775807'),
                         kind='standing',table=(('第999999999名',name),))
        table=(('成员卡参数加成',*(f'档位{i}：+22.5%' for i in range(1,6))),)
        bonus=InfoRow('加成 · '+name,('成员卡参数加成：完整五档内容',),kind='bonus',table=table,
                      image_url='synthetic:member',image_kind='portrait')
        original=info_layout.Canvas.text
        def capture(canvas,x,cy,value,size=28,color=None,bold=False,align='left',**kwargs):
            width=font(size,bold,str(value).isascii()).getlength(str(value))
            start=x-width if align=='right' else x-width/2 if align=='center' else x
            self.assertGreaterEqual(start,-1)
            self.assertLessEqual(start+width,canvas.image.width+1)
            self.assertGreaterEqual(cy-size,0)
            self.assertLessEqual(cy+size,canvas.image.height)
            return original(canvas,x,cy,value,size,color or '#1b1b1f',bold,align,**kwargs)
        with patch.object(info_layout.Canvas,'text',capture):
            for view in (InfoView(name,rows=(standing,)*24,layout='facts',presentation='arena'),
                         InfoView(name,rows=(bonus,),presentation='activity')):
                pages=info_layout.render_info(self.answer(view))
                self.assertTrue(pages)
                text='\n'.join(page.text for page in pages)
                for row in view.rows:
                    self.assertIn(row.title,text)
                    for value in row.body:self.assertIn(value,text)


class ArenaPanelTests(unittest.TestCase):
    def panel(self, result, *, bands=()):
        from ournotes_bot.query.contracts.info import ArenaView
        sheet = ArenaView('jp', 2, 1795957200000, 1798437540000, '进行中', False, (), result, all_bands=bands)
        view = InfoView('激奏榜线', arena=sheet, presentation='arena')
        captured = []
        pages = info_layout.render_info(InfoAnswer('激奏榜线', views=(view,)),
                                        capture=lambda s: captured.append(s) or b'image')
        self.assertEqual(len(pages), 1)
        self.assertEqual(captured[0].template, 'arena-rank')
        return captured[0].model

    def test_five_bands_keep_missing_first_team_zero_flat_and_negative_hours_distinct(self):
        from ournotes_bot.domain.arena_history import ArenaResult, ArenaRow, Point, Trend
        now = 1796770740138  # JP 12/09 07:59
        def board(band, end, state='value'):
            if end is None:
                return ArenaResult('overview', 'jp', band, 2, 'not_found')
            points = tuple(Point(now - age, ap, False, 0) for age, ap in (
                (28_800_000, 120), (10_808_000, 130), (7_189_000, 121), (3_571_000, 121), (0, end)))
            trend = Trend('day', 10, 2, points[0].observed_ms, now, points)
            return ArenaResult('overview', 'jp', band, 2, 'success',
                               (ArenaRow(10, ap=end, state=state, observed_ms=now),), (trend,))

        bands = (board(1, None), board(2, 131), board(3, 141), board(4, 0, 'source_zero'), board(5, 121))
        data = self.panel(bands[0], bands=bands)
        self.assertIn(('AP 对比', '12/08 23:59'), data['times'])
        missing, first, second, zero, flat = data['rows'][0]['cells']
        self.assertEqual((missing['text'], zero['text'], flat['change']['text']), ('—', '0', '+1'))
        self.assertNotIn('meter', zero)
        self.assertEqual(len(first['meter']), 12)
        self.assertIsNone(first['meter'][-4])
        fall, still, gain = first['meter'][-3:]
        self.assertEqual(fall[0], gain[0] + gain[1])
        self.assertLess(still[1], fall[1])
        self.assertAlmostEqual(gain[1] * 2, second['meter'][-1][1], delta=1)  # Rounded pixels.
        self.assertEqual(still, flat['meter'][-1])

    def test_race_keeps_tied_net_ranks_and_never_computes_a_missing_start(self):
        from ournotes_bot.domain.arena_history import ArenaResult, ArenaRow
        rows = tuple(ArenaRow(p, p, f'玩家 {p}', 120 - p, 2000, 'value', start_ap=110 - p,
                              net=10, net_rank=1, gap=0) for p in (1, 2))
        rows += (ArenaRow(3, 3, '玩家 3', 100, 2000, 'value', entry='missing_start'),)
        result = ArenaResult('race', 'jp', 1, 2, 'success', rows, start_ms=1000, end_ms=2000, target=2)
        panel = self.panel(result)
        rendered = [[c['text'] for c in row['cells']] for row in panel['rows']]
        self.assertEqual(rendered[0][-3:], ['+10', '并列 1', '0'])
        self.assertEqual(rendered[1][-1], '')
        self.assertEqual(rendered[2][2:6], ['—', '100', '', ''])

    def test_season_chart_uses_elapsed_time_and_preserves_missing_same_time_score(self):
        from ournotes_bot.domain.arena_history import ArenaResult, ArenaRow, Point, SeasonComparison, Trend
        day = 86_400_000
        comparisons = (SeasonComparison(2, 2 * day, 4 * day, 3 * day, 70, None, 3 * day, 70),
                       SeasonComparison(1, 0, 2 * day, None, None, None, day // 2, 45))
        trends = tuple(Trend('comparison', 100, s.season_id, s.start_ms, s.end_ms,
                             (Point(s.start_ms + day // 2, 40, False, day // 2),)) for s in comparisons)
        data = self.panel(ArenaResult('seasons', 'jp', 1, 2, 'success', (ArenaRow(100),), trends, comparisons))
        self.assertEqual([c['text'] for c in data['rows'][1]['cells'][2:]], ['缺测', '45'])
        a, b = data['plot']['lines']
        self.assertEqual(a['points'], b['points'])


if __name__ == '__main__':
    unittest.main()
