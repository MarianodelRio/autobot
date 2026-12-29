# ADR-037 — Desplegar por tag de versión, no por SHA

**Estado:** aceptada

## Contexto

Hasta CHG-11, todo despliegue identificaba la versión en producción por el SHA completo
(40 hex) de un commit de `main`: `ci.yml` publicaba en GHCR `autobot:<sha>` y
`autobot-panel:<sha>` en cada push con CI verde; `make deploy` usaba `origin/main` o un
`SHA=` suelto; `deploy.yml` y `ssh-deploy.sh` solo aceptaban ese formato; y
`var/.deployed-sha`, `deploys.jsonl`, el panel («Sistema») y el MCP mostraban el SHA tal
cual.

Un SHA identifica sin ambigüedad una imagen, pero no dice nada por sí solo sobre qué hay
desplegado: para saber si producción lleva el arreglo de ayer hacía falta mirar el
historial de commits. Tampoco hay un paso explícito de «cortar una versión»: cualquier
commit verde de `main` podía desplegarse directamente, sin distinguir una release
deliberada de un commit cualquiera.

## Decisión

- **Un tag semver (`vMAJOR.MINOR.PATCH`), no el SHA, identifica cada despliegue.** La
  persona lo crea a mano con `make release VERSION=x.y.z` sobre un commit de `main` con CI
  en verde; `make deploy TAG=v<x.y.z>` es el único modo de desplegar (ya no hay SHA suelto
  ni `origin/main` implícito).
- **Las imágenes se siguen construyendo, escaneando y publicando por SHA en cada push a
  `main`**, exactamente como antes: es la única garantía de que lo que se etiqueta como
  versión es justo lo que pasó Trivy en ese commit. El tag es un alias que un workflow
  nuevo (`release.yml`, disparado por `push: tags: ['v*.*.*']`) copia sobre el manifiesto
  ya publicado con `docker buildx imagetools create`, sin reconstruir ni volver a escanear.
- **El resto de la cadena no cambia de forma**, solo de contenido: `var/.deployed-sha`,
  `deploys.jsonl` (campos `sha`/`previous`) y `RELEASE_SHA` siguen llamándose igual y
  siguen tratando el identificador como una cadena opaca, ahora con un tag dentro en vez de
  un SHA. No se renombran: lo usan cerca de una docena de sitios (scripts de operación,
  tests, panel, MCP) sin que el nombre cambie ningún comportamiento.
- **Transición en tres oleadas**, porque `ssh-deploy.sh` es el fichero que ya está
  instalado en el servidor en el momento de cada conexión SSH (no el del commit que se
  despliega) y hace el `git checkout` *antes* de invocar `deploy.sh`: un solo commit que
  cambiara a la vez el formato aceptado en el servidor y el que envía el cliente no tendría
  ninguna combinación capaz de completarse.
    1. **Puente (CHG-11.1):** `deploy.sh` y `ssh-deploy.sh` empiezan a aceptar tanto un SHA
       de 40 hex como un tag semver; el resto de la cadena sigue desplegando por SHA
       exactamente como antes. Es retrocompatible: se integra y se despliega con el
       proceso vigente, sin ningún paso manual nuevo.
    2. **Nueva cadena (CHG-11.2, CHG-11.3, CHG-11.4):** una vez el puente está en
       producción, se integran y despliegan `release.yml`, el `deploy.yml` por tag, el
       `Makefile` (`release`, `deploy`, `rollback`) y las etiquetas visibles del panel y el
       MCP. El despliegue de esta oleada es el primer despliegue real por tag: el momento
       en el que la persona corta `v1.0.0` sobre ese commit.
    3. **Cierre (CHG-11.6):** confirmado en producción un despliegue real por tag, se retira
       la aceptación del formato SHA de 40 hex en `deploy.sh`/`ssh-deploy.sh`, dejando un
       único formato válido. Esta oleada no se integra ni se despliega hasta confirmar la
       anterior: cerrar el puente antes dejaría el servidor sin ninguna combinación válida
       si hubiera que repetir el primer despliegue por tag.
    4. Las oleadas se integran y despliegan a producción en orden, y cada una espera a que
       la anterior esté en producción antes de integrar la siguiente; esto lo vigila la
       persona, porque ningún agente despliega a producción y `swfactory` no modela esa
       dependencia operativa.

**Actualización (2026-12-29):** las tres oleadas se integraron en `main` sin desplegar
ninguna, así que el puente nunca llegó al servidor. En su lugar, el primer tag lo despliega
la persona a mano en el servidor
([despliegue.md](../../procedimientos/despliegue.md#2-de-make-deploy-a-la-vps)) y `deploy.sh`
acepta un SHA solo como versión **anterior**, nunca como destino: hace falta para partir de
lo desplegado hasta ahora y para que el rollback automático pueda volver ahí.

## Alternativas consideradas

- **Un solo commit que cambie todo a la vez:** más simple de leer, pero es justo la opción
  que no se puede desplegar (ver «Decisión», problema de arranque entre `ssh-deploy.sh` y
  `deploy.sh`); descartada.
- **Reconstruir o volver a escanear la imagen al etiquetar:** más simple de explicar, pero
  escanear dos veces el mismo código no añade garantías, duplica minutos de CI en cada
  release, y la imagen publicada por el tag ya no sería bit a bit la que pasó por el PR.
- **Renombrar `SHA`/`RELEASE_SHA`/`.deployed-sha` a `VERSION`/`.deployed-version`:** más
  claro a primera vista, pero toca cerca de 15 ficheros (scripts de operación, tests, docs,
  configuración de Django, panel, MCP) sin cambiar ningún comportamiento; se deja para un
  cambio aparte si la confusión es real en la práctica.
- **Publicar imágenes solo al etiquetar, no en cada push a `main`:** dejaría de escanear con
  Trivy cada commit de `main`, perdiendo la señal continua de vulnerabilidades; descartada.
- **Dejar el puente abierto permanentemente** (aceptar SHA y tag para siempre): evita la
  oleada de cierre, pero reabre la vía de emergencia por SHA suelto que se decidió no
  tener; descartada.

## Consecuencias

- Todo despliegue (incluido un hotfix urgente) exige una versión ya cortada; ya no se puede
  desplegar un commit cualquiera de `main` sin pasar antes por `make release`.
- El panel, el MCP y los avisos muestran una versión legible (`v1.0.0`) en vez de un SHA de
  40 caracteres truncado.
- Cortar una versión es una acción visible sobre el repositorio compartido (crea y empuja
  un tag): la ejecuta la persona, nunca un agente, y cae en la categoría de aprobación
  `infra_make` cuando toca `Makefile` o `.factory/config.toml`.
- Mientras dura el puente (entre las oleadas 1 y 3), conviven en el histórico de
  `deploys.jsonl` y en `var/.deployed-sha` despliegues con SHA y con tag; ambos formatos se
  siguen validando y comparando como cadenas opacas, así que no hace falta ninguna
  migración de datos.

## Cuándo revisarla

Si en algún momento se automatiza qué número de versión toca (p. ej. conventional
commits) o se añade un changelog, conviene revisar si `make release` sigue siendo el único
punto de entrada o si conviene separar «calcular la versión» de «etiquetar y publicar». Si
la confusión entre el nombre `SHA`/`RELEASE_SHA` y su contenido real (un tag) resulta
costosa en la práctica, vale la pena reconsiderar el renombrado descartado arriba.
