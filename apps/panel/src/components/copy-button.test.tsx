import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { afterEach, expect, test, vi } from "vitest";
import { CopyButton } from "./copy-button";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

afterEach(() => vi.restoreAllMocks());

test("copies the value and confirms it", async () => {
  const user = userEvent.setup();
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });
  render(<CopyButton value="hola" className="ml-2" />);
  const button = screen.getByRole("button", { name: "Copiar" });
  expect(button.textContent).not.toContain("⧉");
  expect(button.querySelector("svg")).not.toBeNull();
  expect(button.className).toContain("ml-2");

  await user.click(button);
  expect(writeText).toHaveBeenCalledWith("hola");
  expect(button).toHaveAttribute("title", "Copiado");
  expect(toast.success).toHaveBeenCalledWith("Copiado.");
});

test("muestra un error controlado si falla el portapapeles", async () => {
  const user = userEvent.setup();
  const writeText = vi.fn().mockRejectedValue(new Error("denegado"));
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });
  render(<CopyButton value="secreto" />);

  await user.click(screen.getByRole("button", { name: "Copiar" }));
  expect(toast.error).toHaveBeenCalledWith("No se pudo copiar.");
});
