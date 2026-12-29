"""packs/bus/tests/test_especiales_formato.py — formato, modelo y validación de
`especiales/<id>.yaml` (CHG-2.1): cada regla rechaza su caso con un mensaje
concreto, y un especial correcto se refleja en `Modelo.especiales`."""

from __future__ import annotations

from pathlib import Path

import pytest

from packs.bus import formato
from tests.packs.bus.helpers import modelo_de

FIXTURES = Path(__file__).parent / "fixtures"

LINEA_BASE = """\
nombre: Línea de prueba
avisos: []
no_circula: []
temporadas:
  anual: todo el año
dias:
  anual:
    lunes-viernes: horario
    sabado: sin_servicio
    domingos-festivos: sin_servicio
horarios:
  - temporada: anual
    dias: lunes-viernes
    tabla: |
      AAA    BBB    CCC
      08:00  08:10  08:20
"""

LINEA_CON_DEMANDA = """\
nombre: Línea con demanda
telefono_demanda: "600000000"
avisos: []
no_circula: []
temporadas:
  anual: todo el año
dias:
  anual:
    lunes-viernes: horario
    sabado: sin_servicio
    domingos-festivos: sin_servicio
horarios:
  - temporada: anual
    dias: lunes-viernes
    tabla: |
      AAA    BBB    CCC
      08:00  08:10  08:20
"""

ESPECIAL_VALIDO = """\
nombre: Navidad y Año Nuevo
fechas:
  - 24/12/2026 - 25/12/2026
  - 31/12/2026 - 01/01/2027
resto: sin_servicio
lineas:
  linea-a: horario
horarios:
  - linea: linea-a
    tabla: |
      AAA    BBB    CCC
      07:00  07:10  07:20
"""

CALENDARIO_CON_SIN_SERVICIO = """\
vigencia: 01/01/2026 - 31/08/2027

festivos:
  01/01/2026: Año Nuevo
  25/12/2026: Navidad

curso:
  inicio_clases: 10/09/2026
  fin_clases: 22/06/2027
  vacaciones:
    - 23/12/2026 - 31/12/2026
  no_lectivos: []

sin_servicio_todas_las_lineas:
  - 25/12
  - 01/01

pendientes: []
"""


def _build(
    tmp_path: Path,
    *,
    lineas: dict[str, str] | None = None,
    especiales: dict[str, str] | None = None,
    paradas_fixture: str = "paradas_base.yaml",
    observaciones_fixture: str = "observaciones_base.yaml",
    calendario_texto: str | None = None,
    calendario_fixture: str = "calendario_base.yaml",
) -> Path:
    horarios_dir = tmp_path / "horarios"
    (horarios_dir / "lineas").mkdir(parents=True)
    (horarios_dir / "paradas.yaml").write_text(
        (FIXTURES / paradas_fixture).read_text(encoding="utf-8"), encoding="utf-8"
    )
    (horarios_dir / "observaciones.yaml").write_text(
        (FIXTURES / observaciones_fixture).read_text(encoding="utf-8"), encoding="utf-8"
    )
    calendario_contenido = (
        calendario_texto
        if calendario_texto is not None
        else (FIXTURES / calendario_fixture).read_text(encoding="utf-8")
    )
    (horarios_dir / "calendario.yaml").write_text(calendario_contenido, encoding="utf-8")

    for nombre, contenido in (lineas or {"linea-a": LINEA_BASE}).items():
        (horarios_dir / "lineas" / f"{nombre}.yaml").write_text(contenido, encoding="utf-8")

    if especiales:
        (horarios_dir / "especiales").mkdir()
        for nombre, contenido in especiales.items():
            (horarios_dir / "especiales" / f"{nombre}.yaml").write_text(contenido, encoding="utf-8")
    return horarios_dir


# ── AC-01: especial correcto ──────────────────────────────────────────────────


