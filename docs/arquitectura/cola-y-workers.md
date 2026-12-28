# Cola y workers

La plataforma reparte su trabajo asíncrono con Procrastinate, una cola que vive en la misma base de datos PostgreSQL. Esta página explica las colas, qué worker escucha cuál, cómo se garantiza el orden por contacto, qué se reintenta y qué no, y cómo vigila la plataforma que nada se quede atascado. Léela para entender cómo se procesan los mensajes en segundo plano o para diagnosticar una cola acumulada (el procedimiento paso a paso está en [cola y latido](../incidencias/cola-y-latido.md)).

## Por qué una cola en PostgreSQL

El webhook debe contestar rápido y no puede llamar a Meta, Google ni Telegram. Por eso solo guarda y encola; el resto lo hace un worker. Procrastinate guarda los trabajos en `procrastinate_jobs`, así que **un trabajo puede insertarse en la misma transacción que la fila que procesa**: aparece con el commit y desaparece con un rollback. No hay broker aparte que sincronizar. Ver la decisión en [ADR-001](adr/ADR-001-monolito-modular.md) y [ADR-004](adr/ADR-004-entrada-idempotente.md).

```mermaid
sequenceDiagram
    participant W as web
    participant DB as PostgreSQL
    participant K as worker
    W->>DB: BEGIN
    W->>DB: INSERT inbound_event
    W->>DB: INSERT procrastinate_jobs (status todo)
    W->>DB: COMMIT → NOTIFY
    DB-->>K: LISTEN: hay trabajo
    K->>DB: SELECT … FOR UPDATE SKIP LOCKED → doing
    K->>K: ejecuta la tarea (solo ids)
    K->>DB: succeeded / failed / reprogramado
```

Si el `COMMIT` falla, no existe ni la fila ni el trabajo: no hay mensajes huérfanos ni trabajos fantasma.

## Colas y trabajos

Los trabajos se declaran todos en `apps/backend/src/autobot/runtime/jobs.py` (Procrastinate descubre ese módulo con `PROCRASTINATE_AUTODISCOVER_MODULE_NAME = "runtime.jobs"`). Hay seis colas, para ver de un vistazo qué se atasca:

| Cola | Trabajos | Candado |
|---|---|---|
| `inbound` | `process_event` (packs sin llamadas externas), `apply_status`, `route_demo_event`, `handle_owner_event` | `conv:<h>`, ninguno, `demo:<h>`, `ownerchat:<h>` |
| `inbound_ext` | `process_event` y `continue_event` de los packs que llaman a Google Calendar (`needs_calendar`, como `salon`) | `conv:<h>` |
| `outbound` | `send_message`, `send_notification` | `out:<h>` (respuestas), `outp:<h>` (proactivos), `owner:<id del negocio>` |
| `periodic` | `dispatch_periodic`, `run_periodic`, `retry_stalled_jobs`, `retention_cleanup`, `jobs_cleanup`, `reconcile_unknown`, `dispatch_owner_summaries`, `send_owner_summary`, `ops_daily_summary` | `queueing_lock` en la mayoría (ver abajo) |
| `ops` | `ops_check` | `ops_check` |
| `owner_changes` | `process_owner_change`, solo para `worker-owner` ([ADR-035](adr/ADR-035-worker-owner-y-cola-privilegiada.md)) | `ownerchange:<tenant_id>` |

Quién los encola y con qué argumentos:

