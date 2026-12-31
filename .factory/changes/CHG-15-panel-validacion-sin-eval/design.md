# CHG-15 — El panel valida los formularios sin generar código

## Context

Comprobado en el código y reproducido en local:

- `apps/panel/src/lib/form-validator.ts` usa `@rjsf/validator-ajv8`. Ajv compila cada esquema con `new Function()`.
- `apps/panel/Caddyfile` sirve el panel con `default-src 'self'`, sin `'unsafe-eval'`: el navegador bloquea esa compilación.
- `apps/panel/src/features/onboarding/onboarding-page.tsx` (`handleSubmit`) llama a `validator.validateFormData` antes del `POST /tenants`. El error de compilación llega como error de validación (`.$schema call to Function() blocked by CSP`) y no se envía nada.
- `apps/panel/src/features/tenants/config/editor.tsx` usa el mismo validador para `Form` y `createSchemaUtils`. Con el bloqueo, `isValid()` captura el error, escribe un aviso en consola y responde `false`. Con los dos packs y los dos canales, los valores por defecto que salen de las plantillas son iguales con y sin bloqueo: hoy no falla a la vista.
- Vite en desarrollo y Vitest no aplican la CSP, por eso no se detectó. Con `--disallow-code-generation-from-strings`, los tests del alta fallan como en producción.
- Los esquemas llegan del backend en tiempo de ejecución (`autobot/panel/services/forms.py`, `document_schema`) y el panel saca de ellos subesquemas por sección: no se pueden precompilar al construir la imagen.
- En esta máquina, la suite del panel tiene fallos intermitentes por lentitud **también sin el bloqueo** (en una pasada sin él fallaron 3 de 367, en `data-page`, `onboarding-page` y `datos`).

## Goal and scope

El alta de clientes vuelve a funcionar en el panel desplegado, sin relajar la CSP, y los tests del panel detectan cualquier código que vuelva a generar código.

Dentro: el validador de formularios del panel, sus mensajes en español, la configuración de Vitest, tests y documentación del panel.

Fuera: cambiar la CSP o el `Caddyfile`, la validación del servidor, los esquemas de los packs, y el despliegue (lo hace la persona).

## Acceptance criteria

- AC-01: Dado que la generación de código está bloqueada, cuando se rellenan los campos del alta y se pulsa «Crear cliente», entonces se envía el `POST /tenants` con la configuración completa y no aparece ningún error de validación — verified by: tests del alta.
- AC-02: Dado el alta, cuando un campo obligatorio está vacío (también el que se ha escrito y luego borrado) o un valor incumple su límite (longitud, número de elementos), entonces aparece un mensaje en español junto a ese campo, con el título del campo y no su nombre interno, y no se envía nada; y si el campo borrado es opcional, el alta se envía sin él — verified by: tests del validador y del alta.
- AC-03: Dados los esquemas reales de `salon` y `bus` y sus plantillas, cuando se validan y se calculan sus valores por defecto para WhatsApp y Telegram, entonces la plantilla rellena no da errores, `isValid` elige la rama correcta de un `anyOf`/`oneOf` con `$ref` a `$defs`, no se escribe ningún aviso en consola y los valores por defecto coinciden con los que daba Ajv (guardados como resultado esperado antes de desinstalarlo) — verified by: tests del validador con un fixture de los esquemas.
- AC-04: Dado el fixture de esquemas del panel, cuando el backend cambia un esquema de pack o del documento y el fixture no se actualiza, entonces falla un test del backend — verified by: test del backend.
- AC-05: Dado el editor de configuración, cuando se abre, se cambia un campo y se guarda, entonces se comporta como antes (nada «modificado» al abrir, errores 422 junto a su campo) — verified by: tests del editor.
- AC-06: Dada cualquier ejecución de Vitest en `apps/panel`, cuando algún código llama a `new Function` o `eval`, entonces lanza error y el test falla — verified by: test que comprueba que `new Function` lanza.
- AC-07: Dado el panel construido y servido por Caddy con el `Caddyfile` real, contra el backend local, cuando se crea un cliente de prueba y se abre y guarda su configuración en un navegador, entonces el alta y el guardado funcionan y la consola no muestra violaciones de CSP — verified by: manual.

## Approach

