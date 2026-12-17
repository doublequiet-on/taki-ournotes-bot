"""Recruitment sheets for the exact catalog selection and verified ticket/offer joins."""
from collections import defaultdict
from decimal import Decimal

from ..domain.info_catalog import TRIAL_EVENT, CardRef
from ..domain.regions import REGIONS
from ..query.contracts.info import CardFace
from .event_gacha_layout import (BASE, BLUE, CATEGORY, KINDS, MINT, PALE, RARITY, WHITE,
                                 batches, dates, stamp, width, wrap)


def percent(rate):
    return f'{(Decimal(str(rate)) * 100).normalize():f}%' if rate is not None else ''


def recruitment_zone(sheet):
    region = REGIONS[sheet.region]
    return region, int(region.tz.utcoffset(None).total_seconds() / 3600)


def guaranteed_lineup(pool):
    # The approved four-card ticket layout displays the whole lineup in the
    # showcase. It is independent of notices and never changes pickup flags.
    size = pool.pool_size
    return bool(pool.category == 'ticket' and pool.limited and pool.ticket_id
                and len(pool.draws) == 1 and pool.draws[0].count == pool.draws[0].price == 1
                and size and size.all_ssr and size.members == 2 and size.total == len(pool.prizes) == 4
                and not pool.items and 'pickup_cards' in pool.available_relations and not pool.pickup_cards)


def identity(c, pool, schedule, cy, detail, region):
    x = 13 if detail else 177
    size = 12.5 if detail else 10.5
    ident = f'#{pool.id}'
    c.text(x, cy, ident, size + 1.4, BLUE, space=53)
    x += min(53, width(ident, size + 1.4)) + 10
    category = CATEGORY.get(pool.category, '')
    c.text(x, cy, category, size, PALE, space=65)
    if pool.limited:
        c.text(x + min(65, width(category, size)) + 8, cy, '限定', size, '#e6c9ff')
    state = {'时间窗内': '开放中', '尚未开始': '未开始', '已结束': '已结束'}.get(schedule.status, '')
    if state == '开放中':
        w = 53 if detail else 44
        h = 9 if detail else 8
        c.polygon([(377-w, cy-h), (372, cy-h), (377, cy), (372, cy+h), (377-w, cy+h)],
                  '#25495c', '#4fa7aa')
        c.text(375-w/2, cy, state, size, MINT, align='m')
    elif state:
        c.text(377, cy, state, size, PALE, align='r')
    if detail:
        window = pool.notice or pool
        zone = f'{region.label} {region.zone_label}' if window.start_at is not None or window.end_at is not None else region.label
        c.text(314 if state else 377, cy, zone, size, PALE, align='r', space=116)


def pickup_strips(pool, faces):
    """Fit full card frames under each listing, preserving member/SNAP proportions."""
    rows = []
    for ref in sorted(set(pool.pickup_cards)):
        face = faces.get(ref) or CardFace(ref.resource_type, ref.id, '', '', None, None)
        w = 35 if ref.resource_type == 2 else 82
        if not rows or sum(size + 5 for _, size in rows[-1]) + w > 338:
            rows.append([])
        rows[-1].append((face, w))
    return rows


def directory(c, view):
    sheet = view.gacha_sheet
    region, offset = recruitment_zone(sheet)
    y = c.directory(sheet.heading, f'{len(sheet.records)} 池', f'{region.label} {region.zone_label}',
                    date_label=sheet.date_label)
    faces = {CardRef(f.kind, f.id): f for f in sheet.cards}
    for pool, row in zip(sheet.records, view.rows, strict=True):
        lines = wrap(pool.title, 200, 13.5)
        window = [(k, v) for k, v in zip(('开始', '结束'), dates(pool, offset)) if v]
        body = 18 + 18.4 * len(lines) + 18.6 * len(window) + (5 if window else 0)
        strips = pickup_strips(pool, faces)
        main_h = max(65, body) + 22
        h = main_h + 51 * len(strips)
        opened = row.schedule.status == '时间窗内'
        c.gradient(0, y, 390, h, '#22304e' if opened else '#22213d', '#1b213b' if opened else '#1d1d35')
        c.picture(pool.image_url, 13, y + main_h/2 - 32.5, 152, 65, '暂无图像')
        for j, strip in enumerate(strips):
            x = (390 - sum(w + 5 for _, w in strip) - 16)/2
            py = y + main_h - 5 + 51*j
            c.text(x, py + 23, 'UP', 11, MINT)
            x += 21
            for face, w in strip:
                c.card(face, x, py, w, 46)
                x += w + 5
        cy = y + (main_h-body)/2 + 8
        identity(c, pool, row.schedule, cy, False, region)
        for line in lines:
            cy += 18.4
            c.text(177, cy+3, line, 13.5, space=200)
        for k, v in window:
            cy += 18.6
            c.text(177, cy+6, k, 10.8, PALE, False)
            c.text(209, cy+6, v, 12, WHITE, False)
        y += h
        c.line(13, y, 377)
    return y


