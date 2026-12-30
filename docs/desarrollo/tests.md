# Tests

Cómo está organizada la batería de tests del backend y del panel, cómo ejecutar uno solo y cómo se escribe el **escenario de conversación** que exige cada pack. Léelo antes de añadir o cambiar un test, o un flujo de conversación.

## Carpetas

Los tests viven en `apps/backend/tests/` y se reparten por lo que prueban, no por si son unitarios o de integración ([ADR-010](../arquitectura/adr/ADR-010-estructura-del-repo.md)).

```mermaid
flowchart TB
    subgraph SIN["sin base de datos · make test-fast"]
        C["core/"] ~~~ PK["packs/&lt;pack&gt;/<br/>escenarios de conversación"] ~~~ CT["contract/<br/>proveedores simulados"]
    end
    subgraph CON["con PostgreSQL · make test"]
        PL["platform/<br/>channels · runtime · tenancy<br/>owner · ops · panel"] ~~~ ISO["isolation/<br/>RLS entre negocios"] ~~~ TL["tools/ · repo/"]
    end
    SIN ~~~ CON
```

| Carpeta | Qué prueba |
|---|---|
| `core/` | `core/`: contrato de packs, conversación, límites, utilidades. Sin BD. |
| `packs/<pack>/` | Cada pack, incluido su escenario de conversación (`bus/test_escenarios.py`; en `salon`, `test_booking.py` y los de gestión). |
| `platform/{channels,runtime,tenancy,owner,ops,panel}/` | `autobot/`, agrupado por dominio. Casi todos usan BD. |
| `contract/` | El contrato con cada proveedor externo simulado: WhatsApp, Telegram y Google Calendar. |
| `isolation/` | El test genérico de RLS: ver [Migraciones y RLS](migraciones-y-rls.md). |
| `tools/` | Los scripts de operación de `apps/backend/src/tools/` y `deploy/scripts/`. |
| `repo/` | Coherencia del repositorio (ver más abajo). |
| `fixtures/` | Payloads de WhatsApp y Telegram, y el `toy_pack`. |
| `helpers/` | Utilidades compartidas (`integration.py`). |

## Marcadores

`pyproject.toml` ejecuta pytest con `--strict-markers`: un marcador no declarado falla.

- `db`: el test necesita PostgreSQL. `conftest.py` lo añade solo a todo test que pide `django_db`; no se marca a mano.
- `contract`: contrato con un proveedor simulado. Se añade solo a todo lo que está bajo `tests/contract/`.

Los tests con BD usan `pytest.mark.django_db(transaction=True, databases=["default", "owner"])` cuando los datos deben confirmarse de verdad, como en producción.

## Ejecutar tests

```bash
make test-fast    # pytest -m "not db": sin base de datos
make test         # toda la suite; necesita la BD local (make local)
make check        # lint, tipos, import-linter y toda la suite
```

Para un solo fichero o un solo test, desde `apps/backend`:

```bash
cd apps/backend
DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/bus/test_escenarios.py
DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest tests/packs/bus/test_escenarios.py::test_otro_dia
DJANGO_SETTINGS_MODULE=config.settings_dev uv run pytest -k "otro_dia and telegram" -m "not db"
```

Los tests con BD usan `test_<nombre>`, que crea `init-roles.sh` junto con los roles. Aplican las migraciones como `fp_owner`, ejecutan `apply_grants` y consultan como `fp_app`, es decir, bajo RLS.

En local se pasan solo los tests afectados por el cambio: en la Software Factory, `swfactory task verify` ejecuta `make test-afectados` (el `quick` del check `test`), no `make test`, que queda para la CI (`ci = true`). Si `main` avanza en ficheros que la tarea no toca, no los repite (`[verify] after_update = "ci"`). `swfactory check` y `/factory-quick` no pasan tests: ahí se ejecuta `make test-afectados` a mano. La suite entera la garantiza la CI del PR, y no se integra un PR sin la CI en verde.

### `make test-afectados`

Elige los tests a partir de los ficheros que difieren de `origin/main` (con lo no confirmado y los ficheros nuevos). La regla vive en `apps/backend/tests/helpers/afectados.py` y la comprueba `tests/repo/test_afectados.py`:

