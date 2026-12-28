"""Slot and Calendar-engine cases, with explicit clock and configuration."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import pytest

from packs.salon.slots import classify, compute_slots, generate_slots, overlaps, split_periods
from packs.salon.testing import CalendarEvent

NOW = datetime.fromisoformat("2026-03-24T09:00:00+01:00")
DAY = NOW.date()


@dataclass
class Service:
    duration_min: int = 30
    client_presence_min: int = 30


@dataclass
class Rules:
    slot_step_min: int = 30
    min_notice_min: int = 0


def event(
    title: str = "Busy", start: str = "10:00", end: str = "10:30", **kwargs: object
) -> CalendarEvent:
    # Extra fields are tested separately; every busy event is a timed interval.
    return CalendarEvent(
        "test",
        title,
        "",
        datetime.combine(DAY, time.fromisoformat(start), NOW.tzinfo),
        datetime.combine(DAY, time.fromisoformat(end), NOW.tzinfo),
    )


@pytest.mark.parametrize(
    ("start", "end", "presence", "expected"),
    [
        ("10:00", "10:30", 30, ["10:00"]),
        ("10:00", "10:20", 30, []),
        ("10:00", "11:00", 30, ["10:00", "10:30"]),
        ("17:00", "21:00", 180, ["17:00", "17:30", "18:00"]),
        ("10:00", "14:00", 180, ["10:00", "10:30", "11:00"]),
        ("23:00", "24:00", 30, ["23:00", "23:30"]),
    ],
)
def test_generate_slots(start: str, end: str, presence: int, expected: list[str]) -> None:
    assert [s.strftime("%H:%M") for s in generate_slots(start, end, presence)] == expected


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (-30, 0, False),
        (0, 30, True),
        (30, 60, False),
        (-30, 15, True),
        (15, 60, True),
        (-30, 1, False),
        (-30, 2, True),
    ],
)
def test_overlap_tolerance(start: int, end: int, expected: bool) -> None:
    assert (
        overlaps(
            NOW + timedelta(minutes=start),
            NOW + timedelta(minutes=end),
            NOW,
            NOW + timedelta(minutes=30),
        )
        is expected
    )


def test_presence_limits_closing_but_occupation_limits_collisions() -> None:
    slots = compute_slots(
        DAY,
        Service(60, 180),
        [("10:00", "14:00")],
        [event(start="12:00", end="13:00")],
        NOW,
        Rules(),
    )
    assert slots == [time(10), time(10, 30), time(11)]


@pytest.mark.parametrize("title", ["[CFG] CERRADO", "[CFG] VACACIONES"])
def test_hard_close_overrides_schedule(title: str) -> None:
    assert (
        compute_slots(
            DAY,
            Service(),
            [("10:00", "14:00")],
            [event(title), event("[CFG] HORARIO 12:00-14:00")],
            NOW,
            Rules(),
        )
        == []
    )


def test_multiple_horario_events_the_same_day_are_accumulated() -> None:
    """A split schedule can also come as two separate [CFG] HORARIO events the same day,
    not only as one title with a comma-separated list."""
    slots = compute_slots(
        DAY,
        Service(),
        [("10:00", "14:00")],
        [event("[CFG] HORARIO 09:00-10:00"), event("[CFG] HORARIO 12:00-13:00")],
        NOW,
        Rules(),
    )
    assert [s.strftime("%H:%M") for s in slots] == ["09:00", "09:30", "12:00", "12:30"]


def test_a_schedule_split_into_touching_ranges_offers_slots_crossing_the_seam() -> None:
    """Two touching ranges (the normal opening hours and a special-event range that
    starts right where they end, as `SalonConfig.spans()` returns them) are treated as
    one continuous span: a booking that would straddle the seam is still offered."""
    slots = compute_slots(
        DAY,
        Service(90, 90),
        [("10:00", "13:00"), ("13:00", "16:00")],
        [],
        NOW,
        Rules(slot_step_min=30),
    )
    assert time(12) in slots


def test_special_schedule_overrides_base() -> None:
    assert compute_slots(
        DAY, Service(), [("10:00", "14:00")], [event("[CFG] HORARIO 12:00-13:00")], NOW, Rules()
    ) == [time(12), time(12, 30)]


def test_multiday_closure_respects_exclusive_end() -> None:
    closed = CalendarEvent(
        "holiday",
        "[CFG] VACACIONES",
        "",
        NOW - timedelta(days=1),
        datetime.combine(DAY, time(), NOW.tzinfo),
        all_day=True,
    )
    assert compute_slots(DAY, Service(), [("10:00", "10:30")], [closed], NOW, Rules()) == [time(10)]


def test_advance_notice_and_past_days() -> None:
    assert compute_slots(
        DAY, Service(), [("09:00", "10:30")], [], NOW, Rules(min_notice_min=45)
    ) == [time(10)]
    assert compute_slots(date(2026, 3, 23), Service(), [("10:00", "14:00")], [], NOW, Rules()) == []


def test_period_split_uses_break_or_1400() -> None:
    slots = [time(10), time(13), time(14), time(17)]
    assert split_periods(slots, [("10:00", "14:00"), ("16:00", "21:00")]) == (slots[:3], slots[3:])
    assert split_periods(slots, [("10:00", "21:00")]) == (slots[:2], slots[2:])


def test_event_classification() -> None:
    from dataclasses import replace

    base = event()
    assert classify(base) == "block"
    assert classify(event("[CFG] CERRADO")) == "config"
    assert classify(replace(base, description="Telefono: +34600000001")) == "manual"
    assert classify(replace(base, private={"fp_key": "booking"})) == "bot"
    # A booking title can't be injected with "[cfg]" (conversation.py rejects it before
    # creating the event), but defend here too: fp_key always wins over the title.
    injected = replace(event("[CFG] CERRADO"), private={"fp_key": "booking"})
    assert classify(injected) == "bot"


def test_cfg_injection_in_a_booking_title_does_not_close_the_day() -> None:
    from dataclasses import replace

    injected = replace(event("[CFG] CERRADO"), private={"fp_key": "booking"})
    assert compute_slots(DAY, Service(), [("09:00", "12:00")], [injected], NOW, Rules()) != []


@pytest.mark.parametrize("title", ["[CFG] HORARIO 10:00-25:00", "[CFG] HORARIO 10:00-10:75"])
def test_cfg_schedule_with_an_impossible_time_closes_only_that_day(title: str) -> None:
    spans = [("10:00", "14:00")]
    assert (
        compute_slots(DAY, Service(), spans, [event(title, "00:00", "23:59")], NOW, Rules()) == []
    )
    other = DAY + timedelta(days=1)
    assert compute_slots(other, Service(), spans, [], NOW, Rules()) != []


def test_cfg_schedule_until_24_00_offers_slots_up_to_midnight() -> None:
    slots = compute_slots(
        DAY,
        Service(),
        [("10:00", "14:00")],
        [event("[CFG] HORARIO 22:00-24:00", "00:00", "23:59")],
        NOW,
        Rules(),
    )
    assert [s.strftime("%H:%M") for s in slots] == ["22:00", "22:30", "23:00", "23:30"]


def test_duration_crossing_the_october_dst_fold_is_real_minutes_not_wall_clock() -> None:
    """02:30 on the last Sunday of October repeats (clocks fall back at 03:00): a
    60-minute service starting there must block one real hour, not the two wall-clock
    hours a naive `at + timedelta(...)` would span."""
    fold_now = datetime.fromisoformat("2026-10-25T00:00:00+02:00")
    fold_day = fold_now.date()
    busy = [
        CalendarEvent(
            "other",
            "Busy",
            "",
            datetime.fromisoformat("2026-10-25T03:00:00+01:00"),
            datetime.fromisoformat("2026-10-25T03:30:00+01:00"),
        )
    ]
    slots = compute_slots(fold_day, Service(60, 60), [("02:00", "04:00")], busy, fold_now, Rules())
    assert time(2, 30) in slots


def test_a_cerrado_note_inside_a_schedule_does_not_close_the_day() -> None:
    slots = compute_slots(
        DAY,
        Service(),
        [("10:00", "14:00"), ("16:00", "20:00")],
        [event("[CFG] HORARIO 10:00-13:00 (cerrado por la tarde)", "00:00", "23:59")],
        NOW,
        Rules(),
    )
    assert [s.strftime("%H:%M") for s in slots] == [
        "10:00",
        "10:30",
        "11:00",
        "11:30",
        "12:00",
        "12:30",
    ]
