"""Portraits and rosters from the captured character query."""
import math
import re
from itertools import groupby

from PIL import Image, ImageDraw, ImageOps

from .haneoka_theme import font, lines
from .image_output import encode_image
from .night_assets import icon
from .song_art import ICE, LINE, NIGHT, SOFT, TEXT, band_mark, fit, mix, sheet, wash

# Face centre and crown in the original 1536 px square, ignoring hands and instruments.
_CROWNS = {
    2: (761,145), 4: (760,144), 1: (762,150), 5: (762,145), 3: (799,147),
    10: (798,139), 8: (756,138), 6: (783,138), 9: (753,138), 7: (819,117),
    13: (772,114), 15: (754,117), 11: (773,115), 14: (776,108), 12: (807,118),
    18: (793,112), 19: (786,112), 16: (804,108), 20: (797,114), 17: (781,118),
    23: (753,114), 24: (763,122), 21: (764,126), 25: (776,124), 22: (800,124),
}
_TEAM_SIZE = {1: 937, 2: 924, 3: 826, 4: 907, 5: 920}
_TEAM_COLOR = {1: '#3388bb', 2: '#881144', 3: '#ff7788', 4: '#aa22ee', 5: '#ffaa33'}
_SOLO = {
    6: (334,-42,1640), 8: (427,-19,1580), 9: (373,-32,1610), 10: (289,-49,1668),
    11: (367,33,1540), 12: (310,-31,1650), 13: (194,-73,1780), 14: (201,-38,1780),
    21: (218,-8,1780), 24: (255,-8,1780)
}


def _field(person, key):
    values = person.fields.get(key, {})
    return values.get('zh') or values.get('ja') or values.get('en') or ''


def _color(person):
    return '#'+person.color.lstrip('#') if person.color else '#7790be'


def _art(person, face, size, load):
    kind = 'face' if face else 'sprite'
    art = icon(f'character/assets/{kind}-{person.id}.png', (size, size))
    if art is not None or load is None:
        return art
    url = person.face_url if face else person.image_url
    if url and (asset := load(url, (size, size))) is not None:
        with asset:
            return ImageOps.pad(asset.convert('RGBA'), (size, size), Image.Resampling.LANCZOS)
    return None


def _motif(c, x, y, radius, band):
    draw = ImageDraw.Draw(c.image, 'RGBA')
    count = {1: 7, 2: 16, 3: 8, 4: 12, 5: 42}.get(band, 12)
    for factor in (.88, .91, .99):
        r = radius*factor
        draw.ellipse((x-r,y-r,x+r,y+r), outline=(206,221,255,62), width=3)
    for i in range(count):
        t = 2*math.pi*i/count
        points = [(x+radius*r*math.cos(t+a), y+radius*r*math.sin(t+a))
                  for a,r in [(0,.9),(-2/count,.62),(0,.15),(2/count,.62),(0,.9)]]
        draw.line(points, fill=(224,235,255,55), width=3)


