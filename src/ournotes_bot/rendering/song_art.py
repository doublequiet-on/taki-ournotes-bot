"""Night palette and shared artwork for song sheets and the score rail."""
import math

from PIL import Image, ImageColor, ImageOps

from ..domain.attributes import ATTRIBUTE_NAMES
from .haneoka_theme import Canvas, font
from .night_assets import icon

NIGHT = '#1c1b32'
TEXT = '#fbfbff'
SOFT = '#bdcce8'
ICE = '#c4f3ff'
LINE = '#373951'
BANDS = {'MyGO!!!!!': 1, 'Ave Mujica': 2, '夢限大みゅーたいぷ': 3, '梦限大MewType': 3,
         'millsage': 4, '一家Dumb Rock!': 5}
DIFFICULTIES = ('EASY', 'NORMAL', 'HARD', 'EXPERT')
COLORS = {**ATTRIBUTE_NAMES, 99: '全属性'}


def chart_slots(song):
    """Missing or reordered charts keep the same four difficulty positions."""
    charts = {chart.difficulty: chart for chart in song.charts}
    return tuple((name, charts.get(name)) for name in DIFFICULTIES)


def mix(a, b, ratio):
    return tuple(round(i*(1-ratio) + j*ratio) for i, j in zip(ImageColor.getrgb(a), ImageColor.getrgb(b)))


def wash(c, box, colors, *, vertical=False):
    x, y, w, h = box
    strip = Image.new('RGB', (len(colors), 1))
    strip.putdata([ImageColor.getrgb(v) if isinstance(v, str) else v for v in colors])
    if vertical:
        strip = strip.transpose(Image.Transpose.ROTATE_270)
    c.image.paste(strip.resize((w, h), Image.Resampling.BILINEAR), (x, y))


def sheet(w, h):
    c = Canvas(w, h)
    c.draw.rectangle((0, 0, w, h), fill=NIGHT)
    return c


def fit(c, x, y, text, width, size, color=TEXT, bold=False, align='left'):
    text = str(text)
    if not text:
        return
    while size > 1:
        f = font(size, bold, text.isascii())
        w = f.getlength(text)
        if w <= width:
            break
        size = max(1,min(size-1, int(size * width / w)))
    c.text(x, y, text, size, color, bold, align)


def mark(c, name, x, y, w, h, *, fallback='', trim=True):
    art = icon(name, (w, h))
    if art is None:
        fit(c, x+w/2, y, fallback, w, min(48, h), bold=True, align='center')
        return
    if trim and (bounds := art.getbbox()):
        art = ImageOps.contain(art.crop(bounds), (w, h), Image.Resampling.LANCZOS)
    c.image.paste(art, (round(x+(w-art.width)/2), round(y-art.height/2)), art)


def band_mark(c, band, x, y, w, h, band_id=None):
    ident = band_id or BANDS.get(band)
    if band == 'CRYCHIC':
        name = 'song/marks/crychic-source.png'
    elif ident:
        name = f'character/assets/logo-{ident}.png'
    else:
        fit(c, x, y, band, w, min(64,h), bold=True)
        return
    mark(c, name, x, y, w, h, fallback=band)


def mission(c, key, cx, cy, size):
    fill = {'COMBO': '#87416b', 'JUST': '#30647e', 'LUCK': '#815942'}.get(key)
    if fill:
        r = size*.46
        c.draw.ellipse((cx-r,cy-r,cx+r,cy+r), fill=fill)
        mark(c, f'song/assets/gekisou-{key.lower()}.png', cx-size/2, cy, size, size, fallback=key[:1])


def attribute(c, color, x, cy, size):
    if color in COLORS:
        mark(c, f'song/assets/attr{color}.png', x, cy, size, size, fallback=COLORS[color])


def difficulty(c, name, x, cy, width, height):
    if name in DIFFICULTIES:
        mark(c, f'song/ratings/difficulty-{name.lower()}.png', x, cy, width, height, fallback=name)
    else:
        fit(c, x, cy, name, width, height)


def sleeve(c, cover, x, y, size):
    """Square jacket and a reflective disc drawn behind the spine."""
    cy = y+size//2
    r = size//2
    mid = x+round(size*.68)
    c.draw.ellipse((mid-r,cy-r,mid+r,cy+r), fill='#12172e', outline='#7788aa', width=3)
    for i in range(-90,91):
        t = math.radians(i)
        amount = max(.1, 1-abs(i+16)/20, .45-abs(i-33)/30)
        c.draw.line((mid,cy,mid+(r-8)*math.cos(t),cy+(r-8)*math.sin(t)),
                    fill=mix('#0a0e24','#90c3d2',amount),width=6)
    for delta in range(11, r//2, 6):
        a = r-delta
        c.draw.arc((mid-a,cy-a,mid+a,cy+a), -85,85,fill='#303a51',width=1)
    c.draw.rectangle((x-6,y-6,x+size+5,y+size+5),fill='#303953',outline='#a8bbd2',width=3)
    c.image.paste(ImageOps.fit(cover, (size,size), Image.Resampling.LANCZOS),(x,y))
    c.draw.rectangle((x,y,x+size//32,y+size-1), fill='#111628')
    c.draw.line((x+5,y,x+5,y+size-1), fill='#687894',width=4)


def bpm_label(bpms):
    speeds = [e['bpm'] for e in bpms]
    return '–'.join(f'{v:g}' for v in sorted({min(speeds), max(speeds)}))


def score_present(score):
    if not score or not score.get('notes'):
        return False
    bpms = score.get('events', {}).get('bpm')
    return (isinstance(bpms,(list,tuple)) and bool(bpms)
            and all(isinstance(row,dict) and type(row.get('bpm')) in (int,float)
                    and 0 < row['bpm'] < math.inf and type(row.get('t')) in (int,float)
                    and 0 <= row['t'] < math.inf for row in bpms)
            and bpms[0]['t']==0)
