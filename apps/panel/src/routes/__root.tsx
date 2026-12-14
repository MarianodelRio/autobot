import type { QueryClient } from "@tanstack/react-query";
import { createRootRouteWithContext, Outlet } from "@tanstack/react-router";
import { Toaster } from "sonner";
import { NotFound } from "@/components/not-found";
import { TooltipProvider } from "@/components/ui/tooltip";

export const Route = createRootRouteWithContext<{ queryClient: QueryClient }>()(
  {
    notFoundComponent: NotFound,
    component: () => (
      <TooltipProvider>
        <Outlet />
        <Toaster richColors theme="dark" />
      </TooltipProvider>
    ),
  },
);
