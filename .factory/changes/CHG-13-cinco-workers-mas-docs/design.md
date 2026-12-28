# CHG-13 — Cinco workers: completar la documentación fuera de CHG-10.6

## Context

`worker-owner` (quinto worker, [ADR-035](../../../docs/arquitectura/adr/ADR-035-worker-owner-y-cola-privilegiada.md))
ya existe en `deploy/compose/compose.yaml` y `compose.prod.yaml`, y en `deploy/scripts/deploy.sh`
(`app_svcs`/`wait_worker` ya lo incluyen). CHG-10.6 (rama `chg-10.6-cinco-workers-en-scripts`, aún
sin mergear) está corrigiendo `deploy/scripts/restore.sh`, `server-migrate.sh`, `install-vm.sh`,
`docs/arquitectura/cola-y-workers.md`, `vision-general.md`, `docs/procedimientos/despliegue.md`
y `rotar-secretos.md`.

Fuera de ese alcance quedan otros sitios con el mismo desfase, verificados por lectura directa:

- `docs/procedimientos/traslado.md:74-75,89` — listas explícitas de `stop`/`up -d` sin `worker-owner`.
- `docs/procedimientos/demo.md:51` — comando de recreate sin `worker-owner`.
- `docs/desarrollo/demo-local.md:29,48` — `docker compose restart` sin `worker-owner`.
- `docs/procedimientos/mantenimiento.md:127,160` — `stop`/`up -d` sin `worker-owner`.
- `docs/procedimientos/restaurar.md:76` — comando manual de arranque sin `worker-owner`.
- `docs/incidencias/volver-atras.md:9,22` — "cuatro workers" y `logs` sin `worker-owner`;
  cita el comentario de `deploy/scripts/deploy.sh:201` ("four since ADR-023"), desfasado desde
  que `deploy.sh:72` ya incluye `worker-owner` en el código.
- `docs/arquitectura/adr/ADR-005-vps-docker-compose.md:3,11,41` — Estado sin ADR-035; "los cuatro
  workers"; suma de `mem_limit` en 5,76 GB (son 6,14 GB con `worker-owner`, ver ADR-035 §Decisión).
- `docs/arquitectura/capacidad-y-crecimiento.md:9,24,77` — "cuatro workers" sin distinguir los
  de mensajería (ADR-023) de `worker-owner` (ADR-035, que no procesa tráfico de mensajería);
  desglose de memoria de 8 GB sin la quinta entrada.
- `docs/referencia/variables-entorno.md:27,29,30,56,84` — "cuatro workers locales";
  `WORKER_DB_POOL_MAX`, `PYTHON_CPU_COUNT`, `SERVICE_NAME` y el comando de ejemplo sin la fila de
  `worker-owner` (valores reales en `compose.prod.yaml:268-271`: `DB_CONN_MAX_AGE=0`,
  `WORKER_DB_POOL_MAX=5`, `PYTHON_CPU_COUNT=4`).
- `docs/referencia/alertas.md:213,220-221` — "cualquiera de los cuatro workers"; lista de
  servicios esperados sin `worker-owner`.

Comprobado y **sin cambios**: `ADR-035` (sus "cuatro workers" describen correctamente el estado
anterior a su propia decisión) y `ADR-001`/`ADR-023` (mismo desfase histórico, pero fuera del
alcance pedido por la persona; quedan anotados en «Riesgos y preguntas abiertas»).

## Goal and scope

Completar, solo en documentación y en un comentario de código, las menciones a los workers de
la plataforma para que reflejen los cinco actuales (`worker-inbound`, `worker-calendar`,
`worker-periodic`, `worker-outbound`, `worker-owner`): añadir `worker-owner` a toda lista o
comando explícito que enumera los workers, y cambiar "cuatro" por "cinco" donde cuenta el total.

**Dentro de alcance:** los 9 ficheros de la lista de arriba, más `demo-local.md` y el comentario
de `deploy.sh:201` (confirmados con la persona).

**Fuera de alcance:** los ficheros que ya cubre CHG-10.6; `ADR-001` y `ADR-023`, que describen
correctamente un estado histórico anterior a ADR-035 y no se tocan en este cambio; ningún código
de comportamiento (solo el comentario señalado).

## Acceptance criteria

- AC-01: Dado cualquiera de los ficheros de alcance, cuando se lee la lista o el comando que
  enumera los workers de producción, entonces incluye `worker-owner` — verificado por: manual
  (revisión de texto, un AC por fichero en las tareas).
- AC-02: Dado un fichero que cuenta el total de workers de la plataforma ("cuatro"/"cinco"),
  cuando describe el estado actual (no un hecho histórico anterior a ADR-035), entonces dice
  "cinco" — verificado por: manual.
- AC-03: Dada la suma de `mem_limit` citada en ADR-005 y en capacidad-y-crecimiento.md, cuando se
  recalcula con los cinco `mem_limit: 384m` de `compose.prod.yaml`, entonces coincide con el
  total real (6.144 MB) — verificado por: manual (suma a mano, cruzada con ADR-035 §Decisión).
