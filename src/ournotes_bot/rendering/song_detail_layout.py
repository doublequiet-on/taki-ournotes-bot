# L3
# Input: Captured song/charts, optional validated score events and their source/cache notice.
# Output: Approved song detail layout with source skill timing on a real time axis.
# Pos: Rendering / Song details.
# Effects: Pillow and injected asset loading only.
from .labels import label as ui_label
from ..data import localized_text
import math
from .haneoka_theme import lines, prepared_render_assets
from .song_art import (COLORS, DIFFICULTIES, ICE, LINE, SOFT, TEXT, attribute, band_mark, bpm_label, chart_slots,
                       difficulty, fit, mark, mission, score_present, sheet, sleeve, wash)
from .image_output import encode_image,check_geometry


def seconds_at(tick,bpms):
    rows=sorted(bpms,key=lambda e:e['t'])
    if not rows or rows[0]['t']!=0 or any(e['bpm']<=0 for e in rows):return None
    import math
    import struct
    f=lambda value:struct.unpack('f',struct.pack('f',value))[0]
    total=0.0
    for i,row in enumerate(rows):
        if i+1<len(rows) and rows[i+1]['t']<=tick:
            total+=(rows[i+1]['t']-row['t'])*60000/f(f(row['bpm'])*480)
        else:
            return (round(total)+math.floor((tick-row['t'])*60000/f(f(row['bpm'])*480)))/1000
    return round(total)/1000



def judged_times(score):
    """Count eighth-beat judgments using the source meter and binary32 clock.

    Visible/automatic guides use the same source conversion as merged slide
    endpoints; hidden guide nodes remain structural.
    """
    import math
    import struct
    events=(score or {}).get('events',{});bpms=events.get('bpm',[])
    if not bpms:return None
    f=lambda value:struct.unpack('f',struct.pack('f',value))[0]
    bases=[];elapsed=0.0;previous=0;tempo=120.0
    for row in sorted(bpms,key=lambda r:r['t']):
        if row['bpm']<=0:return None
        elapsed+=(row['t']-previous)*60000/f(f(tempo)*480)
        bases.append((row['t'],round(elapsed),f(row['bpm'])))
        previous,tempo=row['t'],row['bpm']
    meters=[];bar=0;previous=0;measure=1920
    for row in sorted(events.get('sig',[]) or [{'t':0,'sig':[4,4]}],key=lambda r:r['t']):
        t=row['t'];num,den=row['sig']
        if num<=0 or den<=0 or num*1920//den<=0:return None
        bar+=(t-previous)//measure
        measure=num*1920//den
        meters.append((t,bar,measure,f(f(num*4)/den)))
        previous=t
    if meters[0][0]>0:meters.insert(0,(0,0,1920,4.0))
    def position(tick):
        t,bar,unit,_=next((r for r in reversed(meters) if r[0]<=tick),meters[0])
        offset,part=divmod(tick-t,unit)
        return bar+offset,f(f(part)/f(unit))
    def source_ms(tick):
        t,base,bpm=next((r for r in reversed(bases) if r[0]<=tick),bases[0])
        return math.floor((tick-t)*60000/f(bpm*480)+base)
    tempo_changes=[(position(t),source_ms(t),bpm) for t,_,bpm in bases]
    meter_changes=[(position(t),source_ms(t),beats) for t,_,_,beats in meters]
    def ms_position(bar,progress):
        target=(bar,progress)
        met=next((r for r in reversed(meter_changes) if r[0]<target),((0,0),0,4.0))
        bpm=next((r for r in reversed(tempo_changes) if r[0]<target),((0,0),0,160.0))
        (basebar,baseprogress),base_ms,_=met if met[1]>bpm[1] else bpm
        seconds_per_bar=f(f(met[2]*60)/bpm[2])
        elapsed=f(f(seconds_per_bar*f(bar-basebar))+f(seconds_per_bar*f(progress-baseprogress)))
        return base_ms+math.floor(f(elapsed*1000))
    def ms(tick):return ms_position(*position(tick))
    def beats_in_bar(bar):
        return next((beats for _,start,_,beats in reversed(meters) if start<=bar),4.0)
    def eighths(start,end):
        bar,progress=position(start)
        step=1/(2*beats_in_bar(bar))
        while True:
            progress+=step
            if progress>=1:
                bar+=1;progress-=1;step=1/(2*beats_in_bar(bar))
            now=ms_position(bar,f(progress))
            if now>=ms(end):return
            yield now
    from .chart_judgments import judgments
    return judgments((score or {}).get('notes',[]), position, ms_position, bases, eighths)