def test_especial_valido_completo(tmp_path: Path) -> None:
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": ESPECIAL_VALIDO})
    resultado = formato.validar(horarios_dir)
    modelo = modelo_de(resultado)
    assert resultado.errores == []

    especial = modelo.especiales["navidad-2026"]
    assert especial.nombre == "Navidad y Año Nuevo"
    assert especial.resto == "sin_servicio"
    assert especial.estado("linea-a") == "horario"
    assert especial.estado("linea-inexistente") == "sin_servicio"  # resto
    from datetime import date

    assert especial.fechas == frozenset(
        {
            date(2026, 12, 24),
            date(2026, 12, 25),
            date(2026, 12, 31),
            date(2027, 1, 1),
        }
    )
    assert len(especial.viajes) == 1
    viaje = especial.viajes[0]
    assert viaje.especial == "navidad-2026"
    assert viaje.temporada == ""
    assert viaje.dias == ""
    assert len(especial.tablas) == 1
    assert especial.tablas[0].especial == "navidad-2026"

    linea_a = modelo.lineas["linea-a"]
    assert all(v.especial is None for v in linea_a.viajes)
    assert viaje not in linea_a.viajes
    assert especial.tablas[0] not in linea_a.tablas


def test_especial_valido_con_varios_estados(tmp_path: Path) -> None:
    especial = """\
nombre: Varios estados
fechas:
  - 24/12/2026
resto: sin_servicio
lineas:
  linea-a: horario
  linea-b: refuerzo
  linea-c: sin_datos
  linea-d: habitual
horarios:
  - linea: linea-a
    tabla: |
      AAA    BBB    CCC
      07:00  07:10  07:20
  - linea: linea-b
    tabla: |
      AAA    BBB    CCC
      07:30  07:40  07:50
"""
    horarios_dir = _build(
        tmp_path,
        lineas={
            "linea-a": LINEA_BASE,
            "linea-b": LINEA_BASE.replace("Línea de prueba", "Línea B"),
            "linea-c": LINEA_BASE.replace("Línea de prueba", "Línea C"),
            "linea-d": LINEA_BASE.replace("Línea de prueba", "Línea D"),
        },
        especiales={"varios-estados": especial},
    )
    resultado = formato.validar(horarios_dir)
    especial_modelo = modelo_de(resultado).especiales["varios-estados"]
    assert resultado.errores == []
    assert especial_modelo.estado("linea-a") == "horario"
    assert especial_modelo.estado("linea-b") == "refuerzo"
    assert especial_modelo.estado("linea-c") == "sin_datos"
    assert especial_modelo.estado("linea-d") == "habitual"
    assert especial_modelo.estado("linea-sin-nombrar") == "sin_servicio"  # resto


def test_sin_especiales_no_cambia_nada(tmp_path: Path) -> None:
    horarios_dir = _build(tmp_path)
    resultado = formato.validar(horarios_dir)
    modelo = modelo_de(resultado)
    assert resultado.errores == []
    assert modelo.especiales == {}


# ── AC-02: cada caso de error, con su mensaje ─────────────────────────────────


def _reemplaza(texto: str, viejo: str, nuevo: str) -> str:
    assert viejo in texto
    return texto.replace(viejo, nuevo)


