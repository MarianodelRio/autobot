# CHG-14 — Plantillas de WhatsApp solo si se usan y botón «Cambiar turno» en salon

## Context

Comportamiento verificado en el código:

- `salon` declara dos plantillas (`packs/salon/pack.py`, `templates=[TEMPLATE_CONFIRMATION, TEMPLATE_REMINDER]`). Solo las envía el barrido (`packs/salon/sweep.py`): `recordatorio_cita` con `reminders_enabled` y `confirmacion_cita` con `manual_confirmations_enabled`. Los dos interruptores están apagados por defecto.
- Aun así, la plataforma exige siempre todas las de `Pack.templates`:
  - `autobot/ops/health.py` (`tenant_health`) emite el problema `templates` 🔴, que deja el negocio en crítico (`ops/status.py`).
  - `autobot/tenancy/activation.py` (`checklist`) bloquea la activación por `templates` y por `health`.
  - `autobot/panel/services/setup.py` (`_template_values`, `_check_templates`) las lista y las marca como pendientes.
  - `autobot/ops/check.py` las exige al número de la puerta de demo de WhatsApp.
- Consecuencia: un negocio que no envía avisos no se puede activar sin crear en Meta dos plantillas que nunca usará, y esperar su aprobación.
- En la reserva, si el día tiene más de 8 huecos repartidos entre mañana y tarde, se pregunta el turno (`BOOK_PERIOD`). En la lista de horas posterior (`Turn.hours`, `packs/salon/conversation.py`) la última fila es «↩️ Volver» (`back_to_day`): para ver el otro turno hay que volver a los días y elegir otra vez el mismo.

## Goal and scope

1. Exigir a cada negocio solo las plantillas que su configuración usa.
2. Añadir «↩️ Cambiar turno» a la lista de horas cuando el cliente viene de elegir Mañana o Tarde.

Fuera de alcance, por decisión de la persona: `booking_window_days` (ya es configurable por negocio, de 1 a 90, y se queda igual), el botón «Usar {nombre}», la confirmación al cancelar, los textos, y el alta de cualquier negocio concreto. Tampoco se crean plantillas en Meta desde la plataforma.

## Acceptance criteria

- AC-01: Dado un negocio `salon`, cuando se pregunta al pack qué plantillas necesita, entonces con los dos interruptores apagados no necesita ninguna; con solo `reminders_enabled`, solo `recordatorio_cita`; con solo `manual_confirmations_enabled`, solo `confirmacion_cita`; con ambos, las dos. Un pack que declara `templates` sin decir cuáles usa las necesita todas, y `templates_for(None)` también las devuelve todas. — verified by: pytest en `tests/packs/salon/test_config.py` y `tests/core/test_pack_templates.py`
- AC-02: Dado un negocio `salon` de WhatsApp con los avisos apagados y sin plantillas en Meta, cuando se calcula su salud, entonces no aparece el problema `templates`, pero se sigue consultando el número y un token inválido sigue dando `auth` 🔴. Con `reminders_enabled` y sin `recordatorio_cita` aprobada, `templates` 🔴 aparece como hoy; que falte `confirmacion_cita` no lo provoca. — verified by: pytest en `tests/platform/channels/test_channel_health.py`
- AC-03: Dado ese mismo negocio con el resto de requisitos cumplidos, cuando el operador activa, entonces la activación no se bloquea por plantillas; con `reminders_enabled` y la plantilla sin aprobar, `templates` sigue en `blocking`; con los avisos apagados y un token inválido, bloquea `health` y el problema registrado es `auth`. Un negocio degradado (sin pack cargado) nunca da `templates` por bueno. — verified by: pytest en `tests/platform/tenancy/test_activation.py` con el pack `salon` real, y solo Meta (HTTP) y Google Calendar simulados
- AC-04: Dado un negocio sin avisos, cuando el operador abre el alta en el panel o pulsa «Comprobar» en «Plantillas de WhatsApp», entonces el paso sale correcto, sin lista de plantillas y con el detalle «No hacen falta: este negocio no envía avisos con plantilla.», sin llamar a Meta y también si la salud no se ha comprobado nunca. Con un aviso encendido, solo lista y comprueba las plantillas necesarias. Un negocio degradado nunca muestra ese detalle: el paso queda pendiente y «Comprobar» da error. — verified by: pytest en `tests/platform/panel/test_setup.py`
- AC-05: Dado un negocio activo sin avisos, con la salud comprobada hace poco y sin problemas, cuando el operador enciende los recordatorios, entonces el paso del panel muestra `recordatorio_cita` y queda pendiente («Sin comprobar»), nunca correcto, aunque el resultado guardado siga vigente; la siguiente pasada de `ops_check` repite la comprobación sin esperar al día siguiente, y da `templates` 🔴 mientras la plantilla no esté aprobada. Un resultado guardado por la versión anterior se sigue aceptando. — verified by: pytest en `tests/platform/panel/test_setup.py` y `tests/platform/channels/test_channel_health.py`
- AC-06: Dada la puerta de demo de WhatsApp, cuando se comprueba su salud, entonces solo exige las plantillas que usan los negocios de demo activos según su configuración. — verified by: pytest en `tests/platform/ops/test_silence_and_channel_health.py`
- AC-07: Dado un cliente que ha elegido Mañana o Tarde, cuando ve la lista de horas, en cualquiera de sus páginas, entonces la última fila es «↩️ Cambiar turno» en lugar de «↩️ Volver»; al pulsarla vuelve a «¿Prefieres mañana o tarde?», desde donde puede elegir el otro turno y reservar, o cambiar de día. Si no se le preguntó el turno, la fila sigue siendo «↩️ Volver» y lleva a los días. — verified by: pytest en `tests/packs/salon/test_conversation.py`
- AC-08: Dado que el cliente pulsa «Cambiar turno», cuando los huecos han cambiado mientras tanto, entonces se recalculan: si ya no hace falta preguntar el turno, ve la lista completa de horas con «↩️ Volver»; si el día se ha llenado, recibe el aviso de siempre y otros días. Pulsar el botón dos veces seguidas repite lo último que se mostró (la pregunta del turno o la lista de días), sin volver al menú. — verified by: pytest en `tests/packs/salon/test_conversation.py`
- AC-09: «Cambiar turno» funciona igual al mover una cita y en el modo evento, y conserva el servicio y la cita que se mueve. Las listas respetan los límites comunes (≤ 10 filas) en WhatsApp y Telegram. — verified by: pytest en `tests/packs/salon/test_conversation.py` y `tests/packs/salon/test_salon_channels.py`

