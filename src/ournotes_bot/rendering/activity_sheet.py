"""Activity directory and details. Curves and targets belong to this event only."""
from collections import defaultdict
import math

from ..domain.info_catalog import CHALLENGE_EVENT, TRIAL_EVENT
from ..query.contracts.info import CardFace
from .event_gacha_layout import (BLUE, CATEGORY, KINDS, LINE, MINT, PALE, TYPES, WHITE,
                                 batches, stamp, width, wrap)


def mode(record):
    if not record:
        return ''
    return {CHALLENGE_EVENT: '挑战演出', TRIAL_EVENT: '演出试炼'}.get(record.event_type_id, '')


def status(schedule):
    if schedule.stale:
        return ''
    return {'时间窗内': '进行中', '进行中': '进行中', '已结束': '已结束', '已结束（结果公示）': '已结束',
            '尚未开始': '未开始', '未开始': '未开始', '结算中': '结算中'}.get(schedule.status, '')


def zone(sheet):
    return f'UTC{sheet.offset:+d}' if sheet.offset else 'UTC'


def times(schedule):
    return tuple(value[:16].replace('-', '/') if value[:4].isdigit() else ''
                 for value in (schedule.start, schedule.end))


def facts(record, group):
    return tuple(f for section in record.details if section.name == group for f in section.facts)


def face(fact):
    return CardFace(*fact.reference, fact.title, fact.image_url, fact.card_rarity, fact.card_attribute)


def last_bonus(fact):
    benefit = '活动 PT 加成' if fact.bonus_constraint == 2 else '徽章加成'
    values = {tiers[-1] for kind, tiers in fact.bonus_tiers if kind.replace('活动道具', '徽章') == benefit}
    return values.pop() if fact.simple_target and len(values) == 1 else None


def shared_targets(record):
    groups = {}
    for f in facts(record, '加成'):
        if f.reference or not f.simple_target:
            continue
        if f.bonus_attribute:
            target = f.bonus_attribute
        elif f.bonus_band_names or f.bonus_character_names:
            target = (f.image_url, (f.bonus_band_names or f.bonus_character_names)[0])
        else:
            continue
        items = groups.setdefault((bool(f.bonus_attribute), last_bonus(f)), [])
        if target not in items:
            items.append(target)
    return sorted(groups.items(), key=lambda pair: pair[0][0])


def boost(c, record, y):
    groups = shared_targets(record)
    if not groups:
        return 0
    # Extra targets wrap under the banner. Keep each displayed rate next to its own set.
    x = 14
    for (color, rate), items in groups:
        text = f'+{rate:g}%' if rate is not None else ''
        unit = (14 if len(items) > 1 else 22) if color else (31 if len(items) > 1 else 54)
        size = 10 if sum(len(v) for _, v in groups) > 3 else 11.5
        label = width(text, size) + 4
        if x > 14 and x + unit * len(items) + label > 182:
            y += 23
            x = 14
        for item in items:
            if x + unit + label > 183:
                y += 23
                x = 14
            if c and color:
                c.attr(item, x, y + 11, unit - 1)
            elif c:
                c.picture(item[0], x, y, unit - 1, 23, item[1])
            x += unit
        if c:
            c.text(x + 2, y + 11, text, size, BLUE)
        x += label + (2 if size == 10 else 13)
    return y + 23


def list_cards(c, record, y):
    groups = {}
    by_id = {f.reference: f for f in facts(record, '加成') if f.reference}
    for f in facts(record, '奖励'):
        if f.reference:
            by_id.setdefault(f.reference, f)
    for label, cards in (('当期精选', record.featured_cards), ('PT', record.pt_cards), ('徽章兑换', record.exchange_cards)):
        for ref in cards:
            key = ref.resource_type, ref.id
            fact = by_id.get(key)
            item = face(fact) if fact else CardFace(*key, '', '', None, None)
            groups.setdefault((label, last_bonus(fact) if fact else None), []).append(item)
    x = 13
    for (label, bonus), cards in groups.items():
        title = label + (f' +{bonus:g}%' if bonus is not None else '')
        for line in batches(cards, 4):
            group_width = max(width(title, 9.6), sum(42 if i.kind == 2 else 79 for i in line) - 4)
            if x + group_width > 378:
                x = 13
                y += 74
            c.text(x, y + 7, title, 9.6, PALE)
            if group_width - width(title, 9.6) > 18:
                c.line(x + width(title, 9.6) + 6, y + 7, x + group_width)
            left = x
            for item in line:
                w, h = (38, 51) if item.kind == 2 else (75, 42)
                c.card(item, x, y + 70 - h, w, h)
                x += w + 4
            x = left + group_width + 7
    return y + (70 if groups else 0)


