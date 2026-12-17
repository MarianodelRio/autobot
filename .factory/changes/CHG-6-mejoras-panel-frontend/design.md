# CHG-6 — Mejoras estéticas, de navegación y funcionales del panel frontend

## Context
El panel interno (`apps/panel/`, React 19, TypeScript, Tailwind v4, shadcn/Radix, TanStack Router/Query, Recharts, CodeMirror) tiene una base arquitectónica sólida (tipado desde OpenAPI, refresco resiliente con `QueryState` + `RefreshWarning`, borrador normalizado en configuración con `use-config-draft.ts` y exportación CSV segura), pero una auditoría completa del código revela oportunidades claras de mejora visual, de navegación y de ergonomía para el operador:

- **Superficies, tema y controles base**: `apps/panel/src/styles/globals.css:11-54` define un único tema oscuro y asigna el mismo color (`#18181b`) a `--card` y `--muted`, haciendo que la pista vacía de `Meter` (`src/components/meter.tsx:31`) desaparezca dentro de una tarjeta y que `Dialog`/`AlertDialog`/`Sheet` (`src/components/ui/dialog.tsx:64`, `alert-dialog.tsx:59`, `sheet.tsx:60`) usen `bg-background` (`#09090b`, más oscuro que las tarjetas detrás). `Button` (`src/components/ui/button.tsx:12-13`) carece de prop `loading` e ignora `--destructive-foreground`; `ConfirmDialog` (`src/components/confirm-dialog.tsx`) no soporta variante destructiva; `CopyButton` (`src/components/copy-button.tsx`) usa un `<button>` artesanal con el símbolo `⧉` sin `focus-visible:ring`; `StatusBadge` (`src/components/status-badge.tsx:21`) pinta `info` con `bg-status-ok` en vez de `bg-status-notice`; `QueryState` (`src/components/query-state.tsx:36-38`) no admite esqueletos; `JsonDiff` (`src/components/json-diff.tsx:50-57`) no usa monoespaciado ni prefijos `-/+`; `Dialog`/`Sheet` dejan textos `"Close"` en inglés; `CodeEditorInner` (`src/components/code-editor-inner.tsx:24`) y `<Toaster>` (`src/routes/__root.tsx:13`) fijan `theme="dark"`.
- **Navegación y shell**: `AppSidebar` (`src/components/sidebar.tsx:37`) y `Topbar` (`src/components/topbar.tsx:55`) comparan `pathname === section.to`, por lo que en rutas hijas (`/clientes/$slug`, `/clientes/nuevo`, `/datos/$table`) se pierde el estado activo y el título de la barra superior queda vacío. El drawer móvil no se cierra al navegar (`sidebar.tsx:38`), `SidebarProvider` (`src/components/ui/sidebar.tsx:71`) guarda la cookie `sidebar_state` pero nunca la lee al inicializar, no existe paleta de comandos (`⌘K`), `document.title` es estático (`Autobot` en `index.html:7`), el scroll de `<main>` (`src/components/app-shell.tsx:24`) no se reinicia al cambiar de ruta y el manejador de 401 (`src/main.tsx:20`, `src/routes/_app.tsx:11`) descarta `location.search`.
- **Operación diaria**: `FlowCard` (`src/features/system/flow-card.tsx:45-64`) muestra tres cifras sueltas sin esquema visual ni alerta cuando `failed_1h > 0`. En `system-page.tsx:128-164`, la gráfica mezcla porcentajes (0–100 %) y `load1` en un único eje Y, y la sección Backup (`system-page.tsx:245`) usa emojis (`🔴`/`🟢`) en vez de `StatusDot`. `overview-page.tsx:217-242` muestra «Últimas incidencias» sin enlazar a `/incidencias` y la tabla completa de clientes desplaza Sistema e Incidencias bajo el scroll. `incident-card.tsx` carece de borde lateral por severidad y `incidents-page.tsx:15` no tiene filtros en URL. En `demo-invites-page.tsx:163-213`, el QR se abre dentro de la celda de la tabla, no se ofrece al crear una invitación y falta filtro «Solo activas».
- **Clientes, configuración y alta**: `tenants-table.tsx` no permite ordenar columnas ni muestra `slug`; `list-page.tsx:19-21` guarda filtros en `useState` sin contador ni botón limpiar; `detail-page.tsx:178` no enlaza a `/logs?tenant=$slug` ni filtra `/incidencias?tenant=$slug`. En `config/editor.tsx:582-586`, la barra de guardado usa `fixed inset-x-0 bottom-0` invadiendo el sidebar; `history-section.tsx:149-162` usa `window.confirm` nativo; `services-field.tsx` carece de `aria-label` accesibles. En `onboarding-page.tsx:283-294,584`, la comprobación de `slug` no tiene debounce y el botón deshabilitado no explica qué falta.
- **Diagnóstico y auth**: `query-console.tsx` solo guarda la última consulta (sin historial ni snippets), no fija `<thead>`, trunca/vuelca celdas largas o JSON sin visor y sobrescribe el editor al pulsar «Insertar SELECT» sin confirmar. `technical-tab.tsx` carece de cabecera de columnas, segundos en la hora, indicador de rango activo, botón limpiar y sincronización de inputs con cambios de URL. En `reauth-dialog.tsx:70-76` falta `autoFocus` y `maxLength` es `8` frente a `6` en `login-page.tsx:91`; `login-page.tsx` no tiene toggle de contraseña ni `role="alert"` en el error global.

