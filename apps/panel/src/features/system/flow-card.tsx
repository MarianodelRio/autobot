import { ArrowDown, ArrowRight } from "lucide-react";
import type { components } from "@/api/schema";
import { StatusDot } from "@/components/status-dot";
import { TimeAgo } from "@/components/time-ago";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { formatNumber } from "@/lib/format";
import { FLOW_LEVEL, levelOf } from "@/lib/status-levels";
import { cn } from "@/lib/utils";

const FLOW_LABEL: Record<string, string> = {
  ok: "Funcionando",
  idle: "Sin tráfico reciente",
  critical: "Con problemas",
};

export function FlowCard({ flow }: { flow: components["schemas"]["FlowOut"] }) {
  // ISO timestamps sort lexicographically: the latest of the two, if any.
  const lastAt = [flow.last_inbound_at, flow.last_outbound_at]
    .filter((at) => at != null)
    .sort()
    .at(-1);
  const responseRate =
    flow.received_1h > 0
      ? Math.min(100, Math.round((flow.answered_1h / flow.received_1h) * 100))
      : null;
  const hasFailures = flow.failed_1h > 0;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Flujo de mensajes</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div>
          <StatusDot
            level={levelOf(FLOW_LEVEL, flow.state)}
            label={
              flow.state === "critical" && flow.reason
                ? flow.reason
                : FLOW_LABEL[flow.state]
            }
          />
          <p className="mt-1 text-sm text-muted-foreground">
            {lastAt ? (
              <>
                Último mensaje <TimeAgo date={lastAt} />
              </>
            ) : (
              "Sin mensajes todavía"
            )}
          </p>
        </div>
        <section
          aria-label="Esquema de flujo de mensajes en la última hora"
          className="flex flex-col items-stretch gap-3 sm:flex-row sm:items-center"
        >
          <div className="flex flex-1 flex-col justify-center rounded-lg border bg-muted/30 p-3 text-center">
            <p className="font-mono text-2xl tabular-nums">
              {formatNumber(flow.received_1h)}
            </p>
            <p className="text-sm text-muted-foreground">Recibidos</p>
          </div>
          <div
            className="flex items-center justify-center text-muted-foreground"
            aria-hidden="true"
          >
            <ArrowRight className="hidden size-4 sm:block" />
            <ArrowDown className="size-4 sm:hidden" />
          </div>
          <div className="flex flex-1 flex-col gap-2">
            <div className="rounded-lg border bg-muted/30 p-3 text-center">
              <p className="font-mono text-2xl tabular-nums">
                {formatNumber(flow.answered_1h)}
              </p>
              <p className="text-sm text-muted-foreground">
                Respondidos
                {responseRate !== null && ` · ${formatNumber(responseRate)} %`}
              </p>
            </div>
            <div
              data-slot="flow-failures"
              className={cn(
                "rounded-lg border p-3 text-center",
                hasFailures
                  ? "border-status-critical bg-status-critical/10 text-status-critical"
                  : "bg-muted/30",
              )}
            >
              <p className="font-mono text-2xl tabular-nums">
                {formatNumber(flow.failed_1h)}
              </p>
              <p
                className={cn(
                  "text-sm",
                  hasFailures
                    ? "font-medium text-status-critical"
                    : "text-muted-foreground",
                )}
              >
                Fallos
              </p>
            </div>
          </div>
        </section>
        <p className="text-center text-xs text-muted-foreground">última hora</p>
      </CardContent>
    </Card>
  );
}
