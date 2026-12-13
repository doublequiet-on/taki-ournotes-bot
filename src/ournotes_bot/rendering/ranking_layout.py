# L3
# Input: Captured ranking answer, source-scoped card catalogue and validated artwork.
# Output: One complete rank and trend image with a captured text fallback.
# Pos: Rendering / Activity rankings and shared time-series drawing.
# Effects: Pillow rendering; no ranking/history queries or platform operations.
from dataclasses import replace
from datetime import datetime
from ..domain.regions import REGIONS
from .haneoka_theme import MUTED as OLD_MUTED, lines, font, frame, prepared_render_assets
from .night_board import WIDTH, CYAN, DIM, INK, MUTED, ROW, Sheet, number, stamp, tones, wrap
from .night_plot import Chart, DAY
from .catalog_layout import card_level as level
from .image_output import canvas_budget, reclaim_after_render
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


def _profile(detail, member):
    rank_exp = detail.get('rankExp')
    level = None
    if member and type(rank_exp) is int:
        table = next(iter(member.values())).catalog.get('player_levels', ())
        level = max((item['rank'] for item in table if item['exp'] <= rank_exp), default=None)
    fields = []
    if level:
        fields.append(f'等级 {level}')
    power = detail.get('totalPower')
    if power:
        fields.append(f'综合力 {power:,}')
    return '   '.join(fields)


def _slots(detail):
    # Do not compact partial lineups, infer missing positions, or merge duplicate slots.
    result = {}
    for item in detail.get('cards', ()):
        slot = item.get('slot')
        if type(slot) is not int or not 0 <= slot < 5 or slot in result:
            return {}
        result[slot] = item
    return result


def _art_key(card, kind):
    if kind == 'member':
        return card.full_url, (96, 128)
    if kind == 'support':
        return card.thumbnail_url, (128, 72)
    return card.thumbnail_url, (104, 104)


def _request(requests, marks, card, kind, rank):
    if card:
        art = _art_key(card, kind)
        if art[0]:
            requests.add(art)
        attr = card.catalog.get('attribute_icon')
        if attr:
            requests.add((attr, (28,28)))
    if type(rank) is int and 0 <= rank <= 5:
        marks.add(('snaplimit_' if kind=='support' else 'CardRank') + str(rank) + '.png')


def card_face(c, card, kind, identity, x, y, w, h, art, *, level, rank, growth):
    if not identity:
        c.rect(x,y,x+w,y+h,'#272940','#373b55')
        return
    # One render owns this cache. Reuse only an identical catalog slot, art type,
    # level and rank. This keeps 4,000 small cards from being resampled individually.
    left, top, width, height = c.xy(x, y, w, h)
    key = (kind, identity, level, rank, width, height)
    tile = art.get(key)
    if tile is not None:
        c.image.paste(tile, (left, top))
        return
    piece = art.get(_art_key(card, kind)) if card else None
    if card and min(width, height)>8:
        border = frame(width-8, height-8, card.rarity)
        c.image.paste(border, (left,top),border)
    if piece is not None:
        c.paste(piece, x+2, y+2, w-4, h-4, radius=3, contain=False)
    else:
        c.rect(x,y,x+w,y+h,'#292d48')
        c.text(x+w/2, y+h/2, f'#{identity}', 20, MUTED, align='center', width=w-4)
    if card:
        side = min(25, round(w*.27))
        c.paste(art.get((card.catalog.get('attribute_icon'), (28,28))), x, y, side, side)
    if growth:
        side = min(23, round(w*.28))
        if level is not None:
            size = min(17, round(w*.20))
            c.canvas.text(c.px(x+2), c.px(y+h-9), f'Lv.{level}', c.px(size), 'white', True, stroke=1)
        if type(rank) is int and 0 <= rank <= 5:
            badge = ('snaplimit_' if kind == 'support' else 'CardRank') + str(rank) + '.png'
            c.canvas.badge(badge, *c.xy(x+w-side, y+h-side/2, side, side))
    if len(art) < 1024:
        art[key] = c.image.crop((left, top, left+width, top+height))


