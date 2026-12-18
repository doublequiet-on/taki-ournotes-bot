# L3
# Input: The same complete, asset-resolved personal ranking model as the browser.
# Output: A night-theme image on installations without the HTML renderer.
# Pos: Rendering / Personal standings Pillow path.
# Effects: Decodes supplied local bytes and encodes one image within the query image budget.
from datetime import datetime, timedelta, timezone
from io import BytesIO

from PIL import Image

from ..domain.watch_records import rank_text
from .image_output import canvas_budget, reclaim_after_render
from .night_board import CYAN, DIM, DOWN, INK, MUTED, RAIL, ROW, UP, Sheet, number


def _change_height(record):
    if record['initial']:
        return 189
    n = len(record['changes'] or ())
    return 78 if not n else 224 if n <= 3 else 449


def _single_observation(row):
    return not row['points'] or sum(r is not None for _, r in row['points']) <= 1


def _section_height(row, full):
    extra = (65 + sum(map(_change_height, row['records'])) if full
             else 0 if _single_observation(row) and not row['records'] else 388)
    return 124 + (222 + extra if row['player'] else 0)


def _term_height(period, dual):
    if period['outside']:
        return 195 if dual else 122
    return (175 if dual else 48) + max(0 if dual else 287, len(period['rows']) * 78)


def _groups(group, dual):
    periods = group['periods']
    step = 2 if dual else 1
    for i in range(0, len(periods), step):
        terms = periods[i:i + step]
        yield terms, max(_term_height(p, len(terms) > 1) for p in terms)


def _height(page, dual):
    if page['histories']:
        return sum(240 + sum(h for _, h in _groups(group, dual)) for group in page['histories'])
    return 336 + sum(_section_height(row, page['kind'] == 'records') for row in page['sections'])


@reclaim_after_render
def render(sheet):
    model = sheet.model
    single = _height(model, False)
    dual = bool(model['histories'] and single > sheet.width * 3 and _height(model, True) <= single * .8)
    height = _height(model, dual)
    with canvas_budget(sheet.width, height):
        canvas = Sheet(height, width=sheet.width)
        try:
            _draw(canvas, sheet, dual)
            return canvas.encode()
        finally:
            canvas.image.close()


