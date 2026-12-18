# L3: Bounded group observation and versioned participation opportunities.
# Input: Host-approved group policy, normalized human ChatMessages and model decisions.
# Output: Immutable candidates and send-time validity; body-free budget diagnostics.
# Effects: Volatile observations and opportunity knowledge leases only; no model,
# platform, ledger or persistent data access. Startup waits at most eight seconds.
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
import json
import re
import time
import unicodedata
from uuid import uuid4

from ..domain.chat import ChatMessage


_TOPIC_WORDS = re.compile(r'[a-z0-9]{2,}|[\u3400-\u9fff]+')
_COMMON_TOPIC_WORDS = frozenset('刚才 今天 昨天 现在 终于 刚刚 一下 还有 大家 这个 那个 什么 是不是 怎么 怎么样 还是 感觉 真的是'.split())
_GENERIC_ANCHOR_WORDS = frozenset(
    '活动 游戏 讨论 角色 剧情 歌曲 卡池 留影 成员 任务 奖励 卡片 区服 谱面 日服 国际 公告 排名 玩法 更新'.split())
_FUNCTION_CHARS = frozenset('我你他她它们这那是的了也吧吗呢啊呀说就会还要有都不又时')


def topic_keys(text):
    """Bounded lexical evidence for a link between two observed messages."""
    text = unicodedata.normalize('NFKC', text[:1024]).casefold()
    keys = set()
    for word in _TOPIC_WORDS.findall(text):
        if word.isascii():
            keys.add(word)
            continue
        for width in (2, 3, 4):
            for start in range(len(word) - width + 1):
                key = word[start:start + width]
                if (key not in _COMMON_TOPIC_WORDS
                        and key[0] not in _FUNCTION_CHARS and key[-1] not in _FUNCTION_CHARS):
                    keys.add(key)
    return keys


_ELLIPTICAL = re.compile(
    r'^(?:结果|后来|然后|当时|那次|还是|也是|所以|第二次|第三次)|^(?:[.。…]+)$')


def select_topic_context(rows, *, limit=6):
    """Keep recent turns and prioritize a verified reply chain or an older continuation."""
    if len(rows) <= limit:
        return rows, False
    current = rows[-1]
    # Follow only links to earlier rows in this scoped scene.
    by_id = {row.message_id: (index, row) for index, row in enumerate(rows)}
    linked = {current.message_id}
    index, row = len(rows) - 1, current
    while row.reply_to in by_id and len(linked) < limit:
        prior_index, prior = by_id[row.reply_to]
        if prior_index >= index:
            break
        linked.add(prior.message_id)
        index, row = prior_index, prior
    if len(linked) > 1:
        selected = linked.copy()
        for row in reversed(rows):
            if len(selected) == limit:
                break
            selected.add(row.message_id)
        return [row for row in rows if row.message_id in selected], bool(
            linked - {row.message_id for row in rows[-limit:]})

    keys = topic_keys(current.text)
    text = unicodedata.normalize('NFKC', current.text[:1024]).casefold()
    recent = rows[-limit:]

    def score(row):
        same_speaker = row.speaker_id == current.speaker_id
        shared = keys & topic_keys(row.text) if row.role == 'user' else set()
        if not shared:
            return (0, False, 0)
        longest = max(shared, key=lambda key: (len(key), key))
        if same_speaker:
            # Generic subject categories aren't enough to reunite two turns.
            # A distinctive two-character nickname can still carry that link.
            if shared <= _GENERIC_ANCHOR_WORDS:
                return (0, False, 0)
        else:
            # A shared nickname alone can refer to different things.
            before, _, after = text.partition(longest)
            if len(longest) < 4 or not any(key in before[:-1] or key in after[1:] for key in shared):
                return (0, False, 0)
        return (min(len(longest), 4), same_speaker, min(len(shared), 4))

    # Fresh related turns take precedence over same-word echoes from earlier scenes.
    best_recent = max(map(score, recent[:-1]))
    older = [(score(row), index) for index, row in enumerate(rows[:-limit])]
    strength, index = max(older)
    if not strength[0] or strength <= best_recent:
        if not _ELLIPTICAL.match(text.lstrip()):
            return recent, False
        earlier = next((i for i in range(len(rows)-2, -1, -1)
                        if rows[i].role == 'user' and rows[i].speaker_id == current.speaker_id), None)
        if (earlier is None or earlier >= len(rows)-limit
                or not 0 <= current.timestamp_ms - rows[earlier].timestamp_ms <= 60_000):
            return recent, False
        index = earlier
    anchor = rows[index]
    reply = next((row for row in reversed(rows[index + 1:-1])
                  if row.role == 'assistant' and row.reply_to == anchor.message_id), None)
    if limit > 2 and reply is not None and reply not in recent[1:]:
        retained = {anchor.message_id, reply.message_id}
        retained.update(row.message_id for row in recent[2:])
        return [row for row in rows if row.message_id in retained], True
    return [anchor, *recent[1:]], True


