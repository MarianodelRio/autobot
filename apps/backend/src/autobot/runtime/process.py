"""`process_event` and `apply_status`.

`process_event` runs one contact message in three steps, so no transaction is open
while the pack calls Calendar or the adapter calls the provider:

1. tx1: load the event (done if it is no longer `pending`), upsert the contact and load
   its conversation with the effective state (expiry and version).
2. No transaction: acknowledge, then the contact limit, the menu command or the pack.
3. tx2: save the state, create the outbound messages and the actions, mark the event and
   queue the sends; the jobs exist only if it commits.

Reprocessing an event is safe: replies are created only in tx2, and tx2 does nothing if
another run already finished the event.

A pack may end a message with `ContinueLater` (ADR-033): tx2 then also marks the conversation
busy and queues `continue_event` (`continuation.py`); until it finishes, the messages of that
contact get the pack's `busy` answer and nothing else.
"""

import copy
import dataclasses
import logging
import re
from typing import Any
from uuid import UUID

from django.db.models import F, Q
from django.utils import timezone

from autobot.channels.adapters import endpoint
from autobot.channels.base import InboundItem, StatusItem, parse_stored
from autobot.channels.demo.doors import allowed_identity, door
from autobot.channels.demo.notice import demo_first_contact_notice
from autobot.channels.ratelimit import WindowLimiter
from autobot.ops.logging import bind, contextual
from autobot.ops.state import record
from autobot.runtime import continuation
from autobot.runtime.context import CalendarFactory, build_context, google_calendar
from autobot.runtime.identity import aliases_for, phone_group
from autobot.runtime.jobs import OUTBOUND, RETRYABLE, SEND_NOTIFICATION
from autobot.runtime.models import (
    DEMO_CHANNELS,
    Channel,
    Contact,
    Conversation,
    InboundEvent,
    MetricEvent,
    Notification,
    OutboundMessage,
)
from autobot.runtime.outbound import create_proactive, create_replies, defer_sends
from autobot.runtime.queue import enqueue
from autobot.tenancy.registry import LoadedTenant, tenant_by_id
from autobot.tenancy.schema import PHONE
from autobot.tenancy.tx import tenant_tx
from core.actions import (
    Action,
    ContinueLater,
    NotifyOwner,
    RecordMetric,
    SendProactive,
    UpdateContact,
)
from core.conversation import (
    EffectiveState,
    degraded_result,
    effective_state,
    first_contact_notice,
    is_menu_command,
    menu_message,
    recovery_result,
    with_notice,
)
from core.errors import TransientError
from core.limits import plan_sends
from core.messages import IncomingMessage
from core.pack import ContactInfo, PackResult
from core.phone import phone_key
from core.proactive import ProactiveMessage
from core.replies import Reply, Text
from integrations.google_calendar import time_budget

log = logging.getLogger(__name__)

# What the contacts of a degraded tenant receive: its pack cannot run.
UNAVAILABLE_TEXT = "Ahora mismo no puedo atenderte; inténtalo más tarde."

# The most a message may spend on Google Calendar between all the attempts of one run
# (the client checks it before each attempt; ADR-023). Two attempts of 2.5 s fit, a whole
# second run does not: a slow Google costs a slot ~8 s, not a minute.
CALENDAR_BUDGET_S = 8.0

# More than 20 messages in 60 s from one contact are saved and not answered. The
# worker is a single process, so an in-memory window covers all its threads.
contact_limiter = WindowLimiter(limit=20, window_s=60)

Status = InboundEvent.Status
Sent = OutboundMessage.Status


