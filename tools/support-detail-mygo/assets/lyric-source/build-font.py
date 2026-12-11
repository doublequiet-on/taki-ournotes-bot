"""Compile editable 24-unit pen paths and the approved stat glyphs to TrueType."""
from argparse import ArgumentParser
from copy import deepcopy
from math import atan2, cos, dist, hypot, pi, sin
from pathlib import Path
import re

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.basePen import BasePen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.pens.transformPen import TransformPen
from fontTools.svgLib.path import parse_path
from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
PAPER = HERE.parent
BASE_SOURCES = (
    "han.txt", "han-72.txt", "han-more.txt", "han-inventory.txt",
    "kana.txt", "kana-more.txt", "katakana.txt", "latin.txt", "punctuation.txt",
)
VERSION = "1.06"
# Preserve the timestamps of the original approved font builds for reproducible output.
STYLES = (("Regular", 400, 1.0, 3878027281), ("Medium", 550, 1.19, 3878027282))


class PenPaths(BasePen):
    def __init__(self):
        super().__init__(None)
        self.paths = []

    def _moveTo(self, point):
        self.paths.append([point])

    def _lineTo(self, end):
        self.paths[-1].append(end)

    def _qCurveToOne(self, control, end):
        self.sample(control, end)

    def _curveToOne(self, first, second, end):
        self.sample(first, second, end)

    def sample(self, *controls):
        path = self.paths[-1]
        points = (path[-1], *controls)
        for step in range(1, 15):
            fraction = step / 14
            curve = points
            while len(curve) > 1:
                curve = tuple(
                    (a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction)
                    for a, b in zip(curve, curve[1:])
                )
            path.append(curve[0])


