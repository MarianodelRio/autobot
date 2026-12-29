"""The source business config converted to the pack contract, plus every validation."""

from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml
from pydantic import ValidationError

from packs.salon.config import SalonConfig
from packs.salon.messages import TEMPLATE_CONFIRMATION, TEMPLATE_REMINDER
from packs.salon.pack import pack
from packs.salon.pack import required_templates as salon_required_templates
from packs.salon.slots import compute_slots


def configuration(**changes: Any) -> SalonConfig:
    raw = yaml.safe_load((Path(__file__).parent / "fixtures/config_original.yaml").read_text())
    return SalonConfig.model_validate(raw | changes)


def test_source_configuration_validates() -> None:
    cfg = configuration()
    assert cfg.business_name == "Salón Ejemplo"
    assert cfg.services["mechas"].client_presence_min == 180
    assert cfg.services["mechas"].duration_min == 60
    assert cfg.booking_window_days == 21
    assert not cfg.reminders_enabled and not cfg.manual_confirmations_enabled
    assert TEMPLATE_CONFIRMATION.name == "confirmacion_cita"
    assert TEMPLATE_REMINDER.buttons == ["Confirmar", "Cancelar"]


@pytest.mark.parametrize(
    "changes",
    [
        {"business_name": " "},
        {"contact_phone": ""},
        {"calendar_id": " "},
        {"services": {}},
        {"services": {"bad-key": {"name": "Corte", "duration_min": 30, "client_presence_min": 30}}},
        {"services": {"corte": {"name": "Corte", "duration_min": 60, "client_presence_min": 30}}},
        {"services": {"corte": {"name": "Corte", "duration_min": 0, "client_presence_min": 30}}},
        {
            "services": {
                "corte": {
                    "name": "Corte",
                    "price_eur": -1,
                    "duration_min": 30,
                    "client_presence_min": 30,
                }
            }
        },
        {"opening_hours": {}},
        {"opening_hours": {"monday": ["10:00-14:00"]}},
        {"opening_hours": {"lunes": ["25:00-26:00"]}},
        {"opening_hours": {"lunes": ["14:00-10:00"]}},
        {"opening_hours": {"lunes": ["10:00-14:00", "13:00-16:00"]}},
        {"manual_confirmations_enabled": True},
        {"manual_confirmations_since": "2026-10-01T10:00:00"},
        {"reminder_window_hours": [25, 23]},
        {"slot_step_min": 0},
        {"slot_step_min": True},
        {"min_notice_min": -1},
        {"booking_window_days": 0},
        {"max_active_bookings": 0},
        {"special_event": {"active": True}},
        {"special_event": {"days": {"2026-15-12": ["10:00-14:00"]}}},
        {"special_event": {"days": {"2026-12-25": ["14:00-10:00"]}}},
        {"business_name": "N" * 61},
        {"contact_phone": "6" * 31},
        {"booking_window_days": 91},
        {"unknown_key": 1},
        {
            "services": {
                "corte": {"name": "Corte", "duration_min": 30, "client_presence_min": 30, "x": 1}
            }
        },
        {"special_event": {"active": False, "color": "red"}},
        {"holidays": {"country": "XX"}},
        {"holidays": {"country": "ES", "subdivision": "ZZ"}},
        {
            "holidays": {
                "country": "ES",
                "closed_dates": ["2026-05-15"],
                "open_dates": ["2026-05-15"],
            }
        },
        {"holidays": {"country": "ES", "closed_dates": ["not-a-date"]}},
        {"holidays": {"country": "ES", "other": 1}},
        {"texts": {"welcome": ""}},
        {"texts": {"cancelled": "   "}},
        {"texts": {"unknown_text": "hola"}},
    ],
)
def test_invalid_configuration_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        configuration(**changes)