@contextual
def process_event(
    tenant_id: UUID,
    event_id: UUID,
    *,
    last_attempt: bool,
    first_attempt: bool = True,
    calendars: CalendarFactory = google_calendar,
) -> None:
    tenant = tenant_by_id(tenant_id)
    if tenant is None:  # removed from tenants/ after the event was saved
        log.error("process_event of an unknown tenant %s: event left pending", tenant_id)
        return
    now = timezone.now()

    # ── tx1: load ─────────────────────────────────────────────────────────
    with tenant_tx(tenant.id):
        event = InboundEvent.objects.filter(id=event_id).first()
        if event is None or event.status != Status.PENDING:
            return  # already processed: a retry after tx2 committed
        bind(tenant=tenant.slug, channel=event.channel, event_id=str(event.id))
        ep = endpoint(tenant, event.channel)
        item = parse_stored(ep.adapter, _payload(event), ep.channel)
        if not isinstance(item, InboundItem):
            raise ValueError(f"event {event.id} holds no message")
        # The time it reached us: a Telegram callback has no date of its own.
        message = dataclasses.replace(item.message, received_at=event.received_at)
        # A known contact (almost every message) comes with its conversation in one query.
        conversation = (
            Conversation.objects.select_related("contact")
            .filter(
                tenant_id=tenant.id,
                contact__channel=event.channel,
                contact__external_id=item.external_id,
            )
            .first()
        )
        if conversation is not None:
            contact = conversation.contact
            _refresh_contact(contact, item, now)
        else:
            contact = _upsert_contact(tenant, event.channel, item, now)
            conversation, _ = Conversation.objects.get_or_create(
                tenant_id=tenant.id, contact=contact
            )
        effective = _effective_state(tenant, conversation, now)
        info = _contact_info(contact, aliases_for(contact))  # needs this tenant_tx
        informed = contact.notice_sent_at is not None
        pending_id, pending_until = conversation.pending_event_id, conversation.pending_until

    # An operation of this contact that the pack asked to continue later (ADR-033): past
    # its window (its job was lost) it ends now, and the message is handled as usual.
    if pending_id is not None and (pending_until is None or now > pending_until):
        continuation.expire(tenant, pending_id, now, calendars=calendars)
        pending_id = None

    # ── No transaction: acknowledge, then the pack ────────────────────────
    try:
        ep.adapter.acknowledge(_payload(event), ep.channel, ep.secrets)
    except Exception as e:  # never stops the message
        log.warning("acknowledge failed for event %s: %s", event.id, type(e).__name__)

    state = effective.state
    notices = effective.notices
    error = ""
    keep_conversation = False  # True: the conversation row is left as it was
    # A retried event was already counted on its first attempt.
    over_limit = contact_limiter.hit(str(contact.id)) if first_attempt else False
    if over_limit:
        log.warning("contact over its message limit: event %s saved, not answered", event.id)
        result, notices, keep_conversation = PackResult(), [], True
    elif tenant.pack is None or tenant.is_degraded:
        # Its conversation is left untouched, to go on once the tenant is fixed.
        result, notices, keep_conversation = PackResult([Text(UNAVAILABLE_TEXT)]), [], True
    elif pending_id is not None:
        # Whatever it writes (`menú` and an old button too) gets the pack's answer for
        # "still on it"; nothing else is opened and the pending operation is kept.
        result = continuation.busy_result(tenant, event, info, state, message, calendars)
        notices, keep_conversation = [], True
    else:
        if is_menu_command(message):
            state, message = {}, menu_message(message.received_at)
        result, error = _run_pack(
            tenant, event, info, state, message, last_attempt=last_attempt, calendars=calendars
        )

    # The first-layer privacy line, below the pack's menu every time it is shown, and
    # below the first reply a contact ever gets whatever it is; never below an error text
    # (the contact stays uninformed and gets it with the next reply).
    intro: str | None = None
    wanted = (result.menu or not informed) and not error
    if wanted and not over_limit and tenant.pack is not None and not tenant.is_degraded:
        intro = (
            demo_first_contact_notice()
            if event.channel in DEMO_CHANNELS
            else first_contact_notice(tenant.info)
        )

    # ── tx2: persist ──────────────────────────────────────────────────────
    try:
        _persist(
            tenant,
            event_id,
            contact,
            conversation,
            state,
            result,
            notices,
            error,
            keep_conversation=keep_conversation,
            now=now,
            intro=intro,
        )
    except RETRYABLE:
        raise  # a database hiccup: the job is retried
    except Exception as e:
        # Deterministic failure persisting the result (a reply over the channel limits,
        # a bad action...): retrying would fail the same way and leave the person with no
        # answer. Persist the recovery text instead and mark the event failed.
        log.exception("event %s: persisting the result failed: recovery text sent", event_id)
        _persist(
            tenant,
            event_id,
            contact,
            conversation,
            {},
            recovery_result(),
            [],
            f"persist: {type(e).__name__}",
            keep_conversation=keep_conversation,
            now=now,
        )


