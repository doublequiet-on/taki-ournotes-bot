"""Shared card milestones, activity rewards, stickers and limited exchange."""
from ..domain.activity_guide import ITEM, MEMBER, STAMP, SUPPORT, guide_achievements, limited_shop
from ..domain.activity_infographic import ITEM_LABELS, exchange_summary, source_name
from ..domain.attributes import ATTRIBUTE_NAMES
from .guide_canvas import GOLD, LEFT, MINT, PANEL, RIGHT, STRIPE, WIDTH
from .haneoka_theme import font
from .song_art import NIGHT, SOFT, TEXT, fit, wash

_BANDS = ('MyGO!!!!!', 'Ave Mujica', '梦限大MewType', 'millsage', '一家Dumb Rock!')
_ITEMS = {**ITEM_LABELS, 1: '星钻', 33: '希望棱晶', 57: 'SR 成员兑换券', 2000002: '常规招募券',
          **{n: band+' 棱晶' for n, band in enumerate(_BANDS, 28)},
          **{7+group*3+size: f'{ATTRIBUTE_NAMES[group+1]}碎片（{label}）'
             for group in range(5) for size, label in enumerate('小中大')}}
_PRIORITY = (2000002, 36, 23, 22, 33, 27, 26, *range(28, 33), 24, 25, 3, *range(21, 6, -1), 5, 6)


def _label(item):
    kind, key = item['resourceType'], item['resourceId']
    if kind == STAMP:
        return '活动表情'
    if kind in (MEMBER, SUPPORT):
        return ('成员卡' if kind == MEMBER else '留影卡') + f' #{key}'
    if kind == ITEM and key in _ITEMS:
        return _ITEMS[key]
    return source_name(item['name']) or f'#{key}'


def _amount(value):
    if value < 10000:
        return f'{value:,}'
    return f'{value / 10000:,.4f}'.rstrip('0').rstrip('.')+'万'


