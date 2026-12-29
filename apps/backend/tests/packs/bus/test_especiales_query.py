"""packs/bus/tests/test_especiales_query.py — motor de consulta con `especiales/`
(CHG-2.2): índices del loader, estados por línea, prioridad sobre
`sin_servicio_todas_las_lineas`, `Consulta.especiales` y alcanzabilidad.

Usa `fixtures/horarios_especiales_motor/`, una red sintética con un especial
por estado:

- `feria` («Feria de Alfa», 10-12/03/2027 y el domingo 14/03/2027, resto
  habitual): `linea-horario` horario (y no circula en marzo), `linea-refuerzo`
  refuerzo (su 07:00 coincide con el normal), `linea-sin-servicio`,
  `linea-sin-datos` y `linea-epsilon` horario (único viaje Alfa → Epsilon).
- `mercado` («Abastos de Eta», 11/03/2027): `linea-habitual` refuerzo. Su
  nombre va antes que el de `feria` por orden alfabético, y su id después.
- `navidad` (25/12/2026, día de `sin_servicio_todas_las_lineas`, resto
  habitual): `linea-horario` horario, `linea-refuerzo` refuerzo,
  `linea-sin-servicio` y `linea-sin-datos`.
"""

from __future__ import annotations

import shutil
from datetime import date, datetime, time
from pathlib import Path

import pytest

from packs.bus import loader, query
from packs.bus.loader import Horarios

FIXTURE = Path(__file__).parent / "fixtures" / "horarios_especiales_motor"
HORARIOS = loader.cargar(FIXTURE)

FERIA = "Servicio especial: Feria de Alfa"
MERCADO = "Servicio especial: Abastos de Eta"
NAVIDAD = "Servicio especial: Navidad"

MIE_FERIA = date(2027, 3, 10)
JUE_FERIA_Y_MERCADO = date(2027, 3, 11)
DOM_FERIA = date(2027, 3, 14)
LUN_ANTES = date(2027, 3, 8)
MAR_ANTES = date(2027, 3, 9)
NAVIDAD_2026 = date(2026, 12, 25)
ANIO_NUEVO_2027 = date(2027, 1, 1)


@pytest.fixture(scope="module")
def sin_especiales(tmp_path_factory: pytest.TempPathFactory) -> Horarios:
    """El mismo dataset sin `especiales/`: lo que daría el motor sin ellos."""
    destino = tmp_path_factory.mktemp("sin_especiales") / "horarios"
    shutil.copytree(FIXTURE, destino, ignore=shutil.ignore_patterns("especiales"))
    return loader.cargar(destino)


