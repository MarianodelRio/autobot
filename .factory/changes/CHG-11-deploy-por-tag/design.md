# CHG-11 — Desplegar por tag de versión (v1.0.0 como primera)

## Context

Hoy el despliegue identifica cada versión por el SHA completo (40 hex) de un commit de
`main`:

- `ci.yml` (job `image`) publica en GHCR `ghcr.io/<owner>/autobot:<sha>` y
  `autobot-panel:<sha>` en cada push a `main` con CI verde (`docs/procedimientos/despliegue.md`).
- `make deploy [SHA=]` (`Makefile:287-296`), sin `SHA`, hace `git fetch` y usa
  `origin/main`; comprueba que el CI de ese SHA es `success` y lanza
  `gh workflow run deploy.yml -f sha=`.
- `deploy.yml` valida que el input es 40 hex, que es ancestro de `origin/main` y que
  las dos imágenes existen en GHCR (`docker manifest inspect ...:$SHA`), y entra por SSH
  con una clave restringida.
- `ssh-deploy.sh` (el forced command instalado en `authorized_keys` del servidor, **el que
  está en el checkout de `/srv/autobot` en el momento de cada conexión SSH, no el del commit
  que se está desplegando**) solo deja ejecutar `deploy/scripts/deploy.sh <40-hex>`; hace
  `git fetch`, comprueba ancestro de `main` y **primero** `git checkout --detach <sha>` y
  **después** `exec deploy.sh <sha>` — el checkout cambia de versión antes de que `deploy.sh`
  reciba el argumento.
- `deploy.sh` valida de nuevo el formato (40 hex) y la validez de `var/.deployed-sha`
  (línea ~54, el fichero que queda en disco del despliegue anterior), exporta `SHA`, que
  `deploy/compose/compose.prod.yaml:43,278` interpola en `image: ...:${SHA}` y en
  `RELEASE_SHA` (línea 34); registra el SHA en `var/.deployed-sha` y en
  `var/state/ops/deploys.jsonl` (campos `sha`/`previous`).
- `rollback_target.py` y `make rollback` leen `deploys.jsonl` y redespliegan el
  `previous` de la última entrada `deployed`, sin asumir ningún formato concreto.
- `.factory/config.toml` tiene `deploy_command = "make deploy SHA={sha}"` en
  `[[environments]]` (lo usa `/factory-deploy` para dar el comando) y las categorías de
  aprobación `infra` (`deploy/*`, `.github/workflows/*`, ...) e `infra_make` (líneas del
  Makefile que empiezan por `deploy|rollback|...:` o mencionan `ssh|deploy\.(sh|yml)|...`).
- `RELEASE_SHA` (`apps/backend/src/config/settings.py:314`) se usa para mostrar la
  versión desplegada (panel «Sistema», `system-page.tsx`), para comparar la imagen real
  de cada contenedor con la esperada (`autobot/ops/containers.py:319-329`, comparación de
  cadenas, sin asumir hex) y como `release` de Sentry/logs; `mcp/output.py:17` la trunca a
  12 caracteres para mostrarla corta.

