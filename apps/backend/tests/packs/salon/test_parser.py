"""
Unit tests for utils/parser.py.
All functions must be case-insensitive, accent-tolerant and never raise.
"""

import pytest

from core.text import fold as _norm
from core.text import strip_html as _strip_html
from packs.salon.parser import (
    parse_cfg,
    parse_name,
    parse_phone,
    parse_status,
    set_field,
)
from packs.salon.parser import parse_service_title as parse_service


class TestNorm:
    def test_lowercase(self) -> None:
        assert _norm("CONFIRMADA") == "confirmada"

    def test_accent_stripped(self) -> None:
        assert _norm("sí") == "si"
        assert _norm("Sí") == "si"
        assert _norm("SÍ") == "si"

    def test_nfc_precomposed(self) -> None:
        assert _norm("é") == "e"
        assert _norm("é") == "e"

    def test_whitespace_stripped(self) -> None:
        assert _norm("  pendiente  ") == "pendiente"

    def test_empty_string(self) -> None:
        assert _norm("") == ""

    def test_none_like_empty(self) -> None:
        assert _norm("") == ""

    def test_mixed(self) -> None:
        assert _norm("  PéNdIeNtE  ") == "pendiente"


class TestStripHtml:
    def test_no_html(self) -> None:
        assert _strip_html("Nombre: Juan") == "Nombre: Juan"

    def test_br_becomes_newline(self) -> None:
        result = _strip_html("Estado: confirmada<br>Recordatorio: no")
        assert "\n" in result
        assert "<br>" not in result

    def test_tags_removed(self) -> None:
        result = _strip_html("<p>Hola</p>")
        assert "<p>" not in result
        assert "Hola" in result

    def test_entities_decoded(self) -> None:
        assert _strip_html("&amp;") == "&"
        assert _strip_html("&nbsp;") == "\xa0"
        assert _strip_html("&lt;b&gt;") == "<b>"

    def test_empty(self) -> None:
        assert _strip_html("") == ""

    def test_none_passthrough(self) -> None:
        assert _strip_html("") == ""


class TestParseName:
    def test_basic(self) -> None:
        assert parse_name("Nombre: Juan García") == "Juan García"

    def test_case_insensitive(self) -> None:
        assert parse_name("NOMBRE: María") == "María"

    def test_extra_spaces(self) -> None:
        assert parse_name("Nombre:   Paco  ") == "Paco"

    def test_missing(self) -> None:
        assert parse_name("Estado: confirmada") is None

    def test_empty(self) -> None:
        assert parse_name("") is None

    def test_none(self) -> None:
        assert parse_name(None) is None

    def test_multiline(self) -> None:
        desc = "Nombre: Luis\nTelefono: 34600000001\nEstado: confirmada"
        assert parse_name(desc) == "Luis"


class TestParsePhone:
    def test_telefono_field(self) -> None:
        assert parse_phone("Telefono: 34600000001") == "34600000001"

    def test_tel_prefix_is_not_a_phone_field(self) -> None:
        assert parse_phone("Tel: 34600000001") is None

    def test_spaces_stripped(self) -> None:
        assert parse_phone("Telefono: 346 000 000 01") == "34600000001"

    def test_dashes_stripped(self) -> None:
        assert parse_phone("Telefono: 346-000-000-01") == "34600000001"

    def test_plus_prefix_stripped_for_normalisation(self) -> None:
        result = parse_phone("Telefono: +34600000001")
        assert result == "34600000001"

    def test_9digit_spanish_number_normalised(self) -> None:
        assert parse_phone("Telefono: 600000001") == "34600000001"

    def test_9digit_with_spaces_normalised(self) -> None:
        assert parse_phone("Telefono: 600 000 001") == "34600000001"

    def test_9digit_with_plus_normalised(self) -> None:
        assert parse_phone("Telefono: +600000001") == "34600000001"

    def test_11digit_with_country_code_unchanged(self) -> None:
        assert parse_phone("Telefono: 34600000001") == "34600000001"

    def test_too_short_rejected(self) -> None:
        assert parse_phone("Telefono: 123") is None

    def test_too_long_rejected(self) -> None:
        assert parse_phone("Telefono: 1234567890123456") is None

    def test_missing(self) -> None:
        assert parse_phone("Estado: confirmada") is None

    def test_empty(self) -> None:
        assert parse_phone("") is None

    def test_html_in_description(self) -> None:
        assert parse_phone("Telefono: 34600000001<br>Estado: confirmada") == "34600000001"

    def test_does_not_join_a_number_split_by_a_later_line(self) -> None:
        """A short value followed by a line break and another field never gets glued
        into a single, longer, wrong number."""
        assert parse_phone("Telefono: 123\n456789") is None
        assert parse_phone("Telefono: 600\nEstado: confirmada") is None

    def test_dot_separator_stripped(self) -> None:
        assert parse_phone("Telefono: 600.11.22.33") == "34600112233"

    def test_parentheses_around_country_code_stripped(self) -> None:
        assert parse_phone("Telefono: (34) 600 11 22 33") == "34600112233"

    def test_0034_prefix_normalised_like_plus_34(self) -> None:
        assert parse_phone("Telefono: 0034600112233") == "34600112233"


