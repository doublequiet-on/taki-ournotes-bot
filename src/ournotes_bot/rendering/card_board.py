"""Our Notes card lists. One horizontal strip per member or complete cast."""
from math import sqrt
import re

from PIL import Image, ImageDraw, ImageOps

from ..data import SupportCard, localized_text
from ..domain.attributes import ATTRIBUTE_NAMES
from ..domain.query_images import MAX_IMAGE_EDGE, MAX_IMAGE_PIXELS
from .card_rows import rows, skill_slots
from .haneoka_theme import font, icon as game_icon, lines, prepared_render_assets
from .image_output import canvas_budget, encode_image, reclaim_after_render
from .labels import label as ui_label
from .night_assets import icon
from .readable_pages import ImagePart

_BASE = "#1c1a32"
_INK = "#fcfcfd"
_MUTED = "#ced6f1"
_RARITY = {2: "R", 3: "SR", 4: "SSR", 10: "EX", 20: "BD"}
_MARKS = {1: "Red", 2: "Blue", 3: "Green", 4: "Yellow", 5: "Purple"}
_ART = {"member-list": (498, 663), "support-list": (660, 372)}
_FACE = (234, 234)
_ICON = (60, 60)
_MISSION_COLORS = {"JUST": "#62cde2", "COMBO": "#e480b3", "LUCK": "#f3be6e"}
_STRIP_H = 171


def _text(draw, x, y, value, size, color=_INK, *, bold=True, left=False):
    f = font(size, bold, value.isascii())
    a, b, c, d = draw.textbbox((0, 0), value, font=f)
    draw.text((round(x-(a if left else (a+c)/2)), round(y-(b+d)/2)), value, font=f, fill=color)


def _reading(canvas, x, y, value, width):
    # Center the ink including the smaller unit. Very wide readings shrink
    # together, so fractions, signs and units never run into the divider.
    parts = re.fullmatch(r"(上限|最多|最大|Cap |Max )?([+-]?\d+(?:\.\d+)?)(%|pt|秒|次|回|×|s| LIFE)?", value)
    run = parts.groups() if parts else ("", value, "")
    fonts = [font(54 if i == 1 else 39, True, (v or "").isascii()) for i, v in enumerate(run)]
    w = sum(round(f.getlength(v)) + 2 for f, v in zip(fonts, run) if v)
    with Image.new("RGBA", (w+18, 90)) as layer:
        d = ImageDraw.Draw(layer)
        pos = 9
        for i, (f, v) in enumerate(zip(fonts, run)):
            if v:
                d.text((pos, 66), v, font=f, fill="white", anchor="ls")
                pos += round(f.getlength(v)) + 2
        box = layer.getbbox()
        if not box:
            return 0
        with layer.crop(box) as ink:
            w = min(ink.width, width)
            target = (round(x-w/2), y-66+box[1])
            if w == ink.width:
                canvas.paste(ink, target, None if canvas.mode == "RGBA" else ink)
            else:
                with ink.resize((w, ink.height), Image.Resampling.LANCZOS) as reduced:
                    canvas.paste(reduced, target, None if canvas.mode == "RGBA" else reduced)
            return w


def _identity(people, width, locale):
    solo = len(people) == 1
    side = 234 if solo else 138 if len(people) == 2 else 96
    gap = 48 if len(people) == 2 else 18
    captions = []
    for person in people:
        names = person.get("name", {})
        display = names.get(locale) or names.get("zh") or names.get("ja") or "—"
        parts = display.split(" / ")
        available = width if solo else width-side-45
        main = 63 if solo else (57 if len(people) == 2 else 54)
        sub = 51 if solo else 45
        labels = [(s, main, _INK) for s in lines(parts[-1], available, main, True)]
        for other in parts[:-1]:
            labels.extend((s, sub, _MUTED) for s in lines(other, available, sub))
        label_height = sum(sz+12 for _, sz, _ in labels)
        height = side+36+label_height if solo else max(side, label_height)
        captions.append((person, labels, label_height, height))
    return side, gap, captions, sum(c[3] for c in captions) + gap*(len(people)-1)