## Goal and scope
Mejorar integralmente la experiencia visual, de navegación y operativa de `apps/panel/` sin alterar el backend, la API OpenAPI ni el modelo de datos.

**Dentro del alcance (`apps/panel/`):**
1. Tema claro y oscuro con conmutador en la barra superior, persistencia en `localStorage`, script anti-FOUC (oscuro por defecto) y adaptación de superficies, tokens, CodeMirror y Sonner; pulido de componentes UI compartidos (`Button`, `ConfirmDialog`, `CopyButton`, `StatusBadge`, `Meter`, `QueryState`, `EmptyState`, `ErrorState`, `TenantSelect`, `JsonDiff`, `Dialog`/`Sheet`).
2. Navegación y ergonomía global: coincidencia por prefijo en sidebar, breadcrumbs clicables en topbar, sidebar agrupado con cierre en móvil y persistencia de estado colapsado (`collapsible="icon"`), paleta de comandos (`⌘K`/`Ctrl+K`), `document.title` dinámico, reset de scroll en `<main>` y preservación de `search` en redirecciones 401.
3. Pantallas de operación: esquema visual de pipeline en `FlowCard`, gráfica de Sistema con doble eje Y y líneas de umbral 70/85 %, tooltips temáticos, `StatusDot` en Backup, Resumen más escaneable con enlaces a incidencias, borde por severidad y filtros en URL en Incidencias, modal QR con descarga y filtro «Solo activas» en Demo.
4. Pantallas de Clientes y Alta: tabla ordenable con `slug`, contador, reset y filtros en URL; accesos directos a `/logs` e `/incidencias` desde la ficha; barra de guardado `sticky bottom-0`, acceso más directo a Historial/YAML, `ConfirmDialog` en lugar de `window.confirm` y accesibilidad en `ServicesField`; debounce de `slug` y lista de requisitos pendientes en Alta.
5. Diagnóstico y Auth: historial local y snippets en Consola SQL, `<thead>` sticky, visor de celdas largas/JSON y confirmación antes de sobrescribir; cabecera, segundos, rango activo, limpiar filtros y sincronización con URL en Logs técnicos; mejoras de ergonomía y accesibilidad en Login y `ReauthDialog`.

**Fuera del alcance:**
- Cambios en `apps/backend/`, `openapi.json`, `schema.d.ts` o `docs/referencia/api-panel.md`.
- Nuevos endpoints, cambios en permisos/seguridad o rediseño de flujos de negocio de los packs.
- Cambios en infraestructura o despliegue (`deploy/`, `Dockerfile`, `Caddyfile`).

