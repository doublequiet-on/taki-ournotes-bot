# L3
# Input: direct/NL query text and the server-scoped EventCutoffRepository.
# Output: Captured single-song boards and explicit per-event total-ranking availability.
# Pos: Query / Deterministic challenge-song cutoffs; see L2-2.md.
# Effects: explicit activities read local history and optional public total-score archives; no model/QQ.
from __future__ import annotations

import re
import json
import unicodedata
from contextlib import nullcontext
from datetime import datetime
from dataclasses import dataclass, replace
from ..data import regional_catalog

from ..sources.moenotes_events import (BoardSnapshot, EventSnapshot, EventSong, SERVERS, SourceError,
                                      display_time, zone_label, event_ranking_format)
from ..domain.regions import CURRENT_REGION, REGIONS, REGION_ALIASES as RANK_SERVERS, ranking_tokens
from .ranking_positions import KEY_POSITIONS as NODES, nearby_window, select_positions, difference, signed
from ..sources.cutoff_history import ARCHIVE_IDENTITY_CONFLICT, ARCHIVE_WINDOW_UNKNOWN, HistoryView
from ..domain.query_cancellation import thread_cancel_event
from ..domain.total_rankings import (ARCHIVE_UNVERIFIED_WINDOW, TotalHistorySelection, TotalRankingSnapshot,
                                     archive_join_issue, matches_public_archive)
from .contracts.info import InfoAnswer, RankingLine, RankingPlot
from .ranking_periods import SONG_SCOPES, extract_period_ids, period_matches
from ..domain.query_dates import DateFilter, extract_dates
from ..domain.ranking_changes import BoardChanges, board_changes
from ..domain.player_watch import project

HELP = ('/查榜线 [区服] [id7、第7期或日期] [总榜或单曲] [T10、1-20 或 1 3 10]。'
        '不写排名看六档，单个排名显示前后各十位，最多自选六档。id7 只看该期已保存的观测。')
FORBIDDEN = re.compile(r"预测|預測|推荐|推薦|配队|配隊|编成|攻略|代练|代肝|账号|帐号|賬號|最强|怎么打|如何打|抽卡建议")
SONG_HELP = '榜线按活动查询。单曲榜会一起展示本期全部课题曲，请去掉歌名或曲 ID。'
MARKER = re.compile(r"榜线|榜線|档线|檔線|歌曲榜|(?:总榜|總榜|综合榜|綜合榜).*多少|(?:前\s*[+-]?\d+(?:\.\d+)?|[+-]?\d+(?:\.\d+)?\s*线).*?(?:多少|分)|T\d+.*多少", re.I)
_LOCKED_EVENT = re.compile(r'锁定活动([+-]?\d+(?:\.\d+)?)')
_TOKEN = re.compile(r'(?:(活动ID|活动名称|活动|活动名稱|活動ID|活動名稱|活動|歌名|歌曲ID|曲ID)\s*=\s*'
                    r'("(?:\\.|[^"\\])*"|[^\s]+))|\S+', re.I)
_UNKNOWN_CODES = {'cn', 'us', 'eu', 'gb', 'sg'}


@dataclass(frozen=True, init=False)
class CutoffRequest:
    server: str = "jp"
    ranks: tuple[int, ...] = ()
    error: str = ""
    code: str = "invalid_arguments"
    server_hint: str = ""  # Legacy constructor field; explicit unknown servers are now rejected locally.
    numeric_only: bool = False
    mode: str = "trend"
    target_rank: int | None = None
    range_bounds: tuple[int, ...] = ()
    event_id: str = ""
    event_name: str = ""
    board_scope: str = "all"
    lock_event: bool = False
    periods: tuple[tuple[int, int], ...] = ()
    dates: DateFilter | None = None

    def __init__(self, server="jp", rank=None, error="", code="invalid_arguments",
                 server_hint="", *, ranks=(), numeric_only=False, mode=None, target_rank=None,
                 range_bounds=(), event_id="", event_name="", board_scope="all", lock_event=False,
                 periods=(), dates=None):
        values = tuple(ranks) + ((rank,) if rank is not None else ())
        mode = mode or ("near" if rank is not None else "discrete" if values else "trend")
        if mode == "near":
            target_rank = target_rank if target_rank is not None else rank
            if type(target_rank) is not int or not 1 <= target_rank <= 100:
                error, values = error or "名次必须为 1～100 的整数。", ()
            else:
                first, last = nearby_window(target_rank, 100)
                values = tuple(range(first, last + 1))
        elif mode == "range":
            if len(range_bounds) != 2 or any(type(r) is not int or not 1 <= r <= 100 for r in range_bounds):
                error, values = error or "区间两端必须为 1～100 的整数。", ()
            elif range_bounds[0] > range_bounds[1]:
                error, values = error or "排名区间不能倒序，请将较小排名写在前面。", ()
            else:
                values = tuple(range(range_bounds[0], range_bounds[1] + 1))
        elif mode == "discrete":
            if any(type(r) is not int or not 1 <= r <= 100 for r in values):
                error, values = error or "名次必须为 1～100 的整数。", ()
            elif len(set(values)) > 6:
                error, values = error or "离散排名一次最多指定六个不同排名。", ()
        elif mode != "trend":
            error, values = error or "无法识别排名模式。", ()
        if lock_event and (not event_id or event_name):
            error = error or '锁定活动需要一个明确的活动 ID。'
        if board_scope not in {'all', 'song', 'total'}:
            error = error or '无法识别榜单类型。'
        for name, value in (("server", server), ("ranks", tuple(sorted(set(values)))),
                            ("error", error), ("code", code), ("server_hint", server_hint), ("numeric_only", numeric_only),
                            ("mode", mode), ("target_rank", target_rank), ("range_bounds", tuple(range_bounds)),
                            ("event_id", event_id), ("event_name", event_name),
                            ("board_scope", board_scope), ("lock_event", lock_event),
                            ("periods", periods), ("dates", dates)):
            object.__setattr__(self, name, value)

    @property
    def rank(self):
        """Compatibility accessor; canonical internal state is always a rank tuple."""
        return self.target_rank if self.mode == "near" else self.ranks[0] if len(self.ranks) == 1 else None

    def command_label(self):
        parts = ['查榜线', 'hk' if self.server == 'tw' else self.server]
        if self.board_scope != 'all':
            parts.append('总榜' if self.board_scope == 'total' else '单曲')
        if self.periods:
            parts.extend(f'id{a}' if a == b else f'id{a}-{b}' for a, b in self.periods)
        if self.dates:
            parts.append(self.dates.label)
        if self.event_id:
            parts.append(('锁定活动' if self.lock_event else 'id') + self.event_id)
        if self.event_name:
            parts.append('活动=' + json.dumps(self.event_name, ensure_ascii=False))
        if self.mode == 'near':
            parts.append(str(self.target_rank))
        elif self.mode == 'range':
            parts.append(f'{self.range_bounds[0]}-{self.range_bounds[1]}')
        elif self.mode == 'discrete':
            parts.append(' '.join(f'T{r}' for r in self.ranks) if len(self.ranks) > 1 else f'单档 {self.ranks[0]}')
        if self.numeric_only:
            parts.append('仅数值')
        return ' '.join(parts)


