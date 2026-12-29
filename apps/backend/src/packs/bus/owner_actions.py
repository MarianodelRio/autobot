"""packs/bus/owner_actions.py — catálogo de acciones acotadas que el dueño de
un negocio `bus` puede pedir desde su bot, sin pasar por el operador
(ADR-035, ADR-036): activar el horario normal un día que es festivo, tiene un
horario especial o no tiene servicio. Anular el servicio de un pueblo un día
está escrita pero fuera del catálogo.

Funciones puras: devuelven el texto YAML de `especiales/<id>.yaml` a escribir,
con un id determinista a partir de lo contestado — nunca aleatorio: lo
necesita la idempotencia de un reintento del webhook (AC-08). No escriben
nada ni conocen `autobot/owner/`: quien las llame decide cuándo y dónde
aplicar el resultado.
"""

from __future__ import annotations

from datetime import date

import yaml

from core.dates import format_date_es, weekday_es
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
HORARIO_NORMAL_ID = "bus-horario-normal"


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
    """Paso `objetivo` de `ANULAR_POR_PUEBLO`: los pueblos servidos por una o más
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


def _motivos_no_normal(horarios: Horarios, fecha: date) -> list[str]:
    """Por qué `fecha` no lleva el horario normal en alguna línea, en palabras;
    vacío si es un día normal."""
    modelo = horarios.modelo
    calendario = modelo.calendario
    assert calendario is not None
    motivos: list[str] = []
    if (fecha.month, fecha.day) in calendario.sin_servicio_todas_las_lineas:
        motivos.append("Sin servicio en ninguna línea")
    if fecha in calendario.festivos:
        motivos.append(f"Festivo: {calendario.festivos[fecha]}")
    locales = {
        festivos[fecha] for festivos in horarios.festivos_por_linea.values() if fecha in festivos
    }
    motivos += [
        f"Festivo en {modelo.localidades[pueblo].nombre}: {nombre}"
        for nombre, pueblo in sorted(locales)
    ]
    especiales = {
        por_fecha[fecha][0].nombre
        for por_fecha in horarios.especiales_por_linea.values()
        if fecha in por_fecha
    }
    motivos += [f"Horario especial: {nombre}" for nombre in sorted(especiales)]
    return motivos


def _rechazar_dia(ctx: PackContext, fecha: date) -> str | None:
    """Paso `fecha`: un día que ya lleva el horario normal no se puede activar."""
    horarios = _horarios(ctx)
    dia = f"{format_date_es(fecha)} de {fecha.year}"
    if fecha in horarios.fechas_horario_normal:
        return f"El {dia} ya tiene activado el horario normal. Se deshace en «Mis cambios»."
    if not _motivos_no_normal(horarios, fecha):
        return f"El {dia} ya tiene horario normal: no hay nada que cambiar."
    return None


def _detalles_horario_normal(ctx: PackContext, answers: OwnerActionAnswers) -> list[str]:
    """Qué es hoy el día elegido y qué pasará con él (paso `confirmar`)."""
    if answers.date is None:
        return []
    return [
        *_motivos_no_normal(_horarios(ctx), answers.date),
        f"Todas las líneas pasarán a su horario normal de {weekday_es(answers.date)}",
    ]


def horario_normal(ctx: PackContext, fecha: date) -> OwnerActionWrite:
    """Activa en `fecha` el horario normal de ese día de la semana en todas las
    líneas, aunque sea festivo, tenga un especial o no haya servicio. El especial
    o el festivo no se toca: al revertir, vuelve."""
    motivo = _rechazar_dia(ctx, fecha)
    if motivo is not None:
        raise OwnerActionError(motivo)
    contenido = _yaml_especial(f"Horario normal {fecha:%d/%m/%Y}", fecha, horario_normal=True)
    return OwnerActionWrite(
        dataset=DATASET,
        path=f"especiales/dueno-horario-normal-{fecha:%Y%m%d}.yaml",
        content=contenido,
    )


def _apply_anular(ctx: PackContext, answers: OwnerActionAnswers) -> OwnerActionWrite:
    if answers.target is None or answers.date is None or answers.text is None:
        raise OwnerActionError("Faltan datos para anular el servicio de un pueblo")
    return anular_pueblo(ctx, answers.target, answers.date, answers.text)


def _apply_horario_normal(ctx: PackContext, answers: OwnerActionAnswers) -> OwnerActionWrite:
    if answers.date is None:
        raise OwnerActionError("Falta el día en el que activar el horario normal")
    return horario_normal(ctx, answers.date)


# Retirada del menú de momento: anula líneas enteras, no solo la parada del pueblo.
# Se conserva para rehacerla; no está en `CATALOGO`, así que el dueño no la ve.
ANULAR_POR_PUEBLO = OwnerAction(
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
)

CATALOGO: tuple[OwnerAction, ...] = (
    OwnerAction(
        id=HORARIO_NORMAL_ID,
        title="Activar horario normal",
        steps=(
            OwnerActionDateStep(
                label="¿Qué día quieres que tenga horario normal?",
                valid_range=_vigencia,
                reject=_rechazar_dia,
            ),
            OwnerActionConfirmStep(
                label="¿Activar el horario normal ese día?", details=_detalles_horario_normal
            ),
        ),
        apply=_apply_horario_normal,
    ),
)
