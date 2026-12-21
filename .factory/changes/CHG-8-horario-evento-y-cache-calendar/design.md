# CHG-8 — Horario del evento especial en la reserva normal, y caché de disponibilidad de Calendar

## Context

Investigación comparando el pack `salon` (`apps/backend/src/packs/salon/`) con el bot real de
producción en `/home/mariano/Desktop/Peluqueria` (no tocado ni ejecutado), bajo la idea de tablero
I-12. Dos diferencias de comportamiento, verificadas leyendo el código:

1. **Evento especial no visible en la reserva normal.** `SalonConfig.spans()`
   (`packs/salon/config.py:242`) calcula el horario de un día de dos formas disjuntas según el
   parámetro `event`: con `event=True` usa solo `special_event.days`; con `event=False` usa solo
   `opening_hours` (o `[]` si `holidays.is_closed(day)`). El menú ofrece dos botones separados
   (`menu_book` y `menu_book_event`, `conversation.py:373`), cada uno fija `mode` a `"book"` o
   `"event"` (`conversation.py:391`) y ese modo decide el `event=` que se pasa a `spans()`
   (`conversation.py:129`). Resultado: si `special_event` abre un día que el horario semanal normal
   tiene cerrado (o que es festivo), ese día solo es reservable por el botón "Cita `<evento>`";
   por "Pedir cita" normal sigue apareciendo cerrado.

   Esto es distinto del mecanismo `[CFG] HORARIO HH:MM-HH:MM` puesto a mano como evento de Google
   Calendar para un día suelto: ese sí sustituye el horario del día en ambos modos
   (`slots.py:83-87`, dentro de `compute_slots`, que se ejecuta después de `spans()` sea cual sea
   el modo) — confirmado comparando con el mismo mecanismo en Peluquería
   (`app/services/calendar/engine.py:66-83`, `parse_cfg` en `app/utils/parser.py:132`). Ese
   mecanismo ad hoc no cambia en este diseño.

2. **Sin caché de lecturas de Calendar.** `packs/salon/booking.py` llama a
   `calendar(ctx).list_events(...)` (un único método del cliente, `CalendarPort`/`CalendarClient`)
   en tres sitios con intención distinta: `availability()` (línea 46, una lectura por día,
   repetida cada vez que la conversación vuelve a mostrar las horas de un día) y
   `available_days()` (línea 88, una sola lectura para todo el rango de la ventana de reserva, ya
   agrupada) son lecturas de disponibilidad; `reserve()` (línea 139) es la relectura en vivo
   **dentro de `ctx.lock(f"cal:{day}")`**, justo antes de confirmar, que decide si hay colisión.
   Al ser el mismo método en el mismo cliente, cachear dentro de `CalendarClient.list_events` (o en
   `integrations/google_calendar/`) cachearía también la llamada de `reserve()`, que debe seguir
   siempre en vivo — por eso la caché no puede vivir ahí: tiene que envolver solo la llamada
   concreta de `availability()` en `booking.py`, nunca la de `reserve()`.
   Peluquería sí cachea lecturas de disponibilidad (`app/services/calendar/caches.py`: `TTLCache`,
   TTL 180s, invalidación explícita en escrituras) y de citas por teléfono; el pack no cachea nada.

## Goal and scope

**En alcance:**
- `packs/salon/config.py`: que el horario efectivo de un día en modo normal (`event=False`) incluya
  también el horario del evento especial activo ese día, sin tocar el modo `event=True` ni el
  mecanismo `[CFG] HORARIO`.
- `packs/salon/booking.py` (y los puntos de escritura que ya existen en `conversation.py`): una
  caché de lectura en memoria, por proceso, con TTL corto, que envuelve solo la llamada de
  `availability()` a `list_events` — nunca la de `reserve()` ni la de `available_days()`.

**Fuera de alcance:**
- Tocar `integrations/google_calendar/client.py`: el cliente no cambia; la caché vive en el pack,
  en el único sitio donde se puede distinguir una lectura de disponibilidad de la relectura de
  `reserve()`.
- Caché compartida entre procesos/réplicas (Postgres o Redis): no hay Redis en el stack y el
  despliegue actual tiene una réplica de `worker-calendar`; se revisa si hace falta cuando haya más.
