"""A whole song list shares artwork within a render and releases it on completion."""
import unittest
import threading
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from unittest.mock import patch
from PIL import Image
from ournotes_bot.data import Chart, Song, SongTraits
from ournotes_bot.domain.query_policy import CURRENT_POLICY, ExecutionPolicy
from ournotes_bot.rendering import song_html, song_layout
from ournotes_bot.rendering.image_output import ImageBudgetError

class SongAssetReuseTests(unittest.TestCase):
    def songs(self,urls):
        return tuple(Song(i,'固定歌名',('固定歌名',),'乐队','','','','',url,()) for i,url in enumerate(urls))

    def test_html_workers_share_no_scope_and_keep_policy_order_and_missing_rows(self):
        barrier = threading.Barrier(4, timeout=5)
        active, finished, loaded, owned = set(), [], [], []
        policy = ExecutionPolicy(haneoka_unpublished=True)

        @contextmanager
        def scope():
            ident = threading.get_ident()
            active.add(ident)
            try:
                yield
            finally:
                active.remove(ident)
                finished.append(ident)

        def load(url, size):
            self.assertIs(CURRENT_POLICY.get(), policy)
            self.assertIn(threading.get_ident(), active)
            loaded.append(url)
            if url in ('red', 'green', 'blue', 'missing'):
                barrier.wait()
            if url == 'missing':
                return None
            image = Image.new('RGB', size, url)
            owned.append(image)
            return image

        songs = self.songs(['red', 'green', 'blue', 'missing', 'red', '', 'white'])
        token = CURRENT_POLICY.set(policy)
        try:
            sheet = song_html.build_song_list(songs, '乐队', load=load, load_scope=scope)
        finally:
            CURRENT_POLICY.reset(token)
        self.assertCountEqual(loaded, ['red', 'green', 'blue', 'missing', 'white'])
        self.assertEqual((active, len(finished)), (set(), 4))
        rows = sheet.model['rows']
        self.assertEqual([row['id'] for row in rows], [str(i) for i in range(len(songs))])
        self.assertEqual([row['number'] for row in rows], list(range(1,len(songs)+1)))
        self.assertEqual([i for i, row in enumerate(rows) if not row['cover']], [3, 5])
        self.assertEqual(sheet.assets[rows[0]['cover']], sheet.assets[rows[4]['cover']])
        self.assertNotEqual(sheet.assets[rows[0]['cover']], sheet.assets[rows[1]['cover']])
        for image in owned:
            with self.assertRaises(ValueError):
                image.getpixel((0, 0))

    def test_html_keeps_input_order_and_game_levels_in_fixed_difficulty_slots(self):
        charts=(Chart('EXPERT',25,25.7,123,''),Chart('NORMAL',12,12.5,50,''))
        songs=tuple(replace(song,charts=charts,traits=SongTraits(2)) for song in reversed(self.songs(['a','b'])))
        def load(url,size):
            return Image.new('RGB',size)
        notice='未找到 ID 999999'
        sheet=song_html.build_song_list(songs,'EX25',load=load,notice=notice)
        self.assertEqual(sheet.model['notice'],notice)
        rows=sheet.model['rows']
        self.assertEqual([(row['number'],row['id']) for row in rows],[(1,'1'),(2,'0')])
        self.assertEqual(rows[0]['color'],'绀碧')
        self.assertEqual([(c['name'],c['level']) for c in rows[0]['charts']],
                         [('EASY',None),('NORMAL',12),('HARD',None),('EXPERT',25)])
        score={'events':{'bpm':[{'t':0,'bpm':120}],'skill':[0]},
               'notes':[{'type':'tap','pos':3,'size':4,'t':9600}]}
        detail=song_html.build_song_detail(songs[0],score,load=load)
        self.assertEqual(detail.model['detail']['charts'],rows[0]['charts'])
        chart=song_html.build_chart(songs[0],charts,score,'EXPERT',load=load)
        self.assertEqual(chart.model['song']['level'],25)
        self.assertEqual(charts[0].display_level,25.7)

    def test_repeated_art_loaded_once_per_render_and_released(self):
        owned=[]
        def load(url,size):
            image=Image.new('RGBA',size,'red');owned.append(image);return image
        songs=self.songs(['same']*17)
        first,_=song_layout.render_list(songs,'查询',load=load)
        self.assertEqual(len(owned),1)
        with self.assertRaises(ValueError):owned[0].getpixel((0,0))
        second,_=song_layout.render_list(songs,'查询',load=load)
        self.assertEqual(len(owned),2);self.assertEqual(first,second)
        with self.assertRaises(ValueError):owned[1].getpixel((0,0))

    def test_unique_art_released_after_page(self):
        owned=[]
        def load(url,size):
            image=Image.new('RGBA',size,'red');owned.append(image);return image
        song_layout.render_list(self.songs(['first','second']),'查询',load=load)
        self.assertEqual(len(owned),2)
        for image in owned:
            with self.assertRaises(ValueError):image.getpixel((0,0))

    def test_six_loads_overlap_before_drawing(self):
        barrier=threading.Barrier(6,timeout=10)
        owned=[]
        def load(url,size):
            barrier.wait()
            image=Image.new('RGBA',size,'red');owned.append(image);return image
        parts,ranges=song_layout.render_list(self.songs([str(i) for i in range(6)]),'查询',load=load)
        self.assertEqual(ranges,((0,6),))
        self.assertEqual(len(owned),6)
        for image in owned:
            with self.assertRaises(ValueError):image.getpixel((0,0))

    def test_loader_failure_closes_other_parallel_results(self):
        owned=[]
        def load(url,size):
            if url=='broken':raise RuntimeError('fixture load failure')
            image=Image.new('RGBA',size);owned.append(image);return image
        with self.assertRaisesRegex(RuntimeError,'fixture load failure'):
            song_layout.render_list(self.songs(['good','broken','good2']),'查询',load=load)
        self.assertEqual(len(owned),2)
        for image in owned:
            with self.assertRaises(ValueError):image.getpixel((0,0))

    def test_one_column_scales_to_a_small_pixel_budget(self):
        owned=[]
        def load(url,size):
            image=Image.new('RGBA',size);owned.append(image);return image
        with patch.object(song_layout,'MAX_IMAGE_PIXELS',1760*500):
            parts,ranges=song_layout.render_list(self.songs(['first','second','third','fourth']),'查询',load=load)
        self.assertEqual(ranges,((0,4),))
        self.assertEqual(len(parts),1)
        with Image.open(BytesIO(parts[0].image)) as image:
            self.assertLessEqual(image.width*image.height,1760*500)
            self.assertAlmostEqual(image.width/image.height,2048/(196+4*222+16),places=2)
        self.assertEqual(len(owned),4)
        for image in owned:
            with self.assertRaises(ValueError):image.getpixel((0,0))

    def test_byte_budget_retries_reuse_and_release_owned_art(self):
        owned=[]
        def load(url,size):
            image=Image.new('RGBA',size);owned.append(image);return image
        def reject(image,**kwargs):
            image.close();raise ImageBudgetError('offline byte failure')
        with patch.object(song_layout,'encode_image',reject):
            with self.assertRaises(ImageBudgetError):song_layout.render_list(self.songs(['same']*2),'查询',load=load)
        self.assertEqual(len(owned),1)
        with self.assertRaises(ValueError):owned[0].getpixel((0,0))

    def test_missing_repeated_art_is_not_refetched(self):
        calls=[]
        def load(url,size):calls.append((url,size));return None
        song_layout.render_list(self.songs(['missing']*17),'查询',load=load)
        self.assertEqual(calls,[('missing',(184,184))])
