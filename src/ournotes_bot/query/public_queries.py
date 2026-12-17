# L3
# Input: Explicit Arena command arguments and an injected public repository.
# Output: Complete immutable InfoAnswer views, shared by text and image replies.
# Pos: Query / deterministic public queries.
# Effects: Calls the injected source; no model, platform or rendering dependencies.
from datetime import datetime
import json
import re
import time
import unicodedata
from dataclasses import replace

from ..domain.regions import CURRENT_REGION, REGIONS, REGION_ALIASES, ranking_tokens
from ..domain.public_queries import ArenaRequest, PublicQueryError
from .contracts.info import ArenaView, InfoAnswer, InfoRow, InfoView, RankingLine, RankingPlot, StageBand, StageRound
from .info_query import answer
from .entity_lexicon import band_id
from .ranking_positions import ARENA_POSITIONS, select_positions, signed

STAGE_COMMAND = '查激奏舞台'
RANK_COMMAND = '查激奏榜线'
STAGE_HELP = '/查激奏舞台 [服] [乐队] [概览] [赛季=N]'
RANK_HELP = ('/查激奏榜线 [服] [乐队] [赛季=2、id1-3 或开季日期] [T50、单档 50、榜单、20-40 或 1 10 1000]'
             '\n省略乐队查看五团。指定乐队后可用 单档 100 历史、前十竞速 30分 或 前十竞速 12月12日 19:00-22:00 对比 T3。')
ARENA_HELP = '/查竞技场 [服] [乐队] [总览或榜单] [赛季=N] [排名=1-20]'
_REMOVED = {'规则', '排期', '日程', '乐曲', '曲池', '段位', '奖励', '段位与奖励',
            '人数', '人数明细', '段位人数', '段位人数明细'}
MAX_POSITION = 999_999_999


def localized(value):
    if isinstance(value, str):
        return value
    if isinstance(value, (tuple, list)):
        return next((value[i] for i in (3, 2, 0, 1, 4) if i < len(value) and value[i]), '')
    return ''


def stamp(value, region='jp'):
    if type(value) not in (int, float) or value <= 0:
        return '未获取'
    return datetime.fromtimestamp(value / 1000, REGIONS[region].tz).strftime('%Y-%m-%d %H:%M:%S')


def region_tokens(tokens):
    regions = [REGION_ALIASES[t.lower()] for t in tokens if t.lower() in REGION_ALIASES]
    if len(set(regions)) > 1:
        raise PublicQueryError('invalid_arguments', '请一次指定一个区服。')
    return regions[0] if regions else CURRENT_REGION.get().code, [t for t in tokens if t.lower() not in REGION_ALIASES]


def _race(tokens):
    text = ' '.join(tokens)
    target = None
    compare = re.search(r'(?<!\S)对比\s+[Tt](10|[1-9])(?!\S)', text)
    if compare:
        target = int(compare[1])
        text = text[:compare.start()] + text[compare.end():]
    duration, period = 3_600_000, ()
    explicit = re.search(r'(?<!\S)(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日\s+(\d{1,2}):(\d{2})\s*[-~–到]\s*(\d{1,2}):(\d{2})(?!\S)', text)
    relative = re.search(r'(?<!\S)([1-9][0-9]{0,5})\s*(分钟|分|小时)(?!\S)', text)
    if explicit:
        period = tuple(int(v or 0) for v in explicit.groups())
        text = text[:explicit.start()] + text[explicit.end():]
    elif relative:
        duration = int(relative[1]) * (3_600_000 if relative[2] == '小时' else 60_000)
        text = text[:relative.start()] + text[relative.end():]
    return ' '.join(text.split()), target, duration, period


