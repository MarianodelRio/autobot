"""Reconciling ambiguous sends (ADR-026).

A send whose outcome is unknown (a Meta 5xx without a body, any Telegram 5xx, a timeout, a
worker killed in the middle) is left `unknown`. The first evidence comes from the
provider: a Meta delivery status turns it `sent` (`runtime/process.py`). Telegram has no
delivery status, and a status can also never come. So, periodically and per tenant:

- an `unknown` message older than `RECONCILE_WAIT` with no evidence of delivery (no
  provider id) is resent ONCE (`ambiguous_resends` 0 -> 1), through the normal send path
  (`send_message`: the contact's lock, the breaker, `expires_at`), and only if its class
  declares that a duplicate is harmless (`dup_policy`);
- one past its `expires_at` is not resent: it is marked `expired`;
- one whose delivery status is already stored (a pending `status` inbound_event that names
  it, waiting for `apply_status`) is left `unknown`: that job will settle it;
- a reply is not resent when the same contact already got a later reply, for a later
  incoming message, that went out (`sent`): it is closed as `expired`, with no apology
  and no incident, because an old reply behind newer ones is worse than none;
- if the resend is ambiguous again it stays `unknown` for a person.

Held owner notices (`Notification.Status.HELD`) that went stale are expired here too.
Only ids are used and logged.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.db.models import Q
from django.utils import timezone

from autobot.channels.adapters import endpoint
from autobot.channels.base import StatusItem, parse_stored
from autobot.channels.demo.doors import door
from autobot.runtime.jobs import OUTBOUND, SEND_MESSAGE
from autobot.runtime.models import (
    DEMO_CHANNELS,
    Channel,
    InboundEvent,
    Notification,
    OutboundMessage,
)
from autobot.runtime.outbound import (
    APOLOGY_PREFIX,
    MAX_AMBIGUOUS_RESENDS,
    RECONCILE_WAIT,
    SAFE_DUP_KINDS,
    message_lock,
    send_priority,
)
from autobot.runtime.queue import enqueue
from autobot.tenancy.registry import LoadedTenant, get_registry
from autobot.tenancy.tx import tenant_tx

log = logging.getLogger(__name__)

BATCH = 100  # per tenant and tick: a bounded amount of work
STATUS_BATCH = 500  # stored delivery statuses read per query
STATUS_SCAN_MAX = 20_000  # and at most this many per tenant and tick
Status = OutboundMessage.Status


@dataclass(frozen=True)
class ReconcileResult:
    resent: int = 0
    expired: int = 0
    held_expired: int = 0
    superseded: int = 0  # not resent: a later reply to the same contact already went out
    awaiting_status: int = 0  # left `unknown`: its delivery status is stored, not applied yet


def can_deliver(tenant: LoadedTenant, channel: str) -> bool:
    """Whether a send on `channel` would reach a provider (else it would only fail)."""
    if tenant.ambiguous or tenant.document.status == "offboarded":
        return False
    if channel == Channel.MAIN:
        return tenant.main_enabled
    return channel in DEMO_CHANNELS and door(Channel(channel)) is not None


def awaiting_status_refs(tenant: LoadedTenant, since: datetime, wanted: set[str]) -> set[str]:
    """Which of the `wanted` outbound ids a stored, still unapplied delivery status names
    (`apply_status` will settle them). The payload is read by the channel's adapter, never
    here. Pending statuses received since `since` are read in batches (`inbound_retention_idx`:
    a status arrives after its message) until every id is found, they run out or
    `STATUS_SCAN_MAX` were read, so a backlog of other statuses cannot hide the ones we need."""
    found: set[str] = set()
    after: tuple[datetime, UUID] | None = None
    scanned = 0
    while scanned < STATUS_SCAN_MAX and found != wanted:
        stored = InboundEvent.objects.filter(
            kind=InboundEvent.Kind.STATUS,
            status=InboundEvent.Status.PENDING,
            received_at__gte=since,
            payload__isnull=False,
        )
        if after is not None:
            stored = stored.filter(
                Q(received_at__gt=after[0]) | Q(received_at=after[0], id__gt=after[1])
            )
        batch = list(
            stored.order_by("received_at", "id").values_list(
                "id", "received_at", "channel", "payload"
            )[:STATUS_BATCH]
        )
        for event_id, received_at, channel, payload in batch:
            after = (received_at, event_id)
            if not isinstance(payload, dict):
                continue
            try:
                ep = endpoint(tenant, channel)
                item = parse_stored(ep.adapter, payload, ep.channel)
            except Exception:  # noqa: BLE001 - an unreadable status must not stop the rest
                continue
            if isinstance(item, StatusItem) and item.outbound_ref in wanted:
                found.add(item.outbound_ref)
        scanned += len(batch)
        if len(batch) < STATUS_BATCH:
            break
    return found


def superseded_ids(tenant: LoadedTenant, messages: list[OutboundMessage]) -> set[UUID]:
    """Of these doubtful messages, the ones whose contact got, on the same channel, a reply
    to a LATER incoming message that is `sent` (the event's `received_at` is strictly
    greater, so another bubble of the same reply never counts). Only replies that are not
    apologies and have an incoming event are judged; an apology or a reminder never counts
    as the later reply. One query for the whole batch."""
    judged = [
        m
        for m in messages
        if m.kind == OutboundMessage.Kind.REPLY
        and not m.idem_key.startswith(APOLOGY_PREFIX)
        and m.inbound_event is not None
    ]
    if not judged:
        return set()
    sent = (
        OutboundMessage.objects.filter(
            tenant_id=tenant.id,
            created_at__gt=min(m.created_at for m in judged),
            contact_id__in={m.contact_id for m in judged},
            kind=OutboundMessage.Kind.REPLY,
            status=Status.SENT,
        )
        .exclude(idem_key__startswith=APOLOGY_PREFIX)
        .values_list("contact_id", "channel", "inbound_event__received_at")
    )
    latest: dict[tuple[UUID, str], datetime] = {}
    for contact_id, channel, received_at in sent:
        if received_at is None:  # its event was purged: nothing to compare
            continue
        key = (contact_id, channel)
        if key not in latest or received_at > latest[key]:
            latest[key] = received_at
    out: set[UUID] = set()
    for m in judged:
        assert m.inbound_event is not None
        later = latest.get((m.contact_id, m.channel))
        if later is not None and later > m.inbound_event.received_at:
            out.add(m.id)
    return out


def reconcile_tenant(tenant: LoadedTenant, now: datetime | None = None) -> ReconcileResult:
    now = now or timezone.now()
    resent = expired = superseded = awaiting = 0
    with tenant_tx(tenant.id):
        # Served by `outbound_unknown_idx` (tenant, unknown_at) WHERE status = 'unknown'.
        rows = list(
            OutboundMessage.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("contact", "inbound_event")
            .filter(
                status=Status.UNKNOWN,
                unknown_at__lt=now - RECONCILE_WAIT,
                ambiguous_resends__lt=MAX_AMBIGUOUS_RESENDS,
                kind__in=SAFE_DUP_KINDS,
                provider_message_id__isnull=True,  # an id is evidence it was accepted
            )
            .order_by("unknown_at")[:BATCH]
        )
        todo: list[OutboundMessage] = []
        for message in rows:
            if message.expires_at is not None and now >= message.expires_at:
                message.status = Status.EXPIRED
                message.unknown_at = None
                message.last_error = "expired while ambiguous"
                message.save(update_fields=["status", "unknown_at", "last_error"])
                expired += 1
            else:
                todo.append(message)
        # Only for rows still to decide, and only when there are some.
        refs = (
            awaiting_status_refs(tenant, min(m.created_at for m in todo), {str(m.id) for m in todo})
            if todo
            else set()
        )
        later = superseded_ids(tenant, [m for m in todo if str(m.id) not in refs])
        for message in todo:
            if str(message.id) in refs:
                awaiting += 1
                continue  # its delivery is stored: `apply_status` resolves it
            if message.id in later:
                message.status = Status.EXPIRED
                message.unknown_at = None
                message.last_error = "superseded by a later reply"
                message.save(update_fields=["status", "unknown_at", "last_error"])
                superseded += 1
                continue
            if message.payload is None or not can_deliver(tenant, message.channel):
                continue  # nothing to send, or nowhere to send it: a person looks
            message.status = Status.PENDING
            message.unknown_at = None
            message.ambiguous_resends += 1
            message.last_error = "resent after an ambiguous send"
            message.save(update_fields=["status", "unknown_at", "ambiguous_resends", "last_error"])
            enqueue(
                SEND_MESSAGE,
                {"tenant_id": str(tenant.id), "outbound_id": str(message.id)},
                queue=OUTBOUND,
                lock=message_lock(tenant.id, message),
                priority=send_priority(message.kind),
            )
            resent += 1
    if resent or expired or superseded or awaiting:
        log.warning(
            "tenant %s: %s ambiguous sends resent once, %s expired, %s superseded by a later "
            "reply, %s waiting for a stored delivery status",
            tenant.slug,
            resent,
            expired,
            superseded,
            awaiting,
        )
    return ReconcileResult(resent, expired, 0, superseded, awaiting)


def expire_held(tenant_id: UUID, now: datetime | None = None) -> int:
    """Held owner notices older than `NOTICE_TTL` are stale: `expired`."""
    from autobot.runtime.notifications import NOTICE_TTL

    now = now or timezone.now()
    with tenant_tx(tenant_id):
        return Notification.objects.filter(
            status=Notification.Status.HELD, created_at__lt=now - NOTICE_TTL
        ).update(status=Notification.Status.EXPIRED, failed_at=now)


def reconcile_all(now: datetime | None = None) -> ReconcileResult:
    """Every tenant; one failing never stops the others."""
    now = now or timezone.now()
    resent = expired = held = superseded = awaiting = 0
    for tenant in get_registry().tenants:
        if tenant.ambiguous or tenant.document.status == "offboarded":
            continue
        try:
            result = reconcile_tenant(tenant, now)
            held += expire_held(tenant.id, now)
        except Exception:
            log.exception("reconcile of tenant %s failed", tenant.slug)
            continue
        resent += result.resent
        expired += result.expired
        superseded += result.superseded
        awaiting += result.awaiting_status
    return ReconcileResult(resent, expired, held, superseded, awaiting)
