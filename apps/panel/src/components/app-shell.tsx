import { useRouterState } from "@tanstack/react-router";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { useOverview } from "@/features/overview/use-overview";
import { CommandPalette } from "./command-palette";
import { getPageTitle } from "./nav-sections";
import { AppSidebar } from "./sidebar";
import { Topbar } from "./topbar";

export function AppShell({
  username,
  children,
}: {
  username: string;
  children: ReactNode;
}) {
  const overview = useOverview();
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  });

  useEffect(() => {
    document.title = getPageTitle(pathname);
    const main = mainRef.current;
    if (!main) return;
    if (typeof main.scrollTo === "function") {
      main.scrollTo(0, 0);
    } else {
      main.scrollTop = 0;
    }
  }, [pathname]);

  return (
    <SidebarProvider>
      <AppSidebar
        username={username}
        incidentsCount={overview.data?.incidents_open}
      />
      <SidebarInset className="min-w-0">
        <Topbar onOpenCommandPalette={() => setCommandPaletteOpen(true)} />
        <main ref={mainRef} className="flex-1 overflow-auto p-6">
          {children}
        </main>
      </SidebarInset>
      <CommandPalette
        open={commandPaletteOpen}
        onOpenChange={setCommandPaletteOpen}
      />
    </SidebarProvider>
  );
}