def _rank_request(request, words, mode, now):
    from ..domain.query_dates import extract_dates
    from .ranking_periods import extract_period_ids

    if mode == '前十竞速':
        # Parse explicit clock intervals first. The race day belongs to the
        # measurement window, not to the season-opening filter.
        text, target, duration, period = _race(words)
        request = replace(request, view='race', target=target, duration_ms=duration, period=period)
    else:
        text = ' '.join(words)
    zone = REGIONS[request.region].tz
    today = datetime.fromtimestamp(time.time() if now is None else now, zone).date()
    try:
        text, ranges = extract_period_ids(text, arena=True)
        if any(hi > MAX_POSITION for _, hi in ranges):
            raise ValueError('赛季 ID 超出范围。')
        # Bare numbers already select ranks. Prefix a compact date with 日期=
        # when it would otherwise also be a valid six/eight-digit rank.
        reserved = tuple(int(v) for v in re.findall(r'(?<!\S)\d{6}(?:\d{2})?(?!\S)', text))
        text, dates = extract_dates(text, today, reserved_ids=reserved)
    except ValueError as exc:
        raise PublicQueryError('invalid_arguments', str(exc)) from exc
    season = ranges[0][0] if len(ranges) == 1 and ranges[0][0] == ranges[0][1] else None
    request = replace(request, season=season, season_ranges=ranges, dates=dates)
    if mode == '前十竞速':
        return request, text
    words = text.split()
    history = '历史' in words
    if history:
        if '单档' not in words or mode:
            raise PublicQueryError('invalid_arguments', RANK_HELP)
        words.remove('历史')
    try:
        choice, term = select_positions(' '.join((['榜单'] if mode else []) + words), MAX_POSITION)
    except ValueError as exc:
        raise PublicQueryError('invalid_arguments', str(exc)) from exc
    view = {'trend': 'overview', 'near': 'near', 'range': 'board', 'discrete': 'lines'}[choice.mode]
    if history:
        view = 'seasons'
    positions = choice.positions or ARENA_POSITIONS
    return replace(request, view=view, first=positions[0], last=positions[-1], target=choice.target,
                   positions=positions if view in {'overview', 'lines', 'seasons'} else ()), term


def parse_arena(query, *, command=None, now=None):
    query = unicodedata.normalize('NFKC', query).strip()
    region, tokens = region_tokens(ranking_tokens(query).split())
    stage = command == STAGE_COMMAND
    legacy = command is None
    help_text = ARENA_HELP if legacy else STAGE_HELP if stage else RANK_HELP
    if _REMOVED.intersection(tokens):
        raise PublicQueryError('invalid_arguments', '此查询已取消。\n' + STAGE_HELP + '\n' + RANK_HELP)
    modes = [t for t in tokens if t in {'概览', '总览', '榜单', '排行榜', '前十竞速'}]
    if len(modes) > 1:
        raise PublicQueryError('invalid_arguments', help_text)
    mode = next(iter(modes), '')
    live = command == RANK_COMMAND or (legacy and mode in {'榜单', '排行榜', '前十竞速'})
    if (live and mode in {'总览', '概览'}) or (stage and mode in {'榜单', '排行榜', '前十竞速'}):
        raise PublicQueryError('invalid_arguments', STAGE_HELP if live else RANK_HELP)
    season = None
    words = []
    for token in tokens:
        if token in modes or live and token == '仅数值':
            continue
        if not live and token.startswith('赛季='):
            if season is not None or not re.fullmatch(r'赛季=[1-9][0-9]{0,8}', token):
                raise PublicQueryError('invalid_arguments', help_text)
            season = int(token[3:])
        elif token.startswith('排名='):
            if not live or not re.fullmatch(r'排名=[1-9][0-9]{0,8}-[1-9][0-9]{0,8}', token):
                raise PublicQueryError('invalid_arguments', help_text)
            words.append(token[3:])
        else:
            words.append(token)
    request = ArenaRequest(region=region, season=season, mode='榜单' if live else '总览')
    if live:
        request, term = _rank_request(request, words, mode, now)
    else:
        term = ' '.join(words)
    band = band_id(term) if term else None
    if term and band is None:
        raise PublicQueryError('invalid_arguments', '无法确认乐队或参数。\n' + help_text)
    if band is None and request.view in {'seasons', 'race'}:
        raise PublicQueryError('invalid_arguments', '前十竞速和往季对比请指定一个乐队。\n' + RANK_HELP)
    return replace(request, band=band)


def rule_text(rule, song=None):
    song = song or {}
    attribute = rule.get('musicType') or song.get('musicType', 0)
    attributes = {0: '原曲属性', 1: '红', 2: '蓝', 3: '绿', 4: '黄', 5: '紫', 99: '全属性'}
    original = song.get('arenaMissions', [0, 0, 0])
    missions = rule.get('missions', [0, 0, 0])
    names = {0: '原曲任务', 1: 'COMBO', 2: 'LUCK', 3: 'JUST'}
    return attributes.get(attribute, f'属性{attribute}') + ' · ' + '/'.join(
        names.get(value or original[i], '未确认') for i, value in enumerate(missions))


def inside(row, now):
    return row['startAt'] <= now < row['endAt'] + 1000


