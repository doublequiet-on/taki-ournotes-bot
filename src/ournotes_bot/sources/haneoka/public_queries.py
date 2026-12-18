# L3
# Input: Explicit regions, immutable public requests and injected bounded HTTP.
# Output: Identity-checked immutable Arena snapshots and typed failures.
# Pos: Sources / Haneoka public query reads, independent of catalog publication.
# Effects: Anonymous HTTPS reads; bounded memory cache, no collection or credentials.
from collections import OrderedDict, deque
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import replace
from functools import partial
import json
import re
from threading import BoundedSemaphore, Event, RLock
import time
from urllib.parse import urlencode, urlsplit

from ...domain.arena_history import ARENA_HISTORY_RANKS
from ...domain.public_queries import PublicQueryError, PublicSnapshot
from ...domain.query_cancellation import thread_cancel_event
from ..errors import ChartDataError
from ..json_validation import decode_json
from .identity import release_identity, GAME_REGIONS
from .transport import ORIGIN, public_http_scope, public_response, response_failure
from .catalog_assets import asset_url
from .arena_profiles import arena_entry, arena_players
from .ranking_art import cards_for


def integer(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**53 - 1:
        raise PublicQueryError('invalid_source', '来源整数格式异常。')
    return value


def objects(value):
    if not isinstance(value, list) or len(value) > 20000 or any(not isinstance(row, dict) for row in value):
        raise PublicQueryError('invalid_source', '来源列表格式异常。')
    return value


def localized_value(value):
    if not isinstance(value, (str, list)) or (isinstance(value, list) and
            (len(value) > 10 or any(not isinstance(part, str) for part in value))):
        raise PublicQueryError('invalid_source', '来源名称格式异常。')


def timestamp(value):
    if value is not None and (type(value) not in (int, float) or not 0 <= value <= 253402300799999):
        raise PublicQueryError('invalid_source', '来源时间格式异常。')


def region_value(region):
    region = 'tw' if region == 'hk' else region
    if not isinstance(region, str) or region not in GAME_REGIONS:
        raise PublicQueryError('invalid_arguments', '不支持的游戏区。')
    return region


def observed_snapshot(snapshot, value, region, now, ttl):
    provider = value.get('provider')
    if provider is not None and (not isinstance(provider, str) or not provider or len(provider) > 64):
        raise PublicQueryError('invalid_source', '来源身份格式异常。')
    observed = value.get('observedAtMs', value.get('fetchedAtMs'))
    server = value.get('serverTimeMs')
    timestamp(observed)
    timestamp(server)
    if any(v is not None and type(v) is not int for v in (observed, server)):
        raise PublicQueryError('invalid_source', '来源观测时间必须是毫秒整数。')
    stale = value.get('stale')
    if stale is not None and type(stale) is not bool:
        raise PublicQueryError('invalid_source', '来源新鲜度格式异常。')
    sid = value.get('snapshotId')
    if sid is not None and (not isinstance(sid, str) or len(sid) > 1024):
        raise PublicQueryError('invalid_source', '快照身份格式异常。')
    age = ((server - observed) / 1000 + max(0, now - snapshot.fetched_at)
           if observed is not None and server is not None and server >= observed else None)
    freshness = 'stale' if stale is True or age is not None and age > ttl else 'fresh' if age is not None else 'unknown'
    time_kind = 'source_observed' if value.get('observedAtMs') is not None else 'source_fetched'
    if provider == 'moenotes' and value.get('observedAtMs') is None:
        time_kind = 'bridge_fetched'
        if freshness == 'fresh':
            freshness = 'unknown'
    return replace(snapshot, provider=provider, game_region=region, observed_ms=observed,
                   server_ms=server, snapshot_id=sid, freshness=freshness, age_seconds=age, time_kind=time_kind)


def rewards(value):
    for reward in objects(value):
        localized_value(reward.get('name'))
        for key in ('count', 'leagueId', 'rankId', 'from', 'to'):
            integer(reward.get(key))


def arena_document(value):
    for season in value['entries'].values():
        if not isinstance(season, dict):
            raise PublicQueryError('invalid_source', '赛季格式异常。')
        integer(season.get('seasonId'), minimum=1)
        localized_value(season.get('title'))
        start, end = integer(season.get('startAt')), integer(season.get('endAt'))
        if start >= end:
            raise PublicQueryError('invalid_source', '赛季时间异常。')
        timestamp(start)
        timestamp(end)
        for key in ('dailyRewards', 'seasonRewards', 'rankingRewards'):
            rewards(season.get(key, []))
        for league in objects(season.get('leagues')):
            integer(league.get('bandId'), minimum=1)
            integer(league.get('id'), minimum=1)
            localized_value(league.get('name'))
            rewards(league.get('promotionRewards', []))
            for rule in objects(league.get('rules')):
                if integer(rule.get('startAt')) >= integer(rule.get('endAt')):
                    raise PublicQueryError('invalid_source', '轮换时间异常。')
                if not isinstance(rule.get('missions'), list) or len(rule['missions']) != 3:
                    raise PublicQueryError('invalid_source', '轮换任务格式异常。')
                for mission in rule['missions']:
                    integer(mission)
                integer(rule.get('musicType'))
                timestamp(rule['startAt'])
                timestamp(rule['endAt'])
            for song in objects(league.get('songs')):
                integer(song.get('musicId'), minimum=1)
                localized_value(song.get('musicTitle'))
                integer(song.get('musicType'))
                if not isinstance(song.get('arenaMissions'), list) or len(song['arenaMissions']) != 3:
                    raise PublicQueryError('invalid_source', '歌曲激奏任务格式异常。')
                for mission in song['arenaMissions']:
                    integer(mission)
                integer(song.get('arenaPublishedAt'))
                timestamp(song['arenaPublishedAt'])
            for rank in objects(league.get('ranks')):
                localized_value(rank.get('name'))
                for key in ('id', 'points', 'resetPoints', 'startAt'):
                    integer(rank.get(key))


_CONCURRENCY = 3
_TIMEOUT = 25


def _remaining(deadline):
    stopped = thread_cancel_event.get()
    if stopped is not None and stopped.is_set():
        raise PublicQueryError('data_unavailable', '本次查询已取消。')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise PublicQueryError('data_unavailable', '读取榜单超时，请稍后重试。')
    return remaining


class PublicQueries:
    def __init__(self, *, fetch=None, clock=time.time):
        self.fetch, self.clock = fetch if fetch is not None else partial(public_response, header_retry=False, error_body=True), clock
        self.cache, self.lock = OrderedDict(), RLock()
        self.cooldowns = OrderedDict()
        self.pending = {}
        self.network = BoundedSemaphore(_CONCURRENCY)

    def read(self, path, *, ttl=60, project=None, deadline=None, limited=None):
        deadline = time.monotonic()+_TIMEOUT if deadline is None else deadline
        _remaining(deadline)
        with self.lock:
            cached = self.cache.get(path)
            if cached is not None and 0 <= self.clock() - cached.fetched_at < ttl:
                self.cache.move_to_end(path)
            else:
                cached = None
                failure = self.cooldowns.get(path)
                if failure and failure[0] > self.clock():
                    raise PublicQueryError(failure[1], failure[2], max(1, int(failure[0] - self.clock())))
                owner = path not in self.pending
                future = self.pending.setdefault(path, Future())
        if cached is None:
            if owner:
                try:
                    while not self.network.acquire(timeout=min(.1, _remaining(deadline))):
                        pass
                    try:
                        if limited is not None and limited.is_set():
                            raise PublicQueryError('rate_limited', '来源限流，请稍后重新查询。')
                        cached, result = self._fetch_checked(path, project, deadline)
                    finally:
                        self.network.release()
                except BaseException as exc:
                    # Unblock all callers on the same transfer, including cancellation.
                    future.set_exception(exc)
                    raise
                else:
                    future.set_result(cached)
                    return result
                finally:
                    with self.lock:
                        del self.pending[path]
            while not future.done():
                wait((future,), timeout=min(.1, _remaining(deadline)))
            cached = future.result()
        # Only raw, validated bytes are shared. Each caller recomputes its own
        # age, game region and presentation, even on simultaneous intl reads.
        return project(cached, decode_json(cached.body)) if project is not None else cached

    def _fetch_checked(self, path, project, deadline):
        try:
            status, body, headers = self.fetch(ORIGIN + path, 4_000_000, _remaining(deadline))
        except (ChartDataError, OSError) as exc:
            raise PublicQueryError('data_unavailable', '公开资料读取失败，请稍后重试。') from exc
        if status != 200:
            code, retry = response_failure(status, body, headers)
            message = {'pending': '统计尚未就绪，请稍后重新查询。',
                       'not_found': '该服没有找到对应的公开资料。',
                       'rate_limited': '来源限流，请稍后重新查询。'}.get(code, '来源暂不可用，请稍后重试。')
            if retry is not None and code in ('pending', 'rate_limited'):
                with self.lock:
                    self.cooldowns[path] = (self.clock() + retry, code, message)
                    self.cooldowns.move_to_end(path)
                    while len(self.cooldowns) > 128:
                        self.cooldowns.popitem(last=False)
            raise PublicQueryError(code, message, retry)
        try:
            value = decode_json(body)
            if not isinstance(value, dict):
                raise ValueError('Expected object')
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise PublicQueryError('invalid_source', '来源资料格式异常。') from exc
        snapshot = PublicSnapshot(body, self.clock(), path)
        # Validate the resource before replacing the last successful snapshot.
        result = project(snapshot, value) if project is not None else snapshot
        with self.lock:
            self.cache[path] = snapshot
            self.cooldowns.pop(path, None)
            self.cache.move_to_end(path)
            while len(self.cache) > 128 or sum(len(s.body) for s in self.cache.values()) > 16_000_000:
                self.cache.popitem(last=False)
        return snapshot, result

    def arena(self, region, *, deadline=None):
        region = region_value(region)
        server = 'jp' if region == 'jp' else 'intl'
        try:
            identity = self.read(f'/api/v1/servers/{server}/release?projection=identity',
                                 project=lambda snapshot, value: release_identity(value, server), deadline=deadline)
        except ChartDataError as exc:
            raise PublicQueryError('invalid_source', '竞技场资料版本身份异常。') from exc
        path = f'/api/v1/servers/{server}/arena?' + urlencode({'release': identity['releaseId'], 'projection': 3})
        return self.read(path, ttl=1800, deadline=deadline,
                         project=partial(self._arena_view, identity=identity, server=server, region=region))

    @staticmethod
    def _arena_view(snapshot, value, *, identity, server, region):
        if value.get('schema') != 'haneoka-arena-v1' or value.get('identity') != {
                key: identity[key] for key in ('server', 'releaseId', 'sourceId')}:
            raise PublicQueryError('invalid_source', '竞技场资料版本不一致。')
        if not isinstance(value.get('entries'), dict):
            raise PublicQueryError('invalid_source', '竞技场目录不完整。')
        arena_document(value)
        def artwork(path):
            try:
                return asset_url(urlsplit(path).path, identity['releaseId']) if isinstance(path,str) else ''
            except ValueError:
                return ''
        images=value.get('images',{})
        value['images']={group:{key:artwork(path) for key,path in rows.items()}
                         for group,rows in images.items() if group in {'ranks','missions'} and isinstance(rows,dict)} if isinstance(images,dict) else {}
        for season in value['entries'].values():
            for key in ('dailyRewards','seasonRewards','rankingRewards'):
                for reward in season.get(key,[]):reward['image']=artwork(reward.get('image'))
            for league in season['leagues']:
                for reward in league.get('promotionRewards',[]):reward['image']=artwork(reward.get('image'))
                for row, field in [(league, 'image'), *((s, 'jacketThumbUrl') for s in league['songs'])]:
                    path = row.get(field, '')
                    try:
                        row[field] = asset_url(urlsplit(path).path, identity['releaseId']) if isinstance(path, str) else ''
                    except ValueError:
                        row[field] = ''
        return PublicSnapshot(json.dumps(value, ensure_ascii=False).encode(), snapshot.fetched_at, server, identity['releaseId'],
                              provider='haneoka', game_region=region, resource_server=server,
                              source_id=identity['sourceId'], freshness='fresh')

    ranking_cards = staticmethod(cards_for)
    arena_players = staticmethod(arena_players)
    arena_entry = staticmethod(arena_entry)

    def arena_player(self, region, band, season, profile, *, deadline=None):
        """Public exact-ID endpoint only. A miss is not proof for any earlier snapshot."""
        region = region_value(region)
        band, season = integer(band, minimum=1), integer(season, minimum=1)
        if not isinstance(profile, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', profile):
            raise PublicQueryError('invalid_arguments', '玩家 ID 格式无效。')
        path = (f'/api/v1/game/records/{region}/arena/seasons/{season}/leagues/{band}/search?'
                + urlencode({'profileId': profile}))

        def project(snapshot, value):
            if (value.get('region') != region or str(value.get('seasonId')) != str(season)
                    or str(value.get('bandId')) != str(band) or value.get('profileId') != profile
                    or 'row' not in value):
                raise PublicQueryError('invalid_source', '激奏榜玩家身份不一致。')
            stamp = integer(value.get('observedAtMs'), minimum=1)
            timestamp(stamp)
            limit = integer(value.get('searchedTo'))
            row = value['row']
            if row is None:
                return None
            if (not isinstance(row, dict) or row.get('profileId') != profile
                    or integer(row.get('rank'), minimum=1) > limit or not isinstance(row.get('name'), str)):
                raise PublicQueryError('invalid_source', '激奏榜玩家记录无效。')
            integer(row.get('point'))
            return stamp, row

        return self.read(path, project=project, deadline=deadline)

    def arena_timeline(self, region, season, band):
        """Read the four historical rank series, never the single standings snapshot."""
        region = region_value(region)
        if any(type(v) is not int or v < 1 for v in (season, band)):
            raise PublicQueryError('invalid_arguments', '激奏赛季或乐队无效。')
        path = f'/api/v1/game/records/{region}/arena/seasons/{season}/leagues/{band}/timeline'

        def project(snapshot, value):
            for key, expected in (('region', region), ('seasonId', season), ('bandId', band)):
                if key in value and str(value[key]) != str(expected):
                    raise PublicQueryError('invalid_source', '激奏历史榜线身份不一致。')
            series = {rank: {} for rank in ARENA_HISTORY_RANKS}
            ranks = ARENA_HISTORY_RANKS
            if 'cutoffRanks' in value:
                declared = value['cutoffRanks']
                if (not isinstance(declared, list)
                        or any(type(rank) is not int or rank < 1 for rank in declared)
                        or len(set(declared)) != len(declared)
                        or not series.keys() <= set(declared)):
                    raise PublicQueryError('invalid_source', '激奏历史榜线档位声明无效。')
                ranks = tuple(declared)
            previous = 0
            for item in objects(value.get('cutoffs')):
                at = integer(item.get('atMs'), minimum=1)
                timestamp(at)
                scores = item.get('scores')
                if at <= previous or not isinstance(scores, list) or len(scores) not in (len(series), len(ranks)):
                    raise PublicQueryError('invalid_source', '激奏历史榜线顺序或档位异常。')
                previous = at
                # Older compact rows keep their fixed four-column order even in a mixed response.
                row_ranks = ranks if len(scores) == len(ranks) else ARENA_HISTORY_RANKS
                for rank, score in zip(row_ranks, scores):
                    if score is not None:
                        if not isinstance(score, str) or not re.fullmatch(r'0|[1-9][0-9]{0,15}', score):
                            raise PublicQueryError('invalid_source', '激奏历史 AP 格式异常。')
                        score = integer(int(score)) or None
                    if rank in series:
                        series[rank][at] = score
            return series

        # Optional history must not consume a full board timeout for every season.
        return self.read(path, ttl=180, project=project, deadline=time.monotonic() + 5)

    def board(self, request, season, thresholds=(), *, deadline=None, limited=None):
        request = replace(request, region=region_value(request.region))
        if (type(request.first) is not int or type(request.last) is not int or request.first < 1
                or not request.first <= request.last < request.first + 100):
            raise PublicQueryError('invalid_arguments', '排名位置窗口必须为连续最多100行。')
        population = request.mode == '人数'
        if population and not thresholds:
            raise PublicQueryError('data_unavailable', '该联赛暂无段位门槛资料，无法查询段位人数。')
        operation = 'population' if population else 'ranking'
        # The upstream fills a 100-row window starting at the requested position.
        # Align a request contained in one page so it doesn't need the following page.
        page_first = (request.first - 1) // 100 * 100 + 1
        source_first = page_first if request.last < page_first + 100 else request.first
        query = {'thresholds': ','.join(map(str, thresholds))} if population else {'start': source_first}
        path = (f'/api/v1/game/records/{request.region}/arena/seasons/{season}/leagues/{request.band}/'
                + operation + '?' + urlencode(query))
        project = partial(self._board_view, request=request, season=season, thresholds=thresholds, source_first=source_first)
        return self.read(path, ttl=1800 if population else 60, project=project, deadline=deadline, limited=limited)

    def board_pages(self, requests, season, *, deadline=None):
        """Read all selected Arena pages within one HTTP budget. Keep partial results."""
        limit = time.monotonic() + _TIMEOUT
        deadline = min(deadline, limit) if deadline is not None else limit
        limited = Event()
        queue = deque(requests)

        def worker():
            pages = {}
            # Keep one anonymous connection per worker for the whole batch.
            # After a 429 remaining jobs may still use valid cached pages.
            with public_http_scope():
                while True:
                    try:
                        request = queue.popleft()
                    except IndexError:
                        return pages
                    key = (request.band, request.first)
                    try:
                        pages[key] = self.board(request, season, deadline=deadline, limited=limited)
                    except PublicQueryError as exc:
                        if exc.status == 'rate_limited':
                            limited.set()
                        pages[key] = exc

        with ThreadPoolExecutor(max_workers=_CONCURRENCY, thread_name_prefix='arena-page') as pool:
            jobs = [pool.submit(copy_context().run, worker) for _ in range(min(len(queue), _CONCURRENCY))]
            return {key: value for job in jobs for key, value in job.result().items()}

    def _board_view(self, snapshot, value, *, request, season, thresholds, source_first):
        population = request.mode == '人数'
        if (value.get('region') != request.region or str(value.get('seasonId')) != str(season)
                or str(value.get('bandId')) != str(request.band)):
            raise PublicQueryError('invalid_source', '竞技场榜单身份不一致。')
        timestamp(value.get('observedAtMs'))
        if value.get('provider') is not None and not isinstance(value['provider'], str):
            raise PublicQueryError('invalid_source', '榜单来源格式异常。')
        if population:
            if value.get('maxRank') is not None:
                integer(value['maxRank'])
            tiers = objects(value.get('tiers'))
            if tuple(integer(row.get('threshold')) for row in tiers) != thresholds:
                raise PublicQueryError('invalid_source', '段位门槛与请求不一致。')
            for row in tiers:
                integer(row.get('count'))
        else:
            rows = objects(value.get('rows'))
            source_last = source_first + 99
            if len(rows) > 100 or value.get('start', source_first) != source_first or value.get('end', source_last) != source_last:
                raise PublicQueryError('invalid_source', '排名位置窗口异常。')
            previous = 0
            for position, row in enumerate(rows, source_first):
                rank = row.get('rank')
                if rank is not None:
                    integer(rank, minimum=1)
                    if not previous <= rank <= position:
                        raise PublicQueryError('invalid_source', '显示名次顺序异常。')
                    previous = rank
                point = row.get('point')
                if point is not None:
                    integer(point)
                if not isinstance(row.get('name'), str):
                    raise PublicQueryError('invalid_source', '排名窗口异常。')
                if row.get('profileId') is not None and not isinstance(row['profileId'], str):
                    raise PublicQueryError('invalid_source', '公开玩家ID格式异常。')
                row.update(position=position, rawRank=None,
                           pointState='source_zero' if point == 0 else 'value' if point is not None else 'null' if 'point' in row else 'missing')
            snapshot = replace(snapshot, body=json.dumps(value, ensure_ascii=False).encode())
        return observed_snapshot(snapshot, value, request.region, self.clock(), 1800 if population else 1200)

    def arena_attribute(self, region, value, snapshot, release):
        server='jp' if region=='jp' else 'intl'
        if not snapshot or snapshot.get('identities',{}).get(server,{}).get('releaseId')!=release:
            return ''
        path=snapshot.get('documents',{}).get(server,{}).get('ui-marks',{}).get(f'sp_icon_live_music_type_{value}.png')
        if not isinstance(path,str) or not path.startswith('runtime/'):
            return ''
        try:
            return asset_url(f'/runtime/{server}/'+path.removeprefix('runtime/'),release)
        except ValueError:
            return ''