## Acceptance criteria
- AC-01: Given la carga inicial del panel sin preferencia guardada, when se renderiza la app y el operador pulsa el botón de tema, then arranca en tema oscuro (`.dark` en `<html>`), alterna a tema claro quitando `.dark`, persiste la elección en `localStorage` y sincroniza tanto `CodeEditorInner` (`theme="light"|"dark"`) como `<Toaster>` — verified by: `pnpm -C apps/panel test src/lib/theme.test.tsx src/components/theme-toggle.test.tsx src/components/code-editor.test.tsx`
- AC-02: Given los componentes UI base actualizados, when se usan `Button` (`loading` y `destructive`), `ConfirmDialog` (`variant="destructive"`), `CopyButton` (con iconos Lucide y fallo controlado de portapapeles), `StatusBadge` (`info` con color `notice` y tinte de fondo), `Meter`, `QueryState` (`loadingFallback`), `JsonDiff` (monoespaciado `-/+`) y `Dialog`/`Sheet` (botón `"Cerrar"`), then cada componente cumple su contrato visual y accesible — verified by: `pnpm -C apps/panel test src/components/copy-button.test.tsx src/components/confirm-dialog.test.tsx src/components/status-badge.test.tsx src/components/meter.test.tsx src/components/query-state.test.tsx src/components/json-diff.test.tsx src/components/ui/button.test.tsx src/components/ui/dialog-sheet.test.tsx`
- AC-03: Given el panel abierto en navegador real, when se recorren las pantallas principales en tema oscuro y tema claro, then existe separación visual clara entre fondo, tarjetas, pistas de `Meter`, modales/sheets y controles de formulario sin texto ilegible — verified by: manual
- AC-04: Given el operador navegando a rutas hijas (`/clientes/$slug`, `/clientes/nuevo`, `/datos/$table`), when se renderiza el shell, then el sidebar mantiene activa la sección padre, la topbar muestra breadcrumbs clicables, `document.title` refleja la ruta, `<main>` reinicia su scroll al cambiar de `pathname`, el drawer móvil se cierra al pulsar un enlace y la cookie `sidebar_state` se respeta al iniciar — verified by: `pnpm -C apps/panel test src/components/topbar.test.tsx src/components/sidebar.test.tsx src/routes/_app.test.tsx`
- AC-05: Given el operador en cualquier pantalla autenticada, when pulsa `⌘K`/`Ctrl+K` (o el botón de búsqueda de la topbar) y filtra por pantalla, cliente o tabla, then puede navegar con teclado o clic al destino elegido; además, ante un 401 en una URL con query params, la redirección a `/login` conserva `pathname + search` — verified by: `pnpm -C apps/panel test src/components/command-palette.test.tsx src/routes/_app.test.tsx`
- AC-06: Given la pantalla Sistema y la pantalla Resumen, when se muestran datos de flujo, métricas de máquina, backups e incidencias recientes, then `FlowCard` renderiza el esquema visual `Recibidos → Respondidos / Fallos` resaltando `failed_1h > 0`, la gráfica de Sistema separa el eje Y de `load1` respecto a porcentajes con líneas de referencia 70/85 %, Backup usa `StatusDot` en lugar de emojis y Resumen enlaza «Últimas incidencias» a `/incidencias` — verified by: `pnpm -C apps/panel test src/features/system/system-page.test.tsx src/features/overview/overview-page.test.tsx`
- AC-07: Given la pantalla Incidencias y la pantalla Demo, when el operador filtra incidencias por severidad/cliente (reflejado en la URL), ve tarjetas con borde por severidad, o crea/consulta una invitación de demo, then los filtros de incidencias funcionan y persisten en URL, las acciones destructivas usan `ConfirmDialog` destructivo y Demo muestra el enlace/QR en un diálogo con `CopyButton`, descarga y filtro «Solo activas» — verified by: `pnpm -C apps/panel test src/features/incidents/incidents-page.test.tsx src/features/demo-invites/demo-invites-page.test.tsx`
- AC-08: Given la lista y ficha de Clientes, el editor de configuración y el Alta de negocio, when el operador ordena o filtra clientes (en URL, con contador y botón limpiar), navega a logs/incidencias desde la ficha, edita configuración o da de alta un negocio, then la barra de guardado es `sticky bottom-0`, Historial usa `ConfirmDialog` en vez de `window.confirm`, `ServicesField` tiene etiquetas accesibles, y Alta aplica debounce al `slug` y muestra requisitos pendientes si el botón está deshabilitado — verified by: `pnpm -C apps/panel test src/features/tenants/list-page.test.tsx src/features/tenants/tenants-table.test.tsx src/features/tenants/detail-page.test.tsx src/features/tenants/config/config.test.tsx src/features/tenants/config/history-section.test.tsx src/features/tenants/config/services-field.test.tsx src/features/onboarding/onboarding-page.test.tsx`
- AC-09: Given la Consola SQL, los Logs técnicos y las pantallas de Auth (`login` y `reauth-dialog`), when el operador ejecuta consultas, inspecciona resultados o logs, o inicia/reautentica sesión, then la Consola SQL guarda historial local y ofrece snippets, `<thead>` sticky, visor de celdas largas/JSON y confirmación antes de sobrescribir contenido modificado (sin bloquear el estado inicial `"SELECT 1"`); Logs técnicos muestra cabecera, segundos, rango activo, botón limpiar y sincronización con URL; y Auth ofrece `autoFocus` en TOTP, `maxLength={6}`, `role="alert"` en error global y toggle de contraseña — verified by: `pnpm -C apps/panel test src/features/data/query-console.test.tsx src/routes/_app/datos.test.tsx src/features/logs/technical-tab.test.tsx src/lib/format.test.ts src/features/auth/login-page.test.tsx src/features/auth/reauth-dialog.test.tsx`

