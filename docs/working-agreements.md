<!-- factory-template: docs/working-agreements.md@2 -->
# Acuerdos de trabajo

Cómo queremos que trabajen los agentes. Una línea por acuerdo, con fecha y origen. Un acuerdo solo se añade si la persona lo acepta.

## Proceso

- Si algo espera una acción manual, se deja anotado y se sigue con otra cosa independiente; nunca se inventan credenciales ni ids, ni se simulan aprobaciones o verificaciones. (`CLAUDE.md`, antes de 2026-12-09)
- Ningún agente despliega a producción ni ejecuta comandos contra el servidor de producción. (`CLAUDE.md`, antes de 2026-12-09)
- Despliegue: `/factory-deploy` solo comprueba si algo está listo; el comando que se da a la persona es siempre `make deploy SHA=<sha>` ([despliegue](procedimientos/despliegue.md)), nunca `gh workflow run deploy.yml` (pendiente en swfactory#36). (2026-12-09, decisión de la persona)
- Una decisión de arquitectura nueva, o que cambie otra, se registra como ADR en `docs/arquitectura/adr/` o se pregunta antes. (`CLAUDE.md`, antes de 2026-12-09)
- Nada es inmutable: código, ADR y reglas pueden cambiar si se justifica; se proponen cambios de regla, no solo parches. (preferencia de la persona)

## Código

- Todo cambio va en su rama y en un PR a `main`, con squash-merge que hace la persona. (2026-12-09, decisión de la persona)
- Lanzar `/factory-quick` o `/factory-build` cuenta como petición de commit, push y PR para ese cambio; fuera de eso, commit o push solo cuando la persona lo pida. (2026-12-09, decisión de la persona)
- Las reglas de `AGENTS.md` mandan sobre lo que digan las skills por defecto. (2026-12-09, `/factory-init`)

## Tests

- En local, solo los tests relacionados (`make test-relacionados`, también en `swfactory task verify`); la suite entera la pasa CI en el PR, que solo repite en `main` lo que el PR no cubre. Sustituye a «al final, la suite entera en `task verify` y otra vez CI»: con varias tareas a la vez la suite local se repetía y competía por la CPU. (2026-12-09, decisión de la persona)

## Comunicación

- Todo va en español, también código, identificadores, commits, PR y comentarios de tarjetas; sustituye a «código y commits en inglés» (`CLAUDE.md`, 2026-10-22). El código existente en inglés no se traduce porque sí. (2026-12-09, decisión de la persona)
