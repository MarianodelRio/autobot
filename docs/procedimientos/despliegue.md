# Despliegue: de commit a producción

Cómo llega un commit de `main` a la VPS: qué comprueba el CI, qué publica, cómo se corta
una versión, quién aprueba y qué hace `deploy/scripts/deploy.sh` paso a paso, incluido el
rollback automático. Léelo antes del primer despliegue o cuando uno falle. Preparar la VPS
(una sola vez) está en [servidor.md](servidor.md); volver a una versión anterior, en
[../incidencias/volver-atras.md](../incidencias/volver-atras.md).

!!! warning "Aprobaciones"
    Ningún agente despliega a producción ni ejecuta comandos contra el servidor
    (`AGENTS.md`); solo lee su estado con el [MCP de solo lectura](mcp.md). Despliega siempre una persona, y el entorno `production` de GitHub
    exige además la aprobación de un revisor.

## Objetivo, cuándo y requisitos

- **Objetivo:** poner en la VPS una versión concreta, ya probada, con imágenes
  inmutables, sin ventana de descarga y con vuelta atrás automática. Cada versión se
  identifica por un tag semver (`vMAJOR.MINOR.PATCH`), nunca por el SHA del commit
  ([ADR-037](../arquitectura/adr/ADR-037-desplegar-por-tag-de-version.md)).
- **Cuándo:** cada vez que `main` tenga algo que publicar, la persona corta una versión
  nueva y la despliega. No hay despliegue automático.
- **Requisitos:** CI en verde para el commit que se etiqueta; VPS instalada
  ([servidor.md](servidor.md)); `gh` autenticado en tu portátil; la clave de operación SSH
  (alias `autobot` en `~/.ssh/config`, o `HOST=<alias>`) solo para `make rollback`,
  `make backup-now` y `make prod-*`.

## Chuleta: sacar una versión

Todo desde el portátil, en el clon del repo. El detalle de cada paso está en las secciones
siguientes.

1. **Integrar en `main`:** el cambio va en su rama y su PR; con el CI del PR en verde, la persona
   lo integra con merge commit (`gh pr merge --merge --delete-branch`; un agente nunca lo ejecuta) y
   `git switch main && git pull`.
2. **Esperar al CI** (15-20 min):

    ```bash
    gh run watch $(gh run list --workflow ci.yml --branch main --limit 1 --json databaseId -q '.[0].databaseId') --exit-status
    ```

3. **Cortar la versión:** `make release VERSION=1.2.3` (se niega si el CI del commit no
   está en verde; crea y empuja el tag `v1.2.3`, que dispara `release.yml` y re-etiqueta
   las imágenes ya publicadas sin reconstruirlas).
4. **Lanzar:** `make deploy TAG=v1.2.3` (comprueba de nuevo que el tag existe, que es
   ancestro de `origin/main` y que el CI de su commit está en verde).
5. **Aprobar** en GitHub: «Review deployments» → `production` → «Approve and deploy».

    ```bash
    gh run view --web $(gh run list --workflow deploy.yml --limit 1 --json databaseId -q '.[0].databaseId')
    ```

6. **Seguir** el despliegue (1-3 min) con el mismo `gh run watch` sobre `deploy.yml`.
7. **Comprobar:** llega «🟢 Desplegado v1.2.3» al chat de avisos; en el panel, Sistema
   muestra la versión nueva con una línea `deployed`; `curl https://<PUBLIC_HOST>/health`
   da 200; y lo que arreglaba el cambio funciona.

Si falla antes de cambiar la imagen, sigue la anterior (🔴 `deploy_aborted`); si falla después,
vuelve sola a la anterior (🔴 `deploy_rollback`). Para volver tú: `make rollback`
([volver atrás](../incidencias/volver-atras.md)). El esquema de la base nunca vuelve atrás: por
eso las migraciones solo añaden.

## Visión de conjunto

