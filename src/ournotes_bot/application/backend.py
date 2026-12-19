# L3: Authenticated loopback API + single repository/parser/context owner.
# Effects: Bounded preparations; durable ACK facts precede volatile query cursor/anchor
# commits. Terminal unknown revokes the whole query topic; never imports QQ or sends.
from __future__ import annotations
import asyncio
import hmac
import json as jsonlib
import logging
import os
import re
import sqlite3
import time
import uuid
import hashlib
from contextlib import nullcontext
from copy import copy
from functools import partial
from concurrent.futures import TimeoutError as FutureTimeout, CancelledError as FutureCancelled
from pathlib import Path
from dataclasses import dataclass, field, replace, fields, is_dataclass

from aiohttp import web
from ..commands import split_commands, locale_for
from ..domain.regions import (CURRENT_REGION, RANKING_HEADS, REGION_ALIASES, REGION_USAGE,
                              Region, effective_region, natural_arguments, preference_argument)
from ..config import QQ_PASSIVE_REPLY_LIMIT
from ..sources.haneoka.authorized_assets import cached_resource
from ..sources.arena_store import ArenaHistory, expire_arena_players
from ..domain.query_images import GROUP_IMAGE_BOX, MAX_IMAGE_BYTES, PRIVATE_IMAGE_BYTES
from ..i18n import tr
from ..query.continuation import ContextKey, ContextStore, MISSING, parse_operation
from . import replies
from .backend_protocol import PROTOCOL, CAPABILITY, WINDOW, Request, ProtocolError, require, identity, event
from .delivery_ledger import Ledger
from .diagnostics import Diagnostics
from .admin import Admin
from .operations import Operations
from .runtime_tasks import finish_thread, drain_task
from .backend_sources import CODE_FILES
from ..domain.query_policy import (CURRENT_POLICY, CURRENT_PRIVATE_RESOURCE, CURRENT_QUERY_SCOPE, CURRENT_MODEL_START,
                                  CURRENT_EXECUTION_CHECK, CURRENT_CONTENT_DEADLINE, continuation_allowed,
                                  public_query_access)
from ..ai_client import AIClientError
from ..natural_query.query_agent import DeferredModel
from .model_execution import ModelScheduler, ModelPermissions
from .conversation_state import Conversations, ReadOnlyContext

logger = logging.getLogger('ournotes_bot.backend')
HERMES_PILOT_CONTINUATION_SECONDS = 28


@dataclass
class Work:
    request: Request
    delivery: str
    key: ContextKey
    operation: object
    lineage: object
    lease: object
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    prepared: tuple = ()
    catalog_version: tuple | None = None
    bind_current_catalog: bool = False
    candidate: object = None
    active: bool = True
    lock: object = None
    lock_acquired: bool = False
    task: object = None
    anchor: object = None
    missing_anchor: bool = False
    quote_preview_reference: str | None = None
    unavailable_quote_image: tuple[str, int] | None = None
    detached_quote_image_count: int = 0
    model_attempts: int = 0
    model_stage: str = 'preparation'
    model_attempt_limit: int = 2
    content_deadline: float = field(default_factory=lambda: time.monotonic()+600)
    model_snapshot: object = None
    model_subject: str | None = None
    model_error: str | None = None
    primary_model_snapshot: object = None
    budget_fallback: bool = False
    model_started_at: float | None = None
    native_claimed: bool = False
    hint: bool = False
    terminal_status: str | None = None
    terminal_reason: str | None = None
    terminal_pending: bool = False
    terminal_since: float | None = None
    terminal_retries: int = 0
    terminal_retry_at: float | None = None
    chat: bool = False
    hermes_chat: bool = False
    hermes_pilot: bool = False
    hermes_native_fallback: bool = False
    hermes_provider_started: bool = False
    named_tls_retried: bool = False
    hermes_claim_started: float | None = None
    hermes_claim_finished: float | None = None
    hermes_send_deadline: float | None = None
    story_versions: tuple = ()
    persona_version: str = 'taki-v0/legacy-derived'
    persona_reason: str | None = None
    chat_context_cuts: set[str] = field(default_factory=set)
    chat_inline_quote_preview: bool = False
    chat_display_only: bool = False
    memory_sources: tuple = ()
    image_sources: tuple = ()
    vision_capability: object = None
    continuation: bool = False
    just_clarification: dict | None = None
    chat_task: object = None
    analysis_anchor: object = None
    analysis_text: str = ''
    chat_task_generation: int = 0
    chat_task_pending: object = None
    chat_additions: tuple = ()
    addressed_background: tuple = ()
    addressed_context_sources: tuple = ()
    addressed_context_grant: str | None = None
    chat_addition_images: tuple = ()
    chat_addition_image_error: str | None = None
    chat_coalesce_until: float = 0
    chat_coalesce_deadline: float = 0
    proactive: object = None
    proactive_authority: str | None = None
    service_policy: object = None
    service_request_id: str = ''
    participating_history: tuple = ()
    prior_exchange_ids: tuple = ()
    participation: str = ''
    addressed_registered: bool = False
    proactive_delivered: bool = False
    private_search_texts: tuple = ()
    private_search_ids: tuple = ()
    public_question: str = ''
    entity_evidence: tuple = ()
    entity_source_version: str = ''
    entity_owner_version: str = ''
    web_capability: object = None
    knowledge_scope: object = None
    knowledge_scope_ambiguous: bool = False
    knowledge_scope_leases: tuple = ()
    knowledge_context: object = None
    knowledge_target: object = None
    knowledge_scope_at_start: object = None
    knowledge_correction: str | None = None
    knowledge_topic_id: str | None = None
    image_deadline: float = float('inf')
    image_bytes: int = 0
    query_region: Region | None = None
    ranking_owner: str | None = None
    preference_reply: replies.PreparedReply | None = None

    @property
    def quote_turn_only(self):
        return bool(self.quote_preview_reference or self.detached_quote_image_count
                    or self.chat_inline_quote_preview or self.chat_display_only)

    @property
    def reply_mention(self):
        return not (self.chat or replies.explicit_chat(self.request.body))

    @property
    def text_limit(self):
        # Only group replies that mention the sender need space for the QQ tag.
        return 1500 if self.request.kind == 'group' and self.reply_mention else 1800


