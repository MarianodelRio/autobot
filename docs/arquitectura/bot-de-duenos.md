# Bot de dueños

El bot de dueños es un bot de Telegram de la plataforma (el «bot de avisos», `NOTIFY_BOT_TOKEN`) con tres funciones: avisar al dueño de un negocio de lo que pasa (una cita nueva, el resumen del mes), atenderle cuando escribe con un pequeño menú, y dejarle aplicar él mismo cambios acotados a su negocio (activar el horario normal un día festivo o especial) sin pasar por el operador. Lee esta página para saber cómo se vincula un chat a un negocio, qué responde el bot, cómo se generan y entregan los avisos y resúmenes, y cómo llega un cambio acotado hasta el dataset del negocio. Las decisiones están en [ADR-007](adr/ADR-007-bot-de-duenos.md), [ADR-036](adr/ADR-036-dialogo-con-estado-y-no-festivo.md) y [ADR-035](adr/ADR-035-worker-owner-y-cola-privilegiada.md).

El mismo bot envía las alertas de operación al chat del operador (`OPS_TELEGRAM_CHAT_ID`, ver [Observabilidad](observabilidad.md#avisos-al-operador)) y, en ese chat, ofrece un menú de operador de solo consulta y un resumen diario ([Menú de operador](#menu-de-operador)).

```mermaid
flowchart LR
    subgraph PL["plataforma"]
        PK["packs<br/>NotifyOwner"] --> N["notification<br/>(cola outbound)"]
        SUM["resumen mensual"] --> N
        OPS["ops_check<br/>alertas 🔴 🟠"] --> OA["aviso de operación"]
        DAY["resumen diario"] --> OA
    end
    N --> BOT(("bot de avisos<br/>Telegram"))
    OA --> BOT
    BOT --> D["chat del dueño<br/>avisos + menú del dueño"]
    BOT --> OP["chat del operador<br/>alertas + menú de operador"]
    D -->|«Cómo va el mes»…| BOT
    OP -->|«Estado», «Backups»…| BOT
```

## Vinculación de un chat

El `chat_id` del dueño vive en `owner_link` (modelo `OwnerLink` en `apps/backend/src/autobot/runtime/models.py`), una tabla de plataforma **sin RLS**: cuando llega un mensaje solo se conoce el chat y hay que buscar el negocio a partir de él.

```mermaid
sequenceDiagram
    participant O as Operador o dueño
    participant L as owner/links.py
    participant D as Dueño (Telegram)
    participant B as Bot de avisos
    O->>L: new_invite(tenant) (panel, owner_invite o «Mi enlace»)
    L-->>O: t.me/bot?start=código (se guarda solo el sha256)
    O->>D: enlace
    D->>B: /start código
    B->>L: start_link(código, chat_id)
    L-->>B: linked, invalid o taken
    B-->>D: confirmación y menú
```

- **Invitación** (`owner/links.py` `new_invite`, `owner/invites.py` `create_invite_link`): código aleatorio de un solo uso que caduca a las 48 horas (`OWNER_INVITE_HOURS`; es un secreto que queda en un chat, y generar otro cuesta un toque). Solo se guarda su sha256 (`invite_hash`); el código en claro aparece únicamente en el enlace que ve quien lo pide, nunca en logs ni auditoría. Generar otro sustituye al pendiente. Se crea desde el panel («Invitar al dueño»), con `manage.py owner_invite <slug>` o desde el propio bot («Mi enlace»).
- **Canje** (`start_link`): el código es de un solo uso; vincular borra la invitación, así que repetirlo da `invalid`. Un negocio dado de baja no se puede vincular. Si la respuesta del bot falla y el evento se reintenta, el reintento no repite el canje: `handle_owner_event` anota en el `payload` del evento (clave `autobot_linked`, solo el sha256 del código y el negocio) que ese código ya se gastó, y si el mismo chat sigue conectado a ese negocio contesta «conectado» en vez de «enlace no válido». Un código gastado usado desde otro chat, o caducado, sigue siendo `invalid`.
- **Chat sustituido**: si el canje cambia el chat conectado de un negocio por otro, `start_link` devuelve el chat anterior (`replaced_chat_id`) y el bot le envía «Este chat ha dejado de recibir los avisos de <negocio>…» (`texts.chat_replaced`) por la vía normal del bot (`deliver`), sin transacción abierta y una sola vez: si falla solo se registra, sin id de chat, y no se reintenta a ciegas. Volver a canjear desde el mismo chat no avisa.
- **Un chat, un negocio real**: un chat se conecta como mucho a un negocio real (`taken` en otro caso); solo los negocios de demo pueden compartir chat. La comprobación está en código (`_chat_taken_by_another_real_tenant`), no en una restricción de base de datos, porque la demo la rompe a propósito.
- **Desvincular**: `manage.py owner_unlink` (cambio de dueño, o lo pide el dueño). Los vínculos no dependen de los secretos del bot, así que rotarlos no los rompe.

## Cómo llega un mensaje

El webhook `POST /webhooks/telegram-notify` (`autobot/owner/views.py`) lleva `secret_token` (`NOTIFY_BOT_WEBHOOK_SECRET`); sin él responde 404, como la puerta de demo. Solo escribe `owner_event` (sin RLS). El tratamiento (`autobot/owner/inbox.py`) sigue el patrón del [selector de demo](bot-de-demo.md):

1. `store_owner_event` descarta sin guardar (el webhook sigue respondiendo 200) lo que supera un límite en memoria del proceso web: 30 eventos por minuto y chat (`CHAT_EVENTS_PER_MINUTE`) y 60 por minuto en total de chats no vinculados a ningún negocio (`STRANGER_EVENTS_PER_MINUTE`), para que una avalancha de desconocidos no llene `owner_event` ni la cola. Después inserta con `ON CONFLICT DO NOTHING` (idempotente por `update_id`) y encola `handle_owner_event` con un candado por chat (`owner_chat_lock`, solo un hash).
2. `handle_owner_event` marca el evento como hecho **antes** de responder (`finish_and_send`), de modo que un reintento nunca repite una respuesta. Una vez procesado, vacía su `payload` (puede llevar un código de enlace o el texto del chat); `provider_event_id` se conserva para deduplicar.
3. Si el texto es `/start <código>`, canjea el código. Si el chat no está vinculado a ningún negocio utilizable, contesta «no vinculado» como mucho 3 veces por hora y chat; pasado eso, silencio.
4. Si no, responde según el botón pulsado y adjunta el menú.

Los logs solo llevan el id del evento, nunca el chat ni el código.

## El menú

`autobot/owner/menu.py` declara `MENU` como una lista de `MenuOption` (id `owner:<nombre>`, título, respuesta, disponibilidad), de modo que una opción nueva es una entrada más:

| Id | Título | Respuesta |
|---|---|---|
| `owner:status` | Cómo va el mes | El resumen del mes en curso (`status_text`). |
| `owner:contact` | Contacto | El email del operador; solo aparece si `OWNER_SUPPORT_EMAIL` está definido. |
| `owner:reconnect` | Mi enlace | Un enlace nuevo por negocio del chat para conectar otro dispositivo; avisa si sustituirá al chat conectado. |

Con tres opciones o menos van como botones; de cuatro a diez, como lista (`menu_reply`, límites de [Packs](packs.md#limites-comunes-de-los-canales)). Un chat con varios negocios (solo demos) ve un bloque por negocio. Un negocio real solo responde si está `active` y sin degradar; uno de demo responde incluso en pausa (`_usable`).

Si el negocio del chat declara un catálogo de acciones acotadas (`Pack.owner_actions`,
siguiente sección), el menú añade una entrada por acción (id `act:<pack>:<action_id>`) y, si el
negocio tiene algún cambio vigente, la opción **«🗂️ Mis cambios»** (`menu.CHANGES_PAYLOAD`). Las
acciones repetidas entre varios negocios del mismo chat (dos `bus` conectados al mismo dueño,
p. ej.) se deduplican; si no caben con el resto del menú en una sola lista (10 filas), se reparten
en dos mensajes.

## Cambios acotados del dueño

Un pack puede declarar un **catálogo de acciones acotadas** (`Pack.owner_actions`,
`core/pack.py`) que el dueño aplica a su propio negocio desde el bot, sin pasar por el
operador ni por la biblioteca de datasets ([ADR-013](adr/ADR-013-biblioteca-de-conjuntos-de-datos.md)).
`bus` declara una (`packs/bus/owner_actions.py`), «Activar horario normal»: el dueño elige un día
festivo, con horario especial o sin servicio, y todas las líneas pasan a su horario normal
(`horario_normal`, ver [referencia de `bus`](../referencia/packs/bus.md#cambios-acotados-del-dueno)). La decisión,
y por qué el bot de dueños pasa a guardar estado entre turnos, está en
[ADR-036](adr/ADR-036-dialogo-con-estado-y-no-festivo.md).

```mermaid
flowchart LR
    subgraph WI["worker-inbound (fp_app, sin DB_OWNER_URL)"]
        DLG["owner/dialog.py<br/>motor de diálogo"] --> REQ["owner/requests.py<br/>enqueue_apply/enqueue_revert"]
        MENU["owner/menu.py<br/>«Mis cambios»"] --> REQ
    end
    REQ -->|inserta, fp_app| OCR[("owner_change_request<br/>sin RLS")]
    REQ -->|encola solo el id| Q(("cola owner_changes<br/>candado ownerchange:‹tenant›"))
    Q --> WO["worker-owner (fp_owner,<br/>sin egress ni edge)"]
    WO -->|lee por id| OCR
    WO --> ACT["owner/actions.py<br/>apply / revert"]
    ACT -->|import_dataset| DS[("dataset vigente del negocio")]
    ACT -->|registra| OBC[("owner_bounded_change<br/>sin RLS")]
```

### Acciones del pack y motor de diálogo

Cada `OwnerAction` (id, título, pasos en orden, función `apply` pura) declara sus pasos con los
tipos de `core/pack.py`: `OwnerActionTargetStep` (elegir un objetivo de una lista que resuelve el
pack, p. ej. un pueblo), `OwnerActionDateStep` (una fecha, validada en formato, dentro de la
vigencia del calendario del negocio y nunca pasada, C-02; el pack puede rechazar una fecha con su
motivo, `reject`, y el bot la vuelve a pedir), `OwnerActionTextStep` (un texto libre
corto, acotado a caracteres, nunca interpretado, C-01) y, siempre al final,
`OwnerActionConfirmStep`. El pack nunca ve `autobot/owner/` ni `tenancy.store`: solo recibe
`ctx.data` (lo que carga `load_data`) y devuelve qué escribir (`OwnerActionWrite`).

El motor de diálogo (`autobot/owner/dialog.py`) es genérico sobre esos tipos de paso: no importa
ningún pack. `owner_dialog_state` (modelo `OwnerDialogState`, sin RLS, una fila por `chat_id`)
guarda en qué paso va cada chat (`pack`, `action_id`, `step`, `collected`) con una caducidad de
20 minutos desde la última respuesta; `owner/inbox.py` consulta primero si hay un diálogo abierto
antes de tratar el mensaje como payload del menú. Cancelar a medias (un botón o escribir
«cancelar») y la expiración borran la fila y devuelven el menú normal sin error — el bot nunca se
queda callado en mitad de un paso (regla del bot). Si el chat sigue a más de un negocio, el
primer paso es elegir cuál.

### De la confirmación al dataset: `owner_changes` y `worker-owner`

Al confirmar (o al pulsar un cambio en «Mis cambios» para revertirlo), ni el motor de diálogo ni
el menú llaman a `autobot.owner.actions` ni abren la conexión `"owner"`: escriben una fila en
`owner_change_request` (sin RLS, `OwnerChangeRequest`, como `fp_app`) con los datos ya validados
y encolan en `owner_changes` un trabajo (`process_owner_change`) **cuyo único argumento es el id
de la petición** (regla de trabajos solo con ids) con un candado por negocio
(`ownerchange:<tenant_id>`); responden al dueño sin esperar a que se procese.

`worker-owner` es un quinto worker aislado que consume solo esa cola, con la conexión `"owner"`
(`fp_owner`) pero **sin red `egress` ni `edge`**: no llama a Meta, Google ni Telegram, y no es
alcanzable desde Internet. Lee la petición por su id y, para aplicar, **recalcula qué escribir**:
vuelve a llamar a la acción del catálogo del pack del negocio con lo que el dueño contestó
(objetivo, fecha y motivo) e ignora el dataset, la ruta, el contenido y el `special_id` que traiga
la fila, porque `fp_app` puede insertarla y aquí se escribe sin RLS. Si el negocio ya no tiene ese
pack o esa acción, o la acción la rechaza, la petición falla y el dueño recibe un aviso. Después
llama a `owner.actions.apply` o `revert`
(lectura-modificación-escritura del dataset vigente vía `import_dataset`, con concurrencia 1 y el
mismo candado por negocio, para que dos peticiones del mismo negocio nunca se pisen) y marca la
petición como `done` o `failed`. El cambio aplicado queda registrado en `owner_bounded_change`
(sin RLS, `OwnerBoundedChange`), que es lo que lista y permite revertir **«Mis cambios»** — una
petición todavía pendiente de `worker-owner` nunca sale listada, solo lo que ya se aplicó de
verdad. Decisión completa, alternativas y endurecimiento del contenedor en
[ADR-035](adr/ADR-035-worker-owner-y-cola-privilegiada.md).

## Menú de operador

En el chat de `OPS_TELEGRAM_CHAT_ID`, el bot responde aunque ese chat no esté vinculado a ningún negocio, con las opciones de `OPERATOR_MENU` (`autobot/owner/operator.py`, ids `ops:<nombre>`). Si el chat también es dueño de algún negocio, ve primero las de operador y después las de dueño (`menu.options`). Otro chat nunca las ve. La decisión está en [ADR-029](adr/ADR-029-menu-de-operador.md).

| Id | Título | Respuesta |
|---|---|---|
| `ops:status` | 🩺 Estado | «Todo en orden», «Hay avisos» o «Hay problemas»; servicios, disco, memoria, base de datos, último backup, limpieza nocturna, incidencias abiertas y negocios con problemas. |
| `ops:alerts` | 🚨 Incidencias | Las incidencias abiertas (las mismas que el panel), de la más grave y reciente a la menos, con desde cuándo y, si es un evento reabierto, «N nuevos desde tu revisión». |
| `ops:today` | 📊 Hoy | Recibidos, enviados, fallos y contactos nuevos desde las 00:00 de Madrid, en total y por negocio (las demos, juntas). |
| `ops:tenants` | 🏪 Clientes | Cada negocio real con su estado, salud y último mensaje, primero los que tienen problemas; las demos, en una línea. |
| `ops:backups` | 💾 Backups | Último backup, última vez que se caducaron copias y limpieza nocturna. |

La línea de la limpieza nocturna (en 🩺 Estado, 💾 Backups y el resumen diario) sale del último trabajo `retention_cleanup` de la cola: su estado y la hora de su último evento en `procrastinate_events`, porque Procrastinate encola las tareas periódicas sin `scheduled_at`. Dice «✅» o «❌ falló» con esa hora, «en curso», «sin pasadas todavía» si la cola no guarda ninguno, o «⚠️ sin pasar desde…» si está activada y la última pasada terminó hace más de 26 h (`CLEANUP_STALE` en `ops/report.py`).

Todo es de solo consulta y sin datos personales. `autobot/ops/report.py` lee el estado como datos, cada negocio dentro de su `tenant_tx` porque el bot corre en un worker como `fp_app`, y `autobot/ops/report_text.py` lo redacta. Las listas muestran como mucho 15 elementos. Una respuesta de más de 1.024 caracteres va como texto propio y el menú detrás, con «¿Algo más?».

**Resumen diario.** `ops_daily_summary` corre cada hora en el minuto 5 (`autobot/ops/daily.py`). La primera pasada desde las 09:00 de Madrid manda el Estado y las cifras de ayer, aunque no haya pasado nada. La clave `ops:daily:<fecha>` de la caché evita repetirlo en el mismo día. Si el envío seguro que no salió, lo intenta la hora siguiente; uno ambiguo no se repite.

## Resúmenes y avisos

Hay dos tipos de mensaje al dueño, ambos como filas de `Notification` entregadas por el trabajo `send_notification`.

### Avisos por evento

Un pack pide un aviso con la acción `NotifyOwner(kind, text, idem_key)`. El runtime (`_notify_owner` en `autobot/runtime/process.py`) lo encola solo si el tipo está en `owner.notify` del documento del negocio; si no, lo registra y nada más. Los tipos que puede emitir cada pack los declara `Pack.owner_notices` y un negocio nuevo nace con todos activados. `Notification` tiene clave de idempotencia (`idem_key`), de modo que repetir la acción no duplica el aviso.

### Resumen mensual y a demanda

`autobot/runtime/summary.py` genera el resumen con **dos periodos**, siempre en la zona horaria del negocio:

- **Automático**: el mes anterior completo. El periódico `dispatch_owner_summaries` corre cada hora y encola `send_owner_summary` para los negocios que tocan: `active`, sin degradar, con `owner.summary_monthly` y chat vinculado, a partir del día 1 a las 12:00 locales. Nunca se envía el resumen de un mes que terminó antes de crear el negocio (la fecha de creación sale del id, un UUIDv7): el primer resumen de un negocio nuevo es el de su primer mes completo; uno que existía y no tuvo actividad sí lo recibe, con ceros. Un envío perdido se recupera cualquier día posterior del mes, y la clave `summary:<tenant>:<año-mes>` impide duplicados.
- **A demanda** (opción «Cómo va el mes»): desde el día 1 a las 00:00 hasta ahora.

Cada resumen mezcla métricas de la plataforma (clientes atendidos, mensajes enviados, coste aproximado de WhatsApp si aplica) con las líneas del pack (`Pack.summary`, que devuelve `SummaryLine`; los totales de `RecordMetric` llegan como `recorded`). El gancho del pack se ejecuta con ninguna transacción abierta, porque `salon` llama a Calendar desde él. Si el gancho falla, el automático lanza `TransientError` para que la cola reintente: enviar un resumen sin citas sería engañoso.

### Entrega

`send_notification` (`autobot/runtime/notifications.py`) reclama la fila como `failed` **antes** de llamar a Telegram y solo la pasa a `sent` o la devuelve a `pending` (si el proveedor pide esperar) después. Antes de reclamarla pide un hueco a un limitador en memoria (`autobot/runtime/ratelimit.py`): 25 mensajes por segundo para todo el bot y uno por segundo por chat de dueño, por debajo de los límites de Telegram (unos 30/s por bot y 1/s por chat). Sin hueco no se llama a Telegram: el aviso sigue `pending` y el trabajo se aplaza hasta el hueco (una espera de 1 s o menos se duerme en el propio hilo). El limitador es **por proceso**: vale mientras haya un solo proceso `worker-outbound`; uno compartido es trabajo futuro ([Capacidad y crecimiento](capacidad-y-crecimiento.md)). Los avisos reintentan por tiempo ([ADR-024](adr/ADR-024-envio-saliente-por-caducidad.md#avisos-al-dueno)): un 429 respeta su `retry_after` y no consume intentos, un fallo de red reintenta con retroceso y jitter (tope 300 s), y un aviso de más de 2 h (`NOTICE_TTL`) pasa a `expired` sin enviarse ni disculpa. Un resultado ambiguo (5xx o tiempo agotado) se queda en `failed`: un aviso no tiene estado `unknown` y no se reenvía a ciegas. Un aviso del que no hay chat vinculado o bot configurado solo se registra. `owner.notify` filtra los avisos por evento; el resumen tiene su propio interruptor (`owner.summary_monthly`).

Un aviso fallido o caducado, con bot y chat configurados, es un caso de la incidencia `notification_failed`, un evento que se cierra con «Lo he revisado» ([alertas](../referencia/alertas.md)).

## Dónde está el código

- `apps/backend/src/autobot/owner/`: `views.py`, `inbox.py`, `links.py`, `invites.py`, `menu.py`, `texts.py`, `options.py`, `dialog.py` (motor de diálogo), `requests.py` (encolado sin privilegios), `actions.py` (escritura y registro, con la conexión `"owner"`), `worker.py` (`process_request`, llamado por `worker-owner`).
- `apps/backend/src/packs/bus/owner_actions.py`: catálogo de acciones acotadas de `bus`.
- `apps/backend/src/autobot/runtime/notifications.py` (`send_notification`, `bot_secrets`, `deliver`) y `summary.py`.
- `apps/backend/src/autobot/runtime/models.py` (`OwnerLink`, `OwnerEvent`, `OwnerDialogState`, `OwnerChangeRequest`, `Notification`); `autobot/tenancy/models.py` (`OwnerBoundedChange`).
- `apps/backend/src/autobot/management/commands/owner_invite.py`, `owner_unlink.py`, `telegram_set_webhook.py`.
- `deploy/compose/compose*.yaml` (`worker-owner`); `runtime/jobs.py` (`OWNER_CHANGES`, `PROCESS_OWNER_CHANGE`).
- Tests: `apps/backend/tests/platform/owner/test_owner_bot.py`, `test_owner_dialog.py`, `test_mis_cambios.py`, `test_worker_owner.py`, `runtime/test_summary.py`, `runtime/test_notifications.py`.

## Relacionado

- [ADR-007: bot de dueños](adr/ADR-007-bot-de-duenos.md), [ADR-036: diálogo con estado y `horario_normal`](adr/ADR-036-dialogo-con-estado-y-no-festivo.md) y [ADR-035: `worker-owner` y cola privilegiada](adr/ADR-035-worker-owner-y-cola-privilegiada.md).
- [Packs](packs.md): `NotifyOwner`, `OwnerNotice`, `SummaryLine`, `OwnerAction`.
- [Referencia de `bus`](../referencia/packs/bus.md): la acción acotada del pack y `horario_normal`.
- [Cola y workers](cola-y-workers.md) y [Efectos e idempotencia](efectos-e-idempotencia.md): por qué se marca antes de enviar.
- [Rotar secretos](../procedimientos/rotar-secretos.md): secretos del bot de avisos.
