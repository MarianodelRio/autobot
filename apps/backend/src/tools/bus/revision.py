"""Render a bus timetable review against a local published snapshot, without git."""

from __future__ import annotations

import argparse
import html
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from packs.bus.formato import DIAS_INDIVIDUALES, texto_observacion, validar
from packs.bus.interactive import descripcion_linea
from packs.bus.loader import (
    calcular_festivos_por_linea,
    calcular_lineas_pueblos,
)
from packs.bus.messages import msg_no_vendible
from packs.bus.modelo import (
    Especial,
    Linea,
    Localidad,
    Modelo,
    Parada,
    Paso,
    Resultado,
    Tabla,
    Viaje,
)
from tools._paths import REPO_ROOT
from tools.bus import diff
from tools.bus.tenant import TenantDesconocido, dataset_dir, published_dir

# Zona horaria de la fecha impresa en la revisión. Esta herramienta solo ve la
# carpeta del dataset (`var/datos/<nombre>/`), no el documento del negocio donde
# está la zona del tenant, así que queda fija; todos los negocios actuales están
# en la península.
ZONA_HORARIA = "Europe/Madrid"


def resolver_anterior(
    base: Path | None, repo_root: Path, slug: str
) -> tuple[str | None, Modelo | None]:
    """Load an explicit base or the last downloaded/published local snapshot."""
    directory = published_dir(slug, repo_root) if base is None else repo_root / base
    if not directory.is_dir():
        if base is None:
            return None, None
        raise RuntimeError(f"no existe el directorio base: {directory}")
    result = validar(directory)
    if result.errores:
        messages = "\n".join(f"  - {error}" for error in result.errores)
        raise RuntimeError(f"la versión base no valida, no se puede calcular el diff:\n{messages}")
    label = "copia publicada" if base is None else directory.name
    return label, result.modelo


def _contar_viajes(modelo: Modelo) -> int:
    return sum(len(linea.viajes) for linea in modelo.lineas.values())


def _obs_de_viaje(viajes: list[Viaje]) -> set[str]:
    """Ids de las observaciones de ámbito viaje usadas en `viajes`."""
    return {oid for viaje in viajes for oid in viaje.observaciones}


def _obs_de_pasos(viajes: list[Viaje]) -> set[str]:
    """Ids de las observaciones de ámbito parada (las de letra) usadas en `viajes`."""
    return {oid for viaje in viajes for paso in viaje.pasos for oid in paso.observaciones}


# Por encima de este número de paradas, la tabla se pinta trasponiendo filas
# y columnas (paradas en filas) para que no se salga de la página impresa
# (caso real: una línea con 20 paradas).
_MAX_COLUMNAS_TABLA_NORMAL = 12
# Trasponiendo, cada bloque de viajes (ahora columnas) no puede tener más de
# esto, o se sigue saliendo de la página: se reparte en varios bloques.
_MAX_VIAJES_POR_BLOQUE = 8
# Tablas con tantas filas o menos no se parten entre páginas (clase `corta`).
_MAX_FILAS_TABLA_CORTA = 15


def _notas_numeradas(modelo: Modelo, viajes: list[Viaje]) -> dict[str, int]:
    """oid -> n de las observaciones de viaje sin letra, en orden de aparición.
    Los números existen solo en la vista (no hay letras nuevas en el YAML)."""
    notas: dict[str, int] = {}
    for viaje in viajes:
        for oid in viaje.observaciones:
            obs = modelo.observaciones.get(oid)
            if obs is not None and not obs.letra and oid not in notas:
                notas[oid] = len(notas) + 1
    return notas


def _celda_notas(viaje: Viaje, notas: dict[str, int]) -> str:
    marcas = " ".join(f"[{notas[oid]}]" for oid in viaje.observaciones if oid in notas)
    return f"<td>{marcas}</td>"


