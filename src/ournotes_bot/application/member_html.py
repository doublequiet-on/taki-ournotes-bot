"""Member details in the five reviewed band themes, from one captured catalog."""

from io import BytesIO

from PIL import Image

from ..data import Card, localized_text
from ..domain.regions import CURRENT_REGION
from ..domain.skill_facts import skill_entries
from ..sources.haneoka.catalog_assets import asset_url
from ..sources.haneoka.catalog_records import skill_record
from ..sources.haneoka.catalog_text import references
from ..rendering.html_sheet import HtmlSheet
from .member_facts import attr, attributes, day, emblem, growth, relates
from ..rendering.member_html import condense, make

_RARITY = {2: "R", 3: "SR", 4: "SSR", 20: "BD"}
_CATEGORY = {"limited": "限定", "permanent": "常驻", "birthday": "生日限定", "event": "活动奖励"}
_ROLES = (("leader", "队长"), ("live", "演出"), ("gekisou", "激奏"))


def _skill(kind, role, raw, peer, refs, locale, band, asset):
    translated = peer.get("resolvedSkills", {}).get(kind)
    texts = []
    for level in range(1, 6):
        value, complete, lang = skill_record(kind, raw, translated, *refs, level)
        description = localized_text(value, "description", locale)
        if not complete or not description:
            raise ValueError("incomplete member skill text")
        texts.append(description)
    entry = {
        "kind": kind, "skillId": raw["id"], "role": role, "band": band,
        "name": localized_text(value, "name", locale), "sourceTexts": texts,
        "icon": asset("icon_skill_" + kind + ".png", raw["icon"]), "clauses": [],
    }
    if locale == "zh" and lang == "zh" and band not in (2, 3):
        # Compact notes are optional. Unrecognized structures retain all five
        # localized descriptions in the original template's source layout.
        try:
            condense(entry)
        except (ValueError, IndexError):
            entry["clauses"] = []
            entry.pop("annotation", None)
    return entry


def _member(card, snapshot, locale, asset):
    server = card.catalog.get("server", "jp")
    document, intl = snapshot["documents"][server], snapshot["documents"]["intl"]
    key = str(card.id)
    row = document["cards"][key]
    peer = intl.get("cards", {}).get(key, {})
    character = row["characterId"]
    if peer.get("characterId") != character or peer.get("prefix", [None])[0] != row["prefix"][0]:
        peer = {}
    band = document["characters"][str(character)]["bandId"]
    rarity = _RARITY[row["rarity"]]
    if (row["cardId"] != card.id or row["rarity"] != card.rarity
            or row["cardType"] != card.card_type or row["assetId"] != card.asset_id
            or row["prefix"][0] != localized_text(card, "title", "ja")):
        raise ValueError("member record changed")
    if not (1 <= band <= 5 and 1 <= row["cardType"] <= 5):
        raise ValueError("unknown member template")
    stats, cultivation, curve = growth(row, document["progression"])
    refs = [references(doc["skill-reference"]) for doc in (document, intl)]
    verified = {(entry["kind"], entry["id"]) for entry in skill_entries(card) if entry}
    skills = []
    for kind, role in _ROLES:
        raw = row["resolvedSkills"].get(kind)
        if raw and (kind + "Skill", raw["id"]) in verified:
            skills.append(_skill(kind, role, raw, peer, refs, locale, band, asset))
    if not skills:
        raise ValueError("no verified member skills")
    relations = {"events": [], "gachas": []}
    local = server == CURRENT_REGION.get().catalog
    if local:
        relations = relates(key, row, band, document, intl, document.get("gacha-details", {}), asset, locale,
                            snapshot["identities"][server])
    debut = max("2026-09-24", day(row["releasedAt"][0]).date().isoformat())
    category = _CATEGORY[row["type"]]
    if band == 5 and row["type"] == "permanent" and debut == "2026-09-24":
        category = "初始常驻"
    model = {
        "id": card.id, "characterId": character, "bandId": band, "language": locale,
        "title": localized_text(card, "title", locale), "jpTitle": row["prefix"][0],
        "character": localized_text(card, "character", locale), "band": localized_text(card, "band", locale),
        "bandColor": document["bands"][str(band)]["color"], "category": category, "jpDebutDate": debut if local else "",
        "stats": stats, "cultivation": cultivation, "maxLevel": cultivation["maxLevel"],
        "portrait": asset("portrait-" + key + ".png", row["images"]["full"]),
        "attributeName": attributes[card.card_type], "attributeIcon": attr(card.card_type),
        "frame": f"frame-{rarity}.png", "rarityLabel": rarity, "rarityIcon": f"RarityIconCenter_{rarity}.png",
        "logo": f"wordmark-{band}.png", "emblem": emblem(band), "skills": skills, "relations": relations,
    }
    if band == 3:
        model["levelCurve"] = curve
    return model


def _read_asset(load, url, name):
    if name.startswith("portrait-"):
        size = (1440, 1920)
    elif name.startswith("icon_skill_"):
        size = (256, 256)
    else:
        size = (1200, 600)
    source = load(url, size)
    if isinstance(source, bytes) and source:
        return source
    if not isinstance(source, Image.Image):
        raise ValueError("member image unavailable")
    with source, BytesIO() as target:
        source.save(target, format="PNG", compress_level=2)
        return target.getvalue()


def build_member_detail(card, snapshot, locale="zh", *, load, notice=""):
    """Return one complete detail sheet, or None if the captured input is unavailable."""
    if not isinstance(card, Card) or not snapshot or card.catalog.get("source") != "haneoka":
        return None
    assets = {}
    try:
        server = card.catalog.get("server", "jp")
        if server not in {"jp", "intl"}:
            return None
        identity = snapshot["identities"][server]
        release = identity["releaseId"]
        if (card.catalog.get("release") != release or card.catalog.get("source_id") != identity["sourceId"]
                or not snapshot["documents"][server]["progression"].get("memberCardAwake")):
            return None

        def asset(name, path):
            url = asset_url(path, release)
            if name.startswith("portrait-") and card.full_url != url:
                raise ValueError("member illustration changed")
            assets["/live/" + name] = _read_asset(load, url, name)
            return name

        data = _member(card, snapshot, locale, asset)
        band = data["bandId"]
        sheet = make(data, itemized=band == 5, compact_bonuses=band == 5)
    except (KeyError, ValueError, IndexError, TypeError, OSError):
        return None
    sheet.update(
        language={"ja": "ja", "en": "en"}.get(locale, "zh-CN"), notice=notice,
        card={key: data[key] for key in ("id", "bandId", "characterId", "cultivation",
              "stats", "skills", "jpDebutDate", "levelCurve") if key in data},
    )
    return HtmlSheet("member-detail", sheet, assets, 1200 if band == 2 else 1120, 3)