@pytest.mark.parametrize(
    ("especial_yaml", "mensaje_esperado"),
    [
        (ESPECIAL_VALIDO.replace("nombre: Navidad y Año Nuevo\n", ""), "obligatorio"),
        (
            "\n".join(
                line for line in ESPECIAL_VALIDO.splitlines() if not line.startswith("fechas")
            )
            .replace("  - 24/12/2026 - 25/12/2026", "")
            .replace("  - 31/12/2026 - 01/01/2027", ""),
            "obligatorio",
        ),
        (_reemplaza(ESPECIAL_VALIDO, "resto: sin_servicio\n", ""), "obligatorio"),
        (
            "\n".join(
                line
                for line in ESPECIAL_VALIDO.splitlines()
                if not (line.startswith("lineas:") or line.strip() == "linea-a: horario")
            ),
            "obligatorio",
        ),
        (ESPECIAL_VALIDO + "campo_raro: 1\n", "desconocido"),
        (_reemplaza(ESPECIAL_VALIDO, "nombre: Navidad y Año Nuevo", "nombre: ''"), "no vacío"),
        (
            _reemplaza(
                ESPECIAL_VALIDO,
                "nombre: Navidad y Año Nuevo",
                "nombre: " + "x" * 41,
            ),
            "máximo",
        ),
        (
            _reemplaza(ESPECIAL_VALIDO, "24/12/2026 - 25/12/2026", "24/12/26 - 25/12/2026"),
            "inválida",
        ),
        (
            _reemplaza(ESPECIAL_VALIDO, "24/12/2026 - 25/12/2026", "25/12/2026 - 24/12/2026"),
            "invertido",
        ),
        (
            _reemplaza(
                ESPECIAL_VALIDO,
                "31/12/2026 - 01/01/2027",
                "24/12/2026 - 25/12/2026",
            ),
            "repetido",
        ),
        (
            _reemplaza(ESPECIAL_VALIDO, "24/12/2026 - 25/12/2026", "24/12/2024 - 25/12/2024"),
            "vigencia",
        ),
        (_reemplaza(ESPECIAL_VALIDO, "resto: sin_servicio", "resto: a_demanda"), "desconocido"),
        (
            _reemplaza(ESPECIAL_VALIDO, "linea-a: horario", "linea-a: inventado"),
            "desconocido",
        ),
        (
            _reemplaza(ESPECIAL_VALIDO, "linea-a: horario", "linea-b: horario"),
            "desconocida",
        ),
        (
            _reemplaza(ESPECIAL_VALIDO, "linea: linea-a", "linea: linea-z"),
            "desconocida",
        ),
    ],
    ids=[
        "falta_nombre",
        "falta_fechas",
        "falta_resto",
        "falta_lineas",
        "campo_desconocido",
        "nombre_vacio",
        "nombre_largo",
        "fecha_mal_escrita",
        "rango_invertido",
        "dia_repetido",
        "fuera_de_vigencia",
        "resto_desconocido",
        "estado_desconocido",
        "linea_desconocida_en_lineas",
        "linea_desconocida_en_horarios",
    ],
)
def test_error_con_mensaje(tmp_path: Path, especial_yaml: str, mensaje_esperado: str) -> None:
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial_yaml})
    resultado = formato.validar(horarios_dir)
    assert any(mensaje_esperado in e for e in resultado.errores), resultado.errores


def test_id_de_fichero_invalido(tmp_path: Path) -> None:
    horarios_dir = _build(tmp_path, especiales={"Navidad_2026": ESPECIAL_VALIDO})
    resultado = formato.validar(horarios_dir)
    assert any("id de especial inválido" in e for e in resultado.errores)


def test_estado_horario_sin_tabla(tmp_path: Path) -> None:
    especial = _reemplaza(
        ESPECIAL_VALIDO,
        "horarios:\n  - linea: linea-a\n    tabla: |\n      AAA    BBB    CCC\n"
        "      07:00  07:10  07:20\n",
        "",
    )
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any("no define ninguna tabla" in e for e in resultado.errores)


def test_tabla_de_linea_sin_estado_horario_ni_refuerzo(tmp_path: Path) -> None:
    especial = _reemplaza(ESPECIAL_VALIDO, "linea-a: horario", "linea-a: sin_servicio")
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any("no 'horario' ni 'refuerzo'" in e for e in resultado.errores)


def test_dos_tablas_misma_linea_mismos_extremos(tmp_path: Path) -> None:
    especial = ESPECIAL_VALIDO + (
        "  - linea: linea-a\n    tabla: |\n      AAA    BBB    CCC\n      09:00  09:10  09:20\n"
    )
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any("deben distinguirse por sus extremos" in e for e in resultado.errores)


def test_solo_viernes_lectivo_prohibido_en_viaje(tmp_path: Path) -> None:
    especial = _reemplaza(
        ESPECIAL_VALIDO,
        "      07:00  07:10  07:20\n",
        "      07:00  07:10  07:20 | solo_viernes_lectivo\n",
    )
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any("no se admite en una tabla de especial" in e for e in resultado.errores)


