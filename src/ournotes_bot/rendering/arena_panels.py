# L3
# Input: Captured Arena standings, positional AP series and season comparisons.
# Output: Shared five-band, race and elapsed-season tables for HTML and Pillow.
# Pos: Rendering / Arena panels.
# Effects: None.
"""Measure only observations from the requested band, position and season."""
from collections import Counter
from datetime import datetime, timedelta
from math import ceil

from ..domain.ranking_changes import DAY, HOUR, hourly_gains
from ..domain.regions import REGIONS
from .night_board import INK, MUTED, number, stamp
from .ranking_html_assets import region_hours

BAND_COLORS = ('#5ac7f3', '#ff83ab', '#fea090', '#bba8ff', '#6ee5af')
SEASON_COLORS = ('#6bd7ff', '#cbaaff', '#93eed2', '#ffa7c3', '#f7d385', '#89abff', '#ffad95')
RISE, FALL = '#80e6d4', '#ff98ad'
WIDTH = 1680


def _span(stamps, region, *, seconds=False):
    if not stamps:
        return ''
    fmt = '%H:%M:%S' if seconds else '%H:%M'
    first, last = (stamp(t, region, '%m/%d ' + fmt) for t in (min(stamps), max(stamps)))
    if first == last:
        return first
    return first + '–' + (last[6:] if first[:5] == last[:5] else last)


def _delta(value):
    if value is None:
        return ''
    return ('+' if value > 0 else '−' if value < 0 else '') + number(abs(value))


def _cell(text, color=INK):
    return {'text': text, 'color': color}


def _change(value):
    return _cell(_delta(value), RISE if value and value > 0 else FALL if value else MUTED)


def _position_change(row, trend, end, region):
    # The table compares the same position, irrespective of who occupied it.
    if trend and (not trend.points or trend.points[-1].observed_ms != row.observed_ms):
        return None, ()
    now = min(row.observed_ms, end) if end else row.observed_ms
    zone = REGIONS[region].tz
    yesterday = datetime.fromtimestamp(now / 1000, zone).date() - timedelta(days=1)
    points = [(p.observed_ms, p.ap) for p in trend.points if p.observed_ms < now] if trend else []
    prior = next(((t, v) for t, v in reversed(points)
                  if datetime.fromtimestamp(t / 1000, zone).date() == yesterday), None)
    bars = hourly_gains(points, now, row.ap)
    return prior, bars


def _ap(row, trend, end, region):
    if row is not None and row.state == 'conflict':
        return dict(_cell('—', MUTED), change=_cell('来源冲突', MUTED)), None
    if row is None or row.ap is None:
        return _cell('—', MUTED), None
    if row.state != 'value' or row.observed_ms is None:
        label = {'stale': '旧快照', 'source_zero': '来源零值'}.get(row.state, '未确认')
        return dict(_cell(number(row.ap), MUTED), change=_cell(label, MUTED)), None
    prior, bars = _position_change(row, trend, end, region)
    return dict(_cell(number(row.ap)), change=_change(row.ap - prior[1]) if prior else None,
                bars=bars), prior[0] if prior else None


def _meter(value, axis, scale):
    if value is None:
        return None
    if value == 0:
        return axis - 2, 4, '#646c90'
    height = max(8, round(abs(value) * scale))
    return (axis, height, FALL) if value < 0 else (axis - height, height, None)