| Si cambia… | Se pasan |
|---|---|
| Algo común: un `conftest.py`, `pyproject.toml`, `uv.lock`, `src/config/`, `src/autobot/db/`, una migración, un `apps.py` o `urls.py`, `tests/fixtures/`, `deploy/postgres/` | Toda la suite |
| Un módulo Python de `src/` o de `tests/` | Los tests que lo importan, directamente o a través de un solo módulo intermedio de `src/`. Los helpers de `tests/` no cuentan como intermedios. El grafo de imports sale de `grimp`, el mismo de `import-linter` |
| Cualquier fichero de `src/packs/` | Además, los tests transversales: los que importan `packs.registry` directamente (o con helpers de `tests/` entre medias), porque recorren todos los packs, como `tests/platform/panel/test_forms.py`. Salen del mismo grafo, no de una lista fija |
| Otro fichero dentro de un paquete de `src/` (plantillas, YAML) | Como si cambiara todo ese paquete |
| Cualquier otro fichero (`docs/`, `deploy/`, `Makefile`…) | Los tests cuyo código cita su nombre o su carpeta |

El límite de un intermedio es deliberado: con profundidad libre, un cambio en un pack selecciona más de la mitad de la suite. Los tests transversales cubren el caso que ese límite dejaba fuera (`test_forms.py` → `packs.registry` → `packs.bus.pack` → `packs.bus.config`).

Si la rama no contiene `origin/main` (`git merge-base --is-ancestor`), avisa por stderr: «test-afectados: la rama va N commits por detrás de origin/main; integra origin/main antes de verificar», y sigue. Lo que ya está en `main` y choca con el cambio no se ve hasta integrarlo, elija la selección lo que elija. No hace `git fetch`: usa el `origin/main` que haya, y sin `origin/main` no avisa.

Es una heurística con límites conocidos: no ve los imports dinámicos ni lo que Django carga por nombre (señales, tareas, URLs incluidas con texto), y de un fichero no Python fuera de `src/` solo encuentra los tests que citan su nombre o su carpeta. Puede dejar fuera algún test, y para eso está la suite entera de la CI. Si no elige ninguno, dice «0 tests afectados (la suite entera la pasa la CI del PR)» y no falla.

Con más de 8 ficheros de test, o con la suite entera, reparte los tests en `TEST_WORKERS` procesos (3 por defecto; `make test-afectados TEST_WORKERS=2` si el equipo va justo) y antes crea sus bases con `make test-db`. En un equipo de 4 núcleos, la suite entera tarda unos 9 minutos con 3 procesos, y uno más apenas gana tiempo. Si el cambio toca `apps/panel/`, pasa también los tests del panel (`make test-panel`). Dentro de `swfactory task verify` va de uno en uno entre tareas (`[verify] exclusive`), así que nunca coinciden dos suites; lanzado a mano fuera de `verify` no hace esa cola, y con muchos ficheros se sumaría a la de otra tarea: en una tarea, los tests se pasan a mano solo los ficheros que se tocan, y lo demás lo hace `verify`.

### Worktrees de Orca

Cada tarea de la Software Factory va en su propio worktree, y varias pueden pasar la suite a la vez contra el mismo PostgreSQL local. Para que no se pisen, en un worktree enlazado de git la base de test lleva un sufijo sacado de su ruta (`test_autobot_<hash>`; la regla está en `apps/backend/tests/helpers/bd_worktree.py`). El checkout principal sigue usando `test_autobot`.

La CI ejecuta `pytest -n 4 --dist loadfile` (pytest-xdist); en local, `make test` va en un solo proceso y `make test-afectados` usa varios si hay muchos tests. Cada worker usa su propia base, `test_autobot_gw0` a `gw3`: `fp_app` no puede crear bases, así que `init-roles.sh` las crea con `POSTGRES_TEST_DB_WORKERS=4`. Sin esa variable (como en producción) no crea ninguna. `--durations=30` deja en el log de la CI los tests más lentos.

Los contenedores, sus puertos y el volumen de PostgreSQL sí son comunes a todos los worktrees (mismo proyecto de Compose): por eso `make up`, `make down`, `make local` y `make dev-reset` se niegan a correr fuera del checkout principal.

`orca.yaml`, en la raíz, tiene los hooks de cada worktree; `swfactory` los ejecuta al crear el de una tarea (el setup, en la terminal del agente antes de arrancarlo) y al limpiarlo (el archive), y Orca al crear uno a mano. El setup enlaza el `.env` del checkout principal (lo necesita `docker compose`), instala las dependencias del panel y del backend y crea la base con `make test-db`, que necesita el contenedor `db` levantado (`make up`). Si no lo estaba, se repite `make test-db` en el worktree; sin la base, `make test` se detiene con un mensaje que lo dice. Antes de los checks, `swfactory task verify` ejecuta `make test-db-lista` (`[verify] ready`): si `db` no responde o falta la base, lo da como entorno sin preparar y no como test rojo. Con `[verify] exclusive = true` solo corre un `verify` a la vez entre todas las tareas, para que dos suites enteras no compitan por la CPU. Al limpiar el worktree, el archive ejecuta `make test-db-drop`, que borra su base y las de sus workers: lo hace `swfactory task cleanup` (automático tras el merge, `[git] cleanup = "always"`); Orca solo lo ejecuta si se pide (`--run-hooks`), así que en un worktree que no es de una tarea la base se borra a mano con el mismo comando antes de quitarlo.