def _leyenda_tabla(
    modelo: Modelo, linea: Linea, viajes: list[Viaje], notas: dict[str, int] | None = None
) -> str:
    notas = notas or {}
    leyenda_items = []
    for oid in sorted(_obs_de_viaje(viajes) | _obs_de_pasos(viajes)):
        obs = modelo.observaciones.get(oid)
        if obs is None:
            continue
        if oid in notas:  # noqa: SIM108 (un ternario anidado se lee peor)
            etiqueta = f"[{notas[oid]}] "
        else:
            etiqueta = f"({obs.letra}) " if obs.letra else ""
        texto = f"{html.escape(etiqueta)}{html.escape(texto_observacion(obs, linea))}"
        leyenda_items.append(f"<li>{texto}</li>")
    if not leyenda_items:
        return ""
    return f"<ul class='leyenda'>{''.join(leyenda_items)}</ul>"


def _celda_paso(modelo: Modelo, paso: Paso | None) -> str:
    if paso is None:
        return "<td>—</td>"
    letras = "".join(
        modelo.observaciones[oid].letra or ""
        for oid in paso.observaciones
        if oid in modelo.observaciones
    )
    if paso.llegada != paso.salida:
        hora = f"llega {paso.llegada} · sale {paso.salida}"
    else:
        hora = paso.salida
    return f"<td>{html.escape(hora)}{html.escape(letras)}</td>"


def _render_tabla_normal(
    modelo: Modelo,
    codigos: list[str],
    viajes: list[Viaje],
    notas: dict[str, int] | None = None,
) -> str:
    notas = notas or {}
    filas_html = []
    cabecera = "".join(f"<th>{html.escape(_nombre_parada(modelo, c))}</th>" for c in codigos)
    for viaje in viajes:
        horas_por_parada = {p.parada: p for p in viaje.pasos}
        celdas = [_celda_paso(modelo, horas_por_parada.get(codigo)) for codigo in codigos]
        pendiente_badge = "".join(
            f'<span class="pendiente">{html.escape(p)}</span>' for p in viaje.pendientes
        )
        celda_notas = _celda_notas(viaje, notas) if notas else ""
        filas_html.append(f"<tr>{''.join(celdas)}<td>{pendiente_badge}</td>{celda_notas}</tr>")

    th_notas = "<th>Notas</th>" if notas else ""
    corta = " corta" if len(viajes) <= _MAX_FILAS_TABLA_CORTA else ""
    return (
        f"<table class='horario{corta}'><thead><tr>"
        f"{cabecera}<th>Pendiente</th>{th_notas}</tr></thead><tbody>"
        f"{''.join(filas_html)}</tbody></table>"
    )


def _render_tabla_transpuesta(
    modelo: Modelo,
    codigos: list[str],
    viajes: list[Viaje],
    notas: dict[str, int] | None = None,
) -> str:
    notas = notas or {}
    bloques = [
        viajes[i : i + _MAX_VIAJES_POR_BLOQUE]
        for i in range(0, len(viajes), _MAX_VIAJES_POR_BLOQUE)
    ]
    partes = []
    for bloque in bloques:
        if not bloque:
            continue
        cabecera = "<th>Parada</th>" + "".join(
            f"<th>{html.escape(v.pasos[0].salida) if v.pasos else ''}</th>" for v in bloque
        )
        filas_html = []
        for codigo in codigos:
            celdas = [f"<td>{html.escape(_nombre_parada(modelo, codigo))}</td>"]
            for viaje in bloque:
                paso = next((p for p in viaje.pasos if p.parada == codigo), None)
                celdas.append(_celda_paso(modelo, paso))
            filas_html.append(f"<tr>{''.join(celdas)}</tr>")
        pendientes_fila = "<td>Pendiente</td>" + "".join(
            "<td>"
            + "".join(f'<span class="pendiente">{html.escape(p)}</span>' for p in v.pendientes)
            + "</td>"
            for v in bloque
        )
        filas_html.append(f"<tr>{pendientes_fila}</tr>")
        if notas:
            notas_fila = "<td>Notas</td>" + "".join(_celda_notas(v, notas) for v in bloque)
            filas_html.append(f"<tr>{notas_fila}</tr>")
        partes.append(
            "<table class='horario transpuesta corta'><thead><tr>"
            f"{cabecera}</tr></thead><tbody>{''.join(filas_html)}</tbody></table>"
        )
    return "".join(partes)


