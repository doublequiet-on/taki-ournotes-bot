# L3
# Input: Same-release role-card effects, term references and already verified LIVE bands.
# Output: Verified searchable Lv.5 facts and corresponding Chinese list wording.
# Pos: Sources / Haneoka Catalog conversion.
# Effects: Pure projection. Missing or new mechanics use the existing source summary.
"""Bind the approved /查卡 list copy to mechanics rather than individual skills."""

from ...domain.attributes import ATTRIBUTE_NAMES
from ...domain.skill_facts import SkillFact, live_fact
from .catalog_text import clean
from .song_traits import MISSIONS
from .leader_summary import TARGET_DEFAULTS
from .live_score import life_threshold

COPY = {
    "演01": "+{加分}%",
    "演02": "+{加分}%P",
    "演03": "+{达标加分}% LIFE≥{LIFE门槛}",
    "演04": "+{条件加分}%P 无{失效判定}",
    "队01": "同队全+{加成}%",
    "队02": "同队{能力}+{加成}%",
    "队03": "同队{能力}+{乐队加成}%，同色{能力}+{属性加成}%",
    "队04": "同队{能力}+{乐队加成}%，同技{能力}+{演出类型加成}%",
    "队05": "同队{能力}+{乐队加成}%，同激{能力}+{激奏类型加成}%",
    "队06": "同队{能力}+{乐队加成}%\n{人数上限}名非{排除属性} 全体{能力}+{加成上限}%",
    "激01": "JUST+{增加量}",
    "激02": "JUST累+{累计上限}",
    "激03": "JUST+{达标增量} LIFE≥{LIFE门槛}",
    "激04": "JUST+{增加量} {减损判定}扣血−{减损比例}%",
    "激05": "COMBO+{增加量}",
    "激06": "COMBO+{增加量} 连击≥{连击门槛}",
    "激07": "COMBO+{达标增量} 连击中 LIFE≥{LIFE门槛}",
    "激08": "COMBO+{增加量} {减损判定}扣血−{减损比例}%",
    "激09": "累积量+{提升比例}%",
    "激10": "LUCK+{LUCK点数}pt",
    "激11": "开场充槽+{抽选条累积量}%\n触发{基础概率}%｜LIFE≥{LIFE门槛}时{达标概率}%",
    "激12": "抽选条累积量+{提升比例}% {减损判定}扣血−{减损比例}%",
}

_ATTRIBUTES = {1000: "全", 1001: "技巧", 1002: "形象", 1003: "表演"}
_STACK_ATTRIBUTES = {1501: 1001, 1502: 1002, 1503: 1003}
_LEADER_FIELDS = {"_id", "_leaderSkillID", "_level", "_skillEffectType", "_effectValue", "_icon",
                  "_skillConditionGroup", "_skillCumulativeConditionID", "_skillTargetIDs",
                  "_effectExecuteLimitCount", "_effectExecuteLimitResetConditionGroup"}
_GEKISOU_FIELDS = (_LEADER_FIELDS - {"_leaderSkillID"}) | {
    "_gekisouSkillID", "_activationTimeSecond", "_skillTriggerType", "_skillTriggerConditionGroup",
    "_skillReleaseConditionGroup", "_maxEffectValue", "_effectLimitCount",
}
_COLOR_TARGET = "_cardType"
_LIVE_TARGET = "_liveSkillCategories"
_GEKISOU_TARGET = "_gekisouMissionType"
_SEGMENT_END = ((7013, True, (), ()),)


def _uint(value):
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        raise ValueError("invalid skill parameter")
    return value


def _pct(value):
    integer, decimal = divmod(value, 100)
    return f"{integer}.{decimal:02}".rstrip("0") if decimal else str(integer)


