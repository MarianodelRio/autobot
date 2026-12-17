import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test } from "vitest";
import { CommandPalette } from "@/components/command-palette";
import { qk, tenantsQueryOptions } from "@/lib/queries";
import { renderWithRouter } from "@/lib/test-router";

function Harness({ initialOpen = false }: { initialOpen?: boolean }) {
  const [open, setOpen] = useState(initialOpen);
  return <CommandPalette open={open} onOpenChange={setOpen} />;
}

async function renderPalette({
  initialOpen = false,
  withOtherDialog = false,
}: {
  initialOpen?: boolean;
  withOtherDialog?: boolean;
} = {}) {
  const client = new QueryClient();
  client.setQueryData(tenantsQueryOptions().queryKey, [
    {
      slug: "salon-norte",
      name: "Peluquería Norte",
      pack: "salon",
      channel: "telegram",
      status: "active",
      health: "ok",
      health_checked_at: null,
      health_reasons: [],
      inbound_month: 12,
      outbound_month: 10,
      cost_eur_month: "0.00",
      last_activity_at: null,
    },
  ]);
  client.setQueryData(qk.dataTables(), [
    { name: "audit_event", row_count: 42, bytes: 1024, columns: [] },
  ]);

  const router = await renderWithRouter(
    <QueryClientProvider client={client}>
      {withOtherDialog && <div role="dialog" aria-label="Otro diálogo" />}
      <Harness initialOpen={initialOpen} />
    </QueryClientProvider>,
    "/",
  );
  return router;
}

test("se abre y se cierra con Ctrl+K / Cmd+K", async () => {
  await renderPalette();

  expect(
    screen.queryByPlaceholderText(/pantalla, cliente o tabla/i),
  ).not.toBeInTheDocument();

  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  expect(
    await screen.findByPlaceholderText(/pantalla, cliente o tabla/i),
  ).toBeInTheDocument();

  fireEvent.keyDown(window, { key: "k", metaKey: true });
  await waitFor(() => {
    expect(
      screen.queryByPlaceholderText(/pantalla, cliente o tabla/i),
    ).not.toBeInTheDocument();
  });
});

test("ignora Cmd+K si ya hay otro diálogo abierto", async () => {
  await renderPalette({ withOtherDialog: true });

  fireEvent.keyDown(window, { key: "k", metaKey: true });
  expect(
    screen.queryByPlaceholderText(/pantalla, cliente o tabla/i),
  ).not.toBeInTheDocument();
});

test("filtra clientes en caché y navega con teclado (flechas + Enter)", async () => {
  const router = await renderPalette({ initialOpen: true });
  const input = await screen.findByPlaceholderText(
    /pantalla, cliente o tabla/i,
  );

  await userEvent.type(input, "peluqueria");
  expect(screen.getByText("Peluquería Norte")).toBeInTheDocument();

  await userEvent.keyboard("{Enter}");
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/clientes/salon-norte");
  });
  await waitFor(() => {
    expect(
      screen.queryByPlaceholderText(/pantalla, cliente o tabla/i),
    ).not.toBeInTheDocument();
  });
});

test("filtra tablas en caché y navega al hacer clic", async () => {
  const router = await renderPalette({ initialOpen: true });
  const input = await screen.findByPlaceholderText(
    /pantalla, cliente o tabla/i,
  );

  await userEvent.type(input, "audit_event");
  const option = screen.getByRole("option", { name: /audit_event/i });
  await userEvent.click(option);

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/datos/audit_event");
  });
});

test("permite moverse con ArrowDown y ArrowUp entre resultados", async () => {
  const router = await renderPalette({ initialOpen: true });
  const input = await screen.findByPlaceholderText(
    /pantalla, cliente o tabla/i,
  );

  await userEvent.type(input, "s");
  await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowUp}{Enter}");

  await waitFor(() => {
    expect(router.state.location.pathname).not.toBe("/");
  });
});

test("muestra mensaje vacío cuando no hay coincidencias", async () => {
  await renderPalette({ initialOpen: true });
  const input = await screen.findByPlaceholderText(
    /pantalla, cliente o tabla/i,
  );

  await userEvent.type(input, "zzz-inexistente");
  expect(screen.getByText(/Sin resultados/i)).toBeInTheDocument();

  // No lanza error al pulsar flechas o Enter sin resultados.
  await userEvent.keyboard("{ArrowDown}{ArrowUp}{Enter}");
  expect(screen.getByText(/Sin resultados/i)).toBeInTheDocument();
});
