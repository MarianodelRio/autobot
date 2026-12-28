"""View, move, cancel, special events and proactive ownership in both channels."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from core.errors import TransientError
from core.testing.harness import Conversation
from packs.salon.testing import CalendarEvent
from tests.packs.salon.test_booking import choose
from tests.packs.salon.test_config import configuration


def book(salon: Conversation) -> str:
    choose(salon)
    salon.send("Lucía")
    return str(salon.calendar.created[-1].gcal_id)


def move(salon: Conversation) -> None:
    salon.press("back_to_menu")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.press("hour_11:00")


def test_appointment_list_shows_the_service_and_weekday(salon: Conversation) -> None:
    book(salon)  # corte, martes 24/03/2026 10:00
    salon.press("back_to_menu")
    turn = salon.press("menu_move")
    (listing,) = [r for r in turn.replies if hasattr(r, "sections")]
    (row,) = listing.sections[0].rows[:1]
    assert row.title == "24/03/2026 10:00"
    assert row.description == "Corte de pelo · martes"


def test_selecting_an_appointment_to_move_reminds_its_origin(salon: Conversation) -> None:
    book(salon)  # corte, martes 24/03/2026 10:00
    salon.press("back_to_menu")
    salon.press("menu_move")
    turn = salon.press("move_appt:0")
    assert any("martes 24 de marzo" in r.body and "10:00" in r.body for r in turn.replies)


def test_confirmation_shows_the_price_in_spanish_format_without_a_fixed_barber_emoji(
    salon: Conversation,
) -> None:
    choose(salon)
    turn = salon.send("Lucía")
    (text,) = [r.body for r in turn.replies if "confirmada" in r.body]
    assert "10 €" in text  # corte: price_eur: 10, no decimals to show
    assert "💈" not in text


def test_confirmation_shows_decimal_prices_with_a_comma(salon: Conversation) -> None:
    salon.config = configuration(
        services={
            "corte": {
                "name": "Corte",
                "price_eur": "12.50",
                "duration_min": 30,
                "client_presence_min": 30,
            }
        }
    )
    choose(salon)
    turn = salon.send("Lucía")
    (text,) = [r.body for r in turn.replies if "confirmada" in r.body]
    assert "12,50 €" in text


def test_cancel(salon: Conversation) -> None:
    gcal_id = book(salon)
    salon.press("back_to_menu")
    salon.press("menu_cancel")
    salon.press("cancel_appt:0").expect(text_contains="¿Cancelar")
    salon.press("cancel_yes").expect(text_contains="cancelada")
    assert salon.calendar.get_event(gcal_id) is None
    assert salon.notifications[-1].kind == "booking_cancelled"
    assert salon.notifications[-1].text == (
        "*❌ Cita cancelada*\nLucía — Corte de pelo · 24/03 10:00"
    )
    assert salon.metrics == []


def test_move_creates_then_cancels_and_replays(salon: Conversation) -> None:
    old = book(salon)
    move(salon)
    assert salon.calendar.get_event(old) is None
    assert salon.calendar.created[-1].start.hour == 11
    assert salon.calendar.created[-1].private["fp_key"].startswith("move:")
    assert salon.calendar.calls.index("insert_event") < salon.calendar.calls.index("cancel_event")
    assert salon.metrics == []
    assert salon.notifications[-1].kind == "booking_moved"
    assert salon.notifications[-1].text == (
        "*🔄 Cita movida*\nLucía — Corte de pelo · 24/03 10:00 → 24/03 11:00"
    )
    salon.replay().expect(text_contains="movida")
    assert len(salon.calendar.created) == 2
    assert salon.calendar.cancelled == [old]


def test_move_preserves_the_original_title_when_no_name_parses(salon: Conversation) -> None:
    """A manual appointment whose title isn't "<Servicio> - <Nombre>" and whose
    description has no "Nombre:" field (found by phone instead) must keep its
    original title when moved, not become "<Servicio> - Cliente" (only cosmetic:
    it is still found by phone either way)."""
    if salon.contact.phone is None:
        return
    start = datetime.fromisoformat("2026-03-25T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "manual-no-name",
            "Pedro Gómez (cliente antiguo)",
            "Teléfono: +34 600 000 001",
            start,
            start + timedelta(minutes=30),
        )
    )
    salon.send("hola")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.press("hour_11:00")
    assert salon.calendar.created[-1].summary == "Corte de pelo - Pedro Gómez (cliente antiguo)"


def test_moving_a_manual_appointment_keeps_the_contacts_name(salon: Conversation) -> None:
    """The event title («Pelu cumple de la abuela») is not the contact's name."""
    if salon.contact.phone is None:
        return
    name = salon.contact.display_name
    start = datetime.fromisoformat("2026-03-25T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "manual-title",
            "Pelu cumple de la abuela",
            "Telefono: +34 600 000 001",
            start,
            start + timedelta(minutes=30),
        )
    )
    salon.send("hola")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.press("hour_11:00")
    assert salon.contact.display_name == name
    assert salon.notifications[-1].kind == "booking_moved"


