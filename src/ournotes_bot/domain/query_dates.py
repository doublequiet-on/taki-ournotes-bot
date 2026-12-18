# L3: Query date syntax parsing and immutable date range matching.
from __future__ import annotations

import calendar
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re


DateRange = tuple[date | None, date | None]

# 1-to-1 character map so scan indices match the original string exactly.
_TRANSLATE = str.maketrans({
    **{chr(0xFF10 + i): chr(0x30 + i) for i in range(10)},   # ０-９ -> 0-9
    **{chr(0xFF21 + i): chr(0x41 + i) for i in range(26)},   # Ａ-Ｚ -> A-Z
    **{chr(0xFF41 + i): chr(0x61 + i) for i in range(26)},   # ａ-ｚ -> a-z
    "．": ".",
    "／": "/",
    "－": "-",
    "～": "~",
    "〜": "~",
    "：": ":",
    "＝": "=",
    "＃": "#",
    "\u3000": " ",
})

_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"|“[^”]*”|＂[^＂]*＂|「[^」]*」')

_FIELD_PREFIX = re.compile(r"(?:日期|时间|時間)[ \t]*[=:][ \t]*")
_PREFIX_UPTO = re.compile(r"(?:截至到|截止到|截至|截止)[ \t]*")
_PREFIX_FROM = re.compile(r"(?:^|(?<=[\s,，、/|;；=:]))(?:从|從|自)[ \t]*")
_RANGE_SEP = re.compile(r"[ \t]*(?:[-−–—~至到])[ \t]*")
_TO_TODAY = re.compile(r"[ \t]*至今")

_SUFFIX_MOD = re.compile(
    r"[ \t]*(?:"
    r"(?P<le>及以前|及之前|为止|為止)"
    r"|(?P<lt>之前|以前|前(?=$|[\s,，、/|;；]))"
    r"|(?P<ge>及以后|及之后|及以後|及之後|起)"
    r"|(?P<gt>之后|以后|之後|以後|后(?=$|[\s,，、/|;；])|後(?=$|[\s,，、/|;；]))"
    r")"
)
_ANY_SUFFIX_CHECK = re.compile(
    r"[ \t]*(?:及以前|及之前|为止|為止|之前|以前|及以后|及之后|及以後|及之後|起|之后|以后|之後|以後)"
)

_PROTECTED_ID = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:(?:活动|活動|卡池|歌曲|曲|技能|演出|队长|隊長|激奏|击奏|擊奏|角色)[ \t]*)?"
    r"(?:id(?:[ \t]*[=:][ \t]*|[ \t]*)|#[ \t]*)"
    r"\d+(?:[ \t]*[-−–—~至到][ \t]*\d+)?(?![\d月日号號年])",
    re.I,
)
_ID_PAIR = re.compile(r"(?<![^\s,、|或])([1-9]\d?)/([1-9]\d?)(?=[\s,、|或]|$)")
_PROTECTED_SLASH_CHAIN = re.compile(r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?){2,}(?![A-Za-z0-9_])")
_PROTECTED_DOT_CHAIN = re.compile(r"(?<![A-Za-z0-9_])\d+(?:\.\d+){2,}(?![A-Za-z0-9_])")
_NUMERIC_YMD_SLASH = re.compile(r"(?:19|20|21)\d{2}/\d{1,2}/\d{1,2}")
_NUMERIC_YMD_DOT = re.compile(r"(?:19|20|21)\d{2}\.\d{1,2}\.\d{1,2}")
_PROTECTED_UNIT_NUM = re.compile(
    r"(?<![A-Za-z0-9_./-])\d+(?:[./]\d+)?(?:[ \t]*[-−–—~至到][ \t]*\d+(?:[./]\d+)?)?"
    r"(?:[%％秒分名星级級万萬首张張人倍次]|(?:个|個)(?!月)|(?:pt|ms|bpm|s|w|p|k)(?![A-Za-z0-9_]))",
    re.I,
)
_PROTECTED_COMPARE = re.compile(
    r"(?:>=|<=|[<>≥≤=])[ \t]*(?P<value>\d+(?:\.\d+)?)"
    r"(?:[ \t]*[-−–—~至到][ \t]*\d+(?:\.\d+)?)?(?![\d月日号號年])"
)

