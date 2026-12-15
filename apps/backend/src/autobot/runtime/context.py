"""The `PackContext` the runtime gives a pack: everything external reaches
the pack through it.

- `ctx.lock(key)`: a PostgreSQL session advisory lock, taken outside any
  transaction and prefixed with the tenant and the bound calendar.
- `ctx.idem`: idempotency keys bound to the event being processed (`None` in periodic
  handlers, which only use `stable`).
- `ctx.calendar`: only for packs that `needs_calendar`, bound by the runtime to
  `config.calendar_id`: a real tenant's own calendar on `main`, or a demo tenant's
  single calendar on whichever channel reaches it. The pack never picks a calendar nor
  knows whether the business is a demo.
"""

import hashlib
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import Error as DatabaseError
from django.db import connections

from autobot.ops.state import record_calendar
from autobot.runtime.effects import StoredEffects
from autobot.runtime.models import Channel
from autobot.tenancy.registry import LoadedTenant
from core.clock import SystemClock
from core.errors import TransientError
from core.idem import IdemKeys
from core.pack import ContactInfo, PackContext
from integrations.google_calendar import CalendarClient, credit_budget

log = logging.getLogger(__name__)

LOCK_TIMEOUT_S = 10.0
LOCK_POLL_S = 0.1

type CalendarFactory = Callable[[str], Any]


class CalendarUnavailable(RuntimeError):
    """The pack needs a calendar and this channel has none it may use."""


def google_calendar(
    calendar_id: str,
    *,
    timezone: str = "Europe/Madrid",
    observe: Callable[[str], None] | None = None,
) -> CalendarClient:
    return CalendarClient(
        calendar_id,
        credentials_file=settings.GOOGLE_SERVICE_ACCOUNT_FILE,
        timezone=timezone,
        observe=observe,
    )


def build_context(
    tenant: LoadedTenant,
    channel: Channel,
    *,
    contact: ContactInfo | None,
    state: Mapping[str, Any],
    event_id: UUID | None,
    calendars: CalendarFactory = google_calendar,
    last_attempt: bool = False,
    followup: int = 0,
) -> PackContext:
    """A context for one pack call: a message (`event_id` set) or a periodic handler
    (`contact=None`, `state={}`, `event_id=None`)."""
    if tenant.pack is None or tenant.config is None:
        raise RuntimeError(f"tenant {tenant.slug} is degraded: it has no pack to run")
    calendar_id = bound_calendar_id(tenant, channel)
    info = tenant.info
    extra = {"tenant": info.slug, "channel": str(channel), "event_id": str(event_id or "")}
    return PackContext(
        tenant=info,
        config=tenant.config,
        data=tenant.data,
        contact=contact,
        state=state,
        clock=SystemClock(info.timezone),
        calendar=(
            google_calendar(
                calendar_id,
                timezone=str(info.timezone),
                observe=lambda status: record_calendar(tenant.id, str(channel), status),
            )
            if calendar_id is not None and calendars is google_calendar
            else calendars(calendar_id)
            if calendar_id is not None
            else None
        ),
        lock=lambda key: advisory_lock(f"{info.id}:{calendar_id or '-'}:{key}"),
        idem=IdemKeys(event_id),
        effects=StoredEffects(info.id, event_id, contact.id, str(channel), calendar_id)
        if event_id is not None and contact is not None
        else None,
        can_contact_by_phone=(
            channel == Channel.MAIN
            and tenant.document.channel is not None
            and tenant.document.channel.type == "whatsapp"
        ),
        log=logging.LoggerAdapter(logging.getLogger(f"packs.{tenant.pack.name}"), extra),
        last_attempt=last_attempt,
        followup=followup,
    )


def bound_calendar_id(tenant: LoadedTenant, channel: Channel) -> str | None:
    """The calendar a pack may use on this channel, or None if it needs none.

    A demo tenant has a single calendar (`config.calendar_id`), used on whichever
    channel reaches it. A non-demo tenant only ever uses it on `main`; any other
    channel has no calendar available to it.
    """
    if tenant.pack is None or not tenant.pack.needs_calendar:
        return None
    if tenant.is_demo or channel == Channel.MAIN:
        calendar_id = getattr(tenant.config, "calendar_id", None)
        if not calendar_id:
            raise CalendarUnavailable(f"tenant {tenant.slug} has no calendar_id")
        return str(calendar_id)
    raise CalendarUnavailable(f"tenant {tenant.slug} has no calendar on channel {channel}")


@contextmanager
def advisory_lock(key: str) -> Iterator[None]:
    """`pg_try_advisory_lock` in a loop for up to LOCK_TIMEOUT_S, on the default
    connection with no transaction open (a session lock outlives commits, and holding a
    transaction during the pack's external calls is forbidden). Not acquired in time →
    `TransientError`, so the job is retried or, on its last attempt, the pack continues it
    later. The time waited is credited back to the Calendar budget. Always released."""
    connection = connections["default"]
    if connection.in_atomic_block:
        raise RuntimeError("ctx.lock must not be taken inside a transaction")
    lock_id = _lock_id(key)
    started = time.monotonic()
    deadline = started + LOCK_TIMEOUT_S
    with connection.cursor() as cursor:
        while True:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [lock_id])
            (acquired,) = cursor.fetchone() or (False,)
            if acquired:
                # The wait was for other contacts, not for Google: it does not count against
                # the message's Calendar budget (ADR-033). At most `LOCK_TIMEOUT_S` per lock.
                credit_budget(time.monotonic() - started)
                break
            if time.monotonic() >= deadline:
                raise TransientError("lock not acquired in time")
            time.sleep(LOCK_POLL_S)
    try:
        yield
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [lock_id])
                (released,) = cursor.fetchone() or (False,)
            if not released:  # e.g. the session was lost while the pack ran
                log.warning("Advisory lock was no longer held when releasing it")
        except DatabaseError as e:
            # Closing the session releases its advisory locks.
            log.warning("Advisory unlock failed (%s): closing the connection", type(e).__name__)
            with suppress(DatabaseError):  # never hide the block's own exception
                connection.close()


def _lock_id(key: str) -> int:
    """A signed 64-bit id for PostgreSQL. The key may hold a tenant and a calendar id,
    but only its hash reaches the database."""
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
