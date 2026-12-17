import {
  keepPreviousData,
  useInfiniteQuery,
  useQuery,
} from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { QueryState } from "@/components/query-state";
import { TimeAgo } from "@/components/time-ago";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { STATUS_LABEL } from "@/features/activity/components/timeline";
import { useDebouncedCallback } from "@/hooks/use-debounced-callback";
import { downloadJson } from "@/lib/download";
import { errorMessage } from "@/lib/errors";
import { qk } from "@/lib/queries";
import { useApiMutation } from "@/lib/use-api-mutation";

function totalLabel(page: { total: number; term: string } | undefined) {
  if (!page) return null;
  const noun = page.term ? "resultado" : "contacto";
  return `${page.total} ${noun}${page.total === 1 ? "" : "s"}`;
}

export function ContactsTab({ slug }: { slug: string }) {
  // Another tenant is another list: no search, pending keystroke, open contact
  // or previous page is carried over.
  return <ContactList key={slug} slug={slug} />;
}

function ContactList({ slug }: { slug: string }) {
  const [search, setSearch] = useState("");
  // What is asked for: the text of the field, once the typing stops.
  const [term, setTerm] = useState("");
  const debouncedTerm = useDebouncedCallback(setTerm, 300);
  const [selected, setSelected] = useState<string | null>(null);
  const [forgetOpen, setForgetOpen] = useState(false);
  const exportContact = useApiMutation({
    fn: (id: string) =>
      unwrap(api.GET("/contacts/{id}/export", { params: { path: { id } } })),
    onSuccess: (result, id) => downloadJson(`contacto-${id}.json`, result),
    error: "No se pudo exportar.",
  });
  const forgetContact = useApiMutation({
    fn: (id: string) =>
      unwrap(api.POST("/contacts/{id}/forget", { params: { path: { id } } })),
    success: "Contacto olvidado.",
    error: "No se pudo olvidar el contacto.",
    tenant: slug,
    appliesConfig: false,
    onSuccess: () => {
      setForgetOpen(false);
      setSelected(null);
    },
  });
  const list = useInfiniteQuery({
    queryKey: qk.contactsSearch(slug, term),
    // Every read of this list is audited: only when the operator asks for it
    // (opening the tab, searching, «Cargar más»), never on a timer or on focus.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchOnMount: "always",
    // Nothing kept after leaving: coming back reads (and audits) one page, not
    // every page loaded before.
    gcTime: 0,
    initialPageParam: "",
    queryFn: async ({ pageParam }) => {
      const page = await unwrap(
        api.GET("/tenants/{slug}/contacts", {
          params: {
            path: { slug },
            query: { search: term, cursor: pageParam },
          },
        }),
      );
      // The label of the total belongs to the list shown, not to the field.
      return { ...page, term };
    },
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    // The previous list stays while the next one loads.
    placeholderData: keepPreviousData,
  });
  const detail = useQuery({
    queryKey: qk.contact(selected),
    queryFn: () =>
      unwrap(
        api.GET("/contacts/{id}", { params: { path: { id: selected ?? "" } } }),
      ),
    enabled: selected !== null,
    gcTime: 0,
    staleTime: 0,
  });
  return (
    <div className="space-y-4">
      <Input
        aria-label="Buscar contactos"
        placeholder="Buscar contactos"
        value={search}
        onChange={(event) => {
          setSearch(event.target.value);
          debouncedTerm(event.target.value);
        }}
      />
      <QueryState
        query={list}
        loading="Cargando contactos…"
        error="No se pudieron cargar los contactos."
        isEmpty={(data) => data.pages.every((page) => page.items.length === 0)}
        empty={<EmptyState message="No hay contactos." />}
      >
        {(data) => (
          <>
            <p className="text-sm text-muted-foreground">
              {totalLabel(data.pages.at(-1))}
            </p>
            <ul>
              {data.pages
                .flatMap((page) => page.items)
                .map((contact) => (
                  <li key={contact.id} className="border-b py-3">
                    <button
                      className="underline"
                      type="button"
                      onClick={() => setSelected(contact.id)}
                    >
                      {contact.display_name || contact.external_id}
                    </button>{" "}
                    · {contact.phone_e164 ?? contact.external_id} ·{" "}
                    {contact.last_activity_at ? (
                      <>
                        Última actividad{" "}
                        <TimeAgo date={contact.last_activity_at} />
                      </>
                    ) : (
                      "Sin actividad"
                    )}
                  </li>
                ))}
            </ul>
          </>
        )}
      </QueryState>
      {/* Not `hasNextPage`: it is false while the previous list is on screen. */}
      {list.data?.pages.at(-1)?.next_cursor && (
        <Button
          variant="outline"
          disabled={list.isFetchingNextPage || list.isPlaceholderData}
          onClick={() => void list.fetchNextPage()}
        >
          Cargar más
        </Button>
      )}
      {list.isFetchNextPageError && (
        <p role="alert" className="text-sm text-destructive">
          No se pudieron cargar más contactos.
        </p>
      )}
      <Sheet
        open={selected !== null}
        onOpenChange={(open) => {
          if (!open) setSelected(null);
        }}
      >
        <SheetContent className="overflow-y-auto">
          <SheetHeader>
            <SheetTitle>Conversación</SheetTitle>
            <SheetDescription>Últimos 50 intercambios</SheetDescription>
          </SheetHeader>
          <div className="space-y-4 px-4">
            {detail.isPending ? (
              <p>Cargando conversación…</p>
            ) : detail.isError ? (
              <ErrorState
                message={errorMessage(
                  detail.error,
                  "No se pudo cargar la conversación.",
                )}
                onRetry={() => void detail.refetch()}
              />
            ) : (
              detail.data && (
                <>
                  <div className="flex items-center justify-between gap-2">
                    <h3>
                      {detail.data.contact.display_name ||
                        detail.data.contact.external_id}
                    </h3>
                    <div className="flex gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={exportContact.isPending}
                        onClick={() =>
                          selected && exportContact.mutate(selected)
                        }
                      >
                        Exportar datos
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setForgetOpen(true)}
                      >
                        Olvidar contacto
                      </Button>
                    </div>
                  </div>
                  {detail.data.exchanges.length === 0 ? (
                    <EmptyState message="No hay intercambios." />
                  ) : (
                    detail.data.exchanges.map((exchange) => (
                      <div key={exchange.outbound_id} className="border-b pb-3">
                        <p>Entrada: {exchange.inbound ?? "—"}</p>
                        <p>
                          Salida: {exchange.outbound} ·{" "}
                          {STATUS_LABEL[exchange.status] ?? exchange.status}
                        </p>
                        <TimeAgo date={exchange.outbound_at} />
                      </div>
                    ))
                  )}
                  <h3 className="font-semibold">Estado</h3>
                  <pre className="overflow-auto">
                    {JSON.stringify(detail.data.state, null, 2)}
                  </pre>
                </>
              )
            )}
          </div>
        </SheetContent>
      </Sheet>
      <ConfirmDialog
        open={forgetOpen}
        onOpenChange={setForgetOpen}
        title="Olvidar contacto"
        description="Borra el contacto, sus conversaciones, mensajes y eventos de entrada. No se puede deshacer."
        confirmLabel="Olvidar"
        confirmText="olvidar"
        onConfirm={() => selected && forgetContact.mutate(selected)}
      />
    </div>
  );
}
