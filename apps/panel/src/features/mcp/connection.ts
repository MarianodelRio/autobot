/** Instrucciones para registrar el MCP (ADR-034) en cada cliente. Los comandos leen
 * el token de un fichero: así no queda en el historial de la terminal. */

export const TOKEN_FILE = "~/.config/autobot/mcp-prod.token";
const SERVER = "autobot-prod";

// `cat` sin argumentos: se pega el token y se cierra con Ctrl-D.
export const SAVE_COMMAND = `mkdir -p ~/.config/autobot && (umask 077 && cat > ${TOKEN_FILE}) && chmod 600 ${TOKEN_FILE}`;

export const DENY_RULE = `"permissions": { "deny": ["Read(${TOKEN_FILE})"] }`;

// Sin comillas simples: el JSON va entre ellas en la orden de la terminal.
const HEADERS_HELPER = `echo "{\\"Authorization\\": \\"Bearer $(cat ${TOKEN_FILE})\\"}"`;

export function claudeCommand(url: string): string {
  const config = JSON.stringify({
    type: "http",
    url,
    headersHelper: HEADERS_HELPER,
    alwaysLoad: true,
  });
  return `claude mcp add-json --scope local ${SERVER} '${config}'`;
}

export function antigravityCommand(url: string): string {
  return `agy mcp add --header "Authorization: Bearer $(cat ${TOKEN_FILE})" ${SERVER} ${url}`;
}

export const ANTIGRAVITY_DISABLE = `agy mcp disable ${SERVER}`;
