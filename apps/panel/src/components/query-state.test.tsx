import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { EmptyState } from "./empty-state";
import { QueryState } from "./query-state";

function makeQuery<T>(overrides: {
  data?: T;
  error?: unknown;
  isPending?: boolean;
  isError?: boolean;
  refetch?: () => Promise<unknown>;
}) {
  return {
    data: overrides.data,
    error: overrides.error ?? null,
    isPending: overrides.isPending ?? false,
    isError: overrides.isError ?? false,
    refetch: overrides.refetch ?? vi.fn().mockResolvedValue(undefined),
  };
}

describe("QueryState", () => {
  it("muestra el texto de carga mientras está pendiente", () => {
    render(
      <QueryState
        query={makeQuery({ isPending: true })}
        loading="Cargando clientes…"
        error="Error"
      >
        {() => <div>contenido</div>}
      </QueryState>,
    );
    expect(screen.getByText("Cargando clientes…")).toBeInTheDocument();
  });

  it("usa loadingFallback cuando se proporciona mientras está pendiente", () => {
    render(
      <QueryState
        query={makeQuery({ isPending: true })}
        loading="Cargando clientes…"
        loadingFallback={<div data-testid="esqueleto">Esqueleto</div>}
        error="Error"
      >
        {() => <div>contenido</div>}
      </QueryState>,
    );
    expect(screen.getByTestId("esqueleto")).toBeInTheDocument();
    expect(screen.queryByText("Cargando clientes…")).not.toBeInTheDocument();
  });

  it("muestra ErrorState con reintento cuando falla sin datos", async () => {
    const refetch = vi.fn().mockResolvedValue(undefined);
    render(
      <QueryState
        query={makeQuery({ isError: true, error: new Error("boom"), refetch })}
        loading="Cargando…"
        error="No se pudieron cargar los datos."
      >
        {() => <div>contenido</div>}
      </QueryState>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "No se pudieron cargar los datos.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("muestra el mensaje del servidor cuando el error tiene status y message", () => {
    render(
      <QueryState
        query={makeQuery({
          isError: true,
          error: { status: 500, message: "Fallo interno" },
        })}
        loading="Cargando…"
        error="Error genérico"
      >
        {() => <div>contenido</div>}
      </QueryState>,
    );
    expect(screen.getByText("Fallo interno")).toBeInTheDocument();
  });

  it("muestra RefreshWarning con role=status sobre los datos cuando falla el refresco", async () => {
    const refetch = vi.fn().mockResolvedValue(undefined);
    render(
      <QueryState
        query={makeQuery({ data: ["uno"], isError: true, refetch })}
        loading="Cargando…"
        error="Error"
      >
        {(items) => <div>Items: {items.join(", ")}</div>}
      </QueryState>,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "No se pudo actualizar; se muestran los últimos datos.",
    );
    expect(screen.getByText("Items: uno")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("muestra el estado vacío cuando isEmpty devuelve true", () => {
    render(
      <QueryState
        query={makeQuery({ data: [] as string[] })}
        loading="Cargando…"
        error="Error"
        isEmpty={(items) => items.length === 0}
        empty={<EmptyState message="Sin elementos." />}
      >
        {() => <div>contenido</div>}
      </QueryState>,
    );
    expect(screen.getByText("Sin elementos.")).toBeInTheDocument();
    expect(screen.queryByText("contenido")).not.toBeInTheDocument();
  });
});