_YEAR_PREFIX = r"(?:\d{4}年|\d{2}年|今年|本年|去年|前年|明年|后年|後年)"

_SHORTHAND_MONTH_RANGE = re.compile(
    rf"(?<![\d#])(?:(?P<year>{_YEAR_PREFIX})[ \t]*)?"
    r"(?P<m1>\d{1,2})[ \t]*[-−–—~至到][ \t]*(?P<m2>\d{1,2})月份?(?![\d日号號])"
)
_SHORTHAND_DAY_RANGE = re.compile(
    rf"(?<![\d#])(?:(?P<year>{_YEAR_PREFIX})[ \t]*)?"
    r"(?P<m>\d{1,2})月(?P<d1>\d{1,2})[日号號]?[ \t]*[-−–—~至到][ \t]*(?P<d2>\d{1,2})[日号號]"
)

_EP_CALENDAR = re.compile(
    rf"(?<![\d#])(?:(?P<year>{_YEAR_PREFIX})[ \t]*)?"
    r"(?:(?P<m>\d{1,2})月(?:份|(?P<d>\d{1,2})[日号號]|(?!\d))"
    r"|第?(?P<quarter>[一二三四五六七八九十零0-9])季度|(?P<half>[上下])半年)"
)
_EP_COMPACT_SEASON = re.compile(
    r"(?:(?P<year>(?:19|20|21)\d{2})(?:年|-)?|(?P<word>今年|去年|明年))?"
    r"(?:[Qq](?P<quarter>[0-9])(?![A-Za-z0-9_])|(?P<half>[上下])半年)"
)
_EP_SEP_YMD = re.compile(
    r"(?P<y>(?:19|20|21)\d{2})(?P<sep>[-/.])(?P<m>\d{1,2})(?P=sep)(?P<d>\d{1,2})(?![A-Za-z0-9_./月])"
)
_EP_SEP_YM = re.compile(
    r"(?P<y>(?:19|20|21)\d{2})(?P<sep>[-/.])(?P<m>\d{1,2})"
    r"(?![A-Za-z0-9_./])(?!(?P=sep)(?!(?:(?:19|20|21)\d{2}(?:[-/.年]|$)|\d{1,2}月))\d)"
)
_EP_COMPACT_YMD = re.compile(r"(?P<raw>(?:19|20|21)\d{6})(?![A-Za-z0-9_./年月日号號])")
_EP_COMPACT_YM = re.compile(r"(?P<raw>(?:19|20|21)\d{2}\d{2})(?![A-Za-z0-9_./年月日号號])")
_EP_CN_YEAR = re.compile(r"(?<![\d#])(?P<y>\d{4}|\d{2})年(?![级級龄齡])")
_EP_SEP_MD = re.compile(
    r"(?P<m>0?[1-9]|1[0-2])(?P<sep>[./])(?P<d>0?[1-9]|[12]\d|3[01])(?![A-Za-z0-9_./])"
)
_EP_RECENT = re.compile(r"(?:最近|过去|過去|近)[ \t]*(?P<n>\d+)[ \t]*(?P<unit>天|日|周|週|星期|个月|個月|月|年)")
_EP_RELATIVE = re.compile(
    r"今天|今日|昨天|昨日|前天|明天|明日|后天|後天"
    r"|本周|本週|这周|這周|這週|本星期|这星期|這星期|本礼拜|这礼拜"
    r"|上周|上週|上星期|上礼拜|下周|下週|下星期|下礼拜"
    r"|本月|这个月|這個月|上个月|上個月|上月|下个月|下個月|下月"
    r"|今年|本年|去年|前年|明年|后年|後年"
)

