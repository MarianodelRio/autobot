HOST ?= autobot
NGROK_DOMAIN ?= $(shell sed -n 's/^NGROK_DOMAIN=//p' .env 2>/dev/null)

.DEFAULT_GOAL := help

# apps/backend is self-contained (its own pyproject.toml, uv.lock, .venv, tests/);
# backend tooling runs from inside it, while targets whose relative paths (var/datos/,
# var/tenants/) are anchored at the repo root run from here with --project.
# DJANGO_SETTINGS_MODULE: local tools run with ENVIRONMENT=local (config.settings alone
# treats an unset ENVIRONMENT as prod).
# Variables passed to the scripts and tools the targets run.
export DIR HOST SLUG SECRETS

BACKEND = cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev
PYTEST = $(BACKEND) uv run pytest

##@ Ayuda

help: ## Enseña esta ayuda
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z0-9_-]+:.*?##/ { printf "  \033[36m%-28s\033[0m %s\n", $$1, $$2 } /^##@/ { printf "\n\033[1m%s\033[0m\n", substr($$0, 5) }' $(MAKEFILE_LIST)

##@ Desarrollo

.PHONY: help up down status db-roles logs shell telegram-poll chat local dev-bootstrap dev-reset tenant-import ngrok

# Todos los worktrees comparten el proyecto de Compose (el `.env` es un enlace al del checkout
# principal): levantar, parar o borrar contenedores desde el de una tarea tocaría los de todos.
.PHONY: solo-checkout-principal
solo-checkout-principal:
	@test ! -f .git || { echo "Este objetivo cambia los contenedores que comparten todos los worktrees: ejecútalo en el checkout principal" >&2; exit 1; }

up: solo-checkout-principal ## Construye y levanta los contenedores de desarrollo (docker compose up -d --build)
	docker compose up -d --build

down: solo-checkout-principal ## Para los contenedores
	docker compose down

status: ## docker compose ps
	docker compose ps

# Creates fp_owner, fp_app and fp_readonly (or updates their passwords) without
# recreating the db container; needed after adding a role or rotating a password.
db-roles: ## Reaplica roles y contraseñas de PostgreSQL sin recrear el contenedor
	docker compose exec -T db bash /docker-entrypoint-initdb.d/init-roles.sh

logs: ## Sigue los logs de un servicio (SERVICE=<servicio>)
	docker compose logs --tail=100 --follow $(SERVICE)

shell: ## Abre una shell de Django dentro de `web`
	docker compose exec web python manage.py shell

# Long polling of a tenant's own bot (SLUG=<slug>), e.g. to record Telegram
# fixtures. Needs the worker running (`make up`) and no webhook set on that bot.
# Local development of the demo bot's Telegram door uses a webhook through ngrok
# instead (see docs/procedimientos/demo.md), the same mechanism as production.
telegram-poll: ## Long polling del bot de Telegram de un tenant (SLUG=<slug>)
	docker compose exec web python manage.py telegram_poll $(SLUG)

# chat de prueba sobre la plantilla de demo de un pack, sin canal real ni BD
# (core.testing.Conversation). No necesita `make up` ni ningún contenedor.
chat: ## Chat de prueba por terminal con un pack (PACK=salon|bus [CHANNEL=telegram])
	$(BACKEND) uv run python manage.py chat $(PACK) $(if $(CHANNEL),--channel $(CHANNEL),)

# Un solo comando para dejarlo todo funcionando en local, desde cero o desde un estado
# previo, sin borrar datos (deploy/scripts/install-local.sh; ADR-017).
local: solo-checkout-principal ## Deja todo el entorno local funcionando (requisitos, .env, BD, migraciones, demos, servicios, salud)
	bash deploy/scripts/install-local.sh $(ARGS)

dev-bootstrap: local ## Alias de `make local`

dev-reset: solo-checkout-principal ## Exige escribir RESET, borra el volumen local y repite `make local`
	@read -r -p "Borrar la BD local y reiniciar (escribe RESET): " answer; test "$$answer" = RESET
	docker compose down -v
	$(MAKE) local

tenant-import: ## Importa un directorio contra la BD local (DIR=<dir> [SECRETS=<yaml>])
	bash apps/backend/src/tools/tenant/tenant_import.sh

ngrok: ## Abre el túnel al puerto 8000 (NGROK_DOMAIN en .env o en la línea de comandos)
	@test -n "$(NGROK_DOMAIN)" || { echo 'Set NGROK_DOMAIN in .env (your reserved ngrok domain)' >&2; exit 1; }
	ngrok http --domain=$(NGROK_DOMAIN) 8000

