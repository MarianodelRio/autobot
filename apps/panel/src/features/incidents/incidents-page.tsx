import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import { PageHeader } from "@/components/page-header";
import { QueryState } from "@/components/query-state";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { LIVE, qk } from "@/lib/queries";
import { ClosedHistory } from "./history";
import { IncidentCard } from "./incident-card";

const SEVERITIES = ["critical", "warning", "notice"] as const;
export type IncidentSeverityFilter = (typeof SEVERITIES)[number];

export type IncidentsSearch = {
  severity?: IncidentSeverityFilter;
  tenant?: string;
};

const PLATFORM_FILTER = "_platform";

const SEVERITY_LABEL: Record<IncidentSeverityFilter, string> = {
  critical: "Crítico",
  warning: "Alerta",
  notice: "Aviso",
};

export function IncidentsPage({
  search = {},
  onSearchChange,
}: {
  search?: IncidentsSearch;
  onSearchChange?: (next: IncidentsSearch) => void;
}) {
  const [historyOpen, setHistoryOpen] = useState(false);
  const query = useQuery({
    queryKey: qk.incidents(),
    queryFn: () => unwrap(api.GET("/incidents")),
    ...LIVE,
  });

  const activeSeverity = search.severity;
  const activeTenant = search.tenant ?? "";
  const hasFilters = Boolean(activeSeverity || activeTenant);

  function updateSearch(patch: Partial<IncidentsSearch>) {
    if (!onSearchChange) return;
    const next: IncidentsSearch = { ...search, ...patch };
    if (!next.severity) delete next.severity;
    if (!next.tenant) delete next.tenant;
    onSearchChange(next);
  }

  function clearFilters() {
    onSearchChange?.({});
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Incidencias"
        help="procedimientos/panel/#incidencias"
        actions={
          query.data && query.data.total > 0 ? (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              {SEVERITIES.filter((s) => query.data.by_severity[s] > 0).map(
                (s) => (
                  <span key={s} className="flex items-center gap-1.5">
                    <StatusBadge status={s} />
                    {query.data.by_severity[s]}
                  </span>
                ),
              )}
            </div>
          ) : undefined
        }
      />
      <QueryState
        query={query}
        loading="Cargando incidencias…"
        error="No se pudieron cargar las incidencias."
        isEmpty={(data) => data.total === 0}
        empty={
          <Card>
            <CardContent className="py-6 text-center">
              <p className="font-medium">Todo en orden</p>
              <p className="text-sm text-muted-foreground">
                No hay incidencias abiertas.
              </p>
            </CardContent>
          </Card>
        }
      >
        {(data) => {
          const tenantOptions = Array.from(
            new Set([
              ...data.items
                .map((item) => item.tenant)
                .filter((slug): slug is string => Boolean(slug)),
              ...(activeTenant && activeTenant !== PLATFORM_FILTER
                ? [activeTenant]
                : []),
            ]),
          ).sort();
          const hasPlatformIncidents =
            activeTenant === PLATFORM_FILTER ||
            data.items.some((item) => !item.tenant);

          const filtered = data.items.filter((incident) => {
            if (activeSeverity && incident.severity !== activeSeverity) {
              return false;
            }
            if (activeTenant === PLATFORM_FILTER) {
              return incident.tenant == null;
            }
            if (activeTenant) {
              return incident.tenant === activeTenant;
            }
            return true;
          });

          return (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <fieldset
                  aria-label="Filtrar por severidad"
                  className="flex flex-wrap items-center gap-1.5 border-0 p-0"
                >
                  <Button
                    type="button"
                    size="sm"
                    variant={!activeSeverity ? "default" : "outline"}
                    aria-pressed={!activeSeverity}
                    onClick={() => updateSearch({ severity: undefined })}
                  >
                    Todas
                  </Button>
                  {SEVERITIES.map((severity) => (
                    <Button
                      key={severity}
                      type="button"
                      size="sm"
                      variant={
                        activeSeverity === severity ? "default" : "outline"
                      }
                      aria-pressed={activeSeverity === severity}
                      onClick={() =>
                        updateSearch({
                          severity:
                            activeSeverity === severity ? undefined : severity,
                        })
                      }
                    >
                      {SEVERITY_LABEL[severity]}
                    </Button>
                  ))}
                </fieldset>
                <select
                  aria-label="Cliente"
                  className="h-8 rounded-md border border-input bg-background px-2.5 text-sm text-foreground shadow-xs outline-none transition-colors focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
                  value={activeTenant}
                  onChange={(event) =>
                    updateSearch({ tenant: event.target.value || undefined })
                  }
                >
                  <option value="">Todos los clientes</option>
                  {hasPlatformIncidents && (
                    <option value={PLATFORM_FILTER}>Solo plataforma</option>
                  )}
                  {tenantOptions.map((slug) => (
                    <option key={slug} value={slug}>
                      {slug}
                    </option>
                  ))}
                </select>
                {hasFilters && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={clearFilters}
                  >
                    Limpiar filtros
                  </Button>
                )}
              </div>
              {filtered.length === 0 ? (
                <Card>
                  <CardContent className="space-y-2 py-6 text-center">
                    <p className="font-medium">
                      No hay incidencias que coincidan con los filtros.
                    </p>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={clearFilters}
                    >
                      Limpiar filtros
                    </Button>
                  </CardContent>
                </Card>
              ) : (
                <div className="space-y-3">
                  {filtered.map((incident) => (
                    <IncidentCard key={incident.id} incident={incident} />
                  ))}
                </div>
              )}
            </div>
          );
        }}
      </QueryState>
      <details
        open={historyOpen}
        onToggle={(event) =>
          setHistoryOpen((event.target as HTMLDetailsElement).open)
        }
      >
        <summary className="cursor-pointer text-sm text-muted-foreground">
          Historial
        </summary>
        {historyOpen && (
          <div className="mt-3">
            <ClosedHistory />
          </div>
        )}
      </details>
    </div>
  );
}
