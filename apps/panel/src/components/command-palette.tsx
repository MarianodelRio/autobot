import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Database, Plus, Search, Users } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { components } from "@/api/schema";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { qk, tenantsQueryOptions } from "@/lib/queries";
import { NAV_SECTIONS } from "./nav-sections";

type TableSummary = components["schemas"]["TableSummaryOut"];
type OverviewCache = { tenant_rows?: { slug: string; name: string }[] };

interface PaletteItem {
  id: string;
  group: "Pantallas" | "Clientes" | "Tablas";
  label: string;
  subtitle?: string;
  searchText: string;
  to: string;
  icon: typeof Search;
}

const GROUPS: PaletteItem["group"][] = ["Pantallas", "Clientes", "Tablas"];

function normalizeSearch(text: string): string {
  return text
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .toLocaleLowerCase();
}

export function CommandPalette({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (
        !(event.metaKey || event.ctrlKey) ||
        event.altKey ||
        event.key.toLowerCase() !== "k"
      ) {
        return;
      }
      if (open) {
        event.preventDefault();
        onOpenChange(false);
        return;
      }
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) {
        return;
      }
      event.preventDefault();
      onOpenChange(true);
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setActiveIndex(0);
    }
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    if (!open) return [];

    const sectionItems: PaletteItem[] = [
      ...NAV_SECTIONS.map((section) => ({
        id: `nav:${section.to}`,
        group: "Pantallas" as const,
        label: section.title,
        searchText: normalizeSearch(`${section.title} ${section.to}`),
        to: section.to,
        icon: section.icon,
      })),
      {
        id: "nav:/clientes/nuevo",
        group: "Pantallas",
        label: "Nuevo negocio",
        subtitle: "Alta de cliente",
        searchText: normalizeSearch("Nuevo negocio alta crear cliente"),
        to: "/clientes/nuevo",
        icon: Plus,
      },
    ];

    const cachedTenants = queryClient.getQueryData(
      tenantsQueryOptions().queryKey,
    );
    const cachedOverview = queryClient.getQueryData<OverviewCache>(
      qk.overview(),
    );
    const tenants: { slug: string; name: string }[] =
      cachedTenants ?? cachedOverview?.tenant_rows ?? [];

    const tenantItems: PaletteItem[] = tenants.map((tenant) => ({
      id: `tenant:${tenant.slug}`,
      group: "Clientes",
      label: tenant.name,
      subtitle: tenant.slug,
      searchText: normalizeSearch(`${tenant.name} ${tenant.slug}`),
      to: `/clientes/${tenant.slug}`,
      icon: Users,
    }));

    const cachedTables =
      queryClient.getQueryData<TableSummary[]>(qk.dataTables()) ?? [];
    const tableItems: PaletteItem[] = cachedTables.map((table) => ({
      id: `table:${table.name}`,
      group: "Tablas",
      label: table.name,
      searchText: normalizeSearch(table.name),
      to: `/datos/${table.name}`,
      icon: Database,
    }));

    return [...sectionItems, ...tenantItems, ...tableItems];
  }, [open, queryClient]);

  const filtered = useMemo(() => {
    const term = normalizeSearch(query.trim());
    if (!term) return items;
    return items.filter((item) => item.searchText.includes(term));
  }, [items, query]);

  const safeActiveIndex =
    filtered.length === 0 ? -1 : Math.min(activeIndex, filtered.length - 1);

  const selectItem = (item: PaletteItem) => {
    onOpenChange(false);
    void navigate({ to: item.to });
  };

  const handleInputKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (filtered.length === 0) {
      if (
        event.key === "ArrowDown" ||
        event.key === "ArrowUp" ||
        event.key === "Enter"
      ) {
        event.preventDefault();
      }
      return;
    }

    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((prev) => (prev + 1) % filtered.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((prev) => (prev - 1 + filtered.length) % filtered.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const target = filtered[safeActiveIndex];
      if (target) selectItem(target);
    }
  };

  const activeItem = safeActiveIndex >= 0 ? filtered[safeActiveIndex] : null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        showCloseButton={false}
        className="gap-0 overflow-hidden p-0 sm:max-w-lg"
      >
        <DialogTitle className="sr-only">Paleta de comandos</DialogTitle>
        <DialogDescription className="sr-only">
          Busca una pantalla, un cliente o una tabla para navegar directamente.
        </DialogDescription>
        <div className="flex items-center gap-2 border-b border-border px-3">
          <Search
            aria-hidden="true"
            className="size-4 shrink-0 text-muted-foreground"
          />
          <input
            type="text"
            autoFocus
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={handleInputKeyDown}
            placeholder="Ir a pantalla, cliente o tabla…"
            aria-label="Buscar en la paleta de comandos"
            aria-controls="command-palette-list"
            aria-activedescendant={
              activeItem ? `palette-item-${activeItem.id}` : undefined
            }
            className="h-11 w-full bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
          />
        </div>
        <div
          id="command-palette-list"
          role="listbox"
          aria-label="Resultados de navegación"
          className="max-h-80 overflow-y-auto p-2"
        >
          {filtered.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-muted-foreground">
              Sin resultados para «{query.trim()}»
            </p>
          ) : (
            GROUPS.map((group) => {
              const groupItems = filtered.filter(
                (item) => item.group === group,
              );
              if (groupItems.length === 0) return null;
              return (
                <div key={group} className="mb-2 last:mb-0">
                  <div className="px-2 py-1 text-xs font-medium text-muted-foreground">
                    {group}
                  </div>
                  {groupItems.map((item) => {
                    const flatIndex = filtered.indexOf(item);
                    const isSelected = flatIndex === safeActiveIndex;
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.id}
                        id={`palette-item-${item.id}`}
                        type="button"
                        role="option"
                        aria-selected={isSelected}
                        onMouseEnter={() => setActiveIndex(flatIndex)}
                        onClick={() => selectItem(item)}
                        className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm transition-colors ${
                          isSelected
                            ? "bg-accent text-accent-foreground"
                            : "text-foreground hover:bg-accent/60"
                        }`}
                      >
                        <Icon
                          aria-hidden="true"
                          className="size-4 shrink-0 text-muted-foreground"
                        />
                        <span className="truncate font-medium">
                          {item.label}
                        </span>
                        {item.subtitle && (
                          <span className="ml-auto truncate font-mono text-xs text-muted-foreground">
                            {item.subtitle}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              );
            })
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
