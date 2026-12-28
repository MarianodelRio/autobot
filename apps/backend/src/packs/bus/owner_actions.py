"""packs/bus/owner_actions.py — catálogo de acciones acotadas que el dueño de
un negocio `bus` puede pedir desde su bot, sin pasar por el operador
(ADR-035, CHG-7): anular el servicio de un pueblo un día con un motivo, y
tratar un día festivo general como día normal para un pueblo.

Funciones puras: resuelven pueblo -> líneas con `Horarios.lineas_pueblos` y
devuelven el texto YAML de `especiales/<id>.yaml` a escribir, con un id
determinista a partir de (acción, pueblo, fecha) — nunca aleatorio: lo
necesita la idempotencia de un reintento del webhook (AC-08). No escriben
nada ni conocen `autobot/owner/`: quien las llame decide cuándo y dónde
aplicar el resultado.
"""

from __future__ import annotations

from datetime import date

import yaml

from core.limits import MAX_BUTTON_TITLE, cut_utf16
from core.pack import (
    OwnerAction,
    OwnerActionAnswers,
    OwnerActionConfirmStep,
    OwnerActionDateStep,
    OwnerActionError,
    OwnerActionOption,
    OwnerActionTargetStep,
    OwnerActionTextStep,
    OwnerActionWrite,
    PackContext,
)
from packs.bus.datos import Datos
from packs.bus.formato.especiales import MAX_NOMBRE_ESPECIAL
from packs.bus.loader import Horarios
from packs.bus.modelo import Calendario

# Mismo valor que `TIMETABLE_DATASET` de `packs/bus/pack.py`; no se importa de
# allí para no crear un import circular (`pack.py` importa este módulo).
DATASET = "timetable"
MAX_MOTIVO = MAX_NOMBRE_ESPECIAL

ANULAR_ID = "bus-anular-pueblo"
FESTIVO_NORMAL_ID = "bus-festivo-normal-pueblo"


def _horarios(ctx: PackContext) -> Horarios:
    assert isinstance(ctx.data, Datos), "owner_actions de bus necesita Datos (load_data de bus)"
    return ctx.data.horarios


def _lineas_de_pueblo(horarios: Horarios, pueblo_id: str) -> tuple[str, ...]:
    """Ids de línea, en orden, que pasan por `pueblo_id`: único sitio que
    invierte `Horarios.lineas_pueblos` (línea -> pueblos) a pueblo -> líneas."""
    return tuple(
        sorted(lid for lid, pueblos in horarios.lineas_pueblos.items() if pueblo_id in pueblos)
    )


def pueblos_servidos(ctx: PackContext) -> list[OwnerActionOption]:
    """Paso `objetivo` de las dos acciones: los pueblos servidos por una o más
    líneas (AC-01), con el título ya acotado al límite común más estricto
    (botón, `core.limits.MAX_BUTTON_TITLE`) para que valga tanto en una lista
    como en botones."""
    horarios = _horarios(ctx)
    localidades = horarios.modelo.localidades
    ids = {pid for pueblos in horarios.lineas_pueblos.values() for pid in pueblos}
    ordenados = sorted(ids, key=lambda pid: (localidades[pid].nombre, pid))
    return [
        OwnerActionOption(id=pid, title=cut_utf16(localidades[pid].nombre, MAX_BUTTON_TITLE))
        for pid in ordenados
    ]


def _especial_id(accion: str, pueblo_id: str, fecha: date) -> str:
    return f"dueno-{accion}-{pueblo_id}-{fecha:%Y%m%d}"


def _yaml_especial(nombre: str, fecha: date, **campos: object) -> str:
    datos: dict[str, object] = {
        "nombre": nombre,
        "fechas": [fecha.strftime("%d/%m/%Y")],
        "resto": "habitual",
        "lineas": {},
        **campos,
    }
    return yaml.safe_dump(datos, allow_unicode=True, sort_keys=False)


def _requerir_lineas(horarios: Horarios, pueblo_id: str) -> tuple[str, ...]:
    lineas = _lineas_de_pueblo(horarios, pueblo_id)
    if not lineas:
        raise OwnerActionError(f"Ese pueblo no tiene ninguna línea: '{pueblo_id}'")
    return lineas