def fever_spans(events):
    """Only the captured start/end-pair format defines drawable intervals."""
    return [v for v in events.get('fever',[]) if isinstance(v,(list,tuple)) and len(v)==2
            and all(type(t) in (int,float) for t in v) and 0<=v[0]<v[1]]


def timeline(score):
    """Source skill times are independent of optional judgment-count support."""
    import math
    events=(score or {}).get('events',{});bpms=events.get('bpm',[])
    times=judged_times(score)
    nodes=[v for n in (score or {}).get('notes',[]) for v in (n.get('node',[]) if n.get('type') in ('long','guide') else [n])]
    end=seconds_at(max((v['t'] for v in nodes),default=0),bpms)
    if end is None:return None
    duration=max([end]+[seconds_at(t,bpms)+5 for t in events.get('skill',[])])+2
    density=[0]*(math.ceil(duration*2)+1) if times else []
    for t in times or ():density[int(t*2)]+=1
    windows=[]
    for tick in sorted(events.get('skill',[])):
        start=seconds_at(tick,bpms)
        if start is None:continue
        count=sum(start<=t<start+5 for t in times) if times else None
        windows.append(dict(start=start,end=min(duration,start+5),count=count,percent=count/len(times)*100 if times else None))
    for w in windows:w['rank']=1+sum(v['count']>w['count'] for v in windows) if times else None
    fever=[(seconds_at(a,bpms),seconds_at(b,bpms)) for a,b in fever_spans(events)]
    return dict(duration=duration,density=density,windows=windows,fever=fever,last=max(times) if times else end)


