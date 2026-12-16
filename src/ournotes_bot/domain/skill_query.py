# L3
# Input: 已解析的单个查询词及其数值区间。
# Output: 可去重的技能筛选条件。连写的类型、效果和数值始终属于同一项。
# Pos: Domain / card selection.
# Effects: None.
from dataclasses import dataclass
from typing import Literal

from .bounds import Bounds


@dataclass(frozen=True)
class SkillTerm:
    axis: Literal["id", "target", "stats", "count", "life", "big", "mission",
                  "effect", "base", "max", "chance"]
    scope: Literal["", "leader", "live", "gekisou"] = ""
    effect: str = ""
    mission: str = ""
    value: int | str | tuple[str, ...] | None = None
    bounds: Bounds | None = None
    unit: str = ""
