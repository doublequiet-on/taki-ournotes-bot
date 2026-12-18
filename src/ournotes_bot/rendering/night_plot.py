# L3
# Input: Captured series with explicit time windows and break markers.
# Output: Labeled AP or event-score plots. Missing samples never become zeros.
# Pos: Rendering / Arena and event rankings.
# Effects: Draws onto the caller's night-blue sheet.
from PIL import Image, ImageDraw

from .night_board import BASE, DIM, LINE, MUTED, stamp, wrap

DAY = 86_400_000


def _ticks(values, minimum):
    lo, hi = min(values), max(values)
    step = minimum
    while step*5 < hi-lo:
        if step*10 >= hi-lo:
            step *= 2
            break
        if step*25 >= hi-lo:
            step *= 5
            break
        step *= 10
    low = ((lo - 2*step if lo == hi else lo)//step)*step
    high = ((hi + 2*step if lo == hi else hi)+step-1)//step*step
    return max(0, low), high, step


def _labels(items, top, bottom):
    # Reserve each complete label, including any additional nickname lines.
    heights = [len(tag)*50+12 for _, _, tag, _ in items]
    cursor = top
    remaining = sum(heights)
    for (py, px, tag, color), h in zip(items, heights):
        pos = min(bottom-remaining, max(cursor, py-h/2))
        yield px, py, pos+h/2, tag, color
        cursor = pos+h
        remaining -= h


class Chart:
    def __init__(self, plot, colors, *, event=False, single=False, race=False, instant=False, note=''):
        self.plot = plot
        self.colors = colors
        self.event, self.single, self.instant = event, single, instant
        self.title = plot.title.split(' · ')[0]
        self.caption = note or ('暂无历史' if not instant and not any(len(s.points)>1 for s in plot.lines) else '')
        self.tags = [wrap(s.label, 335 if race else 215, 39, True) for s in plot.lines]
        self.labels = not single or event
        self.label_width = 200 if not race else 330
        if not race and all(len(line.label) <= 5 for line in plot.lines):
            self.label_width = 134
        self.values = [p[1] for s in plot.lines for p in s.points]
        self.scale = 10_000 if event and max(self.values, default=0) >= 100_000 else 1
        count = len(plot.lines)
        required = sum(50*len(tag)+12 for tag in self.tags)
        if instant:
            required = max(sum(50*len(t)+12 for t in self.tags[i::2]) for i in (0,1))
        height = (500 if event else 840 if count > 5 else 640 if count > 1 else 490)
        if race:
            height = 560 if instant else 915
        self.depth = max(height, required + 12)
        self.height = self.depth + (180 if instant else 314) if self.values else 152

    def draw(self, c, y):
        unit = ('万分' if self.scale > 1 else '分') if self.event else '' if 'AP' in self.title else 'AP'
        c.heading(y+79, self.title, self.caption, unit, size=37 if self.event else 45)
        if not self.values:
            return
        top = y + 163
        bottom = top + self.depth
        left = 148 if self.event else 173
        right = 1140 - (self.label_width+62 if self.labels else 64)
        center = 635
        if self.instant:
            right = 1140
        low, high, step = _ticks(self.values, 5 if not self.event else 1)
        first, last = self.plot.start_ms, self.plot.end_ms
        if first is None:
            first = min(t for s in self.plot.lines for t, _, _ in s.points)
        if last is None:
            last = max(t for s in self.plot.lines for t, _, _ in s.points)

        def coord(t, value):
            px = center if self.instant else right if last <= first else left+(right-left)*(t-first)/(last-first)
            return px, bottom - self.depth*(value-low)/(high-low)

        c.rect(left, top, right, bottom, '#1e1e37')
        for v in range(low, high+1, step):
            py = coord(first, v)[1]
            c.line(left, py, right, LINE, 2)
            label = f'{v:,}' if self.scale == 1 else f'{v//self.scale:,}.{v%self.scale:04d}'.rstrip('0').rstrip('.')
            c.text(left-17, py, label, 31 if self.event else 35, MUTED, align='right', width=left-34)

        if self.instant:
            c.draw.line(c.xy(center, top, center, bottom), '#555776', c.px(2))
        else:
            span = last - first
            steps = 4 if span >= 3_600_000 else 3 if span >= 4*60_000 else 1
            dates = span > DAY and not self.event
            for tick in range(steps+1) if span > 0 else (0,):
                t = first + span*tick//steps
                px = coord(t, low)[0]
                c.draw.line(c.xy(px, top, px, bottom), '#2c2e45', c.px(2))
                if self.plot.elapsed:
                    text = f'{t/DAY:g} 天'
                else:
                    text = stamp(t, self.plot.region, '%m/%d' if dates else '%H:%M:%S' if span < 120000 else '%H:%M')
                w = min(172, (right-left)/steps-5)
                c.text(px, bottom+53, text, 31 if self.event else 35, MUTED, align='center', width=w)
                if not dates and not self.plot.elapsed and (span > DAY or tick in (0, steps)):
                    c.text(px, bottom+104, stamp(t, self.plot.region, '%m/%d'), 32, DIM, align='center', width=w)

        groups = {1: [], -1: []}
        for i, series in sorted(enumerate(self.plot.lines), key=lambda pair: pair[1].highlight):
            color = self.colors[i]
            segments = []
            for t, value, broken in series.points:
                if not first <= t <= last:
                    continue
                if not segments or broken:
                    segments.append([])
                segments[-1].append(coord(t, value))
            dense = not self.event and not self.instant and len(series.points) * 18 > right - left
            for points in segments:
                xy = [c.xy(*p) for p in points]
                if len(points) > 1:
                    if self.single and not self.event and points[-1][0] - points[0][0] >= 15:
                        _fill(c, points, top, bottom, color)
                    if series.highlight:
                        c.draw.line(xy, BASE, c.px(16), joint='curve')
                    c.draw.line(xy, color, c.px(10 if series.highlight else 6 if not self.event else 5), joint='curve')
                if not self.event:
                    for previous, (x, py), following in zip(points, points[1:], points[2:]):
                        if x - previous[0] >= 30 and following[0] - x >= 30:
                            c.draw.ellipse(c.xy(x-6, py-6, x+6, py+6), color, BASE, c.px(2))
                for x, py in {points[0], points[-1]}:
                    radius = 4 if dense else 7 if self.event else 9
                    c.draw.ellipse(c.xy(x-radius, py-radius, x+radius, py+radius), color,
                                   None if dense else BASE, c.px(2))
            if segments and self.labels:
                px, py = segments[-1][-1]
                groups[-1 if self.instant and i%2 else 1].append((py, px, self.tags[i], color))
        for side, items in groups.items():
            for px, py, ty, tag, color in _labels(sorted(items, key=lambda p: p[0]), top, bottom):
                tx = center+side*116 if self.instant else right+66
                c.draw.line([c.xy(px+side*9, py), c.xy(tx-side*53, py), c.xy(tx-side*22, ty),
                             c.xy(tx-side*8, ty)], color, c.px(3), joint='curve')
                c.paragraph(tx, ty, tag, 39, 50, color, True, 'right' if side < 0 else 'left',
                            width=self.label_width)


def _fill(c, points, top, bottom, color):
    x0 = points[0][0]
    width = c.px(points[-1][0]-x0)
    if width <= 0:
        return
    size = width, c.px(bottom-top)
    shade = Image.new('L', size)
    xy = [c.xy(x-x0,y-top) for x,y in points]
    ImageDraw.Draw(shade).polygon(xy+[(width, size[1]), (0, size[1])], 32)
    x, y = c.xy(x0, top)
    c.image.paste(color, (x, y, x+width, y+size[1]), shade)
    shade.close()
