# CHG-7 — Cambios acotados del dueño de `bus` por Telegram

## Context

- El bot de dueños (`autobot/owner/`, Telegram, `NOTIFY_BOT_TOKEN`, ADR-007) es hoy **de solo
  lectura y sin estado**: cada evento se resuelve en un solo paso (`owner/inbox.py:_process`,
  `menu.answer`) con el payload del botón pulsado; no existe ningún concepto de "conversación a
  medias" ni memoria entre mensajes de un mismo chat. El menú (`MENU: list[MenuOption]` en
  `owner/menu.py`) es una lista declarativa de opciones de solo texto.
- `packs/bus` ya modela excepciones de horario por fecha concreta: `especiales/<id>.yaml`
  (ADR-032, `packs/bus/formato/especiales.py`, `packs/bus/modelo.py:Especial`) sustituye, para las
  líneas que nombra y solo en sus fechas, el estado normal (`horario`, `refuerzo`,
  `sin_servicio`, `sin_datos`, `habitual`). No existe ningún estado que signifique "esta línea,
  esta fecha, trátala como si no fuera festivo": `calendario.clase_dia_linea`
  (`packs/bus/calendario.py`) solo puede *añadir* festivo (festivos locales,
  `Calendario.festivos_locales`), nunca quitarlo.
- `packs/bus/loader.py` ya calcula, al cargar el dataset, qué líneas pasan por qué pueblo
  (`Horarios.localidad_viajes_idx`, `Horarios.lineas_pueblos`, `calcular_lineas_pueblos`): es la
  pieza que permite traducir "este pueblo" a "estas líneas" sin que la plataforma sepa qué es una
  línea de autobús.
- La escritura de un dataset de cliente ya tiene su API: `autobot.tenancy.store.datasets.
  import_dataset(slug, name, files, actor, comment)` valida el dataset candidato completo
  (`store/validate.py`), crea una `TenantDatasetVersion` inmutable y auditada
  (`autobot.ops.audit.record`) y sube `config_revision` (ADR-009); los procesos la recogen por
  sondeo en ~2 s (ADR-030). Hoy solo la usan el alta de negocio y la biblioteca de datasets
  (ADR-013, subida/aplicación por el operador); nada la llama desde un canal de cliente o de
  dueño.
- El contrato de un pack (`core/pack.py:Pack`) ya tiene puntos de extensión opcionales del mismo
  estilo que necesita este cambio: `summary: SummaryHook | None` deja que cada pack aporte líneas
  al resumen del dueño sin que la plataforma sepa de negocio (ADR-007); es el patrón a copiar para
  el catálogo de acciones acotadas.
- Tablas de plataforma sin RLS ya existen con esta misma razón (se busca el tenant *a partir* del
  chat, antes de conocerlo): `owner_link`, `owner_event` (`autobot/runtime/models.py`),
  `tenant_dataset_version` (`autobot/tenancy/models.py`), listadas en `AGENTS.md`. Todas las
  migraciones de la app `autobot` (incluida `tenancy`, que no es una app Django aparte) viven en
  una única carpeta, `apps/backend/src/autobot/migrations/`.
- Ya existe un escenario de conversación del bot de dueños, contra el webhook real y la base de
  datos real: `apps/backend/tests/platform/owner/test_owner_bot.py` (ADR-007, usa `Client` de
  Django y simula Telegram como `test_notifications.py`). Es distinto del arnés `Conversation` de
  `apps/backend/tests/packs/<pack>/` (ADR-obligatorio de escenario por pack), que solo simula el
  canal de cliente, nunca el bot de dueños.

## Goal and scope

**Objetivo:** que el dueño de un negocio `bus` pueda, desde el bot de Telegram y sin pasar por el
operador, anular el servicio de un pueblo un día con un motivo, o tratar un día festivo general
como normal para las líneas de un pueblo — y revertir cualquiera de los dos antes de la fecha.
Construido como una base genérica y reutilizable: el **motor de diálogo guiado** y el **catálogo
de acciones acotadas** no son específicos de `bus`, para que un pack futuro (p. ej. `salon`
cambiando un horario) añada su propia acción sin tocar `autobot/owner/`.

**En alcance:**

