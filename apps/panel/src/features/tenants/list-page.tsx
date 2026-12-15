import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { QueryState } from "@/components/query-state";
import { Input } from "@/components/ui/input";
import { tenantsQueryOptions } from "@/lib/queries";
import { TenantsTable } from "./tenants-table";

const STATUS_LABEL: Record<string, string> = {
  active: "Activo",
  paused: "Pausado",
  onboarding: "En alta",
  offboarded: "De baja",
};

export function TenantListPage() {
  const [search, setSearch] = useState("");
  const [pack, setPack] = useState("");
  const [status, setStatus] = useState("");
  const query = useQuery(tenantsQueryOptions());
  const rows = query.data ?? [];
  const filtered = rows.filter(
    (row) =>
      `${row.name} ${row.slug}`
        .toLocaleLowerCase()
        .includes(search.toLocaleLowerCase()) &&
      (!pack || row.pack === pack) &&
      (!status || row.status === status),
  );
  return (
    <div>
      <PageHeader
        title="Clientes"
        help="procedimientos/panel/#clientes"
        actions={
          <Link
            className="rounded-md bg-primary px-4 py-2 text-sm text-primary-foreground"
            to="/clientes/nuevo"
          >
            Nuevo cliente
          </Link>
        }
      />
      <div className="mb-4 flex flex-wrap gap-3">
        <Input
          className="max-w-xs"
          aria-label="Buscar clientes"
          placeholder="Buscar clientes"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        <select
          className="rounded-md border bg-background px-3"
          aria-label="Pack"
          value={pack}
          onChange={(event) => setPack(event.target.value)}
        >
          <option value="">Todos los packs</option>
          {[...new Set(rows.map((row) => row.pack))].map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
        <select
          className="rounded-md border bg-background px-3"
          aria-label="Estado"
          value={status}
          onChange={(event) => setStatus(event.target.value)}
        >
          <option value="">Todos los estados</option>
          {[...new Set(rows.map((row) => row.status))].map((value) => (
            <option key={value} value={value}>
              {STATUS_LABEL[value] ?? value}
            </option>
          ))}
        </select>
      </div>
      <QueryState
        query={query}
        loading="Cargando clientes…"
        error="No se pudieron cargar los clientes."
        isEmpty={() => filtered.length === 0}
        empty={<EmptyState message="No hay clientes que mostrar." />}
      >
        {() => <TenantsTable rows={filtered} />}
      </QueryState>
    </div>
  );
}