def parse_cutoff(text: str) -> CutoffRequest:
    text = unicodedata.normalize("NFKC", text).strip().lstrip("/")
    text = re.sub(r"^(?:查)?榜[线線]\s*", "", text).strip()
    if len(text) > 1024:
        return CutoffRequest(error='筛选条件过长，请精简后再查询。')
    servers, words, event_names, locked_ids = [], [], [], []
    for match in _TOKEN.finditer(ranking_tokens(text)):
        field, value = match.groups()
        token = match[0]
        if field:
            try:
                value = json.loads(value) if value.startswith('"') else value
            except ValueError:
                return CutoffRequest(error='名称引号不完整，请使用 活动="完整名称"。')
            if field.casefold() in {'歌曲id', '曲id', '歌名'}:
                return CutoffRequest(error=SONG_HELP)
            if not value:
                return CutoffRequest(error='名称或ID不能为空。')
            if field.casefold() in {'活动id', '活動id'}:
                words.append('id' + value)
            elif not re.sub(r'[\W_]+', '', value):
                return CutoffRequest(error='活动名称不能为空或只有标点。')
            else:
                event_names.append(value)
        elif token.startswith('锁定活动'):
            locked = _LOCKED_EVENT.fullmatch(token)
            if not locked or not re.fullmatch(r'[1-9][0-9]{0,15}', locked[1]):
                return CutoffRequest(error='请填写要锁定的完整活动 ID，例如 锁定活动1。')
            locked_ids.append(locked[1])
        elif token.casefold() in RANK_SERVERS:
            servers.append(RANK_SERVERS[token.casefold()])
        elif (re.fullmatch(r'(?:server|服务器)[=:].*', token, re.I)
              or re.fullmatch(r'\S{1,4}服', token) or token.casefold() in _UNKNOWN_CODES):
            alias = re.sub(r'^(?:server|服务器)[=:]', '', token, flags=re.I).casefold()
            if alias not in RANK_SERVERS:
                return CutoffRequest(error='未知服务器。仅支持日服（jp）、港澳台服（hk）、韩服（kr）、英服（en）。')
            servers.append(RANK_SERVERS[alias])
        elif token in {'查岗', '查崗'}:
            return CutoffRequest(error='查岗须紧跟主命令，例如 /查榜线 查岗 日服 T10。')
        elif token != '仅数值':
            words.append(token)
    if len(set(servers)) > 1:
        return CutoffRequest(error='同时指定了不同服务器，请保留一个服务器。')
    if len(set(event_names)) > 1:
        return CutoffRequest(error='同时指定了不同活动，请保留一个活动名称。')
    server = servers[0] if servers else CURRENT_REGION.get().code
    try:
        args, periods = extract_period_ids(' '.join(words))
        args, dates = extract_dates(args, datetime.now(REGIONS[server].tz).date())
        selection, rest = select_positions(args, 100)
    except ValueError as exc:
        return CutoffRequest(error=str(exc))
    scopes = set()
    for token in rest.split():
        if token not in SONG_SCOPES:
            return CutoffRequest(error=SONG_HELP + '\n' + HELP)
        scopes.add(SONG_SCOPES[token])
    if len(scopes) > 1:
        return CutoffRequest(error='不能同时指定总榜和单曲，请保留一种榜单选择。')
    if locked_ids and (periods or event_names or dates or len(set(locked_ids)) > 1):
        return CutoffRequest(error='请保留一个活动选择。')
    identity = next(iter(locked_ids), '')
    if len(periods) == 1 and periods[0][0] == periods[0][1]:
        identity, periods = str(periods[0][0]), ()
    values = selection.positions
    return CutoffRequest(server, event_id=identity, event_name=next(iter(event_names), ''),
                         periods=periods, dates=dates, lock_event=bool(locked_ids),
                         board_scope=next(iter(scopes), 'all'), mode=selection.mode,
                         ranks=values if selection.mode == 'discrete' else (), target_rank=selection.target,
                         range_bounds=(values[0], values[-1]) if selection.mode == 'range' else ())


def parse_natural_cutoff(question: str) -> CutoffRequest | None:
    text = unicodedata.normalize("NFKC", question).strip().lstrip("/")
    if not MARKER.search(text):
        return None
    if FORBIDDEN.search(text):
        return CutoffRequest(error="只查询已采集的活动歌曲分数；不支持预测、配队、攻略或账号操作。", code="unsupported")
    if re.match(r"^(?:查)?榜[线線](?:\s|$)", text):
        return parse_cutoff(text)
    server = CURRENT_REGION.get().code
    for alias in sorted(RANK_SERVERS, key=len, reverse=True):
        if text.casefold().startswith(alias) and (not alias.isascii() or len(text) == len(alias) or text[len(alias)].isspace()):
            server, text = RANK_SERVERS[alias], text[len(alias):].strip()
            break
    # Keep unfamiliar explicit regions visible as an error; never fall back to JP.
    if re.match(r"^(?:\S{1,4}服|server=|服务器[=:])", text, re.I):
        return CutoffRequest(error="未知服务器。仅支持日服（jp）、港澳台服（hk）、韩服（kr）、英服（en）。")
    if re.match(r"^(?:查)?榜[线線](?:\s|$)", text):
        return parse_cutoff(server + ' ' + re.sub(r'^(?:查)?榜[线線]\s*', '', text))
    if re.search(r'积分榜|積分榜|活动积分|活動積分', text):
        return CutoffRequest(server, error='只查询活动挑战分数榜。', code='unsupported')
    # These are qualifiers for a current board. Keep named events and song selectors intact.
    text = re.sub(r'^(?:(?:这期|這期|本期|当前|當前)(?:的)?\s*)?(?:活动|活動)(?:的)?\s*',
                  '', text)
    overview = re.sub(r"[\s?？。的]", "", text).replace("線", "线").replace("檔", "档")
    if re.fullmatch(r"(?:现在|現在|当前|當前|这期|這期|本期)?(?:全部|所有)?(?:活动|活動)?(?:歌曲)?(?:榜线|档线|歌曲榜)(?:现在|現在)?(?:多少|是多少|多少分)?", overview):
        return CutoffRequest(server)
    if re.fullmatch(r"(?:总榜|總榜|综合榜|綜合榜)(?:榜线|档线)?(?:现在|現在)?(?:多少|是多少|多少分)?", overview):
        return CutoffRequest(server, board_scope='total')
    match = re.fullmatch(r"(?:(总榜|總榜|综合榜|綜合榜|歌曲榜|活动歌曲榜|活動歌曲榜|榜线|榜線)(?:的)?\s*)?(?:前\s*([+-]?\d+(?:\.\d+)?)|([+-]?\d+(?:\.\d+)?)\s*[线線]|[tT](\d+))(?:现在|現在)?(?:是)?多少(?:分)?[?？]?", text)
    if match:
        scope = '总榜' if match[1] in {'总榜', '總榜', '综合榜', '綜合榜'} else ''
        number = next(value for value in match.groups()[1:] if value is not None)
        return parse_cutoff(f'{server} {scope} T{number}')
    return CutoffRequest(server, error=SONG_HELP + HELP)


def event_status(event: EventSnapshot) -> str:
    return {"feature": "未开始", "nowOn": "进行中", "aggregation": "结算中",
            "result": "已结束（结果公示）", "end": "已结束", "historical": "本地历史观测"}.get(event.status, "状态未知")


