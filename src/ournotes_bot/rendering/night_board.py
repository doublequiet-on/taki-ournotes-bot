# L3
# Input: Captured board labels, positions, scores and native artwork.
# Output: Whole, upright night-blue Pillow sheet for both ranking families.
# Pos: Rendering / Arena and activity ranking primitives.
# Effects: Local rasterization only.
from datetime import datetime
from math import sqrt

from PIL import Image, ImageColor, ImageDraw, ImageFilter

from ..domain.query_images import MAX_IMAGE_EDGE
from ..domain.regions import REGIONS
from .haneoka_theme import Canvas, font, lines
from .image_output import encode_image
from .night_assets import icon

INK, MUTED, DIM = '#fafbff', '#cfdbf2', '#adbfdd'
BASE, ROW, RAIL, LINE = '#1c1b32', '#20223c', '#252e4c', '#353954'
CYAN, UP, DOWN = '#97f5f4', '#91e9d7', '#ffadb6'
PALETTE = ('#ffd681', '#ff91b5', '#bdadff', '#80caff', '#76e3d2', '#ffab83',
           '#dda5e9', '#b4c5ff', '#d2e9a1', '#eceafa')
MEDALS = ('ImageRanking1st', 'ImageRanking2ng', 'ImageRanking3rd')
WIDTH = 1200


def tones(positions):
    fixed = dict(zip((1, 2, 3, 10, 50, 100, 200, 500, 1000), PALETTE))
    chosen = {p: fixed[p] for p in positions if p in fixed}
    free = (color for color in PALETTE if color not in chosen.values())
    for p in positions:
        if p not in chosen:
            chosen[p] = next(free, MUTED)
    return chosen


def stamp(ms, region, pattern='%m/%d %H:%M'):
    if ms is None:
        return '未获取'
    moment = datetime.fromtimestamp(ms / 1000, REGIONS[region].tz)
    return moment.strftime(pattern)


def number(n, missing=''):
    return missing if n is None else f'{n:,}'


def measure(text, size, bold=False):
    return font(size, bold, text.isascii()).getlength(text)


def wrap(text, width, size, bold=False):
    return lines(text, width - 3, size, bold) if text else ()


def _gradient(size, first, last):
    stops = Image.new('RGB', (1, 2))
    stops.putdata([ImageColor.getrgb(first), ImageColor.getrgb(last)])
    return stops.resize(size, Image.Resampling.BILINEAR)