def _portrait(image, source, left, top, side, color):
    if not isinstance(color, str) or not re.fullmatch("#[A-Fa-f0-9]{6}", color):
        color = "#8293c3"
    # Supersample the two fine rims independently of the square icon.
    sz = side+12
    with Image.new("RGBA", (sz*2, sz*2)) as layer:
        d = ImageDraw.Draw(layer)
        d.ellipse((0, 0, 2*sz-1, 2*sz-1), fill=color)
        d.ellipse((12, 12, 2*sz-13, 2*sz-13), fill=_BASE)
        area = (2*side-12, 2*side-12)
        with Image.new("L", area) as mask:
            ImageDraw.Draw(mask).ellipse((0, 0, area[0]-1, area[1]-1), fill=255)
            if source is not None:
                with ImageOps.fit(source, area, Image.Resampling.LANCZOS) as face:
                    layer.paste(face, (18, 18), mask)
            else:
                layer.paste("#344573", (18, 18, 18+area[0], 18+area[1]), mask)
        with layer.resize((sz, sz), Image.Resampling.LANCZOS) as stamp:
            image.paste(stamp, (left-6, top-6), stamp)


def _draw_people(image, identity, rail, top, assets):
    side, gap, captions, _ = identity
    solo = len(captions) == 1
    draw = ImageDraw.Draw(image)
    for person, labels, label_height, height in captions:
        x = (rail-side)//2 if solo else 12
        y = top if solo else top+(height-side)//2
        _portrait(image, assets.get((person.get("face"), _FACE)), x, y, side, person.get("color"))
        cy = top+side+36 if solo else top+(height-label_height)//2
        for s, size, color in labels:
            _text(draw, rail//2 if solo else x+side+33, cy+(size+12)//2, s, size, color,
                  bold=color == _INK, left=not solo)
            cy += size+12
        top += height+gap


def _number(image, x, y, card_id, compact):
    draw = ImageDraw.Draw(image, "RGBA")
    size, height, cut = (46, 60, 14) if compact else (56, 74, 21)
    number = f"#{card_id}"
    w = round(font(size, True, True).getlength(number)) + 26 + cut
    draw.polygon([(x,y-height), (x+w,y-height), (x+w-cut,y-1), (x,y-1)], fill=(17, 18, 37, 235))
    draw.line((x, y-height, x+w-1, y-height), fill=(209,216,244,165), width=2)
    _text(draw, x+(w-cut/2)/2, y-height/2, number, size)