# Cheap hint for routing joined commands before the region and ID set are
# known. Actual date interpretation stays in extract_dates.
DATE_HINT = re.compile(
    r"\d+[年月日号號季]|\d{1,4}[./-]\d{1,2}|\d{6}(?:\d{2})?(?!\d)|"
    r"[上下]?半年|(?:第?[一二三四1-4])?季度|[qQ][1-4]|" + _EP_RELATIVE.pattern + "|" + _EP_RECENT.pattern
)

_QUARTER_CHARS = {"一": 1, "1": 1, "二": 2, "2": 2, "三": 3, "3": 3, "四": 4, "4": 4}
_BETWEEN_DATES_GAP = re.compile(r"^[ \t]*(?:[,，、/／|;；]|和|与|與|跟|及|或)[ \t]*$")
_LEFT_RESIDUAL_SEP = re.compile(r"(?:[ \t]*[,，、/／|;；])+[ \t]*$")
_RIGHT_RESIDUAL_SEP = re.compile(r"^[ \t]*(?:[,，、/／|;；][ \t]*)+")
_TRAILING_NUMERIC_TOKEN = re.compile(r"\d+(?:[./]\d+)?")


def _merge_ranges(ranges: tuple[DateRange, ...]) -> tuple[DateRange, ...]:
    ordered = sorted(
        ranges,
        key=lambda item: (item[0] is not None, item[0] or date.min, item[1] is None, item[1] or date.max),
    )
    merged: list[DateRange] = []
    for start, end in ordered:
        if not merged:
            merged.append((start, end))
            continue
        prev_start, prev_end = merged[-1]
        if prev_end is None:
            continue
        if start is None or prev_end == date.max or start <= prev_end + timedelta(days=1):
            new_end = None if end is None else max(prev_end, end)
            merged[-1] = (prev_start, new_end)
        else:
            merged.append((start, end))
    return tuple(merged)


@dataclass(frozen=True)
class DateFilter:
    """Immutable union of closed date intervals; None denotes an open boundary."""

    ranges: tuple[DateRange, ...]

    def __post_init__(self):
        if any(lo and hi and lo > hi for lo, hi in self.ranges):
            raise ValueError("日期区间起始日期不能晚于结束日期。")
        object.__setattr__(self, "ranges", _merge_ranges(self.ranges))

    def contains(self, day: date) -> bool:
        return self.overlaps(day, day)

    def overlaps(self, start: date, end: date) -> bool:
        return start <= end and any(
            (lo is None or lo <= end) and (hi is None or start <= hi)
            for lo, hi in self.ranges
        )

    @property
    def label(self) -> str:
        return "、".join(_label(lo, hi) for lo, hi in self.ranges)


def _label(start, end):
    if not start:
        return f"截至{end.isoformat()}" if end else "不限日期"
    if not end:
        return f"{start.isoformat()}起"
    if start == end:
        return start.isoformat()
    if start.day == 1 and end.day == _month_days(end.year, end.month):
        if start.year == end.year:
            if start.month == 1 and end.month == 12:
                return f"{start.year}年"
            if start.month == end.month:
                return f"{start.year}年{start.month}月"
            return f"{start.year}年{start.month}–{end.month}月"
        return f"{start.year}年{start.month}月–{end.year}年{end.month}月"
    return f"{start.isoformat()}~{end.isoformat()}"


def _month_days(year: int, month: int) -> int:
    if not 1 <= year <= 9999:
        raise ValueError(f"无效年份：{year}年。")
    if not 1 <= month <= 12:
        raise ValueError(f"无效月份：{month}月。")
    return calendar.monthrange(year, month)[1]


def _make_date(year: int, month: int, day: int) -> date:
    max_day = _month_days(year, month)
    if not 1 <= day <= max_day:
        raise ValueError(f"无效日期：{year}年{month}月没有{day}日。")
    return date(year, month, day)


def _month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, _month_days(year, month))


