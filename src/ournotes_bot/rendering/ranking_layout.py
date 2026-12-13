# L3
# Input: Captured ranking answer, source-scoped card catalogue and validated artwork.
# Output: Readable complete rank/trend parts with real score history and card markers.
# Pos: Rendering / Activity rankings and shared time-series drawing.
# Effects: Pillow rendering; no ranking/history queries or platform operations.
from dataclasses import replace
from datetime import datetime
from ..domain.regions import REGIONS
from .haneoka_theme import Canvas, MUTED, ACCENT, SOFT, SURFACE, lines, font, prepare_assets
from .catalog_layout import card_face, card_level as level
from .readable_pages import render_parts
from .image_output import ImageBudgetError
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
        c.text(px-12, py, str(tick), 24, MUTED, align='right')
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
        c.text(px, y+height-28, label, 24, MUTED, align=align)


def render(answer, *, assets, load, display_time, server_label, timezone_label, catalogs=({}, {}),
           bonus_marks=(), song_bands=None):
    if answer.event is None or answer.message or answer.request.numeric_only or not (answer.boards or answer.total):
        return ()
    event = answer.event
    boards = ((answer.total,) if answer.total is not None else ()) + answer.boards
    trend = answer.trend
    parallel = not trend and len(boards) > 1 and len(answer.ranks) > 24
    columns = len(boards) if parallel else 1
    width = max(1320, columns * 650 + 84)
    cw = (width - 84) // columns
    member, support = catalogs
    title = lines(event.title, width-456, 42, True)
    head = 172 + len(title)*54
    footer = [*answer.ranking_notes, *event.notes]
    for board in boards:
        footer.extend(board.notes)
        if trend:
            history = answer.total_history if board is answer.total else answer.history_for(board)
            if history.warning:
                footer.append(history.warning)
    footer.append('按响应位置展示，实际名次采用来源显示名次，可能并列或跳号。末次观测非确认终榜。')
    foot = [line for value in dict.fromkeys(footer) for line in lines(value, width-84, 24)]
    groups = []
    blocks = []
    requests = set()
    cache = {}

    def header(board):
        total = board is answer.total
        song = '综合分数榜' if total else answer.song_label(board)
        if not total and song_bands:
            song += ' ' + song_bands.get(str(board.song.music_id), '')
        when = board.fetched_ms if total else board.observed_ms or board.fetched_ms
        status = board.status + ' · ' + display_time(when, event.server) + ' ' + timezone_label
        if not total:
            if 'source_zero' in board.value_states:
                status += ' · 来源零值含义未确认'
            if board.freshness == 'stale':
                status += ' · 旧快照'
        name = lines(song, cw-130, 30, True)
        info = lines(status, cw-130, 24)
        return name, info, '' if total else board.song.jacket

    def request_card(card, w, h):
        requests.add((card.full_url if w < h else card.thumbnail_url, (w, h)))
        attr = card.catalog.get('attribute_icon')
        if attr:
            side = max(18, min(40, w//4))
            requests.add((attr, (side, side)))

    def row(board, rank, delta):
        values = answer.table_cells(board, rank, delta)
        detail = board.player_detail(rank) or {}
        card = member.get(detail.get('favoriteMemberCardId')) if not parallel else None
        if card:
            request_card(card, 60, 60)
        deck = []
        if answer.request.mode == 'trend':
            for slot in detail.get('cards', ()):
                for book, prefix, w, h in ((member, 'member', 72, 96), (support, 'support', 144, 81)):
                    item = book.get(slot.get(prefix+'CardId'))
                    if item:
                        request_card(item, w, h)
                        rank_value = slot.get(prefix+'Rank')
                        awake = slot.get('memberAwakeCount') if prefix == 'member' else rank_value
                        deck.append((item, w, h, level(item, slot.get(prefix+'Exp'), awake), rank_value))
        return values, detail, card, board.player_id(rank), deck

    headers = (('档位', '当前分', '近1小时', '近24小时', '实际名次', '昵称') if trend else
               ('位置', '实际名次', '昵称', '当前分', answer.gap_label))
    ratios = (9, 21, 15, 15, 12, 28) if trend else (12, 16, 28, 24, 20)
    widths = tuple(cw*n//100 for n in ratios)
    size = 24 if parallel else 28
    step = size+8
    name_col = 5 if trend else 2

    def cells(values, card=None):
        return tuple(lines(v, w-10-(70 if i == name_col and card else 0), size)
                     for i, (v, w) in enumerate(zip(values, widths)))

    for group in ((boards,) if parallel else ((b,) for b in boards)):
        groups.append(len(blocks))
        labels = tuple(header(b) for b in group)
        bh = max(124, max(len(name)*40+len(info)*34+26 for name, info, _ in labels))
        blocks.append(('heading', bh, labels, group))
        blocks.append(('columns', max(map(len, cells(headers)))*step+10, None, group))
        changes, plots = answer.timeline(group[0]) if trend else ({}, ())
        for rank in answer.ranks:
            items = []
            height = 0
            for board in group:
                values, detail, card, ident, deck = row(board, rank, changes)
                wrapped = cells(values, card)
                ids = lines('ID '+ident, widths[name_col]-(80 if card else 10), 24) if ident and not parallel else ()
                h = max(max(map(len, wrapped))*step, len(wrapped[name_col])*step+len(ids)*30, 64 if card else 0)
                height = max(height, h + (108 if deck else 0))
                items.append((wrapped, detail, card, ids, deck))
            blocks.append(('row', height+(4 if parallel else 12), (rank, items), group))
        for plot in plots:
            blocks.append(('plot', 430, plot, group))

    def paint(rows, height):
        c = Canvas(width, height)
        c.paste(assets.get(event.banner), 42, 30, 340, 146, radius=12)
        for i, value in enumerate(title):
            c.text(412, 50+i*54, value, 42, bold=True)
        y = 50+len(title)*54
        c.text(412, y, f'{server_label} · 活动 {event.event_id} · {answer.event_status_label}', 30, ACCENT)
        c.text(412, y+44, f'{display_time(event.start_ms,event.server)} 至 {display_time(event.end_ms,event.server)} {timezone_label}', 26, MUTED)
        c.text(42, head-26, answer.rank_label, 27, ACCENT, True)
        y = head
        for kind, bh, data, group in rows:
            if kind == 'heading':
                for j, (name, info, jacket) in enumerate(data):
                    x = 42+j*cw
                    c.box((x,y,x+cw-6,y+bh-6), SURFACE, 12)
                    if group[j] is not answer.total:
                        c.paste(assets.get(jacket), x+8, y+10, 94, 94, radius=10)
                    tx = x+(114 if group[j] is not answer.total else 20)
                    for i, v in enumerate(name):
                        c.text(tx,y+28+i*40,v,30,bold=True)
                    for i, v in enumerate(info):
                        c.text(tx,y+24+len(name)*40+i*34,v,24,MUTED)
            elif kind == 'plot':
                draw_plot(c, data, (52,y,width-104,bh))
            else:
                if kind == 'row':
                    rank, items = data
                    if rank == answer.request.target_rank:
                        c.draw.rounded_rectangle((40,y,width-40,y+bh-1), 6, fill=SOFT, outline='#139ca8', width=3)
                else:
                    items = [(cells(headers), {}, None, (), ())] * columns
                for j, (wrapped, detail, card, ids, deck) in enumerate(items):
                    x = 42+j*cw
                    for i, (w, cell) in enumerate(zip(widths, wrapped)):
                        pad = 0
                        if i == name_col and card:
                            card_face(c, card, x+4, y+4, 60, 60, lambda url, wh:cache.get((url, wh)),
                                      level=level(card,detail.get('favoriteMemberExp'),detail.get('favoriteMemberAwakeCount')),
                                      rank=detail.get('favoriteMemberRank'), growth=True)
                            pad = 70
                        tx = x+(w+pad)/2
                        for index, v in enumerate(cell):
                            c.text(tx, y+step/2+index*step, v, size, ACCENT if kind=='columns' else '#38334a', align='center')
                        if i == name_col:
                            for index, v in enumerate(ids):
                                c.text(tx, y+len(cell)*step+14+index*30, v, 24, MUTED, align='center')
                        x += w
                    tx = 46
                    for item, w, h, lvl, mastery in deck:
                        card_face(c, item, tx, y+bh-60-h//2, w, h, lambda url, wh: cache.get((url, wh)),
                                  level=lvl, rank=mastery, growth=w < h)
                        tx += w + 8
                    if j:
                        c.draw.line((42+j*cw,y,42+j*cw,y+bh), fill='#e5e0e9')
                c.line(42,y+bh-1,width-42,'#e5e0e9')
            y += bh
        for i, value in enumerate(foot):
            c.text(42,y+26+i*32,value,24,MUTED)
        return c.image

    try:
        cache.update(prepare_assets(requests, load, ()))
        fixed = head + 32*len(foot) + 26

        def whole(start, stop, height):
            return paint(blocks[groups[start]:groups[stop]], height)

        # Keep each heading, table and plots together. Very long lists may
        # span images, with their board and column labels repeated.
        groups.append(len(blocks))
        heights = tuple(sum(b[1] for b in blocks[start:stop]) for start, stop in zip(groups, groups[1:]))
        try:
            parts = render_parts(heights, width, fixed, whole)
        except ImageBudgetError:
            if trend:
                raise
            parts = None
        if parts and len(parts) == 1:
            return (CutoffPage(parts[0].image, captured_text(answer)),)

        def page(part, selected, ranks=()):
            subset = replace(answer, total=answer.total if any(b is answer.total for b in selected) else None,
                             boards=tuple(b for b in selected if b is not answer.total), display_ranks=ranks)
            return CutoffPage(part.image, captured_text(subset))

        if parts:
            return tuple(page(part, boards[part.start:part.stop]) for part in parts)
        pages = []
        for first, last in zip(groups, groups[1:]):
            labels = blocks[first:first+2]
            rows = blocks[first+2:last]

            def table(start, stop, height):
                return paint(labels + rows[start:stop], height)

            chunks = render_parts(tuple(b[1] for b in rows), width, fixed+sum(b[1] for b in labels), table)
            pages.extend(page(part, labels[0][3], answer.ranks[part.start:part.stop]) for part in chunks)
        return tuple(pages)
    finally:
        for image in cache.values():
            if image is not None:
                image.close()