def _draw(c, sheet, dual):
    page = sheet.model
    zone = timezone(timedelta(hours=page['zone']))
    suffix = ' AP' if page['arena'] else ''
    title = {'main': '个人战绩', 'records': '变更记录', 'history': '历届战绩'}[page['kind']]
    scope = '  '.join(s for s in (page['region'], page['timezone'], page['filter'], page['pages']) if s)

    def at(stamp, fmt='%m/%d %H:%M'):
        return datetime.fromtimestamp(stamp / 1000, zone).strftime(fmt) if stamp else '—'

    def art(key, x, y, w, h):
        if key and key in sheet.assets:
            with Image.open(BytesIO(sheet.assets[key])) as img:
                c.paste(img, x, y, w, h)

    def card(meta, x, y, w, h):
        if not meta:
            return
        if meta.get('art'):
            art(meta['art'], x, y, w, h)
        else:
            c.text(x + w/2, y + h/2, f"#{meta['id']}", 24, DIM, align='center', width=w)

    def pair(item, x, y):
        card(item['member'], x + 11, y, 76, 101)
        card(item['support'], x, y + 105, 98, 55)

    def deck(items, x, y):
        for index, item in enumerate(items):
            pair(item, x + index * 107, y)

    def identity(player, x, y):
        card(player['favorite'], x, y, 85, 104)
        c.text(x + 101, y + 27, player['name'], 39, INK, True, width=286)
        c.text(x + 101, y + 78, 'ID ' + player['id'], 30, MUTED, width=286)
        traits = ([f"等级 {player['level']}"] if player['level'] else [])
        if player['power']:
            traits.append(f"综合力 {player['power']:,}")
        c.text(x, y + 134, '  '.join(traits), 30, MUTED, width=382)
        art(player['thumbnail'], x + 398, y, 304, 171)

    def records(row, x, y, full):
        wide = full and any(r['changes'] is None or r['changes'] or r['initial'] for r in row['records'])
        width = 895 if not full and x > 25 else 945 if wide else 1625
        step = width / 4
        for i, label in enumerate(['观测时间', 'AP 变化' if suffix else '涨分', 'AP' if suffix else '成绩', '名次变化']):
            c.text(x + step*(i+.5), y + 27, label, 31, MUTED, align='center')
        if wide:
            c.text(1304, y + 27, '卡位变化', 31, MUTED, align='center')
        y += 54
        for index, rec in enumerate(row['records']):
            h = _change_height(rec) if full else 66
            if index % 2 == 0:
                c.rect(x, y, 1653, y+h, ROW)
            cy = y+h/2
            before = '榜外' if rec['crossed'] else rank_text(rec['previous']) if rec['previous'] and rec['previous'] != rec['rank'] else ''
            movement = (before + ' → ' if before else '') + rank_text(rec['rank'])
            diff = None if rec['delta'] is None else int(rec['delta'])
            delta = '首次观测' if rec['first'] else '—' if diff is None else f'{diff:+,}' if diff else '0'
            for col, val in enumerate((at(rec['stamp']), delta, number(int(rec['score'])), movement)):
                color = (UP if diff > 0 else DOWN) if col == 1 and diff else INK
                c.text(x + step*(col+.5), cy, val, 34, color, col in (1, 2), 'center', step-11)
            if full and rec['initial']:
                deck(rec['initial'], 1045, y+14)
            elif full and rec['changes'] is None:
                c.text(1304, cy, '未知', 31, MUTED, align='center')
            elif full and rec['changes']:
                cols = 2 if len(rec['changes']) == 4 else 3
                for i, change in enumerate(rec['changes']):
                    left, top = 990 + i % cols * 217, y + 10 + i // cols * 222
                    c.text(left + 105, top + 16, f"{change['slot']} 号位", 25, MUTED, align='center')
                    c.text(left + 105, top + 111, '→', 25, MUTED, align='center')
                    for off, side in [(0, 'before'), (117, 'after')]:
                        if change['member']:
                            card(change[side]['member'], left+off+10, top+38, 75, 100)
                        if change['support']:
                            card(change[side]['support'], left+off, top+141, 94, 54)
            y += h

    def grade(row, y):
        changes = [int(n) if n is not None else None for _, n in row['gains']]
        values = [n for n in changes if n is not None]
        c.text(982, y + (52 if values else 88), number(int(row['score']))+suffix,
               43, INK, True, 'center', 240)
        if not values:
            return
        high, low = max(0, max(values)), min(0, min(values))
        scale = 62 / max(1, high - low)
        baseline = y + 100 + high*scale
        step = 240 / len(changes)
        for i, diff in enumerate(changes):
            if diff is None:
                continue
            left, end = 861+i*step, baseline-diff*scale
            c.rect(left, min(end, baseline), left+step*.78, max(end, baseline)+2,
                   UP if diff > 0 else DOWN if diff < 0 else DIM)

    def trend(row, y):
        points = row['points']
        ranks = [r for _, r in points if r is not None]
        lo, hi = min(ranks), max(ranks)
        hi = max(lo+1, hi)
        left = min(points[0][0], page['event']['start'] or points[0][0])
        end = max(points[-1][0], min(row['observed'], page['event']['end'] or row['observed']))
        width = 585 if row['records'] else 1460
        c.text(40, y+26, '名次走势', 31, MUTED)
        for rank, h in [(lo, y+90), (hi, y+292)]:
            c.text(100, h, rank_text(rank), 28, DIM, align='right', width=95)
            c.line(115, h, 115+width)
        c.text(115, y+332, at(left, '%m/%d'), 28, DIM)
        c.text(115+width, y+332, at(end, '%m/%d'), 28, DIM, align='right')
        prev, exited = None, False
        for stamp, rank in points:
            if rank is None:
                exited = True
                continue
            x = 115 + width*(stamp-left)/max(1, end-left)
            cy = y + 90 + 202*(rank-lo)/(hi-lo)
            if prev:
                a, b = prev
                if exited:
                    for i in range(0, 20, 2):
                        c.draw.line(c.xy(a+(x-a)*i/20, b+(cy-b)*i/20, a+(x-a)*(i+1)/20, b+(cy-b)*(i+1)/20), DIM, 3)
                else:
                    c.draw.line(c.xy(a, b, x, cy), UP, 4)
            if exited:
                c.text(((prev[0] if prev else 115)+x)/2, y+192, '榜外', 27, MUTED, align='center')
            c.draw.ellipse(c.xy(x-7, cy-7, x+7, cy+7), UP)
            prev, exited = (x, cy), False
        if exited:
            c.text((prev[0]+115+width)/2, y+192, '榜外', 27, MUTED, align='center')

    if page['histories']:
        y = 0
        for group in page['histories']:
            c.rect(0, y, 1680, y+240, RAIL)
            identity(group['player'], 45, y+34)
            for num, origin in enumerate(group['origins']):
                c.text(800, y+47+num*40, origin, 32, MUTED, width=445)
            c.text(1635, y+85, title, 54, INK, True, 'right')
            c.text(1635, y+161, scope, 34, MUTED, align='right', width=370 if group['origins'] else 780)
            y += 240
            for index, (values, h) in enumerate(_groups(group, dual)):
                if index % 2:
                    c.rect(0, y, 1680, y+h, ROW)
                for col, term in enumerate(values):
                    two = len(values) == 2
                    x = 30 + col * 840
                    art(term['banner'], x, y+15, 265 if two else 200 if term['outside'] else 405,
                        114 if two else 85 if term['outside'] else 174)
                    tx = x + (286 if two else 221 if term['outside'] else 0)
                    ty = y + (40 if two or term['outside'] else 225)
                    fmt = '%Y/%m/%d' if any(t and int(at(t, '%Y')) != page['year'] for t in
                                           (term['start'], term['end'])) else '%m/%d'
                    c.text(tx, ty, f"#{term['id']}  {at(term['start'], fmt)}–{at(term['end'], fmt)}", 31, CYAN, width=464)
                    c.text(tx, ty+46, term['title'], 36, INK, True, width=470)
                    right = x + (774 if two else 1615)
                    if term['outside']:
                        c.text(right, y+h-36, '全部榜外', 31, DIM, align='right')
                        continue
                    for j, row in enumerate(term['rows']):
                        ry = y + (190 if two else 62) + j*78
                        start = x if two else x + 493
                        art(row['cover'], start, ry-32, 64, 64)
                        c.text(start+79, ry, row['title'], 33, INK, width=321 if two else 610)
                        if row['score'] is None:
                            c.text(right, ry, row['state'], 30, MUTED, align='right')
                        else:
                            c.text(right-244, ry, rank_text(row['rank']), 34, UP, True, 'right', 132)
                            c.text(right, ry, number(int(row['score']))+suffix, 35, INK, True, 'right', 222)
                y += h
        return
    event = page['event']
    art(event['banner'], 42, 24, 655, 282)
    x = 740 if event['banner'] else 42
    c.text(x, 70, event['title'], 58, INK, True, width=1605-x)
    c.text(x, 151, f"#{event['id']}  {title}  {scope}", 36, UP, width=1605-x)
    c.text(x, 237, at(event['start'], '%Y/%m/%d %H:%M')+' – '+at(event['end'], '%Y/%m/%d %H:%M'), 37, MUTED)
    y = 336
    for row in page['sections']:
        c.rect(0, y, 1680, y+114, RAIL)
        art(row['cover'], 27, y+10, 94, 94)
        c.text(145 if row['cover'] else 35, y+57, row['title'], 44, INK, True, width=920)
        c.text(1640, y+57, ('最后上榜 ' if row['state'] else '观测于 ') + at(row['visible'])
               if row['player'] else row['state'], 34, MUTED, align='right')
        full = page['kind'] == 'records'
        if row['player']:
            c.text(74, y+213, row['state'] or rank_text(row['rank']), 39, INK, True, 'center', 132)
            identity(row['player'], 149, y+133)
            previous = '末次 ' + rank_text(row['rank']) if row['state'] else (
                '原 ' + rank_text(row['prior']) if row['prior'] else '')
            best = '最高 ' + rank_text(row['best']) if row['best'] else ''
            c.text(149, y+313, '    '.join(v for v in (previous, best) if v), 29, DIM, width=367)
            if not row['state']:
                if row['rank'] and row['prior'] and row['rank'] != row['prior']:
                    movement = row['prior'] - row['rank']
                    c.text(74, y+263, ('↑' if movement > 0 else '↓') + str(abs(movement)), 32,
                           UP if movement > 0 else DOWN, align='center', width=117)
                elif row['rank'] and row['rank'] == row['prior']:
                    c.text(74, y+263, '→', 32, MUTED, align='center')
                elif row['marker']:
                    c.text(74, y+263, row['marker'], 31, UP, align='center')
            grade(row, y+133)
            deck(row['player']['cards'], 1120, y+144)
            chart = not full and not _single_observation(row)
            if chart:
                trend(row, y+341)
            if row['records']:
                records(row, 755 if chart else 25, y+341, full)
        y += _section_height(row, full)
