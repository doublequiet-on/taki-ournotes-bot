# L3
# Input: Captured ranking answer, source-scoped card catalogue and validated artwork.
# Output: Complete ranking pages with a captured text fallback.
# Pos: Rendering / Activity rankings and shared time-series drawing.
# Effects: Pillow rendering; no ranking/history queries or platform operations.
from datetime import datetime
from ..domain.regions import REGIONS
from .haneoka_theme import MUTED as OLD_MUTED, lines, font, frame
from .night_board import MUTED
from .ranking_html_assets import RARITY
from .ranking_pillow import paint
from .cutoff_trends import coordinates, COLORS
from .event_cutoff_visuals import CutoffPage


def position_detail(board, position):
    """Use aligned C3/C4 slots; never infer a displayed rank from position."""
    index=position-1
    rank=board.display_ranks[index] if 0<=index<len(board.display_ranks) else None
    state=board.value_states[index] if 0<=index<len(board.value_states) else 'legacy_unknown'
    states={'value':'数值已提供','source_zero':'来源零（业务含义未确认）','missing':'字段缺失',
            'null':'来源为空','invalid':'数值无效','legacy_unknown':'旧值语义未知'}
    return f'显示名次 {rank if rank is not None else "未知"} · '+states.get(state,'数值状态未知')


def quality_notes(answer, board):
    region = REGIONS[answer.event.server]
    def stamp(value):
        if value is None:
            return '未知'
        return datetime.fromtimestamp(value / 1000, region.tz).strftime('%Y-%m-%d %H:%M:%S ') + region.zone_label
    notes=[f'{board.song.title} · 服务 {board.source} · 提供者 {board.provider or "未声明"} · 游戏区 {board.game_region or "未知"}',
           '新鲜度：'+{'fresh':'新鲜','stale':'旧快照','unknown':'未知'}.get(board.freshness,'未知')+f' · 质量：{board.quality}',
           '来源观测：'+stamp(board.observed_ms)+' · 来源获取：'+stamp(board.fetched_ms),
           '时间语义：'+board.time_kind+' · 归一化：'+board.normalization_version]
    for title, value in (('来源服务器',board.server_ms),('本机接收',board.received_ms),('HTTP Date',board.http_date_ms)):
        if value is not None:notes.append(title+'：'+stamp(value))
    if board.error_code:notes.append('来源错误：'+board.error_code)
    if board.snapshot_id:notes.append('快照：'+board.snapshot_id)
    return tuple(notes)


def captured_text(answer):
    """Full fallback uses the identical captured boards, even without an image."""
    if answer.event is None or answer.message or answer.request.numeric_only:
        return answer.text
    boards = ((answer.total,) if answer.total else ()) + answer.boards
    if not boards:
        return answer.text
    notes=['Tn 按响应位置；显示名次可并列或跳号。Top100 最多100行，边界并列未保证收齐。']
    if not answer.trend:
        for board in boards:
            title = '综合分数榜' if board is answer.total else answer.song_label(board)
            notes.append(title + ' · ' + ' '.join(answer.metrics_text(board)))
    for board in answer.boards:
        notes.extend(quality_notes(answer,board))
        notes.extend(f'位置 T{position} · '+position_detail(board,position) for position in answer.ranks)
    return answer.text+'\n'+'\n'.join(notes)