def _shift_months(day: date, months: int) -> date:
    total = day.year * 12 + (day.month - 1) + months
    year, month_zero = divmod(total, 12)
    month = month_zero + 1
    if not 1 <= year <= 9999:
        raise ValueError("日期超出有效范围。")
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _resolve_year_prefix(raw: str, today: date) -> int:
    if raw in ("今年", "本年"):
        return today.year
    if raw == "去年":
        return today.year - 1
    if raw == "前年":
        return today.year - 2
    if raw == "明年":
        return today.year + 1
    if raw in ("后年", "後年"):
        return today.year + 2
    digits = raw.rstrip("年")
    if len(digits) == 2:
        return 2000 + int(digits)
    year = int(digits)
    if not 1 <= year <= 9999:
        raise ValueError(f"无效年份：{year}年。")
    return year


@dataclass(frozen=True)
class _Endpoint:
    start: date
    end: date
    ambiguous_numeric: bool = False


def _relative(word, today):
    if word.endswith(("天", "日")):
        day = today + timedelta(days="前昨今明后".index(word[0].replace("後", "后")) - 2)
        return _Endpoint(day, day)
    offset = {"上": -1, "下": 1}.get(word[0], 0)
    if word.endswith(("周", "週", "星期", "礼拜")):
        mon = today - timedelta(days=today.weekday() - offset * 7)
        return _Endpoint(mon, mon + timedelta(days=6))
    if word.endswith("月"):
        month = _shift_months(today, offset)
        return _Endpoint(*_month_range(month.year, month.month))
    year = _resolve_year_prefix(word, today)
    return _Endpoint(date(year, 1, 1), date(year, 12, 31))


def _match_endpoint(seg, pos, today, reserved, previous=None):
    """Inherit the left endpoint's year, advancing only for an earlier month."""
    def year_for(month):
        return previous.year + int(month < previous.month) if previous else today.year

    def calendar_endpoint(year, month, day=None, *, count=1, ambiguous=False):
        year = year if year is not None else year_for(month)
        if day is not None:
            point = _make_date(year, month, day)
            return _Endpoint(point, point, ambiguous)
        last = month + count - 1
        end = _make_date(year, last, _month_days(year, last))
        return _Endpoint(date(year, month, 1), end, ambiguous)

    prev = seg[pos - 1] if pos else ""
    numeric = not (prev and (prev in "_#./" or (prev == "-" and not previous)
                             or (prev.isascii() and prev.isalnum())))
    m = _EP_CALENDAR.match(seg, pos)
    if m is None and numeric:
        m = _EP_COMPACT_SEASON.match(seg, pos)
    if m:
        fields = m.groupdict()
        raw = fields["year"] or fields.get("word")
        year = _resolve_year_prefix(raw, today) if raw else None
        if token := m["quarter"]:
            if token not in _QUARTER_CHARS:
                raise ValueError("季度应为第1至第4季度。")
            return calendar_endpoint(year, _QUARTER_CHARS[token] * 3 - 2, count=3), m.end()
        if m["half"]:
            return calendar_endpoint(year, 1 if m["half"] == "上" else 7, count=6), m.end()
        return calendar_endpoint(year, int(m["m"]), int(m["d"]) if m["d"] else None), m.end()

    if numeric:
        if m := _EP_SEP_YMD.match(seg, pos) or _EP_SEP_YM.match(seg, pos):
            day = m.groupdict().get("d")
            return calendar_endpoint(int(m["y"]), int(m["m"]), int(day) if day else None), m.end()
        if m := _EP_COMPACT_YMD.match(seg, pos) or _EP_COMPACT_YM.match(seg, pos):
            raw = m["raw"]
            if int(raw) not in reserved:
                day = int(raw[6:]) if len(raw) == 8 else None
                return calendar_endpoint(int(raw[:4]), int(raw[4:6]), day, ambiguous=True), m.end()
        if m := _EP_SEP_MD.match(seg, pos):
            return calendar_endpoint(None, int(m["m"]), int(m["d"]), ambiguous=True), m.end()

    if m := _EP_CN_YEAR.match(seg, pos):
        return calendar_endpoint(_resolve_year_prefix(m[0], today), 1, count=12), m.end()
    if _EP_RECENT.match(seg, pos):
        raise ValueError("请用上周、上个月或明确的起止日期。")
    if m := _EP_RELATIVE.match(seg, pos):
        return _relative(m[0], today), m.end()
    return None


