# L3: Position syntax and score differences shared by both ranking queries.
from dataclasses import dataclass
import re

KEY_POSITIONS = (1, 2, 3, 10, 50, 100)
ARENA_POSITIONS = (*KEY_POSITIONS, 200, 500, 1000)
_NUMBER = r'[tT]?[+-]?\d+(?:\.\d+)?'
RANK_PART = re.compile(rf'(?<!\S)({_NUMBER})(?:\s*[-—–~～到]\s*({_NUMBER}))?(?!\S)')


def nearby_window(position: int, limit: int) -> tuple[int, int]:
    return max(1, position - 10), min(limit, position + 10)


@dataclass(frozen=True)
class PositionSelection:
    mode: str = 'trend'
    positions: tuple[int, ...] = ()
    target: int | None = None


def select_positions(text: str, limit: int) -> tuple[PositionSelection, str]:
    words = text.split()
    single = '单档' in words
    listing = '榜单' in words
    if words.count('单档') + words.count('榜单') > 1:
        raise ValueError('排名条件冲突，请保留一种查询方式。')
    remaining = ' '.join(word for word in words if word not in {'单档', '榜单'})
    normalized = re.sub(r'(?<=\d),(?=\s*[tT]?\d)', ' ', remaining)
    matches = tuple(RANK_PART.finditer(normalized))
    if not matches:
        if single:
            raise ValueError('请指定一个档位，例如 单档 50。')
        if listing:
            return PositionSelection('range', tuple(range(1, 21))), remaining
        return PositionSelection(), remaining
    rest = ' '.join(RANK_PART.sub(' ', normalized).split())
    points, ranges = [], []
    for match in matches:
        first, last = match.groups()
        bounds = [v.lstrip('tT') for v in (first, last) if v is not None]
        if any(not re.fullmatch(r'[1-9][0-9]{0,8}', v) or int(v) > limit for v in bounds):
            raise ValueError(f'名次必须为 1～{limit} 的整数，区间不能越界。')
        if last is not None:
            ranges.append(tuple(map(int, bounds)))
        else:
            points.append(int(bounds[0]))
    if ranges:
        if points or single or len(set(ranges)) != 1:
            raise ValueError('排名条件冲突，请只保留一个附近排名或一个区间。')
        first, last = ranges[0]
        if last < first:
            raise ValueError('排名区间不能倒序，请将较小排名写在前面。')
        if last - first >= 100:
            raise ValueError('连续区间一次最多查 100 个位置。')
        return PositionSelection('range', tuple(range(first, last + 1))), rest
    values = tuple(sorted(set(points)))
    if single:
        if len(points) != 1:
            raise ValueError('单档只能指定一个位置。')
        return PositionSelection('discrete', values), rest
    if len(values) == 1:
        first, last = nearby_window(values[0], limit)
        return PositionSelection('near', tuple(range(first, last + 1)), values[0]), rest
    if any(not match[1].lower().startswith('t') for match in matches):
        raise ValueError('多个排名请使用 T1 T10 T37，单个数字表示前后十名。')
    if len(values) > 5:
        raise ValueError('一次最多指定五个不同排名。')
    return PositionSelection('discrete', values), rest


def difference(score, reference):
    return score - reference if score is not None and reference is not None else None


def signed(value):
    if value is None:
        return ''
    return f'+{value}' if value > 0 else str(value).replace('-', '−')