Verificado: todas las comparaciones y el truncado tratan el identificador como una cadena
opaca; solo los puntos que **validan el formato 40-hex** (`ssh-deploy.sh`, `deploy.sh`,
`deploy.yml`, el regex de validez de `var/.deployed-sha`) y los que **generan**/**leen**
ese identificador (`ci.yml`, `Makefile`) dependen de que sea un SHA.

**El problema de arranque (hallado en la autorrevisión):** `ssh-deploy.sh` es el fichero
que *ya está instalado* en el servidor, no el del commit que se despliega; y su checkout
cambia *antes* de invocar `deploy.sh`. Si el mismo commit cambiara de golpe el regex de
`deploy.sh`/`ssh-deploy.sh` de «solo SHA» a «solo tag» y a la vez `deploy.yml`/`Makefile`
pasaran a enviar solo un tag, no habría ninguna combinación capaz de llevar ese commit al
servidor: el `ssh-deploy.sh` viejo (ya instalado) rechaza un tag, y el `deploy.sh` nuevo
(tras el checkout) rechaza el SHA de 40 hex con el que se le invocó. Además `v1.0.0` no
puede existir todavía en ese punto (se corta *después* de integrar el cambio). Por eso el
cambio se hace en tres oleadas (ver «Approach»), cada una desplegada a producción antes de
integrar la siguiente.

## Goal and scope

Sustituir el SHA por un tag de versión semántica (`vMAJOR.MINOR.PATCH`) como identificador
de todo despliegue, creado a mano por la persona sobre un commit de `main` con CI verde.
`v1.0.0` se crea sobre el commit que hoy está en producción, como primera versión.

**En alcance:**
- Nuevo comando para cortar una versión (`make release VERSION=`) que etiqueta y empuja el tag.
- Re-etiquetado (sin reconstruir) de las imágenes ya publicadas por SHA con el tag de versión,
  disparado al empujar un tag `v*.*.*`.
- `make deploy` exige un tag (ya no hay SHA suelto ni `origin/main` implícito); `deploy.yml`
  y `Makefile` validan y propagan un tag en vez de un SHA de 40 hex.
- Una oleada puente en `deploy.sh`/`ssh-deploy.sh` que acepta **ambos** formatos durante la
  transición (ver «Approach»), y una tarea final que cierra el puente y vuelve a exigir
  solo tag.
- `var/.deployed-sha` y `deploys.jsonl` pasan a contener el tag (mismo fichero y mismos
  campos: solo cambia el contenido, no el nombre, para no ampliar el radio del cambio).
- Paneles, MCP y logs muestran el tag donde hoy muestran el SHA.
- `.factory/config.toml`: `deploy_command` del entorno `production` y el patrón de
  `infra_make` (para que cubra también `release`).
- Documentación (`docs/procedimientos/despliegue.md`) y un ADR nuevo.

**Fuera de alcance:**
- Automatizar qué número de versión toca (conventional commits): se decidió a mano.
- Cambiar cuándo se construyen y escanean las imágenes (sigue siendo en cada push a `main`,
  igual que hoy): el tag solo añade un alias sobre una imagen que ya existe y ya se escaneó.
- Changelog o notas de versión: no pedido.
- Crear y empujar el tag `v1.0.0` en sí: es una acción sobre el repo compartido que hace la
  persona en el momento señalado de la oleada 2 (ver «Approach»), no una tarea de agente.

## Acceptance criteria

- AC-01: Dado un commit de `main` con CI verde, `make release VERSION=1.0.0` crea y empuja el
  tag `v1.0.0` sobre ese commit — verified by: manual (no hay `gh` real en el entorno de
  pruebas unitarias; mismo patrón que ya usa hoy `make deploy` con `gh run list`)
- AC-02: Dado un `VERSION` cuyo commit no tiene CI verde (o no está en `main`), `make release`
  se niega y no crea el tag — verified by: manual
- AC-03: Dado un tag `vX.Y.Z` empujado sobre un commit cuyas imágenes `:<sha>` ya existen en
  GHCR, el workflow de re-etiquetado publica `autobot:vX.Y.Z` y `autobot-panel:vX.Y.Z` con el
  mismo digest, sin reconstruir — verified by: manual (revisar el run del workflow y
  `docker manifest inspect` de ambos tags) — no hay runner de GHCR real en CI de este repo
- AC-04: Dado un tag `vX.Y.Z` que no es ancestro de `origin/main`, el workflow de
  re-etiquetado falla sin publicar nada — verified by: manual
- AC-05: `make deploy TAG=v1.0.0` se niega si el tag no existe, si no está en `main`, o si el
  CI de su commit no es `success`; sin `TAG=` se niega (ya no hay default) — verified by: manual
- AC-06: Oleada 1 (puente). `deploy.sh <identificador>` y `ssh-deploy.sh` aceptan tanto un
  SHA de 40 hex como un tag semver (`v1.2.3`); con cualquiera de los dos, el despliegue
  completa igual, exporta `SHA=<identificador>` para que compose resuelva la imagen por ese
  valor, y lo deja en `var/.deployed-sha` y como `sha`/`previous` en `deploys.jsonl` —
  verified by: `uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py`
- AC-07: Oleada 1 (puente). `var/.deployed-sha` con un SHA de 40 hex dejado por un despliegue
  anterior a este cambio sigue siendo válido (`previous_valid`) tras desplegar el puente —
  verified by: `uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py`
- AC-08: Oleada 3 (cierre). Tras cerrar el puente, `deploy.sh` vuelve a rechazar un SHA de
  40 hex (y cualquier formato que no sea `vMAJOR.MINOR.PATCH`) con el mismo mensaje de uso —
  verified by: `uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py`
- AC-13: Oleada 3 (cierre). Tras cerrar el puente, `ssh-deploy.sh` vuelve a rechazar el
  forced command con un SHA de 40 hex — verified by: `uv run --project apps/backend pytest apps/backend/tests/tools/test_ssh_deploy.py`
- AC-09: Dos despliegues seguidos del mismo identificador se siguen marcando `already`;
  volver al identificador anterior se sigue marcando `rollback` en `deploys.jsonl` (mismo
  comportamiento que hoy, con tags en vez de SHA) — verified by: `uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py`
- AC-10: El panel («Sistema») y la salida del MCP (`deployment`) muestran el tag desplegado
  tal cual (sin truncarlo como si fuera un SHA de 40 hex) — verified by: manual (panel)
- AC-11: `make docs-check` construye la documentación en modo estricto con
  `docs/procedimientos/despliegue.md` actualizado (incluidas las tres oleadas) y el ADR
  nuevo enlazado desde `docs/arquitectura/adr/README.md` — verified by: `make docs-check`
- AC-12: Los workflows de GitHub Actions nuevos o cambiados, el `Makefile`, y los ficheros de
  backend y de panel cambiados en esta serie (incluido `mcp/output.py`) siguen pasando
  `make lint` (incluye `actionlint`, `ruff` y el `check` del panel) — verified by: `make lint`

## Approach

**Elegido:** las imágenes se siguen construyendo, escaneando y publicando por SHA en cada
push a `main`, exactamente como hoy (es la única garantía de que lo que se etiqueta como
versión es justo lo que pasó Trivy en ese commit). Un tag de versión es un alias que un
workflow nuevo, disparado por `push: tags: ['v*.*.*']`, copia sobre el manifiesto ya
publicado (`docker buildx imagetools create`, sin `docker build`), tras comprobar que el tag
es ancestro de `origin/main` y que las imágenes `:<sha>` de ese commit existen.

Por el problema de arranque descrito en «Context», el cambio se despliega a producción en
**tres oleadas separadas**, cada una integrada en `main` y **desplegada a producción antes
de integrar la siguiente** (esto es una secuencia operativa, no algo que `depends_on` exprese
por sí solo — se señala explícitamente en cada tarea y en `docs/procedimientos/despliegue.md`):

1. **Oleada 1 — puente (CHG-11.1):** `deploy.sh` y `ssh-deploy.sh` empiezan a aceptar
   **tanto** un SHA de 40 hex **como** un tag semver; la validez de `var/.deployed-sha`
   también acepta ambos formatos. `deploy.yml`, `Makefile` y el resto de la cadena **no
   cambian todavía**: se sigue desplegando por SHA exactamente como hoy. Es 100%
   retrocompatible — se integra y se despliega con el proceso actual, sin ningún paso
   manual nuevo.
2. **Oleada 2 — nueva cadena (CHG-11.2, CHG-11.3, CHG-11.4):** una vez la oleada 1 está en
   producción (el servidor ya acepta un tag), se integran y despliegan los workflows, el
   Makefile y el panel. Este despliegue de la oleada 2 es, por tanto, el primer despliegue
   real por tag — y es el momento en el que la persona corta `v1.0.0` sobre ese commit con
   `make release VERSION=1.0.0` y lo despliega con `make deploy TAG=v1.0.0`. El puente de la
   oleada 1 (que sigue instalado) acepta ese tag sin problema.
3. **Oleada 3 — cierre (CHG-11.6):** una vez confirmado un despliegue por tag en producción,
   se retira la aceptación del formato SHA de 40 hex en `deploy.sh`/`ssh-deploy.sh`, volviendo
   a dejar un único formato válido (tag semver), que es el estado final pedido: ningún
   despliegue, ni de emergencia, acepta un SHA suelto.

El resto de la cadena (`var/.deployed-sha`, `deploys.jsonl`, comparaciones de
`RELEASE_SHA`) ya funciona igual para ambos formatos sin más cambios, porque trata el
identificador como una cadena opaca. No se renombran variables ni ficheros (`SHA`,
`.deployed-sha`, `RELEASE_SHA`): siguen existiendo pero ahora contienen un tag, no un SHA.
Motivo: son usados en una docena de sitios (`restore.sh`, `backup.sh`, `server-migrate.sh`,
el panel, el MCP...) que tratan el valor como una cadena opaca; renombrarlos no cambia ningún
comportamiento y sí amplía mucho el radio del cambio sin necesidad.

**Alternativas consideradas:**
- **Un solo commit que cambie todo a la vez:** es la opción más simple de leer, pero es
  justo la que no se puede desplegar (ver «Context»); descartada.
- **Reconstruir/volver a escanear la imagen al etiquetar:** más simple de explicar, pero
  escanear dos veces el mismo código no añade garantías y duplica minutos de CI en cada
  release; además la imagen publicada por el tag ya no sería bit a bit la que pasó por PR.
- **Renombrar `SHA`/`RELEASE_SHA`/`.deployed-sha` a `VERSION`/`.deployed-version`:** más
  claro a primera vista, pero toca ~15 ficheros (scripts de operación, tests, docs,
  `settings.py`, el panel, el MCP) sin cambiar ningún comportamiento. Se deja para un cambio
  aparte si en algún momento la confusión es real.
- **Publicar imágenes solo al etiquetar (no en cada push a `main`):** dejaría de escanear con
  Trivy cada commit de `main` (hoy lo hace el job `image`), perdiendo la señal continua de
  vulnerabilidades; se descarta.
- **Dejar el puente abierto permanentemente** (aceptar SHA y tag para siempre en
  `deploy.sh`/`ssh-deploy.sh`): evita la oleada 3, pero reabre exactamente la vía de
  emergencia por SHA suelto que se decidió no tener; se descarta.

**Decisión a registrar como ADR:** sustituir el SHA de commit por un tag semver como
identificador de despliegue, con su transición en tres oleadas — ADR nuevo en
`docs/arquitectura/adr/`, sin número reservado aún (lo asigna quien lo escriba, siguiendo el
siguiente libre en `README.md`).

## Constraints

- C-01: En el estado final (tras la oleada 3), ningún despliegue — ni siquiera un hotfix
  urgente — acepta un identificador que no sea un tag `vMAJOR.MINOR.PATCH` ya existente en
  el remoto y ancestro de `main`.
- C-02: El workflow de re-etiquetado nunca construye imagen nueva: solo copia el manifiesto
  ya publicado y escaneado por SHA.
- C-03: CHG-11.1, CHG-11.2, CHG-11.3 y CHG-11.6 tocan ficheros de las categorías
  `[approvals.categories.infra]` o `[approvals.categories.infra_make]` de
  `.factory/config.toml`; cada una necesita `swfactory task approve-category` antes de
  `task finish` (`AGENTS.md`, «Reglas obligatorias»: cambios en infraestructura del servidor).
- C-04: Las oleadas se integran y despliegan a producción **en orden** (1, luego 2, luego 3);
  no se integra el código de una oleada posterior en `main` mientras la anterior no esté
  desplegada en producción. Esto lo vigila la persona (ningún agente despliega a producción).

## Backward compatibility and rollback

`var/.deployed-sha` y `deploys.jsonl` ya en el servidor tienen SHAs de 40 hex de despliegues
anteriores a este cambio; la oleada 1 (puente) los sigue validando sin tocarlos. A partir de
la oleada 2, los nuevos despliegues escriben un tag, y ambos formatos conviven sin problema en
el histórico de `deploys.jsonl` (el parseo no asume formato) ni en `rollback_target.py` (solo
compara cadenas). Si algo falla en cualquier oleada, revertir esa oleada en concreto (otro PR)
vuelve al estado anterior; como cada oleada se despliega y se confirma sana antes de integrar
la siguiente, un fallo nunca deja el servidor sin ninguna combinación válida de cliente/servidor.

## Implementation notes

- `deploy/scripts/deploy.sh` (oleada 1): cambiar el regex de validación del argumento y el de
  `var/.deployed-sha` (líneas ~46 y ~54) de `^[0-9a-f]{40}$` a
  `^([0-9a-f]{40}|v[0-9]+\.[0-9]+\.[0-9]+)$`. `export SHA="$target"` no cambia: sigue siendo
  lo que `compose.prod.yaml` interpola.
- `deploy/scripts/ssh-deploy.sh` (oleada 1): mismo cambio de regex en el forced command;
  `git fetch`, `git merge-base --is-ancestor`, `git cat-file -e` y `git checkout --detach`
  aceptan un tag igual que un SHA, así que no cambian de forma.
- `.github/workflows/deploy.yml` (oleada 2): input `sha` → `tag`; regex de validación
  `^v[0-9]+\.[0-9]+\.[0-9]+$`; `docker manifest inspect ...:$TAG` en vez de `:$SHA`; el resto
  (aprobación del entorno `production`, verificación de ancestro) sigue igual sustituyendo
  `$SHA` por `$TAG`.
- Nuevo workflow (oleada 2, p. ej. `.github/workflows/release.yml`), disparado por
  `push: tags: ['v*.*.*']`: comprobar `git merge-base --is-ancestor <tag> origin/main`, que
  `ghcr.io/<owner>/autobot:<sha-del-tag>` y `autobot-panel:<sha-del-tag>` existen, y
  `docker buildx imagetools create` para copiar cada una al tag de versión. Mismas
  credenciales de `packages: write` que el job `image` de `ci.yml`.
- `Makefile` (oleada 2): nuevo target `release` (VERSION=) que reutiliza la comprobación de CI
  verde que hoy tiene `deploy` y hace `git tag vVERSION <sha> && git push origin vVERSION`;
  `deploy` pasa a exigir `TAG=` (sin default a `origin/main`) y a resolver el SHA del tag
  localmente solo para la consulta `gh run list --commit`; `rollback` cambia
  `$(MAKE) deploy SHA=$$previous` por `$(MAKE) deploy TAG=$$previous` (con
  `git fetch --tags` antes de usar el tag).
- `.factory/config.toml` (oleada 2, junto con la tarea del Makefile): actualizar
  `[[environments]] deploy_command` de `"make deploy SHA={sha}"` a
  `"make deploy TAG={tag}"`; añadir `release` al patrón de
  `[approvals.categories.infra_make].content_patterns` (hoy no lo cubre: es una escritura
  sensible — crea y empuja un tag — que debe pasar por el mismo gate de aprobación).
- `apps/backend/src/autobot/mcp/output.py:17` (oleada 2, junto con la tarea del panel):
  revisar el truncado a 12 caracteres — con un tag corto (`v1.0.0`) no rompe nada, pero el
  comentario que lo justifica («como un SHA») queda desfasado; ajustar el comentario o quitar
  el truncado si ya no aporta nada con tags.
- Panel (oleada 2): `apps/panel/src/features/system/system-page.tsx` y cualquier etiqueta
  «SHA» visible pasan a decir «versión»; comprobar `apps/panel/openapi.json` si el campo
  tiene una descripción que mencione «SHA» (no hace falta cambiar el nombre del campo JSON,
  solo el texto visible).
- `deploy/scripts/deploy.sh`/`ssh-deploy.sh` (oleada 3, CHG-11.6): quitar la alternativa
  `[0-9a-f]{40}` del regex, dejando solo `^v[0-9]+\.[0-9]+\.[0-9]+$`. Esta tarea solo se
  integra y despliega después de confirmar en producción que la oleada 2 (el primer
  despliegue real por tag, `v1.0.0`) salió bien.
- Tests a actualizar: `apps/backend/tests/tools/test_deploy.py` y
  `apps/backend/tests/tools/test_ssh_deploy.py` usan `OLD = "a" * 40`, `NEW = "b" * 40`,
  `THIRD = "c" * 40` como identificadores. En CHG-11.1 (puente), añadir casos con un tag
  válido (p. ej. `"v1.0.0"`) junto a los existentes con SHA, probando que ambos formatos
  funcionan igual (AC-06, AC-07). En CHG-11.6 (cierre), cambiar `OLD`/`NEW`/`THIRD` a tags y
  añadir el caso que comprueba que un SHA de 40 hex ya **no** es válido (AC-08).
  `apps/backend/tests/tools/test_deploy_workflow.py` no cambia (verifica el pinning por SHA de
  las *acciones* del workflow, no el identificador de despliegue).
- Quién escribe cada cosa: `make release` y `make deploy` los ejecuta la persona desde su
  portátil (nunca un agente, por `AGENTS.md`); el workflow de re-etiquetado y `deploy.yml` los
  dispara GitHub Actions con el token del repo y la clave SSH de despliegue, igual que hoy.

## Tasks

```yaml
- id: CHG-11.1
  title: "Oleada 1 — puente: deploy.sh y ssh-deploy.sh aceptan SHA o tag"
  depends_on: []
  complexity: normal
  review: true
  scope: ["deploy/scripts/deploy.sh", "deploy/scripts/ssh-deploy.sh", "apps/backend/tests/tools/test_deploy.py", "apps/backend/tests/tools/test_ssh_deploy.py"]
  brief: |
    Cambiar el regex de validación de `deploy.sh` (argumento y `var/.deployed-sha`) y del
    forced command de `ssh-deploy.sh` de `^[0-9a-f]{40}$` a
    `^([0-9a-f]{40}|v[0-9]+\.[0-9]+\.[0-9]+)$` (acepta ambos formatos: puente de
    transición, ver Approach). No tocar la lógica de `git checkout --detach`,
    `merge-base --is-ancestor` ni `cat-file -e`: aceptan un tag igual que un SHA. Añadir
    casos de test con un tag válido junto a los existentes con SHA (AC-06, AC-07). Esta
    tarea toca `deploy/scripts/*`: cae en la categoría `infra` de
    `.factory/config.toml` y necesita `swfactory task approve-category` antes de
    `task finish`. Importante: este cambio se integra y se despliega a producción con el
    proceso actual (SHA, sin tocar aún `Makefile`/`deploy.yml`) antes de integrar
    CHG-11.2/CHG-11.3/CHG-11.4.
  acceptance:
    AC-06: "uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py"
    AC-07: "uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py"
    AC-09: "uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py"

- id: CHG-11.2
  title: "Oleada 2 — workflows de CI/CD por tag"
  depends_on: [CHG-11.1]
  complexity: normal
  review: true
  scope: [".github/workflows/deploy.yml", ".github/workflows/release.yml"]
  brief: |
    En `deploy.yml`, cambiar el input `sha` por `tag`, su regex de validación y el
    `docker manifest inspect` para usar `:$TAG`. Crear `release.yml` (push de tags
    `v*.*.*`): comprobar ancestro de `origin/main`, que las imágenes `:<sha>` del commit
    del tag existen en GHCR, y copiarlas al tag con `docker buildx imagetools create`
    (nunca reconstruir). Reusar el login a GHCR del job `image` de `ci.yml` como referencia.
    Categoría `infra` de `.factory/config.toml`: necesita `approve-category` antes de
    `task finish`. Solo se integra y despliega después de que CHG-11.1 esté en producción.
  acceptance:
    AC-03: manual
    AC-04: manual
    AC-12: "make lint"

- id: CHG-11.3
  title: "Oleada 2 — Makefile y config.toml: make release y make deploy por tag"
  depends_on: [CHG-11.1]
  complexity: normal
  review: true
  scope: ["Makefile", ".factory/config.toml"]
  brief: |
    Nuevo target `release` (VERSION=) que comprueba CI verde del commit de `origin/main`
    (reusar la consulta `gh run list` que ya tiene `deploy`) y hace `git tag vVERSION` +
    `git push origin vVERSION`. `deploy` exige `TAG=` (sin default implícito a
    `origin/main`); resolver el SHA del tag localmente solo para la consulta `gh run list
    --commit`. `rollback` pasa `TAG=$$previous` en vez de `SHA=$$previous`, con
    `git fetch --tags` antes. En `.factory/config.toml`: actualizar `deploy_command` del
    entorno `production` a `"make deploy TAG={tag}"` y añadir `release` al patrón de
    `[approvals.categories.infra_make]`. Categoría `infra_make`: necesita
    `approve-category` antes de `task finish`. Solo se integra y despliega después de que
    CHG-11.1 esté en producción.
  acceptance:
    AC-01: manual
    AC-02: manual
    AC-05: manual

- id: CHG-11.4
  title: "Oleada 2 — panel, MCP y logs muestran el tag en vez del SHA"
  depends_on: [CHG-11.1]
  complexity: trivial
  review: true
  scope: ["apps/panel/src/features/system/system-page.tsx", "apps/backend/src/autobot/mcp/output.py"]
  brief: |
    Cambiar las etiquetas visibles «SHA» por «versión» en la página Sistema del panel.
    Revisar el truncado a 12 caracteres de `mcp/output.py:17` (con un tag corto no rompe,
    pero el comentario que lo justifica queda desfasado): ajustar el comentario o quitar el
    truncado. No cambiar nombres de campos en `openapi.json` ni en las respuestas del MCP,
    solo el texto que ve la persona. Solo se integra y despliega después de que CHG-11.1
    esté en producción (no depende de CHG-11.2/CHG-11.3, pero sí del puente).
  acceptance:
    AC-10: manual
    AC-12: "make lint"

- id: CHG-11.5
  title: Documentación y ADR del cambio a tags
  depends_on: [CHG-11.1, CHG-11.2, CHG-11.3, CHG-11.4]
  complexity: normal
  review: true
  scope: ["docs/procedimientos/despliegue.md", "docs/arquitectura/adr/**", "docs/incidencias/volver-atras.md", "docs/referencia/comandos.md"]
  brief: |
    Reescribir en despliegue.md: la chuleta («sacar una versión» pasa a incluir
    `make release VERSION=`), la tabla de `ci.yml` (el job `image` sigue publicando por
    SHA; añadir el workflow nuevo de re-etiquetado) y «De make deploy a la VPS». Documentar
    explícitamente las tres oleadas y el orden obligatorio integrar→desplegar entre ellas
    (C-04), para quien ejecute CHG-11.6 más adelante. Redactar despliegue.md ya en términos
    del estado final (tras la oleada 3: un único formato de tag válido), con una nota aparte
    sobre el puente transitorio y cuándo se cierra; así CHG-11.6 no necesita volver a tocar
    la documentación. Registrar un ADR nuevo (siguiente número libre en
    docs/arquitectura/adr/README.md) con el contexto, la decisión, la transición en tres
    oleadas y las alternativas del Approach de este diseño. Revisar volver-atras.md y
    comandos.md por menciones sueltas a desplegar/revertir por SHA.
  acceptance:
    AC-11: "make docs-check"

- id: CHG-11.6
  title: "Oleada 3 — cierre: retirar la aceptación de SHA"
  depends_on: [CHG-11.2, CHG-11.3, CHG-11.4]
  complexity: trivial
  review: true
  scope: ["deploy/scripts/deploy.sh", "deploy/scripts/ssh-deploy.sh", "apps/backend/tests/tools/test_deploy.py", "apps/backend/tests/tools/test_ssh_deploy.py"]
  brief: |
    Quitar la alternativa `[0-9a-f]{40}` del regex de `deploy.sh` y `ssh-deploy.sh`, dejando
    solo `^v[0-9]+\.[0-9]+\.[0-9]+$` (cierre del puente de CHG-11.1). Cambiar
    `OLD`/`NEW`/`THIRD` de los tests a tags y añadir el caso que comprueba que un SHA de 40
    hex ya no es válido. Categoría `infra` de `.factory/config.toml`: necesita
    `approve-category` antes de `task finish`. **No integrar ni desplegar esta tarea hasta
    que la persona confirme en producción un despliegue real por tag** (el de CHG-11.2 con
    `v1.0.0`, ver Approach) — antes de eso, cerrar el puente dejaría el servidor sin ninguna
    combinación válida si algo del primer despliegue por tag falla y hay que repetirlo.
  acceptance:
    AC-08: "uv run --project apps/backend pytest apps/backend/tests/tools/test_deploy.py"
    AC-13: "uv run --project apps/backend pytest apps/backend/tests/tools/test_ssh_deploy.py"
```

## Risks and open questions

- La creación y el push del primer tag `v1.0.0` sobre el commit resultante de desplegar la
  oleada 2 no es una tarea: lo hace la persona, con `make release VERSION=1.0.0` ya
  implementado, en el momento señalado en «Approach» (es una escritura visible sobre el repo
  compartido; `AGENTS.md` pide que la ejecute la persona, nunca un agente).
- `docker buildx imagetools create` necesita que el runner tenga acceso a ambos tags en GHCR
  con el mismo login que usa el job `image` de `ci.yml`; si GHCR exige un scope distinto para
  leer+escribir manifiestos sin descargar la imagen, puede hacer falta ajustar permisos del
  `GITHUB_TOKEN` del workflow nuevo (a verificar en CHG-11.2, no bloquea el diseño).
- El orden obligatorio entre oleadas (C-04) depende de que la persona despliegue a
  producción entre la integración de CHG-11.1 y la de CHG-11.2/.3/.4, y otra vez entre esas y
  CHG-11.6. `swfactory` no modela ese tipo de dependencia (solo integración de código); queda
  documentado aquí, en los `brief` de las tareas y en despliegue.md como un paso manual de la
  persona, no como un `depends_on` que el sistema pueda bloquear por sí solo.
- No se ha localizado ningún otro sitio que valide el formato 40-hex del identificador de
  despliegue aparte de los ya listados; si `swfactory task verify`/la build encuentran
  alguno más, se añade a la tarea de la oleada que corresponda.
