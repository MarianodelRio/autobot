import { Link } from "@tanstack/react-router";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import { type Status, StatusBadge } from "@/components/status-badge";
import { TimeAgo } from "@/components/time-ago";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatEur, formatNumber } from "@/lib/format";

export type TenantSortKey =
  | "name"
  | "health"
  | "messages"
  | "cost"
  | "last_activity";
export type SortDir = "asc" | "desc";

export interface TenantRow {
  slug: string;
  name: string;
  pack: string;
  channel: string;
  status: string;
  health: string;
  health_reasons?: string[];
  inbound_month: number;
  outbound_month: number;
  cost_eur_month: string;
  last_activity_at: string | null;
}

const COLUMNS: { label: string; sortKey?: TenantSortKey }[] = [
  { label: "Negocio", sortKey: "name" },
  { label: "Pack" },
  { label: "Canal" },
  { label: "Estado" },
  { label: "Salud", sortKey: "health" },
  { label: "Mensajes mes", sortKey: "messages" },
  { label: "Coste", sortKey: "cost" },
  { label: "Última actividad", sortKey: "last_activity" },
];

export function TenantsTable({
  rows,
  sort,
  dir = "asc",
  onSort,
}: {
  rows: TenantRow[];
  sort?: TenantSortKey;
  dir?: SortDir;
  onSort?: (column: TenantSortKey) => void;
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          {COLUMNS.map(({ label, sortKey }) => {
            if (!sortKey || !onSort) {
              return <TableHead key={label}>{label}</TableHead>;
            }
            const active = sort === sortKey;
            const ariaSort = active
              ? dir === "asc"
                ? "ascending"
                : "descending"
              : "none";
            return (
              <TableHead key={label} aria-sort={ariaSort}>
                <button
                  type="button"
                  className="inline-flex items-center gap-1 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-sm"
                  onClick={() => onSort(sortKey)}
                >
                  {label}
                  {active ? (
                    dir === "asc" ? (
                      <ArrowUp className="size-3.5" aria-hidden="true" />
                    ) : (
                      <ArrowDown className="size-3.5" aria-hidden="true" />
                    )
                  ) : (
                    <ArrowUpDown
                      className="size-3.5 text-muted-foreground/60"
                      aria-hidden="true"
                    />
                  )}
                </button>
              </TableHead>
            );
          })}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row.slug}>
            <TableCell>
              <div>
                <Link
                  className="underline"
                  to="/clientes/$slug"
                  params={{ slug: row.slug }}
                >
                  {row.name}
                </Link>
                <div className="font-mono text-xs text-muted-foreground">
                  {row.slug}
                </div>
              </div>
            </TableCell>
            <TableCell>{row.pack}</TableCell>
            <TableCell>{row.channel}</TableCell>
            <TableCell>
              <StatusBadge status={row.status as Status} />
            </TableCell>
            <TableCell
              title={
                row.health_reasons?.length
                  ? row.health_reasons.join(" · ")
                  : undefined
              }
            >
              <StatusBadge status={row.health as Status} />
            </TableCell>
            <TableCell>
              {formatNumber(row.inbound_month)} /{" "}
              {formatNumber(row.outbound_month)}
            </TableCell>
            <TableCell>{formatEur(Number(row.cost_eur_month))}</TableCell>
            <TableCell>
              {row.last_activity_at ? (
                <TimeAgo date={row.last_activity_at} />
              ) : (
                "—"
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