def _render_tabla_horario(modelo: Modelo, linea: Linea, tabla: Tabla, viajes: list[Viaje]) -> str:
    if not viajes:
        return ""
    codigos = list(tabla.paradas)
    notas = _notas_numeradas(modelo, viajes)
    if len(codigos) > _MAX_COLUMNAS_TABLA_NORMAL:
        cuerpo = _render_tabla_transpuesta(modelo, codigos, viajes, notas)
    else:
        cuerpo = _render_tabla_normal(modelo, codigos, viajes, notas)
    return f"{cuerpo}{_leyenda_tabla(modelo, linea, viajes, notas)}"


def _nombre_parada(modelo: Modelo, codigo: str) -> str:
    parada = modelo.paradas.get(codigo)
    return parada.nombre if parada is not None else codigo


def _indice_buses(modelo: Modelo) -> dict[str, list[Viaje]]:
    """id de `bus:` -> viajes que lo llevan, en el orden de líneas y viajes."""
    indice: dict[str, list[Viaje]] = {}
    for _, linea in sorted(modelo.lineas.items()):
        for viaje in linea.viajes:
            if viaje.bus is not None:
                indice.setdefault(viaje.bus, []).append(viaje)
    return indice


def _render_mismo_autobus(
    modelo: Modelo, tabla: Tabla, viajes: list[Viaje], buses: dict[str, list[Viaje]]
) -> str:
    """Bajo cada tabla: con qué otras tablas comparten autobús sus viajes
    (`bus:<id>`), para que negocio lo compruebe. Nada si ninguno lo declara;
    nunca se cita la propia tabla."""
    entradas: list[str] = []
    for viaje in viajes:
        if viaje.bus is None:
            continue
        for otro in buses.get(viaje.bus, []):
            if otro.tabla == tabla:
                continue
            linea_otra = modelo.lineas.get(otro.linea)
            nombre = linea_otra.nombre if linea_otra is not None else otro.linea
            paradas = otro.tabla.paradas
            sentido = (
                f"de {_nombre_parada(modelo, paradas[0])} a {_nombre_parada(modelo, paradas[-1])}"
                if paradas
                else ""
            )
            texto = f"{nombre} ({diff.clase_en_palabras(otro.dias)}, {sentido})"
            if texto not in entradas:
                entradas.append(texto)
    if not entradas:
        return ""
    texto = html.escape("; ".join(entradas))
    return f"<p class='mismo-bus'>mismo autobús que: {texto}</p>"


def _render_estado_dias(linea: Linea) -> str:
    clases = DIAS_INDIVIDUALES  # las 8 clases de día, en orden de semana
    filas = []
    temporadas_orden = [t.nombre for t in linea.temporadas]
    cabecera = "".join(f"<th>{html.escape(diff.clase_en_palabras(c))}</th>" for c in clases)
    for nombre_temp in temporadas_orden:
        estados = linea.dias.get(nombre_temp, {})
        celdas = []
        for clase in clases:
            estado = estados.get(clase, "sin_datos")
            clase_css = {
                "horario": "horario",
                "sin_servicio": "sin-servicio",
                "sin_datos": "sin-datos",
            }.get(estado, "sin-datos")
            texto_estado = html.escape(diff.estado_en_palabras(estado))
            celdas.append(f"<td class='{clase_css}'>{texto_estado}</td>")
        filas.append(f"<tr><td>{html.escape(nombre_temp)}</td>{''.join(celdas)}</tr>")
    return (
        "<table class='estado-dias'><thead><tr><th>Temporada</th>"
        f"{cabecera}</tr></thead><tbody>{''.join(filas)}</tbody></table>"
    )


