import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  displayCell,
  QueryConsole,
  SQL_HISTORY_KEY,
  SQL_SNIPPETS,
} from "./query-console";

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

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => vi.unstubAllGlobals());

function stubFetch(
  queryResponse: unknown = {
    columns: [],
    rows: [],
    truncated: false,
    duration_ms: 1,
  },
) {
  return vi.fn(async (request: RequestInfo | URL) => {
    const req = request instanceof Request ? request : new Request(request);
    const url = new URL(req.url);
    if (url.pathname.endsWith("/tenants"))
      return new Response(JSON.stringify([]), {
        headers: { "Content-Type": "application/json" },
      });
    if (url.pathname.endsWith("/data/tables"))
      return new Response(JSON.stringify([]), {
        headers: { "Content-Type": "application/json" },
      });
    if (url.pathname.endsWith("/data/query"))
      return new Response(JSON.stringify(queryResponse), {
        headers: { "Content-Type": "application/json" },
      });
    return new Response(JSON.stringify({}), {
      headers: { "Content-Type": "application/json" },
    });
  });
}

function renderConsole(sql = "SELECT 1") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <QueryConsole sql={sql} onSqlChange={vi.fn()} />
    </QueryClientProvider>,
  );
}

test("warns when the result was truncated", async () => {
  const user = userEvent.setup();
  vi.stubGlobal(
    "fetch",
    stubFetch({
      columns: [{ name: "id", type: "int4" }],
      rows: [[1]],
      truncated: true,
      duration_ms: 5,
    }),
  );
  renderConsole();

  await user.click(await screen.findByRole("button", { name: /Ejecutar/ }));

  expect(
    await screen.findByText("Resultado truncado: afina la consulta."),
  ).toBeInTheDocument();
});

test("shows the PostgreSQL error in red when the query fails", async () => {
  const user = userEvent.setup();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: RequestInfo | URL) => {
      const url = new URL(
        request instanceof Request ? request.url : String(request),
      );
      if (url.pathname.endsWith("/data/query"))
        return new Response(
          JSON.stringify({
            code: "bad_request",
            message: 'column "x" does not exist',
          }),
          { status: 400, headers: { "Content-Type": "application/json" } },
        );
      return stubFetch()(request);
    }),
  );
  renderConsole();

  await user.click(await screen.findByRole("button", { name: /Ejecutar/ }));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent('column "x" does not exist');
  expect(alert.className).toContain("text-destructive");
});

test("remembers the last query for next time", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", stubFetch());
  renderConsole("SELECT * FROM tenant");

  await user.click(screen.getByRole("button", { name: /Ejecutar/ }));

  await screen.findByText("0 filas");
  expect(
    JSON.parse(localStorage.getItem("autobot.panel.data.lastQuery") ?? "{}")
      .sql,
  ).toBe("SELECT * FROM tenant");
});

test("displayCell shows objects as JSON, never [object Object]", () => {
  expect(displayCell({ a: [1, 2] })).toBe('{"a":[1,2]}');
  expect(displayCell(null)).toBe("—");
  expect(displayCell(5)).toBe("5");
});

function ControlledConsole({
  initialSql = "SELECT 1",
}: {
  initialSql?: string;
}) {
  const [sql, setSql] = useState(initialSql);
  return <QueryConsole sql={sql} onSqlChange={setSql} />;
}

function renderControlledConsole(initialSql = "SELECT 1") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ControlledConsole initialSql={initialSql} />
    </QueryClientProvider>,
  );
}

test("persists executed queries in history (max 15, deduplicated) and loads selected entry", async () => {
  const user = userEvent.setup();
  const initialHistory = Array.from(
    { length: 15 },
    (_, i) => `SELECT ${i + 1}`,
  );
  localStorage.setItem(SQL_HISTORY_KEY, JSON.stringify(initialHistory));
  vi.stubGlobal("fetch", stubFetch());
  renderControlledConsole("SELECT 16");

  await user.click(screen.getByRole("button", { name: /Ejecutar/ }));
  await screen.findByText("0 filas");

  const stored = JSON.parse(localStorage.getItem(SQL_HISTORY_KEY) ?? "[]");
  expect(stored).toHaveLength(15);
  expect(stored[0]).toBe("SELECT 16");
  expect(stored).not.toContain("SELECT 15");

  const historySelect = screen.getByLabelText("Historial de consultas");
  await user.selectOptions(historySelect, "SELECT 2");
  expect(screen.getByLabelText("sql")).toHaveValue("SELECT 2");

  // Re-running an existing query moves it to the top without duplicating
  await user.click(screen.getByRole("button", { name: /Ejecutar/ }));
  await screen.findByText("0 filas");
  const deduped = JSON.parse(localStorage.getItem(SQL_HISTORY_KEY) ?? "[]");
  expect(deduped).toHaveLength(15);
  expect(deduped[0]).toBe("SELECT 2");
  expect(deduped.filter((item: string) => item === "SELECT 2")).toHaveLength(1);
});

