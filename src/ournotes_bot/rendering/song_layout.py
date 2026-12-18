"""One complete song list in query order, with game levels and mission icons."""
import math
import re
from functools import lru_cache

from PIL import Image, ImageDraw

from ..data import localized_text
from .haneoka_theme import lines, prepared_render_assets
from .image_output import canvas_budget, MAX_IMAGE_EDGE, MAX_IMAGE_PIXELS, check_geometry, encode_image
from .readable_pages import ImagePart
from .song_art import (BANDS, COLORS, ICE, LINE, NIGHT, SOFT, TEXT,
                       attribute, band_mark, chart_slots, fit, mission, sheet, wash)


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


def _title(value,width):
    if len(value)>11:
        value = re.sub(r'\s*(\([^()]+\))$', r'\n\1', value)
    return lines(value,width,59 if len(value)>11 else 65,True)


def render_list(songs,query,locale='zh',*,load,notice='',date_label=''):
    songs = tuple(songs)
    if not songs:
        return (),()
    bands = {localized_text(v,'band',locale) for v in songs}
    band = next(iter(bands)) if len(bands)==1 else ''
    solo = bool(band in BANDS or band=='CRYCHIC')
    colors = {v.traits.color if v.traits else None for v in songs}
    color = next(iter(colors)) if len(colors)==1 else None
    offset = 36+34*len(str(len(songs)))
    title_width = 812-offset
    rows = [_title(localized_text(v,'title',locale),title_width) for v in songs]
    heights = [max(222,90+len(t)*70) for t in rows]
    footer = lines(notice,1910,48) if notice else ()
    w,head = 2048,196
    dates = lines(date_label, 920, 48) if date_label else ()
    head = max(head, 40+len(dates)*62)
    h = head+sum(heights)+len(footer)*70+16
    # Scale complete rows into one column without allocating an oversized master.
    scale = min(1,MAX_IMAGE_EDGE/max(w,h),math.sqrt(MAX_IMAGE_PIXELS/(w*h)))
    page_size = int(w*scale),int(h*scale)
    check_geometry(page_size)
    requests = {(song.jacket_url,(184,184)) for song in songs if song.jacket_url}
    with canvas_budget(*page_size), prepared_render_assets(requests,load) as art:
        page = sheet(*page_size)

        def paste_strip(strip,top):
            start = round(top*page.height/h)
            stop = round((top+strip.height)*page.height/h)
            with strip.image as image:
                if scale == 1:
                    page.image.paste(image,(0,start))
                else:
                    with image.resize((page.width,stop-start),Image.Resampling.LANCZOS) as scaled:
                        page.image.paste(scaled,(0,start))

        c = sheet(w,head)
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
        count = {'ja':'曲','en':'song' if len(songs)==1 else 'songs'}.get(locale,'首')
        c.text(x,head//2,heading,92,TEXT,True)
        c.text(c.width-64,head//2,f'{len(songs)} {count}',68,TEXT,True,'right')
        for index, line in enumerate(dates):
            fit(c, x+280, head//2+(2*index-len(dates)+1)*31, line, 920, 48, SOFT)
        paste_strip(c,0)
        y = head
        for i,(song,title,row_h) in enumerate(zip(songs,rows,heights)):
            c = sheet(w,row_h)
            cy = row_h//2
            wash(c,(0,0,w,row_h),['#242e52' if i%2==0 else '#232946','#20213d',NIGHT])
            fit(c,offset+25,cy,i+1,offset-16,58,SOFT,True,'right')
            jacket = art.get((song.jacket_url,(184,184)))
            if jacket is not None:
                c.paste(jacket,offset+49,cy-92,184,184)
            else:
                c.draw.rectangle((offset+49,cy-92,offset+233,cy+92),fill='#344368')
                fit(c,offset+141,cy,'?',150,70,SOFT,True,'center')
            traits = song.traits
            if traits:
                attribute(c,traits.color,offset+168,cy+53,78)
            size = 59 if len(localized_text(song,'title',locale))>11 else 65
            start = cy-(len(title)*70+58)//2
            for j,v in enumerate(title):
                fit(c,offset+270,start+j*70+35,v,title_width,size,TEXT,True)
            byline = '' if solo else localized_text(song,'band',locale)+'  '
            fit(c,offset+270,start+len(title)*70+32,byline+f'#{song.id}',title_width,50,SOFT)
            tasks = traits.missions if traits else ()
            if tasks:
                pitch = min(110,330//len(tasks))
                for j,name in enumerate(tasks):
                    mission(c,name,1278+(j-(len(tasks)-1)/2)*pitch,cy,min(108,pitch))
            else:
                fit(c,1278,cy,'—',295,42,SOFT,False,'center')
            for j,(_,chart) in enumerate(chart_slots(song)):
                tile,mask = _tile(j)
                left = 1473+j*134
                c.image.paste(tile,(left,cy-57),mask)
                level = chart.level if chart else '—'
                fit(c,left+62,cy,level,112,75,TEXT,True,'center')
            c.line(44,row_h-1,w-44,LINE)
            paste_strip(c,y)
            y += row_h
        if footer:
            c = sheet(w,h-y)
            for i,v in enumerate(footer):
                c.text(64,40+70*i,v,48,ICE)
            paste_strip(c,y)
        raw = encode_image(page.image,close_input=True)
    return (ImagePart(raw,0,len(songs)),),((0,len(songs)),)
