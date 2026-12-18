# L3
# Input: One asset-resolved song or Arena ranking sheet from the query reply.
# Output: A complete, bounded Pillow image using the same positions as the HTML sheet.
# Pos: Rendering / Leaderboard fallback.
# Effects: Local image decoding and prepared game badges only.
from datetime import datetime, timedelta, timezone
from io import BytesIO

from PIL import Image, ImageColor

from .arena_stage import logo
from .haneoka_theme import prepared_render_assets
from .image_output import canvas_budget, encode_image, reclaim_after_render
from .night_board import DIM, INK, MUTED, Sheet, measure, number, wrap
from .night_plot import _ticks

_UP, _DOWN, _GRAY = '#83e7cd', '#ff9eaf', '#aebbd4'
_BASE, _STRIPE = '#1c1b33', '#252541'
_HOUR, _DAY = 3_600_000, 86_400_000


class _Artwork:
    def __init__(self, files, tiles):
        self.files, self.tiles = files, tiles

    def paste(self, c, key, x, y, w, h, *, crop=False):
        data = self.files.get(key)
        if not data:
            return False
        try:
            with Image.open(BytesIO(data), formats=('PNG', 'JPEG', 'WEBP')) as img:
                if getattr(img, 'is_animated', False):
                    return False
                c.paste(img, x, y, w, h, radius=3, contain=not crop)
        except (OSError, Image.DecompressionBombError):
            return False
        return True


def _cards(row):
    favorite = row.get('favorite')
    if favorite and (favorite.get('id') or favorite.get('art')):
        yield 'avatar', 0, favorite
    for slot, pair in enumerate(row.get('cards') or ()):
        for kind in ('member', 'support'):
            if pair.get(kind):
                yield kind, slot, pair[kind]


def _badges(page):
    for board in page['boards']:
        for row in board['rows']:
            for kind, _, card in _cards(row):
                rank = card.get('rank')
                if type(rank) is int and 0 <= rank <= 5:
                    yield ('snaplimit_' if kind == 'support' else 'CardRank') + str(rank) + '.png'


def _date(page, stamp, fmt='%m/%d %H:%M'):
    if stamp is None:
        return ''
    zone = timezone(timedelta(hours=page['zone']))
    return datetime.fromtimestamp(stamp / 1000, zone).strftime(fmt)


def _scope(page):
    return '  '.join(str(v) for v in (page['region'], 'UTC' + format(page['zone'], '+d'),
                                       page.get('filter'), page.get('pages')) if v)


def _extent(page):
    ranks = page['positions']
    if page.get('selection') is not None:
        return f"T{page['selection']} 附近"
    if page['mode'] == 'overview' or not ranks:
        return ''
    if len(ranks) == 1:
        return f'T{ranks[0]}'
    if ranks[-1] - ranks[0] == len(ranks) - 1:
        return f'T{ranks[0]}–T{ranks[-1]}'
    return '指定名次'


