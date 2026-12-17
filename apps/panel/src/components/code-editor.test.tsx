import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { THEME_STORAGE_KEY, ThemeProvider } from "@/lib/theme";
import { CodeEditor } from "./code-editor";

vi.mock("@uiw/react-codemirror", () => ({
  default: ({
    value,
    theme,
    onChange,
    onKeyDown,
  }: {
    value: string;
    theme?: string;
    onChange?: (value: string) => void;
    onKeyDown?: (event: React.KeyboardEvent) => void;
  }) => (
    <textarea
      aria-label="sql"
      data-theme={theme}
      value={value}
      onChange={(event) => onChange?.(event.target.value)}
      onKeyDown={onKeyDown}
    />
  ),
}));

beforeEach(() => {
  localStorage.removeItem(THEME_STORAGE_KEY);
  document.documentElement.className = "";
});

afterEach(() => {
  localStorage.removeItem(THEME_STORAGE_KEY);
  document.documentElement.className = "";
});

test("runs on Ctrl/Cmd+Enter but not on a plain Enter", async () => {
  const onRun = vi.fn();
  render(<CodeEditor value="SELECT 1" onRun={onRun} />);
  const editor = await screen.findByLabelText("sql");

  editor.dispatchEvent(
    new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
  );
  expect(onRun).not.toHaveBeenCalled();

  editor.dispatchEvent(
    new KeyboardEvent("keydown", {
      key: "Enter",
      metaKey: true,
      bubbles: true,
    }),
  );
  expect(onRun).toHaveBeenCalledTimes(1);

  editor.dispatchEvent(
    new KeyboardEvent("keydown", {
      key: "Enter",
      ctrlKey: true,
      bubbles: true,
    }),
  );
  expect(onRun).toHaveBeenCalledTimes(2);
});

test("sincroniza el tema con ThemeProvider (dark por defecto y light guardado)", async () => {
  const { unmount } = render(
    <ThemeProvider>
      <CodeEditor value="SELECT 1" />
    </ThemeProvider>,
  );
  expect(await screen.findByLabelText("sql")).toHaveAttribute(
    "data-theme",
    "dark",
  );
  unmount();

  localStorage.setItem(THEME_STORAGE_KEY, "light");
  render(
    <ThemeProvider>
      <CodeEditor value="SELECT 1" />
    </ThemeProvider>,
  );
  expect(await screen.findByLabelText("sql")).toHaveAttribute(
    "data-theme",
    "light",
  );
});
