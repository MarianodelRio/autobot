"""packs/bus/query.py — motor de consulta.

Puro: no hace E/S ni lee el reloj. `ahora` siempre se recibe como parámetro
(nunca `datetime.now()` dentro de este módulo), para que las pruebas sean
deterministas y para no acoplar el motor a una zona horaria concreta.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Literal

from core.dates import minutes_of, parse_hhmm
from packs.bus import calendario as calendario_servicio
from packs.bus import formato
from packs.bus.calendario import InfoDia
from packs.bus.loader import Horarios
from packs.bus.modelo import Linea, Temporada, Viaje

# Número de días hacia delante en los que se busca la siguiente fecha con
# servicio cuando la fecha pedida no tiene salidas.
SIGUIENTE_CON_SERVICIO_DIAS = 45

EstadoConsulta = Literal["con_salidas", "sin_servicio", "sin_datos", "sin_trayecto", "no_vendible"]


@dataclass(frozen=True)
class Salida:
    hora_salida: time
    hora_llegada: time
    duracion_min: int
    parada_origen: str
    parada_destino: str
    lineas: tuple[str, ...]
    notas: tuple[str, ...] = ()
    ya_salio: bool = False


@dataclass(frozen=True)
class Consulta:
    estado: EstadoConsulta
    salidas: tuple[Salida, ...]
    info_dia: InfoDia | None
    temporadas: tuple[tuple[str, Temporada], ...]
    lineas_sin_datos: tuple[str, ...]
    fuera_de_calendario: bool
    siguiente_con_servicio: date | None
    # True si el día es de sin servicio en ninguna línea .
    sin_servicio_general: bool = False
    # (nombre, id de localidad) si alguna línea que cubre el par usó un
    # festivo local ese día .
    festivo_local: tuple[str, str] | None = None
    # Nombres, por orden de id, de los especiales que afectan ese día a alguna
    # línea del par (cualquier estado salvo `habitual`).
    especiales: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Resolucion:
    estado: EstadoConsulta
    salidas: list[Salida]
    info: InfoDia | None
    temporadas: tuple[tuple[str, Temporada], ...]
    lineas_sin_datos: tuple[str, ...]
    fuera_de_calendario: bool
    sin_servicio_general: bool = False
    festivo_local: tuple[str, str] | None = None
    especiales: tuple[str, ...] = ()


def _localidades_del_viaje(horarios: Horarios, viaje: Viaje) -> list[str | None]:
    modelo = horarios.modelo
    localidades: list[str | None] = []
    for paso in viaje.pasos:
        parada = modelo.paradas.get(paso.parada)
        localidades.append(parada.localidad if parada is not None else None)
    return localidades


def _emparejar(
    horarios: Horarios, viaje: Viaje, origen: str, destino: str
) -> tuple[int, int] | None:
    """Índice del paso de origen y de destino en `viaje.pasos` para el par
    (origen, destino), o None si el viaje no los conecta en ese sentido.

    Si el viaje pasa más de una vez por una de las localidades (una línea
    circular, o dos paradas en un mismo pueblo), se elige el tramo válido más
    corto: el par con el origen antes del destino y menos pasos entre ambos;
    a igual longitud, el primero del viaje."""
    modelo = horarios.modelo
    mejor: tuple[int, int] | None = None
    ultimo_origen = None
    for i, paso in enumerate(viaje.pasos):
        parada = modelo.paradas.get(paso.parada)
        if parada is None:
            continue
        if (
            parada.localidad == destino
            and ultimo_origen is not None
            and (mejor is None or i - ultimo_origen < mejor[1] - mejor[0])
        ):
            mejor = (ultimo_origen, i)
        if parada.localidad == origen:
            ultimo_origen = i
    return mejor


def _viajes_candidatos_por_localidad(horarios: Horarios, origen: str, destino: str) -> list[Viaje]:
    """Viajes que paran en alguna parada de `origen` y en alguna parada de
    `destino` (en cualquier orden), usando los índices de `horarios` en vez
    de recorrer todas las líneas y viajes. No confirma el sentido del
    trayecto: eso lo hace `_emparejar` sobre cada candidato.

    El orden devuelto es el de `horarios.viajes` (el de `modelo.lineas` y,
    dentro de cada línea, el de `linea.viajes`), así la agrupación por línea y
    por salida en `_resolver_fecha` no cambia respecto al escaneo completo."""
    en_destino = set(horarios.localidad_viajes_idx.get(destino, ()))
    if not en_destino:
        return []
    return [
        horarios.viajes[i] for i in horarios.localidad_viajes_idx.get(origen, ()) if i in en_destino
    ]


@dataclass(frozen=True)
class _Tramo:
    """Un viaje que conecta el par (origen, destino), con todo lo que no
    depende de la fecha ya resuelto: horas y paradas del tramo, y notas."""

    clases: frozenset[str]  # clases de día en las que circula (de `viaje.dias`)
    hora_salida: time
    hora_llegada: time
    parada_origen: str
    parada_destino: str
    notas: tuple[str, ...]
    solo_viernes_lectivo: bool
    # «Servicio especial: <nombre>» en un viaje de `especiales/`; aparte de
    # `notas` porque se quita si la salida se fusiona con un viaje normal de la
    # misma línea.
    nota_especial: str | None = None


@dataclass(frozen=True)
class _LineaDelPar:
    """Tramos de una línea que conecta el par: los normales por temporada y
    los de sus especiales por id de especial."""

    linea: Linea
    por_temporada: dict[str, tuple[_Tramo, ...]]
    por_especial: dict[str, tuple[_Tramo, ...]] = field(default_factory=dict)


def _tramo(horarios: Horarios, linea: Linea, viaje: Viaje, par: tuple[int, int]) -> _Tramo:
    """Construye el tramo de `viaje`: hora de salida/llegada ya como `time` y las
    observaciones que le aplican (de línea, de viaje y de las dos paradas), con
    su texto resuelto. Ningún pendiente (`Pnn`) llega nunca aquí: son solo para
    negocio/validador."""
    i_origen, i_destino = par
    paso_origen = viaje.pasos[i_origen]
    paso_destino = viaje.pasos[i_destino]
    ids = [
        *linea.avisos,
        *viaje.observaciones,
        *paso_origen.observaciones,
        *paso_destino.observaciones,
    ]
    notas: list[str] = []
    solo_viernes_lectivo = False
    for oid in ids:
        obs = horarios.modelo.observaciones.get(oid)
        if obs is None:
            continue
        solo_viernes_lectivo = solo_viernes_lectivo or obs.id == "solo_viernes_lectivo"
        texto = formato.texto_observacion(obs, linea)
        if texto not in notas:
            notas.append(texto)
    nota_especial = None
    if viaje.especial is not None:
        nota_especial = f"Servicio especial: {horarios.modelo.especiales[viaje.especial].nombre}"
    return _Tramo(
        clases=formato.GRUPOS_DIA.get(viaje.dias, frozenset()),
        hora_salida=parse_hhmm(paso_origen.salida),
        hora_llegada=parse_hhmm(paso_destino.llegada),
        parada_origen=paso_origen.parada,
        parada_destino=paso_destino.parada,
        notas=tuple(notas),
        solo_viernes_lectivo=solo_viernes_lectivo,
        nota_especial=nota_especial,
    )


def _lineas_del_par(horarios: Horarios, origen: str, destino: str) -> tuple[_LineaDelPar, ...]:
    """Líneas que conectan `origen` con `destino` en algún viaje, con sus tramos.
    Solo depende del par, no de la fecha: se calcula una vez por par y se
    guarda en `horarios.cache_pares`, porque listar varios días o buscar el
    siguiente día con servicio resuelve muchas fechas para el mismo par."""
    clave = (origen, destino)
    cacheado: tuple[_LineaDelPar, ...] | None = horarios.cache_pares.get(clave)
    if cacheado is not None:
        return cacheado

    por_linea: dict[str, list[Viaje]] = {}
    for viaje in _viajes_candidatos_por_localidad(horarios, origen, destino):
        por_linea.setdefault(viaje.linea, []).append(viaje)

    resultado: list[_LineaDelPar] = []
    for lid, viajes in por_linea.items():
        linea = horarios.modelo.lineas[lid]
        por_temporada: dict[str, list[_Tramo]] = {}
        por_especial: dict[str, list[_Tramo]] = {}
        for viaje in viajes:
            par = _emparejar(horarios, viaje, origen, destino)
            if par is None:
                continue
            tramo = _tramo(horarios, linea, viaje, par)
            # El discriminante es `especial`, nunca la temporada.
            if viaje.especial is not None:
                por_especial.setdefault(viaje.especial, []).append(tramo)
            else:
                por_temporada.setdefault(viaje.temporada, []).append(tramo)
        # Una línea con viajes candidatos pero que no conecta el par en ningún
        # viaje no interviene en la consulta.
        if por_temporada or por_especial:
            resultado.append(
                _LineaDelPar(
                    linea,
                    {t: tuple(tramos) for t, tramos in por_temporada.items()},
                    {e: tuple(tramos) for e, tramos in por_especial.items()},
                )
            )
    cacheado = tuple(resultado)
    horarios.cache_pares[clave] = cacheado
    return cacheado


@dataclass
class _Acumulado:
    """Una salida provisional: varias líneas con las mismas horas y paradas se
    fusionan en una."""

    tramo: _Tramo
    lineas: list[str] = field(default_factory=list)
    notas: list[str] = field(default_factory=list)
    # Líneas que aportan un tramo normal, y (línea, nota) de los tramos
    # especiales: la nota «Servicio especial» de una línea se quita si esa misma
    # línea aporta también un tramo normal (un refuerzo que coincide con el normal).
    lineas_normales: set[str] = field(default_factory=set)
    notas_especiales: list[tuple[str, str]] = field(default_factory=list)

    def notas_finales(self) -> tuple[str, ...]:
        especiales = [
            nota for lid, nota in self.notas_especiales if lid not in self.lineas_normales
        ]
        return tuple(dict.fromkeys([*especiales, *self.notas]))


def _acumular(
    agrupadas: dict[tuple[time, time, str, str], _Acumulado], linea_id: str, tramo: _Tramo
) -> None:
    clave = (tramo.hora_salida, tramo.hora_llegada, tramo.parada_origen, tramo.parada_destino)
    acumulado = agrupadas.setdefault(clave, _Acumulado(tramo))
    if linea_id not in acumulado.lineas:
        acumulado.lineas.append(linea_id)
    for nota in tramo.notas:
        if nota not in acumulado.notas:
            acumulado.notas.append(nota)
    if tramo.nota_especial is None:
        acumulado.lineas_normales.add(linea_id)
    else:
        acumulado.notas_especiales.append((linea_id, tramo.nota_especial))


def _resolver_fecha(horarios: Horarios, origen: str, destino: str, fecha: date) -> _Resolucion:
    """Precedencia: sin_trayecto, un día con `horario_normal` (el horario normal en
    todas las líneas, sin mirar nada más) y, si no, por línea, el especial que la afecta ese
    día, sin servicio en ninguna línea, fuera de vigencia (sin_datos) y su
    horario normal."""
    calendario = horarios.modelo.calendario
    assert calendario is not None

    fuera_de_vigencia = fecha < calendario.vigencia_inicio or fecha > calendario.vigencia_fin
    lineas = _lineas_del_par(horarios, origen, destino)

    if not lineas:
        info = None if fuera_de_vigencia else calendario_servicio.info_dia(calendario, fecha)
        return _Resolucion("sin_trayecto", [], info, (), (), fuera_de_vigencia)

    # Especial que afecta a cada línea del par ese día (estado distinto de
    # `habitual`). Sus fechas están dentro de la vigencia (validación).
    horario_normal = fecha in horarios.fechas_horario_normal
    afectadas = {
        entrada.linea.id: afectada
        for entrada in lineas
        if not horario_normal
        and (afectada := horarios.especiales_por_linea.get(entrada.linea.id, {}).get(fecha))
        is not None
    }
    especiales_del_dia = {especial.id: especial.nombre for especial, _ in afectadas.values()}
    especiales = tuple(especiales_del_dia[eid] for eid in sorted(especiales_del_dia))

    sin_servicio_general = (
        not horario_normal and (fecha.month, fecha.day) in calendario.sin_servicio_todas_las_lineas
    )
    if sin_servicio_general and not afectadas:
        info = calendario_servicio.info_dia(calendario, fecha, permitir_fuera_de_vigencia=True)
        return _Resolucion("sin_servicio", [], info, (), (), False, sin_servicio_general=True)

    if fuera_de_vigencia:
        return _Resolucion("sin_datos", [], None, (), (), True)

    info = calendario_servicio.info_dia(calendario, fecha, horario_normal=horario_normal)

    lineas_sin_datos: set[str] = set()
    temporadas_usadas: dict[str, Temporada] = {}
    festivo_local_usado: tuple[str, str] | None = None
    # (hora_salida, hora_llegada, parada_origen, parada_destino) -> salida provisional
    agrupadas: dict[tuple[time, time, str, str], _Acumulado] = {}

    for entrada in lineas:
        linea = entrada.linea
        especial, estado_especial = afectadas.get(linea.id, (None, None))

        if estado_especial == "sin_servicio":
            continue
        if estado_especial == "sin_datos":
            lineas_sin_datos.add(linea.id)
            continue
        if especial is not None and estado_especial == "horario":
            # Solo los viajes del especial: sin temporada, clase de día,
            # `no_circula` ni estado normal de la línea.
            for tramo in entrada.por_especial.get(especial.id, ()):
                _acumular(agrupadas, linea.id, tramo)
            continue

        # Sin especial o `refuerzo`: el horario normal. En un día de sin servicio
        # general no da nada: las líneas no afectadas quedan cortadas y un
        # refuerzo solo aporta los viajes de su especial.
        if not sin_servicio_general:
            festivo_local = _tramos_normales(
                horarios, entrada, fecha, info, agrupadas, lineas_sin_datos, temporadas_usadas
            )
            if festivo_local is not None and festivo_local_usado is None:
                festivo_local_usado = festivo_local
        if especial is not None:  # refuerzo: siempre, además del normal
            for tramo in entrada.por_especial.get(especial.id, ()):
                _acumular(agrupadas, linea.id, tramo)

    salidas = [
        Salida(
            hora_salida=e.tramo.hora_salida,
            hora_llegada=e.tramo.hora_llegada,
            duracion_min=minutes_of(e.tramo.hora_llegada) - minutes_of(e.tramo.hora_salida),
            parada_origen=e.tramo.parada_origen,
            parada_destino=e.tramo.parada_destino,
            lineas=tuple(e.lineas),
            notas=e.notas_finales(),
        )
        for e in agrupadas.values()
    ]
    salidas.sort(key=lambda s: s.hora_salida)

    if salidas:
        estado_final: EstadoConsulta = "con_salidas"
    elif lineas_sin_datos:
        estado_final = "sin_datos"
    else:
        estado_final = "sin_servicio"

    temporadas = tuple(sorted(temporadas_usadas.items(), key=lambda item: item[0]))
    return _Resolucion(
        estado_final,
        salidas,
        info,
        temporadas,
        tuple(sorted(lineas_sin_datos)),
        False,
        festivo_local=festivo_local_usado,
        especiales=especiales,
    )


def _tramos_normales(
    horarios: Horarios,
    entrada: _LineaDelPar,
    fecha: date,
    info: InfoDia,
    agrupadas: dict[tuple[time, time, str, str], _Acumulado],
    lineas_sin_datos: set[str],
    temporadas_usadas: dict[str, Temporada],
) -> tuple[str, str] | None:
    """Acumula las salidas del horario normal de una línea ese día (temporada →
    clase de día → tablas). Devuelve el festivo local que usó la línea, si alguno."""
    linea = entrada.linea
    temporada = calendario_servicio.temporada_de(linea, fecha)
    if temporada is None:
        return None
    temporadas_usadas[linea.id] = temporada

    if fecha.month in linea.meses_no_circula:
        return None

    clase, festivo_local = calendario_servicio.clase_dia_linea(
        info,
        {}
        if fecha in horarios.fechas_horario_normal
        else horarios.festivos_por_linea.get(linea.id, {}),
    )

    estado = linea.dias.get(temporada.nombre, {}).get(clase)
    if estado is None or estado == "sin_servicio":
        return festivo_local
    if estado == "sin_datos":
        lineas_sin_datos.add(linea.id)
        return festivo_local

    # estado == "horario"
    for tramo in entrada.por_temporada.get(temporada.nombre, ()):
        if clase not in tramo.clases:
            continue
        # `clase` es la de ESTA línea: un festivo local la vuelve
        # "festivos" aunque el día sea viernes lectivo.
        if tramo.solo_viernes_lectivo and not (
            info.dia_semana == "viernes" and info.es_lectivo and clase == "viernes"
        ):
            continue
        _acumular(agrupadas, linea.id, tramo)
    return festivo_local


def es_no_vendible(horarios: Horarios, a: str, b: str) -> bool:
    """True si la empresa no vende billetes entre `a` y `b`, en ninguno de
    los dos sentidos . Único sitio que consulta `modelo.no_vendibles`."""
    return frozenset((a, b)) in horarios.modelo.no_vendibles


def consultar(
    horarios: Horarios,
    origen: str,
    destino: str,
    fecha: date,
    ahora: datetime | None = None,
    dias_siguiente: int = SIGUIENTE_CON_SERVICIO_DIAS,
) -> Consulta:
    """`dias_siguiente`: ventana en la que se busca el siguiente día con
    salidas (`next_day_search_days` de la config del pack)."""
    modelo = horarios.modelo
    if origen == destino:
        raise ValueError("origen y destino no pueden ser la misma localidad")
    if origen not in modelo.localidades:
        raise ValueError(f"localidad de origen sin definir: '{origen}'")
    if destino not in modelo.localidades:
        raise ValueError(f"localidad de destino sin definir: '{destino}'")
    if modelo.localidades[origen].pendiente is not None:
        raise ValueError(f"localidad de origen pendiente, sin horas: '{origen}'")
    if modelo.localidades[destino].pendiente is not None:
        raise ValueError(f"localidad de destino pendiente, sin horas: '{destino}'")

    if es_no_vendible(horarios, origen, destino):
        return Consulta(
            estado="no_vendible",
            salidas=(),
            info_dia=None,
            temporadas=(),
            lineas_sin_datos=(),
            fuera_de_calendario=False,
            siguiente_con_servicio=None,
        )

    resolucion = _resolver_fecha(horarios, origen, destino, fecha)
    estado = resolucion.estado
    salidas = resolucion.salidas
    info = resolucion.info
    temporadas = resolucion.temporadas
    lineas_sin_datos = resolucion.lineas_sin_datos
    fuera_de_calendario = resolucion.fuera_de_calendario

    if ahora is not None and ahora.date() == fecha:
        hora_actual = ahora.time()
        salidas = [
            Salida(
                hora_salida=s.hora_salida,
                hora_llegada=s.hora_llegada,
                duracion_min=s.duracion_min,
                parada_origen=s.parada_origen,
                parada_destino=s.parada_destino,
                lineas=s.lineas,
                notas=s.notas,
                ya_salio=s.hora_salida < hora_actual,
            )
            for s in salidas
        ]

    siguiente_con_servicio: date | None = None
    if not salidas and estado != "sin_trayecto" and not fuera_de_calendario:
        calendario = modelo.calendario
        assert calendario is not None
        # Nunca más allá de la vigencia: así `fecha + delta` no se sale del rango de `date`
        # (31/12/9999), y no hay servicio que buscar fuera del calendario.
        dias_hasta_fin = (calendario.vigencia_fin - fecha).days
        for delta in range(1, min(dias_siguiente, dias_hasta_fin) + 1):
            candidata = fecha + timedelta(days=delta)
            if _resolver_fecha(horarios, origen, destino, candidata).salidas:
                siguiente_con_servicio = candidata
                break

    return Consulta(
        estado=estado,
        salidas=tuple(salidas),
        info_dia=info,
        temporadas=temporadas,
        lineas_sin_datos=lineas_sin_datos,
        fuera_de_calendario=fuera_de_calendario,
        siguiente_con_servicio=siguiente_con_servicio,
        sin_servicio_general=resolucion.sin_servicio_general,
        festivo_local=resolucion.festivo_local,
        especiales=resolucion.especiales,
    )


def destinos_desde(horarios: Horarios, origen: str, linea: str | None = None) -> frozenset[str]:
    """Localidades a las que se llega en servicio directo desde `origen`, en
    cualquier temporada/día (no filtrado por fecha). Nunca incluye `origen` ni
    los destinos no vendibles desde él . Con `linea`, solo cuenta los
    viajes de esa línea (id)."""
    resultado: set[str] = set()
    for viaje in horarios.localidad_viajes.get(origen, ()):
        if linea is not None and viaje.linea != linea:
            continue
        localidades_viaje = _localidades_del_viaje(horarios, viaje)
        if origen not in localidades_viaje:
            continue
        idx_primero = localidades_viaje.index(origen)
        for loc in localidades_viaje[idx_primero + 1 :]:
            if loc is not None and loc != origen:
                resultado.add(loc)
    return frozenset(loc for loc in resultado if not es_no_vendible(horarios, origen, loc))
