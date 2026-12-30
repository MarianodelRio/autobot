<!-- factory-template: docs/working-agreements.md@2 -->
# Acuerdos de trabajo

Cómo queremos que trabajen los agentes. Una línea por acuerdo, con fecha y origen. Un acuerdo solo se añade si la persona lo acepta.

## Proceso

- Si algo espera una acción manual, se deja anotado y se sigue con otra cosa independiente; nunca se inventan credenciales ni ids, ni se simulan aprobaciones o verificaciones. (`CLAUDE.md`, antes de 2026-12-09)
- Ningún agente despliega a producción ni ejecuta comandos contra el servidor de producción; la única excepción es leer su estado con el MCP de solo lectura (ADR-034), por el túnel y con un token que emite la persona. (`CLAUDE.md`, antes de 2026-12-09; excepción: ADR-034, 2026-12-17)
- Despliegue: `/factory-deploy` solo comprueba si algo está listo y da a la persona el `deploy_command` de `.factory/config.toml`, `make deploy TAG={tag}`, donde `swfactory` pone el primer tag semver que contiene el commit comprobado y, si no hay ninguno, pide crearlo antes con `make release` ([despliegue](procedimientos/despliegue.md)), nunca `gh workflow run deploy.yml`. (2026-12-09, decisión de la persona; 2026-12-17, en la config; 2026-12-28, por tag; 2026-12-30, el tag se rellena solo)
- Una decisión de arquitectura nueva, o que cambie otra, se registra como ADR en `docs/arquitectura/adr/` o se pregunta antes. (`CLAUDE.md`, antes de 2026-12-09)
- Nada es inmutable: código, ADR y reglas pueden cambiar si se justifica; se proponen cambios de regla, no solo parches. (preferencia de la persona)

## Código

- Todo cambio va en su rama y en un PR a `main`, y se integra con merge commit; sustituye a «squash-merge» (2026-12-09): así el commit que guardan las evidencias de `task verify` queda en la historia de `main`. (2026-12-10, decisión de la persona)
- Un cambio de CI (`.github/workflows/`) o de `deploy/` también va por rama y PR, nunca directo a `main`, y necesita la aprobación `infra`; las únicas excepciones siguen siendo los commits de estado de `swfactory` (`design approve`, `sync`) y los que solo cambian un diseño (`.factory/changes/`). (2026-12-10, decisión de la persona; diseños, 2026-12-27)
- En `/factory-quick` la integración es siempre por PR, y antes del commit se pasa `make test-afectados` a mano: `swfactory quick check` deja los tests a la CI. (2026-12-10, decisión de la persona; tests, 2026-12-30)
- No se integra un PR con la CI en rojo: integra la persona, o `swfactory` cuando la persona se lo pide (botón Merge o `swfactory task merge`) o tiene activado Autopilot, y `swfactory` espera a la CI. GitHub no la exige: al integrar a mano hay que mirarla. (2026-12-10, decisión de la persona; 2026-12-30, con swfactory 4.4)
- El PR de una tarea de la Factory se integra después de `task finish`; si alguno se integró antes o fuera de la Factory, se registra con `swfactory task merged` (o lo detecta `swfactory sync`). (2026-12-10, decisión de la persona; 2026-12-17, con swfactory 4.0)
- Se declara `depends_on` cuando dos tareas tocan los dos extremos del mismo contrato aunque no compartan ficheros (quitar un campo del modelo y quitar el código que lo lee): por separado dejan `main` en rojo. (2026-12-10, decisión de la persona)
- Lanzar `/factory-quick` o `/factory-build` cuenta como petición de commit, push y PR para ese cambio; fuera de eso, commit o push solo cuando la persona lo pida. (2026-12-09, decisión de la persona)
- Las reglas de `AGENTS.md` mandan sobre lo que digan las skills por defecto. (2026-12-09, `/factory-init`)

## Revisión

- Al diseñar y al revisar un cambio que quita o renombra un campo de la config de un pack o de un dataset, se comprueba que siga aceptando lo ya guardado en la BD (config y datasets versionados, ADR-009); por ejemplo, `CAMPOS_RETIRADOS` en `apps/backend/src/packs/bus/config.py`. (2026-12-10, decisión de la persona)

## Tests

- En local, solo los tests afectados (`make test-afectados`, también en `swfactory task verify`); la suite entera la pasa CI en el PR, que solo repite en `main` lo que el PR no cubre. Sustituye a «al final, la suite entera en `task verify` y otra vez CI»: con varias tareas a la vez la suite local se repetía y competía por la CPU. (2026-12-09, decisión de la persona)

## Comunicación

- Todo va en español, también código, identificadores, commits, PR y comentarios de tarjetas; sustituye a «código y commits en inglés» (`CLAUDE.md`, 2026-10-22). El código existente en inglés no se traduce porque sí. (2026-12-09, decisión de la persona)
