# L3
# Input: 本次指令已获准查看的成员卡或留影卡、语言。
# Output: 按技能类别分组的满级原文、图标、编号和数值，供图片和文字共用。
# Pos: Query / Deterministic.
# Effects: None.
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace

from ..data import localized_text
from ..domain.skill_facts import SkillFact, skill_entries, skill_reading
from ..i18n import tr


_MEMBER = ("liveSkill", "gekisouSkill", "leaderSkill")
_SUPPORT = ("supportSkill", "gekisouSupportSkill")
_EFFECTS = {
    "liveSkill": ("分", "纯P", "条件P", "血"),
    "supportSkill": ("延长", "转P", "回血", "免伤", "叠分", "转G"),
    "gekisouSkill": ("纯", "叠", "连", "点数", "血", "概率", "减伤"),
    "gekisouSupportSkill": ("叠分", "加分", "扩判", "转P", "保底", "转J", "保连", "回槽"),
}
_STATS = ("All", "Pfm", "Tec", "Vis")
_MISSIONS = ("JUST", "COMBO", "LUCK")


@dataclass(frozen=True)
class SkillRow:
    ids: tuple[int, ...]
    name: str
    description: str
    icon: str
    value: str
    mission: str
    fact: SkillFact | None

    @property
    def complete(self):
        return bool(self.name and self.description and self.value != "—")

    @property
    def icon_key(self):
        # JP and intl pin the same game resource to different release URLs.
        path = self.icon.partition("/Assets/AddressableResources/")[2]
        return path.partition("?")[0] if path else self.icon

    @property
    def band(self):
        return self.fact.band_id if self.fact else None

    @property
    def family(self):
        if not self.fact:
            return ""
        if self.fact.kind == "leaderSkill":
            return self.band
        return self.fact.effect


@dataclass(frozen=True)
class SkillSection:
    kind: str
    title: str
    columns: tuple[tuple[SkillRow, ...], ...]


@dataclass(frozen=True)
class SkillTable:
    title: str
    level: str
    sections: tuple[SkillSection, ...]
    notice: str

    @property
    def status(self):
        return "success" if self.sections else "data_unavailable"

    def text(self):
        if not self.sections:
            return self.notice
        lines = [f"{self.title}  {self.level}"]
        for section in self.sections:
            lines.append(section.title)
            for column in section.columns:
                if column[0].mission:
                    lines.append(column[0].mission)
                for row in column:
                    ids = " ".join(map(str, row.ids))
                    lines.append(f"ID {ids}  {row.name}  {row.value}\n{row.description}")
        if self.notice:
            lines.append(self.notice)
        return "\n".join(lines)


def _order(row):
    if row.fact is None:
        return (1, row.ids)
    f = row.fact
    band = (row.band is None, row.band)
    if f.kind == "leaderSkill":
        stat = next((i for i, key in enumerate(_STATS) if key in f.stats), len(_STATS))
        return (0, len(f.targets) > 1, band, stat, f.maximum, row.ids)
    families = _EFFECTS[f.kind]
    rank = families.index(f.effect) if f.effect in families else len(families)
    return (0, rank, band, f.maximum, row.ids)


def _split(rows, count):
    if len(rows) <= count:
        return [[row] for row in rows]
    breaks = [0]
    for i in range(1, count):
        target = len(rows) * i / count
        choices = range(breaks[-1] + 1, len(rows) - (count - i) + 1)

        def cost(n):
            a, b = rows[n - 1], rows[n]
            same = a.band == b.band and a.family == b.family
            return abs(n - target) + (2 if same else 0)

        breaks.append(min(choices, key=cost))
    return [rows[start:end] for start, end in zip(breaks, [*breaks[1:], len(rows)])]


def _columns(kind, rows):
    rows.sort(key=_order)
    if kind == "supportSkill":
        return _split(rows, 3)
    if kind == "leaderSkill":
        simple = [r for r in rows if r.fact and len(r.fact.targets) == 1]
        advanced = [r for r in rows if not r.fact or len(r.fact.targets) != 1]
        return [*_split(simple, 2 if advanced else 3), advanced]
    if kind == "liveSkill":
        return [[r for r in rows if r.family == "分"],
                [r for r in rows if r.family in ("纯P", "条件P")],
                [r for r in rows if r.family not in ("分", "纯P", "条件P")]]
    groups = defaultdict(list)
    for row in rows:
        groups[row.mission].append(row)
    return [groups[key] for key in dict.fromkeys((*_MISSIONS, *groups))]


def _distinct(rows):
    by_content = {}
    for row in sorted(rows, key=lambda item: item.ids):
        key = row.name, row.description, row.icon_key, row.mission, row.value
        previous = by_content.get(key)
        by_content[key] = replace(previous, ids=previous.ids + row.ids) if previous else row
    return list(by_content.values())


def skill_table(catalog, *, support: bool, locale: str) -> SkillTable:
    kinds = _SUPPORT if support else _MEMBER
    by_kind = {key: {} for key in kinds}
    incomplete = False
    server = catalog.metadata.get("catalog_server")
    for card in catalog.support_cards if support else catalog.cards:
        local = card.catalog.get("server") == server
        icons = card.catalog.get("skill_icons", ())
        readings = card.catalog.get("tile_readings", ())
        incomplete |= card.catalog.get("skill_index_complete") is False
        for i, (skill, entry) in enumerate(zip(card.skills, skill_entries(card))):
            if entry is None or skill.kind not in by_kind:
                incomplete = True
                continue
            ident = entry["id"]
            field = by_kind[skill.kind]
            fact = entry.get("fact")
            mission = fact.mission if fact else entry.get("category")
            value = readings[i] if i < len(readings) else None
            if fact and fact.effect == "叠" and fact.base:
                value = skill_reading(None, f"最多{fact.maximum / fact.base:g}次", locale)
            else:
                value = skill_reading(fact, value, locale)
            row = SkillRow(
                (ident,), localized_text(skill, "name", locale), localized_text(skill, "description", locale),
                icons[i] if i < len(icons) and icons[i] else "", value, mission if mission in _MISSIONS else "", fact,
            )
            priority = (row.complete, bool(fact), local, bool(row.icon))
            if ident not in field or priority > field[ident][0]:
                field[ident] = priority, row

    sections = []
    for kind, field in by_kind.items():
        if field:
            rows = _distinct(row for _, row in field.values())
            incomplete |= any(not row.complete for row in rows)
            columns = tuple(tuple(c) for c in _columns(kind, rows) if c)
            sections.append(SkillSection(kind, tr(locale, kind), columns))
    warnings = []
    if catalog.cache_state == "stale":
        warnings.append(tr(locale, "skills_stale"))
    if incomplete or not sections:
        warnings.append(tr(locale, "skills_incomplete" if sections else "skills_unavailable"))
    return SkillTable(tr(locale, "support_table" if support else "member_table"), tr(locale, "skills_max_level"),
                      tuple(sections), " ".join(warnings))