def abandon_event(tenant_id: UUID, event_id: UUID, error: str) -> None:
    """The job of a `pending` event will not run again (it kept killing its worker): mark
    it `failed`, with the recovery text for the contact when it can be built, through the
    same tx2 as a deterministic failure. If that cannot be done, the event is at least
    marked `failed`, so nothing leaves it `pending` and the sweep does not queue it again.
    Does nothing if the event is no longer `pending`."""
    tenant = tenant_by_id(tenant_id)
    if tenant is None:
        return
    now = timezone.now()
    try:
        if tenant.pack is None:
            raise LookupError("tenant without a pack")
        with tenant_tx(tenant.id):
            event = InboundEvent.objects.filter(id=event_id).first()
            if event is None or event.status != Status.PENDING:
                return
            ep = endpoint(tenant, event.channel)
            item = parse_stored(ep.adapter, _payload(event), ep.channel)
            if not isinstance(item, InboundItem):
                raise ValueError("not a message")
            contact = _upsert_contact(tenant, event.channel, item, now)
            conversation, _ = Conversation.objects.get_or_create(
                tenant_id=tenant.id, contact=contact
            )
        _persist(
            tenant,
            event_id,
            contact,
            conversation,
            {},
            recovery_result(),
            [],
            error,
            keep_conversation=False,
            now=now,
        )
    except Exception:
        log.exception("event %s: recovery text not created, marked failed", event_id)
        with tenant_tx(tenant.id):
            InboundEvent.objects.filter(id=event_id, status=Status.PENDING).update(
                status=Status.FAILED, error=error, processed_at=now
            )


def _persist(
    tenant: LoadedTenant,
    event_id: UUID,
    contact: Contact,
    conversation: Conversation,
    state: dict[str, Any],
    result: PackResult,
    notices: list[Reply],
    error: str,
    *,
    keep_conversation: bool,
    now: Any,
    intro: str | None = None,
) -> None:
    """tx2: save the state, the replies, the actions and the event outcome, and queue the
    sends, all in one transaction. `intro` (the privacy line) becomes the last line of the
    replies (`with_notice`); the first time, it marks the contact as informed in the same
    transaction."""
    with tenant_tx(tenant.id):
        event = InboundEvent.objects.select_for_update().get(id=event_id)
        if event.status != Status.PENDING:
            return  # another run finished it meanwhile: never answer twice
        later = (
            not keep_conversation
            and not error
            and any(isinstance(a, ContinueLater) for a in result.actions)
        )
        if later and (tenant.pack is None or tenant.pack.continuation is None):
            raise ValueError("the pack asked to continue later but declares no continuation")
        if not keep_conversation:
            assert tenant.pack is not None
            conversation.state = state if result.state is None else result.state
            conversation.state_version = tenant.pack.state_version
            conversation.last_inbound_at = now
            conversation.save(
                update_fields=["state", "state_version", "last_inbound_at", "updated_at"]
            )
        if intro is not None:
            # Atomic and first-write-wins: no need to read the contact again. Erasing a
            # contact also erases its events, so a contact erased meanwhile never gets here.
            Contact.objects.filter(id=contact.id, notice_sent_at__isnull=True).update(
                notice_sent_at=now
            )
        replies = [*notices, *result.replies]
        replies = plan_sends(with_notice(replies, intro) if intro else replies)
        messages = create_replies(tenant.id, contact, event, replies)
        actions: list[Action] = [a for a in result.actions if not isinstance(a, ContinueLater)]
        messages += apply_actions(
            tenant, event.channel, actions, contact=contact, event=event, now=now
        )
        if later:
            # `state` is what the pack was given: the runs of the continuation start from it.
            continuation.begin(tenant, event, conversation, contact, state, now)
        event.status = Status.FAILED if error else Status.DONE
        event.error = error
        event.processed_at = now
        event.save(update_fields=["status", "error", "processed_at", "effect_state"])
        defer_sends(tenant.id, messages)