def draw_plot(c, plot, box):
    x, y, width, height = box
    c.text(x, y+22, plot.title, 29, bold=True)
    values = [p for curve in plot.lines for p in curve.points]
    if not values:
        return
    first = plot.start_ms if plot.start_ms is not None else min(p[0] for p in values)
    last = plot.end_ms if plot.end_ms is not None else max(p[0] for p in values)
    low, high = min(p[1] for p in values), max(p[1] for p in values)
    pad = max(1, (high-low)//8)
    low, high = max(0, low-pad), high+pad
    gutter = int(font(24, False, True).getlength(str(high))) + 24
    label_width = min(width//3, max(int(font(24).getlength(line.label)) + 24 for line in plot.lines))
    area = (x+gutter, y+64, width-gutter-label_width-22, height-128)
    bounds = first, last, low, high
    for tick in dict.fromkeys(low+(high-low)*i//3 for i in range(4)):
        px, py = coordinates(first, tick, bounds, area)
        c.line(px, py, px+area[2], '#e5e0e9')
        c.text(px-12, py, str(tick), 24, OLD_MUTED, align='right')
    ends = []
    for i, curve in enumerate(plot.lines):
        color = COLORS[i % len(COLORS)]
        prev = None
        for t, score, broken in curve.points:
            point = coordinates(t, score, bounds, area)
            if prev is not None and not broken:
                c.draw.line((prev, point), fill=color, width=6 if curve.highlight else 3)
            px, py = point
            c.draw.ellipse((px-3, py-3, px+3, py+3), fill=color)
            prev = point
        if prev:
            ends.append((prev[1], i, prev[0], color))
    top = area[1]
    for index, (py, i, px, color) in enumerate(sorted(ends)):
        curve = plot.lines[i]
        ty = min(max(top, py), area[1]+area[3]-32*(len(ends)-index-1))
        tx = min(x+width-label_width, px+18)
        if ty != py:
            c.draw.line((px, py, tx-4, ty), fill=color, width=1)
        label = lines(curve.label, label_width, 24, curve.highlight)
        text = label[0] if len(label) == 1 else label[0][:-1] + '…'
        c.text(tx, ty, text, 24, color, curve.highlight)
        top = ty+32
    for stamp, px, align in ((first, area[0], 'left'), (last, area[0]+area[2], 'right')):
        if plot.elapsed:
            label = f'+{stamp//3600000}小时{stamp//60000%60}分'
        else:
            label = datetime.fromtimestamp(stamp/1000, REGIONS[plot.region].tz).strftime('%m-%d %H:%M')
        c.text(px, y+height-28, label, 24, OLD_MUTED, align=align)


_RARITY = {name: value for value, name in RARITY.items()}


def card_face(c, card, kind, identity, x, y, w, h, art, *, level, rank, growth):
    """Keep portrait, roster and support slots separate even for matching IDs."""
    if not identity and not card.get('art'):
        return
    left, top, width, height = c.xy(x, y, w, h)
    key = (kind, identity, card.get('art'), card.get('attr'), card.get('icon'), card.get('rarity'),
           level, rank, growth, width, height)
    tile = art.tiles.get(key)
    if tile is not None:
        c.image.paste(tile, (left, top))
        return
    rarity = _RARITY.get(card.get('rarity'))
    if rarity and min(width, height) > 8:
        border = frame(width - 8, height - 8, rarity)
        c.image.paste(border, (left, top), border)
    if not art.paste(c, card.get('art'), x + 2, y + 2, w - 4, h - 4, crop=True):
        c.rect(x + 2, y + 2, x + w - 2, y + h - 2, '#292d48')
        if identity:
            c.text(x + w / 2, y + h / 2, f'#{identity}', 20, MUTED, align='center', width=w - 4)
    side = min(25, round(w * .27))
    if card.get('icon'):
        art.paste(c, card['icon'], x, y, side, side)
    elif card.get('attr'):
        family = 'support' if kind == 'support' else 'member'
        c.mark(f"{family}-list/media/attr-{card['attr']}.png", x + side / 2, y + side / 2, side, side)
    if growth:
        side = min(23, round(w * .28))
        if level is not None:
            size = min(17, round(w * .20))
            c.canvas.text(c.px(x + 2), c.px(y + h - 10), f'Lv.{level}', c.px(size), 'white', True, stroke=1)
        if type(rank) is int and 0 <= rank <= 5:
            badge = ('snaplimit_' if kind == 'support' else 'CardRank') + str(rank) + '.png'
            c.canvas.badge(badge, *c.xy(x + w - side, y + h - side / 2, side, side))
    # Retain only small, final-size tiles within this sheet. Originals stay encoded.
    if len(art.tiles) < 384:
        art.tiles[key] = c.image.crop((left, top, left + width, top + height))


def render_sheet(sheet) -> bytes:
    """Render a single captured song or Arena roster without resolving any URLs."""
    return paint(sheet, card_face)


def render(answer, *, assets, load, display_time, server_label, timezone_label, catalogs=({}, {}),
           bonus_marks=(), song_bands=None, load_profile=None):
    if answer.event is None or answer.message or answer.request.numeric_only or not (answer.boards or answer.total):
        return ()
    from .cutoff_html import cutoff_sheets

    text = captured_text(answer)
    sheets = cutoff_sheets(answer, assets=assets, load=load, display_time=display_time,
                           server_label=server_label, timezone_label=timezone_label,
                           catalogs=catalogs, song_bands=song_bands, load_profile=load_profile)
    pages = []
    for sheet in sheets:
        pages.append(CutoffPage(render_sheet(sheet), text))
        del sheet
    return tuple(pages)
