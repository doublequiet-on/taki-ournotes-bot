# L3
# Input: A regional season catalog, a parsed ranking request and an injected public data source.
# Output: A season candidate list or five measured Arena standings in one table.
# Pos: Query / Arena season and band selection.
# Effects: Foreground board reads and optional scoped history. No scheduled sampling.
from datetime import datetime

from ..domain.arena_history import ArenaResult
from ..domain.public_queries import ArenaRequest, PublicQueryError
from ..domain.regions import REGIONS
from .arena_history import _page, read_arena
from .contracts.info import InfoRow, InfoView
from .entity_lexicon import BANDS
from .info_query import answer
from .ranking_periods import period_matches


def seasons_for(request, catalog):
    """Use the game region's opening day. Multiple ID and date filters are independently unioned."""
    zone = REGIONS[request.region].tz
    matches = [s for s in catalog['entries'].values()
               if period_matches(request.season_ranges, s['seasonId'])
               and (request.dates is None or request.dates.contains(datetime.fromtimestamp(s['startAt']/1000, zone).date()))
               and (request.band is None or any(b['bandId'] == request.band for b in s['leagues']))]
    return sorted(matches, key=lambda s: s['startAt'], reverse=True)


def _command(request, season):
    parts = ['/查激奏榜线', request.region, f'id{season}']
    if request.band is not None:
        parts.append(BANDS[request.band])
    if request.view == 'near':
        parts.append(f'T{request.target}')
    elif request.view == 'board':
        parts.append(f'{request.first}-{request.last}')
    elif request.view in ('lines', 'seasons'):
        if len(request.positions) == 1:
            parts.append('单档')
        parts.extend(f'T{n}' for n in request.positions)
        if request.view == 'seasons':
            parts.append('历史')
    elif request.view == 'race':
        parts.append('前十竞速')
        if request.period:
            year, month, day, h1, m1, h2, m2 = request.period
            prefix = f'{year}年' if year else ''
            parts.append(f'{prefix}{month}月{day}日 {h1:02}:{m1:02}-{h2:02}:{m2:02}')
        elif request.duration_ms != 3_600_000:
            hours, tail = divmod(request.duration_ms, 3_600_000)
            parts.append(f'{request.duration_ms//60000}分' if tail else f'{hours}小时')
        if request.target:
            parts.append(f'对比 T{request.target}')
    return ' '.join(parts)


def season_choices(request, matches):
    region = REGIONS[request.region]
    subtitle = request.dates.label if request.dates else region.zone_label
    rows = []
    for season in matches:
        sid = season['seasonId']
        start, end = (datetime.fromtimestamp(season[k]/1000, region.tz).strftime('%Y/%m/%d %H:%M')
                      for k in ('startAt', 'endAt'))
        rows.append(InfoRow(f'第 {sid} 赛季', (f'{start} 至 {end}',), command=_command(request, sid)))
    return answer((InfoView(f'{region.label}激奏榜线 · 选择赛季', subtitle, rows=tuple(rows)),))


def has_ap(result):
    return any(row.ap is not None and row.state != 'conflict' for row in result.rows)


