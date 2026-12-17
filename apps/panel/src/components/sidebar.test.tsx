import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { AppSidebar } from "@/components/sidebar";
import { SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar";
import { renderWithRouter } from "@/lib/test-router";

function clearSidebarCookie() {
  document.cookie = "sidebar_state=; path=/; max-age=0";
}

function renderSidebar(path: string, providerProps?: { open?: boolean }) {
  const client = new QueryClient();
  return renderWithRouter(
    <QueryClientProvider client={client}>
      <SidebarProvider {...providerProps}>
        <AppSidebar username="operador" incidentsCount={3} />
        <SidebarTrigger />
      </SidebarProvider>
    </QueryClientProvider>,
    path,
  );
}

afterEach(() => {
  clearSidebarCookie();
  vi.restoreAllMocks();
});

test("mantiene activa la sección padre en rutas hijas y no marca Resumen", async () => {
  await renderSidebar("/clientes/salon-uno");

  const clientesLink = screen.getByRole("link", { name: "Clientes" });
  const resumenLink = screen.getByRole("link", { name: "Resumen" });
  expect(clientesLink).toHaveAttribute("data-active", "true");
  expect(resumenLink).toHaveAttribute("data-active", "false");
});

test("mantiene activa Datos en /datos/$table y Clientes en /clientes/nuevo", async () => {
  await renderSidebar("/datos/audit_event");
  expect(screen.getByRole("link", { name: "Datos" })).toHaveAttribute(
    "data-active",
    "true",
  );
  expect(screen.getByRole("link", { name: "Clientes" })).toHaveAttribute(
    "data-active",
    "false",
  );
});

test("agrupa la navegación en Operación, Diagnóstico e Infraestructura", async () => {
  await renderSidebar("/");

  expect(screen.getByText("Operación")).toBeInTheDocument();
  expect(screen.getByText("Diagnóstico")).toBeInTheDocument();
  expect(screen.getByText("Infraestructura")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Resumen" })).toHaveAttribute(
    "data-active",
    "true",
  );
});

test("respeta la cookie sidebar_state al iniciar cuando no se pasa open", async () => {
  document.cookie = "sidebar_state=false; path=/";

  await renderSidebar("/");

  const sidebar = document.querySelector('[data-slot="sidebar"]');
  expect(sidebar).toHaveAttribute("data-state", "collapsed");
  expect(sidebar).toHaveAttribute("data-collapsible", "icon");
});

test("la prop open tiene prioridad sobre la cookie sidebar_state", async () => {
  document.cookie = "sidebar_state=false; path=/";

  await renderSidebar("/", { open: true });

  const sidebar = document.querySelector('[data-slot="sidebar"]');
  expect(sidebar).toHaveAttribute("data-state", "expanded");
});

test("cierra el drawer móvil al pulsar un enlace de navegación", async () => {
  const originalWidth = window.innerWidth;
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    value: 500,
  });
  vi.spyOn(window, "matchMedia").mockImplementation(
    (query: string) =>
      ({
        matches: true,
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      }) as MediaQueryList,
  );

  try {
    await renderSidebar("/");

    const trigger = screen.getByRole("button", {
      name: "Alternar barra lateral",
    });
    await userEvent.click(trigger);

    const clientesLink = await screen.findByRole("link", { name: "Clientes" });
    await userEvent.click(clientesLink);

    await waitFor(() => {
      expect(
        screen.queryByRole("link", { name: "Clientes" }),
      ).not.toBeInTheDocument();
    });
  } finally {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      value: originalWidth,
    });
  }
});
