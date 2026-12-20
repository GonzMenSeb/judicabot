import { describe, expect, it } from "vitest";
import { rotularRepetidos } from "./repetidos";

describe("rotularRepetidos", () => {
  it("con nombres distintos no agrega nada", () => {
    const r = rotularRepetidos({ nombre: "Quintero c. EPS", creado: "2026-12-18T15:20:00-05:00" }, [{ id: "b", nombre: "Otra copia", creado: "2026-12-19T09:00:00-05:00" }]);
    expect(r).toEqual({ otros: ["«Otra copia»"], propio: "" });
  });

  it("con el mismo nombre dice cuándo se creó cada caso, en hora de Colombia", () => {
    const r = rotularRepetidos({ nombre: "01PrimeraInstancia", creado: "2026-12-18T15:20:00-05:00" }, [
      { id: "b", nombre: "01PrimeraInstancia", creado: "2026-12-19T09:05:00-05:00" },
      { id: "c", nombre: "01PrimeraInstancia", creado: "2026-12-20T20:30:00+00:00" },
    ]);
    expect(r.otros).toEqual(["«01PrimeraInstancia» (creado el 19 dic. 2026, 9:05 a. m.)", "«01PrimeraInstancia» (creado el 20 dic. 2026, 3:30 p. m.)"]);
    expect(r.propio).toBe("«01PrimeraInstancia» (creado el 18 dic. 2026, 3:20 p. m.)");
  });

  it("compara los nombres sin importar mayúsculas ni espacios de más", () => {
    const r = rotularRepetidos({ nombre: "Tutela  7", creado: "2026-12-18T15:20:00-05:00" }, [{ id: "b", nombre: " tutela 7 ", creado: "2026-12-19T09:05:00-05:00" }]);
    expect(r.otros).toEqual(["« tutela 7 » (creado el 19 dic. 2026, 9:05 a. m.)"]);
    expect(r.propio).toContain("creado el 18 dic. 2026");
  });

  it("si no se sabe cuándo se creó usa la última actividad, y lo dice", () => {
    const r = rotularRepetidos({ nombre: "Caso", creado: null, actualizado: "2026-12-10T10:00:00-05:00" }, [
      { id: "b", nombre: "Caso", creado: null, actualizado: "2026-12-11T11:00:00-05:00" },
    ]);
    expect(r.otros).toEqual(["«Caso» (última actividad: 11 dic. 2026, 11:00 a. m.)"]);
    expect(r.propio).toBe("«Caso» (última actividad: 10 dic. 2026, 10:00 a. m.)");
  });

  it("agrega los segundos solo cuando el minuto no distingue a los casos", () => {
    const r = rotularRepetidos({ nombre: "Caso", creado: "2026-12-18T15:20:05-05:00" }, [{ id: "b", nombre: "Caso", creado: "2026-12-18T15:20:41-05:00" }]);
    expect(r.otros).toEqual(["«Caso» (creado el 18 dic. 2026, 3:20:41 p. m.)"]);
    expect(r.propio).toBe("«Caso» (creado el 18 dic. 2026, 3:20:05 p. m.)");
  });

  it("sin fecha legible deja solo el nombre", () => {
    const r = rotularRepetidos({ nombre: "Caso" }, [{ id: "b", nombre: "Caso", creado: "no es fecha" }]);
    expect(r).toEqual({ otros: ["«Caso»"], propio: "«Caso»" });
  });

  it("solo lleva fecha el caso cuyo nombre se repite", () => {
    const r = rotularRepetidos({ nombre: "Caso A", creado: "2026-12-18T15:20:00-05:00" }, [
      { id: "b", nombre: "Caso A", creado: "2026-12-19T09:05:00-05:00" },
      { id: "c", nombre: "Otro", creado: "2026-12-19T10:00:00-05:00" },
    ]);
    expect(r.otros).toEqual(["«Caso A» (creado el 19 dic. 2026, 9:05 a. m.)", "«Otro»"]);
  });
});
