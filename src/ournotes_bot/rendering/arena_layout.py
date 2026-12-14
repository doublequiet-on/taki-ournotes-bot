# L3
# Input: One immutable Arena view and injected artwork readers.
# Output: Complete stage, leaderboard, cross-season or race sheet.
# Pos: Rendering / Arena command family.
# Effects: Reads approved artwork only. No standings, player-profile or history queries.
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
from time import monotonic

from PIL import Image

from ..domain.regions import REGIONS
from .arena_stage import stage, logo
from .haneoka_theme import frame, prepared_render_assets
from .night_board import CYAN, DIM, INK, LINE, MUTED, PALETTE, RAIL, ROW, Sheet, number, stamp, tones, wrap
from .night_plot import Chart, DAY

_TABLE = 364


def _folios(view, load_profile):
    if not load_profile:
        return {}
    pending = [(p, a.thumbnails) for p, a in view.players if a.thumbnails]
    if not pending:
        return {}
    deadline = monotonic()+5

    def first(item):
        p, urls = item
        for url in urls:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            data = load_profile(view.region, url, min(remaining, 2))
            if data:
                try:
                    with Image.open(BytesIO(data), formats=('PNG','JPEG','WEBP')) as photo:
                        if photo.width*photo.height <= 6_000_000 and not getattr(photo, 'is_animated', False):
                            photo.thumbnail((500, 282), Image.Resampling.LANCZOS)
                            return p, photo.convert('RGBA')
                except (OSError, ValueError, Image.DecompressionBombError):
                    continue
        return p, None

    with ThreadPoolExecutor(max_workers=min(5, len(pending))) as pool:
        return dict(pool.map(first, pending))


def _portrait(c, profile, art, x, cy, side):
    image = art.get((profile.avatar, (260,260))) if profile else None
    if image is None:
        return
    y = cy - side / 2
    border = frame(*c.xy(side, side), profile.rarity)
    c.image.paste(border, (c.px(x)-4, c.px(y)-4), border)
    c.paste(image, x, y, side, side, radius=3, contain=False)
    size = side * .27
    c.paste(art.get((profile.attribute, (68,68))), x+1, y+1, size, size)


def _meta(profile):
    values = []
    if profile:
        if profile.profile_id:
            values.append('ID  ' + profile.profile_id)
        if profile.level:
            values.append('等级  ' + number(profile.level))
        if profile.power:
            values.append('综合力  ' + number(profile.power))
    return values


def _profile(c, fields, x, cy, end, size=36):
    if not fields:
        return
    if len(fields) == 1:
        c.text(x, cy, fields[0], size, MUTED, width=end-x)
        return
    width = end-x
    if len(fields) == 2:
        c.text(x, cy, fields[0], size, MUTED, width=width*.58)
        c.text(end, cy, fields[1], size, MUTED, align='right', width=width*.40)
    else:
        c.text(x, cy, fields[0], size, MUTED, width=width*.45)
        c.text(x+width*.56, cy, fields[1], size, MUTED, align='center', width=width*.20)
        c.text(end, cy, fields[2], size, MUTED, align='right', width=width*.32)


def _clock(t, region):
    return stamp(t, region, '%m/%d %H:%M:%S' if t and t%60000 else '%m/%d %H:%M')


def _head(c, view, instant):
    r = view.standings
    region = REGIONS[view.region]
    c.rig(57)
    c.text(58, 96, '前十竞速' if r.view=='race' else '激奏榜线', 69, bold=True)
    c.text(58, 189, f'{region.label}    第 {view.season} 赛季    {region.zone_label}', 40, MUTED, width=706)
    logo(c, view.region, r.band, 977, 143, 315, 156, f'乐队 {r.band}')
    if r.view == 'race':
        if instant:
            c.text(52, 291, '暂无历史', 40)
        elif r.start_ms is None:
            c.text(52, 291, '起点缺测', 37, DIM)
            c.text(228, 291, '末次观测 ' + _clock(r.end_ms, r.region), 40, width=897)
        else:
            historical = any(row.state in ('historical', 'stale') for row in r.rows)
            c.text(52, 291, '已有观测' if historical else '竞速时段', 37, DIM)
            c.text(228, 291, _clock(r.start_ms, r.region)+' 至 '+_clock(r.end_ms, r.region), 40,
                   width=897)
    else:
        c.text(52, 291, '赛季截止', 37, DIM)
        c.text(228, 291, _clock(view.end, view.region), 40, bold=True)
    c.line(29, _TABLE, 1171, '#475574', 3)


