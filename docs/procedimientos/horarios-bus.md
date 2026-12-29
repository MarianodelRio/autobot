# Actualizar horarios de `bus`

Cómo cambiar los horarios de un cliente `bus`: se editan en tu portátil, se validan, se
suben a una biblioteca independiente de cualquier cliente (ADR-013) y cada cliente aplica la
versión nueva desde el panel. Léelo cuando la empresa comunique cambios o el bot muestre un
horario antiguo. El formato del dataset está en [../referencia/packs/bus.md](../referencia/packs/bus.md).

!!! warning "Aprobaciones"
    Subir a producción (`PROD=1`) y aplicar a un cliente es actuar sobre datos de
    producción: requiere aprobación humana explícita. Además, la confirmación de la empresa
    es real; no se simula.

## Objetivo, cuándo y requisitos

- **Objetivo:** que el bot de un cliente use el horario vigente y aprobado.
- **Cuándo:** cambio de línea, temporada o fecha de entrada en vigor; o un horario antiguo
  en el bot. Identifica antes línea, temporada, fecha y fuente aprobada.
- **Requisitos:** en el portátil, `uv` y la clave SSH de operación (alias `autobot`, o
  `HOST=<alias>`); el panel por túnel (`make panel-tunnel`).

Cada cliente usa una entrada con nombre propio de la biblioteca (por ejemplo
`linea-cordoba`); varios clientes pueden usar la misma. Subir una versión **no cambia los
horarios de ningún cliente**; cada uno la aplica por separado. Los datasets viven en
`var/datos/<nombre>/`, ignorado por git.

## Pasos

Todos los `make` se ejecutan en el portátil, en la raíz del repo. Con `PROD=1` operan sobre
el servidor por SSH (como `deploy`); sin él, sobre tu BD local.

```mermaid
flowchart LR
    subgraph PT["portátil · var/datos/&lt;nombre&gt;/"]
        B["1 · bus-bajar"] --> E["2 · editar"] --> V["3 · formatear<br/>+ validar"] --> R["4 · bus-revision<br/>HTML + PDF con diff"]
    end
    R --> AP{"5 · ¿la empresa<br/>lo aprueba?"}
    AP -->|no| E
    AP -->|sí| S["6 · bus-subir<br/>versión nueva en la biblioteca"]
    S --> C1["7 · cliente A: «Aplicar»"]
    S --> C2["7 · cliente B: «Aplicar»"]
```

Subir a la biblioteca **no cambia ningún cliente**: cada uno se queda con su copia hasta que se aplica la versión nueva (ADR-013).

1. **Bajar la versión vigente:** `make bus-bajar NOMBRE=<nombre> [PROD=1] [VERSION=<n>]`
   descarga la entrada a `var/datos/<nombre>/timetable/` (y a `.publicado/timetable/`, la
   base del diff). Si la entrada no existe todavía, parte de una copia conocida y salta este
   paso.
2. **Editar** solo `var/datos/<nombre>/timetable/`. No se versiona ni entra en la imagen.
3. `make bus-formatear NOMBRE=<nombre>` y `make bus-validar NOMBRE=<nombre>`.
4. `make bus-revision NOMBRE=<nombre> [ARGS="--solo-html"]` genera
   `var/revision/<nombre>/horarios.html` y `.pdf` con el diff respecto a `.publicado`;
   `--solo-html` omite el PDF y `--base <ruta>` elige otra copia de comparación.
5. **Aprobación:** entrega el PDF a la empresa (o a quien aprueba la línea) y conserva su
   confirmación. Hasta entonces los cambios quedan en local.
6. **Subir:** `make bus-subir NOMBRE=<nombre> DIR=<dir> COMMENT="Motivo aprobado" [PROD=1]`
   valida, prueba la subida sin escribir y sube una versión nueva a la biblioteca; rechaza
   si otra persona subió una entre medias (`--base-sha`, resuelto solo). Con el mismo
   contenido no crea versión.
