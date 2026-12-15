"""One complete song list in query order, with game levels and mission icons."""
import re
from functools import lru_cache

from PIL import Image, ImageDraw

from ..data import localized_text
from .haneoka_theme import lines, prepared_render_assets
from .image_output import canvas_budget, MAX_IMAGE_EDGE, MAX_IMAGE_PIXELS, check_geometry, encode_image
from .readable_pages import ImagePart
from .song_art import (BANDS, COLORS, DIFFICULTIES, ICE, LINE, NIGHT, SOFT, TEXT,
                       attribute, band_mark, fit, mission, sheet, wash)


@lru_cache(maxsize=4)
def _tile(index):
    light,dark = (('#50bfd2','#4567a0'),('#4cbd68','#3e85a6'),
                  ('#d7b357','#ac724c'),('#be5548','#992e40'))[index]
    tile = sheet(124,114)
    wash(tile,(0,0,124,114),[light,dark])
    # Only the upper-left and lower-right corners are rounded.
    mask = Image.new('L',(124,114))
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0,0,123,113),radius=40,fill=255,outline=255,
                           corners=(True,False,True,False))
    tile.draw.rounded_rectangle((0,0,123,113),radius=40,outline='#d0e1ee',width=3,
                                corners=(True,False,True,False))
    return tile.image,mask


def _title(value):
    if len(value)>11:
        value = re.sub(r'\s*(\([^()]+\))$', r'\n\1', value)
    return lines(value,812,59 if len(value)>11 else 65,True)


def render_list(songs,query,locale='zh',*,load,notice=''):
    songs = tuple(songs)
    if not songs:
        return (),()
    bands = {localized_text(v,'band',locale) for v in songs}
    band = next(iter(bands)) if len(bands)==1 else ''
    solo = bool(band in BANDS or band=='CRYCHIC')
    colors = {v.traits.color if v.traits else None for v in songs}
    color = next(iter(colors)) if len(colors)==1 else None
    rows = [_title(localized_text(v,'title',locale)) for v in songs]
    heights = [max(222,90+len(t)*70) for t in rows]
    footer = lines(notice,1910,45) if notice else ()
    w,head = 2048,196
    h = head+sum(heights)+len(footer)*70+16
    # Very large catalogs use adjacent, continuous columns on the same canvas.
    limit = min(MAX_IMAGE_EDGE,MAX_IMAGE_PIXELS//w)
    columns = 1
    while h>limit and columns<len(songs):
        columns += 1
        step = (len(songs)+columns-1)//columns
        h = head+max(sum(heights[i:i+step]) for i in range(0,len(songs),step))+len(footer)*70+16
    step = (len(songs)+columns-1)//columns
    check_geometry((w*columns,h))
    requests = {(song.jacket_url,(184,184)) for song in songs if song.jacket_url}
    with canvas_budget(w * columns, h), prepared_render_assets(requests,load) as art:
        c = sheet(w*columns,h)
        wash(c,(0,0,c.width,head),['#2c4779','#20294b','#453559'])
        c.line(0,head-2,c.width,'#8ba9cb')
        x = 60
        if solo:
            band_mark(c,band,x,head//2,315,158)
            x += 353
        elif color in COLORS:
            attribute(c,color,x,head//2,132)
            x += 166
        heading = {'ja':'楽曲','en':'Songs'}.get(locale,'歌曲')
        count = {'ja':'曲','en':'songs'}.get(locale,'首')
        c.text(x,head//2,heading,92,TEXT,True)
        c.text(c.width-64,head//2,f'{len(songs)} {count}',68,TEXT,True,'right')
        for i,(song,title,row_h) in enumerate(zip(songs,rows,heights)):
            x = (i//step)*w
            if i%step==0:
                y = head
            cy = y+row_h//2
            wash(c,(x,y,w,row_h),['#242e52' if i%2==0 else '#232946','#20213d',NIGHT])
            jacket = art.get((song.jacket_url,(184,184)))
            if jacket is not None:
                c.paste(jacket,x+49,cy-92,184,184)
            else:
                c.draw.rectangle((x+49,cy-92,x+233,cy+92),fill='#344368')
                fit(c,x+141,cy,'?',150,70,SOFT,True,'center')
            traits = song.traits
            if traits:
                attribute(c,traits.color,x+168,cy+53,78)
            size = 59 if len(localized_text(song,'title',locale))>11 else 65
            start = cy-(len(title)*70+58)//2
            for j,v in enumerate(title):
                fit(c,x+270,start+j*70+35,v,810,size,TEXT,True)
            byline = '' if solo else localized_text(song,'band',locale)+'  '
            fit(c,x+270,start+len(title)*70+32,byline+f'#{song.id}',813,50,SOFT)
            tasks = traits.missions if traits else ()
            if tasks:
                pitch = min(110,330//len(tasks))
                for j,name in enumerate(tasks):
                    mission(c,name,x+1278+(j-(len(tasks)-1)/2)*pitch,cy,min(108,pitch))
            else:
                fit(c,x+1278,cy,'—',295,42,SOFT,False,'center')
            for j,name in enumerate(DIFFICULTIES):
                tile,mask = _tile(j)
                left = x+1473+j*134
                c.image.paste(tile,(left,cy-57),mask)
                level = next((ch.level for ch in song.charts if ch.difficulty==name),'—')
                fit(c,left+62,cy,level,112,75,TEXT,True,'center')
            y += row_h
            c.line(x+44,y-1,x+w-44,LINE)
        for i,v in enumerate(footer):
            c.text(64,h-70*(len(footer)-i)+24,v,45,ICE)
        raw = encode_image(c.image,close_input=True)
    return (ImagePart(raw,0,len(songs)),),((0,len(songs)),)
