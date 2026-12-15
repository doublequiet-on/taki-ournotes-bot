# L3
# Input: Pure InfoAnswer views and an injected validated artwork loader.
# Output: Image parts with fallback text and character commands for textual delivery.
# Pos: Rendering / Information; activity, gacha and character layouts.
# Effects: Pillow encoding and injected artwork loading only; no queries or QQ.
"""Information pages use the same typography and palette as card/song pages."""
from dataclasses import dataclass, replace

from ..query.contracts.info import InfoAnswer, InfoRow, RankingPlot, row_text
from . import readable_pages, rotating_layout
from .haneoka_theme import Canvas, ACCENT, INK, MUTED, SOFT, SURFACE, frame, lines, prepare_assets, icon
from .image_output import ImageBudgetError, reclaim_after_render

WIDTH = 1080
LEFT, RIGHT = 54, 1026


@dataclass(frozen=True)
class InfoPage:
    text: str
    image: bytes
    commands: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Block:
    height: int
    text: str = ""
    title: tuple[str, ...] = ()
    label: tuple[str, ...] = ()
    body: tuple[str, ...] = ()
    command: tuple[str, ...] = ()
    image_url: str = ""
    image_kind: str = "square"
    rarity: int | None = None
    kind: str = "row"
    show_image: bool = False
    children: tuple = ()
    attribute_url: str = ""
    icons: tuple = ()
    game_icon: str = ''
    hidden_commands: tuple[str, ...] = ()
    plot: RankingPlot | None = None
    highlight: bool = False


def _picture_size(kind):
    return {"wide": (290, 164), "portrait": (156, 234)}.get(kind, (152, 152))


def _content_width(row, force_image=False):
    return RIGHT - LEFT - (_picture_size(row.image_kind)[0] + 28 if row.image_url or force_image else 0)


def _body_height(body):
    return sum(40 if value else 14 for value in body)


def _row(row, *, width=None, body=None, title=True, image=True, command=True, continued=False, force_image=False):
    width = width or _content_width(row, force_image)
    title_lines = lines(row.title + ("（续）" if continued else ""), width, 32, True) if title and row.title else ()
    label_lines = lines(row.label, width, 24) if title and row.label else ()
    body_lines = tuple(line for paragraph in row.body for line in (*lines(paragraph, width, 28), "")) if body is None else body
    if body_lines and body_lines[-1] == "":
        body_lines = body_lines[:-1]
    command_lines = lines(row.command, width, 24) if command and row.command else ()
    text_h = len(title_lines) * 44 + len(label_lines) * 34 + _body_height(body_lines)
    text_h += len(command_lines) * 34 + (12 if command_lines and text_h else 0)
    art_h = _picture_size(row.image_kind)[1] if image and (row.image_url or force_image) else 0
    text = row_text(row) if body is None else "\n".join(v for v in (
        row.title if title else "", row.label if title else "", *body_lines, row.command if command else "") if v)
    return _Block(max(art_h, text_h, 40) + 40 + (60 if any(row.icons) else 0), text, title_lines, label_lines,
                  body_lines, command_lines, row.image_url if image else "", row.image_kind,
                  row.rarity, show_image=image and bool(row.image_url or force_image),attribute_url=row.attribute_url,icons=row.icons,game_icon=row.game_icon,
                  hidden_commands=(row.command,) if row.command and not command and body is None else ())


