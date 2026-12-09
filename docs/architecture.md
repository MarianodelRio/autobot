<!-- factory-template: docs/architecture.md@2 -->
# Arquitectura (resumen)

Resumen para agentes: stack, módulos, invariantes y flujos, con enlaces a las páginas de **Conceptos**, que son la fuente. Léela al diseñar o al empezar a trabajar en un área. Si algo deja de coincidir con el código, se corrige aquí o en la página enlazada en el mismo cambio.

## Stack

- Backend: Python 3.14, Django 5.2, PostgreSQL 18 con RLS forzada, Procrastinate como cola ([ADR-001](arquitectura/adr/ADR-001-monolito-modular.md)). Dependencias con `uv`; ruff, mypy, import-linter y pytest.
- Panel: React + TypeScript con Vite, Biome y Vitest; `pnpm` ([desarrollo del panel](desarrollo/panel.md)).
- Despliegue: una VPS con Docker Compose y Caddy ([ADR-005](arquitectura/adr/ADR-005-vps-docker-compose.md), [despliegue](procedimientos/despliegue.md)).
- Documentación: Zensical a partir de `mkdocs.yml` ([documentación](desarrollo/documentacion.md)).

## Módulos

Una línea por área; el detalle, en el [mapa del código](arquitectura/mapa-del-codigo.md).

- `apps/backend/src/core/` — contratos de pack, conversación y límites de canal; sin Django.
- `apps/backend/src/integrations/` — clientes de servicios externos (Google Calendar); sin Django.
- `apps/backend/src/packs/<pack>/` — lógica de cada tipo de negocio y su plantilla de demo; solo importa `core`.
- `apps/backend/src/autobot/` — la plataforma Django: `tenancy`, `runtime`, `channels`, `owner`, `ops`, `panel`, `db`.
- `apps/backend/src/config/` y `apps/backend/src/tools/` — settings y herramientas de operación.
- `apps/panel/` — el panel interno; su cliente de API se genera desde `apps/panel/openapi.json`.
- `deploy/` — Compose, scripts del servidor, Postgres, Caddy y systemd ([ADR-010](arquitectura/adr/ADR-010-estructura-del-repo.md)).

## Invariantes clave

Las reglas completas están en `AGENTS.md` (sección «Reglas obligatorias»); estas son las que más cuesta ver desde un solo fichero:

- Capas: `core/` e `integrations/` no importan Django y los packs solo importan `core`, para que un pack no dependa del canal ni de la plataforma. Lo comprueba `import-linter` ([visión general](arquitectura/vision-general.md)).
- Todo dato de cliente lleva `tenant_id` y RLS, y el tenant se fija solo con `tenant_tx`, porque el aislamiento entre negocios lo garantiza la base de datos, no el código ([tenants y RLS](arquitectura/tenants-y-rls.md)).
- Los permisos de BD se declaran en `autobot/db/grants.py`, porque `apply_grants` los reaplica tras cada despliegue y restauración ([migraciones y RLS](desarrollo/migraciones-y-rls.md)).
- Todo efecto externo es idempotente y no se abre transacción durante llamadas a Meta, Google o Telegram ([efectos e idempotencia](arquitectura/efectos-e-idempotencia.md), [ADR-026](arquitectura/adr/ADR-026-conciliacion-de-envios-ambiguos.md)).
- Los trabajos de la cola llevan solo ids, porque la tabla de trabajos no tiene RLS ([cola y workers](arquitectura/cola-y-workers.md)).
- Las colas están aisladas por worker para que un proveedor lento no frene al resto ([ADR-023](arquitectura/adr/ADR-023-colas-aisladas-y-degradacion.md)).

## Flujos principales

- Entrada de un mensaje hasta la respuesta: [vida de un mensaje](arquitectura/vida-de-un-mensaje.md).
- Configuración y datasets versionados en BD: [config y registro](arquitectura/config-y-registro.md), [ADR-009](arquitectura/adr/ADR-009-config-en-bd.md).
- Despliegue y vuelta atrás: [despliegue](procedimientos/despliegue.md), [volver atrás](incidencias/volver-atras.md).

## Integraciones

- WhatsApp Cloud API (Meta) y Telegram Bot API: adaptadores en `apps/backend/src/autobot/channels/`; secretos de canal cifrados en la BD ([canales](arquitectura/canales.md), [seguridad y secretos](arquitectura/seguridad-y-secretos.md)).
- Google Calendar, para `salon`: `apps/backend/src/integrations/`.
- VictoriaLogs para logs técnicos ([observabilidad](arquitectura/observabilidad.md)); restic para backups ([backups](procedimientos/backups.md)).
- Variables de la plataforma en el `.env` del servidor ([variables de entorno](referencia/variables-entorno.md)); nunca en git.
