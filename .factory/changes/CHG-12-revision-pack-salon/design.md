# CHG-12 — Revisión integral del pack `salon` para el primer cliente real

## Context

Auditoría completa del pack `salon` (conversación, reservas/Calendar, barrido/resumen/salud y alta en el panel) realizada antes de dar de alta el primer negocio real de peluquería (idea de tablero `I-18`). Hallazgos verificados directamente sobre el código:

1. **Agenda, teléfonos y parser de Google Calendar**:
   - `core/phone.py:24` (`description_phone`) usa `\s` dentro del grupo de captura (`r"tel[eé]fono\s*:\s*(\+?[\d\s\-]{6,})"`), que cruza saltos de línea `\n`: si la línea siguiente a `Telefono:` empieza por dígito (`25€`, `2ª visita`), corrompe el número y rompe `event_belongs` y `sweep`. Tampoco tolera `.`, `()` ni el prefijo `0034`.
   - `packs/salon/parser.py:64-76` (`parse_cfg`), `slots.py:80-82` y `booking.py:106-107` solo aceptan un único rango `HH:MM-HH:MM` por día en `[CFG] HORARIO` (ignoran horarios partidos y segundos eventos `[CFG] HORARIO`), no aceptan guion largo `—` (`\u2014`) y no validan `start < end`.
   - `integrations/google_calendar/client.py:338-355` (`_list`) no pasa `maxResults=2500` (usa 250 por defecto y corta a las 10 páginas = 2.500 eventos), no solicita `timeZone` en ninguna consulta de lectura ni existe método en `CalendarPort` para leer la zona horaria del calendario, y en `_call()` (`client.py:275-278`) registra señal `"error"` ante un `409` idempotente resuelto normalmente en `insert_event`.
   - `packs/salon/slots.py:101-106` y `config.py:242-251`: cuando `special_event` añade tramos contiguos o solapados al horario normal (`event=False`), los tramos no se fusionan (se pierden huecos que cruzan la frontera y `split_periods` clasifica mal mañana/tarde).
   - `packs/salon/slots.py:45-47,90-92` y `booking.py:196-197`: aritmética de `min_notice_min` y `duration_min` en wall-clock en vez de UTC (desfase de ±1 h en cambios de hora).
   - `packs/salon/booking.py:142-160`: `contact_events()` solo amplía la ventana a `max(special_event.days)` si `special_event.active` es `True`, ocultando citas futuras si el evento se desactiva.
   - `integrations/google_calendar/client.py:402-406`: `patch_description` busca `Estado:` en HTML crudo y puede duplicar la línea si tenía formato HTML, mientras `parse_status` lee la primera ocurrencia. `parse_name` no ancla a inicio de línea y `parse_service_title` exige `" - "` exacto.

2. **Conversación, configuración, continuaciones y UX**:
   - `packs/salon/conversation.py:278-281`: ante `SlotTaken`, `Turn.create()` inserta `ui.back(self.cfg.texts.slot_taken)` (un `Buttons`) antes de `self.hours(refresh=True)`, enviando dos interactivos seguidos con footer falso (`"Cualquier texto te llevará de vuelta al menú principal"`).
   - `packs/salon/conversation.py:453-486`: `_known_name()` no excluye `_ESCAPE_WORDS`; ofrecer «Usar `<nombre>`» con un perfil llamado p. ej. `Hola` o `Gracias` aborta la reserva al pulsarlo.
   - `packs/salon/conversation.py:239-248,255-266`: `reminder_confirm` confirma citas ya pasadas sin comprobar `event.start < now`, y `create()` al mover no revalida que la cita origen siga siendo futura.
   - `packs/salon/conversation.py:394-401`: mover una cita ordinaria que cae en un día con `special_event` activo atrapa al cliente en `mode="event"`.
   - `packs/salon/continuation.py:32-39` y `conversation.py:448-451`: al expirar la continuación de un movimiento (`ContinueLater`), `ctx.state` (el estado previo al mensaje) no tiene `slot`, de modo que el aviso al dueño siempre sale con `"fecha desconocida"`.
   - `packs/salon/conversation.py:92-94` y `core/ui.py:30-35`: fechas largas (`Miércoles 23 de septiembre`, 26 chars) se truncan silenciosamente a 24 caracteres (`…septiemb`). `SpecialEvent.name` permite 80 chars pero el menú trunca tras `"🌟 Cita "` (8 UTF-16) a 16 chars efectivos. `_name_prompt()` concatena `notice + "\n\n" + text` pudiendo superar `MAX_INTERACTIVE_BODY = 1024`.
   - `packs/salon/conversation.py:421,440,567-570`: validación inconsistente de `*_page:` (`rsplit` vs `split`).
   - `packs/salon/config.py:34-48,67-96,177-203`: `holidays.subdivision` rechaza `""` y minúsculas; `info_text`, `Service.name` y `SpecialEvent.name` no hacen `.strip()`; `SpecialEvent` no tiene títulos/descripciones en español; `manual_confirmations_since` tiene descripción engañosa.
   - UX: `core/ui.py:62-82` (`paginate`) no ofrece «Página anterior» y `_redisplay` reinicia a página 0; lista de citas en mover/cancelar solo muestra fecha/hora sin servicio ni día de la semana; `messages.py:80-85` hardcodea `💈` y formatea precios de forma inconsistente (`15.5 €` vs `15.5€`); pasos de botones (`BOOK_PERIOD`, `CANCEL_CONFIRM`) muestran `list_hint` ("elige de la lista"); al mover no se recuerda qué cita se mueve ni se evita mover a la misma fecha/hora exacta.

