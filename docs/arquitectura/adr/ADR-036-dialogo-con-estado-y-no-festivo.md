# ADR-036 — Diálogo guiado con estado en el bot de dueños, y `horario_normal` en `bus`

**Estado:** aceptada; revisada el 2026-12-29 (`horario_normal` sustituye a `no_festivo`, que no
llegó a desplegarse)

## Contexto

Hasta ahora ([ADR-007](ADR-007-bot-de-duenos.md)) el bot de dueños responde cada mensaje sin
memoria entre turnos: cada botón del menú se resuelve con lo que llega en ese mismo mensaje. Las
acciones acotadas que el dueño puede pedir sin pasar por el operador (p. ej. activar el horario
normal un día festivo) piden varios datos en pasos sucesivos — un objetivo, una fecha, a veces un texto corto, y una
confirmación — que no caben en un único mensaje ni en un `callback_data` (límite de 64 bytes,
C-03). Hace falta recordar en qué paso va cada chat entre un mensaje y el siguiente, y que un
pack futuro (p. ej. `salon` cambiando un horario) pueda declarar su propia acción acotada sin que
la plataforma sepa qué representa.

Por otro lado, un día puede no llevar su horario normal por un festivo, general o local, de
`calendario.yaml`, por un especial ([ADR-032](ADR-032-horarios-especiales-por-periodo-en-bus.md)) o
por `sin_servicio_todas_las_lineas`. El dueño necesita decir «este día, horario normal» sin saber
cuál de los tres es ni tocar esos datos.

## Decisión

### Diálogo guiado con estado

- Nueva tabla de plataforma sin RLS, `owner_dialog_state` (una fila por `chat_id`, único):
  `tenant_id` nulo hasta que un chat que sigue a más de un negocio elige cuál, `pack`,
  `action_id`, `step`, `collected` (JSON) y `expires_at` (20 minutos desde la última respuesta).
  Mismo motivo que `owner_link`/`owner_event` ([ADR-007](ADR-007-bot-de-duenos.md)): al llegar un
  mensaje solo se tiene el `chat_id`, y no lleva ningún dato personal en claro fuera de
  `collected` (el motivo escrito por el dueño, nunca en logs).
- Antes de tratar un mensaje como payload del menú, `owner/inbox.py` consulta primero si hay un
  diálogo abierto para ese chat; si lo hay y no ha caducado, lo resuelve el motor de diálogo
  (`autobot/owner/dialog.py`), genérico sobre los tipos de paso que declara el pack
  (`OwnerActionTargetStep`, `OwnerActionDateStep`, `OwnerActionTextStep`,
  `OwnerActionConfirmStep` en `core/pack.py`): no importa ningún pack ni sabe qué representa un
  objetivo o un motivo.
- El contrato `Pack` gana un campo opcional, `owner_actions: tuple[OwnerAction, ...] = ()`: cada
  pack declara su catálogo (id, título, pasos en orden, y una función `apply` pura que, dado lo
  contestado, devuelve qué escribir). El pack nunca importa `autobot/owner/` ni
  `autobot.tenancy.store`; solo recibe `ctx.data` (lo que ya carga `load_data`) y devuelve datos.
- Al terminar el diálogo (paso `confirmar`), en vez de aplicar directamente — necesitaría la
  conexión `"owner"`, que este proceso no tiene
  ([ADR-020](ADR-020-api-del-panel-aparte.md)/[ADR-035](ADR-035-worker-owner-y-cola-privilegiada.md)) —,
  escribe una fila `OwnerChangeRequest` como `fp_app` y encola solo su id en `owner_changes`;
  responde al dueño sin esperar a que `worker-owner` la procese.
- Cancelar a medias (un botón o escribir «cancelar») y la expiración por tiempo borran la fila y
  devuelven el menú normal sin error; el bot nunca se queda callado ni deja el chat bloqueado en
  mitad de un paso (regla del bot: nunca adivina en silencio).
- Si el chat sigue a más de un negocio, el primer paso de cualquier acción es elegir cuál, antes
  de pedir cualquier dato de la acción en sí.

### `horario_normal` en `especiales/`

- Campo opcional `horario_normal: true` en un especial de `especiales/<id>.yaml`
  ([ADR-032](ADR-032-horarios-especiales-por-periodo-en-bus.md)): en sus fechas, todas las líneas
  llevan el horario normal del día de la semana real. Exige que ninguna línea tenga otro estado.
- **Manda sobre todo lo demás**: festivos generales y locales, otros especiales y
  `sin_servicio_todas_las_lineas`. Por eso convive con otro especial en la misma fecha sin ser un
  conflicto de validación. La temporada, el curso escolar y `no_circula` se respetan.
- No borra ni edita nada: al quitar el fichero vuelve lo que hubiera ese día.
- La acción del dueño pide solo el día. El pack rechaza, con su motivo, un día que ya es normal o
  que ya está activado (`OwnerActionDateStep.reject`), y la confirmación dice qué es ese día.
- La acción de anular el servicio de un pueblo queda escrita pero fuera del catálogo: anula
  líneas enteras, y se rehará.

## Alternativas consideradas

- **Guardar el estado del diálogo en el propio `callback_data`** (codificando paso y respuestas
  en el id del botón): se topa con el límite de 64 bytes (C-03) en cuanto hay más de un dato
  pendiente de confirmar, y expondría el motivo o la fecha en los registros de entrega de
  Telegram.
- **Guardar el estado en memoria o caché del proceso que atiende el webhook**: `worker-inbound`
  puede tener más de una réplica y se reinicia en cada despliegue; un diálogo a medias se
  perdería sin avisar al dueño, incumpliendo que el bot nunca se queda en silencio.
- **Quitar el festivo de `calendario.yaml` o editar el especial de ese día**: obligaría a guardar
  aparte lo quitado para poder deshacerlo; con un fichero propio, revertir es borrarlo.
- **`no_festivo`, por línea y solo sobre festivos** (la primera versión de este ADR): obligaba al
  dueño a elegir pueblo, y ni un especial ni un día sin servicio general cambiaban. Nadie pidió
  distinguir líneas, así que se sustituye en vez de mantener los dos campos.

## Consecuencias

- El bot de dueños deja de ser puramente sin estado: un mensaje puede depender de lo que el
  mismo chat contestó antes. `owner/inbox.py` y `owner/dialog.py` quedan como el único lugar que
  lo sabe; el resto de la plataforma sigue viendo cada evento de forma independiente.
- Un diálogo abierto nunca bloquea el menú normal: cualquier botón del menú, incluida otra
  acción acotada, lo cierra primero y atiende lo pulsado.
- Un pack futuro añade su propio catálogo de acciones acotadas, con sus propios pasos y su
  propia función `apply`, sin tocar `autobot/owner/`.
- `especiales/<id>.yaml` gana un campo opcional más que aprender, documentado en la
  [referencia del pack `bus`](../../referencia/packs/bus.md#horarios-especiales); un dataset sin
  `horario_normal` se comporta exactamente igual que antes.

## Cuándo revisarla

- Si un diálogo necesita pasos condicionales entre sí (el motor hoy asume una secuencia lineal
  fija, declarada por adelantado) en vez de una lista de pasos.
- Si un dueño necesita activar el horario normal solo en algunas líneas.

Amplía [ADR-007](ADR-007-bot-de-duenos.md) (el bot de dueños pasa a guardar estado entre turnos
mientras hay un diálogo abierto) y [ADR-032](ADR-032-horarios-especiales-por-periodo-en-bus.md)
(nuevo campo `horario_normal` en un especial).
