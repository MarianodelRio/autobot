"""tests/tools/test_formatear.py — formatear.py es idempotente y no cambia datos."""

from __future__ import annotations

import shutil
from pathlib import Path

from packs.bus import formato
from tools.bus import formatear as bus_formatear
from tools.bus.formatear import formatear_texto

FIXTURES = Path(__file__).parent.parent / "packs" / "bus" / "fixtures"
# `horarios_real/` existió hasta 2026-11 con una copia de horarios reales de un
# cliente y se borró (ver fixtures/README.md): se usa en su lugar la red
# ficticia, que tiene tablas reales con celdas de espera, letras y `bus:`.
LINEAS_DIR = FIXTURES / "horarios_ficticios" / "lineas"


def _parse_lineas_dir(lineas_dir: Path) -> dict[str, list[tuple[str, ...]]]:
    """Extrae, por fichero, la lista de filas (tuplas de valores) de todas
    las tablas, para comparar el modelo de datos antes/después de formatear."""
    resultado = {}
    for path in sorted(lineas_dir.glob("*.yaml")):
        import yaml

        datos = yaml.safe_load(path.read_text(encoding="utf-8"))
        filas_totales = []
        for entrada in datos.get("horarios", []):
            _cabecera, filas = formato.parse_tabla(entrada["tabla"])
            for fila in filas:
                filas_totales.append(tuple(fila.valores))
        resultado[path.name] = filas_totales
    return resultado


def test_formatear_es_idempotente(tmp_path: Path) -> None:
    destino = tmp_path / "lineas"
    destino.mkdir()
    for path in LINEAS_DIR.glob("*.yaml"):
        (destino / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")

    primeras = {}
    for path in sorted(destino.glob("*.yaml")):
        original = path.read_text(encoding="utf-8")
        formateado_1 = formatear_texto(original)
        formateado_2 = formatear_texto(formateado_1)
        assert formateado_1 == formateado_2, f"{path.name}: no es idempotente"
        primeras[path.name] = formateado_1


def test_formatear_no_cambia_los_datos(tmp_path: Path) -> None:
    destino = tmp_path / "lineas"
    destino.mkdir()
    for path in LINEAS_DIR.glob("*.yaml"):
        (destino / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")

    antes = _parse_lineas_dir(destino)

    for path in destino.glob("*.yaml"):
        original = path.read_text(encoding="utf-8")
        path.write_text(formatear_texto(original), encoding="utf-8")

    despues = _parse_lineas_dir(destino)
    assert antes == despues


TABLA_CON_ESPERA_Y_BUS = """\
nombre: Prueba
horarios:
  - temporada: anual
    dias: lunes-viernes
    tabla: |
      COR VAC PNR PVN BLQ
      10:30 11:00 11:55>12:30P 12:50 13:20 | bus:cor-1030
      13:10 13:40 14:30 14:50 15:20 | bus:x P01
"""


def test_formatear_conserva_llegada_salida_y_bus_y_es_idempotente() -> None:
    uno = formatear_texto(TABLA_CON_ESPERA_Y_BUS)
    dos = formatear_texto(uno)
    assert uno == dos
    # la celda `llegada>salida` con su letra sobrevive intacta, y el `bus:`
    # sigue tras el `|`
    assert "11:55>12:30P" in uno
    assert "| bus:cor-1030" in uno
    assert "| bus:x P01" in uno

    # y los datos parseados no cambian
    def filas(texto: str) -> list[tuple[tuple[str, ...], ...]]:
        import yaml

        datos = yaml.safe_load(texto)
        _cab, fs = formato.parse_tabla(datos["horarios"][0]["tabla"])
        return [(tuple(f.valores), tuple(f.bus), tuple(f.pendientes)) for f in fs]

    assert filas(TABLA_CON_ESPERA_Y_BUS) == filas(uno)


ESPECIAL_DESALINEADO = """\
nombre: Navidad
fechas:
  - 24/12/2026 - 25/12/2026
resto: sin_servicio
lineas:
  pozoluengo-riomayor: horario
horarios:
  - linea: pozoluengo-riomayor
    tabla: |
      AAA BBB CCCCCC
      07:00 07:10 07:20
      08:00 08:10 08:20
"""


def test_formatear_realinea_tambien_las_tablas_de_especiales(tmp_path: Path) -> None:
    """`main` recorre `especiales/*.yaml` igual que `lineas/*.yaml` (AC-09):
    sus tablas `linea:`/`tabla:` se realinean con las mismas reglas."""
    repo_root = tmp_path / "repo"
    dataset = repo_root / "var" / "datos" / "negocio-ejemplo" / "timetable"
    shutil.copytree(LINEAS_DIR.parent, dataset)
    especiales_dir = dataset / "especiales"
    especiales_dir.mkdir()
    path = especiales_dir / "navidad.yaml"
    path.write_text(ESPECIAL_DESALINEADO, encoding="utf-8")

    assert bus_formatear.main(["negocio-ejemplo"], repo_root=repo_root) == 0

    realineado = path.read_text(encoding="utf-8")
    assert realineado != ESPECIAL_DESALINEADO
    assert formatear_texto(realineado) == realineado  # idempotente

    filas_horas = [
        linea for linea in realineado.splitlines() if linea.strip().startswith(("07:", "08:"))
    ]
    assert len(filas_horas) == 2
    assert len(filas_horas[0]) == len(filas_horas[1])  # columnas alineadas

    # los datos no cambian
    import yaml

    datos = yaml.safe_load(path.read_text(encoding="utf-8"))
    _cabecera, filas = formato.parse_tabla(datos["horarios"][0]["tabla"])
    assert [f.valores for f in filas] == [
        ["07:00", "07:10", "07:20"],
        ["08:00", "08:10", "08:20"],
    ]


def test_formatear_sin_especiales_no_toca_nada_mas(tmp_path: Path) -> None:
    """Un dataset sin `especiales/` se comporta igual que antes (C-04)."""
    repo_root = tmp_path / "repo"
    dataset = repo_root / "var" / "datos" / "negocio-ejemplo" / "timetable"
    shutil.copytree(LINEAS_DIR.parent, dataset)
    assert not (dataset / "especiales").exists()
    assert bus_formatear.main(["negocio-ejemplo"], repo_root=repo_root) == 0
    assert not (dataset / "especiales").exists()