def quality_lines(snapshot):
    region = snapshot.game_region or 'tw'
    return ('来源：' + snapshot.source + ' / ' + (snapshot.provider or '未声明'),
            '游戏区：' + (snapshot.game_region or '未声明') + '；资源区：' + (snapshot.resource_server or '未声明'),
            '来源ID：' + (snapshot.source_id or '未获取') + '；快照ID：' + (snapshot.snapshot_id or '未获取'),
            '资源版本：' + (snapshot.release or '未获取') + '；归一化：' + snapshot.normalization_version,
            '时间口径：' + snapshot.time_kind + '；' + (REGIONS[region].zone_label if snapshot.game_region else '北京时间 UTC+8'),
            '来源观测：' + stamp(snapshot.observed_ms, region),
            '来源参考时钟：' + stamp(snapshot.server_ms, region),
            '本机接收：' + stamp(snapshot.fetched_at * 1000, region),
            '新鲜度：' + {'fresh': '新鲜', 'stale': '旧快照', 'unknown': '未知'}.get(snapshot.freshness, '未知'))


def _arena_season(catalog, season_id, now):
    seasons = sorted(catalog['entries'].values(), key=lambda season: season['startAt'])
    if season_id is not None:
        return next((season for season in seasons if season['seasonId'] == season_id), None)
    return (next((season for season in seasons if inside(season, now)), None)
            or next((season for season in reversed(seasons) if season['startAt'] <= now), None)
            or (seasons[0] if seasons else None))


def _arena_stage_rows(request, league, now, mission_icons):
    name = localized(league['name'])
    rules = sorted(league['rules'], key=lambda rule: rule['startAt'])
    current = next((rule for rule in reversed(rules) if inside(rule, now)), None)
    upcoming = [rule for rule in rules if rule['startAt'] > now][:3 if request.band else 1]
    rows = []
    body = [] if current else ['当前无生效轮换']
    icons = []
    image = league.get('image', '')
    for rule in ([current] if current else []) + upcoming:
        when = f"{stamp(rule['startAt'], request.region)} 至 {stamp(rule['endAt'], request.region)}"
        label = '当前规则' if rule is current else '接下来的轮换'
        title = f'{label}：{rule_text(rule)}'
        marks = mission_icons(rule)
        if request.band:
            rows.append(InfoRow(name + ' · ' + title, (when,), image_url=image, icons=marks))
        else:
            body.extend((title, when))
            icons.extend(marks)
    if not upcoming:
        body.append('本赛季无后续轮换' if rules else '暂无轮换资料')
    if not request.band or body:
        rows.insert(0 if not current else len(rows), InfoRow(name, tuple(body), image_url=image, icons=tuple(icons)))
    def project(rule):
        return StageRound(rule['startAt'], rule['endAt'], rule['musicType'], tuple(rule['missions']))

    return rows, StageBand(league['bandId'], name, project(current) if current else None,
                           tuple(map(project, upcoming)), bool(rules))


def _race_times(request, season):
    year, month, day, h1, m1, h2, m2 = request.period
    zone = REGIONS[request.region].tz
    first, last = (datetime.fromtimestamp(season[key] / 1000, zone).year for key in ('startAt', 'endAt'))
    candidates = []
    for y in range(first, last + 1):
        if year and y != year:
            continue
        try:
            start = datetime(y, month, day, h1, m1, tzinfo=zone)
            end = datetime(y, month, day, h2, m2, tzinfo=zone)
        except ValueError:
            continue
        t0, t1 = int(start.timestamp()) * 1000, int(end.timestamp()) * 1000
        if season['startAt'] <= t0 < t1 <= season['endAt']:
            candidates.append((t0, t1))
    if len(candidates) != 1:
        raise PublicQueryError('invalid_arguments', '请在所选赛季内指定同一天的起止时间，必要时写明年份。')
    return candidates[0]


def _arena_records(request, repository, season, catalog, capture):
    from .arena_history import read_arena

    options = {}
    if request.view == 'race':
        if request.period:
            options['start_ms'], options['end_ms'] = _race_times(request, season)
            options['minute_window'] = True
        else:
            options['duration_ms'] = request.duration_ms
    elif request.view == 'seasons':
        options['seasons'] = catalog['entries'].values()
    positions = () if request.view == 'overview' else request.positions
    if request.view in {'near', 'board'}:
        positions = tuple(range(request.first, request.last + 1))
    return read_arena(repository.public_queries, region=request.region, band=request.band,
                      season=season, view=request.view, positions=positions, target=request.target,
                      store=getattr(repository, 'arena_history', None), capture=capture,
                      max_gap_ms=3_600_000, **options)