def _run_pack(
    tenant: LoadedTenant,
    event: InboundEvent,
    contact: ContactInfo,
    state: dict[str, Any],
    message: IncomingMessage,
    *,
    last_attempt: bool,
    calendars: CalendarFactory,
) -> tuple[PackResult, str]:
    """The pack's result and, if it failed, the error recorded on the event. A
    `TransientError` is retried by the job; on its last attempt the contact gets the
    degraded text and the conversation keeps its state. Any other exception gets the
    recovery text and the state is reset."""
    assert tenant.pack is not None
    try:
        ctx = build_context(
            tenant,
            Channel(event.channel),
            contact=contact,
            # A copy: a pack that mutates ctx.state must not change what tx2 saves when it
            # returns state=None (the harness does the same).
            state=copy.deepcopy(state),
            event_id=event.id,
            calendars=calendars,
            last_attempt=last_attempt,
        )
        with time_budget(CALENDAR_BUDGET_S):
            result = tenant.pack.handle_message(ctx, message)
    except TransientError:
        _record_signal(tenant, event, failed=True)
        if not last_attempt:
            raise
        log.warning("event %s: transient error on the last attempt", event.id)
        # Not the recovery text: the conversation is intact, only something outside the
        # platform is not answering, so it keeps its state and the person tries again.
        return degraded_result(), "TransientError on the last attempt"
    except Exception as e:
        _record_signal(tenant, event, failed=True)
        # Sentry, once configured takes it from this log record.
        log.exception("event %s: unexpected error in pack %s", event.id, tenant.pack.name)
        return recovery_result(), type(e).__name__
    # Outside the try: a failure of the health signal is not a failure of the pack. An
    # operation left to continue later means something outside did not answer.
    _record_signal(tenant, event, failed=any(isinstance(a, ContinueLater) for a in result.actions))
    return result, ""


def _record_signal(tenant: LoadedTenant, event: InboundEvent, *, failed: bool) -> None:
    """The tenant's health signal; it never breaks the conversation."""
    try:
        record(tenant.id, event.channel, failed=failed)
    except Exception:
        log.warning("could not record the health signal of tenant %s", tenant.slug, exc_info=True)


def apply_actions(
    tenant: LoadedTenant,
    channel: str,
    actions: list[Action],
    *,
    contact: Contact | None,
    event: InboundEvent | None,
    now: Any,
) -> list[OutboundMessage]:
    """Apply a pack's actions inside the caller's tenant_tx. `channel` is where they come
    from: a proactive message only ever reaches a contact of that same channel.
    Returns the proactive messages to send."""
    messages: list[OutboundMessage] = []
    for action in actions:
        match action:
            case UpdateContact():
                if contact is None:
                    log.warning("UpdateContact without a contact ignored")
                    continue
                if action.display_name is not None:
                    contact.display_name = action.display_name[:200]
                contact.save(update_fields=["display_name"])
            case SendProactive():
                target = _proactive_target(tenant, channel, action)
                if target is None:
                    continue
                proactive = ProactiveMessage(action.template, action.params, action.button_payloads)
                row = create_proactive(
                    tenant.id, target, proactive, action.idem_key, event, not_after=action.not_after
                )
                if row is not None:
                    messages.append(row)
            case NotifyOwner():
                _notify_owner(tenant, channel, action, contact)
            case RecordMetric():
                _record_metric(tenant, action)
            case ContinueLater():
                # Only `process_event` can continue a message (`_persist`).
                log.warning("ContinueLater outside a message ignored")
    return messages


def _proactive_target(tenant: LoadedTenant, channel: str, action: SendProactive) -> Contact | None:
    """The contact a proactive message goes to, by its own channel, or None if it
    must not be sent: unknown, opted out, unreachable, or on another channel than the one
    the action came from."""
    ref = action.to
    if ref.contact_id is not None:
        target = Contact.objects.filter(id=ref.contact_id).first()
    else:
        target = _contact_by_phone(tenant, channel, str(ref.phone))
    if target is None:
        log.info("proactive %s not sent: no contact for it", action.template.name)
        return None
    if target.channel != channel:
        log.warning("proactive %s not sent: contact of another channel", action.template.name)
        return None
    if channel in DEMO_CHANNELS:
        door_ = door(Channel(channel))
        if door_ is None or not allowed_identity(door_, target.external_id, target.phone_e164):
            log.info("demo proactive not sent: contact no longer has access to this door")
            return None
    if (
        channel == Channel.MAIN
        and tenant.document.channel is not None
        and tenant.document.channel.type == "whatsapp"
    ):
        number = phone_key(
            target.phone_e164 or (target.external_id if target.external_id.isdecimal() else "")
        )
        if number and any(c.unreachable for c in phone_group(tenant.id, number)):
            log.info("proactive not sent: linked phone identity is unreachable")
            return None
    if target.unreachable:
        log.info("proactive %s not sent: contact unreachable", action.template.name)
        return None
    return target


