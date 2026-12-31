# ADR-035 — Cola privilegiada y `worker-owner` para cambios acotados del dueño

**Estado:** aceptada

## Contexto

Los cambios acotados del dueño desde el bot de Telegram (`autobot/owner/actions.py`) escriben
una nueva versión del dataset del negocio mediante `import_dataset` y registran el cambio en
`owner_bounded_change`. Ambas operaciones requieren la conexión `"owner"` (`fp_owner`, con
`BYPASSRLS`), porque las tablas de configuración (`CONFIG_TABLES` en `autobot/db/grants.py`,
[ADR-009](ADR-009-config-en-bd.md)) solo admiten escritura de `fp_owner`.

Por [ADR-020](ADR-020-api-del-panel-aparte.md), la credencial `DB_OWNER_URL` está reservada a
`web-panel` y a los comandos de operación: ni `web` ni ninguno de los cuatro workers de
[ADR-023](ADR-023-colas-aisladas-y-degradacion.md) (`worker-inbound`, `worker-calendar`,
`worker-periodic`, `worker-outbound`) la tienen. En particular, `handle_owner_event` corre en
`worker-inbound`, que procesa tráfico encolado desde webhooks públicos y no debe poseer nunca
`fp_owner`. Ningún worker existente puede, por tanto, ejecutar `autobot.owner.actions`.

Además, aplicar o revertir un cambio acotado hace una lectura-modificación-escritura del
dataset vigente (`latest_version` → `import_dataset`): procesar en paralelo dos peticiones
del mismo negocio podría perder una de las dos.

## Decisión

- **Quinto worker aislado: `worker-owner`.** Consume exclusivamente la cola nueva
  `owner_changes` (`OWNER_CHANGES` en `runtime/jobs.py:QUEUES`, con su límite
  `STALLED_RUNNING_S`). Recibe `DB_OWNER_URL` igual que `web-panel`, pero mantiene
  `DB_READONLY_URL=""` (no consulta la consola SQL) y el mismo endurecimiento que el resto de
  workers (`cap_drop: [ALL]`, `no-new-privileges`, `read_only`, `tmpfs` acotado, `mem_limit:
  384m`, `memswap_limit: 384m`, `pids_limit: 128`).
- **Aislamiento de red estricto.** En `compose.prod.yaml`, `worker-owner` solo se conecta a
  las redes internas `data` y `logs`: no tiene `edge` (no es alcanzable desde Internet ni
  publica puertos), no tiene `panel` y tampoco tiene `egress` (no llama a Meta, Google ni
  Telegram).
- **Tabla de peticiones sin privilegios (`owner_change_request`).** El código que atiende el
  bot de dueños (`worker-inbound`, como `fp_app`) nunca importa `autobot.owner.actions` ni
  `autobot.tenancy.store` ni abre la conexión `"owner"`. En su lugar, escribe una fila en
  `owner_change_request` (tabla de plataforma sin RLS, como `owner_event` y `owner_link`) y
  encola en `owner_changes` un trabajo (`process_owner_change`) cuyo único argumento es el id
  de la petición (regla de trabajos solo con ids).
- **Permisos mínimos sobre `owner_change_request`.** Se añade a `SENSITIVE_TABLES` (lleva
  `reason` y `content` en claro, inaccesibles a `fp_readonly`), pero **no** a `CONFIG_TABLES`,
  porque `fp_app` necesita insertar peticiones. Se revocan `UPDATE` y `DELETE` a `fp_app` para
  que la tabla sea de solo inserción desde procesos no privilegiados; solo `worker-owner`
  (como `fp_owner`) lee la fila, valida que `bounded_change` pertenece al mismo negocio en las
  reversiones, recalcula desde el catálogo del pack lo que se escribe al aplicar (no se fía del
  dataset, la ruta ni el contenido de la fila), invoca `owner.actions.apply` o `revert` y marca la petición como `done` o
  `failed` en la misma transacción `"owner"`.
