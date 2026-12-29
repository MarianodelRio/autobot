# Pack `bus`

Referencia del pack de horarios de autobús: su configuración, la máquina de estados de la
conversación y el formato del dataset de horarios. Léela cuando configures un negocio `bus`,
toques su flujo o edites un dataset. El concepto de pack está en
[packs](../../arquitectura/packs.md); cómo se bajan, validan y suben los horarios, en
[horarios de bus](../../procedimientos/horarios-bus.md).

`bus` responde consultas de horarios por origen, destino y día, y ofrece contacto y pueblos
por línea. El cálculo usa únicamente el dataset versionado del tenant. No hay avisos
proactivos ni trabajos periódicos del pack. La conversación caduca a los 30 minutos
(`conversation_timeout_min`). Un dato sin horario se muestra como «horario no disponible», no
como «sin servicio».

## Configuración

El bloque `config` del documento versionado es `BusConfig`
(`apps/backend/src/packs/bus/config.py`). Rechaza claves desconocidas: un error tipográfico
falla al importar, no se ignora. La excepción son los campos retirados (`CAMPOS_RETIRADOS`, hoy
`schedule_disclaimer`): se descartan al validar para que un documento guardado antes de quitarlos
no deje al negocio degradado, y desaparecen al volver a guardar la configuración.

| Campo | Tipo y límites | Por defecto | Uso |
|---|---|---|---|
| `business_name` | texto no vacío | obligatorio | Nombre de la empresa en los mensajes. |
| `contact_phone` | texto, 1 a 30 caracteres | obligatorio | Teléfono de contacto. |
| `office_hours` | lista de bloques `{days, ranges}` | `[]` | Horario de oficina. `days`: al menos un día (`lunes`, `martes`, `miercoles`, `jueves`, `viernes`, `sabado`, `domingo`), sin repetir en el bloque; `ranges`: al menos una franja `HH:MM-HH:MM`, sin solapes. Un día no puede estar en dos bloques. |
| `links` | mapa de claves `web`, `compra_online`, `bonos`, `pdf_horarios` a URL | `{}` | Enlaces que ofrece el bot. Cada valor debe ser una URL `http` o `https` válida; otras claves se rechazan. |
| `start_menu_towns` | lista de 1 a 9 nombres | obligatorio | Pueblos frecuentes del menú de origen. Sin duplicados (se comparan sin tildes ni mayúsculas) y sin nombres vacíos. |
| `next_day_search_days` | entero >= 1 | `45` | Cuántos días se busca hacia delante para «el próximo día con salidas». |

`start_menu_towns` se resuelve contra el dataset al cargar el tenant (`packs/bus/datos.py`,
`cargar`): cada nombre debe coincidir exactamente (sin tildes ni mayúsculas) con una
localidad del dataset y tener al menos un viaje. Si no, el negocio queda degradado. El resto
de pueblos se busca por nombre o alias.

Los días de oficina se declaran una vez, con franjas `HH:MM-HH:MM` sin solapes.

## Conversación

Estado y reglas de `apps/backend/src/packs/bus/conversation.py`. El estado es un JSON con
`step` (sin `step`, `MENU`), `campo` (`origen` o `destino`), `origen`, `destino`, `fecha`
(ISO), `pendiente` (localidad por confirmar) y `fecha_pendiente` (fecha sin año por
confirmar). Si el estado guardado referencia ids que ya no existen (por ejemplo, tras cambiar
el dataset), se vuelve al menú.

