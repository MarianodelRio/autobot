# CHG-3 — Lista de contactos del panel preparada para crecer

## Context

La pestaña Contactos de un cliente ya pagina: `GET /tenants/{slug}/contacts`
(`apps/backend/src/autobot/panel/routers/contacts.py`) sirve páginas de 50 (máximo 100) por
cursor `(created_at, id)`, con el índice `contact_panel_list_idx`, y la interfaz
(`apps/panel/src/features/tenants/contacts-tab.tsx`) pide más con «Cargar más». La retención
nocturna borra además los contactos sin actividad desde hace un año. No hay riesgo de fallo por
tamaño: en una prueba local con 100.000 contactos sintéticos, la primera página tarda menos de
1 ms y la búsqueda sin resultados unos 170 ms.

Lo que sí molesta al crecer, verificado en el código:

- El buscador lanza una petición por cada letra: cada una escribe un `contact.search` en
  `audit_event` y la lista vuelve a «Cargando contactos…».
- La consulta usa `LIVE_FIRST_PAGE` (`apps/panel/src/lib/queries.ts`): con solo la primera página
  cargada se repite cada 30 s, y cada vez se anota un `contact.list`. El cliente de consultas
  (`apps/panel/src/lib/query-client.ts`) la repite además al volver a la ventana.
- No se ve cuántos contactos hay.
- La fila solo muestra nombre y teléfono, aunque la respuesta ya trae `last_activity_at`.

## Goal and scope

Que la lista de contactos sea cómoda con muchos contactos y que la auditoría de la lista anote
consultas que la persona ha pedido, no el tecleo ni el refresco automático.

Dentro: espera en el buscador, fin del refresco automático de esta lista, total de contactos o de
resultados, última actividad en cada fila, y su documentación.

Fuera: cambiar el orden (sigue siendo por alta, los más nuevos primero), índices o migraciones,
la ficha del contacto (que seguirá anotando `contact.view`, también al volver a la ventana), las
demás listas del panel y lo que se audita en el backend.

## Acceptance criteria

- AC-01: Dado un cliente con más contactos que una página, cuando se pide la lista con o sin
  `cursor`, entonces la respuesta lleva `total` con el número de contactos de ese cliente (no de
  otros), igual en todas las páginas; con `search`, el número de coincidencias. El número de
  consultas sigue sin depender de las filas — verified by: tests nuevos de `test_pagination.py` con
  `total` en el nombre (otro cliente, segunda página y búsqueda)
- AC-02: Dado el buscador, cuando la persona escribe varias letras seguidas, entonces se hace una
  sola petición con el término completo, pasados 300 ms sin teclear, y mientras tanto la lista
  anterior sigue en pantalla, sin «Cargando contactos…» — verified by: test de Vitest
- AC-03: Dada la pestaña Contactos abierta, cuando pasan más de 30 s, la ventana recupera el
  foco o vuelve la conexión, entonces no se vuelve a pedir la lista; al salir de la pestaña y
  volver (aunque sea enseguida), o al olvidar un contacto, sí se actualiza — verified by: test de Vitest
- AC-04: Dada la lista cargada, entonces encima se ve «N contactos» (o «N resultados» al buscar),
  en singular cuando es 1; con cero coincidencias
  se ve solo «No hay contactos.». Mientras sigue en pantalla la lista anterior, el total y su
  etiqueta son los de esa lista — verified by: test de Vitest
- AC-05: Dado un contacto, entonces su fila muestra «Última actividad» con el tiempo relativo, o
  «Sin actividad» si `last_activity_at` es nulo — verified by: test de Vitest
- AC-06: Dada la rama con sus commits, cuando se ejecuta `make api`, entonces `openapi.json`, los
  tipos del panel y `docs/referencia/api-panel.md` no cambian — verified by: `make api` y
  `git diff`
- AC-07: `docs/procedimientos/panel.md` describe la lista y cuándo se actualiza — verified by:
  manual
- AC-08: Toda la batería del panel sigue en verde — verified by: `pnpm -C apps/panel test`

## Constraints

- C-01: Nunca se ven contactos de un cliente en la ficha de otro: la lista anterior solo se
  conserva si es del mismo `slug`, y hay un test que cambia de cliente.
- C-02: Mientras se muestra la lista anterior, «Cargar más» está desactivado.

## Approach

- **Total**: campo `total: int` en `ContactPage`, con un `count()` del conjunto ya filtrado por
  cliente y búsqueda, antes de aplicar el cursor. Es una consulta más por petición, aceptable a
  este volumen. Descartado: contar en el navegador (solo conoce las páginas cargadas).
- **Buscador**: el texto del campo se actualiza al instante y el término que entra en la clave de
  la consulta se retrasa con `useDebouncedCallback` (`apps/panel/src/hooks/use-debounced-callback.ts`), como
  en `features/logs/technical-tab.tsx`.
- **Refresco**: quitar `LIVE_FIRST_PAGE` de esta consulta y poner `refetchOnWindowFocus: false`,
  `refetchOnReconnect: false` y `refetchOnMount: "always"` (sin esto, al volver antes de los 10 s
  de `staleTime` se serviría la caché). Consecuencia asumida: un contacto nuevo no aparece solo
  mientras se mira la pestaña; aparece al volver a entrar en ella. Descartado: seguir refrescando y
  dejar de auditar, porque toda lectura de datos personales se audita.
- **Orden**: no se toca. Ordenar por última actividad usaría una clave que cambia mientras se
  pagina y repetiría o saltaría filas.

Sin ADR nuevo: se respetan la paginación por cursor y la auditoría de lecturas que describe
`docs/arquitectura/panel.md`.

## Backward compatibility and rollback

Solo se añade un campo a la respuesta; panel y backend se despliegan juntos y un panel antiguo lo
ignora. Sin migraciones ni datos nuevos: se deshace revirtiendo el PR.

## Implementation notes

- La lista anterior se conserva con `placeholderData` (C-01, C-02).
- Para la etiqueta del total, `queryFn` devuelve con cada página el término con el que la pidió;
  no se usa el texto del campo.
- El total se toma de la última página cargada, para que sea el más reciente.
- `record(...)` sigue ejecutándose antes de consultar; no cambian `action` ni `details`.
- Tests: `apps/backend/tests/platform/panel/test_pagination.py` (ya tiene `add_contacts` y
  `queries`); en el panel, un fichero propio `features/tenants/contacts-tab.test.tsx`. Los simulados
  de `detail-page.test.tsx` necesitan `total` y `last_activity_at`.

## Tasks
```yaml
- id: CHG-3.1
  title: Total, última actividad, buscador con espera y sin refresco automático en Contactos
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/autobot/panel/routers/contacts.py", "apps/backend/tests/platform/panel/**", "apps/panel/**", "docs/**"]
  integrate: pr
  verification:
    contactos: "pnpm -C apps/panel exec vitest run src/features/tenants/contacts-tab.test.tsx"
  acceptance:
    AC-01: "bash -c 'cd apps/backend && uv run pytest tests/platform/panel/test_pagination.py -k total'"
    AC-02: {verification: contactos}
    AC-03: {verification: contactos}
    AC-04: {verification: contactos}
    AC-05: {verification: contactos}
    AC-06: "bash -c 'make api && git diff --exit-code -- apps/panel/openapi.json apps/panel/src/api/schema.d.ts docs/referencia/api-panel.md'"
    AC-07: manual
    AC-08: "pnpm -C apps/panel test"
```

## Risks and open questions

- `count()` y la búsqueda recorren todos los contactos del cliente: con decenas de miles son
  milisegundos; a cientos de miles convendría un índice de trigramas, fuera de este cambio.