def _single(r, artist, profile, folio, color):
    data = r.rows[0]
    fields = _meta(profile)
    has_face = profile and artist.get((profile.avatar, (260,260))) is not None
    left = 301 if has_face else 68
    name = wrap(data.name or '未获取', 706-left, 48, True)
    picture = folio is not None
    top = max(235, 73 + len(name)*60 + (210 if picture else 0))
    changes = [(label, amount) for label, amount in
               (('近 1 小时', data.delta_1h), ('近 24 小时', data.delta_24h)) if amount is not None]
    height = top + (94 if fields else 10) + (136 if changes else 0)

    def draw(c, y):
        c.rect(29, y+2, 1171, y+height, '#222741')
        cy = y+top/2
        if has_face:
            _portrait(c, profile, artist, 69, cy, 193 if picture else 165)
        c.paragraph(left, cy-(105 if picture else 0), name, 48, 60, INK, True)
        if picture:
            c.paste(folio, left, cy+len(name)*30-92, 345, 194, radius=6)
        if data.rank in (1, 2, 3):
            c.place(1055, cy-67, data.position, data.rank, color, width=222, medal=102, inline=True)
        elif data.rank and data.rank != data.position:
            c.text(930, cy-61, f'T{data.position}', 47, color, True, 'right', 202)
            c.text(1132, cy-61, f'第 {number(data.rank)} 名', 32, MUTED, align='right', width=175)
        else:
            c.text(1132, cy-61, f'T{data.position}', 47, color, True, 'right', 384)
        c.text(1060, cy+44, number(data.ap, '未获取'), 99 if data.ap is not None else 48,
               INK, True, 'right', 354)
        c.text(1133, cy+63, 'AP', 40, MUTED, align='right')
        _profile(c, fields, 68, y+top+34, 1132, 39)
        if changes:
            c.line(68, y+height-135, 1132, '#43475e', 2)
            for i, (label, value) in enumerate(changes):
                x = 67 if not i else 708
                c.text(x, y+height-70, label, 39, MUTED)
                c.delta(x+370 if not i else 1132, y+height-70, value, 50, 202)
        c.line(29, y+height, 1171, '#454d69', 2)

    return height, draw


