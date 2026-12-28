"""Booking scenarios through the production conversation harness and both renderers."""

import logging
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from uuid import uuid7

import pytest

from core.conversation import DEGRADED_TEXT
from core.errors import PermanentError, TransientError
from core.idem import IdemKeys
from core.pack import PackContext
from core.replies import List
from core.testing.harness import Conversation
from packs.salon import booking
from packs.salon.testing import CalendarEvent
from tests.packs.salon.test_config import configuration


def choose(salon: Conversation, service: str = "corte", slot: str = "10:00") -> None:
    salon.send("hola")
    salon.press("menu_book")
    salon.press(f"service_{service}")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.press(f"hour_{slot}").expect(text_contains="nombre")


def test_full_booking(salon: Conversation) -> None:
    choose(salon)
    salon.send("Lucía García").expect(text_contains="¡Tu cita está confirmada!")
    event = salon.calendar.created[0]
    assert event.summary == "Corte de pelo - Lucía García"
    assert event.start == datetime.fromisoformat("2026-03-24T10:00:00+01:00")
    assert event.end - event.start == timedelta(minutes=30)
    assert event.private["fp_contact"] == str(salon.contact.id)
    assert event.private["fp_service"] == "corte"
    assert ("Telefono:" in event.description) == (salon.contact.phone is not None)
    assert len(event.gcal_id) == 32
    assert salon.locks == ["cal:2026-03-24"]
    assert salon.contact.display_name == "Lucía García"
    assert salon.notifications[0].kind == "booking_created"
    assert salon.notifications[0].text == (
        "*✅ Nueva cita*\nLucía García — Corte de pelo · 24/03 10:00"
    )
    assert salon.metrics == []


def test_booking_without_a_configured_price_emits_no_metric_either(salon: Conversation) -> None:
    salon.config = configuration(
        services={"corte": {"name": "Corte de pelo", "duration_min": 30, "client_presence_min": 30}}
    )
    choose(salon)
    salon.send("Lucía García")
    assert salon.metrics == []


def test_replayed_booking_is_not_duplicated(salon: Conversation) -> None:
    choose(salon)
    salon.send("Lucía")
    salon.replay().expect(text_contains="¡Tu cita está confirmada!")
    assert len(salon.calendar.created) == 1
    assert len(salon.notifications) == 1


def test_booking_does_not_ask_for_its_own_event_by_id_first(salon: Conversation) -> None:
    """A new booking has no event yet: the day's list answers both that and the free
    slots, so one call replaces the previous `get_event` (almost always a 404) plus the
    list. A replay finds the event it made in that same list, never taking it for a taken
    slot."""
    choose(salon)
    salon.calendar.calls.clear()
    salon.send("Lucía García").expect(text_contains="¡Tu cita está confirmada!")
    assert "get_event" not in salon.calendar.calls
    assert salon.calendar.calls.count("list_events") == 1
    salon.calendar.calls.clear()
    salon.replay().expect(text_contains="¡Tu cita está confirmada!")
    assert "get_event" not in salon.calendar.calls
    assert len(salon.calendar.created) == 1


def test_a_replay_after_a_cancelled_own_event_is_resolved_as_before(salon: Conversation) -> None:
    """An own event cancelled by a previous attempt is not in the list nor returned by
    `get_event`: the slot is free and the insert decides (here the fake refuses to
    recreate it, as Google does with a 409 it cannot resolve)."""
    choose(salon)
    salon.send("Lucía García").expect(text_contains="¡Tu cita está confirmada!")
    (event,) = salon.calendar.created
    salon.calendar.cancel_event(event.gcal_id)
    with pytest.raises(PermanentError, match="cannot recreate"):
        salon.replay()
    assert len(salon.calendar.created) == 1


def test_a_special_event_booking_stays_listable_after_the_owner_turns_it_off(
    salon: Conversation,
) -> None:
    """A client's appointment made while `special_event` was active, on a day beyond the
    normal booking window, must still show up to move or cancel after the owner
    deactivates it — it is a real booking, not a dangling reference to the event."""
    salon.config = configuration(
        special_event={"active": True, "name": "Boda", "days": {"2026-04-20": ["10:00-12:00"]}}
    )
    salon.send("hola")
    salon.press("menu_book_event")
    salon.press("service_corte")
    salon.press("day_2026-04-20")
    salon.press("hour_10:00")
    salon.send("Lucía").expect(text_contains="¡Tu cita está confirmada!")
    assert len(salon.calendar.created) == 1

    salon.config = configuration(
        special_event={"active": False, "name": "Boda", "days": {"2026-04-20": ["10:00-12:00"]}}
    )
    salon.send("hola")
    salon.press("menu_cancel")
    assert salon.state["appointments"] != []


