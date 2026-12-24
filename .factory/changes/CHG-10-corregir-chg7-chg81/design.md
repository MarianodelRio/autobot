# CHG-10 — Corregir fallos de CHG-7 (cambios acotados del dueño) y CHG-8.1 (mañana/tarde)

## Context

Una revisión independiente del código mergeado en PRs #90–#102 (23-12-2026, sin tocar nada)
encontró once hallazgos, todos verificados contra el código actual:

- **F1** (alto). `owner/dialog.py:555` responde "✅ Cambio registrado…" antes de que
  `owner/worker.py` (`process_request`) valide de verdad el dataset dentro de
  `tenancy.store.import_dataset` (`validate.validate_candidate`, llamado desde
  `owner/actions.py:apply`). Si esa validación falla (p. ej. dos anulaciones de pueblo que
  afectan a la misma línea el mismo día), `process_request` marca la fila `failed` y relanza
  (incidente `failed_job`): nada vuelve al dueño, que sigue creyendo que se aplicó. Además, si
  se agota `OWNER_CHANGE_RETRY` (`runtime/jobs.py`, `max_attempts=3`) con un error `RETRYABLE`,
  `process_request` solo captura las excepciones no retryable para marcar `failed`
  (`owner/worker.py:81-91`); una `RETRYABLE` se relanza sin tocar la fila, que se queda
  `pending` para siempre y `owner/menu.py` (`_revert_change`, "La reversión de ese cambio ya
  está en curso") lo repite sin fin.
- **F2** (alto). `core/pack.py:156-160` documenta que `OwnerActionDateStep` valida "dentro de la
  vigencia del calendario del negocio", pero `owner/dialog.py:_handle_date_step` (línea ~450)
  solo comprueba `parsed < today`. El contrato no tiene ningún campo para que un pack declare su
  vigencia; `bus` sí tiene una (`calendario.vigencia_inicio/vigencia_fin`,
  `packs/bus/modelo.py:93-94`, comprobada en `packs/bus/calendario.py` y `query.py`), pero nadie
  se la pasa al motor de diálogo.
- **F3** (alto), dos partes:
  - `owner/actions.py:apply` (línea 42-49): si ya hay un `OwnerBoundedChange` activo con el
    mismo `special_id`, devuelve ese registro sin comparar el `content` nuevo. Como
    `_especial_id` es determinista por `(acción, pueblo, fecha)`
    (`packs/bus/owner_actions.py:74-75`), reenviar la misma acción con un motivo distinto
    produce el mismo `special_id` y el motivo nuevo se pierde en silencio.
  - `tenancy/dataset_library.py:apply_to_tenant` (línea 156-178) reemplaza los ficheros del
    dataset entero vía `store.import_dataset`, sin mirar si el tenant tiene
    `OwnerBoundedChange` activos sobre ese dataset. Sus ficheros
    `especiales/dueno-*.yaml` desaparecen y el registro sigue "activo" ("Mis cambios" lo
    seguiría listando, revertirlo sería un no-op).
- **F4** (medio, inferido). `owner/actions.py:apply` (línea 50) y `revert` (línea 76) leen
  `latest_version(tenant.id, dataset)` **antes** de que `import_dataset`
  (`tenancy/store/datasets.py:85`) tome `validate.lock()` (el `select_for_update` de
  `ConfigRevision`, que serializa toda escritura de dataset de la plataforma). Entre esa lectura
  y el `import_dataset` real, otra escritura (una subida del operador, otro cambio acotado del
  mismo tenant) puede colarse y quedar sobrescrita por el `files` ya calculado con datos viejos.
- **F5** (medio). Confirmado y localizado: `packs/salon/slots.py:split_periods` (línea 101-106)
  calcula la frontera mañana/tarde como el inicio del **segundo** tramo de `spans`
  (`ranges[1][0]`), asumiendo que solo hay dos. Con los tres tramos de un evento especial
  (`08:00-09:30`, `10:00-14:00`, `16:00-19:00`, el escenario de AC-02,
  `tests/packs/salon/test_config.py:138`), la frontera sale en `10:00` en vez de en el inicio
  del tramo de tarde real (`16:00`): "Mañana" solo ofrece `08:00-09:00` y los huecos de
  `10:00-13:30` salen en "Tarde". El test de AC-02 solo comprueba `cfg.spans()` y
  `compute_slots()`, nunca `split_periods()` ni lo que ve el cliente en
  `packs/salon/conversation.py:128-143`.
- **F6** (medio, defensa en profundidad). `autobot/db/grants.py` solo revoca `UPDATE, DELETE`
  de `owner_change_request` a `fp_app` (línea 117): el `INSERT` sigue abierto. `owner/worker.py`
  pasa `req.dataset`, `req.path` y `req.content` tal cual a `actions.apply`, que escribe con
  `BYPASSRLS` (conexión `"owner"`) sin comprobar que `pack`/`action` existan en el catálogo del
  tenant ni que `path` encaje en lo que esa acción genera.
- **F7** (medio). `worker-owner` falta en `deploy/scripts/restore.sh:143`,
  `server-migrate.sh:89,141,176` e `install-vm.sh:473,677,681`; y
  `docs/procedimientos/despliegue.md`, `rotar-secretos.md`, `docs/arquitectura/vision-general.md`
  y `cola-y-workers.md` dicen "cuatro workers" y listan solo
  `worker-inbound/calendar/periodic/outbound`. Son en realidad cinco desde CHG-7.
- **F9** (bajo). `owner/menu.py:356,358,440` muestra `change.target` (el id del pueblo, p. ej.
  `almodovar-del-rio`), no su nombre.
- **F10** (bajo). `runtime/retention.py` purga `OwnerEvent` (7 días) pero no
  `OwnerChangeRequest` (motivo, contenido) ni `OwnerDialogState` (chat_id, texto libre).
- **F11** (bajo). `owner/menu.py:232` define `menu_reply` (singular); no tiene ninguna llamada
  en `src/` ni en `tests/` (confirmado por grep).

Decisiones tomadas con la persona antes de diseñar:
- F8 (bus): la confirmación de "Anular por pueblo" listará las líneas afectadas, no solo el
  pueblo.
- F3 (biblioteca): "Aplicar" se bloquea con un error si el tenant tiene cambios acotados activos
  sobre ese dataset (no se revierten solos).
- F6: el worker recalcula la escritura desde el catálogo del pack (vuelve a llamar a
  `action.apply(ctx, answers)`), no una lista blanca de rutas. `tenancy.registry.tenant_by_id`
  no abre la conexión `"owner"`, así que cargar el tenant completo dentro de `worker-owner` no
  rompe C-01 de este diseño (equivalente, más estrecho, al `C-05` de CHG-7: ni `dialog.py` ni
  `menu.py` importan `owner.actions`/`tenancy.store`).

## Goal and scope

Corregir F1-F11 sobre el código ya mergeado de CHG-7 y CHG-8.1, cada arreglo con un criterio
que falle hoy con el pack real (`bus` o `salon`, nunca un pack de juguete) y pase después.

Dentro de alcance: `autobot/owner/*`, `autobot/tenancy/dataset_library.py`,
`autobot/tenancy/store/*` (solo lo que toca F4), `autobot/runtime/notifications.py` y
`retention.py`, `packs/bus/owner_actions.py`, `packs/salon/slots.py`, `core/pack.py`,
`deploy/scripts/*`, la documentación de operación y `docs/conventions.md`.

Fuera de alcance: proteger `main` con CI obligatoria en GitHub (recomendación a la persona,
no una tarea); cualquier cambio de producto más allá de lo decidido para F8; `autobot/db/grants.py`
no cambia (F6 se cierra recalculando la escritura, no tocando permisos).

## Acceptance criteria

- AC-01: Dado el paso `fecha` de una acción `bus` con una fecha fuera de la vigencia del
  calendario del negocio, al escribirla el motor de diálogo responde con el error de vigencia
  y no avanza — verified by: test
- AC-02: Dado el paso de confirmación de "Anular por pueblo" con un pueblo que tiene más de una
  línea, el texto de confirmación lista los nombres de esas líneas — verified by: test
- AC-03: Dado un `OwnerBoundedChange` activo y una nueva petición `apply` con el mismo
  `special_id` pero `content` distinto, `actions.apply` actualiza el registro y el dataset en
  vez de devolver el antiguo sin tocar nada — verified by: test
- AC-04: Dado un tenant con un `OwnerBoundedChange` activo sobre el dataset `X`,
  `dataset_library.apply_to_tenant` sobre `X` levanta `LibraryError` y no escribe — verified by: test
- AC-05: Lanzados a la vez (en hilos aparte) un `actions.apply` de un cambio acotado y un
  `dataset_library.apply_to_tenant` sobre el mismo tenant/dataset, el que adquiere el lock de
  `validate.lock()` primero gana: si gana el cambio acotado, `apply_to_tenant` ve el
  `OwnerBoundedChange` ya activo y levanta `LibraryError` sin escribir; si gana la biblioteca,
  queda su contenido escrito y el cambio acotado se aplica después sobre esa base. En ningún
  caso queda un `OwnerBoundedChange` activo cuyo fichero no esté en la última versión del
  dataset — verified by: test
- AC-06: Con los tres tramos del escenario real de AC-02 (`08:00-09:30`, `10:00-14:00`,
  `16:00-19:00`), la conversación de `salon` (`conversation.py:hours`) ofrece en "Mañana"
  exactamente los huecos antes de `16:00` y en "Tarde" los de `16:00` en adelante — verified by: test
- AC-07: Reproducido con el dataset demo real de `bus` (los mismos pueblos/líneas que usa el
  informe), una petición `apply` que `worker-owner` rechaza por validación deja la fila
  `failed` **y** encola un aviso al dueño con el motivo — verified by: test
- AC-08: Una petición `apply`/`revert` cuyo error retryable agota `OWNER_CHANGE_RETRY` termina
  con la fila en `failed` (nunca `pending` para siempre) y un aviso al dueño — verified by: test
- AC-09: `worker-owner` reconstruye `dataset/path/content` llamando de nuevo a
  `action.apply(ctx, answers)` del catálogo del pack con los datos de la fila; si el pack o la
  acción ya no existen en el catálogo del tenant, la petición falla en vez de escribir lo que
  diga la fila — verified by: test
- AC-10: "Mis cambios" y la confirmación de reversión muestran el nombre del pueblo, no su id
  — verified by: test
- AC-11: `OwnerChangeRequest` y `OwnerDialogState` tienen una purga de retención propia (no solo
  `OwnerEvent`) — verified by: test
- AC-12: `owner/menu.py` no define `menu_reply` (singular) — verified by: `make lint`
- AC-13: `deploy/scripts/restore.sh`, `server-migrate.sh` e `install-vm.sh` paran/levantan
  `worker-owner` igual que los otros cuatro workers — verified by: manual (revisión de los scripts;
  sin entorno de servidor para ejecutarlos)
- AC-14: la documentación de operación y arquitectura dice "cinco workers" e incluye
  `worker-owner` en cada lista — verified by: `make docs-check`
- AC-15: `docs/conventions.md` (u otro sitio del `nav`) tiene la lista fija de puntos a tocar al
  crear un worker o una tabla nueva — verified by: `make docs-check`

## Approach

**F1 — aviso al dueño y fin del `pending` eterno.** `process_request` (`owner/worker.py`)
captura también el caso `RETRYABLE` cuando `job.attempts` ya agotó los reintentos (igual que
`runtime/jobs.py:235` hace para `inbound`) y marca la fila `failed` en ese caso, no solo en el
`except Exception` genérico. En los dos caminos a `failed` (validación definitiva o reintentos
agotados), encola una notificación al dueño reutilizando `runtime/notifications.py`
(`Notification`, `send_notification`), con un `kind` nuevo que **no** dependa de
`owner.notify` (es la respuesta a una acción explícita del dueño, no un aviso de negocio
opcional: en `send_notification` la comprobación `row.kind in owner.notify` se amplía con este
`kind`). El texto es genérico ("⚠️ El cambio que pediste no se pudo aplicar: <motivo
corto>"), nunca el mensaje interno de `StoreError`.

**F2 — vigencia de fecha.** `OwnerActionDateStep` (`core/pack.py`) gana un campo opcional
`valid_range: Callable[[PackContext], tuple[date, date] | None] | None = None` (por defecto
`None`: ningún pack está obligado a declararlo). `owner/dialog.py:_handle_date_step` lo llama
tras el chequeo de "no pasado" y, si devuelve un rango y la fecha cae fuera, responde el error
de vigencia sin avanzar. `packs/bus/owner_actions.py` lo rellena con
`calendario.vigencia_inicio/fin`. `salon` no lo declara (no tiene vigencia acotada).

**F8 — líneas afectadas en la confirmación.** `OwnerActionConfirmStep` gana un campo opcional
`details: Callable[[PackContext, OwnerActionAnswers], list[str]] | None = None`.
`owner/dialog.py:_render_confirm_step` añade esas líneas (si las hay) antes de `step.label`.
`packs/bus/owner_actions.py` lo implementa para `ANULAR_ID` resolviendo
`horarios.modelo.lineas[lid].nombre_corto` de las líneas que pasan por el pueblo elegido.

**F3 — reenvío con motivo distinto y biblioteca.** En `owner/actions.py:apply`, cuando existe
un `OwnerBoundedChange` activo con el mismo `special_id`, compara su `content` guardado (hay
que guardarlo, o recalcularlo — ver Implementation notes) con el nuevo: si coincide, es un
reintento del webhook (AC-08 original) y se devuelve igual; si no coincide, es una edición real:
reescribe el dataset y actualiza el registro (`reason`, `dataset_version`) en vez de crear uno
nuevo. En `dataset_library.py:apply_to_tenant`, el chequeo de cambios activos tiene que quedar
dentro de la misma sección serializada que la escritura, porque `import_dataset` toma
`validate.lock()` **dentro de sí mismo** (`store/datasets.py:85`), no antes: un `exists()` suelto
antes de llamar a `import_dataset` es un check-then-act que un `apply` de cambio acotado puede
ganar por en medio, dejando el mismo `OwnerBoundedChange` huérfano que F3 quiere evitar.
`apply_to_tenant` toma él mismo `validate.lock()` al principio (dentro de un
`transaction.atomic(using="owner")` que envuelve también la llamada a `import_dataset`), y solo
entonces comprueba `OwnerBoundedChange.objects.using("owner").filter(tenant__slug=slug,
dataset=dataset, reverted_at__isnull=True).exists()`, levantando `LibraryError` si hay alguno.
Con esto, de las dos operaciones que compiten por el mismo tenant/dataset (un cambio acotado del
dueño y un "Aplicar" de biblioteca) gana la que adquiere el lock primero: si gana el cambio
acotado, `apply_to_tenant` ve su `OwnerBoundedChange` ya activo y falla con `LibraryError`; si
gana "Aplicar", escribe el dataset de la biblioteca y el cambio acotado que llegue después se
aplica sobre esa base (no hay carrera donde una escritura desaparezca sin que la otra se entere).

**F4 — ventana de actualización perdida.** `owner/actions.py` importa
`autobot.tenancy.store.validate` y, en `apply`/`revert`, toma `validate.lock()` **antes** de
leer `latest_version`, dentro de la misma transacción `atomic(using="owner")` que ya envuelve
ambas funciones. `import_dataset` vuelve a pedir el mismo lock (misma fila, misma transacción:
no bloquea consigo mismo en PostgreSQL), así que el read-modify-write de `apply`/`revert` queda
dentro de la sección serializada.

**F5 — mañana/tarde con varios tramos.** `split_periods` (`packs/salon/slots.py`) deja de asumir
dos tramos: la frontera es el inicio del primer tramo que empieza en `AFTERNOON_START` o
después; si ningún tramo cumple eso (p. ej. un único tramo `10:00-21:00`), la frontera es
`AFTERNOON_START` tal cual, igual que hace hoy el `else AFTERNOON_START` — no el inicio de
ningún tramo. Se añade una alternativa considerada y descartada: partir siempre por
`AFTERNOON_START` sin mirar `ranges` en absoluto — se descarta porque el test ya existente
(`test_slots.py:133`, dos tramos `10:00-14:00`/`16:00-21:00`) depende de que la tarde se corte
por el inicio real del segundo tramo (`16:00`), no por el valor fijo (`14:00`); el caso de
tramo único (`test_slots.py:134`) sigue dando `14:00` con el fallback de arriba, así que no se
rompe.

**F6 — recalcular desde el catálogo.** `owner/worker.py:process_request`, para `Kind.APPLY`,
carga `autobot.tenancy.registry.tenant_by_id(req.tenant_id)`, busca la acción
`(req.pack, req.action)` en `tenant.pack.owner_actions` y, si existe, construye
`OwnerActionAnswers(target=req.target, date=req.date, text=req.reason or None)` y llama a
`action.apply(ctx, answers)` para obtener `dataset/path/content` recalculados; eso es lo que
pasa a `actions.apply`, no los campos de la fila. Si el pack, la acción o la reconstrucción
fallan (p. ej. `OwnerActionError`), la petición se marca `failed` (mismo camino que F1) en vez
de escribir nada. `revert` no cambia: solo quita `change.path` del dataset, un camino ya acotado
por el `path` que una `apply` válida escribió.

**F7 — cinco workers.** Añadir `worker-owner` a las listas de los tres scripts y a la
documentación citada, y cambiar "cuatro" por "cinco" donde corresponda.

**F9/F10/F11 — limpieza.** `owner/menu.py` resuelve el nombre del pueblo buscando, en el primer
`OwnerActionTargetStep` de la acción, la opción cuyo `id` sea `change.target` (mismo patrón que
`_resolve_options`); si no la encuentra (pueblo ya no servido), usa el id como ahora. Se borra
`menu_reply`. `runtime/retention.py` añade `OwnerChangeRequest` (filtrando por `created_at`,
terminales `done`/`failed` únicamente — una `pending` nunca se purga) y `OwnerDialogState`
(filtrando por `expires_at`) a `cleanup()`, con una ventana corta como la de `OwnerEvent` (7
días tras `processed_at`/`expires_at`).

**Conventions** — añadir a `docs/conventions.md` (o a `docs/desarrollo/anadir-un-pack.md` si
encaja mejor; se decide al escribir la tarea) la lista fija: aislamiento (RLS/sin RLS y por
qué), purga de retención, catálogo del panel si aplica, scripts de despliegue/restauración,
procedimientos de operación.

## Constraints

- C-01: Ningún arreglo abre la conexión `"owner"` fuera de donde ya se abre hoy
  (`owner/actions.py`, `owner/worker.py`); `owner/dialog.py` y `owner/menu.py` siguen sin
  importar `autobot.owner.actions` ni `autobot.tenancy.store` (lo comprueba
  `test_worker_owner_non_privileged_modules_never_import_actions_or_store`).
- C-02: Los trabajos de la cola siguen recibiendo solo ids (CHG-10.3/CHG-10.4 no añaden
  teléfonos, nombres ni texto libre a los argumentos de `process_owner_change` ni a sus logs).

## Backward compatibility and rollback

Sin migraciones de esquema. F10 añade un borrado nuevo sobre tablas ya existentes
(`OwnerChangeRequest`, `OwnerDialogState`): revertir el cambio deja de purgarlas, no hay vuelta
atrás de datos que perder. El `kind` nuevo de notificación (F1) es aditivo. Si algo de CHG-10 se
revierte, las filas `pending` eternas de antes de F1 seguirían sin avisar al dueño hasta que se
reprocesen a mano.

## Implementation notes

- `owner/actions.py:apply` necesita guardar o poder recalcular el `content` anterior para la
  comparación de F3; lo más simple es comparar contra `files.get(path)` tras leer `current =
  latest_version(...)` (ya disponible), sin añadir columnas.
- Para F6, el `PackContext` se construye igual que `owner/dialog.py:_pack_context`
  (`build_context(tenant, Channel.MAIN, contact=None, state={}, event_id=None)`); conviene
  factorizarlo a un sitio compartido (p. ej. `core/pack.py` o un helper en `owner/`) si
  `dialog.py` y `worker.py` acaban necesitando la misma construcción — decisión de la tarea, no
  bloqueante.
- Los datasets demo reales para reproducir F1/F5/F8 ya existen: el dataset demo de `bus` (el
  mismo que usa `packs/bus/template/`) y el escenario de AC-02 de `salon`
  (`tests/packs/salon/test_config.py:124-159`). No crear datasets de juguete nuevos.
- `test_worker_owner_serializes_concurrent_requests_for_same_tenant`
  (`tests/platform/owner/test_worker_owner.py`) usa el pack `toy`: se mantiene así porque prueba
  el candado de Procrastinate, no un comportamiento de negocio; no hace falta migrarlo a `bus`.
- F7 no se puede probar ejecutando los scripts (son de servidor): la tarea los revisa a mano y
  lo deja como AC manual.

## Tasks

```yaml
- id: CHG-10.1
  title: Vigencia de fecha y líneas afectadas en el motor de diálogo (F2, F8)
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/core/pack.py", "apps/backend/src/autobot/owner/dialog.py", "apps/backend/src/packs/bus/owner_actions.py", "apps/backend/tests/platform/owner/test_owner_dialog.py"]
  brief: |
    Añade a `core/pack.py` los campos opcionales `valid_range` en `OwnerActionDateStep` y
    `details` en `OwnerActionConfirmStep` (ver Approach, F2 y F8). Cablea su uso en
    `owner/dialog.py` (`_handle_date_step`, `_render_confirm_step`). Implementa ambos en
    `packs/bus/owner_actions.py` (vigencia desde `calendario.vigencia_inicio/fin`; líneas
    afectadas con `horarios.modelo.lineas[lid].nombre_corto`). `salon` no declara ninguno de
    los dos campos: no tiene owner_actions todavía. Lee primero `core/pack.py:146-178` y
    `owner/dialog.py:417-460,504-573`.
  integrate: pr
  acceptance:
    AC-01: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/owner/test_owner_dialog.py -k vigencia'"
    AC-02: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/owner/test_owner_dialog.py -k lineas_afectadas'"

- id: CHG-10.2
  title: Reenvío con motivo distinto y bloqueo de "Aplicar" con cambios activos (F3, F4)
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/autobot/owner/actions.py", "apps/backend/src/autobot/tenancy/dataset_library.py", "apps/backend/tests/platform/tenancy/test_owner_bounded_change.py", "apps/backend/tests/platform/tenancy/test_dataset_library.py"]
  brief: |
    En `owner/actions.py:apply`, compara el `content` del `OwnerBoundedChange` activo con el
    nuevo antes de devolverlo sin más (F3, ver Approach e Implementation notes); si difiere,
    reescribe. En `apply`/`revert`, mueve el lock de `validate.lock()` antes de leer
    `latest_version` (F4). En `tenancy/dataset_library.py:apply_to_tenant`, bloquea con
    `LibraryError` si hay `OwnerBoundedChange` activos sobre ese dataset (F3). Lee primero
    `owner/actions.py` completo y `tenancy/store/validate.py:54` (`lock`).
  integrate: pr
  acceptance:
    AC-03: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/tenancy/test_owner_bounded_change.py -k motivo_distinto'"
    AC-04: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/tenancy/test_dataset_library.py -k bloquea_con_cambios_activos'"
    AC-05: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/tenancy/test_dataset_library.py -k carrera_con_cambio_acotado'"

- id: CHG-10.3
  title: Aviso al dueño cuando el cambio falla y fin del pending eterno (F1)
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/autobot/owner/worker.py", "apps/backend/src/autobot/runtime/notifications.py", "apps/backend/src/autobot/runtime/jobs.py", "apps/backend/tests/platform/owner/test_worker_owner.py"]
  brief: |
    En `owner/worker.py:process_request`, distingue reintentos agotados (igual que
    `runtime/jobs.py:235`) del resto de `RETRYABLE` para marcar la fila `failed` en ambos casos
    de fallo definitivo (validación o reintentos agotados), y en los dos encola un aviso al
    dueño vía `runtime/notifications.py` con un `kind` nuevo no gateado por `owner.notify` (ver
    Approach, F1). Reproduce con el dataset demo real de `bus` (dos acciones que afectan a la
    misma línea el mismo día). Lee primero `owner/worker.py` completo,
    `runtime/notifications.py:65-110` y `runtime/jobs.py:210-260`.
  integrate: pr
  acceptance:
    AC-07: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/owner/test_worker_owner.py -k aviso_al_fallar'"
    AC-08: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/owner/test_worker_owner.py -k reintentos_agotados'"

- id: CHG-10.4
  title: worker-owner recalcula la escritura desde el catálogo del pack (F6)
  depends_on: ["CHG-10.3"]
  complexity: normal
  review: true
  scope: ["apps/backend/src/autobot/owner/worker.py", "apps/backend/tests/platform/owner/test_worker_owner.py"]
  brief: |
    En `process_request`, para `Kind.APPLY`, carga `tenant_by_id(req.tenant_id)`, busca la
    acción en `tenant.pack.owner_actions` y reconstruye `OwnerActionWrite` llamando a
    `action.apply(ctx, answers)` en vez de confiar en `req.dataset/path/content` (ver Approach
    y C-01: `tenant_by_id` no abre la conexión `"owner"`). Si el pack/acción no existen, falla
    igual que CHG-10.3 (reaprovecha su aviso al dueño). Depende de CHG-10.3 por tocar el mismo
    fichero; haz rebase sobre su resultado antes de empezar. Lee primero
    `owner/dialog.py:_pack_context` y `core/pack.py` (`OwnerAction`, `OwnerActionWrite`).
  integrate: pr
  acceptance:
    AC-09: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/owner/test_worker_owner.py -k recalcula_desde_catalogo'"

- id: CHG-10.5
  title: Reparto mañana/tarde con varios tramos (F5)
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/packs/salon/slots.py", "apps/backend/tests/packs/salon/**"]
  brief: |
    Corrige `split_periods` (ver Approach, F5): la frontera es el primer tramo cuyo inicio cae
    en `AFTERNOON_START` o después, no `ranges[1][0]`. Añade un test de conversación (no solo
    de `compute_slots`) con el escenario real de AC-02
    (`tests/packs/salon/test_config.py:124-159`: `08:00-09:30`, `10:00-14:00`, `16:00-19:00`)
    que compruebe lo que ve el cliente en `conversation.py:hours`. No rompas
    `test_slots.py:134` (tramo único, la tarde se corta por el final real de la mañana). Lee
    primero `packs/salon/slots.py` completo y `packs/salon/conversation.py:108-153`.
  integrate: pr
  acceptance:
    AC-06: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_conversation.py -k manana_tarde_varios_tramos'"

- id: CHG-10.6
  title: Cinco workers en scripts de despliegue y documentación (F7)
  depends_on: []
  complexity: trivial
  review: true
  scope: ["deploy/scripts/restore.sh", "deploy/scripts/server-migrate.sh", "deploy/scripts/install-vm.sh", "docs/procedimientos/despliegue.md", "docs/procedimientos/rotar-secretos.md", "docs/arquitectura/vision-general.md", "docs/arquitectura/cola-y-workers.md"]
  brief: |
    Añade `worker-owner` a las listas de los tres scripts (parar antes de `pg_restore
    --clean`, parar/levantar en la migración de servidor, levantar en la instalación) y a la
    documentación citada; cambia "cuatro workers" por "cinco" donde aparezca. Usa
    `docs/arquitectura/cola-y-workers.md:59-88` como referencia de formato para la fila nueva
    de `worker-owner` en la tabla.
  integrate: pr
  acceptance:
    AC-13: manual
    AC-14: "make docs-check"

- id: CHG-10.7
  title: Nombre del pueblo, retención y código muerto del bot de dueños (F9, F10, F11)
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/autobot/owner/menu.py", "apps/backend/src/autobot/runtime/retention.py", "apps/backend/tests/platform/owner/test_mis_cambios.py", "apps/backend/tests/platform/runtime/test_retention.py"]
  brief: |
    En `owner/menu.py`, resuelve el nombre del pueblo en `_list_changes`/`_revert_change`
    buscando `change.target` entre las opciones del primer `OwnerActionTargetStep` de la acción
    (patrón de `_resolve_options`); conserva el id como fallback si no aparece. Borra
    `menu_reply` (sin llamadas). En `runtime/retention.py`, añade `OwnerChangeRequest`
    (terminales, por `processed_at`) y `OwnerDialogState` (por `expires_at`) a `cleanup()` con
    una ventana de 7 días. Lee primero `owner/menu.py` completo y `runtime/retention.py:66-133`.
  integrate: pr
  acceptance:
    AC-10: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/owner/test_mis_cambios.py -k nombre_del_pueblo'"
    AC-11: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/runtime/test_retention.py -k owner_change_request_and_dialog_state'"
    AC-12: {check: lint}

- id: CHG-10.8
  title: Checklist de qué tocar al crear un worker o tabla nueva
  depends_on: []
  complexity: trivial
  review: true
  scope: ["docs/conventions.md", "docs/desarrollo/anadir-un-pack.md"]
  brief: |
    Añade a `docs/conventions.md` (o a `docs/desarrollo/anadir-un-pack.md` si encaja mejor con
    lo que ya hay) la lista fija de puntos a tocar al crear un worker o una tabla nueva:
    aislamiento (RLS o sin RLS y por qué, `AGENTS.md`), purga de retención
    (`runtime/retention.py`), catálogo del panel si aplica, scripts de
    despliegue/restauración (`deploy/scripts/`), procedimientos de operación (`docs/procedimientos/`).
    F7 de este mismo cambio es el ejemplo de lo que faltó.
  integrate: pr
  acceptance:
    AC-15: "make docs-check"
```

## Risks and open questions

- El `kind` nuevo de notificación de F1 no está gateado por `owner.notify`: si esto resulta
  intrusivo en producción, se puede añadir un toggle propio más adelante (fuera de alcance
  aquí).
- CHG-10.4 depende de CHG-10.3 por tocar el mismo fichero (`owner/worker.py`); si al construir
  resultan independientes de verdad, se puede quitar la dependencia al lanzar la tarea.
- No se ha explorado si `salon` necesitará en el futuro vigencia acotada (hoy usa Google
  Calendar, sin fin declarado); si lo necesitara, `valid_range` de F2 ya está preparado para
  ello sin cambiar el contrato otra vez.