3. **Barrido proactivo, resumen mensual y salud/activación**:
   - `packs/salon/sweep.py:25-59,91-108`: una cita manual creada dentro de `reminder_window_hours` dispara a la vez `recordatorio_cita` y `confirmacion_cita` (y si solo se oculta dentro de la ventana, un barrido posterior tras bajar del mínimo vuelve a disparar la confirmación); la lectura se corta en `booking_window_days + 1` (retrasando confirmaciones manuales lejanas o perdiendo recordatorios si `reminder_window_hours[1]` es mayor); `_reminder` no comprueba `_not_after(event) <= now` si `reminder_window_hours[0] == 0`; `parse_name` no sanea tabs/espacios múltiples para Meta y `format_date_es(...).capitalize()` pone en mayúscula el día en mitad de frase.
   - `autobot/runtime/summary.py:52-55,322-326` y `packs/salon/summary.py:23-26`: `month_to_date` devuelve `now` en UTC y `header` usa `end.day`, mostrando el día anterior entre 00:00 y 01:59 CET/CEST (y `start == end` exactamente a las 00:00:00 lanza `ValueError` en `list_events`). `packs/salon/summary.py` no filtra `status == "cancelled"` defensivamente.
   - `packs/salon/health.py:8-13`, `autobot/ops/health.py:165-262`, `autobot/tenancy/activation.py:90-108` y `autobot/panel/services/setup.py:207-229`: `health.check` solo comprueba lectura en Calendar (`check_access()`) y no escritura (`check_write_access()`) ni zona horaria; `tenant_health` descarta `issue.message` del pack (`test_pack_health_uses_context_and_sanitizes_messages`) y trata cualquier código distinto de `calendar_unavailable` como no bloqueante; `whatsapp_template_statuses` no verifica `components` (variables ni orden de botones `QUICK_REPLY`); `activation.checklist` marca `templates_ok=True` cuando falla la consulta a Meta.

4. **Plantilla de alta, panel y documentación**:
   - `packs/salon/template/document.yaml:47-55`: propaga valores de demo (`reminder_window_hours: [0, 2]`, `holidays.subdivision: MD`) a clientes reales.
   - `autobot/panel/services/forms.py:250-275`: `_merge_nullable` resuelve `$ref` desde `$defs` antes de aplanar `$defs`, dejando `holidays.subdivision` con `anyOf` roto en el panel.
   - `autobot/panel/services/forms.py:378-388`, `autobot/panel/routers/packs.py:22` y `apps/panel/src/features/onboarding/onboarding-page.tsx:244-249`: el alta infiere campos a pedir por `value === null`, colando `manual_confirmations_since` en «Nuevo cliente».
   - `autobot/panel/services/setup.py:175-184,249-269`: el paso `privacy` muestra texto de pendiente cuando ya está `ok`, `_check_calendar` enseña `type(error).__name__` en vez de una pista en español y `_check_templates` solo comprueba `APPROVED` sin validar `components`.
   - `apps/panel/src/features/tenants/config/services-field.tsx:125-185`: sin `maxLength={24}` ni aviso inmediato cuando `duration_min > client_presence_min`.
   - Contradicciones en `docs/referencia/packs/salon.md` (`WaId:` en citas manuales), `docs/procedimientos/alta-baja-negocio.md`, `docs/procedimientos/alta-whatsapp-meta.md` y `docs/arquitectura/bot-de-duenos.md`.

## Goal and scope

**En alcance:**
- Corregir todos los bugs detectados en los 4 bloques anteriores (motor de calendario/parser, conversación/config/continuaciones, barrido/resumen/salud y plantilla/panel/docs).
- Añadir las mejoras acordadas para el primer cliente real:
  - Comprobación bloqueante de permiso de escritura en Google Calendar, aviso de zona horaria del calendario y validación estructural de plantillas de WhatsApp (`components`) en el chequeo de salud y en el paso del panel.
  - Paginación bidireccional («⬅️ Ver anteriores» y «➡️ Ver más», `per_page=7` constante cuando hay navegación hacia atrás para respetar siempre el límite de 10 filas de WhatsApp) conservando la página actual al reintentar tras texto/multimedia.
  - Mostrar servicio y día de la semana al listar citas para mover/cancelar; quitar emoji `💈` fijo y unificar formato de precio en español; recordar cita origen y evitar mover a la misma fecha/hora exacta; distinguir pista de botones vs lista.
  - Plantilla limpia de defaults de demo (manteniendo los valores de demo en `seed_demos`), contrato explícito de `blank_fields` en `/packs/{pack}/template`, arreglos de formulario en el panel y checklist operativo actualizado en `docs/`.

**Fuera de alcance (decisiones confirmadas con la persona):**
- Eventos marcados como «Disponible» (`transparency: "transparent"`) en Google Calendar: se mantiene el comportamiento conservador actual (cualquier evento bloquea sus horas).
- Botones «Cancelar» en avisos proactivos (`reminder_cancel`, `booking_cancel`): se mantiene la cancelación inmediata de un toque.
- Soporte multipeluquero (ADR-015) y nuevas acciones acotadas del dueño para `salon`.

