import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { type TechnicalFilters, TechnicalTab } from "./technical-tab";

const EMPTY_FILTERS: TechnicalFilters = {
  tenant: "",
  level: "",
  service: "",
  q: "",
  start: "",
  end: "",
};

const SAMPLE_ITEMS = [
  {
    _time: "2026-11-04T22:30:45Z",
    level: "ERROR",
    service: "worker-outbound",
    tenant: "peluqueria-demo",
    _msg: "Fallo al enviar mensaje de prueba",
  },
];

function stubFetch(items: Record<string, unknown>[] = SAMPLE_ITEMS) {
  return vi.fn(async (request: RequestInfo | URL) => {
    const url = new URL(
      request instanceof Request ? request.url : String(request),
    );
    if (url.pathname.endsWith("/tenants")) {
      return new Response(JSON.stringify([]), {
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.pathname.endsWith("/logs")) {
      return new Response(
        JSON.stringify({ items, truncated: false, clipped: false }),
        { headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(JSON.stringify({}), {
      headers: { "Content-Type": "application/json" },
    });
  });
}

beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(900);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function renderTab(
  filters: TechnicalFilters = EMPTY_FILTERS,
  onFilterChange = vi.fn(),
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const result = render(
    <QueryClientProvider client={client}>
      <TechnicalTab filters={filters} onFilterChange={onFilterChange} />
    </QueryClientProvider>,
  );
  return { ...result, client, onFilterChange };
}

test("renders column headers and timestamps with seconds", async () => {
  vi.stubGlobal("fetch", stubFetch());
  renderTab();

  expect(await screen.findByText("04/11/2026 23:30:45")).toBeInTheDocument();
  expect(screen.getByText("Hora")).toBeInTheDocument();
  expect(screen.getByText("Nivel")).toBeInTheDocument();
  expect(screen.getByText("Servicio")).toBeInTheDocument();
  expect(screen.getByText("Cliente")).toBeInTheDocument();
  expect(screen.getByText("Mensaje")).toBeInTheDocument();
  expect(
    screen.getByText("Fallo al enviar mensaje de prueba"),
  ).toBeInTheDocument();
});

test("marks the active quick range button based on start/end filters", async () => {
  vi.stubGlobal("fetch", stubFetch());
  const { rerender, client } = renderTab({
    ...EMPTY_FILTERS,
    start: "2026-11-04T21:30:00.000Z",
    end: "2026-11-04T22:30:00.000Z",
  });

  await screen.findByText("04/11/2026 23:30:45");

  expect(screen.getByRole("button", { name: "1 h" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(screen.getByRole("button", { name: "15 min" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );

  // Custom range (3 hours) does not match any preset
  rerender(
    <QueryClientProvider client={client}>
      <TechnicalTab
        filters={{
          ...EMPTY_FILTERS,
          start: "2026-11-04T19:30:00.000Z",
          end: "2026-11-04T22:30:00.000Z",
        }}
        onFilterChange={vi.fn()}
      />
    </QueryClientProvider>,
  );

  expect(screen.getByRole("button", { name: "1 h" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
});

function ControlledTechnicalTab({
  initialFilters,
  onFilterChange,
}: {
  initialFilters: TechnicalFilters;
  onFilterChange: (next: Partial<TechnicalFilters>) => void;
}) {
  const [filters, setFilters] = useState<TechnicalFilters>(initialFilters);
  return (
    <TechnicalTab
      filters={filters}
      onFilterChange={(next) => {
        onFilterChange(next);
        setFilters((prev) => ({ ...prev, ...next }));
      }}
    />
  );
}

test("clears all filters and cancels pending debounced input", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", stubFetch());
  const onFilterChange = vi.fn();

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ControlledTechnicalTab
        initialFilters={{
          ...EMPTY_FILTERS,
          level: "ERROR",
          service: "web",
          q: "timeout",
        }}
        onFilterChange={onFilterChange}
      />
    </QueryClientProvider>,
  );

  await screen.findByText("04/11/2026 23:30:45");

  const serviceInput = screen.getByLabelText("Servicio");
  await user.type(serviceInput, "-extra");
  await user.click(screen.getByRole("button", { name: "Limpiar filtros" }));

  expect(onFilterChange).toHaveBeenLastCalledWith(EMPTY_FILTERS);
  expect(serviceInput).toHaveValue("");
  expect(screen.getByLabelText("Texto")).toHaveValue("");
  expect(screen.getByLabelText("Nivel")).toHaveValue("");

  // Wait past the 300ms debounce to confirm the old typed text does not come back
  await new Promise((resolve) => setTimeout(resolve, 350));
  expect(serviceInput).toHaveValue("");
  expect(
    screen.getByRole("button", { name: "Limpiar filtros" }),
  ).toBeDisabled();
});

test("synchronizes service and query inputs when URL filters change externally", async () => {
  vi.stubGlobal("fetch", stubFetch());
  const { rerender, client } = renderTab({
    ...EMPTY_FILTERS,
    service: "web",
    q: "inicial",
  });

  await screen.findByText("04/11/2026 23:30:45");
  expect(screen.getByLabelText("Servicio")).toHaveValue("web");
  expect(screen.getByLabelText("Texto")).toHaveValue("inicial");

  rerender(
    <QueryClientProvider client={client}>
      <TechnicalTab
        filters={{
          ...EMPTY_FILTERS,
          service: "worker-inbound",
          q: "nuevo-error",
        }}
        onFilterChange={vi.fn()}
      />
    </QueryClientProvider>,
  );

  await waitFor(() => {
    expect(screen.getByLabelText("Servicio")).toHaveValue("worker-inbound");
    expect(screen.getByLabelText("Texto")).toHaveValue("nuevo-error");
  });
});

test("shows empty state when there are no logs and applies quick range on click", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", stubFetch([]));
  const { onFilterChange } = renderTab();

  expect(
    await screen.findByText("No hay logs en este rango."),
  ).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "15 min" }));
  expect(onFilterChange).toHaveBeenCalledOnce();
  const arg = onFilterChange.mock.calls[0]?.[0] as Partial<TechnicalFilters>;
  expect(arg.start).toBeTruthy();
  expect(arg.end).toBeTruthy();
  const diffMs = Date.parse(arg.end ?? "") - Date.parse(arg.start ?? "");
  expect(Math.abs(diffMs - 15 * 60_000)).toBeLessThan(2_000);
});
