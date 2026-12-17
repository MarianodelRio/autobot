import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { Meter } from "./meter";

test("renders the value and the meter role", () => {
  render(<Meter label="CPU" value={18} />);
  const meter = screen.getByRole("meter", { name: "CPU" });
  expect(meter).toHaveAttribute("aria-valuenow", "18");
  expect(screen.getByText("18 %")).toBeInTheDocument();
});

test("renders a dash and no fill when value is null", () => {
  render(<Meter label="RAM" value={null} />);
  const meter = screen.getByRole("meter", { name: "RAM" });
  expect(meter).not.toHaveAttribute("aria-valuenow");
  expect(screen.getByText("—")).toBeInTheDocument();
});

test("aplica colores de umbral ok, warning y critical sobre la pista muted", () => {
  const { rerender } = render(<Meter label="CPU" value={50} />);
  let meter = screen.getByRole("meter", { name: "CPU" });
  expect(meter.className).toContain("bg-muted");
  expect(meter.firstElementChild?.className).toContain("bg-status-ok");

  rerender(<Meter label="CPU" value={75} />);
  meter = screen.getByRole("meter", { name: "CPU" });
  expect(meter.firstElementChild?.className).toContain("bg-status-warning");

  rerender(<Meter label="CPU" value={90} />);
  meter = screen.getByRole("meter", { name: "CPU" });
  expect(meter.firstElementChild?.className).toContain("bg-status-critical");
});
