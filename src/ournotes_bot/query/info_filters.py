# L3
# Input: Visible regional records, player arguments and query time.
# Output: ID/date selection shared by activities and gacha, plus remaining words.
# Pos: Query / Deterministic information filtering.
# Effects: None.
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..data import normalize
from ..domain.query_dates import extract_dates
from ..domain.regions import CURRENT_REGION
from .info_query import state

QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”|「([^」]+)」')
POSITIVE_ID = re.compile(r'[1-9][0-9]{0,15}')
OPERATORS = {'>=': '>=', '≥': '>=', '以上': '>=', '至少': '>=', '<=': '<=', '≤': '<=',
             '以下': '<=', '至多': '<=', '>': '>', '大于': '>', '<': '<', '小于': '<'}
_NUMBER = r'[+\-−]?[0-9]+(?:\.[0-9]+)?'
_ID = re.compile(
    rf'(?<![^\s,、/])(?:#\s*)?(?:(?P<low>{_NUMBER})\s*[-−–—~至到]\s*(?P<high>{_NUMBER})'
    rf'|(?P<op>>=|<=|>|<|≥|≤|大于|小于|至少|至多)\s*(?P<bound>{_NUMBER})'
    rf'|(?P<suffix_bound>{_NUMBER})\s*(?P<suffix>以上|以下)|(?P<single>{_NUMBER}))(?=[\s,、/]|$)')
_TYPED_NUMBER = re.compile(r'(?<![^\s+])(?:活动)?(类型|成员卡|留影卡)\s*(?:id\s*)?(?:[=#]\s*)?'
                           r'([0-9]+(?:\s*[,、/]\s*[0-9]+)*)', re.I)


@dataclass(frozen=True)
class Selection:
    records: tuple
    words: str
    title: str = ''
    id_label: str = ''
    date_label: str = ''
    missing: tuple[str, ...] = ()


def separate_words(words, known):
    """Split two joined selectors only when there is a single known reading."""
    separated = []
    longest = max(map(len, known), default=0)
    for word in words:
        key = normalize(word)
        if key in known or len(key) > 2*longest or '=' in word:
            separated.append(word)
            continue
        choices = [(key[:i], key[i:]) for i in range(1, len(key)) if key[:i] in known and key[i:] in known]
        separated.extend(choices[0] if len(choices) == 1 else (word,))
    return separated


def invalid_term(term):
    """Reject empty punctuation even after a list selector, before reading the snapshot."""
    if not term:
        return False
    literal = unicodedata.normalize('NFKC', term)
    rest = re.sub(r'^(?:列表|全部|all|历史)\s+', '', literal, flags=re.I)
    if not normalize(rest) or re.fullmatch(r'[+\-−]\d+', rest):
        return True
    bounds = re.fullmatch(r'(\d{1,3})\s*[-−–—~至到]\s*(\d{1,3})', rest)
    return bool(bounds and int(bounds[1]) > int(bounds[2]))


def _overlaps(window, dates, tz):
    if window.start_at is None or window.end_at is None or window.start_at >= window.end_at:
        return False
    # An opening ending at local midnight does not run into the next day.
    first = datetime.fromtimestamp(window.start_at, tz)
    last = datetime.fromtimestamp(window.end_at, tz) - timedelta(microseconds=1)
    return dates.overlaps(first.date(), last.date())


