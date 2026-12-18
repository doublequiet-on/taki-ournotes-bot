# L3
# Input: a direct catalog command and the visible edition(s) of a single snapshot.
# Output: remaining arguments, a resolved calendar filter and matching debut days.
# Pos: Query / Deterministic, shared by songs, charts and both card families.
# Effects: no I/O or access change.
from dataclasses import dataclass
from datetime import date, datetime
import re
import unicodedata

from ..domain.query_dates import DateFilter, extract_dates
from ..domain.regions import CURRENT_REGION, REGION_ALIASES, Region


@dataclass(frozen=True)
class ReleaseQuery:
    text: str
    dates: DateFilter
    region: Region | None

    @property
    def label(self):
        return (self.region.label + " " if self.region else "") + self.dates.label

    @property
    def description(self):
        return f"{self.text} {self.label}".strip()

    def matching(self, catalog, resource, records, difficulty="") -> dict[int, date]:
        days = catalog.release_days(resource, records, self.region, difficulty)
        return {i: day for i, day in days.items() if self.dates.contains(day)}


# Only dates can join a previously space-delimited command. In particular 查卡池
# must never become 查卡 with 池 as part of its filter.
_JOINED = re.compile(r"^(查留影卡面|查留影卡(?!面)|查卡面|查卡(?!池|面)|查谱面|查曲|查卡池|查活动(?!时间|日程|下期)|event|イベント)(?=\S)", re.I)
_DATE = re.compile(r"\d+[年月日号季]|(?:今|昨|上|近|本|这|去|明|下|前)(?:个)?[年月周天季度]|"
                   r"\d{1,4}[./-]\d{1,2}|\d{6}(?:\d{2})?(?!\d)|半年|季度|[qQ][1-4]")


_TOKEN = re.compile(r'(?:"(?:\\.|[^"\\])*"|“[^”]*”|＂[^＂]*＂|[^\s"“＂])+')
_HEADS = {"查卡", "查卡面", "查留影卡", "查留影卡面", "查曲", "查谱面",
          "查活动", "查卡池", "event", "イベント"}


def split_dated_head(text):
    if not _DATE.search(unicodedata.normalize("NFKC", text)):
        return text
    if match := _JOINED.match(text):
        text = text[:match.end()] + " " + text[match.end():]
    # Keep catalog_arguments as the single authority for server selection.
    # Only reposition complete tokens, never a quoted word inside a title.
    parts = text.split(None, 1)
    if len(parts) < 2 or parts[0].casefold() not in _HEADS:
        return text
    servers, words = [], []
    for word in _TOKEN.findall(parts[1]):
        token = unicodedata.normalize("NFKC", word).casefold()
        alias = re.sub(r"^(?:server|服务器|伺服器)[=:]", "", token)
        (servers if alias in REGION_ALIASES or alias != token else words).append(word)
    return " ".join([parts[0], *servers, *words]) if servers else text


def unquote_title(text):
    return re.sub(r'"([^"]+)"|“([^”]+)”|＂([^＂]+)＂', lambda m: m[1] or m[2] or m[3], text)


def release_query(text, records, region=None, *, chart=False, id_pairs=False, protect_numbers=None):
    today = datetime.now((region or CURRENT_REGION.get()).tz).date()
    rest, dates = extract_dates(text, today, reserved_ids={r.id for r in records},
                                chart=chart, id_pairs=id_pairs, protect_numbers=protect_numbers)
    if dates:
        return ReleaseQuery(rest, dates, region)
    return None