## Qué hacen `conftest.py`, `helpers/` y `toy_pack`

`apps/backend/tests/conftest.py`:

- `django_db_setup` apunta todos los alias a la base de pruebas, migra como `fp_owner` y reaplica los permisos.
- `_flush_as_owner` hace que el vaciado entre tests transaccionales lo ejecute `fp_owner`, porque `fp_app` no puede `TRUNCATE`.
- `_block_external_network` hace fallar cualquier conexión que no sea a localhost: ningún test llama a Meta, Google o Telegram.
- `_render_scenarios_with_both_adapters` registra el renderizado con los dos adaptadores de canal en los escenarios (ver abajo).
- `reset_channel_limits` reinicia los límites en memoria de los bots de demo y de dueños.
- `tenants` siembra configuración versionada y secretos cifrados; `clean_jobs` limpia las tablas de Procrastinate, que el vaciado no toca.

`tests/helpers/integration.py` reúne lo común de los tests de integración del runtime: negocios de WhatsApp, Telegram y demo, envío de webhooks con credenciales válidas (`wa_text`, `wa_press`, `post_wa`, `post_tg`), `drain` para procesar la cola, y los proveedores simulados con `httpx.MockTransport`.

`tests/fixtures/toy_pack/` es un pack mínimo que no está en `packs.registry`. Ejercita el arnés de conversación y el runtime sin depender de `salon` ni de `bus`; sirve también de ejemplo mínimo en [Añadir un pack](anadir-un-pack.md).

## Escenarios de conversación

Cada pack debe tener su escenario de conversación, y cada cambio de su flujo lo actualiza (`AGENTS.md`). El arnés está en `apps/backend/src/core/testing/harness.py` (`Conversation`). Reproduce cada turno como `process_event`, pero sin base de datos ni red:

```mermaid
flowchart LR
    T["chat.send / chat.press"] --> E["estado efectivo<br/>+ orden «menu»"] --> H["pack.handle_message"]
    H --> PS{"plan_sends<br/>(estricto)"}
    PS -->|fuera de límites| F["el test falla"]
    PS --> RN["render con WhatsApp<br/>y con Telegram"]
    RN --> A["acciones del pack"] --> X["Turn.expect(...)"]
```

Respuestas y estado pasan por JSON, como pasarían por `outbound_message.payload` y `conversation.state`.

### Cómo se escribe

Se crea una `Conversation` con el pack, su config y sus datos, y se envían textos (`send`) o pulsaciones (`press`). Cada llamada devuelve un `Turn` con `.expect(...)` encadenable:

```python
@pytest.fixture(params=["whatsapp", "telegram"])
def canal(request: pytest.FixtureRequest) -> ChannelType:
    return request.param


def charla(canal: ChannelType, datos: Datos | None = None, now: str = MIERCOLES) -> Conversation:
    return Conversation(pack, config=CONFIG, data=datos or datos_demo(), channel=canal, now=now)


def test_otro_dia(canal: ChannelType) -> None:
    chat = charla(canal)
    hasta_dias(chat)
    chat.press("dia:2026-09-24")
    chat.press("otro_dia").expect(list_includes="Mañana · jue 24/09")
    chat.press("dia:2026-09-25").expect(text_contains="📅 Viernes 25/09", buttons=RESULTADO)
```

Ejemplo de `tests/packs/bus/test_escenarios.py`. Puntos a tener en cuenta:

- **Se parametriza por canal** (`whatsapp` y `telegram`): el mismo escenario corre dos veces.
- `press(id)` exige que el id se haya ofrecido antes en una respuesta; pulsar un botón inexistente falla.
- `expect` admite `text`, `text_contains`, `buttons`, `rows`, `list_includes` y `nothing`. Para lo demás, se inspeccionan `turn.replies` y `chat.state`.
- `chat.now(...)` mueve el reloj. `chat.replay()` reprocesa el último mensaje con el mismo id de evento, como un reintento tras una caída.
- Las acciones del pack se leen en `chat.notifications`, `chat.metrics`, `chat.proactive` y `chat.actions`. `chat.run_periodic(nombre)` ejecuta un `Periodic`.
- Si el pack necesita calendario, se pasa `calendar=` con un doble en memoria (`salon` usa `FakeCalendar`, en `packs/salon/testing.py`).
- `chat.pending` dice si el pack respondió `ContinueLater` ([ADR-033](../arquitectura/adr/ADR-033-seguir-mas-tarde-lo-que-no-se-sabe-si-ocurrio.md)); `chat.resume()` ejecuta una vuelta del seguimiento (mismo mensaje, mismo id de evento) y, agotadas las esperas o pasada la ventana con `chat.now(...)`, contesta el `expired` del pack. Un mensaje durante la espera recibe el `busy`.
- `attempts=N` simula los reintentos de un `TransientError` antes del texto de recuperación.