def pen_stroke(path, width):
    # Split long straight segments so a stroke has a belly even without curves.
    points = [path[0]]
    for a, b in zip(path, path[1:]):
        length = dist(a, b)
        if length < .0001:
            continue
        steps = max(1, round(length / 1.5))
        points.extend((a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
                      for i in range(1, steps + 1))
    lengths = [dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    turn = [atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(points, points[1:])]
    left, right = [], []
    traveled = 0
    for i, (x, y) in enumerate(points):
        before, after = turn[max(0, i - 1)], turn[min(i, len(turn) - 1)]
        nx, ny = -sin(before) - sin(after), cos(before) + cos(after)
        norm = hypot(nx, ny) or 1
        traveled += lengths[i - 1] if i else 0
        radius = width * (.38 + .15 * sin(pi * traveled / total))
        reach = min(1.42, 2 / norm) * radius
        dx, dy = nx / norm * reach, ny / norm * reach
        left.append((x + dx, y + dy))
        right.append((x - dx, y - dy))

    def cap(point, angle):
        return [(point[0] + width * .38 * cos(angle - pi * i / 6),
                 point[1] + width * .38 * sin(angle - pi * i / 6)) for i in range(1, 6)]

    return left + cap(points[-1], turn[-1] + pi / 2) + right[::-1] + cap(points[0], turn[0] - pi / 2)


def draw(path_data, width, references):
    paths = PenPaths()
    filled = path_data.startswith("fill ")
    parse_recipe(path_data.removeprefix("fill "), paths, references)
    pen = TTGlyphPen(None)
    for path in paths.paths:
        if len(path) < 2:
            continue
        outline = pen_stroke(path, width) if not filled else path
        if filled and outline[0] == outline[-1]:
            outline = outline[:-1]
        coordinates = [(round(x * 40), round((21 - y) * 40)) for x, y in outline]
        pen.moveTo(coordinates[0])
        for point in coordinates[1:]:
            pen.lineTo(point)
        pen.closePath()
    glyph = pen.glyph()
    if glyph.numberOfContours > 1:
        glyph.flags[0] |= 0x40  # OVERLAP_SIMPLE, for pen crossings.
    return glyph


def parse_recipe(recipe, pen, references, chain=()):
    tokens = re.split(r"(@[^\s]+)", recipe)
    for token in tokens:
        if not token.strip():
            continue
        if not token.startswith("@"):
            parse_path(token, pen)
            continue
        name, _, box = token[1:].partition(":")
        if name in chain:
            raise ValueError(f"Circular recipe: {chain + (name,)}")
        target = pen
        if box:
            x, y, width, height = map(float, box.split(","))
            target = TransformPen(pen, (width / 24, 0, 0, height / 24, x, y))
        parse_recipe(references[name][1], target, references, chain + (name,))


def read_sources(names):
    sources = {}
    for name in names:
        for line in (HERE / name).read_text(encoding="utf-8-sig").splitlines():
            if not line or line.startswith("//"):
                continue
            label, _, path = line.partition(" | ")
            char, *advance = label.split()
            assert len(char) == 1 and char not in sources and path, line
            sources[char] = (float(advance[0]) if advance else 24, path.strip())
    return sources


def add_glyphs(sources, references, cmap, glyphs, metrics, pressure, *, detail=False):
    for char, (advance, data) in sources.items():
        if ord(char) in cmap:
            raise ValueError(f"Duplicate character mapping: {char!r}")
        name = f"uni{ord(char):04X}"
        width = 1.46 if detail or (not char.isascii() and char != "ā") else 1.58
        glyph = draw(data, width * pressure, references)
        glyph.recalcBounds(glyphs)
        advance_units = round(advance * 40)
        if not (0 <= glyph.xMin < glyph.xMax <= advance_units and -180 <= glyph.yMin < glyph.yMax <= 850):
            raise ValueError(f"Out-of-bounds glyph: {char!r}")
        cmap[ord(char)] = name
        glyphs[name] = glyph
        metrics[name] = (advance_units, glyph.xMin)


def build(style, weight, pressure, timestamp, output):
    with TTFont(PAPER / f"mygo-stat-{style.lower()}.ttf") as original:
        cmap = original.getBestCmap().copy()
        glyphs = {name: deepcopy(original["glyf"][name]) for name in original.getGlyphOrder()}
        metrics = original["hmtx"].metrics.copy()

    cmap[32] = cmap[160] = "space"
    glyphs["space"] = TTGlyphPen(None).glyph()
    metrics["space"] = (220, 0)

    base = read_sources(BASE_SOURCES)
    references = read_sources(("stat-strokes.txt", "components.txt", "components-more.txt"))
    references.update(base)
    add_glyphs(base, references, cmap, glyphs, metrics, pressure)

    family = "MyGO Lyric Notebook"
    font = FontBuilder(960, isTTF=True)
    font.setupHead(unitsPerEm=960, fontRevision=float(VERSION), created=timestamp, modified=timestamp)
    font.font.recalcTimestamp = False
    font.setupGlyphOrder(list(glyphs))
    font.setupCharacterMap(cmap)
    font.setupHorizontalMetrics(metrics)
    font.setupHorizontalHeader(ascent=850, descent=-180)
    font.setupNameTable({"familyName": family, "styleName": style, "psName": f"MyGOLyricNotebook-{style}",
                         "version": f"Version {VERSION}", "uniqueFontIdentifier": f"{family} {style} {VERSION}"})
    font.setupOS2(sTypoAscender=850, sTypoDescender=-180, usWinAscent=850, usWinDescent=180,
                  usWeightClass=weight, fsSelection=0x40 if style == "Regular" else 0)
    # The approved lyric font retained its original OS/2 metrics when adding detail glyphs.
    detail = read_sources(("detail-glyphs.txt",))
    references.update(detail)
    add_glyphs(detail, references, cmap, glyphs, metrics, pressure, detail=True)
    support = read_sources(("support-75.txt",))
    references.update(read_sources(("support-components.txt",)))
    references.update(support)
    add_glyphs(support, references, cmap, glyphs, metrics, pressure, detail=True)
    catalog = read_sources(("mygo-support-catalog.txt",))
    references.update(read_sources(("mygo-support-parts.txt",)))
    references.update(catalog)
    add_glyphs(catalog, references, cmap, glyphs, metrics, pressure, detail=True)
    font.setupGlyphOrder(list(glyphs))
    font.setupCharacterMap(cmap)
    font.setupGlyf(glyphs)
    font.setupHorizontalMetrics(metrics)
    font.setupPost()
    font.save(output / f"mygo-lyric-{style.lower()}.ttf")
    print(style, len(cmap), "codepoints")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=PAPER, help="directory for the two built TTFs")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for style, weight, pressure, timestamp in STYLES:
        build(style, weight, pressure, timestamp, args.out)
