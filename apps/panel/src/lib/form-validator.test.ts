import {
  createSchemaUtils,
  getDefaultFormState,
  type RJSFSchema,
} from "@rjsf/utils";
import { describe, expect, test, vi } from "vitest";
import defectos from "./defectos-packs.fixture.json";
import packs from "./esquemas-packs.fixture.json";
import { validator } from "./form-validator";

const ALTA: RJSFSchema = {
  type: "object",
  required: ["nombre", "pueblos"],
  $defs: { Texto: { type: "string", title: "Texto de otro sitio" } },
  properties: {
    nombre: {
      type: "string",
      title: "Nombre del negocio",
      minLength: 3,
      maxLength: 5,
    },
    pueblos: {
      type: "array",
      title: "Pueblos del menú",
      minItems: 1,
      maxItems: 2,
      items: { type: "string" },
    },
    opcional: { $ref: "#/$defs/Texto" },
  },
};

function mensajes(datos: unknown, esquema: RJSFSchema = ALTA) {
  return validator
    .validateFormData(datos, esquema)
    .errors.map((e) => [e.property, e.message]);
}

describe("mensajes", () => {
  test("un obligatorio que falta se señala en su campo y con su título", () => {
    const { errors, errorSchema } = validator.validateFormData({}, ALTA);
    expect(errors.map((e) => e.property)).toEqual([".nombre", ".pueblos"]);
    expect(errorSchema).toMatchObject({
      nombre: { __errors: ["«Nombre del negocio» es obligatorio."] },
      pueblos: { __errors: ["«Pueblos del menú» es obligatorio."] },
    });
  });

  test("un campo escrito y borrado (undefined) cuenta como vacío", () => {
    const datos = { nombre: undefined, pueblos: ["Posadas"] };
    expect(mensajes(datos)).toEqual([
      [".nombre", "«Nombre del negocio» es obligatorio."],
    ]);
    expect(datos).toHaveProperty("nombre", undefined);
  });

  test("un opcional borrado no da error", () => {
    expect(
      mensajes({ nombre: "Bar", pueblos: ["a"], opcional: undefined }),
    ).toEqual([]);
  });

  test("límites de longitud y de elementos, todos a la vez", () => {
    expect(mensajes({ nombre: "ab", pueblos: [] })).toEqual([
      [".nombre", "«Nombre del negocio» debe tener al menos 3 caracteres."],
      [".pueblos", "«Pueblos del menú» debe tener al menos 1 elemento."],
    ]);
    expect(mensajes({ nombre: "abcdef", pueblos: ["a", "b", "c"] })).toEqual([
      [".nombre", "«Nombre del negocio» debe tener como máximo 5 caracteres."],
      [".pueblos", "«Pueblos del menú» debe tener como máximo 2 elementos."],
    ]);
  });

  test("un hueco de una lista conserva su posición", () => {
    expect(mensajes({ nombre: "Bar", pueblos: ["a", undefined] })).toEqual([
      [".pueblos.1", "«Pueblos del menú» debe ser un texto."],
    ]);
  });

  test("el título de la interfaz manda sobre el del esquema", () => {
    const { errors } = validator.validateFormData(
      { pueblos: ["a"] },
      ALTA,
      undefined,
      undefined,
      { nombre: { "ui:title": "Rótulo" } },
    );
    expect(errors[0]?.message).toBe("«Rótulo» es obligatorio.");
  });

  test.each([
    [{ type: "integer" }, "x", "debe ser un número entero"],
    [{ type: "integer", minimum: 2 }, 1, "debe ser 2 o más"],
    [{ type: "integer", maximum: 2 }, 3, "debe ser 2 o menos"],
    [{ type: "integer", exclusiveMinimum: 0 }, 0, "debe ser mayor que 0"],
    [{ type: "string", pattern: "^a" }, "b", "no tiene el formato esperado"],
    [{ type: "string", format: "date" }, "ayer", "no tiene un formato válido"],
    [{ enum: ["a"] }, "b", "debe ser uno de los valores permitidos"],
    [{ const: "a" }, "b", "debe ser «a»"],
    [{ type: "array", uniqueItems: true }, [1, 1], "no puede tener elementos"],
    [{ not: {} }, 1, "no tiene un valor válido"],
  ])("%j con %j", (campo, valor, texto) => {
    const esquema = {
      type: "object",
      properties: { a: { title: "Campo", ...campo } },
    } as RJSFSchema;
    const [error] = validator.validateFormData({ a: valor }, esquema).errors;
    expect(error?.property).toBe(".a");
    expect(error?.message).toContain(`«Campo» ${texto}`);
  });

  test("un esquema que no se puede evaluar se muestra como error", () => {
    const { errors } = validator.validateFormData({}, { $ref: "#/$defs/No" });
    expect(errors[0]?.stack).toContain("Unresolved $ref");
  });

  test("no modifica el esquema que recibe", () => {
    const antes = JSON.stringify(ALTA);
    mensajes({});
    validator.isValid(ALTA, {}, ALTA);
    expect(Object.getOwnPropertyNames(ALTA.$defs?.Texto)).toEqual([
      "type",
      "title",
    ]);
    expect(JSON.stringify(ALTA)).toBe(antes);
  });
});