def directory(c, view):
    sheet = view.activity_sheet
    heading = view.title.split(' · ')[-1].removesuffix('列表')
    y = c.directory(heading, f'{len(sheet.records)} 期', date_label=sheet.date_label)
    for r, row in zip(sheet.records, view.rows, strict=True):
        schedule = row.schedule
        state = status(schedule)
        lines = wrap(r.title, 185, 14)
        art_end = boost(None, r, y + 83) or y + 83
        bottom = max(art_end, y + 88 + len(lines) * 19) + 4
        c.gradient(0, y, 390, bottom - y + 83, '#21314c' if state == '进行中' else '#22213e',
                   '#1b283f' if state == '进行中' else '#1e1d37')
        c.picture(r.image_url, 13, y + 10, 167, 71, '暂无图像')
        boost(c, r, y + 83)
        number = f'#{r.id}'
        c.text(192, y + 20, number, 12, BLUE, space=40)
        c.text(198 + min(40, width(number, 12)), y + 20, mode(r), 10.8, PALE, space=43)
        c.text(338, y + 20, f'{sheet.server} {zone(sheet)}', 10, PALE, align='r', space=93)
        c.text(377, y + 20, state, 10.6, MINT if state == '进行中' else PALE, align='r')
        for i, name in enumerate(lines):
            c.text(192, y + 44 + i * 19, name, 14, space=185)
        for i, (k, t) in enumerate(zip(('开始', '结束'), times(schedule))):
            cy = bottom - 39 + i * 22
            c.text(192, cy, k, 11, PALE, False)
            c.text(377, cy, t or '时间未知', 13, align='r')
        y = list_cards(c, r, bottom) + 13
        c.line(13, y, 377, '#43435d')
    return y + 3


def header(c, view, record):
    sheet = view.activity_sheet
    schedule = view.rows[0].schedule
    title = record.title if record else view.title
    lines = wrap(title + (f'  {sheet.date_label}' if sheet.date_label else ''), 364, 19)
    h = 222 + 25 * len(lines)
    c.gradient(0, 0, 390, h, '#2a335a', '#19192f', True)
    c.picture(view.hero_url, 36, 14, 318, 137, '暂无图像')
    for i, line in enumerate(lines):
        c.text(13, 173 + i * 25, line, 19, space=364)
    c.text(13, h - 44, mode(record), 12.5, BLUE)
    c.text(83, h - 44, '#' + schedule.identity.split()[-1], 12, BLUE, space=106)
    region = f'{sheet.server} {zone(sheet)}'
    c.text(13, h - 24, region, 11, PALE)
    state = status(schedule) if sheet.has_status and not sheet.stale else ''
    c.text(22 + width(region, 11), h - 24, state, 11.5, MINT if state == '进行中' else PALE)
    for i, (label, value) in enumerate(zip(('活动开始', '活动结束'), times(schedule))):
        c.text(208, h - 44 + i * 20, label, 11.2, PALE, False)
        c.text(377, h - 44 + i * 20, value or '时间未知', 13.3, align='r', space=117)
    c.line(13, h, 377)
    return h


def curves(record):
    columns = {}
    for f in facts(record, '加成'):
        lane = f.bonus_constraint
        expected = {'活动 PT 加成', '战力加成'} if lane == 2 else {'徽章加成', '战力加成'}
        entries = [(label.replace('活动道具', '徽章'), tiers) for label, tiers in f.bonus_tiers]
        normal = (lane in KINDS and len(entries) == 2 and {label for label, _ in entries} == expected
                  and entries[0][1] == entries[1][1] and None not in entries[0][1] and f.simple_target)
        if normal:
            axis = 'card' if f.reference else f.group
            key = axis, entries[0][1]
            columns.setdefault(key, defaultdict(list))[lane].append(f)
        else:
            # Split ambiguous combinations and unequal benefit/power curves instead of averaging.
            for label, tiers in entries:
                key = (len(columns), label), tiers
                columns[key] = {lane: [f]}
    order = {'card': 0, '指定乐队': 1, '指定角色': 2, '指定属性': 3}
    return sorted(columns.items(), key=lambda p: (order.get(p[0][0], 4), -(p[0][1][-1] or 0)))


def shared_column(axis, slots, kinds):
    return (isinstance(axis, str) and axis != 'card' and len(slots) == len(kinds) and
            len({tuple((f.bonus_attribute, f.bonus_band_names, f.bonus_character_names)
                       for f in items) for items in slots.values()}) == 1)


