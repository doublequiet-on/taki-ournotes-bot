"""One continuous score. All rails, meter lines and notes use the same tick scale."""
import math
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw, ImageOps

from ..data import localized_text
from .haneoka_theme import lines, prepared_render_assets
from .image_output import canvas_budget, check_geometry, encode_image, ImageBudgetError
from .labels import label as ui_label
from .note_skin import draw_note
from .song_art import (ICE, LINE, NIGHT, SOFT, TEXT, attribute, band_mark, bpm_label,
                       difficulty, fit, mission, score_present, sheet, sleeve, wash)
from .song_detail_layout import fever_spans, judged_times, seconds_at

TRACK_WIDTH = 384
COLUMN_PITCH = 720
SIDEBAR = 864
MARGIN = 84
PX_PER_TICK = 144/480
CHART_MAX_PIXELS = 96_000_000
CHART_MAX_EDGE = 30_000


@dataclass(frozen=True)
class Column:
    left: int
    bottom: int
    lo: float
    hi: float

    def y(self,tick):
        return MARGIN if tick==self.hi else self.bottom-round((tick-self.lo)*PX_PER_TICK)


def _stamp(seconds):
    minutes, tenths = divmod(math.floor(seconds*10+.5),600)
    return f'{minutes}:{tenths//10:02}.{tenths%10}'


def _bars(events,end):
    meter = sorted(events.get('sig',[]),key=lambda e:e['t'])
    if not meter or meter[0]['t']>0:
        meter.insert(0,{'t':0,'sig':[4,4]})
    result = []
    for i,change in enumerate(meter):
        t = change['t']
        numerator,denominator = change['sig']
        if min(numerator,denominator)<=0 or denominator>1920:
            raise ValueError('Meter is invalid or below one tick')
        step = 1920/denominator
        stop = min(end,meter[i+1]['t']) if i+1<len(meter) else end
        while t<stop:
            following = min(stop,t+step*numerator)
            if following<=t or len(result)>=20000:
                raise ImageBudgetError('Invalid score span')
            result.append((t,following,step,len(result)))
            t = following
    return result


def _columns(events,notes,end):
    bars = _bars(events,end)
    if not bars:
        return (),()
    sig = events.get('sig',())
    per_column = 8 if len(sig)==1 and tuple(sig[0]['sig'])==(3,4) else 11
    count = math.ceil(len(bars)/per_column)
    if len(events['bpm'])>1:
        count = min(len(bars),max(7,math.floor(end/(per_column*1920)+.5)))
    elif len(sig)==1:
        # Remove only whole leading measures with no guide, note, trigger or fever.
        excess = len(bars)%count
        first = min([v['t'] for n in notes for v in n.get('node',[n])]
                    +list(events.get('skill',()))+[a for a,_ in fever_spans(events)])
        if bars[excess][0]<=first:
            bars = bars[excess:]
    start = bars[0][0]
    boundary = [start+(end-start)*i/count for i in range(count+1)]
    bottom = MARGIN+round((end-start)*PX_PER_TICK/count)
    columns = tuple(Column(SIDEBAR+168+i*COLUMN_PITCH,bottom,boundary[i],boundary[i+1]) for i in range(count))
    return columns,bars


def skill_end_tick(start, bpms, duration=5):
    """Advance seconds across tempo changes, rather than assuming a fixed beat span."""
    rows=sorted(bpms,key=lambda row:row['t'])
    if not rows or rows[0]['t']!=0 or any(row['bpm']<=0 for row in rows):return None
    tempo=next(row['bpm'] for row in reversed(rows) if row['t']<=start)
    tick=start;remaining=duration
    for row in rows:
        if row['t']<=start:continue
        seconds=(row['t']-tick)*60/(tempo*480)
        if seconds>=remaining:return tick+remaining*tempo*480/60
        remaining-=seconds;tick=row['t'];tempo=row['bpm']
    return tick+remaining*tempo*480/60