def _plots(result):
    if result.view in {'near', 'board'}:
        return
    titles = {'season': '本季全程', 'day': '昨日以来', 'race': '前十竞速', 'comparison': '开季后同期'}
    names = {row.position: row.name for row in result.rows}
    if result.view == 'race' and not result.trends:
        title = '前十竞速 · 暂无历史'
        yield InfoRow(title, plot=RankingPlot(title, result.region, (), None, None))
        return
    previous = None
    for kind, title in titles.items():
        trends = [t for t in result.trends if t.kind == kind]
        if not trends:
            continue
        elapsed = kind == 'comparison'
        curves = []
        for trend in trends:
            label = f'T{trend.position}'
            if elapsed:
                label = f'第{trend.season_id}季'
            elif kind == 'race' and names.get(trend.position):
                label += ' ' + names[trend.position]
            points = tuple((p.elapsed_ms if elapsed else p.observed_ms, p.ap, p.break_before) for p in trend.points)
            curves.append(RankingLine(label, points, kind == 'race' and trend.position == result.target))
        start = 0 if elapsed else min((t.start_ms for t in trends if t.start_ms is not None), default=None)
        end = (max((p[0] for line in curves for p in line.points), default=None) if elapsed else
               max((t.end_ms for t in trends if t.end_ms is not None), default=None))
        if kind == 'day' and previous == (start, end) and start is not None:
            continue
        previous = (start, end)
        if not any(t.has_history for t in trends):
            title += ' · 暂无历史'
        # Text replies cannot show the surviving points on a historical-only plot.
        details = ()
        if kind == 'race' and any(row.state == 'stale' for row in result.rows):
            details = tuple(f'T{t.position} · 末次观测 {stamp(t.points[-1].observed_ms, result.region)}'
                            f' · AP {t.points[-1].ap}' for t in trends if t.points)
        yield InfoRow(title, details, plot=RankingPlot(title, result.region, tuple(curves), start, end, elapsed))


def _arena_standings(request, result):
    def local(value):
        return stamp(value, request.region)

    gap = f'与 T{request.target} 差' if request.target else '与上一档差'
    standings = result.rows
    if result.view == 'seasons':
        for item in result.comparisons:
            yield InfoRow(f'第{item.season_id}季 · T{request.first}', (
                f'{local(item.start_ms)} 至 {local(item.end_ms)}',
                f'同期 {local(item.same_ms)} · AP {item.same_ap if item.same_ap is not None else "未获取"} · 与本季差 {signed(item.gap)}',
                f'末次观测 {local(item.last_ms)} · AP {item.last_ap if item.last_ap is not None else "未获取"}'))
    else:
        if result.view == 'race':
            # A stale page can carry an earlier trustworthy trend. Its last
            # point cannot stand in for the end of the requested race.
            standings = tuple(row for row in result.rows
                              if result.end_ms is not None and row.observed_ms == result.end_ms
                              and row.state in {'value', 'source_zero', 'null', 'missing'})
            if not standings:
                stamps = [p.observed_ms for t in result.trends for p in t.points]
                coverage = ()
                if stamps:
                    first, last = local(min(stamps)), local(max(stamps))
                    coverage = ('已有观测：' + (first if first == last else f'{first} 至 {last}'),)
                yield InfoRow('未取得可信的结束榜', coverage)
        for row in standings:
            position = f'T{row.position}'
            rank = str(row.rank) if row.rank is not None else '未知'
            name = row.name or '未获取'
            score = str(row.ap) if row.ap is not None else '未获取'
            diff = '同分' if row.gap == 0 else signed(row.gap)
            if result.view == 'race':
                header = ('结束名次', '昵称', '起始AP', '结束AP', '净增AP', '净增排名', gap)
                entry = {'new': ' 新进前十', 'missing_start': ' 缺起点'}.get(row.entry, '')
                values = (rank, name + entry, str(row.start_ap) if row.start_ap is not None else '',
                          score if row.state == 'value' else '未获取',
                          signed(row.net), str(row.net_rank or ''), diff)
            elif result.view in {'overview', 'lines'}:
                header = ('档位', '当前AP', '近1小时', '近24小时', '实际名次', '昵称', gap)
                values = (position, score, signed(row.delta_1h), signed(row.delta_24h), rank, name, diff)
            else:
                header = ('位置', '实际名次', '昵称', '当前AP', gap)
                values = (position, rank, name, score, diff)
            detail = ' · '.join(f'{key} {value}' for key, value in zip(header, values)
                                if key not in {'位置', '档位'} and value)
            clock = local(row.observed_ms)
            yield InfoRow(position, (detail, f'来源观测：{clock} · {row.state}'), kind='standing',
                          position=row.position, point_state=row.state, table=(header, values),
                          highlight=row.position == request.target)
    if result.errors:
        reasons = {'rate_limited': '来源限流', 'not_found': '没有取得对应榜页',
                   'invalid_source': '数据未通过校验', 'data_unavailable': '暂时无法取数'}
        yield InfoRow('部分取数失败', tuple(
            (f'T{first}～T{first+99}' if first else '历史库') + ' · ' + reasons.get(code, '暂不可用')
            for first, code in result.errors))
    if result.rows and result.view != 'seasons':
        groups = {}
        for row in result.rows:
            groups.setdefault(row.observed_ms, []).append(row.position)
        times = []
        for clock, positions in groups.items():
            label = '' if len(groups) == 1 else '/'.join(f'T{n}' for n in positions) + ' · '
            if result.view == 'race' and standings and clock == result.end_ms and result.start_ms is not None:
                times.append(f'{local(result.start_ms)} 至 {local(clock)}')
            else:
                times.append(label + local(clock))
        for state, note in (('source_zero', '来源零值，含义未确认'), ('stale', '旧快照'),
                            ('unknown_time', '观测时间未知'), ('conflict', '来源冲突'),
                            ('unknown_source', '来源未确认'), ('unknown_freshness', '新鲜度未知')):
            affected = [f'T{row.position}' for row in result.rows if row.state == state]
            if affected:
                whole_race = result.view == 'race' and len(affected) == len(result.rows)
                times.append(note if whole_race else '/'.join(affected) + ' · ' + note)
        if times:
            yield InfoRow('观测时间', tuple(times))
    if result.status == 'no_history' and not result.trends and result.view != 'race':
        yield InfoRow('暂无历史')
    yield from _plots(result)


