import { useInfiniteQuery } from "@tanstack/react-query";
import { api, unwrap } from "@/api/client";
import { EmptyState } from "@/components/empty-state";
import { QueryState } from "@/components/query-state";
import { TimeAgo } from "@/components/time-ago";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { STATUS_LABEL } from "@/features/activity/components/timeline";
import { NOTICE_STATUS_LABEL } from "@/features/incidents/shared";
import { LIVE_FIRST_PAGE, qk } from "@/lib/queries";

export function NotificationsTab({ slug }: { slug: string }) {
  const q = useInfiniteQuery({
    queryKey: qk.notifications(slug),
    ...LIVE_FIRST_PAGE,
    initialPageParam: "",
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/tenants/{slug}/notifications", {
          params: { path: { slug }, query: { cursor: pageParam } },
        }),
      ),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
  const items = q.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <QueryState
      query={q}
      loading="Cargando avisos…"
      error="No se pudieron cargar los avisos."
      isEmpty={() => items.length === 0}
      empty={<EmptyState message="No hay avisos." />}
    >
      {() => (
        <Card>
          <CardContent className="divide-y p-0">
            {items.map((n, index) => (
              <div
                className="px-6 py-3"
                // biome-ignore lint/suspicious/noArrayIndexKey: two notices can share a timestamp and kind
                key={`${index}-${n.created_at}-${n.kind}`}
              >
                <p>{n.text}</p>
                <p className="text-sm text-muted-foreground">
                  {NOTICE_STATUS_LABEL[n.status] ??
                    STATUS_LABEL[n.status] ??
                    n.status}{" "}
                  · <TimeAgo date={n.created_at} />
                </p>
              </div>
            ))}
          </CardContent>
          {q.hasNextPage && (
            <div className="border-t p-3">
              <Button
                variant="outline"
                disabled={q.isFetchingNextPage}
                onClick={() => void q.fetchNextPage()}
              >
                Cargar más
              </Button>
            </div>
          )}
        </Card>
      )}
    </QueryState>
  );
}
