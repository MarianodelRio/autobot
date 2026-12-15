# ADR-033 — Seguir más tarde lo que no se sabe si ocurrió

**Estado:** aceptada

## Contexto

Con el ADR-023, si el último intento de un mensaje acababa en `TransientError`, el contacto leía «Ahora mismo no puedo completar tu consulta» y su conversación conservaba el estado. Para una reserva eso es falso a veces: Google puede haber guardado la cita y haberse perdido solo su respuesta. Con el cortacircuitos abierto en el único reintento del trabajo, el cliente insistía, su propia cita le ocupaba el hueco y podía acabar con dos citas, sin que el dueño se enterase de nada. La regla de `AGENTS.md` pide que un efecto ambiguo no se repita a ciegas: hace falta una forma de **averiguarlo después** con la misma clave idempotente, sin que el cliente tenga que adivinar ni repetir nada.

## Decisión

**Una acción nueva, genérica: `ContinueLater`** (`core/actions.py`). El pack la devuelve cuando no sabe si algo ocurrió y su operación se puede repetir con seguridad (la cita tiene un id determinista del evento: si existe, la reconoce; si no, la crea). La plataforma no sabe qué es una cita. El pack sabe que es la última oportunidad por `ctx.last_attempt` (`True` cuando el trabajo no se va a reintentar).

**Qué hace la plataforma** (`runtime/continuation.py`, `process._persist`), todo en la transacción que cierra el evento (tx2):

- Contesta lo que diga el pack («confirmando…») y marca la conversación como ocupada con dos columnas nuevas, `conversation.pending_event_id` y `pending_until`, **fuera de `state`**: ni `menú`, ni la caducidad de 30 minutos, ni un cambio de `state_version` pueden borrarlas. El estado de la conversación queda en `{}` (si algo se pierde, el siguiente mensaje empieza limpio).
- Guarda en `inbound_event.effect_state["continuation"]` el estado con el que el pack recibió el mensaje (el evento ya lo guarda su mensaje original, que se vuelve a leer de `payload`) y encola `continue_event(tenant_id, event_id)`: solo ids, en la cola de `process_event` del negocio, con el candado `conv:<h>` del contacto y programado 10 s después. Mientras espera es un trabajo `todo`: no ocupa hueco de worker.
- Cada ejecución de `continue_event` repite `handle_message` con ese estado y ese mensaje y el **mismo `event_id`**, así que `ctx.idem.event(...)` y el id de la cita no cambian (`ctx.followup` dice cuántas llevan). Un resultado final (cualquiera sin `ContinueLater`) aplica sus respuestas, acciones y estado, y libera la conversación; un `ContinueLater` más (o un `TransientError` que escapa) encola la siguiente tras la espera siguiente (`CONTINUE_WAITS_S`: 10, 30, 60, 120, 180 y 200 s, unos 10 minutos); se acaba la ventana, o el pack falla de otra forma, y responde `Pack.continuation.expired`.
- Mientras tanto, cualquier mensaje del contacto (también `menú` y un botón viejo) recibe solo `Pack.continuation.busy` y deja intacto el seguimiento: no se abre otra operación.
- Las respuestas del seguimiento llevan clave propia (`reply:<evento>:resume:<n>`, no choca con las del mensaje original) y los avisos al dueño, la clave del pack (`ctx.idem.event(...)`, las mismas que si hubiese salido a la primera: una sola vez). Cada final se aplica bajo `select_for_update` de la conversación y solo si el marcador sigue ahí: un trabajo repetido o rescatado por `retry_stalled_jobs` no contesta dos veces.
- Si el trabajo se pierde, el marcador tiene hora límite: el siguiente mensaje (`process_event`) y la barrida de `ops_check` (`_sweep_continuations`, que además reencola el trabajo que falta) ejecutan el mismo final. Con el negocio degradado no hay pack que ejecutar: se espera hasta la hora límite y entonces se suelta la conversación sin decir nada. Un negocio en pausa sigue su seguimiento (la operación ya se aceptó antes).
- La señal de salud del negocio cuenta un `ContinueLater` como fallo, como antes contaba el `TransientError` del último intento.

**Qué declara el pack:** `Pack.continuation = Continuation(busy, expired)` con los dos textos que solo él sabe redactar. Si un pack devuelve `ContinueLater` sin declararlo, el mensaje acaba con el texto de recuperación.

**Migración 0039:** dos columnas nulas y un índice parcial en `conversation` (ya con RLS, sin cambios de políticas ni de permisos). Solo añade.

`cancel` queda como estaba: una cancelación tiene su propio diario de efectos (`ctx.effects`), pide una confirmación del cliente y repetirla no deja nada duplicado. Los packs sin llamadas externas inciertas (`bus`) no usan nada de esto.

## Alternativas consideradas

- **Guardar el seguimiento solo en `conversation.state`:** `menú`, la caducidad y un cambio de versión lo borrarían a mitad de la espera, y el contacto podría abrir una segunda reserva con otra clave.
- **Poner los datos de la reserva en los argumentos del trabajo:** llevarían el nombre del cliente; los trabajos solo llevan ids.
- **Un reintento más largo del trabajo de Procrastinate:** ocupa un hueco de `worker-calendar` mientras espera, y justo ese es el recurso que protege el ADR-023.
- **Consultar a Google antes de contestar al cliente:** con Google caído no se puede, que es el caso.
- **Un sistema de «tareas» general en la plataforma:** más de lo que hace falta; una acción, un trabajo y dos ganchos cubren el caso y los siguientes parecidos.

## Consecuencias

- El cliente nunca lee que ha fallado algo que quizá funcionó, y no puede acabar con dos citas por insistir. El dueño recibe un aviso si pasan 10 minutos sin respuesta de Google, con la advertencia de que la cita puede estar o no en el calendario.
- El aviso final al dueño usa el tipo que ya eligió recibir (en `salon`, `booking_created` o `booking_moved`, con su texto propio y clave idempotente propia): no hay un tipo nuevo que los negocios ya creados tengan que activar.
- La conversación del cliente queda ocupada hasta 11 minutos como máximo en el peor caso; el resto de contactos del negocio no se ven afectados.
- Solo hay un trabajo de seguimiento vivo por operación; lo que sobra de un rescate duplicado acaba en un `return`.

## Cuándo revisarla

- Si otra acción de un pack necesita seguir más tarde y su repetición no es idempotente por sí sola: habría que exigir algo más que la clave del evento.
- Si el seguimiento de 10 minutos no basta en una caída real de Google: ampliar `CONTINUE_WAITS_S` y avisar al cliente de otro modo.
- Si aparece un tercer servicio externo con el mismo problema (ver ADR-023).