def execute_arena(query, repository, *, now=None, command=None):
    try:
        now = time.time() if now is None else now
        request = parse_arena(query, command=command, now=now)
        source = repository.public_queries
        snapshot = source.arena(request.region)
        catalog = json.loads(snapshot.body)
        images = catalog.get('images', {})
        now *= 1000
        live = request.mode == '榜单'
        if live:
            from .arena_overview import five_bands, has_ap, season_choices, seasons_for
        if request.season_ranges or request.dates:
            matches = seasons_for(request, catalog)
            if not matches:
                raise PublicQueryError('not_found', '该服没有符合所选 ID 和开季时间的赛季。')
            if len(matches) > 1:
                return season_choices(request, matches)
            season = matches[0]
        else:
            season = _arena_season(catalog, request.season, now)
        if season is None:
            raise PublicQueryError('not_found', '该资料服没有对应赛季。')
        leagues = [league for league in season['leagues'] if request.band is None or league['bandId'] == request.band]
        if not leagues:
            raise PublicQueryError('not_found', '该赛季未收录此乐队联赛。' if request.band else '该赛季暂无联赛资料。')

        region = REGIONS[request.region]
        season_status = '进行中' if inside(season, now) else '尚未开始' if now < season['startAt'] else '已结束'
        rows = [InfoRow('赛季时间', (f"开始：{stamp(season['startAt'], request.region)}",
                                    f"结束：{stamp(season['endAt'], request.region)}", season_status))]
        status = 'success'
        bands = []
        players = {}
        records = None
        all_bands, player_frames, card_catalogs = (), (), ()
        if live and request.band is None:
            all_bands, table, status = five_bands(request, repository, season)
            records = all_bands[0]
            rows.extend(table)
            section = '五团总览' if request.view == 'overview' else '五团榜线'
        elif live:
            # Public profile URLs always come from a foreground result row.
            project = getattr(source, 'arena_players', None)
            enrich = project and request.view != 'seasons' and not request.period
            saved = None
            if enrich and hasattr(repository, 'capture_catalog'):
                saved = repository.capture_catalog().source_snapshot
                identity = (saved or {}).get('identities', {}).get(region.catalog, {})
                # The season and the main catalog refresh independently. A
                # different release cannot supply the level curve or avatar.
                if (not snapshot.release or identity.get('releaseId') != snapshot.release
                        or snapshot.source_id and identity.get('sourceId') != snapshot.source_id):
                    saved = None

            doc = (saved or {}).get('documents', {}).get(region.catalog, {})
            cards_for = getattr(source, 'ranking_cards', None)
            if cards_for and request.view != 'race' and doc.get('cards') and doc.get('support-cards'):
                from ..data import Card, SupportCard
                card_catalogs = tuple({key: cls(**item) for key, item in group.items()}
                                      for cls, group in zip((Card, SupportCard), cards_for(saved, request.region)))

            def capture(page, positions):
                players.update(project(page, positions, saved, True))

            records = _arena_records(request, repository, season, catalog, capture if enrich else None)
            players = {row.position: players[row.position] for row in records.rows
                       if row.position in players and row.state != 'conflict'
                       and (records.view != 'race' or row.observed_ms == records.end_ms)}
            status = records.status
            if status == 'no_history' and not (records.rows or records.trends):
                raise PublicQueryError(status, f'{region.label} · 第{season["seasonId"]}季 · {localized(leagues[0]["name"])} · 所选时段暂无历史。')
            if (status in {'not_found', 'data_unavailable'} and not records.trends
                    and not (records.view == 'race' and records.rows)):
                if any(code == 'rate_limited' for _, code in records.errors):
                    raise PublicQueryError('rate_limited', '激奏榜线来源限流，请稍后重试。')
                raise PublicQueryError(status, '所选激奏榜暂未取得有效观测，请稍后重试。')
            if records.view not in {'race', 'seasons'} and not has_ap(records):
                raise PublicQueryError('not_found', '所选乐队和名次暂无激奏榜线观测。')
            history = getattr(repository, 'arena_history', None)
            identities = {players[r.position].profile_id for r in records.rows
                          if r.state == 'value' and r.position in players and players[r.position].profile_id}
            if identities and history is not None:
                try:
                    player_frames = history.player_frames(request.region, request.band, season, identities)
                except PublicQueryError:
                    status = 'partial'
                    rows.append(InfoRow('玩家历史暂不可用'))
            if leagues[0].get('image'):
                rows[0] = replace(rows[0], image_url=leagues[0]['image'])
            rows.extend(_arena_standings(request, records))
            section = localized(leagues[0]['name']) + ' · ' + {
                'race': '前十竞速', 'seasons': '往季对比', 'near': f'T{request.target} 附近',
                'lines': '指定档位', 'overview': '榜线速览', 'board': '榜单'}[records.view]
        else:
            if season_status == '已结束':
                return InfoAnswer(f'{region.label}激奏舞台第 {season["seasonId"]} 赛季已结束')
            source_snapshot = repository.capture_catalog().source_snapshot

            def mission_icons(rule):
                attribute = source.arena_attribute(request.region, rule['musicType'], source_snapshot, snapshot.release)
                return (attribute,) + tuple(images.get('missions', {}).get(str(value), '') for value in rule['missions'])

            for league in leagues:
                details, band = _arena_stage_rows(request, league, now, mission_icons)
                rows.extend(details)
                bands.append(band)
            if not any(b.current or b.upcoming for b in bands):
                return InfoAnswer('暂无生效轮换' if any(b.has_rules for b in bands) else '暂无轮换资料')
            section = '概览'

        title = f"{region.label} · 激奏{'榜线' if live else '舞台'} · {localized(season['title'])}"
        subtitle = f"{section} · 赛季 ID {season['seasonId']} · {region.zone_label}"
        if request.dates:
            subtitle += ' · ' + request.dates.label
        view = InfoView(title, subtitle, rows=tuple(rows), layout='facts',
                        arena=ArenaView(request.region, season['seasonId'], season['startAt'], season['endAt'],
                                        season_status, bool(request.band), tuple(bands), records, tuple(players.items()),
                                        all_bands=all_bands, player_frames=player_frames,
                                        date_label=request.dates.label if request.dates else '',
                                        card_catalogs=card_catalogs),
                        presentation='arena', footer=(f'Haneoka {snapshot.resource} · {snapshot.release}',))
        if live:
            view = replace(view, footer=(*view.footer, '实际名次采用来源显示名次，可能并列或跳号。'))
        return answer((view,), status)
    except PublicQueryError as exc:
        return InfoAnswer(str(exc) + (f' 建议等待{exc.retry_after}秒。' if exc.retry_after else ''), exc.status)