def target_selector(refs, ident, field, *, target_type=3):
    """Read a single-axis target and reject additional restrictions."""
    raw = refs["targets"][ident]["raw"]
    value = raw[field]
    expected = {**TARGET_DEFAULTS, "_id": ident, "_skillTargetType": target_type, field: value}
    if raw != expected or any(type(raw[key]) is not type(v) for key, v in expected.items()):
        raise ValueError("unsupported target")
    if field == _LIVE_TARGET:
        if len(value) != 1:
            raise ValueError("unsupported LIVE category target")
        value = value[0]
    if not _uint(value):
        raise ValueError("empty target selector")
    return value


def condition_group(refs, group):
    if not group:
        return ()
    sets = [row["raw"]["_conditionIds"] for row in refs["conditionSets"].values()
            if row["raw"]["_group"] == group]
    if len(sets) != 1 or not sets[0]:
        raise ValueError("unsupported condition group")
    conditions = []
    for key in sets[0]:
        raw = refs["conditions"][key]["raw"]
        if set(raw) != {"_id", "_conditionType", "_isPositive", "_conditionValues", "_conditionTargetIDs"}:
            raise ValueError("unknown condition fields")
        if type(raw["_isPositive"]) is not bool:
            raise ValueError("invalid condition polarity")
        conditions.append((_uint(raw["_conditionType"]), raw["_isPositive"],
                           tuple(map(_uint, raw["_conditionValues"])), tuple(map(_uint, raw["_conditionTargetIDs"]))))
    return tuple(conditions)


def lottery_chance(rows, refs):
    """Return one displayable chance only if every LUCK row agrees."""
    try:
        chances = []
        for row in rows:
            group = condition_group(refs, row["conditionGroup"])
            values = [v for kind, positive, v, targets in group
                      if kind == 4011 and positive and not targets]
            if len(values) != 1 or len(values[0]) != 1:
                return None
            chances.append(values[0][0])
    except (KeyError, TypeError, ValueError):
        return None
    if len(set(chances)) == 1 and 0 <= chances[0] <= 100:
        return chances[0]
    return None


def _cumulative(refs, ident, kind):
    raw = refs["cumulativeConditions"][ident]["raw"]
    if (set(raw) != {"_id", "_skillCumulativeConditionType", "_conditionValues",
                     "_maxCumulativeCount", "_conditionTargetIDs"}
            or _uint(raw["_skillCumulativeConditionType"]) != kind):
        raise ValueError("unsupported cumulative condition")
    (step,) = map(_uint, raw["_conditionValues"])
    count = _uint(raw["_maxCumulativeCount"])
    if not step or not count:
        raise ValueError("invalid cumulative limit")
    return step, count, tuple(map(_uint, raw["_conditionTargetIDs"]))


_STATS = {1000: "All", 1001: "Tec", 1002: "Vis", 1003: "Pfm"}
_LIVE_TYPES = {1: "分", 2: "血", 3: "P"}
_TARGET_KEYS = {"_bandID": "同团", _COLOR_TARGET: "同色", _LIVE_TARGET: "同技", _GEKISOU_TARGET: "同激"}


def _leader_target(row, refs):
    ids = row["raw"]["_skillTargetIDs"]
    effect = _uint(row["effectType"])
    if row["executeLimitCount"] or row["executeLimitResetConditionGroup"]:
        raise ValueError("limited leader bonus")
    if effect in _STACK_ATTRIBUTES and not ids:
        step, count, targets = _cumulative(refs, row["cumulativeConditionId"], 3000)
        if not targets or step != 1 or condition_group(refs, row["conditionGroup"]) != ((3000, True, (), targets),):
            raise ValueError("unconfirmed leader stack")
        sample = refs["targets"][targets[0]]["raw"]
        field = _GEKISOU_TARGET if sample[_GEKISOU_TARGET] else _COLOR_TARGET
        options = MISSIONS if field == _GEKISOU_TARGET else ATTRIBUTE_NAMES
        included = {target_selector(refs, ident, field) for ident in targets}
        excluded = options.keys() - included
        if len(targets) != len(included) or not included <= options.keys() or len(excluded) != 1:
            raise ValueError("unconfirmed leader exclusion")
        target = excluded.pop()
        if field == _GEKISOU_TARGET:
            return "异激", MISSIONS[target], _STACK_ATTRIBUTES[effect], count
        return "异色", target, _STACK_ATTRIBUTES[effect], count
    if effect not in _STATS or row["conditionGroup"] or row["cumulativeConditionId"] or ids != row["targetIds"]:
        raise ValueError("unconfirmed leader effect")
    (ident,) = ids
    raw = refs["targets"][ident]["raw"]
    (field,) = (key for key in _TARGET_KEYS if raw[key])
    target = target_selector(refs, ident, field)
    if field == _COLOR_TARGET and target not in ATTRIBUTE_NAMES:
        raise ValueError("unknown leader color")
    if field == _LIVE_TARGET:
        target = _LIVE_TYPES[target]
    if field == _GEKISOU_TARGET:
        target = MISSIONS[target]
    return _TARGET_KEYS[field], target, effect, 1