## Acceptance criteria

- AC-01: `description_phone` no captura dígitos de líneas posteriores tras un salto de línea, admite separadores `.` y `()` y normaliza el prefijo `0034` igual que `+34`, sin romper `event_belongs`. — verified by: pytest en `tests/core/test_phone.py` y `tests/packs/salon/test_parser.py`
- AC-02: `parse_cfg` devuelve `("hours", tuple[tuple[str, str], ...])` con uno o más rangos válidos `start < end` (soportando horarios partidos como `10:00-14:00, 17:00-20:00` y guion largo `—`), `("closed", ())` para `[CFG] CERRADO`/`VACACIONES` o cuando todos los rangos de un `[CFG] HORARIO` son inválidos (registrando aviso en log sin el título y cerrando el día sin reabrir el horario normal), y si mezcla rangos válidos e inválidos conserva los válidos descartando los inválidos con aviso; `compute_slots` y `availability` acumulan múltiples eventos `[CFG] HORARIO` del mismo día. — verified by: pytest en `tests/packs/salon/test_parser.py` y `tests/packs/salon/test_slots.py`
- AC-03: `CalendarClient._list` pasa `maxResults=2500`, `insert_event` no registra señal `"error"` en `_observe` cuando un `409` se resuelve de forma idempotente, `patch_description` actualiza `Estado:` aunque tuviera etiquetas HTML sin duplicarlo, y `CalendarPort` / `CalendarClient` / `FakeCalendar` exponen `calendar_timezone() -> str | None` leyendo `timeZone` de la respuesta de Google Calendar sin requerir nuevos scopes OAuth. — verified by: pytest en `tests/contract/test_google_calendar.py`
- AC-04: `compute_slots` fusiona tramos contiguos/solapados cuando `special_event` coincide con horario normal (ofreciendo huecos que cruzan la unión y clasificando correctamente mañana/tarde), calcula `min_notice_min` y `duration_min` en tiempo UTC real en cambios de hora (DST), y `contact_events` sigue devolviendo citas futuras de un evento especial aunque `special_event.active` se haya desactivado. — verified by: pytest en `tests/packs/salon/test_slots.py` y `tests/packs/salon/test_booking.py`
- AC-05: Ante `SlotTaken` en `Turn.create()`, el bot responde con un `Text` seguido de la lista actualizada de horas (nunca dos interactivos ni el footer de «volver al menú»), `_known_name()` no ofrece «Usar `<nombre>`» si el nombre es palabra de escape, `reminder_confirm` devuelve `past_booking` en citas pasadas y `create()` en modo `move` rechaza mover una cita que ya empezó. — verified by: pytest en `tests/packs/salon/test_salon_hardening.py` y `tests/packs/salon/test_salon_channels.py`
- AC-06: Mover una cita que cae en un día con `special_event` activo solo entra en `mode="event"` si la hora de la cita origen cae fuera del horario normal de ese día (o si el día estaba cerrado en horario normal); si cae dentro del horario normal, se mueve en modo normal a cualquier día laborable. Cuando una continuación de movimiento expira sin respuesta de Google (`continuation.expired`), el aviso `NotifyOwner` al dueño resuelve `slot` desde `message.payload` (`hour_...`) e incluye la fecha y hora reales (nunca «fecha desconocida»). — verified by: pytest en `tests/packs/salon/test_salon_hardening.py` y `tests/packs/salon/test_unconfirmed.py`
- AC-07: `BOOK_DAY` nunca trunca fechas largas a mitad de palabra (máximo 24 UTF-16 usando formato abreviado cuando haga falta); `SalonConfig` normaliza `holidays.subdivision` (`""` → `None`, mayúsculas), recorta espacios en `info_text`/`Service.name`/`SpecialEvent.name`, añade títulos/descripciones en español a `SpecialEvent` y corrige la descripción de `manual_confirmations_since`; configuraciones ya guardadas con valores previamente válidos (`SpecialEvent.name` de 17–80 caracteres, día con lista vacía en `opening_hours`, `reminder_window_hours` amplio) siguen cargando sin `ValidationError`; `_name_prompt()` nunca lanza `LimitError` con textos válidos de hasta 512 caracteres; payloads `*_page:` malformados vuelven al menú sin lanzar `ValueError`. — verified by: pytest en `tests/packs/salon/test_config.py`, `tests/core/test_dates.py` y `tests/packs/salon/test_salon_hardening.py`
- AC-08: `core/ui.py:paginate` con `prev_id` usa `per_page=7` constante, recorre todas las páginas de ida y vuelta sin saltos ni duplicados respetando `<= 10` filas; en `salon`, días y horas ofrecen «⬅️ Ver anteriores» y conservan la página actual en `_redisplay`; la lista de citas al mover/cancelar muestra servicio y día de la semana; `booking_text` no incluye `💈` fijo y formatea precios en español consistente (`15,50 €` / `15 €`); los pasos de botones (`BOOK_PERIOD`, `CANCEL_CONFIRM`) dan pista de botones y no de lista; al mover se indica la cita origen y se evita mover a la misma fecha/hora exacta. — verified by: pytest en `tests/core/test_ui.py`, `tests/packs/salon/test_salon_channels.py` y `tests/packs/salon/test_management.py`
- AC-09: En `calendar_sweep`, cuando `reminders_enabled=True`: (a) si una cita manual fue creada con antelación dentro de la ventana efectiva de recordatorio (`reminder_window_hours[0] + 0.25 <= (event.start - event.created) <= reminder_window_hours[1]`, siendo 0,25 h el intervalo de 15 min del barrido), recibe solo `recordatorio_cita` y nunca `confirmacion_cita` ni en el primer barrido ni en barridos posteriores al bajar de `reminder_window_hours[0]` (probado con dos barridos consecutivos); (b) si fue creada con antelación menor que `reminder_window_hours[0] + 0.25` (p. ej. 10 h con `[23, 25]`, siempre que falten más de 30 min), recibe exactamente `confirmacion_cita` como hoy; (c) la lectura de Calendar cubre `max(booking_window_days + 1, ceil(reminder_window_hours[1] / 24) + 1, 90 si manual_enabled)`; (d) `_reminder` omite avisos que nacerían caducados (`_not_after(event) <= now`); (e) los parámetros de plantilla sanean espacios/tabs en el nombre y usan día de la semana en minúscula en mitad de frase. — verified by: pytest en `tests/packs/salon/test_sweep.py` y `tests/packs/salon/test_salon_sweep.py`
- AC-10: En «Cómo va el mes», `month_to_date` convierte `now` a `tenant.timezone`, evitando mostrar el día UTC entre 00:00 y 01:59 CET/CEST y protegiendo el borde `start == end` a las 00:00:00 sin lanzar `ValueError`; `packs/salon/summary.py` filtra defensivamente `event.status == "cancelled"`. — verified by: pytest en `tests/packs/salon/test_summary.py` y `tests/platform/runtime/test_summary.py`
- AC-11: `packs/salon/health.check` comprueba primero lectura (`check_access()`) —si falla por error transitorio o permanente como 404 devuelve `calendar_unavailable` (`"🔴"`, preservando la alerta `calendar_outage`)— y después escritura (`check_write_access()`) —si falla por error permanente/403 devuelve `calendar_read_only` (`"🔴"`, bloquea activación), y si falla por error transitorio devuelve `calendar_unavailable` (`"🔴"`)—; además emite `calendar_timezone_mismatch` (`"🟡"`, aviso no bloqueante) si `calendar_timezone()` difiere de `tenant.timezone`; ambos códigos nuevos quedan documentados en `docs/referencia/alertas.md`. `tenant_health` propaga los mensajes literales y severidades del pack (actualizando el test de sanitización para exigir mensajes literales sin texto de excepciones); `whatsapp_template_statuses` pide `components` y emite error bloqueante (`templates`, `"🔴"`) si faltan placeholders o si los botones `QUICK_REPLY` no coinciden en número u orden; `activation.checklist` bloquea la activación ante cualquiera de estos fallos y nunca marca `templates_ok=True` cuando falla la consulta a Meta. — verified by: pytest en `tests/platform/channels/test_channel_health.py`, `tests/platform/tenancy/test_activation.py` y `tests/repo/test_docs_coherence.py`
- AC-12: `packs/salon/template/document.yaml` usa defaults de producción (`reminder_window_hours: [23, 25]`, `holidays.subdivision: null`) y `seed_demos.py` aplica el override de demo (`reminder_window_hours: [0, 2]`) solo al negocio de demo; `document_schema("salon")` aplana `holidays.subdivision` a `["string", "null"]` (sin `anyOf`) e incluye títulos/descripciones en español en `SpecialEvent`; `GET /packs/{pack}/template` devuelve `blank_fields` explícito y el formulario «Nuevo cliente» del panel ya no muestra `manual_confirmations_since`. — verified by: pytest en `tests/platform/panel/test_forms.py`, `tests/platform/panel/test_packs.py`, `tests/packs/salon/test_demo_tenant.py` y vitest en `onboarding-page.test.tsx`
- AC-13: En el panel, `ServicesField` aplica `maxLength={24}` y validación visible de `duration_min <= client_presence_min`; en `setup.py`, el paso `privacy` muestra su detalle correcto cuando está `ok`, `_check_calendar` devuelve pistas accionables en español y `_check_templates` valida también `components` (no marca «ok» si las plantillas están bloqueadas por estructura); los ficheros generados (`openapi.json`, tipos del panel, `docs/referencia/api-panel.md`) están sincronizados vía `make api` y la documentación operativa (`salon.md`, `alta-baja-negocio.md`, `alta-whatsapp-meta.md`, `bot-de-duenos.md`) está libre de contradicciones y supera `make build`. — verified by: pytest en `tests/platform/panel/test_setup.py`, vitest en `config.test.tsx` y `make build`
- AC-14: Un test de integración de extremo a extremo con las piezas reales de plataforma y pack (simulando solo Google Calendar y Meta) demuestra el ciclo completo de un negocio `salon` nuevo: alta desde plantilla saneada → bloqueo de activación con Calendar solo lectura y paso a verde con escritura + plantillas válidas → reserva con paginación bidireccional y `[CFG] HORARIO` partido → colisión `SlotTaken` y recuperación → movimiento con timeout de continuación (`NotifyOwner` con fecha/hora real) → barrido sobre cita manual multilínea creada a 24 h (solo recordatorio en dos pasadas consecutivas, sin doble aviso) y cita manual creada a 10 h (recibe confirmación) → resumen mensual en cambio de día local. — verified by: pytest en `tests/packs/salon/test_salon_e2e_onboarding.py`