- Cachear `available_days()`: ya hace una sola llamada por todo el rango, no hay nada que ahorrar
  ahí sin complicar la invalidación por poco beneficio.
- Cualquier cambio al botón "Cita `<evento>`", a `[CFG] HORARIO`, a festivos o al pack `bus`.
- Cambios en `Peluqueria` (repo de producción ajeno, solo consultado de referencia).

## Acceptance criteria

- AC-01: Un día normalmente cerrado por el horario semanal (`opening_hours` vacío ese día), con
  `special_event.active=True` y ese día en `special_event.days`, aparece disponible al pedir cita
  por "Pedir cita" normal, con los servicios normales y el horario del evento.
- AC-02: Un día normalmente abierto cuyo evento especial amplía el horario ese mismo día (franjas
  que no solapan) ofrece huecos de ambas franjas combinadas, sin huecos duplicados.
- AC-03: Un día festivo (`holidays.is_closed(day)` verdadero) que además está en
  `special_event.days` con el evento activo aparece disponible por "Pedir cita" normal (el evento
  gana al cierre por festivo).
- AC-04: Con `special_event.active=False`, o el día fuera de `special_event.days`, el horario de
  "Pedir cita" normal no cambia respecto al comportamiento actual.
- AC-05: El botón "Cita `<evento>`" (`event=True`) sigue devolviendo solo las franjas de
  `special_event.days`, igual que antes.
- AC-06: Dos llamadas seguidas a `booking.availability(ctx, day, ...)` sobre el mismo día, sin
  pasar `busy`, separadas menos que el TTL, hacen una sola llamada real a
  `calendar(ctx).list_events(...)` (la segunda es un acierto de caché).
- AC-07: Tras `reserve()` (reserva), o tras cancelar o mover una cita, una llamada a
  `booking.availability(ctx, day, ...)` sobre ese mismo día, inmediatamente después, no devuelve
  datos obsoletos: la caché de ese día se invalida antes de esa lectura.
- AC-08: Pasado el TTL sin invalidación, una llamada repetida a `booking.availability(...)` para el
  mismo día vuelve a llamar a `list_events`.
- AC-09: `reserve()` nunca usa la caché: su llamada a `list_events` dentro de `ctx.lock(...)`
  (línea 139) sigue siendo siempre una lectura en vivo, y el test de concurrencia existente
  (`test_salon_concurrency.py`) sigue en verde sin modificarlo.

## Approach

**Evento especial en la reserva normal**: cambiar `SalonConfig.spans()` para que, cuando
`event=False`, el resultado sea la unión de las franjas del horario normal del día (tras aplicar el
cierre por festivo, como hoy) con las franjas de `special_event.days.get(day, [])` cuando
`special_event.active` es verdadero. Si el evento especial tiene franjas ese día, también se ignora
el cierre por festivo para ese día — igual de explícito que `holidays.open_dates`, pero declarado en
`special_event` en vez de duplicarlo ahí. `event=True` no cambia: sigue devolviendo solo
`special_event.days.get(day, [])`.

Alternativa descartada: que el evento especial *sustituya* el horario normal en vez de sumarse.
Descartada porque el caso de uso (un día que cerraría amplía horario, o abre con el mismo catálogo
de servicios normal) pide sumar; sustituir recortaría un día que ya estaba abierto si el evento
especial declarara una franja más corta.

**Caché de disponibilidad**: una `TTLCache` sencilla en memoria (mismo patrón que la de Peluquería:
`get`/`set`/`invalidate`, con lock para uso concurrente dentro del proceso), como objeto de módulo
en `packs/salon/booking.py`. Clave: `(calendar_id, day)` — un día, que es la granularidad real que
pide `availability()`. TTL corto configurable (constante del módulo, ~60-120s). El TTL se mide con
`ctx.clock.now()`, no con reloj real ni `time.monotonic()`: así el test de expiración usa el mismo
`FixedClock`/`advance()` que ya usan otros tests del pack (`core/testing/clock.py`), sin `sleep`
real — y de paso la caché sigue el mismo reloj que ya usa `availability()` para todo lo demás
(antelación mínima, DST).

