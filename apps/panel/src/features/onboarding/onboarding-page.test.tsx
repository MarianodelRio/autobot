import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { OnboardingPage } from "./onboarding-page";
import { slugFromName, validSlug } from "./slug";

function provider(child: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(<QueryClientProvider client={client}>{child}</QueryClientProvider>);
  return client;
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const salonPacks = [
  {
    name: "salon",
    has_template: true,
    has_datasets: false,
    dataset_names: [],
  },
];

const salonSchema = {
  document: {
    type: "object",
    properties: {
      config: {
        type: "object",
        required: ["business_name", "contact_phone"],
        properties: {
          info_text: {
            type: "string",
            title: "Texto informativo",
            default: "",
          },
          business_name: {
            type: "string",
            title: "Nombre del negocio",
            description: "El nombre que ven los clientes.",
          },
          contact_phone: {
            type: "string",
            title: "Teléfono de contacto",
          },
          slot_step_min: {
            type: "integer",
            title: "Paso de los huecos",
          },
          manual_confirmations_since: {
            type: ["string", "null"],
            title: "Confirmación manual desde",
          },
        },
      },
    },
  },
  ui_schema: { widgets: {} },
};

const salonTemplate = {
  config: {
    business_name: null,
    contact_phone: null,
    info_text: null,
    slot_step_min: 30,
    // Naturally null by default, but not part of what the alta asks for: only
    // `blank_fields` decides what shows, never a plain `=== null` scan.
    manual_confirmations_since: null,
  },
  blank_fields: ["business_name", "contact_phone", "info_text"],
};

function router(
  taken: Set<string>,
  onPost?: (body: unknown) => Response,
  packs = salonPacks,
  schema = salonSchema,
  template = salonTemplate,
): (request: Request) => Promise<Response> {
  return async (request: Request) => {
    const url = new URL(request.url);
    if (request.method === "POST" && url.pathname.endsWith("/tenants"))
      return onPost ? onPost(await request.json()) : json({ version: 1 });
    if (url.pathname.endsWith("/packs")) return json(packs);
    if (url.pathname.endsWith("/schema")) return json(schema);
    if (url.pathname.endsWith("/template")) return json(template);
    if (url.pathname.endsWith("/tenant-slug-availability"))
      return json({
        available: !taken.has(url.searchParams.get("slug") ?? ""),
      });
    return json({}, 404);
  };
}

// Typing whole forms key by key is slow on a loaded machine.
vi.setConfig({ testTimeout: 20_000 });

afterEach(() => vi.unstubAllGlobals());

test("slugFromName strips accents and spacing, validSlug enforces the pattern", () => {
  expect(slugFromName("Peluquería Ana")).toBe("peluqueria-ana");
  expect(slugFromName("  Dos   espacios ")).toBe("dos-espacios");
  expect(validSlug("peluqueria-ana")).toBe(true);
  expect(validSlug("Mayus")).toBe(false);
  expect(validSlug("a".repeat(65))).toBe(false);
});

test("renders a single short form with defaults and derives slug from name", async () => {
  vi.stubGlobal("fetch", vi.fn(router(new Set(["peluqueria-ana"]))));
  provider(<OnboardingPage onCreated={vi.fn()} />);
  const user = userEvent.setup();

  expect(screen.queryByText(/Paso \d+ de \d+/)).not.toBeInTheDocument();
  const packSelect = await screen.findByLabelText("Pack");
  expect(packSelect).toHaveValue("salon");
  expect(screen.getByLabelText("Zona horaria")).toHaveValue("Europe/Madrid");
  expect(screen.getByLabelText("Canal")).toHaveValue("whatsapp");

  await user.type(screen.getByLabelText("Nombre"), "Peluquería Ana");
  expect(screen.getByLabelText("Slug")).toHaveValue("peluqueria-ana");
  await screen.findByText("Este slug ya existe.");
  expect(screen.getByRole("button", { name: "Crear cliente" })).toBeDisabled();
});

test("renders only null template fields from schema with title and help, and submits merged config", async () => {
  let sent: unknown;
  vi.stubGlobal(
    "fetch",
    vi.fn(
      router(new Set(), (body) => {
        sent = body;
        return json({ version: 1 });
      }),
    ),
  );
  const onCreated = vi.fn();
  provider(<OnboardingPage onCreated={onCreated} />);
  const user = userEvent.setup();

  await screen.findByLabelText(/Nombre del negocio/);
  expect(
    screen.getByText("El nombre que ven los clientes."),
  ).toBeInTheDocument();
  expect(screen.queryByLabelText("Paso de los huecos")).not.toBeInTheDocument();
  // `manual_confirmations_since` is `null` in the template too, but it is not in
  // `blank_fields`: its own checkbox governs it, not the alta's short form.
  expect(
    screen.queryByLabelText("Confirmación manual desde"),
  ).not.toBeInTheDocument();

  await user.type(screen.getByLabelText("Nombre"), "Peluquería Centro");
  await screen.findByText("Slug disponible.");
  await user.selectOptions(
    screen.getByLabelText("Zona horaria"),
    "Europe/London",
  );
  await user.selectOptions(screen.getByLabelText("Canal"), "telegram");
  await user.type(
    screen.getByLabelText(/Nombre del negocio/),
    "Peluquería Centro",
  );
  await user.type(screen.getByLabelText(/Teléfono de contacto/), "600 111 222");
  await user.click(screen.getByRole("button", { name: "Crear cliente" }));

  await waitFor(() =>
    expect(onCreated).toHaveBeenCalledWith("peluqueria-centro"),
  );
  expect(sent).toEqual({
    pack: "salon",
    slug: "peluqueria-centro",
    name: "Peluquería Centro",
    timezone: "Europe/London",
    channel_type: "telegram",
    config: {
      business_name: "Peluquería Centro",
      contact_phone: "600 111 222",
      info_text: "", // optional: not asked for, the pack's default is sent
      slot_step_min: 30,
    },
    comment: "",
  });
});

test("shows dataset library choices when the selected pack requires datasets", async () => {
  const busPacks = [
    {
      name: "bus",
      has_template: true,
      has_datasets: true,
      dataset_names: ["timetable"],
    },
  ];
  const libraryEntries = [
    {
      name: "linea-cordoba",
      version: 2,
      summary: { pueblos: ["Posadas", "Córdoba"] },
      author: "op",
      comment: "",
      created_at: "2026-11-01T00:00:00Z",
    },
  ];
  let sent: unknown;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (request.method === "POST" && url.pathname.endsWith("/tenants")) {
        sent = await request.json();
        return json({ version: 1 });
      }
      if (url.pathname.endsWith("/packs")) return json(busPacks);
      if (url.pathname.endsWith("/schema")) return json(salonSchema);
      if (url.pathname.endsWith("/template")) return json(salonTemplate);
      if (url.pathname.endsWith("/library")) return json(libraryEntries);
      if (url.pathname.endsWith("/tenant-slug-availability"))
        return json({ available: true });
      return json({}, 404);
    }),
  );
  const onCreated = vi.fn();
  provider(<OnboardingPage onCreated={onCreated} />);
  const user = userEvent.setup();

  await screen.findByText(/linea-cordoba/);
  await user.type(screen.getByLabelText("Nombre"), "Autobuses Centro");
  await screen.findByText("Slug disponible.");
  await user.type(
    screen.getByLabelText(/Nombre del negocio/),
    "Autobuses Centro",
  );
  await user.type(screen.getByLabelText(/Teléfono de contacto/), "600 333 444");
  expect(screen.getByRole("button", { name: "Crear cliente" })).toBeDisabled();
  await user.click(screen.getByText(/linea-cordoba/));
  expect(
    screen.getByRole("button", { name: "Crear cliente" }),
  ).not.toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Crear cliente" }));
  await waitFor(() =>
    expect(onCreated).toHaveBeenCalledWith("autobuses-centro"),
  );
  expect(sent).toMatchObject({
    pack: "bus",
    dataset_choices: { timetable: "linea-cordoba" },
  });
});

