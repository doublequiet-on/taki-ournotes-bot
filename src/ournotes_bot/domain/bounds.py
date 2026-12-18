# L3
# Input: 数值上下界与开闭标记。
# Output: 闭合区间、单边比较或精确值的判断与文字表示。
# Pos: Domain / 玩家可见数值的统一比较。
# Effects: None.
from dataclasses import dataclass


@dataclass(frozen=True)
class Bounds:
    low: float | None = None
    high: float | None = None
    low_open: bool = False
    high_open: bool = False

    def contains(self, value):
        if value is None:
            return False
        if self.low is not None and (value < self.low or self.low_open and value == self.low):
            return False
        if self.high is not None and (value > self.high or self.high_open and value == self.high):
            return False
        return True

    @property
    def operator(self):
        if self.low is None:
            return "<" if self.high_open else "<="
        if self.high is None:
            return ">" if self.low_open else ">="
        return "=" if self.low == self.high else "-"

    def label(self):
        if self.operator == "-":
            return f"{self.low:g}-{self.high:g}"
        return self.operator + f"{self.low if self.low is not None else self.high:g}"