def _table(result, players, art, folios, colors, instant):
    race = result.view == 'race'
    marks = result.view in {'overview','lines'}
    changes = marks and any(r.delta_1h is not None or r.delta_24h is not None for r in result.rows)
    gap = not marks and (result.view != 'near' or any(row.gap is not None for row in result.rows))
    net = race and not instant
    label = f'与 T{result.target} 差' if result.target else '与上一位差'
    score_x = 737 if net else 794 if changes else 900 if gap else 1142
    left = 174 if race else 212
    positions = []
    height = 0
    for i, r in enumerate(result.rows):
        header = i == 0 or result.view == 'board' and len(result.rows) >= 40 and i%20 == 0
        profile = players.get(r.position)
        folio = folios.get(r.position)
        fields = _meta(profile)
        face = profile and art.get((profile.avatar, (260,260))) is not None
        side = 122 if marks else 99 if r.position == result.target else 82
        x = left + (side+28 if face else 0)
        name_width = score_x - 245 - x
        name = wrap(r.name or '未获取', name_width, 40 if race else 43, True)
        novel = race and r.entry == 'new'
        picture = min(129, name_width*9//16) if folio is not None else 0
        identity = len(name)*52+(picture+14 if picture else 0)+(40 if novel else 0)
        body = max(identity, side if face else 0, 105 if net else 80, 118 if marks else 0) + (43 if marks else 31)
        h = body + (72 if fields else 0)
        positions.append((header, h, r, profile, fields, side, x, name, identity, novel, folio, picture, body))
        height += h + (90 if header else 0)

    def draw(c, y):
        for i, (header, h, r, profile, fields, side, x, name, identity, novel, folio, picture, body) in enumerate(positions):
            if header:
                c.rect(29, y+2, 1171, y+90, RAIL)
                c.line(29, y+90, 1171, '#4b5777', 2)
                c.text((29+left)/2, y+46, '档位' if race or marks else '位置', 36, MUTED, align='center')
                c.text(left, y+46, '玩家', 36, MUTED)
                c.text(score_x, y+46, '结束 AP' if race else '当前 AP', 36, MUTED, align='right')
                if changes:
                    c.text(955, y+46, '近 1 小时', 34, MUTED, align='right')
                    c.text(1145, y+46, '近 24 小时', 34, MUTED, align='right')
                if net:
                    c.text(942, y+46, '净增 AP', 36, MUTED, align='right')
                if gap:
                    c.text(1145, y+46, label, 36, MUTED, align='right', width=185 if net else 229)
                y += 90
            selected = r.position == result.target
            if selected:
                c.rect(29, y, 1171, y+h, '#173d4f', '#5acbcf')
            elif i % 2:
                c.rect(29, y+1, 1171, y+h, ROW)
            cy = y + body/2
            color = CYAN if selected else colors[r.position]
            c.place((29+left)/2, y+h/2, r.position, r.rank, color,
                    size=39, width=left-45, medal=70 if race else 84)
            _portrait(c, profile, art, left, cy, side)
            name_y = cy - identity/2 + len(name)*26
            c.paragraph(x, name_y, name, 40 if race else 43, 52, INK, True)
            if novel:
                c.text(x, cy+identity/2-18, '新进前十', 31, '#ffcf85')
            if picture:
                c.paste(folio, x, cy+identity/2-picture, picture*16/9, picture, radius=4)
            c.text(score_x, cy-(27 if net else 0), number(r.ap,'未获取'), 51 if r.ap is not None else 37,
                   INK if r.ap is not None else MUTED, True, 'right', 224)
            if net:
                start = '起始 '+number(r.start_ap) if r.start_ap is not None else '缺起点'
                c.text(score_x, cy+32, start, 32, MUTED, align='right', width=219)
                c.delta(942, cy-26, r.net, 43, 182)
                if r.net_rank:
                    c.text(942, cy+32, f'第 {r.net_rank} 名', 32, MUTED, align='right')
            if gap:
                c.delta(1145, cy, r.gap, 42, 182 if net else 217)
            if changes:
                c.delta(955, cy, r.delta_1h, 40, 146)
                c.delta(1145, cy, r.delta_24h, 40, 173)
            _profile(c, fields, left, y+body+22, 1144)
            y += h
            if not selected:
                c.line(29, y, 1171)
    return height, draw


def _comparison(result):
    rows = result.comparisons
    sec = rows[0]
    elapsed = ''
    if sec.same_ms is not None:
        days, rest = divmod(sec.same_ms - sec.start_ms, DAY)
        elapsed = f'开季 {days} 天 {rest//3600000} 小时'
        if rest%3600000 >= 60000:
            elapsed += f' {rest//60000%60} 分'

    def draw(c, y):
        c.heading(y+46, f'T{result.rows[0].position}　同期对比', elapsed, size=42)
        y += 112
        c.rect(29, y, 1171, y+90, RAIL)
        for x, label in ((54,'赛季'),(215,'起止时间'),(708,'同期 AP'),(872,'较本季'),(1145,'末次 AP')):
            c.text(x, y+44, label, 33, MUTED, align='left' if x < 300 else 'right')
        y += 90
        for i, s in enumerate(rows):
            c.text(54, y+90, f'第 {s.season_id} 季', 37, PALETTE[i], True, width=145)
            c.text(215, y+63, _clock(s.start_ms, result.region), 34, MUTED, width=285)
            c.text(215, y+117, _clock(s.end_ms, result.region), 34, MUTED, width=285)
            c.text(708, y+90, number(s.same_ap,'缺测'), 51, INK, True, 'right', 188)
            if i:
                c.delta(872, y+90, s.gap, 39, 151)
                c.text(1145, y+90, number(s.last_ap), 45, INK, False, 'right', 244)
            y += 181
            c.line(29, y, 1171, LINE, 2)
    return 202+181*len(rows), draw


def _plots(view, result, colors, single, instant):
    plots = [r.plot for r in view.rows if r.plot]
    for plot in plots:
        if result.view == 'seasons':
            duration = max(s.end_ms-s.start_ms for s in result.comparisons)
            end = -(-duration//(4*DAY))*(4*DAY)
            yield Chart(replace(plot, title='开季后走势', end_ms=end), PALETTE)
        elif result.view == 'race':
            names = {r.position:r.name for r in result.rows}
            curves = []
            for line in plot.lines:
                pos = int(line.label.split(' ')[0][1:])
                label = names.get(pos)
                unique = label and list(names.values()).count(label) == 1
                curves.append(replace(line, label=label if unique and not line.highlight else line.label))
            title = '个人 AP 分布' if instant else '个人 AP 走势'
            shade = [CYAN if s.highlight else PALETTE[i] for i,s in enumerate(curves)]
            yield Chart(replace(plot, title=title, lines=tuple(curves)), shade, race=True, instant=instant,
                        note=f'对比 T{result.target}' if result.target else '')
        else:
            title = '近 24 小时' if plot.title.startswith('近') else '本赛季'
            shade = [colors[int(line.label[1:])] for line in plot.lines]
            count = len(plot.lines[0].points) if single and plot.lines else 0
            yield Chart(replace(plot, title=title), shade, single=single,
                        note=f'{count} 个观测点' if count > 1 else '')


def render_arena(view, load, load_profile):
    sheet = view.arena
    r = sheet.standings
    if r is None:
        return stage(sheet)
    players = dict(sheet.players)
    race = r.view == 'race'
    instant = race and r.start_ms is None and not any(t.has_history for t in r.trends)
    single = r.view == 'lines' and len(r.rows) == 1
    positions = [row.position for row in r.rows]
    if race:
        colors = dict(zip(positions, PALETTE))
    elif r.view in ('near','board'):
        colors = dict.fromkeys(positions, MUTED)
    else:
        colors = tones(positions)
    charts = list(_plots(view, r, colors, single, instant))
    notes = []
    for row in view.rows:
        if row.title in ('部分取数失败', '走势说明'):
            notes.extend(row.body)
        if row.title == '未取得可信的结束榜':
            notes.append(row.title)
    if r.view in {'overview', 'lines'}:
        times = {}
        for item in r.rows:
            if item.observed_ms is not None:
                times.setdefault(item.observed_ms, []).append(f'T{item.position}')
        for t, labels in times.items():
            group = ' / '.join(labels) + '　' if len(times) > 1 else ''
            notes.append(group + '榜页观测　' + _clock(t, r.region))
    states = {'source_zero':'来源零值，含义未确认', 'stale':'旧快照', 'unknown_time':'观测时间未知',
              'conflict':'来源冲突', 'unknown_source':'来源未确认', 'unknown_freshness':'新鲜度未知'}
    for state, label in states.items():
        affected = [f'T{row.position}' for row in r.rows if row.state == state]
        if affected:
            notes.append(label if len(affected) == len(r.rows) else label+'   '+' / '.join(affected))
    foot = [line for text in notes for line in wrap(text, 1080, 33)]
    requests = {(url, size) for a in players.values() for url, size in
                ((a.avatar,(260,260)), (a.attribute,(68,68))) if url}
    with prepared_render_assets(requests, load or (lambda *_: None)) as art:
        thumbnails = _folios(sheet, load_profile)
        try:
            if r.view == 'seasons':
                height, draw = _comparison(r)
            elif race and not any(row.kind=='standing' for row in view.rows):
                height, draw = 0, None
            elif single:
                p = positions[0]
                height, draw = _single(r, art, players.get(p), thumbnails.get(p), colors[p])
            else:
                height, draw = _table(r, players, art, thumbnails, colors, instant)
            y = _TABLE + height
            c = Sheet(y + sum(plot.height for plot in charts) + 55 + 47*len(foot), scale=1.25)
            _head(c, sheet, instant)
            if draw:
                draw(c, _TABLE)
            for chart in charts:
                chart.draw(c, y)
                y += chart.height
            for line in foot:
                c.text(54, y+43, line, 33, DIM)
                y += 47
            return c.encode()
        finally:
            for image in thumbnails.values():
                if image is not None:
                    image.close()
