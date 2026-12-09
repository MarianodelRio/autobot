# CHG-2 — Horarios especiales por periodo en el pack `bus`

## Context

Comportamiento actual, verificado en el código:

- Las **temporadas** de una línea son rangos `DD/MM - DD/MM` sin año que reparten el año sin
  huecos ni solapes (`apps/backend/src/packs/bus/formato/temporadas.py`,
  `parse_temporada_rango`, `temporada_de_linea`). El nombre de una temporada es cualquier clave
  del mapa `temporadas` (`formato/linea.py:105-137`, sin expresión regular). Las **clases de
  día** son `lunes`…`domingo` y `festivos`; un festivo (general o local de una localidad que toca
  la línea) gana sobre el día de la semana (`packs/bus/calendario.py`, `info_dia`,
  `clase_dia_linea`).
- La única excepción con fecha es `sin_servicio_todas_las_lineas` (`calendario.yaml`, `DD/MM`
  que se repite cada año): `packs/bus/query.py`, `_resolver_fecha` (`:227-330`), lo mira antes
  que la vigencia y que las líneas y deja el día sin servicio para todo el dataset.
- No hay forma de decir «en estas fechas concretas, esta línea tiene otro horario».
- `formato/dataset.py` (`validar`) es el único parser y validador. Las tablas de línea se validan
  en `formato/linea.py` (`_validar_tabla`, `:356-434`), que mezcla la tabla con su
  temporada/días; las piezas reutilizables son `parse_tabla` (`formato/tabla.py`),
  `_validar_celdas`, `_validar_obs_de_viaje` y `_validar_pendientes_de_fila`.
- `packs/bus/loader.py` (`cargar`) construye `localidad_viajes`, `viajes`,
  `localidad_viajes_idx`, `lineas_pueblos` y `festivos_por_linea` (estos dos desde
  `linea.viajes`). `query._lineas_del_par` (`:182-211`) agrupa los tramos de cada línea por
  nombre de temporada (`_LineaDelPar.por_temporada`) y los cachea por par origen-destino.
- `query._tramo` (`:147-180`) convierte las observaciones de un viaje en **textos ya resueltos**
  (`tramo.notas`), y `messages._texto_salidas` (`:355-389`) los pinta tal cual con ⚠️.
- La cabecera del resultado sale de `messages._cabecera_fecha` (`:207-228`): festivo general ›
  festivo local › «horario de <temporada pública>» › solo la fecha. El resumen de cada fila de la
  lista de 7 días lo calcula `conversation._descripcion_dia` (`:412-440`), que llama a
  `query.consultar` por cada día; `interactive.build_dias` solo pinta filas.
- `pack.dataset_summary` (`pack.py:25-40`) resume el dataset para la biblioteca y el panel
  contando `localidad_viajes`.
- El empaquetado del dataset recorre el directorio con `rglob("*")`
  (`apps/backend/src/autobot/tenancy/archive.py:72`), así que un subdirectorio nuevo viaja sin cambios.
- Herramientas: `apps/backend/src/tools/bus/` (`formatear.py:104` solo recorre `lineas/*.yaml`;
  `revision._render_tabla_horario` y `diff._comparar_tabla` se pueden reutilizar con otros viajes;
  `validar.main` no admite inyectar la fecha de hoy).

Motivo: la empresa del primer cliente `bus` (`autocares-ss`) ha enviado un horario completo
distinto para el 24, 25 y 31 de diciembre de 2026 y el 1 de enero de 2027 (los cuatro días,
confirmado por la empresa), que sustituye al normal en sus 15 líneas. Habrá también casos de
una o dos líneas (ferias locales) que cambian o **añaden** viajes unos días.

## Goal and scope

Añadir al dataset `bus` **horarios especiales**: periodos con fechas concretas (con año) en los
que cada línea declara explícitamente qué hace, y hacer que el motor, el bot, las herramientas
`bus-*` y la documentación los usen.

Dentro:
- Formato `especiales/<id>.yaml`, modelo y validación.
- Motor de consulta, índices del loader, resumen del dataset y mensajes del bot.
- `bus-formatear`, `bus-validar`, `bus-revision` (HTML/PDF) y el diff de versiones.
- ADR-032, referencia del pack, procedimiento de horarios, plantilla demo y escenarios.