def _header(c, song, cover, locale):
    wash(c,(0,0,1440,665),['#445980','#1d2949','#181933'])
    c.draw.polygon([(0,0),(301,0),(0,590)], fill='#506487')
    sleeve(c,cover,63,87,513)
    title = localized_text(song,'title',locale)
    band = localized_text(song,'band',locale)
    color = song.traits.color if song.traits else None
    if color:
        attribute(c,color,718,221,111 if len(title)<7 else 90)
    left = 721+(130 if len(title)<7 else 110) if color else 721
    rows = lines(title,1384-left,68,True) if len(title)>12 else (title,)
    for i,line in enumerate(rows):
        fit(c,left,221+(i-(len(rows)-1)/2)*min(86,250/len(rows)),line,1384-left,
            132 if len(rows)==1 else min(72,228//len(rows)),TEXT,True)
    c.line(720,320 if len(rows)<3 else 350,1368,'#4e5778')
    band_mark(c,band,720,443,590 if band=='CRYCHIC' else 334,151)
    fit(c,1384,579,f'#{song.id}',360,48,SOFT,False,'right')
    wash(c,(0,666,1440,364),['#182947','#202441','#271e3b'])
    for i,(name,ch) in enumerate(chart_slots(song)):
        w = 1360/len(DIFFICULTIES)
        x = 40+(i+.5)*w
        if i:
            c.draw.line((x-w/2,680,x-w/2,984),fill=LINE,width=3)
        difficulty(c,name,x-132,741,264,79)
        fit(c,x,852,ch.level if ch else '—',w-20,110,TEXT,True,'center')
        count = ch.notes if ch and ch.notes is not None else '—'
        fit(c,x,956,f'{count} Note',w-25,46,TEXT,False,'center')
    c.line(0,1030,1440,'#4d5173')


def _section(c,y,text,qualifier=''):
    fit(c,56,y,text,794,54,'#e1e7f8',True)
    if qualifier:
        fit(c,1384,y,qualifier,515,45,SOFT,False,'right')


def _metrics(c,y,song,locale,bpms):
    wash(c,(0,y,1440,205),['#252940','#22243d'])
    duration = song.catalog.get('duration_ms')
    length = f'{duration//60000}:{duration//1000%60:02}.{duration%1000:03}' if type(duration) is int else '—'
    values = [('曲长',length,240,390),('BPM',bpm_label(bpms),626,355),
              ('实装时间',song.catalog.get('available_at',song.start_at) or '—',1105,516)]
    for x in (435,823):
        c.draw.line((x,y+33,x,y+170),fill=LINE,width=3)
    for label,value,x,w in values:
        fit(c,x,y+58,ui_label(label,locale),w,46,SOFT,False,'center')
        fit(c,x,y+134,value,w,54,TEXT,True,'center')


def _missions(c,y,song,locale,fever):
    _section(c,y,ui_label('激奏段',locale),'EXPERT')
    tasks = song.traits.missions if song.traits and song.traits.missions else ()
    n = max(len(tasks),len(fever),1)
    pitch = 1328/n
    for i in range(n):
        x = 56+pitch*(i+.5)
        name = tasks[i] if i<len(tasks) else '—'
        if i:
            a = x-pitch/2
            c.draw.line((a-32,y+130,a+32,y+130),fill=SOFT,width=4)
            c.draw.line((a+10,y+111,a+32,y+130,a+10,y+149),fill=SOFT,width=4)
        mission(c,name,x-98,y+130,88)
        fit(c,x-40,y+130,name,pitch*.56,50,TEXT,True)
        if i<len(fever):
            start,end = fever[i]
            fit(c,x,y+221,f'{start:.3f}–{end:.3f} '+ui_label('秒',locale),pitch-18,42,TEXT,False,'center')


def _graph(c,y,data,locale):
    windows = data['windows']
    qualifier = {'ja':'毎回 5 秒','en':'5s each'}.get(locale,'每次 5 秒')
    _section(c,y,ui_label('技能时间轴',locale),'EXPERT    '+qualifier)
    total = max(10, math.ceil(max([data['last']]+[w['end'] for w in windows])/10)*10)
    left,right = 106,1334
    tx = lambda seconds: round(left+(right-left)*seconds/total)
    base = y+333
    c.draw.rectangle((56,y+77,1384,y+432),fill='#15182e',outline=LINE,width=2)
    c.draw.rectangle((left,y+176,right,base),fill='#111931')
    step = 30 if total>130 else 20
    for t in [*range(0,max(1,total-14),step),total]:
        x = tx(t)
        c.draw.line((x,y+176,x,base+14),fill='#56658a',width=2)
        fit(c,x,base+56,t,90,40,TEXT,False,'center')
    axis = {'ja':'時間（秒）','en':'Time (s)'}.get(locale,'时间（秒）')
    if windows and windows[-1]['start']/total>.82:
        fit(c,left,y+130,axis,202,36,SOFT)
    else:
        fit(c,right,y+130,axis,202,36,SOFT,False,'right')
    for i,w in enumerate(windows,1):
        a,b = tx(w['start']),tx(w['end'])
        c.draw.rectangle((a,y+174,b,base),fill='#163247',outline='#86d7e8',width=3)
        fit(c,(a+b)/2,y+133,i,65,49,ICE,True,'center')
    density = data['density']
    peak = max(density,default=0)
    for i,n in enumerate(density):
        if n:
            x = tx(i/2)
            hi = base-round(n*141/peak)
            inside = any(w['start']<=i/2<w['end'] for w in windows)
            c.draw.rectangle((x,hi,max(x,tx((i+1)/2)-2),base),fill='#aff1ff' if inside else '#637fb9')
    c.draw.line((left,base,right,base),fill='#93a3ce',width=3)
    for i,w in enumerate(windows):
        width = 1328/len(windows)
        x = 56+(i+.5)*width
        if i:
            c.draw.line((x-width/2,y+466,x-width/2,y+676),fill=LINE,width=2)
        for dy,value,size,color in [(501,i+1,48,ICE),(580,f"{w['start']:.3f} "+ui_label('秒',locale),45,TEXT),
                                    (647,f"{w['count'] if w['count'] is not None else '?'} Note",48,TEXT)]:
            fit(c,x,y+dy,value,width-10,size,color,dy!=580,'center')


def _reward(c,art,row,x,y):
    image = art.get((row['image'],(75,75)))
    if image:
        c.paste(image,x,y-31,61,61,contain=True,trim=True)
    else:
        label = row.get('label',{})
        fit(c,x,y,label.get('zh') or label.get('ja') or '?',60,30,SOFT)
    fit(c,x+69,y,f"×{row['count']:,}",147,43,TEXT)


def _prizes(c,y,song,art,locale):
    cat = song.catalog
    ranks = {v['scoreRank']:v['requiredScore'] for v in cat.get('score_ranks',())}
    if cat.get('score_rewards'):
        _section(c,y,ui_label('得分奖励',locale))
        y += 74
        for row in cat['score_rewards']:
            wash(c,(56,y,1328,114),['#20223d','#232644','#1b1c34'])
            c.line(56,y,1384,LINE)
            tier = row['tier']
            rank = {3:'C',4:'B',5:'A',6:'S',7:'SS'}.get(tier,str(tier))
            mark(c,f'song/ratings/score-{rank}.png',281,y+57,139,108,fallback=rank)
            points = f'{ranks[tier]:,}' if tier in ranks else '—'
            fit(c,885,y+57,points+' '+ui_label('分',locale),440,54,TEXT,True,'right')
            _reward(c,art,row,949,y+57)
            y += 114
        y += 113
    if cat.get('combo_rewards'):
        _section(c,y,ui_label('连击奖励',locale))
        y += 122
        fit(c,188,y,ui_label('连击数',locale),244,47,SOFT,True,'center')
        for i,label in enumerate(('25%','50%','75%','FC')):
            fit(c,469+i*266,y,label,230,49,SOFT,False,'center')
        y += 65
        for name,ch in chart_slots(song):
            c.line(42,y,1398,LINE)
            difficulty(c,name,56,y+94,265,80)
            for row in cat['combo_rewards'].get(name.lower(),()):
                i = row['tier']
                if i not in range(4):
                    continue
                x = 469+266*i
                value = math.ceil(ch.notes*(i+1)/4) if ch and ch.notes is not None else '—'
                fit(c,x,y+53,value,225,54,TEXT,True,'center')
                _reward(c,art,row,x-92,y+136)
            y += 190
        y += 75
    return y


def _event(c,y,song,event,art,locale):
    title = event.get('titles', {}).get(locale) or event['title']
    fit(c,56,y,title,852,55,TEXT,True)
    badge = (ui_label('先行曲',locale)+'    ' if event['normal'] else '')+ui_label(event['mode'],locale)+f"  #{event['id']}"
    fit(c,1384,y,badge,456,47,ICE,True,'right')
    image = art.get((event['image'],(605,262)))
    if image:
        c.paste(image,56,y+71,605,262,contain=True)
    rows = [('活动开始',event['start']),('活动结束',event['end'])]
    if event['normal']:
        rows.append(('常规开放',event['normal']))
    regular = song.traits.color if song.traits else None
    different = regular in COLORS and event['attribute'] in COLORS and regular!=event['attribute']
    if different:
        rows.append(('本曲属性',''))
    pitch = min(87,264/len(rows))
    for i,(label,value) in enumerate(rows):
        cy = y+202+(i-(len(rows)-1)/2)*pitch
        fit(c,705,cy,ui_label(label,locale),209,45,SOFT)
        if value:
            fit(c,1384,cy,value,452,49,TEXT,True,'right')
        else:
            attribute(c,regular,949,cy,78)
            fit(c,1048,cy,'→',73,52,SOFT)
            attribute(c,event['attribute'],1143,cy,78)
    c.line(56,y+367,1384,LINE)
    bands,colors = event['bands'],event['colors']
    multi = len(bands)>1 or len(colors)>1
    if bands:
        fit(c,78 if multi else 120,y+451,ui_label('加成乐队',locale),202,44,SOFT)
        for j,band in enumerate(bands):
            w = (1020 if multi else 320)//len(bands)
            band_mark(c,band,334+j*w,y+451,w-18,117)
    if colors:
        by = y+(590 if multi and bands else 451)
        if not multi:
            c.draw.line((689,y+403,689,y+513),fill=LINE,width=3)
        fit(c,78 if multi else 819,by,ui_label('加成属性',locale),202,44,SOFT)
        for j,color in enumerate(colors):
            pitch = (1030 if multi else 288)//len(colors)
            x = (334 if multi else 1057)+pitch*j
            attribute(c,color,x,by,83)
            fit(c,x+96,by,ui_label(COLORS.get(color,'—'),locale),pitch-102,45,TEXT,True)
    return y+595+(139 if multi and bands and colors else 0)


def render(song,score,locale='zh',*,load,band_logos=(),notice=''):
    if not song.jacket_url or not score_present(score):
        return None
    cat = song.catalog
    data = timeline(score)
    credits = [(ui_label(label,locale), lines(localized_text(song,key,locale) or '—',1105,45))
               for key,label in (('lyricist','作词'),('composer','作曲'),('arranger','编曲'))]
    credits_h = 71+sum(84*len(v) for _,v in credits)
    related = cat.get('song_events',())
    hints = lines(notice,1328,40) if notice else ()
    h = 1030+credits_h+205+129+366+794
    if cat.get('score_rewards'):
        h += 187+114*len(cat['score_rewards'])
    if cat.get('combo_rewards'):
        h += 262+190*len(DIFFICULTIES)
    if related:
        h += 122+sum(595+(139 if e['bands'] and e['colors'] and
                           (len(e['bands'])>1 or len(e['colors'])>1) else 0) for e in related)
    h += 60*len(hints)+24
    check_geometry((1440,h))
    requests = {(song.jacket_url,(513,513))}
    requests.update((v['image'],(605,262)) for v in related if v['image'])
    for rows in (cat.get('score_rewards',()), *cat.get('combo_rewards',{}).values()):
        requests.update((row['image'],(75,75)) for row in rows if row['image'])
    with prepared_render_assets(requests,load) as art:
        cover = art[(song.jacket_url,(513,513))]
        if cover is None:
            return None
        c = sheet(1440,h)
        _header(c,song,cover,locale)
        y = 1107
        for label,values in credits:
            fit(c,72,y,label,163,46,SOFT)
            for text in values:
                c.text(247,y,text,45,TEXT)
                y += 84
        y = 1030+credits_h
        _metrics(c,y,song,locale,score['events']['bpm'])
        y += 334
        _missions(c,y,song,locale,data['fever'])
        y += 366
        _graph(c,y,data,locale)
        y = _prizes(c,y+794,song,art,locale)
        if related:
            _section(c,y,ui_label('关联活动',locale))
            y += 122
            for event in related:
                y = _event(c,y,song,event,art,locale)
        for i,line in enumerate(hints):
            c.text(56,y+30+60*i,line,40,SOFT)
        return encode_image(c.image,close_input=True)