def _apply_suffix(ep: _Endpoint, match: re.Match[str]) -> DateRange:
    if match.group("le") is not None:
        return None, ep.end
    if match.group("lt") is not None:
        if ep.start == date.min:
            raise ValueError("日期超出有效范围。")
        return None, ep.start - timedelta(days=1)
    if match.group("ge") is not None:
        return ep.start, None
    if match.group("gt") is not None:
        if ep.end == date.max:
            raise ValueError("日期超出有效范围。")
        return ep.end + timedelta(days=1), None
    raise AssertionError("unhandled suffix modifier")


def _match_date_expression(
    seg: str,
    pos: int,
    today: date,
    reserved: frozenset[int],
    id_pairs: bool,
) -> tuple[DateRange | None, int] | None:
    field_m = _FIELD_PREFIX.match(seg, pos)
    cursor = field_m.end() if field_m else pos

    upto_m = _PREFIX_UPTO.match(seg, cursor)
    from_m = None if upto_m else _PREFIX_FROM.match(seg, cursor)
    body_pos = upto_m.end() if upto_m else (from_m.end() if from_m else cursor)

    # The first month or day in these two ranges can omit its suffix.
    if m := _SHORTHAND_MONTH_RANGE.match(seg, body_pos):
        if upto_m:
            raise ValueError("日期范围修饰词冲突。")
        y1 = _resolve_year_prefix(m.group("year"), today) if m.group("year") else today.year
        m1, m2 = int(m.group("m1")), int(m.group("m2"))
        _month_days(y1, m1)
        y2 = y1 + 1 if m2 < m1 else y1
        _month_days(y2, m2)
        end_pos = m.end()
        if _ANY_SUFFIX_CHECK.match(seg, end_pos):
            raise ValueError("日期范围修饰词冲突。")
        return (_month_range(y1, m1)[0], _month_range(y2, m2)[1]), end_pos

    if m := _SHORTHAND_DAY_RANGE.match(seg, body_pos):
        if upto_m:
            raise ValueError("日期范围修饰词冲突。")
        year = _resolve_year_prefix(m.group("year"), today) if m.group("year") else today.year
        month, d1, d2 = int(m.group("m")), int(m.group("d1")), int(m.group("d2"))
        start = _make_date(year, month, d1)
        end = _make_date(year, month, d2)
        if start > end:
            raise ValueError("日期区间起始日期不能晚于结束日期。")
        end_pos = m.end()
        if _ANY_SUFFIX_CHECK.match(seg, end_pos):
            raise ValueError("日期范围修饰词冲突。")
        return (start, end), end_pos

    if id_pairs and (pair := _ID_PAIR.match(seg, pos)):
        if (int(pair[1]) in reserved and int(pair[2]) in reserved
                and not _RANGE_SEP.match(seg, pair.end()) and not _SUFFIX_MOD.match(seg, pair.end())):
            return None, pair.end()

    first = _match_endpoint(seg, body_pos, today, reserved)
    if first is None:
        return None
    ep1, after1 = first

    if to_today_m := _TO_TODAY.match(seg, after1):
        if upto_m:
            raise ValueError("日期范围修饰词冲突。")
        if ep1.start > today:
            raise ValueError("日期区间起始日期不能晚于结束日期。")
        end_pos = to_today_m.end()
        if _ANY_SUFFIX_CHECK.match(seg, end_pos):
            raise ValueError("日期范围修饰词冲突。")
        return (ep1.start, today), end_pos

    if sep_m := _RANGE_SEP.match(seg, after1):
        second = _match_endpoint(seg, sep_m.end(), today, reserved, previous=ep1.start)
        if second is not None:
            if upto_m:
                raise ValueError("日期范围修饰词冲突。")
            ep2, after2 = second
            if _ANY_SUFFIX_CHECK.match(seg, after2):
                raise ValueError("日期范围修饰词冲突。")
            return (ep1.start, ep2.end), after2
        if ep1.ambiguous_numeric and (rhs_num := _TRAILING_NUMERIC_TOKEN.match(seg, sep_m.end())):
            return None, rhs_num.end()

    if upto_m:
        if _ANY_SUFFIX_CHECK.match(seg, after1):
            raise ValueError("日期范围修饰词冲突。")
        return (None, ep1.end), after1

    if suf_m := _SUFFIX_MOD.match(seg, after1):
        if from_m and (suf_m.group("le") is not None or suf_m.group("lt") is not None):
            raise ValueError("日期范围修饰词冲突。")
        return _apply_suffix(ep1, suf_m), suf_m.end()

    # Do not consume a dangling "从"/"自" without a range or start suffix.
    if from_m:
        return None

    return (ep1.start, ep1.end), after1