Caché de módulo, como `WindowLimiter` en `autobot/channels/ratelimit.py`: por eso necesita el mismo
reset entre tests que ese singleton ya tiene (`tests/conftest.py:187,225`,
`monkeypatch.setattr(..., WindowLimiter())`). Sin resetearla, una entrada cacheada en un test con un
`calendar_id` fijo (el de `fixtures/config_original.yaml`, que usa casi toda la suite del pack vía
`configuration()`) podría servirse en otro test con un `FakeCalendar` distinto, según el orden de
ejecución. La tarea CHG-8.2 añade una fixture `autouse` en `tests/packs/salon/conftest.py` que
sustituye la caché de `booking.py` por una nueva antes de cada test, siguiendo exactamente ese
patrón.

Solo el punto de lectura de `availability()` (línea 46, cuando `busy is None`) consulta y rellena la
caché; `available_days()` (línea 88) y `reserve()` (línea 139) siguen llamando a
`calendar(ctx).list_events(...)` directamente, sin pasar por ella — por eso la caché no puede vivir
dentro del cliente (ver Context, punto 2).

Invalidación explícita (no solo TTL) en los tres puntos de escritura que ya existen:
- `booking.py:171`, dentro de `reserve()`, tras `insert_event` — invalida `(calendar_id, day)` (ya
  tiene `day` como parámetro).
- `conversation.py:211`, en `cancel()`, tras `cancel_event(gcal_id)` — invalida con
  `event.start.date()` (ya disponible en esa función, línea 194).
- `conversation.py:290`, en `create()`, tras `cancel_event(moving)` al mover una cita — invalida con
  `source.start.date()` (ya disponible, línea 258); si `source` es `None` (reintento idempotente de
  un movimiento ya aplicado) no hay nada que invalidar.

Es seguro porque la caché nunca participa en la decisión de colisión de `reserve()` (AC-09); como
mucho, una lectura de disponibilidad muestra un hueco que alguien acaba de ocupar un instante antes,
y eso se resuelve igual que hoy, sin caché, en el momento de reservar (`SlotTaken`).

Alternativas descartadas: tabla de Postgres compartida (exige migración, RLS, grants y una ADR para
compartir algo entre procesos que hoy no hace falta compartir) y Redis (no está en el stack;
introducirlo solo para esto no está justificado todavía). Cachear dentro del cliente de
`integrations/google_calendar/` (descartada: ver Context, punto 2 — mezclaría la lectura de
`reserve()` con la caché sin forma de separarlas, porque ambas llaman al mismo método).

Ningún ADR nuevo: ninguna de las dos decisiones cambia una decisión ya registrada ni introduce una
pieza de infraestructura nueva (la caché es interna al proceso y al pack).

## Constraints

- C-01: La caché de lectura nunca envuelve la llamada a `list_events` de `reserve()` (línea 139) ni
  la de `available_days()` (línea 88); solo la de `availability()` (línea 46) cuando `busy is None`.
- C-02: Ninguna transacción de base de datos abierta durante las llamadas a Calendar (regla ya
  vigente; no cambia con este diseño).

## Implementation notes

- `packs/salon/config.py:242` (`SalonConfig.spans`): añadir la unión con `special_event.days` y la
  excepción de festivo cuando el evento especial tiene franjas ese día. No tocar `slots.py`
  (`compute_slots` ya consume lo que `spans()` le pase, incluido el `[CFG] HORARIO` ad hoc, que
  sigue teniendo prioridad porque actúa después, sobre eventos reales del calendario).
- `packs/salon/booking.py`: la `TTLCache` y la función de invalidación viven aquí. Exponer una
  función `invalidate_day(ctx, day)` (o similar) que `conversation.py` también pueda llamar desde
  sus dos puntos de cancelación, para no duplicar la lógica de clave de caché fuera de `booking.py`.
  El TTL se mide con `ctx.clock.now()` (ver Approach); no usar `time.time()`/`time.monotonic()`.
- `tests/packs/salon/conftest.py`: fixture `autouse` que resetea la caché de `booking.py` antes de
  cada test, como ya hace `tests/conftest.py:187,225` con `WindowLimiter`. Sin esto, la caché de
  módulo puede filtrar entradas entre tests que comparten el `calendar_id` fijo de
  `fixtures/config_original.yaml`.
