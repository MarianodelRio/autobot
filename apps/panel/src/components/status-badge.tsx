import { cn } from "@/lib/utils";

export type Status =
  | "ok"
  | "notice"
  | "warning"
  | "critical"
  | "unknown"
  | "info"
  | "active"
  | "paused"
  | "onboarding"
  | "offboarded";

const STATUS: Record<Status, { label: string; color: string; tint: string }> = {
  ok: {
    label: "Ok",
    color: "bg-status-ok",
    tint: "bg-status-ok/10 border-status-ok/30",
  },
  notice: {
    label: "Aviso",
    color: "bg-status-notice",
    tint: "bg-status-notice/10 border-status-notice/30",
  },
  warning: {
    label: "Alerta",
    color: "bg-status-warning",
    tint: "bg-status-warning/10 border-status-warning/30",
  },
  critical: {
    label: "Crítico",
    color: "bg-status-critical",
    tint: "bg-status-critical/10 border-status-critical/30",
  },
  unknown: {
    label: "Desconocido",
    color: "bg-status-unknown",
    tint: "bg-status-unknown/10 border-status-unknown/30",
  },
  info: {
    label: "Informativa",
    color: "bg-status-notice",
    tint: "bg-status-notice/10 border-status-notice/30",
  },
  active: {
    label: "Activo",
    color: "bg-status-ok",
    tint: "bg-status-ok/10 border-status-ok/30",
  },
  paused: {
    label: "Pausado",
    color: "bg-status-unknown",
    tint: "bg-status-unknown/10 border-status-unknown/30",
  },
  onboarding: {
    label: "En alta",
    color: "bg-status-notice",
    tint: "bg-status-notice/10 border-status-notice/30",
  },
  offboarded: {
    label: "De baja",
    color: "bg-status-unknown",
    tint: "bg-status-unknown/10 border-status-unknown/30",
  },
};

export function StatusBadge({
  status,
  className,
}: {
  // A value outside `Status` (a new severity the API sends) reads «Desconocido».
  status: Status | (string & {});
  className?: string;
}) {
  const { label, color, tint } = STATUS[status as Status] ?? STATUS.unknown;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium text-foreground",
        tint,
        className,
      )}
    >
      <span className={cn("size-1.5 rounded-full", color)} aria-hidden="true" />
      {label}
    </span>
  );
}