def test_limit_failure_is_open_and_a_creation_failure_waits_for_confirmation(
    salon: Conversation,
) -> None:
    salon.calendar.fail("list_contact_events", TransientError("offline"))
    choose(salon)
    salon.calendar.fail("insert_event", TransientError("offline"))
    salon.send("Lucía").expect(text_contains="Estoy confirmando tu cita")
    assert salon.state == {} and salon.pending and salon.calendar.created == []
    salon.resume().expect(text_contains="¡Tu cita está confirmada!")
    assert len(salon.calendar.created) == 1


def test_a_calendar_outage_mid_conversation_keeps_every_step(salon: Conversation) -> None:
    """With Google down for the whole conversation the person is told so at each step,
    never restarted, and carries on from the same point once it is back."""
    salon.send("hola")
    salon.press("menu_book")
    step = salon.state
    salon.calendar.fail("list_events", TransientError("offline"))
    salon.press("service_corte").expect(text=DEGRADED_TEXT)
    assert salon.state == step
    salon.press("service_corte").expect(text_contains="día")
    salon.calendar.fail("list_events", TransientError("offline"))
    day = salon.state
    salon.press("day_2026-03-24").expect(text=DEGRADED_TEXT)
    assert salon.state == day


def test_another_contact_takes_the_slot(salon: Conversation) -> None:
    choose(salon)
    start = datetime.fromisoformat("2026-03-24T10:00:00+01:00")
    salon.calendar.add(CalendarEvent("busy", "Ocupado", "", start, start + timedelta(minutes=30)))
    salon.send("Lucía").expect(text_contains="Ese horario ya no está disponible")
    assert salon.calendar.created == []
    assert "10:00" not in salon.state["all_slots"]


def test_limit_and_existing_legacy_booking(salon: Conversation) -> None:
    salon.config = configuration(max_active_bookings=1)
    start = datetime.fromisoformat("2026-03-25T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "old",
            "Corte - Lucía",
            f"WaId: {salon.contact.external_id}",
            start,
            start + timedelta(minutes=30),
        )
    )
    salon.send("hola")
    salon.press("menu_book").expect(text_contains="máximo")
    assert salon.calendar.created == []


def test_only_days_with_slots_and_one_range_read(salon: Conversation) -> None:
    salon.config = configuration(opening_hours={"martes": ["10:00-10:30"]}, booking_window_days=1)
    salon.send("hola")
    salon.press("menu_book")
    before = salon.calendar.calls.count("list_events")
    salon.press("service_corte").expect(list_includes="Martes 24 de marzo")
    assert salon.state["days"] == ["2026-03-24"]
    assert salon.calendar.calls.count("list_events") == before + 1


def test_no_free_day(salon: Conversation) -> None:
    salon.config = configuration(opening_hours={"domingo": ["10:00-10:30"]}, booking_window_days=1)
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte").expect(text_contains="ningún día")
    assert salon.state == {}


def test_a_day_that_already_passed_is_refreshed_without_querying_calendar(
    salon: Conversation,
) -> None:
    """The days list may have been shown before midnight; by the time the contact
    picks a day from it, that day is already gone (simulated here directly on the
    state, to avoid the session timeout a real multi-hour wait would also trigger).
    `hours()` would itself notice no slot is left and refresh, but checking the day
    first avoids that wasted Calendar round-trip."""
    salon.config = configuration(opening_hours={"martes": ["10:00-10:30"]}, booking_window_days=1)
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    assert salon.state["days"] == ["2026-03-24"]
    salon.state["days"] = ["2026-03-20"]  # a stale, already-elapsed day
    before = salon.calendar.calls.count("list_events")
    salon.press("day_2026-03-20", check=False).expect(list_includes="Martes 24 de marzo")
    # Without the early check, `hours()` queries availability for the elapsed day
    # first, finds nothing, and only then refreshes the list: two calls instead of one.
    assert salon.calendar.calls.count("list_events") == before + 1
    assert salon.state["step"] == "BOOK_DAY" and salon.state["days"] == ["2026-03-24"]


