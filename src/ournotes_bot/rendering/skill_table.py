# L3
# Input: 本次查询可见的满级技能表和按当前版本加载的素材。
# Output: 共享卡牌字库的 HTML 图或一张完整的 Pillow 图。
# Pos: Rendering / Card.
# Effects: 仅通过调用方加载素材，复用整图内存与编码限制。
import re

from .card_list_html import artwork, mission_art
from .haneoka_theme import Canvas, font, icon, lines, prepared_render_assets
from .html_sheet import HtmlSheet
from .image_output import canvas_budget, check_geometry, encode_image, reclaim_after_render


_COL = 976
_GAP = 44
_RAIL = 132
_ICON = (54, 54)
_COLORS = {"JUST": "#6cdbed", "COMBO": "#fc87bf", "LUCK": "#ffc96e"}


def _description(text):
    text = re.sub(r"\s*并且", "\n并且", text).replace("，且", "，\n且").replace("，此外", "，\n此外")
    return re.sub(r"\n(?!若为|并且|且|此外|在出现|发动时|LIFE在|BAD以下)", " ", text.replace("，\n则", "，则"))


def _rows(column):
    previous = None
    for row in column:
        change = ""
        if previous and row.family != previous.family:
            change = "change"
        elif previous and row.band != previous.band:
            change = "shift"
        yield {
            "name": row.name, "description": _description(row.description), "ids": row.ids,
            "value": row.value, "change": change,
            "icon": row.icon if not previous or row.icon_key != previous.icon_key else "",
        }
        previous = row


def _layout(table):
    count = max(len(s.columns) for s in table.sections)
    width = 80 + count * _COL + (count - 1) * _GAP
    sections, sizes, missions = [], {}, set()
    for section in table.sections:
        columns = []
        for column in section.columns:
            mission = column[0].mission
            if mission:
                missions.add(mission)
            rows = list(_rows(column))
            sizes.update((r["icon"], _ICON) for r in rows if r["icon"])
            columns.append({"mission": mission, "color": _COLORS.get(mission, "#accdff"), "rows": rows})
        sections.append({"title": section.title, "kind": section.kind, "columns": columns})
    return width, sections, sizes, missions


def build_sheet(table, locale, *, load):
    width, sections, sizes, missions = _layout(table)
    paths, files = artwork(sizes, load)
    for section in sections:
        for column in section["columns"]:
            for row in column["rows"]:
                row["icon"] = paths.get(row["icon"])
    model = {
        "view": "skill-table", "locale": locale, "title": table.title, "level": table.level,
        "notice": table.notice, "sections": sections, "missions": mission_art(missions, files),
    }
    return HtmlSheet("member-list", model, files, width)


def _measure(row, width):
    content = width - _RAIL - 26
    ids = "   ".join(map(str, row["ids"]))
    id_width = min(content // 2, round(font(23, True, True).getlength(ids)) + 5)
    row["numbers"] = lines(ids, id_width, 23, True)
    row["title"] = lines(row["name"], content - id_width - 12, 25, True)
    row["detail"] = lines(row["description"], content, 21)
    row["text_height"] = max(len(row["numbers"]), len(row["title"])) * 33 + 4 + len(row["detail"]) * 29
    row["scale"] = min(29, int(29 * (_RAIL - 6) / max(1, font(29, True, row["value"].isascii()).getlength(row["value"]))))
    row["height"] = max(row["text_height"], 92 if row["icon"] else 36) + 19
    return row["height"]


def _draw_column(canvas, left, top, column, width, height, assets):
    mission, color = column["mission"], column["color"]
    if mission:
        art = icon(f"gekisou-{mission.lower()}.png", 45, 45)
        if art:
            canvas.image.paste(color, (left, top + 29 - art.height // 2, left + art.width,
                                       top + 29 - art.height // 2 + art.height), art.getchannel("A"))
        canvas.text(left + (54 if art else 0), top + 29, mission, 30, color, True)
        canvas.line(left + 200, top + 29, left + width, color)
        top += 63
        height -= 63
    canvas.box((left, top, left + _RAIL, top + height), "#202b4c", 0)
    rows = column["rows"]
    extra = (height - sum(r["height"] for r in rows)) / len(rows)
    text_x = left + _RAIL + 17
    for i, row in enumerate(rows):
        if i:
            change = row["change"]
            canvas.line(left if change else text_x, round(top), left + width,
                        color if change == "change" else "#4b5576" if change else "#30344e")
        step = row["height"] + extra
        mid = top + step / 2
        image = assets.get((row["icon"], _ICON))
        if image is not None:
            canvas.paste(image, left + 39, mid - 46, *_ICON, contain=True, radius=4)
        canvas.text(left + _RAIL / 2, mid + (30 if image is not None else 0), row["value"],
                    row["scale"], "white", True, "center")
        y = mid - row["text_height"] / 2
        for n, line in enumerate(row["numbers"]):
            canvas.text(left + width - 9, y + 16 + 33*n, line, 23, "#b4d6ff", True, "right")
        for n, line in enumerate(row["title"]):
            canvas.text(text_x, y + 16 + 33*n, line, 25, "white", True)
        y += 4 + 33 * max(len(row["numbers"]), len(row["title"]))
        for n, line in enumerate(row["detail"]):
            canvas.text(text_x, y + 14 + 29*n, line, 21, "#cfd7eb")
        top += step


@reclaim_after_render
def render(table, *, load):
    width, sections, sizes, missions = _layout(table)
    height = 109
    for section in sections:
        columns = section["columns"]
        w = (width - 80 - _GAP * (len(columns) - 1)) // len(columns)
        section["width"] = w
        section["height"] = max(sum(_measure(row, w) for row in col["rows"])
                                + (63 if col["mission"] else 0) for col in columns)
        height += 92 + section["height"]
    notes = lines(table.notice, width - 80, 25) if table.notice else ()
    height += 5 + 38 * len(notes)
    check_geometry((width, height))
    names = {f"gekisou-{m.lower()}.png" for m in missions}
    with prepared_render_assets(sizes.items(), load, names) as assets, canvas_budget(width, height):
        canvas = Canvas(width, height)
        try:
            canvas.box((0, 0, width, height), "#1c1a32", 0)
            canvas.text(40, 57, table.title, 49, "white", True)
            title_width = font(49, True, table.title.isascii()).getlength(table.title)
            canvas.text(66 + title_width, 65, table.level, 27, "#c6d3ed")
            y = 109
            for section in sections:
                canvas.box((40, y, width - 40, y + 58), "#29365c", 0)
                canvas.text(62, y + 29, section["title"], 33, "white", True)
                for i, column in enumerate(section["columns"]):
                    _draw_column(canvas, 40 + i * (section["width"] + _GAP), y + 68, column,
                                 section["width"], section["height"], assets)
                y += 92 + section["height"]
            for n, text in enumerate(notes):
                canvas.text(40, y + 38*n, text, 25, "#c6d3ed")
            return encode_image(canvas.image, close_input=True)
        finally:
            canvas.image.close()
