# L3
# Input: Localized guide text, commands and fixed game artwork names.
# Output: A single 1080-pixel-wide statechart in the query sheet palette.
# Pos: Rendering / Core. State, transition, label and icon drawing.
# Effects: Reads packaged fonts and optional verified night artwork. No network.
from contextlib import ExitStack, contextmanager

from PIL import Image, ImageDraw

from .haneoka_theme import Canvas, font
from .night_assets import icon
from .song_art import NIGHT, SOFT, TEXT

ICE, MINT, GOLD = '#a9ebff', '#9cebdc', '#ffda90'
TRACK, BORDER = '#9eb3d6', '#506186'
BAND, MID = 232, 116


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
        self.draw.rounded_rectangle((100, 16, 1054, BAND - 1), 26, '#30375a', BORDER, 3)
        self.draw.ellipse((34, 100, 66, 132), TEXT)
        self.edge(66, MID, 98, MID, color=TEXT)

    def add_options(self, guide):
        """Extend the input state above the artwork without moving the transitions."""
        rows = guide.options
        if not rows:
            return
        step = min(68, (1600 - self.height - 100) // len(rows))
        extra = 100 + step * len(rows)
        self.height += extra
        with self.image as body:
            self.image = Image.new('RGB', (self.width, self.height), NIGHT)
            self.image.paste(body, (0, extra))
        self.draw = ImageDraw.Draw(self.image)
        self.draw.rounded_rectangle((100, 16, 1054, extra + 42), 26, '#30375a', BORDER, 3,
                                    corners=(True, True, False, False))
        self.draw.rectangle((103, extra, 1051, extra + 43), '#30375a')
        self.word(578, 66, guide.rule, 52, ICE, limit=896)
        self.draw.rectangle((103, 112, 1051, extra + 22), '#222741')
        for i, (label, values) in enumerate(rows):
            y = 117 + step * i + step // 2
            self.word(128, y, label, 48, SOFT, align='left', limit=224)
            self.word(386, y, values, 50, align='left', limit=642)
        self.draw.line((364, 128, 364, extra + 6), BORDER, 3)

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