def test_unsupported_message_repeats_the_step_instead_of_resetting(
    salon: Conversation,
) -> None:
    """A photo or audio message, at any step, must repeat that step's own prompt
    (the days list here) instead of dropping the contact's progress to the menu."""
    salon.config = configuration(opening_hours={"martes": ["10:00-10:30"]}, booking_window_days=1)
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    assert salon.state["step"] == "BOOK_DAY"
    turn = salon.unsupported().expect(text_contains="No puedo leer audios")
    assert salon.state["step"] == "BOOK_DAY"
    assert any(
        isinstance(r, List) and any("Martes" in row.title for s in r.sections for row in s.rows)
        for r in turn.replies
    )
    salon.press("day_2026-03-24").expect(text_contains="Selecciona la hora")


def test_known_name_audio_and_validation(salon: Conversation) -> None:
    choose(salon)
    salon.unsupported().expect(text_contains="mensaje de texto")
    salon.send("L").expect(text_contains="entre 2 y 100")
    salon.send("L" * 101).expect(text_contains="entre 2 y 100")
    salon.press("use_name").expect(text_contains="¡Tu cita está confirmada!")
    assert salon.calendar.created[0].summary.endswith("Lucía")


def test_tampered_hour_and_state_return_to_menu(salon: Conversation) -> None:
    choose(salon)
    salon.state = {"step": "BOOK_HOUR", "slots": ["broken"]}
    salon.press("hour_broken", check=False).expect(list_includes="Pedir cita")
    assert salon.state == {}


def test_long_presence_is_respected(salon: Conversation) -> None:
    choose(salon, "mechas", "11:00")
    assert "11:30" not in salon.state["all_slots"]
    salon.send("Lucía")
    event = salon.calendar.created[0]
    assert event.end - event.start == timedelta(minutes=60)