## Approach

1. **Dependencias limpias sin solapes de ficheros**:
   - `CHG-12.1` (calendario, puerto, fake, parser, huecos, booking) y `CHG-12.2` (conversación, config, continuaciones, UI/fechas) arrancan en paralelo con `scope` 100 % disjunto.
   - `CHG-12.3` depende de `CHG-12.1` porque consume `calendar_timezone()` añadido al puerto/cliente/fake en `CHG-12.1`. Incluye `docs/referencia/alertas.md` para mantener `main` en verde con `test_every_health_issue_code_is_documented`.
   - `CHG-12.4` depende de `[CHG-12.1, CHG-12.2, CHG-12.3]` para unificar la actualización de `docs/referencia/packs/salon.md` (evitando conflictos entre las tareas paralelas y garantizando que nada se documenta antes de existir en `main`), regenerar `openapi.json`/tipos con `make api`, y alinear `setup.py` con la validación de `components` y `calendar_read_only`.
   - `CHG-12.5` depende de las cuatro anteriores y valida el flujo integrado de extremo a extremo.

2. **Decisiones técnicas concretas**:
   - **`CalendarPort.calendar_timezone() -> str | None`**: en `CalendarClient`, consulta `events.list(calendarId=..., maxResults=1, fields="timeZone")` y devuelve `response.get("timeZone")` (no necesita nuevos scopes OAuth). En `FakeCalendar`, acepta `timezone: str | None = None` en el constructor y lo devuelve.
   - **`parse_cfg(summary)`**: devuelve `("closed", ())` o `("hours", tuple[tuple[str, str], ...])` o `None`. Si un `[CFG] HORARIO` contiene varios rangos (`10:00-14:00, 17:00-20:00`) con `-`, `–` o `—`, filtra los válidos (`start < end` y hora válida). Si mezcla válidos e inválidos, conserva los válidos y emite `warning` (sin el título); si **todos** son inválidos, devuelve `("closed", ())` con `warning` para no reabrir nunca el horario normal por error. En `slots.py` y `booking.py`, múltiples eventos `[CFG] HORARIO` del mismo día acumulan sus rangos y se fusionan con el mismo helper `_merge_ranges` usado para unir `opening_hours` + `special_event`.
   - **Tolerancia en carga de `SalonConfig` (C-04)**: para no degradar negocios ya guardados en BD (`_with_pack` en `autobot/tenancy/registry.py`), `SalonConfig` **no** endurece restricciones que rompan documentos hoy válidos: `SpecialEvent.name` mantiene `max_length=80` (documentando que el menú muestra 16 UTF-16 y truncando limpiamente en `menu()`), `opening_hours` tolera listas vacías al cargar, y `sweep.py` amplía su ventana de lectura en función de `reminder_window_hours[1]` para que ventanas amplias funcionen sin `ValidationError`. Las normalizaciones (`holidays.subdivision: ""` → `None` + `.upper()`, `.strip()` en textos) son estrictamente compatibles hacia atrás.
   - **Modo evento al mover (una única regla en `conversation.py`)**: en `_select_appointment`, `in_event` es verdadero solo cuando `special_event.active`, `source.start.date() in special_event.days` y la hora de `source.start` no cae dentro de las franjas normales del día (calculadas con `opening_hours` + `holidays`, sin `special_event`). No requiere tocar `booking.py` ni nuevos marcadores en Calendar y funciona igual sobre citas ya creadas.
   - **Paginación bidireccional (`core/ui.py:paginate`)**: una única regla simple: si se pasa `prev_id` (opcional, por defecto `None` para no afectar a otros llamadores como `packs/bus`), la función usa `per_page=7` constante, garantizando `7 ítems + anterior + siguiente + volver <= 10` en todas las páginas, sin saltos ni duplicados al ir hacia delante y hacia atrás.
   - **Sin doble aviso entre barridos (`sweep.py`)**: si `cfg.reminders_enabled` es verdadero y la cita manual fue creada con una antelación dentro de la ventana efectiva de recordatorio (`reminder_window_hours[0] + 0.25 <= (event.start - event.created).total_seconds() / 3600 <= reminder_window_hours[1]`, dando 15 min de margen por el intervalo del barrido para no dejar sin aviso una cita creada justo sobre el suelo), se suprime `confirmacion_cita` en ese barrido y en los siguientes porque el recordatorio ya la cubre. Si fue creada con menos antelación que `reminder_window_hours[0] + 0.25` (p. ej. 10 h con `[23, 25]`), recibe `confirmacion_cita` normalmente (salvo a menos de 30 min).
   - **Validación de `components` de plantillas WhatsApp**: `whatsapp_template_statuses` mantiene compatibilidad aceptando especificaciones de plantilla (con conteo de parámetros en `BODY` y lista de botones `QUICK_REPLY` esperados) o pares `(nombre, idioma)` en llamadas existentes; `tenant_health` y `setup.py::_check_templates` le pasan la especificación completa de `pack.templates` para que ambos coincidan siempre.

