# ADR-032 — Horarios especiales por periodo en `bus`

**Estado:** aceptada

## Contexto

El pack `bus` reparte el año en **temporadas** sin año (`DD/MM - DD/MM`, sin huecos ni
solapes) y cada temporada asigna cada **clase de día** (`lunes`…`domingo`, `festivos`) a
`horario`, `sin_servicio` o `sin_datos`. La única excepción con fecha concreta es
`sin_servicio_todas_las_lineas` (`calendario.yaml`, `DD/MM` que se repite cada año), que corta
el servicio de todas las líneas ese día. No hay forma de decir «en estas fechas concretas, esta
línea tiene otro horario»: la empresa del primer cliente `bus` (`autocares-ss`) envía un horario
completo distinto para el 24, 25 y 31 de diciembre y el 1 de enero, que sustituye al normal en
sus 15 líneas, y habrá casos de una o dos líneas (ferias locales) que cambian o añaden viajes
unos días.

## Decisión

- Directorio opcional `especiales/<id>.yaml` en el dataset, un fichero por periodo; el id es el
  nombre del fichero (`a-z0-9-`).
- Cada especial declara `nombre` (1–40 caracteres), `fechas` (fechas o rangos **con año**,
  inclusivos, sin repetir día), `resto` (`habitual` | `sin_servicio`: estado de las líneas no
  nombradas) y `lineas` (mapa línea → estado). `resto` es obligatorio para que el estado de una
  línea no nombrada nunca quede implícito.
- Estado de una línea en un especial, por fecha: `horario` (solo las tablas del especial, sin
  mirar temporada, clase de día ni el horario normal), `refuerzo` (lo que daría la línea sin el
  especial, más las tablas del especial), `sin_servicio` (ninguna salida), `sin_datos`
  («horario no disponible») o `habitual` (como si no hubiera especial, incluido el sin servicio
  general).
- `horarios` (opcional) es una lista de `{linea, tabla}` con el mismo formato de celdas que las
  tablas de línea; sus viajes pertenecen al especial, no a la línea (`Especial.tablas` /
  `Especial.viajes`, nunca `Linea.tablas` / `Linea.viajes`). El discriminante de un viaje o tabla
  de especial es el campo `especial`, nunca la temporada (que en un especial es `""`): un nombre
  de temporada puede contener cualquier carácter.
- Prioridad por (línea, fecha): 1) especial que afecta a esa línea esa fecha (estado efectivo
  distinto de `habitual`); 2) `sin_servicio_todas_las_lineas`; 3) fuera de vigencia; 4) horario
  normal. El especial va primero porque una fecha concreta de una línea es más específica que la
  regla anual: no hay que tocar `calendario.yaml` y, pasado el periodo, vuelve a aplicarse sola
  la regla general con solo borrar el fichero.
- Dos especiales no pueden afectar a la misma (línea, fecha): es un error de validación. Dos
  especiales en la misma fecha que no comparten ninguna línea afectada validan sin error.
- Un especial con una fecha dentro de `sin_servicio_todas_las_lineas` sustituye el corte general
  para las líneas que afecta, sin tocar `calendario.yaml`; queda un aviso de validación («sustituye
  el sin servicio general del dd/mm/aaaa»).
- Los viajes de un especial cuentan para la alcanzabilidad del par origen-destino durante todo el
  año (el pack ofrece el par todo el año aunque solo tenga servicio en las fechas del especial;
  ver Riesgos aceptados). El procedimiento operativo pide borrar los especiales pasados.
- `formato/especiales.py` es el único módulo que interpreta `especiales/`; se llama desde
  `formato/dataset.py` después de líneas, calendario y observaciones, y no hace nada si el
  directorio no existe.

## Alternativas consideradas

- **Clase de día especial en cada fichero de línea** (`dias: invierno: {navidad: horario}` más
  fechas nuevas en `calendario.yaml`): obliga a editar las 15 líneas para añadir el periodo y
  otra vez para quitarlo; el fichero por periodo coincide con cómo entrega la empresa (un Excel
  por periodo) y se retira borrando un solo fichero.
- **Temporadas con año que se superponen**: rompería la regla de que las temporadas de una línea
  reparten el año sin huecos ni solapes y obligaría a declarar todas las clases de día de cada
  fecha especial, no solo las que cambian.

## Consecuencias

- Un dataset sin `especiales/` se comporta exactamente igual que antes: sin migraciones ni
  cambios de esquema, solo `pack.dataset_summary` gana la clave `"especiales"` (vacía sin
  especiales).
- El motor sigue siendo puro: `query.py` recibe la fecha, nada en `formato/especiales.py` ni en
  el motor mira el reloj.
- Añade un formato y una prioridad más a aprender al editar un dataset `bus`, documentados en
  [horarios de bus](../../procedimientos/horarios-bus.md) y en la
  [referencia del pack](../../referencia/packs/bus.md).
- **Riesgo aceptado**: un par o un pueblo del menú que solo conectan viajes especiales se ofrece
  todo el año y responde «sin servicio» el resto de fechas hasta que se borra el especial; no hay
  corte automático por fecha de alcanzabilidad.
- Un dataset con `especiales/` cargado por un código anterior a este ADR: el validador viejo
  ignora el directorio y el bot daría el horario normal sin avisar. Por eso el código se despliega
  antes de subir un dataset con especiales.

## Cuándo revisarla

- Si aparece la necesidad de un especial que se repite cada año (como
  `sin_servicio_todas_las_lineas`, pero con horario propio) o de un especial por pueblo en vez de
  por línea: el formato actual exige año y línea en cada especial.
- Si el riesgo aceptado de alcanzabilidad todo el año deja de ser aceptable (muchos especiales
  simultáneos, o pares que solo existen por un especial durante la mayor parte del año).
