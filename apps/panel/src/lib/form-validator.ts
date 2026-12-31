// Validador de formularios de rjsf que interpreta el esquema en vez de compilarlo:
// la CSP del panel no permite `new Function`, que es como valida Ajv.

import { type OutputUnit, type Schema, Validator } from "@cfworker/json-schema";
import {
  createErrorHandler,
  getDefaultFormState,
  getUiOptions,
  type RJSFSchema,
  type RJSFValidationError,
  toErrorSchema,
  unwrapErrorHandler,
  type ValidatorType,
  validationDataMerge,
} from "@rjsf/utils";
import { mensaje } from "./form-validator-mensajes";

type Nodo = Record<string, unknown>;

// Errores que solo dicen «algo de dentro falla»: se muestra el de dentro.
const ENVOLTORIOS = new Set([
  "$ref",
  "allOf",
  "properties",
  "patternProperties",
  "items",
  "prefixItems",
  "if",
  "dependentSchemas",
  "false",
]);

function nodo(value: unknown): Nodo {
  return value && typeof value === "object" ? (value as Nodo) : {};
}

/** Segmentos de un puntero JSON de la librería (`#/a/b`). */
function segmentos(puntero: string): string[] {
  return puntero
    .split("/")
    .slice(1)
    .map((s) => decodeURI(s).replace(/~1/g, "/").replace(/~0/g, "~"));
}

function resolver(ref: unknown, raiz: Nodo): Nodo {
  return segmentos(String(ref)).reduce((n, s) => nodo(n[s]), raiz);
}

function titulo(esquema: Nodo, raiz: Nodo): string | undefined {
  const propio = esquema.title ?? resolver(esquema.$ref ?? "#", raiz).title;
  return typeof propio === "string" ? propio : undefined;
}

/**
 * El esquema que contiene la palabra clave que ha fallado, y el título más cercano
 * en el camino (un elemento de lista no suele tener el suyo).
 */
function localizar(keywordLocation: string, raiz: Nodo) {
  let actual = raiz;
  let cercano: string | undefined;
  for (const s of segmentos(keywordLocation).slice(0, -1)) {
    actual = s === "$ref" ? resolver(actual.$ref, raiz) : nodo(actual[s]);
    if (typeof actual.title === "string") cercano = actual.title;
  }
  return { esquema: actual, cercano };
}

function tituloDeUi(uiSchema: unknown, ruta: string[]): string | undefined {
  const ui = ruta.reduce((n, s) => nodo(n[s]), nodo(uiSchema));
  return getUiOptions(ui).title;
}

/**
 * Copia de los datos que la librería admite: lanza con `undefined`, que es como
 * rjsf deja un campo borrado. Una clave vacía se quita (para que salte `required`)
 * y un hueco de una lista pasa a `null` (conserva las posiciones).
 */
function sinVacios(value: unknown): unknown {
  if (Array.isArray(value)) {
    return Array.from(value, (v) => (v === undefined ? null : sinVacios(v)));
  }
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.entries(value)
      .filter(([, v]) => v !== undefined)
      .map(([k, v]) => [k, sinVacios(v)]),
  );
}

function evaluar(esquema: unknown, datos: unknown): OutputUnit[] {
  // Copia: la librería escribe propiedades en el esquema que recibe.
  const copia = structuredClone(esquema) as Schema;
  return new Validator(copia, "2019-09", false).validate(sinVacios(datos))
    .errors;
}

/** Sin dato no hay nada que evaluar: solo lo rechazan el tipo y los valores fijos. */
function admiteSinDato(esquema: unknown, raiz: Nodo): boolean {
  if (typeof esquema === "boolean") return esquema;
  const n = nodo(esquema);
  const ramas = (value: unknown) =>
    (value as unknown[]).filter((r) => admiteSinDato(r, raiz)).length;
  if ("type" in n || "const" in n || "enum" in n) return false;
  if (n.$ref && !admiteSinDato(resolver(n.$ref, raiz), raiz)) return false;
  if (n.allOf && ramas(n.allOf) !== (n.allOf as unknown[]).length) return false;
  if (n.anyOf && ramas(n.anyOf) === 0) return false;
  return !n.oneOf || ramas(n.oneOf) === 1;
}