Fuera:
- Importador de Excel (cada Excel de la empresa trae un formato distinto).
- Especiales por pueblo y especiales que se repiten cada año: un especial siempre nombra
  líneas y siempre lleva año.
- Cambios en el panel: el dataset se sube y aplica igual que hoy.
- Ampliar la comprobación de «mismo autobús» (`bus:<id>`) a los especiales.
- La carga de los datos reales de Navidad 2026 en producción **no es una tarea de la Factory**
  (datos ignorados por git y pasos humanos sobre producción): está como lista de operación en
  «Puesta en producción de Navidad 2026», al final.

## Acceptance criteria

Términos: «estado efectivo» de una línea en un especial = su estado en `lineas` o, si no está,
`resto`. Un especial «afecta» a (línea, fecha) si la fecha es suya y el estado efectivo no es
`habitual`.

- AC-01: Dado un dataset con `especiales/<id>.yaml` correcto, `formato.validar` lo acepta sin
  errores y `Modelo.especiales[<id>]` expone nombre, fechas (rangos expandidos, inclusivos),
  `resto`, el estado por línea y los viajes de sus tablas (con `Viaje.especial == <id>`), y esos
  viajes no aparecen en `Linea.viajes` ni en `Linea.tablas`. — verificado por:
  `tests/packs/bus/test_especiales_formato.py`
- AC-02: La validación da un error con el fichero y el motivo en cada uno de estos casos:
  falta `nombre`, `fechas`, `resto` o `lineas`; campo desconocido; `nombre` vacío o de más de
  40 caracteres; id de fichero que no es `a-z0-9-`; fecha mal escrita, rango invertido o día
  repetido dentro del especial; fecha fuera de la vigencia de `calendario.yaml`; `resto`
  distinto de `habitual`/`sin_servicio`; estado desconocido; línea desconocida en `lineas` o en
  `horarios`; línea con estado `horario` o `refuerzo` sin ninguna tabla; tabla de una línea cuyo
  estado efectivo no es `horario` ni `refuerzo`; dos tablas del mismo especial y la misma línea
  con la misma primera y última parada; `solo_viernes_lectivo` como observación de viaje o de
  parada en una tabla especial; `bus:<id>` en una tabla especial; `a_demanda` en una tabla de
  una línea sin `telefono_demanda`; los mismos errores de celda que una tabla de línea (parada
  sin definir, horas que retroceden, menos de dos pasos); y dos especiales que afectan a la
  misma (línea, fecha). Dos especiales en la misma fecha que no afectan a ninguna línea en
  común validan sin error. — verificado por: `tests/packs/bus/test_especiales_formato.py`
- AC-03: Un especial con una fecha en `sin_servicio_todas_las_lineas` valida sin error y deja
  en `Resultado.avisos` el aviso «especiales/<id>.yaml: sustituye el sin servicio general del
  dd/mm/aaaa». Las paradas y localidades que solo usan tablas especiales no producen el aviso de
  «definidas que ninguna línea usa». `bus-validar`, con una fecha de hoy inyectable, avisa
  (sin fallar) de un especial con todas sus fechas pasadas y no avisa si alguna fecha es hoy o
  posterior. — verificado por: `tests/packs/bus/test_especiales_formato.py` y
  `tests/tools/test_bus_tools.py`
- AC-04: En una fecha de un especial, para una línea con estado efectivo:
  - `horario`: solo los viajes del especial, sin mirar temporada, clase de día, `no_circula`
    ni el estado normal de la línea ese día;
  - `refuerzo`: las salidas que daría la línea sin el especial más los viajes del especial,
    aunque ese día la línea no tenga servicio normal (un domingo `sin_servicio` con refuerzo
    devuelve los viajes del especial);
  - `sin_servicio`: ninguna salida de esa línea;
  - `sin_datos`: la línea entra en `lineas_sin_datos`;
  - `habitual`: exactamente lo mismo que sin el especial.

  Los viajes del especial llevan la nota «Servicio especial: <nombre>», salvo un viaje de
  refuerzo que coincide en horas y paradas con uno normal de esa línea ese día: se fusiona en
  una salida sin esa nota. — verificado por: `tests/packs/bus/test_especiales_query.py`