def _mast(c, page, art, height):
    event = page['event']
    wide = page['columns'] > 1
    c.gradient(0, 0, c.width, height, '#293357', '#1b1b35')
    edge = c.width - 42
    banner = event.get('banner')
    image_width = 1080 if page['columns'] == 3 else 825 if wide else 766
    left = 42
    if banner and art.paste(c, banner, left, 35, image_width, height - 70):
        left += image_width + (74 if wide else 52)
    beside = wide or left == 42
    date_width = min(1220, max(680, round(c.width * .27)))
    date_x = edge - date_width if beside else left
    name_width = date_x - left - 48 if beside else edge - left
    size = 116 if page['columns'] == 3 else 86 if wide else 57
    title = event.get('title') or ''
    lines = wrap(title, name_width, size, True)
    if len(lines) > 2:
        size = max(18, size * 2 // len(lines))
        lines = wrap(title, name_width, size, True)
        if len(lines) > 2:
            lines = (title,)
    y = (height / 2 if beside else 143) - 35
    c.paragraph(left, y, lines or (), size, size * 1.05, INK, True, width=name_width)
    y += (size * .65 if len(lines) < 2 else size * 1.15) + (25 if wide or not beside else 13)
    label = '挑战演出  #' + str(event['id'])
    c.text(left, y, label, 43 if wide else 35, '#bfdeed', True, width=name_width * .36)
    scope = '  '.join(v for v in (_scope(page), event.get('state')) if v)
    c.text(left + name_width, y, scope, 40 if wide else 34, MUTED, align='right', width=name_width * .62)
    center = height / 2 if beside else height - 119
    for shift, name, key in ((-1, '活动开始', 'start'), (1, '活动结束', 'end')):
        if event.get(key) is not None:
            cy = center + shift * (49 if wide else 31)
            c.text(date_x, cy, name, 45 if wide else 35, MUTED)
            c.text(edge, cy, _date(page, event[key], '%Y/%m/%d %H:%M'),
                   54 if wide else 40, INK, True, 'right', (edge - date_x) * .71)


def _period(page, board):
    step, end = board.get('step'), board.get('endAt')
    if not step or not end:
        return None
    distance = max((j for row in board['rows'] for j, n in enumerate(reversed(row.get('gains') or ()))
                    if n is not None), default=None)
    if distance is None:
        return None
    start = end - distance * step
    if step == _DAY:
        label = '每日涨分'
    elif step == _HOUR:
        label = '每小时涨分'
    elif step == _HOUR // 2:
        label = '每半小时涨分'
    else:
        label = f'每 {step // _HOUR} 小时涨分'
    first, last = (_date(page, t, '%m/%d') for t in (start, end))
    return label, first if first == last else first + '–' + last


def _timings(c, x, y, width, fields, size=31):
    if not fields:
        return
    labels = [(k, v, measure(k, size), measure(v, size + 1, True)) for k, v in fields]
    total = sum(a + b + 12 for _, _, a, b in labels)
    scale = min(1, (width - 16 * (len(labels) - 1)) / total)
    gap = (width - total * scale) / max(1, len(labels) - 1)
    if len(labels) == 1:
        x += gap
    for name, value, a, b in labels:
        c.text(x, y, name, size, MUTED, width=a * scale)
        c.text(x + (a + 12) * scale, y, value, size + 1, INK, True, width=b * scale)
        x += (a + b + 12) * scale + gap


def _arena_head(c, page, board, art):
    c.rig(220)
    event = page['event']
    if not art.paste(c, page.get('logo'), 38, 28, 228, 96):
        logo(c, page['server'], page['band'], 152, 76, 228, 96, board['title'])
    title = page['title']
    c.text(298, 76, title, 69, INK, True, width=584)
    left = 330 + min(584, measure(title, 69, True))
    c.text(left, 80, f"第 {event['id']} 赛季", 46, _UP, True, width=242)
    c.text(c.width - 42, 80, _scope(page), 41, MUTED, align='right', width=c.width - left - 314)
    _timings(c, 42, 166, c.width - 84, page['labels'], 40)


def _arena_plot(c, page, plot, y):
    samples = plot['points']
    color = plot['color']
    left, right, top, bottom = 187, c.width - 118, y + 132, y + 516
    c.text(45, y + 57, plot['title'], 43, INK, True, width=480)
    c.text(c.width - 45, y + 60, plot['range'], 40, MUTED, align='right', width=c.width - 600)
    first, last = samples[0][0], samples[-1][0]
    low, high, step = _ticks([v for _, v in samples], 1)
    span = last - first

    def coord(t):
        return left + (right - left) * ((t - first) / span if span else .5)

    def ordinate(ap):
        return bottom - (bottom - top) * (ap - low) / (high - low)

    points = [c.xy(coord(t), ordinate(ap)) for t, ap in samples]
    shade = tuple(round(a * .925 + b * .075)
                  for a, b in zip(ImageColor.getrgb(_BASE), ImageColor.getrgb(color)))
    for first_index, stop in plot['segments']:
        part = points[first_index:stop]
        if len(part) > 1:
            c.draw.polygon([(part[0][0], c.px(bottom)), *part, (part[-1][0], c.px(bottom))], shade)
    for ap in range(low, high + 1, step):
        py = ordinate(ap)
        c.line(left, py, right, '#414762', 2)
        c.text(left - 22, py, number(ap), 33, MUTED, align='right', width=left - 40)
    fmt = ('%m/%d' if span >= 6 * _DAY else '%m/%d %H:%M' if span >= _DAY
           else '%H:%M' if span >= 360_000 else '%H:%M:%S')
    count = min(6, span // 1000)
    for i in range(count + 1):
        t = first + span * i // max(count, 1)
        c.text(coord(t), bottom + 54, _date(page, t, fmt), 33, MUTED, align='center', width=204)
    for first_index, stop in plot['segments']:
        part = points[first_index:stop]
        if len(part) > 1:
            c.draw.line(part, color, c.px(7), joint='curve')
        if len(part) == 1 or len(points) < 42:
            r = c.px(5)
            for x, py in part:
                c.draw.ellipse((x - r, py - r, x + r, py + r), color)
    x, py = points[-1]
    r = c.px(11)
    c.draw.ellipse((x - r, py - r, x + r, py + r), color, _BASE, c.px(3))


def _board_head(c, page, board, art, x, y, width):
    c.gradient(x, y, x + width, y + 141, '#313754', '#292b49')
    song = board.get('song')
    title = board['title']
    left = x + 25
    if song and art.paste(c, song.get('cover'), left, y + 17, 107, 107):
        left += 126
    fields = []
    if board.get('priorStamp'):
        fields.append(('名次对比', _date(page, board['priorStamp'])))
    period = _period(page, board)
    if period:
        fields.append(period)
    if board.get('observed'):
        fields.append(('观测于', _date(page, board['observed'])))
    right = x + width - 28
    info = min(right - left - (418 if song else 322), len(fields) * 365)
    tw = right - info - left - 28
    status = board.get('status')
    extent = _extent(page)
    if song:
        lines = wrap(title, tw, 34, True)
        if len(lines) == 2:
            c.paragraph(left, y + 47, lines, 34, 37, INK, True, width=tw)
        else:
            c.text(left, y + 47, title, 44, INK, True, width=tw)
        note = f"单曲榜  #{song['id']}"
        c.text(left, y + 98, note, 29, '#bfdeed', width=tw * .60 if status else tw)
        if status:
            c.text(left + tw, y + 98, status, 28, MUTED, align='right', width=tw * .39)
    else:
        c.text(left, y + 70, title, 45, INK, True, width=tw * .40 if extent or status else tw)
        if extent or status:
            c.text(left + min(142, tw * .44), y + (49 if extent and status else 70),
                   extent or status, 34, _UP, True, width=tw * .56)
        if extent and status:
            c.text(left + min(142, tw * .44), y + 95, status, 28, MUTED, width=tw * .56)
    _timings(c, right - info, y + 70, info, fields)


def _movement(c, row, x, y):
    rank, previous = row.get('rank'), row.get('previous')
    label = row.get('entry')
    if label in ('NEW', 'RE'):
        color = '#ffdb87'
    elif previous is not None and rank is not None:
        change = previous - rank
        label = ('↑' if change > 0 else '↓') + str(abs(change)) if change else '→'
        color = _UP if change > 0 else _DOWN if change < 0 else _GRAY
    else:
        return
    c.text(x, y, label, 31, color, True, 'center', 104)


def _player(c, row, x, y, width, dense, compact):
    favorite = row.get('favorite') or {}
    avatar = (89 if dense else 102) if favorite.get('art') or favorite.get('id') else 0
    name = row.get('name')
    ident = row.get('profileId')
    level, power = row.get('playerLevel'), row.get('totalPower')
    gap = 35 if dense else 42
    traits = []
    if level is not None:
        traits.append(f'等级 {level}')
    if power is not None:
        traits.append('综合力 ' + number(int(power)))
    labels = [('原', row.get('previous')), ('最高', row.get('best'))]
    visible = [(s, r) for s, r in labels if r is not None]
    lower = bool(visible) + bool(traits)
    first = y - (bool(name) + bool(ident) + (0 if compact else lower) - 1) * gap / 2
    if avatar and not compact:
        first = y - gap * (1.5 if name and ident else 1)
    if compact:
        width = (width - 22) / 2
    if name:
        c.text(x + avatar, first, name, 36 if dense else 39, INK, True, width=width - avatar)
        first += gap
    if ident:
        c.text(x + avatar, first, f'ID {ident}', 26 if dense else 29, MUTED, width=width - avatar)
        first += gap
    if compact:
        x += width + 22
        first = y - (lower - 1) * gap / 2
    elif avatar:
        first = y + gap / 2
    if traits:
        c.text(x, first, '  '.join(traits), 27 if dense else 29, MUTED, width=width)
        first += gap
    for i, (key, value) in enumerate(visible):
        channel = _UP if key == '最高' and value == row.get('rank') else INK
        offset = i * min(width / 2, 153)
        c.text(x + offset, first, key, 27 if dense else 29, MUTED)
        delta = 35 if key == '原' else 65
        c.text(x + offset + delta, first, f'T{value}', 30 if dense else 32, channel, True,
               width=(width / len(visible)) - delta - 4)


def _arena_profile(c, row, x, cy, width, dense):
    avatar = row.get('favorite') or {}
    face = (80 if dense else 92) if avatar.get('art') or avatar.get('id') else 0
    ident, level = row.get('profileId'), row.get('playerLevel')
    center = cy - (20 if level is not None else 0)
    left = x + face + (14 if face else 0)
    available = width - (left - x)
    size = 33 if dense else 37
    parts = wrap(row.get('name'), available, size, True)
    if len(parts) > 2:
        # Preserve every character while keeping the name in two lines.
        name = row['name']
        split = (len(name) + 1) // 2
        parts = name[:split], name[split:]
    step = size + 7
    height = len(parts) * step + (34 if ident else 0)
    if parts:
        c.paragraph(left, center - (17 if ident else 0), parts, size, step, INK, True, width=available)
    if ident:
        c.text(left, center + (height - 34) / 2, f'ID {ident}', 27, MUTED, width=available)
    if level is not None:
        c.text(x, center + max(height, face) / 2 + 24, f'等级 {level}', 30, MUTED, width=width)
    return face, center - face / 2


def _bars(c, values, x, y, width, height, limits, arena):
    if arena:
        # AP magnitudes differ greatly by tier. Each strip uses its own 12-hour range.
        ap = [int(n) for n in values if n is not None]
        limits = min(0, min(ap)), max(0, max(ap))
    low, high = limits
    scale = (height - 12) / max(high - low, 1)
    axis = y + 6 + high * scale if high or low else y + height - 6
    if arena and low < 0:
        c.line(x, axis, x + width, '#697593', 2)
    step = width / 12
    for i, raw in enumerate(reversed(values)):
        if raw is None:
            continue
        v = int(raw)
        left = x + width - (i + 1) * step
        h = max(6, abs(v) * scale)
        if v == 0:
            c.rect(left, axis - 2, left + step - 5, axis + 2, '#737c9b')
        elif v > 0:
            c.rect(left, axis - h, left + step - 5, axis, '#68caf2' if arena else _UP)
        else:
            c.rect(left, axis, left + step - 5, axis + h, _DOWN)


def _score(c, page, row, right, y, width, height, limits):
    dense, arena = page['dense'], page['arena']
    score, gap = row.get('score'), row.get('gap')
    gains = row.get('gains') or ()
    change = any(v is not None for v in gains)
    top = y - height / 2 + (38 if dense else 48) if change else y - (24 if gap is not None else 0)
    if arena:
        size, shift, gap_size = (48, 44, 33) if dense else (56, 52, 39)
    else:
        size, shift, gap_size = (45, 40, 33) if dense else (49, 45, 35)
    if score is not None:
        prefix = '异常 ' if row.get('abnormal') else ''
        c.text(right, top, prefix + number(int(score)), size, INK, True, 'right', width)
    if gap is not None:
        value = int(gap)
        if value:
            text = ('+' if value > 0 else '−') + number(abs(value))
        else:
            daily = page['mode'] == 'overview' or (page['mode'] == 'detail' and len(page['positions']) == 1)
            text = '持平' if arena and daily else '同分'
        color = _UP if value > 0 else _DOWN if value < 0 else _GRAY
        c.text(right, top + shift, text, gap_size, color, True, 'right', width)
    if change:
        size = 54 if dense else 67
        _bars(c, gains, right - width, y + height / 2 - size - 17, width, size, limits, arena)


def _row(c, page, board, art, card_face, x, y, width, height, index, limits, deck_enabled, photo):
    row = board['rows'][index]
    dense = page['dense']
    position, rank = row['position'], row.get('rank')
    selected = position == page.get('selection')
    color = '#1f4050' if selected else _STRIPE if index % 2 else _BASE
    c.rect(x, y, x + width - 1, y + height - 1, color, '#62babf' if selected else None)
    cy = y + height / 2
    arena = page['arena']
    change = not arena and (row.get('entry') or rank is not None and row.get('previous') is not None)
    c.place(x + (76 if arena else 61), cy - (26 if change else 0), position, rank, INK, width=106,
            size=37 if dense else 40, medal=70 if dense or height < 156 else 84 if arena else 78)
    if not arena:
        _movement(c, row, x + 61, cy + (40 if dense else 45))

    # Reserve the same columns across a board. Missing portraits or slots never
    # shift a player's score or another member's deck into a different position.
    left = x + (142 if arena else 125)
    span = 105 if dense else 114
    deck = x + width - 20 - (5 * span if deck_enabled else 0)
    right = deck - 20
    if arena:
        # An absent calling card gives its space to long player names.
        photo = bool(row.get('thumbnail'))
        score_width = 220 if deck_enabled else 316
    else:
        score_width = (245 if dense else 252) if photo and deck_enabled else 316
    picture_width = (269 if dense else 306) if photo else 0
    picture_x = right - score_width - picture_width - 20
    if arena:
        avatar, avatar_y = _arena_profile(c, row, left, cy, picture_x - left - 18, dense)
    else:
        compact = not deck_enabled and not photo
        _player(c, row, left, cy, picture_x - left - 16, dense, compact)
        avatar = 75 if dense else 84
        avatar_y = cy - avatar / 2 if compact else cy - avatar + 1
    if photo:
        picture_height = round(picture_width * 688 / 1224)
        art.paste(c, row.get('thumbnail'), picture_x, cy - picture_height / 2, picture_width, picture_height)
    _score(c, page, row, right, cy, score_width, height, limits)
    for kind, slot, card in _cards(row):
        if kind == 'avatar':
            w = h = avatar
            xx, yy = left, avatar_y
        else:
            if kind == 'member':
                w, h = (68, 91) if dense else (80, 106)
                yy = cy - (76 if dense else 87)
            else:
                w, h = (97, 55) if dense else (105, 59)
                yy = cy + (20 if dense else 26)
            xx = deck + span * (slot + .5) - w / 2
        card_face(c, card, kind, card.get('id'), xx, yy, w, h, art,
                  level=card.get('level'), rank=card.get('rank'), growth=True)


def _board(c, page, board, art, card_face, x, y, width, row_height):
    if not page['arena']:
        _board_head(c, page, board, art, x, y, width)
        y += 141
    deck_enabled = any(row.get('cards') for row in board['rows'])
    photo = any(row.get('thumbnail') for row in board['rows'])
    limits = None
    if not page['arena']:
        gains = [int(v) for row in board['rows'] for v in row.get('gains') or () if v is not None]
        limits = min(0, min(gains, default=0)), max(0, max(gains, default=0))
    for i in range(len(board['rows'])):
        _row(c, page, board, art, card_face, x, y, width, row_height, i, limits, deck_enabled, photo)
        y += row_height


@reclaim_after_render
def paint(sheet, card_face):
    page = sheet.model
    columns = page['columns']
    width = (sheet.width - 32 * (columns - 1)) // columns
    if page['arena']:
        header = 218 if page['labels'] else 146
    else:
        header = 528 if columns == 3 else 421 if columns == 2 else (
            406 if page['event'].get('banner') in sheet.assets else 244)
    row_height = 174 if page['dense'] else 220
    groups = []
    y = header
    boards = page['boards']
    if not any(row.get('cards') or row.get('thumbnail') or any(v is not None for v in row.get('gains') or ())
               for board in boards for row in board['rows']):
        row_height = 174 if page['arena'] else 128
    for index in range(0, len(boards), columns):
        group = boards[index:index + columns]
        if index:
            y += 38 if columns > 1 else 24
        groups.append((y, group))
        count = max(len(board['rows']) for board in group)
        y += (0 if page['arena'] else 141) + row_height * count
    note_size, line_height = (46, 62) if page['arena'] else (31, 45)
    notes = [line for note in page.get('notes', ()) for line in wrap(note, sheet.width - 94, note_size)]
    plots = ()
    if page['arena']:
        plots = [chart for chart in page.get('plots', ()) if any(v is not None for _, v in chart['points'])]
    height = y + len(plots) * 605 + len(notes) * line_height + 22
    with prepared_render_assets((), None, set(_badges(page))) as tiles, canvas_budget(sheet.width, height):
        art = _Artwork(sheet.assets, tiles)
        c = Sheet(height, width=sheet.width)
        try:
            if page['arena']:
                _arena_head(c, page, boards[0], art)
            else:
                _mast(c, page, art, header)
            for top, group in groups:
                for j, board in enumerate(group):
                    _board(c, page, board, art, card_face, j * (width + 32), top, width, row_height)
            for plot in plots:
                _arena_plot(c, page, plot, y)
                y += 605
            for i, note in enumerate(notes):
                c.text(47, y + i * line_height + note_size - 5, note, note_size, DIM, width=sheet.width - 94)
            # Release per-card tiles before the encoder allocates its working buffers.
            for tile in tiles.values():
                tile.close()
            tiles.clear()
            return encode_image(c.image, close_input=True, strategy='sheet')
        finally:
            c.image.close()
