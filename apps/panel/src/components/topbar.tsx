import { useQueryClient } from "@tanstack/react-query";
import { Link, useRouterState } from "@tanstack/react-router";
import { ChevronRight, RefreshCw, Search } from "lucide-react";
import { Fragment, useState } from "react";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { getBreadcrumbs } from "./nav-sections";

const RELOAD_HINT =
  "Recarga los datos de esta pantalla; los resultados de «Comprobar» se conservan mientras no cambie la configuración";

/** Refetches everything on screen. The results of «Comprobar» are kept apart from
 * the queries (lib/setup-checks.ts), so they survive while the configuration is the
 * same. Unsaved edits live in component state, never in the query cache: they
 * survive too. It spins only for a reload the person asked for, not for the 30 s
 * background refreshes. */
export function ReloadButton() {
  const client = useQueryClient();
  const [manual, setManual] = useState(false);
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        aria-describedby="reload-hint"
        aria-busy={manual}
        title={RELOAD_HINT}
        onClick={() => {
          setManual(true);
          void client
            .invalidateQueries({ refetchType: "active" })
            .finally(() => setManual(false));
        }}
      >
        <RefreshCw
          aria-hidden="true"
          data-fetching={manual}
          className={manual ? "animate-spin" : undefined}
        />
        Recargar
      </Button>
      <span id="reload-hint" className="sr-only">
        {RELOAD_HINT}
      </span>
    </>
  );
}

export function Topbar({
  onOpenCommandPalette,
}: {
  onOpenCommandPalette?: () => void;
}) {
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  });
  const breadcrumbs = getBreadcrumbs(pathname);

  return (
    <header className="flex h-14 items-center gap-2 border-b border-border px-4">
      <SidebarTrigger />
      <nav aria-label="Ruta de navegación" className="min-w-0">
        <ol className="flex items-center gap-1.5 truncate text-sm text-muted-foreground">
          {breadcrumbs.map((crumb, index) => {
            const isLast = index === breadcrumbs.length - 1;
            return (
              <Fragment key={`${crumb.label}-${crumb.to ?? index}`}>
                {index > 0 && (
                  <li aria-hidden="true" className="shrink-0">
                    <ChevronRight className="size-3.5" />
                  </li>
                )}
                <li className="min-w-0 truncate">
                  {crumb.to && !isLast ? (
                    <Link
                      to={crumb.to}
                      className="transition-colors hover:text-foreground"
                    >
                      {crumb.label}
                    </Link>
                  ) : (
                    <span
                      aria-current={isLast ? "page" : undefined}
                      className="font-medium text-foreground"
                    >
                      {crumb.label}
                    </span>
                  )}
                </li>
              </Fragment>
            );
          })}
        </ol>
      </nav>
      <div className="ml-auto flex items-center gap-1">
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-label="Abrir paleta de comandos"
          className="gap-2 text-muted-foreground"
          onClick={onOpenCommandPalette}
        >
          <Search aria-hidden="true" className="size-3.5" />
          <span className="hidden sm:inline">Buscar…</span>
          <kbd className="rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-[10px] leading-none text-muted-foreground">
            ⌘K
          </kbd>
        </Button>
        <ThemeToggle />
        <ReloadButton />
      </div>
    </header>
  );
}