- AC-05: En un día de `sin_servicio_todas_las_lineas`, las líneas afectadas por un especial no
  se cortan: con `horario` o `refuerzo` dan los viajes del especial (en `refuerzo`, la parte
  normal es vacía porque sin el especial no habría servicio), y con `sin_datos` dan sin datos.
  El resto de líneas sigue sin servicio. `sin_servicio_general` es True solo si ninguna línea del
  par está afectada por un especial ese día. Sin especiales, el 25/12 da `sin_servicio` con
  `sin_servicio_general=True`, como hoy. — verificado por: `tests/packs/bus/test_especiales_query.py`
- AC-06: `Consulta.especiales` lista, ordenados por id, los nombres de los especiales que
  afectan ese día a alguna línea del par, sea cual sea el estado (incluidos `sin_servicio` y
  `sin_datos`). `siguiente_con_servicio` y la lista de 7 días cuentan como día con salidas uno
  que solo tiene viajes especiales. Un par conectado solo por viajes especiales devuelve
  salidas en sus fechas y `sin_servicio` (no `sin_trayecto`) los demás días de la vigencia, y su
  destino aparece en `destinos_desde`. — verificado por: `tests/packs/bus/test_especiales_query.py`
- AC-07: La cabecera de un resultado con `Consulta.especiales` no vacío es, literalmente,
  `📅 <Día> dd/mm · horario especial (<A> · <B>)` (nombres en el orden de `especiales`; el año
  se añade como hoy cuando no es el actual). Va por delante del festivo y de la temporada, y se
  usa también en los resultados `sin_servicio` y `sin_datos`. Si la línea completa supera los
  120 caracteres, es `📅 <Día> dd/mm · horario especial`. La descripción de la fila del día en la
  lista de 7 días empieza por `especial · ` (y entonces no lleva `festivo · `) cuando la consulta
  de ese día tiene especiales, también en filas sin servicio o sin datos, y nunca supera los 72
  caracteres. — verificado por: `tests/packs/bus/test_especiales_mensajes.py`
- AC-08: Escenarios de conversación, en WhatsApp y Telegram, con la plantilla demo: una
  consulta en una fecha de su especial `refuerzo` y otra en una de su especial `horario`, con la
  cabecera, las salidas y la nota esperadas, pasando los límites comunes de canal. Los tests se
  llaman `test_*especial*`. — verificado por: `tests/packs/bus/test_escenarios.py`
- AC-09: `bus-formatear` realinea las tablas de `especiales/*.yaml` sin cambiar su contenido.
  `bus-revision` pinta una sección «Horarios especiales» con, por especial: nombre, fechas en
  palabras, tabla línea → estado con la fila «Resto de líneas», las tablas de viajes con el
  mismo dibujo que las de línea y, si sustituye un sin servicio general, la frase «Sustituye el
  sin servicio general del <fecha>». El diff detecta especial añadido, especial quitado, fechas
  cambiadas, estado de línea (o `resto`) cambiado y viajes añadidos, quitados o con horas
  cambiadas. — verificado por: tests `test_*especial*` en `tests/tools/test_formatear.py`,
  `tests/tools/test_revision.py` y `tests/tools/test_diff.py`
- AC-10: Un dataset con `especiales/` hace el viaje empaquetar → biblioteca → copia del
  cliente → `loader.cargar` sin perder el subdirectorio, y `pack.dataset_summary` añade
  `"especiales"` (lista ordenada de nombres; vacía sin especiales). — verificado por:
  `tests/tools/test_bus_library.py` (necesita la BD de test del worktree, `make test-db`) y
  `tests/packs/bus/test_pack.py`
- AC-11: Un dataset sin `especiales/` valida y responde igual que antes: la suite entera pasa y
  los ficheros de test existentes del motor, el formato, los mensajes, el calendario y el loader
  no cambian en este cambio. — verificado por: `make test` y `git diff` contra `origin/main` de
  esos ficheros
