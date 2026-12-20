import { describe, expect, it } from "vitest";
import { explicarAlerta, explicarBloqueo, gruposDeReglas, resumenReglas, totalReglas } from "./reglas";

const MINIMO =
  "BLOQUEA: Las consideraciones tienen 1 cita verificada; se exigen al menos 2 (propuestas: 2; rechazadas: 1; para revisar: 0, que no cuentan). " +
  "Citas que no cuentan:\n- Cita c2 (SU-082 de 1995, rechazada): Solo el 0% del texto citado aparece literalmente en la sentencia SU-082/95; el pasaje no se localizó.\n" +
  "Regla: cada cita es un fragmento literal de la ratio decidendi de la sentencia. Sustituya las citas rechazadas o insuficientes por otras que cumplan la regla y no acorte el fragmento para que pase.";

describe("explicarBloqueo", () => {
  it("dice lo que pasó con el mínimo de citas sin las instrucciones al modelo", () => {
    const texto = explicarBloqueo(MINIMO);
    expect(texto).toBe("Las consideraciones tienen 1 cita verificada y se exigen al menos 2. Citas que no cuentan: c2 (SU-082 de 1995, rechazada).");
    expect(texto).not.toMatch(/Regla|Sustituya|no acorte/);
  });

  it("quita la regla y la regla de oro que solo le sirven al modelo", () => {
    expect(
      explicarBloqueo("BLOQUEA: La cita c2 (SU-082 de 1995) fue rechazada: el pasaje no se localizó. Regla de oro: cambia la cita, nunca la tesis."),
    ).toBe("La cita c2 (SU-082 de 1995) fue rechazada: el pasaje no se localizó.");
    const sin = explicarBloqueo(
      "BLOQUEA: Ningún párrafo del caso concreto contiene un marcador de una cita verificada. Regla: al menos un argumento debe cerrar con [[CITA:id]]; no lo transcriba.",
    );
    expect(sin).toBe("Ningún párrafo del caso concreto contiene una cita de jurisprudencia verificada.");
  });

  it("conserva el motivo real del rechazo y quita la regla que solo le sirve al modelo", () => {
    expect(
      explicarBloqueo(
        "BLOQUEA: La cita c1 (T-200 de 2022) fue rechazada: El fragmento tiene 9 palabras; se exigen al menos 25. Regla de las citas: cada cita es un pasaje literal. Regla de oro: cambia la cita, nunca la tesis.",
      ),
    ).toBe("La cita c1 (T-200 de 2022) fue rechazada: El fragmento tiene 9 palabras; se exigen al menos 25.");
    expect(
      explicarBloqueo("BLOQUEA: La cita c1 (T-200 de 2022) fue rechazada: es un pasaje de un salvamento de voto, no de la mayoría. Regla de oro: cambia la cita, nunca la tesis."),
    ).toBe("La cita c1 (T-200 de 2022) fue rechazada: es un pasaje de un salvamento de voto, no de la mayoría.");
  });

  it("si el detalle de la cita está en otro error no lo repite ni inventa un motivo", () => {
    expect(
      explicarBloqueo(
        "BLOQUEA: La cita c2 (SU-082 de 1995) fue rechazada: su detalle está en la lista de citas que no cuentan del error del mínimo de citas verificadas. Regla de oro: cambia la cita, nunca la tesis.",
      ),
    ).toBe("La cita c2 (SU-082 de 1995) fue rechazada.");
  });

  it("traduce los marcadores de cita a lenguaje del despacho", () => {
    expect(explicarBloqueo("BLOQUEA: El marcador [[CITA:c9]] no corresponde a ninguna cita verificada.")).toBe(
      "El texto remite a una cita (c9) que no está entre las verificadas.",
    );
    expect(explicarBloqueo("BLOQUEA: El marcador [[CITA:c2]] usa una cita rechazada (SU-082 de 1995).")).toBe(
      "El texto se apoya en la cita c2 (SU-082 de 1995), que fue rechazada.",
    );
  });

  it("deja tal cual un bloqueo sin instrucciones al modelo", () => {
    expect(explicarBloqueo("BLOQUEA: Los identificadores de reparo (R1, R2, ...) deben ser únicos.")).toBe(
      "Los identificadores de reparo (R1, R2, ...) deben ser únicos.",
    );
  });
});

describe("concordancia con un solo intento o una sola cita exigida (#256)", () => {
  it("el mínimo de una cita se lee en singular", () => {
    const una =
      "BLOQUEA: Las consideraciones tienen 0 citas verificadas; se exige al menos 1 (propuestas: 1; rechazadas: 1; para revisar: 0, que no cuentan). Regla: x.";
    expect(explicarBloqueo(una)).toBe("Las consideraciones tienen 0 citas verificadas y se exige al menos 1.");
  });

  it("agotar un solo intento no dice «sus 1 intentos»", () => {
    const uno = explicarAlerta("consideraciones", "Se agotó el único intento de consideraciones sin resolver los errores bloqueantes; revise manualmente.", false);
    expect(uno).toMatchObject({ nivel: "alerta", titulo: "El sistema agotó su único intento con las consideraciones" });
    const tres = explicarAlerta("apertura", "Se agotaron los 3 intentos de apertura sin resolver los errores bloqueantes; revise manualmente.", false);
    expect(tres?.titulo).toBe("El sistema agotó sus 3 intentos con la apertura");
  });
});

describe("gruposDeReglas", () => {
  it("agrupa por etapa en el orden del proceso, sin repetidos", () => {
    const grupos = gruposDeReglas({
      caso_concreto: ["BLOQUEA: Ningún párrafo del caso concreto contiene un marcador de una cita verificada. Regla: x."],
      apertura: ["BLOQUEA: Los identificadores de reparo (R1, R2, ...) deben ser únicos.", "BLOQUEA: Los identificadores de reparo (R1, R2, ...) deben ser únicos."],
    });
    expect(grupos.map((g) => [g.nodo, g.etapa, g.reglas.length])).toEqual([
      ["apertura", "la apertura", 1],
      ["caso_concreto", "el caso concreto", 1],
    ]);
    expect(totalReglas(grupos)).toBe(2);
  });

  it("ignora lo que el servidor no informa o informa mal", () => {
    expect(gruposDeReglas(undefined)).toEqual([]);
    expect(gruposDeReglas(null)).toEqual([]);
    expect(gruposDeReglas({ apertura: "no es una lista", consideraciones: [1], caso_concreto: [] })).toEqual([]);
    expect(gruposDeReglas({ otro: ["BLOQUEA: x"] })).toEqual([]);
  });
});

describe("resumenReglas", () => {
  it("cuenta las reglas por etapa", () => {
    const grupos = gruposDeReglas({ apertura: ["BLOQUEA: a"], caso_concreto: ["BLOQUEA: b", "BLOQUEA: c"] });
    expect(resumenReglas(grupos)).toBe("No se cumplieron 3 reglas de calidad: 1 en la apertura y 2 en el caso concreto.");
    expect(resumenReglas(gruposDeReglas({ consideraciones: ["BLOQUEA: a"] }))).toBe("No se cumplió 1 regla de calidad: 1 en las consideraciones.");
    expect(resumenReglas([])).toBe("");
  });
});
