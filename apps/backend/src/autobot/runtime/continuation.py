"""Operations a pack asked to continue later (`ContinueLater`, ADR-033).

The first run of a message ends without knowing whether something outside the platform
happened (a booking whose answer was lost). `process_event` then answers what the pack
said, marks the conversation as busy (`conversation.pending_*`, outside `state`) and queues
`continue_event` for a few seconds later, all in the same transaction as the end of the
event. Each run of `continue_event` repeats the pack's call with the state and the message
it started with and the **same event id**, so the idempotency keys do not change; its
result is one of:

- final (anything but `ContinueLater`): its replies and actions are applied, the marker is
  cleared;
- `ContinueLater` again: the next run is queued after the next wait (`WAITS_S`), holding no
  worker slot meanwhile;
- the window is over, or the pack fails for good: `Pack.continuation.expired`.

Meanwhile any message of the contact is answered by `Pack.continuation.busy` and nothing
else (`process.process_event`). If the job is lost, the marker's deadline (`pending_until`)
is checked by the next message and by the sweep (`sweeps`), which runs the same expiry.
Replies of the continuation have their own idempotency keys (`stage="resume"`), and the
conversation row is locked while a run finishes, so a repeated job never answers twice.
"""

import copy
import dataclasses
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone

from autobot.channels.adapters import endpoint
from autobot.channels.base import InboundItem, parse_stored
from autobot.ops.logging import bind, contextual
from autobot.runtime.context import CalendarFactory, build_context, google_calendar
from autobot.runtime.identity import aliases_for
from autobot.runtime.jobs import CONTINUE_EVENT, process_event_queue
from autobot.runtime.locks import conversation_lock
from autobot.runtime.models import Channel, Contact, Conversation, InboundEvent
from autobot.runtime.outbound import create_replies, defer_sends
from autobot.runtime.queue import enqueue
from autobot.tenancy.registry import LoadedTenant, tenant_by_id
from autobot.tenancy.tx import tenant_tx
from core.actions import ContinueLater
from core.conversation import (
    CONTINUE_WAITS_S,
    CONTINUE_WINDOW,
    is_menu_command,
    menu_message,
    recovery_result,
)
from core.errors import TransientError
from core.limits import plan_sends
from core.messages import IncomingMessage
from core.pack import ContactInfo, PackResult
from core.replies import Text
from integrations.google_calendar import time_budget

log = logging.getLogger(__name__)

WAITS_S = CONTINUE_WAITS_S
WINDOW = CONTINUE_WINDOW
CALENDAR_BUDGET_S = 8.0

# What the contact reads if the pack's own `busy` hook fails: the operation is not lost.
FALLBACK_BUSY_TEXT = "Sigo con tu gestión, te aviso en cuanto la tenga."

Status = InboundEvent.Status


@dataclass(frozen=True)
class Pending:
    """What a run needs of an operation in progress, read in one transaction."""

    event: InboundEvent
    contact: Contact
    info: ContactInfo
    message: IncomingMessage
    state: dict[str, Any]
    step: int  # runs already made
    until: datetime
    lock: str


def begin(
    tenant: LoadedTenant,
    event: InboundEvent,
    conversation: Conversation,
    contact: Contact,
    snapshot: dict[str, Any],
    now: datetime,
) -> None:
    """Inside the transaction that ends the event: mark the conversation busy, keep what
    the runs need on the event and queue the first one. The caller saves `event`."""
    conversation.pending_event_id = event.id
    conversation.pending_until = now + WINDOW
    conversation.state = {}
    conversation.save(update_fields=["pending_event_id", "pending_until", "state"])
    event.effect_state = {
        **event.effect_state,
        "continuation": {"state": copy.deepcopy(snapshot), "step": 0},
    }
    _enqueue(tenant, event, contact, WAITS_S[0])


def _enqueue(tenant: LoadedTenant, event: InboundEvent, contact: Contact, wait_s: int) -> None:
    enqueue(
        CONTINUE_EVENT,
        {"tenant_id": str(tenant.id), "event_id": str(event.id)},
        queue=process_event_queue(tenant.pack),
        lock=conversation_lock(tenant.id, event.channel, contact.external_id),
        schedule_in={"seconds": wait_s},
    )


