# L3
# Input: 单个卡牌技能筛选词、满级技能资料及卡牌技能槽。
# Output: 不可变查询条件和三值匹配结果。资料不足不能判为不匹配。
# Pos: Query / Deterministic card selection.
# Effects: 乐队名称可读当前查询的别名快照。无网络、绘图或账号操作。
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence

from ..data import Card, SupportCard
from ..domain.attributes import attribute_id
from ..domain.skill_facts import SUPPORT_EFFECTS, SkillFact, live_fact, skill_facts
from ..domain.skill_query import SkillTerm
from .entity_lexicon import band_id
from .number_filter import parse_bounds

_SCOPES = {"演出": "live", "live": "live", "队长": "leader", "leader": "leader",
           "激奏": "gekisou", "击奏": "gekisou", "gekisou": "gekisou"}
_MISSIONS = {"just": "JUST", "combo": "COMBO", "luck": "LUCK", "j": "JUST", "c": "COMBO", "l": "LUCK"}
_LIVE = {"perfect加分": "P", "perfect": "P", "血量加分": "血", "life加分": "血",
         "条件p": "条件P", "纯p": "纯P", "p卡": "P", "血卡": "血", "分卡": "分",
         "p": "P", "血": "血", "分": "分"}
_STATS = {"pfm": "Pfm", "表演": "Pfm", "tec": "Tec", "技巧": "Tec", "vis": "Vis",
          "形象": "Vis", "视觉": "Vis", "表现": "Vis", "all": "All", "全能力": "All", "全": "All"}
_STAT = re.compile("|".join(_STATS))
_MEMBER_EFFECTS = {"JUST": ("纯", "血", "叠", "减伤"), "COMBO": ("纯", "血", "连", "减伤"),
                   "LUCK": ("纯", "点数", "概率", "减伤")}
_SUPPORT_ALIASES = {"技能延长": "延长", "延时": "延长", "转good": "转G", "转perfect": "转P",
                    "转just": "转J", **{key.casefold(): key for key in SUPPORT_EFFECTS if key != "免伤"}}
_BIG = {2: 70, 3: 100, 4: 130, 20: 115}


def _number(text, unit):
    if unit:
        suffix = r"(?:秒|s)" if unit == "秒" else re.escape(unit)
        text = re.sub(rf"(?<=\d){suffix}(?=$|以上|以下|[-~〜到至+])", "", text)
    return parse_bounds(text)


def _leader(text, explicit):
    target = re.fullmatch(r"(同团|同队|同色|同技|同激|异色)(.*)", text)
    if target:
        kind, name = target.groups()
        if kind == "同队":
            kind = "同团"
        if not name:
            return SkillTerm("target", "leader", kind)
        lookup = {"同团": band_id, "同色": attribute_id, "异色": attribute_id,
                  "同技": _LIVE.get, "同激": _MISSIONS.get}
        value = lookup[kind](name)
        if value is None or value in ("纯P", "条件P"):
            return None
        return SkillTerm("target", "leader", kind, value=value)
    if text in ("双能", "双能力", "单能", "单能力", "纯单项"):
        return SkillTerm("count", "leader", value=2 if text.startswith("双") else 1)
    pure = text.startswith("纯")
    raw = text.removeprefix("纯")
    stats = []
    while match := _STAT.match(raw):
        if len(stats) == 2:
            return None
        stats.append(_STATS[match[0]])
        raw = raw[match.end():].removeprefix("值")
        if raw.startswith("+") and _STAT.match(raw[1:]):
            raw = raw[1:]
    if not stats and (pure or not explicit):
        return None
    if len(stats) == 2 and (stats[0] == stats[1] or "All" in stats):
        return None
    exact = "纯" if pure or len(stats) == 2 else ""
    names = tuple(sorted(stats))
    if not raw and stats:
        return SkillTerm("stats", "leader", exact, value=names)
    if bounds := _number(raw, "%"):
        return SkillTerm("max", "leader", exact, value=names, bounds=bounds, unit="%")
    return None


def _live(text, explicit):
    if text in ("大分", "大分卡"):
        return SkillTerm("big", "live")
    if match := re.fullmatch(r"(?:life|血量)(.+)", text):
        if bounds := parse_bounds(match[1]):
            return SkillTerm("life", "live", bounds=bounds)
    axis = "base" if text.startswith("基础") else "max"
    raw = text[2:] if text.startswith(("基础", "最高")) else text
    effect = ""
    for alias, kind in _LIVE.items():
        if raw.startswith(alias):
            raw, effect = raw[len(alias):], kind
            break
        if raw.endswith(alias):
            raw, effect = raw[:-len(alias)], kind
            break
    if not raw and effect and text in _LIVE:
        return SkillTerm("effect", "live", effect)
    if not effect and not explicit and raw == text and raw.isdecimal():
        return None
    if bounds := _number(raw, "%"):
        return SkillTerm(axis, "live", effect, bounds=bounds, unit="%")
    return None


