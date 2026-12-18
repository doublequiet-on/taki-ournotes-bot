# L3
# Input: 用户问题、SongRepository、能力目录、请求器、额度／指标对象及时间策略。
# Output: run 返回 AgentOutcome，包含文本、QueryResult／CommandResult／TerminalOutcome 载荷及 AgentState。
# Pos: Query / Natural 的有界查询编排与终态处理；见 L2-2.md。
# Effects/Dependencies: 维护内存计划／终态缓存与状态，持久预占额度、写匿名指标及进程内计数；受控调用 AI，本地路径也可经别名与 Data 发生文件／网络 I/O。

"""Bounded action/observation state machine for natural-language queries."""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from dataclasses import dataclass, replace
from enum import Enum
from threading import RLock
from time import monotonic
from typing import Callable

from ..ai_client import AIClientError, AIInvalidResponse, ModelResponse
from .ai_quota import DailyQuota, QuotaUnavailable
from ..commands import PAGE_SIZE, CommandResult, handle_command, is_watch_command, resolve_command, split_commands
from ..data import SongRepository
from ..domain.regions import CURRENT_REGION, RANKING_HEADS, natural_arguments
from ..query.entity_lexicon import alias_version, find_anchor, mentions_outside_catalog
from .local_query import is_explicit_empty_subject_query, parse_local_query
from .query_capabilities import CAPABILITIES, Capability, capability_for_spec, local_route, route_prompt
from .query_debug import QUERY_DEBUG_COUNTERS
from .query_metrics import QueryMetrics
from .query_validation import (
    AMBIGUOUS_ENTITY,
    UNKNOWN_ENTITY,
    UNSUPPORTED,
    OutcomeCode,
    ValidationResult,
    message_for,
    validate_capability_action,
    validate_route,
)
from ..structured_query import QueryResult, QuerySpec, answer_for
from ..domain.query_policy import (CURRENT_POLICY, CURRENT_QUERY_SCOPE, CURRENT_MODEL_START,
                                  CURRENT_EXECUTION_CHECK, CURRENT_CONTENT_DEADLINE)


MAX_MODEL_CALLS = 3
MAX_TOOL_EXECUTIONS = 2
MAX_REPAIRS = 1
MAX_STEPS = 5
TOTAL_BUDGET_SECONDS = 18.0
TERMINAL_CACHE_TTL_SECONDS = 300.0
CACHE_CAPACITY = 128

_DIRECT_COMMAND = re.compile(
    r"^[/／]?(?:查竞技场|查活动|查卡池|查角色|查曲|查谱面|查谱|查卡|查角色卡|查卡面|查留影卡面|查留影卡|查支援卡面|查SNAP卡面|查SNAP|SNAP|查支援卡|支援卡|song|chart|card|support)(?:\s+|$)", re.I,
)
_UNSUPPORTED_TERMS = re.compile(
    r"推荐|最强|排行|攻略|预测|档线|代练|代肝|账号|抽卡建议|编成|怎么打|如何打|"
    r"哪个好|哪个更好|比较强弱"
)


def is_ai_request(content: str) -> bool:
    cleaned = re.sub(r"<@!?\w+>", "", content).strip()
    return bool(re.match(r"^[/／]?(?:查|问|ask)(?:\s|$)", cleaned, re.I))


def query_text(content: str) -> str:
    cleaned = re.sub(r"<@!?\w+>", "", content).strip()
    return re.sub(r"^[/／]?(?:查|问|ask)(?:\s+|$)", "", cleaned, flags=re.I).strip()


@dataclass(frozen=True)
class RouteAction:
    capability_id: str


@dataclass(frozen=True)
class CallToolAction:
    capability_id: str
    payload: dict


@dataclass(frozen=True)
class AskClarificationAction:
    code: OutcomeCode


@dataclass(frozen=True)
class RejectAction:
    code: OutcomeCode


AgentAction = RouteAction | CallToolAction | AskClarificationAction | RejectAction


class ObservationCode(str, Enum):
    SUCCESS = "SUCCESS"
    EMPTY = "EMPTY"
    AMBIGUOUS = "AMBIGUOUS"
    INVALID_ARGUMENTS = "INVALID_ARGUMENTS"
    DATA_UNAVAILABLE = "DATA_UNAVAILABLE"
    TEMPORARY_FAILURE = "TEMPORARY_FAILURE"


