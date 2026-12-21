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


# ── no_festivo (AC-02) ───────────────────────────────────────────────────────

_PARADAS_NO_FESTIVO = """\
localidades:
  alfa:
    nombre: Alfa
  beta:
    nombre: Beta
  gamma:
    nombre: Gamma
paradas:
  ALF: {nombre: Alfa, localidad: alfa}
  BET: {nombre: Beta, localidad: beta}
  GAM: {nombre: Gamma, localidad: gamma}
pendientes: []
"""

_CALENDARIO_NO_FESTIVO = """\
vigencia: 01/01/2026 - 31/08/2027
festivos:
  12/10/2026: Fiesta Nacional
  01/11/2026: Todos los Santos
  01/05/2027: Fiesta del Trabajo
curso:
  inicio_clases: 10/09/2026
  fin_clases: 22/06/2027
  vacaciones: []
  no_lectivos: []
pendientes: []
"""

_OBSERVACIONES_VACIAS = "{}\n"


def _linea_con_festivos(nombre: str, parada_destino: str) -> str:
    return f"""\
nombre: {nombre}
avisos: []
no_circula: []
temporadas:
  anual: todo el año
dias:
  anual:
    lunes-viernes: horario
    sabado: horario
    domingo: sin_servicio
    festivos: horario
horarios:
  - temporada: anual
    dias: lunes-viernes
    tabla: |
      ALF    {parada_destino}
      08:00  08:20
      14:00  14:20
  - temporada: anual
    dias: sabado
    tabla: |
      ALF    {parada_destino}
      09:30  09:50
  - temporada: anual
    dias: festivos
    tabla: |
      ALF    {parada_destino}
      11:00  11:20
"""


def _dataset_no_festivo(tmp_path: Path, especiales: dict[str, str]) -> Horarios:
    horarios_dir = tmp_path / "horarios"
    (horarios_dir / "lineas").mkdir(parents=True)
    (horarios_dir / "especiales").mkdir()
    (horarios_dir / "paradas.yaml").write_text(_PARADAS_NO_FESTIVO, encoding="utf-8")
    (horarios_dir / "calendario.yaml").write_text(_CALENDARIO_NO_FESTIVO, encoding="utf-8")
    (horarios_dir / "observaciones.yaml").write_text(_OBSERVACIONES_VACIAS, encoding="utf-8")
    (horarios_dir / "lineas" / "linea-beta.yaml").write_text(
        _linea_con_festivos("Alfa - Beta", "BET"), encoding="utf-8"
    )
    (horarios_dir / "lineas" / "linea-gamma.yaml").write_text(
        _linea_con_festivos("Alfa - Gamma", "GAM"), encoding="utf-8"
    )
    for eid, contenido in especiales.items():
        (horarios_dir / "especiales" / f"{eid}.yaml").write_text(contenido, encoding="utf-8")
    return loader.cargar(horarios_dir)


def test_no_festivo_en_festivo_general_usa_horario_del_dia_de_la_semana(tmp_path: Path) -> None:
    # 12/10/2026 es lunes festivo general.
    horarios = _dataset_no_festivo(
        tmp_path,
        {
            "normal-beta": """\
nombre: Día normal en Beta
fechas:
  - 12/10/2026
resto: habitual
lineas: {}
no_festivo:
  - linea-beta
"""
        },
    )
    lunes_festivo = date(2026, 10, 12)
    # La línea marcada con no_festivo usa el horario de lunes (08:00, 14:00).
    c_beta = query.consultar(horarios, "alfa", "beta", lunes_festivo)
    assert c_beta.estado == "con_salidas"
    assert [s.hora_salida for s in c_beta.salidas] == [time(8, 0), time(14, 0)]
    # La otra línea sigue usando el horario de festivos (11:00).
    c_gamma = query.consultar(horarios, "alfa", "gamma", lunes_festivo)
    assert c_gamma.estado == "con_salidas"
    assert [s.hora_salida for s in c_gamma.salidas] == [time(11, 0)]


def test_no_festivo_en_festivo_en_sabado_usa_horario_de_sabado(tmp_path: Path) -> None:
    # 01/05/2027 es sábado festivo general.
    horarios = _dataset_no_festivo(
        tmp_path,
        {
            "normal-sabado": """\
nombre: Sábado normal en Beta
fechas:
  - 01/05/2027
resto: habitual
lineas: {}
no_festivo:
  - linea-beta
"""
        },
    )
    sabado_festivo = date(2027, 5, 1)
    c_beta = query.consultar(horarios, "alfa", "beta", sabado_festivo)
    assert [s.hora_salida for s in c_beta.salidas] == [time(9, 30)]
    c_gamma = query.consultar(horarios, "alfa", "gamma", sabado_festivo)
    assert [s.hora_salida for s in c_gamma.salidas] == [time(11, 0)]


def test_no_festivo_no_afecta_a_otras_fechas_festivas(tmp_path: Path) -> None:
    horarios = _dataset_no_festivo(
        tmp_path,
        {
            "normal-octubre": """\
nombre: Día normal 12/10
fechas:
  - 12/10/2026
resto: habitual
lineas: {}
no_festivo:
  - linea-beta
"""
        },
    )
    # 01/11/2026 es otro festivo general no incluido en el especial -> sigue como festivo.
    c_beta = query.consultar(horarios, "alfa", "beta", date(2026, 11, 1))
    assert [s.hora_salida for s in c_beta.salidas] == [time(11, 0)]
