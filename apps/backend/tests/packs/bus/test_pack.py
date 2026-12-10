"""packs/bus/tests/test_pack.py — `BusConfig`, `load_data` y la declaración del pack
(el registro lo comprueba `tests/integration/test_bus_pack.py`, porque un pack no
importa `packs.registry`)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from core.testing import sample_tenant
from packs.bus import conversation
from packs.bus.config import BusConfig
from packs.bus.datos import Datos
from packs.bus.loader import HorariosInvalidos
from packs.bus.pack import DATASET_DIR, TIMETABLE_DATASET, dataset_summary, load_data, pack
from tests.packs.bus.demo import CONFIG, HORARIOS_FICTICIOS


def _config(**cambios: Any) -> dict[str, Any]:
    base = CONFIG.model_dump(mode="json")
    base.update(cambios)
    return base


def test_la_config_de_ejemplo_es_valida() -> None:
    assert BusConfig.model_validate(_config()) == CONFIG
    assert CONFIG.next_day_search_days == 45


@pytest.mark.parametrize(
    "cambios",
    [
        {"business_name": ""},
        {"contact_phone": ""},
        {"start_menu_towns": []},
        {"start_menu_towns": [f"Pueblo {i}" for i in range(10)]},
        {"start_menu_towns": ["Riomayor", "riomayor"]},
        {"start_menu_towns": ["Riomayor", " ¿? "]},
        {"links": {"web": "no es una url"}},
        {"links": {"facebook": "https://example.com"}},
        {"next_day_search_days": 0},
        {"office_hours": [{"days": ["lunes"], "ranges": ["8:00-15:00"]}]},
        {"office_hours": [{"days": ["lunes"], "ranges": ["15:00-08:00"]}]},
        {"office_hours": [{"days": ["lunes"], "ranges": ["08:00-15:00", "14:00-19:00"]}]},
        {"office_hours": [{"days": ["lunes", "lunes"], "ranges": ["08:00-15:00"]}]},
        {"office_hours": [{"days": ["festivo"], "ranges": ["08:00-15:00"]}]},
        {"office_hours": [{"days": [], "ranges": ["08:00-15:00"]}]},
        {"office_hours": [{"days": ["lunes"], "ranges": []}]},
        {
            "office_hours": [
                {"days": ["lunes"], "ranges": ["08:00-15:00"]},
                {"days": ["lunes", "martes"], "ranges": ["16:00-19:00"]},
            ]
        },
    ],
)
def test_config_invalida(cambios: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        BusConfig.model_validate(_config(**cambios))


def test_franjas_contiguas_y_sin_horario_de_oficina_son_validas() -> None:
    BusConfig.model_validate(
        _config(office_hours=[{"days": ["lunes"], "ranges": ["08:00-15:00", "15:00-19:00"]}])
    )
    BusConfig.model_validate(_config(office_hours=[], links={}))


def test_admite_hasta_nueve_pueblos_en_el_menu() -> None:
    pueblos = [f"Pueblo {i}" for i in range(9)]
    assert BusConfig.model_validate(_config(start_menu_towns=pueblos)).start_menu_towns == pueblos


def test_un_documento_con_schedule_disclaimer_sigue_siendo_valido() -> None:
    # Campo quitado en CHG-1: un documento guardado antes no debe degradar al negocio.
    config = BusConfig.model_validate(_config(schedule_disclaimer="Horarios orientativos."))
    assert config == CONFIG
    assert "schedule_disclaimer" not in config.model_dump()


def _tenant_dir(tmp_path: Path) -> Path:
    shutil.copytree(HORARIOS_FICTICIOS, tmp_path / DATASET_DIR)
    return tmp_path


def test_load_data_lee_el_dataset_del_tenant(tmp_path: Path) -> None:
    datos = load_data(sample_tenant(), CONFIG, _tenant_dir(tmp_path))
    assert isinstance(datos, Datos)
    assert datos.menu_origen[:2] == ("riomayor", "pozoluengo")
    assert datos.matcher.buscar("pozolengo").tipo == "confirmar"


def test_load_data_falla_con_un_pueblo_del_menu_desconocido(tmp_path: Path) -> None:
    config = BusConfig.model_validate(_config(start_menu_towns=["Riomayor", "Riomayorejo"]))
    with pytest.raises(RuntimeError, match="'Riomayorejo' no es una localidad"):
        load_data(sample_tenant(), config, _tenant_dir(tmp_path))


def test_load_data_falla_con_un_dataset_invalido(tmp_path: Path) -> None:
    tenant = _tenant_dir(tmp_path)
    (tenant / DATASET_DIR / "paradas.yaml").write_text("localidades: [\n", encoding="utf-8")
    with pytest.raises(HorariosInvalidos):
        load_data(sample_tenant(), CONFIG, tenant)


# Dos especiales con los ids en orden inverso al de sus nombres; `feria` lleva
# un viaje a Zarfe, una localidad sin ninguna línea normal.
ESPECIALES = {
    "a-feria.yaml": """\
nombre: Zoco de Riomayor
fechas:
  - 10/03/2027 - 11/03/2027
resto: habitual
lineas:
  pozoluengo-riomayor: refuerzo
horarios:
  - linea: pozoluengo-riomayor
    tabla: |
      POZ    RIO    ZAR
      12:00  12:45  13:00
""",
    "b-obras.yaml": """\
nombre: Abril sin Odalla
fechas:
  - 05/04/2027
resto: habitual
lineas:
  riomayor-odalla: sin_servicio
""",
}


def _con_especiales(tmp_path: Path) -> Path:
    tenant = _tenant_dir(tmp_path)
    especiales = tenant / DATASET_DIR / "especiales"
    especiales.mkdir()
    for nombre, contenido in ESPECIALES.items():
        (especiales / nombre).write_text(contenido, encoding="utf-8")
    return tenant


def test_dataset_summary_lista_los_especiales_por_nombre(tmp_path: Path) -> None:
    resumen = dataset_summary(TIMETABLE_DATASET, _con_especiales(tmp_path) / DATASET_DIR)
    assert resumen["especiales"] == ["Abril sin Odalla", "Zoco de Riomayor"]
    assert "Zarfe" in resumen["pueblos"]


def test_dataset_summary_sin_especiales_da_una_lista_vacia(tmp_path: Path) -> None:
    sin = dataset_summary(TIMETABLE_DATASET, _tenant_dir(tmp_path / "sin") / DATASET_DIR)
    con = dataset_summary(TIMETABLE_DATASET, _con_especiales(tmp_path / "con") / DATASET_DIR)
    assert sin["especiales"] == []
    assert sin["lineas"] == con["lineas"]
    assert con["viajes"] == sin["viajes"] + 3  # el viaje especial pasa por 3 localidades


def test_load_data_carga_especiales_y_acepta_un_pueblo_con_solo_viajes_especiales(
    tmp_path: Path,
) -> None:
    config = BusConfig.model_validate(_config(start_menu_towns=["Riomayor", "Zarfe"]))
    datos = load_data(sample_tenant(), config, _con_especiales(tmp_path))
    assert set(datos.horarios.modelo.especiales) == {"a-feria", "b-obras"}
    assert datos.menu_origen == ("riomayor", "zarfe")


def test_declaracion() -> None:
    assert pack.config_schema is BusConfig
    assert pack.handle_message is conversation.handle
    assert pack.state_version == 1
    assert pack.conversation_timeout_min == 30
    # Sin avisos proactivos ni periódicas, y sin calendario.
    assert pack.periodic == [] and pack.templates == [] and not pack.needs_calendar