def test_holiday_calendar_validates_and_closes_days() -> None:
    from datetime import date

    cfg = configuration(
        holidays={
            "country": "ES",
            "subdivision": "MD",
            "closed_dates": ["2026-05-15"],
            "open_dates": ["2026-12-08"],
        }
    )
    assert cfg.holidays is not None
    assert cfg.spans(date(2026, 12, 25)) == []  # Christmas, a Friday
    assert cfg.spans(date(2026, 12, 8)) != []  # a holiday listed in open_dates
    assert cfg.spans(date(2026, 5, 15)) == []  # extra closing day
    assert cfg.spans(date(2026, 12, 4)) != []  # an ordinary Friday
    # Holidays only apply to ordinary opening, never to a special event's own days.
    assert configuration().holidays is None


def test_texts_are_trimmed() -> None:
    assert configuration(texts={"welcome": "  Hola  "}).texts.welcome == "Hola"


def test_spans_event_opens_closed_day() -> None:
    # Lunes 2026-04-06 está cerrado en el horario semanal normal.
    lunes = date(2026, 4, 6)
    assert configuration().spans(lunes) == []
    cfg = configuration(
        special_event={
            "active": True,
            "name": "Boda",
            "days": {"2026-04-06": ["10:00-14:00"]},
        }
    )
    assert cfg.spans(lunes) == [("10:00", "14:00")]


def test_spans_event_extends_open_day() -> None:
    # Sábado 2026-04-04 abre normalmente 10:00-14:00; el evento añade franjas sin solapar.
    sabado = date(2026, 4, 4)
    cfg = configuration(
        special_event={
            "active": True,
            "name": "Boda",
            "days": {"2026-04-04": ["08:00-09:30", "10:00-14:00", "16:00-19:00"]},
        }
    )
    franjas = cfg.spans(sabado)
    assert franjas == [("08:00", "09:30"), ("10:00", "14:00"), ("16:00", "19:00")]
    huecos = compute_slots(
        sabado,
        cfg.services["corte"],
        franjas,
        [],
        datetime(2026, 4, 4, 7, 0, tzinfo=ZoneInfo("Europe/Madrid")),
        cfg,
    )
    assert len(huecos) == len(set(huecos))
    assert any(h.hour == 8 for h in huecos)
    assert any(h.hour == 10 for h in huecos)
    assert any(h.hour == 16 for h in huecos)


def test_spans_event_overrides_holiday() -> None:
    # 2026-12-25 es festivo nacional (viernes) y 2026-05-15 es cierre adicional.
    cfg = configuration(
        holidays={
            "country": "ES",
            "subdivision": "MD",
            "closed_dates": ["2026-05-15"],
        },
        special_event={
            "active": True,
            "name": "Navidad",
            "days": {
                "2026-12-25": ["10:00-13:00"],
                "2026-05-15": ["09:00-12:00"],
            },
        },
    )
    assert cfg.spans(date(2026, 12, 25)) == [("10:00", "13:00")]
    assert cfg.spans(date(2026, 5, 15)) == [("09:00", "12:00")]
    # Un festivo fuera del evento sigue cerrado.
    assert cfg.spans(date(2026, 12, 8)) == []


def test_spans_inactive_no_change() -> None:
    # Con el evento inactivo, los días declarados en special_event no alteran el horario normal.
    cfg_inactivo = configuration(
        holidays={"country": "ES", "subdivision": "MD"},
        special_event={
            "active": False,
            "name": "Boda",
            "days": {
                "2026-04-06": ["10:00-14:00"],
                "2026-04-04": ["16:00-19:00"],
                "2026-12-25": ["10:00-13:00"],
            },
        },
    )
    assert cfg_inactivo.spans(date(2026, 4, 6)) == []
    assert cfg_inactivo.spans(date(2026, 4, 4)) == [("10:00", "14:00")]
    assert cfg_inactivo.spans(date(2026, 12, 25)) == []

    # Con el evento activo, un día fuera de special_event.days tampoco cambia.
    cfg_activo = configuration(
        special_event={
            "active": True,
            "name": "Boda",
            "days": {"2026-04-06": ["10:00-14:00"]},
        }
    )
    assert cfg_activo.spans(date(2026, 4, 13)) == []
    assert cfg_activo.spans(date(2026, 4, 11)) == [("10:00", "14:00")]


