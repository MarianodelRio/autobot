<!-- factory-template: docs/conventions.md@2 -->
# Convenciones

Cómo se escribe el código y los tests en este repo, en lo que no comprueba ya un linter. Léela al implementar y al revisar. Las reglas obligatorias están en `AGENTS.md`.

## Código

- Todo en español: código nuevo, identificadores, comentarios, documentación, commits y PR. El código existente en inglés no se traduce porque sí.
- Única excepción de idioma: los títulos de sección obligatorios del diseño (`## Acceptance criteria`, `## Tasks`), que `design register` exige literalmente en inglés. Todo lo demás va en español, también lo que escribe el CLI de `swfactory` (commit de aprobación y cuerpo del PR de una tarea).
- Python 3.14: `except A, B:` sin paréntesis es válido (PEP 758). Comprueba la sintaxis con `uv run python3`, no con el Python del sistema.
- A `core/` solo sube lo que usan los dos packs y las utilidades genéricas sin lógica de negocio.
- La API del panel se cambia en el backend y se regenera con `make api` (esquema, tipos del panel y `docs/referencia/api-panel.md`).
- Un objetivo de `make`, un comando de `manage.py` o una variable de entorno nuevos se documentan en `docs/referencia/`: lo comprueban los tests de `apps/backend/tests/repo/`.

## Tests

- Organización, marcadores y cómo ejecutar uno solo: [tests](desarrollo/tests.md).
- En local se pasan solo los tests afectados por el cambio (en la Factory, `swfactory task verify` ejecuta `make test-afectados`); la suite entera la pasa CI en el PR, y el cambio no está terminado hasta que CI está en verde.
- Cada pack tiene su escenario de conversación y cada cambio de su flujo lo actualiza; los escenarios comprueban los límites de canal.
- Una tabla nueva con RLS entra en el test genérico de aislamiento ([migraciones y RLS](desarrollo/migraciones-y-rls.md)).

## Commits y ramas

- Todo cambio va en su rama y en un PR a `main`, también fuera de la Factory; nunca force-push de una rama compartida. Commit y push solo cuando la persona lo pida.
- Rama `<área>/<slug-corto>` (las de la Factory, como las crea `swfactory`). El título del PR, con prefijo de área (`Panel:`, `Docs:`, `Tests:`…), es el mensaje del merge commit en `main`.
- Todo commit de una rama, también los de una tarea de la Factory, va en español con mensaje `<Área>: <resumen>` (no `CHG-x.y: …`), y su cuerpo dice qué cambia, por qué y cómo se ha verificado: con merge commit, esos commits quedan tal cual en la historia de `main`. `gh pr create --fill` (lo usa `/factory-quick`) toma el mensaje como título y descripción del PR.
- El PR de una tarea lo abre `swfactory task publish` y puede seguir titulado `CHG-N.M: …`.
- Se integra con merge commit, con el CI en verde, y se borra la rama; lo hace la persona, o `swfactory` cuando ella se lo pide o tiene activado Autopilot. Así el commit que `swfactory task verify` guarda como evidencia queda en la historia de `main`. Reglas completas en `AGENTS.md` («Forma de trabajo»).

## Checklist: worker o tabla nueva

Al añadir un worker (proceso de Procrastinate) o una tabla, hay puntos que no comprueba ningún test ni linter y que es fácil dejarse (ver CHG-10.7, que llegó a producción sin `worker-owner` en media docena de sitios). Repasa los que apliquen:

- **Aislamiento.** Tabla con datos de cliente: RLS con las dos políticas (`tenant_isolation` y `readonly_all`) y, si es sensible, alta en `SENSITIVE_TABLES` (`autobot/db/grants.py`). Tabla sin RLS por diseño (configuración u operación de la plataforma, no datos de cliente): añádela a la lista de excepciones de `AGENTS.md` con su motivo. Los permisos van en `autobot/db/grants.py`, nunca solo en la migración.
- **Purga de retención.** Si la tabla guarda algo temporal o personal (texto libre, motivos, ids de chat…), añade su borrado a `cleanup()` en `autobot/runtime/retention.py`, con una ventana de tiempo igual que las vecinas.
- **Catálogo del panel.** Si la tabla es visible por la consola SQL (`services/catalog.py` en el panel), revisa si sus columnas de payload o texto libre deben ocultarse, como ya hace `data.table` con las de `SENSITIVE_TABLES`.
- **Worker nuevo: scripts de despliegue.** Añádelo donde ya aparecen los demás workers en `deploy/scripts/` (`restore.sh`, `server-migrate.sh`, `install-vm.sh`) y en el `docker-compose` del despliegue.
- **Worker nuevo: procedimientos de operación.** Actualiza `docs/procedimientos/despliegue.md`, `rotar-secretos.md`, `backups.md` y `restaurar.md`, y `docs/arquitectura/vision-general.md` y `cola-y-workers.md`, donde listan o cuentan los workers.

## Decisiones (ADR)

- Van en `docs/arquitectura/adr/ADR-NNN-slug.md` (siguiente número libre, sin rellenar huecos), a partir de `plantilla.md` y en español; se añaden al índice `docs/arquitectura/adr/README.md` y al `nav` de `mkdocs.yml`. La Factory los busca ahí por `[docs.adr]` de `.factory/config.toml`; su plantilla de ADR no se usa: manda `plantilla.md`.
- Un ADR se puede corregir o ampliar en su sitio, con su `**Estado:**` al día; uno nuevo solo cuando la decisión cambia de verdad, y el antiguo pasa a `**Estado:** sustituida por ADR-NNN`.

