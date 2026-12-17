"""Build the night member and SNAP lists from a single captured catalogue."""
from hashlib import sha256
from io import BytesIO
import re

from ..data import SupportCard, localized_text
from ..domain.attributes import ATTRIBUTE_NAMES
from .card_rows import rows, skill_slots
from .haneoka_theme import game_asset, prepared_render_assets
from .html_sheet import HtmlSheet
from .labels import label

_RARITY = {2: "R", 3: "SR", 4: "SSR", 10: "EX", 20: "BD"}
_MARK = {1: "Red", 2: "Blue", 3: "Green", 4: "Yellow", 5: "Purple"}


def artwork(sizes, load):
    """Resolve each URL once and keep original encoded bytes where possible."""
    def acquire(url, size):
        image = load(url, size)
        return BytesIO(image) if isinstance(image, bytes) else image

    files, paths = {}, {}
    # Bound the number of decoded originals held by non-byte loaders.
    requests = list(sizes.items())
    for start in range(0, len(requests), 12):
        batch = requests[start:start + 12]
        with prepared_render_assets(batch, acquire) as images:
            for (url, _), image in images.items():
                if image is None:
                    continue
                if isinstance(image, BytesIO):
                    data = image.getvalue()
                else:
                    buf = BytesIO()
                    image.save(buf, "PNG")
                    data = buf.getvalue()
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    ext = "png"
                elif data.startswith(b"\xff\xd8\xff"):
                    ext = "jpg"
                elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
                    ext = "webp"
                else:
                    raise ValueError("unsupported card list artwork")
                path = f"/live/{sha256(data).hexdigest()}.{ext}"
                paths[url] = path
                files[path] = data
    return paths, files


def mission_art(missions, files):
    result = {}
    for mission in sorted(missions):
        name = f"gekisou-{mission.lower()}.png"
        data = game_asset(name)
        if data:
            result[mission] = "/live/" + name
            files["/live/" + name] = data
    return result


def _portrait(person, paths, locale):
    names = person.get("name", {})
    color = person.get("color") or ""
    return {
        "id": person["id"],
        "name": names.get(locale) or names.get("zh") or names.get("ja") or f"#{person['id']}",
        "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "#93a3ce",
        "face": paths.get(person.get("face")),
    }


def _skills(card, paths, locale):
    return [{"label": s.label, "heading": s.heading, "icon": paths.get(s.icon),
             "reading": s.reading, "mission": s.mission} for s in skill_slots(card, locale)]


def _effect(card, locale):
    summary = card.catalog.get("live_score_summary") if locale == "zh" else ""
    if summary:
        return (summary.replace(" · ", " ").replace("；", "\n")
                .replace("以上得分", "以上\n得分").replace("得分+", "得分 +")
                .replace(" 则+", "\n得分改为 +"))
    skill = next((s for s in card.skills if s.kind == "liveSkill"), None)
    return localized_text(skill, "description", locale) if skill else ""


def _notices(cards, notice, locale):
    notes = []
    if notice and notice not in (label("资料新鲜度：新鲜", locale), label("资料新鲜度：未知", locale)):
        notes.append(notice)
    if any(c.catalog.get("detail_stale") for c in cards):
        notes.append(label("部分详情使用上次有效缓存。", locale))
    if any(not c.catalog.get("detail_loaded") for c in cards):
        notes.append(label("部分技能资料未获取，未知分类不会当作无技能。", locale))
    return " ".join(notes)


def build_card_list(cards, locale, *, load, characters=(), bands=(), notice="",
                    live_details=False, release_days=None, date_label="") -> HtmlSheet:
    """Use the reply's row order for both templates; the browser never sorts."""
    groups = rows(cards, characters=characters, bands=bands, release_days=release_days)
    support = isinstance(cards[0], SupportCard)
    sizes = {}
    for group in groups:
        for person in group.people:
            if person.get("face"):
                sizes[person["face"]] = (234, 234)
        for card in group.cards:
            if card.thumbnail_url:
                sizes[card.thumbnail_url] = (660, 372) if support else (498, 663)
            for url in card.catalog.get("skill_icons", ()):
                if url:
                    sizes[url] = (60, 60)
    paths, files = artwork(sizes, load)
    model = {"locale": locale, "notice": _notices(cards, notice, locale), "groups": []}
    if date_label:
        model["dateLabel"] = date_label
    for i, group in enumerate(groups):
        model["groups"].append({
            "bandStart": bool(i and groups[i - 1].band != group.band),
            "people": [_portrait(p, paths, locale) for p in group.people],
            "cards": [{
                "id": card.id,
                "art": paths.get(card.thumbnail_url),
                "rarity": _RARITY.get(card.rarity),
                "attribute": _MARK.get(card.card_type),
                "attributeName": label(ATTRIBUTE_NAMES.get(card.card_type, ""), locale),
                "skills": _skills(card, paths, locale),
                "effect": _effect(card, locale) if live_details and not support else "",
            } for card in group.cards],
        })
    missions = {skill["mission"] for group in model["groups"]
                for card in group["cards"] for skill in card["skills"] if skill["mission"]}
    model["missions"] = mission_art(missions, files)
    # 16px sides, shared portrait rail, 16px column gap and 12px tile gaps.
    rail = 160 if support and any(len(g.people) > 1 for g in groups) else 122
    width = 36 + rail + (232 if support else 178) * max(len(g.cards) for g in groups)
    return HtmlSheet("support-list" if support else "member-list", model, files, max(width, 1440), 3)