def _render_avisos_linea(modelo: Modelo, linea: Linea) -> str:
    items = []
    for oid in linea.avisos:
        obs = modelo.observaciones.get(oid)
        if obs is None:
            continue
        items.append(f"<li>{html.escape(texto_observacion(obs, linea))}</li>")
    no_circula_html = ""
    if linea.no_circula:
        meses = ", ".join(html.escape(str(m)) for m in linea.no_circula)
        no_circula_html = f"<p>No circula en: {meses}.</p>"
    if not items and not no_circula_html:
        return ""
    lista = f"<ul>{''.join(items)}</ul>" if items else ""
    return f"<h3>Avisos de la línea</h3>{lista}{no_circula_html}"


def _render_seccion_linea(
    modelo: Modelo, linea: Linea, buses: dict[str, list[Viaje]] | None = None
) -> str:
    if buses is None:
        buses = _indice_buses(modelo)
    partes = [f"<h2>{html.escape(linea.nombre)}</h2>"]

    temporadas_txt = "".join(
        f"<li>{html.escape(t.nombre)}: {html.escape(diff.rango_en_palabras(t.rango))}</li>"
        for t in linea.temporadas
    )
    partes.append(f"<h3>Temporadas</h3><ul>{temporadas_txt}</ul>")

    partes.append("<h3>Estado de los días</h3>")
    partes.append(_render_estado_dias(linea))

    if linea.pendientes:
        badges = "".join(
            f'<span class="pendiente">{html.escape(p)}</span>' for p in linea.pendientes
        )
        partes.append(f"<p>Pendiente: {badges}</p>")

    partes.append(_render_avisos_linea(modelo, linea))

    partes.append("<h3>Horarios</h3>")

    # Una tabla por `Tabla`, en el orden del fichero: nunca se mezclan ida y vuelta ni
    # se reordenan columnas.
    for tabla in linea.tablas:
        viajes_tabla = [v for v in linea.viajes if v.tabla is tabla]
        if not tabla.paradas:
            continue
        origen = _nombre_parada(modelo, tabla.paradas[0])
        destino = _nombre_parada(modelo, tabla.paradas[-1])
        titulo = (
            f"{html.escape(tabla.temporada)} — "
            f"{html.escape(diff.clase_en_palabras(tabla.dias))} — "
            f"de {html.escape(origen)} a {html.escape(destino)}"
        )
        partes.append(f"<h4>{titulo}</h4>")
        partes.append(_render_tabla_horario(modelo, linea, tabla, viajes_tabla))
        partes.append(_render_mismo_autobus(modelo, tabla, viajes_tabla, buses))

    return "".join(partes)


def _render_tabla_estados_especial(modelo: Modelo, especial: Especial) -> str:
    """Línea -> estado, con la fila fija "Resto de líneas" para el estado
    que toman las líneas no nombradas (AC-09)."""
    filas = []
    for lid in sorted(especial.lineas, key=lambda lid: modelo.lineas[lid].nombre):
        nombre = modelo.lineas[lid].nombre
        estado = html.escape(diff.estado_en_palabras(especial.lineas[lid]))
        filas.append(f"<tr><td>{html.escape(nombre)}</td><td>{estado}</td></tr>")
    filas.append(
        "<tr><td><i>Resto de líneas</i></td>"
        f"<td>{html.escape(diff.estado_en_palabras(especial.resto))}</td></tr>"
    )
    return (
        "<table class='estado-especial'><thead><tr><th>Línea</th><th>Estado</th></tr></thead>"
        f"<tbody>{''.join(filas)}</tbody></table>"
    )