def test_day_closed_by_calendar(salon: Conversation) -> None:
    salon.config = configuration(booking_window_days=1)
    start = datetime.fromisoformat("2026-03-24T00:00:00+01:00")
    salon.calendar.add(
        CalendarEvent("closed", "[CFG] CERRADO", "", start, start + timedelta(days=1), all_day=True)
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    assert "2026-03-24" not in salon.state["days"]


def test_text_in_a_list_step_repeats_the_step_and_keeps_progress(salon: Conversation) -> None:
    salon.send("hola")
    salon.press("menu_book")
    salon.send("corte").expect(text_contains="Elige una opción de la lista o escribe *menú*")
    assert salon.state["step"] == "BOOK_SERVICE"
    salon.press("service_corte")
    salon.send("el martes").expect(text_contains="Elige una opción", list_includes="Martes")
    assert salon.state["step"] == "BOOK_DAY" and salon.state["service"] == "corte"
    salon.press("day_2026-03-24")
    salon.send("a las 10").expect(text_contains="Elige una opción")
    assert salon.state["step"] in ("BOOK_PERIOD", "BOOK_HOUR")
    salon.send("menú").expect(list_includes="Pedir cita")
    assert salon.state == {}


def test_text_at_the_menu_shows_the_menu(salon: Conversation) -> None:
    salon.send("hola").expect(list_includes="Pedir cita")
    salon.send("quiero cita").expect(list_includes="Pedir cita")
    assert salon.state == {}


def test_days_and_hours_are_paginated_without_losing_choices(salon: Conversation) -> None:
    from core.dates import WEEKDAY_KEYS as DAYS

    salon.config = configuration(
        opening_hours={day: ["10:00-12:00"] for day in DAYS}, slot_step_min=5
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("days_page:1")
    salon.press("day_2026-04-01")
    salon.press("hours_page:1")
    salon.press("hour_10:40")
    salon.send("Lucía").expect(text_contains="confirmada")
    assert salon.calendar.created[0].start.isoformat() == "2026-04-01T10:40:00+02:00"


def test_cfg_injection_in_the_client_name_is_rejected(salon: Conversation) -> None:
    choose(salon)
    salon.send("[CFG] cerrado").expect(text_contains="entre 2 y 100 caracteres")
    assert salon.calendar.created == []
    salon.send("Lucía García").expect(text_contains="¡Tu cita está confirmada!")
    assert salon.calendar.created[0].summary == "Corte de pelo - Lucía García"


def test_availability_merges_a_special_event_range_touching_opening_hours(
    salon: Conversation,
) -> None:
    """`availability()`'s own effective ranges (not only `compute_slots()`'s slot search)
    are fused when a special-event range is contiguous with the normal opening hours, so
    `split_periods()` still classifies morning/afternoon correctly instead of splitting
    at a seam that the merged schedule no longer has."""
    salon.config = configuration(
        opening_hours={"martes": ["10:00-14:00"]},
        special_event={"active": True, "name": "Boda", "days": {"2026-03-24": ["14:00-16:00"]}},
    )
    ctx = _booking_ctx(salon)
    _, ranges = booking.availability(ctx, date(2026, 3, 24), "corte")
    assert ranges == [("10:00", "16:00")]


def test_periods_follow_the_effective_calendar_schedule(salon: Conversation) -> None:
    start = datetime.fromisoformat("2026-03-24T00:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "special-hours",
            "[CFG] HORARIO 10:00-21:00",
            "",
            start,
            start + timedelta(days=1),
            all_day=True,
        )
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    salon.press("period_morning")
    assert "13:30" in salon.state["slots"] and "14:00" not in salon.state["slots"]


def test_schedule_until_midnight_can_be_booked_and_moved(salon: Conversation) -> None:
    """`[CFG] HORARIO 22:00-24:00`: the last slot ends at midnight, the event crosses into the
    next day and the move flow offers the same hours."""
    start = datetime.fromisoformat("2026-03-24T00:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "late", "[CFG] HORARIO 22:00-24:00", "", start, start + timedelta(days=1), all_day=True
        )
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    assert salon.state["all_slots"] == ["22:00", "22:30", "23:00", "23:30"]
    salon.press("hour_23:30")
    salon.send("Lucía García").expect(text_contains="¡Tu cita está confirmada!")
    event = salon.calendar.created[0]
    assert event.start == datetime.fromisoformat("2026-03-24T23:30:00+01:00")
    assert event.end == datetime.fromisoformat("2026-03-25T00:00:00+01:00")
    salon.send("hola")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    assert salon.state["all_slots"] == ["22:00", "22:30", "23:00", "23:30"]
    salon.press("hour_23:00")
    assert salon.calendar.created[-1].end == datetime.fromisoformat("2026-03-24T23:30:00+01:00")


def test_impossible_cfg_hour_closes_only_that_day(salon: Conversation) -> None:
    start = datetime.fromisoformat("2026-03-26T00:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "bad", "[CFG] HORARIO 10:00-25:00", "", start, start + timedelta(days=1), all_day=True
        )
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    assert "2026-03-26" not in salon.state["days"]
    assert "2026-03-24" in salon.state["days"] and "2026-03-27" in salon.state["days"]


def test_one_digit_calendar_hour_reaches_the_booking_flow(salon: Conversation) -> None:
    start = datetime.fromisoformat("2026-03-24T00:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "single-digit",
            "[CFG] HORARIO 9:00-19:00",
            "",
            start,
            start + timedelta(days=1),
            all_day=True,
        )
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    salon.press("period_morning")
    assert "09:00" in salon.state["slots"]


def test_manual_calendar_booking_emits_no_metric(salon: Conversation) -> None:
    """A booking added straight to Calendar never goes through Turn.create(): it is
    never emits a metric; the owner's summary counts it from the calendar instead
    (`packs/salon/summary.py`)."""
    start = datetime.fromisoformat("2026-03-24T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "manual",
            "Corte - Alguien",
            "Telefono: +34600000099",
            start,
            start + timedelta(minutes=30),
        )
    )
    assert salon.metrics == []


def _booking_ctx(salon: Conversation) -> PackContext:
    return PackContext(
        tenant=salon.tenant,
        config=salon.config,
        data=salon.data,
        contact=salon.contact,
        state={},
        clock=salon.clock,
        calendar=salon.calendar,
        lock=lambda _key: nullcontext(),
        idem=IdemKeys(uuid7()),
        log=logging.getLogger("test.salon.booking"),
    )


def test_availability_cache_hit(salon: Conversation) -> None:
    """Dos lecturas seguidas del mismo día dentro del TTL solo llaman una vez a list_events."""
    ctx = _booking_ctx(salon)
    day = date(2026, 3, 24)

    first = booking.availability(ctx, day, "corte")
    salon.clock.advance(seconds=10)
    second = booking.availability(ctx, day, "corte")

    assert first == second
    assert salon.calendar.calls.count("list_events") == 1

    # Otro día es un fallo de caché independiente.
    booking.availability(ctx, date(2026, 3, 25), "corte")
    assert salon.calendar.calls.count("list_events") == 2

    # Otro calendar_id en el mismo día no reutiliza la entrada del anterior.
    other_ctx = PackContext(
        tenant=salon.tenant,
        config=configuration(calendar_id="otro@group.calendar.google.com"),
        data=salon.data,
        contact=salon.contact,
        state={},
        clock=salon.clock,
        calendar=salon.calendar,
        lock=lambda _key: nullcontext(),
        idem=IdemKeys(uuid7()),
        log=logging.getLogger("test.salon.booking"),
    )
    booking.availability(other_ctx, day, "corte")
    assert salon.calendar.calls.count("list_events") == 3

    # Con busy explícito no consulta list_events ni altera la caché.
    booking.availability(ctx, day, "corte", busy=[])
    assert salon.calendar.calls.count("list_events") == 3


def test_availability_cache_invalidated_on_write(salon: Conversation) -> None:
    """Reservar, cancelar o mover invalida inmediatamente la caché del día afectado."""
    day = date(2026, 3, 24)
    other_day = date(2026, 3, 25)

    # 1. Invalidación tras reserve().
    ctx = _booking_ctx(salon)
    slots_before, _ = booking.availability(ctx, day, "corte")
    assert time(10, 0) in slots_before
    assert salon.calendar.calls.count("list_events") == 1

    booking.reserve(ctx, day, time(10, 0), "corte", "Lucía")
    # reserve() lee en vivo (2) e invalida el día; la siguiente lectura vuelve a llamar (3).
    slots_after_reserve, _ = booking.availability(ctx, day, "corte")
    assert time(10, 0) not in slots_after_reserve
    assert salon.calendar.calls.count("list_events") == 3

    # 2. Invalidación tras cancel() en conversation.py.
    salon.send("hola")
    salon.press("menu_cancel")
    salon.press("cancel_appt:0")
    salon.press("cancel_yes").expect(text_contains="cancelada")

    calls_before_read = salon.calendar.calls.count("list_events")
    slots_after_cancel, _ = booking.availability(ctx, day, "corte")
    assert time(10, 0) in slots_after_cancel
    assert salon.calendar.calls.count("list_events") == calls_before_read + 1

    # 3. Invalidación tras mover cita (origen en cancel_event y destino en reserve).
    choose(salon, slot="10:00")
    salon.send("Lucía").expect(text_contains="¡Tu cita está confirmada!")

    # Calentamos caché tanto para el día origen como para el destino.
    booking.availability(ctx, day, "corte")
    booking.availability(ctx, other_day, "corte")

    salon.send("hola")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press(f"day_{other_day.isoformat()}")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.press("hour_11:00").expect(text_contains="movida")

    calls_after_move = salon.calendar.calls.count("list_events")
    slots_origin, _ = booking.availability(ctx, day, "corte")
    slots_dest, _ = booking.availability(ctx, other_day, "corte")
    assert time(10, 0) in slots_origin
    assert time(11, 0) not in slots_dest
    assert salon.calendar.calls.count("list_events") == calls_after_move + 2


def test_availability_cache_expires_after_ttl(salon: Conversation) -> None:
    """Pasado el TTL según ctx.clock.now(), availability() vuelve a llamar a list_events."""
    ctx = _booking_ctx(salon)
    day = date(2026, 3, 24)
    ttl_seconds = booking.AVAILABILITY_CACHE_TTL.total_seconds()

    booking.availability(ctx, day, "corte")
    assert salon.calendar.calls.count("list_events") == 1

    salon.clock.advance(seconds=ttl_seconds - 1)
    booking.availability(ctx, day, "corte")
    assert salon.calendar.calls.count("list_events") == 1

    salon.clock.advance(seconds=1)
    booking.availability(ctx, day, "corte")
    assert salon.calendar.calls.count("list_events") == 2


def test_reserve_bypasses_availability_cache(salon: Conversation) -> None:
    """reserve() siempre lee en vivo dentro del lock e invalida si el hueco ya se ocupó."""
    ctx = _booking_ctx(salon)
    day = date(2026, 3, 24)

    slots_before, _ = booking.availability(ctx, day, "corte")
    assert time(10, 0) in slots_before
    assert salon.calendar.calls.count("list_events") == 1

    # Un evento externo ocupa las 10:00 mientras la caché del proceso sigue viva.
    start = datetime.fromisoformat("2026-03-24T10:00:00+01:00")
    salon.calendar.add(CalendarEvent("ext", "Ocupado", "", start, start + timedelta(minutes=30)))

    with pytest.raises(booking.SlotTaken):
        booking.reserve(ctx, day, time(10, 0), "corte", "Lucía")
    assert salon.calendar.calls.count("list_events") == 2

    # Tras detectar SlotTaken, la caché de ese día queda invalidada para la relectura inmediata.
    slots_after, _ = booking.availability(ctx, day, "corte")
    assert time(10, 0) not in slots_after
    assert salon.calendar.calls.count("list_events") == 3
