import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { QueryState } from "@/components/query-state";
import { StatusDot } from "@/components/status-dot";
import { TimeAgo } from "@/components/time-ago";
import { Button } from "@/components/ui/button";
import { errorDetail } from "@/lib/errors";
import { formatDate } from "@/lib/format";
import { qk } from "@/lib/queries";
import { clearSetupResults } from "@/lib/setup-checks";
import { useApiMutation } from "@/lib/use-api-mutation";

type Detail = components["schemas"]["TenantDetail"];

/** "Horarios en uso" and "Aplicar" for a pack with a dataset (today, `bus`'s
 * "timetable"); the content itself never reaches the panel, only its origin and
 * whether a newer library version exists. */
export function DatasetSection({
  detail,
  dataset,
}: {
  detail: Detail;
  dataset: string;
}) {
  const [confirming, setConfirming] = useState(false);
  const client = useQueryClient();
  const status = useQuery({
    queryKey: qk.tenantDataset(detail.slug, dataset),
    queryFn: () =>
      unwrap(
        api.GET("/tenants/{slug}/datasets/{dataset}", {
          params: { path: { slug: detail.slug, dataset } },
        }),
      ),
  });
  const apply = useApiMutation({
    fn: () => {
      const name = status.data?.source_name;
      if (!name) throw new Error("Sin origen conocido");
      return unwrap(
        api.POST("/tenants/{slug}/datasets/{dataset}/apply", {
          params: { path: { slug: detail.slug, dataset } },
          body: { name, comment: "" },
        }),
      );
    },
    success: ({ owner_dates_kept: kept }) =>
      kept.length === 0
        ? "Horarios actualizados."
        : `Horarios actualizados. Se mantienen los cambios del dueño: ${kept.map(formatDate).join(", ")}.`,
    tenant: detail.slug,
    onSuccess: () => {
      clearSetupResults(client, detail.slug);
      setConfirming(false);
    },
  });
  return (
    <QueryState
      query={status}
      loading="Cargando horarios…"
      loadingClassName="text-sm"
      error="No se pudieron cargar los horarios."
    >
      {(d) => (
        <div className="space-y-2 border-t pt-4 text-sm">
          <h3 className="font-medium text-muted-foreground">Horarios en uso</h3>
          {d.version === null ? (
            <p className="text-status-warning">
              Sin horarios elegidos todavía (se exigen al dar de alta).
            </p>
          ) : (
            <>
              <p>
                {d.source_name ? (
                  <>
                    <strong>{d.source_name}</strong> v{d.source_version} de la
                    biblioteca
                  </>
                ) : (
                  "Importados directamente (fuera de la biblioteca)"
                )}
                {d.created_at && (
                  <>
                    {" "}
                    · <TimeAgo date={d.created_at} />
                  </>
                )}
              </p>
              {d.newer_version_available != null && (
                <div className="flex items-center gap-2">
                  <StatusDot level="notice" />
                  <span>
                    Hay una versión más nueva ({d.source_name} v
                    {d.newer_version_available}).
                  </span>
                  {!confirming ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => setConfirming(true)}
                    >
                      Aplicar
                    </Button>
                  ) : (
                    <>
                      <Button
                        type="button"
                        size="sm"
                        disabled={apply.isPending}
                        onClick={() => apply.mutate()}
                      >
                        Confirmar
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => setConfirming(false)}
                      >
                        Cancelar
                      </Button>
                    </>
                  )}
                </div>
              )}
            </>
          )}
          {apply.isError && (
            <p role="alert" className="text-sm text-destructive">
              {errorDetail(apply.error, "No se pudo aplicar.")}
            </p>
          )}
        </div>
      )}
    </QueryState>
  );
}