## Approach
Se mantiene el stack existente sin añadir dependencias nuevas salvo que una utilidad mínima sea estrictamente necesaria (todo lo previsto se cubre con Tailwind v4, Radix, `lucide-react`, Recharts y CodeMirror ya instalados en `apps/panel/package.json`):

1. **Tema claro/oscuro propio y ligero**: definir variables CSS de tema claro en `:root` y de tema oscuro en `.dark` dentro de `src/styles/globals.css`, manteniendo el tema oscuro como valor por defecto (`localStorage` clave `autobot_panel_theme` con valores `"dark" | "light"`). Un pequeño `<script>` inline en `index.html` aplica/quita `.dark` antes del primer pintado para evitar parpadeo (FOUC). Un módulo `src/lib/theme.ts` (`ThemeProvider` + `useTheme()`) gestiona el estado reactivo para el botón de la topbar, `CodeEditorInner` y `<Toaster>`.
   - *Alternativa descartada*: `next-themes` (añade dependencia orientada a SSR/Next cuando el panel es una SPA estática Vite).
2. **Separación estricta de alcances por tarea**: `CHG-6.1` establece los tokens, el tema y las extensiones de componentes compartidos; a partir de ahí, `CHG-6.2`, `CHG-6.3` y `CHG-6.5` corren en paralelo sobre ficheros disjuntos, y `CHG-6.4` depende de `CHG-6.1` y `CHG-6.3` para enlazar de forma tipada a `/incidencias` con el `validateSearch` definido en `CHG-6.3`.
3. **Respeto a decisiones existentes**: se respetan ADR-008 (panel interno), ADR-027 (alta y configuración en una pestaña con borrador único normalizado), ADR-030 (recarga de configuración) y ADR-031 (bandeja de incidencias), además de las convenciones de `docs/desarrollo/panel.md` (no podar exports en `components/ui/`, usar `<Link>` de TanStack Router, claves en `qk.*`, no romper `RefreshWarning`). No hace falta un ADR nuevo porque no cambia la arquitectura del panel.

## Constraints
- C-01: Ninguna tarea modifica ficheros fuera de `apps/panel/` (ni backend, ni `openapi.json`, ni `schema.d.ts`).
- C-02: Todos los textos visibles, `aria-label`, placeholders y títulos de página nuevos van en español.
- C-03: No se podan exports sin uso en `apps/panel/src/components/ui/` (convención shadcn en `docs/desarrollo/panel.md`).
- C-04: Todos los enlaces internos entre pantallas del panel usan `<Link>` de TanStack Router (o `AppLink` si la ruta llega como texto); nunca `<a href>` para rutas internas.
- C-05: `QueryState` y `RefreshWarning` siguen conservando los datos previos y los formularios montados cuando falla un refetch en segundo plano.

## Backward compatibility and rollback
- **Compatibilidad**: no cambia ningún formato persistido en base de datos ni ningún contrato HTTP. Las nuevas claves de `localStorage` (`autobot_panel_theme`, historial de consultas SQL) tienen carga tolerante (fallback seguro si `localStorage` no está disponible o contiene JSON inválido) y arrancan con comportamiento compatible (tema oscuro por defecto). Los parámetros `search` nuevos en `/clientes` e `/incidencias` son opcionales, de modo que los enlaces antiguos siguen funcionando intactos.
- **Rollback**: basta con revertir los commits/PRs del cambio en `apps/panel/` y reconstruir la imagen del contenedor `panel`. No hay migraciones ni limpieza de estado en servidor.