def short_title(pool):
    name = pool.title
    if pool.ticket_sale or any(o.currency_type == 1 and o.reward_id == pool.ticket_id for o in pool.offers):
        name = name.replace(' SP贴纸交换所招募券专用 ', ' ')
        name = name.replace('SSR', 'SSR ').replace('限定SSR', '限定 SSR')
    return name


def header(c, pool, schedule, region, date_label=''):
    c.gradient(0, 0, 390, 36, '#263f6f', '#3b3256')
    c.stripes(0, 0, 390, 36)
    c.line(0, 36, 390, '#6994ac')
    identity(c, pool, schedule, 18, True, region)
    c.gradient(0, 37, 390, 168, '#323450', '#211f39', True)
    c.picture(pool.image_url, 13, 46, 364, 156, '暂无图像')
    title = short_title(pool) + (f'  {date_label}' if date_label else '')
    frequency = ''
    if pool.category in ('pass', 'ad') and len(pool.draws) == 1:
        d = pool.draws[0]
        cycle = {2: '每日', 3: '每周', 4: '每月'}.get(d.reset_type)
        if d.limit and cycle:
            frequency = f'{cycle} {d.limit} 抽' if d.count == 1 else f'{cycle} {d.limit} 次，每次 {d.count} 抽'
    space = 364 - (width(frequency, 14) + 9 if frequency else 0)
    size = 17 if width(title, 19.5) > space else 19.5
    c.text(377, 225, frequency, 14, PALE, align='r')
    y = 213
    for line in wrap(title, space, size):
        c.text(13, y + 12, line, size, space=space)
        y += 25
    y += 12
    c.line(13, y, 377)
    return y


def two_dates(c, y, labels, values):
    cells = [(name, value) for name, value in zip(labels, values) if value]
    if not cells:
        return y
    for i, (name, value) in enumerate(cells):
        left = 13 + 187 * i
        if i:
            c.rect(198, y+6, .5, 37, '#454763')
        c.text(left, y+13, name, 12, PALE, False)
        c.text(left, y+33, value, 14.6)
    return y + 46


def period(c, y, label, window):
    if not any(window):
        return y
    c.text(19, y+12, label, 12.8, PALE)
    if all(window):
        c.text(64, y+12, window[0], 13.3)
        c.text(218, y+12, '—', 12, PALE, align='m')
        c.text(371, y+12, window[1], 13.3, align='r')
    else:
        value = '开始 ' + window[0] if window[0] else '截止 ' + window[1]
        c.text(64, y+12, value, 13.3)
    return y+24


def limit(offer, many=False):
    if not offer.limit:
        return '不限'
    cycle = {1: '', 2: '每日', 3: '每周', 4: '每月'}.get(offer.reset_type, '')
    return f'{cycle}{"各 " if many else ""}{offer.limit} 次'


