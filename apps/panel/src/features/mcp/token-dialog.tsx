import { CopyButton } from "@/components/copy-button";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ANTIGRAVITY_DISABLE,
  antigravityCommand,
  claudeCommand,
  DENY_RULE,
  SAVE_COMMAND,
} from "./connection";

function Snippet({ value, label }: { value: string; label: string }) {
  return (
    <div className="flex items-start justify-between gap-2 rounded-md border bg-muted/40 px-3 py-2">
      <code className="min-w-0 font-mono text-xs break-all">{value}</code>
      <CopyButton value={value} label={label} />
    </div>
  );
}

/** El token recién creado: no se puede volver a ver, así que solo se cierra a propósito. */
export function TokenDialog({
  token,
  onClose,
}: {
  token: string | null;
  onClose: () => void;
}) {
  const url = `${window.location.origin}/api/panel/mcp`;
  return (
    <Dialog open={token !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="max-h-[85vh] overflow-y-auto sm:max-w-2xl"
        showCloseButton={false}
        onInteractOutside={(event) => event.preventDefault()}
        onEscapeKeyDown={(event) => event.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>Token generado</DialogTitle>
          <DialogDescription>
            Cópialo ahora: no se volverá a mostrar. Da acceso de lectura a los
            datos de esta instalación hasta que caduque o lo revoques.
          </DialogDescription>
        </DialogHeader>
        {token !== null && (
          <div className="grid min-w-0 gap-4 text-sm">
            <Snippet value={token} label="Copiar token" />
            <ol className="grid list-decimal gap-3 pl-5">
              <li className="grid min-w-0 gap-2">
                <span>
                  En el portátil, guarda el token: ejecuta esto, pégalo, pulsa
                  Intro y Ctrl-D.
                </span>
                <Snippet
                  value={SAVE_COMMAND}
                  label="Copiar orden de guardado"
                />
              </li>
              <li>
                Para producción, abre el túnel con{" "}
                <code className="font-mono">make panel-tunnel</code> y déjalo
                abierto mientras uses el MCP.
              </li>
              <li className="grid min-w-0 gap-2">
                <span>
                  Claude Code (si ya estaba registrado, basta con el paso 1):
                </span>
                <Snippet
                  value={claudeCommand(url)}
                  label="Copiar orden de Claude Code"
                />
                <span>
                  Y en tus ajustes de Claude Code, impide que abra el fichero
                  (no evita que lo lea con una orden de terminal):
                </span>
                <Snippet value={DENY_RULE} label="Copiar regla de permisos" />
              </li>
              <li className="grid min-w-0 gap-2">
                <span>
                  Antigravity (guarda el token en claro en{" "}
                  <code className="font-mono">
                    ~/.gemini/config/mcp_config.json
                  </code>
                  ; repítelo con cada token nuevo):
                </span>
                <Snippet
                  value={antigravityCommand(url)}
                  label="Copiar orden de Antigravity"
                />
                <span>
                  Lo ven todas las sesiones de{" "}
                  <code className="font-mono">agy</code>: desactívalo cuando no
                  lo uses.
                </span>
                <Snippet
                  value={ANTIGRAVITY_DISABLE}
                  label="Copiar orden para desactivar"
                />
              </li>
            </ol>
          </div>
        )}
        <DialogFooter>
          <Button type="button" onClick={onClose}>
            Hecho
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