## Approach

**Plantillas.** El pack es quien sabe cuándo usa cada plantilla, así que lo declara él: `Pack` gana un gancho opcional `required_templates: Callable[[Any], list[TemplateSpec]] | None = None`, que recibe la configuración ya validada, y un método `templates_for(config)` que devuelve `templates` completo si no hay gancho o si `config` es `None`, y si no, lo que diga el gancho. Los cuatro sitios que hoy leen `pack.templates` para exigirlas pasan a `templates_for(tenant.config)`. `Pack.templates` no cambia: sigue siendo el catálogo de lo que el pack puede enviar.

**Salud guardada.** El panel lee la última comprobación guardada, que si es buena vale casi un día. Como ahora puede haberse hecho sin mirar plantillas, cada resultado guarda qué plantillas cubrió. Si el negocio necesita alguna no cubierta, el resultado cuenta como caducado para `daily` y como «sin comprobar» para el paso de plantillas. Un resultado sin ese dato es de la versión anterior, que las miraba todas, y se da por completo. Se descarta borrar el resultado al publicar configuración: habría que hacerlo en cada vía de publicación (panel, terminal, importación) y olvidar una daría un verde falso.

Alternativas descartadas:

- Que la plataforma mire `reminders_enabled`: metería lógica de un pack en la plataforma, contra la regla de arquitectura.
- Hacer que `templates` no bloquee nunca: un negocio con recordatorios se activaría sin poder enviarlos.
- Crear las plantillas en Meta aunque no se usen: obliga a un trámite y una espera sin utilidad en cada alta.

**Cambiar turno.** Con `period` en el estado, `Turn.hours` usa `back_id="back_to_period"` y el título «↩️ Cambiar turno». `_on_hour` lo atiende con `hours(refresh=True)` sin periodo, que ya sabe decidir entre preguntar el turno, dar la lista completa o volver a los días. Sustituye a «Volver» en vez de añadirse porque la página ya puede llegar a 10 filas (7 horas, anterior, siguiente y volver). No se pierde nada: la pregunta del turno ya incluye «📅 Cambiar día».

No hace falta ADR: se respeta la frontera entre plataforma y packs y se amplía el contrato de `Pack` de forma compatible, como ya se hizo con otros ganchos opcionales.

## Constraints

