<!-- factory-template: docs/product.md@1 -->
# Producto

Qué es Autobot, para quién y qué no es. Léela al diseñar un cambio. Es un resumen para agentes: el detalle está en la [visión general](arquitectura/vision-general.md) y en las páginas que enlaza.

## Qué es

Una plataforma multi-negocio que atiende con un bot a los clientes de pequeños negocios, por **un canal por negocio** (WhatsApp o Telegram). La lógica de cada tipo de negocio vive en un pack: hoy `salon` (peluquería, reservas sobre Google Calendar, [pack salon](referencia/packs/salon.md)) y `bus` (horarios de autobús, [pack bus](referencia/packs/bus.md)).

Alrededor de los packs hay:

- un **bot de demo**, por WhatsApp y Telegram, para enseñar los packs a posibles clientes ([bot de demo](arquitectura/bot-de-demo.md));
- un **bot de avisos** para el dueño del negocio ([bot de dueños](arquitectura/bot-de-duenos.md));
- un **panel** interno, solo por túnel SSH, con el que se dan de alta y se operan los negocios ([panel](arquitectura/panel.md)).

## Para quién

- **Clientes finales** de cada negocio: hablan con el bot por el canal del negocio.
- **Dueños de pequeños negocios** (peluquerías, líneas de autobús): reciben avisos y configuran lo suyo a través del operador.
- **El operador** de la plataforma, una sola persona: da de alta negocios, sube datasets y vigila incidencias desde el panel. La plataforma está dimensionada para pocos negocios ([capacidad y crecimiento](arquitectura/capacidad-y-crecimiento.md)).

## Qué no es

- No es un chatbot de propósito general: el bot nunca adivina en silencio; o hay una respuesta única, o pregunta.
- No es autoservicio: los negocios no se dan de alta solos ni tienen acceso al panel.
- No tiene un canal compartido: cada negocio tiene su número o su bot (salvo el bot de demo).
- La plataforma no sabe de citas ni autobuses, y los packs no saben qué canal se usa.

## Flujos principales

- Un mensaje entra por webhook, se guarda, se procesa en el pack y la respuesta sale por la cola de envíos ([vida de un mensaje](arquitectura/vida-de-un-mensaje.md)).
- Alta y configuración de un negocio desde el panel ([alta y baja](procedimientos/alta-baja-negocio.md), [ADR-027](arquitectura/adr/ADR-027-alta-y-configuracion-en-una-pestana.md)).
- Datasets de un pack (horarios de `bus`) subidos a una biblioteca y copiados al cliente ([horarios de bus](procedimientos/horarios-bus.md), [ADR-013](arquitectura/adr/ADR-013-biblioteca-de-conjuntos-de-datos.md)).
- Incidencias y alertas al operador ([alertas](referencia/alertas.md), [incidencias](incidencias/README.md)).