class Sheet:
    """Coordinates are logical pixels. Allocate just one scaled RGB sheet, even for four Top100s."""
    def __init__(self, height, *, width=WIDTH, scale=1):
        self.scale = min(scale, MAX_IMAGE_EDGE / height, sqrt(38_000_000 / (width * height)))
        self.width = width
        self.canvas = Canvas(self.px(width), self.px(height))
        self.image = self.canvas.image
        self.draw = self.canvas.draw
        self.image.paste(BASE, (0, 0, self.image.width, self.image.height))
        surface = _gradient((self.image.width, min(self.px(940), self.image.height)), '#252f52', BASE)
        self.image.paste(surface, (0, 0))
        surface.close()

    def px(self, n):
        return round(n * self.scale)

    def xy(self, *values):
        return tuple(map(self.px, values))

    def rect(self, x, y, end, bottom, color, outline=None):
        self.draw.rectangle(self.xy(x, y, end, bottom), color, outline, max(1, self.px(2)))

    def gradient(self, x, y, end, bottom, first, last):
        surface = _gradient(self.xy(end - x, bottom - y), first, last)
        self.image.paste(surface, self.xy(x, y))
        surface.close()

    def line(self, x, y, end, color=LINE, weight=1):
        self.draw.line(self.xy(x, y, end, y), color, max(1, self.px(weight)))

    def text(self, x, y, text, size=36, color=INK, bold=False, align='left', width=None):
        if text is None or text == '':
            return
        text = str(text)
        pixels = self.px(size)
        if width:
            limit = self.px(width)
            length = measure(text, pixels, bold)
            if length > limit:
                pixels = max(1, int(pixels * limit / length))
        self.canvas.text(*self.xy(x, y), text, pixels, color, bold, align)

    def paragraph(self, x, y, pieces, size, step, color=INK, bold=False, align='left', width=None):
        for i, piece in enumerate(pieces):
            self.text(x, y + (i - (len(pieces) - 1) / 2) * step, piece, size, color, bold, align, width)

    def delta(self, x, y, value, size=39, width=180):
        if value is not None:
            prefix = '+' if value > 0 else '-' if value < 0 else ''
            self.text(x, y, prefix + number(abs(value)), size,
                      UP if value > 0 else DOWN if value < 0 else MUTED, True, 'right', width)

    def paste(self, image, x, y, w, h, *, radius=0, contain=True):
        if image is not None:
            self.canvas.paste(image, *self.xy(x, y, w, h), contain, self.px(radius))

    def mark(self, name, cx, cy, w, h, tint=None):
        sprite = icon(name, self.xy(w, h))
        if sprite is None:
            return False
        if tint:
            tinted = Image.new('RGBA', sprite.size, tint)
            alpha = sprite.getchannel('A')
            if 'wordmarks' in name:
                alpha = alpha.point(lambda a: min(255, a*1.60))
            else:
                alpha = alpha.point(lambda a: min(255, 331.5*(a/255)**1.74))
            tinted.putalpha(alpha)
            sprite = tinted
        self.image.paste(sprite, self.xy(cx-w/2, cy-h/2), sprite)
        return True

    def place(self, cx, cy, p, rank, color, *, width=140, size=40, medal=78, inline=False):
        podium = rank in (1, 2, 3)
        if podium:
            name = MEDALS[rank-1]
            if p != rank and not inline:
                medal = round(medal * .82)
                size = round(size * .8)
            center = cy if p == rank or inline else cy-size/2
            if not self.mark('arena-rank/assets/' + name + '.png', cx, center, medal, medal):
                self.text(cx, center, f'第{rank}名', size, color, True, 'center', width)
            if p == rank:
                return
            if inline:
                self.text(cx-medal/2-26, cy, f'T{p}', size, color, True, 'right', width)
                return
            cy += medal / 2
        tied = not podium and rank is not None and rank != p
        self.text(cx, cy - (size*.42 if tied else 0), f'T{p}', size, color, True, 'center', width)
        if tied:
            self.text(cx, cy+size*.64, f'并列 {rank}', int(size*.8), color, False, 'center', width)

    def heading(self, y, title, right='', unit='', *, size=45, inset=52):
        x = inset
        self.text(x, y, title, size, bold=True)
        x += measure(title, size, True) + 25
        if unit:
            self.text(x, y, unit, 36, DIM)
            x += measure(unit, 36) + 26
        end = self.width - inset
        if right:
            self.text(end, y, right, 35, MUTED, align='right', width=max(1, end-x))
            end -= measure(right, 35) + 24
        if end > x:
            self.line(x, y, end, '#464963', 2)

    def rig(self, shift=0):
        """A local light truss, three banks of spots and fading beams behind the title."""
        size = self.xy(self.width, 230)
        overlay = Image.new('RGBA', size)
        pen = ImageDraw.Draw(overlay)
        for x in range(140+shift, self.width, 50):
            pen.line(self.xy(x, 10, x+25, 27, x+50, 10), '#9fbce924', self.px(2))
        for y in (10, 27, 31):
            pen.line(self.xy(145+shift, y, self.width, y), '#9fbce924', self.px(2))
        beam = Image.new('RGBA', size)
        spot = Image.new('RGBA', size)
        lights = ImageDraw.Draw(spot)
        shafts = ImageDraw.Draw(beam)
        p = self.px
        for left, alpha, tilt in ((352, 115, -80), (525, 246, -50), (698, 116, 62)):
            for i in range(3):
                x, y = left + i*45 + shift, 42
                pen.polygon(self.xy(x-10,y-23,x+10,y-23,x+14,y-4,x+10,y+1,x-10,y+1,x-14,y-4), '#121a32ac')
                t = x + tilt
                shafts.polygon(self.xy(x-12,y,x+12,y,t+90,230,t-90,230), (123,175,251,alpha//5))
                shafts.polygon(self.xy(x-4,y,x+4,y,t+28,230,t-28,230), (142,195,255,alpha//4))
                lights.ellipse(self.xy(x-42,y-22,x+42,y+22), (140,206,255,alpha))
                pen.ellipse(self.xy(x-70,y-2,x+70,y+2), (176,211,255,alpha//2))
                pen.ellipse(self.xy(x-10,y-4,x+10,y+4), (239,253,255,alpha))
        overlay = Image.alpha_composite(beam.filter(ImageFilter.GaussianBlur(p(4))), overlay)
        glow = spot.filter(ImageFilter.GaussianBlur(p(15)))
        glow = Image.merge('RGBA', (*Image.new('RGB', size, '#a3d4ff').split(), glow.getchannel('A').point(lambda a:a*.74)))
        overlay = Image.alpha_composite(overlay, glow)
        alpha = overlay.getchannel('A')
        from PIL import ImageChops
        fade = Image.new('L', (1, 8))
        fade.putdata([180,255,245,170,95,36,7,0])
        self.image.paste(overlay, (0, 0), ImageChops.multiply(alpha, fade.resize(size)))

    def encode(self):
        return encode_image(self.image, close_input=True)