def test_solo_viernes_lectivo_prohibido_en_parada(tmp_path: Path) -> None:
    especial = _reemplaza(
        ESPECIAL_VALIDO,
        "      07:00  07:10  07:20\n",
        "      07:00  07:10V 07:20\n",
    )
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any("no se admite en una tabla de especial" in e for e in resultado.errores)


def test_bus_prohibido_en_tabla_especial(tmp_path: Path) -> None:
    especial = _reemplaza(
        ESPECIAL_VALIDO,
        "      07:00  07:10  07:20\n",
        "      07:00  07:10  07:20 | bus:mismo-vehiculo\n",
    )
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any("'bus:' no se admite" in e for e in resultado.errores)


def test_a_demanda_sin_telefono(tmp_path: Path) -> None:
    especial = _reemplaza(
        ESPECIAL_VALIDO,
        "      07:00  07:10  07:20\n",
        "      07:00  07:10D 07:20\n",
    )
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any("no define 'telefono_demanda'" in e for e in resultado.errores)


def test_a_demanda_con_telefono_no_falla(tmp_path: Path) -> None:
    especial = _reemplaza(
        ESPECIAL_VALIDO,
        "      07:00  07:10  07:20\n",
        "      07:00  07:10D 07:20\n",
    )
    horarios_dir = _build(
        tmp_path, lineas={"linea-a": LINEA_CON_DEMANDA}, especiales={"navidad-2026": especial}
    )
    resultado = formato.validar(horarios_dir)
    assert resultado.errores == []


@pytest.mark.parametrize(
    ("tabla_rota", "mensaje_esperado"),
    [
        ("      AAA    ZZZ    CCC\n      07:00  07:10  07:20\n", "sin definir"),
        ("      AAA    BBB    CCC\n      07:00  06:50  07:20\n", "retroceden"),
        ("      AAA    BBB    CCC\n      07:00  -      -\n", "menos de 2"),
    ],
    ids=["parada_sin_definir", "horas_retroceden", "menos_de_dos_pasos"],
)
def test_mismos_errores_de_celda_que_una_linea(
    tmp_path: Path, tabla_rota: str, mensaje_esperado: str
) -> None:
    especial = _reemplaza(
        ESPECIAL_VALIDO,
        "      AAA    BBB    CCC\n      07:00  07:10  07:20\n",
        tabla_rota,
    )
    horarios_dir = _build(tmp_path, especiales={"navidad-2026": especial})
    resultado = formato.validar(horarios_dir)
    assert any(mensaje_esperado in e for e in resultado.errores), resultado.errores


def test_dos_especiales_afectan_a_la_misma_linea_y_fecha(tmp_path: Path) -> None:
    otro = """\
nombre: Feria local
fechas:
  - 24/12/2026
resto: habitual
lineas:
  linea-a: sin_servicio
"""
    horarios_dir = _build(
        tmp_path, especiales={"navidad-2026": ESPECIAL_VALIDO, "feria-local": otro}
    )
    resultado = formato.validar(horarios_dir)
    assert any("ya está afectada por el especial" in e for e in resultado.errores)


def test_dos_especiales_misma_fecha_sin_linea_comun_no_dan_error(tmp_path: Path) -> None:
    especial_a = """\
nombre: Especial A
fechas:
  - 24/12/2026 - 25/12/2026
resto: habitual
lineas:
  linea-a: sin_servicio
"""
    especial_b = """\
nombre: Especial B
fechas:
  - 24/12/2026 - 25/12/2026
resto: habitual
lineas:
  linea-b: sin_servicio
"""
    horarios_dir = _build(
        tmp_path,
        lineas={
            "linea-a": LINEA_BASE,
            "linea-b": LINEA_BASE.replace("Línea de prueba", "Otra línea"),
        },
        especiales={"especial-a": especial_a, "especial-b": especial_b},
    )
    resultado = formato.validar(horarios_dir)
    assert resultado.errores == []


