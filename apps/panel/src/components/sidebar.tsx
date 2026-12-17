import { Link, useRouterState } from "@tanstack/react-router";
import { LogOut } from "lucide-react";
import {
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  Sidebar as SidebarRoot,
  useSidebar,
} from "@/components/ui/sidebar";
import { useLogout } from "@/features/auth/use-logout";
import { DOCS_LINK, isSectionActive, NAV_GROUPS } from "./nav-sections";

export function AppSidebar({
  username,
  incidentsCount,
}: {
  username: string;
  incidentsCount?: number;
}) {
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  });
  const { setOpenMobile } = useSidebar();
  const logout = useLogout();
  const closeMobile = () => setOpenMobile(false);

  return (
    <SidebarRoot collapsible="icon">
      <SidebarHeader>
        <span className="truncate px-2 text-sm font-semibold group-data-[collapsible=icon]:hidden">
          Autobot
        </span>
      </SidebarHeader>
      <SidebarContent>
        {NAV_GROUPS.map((group) => (
          <SidebarGroup key={group.label}>
            <SidebarGroupLabel>{group.label}</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                {group.sections.map((section) => (
                  <SidebarMenuItem key={section.to}>
                    <SidebarMenuButton
                      asChild
                      isActive={isSectionActive(pathname, section.to)}
                      tooltip={section.title}
                    >
                      <Link to={section.to} onClick={closeMobile}>
                        <section.icon />
                        <span>{section.title}</span>
                      </Link>
                    </SidebarMenuButton>
                    {section.title === "Incidencias" && !!incidentsCount && (
                      <SidebarMenuBadge>{incidentsCount}</SidebarMenuBadge>
                    )}
                  </SidebarMenuItem>
                ))}
                {group.label === "Infraestructura" && (
                  <SidebarMenuItem>
                    <SidebarMenuButton asChild tooltip={DOCS_LINK.title}>
                      <a
                        href={DOCS_LINK.href}
                        target="_blank"
                        rel="noopener"
                        onClick={closeMobile}
                      >
                        <DOCS_LINK.icon />
                        <span>{DOCS_LINK.title}</span>
                      </a>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                )}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        ))}
      </SidebarContent>
      <SidebarFooter>
        <SidebarMenu>
          <SidebarMenuItem className="group-data-[collapsible=icon]:hidden">
            <span className="block truncate px-2 text-sm text-muted-foreground">
              {username}
            </span>
          </SidebarMenuItem>
          <SidebarMenuItem>
            <SidebarMenuButton
              tooltip="Salir"
              onClick={() => {
                closeMobile();
                logout.mutate();
              }}
            >
              <LogOut />
              <span>Salir</span>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarFooter>
    </SidebarRoot>
  );
}