def song_period_lines(event: EventSnapshot, song: EventSong) -> tuple[str, ...]:
    if (song.effective_start_ms, song.effective_end_ms) == (event.start_ms, event.end_ms):
        return ()
    zone = zone_label(event.server)
    return (f"本曲榜单有效开始：{display_time(song.effective_start_ms, event.server)} {zone}",
            f"本曲榜单有效结束：{display_time(song.effective_end_ms, event.server)} {zone}")


@dataclass(frozen=True)
class CutoffAnswer:
    request: CutoffRequest
    event: EventSnapshot | None = None
    boards: tuple[BoardSnapshot, ...] = ()
    message: str = ""
    status: str = "success"
    histories: tuple[tuple[str, HistoryView], ...] = ()
    display_ranks: tuple[int, ...] = ()  # A page projection of the same captured boards.
    history_ranks: tuple[int, ...] = ()
    score_display_limit: int = 30_000_000  # Display policy, never a source validity/game score limit.
    total: TotalRankingSnapshot | TotalHistorySelection | None = None
    total_history: HistoryView = HistoryView()
    total_status: str = ''
    historical_result: bool | None = None
    movements: tuple[tuple[str, BoardChanges], ...] = ()
    missing: tuple[str, ...] = ()
    choices: InfoAnswer | None = None

    def movement(self, board):
        key = 'total' if board is self.total else board.song.challenge_id
        return next((value for name, value in self.movements if name == key), None)

    def total_time_label(self, stamp):
        return display_time(stamp,self.event.server)+' '+zone_label(self.event.server)

    @property
    def total_region_label(self):
        return REGIONS[self.event.server].label

    def board_label(self, board):
        if board.source == 'haneoka_archive':
            if getattr(board, 'provider', None) == 'legacy_archive':
                return board.status
            return 'Haneoka 历史观测（非终榜）' if board.fetched_ms else '仅历史走势'
        if not any(value is not None for value in board.scores):
            return '暂时无法获取'
        if getattr(board, 'stale', False) or getattr(board, 'freshness', '') == 'stale':
            return '旧快照'
        if self.historical:
            return '本地历史'
        return board.status if board.quality != 'valid' else ''

    @property
    def total_text(self):
        board = self.total
        if board is None:
            return ''
        lines = [f'{REGIONS[self.event.server].label} · {self.event.title} · 综合分数榜',
                 f'活动 {self.event.event_id} · {event_status(self.event)} · 截止 {self.total_time_label(self.event.end_ms)}', self.rank_label,
                 board.status + (f' · 源采集 {display_time(board.fetched_ms,self.event.server)}' if board.fetched_ms else '')]
        for rank in self.ranks:
            value = board.score(rank)
            player = (f' · ID：{board.player_id(rank) or "未获取"} · {board.player_name(rank) or "未获取"}'
                      if not isinstance(board, TotalHistorySelection) else '')
            lines.append(f'T{rank}：' + (str(value) if value is not None else '暂无数据') + player)
        if self.trend or self.request.numeric_only:
            lines.extend(self.metrics_text(board))
        lines.extend((*board.notes,self.total_history.warning))
        if self.total_history.points:
            lines.append('综合榜历史截至：' + display_time(self.total_history.points[-1].time_ms,self.event.server))
        source = 'Haneoka 历史' if board.source == 'haneoka_archive' else board.source
        lines.append(f'来源 {source} · 综合榜独立观测；非预测、非确认终榜。')
        return '\n'.join(line for line in lines if line)

    @property
    def ranking_notes(self):
        if self.total is not None:
            if self.total.source == 'haneoka_archive':
                if not self.total.fetched_ms:
                    return (self.total.status,)
                return (f'{self.total.status} · {self.total_time_label(self.total.fetched_ms)}，非确认终榜。',)
            return ()
        if self.event and self.request.board_scope == 'all':
            rules = event_ranking_format(self.event)
            return (self.total_status or rules.total_status,) if rules.total_enabled is True else ()
        return ()

    @property
    def historical(self):
        if self.historical_result is not None:
            return self.historical_result
        return bool(self.request.event_id or self.request.event_name or self.request.periods or self.request.dates)

    @property
    def value_label(self):
        return '最近一次有效观测' if self.historical else '当前值'

    @property
    def capture_label(self):
        return '有效观测时间' if self.historical else '当前源采集'

    @property
    def ranks(self) -> tuple[int, ...]:
        return self.display_ranks or self.request.ranks or NODES

    def song_label(self, board):
        if not self.event.challenge_order_verified:
            return f'挑战ID {board.song.challenge_id} · {board.song.title} · 曲ID={board.song.music_id}'
        number = next((i for i, song in enumerate(self.event.songs, 1)
                       if (song.challenge_id, song.music_id) == (board.song.challenge_id, board.song.music_id)), None)
        title = board.song.title
        if not title or title == f'歌曲 {board.song.music_id}':
            title = f'名称未获取（曲目 {board.song.music_id}）'
        return f'歌曲{number if number is not None else "?"} · {title} · 曲ID={board.song.music_id}'

    @property
    def rank_label(self):
        request = self.request
        if request.mode == 'trend':
            return '关键排名 ' + ' / '.join(f'T{r}' for r in NODES) + ' · 观测趋势'
        if request.mode == 'near':
            return f'T{request.target_rank} 附近 · T{request.ranks[0]}～T{request.ranks[-1]}'
        if request.mode == 'range':
            return f'排名区间 T{request.ranks[0]}～T{request.ranks[-1]}'
        return '指定排名 ' + ' / '.join(f'T{rank}' for rank in request.ranks)

    def history_for(self, board):
        view = next((view for key, view in self.histories if key == board.song.challenge_id), HistoryView())
        if self.request.mode == 'trend' and any(len(p.scores) == 5 for p in view.points):
            # Pre-T50 overview snapshots have T100 in the fifth slot.
            view = replace(view, points=tuple(
                replace(p, scores=(*p.scores[:4], None, p.scores[4])) if len(p.scores) == 5 else p
                for p in view.points))
        hidden = sum(value is not None and value > self.score_display_limit
                     for point in view.points for value in point.scores)
        current = any(board.score(rank) is not None and board.score(rank) > self.score_display_limit
                      for rank in self.ranks)
        if not hidden and not current:
            return view
        points = tuple(replace(point, scores=tuple(
            None if value is not None and value > self.score_display_limit else value
            for value in point.scores)) for point in view.points)
        warning = (f'异常分数：超过展示阈值 {self.score_display_limit:,} 的历史分数不绘制（{hidden} 项），缺口断线；'
                   '当前值保留并标注，原始记录与来源排名不变。阈值不是游戏理论上限。')
        return replace(view, points=points, warning=' '.join(filter(None, (view.warning, warning))))

    @property
    def trend(self):
        return self.request.mode in {'trend', 'discrete'}

    @property
    def gap_label(self):
        return f'与 T{self.request.target_rank} 差' if self.request.mode == 'near' else '与上一位差'

    def gap(self, board, position):
        if self.request.mode == 'near':
            reference = self.request.target_rank
            if position == reference:
                return None
        else:
            ranks = self.request.ranks or NODES
            if position not in ranks or position == ranks[0]:
                return None
            reference = ranks[ranks.index(position) - 1]
        return difference(self.comparable(board, position), self.comparable(board, reference))

    def comparable(self, board, position):
        score = board.score(position)
        if board is self.total:
            return None if board.source in ('haneoka', 'haneoka_archive') and score == 0 else score
        if position <= len(board.value_states) and board.value_states[position-1] == 'source_zero':
            return None
        if score is not None and score > self.score_display_limit:
            return None
        return score

    def timeline(self, board):
        view = self.total_history if board is self.total else self.history_for(board)
        start, end = self.event.start_ms, self.event.end_ms
        if board is not self.total:
            start = board.song.effective_start_ms or start
            end = board.song.effective_end_ms or end
        ranks = self.ranks if self.request.mode == 'trend' else self.history_ranks or self.ranks
        points = [p for p in view.points if (start is None or p.time_ms >= start)
                  and (end is None or p.time_ms <= end)]
        # The song history axis uses fetch time (including recorded clock
        # calibration). The provider's observed_ms is a separate display field.
        current = board.fetched_ms
        if current and ((start and current < start) or (end and current > end)):
            current = None
        if board.server_ms and board.received_ms and abs(board.server_ms - board.received_ms) > 60_000:
            # History owns HTTP Date calibration. Only reuse this sample's verified clock.
            current = next((p.time_ms for p in reversed(points)
                            if p.received_ms == board.received_ms and p.quality == 'valid'), None)
        reliable = (current and (board.quality == 'valid' or isinstance(board, TotalHistorySelection))
                    and not getattr(board, 'stale', False)
                    and getattr(board, 'freshness', None) != 'stale'
                    and getattr(board, 'time_kind', None) != 'bridge_fetched_via_haneoka')
        last = max((p.time_ms for p in points), default=None)
        finish = max((v for v in (last, current) if v is not None), default=end)
        changes, curves = {}, []
        for i, rank in enumerate(ranks):
            score = self.comparable(board, rank)
            history = []
            gap = True
            for point in points:
                value = point.scores[i] if i < len(point.scores) else None
                if board is self.total and point.source == 'haneoka_archive' and value is None:
                    # A supplemental T37 point must not break an intact local T10 line.
                    continue
                if (value is None or point.quality != 'valid'
                        or point.time_kind == 'bridge_fetched_via_haneoka'
                        or value == 0 and point.source == 'haneoka'):
                    gap = True
                    continue
                archive = point.source == 'haneoka_archive'
                if history and point.time_ms - history[-1][0] > 900_000:
                    gap = True
                history.append((point.time_ms, value, gap or point.break_before or archive))
                gap = archive
            if reliable and score is not None and (not last or current > last):
                history.append((current, score, True))
            by_time = {t: v for t, v, _ in history}
            changes[rank] = tuple(difference(score, by_time.get(current - hours * 3_600_000))
                                  if reliable else None for hours in (1, 24))
            curves.append(RankingLine(f'T{rank}', tuple(history)))
        day = finish - 86_400_000 if finish is not None else None
        if start is not None and day is not None:
            day = max(day, start)
        periods = [('近 24 小时', day)]
        if (self.request.mode == 'trend' and isinstance(board, TotalHistorySelection) and day is not None
                and any(len(line.points) > 1 for line in curves)
                and not any(sum(t >= day for t, _, _ in line.points) > 1 for line in curves)):
            # A daily archive may have only one sample in the last day.
            periods = [('本期全程', start)]
        if self.request.mode == 'discrete' and (start is None or start != day):
            periods.insert(0, ('本期全程', start))
        plots = []
        for title, begin in periods:
            lines = tuple(replace(line, points=tuple(p for p in line.points if begin is None or p[0] >= begin))
                          for line in curves)
            if board is self.total and any(line.points for line in lines) and not any(len(line.points) > 1 for line in lines):
                title += ' · 每档至多 1 点'
            elif not any(len(line.points) > 1 for line in lines):
                title += ' · 暂无历史'
            plots.append(RankingPlot(title, self.event.server, lines, begin, finish))
        return changes, tuple(plots)

    @property
    def event_status_label(self):
        return event_status(self.event)

    def table_cells(self, board, rank, changes):
        score = board.score(rank)
        value = str(score) if score is not None else '暂无数据'
        if board is not self.total and score is not None and score > self.score_display_limit:
            value = '异常 ' + value
        name = board.player_name(rank) or ('' if self.historical else '未获取')
        shown = str(actual_rank(board, rank))
        if self.trend:
            one, day = changes.get(rank, (None, None))
            return f'T{rank}', value, signed(one), signed(day), shown, name
        return f'T{rank}', shown, name, value, signed(self.gap(board, rank))

    def metrics_text(self, board):
        if self.trend:
            changes, plots = self.timeline(board)
            labels = [plot.title for plot in plots]
            for r in self.ranks:
                one, day = changes.get(r, (None, None))
                if isinstance(board, TotalHistorySelection):
                    if one is not None or day is not None:
                        labels.append(f'T{r} · 近1小时 {signed(one)} · 近24小时 {signed(day)}')
                else:
                    labels.append(f'T{r} · 实际名次 {actual_rank(board, r)} · 近1小时 {signed(one)} · 近24小时 {signed(day)}')
            return labels
        return [f'{self.gap_label} · ' + '｜'.join(
            f'T{r} {signed(self.gap(board, r))}' for r in self.ranks)]

    def has_players(self, board):
        return not self.historical or any(board.player_id(r) or board.player_name(r) for r in self.ranks)

    @property
    def text(self) -> str:
        if self.message:
            return self.message
        event = self.event
        if event is None:
            return "活动暂不可用。"
        if not self.boards and self.total is not None:
            return "\n".join((self.total_text, *self.missing, *event.notes))
        lines = [f"{REGIONS[event.server].label} · {event.title} · {event_status(event)}", f"活动 {event.event_id} · {zone_label(event.server)}",
                 f"开始：{display_time(event.start_ms, event.server)}", f"结束：{display_time(event.end_ms, event.server)}", self.rank_label]
        if self.display_ranks and self.display_ranks != self.request.ranks:
            lines.append(f'本页 T{self.ranks[0]}～T{self.ranks[-1]}')
        if self.total is not None:
            lines.extend(('',self.total_text,''))
        for board in self.boards:
            if self.request.mode == 'trend':
                lines.append('')
            lines.extend([self.song_label(board), *song_period_lines(event, board.song)])
            if self.request.mode == 'trend':
                lines.append(" / ".join(f"T{rank}：{self.score_label(board, rank)}" +
                             (f"（ID：{self.id_label(board, rank)}；用户名：{self.name_label(board, rank)}）" if self.has_players(board) else '') for rank in self.ranks))
            lines.extend([f"{board.status} · 源采集 {display_time(board.fetched_ms, event.server)}", *board.notes])
            if self.trend or self.request.numeric_only:
                lines.extend(self.metrics_text(board))
            history = self.history_for(board)
            if history.warning:
                lines.append(history.warning)
            if history.points:
                lines.append("历史记录截至：" + display_time(history.points[-1].time_ms, event.server))
                if len(history.points) == 1:
                    lines.append("仅 1 个历史点，不足以形成曲线。")
        if self.request.mode != 'trend':
            lines.append('列：' + '｜'.join(self.song_label(board).partition(' · ')[0] for board in self.boards)
                         + ('（分数/数字ID/用户名；缺失为未获取）' if any(self.has_players(b) for b in self.boards) else '（分数）'))
            lines.extend(f'T{rank}：' + '｜'.join(f'{self.score_label(board, rank)}/{self.id_label(board, rank)}/{self.table_name(board, rank)}' if self.has_players(board) else self.score_label(board, rank)
                                                for board in self.boards) for rank in self.ranks)
        lines.extend(["", *self.ranking_notes, *self.missing, *event.notes, f"{self.source_label} · 挑战歌曲 Top 100 · 按响应位置，非确认终榜。"])
        return "\n".join(lines)

    @property
    def source_label(self):
        if self.historical:
            boards = (*self.boards, *((self.total,) if self.total is not None else ()))
            sources = {b.source for b in boards if any(b.score(rank) is not None for rank in self.ranks)}
            if sources == {'haneoka_archive'}:
                return 'Haneoka 公开归档'
            return '本地历史（' + '、'.join(sorted(sources)) + '）' if sources else '历史观测'
        return {'haneoka': 'Haneoka Game Records', 'open': '开放平台', 'tracker': 'MoeNotes'}.get(self.event.source, self.event.source)

    def score_label(self, board, rank):
        value = board.score(rank)
        if value is None:
            return '暂无数据'
        return f'异常分数 {value}' if value > self.score_display_limit else str(value)

    @staticmethod
    def id_label(board, rank):
        return board.player_id(rank) or '未获取'

    @staticmethod
    def name_label(board, rank):
        return board.player_name(rank) or '未获取'

    def table_name(self, board, rank):
        name = self.name_label(board, rank)
        return json.dumps(name, ensure_ascii=False) if any(c in name for c in '/｜"') else name


