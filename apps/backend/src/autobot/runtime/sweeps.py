"""Safety-net sweeps run by `ops_check`: work that got stuck without anybody noticing.

Jobs are enqueued atomically with their rows (`runtime/queue.py`), so these should find
nothing; they exist for the day a worker dies in a bad spot or a job is lost. Only ids
are used and logged, never personal data.

- outbound `sending` with no live job: a run cut while talking to the provider; the
  outcome is unknown, so it becomes `unknown` (never resent blindly, ops resolves it).
- outbound `pending` older than 10 minutes with no live job: `send_message` is
  idempotent by the message state, so it is queued again.
- inbound_event `pending` older than 5 minutes with no live job: reported to ops and,
  when recent, queued again. `process_event`/`apply_status` are idempotent by the event
  status (tx2 does nothing if it is no longer `pending`) and replies are created only
  there. The re-queue window (1 hour) bounds a poison event that would fail forever: past
  it, a person decides.
- a conversation with an operation to continue later (`pending_until`, ADR-033) and no live
  `continue_event` job: queued again at once. Past its deadline, that run ends the operation
  (the pack tells the contact and the owner), so a lost job never leaves a contact waiting.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.db import connection, transaction
from django.utils import timezone

from autobot.channels.adapters import endpoint
from autobot.channels.base import InboundItem, parse_stored
from autobot.runtime.jobs import (
    APPLY_STATUS,
    CONTINUE_EVENT,
    INBOUND,
    OUTBOUND,
    PROCESS_EVENT,
    SEND_MESSAGE,
    process_event_queue,
)
from autobot.runtime.locks import conversation_lock
from autobot.runtime.models import Contact, Conversation, InboundEvent, OutboundMessage
from autobot.runtime.outbound import message_lock, send_priority
from autobot.runtime.queue import enqueue
from autobot.tenancy.registry import LoadedTenant
from autobot.tenancy.tx import tenant_tx

log = logging.getLogger(__name__)

OUTBOUND_STUCK_AFTER = timedelta(minutes=10)
OUTBOUND_REQUEUE_WINDOW = timedelta(hours=24)
INBOUND_STUCK_AFTER = timedelta(minutes=5)
INBOUND_REQUEUE_WINDOW = timedelta(hours=1)

MAX_PER_SWEEP = 200  # a bounded amount of work per tick


@dataclass(frozen=True)
class SweepResult:
    outbound_unknown: int = 0
    outbound_requeued: int = 0
    outbound_stuck: int = 0  # pending with no live job and not requeued (too old)
    inbound_requeued: int = 0
    inbound_stuck: int = 0  # pending with no live job (requeued or not)
    continuation_requeued: int = 0  # an operation to continue later whose job was lost


LiveJobs = dict[tuple[str, str], set[str]]  # (task, tenant_id) -> live ids

_TASKS = (SEND_MESSAGE, PROCESS_EVENT, APPLY_STATUS, CONTINUE_EVENT)


def all_live_jobs() -> LiveJobs:
    """The live jobs of every tenant and sweep task in one query (`procrastinate_jobs` has
    no RLS). It is a snapshot taken before the rows are read: a job queued after it is not
    in it, so the sweeps look again at the few candidates before acting (`_dead`)."""
    live: LiveJobs = {}
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT task_name, args->>'tenant_id',
            COALESCE(args->>'outbound_id', args->>'event_id')
            FROM procrastinate_jobs
            WHERE status IN ('todo', 'doing') AND task_name = ANY(%s)""",
            [list(_TASKS)],
        )
        for task_name, tenant_id, item_id in cursor.fetchall():
            live.setdefault((task_name, tenant_id), set()).add(item_id)
    return live


def _dead(
    tasks: tuple[str, ...], tenant_id: UUID, live: LiveJobs | None, ids: set[str]
) -> set[str]:
    """Of `ids` (candidates read from the tenant's rows), those with no live job of any of
    `tasks`. The snapshot only discards the alive ones; what is left is checked again with
    one query, so a job queued after the snapshot never gets its row queued twice."""
    live = live or {}
    candidates = ids.copy()
    for task in tasks:
        candidates -= live.get((task, str(tenant_id)), set())
    if not candidates:
        return set()
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT COALESCE(args->>'outbound_id', args->>'event_id') FROM procrastinate_jobs
            WHERE task_name = ANY(%s) AND status IN ('todo', 'doing')
            AND args->>'tenant_id' = %s
            AND COALESCE(args->>'outbound_id', args->>'event_id') = ANY(%s)""",
            [list(tasks), str(tenant_id), sorted(candidates)],
        )
        return candidates - {row[0] for row in cursor.fetchall()}


def sweep_tenant(
    tenant: LoadedTenant, now: datetime | None = None, live: LiveJobs | None = None
) -> SweepResult:
    with tenant_tx(tenant.id):
        return sweep_in_tx(tenant, now, live)


def sweep_in_tx(
    tenant: LoadedTenant, now: datetime | None = None, live: LiveJobs | None = None
) -> SweepResult:
    """The three sweeps inside the caller's `tenant_tx`. Each one runs in a savepoint: a
    failing one is logged and undone without stopping the others nor the caller's work."""
    now = now or timezone.now()
    unknown = requeued = stuck = in_requeued = in_stuck = continued = 0
    try:
        with transaction.atomic():
            unknown, requeued, stuck = _sweep_outbound(tenant, now, live)
    except Exception:
        log.exception("outbound sweep of tenant %s failed", tenant.slug)
    try:
        with transaction.atomic():
            in_requeued, in_stuck = _sweep_inbound(tenant, now, live)
    except Exception:
        log.exception("inbound sweep of tenant %s failed", tenant.slug)
    try:
        with transaction.atomic():
            continued = _sweep_continuations(tenant, live)
    except Exception:
        log.exception("continuation sweep of tenant %s failed", tenant.slug)
    return SweepResult(unknown, requeued, stuck, in_requeued, in_stuck, continued)