def _milestones(c, cards):
    if not cards:
        return
    count = max(len(levels) for _, levels, _ in cards)
    for start in range(0, count, 5):
        width = 700/min(5, count-start)
        centers = [round(340+(i+.5)*width) for i in range(min(5, count-start))]
        c.reserve(60)
        for i, x in enumerate(centers, start+1):
            c.text(x, c.y+27, f'{i} 张', 30, MINT if i == count else SOFT, False, 'center')
        c.y += 58
        c.rule()
        for item, levels, exchange in cards:
            if start >= len(levels):
                continue
            member = item['resourceType'] == MEMBER
            h = 148 if member else 105
            c.reserve(h)
            cy = c.y+h//2
            wash(c, (LEFT, c.y+1, WIDTH, h-2), ('#28304c' if member else '#312745', NIGHT))
            if len(levels) <= start+5:
                c.box((RIGHT-round(width), c.y+1, RIGHT, c.y+h-1), PANEL, 0)
            w, height = (86, 116) if member else (134, 75)
            c.draw_card(item, 117-w//2, cy-height//2, w, height, f"#{item['resourceId']}")
            if not exchange:
                c.text(206, cy, '累计 PT', 32, TEXT, True)
            else:
                c.text(206, cy, '消耗', 32, TEXT, True)
                c.art(c.data.event['eventItem']['image'], 277, cy-18, 36, 36, fallback='徽章')
            for i, (x, amount) in enumerate(zip(centers, levels[start:start+5]), start+1):
                fit(c, x, cy, _amount(amount), width-7, 38, MINT if i == len(levels) else TEXT, True, 'center')
            c.y += h
            c.rule()


def _thresholds(c, rows):
    if not rows:
        return
    rows.sort(key=lambda entry: (entry[0]['resourceType'] != ITEM or entry[0]['resourceId'] != 1, entry[2][-1]))
    star = rows[0][0]['resourceType'] == ITEM and rows[0][0]['resourceId'] == 1
    c.reserve(105)
    c.text(48, c.y+50, '奖励领齐门槛（PT）', 34, TEXT, True)
    if star:
        item, total, levels = rows.pop(0)
        c.art(item.get('image'), 562, c.y+16, 71, 71)
        c.text(648, c.y+50, _label(item), 33, TEXT)
        fit(c, 730, c.y+50, '×'+_amount(total), 130, 32, MINT, True)
        fit(c, 1026, c.y+50, _amount(levels[-1]), 161, 39, TEXT, True, 'right')
    c.y += 105
    c.rule()
    for start in range(0, len(rows), 2):
        c.reserve(106)
        for col, (item, total, levels) in enumerate(rows[start:start+2]):
            x = LEFT+512*col
            if start%4 == 0:
                c.box((x, c.y+1, x+487, c.y+104), PANEL, 0)
            c.art(item.get('image'), x+4, c.y+13, 80, 80)
            fit(c, x+94, c.y+(32 if total > 1 else 52), _label(item), 252, 32, TEXT, True)
            if total > 1:
                fit(c, x+94, c.y+75, '×'+_amount(total), 170, 32, MINT, True)
            threshold = _amount(levels[-1])
            fit(c, x+473, c.y+53, threshold, 122, 37, TEXT, True, 'right')
        c.y += 106
    c.rule()


def _ticket(c, ticket):
    c.reserve(170)
    wash(c, (LEFT, c.y, WIDTH, 170), (STRIPE, NIGHT))
    c.art(ticket.image, LEFT+5, c.y+40, 102, 88)
    first, last = ticket.levels
    count = last-first+1+len(ticket.scores)
    c.text(162, c.y+38, f'活动招募券 ×{count}', 34, TEXT, True)
    fit(c, 450, c.y+38, f'卡池 #{ticket.pool}', 186, 30, '#a4e1ff', True)
    fit(c, 1032, c.y+38, '用券至 '+c.stamp(ticket.until), 412, 30, SOFT, align='right')
    c.text(162, c.y+87, f'试炼 Lv.{first}–{last}', 30, SOFT)
    c.text(1032, c.y+87, '每级 1 张', 30, TEXT, align='right')
    values = '、'.join(f'{n/10000:g}' for n in ticket.scores)
    fit(c, 162, c.y+133, f'三曲总分　{values} 万', 658, 30, SOFT)
    c.text(1032, c.y+133, '每档 1 张', 30, TEXT, align='right')
    c.y += 170


def rewards(c):
    event = c.data.event
    awards, loops = guide_achievements(event)
    cards, rows = [], []
    for item, total, levels in awards:
        kind, key = item['resourceType'], item['resourceId']
        if kind in (MEMBER, SUPPORT):
            cards.append((item, levels, False))
        elif kind == STAMP or (kind == ITEM and (key in (1, 57) or 22 <= key <= 33)):
            rows.append((item, total, levels))
    if c.data.exchange:
        shop = limited_shop(c.data.exchange, event)
        for target in shop.support_targets:
            card = next(row['reward'] for row in c.data.exchange['products']
                        if row['reward']['resourceType'] == SUPPORT and row['reward']['resourceId'] == target.reward.id)
            cards.append((card, target.thresholds, True))
    ticket = c.data.extras.ticket
    if cards or rows or ticket:
        c.section('活动奖励')
        _milestones(c, cards)
        _thresholds(c, rows)
        if ticket:
            _ticket(c, ticket)
    return awards, loops


def stickers(c, tracks):
    extra = c.data.extras
    if not (extra.ranks or extra.stickers or extra.pass_image):
        return
    c.y += 16
    c.section('奖励贴纸', until=684 if extra.pass_image else RIGHT)
    if extra.pass_image:
        c.reserve(8)
        c.text(927, c.y-43, '高级任务通行证', 31, TEXT, align='right')
        c.art(extra.pass_image, 947, c.y-88, 86, 86, fallback='—')
    c.y += 9
    for start in range(0, len(extra.stickers), 4):
        section = extra.stickers[start:start+4]
        c.reserve(250)
        width = WIDTH / (len(section)+.54)
        for col, (title, path) in enumerate(section):
            cx = round(LEFT+width*(col+.5+(.27 if col == len(section)-1 else 0)))
            c.art(path, cx-99, c.y+6, 198, 198, fallback='补图中')
            fit(c, cx, c.y+224, title, (1.52 if col == len(section)-1 else .97)*width, 34, TEXT, True, 'center')
        c.y += 250
    ranks = sorted({rank for _, rank in extra.ranks})
    for start in range(0, len(ranks), 8):
        columns = ranks[start:start+8]
        centers = [round(148+(i+.5)*892/len(columns)) for i in range(len(columns))]
        c.reserve(69)
        for cx, rank in zip(centers, columns):
            value = f'第 {rank}' if rank <= 3 else f'T{rank}'
            color = {1: GOLD, 2: '#c5cbea', 3: '#ffc4a5'}.get(rank, TEXT)
            fit(c, cx, c.y+36, value, 108, 30, color, True, 'center')
        c.y += 66
        for index, track in enumerate((None, *tracks)):
            ident = track.id if track else 0
            if not any((ident, rank) in extra.ranks for rank in columns):
                continue
            c.reserve(120)
            if not index%2:
                c.box((LEFT, c.y, RIGHT, c.y+118), PANEL, 0)
            if track:
                c.art(track.image, 52, c.y+18, 84, 84, fallback=f'#{ident}')
            else:
                c.text(94, c.y+60, '综合', 33, TEXT, True, 'center')
            for cx, rank in zip(centers, columns):
                c.art(extra.ranks.get((ident, rank)), cx-51, c.y+9, 102, 102, fallback='—')
            c.y += 120
            c.rule()


def _exchange_order(row):
    item, _, _ = row
    if item['resourceType'] == SUPPORT:
        return -1
    key = item['resourceId']
    return _PRIORITY.index(key) if key in _PRIORITY else len(_PRIORITY)


def shop(c, awards, loops):
    rows = sorted(exchange_summary(c.data.exchange), key=_exchange_order)
    if not rows:
        return
    c.section('徽章兑换')
    currency = c.data.event['eventItem']
    image, key = currency['image'], currency['resourceId']
    for loop in loops:
        if loop.reward.resource_type != ITEM or loop.reward.id != key:
            continue
        total = sum(n for item, n, levels in awards if item['resourceType'] == ITEM
                    and item['resourceId'] == key and levels[-1] <= loop.first_pt-loop.interval_pt)
        c.reserve(70)
        wash(c, (LEFT, c.y, WIDTH, 69), ('#303557', STRIPE))
        for i, (tag, points, count) in enumerate((('累计', loop.first_pt-loop.interval_pt, total),
                                                   ('之后每', loop.interval_pt, loop.reward.count))):
            x = LEFT+500*i
            fit(c, x+297, c.y+35, tag+' '+_amount(points)+' PT →', 283, 32, TEXT, align='right')
            c.art(image, x+312, c.y+15, 40, 40, fallback='徽章')
            fit(c, x+365, c.y+35, _amount(count), 128, 34, MINT, True)
        c.y += 70
    c.y += 3
    for start in range(0, len(rows)+1, 3):
        c.reserve(107)
        for col in range(3):
            i = start+col
            x = LEFT+338*col
            if i == len(rows):
                c.box((x, c.y, x+323, c.y+106), '#2e3551', 0)
                c.text(x+162, c.y+30, '限购合计', 31, TEXT, True, 'center')
                c.art(image, x+62, c.y+53, 39, 39, fallback='徽章')
                fit(c, x+110, c.y+75, _amount(sum(row[2] for row in rows)), 200, 37, MINT, True)
                break
            if i%2:
                c.box((x, c.y, x+323, c.y+106), PANEL, 0)
            item, quantity, price = rows[i]
            c.art(item.get('image'), x+4, c.y+19, 68, 68)
            fit(c, x+79, c.y+29, _label(item), 242, 31, TEXT, True)
            fit(c, x+79, c.y+76, '×'+_amount(quantity), 99, 29, MINT, True)
            c.art(image, x+184, c.y+60, 32, 32, fallback='徽章')
            fit(c, x+220, c.y+76, _amount(price), 100, 30, TEXT, True)
        c.y += 107
    c.rule()