Sustituir Ajv por un validador que **interpreta** el esquema: `@cfworker/json-schema` (MIT), detrás de la interfaz `ValidatorType` de rjsf, en `form-validator.ts`. Las pantallas siguen importando `validator` y no cambian. Se quitan `@rjsf/validator-ajv8` y `ajv-i18n`; los mensajes en español pasan a una tabla propia.

Probado aparte: la librería valida con la generación de código bloqueada sobre los esquemas reales (obligatorios, `minLength`, documento completo). **No** probado: el adaptador de rjsf ni el detalle de mensajes por palabra clave.

Alternativas descartadas:

- Validar solo en el servidor: ya devuelve errores en español por campo, pero rjsf exige un validador y `isValid` decide ramas de `anyOf`/`oneOf`; un validador de relleno puede elegir mal.
- Añadir `'unsafe-eval'` a la CSP: una línea, pero debilita el panel, que maneja credenciales.
- Precompilar validadores: los esquemas son dinámicos.

No hace falta ADR: es un cambio de librería dentro del panel; la regla («el panel no puede generar código») se anota en `docs/desarrollo/panel.md`.

## Constraints

- C-01: La CSP de `apps/panel/Caddyfile` no cambia.
- C-02: La validación del servidor no cambia; la del panel no es la única barrera.

## Implementation notes

**Validador** (`apps/panel/src/lib/form-validator.ts`; se puede partir en mensajes y adaptador):

- Implementar `validateFormData`, `isValid`, `rawValidation` y, si hace falta, `reset`. Tipo en `@rjsf/utils` (`ValidatorType`). Referencia del comportamiento actual: `validator.js` y `processRawValidationErrors.js` de `@rjsf/validator-ajv8` 6.11.1 (léelos antes de desinstalar).
- `errorSchema` sale de `toErrorSchema` de `@rjsf/utils`; `property` con la forma `.business_name`. En un `required`, la propiedad es la del campo que falta.
- La librería no da `params`: la salida trae `keyword`, `instanceLocation`, `keywordLocation` y un texto en inglés. Hay que descartar los errores envoltorio (`properties`, `items`, `$ref`…) y sacar el nombre del campo obligatorio y el límite del esquema en `keywordLocation`, mejor que del texto.
- La librería **escribe propiedades no enumerables en el esquema que recibe** (`__absolute_uri__`, `__absolute_ref__`). Pasarle siempre una copia (`structuredClone`), nunca el objeto de la caché de React Query ni el de `schemaFor`.
- `isValid(schema, data, rootSchema)`: los `$ref` apuntan a `#/$defs/...` de la raíz; la copia que se valida necesita esos `$defs`. El caso `bus`/`salon` usa además `discriminator`, que se puede ignorar porque va con `oneOf` y `const`.
- **Datos con `undefined`**: la librería lanza `Instances of "undefined" type are not supported` si una clave vale `undefined`, y rjsf deja así los campos borrados. En `validateFormData`, `isValid` y `rawValidation`, validar una copia de los datos sin las claves `undefined` (para que salte `required`, como con Ajv) y con los elementos `undefined` de un array convertidos en `null` (conserva las posiciones). No modificar el objeto del formulario. Si el dato entero es `undefined` (rjsf puede llamar así a `isValid` al elegir rama de un `anyOf`), no llamar a la librería y responder lo mismo que Ajv; fijarlo con un test antes de desinstalarlo.
- **Tuplas**: `_fixed_items` (en `forms.py`) convierte `prefixItems` en `items: [...]` con `additionalItems: false`, sintaxis de draft-07. Con `2020-12` se comprueban los tipos por posición, pero un elemento de más no da error. Cubrir `reminder_window_hours` en los tests (tipo erróneo y elemento de más) y ajustar el borrador o el adaptador si no falla.
- Formatos en los esquemas actuales: `date`, `date-time`, `uri`, `uuid`. Borrador `2020-12`. `patterns` de Pydantic se evalúan con la bandera `u`.
- Validar con `shortCircuit` desactivado, para mostrar todos los errores.
- Mensajes en español al menos para `required`, `type`, `minLength`, `maxLength`, `minItems`, `maxItems`, `uniqueItems`, `minimum`, `maximum`, `exclusiveMinimum`, `pattern`, `format`, `enum` y `const`; el resto, «valor no válido».