def _sweep_outbound(
    tenant: LoadedTenant, now: datetime, live: LiveJobs | None
) -> tuple[int, int, int]:
    unknown = requeued = stuck = 0
    rows = list(
        OutboundMessage.objects.select_for_update(skip_locked=True)
        .select_related("contact")
        .filter(
            status__in=[OutboundMessage.Status.SENDING, OutboundMessage.Status.PENDING],
            created_at__lt=now - OUTBOUND_STUCK_AFTER,
        )
        .order_by("created_at")[:MAX_PER_SWEEP]
    )
    dead = _dead((SEND_MESSAGE,), tenant.id, live, {str(m.id) for m in rows})
    for message in rows:
        if str(message.id) not in dead:
            continue
        if message.status == OutboundMessage.Status.SENDING:
            message.status = OutboundMessage.Status.UNKNOWN
            message.unknown_at = now
            message.last_error = "stuck while sending: no job left"
            message.save(update_fields=["status", "unknown_at", "last_error"])
            log.warning("outbound %s was stuck sending: left unknown", message.id)
            unknown += 1
        elif message.created_at >= now - OUTBOUND_REQUEUE_WINDOW:
            enqueue(
                SEND_MESSAGE,
                {"tenant_id": str(tenant.id), "outbound_id": str(message.id)},
                queue=OUTBOUND,
                lock=message_lock(tenant.id, message),
                priority=send_priority(message.kind),
            )
            log.warning("outbound %s was pending with no job: queued again", message.id)
            requeued += 1
        else:
            stuck += 1
    return unknown, requeued, stuck


def _sweep_inbound(tenant: LoadedTenant, now: datetime, live: LiveJobs | None) -> tuple[int, int]:
    requeued = stuck = 0
    events = list(
        InboundEvent.objects.filter(
            status=InboundEvent.Status.PENDING,
            received_at__lt=now - INBOUND_STUCK_AFTER,
        ).order_by("received_at")[:MAX_PER_SWEEP]
    )
    dead = _dead((PROCESS_EVENT, APPLY_STATUS), tenant.id, live, {str(e.id) for e in events})
    for event in events:
        if str(event.id) not in dead:
            continue
        stuck += 1
        if event.received_at < now - INBOUND_REQUEUE_WINDOW or not isinstance(event.payload, dict):
            log.error("inbound event %s pending with no job: not queued again", event.id)
            continue
        try:
            ep = endpoint(tenant, event.channel)
            item = parse_stored(ep.adapter, event.payload, ep.channel)
        except Exception as e:  # a payload that no longer parses: a person looks at it
            log.error("inbound event %s not queued again: %s", event.id, type(e).__name__)
            continue
        ids = {"tenant_id": str(tenant.id), "event_id": str(event.id)}
        if isinstance(item, InboundItem):
            lock = conversation_lock(tenant.id, event.channel, item.external_id)
            enqueue(PROCESS_EVENT, ids, queue=process_event_queue(tenant.pack), lock=lock)
        else:
            enqueue(APPLY_STATUS, ids, queue=INBOUND)
        log.warning("inbound event %s was pending with no job: queued again", event.id)
        requeued += 1
    return requeued, stuck


def _sweep_continuations(tenant: LoadedTenant, live: LiveJobs | None) -> int:
    requeued = 0
    pending = list(
        Conversation.objects.filter(pending_until__isnull=False).order_by("pending_until")[
            :MAX_PER_SWEEP
        ]
    )
    dead = _dead((CONTINUE_EVENT,), tenant.id, live, {str(c.pending_event_id) for c in pending})
    for conversation in pending:
        if str(conversation.pending_event_id) not in dead:
            continue
        contact = Contact.objects.get(id=conversation.contact_id)
        enqueue(
            CONTINUE_EVENT,
            {"tenant_id": str(tenant.id), "event_id": str(conversation.pending_event_id)},
            queue=process_event_queue(tenant.pack),
            lock=conversation_lock(tenant.id, contact.channel, contact.external_id),
        )
        log.warning(
            "continuation of event %s had no job: queued again", conversation.pending_event_id
        )
        requeued += 1
    return requeued