@dataclass(frozen=True)
class ProactivePolicy:
    enabled: bool = False
    service_subject_id: str = ''
    approval_ref: str = ''
    max_calls_per_hour: int = 6
    max_replies_per_hour: int = 3
    max_cost_micro_per_hour: int = 0
    cooldown_seconds: int = 60

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ValueError('proactive_policy_invalid')
        if any(type(value) is not str or len(value) > 512
               for value in (self.service_subject_id, self.approval_ref)):
            raise ValueError('proactive_policy_invalid')
        if any(type(value) is not int or not 1 <= value <= 120
               for value in (self.max_calls_per_hour, self.max_replies_per_hour)):
            raise ValueError('proactive_policy_invalid')
        if type(self.max_cost_micro_per_hour) is not int or self.max_cost_micro_per_hour < 0:
            raise ValueError('proactive_policy_invalid')
        if type(self.cooldown_seconds) is not int or not 0 <= self.cooldown_seconds <= 86400:
            raise ValueError('proactive_policy_invalid')

    @property
    def available(self):
        return (self.enabled and bool(self.service_subject_id.strip())
                and bool(self.approval_ref.strip()) and self.max_cost_micro_per_hour > 0)


@dataclass(frozen=True)
class ProactiveCandidate:
    candidate_id: str
    scope: tuple
    version: int
    policy_version: int
    service_subject_id: str
    messages: tuple[ChatMessage, ...]
    created_at: float
    expires_at: float
    reserved_cost_micro: int
    deferred: bool = False
    evaluation: int = 1
    followup: object = None
    opportunity_id: str = ''
    continuation: bool = False
    lightweight: bool = False
    evidence_route: str = ''
    analysis_reply_id: str = ''
    evidence_context_id: str = ''
    peer_reply_id: str = ''
    context_gap_ms: int | None = None
    image_boundary_id: str = ''
    addressed_message_ids: tuple[str, ...] = ()
    refill_recheck: bool = False


@dataclass
class _Observed:
    message: ChatMessage
    at: float
    size: int
    plain_text: bool
    context_generation: int
    image: bool
    addressed: bool


@dataclass
class _Ticket:
    candidate_id: str
    scope: tuple
    version: int
    policy_version: int
    service_subject_id: str
    created_at: float
    expires_at: float
    reserved_cost_micro: int
    evaluation: int
    cost_micro: int | None = None
    decision: str = ''
    delivered: bool = False
    opportunity_id: str = ''
    held_cost_micro: int | None = None

    @property
    def charged_cost(self):
        if self.cost_micro is not None:return self.cost_micro
        return self.reserved_cost_micro if self.held_cost_micro is None else self.held_cost_micro


@dataclass
class _Opportunity:
    id: str
    expires_at: float
    cost_micro: int
    evaluations: int = 0
    tools: int = 0
    knowledge_leases: dict = field(default_factory=dict)
    send_interrupted: bool = False
    lightweight: bool = False
    refill_recheck_evaluation: int | None = None


@dataclass
class _Group:
    policy: ProactivePolicy
    policy_version: int = 1
    version: int = 0
    rows: list[_Observed] = field(default_factory=list)
    seen: OrderedDict = field(default_factory=OrderedDict)
    tickets: dict[str, _Ticket] = field(default_factory=dict)
    replies: list[float] = field(default_factory=list)
    last_message_at: float = 0
    last_delivery_at: float = float('-inf')
    active: str | None = None
    dirty: bool = False
    addressed_active: bool = False
    deferred_at: float | None = None
    evaluation: int = 0
    opportunity: _Opportunity | None = None
    pending_since: float | None = None
    coalesce_seconds: float | None = None
    continuation_user_id: str | None = None
    target_id: str | None = None
    candidate_sources: frozenset[str] = frozenset()
    pending_opportunity: str | None = None
    send_started: bool = False
    context_generation: int = 0
    context_gap: tuple[float, int] | None = None