- AC-12: ADR-032 existe en `docs/arquitectura/adr/`, está en el índice `README.md` y en el `nav`
  de `mkdocs.yml`; `docs/referencia/packs/bus.md` describe formato, estados, prioridad y cabecera;
  el sitio construye en modo estricto. — verificado por: comando de existencia y `make docs-check`
- AC-13: `docs/procedimientos/horarios-bus.md` explica cómo añadir un especial, cómo revisarlo
  con la empresa y cuándo retirarlo, y que el código debe estar desplegado antes de subir un
  dataset con especiales; el sitio construye en modo estricto. — verificado por: `make docs-check`
  y revisión del texto (manual)

## Approach

### Formato: un fichero por periodo

Directorio opcional `especiales/` dentro del dataset, un fichero por periodo. El id es el nombre
del fichero (`a-z0-9-`, mismo patrón que `LINEA_ID_RE`).

```yaml
# especiales/navidad-2026.yaml
nombre: Navidad y Año Nuevo   # visible al cliente, 1–40 caracteres
fechas:                       # fechas o rangos con año, inclusivos, sin repetir días
  - 24/12/2026 - 25/12/2026
  - 31/12/2026 - 01/01/2027
resto: sin_servicio           # obligatorio: habitual | sin_servicio
lineas:                       # obligatorio (puede ser {}): estado de cada línea nombrada
  adamuz-cordoba: horario
  pozoblanco-estacion-ave: sin_servicio
horarios:                     # opcional
  - linea: adamuz-cordoba
    tabla: |
      ALG    ADA    VFC    RAB    COR
      06:30  06:40  06:55  07:20  07:35
```

| Estado | Esas fechas, la línea… |
|---|---|
| `horario` | usa solo las tablas del especial; su horario normal no cuenta |
| `refuerzo` | da lo que daría sin el especial, más las tablas del especial |
| `sin_servicio` | no tiene servicio |
| `sin_datos` | «horario no disponible» (se sabe que cambia, sin horas todavía) |
| `habitual` | como si no hubiera especial (incluido el sin servicio general) |

Las líneas no nombradas toman `resto`; es obligatorio para que nunca quede implícito. Las tablas
usan el mismo formato de celdas que las de línea, con `linea:` en lugar de `temporada:`/`dias:`.

### Prioridad por línea y fecha

1. Especial que afecta a (línea, fecha).
2. `sin_servicio_todas_las_lineas`.
3. Fuera de vigencia → sin datos.
4. Horario normal (temporada → clase de día → tablas), como hoy.

El especial va primero porque una fecha concreta de una línea es más específica que la regla
anual: no hay que tocar `calendario.yaml` y al año siguiente vuelve a aplicarse sola la regla
general. Las fechas de un especial están dentro de la vigencia (validación), así que el paso 3
nunca anula un especial. `refuerzo` suma a «lo que habría sin el especial», que en un día de
sin servicio general es nada.

### Alternativas descartadas

- **Clase de día especial en cada fichero de línea** (`dias: invierno: {navidad: horario}` más
  fechas en `calendario.yaml`): obliga a editar las 15 líneas para añadir el periodo y otra vez
  para quitarlo.
- **Temporadas con año que se superponen**: rompen la regla de que las temporadas reparten el año
  y obligan a declarar todas las clases de día de cada fecha.

El fichero por periodo coincide con cómo entrega la empresa (un Excel por periodo), deja las
líneas intactas y se retira borrando un fichero.

### Decisión a registrar

ADR-032 «Horarios especiales por periodo en `bus`»: el fichero por periodo, los cinco estados,
`resto` obligatorio, la prioridad sobre `sin_servicio_todas_las_lineas`, que los viajes
especiales cuentan para alcanzabilidad todo el año (ver Riesgos) y las alternativas descartadas.
Respeta ADR-009 y ADR-013; no sustituye ningún ADR.

## Constraints

- C-01: `formato/` sigue siendo el único sitio que interpreta los ficheros del dataset;
  `packs/bus` no importa Django ni `integrations` (import-linter).
