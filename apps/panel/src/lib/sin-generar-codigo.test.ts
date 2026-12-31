import { expect, test } from "vitest";

// La CSP del panel desplegado no permite generar código y jsdom no la aplica: la
// configuración de Vitest lo bloquea en Node para que un fallo así salga aquí.
test("new Function lanza, como en el panel desplegado", () => {
  expect(() => new Function("return 1")).toThrow(EvalError);
});

test("eval lanza, como en el panel desplegado", () => {
  // biome-ignore lint/security/noGlobalEval: es justo lo que se comprueba
  expect(() => eval("1 + 1")).toThrow(EvalError);
});
