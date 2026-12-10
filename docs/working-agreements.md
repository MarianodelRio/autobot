<!-- factory-template: docs/working-agreements.md@2 -->
# Acuerdos de trabajo

Cómo queremos que trabajen los agentes. Una línea por acuerdo, con fecha y origen. Un acuerdo solo se añade si la persona lo acepta.

## Proceso

- Si algo espera una acción manual, se deja anotado y se sigue con otra cosa independiente; nunca se inventan credenciales ni ids, ni se simulan aprobaciones o verificaciones. (`CLAUDE.md`, antes de 2026-12-09)
- Ningún agente despliega a producción ni ejecuta comandos contra el servidor de producción. (`CLAUDE.md`, antes de 2026-12-09)
- Despliegue: `/factory-deploy` solo comprueba si algo está listo; el comando que se da a la persona es `make deploy SHA=<sha>` con el SHA que ha comprobado, para desplegar justo ese aunque `main` haya avanzado (sin `SHA`, `make deploy` usa `origin/main` tras `git fetch`; [despliegue](procedimientos/despliegue.md)), nunca `gh workflow run deploy.yml` (pendiente en swfactory#36). (2026-12-09, decisión de la persona)
- Una decisión de arquitectura nueva, o que cambie otra, se registra como ADR en `docs/arquitectura/adr/` o se pregunta antes. (`CLAUDE.md`, antes de 2026-12-09)
- Nada es inmutable: código, ADR y reglas pueden cambiar si se justifica; se proponen cambios de regla, no solo parches. (preferencia de la persona)

## Código

- Todo cambio va en su rama y en un PR a `main`, y la persona lo integra con merge commit; sustituye a «squash-merge» (2026-12-09): así el commit que guardan las evidencias de `task verify` queda en la historia de `main`. (2026-12-10, decisión de la persona)
- Un cambio de CI (`.github/workflows/`) o de `deploy/` también va por rama y PR, nunca directo a `main`, y necesita la aprobación `infra`; las únicas excepciones siguen siendo los commits de estado de `swfactory` (`design approve`, `sync`). (2026-12-10, decisión de la persona)
- En `/factory-quick` la integración es siempre por PR, y la persona integra. (2026-12-10, decisión de la persona)
- No se integra un PR con la CI en rojo (swfactory#39). (2026-12-10, decisión de la persona)
- El PR de una tarea de la Factory no se integra a mano antes de `task finish` (swfactory#43). (2026-12-10, decisión de la persona)
- Antes de `task finish`, `git pull --ff-only` en el checkout principal (swfactory#41). (2026-12-10, decisión de la persona)
- Se declara `depends_on` cuando dos tareas tocan los dos extremos del mismo contrato aunque no compartan ficheros (quitar un campo del modelo y quitar el código que lo lee): por separado dejan `main` en rojo (swfactory#42). (2026-12-10, decisión de la persona)
- Lanzar `/factory-quick` o `/factory-build` cuenta como petición de commit, push y PR para ese cambio; fuera de eso, commit o push solo cuando la persona lo pida. (2026-12-09, decisión de la persona)
- Las reglas de `AGENTS.md` mandan sobre lo que digan las skills por defecto. (2026-12-09, `/factory-init`)

## Revisión

- Al diseñar y al revisar un cambio que quita o renombra un campo de la config de un pack o de un dataset, se comprueba que siga aceptando lo ya guardado en la BD (config y datasets versionados, ADR-009); por ejemplo, `CAMPOS_RETIRADOS` en `apps/backend/src/packs/bus/config.py`. (2026-12-10, decisión de la persona)

## Tests

- En local, solo los tests relacionados (`make test-relacionados`, también en `swfactory task verify`); la suite entera la pasa CI en el PR, que solo repite en `main` lo que el PR no cubre. Sustituye a «al final, la suite entera en `task verify` y otra vez CI»: con varias tareas a la vez la suite local se repetía y competía por la CPU. (2026-12-09, decisión de la persona)

## Comunicación

- Todo va en español, también código, identificadores, commits, PR y comentarios de tarjetas; sustituye a «código y commits en inglés» (`CLAUDE.md`, 2026-10-22). El código existente en inglés no se traduce porque sí. (2026-12-09, decisión de la persona)
