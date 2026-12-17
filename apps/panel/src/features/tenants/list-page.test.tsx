import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithRouter } from "@/lib/test-router";
import { routeTree } from "@/routeTree.gen";
import { TenantListPage } from "./list-page";

afterEach(() => vi.unstubAllGlobals());

const baseRow = {
  channel: "demo",
  health: "ok",
  inbound_month: 0,
  outbound_month: 0,
  cost_eur_month: "0",
  last_activity_at: null,
};

function stubTenants(rows: unknown[]) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.includes("/me")) {
        return new Response(
          JSON.stringify({
            username: "op",
            totp_verified: true,
            panel_role: "admin",
          }),
          { headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/overview")) {
        return new Response(
          JSON.stringify({
            incidents_open: 0,
            tenants: [],
            activity_7d: [],
            recent_incidents: [],
          }),
          { headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify(rows), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
}

test("filters clients by search, pack and status, shows counter and clears filters", async () => {
  stubTenants([
    {
      ...baseRow,
      slug: "ana",
      name: "Ana",
      pack: "salon",
      status: "active",
    },
    {
      ...baseRow,
      slug: "bus",
      name: "Autobús",
      pack: "bus",
      status: "paused",
    },
  ]);
  const router = await renderWithRouter(
    <QueryClientProvider client={new QueryClient()}>
      <TenantListPage />
    </QueryClientProvider>,
    "/clientes",
  );
  const user = userEvent.setup();
  await screen.findByRole("link", { name: "Ana" });
  expect(screen.getByText("2 de 2 clientes")).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Limpiar filtros" }),
  ).not.toBeInTheDocument();
  expect(screen.getAllByText("Activo").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Pausado").length).toBeGreaterThan(0);

  await user.selectOptions(screen.getByLabelText("Pack"), "bus");
  expect(screen.getByText("1 de 2 clientes")).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Ana" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Autobús" })).toHaveAttribute(
    "href",
    "/clientes/bus",
  );

  await user.selectOptions(screen.getByLabelText("Estado"), "active");
  expect(screen.getByText("0 de 2 clientes")).toBeInTheDocument();
  expect(screen.getByText("No hay clientes que mostrar.")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Limpiar filtros" }));
  expect(screen.getByText("2 de 2 clientes")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Ana" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Autobús" })).toBeInTheDocument();

  await user.type(screen.getByLabelText("Buscar clientes"), "ana");
  expect(screen.getByText("1 de 2 clientes")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Ana" })).toBeInTheDocument();
  // Opening a client stays inside the SPA (a router link, not a full page load).
  await user.click(screen.getByRole("link", { name: "Ana" }));
  expect(router.history.location.pathname).toBe("/clientes/ana");
});

test("sorts clients by columns and persists filters and sort in URL search params", async () => {
  stubTenants([
    {
      ...baseRow,
      slug: "beta",
      name: "Beta",
      pack: "salon",
      status: "active",
      health: "ok",
      inbound_month: 5,
      outbound_month: 5,
      cost_eur_month: "2.00",
      last_activity_at: "2026-11-01T10:00:00Z",
    },
    {
      ...baseRow,
      slug: "alfa",
      name: "Alfa",
      pack: "salon",
      status: "active",
      health: "critical",
      inbound_month: 50,
      outbound_month: 50,
      cost_eur_month: "15.50",
      last_activity_at: null,
    },
    {
      ...baseRow,
      slug: "gamma",
      name: "Gamma",
      pack: "bus",
      status: "paused",
      health: "warning",
      inbound_month: 20,
      outbound_month: 10,
      cost_eur_month: "8.00",
      last_activity_at: "2026-11-05T10:00:00Z",
    },
  ]);

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    context: { queryClient: client },
    history: createMemoryHistory({
      initialEntries: ["/clientes?pack=salon&sort=cost&dir=desc"],
    }),
  });
  await router.load();
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  const user = userEvent.setup();
  await screen.findByRole("link", { name: "Alfa" });
  expect(screen.getByText("2 de 3 clientes")).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Gamma" })).not.toBeInTheDocument();

  const rowLinks = () =>
    screen
      .getAllByRole("row")
      .slice(1)
      .map((tr) => tr.querySelector("a")?.textContent);

  // Initial URL sort=cost&dir=desc -> Alfa (15.50), Beta (2.00)
  expect(rowLinks()).toEqual(["Alfa", "Beta"]);

  // Clear filters removes pack from URL
  await user.click(screen.getByRole("button", { name: "Limpiar filtros" }));
  expect(screen.getByText("3 de 3 clientes")).toBeInTheDocument();
  expect(router.state.location.search).not.toHaveProperty("pack");

  // Sort by last_activity asc -> nulls always at the bottom
  await user.click(screen.getByRole("button", { name: "Última actividad" }));
  expect(rowLinks()).toEqual(["Beta", "Gamma", "Alfa"]);
  expect(router.state.location.search).toMatchObject({
    sort: "last_activity",
    dir: "asc",
  });

  // Toggle last_activity desc -> newest first, nulls still at the bottom
  await user.click(screen.getByRole("button", { name: "Última actividad" }));
  expect(rowLinks()).toEqual(["Gamma", "Beta", "Alfa"]);
  expect(router.state.location.search).toMatchObject({
    sort: "last_activity",
    dir: "desc",
  });

  // Sort by health -> critical, warning, ok
  await user.click(screen.getByRole("button", { name: "Salud" }));
  expect(rowLinks()).toEqual(["Alfa", "Gamma", "Beta"]);

  // Typing in search box filters immediately and syncs q to URL without dropping chars
  await user.type(screen.getByLabelText("Buscar clientes"), "gamma");
  expect(rowLinks()).toEqual(["Gamma"]);
  await vi.waitFor(() =>
    expect(router.state.location.search).toMatchObject({ q: "gamma" }),
  );
});
