import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { renderWithRouter } from "@/lib/test-router";
import { TableDetailPage } from "./table-detail-page";

afterEach(() => vi.unstubAllGlobals());

function detail(rows: unknown[][], row_count: number) {
  return {
    name: "audit_event",
    group: "g",
    description: "d",
    written_by: "x",
    retention: "y",
    rls: false,
    row_count,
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
    rows,
  };
}

async function show(body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(JSON.stringify(body), {
          headers: { "Content-Type": "application/json" },
        }),
    ),
  );
  await renderWithRouter(
    <QueryClientProvider client={new QueryClient()}>
      <TableDetailPage table="audit_event" />
    </QueryClientProvider>,
  );
  await screen.findByText("Últimas 20 filas");
}

test("a protected table says why it shows no rows", async () => {
  await show(detail([], 7));
  expect(screen.getByText(/no se previsualizan sus filas/)).toBeInTheDocument();
});

test("an empty table says it has no rows", async () => {
  await show(detail([], 0));
  expect(screen.getByText("La tabla no tiene filas.")).toBeInTheDocument();
});

test("a table with rows shows no explanation", async () => {
  await show(detail([["a1"]], 1));
  expect(screen.queryByText(/no se previsualizan/)).toBeNull();
  expect(screen.queryByText("La tabla no tiene filas.")).toBeNull();
});