**Bloqueo en los tests** (`apps/panel/vite.config.ts`, bloque `test`): `pool: "vmForks"` con `execArgv: ["--disallow-code-generation-from-strings"]` (con `vmThreads` no se aplica ese flag). Comprobado: así fallan hoy los tests del alta. La suite pasa de unos 96 s a unos 178 s en esta máquina. Actualizar el comentario del `pool`. Los tests del alta ya fijan 20 s de margen; si otros fallan por tiempo, subir `testTimeout` en la configuración en vez de quitar el bloqueo.

**Fixture de esquemas**: un JSON en `apps/panel/src/lib/` con, por pack, `document_schema`, `ui_schema`, `pack_template` y `template_blank_fields` (todas en `autobot/panel/services/forms.py`; solo datos de demo). CI no ejecuta los tests del backend si el PR solo toca `apps/panel/` (`deploy/scripts/ci_cambios.py`): un fixture editado a mano no se detectaría hasta el siguiente cambio del backend. Se acepta. El test del backend que lo compara (en `apps/backend/tests/`, sin BD) explica en su fallo cómo regenerarlo. Biome puede querer formatearlo: excluirlo o generarlo ya formateado.

**Comprobación manual (AC-07)**: `pnpm -C apps/panel build`; backend local en `127.0.0.1:8000`; Caddy (imagen `caddy` que fija `apps/panel/Dockerfile`) con `--network host --add-host web-panel:127.0.0.1`, montando `apps/panel/Caddyfile` en `/etc/caddy/Caddyfile` y `apps/panel/dist` en `/srv`; abrir `http://127.0.0.1:8080`. No está probado que el login local funcione así; si no, ajustar la receta, no la CSP.

**Escrituras**: ninguna nueva. El alta usa el `POST /tenants` existente, desde el proceso `web-panel`.

**Docs**: `docs/desarrollo/panel.md` (validador, prohibición de generar código, tests con bloqueo).

## Backward compatibility and rollback

No cambian API, base de datos ni documentos guardados. Los documentos existentes se abren con el mismo editor (AC-03, AC-05). Para volver atrás basta con desplegar la versión anterior del panel. Llegar a producción requiere una versión nueva y el despliegue de la persona.

## Tasks

```yaml
- id: CHG-15.1
  title: El alta de clientes funciona en el panel desplegado
  depends_on: []
  complexity: normal
  review: true
  scope: ["apps/panel/**", "apps/backend/tests/**", "docs/desarrollo/panel.md"]
  brief: |
    Cambiar el validador de formularios por uno que no genere código y ejecutar Vitest con la generación bloqueada.
    Leer primero: apps/panel/src/lib/form-validator.ts, las notas de implementación de este diseño y onboarding-page.tsx.
    Empezar por el bloqueo en vite.config.ts y ver fallar los tests del alta.
    No tocar la CSP ni la validación del servidor; pasar a la librería copias del esquema y de los datos (sin undefined).
    Crear: fixture en apps/panel/src/lib/, apps/backend/tests/repo/test_fixture_esquemas_panel.py,
    form-validator.test.ts y sin-generar-codigo.test.ts en apps/panel/src/lib/.
  acceptance:
    AC-01: "pnpm -C apps/panel exec vitest run src/features/onboarding"
    AC-02: "pnpm -C apps/panel exec vitest run src/lib/form-validator.test.ts src/features/onboarding"
    AC-03: "pnpm -C apps/panel exec vitest run src/lib/form-validator.test.ts"
    AC-04: "uv run --directory apps/backend pytest tests/repo/test_fixture_esquemas_panel.py"
    AC-05: "pnpm -C apps/panel exec vitest run src/features/tenants/config"
    AC-06: "pnpm -C apps/panel exec vitest run src/lib/sin-generar-codigo.test.ts"
    AC-07: manual
```

## Risks and open questions

- El adaptador puede diferir de Ajv en algún caso de `anyOf`/`oneOf` (por ejemplo, el precio de un servicio). Lo cubren AC-03 y AC-05.
- La suite del panel ya falla a ratos en esta máquina; el bloqueo la hace más lenta y puede empeorarlo.
- Los tests no usan un navegador real: AC-07 es la única prueba con la CSP de verdad.