- C-02: El motor sigue siendo puro (sin E/S ni reloj): `query.py` recibe la fecha; `bus-validar`
  recibe «hoy» como parámetro (por defecto, la fecha local).
- C-03: Ningún mensaje nuevo rompe los límites comunes de canal (textos ≤ 4.096, descripciones de
  fila ≤ 72, ids ≤ 64 bytes); no se añaden botones.
- C-04: Un dataset sin `especiales/` se comporta exactamente igual que hoy.
- C-05: Nada que dependa de la fecha entra en la caché por par (`Horarios.cache_pares`).

## Backward compatibility and rollback

- Sin migraciones ni cambios de esquema. Los datasets actuales no tienen `especiales/` y no
  cambian; `dataset_summary` solo gana la clave `"especiales"`.
- Un dataset **con** `especiales/` cargado por un código anterior: el validador viejo ignora el
  directorio y el bot daría el horario normal. Por eso, primero se despliega el código y después
  se sube el dataset.
- Vuelta atrás: aplicar al cliente, desde el panel, la versión anterior del dataset (sin el
  especial); después, si hace falta, revertir el código.

## Implementation notes

### Modelo (`packs/bus/modelo.py`), en CHG-2.1

- `Especial(id, nombre, fechas: frozenset[date], resto: str, lineas: dict[str, str],
  tablas: tuple[Tabla, ...], viajes: tuple[Viaje, ...])` (frozen), con un método
  `estado(linea_id) -> str` que aplica `resto`.
- `Modelo.especiales: dict[str, Especial] = field(default_factory=dict)`: los tests construyen
  `Modelo(...)` a mano y todo campo nuevo necesita valor por defecto.
- `Viaje` y `Tabla` ganan `especial: str | None = None`. En los de un especial,
  `temporada = ""` y `dias = ""`. El discriminante es `especial`, **nunca** la temporada (un
  nombre de temporada puede contener cualquier carácter).
- Los viajes especiales no entran en `Linea.viajes` ni `Linea.tablas`; viven en
  `Especial.viajes`/`Especial.tablas`. Así `lineas_pueblos`, `festivos_por_linea`, el diff y la
  revisión de líneas normales no cambian.

### Validación (`packs/bus/formato/especiales.py`, nuevo), en CHG-2.1

- Se llama desde `formato/dataset.py` después de líneas, calendario y observaciones. Si
  `especiales/` no existe, no hace nada.
- Las líneas conocidas son los ids de los ficheros de `lineas/` aunque alguno tenga errores. Si
  el calendario no validó, se omiten las comprobaciones de vigencia y de sin servicio general
  (ya hay errores).
- Las tablas: extrae de `linea.py` lo necesario para validar una tabla sin `temporada`/`dias`
  (`parse_tabla`, `_validar_celdas`, `_validar_obs_de_viaje`, `_validar_pendientes_de_fila`),
  sin duplicar código y sin cambiar los mensajes de error de las tablas de línea. Para `bus:`,
  `solo_viernes_lectivo` (por id de viaje o por letra de parada) y `a_demanda` sin
  `telefono_demanda` de la línea, errores propios.
- Fechas: haz públicas `_parse_fecha` y `_parse_rango_fechas` de `formato/calendario.py` y
  reutilízalas.
- Choque: para cada (línea, fecha), como mucho un especial que la afecte (contando `resto`).
- Los avisos de paradas y localidades sin usar de `dataset.py` (`:118-157`) cuentan también las
  paradas de las tablas especiales.
- Mensajes con el estilo de los de línea: `"{path}: …"`.

### Loader, motor y resumen, en CHG-2.2

- `loader.py`: `Horarios.viajes`, `localidad_viajes` y `localidad_viajes_idx` incluyen los viajes
  especiales, después de los de las líneas. `lineas_pueblos` y `festivos_por_linea` no.
  Índice nuevo `especiales_por_linea: dict[str, dict[date, tuple[Especial, str]]]`
  (línea → fecha → especial y estado efectivo), solo para estados distintos de `habitual`.
  `datos.cargar` aceptará un pueblo del menú que solo tiene viajes especiales: se acepta y se
  documenta.
