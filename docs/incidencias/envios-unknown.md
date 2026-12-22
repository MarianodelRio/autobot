# Envíos `unknown` o `failed`

## Síntoma

En el panel, Incidencias muestra una incidencia con envíos como casos: `outbound_ambiguous` (envíos `unknown` sin decidir desde hace más de 20 minutos), `outbound_rejected:<clase>` (envíos `failed` rechazados por el proveedor, una incidencia por clase de error), `outbound_stuck` (pendientes demasiado antiguos para reencolarlos) o `notification_failed` (avisos al dueño fallidos, ambiguos o caducados). `unknown` puede significar que el proveedor aceptó el envío aunque la conexión se cortase.

Antes de que intervenga una persona, la plataforma concilia sola ([ADR-026](../arquitectura/adr/ADR-026-conciliacion-de-envios-ambiguos.md)): un estado de entrega de Meta lo pasa a `sent` y, si a los 10 minutos no hay evidencia, `reconcile_unknown` lo **reenvía una sola vez** (respuestas, menús, disculpas y recordatorios; un duplicado es inocuo), salvo un envío cuyo estado de entrega ya está guardado y espera a aplicarse (se resuelve solo) y salvo una respuesta a la que el contacto ya ha visto contestar después: esa se cierra sola como caducada, sin reenviarla. Si el reenvío vuelve a ser ambiguo, o es una clase que no admite duplicados, se queda `unknown` y a los 20 minutos es un caso de `outbound_ambiguous`: ahí sí decide una persona. Esa incidencia es una condición: se cierra sola cuando no queda ningún envío sin decidir.

## Diagnóstico

