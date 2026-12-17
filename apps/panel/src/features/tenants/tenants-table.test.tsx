import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { renderWithRouter } from "@/lib/test-router";
import { TenantsTable } from "./tenants-table";

describe("TenantsTable", () => {
  it("renderiza las columnas y filas de negocios con enlace, slug, estados y métricas", async () => {
    await renderWithRouter(
      <TenantsTable
        rows={[
          {
            slug: "pelu-uno",
            name: "Peluquería Uno",
            pack: "salon",
            channel: "whatsapp",
            status: "active",
            health: "warning",
            health_reasons: ["Token por caducar"],
            inbound_month: 120,
            outbound_month: 240,
            cost_eur_month: "12.5",
            last_activity_at: null,
          },
        ]}
      />,
    );

    for (const col of [
      "Negocio",
      "Pack",
      "Canal",
      "Estado",
      "Salud",
      "Mensajes mes",
      "Coste",
      "Última actividad",
    ]) {
      expect(
        screen.getByRole("columnheader", { name: col }),
      ).toBeInTheDocument();
    }

    const link = screen.getByRole("link", { name: "Peluquería Uno" });
    expect(link).toHaveAttribute("href", "/clientes/pelu-uno");
    expect(screen.getByText("pelu-uno")).toBeInTheDocument();
    expect(screen.getByText("salon")).toBeInTheDocument();
    expect(screen.getByText("whatsapp")).toBeInTheDocument();
    expect(screen.getByText("Activo")).toBeInTheDocument();
    expect(screen.getByText("Alerta").closest("td")).toHaveAttribute(
      "title",
      "Token por caducar",
    );
    expect(screen.getByText("120 / 240")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
  });

  it("expone aria-sort y dispara onSort en las cabeceras ordenables", async () => {
    const onSort = vi.fn();
    const user = userEvent.setup();
    await renderWithRouter(
      <TenantsTable
        rows={[
          {
            slug: "pelu-uno",
            name: "Peluquería Uno",
            pack: "salon",
            channel: "whatsapp",
            status: "active",
            health: "ok",
            inbound_month: 10,
            outbound_month: 20,
            cost_eur_month: "3.0",
            last_activity_at: null,
          },
        ]}
        sort="cost"
        dir="desc"
        onSort={onSort}
      />,
    );

    expect(screen.getByRole("columnheader", { name: "Coste" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    expect(
      screen.getByRole("columnheader", { name: "Negocio" }),
    ).toHaveAttribute("aria-sort", "none");
    expect(
      screen.getByRole("columnheader", { name: "Pack" }),
    ).not.toHaveAttribute("aria-sort");

    await user.click(screen.getByRole("button", { name: "Negocio" }));
    expect(onSort).toHaveBeenCalledWith("name");
    await user.click(screen.getByRole("button", { name: "Salud" }));
    expect(onSort).toHaveBeenCalledWith("health");
    await user.click(screen.getByRole("button", { name: "Mensajes mes" }));
    expect(onSort).toHaveBeenCalledWith("messages");
    await user.click(screen.getByRole("button", { name: "Última actividad" }));
    expect(onSort).toHaveBeenCalledWith("last_activity");
  });
});