@dataclass(frozen=True)
class Observation:
    code: ObservationCode
    invalid_fields: tuple[str, ...] = ()
    allowed: tuple[str, ...] = ()


@dataclass
class AgentState:
    question: str
    started_at: float
    deadline: float
    capability_id: str | None = None
    current_spec: QuerySpec | None = None
    model_calls: int = 0
    tool_executions: int = 0
    steps: int = 0
    repairs: int = 0
    last_action: AgentAction | None = None
    last_observation: Observation | None = None
    final_code: OutcomeCode | None = None
    processing_route: str = "local"
    local_parsed: bool = False
    natural_mode: str = 'model'
    parse_origin: str = 'local'
    expires_at: float = 0


@dataclass(frozen=True)
class TerminalOutcome:
    code: OutcomeCode
    message: str


@dataclass(frozen=True)
class AgentOutcome:
    text: str
    payload: QueryResult | CommandResult | TerminalOutcome
    state: AgentState

    @property
    def result(self) -> QueryResult | CommandResult | None:
        return None if isinstance(self.payload, TerminalOutcome) else self.payload

    @property
    def code(self) -> OutcomeCode:
        return self.state.final_code or OutcomeCode.TEMPORARY_FAILURE


@dataclass(frozen=True)
class CachedOutcome:
    kind: str
    code: OutcomeCode
    spec: QuerySpec | None = None
    command: str | None = None
    message: str | None = None
    expires_at: float | None = None
    origin: str = 'unknown'


ModelRequester = Callable[[str, str, float], ModelResponse | dict]


@dataclass(frozen=True)
class DeferredModel:
    """Local resolution completed; application schedules model work outside QueryGate."""
    state: AgentState
    tracked: bool