class _Entry:
    def __init__(self, answer, board, p, changes, catalogs, requests, marks, dense):
        member, support = catalogs
        self.position = p
        self.selected = p == answer.request.target_rank
        self.rank = board.display_ranks[p-1] if p <= len(board.display_ranks) else None
        self.color = '#c7d3ea'
        self.name = board.player_name(p) or ''
        self.ident = board.player_id(p)
        score = board.score(p)
        self.score = number(score, '未获取' if self.selected else '—')
        if board is not answer.total and score is not None and score > answer.score_display_limit:
            self.score = '异常 ' + self.score
        if answer.trend:
            hour, day = changes.get(p, (None, None))
            values = (('近 1 小时', hour), ('近 24 小时', day))
        else:
            values = ((answer.gap_label, answer.gap(board, p)),)
        self.values = [(label, n) for label, n in values if n is not None]
        detail = board.player_detail(p) or {}
        self.traits = _profile(detail, member)
        self.avatar = detail.get('favoriteMemberCardId')
        self.cards = []
        if self.avatar:
            card = member.get(self.avatar)
            rank = detail.get('favoriteMemberRank')
            _request(requests, marks, card, 'avatar', rank)
            value = level(card, detail.get('favoriteMemberExp'), detail.get('favoriteMemberAwakeCount')) if card else None
            self.cards.append((card, 'avatar', self.avatar, None, value, rank))
        slots = _slots(detail)
        if slots:
            for kind, book in (('member',member),('support',support)):
                for slot in range(5):
                    item = slots.get(slot, {})
                    identity = item.get(kind+'CardId')
                    card = book.get(identity)
                    rank = item.get(kind+'Rank')
                    progress = item.get('memberAwakeCount') if kind == 'member' else rank
                    value = level(card, item.get(kind+'Exp'), progress) if card else None
                    _request(requests, marks, card, kind, rank)
                    self.cards.append((card, kind, identity, slot, value, rank))
        self.dense = dense
        self.deck = bool(slots)
        self.face_size = 76 if dense else 82 if slots else 111
        self.x = 118 + (self.face_size+14 if self.avatar else 0)
        self.end = (640 if dense else 624) if slots else 1150
        self.score_width = 234 if slots else 431
        self.name_width = self.end-self.score_width-self.x-12
        self.name_size = (32 if dense else 34) if slots else 44
        self.step = self.name_size+10
        self.names = wrap(self.name,self.name_width,self.name_size,True)
        self.id_long = self.ident and len(self.ident) > 13 and self.avatar
        top = max(self.step*max(1,len(self.names)) + (34 if self.ident and not self.id_long else 0),
                  self.face_size if self.avatar else 0)
        self.info = top + (34 if self.id_long else 0) + (34 if self.traits else 0)
        self.height = max((156 if dense else 186) if slots else 128,
                          self.info+24, 88+len(self.values)*36)

    def draw(self, c, y, art, i):
        cy = y+self.height/2
        if self.selected:
            c.rect(20,y,1180,y+self.height,'#153c4e','#63cec9')
        elif i%2 == 0:
            c.rect(20,y,1180,y+self.height,ROW)
        c.place(66,cy,self.position,self.rank,CYAN if self.selected else self.color,
                width=80,size=30,medal=66)
        y0 = min(cy-self.info/2, y+self.height-37-36*len(self.values)-self.step/2)
        name_y = y0+self.step/2
        c.paragraph(self.x,name_y+(len(self.names)-1)*self.step/2,self.names,
                    self.name_size,self.step,INK,True,width=self.name_width)
        if self.ident:
            xx = 118 if self.id_long else self.x
            yy = y0 + self.info - (34 if self.traits else 0) - 17
            c.text(xx,yy,'ID '+self.ident,21 if self.deck else 30,DIM,width=self.end-self.score_width-xx-10)
        if self.traits:
            c.text(118,y0+self.info-17,self.traits,21 if self.deck else 30,MUTED,
                   width=self.end-self.score_width-128)
        # Keep the first line of a long nickname level with the score; changes stay below.
        score_y = name_y if self.names else cy-19*len(self.values)
        score_y = min(score_y,y+self.height-37-36*len(self.values))
        c.text(self.end,score_y,self.score,43 if self.deck else 54,INK,True,'right',self.score_width)
        for j, (label,value) in enumerate(self.values):
            py = score_y+49+j*36
            c.text(self.end-self.score_width,py,label,21 if self.deck else 29,MUTED,width=self.score_width*.41)
            c.delta(self.end,py,value,27 if self.deck else 39,self.score_width*.56)
        for card,kind,identity,slot,value,rank in self.cards:
            if kind == 'avatar':
                x, yy, w, h = 118, y0, self.face_size, self.face_size
            else:
                wide = kind == 'support'
                if self.dense:
                    w, h = (90,50) if wide else (62,82)
                    x = 720+100*slot-w/2
                    yy = cy+(18 if wide else -68)
                else:
                    w, h = (94,52) if wide else (71,94)
                    x = 702+106*slot-w/2
                    yy = cy+(25 if wide else -78)
            card_face(c,card,kind,identity,x,yy,w,h,art,level=value,rank=rank,growth=True)


def _banner(c,event,assets,labels,title,server,status):
    y = 45
    if assets.get(event.banner) is not None:
        c.paste(assets[event.banner],110,y,980,420,radius=7)
        y += 443
    for text in title:
        c.text(40,y+41,text,61,INK,True,width=1120)
        y += 80
    c.text(40,y+51,f'挑战演出      #{event.event_id}',37,'#bde6ff',True,width=540)
    c.text(40,y+112,server+' '+REGIONS[event.server].zone_label+'    '+status,34,
           CYAN if status == '进行中' else MUTED,width=548)
    for i,(name,t) in enumerate(labels):
        c.text(640,y+51+i*61,name,33,MUTED)
        c.text(1160,y+51+i*61,stamp(t,event.server,'%Y/%m/%d  %H:%M'),39,INK,True,'right',370)
    c.line(40,y+182,1160,'#39415e',2)


