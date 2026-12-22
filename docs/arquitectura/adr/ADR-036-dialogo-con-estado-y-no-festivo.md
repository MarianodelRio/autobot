# ADR-036 — Diálogo guiado con estado en el bot de dueños, y `no_festivo` en `bus`

**Estado:** aceptada

## Contexto

Hasta ahora ([ADR-007](ADR-007-bot-de-duenos.md)) el bot de dueños responde cada mensaje sin
memoria entre turnos: cada botón del menú se resuelve con lo que llega en ese mismo mensaje. Las
acciones acotadas que el dueño puede pedir sin pasar por el operador (anular el servicio de un
pueblo un día con un motivo, o tratar un festivo general como día normal para un pueblo) piden
varios datos en pasos sucesivos — un objetivo, una fecha, a veces un texto corto, y una
confirmación — que no caben en un único mensaje ni en un `callback_data` (límite de 64 bytes,
C-03). Hace falta recordar en qué paso va cada chat entre un mensaje y el siguiente, y que un
pack futuro (p. ej. `salon` cambiando un horario) pueda declarar su propia acción acotada sin que
la plataforma sepa qué representa.

Por otro lado, la única fuente de «festivo o no» que el pack `bus` usa es `calendario.yaml`,
compartida por todas las líneas del negocio. [ADR-032](ADR-032-horarios-especiales-por-periodo-en-bus.md)
resuelve «esta línea tiene otro horario estas fechas», pero no «este día, que el calendario
general marca como festivo, se trata como si no lo fuera» para las líneas de un pueblo concreto,
sin tocar el calendario general ni las demás líneas.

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

### `no_festivo` por línea en `especiales/`

- Campo opcional `no_festivo` (lista de ids de línea) en un especial de
  `especiales/<id>.yaml` ([ADR-032](ADR-032-horarios-especiales-por-periodo-en-bus.md)): las
  líneas que nombra usan, en las fechas del especial, la clase del día de la semana real
  (lunes…domingo) aunque el calendario general marque ese día como festivo, general o local.
  Solo es válido si el estado efectivo de esa línea en ese especial es `habitual` — si el
  especial además le cambia el horario, `no_festivo` no tiene sentido sobre ella.
- No toca `calendario.yaml` ni afecta a las líneas no nombradas: el resto del negocio sigue
  viendo ese día como festivo con normalidad.
- `loader.py` calcula, junto al índice ya existente de festivos locales por línea, uno
  equivalente línea → fechas no festivas; `calendario.clase_dia_linea` lo consulta antes que el
  festivo general o local de la línea.

## Alternativas consideradas

- **Guardar el estado del diálogo en el propio `callback_data`** (codificando paso y respuestas
  en el id del botón): se topa con el límite de 64 bytes (C-03) en cuanto hay más de un dato
  pendiente de confirmar, y expondría el motivo o la fecha en los registros de entrega de
  Telegram.
- **Guardar el estado en memoria o caché del proceso que atiende el webhook**: `worker-inbound`
  puede tener más de una réplica y se reinicia en cada despliegue; un diálogo a medias se
  perdería sin avisar al dueño, incumpliendo que el bot nunca se queda en silencio.
- **Añadir el festivo-como-normal como un campo de `calendario.yaml` por línea**: obligaría a
  editar el calendario del negocio entero por un cambio que es de una línea, un pueblo y una
  fecha; `especiales/` ya es donde vive cualquier excepción puntual acotada a una línea
  ([ADR-032](ADR-032-horarios-especiales-por-periodo-en-bus.md)).
- **Representar `no_festivo` como un estado efectivo nuevo de la línea** (p. ej.
  `"festivo_como_normal"` en vez de `"habitual"`): mezclaría dos ejes independientes del
  especial — qué tabla de horario usar, y qué clase de día aplica — en el mismo campo `lineas`,
  complicando la validación y la lectura del fichero sin necesidad.

## Consecuencias

- El bot de dueños deja de ser puramente sin estado: un mensaje puede depender de lo que el
  mismo chat contestó antes. `owner/inbox.py` y `owner/dialog.py` quedan como el único lugar que
  lo sabe; el resto de la plataforma sigue viendo cada evento de forma independiente.
- Un diálogo abierto nunca bloquea el menú normal: cualquier botón del menú, incluida otra
  acción acotada, lo cierra primero y atiende lo pulsado.
- Un pack futuro añade su propio catálogo de acciones acotadas, con sus propios pasos y su
  propia función `apply`, sin tocar `autobot/owner/`.
- `especiales/<id>.yaml` gana un campo opcional más que aprender, documentado en la referencia
  del pack `bus` y en [horarios de bus](../../procedimientos/horarios-bus.md); un dataset sin
  `no_festivo` se comporta exactamente igual que antes.

## Cuándo revisarla

- Si un diálogo necesita pasos condicionales entre sí (el motor hoy asume una secuencia lineal
  fija, declarada por adelantado) en vez de una lista de pasos.
- Si algún pack necesita que `no_festivo` conviva con un cambio de horario en la misma línea y el
  mismo especial (hoy son mutuamente excluyentes, porque `no_festivo` exige estado `habitual`).

Amplía [ADR-007](ADR-007-bot-de-duenos.md) (el bot de dueños pasa a guardar estado entre turnos
mientras hay un diálogo abierto) y [ADR-032](ADR-032-horarios-especiales-por-periodo-en-bus.md)
(nuevo campo `no_festivo` en un especial).
