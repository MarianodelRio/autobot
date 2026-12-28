"""Pure slot engine."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol

from core.dates import minutes_of, parse_hhmm
from packs.salon.parser import parse_cfg, parse_phone
from packs.salon.ports import CalEvent

# With a single span, slots from this time on count as afternoon.
AFTERNOON_START = time(14)


class ServiceRules(Protocol):
    @property
    def duration_min(self) -> int: ...
    @property
    def client_presence_min(self) -> int: ...


class SlotRules(Protocol):
    @property
    def slot_step_min(self) -> int: ...
    @property
    def min_notice_min(self) -> int: ...


def generate_slots(start: str, end: str, presence_min: int = 30, step_min: int = 30) -> list[time]:
    if min(presence_min, step_min) <= 0:
        raise ValueError("slot lengths must be positive")
    minute = minutes_of(start)
    last = minutes_of(end)  # "24:00" closes at midnight
    slots: list[time] = []
    while minute + presence_min <= last:
        slots.append(time(minute // 60, minute % 60))
        minute += step_min
    return slots


def _hhmm(minutes: int) -> str:
    if minutes == 24 * 60:
        return "24:00"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def merge_ranges(ranges: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """Fuses contiguous or overlapping 'HH:MM'-'HH:MM' spans into continuous ones, so a
    slot search can offer a booking that crosses their boundary."""
    if not ranges:
        return []
    spans = sorted((minutes_of(start), minutes_of(end)) for start, end in ranges)
    merged = [list(spans[0])]
    for start, end in spans[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(_hhmm(start), _hhmm(end)) for start, end in merged]


def add_minutes(at: datetime, minutes: int) -> datetime:
    """`at` plus real elapsed minutes, through UTC: adding a `timedelta` straight to a
    zone-aware datetime only shifts its wall clock, which on a DST change is not the
    same number of real minutes (the October fold repeats an hour; the March gap skips
    one)."""
    return (at.astimezone(UTC) + timedelta(minutes=minutes)).astimezone(at.tzinfo)


def exists(at: datetime) -> bool:
    """False for a wall-clock time skipped by a DST jump (e.g. 02:30 on the last Sunday
    of March in Madrid): it would not round-trip through UTC."""
    back = at.astimezone(UTC).astimezone(at.tzinfo)
    return back.replace(tzinfo=None) == at.replace(tzinfo=None)


def overlaps(start: datetime, end: datetime, slot_start: datetime, slot_end: datetime) -> bool:
    tolerance = timedelta(minutes=1)
    return start + tolerance < slot_end and end - tolerance > slot_start


def classify(event: CalEvent) -> str:
    if event.private.get("fp_key"):
        return "bot"
    if parse_cfg(event.summary):
        return "config"
    return "manual" if parse_phone(event.description) else "block"


def compute_slots(
    day: date,
    service: ServiceRules,
    spans: Sequence[tuple[str, str]],
    busy: Sequence[CalEvent],
    now: datetime,
    rules: SlotRules,
) -> list[time]:
    if now.tzinfo is None:
        raise ValueError("now must be aware")
    begin = datetime.combine(day, time(), now.tzinfo)
    end = datetime.combine(day + timedelta(days=1), time(), now.tzinfo)
    events = [e for e in busy if e.status != "cancelled" and e.start < end and e.end > begin]
    special: list[tuple[str, str]] = []
    blocking: list[CalEvent] = []
    for event in events:
        if event.private.get("fp_key"):
            blocking.append(event)
            continue
        cfg = parse_cfg(event.summary)
        if cfg is None:
            blocking.append(event)
            continue
        kind, hours = cfg
        if kind == "closed":
            return []
        special.extend(hours)
    ranges = merge_ranges(special) if special else merge_ranges(spans)
    # Real elapsed minutes, not a wall-clock add: on a DST change the two can differ
    # (a 60-minute add across the October fold would otherwise span two real hours).
    threshold = add_minutes(now, rules.min_notice_min)
    result: list[time] = []
    for start, stop in ranges:
        for slot in generate_slots(start, stop, service.client_presence_min, rules.slot_step_min):
            at = datetime.combine(day, slot, now.tzinfo)
            if at < threshold or not exists(at):
                continue
            finish = add_minutes(at, service.duration_min)
            if not any(overlaps(e.start, e.end, at, finish) for e in blocking):
                result.append(slot)
    return sorted(set(result))


def split_periods(
    slots: Sequence[time], spans: Sequence[tuple[str, str]]
) -> tuple[list[time], list[time]]:
    ranges = sorted(spans)
    boundary = next(
        (parse_hhmm(start) for start, _ in ranges if parse_hhmm(start) >= AFTERNOON_START),
        AFTERNOON_START,
    )
    return [s for s in slots if s < boundary], [s for s in slots if s >= boundary]
