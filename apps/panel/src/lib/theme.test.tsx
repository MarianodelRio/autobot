import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ThemedToaster } from "@/routes/__root";
import { THEME_STORAGE_KEY, ThemeProvider, useTheme } from "./theme";

vi.mock("sonner", () => ({
  Toaster: ({ theme }: { theme?: string }) => (
    <div data-testid="toaster" data-theme={theme} />
  ),
}));

function ThemeProbe() {
  const { theme, setTheme, toggleTheme } = useTheme();
  return (
    <div>
      <span data-testid="theme">{theme}</span>
      <button type="button" onClick={toggleTheme}>
        Alternar
      </button>
      <button type="button" onClick={() => setTheme("light")}>
        Claro
      </button>
      <button type="button" onClick={() => setTheme("dark")}>
        Oscuro
      </button>
    </div>
  );
}

describe("theme", () => {
  beforeEach(() => {
    localStorage.removeItem(THEME_STORAGE_KEY);
    document.documentElement.className = "";
  });

  afterEach(() => {
    localStorage.removeItem(THEME_STORAGE_KEY);
    document.documentElement.className = "";
  });

  it("arranca en tema oscuro por defecto y aplica .dark en html", () => {
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );

    expect(screen.getByTestId("theme")).toHaveTextContent("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("alterna a tema claro, quita .dark y persiste en localStorage", async () => {
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Alternar" }));

    expect(screen.getByTestId("theme")).toHaveTextContent("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");

    await user.click(screen.getByRole("button", { name: "Alternar" }));

    expect(screen.getByTestId("theme")).toHaveTextContent("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
  });

  it("lee la preferencia light guardada en localStorage al iniciar", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    document.documentElement.classList.add("dark");

    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );

    expect(screen.getByTestId("theme")).toHaveTextContent("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("vuelve a dark si localStorage tiene un valor no válido", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "sepia");

    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );

    expect(screen.getByTestId("theme")).toHaveTextContent("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("sincroniza el tema con ThemedToaster al alternar", async () => {
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <ThemeProbe />
        <ThemedToaster />
      </ThemeProvider>,
    );

    expect(screen.getByTestId("toaster")).toHaveAttribute("data-theme", "dark");
    await user.click(screen.getByRole("button", { name: "Alternar" }));
    expect(screen.getByTestId("toaster")).toHaveAttribute(
      "data-theme",
      "light",
    );
  });

  it("devuelve un fallback seguro en dark cuando se usa fuera de ThemeProvider", async () => {
    const user = userEvent.setup();
    render(<ThemeProbe />);

    expect(screen.getByTestId("theme")).toHaveTextContent("dark");
    await user.click(screen.getByRole("button", { name: "Alternar" }));
    expect(screen.getByTestId("theme")).toHaveTextContent("dark");
  });
});