## Implementation notes

### Contratos entre `CHG-6.1` y las tareas paralelas (`CHG-6.2`..`CHG-6.5`)
Para que `CHG-6.2`..`CHG-6.5` no tengan ambigüedades al apoyarse en `CHG-6.1`:
- `src/lib/theme.ts`: exporta `Theme = "dark" | "light"`, `ThemeProvider`, `useTheme(): { theme: Theme; setTheme: (t: Theme) => void; toggleTheme: () => void }` y `THEME_STORAGE_KEY = "autobot_panel_theme"`. Por defecto devuelve `"dark"`. En jsdom/tests sin `ThemeProvider`, `useTheme()` devuelve un fallback seguro (`theme: "dark"`, setters no-op) para no romper tests aislados de componentes.
- `src/components/theme-toggle.tsx`: exporta `ThemeToggle`, botón `variant="ghost" size="icon-sm"` con iconos `Sun`/`Moon` de `lucide-react` y `aria-label` claro en español («Cambiar a tema claro» / «Cambiar a tema oscuro»).
- `src/components/ui/button.tsx`: añade `loading?: boolean` a `Button` (muestra `Loader2` con `animate-spin`, pone `disabled={disabled || loading}` y `aria-busy={loading || undefined}`); corrige variante `destructive` para usar `bg-destructive text-destructive-foreground hover:bg-destructive/90` con buen contraste en ambos temas.
- `src/components/confirm-dialog.tsx`: añade `variant?: "default" | "destructive"` (por defecto `"default"`) aplicado al botón de confirmación.
- `src/components/query-state.tsx`: añade `loadingFallback?: ReactNode`; cuando se omite mantiene el comportamiento actual para no romper tests existentes.
- `src/components/copy-button.tsx`: mantiene la firma `{ value: string; label?: string; className?: string }`, usa `<Button variant="ghost" size="icon-xs">`, iconos `Copy`/`Check` de `lucide-react` con estado temporal «Copiado» y `try/catch` sobre `navigator.clipboard.writeText`.
- `src/components/status-badge.tsx`: añade tinte suave por nivel (`bg-status-*/10 border-status-*/30`) y corrige `info` para usar `--status-notice`.
- `src/components/code-editor-inner.tsx`: lee `useTheme()` y pasa `theme={theme}` a `<CodeMirror>`.
- `src/routes/__root.tsx`: envuelve con `<ThemeProvider>` y sincroniza `<Toaster richColors theme={theme} />`.

### Puntos de atención por tarea
- **`CHG-6.2` (Shell y navegación)**:
  - `src/components/nav-sections.ts`: añade agrupación visual (`Operación`, `Diagnóstico`, `Plataforma`) manteniendo `NAV_SECTIONS` exportado para compatibilidad con tests/consumidores.
  - `src/components/sidebar.tsx`: coincidencia activa por prefijo (`section.to === "/" ? pathname === "/" : pathname === section.to || pathname.startsWith(`${section.to}/`)`), `setOpenMobile(false)` al pulsar un enlace, y `collapsible="icon"` con tooltips de etiqueta. En `src/components/ui/sidebar.tsx`, leer la cookie `sidebar_state` al inicializar `open` si no se pasa `openProp` y traducir los literales residuales en inglés (`"Sidebar"`, `"Displays the mobile sidebar."`, `"Toggle Sidebar"`).
  - `src/components/topbar.tsx`: reemplazar el título plano por breadcrumbs clicables (`Clientes / {slug}`, `Clientes / Nuevo negocio`, `Datos / {table}`), botón que abre la paleta `⌘K` (mostrando atajo `⌘K`) y `<ThemeToggle />` junto a `<ReloadButton />`.
  - `src/components/command-palette.tsx`: diálogo accesible con `Dialog`, atajo global `⌘K`/`Ctrl+K` (ignorando si hay otro diálogo abierto o se edita en un campo cuando no se usa el modificador), búsqueda instantánea sobre secciones de navegación, clientes en caché (`tenantsQueryOptions()`) y tablas en caché (`qk.dataTables()`), navegación por flechas + Enter.
  - `src/components/app-shell.tsx`: actualiza `document.title` según la ruta actual (`<Título> · Autobot`) y reinicia `mainRef.current.scrollTo(0, 0)` al cambiar `pathname`.
  - `src/main.tsx` y `src/routes/_app.tsx`: pasar `location.pathname + location.searchStr` (en TanStack Router `location.search` es un objeto; evitar bucles a `/login`) en `redirect`.