- `query._LineaDelPar` gana `por_especial: dict[str, tuple[_Tramo, ...]]` (id de especial →
  tramos), relleno según `viaje.especial`. Los tramos especiales llevan en `notas`, además de sus
  observaciones, el texto «Servicio especial: <nombre>» (no depende de la fecha y se puede
  cachear).
- `query._resolver_fecha`: calcula primero, con `especiales_por_linea`, qué líneas del par están
  afectadas ese día. Por línea:
  - `horario`: solo `por_especial[id]`, sin mirar `tramo.clases` (en un viaje especial las clases
    son `frozenset()`), `no_circula`, el estado normal ni `solo_viernes_lectivo`;
  - `refuerzo`: el camino normal de hoy (que puede no dar nada) y, **siempre**, `por_especial[id]`;
  - `sin_servicio`: nada;
  - `sin_datos`: `lineas_sin_datos`.

  El corte de `sin_servicio_todas_las_lineas` se aplica solo a las líneas no afectadas; si todas
  las del par están afectadas, no hay corte. Si ninguna lo está, el comportamiento es el de hoy.
  Al fusionar en `agrupadas`: si una salida reúne un tramo normal y uno especial de la misma
  línea, se queda sin la nota «Servicio especial».
- `Consulta` y `_Resolucion` ganan `especiales: tuple[str, ...]` (nombres por orden de id).
- `pack.dataset_summary`: añade `"especiales": sorted(nombres)`. `"viajes"` sigue sumando
  `localidad_viajes`, así que incluye los especiales.

### Mensajes, en CHG-2.2

- `messages._cabecera_fecha`: la cabecera de AC-07, antes del festivo.
- `conversation._descripcion_dia`: el prefijo `especial · ` de AC-07. El peor caso actual
  («festivo · 12 salidas · de 06:30 a 21:45 · puede haber más», 57) con el prefijo en su lugar
  queda en 58.

### Herramientas, en CHG-2.3

- `formatear.py`: recorre también `especiales/*.yaml` con el mismo `_realinear_bloque`.
- `revision.py`: una sección tras las líneas, una subsección por especial, reutilizando
  `_render_tabla_horario`.
- `diff.py`: `_comparar_especiales(anterior, actual)` llamado desde `comparar`, reutilizando
  `_comparar_tabla` para los viajes de cada (especial, línea).
- `validar.py`: parámetro `hoy` (por defecto `date.today()`) y el aviso de especial pasado.

### Plantilla demo y escenarios, en CHG-2.2

- `packs/bus/template/datasets/timetable/especiales/`: un especial `refuerzo` sobre una línea de
  la plantilla y otro `horario` (con `resto: habitual`), los dos con fechas entre el 08/03/2027
  y el 19/03/2027. Esas fechas quedan fuera de las ventanas que ya miran los escenarios
  (`now` del 23/09/2026 y del 22/12/2026, más 7 días de lista y 45 de búsqueda) y no tocan el
  25/12 ni el 01/01: `test_25_de_diciembre_sin_servicio_en_ninguna_linea`
  (`test_escenarios.py:157`) debe seguir pasando sin cambios.
- Los escenarios nuevos usan `datos_demo()` (`tests/packs/bus/demo.py`) y un `now` de marzo de 2027.

### Trampas conocidas

- CHG-1 (pendiente) quita `schedule_disclaimer` de `messages.py` y de
  `docs/referencia/packs/bus.md`: quien llegue segundo rebasa y resuelve el conflicto sin
  reintroducir el aviso.
- La plantilla demo cambia el dataset demo: su nueva versión se sube con el procedimiento normal
  tras el despliegue (lo hace la persona, no un agente).

## Tasks