def _row_blocks(row, limit, *, force_image=False, show_command=True):
    """Keep a list item whole when possible; split unusually long prose by lines."""
    if row.kind == 'bonus':
        art_w,art_h=(168,96) if row.image_kind=='wide' else (96,128) if row.image_kind=='portrait' else (96,96)
        title = lines(row.title, 924-(art_w+24 if row.image_url else 0), 30, True)
        children = []
        for table_row in row.table:
            label, *cells = table_row
            # A table is typography only: every captured label/value is retained.
            wrapped = tuple(tuple(lines(value, 126, 26)) for value in cells)
            if len(cells) != 5:
                break
            children.append(_Block(max(len(lines(label, 230, 26)), max(map(len, wrapped))) * 36 + 24,
                                   title=lines(label, 230, 26), children=wrapped))
        else:
            header=max(len(title)*44,art_h if row.image_url else 0)+24
            height = header + sum(child.height for child in children) + 44
            if children and height <= limit:
                return (_Block(height, row_text(row), title=title, kind='bonus', children=tuple(children),image_url=row.image_url,image_kind=row.image_kind),)
    whole = _row(row, force_image=force_image, command=show_command)
    if whole.height <= limit:
        return (whole,)
    # This is a single very long item, not a reason to crop it or shrink fonts.
    # Keep its first image, repeat its identifying heading on continuation parts.
    width = _content_width(row, force_image)
    paragraphs = [tuple(lines(value, width, 28)) for value in row.body]
    pending = [line for p in paragraphs for line in (*p, "")]
    if pending:
        pending.pop()
    first, result = True, []
    while pending:
        header = _row(row, body=(), command=False, image=first, continued=not first, force_image=force_image)
        capacity, used = 0, 0
        while capacity < len(pending) and used + (40 if pending[capacity] else 14) <= limit - header.height:
            used += 40 if pending[capacity] else 14
            capacity += 1
        if capacity < 1:
            raise ImageBudgetError("Information heading exceeds the readable page budget")
        # End at an existing paragraph boundary when one fits in this part.
        count = min(capacity, len(pending))
        if count < len(pending):
            boundary = max((i + 1 for i, value in enumerate(pending[:count]) if not value), default=0)
            if boundary:
                count = boundary
        chunk, pending = tuple(pending[:count]), pending[count:]
        block = _row(row, body=chunk, command=False, image=first, continued=not first, force_image=force_image)
        result.append(block)
        first = False
    if not result:
        raise ImageBudgetError("Information item exceeds the readable page budget")
    if row.command and show_command:
        last = result[-1]
        command = lines(row.command, width, 24)
        addition = len(command) * 34 + 12
        if last.height + addition <= limit:
            result[-1] = replace(last, height=last.height + addition,
                text=last.text + "\n" + row.command, command=command)
        else:
            result.append(_row(InfoRow(row.title, command=row.command), body=(), image=False, continued=True))
    elif row.command:
        result[-1] = replace(result[-1], text=result[-1].text+'\n'+row.command,
                             hidden_commands=(row.command,))
    return tuple(result)


def _standing_row(row):
    """Format C3/C4 fields; the displayed rank remains the producer's table label."""
    body=list(row.body)
    labels={
        'value':'已提供数值', 'source_zero':'来源零，业务含义未确认',
        'null':'来源为空', 'missing':'字段缺失', 'invalid':'数值无效',
        'legacy_unknown':'旧值语义未知',
    }
    replacements=[]
    if row.position is not None:
        replacements.append((f'响应位置：{row.position}', f'响应位置：T{row.position}（第{row.position}行）'))
    if row.point_state is not None:
        replacements.append(('积分状态：'+row.point_state,
            '积分状态：'+labels.get(row.point_state,'未声明状态')+'（'+row.point_state+'）'))
    for captured, visible in replacements:
        if captured in body:body[body.index(captured)]=visible
        else:body.append(visible)
    return replace(row,body=tuple(body))


