import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { qk } from "@/lib/queries";
import { recordSetupResult } from "@/lib/setup-checks";
import { SecretsForm } from "./secrets-form";

afterEach(() => vi.unstubAllGlobals());

const FIELDS = [
  {
    name: "access_token",
    label: "Token de acceso",
    set: true,
    generatable: false,
    help: "",
  },
];

function renderForm(client: QueryClient) {
  return render(
    <QueryClientProvider client={client}>
      <SecretsForm slug="demo" fields={FIELDS as never} />
    </QueryClientProvider>,
  );
}

test("cancelar el diálogo de credenciales olvida el secreto tecleado", async () => {
  const user = userEvent.setup();
  renderForm(new QueryClient());
  await user.click(
    screen.getByRole("button", { name: "Cambiar credenciales" }),
  );
  await user.type(screen.getByLabelText("Token de acceso"), "EAAB-secreto");
  await user.click(screen.getByRole("button", { name: "Cancelar" }));
  await user.click(
    screen.getByRole("button", { name: "Cambiar credenciales" }),
  );
  expect(screen.getByLabelText("Token de acceso")).toHaveValue("");
});

test("tras cambiar las credenciales, un «Comprobar» anterior se olvida", async () => {
  const user = userEvent.setup();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: RequestInfo | URL) => {
      const url = new URL(
        request instanceof Request ? request.url : String(request),
      );
      const body = url.pathname.endsWith("/system/config")
        ? { revision: 1, processes: [], updated_at: null }
        : { telegram_webhook_registered: null };
      return new Response(JSON.stringify(body), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  const client = new QueryClient();
  recordSetupResult(
    client,
    "demo",
    { key: "credentials", state: "ok" } as never,
    3,
  );
  renderForm(client);
  await user.click(
    screen.getByRole("button", { name: "Cambiar credenciales" }),
  );
  await user.type(screen.getByLabelText("Token de acceso"), "nuevo-token");
  await user.click(screen.getByRole("button", { name: "Guardar secretos" }));
  await waitFor(() =>
    expect(screen.queryByLabelText("Token de acceso")).toBeNull(),
  );
  const stored = client.getQueryData<Record<string, unknown>>(
    qk.setupChecks("demo"),
  );
  expect(stored?.credentials).toBeUndefined();
});