```mermaid
flowchart TD
    A[push a main] --> Z["CI: changes decide qué jobs pesados repetir"]
    Z --> B[CI: lint, audit, forbidden-terms y, si hacen falta, test, panel, deploy-smoke]
    B -->|ninguno en rojo| C[job image: autobot y autobot-panel por SHA en GHCR]
    C --> R["make release VERSION=: crea y empuja el tag vX.Y.Z"]
    R --> S["workflow release.yml: re-etiqueta las imágenes del SHA, sin reconstruir"]
    S --> D["make deploy TAG=vX.Y.Z: CI verde para el commit del tag"]
    D --> E[gh workflow run deploy.yml]
    E --> F[entorno production: aprobación de un revisor]
    F --> G["comprobaciones: el tag es ancestro de main y docker manifest inspect"]
    G --> H["SSH con clave restringida: ssh-deploy.sh"]
    H --> I[deploy.sh en la VPS]
    I -->|sano| J[deployed: deploys.jsonl y aviso]
    I -->|falla antes de cambiar imagen| K[abort: imagen anterior, aviso]
    I -->|falla tras cambiarla| L[rollback automático a la imagen anterior]
```

## 1. CI (`.github/workflows/ci.yml`)

Se ejecuta en cada `push` a `main` y en cada pull request. En ramas distintas de `main`
cancela la ejecución anterior; en `main` no. Primero, `changes`
(`deploy/scripts/ci_cambios.py`) decide qué jobs pesados hacen falta. Los demás corren
siempre, en paralelo, y `image` espera a todos:

- **En un PR**, según los ficheros que cambian: `test` se salta si el cambio solo toca
  `.factory/`, `.claude/`, `.agents/`, `apps/panel/` (salvo `openapi.json`) o los `.md` de la
  raíz; `panel`, si no toca `apps/panel/`; `deploy-smoke`, si no toca `deploy/`,
  `apps/backend/`, `.github/` ni el `Dockerfile` o el `Caddyfile` del panel. Un cambio en
  `ci.yml` los pasa todos.
- **En un push a `main`** que integra un PR, si el árbol del commit es idéntico al de la
  cabeza del PR (el PR estaba al día con `main`) y su CI terminó en verde, no repite ninguno
  de los tres: solo corren los baratos e `image`. Si no, en un push directo o con un PR
  desactualizado, decide por los ficheros, como en un PR, frente al commit anterior.
- Ante cualquier duda (sin base, error de git o de la API de GitHub) los pasa todos. Un job
  saltado no bloquea `image`; uno que falla, sí.

| Job | Qué comprueba |
|---|---|
| `lint` | Que no haya datos de clientes ni ficheros de `var/` en git; `ruff check` y `ruff format --check`; `shellcheck` de `deploy/scripts/*.sh`, `deploy/postgres/*.sh` y `apps/backend/src/tools/*/*.sh`; `mypy`; `import-linter` (capas de `core`, `integrations` y `packs`) |
| `test` | PostgreSQL 18 de servicio con los roles de `init-roles.sh`; `pytest` con 4 workers de xdist, cada uno con su base de test (`test_autobot_gw0` a `gw3`); `makemigrations --check` y `lintmigrations`; que `apps/panel/openapi.json` esté al día con el backend |
| `changes` | Decide qué jobs pesados hacen falta (arriba); no comprueba nada |
| `audit` | `pip-audit` sobre las dependencias bloqueadas de `uv.lock` y `pnpm audit --prod --audit-level high` sobre las del panel. Corre siempre |
| `secrets-scan` | `gitleaks` sobre todo el historial de git, con `.gitleaks.toml` |
| `image-scan` | Solo en PR: construye las dos imágenes y las analiza con Trivy, en paralelo con los demás jobs |
| `dockerfile-lint` | `hadolint` sobre los dos Dockerfile y `actionlint` sobre los workflows |
| `forbidden-terms` | `deploy/scripts/check-forbidden-terms.py`: ningún fichero versionado contiene nombres de clientes reales (solo se guardan sus hashes) |
| `panel` | En `apps/panel/`: tipos de la API (`schema.d.ts`) y `routeTree.gen.ts` versionados y al día, `biome`, `tsc`, `vitest` y el build |
| `deploy-smoke` | Que `compose.yaml` + `compose.prod.yaml` y los de local sean válidos; que los dos Caddyfile pasen `caddy validate` con las imágenes reales; que `make restore-test` (copia de seguridad y restauración completas) funcione sobre la imagen recién construida |