7. **Aplicar a cada cliente** que use la entrada: panel, ficha, Configuración, Horarios,
   «Aplicar» cuando avise de la versión nueva. Crea una versión auditada del dataset de ese
   cliente; los procesos la aplican en unos dos segundos (sondeo del registro, ADR-030), sin commit
   ni despliegue. Los [cambios que haya hecho el dueño](../referencia/packs/bus.md#cambios-acotados-del-dueno)
   para hoy o más adelante se mantienen encima de los horarios nuevos, y el panel dice de qué
   días son; si los horarios nuevos traen algo especial para uno de esos días, manda el
   cambio del dueño hasta que lo deshaga.
8. Comprueba el resultado con las consultas de prueba del negocio.

Si la entrada en vigor es futura, prepara y revisa las copias locales, pero espera a esa
fecha para subir y aplicar. Los cambios de código o de la plantilla inicial sí llevan
commit, con sus tests, por separado.

## Horarios especiales (periodos con fecha)

Un especial sustituye, para las líneas que nombra y solo en sus fechas, el horario normal
(fiestas, Navidad, un cambio puntual de una feria local). Formato y prioridad frente al
horario normal: [../referencia/packs/bus.md](../referencia/packs/bus.md#horarios-especiales);
decisión registrada en
[ADR-032](../arquitectura/adr/ADR-032-horarios-especiales-por-periodo-en-bus.md).

**Añadirlo:**

1. Tras el paso 2 de arriba (bajar y editar), crea `var/datos/<nombre>/timetable/especiales/<id>.yaml`
   (id en `a-z0-9-`, por ejemplo `navidad-2026.yaml`) con `nombre`, `fechas` (rangos con año,
   inclusivos), `resto` (`habitual` o `sin_servicio` para las líneas no nombradas) y `lineas`
   (estado de cada línea que cambia: `horario`, `refuerzo`, `sin_servicio`, `sin_datos` o
   `habitual`). Las líneas en `horario` o `refuerzo` llevan su tabla en `horarios:`, con el
   mismo formato de celdas que una tabla de línea.
2. `make bus-formatear NOMBRE=<nombre>` también realinea las tablas de `especiales/`;
   `make bus-validar NOMBRE=<nombre>` valida el especial con las mismas reglas (fechas dentro
   de la vigencia del calendario, sin solaparse con otro especial en la misma línea y fecha,
   tablas bien formadas) y avisa si un especial ya tiene todas sus fechas pasadas: bórralo
   entonces (ver «Retirarlo»).

**Revisarlo con la empresa:** `make bus-revision NOMBRE=<nombre>` pinta una sección
«Horarios especiales» en el PDF, una subsección por especial, con sus fechas en palabras, la
tabla línea → estado (con la fila «Resto de líneas») y sus tablas de viajes, igual que las de
línea. Si sus fechas sustituyen un día sin servicio general (`sin_servicio_todas_las_lineas`
en `calendario.yaml`), lo dice explícitamente: confírmalo con la empresa como el resto del
PDF (paso 5 de arriba). El diff frente a `.publicado` también detecta especial añadido,
quitado, con fechas o estados cambiados, y viajes añadidos, quitados o con horas cambiadas.

**Antes de subir un dataset con especiales, el código de este cambio (CHG-2) debe estar ya
desplegado en producción.** Un servidor con el código anterior ignora el directorio
`especiales/` y el bot daría el horario normal esos días, sin avisar del error. Si el
despliegue aún no ha ocurrido, prepara y revisa el dataset en local (pasos 1–5) pero espera a
subirlo (paso 6 de arriba) hasta confirmar el despliegue.

**Retirarlo:** cuando todas las fechas de un especial ya han pasado (el aviso de
`bus-validar` lo señala), borra su fichero `especiales/<id>.yaml`, repite formatear/validar y
sube la versión sin él; no hace falta tocar nada más (las líneas no cambiaron). Si el periodo
va a repetirse el año siguiente con las mismas líneas, conserva una copia local del fichero
como plantilla y edítale solo las fechas la próxima vez.

## Verificación

- Validador sin errores y confirmación de la empresa conservada.
- Versión nueva en la biblioteca y versión auditada en cada cliente que la aplicó (panel,
  Configuración, Horarios).
- Una conversación de prueba con el horario nuevo responde lo esperado.

## Dónde está el código

`apps/backend/src/tools/bus/` (`library`, `validar`, `formatear`, `revision`),
`apps/backend/src/autobot/management/commands/dataset_library.py`, objetivos `bus-*` del
`Makefile`.
