"""Availability and idempotent booking under the runtime's calendar lock."""

import base64
import hashlib
import threading
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import cast

from core.errors import PermanentError
from core.pack import PackContext
from core.phone import event_belongs
from packs.salon.config import SalonConfig
from packs.salon.parser import parse_cfg
from packs.salon.ports import CalendarPort, CalEvent
from packs.salon.slots import add_minutes, compute_slots, merge_ranges


class SlotTaken(Exception):
    pass


AVAILABILITY_CACHE_TTL = timedelta(seconds=60)


class TTLCache:
    """Caché en memoria por proceso con expiración por TTL medida con el reloj del contexto."""

    def __init__(self, ttl: timedelta = AVAILABILITY_CACHE_TTL) -> None:
        self._ttl = ttl
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, date], tuple[tuple[CalEvent, ...], datetime]] = {}

    def get(self, key: tuple[str, date], now: datetime) -> tuple[CalEvent, ...] | None:
        now_utc = now.astimezone(UTC)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if now_utc >= expires_at:
                self._entries.pop(key, None)
                return None
            return value

    def set(self, key: tuple[str, date], value: Sequence[CalEvent], now: datetime) -> None:
        now_utc = now.astimezone(UTC)
        expires_at = now_utc + self._ttl
        with self._lock:
            expired = [k for k, (_, exp) in self._entries.items() if now_utc >= exp]
            for k in expired:
                del self._entries[k]
            self._entries[key] = (tuple(value), expires_at)

    def invalidate(self, key: tuple[str, date]) -> None:
        with self._lock:
            self._entries.pop(key, None)


availability_cache = TTLCache()


def invalidate_day(ctx: PackContext, day: date) -> None:
    """Invalida la caché de disponibilidad de un día concreto tras una escritura."""
    availability_cache.invalidate((configuration(ctx).calendar_id, day))


def calendar(ctx: PackContext) -> CalendarPort:
    return cast(CalendarPort, ctx.calendar)


def configuration(ctx: PackContext) -> SalonConfig:
    assert isinstance(ctx.config, SalonConfig)
    return ctx.config


def availability(
    ctx: PackContext,
    day: date,
    service_key: str,
    *,
    event: bool = False,
    busy: Sequence[CalEvent] | None = None,
    exclude: str | None = None,
) -> tuple[list[time], list[tuple[str, str]]]:
    """Free slots and the day's effective ranges. `exclude` is the gcal id of the
    appointment being moved: it does not block its own replacement."""
    cfg = configuration(ctx)
    now = ctx.clock.now()
    start = datetime.combine(day, time(), now.tzinfo)
    end = datetime.combine(day + timedelta(days=1), time(), now.tzinfo)
    if busy is None:
        key = (cfg.calendar_id, day)
        cached = availability_cache.get(key, now)
        if cached is None:
            cached = tuple(calendar(ctx).list_events(start, end))
            availability_cache.set(key, cached, now)
        events: Sequence[CalEvent] = cached
    else:
        events = busy
    if exclude is not None:
        events = [e for e in events if e.gcal_id != exclude]
    ranges = merge_ranges(cfg.spans(day, event=event))
    slots = compute_slots(day, cfg.services[service_key], ranges, events, now, cfg)
    special: list[tuple[str, str]] = []
    for item in events:
        if item.status == "cancelled" or item.start >= end or item.end <= start:
            continue
        if item.private.get("fp_key"):
            continue
        schedule = parse_cfg(item.summary)
        if schedule is None:
            continue
        kind, hours = schedule
        if kind == "closed":
            return slots, []
        special.extend(hours)
    if special:
        ranges = merge_ranges(special)
    return slots, ranges


def day_slots(
    ctx: PackContext,
    day: date,
    service_key: str,
    *,
    event: bool = False,
    busy: Sequence[CalEvent] | None = None,
    exclude: str | None = None,
) -> list[time]:
    return availability(ctx, day, service_key, event=event, busy=busy, exclude=exclude)[0]