1. Abre la incidencia en el panel: cada caso muestra estado, canal, fecha y, si fue rechazado, la clase de error con su título y consejo (nunca el cuerpo de la respuesta del proveedor). El panel oculta el contenido y el id del proveedor por privacidad; muestra la elegibilidad y el motivo de cada acción. Cada adaptador traduce el error a una clase con su consejo en español (`ops/send_errors.py`): `outside_window` (WhatsApp 131047: fuera de la ventana de 24 h, solo con plantilla), `undeliverable` (número no válido o sin WhatsApp), `blocked` (la persona bloqueó el bot), `auth` (credencial rechazada), `rate` (límite del proveedor; se reintenta solo), `marketing_declined`, `spam_limit`, `country_restricted` (WhatsApp 130497: Meta no permite a la cuenta escribir a ese país) y `other` (con el código).
2. Comprueba en el panel del proveedor (Meta, Telegram) o con el destinatario si el mensaje llegó.
3. `expired` no es un fallo: el mensaje pasó su plazo (30 minutos una respuesta, hasta 24 h un recordatorio) sin que el proveedor lo aceptara y no se envió. No hay nada que resolver; una respuesta caducada ya generó su disculpa. Si hay muchos a la vez, es una caída del proveedor: ver [caída de un proveedor](#caida-de-un-proveedor).
4. `failed` es distinto de `unknown`: las acciones de resolución no admiten mensajes `failed` (ver [envíos rechazados](#envios-rechazados)).

## Arreglo

```mermaid
flowchart TD
    U(["envío unknown<br/>> 10 min"]) --> Q{"¿llegó?<br/>(panel del proveedor<br/>o destinatario)"}
    Q -->|sí| MS["Marcar enviado → sent"]
    Q -->|no| W{"¿sigue teniendo<br/>sentido enviarlo?"}
    W -->|sí, y un duplicado<br/>es aceptable| RS["Reenviar → pending<br/>(puede duplicar)"]
    W -->|no| DI["Descartar → discarded"]
    Q -->|no se puede saber| DI
```

1. **Marcar enviado**, si llegó y lleva más de diez minutos en `unknown`: da por buena la entrega y pasa a `sent`.
2. **Reenviar**, si no llegó, lleva más de diez minutos en `unknown` y el payload y el canal siguen disponibles: confirma la posibilidad de duplicado.
3. **Descartar**, si no hay que enviarlo ni confirmarlo (el momento ya pasó, o no se puede saber y no compensa el riesgo de duplicado): sin espera mínima, pasa al estado final `discarded` (deja de salir en Incidencias, no se reenvía y la conciliación lo ignora; no cuenta como fallo). Queda auditado (`outbound.discard`). Si más tarde llega un estado de entrega que demuestre que sí salió, pasa a `sent`. Se consulta después en la actividad del negocio, filtrando por los envíos con error.
4. **Descartar todos**, en la propia incidencia `outbound_ambiguous`: descarta de una vez todos los envíos sin decidir del negocio (los que la incidencia muestra como casos; uno de menos de 20 minutos aún no lo es y no se toca). No envía nada, a diferencia del reenvío en bloque retirado. Un solo registro de auditoría `outbound.discard_all` con el número de envíos.

Tras cada decisión la incidencia se reevalúa en el acto: si no queda ningún envío sin decidir, se cierra sin esperar a la siguiente comprobación.

5. Si el panel no es accesible, en la VPS como `deploy`, en `/srv/autobot`:

    ```bash
    deploy/scripts/manage.sh outbound_resolve <id> --mark-sent --confirm
    deploy/scripts/manage.sh outbound_resolve <id> --resend --confirm
    deploy/scripts/manage.sh outbound_resolve <id> --discard --confirm
    ```

    Sin `--confirm` el comando explica el riesgo y no hace nada. Desde el portátil: `make prod-manage HOST=<host> CMD="outbound_resolve <id> --mark-sent --confirm"`.
6. Para un `failed` permanente: queda registrado; corrige la causa para envíos futuros y comprueba con un **nuevo envío autorizado** que el canal funciona.

!!! warning "Prohibido"
    No reencoles el envío anterior, no edites filas SQL ni crees otra clave de idempotencia para el mismo efecto. Reenviar es una acción sobre datos de producción: requiere aprobación humana.

## Envíos rechazados

`outbound_rejected:<clase>` es un **evento**: el proveedor rechazó uno o más envíos (estado `failed`) y no hay nada que reintentar sobre ellos. La incidencia agrupa los rechazos del negocio por clase y dice qué significa cada una (`ops/send_errors.py`): `outside_window` (fuera de la ventana de 24 h de WhatsApp: solo con plantilla aprobada), `undeliverable` (🟡), `blocked` (🟡), `marketing_declined` (🟡) —estas tres son causas del destinatario: solo en el panel y el resumen diario, sin aviso por Telegram—, `spam_limit`, `country_restricted`, `expired_payload`, `channel_disabled`, `rate` y `other`. Un rechazo por credencial no abre esta incidencia: es la condición `auth` ([negocio o canal](negocio-o-canal.md)).

1. Lee el consejo de la clase. Si apunta a una causa nuestra (plantilla que falta, canal desactivado, calidad del número), corrígela para los envíos futuros.

    `country_restricted` (WhatsApp 130497): Meta no deja a la cuenta escribir a números de ese país, tampoco para responder ni para avisar del error. Meta cita Brasil e Indonesia para cuentas de otros países, y también hay límites por categoría de negocio. Si el país no es habitual para el negocio, avísale por si quiere atender a esa persona por otra vía (teléfono, correo). Si es un país donde atiende normalmente, es urgente: revisa el estado de la cuenta y la dirección del portfolio en Meta y, si la restricción parece un error, escribe a su soporte (Direct Support) con el id del número, el país y el id del mensaje.
2. Pulsa **«Lo he revisado»**: la incidencia se cierra y guarda como marca la fecha del rechazo más reciente que el panel mostraba. Solo un rechazo posterior la vuelve a abrir, con «N nuevos desde tu revisión»; avisa por Telegram como mucho una vez por hora. La hora de cada caso es cuándo pasó a `failed`, no cuándo se creó el envío. Si los casos desaparecen solos (p. ej. un estado posterior confirma que llegó), la incidencia se cierra sola.
3. Los envíos revisados siguen en la actividad del negocio (filtro de envíos con error).

## Caída de un proveedor

Si salta `provider_outage` (🟠), Meta o Telegram no responden. No hay que hacer nada con cada mensaje: se reintentan solos, con espera de hasta 5 minutos, mientras no caduquen (una respuesta, a los 30 minutos; un recordatorio, hasta 24 h o 30 minutos antes de la cita). Mientras el cortacircuitos está abierto no se llama al proveedor: una sonda de solo lectura cada minuto detecta la recuperación y lo cierra. Los mensajes en espera no vuelven todos a la vez: cada uno suma una espera aleatoria (una respuesta, de 0 a 30 s; un recordatorio, de 15 a 90 s) y las respuestas tienen prioridad en la cola sobre los recordatorios. Durante la caída, y 20 minutos después, no saltan las alertas `health:whatsapp_unavailable` / `health:telegram_unavailable` de cada negocio: solo `provider_outage`.

1. Comprueba el estado del proveedor (página de estado de Meta o de Telegram).
2. Al recuperarse, los envíos pendientes salen solos y la alerta se resuelve sola. Las respuestas caducadas se sustituyen por una disculpa por contacto (como mucho una cada 6 horas) y quedan `expired`.
3. Los recordatorios `expired` cuya cita sigue por delante los revive el siguiente barrido del calendario (`calendar_sweep`), sin intervención.
4. Si la alerta no se resuelve aunque el proveedor funcione, mira los logs de `worker-outbound` (`provider … breaker opened/closed`) y recuerda que reiniciar ese worker deja el cortacircuitos cerrado.

## Avisos retenidos

Si el dueño de un negocio no ha conectado su chat de avisos, los avisos quedan `held` (no `failed`) y, si es un negocio real y activo, salta `owner_unlinked` (🟡, solo en el panel y el resumen diario), con esos avisos como casos. Genera un enlace de invitación en la ficha del negocio y pide al dueño que lo abra: al conectar, los avisos de menos de 2 horas salen solos y los más viejos caducan. No hay que resolver nada a mano.

## Verificación

- `unknown`: el mensaje queda en `sent`, `discarded` (descartado, también con «Descartar todos») o tiene una nueva entrega confirmada, y Logs, pestaña Operador, registra la resolución.
- `failed`: el registro permanece en ese estado, la incidencia está revisada y el nuevo envío autorizado confirma que la causa se corrigió.
- No se crearon duplicados.

## Relacionado

- Por qué no se reintenta a ciegas y cómo se garantiza la idempotencia: [efectos e idempotencia](../arquitectura/efectos-e-idempotencia.md).
- [Cola y latido](cola-y-latido.md), [alertas](../referencia/alertas.md).