def _mission(text):
    for alias, name in _MISSIONS.items():
        if text.startswith(alias):
            return name, text[len(alias):]
    return "", text


def _activation(text):
    if text == "减伤":
        return SkillTerm("effect", "gekisou", "减伤")
    head = re.fullmatch(r"(纯|血|叠|连|减伤|点数|概率)?(.+)", text)
    if not head:
        return None
    effect = head[1] or ""
    mission, number = _mission(head[2])
    if not mission or effect and effect not in _MEMBER_EFFECTS[mission]:
        return None
    if not number:
        return SkillTerm("effect" if effect else "mission", "gekisou", effect, mission)
    unit = ""
    if mission == "LUCK":
        unit = "pt" if effect == "点数" or "pt" in number else "%"
        if unit == "pt":
            if effect and effect != "点数":
                return None
            effect = "点数"
    if bounds := _number(number.removeprefix("+"), unit):
        axis = "chance" if effect == "概率" else "max"
        return SkillTerm(axis, "gekisou", effect, mission, bounds=bounds, unit=unit)
    return None


def _support(text, scope):
    axis = "base" if text.startswith("基础") else "max"
    raw = text[2:] if text.startswith(("基础", "最高")) else text
    mission, raw = _mission(raw)
    effect = ""
    for alias, key in _SUPPORT_ALIASES.items():
        if raw.startswith(alias):
            effect, raw = key, raw[len(alias):]
            if not mission:
                mission, raw = _mission(raw)
            break
    if not mission and not effect:
        if not re.search(r"\d(?:秒|s)", raw):
            return None
        effect = "延长"
    if mission:
        if scope == "live":
            return None
        scope = "gekisou"
    if effect:
        unit, families = SUPPORT_EFFECTS[effect]
        if (mission and mission not in families or scope == "live" and "live" not in families
                or scope == "gekisou" and families == ("live",)):
            return None
        if not scope:
            if families == ("live",):
                scope = "live"
            elif "live" not in families:
                scope = "gekisou"
    else:
        unit = "%" if mission == "LUCK" or "%" in raw else "次"
    if not raw:
        if text.startswith(("基础", "最高")):
            return None
        return SkillTerm("effect" if effect else "mission", scope, effect, mission)
    if bounds := _number(raw.removeprefix("+"), unit):
        return SkillTerm(axis, scope, effect, mission, bounds=bounds, unit=unit)
    return None


def parse_skill_term(value: str, *, support: bool, field: str | None = None) -> SkillTerm | None:
    text = unicodedata.normalize("NFKC", (field or "") + value).casefold().strip()
    scope = ""
    for prefix, key in _SCOPES.items():
        if text.startswith(prefix):
            scope, text = key, text[len(prefix):].removeprefix("支援")
            break
    if support and scope == "leader":
        return None
    if scope or text.startswith(("技能id", "技能#")):
        text = text.removeprefix("技能")
        if text.startswith(("=", ":")):
            text = text[1:]
        if match := re.fullmatch(r"(?:id|#)[=:]?([0-9]{1,12})", text):
            ident = int(match[1])
            if not ident:
                raise ValueError("技能 ID 必须为正整数。")
            return SkillTerm("id", scope, value=ident)
        if not scope:
            return None
    if not text:
        return None
    if support:
        return _support(text, scope)
    if scope == "leader":
        return _leader(text, True)
    if scope == "live":
        return _live(text, True)
    if scope == "gekisou":
        return _activation(text)
    return _leader(text, False) or _activation(text) or _live(text, False)


def looks_like_skill(value: str) -> bool:
    word = value.casefold()
    if word.startswith(("技能id", "技能#", "队长", "激奏", "击奏", "演出", "同色", "同队", "同团", "同技", "同激", "异色")):
        return True
    if re.search(r"\d(?:%|秒|次|pt)|(?:基础|最高|血量|life|减伤|延时|回血)\d", word):
        return True
    return bool(re.fullmatch(r"(?:纯|血|叠|连|减伤|点数|概率)?(?:j|c|l|just|combo|luck)[+\d.%]*", word))


_NUMBERS = {"base", "max", "chance", "life"}


def _groups(terms):
    groups = defaultdict(list)
    for term in terms:
        direction = ""
        if term.bounds:
            if term.bounds.high is None:
                direction = "lower"
            elif term.bounds.low is None:
                direction = "upper"
        mission = term.mission if term.axis in _NUMBERS else ""
        groups[term.scope, mission, term.axis, direction].append(term)
    return groups


def validate_skill_terms(terms: Sequence[SkillTerm]) -> None:
    groups = _groups(terms)

    def impossible(a, b):
        if a.unit != b.unit or a.bounds.low is None or b.bounds.high is None:
            return False
        if a.bounds.low == b.bounds.high:
            return a.bounds.low_open or b.bounds.high_open
        return a.bounds.low > b.bounds.high

    for (scope, mission, axis, direction), lower in groups.items():
        if axis not in _NUMBERS:
            continue
        for (other_scope, other_mission, other_axis, end), upper in groups.items():
            if (scope, mission) != (other_scope, other_mission):
                continue
            same_measure = axis == other_axis and direction != end
            if same_measure or (axis, other_axis) == ("base", "max"):
                if all(impossible(a, b) for a in lower for b in upper):
                    raise ValueError("查询条件存在冲突。")