- AC-04: El sitio de documentación sigue construyéndose en modo estricto — verificado por:
  `make docs-check`.

## Approach

Edición de texto únicamente, replicando el patrón ya usado en CHG-10.6 (mismo mensaje de commit,
mismo estilo: "cuatro"→"cinco", `worker-owner` añadido al final de cada lista/comando). Sin
alternativas: no hay lógica que decidir, solo dónde está cada mención y si describe el presente
o un hecho histórico ya cerrado (criterio para no tocar ADR-035/ADR-023/ADR-001).

En `capacidad-y-crecimiento.md`, donde el texto distingue los workers de mensajería (los cuatro
de ADR-023, que sí participan en la prueba de carga) de `worker-owner` (ADR-035, sin tráfico de
mensajería), se mantiene esa distinción en vez de sustituir mecánicamente "cuatro" por "cinco":
se aclara que hay cinco workers en total pero que la prueba de carga mide solo los cuatro de
mensajería.

No se registra ningún ADR nuevo: no hay ninguna decisión de arquitectura, solo su documentación.

## Implementation notes

- Seguir exactamente el estilo de la rama `chg-10.6-cinco-workers-en-scripts` (commit
  `7f183101b57e6ef7c3e43679493cc6867cb81e3a`) para el tono y la forma de las frases añadidas.
- Valores reales a citar en `variables-entorno.md`, tomados de `deploy/compose/compose.prod.yaml:262-274`:
  `worker-owner` → `DB_CONN_MAX_AGE=0`, `WORKER_DB_POOL_MAX=5`, `PYTHON_CPU_COUNT=4`,
  `mem_limit: 384m`.
- En ADR-005, la suma de memoria pasa de 5,76 GB a 6,14 GB (128+640+512+1920+64+2560+320=6144 MB);
  mismo cálculo en `capacidad-y-crecimiento.md#servidor-y-proveedor`.
- `deploy.sh:201` es el único cambio fuera de `docs/`: una línea de comentario, sin tocar
  `wait_worker()` ni ningún comportamiento.

## Tasks

```yaml
- id: CHG-13.1
  title: Completar "cinco workers" en procedimientos e incidencias (F1)
  depends_on: []
  complexity: normal
  review: true
  scope: ["docs/procedimientos/traslado.md", "docs/procedimientos/demo.md", "docs/desarrollo/demo-local.md", "docs/procedimientos/mantenimiento.md", "docs/procedimientos/restaurar.md", "docs/incidencias/volver-atras.md", "deploy/scripts/deploy.sh"]
  brief: |
    Añade `worker-owner` a las listas/comandos explícitos de workers en traslado.md (líneas
    74-75, 89), demo.md (línea 51), demo-local.md (líneas 29, 48), mantenimiento.md (líneas 127,
    160), restaurar.md (línea 76) y volver-atras.md (línea 22, comando `logs`). En
    volver-atras.md línea 9 cambia "cuatro" por "cinco" workers. En deploy.sh línea 201 corrige
    el comentario "four since ADR-023" por "five since ADR-035" (sin tocar el código). Sigue el
    estilo del commit 7f18310 (CHG-10.6) para la forma de cada frase.
  integrate: pr
  acceptance:
    AC-01: manual
    AC-02: manual
    AC-04: "make docs-check"

- id: CHG-13.2
  title: Completar "cinco workers" en arquitectura y referencia (F1)
  depends_on: []
  complexity: normal
  review: true
  scope: ["docs/arquitectura/adr/ADR-005-vps-docker-compose.md", "docs/arquitectura/capacidad-y-crecimiento.md", "docs/referencia/variables-entorno.md", "docs/referencia/alertas.md"]
  brief: |
    ADR-005: añade ADR-035 a la línea de Estado, cambia "los cuatro workers" por "los cinco
    workers (..., worker-owner)" en la línea de Decisión, y corrige la suma de `mem_limit` de
    5,76 a 6,14 GB. capacidad-y-crecimiento.md: separa los cuatro workers de mensajería
    (ADR-023) de worker-owner (ADR-035, sin tráfico de mensajería) en el resumen y en "Qué
    aguanta hoy", y actualiza el desglose de memoria de 8 GB a cinco workers (6.144 MB total).
    variables-entorno.md: "cuatro"→"cinco" workers locales; añade worker-owner a
    WORKER_DB_POOL_MAX (5), PYTHON_CPU_COUNT (4), SERVICE_NAME y al comando de ejemplo (línea
    84). alertas.md: "cuatro"→"cinco" en `container_image`; añade worker-owner a los servicios
    esperados. Valores reales en deploy/compose/compose.prod.yaml:262-274.
  integrate: pr
  acceptance:
    AC-01: manual
    AC-02: manual
    AC-03: manual
    AC-04: "make docs-check"
```

## Risks and open questions

- `ADR-001` y `ADR-023` tienen el mismo desfase ("cuatro workers" citando un estado ya superado
  por ADR-035) pero quedaron fuera del alcance pedido: alguien debería decidir si se amplían con
  una nota de "Estado" como la de ADR-005, o si se dejan como registro histórico puro.
