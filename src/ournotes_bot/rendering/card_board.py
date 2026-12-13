"""Our Notes card lists. One horizontal strip per member or complete cast."""
from math import sqrt
import re

from PIL import Image, ImageDraw, ImageOps

from ..data import SupportCard, localized_text
from ..domain.query_images import MAX_IMAGE_EDGE, MAX_IMAGE_PIXELS
from .card_rows import rows
from .haneoka_theme import font, lines, prepared_render_assets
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
_LABELS = {"zh": ("队", "演", "激", "支"), "ja": ("リ", "演", "撃", "サ"),
           "en": ("L", "S", "G", "A")}


def _text(draw, x, y, value, size, color=_INK, *, bold=True, left=False):
    f = font(size, bold, value.isascii())
    a, b, c, d = draw.textbbox((0, 0), value, font=f)
    draw.text((round(x-(a if left else (a+c)/2)), round(y-(b+d)/2)), value, font=f, fill=color)


def _reading(canvas, x, y, value, width, *, support=False):
    # Center the ink including the smaller unit. Very wide readings shrink
    # together, so fractions, signs and units never run into the divider.
    parts = re.fullmatch(r"(上限|最多|最大|Cap |Max )?([+-]?\d+(?:\.\d+)?)(%|pt|秒|次|回|×|s| LIFE)?", value)
    run = parts.groups() if parts else ("", value, "")
    size = 54 if support else 57
    fonts = [font(44 if i != 1 else size, True, (v or "").isascii()) for i, v in enumerate(run)]
    w = sum(round(f.getlength(v)) + 2 for f, v in zip(fonts, run) if v)
    with Image.new("RGBA", (w+18, 90)) as layer:
        d = ImageDraw.Draw(layer)
        pos = 9
        for i, (f, v) in enumerate(zip(fonts, run)):
            if v:
                d.text((pos, 66), v, font=f, fill=_INK if i == 1 else _MUTED, anchor="ls")
                pos += round(f.getlength(v)) + 2
        box = layer.getbbox()
        if not box:
            return 0
        with layer.crop(box) as ink:
            w = min(ink.width, width)
            target = (round(x-w/2), round(y-ink.height/2))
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
    _number(image, x+11, bottom-11, card.id, support and card.id in (65, 68, 75))
    _skills(image, card, assets, x+6, bottom, support, locale)
    for i, line in enumerate(details):
        _text(draw, x+w//2, bottom+213+i*66, line, 46, _MUTED)


def _localized_reading(value, locale):
    if not value:
        return "—"
    if locale == "ja":
        return value.replace("最多", "最大").replace("次", "回")
    if locale == "en":
        return value.replace("最多", "Max ").replace("上限", "Cap ").replace("次", "×").replace("秒", "s")
    return value


def _slots(card, support, locale):
    labels = _LABELS.get(locale, _LABELS["zh"])
    values = card.catalog.get("tile_readings", ())
    icons = card.catalog.get("skill_icons", ())
    slots = []
    for i, skill in enumerate(card.skills):
        label = {"leaderSkill":0, "liveSkill":1, "gekisouSkill":2,
                 "gekisouSupportSkill":2, "supportSkill":3}.get(skill.kind, 3)
        value = values[i] if i < len(values) else None
        slots.append((labels[label], icons[i] if i < len(icons) else "", _localized_reading(value, locale)))
    if support:
        return slots or [(labels[3], "", "—")]
    by_kind = {s.kind: slot for s, slot in zip(card.skills, slots)}
    return [by_kind.get(kind, (labels[i], "", "—")) for i, kind in
            enumerate(("leaderSkill", "liveSkill", "gekisouSkill"))]


def _skills(image, card, assets, left, top, support, locale):
    slots = _slots(card, support, locale)
    w = 648 if support else 486
    height = 108 if support else 162
    d = ImageDraw.Draw(image)
    for i in range(height):
        t = i / (height-1)
        rgb = tuple(round(a+(b-a)*t) for a,b in ((33,20), (44,24), (80,46)))
        d.line((left,top+i,left+w-1,top+i), fill=rgb)
    col = w // len(slots)
    for i, (label, url, value) in enumerate(slots):
        x = left + i*col
        if i:
            d.line((x,top+18,x,top+height-19), fill="#66759d")
        mark = assets.get((url, _ICON))
        mid = x+col//2
        if support:
            # Measure on a transparent layer to align each icon/value pair.
            with Image.new("RGBA", (col, height)) as run:
                _reading(run, col//2, height//2, value, max(1, col-88), support=True)
                bounds = run.getbbox()
                width = bounds[2]-bounds[0] if bounds else 0
                pos = mid-(width+72)//2
                if bounds:
                    image.paste(run, (pos+72-bounds[0], top), run)
            cy = top+height//2
        else:
            pos, cy = mid-30, top+48
            _reading(image, mid, top+111, value, col-12)
        if mark is not None:
            image.paste(mark, (pos+(60-mark.width)//2, cy-mark.height//2), mark if mark.mode == "RGBA" else None)
        else:
            _text(d, pos+30, cy, label, 40, _MUTED)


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
def render(cards, locale, *, load, characters=(), bands=(), notice="", live_details=False):
    groups = rows(cards, characters=characters, bands=bands)
    records = tuple(card for g in groups for card in g.cards)
    support = isinstance(records[0], SupportCard)
    size = _ART["support-list" if support else "member-list"]
    rail = 480 if any(len(g.people)>1 for g in groups) else 366
    width = rail+144+max(len(g.cards) for g in groups)*(size[0]+36)-36
    measured = []
    y = 48
    for i, g in enumerate(groups):
        if i:
            y += 99 if g.band != groups[i-1].band else 75
        identity = _identity(g.people, rail, locale)
        detail = [_details(c, locale, live_details and not support) for c in g.cards]
        captions = 66*max(map(len, detail)) + (48 if any(detail) else 0)
        height = max(identity[3], size[1]+(108 if support else 162)+captions)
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
            for start in range(0, len(measured), 6):
                block = measured[start:start+6]
                requests = [r for g,*_ in block for r in _assets(g, size)]
                with prepared_render_assets(requests, load) as assets:
                    for g, identity, y, h, detail in block:
                        top, bottom = int(y*scale), int((y+h)*scale)
                        if y > 48:
                            row_gap = 99 if g.band != previous else 75
                            rule = int((y-row_gap//2)*scale)
                            ImageDraw.Draw(canvas).line((int(48*scale),rule,int((width-48)*scale)-1,rule),fill="#48506d")
                        previous = g.band
                        with Image.new("RGB",(rail,h),_BASE) as sidebar:
                            _draw_people(sidebar, identity, rail, (h-identity[3])//2, assets)
                            _put(canvas, sidebar, int(48*scale), top, int((48+rail)*scale), bottom)
                        for i, (card, extra) in enumerate(zip(g.cards, detail)):
                            tile_h = size[1] + (108 if support else 162) + (66*len(extra)+48 if extra else 0)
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
