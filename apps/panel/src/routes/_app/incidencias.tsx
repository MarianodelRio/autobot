import { createFileRoute } from "@tanstack/react-router";
import {
  IncidentsPage,
  type IncidentsSearch,
} from "@/features/incidents/incidents-page";

export const Route = createFileRoute("/_app/incidencias")({
  component: IncidentsRoute,
  validateSearch: (search: Record<string, unknown>): IncidentsSearch => {
    const out: IncidentsSearch = {};
    if (
      search.severity === "critical" ||
      search.severity === "warning" ||
      search.severity === "notice"
    ) {
      out.severity = search.severity;
    }
    if (typeof search.tenant === "string" && search.tenant) {
      out.tenant = search.tenant;
    }
    return out;
  },
});

function IncidentsRoute() {
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  return (
    <IncidentsPage
      search={search}
      onSearchChange={(next) =>
        void navigate({
          search: next,
          replace: true,
        })
      }
    />
  );
}
