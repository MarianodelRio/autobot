import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { JsonDiff } from "@/components/json-diff";
import { QueryState } from "@/components/query-state";
import { TimeAgo } from "@/components/time-ago";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { LIVE_FIRST_PAGE, qk } from "@/lib/queries";
import { useApiMutation } from "@/lib/use-api-mutation";

/** the version-history and rollback API already existed; this is its panel
 * UI, with a legible diff (JsonDiff) against the current document. */
export function HistorySection({
  slug,
  current,
  dirty,
  onRolledBack,
  open: controlledOpen,
  onOpenChange: controlledOnOpenChange,
  showTrigger = true,
}: {
  slug: string;
  current: Record<string, unknown>;
  dirty: boolean;
  /** Called after a successful rollback so the editor drops its draft and reloads. */
  onRolledBack: () => void;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  showTrigger?: boolean;
}) {
  const [internalOpen, setInternalOpen] = useState(false);
  const open = controlledOpen ?? internalOpen;
  const setOpen = controlledOnOpenChange ?? setInternalOpen;
  const [preview, setPreview] = useState<number | null>(null);
  const [comment, setComment] = useState("");
  const [pendingRollback, setPendingRollback] = useState<number | null>(null);
  const versions = useInfiniteQuery({
    queryKey: qk.tenantVersions(slug),
    ...LIVE_FIRST_PAGE,
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/tenants/{slug}/versions", {
          params: { path: { slug }, query: { before: pageParam } },
        }),
      ),
    // The backend returns 50 at a time, newest first: a full page may have more.
    getNextPageParam: (last) =>
      last.length >= 50 ? last[last.length - 1]?.version : undefined,
    enabled: open,
  });
  const items = versions.data?.pages.flat() ?? [];
  const version = useQuery({
    queryKey: qk.tenantVersion(slug, preview),
    queryFn: () =>
      unwrap(
        api.GET("/tenants/{slug}/versions/{version}", {
          params: { path: { slug, version: preview ?? 0 } },
        }),
      ),
    enabled: preview !== null,
  });
  const rollback = useApiMutation({
    fn: (toVersion: number) =>
      unwrap(
        api.POST("/tenants/{slug}/rollback", {
          params: { path: { slug } },
          body: { version: toVersion, comment: comment.trim() },
        }),
      ),
    success: "Restaurado",
    error: "No se pudo restaurar.",
    tenant: slug,
    channel: true,
    onSuccess: () => {
      setComment("");
      setPreview(null);
      setPendingRollback(null);
      setOpen(false);
      onRolledBack();
    },
  });

  return (
    <>
      {showTrigger && (
        <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
          Historial
        </Button>
      )}
      <Sheet
        open={open}
        onOpenChange={(value) => {
          setOpen(value);
          if (!value) setPreview(null);
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>Historial de configuración</SheetTitle>
          </SheetHeader>
          <div className="space-y-4 px-4">
            <div>
              <Label htmlFor="rollback-comment">
                Comentario para la restauración (opcional)
              </Label>
              <Input
                id="rollback-comment"
                value={comment}
                onChange={(event) => setComment(event.target.value)}
              />
            </div>
            <QueryState
              query={versions}
              loading="Cargando versiones…"
              error="No se pudo cargar el historial."
            >
              {() => (
                <ul className="space-y-3">
                  {items.map((item) => (
                    <li
                      key={item.version}
                      className="space-y-1 border-b pb-3 last:border-b-0"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium">
                          Versión {item.version}
                        </span>
                        <TimeAgo date={item.created_at} />
                      </div>
                      <p className="text-sm text-muted-foreground">
                        {item.author} · {item.comment || "sin comentario"}
                      </p>
                      <div className="flex gap-2">
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() =>
                            setPreview(
                              preview === item.version ? null : item.version,
                            )
                          }
                        >
                          {preview === item.version
                            ? "Ocultar cambios"
                            : "Ver cambios"}
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={rollback.isPending}
                          onClick={() => setPendingRollback(item.version)}
                        >
                          Volver a esta versión
                        </Button>
                      </div>
                      {preview === item.version && (
                        <div className="pt-2">
                          {version.isPending ? (
                            <p>Cargando cambios…</p>
                          ) : version.isError ? (
                            <p
                              role="alert"
                              className="text-sm text-destructive"
                            >
                              No se pudieron cargar los cambios.
                            </p>
                          ) : (
                            <JsonDiff
                              before={version.data.document}
                              after={current}
                            />
                          )}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </QueryState>
            {versions.hasNextPage && (
              <Button
                variant="outline"
                size="sm"
                disabled={versions.isFetchingNextPage}
                onClick={() => void versions.fetchNextPage()}
              >
                Cargar más versiones
              </Button>
            )}
          </div>
        </SheetContent>
      </Sheet>
      <ConfirmDialog
        open={pendingRollback !== null}
        onOpenChange={(next) => {
          if (!next) setPendingRollback(null);
        }}
        title={
          pendingRollback !== null
            ? `¿Volver a la versión ${pendingRollback}?`
            : ""
        }
        description={
          dirty
            ? "Hay cambios sin guardar que se perderán. Se creará una versión nueva con ese contenido."
            : "Se creará una versión nueva con ese contenido."
        }
        confirmLabel="Restaurar"
        variant="destructive"
        onConfirm={() => {
          if (pendingRollback === null) return;
          const target = pendingRollback;
          setPendingRollback(null);
          rollback.mutate(target);
        }}
      />
    </>
  );
}