`salon` define la fixture en `tests/packs/salon/conftest.py` y sus escenarios la usan sin más:

```python
def test_full_booking(salon: Conversation) -> None:
    choose(salon)
    salon.send("Lucía García").expect(text_contains="¡Tu cita está confirmada!")
    assert salon.notifications[0].kind == "booking_created"
```

### Cómo comprueban los límites de canal

Hay dos capas, y las dos están en el arnés:

- **Límites comunes** (`core/limits.py`): botones ≤ 3, filas de lista ≤ 10, textos ≤ 4 096, ids ≤ 64 bytes, y los límites de títulos y cabeceras. Los aplica `plan_sends(strict=True)`; una respuesta fuera de límites lanza `LimitError`.
- **Renderizado real**: el `conftest.py` raíz añade `autobot.channels.testing.check_rendering` a `core.testing.harness.RENDER_CHECKS`. Cada respuesta y cada mensaje proactivo se renderizan con los adaptadores de WhatsApp y Telegram y se serializan a JSON. `core` no puede importar los adaptadores, y por eso el registro se hace desde el `conftest.py`.

Quien escribe un escenario no comprueba los límites a mano: salen gratis al usar `Conversation`. Un test del propio mecanismo está en `tests/fixtures/toy_pack/test_harness.py` (`test_reply_out_of_limits_fails_the_test`).

## Fixtures de payloads de canal

`tests/fixtures/whatsapp/` y `tests/fixtures/telegram/` guardan cuerpos de webhook (`text.json`, `button_reply.json`, `message.json`, `callback_query.json`…) y respuestas de los proveedores (`send_ok.json`, `error_429.json`, `graph_*.json`). Los usan los tests de `contract/` y los de integración mediante `fixture("whatsapp/text.json")` de `tests/helpers/integration.py`, que cambian el id y el texto de cada mensaje con `wa_text` o `wa_press`.

**No son grabaciones reales**: siguen la forma de los ejemplos oficiales de Meta y de la Bot API, con ids, teléfonos y nombres ficticios. El `README.md` de cada carpeta indica su procedencia. Para sustituirlas por reales:

- **Telegram:** con un bot de desarrollo sin webhook, `make telegram-poll SLUG=<slug>` recibe los updates; guarda los que interesen.
- **WhatsApp:** con un número de pruebas, copia los cuerpos recibidos por el webhook.

En ambos casos hay que anonimizar teléfonos, BSUID, ids de usuario y nombres antes de guardar nada en git. Un fixture con datos reales es un dato personal en el repositorio.

## Coherencia del repo (`tests/repo/`)

Tests que comprueban que el repositorio, la documentación y el código no se separan. No necesitan servicios externos y cuentan en CI:

- `test_docs.py`: todo objetivo de `make` con `##` está en `docs/referencia/comandos.md`; todo comando de `manage.py` también; toda variable de `.env.example` está en `docs/referencia/variables-entorno.md`.
- `test_settings.py`: la validación de `config.settings` (producción exige todas las variables, `ENVIRONMENT` desconocido falla cerrado, etc.).
- `test_tenants.py`: la plantilla de cada pack de `packs.registry` valida, incluido su demo y los campos de `template_blank`.

Si añades un objetivo de `make`, un comando o una variable y no lo documentas, estos tests fallan.

## Tests del panel

El frontend usa Vitest con jsdom, `@testing-library/react` y `@testing-library/user-event`. Los tests viven junto al código (`*.test.ts` y `*.test.tsx`). Se ejecutan con `pnpm -C apps/panel test`, o con `make panel-check` junto a Biome, `tsc` y el build. Más detalle (convenciones, cómo simular la API) en [Panel](panel.md#tests-del-panel).

## Dónde está el código

- `apps/backend/tests/` y su `conftest.py`.
- `apps/backend/src/core/testing/` (`harness.py`, `clock.py`, `effects.py`).
- `apps/backend/src/autobot/channels/testing.py`: `check_rendering`.
- `apps/backend/pyproject.toml`: marcadores y `--strict-markers`.

## Relacionado

- [Añadir un pack](anadir-un-pack.md) y [Migraciones y RLS](migraciones-y-rls.md).
- [Entorno local](entorno-local.md): `make check` y `make test-fast`.
- [Canales](../arquitectura/canales.md): los adaptadores que renderizan las respuestas.
