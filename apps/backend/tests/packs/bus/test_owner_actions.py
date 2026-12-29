"""apps/backend/tests/packs/bus/test_owner_actions.py — catálogo de acciones
acotadas del dueño: cada acción de `bus` devuelve un YAML de
`especiales/<id>.yaml` válido con el efecto esperado, y un pack que no declara
ninguna (`salon`) sigue sin ofrecer nada (AC-06). No usa bot ni base de datos: construye el
YAML y lo valida con `formato.validar`, como pide CHG-7.2."""

from __future__ import annotations

import logging
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.idem import IdemKeys
from core.limits import MAX_BUTTON_TITLE, MAX_ROW_TITLE, utf16_len
from core.pack import (
    OwnerActionAnswers,
    OwnerActionConfirmStep,
    OwnerActionDateStep,
    OwnerActionError,
    OwnerActionWrite,
    PackContext,
)
from core.testing.clock import FixedClock
from core.testing.harness import sample_tenant
from packs.bus import formato, loader, owner_actions
from packs.bus.config import BusConfig
from packs.bus.datos import Datos
from packs.bus.datos import cargar as cargar_datos
from packs.bus.pack import pack as bus_pack
from packs.salon.pack import pack as salon_pack

FIXTURES = Path(__file__).parent / "fixtures"
HORARIOS_MOTOR = FIXTURES / "horarios_motor"

# `linea-viernes` es la única línea de `horarios_motor` que pasa por
# `pueblo-a`; las demás (p. ej. `linea-agosto`, por `pueblo-n`/`pueblo-o`) no.
PUEBLO_A = "pueblo-a"
LINEA_VIERNES = "linea-viernes"
# Festivo general de `horarios_motor/calendario.yaml`, un viernes.
NAVIDAD_2026 = date(2026, 12, 25)
UN_MOTIVO = "Obras en la carretera"


@pytest.fixture
def datos() -> Datos:
    return cargar_datos(HORARIOS_MOTOR, ["Pueblo A", "Pueblo E"])


def contexto(data: Datos) -> PackContext:
    tenant = sample_tenant()
    return PackContext(
        tenant=tenant,
        config=BusConfig(
            business_name="Negocio de prueba",
            contact_phone="600000000",
            start_menu_towns=["Pueblo A", "Pueblo E"],
        ),
        data=data,
        contact=None,
        state={},
        clock=FixedClock(datetime(2026, 11, 1, 9, tzinfo=UTC), tenant.timezone),
        calendar=None,
        lock=lambda key: None,  # type: ignore[arg-type,return-value]
        idem=IdemKeys(None),
        log=logging.getLogger("packs.bus"),
    )


# ── pueblos_servidos (paso `objetivo`) ──────────────────────────────────────


def test_pueblos_servidos_incluye_los_pueblos_con_alguna_linea(datos: Datos) -> None:
    opciones = owner_actions.pueblos_servidos(contexto(datos))
    ids = [o.id for o in opciones]
    assert PUEBLO_A in ids
    # Orden alfabético por nombre (`Pueblo A`, `Pueblo B`, ...), como el resto
    # de listas del bot; no hay dos pueblos con el mismo nombre en la fixture.
    assert ids == sorted(ids)


def test_pueblos_servidos_titulos_caben_en_un_boton(datos: Datos) -> None:
    for opcion in owner_actions.pueblos_servidos(contexto(datos)):
        assert utf16_len(opcion.title) <= MAX_BUTTON_TITLE


# ── anular_pueblo (AC-01) ────────────────────────────────────────────────────


