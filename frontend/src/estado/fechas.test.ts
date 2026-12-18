import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  avisoAutoLejosDelReparto,
  avisoPosteriorAHoy,
  diaLocal,
  diasEntre,
  errorAutoAnteriorAlReparto,
  errorDeFecha,
  ETIQUETA,
  fechaLargaEs,
  fechaValida,
  hoyColombia,
  hoyColombiaLocal,
} from "./fechas";

interface Contrato {
  etiquetas: Record<string, string>;
  error_de_fecha: { valor: string; etiqueta: string; mensaje: string | null }[];
  auto_anterior_al_reparto: { auto: string; reparto: string; mensaje: string }[];
  posterior_a_hoy: { etiqueta: string; dia: string; hoy: string; mensaje: string }[];
}

const contrato = JSON.parse(readFileSync(join(import.meta.dirname, "../../../backend/tests/fixtures/fechas_mensajes.json"), "utf8")) as Contrato;

describe("el contrato de mensajes con el servidor", () => {
  it("las etiquetas son las mismas", () => {
    expect({ ...ETIQUETA }).toEqual(contrato.etiquetas);
  });

  it.each(contrato.error_de_fecha.map((c) => [c.etiqueta, JSON.stringify(c.valor), c] as const))("error_de_fecha %s %s", (_e, _v, caso) => {
    expect(errorDeFecha(caso.valor, contrato.etiquetas[caso.etiqueta]!)).toBe(caso.mensaje);
    expect(fechaValida(caso.valor)).toBe(caso.mensaje === null);
  });

  it("el auto anterior al reparto", () => {
    for (const caso of contrato.auto_anterior_al_reparto) expect(errorAutoAnteriorAlReparto(caso.auto, caso.reparto)).toBe(caso.mensaje);
  });

  it("una fecha posterior a hoy", () => {
    for (const caso of contrato.posterior_a_hoy) expect(avisoPosteriorAHoy(contrato.etiquetas[caso.etiqueta]!, caso.dia, caso.hoy)).toBe(caso.mensaje);
  });
});

describe("diaLocal y fechaLargaEs", () => {
  it("no confunde los años 0–99 con 1900–1999", () => {
    expect(diaLocal("0026-11-17")?.getFullYear()).toBe(26);
    expect(fechaLargaEs("0026-11-17")).toBe("17 de noviembre de 26");
    expect(fechaLargaEs("2026-11-17")).toBe("17 de noviembre de 2026");
  });

  it("rechaza lo que no es un día real", () => {
    for (const texto of ["2026-02-30", "2026-13-01", "20266-11-17", "26-11-17", "", "abc", "2026-1-1"]) expect(diaLocal(texto)).toBeNull();
    expect(diaLocal("2028-02-29")?.getDate()).toBe(29);
    expect(fechaLargaEs("2026-02-30")).toBe("");
  });
});

describe("hoy en Colombia", () => {
  it("sigue a UTC−5 aunque el navegador esté en otra zona", () => {
    expect(hoyColombia(new Date("2026-12-31T23:59:59-05:00"))).toBe("2026-12-31");
    expect(hoyColombia(new Date("2027-01-01T04:59:59Z"))).toBe("2026-12-31");
    expect(hoyColombia(new Date("2027-01-01T05:00:00Z"))).toBe("2027-01-01");
    expect(hoyColombia(new Date("2026-12-18T03:00:00Z"))).toBe("2026-12-17");
  });

  it("la fecha local de hoy lleva el mismo día", () => {
    const dia = hoyColombiaLocal(new Date("2027-01-01T04:59:59Z"));
    expect([dia.getFullYear(), dia.getMonth() + 1, dia.getDate()]).toEqual([2026, 12, 31]);
  });
});

describe("avisos que no impiden guardar", () => {
  it("una fecha igual o anterior a hoy no avisa", () => {
    expect(avisoPosteriorAHoy(ETIQUETA.recibido, "2026-12-18", "2026-12-18")).toBeNull();
    expect(avisoPosteriorAHoy(ETIQUETA.recibido, "2025-01-01", "2026-12-18")).toBeNull();
    expect(avisoPosteriorAHoy(ETIQUETA.recibido, "", "2026-12-18")).toBeNull();
    expect(avisoPosteriorAHoy(ETIQUETA.recibido, "0026-11-17", "2026-12-18")).toBeNull();
  });

  it("el auto a más de 30 días del reparto avisa; hasta 30 no", () => {
    expect(diasEntre("2026-10-07", "2026-11-06")).toBe(30);
    expect(avisoAutoLejosDelReparto("2026-11-06", "2026-10-07")).toBeNull();
    expect(avisoAutoLejosDelReparto("2026-11-07", "2026-10-07")).toBe(
      "La fecha del auto (7 de noviembre de 2026) es más de 30 días posterior a la fecha de reparto (7 de octubre de 2026): revise que sea correcta.",
    );
    expect(avisoAutoLejosDelReparto("2062-10-08", "2026-10-07")).toContain("8 de octubre de 2062");
    expect(avisoAutoLejosDelReparto("", "2026-10-07")).toBeNull();
    expect(avisoAutoLejosDelReparto("0026-10-08", "2026-10-07")).toBeNull();
  });

  it("el auto el mismo día del reparto o después no es un error", () => {
    expect(errorAutoAnteriorAlReparto("2026-10-07", "2026-10-07")).toBeNull();
    expect(errorAutoAnteriorAlReparto("2026-10-08", "2026-10-07")).toBeNull();
    expect(errorAutoAnteriorAlReparto("", "2026-10-07")).toBeNull();
    expect(errorAutoAnteriorAlReparto("0026-10-01", "2026-10-07")).toBeNull();
  });
});
