# L3
# Input: A guide's localized labels, literal commands and built-in game artwork names.
# Output: Phone-size command diagrams drawn on the same canvas as query results.
# Pos: Rendering / Core. UML states, transitions and symbols for help.
# Effects: Reads packaged fonts and optional verified night artwork. No network.
from .haneoka_theme import Canvas, font
from .night_assets import icon

WHITE, MUTED = '#fafbff', '#c7d6f0'
BLUE, MINT, CORAL, GOLD, VIOLET = '#85d6ff', '#73ecd2', '#ff988f', '#ffce81', '#c9b0ff'
TRACK, BASE = '#a5bcdf', '#181c30'


def width(value, size, bold=True):
    return font(size, bold, value.isascii()).getlength(value)


def _size(parts, maximum, size, gap=0, bold=True):
    # Commands must stay intact, including spaces inside examples such as /2 HD 5.
    while size >= 40:
        total = sum(width(part, size, bold) for part in parts) + gap * (len(parts) - 1)
        if total <= maximum:
            return size, total
        size = min(size - 1, round(size * maximum / total))
    raise ValueError(f"Help label would be too small: {parts!r}")


class Statechart(Canvas):
    def __init__(self, height):
        super().__init__(1080, height)
        self.draw.rectangle((0, 0, self.width, height), fill=BASE)
        self.draw.ellipse((522, 29, 558, 65), WHITE)
        self.edge(540, 65, 540, 128)

    def final(self, x, y):
        self.draw.ellipse((x - 29, y - 29, x + 29, y + 29), BASE, WHITE, 4)
        self.draw.ellipse((x - 17, y - 17, x + 17, y + 17), WHITE)

    def state(self, x, y, w, h, label='', *, result=False):
        colors = ('#193641', MINT) if result else ('#242e49', TRACK)
        self.draw.rounded_rectangle((x - w / 2, y - h / 2, x + w / 2, y + h / 2), 31, *colors, 4)
        if label:
            self.word(x, y, label, 51, limit=w - 30)

    def choice(self, x, y):
        r = 35
        self.draw.polygon(((x - r, y), (x, y - r), (x + r, y), (x, y + r)), '#383449', GOLD, 5)

    def edge(self, *points):
        """Last segment determines the arrowhead, including return transitions."""
        a, b, x, y = points[-4:]
        dx = (x > a) - (x < a)
        dy = (y > b) - (y < b)
        self.line((*points[:-2], x - 6 * dx, y - 6 * dy), TRACK, 5)
        u, v = x - 23 * dx, y - 23 * dy
        self.draw.polygon(((x, y), (u + 13 * dy, v - 13 * dx), (u - 13 * dy, v + 13 * dx)), TRACK)

    def inputs(self, title, count):
        """Show terms that can be entered together inside a single state."""
        self.state(540, 274, 878, 292)
        self.word(540, 182, title, 47, limit=830)
        self.line((103, 232, 977, 232), '#52678a')
        xs = {2: (326, 754), 3: (257, 540, 823), 4: (222, 434, 646, 858)}[count]
        for a, b in zip(xs, xs[1:]):
            x = (a + b) / 2
            self.line((x - 15, 327, x + 15, 327), TRACK, 6)
            self.line((x, 312, x, 342), TRACK, 6)
        return xs

    def word(self, x, y, value, size=48, color=WHITE, *, limit=980, bold=True, align='center'):
        size, _ = _size((value,), limit, size, bold=bold)
        self.text(x, y, value, size, color, bold, align)

    def command(self, y, example, colors=(), *, size=61, center=540, limit=986, gap=23):
        parts = example.split(' ')
        size, length = _size(parts, limit, size, gap)
        x = center - length / 2
        for i, part in enumerate(parts):
            color = WHITE if i == 0 else colors[i - 1] if i <= len(colors) else BLUE
            self.text(x, y, part, size, color, True)
            x += width(part, size) + gap

    def line(self, coords, color, weight=3):
        self.draw.line(coords, color, width=weight, joint='curve')

    def art(self, x, y, path, w, h):
        asset = icon(path, (w, h))
        if asset is None:
            return False
        with asset:
            self.image.paste(asset, (round(x - w / 2), round(y - h / 2)), asset)
        return True

    def band(self, x, y):
        if not self.art(x, y, 'character/assets/logo-1.png', 248, 139):
            self.word(x, y, 'MyGO!!!!!', 62, BLUE, limit=240)

    def face(self, x, y, index, size=135):
        if not self.art(x, y, f'character/assets/face-{index}.png', size, size):
            name = ('灯', '爱音', '乐奈', '爽世', '立希')[index - 1]
            self.word(x, y, name, 52, BLUE if index == 1 else WHITE, limit=max(92, size))

    def attribute(self, x, y, index, size=124):
        if not self.art(x, y, f'song/assets/attr{index}.png', size, size):
            color = ('#d53662', '#2987ca', '#1bb98d', '#eca31e', '#a663db')[index - 1]
            r = size * .46
            self.draw.ellipse((x - r, y - r, x + r, y + r), color, WHITE, 6)

    def difficulty(self, x, y, name, size=195):
        if not self.art(x, y, f'song/ratings/difficulty-{name.lower()}.png', size, 70):
            self.word(x, y, name, 52, GOLD if name == 'HARD' else CORAL, limit=size)

    def timer(self, x, y, label):
        r = 62
        box = (x - r, y - r, x + r, y + r)
        self.draw.ellipse(box, outline='#485675', width=8)
        self.draw.arc(box, -90, 166, MINT, width=9)
        self.line((x - 15, y - r - 16, x + 15, y - r - 16), MINT, 8)
        self.word(x, y, label, 49, MINT, limit=105)

    def calendar(self, x, y, label):
        self.draw.rounded_rectangle((x - 94, y - 58, x + 94, y + 63), 15, outline=BLUE, width=6)
        self.line((x - 94, y - 26, x + 94, y - 26), BLUE, 6)
        for dx in (-50, 50):
            self.line((x + dx, y - 71, x + dx, y - 42), BLUE, 9)
        self.word(x, y + 16, label, 51, limit=172)
