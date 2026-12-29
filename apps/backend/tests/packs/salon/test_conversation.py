"""Escenarios de conversación sobre lo que ve el cliente, no solo `compute_slots`."""

from datetime import date, datetime

from core.replies import List
from core.testing.harness import Conversation, Turn
from packs.salon import booking
from packs.salon.testing import CalendarEvent
from tests.packs.salon.test_config import configuration


def test_manana_tarde_varios_tramos(salon: Conversation) -> None:
    """Escenario real de AC-02: tres tramos (08:00-09:30, 10:00-14:00, 16:00-19:00). El
    aviso de mañana/tarde debe separar por el primer tramo que empieza a partir de las
    14:00 (16:00), no por el segundo tramo de la lista (10:00), que dejaría la mañana
    casi vacía y la tarde con dos tramos."""
    salon.config = configuration(
        special_event={
            "active": True,
            "name": "Apertura especial",
            "days": {"2026-04-04": ["08:00-09:30", "10:00-14:00", "16:00-19:00"]},
        }
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("days_page:1")
    salon.press("day_2026-04-04").expect(text_contains="mañana o tarde")
    assert salon.state["step"] == "BOOK_PERIOD"

    salon.press("period_morning")
    morning = salon.state["slots"]
    assert "09:00" in morning  # último hueco del primer tramo
    assert "13:30" in morning  # último hueco del segundo tramo
    assert "16:00" not in morning

    salon.press("back_to_day")
    salon.press("days_page:1")
    salon.press("day_2026-04-04")
    salon.press("period_afternoon")
    afternoon = salon.state["slots"]
    assert afternoon == ["16:00", "16:30", "17:00", "17:30", "18:00", "18:30"]


def _last_row_titles(turn: Turn) -> list[str]:
    (last,) = [r for r in turn.replies if isinstance(r, List)][-1:]
    return [row.title for s in last.sections for row in s.rows]


def test_cambiar_turno_sustituye_volver_cuando_se_pregunto_el_turno(
    salon: Conversation,
) -> None:
    """AC-07: quien eligió mañana o tarde ve «↩️ Cambiar turno» en vez de «↩️ Volver», y
    pulsarlo repite la pregunta del turno."""
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    turn = salon.press("period_morning")
    assert salon.state["step"] == "BOOK_HOUR"
    assert _last_row_titles(turn)[-1] == "↩️ Cambiar turno"

    turn = salon.press("back_to_period")
    assert salon.state["step"] == "BOOK_PERIOD"
    turn.expect(text_contains="mañana o tarde")


def test_sin_pregunta_de_turno_la_fila_sigue_siendo_volver(salon: Conversation) -> None:
    """AC-07: si la lista de horas no pasó por la pregunta del turno (aquí, con
    `mechas` hay 8 huecos, no más de 8), la fila de vuelta sigue llevando a los días."""
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_mechas")
    turn = salon.press("day_2026-03-24")
    assert salon.state["step"] == "BOOK_HOUR"
    assert salon.state["period"] is None
    assert _last_row_titles(turn)[-1] == "↩️ Volver"
    # «Cambiar turno» no se ofreció: pulsarlo sería un payload inventado.
    salon.press("back_to_day")
    assert salon.state["step"] == "BOOK_DAY"


def test_cambiar_turno_recalcula_cuando_se_llena_el_otro_turno(salon: Conversation) -> None:
    """AC-08: si mientras se elige ya no hace falta preguntar el turno (aquí, la tarde se
    llena entera), «Cambiar turno» lleva directamente a la lista completa con «↩️ Volver»."""
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    salon.press("period_morning")
    assert salon.state["step"] == "BOOK_HOUR"

    salon.calendar.add(
        CalendarEvent(
            "block_afternoon",
            "Bloqueo",
            "",
            datetime.fromisoformat("2026-03-24T16:00:00+01:00"),
            datetime.fromisoformat("2026-03-24T21:00:00+01:00"),
        )
    )
    booking.availability_cache.invalidate((configuration().calendar_id, date(2026, 3, 24)))

    turn = salon.press("back_to_period")
    assert salon.state["step"] == "BOOK_HOUR"
    assert salon.state["period"] is None
    assert _last_row_titles(turn)[-1] == "↩️ Volver"


def test_cambiar_turno_recalcula_cuando_el_dia_se_llena(salon: Conversation) -> None:
    """AC-08: si el día se llena por completo mientras se elige el turno, «Cambiar turno»
    avisa y vuelve a los días, sin pasar por el menú."""
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    salon.press("period_morning")
    assert salon.state["step"] == "BOOK_HOUR"

    salon.calendar.add(
        CalendarEvent(
            "block_full_day",
            "Bloqueo",
            "",
            datetime.fromisoformat("2026-03-24T10:00:00+01:00"),
            datetime.fromisoformat("2026-03-24T21:00:00+01:00"),
        )
    )
    booking.availability_cache.invalidate((configuration().calendar_id, date(2026, 3, 24)))

    turn = salon.press("back_to_period")
    assert salon.state["step"] == "BOOK_DAY"
    turn.expect(text_contains=configuration().texts.no_slots)

    # Una entrega duplicada del mismo payload (el día ya está lleno): repite la lista
    # de días, nunca el menú.
    turn = salon.press("back_to_period")
    assert salon.state["step"] == "BOOK_DAY"


def test_cambiar_turno_repetido_no_vuelve_al_menu(salon: Conversation) -> None:
    """AC-08: una entrega duplicada del mismo payload «Cambiar turno» (p. ej. un reintento
    del canal) repite lo último que se mostró, nunca el menú, tanto si eso deja al
    cliente en la pregunta del turno como si lo deja en la lista de días."""
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    salon.press("period_morning")

    salon.press("back_to_period").expect(text_contains="mañana o tarde")
    assert salon.state["step"] == "BOOK_PERIOD"

    # La misma pulsación llega dos veces seguidas: sigue en la pregunta del turno.
    turn = salon.press("back_to_period")
    assert salon.state["step"] == "BOOK_PERIOD"
    turn.expect(text_contains="mañana o tarde")

    salon.press("period_afternoon")
    assert salon.state["step"] == "BOOK_HOUR"

    turn = salon.press("back_to_period")
    assert salon.state["step"] == "BOOK_PERIOD"
    turn.expect(text_contains="mañana o tarde")


def test_cambiar_turno_al_mover_una_cita_conserva_servicio_y_origen(
    salon: Conversation,
) -> None:
    """AC-09: al mover una cita, «Cambiar turno» recalcula igual y conserva la cita de
    origen y el nombre que se va a reutilizar."""
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    salon.press("period_morning")
    salon.press("hour_10:00")
    salon.send("Lucía")
    origin = salon.calendar.created[0].gcal_id

    salon.press("back_to_menu")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-25")
    assert salon.state["step"] == "BOOK_PERIOD"
    salon.press("period_morning")
    assert salon.state["move_source"] == origin
    assert salon.state["move_name"] == "Lucía"

    salon.press("back_to_period").expect(text_contains="mañana o tarde")
    assert salon.state["move_source"] == origin
    assert salon.state["move_name"] == "Lucía"

    salon.press("period_afternoon")
    salon.press("hour_16:00")
    assert len(salon.calendar.created) == 2
    moved = salon.calendar.created[1]
    assert moved.summary == "Corte de pelo - Lucía"
    assert moved.start == datetime.fromisoformat("2026-03-25T16:00:00+01:00")
    assert salon.calendar.cancelled == [origin]


def test_cambiar_turno_en_modo_evento_conserva_el_modo(salon: Conversation) -> None:
    """AC-09: en el modo evento, «Cambiar turno» recalcula igual y sigue en ese modo."""
    salon.config = configuration(
        special_event={
            "active": True,
            "name": "Apertura especial",
            "days": {"2026-04-04": ["08:00-09:30", "10:00-14:00", "16:00-19:00"]},
        }
    )
    salon.send("hola")
    salon.press("menu_book_event")
    salon.press("service_corte")
    salon.press("day_2026-04-04")
    salon.press("period_morning")
    assert salon.state["mode"] == "event"

    salon.press("back_to_period").expect(text_contains="mañana o tarde")
    assert salon.state["mode"] == "event"

    salon.press("period_afternoon")
    salon.press("hour_16:00").expect(text_contains="nombre")
    salon.send("Lucía").expect(text_contains="¡Tu cita está confirmada!")