class TestParseStatus:
    def test_confirmada(self) -> None:
        assert parse_status("Estado: confirmada") == "confirmada"

    def test_pendiente(self) -> None:
        assert parse_status("Estado: pendiente") == "pendiente"

    def test_uppercase(self) -> None:
        assert parse_status("ESTADO: CONFIRMADA") == "confirmada"

    def test_with_accent(self) -> None:
        assert parse_status("Estado: Confirmáda") == "confirmada"

    def test_unknown_value(self) -> None:
        assert parse_status("Estado: cancelada") is None

    def test_missing(self) -> None:
        assert parse_status("Nombre: Juan") is None

    def test_empty(self) -> None:
        assert parse_status("") is None


class TestParseCfg:
    def test_cerrado(self) -> None:
        assert parse_cfg("[CFG] CERRADO") == ("closed", ())

    def test_vacaciones(self) -> None:
        assert parse_cfg("[CFG] Vacaciones") == ("closed", ())

    def test_horario(self) -> None:
        result = parse_cfg("[CFG] HORARIO 10:00-14:00")
        assert result == ("hours", (("10:00", "14:00"),))

    def test_horario_no_space(self) -> None:
        result = parse_cfg("[CFG] HORARIO10:00-14:00")
        assert result == ("hours", (("10:00", "14:00"),))

    def test_horario_en_dash(self) -> None:
        result = parse_cfg("[CFG] HORARIO 10:00–14:00")
        assert result == ("hours", (("10:00", "14:00"),))

    def test_horario_em_dash(self) -> None:
        result = parse_cfg("[CFG] HORARIO 10:00—14:00")
        assert result == ("hours", (("10:00", "14:00"),))

    def test_horario_split_schedule_with_two_ranges(self) -> None:
        result = parse_cfg("[CFG] HORARIO 10:00-14:00, 17:00-20:00")
        assert result == ("hours", (("10:00", "14:00"), ("17:00", "20:00")))

    def test_cfg_lowercase(self) -> None:
        assert parse_cfg("[cfg] cerrado") == ("closed", ())

    def test_cfg_with_accents(self) -> None:
        assert parse_cfg("[CFG] Vacáciones") == ("closed", ())

    def test_no_cfg_tag(self) -> None:
        assert parse_cfg("CERRADO") is None

    def test_cfg_unknown_type(self) -> None:
        assert parse_cfg("[CFG] DESCANSO") is None

    def test_empty(self) -> None:
        assert parse_cfg("") is None

    def test_none(self) -> None:
        assert parse_cfg(None) is None

    def test_horario_single_digit_hour(self) -> None:
        result = parse_cfg("[CFG] HORARIO 9:00-13:00")
        assert result == ("hours", (("9:00", "13:00"),))

    def test_horario_24_00_is_the_end_of_the_day(self) -> None:
        result = parse_cfg("[CFG] HORARIO 10:00-24:00")
        assert result == ("hours", (("10:00", "24:00"),))

    def test_horario_start_equal_to_end_is_invalid(self) -> None:
        assert parse_cfg("[CFG] HORARIO 10:00-10:00") == ("closed", ())

    @pytest.mark.parametrize(
        "title",
        [
            "[CFG] HORARIO 10:00-25:00",
            "[CFG] HORARIO 10:00-24:30",
            "[CFG] HORARIO 10:00-10:75",
            "[CFG] HORARIO 24:00-24:00",
            "[CFG] HORARIO 99:99-10:00",
        ],
    )
    def test_horario_with_an_impossible_time_closes_the_day_and_is_logged(
        self, title: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING", logger="packs.salon.parser"):
            assert parse_cfg(title) == ("closed", ())
        assert "no válida" in caplog.text
        assert "[CFG]" in caplog.text and title not in caplog.text

    def test_horario_with_one_invalid_range_keeps_the_valid_one(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING", logger="packs.salon.parser"):
            result = parse_cfg("[CFG] HORARIO 10:00-14:00, 20:00-19:00")
        assert result == ("hours", (("10:00", "14:00"),))
        assert "no válid" in caplog.text
        assert "[CFG]" in caplog.text

    @pytest.mark.parametrize(
        "title",
        [
            "[CFG] HORARIO 10:00-13:00 (cerrado por la tarde)",
            "[CFG] HORARIO 10:00-13:00 vacaciones de verano",
        ],
    )
    def test_a_valid_schedule_wins_over_a_cerrado_note(self, title: str) -> None:
        assert parse_cfg(title) == ("hours", (("10:00", "13:00"),))

    def test_a_title_with_only_cerrado_still_closes(self) -> None:
        assert parse_cfg("[CFG] cerrado por obras") == ("closed", ())


class TestParseServiceFromTitle:
    def test_basic_corte(self) -> None:
        result = parse_service_title("Corte - Juan Garcia")
        assert result == ("corte", "Juan Garcia")

    def test_corte_barba_matches_its_key_with_spaces(self) -> None:
        result = parse_service_title("Corte barba - Paco")
        assert result == ("corte_barba", "Paco")

    def test_mechas(self) -> None:
        result = parse_service_title("Mechas - Ana Lopez")
        assert result == ("mechas", "Ana Lopez")

    def test_unknown_returns_none(self) -> None:
        assert parse_service_title("Permanente - Lucia") == (None, None)

    def test_tinte_recognised_from_config(self) -> None:
        assert parse_service_title("Tinte - Lucia") == ("tinte", "Lucia")

    def test_corte_barba_beats_corte_longest_match_wins(self) -> None:
        result = parse_service_title("Corte de pelo + barba - Ana")
        assert result == ("corte_barba", "Ana")

    def test_empty_string(self) -> None:
        assert parse_service_title("") == (None, None)

    def test_none_input(self) -> None:
        assert parse_service_title(None) == (None, None)

    def test_accent_tolerance(self) -> None:
        assert parse_service_title("Méchas - Ángela") == ("mechas", "Ángela")

    def test_nombre_original_casing_preserved(self) -> None:
        key, name = parse_service_title("Corte - María José")
        assert key == "corte"
        assert name == "María José"

    def test_no_separator_returns_none(self) -> None:
        assert parse_service_title("Corte Juan Garcia") == (None, None)

    def test_em_dash_separator(self) -> None:
        result = parse_service_title("Corte – Juan Garcia")
        assert result == ("corte", "Juan Garcia")


class TestSetField:
    def test_append_new_field(self) -> None:
        result = set_field("Nombre: Ana", "Estado", "confirmada")
        assert "Estado: confirmada" in result
        assert "Nombre: Ana" in result

    def test_replace_existing_field(self) -> None:
        desc = "Nombre: Ana\nEstado: pendiente"
        result = set_field(desc, "Estado", "confirmada")
        assert "Estado: confirmada" in result
        assert "pendiente" not in result

    def test_case_insensitive_replace(self) -> None:
        desc = "ESTADO: pendiente"
        result = set_field(desc, "Estado", "confirmada")
        assert result.count("Estado") == 1 or result.count("estado") + result.count("Estado") == 1
        assert "pendiente" not in result

    def test_removes_duplicates(self) -> None:
        desc = "Estado: pendiente\nEstado: pendiente"
        result = set_field(desc, "Estado", "confirmada")
        assert result.count("Estado:") == 1
        assert "confirmada" in result

    def test_empty_description(self) -> None:
        result = set_field("", "Estado", "confirmada")
        assert result == "Estado: confirmada"

    def test_none_description(self) -> None:
        result = set_field(None, "Estado", "confirmada")
        assert result == "Estado: confirmada"

    def test_other_fields_preserved(self) -> None:
        desc = "Nombre: Juan\nTelefono: 34600000001\nEstado: pendiente"
        result = set_field(desc, "Estado", "confirmada")
        assert "Nombre: Juan" in result
        assert "Telefono: 34600000001" in result


def parse_service_title(title: str | None) -> tuple[str | None, str | None]:
    return parse_service(
        title,
        {
            "corte": "Corte de pelo",
            "corte_barba": "Corte de pelo + barba",
            "mechas": "Mechas",
            "tinte": "Tinte",
        },
    )