```mermaid
stateDiagram-v2
    [*] --> MENU
    MENU --> SEL_ORIGEN: menu_horarios
    SEL_ORIGEN --> SEL_DESTINO: origen elegido
    SEL_ORIGEN --> ESCRIBIR_ORIGEN: escribir
    SEL_ORIGEN --> CONFIRMAR_PUEBLO: coincidencia dudosa
    ESCRIBIR_ORIGEN --> SEL_DESTINO: origen elegido
    ESCRIBIR_ORIGEN --> CONFIRMAR_PUEBLO: coincidencia dudosa
    SEL_DESTINO --> SEL_DIA: destino elegido
    SEL_DESTINO --> ESCRIBIR_DESTINO: escribir
    SEL_DESTINO --> CONFIRMAR_PUEBLO: coincidencia dudosa
    SEL_DESTINO --> SEL_ORIGEN: cambiar_origen
    ESCRIBIR_DESTINO --> SEL_DIA: destino elegido
    ESCRIBIR_DESTINO --> CONFIRMAR_PUEBLO: coincidencia dudosa
    CONFIRMAR_PUEBLO --> SEL_DESTINO: si (era origen)
    CONFIRMAR_PUEBLO --> SEL_DIA: si (era destino)
    CONFIRMAR_PUEBLO --> ESCRIBIR_ORIGEN: no (origen)
    CONFIRMAR_PUEBLO --> ESCRIBIR_DESTINO: no (destino)
    SEL_DIA --> RESULTADO: dia elegido o fecha escrita
    SEL_DIA --> ESCRIBIR_FECHA: otra_fecha
    SEL_DIA --> CONFIRMAR_FECHA: fecha sin año en otro año
    ESCRIBIR_FECHA --> RESULTADO: fecha valida
    ESCRIBIR_FECHA --> SEL_DIA: ver_dias
    ESCRIBIR_FECHA --> CONFIRMAR_FECHA: fecha sin año en otro año
    CONFIRMAR_FECHA --> RESULTADO: si
    CONFIRMAR_FECHA --> ESCRIBIR_FECHA: no
    RESULTADO --> SEL_DIA: otro_dia o vuelta
    RESULTADO --> RESULTADO: dia siguiente con servicio
    RESULTADO --> SEL_ORIGEN: otra_consulta
    RESULTADO --> MENU: vuelta sin trayecto
```

Desde **cualquier** estado: las palabras `menu`, `inicio`, `hola`, `salir`, `cancelar`,
`volver` y `atrás` y el botón `menu` vuelven a `MENU`; los botones `otra_consulta` y
`menu_horarios` llevan a `SEL_ORIGEN`.