```yaml
- id: CHG-2.1
  title: Formato, modelo y validación de especiales/ + ADR-032 y referencia del pack
  depends_on: []
  complexity: complex
  review: [quality, conformance]
  integrate: pr
  scope:
    - "apps/backend/src/packs/bus/modelo.py"
    - "apps/backend/src/packs/bus/formato/**"
    - "apps/backend/tests/packs/bus/test_especiales_formato.py"
    - "apps/backend/tests/packs/bus/fixtures/horarios_especiales/**"
    - "docs/arquitectura/adr/ADR-032-*.md"
    - "docs/arquitectura/adr/README.md"
    - "docs/referencia/packs/bus.md"
    - "mkdocs.yml"
  verification:
    formato: "bash -c 'cd apps/backend && uv run pytest tests/packs/bus/test_especiales_formato.py -q'"
    intactos: "git diff --quiet origin/main -- apps/backend/tests/packs/bus/test_query.py apps/backend/tests/packs/bus/test_formato.py apps/backend/tests/packs/bus/test_messages.py apps/backend/tests/packs/bus/test_calendario.py apps/backend/tests/packs/bus/test_loader.py"
  acceptance:
    AC-01: {verification: formato}
    AC-02: {verification: formato}
    AC-03: {verification: formato}
    AC-11: {verification: intactos}
    AC-12: "bash -c 'ls docs/arquitectura/adr/ADR-032-*.md && grep -q ADR-032 docs/arquitectura/adr/README.md && grep -q ADR-032 mkdocs.yml && make docs-check'"

- id: CHG-2.2
  title: Motor, loader, resumen y mensajes con especiales + plantilla demo y escenarios
  depends_on: [CHG-2.1]
  complexity: complex
  review: [quality, conformance]
  integrate: pr
  scope:
    - "apps/backend/src/packs/bus/loader.py"
    - "apps/backend/src/packs/bus/query.py"
    - "apps/backend/src/packs/bus/messages.py"
    - "apps/backend/src/packs/bus/conversation.py"
    - "apps/backend/src/packs/bus/datos.py"
    - "apps/backend/src/packs/bus/pack.py"
    - "apps/backend/src/packs/bus/template/datasets/timetable/especiales/**"
    - "apps/backend/tests/packs/bus/test_especiales_query.py"
    - "apps/backend/tests/packs/bus/test_especiales_mensajes.py"
    - "apps/backend/tests/packs/bus/test_escenarios.py"
    - "apps/backend/tests/packs/bus/test_demo_tenant.py"
    - "apps/backend/tests/packs/bus/test_pack.py"
    - "apps/backend/tests/packs/bus/fixtures/horarios_especiales_motor/**"
    - "docs/referencia/packs/bus.md"
  verification:
    motor: "bash -c 'cd apps/backend && uv run pytest tests/packs/bus/test_especiales_query.py -q'"
    intactos: "git diff --quiet origin/main -- apps/backend/tests/packs/bus/test_query.py apps/backend/tests/packs/bus/test_formato.py apps/backend/tests/packs/bus/test_messages.py apps/backend/tests/packs/bus/test_calendario.py apps/backend/tests/packs/bus/test_loader.py"
  acceptance:
    AC-04: {verification: motor}
    AC-05: {verification: motor}
    AC-06: {verification: motor}
    AC-07: "bash -c 'cd apps/backend && uv run pytest tests/packs/bus/test_especiales_mensajes.py -q'"
    AC-08: "bash -c 'cd apps/backend && uv run pytest tests/packs/bus/test_escenarios.py -q -k especial'"
    AC-10: "bash -c 'cd apps/backend && uv run pytest tests/packs/bus/test_pack.py -q -k especial'"
    AC-11: {verification: intactos}

- id: CHG-2.3
  title: bus-formatear, bus-validar, bus-revision y diff con especiales + procedimiento
  depends_on: [CHG-2.1]
  complexity: normal
  review: [quality, conformance]
  integrate: pr
  scope:
    - "apps/backend/src/tools/bus/**"
    - "apps/backend/tests/tools/test_bus_tools.py"
    - "apps/backend/tests/tools/test_formatear.py"
    - "apps/backend/tests/tools/test_revision.py"
    - "apps/backend/tests/tools/test_diff.py"
    - "apps/backend/tests/tools/test_bus_library.py"
    - "docs/procedimientos/horarios-bus.md"
  acceptance:
    AC-03: "bash -c 'cd apps/backend && uv run pytest tests/tools/test_bus_tools.py -q -k especial'"
    AC-09: "bash -c 'cd apps/backend && uv run pytest tests/tools/test_formatear.py tests/tools/test_revision.py tests/tools/test_diff.py -q -k especial'"
    AC-10: "bash -c 'cd apps/backend && uv run pytest tests/tools/test_bus_library.py -q -k especial'"
    AC-11: {check: test}
    AC-13: manual
```