class Backend:
    def __init__(self, repository, parser, settings, *, instance_id, app_id, ledger_path,
                 clock=time.time, code_files=CODE_FILES, plan_capacity=64, byte_capacity=128_000_000, diagnostics_enabled=True,
                 reference_profiles=(), ledger_request_capacity=4096,
                 ledger_context_capacity=4096, ledger_epoch_capacity=4096):
        require(identity(instance_id) and identity(app_id), 'configured_identity')
        self.repository, self.parser, self.settings = repository, parser, settings
        self.instance_id, self.app_id, self.clock = instance_id, app_id, clock
        self.runtime = uuid.uuid4().hex
        self.code_digest = hashlib.sha256(b''.join((Path(__file__).parent/name).read_bytes()
            for name in code_files)).hexdigest()
        self.ledger = Ledger(ledger_path, instance_id+'\0'+app_id, self.runtime, clock(),
                             request_capacity=ledger_request_capacity, context_capacity=ledger_context_capacity,
                             epoch_capacity=ledger_epoch_capacity)
        self.diagnostics = Diagnostics(Path(ledger_path).with_name('diagnostics-v1.sqlite3'), enabled=diagnostics_enabled)
        self.arena_history_path = (Path(ledger_path).with_name('arena-history-v1.sqlite3')
                                   if getattr(settings, 'arena_history_enabled', False) is True else None)
        self.admin = Admin(self)
        self.operations = Operations(Path(ledger_path).with_name('operations-v1.sqlite3'), instance_id+'\0'+app_id, clock=clock)
        self.contexts = ContextStore()
        self.conversations = Conversations(self.contexts, valid_evidence=self.valid_evidence)
        self.models = ModelScheduler()
        self.permissions = ModelPermissions(self)
        self.catalog_policies = {}
        self.reference_profiles = frozenset(reference_profiles)
        self.gate = replies.QueryGate(settings.query_concurrency, settings.query_queue_limit, redact=True)
        self.works = {}
        self.tasks = set()
        self.plan_capacity, self.byte_capacity = plan_capacity, byte_capacity
        self.ready = False
        self.closing = False
        self.admission = asyncio.Lock()
        self.runtime_tasks = None
        self.knowledge = None
        self.model_runtime = None
        self.query_runtime = None
        self.notices = None
        self.data_owner = None
        self._close_task = None
        self.reaper_task = None
        self.reaper_error = None
        self.recovery_revoked = False
        self.recovery_finalizing = False
        self._business_drain_task = None
        self._recovery_quiesce = None
        self._recovery_close = None

    def revoke_recovery(self):
        """Loop-thread only: latch denial; retain stores for in-flight receipts."""
        self.recovery_revoked = True
        self.closing, self.ready = True, False
        self.operations.closing = True
        if self._recovery_quiesce is not None: self._recovery_quiesce()

    async def quiesce_recovery(self):
        """Drain business writers, keeping the bounded receipt tail open."""
        require(self._recovery_quiesce is not None, 'backend_lifecycle_not_started', 503)
        self.revoke_recovery()
        await drain_task(self._recovery_quiesce())
        return {'business_writers_stopped': True, 'receipt_tail_open': not self.recovery_finalizing,
                'pending_terminations': sum(work.terminal_pending for work in self.works.values())}

    async def close_recovery(self):
        """Caller must first retire/drain the gateway; no further ACK can enter."""
        require(self._recovery_close is not None, 'backend_lifecycle_not_started', 503)
        self.revoke_recovery()
        self.recovery_finalizing = True
        await drain_task(self._recovery_close())
        return {'stores_closed': True,
                'pending_terminations': sum(work.terminal_pending for work in self.works.values())}

    def expire(self):
        self.diagnostics.expire(self.clock())
        self.conversations.sweep()
        if self.model_runtime is not None and self.model_runtime.agent:
            self.model_runtime.agent.proactive.sweep_followups()
        sweep = getattr(self.parser, 'sweep', None)
        if sweep is not None: sweep()
        if self.model_runtime is not None: self.model_runtime.usage.reconcile()
        for work in list(self.works.values()):
            context_deadline = self.contexts.deadline(work.key)
            if work.active and (self.clock() >= work.request.timestamp_ms/1000+WINDOW or
                                work.lease is not None and time.monotonic() >= context_deadline or
                                work.anchor is not None and work.anchor.snapshot_id not in self.conversations.snapshots):
                self.finish(work, 'expired')

    def valid_evidence(self, leases):
        leases = tuple(leases)
        return not leases or self.knowledge is not None and self.knowledge.validate_current(leases)

    def finish(self, work, status, *, reason=None):
        if work.terminal_status is not None or not work.active:
            return
        # A granted attempt without a durable receipt is unknown, even when the
        # transport closes as aborted/expired. Revoke the entire topic first.
        if not work.chat:
            try:
                unknown = self.ledger.has_unknown(work.delivery)
            except sqlite3.Error:
                unknown = True
            if unknown or status == 'uncertain':
                self.invalidate_topic(work)
        # Revoke permission immediately, but retain ownership until the fact is durable.
        work.terminal_status = status
        work.terminal_reason = reason or ('reason_unknown' if status == 'aborted' else status)
        work.terminal_pending = True
        work.active = False
        if self.model_runtime and self.model_runtime.agent:self.model_runtime.agent.proactive.finish(work)
        if work.chat and self.model_runtime and self.model_runtime.agent:
            self.model_runtime.agent.audit(self.model_runtime.agent.store.finish,work.delivery,status)
        self.permissions.abort(work)
        work.ended.set()
        work.prepared = ()
        work.candidate = None
        work.anchor = None
        self.conversations.discard_unconfirmed(work.delivery)
        if status in ('expired', 'aborted') and work.task is not None and work.task is not asyncio.current_task():
            work.task.cancel()
        self.persist_termination(work)

    def invalidate_topic(self, work):
        if not work.chat:
            lineage = work.lineage if work.lineage is not None else getattr(work.lease, 'generation', None)
            self.conversations.invalidate(work.key, lineage)

    def persist_termination(self, work):
        try:
            self.ledger.finish(work.delivery, work.terminal_status,
                               allow_late_context=work.proactive is None and work.terminal_reason!='chat_route_changed')
        except sqlite3.Error as exc:
            if work.terminal_since is None:
                work.terminal_since = self.clock()
            delays = (1, 2, 4)
            work.terminal_retry_at = (time.monotonic()+delays[work.terminal_retries]
                                      if work.terminal_retries < len(delays) else None)
            logger.error('Delivery termination storage failed delivery=%s type=%s retries=%s',
                         work.delivery, type(exc).__name__, work.terminal_retries)
            return
        work.terminal_pending = False
        work.terminal_retry_at = None
        if work.task is None or work.task.done():
            self.works.pop(work.delivery, None)

    def retry_terminations(self):
        now = time.monotonic()
        for work in list(self.works.values()):
            if work.terminal_pending and work.terminal_retry_at is not None and now >= work.terminal_retry_at:
                work.terminal_retries += 1
                self.persist_termination(work)

    def maintenance_status(self):
        pending = [work for work in self.works.values() if work.terminal_pending]
        reaper_alive = self.reaper_task is None or not self.reaper_task.done()
        reason = ('delivery_storage_unavailable' if pending else
                  'maintenance_failed' if self.reaper_error or not reaper_alive else None)
        return {'reason': reason, 'pending_terminations': len(pending),
                'oldest_pending_seconds': max((max(0, self.clock()-work.terminal_since) for work in pending), default=0),
                'exhausted_terminations': sum(work.terminal_retry_at is None for work in pending),
                'reaper_alive': reaper_alive, 'reaper_error': self.reaper_error}

    def accepting(self):
        return self.ready and not self.closing and self.maintenance_status()['reason'] is None

    def maintain(self):
        # Termination recovery must run even when unrelated expiry maintenance fails.
        self.retry_terminations()
        try:
            self.expire()
            if self.model_runtime and self.model_runtime.agent:
                self.model_runtime.agent.recovery.recover()
        except sqlite3.Error as exc:
            self.reaper_error = type(exc).__name__
            logger.error('Expiry maintenance storage failed type=%s', self.reaper_error)
        else:
            self.reaper_error = None

    def preparation_done(self, work, task):
        self.tasks.discard(task)
        if task.cancelled():
            self.finish(work, 'aborted',reason='preparation_cancelled')
        else:
            error = task.exception()
            if error is not None:
                logger.error('Preparation owner failed request=%s type=%s', work.request.request_id, type(error).__name__)
                self.finish(work, 'failed')
        if not work.terminal_pending:
            self.works.pop(work.delivery, None)

    async def register(self, epoch):
        require(identity(epoch), 'gateway_epoch')
        async with self.admission:
            changed = self.ledger.register(epoch)
            if changed:
                for work in list(self.works.values()):
                    self.finish(work, 'aborted',reason='gateway_epoch_changed')
                self.permissions.versions.clear()
                self.catalog_policies.clear()
        return {'gateway_epoch': epoch, 'backend_epoch': self.runtime}

    def observe_catalog_policy(self, request, *, catalog_query=False):
        if request.kind != 'group':
            return
        scope = self.conversations.scope(request)
        previous = self.catalog_policies.get(scope)
        if previous is not None:
            if request.policy.older_than(previous):
                return
            if previous.version == request.policy.version and (
                    not catalog_query or previous.haneoka_unpublished == request.policy.haneoka_unpublished):
                return
        self.catalog_policies[scope] = request.policy
        if previous is None or not previous.haneoka_unpublished:
            return
        for work in list(self.works.values()):
            if (work.active and work.request.catalog_grant is not None and work.request.scope == request.scope
                    and work.request.catalog_grant != request.catalog_grant):
                self.invalidate_topic(work)
                self.finish(work, 'aborted', reason='policy_changed')
        self.conversations.revoke_catalog(scope)

    async def submit(self, payload, *, proactive=None):
        require(not self.recovery_revoked, 'recovery_session_revoked', 503)
        started = time.perf_counter()
        request = Request.parse(payload, self.instance_id, self.app_id, self.clock(), reference_profiles=self.reference_profiles)
        require(request.trigger!='observation','request_trigger')
        require((request.trigger=='proactive')==(proactive is not None),'proactive_admission')
        async with self.admission:
            self.expire()
            existing = self.ledger.request(request.request_id)
            if existing:
                if existing['digest'] != request.content_digest:
                    previous = self.catalog_policies.get(self.conversations.scope(request))
                    if (previous and previous.haneoka_unpublished and not request.policy.haneoka_unpublished
                            and self.ledger.active(request.gateway_epoch)):
                        self.observe_catalog_policy(request, catalog_query=True)
                    raise ProtocolError('request_conflict', 409)
                return self.snapshot(existing, request.gateway_epoch)
            require(self.accepting(), 'not_ready', 503)
            age = self.clock()-request.timestamp_ms/1000
            require(0 <= age < WINDOW, 'message_expired', 409)
            require(len(self.works) < self.plan_capacity, 'plan_capacity', 503)
            require(self.retained_bytes() < self.byte_capacity, 'byte_capacity', 503)
            personal = self.query_runtime is None
            command_body = replies.command_text(request.body) if personal else request.body
            commands = split_commands(command_body)
            chat=bool(getattr(self.settings,'chat_engine','legacy')=='agent' and self.model_runtime and (self.model_runtime.is_chat(request.body)
                      or not request.body.strip() and request.attachments or proactive is not None)
                      and (proactive is not None or parse_operation(command_body) is None))
            lines=request.body.strip().splitlines()
            explicit_lines=[replies.explicit_chat(line,allow_leading_mentions=personal) for line in lines]
            mixed_modes=any(explicit_lines) and any(not explicit and
                replies.recognizes_message(line,allow_leading_mentions=personal)
                for line,explicit in zip(lines,explicit_lines))
            if chat or mixed_modes:
                commands=[request.body or '[图片]']
            elif re.match(r'^[/／]?查(?:\s|$)', command_body.strip()):
                commands=[command_body]
            require(bool(commands), 'empty_commands')
            delivery = uuid.uuid4().hex
            key = ContextKey(request.platform, request.kind, request.conversation_id, request.request_id)
            admitted = request
            catalog_query = request.kind == 'group' and not chat and not mixed_modes and any(
                replies.catalog_command(c) and (not replies.is_ai_request(c) or request.policy.natural_query != 'off')
                for c in commands[:self.settings.multi_command_limit])
            if catalog_query:
                previous = self.catalog_policies.get(self.conversations.scope(request))
                require(previous is None or not request.policy.older_than(previous), 'policy_revision', 409)
            elif request.policy.haneoka_unpublished:
                request = replace(request, policy=replace(request.policy, haneoka_unpublished=False))
            work = Work(request, delivery, key, None, None, None)
            work.chat=chat
            work.mixed_modes=mixed_modes
            if proactive is not None:
                work.proactive,work.service_policy,work.model_snapshot,work.service_request_id=proactive
                controller = self.model_runtime.agent.proactive.controller
                remaining = work.proactive.expires_at - controller.clock()
                work.content_deadline = min(work.content_deadline, time.monotonic() + remaining)
                work.continuation=work.proactive.continuation
                if work.continuation:self.model_runtime.capture(work)
                work.proactive_authority=self.model_runtime.capabilities_for(work).generation(work.model_snapshot)
            # The trigger describes the first line. Later direct queries share the admission snapshot.
            direct = request.trigger == 'command' and not chat and not mixed_modes
            argument = preference_argument(commands[0]) if direct and len(commands) == 1 else None
            regional = not chat and not mixed_modes and request.trigger in {'command', 'ask'} and any(
                replies.regional_command(c) or replies.is_ai_request(c)
                for c in commands[:self.settings.multi_command_limit])
            change = '' if argument == '重置' else REGION_ALIASES.get(argument)
            self.ledger.admit(admitted, self.runtime, delivery, self.clock(), region_change=change)
            if regional or argument is not None:
                personal_region = self.ledger.personal_region(request.context_id)
                region, source = effective_region(personal_region, request.policy.group_region, request.kind == 'c2c')
                if regional:
                    work.query_region = region
                    if personal_region or any(c.split(None, 1)[0] in RANKING_HEADS for c in commands):
                        work.ranking_owner = request.context_id
                else:
                    invalid = bool(argument and change is None)
                    work.preference_reply = replies.PreparedReply(
                        REGION_USAGE if invalid else f'当前主服 · {region.label} · {region.zone_label} · {source}',
                        business_status='invalid_arguments' if invalid else 'success',
                        parse_origin='direct', processing_route='direct')
            self.works[delivery] = work
            try:
                self.observe_catalog_policy(request, catalog_query=catalog_query)
                if chat and request.platform=='qq' and request.kind=='group':
                    work.hermes_chat=self.model_runtime.admin.hermes_route(request.conversation_id)
                    work.hermes_pilot=work.hermes_chat and request.conversation_id==self.model_runtime.hermes.pilot_group
                    if work.hermes_pilot and work.continuation:
                        work.hermes_send_deadline=time.monotonic()+HERMES_PILOT_CONTINUATION_SECONDS
                if self.model_runtime and self.model_runtime.agent:
                    self.model_runtime.agent.proactive.start_addressed(work)
                    if proactive is not None and not work.continuation:self.model_runtime.agent.store.service_run(delivery,request.scope,work.service_request_id)
                admission_ms = (time.perf_counter()-started)*1000
                observed_commands = [{'kind': replies.command_kind(c), 'outcome': None}
                                     for c in commands[:self.settings.multi_command_limit]]
                observed_commands[0]['total_commands'] = len(commands)
                if len(commands) > self.settings.multi_command_limit:
                    observed_commands.append({'kind':'overflow','outcome':'invalid_arguments'})
                self.diagnostics.admitted(request, delivery, self.runtime, self.clock(), observed_commands,
                                          billing_id=work.service_request_id)
                if work.hermes_pilot:
                    lane = 'continuation' if work.continuation else 'named' if proactive is None else 'proactive'
                    self.diagnostics.chat_event(request.request_id,'control',self.clock(),status='hermes_pilot',stage=lane)
                self.diagnostics.span(uuid.uuid4().hex,request.request_id,'admission',admission_ms,self.clock(),outcome='ok')
                work.operation = parse_operation(commands[0]) if len(commands) == 1 else None
                work.anchor = self.conversations.resolve(request,query_only=not chat) if work.operation or request.reference or (not chat and
                    self.model_runtime is not None and request.catalog_grant is None and len(commands)==1
                    and replies.is_ai_request(commands[0])) else None
                work.missing_anchor = request.reference is not None and work.anchor is None
                if chat and work.missing_anchor and self.ledger.sent_message(request.reference['message_id']):
                    work.request = request = replace(request, quoted_text='')
                if chat and work.missing_anchor and (self.model_runtime.agent.context.contains(request,request.reference['message_id'])
                        or self.model_runtime.agent.image_contains(request,request.reference['message_id'])
                        or proactive is not None and any(row.message_id == request.reference['message_id']
                                                        for row in work.proactive.messages)):
                    work.missing_anchor=False
                if work.anchor is not None:
                    work.ranking_owner = self.conversations.snapshots[work.anchor.snapshot_id].ranking_owner
                    work.key, work.lineage = work.anchor.key, work.anchor.lineage
                    work.content_deadline = min(work.content_deadline, work.anchor.expires)
                if not work.operation and work.anchor is None:
                    work.lease = self.contexts.begin(work.key)
                if self.model_runtime is not None and (chat or any(replies.is_ai_request(c) for c in commands)):
                    if proactive is None:self.model_runtime.capture(work)
                work.task = asyncio.create_task(self.prepare(work, commands))
                self.tasks.add(work.task)
                work.task.add_done_callback(lambda task: self.preparation_done(work, task))
            except Exception as exc:
                logger.error('Admitted request initialization failed request=%s type=%s', request.request_id, type(exc).__name__)
                self.finish(work, 'failed')
            return self.snapshot(self.ledger.request(request.request_id), request.gateway_epoch)

    def query_repository(self):
        if getattr(self.repository, 'data_source', None) != 'haneoka' and not hasattr(self.repository, 'for_query_access'):
            return self.repository
        return self.repository.for_query_access(CURRENT_POLICY.get().haneoka_unpublished)

    def catalog_version(self, repository=None):
        catalog = (self.query_repository() if repository is None else repository).capture_catalog()
        version = catalog.records_version
        if version is None:
            records = (catalog.songs, catalog.cards, catalog.support_cards, catalog.characters,
                       catalog.gachas, catalog.activities, catalog.activity_calendars)
            version = hashlib.sha256(repr(records).encode()).digest()
        return version, id(catalog.source_snapshot), catalog.metadata.get('data_version'), catalog.metadata.get('text_version')

    async def prepare_command(self, work, content):
        natural = replies.is_ai_request(content)
        if work.query_region is None or not (replies.regional_command(content) or natural):
            return await self._prepare_scoped_command(work, content)
        token = CURRENT_REGION.set(work.query_region)
        try:
            if not natural:
                return await self._prepare_scoped_command(work, content)
            try:
                region, _ = natural_arguments(content)
            except ValueError as exc:
                return replies.PreparedReply(str(exc), business_status='invalid_arguments',
                                             parse_origin='local', processing_route='local')
            CURRENT_REGION.set(region)
            result = await self._prepare_scoped_command(work, content)
            if result is not None and region != work.query_region:
                return replies.pin_link_region(result, region.code)
            return result
        finally:
            CURRENT_REGION.reset(token)

    async def _prepare_scoped_command(self, work, content):
        if getattr(work,'mixed_modes',False):
            return replies.PreparedReply("查询和聊天请分开发送",business_status="invalid_argument")
        if replies.explicit_chat(content,allow_leading_mentions=self.query_runtime is None) and not work.chat:
            return replies.PreparedReply("聊天功能尚未启用，请使用 /查 查询资料。")
        if work.chat:
            content=await self.model_runtime.agent.proactive.coalesce_addressed(work,content)
            return await self.model_runtime.prepare(work,content)
        if work.preference_reply is not None:
            return work.preference_reply
        if preference_argument(content) is not None:
            return replies.PreparedReply('请单独发送主服务器指令。', business_status='invalid_arguments',
                                         parse_origin='direct', processing_route='direct')
        if self.query_runtime is not None and replies.is_ai_request(content) and work.request.policy.natural_query!='off':
            return await self.query_runtime.prepare(work, content)
        if self.model_runtime is not None and replies.is_ai_request(content) and work.request.policy.natural_query!='off':
            return await self.model_runtime.prepare(work, content)
        if not replies.catalog_command(content) or (replies.is_ai_request(content) and
                (work.request.policy.natural_query == 'off' or not hasattr(self.parser, 'prepare_local'))):
            with public_query_access():
                return await self.gate.prepare(content, self.query_repository(), self.parser)
        repository = self.query_repository()
        if not replies.is_ai_request(content):
            request = work.request
            if (work.query_region and content.split(None, 1)[0] in RANKING_HEADS
                    and self.arena_history_path is not None):
                # Some sources return the shared repository even for a direct query.
                repository = copy(repository)
                repository.arena_history = ArenaHistory(
                    self.arena_history_path, enabled=True, clock=self.clock,
                    scope=(request.instance_id, request.app_id, request.platform, request.kind, request.conversation_id),
                    access='authorized' if request.catalog_grant is not None else 'public')
            if (request.kind == 'group' and request.trigger == 'command'
                    and request.catalog_grant is None and work.query_region is not None):
                # Only the rendering opportunity is shared. The request, query
                # snapshot, permission checks and delivery remain per message.
                scope = (*request.scope.values(), request.gateway_epoch, request.policy,
                         work.query_region, content)
                with self.gate.public_render_batch(scope):
                    return await self.gate.prepare(content, repository, self.parser)
            return await self.gate.prepare(content, repository, self.parser)
        if replies.needs_regional_catalog(content):
            repository = await self.gate.run(replies.regional_view, repository, CURRENT_REGION.get())
            if isinstance(repository, replies.PreparedReply):
                return repository
        before = replies.catalog_version(repository)
        outcome = await self.gate.run(self.parser.prepare_local, content, repository)
        if isinstance(outcome, replies.PreparedReply):
            return outcome
        async def render(outcome, repository, before):
            if not work.active:
                return None
            return await self.gate.run(partial(replies.prepare_reply, log_content=False, outcome=outcome,
                                               catalog_before=before), content, repository, self.parser)
        if isinstance(outcome, DeferredModel):
            loop = asyncio.get_running_loop()
            async def model(deadline):
                def start():
                    pending = asyncio.run_coroutine_threadsafe(self.permissions.acquire(work, deadline), loop)
                    try:
                        allowed_until = pending.result(timeout=3.1)
                    except (ProtocolError, FutureTimeout, FutureCancelled, asyncio.CancelledError):
                        pending.cancel()
                        raise AIClientError('current_permission_unavailable') from None
                    if not work.active or time.monotonic() >= allowed_until:
                        raise AIClientError('current_permission_expired')
                    consumed = False
                    def consume():
                        nonlocal consumed
                        if consumed or not work.active or time.monotonic() >= allowed_until:
                            raise AIClientError('current_permission_expired')
                        consumed = True
                    return consume
                token = CURRENT_MODEL_START.set(start)
                active_token = CURRENT_EXECUTION_CHECK.set(lambda: work.active and time.monotonic() < deadline)
                try:
                    return await finish_thread(partial(self.parser.resume_model, outcome, repository))
                finally:
                    CURRENT_MODEL_START.reset(token)
                    CURRENT_EXECUTION_CHECK.reset(active_token)
            try:
                # Cross-scene identity mapping is not assumed; retain trusted ingress scope.
                user = (work.request.kind, work.request.conversation_id, work.request.user_id)
                with public_query_access():
                    repository = self.query_repository()
                    if replies.needs_regional_catalog(content):
                        repository = await self.gate.run(replies.regional_view, repository, CURRENT_REGION.get())
                        if isinstance(repository, replies.PreparedReply):
                            return repository
                    before = replies.catalog_version(repository)
                    outcome = await self.models.run(user, model)
                    return await render(outcome, repository, before)
            except (ProtocolError, asyncio.TimeoutError) as exc:
                code = exc.code if isinstance(exc, ProtocolError) else 'execution_timeout'
                return replies.PreparedReply('当前 AI 请求较多或等待超时，请稍后重试。', business_status=code)
        return await render(outcome, repository, before)

    async def prepare_call(self, work, operation):
        started, outcome = time.perf_counter(), 'error'
        try:
            result = await operation
            outcome = 'ok'
            return result
        finally:
            self.diagnostics.span(uuid.uuid4().hex,work.request.request_id,'prepare',
                (time.perf_counter()-started)*1000,self.clock(),outcome=outcome)

    async def prepare(self, work, commands):
        overflow = 0
        text_limit = work.text_limit
        image_token = replies.PRIVATE_IMAGE_OUTPUT.set(work.request.kind != 'group')
        lookup = None
        if work.request.catalog_grant is not None:
            lookup = partial(cached_resource, self.repository)
        resource_token = CURRENT_PRIVATE_RESOURCE.set(lookup)
        policy_token = CURRENT_POLICY.set(work.request.policy)
        scope_token = CURRENT_QUERY_SCOPE.set((self.instance_id, self.app_id, work.request.request_id))
        deadline_token = CURRENT_CONTENT_DEADLINE.set(min(work.content_deadline,
            self.contexts.deadline(work.key) or work.content_deadline))
        try:
            self.expire()
            if not work.active: return
            work.lock = self.contexts.lock(ContextKey(work.request.platform,work.request.kind,
                work.request.conversation_id,'chat-agent') if work.chat else work.key)
            # Only this topic's predecessor owns the lock through its final ACK.
            remaining = max(.001, work.request.timestamp_ms / 1000 + WINDOW - self.clock())
            now = time.monotonic()
            if work.proactive is not None:
                remaining = min(remaining, work.content_deadline - now)
            if work.hermes_send_deadline is not None:
                remaining = min(remaining, work.hermes_send_deadline - now)
            await asyncio.wait_for(work.lock.acquire(), remaining)
            work.lock_acquired = True
            self.expire()
            if not work.active: return
            if work.proactive is not None and time.monotonic() >= work.content_deadline:
                self.finish(work, 'expired', reason='candidate_expired')
                return
            # Binding happened at admission. Never resolve again after queueing,
            # nor turn an unavailable old operation into a fresh sendable topic.
            if not work.chat and (work.operation or work.request.reference is not None):
                if work.anchor is None or self.contexts.lineage(work.key) != work.lineage:
                    self.finish(work, 'aborted')
                    return
            if work.request.catalog_grant is not None:
                work.catalog_version = self.catalog_version()
                # Only a fresh standalone local lookup may select a newly verified
                # view. Mixed commands and continuations already share a snapshot.
                work.bind_current_catalog = (work.anchor is None and work.operation is None
                                             and len(commands) == 1 and replies.is_ai_request(commands[0]))
                if work.anchor is not None:
                    snapshot = self.conversations.snapshots.get(work.anchor.snapshot_id)
                    if snapshot is None or snapshot.catalog_version != work.catalog_version:
                        self.invalidate_topic(work)
                        self.finish(work, 'aborted', reason='policy_changed')
                        return
            if work.missing_anchor and not work.chat:
                parts = [replies.PreparedReply(MISSING)]
            elif work.chat:
                # Triggered chat keeps a whole multiline message and serializes
                # its group through ACK, independently of query topic snapshots.
                result=await self.prepare_call(work,self.prepare_command(work,commands[0]))
                result=replace(result,text=replies.chat_text(result.text))
                if not result.pages and result.image is None and (
                        len(result.text) > text_limit or result.business_status == 'model_response_too_long'):
                    if work.proactive is not None:
                        result = replies.PreparedReply('', business_status='proactive_skip')
                    else:
                        result = replies.PreparedReply(replies.CHAT_TOO_LONG, business_status='model_response_too_long',
                                                       parse_origin='policy', processing_route='local')
                    work.chat_task = None
                    agent = self.model_runtime.agent
                    agent.audit(agent.store.generated, work.delivery, result.text)
                parts=[] if work.proactive is not None and not result.text else replies.expand_replies([result],text_limit=text_limit)
                self.diagnostics.outcomes(work.request.request_id,[result.business_status or 'unknown'])
            elif work.operation or work.anchor is not None:
                current = (self.contexts.get(work.key) if work.lineage is not None
                           and self.contexts.lineage(work.key) == work.lineage else None)
                if (work.request.reference is not None and current is not None
                        and not (work.operation and work.operation.kind == 'continue')):
                    current = work.anchor.context
                work.lease = self.contexts.begin(work.key, clear=False) if current is not None else None
                if work.request.policy.natural_query == 'off' and replies.is_ai_request(commands[0]):
                    result = replies.PreparedReply('本群已关闭 /查；请使用直接查询指令。')
                elif current is not None and not continuation_allowed(getattr(current,'origin','unknown')):
                    result = replies.PreparedReply('当前策略不允许继续此前 /查 结果，请重新发送直接查询。')
                elif current is not None and work.operation and work.operation.kind == 'page':
                    result = self.conversations.page(work.anchor, work.operation.value)
                    result = result or replies.PreparedReply('页码超出范围，或这份结果已过期。')
                elif work.operation is None:
                    result = await self.prepare_command(work, commands[0]) if current is not None else replies.PreparedReply(MISSING)
                else:
                    query_context = current.query_context if isinstance(current,replies.DeliveryCursor) else current
                    detail_runtime = self.model_runtime or self.query_runtime
                    native_detail = (detail_runtime is not None and work.operation.kind != 'continue'
                                     and getattr(current,'origin','unknown') in ('local','model')
                                     and getattr(query_context,'meta',None) is None)
                    model_result = getattr(current, 'origin', None) == 'model'
                    with public_query_access() if model_result else nullcontext():
                        result = (await self.prepare_call(work, detail_runtime.followup(work, current, work.operation)
                                  if native_detail else self.gate.prepare_followup(current, work.operation, self.query_repository()))
                                  if current is not None else replies.PreparedReply(MISSING))
                parts = replies.expand_replies([result],text_limit=text_limit)
                parts = [replace(part,command_index=0,processing_route='continuation') for part in parts]
                statuses = {part.business_status or 'unknown' for part in parts}
                self.diagnostics.outcomes(work.request.request_id,
                    [next(iter(statuses)) if len(statuses) == 1 else 'mixed' if statuses else 'unknown'])
            else:
                parts, overflow = await self.prepare_call(work,replies.prepare_commands(commands, self.gate, self.query_repository(),
                    self.parser, self.settings.multi_command_limit,
                    observe=lambda outcomes: self.diagnostics.outcomes(work.request.request_id, outcomes),
                    prepare=lambda command: self.prepare_command(work, command),text_limit=text_limit))
                if overflow:
                    parts.append(replies.PreparedReply(tr(locale_for(commands[0]), 'too_many_commands',
                                                          limit=self.settings.multi_command_limit, total=len(commands))))
            if work.request.kind != 'group':
                parts = [await replies.private_image_copy(part) for part in parts]
            self.diagnostics.span(uuid.uuid4().hex, work.request.request_id, 'reply_order_wait',
                                  0, self.clock(), outcome='ok')
            self.expire()
            if not work.active:
                return
            # An image is itself a passive reply, bound to the original msg_id
            # by the gateway. Only an actual slow-query hint consumes a slot.
            if work.hint:
                parts = [work.prepared[0], *replies.reserve_progress_slot(parts,overflow=bool(overflow),text_limit=text_limit)]
            self.diagnostics.prepared(work.request.request_id, parts)
            if work.proactive is not None and any(part.text and part.business_status=='success' for part in parts):
                self.diagnostics.chat_event(work.request.request_id,'reply_ready',self.clock())
            parts = [replace(p, context=ReadOnlyContext(p.text, p.parse_origin, p.evidence))
                     if p.context is None and p.business_status!='processing_hint' else p for p in parts]
            work.prepared = tuple(parts)
            complete = list(parts)
            if parts and isinstance(parts[-1].context, replies.DeliveryCursor):
                complete.extend(parts[-1].context.remaining)
            if not work.preference_reply and not work.quote_turn_only and not work.addressed_context_sources:
                self.conversations.capture(work, complete)
            require(len(parts) <= QQ_PASSIVE_REPLY_LIMIT, 'send_budget', 422)
            require(self.retained_bytes() <= self.byte_capacity, 'byte_capacity', 503)
            projections=self.model_runtime.agent.recovery.stage(work) if work.chat and parts else ()
            self.ledger.prepared(work.delivery, len(parts), start=int(work.hint),projections=projections)
            if not parts:
                self.finish(work, 'finished')
            else:
                if work.hermes_send_deadline is not None:
                    try:
                        await asyncio.wait_for(work.ended.wait(),work.hermes_send_deadline-time.monotonic())
                    except asyncio.TimeoutError:
                        # Keep an already-granted delivery alive for its ACK.
                        if not self.ledger.has_unknown(work.delivery):
                            self.diagnostics.chat_event(work.request.request_id,'control',self.clock(),
                                status='hermes_continuation_expired',stage='intent')
                            raise
                    else:
                        return
                await asyncio.wait_for(work.ended.wait(), max(.001, work.request.timestamp_ms/1000+WINDOW-self.clock()))
        except asyncio.TimeoutError:
            if work.hermes_send_deadline is not None and not work.lock_acquired:
                self.diagnostics.chat_event(work.request.request_id,'control',self.clock(),
                    status='hermes_continuation_expired',stage='group_lock')
            self.finish(work, 'expired')
        except asyncio.CancelledError:
            self.finish(work, 'aborted',reason='preparation_cancelled')
            raise
        except Exception as exc:
            logger.error('Preparation failed request=%s type=%s', work.request.request_id, type(exc).__name__)
            self.finish(work, 'failed')
        finally:
            replies.PRIVATE_IMAGE_OUTPUT.reset(image_token)
            CURRENT_PRIVATE_RESOURCE.reset(resource_token)
            CURRENT_POLICY.reset(policy_token)
            CURRENT_QUERY_SCOPE.reset(scope_token)
            CURRENT_CONTENT_DEADLINE.reset(deadline_token)
            # Only release a lock this task actually acquired (see acquired flag below).
            if work.lock is not None and work.lock_acquired:
                work.lock.release()
            if not work.terminal_pending:
                self.works.pop(work.delivery, None)

    def retained_bytes(self):
        seen, total = set(), 0
        def visit(value):
            nonlocal total
            if value is None or id(value) in seen:
                return
            seen.add(id(value))
            if isinstance(value, bytes): total += len(value)
            elif isinstance(value, str): total += len(value.encode())
            elif isinstance(value, (tuple, list)):
                for item in value: visit(item)
            elif isinstance(value, replies.PreparedReply):
                for item in (value.image, value.text, value.pages, value.context, value.fallback_texts,
                             value.image_commands, value.image_note): visit(item)
            elif isinstance(value, replies.DeliveryCursor):
                visit(value.remaining)
                visit(value.query_context)
            elif isinstance(value, dict):
                for key, item in value.items(): visit(key); visit(item)
            elif is_dataclass(value):
                for item in fields(value): visit(getattr(value,item.name))
        for work in self.works.values():
            visit(work.prepared)
            visit(work.request.body)
            visit(work.addressed_background)
        for context in self.contexts.retained_contexts(): visit(context)
        for snapshot in self.conversations.snapshots.values():
            for page in snapshot.pages: visit(page)
        return total

    def live(self, row, epoch):
        if self.recovery_revoked: return False
        work = self.works.get(row['delivery'])
        if work and work.hermes_send_deadline is not None and time.monotonic()>=work.hermes_send_deadline:
            return False
        if work and not work.chat and not self.contexts.active(work.lease):
            return False
        if work and work.chat and getattr(self.settings,'chat_engine','legacy')!='agent':
            return False
        if work and work.story_versions and not self.model_runtime.agent.story_valid(work.story_versions):
            return False
        if work and work.chat and not self.model_runtime.agent.memory_valid(work):
            return False
        if work and work.chat and not self.model_runtime.agent.images_valid(work):
            return False
        if work and work.chat and not self.model_runtime.agent.entity_valid(work):
            return False
        if work and self.model_runtime and not self.model_runtime.fallback_valid(work):
            return False
        if work and work.chat and not self.model_runtime.agent.web_valid(work):
            return False
        if work and work.proactive is not None and not self.model_runtime.agent.proactive.valid(work,sending=True):
            return False
        if not (work and work.active and (row['status'] == 'prepared' or work.hint and row['status']=='preparing')
                and row['epoch'] == epoch and row['runtime'] == self.runtime and self.ledger.active(epoch)
                and self.clock() < row['expires']):
            return False
        if work.catalog_version is not None:
            token = CURRENT_POLICY.set(work.request.policy)
            try:
                if work.catalog_version != self.catalog_version():
                    self.invalidate_topic(work)
                    self.finish(work, 'aborted', reason='policy_changed')
                    return False
            finally:
                CURRENT_POLICY.reset(token)
        return (self.valid_evidence(lease for reply in work.prepared for lease in reply.evidence)
                and all(reply.evidence_deadline is None or time.monotonic() < reply.evidence_deadline
                        for reply in work.prepared))

    def snapshot(self, row, epoch):
        require(row is not None, 'unknown_request', 404)
        live = self.live(row, epoch)
        work = self.works.get(row['delivery'])
        parts = self.ledger.parts(row['delivery'])
        result = {'protocol': PROTOCOL, 'request_id': row['id'], 'delivery_id': row['delivery'],
                  'plan_version': 1, 'status': row['status'], 'send_allowed': live,
                  'expires_at': row['expires'], 'parts': [],
                  'reply_mention': work.reply_mention if work else True}
        if work and work.hint: result['processing_hint'] = True
        if work and work.active and row['epoch'] == epoch and self.ledger.active(epoch):
            challenge = self.permissions.challenge_view(work)
            if challenge is not None: result['pending_model_permission'] = challenge
        for part in parts:
            view = {key: part[key] for key in ('id', 'position', 'mode', 'status', 'attempt', 'message')}
            if live and work:
                reply = work.prepared[part['position']]
                view['business_status'] = reply.business_status or 'message'
                if reply.image and part['mode'] == 'primary':
                    mime = 'image/png' if reply.image.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg'
                    if work.request.kind == 'group' and not reply.original_size:
                        view['image_box'] = list(GROUP_IMAGE_BOX)
                    view.update(kind='image', text=reply.image_caption,
                                image=f"/v1/deliveries/{row['delivery']}/parts/{part['id']}/image", mime=mime)
                else:
                    text = ('图片上传失败，完整文字已保留；发送 /继续 查看。'
                            if part['mode'] == 'fallback' and len(reply.text) > work.text_limit else reply.text)
                    view.update(kind='text', text=text)
            result['parts'].append(view)
        return result

    def lookup(self, request_id, epoch):
        self.expire()
        return self.snapshot(self.ledger.request(request_id), epoch)

    def image(self, delivery, part_id, epoch):
        self.expire()
        row = self.ledger.by_delivery(delivery)
        require(row is not None, 'unknown_delivery', 404)
        require(self.live(row, epoch), 'inactive_delivery', 409)
        part = next((p for p in self.ledger.parts(delivery) if p['id'] == part_id), None)
        require(part is not None and part['mode'] == 'primary', 'unknown_image', 404)
        work = self.works[delivery]
        data = work.prepared[part['position']].image
        require(data is not None, 'unknown_image', 404)
        limit = MAX_IMAGE_BYTES if work.request.kind == 'group' else PRIVATE_IMAGE_BYTES
        require(0 < len(data) <= limit and
                (data.startswith(b'\x89PNG\r\n\x1a\n') or data.startswith(b'\xff\xd8\xff')),
                'image_admission', 422)
        return data

    def apply_event(self, delivery, payload):
        payload = event(payload)
        if self.recovery_revoked:
            require(not self.recovery_finalizing, 'recovery_session_closed', 503)
            require(payload['event'] in ('ack', 'aborted', 'batch_finished'), 'recovery_session_revoked', 503)
            if payload['event'] == 'ack': payload = {**payload, 'allow_context': False}
        else:
            self.expire()
        row = self.ledger.by_delivery(delivery)
        require(row is not None and row['id'] == payload['request_id'], 'delivery_identity', 404)
        require(row['epoch'] == payload['gateway_epoch'], 'owner_epoch', 409)
        kind, part_id = payload['event'], payload['part_id']
        parts = self.ledger.parts(delivery)
        work = self.works.get(delivery)
        live = self.live(row, payload['gateway_epoch'])
        if kind == 'ack':
            if (work and work.proactive is not None and not live
                    and any(p['id']==part_id and p['receipt'] is None for p in parts)):
                # Another speaker can prevent a new continuation send while a
                # receipt for the speaker's already-sent answer still belongs to it.
                if not work.continuation or not self.model_runtime.agent.proactive.valid(work):
                    payload = {**payload, 'allow_context': False}
            try:
                changed = self.ledger.ack(delivery, part_id, payload['attempt_id'], payload['result'], payload['message_id'],
                    allow_context=payload.get('allow_context') is not False,now=self.clock())
            except sqlite3.Error:
                if work and not work.chat:
                    self.invalidate_topic(work)
                    self.finish(work, 'failed')
                raise
            projection=None
            if self.model_runtime and self.model_runtime.agent:
                self.model_runtime.agent.audit(self.model_runtime.agent.recovery.recover,delivery)
                projection=next((p for p in self.ledger.projection_rows(delivery) if p['part']==part_id),None)
            service_ack_ok=False
            if changed and payload['result']=='success' and self.model_runtime and self.model_runtime.agent:
                service_ack_ok=self.model_runtime.agent.audit(self.model_runtime.agent.store.service_ack,delivery)
                if work and work.proactive is not None:
                    work.proactive_delivered=True
                    if not live:self.model_runtime.agent.proactive.delivered(work)
            if work and work.hint and part_id=='0':
                # Progress occupies one ordinary send slot, but creates no topic
                # and never completes a request whose answer is still preparing.
                if changed and (payload['result']!='success' or payload.get('allow_context') is False):
                    self.finish(work,'aborted',reason='hint_delivery_failed')
                return {'recorded':True,'duplicate':not changed,**self.snapshot(self.ledger.by_delivery(delivery),payload['gateway_epoch'])}
            context_revoked = payload.get('allow_context') is False
            history_ready = projection is None or projection['state']=='done'
            if (changed and work and work.chat and payload['result']=='success' and part_id==parts[-1]['id']
                    and (not live or context_revoked or not history_ready)):
                self.finish(work, 'finished')
            elif context_revoked and (changed and live or work and work.chat and work.active):
                self.invalidate_topic(work)
                self.finish(work, 'aborted', reason='ack_context_revoked')
            elif changed and live and (work.preference_reply or work.quote_turn_only or payload['result']=='success' and not history_ready):
                # Record delivery without publishing a derived reply or task for reuse.
                if payload['result']!='success' or part_id==parts[-1]['id']:
                    self.finish(work,'finished' if payload['result']=='success' else payload['result'])
            elif changed and live:
                part = next(p for p in parts if p['id'] == part_id)
                reply = work.prepared[part['position']]
                if (not work.chat and work.request.catalog_grant is None
                        and work.request.kind=='group' and part['mode']=='primary'
                        and payload['result']=='success' and reply.image and self.model_runtime and self.model_runtime.agent):
                    agent = self.model_runtime.agent
                    agent.sent_query_images.remember(agent.image_scope(work.request), reply.image,
                                                     reply.infographic_name, compact=not reply.original_size)
                candidate = reply.context
                text_limit = work.text_limit
                long_fallback = part['mode'] == 'fallback' and len(reply.text) > text_limit
                reusable = payload['result']=='success'
                if work.chat and self.model_runtime.agent:
                    reusable = self.model_runtime.agent.acknowledge(work,part_id,payload['message_id'],reply.text,
                        payload['result'],allow_context=not context_revoked,service_ack_ok=service_ack_ok,
                        record_delivery=projection is None)
                    if reusable and len(parts)==1+int(work.hint):
                        self.model_runtime.agent.proactive.remember_question(work,payload['message_id'],reply.text,reply.business_status)
                if reusable:
                    if long_fallback: candidate = replies.fallback_cursor(reply,text_limit=text_limit)
                    if candidate is not None and (work.operation or len(split_commands(work.request.body)) == 1
                                                  or isinstance(candidate, replies.DeliveryCursor)):
                        work.candidate = candidate
                    if work.chat:
                        self.contexts.commit(work.lease, candidate, confirmed=True)
                        self.conversations.confirm(work, payload['message_id'], part['position'], candidate,
                                                   fallback_notice=long_fallback)
                    else:
                        try:
                            committed = self.contexts.commit(work.lease, candidate, confirmed=True)
                            confirmed = committed and self.conversations.confirm(
                                work, payload['message_id'], part['position'], candidate, fallback_notice=long_fallback)
                        except Exception:
                            # ACK is already durable. Never retry its cursor projection.
                            self.invalidate_topic(work)
                            self.finish(work, 'failed')
                            raise
                        if not confirmed:
                            self.invalidate_topic(work)
                            self.finish(work, 'failed')
                            return {'recorded': True, 'duplicate': False,
                                    **self.snapshot(self.ledger.by_delivery(delivery), payload['gateway_epoch'])}
                elif work.chat and payload['result'] == 'uncertain' and isinstance(candidate, replies.DeliveryCursor):
                    work.candidate = replace(candidate, uncertain=True)
                    if work.operation: self.contexts.commit(work.lease, work.candidate, confirmed=True)
                terminal = (payload['result'] != 'success' or long_fallback or part['position'] == len(parts)-1)
                if terminal:
                    if work.chat and not work.operation:
                        self.contexts.commit(work.lease, work.candidate, confirmed=work.candidate is not None)
                    self.finish(work, 'finished' if payload['result'] == 'success' else payload['result'])
            elif (changed and work and work.hermes_send_deadline is not None
                  and time.monotonic()>=work.hermes_send_deadline):
                # The receipt is durable, and the cutoff prevents new send intents.
                status = payload['result']
                if status=='success':
                    status = 'finished' if part_id==parts[-1]['id'] else 'expired'
                self.finish(work, status)
            return {'recorded': True, 'duplicate': not changed, **self.snapshot(self.ledger.by_delivery(delivery), payload['gateway_epoch'])}
        if kind in ('aborted', 'batch_finished'):
            if kind == 'batch_finished':
                require(all(p['status'] == 'success' for p in parts), 'batch_incomplete', 409)
            if work: self.finish(work, 'aborted' if kind == 'aborted' else 'finished',
                                 reason=payload.get('reason','gateway_abort') if kind == 'aborted' else None)
            return self.snapshot(self.ledger.by_delivery(delivery), payload['gateway_epoch'])
        # No new permission after expiry/reload, including a repeat of an old intent.
        require(live, 'inactive_delivery', 409)
        part = next((p for p in parts if p['id'] == part_id), None)
        if kind == 'upload_failed' and part is None:
            part = next((p for p in parts if p['id'] == part_id+':f'), None)
            require(part is not None and part['mode'] == 'fallback', 'unknown_part', 404)
            return self.snapshot(row, payload['gateway_epoch'])
        require(part is not None, 'unknown_part', 404)
        require(all(p['status'] == 'success' for p in parts if p['position'] < part['position']), 'part_order', 409)
        if kind == 'upload_failed':
            require(part['status'] == 'pending' and part['attempt'] is None
                    and work.prepared[part['position']].image is not None, 'fallback_transition', 409)
            if part['mode'] == 'primary': self.ledger.fallback(delivery, part_id)
            return self.snapshot(row, payload['gateway_epoch'])
        projection=next((p for p in self.ledger.projection_rows(delivery) if p['part']==part_id),None)
        if projection is not None:
            candidate=self.model_runtime.agent.store.final_candidate(delivery,part_id)
            require(projection['state']=='candidate' and candidate is not None
                    and candidate['digest']==projection['digest'] and candidate['expires']>self.model_runtime.agent.store.clock(),
                    'chat_final_unavailable',409)
        granted = self.ledger.intent(delivery, part_id, payload['attempt_id'])
        if granted == 'granted' and work.proactive is not None:
            self.model_runtime.agent.proactive.controller.mark_send_started(work.proactive)
        return {'permission': granted, 'msg_seq': part['position']+1}

    async def close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await drain_task(self._close_task)

    async def _close(self):
        await self.quiesce_business()
        self.conversations.clear()
        self.contexts.clear()
        if self.model_runtime is not None: await self.model_runtime.close()
        if self.knowledge is not None: self.knowledge.close()
        await self.operations.close()
        self.ledger.close()
        self.diagnostics.close()
        if self.data_owner: self.data_owner.close()

    async def quiesce_business(self):
        if self._business_drain_task is None:
            self._business_drain_task = asyncio.create_task(self._quiesce_business())
        await drain_task(self._business_drain_task)

    async def _quiesce_business(self):
        self.closing, self.ready = True, False
        self.operations.closing = True
        for work in list(self.works.values()): self.finish(work, 'aborted', reason='backend_shutdown')
        # Cancellation retains QueryGate's thread slot until its actual work ends.
        tasks = list(self.tasks)
        for task in tasks: task.cancel()
        drains = [self.models.close(), self.operations.quiesce()]
        if self.runtime_tasks: drains.append(self.runtime_tasks.close())
        if self.model_runtime is not None: drains.append(self.model_runtime.quiesce())
        results = await asyncio.gather(*tasks, *drains, return_exceptions=True)
        for result in results[len(tasks):]:
            if isinstance(result, BaseException): raise result


