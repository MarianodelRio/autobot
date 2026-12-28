"""Escenarios de conversación sobre lo que ve el cliente, no solo `compute_slots`."""

from core.testing.harness import Conversation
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