def _contact_by_phone(tenant: LoadedTenant, channel: str, phone: str) -> Contact | None:
    """A phone with no contact yet (manual bookings): only on a WhatsApp main
    channel; elsewhere it is logged and not sent."""
    digits = re.sub(r"[\s+]", "", phone)
    if (
        channel != Channel.MAIN
        or tenant.document.channel is None
        or tenant.document.channel.type != "whatsapp"
    ):
        log.info("proactive to a phone not sent: only possible on a WhatsApp main channel")
        return None
    if not PHONE.match(digits):
        log.warning("proactive to a malformed phone not sent")
        return None
    e164 = f"+{digits}"
    same_phone = list(
        Contact.objects.filter(channel=Channel.MAIN)
        .filter(Q(phone_e164=e164) | Q(external_id=digits))
        .order_by(F("last_activity_at").desc(nulls_last=True))
    )
    if any(c.unreachable for c in same_phone):
        # The same person may have a BSUID contact and one made from the phone: an
        # unreachable mark on either one counts.
        log.info("proactive to a phone not sent: that phone is unreachable")
        return None
    if same_phone:
        return same_phone[0]
    contact, _ = Contact.objects.get_or_create(
        tenant_id=tenant.id,
        channel=Channel.MAIN,
        external_id=digits,
        defaults={"phone_e164": e164},
    )
    return contact


def _notify_owner(
    tenant: LoadedTenant, channel: str, action: NotifyOwner, contact: Contact | None = None
) -> None:
    """Queue the notice if the owner wants this kind; `send_notification` is what
    actually checks whether a chat is connected, and only logs it if not. A demo
    tenant's owner receives it the same way as a real one. Delivery is
    `send_notification`, which reads `audience`."""
    owner = tenant.document.owner
    if owner is None or action.kind not in owner.notify:
        log.info("NotifyOwner %s only logged: the owner does not receive it", action.kind)
        return
    row = Notification(
        tenant_id=tenant.id,
        idem_key=action.idem_key,
        audience=Notification.Audience.OWNER,
        kind=action.kind[:64],
        contact=contact,
        text=action.text,
    )
    Notification.objects.bulk_create([row], ignore_conflicts=True)
    if Notification.objects.filter(id=row.id).exists():
        enqueue(
            SEND_NOTIFICATION,
            {"tenant_id": str(tenant.id), "notification_id": str(row.id)},
            queue=OUTBOUND,
            lock=f"owner:{tenant.id}",
        )


def _record_metric(tenant: LoadedTenant, action: RecordMetric) -> None:
    """A plain business event, for the owner's periodic summary
    (`autobot.runtime.summary`): no queue, no external call, just a row."""
    row = MetricEvent(
        tenant_id=tenant.id, idem_key=action.idem_key, kind=action.kind[:64], value=action.value
    )
    MetricEvent.objects.bulk_create([row], ignore_conflicts=True)


@contextual
def apply_status(tenant_id: UUID, event_id: UUID) -> None:
    """A delivery status from the provider updates its outbound_message: found by
    `outbound_ref` (our id) or by the provider's id."""
    tenant = tenant_by_id(tenant_id)
    if tenant is None:
        log.error("apply_status of an unknown tenant %s: event left pending", tenant_id)
        return
    with tenant_tx(tenant.id):
        event = InboundEvent.objects.select_for_update().filter(id=event_id).first()
        if event is None or event.status != Status.PENDING:
            return
        bind(tenant=tenant.slug, channel=event.channel, event_id=str(event.id))
        ep = endpoint(tenant, event.channel)
        item = parse_stored(ep.adapter, _payload(event), ep.channel)
        if not isinstance(item, StatusItem):
            raise ValueError(f"event {event.id} holds no status")
        message = _outbound_of(item)
        if message is None:
            log.info("status for an unknown outbound message (event %s)", event.id)
        else:
            _update_from_status(message, item)
        event.status = Status.DONE
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "processed_at"])