- Extensión opcional del contrato `Pack` (`owner_actions`) con la que un pack declara su catálogo
  de acciones acotadas: id, título, pasos que pide (elegir un "objetivo" de una lista que el pack
  resuelve, una fecha, un texto libre corto) y cómo aplicarla.
- Motor de diálogo guiado en `autobot/owner/`, genérico sobre esos pasos, con estado persistido
  por chat (una tabla nueva, sin RLS) y forma de cancelar a medias.
- Las dos acciones de `bus`: anular por pueblo+fecha+motivo (genera/actualiza un `especiales/
  <id>.yaml` con las líneas del pueblo a `sin_servicio`) y festivo→normal por pueblo+fecha (motor
  nuevo `no_festivo` en el modelo de `bus`).
- Registro de los cambios acotados que ha creado el dueño (qué especial, de qué negocio, para
  qué fecha, con qué motivo) para poder listarlos y revertirlos; opción "Mis cambios" en el menú
  del dueño.
- Escritura inmediata vía `import_dataset`, sin pasar por la biblioteca (ADR-013) ni requerir
  aprobación de la empresa: es autoservicio del propio dueño sobre su propio negocio, no un
  cambio de fondo del operador.
- Cobertura de escenario en dos sitios, cada uno con su arnés: el flujo del dueño de extremo a
  extremo (menú → diálogo → aplicar/revertir) en `apps/backend/tests/platform/owner/` (extiende
  `test_owner_bot.py` o un fichero hermano, mismo arnés de webhook real); y el escenario
  obligatorio de `apps/backend/tests/packs/bus/` (arnés `Conversation`, canal de cliente)
  ampliado para comprobar que un cliente ve el efecto correcto (sin servicio / día normal) tras
  un cambio acotado — ese es el "cambio de flujo del pack" que la regla de escenarios obligatorios
  cubre.
- Documentación: `docs/arquitectura/bot-de-duenos.md`, `docs/referencia/packs/bus.md`, un ADR
  nuevo (el diálogo con estado en un bot que hoy es sin estado, y el mecanismo `no_festivo`) y la
  lista de tablas sin RLS en `AGENTS.md`.

**Fuera de alcance:**

- Cualquier acción acotada de otro pack (`salon` u otro): solo se deja la base lista para que no
  cueste añadirla; no se diseña ni se implementa aquí.
- Rangos de varias fechas en una sola operación (el dueño repite la operación un día cada vez, ya
  decidido con la persona).
- Anular o cambiar una parada suelta, una línea entera por nombre (sin pasar por pueblo), o
  cualquier cambio de horario de verdad (tablas, paradas, observaciones): eso sigue siendo el
  flujo de terminal + aprobación de la empresa (`docs/procedimientos/horarios-bus.md`).
- Tocar la biblioteca de datasets (ADR-013): los cambios acotados viven solo en el dataset propio
  de cada cliente.

## Acceptance criteria

- AC-01: Dado un negocio `bus` con un pueblo servido por una o más líneas, cuando el dueño elige
  "Anular por pueblo", ese pueblo, una fecha futura y escribe un motivo, entonces la consulta del
  bot para esa fecha y esas líneas responde `sin_servicio` con el motivo como nombre del
  especial, y el resto de líneas del negocio no cambia. — verified by: pytest (escenario +
  tests del motor).
- AC-02: Dado un negocio `bus` con una fecha festiva general y un pueblo cuyas líneas quiere
  mantener en servicio normal, cuando el dueño elige "Festivo → día normal" para ese pueblo y esa
  fecha, entonces la consulta del bot para esas líneas esa fecha usa el horario del día de la
  semana real (no el de `festivos`), y las líneas que no pasan por ese pueblo siguen tratando la
  fecha como festivo. — verified by: pytest (motor: `calendario.py`/`query.py`).
- AC-03: El especial generado automáticamente valida con las mismas reglas que uno escrito a mano
  (`bus-validar`/`formato.validar`), incluida la detección de que dos especiales no pueden
  afectar a la misma (línea, fecha). — verified by: pytest.
- AC-04: "Mis cambios" en el menú del dueño lista los cambios acotados vigentes (fecha futura, no
  revertidos) de su negocio, y revertir uno dentro de esa opción deshace su efecto en la próxima
  consulta (sin dejar el especial huérfano en el dataset). — verified by: pytest.
