import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, expect, test, vi } from "vitest";
import { routeTree } from "@/routeTree.gen";

function renderAt(path: string) {
  const queryClient = new QueryClient();
  const router = createRouter({
    routeTree,
    context: { queryClient },
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

// Route chunks load lazily: warm the heavy page so the first render stays inside
// the test's own timeout.
beforeAll(async () => {
  await import("@/features/system/system-page");
}, 60_000);

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "sidebar_state=; path=/; max-age=0";
});

test("redirects to /login?redirect=<path> when there is no session", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(null, { status: 401 })),
  );

  const router = renderAt("/sistema");

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/login");
  });
  expect(router.state.location.search).toEqual({ redirect: "/sistema" });
});

test("renders the section once there is a session", {
  timeout: 10_000,
}, async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: RequestInfo | URL) => {
      const url = String(request instanceof Request ? request.url : request);
      const body = url.includes("/overview")
        ? { status: { level: "ok" }, tenant_rows: [] }
        : url.includes("/system")
          ? {
              machine: {
                cpu_pct: null,
                mem_used_pct: null,
                disk_used_pct: null,
                load1: null,
                uptime_s: null,
              },
              samples: [],
              services: {
                web: true,
                worker: true,
                db: true,
                victorialogs: true,
              },
              database: { ok: true, bytes: 0, tables: [] },
              queues: [],
              backup: { stale: true },
              deploys: [],
              release: "",
              tls: { days_left: null },
              flow: {
                state: "idle",
                reason: null,
                last_inbound_at: null,
                last_outbound_at: null,
                received_1h: 0,
                answered_1h: 0,
                failed_1h: 0,
              },
              integrations: [],
            }
          : { username: "operator" };
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );

  renderAt("/sistema");

  expect(
    await screen.findByRole("heading", { name: "Sistema" }, { timeout: 8000 }),
  ).toBeInTheDocument();
});

test("preserves pathname and search params on 401 redirect to /login", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(null, { status: 401 })),
  );

  const router = renderAt("/logs?tenant=salon-uno&level=error");

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/login");
  });
  expect(router.state.location.search).toEqual({
    redirect: "/logs?tenant=salon-uno&level=error",
  });
});

test("updates document.title, resets main scroll on navigation, and opens command palette", {
  timeout: 10_000,
}, async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: RequestInfo | URL) => {
      const url = String(request instanceof Request ? request.url : request);
      const body = url.includes("/overview")
        ? { status: { level: "ok" }, tenant_rows: [] }
        : url.includes("/packs")
          ? []
          : url.includes("/tenants")
            ? []
            : url.includes("/system/config")
              ? { processes: [], revision: null, updated_at: null }
              : url.includes("/system")
                ? {
                    machine: {
                      cpu_pct: null,
                      mem_used_pct: null,
                      disk_used_pct: null,
                      load1: null,
                      uptime_s: null,
                    },
                    samples: [],
                    services: {
                      web: true,
                      worker: true,
                      db: true,
                      victorialogs: true,
                    },
                    database: { ok: true, bytes: 0, tables: [] },
                    queues: [],
                    backup: { stale: true },
                    deploys: [],
                    release: "",
                    tls: { days_left: null },
                    flow: {
                      state: "idle",
                      reason: null,
                      last_inbound_at: null,
                      last_outbound_at: null,
                      received_1h: 0,
                      answered_1h: 0,
                      failed_1h: 0,
                    },
                    integrations: [],
                    containers: {
                      available: false,
                      generated_at: null,
                      stale: false,
                      maintenance: null,
                      items: [],
                    },
                  }
                : { username: "operator" };
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );

  const router = renderAt("/sistema");

  expect(
    await screen.findByRole("heading", { name: "Sistema" }, { timeout: 8000 }),
  ).toBeInTheDocument();
  expect(document.title).toBe("Sistema · Autobot");

  // Simula scroll en el contenedor principal de AppShell
  const mains = document.querySelectorAll("main");
  const appMain = mains[mains.length - 1] as HTMLElement;
  const scrollToSpy = vi.fn();
  appMain.scrollTo = scrollToSpy;

  // Abre la paleta desde el botón de la topbar y navega a Clientes
  await userEvent.click(
    screen.getByRole("button", { name: /paleta de comandos|buscar/i }),
  );
  const input = await screen.findByPlaceholderText(
    /pantalla, cliente o tabla/i,
  );
  await userEvent.type(input, "Clientes");
  await userEvent.keyboard("{Enter}");

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/clientes");
  });
  await waitFor(() => {
    expect(document.title).toBe("Clientes · Autobot");
  });
  expect(scrollToSpy).toHaveBeenCalledWith(0, 0);
});