def _leader(skill, rows, refs, card, band_ids):
    # Each stat has its own cap. Birthday skills can raise two different
    # stats by the same amount; adding those two caps would double the gain.
    bonuses = {}
    stack_count = 0
    for row in rows:
        key, target, stat, count = _leader_target(row, refs)
        if key in ("异色", "异激"):
            stack_count = count
        group = bonuses.setdefault((key, target), {})
        if stat in group:
            raise ValueError("duplicate leader bonus")
        group[stat] = _uint(row["effectValue"]) * count
    (band,) = (target for key, target in bonuses if key == "同团")
    primary = bonuses["同团", band]
    if len(bonuses) > 2 or len(primary) > 2 or len(primary) == 2 and 1000 in primary:
        raise ValueError("unsupported leader combination")
    if any(group.keys() != primary.keys() or len(set(group.values())) != 1 for group in bonuses.values()):
        raise ValueError("unequal leader stat caps")
    base = next(iter(primary.values()))
    total = sum(next(iter(group.values())) for group in bonuses.values())
    stats = tuple(_STATS[k] for k in (1003, 1001, 1002, 1000) if k in primary)
    fact = SkillFact("leaderSkill", skill["id"], "队长", base / 100, total / 100,
                     stats=stats, targets=tuple(bonuses), band_id=band)
    if band_ids != [band] or len(primary) != 1:
        return fact, ""
    stat = next(iter(primary))
    ability, band_bonus = _ATTRIBUTES[stat], _pct(base)
    if len(bonuses) == 1:
        return fact, COPY["队01" if stat == 1000 else "队02"].format(能力=ability, 加成=band_bonus)
    key, target = next(k for k in bonuses if k[0] != "同团")
    bonus = _pct(total - base)
    if key in ("异色", "异激"):
        excluded = ATTRIBUTE_NAMES[target] if key == "异色" else target
        return fact, COPY["队06"].format(能力=ability, 乐队加成=band_bonus, 人数上限=stack_count,
                                       排除属性=excluded, 加成上限=bonus)
    if stat == 1000:
        return fact, ""
    skills = card["resolvedSkills"]
    if key == "同色" and target == card["cardType"]:
        return fact, COPY["队03"].format(能力=ability, 乐队加成=band_bonus, 属性加成=bonus)
    if key == "同技" and [_LIVE_TYPES.get(k) for k in (skills.get("live") or {}).get("categories", ())] == [target]:
        return fact, COPY["队04"].format(能力=ability, 乐队加成=band_bonus, 演出类型加成=bonus)
    if key == "同激" and MISSIONS.get((skills.get("gekisou") or {}).get("gekisouMissionType")) == target:
        return fact, COPY["队05"].format(能力=ability, 乐队加成=band_bonus, 激奏类型加成=bonus)
    return fact, ""


