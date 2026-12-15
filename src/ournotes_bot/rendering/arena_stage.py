# L3
# Input: Captured current and upcoming Arena rounds in local game time.
# Output: Single full-resolution team overview or individual stage card.
# Pos: Rendering / Arena stage.
# Effects: Packaged same-region artwork and Pillow only.
from ..domain.regions import REGIONS
from .night_board import CYAN, DIM, INK, MUTED, Sheet, stamp

_TASKS = ('原曲任务', 'COMBO', 'LUCK', 'JUST')
_COLORS = (INK, '#ffa4c9', '#ffcf85', '#89e3f3')
_ATTRIBUTES = {0:'原曲属性', 1:'红色', 2:'蓝色', 3:'绿色', 4:'黄色', 5:'紫色', 99:'全属性'}


def _media(region, key):
    prefix = '' if region == 'jp' else 'intl-'
    return 'arena/media/' + prefix + key + '.png'


def logo(c, region, band, cx, cy, w, h, name):
    if not c.mark(_media(region, f'logo-{band}'), cx, cy, w, h):
        c.text(cx, cy, name, 40, MUTED, True, 'center', w)


def _attribute(c, region, rule, cx, cy, size=48):
    attr = rule.attribute
    has_icon = attr in (2, 3) and c.mark(_media(region, f'type-{attr}'), cx-35, cy, size, size)
    c.text(cx+(size*.6 if has_icon else 0), cy, _ATTRIBUTES.get(attr, '未确认'),
           34, MUTED, False, 'center', 136)


def _period(c, region, rule, cx, cy):
    for delta, label, t in ((-26,'自',rule.start), (26,'至',rule.end)):
        c.text(cx-118, cy+delta, label, 28, DIM, align='center')
        c.text(cx-45, cy+delta, stamp(t, region, '%m/%d'), 35, MUTED, align='center')
        c.text(cx+78, cy+delta, stamp(t, region, '%H:%M'), 38, INK, True, 'center')


def _condition(c, region, rule, cx, cy, *, solo=False, size=92, pitch=92):
    uniform = len(set(rule.missions)) == 1 and rule.missions[0] in (1, 2, 3)
    for i, task in enumerate(rule.missions):
        x = cx + pitch * (i-1)
        label = _TASKS[task] if task in range(4) else '未确认'
        drawn = task in (1,2,3) and c.mark(_media(region, f'mission-{task}'), x, cy-(19 if solo else 0),
                                           size, size, _COLORS[task])
        if not drawn or (solo and not uniform):
            c.text(x, cy+(36 if drawn else 0), label, 24, MUTED, True, 'center', pitch-3)
    if solo and uniform:
        mark = _TASKS[task].lower()
        path = f'arena/wordmarks/{REGIONS[region].catalog}-{mark}.png'
        if not c.mark(path, cx, cy+size/2+5, 204, 32 if size > 80 else 28, _COLORS[task]):
            c.text(cx, cy+size/2+5, mark.upper(), 28, _COLORS[task], True, 'center')


def _header(c, view):
    region = REGIONS[view.region]
    c.rig(108 if view.solo else 0)
    c.text(49, 83, '激奏舞台', 60, bold=True)
    if view.solo:
        c.text(318, 88, f'第 {view.season} 赛季', 37, MUTED, width=202)
        c.text(540, 88, view.status, 34, CYAN if view.status == '进行中' else MUTED)
    c.text(905, 89, region.label, 37, MUTED, align='right')
    c.text(1031, 90, region.zone_label, 33, DIM, align='right')
    for x, t in ((49, view.start), (470, view.end)):
        c.text(x, 156, stamp(t, view.region, '%Y/%m/%d'), 39, MUTED)
        c.text(x+230, 156, stamp(t, view.region, '%H:%M'), 39, INK, True)
    c.text(426, 156, '至', 33, DIM, align='center')