def test_move_failed_cancellation_preserves_new_booking_and_notifies(salon: Conversation) -> None:
    old = book(salon)
    salon.calendar.fail("cancel_event", TransientError("offline"))
    move(salon)
    assert salon.calendar.get_event(old) is not None
    assert len(salon.calendar.created) == 2
    assert salon.notifications[-1].kind == "move_cancel_failed"
    assert salon.notifications[-1].text == (
        "*⚠️ Revisar*\nLucía — nueva cita Corte de pelo · 24/03 11:00; "
        "no se pudo cancelar la anterior (24/03 10:00)"
    )
    salon.turns[-1].expect(text_contains="No hemos podido cancelar")


def test_stale_cancel_selection_checks_current_owner(salon: Conversation) -> None:
    gcal_id = book(salon)
    salon.press("back_to_menu")
    salon.press("menu_cancel")
    event = salon.calendar.events[gcal_id]
    salon.calendar.add(replace(event, private=event.private | {"fp_contact": "somebody-else"}))
    salon.press("cancel_appt:0").expect(text_contains="No se encontró")
    assert salon.calendar.cancelled == []


@pytest.mark.parametrize("operation", ["reminder_confirm", "reminder_cancel", "booking_cancel"])
def test_foreign_proactive_button_is_rejected(salon: Conversation, operation: str) -> None:
    gcal_id = book(salon)
    event = salon.calendar.events[gcal_id]
    salon.calendar.add(replace(event, private=event.private | {"fp_contact": "foreign"}))
    salon.press(f"{operation}:{gcal_id}", check=False).expect(text_contains="No se encontró")
    assert salon.calendar.cancelled == []


def test_proactive_confirmation_from_any_state(salon: Conversation) -> None:
    gcal_id = book(salon)
    salon.press("back_to_menu")
    salon.press("menu_book")
    salon.press(f"reminder_confirm:{gcal_id}", check=False).expect(text_contains="confirmada")
    assert "Estado: confirmada" in salon.calendar.events[gcal_id].description
    assert salon.state == {}
    salon.press(f"booking_cancel:{gcal_id}", check=False).expect(text_contains="cancelada")
    salon.press(f"booking_cancel:{gcal_id}", check=False)
    assert salon.calendar.cancelled == [gcal_id]


def test_legacy_booking_with_external_id_can_be_managed(salon: Conversation) -> None:
    start = datetime.fromisoformat("2026-03-25T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "legacy",
            "Corte - Lucía",
            f"WaId: {salon.contact.external_id}",
            start,
            start + timedelta(minutes=30),
        )
    )
    salon.send("hola")
    salon.press("menu_cancel")
    salon.press("cancel_appt:0").expect(text_contains="¿Cancelar")
    salon.press("cancel_yes").expect(text_contains="cancelada")


def test_manual_phone_booking_is_owned(salon: Conversation) -> None:
    if salon.contact.phone is None:
        return
    start = datetime.fromisoformat("2026-03-25T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "manual",
            "Corte - Lucía",
            "Teléfono: +34 600 000 001",
            start,
            start + timedelta(minutes=30),
        )
    )
    salon.send("hola")
    salon.press("menu_cancel")
    salon.press("cancel_appt:0").expect(text_contains="¿Cancelar")
    salon.press("cancel_yes").expect(text_contains="cancelada")


def test_event_active_and_inactive(salon: Conversation) -> None:
    salon.config = configuration(
        special_event={"active": True, "name": "Feria", "days": {"2026-03-29": ["10:00-11:00"]}}
    )
    salon.send("hola").expect(list_includes="Cita Feria")
    salon.press("menu_book_event")
    salon.press("service_corte")
    assert salon.state["days"] == ["2026-03-29"]
    salon.press("day_2026-03-29")
    salon.press("hour_10:00")
    salon.send("Lucía").expect(text_contains="confirmada")
    salon.config = configuration()
    salon.press("back_to_menu")
    salon.press("menu_book_event", check=False).expect(list_includes="Pedir cita")
    assert salon.state == {}