def _live(skill, rows, refs, bands):
    if not bands or len(rows) != len(bands):
        return None, ""
    family = bands[0]["condition"]
    threshold = life_threshold(refs, rows[0]["conditionGroup"])[0] if family == "life" else None
    fact = live_fact(skill["id"], bands, threshold)
    if fact is None:
        return None, ""
    key = {"分": "演01", "纯P": "演02", "血": "演03", "条件P": "演04"}[fact.effect]
    shown = _pct(_uint(bands[-1]["value"]))
    return fact, COPY[key].format(加分=shown, 达标加分=shown, LIFE门槛=threshold,
                                  条件加分=shown, 失效判定="GOOD及以下")


def _gekisou_shape(row, refs, *, trigger_type, trigger, time=0, condition=(), release=(),
                   reset=(), execute=0, cumulative=False):
    return (row["activationTimeSecond"] == time and row["triggerType"] == trigger_type
            and not row["raw"]["_skillTargetIDs"] and not row["maxEffectValue"] and not row["effectLimitCount"]
            and row["executeLimitCount"] == execute and bool(row["cumulativeConditionId"]) == cumulative
            and condition_group(refs, row["triggerConditionGroup"]) == trigger
            and condition_group(refs, row["releaseConditionGroup"]) == release
            and condition_group(refs, row["executeLimitResetConditionGroup"]) == reset
            and condition_group(refs, row["conditionGroup"]) == condition)


def _mission_trigger(refs, row, kind, mission):
    trigger = condition_group(refs, row["triggerConditionGroup"])
    ((code, positive, values, (target,)),) = trigger
    if code != kind or not positive or values or target_selector(refs, target, _GEKISOU_TARGET, target_type=5) != mission:
        raise ValueError("unsupported mission trigger")
    return trigger


def _one_value(conditions, kind, positive=True):
    matches = [values for code, sign, values, ids in conditions if code == kind and sign == positive and not ids]
    ((value,),) = matches
    return value


def _life_pair(groups):
    """The two tiers cover complementary LIFE ranges at the same threshold."""
    threshold = _one_value(groups[1], 2001)
    if threshold != _one_value(groups[0], 2001, False):
        raise ValueError("inconsistent LIFE tiers")
    return threshold


