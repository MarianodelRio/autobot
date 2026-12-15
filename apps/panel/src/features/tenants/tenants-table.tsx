import { Link } from "@tanstack/react-router";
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

const COLUMNS = [
  "Negocio",
  "Pack",
  "Canal",
  "Estado",
  "Salud",
  "Mensajes mes",
  "Coste",
  "Última actividad",
];

export function TenantsTable({ rows }: { rows: TenantRow[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          {COLUMNS.map((label) => (
            <TableHead key={label}>{label}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row.slug}>
            <TableCell>
              <Link
                className="underline"
                to="/clientes/$slug"
                params={{ slug: row.slug }}
              >
                {row.name}
              </Link>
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