test("shows 422 field errors next to their field and other errors in a list", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      router(new Set(), () =>
        json(
          {
            code: "validation_error",
            message: "No válido",
            details: [
              "body.payload.slug: formato no válido",
              "config.contact_phone: teléfono no válido",
              "config.slot_step_min: debe ser positivo",
            ],
          },
          422,
        ),
      ),
    ),
  );
  provider(<OnboardingPage onCreated={vi.fn()} />);
  const user = userEvent.setup();

  await screen.findByLabelText(/Nombre del negocio/);
  await user.type(screen.getByLabelText("Nombre"), "Taller Centro");
  await screen.findByText("Slug disponible.");
  await user.type(screen.getByLabelText(/Nombre del negocio/), "Taller Centro");
  await user.type(screen.getByLabelText(/Teléfono de contacto/), "600 111 222");
  await user.click(screen.getByRole("button", { name: "Crear cliente" }));

  const slugAlert = await screen.findByText("formato no válido");
  expect(slugAlert).toHaveAttribute("role", "alert");
  expect(screen.getByLabelText("Slug").closest("div")).toContainElement(
    slugAlert,
  );
  expect(screen.getByText("teléfono no válido")).toBeInTheDocument();
  expect(
    screen.getByText("config.slot_step_min: debe ser positivo"),
  ).toBeInTheDocument();
});