def ticket(c, pool, events, y, offset):
    deals = [p for p in pool.offers if p.currency_type == 1 and p.reward_id == pool.ticket_id]
    if pool.ticket_from_event and pool.ticket_obtain_until:
        c.gradient(13, y, 364, 42, '#2a3459', '#24233f')
        c.picture(pool.ticket_image, 25, y+4, 42, 34)
        if pool.ticket_reward_count is not None:
            c.text(73, y+21, f'{pool.ticket_reward_count} 张', 14, space=80)
        if len(events) == 1 and (events[0].notice or events[0]).end_at == pool.ticket_obtain_until:
            event = events[0]
            label = '演出试炼' if event.event_type_id == TRIAL_EVENT else '活动'
            c.text(367, y+21, f'第 {event.id} 期{label}', 13, PALE, align='r', space=210)
        return two_dates(c, y+42, ('活动结束', '活动券截止'), (stamp(pool.ticket_obtain_until, offset), dates(pool, offset)[1]))
    if pool.ticket_sale:
        name = short_title(pool).removesuffix('招募') + '礼包'
        lines = wrap(name, 289, 13.1)
        h = max(48, 20 * len(lines) + 12)
        c.gradient(13, y, 364, h, '#2a3459', '#24233f')
        c.picture(pool.ticket_image, 22, y+h/2-20, 45, 40)
        for i, line in enumerate(lines):
            c.text(79, y+h/2+(i-(len(lines)-1)/2)*20, line, 13.1, space=289)
        y = period(c, y+h+4, '销售', dates(pool.ticket_sale, offset))
    for deal in deals:
        c.gradient(13, y, 364, 48, '#2a3459', '#24233f')
        c.picture(pool.ticket_image, 22, y+4, 45, 40)
        if len(pool.draws) == 1:
            d = pool.draws[0]
            c.text(73, y+24, f'{d.price} 券 {d.count} 抽', 12.7, space=57)
        c.picture('gacha/assets/sp.png', 135, y+15, 18, 18, static=True)
        c.text(158, y+24, 'SP 贴纸交换所', 13)
        c.text(304, y+24, f'{deal.cost} 枚', 14.2, align='r', space=57)
        label = ('限换 ' + limit(deal)) if deal.limit else '不限次'
        c.text(367, y+24, label, 12.7, PALE, align='r', space=58)
        y = period(c, y+52, '兑换', dates(deal, offset))
    if deals or pool.ticket_sale:
        return period(c, y, '用券', dates(pool, offset))
    return two_dates(c, y, ('开始', '结束'), dates(pool, offset))


def grade(c, rarity, x, cy, size=23):
    label = RARITY.get(rarity, f'#{rarity}')
    if label in ('R', 'SR', 'SSR'):
        c.picture(f'gacha/assets/game/RarityIconCenter_{label}.png', x-size*.71, cy-size/2,
                  size*1.42, size, label, static=True)
    else:
        c.text(x, cy, label, 12, BLUE, align='m', space=size*1.4)


def showcase(c, y, prizes, faces, *, with_rates, actual):
    if not prizes:
        return y
    groups = defaultdict(list)
    for p in prizes:
        groups[p.card.resource_type, p.rarity, p.rate if with_rates else None].append(p)
    y = c.title(y+3, 'UP 卡', size=17.3)
    both = len(groups) == 2 and len({key[0] for key in groups}) == 2
    end = y
    for (kind, rarity, rate), items in sorted(groups.items(), key=lambda it: (it[0][0], -it[0][1], -(it[0][2] or 0))):
        left = 266 if both and kind == 3 else 18
        w = (232 if kind == 2 else 106) if both else 354
        n = 1 if both and kind == 3 else 2
        card_w = (w - (n-1)*9) / n
        if not both and kind == 2:
            card_w = 137
        card_h = card_w * (298/228 if kind == 2 else 182/324)
        lines = [(p, wrap(faces[p.card].title, card_w, 12.4)) for p in items]
        rows = list(batches(lines, n))
        label_h = 53 if rate is not None and both else 32
        heights = [card_h + 8 + 16 * max(len(t) for _, t in row) for row in rows]
        if both and len(items) == 2 and kind == 3:
            heights[0] += 2
        top = y if both else end
        h = label_h + sum(heights) + 9
        lo = left - (8 if both and kind == 3 else 18)
        bg = (132 if kind == 3 else 258) if both else 390
        mid = '#354771' if kind == 3 else '#52416f'
        c.gradient(lo, top, bg, h/2, BASE, mid, True)
        c.gradient(lo, top+h/2, bg, h/2, mid, '#21213b', True)
        if both and kind == 3:
            c.rect(lo, top+2, .6, h-15, '#515572')
        cx = left+w/2 if both else left+(43 if actual else 21)
        if actual:
            grade(c, rarity, cx-23, top+12, 19)
        c.text(cx+(13 if actual else 0), top+12, KINDS[kind], 13.3, align='m')
        if rate is not None:
            c.text(cx if both else left + w, top+(34 if both else 12),
                   '每张 ' + percent(rate), 14, PALE, align='m' if both else 'r', space=w)
        row_y = top + label_h
        for row, rh in zip(rows, heights):
            for j, (p, captions) in enumerate(row):
                x = left + (j+.5)*w/len(row) - card_w/2
                c.card(faces[p.card], x, row_y, card_w, card_h)
                for k, text in enumerate(captions):
                    c.text(x+card_w/2, row_y+card_h+12+16*k, text, 12.4, align='m', space=card_w)
            row_y += rh
        end = max(end, top+h)
    return end + 12


