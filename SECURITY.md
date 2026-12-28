# Política de seguridad

## Versiones soportadas

Solo se mantienen correcciones de seguridad sobre la rama `main` (la versión desplegada en producción). No se mantienen ramas de versiones anteriores en paralelo.

## Cómo comunicar una vulnerabilidad

**No abras un issue público** para informar de un fallo de seguridad.

Usa el canal privado de GitHub en la pestaña **Security → Advisories → Report a vulnerability** de este repositorio.

Para ayudarnos a reproducir y resolver el problema con rapidez, incluye en la medida de lo posible:

- Descripción clara del fallo y del componente afectado.
- Pasos para reproducirlo o prueba de concepto mínima.
- Impacto estimado (qué dato, permiso o límite de aislamiento queda expuesto).

Revisaremos el aviso y responderemos por el mismo hilo privado de GitHub.

## Alcance

Quedan dentro de alcance el código del backend, el panel de operación, la configuración de contenedores y los workflows de CI de este repositorio.

Quedan fuera de alcance:

- Pruebas destructivas o de denegación de servicio contra servicios de terceros (Meta, Telegram, Google) o contra instancias reales en producción.
- Vulnerabilidades en dependencias exclusivas de desarrollo que no forman parte de las imágenes de producción.
- Ingeniería social o acceso físico.

## Arquitectura de seguridad

El resumen de defensas, cifrado de secretos, aislamiento por negocio (RLS) y controles de CI está documentado en [`docs/arquitectura/seguridad-y-secretos.md`](docs/arquitectura/seguridad-y-secretos.md).
