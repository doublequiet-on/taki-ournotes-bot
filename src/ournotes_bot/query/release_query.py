# L3
# Input: a direct catalog command and the visible edition(s) of a single snapshot.
# Output: remaining arguments, a resolved calendar filter and matching debut days.
# Pos: Query / Deterministic, shared by songs, charts and both card families.
# Effects: no I/O or access change.
from dataclasses import dataclass
from datetime import date, datetime
import re
import unicodedata

from ..domain.query_dates import DATE_HINT, DateFilter, extract_dates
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


_TOKEN = re.compile(r'(?:"(?:\\.|[^"\\])*"|“[^”]*”|＂[^＂]*＂|「[^」]*」|[^\s"“＂「])+')


def split_dated_head(text, heads):
    if not DATE_HINT.search(unicodedata.normalize("NFKC", text)):
        return text
    # Match the longest direct command first, e.g. 查卡池 ahead of 查卡.
    word = text.split(None, 1)[0].casefold()
    head = next((name for name in heads if word.startswith(name)), None)
    if not head or word.startswith(("查活动时间", "查活动日程", "查活动下期")):
        return text
    if word != head:
        rest = text[len(head):]
        if (not head.startswith("查") and head not in {"event", "イベント"}
                and not DATE_HINT.match(unicodedata.normalize("NFKC", rest))):
            return text
        text = text[:len(head)] + " " + rest
    # Keep catalog_arguments as the single authority for server selection.
    # Only reposition complete tokens, never a quoted word inside a title.
    parts = text.split(None, 1)
    if len(parts) < 2:
        return text
    servers, words = [], []
    for word in _TOKEN.findall(parts[1]):
        token = unicodedata.normalize("NFKC", word).casefold()
        alias = re.sub(r"^(?:server|服务器|伺服器)[=:]", "", token)
        (servers if alias in REGION_ALIASES or alias != token else words).append(word)
    return " ".join([parts[0], *servers, *words]) if servers else text


def unquote_title(text):
    return re.sub(r'"[^"]+"|“[^”]+”|＂[^＂]+＂|「[^」]+」', lambda m: m[0][1:-1], text)


def release_query(text, records, region=None, *, chart=False, id_pairs=False, protect_numbers=None):
    today = datetime.now((region or CURRENT_REGION.get()).tz).date()
    rest, dates = extract_dates(text, today, reserved_ids={r.id for r in records},
                                chart=chart, id_pairs=id_pairs, protect_numbers=protect_numbers)
    if dates:
        return ReleaseQuery(rest, dates, region)
    return None