- C-01: La plataforma no menciona ningún campo de configuración de `salon`; `packs/salon` no importa Django ni la plataforma.
- C-02: Toda plantilla que devuelva `required_templates` está en `Pack.templates`; un test lo comprueba para las combinaciones de `salon`.
- C-03: La comprobación de salud de WhatsApp sigue validando el token contra el número aunque no haga falta ninguna plantilla.
- C-04: Ningún nombre real de cliente ni dato de instalación en código, tests, docs, commits o PR.

## Backward compatibility and rollback

- Sin migraciones y sin cambios en `SalonConfig` ni en los documentos guardados.
- Negocios activos con avisos encendidos: misma exigencia para las plantillas que usan. Con los avisos apagados, desaparece un 🔴 que no correspondía a ningún fallo.
- Conversaciones abiertas al desplegar: el estado guardado no cambia de forma y el botón antiguo `back_to_day` se sigue atendiendo en la lista de horas.
- El resultado de salud guardado en la caché gana un campo opcional; los que no lo tienen se siguen leyendo.
- La API del panel no cambia de esquema.
- Vuelta atrás: desplegar la versión anterior. Un `back_to_period` pulsado después de volver atrás lleva al menú, sin error.

## Implementation notes

- Quién ejecuta cada comprobación, sin cambios de credenciales, red ni colas: `web-panel` (activación y pasos del panel) y `worker-periodic` (salud diaria y puerta de demo). La conversación corre en `worker-calendar`. No hay escrituras nuevas.
- `core/pack.py`: gancho y método junto a `templates`. `packs/salon/pack.py`: función que recibe `SalonConfig`.
- `autobot/ops/health.py` (`tenant_health`) y `autobot/ops/check.py` (puerta de demo): `templates_for(tenant.config)`. `whatsapp_template_statuses` ya hace el GET del número antes de mirar plantillas; con la lista vacía no entra en el bucle. No hay que tocarla.
- `autobot/ops/health.py` (`HealthSnapshot`, `daily`, `write_snapshot`, `_snapshot_from`): campo opcional con las plantillas cubiertas (`nombre:idioma`; `None` = todas), que se guarda en el diccionario de la caché. Lo pasan todos los que llaman a `daily` para un negocio (`activation.py`, `panel/services/tenants.py`, `ops/check.py`) y la puerta de demo; mejor con una sola función auxiliar para que no se olvide ninguno.
- Si falla la configuración, `tenancy/registry.py` deja `tenant.pack` en `None`: «sin pack» y «pack que no necesita ninguna» son casos distintos y solo el segundo es «No hacen falta».
- `autobot/tenancy/activation.py`: con pack cargado y la lista de necesarias vacía, `templates_ok` es verdadero aunque la salud no se haya comprobado o tenga `auth`; ese fallo ya lo bloquea `health`. El detalle de la fila lleva el texto de AC-04.
- `autobot/panel/services/setup.py`: `_template_values` y `_check_templates` usan solo las necesarias; con pack cargado y ninguna necesaria, `_check_templates` responde sin llamar a Meta, antes de mirar los secretos (que tienen su propio paso). Hoy `_check_templates` pasa pares `(nombre, idioma)`: validar también `components` ahí es de CHG-12.4; si ya está integrada, se conserva.
- `packs/salon/interactive.py` (`listing`): título de la fila de volver opcional, que pasa a `paginate(back_title=...)`, ya existente en `core/ui.py`.
- `packs/salon/conversation.py`: `_on_hour` atiende `back_to_period`; por la doble pulsación, `_on_period` repite la pregunta y `_on_day` repite la lista de días. En `hours`, la fila se decide con el argumento `period`, no con `state["period"]`, que aún guarda el valor anterior.
- `availability_cache` dura 60 s: los tests de AC-08 avanzan el reloj o invalidan el día.
- Tests: con `salon` real, `tenant_health` consulta también Google Calendar; usa la fixture `salon_setup` (`tests/packs/salon/salon_helpers.py`). En `test_setup.py`, `no_real_health_checks` anula `tenant_health`: AC-05 debe restaurar la real.
- `docs/arquitectura/packs.md` incluye `core/pack.py` por números de línea que ya no apuntan a `Pack`: corregirlo al tocar ese fichero.
- Tests existentes de `test_setup.py` que esperan las dos plantillas usan la plantilla de demo, con los avisos apagados: deben encenderlos de forma explícita (`manual_confirmations_since` es obligatorio con la confirmación manual).

## Tasks

