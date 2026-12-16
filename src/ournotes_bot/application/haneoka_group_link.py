# L3: Verified QQ group requests + trusted site approvals -> in-memory association.
"""Offline only. No group profile reads, public routes, credentials or persistence."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from secrets import token_hex
from typing import Callable, Protocol
from uuid import UUID, uuid4

from .backend_protocol import Request
from .haneoka_link import LinkError, Mode, Pairing, State, _now_ms


@dataclass(frozen=True, slots=True, repr=False)
class GroupInvitation:
    """Only these fields cross to QQDelivery. The reference is public."""
    request_id: str
    reference: str
    expires_at_ms: int


@dataclass(frozen=True, slots=True, repr=False)
class GroupApproval:
    """The site pins one selection under a fresh ID. No read or share permission."""
    id: UUID
    expires_at_ms: int


class ApprovalSource(Protocol):
    async def active(self, approval: GroupApproval, *, pairing_id: UUID) -> bool:
        """Check the exact pairing, signed-in selection, consent and expiry at the site."""
        ...


@dataclass(slots=True, repr=False)
class _Pending:
    invite: GroupInvitation
    ticket: Pairing
    candidates: dict[str, GroupApproval] = field(default_factory=dict)
    busy: bool = False


class HaneokaGroupLink:
    """One pre-approved group member context per instance on one event loop.

    Only begin and confirm accept chat requests. The other methods belong to the
    trusted site adapter, after its own account and consent checks.
    """

    reply = '请到 Haneoka 的「应用授权」查看处理结果。'

    def __init__(self, owner_context_id: str, source: ApprovalSource, *,
                 now_ms: Callable[[], int] = _now_ms):
        if not isinstance(owner_context_id, str) or not owner_context_id:
            raise ValueError('missing_owner')
        self._owner = owner_context_id
        self._source = source
        self._now = now_ms
        self._pending: _Pending | None = None
        self._linked: GroupApproval | None = None

    def _accepts(self, request: Request) -> bool:
        return (request.platform == 'qq' and request.kind == 'group'
                and request.context_id == self._owner and request.trigger == 'command'
                and request.reference is None and request.interaction is None
                and not (request.attachments or request.quoted_attachments or request.quoted_text
                         or request.quote_hint or request.proactive_id))

    def _current(self) -> _Pending | None:
        now = self._now()
        if self._linked and self._linked.expires_at_ms <= now:
            self._linked = None
        pending = self._pending
        if pending and pending.ticket.expires_at_ms <= now:
            self._pending = None
        elif pending:
            for receipt, grant in list(pending.candidates.items()):
                if grant.expires_at_ms <= now:
                    del pending.candidates[receipt]
        return self._pending

    def begin(self, request: Request) -> GroupInvitation:
        if not self._accepts(request) or request.body != '/关联':
            raise LinkError('group_owner_only')
        pending = self._current()
        if pending and pending.invite.request_id == request.request_id:
            return pending.invite
        if pending or self._linked:
            raise LinkError('already_pending_or_linked')
        ticket = Pairing(uuid4(), Mode.REMEMBER, self._now() + 300_000)
        invite = GroupInvitation(request.request_id, 'R' + token_hex(6).upper(), ticket.expires_at_ms)
        self._pending = _Pending(invite, ticket)
        return invite

    def resolve(self, reference: str) -> Pairing:
        """A page visit only looks up a ticket. It never claims the request."""
        pending = self._current()
        if not pending or reference != pending.invite.reference:
            raise LinkError('invalid_pairing')
        return pending.ticket

    def offer(self, pairing_id: UUID, grant: GroupApproval) -> str:
        """Each explicit site approval gets its own public confirmation label."""
        pending = self._current()
        if not pending or pairing_id != pending.ticket.id:
            raise LinkError('invalid_pairing')
        if (type(grant) is not GroupApproval or type(grant.id) is not UUID or grant.id.version != 4
                or type(grant.expires_at_ms) is not int or not self._now() < grant.expires_at_ms < 10**14):
            raise LinkError('invalid_grant')
        for receipt, prior in pending.candidates.items():
            if prior.id == grant.id:
                if prior != grant:
                    raise LinkError('invalid_grant')
                return receipt
        if len(pending.candidates) >= 16:
            raise LinkError('too_many_candidates')
        receipt = 'H' + token_hex(6).upper()
        if receipt in pending.candidates:
            raise LinkError('receipt_collision')
        pending.candidates[receipt] = grant
        return receipt

    async def confirm(self, request: Request) -> str:
        """All group outcomes have the same text. Only the chosen approval can win."""
        match = re.fullmatch(r'/确认关联 (H[0-9A-F]{12})', request.body)
        if not match or not self._accepts(request):
            return self.reply
        pending = self._current()
        if not pending or pending.busy or request.request_id == pending.invite.request_id:
            return self.reply
        receipt = match[1]
        grant = pending.candidates.get(receipt)
        if grant is None:
            return self.reply
        pending.busy = True
        try:
            active = await self._source.active(grant, pairing_id=pending.ticket.id)
            # A site withdrawal or expiry may have occurred while checking consent.
            if self._current() is pending and pending.candidates.get(receipt) is grant:
                if active is True:
                    self._linked = grant
                    self._pending = None
                elif active is False:
                    del pending.candidates[receipt]
        except OSError:
            # An offline site cannot confirm consent. Leave the choice retryable.
            return self.reply
        finally:
            pending.busy = False
        return self.reply

    def status(self, grant_id: UUID) -> State:
        """Local state of this site's own approval only. Never a read permission."""
        pending = self._current()
        if self._linked and self._linked.id == grant_id:
            return State.LINKED
        if pending and any(grant.id == grant_id for grant in pending.candidates.values()):
            return State.CONFIRM
        return State.EMPTY

    def withdrawn(self, grant_id: UUID) -> None:
        """Trusted site notification after it revoked its own consent."""
        pending = self._current()
        if self._linked and self._linked.id == grant_id:
            self._linked = None
        if pending:
            for receipt, grant in list(pending.candidates.items()):
                if grant.id == grant_id:
                    del pending.candidates[receipt]
