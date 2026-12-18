# L3
# Input: User-selected activity/season IDs and verified board identities.
# Output: Inclusive compact ID ranges, region-checked activity and song artwork.
# Pos: Query / Shared ranking period selection.
# Effects: Optional read of the configured regional event metadata and captured catalog.
from __future__ import annotations

from dataclasses import replace
import re
import unicodedata

from ..data import regional_catalog
from ..domain.regions import REGIONS


SONG_SCOPES = {
    **dict.fromkeys(('总榜', '總榜', '综合', '綜合', '综合榜', '綜合榜', '总排名', '總排名'), 'total'),
    **dict.fromkeys(('单曲', '單曲', '单曲榜', '單曲榜', '歌曲榜'), 'song'),
}


def extract_period_ids(text: str, *, arena=False, adjacent=False):
    """Return residual arguments and inclusive ranges without expanding large untrusted IDs."""
    text = unicodedata.normalize('NFKC', text)
    prefix = r'(?:赛季(?:ID)?|賽季(?:ID)?|id)' if arena else r'(?:活动ID|活動ID|id)'
    prefix += r'\s*(?:[=:]\s*)?'
    suffix = '季' if arena else '期'
    anchor = re.compile(rf'(?<![a-z曲员員池卡歌])(?:{prefix}(?=\d)|第\s*(?=\d+\s*{suffix}))', re.I)
    first = re.compile(rf'(\d{{1,19}})(?!\d)\s*({suffix})?')
    end = re.compile(rf'\s*[-~—–至到]\s*(?:{prefix}|第\s*)?(\d{{1,19}})(?!\d)(?:\s*{suffix})?', re.I)
    separator = re.compile(r'\s*[,、;]\s*' + (r'|\s+' if adjacent else ''))
    parts, ranges = [], set()
    quoted = tuple(m.span() for m in re.finditer(r'"(?:\\.|[^"\\])*"', text))
    pos = cursor = 0
    while match := anchor.search(text, cursor):
        if any(a < match.start() < b for a, b in quoted):
            cursor = match.end()
            continue
        parts.append(text[pos:match.start()])
        pos = match.end()
        while True:
            num = first.match(text, pos)
            if num is None:
                raise ValueError('请填写有效 ID，例如 id7 或 id1-3。')
            low = high = int(num[1])
            pos = num.end(2) if num[2] else num.end(1)
            interval = end.match(text, pos)
            if interval:
                high = int(interval[1])
                pos = interval.end()
            if low <= 0 or high <= 0 or low > high:
                raise ValueError('ID 请用正整数，区间从小到大填写。')
            ranges.add((low, high))
            sep = separator.match(text, pos)
            if not sep:
                break
            nxt = sep.end()
            target = anchor.match(text, nxt)
            if target:
                pos = target.end()
            elif (first.match(text, nxt) and not re.match(
                    r'(?:\d{10,}|\d{1,4}[年月日号./]|\d{4}(?:[-/]\d{1,2}|-?[Qq]|[上下]半年)|\d{6}(?:\d{2})?(?!\d)'
                    r'|\d{1,2}\s*[-~—–至到]\s*\d{1,2}月)', text[nxt:])):
                pos = nxt
            else:
                pos = nxt
                break
        cursor = pos
    parts.append(text[pos:])
    return ' '.join(p.strip() for p in parts if p.strip()), tuple(sorted(ranges))


def period_matches(ranges, identity):
    return not ranges or any(a <= int(identity) <= b for a, b in ranges)


def enrich_event(repository, event, deadline=None):
    """Keep API time, event ID and board mapping. A mismatched edition cannot decorate this event."""
    metadata = getattr(repository.event_cutoffs, 'metadata', None)
    if metadata is not None and deadline is not None:
        event = metadata.enrich(event, deadline)
    capture = getattr(repository, 'capture_catalog', None)
    if capture is None:
        return event
    catalog = regional_catalog(capture())
    server = (getattr(catalog, 'metadata', {}) or {}).get('catalog_server', 'jp')
    if server != REGIONS[event.server].catalog:
        return event
    record = next((a for a in getattr(catalog, 'activities', ()) if str(a.id) == event.event_id), None)
    if record and event.start_ms and event.end_ms:
        same_window = (record.start_at is not None and round(record.start_at * 1000) == event.start_ms
                       and record.end_at is not None and round(record.end_at * 1000) == event.end_ms)
        if same_window:
            event = replace(event, title=record.title or event.title, banner=event.banner or record.image_url)
    songs = {str(s.id): s for s in getattr(catalog, 'songs', ())}
    result = []
    for song in event.songs:
        known = songs.get(song.music_id)
        if known:
            names = tuple(dict.fromkeys((song.title, *song.names, known.title, *known.titles)))
            song = replace(song, title=known.title, names=names, jacket=song.jacket or known.jacket_url)
        result.append(song)
    return replace(event, songs=tuple(result))
