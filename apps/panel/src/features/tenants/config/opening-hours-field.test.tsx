import type { FieldProps } from "@rjsf/utils";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test, vi } from "vitest";
import { OpeningHoursField } from "./opening-hours-field";

function props(
  formData: Record<string, string[]>,
  onChange: (value: Record<string, string[]>) => void,
): FieldProps<Record<string, string[]>> {
  return {
    schema: { title: "Horario de apertura" },
    formData,
    onChange,
    fieldPathId: { path: [] },
  } as unknown as FieldProps<Record<string, string[]>>;
}

test("a closed day has no time inputs, and opening it adds a default range", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<OpeningHoursField {...props({}, onChange)} />);
  expect(screen.getAllByText("Cerrado")).toHaveLength(7);

  await user.click(screen.getByRole("checkbox", { name: "Lunes" }));
  expect(onChange).toHaveBeenCalledWith({ lunes: ["09:00-18:00"] }, []);
});

test("closing an open day removes its key entirely, never an empty array", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(
    <OpeningHoursField {...props({ lunes: ["09:00-13:00"] }, onChange)} />,
  );

  await user.click(screen.getByRole("checkbox", { name: "Lunes" }));
  expect(onChange).toHaveBeenCalledWith({}, []);
});

test("adding a second range for a day appends to its list", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(
    <OpeningHoursField {...props({ martes: ["09:00-13:00"] }, onChange)} />,
  );

  await user.click(screen.getByRole("button", { name: "+ Añadir tramo" }));
  expect(onChange).toHaveBeenCalledWith(
    { martes: ["09:00-13:00", "09:00-18:00"] },
    [],
  );
});

test("removing the only range for a day closes it instead of leaving []", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(
    <OpeningHoursField {...props({ jueves: ["09:00-13:00"] }, onChange)} />,
  );

  await user.click(
    screen.getByRole("button", { name: "Quitar tramo de jueves" }),
  );
  expect(onChange).toHaveBeenCalledWith({}, []);
});

test("field-level errors are shown", () => {
  const onChange = vi.fn();
  render(
    <OpeningHoursField
      {...props({}, onChange)}
      errorSchema={{ __errors: ["falta al menos un día"] } as never}
    />,
  );
  expect(screen.getByText("falta al menos un día")).toBeInTheDocument();
});

function Harness({
  initial,
  onValue,
}: {
  initial: Record<string, string[]>;
  onValue?: (value: Record<string, string[]>) => void;
}) {
  const [data, setData] = useState(initial);
  return (
    <OpeningHoursField
      {...props(data, (value) => {
        setData(value);
        onValue?.(value);
      })}
    />
  );
}

test("editing a time keeps the same input mounted and focused", () => {
  const last = vi.fn();
  render(<Harness initial={{ lunes: ["09:30-18:00"] }} onValue={last} />);
  const input = screen.getByDisplayValue("09:30");
  input.focus();
  for (const value of ["10:30", "10:40", "10:45"]) {
    fireEvent.change(input, { target: { value } });
    expect(document.body.contains(input)).toBe(true);
    expect(document.activeElement).toBe(input);
  }
  expect(screen.getByDisplayValue("10:45")).toBe(input);
  expect(last).toHaveBeenLastCalledWith({ lunes: ["10:45-18:00"] });
});

test("typing digit by digit with the keyboard keeps focus on the same input", async () => {
  const user = userEvent.setup();
  render(<Harness initial={{ lunes: ["09:30-18:00"] }} />);
  const input = screen.getByDisplayValue("09:30");
  await user.click(input);
  await user.keyboard("1045");
  expect(document.body.contains(input)).toBe(true);
  expect(document.activeElement).toBe(input);
});

test("adding equal ranges does not repeat React keys", async () => {
  const user = userEvent.setup();
  const errors = vi.spyOn(console, "error").mockImplementation(() => {});
  render(<Harness initial={{ lunes: ["09:00-18:00"] }} />);
  await user.click(screen.getByRole("button", { name: "+ Añadir tramo" }));
  await user.click(screen.getByRole("button", { name: "+ Añadir tramo" }));
  const repeated = errors.mock.calls.some((call) =>
    String(call[0]).includes("same key"),
  );
  errors.mockRestore();
  expect(repeated).toBe(false);
  expect(screen.getAllByDisplayValue("09:00")).toHaveLength(3);
});

test("removing a middle range leaves the others with their own values", async () => {
  const user = userEvent.setup();
  const last = vi.fn();
  render(
    <Harness
      initial={{ lunes: ["08:00-10:00", "11:00-13:00", "16:00-20:00"] }}
      onValue={last}
    />,
  );
  await user.click(
    screen.getAllByRole("button", {
      name: "Quitar tramo de lunes",
    })[1] as HTMLElement,
  );
  expect(last).toHaveBeenLastCalledWith({
    lunes: ["08:00-10:00", "16:00-20:00"],
  });
  const times = screen
    .getAllByDisplayValue(/^\d\d:\d\d$/)
    .map((input) => (input as HTMLInputElement).value);
  expect(times).toEqual(["08:00", "10:00", "16:00", "20:00"]);
});

test("editing one of two equal ranges changes only that one", () => {
  const last = vi.fn();
  render(
    <Harness
      initial={{ lunes: ["09:00-18:00", "09:00-18:00"] }}
      onValue={last}
    />,
  );
  const [, second] = screen.getAllByDisplayValue("09:00");
  fireEvent.change(second as HTMLElement, { target: { value: "09:15" } });
  expect(last).toHaveBeenLastCalledWith({
    lunes: ["09:00-18:00", "09:15-18:00"],
  });
});
