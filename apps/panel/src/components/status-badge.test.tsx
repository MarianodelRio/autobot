import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { StatusBadge } from "./status-badge";

test("knows the info severity and paints it with notice tint", () => {
  render(<StatusBadge status="info" />);
  const badge = screen.getByText("Informativa");
  expect(badge).toBeInTheDocument();
  expect(badge.className).toContain("bg-status-notice/10");
  expect(badge.className).toContain("border-status-notice/30");
  const dot = badge.querySelector("span[aria-hidden='true']");
  expect(dot?.className).toContain("bg-status-notice");
  expect(dot?.className).not.toContain("bg-status-ok");
});

test("an unknown value reads «Desconocido» instead of breaking the screen", () => {
  render(<StatusBadge status="whatever" />);
  expect(screen.getByText("Desconocido")).toBeInTheDocument();
});