```yaml
- id: CHG-14.1
  title: Exigir solo las plantillas de WhatsApp que usa cada negocio
  depends_on: []
  complexity: normal
  review: true
  scope:
    - "apps/backend/src/core/pack.py"
    - "apps/backend/src/packs/salon/pack.py"
    - "apps/backend/src/autobot/ops/health.py"
    - "apps/backend/src/autobot/ops/check.py"
    - "apps/backend/src/autobot/tenancy/activation.py"
    - "apps/backend/src/autobot/panel/services/setup.py"
    - "apps/backend/src/autobot/panel/services/tenants.py"
    - "apps/backend/tests/core/test_pack_templates.py"
    - "apps/backend/tests/packs/salon/test_config.py"
    - "apps/backend/tests/platform/channels/test_channel_health.py"
    - "apps/backend/tests/platform/tenancy/test_activation.py"
    - "apps/backend/tests/platform/panel/test_setup.py"
    - "apps/backend/tests/platform/ops/test_silence_and_channel_health.py"
    - "docs/arquitectura/config-y-registro.md"
    - "docs/arquitectura/packs.md"
    - "docs/desarrollo/anadir-un-pack.md"
    - "docs/procedimientos/alta-baja-negocio.md"
    - "docs/procedimientos/demo.md"
    - "docs/referencia/alertas.md"
    - "docs/referencia/packs/salon.md"
  brief: |
    Un negocio que no envía avisos debe poder activarse sin plantillas en Meta. Añade a Pack el gancho
    opcional required_templates y el método templates_for(config), decláralo en salon según
    reminders_enabled y manual_confirmations_enabled, y úsalo en los cuatro sitios que hoy exigen
    pack.templates. La salud guardada debe recordar qué plantillas cubrió (AC-05). Lee primero core/pack.py, ops/health.py (tenant_health, daily), tenancy/activation.py
    (checklist) y panel/services/setup.py (_check_templates). Copia el estilo de los ganchos opcionales
    de Pack (health, summary). Evita que la plataforma mire campos de salon y no toques la validación
    de components en setup.py, que es de CHG-12.4. En salon.md, solo la sección de plantillas.
  integrate: pr
  verification:
    panel_alta: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/panel/test_setup.py'"
  acceptance:
    AC-01: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/core/test_pack_templates.py tests/packs/salon/test_config.py'"
    AC-02: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/channels/test_channel_health.py'"
    AC-03: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/tenancy/test_activation.py'"
    AC-04: {verification: panel_alta}
    AC-05: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/panel/test_setup.py tests/platform/channels/test_channel_health.py'"
    AC-06: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/platform/ops/test_silence_and_channel_health.py'"

- id: CHG-14.2
  title: Botón «Cambiar turno» en la lista de horas de salon
  depends_on: [CHG-14.1]
  complexity: normal
  review: true
  scope:
    - "apps/backend/src/packs/salon/conversation.py"
    - "apps/backend/src/packs/salon/interactive.py"
    - "apps/backend/tests/packs/salon/test_conversation.py"
    - "apps/backend/tests/packs/salon/test_salon_channels.py"
    - "docs/referencia/packs/salon.md"
  brief: |
    Quien elige Mañana o Tarde debe poder cambiar de turno con un toque desde la lista de horas. Con
    period en el estado, la fila de volver pasa a ser «↩️ Cambiar turno» (back_to_period) y repite la
    pregunta del turno con los huecos recalculados. Lee primero Turn.hours, _on_hour y _on_period en
    conversation.py, listing en interactive.py y paginate en core/ui.py (ya admite back_title). Copia
    los escenarios de test_conversation.py. Evita añadir una fila más: la página ya llega a 10.
    Actualiza en salon.md el diagrama de estados y la tabla (depende de 14.1 porque ambas tocan ese
    fichero).
  integrate: pr
  verification:
    cambiar_turno: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_conversation.py'"
  acceptance:
    AC-07: {verification: cambiar_turno}
    AC-08: {verification: cambiar_turno}
    AC-09: "bash -c 'cd apps/backend && DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/salon/test_conversation.py tests/packs/salon/test_salon_channels.py'"
```

## Risks and open questions

- CHG-12.4 (aprobada, sin empezar) toca también `packs/salon/pack.py`, `setup.py`, `salon.md` y `alta-baja-negocio.md`. No hay dependencia declarada, por decisión de la persona, que controla el orden: no deben construirse a la vez, y la segunda parte de lo ya integrado por la primera.
- Si alguien enciende los recordatorios en un negocio activo sin plantilla aprobada, los avisos no saldrán hasta que Meta la apruebe. Se ve en el panel al momento y en la salud en la siguiente pasada (AC-05); no se bloquea el guardado.