##@ Calidad

.PHONY: test test-fast test-afectados test-db test-db-drop check lint lint-backend typecheck typecheck-backend build fix api

test: ## uv run pytest
	$(PYTEST)

test-fast: ## pytest -m "not db", sin base de datos levantada
	$(PYTEST) -m "not db"

# El `test` de `.factory/config.toml`: en local, solo los tests afectados por el cambio
# frente a origin/main; la suite entera la pasa la CI del PR (apps/backend/tests/helpers/afectados.py).
# Con muchos ficheros o la suite entera va en paralelo, como en la CI: `test-db` crea antes una
# base por worker. Con pocos no compensa: cada worker migra la suya. Tres workers dejan un núcleo
# libre en un equipo de cuatro, y el cuarto apenas ganaba tiempo (medido el 2026-12-27).
TEST_WORKERS ?= 3
PYTEST_PARALELO = $(MAKE) --no-print-directory test-db POSTGRES_TEST_DB_WORKERS=$(TEST_WORKERS) && $(PYTEST) -n $(TEST_WORKERS) --dist loadfile
test-afectados: ## pytest solo de los tests afectados por el cambio frente a origin/main (toda la suite si toca algo común), y vitest si toca el panel
	@sel="$$(cd apps/backend && PYTHONPATH=src:. uv run --quiet python -m tests.helpers.afectados)" || exit 1; \
	n=$$(echo $$sel | wc -w); \
	if [ "$$sel" = TODAS ]; then echo "test-afectados: el cambio toca algo común, toda la suite"; $(PYTEST_PARALELO); \
	elif [ -z "$$sel" ]; then echo "test-afectados: 0 tests afectados (la suite entera la pasa la CI del PR)"; \
	elif [ $$n -gt 8 ]; then echo "test-afectados: $$n ficheros de test, en paralelo"; $(PYTEST_PARALELO) $$sel; \
	else echo "test-afectados: $$n ficheros de test"; $(PYTEST) $$sel; fi
	@panel="$$(cd apps/backend && PYTHONPATH=src:. uv run --quiet python -m tests.helpers.afectados panel)" || exit 1; \
	if [ -n "$$panel" ]; then echo "test-afectados: el cambio toca el panel, vitest"; $(MAKE) --no-print-directory test-panel; fi

# Nombre de la BD de test de este checkout: `test_autobot`, o con sufijo propio en un
# worktree de git (apps/backend/tests/helpers/bd_worktree.py).
TEST_DB = $$(cd apps/backend && uv run --quiet python -m tests.helpers.bd_worktree)

test-db: ## Crea o pone al día la BD de test de este checkout en el contenedor db (en un worktree, una propia)
	docker compose exec -T -e POSTGRES_TEST_DB="$(TEST_DB)" -e POSTGRES_TEST_DB_WORKERS="$(or $(POSTGRES_TEST_DB_WORKERS),0)" db bash /docker-entrypoint-initdb.d/init-roles.sh

# El `ready` de `[verify]` en `.factory/config.toml`: falla pronto si db no responde o falta la BD
# de test de este checkout, para que la Factory lo dé como entorno sin preparar y no como test rojo.
test-db-lista: ## Comprueba que el contenedor db responde y que existe la BD de test de este checkout
	@name="$(TEST_DB)"; \
	if printf "SELECT 1 FROM pg_database WHERE datname = :'name';\n" \
	  | timeout 60 docker compose exec -T db sh -c 'psql -tA --no-psqlrc -v name="$$1" -U "$${POSTGRES_USER:-postgres}" -d postgres' sh "$$name" \
	  | grep -qx 1; then echo "test-db-lista: $$name lista"; \
	else echo "test-db-lista: falta la BD de test $$name o db no responde (make up; después, make test-db)" >&2; exit 1; fi

test-db-drop: ## Borra la BD de test propia de este worktree (y las de sus workers); nunca la del checkout principal
	@name="$(TEST_DB)"; \
	if [ "$$name" = test_autobot ]; then echo "test-db-drop: solo borra la BD de test de un worktree" >&2; exit 1; fi; \
	printf "SELECT format('DROP DATABASE %%I WITH (FORCE)', datname) FROM pg_database WHERE datname = :'name' OR datname ~ ('^' || :'name' || '_gw[0-9]+\$$')\\\\gexec\n" \
	  | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 --no-psqlrc -v name="$$1" -U "$${POSTGRES_USER:-postgres}" -d postgres' sh "$$name"