- **`CHG-6.3` (Operación: Resumen, Sistema, Incidencias, Demo)**:
  - `src/features/system/flow-card.tsx`: esquema visual horizontal (adaptable en móvil) con 3 nodos conectados por flechas (`Recibidos` → `Respondidos` y bifurcación a `Fallos`), mostrando tasa de respuesta (%) y estilo de alerta (`--status-critical`) cuando `failed_1h > 0`.
  - `src/features/system/system-page.tsx`: `LineChart` con `yAxisId="pct"` (0–100 %) para CPU/RAM/Disco y `yAxisId="load"` a la derecha para `load1`, `ReferenceLine` en 70 y 85, tooltip estilizado con tokens CSS (`var(--card)`, `var(--border)`, `var(--foreground)`) y `StatusDot` en lugar de emojis `🔴`/`🟢` en Backup.
  - `src/features/overview/overview-page.tsx`: tooltip temático en `BarChart`, enlaces clicables desde «Últimas incidencias» hacia `/incidencias`, y situar las tarjetas de Sistema e Incidencias por encima de la tabla de clientes (limitando la vista previa de clientes a los 8 primeros con enlace «Ver todos en Clientes» si hay más) para que las alertas sean visibles sin scroll.
  - `src/features/incidents/`: añadir `validateSearch` en `src/routes/_app/incidencias.tsx` (`severity`, `tenant`), barra de filtros rápidos en `incidents-page.tsx`, borde izquierdo de color por severidad en `incident-card.tsx`, y `variant="destructive"` en los `ConfirmDialog` de acciones destructivas (`case-items.tsx`, `incident-card.tsx`).
  - `src/features/demo-invites/demo-invites-page.tsx`: mover QR + enlace a un `Dialog` con `CopyButton` y botón «Descargar QR» (reutilizando `downloadBlob` de `src/lib/download.ts`), abrir el diálogo automáticamente al crear una invitación nueva, añadir toggle «Solo activas» y `variant="destructive"` al confirmar revocación.
- **`CHG-6.4` (Clientes, configuración y alta)**:
  - `src/routes/_app/clientes/index.tsx` + `src/features/tenants/list-page.tsx`: migrar filtros (`q`, `pack`, `status`, `sort`, `dir`) a `validateSearch`, añadir contador `X de Y clientes` y botón «Limpiar filtros».
  - `src/features/tenants/tenants-table.tsx`: cabeceras ordenables (nombre, salud, mensajes, coste, última actividad) con `aria-sort` mediante props opcionales (`sort`, `dir`, `onSort`) para no romper el uso en `overview-page.tsx`, y `slug` en `font-mono text-xs text-muted-foreground` bajo el nombre.
  - `src/features/tenants/detail-page.tsx` y `detail-page.test.tsx`: enlaces rápidos `<Link>` a `/logs` (`search={{ tenant: slug }}`) y a `/incidencias` (`search={{ tenant: slug }}`); migrar `detail-page.test.tsx` a `renderWithRouter` para soportar `<Link>` en todos los casos.
  - `src/features/tenants/config/editor.tsx`: cambiar la barra de guardado de `fixed inset-x-0 bottom-0` a `sticky bottom-0` dentro del contenedor del editor; añadir accesos rápidos en la cabecera de la pestaña hacia Historial y vista YAML; permitir volver al formulario desde YAML con error de sintaxis revirtiendo el texto YAML al último `draft` válido (limpiando `yamlError` en `use-config-draft.ts`). Mantener intacta la lógica de `withoutUntouchedDefaults`.
  - `src/features/tenants/config/history-section.tsx`: sustituir los dos `window.confirm` nativos por `ConfirmDialog` (con `variant="destructive"` al restaurar).
  - `src/features/tenants/config/services-field.tsx`: añadir `aria-label` descriptivos a los inputs de cada fila de servicio y mostrar errores por fila de forma accesible.
  - `src/features/onboarding/onboarding-page.tsx`: aplicar `useDebouncedCallback` (o estado debounced de 300 ms) antes de consultar disponibilidad de `slug`, y renderizar junto al botón deshabilitado una lista corta de requisitos pendientes.