def test_anular_pueblo_genera_un_especial_valido_que_afecta_solo_sus_lineas(
    datos: Datos, tmp_path: Path
) -> None:
    ctx = contexto(datos)
    escritura = owner_actions.anular_pueblo(ctx, PUEBLO_A, NAVIDAD_2026, UN_MOTIVO)

    assert escritura.dataset == owner_actions.DATASET
    assert escritura.path == f"especiales/dueno-anular-{PUEBLO_A}-20261225.yaml"

    horarios_dir = tmp_path / "horarios"
    shutil.copytree(HORARIOS_MOTOR, horarios_dir)
    (horarios_dir / "especiales").mkdir()
    (horarios_dir / escritura.path).write_text(escritura.content, encoding="utf-8")

    resultado = formato.validar(horarios_dir)
    assert resultado.errores == []
    modelo = resultado.modelo
    assert modelo is not None

    especial_id = Path(escritura.path).stem
    especial = modelo.especiales[especial_id]
    assert especial.nombre == UN_MOTIVO
    assert especial.estado(LINEA_VIERNES) == "sin_servicio"
    # Ninguna otra línea del negocio se ve afectada.
    assert set(especial.lineas) == {LINEA_VIERNES}

    cargados = loader.cargar(horarios_dir)
    assert cargados.especiales_por_linea[LINEA_VIERNES][NAVIDAD_2026] == (
        cargados.modelo.especiales[especial_id],
        "sin_servicio",
    )
    assert "linea-agosto" not in cargados.especiales_por_linea


def test_anular_pueblo_sin_lineas_falla_con_motivo_legible(datos: Datos) -> None:
    with pytest.raises(OwnerActionError):
        owner_actions.anular_pueblo(contexto(datos), "pueblo-inexistente", NAVIDAD_2026, "x")


@pytest.mark.parametrize("motivo", ["", "   ", "x" * (owner_actions.MAX_MOTIVO + 1)])
def test_anular_pueblo_motivo_invalido_falla(datos: Datos, motivo: str) -> None:
    with pytest.raises(OwnerActionError):
        owner_actions.anular_pueblo(contexto(datos), PUEBLO_A, NAVIDAD_2026, motivo)


# ── horario_normal ───────────────────────────────────────────────────────────

ESPECIALES_MOTOR = FIXTURES / "horarios_especiales_motor"
DIA_DE_FERIA = date(2027, 3, 11)


def _aplicar(origen: Path, tmp_path: Path, escritura: OwnerActionWrite) -> Path:
    destino = tmp_path / "horarios"
    shutil.copytree(origen, destino)
    (destino / "especiales").mkdir(exist_ok=True)
    (destino / escritura.path).write_text(escritura.content, encoding="utf-8")
    return destino


def _con_festivo_local(tmp_path: Path) -> Datos:
    destino = tmp_path / "local"
    shutil.copytree(HORARIOS_MOTOR, destino)
    with (destino / "calendario.yaml").open("a", encoding="utf-8") as f:
        f.write("\nfestivos_locales:\n  pueblo-a:\n    12/03/2027: Patrona\n")
    return cargar_datos(destino, ["Pueblo A", "Pueblo E"])


def _paso_fecha() -> OwnerActionDateStep:
    (accion,) = bus_pack.owner_actions
    paso = accion.steps[0]
    assert isinstance(paso, OwnerActionDateStep)
    return paso


def _detalles(ctx: PackContext, fecha: date) -> list[str]:
    (accion,) = bus_pack.owner_actions
    paso = accion.steps[-1]
    assert isinstance(paso, OwnerActionConfirmStep) and paso.details is not None
    return paso.details(ctx, OwnerActionAnswers(date=fecha))


def test_horario_normal_escribe_un_especial_valido_para_todas_las_lineas(
    datos: Datos, tmp_path: Path
) -> None:
    escritura = owner_actions.horario_normal(contexto(datos), NAVIDAD_2026)
    assert escritura.path == "especiales/dueno-horario-normal-20261225.yaml"
    destino = _aplicar(HORARIOS_MOTOR, tmp_path, escritura)
    assert formato.validar(destino).errores == []
    assert loader.cargar(destino).fechas_horario_normal == frozenset({NAVIDAD_2026})


def test_horario_normal_se_puede_activar_sobre_un_especial(tmp_path: Path) -> None:
    ctx = contexto(cargar_datos(ESPECIALES_MOTOR, []))
    escritura = owner_actions.horario_normal(ctx, DIA_DE_FERIA)
    assert formato.validar(_aplicar(ESPECIALES_MOTOR, tmp_path, escritura)).errores == []