CHG-2.2 y CHG-2.3 solo necesitan el modelo y la validación de CHG-2.1, así que van en paralelo:
no comparten ficheros. `docs/referencia/packs/bus.md` lo tocan 2.1 y 2.2, que ya están
ordenadas. La suite entera (`make test`, AC-11) se ejecuta en 2.3 y, de todas formas, en el
`task verify` de cada tarea y en CI. Los tests que filtran con `-k especial` deben llamarse
`test_*especial*` (si ninguno coincide, pytest sale con código 5 y el criterio falla).

## Puesta en producción de Navidad 2026 (operación, fuera de las tareas)

Los datos viven en `var/` (ignorado por git) y los pasos sobre producción son humanos
(AGENTS.md), así que no es una tarea de la Factory. Los pasos c–e se hacen en el checkout
principal cuando CHG-2.1 y CHG-2.3 estén en `main`; el paso g necesita las tres tareas en `main`.

| Paso | Quién |
|---|---|
| a. Versión vigente bajada a `var/datos/autocares-ss/timetable/` (`make bus-bajar … PROD=1`) | persona — hecho el 2026-12-09 |
| b. Excel guardado en `var/datos/autocares-ss/excel/HORARIOS NAVIDAD 2026.xlsx` (ignorado por git) | agente — hecho el 2026-12-09 |
| c. Transcribir a `especiales/navidad-2026.yaml`: fechas 24/12/2026, 25/12/2026, 31/12/2026 y 01/01/2027; las 15 líneas con su estado (`pozoblanco-estacion-ave: sin_servicio`); ignorar las filas ocultas (BELAL‑POZ 8, 10, 14, 16) y la columna de notas internas; nombres del Excel a códigos de `paradas.yaml` | agente, en local, a petición |
| d. Lista de dudas para la empresa: celdas amarillas (¿a demanda?), horas con `*` («no tiene parada en El Pedrera»), «pasa por Rivero» / «parada dentro de Los Mochos», Badajoz solo con el tramo Córdoba–Zafra, erratas, y el texto del Excel «25 DICIEMBRE Y 1 DE ENERO – NO HAY SERVICIOS» frente a la confirmación de que esos días hay servicio | agente la prepara, persona la pregunta |
| e. `make bus-formatear`, `make bus-validar` y `make bus-revision NOMBRE=autocares-ss` → PDF con el diff | agente, en local |
| f. Confirmación escrita de la empresa sobre el PDF | persona (real, no se simula) |
| g. Desplegar el código de CHG-2 (las tres tareas) | persona |
| h. `make bus-subir … PROD=1` y «Aplicar» en el panel del cliente | persona (aprobación de datos de producción) |
| i. Conversación de prueba con una consulta del 24/12 | persona |

Plazo objetivo: tareas integradas hacia el 14/12, PDF a la empresa hacia el 15/12, despliegue y
aplicación antes del 20/12.

## Risks and open questions

- **Plazo** (alto): el primer día especial es el 24/12/2026. Sin el código desplegado a tiempo, el
  bot dará el horario normal esos días; no hay plan B automático (CHG-1 quita el aviso de
  horarios orientativos).
- **Dudas sobre el Excel** (medio): las marcas visuales (amarillo, `*`, leyendas) no tienen
  significado confirmado; se resuelven con la empresa en el paso d, no en el código.
- **Alcanzabilidad todo el año** (bajo, aceptado): un par o un pueblo del menú que solo conectan
  viajes especiales se ofrece todo el año, y los demás días responde «sin servicio» con el
  siguiente día con salidas, hasta que se borra el especial. El procedimiento pide borrar los
  especiales pasados (aviso de `bus-validar`). Los pueblos que solo pasan por especiales no salen
  en «pueblos por línea».
- **Conflicto con CHG-1** (bajo): las dos tocan `messages.py` y `docs/referencia/packs/bus.md`.
