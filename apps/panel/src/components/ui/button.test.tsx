import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Button } from "./button";

describe("Button", () => {
  it("deshabilita, marca aria-busy y muestra spinner cuando loading es true", async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    render(
      <Button loading onClick={onClick}>
        Guardar
      </Button>,
    );

    const button = screen.getByRole("button", { name: "Guardar" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(button.querySelector("svg.animate-spin")).not.toBeNull();

    await user.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("usa bg-destructive y text-destructive-foreground en la variante destructive", () => {
    render(<Button variant="destructive">Eliminar</Button>);
    const button = screen.getByRole("button", { name: "Eliminar" });
    expect(button).toHaveAttribute("data-variant", "destructive");
    expect(button.className).toContain("bg-destructive");
    expect(button.className).toContain("text-destructive-foreground");
    expect(button.className).not.toContain("text-white");
  });

  it("funciona con asChild sin romper Slot cuando loading está activo", () => {
    render(
      <Button asChild loading>
        <a href="/clientes">Ver clientes</a>
      </Button>,
    );
    const link = screen.getByRole("link", { name: "Ver clientes" });
    expect(link).toHaveAttribute("aria-busy", "true");
  });
});