Ningún ADR nuevo: se respetan ADR-007, ADR-009, ADR-015, ADR-027, ADR-028 y ADR-033.

## Constraints

- C-01: Se respetan las fronteras de `import-linter`: `core/` e `integrations/` nunca importan Django; `packs/salon/` solo importa `core/` (nunca Django, `autobot/` ni `integrations/`).
- C-02: Ninguna transacción de base de datos abierta durante llamadas a Google Calendar o Meta (incluidas `health.py`, `setup.py`, `activation.py` y `ops/check.py`).
- C-03: Toda respuesta del bot `salon` cumple los límites comunes de WhatsApp y Telegram (botones ≤ 3, listas ≤ 10 filas, títulos de fila ≤ 24 UTF-16, cuerpos interactivos ≤ 1.024, ids ≤ 64 bytes).
- C-04: No se introducen migraciones de base de datos ni cambios en RLS, secretos ni autenticación; toda configuración `SalonConfig` ya guardada en PostgreSQL debe seguir cargando sin `ValidationError`.
- C-05: Los mensajes de salud propagados por `packs/salon/health.py` son literales en español definidos en el pack, nunca textos crudos de excepciones ni datos personales.

## Backward compatibility and rollback

- **Configuraciones `SalonConfig` ya almacenadas**: 100 % compatibles al cargar (sin endurecer validaciones que rechacen documentos existentes; las normalizaciones de `subdivision` y `.strip()` son más permisivas o equivalentes).
- **Plantilla de demo (`seed_demos.py`)**: `packs/salon/template/document.yaml` pasa a defaults reales (`reminder_window_hours: [23, 25]`, `holidays.subdivision: null`); `seed_demos.py` sobrescribe `reminder_window_hours: [0, 2]` únicamente al sembrar el negocio de demo.
- **API del panel (`GET /packs/{pack}/template`)**: añadir `blank_fields: list[str]` es aditivo; backend y frontend se despliegan juntos.
- **Rollback**: sin migraciones de esquema ni cambios incompatibles en BD o Calendar; basta revertir el despliegue (`make deploy SHA=<anterior>`).