def _load(tenant: LoadedTenant, event_id: UUID) -> Pending | None:
    """The pending operation of `event_id`, or None if it is no longer pending. In its
    own `tenant_tx`."""
    from autobot.runtime import process

    with tenant_tx(tenant.id):
        conversation = Conversation.objects.filter(pending_event_id=event_id).first()
        if conversation is None or conversation.pending_until is None:
            return None
        event = InboundEvent.objects.get(id=event_id)
        contact = Contact.objects.get(id=conversation.contact_id)
        saved = event.effect_state.get("continuation")
        if not isinstance(saved, dict) or not isinstance(event.payload, dict):
            log.error("continuation of event %s has nothing to resume from", event_id)
            return None
        ep = endpoint(tenant, event.channel)
        item = parse_stored(ep.adapter, event.payload, ep.channel)
        if not isinstance(item, InboundItem):
            return None
        message = dataclasses.replace(item.message, received_at=event.received_at)
        state = saved.get("state")
        if is_menu_command(message):  # as the first run saw it
            message = menu_message(message.received_at)
        return Pending(
            event=event,
            contact=contact,
            info=process._contact_info(contact, aliases_for(contact)),
            message=message,
            state=state if isinstance(state, dict) else {},
            step=int(saved.get("step", 0)),
            until=conversation.pending_until,
            lock=conversation_lock(tenant.id, event.channel, contact.external_id),
        )


@contextual
def run(tenant_id: UUID, event_id: UUID, *, calendars: CalendarFactory = google_calendar) -> None:
    """One run of the operation of `event_id` (the `continue_event` job)."""
    tenant = tenant_by_id(tenant_id)
    if tenant is None:
        log.error("continue_event of an unknown tenant %s", tenant_id)
        return
    now = timezone.now()
    pending = _load(tenant, event_id)
    if pending is None:
        # Already finished (a repeated job), or nothing readable to resume from: then the
        # marker goes too, so the sweep does not queue it again for ever.
        _release(tenant, event_id)
        return
    bind(tenant=tenant.slug, channel=pending.event.channel, event_id=str(event_id))
    pack = tenant.pack
    if pack is None or tenant.is_degraded or pack.continuation is None:
        # Its pack cannot run now. Wait for the tenant to be fixed until the window ends;
        # then let go: the next message of the contact finds the conversation free.
        if now < pending.until and pending.step + 1 < len(WAITS_S):
            _again(tenant, pending, now)
        else:
            log.warning("continuation of event %s dropped: its tenant cannot run", event_id)
            _release(tenant, event_id)
        return

    result: PackResult | None
    try:
        ctx = build_context(
            tenant,
            Channel(pending.event.channel),
            contact=pending.info,
            state=copy.deepcopy(pending.state),
            event_id=event_id,
            calendars=calendars,
            last_attempt=True,
            followup=pending.step + 1,
        )
        with time_budget(CALENDAR_BUDGET_S):
            result = pack.handle_message(ctx, pending.message)
    except TransientError:
        result = PackResult(actions=[ContinueLater()])
    except Exception:
        log.exception("continuation of event %s failed for good: expiring it", event_id)
        result = None

    if result is not None and not any(isinstance(a, ContinueLater) for a in result.actions):
        _finish(tenant, pending, result, now)
    elif (
        result is not None
        and pending.step + 1 < len(WAITS_S)
        and now + timedelta(seconds=WAITS_S[pending.step + 1]) <= pending.until
    ):
        _again(tenant, pending, now)
    else:
        expire(tenant, pending.event.id, now, calendars=calendars)


