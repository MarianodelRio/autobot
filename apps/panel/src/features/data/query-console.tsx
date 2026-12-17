import { useState } from "react";
import { toast } from "sonner";
import { api, unwrap } from "@/api/client";
import { CodeEditor } from "@/components/code-editor";
import { CopyButton } from "@/components/copy-button";
import { TenantSelect } from "@/components/tenant-select";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { downloadCsv, toDelimited } from "@/lib/csv";
import { errorMessage } from "@/lib/errors";
import { useApiMutation } from "@/lib/use-api-mutation";
import { sqlSchemaFrom, useTables } from "./use-tables";

const STORAGE_KEY = "autobot.panel.data.lastQuery";
export const SQL_HISTORY_KEY = "autobot_panel_sql_history";
const MAX_SQL_HISTORY = 15;
const LONG_CELL_THRESHOLD = 120;

export const SQL_SNIPPETS: readonly { label: string; sql: string }[] = [
  {
    label: "Negocios activos",
    sql: "SELECT slug, name, pack, status FROM tenant WHERE status = 'active' ORDER BY slug LIMIT 50",
  },
  {
    label: "Últimos eventos recibidos",
    sql: "SELECT id, tenant_id, channel, kind, status, received_at, processed_at FROM inbound_event ORDER BY received_at DESC LIMIT 50",
  },
  {
    label: "Mensajes salientes fallidos o ambiguos",
    sql: "SELECT id, tenant_id, channel, kind, status, attempts, created_at, sent_at, failed_at FROM outbound_message WHERE status IN ('failed', 'unknown') ORDER BY created_at DESC LIMIT 50",
  },
  {
    label: "Incidencias abiertas",
    sql: "SELECT kind, severity, occurrences, case_count, last_seen_at, details FROM ops_alert WHERE resolved_at IS NULL ORDER BY last_seen_at DESC LIMIT 50",
  },
  {
    label: "Cola de trabajos por estado",
    sql: "SELECT status, count(*) AS total FROM procrastinate_jobs GROUP BY status ORDER BY total DESC",
  },
];

function readLastQuery(): { sql: string; tenant: string } | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      "sql" in parsed &&
      typeof parsed.sql === "string"
    ) {
      const tenant =
        "tenant" in parsed && typeof parsed.tenant === "string"
          ? parsed.tenant
          : "";
      return { sql: parsed.sql, tenant };
    }
    return null;
  } catch {
    return null;
  }
}

function writeLastQuery(value: { sql: string; tenant: string }): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
  } catch {
    // localStorage can be unavailable (private mode, quota); losing the
    // "remember my last query" convenience is not worth failing the run for.
  }
}

function readSqlHistory(): string[] {
  try {
    const raw = localStorage.getItem(SQL_HISTORY_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const seen = new Set<string>();
    const unique: string[] = [];
    for (const item of parsed) {
      if (typeof item !== "string") continue;
      const trimmed = item.trim();
      if (!trimmed || seen.has(trimmed)) continue;
      seen.add(trimmed);
      unique.push(trimmed);
      if (unique.length >= MAX_SQL_HISTORY) break;
    }
    return unique;
  } catch {
    return [];
  }
}

function recordSqlHistory(query: string): string[] {
  const normalized = query.trim();
  const current = readSqlHistory();
  if (!normalized) return current;
  const next = [
    normalized,
    ...current.filter((item) => item !== normalized),
  ].slice(0, MAX_SQL_HISTORY);
  try {
    localStorage.setItem(SQL_HISTORY_KEY, JSON.stringify(next));
  } catch {
    // Same tolerance as writeLastQuery when storage is unavailable or full.
  }
  return next;
}

function formatHistoryOption(sql: string): string {
  const singleLine = sql.replace(/\s+/g, " ").trim();
  return singleLine.length > 72 ? `${singleLine.slice(0, 72)}…` : singleLine;
}

/** A cell as text: objects (jsonb, arrays) as JSON, never "[object Object]". */
export function displayCell(value: unknown): string {
  if (value === null || value === undefined) return "—";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

interface InspectedCell {
  column: string;
  isJson: boolean;
  formatted: string;
}

function inspectCell(
  value: unknown,
): { isJson: boolean; formatted: string } | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "object") {
    return { isJson: true, formatted: JSON.stringify(value, null, 2) };
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
      try {
        const parsed: unknown = JSON.parse(trimmed);
        if (typeof parsed === "object" && parsed !== null) {
          return { isJson: true, formatted: JSON.stringify(parsed, null, 2) };
        }
      } catch {
        // Not valid JSON (e.g. truncated by backend); fall through to length check.
      }
    }
    if (value.length > LONG_CELL_THRESHOLD) {
      return { isJson: false, formatted: value };
    }
  }
  return null;
}

export { readLastQuery };

