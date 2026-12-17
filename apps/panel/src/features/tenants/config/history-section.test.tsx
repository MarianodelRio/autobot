import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { confirmApplied } from "@/lib/config-applied";
import { HistorySection } from "./history-section";

vi.mock("@/lib/config-applied", () => ({ confirmApplied: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(confirmApplied).mockClear();
});

const VERSIONS = [
  {
    version: 2,
    author: "op",
    comment: "Cambio de precio",
    created_at: "2026-11-10T10:00:00Z",
  },
  { version: 1, author: "op", comment: "", created_at: "2026-11-01T10:00:00Z" },
];

function stub(
  rollbackResponse: Record<string, unknown> | [number, Record<string, unknown>],
) {
  const [status, body] = Array.isArray(rollbackResponse)
    ? rollbackResponse
    : [200, rollbackResponse];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (req: Request) => {
      const url = new URL(req.url);
      let value: unknown;
      if (req.method === "POST" && url.pathname.endsWith("/rollback"))
        value = body;
      else if (/\/versions\/\d+$/.test(url.pathname))
        value = {
          version: 1,
          author: "op",
          comment: "",
          created_at: "2026-11-01T10:00:00Z",
          document: { name: "Vieja" },
        };
      else if (url.pathname.endsWith("/versions")) value = VERSIONS;
      else value = {};
      return new Response(JSON.stringify(value), {
        status:
          req.method === "POST" && url.pathname.endsWith("/rollback")
            ? status
            : 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
}

function provider(child: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(<QueryClientProvider client={client}>{child}</QueryClientProvider>);
  return client;
}

test("lists versions, author and comment", async () => {
  stub({ version: 3 });
  const user = userEvent.setup();
  provider(
    <HistorySection
      slug="demo"
      current={{ name: "Actual" }}
      dirty={false}
      onRolledBack={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Historial" }));
  await screen.findByText("Versión 2");
  expect(screen.getByText(/Cambio de precio/)).toBeInTheDocument();
  expect(screen.getByText("Versión 1")).toBeInTheDocument();
  expect(screen.getByText(/sin comentario/)).toBeInTheDocument();
});

test("viewing changes shows a legible diff against the current document", async () => {
  stub({ version: 3 });
  const user = userEvent.setup();
  provider(
    <HistorySection
      slug="demo"
      current={{ name: "Actual" }}
      dirty={false}
      onRolledBack={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Historial" }));
  await user.click(
    (await screen.findAllByRole("button", { name: "Ver cambios" })).at(
      1,
    ) as HTMLElement,
  );
  expect(await screen.findByText("name")).toBeInTheDocument();
  expect(screen.getByText("Vieja")).toBeInTheDocument();
  expect(screen.getByText("Actual")).toBeInTheDocument();
});

test("rolling back asks for confirmation with ConfirmDialog and invalidates the tenant", async () => {
  stub({ version: 3 });
  const confirmSpy = vi.fn();
  vi.stubGlobal("confirm", confirmSpy);
  const user = userEvent.setup();
  provider(
    <HistorySection
      slug="demo"
      current={{ name: "Actual" }}
      dirty={false}
      onRolledBack={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Historial" }));
  await user.click(
    (
      await screen.findAllByRole("button", { name: "Volver a esta versión" })
    ).at(0) as HTMLElement,
  );
  expect(confirmSpy).not.toHaveBeenCalled();
  const dialog = await screen.findByRole("alertdialog");
  expect(
    within(dialog).getByText("¿Volver a la versión 2?"),
  ).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Restaurar" }));
  await vi.waitFor(() =>
    expect(confirmApplied).toHaveBeenCalledWith(expect.anything(), "demo"),
  );
});

test("rolling back with unsaved changes warns inside ConfirmDialog and respects cancel", async () => {
  stub({ version: 3 });
  const user = userEvent.setup();
  provider(
    <HistorySection
      slug="demo"
      current={{ name: "Actual" }}
      dirty
      onRolledBack={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Historial" }));
  await user.click(
    (
      await screen.findAllByRole("button", { name: "Volver a esta versión" })
    ).at(0) as HTMLElement,
  );
  const dialog = await screen.findByRole("alertdialog");
  expect(
    within(dialog).getByText(/Hay cambios sin guardar que se perderán/),
  ).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));
  expect(confirmApplied).not.toHaveBeenCalled();
});