def grid(c, y, cards, n):
    gap = 10
    w = (354 - (n-1)*gap) / n
    h = w * (298/228 if cards[0].kind == 2 else 182/324)
    for row in batches(cards, n):
        x = (390 - len(row)*(w+gap) + gap) / 2
        for item in row:
            c.card(item, x, y, w, h)
            x += w+gap
        y += h + 9
    return y


def lineup(c, y, pool, faces, show_all):
    four = guaranteed_lineup(pool)
    ordered = sorted(pool.prizes, key=lambda p: p.card)
    picks = [p for p in ordered if four or p.card in pool.pickup_cards]
    y = showcase(c, y, picks, faces, with_rates=pool.category != 'ticket', actual=not four)
    if not show_all:
        return y
    others = defaultdict(list)
    for p in ordered:
        if p not in picks and p.card in faces:
            others[p.card.resource_type, p.rarity].append(faces[p.card])
    for (kind, rarity), cards in sorted(others.items()):
        title = ('其他 ' if picks else '') + RARITY.get(rarity, str(rarity)) + ' ' + KINDS[kind]
        y = c.title(y+3, title, f'{len(cards)} 张', height=45)
        y = grid(c, y, cards, 6 if kind == 2 else 4)
    return y


def composition(c, y, pool):
    rates = {(r.resource_type, r.rarity): r for r in pool.rates if r.resource_type in KINDS}
    if not rates or (pool.category == 'ticket' and pool.pool_size and pool.pool_size.all_ssr):
        return y
    hint = percent(Decimal(sum(r.weight for r in rates.values()))/10000) if pool.items and pool.category != 'ticket' else ''
    rarities = sorted({k[1] for k in rates})
    tens = [d for d in pool.draws if d.count == 10]
    minimum = (tens and pool.pickup_cards and '10回目は確定枠' in pool.slot_rule
               and all(d.guarantee_count == 1 and d.guarantee_rarity == 3 and d.guarantee_type in (1, 4)
                       for d in tens))
    h = 79 + 30 * len(rarities) + (30 if minimum else 0)
    c.gradient(0, y+6, 390, h, '#212642', BASE)
    y = c.title(y+6, '卡牌' if pool.items else '全池构成', hint, height=43)
    for i, (kind, name) in enumerate(KINDS.items()):
        x = 77 + i * 149
        c.polygon([(x+6, y), (x+144, y), (x+138, y+25), (x, y+25)], '#364e7d' if i == 0 else '#504276')
        c.text(x+72, y+12.5, name, 13.6, align='m')
    y += 29
    for index, rarity in enumerate(rarities):
        if index % 2 == 0:
            c.rect(18, y, 354, 30, '#25263f')
        grade(c, rarity, 46, y+15)
        c.rect(224, y, .5, 30, '#42455d')
        for i, kind in enumerate(KINDS):
            entry = rates.get((kind, rarity))
            if not entry:
                continue
            x = 149 + 149*i
            if pool.category == 'ticket':
                c.text(x, y+15, f'{entry.count} 张', 14.4, align='m')
            else:
                c.text(x-15, y+15, f'{entry.count} 张', 13.5, PALE, False, 'r', 59)
                c.text(x+55, y+15, percent(Decimal(entry.weight)/10000), 15, align='r', space=65)
        y += 30
    if minimum:
        c.text(116, y+15, '十连第 10 抽', 13, PALE)
        grade(c, 3, 218, y+15, 19)
        c.text(234, y+15, '及以上', 13, PALE)
        y += 30
    return y + 15