export function QueryConsole({
  sql,
  onSqlChange,
}: {
  sql: string;
  onSqlChange: (sql: string) => void;
}) {
  const [tenant, setTenant] = useState(() => readLastQuery()?.tenant || "");
  const [history, setHistory] = useState<string[]>(() => readSqlHistory());
  const [inspectedCell, setInspectedCell] = useState<InspectedCell | null>(
    null,
  );
  const tables = useTables();
  const run = useApiMutation({
    fn: (vars: { sql: string; tenant: string }) =>
      unwrap(api.POST("/data/query", { body: vars })),
    onSuccess: (_data, vars) => {
      writeLastQuery(vars);
      setHistory(recordSqlHistory(vars.sql));
    },
  });
  const result = run.data;
  const selectClass =
    "h-9 max-w-xs rounded-md border border-input bg-background px-3 py-1 text-sm text-foreground shadow-xs outline-none transition-colors focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <TenantSelect value={tenant} onChange={setTenant} />
        <select
          aria-label="Historial de consultas"
          className={selectClass}
          value=""
          disabled={history.length === 0}
          onChange={(event) => {
            if (event.target.value) onSqlChange(event.target.value);
          }}
        >
          <option value="">
            {history.length > 0
              ? `Historial (${history.length})`
              : "Sin historial reciente"}
          </option>
          {history.map((item) => (
            <option key={item} value={item}>
              {formatHistoryOption(item)}
            </option>
          ))}
        </select>
        <select
          aria-label="Consultas de ejemplo"
          className={selectClass}
          value=""
          onChange={(event) => {
            if (event.target.value) onSqlChange(event.target.value);
          }}
        >
          <option value="">Consultas de ejemplo…</option>
          {SQL_SNIPPETS.map((snippet) => (
            <option key={snippet.label} value={snippet.sql}>
              {snippet.label}
            </option>
          ))}
        </select>
        <Button
          loading={run.isPending}
          onClick={() => run.mutate({ sql, tenant })}
        >
          Ejecutar (⌘↵)
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        El selector de cliente es un filtro de comodidad, no una frontera de
        seguridad: la consola es de solo lectura, pero una consulta puede
        cambiar el filtro (<code>set_config</code>) y ver otros clientes.
      </p>
      <CodeEditor
        value={sql}
        onChange={onSqlChange}
        sqlSchema={sqlSchemaFrom(tables.data)}
        onRun={() => run.mutate({ sql, tenant })}
      />
      {run.isError && (
        <p role="alert" className="text-destructive">
          {errorMessage(run.error, "No se pudo ejecutar la consulta.")}
        </p>
      )}
      {result && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
            <span>{result.duration_ms} ms</span>
            <span>{result.rows.length} filas</span>
            {result.truncated && (
              <span className="text-status-notice">
                Resultado truncado: afina la consulta.
              </span>
            )}
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                void navigator.clipboard?.writeText(
                  toDelimited(
                    result.columns.map((c) => c.name),
                    result.rows,
                    "\t",
                  ),
                );
                toast.success("Copiado.");
              }}
            >
              Copiar
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                downloadCsv(
                  "consulta.csv",
                  toDelimited(
                    result.columns.map((c) => c.name),
                    result.rows,
                    ",",
                  ),
                )
              }
            >
              Descargar CSV
            </Button>
          </div>
          <div className="max-h-[24rem] overflow-auto rounded-md border">
            <table className="w-full text-sm">
              <thead className="sticky top-0 z-10 bg-card">
                <tr>
                  {result.columns.map((column, index) => (
                    <th
                      // biome-ignore lint/suspicious/noArrayIndexKey: columns may repeat a name
                      key={`${index}:${column.name}`}
                      className="border-b px-2 py-1 text-left shadow-[inset_0_-1px_0_var(--border)]"
                    >
                      {column.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.rows.map((row, rowIndex) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: result rows have no identity of their own
                  <tr key={rowIndex}>
                    {row.map((value, index) => {
                      const text = displayCell(value);
                      const inspectable = inspectCell(value);
                      const columnName =
                        result.columns[index]?.name ?? `Columna ${index + 1}`;
                      return (
                        <td
                          // biome-ignore lint/suspicious/noArrayIndexKey: columns may repeat a name
                          key={index}
                          className="border-b px-2 py-1"
                        >
                          {inspectable ? (
                            <button
                              type="button"
                              aria-label={`Ver contenido completo de ${columnName}`}
                              title="Ver contenido completo"
                              onClick={() =>
                                setInspectedCell({
                                  column: columnName,
                                  ...inspectable,
                                })
                              }
                              className="block max-w-[24rem] truncate text-left underline decoration-muted-foreground/50 decoration-dotted underline-offset-2 hover:text-primary"
                            >
                              {text}
                            </button>
                          ) : (
                            text
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <Dialog
        open={inspectedCell !== null}
        onOpenChange={(open) => {
          if (!open) setInspectedCell(null);
        }}
      >
        <DialogContent className="sm:max-w-2xl">
          {inspectedCell && (
            <>
              <DialogHeader>
                <div className="flex items-center justify-between gap-2 pr-6">
                  <DialogTitle className="font-mono">
                    {inspectedCell.column}
                  </DialogTitle>
                  <CopyButton
                    value={inspectedCell.formatted}
                    label="Copiar valor"
                  />
                </div>
                <DialogDescription>
                  {inspectedCell.isJson
                    ? "Contenido JSON formateado."
                    : "Contenido completo de la celda."}
                </DialogDescription>
              </DialogHeader>
              <pre className="max-h-[60vh] min-w-0 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs whitespace-pre-wrap break-words">
                {inspectedCell.formatted}
              </pre>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
