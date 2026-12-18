# L3
# Input: Arena panel model and same-observation race portraits.
# Output: One complete Pillow image for the five teams, sprint or season comparison.
# Pos: Rendering / Arena non-browser fallback.
# Effects: Uses packaged assets and the caller's public image loader.
from math import ceil

from .arena_panels import WIDTH
from .arena_stage import logo
from .haneoka_theme import prepared_render_assets
from .night_board import INK, MUTED, Sheet, measure, wrap

_BANDS = ('MyGO!!!!!', 'Ave Mujica', '梦限大MewType', 'millsage', '一家Dumb Rock!')
_HEADER, _COLUMNS, _STRIPE = '#2b2d4e', 157, '#252642'


def _heading(c, model, region):
    c.rig(215)
    band = model['band']
    x = 47
    if band:
        logo(c, region, band, 148, 81, 204, 105, _BANDS[band - 1])
        x += 238
    title = model['title']
    c.text(x, 80, title, 72, INK, True, width=690)
    left = x + min(690, measure(title, 72, True)) + 34
    c.text(left, 85, f"第 {model['season']} 赛季", 49, '#8be6d7', True, width=1215-left)
    c.text(1633, 85, model['region'] + '　' + model['zone'], 43, MUTED, align='right', width=380)
    timings = model['times']
    for i, (label, value) in enumerate(timings):
        center = 47 if i == 0 else 1633 if i == len(timings) - 1 else 840
        label_width = measure(label, 35) + 16 if label else 0
        length = label_width + measure(value, 38, True)
        x = center if i == 0 else center - length if i == len(timings) - 1 else center - length / 2
        c.text(x, 171, label, 35, MUTED)
        c.text(x + label_width, 171, value, 38, INK, True)


def _shade(c, row, i, target, y, height):
    if target is not None and target == row.get('position'):
        c.rect(20, y, WIDTH - 20, y + height, '#213e4b')
        c.rect(20, y, 26, y + height, '#8be6d7')
    elif i % 2:
        c.rect(20, y, WIDTH - 20, y + height, _STRIPE)


def _five(c, model, region, y):
    for i, row in enumerate(model['rows']):
        if i % 20 == 0:
            c.rect(20, y, WIDTH - 20, y + _COLUMNS, _HEADER)
            c.text(100, y + 78, '档位', 45, MUTED, align='center')
            for j, color in enumerate(model['colors']):
                cx = 328 + j * 296
                logo(c, region, j + 1, cx, y + 74, 248, 136, _BANDS[j])
                c.line(cx - 144, y + _COLUMNS - 3, cx + 144, color, 6)
            y += _COLUMNS
        height = row['height']
        _shade(c, row, i, model['target'], y, height)
        p = row['position']
        c.place(100, y + height / 2, p, p, INK, size=44, medal=85)
        for j, cell in enumerate(row['cells']):
            cx = 328 + j * 296
            c.text(cx, y + 52, cell['text'], 56, cell['color'], True, 'center', 280)
            if delta := cell.get('change'):
                c.text(cx, y + 104, delta['text'], 42, delta['color'], True, 'center', 280)
            base = y + height - 77
            for k, bar in enumerate(cell.get('meter', ())):
                if bar:
                    dy, h, color = bar
                    x = cx - 130 + 22 * k
                    c.draw.rounded_rectangle(c.xy(x, base + dy, x + 17, base + dy + h),
                                             c.px(3), color or model['colors'][j])
        y += height


def _chart(c, plot, y):
    c.text(47, y + 47, '开季后 AP', 43, INK, True)
    for i, line in enumerate(plot['lines']):
        x = 563 + i % 4 * 271
        cy = y + 47 + i // 4 * 61
        c.line(x, cy, x + 47, line['color'], 7)
        c.text(x + 60, cy, line['name'], 36, line['color'], width=188)
    y += 61 * (ceil(len(plot['lines']) / 4) - 1)
    for dy, label in plot['y']:
        c.line(188, y + dy, 1560, '#414260', 2)
        c.text(167, y + dy, label, 33, MUTED, align='right', width=146)
    for x, label in plot['x']:
        c.text(x, y + 542, label, 33, MUTED, align='center', width=149)
    for line in plot['lines']:
        points = [c.xy(x, y + dy) for x, dy in line['points']]
        for first, stop in line['segments']:
            if stop - first > 1:
                c.draw.line(points[first:stop], line['color'], c.px(6), joint='curve')
            elif stop < len(points):
                x, py = points[first]
                r = c.px(6)
                c.draw.ellipse((x - r, py - r, x + r, py + r), line['color'])
        x, dy = line['points'][-1]
        c.draw.ellipse(c.xy(x - 12, y + dy - 12, x + 12, y + dy + 12),
                       line['color'], '#1c1b33', c.px(4))


def _table(c, model, y, portrait, players, art):
    race = model['panel'] == 'race'
    names = model['rows'][0].get('player')
    c.rect(20, y, WIDTH - 20, y + 84, _HEADER)
    x = 20
    for i, (label, width) in enumerate(model['columns']):
        left = i == 0 or (i == 1 and names)
        c.text(x + 18 if left else x + width - 18, y + 42, label, 34, MUTED,
               align='left' if left else 'right', width=width - 36)
        x += width
    y += 84
    height = model['rowHeight']
    for i, row in enumerate(model['rows']):
        _shade(c, row, i, model.get('target'), y, height)
        x, cy = 20, y + height / 2
        for j, (cell, (_, width)) in enumerate(zip(row['cells'], model['columns'])):
            if race and not j:
                c.place(x + width / 2, cy, row['position'], row['rank'], INK, width=width - 18, medal=84)
            elif j == 1 and names:
                player = players.get(row['position'])
                with_face = player and art.get((player.avatar, (260, 260))) is not None
                if with_face:
                    portrait(c, player, art, x + 18, cy, 82)
                offset = 118 if with_face else 18
                limit = width - offset - 18
                lines = wrap(cell['text'], limit, 33)
                if row['new']:
                    lines = (*lines, '新进前十')
                size = min(33, 96 // max(1, len(lines)))
                c.paragraph(x + offset, cy, lines, size, size * 1.16, INK, width=limit)
            else:
                c.text(x + width - 18 if j else x + 18, cy, cell['text'], 40 if race else 43,
                       cell['color'], True, 'right' if j else 'left', width - 36)
            x += width
        y += height
    if model.get('plot'):
        _chart(c, model['plot'], y)


def render_panel(sheet, model, load, portrait):
    five = model['panel'] == 'five'
    body = 226 if model['times'] else 145
    count = len(model['rows'])
    if five:
        height = ceil(count / 20) * _COLUMNS + sum(row['height'] for row in model['rows'])
    else:
        height = 84 + count * model['rowHeight']
        if plot := model.get('plot'):
            height += 571 + 61 * (ceil(len(plot['lines']) / 4) - 1)
    notes = [line for note in model['notes'] for line in wrap(note, WIDTH - 94, 33)]
    c = Sheet(body + height + len(notes) * 48 + 22, width=WIDTH)
    _heading(c, model, sheet.region)
    if five:
        _five(c, model, sheet.region, body)
    else:
        players = dict(sheet.players) if model['panel'] == 'race' else {}
        requests = {(url, size) for a in players.values()
                    for url, size in ((a.avatar, (260, 260)), (a.attribute, (68, 68))) if url}
        with prepared_render_assets(requests, load or (lambda *_: None)) as art:
            _table(c, model, body, portrait, players, art)
    for i, note in enumerate(notes):
        c.text(47, body + height + 29 + i * 48, note, 33, MUTED, width=WIDTH - 94)
    return c.encode()
