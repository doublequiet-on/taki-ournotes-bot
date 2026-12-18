# L3
# Input: Localized guide text, commands and fixed game artwork names.
# Output: A single 1080-pixel-wide statechart in the query sheet palette.
# Pos: Rendering / Core. State, transition, label and icon drawing.
# Effects: Reads packaged fonts and optional verified night artwork. No network.
from contextlib import ExitStack, contextmanager
from functools import lru_cache
from math import cos, pi, sin

from PIL import Image, ImageDraw

from .haneoka_theme import Canvas, font
from .night_assets import icon
from .song_art import NIGHT, SOFT, TEXT, mix, wash

ICE, MINT, GOLD = '#a9ebff', '#9cebdc', '#ffda90'
TRACK, BORDER = '#9eb3d6', '#506186'
BAND, MID = 232, 116


@lru_cache(maxsize=1)
def _header():
    """The song list's two-tone masthead and partially exposed record."""
    c = Canvas(1080, BAND)
    wash(c, (0, 0, 1080, BAND), ('#44669d', '#2c416e', '#252d50', '#40355b'))
    for x, color in ((402, '#405985'), (453, '#324874')):
        c.draw.polygon((x, 0, x + 58, 0, x - 58, BAND, x - 116, BAND), color)
    cx, cy, radius = 825, 244, 324

    def disc(r):
        return cx - r, cy - r, cx + r, cy + r

    c.draw.ellipse(disc(radius + 6), '#1a2345', '#536187', 2)
    for i in range(720):
        angle = pi * i / 360
        shine = abs(cos(angle + .21)) ** 12
        c.draw.line((cx, cy, cx + radius * cos(angle), cy + radius * sin(angle)),
                    mix('#242b50', '#50638a', shine), 4)
    for r in range(105, radius, 10):
        c.draw.ellipse(disc(r), outline='#354265')
    c.draw.ellipse(disc(96), '#2c3961', '#4a5981', 3)
    wash(c, (0, BAND - 3, 1080, 3), ('#6887af', '#b6d2ec', '#4b587b', '#393b5b'))
    c.draw.polygon((0, 0, 192, 0, 76, BAND, 0, BAND), NIGHT)
    c.draw.line((192, 0, 76, BAND), BORDER, 3)
    return c.image


def _fit(parts, limit, size, gap):
    while size >= 44:
        widths = [font(size, True, part.isascii()).getlength(part) for part in parts]
        length = sum(widths) + gap * (len(parts) - 1)
        if length <= limit:
            return size, widths, length
        size = min(size - 1, round(size * limit / length))
    raise ValueError(f"Help label would be too small: {parts!r}")


@contextmanager
def _art_row(paths, size):
    """Keep a pair of pictures or fall back to the full pair of names."""
    with ExitStack() as stack:
        images = []
        for path in paths:
            image = icon(path, (size, size))
            if image is None:
                yield ()
                return
            images.append(stack.enter_context(image))
        yield images