def _blocks(view, limit):
    if view.presentation in {'activity', 'gacha'}:
        return rotating_layout.blocks(view, limit, _row_blocks)
    result = []
    rows=view.rows
    if view.presentation == 'arena':
        header = None
        for row in rows:
            if row.plot:
                height = 524 if any(line.points for line in row.plot.lines) else 84
                result.append(_Block(height, row_text(row), kind='plot', plot=row.plot))
                continue
            if row.kind == 'standing' and len(row.table) == 2:
                columns, values = row.table
                widths = {5: (135, 136, 348, 155, 198), 6: (116, 140, 142, 148, 126, 300),
                          7: (120, 224, 120, 120, 115, 115, 158)}[len(values)]
                if header != columns:
                    header = columns
                    result.append(_Block(64, kind='rank-heading', children=tuple(zip(widths, columns))))
                cells = tuple((w, lines(v, w-8, 25)) for w, v in zip(widths, values))
                height = max(len(cell) for _, cell in cells)*32 + 12
                result.append(_Block(height, row_text(row), kind='rank-row', children=cells, highlight=row.highlight))
                continue
            if row.kind == 'standing' and row.table:
                row=_standing_row(row)
                rank, name = row.table[0]
                ranks = lines(rank,88,24,True)
                names = lines(name, 550, 30, True)
                points = lines(row.body[0], 250, 30, True)
                identity = tuple(line for value in row.body[1:] for line in lines(value, 800, 24))
                height = max(max(len(names)*42, len(points)*42) + len(identity)*34 + 38,len(ranks)*32+44)
                if height <= limit:
                    result.append(_Block(height, row_text(row), title=ranks, label=names,
                                         body=identity, command=points, kind='standing',game_icon=row.game_icon))
                    continue
            child = _row(row, width=924-(_picture_size(row.image_kind)[0]+28 if row.image_url else 0))
            if child.height + 12 <= limit:
                result.append(_Block(child.height+12,row_text(row),kind='fact-card',
                                     children=(replace(child,kind='card-body'),)))
            else:
                result.extend(_row_blocks(row,limit))
        if view.hero_url:
            result.append(_Block(328,image_url=view.hero_url,kind='hero'))
        rows=()
    elif view.layout=='character':
        facts=tuple(row for row in rows if row.kind=='fact')
        fact_width=426 if view.hero_url else 796
        measured=tuple(_Block(max(len(lines(row.title,156,26))*36,
                                  sum(len(lines(p,fact_width,28))*40 for p in row.body))+24,
                              row_text(row),title=lines(row.title,156,26),
                              body=tuple(line for p in row.body for line in lines(p,fact_width,28))) for row in facts)
        height=max(860 if view.hero_url else 0,sum(b.height for b in measured))+24
        if (view.hero_url or facts) and height<=limit:
            result.append(_Block(height,'\n'.join(b.text for b in measured),image_url=view.hero_url,kind='profile',children=measured))
            rows=tuple(row for row in rows if row.kind!='fact')
        elif view.hero_url:
            result.append(_Block(min(860,limit),image_url=view.hero_url,kind='hero'))
    elif view.layout=='directory':
        groups={}
        for row in rows:groups.setdefault(row.group,[]).append(row)
        for group,people in groups.items():
            for start in range(0,len(people),5):
                children=tuple(_row(row,width=166,force_image=True,command=False) for row in people[start:start+5])
                art_h=max(180 if b.image_kind=='portrait' else 120 for b in children)
                result.append(_Block(art_h+max(b.height for b in children)+72,
                    '\n'.join(b.text for b in children), title=(group or '未分组',), kind='directory', children=children,
                    hidden_commands=tuple(command for child in children for command in child.hidden_commands)))
        rows=()
    elif view.hero_url or view.layout=='detail':
        result.append(_Block(344,image_url=view.hero_url,kind='hero'))
    links=tuple(row for row in rows if row.kind=='links') if view.layout=='character' else ()
    for row in rows:
        if row in links:continue
        result.extend(_row_blocks(row, limit, force_image=view.layout == "list",
                                  show_command=view.layout!='character' and view.presentation!='character'))
    for start in range(0,len(links),2):
        children=tuple(_row(row,width=468,command=False) for row in links[start:start+2])
        result.append(_Block(max(b.height for b in children), '\n'.join(b.text for b in children), kind='links', children=children,
                             hidden_commands=tuple(command for child in children for command in child.hidden_commands)))
    # Footnotes can be long (source warnings, aliases). Measure them as content,
    # so they never consume the fixed page frame or overlap the last item.
    for note in view.footer:
        wrapped = lines(note, RIGHT - LEFT, 24)
        capacity = max(1, (limit - 30) // 34)
        for start in range(0, len(wrapped), capacity):
            chunk = wrapped[start:start + capacity]
            result.append(_Block(len(chunk) * 34 + 30, "\n".join(chunk), body=chunk, kind="note"))
    if not result:
        result.append(_Block(84, "暂无可展示资料。", body=("暂无可展示资料。",), kind="note"))
    return tuple(result)


def _draw_block(c, block, y, load, *, left=LEFT, right=RIGHT):
    if isinstance(block, rotating_layout.Panel):
        rotating_layout.draw(c, block, y, load)
        return
    if block.kind in {'fact-card','bonus'}:
        c.box((left,y+2,right,y+block.height-12),'#ffffff',20)
        if block.kind=='fact-card':
            _draw_block(c,block.children[0],y+4,load,left=left+24,right=right-24)
            return
        cy=y+28
        tx=left+24
        if block.image_url:
            w,h=(168,96) if block.image_kind=='wide' else (96,128) if block.image_kind=='portrait' else (96,96)
            c.paste(load(block.image_url,_picture_size(block.image_kind)),tx,cy,w,h,True,radius=6)
            tx+=w+24
        for value in block.title:
            c.text(tx,cy+18,value,30,ACCENT,True);cy+=44
        if block.image_url:cy=max(cy,y+28+h)
        cy+=24
        for child in block.children:
            c.box((left+270,cy-4,right-24,cy+child.height-16),SURFACE,10)
            for i,value in enumerate(child.title):c.text(left+24,cy+18+i*36,value,26,MUTED)
            for i,values in enumerate(child.children):
                for j,value in enumerate(values):c.text(left+282+i*130,cy+18+j*36,value,26,INK)
            cy+=child.height
        return
    if block.kind == 'plot':
        from .ranking_layout import draw_plot
        draw_plot(c, block.plot, (left, y, right-left, block.height))
        return
    if block.kind in {'rank-row', 'rank-heading'}:
        heading = block.kind == 'rank-heading'
        if block.highlight:
            c.draw.rounded_rectangle((left, y, right, y+block.height-2), radius=8, outline='#139ca8', width=3)
        else:
            c.line(left, y+block.height-2, right, '#e5e0e9')
        x = left
        for width, cell in block.children:
            wrapped = lines(cell, width-8, 24, True) if heading else cell
            for i, value in enumerate(wrapped):
                c.text(x+width/2, y+block.height/2+(i-(len(wrapped)-1)/2)*30, value,
                       24 if heading else 25, ACCENT if heading else INK, heading, 'center')
            x += width
        return
    if block.kind=='standing':
        c.box((left,y+2,right,y+block.height-8),'#ffffff',14)
        badge=icon(block.game_icon,84,84) if block.game_icon else None
        if badge is not None:c.paste(badge,left+22,y+(block.height-84)/2,84,84,True)
        else:
            for i,value in enumerate(block.title):
                c.text(left+64,y+(block.height-6)/2+(i-(len(block.title)-1)/2)*32,value,24,ACCENT,True,'center')
        for i,value in enumerate(block.label):c.text(left+138,y+34+i*42,value,30,INK,True)
        for i,value in enumerate(block.command):c.text(right-24,y+34+i*42,value,30,ACCENT,True,'right')
        cy=y+max(len(block.label),len(block.command))*42+24
        for i,value in enumerate(block.body):c.text(left+138,cy+i*34,value,24,MUTED)
        return
    if block.kind=='profile':
        if block.image_url:
            h=min(860,block.height-24)
            c.paste(load(block.image_url,(330,h)),LEFT,y,330,h,True)
        cy=y
        label_x,value_x=(424,600) if block.image_url else (LEFT,LEFT+176)
        for child in block.children:
            for i,value in enumerate(child.title):c.text(label_x,cy+18+i*36,value,26,MUTED)
            for i,value in enumerate(child.body):c.text(value_x,cy+20+i*40,value,28)
            cy+=child.height
        return
    if block.kind=='directory':
        c.line(LEFT,y,RIGHT,'#e1dce7');c.text(LEFT,y+34,block.title[0],32,INK,True)
        art_h=max(180 if b.image_kind=='portrait' else 120 for b in block.children)
        for i,child in enumerate(block.children):
            x=round(LEFT+i*(RIGHT-LEFT)/5);w,h=(120,180) if child.image_kind=='portrait' else (120,120)
            c.paste(load(child.image_url,(w,h)),x+24,y+72,w,h,True,radius=60 if h==w else 8)
            cy=y+72+art_h+16
            for value in child.title:c.text(x+90,cy+22,value,32,INK,True,'center');cy+=44
            for value in child.label:c.text(x+90,cy+17,value,24,ACCENT,align='center');cy+=34
            for value in child.body:
                if value:c.text(x+90,cy+20,value,28,align='center')
                cy+=40 if value else 14
            for value in child.command:c.text(x+90,cy+17,value,24,ACCENT,align='center');cy+=34
        return
    if block.kind=='links':
        for i,child in enumerate(block.children):_draw_block(c,child,y,load,left=LEFT+i*504,right=LEFT+i*504+468)
        return
    if block.kind == "hero":
        c.box((30, y, 1050, y + block.height - 18), SURFACE, 24)
        c.paste(load(block.image_url, (972, block.height - 48)), LEFT, y + 12,
                972, block.height - 48, True, radius=16)
        return
    if block.kind == "note":
        for i, value in enumerate(block.body):
            c.text(LEFT, y + 18 + i * 34, value, 24, MUTED)
        return
    if block.kind!='card-body':c.line(left, y, right, '#e1dce7')
    x, cy = left, y + 20
    if block.show_image:
        w, h = _picture_size(block.image_kind)
        if block.rarity is not None:
            border = frame(w, h, block.rarity)
            c.image.paste(border, (x - 4, cy - 4), border)
        c.paste(load(block.image_url, (w, h)), x, cy, w, h, True, radius=8)
        if block.rarity is not None:
            bw=max(40,min(72,w//3));bh=round(bw*.72)
            c.rarity_badge(block.rarity,x+w-6,cy+h-6,bw,bh)
        if block.attribute_url:
            c.paste(load(block.attribute_url,(32,32)),x+2,cy+2,32,32,True)
        x += w + 28
    for value in block.title:
        c.text(x, cy + 22, value, 32, INK, True)
        cy += 44
    for value in block.label:
        c.text(x, cy + 17, value, 24, ACCENT)
        cy += 34
    for value in block.body:
        if value:
            c.text(x, cy + 20, value, 28, INK)
        cy += 40 if value else 14
    if block.command:
        cy += 12
        for value in block.command:
            c.text(x, cy + 17, value, 24, ACCENT)
            cy += 34
    for i,url in enumerate(block.icons):
        if url:
            if '/Icon_gekisou_' in url:c.box((x+i*60-3,y+block.height-63,x+i*60+51,y+block.height-9),'#33333d',8)
            c.paste(load(url,(48,48)),x+i*60,y+block.height-60,48,48,True)


@reclaim_after_render
def render_info(answer: InfoAnswer, *, load=None, try_full_activity=False, load_profile=None,
                capture=None, art=None, locale='zh') -> tuple[InfoPage, ...]:
    """Render captured views; loader returns owned images and no source is imported."""
    if not answer.views:
        return ()
    if answer.catalog_only:
        return ()
    if answer.status == 'success' and len(answer.views) == 1:
        view = answer.views[0]
        if view.characters:
            from .character_layout import render_character
            commands = tuple(row.command for row in view.rows if row.command)
            if capture:
                from .profile_html import build_character
                sheet = build_character(view, locale)
                return (InfoPage(answer.text, capture(sheet), commands),) if sheet else ()
            return (InfoPage(answer.text, render_character(view, load), commands),)
        if view.activity_sheet or view.gacha_sheet:
            from .event_gacha_layout import render_sheet
            if capture:
                from .event_gacha_html import build_event_gacha
                sheet = build_event_gacha(view, art, locale)
                return (InfoPage(answer.text, capture(sheet)),) if sheet else ()
            return (InfoPage(answer.text, render_sheet(view, load)),)
    if answer.status != "success":
        view = answer.views[0]
        if view.presentation != 'arena' or not (
                answer.status in {'partial', 'no_history'} or
                answer.status == 'data_unavailable' and any(row.plot for row in view.rows)):
            return ()
    if len(answer.views) == 1 and answer.views[0].arena is not None:
        if capture:
            view = answer.views[0]
            if view.arena.standings is None:
                from .profile_html import build_stage
                sheet = build_stage(view.arena)
            else:
                from .arena_rank_html import build_arena_rank
                sheet = build_arena_rank(view, art, load_profile)
            return (InfoPage(answer.text, capture(sheet)),) if sheet else ()
        from .arena_layout import render_arena
        return (InfoPage(answer.text, render_arena(answer.views[0], load, load_profile)),)
    assets = {}

    def artwork(url, size):
        key = (url, size)
        if key not in assets:
            assets[key] = load(url, size) if load and url else None
        return assets[key]

    pages = []
    try:
        for view in answer.views:
            # Public snapshots must keep their captured quality on every continuation image.
            quality_rows=tuple(row for row in view.rows if row.title == '观测时间') if view.presentation == 'arena' else ()
            timestamps=tuple(value for row in quality_rows for value in (row.title,*row.body))
            quality_text=timestamps
            if view.presentation == 'arena':
                quality_text += view.footer
            quality_lines=tuple(line for value in view.footer for line in lines(value,972,24)) if quality_text else ()
            content_view=replace(view,rows=tuple(row for row in view.rows if row not in quality_rows),footer=()) if quality_text else view
            title = lines(view.title, 820, 44, True)
            subtitle = lines(view.subtitle, 972, 24) if view.subtitle else ()
            subtitle += tuple(line for value in timestamps for line in lines(value, 972, 24))
            head = 52 + len(title) * 56 + len(subtitle) * 34 + 28
            quality_height=len(quality_lines)*34+(24 if quality_lines else 0)
            fixed = head + 46+quality_height
            limit = min(readable_pages.MAX_IMAGE_EDGE, readable_pages.MAX_IMAGE_PIXELS // WIDTH) - fixed
            if limit < 120:
                raise ImageBudgetError("Information page heading exceeds the readable budget")
            blocks = _blocks(content_view, limit)
            requests=set();badges=set()
            def collect(block):
                if isinstance(block, rotating_layout.Panel):
                    requests.update(block.requests)
                    badges.update(block.badges)
                    return
                if block.image_url:
                    if block.kind=='profile':size=(330,min(860,block.height-24))
                    elif block.kind=='hero':size=(972,block.height-48)
                    else:size=_picture_size(block.image_kind)
                    requests.add((block.image_url,size))
                for url in block.icons:
                    if url:requests.add((url,(48,48)))
                if block.game_icon:badges.add(block.game_icon)
                if block.attribute_url:requests.add((block.attribute_url,(32,32)))
                rarity={2:'R',3:'SR',4:'SSR',20:'BD',10:'EX'}.get(block.rarity)
                if rarity:badges.add(f'RarityIconCenter_{rarity}.png')
                for child in block.children:
                    if not isinstance(child,_Block):continue
                    if block.kind=='directory':
                        if child.image_url:requests.add((child.image_url,(120,180) if child.image_kind=='portrait' else (120,120)))
                    else:collect(child)
            for block in blocks:collect(block)
            requests.difference_update(assets)
            assets.update(prepare_assets(requests,load or (lambda *a:None),badges))

            def paint(start, stop, height):
                c = Canvas(WIDTH, height)
                try:
                    cy = 52
                    for value in title:
                        c.text(LEFT, cy + 28, value, 44, INK, True)
                        cy += 56
                    c.box((926, 54, 1026, 94), SOFT, 20)
                    c.text(976, 74, 'Taki', 22, '#3d417b', True, 'center')
                    for value in subtitle:
                        c.text(LEFT, cy + 17, value, 24, MUTED)
                        cy += 34
                    y = head
                    for block in blocks[start:stop]:
                        _draw_block(c, block, y, artwork)
                        y += block.height
                    if quality_lines:
                        top=height-46-quality_height
                        c.line(LEFT,top,RIGHT)
                        for i,line in enumerate(quality_lines):c.text(LEFT,top+26+i*34,line,24,MUTED)
                    c.text(LEFT, height - 22, 'Taki · Our Notes', 18, MUTED)
                    if start or stop < len(blocks):
                        c.text(RIGHT, height - 22, '内容续图' if start else '内容见后续图片', 18, MUTED, align='right')
                    return c.image
                except Exception:
                    c.image.close()
                    raise

            heights = tuple(block.height for block in blocks)
            parts = ()
            full_height = fixed + sum(heights)
            if (try_full_activity and view.presentation == 'activity' and heights
                    and full_height > 2800
                    and full_height <= min(readable_pages.MAX_IMAGE_EDGE, readable_pages.MAX_IMAGE_PIXELS // WIDTH)):
                try:
                    raw = readable_pages.encode_image(paint(0, len(blocks), full_height),
                                                      close_input=True, preserve_size=True)
                except ImageBudgetError:
                    pass  # Keep the established whole-block pagination below.
                else:
                    parts = (readable_pages.ImagePart(raw, 0, len(blocks)),)
            if not parts:
                parts = readable_pages.render_parts(heights, WIDTH, fixed, paint,
                                                    max_height=None if view.layout=='activity-summary' else 2800 if view.presentation in {'activity','gacha'} else None)
            for part in parts:
                page_blocks = blocks[part.start:part.stop]
                text = '\n'.join(v for v in (view.title, view.subtitle,
                    *(block.text for block in page_blocks), *quality_text) if v)
                commands = (tuple(command for block in page_blocks for command in block.hidden_commands)
                            if view.presentation == 'character' or view.layout == 'character' else ())
                pages.append(InfoPage(text, part.image, commands))
        return tuple(pages)
    finally:
        for asset in assets.values():
            if asset is not None:
                asset.close()
