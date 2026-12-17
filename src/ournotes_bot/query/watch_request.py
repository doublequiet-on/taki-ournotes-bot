# L3
# Input: Arguments following the mandatory 查岗 subcommand.
# Output: One region, target, anchor period, scope and optional history filters.
# Pos: Query / Personal ranking requests.
# Effects: None.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import re
import unicodedata

from ..domain.query_dates import DateFilter, extract_dates
from ..domain.regions import REGION_ALIASES, REGIONS
from .entity_lexicon import band_id
from .ranking_periods import extract_period_ids


@dataclass(frozen=True, repr=False)
class WatchRequest:
    arena: bool
    region: str
    mode: str
    position: int | None
    profile: str | None
    anchor: int | None
    ranges: tuple[tuple[int, int], ...]
    dates: DateFilter | None
    anchor_dates: DateFilter | None
    scope: str = 'all'
    song_id: str = ''
    song_name: str = ''
    band: int | None = None

    @property
    def command(self):
        return '/查激奏榜线 查岗' if self.arena else '/查榜线 查岗'


def usage(arena=False):
    cmd = '/查激奏榜线 查岗' if arena else '/查榜线 查岗'
    return f'请指定名次或玩家 ID，例如 {cmd} T10 或 {cmd} 55094686404 历史。'


def _one(values, message):
    if len(set(values)) > 1:
        raise ValueError(message)
    return next(iter(values), None)


def parse_watch(arguments, *, arena=False, default='jp', now=None):
    text = unicodedata.normalize('NFKC', arguments).strip()
    # Protect an explicitly named song, including titles containing dates, ranks or "历史".
    song_names = []

    def capture(match):
        value = match[1]
        try:
            song_names.append(json.loads(value) if value.startswith('"') else value)
        except ValueError as exc:
            raise ValueError('请检查歌名引号。') from exc
        return ' '

    if not arena:
        text = re.sub(r'歌名\s*=\s*("(?:\\.|[^"\\])*"|[^\s"]+)', capture, text)
    regions, parts = [], []
    for token in text.split():
        alias = re.sub(r'^(?:server|服务器|伺服器)[=:]', '', token.casefold())
        if alias in REGION_ALIASES:
            regions.append(REGION_ALIASES[alias])
        else:
            parts.append(token)
    region = _one(regions, '请一次指定一个区服。') or default
    today = (datetime.now(REGIONS[region].tz) if now is None else
             datetime.fromtimestamp(now, REGIONS[region].tz)).date()
    text = ' '.join(parts).replace('歷史', '历史').replace('記錄', '记录')
    if text.count('历史') + text.count('记录') > 1:
        raise ValueError('请保留一种查询方式，记录或历史。')
    mode = 'history' if '历史' in text else 'records' if '记录' in text else 'main'
    before, _, after = text.replace('记录', ' ').partition('历史')
    before, anchors = extract_period_ids(before, arena=arena)
    if len(anchors) > 1 or anchors and anchors[0][0] != anchors[0][1]:
        raise ValueError('锁定玩家只需一个 ID。多期筛选请写在「历史」后面。')
    anchor = anchors[0][0] if anchors else None
    has_target = bool(re.search(r'(?:^|\s)[tT]?\d+(?=\s|$)', before))
    after, ranges = extract_period_ids(after, arena=arena, adjacent=has_target)
    rest = ' '.join((before, after))
    reserved = ()
    if arena and re.fullmatch(r'\s*\d{6}(?:\d{2})?\s*', rest):
        reserved = (int(rest),)
    anchor_dates = None
    if mode == 'history' and re.search(r'(?<![0-9])[1-9][0-9]{9,19}(?![0-9])', rest):
        # Looking up a public ID has no seasonal qualification requirement.
        rest, dates = extract_dates(rest, today, reserved_ids=reserved)
    else:
        before, anchor_dates = extract_dates(before, today, reserved_ids=reserved)
        after, dates = extract_dates(after, today, reserved_ids=reserved)
        rest = ' '.join((before, after))
    targets, scopes, song_ids, terms = [], [], [], []
    for token in rest.split():
        if not arena and token in {'总榜', '總榜', '综合榜', '綜合榜', '单曲', '單曲'}:
            scopes.append('song' if token in {'单曲', '單曲'} else 'total')
        elif not arena and (song := re.fullmatch(r'(?:歌曲|曲)ID=([1-9]\d{0,18})', token, re.I)):
            song_ids.append(song[1])
        elif match := re.fullmatch(r'([tT]?)([1-9][0-9]{0,19})', token):
            number = match[2]
            if not match[1] and 10 <= len(number) <= (19 if arena else 20):
                targets.append((None, number))
            elif int(number) <= (999_999_999 if arena else 100):
                targets.append((int(number), None))
            else:
                raise ValueError('请使用有效名次或纯数字玩家 ID。' + usage(arena))
        else:
            terms.append(token)
    if len(targets) != 1:
        raise ValueError(usage(arena))
    scope = _one(scopes, '请保留一种榜单选择。') or 'all'
    band = None
    if arena and terms:
        band = band_id(' '.join(terms))
        if band is None:
            raise ValueError('请指定一个乐队。' + usage(True))
    elif not arena and terms:
        if scope != 'song':
            raise ValueError(usage())
        song_names.append(' '.join(terms))
    if len(song_names) + len(song_ids) > 1 or (song_names or song_ids) and scope == 'total':
        raise ValueError('请保留一首课题曲或只查总榜。')
    if song_names or song_ids:
        scope = 'song'
    return WatchRequest(arena, region, mode, *targets[0], anchor, ranges, dates, anchor_dates, scope,
                        next(iter(song_ids), ''), next(iter(song_names), ''), band)