def _render_tabla_horario_especial(modelo: Modelo, especial: Especial, tabla: Tabla) -> str:
    viajes_tabla = [v for v in especial.viajes if v.tabla is tabla]
    if not tabla.paradas or not viajes_tabla:
        return ""
    linea = modelo.lineas[tabla.linea]
    origen = _nombre_parada(modelo, tabla.paradas[0])
    destino = _nombre_parada(modelo, tabla.paradas[-1])
    titulo = f"{html.escape(linea.nombre)} — de {html.escape(origen)} a {html.escape(destino)}"
    return f"<h4>{titulo}</h4>{_render_tabla_horario(modelo, linea, tabla, viajes_tabla)}"


def _render_seccion_especial(modelo: Modelo, especial: Especial) -> str:
    partes = [
        f"<h3>{html.escape(especial.nombre)}</h3>",
        f"<p>Fechas: {html.escape(diff.fechas_en_palabras(especial.fechas))}</p>",
        "<p>Horario normal en todas las líneas, aunque sea festivo o haya otro especial.</p>"
        if especial.horario_normal
        else _render_tabla_estados_especial(modelo, especial),
    ]
    calendario = modelo.calendario
    if calendario is not None:
        for fecha in sorted(especial.fechas):
            if (fecha.month, fecha.day) in calendario.sin_servicio_todas_las_lineas:
                partes.append(f"<p>Sustituye el sin servicio general del {_fecha_es(fecha)}.</p>")
    for tabla in especial.tablas:
        partes.append(_render_tabla_horario_especial(modelo, especial, tabla))
    return "".join(partes)


def _render_seccion_especiales(modelo: Modelo) -> str:
    """ "Horarios especiales": una subsección por especial, en orden de id
    (AC-09). Nada si el dataset no tiene `especiales/`."""
    if not modelo.especiales:
        return ""
    partes = ["<h2>Horarios especiales</h2>"]
    for eid in sorted(modelo.especiales):
        partes.append(_render_seccion_especial(modelo, modelo.especiales[eid]))
    return "".join(partes)


def _render_seccion_pueblos(modelo: Modelo) -> str:
    """ "Así aparecen las líneas en el bot": por cada línea, en el orden
    de la lista del bot, su título, la descripción que ve el cliente (misma
    función que `build_lineas`) y sus pueblos con paradas/alias. Después, las
    localidades que ninguna línea usa (solo si hay alguna)."""
    paradas_por_localidad: dict[str, list[Parada]] = {}
    for parada in modelo.paradas.values():
        paradas_por_localidad.setdefault(parada.localidad, []).append(parada)

    def _item(localidad: Localidad) -> str:
        alias_txt = (
            f" (alias: {html.escape(', '.join(localidad.alias))})" if localidad.alias else ""
        )
        nombres = sorted(p.nombre for p in paradas_por_localidad.get(localidad.id, []))
        if len(nombres) == 1 and nombres[0] == localidad.nombre:
            detalle = ""
        elif len(nombres) <= 1:
            detalle = f" — para en: {html.escape(nombres[0])}" if nombres else ""
        elif len(nombres) == 2:
            detalle = f" — para en: {html.escape(nombres[0])} o {html.escape(nombres[1])}"
        else:
            primeras = ", ".join(html.escape(n) for n in nombres[:-1])
            detalle = f" — para en: {primeras} o {html.escape(nombres[-1])}"
        return f"<li>{html.escape(localidad.nombre)}{alias_txt}{detalle}</li>"

    lineas_pueblos = calcular_lineas_pueblos(modelo)
    partes = [
        "<p>Cada pueblo es lo que elige el cliente; si tiene más de una parada, se indica cuál.</p>"
    ]
    usadas: set[str] = set()
    for lid, ids in lineas_pueblos.items():
        linea = modelo.lineas[lid]
        usadas.update(ids)
        partes.append(f"<h3>{html.escape(linea.titulo)}</h3>")
        partes.append(f"<p>En el bot: {html.escape(descripcion_linea(linea, len(ids)))}</p>")
        items = "".join(_item(modelo.localidades[i]) for i in ids)
        partes.append(f"<ul>{items}</ul>")

    sin_linea = sorted(
        (
            loc
            for loc in modelo.localidades.values()
            if loc.id not in usadas and loc.pendiente is None
        ),
        key=lambda loc: loc.nombre,
    )
    if sin_linea:
        partes.append("<h3>Localidades que ninguna línea usa</h3>")
        partes.append(f"<ul>{''.join(_item(loc) for loc in sin_linea)}</ul>")
    return "".join(partes)