class ProactiveController:
    """One host thread owns this controller; approved billing stays with the host.

    Hourly tickets count candidate evaluations. Replacements and defers share a
    fixed opportunity deadline, evaluation ceiling and tool count. The host
    applies its model-call/cost ceiling to their existing persistent attempt rows.
    """
    def __init__(self, *, clock=time.monotonic, coalesce_seconds=1.5,
                 candidate_seconds=60, max_defer_rechecks=2,
                 max_messages=120, window_seconds=900, group_bytes=256*1024,
                 max_bytes=8*1024*1024, max_scopes=1024):
        if not 1 <= coalesce_seconds <= 2 or candidate_seconds <= 0:
            raise ValueError('proactive_limits_invalid')
        if (type(max_defer_rechecks) is not int or not 0 <= max_defer_rechecks <= 2
                or any(type(value) is not int or value <= 0 for value in
                       (max_messages, group_bytes, max_bytes, max_scopes))
                or not 0 < window_seconds <= 900 or max_messages > 120
                or group_bytes > 256*1024 or max_bytes > 8*1024*1024
                or max_scopes > 1024 or group_bytes > max_bytes):
            raise ValueError('proactive_limits_invalid')
        self.clock = clock
        self.coalesce_seconds = coalesce_seconds
        self.candidate_seconds = candidate_seconds
        self.max_defer_rechecks = max_defer_rechecks
        self.max_messages, self.window_seconds = max_messages, window_seconds
        self.group_bytes, self.max_bytes, self.max_scopes = group_bytes, max_bytes, max_scopes
        self.groups = {}

    def configure(self, scope, policy):
        if not isinstance(scope, tuple) or not scope or not isinstance(policy, ProactivePolicy):
            raise ValueError('proactive_scope_or_policy_invalid')
        hash(scope)
        group = self.groups.get(scope)
        if group is None:
            if len(self.groups) >= self.max_scopes:
                raise ValueError('proactive_scope_limit')
            self.groups[scope] = _Group(policy)
            return
        if group.policy == policy:
            return
        group.policy, group.policy_version = policy, group.policy_version + 1
        self._cancel(group)
        if group.opportunity is not None:group.opportunity.knowledge_leases.clear()
        if not policy.available:
            group.rows.clear()
            group.seen.clear()
            group.context_gap = None

    @staticmethod
    def _cancel(group):
        if group.send_started and group.opportunity is not None:
            group.opportunity.send_interrupted = True
        group.version += 1
        group.active, group.deferred_at, group.dirty = None, None, False
        group.pending_since = None
        group.evaluation = 0
        group.target_id = None
        group.candidate_sources = frozenset()
        group.pending_opportunity = None
        group.send_started = False

    def cancel(self, scope):
        group = self.groups.get(scope)
        if group is not None:
            self._cancel(group)

    def mark_context_gap(self, scope, received_ms):
        """Invalidate the old scene without keeping the omitted message or its identity."""
        group = self.groups.get(scope)
        if group is None or not group.policy.available:
            return
        self._cancel(group)
        group.context_generation += 1
        now = self.clock()
        if group.context_gap is not None and group.context_gap[0] > now - self.window_seconds:
            received_ms = max(received_ms, group.context_gap[1])
        group.context_gap = now, received_ms

    def set_addressed(self, scope, active):
        """Host brackets explicit dialogue through its final delivery receipt."""
        if type(active) is not bool:
            raise ValueError('proactive_addressed_invalid')
        group = self.groups.get(scope)
        if group is not None:
            self._cancel(group)
            group.addressed_active = active

    def clear(self, scope):
        """Forget observation bodies and cancel candidates; keep real budget use."""
        group = self.groups.get(scope)
        if group is not None:
            self._cancel(group)
            if group.opportunity is not None:group.opportunity.knowledge_leases.clear()
            group.rows.clear()
            group.seen.clear()
            group.context_gap = None

    def sweep(self):
        now = self.clock()
        for group in self.groups.values():
            if group.opportunity is not None and group.opportunity.expires_at <= now:
                group.opportunity.knowledge_leases.clear()
                if group.pending_opportunity == group.opportunity.id:
                    self._cancel(group)
            retained = [row for row in group.rows if row.at > now - self.window_seconds]
            if len(retained) != len(group.rows):
                removed = {row.message.message_id for row in group.rows if row.at <= now - self.window_seconds}
                group.rows = retained
                if group.target_id in removed or not group.candidate_sources.isdisjoint(removed):
                    self._cancel(group)
            for message_id, at in list(group.seen.items()):
                if at <= now - self.window_seconds:
                    del group.seen[message_id]
            group.replies[:] = [at for at in group.replies if at > now - 3600]
            group.tickets = {key: value for key, value in group.tickets.items()
                             if value.created_at > now - 3600 or key == group.active}
            if group.active is not None:
                ticket = group.tickets[group.active]
                if ticket.expires_at <= now:
                    group.active = None
        while self.retained_bytes() > self.max_bytes:
            group = min((item for item in self.groups.values() if item.rows),
                        key=lambda item: item.rows[0].at)
            group.rows.pop(0)
            self._cancel(group)

    def retained_bytes(self):
        return sum(row.size for group in self.groups.values() for row in group.rows)

    def target(self, scope):
        group = self.groups.get(scope)
        if group is not None and (group.active or group.dirty or group.deferred_at is not None):
            return next((row.message for row in reversed(group.rows)
                         if row.message.message_id==group.target_id),None)

    def addressed_quote(self, scope, message_id):
        group = self.groups.get(scope)
        if group is None or not group.policy.available:
            return None
        return next((row.message for row in reversed(group.rows)
                     if row.message.message_id == message_id and row.plain_text and not row.image
                     and row.context_generation == group.context_generation
                     and row.at > self.clock() - 60 and len(row.message.text.encode()) <= 1024), None)

    def addressed_background(self, scope, timestamp_ms, *, source_ids):
        group = self.groups.get(scope)
        if group is None or not group.policy.available or group.continuation_user_id is not None:
            return ()
        rows = []
        for row, source_id in zip(reversed(group.rows[-2:]), reversed(source_ids)):
            if (row.message.message_id != source_id
                    or row.context_generation != group.context_generation or not row.plain_text or row.image
                    or not 0 <= timestamp_ms - row.message.timestamp_ms < 60_000
                    or len(row.message.text.encode()) > 1024):
                break
            rows.append(row.message)
        return tuple(reversed(rows))

    def preceding_message_from_speaker(self, scope, message_id):
        group = self.groups.get(scope)
        if group is None:
            return None
        for index in range(len(group.rows)-1,0,-1):
            current = group.rows[index].message
            if current.message_id == message_id:
                previous = group.rows[index-1]
                if (previous.context_generation == group.rows[index].context_generation
                        and previous.message.speaker_id == current.speaker_id
                        and 0 <= current.timestamp_ms-previous.message.timestamp_ms <= self.candidate_seconds*1000):
                    return previous.message, previous.plain_text, previous.addressed
                return None
        return None

    def observe(self, scope, message, *, addressed=False, is_bot=False, turn='advance',
                plain_text=True, image=False):
        if turn not in ('advance','supplement','interjection','closed','answered','waiting'):
            raise ValueError('proactive_turn_invalid')
        self.sweep()
        group = self.groups.get(scope)
        if group is None or not group.policy.available or is_bot:
            return False
        if not isinstance(message, ChatMessage) or message.role != 'user':
            return False
        if (not message.message_id or not message.speaker_id
                or any(type(value) is not str for value in
                       (message.message_id, message.speaker_id, message.text, message.display_name))):
            raise ValueError('proactive_message_invalid')
        if message.message_id in group.seen:
            return False
        now = self.clock()
        pending_since = group.pending_since
        group.seen[message.message_id] = now
        while len(group.seen) > self.max_messages * 4:
            group.seen.popitem(last=False)
        size = len(json.dumps(asdict(message), ensure_ascii=False).encode('utf-8'))
        if size > self.group_bytes:
            # An omitted new message must invalidate the old answer, not wake a
            # model with a misleadingly complete older scene.
            group.rows.clear()
            self._cancel(group)
            return False
        group.rows.append(_Observed(message, now, size,
                                    plain_text and not addressed and turn not in ('closed','answered','waiting'),
                                    group.context_generation, image, addressed))
        while (len(group.rows) > self.max_messages
               or sum(row.size for row in group.rows) > self.group_bytes):
            group.rows.pop(0)
        if turn == 'interjection' and not addressed and self.target(scope) is not None:
            self.sweep()
            return True
        self._cancel(group)
        group.last_message_at = now
        group.dirty = (not addressed and turn in ('advance','supplement')
                       and not (group.opportunity is not None and group.opportunity.send_interrupted
                                and now < group.opportunity.expires_at))
        if group.dirty:
            group.pending_since = pending_since if pending_since is not None else now
            group.target_id = message.message_id
            if turn=='supplement' and group.opportunity is not None and now<group.opportunity.expires_at:
                group.pending_opportunity=group.opportunity.id
        self.sweep()
        return True

    def start_delay(self, scope):
        group = self.groups[scope]
        ready_at = group.last_message_at + (group.coalesce_seconds if group.coalesce_seconds is not None else self.coalesce_seconds)
        if group.pending_since is not None:
            ready_at = min(ready_at, group.pending_since + 8)
        return max(0, ready_at - self.clock())

    def knowledge_leases(self, candidate):
        group, _ = self._ticket(candidate)
        if not self.valid(candidate):
            raise ValueError('proactive_opportunity_expired')
        return group.opportunity.knowledge_leases

    @staticmethod
    def _cost(group):
        return sum(ticket.charged_cost for ticket in group.tickets.values())

    @staticmethod
    def _opportunity_tickets(group):
        return (ticket for ticket in group.tickets.values() if ticket.opportunity_id == group.opportunity.id)

    @staticmethod
    def _opportunity_cost(group, evidence_reserve_micro):
        opportunity=group.opportunity
        costs=[ticket.cost_micro for ticket in ProactiveController._opportunity_tickets(group)]
        spent=sum(cost or 0 for cost in costs)
        limit=opportunity.cost_micro
        if evidence_reserve_micro and opportunity.lightweight and None not in costs:
            limit=max(limit,spent+evidence_reserve_micro)
        return limit,spent

    def remaining_cost(self,scope,*,evidence_reserve_micro=0):
        group=self.groups.get(scope)
        opportunity=group.opportunity if group else None
        if opportunity is None or self.clock()>=opportunity.expires_at:return None
        # Only settled cost reduces the next candidate's estimate. Unknown
        # tickets remain held by _cost and the persistent attempt ledger.
        limit,spent=self._opportunity_cost(group,evidence_reserve_micro)
        return max(0,limit-spent)

    def candidate(self, scope, *, reserve_cost_micro, message_id=None, lightweight=False, evidence_required=False):
        if type(reserve_cost_micro) is not int or reserve_cost_micro < 0:
            raise ValueError('proactive_reservation_invalid')
        self.sweep()
        group = self.groups.get(scope)
        now = self.clock()
        if (group is None or not group.policy.available or group.addressed_active
                or group.active is not None or not group.rows
                or message_id is not None and message_id != group.target_id
                or self.start_delay(scope) > 0
                or now < group.last_delivery_at + group.policy.cooldown_seconds):
            return None
        deferred = group.deferred_at is not None
        if not group.dirty and not (deferred and now >= group.deferred_at):
            return None
        opportunity=group.opportunity
        existing=opportunity is not None and now<opportunity.expires_at
        limit=reserve_cost_micro
        if existing:
            limit,spent=self._opportunity_cost(group,reserve_cost_micro if evidence_required else 0)
            remaining=max(0,limit-spent)
            if not remaining:return None
            reserve_cost_micro=min(reserve_cost_micro,remaining)
        if (len(group.tickets) >= group.policy.max_calls_per_hour
                or len(group.replies) >= group.policy.max_replies_per_hour
                or self._cost(group) + reserve_cost_micro > group.policy.max_cost_micro_per_hour):
            return None
        if not existing:
            if opportunity is not None and not group.dirty:return None
            opportunity=group.opportunity=_Opportunity(uuid4().hex,now+self.candidate_seconds,
                                                       reserve_cost_micro,lightweight=lightweight)
        if opportunity.send_interrupted or opportunity.evaluations>=self.max_defer_rechecks+1:return None
        target=self.target(scope)
        if target is None:return None
        if limit>opportunity.cost_micro:
            # Upgrade a settled lightweight opportunity once, keeping its identity and call limits.
            opportunity.cost_micro=limit
            opportunity.lightweight=False
        opportunity.evaluations+=1
        group.evaluation = group.evaluation + 1 if deferred else 1
        ticket = _Ticket(uuid4().hex, scope, group.version, group.policy_version,
                         group.policy.service_subject_id, now, opportunity.expires_at,
                         reserve_cost_micro, group.evaluation,opportunity_id=opportunity.id)
        group.tickets[ticket.candidate_id] = ticket
        group.active, group.deferred_at, group.dirty = ticket.candidate_id, None, False
        group.pending_since = None
        group.pending_opportunity = None
        gap = group.context_gap
        text_lane = (lightweight or evidence_required) and group.continuation_user_id is None
        context_gap_ms = gap[1] if text_lane and gap and gap[0] > now - min(self.window_seconds, 300) else None
        rows = group.rows
        image_boundary_id = ''
        if text_lane:
            target_index = next(i for i, row in enumerate(rows) if row.message is target)
            # A weak aside can arrive after the target without replacing it.
            # Keep the history as it stood up to that target's receipt.
            rows = rows[:target_index + 1]
            rows = [row for row in rows if row.at > now - 300
                    and (context_gap_ms is None or row.context_generation == group.context_generation)
                    and target.timestamp_ms - row.message.timestamp_ms < 300_000]
            last_image = next((i for i in range(len(rows)-1, -1, -1) if rows[i].image), None)
            if last_image is not None:
                rows = rows[last_image:]
                image_boundary_id = rows[0].message.message_id
        messages = tuple(row.message for row in rows if row.message.message_id != target.message_id) + (target,)
        group.candidate_sources = frozenset(row.message_id for row in messages)
        return ProactiveCandidate(ticket.candidate_id, scope, ticket.version, ticket.policy_version,
                                  ticket.service_subject_id, messages,
                                  now, ticket.expires_at, reserve_cost_micro, deferred, group.evaluation,
                                  opportunity_id=opportunity.id, context_gap_ms=context_gap_ms,
                                  refill_recheck=deferred and opportunity.evaluations == opportunity.refill_recheck_evaluation,
                                  image_boundary_id=image_boundary_id,
                                  addressed_message_ids=tuple(row.message.message_id for row in rows if row.addressed))

    def reserve_refill_recheck(self, candidate):
        """Reserve one remaining evaluation, returning the reason if it cannot run."""
        if not self.valid(candidate):
            return 'proactive_stale'
        opportunity = self.groups[candidate.scope].opportunity
        if opportunity is None or opportunity.id != candidate.opportunity_id:
            return 'proactive_stale'
        if opportunity.refill_recheck_evaluation is not None:
            return 'refill_already_reserved'
        if opportunity.evaluations >= self.max_defer_rechecks + 1:
            return 'evaluation_limit'
        if self.clock() + 5 >= candidate.expires_at:
            return 'opportunity_expiring'
        opportunity.refill_recheck_evaluation = opportunity.evaluations + 1
        return None

    def opportunity_budget(self,candidate):
        group,ticket=self._ticket(candidate)
        opportunity=group.opportunity if group else None
        if ticket is None or opportunity is None or ticket.opportunity_id!=opportunity.id:
            raise ValueError('proactive_opportunity_expired')
        return ([row.candidate_id for row in self._opportunity_tickets(group)],
                opportunity.cost_micro)

    def opportunity_candidates(self, scope):
        group = self.groups.get(scope)
        opportunity = group.opportunity if group else None
        if opportunity is None or self.clock() >= opportunity.expires_at:
            return []
        return [row.candidate_id for row in self._opportunity_tickets(group)]

    def take_tool(self,candidate,limit):
        if not self.valid(candidate):return False
        opportunity=self.groups[candidate.scope].opportunity
        if opportunity.tools>=limit:return False
        opportunity.tools+=1
        return True

    def _ticket(self, candidate):
        group = self.groups.get(candidate.scope)
        ticket = group.tickets.get(candidate.candidate_id) if group else None
        if (ticket is None or ticket.version != candidate.version
                or ticket.policy_version != candidate.policy_version
                or ticket.service_subject_id != candidate.service_subject_id):
            return group, None
        return group, ticket

    def valid(self, candidate):
        self.sweep()
        group, ticket = self._ticket(candidate)
        return bool(ticket and group.policy.available and not group.addressed_active
                    and group.active == ticket.candidate_id and group.version == ticket.version
                    and group.policy_version == ticket.policy_version
                    and group.policy.service_subject_id == ticket.service_subject_id
                    and self.clock() < ticket.expires_at and not ticket.delivered
                    and self.clock() >= group.last_delivery_at + group.policy.cooldown_seconds
                    and len(group.replies) < group.policy.max_replies_per_hour
                    and self._cost(group) <= group.policy.max_cost_micro_per_hour)

    def can_send(self, candidate):
        if not self.valid(candidate):
            return False
        _, ticket = self._ticket(candidate)
        return ticket.decision == 'reply'

    def mark_send_started(self, candidate):
        """Keep the opportunity closed to replacements once intent has been granted."""
        self.groups[candidate.scope].send_started = True

    def settle(self, candidate, *, actual_cost_micro, held_cost_micro=None):
        """Unknown usage retains the attempt ledger bound, or the full opportunity hold."""
        _, ticket = self._ticket(candidate)
        return self._settle_cost(ticket, actual_cost_micro, held_cost_micro)

    def pending_costs(self, scope):
        """Billing identities only; never grants candidate or sending permission."""
        group = self.groups.get(scope)
        return tuple(key for key, ticket in group.tickets.items() if ticket.cost_micro is None) if group else ()

    def reconcile_cost(self, scope, candidate_id, *, actual_cost_micro, held_cost_micro=None):
        group = self.groups.get(scope)
        ticket = group.tickets.get(candidate_id) if group else None
        if ticket is None or ticket.cost_micro is not None:return False
        return self._settle_cost(ticket, actual_cost_micro, held_cost_micro)

    @staticmethod
    def _settle_cost(ticket, actual_cost_micro, held_cost_micro):
        for value in (actual_cost_micro,held_cost_micro):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError('proactive_cost_invalid')
        if ticket is None:
            return False
        if ticket.cost_micro is not None and actual_cost_micro not in (None, ticket.cost_micro):
            raise ValueError('proactive_cost_conflict')
        if actual_cost_micro is not None:
            ticket.cost_micro = actual_cost_micro
        if held_cost_micro is not None:ticket.held_cost_micro=held_cost_micro
        return True

    def decide(self, candidate, decision, *, actual_cost_micro=None, held_cost_micro=None, defer_seconds=2):
        if decision not in {'reply', 'skip', 'defer'}:
            raise ValueError('proactive_decision_invalid')
        if not 1 <= defer_seconds <= 5:
            raise ValueError('proactive_defer_invalid')
        if not self.settle(candidate, actual_cost_micro=actual_cost_micro,held_cost_micro=held_cost_micro):
            return False
        group, ticket = self._ticket(candidate)
        if ticket.decision:
            if ticket.decision != decision:
                raise ValueError('proactive_decision_conflict')
            return self.valid(candidate)
        ticket.decision = decision
        if not self.valid(candidate):
            return False
        if decision == 'reply':
            return True
        group.active = None
        if decision == 'defer' and ticket.evaluation <= self.max_defer_rechecks:
            group.deferred_at = self.clock() + defer_seconds
        return True

    def delivered(self, candidate):
        """Record an actual successful ACK, even when policy changed in flight.

        This is receipt accounting, never send authorization. Check can_send
        immediately before the host's existing send operation.
        """
        group, ticket = self._ticket(candidate)
        if ticket is None or ticket.decision != 'reply' or ticket.delivered:
            return False
        ticket.delivered = True
        now = self.clock()
        group.replies.append(now)
        group.last_delivery_at = now
        if group.active==ticket.candidate_id and group.version==ticket.version:
            group.send_started = False
            self._cancel(group)
        return True

    def status(self, scope):
        self.sweep()
        group = self.groups.get(scope)
        if group is None:
            return {'enabled': False, 'service_approved': False, 'buffered_messages': 0}
        return {'enabled': group.policy.enabled, 'service_approved': group.policy.available,
                'version': group.version, 'policy_version': group.policy_version,
                'buffered_messages': len(group.rows), 'buffered_bytes': sum(row.size for row in group.rows),
                'global_buffered_bytes': self.retained_bytes(), 'active': group.active is not None,
                'addressed_active': group.addressed_active, 'hourly_calls': len(group.tickets),
                'hourly_replies': len(group.replies), 'hourly_cost_micro': self._cost(group),
                'incomplete_costs': sum(ticket.cost_micro is None for ticket in group.tickets.values())}
