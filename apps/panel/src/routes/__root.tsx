import type { QueryClient } from "@tanstack/react-query";
import { createRootRouteWithContext, Outlet } from "@tanstack/react-router";
import { Toaster } from "sonner";
import { NotFound } from "@/components/not-found";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ThemeProvider, useTheme } from "@/lib/theme";

export function ThemedToaster() {
  const { theme } = useTheme();
  return <Toaster richColors theme={theme} />;
}

function RootLayout() {
  return (
    <TooltipProvider>
      <Outlet />
      <ThemedToaster />
    </TooltipProvider>
  );
}

export const Route = createRootRouteWithContext<{ queryClient: QueryClient }>()(
  {
    notFoundComponent: NotFound,
    component: () => (
      <ThemeProvider>
        <RootLayout />
      </ThemeProvider>
    ),
  },
);
