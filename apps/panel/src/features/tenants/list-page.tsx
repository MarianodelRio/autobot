import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { QueryState } from "@/components/query-state";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { tenantsQueryOptions } from "@/lib/queries";
import {
  type SortDir,
  type TenantRow,
  type TenantSortKey,
  TenantsTable,
} from "./tenants-table";

export type TenantsSearch = {
  q?: string;
  pack?: string;
  status?: string;
  sort?: TenantSortKey;
  dir?: SortDir;
};

const STATUS_LABEL: Record<string, string> = {
  active: "Activo",
  paused: "Pausado",
  onboarding: "En alta",
  offboarded: "De baja",
};

const HEALTH_RANK: Record<string, number> = {
  critical: 0,
  warning: 1,
  notice: 2,
  ok: 3,
};

function compareTenants(
  a: TenantRow,
  b: TenantRow,
  sort: TenantSortKey,
  dir: SortDir,
): number {
  const factor = dir === "asc" ? 1 : -1;
  switch (sort) {
    case "name":
      return (
        a.name.localeCompare(b.name, "es", { sensitivity: "base" }) * factor
      );
    case "health": {
      const rankA = HEALTH_RANK[a.health] ?? 4;
      const rankB = HEALTH_RANK[b.health] ?? 4;
      return (rankA - rankB) * factor;
    }
    case "messages": {
      const totalA = a.inbound_month + a.outbound_month;
      const totalB = b.inbound_month + b.outbound_month;
      return (totalA - totalB) * factor;
    }
    case "cost":
      return (Number(a.cost_eur_month) - Number(b.cost_eur_month)) * factor;
    case "last_activity": {
      if (!a.last_activity_at && !b.last_activity_at) return 0;
      if (!a.last_activity_at) return 1;
      if (!b.last_activity_at) return -1;
      return (
        (Date.parse(a.last_activity_at) - Date.parse(b.last_activity_at)) *
        factor
      );
    }
  }
}

export function TenantListPage({
  search: controlledSearch,
  onSearchChange,
}: {
  search?: TenantsSearch;
  onSearchChange?: (updater: (prev: TenantsSearch) => TenantsSearch) => void;
}) {
  const [localSearch, setLocalSearch] = useState<TenantsSearch>(
    controlledSearch ?? {},
  );
  const activeSearch = onSearchChange ? (controlledSearch ?? {}) : localSearch;
  const [queryText, setQueryText] = useState(activeSearch.q ?? "");
  const lastCommittedQ = useRef(activeSearch.q ?? "");

  const updateSearch = useCallback(
    (patch: Partial<TenantsSearch>) => {
      const apply = (prev: TenantsSearch): TenantsSearch => {
        const next: TenantsSearch = { ...prev, ...patch };
        if (!next.q) delete next.q;
        if (!next.pack) delete next.pack;
        if (!next.status) delete next.status;
        if (!next.sort) {
          delete next.sort;
          delete next.dir;
        }
        return next;
      };
      if (onSearchChange) onSearchChange(apply);
      else setLocalSearch(apply);
    },
    [onSearchChange],
  );

  useEffect(() => {
    const incoming = activeSearch.q ?? "";
    if (incoming !== lastCommittedQ.current) {
      lastCommittedQ.current = incoming;
      setQueryText(incoming);
    }
  }, [activeSearch.q]);

  useEffect(() => {
    if (queryText === lastCommittedQ.current) return;
    const timer = window.setTimeout(() => {
      lastCommittedQ.current = queryText;
      updateSearch({ q: queryText });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [queryText, updateSearch]);

  const pack = activeSearch.pack ?? "";
  const status = activeSearch.status ?? "";
  const sort = activeSearch.sort;
  const dir: SortDir = activeSearch.dir ?? "asc";
  const hasFilters = Boolean(queryText || pack || status);

  const query = useQuery(tenantsQueryOptions());
  const rows = query.data ?? [];
  const filtered = rows.filter(
    (row) =>
      `${row.name} ${row.slug}`
        .toLocaleLowerCase()
        .includes(queryText.toLocaleLowerCase()) &&
      (!pack || row.pack === pack) &&
      (!status || row.status === status),
  );
  const sorted = sort
    ? [...filtered].sort((a, b) => compareTenants(a, b, sort, dir))
    : filtered;

  const packOptions = Array.from(
    new Set([...rows.map((row) => row.pack), ...(pack ? [pack] : [])]),
  );
  const statusOptions = Array.from(
    new Set([...rows.map((row) => row.status), ...(status ? [status] : [])]),
  );

  function handleSort(column: TenantSortKey) {
    const nextDir: SortDir = sort === column && dir === "asc" ? "desc" : "asc";
    updateSearch({ sort: column, dir: nextDir });
  }

  function clearFilters() {
    lastCommittedQ.current = "";
    setQueryText("");
    updateSearch({ q: undefined, pack: undefined, status: undefined });
  }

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
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Input
          className="max-w-xs"
          aria-label="Buscar clientes"
          placeholder="Buscar clientes"
          value={queryText}
          onChange={(event) => setQueryText(event.target.value)}
        />
        <select
          className="rounded-md border bg-background px-3 py-1.5 text-sm"
          aria-label="Pack"
          value={pack}
          onChange={(event) => updateSearch({ pack: event.target.value })}
        >
          <option value="">Todos los packs</option>
          {packOptions.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
        <select
          className="rounded-md border bg-background px-3 py-1.5 text-sm"
          aria-label="Estado"
          value={status}
          onChange={(event) => updateSearch({ status: event.target.value })}
        >
          <option value="">Todos los estados</option>
          {statusOptions.map((value) => (
            <option key={value} value={value}>
              {STATUS_LABEL[value] ?? value}
            </option>
          ))}
        </select>
        {hasFilters && (
          <Button variant="ghost" size="sm" onClick={clearFilters}>
            Limpiar filtros
          </Button>
        )}
        {query.data && (
          <span className="ml-auto text-sm text-muted-foreground">
            {filtered.length} de {rows.length} clientes
          </span>
        )}
      </div>
      <QueryState
        query={query}
        loading="Cargando clientes…"
        error="No se pudieron cargar los clientes."
        isEmpty={() => filtered.length === 0}
        empty={<EmptyState message="No hay clientes que mostrar." />}
      >
        {() => (
          <TenantsTable
            rows={sorted}
            sort={sort}
            dir={dir}
            onSort={handleSort}
          />
        )}
      </QueryState>
    </div>
  );
}
