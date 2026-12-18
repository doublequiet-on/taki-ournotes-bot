"""Shared single-sheet rendering for captured activity and recruitment queries."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import math
import re

from PIL import Image, ImageColor, ImageDraw, ImageOps

from ..domain.query_images import MAX_IMAGE_EDGE
from .haneoka_theme import font, prepare_assets
from .image_output import canvas_budget, encode_image
from .night_assets import icon

WHITE, PALE, BLUE, MINT = '#f9f9ff', '#c4d5ed', '#b3e2ff', '#86fff0'
LINE, BASE = '#38394f', '#19192f'
KINDS = {2: '成员卡', 3: '留影卡'}
RARITY = {2: 'R', 3: 'SR', 4: 'SSR', 20: 'BD', 10: 'EX'}
TYPES = {1: '红', 2: '蓝', 3: '绿', 4: '黄', 5: '紫'}
CATEGORY = {'stars': '星钻招募', 'ticket': '票券招募', 'ad': '广告招募',
            'pass': '通行证招募', 'bonus': 'T.G.W 特典', 'other': '其他'}


def stamp(value, offset=9):
    if value is None:
        return ''
    return datetime.fromtimestamp(value, timezone(timedelta(hours=offset))).strftime('%Y/%m/%d  %H:%M')


def dates(record, offset=9):
    period = getattr(record, 'notice', None) or record
    return stamp(period.start_at, offset), stamp(period.end_at, offset)


@lru_cache(maxsize=2048)
def width(text, size, bold=True):
    return font(round(size * 4), bold, text.isascii()).getlength(text) / 4


def wrap(text, space, size, bold=True):
    result = []
    for para in text.splitlines():
        line = ''
        tokens = re.findall(r'Happy Birthday|SP贴纸交换所招募券专用|(?:PickUp )?SSR(?:成员|留影)?必得券招募|'
                            r'SR及以上必得券招募|\d+-\d+ *招募|(?:Pick Up|道具)?招募|'
                            r'[a-zA-ZÀ-ÿ0-9#.!]+|[ァ-ヿー・]+|.', para)
        for token in tokens:
            for part in (token,) if width(token, size, bold) <= space else token:
                if line and width(line + part, size, bold) > space:
                    result.append(line.rstrip())
                    line = ''
                if line or not part.isspace():
                    line += part
        if line:
            result.append(line.rstrip())
    return result


def batches(items, n):
    for i in range(0, len(items), n):
        yield items[i:i + n]


class Sheet:
    """Measure at a 390-pixel reading width, then paint at full resolution."""
    def __init__(self):
        self.image = None
        self.requests = {}
        self.scale = 4

    def px(self, value):
        return round(value * self.scale)

    def point(self, x, y):
        return self.px(x), self.px(y)

    def rect(self, x, y, w, h, color):
        if self.image:
            self.draw.rectangle((*self.point(x, y), *self.point(x + w, y + h)), fill=color)

    def line(self, x, y, right, color=LINE, weight=.6):
        if self.image and right > x:
            self.draw.line([self.point(x, y), self.point(right, y)], color, max(1, self.px(weight)))

    def polygon(self, points, color, outline=None):
        if self.image:
            self.draw.polygon([self.point(*p) for p in points], color, outline,
                              width=max(1, self.px(.6)))

    def stripes(self, x, y, w, h):
        if self.image:
            draw = ImageDraw.Draw(self.image, 'RGBA')
            for d in range(0, int(w+h), 6):
                start = self.point(x+max(0, d-h), y+min(h, d))
                end = self.point(x+min(d, w), y+max(0, d-w))
                draw.line((start, end), (187, 201, 255, 16), max(1, self.px(.65)))

    def gradient(self, x, y, w, h, a, b, vertical=False):
        if not self.image:
            return
        bar = Image.new('RGB', (2, 1))
        bar.putdata([ImageColor.getrgb(a), ImageColor.getrgb(b)])
        if vertical:
            bar = bar.transpose(Image.Transpose.ROTATE_270)
        self.image.paste(bar.resize((max(1, self.px(w)), max(1, self.px(h))), Image.Resampling.BILINEAR),
                         self.point(x, y))

    def text(self, x, cy, value, size=12, color=WHITE, bold=True, align='l', space=None):
        if not value or not self.image:
            return
        value = str(value)
        pixels = max(1, self.px(size))
        face = font(pixels, bold, value.isascii())
        if space and face.getlength(value) > space * self.scale:
            pixels = max(1, int(pixels * self.scale * space / face.getlength(value)))
            face = font(pixels, bold, value.isascii())
        self.draw.text(self.point(x, cy), value, color, face, anchor=align + 'm')

    def picture(self, url, x, y, w, h, fallback='', *, cover=False, static=False):
        if not self.image:
            if url and not static:
                old = self.requests.get(url, (0, 0))
                self.requests[url] = (max(w, old[0]), max(h, old[1]))
            return
        size = max(1, self.px(w)), max(1, self.px(h))
        source = icon(url, size) if static else self.assets.get(url)
        if source is None:
            if fallback:
                self.rect(x, y, w, h, '#303451')
                self.text(x + w / 2, y + h / 2, fallback, min(11, h * .4), PALE, align='m', space=w - 2)
            return
        if static:
            content = source
        elif cover:
            content = ImageOps.fit(source, size, Image.Resampling.LANCZOS)
        else:
            content = ImageOps.contain(source, size, Image.Resampling.LANCZOS)
        origin = (self.px(x + w / 2) - content.width // 2, self.px(y + h / 2) - content.height // 2)
        self.image.paste(content, origin, content if 'A' in content.getbands() else None)

    def attr(self, value, x, cy, size):
        if value in TYPES:
            self.picture(f'event/assets/type{value}.png', x, cy - size / 2, size, size, TYPES[value], static=True)

    def card(self, face, x, y, w, h):
        self.rect(x, y, w, h, '#262f52')
        if self.image and not self.assets.get(face.image):
            self.text(x + w/2, y + h/2, '暂无图像', min(10.5, w*.18), PALE, align='m', space=w-4)
        self.picture(face.image, x + 1, y + 1, w - 2, h - 2, cover=True)
        kind = 'member' if face.kind == 2 else 'support'
        rarity = RARITY.get(face.rarity)
        if rarity in ('SR', 'SSR'):
            self.picture(f'event/assets/cards/{kind}-frame-{rarity}.png', x, y, w, h, static=True)
        elif rarity == 'R' or (kind == 'member' and rarity == 'BD'):
            self.picture(f'{kind}-list/media/frame-{rarity}.png', x, y, w, h, static=True)
        size = max(6.5, min(12, h * .255, w * .205))
        number = f'#{face.id}'
        bw = min(w - 3, width(number, size) + 5)
        self.rect(x + 1.5, y + h - size - 4.5, bw, size + 3, '#14162f')
        self.text(x + 3, y + h - size / 2 - 3, number, size, space=bw - 3)
        mark = min(23, w * (.215 if face.kind == 2 else .14), h * .3)
        self.attr(face.attribute, x + w * .04, y + min(4, h * .05) + mark / 2, mark)

    def difficulty(self, x, cy, value, colors):
        if not self.image:
            return
        w, h = self.point(28, 26)
        if min(w, h) < 2:
            return
        tile = Image.new('RGB', (2, 2))
        a, b = map(ImageColor.getrgb, colors)
        middle = tuple((p+q)//2 for p, q in zip(a, b))
        tile.putdata((a, middle, middle, b))
        tile = tile.resize((w, h), Image.Resampling.BILINEAR)
        mask = Image.new('L', (w, h))
        box = (0, 0, w-1, h-1)
        options = dict(radius=self.px(7), corners=(True, False, True, False))
        ImageDraw.Draw(mask).rounded_rectangle(box, fill=255, **options)
        ImageDraw.Draw(tile).rounded_rectangle(box, outline='#c1ddec', width=max(1, self.px(.6)), **options)
        self.image.paste(tile, self.point(x, cy-13), mask)
        self.text(x+14, cy, value, 15.4 if value != '未知' else 10.5, align='m')

    def title(self, y, label, hint='', *, left=18, size=16, height=40):
        cy = y + height / 2
        self.text(left, cy, label, size)
        right = 390 - left
        if hint:
            self.text(right, cy, hint, 12, PALE, align='r')
            right -= width(hint, 12) + 9
        self.line(left + width(label, size) + 9, cy, right, '#555771')
        return y + height

    def directory(self, heading, count, region='', *, date_label=''):
        left = 23 + width(heading, 18)
        x = left + width(count, 12) + 10
        space = max(60, 367 - width(region, 11) - x)
        lines = wrap(date_label, space, 11) if date_label else ()
        h = max(44, 16 + len(lines)*15)
        self.gradient(0, 0, 390, h, '#223565', '#302a4b')
        self.stripes(0, 0, 390, h)
        self.text(13, h/2, heading, 18)
        self.text(left, h/2, count, 12, PALE)
        for index, line in enumerate(lines):
            self.text(x, h/2 + (index - (len(lines)-1)/2)*15, line, 11, PALE, space=space)
        self.text(377, h/2, region, 11, PALE, align='r')
        self.line(0, h, 390, '#78abcd', 1)
        return h + 1


def render_sheet(view, load):
    if view.activity_sheet:
        from .activity_sheet import layout
        sheet = view.activity_sheet
    else:
        from .gacha_sheet import layout
        sheet = view.gacha_sheet
    canvas = Sheet()
    notes = list(sheet.missing)
    if sheet.stale:
        notes.append('当前使用旧缓存，开放状态可能已变化')
    lines = [line for note in notes for line in wrap(note, 364, 11)]
    extra = 22*len(lines)
    height = math.ceil(layout(canvas, view) + extra)
    native = 1560 if view.gacha_sheet and view.layout == 'detail' else 1440
    canvas.scale = min(native / 390, MAX_IMAGE_EDGE / height)
    requests = [(url, (max(1, canvas.px(w)), max(1, canvas.px(h)))) for url, (w, h) in canvas.requests.items()]
    with canvas_budget(canvas.px(390), canvas.px(height)):
        canvas.assets = {url: image for (url, _), image in prepare_assets(requests, load or (lambda *_: None)).items()}
        try:
            canvas.image = Image.new('RGB', (max(1, canvas.px(390)), canvas.px(height)), BASE)
            canvas.draw = ImageDraw.Draw(canvas.image)
            layout(canvas, view)
            for index, line in enumerate(lines):
                canvas.text(195, height - extra + 10 + 22*index, line, 11, PALE, align='m')
            return encode_image(canvas.image, close_input=True)
        finally:
            if canvas.image:
                canvas.image.close()
            for item in canvas.assets.values():
                if item:
                    item.close()