- AC-05: Un chat que cancela un diálogo a medias (o lo deja abierto y escribe otra cosa después de
  un tiempo) no queda bloqueado: puede volver a usar el menú normal, y un diálogo no termina en el
  negocio equivocado si el chat sigue a más de un tenant. — verified by: pytest.
- AC-06: Un pack que no declara `owner_actions` (como `salon` hoy) sigue funcionando exactamente
  igual que antes; el menú del dueño no muestra ninguna acción acotada para sus negocios. —
  verified by: la suite de `salon` sin cambios (`make test-afectados`).
- AC-07: Cada cambio acotado aplicado queda auditado (actor = identificador del chat/dueño, nunca
  su teléfono ni su nombre si no hace falta) igual que cualquier otra escritura de dataset
  (`audit.record`, `dataset.import`). — verified by: pytest.
- AC-08: Si el webhook de Telegram reintega el mismo evento (reintento del proveedor, patrón ya
  existente en `owner/inbox.py`), aplicar la misma acción acotada dos veces no crea una segunda
  versión de dataset ni un segundo registro: el id del especial generado es determinista a partir
  de (pueblo, fecha, acción), así que el segundo intento produce el mismo contenido y
  `import_dataset` ya no crea versión si el `sha256` no cambia (`store/datasets.py:
  import_dataset`). — verified by: pytest.
- AC-09: Si el chat del evento sigue a más de un tenant (`OwnerChat.tenants`, posible hoy:
  `test_two_demo_tenants_can_share_the_same_chat`), el diálogo pregunta primero por el negocio y
  el cambio acotado se aplica solo al elegido, nunca a los demás. — verified by: pytest.

## Approach

**Motor genérico vs. dos flujos cableados a mano:** se descarta escribir dos diálogos específicos
dentro de `owner/inbox.py` porque la persona ya ha dicho que vendrán más acciones de este estilo
en otros packs (p. ej. `salon` cambiando un horario); un flujo cableado a mano se repetiría cada
vez. En su lugar:

- **Catálogo declarativo por pack** (`Pack.owner_actions`, copiando el patrón de `Pack.summary` /
  `SummaryHook`): una lista de acciones, cada una con sus pasos. Un paso es de un número cerrado
  de tipos genéricos que la plataforma sabe dialogar sin saber de negocio: `objetivo` (el pack
  resuelve, para un `PackContext` dado, la lista de opciones mostrable — p. ej. pueblos con
  servicio futuro — con límite de `MAX_LIST_ROWS`), `fecha` (validada en formato, rango de
  vigencia y no en el pasado, nunca libre sin validar), `texto_corto` (el motivo, con límite de
  caracteres) y `confirmar`. El último paso llama a una función del pack que recibe lo elegido y
  devuelve qué escribir (o falla con un motivo legible, nunca en silencio).
- **Motor de diálogo con estado en `autobot/owner/`**: una tabla nueva sin RLS, `owner_dialog_state`
  (mismo motivo que `owner_event`/`owner_link`: hace falta encontrarla a partir del chat), con
  `chat_id` (clave, como en `OwnerLink`), `tenant_id` (nulo hasta que el diálogo lo resuelve — el
  primer paso si el chat sigue a más de un tenant, AC-09), `pack`, `action_id`, `step`, `collected`
  (JSON con lo elegido hasta el paso actual) y `expires_at`. `owner/inbox.py` consulta ese
  estado antes de tratar el mensaje como un payload de menú normal: si hay un diálogo abierto,
  el texto o botón entrante se interpreta como la respuesta a su paso actual.
- **"Mis cambios" no usa el motor de diálogo**: listar y revertir es una sola pantalla (una lista
  con un cambio acotado por fila, `MAX_LIST_ROWS`) cuyo payload de cada fila ya lleva el id del
  cambio a revertir — no hace falta ningún paso intermedio ni estado persistido. Solo necesita el
  registro y el servicio de escritura/reversión (más abajo), no el motor de diálogo genérico.