- Las dos piezas (evento especial y caché) son independientes entre sí: no hay dependencia de una
  tarea sobre la otra.

## Tasks

```yaml
- id: CHG-8.1
  title: Horario del evento especial unido al horario normal en la reserva, con sus tests
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/packs/salon/config.py", "apps/backend/tests/packs/salon/test_config.py"]
  brief: |
    Cambia SalonConfig.spans() (config.py:242) para que, con event=False, el resultado sea la unión
    de las franjas normales del día (tras el cierre por festivo) con special_event.days.get(day, [])
    cuando special_event.active es verdadero; si el evento tiene franjas ese día, ignora el cierre
    por festivo. event=True no cambia. Lee primero config.py (SpecialEvent, HolidaysConfig) y
    slots.py (compute_slots, para confirmar que no hace falta tocarlo). Añade los tests en
    test_config.py (unidad sobre spans()). Lee (sin modificar; están fuera del scope de esta tarea)
    test_salon_hardening.py y test_sweep.py por si ya tocan special_event y sus fixtures sirven de
    referencia. Evita cambiar la firma de spans() o el contrato de event=True.
  integrate: pr
  acceptance:
    AC-01: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_config.py -k test_spans_event_opens_closed_day'"
    AC-02: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_config.py -k test_spans_event_extends_open_day'"
    AC-03: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_config.py -k test_spans_event_overrides_holiday'"
    AC-04: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_config.py -k test_spans_inactive_no_change'"
    AC-05: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_config.py -k test_spans_event_mode_unchanged'"

- id: CHG-8.2
  title: Caché TTL de disponibilidad en booking.py, con invalidación en escritura y sus tests
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/backend/src/packs/salon/booking.py", "apps/backend/src/packs/salon/conversation.py", "apps/backend/tests/packs/salon/test_booking.py", "apps/backend/tests/packs/salon/conftest.py"]
  brief: |
    Añade una TTLCache en memoria (get/set/invalidate, con lock) en booking.py, clave
    (calendar_id, day), que envuelve solo la lectura de availability() (línea 46, cuando busy es
    None). available_days() (línea 88) y reserve() (línea 139) siguen llamando a list_events
    directamente, sin caché — no las toques. El TTL se mide con ctx.clock.now(), nunca con
    time.time()/monotonic(), para que el test de expiración use FixedClock.advance() sin sleep
    real. Añade invalidate_day(ctx, day) y llámala tras insert_event en reserve() (línea 171) y,
    desde conversation.py, tras los dos cancel_event (líneas 211 y 290, con la fecha que esas
    funciones ya tienen disponible). Añade en tests/packs/salon/conftest.py una fixture autouse
    que sustituya la caché de booking.py por una nueva antes de cada test — mismo patrón que
    WindowLimiter en tests/conftest.py:187,225 — para que no se filtren entradas entre tests que
    comparten el calendar_id fijo de fixtures/config_original.yaml. Lee primero booking.py
    completo, las líneas de conversation.py alrededor de cancel() y create(), y cómo
    tests/conftest.py resetea WindowLimiter. Añade los tests en test_booking.py (hits/misses con
    un cliente simulado que cuenta llamadas, invalidación tras escritura, expiración por TTL con
    FixedClock). No toques integrations/google_calendar/ ni test_salon_concurrency.py: solo
    ejecútalo para confirmar que sigue en verde.
  integrate: pr
  acceptance:
    AC-06: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_booking.py -k test_availability_cache_hit'"
    AC-07: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_booking.py -k test_availability_cache_invalidated_on_write'"
    AC-08: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_booking.py -k test_availability_cache_expires_after_ttl'"
    AC-09: "bash -c 'cd apps/backend && uv run pytest tests/packs/salon/test_salon_concurrency.py'"
```

## Risks and open questions

Ninguno abierto: ambas piezas son cambios de cálculo/caché locales, sin tocar locks, idempotencia
ni el esquema de base de datos. El riesgo de fuga de la caché de módulo entre tests (como ya le
pasaba a `WindowLimiter`) está cubierto por la fixture `autouse` de CHG-8.2 (ver Implementation
notes).