def _solo(view):
    band, region = view.bands[0], view.region
    current, later = band.current, band.upcoming
    preview = not current and view.status == '尚未开始'
    if preview:
        current, later = later[0], later[1:]
    height = (250 if current else 166) + 220
    c = Sheet(height + (96 + 158*len(later) if later else 0) + 42, width=1080, scale=2)
    _header(c, view)
    if current:
        c.gradient(36, 220, 1044, height, '#262b49' if preview else '#243b54', '#23243e' if preview else '#1d2640')
        c.line(36, 220, 1044, '#3d4a68' if preview else '#7fd5de', 3)
        c.line(36, height, 1044, '#3b4c63')
        logo(c, region, band.band, 202, 351, 270, 160, band.name)
        cap = '首轮' if preview else '本轮' if later else '最后一轮'
        c.text(456, 285, cap, 41, '#caeef4', True, 'center')
        _attribute(c, region, current, 589 if later else 632, 285, 52)
        _period(c, region, current, 540, 379)
        _condition(c, region, current, 868, 341, solo=True, size=94, pitch=96)
    else:
        logo(c, region, band.band, 540, 303, 270, 148, band.name)
    if later:
        c.text(56, height+50, '后续轮换' if current else '即将开始', 39, bold=True)
        for i, rule in enumerate(later):
            top = height + 96 + 158*i
            c.line(36, top, 1044)
            _period(c, region, rule, 213, top+79)
            _attribute(c, region, rule, 525, top+79, 60)
            _condition(c, region, rule, 868, top+79, solo=True, size=80, pitch=90)
        c.line(36, height+96+158*len(later), 1044)
    return c.encode()


def stage(view):
    if view.solo:
        return _solo(view)
    bands, region = view.bands, view.region
    columns = []
    for future in (False, True):
        slots = [b.upcoming[0] if b.upcoming else None for b in bands] if future else [b.current for b in bands]
        if any(slots):
            shared = all(slots) and len({(r.start, r.end) for r in slots}) == 1
            same = shared and len({r.attribute for r in slots}) == 1
            columns.append((future, slots, shared, same))
    one = len(columns) == 1
    rail = 342 if one else 312
    cw = (1044 - rail) // len(columns)
    head = 184 if one else 202
    step = max(150 if one else 148, *(280 if not shared else 156 if not same else 148
                                      for _, _, shared, same in columns))
    bottom = 220 + head + len(bands)*step
    c = Sheet(bottom + 42, width=1080, scale=2)
    _header(c, view)
    tx, ty = (36+rail)/2, 220+head/2
    c.text(tx, ty-32, f'第 {view.season} 赛季', 42, bold=True, align='center', width=rail-56)
    c.text(tx, ty+34, view.status, 34, CYAN if view.status == '进行中' else MUTED, align='center')
    c.line(36, 220, 1044)
    for i, b in enumerate(bands):
        logo(c, region, b.band, tx, 220+head+(i+.5)*step, rail-66, 120, b.name)
    for col, (future, slots, shared, same) in enumerate(columns):
        x = rail + col*cw
        cx = x+cw/2
        if not future:
            c.gradient(x, 220, x+cw, bottom, '#243c53', '#1c243e')
            c.line(x, 220, x+cw, '#85d7df', 3)
        label = ('首轮' if view.status == '尚未开始' else '下一轮') if future else ('最后一轮' if one else '本轮')
        if one and shared:
            c.text(cx-150, ty-(28 if same else 0), label, 42, INK if future else '#c4eef4', True, 'center')
            if same:
                _attribute(c, region, slots[0], cx-150, ty+36)
            _period(c, region, slots[0], cx+145, ty)
        else:
            c.text(cx-(74 if same else 0), ty-(54 if shared else 0), label, 42,
                   INK if future else '#c4eef4', True, 'center')
            if same:
                _attribute(c, region, slots[0], cx+53, ty-54)
            if shared:
                _period(c, region, slots[0], cx, ty+38)
        for i, rule in enumerate(slots):
            cy = 220+head+(i+.5)*step
            if not rule:
                blank = '暂无轮换资料' if not bands[i].has_rules else '本季无后续轮换' if future else '暂无生效轮换'
                c.text(cx, cy, blank, 32, DIM, align='center')
                continue
            if not shared:
                _period(c, region, rule, cx, cy-76)
            if not same:
                _attribute(c, region, rule, cx, cy+(8 if not shared else -38))
            _condition(c, region, rule, cx, cy+(0 if same else 83 if not shared else 34),
                       size=94 if same else 75, pitch=136 if one else 92)
    for i in range(len(bands)+1):
        c.line(36, 220+head+i*step, 1044, '#42546b' if i == 0 else '#333952')
    return c.encode()