def _read_ids(term, kind):
    term = re.sub(rf'(?<![^\s,、/])(?:{kind}\s*)?id(?=\s|[=<>≥≤\d+\-−]|$)\s*=?\s*', '#', term, flags=re.I)
    ids = []
    bounds = []

    def consume(match):
        if match.start() and term[match.start()-1] in ',、/' and match.start() > 1:
            # Keep a typed mixed list such as 类型 挑战演出,2 intact.
            previous = term[:match.start()-1].split()
            if previous and not previous[-1][-1].isdecimal():
                return match[0]
        numbers = [n for n in (match['low'], match['high'], match['single'], match['bound'], match['suffix_bound']) if n]
        if any(not POSITIVE_ID.fullmatch(n) or int(n) > 2**53 - 1 for n in numbers):
            raise ValueError(f'{kind} ID 请使用正整数。')
        value = int(numbers[0])
        if match['low']:
            high = int(match['high'])
            if high < value:
                raise ValueError(f'{kind} ID 区间起点不能大于终点。')
            bounds.append((value, high, f'{value}到{high}'))
        elif match['single']:
            ids.append(value)
        else:
            op = OPERATORS[match['op'] or match['suffix']]
            bounds.append((value + (op == '>') if op.startswith('>') else None,
                           value - (op == '<') if op.startswith('<') else None, op + str(value)))
        return ' '

    rest = _ID.sub(consume, term)
    # Strip delimiters between consumed IDs only. Keep e.g. 属性=红,蓝 together.
    rest = re.sub(r'(?<!\S)[,、/]+(?=\s|$)', ' ', rest).strip()
    if len(bounds) > 1 or (bounds and ids):
        raise ValueError(f'{kind} ID 请填写多个编号或一个区间。')
    for word in rest.split():
        if kind == '卡池' and word == '+':
            continue
        if word.startswith('#') or re.fullmatch(r'[+\-−0-9.至到~–—]+', word) or normalize(word).isdecimal():
            raise ValueError(f'{kind} ID 请使用正整数或区间，例如 2 5 或 ID 2到5。')
    return rest, tuple(dict.fromkeys(ids)), bounds[0] if bounds else None


def select(term, records, now, kind):
    """Resolve full titles before free filters. Quoting always reserves literal words."""
    term = unicodedata.normalize('NFKC', term).strip()
    reserved = {r.id for r in records}
    needle = normalize(term)
    if term and not needle:
        raise ValueError(f'请提供{kind}名称或 ID。')

    def full_title(key):
        return key and not key.isdecimal() and any(
            key == normalize(n) for r in records for n in (r.title, *r.names.values()) if n)

    if full_title(needle):
        return Selection(records, '', title=term)

    quoted = [m[1] or m[2] or m[3] for m in QUOTED.finditer(term)]
    if any(not normalize(t) for t in quoted):
        raise ValueError(f'请提供{kind}名称。')
    term = QUOTED.sub(' ', term)
    term = _TYPED_NUMBER.sub(lambda m: ' '.join(m[1] + n for n in re.split(r'\s*[,、/]\s*', m[2])), term)
    # A slash between two existing catalog IDs retains its old ID meaning.
    term = re.sub(r'(?<![^\s,、])([1-9]\d?)/([1-9]\d?)(?=[\s,、]|$)',
                  lambda m: m[1] + ' ' + m[2] if {int(m[1]), int(m[2])} <= reserved else m[0], term)
    tz = CURRENT_REGION.get().tz
    rest, dates = extract_dates(term, datetime.fromtimestamp(now, tz).date(), reserved_ids=reserved)
    # A date can surround a full title containing a number like "26-27".
    # Reserve that title before treating any of its words as a pool ID range.
    if dates and not quoted and full_title(normalize(rest)):
        quoted, rest = [rest], ''
    rest, ids, bounds = _read_ids(rest, kind)
    if rest and not normalize(rest):
        raise ValueError(f'请提供{kind}名称或 ID。')

    ordered = sorted(records, key=lambda r: ((r.notice or r).start_at is not None,
                     (r.notice or r).start_at or 0, r.id), reverse=True)
    id_label = ''
    missing = ()
    if ids:
        index = {r.id: r for r in ordered}
        ordered = [index[i] for i in ids if i in index]
        id_label = '、'.join(map(str, ids))
        unknown = [str(i) for i in ids if i not in index]
        if unknown:
            missing = (f'未找到{kind} ID ' + '、'.join(unknown),)
    elif bounds:
        low, high, id_label = bounds
        ordered = [r for r in ordered if (low is None or low <= r.id) and (high is None or r.id <= high)]
    if dates:
        ordered = [r for r in ordered if _overlaps(r.notice or r, dates, tz)]
    return Selection(tuple(ordered), rest, ' '.join(quoted), id_label, dates.label if dates else '', missing)


def nearest(records, now, *, upcoming=True):
    """Select the opening closest to now and keep ties in catalog order."""
    current = tuple(r for r in records if state(r, now) == '时间窗内')
    if current:
        return current
    if upcoming:
        future = tuple(r for r in records if state(r, now) == '尚未开始')
        if future:
            start = min((r.notice or r).start_at for r in future)
            return tuple(r for r in future if (r.notice or r).start_at == start)
    ended = tuple(r for r in records if state(r, now) == '已结束')
    if not ended:
        return ()
    end = max((r.notice or r).end_at for r in ended)
    return tuple(r for r in ended if (r.notice or r).end_at == end)
