import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { renderWithRouter } from "@/lib/test-router";
import { TenantsTable } from "./tenants-table";

describe("TenantsTable", () => {
  it("renderiza las columnas y filas de negocios con enlace, estados y métricas", async () => {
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
});