def available_days(
    ctx: PackContext, service_key: str, *, event: bool = False, exclude: str | None = None
) -> list[date]:
    cfg, now = configuration(ctx), ctx.clock.now()
    days = (
        sorted(d for d in cfg.special_event.days if d >= now.date())
        if event
        else [now.date() + timedelta(days=n) for n in range(cfg.booking_window_days + 1)]
    )
    if not days:
        return []
    start = datetime.combine(days[0], time(), now.tzinfo)
    end = datetime.combine(days[-1] + timedelta(days=1), time(), now.tzinfo)
    busy = calendar(ctx).list_events(start, end)
    return [
        d for d in days if day_slots(ctx, d, service_key, event=event, busy=busy, exclude=exclude)
    ]


def contact_events(ctx: PackContext) -> Sequence[CalEvent]:
    assert ctx.contact is not None
    cfg, now = configuration(ctx), ctx.clock.now()
    end = now + timedelta(days=cfg.booking_window_days + 1)
    # Not gated on `special_event.active`: a client's appointment made while it was
    # active still exists after the owner turns it off, and must stay listable.
    if cfg.special_event.days:
        end = max(
            end,
            datetime.combine(max(cfg.special_event.days) + timedelta(days=1), time(), now.tzinfo),
        )
    return [
        e
        for e in calendar(ctx).list_contact_events(
            str(ctx.contact.id),
            ctx.contact.phone,
            now,
            end,
            external_id=ctx.contact.external_id,
            alias_ids=[str(key) for key in ctx.contact.alias_ids],
        )
        if e.start >= now
    ]


def reserve(
    ctx: PackContext,
    day: date,
    slot: time,
    service_key: str,
    name: str,
    *,
    event: bool = False,
    operation: str = "booking",
    exclude: str | None = None,
) -> CalEvent:
    assert ctx.contact is not None
    cfg = configuration(ctx)
    svc = cfg.services[service_key]
    key = ctx.idem.event(operation)
    gcal_id = event_id(ctx, operation)
    with ctx.lock(f"cal:{day.isoformat()}"):
        # One list answers both questions: is this operation's own event already there
        # (a retry whose answer was lost: it would otherwise look like a taken slot) and
        # which slots are free. Its id is almost never there, so a `get_event` first was
        # one more call to Google, with the day lock held, for nothing.
        now = ctx.clock.now()
        events = calendar(ctx).list_events(
            datetime.combine(day, time(), now.tzinfo),
            datetime.combine(day + timedelta(days=1), time(), now.tzinfo),
        )
        existing = next((e for e in events if e.gcal_id == gcal_id), None)
        if existing is not None:
            if existing.private.get("fp_key") != key or not event_belongs(
                existing.private, existing.description, str(ctx.contact.id), None, None
            ):
                raise PermanentError("Calendar id collision")
            return existing
        if slot not in day_slots(ctx, day, service_key, event=event, busy=events, exclude=exclude):
            invalidate_day(ctx, day)
            raise SlotTaken()
        start = datetime.combine(day, slot, ctx.clock.now().tzinfo)
        end = add_minutes(start, svc.duration_min)
        lines = [f"Nombre: {name}"]
        if ctx.contact.phone:
            lines.append(f"Telefono: {ctx.contact.phone}")
        lines += [f"Servicio: {service_key}", "Estado: confirmada"]
        raw = {
            "summary": f"{svc.name} - {name}",
            "description": "\n".join(lines),
            "start": {"dateTime": start.isoformat(), "timeZone": str(ctx.tenant.timezone)},
            "end": {"dateTime": end.isoformat(), "timeZone": str(ctx.tenant.timezone)},
            "extendedProperties": {
                "private": {
                    "fp_contact": str(ctx.contact.id),
                    "fp_key": key,
                    "fp_service": service_key,
                }
            },
        }
        result = calendar(ctx).insert_event(raw, gcal_id)
        invalidate_day(ctx, day)
        if (
            result.gcal_id != gcal_id
            # Compared as UTC instants: `==` between two zones is always False for a wall
            # time inside a DST fold (the repeated hour of October).
            or result.start.astimezone(UTC) != start.astimezone(UTC)
            or result.end.astimezone(UTC) != end.astimezone(UTC)
            or result.private.get("fp_key") != key
        ):
            raise PermanentError("Calendar did not confirm booking")
        return result


def event_id(ctx: PackContext, operation: str = "booking") -> str:
    digest = hashlib.sha256(f"{ctx.tenant.id}:{ctx.idem.event(operation)}".encode()).digest()
    return base64.b32hexencode(digest).decode().lower()[:32]
