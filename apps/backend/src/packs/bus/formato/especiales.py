"""Ficheros `especiales/<id>.yaml`: horario por periodo con fechas concretas
(con año) que sustituye, para las líneas que nombra, el horario normal.

Se llama desde `formato/dataset.py` después de validar líneas, calendario y
observaciones. Si el dataset no tiene `especiales/`, no hace nada."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from packs.bus.formato.calendario import parse_fecha, parse_rango_fechas
from packs.bus.formato.linea import _Contexto as _ContextoLinea
from packs.bus.formato.linea import (
    _validar_celdas,
    _validar_obs_de_viaje,
    _validar_pendientes_de_fila,
)
from packs.bus.formato.observaciones import obs_por_letra
from packs.bus.formato.tabla import parse_tabla
from packs.bus.formato.yaml_io import cargar_yaml, claves_desconocidas
from packs.bus.modelo import Calendario, Especial, Linea, Observacion, Parada, Tabla, Viaje

ESPECIAL_ID_RE = re.compile(r"^[a-z0-9-]+$")
MAX_NOMBRE_ESPECIAL = 40

ESTADOS_RESTO = {"habitual", "sin_servicio"}
ESTADOS_LINEA = {"horario", "refuerzo", "sin_servicio", "sin_datos", "habitual"}
ESTADOS_CON_TABLA = {"horario", "refuerzo"}

CAMPOS_ESPECIAL_OBLIGATORIOS = {"nombre", "fechas", "resto", "lineas"}
CAMPOS_ESPECIAL_PERMITIDOS = CAMPOS_ESPECIAL_OBLIGATORIOS | {"horarios", "no_festivo"}
CAMPOS_TABLA_ESPECIAL_OBLIGATORIOS = {"linea", "tabla"}


@dataclass
class _TablasEspecial:
    viajes: list[Viaje] = field(default_factory=list)
    tablas: list[Tabla] = field(default_factory=list)
    lineas_con_tabla: set[str] = field(default_factory=set)


def _validar_nombre(datos: dict[str, Any], path: Path, errores: list[str]) -> str | None:
    nombre = datos["nombre"]
    if not isinstance(nombre, str) or not nombre.strip():
        errores.append(f"{path}: 'nombre' debe ser un texto no vacío")
        return None
    if len(nombre) > MAX_NOMBRE_ESPECIAL:
        errores.append(
            f"{path}: 'nombre' ('{nombre}') tiene {len(nombre)} caracteres "
            f"(máximo {MAX_NOMBRE_ESPECIAL})"
        )
        return None
    return nombre


def _validar_fechas(
    datos: dict[str, Any],
    path: Path,
    calendario: Calendario | None,
    errores: list[str],
) -> frozenset[date]:
    fechas_raw = datos["fechas"]
    fechas: set[date] = set()
    if not isinstance(fechas_raw, list) or not fechas_raw:
        errores.append(f"{path}: 'fechas' debe ser una lista no vacía")
        return frozenset()
    for entrada in fechas_raw:
        txt = str(entrada)
        rango = parse_rango_fechas(txt)
        if rango is None:
            fecha_unica = parse_fecha(txt)
            if fecha_unica is None:
                errores.append(
                    f"{path}: fecha inválida '{txt}' (se esperaba 'DD/MM/AAAA' "
                    "o 'DD/MM/AAAA - DD/MM/AAAA')"
                )
                continue
            rango = (fecha_unica, fecha_unica)
        inicio, fin = rango
        if fin < inicio:
            errores.append(f"{path}: rango de fechas invertido '{txt}'")
            continue
        dia = inicio
        nuevas: list[date] = []
        while dia <= fin:
            nuevas.append(dia)
            dia += timedelta(days=1)
        for f in nuevas:
            if f in fechas:
                errores.append(f"{path}: día repetido en 'fechas' ({f.strftime('%d/%m/%Y')})")
                continue
            if calendario is not None and (
                f < calendario.vigencia_inicio or f > calendario.vigencia_fin
            ):
                errores.append(
                    f"{path}: fecha ({f.strftime('%d/%m/%Y')}) fuera de la vigencia del calendario"
                )
                continue
            fechas.add(f)
    return frozenset(fechas)


def _validar_resto(datos: dict[str, Any], path: Path, errores: list[str]) -> str | None:
    resto = datos["resto"]
    if resto not in ESTADOS_RESTO:
        errores.append(
            f"{path}: 'resto' con valor desconocido '{resto}' (se esperaba {sorted(ESTADOS_RESTO)})"
        )
        return None
    return str(resto)


def _validar_lineas(
    datos: dict[str, Any],
    path: Path,
    ids_lineas: set[str],
    errores: list[str],
) -> tuple[dict[str, str], set[str]]:
    """Estado declarado de cada línea nombrada, y el conjunto de líneas
    conocidas cuyo estado es inválido: se excluyen de `estados` (no caen a
    `resto` en silencio) para no arrastrar errores secundarios engañosos."""
    lineas_raw = datos["lineas"]
    estados: dict[str, str] = {}
    invalidas: set[str] = set()
    if not isinstance(lineas_raw, dict):
        errores.append(f"{path}: 'lineas' debe ser un mapa línea -> estado")
        return estados, invalidas
    for lid, estado in lineas_raw.items():
        lid = str(lid)
        if lid not in ids_lineas:
            errores.append(f"{path}: 'lineas' referencia una línea desconocida '{lid}'")
            continue
        if estado not in ESTADOS_LINEA:
            errores.append(
                f"{path}: 'lineas.{lid}' con estado desconocido '{estado}' "
                f"(se esperaba {sorted(ESTADOS_LINEA)})"
            )
            invalidas.add(lid)
            continue
        estados[lid] = estado
    return estados, invalidas


def _validar_no_festivo(
    datos: dict[str, Any],
    path: Path,
    ids_lineas: set[str],
    estados_linea: dict[str, str],
    invalidas: set[str],
    resto: str,
    errores: list[str],
) -> frozenset[str]:
    """Líneas que en las fechas del especial usan la clase del día de la semana
    real aunque sea festivo. Solo válido cuando el estado efectivo de la línea
    en este especial es `habitual`."""
    if "no_festivo" not in datos or datos["no_festivo"] is None:
        return frozenset()
    raw = datos["no_festivo"]
    if not isinstance(raw, list):
        errores.append(f"{path}: 'no_festivo' debe ser una lista de líneas")
        return frozenset()
    resultado: set[str] = set()
    for entrada in raw:
        if not isinstance(entrada, str):
            errores.append(f"{path}: 'no_festivo' contiene un id de línea inválido '{entrada}'")
            continue
        if entrada not in ids_lineas:
            errores.append(f"{path}: 'no_festivo' referencia una línea desconocida '{entrada}'")
            continue
        if entrada in resultado:
            errores.append(f"{path}: 'no_festivo' repite la línea '{entrada}'")
            continue
        if entrada in invalidas:
            continue  # ya tiene su error en 'lineas'; no arrastrar uno secundario
        estado_efectivo = estados_linea.get(entrada, resto)
        if estado_efectivo != "habitual":
            errores.append(
                f"{path}: 'no_festivo' incluye la línea '{entrada}' cuyo estado efectivo "
                f"es '{estado_efectivo}', no 'habitual'"
            )
            continue
        resultado.add(entrada)
    return frozenset(resultado)


def _etiqueta_tabla(path: Path, lid: str, indice: int, total: int) -> str:
    if total > 1:
        return f"{path} [línea={lid}, tabla {indice} de {total}]"
    return f"{path} [línea={lid}]"


def _validar_tabla_especial(
    entrada: dict[str, Any],
    etiqueta: str,
    path: Path,
    lid: str,
    eid: str,
    paradas: dict[str, Parada],
    observaciones: dict[str, Observacion],
    por_letra: dict[str, Observacion],
    linea: Linea | None,
    resultado: _TablasEspecial,
    errores: list[str],
    avisos: list[str],
) -> None:
    cabecera, filas = parse_tabla(entrada["tabla"])
    if cabecera is None:
        errores.append(f"{etiqueta}: tabla vacía")
        return
    if len(cabecera) < 2:
        errores.append(f"{etiqueta}: la cabecera debe tener al menos 2 paradas")
    if len(cabecera) != len(set(cabecera)):
        errores.append(f"{etiqueta}: paradas repetidas en la cabecera {cabecera}")
    for codigo in cabecera:
        if codigo not in paradas:
            errores.append(f"{etiqueta}: código de parada sin definir '{codigo}'")

    tabla_actual = Tabla(
        linea=lid,
        temporada="",
        dias="",
        paradas=tuple(cabecera),
        especial=eid,
    )
    resultado.tablas.append(tabla_actual)
    resultado.lineas_con_tabla.add(lid)

    ctx = _ContextoLinea(lid, path, paradas, observaciones, errores, avisos, None)
    for fila in filas:
        pre = f"{etiqueta}, fila {fila.numero}"
        if len(fila.valores) != len(cabecera):
            errores.append(
                f"{pre}: {len(fila.valores)} valores, se esperaban {len(cabecera)} (uno por parada)"
            )
            continue
        pasos, _fila_valida, a_demanda = _validar_celdas(cabecera, fila, pre, ctx, por_letra)
        if a_demanda and (linea is None or not linea.telefono_demanda):
            errores.append(
                f"{pre}: se usa 'a_demanda' pero la línea '{lid}' no define 'telefono_demanda'"
            )
        obs_viaje_ids = _validar_obs_de_viaje(fila, pre, ctx)
        pendientes_fila = _validar_pendientes_de_fila(fila, pre, ctx)
        if fila.bus:
            errores.append(f"{pre}: 'bus:' no se admite en una tabla de especial")
        if "solo_viernes_lectivo" in obs_viaje_ids or any(
            "solo_viernes_lectivo" in p.observaciones for p in pasos
        ):
            errores.append(f"{pre}: 'solo_viernes_lectivo' no se admite en una tabla de especial")

        resultado.viajes.append(
            Viaje(
                linea=lid,
                temporada="",
                dias="",
                tabla=tabla_actual,
                observaciones=tuple(obs_viaje_ids),
                pendientes=tuple(pendientes_fila),
                pasos=tuple(pasos),
                especial=eid,
            )
        )


def _validar_tablas_distinguibles(tablas: list[Tabla], path: Path, errores: list[str]) -> None:
    firmas: dict[tuple[str, str, str], list[Tabla]] = {}
    for t in tablas:
        if len(t.paradas) < 2:
            continue
        firmas.setdefault((t.linea, t.paradas[0], t.paradas[-1]), []).append(t)
    for (lid, primera, ultima), lista in firmas.items():
        if len(lista) > 1:
            errores.append(
                f"{path}: {len(lista)} tablas de la línea '{lid}', de '{primera}' "
                f"a '{ultima}' (deben distinguirse por sus extremos)"
            )


def _validar_horarios(
    datos: dict[str, Any],
    path: Path,
    eid: str,
    estados_linea: dict[str, str],
    invalidas: set[str],
    resto: str | None,
    lineas: dict[str, Linea],
    ids_lineas: set[str],
    paradas: dict[str, Parada],
    observaciones: dict[str, Observacion],
    errores: list[str],
    avisos: list[str],
) -> _TablasEspecial:
    resultado = _TablasEspecial()
    horarios_raw = datos.get("horarios", []) or []
    if not isinstance(horarios_raw, list):
        errores.append(f"{path}: 'horarios' debe ser una lista de tablas")
        horarios_raw = []

    por_letra = obs_por_letra(observaciones)
    conteo: dict[str, int] = {}
    for entrada in horarios_raw:
        if isinstance(entrada, dict):
            lid = entrada.get("linea")
            if isinstance(lid, str):
                conteo[lid] = conteo.get(lid, 0) + 1
    visto: dict[str, int] = {}

    for entrada in horarios_raw:
        if not isinstance(entrada, dict):
            errores.append(f"{path}: entrada de 'horarios' inválida (se esperaba un mapa)")
            continue
        claves_desconocidas(
            entrada, CAMPOS_TABLA_ESPECIAL_OBLIGATORIOS, "tabla de especial", path, errores
        )
        ausentes = CAMPOS_TABLA_ESPECIAL_OBLIGATORIOS - set(entrada.keys())
        if ausentes:
            errores.append(
                f"{path}: entrada de 'horarios' sin campo(s) obligatorio(s): {sorted(ausentes)}"
            )
            continue
        lid = str(entrada["linea"])
        if lid not in ids_lineas:
            errores.append(f"{path}: 'horarios' referencia una línea desconocida '{lid}'")
            continue
        if lid in invalidas:
            continue  # ya tiene su error en 'lineas'; no arrastrar uno secundario
        estado_efectivo = estados_linea.get(lid, resto)
        if estado_efectivo not in ESTADOS_CON_TABLA:
            errores.append(
                f"{path}: 'horarios' tiene una tabla de la línea '{lid}' cuyo estado "
                f"efectivo es '{estado_efectivo}', no 'horario' ni 'refuerzo'"
            )
            continue
        visto[lid] = visto.get(lid, 0) + 1
        etiqueta = _etiqueta_tabla(path, lid, visto[lid], conteo.get(lid, 1))
        _validar_tabla_especial(
            entrada,
            etiqueta,
            path,
            lid,
            eid,
            paradas,
            observaciones,
            por_letra,
            lineas.get(lid),
            resultado,
            errores,
            avisos,
        )

    _validar_tablas_distinguibles(resultado.tablas, path, errores)

    for lid, estado in estados_linea.items():
        if estado in ESTADOS_CON_TABLA and lid not in resultado.lineas_con_tabla:
            errores.append(
                f"{path}: la línea '{lid}' tiene estado '{estado}' pero no define "
                "ninguna tabla en 'horarios'"
            )
    return resultado


def _validar_especial(
    eid: str,
    datos: dict[str, Any],
    path: Path,
    lineas: dict[str, Linea],
    ids_lineas: set[str],
    paradas: dict[str, Parada],
    observaciones: dict[str, Observacion],
    calendario: Calendario | None,
    errores: list[str],
    avisos: list[str],
) -> tuple[Especial | None, set[str]]:
    claves_desconocidas(datos, CAMPOS_ESPECIAL_PERMITIDOS, f"especial '{eid}'", path, errores)
    ausentes = CAMPOS_ESPECIAL_OBLIGATORIOS - set(datos.keys())
    if ausentes:
        errores.append(f"{path}: falta(n) campo(s) obligatorio(s): {sorted(ausentes)}")
        return None, set()

    nombre = _validar_nombre(datos, path, errores)
    fechas = _validar_fechas(datos, path, calendario, errores)
    resto = _validar_resto(datos, path, errores)
    estados_linea, invalidas = _validar_lineas(datos, path, ids_lineas, errores)

    if nombre is None or resto is None:
        return None, invalidas

    if calendario is not None:
        for f in sorted(fechas):
            if (f.month, f.day) in calendario.sin_servicio_todas_las_lineas:
                avisos.append(
                    f"{path}: sustituye el sin servicio general del {f.strftime('%d/%m/%Y')}"
                )

    tablas_resultado = _validar_horarios(
        datos,
        path,
        eid,
        estados_linea,
        invalidas,
        resto,
        lineas,
        ids_lineas,
        paradas,
        observaciones,
        errores,
        avisos,
    )

    no_festivo = _validar_no_festivo(
        datos,
        path,
        ids_lineas,
        estados_linea,
        invalidas,
        resto,
        errores,
    )

    especial = Especial(
        id=eid,
        nombre=nombre,
        fechas=fechas,
        resto=resto,
        lineas=estados_linea,
        tablas=tuple(tablas_resultado.tablas),
        viajes=tuple(tablas_resultado.viajes),
        no_festivo=no_festivo,
    )
    return especial, invalidas


def validar_especiales(
    directorio: Path,
    lineas: dict[str, Linea],
    ids_lineas: set[str],
    paradas: dict[str, Parada],
    observaciones: dict[str, Observacion],
    calendario: Calendario | None,
    errores: list[str],
    avisos: list[str],
) -> dict[str, Especial]:
    """Valida `especiales/*.yaml`; vacío si el directorio no existe."""
    especiales_dir = directorio / "especiales"
    especiales: dict[str, Especial] = {}
    if not especiales_dir.is_dir():
        return especiales

    ocupacion: dict[tuple[str, date], str] = {}
    for path in sorted(especiales_dir.glob("*.yaml")):
        eid = path.stem
        if not ESPECIAL_ID_RE.match(eid):
            errores.append(
                f"{path}: id de especial inválido '{eid}' (solo minúsculas, dígitos y guiones)"
            )
        datos = cargar_yaml(path, errores)
        if datos is None:
            continue
        especial, invalidas = _validar_especial(
            eid,
            datos,
            path,
            lineas,
            ids_lineas,
            paradas,
            observaciones,
            calendario,
            errores,
            avisos,
        )
        if especial is None:
            continue
        for fecha in especial.fechas:
            for lid in ids_lineas - invalidas:
                if not especial.afecta(lid):
                    continue
                clave = (lid, fecha)
                previo = ocupacion.get(clave)
                if previo is not None and previo != eid:
                    errores.append(
                        f"{path}: la línea '{lid}' en {fecha.strftime('%d/%m/%Y')} ya "
                        f"está afectada por el especial '{previo}'"
                    )
                    continue
                ocupacion[clave] = eid
        especiales[eid] = especial
    return especiales
