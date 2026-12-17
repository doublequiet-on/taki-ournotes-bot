"""Card grouping and skill readings shared by the list renderers."""
from collections import defaultdict
from dataclasses import dataclass

from ..data import SupportCard, character_identity, normalize
from ..domain.skill_facts import skill_entries, skill_reading
from .labels import label

_RARITY = {4: 0, 20: 1, 10: 1, 3: 2, 2: 3}


@dataclass(frozen=True)
class CardGroup:
    band: int
    people: tuple
    cards: tuple


def _order(person):
    order = person.get("order")
    return person.get("band") or 999, order if order is not None else 999, person["id"]


def _party(card):
    people = {p["id"]: p for p in card.catalog.get("people", ())}
    # Group on the complete ID set even if the public dictionary has not
    # supplied a particular character's name or portrait yet.
    ids = card.catalog.get("character_ids") or tuple(people)
    if ids:
        cast = [people.get(i) or {"id": i, "name": {"zh": f"#{i}"}} for i in ids]
        return tuple(sorted(cast, key=lambda p: (p.get("band") or 999, p["id"])))
    names = getattr(card, "characters", ()) or (card.character,)
    return tuple({"id": 0, "name": {"zh": name}} for name in sorted(set(names)))


def _identity(person):
    return person["id"], "" if person["id"] else normalize(character_identity(person["name"]["zh"]))


def rows(cards, *, characters=(), bands=(), release_days=None):
    if release_days is not None:
        days = defaultdict(list)
        for card in cards:
            days[release_days[card.id]].append(card)
        return tuple(group for day in sorted(days, reverse=True)
                     for group in rows(days[day], characters=characters, bands=bands))
    selected = {normalize(character_identity(s)) for s in characters}
    wanted = {normalize(s) for s in bands}
    index = defaultdict(list)
    people = {}
    for card in cards:
        party = _party(card)
        if isinstance(card, SupportCard):
            groups = (party,)
        else:
            # Member cards belong to a player. A support card always keeps
            # the full cast even when a query requested only one of them.
            by_name = tuple(p for p in party if selected.intersection(
                normalize(character_identity(n)) for n in p.get("name", {}).values() if n))
            ids = {i for i, name in zip(card.catalog.get("band_ids", ()), card.catalog.get("bands", ()))
                   if normalize(name) in wanted}
            by_band = tuple(p for p in party if p.get("band") in ids)
            groups = ((p,) for p in (by_name or by_band or party))
        for group in groups:
            key = tuple(map(_identity, group))
            people.setdefault(key, group)
            index[key].append(card)

    def sort_key(key):
        party = people[key]
        bands = {p.get("band") or 999 for p in party}
        band = -1 if len(bands) > 1 else next(iter(bands))
        return band, len(party) == 1, sorted(map(_order, party)), key

    def sort_card(card):
        return _RARITY.get(card.rarity, 9), card.card_type, card.id

    return tuple(CardGroup(sort_key(k)[0], people[k], tuple(sorted(index[k], key=sort_card)))
                 for k in sorted(index, key=sort_key))


_MEMBER = ("leaderSkill", "liveSkill", "gekisouSkill")
_SUPPORT = ("supportSkill", "gekisouSupportSkill")
_SHORT = dict(zip(_MEMBER + _SUPPORT, "队演激支激"))
_SUPPORT_NAMES = {
    "延长": ("Extend", "延長"), "回血": ("Heal", "回復"), "转G": ("To GOOD", "GOOD化"),
    "转P": ("To P", "P化"), "转J": ("To J", "J化"), "叠分": ("Stack", "累積"),
    "扩判": ("Window", "判定拡大"), "保连": ("Guard", "コンボ継続"),
    "加分": ("Score", "加点"), "保底": ("Guarantee", "保証"), "回槽": ("Gauge", "ゲージ"),
    "免伤": ("Shield", "ダメージ無効"),
}


@dataclass(frozen=True)
class SkillSlot:
    label: str
    icon: str
    heading: str
    reading: str
    mission: str


def _heading(fact, locale):
    if fact.kind == "leaderSkill":
        return "\n".join(fact.stats)
    if fact.kind == "liveSkill":
        if fact.effect == "血":
            return "血" if locale == "zh" else "LIFE"
        return "P" if fact.effect in ("纯P", "条件P") else ""
    if fact.kind in _SUPPORT:
        if locale in ("en", "ja"):
            return _SUPPORT_NAMES[fact.effect][int(locale == "ja")]
        return "转GOOD" if fact.effect == "转G" else fact.effect
    return ""


def skill_slots(card, locale):
    """Keep a missing skill in its source position, including both LIVE slots of an EX."""
    icons = card.catalog.get("skill_icons", ())
    values = card.catalog.get("tile_readings", ())
    entries = skill_entries(card)

    def slot(kind, index):
        icon = icons[index] if index is not None and index < len(icons) else ""
        value = values[index] if index is not None and index < len(values) else None
        entry = entries[index] if index is not None else None
        fact = entry.get("fact") if entry else None
        return SkillSlot(label(_SHORT.get(kind, "支"), locale), icon,
                         _heading(fact, locale) if fact else "", skill_reading(fact, value, locale),
                         fact.mission if fact else "")

    if not isinstance(card, SupportCard):
        indices = {skill.kind: i for i, skill in enumerate(card.skills)}
        return [slot(kind, indices.get(kind)) for kind in _MEMBER]
    ids = card.catalog.get("skill_slots", {})
    if ids and all(entries):
        indices = {(e["kind"], e["id"]): i for i, e in enumerate(entries)}
        slots = [slot(kind, indices.get((kind, skill_id)))
                 for kind in _SUPPORT for skill_id in ids.get(kind, ()) if skill_id]
        if slots:
            return slots
    return [slot(skill.kind, i) for i, skill in enumerate(card.skills)] or [slot(_SUPPORT[0], None)]