def items(c, y, pool):
    rewards = sorted(pool.items, key=lambda p: -p.id)
    if not rewards:
        return y
    names = {'メンバーEXP': '成员经验', 'スナップEXP': '留影经验', 'コイン': '金币'}
    odds = pool.category != 'ticket'
    same = odds and len(rewards) > 1 and rewards[0].rate is not None and all(p.rate == rewards[0].rate for p in rewards)
    totals = [r.weight for r in pool.rates if r.resource_type == 1]
    hint = '每种 ' + percent(rewards[0].rate) + '   ' if same else ''
    if totals and odds:
        hint += percent(Decimal(sum(totals))/10000)
    y = c.title(y+5, '道具', hint, height=44)
    for row in batches(rewards, 3):
        h = 0
        for index, prize in enumerate(row):
            x = 18+(index+.5)*354/len(row)
            c.picture(prize.image_url, x-29, y+2, 58, 58, '暂无图像')
            lines = wrap(names.get(prize.title, prize.title) or f'#{prize.id}', 113, 13.4)
            lines.append(f'×{prize.count}')
            if odds and not same and prize.rate is not None:
                lines.append(percent(prize.rate))
            for j, value in enumerate(lines):
                c.text(x, y+75+j*22, value, 13.4, space=113, align='m')
            h = max(h, 74+len(lines)*22)
        y += h
    return y


def price_bar(c, y, name, price='单价', cap='限换', violet=False, logo=False):
    c.rect(18, y, 354, 29, '#302b4c' if violet else '#252e4c')
    c.polygon([(18, y), (220, y), (212, y+29), (18, y+29)], '#554979' if violet else '#345583')
    c.rect(18, y, 1.8, 29, '#d3b7ff' if violet else '#a4eaff')
    if logo:
        c.picture('gacha/assets/sp.png', 31, y+5, 19, 19, static=True)
    c.text(56 if logo else 31, y+14.5, name, 13.2, space=150)
    c.text(296, y+14.5, price, 13, PALE, align='r', space=74)
    c.text(337, y+14.5, cap, 13, PALE, align='m', space=66)
    return y+29


def price(c, cy, offer, many=False):
    unit = '点' if offer.currency_type == 7 else '枚'
    c.text(296, cy, f'{offer.cost} {unit}', 15.3, align='r', space=69)
    c.text(337, cy, limit(offer, many), 13, PALE, align='m', space=66)


def use_by(c, y, value):
    if value:
        c.text(20, y+17, '用券截止', 12.8, PALE)
        c.text(370, y+17, value, 13.4, align='r')
        return y + 35
    return y


def coupons(c, y, offers, tickets, offset):
    y = price_bar(c, y, 'SP 贴纸', violet=True, logo=True)
    links = []
    for offer in offers:
        pools = [t for t in tickets if t.ticket_id == offer.reward_id and offer.ticket_pool_id in (None, t.id)]
        links.extend((offer, t) for t in pools or (None,))
    ends = {dates(t, offset)[1] if t else '' for _, t in links}
    for offer, t in links:
        title = (t.title.split(' SP贴纸交换所招募券专用 ')[-1].removesuffix('招募').replace('SSR', 'SSR ')
                 if t else offer.title)
        if offer.quantity > 1:
            title += f' ×{offer.quantity}'
        lines = wrap(title, 117, 12.3)
        h = max(54, 17*len(lines)+11)
        cy = y + h/2
        c.picture(offer.image_url or (t.ticket_image if t else ''), 23, cy-22, 46, 44)
        c.text(74, cy, f'#{t.id}' if t else '券', 12.4, BLUE, space=32)
        for i, text in enumerate(lines):
            c.text(108, cy+(i-(len(lines)-1)/2)*17, text, 12.3, space=117)
        price(c, cy, offer)
        y += h
        c.line(18, y, 372)
        if len(ends) > 1 and t:
            y = use_by(c, y, dates(t, offset)[1])
    return use_by(c, y, ends.pop()) if len(ends) == 1 else y