check: lint-backend typecheck-backend test ## Puerta de calidad del backend: ruff, import-linter, mypy, pytest

# lint, typecheck y build son los checks de `.factory/config.toml` ([checks]): backend y
# panel juntos. Los comandos viven solo aquí; `check` y `panel-check` reutilizan los de cada app.
lint: lint-backend lint-panel terminos ## Lint de backend (ruff, import-linter), panel (biome) y términos prohibidos

# El mismo gate que el job `forbidden-terms` de la CI, también con los ficheros nuevos aún sin
# añadir a git (un borrador de diseño antes de `swfactory design approve`).
terminos: ## Busca nombres reales de clientes (deploy/ci/forbidden-terms.sha256) en los ficheros del repo
	python3 deploy/scripts/check-forbidden-terms.py

lint-backend: ## Lint del backend: ruff check, ruff format --check e import-linter
	$(BACKEND) uv run ruff check .
	$(BACKEND) uv run ruff format --check .
	$(BACKEND) PYTHONPATH=src uv run lint-imports

typecheck: typecheck-backend typecheck-panel ## Tipos de backend (mypy) y panel (tsc)

typecheck-backend: ## Tipos del backend: mypy
	$(BACKEND) uv run mypy

build: docs-check build-panel ## Construye la documentación en modo estricto y el panel

fix: ## Aplica ruff y biome, y regenera la API del panel
	$(BACKEND) uv run ruff check --fix .
	$(BACKEND) uv run ruff format .
	pnpm -C apps/panel fix
	$(MAKE) api

api: ## Regenera el esquema OpenAPI del panel, sus tipos TypeScript y docs/referencia/api-panel.md
	$(BACKEND) uv run python manage.py export_openapi ../panel/openapi.json
	cd apps/backend && PYTHONPATH=src uv run python -m tools.docs.openapi_md
	pnpm -C apps/panel gen:api

##@ Documentación

.PHONY: docs docs-check

# Zensical reads mkdocs.yml at the repo root and must run from there: the snippets
# (`--8<--`) resolve their paths against the working directory. The tool lives in the
# backend's `docs` dependency group (ADR-018).
DOCS = uv run --project apps/backend --group docs zensical

docs: ## Sirve la documentación en local con recarga (http://localhost:8100)
	$(DOCS) serve -f mkdocs.yml -a localhost:8100

docs-check: ## Construye la documentación en modo estricto (los enlaces rotos fallan)
	$(DOCS) build --strict -f mkdocs.yml

##@ Panel

.PHONY: panel-dev panel-check lint-panel typecheck-panel test-panel build-panel panel-tunnel

panel-dev: ## Vite en modo desarrollo, con proxy /api hacia el backend local
	pnpm -C apps/panel dev

panel-check: lint-panel typecheck-panel test-panel build-panel ## Puerta de calidad del frontend: biome, tsc, vitest y el build

lint-panel: ## Lint del panel: biome
	pnpm -C apps/panel check

typecheck-panel: ## Tipos del panel: tsc
	pnpm -C apps/panel typecheck

test-panel: ## Tests del panel: vitest
	pnpm -C apps/panel test

build-panel: ## Build del panel (Vite)
	pnpm -C apps/panel build

# SSH tunnel to the panel container's own port (8080), never to `web` directly.
panel-tunnel: ## Túnel SSH al puerto del contenedor panel en producción ([HOST=<servidor>])
	ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:18000:127.0.0.1:8080 deploy@$(HOST)

##@ Negocios

.PHONY: tenant-health qr check-prod-config tenant-push

tenant-health: ## Comprueba y persiste la salud del pack y del canal (SLUG=<slug>)
	docker compose exec web python manage.py tenant_health $(SLUG)

# Public QR generated on the developer machine, without containers or secrets.
qr: ## Genera el QR a partir de un documento exportado (FILE=<document.yaml>)
	PYTHONPATH=apps/backend/src uv run --project apps/backend python -m tools.ops.qr "$(FILE)" $(ARGS)

check-prod-config: ## Prueba el allowlist de Caddy contra un upstream local
	uv run --project apps/backend python apps/backend/src/tools/ops/check_prod_config.py

