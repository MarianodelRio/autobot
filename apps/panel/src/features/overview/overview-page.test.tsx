import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, test, vi } from "vitest";
import type { components } from "@/api/schema";
import { renderWithRouter } from "@/lib/test-router";
import { OverviewContent, OverviewPage } from "./overview-page";

vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => (
    <div data-testid="recharts-responsive">{children}</div>
  ),
  BarChart: ({ children }: { children: ReactNode }) => (
    <div data-testid="recharts-bar-chart">{children}</div>
  ),
  CartesianGrid: ({ stroke }: { stroke?: string }) => (
    <div data-testid="recharts-grid" data-stroke={stroke} />
  ),
  XAxis: () => <div data-testid="recharts-xaxis" />,
  YAxis: () => <div data-testid="recharts-yaxis" />,
  Tooltip: ({ contentStyle }: { contentStyle?: Record<string, string> }) => (
    <div
      data-testid="recharts-tooltip"
      data-bg={contentStyle?.backgroundColor}
      data-border={contentStyle?.borderColor}
      data-color={contentStyle?.color}
    />
  ),
  Legend: () => <div data-testid="recharts-legend" />,
  Bar: ({ dataKey }: { dataKey?: string }) => (
    <div data-testid="recharts-bar" data-key={dataKey} />
  ),
}));

type Overview = components["schemas"]["Overview"];
const data: Overview = {
  generated_at: "2026-11-04T10:00:00Z",
  status: { level: "ok", problems: [] },
  tenants: { active: 1, onboarding: 0, paused: 0, demos: 2, total: 3 },
  month: {
    start: "2026-11-01T00:00:00Z",
    inbound: 1240,
    outbound: 1310,
    users: 87,
    billable: 310,
    cost_eur: "12.40",
    by_day: [],
    metrics: [],
  },
  tenant_rows: [],
  incidents_open: 0,
  recent_alerts: [],
  system: {
    cpu_pct: null,
    mem_used_pct: null,
    disk_used_pct: null,
    last_backup_at: null,
    backup_ok: null,
    tls_days_left: null,
    release: "",
    deployed_at: null,
  },
};

test.each([
  ["ok", "Todo bien"],
  ["warning", "Atención"],
  ["critical", "Estado crítico"],
] as const)("shows %s status and linked problems", async (level, title) => {
  await renderWithRouter(
    <OverviewContent
      data={{
        ...data,
        status: {
          level,
          problems: [
            {
              text: "Canal sin secretos",
              tenant: "demo",
              link: "/clientes/demo",
            },
          ],
        },
      }}
    />,
  );
  expect(screen.getByText(title)).toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "Canal sin secretos" }),
  ).toHaveAttribute("href", "/clientes/demo");
});

test("formats KPIs and shows empty states", async () => {
  await renderWithRouter(<OverviewContent data={data} />);
  expect(screen.getByText("1.240 entrada")).toBeInTheDocument();
  expect(screen.getByText("1.310 salida")).toBeInTheDocument();
  expect(screen.getByText("87")).toBeInTheDocument();
  expect(screen.getByText(/12,40/)).toBeInTheDocument();
  expect(screen.getByText("No hay clientes.")).toBeInTheDocument();
  expect(screen.getByText("Sin mensajes este mes.")).toBeInTheDocument();
  expect(screen.getByText("Sin métricas este mes.")).toBeInTheDocument();
  expect(screen.getByText("No hay incidencias.")).toBeInTheDocument();
});

afterEach(() => vi.unstubAllGlobals());
test("shows an error and allows retry", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(null, { status: 503 })),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  await renderWithRouter(
    <QueryClientProvider client={client}>
      <OverviewPage />
    </QueryClientProvider>,
  );
  expect(
    await screen.findByText("No se pudo cargar el resumen."),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "Reintentar" }),
  ).toBeInTheDocument();
});

test("does not poll overview in background", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(null, { status: 503 })),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  await renderWithRouter(
    <QueryClientProvider client={client}>
      <OverviewPage />
    </QueryClientProvider>,
  );
  const query = client.getQueryCache().find({ queryKey: ["overview"] });
  expect(
    (query?.options as { refetchIntervalInBackground?: boolean } | undefined)
      ?.refetchIntervalInBackground,
  ).toBe(false);
});

test("links recent alerts to /incidencias, puts Sistema and Incidencias above Clientes, and limits preview to 8 rows", async () => {
  const tenantRows: components["schemas"]["TenantRow"][] = Array.from(
    { length: 10 },
    (_, idx) => ({
      slug: `cliente-${idx + 1}`,
      name: `Cliente ${idx + 1}`,
      pack: "salon",
      channel: "telegram",
      status: "active",
      is_demo: false,
      health: "ok",
      health_checked_at: null,
      health_reasons: [],
      inbound_month: idx + 1,
      outbound_month: idx + 1,
      cost_eur_month: "0.00",
      last_activity_at: null,
    }),
  );
  await renderWithRouter(
    <OverviewContent
      data={{
        ...data,
        month: {
          ...data.month,
          by_day: [{ date: "2026-11-04", inbound: 10, outbound: 8 }],
        },
        tenant_rows: tenantRows,
        recent_alerts: [
          {
            id: "al-1",
            kind: "disk",
            severity: "critical",
            title: "Disco casi lleno",
            text: "Disco al 91 %",
            tenant: null,
            resolved: false,
            occurred_at: "2026-11-04T09:00:00Z",
          },
          {
            id: "al-2",
            kind: "outbound_ambiguous",
            severity: "warning",
            title: "Envío ambiguo",
            text: "1 envío sin confirmar",
            tenant: "cliente-1",
            resolved: false,
            occurred_at: "2026-11-04T09:30:00Z",
          },
        ],
      }}
    />,
  );

  // Themed tooltip on BarChart
  const tooltip = screen.getByTestId("recharts-tooltip");
  expect(tooltip).toHaveAttribute("data-bg", "var(--card)");
  expect(tooltip).toHaveAttribute("data-border", "var(--border)");
  expect(tooltip).toHaveAttribute("data-color", "var(--foreground)");

  // Recent alerts link to /incidencias (header + items)
  expect(screen.getByRole("link", { name: "Ver todas" })).toHaveAttribute(
    "href",
    "/incidencias",
  );
  expect(
    screen.getByRole("link", { name: "Disco casi lleno" }),
  ).toHaveAttribute("href", "/incidencias");
  expect(screen.getByRole("link", { name: "Envío ambiguo" })).toHaveAttribute(
    "href",
    "/incidencias?tenant=cliente-1",
  );

  // Sistema and Últimas incidencias appear before Clientes in the DOM
  const sistemaHeading = screen.getByText("Sistema");
  const incidenciasHeading = screen.getByText("Últimas incidencias");
  const clientesHeading = screen.getAllByText("Clientes").at(-1);
  expect(clientesHeading).toBeDefined();
  expect(
    sistemaHeading.compareDocumentPosition(clientesHeading as Node) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    incidenciasHeading.compareDocumentPosition(clientesHeading as Node) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();

  // Tenant preview limited to 8 rows with link to /clientes
  expect(screen.getByText("Cliente 8")).toBeInTheDocument();
  expect(screen.queryByText("Cliente 9")).not.toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "Ver todos en Clientes" }),
  ).toHaveAttribute("href", "/clientes");
});