def _render_seccion_pendientes(modelo: Modelo) -> str:
    """ "Localidades sin hora de paso": aldeas en las que algunos
    autobuses paran pero sin hora propia; el bot remite a otra localidad.
    Devuelve "" si no hay ninguna."""
    pendientes = sorted(
        (loc for loc in modelo.localidades.values() if loc.pendiente is not None),
        key=lambda loc: loc.nombre,
    )
    if not pendientes:
        return ""
    partes = ["<h2>Localidades sin hora de paso</h2>"]
    for loc in pendientes:
        badge = html.escape(loc.pendiente or "")
        ver = modelo.localidades.get(loc.ver or "")
        ver_nombre = ver.nombre if ver is not None else (loc.ver or "")
        partes.append(
            f'<h3>{html.escape(loc.nombre)} <span class="pendiente">{badge}</span></h3>'
            f"<p>Consultar en su lugar: {html.escape(ver_nombre)}</p>"
            f"<p>Distancia: a unos {loc.minutos} minutos</p>"
        )
        if loc.aviso is None:
            continue
        filas = []
        for _, linea in sorted(modelo.lineas.items()):
            for viaje in linea.viajes:
                if loc.aviso in viaje.observaciones and viaje.pasos:
                    filas.append(
                        f"<tr><td>{html.escape(linea.nombre)}</td>"
                        f"<td>{html.escape(viaje.temporada)}</td>"
                        f"<td>{html.escape(diff.clase_en_palabras(viaje.dias))}</td>"
                        f"<td>{html.escape(viaje.pasos[0].salida)}</td></tr>"
                    )
        if filas:
            partes.append(
                "<table><tr><th>Línea</th><th>Temporada</th><th>Días</th>"
                f"<th>Primera hora</th></tr>{''.join(filas)}</table>"
            )
        else:
            partes.append("<p>ningún viaje declarado</p>")
    return "".join(partes)


def _fecha_es(fecha: date) -> str:
    return fecha.strftime("%d/%m/%Y")