- **Serialización por negocio.** `worker-owner` corre con `--concurrency 1` (y sondeo cada
  `0.5 s`), y cada trabajo lleva además el candado por negocio `ownerchange:<tenant_id>`. Así,
  incluso si en el futuro se sube la concurrencia por encima de 1, dos peticiones del mismo
  negocio se aplican siempre una detrás de otra y nunca pierden cambios.
- **Presupuesto de recursos y guardianes.** Con `DB_CONN_MAX_AGE=0`, `WORKER_DB_POOL_MAX=5` y
  concurrencia 1, el nuevo worker añade unas 7 conexiones en el peor caso (total ~122 frente
  al techo `max_connections=200` de [ADR-023](ADR-023-colas-aisladas-y-degradacion.md)). La
  suma de límites de memoria queda en 6 144 MB sobre la VPS de 8 GB. El guardián de
  [ADR-020](ADR-020-api-del-panel-aparte.md) (`apps/backend/tests/repo/test_compose_prod.py` y
  `check_prod_config.py`) declara explícitamente que solo `web-panel` y `worker-owner` pueden
  tener `DB_OWNER_URL`, y solo `web-panel` puede tener `DB_READONLY_URL`.

## Alternativas consideradas

- **Dar `DB_OWNER_URL` a `worker-inbound`:** rompe directamente [ADR-020](ADR-020-api-del-panel-aparte.md),
  porque el proceso que consume eventos llegados desde webhooks públicos volvería a tener la
  credencial que salta RLS.
- **Función PostgreSQL `SECURITY DEFINER` invocable por `fp_app`:** `import_dataset` valida el
  dataset completo en Python con Pydantic y `pack.load_data`; replicarlo en PL/pgSQL sería
  inviable y duplicaría la lógica de la plataforma.
- **Que `web-panel` consuma también `owner_changes`:** hoy `web-panel` es un único proceso
  `gunicorn` por contenedor; meter un worker de Procrastinate en el mismo contenedor complica
  el ciclo de vida, las señales y la vigilancia más que añadir un quinto servicio con la misma
  imagen.

## Consecuencias

- Ningún proceso que procesa tráfico de webhooks públicos obtiene `fp_owner`, manteniendo la
  frontera de privilegios de [ADR-020](ADR-020-api-del-panel-aparte.md).
- Hay una ventana breve entre el encolado en `worker-inbound` y el procesamiento en
  `worker-owner` durante la cual el cambio todavía no se ha aplicado; «Mis cambios» lista
  `owner_bounded_change`, que solo se crea cuando `worker-owner` completa la escritura.
- Un contenedor más (`384m` de límite de memoria): el total de `mem_limit` en
  `compose.prod.yaml` alcanza los 6 144 MB (techo del guardián sobre la VPS de 8 GB), por lo
  que cualquier servicio adicional exigirá revisar ese reparto.
- Los scripts de despliegue e instalación local (`deploy.sh`, `install-local.sh`) y la
  vigilancia de contenedores (`ops/containers.py`, pantalla de sistema del panel) incorporan
  `worker-owner`; un rollback a un commit anterior a este ADR sigue funcionando porque
  `deploy.sh` filtra los servicios por los definidos en el compose del commit desplegado.

## Cuándo revisarla

- Si se añaden nuevos servicios en `compose.prod.yaml` y la suma de `mem_limit` supera los
  6 GB reservados a contenedores en la VPS de 8 GB.
- Si el volumen de cambios acotados de distintos negocios en paralelo requiere subir la
  concurrencia de `worker-owner` por encima de 1 (el candado `ownerchange:<tenant_id>` ya
  deja el camino preparado).
- Si se unifican las escrituras privilegiadas asíncronas en otro componente de arquitectura.

Amplía [ADR-020](ADR-020-api-del-panel-aparte.md) (excepción explícita de `DB_OWNER_URL` para
`worker-owner`, sin `egress` ni `edge` ni `DB_READONLY_URL`) y
[ADR-023](ADR-023-colas-aisladas-y-degradacion.md) (quinto worker y cola `owner_changes`).