function traducir(
  unidades: OutputUnit[],
  datos: unknown,
  raiz: Nodo,
  uiSchema: unknown,
): RJSFValidationError[] {
  const errores: RJSFValidationError[] = [];
  const vistos = new Set<string>();
  // La librería da un `required` por campo que falta, en el orden del esquema.
  const faltan = new Map<string, string[]>();
  for (const unidad of unidades) {
    const { keyword, keywordLocation, instanceLocation } = unidad;
    if (ENVOLTORIOS.has(keyword)) continue;
    const { esquema, cercano } = localizar(keywordLocation, raiz);
    // Con un esquema dentro (p. ej. un mapa de servicios) solo envuelven.
    if (keyword.startsWith("additional") && esquema[keyword] !== false) {
      continue;
    }
    const ruta = segmentos(instanceLocation);
    let campo = esquema;
    if (keyword === "required") {
      const clave = `${keywordLocation} ${instanceLocation}`;
      let pendientes = faltan.get(clave);
      if (!pendientes) {
        const objeto = nodo(
          ruta.reduce<unknown>((v, s) => nodo(v)[s], sinVacios(datos)),
        );
        pendientes = (esquema.required as string[]).filter(
          (k) => !Object.hasOwn(objeto, k),
        );
        faltan.set(clave, pendientes);
      }
      const falta = pendientes.shift() ?? "";
      ruta.push(falta);
      campo = nodo(nodo(esquema.properties)[falta]);
    }
    const property = ruta.map((s) => `.${s}`).join("");
    const nombre =
      tituloDeUi(uiSchema, ruta) ??
      titulo(campo, raiz) ??
      (keyword === "required" ? ruta.at(-1) : cercano) ??
      "Este campo";
    const message = mensaje(keyword, esquema, nombre);
    if (vistos.has(`${property} ${message}`)) continue;
    vistos.add(`${property} ${message}`);
    errores.push({
      name: keyword,
      property,
      message,
      stack: message,
      schemaPath: keywordLocation,
      title: nombre,
    });
  }
  return errores;
}

export const validator: ValidatorType = {
  validateFormData(
    formData,
    schema,
    customValidate,
    transformErrors,
    uiSchema,
  ) {
    const { errors: unidades, validationError } =
      this.rawValidation<OutputUnit>(schema, formData);
    let errors = traducir(unidades ?? [], formData, nodo(schema), uiSchema);
    if (validationError) {
      errors.push({ stack: validationError.message });
    }
    if (transformErrors) errors = transformErrors(errors, uiSchema);
    let errorSchema = toErrorSchema<typeof formData>(errors);
    if (validationError) {
      errorSchema = {
        ...errorSchema,
        $schema: { __errors: [validationError.message] },
      } as unknown as typeof errorSchema;
    }
    if (!customValidate) return { errors, errorSchema };
    const datos = getDefaultFormState(this, schema, formData, schema, true);
    const propios = customValidate(
      datos,
      createErrorHandler(datos),
      uiSchema,
      errorSchema,
    );
    return validationDataMerge(
      { errors, errorSchema },
      unwrapErrorHandler(propios),
    );
  },

  isValid(schema, formData, rootSchema) {
    try {
      const raiz = nodo(rootSchema);
      if (formData === undefined) return admiteSinDato(schema, raiz);
      // Los `$ref` apuntan a las definiciones de la raíz.
      const conDefiniciones =
        typeof schema === "boolean"
          ? schema
          : { $defs: raiz.$defs ?? {}, ...schema };
      return evaluar(conDefiniciones, formData).length === 0;
    } catch (error) {
      console.warn("No se pudo evaluar el esquema:", error);
      return false;
    }
  },

  rawValidation<Result>(schema: RJSFSchema, formData?: unknown) {
    try {
      return { errors: evaluar(schema, formData ?? {}) as Result[] };
    } catch (error) {
      return { validationError: error as Error };
    }
  },
};