- **`CHG-6.5` (Consola SQL, Logs técnicos y Auth)**:
  - `src/features/data/query-console.tsx`, `data-page.tsx` y `table-info-dialog.tsx`: persistir historial de las últimas 15 consultas ejecutadas en `localStorage` (`autobot_panel_sql_history`), selector de snippets de solo lectura útiles (sin datos reales ni tablas sensibles), `thead` sticky en resultados, diálogo/visor para celdas con JSON o texto > 120 caracteres (con formateo pretty-print si es JSON válido y `CopyButton`), y `ConfirmDialog` en `data-page.tsx` antes de sobrescribir el editor desde «Insertar SELECT» únicamente si el texto actual difiere del estado inicial por defecto (`""` o `"SELECT 1"`), preservando `src/routes/_app/datos.test.tsx`.
  - `src/features/logs/technical-tab.tsx` y `src/lib/format.ts`: añadir helper `formatDateTimeSeconds` (para no alterar `formatDateTime` donde otros tests esperan `HH:MM`), añadir cabecera de columnas en el listado virtualizado, marcar visualmente el rango rápido activo, añadir botón «Limpiar filtros» y sincronizar `serviceText`/`queryText` cuando cambien `filters` desde la URL.
  - `src/features/auth/login-page.tsx` y `reauth-dialog.tsx`: `role="alert"` en el error global del login, botón toggle mostrar/ocultar contraseña con `aria-label` y `aria-pressed`, `autoFocus` y `maxLength={6}` uniforme en el input TOTP de `ReauthDialog`.