def _sidebar(c,song,chart,score,cover,locale,mirror,durations,notice):
    events = score['events']
    bpms = events['bpm']
    skills = sorted(events.get('skill',()))
    spans = fever_spans(events)
    tasks = song.traits.missions if song.traits and song.traits.missions else ()
    hints = lines(notice,698,38) if notice else ()
    pitch = 133 if c.height<3970 else 154
    h = 2285+pitch*(len(skills)+max(len(tasks),len(spans)))+(257 if pitch==154 else 229)+55*len(hints)+24
    rail = sheet(SIDEBAR,max(c.height,h))
    wash(rail,(0,0,SIDEBAR,1210),['#48658f','#253252','#191b36','#2b274c'],vertical=True)
    rail.draw.polygon([(0,0),(479,0),(0,952)],fill='#455b80')
    sleeve(rail,cover,91,89,566)
    title = localized_text(song,'title',locale)
    color = song.traits.color if song.traits else None
    if color:
        attribute(rail,color,82,822,121)
    x = 239 if color else 84
    titles = lines(title,780-x,66,True) if len(title)>10 else (title,)
    for j,v in enumerate(titles):
        pitch_title = min(225//len(titles),88)
        fit(rail,x,822+(j-(len(titles)-1)/2)*pitch_title,v,780-x,
            158 if len(titles)==1 else max(1,pitch_title-5),TEXT,True)
    rail.line(84,948,780,'#5b6681')
    band_mark(rail,localized_text(song,'band',locale),84,1050,347,162)
    fit(rail,780,1050,f'#{song.id}',325,66,SOFT,False,'right')
    wash(rail,(0,1210,864,288),['#182949','#1a2240','#251e3b'])
    rail.line(0,1210,864,'#719bb7')
    rail.line(0,1498,864,LINE)
    difficulty(rail,chart.difficulty,82,1354,344,106)
    fit(rail,460,1354,chart.level,147,126,TEXT,True)
    if mirror:
        fit(rail,780,1354,{'ja':'ミラー','en':'Mirror'}.get(locale,'镜像'),148,64,ICE,True,'right')
    for y,k,v in ((1670,'Note',chart.notes if chart.notes is not None else '?'),(1886,'BPM',bpm_label(bpms))):
        rail.text(84,y,k,74,SOFT)
        fit(rail,780,y,v,498,128,TEXT,True,'right')
    rail.line(0,2040,864,LINE)
    rail.text(84,2185,ui_label('技能',locale),75,TEXT,True)
    if not durations:
        label = {'ja':'各 5 秒','en':'5s each'}.get(locale,'每段 5 秒')
        fit(rail,780,2185,label,454,75,SOFT,False,'right')
    y = 2285
    if skills:
        wash(rail,(0,y,864,len(skills)*pitch),['#232440','#212039'])
        for i,t in enumerate(skills):
            cy = y+pitch//2
            rail.text(84,cy,f'S{i+1}',71,ICE,True)
            fit(rail,256 if durations else 780,cy,_stamp(seconds_at(t,bpms)),265,69,TEXT,False,
                'left' if durations else 'right')
            if durations:
                fit(rail,780,cy,f'{durations[i]:g}s',196,76,TEXT,True,'right')
            y += pitch
    y += 157 if pitch==154 else 129
    rail.text(84,y,ui_label('激奏段',locale),77,TEXT,True)
    y += 100
    for i in range(max(len(tasks),len(spans))):
        wash(rail,(0,y,864,pitch),['#232440','#212039'])
        cy = y+pitch//2
        if i<len(tasks):
            mission(rail,tasks[i],132,cy,100)
            fit(rail,192,cy,tasks[i],195,56,TEXT,True)
        if i<len(spans):
            start,end = spans[i]
            time = f'{_stamp(seconds_at(start,bpms))} – {_stamp(seconds_at(end,bpms))}'
            fit(rail,780,cy,time,379,54,SOFT,False,'right')
        y += pitch
    for i,v in enumerate(hints):
        rail.text(84,y+45+i*55,v,38,SOFT)
    image = rail.image
    if image.height>c.height:
        image = ImageOps.contain(image,(SIDEBAR,c.height),Image.Resampling.LANCZOS)
    c.image.paste(image,((SIDEBAR-image.width)//2,0))
    c.draw.line((863,0,863,c.height),fill='#3f4c6d',width=2)


def _positions(rows, bottom):
    """Pool adjacent crowded readings, keeping their order and exact anchor ticks."""
    groups = []
    offset = 0
    for index,(target,height,*_) in enumerate(rows):
        offset += height/2
        groups.append((target-offset,1))
        offset += height/2
        while len(groups)>1:
            a,n = groups[-2]
            b,m = groups[-1]
            if a/n<=b/m:
                break
            groups[-2:] = [(a+b,n+m)]
    i = 0
    cursor = 0
    for total,n in groups:
        start = min(bottom+MARGIN-offset-5,max(5,total/n))
        for _ in range(n):
            yield round(start+cursor+rows[i][1]/2)
            cursor += rows[i][1]
            i += 1


def _grid(c,col,bars,bpms,counts,last):
    x = col.left
    right = x+TRACK_WIDTH
    wash(c,(x,MARGIN,TRACK_WIDTH,col.bottom-MARGIN),['#151e34','#0f1727','#101426','#0f1727','#151e34'])
    for i in range(1,6):
        c.draw.line((x+64*i,MARGIN,x+64*i,col.bottom),fill='#455278' if i==3 else '#26314a',width=2)
    readings = []
    for t,next_t,step,index in bars:
        if t>=col.hi or next_t<=col.lo:
            continue
        if index%2:
            ImageDraw.Draw(c.image,'RGBA').rectangle((x,col.y(min(next_t,col.hi)),right,col.y(max(t,col.lo))),
                                                    fill=(100,137,203,12))
        s = t+step
        while s<min(next_t,col.hi):
            if s>=col.lo:
                y = col.y(s)
                c.draw.line((x,y,right,y),fill='#35405d',width=2)
                for a in (x,right-13):
                    c.draw.line((a,y,a+13,y),fill='#7185a9',width=2)
            s += step
        if t<col.lo:
            continue
        y = col.y(t)
        c.draw.line((x-9,y,right+9,y),fill='#62759c' if index%4 else '#9bb0d6',width=2 if index%4 else 3)
        readings.append((y,40,t,None))
    if last:
        readings.append((MARGIN,40,col.hi,None))
    if len(bpms)>1:
        for row in bpms:
            if col.lo<=row['t']<col.hi or (last and row['t']==col.hi):
                y = col.y(row['t'])
                c.draw.line((x,y,right,y),fill='#eec383',width=2)
                readings.append((y,25,row['t'],row['bpm']))
    c.draw.rectangle((x,MARGIN,right,col.bottom),outline='#8ea3c9',width=2)
    readings.sort(key=lambda v:v[0])
    occupied = []
    for (y,h,t,bpm),cy in zip(readings,_positions(readings,col.bottom)):
        occupied.append(cy)
        if y!=cy:
            c.draw.line((x,y,x-30,cy),fill='#98a8ca',width=2)
            if not bpm:
                c.draw.line((right,y,right+30,cy),fill='#98a8ca',width=2)
        pad = 36 if y!=cy else 23
        if bpm:
            fit(c,x-pad,cy,f'{bpm:g} BPM',157-pad,21,'#ffd38c',True,'right')
        else:
            seconds = seconds_at(t,bpms)
            fit(c,x-pad,cy,_stamp(seconds),152-pad,27,SOFT,True,'right')
            if counts is not None:
                fit(c,right+pad,cy,bisect_right(counts,seconds),150-pad,37,TEXT,True)
    return occupied

def _slashes(c,x,y,side,tint,span=11):
    for offset in (11,22):
        cy = y+offset*side
        c.draw.line((x-span,cy+5,x+span,cy-5),fill=NIGHT,width=7)
        c.draw.line((x-span,cy+5,x+span,cy-5),fill=tint,width=4)


@lru_cache(maxsize=2)
def _glow(is_skill):
    w = TRACK_WIDTH if is_skill else 105
    rgb = (29,154,171) if is_skill else (210,108,173)
    strip = Image.new('RGBA',(w,1))
    strip.putdata([(*rgb,round(34+95*(1-i/w)**4 if is_skill else 106*(i/w)**1.6)) for i in range(w)])
    return strip


def _interval(c,col,is_skill,number,name,start,end,occupied):
    if start>=col.hi or end<=col.lo:
        return
    sy = col.y(max(start,col.lo))
    ey = col.y(min(end,col.hi))
    edge = col.left if is_skill else col.left+TRACK_WIDTH
    side = -1 if is_skill else 1
    rail = edge+7*side
    tint = '#65d0df' if is_skill else '#efa3cf'
    strip = _glow(is_skill)
    shade = strip.resize((strip.width,max(1,sy-ey)),Image.Resampling.NEAREST)
    c.image.paste(shade,(edge if is_skill else edge-strip.width,ey),shade)
    c.draw.line((rail,sy,rail,ey),fill=tint,width=9)
    for y,cut,direction in ((sy,start<col.lo,1),(ey,end>col.hi,-1)):
        if cut:
            _slashes(c,rail,y,direction,tint)
        else:
            c.draw.line((rail,y,edge-side*30,y),fill=tint,width=4)
    if start<col.lo:
        if is_skill:
            c.text(edge-76,sy+39,f'S{number}',26,ICE,True,'center')
        else:
            mission(c,name,edge+40,sy+39,36)
            fit(c,edge+65,sy+39,name,96,22,'#ecc4de',True)
        return
    # A short interval keeps its real endpoints. Move its label, never its rail.
    target = sy-78
    options = (target+delta*sign for delta in range(0,c.height,18) for sign in (-1,1))
    lift = next((v for v in options if 35<=v<c.height-35 and all(abs(v-y)>=58 for y in occupied)),sy)
    occupied.append(lift)
    if sy-ey<108 or lift!=target:
        c.draw.line((edge+12*side,sy,edge+16*side,sy,edge+16*side,lift),fill=tint,width=2)
    fill = '#228198' if is_skill else '#a33c72'
    left = edge-166 if is_skill else edge+12
    wash(c,(left,lift-31,154,62),[NIGHT,fill] if is_skill else [fill,NIGHT])
    c.draw.line((edge+12*side,lift-31,edge+12*side,lift+31),fill='#edfffd',width=4)
    c.draw.polygon([(edge+12*side,lift-30),(edge+159*side,lift-30),(edge+12*side,lift-26)],fill=tint)
    c.draw.polygon([(edge+12*side,lift+30),(edge+151*side,lift+30),(edge+12*side,lift+27)],fill=tint)
    if is_skill:
        fit(c,edge-88,lift,f'S{number} {name}s',144,34,TEXT,True,'center')
    else:
        mission(c,name,edge+44,lift,46)
        fit(c,edge+72,lift,name,91,23,TEXT,True)


def _edges(a,b,t,mirror):
    u = (t-a['t'])/(b['t']-a['t'])
    def proportion(mode):
        return u*u if mode=='in' else u*(2-u) if mode=='out' else u
    mode = a.get('ease')
    l,r = mode if isinstance(mode,(list,tuple)) else (mode,mode)
    x1 = a['pos']+(b['pos']-a['pos'])*proportion(l)
    x2 = a['pos']+a['size']+(b['pos']+b['size']-a['pos']-a['size'])*proportion(r)
    return (24-x2,24-x1) if mirror else (x1,x2)


def _positioned(p):
    return all(type(p.get(key)) in (float,int) for key in ('t','pos','size'))


def _ribbons(c,col,notes,mirror,last):
    # A single local surface per lane keeps the full-width tinted slide gradient
    # without ever allocating another full-resolution score.
    ribbon = Image.new('RGBA',(TRACK_WIDTH+4,col.bottom-MARGIN+4))
    draw = ImageDraw.Draw(ribbon)
    cuts = []
    for n in notes:
        if n.get('type') not in ('long','guide'):
            continue
        guide = n['type']=='guide'
        seq = [node for node in n['node'] if _positioned(node)]
        if not seq or seq[-1]['t']<col.lo or seq[0]['t']>=col.hi:
            continue
        points = []
        for a,b in zip(seq,seq[1:]):
            lo,hi = max(a['t'],col.lo),min(b['t'],col.hi)
            if b['t']<=a['t']:
                continue
            for t,dir_y in ((col.lo,1),(col.hi,-1)):
                if a['t']<t<=b['t'] and not (last and dir_y==-1):
                    l,r = _edges(a,b,t,mirror)
                    cuts.append(((l+r)*8+col.left,col.y(t),dir_y,guide))
            if hi<=lo:
                continue
            for i in range(1 if points else 0,41):
                t = lo+(hi-lo)*i/40
                l,r = _edges(a,b,t,mirror)
                points.append((l*16+2,r*16+2,col.y(t)-MARGIN+2))
        if not points:
            continue
        def path(u):
            return [(l+(r-l)*u,y) for l,r,y in points]
        left,right = path(0),path(1)
        if guide:
            draw.polygon(left+right[::-1],fill=(171,154,241,60))
        else:
            previous = left
            for i in range(24):
                u = (i+.5)/24
                edge = (1-u)**3+u**4
                fill = (round(74+56*edge),round(118+103*(1-u)**3+35*u**4),round(235+20*edge),round(152+70*edge))
                following = path((i+1)/24)
                draw.polygon(previous+following[::-1],fill=fill)
                previous = following
        for side in (left,right):
            draw.line(side,fill='#978ad5' if guide else '#b4deff',width=2,joint='curve')
    c.image.paste(ribbon,(col.left-2,MARGIN-2),ribbon)
    for x,y,side,guide in cuts:
        _slashes(c,x,y,side,'#b8a4f2' if guide else '#72c6ff',15)


def _notes(c,col,notes,mirror,last):
    painted = set()
    for n in notes:
        if n.get('type')=='guide':
            continue
        seq = n.get('node',[n])
        for j,p in enumerate(seq):
            if not _positioned(p) or p.get('visible') is False:
                continue
            t = p['t']
            if not (col.lo<=t<col.hi or last and t==col.hi):
                continue
            kind = p.get('type') or 'tap'
            if kind=='flick':
                direction = p.get('dir')
                if mirror:
                    direction = {'left':'right','right':'left'}.get(direction,direction)
                if direction in ('left','right'):
                    kind += '-'+direction
            elif n.get('node') and kind!='trace':
                kind = 'slide-start' if j==0 else 'slide-end' if j==len(seq)-1 else 'slide-node'
            x = 24-p['pos']-p['size'] if mirror else p['pos']
            key = (kind,x,t,p['size'])
            if key in painted:
                continue
            painted.add(key)
            draw_note(c,col.left+x*16+p['size']*8,col.y(t),p['size']*16,kind,p['size'])


def render(song,charts,score,preview,locale='zh',*,load,notice='',mirror=False,skill_durations=()):
    selected = next((chart for chart in charts if chart.difficulty==preview),None)
    if not selected or not score_present(score) or not song.jacket_url:
        return ()
    events,notes = score['events'],score['notes']
    skills = sorted(events.get('skill',()))
    if skill_durations and len(skill_durations)!=len(skills):
        raise ValueError('Skill-window count differs from source skill events')
    end = max((v['t'] for n in notes for v in n.get('node',[n])),default=0)
    columns,bars = _columns(events,notes,end)
    if not columns:
        return ()
    width = SIDEBAR+COLUMN_PITCH*len(columns)
    height = columns[0].bottom+MARGIN
    check_geometry((width,height),max_pixels=CHART_MAX_PIXELS,max_edge=CHART_MAX_EDGE)
    durations = skill_durations or (5,)*len(skills)
    bpms = events['bpm']
    tasks = song.traits.missions if song.traits and song.traits.missions else ()
    counts = judged_times(score)
    request = (song.jacket_url,(566,566))
    with canvas_budget(width, height), prepared_render_assets([request],load,('skin001.json','skin001.png')) as assets:
        if assets[request] is None:
            return ()
        c = sheet(width,height)
        _sidebar(c,song,selected,score,assets[request],locale,mirror,skill_durations,notice)
        for index,col in enumerate(columns):
            last = index==len(columns)-1
            if index:
                c.draw.line((col.left-168,34,col.left-168,height-34),fill=LINE,width=2)
            occupied = _grid(c,col,bars,bpms,counts,last)
            left,right = occupied.copy(),occupied.copy()
            for i,(start,duration) in enumerate(zip(skills,durations),1):
                _interval(c,col,True,i,f'{duration:g}',start,skill_end_tick(start,bpms,duration),left)
            for i,(start,stop) in enumerate(fever_spans(events)):
                _interval(c,col,False,i+1,tasks[i] if i<len(tasks) else '—',start,stop,right)
            _ribbons(c,col,notes,mirror,last)
            _notes(c,col,notes,mirror,last)
        return (encode_image(c.image,close_input=True),)