class QueryAgent:
    def __init__(self, *, ai_enabled: bool, daily_limit: int, quota: DailyQuota,
                 metrics: QueryMetrics, requester: ModelRequester,
                 clock: Callable[[], float] = monotonic) -> None:
        self.ai_enabled = ai_enabled
        self.daily_limit = daily_limit
        self.quota = quota
        self.metrics = metrics
        self.requester = requester
        self.clock = clock
        self._lock = RLock()
        self._cache: OrderedDict[tuple[str, str], CachedOutcome] = OrderedDict()
        self._states: OrderedDict[tuple, AgentState] = OrderedDict()
        self._cache_source: tuple[object, ...] | None = None

    @staticmethod
    def _source(repository: SongRepository) -> tuple[object, ...]:
        return (
            getattr(repository, "data_source", "yume"), repository.metadata.get("data_version"),
            repository.metadata.get("cached_at"), len(repository.songs), len(repository.cards),
            len(repository.support_cards), int(repository.member_skill_index_ready()), alias_version(),
            (repository.song_traits.saved or {}).get("fetched_at"), repository.song_traits.stale,
        )

    def _sync_cache(self, repository: SongRepository) -> None:
        source = self._source(repository)
        with self._lock:
            if source != self._cache_source:
                self._cache.clear()
                self._states.clear()
                self._cache_source = source

    def _cache_get(self, question: str) -> CachedOutcome | None:
        if CURRENT_QUERY_SCOPE.get() is not None:
            return None  # No context-dependent plan cache in the first chat contract.
        key = CURRENT_REGION.get().code, question
        now = self.clock()
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and cached.expires_at is not None and cached.expires_at <= now:
                del self._cache[key]
                return None
            if cached is not None:
                if CURRENT_POLICY.get().natural_query != 'model' and cached.origin != 'local':
                    return None
                self._cache.move_to_end(key)
            return cached

    def _cache_put(self, question: str, cached: CachedOutcome) -> None:
        if CURRENT_QUERY_SCOPE.get() is not None:
            return
        cached = replace(cached, expires_at=min(cached.expires_at or self.clock()+600, self.clock()+600))
        key = CURRENT_REGION.get().code, question
        with self._lock:
            self._cache[key] = cached
            self._cache.move_to_end(key)
            if len(self._cache) > CACHE_CAPACITY:
                self._cache.popitem(last=False)

    def _remember_state(self, state: AgentState) -> None:
        key = (CURRENT_QUERY_SCOPE.get(), CURRENT_POLICY.get().haneoka_unpublished,
               CURRENT_REGION.get().code, state.question)
        with self._lock:
            if self.clock() >= (state.expires_at or state.started_at + 600):
                return
            self._states[key] = state
            self._states.move_to_end(key)
            if len(self._states) > CACHE_CAPACITY:
                self._states.popitem(last=False)

    def command_for(self, content: str) -> str | None:
        if not is_ai_request(content):
            return None
        cached = self._cache_get(query_text(content))
        if cached is None:
            return None
        if cached.spec is not None:
            return cached.spec.command_label()
        return cached.command

    def spec_for(self, content: str) -> QuerySpec | None:
        if not is_ai_request(content):
            return None
        cached = self._cache_get(query_text(content))
        return cached.spec if cached is not None else None

    def state_for(self, content: str) -> AgentState | None:
        if not is_ai_request(content):
            return None
        with self._lock:
            self.sweep()
            return self._states.get((CURRENT_QUERY_SCOPE.get(), CURRENT_POLICY.get().haneoka_unpublished,
                                     CURRENT_REGION.get().code, query_text(content)))

    def sweep(self):
        """Owner calls periodically, also used on reads; no access extends deadlines."""
        now = self.clock()
        with self._lock:
            for key, cached in list(self._cache.items()):
                if cached.expires_at is None or cached.expires_at <= now:
                    self._cache.pop(key, None)
            for key, state in list(self._states.items()):
                if (state.expires_at or state.started_at + 600) <= now:
                    self._states.pop(key, None)

    def outcome_code_for(self, content: str) -> OutcomeCode | None:
        state = self.state_for(content)
        return state.final_code if state is not None else None

    def run(self, content: str, repository: SongRepository, *, defer_model=False, native=False):
        self.sweep()
        outcome = self._run(content, repository, defer_model=defer_model, native=native)
        if isinstance(outcome, DeferredModel):
            return outcome
        return self.record_outcome(outcome, is_ai_request(content))

    def record_outcome(self, outcome, tracked):
        if tracked:
            # One returned outcome per request, including cache re-execution.
            # Request/token counters below describe work, not final outcomes.
            state, code = outcome.state, outcome.code
            if code == OutcomeCode.INVALID_ARGUMENTS:
                state.local_parsed = False
            changes = {"outcome_" + code.value: 1, "route_" + state.processing_route: 1}
            if state.processing_route == "local":
                changes["local_handled"] = 1
                if state.local_parsed:
                    changes["local_parsed"] = 1
                else:
                    changes["local_terminal_reject"] = 1
                if code == OutcomeCode.SUCCESS:
                    changes["local_success"] = 1
            elif state.processing_route == "cache":
                changes["cache_hit_success" if code == OutcomeCode.SUCCESS else "cache_hit_terminal"] = 1
            else:
                changes["ai_" + code.value] = 1
            self.metrics.increment_many(changes)
        return outcome

    def _run(self, content: str, repository: SongRepository, *, defer_model=False, native=False):
        question = query_text(content)
        tracked = is_ai_request(content)
        started = self.clock()
        state = AgentState(question, started, started + TOTAL_BUDGET_SECONDS,
                           natural_mode=CURRENT_POLICY.get().natural_query)
        state.expires_at = min(started+600, CURRENT_CONTENT_DEADLINE.get() or started+600)
        if tracked:
            self.metrics.increment("ask_total")
        if state.natural_mode == 'off':
            return self._finish_terminal(state, OutcomeCode.NOT_CONFIGURED,
                '本群已关闭 /问；仍可使用 /查曲、/查卡 等直接指令。', cache=False)
        self._sync_cache(repository)

        if not question or len(question) > (500 if native else 100):
            return self._finish_terminal(
                state, OutcomeCode.INVALID_ARGUMENTS,
                '用法：/问 <问题>，最多 ' + ('500' if native else '100') + ' 字。',
                cache=False,
            )

        from ..query.continuation import parse_operation, MISSING
        if parse_operation("/问 " + question) is not None:
            return self._finish_terminal(state, OutcomeCode.INVALID_ARGUMENTS, MISSING,
                                         cache=False)

        if re.search(r"分数表|效率|每分钟得分|(?<![A-Za-z0-9_])meta(?![A-Za-z0-9_])", question, re.I):
            return self._finish_terminal(state, OutcomeCode.UNSUPPORTED, UNSUPPORTED,
                                         cache=False)

        # Explicit commands inside /问 share joined syntax with direct rankings.
        # Dispatch watch and Arena before the generic event-cutoff marker.
        from .on_query import public_information_command
        watch = False
        if question.lstrip("/／").startswith(tuple(RANKING_HEADS)):
            commands = split_commands(question)
            words = commands[0].split(None, 2) if len(commands) == 1 else []
            if words and words[0] in RANKING_HEADS:
                question = commands[0]
                watch = len(words) > 1 and is_watch_command(words[0], words[1])
        public_command = question if watch else public_information_command(question)
        if public_command is not None:
            selected = resolve_command(public_command, repository, apply_ranking_region=False)
            text = handle_command(public_command, repository, resolved=selected) or UNSUPPORTED
            state.final_code = self._command_code(selected)
            state.local_parsed = selected is not None and state.final_code != OutcomeCode.INVALID_ARGUMENTS
            self._remember_state(state)
            return AgentOutcome(text, selected, state)

        # Cutoffs are live source snapshots: bypass stale plan/terminal caches and AI quotas.
        from ..query.event_cutoff_query import parse_natural_cutoff
        cutoff = parse_natural_cutoff(question)
        if cutoff is not None:
            state.local_parsed = not cutoff.error
            outcome = self._execute_spec(state, QuerySpec("event_cutoff", cutoff_request=cutoff), repository)
            self._remember_state(state)
            return outcome

        # Keep the original question for model grounding and history. Only
        # remove a selector after the backend has selected its matching view.
        if tracked and CURRENT_QUERY_SCOPE.get() is not None:
            selected_region, local_content = natural_arguments(content)
            if selected_region == CURRENT_REGION.get():
                question = query_text(local_content)
        from .on_query import decimal_song_question
        from ..query.song_conditions import INTEGER_LEVEL_HINT
        if decimal_song_question(question, repository):
            return self._finish_terminal(state, OutcomeCode.INVALID_ARGUMENTS, INTEGER_LEVEL_HINT, cache=False)

        from ..domain.meta_query import MetaError
        from ..query.song_metrics import parse_meta_question
        try:
            meta = parse_meta_question(question, repository)
        except MetaError as exc:
            if native and state.natural_mode == 'model' and exc.status == 'invalid_argument':
                return DeferredModel(state, tracked)
            code = OutcomeCode.UNSUPPORTED if exc.status == 'unsupported_field' else OutcomeCode.INVALID_ARGUMENTS
            return self._finish_terminal(state, code, str(exc), cache=False)
        if meta is not None:
            state.local_parsed = True
            outcome = self._execute_spec(state, QuerySpec('song_meta', meta_request=meta, display_name=question), repository)
            self._remember_state(state)
            return outcome

        from ..query.field_query import parse_field_question
        field = parse_field_question(question, repository)
        if isinstance(field, str):
            return self._finish_terminal(state, self._message_code(field), field, cache=False)
        if field is not None:
            state.local_parsed = True
            outcome = self._execute_spec(state, field, repository)
            self._remember_state(state)
            return outcome

        cached = self._cache_get(question)
        if cached is not None and not (native and state.natural_mode == 'model'
                                      and cached.code == OutcomeCode.UNKNOWN_ENTITY
                                      and mentions_outside_catalog(question)):
            return self._from_cache(state, cached, repository)

        if mentions_outside_catalog(question):
            if native and state.natural_mode == 'model':
                return DeferredModel(state, tracked)  # May be a subjective comparison, not an ON entity lookup.
            return self._finish_terminal(
                state, OutcomeCode.UNKNOWN_ENTITY, UNKNOWN_ENTITY,
                cache=True,
            )
        if _UNSUPPORTED_TERMS.search(question) and not native:
            return self._finish_terminal(
                state, OutcomeCode.UNSUPPORTED, UNSUPPORTED,
                cache=True,
            )
        from .on_query import information_command
        command = question if _DIRECT_COMMAND.match(question) else information_command(question, repository)
        if command is not None:
            selected = resolve_command(command, repository, direct_song_keywords=False,
                                       calendar_lookup=not _DIRECT_COMMAND.match(question))
            text = handle_command(command, repository, resolved=selected) or UNSUPPORTED
            state.final_code = self._command_code(selected)
            state.local_parsed = selected is not None and state.final_code != OutcomeCode.INVALID_ARGUMENTS
            self._cache_put(question, CachedOutcome(
                "command", state.final_code, command=command, origin='local',
            ))
            self._remember_state(state)
            return AgentOutcome(text, selected, state)

        local = parse_local_query(question, repository)
        if isinstance(local, str):
            code = self._message_code(local)
            return self._finish_terminal(
                state, code, local, cache=True,
            )
        if local is not None:
            state.local_parsed = True
            outcome = self._execute_spec(state, local, repository)
            self._cache_spec(question, local, outcome.code)
            self._remember_state(state)
            return outcome

        if (not self.ai_enabled and not native) or state.natural_mode != 'model':
            return self._finish_terminal(
                state, OutcomeCode.NOT_CONFIGURED,
                ('本群 /问 仅允许本地解析，请使用明确条件或直接指令。' if state.natural_mode == 'local'
                 else "自然语言查询尚未配置 AI；请用 /查曲、/查谱面、/查卡 或 /查留影卡。"),
                cache=False,
            )

        if defer_model or native:
            return DeferredModel(state, tracked)
        return self.run_model(state, repository, tracked)

    def resume(self, deferred, repository):
        state = deferred.state
        if self.clock() >= (state.expires_at or state.started_at + 600):
            return self._finish_terminal(state, OutcomeCode.TEMPORARY_FAILURE, '上次请求已过期，请重新查询。', cache=False)
        state.deadline = self.clock() + 30
        return self.record_outcome(self.run_model(state, repository, deferred.tracked), deferred.tracked)

    def run_model(self, state, repository, tracked):
        question = state.question
        state.processing_route = "model"
        state.parse_origin = 'model'
        capability_id = local_route(question)
        prefetched = None
        if capability_id is None:
            data, terminal = self._model_data(
                state, question, route_prompt(), "ai_route_requested", tracked,
            )
            if terminal is not None:
                return self._finish_model_terminal(state, terminal)
            assert data is not None
            routed = validate_route(data)
            if routed.capability_id is None:
                state.last_action = RejectAction(routed.code)
                return self._finish_terminal(
                    state, routed.code, message_for(routed.code),
                    cache=self._cacheable(routed.code),
                )
            action = RouteAction(routed.capability_id)
            state.last_action = action
            state.capability_id = action.capability_id
            capability_id = action.capability_id
            prefetched = routed.prefetched
        else:
            state.capability_id = capability_id
            state.last_action = RouteAction(capability_id)

        capability = CAPABILITIES[capability_id]
        evidence = self._evidence(capability, question, repository)
        if prefetched is None:
            data, terminal = self._model_data(
                state, question, capability.prompt(evidence=evidence),
                "ai_parse_requested", tracked,
            )
            if terminal is not None:
                return self._finish_model_terminal(state, terminal)
            assert data is not None
        else:
            data = prefetched

        allow_empty_subject = is_explicit_empty_subject_query(
            question, capability.intent, repository,
        )
        while True:
            state.last_action = CallToolAction(capability.id, data)
            validated = validate_capability_action(
                data, capability, question, repository,
                allow_empty_subject=allow_empty_subject,
            )
            if validated.spec is None:
                observation = self._validation_observation(validated)
                state.last_observation = observation
                if validated.repairable and self._can_repair(state):
                    data, terminal = self._repair(
                        state, question, capability, evidence, observation, tracked,
                    )
                    if terminal is not None:
                        return self._finish_model_terminal(state, terminal)
                    assert data is not None
                    continue
                action: AgentAction
                if validated.code == OutcomeCode.AMBIGUOUS:
                    action = AskClarificationAction(validated.code)
                else:
                    action = RejectAction(validated.code)
                state.last_action = action
                return self._finish_terminal(
                    state, validated.code, message_for(validated.code),
                    cache=self._cacheable(validated.code),
                )

            state.current_spec = validated.spec
            try:
                outcome = self._execute_spec(state, validated.spec, repository)
            except ValueError:
                observation = Observation(
                    ObservationCode.INVALID_ARGUMENTS, ("arguments",),
                    capability.allowed_parameters,
                )
                state.last_observation = observation
                if self._can_repair(state):
                    data, terminal = self._repair(
                        state, question, capability, evidence, observation, tracked,
                    )
                    if terminal is not None:
                        return self._finish_model_terminal(state, terminal)
                    assert data is not None
                    continue
                return self._finish_terminal(
                    state, OutcomeCode.INVALID_ARGUMENTS, UNSUPPORTED,
                    cache=True,
                )
            except (OSError, KeyError, TypeError, IndexError):
                state.last_observation = Observation(ObservationCode.TEMPORARY_FAILURE)
                return self._finish_terminal(
                    state, OutcomeCode.TEMPORARY_FAILURE,
                    "自然语言解析暂不可用；请直接使用 /查曲、/查谱面、/查卡 或 /查留影卡。",
                    cache=False,
                )

            self._cache_spec(question, validated.spec, outcome.code, origin='model')
            self._remember_state(state)
            if (outcome.code == OutcomeCode.SUCCESS
                    and self._has_useful_result(outcome.payload)):
                QUERY_DEBUG_COUNTERS.record_useful_query()
            return outcome

    @staticmethod
    def _command_code(selected):
        if selected is None:
            return OutcomeCode.UNSUPPORTED
        if selected.status in {'pending', 'rate_limited'}:
            return OutcomeCode.TEMPORARY_FAILURE
        if selected.status == 'invalid_source':
            return OutcomeCode.DATA_UNAVAILABLE
        if selected.status == 'not_found':
            return OutcomeCode.UNKNOWN_ENTITY
        # Arena can return usable standings without a comparison history.
        if selected.status in {'partial', 'no_history'} and isinstance(selected, CommandResult):
            return OutcomeCode.SUCCESS if selected.info and selected.info.views else OutcomeCode.EMPTY
        # Information executors use no_results for a valid empty catalog query.
        return OutcomeCode.EMPTY if selected.status == "no_results" else OutcomeCode(selected.status)

    def _from_cache(self, state: AgentState, cached: CachedOutcome,
                    repository: SongRepository) -> AgentOutcome:
        state.processing_route = "cache"
        state.parse_origin = cached.origin
        if cached.kind == "terminal":
            return self._finish_terminal(
                state, cached.code, cached.message or UNSUPPORTED,
                cache=False,
            )
        if cached.spec is not None:
            outcome = self._execute_spec(state, cached.spec, repository)
            self._remember_state(state)
            return outcome
        assert cached.command is not None
        selected = resolve_command(cached.command, repository, direct_song_keywords=False,
                                   calendar_lookup=not _DIRECT_COMMAND.match(state.question))
        state.final_code = self._command_code(selected)
        self._remember_state(state)
        return AgentOutcome(
            handle_command(cached.command, repository, resolved=selected) or UNSUPPORTED,
            selected, state,
        )

    def _model_data(self, state: AgentState, question: str, prompt: str, metric: str,
                    tracked: bool) -> tuple[dict | None, TerminalOutcome | None]:
        if state.natural_mode != 'model':
            return None, TerminalOutcome(OutcomeCode.NOT_CONFIGURED, '当前策略不允许模型解析。')
        remaining = state.deadline - self.clock()
        maximum = 2 if CURRENT_QUERY_SCOPE.get() is not None else MAX_MODEL_CALLS
        if (remaining <= 0 or state.model_calls >= maximum
                or state.steps >= MAX_STEPS):
            return None, TerminalOutcome(
                OutcomeCode.TEMPORARY_FAILURE,
                "自然语言解析暂不可用；请直接使用 /查曲、/查谱面、/查卡 或 /查留影卡。",
            )
        start = CURRENT_MODEL_START.get()
        try:
            grant = start() if start is not None else None
        except AIClientError:
            return None, TerminalOutcome(OutcomeCode.NOT_CONFIGURED, '当前执行许可不可用；请稍后重新查询。')
        try:
            available = self.quota.reserve(self.daily_limit)
        except QuotaUnavailable:
            return None, TerminalOutcome(
                OutcomeCode.QUOTA_UNAVAILABLE,
                "AI 额度记录不可用；仍可使用 /查曲、/查谱面、/查卡、/查留影卡及常见技能问法。请联系管理员检查额度文件。",
            )
        if not available:
            if tracked:
                self.metrics.increment("quota_exhausted")
            return None, TerminalOutcome(
                OutcomeCode.QUOTA_EXHAUSTED,
                "今日自然语言查询额度已用完；仍可使用 /查曲、/查谱面、/查卡、/查留影卡及常见技能问法。",
            )
        state.model_calls += 1
        state.steps += 1
        if tracked:
            self.metrics.increment(metric)
        try:
            if grant is not None: grant()
            remaining = state.deadline - self.clock()
            if remaining <= 0: raise AIClientError('execution_timeout')
            response = self.requester(question, prompt, min(12.0, remaining))
        except AIInvalidResponse:
            return None, TerminalOutcome(OutcomeCode.INVALID_OUTPUT, UNSUPPORTED)
        except (AIClientError, OSError, ValueError, KeyError, TypeError, IndexError):
            if tracked:
                self.metrics.increment("ai_provider_error")
            return None, TerminalOutcome(
                OutcomeCode.TEMPORARY_FAILURE,
                "自然语言解析暂不可用；请直接使用 /查曲、/查谱面、/查卡 或 /查留影卡。",
            )
        if isinstance(response, ModelResponse):
            if tracked and response.usage:
                self.metrics.increment_many({
                    "ai_" + key: value for key, value in response.usage.items()
                })
            data = response.data
        else:
            data = response
        active = CURRENT_EXECUTION_CHECK.get()
        if active is not None and not active():
            return None, TerminalOutcome(OutcomeCode.TEMPORARY_FAILURE, '请求已结束，请重新查询。')
        if not isinstance(data, dict):
            return None, TerminalOutcome(OutcomeCode.INVALID_OUTPUT, UNSUPPORTED)
        QUERY_DEBUG_COUNTERS.record_api_success()
        return data, None

    def _repair(self, state: AgentState, question: str, capability: Capability,
                evidence: tuple[str, ...], observation: Observation,
                tracked: bool) -> tuple[dict | None, TerminalOutcome | None]:
        state.repairs += 1
        summary = json.dumps({
            "code": observation.code.value,
            "invalid_fields": list(observation.invalid_fields),
            "allowed": list(observation.allowed),
        }, ensure_ascii=False, separators=(",", ":"))
        prompt = (
            capability.prompt(evidence=evidence)
            + "\n上一次结构化参数校验失败。只根据以下 Observation 修正参数一次；"
              "不得删除用户条件、替换实体或扩大范围：\n" + summary
        )
        return self._model_data(
            state, question, prompt, "ai_repair_requested", tracked,
        )

    @staticmethod
    def _evidence(capability: Capability, question: str,
                  repository: SongRepository) -> tuple[str, ...]:
        anchor = find_anchor(
            capability.intent, question, repository,
            explicit_card_ids=capability.intent == "card" and "技能" in question,
        )
        evidence = [f"{anchor.entity.kind}:{anchor.entity.value}"] if anchor.entity else []
        if capability.id == "member_card.search" and "得意" in question:
            from .on_query import parse_on_query
            parsed = parse_on_query(question, repository)
            if isinstance(parsed, QuerySpec) and parsed.card_request is not None:
                evidence.extend("tag:" + str(key) for key in parsed.card_request.filters.tags)
        return tuple(evidence)

    def _execute_spec(self, state: AgentState, spec: QuerySpec,
                      repository: SongRepository) -> AgentOutcome:
        active = CURRENT_EXECUTION_CHECK.get()
        if active is not None and not active():
            raise OSError('request no longer active')
        if (state.tool_executions >= MAX_TOOL_EXECUTIONS or state.steps >= MAX_STEPS
                or self.clock() >= state.deadline):
            raise OSError("agent budget exhausted")
        state.tool_executions += 1
        state.steps += 1
        if spec.field or spec.meta_request is not None:
            from ..structured_query import resolve_query
            result = resolve_query(spec, repository)
        else:
            result = capability_for_spec(spec).executor(spec, repository)
        code = self._result_code(result, repository)
        state.last_observation = Observation(self._observation_code(code))
        state.final_code = code
        return AgentOutcome(answer_for(spec, repository, result=result), result, state)

    def _finish_model_terminal(self, state: AgentState, terminal: TerminalOutcome) -> AgentOutcome:
        return self._finish_terminal(
            state, terminal.code, terminal.message,
            cache=self._cacheable(terminal.code),
        )

    def _finish_terminal(self, state: AgentState, code: OutcomeCode, message: str, *,
                         cache: bool) -> AgentOutcome:
        state.final_code = code
        if cache:
            self._cache_put(state.question, CachedOutcome(
                "terminal", code, message=message,
                expires_at=self.clock() + TERMINAL_CACHE_TTL_SECONDS,
                origin=state.parse_origin,
            ))
        self._remember_state(state)
        terminal = TerminalOutcome(code, message)
        return AgentOutcome(message, terminal, state)

    def _cache_spec(self, question: str, spec: QuerySpec, code: OutcomeCode, *, origin='local') -> None:
        expires = None if code == OutcomeCode.SUCCESS else self.clock() + TERMINAL_CACHE_TTL_SECONDS
        self._cache_put(question, CachedOutcome(
            "spec", code, spec=spec, expires_at=expires, origin=origin,
        ))

    @staticmethod
    def _cacheable(code: OutcomeCode) -> bool:
        return code in {
            OutcomeCode.UNSUPPORTED,
            OutcomeCode.UNKNOWN_ENTITY,
            OutcomeCode.AMBIGUOUS,
            OutcomeCode.INVALID_OUTPUT,
            OutcomeCode.INVALID_ARGUMENTS,
        }

    def _can_repair(self, state: AgentState) -> bool:
        return (CURRENT_QUERY_SCOPE.get() is None and state.repairs < MAX_REPAIRS and state.model_calls < MAX_MODEL_CALLS
                and state.tool_executions < MAX_TOOL_EXECUTIONS
                and state.steps < MAX_STEPS and self.clock() < state.deadline)

    @staticmethod
    def _validation_observation(validated: ValidationResult) -> Observation:
        if validated.code == OutcomeCode.AMBIGUOUS:
            code = ObservationCode.AMBIGUOUS
        else:
            code = ObservationCode.INVALID_ARGUMENTS
        return Observation(code, validated.invalid_fields, validated.allowed)

    @staticmethod
    def _message_code(message: str) -> OutcomeCode:
        if hasattr(message, "status"):
            return OutcomeCode(message.status)
        if message == UNKNOWN_ENTITY:
            return OutcomeCode.UNKNOWN_ENTITY
        if message == AMBIGUOUS_ENTITY or message.startswith("角色名不唯一："):
            return OutcomeCode.AMBIGUOUS
        return OutcomeCode.INVALID_ARGUMENTS

    @staticmethod
    def _result_code(result: QueryResult, repository: SongRepository) -> OutcomeCode:
        spec = result.spec
        if result.short_text is not None or result.meta is not None:
            return OutcomeCode(result.status)
        if result.cutoff is not None:
            return QueryAgent._command_code(result)
        if result.song_selection is not None:
            return OutcomeCode(result.song_selection.status)
        if result.catalog is not None:
            return OutcomeCode(result.catalog.status)
        if ((spec.skill_query or spec.skill_kind) and spec.intent == "card"
                and not repository.member_skill_index_ready()):
            return OutcomeCode.DATA_UNAVAILABLE
        if spec.intent == "song" and not result.songs:
            return OutcomeCode.EMPTY
        if spec.intent == "card" and not result.cards:
            return OutcomeCode.EMPTY
        if spec.intent == "support_card" and not result.support_cards:
            return OutcomeCode.EMPTY
        if spec.intent == "chart" and result.chart is None:
            return OutcomeCode.EMPTY
        return OutcomeCode.SUCCESS

    @staticmethod
    def _has_useful_result(result: QueryResult | CommandResult | TerminalOutcome) -> bool:
        """Whether the final reply contains retrieved records, not an empty/page notice."""
        if not isinstance(result, QueryResult):
            return False
        spec = result.spec
        if result.cutoff is not None:
            return bool(result.cutoff.total and result.cutoff.total.scores) or any(board.scores for board in result.cutoff.boards)
        if spec.intent == "chart":
            return result.chart is not None and bool(result.chart[1])
        if spec.intent == "card":
            if spec.subject is not None and spec.subject.kind == "card":
                return bool(result.cards)
            rows = result.cards
        elif spec.intent == "support_card":
            if spec.subject is not None and spec.subject.kind == "support_card":
                return bool(result.support_cards)
            rows = result.support_cards
        else:
            rows = result.songs
        return (spec.page - 1) * PAGE_SIZE < len(rows)

    @staticmethod
    def _observation_code(code: OutcomeCode) -> ObservationCode:
        return {
            OutcomeCode.SUCCESS: ObservationCode.SUCCESS,
            OutcomeCode.EMPTY: ObservationCode.EMPTY,
            OutcomeCode.DATA_UNAVAILABLE: ObservationCode.DATA_UNAVAILABLE,
        }.get(code, ObservationCode.TEMPORARY_FAILURE)