test("debounces slug availability checks and explains missing requirements when submit is disabled", async () => {
  const fetcher = vi.fn(router(new Set()));
  vi.stubGlobal("fetch", fetcher);
  provider(<OnboardingPage onCreated={vi.fn()} />);
  const user = userEvent.setup();

  await screen.findByLabelText(/Nombre del negocio/);
  expect(screen.getByRole("button", { name: "Crear cliente" })).toBeDisabled();
  expect(
    screen.getByText("Pendiente para crear el cliente:"),
  ).toBeInTheDocument();
  expect(screen.getByText("Indica el nombre del negocio")).toBeInTheDocument();
  expect(screen.getByText("Indica un slug")).toBeInTheDocument();

  await user.type(screen.getByLabelText("Nombre"), "Salon Norte");
  await screen.findByText("Slug disponible.");

  const slugCalls = fetcher.mock.calls.filter(([req]) =>
    String((req as Request).url).includes("/tenant-slug-availability"),
  );
  // Debounce avoids firing a request for every single keystroke ("Salon Norte" = 11 chars)
  expect(slugCalls.length).toBeLessThan(4);
  expect(
    screen.queryByText("Pendiente para crear el cliente:"),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Crear cliente" })).toBeEnabled();
});

test("un campo vacío o fuera de límite se avisa junto a él y no se envía nada", async () => {
  const post = vi.fn(() => json({ version: 1 }));
  const { contact_phone } = salonSchema.document.properties.config.properties;
  const schema = structuredClone(salonSchema);
  Object.assign(schema.document.properties.config.properties, {
    contact_phone: { ...contact_phone, minLength: 9 },
  });
  vi.stubGlobal("fetch", vi.fn(router(new Set(), post, salonPacks, schema)));
  provider(<OnboardingPage onCreated={vi.fn()} />);
  const user = userEvent.setup();

  const nombre = await screen.findByLabelText(/Nombre del negocio/);
  await user.type(screen.getByLabelText("Nombre"), "Taller Centro");
  await screen.findByText("Slug disponible.");
  // Escrito y borrado: como si no se hubiera rellenado.
  await user.type(nombre, "Taller");
  await user.clear(nombre);
  await user.type(screen.getByLabelText(/Teléfono de contacto/), "600");
  await user.click(screen.getByRole("button", { name: "Crear cliente" }));

  expect(
    await screen.findByText("«Nombre del negocio» es obligatorio."),
  ).toBeInTheDocument();
  expect(
    screen.getByText(
      "«Teléfono de contacto» debe tener al menos 9 caracteres.",
    ),
  ).toBeInTheDocument();
  // Sin el resumen de rjsf, que sale en inglés y con el nombre interno.
  expect(screen.queryByText(/business_name/)).not.toBeInTheDocument();
  expect(post).not.toHaveBeenCalled();
});

test("un campo opcional borrado no se envía", async () => {
  let sent: { config: Record<string, unknown> } | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(
      router(new Set(), (body) => {
        sent = body as typeof sent;
        return json({ version: 1 });
      }),
    ),
  );
  provider(<OnboardingPage onCreated={vi.fn()} />);
  const user = userEvent.setup();

  const info = await screen.findByLabelText(/Texto informativo/);
  await user.type(screen.getByLabelText("Nombre"), "Taller Centro");
  await screen.findByText("Slug disponible.");
  await user.type(info, "Algo");
  await user.clear(info);
  await user.type(screen.getByLabelText(/Nombre del negocio/), "Taller");
  await user.type(screen.getByLabelText(/Teléfono de contacto/), "600 111 222");
  await user.click(screen.getByRole("button", { name: "Crear cliente" }));

  await waitFor(() => expect(sent).toBeDefined());
  expect(sent?.config).not.toHaveProperty("info_text");
});