## Implementation notes

- **Procesos que ejecutan cada llamada/escritura** (todos con sus credenciales, red y colas existentes):
  - `worker-calendar`: ejecuta `packs/salon/conversation.py`, `booking.py`, `continuation.py` (Google Calendar Service Account) y encola `SendMessage` / `NotifyOwner` en `worker-outbound` / `worker-owner`.
  - `worker-periodic`: ejecuta `packs/salon/sweep.py` (lectura de Calendar + `patch_description`), `autobot/runtime/summary.py` (lectura de Calendar) y `autobot/ops/check.py` (que invoca `tenant_health` a diario con reintentos cada 15 min: ahora ejecutará `check_write_access()` —inserción y borrado de un evento de prueba— y `calendar_timezone()` dentro de `HEALTH_BUDGET_S`, incluyendo una pasada por canal en la demo; revisar que `HEALTH_BUDGET_S` cubra esas dos llamadas).
  - `web-panel`: ejecuta `autobot/ops/health.py`, `tenancy/activation.py`, `panel/services/forms.py`, `panel/services/setup.py` y `panel/routers/packs.py`.
- **Quién más escribe los datos**:
  - Eventos de Calendar: el peluquero (manualmente), `worker-calendar` (reservas/cancelaciones), `worker-periodic` (`patch_description` en barrido y evento sonda efímero en `check_write_access`), y `web-panel` (evento sonda efímero en `check_write_access`). El evento sonda de `check_write_access` se borra inmediatamente y usa id propio; las reservas usan candado `cal:<fecha>` y `idem_key` determinista.
  - Documentos de tenant: el operador desde el panel (`web-panel`) o CLI (`tenant_config import`, `seed_demos`).
- **Excepción documentada sobre `docs/referencia/packs/salon.md`**: para permitir que `CHG-12.1` y `CHG-12.2` trabajen en paralelo sin conflictos de merge sobre el mismo fichero de documentación, la actualización consolidada de `docs/referencia/packs/salon.md` se realiza en `CHG-12.4`, que depende explícitamente de `[CHG-12.1, CHG-12.2, CHG-12.3]`. En cambio, `docs/referencia/alertas.md` se actualiza dentro de `CHG-12.3` para mantener `test_every_health_issue_code_is_documented` en verde en cada merge.
- **Trampas conocidas**:
  - `make api` debe ejecutarse en `CHG-12.4` tras modificar `PackTemplateOut` (nunca editar a mano `apps/panel/openapi.json`, tipos generados ni `docs/referencia/api-panel.md`).
  - `make terminos` (dentro de `make lint`) rechaza nombres reales de clientes o datos de instalación.
  - En `CHG-12.3`, `test_pack_health_uses_context_and_sanitizes_messages` actualmente comprueba que el mensaje del pack se reemplaza por uno genérico; actualizarlo para verificar que se propagan mensajes literales del pack sin exponer texto de excepciones (C-05).

## Tasks