def target_box(c, items, x, y, w, h, *, caption=''):
    if caption:
        c.text(x + w / 2, y + 7, caption, 9, BLUE, align='m', space=w - 3)
        y += 14
        h -= 14
    if not items:
        return
    if not items[0].simple_target:
        c.text(x + w / 2, y + h / 2, items[0].title, 11, align='m', space=w - 4)
        return
    if len(items) > 1 and all(f.bonus_attribute for f in items):
        step = min(23, (h - 4) / len(items))
        for i, f in enumerate(items):
            cy = y + h / 2 + (i - (len(items) - 1) / 2) * step
            c.attr(f.bonus_attribute, x + w / 2 - 21, cy, 16)
            c.text(x + w / 2, cy, TYPES[f.bonus_attribute] + '色', 10.5)
        return
    n = 1 if not items[0].reference and h >= 34 * len(items) else 2
    rows = math.ceil(len(items) / n)
    for i, pair in enumerate(batches(items, n)):
        cy = y + h / rows * (i + .5)
        cell = w / len(pair)
        for j, f in enumerate(pair):
            cx = x + cell * (j + .5)
            if f.reference:
                ratio = .75 if f.reference[0] == 2 else 1.78
                height = min(42 if ratio < 1 else 29, h / rows - 2, (cell - 3) / ratio)
                c.card(face(f), cx - height * ratio / 2, cy - height / 2, height * ratio, height)
            elif f.bonus_attribute:
                c.attr(f.bonus_attribute, cx - 11.5, cy - 8, 23)
                c.text(cx, cy + 15, TYPES[f.bonus_attribute] + '色', 10.5, align='m')
            else:
                name = (f.bonus_band_names or f.bonus_character_names or (f.title,))[0]
                c.picture(f.image_url, cx - cell * .44, cy - 17, cell * .88, 34, name)


def bonuses(c, record, y):
    cols = curves(record)
    if not cols:
        return y
    y = c.title(y, '活动加成', left=13, height=42)
    for group in batches(cols, 4):
        kinds = list(dict.fromkeys(k for _, slots in group for k in slots))
        weights = []
        heights = {}
        for (axis, _), slots in group:
            count = max(map(len, slots.values()))
            weights.append(18 if axis == 'card' and count > 1 else 8 if axis == '指定属性' else 10)
            for kind, items in slots.items():
                required = (46 if kind == 2 or axis != 'card' else 37) * math.ceil(len(items) / 2)
                if axis == '指定属性' and shared_column(axis, slots, kinds):
                    required = max(46, math.ceil((23 * len(items) + 4) / len(kinds)))
                heights[kind] = max(heights.get(kind, 0), required + (14 if isinstance(axis, tuple) else 0))
        h = sum(heights.values()) + 6
        c.gradient(13, y, 364, h, '#314372', '#383457')
        top = y + 3
        for kind in kinds:
            cy = top + heights[kind] / 2
            c.text(20, cy - 8, KINDS.get(kind, '加成'), 12.5)
            hint = 'PT、战力' if kind == 2 else '徽章、战力' if kind == 3 else ''
            c.text(20, cy + 10, hint, 10, PALE, False)
            top += heights[kind]
        x = 78
        edges = [13, x]
        for ((axis, _), slots), weight in zip(group, weights):
            w = 299 * weight / sum(weights)
            if axis in ('指定属性', '指定乐队', '指定角色'):
                c.stripes(x, y, w, h)
            c.rect(x, y + 6, .45, h - 12, '#596084')
            if shared_column(axis, slots, kinds):
                target_box(c, slots[kinds[0]], x, y, w, h)
            else:
                top = y + 3
                for k in kinds:
                    target_box(c, slots.get(k, []), x, top, w, heights[k],
                               caption=axis[1] if k in slots and isinstance(axis, tuple) else '')
                    top += heights[k]
            x += w
            edges.append(x)
        y += h
        for tier in range(5):
            bg = ('#204454', '#23374f') if tier == 4 else ('#252741', '#21223b')
            values = [f'{tier+1} 档'] + ['未知' if tiers[tier] is None else f'+{tiers[tier]:g}%'
                                         for (_, tiers), _ in group]
            for i, value in enumerate(values):
                left, right = edges[i:i + 2]
                c.rect(left, y, right - left, 25, bg[i % 2])
                c.text((left + right) / 2, y + 12.5, value, 12.6 if i else 11.2,
                       MINT if tier == 4 else WHITE, bool(i), 'm', right - left - 3)
            c.line(13, y, 377)
            if tier == 4:
                c.rect(13, y, 1.4, 25, MINT)
            y += 25
        y += 3
    return y