def _outbound_of(item: StatusItem) -> OutboundMessage | None:
    if item.outbound_ref:
        try:
            ref = UUID(item.outbound_ref)
        except ValueError:
            ref = None
        if ref is not None:
            found = OutboundMessage.objects.select_for_update().filter(id=ref).first()
            if found is not None:
                return found
    return (
        OutboundMessage.objects.select_for_update()
        .filter(provider_message_id=item.provider_message_id)
        .first()
    )


def _update_from_status(message: OutboundMessage, item: StatusItem) -> None:
    """`sent`, `delivered` and `read` prove the message left: an `unknown` (or a status
    that overtook our own `sent`) becomes `sent`. `failed` turns a sent message into
    `failed`. Pricing is kept whenever it comes. A `discarded` message (ADR-031) follows the
    same rule: a status that proves delivery is real evidence and moves it to `sent`; a later
    `failed` leaves it `discarded` (a person already decided it was not going out)."""
    if item.status == "failed":
        if message.status in (Sent.SENT, Sent.UNKNOWN, Sent.SENDING):
            message.status = Sent.FAILED
            message.failed_at = timezone.now()
            message.last_error = f"status failed: {item.error or '?'}"
    elif message.status != Sent.FAILED:
        if message.status != Sent.SENT:
            # Ambiguous (or retrying) and now proven: nothing left to resolve.
            message.unknown_at = None
            message.last_error = ""
        message.status = Sent.SENT
        message.sent_at = message.sent_at or timezone.now()
    message.provider_message_id = message.provider_message_id or item.provider_message_id
    if item.pricing_category is not None:
        message.pricing_category = item.pricing_category
    if item.billable is not None:
        message.billable = item.billable
    message.save(
        update_fields=[
            "status",
            "last_error",
            "unknown_at",
            "failed_at",
            "sent_at",
            "provider_message_id",
            "pricing_category",
            "billable",
        ]
    )


def _upsert_contact(tenant: LoadedTenant, channel: str, item: InboundItem, now: Any) -> Contact:
    """By (tenant, channel, external_id). The phone is refreshed when the provider gives
    it; the provider's name only fills an empty one, so a name the pack set (UpdateContact)
    is kept."""
    contact, created = Contact.objects.get_or_create(
        tenant_id=tenant.id,
        channel=channel,
        external_id=item.external_id,
        defaults={
            "phone_e164": item.phone,
            "display_name": item.display_name or "",
            "last_activity_at": now,
        },
    )
    if not created:
        _refresh_contact(contact, item, now)
    return contact


def _refresh_contact(contact: Contact, item: InboundItem, now: Any) -> None:
    if item.phone:
        contact.phone_e164 = item.phone
    if item.display_name and not contact.display_name:
        contact.display_name = item.display_name
    contact.last_activity_at = now
    contact.unreachable = False  # the contact just wrote: reachable again
    contact.save(update_fields=["phone_e164", "display_name", "last_activity_at", "unreachable"])


def _effective_state(tenant: LoadedTenant, conversation: Conversation, now: Any) -> EffectiveState:
    if tenant.pack is None or tenant.is_degraded:
        return EffectiveState(dict(conversation.state or {}))
    effective = effective_state(
        conversation.state or {},
        conversation.state_version,
        conversation.last_inbound_at,
        pack_state_version=tenant.pack.state_version,
        timeout_min=tenant.pack.conversation_timeout_min,
        now=now,
    )
    if effective.reset == "version":
        log.info("conversation state reset: the pack's state_version changed")
    return effective


def _contact_info(contact: Contact, aliases: tuple[UUID, ...]) -> ContactInfo:
    """What the pack sees of the contact. `aliases` are computed by the caller inside its
    own `tenant_tx`."""
    return ContactInfo(
        id=contact.id,
        external_id=contact.external_id,
        phone=contact.phone_e164,
        display_name=contact.display_name or None,
        alias_ids=aliases,
    )


def _payload(event: InboundEvent) -> dict[str, Any]:
    if not isinstance(event.payload, dict):
        raise ValueError(f"event {event.id} has no payload")
    return event.payload