def _paint_tile(image, card, assets, x, top, locale, details):
    support = isinstance(card, SupportCard)
    family = "support-list" if support else "member-list"
    w, h = _ART[family]
    bottom = top+h
    draw = ImageDraw.Draw(image)
    draw.rectangle((x, top, x+w-1, bottom-1), fill="#11162b")
    art = assets.get((card.thumbnail_url, (w, h)))
    if art is not None:
        with ImageOps.fit(art, (w-20, h-20), Image.Resampling.LANCZOS) as picture:
            image.paste(picture, (x+10, top+10), picture if picture.mode == "RGBA" else None)
    else:
        _text(draw, x+w//2, top+h//2, "—", 56, _MUTED)
    frame = icon(f"{family}/media/frame-{_RARITY.get(card.rarity)}.png", (w,h), stretch=True)
    if frame is not None:
        with frame:
            image.paste(frame, (x, top), frame)
    else:
        draw.rectangle((x+6, top+6, x+w-7, bottom-7), outline="#8c9fc5", width=5)
    # Some banners have a face in the upper-left or lower-left corner.
    size = 54 if support and card.id in (51, 58, 63) else 81
    inset = 18 if support else 11
    mark = icon(f"{family}/media/attr-{_MARKS.get(card.card_type)}.png", (size,size))
    if mark is not None:
        with mark:
            image.paste(mark, (x+inset, top+inset), mark)
    elif card.card_type in ATTRIBUTE_NAMES:
        name = ui_label(ATTRIBUTE_NAMES[card.card_type], locale)
        tw = int(font(32, True, name.isascii()).getlength(name))
        draw.rectangle((x+inset, top+inset, x+inset+tw+18, top+inset+45), fill=_BASE)
        _text(draw, x+inset+9, top+inset+23, name, 32, left=True)
    _number(image, x+11, bottom-11, card.id, support and card.id in (65, 68, 75))
    _skills(image, card, assets, x+6, bottom, support, locale)
    for i, line in enumerate(details):
        _text(draw, x+w//2, bottom+_STRIP_H+51+i*66, line, 46, _MUTED)


def _heading(image, slot, assets, mid, top, width):
    d = ImageDraw.Draw(image)
    names = slot.heading.splitlines()
    size = 36 if len(names) > 1 else 45
    reserved = (81 if slot.mission else 0) + (9 if names else 0) + 60
    def measure():
        return max((font(size, True, name.isascii()).getlength(name) for name in names), default=0)
    text_width = measure()
    if names and text_width > width-reserved:
        size = max(1, int(size*(width-reserved)/text_width))
        text_width = measure()
    pos = round(mid-(reserved+text_width)/2)
    cy = top+51
    mark = assets.get((slot.icon, _ICON))
    if mark is None:
        _text(d, pos+30, cy, slot.label, 40, _MUTED)
    else:
        image.paste(mark, (pos+(60-mark.width)//2, cy-mark.height//2), mark if mark.mode == "RGBA" else None)
    for i, name in enumerate(names):
        _text(d, pos+69+text_width/2, cy+(i*2-len(names)+1)*17, name, size, "white")
    if slot.mission:
        color = _MISSION_COLORS[slot.mission]
        mark = game_icon(f"gekisou-{slot.mission.lower()}.png", 78, 78)
        end = round(mid+(reserved+text_width)/2)
        if mark is None:
            _text(d, end-39, cy, slot.mission[0], 48, color)
        else:
            with Image.new("RGBA", mark.size, color) as tint:
                tint.putalpha(mark.getchannel("A").point(lambda a: a*1.75))
                image.paste(tint, (end-39-mark.width//2, cy-mark.height//2), tint)


def _skills(image, card, assets, left, top, support, locale):
    slots = skill_slots(card, locale)
    w = 648 if support else 486
    d = ImageDraw.Draw(image)
    for i in range(_STRIP_H):
        t = i / (_STRIP_H-1)
        rgb = tuple(round(a+(b-a)*t) for a,b in ((33,20), (44,24), (80,46)))
        d.line((left,top+i,left+w-1,top+i), fill=rgb)
    col = w // len(slots)
    for i, slot in enumerate(slots):
        x = left + i*col
        if i:
            d.line((x,top+18,x,top+_STRIP_H-16), fill="#59668f")
        mid = x+col//2
        _heading(image, slot, assets, mid, top, col-6)
        _reading(image, mid, top+141, slot.reading, col-(27 if i == 0 and not support else 15))


def _details(card, locale, live_details):
    if not live_details:
        return ()
    value = card.catalog.get("live_score_summary") if locale == "zh" else None
    if value and "发动时 LIFE" in value:
        value = value.replace(" 则+", "\n得分改为 +")
    if not value:
        skill = next((s for s in card.skills if s.kind == "liveSkill"), None)
        if not skill:
            return ()
        value = localized_text(skill, "description", locale)
    return lines(value.replace(" · ", " ").replace("；", "\n"), 480, 46, True)


def _assets(group, size):
    for person in group.people:
        if person.get("face"):
            yield person["face"], _FACE
    for card in group.cards:
        if card.thumbnail_url:
            yield card.thumbnail_url, size
        for url in card.catalog.get("skill_icons", ()):
            if url:
                yield url, _ICON


@reclaim_after_render
def render(cards, locale, *, load, characters=(), bands=(), notice="", live_details=False, release_days=None, date_label=""):
    groups = rows(cards, characters=characters, bands=bands, release_days=release_days)
    records = tuple(card for g in groups for card in g.cards)
    support = isinstance(records[0], SupportCard)
    size = _ART["support-list" if support else "member-list"]
    rail = 480 if any(len(g.people)>1 for g in groups) else 366
    width = rail+144+max(len(g.cards) for g in groups)*(size[0]+36)-36
    measured = []
    heading = lines(date_label, width-96, 52) if date_label else ()
    y = 48 + 74*len(heading)
    for i, g in enumerate(groups):
        if i:
            y += 99 if g.band != groups[i-1].band else 75
        identity = _identity(g.people, rail, locale)
        detail = [_details(c, locale, live_details and not support) for c in g.cards]
        captions = 66*max(map(len, detail)) + (48 if any(detail) else 0)
        height = max(identity[3], size[1]+_STRIP_H+captions)
        measured.append((g, identity, y, height, detail))
        y += height
    # Keep actionable warnings. Normal catalogue age is already in the text fallback.
    notices = [] if notice in ("", ui_label("资料新鲜度：新鲜", locale),
                               ui_label("资料新鲜度：未知", locale)) else [notice]
    if any(c.catalog.get("detail_stale") for c in cards):
        notices.append(ui_label("部分详情使用上次有效缓存。", locale))
    if any(not c.catalog.get("detail_loaded") for c in cards):
        notices.append(ui_label("部分技能资料未获取，未知分类不会当作无技能。", locale))
    notes = lines(" ".join(notices), width-96, 44) if notices else ()
    height = y + 48 + 62*len(notes)
    scale = min(1, MAX_IMAGE_EDGE / max(width, height), sqrt(MAX_IMAGE_PIXELS / (width*height)))
    # Use a single output canvas. A growing roster may outgrow the source
    # raster budget, so composite measured rows at the same ratio throughout.
    with canvas_budget(width, height):
        canvas = Image.new("RGB", (max(1,int(width*scale)), max(1,int(height*scale))), _BASE)
        previous = None
        try:
            if heading:
                with Image.new("RGB", (width, 74*len(heading)), _BASE) as head:
                    for i, line in enumerate(heading):
                        _text(ImageDraw.Draw(head), 48, i*74+37, line, 52, _MUTED, left=True)
                    _put(canvas, head, 0, int(24*scale), canvas.width, int((24+head.height)*scale))
            for start in range(0, len(measured), 6):
                block = measured[start:start+6]
                requests = [r for g,*_ in block for r in _assets(g, size)]
                names = {f"gekisou-{s.mission.lower()}.png" for g,*_ in block
                         for c in g.cards for s in skill_slots(c, locale) if s.mission}
                with prepared_render_assets(requests, load, names) as assets:
                    for g, identity, y, h, detail in block:
                        top, bottom = int(y*scale), int((y+h)*scale)
                        if previous is not None:
                            row_gap = 99 if g.band != previous else 75
                            rule = int((y-row_gap//2)*scale)
                            ImageDraw.Draw(canvas).line((int(48*scale),rule,int((width-48)*scale)-1,rule),fill="#48506d")
                        previous = g.band
                        with Image.new("RGB",(rail,h),_BASE) as sidebar:
                            _draw_people(sidebar, identity, rail, (h-identity[3])//2, assets)
                            _put(canvas, sidebar, int(48*scale), top, int((48+rail)*scale), bottom)
                        for i, (card, extra) in enumerate(zip(g.cards, detail)):
                            tile_h = size[1] + _STRIP_H + (66*len(extra)+48 if extra else 0)
                            x = rail+96+i*(size[0]+36)
                            ct = y+(h-tile_h)//2 if support else y
                            with Image.new("RGB", (size[0], tile_h), _BASE) as tile:
                                _paint_tile(tile,card,assets,0,0,locale,extra)
                                _put(canvas, tile, int(x*scale), int(ct*scale),
                                     int((x+size[0])*scale), int((ct+tile_h)*scale))
            if notes:
                with Image.new("RGB",(width,62*len(notes)),_BASE) as foot:
                    for i,line in enumerate(notes):
                        _text(ImageDraw.Draw(foot),48,i*62+31,line,44,_MUTED,bold=False,left=True)
                    _put(canvas,foot,0,int((height-24-foot.height)*scale),canvas.width,int((height-24)*scale))
            data = encode_image(canvas, close_input=True)
        finally:
            canvas.close()
    stop = len(records)
    return (ImagePart(data, 0, stop),), records, ((0, stop),)


def _put(canvas, tile, left, top, right, bottom):
    size = max(1, right-left), max(1, bottom-top)
    if size == tile.size:
        canvas.paste(tile, (left,top))
    else:
        with tile.resize(size, Image.Resampling.LANCZOS) as small:
            canvas.paste(small, (left,top))