def rewards(c, r, y):
    by_id = {f.reference: f for f in facts(r, '加成') if f.reference}
    groups = {}
    for label, cards in (('累计 PT', r.pt_cards), ('徽章兑换', r.exchange_cards)):
        for ref in cards:
            key = ref.resource_type, ref.id
            groups.setdefault(label, {})[key] = by_id.get(key)
    for f in facts(r, '奖励'):
        if not f.preview or f.group == '活动称号':
            continue
        name = '累计 PT' if f.reward_pt is not None else '徽章兑换' if f.reward_label == '兑换' else f.group
        entries = groups.setdefault(name, {})
        key = f.reference or (f.title, f.image_url)
        if not entries.get(key):
            entries[key] = f
    if not groups:
        return y
    y = c.title(y, '活动奖励', left=13, height=42)
    x = 13
    for label, group in groups.items():
        items = list(group.items())
        columns = 3 if all(k[0] != 3 for k, _ in items) else 2
        for row in batches(items, columns):
            widths = [43 if k[0] == 2 else 90 if k[0] == 3 else 58 for k, _ in row]
            w = max(174, sum(widths) + 87)
            if len(row) == 3:
                widths, w = [39] * 3, 187
            if x + w > 378:
                x = 13
                y += 71
            c.rect(x, y, w, 69, '#23253e')
            if x != 13:
                c.rect(x, y + 5, .55, 59, '#464862')
            c.text(x + (7 if len(row) == 3 else 15), y + 34, label, 11, PALE, space=48)
            left = x + (59 if len(row) == 3 else 64)
            for (key, f), size in zip(row, widths):
                if key[0] in KINDS:
                    item = face(f) if f else CardFace(*key, '', '', None, None)
                    h = size * 1.32 if item.kind == 2 else 51
                    c.card(item, left, y + (69 - h) / 2, size, h)
                else:
                    c.picture(f.image_url, left, y + 6, size, 57, f.title)
                left += size + (4 if len(row) == 3 else 7)
            x += w
    return y + 74


def track(c, y, name, ident, url, song=None):
    changed = song and song.regular_attribute and song.attribute and song.regular_attribute != song.attribute
    space = 116 if changed else 147
    lines = wrap(name, space, 13.4)
    h = max(69, 41 + 18 * len(lines))
    cy = y + h / 2
    c.picture(url, 13, cy - 26, 52, 52, '暂无图像')
    for i, text in enumerate(lines):
        c.text(73, cy - 10 + (i - (len(lines)-1)/2) * 18, text, 13.4, space=space)
    if ident:
        c.text(73, cy + len(lines) * 9 + 2, f'#{ident}', 10.5, PALE, False, space=space)
    if song:
        if changed:
            c.attr(song.regular_attribute, 193, cy, 17)
            c.text(217, cy, '→', 11, PALE, align='m')
        c.attr(song.attribute, 226, cy, 17)
    levels = dict(song.levels) if song else {}
    palettes = (('#52bcc8', '#456aa3'), ('#5ab77d', '#4987af'),
                ('#bead62', '#bd7d51'), ('#b16a57', '#ad3546'))
    for i, name in enumerate(('EASY', 'NORMAL', 'HARD', 'EXPERT')):
        x = 251 + i * 32.5
        level = levels.get(name)
        value = str(level) if type(level) is int and 0 < level < 100 else '未知'
        c.difficulty(x, cy, value, palettes[i])
    c.line(13, y + h, 377)
    return y + h


def linked(c, record, y, sheet):
    pools = [f for f in facts(record, '卡池') if f.group == '关联卡池']
    if not pools:
        return y
    y = c.title(y + 2, '关联卡池', zone(sheet), left=13)
    for f in pools:
        lines = wrap(f.title, 215, 12.6)
        h = 81 + 19 * len(lines)
        c.picture(f.image_url, 13, y + h / 2 - 29.5, 137, 59, '暂无图像')
        label = '  '.join(filter(None, ('#' + f.gacha_id if f.gacha_id else '', CATEGORY.get(f.gacha_category))))
        c.text(161, y + 16, label, 11.5, PALE, space=215)
        for i, line in enumerate(lines):
            c.text(161, y + 35 + i * 19, line, 12.6, space=215)
        for i, (term, value) in enumerate((('开始', f.gacha_start_at), ('结束', f.gacha_end_at))):
            cy = y + h - 36 + 18 * i
            c.text(161, cy, term, 11.2, PALE, False)
            c.text(192, cy, stamp(value, sheet.offset) or '时间未知', 12.5)
        y += h
        c.line(13, y, 377)
    return y


def layout(c, view):
    if view.layout == 'list':
        return directory(c, view)
    sheet = view.activity_sheet
    r = sheet.records[0] if sheet.records else None
    y = header(c, view, r)
    tracks = ()
    if r:
        y = bonuses(c, r, y)
        y = rewards(c, r, y)
        tracks = r.trial_songs or r.challenge_songs
    extra = [row for row in view.rows if row.kind == 'song']
    if tracks or extra:
        y = c.title(y, '试炼曲' if r and r.event_type_id == TRIAL_EVENT else '挑战曲' if tracks or not r else '关联曲',
                    left=13, height=36)
        for song in tracks:
            y = track(c, y, song.title, song.id, song.image_url, song)
        for row in extra:
            y = track(c, y, row.title, row.song_id, row.image_url)
    return (linked(c, r, y, sheet) if r else y) + 12
