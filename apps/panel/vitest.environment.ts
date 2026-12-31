import vm from "node:vm";
import { builtinEnvironments, type Environment } from "vitest/runtime";

// La CSP del panel desplegado no permite generar código y jsdom no la aplica: el
// contexto en el que corren los tests se crea sin `eval` ni `new Function`, para
// que un código que los necesite falle aquí y no solo en producción. El flag de
// Node `--disallow-code-generation-from-strings` no sirve: no llega a los
// contextos que crea `node:vm`.
const jsdom = builtinEnvironments.jsdom;

const environment: Environment = {
  ...jsdom,
  name: "jsdom-sin-generar-codigo",
  async setupVM(options) {
    if (!jsdom.setupVM) throw new Error("El entorno jsdom no usa node:vm");
    const createContext = vm.createContext;
    vm.createContext = (context, contextOptions) =>
      createContext(context, {
        ...contextOptions,
        codeGeneration: { strings: false },
      });
    try {
      return await jsdom.setupVM(options);
    } finally {
      vm.createContext = createContext;
    }
  },
};

export default environment;