test("tolerates corrupt localStorage history without crashing", () => {
  localStorage.setItem(SQL_HISTORY_KEY, "{no-json");
  vi.stubGlobal("fetch", stubFetch());
  renderControlledConsole("SELECT 1");

  expect(screen.getByLabelText("Historial de consultas")).toBeDisabled();
});

test("loads a read-only snippet into the editor without executing it", async () => {
  const user = userEvent.setup();
  const fetchMock = stubFetch();
  vi.stubGlobal("fetch", fetchMock);
  renderControlledConsole("SELECT 1");

  const firstSnippet = SQL_SNIPPETS[0];
  expect(firstSnippet).toBeDefined();
  if (!firstSnippet) return;

  const snippetSelect = screen.getByLabelText("Consultas de ejemplo");
  await user.selectOptions(snippetSelect, firstSnippet.sql);

  expect(screen.getByLabelText("sql")).toHaveValue(firstSnippet.sql);
  const queryCalls = fetchMock.mock.calls.filter((call) => {
    const req = call[0] instanceof Request ? call[0].url : String(call[0]);
    return req.endsWith("/data/query");
  });
  expect(queryCalls).toHaveLength(0);
});

test("keeps result table header sticky and opens cell viewer for JSON and long text", async () => {
  const user = userEvent.setup();
  const longText = "a".repeat(140);
  vi.stubGlobal(
    "fetch",
    stubFetch({
      columns: [
        { name: "meta", type: "jsonb" },
        { name: "json_texto", type: "text" },
        { name: "detalle", type: "text" },
        { name: "corto", type: "text" },
      ],
      rows: [[{ ok: true, nested: [1, 2] }, '{"k":"v"}', longText, "hola"]],
      truncated: false,
      duration_ms: 4,
    }),
  );
  renderControlledConsole(
    "SELECT meta, json_texto, detalle, corto FROM ejemplo",
  );

  await user.click(screen.getByRole("button", { name: /Ejecutar/ }));
  await screen.findByText("1 filas");

  const thead = document.querySelector("table thead");
  expect(thead?.className).toContain("sticky");
  expect(thead?.className).toContain("top-0");

  // Short text is not a viewer button
  expect(screen.getByText("hola").closest("button")).toBeNull();

  // JSON object cell opens dialog with pretty-printed JSON and CopyButton
  await user.click(
    screen.getByRole("button", { name: /Ver contenido completo de meta/i }),
  );
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText("meta")).toBeInTheDocument();
  expect(
    within(dialog).getByRole("button", { name: "Copiar valor" }),
  ).toBeInTheDocument();
  expect(dialog.querySelector("pre")?.textContent).toBe(
    JSON.stringify({ ok: true, nested: [1, 2] }, null, 2),
  );

  await user.keyboard("{Escape}");

  // JSON string cell also pretty-prints in the viewer
  await user.click(
    screen.getByRole("button", {
      name: /Ver contenido completo de json_texto/i,
    }),
  );
  const jsonStrDialog = await screen.findByRole("dialog");
  expect(jsonStrDialog.querySelector("pre")?.textContent).toBe(
    JSON.stringify({ k: "v" }, null, 2),
  );

  await user.keyboard("{Escape}");

  // Long text cell (> 120 chars) opens dialog with full text
  await user.click(
    screen.getByRole("button", { name: /Ver contenido completo de detalle/i }),
  );
  const longDialog = await screen.findByRole("dialog");
  expect(within(longDialog).getByText("detalle")).toBeInTheDocument();
  expect(longDialog.querySelector("pre")?.textContent).toBe(longText);
});