def points(c, y, offers, faces, compact):
    groups = defaultdict(list)
    for item in offers:
        card = faces.get(CardRef(item.reward_type, item.reward_id))
        key = (item.reward_type, item.cost, item.limit, item.reset_type, item.quantity,
               card.rarity if card else None, item.reward_id if item.reward_type == 17 else None)
        groups[key].append(item)
    if not compact:
        y = price_bar(c, y, '招募点数')
    for key, values in groups.items():
        kind, cost, _, _, quantity, rarity, _ = key
        batch = f' ×{quantity}' if quantity != 1 else ''
        if kind == 17:
            offer = values[0]
            c.picture(offer.image_url, 23, y+3, 47, 40)
            c.text(74, y+23, f'#{offer.reward_id} 装饰贴纸{batch}', 12.5, PALE, space=145)
            price(c, y+23, offer)
            y += 46
        else:
            cards = [faces[CardRef(kind, p.reward_id)] for p in sorted(values, key=lambda o: o.reward_id)]
            if compact:
                name = ' '.join(filter(None, (RARITY.get(rarity), KINDS[kind]+batch)))
                y = price_bar(c, y, name, f'{cost} 点', limit(values[0], len(cards)>1), violet=kind == 3)
                y = grid(c, y+10, cards, 5) + 8
                continue
            w, h = (55, 72) if kind == 2 else (88, 49)
            for pair in batches(cards, 2):
                x = 120 - (len(pair)*w + (len(pair)-1)*10)/2
                for item in pair:
                    c.card(item, x, y+6, w, h)
                    x += w + 10
                price(c, y+6+h/2, values[0], len(pair)>1)
                y += h+13
                if batch:
                    c.text(120, y+5, batch, 11, align='m')
                    y += 16
        c.line(18, y, 372)
    return y


def exchange(c, y, sheet, faces, offset):
    pool = sheet.records[0]
    shops = defaultdict(list)
    for offer in pool.offers:
        if pool.category == 'ticket' and not pool.ticket_from_event and offer.reward_id == pool.ticket_id:
            continue
        shops[offer.currency_type, offer.shop_id, dates(offer, offset)].append(offer)
    if not shops:
        return y
    ends = {period[1] for _, _, period in shops}
    compact = (all(k == 7 and all(v.reward_type in KINDS for v in values)
                   for (k, _, _), values in shops.items())
               and (not pool.pickup_cards or len(pool.offers) > 4))
    hint = '截止 ' + next(iter(ends)) if len(ends) == 1 and '' not in ends else ''
    y = c.title(y+9, '招募点数兑换' if compact else '兑换', hint, height=44)
    for (kind, _, period), offers in shops.items():
        if len(ends) > 1 and period[1]:
            c.text(371, y+12, '截止 '+period[1], 12.5, PALE, align='r')
            y += 25
        if kind == 7:
            y = points(c, y, offers, faces, compact)
        else:
            y = coupons(c, y, offers, sheet.tickets, offset)
        y += 9
    return y


def related(c, y, events, offset):
    if not events:
        return y
    y = c.title(y, '关联活动')
    for event in events:
        lines = wrap(f'#{event.id}  {event.title}', 199, 13.3)
        window = [(k, v) for k, v in zip(('开始', '结束'), dates(event, offset)) if v]
        h = max(64, 19*len(lines)+22*len(window))
        c.picture(event.image_url, 18, y+h/2-31, 142, 62, '暂无图像')
        for i, line in enumerate(lines):
            c.text(173, y+10+i*19, line, 13.3, space=199)
        for i, (term, value) in enumerate(window):
            cy = y+len(lines)*19+14+i*21
            c.text(173, cy, term, 12, PALE, False)
            c.text(218, cy, value, 13.2)
        y += h+10
    return y


def layout(c, view):
    if view.layout == 'list':
        return directory(c, view)
    sheet = view.gacha_sheet
    pool = sheet.records[0]
    faces = {CardRef(f.kind, f.id): f for f in sheet.cards}
    for p in pool.prizes:
        ref = p.card
        if sheet.show_all or ref in pool.pickup_cards:
            faces.setdefault(ref, CardFace(ref.resource_type, ref.id, '', '', p.rarity, None))
    for p in pool.offers:
        if p.reward_type in KINDS:
            ref = CardRef(p.reward_type, p.reward_id)
            faces.setdefault(ref, CardFace(ref.resource_type, ref.id, '', p.image_url, None, None))
    region, offset = recruitment_zone(sheet)
    y = header(c, pool, view.rows[0].schedule, region, sheet.date_label)
    y = ticket(c, pool, sheet.events, y, offset)
    y = lineup(c, y, pool, faces, sheet.show_all)
    y = composition(c, y, pool)
    y = items(c, y, pool)
    y = exchange(c, y, sheet, faces, offset)
    if pool.category != 'ticket' or pool.ticket_from_event:
        y = related(c, y, sheet.events, offset)
    return y + 13