def _again(tenant: LoadedTenant, pending: Pending, now: datetime) -> None:
    """Queue the next run, if the operation is still pending."""
    with tenant_tx(tenant.id):
        conversation = (
            Conversation.objects.select_for_update()
            .filter(pending_event_id=pending.event.id)
            .first()
        )
        if conversation is None:
            return
        event = InboundEvent.objects.select_for_update().get(id=pending.event.id)
        saved = dict(event.effect_state["continuation"])
        saved["step"] = pending.step + 1
        event.effect_state = {**event.effect_state, "continuation": saved}
        event.save(update_fields=["effect_state"])
        _enqueue(tenant, event, pending.contact, WAITS_S[min(saved["step"], len(WAITS_S) - 1)])


def expire(
    tenant: LoadedTenant,
    event_id: UUID,
    now: datetime | None = None,
    *,
    calendars: CalendarFactory = google_calendar,
) -> None:
    """The window of the operation is over: the pack tells the contact (and the owner) and
    the conversation is left free. Also used by `process_event` and the sweep when the job
    was lost. Without a pack that can run, it only releases the conversation."""
    now = now or timezone.now()
    pending = _load(tenant, event_id)
    if pending is None:
        _release(tenant, event_id)
        return
    pack = tenant.pack
    if pack is None or tenant.is_degraded or pack.continuation is None:
        _release(tenant, event_id)
        return
    try:
        ctx = build_context(
            tenant,
            Channel(pending.event.channel),
            contact=pending.info,
            state=copy.deepcopy(pending.state),
            event_id=event_id,
            calendars=calendars,
            last_attempt=True,
            followup=pending.step + 1,
        )
        result = pack.continuation.expired(ctx, pending.message)
    except Exception:
        log.exception("continuation of event %s: its expiry text failed", event_id)
        result = recovery_result()
    # The operation is over whatever the pack says: the conversation starts fresh.
    _finish(tenant, pending, dataclasses.replace(result, state={}), now)


def _release(tenant: LoadedTenant, event_id: UUID) -> None:
    """Clear the marker with nothing to say."""
    with tenant_tx(tenant.id):
        Conversation.objects.filter(pending_event_id=event_id).update(
            pending_event_id=None, pending_until=None
        )


def _finish(tenant: LoadedTenant, pending: Pending, result: PackResult, now: datetime) -> None:
    """Apply the final result: replies, actions and state, and clear the marker, in one
    transaction. Does nothing if the marker is already gone (a repeated job)."""
    from autobot.runtime import process

    assert tenant.pack is not None
    with tenant_tx(tenant.id):
        conversation = (
            Conversation.objects.select_for_update()
            .filter(pending_event_id=pending.event.id)
            .first()
        )
        if conversation is None:
            return
        event = InboundEvent.objects.get(id=pending.event.id)
        contact = Contact.objects.get(id=conversation.contact_id)
        replies = plan_sends(result.replies)
        messages = create_replies(tenant.id, contact, event, replies, stage="resume")
        messages += process.apply_actions(
            tenant, event.channel, result.actions, contact=contact, event=event, now=now
        )
        conversation.pending_event_id = None
        conversation.pending_until = None
        fields = ["pending_event_id", "pending_until", "updated_at"]
        if result.state is not None:
            conversation.state = result.state
            conversation.state_version = tenant.pack.state_version
            conversation.last_inbound_at = now
            fields += ["state", "state_version", "last_inbound_at"]
        conversation.save(update_fields=fields)
        defer_sends(tenant.id, messages)


def busy_result(
    tenant: LoadedTenant,
    event: InboundEvent,
    info: ContactInfo,
    state: dict[str, Any],
    message: IncomingMessage,
    calendars: CalendarFactory,
) -> PackResult:
    """What a message gets while its contact's operation is pending (replies only)."""
    assert tenant.pack is not None
    try:
        assert tenant.pack.continuation is not None
        ctx = build_context(
            tenant,
            Channel(event.channel),
            contact=info,
            state=copy.deepcopy(state),
            event_id=event.id,
            calendars=calendars,
        )
        result = tenant.pack.continuation.busy(ctx, message)
        return PackResult(replies=result.replies)
    except Exception:
        log.exception("event %s: the pack's busy answer failed", event.id)
        return PackResult(replies=[Text(FALLBACK_BUSY_TEXT)])