const rellenos: Record<string, unknown> = {
  business_name: "Negocio de prueba",
  contact_phone: "600 000 000",
  calendar_id: "prueba@group.calendar.google.com",
  info_text: "Texto",
  start_menu_towns: ["Posadas"],
};
const CASOS = Object.keys(packs).flatMap((pack) =>
  ["whatsapp", "telegram"].map((canal) => [pack, canal] as const),
);

describe.each(CASOS)("esquema real de %s por %s", (pack, canal) => {
  const datos = packs[pack as keyof typeof packs];
  const esquema = datos.document_schema as unknown as RJSFSchema;
  const config: Record<string, unknown> = { ...datos.pack_template };
  for (const k of datos.template_blank_fields) config[k] = rellenos[k];
  const documento = {
    id: "01a179e5-5e58-70eb-be24-ae547d510745",
    slug: "prueba",
    name: "Prueba",
    status: "onboarding",
    timezone: "Europe/Madrid",
    pack,
    channel: { type: canal, public_id: "abcdefgh12345678" },
    config,
  };

  test("la plantilla rellena no da errores ni avisos", () => {
    const aviso = vi.spyOn(console, "warn");
    const fallo = vi.spyOn(console, "error");
    expect(mensajes(documento, esquema)).toEqual([]);
    createSchemaUtils(validator, esquema).getDefaultFormState(esquema, {});
    expect(aviso).not.toHaveBeenCalled();
    expect(fallo).not.toHaveBeenCalled();
  });

  test("los valores por defecto son los que daba Ajv", () => {
    expect(getDefaultFormState(validator, esquema, documento, esquema)).toEqual(
      defectos[`${pack}/${canal}` as keyof typeof defectos],
    );
  });

  test("isValid elige la rama del canal", () => {
    const propiedad = esquema.properties?.channel as RJSFSchema;
    const [conCanal, sinCanal] = propiedad.anyOf as RJSFSchema[];
    const [whatsapp, telegram] = (conCanal as RJSFSchema).oneOf as RJSFSchema[];
    const elegida = canal === "whatsapp" ? whatsapp : telegram;
    const otra = canal === "whatsapp" ? telegram : whatsapp;
    const valor = documento.channel;
    expect(validator.isValid(conCanal as RJSFSchema, valor, esquema)).toBe(
      true,
    );
    expect(validator.isValid(elegida as RJSFSchema, valor, esquema)).toBe(true);
    expect(validator.isValid(otra as RJSFSchema, valor, esquema)).toBe(false);
    expect(validator.isValid(sinCanal as RJSFSchema, valor, esquema)).toBe(
      false,
    );
    expect(validator.isValid(sinCanal as RJSFSchema, null, esquema)).toBe(true);
    for (const rama of [conCanal, sinCanal, whatsapp, telegram]) {
      expect(validator.isValid(rama as RJSFSchema, undefined, esquema)).toBe(
        false,
      );
    }
  });
});

test.each([
  [{}, true],
  [{ type: "object" }, false],
  [{ const: "a" }, false],
  [{ enum: ["a"] }, false],
  [{ required: ["a"] }, true],
  [{ anyOf: [{ type: "null" }, {}] }, true],
])("sin dato, %j responde como Ajv: %s", (esquema, esperado) => {
  const s = esquema as RJSFSchema;
  expect(validator.isValid(s, undefined, s)).toBe(esperado);
});

// La ventana de recordatorio de `salon`: dos posiciones fijas (`items: [...]`).
test("una tupla comprueba el tipo de cada posición y el número de elementos", () => {
  const esquema = packs.salon.document_schema as unknown as RJSFSchema;
  const config = esquema.properties?.config as RJSFSchema;
  const ventana = config.properties?.reminder_window_hours as RJSFSchema;
  const raiz = {
    type: "object",
    properties: { v: ventana },
  } as RJSFSchema;
  const titulo = "«Ventana de recordatorio (horas antes)»";
  expect(mensajes({ v: [23, 25] }, raiz)).toEqual([]);
  expect(mensajes({ v: [23, "x"] }, raiz)).toEqual([
    [".v.1", `${titulo} debe ser un número entero.`],
  ]);
  expect(mensajes({ v: [23, 25, 27] }, raiz)).toEqual([
    [".v", `${titulo} debe tener como máximo 2 elementos.`],
    [".v", `${titulo} tiene más elementos de los permitidos.`],
  ]);
});