## Tasks
```yaml
- id: CHG-6.1
  title: Tema claro/oscuro, superficies y componentes UI base
  depends_on: []
  complexity: normal
  review: true
  scope:
    - "apps/panel/index.html"
    - "apps/panel/src/styles/globals.css"
    - "apps/panel/src/lib/theme.ts"
    - "apps/panel/src/lib/theme.test.tsx"
    - "apps/panel/src/routes/__root.tsx"
    - "apps/panel/src/components/theme-toggle.tsx"
    - "apps/panel/src/components/theme-toggle.test.tsx"
    - "apps/panel/src/components/ui/button.tsx"
    - "apps/panel/src/components/ui/button.test.tsx"
    - "apps/panel/src/components/ui/dialog.tsx"
    - "apps/panel/src/components/ui/dialog-sheet.test.tsx"
    - "apps/panel/src/components/ui/alert-dialog.tsx"
    - "apps/panel/src/components/ui/sheet.tsx"
    - "apps/panel/src/components/ui/tabs.tsx"
    - "apps/panel/src/components/confirm-dialog.tsx"
    - "apps/panel/src/components/confirm-dialog.test.tsx"
    - "apps/panel/src/components/copy-button.tsx"
    - "apps/panel/src/components/copy-button.test.tsx"
    - "apps/panel/src/components/status-badge.tsx"
    - "apps/panel/src/components/status-badge.test.tsx"
    - "apps/panel/src/components/meter.tsx"
    - "apps/panel/src/components/meter.test.tsx"
    - "apps/panel/src/components/query-state.tsx"
    - "apps/panel/src/components/query-state.test.tsx"
    - "apps/panel/src/components/empty-state.tsx"
    - "apps/panel/src/components/error-state.tsx"
    - "apps/panel/src/components/tenant-select.tsx"
    - "apps/panel/src/components/json-diff.tsx"
    - "apps/panel/src/components/json-diff.test.tsx"
    - "apps/panel/src/components/code-editor-inner.tsx"
    - "apps/panel/src/components/code-editor.test.tsx"
  verification:
    theme: "pnpm -C apps/panel test src/lib/theme.test.tsx src/components/theme-toggle.test.tsx src/components/code-editor.test.tsx"
    components: "pnpm -C apps/panel test src/components/copy-button.test.tsx src/components/confirm-dialog.test.tsx src/components/status-badge.test.tsx src/components/meter.test.tsx src/components/query-state.test.tsx src/components/json-diff.test.tsx src/components/ui/button.test.tsx src/components/ui/dialog-sheet.test.tsx"
  acceptance:
    AC-01: {verification: theme}
    AC-02: {verification: components}
    AC-03: manual

- id: CHG-6.2
  title: Navegación, breadcrumbs, paleta de comandos y ergonomía del shell
  depends_on: [CHG-6.1]
  complexity: normal
  review: true
  scope:
    - "apps/panel/src/components/app-shell.tsx"
    - "apps/panel/src/components/nav-sections.ts"
    - "apps/panel/src/components/sidebar.tsx"
    - "apps/panel/src/components/sidebar.test.tsx"
    - "apps/panel/src/components/topbar.tsx"
    - "apps/panel/src/components/topbar.test.tsx"
    - "apps/panel/src/components/command-palette.tsx"
    - "apps/panel/src/components/command-palette.test.tsx"
    - "apps/panel/src/components/ui/sidebar.tsx"
    - "apps/panel/src/main.tsx"
    - "apps/panel/src/routes/_app.tsx"
    - "apps/panel/src/routes/_app.test.tsx"
  verification:
    nav: "pnpm -C apps/panel test src/components/topbar.test.tsx src/components/sidebar.test.tsx src/components/command-palette.test.tsx src/routes/_app.test.tsx"
  acceptance:
    AC-04: {verification: nav}
    AC-05: {verification: nav}

- id: CHG-6.3
  title: Esquemas visuales, gráficas y pantallas de operación
  depends_on: [CHG-6.1]
  complexity: normal
  review: true
  scope:
    - "apps/panel/src/features/system/**"
    - "apps/panel/src/features/overview/**"
    - "apps/panel/src/features/incidents/**"
    - "apps/panel/src/features/demo-invites/**"
    - "apps/panel/src/routes/_app/incidencias.tsx"
  verification:
    ops: "pnpm -C apps/panel test src/features/system/system-page.test.tsx src/features/overview/overview-page.test.tsx src/features/incidents/incidents-page.test.tsx src/features/demo-invites/demo-invites-page.test.tsx"
  acceptance:
    AC-06: {verification: ops}
    AC-07: {verification: ops}

- id: CHG-6.4
  title: Clientes, editor de configuración y alta de negocio
  depends_on: [CHG-6.1, CHG-6.3]
  complexity: normal
  review: true
  scope:
    - "apps/panel/src/features/tenants/**"
    - "apps/panel/src/features/onboarding/**"
    - "apps/panel/src/routes/_app/clientes/index.tsx"
  verification:
    tenants: "pnpm -C apps/panel test src/features/tenants/list-page.test.tsx src/features/tenants/tenants-table.test.tsx src/features/tenants/detail-page.test.tsx src/features/tenants/config/config.test.tsx src/features/tenants/config/history-section.test.tsx src/features/tenants/config/services-field.test.tsx src/features/onboarding/onboarding-page.test.tsx"
  acceptance:
    AC-08: {verification: tenants}

- id: CHG-6.5
  title: Consola SQL, Logs técnicos y Auth
  depends_on: [CHG-6.1]
  complexity: normal
  review: true
  scope:
    - "apps/panel/src/features/data/**"
    - "apps/panel/src/features/logs/**"
    - "apps/panel/src/features/auth/**"
    - "apps/panel/src/lib/format.ts"
    - "apps/panel/src/lib/format.test.ts"
  verification:
    diag: "pnpm -C apps/panel test src/features/data/query-console.test.tsx src/routes/_app/datos.test.tsx src/features/logs/technical-tab.test.tsx src/lib/format.test.ts src/features/auth/login-page.test.tsx src/features/auth/reauth-dialog.test.tsx"
  acceptance:
    AC-09: {verification: diag}
```

## Risks and open questions
- **Contraste en modo claro con librerías de terceros**: `@rjsf/shadcn`, Recharts y CodeMirror pueden tener estilos por defecto poco contrastados sobre fondo claro; se mitigará con los tokens CSS de `CHG-6.1` y la verificación visual `AC-03` en navegador antes de dar por cerrado el tema.
- **Regeneración de `routeTree.gen.ts`**: si `CHG-6.3` o `CHG-6.4` cambian `validateSearch` en rutas existentes (`incidencias.tsx`, `clientes/index.tsx`), TanStack Router solo regenera `routeTree.gen.ts` si cambian archivos de ruta, pero conviene comprobar `pnpm -C apps/panel build` y `git diff` sobre `routeTree.gen.ts` para evitar conflictos entre PRs paralelos.