def _vigencia(ctx: PackContext) -> tuple[date, date] | None:
    """Rango de vigencia del calendario del negocio (paso `fecha`, F2)."""
    calendario: Calendario | None = _horarios(ctx).modelo.calendario
    if calendario is None:
        return None
    return calendario.vigencia_inicio, calendario.vigencia_fin


def _lineas_afectadas_anular(ctx: PackContext, answers: OwnerActionAnswers) -> list[str]:
    """Líneas que quedarían `sin_servicio` al anular el pueblo elegido
    (confirmación de `ANULAR_ID`, F8)."""
    if answers.target is None:
        return []
    horarios = _horarios(ctx)
    lineas = _lineas_de_pueblo(horarios, answers.target)
    return [horarios.modelo.lineas[lid].titulo for lid in lineas]


def anular_pueblo(ctx: PackContext, pueblo_id: str, fecha: date, motivo: str) -> OwnerActionWrite:
    """Anula el servicio de `pueblo_id` en `fecha`: las líneas que pasan por
    él quedan `sin_servicio`, con `motivo` como nombre del especial (AC-01).
    Las líneas que no pasan por el pueblo no se tocan."""
    horarios = _horarios(ctx)
    lineas = _requerir_lineas(horarios, pueblo_id)
    motivo = motivo.strip()
    if not motivo or len(motivo) > MAX_MOTIVO:
        raise OwnerActionError(
            f"El motivo debe tener entre 1 y {MAX_MOTIVO} caracteres, no {len(motivo)}"
        )
    especial_id = _especial_id("anular", pueblo_id, fecha)
    contenido = _yaml_especial(motivo, fecha, lineas={lid: "sin_servicio" for lid in lineas})
    return OwnerActionWrite(
        dataset=DATASET, path=f"especiales/{especial_id}.yaml", content=contenido
    )


def festivo_normal_pueblo(ctx: PackContext, pueblo_id: str, fecha: date) -> OwnerActionWrite:
    """Trata `fecha` como día normal (no festivo) para las líneas que pasan
    por `pueblo_id` (AC-02): usan la clase del día de la semana real; las
    líneas que no pasan por el pueblo siguen tratando la fecha como festiva."""
    horarios = _horarios(ctx)
    lineas = _requerir_lineas(horarios, pueblo_id)
    nombre_pueblo = horarios.modelo.localidades[pueblo_id].nombre
    nombre = cut_utf16(f"Día normal en {nombre_pueblo}", MAX_NOMBRE_ESPECIAL)
    especial_id = _especial_id("no-festivo", pueblo_id, fecha)
    contenido = _yaml_especial(nombre, fecha, no_festivo=list(lineas))
    return OwnerActionWrite(
        dataset=DATASET, path=f"especiales/{especial_id}.yaml", content=contenido
    )


def _apply_anular(ctx: PackContext, answers: OwnerActionAnswers) -> OwnerActionWrite:
    if answers.target is None or answers.date is None or answers.text is None:
        raise OwnerActionError("Faltan datos para anular el servicio de un pueblo")
    return anular_pueblo(ctx, answers.target, answers.date, answers.text)


def _apply_festivo_normal(ctx: PackContext, answers: OwnerActionAnswers) -> OwnerActionWrite:
    if answers.target is None or answers.date is None:
        raise OwnerActionError("Faltan datos para tratar un festivo como día normal")
    return festivo_normal_pueblo(ctx, answers.target, answers.date)


CATALOGO: tuple[OwnerAction, ...] = (
    OwnerAction(
        id=ANULAR_ID,
        title="Anular por pueblo",
        steps=(
            OwnerActionTargetStep(label="¿Qué pueblo?", options=pueblos_servidos),
            OwnerActionDateStep(label="¿Qué día?", valid_range=_vigencia),
            OwnerActionTextStep(label="¿Por qué motivo?", max_length=MAX_MOTIVO),
            OwnerActionConfirmStep(
                label="¿Confirmas que anulas el servicio?", details=_lineas_afectadas_anular
            ),
        ),
        apply=_apply_anular,
    ),
    OwnerAction(
        id=FESTIVO_NORMAL_ID,
        title="Festivo → día normal",
        steps=(
            OwnerActionTargetStep(label="¿Qué pueblo?", options=pueblos_servidos),
            OwnerActionDateStep(label="¿Qué día festivo?", valid_range=_vigencia),
            OwnerActionConfirmStep(label="¿Confirmas que ese día es normal?"),
        ),
        apply=_apply_festivo_normal,
    ),
)