def arena_notes(result, *, table=False):
    if result.errors:
        reasons = {'rate_limited': '来源限流', 'not_found': '没有取得对应榜页',
                   'invalid_source': '数据未通过校验', 'data_unavailable': '暂时无法取数'}
        yield InfoRow('部分取数失败', tuple(
            (f'T{first}～T{first+99}' if first else '历史库') + ' · ' + reasons.get(code, '暂不可用')
            for first, code in result.errors))
    if result.archive_errors:
        reasons = {'rate_limited': '来源限流', 'invalid_source': '数据未通过校验'}
        yield InfoRow('部分取数失败', tuple(
            f'第{sid}季 Haneoka 历史{reasons.get(code, "暂不可用")}，仅展示已有榜页观测。'
            for sid, code in result.archive_errors))
    if result.archive_ranks:
        ranks = ' / '.join(f'T{p}' for p in result.archive_ranks)
        yield InfoRow('走势说明', (f'{ranks} 优先用 Haneoka 按小时或按日归档的名次记录。',))
    if result.unmatched_ranks:
        ranks = ' / '.join(f'T{p}' for p in result.unmatched_ranks)
        yield InfoRow('走势说明', (f'{ranks} 有并列或名次未知，榜单位置与名次无法对应的点已断开。',))
    if result.disputed_ranks:
        ranks = ' / '.join(f'T{p}' for p in result.disputed_ranks)
        yield InfoRow('走势说明', (f'{ranks} 同一时刻的观测有冲突，已排除冲突点。',))
    if any(p.break_before for t in result.trends for p in t.points[1:]):
        yield InfoRow('走势说明', ('缺测或相隔超过 1 小时的观测已断开。',))
    if any(row.state == 'historical' for row in result.rows) and result.view != 'race':
        message = '未取得当前榜页的档位留空。' if table else '未取得当前榜页的档位只显示历史走势。'
        yield InfoRow('走势说明', (message,))
    if result.view == 'race' and result.start_ms is None and any(t.has_history for t in result.trends):
        yield InfoRow('走势说明', ('缺少时段起点的观测，只显示已有走势。',))


def _rows(records, positions, target):
    columns = {result.band: {r.position: r for r in result.rows} for result in records}
    header = ('档位', *(BANDS[b] for b in columns))
    for position in positions:
        cells = [col.get(position) for col in columns.values()]
        values = (f'T{position}', *(str(r.ap) if r and r.ap is not None and r.state != 'conflict' else '—' for r in cells))
        content = '　'.join(f'{name} {value}' for name, value in zip(header[1:], values[1:]))
        yield InfoRow(values[0], (content,), kind='standing', position=position, table=(header, values),
                      highlight=position == target)
    missing = [BANDS[r.band] for r in records if not has_ap(r)]
    if missing:
        yield InfoRow('暂无可用观测', ('、'.join(missing),))
    notes = {}
    for result in records:
        for row in arena_notes(result, table=True):
            for message in row.body:
                notes.setdefault((row.title, message), []).append(BANDS[result.band])
    for (title, message), names in notes.items():
        label = '五团' if len(names) == len(BANDS) else '、'.join(names)
        yield InfoRow(title, (f'{label} · {message}',))


def five_bands(request, repository, season, *, now_ms):
    """Parallelize independent public page reads, then persist and evaluate one band at a time."""
    source = repository.public_queries
    sid = season['seasonId']
    bands = {league['bandId'] for league in season['leagues']}
    positions = request.positions or tuple(range(request.first, request.last+1))
    batch = getattr(source, 'board_pages', None)
    prefetched = None
    if batch is not None:
        starts = sorted({_page(p) for p in positions})
        pages = [ArenaRequest(region=request.region, mode='榜单', band=band, first=first, last=first+99)
                 for first in starts for band in BANDS if band in bands]
        prefetched = batch(pages, sid)
    results = []
    for band in BANDS:
        if band not in bands:
            results.append(ArenaResult(request.view, request.region, band, sid, 'not_found'))
            continue
        result = read_arena(source, region=request.region, band=band, season=season, view=request.view,
                            positions=() if request.view == 'overview' else positions, target=request.target,
                            store=getattr(repository, 'arena_history', None), max_gap_ms=3_600_000,
                            prefetched=prefetched, now_ms=now_ms)
        results.append(result)
    results = tuple(results)
    if not any(map(has_ap, results)):
        codes = {code for result in results for _, code in (*result.errors, *result.archive_errors)}
        if 'rate_limited' in codes:
            raise PublicQueryError('rate_limited', '激奏榜线来源限流，请稍后重试。')
        if codes-{'not_found'}:
            raise PublicQueryError('data_unavailable', '所选激奏榜暂未取得有效观测，请稍后重试。')
        raise PublicQueryError('not_found', '所选赛季和档位暂无激奏榜线观测。')
    status = 'partial' if any(not has_ap(r) or r.status not in ('success', 'no_history') for r in results) else 'success'
    return results, tuple(_rows(results, positions, request.target)), status