_DURATION = re.compile(
    r"(?<!\S)(?:覆盖=)?(?:\d+(?:\.\d+)?(?:[/、,，]\d+(?:\.\d+)?){4}|\d+\.\d+)(?!\S)"
)


def _protected_spans(text, chart, date_values):
    # Explicit date fields outrank comparisons and standalone chart durations.
    for pattern in (_QUOTED, _PROTECTED_ID, _PROTECTED_UNIT_NUM):
        yield from pattern.finditer(text)
    for match in _PROTECTED_COMPARE.finditer(text):
        if match.start("value") not in date_values:
            yield match
    if chart:
        yield from (m for m in _DURATION.finditer(text) if m.start() not in date_values)
    for chain, ymd in ((_PROTECTED_SLASH_CHAIN, _NUMERIC_YMD_SLASH),
                       (_PROTECTED_DOT_CHAIN, _NUMERIC_YMD_DOT)):
        for m in chain.finditer(text):
            if not ymd.fullmatch(m[0]):
                yield m


def extract_dates(text: str, today: date, *, reserved_ids: Collection[int] = (),
                  chart: bool = False, id_pairs: bool = False,
                  protect_numbers=None) -> tuple[str, DateFilter | None]:
    """Leave original spelling, quote contents and non-calendar tokens intact."""
    if len(text) > 1024:
        raise ValueError("筛选条件过长，请精简后再查询。")
    if isinstance(today, datetime):
        today = today.date()
    normalized = text.translate(_TRANSLATE)
    chars = list(normalized)
    date_values = {m.end() for m in _FIELD_PREFIX.finditer(normalized)}
    for m in _protected_spans(normalized, chart, date_values):
        chars[m.start():m.end()] = ["\0"] * len(m[0])
    if protect_numbers and "." in normalized:
        for m in protect_numbers("".join(chars)):
            if m.start() in date_values:
                continue
            chars[m.start():m.end()] = ["\0"] * len(m[0])
    normalized = "".join(chars)
    reserved = frozenset(reserved_ids)
    ranges, parts = [], []
    pos = last = 0
    while pos < len(normalized):
        found = _match_date_expression(normalized, pos, today, reserved, id_pairs)
        if not found:
            pos += 1
            continue
        interval, end = found
        if interval:
            gap = text[last:pos]
            if not ranges or not _BETWEEN_DATES_GAP.fullmatch(gap):
                if ranges:
                    gap = _RIGHT_RESIDUAL_SEP.sub("", gap)
                parts.append(_LEFT_RESIDUAL_SEP.sub("", gap))
            ranges.append(interval)
            last = end
        pos = end
    if not ranges:
        return text, None
    parts.append(_RIGHT_RESIDUAL_SEP.sub("", text[last:]))
    return " ".join(part.strip() for part in parts if part.strip()), DateFilter(tuple(ranges))