RECOVERY_BACKEND = web.AppKey('taki_recovery_backend', Backend)


def create_app(backend, token, initialize=None, *, assert_recovery_current=None):
    require(isinstance(token, str) and len(token) >= 32, 'backend_token_required')
    active_http = set()
    business_http = set()

    def check_current():
        if assert_recovery_current is not None and not backend.recovery_revoked:
            try:
                require(callable(assert_recovery_current) and assert_recovery_current() is None,
                        'trusted_recovery_check_required')
            except Exception:
                backend.revoke_recovery()

    def tail(request):
        return request.method == 'POST' and (request.path == '/v1/gateways/retire'
            or request.path.startswith(('/v1/deliveries/', '/v1/notices/')) and request.path.endswith('/events'))

    def check_request(request):
        check_current()
        if not backend.recovery_revoked: return
        if request.path == '/v1/health': return
        require(not backend.recovery_finalizing, 'recovery_session_closed', 503)
        require(not backend.recovery_revoked or tail(request) or request.path == '/v1/ready',
                'recovery_session_revoked', 503)

    @web.middleware
    async def boundary(request, handler):
        try:
            supplied = request.headers.get('Authorization', '')
            require(hmac.compare_digest(supplied.encode(), ('Bearer '+token).encode()), 'unauthorized', 401)
            require(request.headers.get('X-Taki-Instance') == backend.instance_id, 'instance_mismatch', 403)
            check_request(request)
            if request.path.startswith('/v1/admin/') and request.method == 'GET':
                require(len(request.query) == len(set(request.query)), 'admin_parameters')
                if request.path not in ('/v1/admin/requests','/v1/admin/notices'):
                    require(not request.query, 'admin_parameters')
            current = asyncio.current_task()
            active_http.add(current)
            if not tail(request) and request.path not in ('/v1/health', '/v1/ready'): business_http.add(current)
            try:
                return await handler(request)
            finally:
                active_http.discard(current)
                business_http.discard(current)
        except ProtocolError as exc:
            return web.json_response({'error': exc.code, 'protocol': PROTOCOL}, status=exc.status)

    app = web.Application(middlewares=[boundary], client_max_size=32768)
    app[RECOVERY_BACKEND] = backend
    def json(value, status=200): return web.json_response(value, status=status, headers={'Cache-Control': 'no-store'})
    async def read_json(request):
        try:
            value = await request.json()
            check_request(request)
            if backend.recovery_revoked and tail(request) and request.path.endswith('/events'):
                require(isinstance(value, dict) and value.get('event') in ('ack', 'aborted', 'batch_finished'),
                        'recovery_session_revoked', 503)
            return value
        except (jsonlib.JSONDecodeError, UnicodeError):
            raise ProtocolError('invalid_json') from None
    async def health(request): return json({'alive': True, 'protocol': PROTOCOL})
    async def ready(request):
        accepting = backend.accepting()
        return json({'ready': accepting, 'protocol': PROTOCOL, 'backend_epoch': backend.runtime, 'pid': os.getpid(),
                     'maintenance': backend.maintenance_status(),
                     'capability': CAPABILITY, 'backend_code_digest': backend.code_digest,
                     'execution_profile': 'personal-v1' if backend.query_runtime is None else 'query-local-v1',
                     'background_tasks': bool(backend.runtime_tasks and backend.runtime_tasks.tasks and all(not task.done() for task in backend.runtime_tasks.tasks)),
                     'notices_enabled': backend.notices is not None,
                     'diagnostics_enabled': backend.diagnostics.db is not None,
                     'management_capabilities': ['admin_read_v1', 'telemetry_v1', 'group_policies_v1', 'ops_v1'],
                     'features': ['classify', 'gateway_retire', 'ack_context_guard', 'notice_gateway_v1',
                                  'quoted_context_v1', 'fixed_snapshot_v1', 'current_model_permit_v1', 'independent_delivery_v1',
                                   'chat_observation_v1','chat_images_v1','chat_quote_hint_v1','chat_quote_images_v1',
                                   'abort_reason_v1'] if backend.query_runtime is None else
                                 ['classify','gateway_retire','ack_context_guard','quoted_context_v1',
                                  'fixed_snapshot_v1','independent_delivery_v1'],
                     'reference_profiles': sorted(backend.reference_profiles)}, 200 if accepting else 503)
    async def classify(request):
        value = await read_json(request)
        require(isinstance(value, dict) and set(value) == {'body'} and isinstance(value['body'], str), 'classify_shape')
        require(len(value['body'].encode()) <= 16384, 'body_size')
        body = value['body']
        personal = backend.query_runtime is None
        command_body = replies.command_text(body) if personal else body
        chat = bool(backend.model_runtime and backend.model_runtime.is_chat(body))
        commands = split_commands(command_body)
        argument = preference_argument(commands[0]) if not chat and len(commands) == 1 else None
        preference = argument in ('', '重置') or argument in REGION_ALIASES
        return json({'direct_chat': bool(getattr(backend.settings,'chat_engine','legacy')=='agent' and
            (replies.explicit_chat(body,allow_leading_mentions=personal) or personal and replies.named_chat(body))),
            'recognized': replies.recognizes_message(command_body,allow_leading_mentions=personal) or chat,
            **({'region_preference': True} if preference else {}),
            **({'chat': chat} if 'qq-msg-idx-v1' in backend.reference_profiles else {})})
    async def retire(request):
        value = await read_json(request)
        require(isinstance(value, dict) and set(value) == {'gateway_epoch'}, 'epoch_shape')
        epoch = value['gateway_epoch']
        require(identity(epoch), 'gateway_epoch')
        async with backend.admission:
            backend.ledger.retire(epoch)
            for work in list(backend.works.values()):
                if work.request.gateway_epoch == epoch: backend.finish(work, 'aborted',reason='gateway_retired')
        return json({'retired': True})
    async def register(request):
        value = await read_json(request)
        require(isinstance(value, dict) and set(value) == {'gateway_epoch'}, 'epoch_shape')
        return json(await backend.register(value['gateway_epoch']))
    async def submit(request): return json(await backend.submit(await read_json(request)), 202)
    async def lookup(request): return json(backend.lookup(request.match_info['rid'], request.headers.get('X-Taki-Epoch')))
    async def model_permission(request):
        return json(backend.permissions.decide(request.match_info['rid'], request.match_info['aid'],
                                              await read_json(request), request.headers.get('X-Taki-Epoch')))
    async def image(request):
        data = backend.image(request.match_info['did'], request.match_info['pid'], request.headers.get('X-Taki-Epoch'))
        mime = 'image/png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg'
        return web.Response(body=data, content_type=mime, headers={'Cache-Control': 'no-store'})
    async def events(request): return json(backend.apply_event(request.match_info['did'], await read_json(request)))
    def notices():
        require(backend.notices is not None, 'notifications_disabled', 503)
        return backend.notices
    async def group_event(request): return json(notices().group(await read_json(request)))
    async def notice_claims(request): return json(await notices().claims(await read_json(request)))
    async def notice_event(request): return json(notices().event(request.match_info['nid'], await read_json(request)))
    async def admin_overview(request):
        require(not request.query, 'admin_parameters')
        return json(backend.admin.overview())
    async def admin_requests(request): return json(backend.admin.listing(dict(request.query)))
    async def admin_detail(request): return json(backend.admin.detail(request.match_info['rid']))
    async def admin_groups(request): return json(backend.admin.groups())
    async def admin_sources(request): return json(backend.admin.sources())
    async def admin_notices(request): return json(backend.admin.notices(dict(request.query)))
    async def admin_metrics(request): return json(backend.admin.metrics())
    async def proactive_limits(request):
        from ..domain.model_calls import ModelError
        from .chat_jobs import ServiceError
        require(backend.model_runtime is not None,'model_admin_unavailable',503)
        try:
            owner=backend.model_runtime.admin;gid=request.match_info['gid']
            if request.method=='GET':return json(owner.proactive_limits(gid))
            require(backend.ready and not backend.closing,'backend_not_ready',503)
            require(backend.ledger.active(request.headers.get('X-Taki-Epoch')),'ops_gateway_epoch',409)
            return json(owner.save_proactive_limits(gid,await read_json(request)))
        except (ModelError,ServiceError) as exc:raise ProtocolError(str(exc),409) from None
        except (OSError,sqlite3.Error):raise ProtocolError('model_admin_unavailable',503) from None
    async def model_settings(request):
        from ..domain.model_calls import ModelError
        require(backend.model_runtime is not None,'model_admin_unavailable',503)
        owner=backend.model_runtime.admin
        try:
            fallback=request.path.endswith('/fallback')
            proactive='/model/proactive' in request.path
            if request.method=='GET': return json(owner.settings(fallback,proactive=proactive))
            require(backend.ready and not backend.closing,'backend_not_ready',503)
            require(backend.ledger.active(request.headers.get('X-Taki-Epoch')),'ops_gateway_epoch',409)
            value=await read_json(request)
            return json(owner.save_web(value,proactive=proactive) if request.path.endswith('/web-search') else owner.save_budget(value) if request.path.endswith('/budget') else owner.probe(value,proactive=proactive) if request.path.endswith('/probe') else owner.save(value,fallback,proactive=proactive))
        except ModelError as exc:
            raise ProtocolError(str(exc),409) from None
        except (OSError,sqlite3.Error):
            raise ProtocolError('model_admin_unavailable',503) from None
    async def model_group(request):
        from ..domain.model_calls import ModelError
        require(backend.model_runtime is not None,'model_admin_unavailable',503)
        gid=request.match_info['gid']
        require(isinstance(gid,str) and re.fullmatch('[A-Za-z0-9_-]{1,128}',gid),'admin_group')
        try:
            runtime=backend.model_runtime;profile=runtime.config.snapshot().for_group(gid).profile
            return json(runtime.usage.group_view(gid,profile))
        except ModelError as exc: raise ProtocolError(str(exc),409) from None
    async def chat_observation(request):
        from ..domain.model_calls import ModelError
        from .chat_jobs import ServiceError
        require(backend.accepting(),'not_ready',503)
        value=await read_json(request)
        parsed=Request.parse(value,backend.instance_id,backend.app_id,backend.clock(),
                             reference_profiles=backend.reference_profiles)
        require(parsed.trigger=='observation' and backend.ledger.active(parsed.gateway_epoch),'observation_admission',409)
        require(0<=backend.clock()-parsed.timestamp_ms/1000<WINDOW,'message_expired',409)
        agent=backend.model_runtime.agent if backend.model_runtime else None
        if backend.conversations.scope(parsed) in backend.catalog_policies:
            backend.observe_catalog_policy(parsed)
        turn_aware=request.headers.get('X-Taki-Turn')=='observation-v1'
        observed,delay,preserve=False,None,False
        if agent and getattr(backend.settings,'chat_engine','legacy')=='agent':
            try:
                if turn_aware:observed,delay,preserve=agent.proactive.gateway_observation(parsed)
                elif agent.proactive.observe(parsed):observed,delay=True,agent.proactive.observation_delay(parsed)
            except (ModelError,ServiceError,ValueError,OSError,sqlite3.Error):delay=None
        result={'protocol':PROTOCOL,'observed':observed and delay is not None,'delay_ms':delay or 0}
        if turn_aware:result['preserve']=preserve
        if request.headers.get('X-Taki-Observation')=='continuation-v1':
            result['continuation']=bool(result['observed'] and agent.proactive.followups.match(agent.proactive.scope(parsed),parsed.message_id))
        return json(result)
    async def chat_candidate(request):
        from ..domain.model_calls import ModelError
        require(backend.accepting(),'not_ready',503)
        value=await read_json(request)
        parsed=Request.parse(value,backend.instance_id,backend.app_id,backend.clock(),
                             reference_profiles=backend.reference_profiles)
        require(parsed.trigger=='proactive' and parsed.policy.natural_query=='model'
                and backend.ledger.active(parsed.gateway_epoch),'proactive_admission',409)
        require(0<=backend.clock()-parsed.timestamp_ms/1000<WINDOW,'message_expired',409)
        agent=backend.model_runtime.agent if backend.model_runtime else None
        if backend.conversations.scope(parsed) in backend.catalog_policies:
            backend.observe_catalog_policy(parsed)
        if agent is None or getattr(backend.settings,'chat_engine','legacy')!='agent':return json({'protocol':PROTOCOL,'candidate':False})
        try:
            existing=backend.ledger.request(parsed.request_id)
            candidate=agent.proactive.candidate(parsed) if existing is None else None
            if existing is not None:
                require(existing['digest']==parsed.content_digest,'request_conflict',409)
                return json({'protocol':PROTOCOL,'candidate':True,'plan':backend.snapshot(existing,parsed.gateway_epoch)})
            if candidate is None:return json({'protocol':PROTOCOL,'candidate':False})
            return json({'protocol':PROTOCOL,'candidate':True,'plan':await backend.submit(value,proactive=candidate)})
        except ModelError:return json({'protocol':PROTOCOL,'candidate':False})
        except (sqlite3.Error,OSError,ValueError):raise ProtocolError('chat_service_unavailable',503) from None
    library = None
    if backend.query_runtime is None:
        from .library_admin import LibraryAdmin
        library = LibraryAdmin(backend)
    async def library_status(request):
        from ..domain.story import StoryError
        from ..domain.knowledge import KnowledgeError
        try:
            return json(await finish_thread(lambda:library.metadata(request.match_info['kind'],int(request.match_info['offset']))))
        except (KnowledgeError,StoryError) as exc:
            if str(exc)=='library_not_configured':return json({'kind':request.match_info['kind'],'availability':'unavailable','reason_code':'library_not_configured','items':[]})
            raise ProtocolError(str(exc),409) from None
        except (OSError,sqlite3.Error):raise ProtocolError('library_unavailable',503) from None
    async def library_command(request):
        from ..domain.story import StoryError
        from ..domain.knowledge import KnowledgeError
        require(backend.ready and not backend.closing,'backend_not_ready',503)
        require(backend.ledger.active(request.headers.get('X-Taki-Epoch')),'ops_gateway_epoch',409)
        action=request.match_info['action'];value=await read_json(request)
        require(action in ('preview','compare','publish','withdraw'),'library_action')
        try:
            result=await finish_thread(lambda:getattr(library,action)(value))
            if action=='withdraw' and backend.model_runtime:
                await backend.model_runtime.hermes.await_cleanup()
            return json(result)
        except (KnowledgeError,StoryError) as exc:raise ProtocolError(str(exc),409) from None
        except (OSError,sqlite3.Error,ValueError,TypeError):raise ProtocolError('library_operation_unconfirmed',503) from None
    async def chat_status(request):
        from .chat_admin import status
        require(backend.model_runtime is not None,'chat_unavailable',503)
        gid=request.match_info.get('gid')
        require(gid is None or re.fullmatch('[A-Za-z0-9_-]{1,128}',gid),'admin_group')
        return json(status(backend.model_runtime,gid))
    async def chat_settings(request):
        from ..domain.model_calls import ModelError
        require(backend.model_runtime is not None,'chat_unavailable',503)
        try:
            owner=backend.model_runtime.admin;gid=request.match_info['gid']
            if request.method=='GET':return json(owner.chat_settings(gid))
            require(backend.ready and not backend.closing,'backend_not_ready',503)
            require(backend.ledger.active(request.headers.get('X-Taki-Epoch')),'ops_gateway_epoch',409)
            value=await read_json(request.clone(client_max_size=131072))
            previous=owner.hermes_route(gid)
            saved=owner.save_chat_settings(gid,value)
            if saved['settings']['hermes_enabled']!=previous:
                scope=dict(instance_id=backend.instance_id,app_id=backend.app_id,platform='qq',
                           kind='group',conversation_id=gid)
                await backend.model_runtime.hermes.await_cleanup(scope=scope)
                if gid==backend.model_runtime.hermes.pilot_group:
                    await backend.model_runtime.refresh_hermes_pilot()
            return json(saved)
        except ModelError as exc:raise ProtocolError(str(exc),409) from None
        except (OSError,sqlite3.Error):raise ProtocolError('model_admin_unavailable',503) from None
    async def chat_memory(request):
        if request.method=='GET' and (backend.model_runtime is None or backend.model_runtime.agent is None):
            return json({'availability':'unavailable','reason_code':'chat_unavailable'})
        require(backend.model_runtime is not None and backend.model_runtime.agent is not None,'chat_unavailable',503)
        gid=request.match_info['gid']
        require(re.fullmatch('[A-Za-z0-9_-]{1,128}',gid),'admin_group')
        scope=dict(instance_id=backend.instance_id,app_id=backend.app_id,platform='qq',kind='group',conversation_id=gid)
        agent=backend.model_runtime.agent
        try:
            if request.method=='GET':return json(agent.store.status(scope))
            require(backend.ready and not backend.closing,'backend_not_ready',503)
            require(backend.ledger.active(request.headers.get('X-Taki-Epoch')),'ops_gateway_epoch',409)
            value=await read_json(request)
            if isinstance(value,dict) and 'expected_revision' in value:
                revision=value.pop('expected_revision')
                require(type(revision) is int and agent.store.status(scope)['revision']==revision,'chat_memory_conflict',409)
            require(isinstance(value,dict) and (set(value)=={'action'} and value['action']=='clear' or
                    set(value)=={'action','message_ids'} and value['action']=='delete'),'chat_memory_action')
            result=agent.forget(scope,value['message_ids'] if value['action']=='delete' else None)
            await backend.model_runtime.hermes.await_cleanup(scope=scope)
            return json(result)
        except ValueError as exc:raise ProtocolError(str(exc)) from None
        except (OSError,sqlite3.Error):raise ProtocolError('chat_memory_unavailable',503) from None
    async def ops_jobs(request): return json(backend.operations.listing())
    async def ops_detail(request): return json(backend.operations.detail(request.match_info['jid']))
    async def ops_submit(request):
        require(backend.ready and not backend.closing, 'backend_not_ready', 503)
        require(backend.ledger.active(request.headers.get('X-Taki-Epoch')), 'ops_gateway_epoch', 409)
        return json(await backend.operations.submit(await read_json(request)), 202)
    async def ops_export(request): return json(backend.admin.export(request.match_info.get('rid')))
    async def ops_notice_target(request): return json(backend.admin.notice_target(request.match_info['gid']))
    async def admin_telemetry(request):
        return json(backend.admin.telemetry(await read_json(request), request.headers.get('X-Taki-Epoch')))
    routes = [web.get('/v1/health', health), web.get('/v1/ready', ready),
                    web.post('/v1/gateways', register), web.post('/v1/gateways/retire', retire),
                    web.post('/v1/classify', classify), web.post('/v1/requests', submit),
                    web.post('/v1/chat/observations',chat_observation),web.post('/v1/chat/candidates',chat_candidate),
                    web.get('/v1/requests/{rid}', lookup),
                    web.post('/v1/requests/{rid}/model-permissions/{aid}', model_permission),
                    web.get('/v1/deliveries/{did}/parts/{pid}/image', image),
                    web.post('/v1/deliveries/{did}/events', events),
                    web.post('/v1/groups/events', group_event), web.post('/v1/notices/claims', notice_claims),
                    web.post('/v1/notices/{nid}/events', notice_event),
                    web.get('/v1/admin/overview', admin_overview), web.get('/v1/admin/requests', admin_requests),
                    web.get('/v1/admin/requests/{rid}', admin_detail), web.get('/v1/admin/groups', admin_groups),
                    web.get('/v1/admin/sources', admin_sources), web.get('/v1/admin/notices', admin_notices),
                    web.get('/v1/admin/query-metrics', admin_metrics), web.post('/v1/admin/telemetry', admin_telemetry),
                    web.get('/v1/admin/model', model_settings),web.post('/v1/admin/model', model_settings),
                    web.get('/v1/admin/model/fallback',model_settings),web.post('/v1/admin/model/fallback',model_settings),
                    web.get('/v1/admin/model/proactive/groups/{gid}/limits',proactive_limits),
                    web.post('/v1/admin/model/proactive/groups/{gid}/limits',proactive_limits),
                    web.get('/v1/admin/model/proactive',model_settings),web.post('/v1/admin/model/proactive',model_settings),
                    web.post('/v1/admin/model/web-search',model_settings),web.post('/v1/admin/model/proactive/web-search',model_settings),
                    web.post('/v1/admin/model/proactive/probe',model_settings),web.post('/v1/admin/model/probe',model_settings),web.post('/v1/admin/model/budget',model_settings),web.get('/v1/admin/model/groups/{gid}',model_group),
                    web.get('/v1/admin/library/{kind}/{offset:[0-9]+}',library_status),web.post('/v1/admin/library/{action}',library_command),
                    web.get('/v1/admin/chat/status',chat_status),web.get('/v1/admin/chat/groups/{gid}/status',chat_status),
                    web.get('/v1/admin/chat/groups/{gid}/settings',chat_settings),web.post('/v1/admin/chat/groups/{gid}/settings',chat_settings),
                    web.get('/v1/admin/chat/groups/{gid}/memory',chat_memory),web.post('/v1/admin/chat/groups/{gid}/memory',chat_memory),
                    web.get('/v1/admin/ops/jobs', ops_jobs), web.post('/v1/admin/ops/jobs', ops_submit),
                    web.get('/v1/admin/ops/jobs/{jid}', ops_detail),
                    web.get('/v1/admin/ops/notice-targets/{gid}', ops_notice_target),
                    web.get('/v1/admin/ops/export', ops_export), web.get('/v1/admin/ops/export/{rid}', ops_export)]
    if backend.query_runtime is not None:
        # Development query composition, not a product capability selection.
        routes = [route for route in routes if not route.path.startswith((
            '/v1/chat/', '/v1/admin/chat/', '/v1/admin/model', '/v1/admin/library', '/v1/notices'))
            and '/model-permissions/' not in route.path]
    app.add_routes(routes)
    async def lifetime(app):
        async def load():
            try:
                check_current()
                if backend.closing: return
                if initialize is not None: await finish_thread(initialize)
                if not backend.closing:
                    if backend.runtime_tasks: backend.runtime_tasks.start()
                    if backend.model_runtime: backend.model_runtime.start()
                    backend.ready = True
            except Exception as exc:
                logger.error('Initialization failed type=%s', type(exc).__name__)
        task = asyncio.create_task(load(), name='backend-initialize')
        async def reaper():
            try:
                while True:
                    await asyncio.sleep(1)
                    backend.maintain()
            except Exception as exc:
                backend.reaper_error = type(exc).__name__
                logger.error('Expiry maintenance stopped type=%s', backend.reaper_error)
                raise
        async def flush_observation():
            ticks=0
            while True:
                if ticks % 60 == 0 and backend.arena_history_path is not None:
                    await finish_thread(expire_arena_players, backend.arena_history_path, backend.clock())
                await asyncio.sleep(1)
                await finish_thread(backend.operations.flush_notices)
                ticks+=1
                if ticks%60==0:await finish_thread(backend.operations.housekeeping)
        expiry = asyncio.create_task(reaper())
        backend.reaper_task = expiry
        observation = asyncio.create_task(flush_observation())
        quiescing = None
        closing = None

        async def quiesce():
            # No cancellation can detach a finish_thread owner from its writer.
            results = await asyncio.gather(task, expiry, observation, backend.quiesce_business(),
                                           *list(business_http), return_exceptions=True)
            # Request failures/cancelled lifetime loops are not writer failures.
            if isinstance(results[3], BaseException): raise results[3]

        def start_quiesce():
            nonlocal quiescing
            if quiescing is None:
                # Signal synchronously, before another ready callback can start
                # a refresh, probe or preparation. Draining remains async.
                task.cancel()
                expiry.cancel()
                observation.cancel()
                for work_task in list(backend.tasks): work_task.cancel()
                backend.models.closed = True
                if backend.runtime_tasks: backend.runtime_tasks.request_stop()
                if backend.model_runtime: backend.model_runtime.request_stop()
                quiescing = asyncio.create_task(quiesce(), name='backend-recovery-quiesce')
            return quiescing

        async def shutdown():
            backend.revoke_recovery()
            backend.recovery_finalizing = True
            await drain_task(start_quiesce())
            # Receipt requests admitted before sealing retain their stores.
            await asyncio.gather(*list(active_http), return_exceptions=True)
            await backend.close()

        def start_shutdown():
            nonlocal closing
            if closing is None:
                closing = asyncio.create_task(shutdown(), name='backend-recovery-close')
            return closing

        backend._recovery_quiesce = start_quiesce
        backend._recovery_close = start_shutdown
        if backend.recovery_revoked: start_quiesce()

        async def watch_recovery():
            while not backend.recovery_revoked:
                check_current()
                await asyncio.sleep(.1)
        watcher = asyncio.create_task(watch_recovery()) if assert_recovery_current is not None else None
        try:
            yield
        finally:
            # HTTP cleanup is a waiter, not the owner of the shutdown sequence.
            # Cancellation must not skip initializer draining or store closure.
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            await drain_task(start_shutdown())
    app.cleanup_ctx.append(lifetime)
    return app
