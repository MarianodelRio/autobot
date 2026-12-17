import {
  BookOpen,
  Database,
  LayoutDashboard,
  Plug,
  QrCode,
  ScrollText,
  Server,
  TriangleAlert,
  Users,
} from "lucide-react";

export interface NavSection {
  title: string;
  to: string;
  icon: typeof LayoutDashboard;
}

export interface NavGroup {
  label: string;
  sections: NavSection[];
}

export interface BreadcrumbItem {
  label: string;
  to?: string;
}

const RESUMEN: NavSection = {
  title: "Resumen",
  to: "/",
  icon: LayoutDashboard,
};
const CLIENTES: NavSection = {
  title: "Clientes",
  to: "/clientes",
  icon: Users,
};
const INCIDENCIAS: NavSection = {
  title: "Incidencias",
  to: "/incidencias",
  icon: TriangleAlert,
};
const DEMO: NavSection = { title: "Demo", to: "/demo", icon: QrCode };
const LOGS: NavSection = { title: "Logs", to: "/logs", icon: ScrollText };
const DATOS: NavSection = { title: "Datos", to: "/datos", icon: Database };
const MCP: NavSection = { title: "MCP", to: "/mcp", icon: Plug };
const SISTEMA: NavSection = { title: "Sistema", to: "/sistema", icon: Server };

// Agrupación visual del menú lateral.
export const NAV_GROUPS: NavGroup[] = [
  { label: "Operación", sections: [RESUMEN, CLIENTES, INCIDENCIAS, DEMO] },
  { label: "Diagnóstico", sections: [LOGS, DATOS, MCP] },
  { label: "Infraestructura", sections: [SISTEMA] },
];

// Orden plano mantenido por compatibilidad: Resumen · Clientes · Incidencias · Demo · Logs · Datos · MCP · Sistema.
export const NAV_SECTIONS: NavSection[] = NAV_GROUPS.flatMap(
  (group) => group.sections,
);

// Documentation site, served by the panel's Caddy under /docs/ (ADR-018). A plain link
// that opens in a new tab, not a route. In `make panel-dev`, Vite proxies /docs to
// `make docs` (see vite.config.ts).
export const DOCS_LINK = { title: "Docs", href: "/docs/", icon: BookOpen };

function normalizePathname(pathname: string): string {
  if (pathname.length > 1 && pathname.endsWith("/")) {
    return pathname.slice(0, -1);
  }
  return pathname;
}

function safeDecodeSegment(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

export function isSectionActive(pathname: string, to: string): boolean {
  const normalized = normalizePathname(pathname);
  if (to === "/") return normalized === "/";
  return normalized === to || normalized.startsWith(`${to}/`);
}

export function getBreadcrumbs(pathname: string): BreadcrumbItem[] {
  const normalized = normalizePathname(pathname);

  if (normalized === "/clientes/nuevo") {
    return [{ label: "Clientes", to: "/clientes" }, { label: "Nuevo negocio" }];
  }

  if (normalized.startsWith("/clientes/")) {
    const slug = safeDecodeSegment(normalized.slice("/clientes/".length));
    if (slug) {
      return [{ label: "Clientes", to: "/clientes" }, { label: slug }];
    }
  }

  if (normalized.startsWith("/datos/")) {
    const table = safeDecodeSegment(normalized.slice("/datos/".length));
    if (table) {
      return [{ label: "Datos", to: "/datos" }, { label: table }];
    }
  }

  const section = NAV_SECTIONS.find((item) => item.to === normalized);
  if (section) {
    return [{ label: section.title }];
  }

  return [];
}

export function getPageTitle(pathname: string): string {
  const breadcrumbs = getBreadcrumbs(pathname);
  if (breadcrumbs.length === 0) return "Autobot";
  return `${breadcrumbs
    .map((item) => item.label)
    .reverse()
    .join(" · ")} · Autobot`;
}