def actual_rank(board, position):
    return (board.display_ranks[position - 1] if position <= len(board.display_ranks) else None) or '未知'


def execute_cutoff(request: CutoffRequest, repository) -> CutoffAnswer:
    source = repository.event_cutoffs
    archive = getattr(getattr(source, 'total_rankings', None), 'archive', None)
    if request.board_scope == 'song' and getattr(source, 'player_observations', None) is None:
        archive = None
    lookup = archive is not None and (request.event_id or request.event_name or request.periods or request.dates)
    with source.foreground(), (archive.query_scope() if lookup else nullcontext()):
        return _execute_cutoff(request, repository, archive)


def _archive_join_issue(songs, total):
    if ARCHIVE_IDENTITY_CONFLICT in songs.notes or ARCHIVE_IDENTITY_CONFLICT in total.notes:
        return ARCHIVE_IDENTITY_CONFLICT
    issue = archive_join_issue(songs, total)
    if issue and issue != ARCHIVE_UNVERIFIED_WINDOW:
        return issue
    if ARCHIVE_WINDOW_UNKNOWN in songs.notes or ARCHIVE_WINDOW_UNKNOWN in total.notes:
        return ARCHIVE_WINDOW_UNKNOWN
    return issue


def _normalize_event_name(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def _archive_catalog_record(event, records):
    record = records.get(event.event_id)
    if record is None:
        return None
    start = round(record.start_at * 1000) if record.start_at is not None else None
    end = round(record.end_at * 1000) if record.end_at is not None else None
    # Tracker can withhold a display date while retaining the original API date.
    for saved_start, saved_end in ((event.start_ms, event.end_ms), (event.api_start_ms, event.api_end_ms)):
        if saved_start is not None and ((start is not None and saved_start != start)
                                        or (end is not None and saved_start >= end)):
            return None
        if saved_end is not None and ((end is not None and saved_end != end)
                                      or (start is not None and saved_end <= start)):
            return None
    return record


def _matching_events(request, repository, events, records, deadline):
    """Constrain the verified archive by its start day, never by overlap with an event."""
    region = REGIONS[request.server]
    reader = getattr(repository.event_cutoffs, 'player_observations', None)
    known = {event.event_id for event in events}
    if reader is not None:
        events = (*events, *(e for e in reader.events(request.server, deadline)
                             if e.event_id not in known))
    matches = []
    for event in events:
        if event.server != request.server or not period_matches(request.periods, event.event_id):
            continue
        if not request.event_id:
            total = event_ranking_format(event).total_enabled
            if ((request.board_scope == 'total' and total is False)
                    or (not event.songs and (request.board_scope == 'song' or total is False))):
                continue
        record = _archive_catalog_record(event, records)
        start = event.start_ms or event.api_start_ms
        if start is None and record and record.start_at is not None:
            start = round(record.start_at * 1000)
        if request.dates and (
                not start or not request.dates.contains(datetime.fromtimestamp(start / 1000, region.tz).date())):
            continue
        if record:
            event = replace(event, title=record.title, banner=event.banner or record.image_url)
        matches.append((start or 0, event))
    matches.sort(key=lambda pair: (pair[0], int(pair[1].event_id)), reverse=True)
    return tuple(e for _, e in matches)


def _choose_event(request, matches):
    from .contracts.info import InfoRow, InfoView
    from .info_query import answer as info_answer

    region = REGIONS[request.server]
    title = f'{region.label}榜线 · 选择活动'
    subtitle = request.dates.label if request.dates else region.zone_label
    rows = []
    for event in matches:
        cmd = replace(request, event_id=event.event_id, event_name='', periods=(), dates=None)
        start = event.start_ms or event.api_start_ms
        dates = (display_time(start, request.server),) if start else ()
        rows.append(InfoRow(f'第 {event.event_id} 期  {event.title}', dates, event.banner,
                            '/' + cmd.command_label(), image_kind='wide'))
    choices = info_answer((InfoView(title, subtitle, rows=tuple(rows)),))
    return CutoffAnswer(request, message=choices.text, choices=choices)


def _archive_display(event, catalog, records):
    record = _archive_catalog_record(event, records)
    if record:
        event = replace(event, title=record.title,
                        start_ms=event.start_ms if event.start_ms is not None else round(record.start_at * 1000) if record.start_at is not None else None,
                        end_ms=event.end_ms if event.end_ms is not None else round(record.end_at * 1000) if record.end_at is not None else None,
                        banner=event.banner or record.image_url)
    if catalog:
        songs = {str(song.id): song for song in getattr(catalog, 'songs', ())}
        event = replace(event, songs=tuple(replace(song, title=songs[song.music_id].title,
                            jacket=song.jacket or songs[song.music_id].jacket_url,
                            names=tuple(dict.fromkeys((song.title, *song.names,
                                songs[song.music_id].title, *songs[song.music_id].titles))))
                            if song.music_id in songs else song for song in event.songs))
    return event


def _public_archive_fallback(request, source, archive, event, song_event, catalog, records, deadline):
    """Use a complete remote event identity, not dates borrowed into either local history."""
    reader = getattr(source, 'player_observations', None)
    if archive is None or reader is None:
        return None
    try:
        remote = archive.event(event.server, event.event_id, deadline)
    except SourceError:
        return None
    if (remote.server != request.server or remote.event_id != event.event_id or remote.source != 'haneoka'
            or remote.status not in {'result', 'end'} or not remote.start_ms or not remote.end_ms
            or remote.start_ms >= remote.end_ms):
        return None
    if not all(matches_public_archive(saved, remote) for saved in (song_event, event)):
        return None
    if request.dates and not request.dates.contains(
            datetime.fromtimestamp(remote.start_ms / 1000, REGIONS[request.server].tz).date()):
        return None
    record = _archive_catalog_record(remote, records)
    if request.event_name and (record is None or _normalize_event_name(request.event_name) not in {
            _normalize_event_name(name) for name in (record.title, *record.names.values()) if name}):
        return None
    remote = _archive_display(remote, catalog, records)
    remote = replace(remote, notes=('本地历史时间无法核对，以下仅展示 Haneoka 公开归档观测，不拼接本地历史，非确认终榜。',))
    ranks = request.ranks or NODES
    total = None
    boards = []
    missing = []
    if remote.total_ranking_enabled is True:
        total = reader.latest_board(remote, None, deadline, public_only=True)
        if total is None or not any(total.score(rank) is not None for rank in ranks):
            total = None
            missing.append('总榜  暂无可核对的归档观测')
    for song in remote.songs:
        if not song.enabled or song.collect_status != 'archived':
            continue
        board = reader.latest_board(remote, song, deadline, public_only=True)
        if board and any(board.score(rank) is not None for rank in ranks):
            boards.append(board)
        else:
            missing.append(f'{song.title}  暂无可核对的归档观测')
    if not boards and total is None:
        return None
    return CutoffAnswer(request, remote, tuple(boards), total=total, historical_result=True,
                        missing=tuple(missing), score_display_limit=getattr(source, 'score_display_limit', 30_000_000))


def _historical_event(request, repository, archive, deadline):
    """Match period identity before reading public snapshots for any selected board."""
    history = repository.event_cutoffs.history
    totals = getattr(repository.event_cutoffs, 'total_rankings', None)
    catalog = regional_catalog(repository.capture_catalog()) if hasattr(repository, 'capture_catalog') else None
    if catalog and (getattr(catalog, 'metadata', {}) or {}).get('catalog_server', 'jp') != REGIONS[request.server].catalog:
        catalog = None
    records = {str(record.id): record for record in getattr(catalog, 'activities', ())} if catalog else {}
    record = records.get(request.event_id)
    needle = _normalize_event_name(request.event_name)
    if needle:
        matches = [r for r in records.values() if (not request.event_id or str(r.id) == request.event_id)
                   and any(needle == _normalize_event_name(n) for n in (r.title, *r.names.values()) if n)]
        record = matches[0] if len(matches) == 1 else None
    if record and getattr(record, 'ranking_modes', None) == ():
        return CutoffAnswer(request, message=f'{REGIONS[request.server].label} · {record.title}\n本活动没有挑战歌曲榜或综合分数榜。查看活动内容请用 /查活动 {request.server} {record.id}', status='empty')
    if history is None and (totals is None or request.board_scope == 'song'):
        return CutoffAnswer(request, message='历史记录未配置。', status='data_unavailable')
    total_events = ()
    if totals is not None and request.board_scope != 'song':
        try:
            total_events = totals.history.events(request.server)
        except SourceError:
            if request.board_scope == 'total':
                raise
    try:
        song_events = history.events(request.server) if history is not None else ()
    except SourceError:
        if not total_events:
            raise
        song_events = ()
    songs_by_id = {event.event_id: event for event in song_events}
    total_ids = {event.event_id for event in total_events}
    events = (*total_events, *(event for event in song_events if event.event_id not in total_ids))
    if request.periods or request.dates:
        events = _matching_events(request, repository, events, records, deadline)
    if request.event_name:
        def names(event):
            record = _archive_catalog_record(event, records)
            return (event.title, record.title, *record.names.values()) if record else (event.title,)

        events = tuple(e for e in events if any(needle == _normalize_event_name(n) for n in names(e) if n))
    if request.event_id:
        events = tuple(e for e in events if e.event_id == request.event_id)
    if not events and archive is not None and not (request.periods or request.dates) and (not needle or record):
        ident = str(record.id) if record else request.event_id
        if ident and ident not in songs_by_id and ident not in total_ids:
            try:
                remote = archive.event(request.server, ident, deadline)
            except SourceError as exc:
                if exc.code != 'not_found':
                    return CutoffAnswer(request, message=_archive_error(exc), status='data_unavailable')
            else:
                if record and not _archive_catalog_record(remote, records):
                    return CutoffAnswer(request, message='综合榜归档与指定活动时间不一致。', status='data_unavailable')
                if remote.total_ranking_enabled is False and (request.board_scope == 'total' or not remote.songs):
                    message = event_ranking_format(remote).total_status
                    if not remote.songs and request.board_scope != 'total':
                        message = '本活动没有挑战歌曲榜。' + message
                    return CutoffAnswer(request, message=message, status='empty')
                events = (remote,)
    if not events:
        if request.periods or request.dates:
            return CutoffAnswer(request, message='未找到符合条件的活动榜单记录。', status='not_found')
        if archive is not None:
            return CutoffAnswer(request, message='未找到该服指定活动的本地记录或可核对的 Haneoka 综合榜历史。', status='empty')
        return CutoffAnswer(request, message='未找到该服务器指定活动的本地历史；只查询已保存的数据，不补造未采集记录。', status='empty')
    if len(events) > 1:
        if (request.periods or request.dates) and len({e.event_id for e in events}) == len(events):
            return _choose_event(request, events)
        if len({e.event_id for e in events}) == 1:
            hint = '同一活动 ID 对应多份历史，请按保存的完整活动名查询；同名档案无法唯一确定。'
        else:
            hint = f'活动名称匹配 {len(events)} 个活动，请使用活动ID指定（最多列10个）：'
        return CutoffAnswer(request, message=hint + '\n' + '\n'.join(f'id{e.event_id} · {e.title}' for e in events[:10]), status='ambiguous')
    event = events[0]
    song_event = songs_by_id.get(event.event_id)
    if request.board_scope != 'total' and song_event and ARCHIVE_IDENTITY_CONFLICT in song_event.notes:
        return CutoffAnswer(request, message=ARCHIVE_IDENTITY_CONFLICT + '，无法确定对应的单曲榜。', status='data_unavailable')
    if request.board_scope == 'all' and song_event is not None and event.event_id in total_ids:
        issue = _archive_join_issue(song_event, event)
        if issue:
            if issue in {ARCHIVE_UNVERIFIED_WINDOW, ARCHIVE_WINDOW_UNKNOWN}:
                fallback = _public_archive_fallback(
                    request, repository.event_cutoffs, archive, event, song_event, catalog, records, deadline)
                if fallback is not None:
                    return fallback
            command = f"/查榜线 {'hk' if event.server == 'tw' else event.server} id{event.event_id}"
            total_command = command
            if request.event_name:
                total_command += ' 活动=' + json.dumps(request.event_name, ensure_ascii=False)
            return CutoffAnswer(request, message=f'{issue}，请分开查询：{command} 单曲 或 {total_command} 总榜。', status='data_unavailable')
    # Enrich only after matching the recorded identities. Catalog dates describe presentation.
    if (ARCHIVE_WINDOW_UNKNOWN in event.notes or ARCHIVE_IDENTITY_CONFLICT in event.notes
            or (None in (event.start_ms, event.end_ms) and None in (event.api_start_ms, event.api_end_ms))):
        archive = None
    event = _archive_display(event, catalog, records)
    saved_song_ids = {song.challenge_id for song in song_event.songs} if song_event is not None else set()
    return (replace(event, notes=('各曲展示最近一次有效观测及其时间；非实时榜、非确认终榜。',)),
            saved_song_ids, event.event_id in total_ids, archive)


def _archive_error(exc):
    return {
        'invalid_total_identity': 'Haneoka 综合榜与活动身份不一致，未合并。',
        'rate_limited': 'Haneoka 综合榜历史限流，请稍后重试。',
        'total_history_interrupted': '综合榜历史查询达到时间预算，请稍后重试。',
        'total_disabled': '该期未开放综合分数榜。',
        'not_found': '未找到对应的 Haneoka 综合榜历史。',
    }.get(exc.code, 'Haneoka 综合榜历史暂不可用。')


def _attach_profiles(board, current, timeline):
    # On-disk cached boards omit profile URLs. Only restore a same-owner, same-score
    # profile from this exact instant, and only for the lifetime of this reply.
    same = next((frame for frame in timeline if frame.stamp == current.stamp), None)
    if not same:
        return board
    details = list(board.player_details)
    changed = False
    for profile, row in current.rows.items():
        if row.position <= len(details) and (details[row.position - 1] or {}).get("profileCard"):
            continue
        other = same.rows.get(profile)
        if (not other or other.position != row.position or other.score != row.score
                or (other.rank is not None and row.rank is not None and other.rank != row.rank)):
            continue
        card = (other.detail or {}).get("profileCard")
        if card:
            while len(details) < row.position:
                details.append(None)
            details[row.position - 1] = {**(details[row.position - 1] or {}), "profileCard": card}
            changed = True
    return replace(board, player_details=tuple(details)) if changed else board


def _with_movements(answer, source, deadline):
    """Join optional player evidence only after each selected leaderboard has been captured."""
    if answer.message or not answer.event:
        return answer
    event = answer.event
    visible = ((answer.total,) if answer.total else ()) + answer.boards
    missing, changes = list(answer.missing), []
    total, boards = answer.total, list(answer.boards)
    reader = getattr(source, 'player_observations', None)
    if (answer.request.board_scope == 'all' and not answer.total
            and event_ranking_format(event).total_enabled is True):
        missing.append('总榜  ' + (answer.total_status or '暂无观测'))
    for board in visible:
        song = None if board is answer.total else board.song
        if not any(board.score(i) is not None for i in answer.ranks):
            reason = board.status if not any(v is not None for v in board.scores) else '所选名次暂无分数'
            missing.append((song.title if song else '总榜') + '  ' + reason)
            continue
        observed = getattr(board, 'observed_ms', None) or board.fetched_ms
        if not observed or not getattr(board, 'player_ids', ()):
            continue
        players = {board.player_id(i) for i in answer.ranks if board.player_id(i)}
        if not players:
            continue
        current = project(observed, board, players=players)
        timeline = ()
        if (reader is not None
                and board.source in (event.source, 'haneoka_archive')
                and getattr(board, 'provider', None) in (None, event.provider or 'official')):
            timeline = reader.read(event, song, players=players, deadline=deadline, profile_stamp=observed)
            if board.source == "haneoka":
                enriched = _attach_profiles(board, current, timeline)
                if song is None:
                    total = enriched
                else:
                    boards[answer.boards.index(board)] = enriched
        end = song.effective_end_ms if song else event.end_ms
        stats = board_changes(timeline, current, event.server, end=end or event.end_ms,
                              score_limit=answer.score_display_limit if song else None)
        changes.append((song.challenge_id if song else 'total', stats))
    if not any(board.score(i) is not None for board in visible for i in answer.ranks):
        return replace(answer, status='data_unavailable',
                       message=f'{REGIONS[event.server].label} · {event.title}\n' +
                       ('\n'.join(missing) or '所选名次暂无可用分数。'))
    return replace(answer, movements=tuple(changes), missing=tuple(dict.fromkeys(missing)),
                   total=total, boards=tuple(boards))


def _execute_cutoff(request: CutoffRequest, repository, archive) -> CutoffAnswer:
    if request.error:
        return CutoffAnswer(request, message=request.error, status=request.code)
    if request.server not in SERVERS:
        return CutoffAnswer(request, message="未知服务器。" + HELP, status="invalid_arguments")
    source = repository.event_cutoffs
    deadline = source.deadline()
    historical = bool(request.event_id or request.event_name or request.periods or request.dates)
    event = None
    current_error = None
    saved_song_ids = ()
    allow_total = True
    if request.lock_event:
        try:
            current = source.event(request.server, deadline)
        except SourceError as exc:
            current_error = exc
        else:
            if current.server == request.server and current.event_id == request.event_id and not current.stale:
                event = current
                historical = False
    try:
        if historical:
            match = _historical_event(request, repository, archive, deadline)
            if isinstance(match, CutoffAnswer):
                if match.status != 'success' and current_error and current_error.code != 'not_found':
                    return replace(match, message='暂时无法确认当前活动。' + match.message)
                return match
            event, saved_song_ids, allow_total, archive = match
        elif event is None:
            event = source.event(request.server, deadline)
    except SourceError as exc:
        if historical:
            return CutoffAnswer(request, message='历史库暂不可用或活动身份冲突，未改查当前活动。', status='data_unavailable')
        message = {'not_found': '该服务器当前没有可用活动。', 'pending': '活动观测尚未就绪，请稍后重试。',
                   'rate_limited': '来源限流，请稍后重试。'}.get(exc.code, '该服务器的活动信息暂不可用，请稍后重试。')
        return CutoffAnswer(request, message=REGIONS[request.server].label + "：" + message,
                            status=exc.code if exc.code in {'not_found', 'pending', 'rate_limited'} else 'data_unavailable')
    answer = _cutoff_for_event(request, source, event, deadline, historical, saved_song_ids, allow_total, archive)
    captured = replace(answer, historical_result=historical,
                       score_display_limit=getattr(source, 'score_display_limit', 30_000_000))
    return _with_movements(captured, source, deadline)


def _cutoff_for_event(request, source, event, deadline, historical, saved_song_ids, allow_total, archive):
    if event.server != request.server or (request.event_id and event.event_id != request.event_id):
        return CutoffAnswer(request, message='活动身份不一致，请稍后重试。', status='data_unavailable')
    # A tracker installation can use the legacy score-only timeline independently.
    # Only a configured official archive supplies full per-player records.
    reader = (getattr(source, 'player_observations', None)
              if getattr(source.history, 'active', None) == 'haneoka' else None)
    archived = historical and reader is not None and archive is not None and event.source == 'haneoka'
    songs = event.songs
    rules = event_ranking_format(event)
    totals = getattr(source,'total_rankings',None)
    total = None
    total_history = HistoryView()
    total_status = rules.total_status
    if historical and not allow_total and rules.total_enabled is not False:
        total_status = '未找到可核对身份的综合榜历史。'
    include_total = allow_total and request.board_scope != 'song'
    try_unknown = historical or request.board_scope == 'total' or event.source == 'tracker'
    if include_total and totals is not None and (rules.total_enabled is True or rules.total_enabled is None and try_unknown):
        if historical or totals.connected:
            stop = thread_cancel_event.get()

            def should_stop():
                return (stop is not None and stop.is_set()) or source.monotonic() >= deadline

            total_status = '综合榜来源或历史暂不可用，单曲榜单独查询。'
            try:
                total_deadline = deadline
                if (not historical and event.source == 'haneoka' and request.board_scope == 'all'
                        and any(s.enabled and s.collect_status in {'collecting', 'finalizing', 'archived'} for s in songs)):
                    now = source.monotonic()
                    total_deadline = now + max(0, deadline - now) / 2
                total = (totals.history.latest(event, should_stop=should_stop)
                         if historical else totals.capture(event, total_deadline))
                if total is None and not historical:
                    total_status = totals.unavailable_status(event)
                if reader is None and request.mode in {'trend', 'discrete'}:
                    total_history = totals.history.read(event, request.ranks or NODES, should_stop=should_stop)
                if total is not None and not any(s is not None for s in total.scores) and not total_history.points:
                    total_status=total.status
                    total=None
            except SourceError as exc:
                total_status = ('综合榜历史查询达到时间预算，请稍后重试。' if exc.code == 'total_history_interrupted'
                                else '综合榜历史暂不可用。' if historical else '综合榜活动身份或快照暂不可用。')
            if stop is not None and stop.is_set():
                return CutoffAnswer(request, event, status='data_unavailable')
    if (archived and request.board_scope != 'song' and total is None and rules.total_enabled is not False):
        total = reader.latest_board(event, None, deadline)
    no_songs = not songs or (not historical and all(
        not song.enabled or song.collect_status == 'disabled' for song in songs))
    # Optional history must not use the time needed to fetch current song boards.
    boards = None
    if not no_songs and request.board_scope != 'total':
        try:
            if historical:
                def latest(song):
                    if song.challenge_id in saved_song_ids:
                        local = source.history.latest(event, song)
                        if local.has_values or not archived:
                            return local
                    if archived:
                        saved = reader.latest_board(event, song, deadline)
                        if saved:
                            return saved
                    return BoardSnapshot(song, source=event.source, status='未采集或无法核对该曲的历史')

                boards = tuple(latest(song) for song in songs)
            else:
                boards = source.boards(event, songs, deadline)
            if (len(boards) != len(songs)
                    or any((b.song.challenge_id, b.song.music_id) != (song.challenge_id, song.music_id)
                           or b.game_region and b.game_region != event.server
                           for b, song in zip(boards, songs))):
                return CutoffAnswer(request, event, message='单曲榜与所查活动或区服不一致。', status='data_unavailable')
        except SourceError:
            # Still allow the total and its history to stand on their own.
            boards = None
    if (archive is not None and rules.total_enabled is not False and request.board_scope != 'song'
            and (reader is None or total is None)):
        ranks = (request.ranks or NODES) if request.mode in {'trend', 'discrete'} else ()
        try:
            total, total_history = archive.fill(event, ranks, total, total_history,
                                                historical=historical, deadline=deadline,
                                                overview=request.mode == 'trend')
        except SourceError as exc:
            warning = _archive_error(exc)
            if exc.code == 'total_disabled' and total is None and rules.total_enabled is None:
                event = replace(event, total_ranking_enabled=False)
                rules = event_ranking_format(event)
            if total is None:
                if historical or exc.code == 'total_disabled':
                    total_status = warning
                else:
                    total_status = ' '.join(filter(None, (total_status, warning)))
            elif exc.code != 'not_found':
                total_history = replace(total_history, warning=' '.join(filter(None, (total_history.warning, warning))))
        stop = thread_cancel_event.get()
        if stop is not None and stop.is_set():
            return CutoffAnswer(request, event, status='data_unavailable')
    if no_songs and rules.total_enabled is False:
        activity = event.event_id if event.server == 'jp' else 'hk' if event.server == 'tw' else event.server
        message = (f'{REGIONS[event.server].label} · {event.title}\n'
                   f'本活动没有挑战歌曲榜。{rules.total_status}\n'
                   f'查看活动内容请用 /查活动 {activity}')
        return CutoffAnswer(request, event, message=message, status='empty')
    if request.board_scope == 'total':
        if total is not None:
            return CutoffAnswer(request,event,total=total,total_history=total_history,
                                status='success' if total.scores or total_history.points else 'data_unavailable')
        return CutoffAnswer(request, event, message=f'{REGIONS[event.server].label} · {event.title}\n' + total_status,
                            status='empty' if rules.total_enabled is False else 'data_unavailable')
    if no_songs:
        if total is not None:
            return CutoffAnswer(request,event,total=total,total_history=total_history,
                                status='success' if total.scores or total_history.points else 'data_unavailable')
        if request.board_scope != 'song' and rules.total_enabled is not False:
            return CutoffAnswer(request, event, message=total_status, status='data_unavailable')
        return CutoffAnswer(request, event, message="本活动没有挑战歌曲榜。", status="empty")
    if boards is None:
        if total is not None and (total_history.points or any(total.score(rank) is not None for rank in request.ranks or NODES)):
            return CutoffAnswer(request, event, total=total, total_history=total_history, status='success',
                                 missing=tuple(f'{s.title}  取数失败' for s in songs))
        return CutoffAnswer(request, event, message='历史库暂不可用，未改查当前活动。' if historical else '单曲榜暂时取数失败，请稍后重试。', status='data_unavailable')
    histories = ()
    ranks=request.ranks or NODES
    history_ranks = ranks if reader is None and request.mode in {'trend', 'discrete'} else ()
    if history_ranks:
        views = []
        for board in boards:
            if historical and board.song.challenge_id not in saved_song_ids:
                view = HistoryView()
            elif not source.history:
                view = HistoryView(warning="历史记录未配置；当前值仍可查询。")
            elif hasattr(source.history, 'read_board'):
                view = source.history.read_board(event, board, history_ranks)
            elif board.provider is not None:
                view = HistoryView(warning='当前provider与旧历史未建立隔离映射，暂不拼接曲线。')
            else:
                view = source.history.read(event, board.song, history_ranks)
            views.append((board.song.challenge_id, view))
        histories = tuple(views)
        if historical:
            histories = tuple((key, replace(view, warning=view.warning.replace('当前值', '最近一次有效观测')
                                            .replace('当前榜线仍可查询', '最近一次有效观测单独显示'))) for key, view in histories)
    has_total = total is not None and (any(v is not None for v in total.scores) or total_history.points)
    answer = CutoffAnswer(request, event, boards, status="success" if any(b.has_values for b in boards) or has_total else "data_unavailable",
                          histories=histories,history_ranks=history_ranks,total=total,total_history=total_history,total_status=total_status)
    selected = ((total,) if total is not None else ()) + boards
    if historical and not any(b.score(r) is not None for b in selected for r in ranks):
        if history_ranks and any(line.points for b in selected for plot in answer.timeline(b)[1]
                                 for line in plot.lines):
            return replace(answer, status='success')
        details = tuple(dict.fromkeys(n for b in boards for n in (b.song.title + '：' + b.status, *b.notes)))
        return CutoffAnswer(request, event, message='所选排名暂无有效历史分数。\n' + '\n'.join(details),
                            status='data_unavailable')
    # A real saved history remains useful during an outage. With no current
    # values or history, avoid sending several empty trend/table images.
    if not historical and total is None and not any(b.has_values for b in boards) and not any(view.points for _, view in histories):
        details = tuple(dict.fromkeys(b.status for b in boards))
        return replace(answer, message=f'{REGIONS[event.server].label} · {event.title}\n'
                       + '本期所选单曲榜暂无可用分数，请稍后重试。\n'
                       + '\n'.join((*answer.ranking_notes, *details)))
    return answer
