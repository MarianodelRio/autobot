import { useState } from "react";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { QueryConsole, readLastQuery } from "./query-console";
import { TableInfoDialog } from "./table-info-dialog";
import { TableList } from "./table-list";
import type { TableSummary } from "./use-tables";

const DEFAULT_SQL = "SELECT 1";

export function DataPage() {
  const [sql, setSql] = useState(() => readLastQuery()?.sql || DEFAULT_SQL);
  const [selected, setSelected] = useState<TableSummary | null>(null);
  const [pendingInsert, setPendingInsert] = useState<string | null>(null);

  function handleInsertSql(nextSql: string) {
    const trimmed = sql.trim();
    if (
      trimmed === "" ||
      trimmed === DEFAULT_SQL ||
      trimmed === nextSql.trim()
    ) {
      setSql(nextSql);
      return;
    }
    setPendingInsert(nextSql);
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Datos" help="procedimientos/panel/#datos" />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <Card>
          <CardHeader>
            <CardTitle>Consola SQL</CardTitle>
          </CardHeader>
          <CardContent>
            <QueryConsole sql={sql} onSqlChange={setSql} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Tablas</CardTitle>
          </CardHeader>
          <CardContent>
            <TableList onSelect={setSelected} />
          </CardContent>
        </Card>
      </div>
      <TableInfoDialog
        table={selected}
        open={selected !== null}
        onOpenChange={(open) => {
          if (!open) setSelected(null);
        }}
        onInsert={handleInsertSql}
      />
      <ConfirmDialog
        open={pendingInsert !== null}
        onOpenChange={(open) => {
          if (!open) setPendingInsert(null);
        }}
        title="¿Sustituir la consulta actual?"
        description="El editor contiene una consulta modificada. Si continúas, se reemplazará por el SELECT de esta tabla."
        confirmLabel="Sustituir"
        onConfirm={() => {
          if (pendingInsert !== null) {
            setSql(pendingInsert);
            setPendingInsert(null);
          }
        }}
      />
    </div>
  );
}