```yaml
- id: CHG-12.1
  title: Motor de calendario, huecos, zona horaria y parser de salon
  depends_on: []
  complexity: normal
  review: true
  scope:
    - "apps/backend/src/core/phone.py"
    - "apps/backend/src/integrations/google_calendar/client.py"
    - "apps/backend/src/packs/salon/ports.py"
    - "apps/backend/src/packs/salon/testing.py"
    - "apps/backend/src/packs/salon/parser.py"
    - "apps/backend/src/packs/salon/slots.py"
    - "apps/backend/src/packs/salon/booking.py"
    - "apps/backend/tests/core/test_phone.py"
    - "apps/backend/tests/contract/test_google_calendar.py"
    - "apps/backend/tests/packs/salon/test_parser.py"
    - "apps/backend/tests/packs/salon/test_slots.py"
    - "apps/backend/tests/packs/salon/test_booking.py"
  brief: |
    Corrige teléfono multilínea, parser [CFG] HORARIO, Google Calendar, fusión de tramos, DST y
    citas de evento desactivado, y añade calendar_timezone() -> str | None a CalendarPort,
    CalendarClient y FakeCalendar (para que CHG-12.3 lo consuma). Lee primero core/phone.py,
    packs/salon/ports.py, testing.py, parser.py, slots.py, booking.py y client.py. En parse_cfg
    devuelve ("hours", tuple[tuple[str, str], ...]) o ("closed", ()) (si todos los rangos son
    inválidos cierra el día con warning sin reabrir horario normal; si mezcla válidos e inválidos
    conserva los válidos con warning). Fusiona tramos en slots.py sin tocar config.py.
  integrate: pr
  acceptance:
    AC-01: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/core/test_phone.py tests/packs/salon/test_parser.py'"
    AC-02: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_parser.py tests/packs/salon/test_slots.py'"
    AC-03: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/contract/test_google_calendar.py'"
    AC-04: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_slots.py tests/packs/salon/test_booking.py'"

- id: CHG-12.2
  title: Conversación, configuración, continuaciones y UX de salon
  depends_on: []
  complexity: normal
  review: true
  scope:
    - "apps/backend/src/core/ui.py"
    - "apps/backend/src/core/dates.py"
    - "apps/backend/src/packs/salon/config.py"
    - "apps/backend/src/packs/salon/conversation.py"
    - "apps/backend/src/packs/salon/interactive.py"
    - "apps/backend/src/packs/salon/messages.py"
    - "apps/backend/src/packs/salon/continuation.py"
    - "apps/backend/tests/core/test_ui.py"
    - "apps/backend/tests/core/test_dates.py"
    - "apps/backend/tests/packs/salon/test_config.py"
    - "apps/backend/tests/packs/salon/test_salon_channels.py"
    - "apps/backend/tests/packs/salon/test_salon_hardening.py"
    - "apps/backend/tests/packs/salon/test_unconfirmed.py"
    - "apps/backend/tests/packs/salon/test_management.py"
  brief: |
    Corrige bugs de máquina de estados, compatibilidad/etiquetas de SalonConfig, timeout al mover y
    UX acordada. Lee primero conversation.py, interactive.py, messages.py, config.py, continuation.py,
    core/ui.py y core/dates.py. Usa la regla única de modo evento en _select_appointment (en evento
    solo si la hora cae fuera de las franjas normales del día), fallback hour_ en continuation.expired,
    per_page=7 constante en paginate cuando se pasa prev_id, y mantén SalonConfig tolerante en carga
    (C-04: SpecialEvent.name sigue admitiendo hasta 80 chars al cargar). No toques booking.py ni slots.py.
  integrate: pr
  acceptance:
    AC-05: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_salon_hardening.py tests/packs/salon/test_salon_channels.py'"
    AC-06: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_salon_hardening.py tests/packs/salon/test_unconfirmed.py'"
    AC-07: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_config.py tests/core/test_dates.py tests/packs/salon/test_salon_hardening.py'"
    AC-08: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/core/test_ui.py tests/packs/salon/test_salon_channels.py tests/packs/salon/test_management.py'"

- id: CHG-12.3
  title: Barrido proactivo, resumen mensual y salud bloqueante
  depends_on: [CHG-12.1]
  complexity: normal
  review: true
  scope:
    - "apps/backend/src/packs/salon/sweep.py"
    - "apps/backend/src/packs/salon/summary.py"
    - "apps/backend/src/packs/salon/health.py"
    - "apps/backend/src/core/pack.py"
    - "apps/backend/src/autobot/runtime/summary.py"
    - "apps/backend/src/autobot/ops/health.py"
    - "apps/backend/src/autobot/ops/check.py"
    - "apps/backend/src/autobot/tenancy/activation.py"
    - "docs/referencia/alertas.md"
    - "apps/backend/tests/packs/salon/test_sweep.py"
    - "apps/backend/tests/packs/salon/test_salon_sweep.py"
    - "apps/backend/tests/packs/salon/test_summary.py"
    - "apps/backend/tests/platform/runtime/test_summary.py"
    - "apps/backend/tests/platform/channels/test_channel_health.py"
    - "apps/backend/tests/platform/tenancy/test_activation.py"
    - "apps/backend/tests/repo/test_docs_coherence.py"
  brief: |
    Corrige sweep.py (con reminders_enabled, suprimir confirmacion_cita en el primer barrido y los
    siguientes solo cuando la cita manual se creó en [reminder_window_hours[0]+0.25, [1]],
    manteniendo confirmación para citas creadas con menos antelación como 10 h; ventana dinámica
    hasta 90d o reminder_window_hours[1]; _not_after en _reminder; sanear nombre y día en minúscula),
    summary.py (zona local en month_to_date, borde start==end y filtro cancelled) y salud bloqueante
    (check_access primero para calendar_unavailable, luego check_write_access para calendar_read_only
    o calendar_unavailable, aviso calendar_timezone_mismatch con calendar_timezone() de CHG-12.1,
    revisar HEALTH_BUDGET_S en ops/check.py, components en Meta y docs/referencia/alertas.md). Mantén
    compatibilidad de firma de whatsapp_template_statuses con setup.py hasta CHG-12.4.
  integrate: pr
  acceptance:
    AC-09: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_sweep.py tests/packs/salon/test_salon_sweep.py'"
    AC-10: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_summary.py tests/platform/runtime/test_summary.py'"
    AC-11: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/channels/test_channel_health.py tests/platform/tenancy/test_activation.py tests/repo/test_docs_coherence.py'"

- id: CHG-12.4
  title: Plantilla de alta, panel y documentación operativa de salon
  depends_on: [CHG-12.1, CHG-12.2, CHG-12.3]
  complexity: normal
  review: true
  scope:
    - "apps/backend/src/packs/salon/template/document.yaml"
    - "apps/backend/src/packs/salon/pack.py"
    - "apps/backend/src/autobot/management/commands/seed_demos.py"
    - "apps/backend/src/autobot/panel/services/forms.py"
    - "apps/backend/src/autobot/panel/services/setup.py"
    - "apps/backend/src/autobot/panel/routers/packs.py"
    - "apps/backend/tests/packs/salon/test_demo_tenant.py"
    - "apps/backend/tests/platform/panel/test_forms.py"
    - "apps/backend/tests/platform/panel/test_packs.py"
    - "apps/backend/tests/platform/panel/test_setup.py"
    - "apps/panel/src/features/onboarding/**"
    - "apps/panel/src/features/tenants/config/**"
    - "apps/panel/src/lib/api/**"
    - "apps/panel/openapi.json"
    - "docs/referencia/packs/salon.md"
    - "docs/referencia/api-panel.md"
    - "docs/procedimientos/alta-baja-negocio.md"
    - "docs/procedimientos/alta-whatsapp-meta.md"
    - "docs/arquitectura/bot-de-duenos.md"
  brief: |
    Limpia template/document.yaml a defaults reales (reminder_window_hours [23, 25], subdivision null)
    manteniendo [0, 2] en seed_demos.py para la demo. Arregla _merge_nullable en forms.py (aplanar
    $defs antes de resolver $ref), expón blank_fields en /packs/{pack}/template y úsalo en
    onboarding-page.tsx para no mostrar manual_confirmations_since. Mejora ServicesField (maxLength 24
    y duración), setup.py (privacy ok, pistas en español en _check_calendar, validar components en
    _check_templates) y actualiza docs/ (salon.md, alta-baja-negocio.md, alta-whatsapp-meta.md,
    bot-de-duenos.md). Ejecuta `make api` tras cambiar PackTemplateOut.
  integrate: pr
  acceptance:
    AC-12: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/panel/test_forms.py tests/platform/panel/test_packs.py tests/packs/salon/test_demo_tenant.py && pnpm -C ../../apps/panel test --run src/features/onboarding/onboarding-page.test.tsx'"
    AC-13: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/panel/test_setup.py && pnpm -C ../../apps/panel test --run src/features/tenants/config/config.test.tsx && cd ../.. && make build'"

- id: CHG-12.5
  title: Verificación integral de extremo a extremo del alta y uso de salon
  depends_on: [CHG-12.1, CHG-12.2, CHG-12.3, CHG-12.4]
  complexity: normal
  review: true
  scope:
    - "apps/backend/tests/packs/salon/test_salon_e2e_onboarding.py"
  brief: |
    Crea un test de integración de extremo a extremo que una las piezas reales de plataforma y pack
    salon (simulando solo Google Calendar y Meta) para demostrar el alta y operación de una
    peluquería real: creación desde plantilla saneada, bloqueo de activación con Calendar solo
    lectura y paso a verde con escritura y plantillas válidas, reserva con paginación bidireccional
    y [CFG] HORARIO partido, recuperación de SlotTaken, movimiento con timeout de continuación y
    aviso al dueño con fecha/hora real, barrido sobre cita manual multilínea sin doble aviso en dos
    pasadas consecutivas y resumen mensual en cambio de día local. Lee antes test_unconfirmed.py y
    test_salon_sweep.py.
  integrate: pr
  acceptance:
    AC-14: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_salon_e2e_onboarding.py'"
```

## Risks and open questions

- **Plantillas de WhatsApp existentes en demos o entornos previos**: al validar `components` (placeholders y orden de botones `QUICK_REPLY`) en `whatsapp_template_statuses`, cualquier entorno con una plantilla mal estructurada en Meta pasará a bloquear activación hasta corregirla en Meta Manager (comportamiento deseado para producción).
- **Coste de `check_write_access()` en el chequeo diario (`autobot/ops/check.py`)**: cada pasada de salud crea y borra un evento sonda efímero en Google Calendar (incluida la demo). Con pocos negocios es despreciable, pero `CHG-12.3` debe comprobar que `HEALTH_BUDGET_S` ofrece margen suficiente para `check_write_access()` + `calendar_timezone()`.
