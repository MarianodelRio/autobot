// Mensajes en español del validador de formularios, por palabra clave de JSON Schema.

type Nodo = Record<string, unknown>;

const TIPOS: Record<string, string> = {
  string: "un texto",
  integer: "un número entero",
  number: "un número",
  boolean: "sí o no",
  array: "una lista",
  object: "un grupo de campos",
  null: "vacío",
};

function cuantos(n: unknown, uno: string, varios: string): string {
  return `${n} ${n === 1 ? uno : varios}`;
}

/** `nodo` es el esquema que tiene la palabra clave que ha fallado. */
export function mensaje(keyword: string, nodo: Nodo, titulo: string): string {
  const limite = nodo[keyword];
  const texto = (() => {
    switch (keyword) {
      case "required":
        return "es obligatorio";
      case "type": {
        const tipos = [limite].flat().map((t) => TIPOS[String(t)] ?? String(t));
        return `debe ser ${tipos.join(" o ")}`;
      }
      case "minLength":
        return `debe tener al menos ${cuantos(limite, "carácter", "caracteres")}`;
      case "maxLength":
        return `debe tener como máximo ${cuantos(limite, "carácter", "caracteres")}`;
      case "minItems":
        return `debe tener al menos ${cuantos(limite, "elemento", "elementos")}`;
      case "maxItems":
        return `debe tener como máximo ${cuantos(limite, "elemento", "elementos")}`;
      case "uniqueItems":
        return "no puede tener elementos repetidos";
      case "minimum":
        return `debe ser ${limite} o más`;
      case "maximum":
        return `debe ser ${limite} o menos`;
      case "exclusiveMinimum":
        return `debe ser mayor que ${limite}`;
      case "exclusiveMaximum":
        return `debe ser menor que ${limite}`;
      case "pattern":
        return "no tiene el formato esperado";
      case "format":
        return "no tiene un formato válido";
      case "enum":
        return "debe ser uno de los valores permitidos";
      case "const":
        return `debe ser «${limite}»`;
      case "additionalItems":
        return "tiene más elementos de los permitidos";
      case "additionalProperties":
        return "tiene un campo que no se admite";
      default:
        return "no tiene un valor válido";
    }
  })();
  return `«${titulo}» ${texto}.`;
}