def _render_seccion_calendario(modelo: Modelo) -> str:
    """ "Calendario": lo que el bot hace con los días especiales, para que
    negocio lo confirme (festivos locales, días sin servicio general y no vendibles)."""
    calendario = modelo.calendario
    if calendario is None:
        return ""
    partes = ["<h2>Calendario</h2>"]

    partes.append("<h3>Días sin servicio en ninguna línea (todos los años)</h3>")
    if calendario.sin_servicio_todas_las_lineas:
        items = "".join(
            f"<li>{dia:02d}/{mes:02d}</li>"
            for mes, dia in sorted(calendario.sin_servicio_todas_las_lineas)
        )
        partes.append(f"<ul>{items}</ul>")
    else:
        partes.append("<p>Ninguno.</p>")

    partes.append("<h3>Festivos generales</h3>")
    items = "".join(
        f"<li>{_fecha_es(fecha)} — {html.escape(nombre)}</li>"
        for fecha, nombre in sorted(calendario.festivos.items())
    )
    partes.append(f"<ul>{items}</ul>")

    partes.append("<h3>Festivos locales</h3>")
    if calendario.festivos_locales:
        por_linea = calcular_festivos_por_linea(modelo)
        for loc_id in sorted(calendario.festivos_locales):
            localidad = modelo.localidades.get(loc_id)
            nombre_loc = localidad.nombre if localidad is not None else loc_id
            lineas = sorted(
                modelo.lineas[lid].nombre
                for lid, festivos in por_linea.items()
                if any(loc == loc_id for _, loc in festivos.values())
            )
            lineas_txt = html.escape(", ".join(lineas)) if lineas else "ninguna línea"
            items = "".join(
                f"<li>{_fecha_es(fecha)} — {html.escape(nombre)}</li>"
                for fecha, nombre in sorted(calendario.festivos_locales[loc_id].items())
            )
            partes.append(
                f"<p><b>{html.escape(nombre_loc)}</b> — líneas que los aplican: "
                f"{lineas_txt}</p><ul>{items}</ul>"
            )
    else:
        partes.append("<p>Ninguno.</p>")

    partes.append("<h3>Trayectos que no se venden</h3>")
    if modelo.no_vendibles:
        filas: list[str] = []
        for par in sorted(modelo.no_vendibles, key=lambda p: sorted(p)):
            a, b = sorted(par, key=lambda lid: modelo.localidades[lid].nombre)
            nombre_a = modelo.localidades[a].nombre
            nombre_b = modelo.localidades[b].nombre
            filas.append(
                f"<li>{html.escape(nombre_a)} ↔ {html.escape(nombre_b)} — el bot "
                f"responde: «{html.escape(msg_no_vendible(nombre_a, nombre_b))}»</li>"
            )
        partes.append(f"<ul>{''.join(filas)}</ul>")
    else:
        partes.append("<p>Ninguno.</p>")
    return "".join(partes)


def _render_cambios(cambios: list[str] | None) -> str:
    if cambios is None:
        return "<p>Primera versión.</p>"
    if not cambios:
        return "<p>Sin cambios desde la versión publicada.</p>"
    items = "".join(f"<li>{html.escape(c)}</li>" for c in cambios)
    return f"<ul>{items}</ul>"


_ESTILO = """
@page { size: A4 landscape; margin: 15mm; }
body { font-family: sans-serif; font-size: 10pt; }
table {
  border-collapse: collapse; margin-bottom: 8px; max-width: 100%;
  table-layout: auto;
}
th, td {
  border: 1px solid #999; padding: 3px 6px; text-align: center;
  word-break: break-word;
}
h3, h4 { break-after: avoid; }
table.horario { font-size: 8pt; }
table.horario.corta { break-inside: avoid; }
table.horario.transpuesta { font-size: 8pt; }
table.leyenda, ul.leyenda { list-style: none; padding-left: 0; font-size: 9pt; }
p.mismo-bus { font-size: 9pt; font-style: italic; }
td.sin-servicio { background: #f5c6c6; }
td.sin-datos { background: #f5e6a6; font-style: italic; }
td.horario { background: #d6f0d6; }
span.pendiente {
  background: #ffb347; color: #000; font-weight: bold; padding: 1px 5px;
  border-radius: 3px; margin-right: 3px;
}
"""