- **Las dos acciones de `bus` son el primer (y único, por ahora) consumidor** del catálogo, en
  `packs/bus/` (sin importar Django, como manda la regla de packs): la acción resuelve pueblo →
  líneas con `Horarios.lineas_pueblos`/`localidad_viajes_idx` y construye el `especiales/<id>.yaml`
  (o lo modifica) en memoria; la plataforma es quien llama a `import_dataset` con el resultado.

**Mecanismo `no_festivo` (festivo → normal):** se descarta reinterpretar un estado existente de
`Especial.estado()` porque ninguno significa "usa el horario normal de ese día de la semana". Se
añade un campo opcional al especial (`no_festivo: lista de líneas`, validado en
`formato/especiales.py` igual que `lineas`) que, para esas líneas y esas fechas, hace que
`calendario.clase_dia_linea` devuelva la clase del día de la semana real aunque `info_dia.
es_festivo` sea `True` — simétrico a como `festivos_locales` ya hace lo contrario (forzar
`"festivos"` aunque el día no lo sea). Requiere tocar `modelo.Especial`, `formato/especiales.py`,
`calendario.py` (nueva función o parámetro en `clase_dia_linea`) y el índice equivalente a
`festivos_por_linea` en `loader.py`/`query.py` (algo como `no_festivo_por_linea`). El dato de
fondo que lo justifica (ADR-032) sigue intacto: se amplía, no se sustituye.