def _board_label(c, y, title, board, total, assets, subtitle):
    if total:
        c.heading(y+62,'总榜',subtitle,size=40,inset=35)
    else:
        jacket = assets.get(board.song.jacket)
        if jacket is not None:
            c.paste(jacket,34,y+22,96,96,radius=6)
        x = 151 if jacket is not None else 36
        for i,line in enumerate(title):
            c.text(x,y+49+i*54,line,40,INK,True,width=795)
        c.text(x,y+51+len(title)*54,'单曲榜   #'+board.song.music_id,26,MUTED)
        if subtitle:
            c.text(1165,y+66,subtitle,31,DIM,align='right',width=205)
    c.line(20,y+_board_height(total,title),1180,'#40435c',2)


def _board_height(total,title):
    return 116 if total else 86+54*len(title)


def _label(answer,board):
    if not any(value is not None for value in board.scores):
        return '暂时无法获取'
    if getattr(board,'stale',False) or getattr(board,'freshness','') == 'stale':
        return '旧快照'
    if answer.historical:
        return '本地历史'
    if board.quality != 'valid':
        return board.status
    return ''


@reclaim_after_render
def render(answer, *, assets, load, display_time, server_label, timezone_label, catalogs=({}, {}),
           bonus_marks=(), song_bands=None):
    if answer.event is None or answer.message or answer.request.numeric_only or not (answer.boards or answer.total):
        return ()
    event = answer.event
    boards = ((answer.total,) if answer.total else ()) + answer.boards
    title = wrap(event.title,1120,61,True)
    labels = (('活动开始',event.start_ms),('活动结束',event.end_ms))
    top = 45 + (443 if assets.get(event.banner) is not None else 0) + len(title)*80 + 182
    height = top
    blocks, requests, marks = [], set(), set()
    dense = len(answer.ranks) >= 40
    colors = tones(answer.ranks)
    notes = list(answer.ranking_notes)
    if event.stale:
        notes.append('活动资料为旧快照')
    for board in boards:
        total = board is answer.total
        name = () if total else wrap(board.song.title or f'曲目 {board.song.music_id}',798,40,True)
        heading = _board_height(total,name)
        height += heading
        changes, plots = answer.timeline(board) if answer.trend else ({}, ())
        entries = []
        for i,p in enumerate(answer.ranks):
            item = _Entry(answer,board,p,changes,catalogs,requests,marks,dense)
            if answer.trend:
                item.color = colors[p]
            entries.append(item)
            height += item.height
            if dense and i and i%20 == 0:
                height += heading
        charts = []
        for plot in plots:
            shades = [colors.get(int(line.label[1:]), MUTED) for line in plot.lines]
            title_text = plot.title.split(' · ')[0]
            if (answer.request.mode == 'discrete' and len(plots) == 1
                    and plot.start_ms is not None and plot.end_ms is not None
                    and plot.end_ms-plot.start_ms < DAY and plot.start_ms == event.start_ms):
                title_text = '本期全程'
            chart = Chart(replace(plot,title=title_text), shades, event=True)
            charts.append(chart)
            height += chart.height
        if answer.trend:
            history = answer.total_history if total else answer.history_for(board)
            if history.warning:
                notes.append(history.warning)
        if ((total and board.source=='haneoka' and any(board.score(p) == 0 for p in answer.ranks))
                or (not total and 'source_zero' in board.value_states)):
            notes.append('来源零值含义未确认')
        blocks.append((board,name,heading,entries,charts))
        height += 24
    foot = [line for note in dict.fromkeys(notes) if note for line in wrap(note,1096,31)]
    total_height = height + 40 + 45 * len(foot)
    with canvas_budget(WIDTH, total_height), prepared_render_assets(requests, load or (lambda *_:None), marks) as art:
        c = Sheet(total_height)
        _banner(c,event,assets,labels,title,server_label,answer.event_status_label)
        y = top
        for board,name,heading,entries,charts in blocks:
            for i,item in enumerate(entries):
                if i == 0 or dense and i%20 == 0:
                    _board_label(c,y,name,board,board is answer.total,assets,_label(answer,board))
                    y += heading
                item.draw(c,y,art,i)
                y += item.height
            for chart in charts:
                chart.draw(c,y)
                y += chart.height
            y += 24
        for line in foot:
            c.text(52,y+23,line,31,DIM)
            y += 45
        return (CutoffPage(c.encode(),captured_text(answer)),)