def _five(sheet):
    boards = sheet.all_bands
    observed, prior, rows = [], [], []
    cells = {(b.band, r.position): r for b in boards for r in b.rows}
    trends = {(b.band, t.position): t for b in boards for t in b.trends if t.kind == 'day'}
    positions = dict.fromkeys(r.position for b in boards for r in b.rows)
    for position in positions:
        values = []
        for band in range(1, 6):
            row = cells.get((band, position))
            value, old = _ap(row, trends.get((band, position)), sheet.end, sheet.region)
            values.append(value)
            if row and row.ap is not None and row.state != 'conflict' and row.observed_ms is not None:
                observed.append(row.observed_ms)
            if old is not None:
                prior.append(old)
        # One linear scale per position. Leave unobserved buckets empty,
        # including where there is only one observation within a gap.
        gains = [v for cell in values for v in cell.get('bars', ()) if v is not None]
        if gains:
            hi, lo = max(0, max(gains)), min(0, min(gains))
            scale = 42 / max(hi - lo, 1)
            axis = round(8 + hi * scale) if hi or lo else 50
            for cell in values:
                if 'bars' in cell:
                    cell['meter'] = [_meter(v, axis, scale) for v in cell['bars']]
        for cell in values:
            cell.pop('bars', None)
        change = any(c.get('change') for c in values)
        rows.append(dict(position=position, cells=values, change=change, meter=bool(gains),
                         height=108 + 48 * change + 57 * bool(gains)))
    times = [('赛季截止', stamp(sheet.end, sheet.region))]
    if prior:
        times.append(('AP 对比', _span(prior, sheet.region)))
    if observed:
        times.append(('观测' if prior else '观测 AP', _span(observed, sheet.region)))
    target = next((b.target for b in boards if b.target is not None), None)
    return dict(panel='five', title='激奏榜线', times=times, rows=rows, target=target,
                colors=BAND_COLORS)