def _every(results):
    missing = False
    for result in results:
        if result is False:
            return False
        missing |= result is None
    return None if missing else True


def _any(results):
    missing = False
    for result in results:
        if result is True:
            return True
        missing |= result is None
    return None if missing else False


def _matches(fact: SkillFact, term: SkillTerm, rarity: int) -> bool | None:
    if term.axis == "target":
        return any(key == term.effect and (term.value is None or term.value == value)
                   for key, value in fact.targets)
    if term.axis == "count":
        return len(fact.stats) == term.value and "All" not in fact.stats
    if term.axis == "big":
        return fact.maximum > _BIG[rarity] if rarity in _BIG else None
    if term.axis == "life":
        if fact.effect != "血":
            return False
        return term.bounds.contains(fact.life) if fact.life is not None else None
    if term.scope == "leader":
        if term.effect == "纯" and len(fact.stats) != len(term.value):
            return False
        if not all(stat in fact.stats for stat in term.value):
            return False
    else:
        if term.mission and term.mission != fact.mission:
            return False
        if term.effect == "P":
            if fact.effect not in ("纯P", "条件P"):
                return False
        elif term.effect and term.effect != fact.effect:
            return False
    if term.bounds is None:
        return True
    if term.axis == "chance":
        return term.bounds.contains(fact.chance) if fact.chance is not None else None
    if fact.unit != term.unit:
        return False
    return term.bounds.contains(fact.base if term.axis == "base" else fact.maximum)


def _older_index(card, term):
    catalog = card.catalog
    if term.axis == "id":
        kinds = _SUPPORT_SLOTS if isinstance(card, SupportCard) else _MEMBER_SLOTS
        rows = [e for e in catalog.get("skill_evidence", ())
                if not term.scope or e.get("kind") == kinds.get(term.scope)]
        if any(type(e.get("id")) is int and e["id"] == term.value for e in rows):
            return True
        return False if rows and catalog.get("detail_loaded") else None
    if term.scope == "leader" and term.axis == "target" and term.value is None:
        family = catalog.get("member_leader_type")
        return family == term.effect if family is not None and term.effect != "同团" else None
    if term.scope == "live" and isinstance(card, Card):
        bands = catalog.get("live_score_bands")
        if bands == []:
            return False
        fact = live_fact(0, bands)
        return _matches(fact, term, card.rarity) if fact else None
    if term.axis == "effect" and term.effect == "扩判" and not term.mission:
        return catalog.get("just_window_expand")
    if term.axis == "mission" or term.axis == "effect" and term.effect == "延长":
        expected = term.mission or "duration"
        categories = catalog.get("categories", {}).get(term.scope) or [None]
        return _any(None if key is None else key == expected for key in categories)
    return None


_MEMBER_SLOTS = {"leader": "leaderSkill", "live": "liveSkill", "gekisou": "gekisouSkill"}
_SUPPORT_SLOTS = {"live": "supportSkill", "gekisou": "gekisouSupportSkill"}


def match_skill_terms(card: Card | SupportCard, terms: Sequence[SkillTerm]) -> bool | None:
    if not terms:
        return True
    slots = card.catalog.get("skill_slots", {})
    kinds = _SUPPORT_SLOTS if isinstance(card, SupportCard) else _MEMBER_SLOTS
    facts = {(f.kind, f.id): f for f in skill_facts(card) if f is not None}

    def family_match(scope, clauses):
        def slot_match(kind, ident):
            if type(ident) is not int or ident < 0:
                return None
            if not ident:
                return False
            fact = facts.get((kind, ident))

            def check(term):
                if term.axis == "id":
                    return term.value == ident
                if fact:
                    return _matches(fact, term, card.rarity)
                if kind == "gekisouSupportSkill" and term.axis == "effect" and term.effect == "扩判":
                    return card.catalog.get("just_window_expand")
                return None

            return _every(_any(check(term) for term in group) for group in clauses)

        if not slots:
            return _every(_any(_older_index(card, term) for term in group) for group in clauses)
        return _any(slot_match(kind, ident) for family, kind in kinds.items() if not scope or family == scope
                    for ident in slots.get(kind) or (None,))

    checks = []
    numbers = defaultdict(lambda: defaultdict(list))
    for (scope, mission, axis, _), group in _groups(terms).items():
        if axis in _NUMBERS:
            numbers[scope][mission].append(group)
        else:
            checks.append(family_match(scope, (group,)))
    for scope, alternatives in numbers.items():
        checks.append(_any(family_match(scope, clauses) for clauses in alternatives.values()))
    return _every(checks)
