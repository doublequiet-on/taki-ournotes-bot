# L3: In-process, single-owner Haneoka handoff. No network, persistence or chat routing.
"""A trusted device adapter selects one game. Taki never needs its account list."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Awaitable, Callable, Protocol
from uuid import UUID, uuid4

from ..domain.regions import REGIONS
from .backend_protocol import Request


class Mode(Enum):
    ONCE = 'once'
    REMEMBER = 'remember'


class State(Enum):
    EMPTY = 'empty'
    WAITING = 'waiting'
    CONFIRM = 'confirm'
    ONCE = 'once'
    LINKED = 'linked'
    REVOKING = 'revoking'


class LinkError(Exception):
    """Only fixed result codes cross the private boundary."""


@dataclass(frozen=True, slots=True, repr=False)
class Pairing:
    id: UUID
    mode: Mode
    expires_at_ms: int


@dataclass(frozen=True, slots=True, repr=False)
class Grant:
    """Random, adapter-scoped references. Neither reference grants access on its own."""

    id: UUID
    game_ref: UUID
    region: str
    mode: Mode
    expires_at_ms: int


@dataclass(frozen=True, slots=True, repr=False)
class Summary:
    region: str
    level: int | None
    rating: int | float | None
    updated_at_ms: int | None

    def text(self) -> str:
        region = REGIONS[self.region]
        level = self.level if self.level is not None else '未同步'
        rating = self.rating if self.rating is not None else '未同步'
        updated = '未同步'
        if self.updated_at_ms is not None:
            stamp = datetime.fromtimestamp(self.updated_at_ms / 1000, region.tz)
            updated = f'{stamp:%Y-%m-%d %H:%M} {region.zone_label}'
        return f'{region.label} · 等级 {level} · Rating {rating}\n资料更新 {updated}'


class SummarySource(Protocol):
    """Trusted adapter. Report an unavailable source with OSError or TimeoutError."""

    async def active(self, grant: Grant, *, pairing_id: UUID | None) -> bool:
        """While pending, also verify that this approval belongs to this pairing."""
        ...
    async def read(self, grant: Grant) -> dict[str, object]: ...
    async def revoke(self, grant_id: UUID) -> bool: ...


def _summary(grant: Grant, data: dict[str, object]) -> Summary:
    # Validate the adapter's single selection before passing anything to the sink.
    if (type(data) is not dict
            or data.keys() - {'grant_id', 'game_ref', 'region', 'level', 'rating', 'updated_at_ms'}
            or data.get('grant_id') != grant.id or data.get('game_ref') != grant.game_ref
            or data.get('region') != grant.region):
        raise LinkError('wrong_selection')
    level, rating, updated = data.get('level'), data.get('rating'), data.get('updated_at_ms')
    if ((level is not None and not (type(level) is int and 0 <= level < 2**53))
            or (rating is not None and not (type(rating) in (int, float) and 0 <= rating < 2**53))
            or (updated is not None and not (type(updated) is int and 0 <= updated < 10**14))):
        raise LinkError('invalid_summary')
    return Summary(grant.region, level, rating, updated)


@dataclass(slots=True, repr=False)
class _Connection:
    ticket: Pairing | None
    started_by: str
    grant: Grant | None = None
    busy: bool = False


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


class HaneokaLink:
    """One instance per configured owner, used on a single event loop.

    Request arguments come from the trusted gateway after parsing and deduplication.
    No production composition root installs this service.
    """

    def __init__(self, owner_context_id: str, source: SummarySource, *,
                 now_ms: Callable[[], int] = _now_ms):
        if not isinstance(owner_context_id, str) or not owner_context_id:
            raise ValueError('missing_owner')
        self._owner = owner_context_id
        self._source = source
        self._now = now_ms
        self._link: _Connection | None = None
        self._revoking: UUID | None = None

    def _authorize(self, request: Request) -> None:
        if (request.platform != 'qq' or request.kind != 'c2c'
                or request.conversation_id != request.user_id or request.context_id != self._owner
                or request.trigger != 'command' or request.reference is not None
                or request.attachments or request.quoted_attachments or request.quoted_text
                or request.quote_hint or request.interaction or request.proactive_id):
            raise LinkError('private_only')

    def _current(self) -> _Connection | None:
        # Pairing and approved access have separate deadlines. A remembered
        # selection outlives its ticket only after the original owner confirms.
        link = self._link
        if link:
            now = self._now()
            if ((link.ticket and now >= link.ticket.expires_at_ms)
                    or (link.grant and now >= link.grant.expires_at_ms)):
                self._link = None
        return self._link

    def begin(self, request: Request, mode: Mode) -> Pairing:
        self._authorize(request)
        if not isinstance(mode, Mode):
            raise LinkError('choose_mode')
        if self._current() or self._revoking:
            raise LinkError('already_pending_or_linked')
        ticket = Pairing(uuid4(), mode, self._now() + 300_000)
        self._link = _Connection(ticket, request.request_id)
        return ticket

    def select(self, pairing_id: UUID, grant: Grant) -> None:
        """Called only by the trusted adapter after explicit device-side selection."""
        link = self._current()
        if not link or not link.ticket or link.ticket.id != pairing_id or link.grant:
            raise LinkError('invalid_pairing')
        ticket = link.ticket
        if (type(grant) is not Grant or grant.mode is not ticket.mode
                or type(grant.id) is not UUID or type(grant.game_ref) is not UUID
                or type(grant.region) is not str or grant.region not in REGIONS
                or type(grant.expires_at_ms) is not int or not self._now() < grant.expires_at_ms < 10**14
                or (ticket.mode is Mode.ONCE and grant.expires_at_ms > ticket.expires_at_ms)):
            raise LinkError('invalid_grant')
        link.grant = grant

    async def _active(self, link: _Connection, grant: Grant) -> bool:
        try:
            active = await self._source.active(grant, pairing_id=link.ticket.id if link.ticket else None)
        except OSError:
            raise LinkError('source_unavailable') from None
        if self._current() is not link:
            return False
        if active is False:
            self._link = None
        elif active is not True:
            raise LinkError('source_unavailable')
        return active

    async def confirm(self, request: Request, pairing_id: UUID) -> State:
        self._authorize(request)
        link = self._current()
        if (not link or not link.ticket or link.ticket.id != pairing_id
                or request.request_id == link.started_by or not link.grant or link.busy):
            raise LinkError('invalid_pairing')
        link.busy = True
        try:
            if not await self._active(link, link.grant):
                raise LinkError('inactive')
            link.ticket = None
            return State.ONCE if link.grant.mode is Mode.ONCE else State.LINKED
        finally:
            link.busy = False

    async def status(self, request: Request) -> State:
        self._authorize(request)
        if self._revoking:
            return State.REVOKING
        link = self._current()
        if not link:
            return State.EMPTY
        if not link.grant:
            return State.WAITING
        if not await self._active(link, link.grant):
            return State.REVOKING if self._revoking else State.EMPTY
        if link.ticket:
            return State.CONFIRM
        return State.ONCE if link.grant.mode is Mode.ONCE else State.LINKED

    async def query(self, request: Request, deliver: Callable[[Summary], Awaitable[None]]) -> None:
        """Hand off once to a private sink, never to the ordinary reply queue."""
        self._authorize(request)
        link = self._current()
        if not link or link.ticket or not link.grant or link.busy:
            raise LinkError('not_ready')
        grant = link.grant
        link.busy = True
        try:
            if not await self._active(link, grant):
                raise LinkError('inactive')
            try:
                data = await self._source.read(grant)
            except OSError:
                raise LinkError('source_unavailable') from None
            if self._current() is not link:
                raise LinkError('inactive')
            summary = _summary(grant, data)
            if not await self._active(link, grant):
                raise LinkError('inactive')
            try:
                await deliver(summary)
            except OSError:
                raise LinkError('delivery_unknown') from None
        finally:
            link.busy = False
            # A failed, interrupted or ambiguous delivery also consumes the attempt.
            if grant.mode is Mode.ONCE and self._link is link:
                self._link = None

    async def unlink(self, request: Request) -> State:
        self._authorize(request)
        link = self._current()
        self._link = None
        if link and link.grant:
            self._revoking = link.grant.id
        pending = self._revoking
        if pending:
            try:
                revoked = await self._source.revoke(pending)
            except OSError:
                revoked = False
            if revoked is True and self._revoking == pending:
                self._revoking = None
        return State.REVOKING if self._revoking else State.EMPTY