class Statechart(Canvas):
    def __init__(self, height, guide):
        super().__init__(1080, height)
        self.label = guide.label
        self.image.paste(NIGHT, (0, 0, self.width, height))
        self.image.paste(_header(), (0, 0))
        self.draw.ellipse((34, 100, 66, 132), TEXT)
        self.edge(66, MID, 131, MID, color=TEXT)

    def final(self, x, y):
        self.draw.ellipse((x - 26, y - 26, x + 26, y + 26), NIGHT, TEXT, 4)
        self.draw.ellipse((x - 14, y - 14, x + 14, y + 14), TEXT)

    def state(self, x, y, w, h, label=''):
        self.draw.rounded_rectangle((x - w / 2, y - h / 2, x + w / 2, y + h / 2),
                                    24, '#272f4d', BORDER, 3)
        if label:
            self.word(x, y, label, 57, limit=w - 48)

    def edge(self, *points, color=TRACK):
        a, b, x, y = points[-4:]
        dx = (x > a) - (x < a)
        dy = (y > b) - (y < b)
        self.draw.line(points, color, 5, joint='curve')
        u, v = x - 21 * dx, y - 21 * dy
        self.draw.line((u - 14 * dy, v - 14 * dx, x, y, u + 14 * dy, v + 14 * dx),
                       color, 5, joint='curve')

    def inputs(self, count):
        xs = {2: (377, 822), 3: (304, 610, 893), 4: (265, 487, 708, 926)}[count]
        for a, b in zip(xs, xs[1:]):
            self.word((a + b) / 2, MID, '+', 66, SOFT)
        return xs

    def heading(self, title):
        self.word(221, MID, title, 72, align='left', limit=814)

    def word(self, x, y, value, size=52, color=TEXT, *, limit=980, align='center'):
        size, _, _ = _fit((value,), limit, size, 0)
        self.text(x, y, value, size, color, True, align)

    def command(self, y, example, *, size=83, center=540, limit=984, gap=28):
        parts = example.split(' ')
        size, widths, length = _fit(parts, limit, size, gap)
        x = center - length / 2
        for i, (part, width) in enumerate(zip(parts, widths)):
            self.draw.text((round(x), round(y + size * .36)), part, ICE if not i else TEXT,
                           font=font(size, True, part.isascii()), anchor='ls')
            x += width + gap

    def art(self, x, y, path, w, h):
        asset = icon(path, (w, h))
        if asset is None:
            return False
        with asset:
            self.image.paste(asset, (round(x - w / 2), round(y - h / 2)), asset)
        return True

    def band(self, x):
        if not self.art(x, MID, 'character/assets/logo-1.png', 236, 134):
            self.word(x, MID, 'MyGO!!!!!', 53, ICE, limit=224)

    def portraits(self, x, *indices):
        size = 124 if len(indices) == 2 else 156
        paths = (f'character/assets/face-{i}.png' for i in indices)
        with _art_row(paths, size) as portraits:
            if not portraits:
                names = {1: self.label('灯', 'Tomori', '燈'), 2: self.label('爱音', 'Anon', '愛音'),
                         5: self.label('立希', 'Taki', '立希')}
                for j, member in enumerate(indices):
                    self.word(x, MID + (2 * j + 1 - len(indices)) * 34, names[member], 57, limit=208)
                return
            with Image.new('L', (size, size)) as mask:
                ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), 255)
                for j, portrait in enumerate(portraits):
                    left = x + (2 * j + 1 - len(indices)) * 47 - size // 2
                    top = MID - size // 2
                    self.image.paste(portrait, (left, top), mask)
                    self.draw.ellipse((left, top, left + size - 1, top + size - 1), outline=SOFT, width=4)

    def boost_colors(self, x):
        with _art_row(('song/assets/attr1.png', 'song/assets/attr2.png'), 82) as pair:
            if not pair:
                self.word(x, MID, self.label('红或蓝', 'Red or blue', '赤か青'), 52, limit=232)
                return
            red, blue = pair
            self.image.paste(red, (x - 113, MID - 41), red)
            self.image.paste(blue, (x + 31, MID - 41), blue)
        self.word(x, MID, self.label('或', 'or', 'か'), 44, SOFT)

    def attribute(self, x, index):
        if not self.art(x, MID, f'song/assets/attr{index}.png', 118, 118):
            name, color = {
                1: (self.label('红', 'Red', '赤'), '#ffabb9'),
                3: (self.label('绿', 'Green', '緑'), MINT),
                4: (self.label('黄', 'Yellow', '黄'), GOLD),
            }[index]
            self.word(x, MID, name, 58, color, limit=206)

    def difficulty(self, x, y, name, size=196):
        if not self.art(x, y, f'song/ratings/difficulty-{name.lower()}.png', size, 73):
            self.word(x, y, 'HD' if name == 'HARD' else 'EX', 64, limit=size)