def _row(c, y, people, load):
    team = people[0]
    color = _TEAM_COLOR.get(team.band_id, '#4564a1')
    stage = sheet(1440,928)
    wash(stage,(0,0,1440,928),['#17223b', mix(color,'#334166',.62), '#15172f'], vertical=True)
    _motif(stage,720,380,800,team.band_id)
    band_mark(stage,team.band,536,85,368,135,team.band_id)
    stage.draw.rectangle((0,747,1440,928),fill='#15172f')
    slot = min(510, 1380//len(people))
    panel = slot + 20
    for i,p in enumerate(people):
        color = _color(p)
        pane = sheet(panel,587)
        wash(pane,(0,0,panel,587),[mix(color,'#2b304a',.45),mix(color,'#9faaca',.59),'#2a304d'],vertical=True)
        if art := _art(p,False,_TEAM_SIZE.get(p.band_id,920),load):
            ax,ay = _CROWNS.get(p.id,(768,140))
            if p.id == 23:
                w = art.width
                mask = art.getchannel('A')
                ImageDraw.Draw(mask).polygon([(w*.60,0),(w,0),(w,w*.16),(w*.64,w*.16),(w*.60,w*.13)],fill=0)
                art = art.copy()
                art.putalpha(mask)
            q = art.width/1536
            pane.image.paste(art,(round(panel/2+6-ax*q), round(57-ay*q)),art)
        overlay = ImageDraw.Draw(pane.image, 'RGBA')
        for j in range(119):
            overlay.line((0,468+j,panel,468+j),fill=(15,19,46,round(170*j/118)))
        overlay.polygon([(0,55),(58,0),(148,0),(0,174)],fill=(255,255,255,18))
        pane.draw.rectangle((0,581,panel,587),fill=mix(color,'#f6f7ff',.18))
        mask = Image.new('L',(panel,587))
        ImageDraw.Draw(mask).polygon([(32,0),(panel,0),(panel-32,587),(0,587)],fill=255)
        x = (1440 - slot*len(people))//2 - 10 + slot*i
        stage.image.paste(pane.image,(x,170),mask)
        fit(stage,x+panel//2,805,p.name.split(' / ')[-1],slot-10,48,TEXT,True,'center')
        fit(stage,x+panel//2,872,f"{_field(p,'bandPart')}  #{p.id}",slot-8,40,mix(color,TEXT,.69),True,'center')
    c.image.paste(stage.image,(0,y))


def _entry(c,y,p,load):
    color = _color(p)
    wash(c,(0,y,1440,200),['#30365b','#202241',NIGHT])
    c.draw.polygon([(0,y),(265,y),(162,y+200),(0,y+200)],fill=mix(color,'#292b49',.62))
    if face := _art(p,True,158,load):
        mask = Image.new('L',(158,158))
        ImageDraw.Draw(mask).ellipse((0,0,157,157),fill=255)
        c.draw.ellipse((57,y+16,225,y+184),fill=color)
        c.image.paste(face,(62,y+21),mask)
    fit(c,280,y+100,p.name.split(' / ')[-1],350,57,TEXT,True)
    band_mark(c,p.band,700,y+100,220,110,p.band_id)
    fit(c,1141,y+100,_field(p,'bandPart'),235,50,mix(color,TEXT,.65),True,'center')
    fit(c,1400,y+100,f'#{p.id}',126,47,SOFT,False,'right')
    c.line(0,y,1440,LINE)


def _directory(view, load, footer):
    people = view.characters
    groups = []
    if view.layout == 'directory':
        for _,team in groupby(people, key=lambda p:p.band_id):
            team = tuple(team)
            groups.extend(team[i:i+5] for i in range(0,len(team),5))
    h = 128+(928*len(groups) if groups else 200*len(people))
    c = sheet(1440,h+len(footer)*62)
    wash(c,(0,0,1440,128),['#2b4570','#222947','#2c2847'])
    title = '角色候选' if view.title.startswith('角色候选') else '角色'
    c.text(55,64,title,62,TEXT,True)
    c.text(90+len(title)*62,69,f'{len(people)} 人',50,ICE)
    for i,group in enumerate(groups):
        _row(c,128+i*928,group,load)
    if not groups:
        for i,p in enumerate(people):
            _entry(c,128+i*200,p,load)
    return c


def _life(p):
    facts = [('昵称',_field(p,'nickname')),('学校',_field(p,'school'))]
    year = re.sub(r'^(初中|高中)([1-3])年级・([A-Z])班\(\2-\3\)$',r'\1 \2-\3',_field(p,'schoolClass')).replace('・',' ')
    if match := re.fullmatch(r'((?:高中|大学)\d+年级) (.+(?:系|学科))', year):
        facts += [('年级',match[1]),('院系',match[2])]
    else:
        facts.append(('班级',year))
    facts += [('兴趣',_field(p,'hobby').replace('收集喜欢的东西（','收集喜欢的东西\n（')),('喜欢的食物',_field(p,'favoriteFood')),('讨厌的食物',_field(p,'hatedFood'))]
    return [(label,lines(value,1004,52)) for label,value in facts if value]


# Only apply the approved phrase breaks if the original wording is still present.
_PAUSES = {
    1: ('你愿意，',),
    2: ('不过，', '努力，', '重蹈覆辙'),
    4: ('我们能不能',),
    5: ('发誓。', '的话，'),
    6: ('用歌就能',),
    7: ('从没觉得',),
    8: ('是吧？',),
    9: ('晚上好',),
    10: ('你愿意，', '人生'),
    11: ('其实，', '也是可以'),
    12: ('她的，',),
    14: ('我藤都子，', '兼顾，'),
    15: ('的事情，', '的心情'),
    16: ('什么，',),
    18: ('茉幌',),
    19: ('也是比小凪',),
    20: ('我呀，',),
    21: ('从今天起，', '我们就是'),
    22: ('高兴的点',),
    23: ('软弱的', '来说'),
    24: ('热烈的掌声',),
    25: ('我从来没', '家人，'),
}


def _quote(person):
    """Keep punctuation with the phrase, preferring a pause over a tight line."""
    result = []
    text = _field(person,'catchCopy')
    for pause in _PAUSES.get(person.id,()):
        text = text.replace(pause,pause+'\n',1)
    for line in text.splitlines():
        while font(56).getlength(line)>680:
            stop = max((i+1 for i,v in enumerate(line[:10]) if v in '，。！？、' and i>=3),default=0)
            if not stop:
                stop = min(10,math.ceil(len(line)/math.ceil(len(line)/10)))
                while stop < len(line) and line[stop] in '，。！？、」':
                    stop += 1
            if len(line)-stop<2:
                stop = len(line)//2
            result.append(line[:stop])
            line = line[stop:]
        result.append(line)
    return result


def _profile(p, load, footer):
    color = _color(p)
    name = p.name.split(' / ')[-1]
    alias = p.name.split(' / ')[0] if name != p.name else ''
    english = _field(p,'englishName').split(' / ')[-1]
    quote = _quote(p)
    stats = [('生日',f'{p.birthday[0]}月{p.birthday[1]}日' if p.birthday else ''),
             ('星座',_field(p,'constellation')), ('身高',_field(p,'height'))]
    stats = [(k,v) for k,v in stats if v]
    life = _life(p)
    bio = lines(_field(p,'description'),1284,51) if _field(p,'description') else ()
    hero = max(1097,655+86*len(quote))
    h = hero+153+(215 if stats else 0)+26+sum(50+78*len(v) for _,v in life)+(102+88*len(bio) if bio else 0)
    c = sheet(1440,h+62*len(footer))
    wash(c,(0,0,1440,hero),['#101629','#1a2039',mix(color,'#52496c',.46),mix(color,'#bdc9fc',.55)])
    _motif(c,1060,576,644,p.band_id)
    x,y,w = _SOLO.get(p.id, (242,-60,1710) if p.band_id==2 else (165,-8 if p.band_id==5 else -73,1780))
    if art := _art(p, False, w, load):
        art = art.crop((0,0,w,hero-y))
        c.image.paste(art,(x,y),art)
    overlay = ImageDraw.Draw(c.image, 'RGBA')
    for i in range(297):
        overlay.line((0,hero-297+i,1440,hero-297+i),fill=(20,24,48,round(225*i/296)))
    profile = Image.new('L',(832,1))
    profile.putdata([round(185*(1-(i/832)**3)) for i in range(832)])
    mask = profile.resize((832,hero))
    c.image.paste((19,24,50),(0,0,832,hero),mask)
    band_mark(c,p.band,87,139,301,155,p.band_id)
    size = (90 if len(name)>4 else 100) if alias else (112 if len(name)>4 else 130)
    name_width = min(480 if alias else 665, font(size,True).getlength(name))
    fit(c,78,358,name,name_width,size,TEXT,True)
    if alias:
        fit(c,106+name_width,376,alias,702-name_width,54,TEXT)
    fit(c,78,465,english,701,52,mix(color,TEXT,.65))
    top = hero-105-86*len(quote)
    if quote:
        c.draw.rectangle((78,top-25,187,top-20),fill=color)
    for i,v in enumerate(quote):
        fit(c,52 if v.startswith('「') else 78,top+43+i*86,v,665,56,TEXT)
    wash(c,(0,hero,1440,153),[mix(color,'#242844',.74),'#242844','#1e203b'])
    voice = re.sub(r'^CV[.．]?\s*','',_field(p,'voiceActor'))
    values = [v for v in (p.band,_field(p,'bandPart'),'CV  '+voice if voice else '') if v]
    x = 78
    size = 54
    while sum(font(size,True,v.isascii()).getlength(v)+49 for v in values)>1140 and size>26:
        size -= 1
    for i,v in enumerate(values):
        w = min(1080/len(values),font(size,True,v.isascii()).getlength(v)) if size==26 else font(size,True,v.isascii()).getlength(v)
        fit(c,x,hero+76,v,w,size,SOFT if i==1 else TEXT,True)
        x += w+49
    fit(c,1362,hero+76,f'#{p.id}',155,50,SOFT,False,'right')
    y = hero+153
    if stats:
        wash(c,(0,y,1440,215),['#252b4a','#20223e'])
        for i,(k,v) in enumerate(stats):
            w = 1324/len(stats)
            x = 58+w*(i+.5)
            if i:
                c.draw.line((x-w/2+16,y+47,x-w/2-16,y+168),fill='#555979',width=3)
            fit(c,x,y+65,k,w-32,44,SOFT,False,'center')
            fit(c,x,y+140,v,w-32,60,TEXT,True,'center')
        y += 215
    y += 16
    for i,(k,rows) in enumerate(life):
        if i:
            c.line(78,y,1362,LINE)
        c.text(78,y+63,k,45,SOFT)
        for v in rows:
            c.text(356,y+63,v,52,TEXT)
            y += 78
        y += 50
    if bio:
        y += 10
        wash(c,(0,y,1440,h-y),[mix(color,'#1d203a',.91),'#1b1d36'])
        c.draw.rectangle((78,y,188,y+4),fill=color)
        for i,v in enumerate(bio):
            c.text(78,y+86+88*i,v,51,'#e0e6f8')
    return c


def render_character(view, load):
    hints = view.visual_footer or ()
    hints += tuple(t for t in view.footer if '旧缓存' in t or '尚未保存' in t)
    footer = [line for t in hints for line in lines(t,1320,38)]
    c = (_profile(view.characters[0],load,footer) if view.layout=='character'
         else _directory(view,load,footer))
    for i,v in enumerate(footer):
        c.text(60,c.height-62*(len(footer)-i)+31,v,38,SOFT)
    return encode_image(c.image,close_input=True)