**Regla de validación `no_festivo` × `lineas`:** una línea solo puede aparecer en `no_festivo`
si su estado efectivo en ese especial es `habitual` (ausente de `lineas`, o declarada
explícitamente `habitual`): `no_festivo` solo tiene sentido cuando la línea cae en la resolución
normal del horario (la que mira `clase_dia`), nunca cuando `horario`/`refuerzo`/`sin_servicio`/
`sin_datos` ya deciden sus viajes sin mirar la clase de día. Una línea en `no_festivo` con otro
estado declarado en `lineas` es error de validación (contradictorio: no tiene sentido "trátala
como no festiva" y a la vez "sin servicio").

**Id determinista del especial generado (idempotencia):** el id de un especial creado por una
acción acotada se deriva siempre de `(acción, pueblo, fecha)` — p. ej.
`dueno-<accion>-<pueblo_id>-<YYYYMMDD>` (cumple `ESPECIAL_ID_RE`, `a-z0-9-`) — nunca de un
contador ni de un uuid aleatorio. Así, un reintento del webhook (AC-08) genera exactamente el
mismo fichero, y `import_dataset` ya no crea versión nueva si el `sha256` no cambió.

**Dónde vive "pueblo":** la unidad que ve el dueño es siempre el pueblo (nunca línea ni parada,
decidido con la persona); internamente ambas acciones se traducen a estados por línea porque es
lo único que el motor sabe representar. Si un pueblo no tiene ninguna línea con servicio futuro no
aparece en la lista de objetivos (el bot nunca pregunta por algo vacío).

**Registro y reversión:** un cambio acotado no es solo "un especial más" — hay que poder
encontrarlo para listarlo y revertirlo sin tener que interpretar nombres de fichero. Se añade una
tabla nueva, `owner_bounded_change` (sin RLS, mismo motivo que `tenant_dataset_version`), con una
fila por cambio acotado aplicado: `tenant_id`, `pack`, `action_id`, pueblo, fecha, motivo, el id
del especial que generó, la versión de dataset en la que se aplicó, `created_at` y
`reverted_at` (nulo mientras sigue vigente). Revertir reconstruye el dataset vigente sin ese
especial (o con las líneas de ese especial devueltas a `habitual`) y vuelve a llamar a
`import_dataset`; nunca edita una `TenantDatasetVersion` existente (serían inmutables, ADR-009).

**Alternativas consideradas:**

- *Guardar el estado del diálogo en memoria del worker* (sin tabla): se descarta porque el bot ya
  usa colas (Procrastinate) y varios workers; un estado en memoria de proceso no sobrevive a qué
  worker atienda el siguiente mensaje del mismo chat.
- *Reutilizar `especiales/` sin campo nuevo, con un especial "horario" que copie la tabla normal
  del día de la semana*: exigiría que el pack generara una tabla completa de horario como texto
  cada vez, frágil y nada declarativo; el campo `no_festivo` es una línea de YAML.
- *Un tercer tipo de estado en el `Especial.estado()` existente en vez de un campo aparte*: se
  descarta porque mezclaría dos preguntas independientes (¿qué horario tiene la línea esa fecha?
  ¿es festivo esa fecha para esa línea?) en un único enum, haciendo los estados existentes
  ambiguos con `no_festivo` activo a la vez.

**Decisiones a registrar como ADR:** el diálogo con estado en el bot de dueños (hoy sin estado
por diseño, ADR-007) y el mecanismo `no_festivo` como ampliación de ADR-032; la tabla nueva sin
RLS debe sumarse a la lista de excepciones de `AGENTS.md` con su justificación.

## Constraints

- C-01: Ningún paso del diálogo acepta texto libre sin validar salvo el motivo (longitud máxima,
  sin interpretarlo); cualquier entrada ambigua o fuera de catálogo responde pidiendo de nuevo o
  "eso no está disponible por aquí", nunca adivina (regla del bot).
- C-02: Toda fecha que el dueño puede elegir es estrictamente futura (hoy o después, nunca
  pasada) y dentro de la vigencia del calendario del negocio.
- C-03: Toda interacción respeta los límites comunes de los dos canales (`core/limits.py`):
  ≤ 3 botones, ≤ 10 filas de lista, ids ≤ 64 bytes, textos ≤ 4.096 — aun cuando hoy el bot de
  dueños solo usa Telegram, para no romper el supuesto si algún día comparte código con el de
  demo.
- C-04: Ninguna transacción abierta durante la llamada a Telegram (regla general): el diálogo
  guarda su estado y responde fuera de cualquier transacción que toque `import_dataset`.

## Backward compatibility and rollback

- Un pack que no declara `owner_actions` (campo opcional, `None`/lista vacía por defecto) no
  cambia de comportamiento: `salon` sigue exactamente igual.
- Un dataset `bus` sin ningún especial con `no_festivo` se comporta exactamente igual que hoy
  (campo opcional, ausente → sin efecto), igual que hizo ADR-032 con `especiales/` sobre datasets
  sin ese directorio.
- Revertir un cambio acotado no borra la `TenantDatasetVersion` que lo aplicó (son inmutables);
  crea una versión nueva sin su efecto, exactamente con el mismo mecanismo con el que hoy se
  vuelve atrás una config (ADR-009: "volver atrás crea una versión nueva con el contenido de una
  anterior, nunca borra las intermedias").
- Si hay que desactivar la función entera, basta con no mostrar las acciones en el menú (no
  requiere revertir datos): los especiales ya aplicados siguen siendo datos de dataset válidos
  igual que uno escrito a mano por el operador.
- La tabla de estado del diálogo es efímera por construcción (expira); un rollback de este cambio
  no deja estado huérfano relevante más allá de esa tabla, que puede truncarse sin pérdida de
  datos de negocio.

## Implementation notes

- `core/pack.py`: añadir `OwnerAction`, los tipos de paso y `owner_actions:
  tuple[OwnerAction, ...] = ()` al contrato `Pack`, siguiendo el estilo de `SummaryHook`/
  `PackContext`. El paso `objetivo` recibe un `PackContext` y devuelve las opciones (id, título
  ≤ 20/24 caracteres) sin que la plataforma interprete qué representan.
- `packs/bus/`: nuevo módulo (p. ej. `packs/bus/owner_actions.py`) con las dos acciones, puras,
  usando `Horarios.lineas_pueblos` para resolver pueblo → líneas y devolviendo el YAML de
  `especiales/<id>.yaml` a escribir (texto, no un dict suelto: reutilizar lo que ya sabe escribir
  `formato/yaml_io.py` si existe una función de volcado, o seguir su mismo formato a mano). Mirar
  `formato/especiales.py` para los campos y límites exactos (`MAX_NOMBRE_ESPECIAL`, regex del id).
- `packs/bus/modelo.py` y `formato/especiales.py`: campo `no_festivo` en `Especial`
  (`frozenset[str]` de ids de línea), validado con las mismas líneas conocidas que `lineas`.
  `packs/bus/calendario.py`: ampliar `clase_dia_linea` (o añadir una función hermana) con el
  nuevo índice línea→fechas sin festivo; `loader.py` necesita calcularlo igual que
  `calcular_festivos_por_linea`; `query.py` lo consulta donde hoy llama a `clase_dia_linea`
  (línea ~398).
- `autobot/owner/`: nuevo módulo para el motor de diálogo (p. ej. `owner/dialog.py`) y el modelo
  de estado `OwnerDialogState` (`autobot/runtime/models.py`, junto a `OwnerLink`/`OwnerEvent`,
  mismo estilo de `Meta.db_table` e índice por `chat_id`). `owner/inbox.py:_process` consulta el
  estado antes de `menu.answer`; `owner/menu.py` añade las acciones del catálogo de los tenants
  del chat a las opciones visibles (mismo patrón que ya combina `OPERATOR_MENU`/`MENU`).
- Escritura y registro: un servicio nuevo (p. ej. `autobot/owner/actions.py`) con el modelo
  `OwnerBoundedChange` (`autobot/tenancy/models.py`, junto a `TenantDatasetVersion`) que, dado el
  resultado de una acción, lee el dataset vigente del tenant (`latest_version`), aplica el cambio
  a sus ficheros y llama a `import_dataset` con `actor` identificando que vino del dueño (nunca el
  teléfono ni el nombre); guarda la fila de registro en la misma transacción lógica que la nueva
  versión (ver cómo `import_dataset` ya envuelve validación + escritura + `bump(revision)` en
  `store/datasets.py`).
- Migraciones: ambas tablas nuevas (`owner_dialog_state`, `owner_bounded_change`) son migraciones
  de la app `autobot` — van en `apps/backend/src/autobot/migrations/` (una sola carpeta para toda
  la app, incluida `tenancy`; no existe `tenancy/migrations/`) — y añaden sus nombres a
  `SENSITIVE_TABLES`/`AGENTS.md`, pasando por `apply_grants`. Las dos requieren
  `swfactory task approve-category` para la categoría de RLS/roles al terminar su tarea (no solo
  una de las dos).
- Escenarios: `apps/backend/tests/platform/owner/test_owner_bot.py` ya simula el bot de dueños de
  extremo a extremo contra el webhook real (seguir su patrón, con un tenant `bus` de pruebas) para
  el diálogo y "Mis cambios"; `apps/backend/tests/packs/bus/test_escenarios.py` (arnés
  `Conversation`, canal de cliente) para comprobar que, tras un cambio acotado, un cliente real ve
  `sin_servicio` o el horario normal según toque.

## Risks and open questions

- `owner_bounded_change` y `owner_dialog_state` son sin RLS "por diseño", igual que
  `owner_link`/`tenant_dataset_version`, pero crear una tabla nueva sin RLS es justo el tipo de
  decisión que `AGENTS.md` pide aprobar explícitamente (migraciones que tocan RLS o roles): las
  tareas CHG-7.3 y CHG-7.4 necesitan esa aprobación humana antes de `task finish`, no solo pasar
  la CI.
- No está decidido el límite de cuántos cambios acotados vigentes puede tener un negocio a la vez
  ni cuánto dura la expiración de un diálogo abierto sin terminar; se deja a criterio de
  implementación razonable (p. ej. expirar en 15–30 min, sin tope duro de cambios vigentes salvo
  los que ya impone `MAX_LIST_ROWS` al listarlos) y se puede ajustar si en uso real resulta
  incómodo.

## Tasks

```yaml
- id: CHG-7.1
  title: Mecanismo no_festivo en el motor de bus
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/packs/bus/modelo.py", "apps/backend/src/packs/bus/formato/especiales.py", "apps/backend/src/packs/bus/calendario.py", "apps/backend/src/packs/bus/loader.py", "apps/backend/src/packs/bus/query.py", "apps/backend/tests/packs/bus/**"]
  brief: |
    Añade el campo `no_festivo` (líneas) a un especial: para esas líneas, esas fechas, la clase
    de día es la del día de la semana real aunque sea festivo general. Solo válido para una línea
    cuyo estado efectivo en ese especial sea `habitual` (ausente de `lineas`, o declarada
    `habitual`); combinarlo con otro estado es error de validación. Lee ADR-032,
    `formato/especiales.py` (validación de `lineas`), `calendario.clase_dia_linea` y cómo
    `loader.py` calcula `festivos_por_linea`/`calcular_festivos_por_linea` para construir el
    índice simétrico (`no_festivo_por_linea`), consumido en `query.py` donde hoy llama a
    `clase_dia_linea` (línea ~398). Toca el motor puro, no el bot: tests unitarios del motor, no
    escenario. No depende de nada: es la pieza de motor, independiente del resto del cambio.
  acceptance:
    AC-02: "uv run --project apps/backend pytest apps/backend/tests/packs/bus -k no_festivo"
    AC-03: "uv run --project apps/backend pytest apps/backend/tests/packs/bus -k especial"

- id: CHG-7.2
  title: Catálogo de acciones acotadas en el contrato Pack, y las dos de bus
  depends_on: [CHG-7.1]
  complexity: normal
  review: true
  scope: ["apps/backend/src/core/pack.py", "apps/backend/src/packs/bus/owner_actions.py", "apps/backend/src/packs/bus/pack.py", "apps/backend/tests/packs/bus/**"]
  brief: |
    Añade a `Pack` el campo opcional `owner_actions` (tupla vacía por defecto) con los tipos de
    paso genéricos (objetivo, fecha, texto_corto, confirmar), copiando el estilo de
    `SummaryHook`/`PackContext` (no importar Django aquí). Implementa en `packs/bus` las dos
    acciones (anular por pueblo, festivo→normal por pueblo) como funciones puras que resuelven
    pueblo→líneas con `Horarios.lineas_pueblos` y devuelven el texto YAML de
    `especiales/<id>.yaml` a escribir, con id determinista `dueno-<accion>-<pueblo_id>-<fecha>`
    (nunca aleatorio: lo necesita la idempotencia de AC-08). Lee `formato/especiales.py` para los
    límites y el formato exactos. No toca `autobot/owner/` todavía: se prueba con tests de pack
    normales (construir el YAML y validarlo con `formato.validar`), sin bot ni base de datos.
  acceptance:
    AC-01: "uv run --project apps/backend pytest apps/backend/tests/packs/bus -k owner_actions"
    AC-06: {check: test}

- id: CHG-7.3
  title: Registro y escritura de cambios acotados del dueño
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/autobot/tenancy/models.py", "apps/backend/src/autobot/owner/actions.py", "apps/backend/src/autobot/db/grants.py", "apps/backend/src/autobot/migrations/**", "apps/backend/tests/platform/tenancy/**"]
  brief: |
    Modelo `OwnerBoundedChange` (`owner_bounded_change`, sin RLS, mismo motivo que
    `tenant_dataset_version`: tenant, pack, acción, pueblo, fecha, motivo, id de especial,
    versión de dataset, `reverted_at` nulo) y el servicio que, dado el texto YAML de un especial a
    añadir o quitar, reconstruye los ficheros del dataset vigente
    (`store/datasets.py:latest_version`) y llama a `import_dataset` con un `actor` que identifica
    al dueño sin su teléfono ni nombre. Incluye revertir (reconstruye sin el especial, nueva
    versión, marca `reverted_at`). No depende de CHG-7.1/7.2: es un servicio de escritura
    genérico que recibe YAML ya construido, no conoce `no_festivo` ni las acciones de `bus`.
    Migración en `apps/backend/src/autobot/migrations/` (una sola carpeta para toda la app).
    Añade la tabla a `SENSITIVE_TABLES`/`AGENTS.md` y pasa `apply_grants`. Requiere aprobación
    humana explícita de la migración (categoría RLS/roles) antes de `task finish`.
  verification:
    owner_bounded_change: "uv run --project apps/backend pytest apps/backend/tests/platform/tenancy -k owner_bounded_change"
  acceptance:
    AC-04: {verification: owner_bounded_change}
    AC-07: {verification: owner_bounded_change}
    AC-08: {verification: owner_bounded_change}

- id: CHG-7.4
  title: Motor de diálogo guiado con estado en el bot de dueños
  depends_on: [CHG-7.2, CHG-7.3]
  complexity: complex
  review: true
  scope: ["apps/backend/src/autobot/owner/dialog.py", "apps/backend/src/autobot/owner/inbox.py", "apps/backend/src/autobot/owner/menu.py", "apps/backend/src/autobot/runtime/models.py", "apps/backend/src/autobot/db/grants.py", "apps/backend/src/autobot/migrations/**", "apps/backend/tests/platform/owner/**"]
  brief: |
    Modelo `OwnerDialogState` (`owner_dialog_state`, sin RLS, estilo `OwnerLink`/`OwnerEvent`:
    `chat_id`, `tenant_id` nulo hasta elegido, `pack`, `action_id`, `step`, `collected` JSON,
    `expires_at`) y migración en `apps/backend/src/autobot/migrations/`. El motor es genérico
    sobre los tipos de paso que define CHG-7.2 (no sabe qué es un pueblo); si el chat sigue a más
    de un tenant, el primer paso es elegir negocio (AC-09). Modifica `owner/inbox.py:_process`
    para mirar primero si hay un diálogo abierto antes de tratar el mensaje como payload de menú;
    `owner/menu.py` añade las acciones del catálogo de los tenants del chat (igual que ya combina
    `OPERATOR_MENU`/`MENU`). Cubre cancelar a medias y expiración. Lee `inbox.py` entero antes de
    tocarlo: el orden de "marcar el evento antes de responder" no se puede romper (retries). Añade
    la tabla a `SENSITIVE_TABLES`/`AGENTS.md`, pasa `apply_grants` y requiere la misma aprobación
    humana explícita de RLS/roles que CHG-7.3.
  verification:
    dialog: "uv run --project apps/backend pytest apps/backend/tests/platform/owner -k dialog"
  acceptance:
    AC-05: {verification: dialog}
    AC-09: {verification: dialog}

- id: CHG-7.5
  title: "Mis cambios: listar y revertir en el menú del dueño"
  depends_on: [CHG-7.3, CHG-7.4]
  complexity: normal
  review: true
  scope: ["apps/backend/src/autobot/owner/menu.py", "apps/backend/src/autobot/owner/actions.py", "apps/backend/tests/platform/owner/**"]
  brief: |
    Opción de menú de una sola pantalla (sin pasos ni estado): lista (hasta `MAX_LIST_ROWS`) los
    cambios acotados vigentes (`reverted_at` nulo, fecha futura) del negocio del chat; el payload
    de cada fila lleva el id del cambio y revierte directo al pulsarla, usando el servicio de
    CHG-7.3; no es un diálogo guiado, no necesita el motor de CHG-7.4. Depende de CHG-7.4 solo
    por orden (ambas tocan `owner/menu.py`: añade la opción "Mis cambios" después de que CHG-7.4
    haya añadido las acciones del catálogo, para no pisarse). Sigue el patrón de
    `menu.py:MENU`/`MenuOption` para la opción nueva.
  acceptance:
    AC-04: "uv run --project apps/backend pytest apps/backend/tests/platform/owner -k mis_cambios"

- id: CHG-7.6
  title: Escenario de conversación y documentación
  depends_on: [CHG-7.4, CHG-7.5]
  complexity: normal
  review: true
  scope: ["apps/backend/tests/platform/owner/**", "apps/backend/tests/packs/bus/**", "docs/arquitectura/bot-de-duenos.md", "docs/referencia/packs/bus.md", "docs/arquitectura/adr/**", "AGENTS.md"]
  brief: |
    Dos escenarios: el flujo del dueño de extremo a extremo (ambas acciones, revertir, cancelar a
    medias) en `apps/backend/tests/platform/owner/`, extendiendo `test_owner_bot.py` o un fichero
    hermano con el mismo arnés de webhook real; y, en `apps/backend/tests/packs/bus/
    test_escenarios.py` (arnés `Conversation`, canal de cliente, obligatorio para todo cambio de
    flujo de un pack), que un cliente ve `sin_servicio` o el horario normal tras un cambio
    acotado. Documenta en `bot-de-duenos.md` y en la referencia de `bus.md`; registra el ADR del
    diálogo con estado + `no_festivo`; añade `owner_dialog_state` y `owner_bounded_change` a la
    lista de tablas sin RLS de `AGENTS.md`.
  verification:
    escenario_dueno: "uv run --project apps/backend pytest apps/backend/tests/packs/bus -k escenario_dueno"
  acceptance:
    AC-01: {verification: escenario_dueno}
    AC-02: {verification: escenario_dueno}
```
