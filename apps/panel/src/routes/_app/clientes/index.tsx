import { createFileRoute } from "@tanstack/react-router";
import {
  TenantListPage,
  type TenantsSearch,
} from "@/features/tenants/list-page";
import type { TenantSortKey } from "@/features/tenants/tenants-table";

const SORT_KEYS = new Set<TenantSortKey>([
  "name",
  "health",
  "messages",
  "cost",
  "last_activity",
]);

export const Route = createFileRoute("/_app/clientes/")({
  component: TenantsRoute,
  validateSearch: (search: Record<string, unknown>): TenantsSearch => {
    const out: TenantsSearch = {};
    if (typeof search.q === "string" && search.q) out.q = search.q;
    else if (typeof search.q === "number") out.q = String(search.q);
    if (typeof search.pack === "string" && search.pack) out.pack = search.pack;
    if (typeof search.status === "string" && search.status)
      out.status = search.status;
    if (
      typeof search.sort === "string" &&
      SORT_KEYS.has(search.sort as TenantSortKey)
    ) {
      out.sort = search.sort as TenantSortKey;
      if (search.dir === "asc" || search.dir === "desc") {
        out.dir = search.dir;
      }
    }
    return out;
  },
});

function TenantsRoute() {
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  return (
    <TenantListPage
      search={search}
      onSearchChange={(updater) =>
        void navigate({
          search: (prev) => updater(prev),
          replace: true,
        })
      }
    />
  );
}