def _salidas(c: query.Consulta) -> list[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    return [(s.hora_salida.strftime("%H:%M"), s.lineas, s.notas) for s in c.salidas]


def test_las_fechas_de_la_fixture_son_las_esperadas() -> None:
    assert MIE_FERIA.weekday() == 2
    assert DOM_FERIA.weekday() == 6
    assert NAVIDAD_2026.weekday() == 4


# ── Loader ─────────────────────────────────────────────────────────────────


def test_el_loader_indexa_los_viajes_especiales_detras_de_los_de_linea() -> None:
    especiales = [v for v in HORARIOS.viajes if v.especial is not None]
    normales = [v for v in HORARIOS.viajes if v.especial is None]
    assert HORARIOS.viajes == (*normales, *especiales)
    assert len(especiales) == 7
    assert {v.especial for v in especiales} == {"feria", "mercado", "navidad"}
    assert any(v.especial == "feria" for v in HORARIOS.localidad_viajes["epsilon"])


def test_el_loader_indexa_el_estado_efectivo_por_linea_y_fecha() -> None:
    feria = HORARIOS.modelo.especiales["feria"]
    navidad = HORARIOS.modelo.especiales["navidad"]
    por_linea = HORARIOS.especiales_por_linea
    assert por_linea["linea-horario"][MIE_FERIA] == (feria, "horario")
    assert por_linea["linea-horario"][NAVIDAD_2026] == (navidad, "horario")
    assert por_linea["linea-sin-datos"][DOM_FERIA] == (feria, "sin_datos")
    assert set(por_linea["linea-refuerzo"]) == {
        date(2027, 3, 10),
        date(2027, 3, 11),
        date(2027, 3, 12),
        DOM_FERIA,
        NAVIDAD_2026,
    }
    # `habitual` (por `resto`) no entra en el índice.
    assert set(por_linea["linea-habitual"]) == {JUE_FERIA_Y_MERCADO}


def test_los_viajes_especiales_no_cambian_pueblos_ni_festivos_por_linea(
    sin_especiales: Horarios,
) -> None:
    assert HORARIOS.lineas_pueblos == sin_especiales.lineas_pueblos
    assert HORARIOS.festivos_por_linea == sin_especiales.festivos_por_linea
    assert "epsilon" not in HORARIOS.lineas_pueblos["linea-epsilon"]


# ── AC-04: estados por línea ─────────────────────────────────────────────────


def test_horario_da_solo_los_viajes_del_especial() -> None:
    # linea-horario no circula en marzo: su horario normal no cuenta.
    c = query.consultar(HORARIOS, "alfa", "beta", MIE_FERIA)
    assert c.estado == "con_salidas"
    assert _salidas(c) == [
        ("09:15", ("linea-horario",), (FERIA,)),
        ("11:00", ("linea-habitual",), ()),
    ]
    assert c.especiales == ("Feria de Alfa",)


def test_horario_no_mira_la_clase_de_dia_ni_el_estado_normal() -> None:
    # Domingo: las dos líneas están sin servicio en su horario normal.
    c = query.consultar(HORARIOS, "alfa", "beta", DOM_FERIA)
    assert _salidas(c) == [("09:15", ("linea-horario",), (FERIA,))]


def test_refuerzo_suma_el_normal_y_fusiona_el_viaje_que_coincide() -> None:
    c = query.consultar(HORARIOS, "alfa", "gamma", MIE_FERIA)
    assert _salidas(c) == [
        ("07:00", ("linea-refuerzo",), ()),  # normal y especial: una salida sin nota
        ("12:00", ("linea-refuerzo",), (FERIA,)),
        ("15:00", ("linea-refuerzo",), ()),
    ]


def test_refuerzo_en_un_dia_sin_servicio_normal_da_los_viajes_del_especial() -> None:
    c = query.consultar(HORARIOS, "alfa", "gamma", DOM_FERIA)
    assert c.estado == "con_salidas"
    assert _salidas(c) == [
        ("07:00", ("linea-refuerzo",), (FERIA,)),
        ("12:00", ("linea-refuerzo",), (FERIA,)),
    ]


def test_sin_servicio_no_da_salidas_de_la_linea() -> None:
    c = query.consultar(HORARIOS, "alfa", "delta", MIE_FERIA)
    assert c.estado == "sin_servicio"
    assert c.salidas == ()
    assert c.especiales == ("Feria de Alfa",)
    assert c.sin_servicio_general is False
    # 11 y 12 de feria, 13 sábado sin servicio, 14 de feria: el lunes 15.
    assert c.siguiente_con_servicio == date(2027, 3, 15)


def test_sin_datos_entra_en_lineas_sin_datos() -> None:
    c = query.consultar(HORARIOS, "alfa", "fi", MIE_FERIA)
    assert c.estado == "sin_datos"
    assert c.lineas_sin_datos == ("linea-sin-datos",)
    assert c.especiales == ("Feria de Alfa",)


def test_habitual_es_exactamente_lo_mismo_que_sin_el_especial(
    sin_especiales: Horarios,
) -> None:
    for fecha in (MIE_FERIA, DOM_FERIA, date(2027, 3, 12)):
        assert query.consultar(HORARIOS, "alfa", "eta", fecha) == query.consultar(
            sin_especiales, "alfa", "eta", fecha
        )


# Días cuyo resultado, incluido el siguiente día con salidas, no depende de un
# especial (el sábado 13/03 sí: su siguiente día con salidas es el domingo de feria).
@pytest.mark.parametrize("fecha", [LUN_ANTES, MAR_ANTES, date(2027, 3, 15), date(2026, 12, 24)])
@pytest.mark.parametrize(
    ("origen", "destino"),
    [
        ("alfa", "beta"),
        ("alfa", "gamma"),
        ("alfa", "delta"),
        ("alfa", "fi"),
        ("alfa", "eta"),
        ("beta", "delta"),
        ("beta", "eta"),
    ],
)
def test_fuera_de_las_fechas_de_un_especial_nada_cambia(
    sin_especiales: Horarios, origen: str, destino: str, fecha: date
) -> None:
    assert query.consultar(HORARIOS, origen, destino, fecha) == query.consultar(
        sin_especiales, origen, destino, fecha
    )


def test_los_viajes_especiales_respetan_ya_salio() -> None:
    ahora = datetime(2027, 3, 10, 10, 0)
    c = query.consultar(HORARIOS, "alfa", "gamma", MIE_FERIA, ahora=ahora)
    assert [(s.hora_salida, s.ya_salio) for s in c.salidas] == [
        (time(7, 0), True),
        (time(12, 0), False),
        (time(15, 0), False),
    ]


# ── AC-05: sin servicio general ──────────────────────────────────────────────


def test_navidad_horario_sustituye_el_sin_servicio_general() -> None:
    # linea-habitual (también Alfa → Beta) no está afectada: sigue cortada.
    c = query.consultar(HORARIOS, "alfa", "beta", NAVIDAD_2026)
    assert c.estado == "con_salidas"
    assert _salidas(c) == [("09:00", ("linea-horario",), (NAVIDAD,))]
    assert c.sin_servicio_general is False
    assert c.especiales == ("Navidad",)
    assert c.info_dia is not None and c.info_dia.es_festivo


def test_navidad_refuerzo_solo_da_los_viajes_del_especial() -> None:
    c = query.consultar(HORARIOS, "alfa", "gamma", NAVIDAD_2026)
    assert _salidas(c) == [("10:00", ("linea-refuerzo",), (NAVIDAD,))]
    assert c.sin_servicio_general is False


def test_navidad_sin_datos_da_sin_datos() -> None:
    c = query.consultar(HORARIOS, "alfa", "fi", NAVIDAD_2026)
    assert c.estado == "sin_datos"
    assert c.lineas_sin_datos == ("linea-sin-datos",)
    assert c.sin_servicio_general is False


def test_navidad_sin_servicio_de_un_especial_no_es_el_general() -> None:
    c = query.consultar(HORARIOS, "alfa", "delta", NAVIDAD_2026)
    assert c.estado == "sin_servicio"
    assert c.sin_servicio_general is False
    assert c.especiales == ("Navidad",)


def test_navidad_las_lineas_no_afectadas_siguen_sin_servicio_general() -> None:
    c = query.consultar(HORARIOS, "alfa", "eta", NAVIDAD_2026)
    assert c.estado == "sin_servicio"
    assert c.sin_servicio_general is True
    assert c.especiales == ()


def test_sin_especial_el_sin_servicio_general_es_como_hoy(sin_especiales: Horarios) -> None:
    casos = [
        (HORARIOS, ANIO_NUEVO_2027),  # ningún especial ese día
        (sin_especiales, ANIO_NUEVO_2027),
        (sin_especiales, NAVIDAD_2026),
    ]
    for horarios, fecha in casos:
        c = query.consultar(horarios, "alfa", "beta", fecha)
        assert c.estado == "sin_servicio"
        assert c.sin_servicio_general is True
        assert c.especiales == ()


# ── AC-06: especiales de la consulta y alcanzabilidad ────────────────────────


def test_especiales_por_orden_de_id_y_no_de_nombre() -> None:
    c = query.consultar(HORARIOS, "alfa", "beta", JUE_FERIA_Y_MERCADO)
    assert c.especiales == ("Feria de Alfa", "Abastos de Eta")
    assert _salidas(c) == [
        ("09:15", ("linea-horario",), (FERIA,)),
        ("11:00", ("linea-habitual",), ()),
        ("13:00", ("linea-habitual",), (MERCADO,)),
    ]


def test_especiales_cuenta_tambien_sin_servicio_y_sin_datos() -> None:
    assert query.consultar(HORARIOS, "alfa", "delta", DOM_FERIA).especiales == ("Feria de Alfa",)
    assert query.consultar(HORARIOS, "alfa", "fi", DOM_FERIA).especiales == ("Feria de Alfa",)
    assert query.consultar(HORARIOS, "alfa", "eta", MIE_FERIA).especiales == ()


def test_par_conectado_solo_por_viajes_especiales(sin_especiales: Horarios) -> None:
    c = query.consultar(HORARIOS, "alfa", "epsilon", MIE_FERIA)
    assert c.estado == "con_salidas"
    assert _salidas(c) == [("10:00", ("linea-epsilon",), (FERIA,))]

    otro_dia = query.consultar(HORARIOS, "alfa", "epsilon", MAR_ANTES)
    assert otro_dia.estado == "sin_servicio"
    assert otro_dia.siguiente_con_servicio == MIE_FERIA
    assert otro_dia.especiales == ()

    assert "epsilon" in query.destinos_desde(HORARIOS, "alfa")
    assert "epsilon" in query.destinos_desde(HORARIOS, "alfa", linea="linea-epsilon")
    assert "epsilon" not in query.destinos_desde(sin_especiales, "alfa")
    assert query.consultar(sin_especiales, "alfa", "epsilon", MIE_FERIA).estado == "sin_trayecto"


def test_siguiente_con_servicio_cuenta_un_dia_con_solo_viajes_especiales() -> None:
    # Sábado 13/03 sin servicio normal; el domingo 14/03 solo tiene el especial.
    c = query.consultar(HORARIOS, "alfa", "gamma", date(2027, 3, 13))
    assert c.estado == "sin_servicio"
    assert c.siguiente_con_servicio == DOM_FERIA


def test_la_cache_por_par_no_depende_de_la_fecha() -> None:
    horarios = loader.cargar(FIXTURE)
    primera = query.consultar(horarios, "alfa", "gamma", MIE_FERIA)
    otra = query.consultar(horarios, "alfa", "gamma", date(2027, 3, 15))
    repetida = query.consultar(horarios, "alfa", "gamma", MIE_FERIA)
    assert [s.hora_salida for s in otra.salidas] == [time(7, 0), time(15, 0)]
    assert otra.especiales == ()
    assert repetida == primera


# ── horario_normal: manda sobre todo lo demás (ADR-036) ──────────────────────

_FERIA = date(2027, 3, 11)  # jueves con los especiales `feria` y `mercado`
_NAVIDAD = date(2026, 12, 25)  # viernes festivo, sin servicio general y con especial


def _con_horario_normal(
    tmp_path: Path, *fechas: date, solo_calendario: bool = False, base: Path = FIXTURE
) -> Horarios:
    destino = tmp_path / "horarios"
    shutil.copytree(base, destino)
    (destino / "especiales").mkdir(exist_ok=True)
    if solo_calendario:
        shutil.rmtree(destino / "especiales")
        (destino / "especiales").mkdir()
    lista = ", ".join(f"{f:%d/%m/%Y}" for f in fechas)
    (destino / "especiales" / "zz-normal.yaml").write_text(
        f"nombre: Día normal\nfechas: [{lista}]\nresto: habitual\nlineas: {{}}\n"
        "horario_normal: true\n",
        encoding="utf-8",
    )
    return loader.cargar(destino)


def _pares(horarios: Horarios) -> list[tuple[str, str]]:
    ids = sorted(horarios.localidad_viajes)
    return [(a, b) for a in ids for b in ids if a != b]


def _horas(horarios: Horarios, par: tuple[str, str], fecha: date) -> list[time]:
    return [s.hora_salida for s in query.consultar(horarios, *par, fecha).salidas]


def test_horario_normal_gana_a_los_especiales_en_todas_las_lineas(tmp_path: Path) -> None:
    """El jueves de feria activado da lo mismo que el jueves sin feria siguiente."""
    horarios = _con_horario_normal(tmp_path, _FERIA)
    base = loader.cargar(FIXTURE)
    jueves_normal = date(2027, 3, 18)
    cambian = 0
    for par in _pares(base):
        consulta = query.consultar(horarios, *par, _FERIA)
        assert _horas(horarios, par, _FERIA) == _horas(base, par, jueves_normal), par
        assert consulta.especiales == ()
        assert not any("Servicio especial" in n for s in consulta.salidas for n in s.notas)
        cambian += _horas(base, par, _FERIA) != _horas(base, par, jueves_normal)
    assert cambian  # la feria sí cambiaba algo: la comparación no es vacía


def test_horario_normal_solo_cambia_el_dia_elegido(tmp_path: Path) -> None:
    horarios = _con_horario_normal(tmp_path, _FERIA)
    base = loader.cargar(FIXTURE)
    viernes_de_feria = date(2027, 3, 12)
    for par in _pares(base):
        assert query.consultar(horarios, *par, viernes_de_feria) == query.consultar(
            base, *par, viernes_de_feria
        )


@pytest.mark.parametrize("solo_calendario", [True, False], ids=["sin_especial", "con_especial"])
def test_horario_normal_gana_al_sin_servicio_general(tmp_path: Path, solo_calendario: bool) -> None:
    horarios = _con_horario_normal(tmp_path, _NAVIDAD, solo_calendario=solo_calendario)
    consultas = [query.consultar(horarios, *par, _NAVIDAD) for par in _pares(horarios)]
    assert any(c.estado == "con_salidas" for c in consultas)
    for consulta in consultas:
        assert consulta.sin_servicio_general is False
        assert consulta.especiales == ()
        if consulta.info_dia is not None and consulta.estado != "sin_trayecto":
            assert consulta.info_dia.es_festivo is False
            assert consulta.info_dia.clase_dia == "viernes"


_FICTICIOS = FIXTURE.parent / "horarios_ficticios"
_ODALLA = ("riomayor", "odalla")  # festivo local propio y un viaje solo en viernes lectivo


@pytest.mark.parametrize(
    ("fecha", "antes", "despues"),
    [
        # Viernes lectivo con festivo local: vuelve también el viaje de viernes lectivo.
        (date(2026, 10, 16), [time(9)], [time(7, 30), time(16), time(18)]),
        # Viernes Santo: horario de viernes, pero las vacaciones escolares se respetan.
        (date(2027, 3, 26), [time(9)], [time(7, 30), time(16)]),
        # Festivo en sábado: esta línea no circula los sábados.
        (date(2027, 5, 1), [time(9)], []),
    ],
    ids=["festivo_local_lectivo", "festivo_en_vacaciones", "festivo_en_sabado"],
)
def test_horario_normal_es_el_del_dia_de_la_semana(
    tmp_path: Path, fecha: date, antes: list[time], despues: list[time]
) -> None:
    assert _horas(loader.cargar(_FICTICIOS), _ODALLA, fecha) == antes
    horarios = _con_horario_normal(tmp_path, fecha, base=_FICTICIOS)
    assert _horas(horarios, _ODALLA, fecha) == despues
    assert query.consultar(horarios, *_ODALLA, fecha).festivo_local is None


def test_horario_normal_cuenta_como_siguiente_dia_con_servicio(tmp_path: Path) -> None:
    base = tmp_path / "base"
    shutil.copytree(_FICTICIOS, base)
    (base / "especiales").mkdir()
    (base / "especiales" / "corte.yaml").write_text(
        "nombre: Corte\nfechas: [24/12/2026]\nresto: sin_servicio\nlineas: {}\n",
        encoding="utf-8",
    )
    vispera = date(2026, 12, 24)
    sin_activar = query.consultar(loader.cargar(base), *_ODALLA, vispera)
    assert sin_activar.siguiente_con_servicio == date(2026, 12, 27)
    horarios = _con_horario_normal(tmp_path, _NAVIDAD, base=base)
    assert query.consultar(horarios, *_ODALLA, vispera).siguiente_con_servicio == _NAVIDAD