!!! note
    La versión de `uv` del CI sale de la línea `FROM ghcr.io/astral-sh/uv:…` de
    `apps/backend/Dockerfile`, y las de Caddy salen de `compose.prod.yaml` y de
    `apps/panel/Dockerfile`: al subir una de esas versiones, el CI la valida sola.

### Jobs `image-scan` e `image`

Los dos usan la acción local `.github/actions/build-scan-images`: construyen dos imágenes
con la caché de GitHub Actions y las analizan con Trivy. En un PR corre `image-scan`, sin
esperar a los tests y sin publicar nada. En `main` corre `image`, que espera a todas las
puertas y, solo si el análisis pasa, publica las mismas imágenes que ha construido y
analizado en ese job. Se etiquetan con el SHA completo:

- `ghcr.io/<propietario>/autobot:<sha>` desde `apps/backend/Dockerfile`: web y workers.
- `ghcr.io/<propietario>/autobot-panel:<sha>` desde `apps/panel/Dockerfile`: la SPA y su
  Caddy, [compilado en el repo](../arquitectura/seguridad-y-secretos.md#caddy-del-panel-compilado-en-el-repo)
  (la primera construcción, sin caché, tarda unos minutos más).

Trivy falla con cualquier vulnerabilidad HIGH o CRITICAL con arreglo disponible. Las capas de
parches del sistema (Debian en el backend, Alpine en el Caddy del panel) se rehacen a diario
(`SECURITY_UPDATES_DATE`), y una excepción solo se
admite en `.trivyignore`, con su motivo y una fecha de caducidad. Solo se publican en los
`push` a `main`, con etiquetas inmutables por SHA; es la base sobre la que se corta
una versión (siguiente sección). El SHA nunca se usa para desplegar
([ADR-037](../arquitectura/adr/ADR-037-desplegar-por-tag-de-version.md)).

### Workflow `release.yml`: re-etiquetar una versión

Disparado por `push` de un tag `v*.*.*` (lo crea y empuja `make release`, nunca a mano).
Comprueba que el tag es ancestro de `origin/main` y que las imágenes `:<sha>` del commit
etiquetado ya existen en GHCR; si ambas cosas se cumplen, copia cada manifiesto al tag de
versión con `docker buildx imagetools create` — **nunca reconstruye ni vuelve a
escanear**: la imagen publicada con el tag es bit a bit la misma que pasó Trivy en `main`.
Si el tag no es ancestro de `main` o las imágenes del SHA no existen, falla sin publicar
nada.

## 2. De `make deploy` a la VPS

1. **`make release VERSION=x.y.z`** (desde el portátil) comprueba que el commit a etiquetar
   (`origin/main` por defecto, o `SHA=<commit>` si hay que etiquetar uno concreto) tiene el
   CI en verde, y hace `git tag vx.y.z` + `git push origin vx.y.z`. Ese push dispara
   `release.yml` (arriba).
2. **`make deploy TAG=v<x.y.z>`** exige un tag semver existente en `origin` y ancestro de
   `origin/main`, comprueba que el CI de su commit terminó en `success` y lanza
   `gh workflow run deploy.yml -f tag=v<x.y.z>`.
3. **Workflow `deploy.yml`:** espera la aprobación del entorno `production` (restringido a
   `main`); un segundo despliegue espera al primero; comprueba que el tag existe, que es
   ancestro de `origin/main` y que sus dos imágenes (ya re-etiquetadas por `release.yml`)
   existen en GHCR (si no, no toca la VPS); y entra por SSH como `deploy` con
   `DEPLOY_SSH_KEY`.
4. **`ssh-deploy.sh`:** la clave de CI va en `authorized_keys` con
   `restrict,command=".../ssh-deploy.sh"`, así que solo puede ejecutar
   `deploy.sh <tag>`. Antes toma el candado `var/.deploy.lock`, exige un árbol limpio, se
   trae de `origin` ese tag y hace `git checkout --detach <tag>`, para que scripts, compose y Caddyfile sean los de
   ese commit.

!!! note "Primer despliegue por tag de un servidor desplegado por SHA"
    El `ssh-deploy.sh` instalado antes de [ADR-037](../arquitectura/adr/ADR-037-desplegar-por-tag-de-version.md)
    solo admite un SHA y rechaza lo que envía `deploy.yml`. Esa primera vez, la persona
    despliega a mano, como `deploy` en el servidor, cuando `release.yml` haya terminado:

    ```bash
    cd /srv/autobot && git fetch origin main --tags && git checkout --detach v1.0.0 && deploy/scripts/deploy.sh v1.0.0
    ```

    `deploy.sh` admite un SHA solo como versión **anterior** (`var/.deployed-sha`), así que
    si el tag falla vuelve solo a esa versión. Una vez desplegado el tag, `make rollback` no
    puede volver a un SHA: un problema posterior se corrige con una versión nueva. Los
    siguientes despliegues van con `make deploy TAG=…`.

## 3. Qué hace `deploy.sh`

Se ejecuta en `/srv/autobot` como `deploy` (nunca root) y sobrevive a un corte de SSH. Las
ideas importantes:

- **Un solo despliegue a la vez** (`flock` sobre `var/.deploy.lock`) y ninguno si existe
  `var/.frozen` (lo pone [traslado.md](traslado.md) en el servidor de origen).
- **`ensure-env.sh`** genera los secretos internos que falten y **nunca inventa**
  credenciales externas: si falta una, aborta y la nombra. `SECRETS_ENCRYPTION_KEY` nunca
  se genera (ADR-022).
- **Volcado previo a migrar:** si hay migraciones pendientes, `pg_dump` a
  `var/backups/pre-migrate.dump` (se borra a las 48 h).
- **Migrar sin bloquear el tráfico:** `migrate` con `lock_timeout=5s`; si una migración
  tendría que esperar un candado, falla y el despliegue aborta. Después, `apply_grants`,
  `tenant_config validate --all` y `seed_demos`, todo desde `web-panel`, el único servicio
  con la conexión `owner` ([ADR-020](../arquitectura/adr/ADR-020-api-del-panel-aparte.md)).
- **Cambio de imagen** de `web`, `web-panel`, los cinco workers y `panel`, y
  **comprobación de salud**: `/health/internal` sin más negocios degradados que antes,
  workers sin reinicios durante ~10 s y `panel`/`web-panel` sanos.
- **Caddy** se recarga solo si cambió `deploy/caddy/Caddyfile`. Ese Caddy público solo
  reenvía una lista cerrada de rutas (los webhooks y `/health`); el panel tiene su propio
  Caddy y solo se alcanza por túnel ([ADR-020](../arquitectura/adr/ADR-020-api-del-panel-aparte.md)).
- **Registro:** `var/.deployed-sha` (contiene el tag desplegado, p. ej. `v1.2.3`), una
  línea en `var/state/ops/deploys.jsonl` (la que muestra el panel en Sistema) y el aviso
  `deploy_ok`. Por último comprueba `https://$PUBLIC_HOST/health`; si falla, solo avisa.

### Si algo falla

| Dónde falla | Qué pasa | `result` en `deploys.jsonl` |
|---|---|---|
| Antes de empezar (`.env` incompleto, `var/.deployed-sha` inválido) | No se toca nada: devuelve el checkout a la versión previa, si se conoce; aviso `deploy_aborted`, si el entorno permite enviarlo | `aborted` |
| Servidor congelado por un traslado (`var/.frozen`) | Se niega y devuelve el checkout a la versión previa, sin aviso | — |
| Antes de cambiar la imagen (descarga, volcado, migración) | `abort`: sigue la imagen anterior; devuelve el checkout a la versión previa; reaplica `apply_grants`; aviso `deploy_aborted` | `aborted` |
| Tras cambiar la imagen (salud) | `rollback`: vuelve a la imagen y checkout previos, repite las comprobaciones, aviso `deploy_rollback` | `rolled_back`, o `rollback_failed` si tampoco arranca |
| Misma versión y sin recuperar salud | Sale con error | `rollback_failed` |

!!! warning "El esquema no se revierte"
    `abort` y `rollback` devuelven el **código**, nunca el esquema de la base de datos.
    Si una migración ya aplicada hay que deshacerla, el volcado previo está en
    `var/backups/pre-migrate.dump` (restauración manual, con aprobación humana). Si
    `rollback_failed`, hace falta un operador: ver
    [../incidencias/volver-atras.md](../incidencias/volver-atras.md).

La primera vez (sin versión previa) un fallo tras cambiar la imagen no tiene a qué volver:
exige actuación del operador.

## 4. Después del despliegue

Verificación:

1. El job de GitHub termina en verde y `deploys.jsonl` tiene una línea `deployed`
   (también en el panel, Sistema, historial de despliegues).
2. `curl https://<PUBLIC_HOST>/health` devuelve 200 desde fuera.
3. `make prod-compose ARGS="ps"` muestra los once servicios (`caddy`, `web`,
   `web-panel`, `worker-inbound`, `worker-calendar`, `worker-periodic`, `worker-outbound`,
   `worker-owner`, `panel`, `db`, `victorialogs`) en marcha.
4. Una consulta al bot de demo responde.

### Cambiar `.env` sin desplegar

`.env` solo se lee al crear los contenedores. Tras editarlo en la VPS (como `deploy`, en
`/srv/autobot`), recrea lo que lo usa; compose solo recrea los contenedores cuyo entorno
cambió:

```bash
# en la VPS, como deploy, en /srv/autobot
deploy/scripts/compose.sh up -d --no-deps web web-panel worker-inbound worker-calendar worker-periodic worker-outbound worker-owner
# o, desde el portátil
make prod-compose ARGS="up -d --no-deps web web-panel worker-inbound worker-calendar worker-periodic worker-outbound worker-owner"
```

### Comandos de operación en el servidor

Nunca `docker compose ...` a pelo: sin la versión desplegada ni `--env-file` falla.

| Para | En la VPS (como `deploy`, en `/srv/autobot`) | Desde el portátil |
|---|---|---|
| Un comando de `manage.py` en una imagen nueva (`run --rm web-panel`) | `deploy/scripts/manage.sh <comando> [args]` | `make prod-manage CMD="<comando> [args]"` (`TTY=1` si pregunta algo) |
| Cualquier otro `docker compose` (`ps`, `logs`, `exec`, `up`) | `deploy/scripts/compose.sh <args>` | `make prod-compose ARGS="<args>"` (`TTY=1` si es interactivo) |

Ambos usan el tag de `var/.deployed-sha` y el `.env` de la raíz (`deploy/scripts/lib.sh`).
`manage.sh` ejecuta `python manage.py <comando>` en `web-panel`, que tiene la conexión `owner`.

## 5. Timers de systemd

Instalados por `bootstrap-server.sh`; los servicios se ejecutan como `deploy` en
`/srv/autobot`.

| Timer | Frecuencia | Hace |
|---|---|---|
| `autobot-backup.timer` | cada hora (con hasta 5 min de retraso aleatorio); el servicio tiene un límite de 2 h | `backup.sh`: volcado a restic. Detalle en [restaurar.md](restaurar.md) |
| `autobot-containers.timer` | cada minuto | `containers.sh`: instantánea de contenedores para el panel |
| `autobot-prune.timer` | a diario (hasta 30 min de retraso aleatorio) | `prune.sh`: borra imágenes Docker sin usar de más de 24 h, `pre-migrate.dump` de más de 48 h y cualquier `pre-migrate.dump.tmp`; espera al candado de despliegue |
| `autobot-watchdog.timer` | cada 5 min | `watchdog.sh`: vigilante del host, independiente de la base y de Django; ver la sección siguiente |

Estado: `systemctl list-timers 'autobot-*'`; `systemctl is-enabled autobot-prune.timer`.

### Vigilante del host (`watchdog.sh`)

Lo único que avisa aunque la base de datos, Django o el panel estén caídos: usa solo
`bash`, `curl`, `df` y `docker`, y escribe directamente a Telegram con el bot de avisos
(`NOTIFY_BOT_TOKEN` y `OPS_TELEGRAM_CHAT_ID` de `.env`, los mismos que las alertas de ops;
el token viaja por stdin a `curl`, nunca en argumentos ni en la salida). Avisa si:

| Condición | Umbral |
|---|---|
| Disco | más del 90 % usado según el espacio disponible para `deploy` (`AUTOBOT_WATCHDOG_DISK_PCT`) |
| Base de datos | el contenedor `db` no está `running` y `healthy` |
| Instantánea del host | `var/state/ops/containers.json` (la escribe `containers.sh` cada minuto) sin actualizarse más de 15 min (`AUTOBOT_WATCHDOG_STALE_MIN`): fallan los timers, Docker o el disco |

Cada condición avisa **una vez por hora** (`AUTOBOT_WATCHDOG_REPEAT_SECS`; estado en
`var/state/watchdog/`) y una vez más al recuperarse. Durante un despliegue o una
restauración se omiten las dos últimas (el disco se vigila siempre). Si falta el bot en
`.env`, lo dice por el diario y no hace nada: `journalctl -u autobot-watchdog.service`.
Nada en disco registra la última pasada de `ops_check` (su latido va directo a
Healthchecks), así que un worker colgado lo sigue detectando el check externo
(`HEALTHCHECKS_PING_URL`).

## 6. Dónde están los logs

| Qué | Dónde |
|---|---|
| Salida de `deploy.sh` | El log del job `Deploy` en GitHub Actions y `var/deploy.log` en el servidor (se conserva aunque la conexión SSH se corte; rota a `deploy.log.1` pasado 1 MiB) |
| Historial de despliegues | `var/state/ops/deploys.jsonl` y el panel (Sistema) |
| Logs técnicos de `web` y workers | Panel, Logs, pestaña Técnicos (VictoriaLogs, 31 días, máx. 5 GiB) |
| Logs de un contenedor, incluido el acceso de Caddy | `deploy/scripts/compose.sh logs --tail=100 <servicio>` (json-file, 5 ficheros de 20 MB por contenedor) |
| Timers | `journalctl -u autobot-backup.service` (o `-containers`, `-prune`) en la VPS |
| Trazas de excepciones | Sentry, si `SENTRY_DSN` está puesto |

Qué hay en cada fichero de `deploy/`: [mapa del código](../arquitectura/mapa-del-codigo.md#despliegue-deploy).
Variables de entorno: [../referencia/variables-entorno.md](../referencia/variables-entorno.md).
Comandos: [../referencia/comandos.md](../referencia/comandos.md).

## Dónde está el código

`.github/workflows/ci.yml`, `.github/workflows/release.yml`,
`.github/workflows/deploy.yml`, `Makefile` (sección Producción), `deploy/`,
`apps/backend/Dockerfile`, `apps/panel/Dockerfile` y `apps/panel/Caddyfile`.