def _race_samples(result):
    values = {t.position: {p.observed_ms: p.ap for p in t.points} for t in result.trends if t.kind == 'race'}
    stamps = sorted({t for points in values.values() for t in points})
    shown = stamps if len(stamps) <= 3 else [stamps[0], stamps[len(stamps) // 2], stamps[-1]]
    return values, shown


def _race_history(sheet):
    result = sheet.standings
    values, shown = _race_samples(result)
    if not shown:
        return None
    names = any(r.name for r in result.rows)
    columns = [('末次位置', 190)]
    if names:
        columns.append(('玩家', 450))
    day = stamp(shown[0], sheet.region, '%m/%d')
    fmt = '%H:%M:%S' if stamp(shown[-1], sheet.region, '%m/%d') == day else '%m/%d %H:%M:%S'
    columns.extend((stamp(t, sheet.region, fmt), 350) for t in shown)
    rows = []
    for row in result.rows:
        cells = [_cell(f'T{row.position}')]
        if names:
            cells.append(_cell(row.name or '—'))
        scores = values.get(row.position, {})
        cells.extend(_cell(number(scores.get(t), '—')) for t in shown)
        rows.append(dict(position=row.position, rank=None, cells=cells, new=False, player=names))
    times = [('已有 AP 观测', _span(shown, sheet.region, seconds=True)), ('', '缺少结束榜')]
    return dict(panel='race', title='前十竞速', times=times, rows=rows, columns=columns, rowHeight=129)


def _race(sheet):
    result = sheet.standings
    people = [row for row in result.rows if result.end_ms is not None
              and row.observed_ms == result.end_ms and row.state in ('value', 'source_zero', 'null', 'missing')]
    if not people:
        return _race_history(sheet)
    ranks = Counter(r.net_rank for r in people if r.net_rank is not None)
    gains = [r.net for r in people if r.net is not None]
    timed = result.start_ms is not None
    profiles = dict(sheet.players)
    names = any(r.name or r.entry == 'new' or r.position in profiles for r in people)
    columns = [('名次', 125)]
    if names:
        columns.append(('玩家', 480))
    earlier = []
    if timed:
        columns.append(('起始 AP', 205))
    elif any(t.has_history for t in result.trends):
        scores, samples = _race_samples(result)
        earlier = [t for t in samples if t < result.end_ms][:2]
        columns.extend((stamp(t, sheet.region, '%m/%d %H:%M:%S'), 316) for t in earlier)
    columns.append(('当前 AP', 220))
    if timed:
        columns.extend((('净增', 187), ('净增排名', 199)))
    columns.append((f'距 T{result.target}' if result.target else '距上一名', 224))
    rows = []
    for r in people:
        values = [_cell(f'T{r.position}')]
        if names:
            values.append(_cell(r.name or ('新进前十' if r.entry == 'new' else '—')))
        if timed:
            values.append(_cell(number(r.start_ap, '缺起点'), MUTED))
        elif earlier:
            values.extend(_cell(number(scores[r.position].get(t), '—'), MUTED) for t in earlier)
        values.append(_cell(number(r.ap, '—') if r.state == 'value' else '—'))
        if timed:
            tied = ranks[r.net_rank] > 1
            label = ('并列 ' if tied else '') + number(r.net_rank)
            values.extend((_change(r.net), _cell(label, RISE if r.net_rank == 1 else INK)))
        values.append(_change(None if r.position == result.target else r.gap))
        rows.append(dict(position=r.position, rank=r.rank, cells=values,
                         new=r.entry == 'new' and bool(r.name), player=names))
    if timed:
        times = [('竞速时段', _span((result.start_ms, result.end_ms), sheet.region, seconds=True))]
    else:
        status = '缺少起点' if earlier else '暂无历史'
        times = [('观测', stamp(result.end_ms, sheet.region, '%m/%d %H:%M:%S')), ('', status)]
    if gains:
        times.append(('净增最高', _delta(max(gains)) + ' AP'))
    return dict(panel='race', title='前十竞速', times=times, target=result.target,
                rows=rows, columns=columns, rowHeight=129)


def _duration(elapsed):
    days, tail = divmod(elapsed, DAY)
    hours, tail = divmod(tail, HOUR)
    minutes = tail // 60000
    return ' '.join(f'{v} {label}' for v, label in ((days, '天'), (hours, '小时'), (minutes, '分')) if v) or '不足 1 分'


def _axis_step(rough):
    unit = 10 ** (len(str(max(1, int(rough)))) - 1)
    return next(unit * n for n in (1, 2, 4, 5, 8, 10) if unit * n >= rough)


def _segments(points):
    cuts = [0, *(i for i, point in enumerate(points) if i and point.break_before), len(points)]
    return list(zip(cuts, cuts[1:]))


def _season_plot(result, colors):
    series = [t for t in result.trends if t.kind == 'comparison' and t.points and t.season_id in colors]
    if not series:
        return None
    high, low = max(p.ap for t in series for p in t.points), min(p.ap for t in series for p in t.points)
    tick = _axis_step((high - low) / 4)
    top = ceil(high / tick) * tick
    base = low // tick * tick
    if top == base:
        base = max(0, base - tick)
        top += tick
    days = max(1, ceil(max(s.end_ms - s.start_ms for s in result.comparisons) / DAY))
    step = _axis_step(days / 8)
    stop = ceil(days / step) * step

    def x(elapsed):
        return round(188 + elapsed * 1372 / (stop * DAY))

    def y(ap):
        return round(122 + (top - ap) * 365 / (top - base))

    lines = []
    for trend in series:
        points = [(x(p.elapsed_ms), y(p.ap)) for p in trend.points]
        lines.append(dict(name=f'第 {trend.season_id} 赛季', color=colors[trend.season_id],
                          points=points, segments=_segments(trend.points)))
    return dict(x=[(x(day * DAY), f'{day} 天') for day in range(0, stop + 1, step)],
                y=[(y(v), number(v)) for v in range(base, top + 1, tick)], lines=lines)


def _seasons(sheet):
    result = sheet.standings
    if not result.comparisons or not result.rows:
        return None
    current = result.comparisons[0]
    times = []
    if current.same_ms is not None:
        times = [('开季后', _duration(current.same_ms - current.start_ms)),
                 ('观测', stamp(current.same_ms, sheet.region))]
    has_gap = any(s.gap is not None for s in result.comparisons)
    columns = [('赛季', 260), ('起止日期', 480), ('同期 AP', 305)]
    if has_gap:
        columns.append(('与本季差', 285))
    columns.append(('末次 AP', 310))
    colors = {s.season_id: SEASON_COLORS[i % len(SEASON_COLORS)] for i, s in enumerate(result.comparisons)}
    rows = []
    for s in result.comparisons:
        dates = '–'.join(stamp(t, sheet.region, '%m/%d') for t in (s.start_ms, s.end_ms))
        cells = [_cell(f'第 {s.season_id} 季', colors[s.season_id]), _cell(dates),
                 _cell(number(s.same_ap, '缺测'), INK if s.same_ap is not None else MUTED)]
        if has_gap:
            cells.append(_change(s.gap))
        cells.append(_cell('' if s is current else number(s.last_ap, '缺测')))
        rows.append(dict(cells=cells))
    return dict(panel='seasons', title=f'T{result.rows[0].position} 往季对比', times=times,
                columns=columns, rows=rows, rowHeight=102, plot=_season_plot(result, colors))


def arena_panel(sheet):
    result = sheet.standings
    if getattr(sheet, 'all_bands', ()):
        panel = _five(sheet)
    elif result.view == 'race':
        panel = _race(sheet)
    elif result.view == 'seasons':
        panel = _seasons(sheet)
    else:
        return None
    if panel is None:
        return None
    region = REGIONS[sheet.region]
    panel.update(region=region.label, zone='UTC' + format(region_hours(region), '+d'),
                 season=sheet.season, band=None if panel['panel'] == 'five' else result.band,
                 logoPrefix='assets/' + ('' if region.catalog == 'jp' else 'intl-') + 'logo-')
    if 'columns' in panel:
        total = sum(width for _, width in panel['columns'])
        panel['columns'] = [(key, round(width * (WIDTH - 40) / total)) for key, width in panel['columns']]
        label, _ = panel['columns'][-1]
        panel['columns'][-1] = label, WIDTH - 40 - sum(n for _, n in panel['columns'][:-1])
    return panel


def _single_plots(result, region):
    out = []
    for trend in result.trends:
        if trend.kind not in ('season', 'day') or not trend.points:
            continue
        day = trend.kind == 'day'
        points = [(p.observed_ms, p.ap) for p in trend.points]
        if out and points == out[0]['points']:
            continue
        first, last = points[0][0], points[-1][0]
        extent = _span((first, last), region) if day else '–'.join(dict.fromkeys(
            stamp(t, region, '%m/%d') for t in (first, last)))
        out.append(dict(title='昨日以来 AP' if day else '本季 AP', range=f'{len(points)} 个观测点　{extent}',
                        color=RISE if day else '#80caff', points=points, segments=_segments(trend.points)))
    return out


def solo_summary(sheet):
    """Changes in a fixed AP cutoff are distinct from the history of its current owner."""
    result, region = sheet.standings, sheet.region
    singles = result.view == 'lines' and len(result.rows) == 1
    compare = result.view == 'overview' or singles
    trends = {t.position: t for t in result.trends if t.kind == 'day'}
    observed, comparisons, rows = [], [], {}
    for row in result.rows:
        if row.observed_ms and row.ap is not None and row.state != 'conflict':
            observed.append(row.observed_ms)
        prior, bars = None, ()
        if row.state == 'value' and row.observed_ms and row.ap is not None:
            prior, bars = _position_change(row, trends.get(row.position), sheet.end, region)
        if prior:
            comparisons.append(prior[0])
        gap = (row.ap - prior[1] if prior else None) if compare else row.gap
        rows[row.position] = (gap, bars or (None,) * 12)
    labels = []
    if compare:
        title = f'T{result.rows[0].position} 榜线' if singles else '激奏榜线'
        labels.append(('赛季截止', stamp(sheet.end, region)))
        if comparisons:
            labels.append(('AP 对比' if singles else '档位 AP 对比', _span(comparisons, region)))
    else:
        if result.view == 'near':
            title, base = f'T{result.target} 附近', f'T{result.target}'
        elif result.view == 'board':
            title, base = f'T{result.rows[0].position}–T{result.rows[-1].position}', '上一名'
        else:
            title, base = '指定名次', '上一档'
        if observed and any(v is not None for _, bars in rows.values() for v in bars):
            labels.append(('每小时涨跌', stamp(max(observed), region, '%m/%d')))
        labels.append(('分差基准', base))
    if observed:
        labels.append(('观测', _span(observed, region)))
    return dict(title=title, labels=labels, plots=_single_plots(result, region) if singles else [],
                color=BAND_COLORS[result.band - 1]), rows