| Estado | Qué espera el cliente |
|---|---|
| `MENU` | Cabecera «🚌 {negocio}», cuerpo «¿Qué necesitas?» y dos botones: «🚌 Ver horarios» o «ℹ️ Información» (teléfono, horario de oficina y enlaces). Debajo, siempre, la plataforma añade la línea del [aviso inicial](../../arquitectura/packs.md#aviso-inicial). |
| `SEL_ORIGEN` | Elegir uno de los pueblos del menú (`loc:<id>`, hasta 9), escribir uno, o ver los pueblos por línea (`lineas:`, `linea:`). Un pueblo sin hora de paso ofrece consultar otro en su lugar (`usar:<id>`). La lista no lleva fila de volver al menú, para que quepan los 9 pueblos y «Otro pueblo» en las 10 filas: se vuelve escribiendo «menú» (o «volver», «inicio»…) o con el botón «Menú» de «Otro pueblo»; el id `menu` de las listas ya enviadas sigue funcionando. |
| `ESCRIBIR_ORIGEN` | Escribir el pueblo de origen. |
| `SEL_DESTINO` | Lo mismo para el destino, entre los alcanzables desde el origen, y «Cambiar origen». |
| `ESCRIBIR_DESTINO` | Escribir el pueblo de destino. |
| `CONFIRMAR_PUEBLO` | «Sí» o «No» a «¿Te refieres a…?» (también vale «sí» escrito). Otro nombre se busca de nuevo. |
| `SEL_DIA` | Lista de los próximos 7 días con un resumen de salidas, o una fecha escrita, u «otra fecha». |
| `ESCRIBIR_FECHA` | Una fecha (`día/mes[/año]`) o «Ver lista de días». |
| `CONFIRMAR_FECHA` | «Sí» o «No» a «¿Te refieres al 23/08/2027?». |
| `RESULTADO` | El horario y los botones de resultado. |

### Botones de resultado

`_botones_resultado` ofrece como máximo tres, en este orden:

1. El botón de día, según el caso: con salidas, «📅 Otro día» (`otro_dia`) o, si hoy ya no
   quedan salidas y mañana está dentro de la vigencia del calendario, «📅 Mañana»
   (`dia:<fecha>`); sin servicio ese día pero con un día posterior con servicio,
   «📅 Día d/m» (`dia:<fecha>`); en cualquier otro caso, «📅 Otro día».
2. «🔄 Ver la vuelta» (`vuelta`): intercambia origen y destino; si la vuelta no existe o no se
   vende, lo dice y vuelve al menú.
3. «🔍 Otra consulta» (`otra_consulta`): vuelve a elegir origen.

Un trayecto no vendible muestra solo «Otra consulta». Cada consulta que encuentra salidas
emite la métrica `schedule_query` (ver [Resumen mensual](#resumen-mensual-al-dueno)).

### Reglas de la conversación

- **Fecha escrita** (`día/mes[/año]`, separador `/`, `-`, `.` o espacio): `10 30` no es una
  fecha. Si no se entiende o ya pasó, el mensaje lleva siempre dos botones, «📅 Ver lista de
  días» y «↩️ Menú»; las palabras `menu`, `inicio`, `hola`, `salir`, `cancelar`, `volver` y
  `atrás` vuelven al menú desde cualquier paso.
- **Año nunca en silencio**: una fecha sin año se resuelve al año actual. Si cae en otro año y
  no es evidente (p. ej. `23/08` en septiembre, o `29/02` que saltaría a 2028) se pregunta
  «¿Te refieres al 23/08/2027?» [Sí] [No]; solo se acepta sin preguntar el año siguiente
  cuando queda más cerca por delante que por detrás (`5/1` a finales de diciembre). Todo
  resultado de un año distinto del actual muestra el año en la cabecera.
- **Botones viejos**: un `loc:` de una pregunta anterior se elige si existe, y cualquier otro
  id que no es del paso se ignora y se repite el paso; solo el texto escrito se busca como
  pueblo. Un `dia:` de un día ya pasado (lista mostrada antes de medianoche) vuelve a la lista
  de días con «Esa fecha ya ha pasado».
- **Logs**: al no reconocer un texto solo se registra el paso y su longitud
  (`[NO_RECONOCIDO] paso=origen longitud=12`); nunca el texto.
- **Sin órdenes de atención**: `persona`, `baja`, `stop` o `alta` se buscan como cualquier
  pueblo escrito. La atención humana es el teléfono de «ℹ️ Información»
  ([ADR-028](../../arquitectura/adr/ADR-028-aviso-en-una-linea-sin-persona-ni-baja.md)).

### Limitaciones conocidas

- **Viajes que cruzan la medianoche** no se pueden representar: en las tablas las horas nunca
  retroceden y cada viaje pertenece al día de su salida. Un servicio nocturno hay que partirlo
  en dos viajes (hasta las 23:59 y desde las 00:00) o dejarlo fuera del dataset.
- **Resultados muy largos**: si el resultado supera los 4.096 caracteres se recorta por la
  última salida completa, se añade «…y N salidas más. Para verlas todas, llama al …» y solo se
  explican las notas (⚠️) de las salidas que se muestran.

## Dataset de horarios

El dataset está versionado en la BD, en una biblioteca independiente de cualquier
cliente (ADR-013); el cliente se queda con una copia de la entrada elegida.
`manage.py dataset_library pull bus timetable <nombre> <dir>` saca una entrada a un
directorio con esta estructura:

```mermaid
flowchart LR
    P["paradas.yaml<br/>localidades · paradas<br/>no_vendibles"] --> L["lineas/&lt;id&gt;.yaml<br/>temporadas · días · horarios"]
    O["observaciones.yaml<br/>condiciones y avisos"] --> L
    C["calendario.yaml<br/>vigencia · festivos · curso"] --> L
    L --> Q["consulta:<br/>origen → destino + fecha<br/>= salidas del día"]
```

| Archivo | Campos y formato |
|---|---|
| `paradas.yaml` | `localidades: {id: {nombre, alias?}}`; `paradas: {COD: {nombre, localidad}}`, con código de tres mayúsculas; `no_vendibles` son pares de ids sin billete en ambos sentidos; `pendientes` registra códigos `Pnn`. Una localidad pendiente lleva `pendiente`, `ver`, `minutos` y, opcionalmente, `aviso`. |
| `observaciones.yaml` | Mapa `id: {letra, tipo, ambitos, texto}`. `tipo` es `condicion` o `aviso`; `ambitos` usa `parada`, `viaje` o `linea`. Las condiciones que el motor sabe aplicar son `a_demanda`, `solo_viernes_lectivo` y `solo_si_viajeros`; cualquier otro id con `tipo: condicion` es un error de validación (un dataset antiguo con un id distinto se corrige renombrándolo a uno de estos). Una condición nueva necesita lógica explícita en el motor. |
| `calendario.yaml` | `vigencia: DD/MM/AAAA - DD/MM/AAAA`; `festivos` es fecha → nombre y `festivos_locales` es localidad → (fecha → nombre); `curso` declara `inicio_clases`, `fin_clases`, `vacaciones` (`DD/MM/AAAA - DD/MM/AAAA`) y `no_lectivos`; `sin_servicio_todas_las_lineas` usa `DD/MM`; `pendientes` es opcional. |
| `lineas/<id>.yaml` | Una línea por fichero con id `a-z0-9-`: `nombre`, `nombre_corto?` (≤24), `telefono_demanda?`, `avisos?`, `no_circula?`, `temporadas`, `dias`, `horarios` y `pendientes?`. |

El id de una localidad (`loc:<id>`) y el de una línea (`linea:<id>:<página>`) se
muestran como id de botón o de fila: la validación los rechaza si, con su
prefijo, superarían los 64 bytes del límite común de canal.

Una línea declara `temporadas` como `invierno: 01/09 - 22/06` o `anual: todo
el año`; entre todas cubren el año sin huecos ni solapes. En `dias`, cada
temporada asigna cada clase (lunes a domingo y festivos) a `horario`,
`sin_servicio` o `sin_datos`. Puede agrupar clases con `lunes-viernes`,
`lunes-jueves`, `martes-viernes`, `sabados-domingos`, `domingos-festivos` y
`sabados-domingos-festivos`, sin declarar una clase dos veces. `sin_datos`
señala una laguna conocida y no equivale a ausencia de servicio.

`horarios` es una lista de `{temporada, dias, tabla}`. Cada tabla de texto
empieza con al menos dos códigos de parada, en orden de recorrido, y cada fila
posterior representa un viaje con un valor por parada. `-` indica que no para;
`HH:MM` indica paso; `HH:MM>HH:MM` indica llegada y salida en una parada
intermedia; letras anexas (`09:55D`) remiten a `observaciones.yaml`. Tras una
barra vertical se pueden declarar ids de observaciones de ámbito `viaje`, códigos
pendientes `Pnn` y `bus:<id>` para el mismo vehículo compartido por líneas.
Las horas nunca retroceden y cada viaje tiene al menos dos pasos. `no_circula`
es una lista de nombres de mes en minúsculas y sin tilde (por ejemplo, `[agosto]`); un
nombre que no es un mes, o un texto sin corchetes, se rechaza al validar un dataset nuevo. Un
dataset ya guardado que lo tenga sigue cargando (la carga solo lo avisa) para no dejar sin
servicio a un negocio activo. `avisos` en la línea
aplican a todos sus viajes; `telefono_demanda` permite
explicar paradas a demanda. Los nombres con coma dentro de mapas YAML en línea
deben ir entre comillas.

Ejemplo mínimo de tabla:

```yaml
horarios:
  - temporada: anual
    dias: lunes-viernes
    tabla: |
      ADA    VFC    COR
      06:40  06:55  07:35
      08:50  09:00  09:40
```

Bajar, editar, validar y subir una versión nueva (`make bus-*`, la biblioteca y la
aplicación a cada cliente) es un procedimiento: está en
[horarios de bus](../../procedimientos/horarios-bus.md).

### Horarios especiales

`especiales/<id>.yaml` (directorio opcional, un fichero por periodo, id `a-z0-9-`) declara, con
fechas concretas **con año**, que una o varias líneas dejan de seguir su horario normal esos
días ([ADR-032](../../arquitectura/adr/ADR-032-horarios-especiales-por-periodo-en-bus.md)):

```yaml
# especiales/navidad-2026.yaml
nombre: Navidad y Año Nuevo   # visible al cliente, 1-40 caracteres
fechas:                       # fechas o rangos con año, inclusivos, sin repetir día
  - 24/12/2026 - 25/12/2026
  - 31/12/2026 - 01/01/2027
resto: sin_servicio           # obligatorio: habitual | sin_servicio (líneas no nombradas)
lineas:                       # obligatorio (puede ser {}): estado de cada línea nombrada
  linea-a: horario
  linea-b: sin_servicio
horarios:                     # opcional: tablas de las líneas en horario o refuerzo
  - linea: linea-a
    tabla: |
      AAA    BBB    CCC
      06:30  06:40  06:55
```

| Estado de la línea | Esas fechas… |
|---|---|
| `horario` | solo las tablas del especial; su horario normal no cuenta |
| `refuerzo` | lo que daría sin el especial, más las tablas del especial |
| `sin_servicio` | no tiene servicio |
| `sin_datos` | «horario no disponible» |
| `habitual` | como si no hubiera especial (incluido el sin servicio general) |

Una tabla de `horarios` usa el mismo formato de celdas que las de línea, con `linea:` en vez de
`temporada:`/`dias:`; no admite `bus:`, ni la observación `solo_viernes_lectivo`, propias de
viajes que se repiten cada temporada. Dos especiales no pueden afectar a la misma (línea, fecha);
un especial con una fecha dentro de `sin_servicio_todas_las_lineas` lo sustituye para las líneas
que afecta.

Para una línea y una fecha, el motor mira en este orden (salvo que la fecha tenga
[`horario_normal`](#horario_normal-un-dia-normal-para-todas-las-lineas), que pasa directo al 4): 1) el especial que la afecta esa fecha
(si hay uno); 2) `sin_servicio_todas_las_lineas`; 3) si la fecha está fuera de la vigencia del
calendario; 4) el horario normal (temporada → clase de día → tablas). El especial gana porque una
fecha concreta de una línea es más específica que la regla anual.

Cuando hay especiales, la cabecera del resultado es `📅 <Día> dd/mm · horario especial
(<nombre 1> · <nombre 2>)`, con los nombres en el orden de sus ids, por delante del festivo y de
la temporada; se recorta a `📅 <Día> dd/mm · horario especial` si la línea completa superaría los
120 caracteres. La fila de ese día en la lista de 7 días empieza por `especial · ` en vez de
`festivo · `. Ambas salen también cuando el especial deja la línea sin servicio o sin datos.

Cada salida que viene de un especial lleva la nota «Servicio especial: <nombre>», salvo un viaje
de `refuerzo` que coincide en horas y paradas con uno normal de la misma línea: se fusionan en una
salida sin esa nota. En un día de `sin_servicio_todas_las_lineas` solo se cortan las líneas que
ningún especial afecta; un `refuerzo` ese día da solo los viajes del especial.

Los viajes especiales cuentan para saber qué pueblos se conectan, todo el año: un trayecto o un
pueblo del menú (`start_menu_towns`) al que solo llegan viajes especiales se ofrece siempre, y fuera
de sus fechas responde «sin servicio» con el siguiente día con salidas. Por eso hay que borrar los
especiales pasados. No cuentan para «pueblos por línea» ni para los festivos locales de cada
línea. El resumen del dataset en la biblioteca (`dataset_summary`) añade `especiales`, la lista
ordenada de sus nombres.

#### `horario_normal`: un día normal para todas las líneas

Un especial con `horario_normal: true` hace que, en sus fechas, **todas las líneas** lleven el
horario normal de ese día de la semana. Exige `resto: habitual` y ninguna línea con otro estado:

```yaml
# especiales/dueno-horario-normal-20270501.yaml
nombre: Horario normal 01/05/2027
fechas: [01/05/2027]
resto: habitual
lineas: {}
horario_normal: true
```

Manda sobre todo lo demás: el festivo general o local, cualquier otro especial de esa fecha (sin
contar como conflicto entre los dos) y `sin_servicio_todas_las_lineas`. La temporada, las
vacaciones escolares y `no_circula` se respetan, y el cliente ve el día sin la marca de festivo ni
de especial. No toca `calendario.yaml` ni los otros especiales: al quitar el fichero, vuelven.
Decisión en [ADR-036](../../arquitectura/adr/ADR-036-dialogo-con-estado-y-no-festivo.md), que
amplía el ADR-032.

### Cambios acotados del dueño

`bus` declara una acción acotada (`Pack.owner_actions`, `packs/bus/owner_actions.py`) que el
dueño del negocio aplica él mismo desde el bot de Telegram, sin pasar por el operador ni por la
biblioteca de datasets: el bot de dueños la explica en
[su propia página](../../arquitectura/bot-de-duenos.md#cambios-acotados-del-dueno).

| Acción | Pide | Escribe |
|---|---|---|
| Activar horario normal | un día, de hoy en adelante y dentro de la vigencia | `especiales/dueno-horario-normal-<fecha>.yaml`: `horario_normal` para todas las líneas |

El bot mira el día elegido antes de seguir:

| El día es… | Respuesta |
|---|---|
| Normal | Dice que ya tiene horario normal y vuelve a pedir el día. |
| Festivo, festivo local, con un especial o sin servicio general | Dice qué es y pide confirmación. |
| Ya activado | Dice que se deshace en «Mis cambios» y vuelve a pedir el día. |

«Anular por pueblo» (`ANULAR_POR_PUEBLO`) sigue escrita pero fuera del catálogo: dejaba sin
servicio las líneas enteras que pasan por el pueblo, no solo su parada, y hay que rehacerla.

El id del especial es determinista, solo con la fecha — nunca aleatorio, para que un reintento del
webhook no duplique el cambio. El cliente ve el efecto la próxima vez que consulta esa fecha, con el
motor de consulta normal, sin ningún camino aparte: ver los escenarios obligatorios en
`apps/backend/tests/packs/bus/test_escenarios.py` (`-k escenario_dueno`).

## Resumen mensual al dueño

El pack declara un único gancho `summary` para el resumen periódico al dueño
(ADR-007), que lee esta métrica de plataforma
(`RecordMetric`, aún emitida por `conversation.py`):

| Métrica | Unidad | Se emite cuando |
|---|---|---|
| Consultas de horario | recuento | la conversación encuentra un itinerario (`con_salidas`); un menú, un error o "sin horarios" no cuentan |

`bus` no vende nada, así que no declara ninguna métrica en euros: es el
comportamiento esperado, no una limitación. Para activar el resumen mensual del
negocio, añade en su documento exportado:

```yaml
owner:
  summary_monthly: true
```

Requiere que el dueño ya esté vinculado al bot de avisos (`manage.py owner_invite
<slug>`: ver [alta y baja de un negocio](../../procedimientos/alta-baja-negocio.md)). Llega por el
mismo bot el día 1 de cada mes, con los datos del mes anterior ya cerrado, y también se puede consultar en
cualquier momento escribiéndole al bot ("Cómo va el mes").

La plantilla inicial del demo está en `apps/backend/src/packs/bus/template/document.yaml`; su dataset está en `apps/backend/src/packs/bus/template/datasets/timetable/`.
Su dataset es ficticio; incluye dos especiales inventados en marzo de 2027 (un `refuerzo` y un
`horario`) que usan los escenarios de conversación. Al crear un negocio desde la plantilla se vacían `business_name`,
`contact_phone` y `start_menu_towns` (`template_blank`), y hay que rellenarlos con los datos reales.

## Dónde está el código

- `apps/backend/src/packs/bus/formato/`: el único parser y validador del dataset (`validar()`), un módulo por
  fichero (`localidades`, `calendario`, `observaciones`, `linea` y `tabla`, `buses`, `especiales`) más
  `temporadas` y `normalizar`, que usa también el motor de consulta. El modelo (`Modelo`, `Linea`, `Viaje`,
  `Especial`…) está en `modelo.py`.
- `loader.py` calcula al cargar los índices (`localidad_viajes`, `lineas_pueblos`, `lineas_con_pueblos`,
  `especiales_por_linea`) y
  `query.py` guarda por par origen-destino lo que no depende de la fecha, para que listar siete días o buscar
  el siguiente día con salidas no repita el trabajo.
- `apps/backend/src/tools/bus/`: las herramientas de terminal (`make bus-*`), incluida la comparación de versiones
  (`diff.py`) que usa `make bus-revision`: enseña los cambios de viajes, avisos, días, `no_circula`
  y del calendario (festivos, vacaciones, días no lectivos, inicio y fin de clases, vigencia).
- `apps/backend/src/packs/bus/config.py` (`BusConfig`), `conversation.py` (máquina de estados),
  `interactive.py` y `messages.py` (respuestas), `datos.py` (carga del dataset y `start_menu_towns`).
- Escenarios de conversación: `apps/backend/tests/packs/bus/`.
