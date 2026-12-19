import { describe, expect, it } from "vitest";
import { casosMock } from "./casos/mock";
import { limiteCaso } from "./avanceCaso";

describe("avance real del caso", () => {
  it.each(["sin_iniciar", "revision", "incompleto", "error"])("no supone avance solo por abrir una URL: %s", (estado) => {
    expect(limiteCaso(null, { estado })).toBe("documentos");
  });

  it("distingue redacción previa, decisión y fallo aunque el resumen todavía no esté listo", () => {
    expect(limiteCaso(null, null)).toBe("documentos");
    expect(limiteCaso(null, { estado: "corriendo" })).toBe("proceso");
    expect(limiteCaso(null, { estado: "error", resumen: {} })).toBe("documentos");
    expect(limiteCaso(null, { estado: "error", resumen: { decision: null } })).toBe("proceso");
    expect(limiteCaso(null, { estado: "esperando_decision" })).toBe("decision");
    expect(limiteCaso(null, { estado: "error", resumen: { decision: { accion: "decidir" } } })).toBe("decision");
    expect(limiteCaso(null, { estado: "terminado" })).toBe("fallo");
  });

  it("usa la etapa del resumen para distinguir la lectura en curso de la redacción", () => {
    const caso = casosMock[0]!;
    expect(limiteCaso({ ...caso, etapa: 0 }, { estado: "corriendo" })).toBe("documentos");
    expect(limiteCaso({ ...caso, etapa: 1 }, { estado: "corriendo" })).toBe("proceso");
    expect(limiteCaso({ ...caso, etapa: 3 }, { estado: "corriendo" })).toBe("decision");
  });

  it("no deja el paso final bloqueado por el resumen anterior al término del trabajo", () => {
    const caso = casosMock[0]!;
    expect(limiteCaso({ ...caso, etapa: 1 }, { estado: "esperando_decision" })).toBe("decision");
    expect(limiteCaso({ ...caso, etapa: 3 }, { estado: "terminado" })).toBe("fallo");
  });
});
