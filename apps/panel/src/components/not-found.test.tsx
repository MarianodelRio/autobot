import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from "@tanstack/react-router";
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { NotFound } from "@/components/not-found";
import { Route } from "@/routes/__root";

test("an unknown path shows the Spanish not-found page, not «Not Found»", async () => {
  const root = createRootRoute({
    component: Outlet,
    notFoundComponent: Route.options.notFoundComponent,
  });
  const router = createRouter({
    routeTree: root,
    history: createMemoryHistory({ initialEntries: ["/no-existe"] }),
  });
  await router.load();
  render(<RouterProvider router={router} />);
  expect(await screen.findByText("Página no encontrada.")).toBeInTheDocument();
  expect(screen.queryByText("Not Found")).toBeNull();
  expect(Route.options.notFoundComponent).toBe(NotFound);
});
