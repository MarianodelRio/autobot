# CHG-4 — Panel: compilar Caddy con las dependencias corregidas

## Context

Verificado el 2026-12-17:

- Fallan los jobs `image-scan` (PR) e `image` (`main`) de `.github/workflows/ci.yml`, en el paso de `.github/actions/build-scan-images`. En `main` no se publica ninguna imagen, así que no hay nada nuevo que desplegar.
- Trivy encuentra 8 entradas HIGH en `usr/bin/caddy` de la imagen del panel: Go 1.27.3 (`CVE-2026-97044`, `-97047`, `-97048`, `-97049`, `-97050`, `-97053`) y `golang.org/x/net` 0.60.0 (`-97044`, `-97047`). La imagen del backend da 0.
- Los arreglos están en Go 1.27.5 y `golang.org/x/net` 0.64.0. Caddy 2.11.9 sigue siendo la última versión publicada y la imagen oficial no se ha reconstruido (caddy-docker#486, abierta).
- `apps/panel/Dockerfile` toma el binario de `caddy:2.11.9-alpine` (etapa `runtime`); `apk upgrade` solo parchea Alpine, no el binario.
- `.trivyignore` tiene además dos excepciones para el mismo binario (`CVE-2026-78661`, `CVE-2026-116591`), que caducan el 2026-12-31.
- Compilado fuera del repo (`golang:1.27.5-alpine`, Caddy 2.11.9 con los módulos estándar, `x/net` 0.64.0 y `klauspost/compress` 1.20.2), Trivy 0.76.2 da 0 HIGH/CRITICAL y `caddy version` responde `v2.11.9`. La compilación en frío tardó unos 5 minutos.

## Goal and scope

Que la CI vuelva a estar en verde corrigiendo la causa: la imagen del panel lleva un Caddy 2.11.9 compilado por nosotros con las dependencias corregidas.

Dentro: `apps/panel/Dockerfile`, un módulo Go mínimo en `apps/panel/caddy/`, `.trivyignore` y la documentación.

Fuera: el Caddy público (`deploy/compose/compose.prod.yaml`, `deploy/caddy/Caddyfile`), el despliegue y la CI. Sobre el Caddy público la persona ha decidido esperar a la imagen oficial y revisarlo el 2026-12-31.

## Acceptance criteria

- AC-01: Given el árbol confirmado, when se construye la imagen del panel y se escanea con Trivy sin `.trivyignore`, then no hay ninguna vulnerabilidad HIGH ni CRITICAL con arreglo — verified by: `docker build` desde `git archive HEAD` y `trivy image`.
- AC-02: Given la imagen construida, when se ejecuta `caddy build-info`, then muestra Go 1.27.5, `github.com/caddyserver/caddy/v2` v2.11.9, `golang.org/x/net` v0.64.0 y `github.com/klauspost/compress` v1.20.2, y `caddy version` empieza por `v2.11.9` — verified by: comando sobre la imagen.
- AC-03: Given la imagen construida, when arranca con las restricciones de `compose.prod.yaml` (sistema de ficheros de solo lectura, sin capacidades salvo `NET_BIND_SERVICE`, `no-new-privileges`, usuario sin privilegios, `/tmp` en tmpfs), then `/healthz` responde y `/` sirve la SPA — verified by: arranque del contenedor y peticiones HTTP.
- AC-04: Given `.trivyignore`, when se revisa, then no quedan las excepciones `CVE-2026-78661` ni `CVE-2026-116591` — verified by: búsqueda en el fichero.
- AC-05: Given `docs/arquitectura/seguridad-y-secretos.md`, when se lee, then explica que el Caddy del panel se compila en el repo, cómo se actualizan sus versiones, cuándo se vuelve al binario oficial y que el 2026-12-31 se revisan el binario del panel y la imagen del Caddy público — verified by: `make docs-check` y lectura en la revisión.

## Approach

Una etapa nueva en `apps/panel/Dockerfile` compila Caddy desde `apps/panel/caddy/` (`main.go`, `go.mod`, `go.sum`) y la etapa `runtime` copia ese binario sobre `/usr/bin/caddy`. Las versiones quedan fijadas en `go.mod`/`go.sum` y la imagen de Go por digest, como el resto de imágenes base.

Alternativas descartadas:

- Excepciones en `.trivyignore`: un solo fichero, pero deja el binario sin corregir y acumula excepciones.
- Esperar a la imagen oficial: sin fecha, y mientras tanto no se publica ninguna imagen.
- `xcaddy` o `go get` durante la construcción: las versiones transitivas no quedan fijadas en el repo.

Sin ADR: es una medida temporal sobre una dependencia, no cambia la arquitectura (ADR-005, ADR-010 y ADR-018 siguen igual).

## Constraints

- C-01: La versión de Caddy sigue siendo 2.11.9 con los módulos estándar; `apps/panel/Caddyfile` no cambia.
- C-02: La línea `FROM caddy:… AS runtime` conserva su forma: el job `deploy-smoke` la lee con `sed`.

## Backward compatibility and rollback

No cambian datos, configuración ni puertos. Llega a producción con el siguiente despliegue que haga la persona; volver atrás es desplegar el SHA anterior. Cuando Caddy publique una imagen con las correcciones, se quitan la etapa y `apps/panel/caddy/` y se sube el digest.

## Implementation notes

- Imagen de compilación: `golang:1.27.5-alpine@sha256:5f45016684b61f62471a0fb44e9f5db16a4583df2cd2897c8e601123415c124d`.
- `main.go`: importa `github.com/caddyserver/caddy/v2/cmd` y `_ github.com/caddyserver/caddy/v2/modules/standard`, y llama a `caddycmd.Main()`.
- `go.mod` y `go.sum` se generan con esa misma imagen (no hace falta Go en la máquina): `go get` de las tres versiones de AC-02 y `go mod tidy`.
- En la etapa: `GOTOOLCHAIN=local`, `CGO_ENABLED=0`, `-trimpath -ldflags="-s -w"`; copiar `go.mod` y `go.sum` y hacer `go mod download` antes que `main.go`, para la caché de capas.
- El binario oficial lleva la capacidad de fichero `cap_net_bind_service` y el copiado la pierde. El panel escucha en 8080 y no la necesita; AC-03 comprueba que arranca igual. Actualizar el comentario de `compose.prod.yaml` queda fuera (es infraestructura): el `cap_add` sigue siendo inocuo.
- `apps/panel/Dockerfile.dockerignore` ya deja pasar `apps/panel/`. Sin `buildx`, `docker build` usa el constructor clásico, que ignora ese fichero: por eso AC-01 construye desde `git archive HEAD`, con los cambios ya confirmados.
- `hadolint` debe seguir pasando (job `dockerfile-lint`).
- Documentación: además de `seguridad-y-secretos.md` («Imágenes base por digest» y la fila de Trivy), revisar lo que diga `docs/procedimientos/despliegue.md` sobre los parches del Caddy del panel.

## Tasks

```yaml
- id: CHG-4.1
  title: "Panel: compilar Caddy con las dependencias corregidas"
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/panel/Dockerfile", "apps/panel/caddy/**", ".trivyignore", "docs/**"]
  integrate: pr
  acceptance:
    AC-01: "bash -c 'set -o pipefail; git archive HEAD | docker build -q -f apps/panel/Dockerfile -t autobot-panel:chg4 - && docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:0.76.2 image --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --no-progress autobot-panel:chg4'"
    AC-02: "bash -c 'i=$(docker run --rm autobot-panel:chg4 caddy build-info) && v=$(docker run --rm autobot-panel:chg4 caddy version) && [[ $v == v2.11.9* ]] && grep -q go1.27.5 <<<\"$i\" && for d in \"caddy/v2[[:space:]]+v2.11.9\" \"x/net[[:space:]]+v0.64.0\" \"klauspost/compress[[:space:]]+v1.20.2\"; do grep -qE \"$d\" <<<\"$i\" || exit 1; done'"
    AC-03: "bash -c 'c=$(docker run -d --read-only --cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges --user 1000 --tmpfs /tmp autobot-panel:chg4) && trap \"docker rm -f $c >/dev/null\" EXIT && sleep 3 && docker exec $c wget -qO- http://127.0.0.1:8080/healthz && docker exec $c wget -qO- http://127.0.0.1:8080/ | grep -qi \"<!doctype html\"'"
    AC-04: "bash -c '! grep -E \"CVE-2026-(78661|116591)\" .trivyignore'"
    AC-05: "make docs-check"
```

## Risks and open questions

- Trivy puede publicar avisos nuevos en cualquier momento; si salen antes de integrar, se sube la versión afectada en `go.mod`.
- Hasta volver al binario oficial, actualizar las dependencias de Caddy es cosa nuestra.
- La construcción en frío de la imagen del panel tarda unos 5 minutos más; los jobs `image-scan` e `image` tienen 30 minutos de margen y caché de capas.
- La CI del PR es la prueba final: solo existe después de publicar el PR.
