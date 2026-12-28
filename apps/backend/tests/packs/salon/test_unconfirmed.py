"""A booking Google does not confirm in time (ADR-033): the contact is told it is being
confirmed, never that it failed; the platform runs the same message again (`resume`) and
the appointment ends up created once, or the wait ends clearly."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import pytest

from core.conversation import CONTINUE_WAITS_S
from core.errors import TransientError
from core.testing.harness import Conversation
from packs.salon.testing import CalendarEvent, FakeCalendar
from tests.packs.salon.test_booking import choose

CONFIRMING = (
    "⏳ Estoy confirmando tu cita. Está tardando un poco más de lo normal: "
    "te escribo en unos minutos. No hace falta que la pidas otra vez."
)
STILL = "Sigo confirmando tu cita, te aviso enseguida. No hace falta que hagas nada."
CONFIRMED = "¡Tu cita está confirmada!"
UNCONFIRMED = "No hemos podido confirmar tu cita. Por favor, llámanos y lo vemos enseguida."


class LostReply(FakeCalendar):
    """Google saves the first appointment but its answer never arrives."""

    def __init__(self) -> None:
        super().__init__()
        self.lose = True

    def insert_event(self, event: Mapping[str, Any], gcal_id: str) -> CalendarEvent:
        result = super().insert_event(event, gcal_id)
        if self.lose:
            self.lose = False
            raise TransientError("lost answer")
        return result


def lost_reply(salon: Conversation) -> LostReply:
    cal = LostReply()
    salon.calendar = cal
    return cal


def test_lost_answer_then_google_cannot_be_asked(salon: Conversation) -> None:
    cal = lost_reply(salon)
    choose(salon)
    salon.send("Lucía").expect(text=CONFIRMING)
    assert salon.pending and salon.state == {}
    assert len(cal.created) == 1
    assert salon.notifications == []
    cal.fail("list_events", TransientError("circuit open"), times=2)
    salon.resume().expect(nothing=True)  # still down: it says nothing and waits again
    salon.resume().expect(nothing=True)
    assert salon.pending
    salon.resume().expect(text_contains=CONFIRMED)
    assert not salon.pending
    assert len(cal.created) == 1
    assert [n.kind for n in salon.notifications] == ["booking_created"]
    assert salon.contact.display_name == "Lucía"
    assert salon.state == {}


def test_google_down_and_back_creates_the_appointment_once(salon: Conversation) -> None:
    choose(salon)
    salon.calendar.fail("list_events", TransientError("offline"), times=2)
    salon.send("Lucía").expect(text=CONFIRMING)
    salon.resume().expect(nothing=True)
    salon.resume().expect(text_contains=CONFIRMED)
    assert len(salon.calendar.created) == 1
    assert len(salon.notifications) == 1


@pytest.mark.parametrize("word", ["hola", "menú", "Lucía", "algo más"])
def test_any_message_while_waiting_is_answered_and_nothing_is_lost(
    salon: Conversation, word: str
) -> None:
    cal = lost_reply(salon)
    choose(salon)
    salon.send("Lucía").expect(text=CONFIRMING)
    salon.send(word).expect(text_contains=STILL)
    salon.press("menu_book", check=False).expect(text_contains=STILL)  # an old button
    assert salon.pending
    salon.resume().expect(text_contains=CONFIRMED)
    assert len(cal.created) == 1 and len(salon.notifications) == 1


def test_the_slot_taken_meanwhile_offers_other_hours(salon: Conversation) -> None:
    choose(salon)
    salon.calendar.fail("list_events", TransientError("offline"))
    salon.send("Lucía").expect(text=CONFIRMING)
    start = datetime.fromisoformat("2026-03-24T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent("other", "Corte - Otra", "", start, start + timedelta(minutes=30))
    )
    turn = salon.resume()
    turn.expect(text_contains="Ese horario ya no está disponible")
    assert len(turn.replies) == 1  # a single interactive, never the "back to menu" one too
    assert "hour_10:00" not in str(turn.replies)
    assert not salon.pending
    assert salon.calendar.created == []
    assert salon.notifications == []


def test_after_all_the_waits_it_says_clearly_that_it_could_not_be_confirmed(
    salon: Conversation,
) -> None:
    choose(salon)
    salon.calendar.fail("list_events", TransientError("offline"), times=50)
    salon.send("Lucía").expect(text=CONFIRMING)
    for _ in range(len(CONTINUE_WAITS_S) - 1):
        salon.resume().expect(nothing=True)
        assert salon.pending
    turn = salon.resume()
    turn.expect(text_contains=UNCONFIRMED)
    assert salon.pending is False
    body = " ".join(r.body for r in turn.replies)
    assert "No se ha podido" not in body and "ha fallado" not in body
    assert "📞" in body
    (notice,) = salon.notifications
    assert notice.kind == "booking_created"
    assert notice.text.startswith("*⚠️ Cita sin confirmar*")
    assert "puede estar o no en el calendario" in notice.text
    assert "Lucía" in notice.text and "10:00" in notice.text
    salon.send("hola").expect(text_contains="Bienvenido")  # free again


def test_a_lost_job_ends_at_the_next_message(salon: Conversation) -> None:
    lost_reply(salon)
    choose(salon)
    salon.calendar.fail("list_events", TransientError("offline"), times=50)
    salon.send("Lucía").expect(text=CONFIRMING)
    salon.now("2026-03-24T09:20:00+01:00")
    turn = salon.send("hola")
    turn.expect(text_contains=UNCONFIRMED).expect(text_contains="Bienvenido")
    assert not salon.pending
    assert [n.kind for n in salon.notifications] == ["booking_created"]


def test_moving_creates_the_new_one_and_cancels_the_old_only_when_it_exists(
    salon: Conversation,
) -> None:
    choose(salon)
    salon.send("Lucía").expect(text_contains=CONFIRMED)
    (old,) = salon.calendar.created
    salon.send("menú")
    salon.press("menu_move").expect(list_includes="24/03/2026 10:00")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.calendar.fail("insert_event", TransientError("offline"))
    salon.press("hour_11:00").expect(
        text="⏳ Estoy confirmando el cambio de tu cita. Está tardando un poco más de lo normal: "
        "te escribo en unos minutos. No hace falta que lo pidas otra vez."
    )
    assert salon.calendar.cancelled == []  # the old one stays until the new one exists
    salon.resume().expect(text_contains="Tu cita ha sido movida")
    assert salon.calendar.cancelled == [old.gcal_id]
    assert len(salon.calendar.created) == 2


def test_a_move_that_cannot_be_confirmed_leaves_the_old_appointment(salon: Conversation) -> None:
    choose(salon)
    salon.send("Lucía").expect(text_contains=CONFIRMED)
    salon.send("menú")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.calendar.fail("insert_event", TransientError("offline"), times=50)
    salon.press("hour_11:00")
    for _ in range(len(CONTINUE_WAITS_S) - 1):
        salon.resume()
    turn = salon.resume()
    turn.expect(text_contains="la que tenías sigue como estaba")
    assert salon.calendar.cancelled == []
    assert salon.notifications[-1].kind == "booking_moved"


def test_a_move_whose_wait_expires_tells_the_owner_the_real_slot(salon: Conversation) -> None:
    """The run that asks to continue later is the very one that chose the hour, so it is
    not yet in the saved state when the continuation starts: the expiry notice must
    still show the real date and hour, never "fecha desconocida" (AC-06)."""
    choose(salon)
    salon.send("Lucía").expect(text_contains=CONFIRMED)
    salon.send("menú")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.calendar.fail("insert_event", TransientError("offline"), times=50)
    salon.press("hour_11:00")
    for _ in range(len(CONTINUE_WAITS_S) - 1):
        salon.resume()
    salon.resume()
    (notice,) = [n for n in salon.notifications if n.kind == "booking_moved"]
    assert "fecha desconocida" not in notice.text
    assert "11:00" in notice.text


class LostThenDown(FakeCalendar):
    """The insert is applied but its answer is lost, and Google cannot be asked afterwards."""

    def __init__(self) -> None:
        super().__init__()
        self.lost = False
        self.down = 0
        self.armed = False

    def insert_event(self, event: Mapping[str, Any], gcal_id: str) -> CalendarEvent:
        result = super().insert_event(event, gcal_id)
        if self.armed and not self.lost:
            self.lost, self.down = True, 2
            raise TransientError("lost answer")
        return result

    def get_event(self, gcal_id: str) -> CalendarEvent | None:
        if self.lost and self.down:
            self.down -= 1
            raise TransientError("circuit open")
        return super().get_event(gcal_id)


def test_a_move_whose_lookups_fail_on_the_last_attempt_is_continued_not_failed(
    salon: Conversation,
) -> None:
    cal = LostThenDown()
    salon.calendar = cal
    choose(salon)
    salon.send("Lucía").expect(text_contains=CONFIRMED)
    (old,) = cal.created
    salon.send("menú")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    cal.armed = True
    salon.attempts = 2
    salon.press("hour_11:00").expect(text_contains="Estoy confirmando el cambio")
    assert salon.pending and len(cal.created) == 2 and cal.cancelled == []
    salon.resume().expect(nothing=True)  # Google still does not answer
    salon.resume().expect(text_contains="Tu cita ha sido movida")
    assert len(cal.created) == 2 and cal.cancelled == [old.gcal_id]
    assert not salon.pending
