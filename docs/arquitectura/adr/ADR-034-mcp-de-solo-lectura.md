# ADR-034 — MCP de solo lectura para el operador

**Estado:** aceptada

## Contexto

Para analizar qué pasa en producción, el operador tiene las pantallas del panel y el acceso por SSH al servidor. Un agente local (Claude Code, Antigravity u otro cliente MCP) puede hacer ese análisis cruzando despliegue, salud, incidencias, logs y datos con el código del repo, pero la regla era que ningún agente toca producción, y el acceso por shell rompería el modelo de roles (ADR-020).

## Decisión

Un servidor MCP **de solo lectura** dentro de `web-panel`. Amplía el ADR-008 y el ADR-020; el ADR-029 no cambia.

- **Ruta:** `/api/panel/mcp`, una vista Django propia que habla JSON-RPC sin estado (revisiones 2025-03-26, 2025-06-18 y 2025-11-25, saludo `initialize`), sin dependencias nuevas. Hereda la puerta del panel: 404 desde el borde público y 503 sin alias `owner`. Se llega por el túnel SSH (`make panel-tunnel`). Cualquier cabecera `Origin` da 403.
- **Credencial:** token de operador `abmcp_…` en `Authorization: Bearer`, generado desde el panel con TOTP reciente, con caducidad de 12 h, 7 o 30 días. En la base solo queda su SHA-256 (`mcp_token`, sin `tenant_id` ni RLS; ni `fp_app` ni `fp_readonly` la leen). La cookie de sesión no vale. Cambiar la contraseña o el TOTP revoca todos los tokens.
- **Sin interruptor por variable de entorno:** sin un token vigente no responde; revocar los tokens apaga el MCP sin desplegar.
- **Aislamiento:** `config/urls.py` solo carga la vista; el servidor y las herramientas se importan con la primera petición autenticada. Si fallan, la ruta da 503 y el resto sigue igual. `web` y los workers no ejecutan nada del MCP.
- **Protección:** como mucho 2 herramientas a la vez por proceso (espera de 5 s), 5 s por sentencia y 1 s de bloqueo, negativa durante un despliegue o una restauración (de mejor esfuerzo, según `containers.json`), resultados de 40.000 caracteres como mucho y ninguna llamada a Meta, Google ni Telegram.
- **Datos:** cada resultado va en un bloque delimitado con una marca aleatoria y el aviso de que son datos, no instrucciones. Cada llamada deja una línea de log con herramienta, credencial, duración y tamaño.
- **Regla de agentes:** ningún agente despliega a producción ni ejecuta comandos contra el servidor de producción; la única excepción es leer su estado con este MCP, por el túnel y con un token que emite la persona.

## Alternativas consideradas

- **Un rol `fp_agent` propio, con las columnas personales ocultas, y trazas de interacción:** mucho más grande y más arriesgado para lo que se necesita al principio. La consulta SQL usa `fp_readonly`, el mismo de la consola del panel.
- **Un cliente MCP en el portátil sobre la API del panel:** el token y los límites seguirían haciendo falta en el servidor.
- **Un servicio `web-mcp` aparte:** necesitaría las mismas credenciales y añade infraestructura. Queda como alternativa si el panel se resiente.
- **El SDK oficial de MCP:** trae un servidor ASGI y varias dependencias a la imagen que también sirve los webhooks.
- **Acceso por shell en producción para el agente:** rompe el modelo de roles.

## Consecuencias

- Texto que escribe cualquiera por WhatsApp o Telegram llega al agente, que puede ejecutar comandos en el portátil: el bloque marcado reduce el riesgo, no lo elimina.
- Lo que lea el agente, incluidos datos personales, sale hacia el proveedor del modelo.
- Quien lea el fichero del token y tenga el túnel abierto ve los datos hasta que caduque o se revoque.
- Los clientes que solo hablen la revisión 2026-07-28 (`server/discover`) no se conectan.

## Cuándo revisarla

- Si algún cliente deja de admitir el saludo `initialize`.
- Si las herramientas del MCP degradan el panel: pasarlo a un servicio aparte.
- Si se quiere que el agente escriba algo, aunque sea como propuesta, o si más de una persona usa tokens.