tenant-push: ## Exporta la BD local y la importa por SSH (SLUG=<slug> [SECRETS=<yaml>])
	bash apps/backend/src/tools/tenant/tenant_push.sh

##@ Bus

# Bus tools operate on ignored exports under var/datos/<slug>/.
BUS_TOOL = PYTHONPATH=apps/backend/src uv run --project apps/backend python -m tools
export COMMENT PROD NOMBRE VERSION

.PHONY: bus-bajar bus-validar bus-formatear bus-revision bus-subir

bus-bajar: ## Descarga una entrada de la biblioteca a var/datos/<nombre>/timetable (ADR-013; NOMBRE=<nombre> [VERSION=<n>] [PROD=1])
	$(BUS_TOOL).bus.library pull

bus-validar: ## Valida var/datos/<nombre>/timetable (NOMBRE=<nombre>)
	$(BUS_TOOL).bus.validar $(NOMBRE)

bus-formatear: ## Realinea las columnas de las tablas de horarios (NOMBRE=<nombre>)
	$(BUS_TOOL).bus.formatear $(NOMBRE)

bus-revision: ## Genera HTML/PDF comparando con .publicado (NOMBRE=<nombre> [ARGS="..."])
	$(BUS_TOOL).bus.revision $(NOMBRE) $(ARGS)

bus-subir: ## Sube horarios validados a la biblioteca (ADR-013); nunca toca a ningún cliente (NOMBRE=<nombre> DIR=<dir> COMMENT="..." [PROD=1])
	$(BUS_TOOL).bus.library push

##@ Entorno local completo (localprod)

.PHONY: localprod-up localprod-backup localprod-restore localprod-down

# reproduce producción en local -- Caddy con TLS, DEPLOY_UID real, gunicorn,
# deploy.sh real, con un registro Docker local en vez de GHCR; proyecto, puertos y
# volúmenes aparte de los de desarrollo (nunca choca con `make up`).
localprod-up: ## Instala/actualiza el entorno localprod con el deploy.sh real
	bash deploy/scripts/localprod.sh up

localprod-backup: ## backup.sh real contra un repositorio restic en disco (var/localprod/)
	bash deploy/scripts/localprod.sh backup

localprod-restore: ## restore.sh real; reemplaza el volumen de BD de localprod
	bash deploy/scripts/localprod.sh restore

localprod-down: ## Para y borra los contenedores y el registro local de localprod
	bash deploy/scripts/localprod.sh down

##@ Instalación y traslado

.PHONY: install-vm server-migrate

# ADR-017: se ejecuta DENTRO de la VM (clon del repo + sudo), no desde el portátil; el
# make está aquí solo para documentarlo y para probarlo en la VM. Idempotente.
install-vm: ## Instala/repara la VM de producción; ejecutar dentro de la VM (ARGS="--public-host ... --google-sa ...")
	sudo bash deploy/scripts/install-vm.sh $(ARGS)

# FROM y TO son alias de ~/.ssh/config o IPs; TO ya debe tener el bootstrap hecho
# (install-vm.sh --restore-target, dentro de TO). Ver docs/procedimientos/servidor.md y ADR-017.
server-migrate: ## Traslada el despliegue de FROM a TO (FROM= TO= [ONLY=paso])
	bash deploy/scripts/server-migrate.sh $(FROM) $(TO) $(if $(ONLY),--only=$(ONLY),)

##@ Producción

TAG ?=

.PHONY: release deploy rollback backup-now backup-prune restore-test prod-manage prod-compose

release: ## Etiqueta y empuja una versión semver si el CI está en verde (VERSION=x.y.z [SHA=<commit>])
	@ver="$(VERSION)"; \
	if ! printf '%s\n' "$$ver" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$$'; then \
		echo "Uso: make release VERSION=1.0.0 [SHA=<commit>] (formato MAJOR.MINOR.PATCH, sin 'v')" >&2; \
		exit 1; \
	fi; \
	tag="v$$ver"; \
	git fetch -q --tags origin main || exit 1; \
	if git rev-parse -q --verify "refs/tags/$$tag" >/dev/null; then \
		echo "El tag $$tag ya existe; me niego a etiquetar" >&2; \
		exit 1; \
	fi; \
	sha="$(SHA)"; \
	if [ -z "$$sha" ]; then \
		sha=$$(git rev-parse origin/main) || exit 1; \
	else \
		sha=$$(git rev-parse -q --verify "$$sha^{commit}") || { \
			echo "Commit inválido: $$sha" >&2; \
			exit 1; \
		}; \
	fi; \
	git merge-base --is-ancestor "$$sha" origin/main || { \
		echo "El commit $$sha no está en origin/main; me niego a etiquetar" >&2; \
		exit 1; \
	}; \
	conclusion=$$(gh run list --workflow ci.yml --commit "$$sha" --json conclusion -q '.[0].conclusion'); \
	if [ "$$conclusion" != success ]; then \
		echo "El CI de $$sha no está en verde (obtenido: '$$conclusion'); me niego a etiquetar" >&2; \
		exit 1; \
	fi; \
	echo "Etiquetando $$tag en $$sha"; \
	git tag "$$tag" "$$sha" && git push origin "$$tag"