## Trampas conocidas

- Zensical no admite `README.md` e `index.md` en la misma carpeta: el índice de `docs/` es `docs/index.md`. (2026-12-09, `/factory-init`)
- `make docs-check` falla con una página que no está en el `nav` o con un enlace Markdown a un fichero fuera de `docs/`. ([documentación](desarrollo/documentacion.md))
- Las tareas comparten el PostgreSQL local, pero cada worktree tiene su propia base de test (`test_autobot_<hash>`), que crea `make test-db` desde el setup de `orca.yaml`; necesita el contenedor `db` levantado. Si `make test` no encuentra la base, `make test-db` en el worktree. `swfactory task verify` lo comprueba antes con `make test-db-lista` (`[verify] ready`) y, si falta, lo da como entorno sin preparar, no como test rojo; además pasa un solo `verify` a la vez entre tareas (`exclusive`). ([tests](desarrollo/tests.md#worktrees-de-orca); 2026-12-09, aviso de `swfactory doctor`; 2026-12-17, `/factory-init` 4.0)
- Una ruta de la API del panel sin `response=` en su decorador responde bien, pero sale sin tipo de respuesta en `openapi.json` y el panel no puede usarla con tipos: la anotación de retorno no basta. (2026-12-17, CHG-5.2)
- Un read-modify-write sobre el dataset de un tenant (leer `latest_version`, calcular `files` nuevo, llamar a `import_dataset`) tiene que tomar `validate.lock()` **antes** de leer, no fiarse del lock que toma `import_dataset` por dentro: ese lock llega después de la lectura, así que otra escritura puede colarse entre medias y quedar sobrescrita por un `files` calculado con datos ya viejos. `import_dataset` puede volver a pedir el mismo lock dentro de la misma transacción sin bloquearse a sí mismo. (2026-12-28, CHG-10.2)
- El `ctx.state` que recibe `Pack.continuation.expired` (ADR-033) es la foto de **antes** de procesar el turno que pidió `ContinueLater`, no el `self.state` que ese turno haya mutado mientras corría: un campo que un paso añade y usa en la misma llamada (p. ej. `slot` al pulsar la hora en un movimiento, que crea la cita sin pasar por un turno aparte) no está ahí, y hay que resolverlo del `message.payload` que originó la continuación si hace falta para el texto o el aviso al dueño. (2026-12-28, CHG-12.2)
- `core.ui.paginate` con `prev_id` usa `per_page=7` (no el 8 por defecto) en **todas** las páginas de esa lista, también la primera donde no se ve «⬅️ Ver anteriores»: así el límite de 10 filas de WhatsApp nunca se supera cuando sí aparecen los dos botones de navegación, y ningún elemento cambia de página según se llegue hacia delante o hacia atrás. Añadir navegación hacia atrás a una lista existente desplaza qué elemento cae en cada página: revisar los tests que asumen una página o posición concretas. (2026-12-28, CHG-12.2)
- Sumar un `timedelta` directamente a un `datetime` con `ZoneInfo` solo desplaza la hora de pared, no el tiempo real: en un cambio de hora (el repliegue de octubre repite una hora; el salto de marzo se salta una) el resultado puede representar más o menos minutos reales de los pedidos. Para una duración real hay que pasar por UTC: `(at.astimezone(UTC) + timedelta(minutes=n)).astimezone(at.tzinfo)` (`packs/salon/slots.py:add_minutes`). (2026-12-28, CHG-12.1)
- Antes de añadir a `retention.cleanup()` un `DELETE`/`UPDATE` sobre una tabla de `autobot/db/grants.py`, comprobar si tiene un `_revoke_if_exists(..., "fp_app", "UPDATE, DELETE")` propio (p. ej. `owner_change_request`, ADR-035: `fp_app` solo inserta, `fp_owner` procesa): esa consulta falla con `permission denied for table`, aunque la tabla no tenga RLS. `.using("owner")` no es la salida: la conexión `"owner"` (fp_owner) solo existe donde `AGENTS.md` la permite (migraciones, comandos de operación, `tenancy.store`, panel, `worker-owner`), y `worker-periodic` (donde corre `retention.cleanup()`) ni siquiera la tiene configurada — falla con `ConnectionDoesNotExist` en producción. La purga va dentro de `purge_platform_history` (SECURITY DEFINER, `0045_purge_owner_change_request.py`), igual que ya hacía con `audit_event`/`ops_alert`; al cambiarle la firma, cada migración anterior reaplica `autobot/db/grants.py` con el código *actual* del fichero, así que su `_function_grants` comprueba la firma exacta con `to_regprocedure`, no solo el nombre, o el `GRANT`/`REVOKE` de una firma que aún no existe revienta migraciones ya aplicadas antes de la que la crea. (2026-12-28, CHG-10.7)
- Al editar una migración ya aplicada en la base de test local (de una tarea previa de la misma branch), Django no la vuelve a ejecutar: solo comprueba `django_migrations` por nombre. Si cambia su SQL sin que el test lo note, hace falta rehacerla a mano (`manage.py migrate <app> <anterior> --database=owner` y luego hacia delante) o pedir una base nueva. (2026-12-28, CHG-10.7)
