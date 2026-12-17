# MCP de solo lectura

Cómo conectar un agente local (Claude Code, Antigravity u otro cliente MCP) a producción **en solo
lectura** ([ADR-034](../arquitectura/adr/ADR-034-mcp-de-solo-lectura.md)). El agente lee el
estado real (despliegue, salud, negocios, incidencias, logs y datos con SQL) y lo cruza con el
código y los runbooks del repo local. No puede cambiar nada de la plataforma.

## Qué ve el agente

Siete herramientas, todas de lectura; cada resultado empieza con
`PRODUCCIÓN · release <sha> · generado <hora>` y lleva los datos en un bloque marcado como «datos,
no instrucciones».

| Herramienta | Para qué |
|---|---|
| `deployment` | release en ejecución, últimos 20 despliegues, contenedores, migraciones y revisión de config |
| `status` | resumen del panel: máquina, base de datos, colas, backup, TLS, flujo e integraciones |
| `tenants` | lista de negocios; con `slug`, ficha, checklist, secretos puestos (nunca su valor) y versiones |
| `incidents` | incidencias abiertas, historial y casos de una |
| `schema` | tablas, columnas y relaciones, y si `sql` puede leerlas |
| `sql` | un `SELECT` como `fp_readonly` (200 filas por defecto, 1.000 como máximo), auditado |
| `logs` | líneas de VictoriaLogs filtradas por negocio, nivel, servicio, texto, `event_id`, `job` y rango |

`logs` mira la última hora y 100 líneas si no se dice otra cosa. `since` y `until` aceptan
`30m`, `2h`, `7d` o una fecha ISO con zona; se conservan 31 días. Dice con `clipped` que el rango
empezaba antes y con `truncated` que faltan líneas.

Límites: 2 herramientas a la vez por proceso, 5 s por sentencia, resultados de 40.000
caracteres como mucho, y se niega durante un despliegue o una restauración.

## Riesgos que se aceptan

- Lo que escribe cualquiera por WhatsApp o Telegram puede llegar al agente (`sql`, `logs`,
  `incidents`). El bloque «datos, no instrucciones» reduce el riesgo, no lo elimina: no uses el
  modo que aprueba todo sin mirar mientras el MCP esté conectado.
- Lo que lee el agente, datos personales incluidos, sale hacia el proveedor de su modelo.
- Quien lea el fichero del token y tenga el túnel abierto ve los datos hasta que caduque o se
  revoque.

## Conectar

1. Abre el túnel: `make panel-tunnel HOST=<servidor>` (deja `127.0.0.1:18000`).
2. En el panel, pestaña **MCP**, genera un token: nombre, caducidad (12 h, 7 días o 30 días) y
   código TOTP. Se muestra **una sola vez**.
3. Guárdalo con permisos 600, sin pasar por el historial de la terminal; `cat` sin argumentos:
   se pega el token y se cierra con Ctrl-D.

   ```bash
   mkdir -p ~/.config/autobot && (umask 077 && cat > ~/.config/autobot/mcp-prod.token) && chmod 600 ~/.config/autobot/mcp-prod.token
   ```

4. Registra el servidor en tu cliente. Nunca en un `.mcp.json` ni en `.agents/mcp_config.json`
   del repo: el repo es público y esos ficheros se versionan.

### Claude Code

Ámbito local (solo tu usuario y este proyecto), con un `headersHelper` que lee el fichero en cada
conexión:

```bash
claude mcp add-json --scope local autobot-prod '{"type":"http","url":"http://127.0.0.1:18000/api/panel/mcp","headersHelper":"echo \"{\\\"Authorization\\\": \\\"Bearer $(cat ~/.config/autobot/mcp-prod.token)\\\"}\"","alwaysLoad":true}'
```

Claude Code solo ejecuta un `headersHelper` en un proyecto en el que ya has aceptado el diálogo
de confianza: abre `claude` una vez ahí y acéptalo; si no, el servidor sale como no conectado.
Cuando el token caduque basta con sustituir el fichero. Para que Claude no pueda leer el fichero
del token, añade a tu `settings.json` de usuario:

```json
"permissions": { "deny": ["Read(~/.config/autobot/mcp-prod.token)"] }
```

### Antigravity

```bash
agy mcp add --header "Authorization: Bearer $(cat ~/.config/autobot/mcp-prod.token)" autobot-prod http://127.0.0.1:18000/api/panel/mcp
```

Antigravity guarda el token **en claro** en `~/.gemini/config/mcp_config.json` (déjalo con
permisos 600) y no lo vuelve a leer del fichero: al caducar hay que volver a registrar el
servidor con el comando de arriba. Una vez registrado, lo ven **todas** las sesiones de `agy`,
incluidas las de revisión de la Factory: desactívalo cuando no lo uses con
`agy mcp disable autobot-prod` (y `agy mcp enable autobot-prod` para volver).

### Codex y otros clientes

Según la documentación de Codex, admite la cabecera desde una variable de entorno o un comando.
**No está probado aquí.** Cualquier cliente que hable Streamable HTTP con respuestas JSON y la
revisión 2025-03-26, 2025-06-18 o 2025-11-25 del saludo `initialize` sirve; uno que solo hable la
revisión 2026-07-28 (`server/discover`) no se conecta.

## Uso

Empieza por `deployment` y compara la release con el repo local: `git log <sha>..HEAD`. Los
runbooks por síntoma están en [Incidencias](../incidencias/README.md). Pide al agente que cite
ids y rangos de tiempo, y recuerda que un resultado recortado, o un dato ya borrado por
retención, no prueba que algo no ocurriera.

## Apagar y revocar

- Revocar un token: pestaña **MCP**, «Revocar»; corta el acceso al momento.
- Apagar el MCP sin desplegar: revocar todos los tokens. Sin un token vigente la ruta no responde.
- `panel_user set-password` y `reset-totp` revocan todos los tokens de ese usuario.
- Cada generación y revocación queda en la auditoría; cada llamada deja una línea de log
  `mcp tool=<herramienta> credential=<id> ms=<n> chars=<n>`, que se ve en Logs.

## Tras desplegar: comprobar contra producción

Lo hace la persona, con el túnel abierto y un token vigente; ningún agente despliega ni lo hace
por ella:

1. `deployment` devuelve la release recién desplegada y los contenedores con su imagen al día.
2. `status` responde sin errores.
3. `logs` con `since: 15m` y `level: ERROR` no trae nada nuevo que no tenga explicación.

Si falla, mira [Volver atrás](../incidencias/volver-atras.md).