- `process_event` / `apply_status`: `runtime/inbound.py`, al guardar un evento entrante, y `runtime/sweeps.py` al reencolar. La cola de `process_event` la decide un único helper, `process_event_queue` (`jobs.py`): `inbound_ext` si el pack del negocio necesita Calendar, `inbound` si no. Un contacto es de un solo negocio, así que sus mensajes caen siempre en la misma cola y el candado `conv:<h>` conserva el orden.
- `send_message`: `runtime/outbound.py` (`defer_sends`), `runtime/sweeps.py` y `ops/actions.py` (`resend`).
- `send_notification`: `runtime/process.py` (acción `NotifyOwner`) y `runtime/summary.py`.
- `dispatch_periodic` / `run_periodic`: ver [Tareas periódicas](#tareas-periodicas).

### Los trabajos reciben solo ids

Regla de `AGENTS.md`: **argumentos, candados y logs llevan ids, nunca teléfonos, ids de usuario ni datos personales**. La tabla de trabajos no tiene RLS y la lee quien pueda leer esa tabla, así que un trabajo lleva `tenant_id` y `event_id` / `outbound_id` / `notification_id`; el worker recarga lo que necesita de la base con `tenant_tx`. Los argumentos de `process_event` son solo `(tenant_id, event_id)`; los de `send_message`, `(tenant_id, outbound_id)`.

## Encolar dentro de la transacción

`procrastinate worker` sustituye el conector global por un pool propio. Si un trabajo encolase otro con ese pool, el nuevo trabajo se insertaría **fuera** de la `tenant_tx` en curso: podría arrancar antes de que se confirmase la fila que necesita (un `send_message` que «no encuentra el mensaje») y sobreviviría a un rollback.

Por eso todo el código síncrono encola con `enqueue` (`apps/backend/src/autobot/runtime/queue.py`), que usa una `App` de Procrastinate aparte, ligada a un `DjangoConnector`: inserta por la conexión de Django del hilo, la misma de la transacción abierta. El `NOTIFY` de Procrastinate se entrega al confirmar, como siempre. Las tareas se referencian por **nombre** (constantes en `jobs.py`), para que quien encola no importe el módulo de trabajos.

`enqueue` admite `lock`, `queueing_lock` y `schedule_in`. Si `queueing_lock` ya está tomado lanza `AlreadyEnqueued`; el intento corre en un savepoint para no abortar la transacción de quien llama.

## Qué worker escucha qué

Se despliegan cinco workers (`deploy/compose/compose.yaml`), cada uno con su concurrencia ([ADR-023](adr/ADR-023-colas-aisladas-y-degradacion.md); `worker-owner`, [ADR-035](adr/ADR-035-worker-owner-y-cola-privilegiada.md)):

```mermaid
flowchart LR
    subgraph Q["colas (procrastinate_jobs)"]
        QI[inbound]
        QE[inbound_ext]
        QP[periodic]
        QO[ops]
        QS[outbound]
        QW[owner_changes]
    end
    QI --> WI["worker-inbound · 4 huecos<br/>bus, demo, dueños, estados"]
    QE --> WC["worker-calendar · 8 huecos<br/>salon → Google Calendar"]
    QP --> WP["worker-periodic · 2 huecos<br/>cron, barridas, salud"]
    QO --> WP
    QS --> WO["worker-outbound · 8 huecos<br/>solo envía"]
    QW --> WOW["worker-owner · 1 hueco<br/>fp_owner, sin egress ni edge"]
    WC -.lento.-> G[(Google)]
    WO -.-> M[(Meta / Telegram)]
```

Cada worker es un proceso aparte: si Google va lento, solo se llenan los huecos de `worker-calendar`.

| Servicio | Colas | Concurrencia | Para qué |
|---|---|---|---|
| `worker-inbound` | `inbound` | 4 | Conversaciones de los packs sin llamadas externas (`bus`), selector del bot de demo, chat de dueños y estados de entrega. |
| `worker-calendar` | `inbound_ext` | 8 | Conversaciones de los packs que llaman a Google Calendar (`salon`). |
| `worker-periodic` | `periodic`, `ops` | 2 | Tareas periódicas de plataforma y de los packs (también las que llaman a Calendar, como la barrida del calendario), `retry_stalled_jobs`, resúmenes. |
| `worker-outbound` | `outbound` | 8 | Solo envía. |
| `worker-owner` | `owner_changes` | 1 | Escribe los cambios acotados del dueño (`process_owner_change`) con la conexión privilegiada `"owner"`; sin red `egress` ni `edge` (no llama a Meta, Google ni Telegram, y no es alcanzable desde Internet). |

Cada grupo de huecos es un proceso aparte, así que **un servicio externo lento solo retiene sus propios huecos**: una caída de Google Calendar no frena los envíos, ni las conversaciones de `bus`, ni las tareas periódicas que no dependen de ella. `ops` solo la escucha `worker-periodic`: las comprobaciones de salud de `ops_check` llaman a Meta, Telegram y Google una tras otra y no deben ocupar nunca un hueco que envía o responde (con 700 negocios, la primera ejecución en frío tardó 581 s sobre un hueco de `worker-outbound`). Si `worker-periodic` se cae, `ops_check` no avisa de ello: lo detecta el latido externo (Healthchecks) al dejar de recibirlo. Con Google lento, el límite de un mensaje es de unos 8 s de hueco (ver [Calendar lento o caído](#calendar-lento-o-caido)), no del minuto que llegaba a retener antes.

Los tres workers que contestan (`inbound`, `inbound_ext` y `outbound`) sondean la cola cada 0,5 s (`--fetch-job-polling-interval 0.5`; el periódico, cada 5 s por defecto). Al acabar un trabajo con `lock` nadie avisa de que el siguiente del mismo candado ya puede salir, porque el aviso de Procrastinate llegó cuando se encoló y entonces estaba bloqueado: lo encuentra el sondeo. Con el valor por defecto, los mensajes seguidos de un contacto esperaban unos 5 s cada uno. Coste medido en reposo en un equipo local: los tres workers y PostgreSQL pasan, en conjunto, de un 1,2 % a un 2,6 % de un núcleo.

Parada ordenada: ante `SIGTERM` el worker deja de tomar trabajos y deja terminar los que corren hasta 50 s (`--shutdown-graceful-timeout 50`), dentro de los 60 s de `stop_grace_period` antes de que Docker lo mate. Un trabajo cortado se reintenta porque todos son idempotentes. En local, `deploy/compose/compose.local.yaml` envuelve el mismo comando con un recargador (`deploy/compose/dev-worker.py`).

Los trabajos síncronos corren en el pool de hilos por defecto de asyncio, que con `min(32, CPU + 4)` hilos limitaría a 6 los huecos de un worker de concurrencia 8 en una VPS de 2 vCPU. Por eso `compose.prod.yaml` fija `PYTHON_CPU_COUNT` en cada worker.

!!! note "Cada trabajo cierra sus conexiones"
    Los trabajos síncronos corren en hilos del worker. Cada uno llama a `close_old_connections()` al empezar y al acabar: Django cierra solo la conexión caducada o rota, y con `DB_CONN_MAX_AGE=60` (producción: `worker-inbound`, `worker-calendar` y `worker-outbound`) la que sigue buena se reutiliza en el trabajo siguiente del mismo hilo, sin reconectar cada vez. Si PostgreSQL se reinicia, la comprobación de salud (`conn_health_checks`) descarta la conexión muerta antes de la primera consulta del trabajo siguiente. `worker-periodic` se queda en 0.

## Candados: orden por contacto

Un candado de Procrastinate (`lock=`) garantiza que **no corren dos trabajos con el mismo candado a la vez, y que se ejecutan por orden de creación**. La plataforma lo usa para que los mensajes de una persona se procesen y se envíen uno a uno y en orden:

- `conv:<h>`: los mensajes entrantes de un contacto.
- `out:<h>`: las respuestas a un contacto (el mismo `<h>`). Un `send_message` que se reintenta conserva su sitio: es el trabajo más antiguo con ese candado.
- `outp:<h>`: los envíos proactivos a ese contacto (recordatorios y confirmaciones). Separado de `out:<h>` para que un recordatorio atascado no bloquee una respuesta; a cambio, entre una respuesta y un recordatorio no hay orden garantizado ([ADR-024](adr/ADR-024-envio-saliente-por-caducidad.md)).
- `owner:<tenant_id>`: los avisos al dueño de un negocio.
- `demo:<h>` y `ownerchat:<h>`: las personas del bot de demo y los chats del bot de dueños (ver [bot de demo](bot-de-demo.md), [bot de dueños](bot-de-duenos.md)).
- `ops_check`: una sola ejecución a la vez.

### Nunca con datos personales

La tabla de trabajos no tiene RLS, y un teléfono o un id de Telegram tiene poca entropía: un sha256 simple se rompería con un diccionario. `apps/backend/src/autobot/runtime/locks.py` construye cada candado con un **HMAC-SHA256** y una clave de la plataforma derivada de `SECRET_KEY` (`_hash`, 16 primeros caracteres hexadecimales) sobre negocio, canal e id. Es estable entre procesos (web y workers) mientras `SECRET_KEY` no cambie. Si se rota, solo cambian los candados de los trabajos encolados después: durante un rato, los trabajos viejos y nuevos de un mismo contacto podrían no excluirse.

Hay otro tipo de candado que no es de la cola: `ctx.lock(key)` de los packs, un candado consultivo de sesión de PostgreSQL (ver [vida de un mensaje](vida-de-un-mensaje.md#4-el-contexto-del-pack)). Protege recursos externos (por ejemplo un día del calendario), no el orden de la cola.

### Candados de espera (`queueing_lock`)

Distinto del anterior: un `queueing_lock` impide que haya **dos trabajos pendientes** con esa clave. Lo usan las tareas periódicas (`periodic:<negocio>:<nombre>`, `summary:<negocio>`, `ops_check`, `retention_cleanup`, `jobs_cleanup`, `dispatch_owner_summaries`, `retry_stalled_jobs`): si la anterior sigue sin ejecutarse, la nueva no se apila.

## Tareas periódicas

Procrastinate dispara sus tareas periódicas por cron (UTC) y cada instante programado se encola una sola vez.

**Plataforma** (declaradas en `jobs.py` con `@app.periodic`):

| Tarea | Cron | Qué hace |
|---|---|---|
| `ops_check` | cada 5 min | Barridas, alertas, muestra del sistema y latido (ver abajo). Cola `ops`. |
| `retry_stalled_jobs` | cada minuto | Rescata trabajos cuyo worker murió y los que llevan «en curso» más de lo que puede durar uno de su cola. |
| `retention_cleanup` | 03:00 | Retención de datos de clientes (gobernada por `RETENTION_CLEANUP_ENABLED`). |
| `reconcile_unknown` | cada 5 min | Reenvía una vez los `unknown` de más de 10 minutos sin evidencia cuya clase admite duplicados, deja para la siguiente pasada los que ya tienen su estado de entrega guardado y sin aplicar, caduca los que pasaron `expires_at` o ya tienen detrás una respuesta posterior enviada al contacto, y los avisos `held` viejos ([ADR-026](adr/ADR-026-conciliacion-de-envios-ambiguos.md)). |
| `jobs_cleanup` | 03:30 | Purga los trabajos terminados de más de 30 días de `procrastinate_jobs`/`procrastinate_events`; no depende de `RETENTION_CLEANUP_ENABLED` porque solo guardan ids. |
| `dispatch_owner_summaries` | cada hora | Resumen mensual a los dueños; solo actúa en el día 1 de cada negocio pasado el mediodía local (`>=`, para recuperar un envío si el worker estaba caído). Lee los chats vinculados con una consulta y, cuando `Notification` ya prueba que el resumen del mes existe, lo anota en la caché (`summary_done:<negocio>:<año-mes>`, 45 días) para no abrir una transacción por negocio y hora; `Notification` sigue siendo la verdad: con la caché vacía solo vuelve a mirarla. |
| `ops_daily_summary` | cada hora, minuto 5 | Resumen diario al chat de operación; solo envía una vez al día, en la primera pasada desde las 09:00 de Madrid ([ADR-029](adr/ADR-029-menu-de-operador.md)). |

**De los packs.** Cada `Periodic` de un pack (ver [packs](packs.md)) se registra como una tarea `dispatch_periodic` con `periodic_id = <pack>:<nombre>`; `cron_for` convierte su `every_min` a cron (divisor de 60 minutos, divisor de 24 horas, o una vez al día). Al dispararse, `dispatch` (`apps/backend/src/autobot/runtime/periodic.py`) encola un `run_periodic(tenant_id, name, scheduled_at)` por cada negocio activo del pack, con un `queueing_lock` por negocio y nombre y un desfase estable por negocio dentro del periodo (para que no llamen todos a Calendar en el mismo instante). `run_periodic` construye un contexto sin contacto, ejecuta el manejador **sin transacción** y aplica sus acciones en una. Una ejecución con más retraso que `max_delay_min` se descarta y se registra. Solo corre en canales elegibles: un negocio en alta, pausado o degradado no recibe trabajo periódico en su canal principal.

## Reintentos

Los trabajos reintentan solo lo que probablemente se arregla solo (`RETRYABLE` en `jobs.py`):

- `TransientError`: un proveedor que puede contestar después.
- Errores de base de datos de conexión o concurrencia: `OperationalError` e `InterfaceError`, de Django o de psycopg (conexión perdida, `lock_not_available`, deadlock, fallo de serialización).

**Nunca** `DataError`, `IntegrityError` ni `ProgrammingError`: son fallos de programación y un reintento fallaría igual.

| Trabajo | Estrategia |
|---|---|
| `process_event` en `inbound`, `apply_status`, `route_demo_event`, `handle_owner_event` | 3 reintentos, espera exponencial (2, 4 y 8 s). `is_last_attempt` avisa a `process_event` del último intento, que contesta en lugar de reintentar. |
| `process_event` en `inbound_ext` | 1 reintento (2 s): el cliente de Calendar ya intenta dos veces y un hueco retenido durante más rondas es lo que dejaba sin servicio a los demás. Su último intento contesta con el texto de servicio degradado (ver abajo). Los errores de base de datos (`OperationalError`, `InterfaceError`) tienen su propio retroceso más largo, 3 reintentos tras 5, 15 y 40 s (`INBOUND_EXT_DB_WAITS_S`, cerca de un minuto), para que un corte breve de la base no agote el reintento y deje el mensaje esperando a la barrida (más de 5 minutos); mientras esperan, el trabajo está en `todo` y no ocupa hueco. |
| `send_message` | `SendRetryStrategy`: un `SendRetry` (el proveedor dijo «luego», o no hubo conexión) se reintenta siempre, sin tope de intentos, con el `retry_after` del proveedor o un retroceso exponencial con jitter de hasta 300 s; el mensaje caduca por su `expires_at` (30 min una respuesta, hasta 24 h un recordatorio). Los errores de base de datos, 5 reintentos. Ver [efectos e idempotencia](efectos-e-idempotencia.md#reintentos-que-si-son-seguros). |
| `send_notification` | `NotificationRetryStrategy`: `SendRetry` sin tope de intentos (el aviso caduca a las 2 h, `NOTICE_TTL`; espera del limitador, `retry_after` del proveedor o retroceso con jitter hasta 300 s) y errores de base de datos con 5 intentos. Antes del envío, un limitador en memoria (25 mensajes/s del bot y 1/s por chat del dueño, `runtime/ratelimit.py`) aplaza el aviso sin llamar a Telegram. |
| `run_periodic` | 2 intentos, con un minuto de espera, para sobrevivir a una caída breve de Calendar. |
| `send_owner_summary` | 3 intentos, 5 minutos de espera. |

Si persistir la respuesta falla de forma determinista (por ejemplo `LimitError`), no se reintenta: el contacto recibe el texto de recuperación y el evento queda `failed`.

### Calendar lento o caído

Las medidas del [ADR-023](adr/ADR-023-colas-aisladas-y-degradacion.md) acotan lo que un Google degradado cuesta (`apps/backend/src/integrations/google_calendar/`, sin importar Django):

- **Cliente**: timeout de 2,5 s y 2 intentos con pausa corta y jitter. Los errores de cuota (`quotaExceeded`, `rateLimitExceeded`, 429) no se reintentan dentro del cliente.
- **Presupuesto por mensaje**: `runtime/process.py` abre `time_budget(8 s)` alrededor del pack; el cliente no empieza un intento sin tiempo y recorta su timeout a lo que queda.
- **Cortacircuitos por proceso** (`breaker.py`): se abre tras 5 fallos seguidos, o con al menos la mitad de las llamadas de 30 s fallidas o más lentas de 1,5 s (mínimo 10 llamadas). Abierto, falla al instante con el mismo `TransientError`; cada 8 s deja pasar una llamada de prueba.
- **Candado del día**: el tiempo que un trabajo espera el candado `cal:<día>` (hasta `LOCK_TIMEOUT_S`, 10 s) no se descuenta del presupuesto de 8 s de Google (`credit_budget`): la espera es de otros clientes, no de Google. Si aun así se agota, el último intento cae en el seguimiento de abajo.
- **Seguimiento (`continue_event`)**: si el pack no sabe si lo que hizo fuera ocurrió, devuelve `ContinueLater` en lugar de dejar escapar el error ([ADR-033](adr/ADR-033-seguir-mas-tarde-lo-que-no-se-sabe-si-ocurrio.md)). Un trabajo programado (10, 30, 60, 120, 180 y 200 s tras la ejecución anterior; mientras espera no ocupa hueco) repite el mensaje con el mismo id de evento, bajo el candado `conv:<h>`. Lleva solo ids, reintenta los errores de base de datos como `inbound`, y si se pierde lo reencola la barrida de `ops_check` (`continuation_requeued`).
- **Respuesta degradada**: en el último intento, un `TransientError` del pack responde con `DEGRADED_TEXT` (`core/conversation.py`) y **conserva el estado de la conversación**, en lugar de reiniciarla con el texto de recuperación. El evento queda `failed` y las señales de error de Calendar (`ops/state.py`) cuentan igual.

### Vida de un trabajo

```mermaid
stateDiagram-v2
    [*] --> todo: enqueue (en la transacción)
    todo --> doing: un worker lo toma
    doing --> succeeded
    doing --> todo: error reintentable (con espera)
    doing --> failed: agota reintentos o error de programación
    doing --> todo: worker muerto, 30 s sin latido (retry_stalled_jobs)
    doing --> todo: demasiado tiempo en curso con el worker vivo (retry_stalled_jobs)
    doing --> failed: muerto 3 veces (STALLED_MAX_ATTEMPTS)
    failed --> todo: «Reintentar» de una persona (nunca envíos)
```

**Trabajos fallidos.** Un trabajo que agota sus reintentos queda `failed` y `ops_check` abre la incidencia `failed_job:<tarea>` ([ADR-031](adr/ADR-031-incidencias-como-bandeja.md)). Reintentarlo es una decisión humana (`retry_job` en `autobot/ops/actions.py`, desde el panel o con `job_retry <id>`), auditada, y **nunca** para `send_message` ni `send_notification`: un envío no se reencola a ciegas, se resuelve con [envíos unknown](../incidencias/envios-unknown.md).

**Trabajos de un worker que murió.** Un trabajo `doing` cuyo worker murió conserva su candado y bloquearía al contacto para siempre. `retry_stalled_jobs` (cada minuto, con prioridad alta) devuelve a `todo` los que llevan 30 s sin latido; es seguro porque todo es idempotente, y un `send_message` cortado en `sending` termina `unknown`. Tras 3 rescates el trabajo se marca `failed` (un mensaje que mata al worker entraría en bucle) y, si era un `process_event`, el contacto recibe el texto de recuperación. Si el rescate choca con otro trabajo del mismo `queueing_lock`, se cierra como `aborted`, que no abre incidencia.

**Trabajos que no consiguen cerrarse.** Al acabar un trabajo, el worker de Procrastinate guarda su estado final (`finish_job`, o `retry_job` si lo reprograma) y no lo reintenta: si esa consulta falla (`lock_timeout`, conexión perdida), el trabajo quedaba `doing` con su worker vivo, y como el rescate de arriba solo mira workers sin latido, el candado no se liberaba nunca. `apps/backend/src/autobot/runtime/job_close.py` (se instala en `worker_pool.configure`) envuelve esas dos órdenes del worker y las repite ante un error de base de datos (esperas de 0,5 a 12 s, unos 30 s como máximo en total). Antes de cada reintento lee el trabajo: si ya no es la ejecución que tenía el worker (otro estado u otros `attempts`), la primera orden sí se aplicó y solo se perdió la respuesta, y no se hace nada más (repetir `retry_job` encolaría de nuevo un trabajo que quizá ya corre). No afecta al panel ni a `retry_stalled_jobs`, que usan otras llamadas. Si la base de datos no vuelve en esos 30 s, el error sale como antes. No sabe de la parada ordenada: un cierre que reintenta durante ella puede pasar de los 50 s, y entonces Docker mata el proceso y el trabajo lo rescata el latido.

**Trabajos «en curso» de más.** Red de seguridad para lo anterior y para un trabajo colgado: `retry_stalled_jobs` también devuelve a `todo` los `doing` cuyo último inicio es más antiguo que `STALLED_RUNNING_S` para su cola (`inbound`, `inbound_ext` y `outbound` 20 min; `ops` 30 min; `periodic` 2 h), aunque su worker lata. Los plazos salen de las esperas máximas del código (candado de conversación 10 s, presupuesto de Calendar 8 s, 10 s por llamada a un proveedor) con mucho margen, y quedan por encima de los umbrales con que `ops_check` avisa de un trabajo en curso (15 min, 1 h en `periodic`), así que primero avisa y luego rescata. Un `send_message` ya `sent` que se rescata vuelve a pasar por `send_message` y no reenvía; el tope `STALLED_MAX_ATTEMPTS`, las exenciones de los envíos y el `queueing_lock` se aplican igual. Se usa `get_stalled_jobs(nb_seconds=…)`, declarado obsoleto en Procrastinate 3 (el proyecto fija `<4`); el test de extremo a extremo lo ejecuta contra la base real para que una subida que lo quite falle.

## Conexiones del worker

El `procrastinate worker` crea un pool psycopg propio, fuera del control de `CONN_MAX_AGE` de Django. `apps/backend/src/autobot/runtime/worker_pool.py` (`configure`, enganchado con `PROCRASTINATE_ON_APP_READY`) lo acota con `WORKER_DB_POOL_MIN` y `WORKER_DB_POOL_MAX` (1 y 6 por defecto: la conexión de `LISTEN`, la de recoger trabajos, el latido y el cierre de los trabajos), de modo que se sabe cuántas conexiones consume cada worker. `compose.prod.yaml` lo fija por servicio (8, 10, 6 y 10 para `worker-inbound`, `worker-calendar`, `worker-periodic` y `worker-outbound`), y cada hilo del pool de asyncio (`min(32, PYTHON_CPU_COUNT + 4)`: 8, 10 y 10 en los tres workers con conexión persistente, 2 en `worker-periodic`) puede conservar una conexión de Django: con eso el peor caso ronda las 110 conexiones, contados los refrescadores del registro, y `max_connections` de PostgreSQL es 200 (el desglose está comentado en `compose.prod.yaml`). Ver [variables de entorno](../referencia/variables-entorno.md).

## Cortacircuitos del proveedor

`worker-outbound` lleva en memoria un cortacircuitos por proveedor, WhatsApp y Telegram (`apps/backend/src/autobot/runtime/breaker.py`, instancia `BREAKER` en `runtime/outbound.py`). Se abre tras 5 fallos de transporte seguidos (5xx, red, tiempo agotado; no 4xx ni autenticación) de **al menos 2 negocios distintos**. Abierto, `send_message` no llama al proveedor: aplaza el mensaje, y como mucho una vez cada 60 s uno de ellos ejecuta una sonda de solo lectura (`adapter.probe()`: `GET` del nodo del número en WhatsApp, `getMe` en Telegram); si responde, se cierra. Al abrirse y cerrarse escribe una señal en la caché de base de datos (`ops/state.py`), de la que `ops_check` deriva **una** alerta `provider_outage` ([alertas](../referencia/alertas.md)). Un reinicio del worker lo deja cerrado. Al recuperarse el proveedor los mensajes en espera no salen todos juntos: cada uno espera hasta la siguiente sonda más un azar (respuestas 0-30 s, recordatorios y demás 15-90 s) y los `send_message` se encolan con prioridad de Procrastinate (respuestas 10, recordatorios 0), de modo que una respuesta nunca espera detrás de un recordatorio y un atasco de WhatsApp retrasa lo mínimo a Telegram. Decisión en [ADR-024](adr/ADR-024-envio-saliente-por-caducidad.md).

```mermaid
stateDiagram-v2
    [*] --> cerrado
    cerrado --> abierto: 5 fallos de transporte seguidos, de 2 negocios o más
    abierto --> abierto: los envíos se aplazan sin llamar
    abierto --> cerrado: responde la sonda de solo lectura (cada 60 s)
```

## Barridas de `ops_check`

Aunque encolar en la transacción hace que no deba existir una fila sin trabajo, `ops_check` mira cada cinco minutos si algo se ha quedado atascado (`apps/backend/src/autobot/runtime/sweeps.py`). Solo cuenta lo que no tiene trabajo vivo (`todo` o `doing`) y procesa como máximo 200 filas por negocio y pasada. Cada pasada lee los trabajos vivos de todos los negocios con **una** consulta, y cada negocio se comprueba en **una** transacción (`tenant_tx`) con sus tres barridas en savepoints: si una falla, se deshace y se registra sin parar las demás ni el resto de la comprobación. Esa lectura se hace antes que las filas, así que un trabajo encolado entremedias no está en ella: antes de reencolar una fila, el barrido vuelve a mirar solo esos candidatos y no la reencola dos veces. Los snapshots de salud, las señales de los canales y los chats de dueño vinculados también se leen una vez por pasada, no por negocio.

| Qué | Umbral | Acción |
|---|---|---|
| Envío `sending` | más de 10 min | Pasa a `unknown`; nunca se reenvía solo. |
| Envío `pending` | más de 10 min, menos de 24 h | Se reencola `send_message` (con su candado `out:` u `outp:`). Si ya caducó, ese run lo deja `expired`. |
| Envío `pending` | más de 24 h | Se cuenta como atascado; decide una persona. |
| Evento entrante `pending` | más de 5 min | Alerta `inbound_stuck` (🔴); se reencola si tiene menos de 1 hora (el límite evita un bucle con un evento que fallara siempre). |

Estas consultas, y las de los casos de `ops/cases.py` (envíos `failed`, avisos `failed`/`expired` y `held`), recorrerían todo el historial del negocio con los índices de retención, así que tienen los suyos, parciales por estado: `outbound_live_idx` (`pending` y `sending`), `inbound_pending_idx`, `outbound_failed_idx` y `notification_lost_idx` (estos dos sobre `COALESCE(failed_at, created_at)`, el instante del caso) y `notification_held_idx`. `outbound_pending_idx` sigue existiendo aunque `outbound_live_idx` lo cubre: la versión anterior aún lo usa, y se retirará en una migración posterior. Un test (`tests/platform/runtime/test_indices_barridos.py`) comprueba con `EXPLAIN` que cada consulta puede usar el suyo.

Si `send_message` o `send_notification` no encuentran su fila, lo registran con `log.error` (solo ids). Además, `ops_check` cuenta los avisos al dueño en `failed` o `expired` posteriores a la marca de revisión (`notification_failed`, un evento: un aviso ambiguo no se reenvía), avisa del disco al 80 % (🟠) y al 95 % (🔴, `disk_critical`) y, si está configurado, envía el latido a `HEALTHCHECKS_PING_URL`. Si una comprobación global falla, **no** se envía latido: una ausencia de latido es la señal de que algo va mal.

### Incidencias persistidas

`ops_check` evalúa la cola, los negocios, los bots y, en producción, los contenedores (`apps/backend/src/autobot/ops/containers.py`), sin enviar nada por sí mismo (`collect()`). Luego `sync_alerts()` (`apps/backend/src/autobot/ops/check.py`):

- Guarda cada hallazgo en `ops_alert`, con contador de repeticiones, severidad y casos (`send_ops_alert`, `apps/backend/src/autobot/runtime/notifications.py`). Solo una 🔴 o 🟠 que se abre avisa por Telegram; no se repite mientras siga abierta.
- **Cierra sola** (`resolved_by="auto"`) cualquier **condición** abierta que ya no aparezca entre los hallazgos. Los **eventos** (`failed_job:<tarea>`, `outbound_rejected:<clase>`, `deploy_rollback`…) siguen abiertos hasta que una persona los revisa desde el panel.
- Cuando se cierra sola una condición crítica, el bot de avisos manda un «Resuelta: …» al chat de operación; las que no son críticas, o los eventos revisados, no mandan ese segundo mensaje.
- Reintenta, como mucho una vez por hora, los avisos que no llegaron a Telegram.

El historial resuelto se purga junto con `audit_event` a los 12 meses mediante `purge_platform_history`, una función `SECURITY DEFINER` (el rol `fp_app` no tiene `DELETE` sobre esas tablas). Qué significa cada alerta: [alertas](../referencia/alertas.md). Cómo se ve todo en el panel: [observabilidad](observabilidad.md).

## Dónde está el código

- `apps/backend/src/autobot/runtime/jobs.py`: colas, trabajos, reintentos, periódicas de plataforma.
- `apps/backend/src/autobot/runtime/queue.py` (`enqueue`), `locks.py`, `worker_pool.py`.
- `apps/backend/src/autobot/runtime/periodic.py`: tareas periódicas de los packs.
- `apps/backend/src/autobot/runtime/sweeps.py`, `apps/backend/src/autobot/ops/check.py`, `notifications.py`.
- `apps/backend/src/autobot/ops/actions.py` (`retry_job`), `apps/backend/src/autobot/management/commands/job_retry.py`.
- `apps/backend/src/integrations/google_calendar/` (cliente y `breaker.py`).
- `deploy/compose/compose.yaml` (los cinco workers) y `compose.prod.yaml` (reparto de conexiones).

## Relacionado

[Vida de un mensaje](vida-de-un-mensaje.md) · [Efectos e idempotencia](efectos-e-idempotencia.md) · [Tenants y RLS](tenants-y-rls.md) · [Observabilidad](observabilidad.md) · [Cola y latido (incidencia)](../incidencias/cola-y-latido.md)