# ── AC-03: interacción con sin_servicio_todas_las_lineas y avisos de uso ──────


def test_sustituye_sin_servicio_general(tmp_path: Path) -> None:
    horarios_dir = _build(
        tmp_path,
        especiales={"navidad-2026": ESPECIAL_VALIDO},
        calendario_texto=CALENDARIO_CON_SIN_SERVICIO,
    )
    resultado = formato.validar(horarios_dir)
    assert resultado.errores == []
    assert any("sustituye el sin servicio general del 25/12/2026" in a for a in resultado.avisos)
    assert any("sustituye el sin servicio general del 01/01/2027" in a for a in resultado.avisos)


def test_paradas_de_especial_no_dan_aviso_sin_usar(tmp_path: Path) -> None:
    especial = """\
nombre: Solo especial
fechas:
  - 24/12/2026
resto: habitual
lineas:
  linea-a: horario
horarios:
  - linea: linea-a
    tabla: |
      BBB    CCC
      07:00  07:20
"""
    linea_sin_bbb_ccc = """\
nombre: Línea de prueba
avisos: []
no_circula: []
temporadas:
  anual: todo el año
dias:
  anual:
    lunes-viernes: horario
    sabado: sin_servicio
    domingos-festivos: sin_servicio
horarios:
  - temporada: anual
    dias: lunes-viernes
    tabla: |
      AAA    BBB
      08:00  08:10
"""
    horarios_dir = _build(
        tmp_path, lineas={"linea-a": linea_sin_bbb_ccc}, especiales={"navidad-2026": especial}
    )
    resultado = formato.validar(horarios_dir)
    assert resultado.errores == []
    assert not any("Paradas definidas que ninguna línea usa" in a for a in resultado.avisos)
    assert not any("Localidades definidas que ninguna línea usa" in a for a in resultado.avisos)


# ── horario_normal ────────────────────────────────────────────────────────────

_NORMAL = "nombre: Día normal\nfechas: [12/10/2026]\n"


@pytest.mark.parametrize("lineas", ["{}", "{linea-a: habitual}"])
def test_especial_horario_normal_valido(tmp_path: Path, lineas: str) -> None:
    especial = f"{_NORMAL}resto: habitual\nlineas: {lineas}\nhorario_normal: true\n"
    resultado = formato.validar(_build(tmp_path, especiales={"normal": especial}))
    assert resultado.errores == []
    assert modelo_de(resultado).especiales["normal"].horario_normal is True


@pytest.mark.parametrize(
    ("resto_del_yaml", "mensaje"),
    [
        ("resto: habitual\nlineas: {}\nhorario_normal: linea-a\n", "true o false"),
        ("resto: sin_servicio\nlineas: {}\nhorario_normal: true\n", "exige"),
        ("resto: habitual\nlineas: {linea-a: sin_datos}\nhorario_normal: true\n", "exige"),
    ],
    ids=["no_booleano", "resto_sin_servicio", "linea_con_otro_estado"],
)
def test_especial_horario_normal_error_de_validacion(
    tmp_path: Path, resto_del_yaml: str, mensaje: str
) -> None:
    resultado = formato.validar(_build(tmp_path, especiales={"n": _NORMAL + resto_del_yaml}))
    assert any(mensaje in e for e in resultado.errores), resultado.errores


def test_especial_horario_normal_convive_con_otro_especial_el_mismo_dia(tmp_path: Path) -> None:
    """No es un conflicto: `horario_normal` manda sobre el otro (ADR-036)."""
    normal = f"{_NORMAL}resto: habitual\nlineas: {{}}\nhorario_normal: true\n"
    corte = (
        "nombre: Corte\nfechas: [12/10/2026]\nresto: habitual\nlineas: {linea-a: sin_servicio}\n"
    )
    resultado = formato.validar(_build(tmp_path, especiales={"normal": normal, "corte": corte}))
    assert resultado.errores == []
