import type { FieldProps } from "@rjsf/utils";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { ServicesField } from "./services-field";

type Service = {
  name: string;
  price_eur?: number | null;
  duration_min: number;
  client_presence_min: number;
};

function props(
  formData: Record<string, Service>,
  onChange: (value: Record<string, Service>) => void,
): FieldProps<Record<string, Service>> {
  return {
    schema: { title: "Servicios", description: "Hasta 9." },
    formData,
    onChange,
    fieldPathId: { path: [] },
  } as unknown as FieldProps<Record<string, Service>>;
}

test("adding a service assigns the next free numeric id automatically", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(
    <ServicesField
      {...props(
        { "1": { name: "Corte", duration_min: 30, client_presence_min: 30 } },
        onChange,
      )}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Añadir servicio" }));
  expect(onChange).toHaveBeenCalledWith(
    {
      "1": { name: "Corte", duration_min: 30, client_presence_min: 30 },
      "2": { name: "", duration_min: 30, client_presence_min: 30 },
    },
    [],
  );
});

test("adding a service fills a gap left by a removed one", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(
    <ServicesField
      {...props(
        { "2": { name: "Tinte", duration_min: 60, client_presence_min: 90 } },
        onChange,
      )}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Añadir servicio" }));
  expect(onChange).toHaveBeenCalledWith(
    expect.objectContaining({
      "1": { name: "", duration_min: 30, client_presence_min: 30 },
    }),
    [],
  );
});

test("removing a service deletes only its own row", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(
    <ServicesField
      {...props(
        {
          "1": { name: "Corte", duration_min: 30, client_presence_min: 30 },
          "2": { name: "Tinte", duration_min: 60, client_presence_min: 90 },
        },
        onChange,
      )}
    />,
  );
  await user.click(
    screen.getAllByRole("button", { name: "Eliminar" }).at(0) as HTMLElement,
  );
  expect(onChange).toHaveBeenCalledWith(
    { "2": { name: "Tinte", duration_min: 60, client_presence_min: 90 } },
    [],
  );
});

test("adding a service is disabled once there are 9", () => {
  const onChange = vi.fn();
  const nine = Object.fromEntries(
    Array.from({ length: 9 }, (_, i) => [
      String(i + 1),
      { name: `s${i}`, duration_min: 30, client_presence_min: 30 },
    ]),
  );
  render(<ServicesField {...props(nine, onChange)} />);
  expect(
    screen.getByRole("button", { name: "Añadir servicio" }),
  ).toBeDisabled();
});

test("editing the price clears to null, not NaN, when the input is emptied", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(
    <ServicesField
      {...props(
        {
          "1": {
            name: "Corte",
            price_eur: 10,
            duration_min: 30,
            client_presence_min: 30,
          },
        },
        onChange,
      )}
    />,
  );
  const price = screen.getByDisplayValue("10");
  await user.clear(price);
  expect(onChange).toHaveBeenLastCalledWith(
    {
      "1": {
        name: "Corte",
        price_eur: null,
        duration_min: 30,
        client_presence_min: 30,
      },
    },
    [],
  );
});

test("limits the service name to 24 characters (the row title's own limit)", () => {
  const onChange = vi.fn();
  render(
    <ServicesField
      {...props(
        { "1": { name: "Corte", duration_min: 30, client_presence_min: 30 } },
        onChange,
      )}
    />,
  );
  expect(screen.getByLabelText("Nombre del servicio 1")).toHaveAttribute(
    "maxLength",
    "24",
  );
});

test("warns as soon as the duration is longer than the client's presence, without waiting for the server", () => {
  const onChange = vi.fn();
  render(
    <ServicesField
      {...props(
        {
          "1": { name: "Tinte", duration_min: 90, client_presence_min: 60 },
        },
        onChange,
      )}
    />,
  );
  expect(
    screen.getByText(
      "La presencia del cliente no puede ser menor que la duración.",
    ),
  ).toBeInTheDocument();
  expect(
    screen.getByLabelText("Presencia del cliente (min) del servicio 1"),
  ).toHaveAttribute("aria-invalid", "true");
});

test("exposes accessible aria-labels on every row input and shows per-row/field errors", () => {
  const onChange = vi.fn();
  render(
    <ServicesField
      {...props(
        {
          "1": {
            name: "Corte",
            price_eur: 15,
            duration_min: 30,
            client_presence_min: 45,
          },
        },
        onChange,
      )}
      errorSchema={
        {
          "1": {
            __errors: ["La presencia no puede superar la duración"],
            name: { __errors: ["Nombre demasiado corto"] },
          },
        } as never
      }
    />,
  );

  const nameInput = screen.getByLabelText("Nombre del servicio 1");
  expect(nameInput).toHaveValue("Corte");
  expect(nameInput).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("Precio (€) del servicio 1")).toHaveValue(15);
  expect(screen.getByLabelText("Duración (min) del servicio 1")).toHaveValue(
    30,
  );
  expect(
    screen.getByLabelText("Presencia del cliente (min) del servicio 1"),
  ).toHaveValue(45);

  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent("La presencia no puede superar la duración");
  expect(alert).toHaveTextContent("Nombre demasiado corto");
});