def test_moving_from_an_event_only_hour_stays_in_event_mode(salon: Conversation) -> None:
    """The appointment's own hour (21:00) only exists because of the special event: the
    move must stay restricted to the event's own days (AC-06)."""
    salon.config = configuration(
        special_event={"active": True, "name": "Feria", "days": {"2026-03-24": ["21:00-22:00"]}}
    )
    salon.send("hola")
    salon.press("menu_book_event")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    salon.press("hour_21:00")
    salon.send("Lucía").expect(text_contains="confirmada")
    salon.send("menú")
    salon.press("menu_move")
    salon.press("move_appt:0")
    assert salon.state["mode"] == "event"


def test_moving_a_normal_hour_on_an_event_day_is_a_normal_move(salon: Conversation) -> None:
    """The appointment's own hour (10:00) is within the normal opening hours of its
    day, even though the special event also covers that day: it must move like any
    other appointment, to any open weekday, not just the event's own days (AC-06)."""
    salon.config = configuration(
        special_event={"active": True, "name": "Feria", "days": {"2026-03-24": ["10:00-14:00"]}}
    )
    choose(salon)
    salon.send("Lucía")
    salon.send("menú")
    salon.press("menu_move")
    salon.press("move_appt:0")
    assert salon.state["mode"] == "move"
    salon.press("service_corte")
    assert "2026-03-25" in salon.state["days"]  # not restricted to the event's own days


def test_event_disabled_mid_conversation(salon: Conversation) -> None:
    salon.config = configuration(
        special_event={"active": True, "name": "Feria", "days": {"2026-03-29": ["10:00-11:00"]}}
    )
    salon.send("hola")
    salon.press("menu_book_event")
    salon.config = configuration()
    salon.press("service_corte").expect(list_includes="Pedir cita")
    assert salon.calendar.created == []


def test_contact_information(salon: Conversation) -> None:
    salon.config = configuration(info_text="Estamos en la plaza. " * 100)
    salon.send("hola").expect(list_includes="Información")
    salon.press("menu_info").expect(text_contains="Estamos en la plaza.")


def test_empty_or_oversized_proactive_id_is_rejected_without_calendar_io(
    salon: Conversation,
) -> None:
    salon.send("hola")
    before = list(salon.calendar.calls)
    salon.press("reminder_confirm:", check=False).expect(text_contains="No se encontró")
    salon.press("reminder_cancel:" + "a" * 100, check=False).expect(text_contains="No se encontró")
    assert salon.calendar.calls == before


def test_replayed_cancellation_keeps_confirmation_and_owner_notice(salon: Conversation) -> None:
    gcal_id = book(salon)
    salon.press("back_to_menu")
    salon.press("menu_cancel")
    salon.press("cancel_appt:0").expect(text_contains="¿Cancelar")
    salon.press("cancel_yes").expect(text_contains="cancelada")
    salon.replay().expect(text_contains="cancelada")
    assert salon.calendar.cancelled == [gcal_id]
    assert len([n for n in salon.notifications if n.kind == "booking_cancelled"]) == 1


def test_global_cancellation_replay_and_current_ownership(salon: Conversation) -> None:
    gcal_id = book(salon)
    original = salon.calendar.events[gcal_id]
    salon.press(f"booking_cancel:{gcal_id}", check=False).expect(text_contains="cancelada")
    salon.replay().expect(text_contains="cancelada")
    salon.calendar.add(replace(original, private=original.private | {"fp_contact": "foreign"}))
    salon.replay().expect(text_contains="No se encontró")
    assert salon.calendar.cancelled == [gcal_id]


def test_a_new_inbound_cannot_reuse_cancellation_evidence(salon: Conversation) -> None:
    gcal_id = book(salon)
    salon.press(f"booking_cancel:{gcal_id}", check=False).expect(text_contains="cancelada")
    salon.press(f"booking_cancel:{gcal_id}", check=False).expect(text_contains="No se encontró")
    assert len([n for n in salon.notifications if n.kind == "booking_cancelled"]) == 1


def test_free_text_at_book_period_hints_a_button_not_a_list(salon: Conversation) -> None:
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    assert salon.state["step"] == "BOOK_PERIOD"
    salon.send("mañana").expect(text_contains="pulsando un botón")


def test_free_text_at_cancel_confirm_hints_a_button_not_a_list(salon: Conversation) -> None:
    book(salon)
    salon.press("back_to_menu")
    salon.press("menu_cancel")
    salon.press("cancel_appt:0").expect(text_contains="¿Cancelar")
    salon.send("sí").expect(text_contains="pulsando un botón")
