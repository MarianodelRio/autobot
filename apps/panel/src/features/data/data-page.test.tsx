import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { renderWithRouter } from "@/lib/test-router";
import { DataPage } from "./data-page";

vi.mock("@uiw/react-codemirror", () => ({
  default: ({
    value,
    onChange,
  }: {
    value: string;
    onChange?: (value: string) => void;
  }) => (
    <textarea
      aria-label="sql"
      value={value}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}));

const tenantTable = {
  name: "tenant",
  group: "Negocios y config",
  description: "Identidad y estado de los negocios.",
  written_by: "Configuración del panel",
  retention: "Hasta la purga del negocio",
  rls: false,
  row_count: 1,
  approx: false,
  bytes: 8192,
  columns: [
    {
      name: "id",
      type: "uuid",
      nullable: false,
      primary_key: true,
      description: "",
      hidden: false,
    },
  ],
  rows_by_tenant: [],
  incoming: [],
  outgoing: [],
};

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: RequestInfo | URL) => {
      const url = new URL(
        request instanceof Request ? request.url : String(request),
      );
      if (url.pathname.endsWith("/data/tables")) {
        return new Response(JSON.stringify([tenantTable]), {
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname.endsWith("/tenants")) {
        return new Response(JSON.stringify([]), {
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({}), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderDataPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return renderWithRouter(
    <QueryClientProvider client={client}>
      <DataPage />
    </QueryClientProvider>,
  );
}

test("asks for confirmation before overwriting modified SQL with Insertar SELECT", async () => {
  const user = userEvent.setup();
  renderDataPage();

  const editor = await screen.findByLabelText("sql");
  await user.clear(editor);
  await user.type(editor, "SELECT count(*) FROM tenant");

  await user.click(await screen.findByText("tenant"));
  await screen.findByRole("heading", { name: "tenant" });
  await user.click(screen.getByRole("button", { name: "Insertar SELECT" }));

  expect(
    await screen.findByRole("heading", {
      name: "¿Sustituir la consulta actual?",
    }),
  ).toBeInTheDocument();

  // Cancel keeps the modified query intact
  await user.click(screen.getByRole("button", { name: "Cancelar" }));
  expect(screen.getByLabelText("sql")).toHaveValue(
    "SELECT count(*) FROM tenant",
  );

  // Confirm replaces the query
  await user.click(screen.getByText("tenant"));
  await screen.findByRole("heading", { name: "tenant" });
  await user.click(screen.getByRole("button", { name: "Insertar SELECT" }));
  await screen.findByRole("heading", {
    name: "¿Sustituir la consulta actual?",
  });
  await user.click(screen.getByRole("button", { name: "Sustituir" }));

  expect(screen.getByLabelText("sql")).toHaveValue(
    'SELECT * FROM "tenant" LIMIT 100',
  );
});

test("overwrites default SELECT 1 directly without confirmation", async () => {
  const user = userEvent.setup();
  renderDataPage();

  expect(await screen.findByLabelText("sql")).toHaveValue("SELECT 1");

  await user.click(await screen.findByText("tenant"));
  await screen.findByRole("heading", { name: "tenant" });
  await user.click(screen.getByRole("button", { name: "Insertar SELECT" }));

  expect(
    screen.queryByRole("heading", { name: "¿Sustituir la consulta actual?" }),
  ).not.toBeInTheDocument();
  expect(screen.getByLabelText("sql")).toHaveValue(
    'SELECT * FROM "tenant" LIMIT 100',
  );
});