def test_spans_event_mode_unchanged() -> None:
    # En modo evento (event=True) solo cuentan las franjas de special_event.days.
    cfg = configuration(
        special_event={
            "active": True,
            "name": "Boda",
            "days": {"2026-04-04": ["16:00-19:00"]},
        }
    )
    assert cfg.spans(date(2026, 4, 4), event=True) == [("16:00", "19:00")]
    assert cfg.spans(date(2026, 4, 11), event=True) == []


# ── Backward compatibility: a config already saved must keep loading (AC-07) ──


def test_a_closed_day_with_an_empty_list_keeps_loading() -> None:
    cfg = configuration(opening_hours={"martes": ["10:00-14:00"], "domingo": []})
    assert cfg.spans(date(2026, 3, 29)) == []  # domingo, closed


def test_a_wide_reminder_window_keeps_loading() -> None:
    assert configuration(reminder_window_hours=[0, 1000]).reminder_window_hours == (0, 1000)


@pytest.mark.parametrize("length", [17, 80])
def test_a_special_event_name_between_17_and_80_chars_keeps_loading(length: int) -> None:
    cfg = configuration(
        special_event={
            "active": True,
            "name": "N" * length,
            "days": {"2026-04-04": ["10:00-12:00"]},
        }
    )
    assert cfg.special_event.name == "N" * length


def test_holidays_subdivision_blank_becomes_none_and_is_uppercased() -> None:
    blank = configuration(holidays={"country": "ES", "subdivision": ""})
    assert blank.holidays is not None and blank.holidays.subdivision is None
    cfg = configuration(holidays={"country": "ES", "subdivision": "md"})
    assert cfg.holidays is not None and cfg.holidays.subdivision == "MD"


def test_service_and_special_event_names_are_trimmed() -> None:
    cfg = configuration(
        services={
            "corte": {"name": "  Corte  ", "duration_min": 30, "client_presence_min": 30},
        },
        special_event={"active": True, "name": "  Boda  ", "days": {"2026-04-04": ["10:00-12:00"]}},
    )
    assert cfg.services["corte"].name == "Corte"
    assert cfg.special_event.name == "Boda"


def test_in_normal_hours() -> None:
    martes = date(2026, 3, 24)
    cfg = configuration()
    assert cfg.in_normal_hours(martes, time(10, 0))
    assert not cfg.in_normal_hours(martes, time(21, 0))  # after closing
    assert not cfg.in_normal_hours(date(2026, 3, 22), time(10, 0))  # domingo, closed


def test_required_templates_match_the_notices_turned_on() -> None:
    """AC-01: solo las plantillas de los avisos activados, en cualquier combinación."""
    since = datetime(2026, 1, 1, tzinfo=ZoneInfo("UTC"))
    assert salon_required_templates(configuration()) == []  # avisos apagados por defecto
    assert salon_required_templates(configuration(reminders_enabled=True)) == [TEMPLATE_REMINDER]
    assert salon_required_templates(
        configuration(manual_confirmations_enabled=True, manual_confirmations_since=since)
    ) == [TEMPLATE_CONFIRMATION]
    assert salon_required_templates(
        configuration(
            reminders_enabled=True,
            manual_confirmations_enabled=True,
            manual_confirmations_since=since,
        )
    ) == [TEMPLATE_CONFIRMATION, TEMPLATE_REMINDER]


def test_pack_templates_for_uses_the_config_and_falls_back_to_all_of_them() -> None:
    cfg = configuration(reminders_enabled=True)
    assert pack.templates_for(cfg) == [TEMPLATE_REMINDER]
    # A pack that declares `templates` without saying which it uses (or an unvalidated
    # config, e.g. a degraded tenant) needs all of them.
    assert pack.templates_for(None) == [TEMPLATE_CONFIRMATION, TEMPLATE_REMINDER]
