"""Lv.5 numeric readings for the two card lists, in captured skill-slot order."""
from collections import defaultdict


def _limit(effect, refs):
    ident = effect.get("cumulativeConditionId")
    if not ident:
        return 1
    raw = refs["cumulativeConditions"].get(ident, {}).get("raw", {})
    n = raw.get("_maxCumulativeCount")
    return n if type(n) is int and n > 0 else None


def _leader(rows, refs):
    # Sum simultaneous contributions to one stat. A two-stat birthday card
    # has the same cap on both stats; those caps must not be added together.
    totals = defaultdict(int)
    for effect in rows:
        kind = effect["effectType"]
        if kind in (1501, 1502, 1503) and effect.get("cumulativeConditionId"):
            kind -= 500
        elif kind not in (1000, 1001, 1002, 1003) or effect.get("cumulativeConditionId"):
            return None
        count = _limit(effect, refs)
        if count is None:
            return None
        totals[kind] += effect["effectValue"] * count
    values = set(totals.values())
    if len(values) == 1:
        return f"{values.pop() / 100:g}%"
    return None


def _gekisou(rows, refs):
    # Damage reduction (3004) is secondary to the displayed mission.
    rows = [r for r in rows if r["effectType"] != 3004]
    if len({r["effectType"] for r in rows}) != 1:
        return None
    best = max(rows, key=lambda e: e["effectValue"])
    kind, value = best["effectType"], best["effectValue"]
    if kind == 11001:
        return f"+{value / 100:g}%"
    if kind == 11002:
        return f"+{value}pt"
    if kind == 11003:
        return f"{value / 100:g}%"
    if kind in (12000, 13000):
        return f"+{value}"
    if kind == 13002 and best.get("cumulativeConditionId"):
        count = _limit(best, refs)
        if count is not None:
            return f"+{value * count}"
    return None


def _support(rows, refs):
    codes = {e["effectType"] for e in rows}
    if len(codes) != 1:
        return None
    kind = codes.pop()
    value = max(e["effectValue"] for e in rows)
    if kind == 15000:
        return f"+{value / 1000:g}秒"
    if kind == 3001:
        return f"+{value} LIFE"
    if kind in (2000, 4004, 11003):
        return f"+{value / 100:g}%"
    if kind == 11005:
        # LUCK lottery: the effect value is the prize, not its probability.
        from .member_list_skill import lottery_chance

        chance = lottery_chance(rows, refs)
        return f"{chance}%" if chance is not None else None
    field = {2001: "maxEffectValue", 12004: "effectLimitCount", 12006: "effectLimitCount",
             13005: "executeLimitCount", 3003: "activationTimeSecond"}.get(kind)
    if not field or not all(type(e.get(field)) is int and e[field] > 0 for e in rows):
        return None
    cap = max(e[field] for e in rows)
    if kind == 2001:
        return f"上限{cap / 100:g}%"
    if kind == 3003:
        return f"{cap}秒"
    return f"最多{cap}次"


def tile_reading(kind, skill, refs, live_bands):
    """Only project a known effect family. Keep unknown effects out of the numbers."""
    rows = [e for e in skill["effects"] if e["level"] == 5]
    if not rows or len({r["effectId"] for r in rows}) != len(rows):
        return None
    if any(type(e.get("effectValue")) is not int or e["effectValue"] < 0 for e in rows):
        return None
    if kind == "leaderSkill":
        return _leader(rows, refs)
    if kind == "liveSkill":
        if live_bands:
            return f"{max(b['value'] for b in live_bands) / 100:g}%"
        return None
    if kind == "gekisouSkill":
        return _gekisou(rows, refs)
    if kind in ("supportSkill", "gekisouSupportSkill"):
        return _support(rows, refs)
    return None
