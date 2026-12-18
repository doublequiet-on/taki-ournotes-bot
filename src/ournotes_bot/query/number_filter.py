# L3
# Input: 单个比较、数值或双边区间，字段和单位由调用方限定。
# Output: 可比较的上下界，非法区间抛出 ValueError。
# Pos: Query / Deterministic，歌曲等级及技能数值的共同语法。
# Effects: None.
import re

from ..domain.bounds import Bounds


_NUMBER = r"\d{1,8}(?:\.\d{1,4})?"
_VALUE = re.compile(
    rf"(>=|<=|[<>=≥≤]|大于|小于|至少|至多)?({_NUMBER})(?:[-~〜到至]({_NUMBER}))?(\+|以上|以下)?"
)


def parse_bounds(text: str) -> Bounds | None:
    found = _VALUE.fullmatch(text)
    if not found:
        return None
    prefix, raw, end, suffix = found.groups()
    if (prefix and (end or suffix)) or (end and suffix):
        raise ValueError("查询条件存在冲突。")
    number = float(raw)
    if end:
        if number > float(end):
            raise ValueError("查询条件存在冲突，区间下限不能高于上限。")
        return Bounds(number, float(end))
    op = prefix or suffix
    if op in (">", "大于", ">=", "≥", "至少", "以上", "+"):
        return Bounds(number, None, op in (">", "大于"))
    if op in ("<", "小于", "<=", "≤", "至多", "以下"):
        return Bounds(None, number, False, op in ("<", "小于"))
    return Bounds(number, number)