deploy: ## Lanza el despliegue de un tag semver en origin/main si su CI está en verde (TAG=v<x.y.z>)
	@tag="$(TAG)"; \
	if [ -z "$$tag" ]; then \
		echo "Falta TAG= (ejemplo: make deploy TAG=v1.0.0)" >&2; \
		exit 1; \
	fi; \
	if ! printf '%s\n' "$$tag" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$$'; then \
		echo "TAG inválido: '$$tag' (esperado vMAJOR.MINOR.PATCH, p. ej. v1.0.0)" >&2; \
		exit 1; \
	fi; \
	git fetch -q --tags origin main || exit 1; \
	git ls-remote --exit-code --tags origin "refs/tags/$$tag" >/dev/null || { \
		echo "El tag $$tag no existe en origin; me niego a desplegar" >&2; \
		exit 1; \
	}; \
	sha=$$(git rev-parse -q --verify "refs/tags/$$tag^{commit}") || { \
		echo "El tag $$tag no existe; me niego a desplegar" >&2; \
		exit 1; \
	}; \
	git merge-base --is-ancestor "$$sha" origin/main || { \
		echo "El tag $$tag ($$sha) no está en origin/main; me niego a desplegar" >&2; \
		exit 1; \
	}; \
	conclusion=$$(gh run list --workflow ci.yml --commit "$$sha" --json conclusion -q '.[0].conclusion'); \
	if [ "$$conclusion" != success ]; then \
		echo "El CI de $$tag ($$sha) no está en verde (obtenido: '$$conclusion'); me niego a desplegar" >&2; \
		exit 1; \
	fi; \
	echo "Desplegando $$tag ($$sha)"; \
	gh workflow run deploy.yml -f tag="$$tag"

# Reads the last successful deployment's `previous` tag from the server and redeploys
# it, with confirmation. Needs the operation SSH key (`~/.ssh/config` alias $(HOST)).
# rollback_target.py refuses a second rollback in a row: it would otherwise
# redeploy the broken version the first rollback just moved away from.
rollback: ## Redespliega el `previous` del último despliegue correcto, con confirmación
	@previous=$$(ssh deploy@$(HOST) 'tail -n 50 /srv/autobot/var/state/ops/deploys.jsonl' | \
		python3 deploy/scripts/rollback_target.py) || exit 1; \
	read -r -p "Roll back to $$previous? [y/N] " confirm; \
	[ "$$confirm" = y ] || exit 1; \
	git fetch -q --tags && $(MAKE) deploy TAG=$$previous

backup-now: ## Ejecuta deploy/scripts/backup.sh en el servidor por SSH
	ssh deploy@$(HOST) /srv/autobot/deploy/scripts/backup.sh

backup-prune: ## Caduca snapshots viejos desde TU máquina, con otra credencial (ARGS="--dry-run")
	bash deploy/scripts/backup-prune.sh $(ARGS)

restore-test: ## Simulacro de restauración (bash deploy/scripts/restore-test.sh)
	bash deploy/scripts/restore-test.sh

prod-manage: ## Ejecuta un comando de manage.py contra la imagen desplegada (CMD="..." [TTY=1])
	@ssh $(if $(TTY),-t,) deploy@$(HOST) /srv/autobot/deploy/scripts/manage.sh $(CMD)

# For anything manage.sh doesn't cover (`exec`, `logs`...); SHA and --env-file come
# from deploy/scripts/lib.sh, so a bare `docker compose exec web ...` never needs them.
prod-compose: ## Ejecuta un comando de docker compose contra el servidor (ARGS="..." [TTY=1])
	@ssh $(if $(TTY),-t,) deploy@$(HOST) /srv/autobot/deploy/scripts/compose.sh $(ARGS)