def generar_html(
    actual_modelo: Modelo,
    anterior_modelo: Modelo | None,
    cambios: list[str] | None,
    ref: str | None,
    fecha: str,
) -> str:
    """Construye el HTML completo de la revisión. `cambios` es None si es la
    primera versión (nunca se llama a diff.comparar en ese caso)."""
    n_lineas = len(actual_modelo.lineas)
    n_viajes = _contar_viajes(actual_modelo)
    portada = (
        "<h1>Revisión de horarios</h1>"
        f"<p>Fecha: {html.escape(fecha)}</p>"
        f"<p>Versión: {html.escape(ref) if ref else 'sin publicar'}</p>"
        f"<p>Líneas: {n_lineas}</p>"
        f"<p>Viajes: {n_viajes}</p>"
    )

    cambios_html = "<h2>Cambios desde la versión publicada</h2>" + _render_cambios(cambios)

    buses = _indice_buses(actual_modelo)
    secciones = "".join(
        _render_seccion_linea(actual_modelo, linea, buses)
        for _, linea in sorted(actual_modelo.lineas.items())
    )

    especiales_html = _render_seccion_especiales(actual_modelo)

    pueblos_html = "<h2>Así aparecen las líneas en el bot</h2>" + _render_seccion_pueblos(
        actual_modelo
    )

    pendientes_html = _render_seccion_pendientes(actual_modelo)

    calendario_html = _render_seccion_calendario(actual_modelo)

    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{_ESTILO}</style></head><body>"
        f"{portada}{cambios_html}{secciones}{especiales_html}"
        f"{pueblos_html}{pendientes_html}{calendario_html}"
        "</body></html>"
    )


def _imprimir_errores(resultado: Resultado) -> None:
    print(f"ERRORES ({len(resultado.errores)}):")
    for error in resultado.errores:
        print(f"  ✗ {error}")


def main(argv: list[str] | None = None, repo_root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(
        description="Genera la revisión de los horarios de un tenant para negocio"
    )
    parser.add_argument("tenant", help="nombre del conjunto de horarios (var/datos/<nombre>/)")
    parser.add_argument(
        "--base",
        type=Path,
        default=None,
        help="Directorio base (por defecto var/datos/<nombre>/.publicado/timetable)",
    )
    parser.add_argument("--solo-html", action="store_true", help="No genera el PDF, solo el HTML")
    args = parser.parse_args(argv)

    try:
        directorio = dataset_dir(args.tenant, repo_root)
    except TenantDesconocido as exc:
        print(f"✗ {exc}")
        return 2
    resultado_actual = validar(directorio)
    if resultado_actual.errores:
        _imprimir_errores(resultado_actual)
        print("\nEl dataset no valida: make bus-revision no puede continuar.")
        return 1
    actual_modelo = resultado_actual.modelo
    assert actual_modelo is not None

    try:
        ref, anterior_modelo = resolver_anterior(args.base, repo_root, args.tenant)
    except RuntimeError as exc:
        print(f"✗ {exc}")
        return 1

    if anterior_modelo is None:
        cambios: list[str] | None = None
    else:
        cambios = diff.comparar(anterior_modelo, actual_modelo)

    fecha = datetime.now(ZoneInfo(ZONA_HORARIA)).strftime("%d/%m/%Y %H:%M")
    html_doc = generar_html(actual_modelo, anterior_modelo, cambios, ref, fecha)

    revision_dir = repo_root / "var" / "revision" / args.tenant
    revision_dir.mkdir(parents=True, exist_ok=True)
    html_path = revision_dir / "horarios.html"
    html_path.write_text(html_doc, encoding="utf-8")
    print(f"Generado: {html_path}")

    if args.solo_html:
        return 0

    try:
        from weasyprint import HTML  # type: ignore[import-untyped]
    except OSError as exc:  # WeasyPrint carga Pango/cairo al importarse
        print(
            "✗ WeasyPrint está instalado pero no puede renderizar el PDF: "
            f"faltan las librerías del sistema (Pango/cairo). Detalle: {exc}"
        )
        return 1
    except ImportError:
        print(
            "✗ No se puede generar el PDF: falta el paquete WeasyPrint "
            "(uv sync, grupo dev). Usa --solo-html si solo "
            "necesitas el HTML."
        )
        return 1

    pdf_path = revision_dir / "horarios.pdf"
    try:
        HTML(string=html_doc).write_pdf(str(pdf_path))
    except OSError as exc:
        print(
            "✗ WeasyPrint está instalado pero no puede renderizar el PDF: "
            f"faltan las librerías del sistema (Pango/cairo). Detalle: {exc}"
        )
        return 1

    print(f"Generado: {pdf_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