def test_dia_ya_normal_se_rechaza_y_lo_explica(datos: Datos) -> None:
    ctx, martes = contexto(datos), date(2026, 11, 10)
    rechazo = _paso_fecha().reject
    assert rechazo is not None
    motivo = rechazo(ctx, martes)
    assert motivo is not None and "ya tiene horario normal" in motivo
    assert "martes 10 de noviembre de 2026" in motivo
    with pytest.raises(OwnerActionError):
        owner_actions.horario_normal(ctx, martes)


def test_dia_ya_activado_se_rechaza_y_remite_a_mis_cambios(datos: Datos, tmp_path: Path) -> None:
    escritura = owner_actions.horario_normal(contexto(datos), NAVIDAD_2026)
    activado = cargar_datos(_aplicar(HORARIOS_MOTOR, tmp_path, escritura), ["Pueblo A"])
    rechazo = _paso_fecha().reject
    assert rechazo is not None
    assert "Mis cambios" in (rechazo(contexto(activado), NAVIDAD_2026) or "")


def test_la_confirmacion_dice_que_es_ese_dia(datos: Datos, tmp_path: Path) -> None:
    assert _detalles(contexto(datos), NAVIDAD_2026) == [
        "Festivo: Navidad",
        "Todas las líneas pasarán a su horario normal de viernes",
    ]
    local = contexto(_con_festivo_local(tmp_path))
    assert _detalles(local, date(2027, 3, 12))[0] == "Festivo en Pueblo A: Patrona"
    especiales = contexto(cargar_datos(ESPECIALES_MOTOR, []))
    assert _detalles(especiales, DIA_DE_FERIA)[:2] == [
        "Horario especial: Abastos de Eta",
        "Horario especial: Feria de Alfa",
    ]
    assert "Sin servicio en ninguna línea" in _detalles(especiales, NAVIDAD_2026)


# ── Determinismo del id (AC-08) ─────────────────────────────────────────────


def test_el_id_generado_es_determinista(datos: Datos) -> None:
    ctx = contexto(datos)
    primero = owner_actions.anular_pueblo(ctx, PUEBLO_A, NAVIDAD_2026, UN_MOTIVO)
    segundo = owner_actions.anular_pueblo(ctx, PUEBLO_A, NAVIDAD_2026, UN_MOTIVO)
    assert primero == segundo


# ── Catálogo del pack y su motor de `apply` ─────────────────────────────────


def test_el_catalogo_de_bus_solo_ofrece_horario_normal() -> None:
    """«Anular por pueblo» está retirada del menú de momento."""
    assert [a.id for a in bus_pack.owner_actions] == [owner_actions.HORARIO_NORMAL_ID]
    for accion in bus_pack.owner_actions:
        assert utf16_len(accion.title) <= MAX_ROW_TITLE


def test_apply_del_catalogo_llama_a_la_funcion_pura(datos: Datos) -> None:
    ctx = contexto(datos)
    anular = owner_actions.ANULAR_POR_PUEBLO
    escritura = anular.apply(
        ctx, OwnerActionAnswers(target=PUEBLO_A, date=NAVIDAD_2026, text=UN_MOTIVO)
    )
    assert escritura == owner_actions.anular_pueblo(ctx, PUEBLO_A, NAVIDAD_2026, UN_MOTIVO)


def test_apply_sin_contestar_todos_los_pasos_falla(datos: Datos) -> None:
    ctx = contexto(datos)
    anular = owner_actions.ANULAR_POR_PUEBLO
    with pytest.raises(OwnerActionError):
        anular.apply(ctx, OwnerActionAnswers(target=PUEBLO_A, date=NAVIDAD_2026, text=None))


# ── AC-06: un pack que no declara owner_actions sigue igual ────────────────


def test_un_pack_sin_owner_actions_no_ofrece_ninguna() -> None:
    assert salon_pack.owner_actions == ()
