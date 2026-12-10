"""packs/bus/tests/test_especiales_mensajes.py — cabecera del resultado y
descripción de la fila del día con horarios especiales (CHG-2.2), sobre
`fixtures/horarios_especiales_motor/` (ver `test_especiales_query.py`)."""

from __future__ import annotations

import dataclasses
from datetime import date, time
from pathlib import Path

import pytest

from packs.bus import conversation, loader, query
from packs.bus.messages import msg_resultado
from tests.packs.bus.demo import CONFIG

HORARIOS = loader.cargar(Path(__file__).parent / "fixtures" / "horarios_especiales_motor")

MIE_FERIA = date(2027, 3, 10)
HOY_MARZO = date(2027, 3, 1)


def _consulta(origen: str, destino: str, fecha: date) -> query.Consulta:
    return query.consultar(HORARIOS, origen, destino, fecha)


def _cabecera(consulta: query.Consulta, fecha: date, hoy: date = HOY_MARZO) -> str:
    """La línea `📅 …` del resultado."""
    texto = msg_resultado(CONFIG, consulta, HORARIOS, "Origen", "Destino", fecha, hoy)
    return next(linea for linea in texto.splitlines() if linea.startswith("📅"))


# ── Cabecera del resultado ───────────────────────────────────────────────────


def test_cabecera_de_un_especial() -> None:
    c = _consulta("alfa", "beta", MIE_FERIA)
    assert c.estado == "con_salidas"
    assert _cabecera(c, MIE_FERIA) == "📅 Miércoles 10/03 · horario especial (Feria de Alfa)"


def test_cabecera_con_dos_especiales_en_el_orden_de_la_consulta() -> None:
    fecha = date(2027, 3, 11)
    c = _consulta("alfa", "beta", fecha)
    assert _cabecera(c, fecha) == (
        "📅 Jueves 11/03 · horario especial (Feria de Alfa · Abastos de Eta)"
    )


def test_cabecera_del_especial_gana_al_festivo() -> None:
    fecha = date(2026, 12, 25)
    c = _consulta("alfa", "beta", fecha)
    assert c.info_dia is not None and c.info_dia.es_festivo
    assert _cabecera(c, fecha, hoy=date(2026, 12, 20)) == (
        "📅 Viernes 25/12 · horario especial (Navidad)"
    )


def test_cabecera_del_especial_gana_a_la_temporada() -> None:
    c = _consulta("alfa", "gamma", MIE_FERIA)
    assert c.temporadas  # la línea en refuerzo usó su temporada normal
    assert _cabecera(c, MIE_FERIA) == "📅 Miércoles 10/03 · horario especial (Feria de Alfa)"


def test_cabecera_con_el_anio_si_no_es_el_actual() -> None:
    c = _consulta("alfa", "beta", MIE_FERIA)
    assert _cabecera(c, MIE_FERIA, hoy=date(2026, 12, 1)) == (
        "📅 Miércoles 10/03/2027 · horario especial (Feria de Alfa)"
    )


@pytest.mark.parametrize(("destino", "estado"), [("delta", "sin_servicio"), ("fi", "sin_datos")])
def test_cabecera_tambien_sin_servicio_y_sin_datos(destino: str, estado: str) -> None:
    c = _consulta("alfa", destino, MIE_FERIA)
    assert c.estado == estado
    assert _cabecera(c, MIE_FERIA) == "📅 Miércoles 10/03 · horario especial (Feria de Alfa)"


def test_cabecera_sin_especiales_no_cambia() -> None:
    c = _consulta("alfa", "eta", MIE_FERIA)
    assert c.especiales == ()
    assert "especial" not in _cabecera(c, MIE_FERIA)


def test_cabecera_larga_se_recorta_a_horario_especial() -> None:
    c = _consulta("alfa", "beta", MIE_FERIA)
    base = "📅 Miércoles 10/03 · horario especial"
    # «<base> (<nombre>)» mide len(base) + 3 + len(nombre).
    justo = "x" * (120 - len(base) - 3)
    assert _cabecera(dataclasses.replace(c, especiales=(justo,)), MIE_FERIA) == (
        f"{base} ({justo})"
    )
    assert len(f"{base} ({justo})") == 120
    largo = (justo + "x",)
    assert _cabecera(dataclasses.replace(c, especiales=largo), MIE_FERIA) == base
    tres = ("A" * 40, "B" * 40, "C" * 40)
    assert _cabecera(dataclasses.replace(c, especiales=tres), MIE_FERIA) == base


# ── Fila del día en la lista de 7 días ───────────────────────────────────────


def test_descripcion_del_dia_con_especial() -> None:
    c = _consulta("alfa", "beta", MIE_FERIA)
    assert conversation._descripcion_dia(c, es_hoy=False) == (
        "especial · 2 salidas · de 09:15 a 11:00"
    )


def test_descripcion_del_dia_especial_y_festivo_no_dice_festivo() -> None:
    c = _consulta("alfa", "beta", date(2026, 12, 25))
    assert conversation._descripcion_dia(c, es_hoy=False) == "especial · 1 salida · 09:00"


@pytest.mark.parametrize(
    ("destino", "esperado"),
    [("delta", "especial · sin servicio"), ("fi", "especial · horario no disponible")],
)
def test_descripcion_del_dia_especial_sin_servicio_o_sin_datos(destino: str, esperado: str) -> None:
    c = _consulta("alfa", destino, MIE_FERIA)
    assert conversation._descripcion_dia(c, es_hoy=False) == esperado


def test_descripcion_del_dia_sin_especiales_no_cambia() -> None:
    c = _consulta("alfa", "eta", MIE_FERIA)
    assert conversation._descripcion_dia(c, es_hoy=False) == "1 salida · 11:00"


def test_descripcion_del_dia_con_especial_nunca_supera_72() -> None:
    c = _consulta("alfa", "beta", date(2026, 12, 25))
    salida = c.salidas[0]
    muchas = tuple(
        dataclasses.replace(salida, hora_salida=time(6 + i, 30), hora_llegada=time(6 + i, 59))
        for i in range(12)
    )
    # Peor caso: festivo, especial, 12 salidas y una línea sin datos.
    peor = dataclasses.replace(c, salidas=muchas, lineas_sin_datos=("linea-sin-datos",))
    for es_hoy in (False, True):
        texto = conversation._descripcion_dia(peor, es_hoy=es_hoy)
        assert texto.startswith("especial · ")
        assert "festivo" not in texto
        assert len(texto) <= 72
    assert conversation._descripcion_dia(peor, es_hoy=False) == (
        "especial · 12 salidas · de 06:30 a 17:30 · puede haber más"
    )
