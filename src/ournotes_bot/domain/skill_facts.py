# L3
# Input: 目录转换时已核对的满级效果。数值均为显示单位。
# Output: 与 skill_evidence、skill_icons 顺序一致的不可变技能资料。
# Pos: Domain / card selection and rendering.
# Effects: None.
from dataclasses import dataclass


SUPPORT_EFFECTS = {
    "免伤": ("秒", ("live",)), "延长": ("秒", ("live",)), "回血": ("", ("live",)), "转G": ("次", ("live",)),
    "叠分": ("%", ("live", "JUST", "COMBO")), "转P": ("次", ("live", "COMBO")),
    "转J": ("次", ("JUST",)), "扩判": ("%", ("JUST",)), "保连": ("次", ("COMBO",)),
    "加分": ("%", ("LUCK",)), "保底": ("%", ("LUCK",)), "回槽": ("%", ("LUCK",)),
}


@dataclass(frozen=True)
class SkillFact:
    kind: str
    id: int
    effect: str
    base: float
    maximum: float
    unit: str = "%"
    mission: str = ""
    life: int | None = None
    chance: int | None = None
    stats: tuple[str, ...] = ()
    targets: tuple[tuple[str, int | str], ...] = ()
    band_id: int | None = None


def skill_facts(card) -> tuple[SkillFact | None, ...]:
    return tuple(entry.get("fact") for entry in card.catalog.get("skill_evidence", ()))


def skill_entries(card) -> tuple[dict | None, ...]:
    """Align by kind and slot order. Older Yume records omit leader evidence."""
    by_kind: dict[str, list[dict | None]] = {}
    for row in card.catalog.get("skill_evidence", ()):
        kind, ident, fact = row.get("kind"), row.get("id"), row.get("fact")
        valid = type(ident) is int and ident > 0 and (not fact or (fact.kind, fact.id) == (kind, ident))
        by_kind.setdefault(kind, []).append(row if valid else None)

    result: list[dict | None] = [None] * len(card.skills)
    for kind, entries in by_kind.items():
        positions = [i for i, skill in enumerate(card.skills) if skill.kind == kind]
        # One surviving EX ID cannot identify which of two skills it belongs to.
        if len(entries) == len(positions):
            for index, entry in zip(positions, entries):
                result[index] = entry
    return tuple(result)


def skill_ids(card) -> tuple[int | None, ...]:
    return tuple(row["id"] if row else None for row in skill_entries(card))


def skill_reading(fact: SkillFact | None, fallback: str | None, locale: str) -> str:
    value = fallback or "—"
    if fact:
        prefix, unit = "", fact.unit
        if fact.kind in ("supportSkill", "gekisouSupportSkill"):
            if fact.effect == "回血":
                unit = " LIFE"
            if unit == "次":
                prefix = "最多"
            elif fact.effect == "叠分":
                prefix = "上限"
            elif fact.effect not in ("保底", "免伤"):
                prefix = "+"
        elif fact.kind == "gekisouSkill" and fact.effect != "概率":
            prefix = "+"
        value = f"{prefix}{fact.maximum:g}{unit}"
    if locale == "ja":
        return value.replace("最多", "最大").replace("次", "回")
    if locale == "en":
        return value.replace("最多", "Max ").replace("上限", "Cap ").replace("次", "×").replace("秒", "s")
    return value


def live_fact(ident: int, bands: list | None, life: int | None = None) -> SkillFact | None:
    """The source supplies ordered, verified score bands in hundredths of a percent."""
    if not bands:
        return None
    family = bands[0].get("condition")
    effect = {("", 1): "分", ("perfect", 1): "纯P", ("perfect", 2): "条件P",
              ("life", 2): "血"}.get((family, len(bands)))
    if not effect or any(row.get("condition") != family or type(row.get("value")) is not int for row in bands):
        return None
    return SkillFact("liveSkill", ident, effect, bands[0]["value"] / 100,
                     max(row["value"] for row in bands) / 100, life=life)
