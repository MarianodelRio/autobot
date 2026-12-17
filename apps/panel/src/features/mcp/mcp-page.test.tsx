import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { routeTree } from "@/routeTree.gen";

afterEach(() => vi.unstubAllGlobals());

const TOKEN = "abmcp_secreto-de-prueba";
const DAY = 24 * 60 * 60 * 1000;

const activeToken = {
  id: "t1",
  name: "portátil",
  username: "operator",
  created_at: new Date(Date.now() - DAY).toISOString(),
  expires_at: new Date(Date.now() + 7 * DAY).toISOString(),
  revoked_at: null,
  last_used_at: new Date(Date.now() - 60_000).toISOString(),
};

const oldTokens = [
  {
    ...activeToken,
    id: "t2",
    name: "caducado",
    expires_at: new Date(Date.now() - DAY).toISOString(),
    last_used_at: null,
  },
  {
    ...activeToken,
    id: "t3",
    name: "anulado",
    revoked_at: new Date(Date.now() - DAY).toISOString(),
  },
];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage({
  tokens = [activeToken, ...oldTokens] as unknown[],
  listFails = false,
} = {}) {
  const posts: { path: string; body: unknown }[] = [];
  let reauthDone = false;
  const fetcher = vi.fn(async (request: RequestInfo | URL) => {
    const req = request instanceof Request ? request : new Request(request);
    const { pathname } = new URL(req.url);
    if (pathname.endsWith("/me")) return json({ username: "operator" });
    if (req.method === "POST") {
      const text = await req.text();
      posts.push({ path: pathname, body: text ? JSON.parse(text) : null });
      if (pathname.endsWith("/auth/step-up")) {
        reauthDone = true;
        return json({ ok: true });
      }
      if (pathname.endsWith("/revoke"))
        return json({ ...activeToken, revoked_at: new Date().toISOString() });
      if (pathname.endsWith("/mcp-tokens")) {
        if (!reauthDone)
          return json(
            { code: "reauth_required", message: "Confirma tu código." },
            403,
          );
        return json({ ...activeToken, id: "t9", token: TOKEN });
      }
    }
    if (pathname.endsWith("/mcp-tokens"))
      return listFails
        ? json({ code: "boom", message: "Sin base de datos." }, 500)
        : json(tokens);
    return json({});
  });
  vi.stubGlobal("fetch", fetcher);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    context: { queryClient },
    history: createMemoryHistory({ initialEntries: ["/mcp"] }),
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return posts;
}

const row = (name: string) =>
  screen.getByRole("cell", { name }).closest("tr") as HTMLElement;

test("la barra lateral tiene «MCP» y la pantalla lista los tokens", async () => {
  renderPage();

  expect(
    await screen.findByRole("cell", { name: "portátil" }, { timeout: 8000 }),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "MCP" })).toHaveAttribute(
    "data-active",
    "true",
  );
  for (const header of ["Creado", "Caduca", "Último uso", "Estado"])
    expect(
      screen.getByRole("columnheader", { name: header }),
    ).toBeInTheDocument();
  expect(within(row("portátil")).getByText("Vigente")).toBeInTheDocument();
  expect(within(row("caducado")).getByText("Caducado")).toBeInTheDocument();
  expect(within(row("caducado")).getByText("Nunca")).toBeInTheDocument();
  expect(within(row("anulado")).getByText("Revocado")).toBeInTheDocument();
  // Solo se puede revocar lo que todavía sirve.
  expect(screen.getAllByRole("button", { name: "Revocar" })).toHaveLength(1);
}, 10_000);

test("generar pide el TOTP, enseña el token una sola vez con las instrucciones", async () => {
  const user = userEvent.setup();
  const posts = renderPage();

  await user.type(
    await screen.findByLabelText("Nombre", {}, { timeout: 8000 }),
    "portátil nuevo",
  );
  await user.selectOptions(screen.getByLabelText("Caducidad"), "12h");
  await user.click(screen.getByRole("button", { name: "Generar token" }));

  await user.type(await screen.findByLabelText("Código TOTP"), "123456");
  await user.click(screen.getByRole("button", { name: "Confirmar" }));

  const dialog = await screen.findByRole("dialog", { name: "Token generado" });
  expect(within(dialog).getByText(TOKEN)).toBeInTheDocument();
  expect(
    within(dialog).getByRole("button", { name: "Copiar token" }),
  ).toBeInTheDocument();
  expect(posts.filter((post) => post.path.endsWith("/mcp-tokens"))).toEqual([
    {
      path: "/api/panel/mcp-tokens",
      body: { name: "portátil nuevo", ttl: "12h" },
    },
    {
      path: "/api/panel/mcp-tokens",
      body: { name: "portátil nuevo", ttl: "12h" },
    },
  ]);

  const claude = within(dialog).getByText(/^claude mcp add-json/);
  const config = JSON.parse(claude.textContent?.split("'")[1] ?? "");
  expect(config).toMatchObject({
    type: "http",
    url: `${window.location.origin}/api/panel/mcp`,
    alwaysLoad: true,
  });
  expect(config.headersHelper).toContain("mcp-prod.token");
  expect(within(dialog).getByText(/^agy mcp add --header/)).toBeInTheDocument();
  // El token no se repite en los comandos: no acaba en el historial de la terminal.
  expect(dialog.textContent?.split(TOKEN)).toHaveLength(2);

  await user.click(within(dialog).getByRole("button", { name: "Hecho" }));
  expect(screen.queryByText(TOKEN)).not.toBeInTheDocument();
}, 15_000);

test("revocar pide confirmación antes de enviar", async () => {
  const user = userEvent.setup();
  const posts = renderPage();

  await user.click(
    await screen.findByRole("button", { name: "Revocar" }, { timeout: 8000 }),
  );
  const dialog = await screen.findByRole("alertdialog");
  expect(posts).toEqual([]);
  await user.click(within(dialog).getByRole("button", { name: "Revocar" }));

  await waitFor(() =>
    expect(posts.map((post) => post.path)).toEqual([
      "/api/panel/mcp-tokens/t1/revoke",
    ]),
  );
}, 10_000);

test("sin tokens lo dice", async () => {
  renderPage({ tokens: [] });

  expect(
    await screen.findByText("No hay tokens todavía.", {}, { timeout: 8000 }),
  ).toBeInTheDocument();
}, 10_000);

test("si la lista falla enseña el mensaje del servidor", async () => {
  renderPage({ listFails: true });

  expect(
    await screen.findByText("Sin base de datos.", {}, { timeout: 8000 }),
  ).toBeInTheDocument();
}, 10_000);