def _gekisou(skill, rows, refs):
    mission = _uint(skill["gekisouMissionType"])
    values = [_uint(row["effectValue"]) for row in rows]
    types = tuple(_uint(row["effectType"]) for row in rows)
    kind, basic, reduced = {1: (12000, "激05", "激08"), 2: (11001, "激09", "激12"),
                           3: (13000, "激01", "激04")}[mission]

    def result(effect, copy, *, maximum=None, chance=None):
        unit = "pt" if effect == "点数" else "%" if mission == 2 else ""
        divisor = 100 if unit == "%" else 1
        cap = values[0] if maximum is None else maximum
        fact = SkillFact("gekisouSkill", skill["id"], effect, values[0] / divisor,
                         cap / divisor, unit, MISSIONS[mission], chance=chance)
        return fact, copy

    first = rows[0]
    if types in ((kind,), (kind, 3004)):
        group = condition_group(refs, first["triggerConditionGroup"])
        if mission == 1 and len(rows) == 1 and len(group) == 1 and group[0][0] == 7005:
            threshold = _one_value(group, 7005)
            if threshold and _gekisou_shape(first, refs, trigger_type=2, trigger=group):
                return result("连", COPY["激06"].format(增加量=values[0], 连击门槛=threshold))
        trigger = _mission_trigger(refs, first, 7020, mission)
        params = {"增加量": values[0], "提升比例": _pct(values[0])}
        if len(rows) == 1 and _gekisou_shape(first, refs, trigger_type=2, trigger=trigger):
            return result("纯", COPY[basic].format(**params))
        if (len(rows) == 2 and "BAD以下のライフ減少" in clean(skill["description"][0])
                and all(_gekisou_shape(row, refs, trigger_type=2, trigger=trigger, release=_SEGMENT_END)
                        for row in rows)):
            return result("减伤", COPY[reduced].format(**params, 减损判定="BAD及以下", 减损比例=_pct(values[1])))
    if mission == 2 and types == (11002,) and _gekisou_shape(
            first, refs, trigger_type=1, trigger=((7000, True, (3,), ()),)):
        return result("点数", COPY["激10"].format(LUCK点数=values[0]))
    if mission == 3 and types == (13002,):
        trigger = _mission_trigger(refs, first, 7010, mission)
        step, limit, ids = _cumulative(refs, first["cumulativeConditionId"], 1000)
        (target,) = ids
        if (step and target_selector(refs, target, "_judgement", target_type=4) == 6
                and _gekisou_shape(first, refs, trigger_type=1, trigger=trigger, time=9999,
                                   release=_SEGMENT_END, cumulative=True)):
            cap = values[0] * limit
            return result("叠", COPY["激02"].format(累计上限=cap), maximum=cap)
    if mission == 3 and types == (13000, 13000):
        trigger = _mission_trigger(refs, first, 7010, mission)
        groups = [condition_group(refs, row["conditionGroup"]) for row in rows]
        life = _life_pair(groups)
        if groups == [((2001, False, (life,), ()),), ((2001, True, (life,), ()),)] and all(
                _gekisou_shape(row, refs, trigger_type=1, trigger=trigger, time=99999, condition=group,
                               release=_SEGMENT_END, reset=_SEGMENT_END, execute=1)
                for row, group in zip(rows, groups)):
            return result("血", COPY["激03"].format(达标增量=values[1], LIFE门槛=life), maximum=max(values))
    if mission == 1 and types == (12000, 12000):
        groups = [condition_group(refs, row["triggerConditionGroup"]) for row in rows]
        life = _life_pair(groups)
        if groups == [((7005, True, (1,), ()), (2001, positive, (life,), ())) for positive in (False, True)] and all(
                _gekisou_shape(row, refs, trigger_type=2, trigger=group) for row, group in zip(rows, groups)):
            return result("血", COPY["激07"].format(达标增量=values[1], LIFE门槛=life), maximum=max(values))
    if mission == 2 and types == (11003, 11003) and values[0] == values[1]:
        trigger = _mission_trigger(refs, first, 7010, mission)
        groups = [condition_group(refs, row["conditionGroup"]) for row in rows]
        life = _life_pair(groups)
        chances = [_one_value(group, 4011) for group in groups]
        if (chances[0] <= chances[1] <= 100 and groups == [
                ((2001, pos, (life,), ()), (4011, True, (chance,), ()))
                for pos, chance in zip((False, True), chances)] and all(
                _gekisou_shape(row, refs, trigger_type=1, trigger=trigger, condition=group, release=_SEGMENT_END)
                for row, group in zip(rows, groups))):
            copy = COPY["激11"].format(抽选条累积量=_pct(values[0]), 基础概率=chances[0],
                                       LIFE门槛=life, 达标概率=chances[1])
            return result("概率", copy, chance=chances[1])
    return None, ""


def _level_five_rows(skill):
    rows = [row for row in skill["effects"] if row["level"] == 5]
    if not rows or len({row["effectId"] for row in rows}) != len(rows):
        raise ValueError("missing or duplicate Lv.5 skill effects")
    return rows


def member_leader_projection(skill, refs, card, band_ids):
    """Read all targets, even when the old short list wording is inapplicable."""
    try:
        rows = _level_five_rows(skill)
        if all(set(row["raw"]) == _LEADER_FIELDS for row in rows):
            return _leader(skill, rows, refs, card, band_ids)
    except (KeyError, ValueError, TypeError, IndexError):
        pass
    return None


def member_skill_projection(kind, skill, refs, live_bands):
    """Unknown mechanics keep the existing source summary and no searchable values."""
    try:
        rows = _level_five_rows(skill)
        if kind == "liveSkill":
            return _live(skill, rows, refs, live_bands)
        if kind == "gekisouSkill" and all(set(row["raw"]) == _GEKISOU_FIELDS for row in rows):
            return _gekisou(skill, rows, refs)
    except (KeyError, ValueError, TypeError, IndexError):
        return None, ""
    return None, ""
