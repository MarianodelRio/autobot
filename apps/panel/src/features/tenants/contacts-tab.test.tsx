import {
  focusManager,
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ContactsTab } from "./contacts-tab";

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: false }));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  onlineManager.setOnline(true);
});

const contact = (name: string, lastActivity: string | null = null) => ({
  id: name,
  display_name: name,
  external_id: name,
  phone_e164: null,
  last_activity_at: lastActivity,
});

type Page = {
  items: ReturnType<typeof contact>[];
  next_cursor: string | null;
  total: number;
};

const page = (names: string[], total = names.length): Page => ({
  items: names.map((name) => contact(name)),
  next_cursor: null,
  total,
});

/** Fake backend: `answer` may return a promise to keep a request in flight. */
function backend(answer: (url: URL) => Page | Promise<Page>) {
  const urls: URL[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request | string) => {
      const url = new URL(typeof input === "string" ? input : input.url);
      urls.push(url);
      return new Response(JSON.stringify(await answer(url)), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return urls;
}

/** The app's defaults that matter here: they are what the tab must override. */
const newClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: { staleTime: 10_000, refetchOnWindowFocus: true, retry: false },
    },
  });

const tab = (client: QueryClient, slug = "demo") => (
  <QueryClientProvider client={client}>
    <ContactsTab slug={slug} />
  </QueryClientProvider>
);

const wait = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

const type = (value: string) =>
  fireEvent.change(screen.getByRole("textbox", { name: "Buscar contactos" }), {
    target: { value },
  });

test("asks once for the whole term, 300 ms after the last keystroke", async () => {
  const urls = backend((url) =>
    url.searchParams.get("search") ? page(["Berta"]) : page(["Ana"]),
  );
  render(tab(newClient()));
  await wait();
  expect(screen.getByText("Ana")).toBeInTheDocument();

  for (const value of ["b", "be", "ber"]) {
    type(value);
    await wait(100);
  }
  await wait(199);
  expect(urls).toHaveLength(1);
  expect(screen.getByText("Ana")).toBeInTheDocument();
  await wait(1);
  await wait();
  expect(urls).toHaveLength(2);
  expect(urls[1]?.searchParams.get("search")).toBe("ber");
  expect(screen.getByText("Berta")).toBeInTheDocument();
});

test("keeps the previous list, its total and a disabled «Cargar más» while searching", async () => {
  let release: (value: Page) => void = () => {};
  backend((url) =>
    url.searchParams.get("search")
      ? new Promise<Page>((resolve) => {
          release = resolve;
        })
      : { ...page(["Ana"], 3), next_cursor: "abc" },
  );
  render(tab(newClient()));
  await wait();
  type("be");
  await wait(300);

  expect(screen.getByText("Ana")).toBeInTheDocument();
  expect(screen.queryByText("Cargando contactos…")).toBeNull();
  expect(screen.getByText("3 contactos")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Cargar más" })).toBeDisabled();

  release(page(["Berta"]));
  await wait();
  expect(screen.queryByText("Ana")).toBeNull();
  expect(screen.getByText("1 resultado")).toBeInTheDocument();
});

test("never shows the contacts of another client while loading", async () => {
  backend((url) =>
    url.pathname.includes("/tenants/otro/")
      ? new Promise<Page>(() => {})
      : page(["Ana"]),
  );
  const client = newClient();
  const view = render(tab(client));
  await wait();
  view.rerender(tab(client, "otro"));
  await wait();
  expect(screen.queryByText("Ana")).toBeNull();
  expect(screen.getByText("Cargando contactos…")).toBeInTheDocument();

  type("an");
  await wait(300);
  expect(screen.queryByText("Ana")).toBeNull();
});

test("is not refetched by time, window focus or reconnection", async () => {
  const urls = backend(() => page(["Ana"]));
  render(tab(newClient()));
  await wait();
  await wait(120_000);
  act(() => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    onlineManager.setOnline(false);
    onlineManager.setOnline(true);
  });
  await wait();
  expect(urls).toHaveLength(1);
});

test("is refetched when the tab is opened again, even right away", async () => {
  const urls = backend(() => page(["Ana"]));
  const client = newClient();
  render(tab(client)).unmount();
  await wait();
  render(tab(client));
  await wait();
  expect(urls).toHaveLength(2);
});

test("shows how many contacts or results there are", async () => {
  backend((url) => {
    const search = url.searchParams.get("search");
    if (search === "nadie") return page([]);
    return search ? page(["Ana"], 2) : page(["Ana"], 1);
  });
  render(tab(newClient()));
  await wait();
  expect(screen.getByText("1 contacto")).toBeInTheDocument();
  type("an");
  await wait(300);
  await wait();
  expect(screen.getByText("2 resultados")).toBeInTheDocument();
  type("nadie");
  await wait(300);
  await wait();
  expect(screen.getByText("No hay contactos.")).toBeInTheDocument();
  expect(screen.queryByText(/resultado|\d contacto/)).toBeNull();
});

test("takes the total from the last page loaded", async () => {
  backend((url) =>
    url.searchParams.get("cursor")
      ? page(["Berta"], 3)
      : { ...page(["Ana"], 2), next_cursor: "abc" },
  );
  render(tab(newClient()));
  await wait();
  expect(screen.getByText("2 contactos")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Cargar más" }));
  await wait();
  expect(screen.getByText("3 contactos")).toBeInTheDocument();
});

test("shows the last activity of each contact", async () => {
  vi.setSystemTime(new Date("2026-11-04T12:00:00Z"));
  backend(() => ({
    items: [contact("Ana", "2026-11-01T12:00:00Z"), contact("Berta")],
    next_cursor: null,
    total: 2,
  }));
  render(tab(newClient()));
  await wait();
  const [ana, berta] = screen.getAllByRole("listitem");
  expect(ana).toHaveTextContent("Última actividad hace 3 d");
  expect(berta).toHaveTextContent("Sin actividad");
});

test("a search half typed for one client is not sent for the next one", async () => {
  const urls = backend(() => page(["Ana"]));
  const client = newClient();
  const view = render(tab(client));
  await wait();
  type("an");
  await wait(100);
  view.rerender(tab(client, "otro"));
  await wait(300);
  await wait();
  expect(urls.filter((url) => url.searchParams.get("search"))).toEqual([]);
  expect(screen.getByRole("textbox", { name: "Buscar contactos" })).toHaveValue(
    "",
  );
});

test("opening the tab again asks only for the first page", async () => {
  const urls = backend((url) =>
    url.searchParams.get("cursor")
      ? page(["Berta"], 2)
      : { ...page(["Ana"], 2), next_cursor: "abc" },
  );
  const client = newClient();
  const view = render(tab(client));
  await wait();
  fireEvent.click(screen.getByRole("button", { name: "Cargar más" }));
  await wait();
  view.unmount();
  await wait();
  render(tab(client));
  await wait();
  expect(urls).toHaveLength(3);
  expect(urls[2]?.searchParams.get("cursor")).toBeFalsy();
});
