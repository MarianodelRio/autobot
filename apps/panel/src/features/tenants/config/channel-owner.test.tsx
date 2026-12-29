import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { afterEach, expect, test, vi } from "vitest";
import type { components } from "@/api/schema";
import { confirmApplied } from "@/lib/config-applied";
import { qk } from "@/lib/queries";
import { recordSetupResult } from "@/lib/setup-checks";
import { CalendarSection } from "./calendar-section";
import { ChannelSection } from "./channel-section";
import { DatasetSection } from "./dataset-section";
import { OwnerSection } from "./owner-section";

vi.mock("@/lib/config-applied", () => ({ confirmApplied: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(confirmApplied).mockClear();
});

const detail = {
  slug: "demo",
  channel_type: "telegram",
  webhook_url: "https://example.test/webhook",
  public_link: null,
  owner_linked: false,
} as unknown as components["schemas"]["TenantDetail"];

function setup(
  ui: React.ReactNode,
  answer: (url: URL, method: string) => unknown,
) {
  const fetcher = vi.fn(async (request: RequestInfo | URL) => {
    const req = request instanceof Request ? request : new Request(request);
    return new Response(JSON.stringify(answer(new URL(req.url), req.method)), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <form>{ui}</form>
    </QueryClientProvider>,
  );
  return { fetcher, client };
}

const secrets = {
  channel_type: "telegram",
  readable: true,
  updated_at: null,
  updated_by: null,
  fields: [],
};

test.each([
  [true, "Registrado"],
  [false, "Sin registrar"],
  [null, "Sin comprobar"],
])("webhook status %s shows %s", async (registered, label) => {
  setup(<ChannelSection detail={detail} />, (url) =>
    url.pathname.endsWith("/telegram-webhook") ? { registered } : secrets,
  );
  expect(await screen.findByText(label)).toBeInTheDocument();
});

test("a missing public link warns instead of just hiding the QR", async () => {
  setup(<ChannelSection detail={detail} />, () => secrets);
  expect(
    await screen.findByText(/Falta el usuario del bot/),
  ).toBeInTheDocument();
});

test("a public link is shown with a copy affordance (the QR is drawn next to it, by the section)", async () => {
  setup(
    <ChannelSection
      detail={{ ...detail, public_link: "https://t.me/mi_bot" }}
    />,
    (url) =>
      url.pathname.endsWith("/telegram-webhook")
        ? { registered: null }
        : secrets,
  );
  await screen.findByText("https://t.me/mi_bot");
  expect(screen.queryByText(/pestaña Alta/)).toBeNull();
  expect(
    screen.queryByRole("button", { name: "Descargar SVG" }),
  ).not.toBeInTheDocument();
});

test("registering the webhook refreshes its status", async () => {
  const user = userEvent.setup();
  let registered = false;
  const { fetcher } = setup(
    <ChannelSection detail={detail} />,
    (url, method) => {
      if (url.pathname.endsWith("/telegram-webhook")) {
        if (method === "POST") {
          registered = true;
          return { url: "https://example.test/webhook" };
        }
        return { registered };
      }
      return secrets;
    },
  );
  await screen.findByText("Sin registrar");
  const button = screen.getByRole("button", { name: "Registrar webhook" });
  expect(button).toHaveAttribute("type", "button");
  await user.click(button);
  await screen.findByText("Registrado");
  expect(confirmApplied).not.toHaveBeenCalled(); // registering is not configuration
  expect(
    fetcher.mock.calls.filter(
      ([r]) =>
        (r as Request).method === "GET" &&
        String((r as Request).url).endsWith("/telegram-webhook"),
    ).length,
  ).toBe(2);
});

test("the webhook status is not requested for other channels", async () => {
  const { fetcher } = setup(
    <ChannelSection detail={{ ...detail, channel_type: "whatsapp" }} />,
    () => ({ ...secrets, channel_type: "whatsapp" }),
  );
  await screen.findByText("Credenciales");
  expect(
    fetcher.mock.calls.some(([r]) =>
      String((r as Request).url).endsWith("/telegram-webhook"),
    ),
  ).toBe(false);
});

test.each([
  [true, true],
  [false, false],
])(
  "owner invite shows expiry and replaces_chat=%s",
  async (replaces, warns) => {
    const user = userEvent.setup();
    const { client } = setup(<OwnerSection detail={detail} />, () => ({
      url: "https://t.me/AvisosBot?start=abc",
      expires_at: "2026-11-10T10:30:00Z",
      replaces_chat: replaces,
    }));
    const invite = screen.getByRole("button", { name: "Invitar al dueño" });
    expect(invite).toHaveAttribute("type", "button");
    await user.click(invite);
    await screen.findByText("https://t.me/AvisosBot?start=abc");
    expect(screen.getByText(/Caduca el/)).toBeInTheDocument();
    const warning = screen.queryByText(
      "Ya hay un chat conectado; este enlace lo sustituirá cuando se use.",
    );
    expect(warning !== null).toBe(warns);
    // The link is never kept in the query cache.
    expect(
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map((q) => q.state.data),
      ),
    ).not.toContain("start=abc");
  },
);

const salonDetail = {
  ...detail,
  pack: "salon",
  document: { config: { calendar_id: "demo@group.calendar.google.com" } },
} as unknown as components["schemas"]["TenantDetail"];

test("shows the service account email with a copy affordance", async () => {
  setup(<CalendarSection detail={salonDetail} />, () => ({
    configured: true,
    email: "autobot@proyecto.iam.gserviceaccount.com",
  }));
  expect(
    await screen.findByText("autobot@proyecto.iam.gserviceaccount.com"),
  ).toBeInTheDocument();
  expect(screen.queryByText(/Gmail personal/)).not.toBeInTheDocument();
});

test("warns when calendar_id is a personal Gmail account", async () => {
  setup(
    <CalendarSection
      detail={{
        ...salonDetail,
        document: { config: { calendar_id: "peluquero@gmail.com" } },
      }}
    />,
    () => ({
      configured: true,
      email: "autobot@proyecto.iam.gserviceaccount.com",
    }),
  );
  expect(await screen.findByText(/Gmail personal/)).toBeInTheDocument();
});

test("warns when the server has no service account configured", async () => {
  setup(<CalendarSection detail={salonDetail} />, () => ({
    configured: false,
    email: null,
  }));
  expect(
    await screen.findByText(
      "El servidor no tiene configurada la cuenta de servicio de Google.",
    ),
  ).toBeInTheDocument();
});

test("shows a pending invitation and lets you disconnect it", async () => {
  const toastSpy = vi.spyOn(toast, "success");
  const user = userEvent.setup();
  setup(
    <OwnerSection detail={{ ...detail, owner_invite_pending: true }} />,
    () => ({ had_chat: false }),
  );
  await screen.findByText("Invitación pendiente");
  await user.click(screen.getByRole("button", { name: "Desconectar" }));
  const dialog = await screen.findByRole("alertdialog");
  await user.click(within(dialog).getByRole("button", { name: "Desconectar" }));
  await waitFor(() =>
    expect(toastSpy).toHaveBeenCalledWith("Invitación cancelada."),
  );
  expect(confirmApplied).not.toHaveBeenCalled();
});

test("disconnecting a linked owner says so", async () => {
  const toastSpy = vi.spyOn(toast, "success");
  const user = userEvent.setup();
  setup(<OwnerSection detail={{ ...detail, owner_linked: true }} />, () => ({
    had_chat: true,
  }));
  await screen.findByText("Dueño enlazado");
  await user.click(screen.getByRole("button", { name: "Desconectar" }));
  const dialog = await screen.findByRole("alertdialog");
  await user.click(within(dialog).getByRole("button", { name: "Desconectar" }));
  await waitFor(() =>
    expect(toastSpy).toHaveBeenCalledWith("Dueño desconectado."),
  );
  expect(confirmApplied).not.toHaveBeenCalled();
});

const busDetail = {
  ...detail,
  slug: "bus",
  pack: "bus",
  document: { config: {} },
} as unknown as components["schemas"]["TenantDetail"];

test("warns without any dataset chosen yet", async () => {
  setup(<DatasetSection detail={busDetail} dataset="timetable" />, () => ({
    version: null,
    author: null,
    comment: "",
    created_at: null,
    source_name: null,
    source_version: null,
    newer_version_available: null,
  }));
  expect(
    await screen.findByText(/Sin horarios elegidos todavía/),
  ).toBeInTheDocument();
});

test("offers Aplicar when a newer library version exists", async () => {
  const toastSpy = vi.spyOn(toast, "success");
  const user = userEvent.setup();
  setup(<DatasetSection detail={busDetail} dataset="timetable" />, (url) =>
    url.pathname.endsWith("/apply")
      ? { version: 2, owner_dates_kept: [] }
      : {
          version: 1,
          author: "op",
          comment: "",
          created_at: "2026-11-01T00:00:00Z",
          source_name: "linea-cordoba",
          source_version: 1,
          newer_version_available: 2,
        },
  );
  await screen.findByText("Horarios en uso");
  expect(screen.getAllByText(/linea-cordoba/).length).toBeGreaterThan(0);
  expect(screen.getByText(/versión más nueva/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Aplicar" }));
  await user.click(screen.getByRole("button", { name: "Confirmar" }));
  await waitFor(() =>
    expect(toastSpy).toHaveBeenCalledWith("Horarios actualizados."),
  );
  expect(confirmApplied).toHaveBeenCalledWith(expect.anything(), "bus");
});

test("says which changes of the owner stay after applying", async () => {
  const toastSpy = vi.spyOn(toast, "success");
  const user = userEvent.setup();
  setup(<DatasetSection detail={busDetail} dataset="timetable" />, (url) =>
    url.pathname.endsWith("/apply")
      ? { version: 3, owner_dates_kept: ["2027-01-06", "2027-01-10"] }
      : {
          version: 2,
          author: "owner:bounded_change",
          comment: "",
          created_at: "2026-11-01T00:00:00Z",
          source_name: "linea-cordoba",
          source_version: 1,
          newer_version_available: 2,
        },
  );
  await user.click(await screen.findByRole("button", { name: "Aplicar" }));
  await user.click(screen.getByRole("button", { name: "Confirmar" }));
  await waitFor(() =>
    expect(toastSpy).toHaveBeenCalledWith(
      "Horarios actualizados. Se mantienen los cambios del dueño: 06/01/2027, 10/01/2027.",
    ),
  );
});

test("applying a dataset forgets the stored «Comprobar» results", async () => {
  const user = userEvent.setup();
  const { client } = setup(
    <DatasetSection detail={busDetail} dataset="timetable" />,
    (url) =>
      url.pathname.endsWith("/apply")
        ? { version: 2, owner_dates_kept: [] }
        : {
            version: 1,
            author: "op",
            comment: "",
            created_at: "2026-11-01T00:00:00Z",
            source_name: "linea-cordoba",
            source_version: 1,
            newer_version_available: 2,
          },
  );
  recordSetupResult(
    client,
    "bus",
    { key: "timetable", state: "ok" } as never,
    1,
  );
  await screen.findByText("Horarios en uso");
  await user.click(screen.getByRole("button", { name: "Aplicar" }));
  await user.click(screen.getByRole("button", { name: "Confirmar" }));
  await waitFor(() =>
    expect(
      client.getQueryData<Record<string, unknown>>(qk.setupChecks("bus")),
    ).toEqual({}),
  );
});

test("a failed background refresh keeps the credentials dialog open with what was typed", async () => {
  const user = userEvent.setup();
  let failing = false;
  const secretsWithField = {
    ...secrets,
    fields: [
      {
        name: "bot_token",
        set: false,
        label: "Token del bot",
        help: "",
        generatable: false,
      },
    ],
  };
  const { client } = setup(<ChannelSection detail={detail} />, (url) => {
    if (url.pathname.endsWith("/secrets") && failing) throw new Error("down");
    return url.pathname.endsWith("/telegram-webhook")
      ? { registered: true }
      : secretsWithField;
  });
  await user.click(
    await screen.findByRole("button", { name: "Cambiar credenciales" }),
  );
  await user.type(screen.getByLabelText("Token del bot"), "123:abc");
  failing = true;
  await client.invalidateQueries({ queryKey: qk.tenantSecrets("demo") });
  expect(await screen.findByText(/No se pudo actualizar/)).toBeInTheDocument();
  expect(screen.getByLabelText("Token del bot")).toHaveValue("123:abc");
});
