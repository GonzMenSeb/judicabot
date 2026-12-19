import { describe, expect, it } from "vitest";
import { ErrorApi, MENSAJE_NO_DISPONIBLE, MENSAJE_RED, MENSAJE_RESPUESTA } from "../../api/cliente";
import type { PreferenciasIa } from "../../api/contrato";
import { aCuerpo, aFormulario, avisoTokens, enteroConMiles, igual, leerErrorServidor, nivelAjustado, validar } from "./formulario";

const prefs: PreferenciasIa = {
  proveedor: "anthropic",
  modelo: "claude-sonnet-5-5",
  modelos: ["claude-sonnet-5-5", "claude-opus-5-5"],
  gemini: { modelo: "gemini-4-hydrogen", razonamiento: "xhigh" },
  modelos_gemini: ["gemini-4-argon", "gemini-4-hydrogen"],
  razonamientos_gemini: { "gemini-4-argon": ["low", "medium", "high"], "gemini-4-hydrogen": ["low", "medium", "high", "xhigh"] },
  api_key: true,
  gemini_key: true,
  jev_key: false,
  jev_key_invalida: false,
  jev: { modo: "sombra", umbral: 0.87 },
  effort: "high",
  max_tokens: 64000,
  max_retries: 1,
  origen: {},
  aviso: null,
};

describe("formulario", () => {
  it("convierte ida y vuelta sin perder el umbral y no envía nada que el usuario no tocó", () => {
    const f = aFormulario(prefs);
    expect(f.umbral).toBe(87);
    expect(aCuerpo(f, prefs)).toEqual({});
    expect(aCuerpo({ ...f, umbral: 90 }, prefs)).toEqual({ jev: { umbral: 0.9 } });
    expect(igual(f, aFormulario(prefs))).toBe(true);
    expect(igual({ ...f, maxTokens: " 64000 " }, f)).toBe(true);
    expect(igual({ ...f, maxRetries: "2" }, f)).toBe(false);
    expect(igual({ ...f, proveedor: "gemini" }, f)).toBe(false);
    expect(igual({ ...f, razonamiento: "low" }, f)).toBe(false);
  });

  it("envía solo lo que cambió, para que guardar un ajuste no congele en disco lo que fija el servidor", () => {
    const f = aFormulario(prefs);
    expect(aCuerpo({ ...f, maxRetries: "2" }, prefs)).toEqual({ max_retries: 2 });
    expect(aCuerpo({ ...f, maxTokens: "32.000" }, prefs)).toEqual({ max_tokens: 32000 });
    expect(aCuerpo({ ...f, modo: "relleno" }, prefs)).toEqual({ jev: { modo: "relleno" } });
    expect(aCuerpo({ ...f, modelo: "claude-opus-5-5" }, prefs)).toEqual({ modelo: "claude-opus-5-5" });
    expect(aCuerpo({ ...f, effort: "max" }, prefs)).toEqual({ effort: "max" });
    expect(aCuerpo({ ...f, modo: "relleno", umbral: 50, maxRetries: "0" }, prefs)).toEqual({ jev: { modo: "relleno", umbral: 0.5 }, max_retries: 0 });
  });

  it("envía el modelo de Gemini y su nivel juntos, porque el servidor valida el nivel contra el modelo", () => {
    const f = aFormulario(prefs);
    expect(aCuerpo({ ...f, razonamiento: "low" }, prefs)).toEqual({ gemini: { modelo: "gemini-4-hydrogen", razonamiento: "low" } });
    expect(aCuerpo({ ...f, modeloGemini: "gemini-4-argon", razonamiento: "high" }, prefs)).toEqual({ gemini: { modelo: "gemini-4-argon", razonamiento: "high" } });
  });

  it("entiende el punto de miles del máximo de tokens, que es el formato que muestra la ayuda", () => {
    for (const texto of ["32.000", "32,000", "32 000", "32\u00a0000", "64.000", "4.000", " 32.000 ", "32000"]) {
      expect(enteroConMiles(texto), texto).toBe(Number(texto.replace(/\D/g, "")));
    }
    for (const texto of ["", "32.0", "32.50", "3.2000", "32.00.0", "1.000,000", "32,5", "abc", "32k", "-32000", "1e4", "٣٢٠٠٠"]) {
      expect(enteroConMiles(texto), texto).toBeNull();
    }
    const f = aFormulario(prefs);
    expect(validar({ ...f, maxTokens: "32.000" }, prefs).max_tokens).toBeUndefined();
    expect(validar({ ...f, maxTokens: "64.000" }, prefs).max_tokens).toBeUndefined();
    expect(aCuerpo({ ...f, maxTokens: "32.000" }, prefs).max_tokens).toBe(32000);
    expect(igual({ ...f, maxTokens: "64.000" }, f)).toBe(true);
    expect(igual({ ...f, maxTokens: "32.000" }, f)).toBe(false);
  });

  it("dice qué escribir cuando el valor no es un entero o está fuera de rango, sin repetir el formato rechazado", () => {
    const f = aFormulario(prefs);
    const sinDigitos = validar({ ...f, maxTokens: "32.5" }, prefs).max_tokens;
    expect(sinDigitos).toBe("Escriba solo dígitos, sin decimales ni letras, por ejemplo 32000.");
    expect(validar({ ...f, maxTokens: "12" }, prefs).max_tokens).toBe("Escriba un valor entre 4.000 y 64.000 tokens, por ejemplo 32000.");
    expect(validar({ ...f, maxTokens: "70.000" }, prefs).max_tokens).toBe("Escriba un valor entre 4.000 y 64.000 tokens, por ejemplo 32000.");
  });

  it("avisa que un tope bajo corta el borrador sin impedir guardarlo", () => {
    expect(avisoTokens("4000")).toBe("Con menos de 16.000 tokens es probable que el borrador se corte.");
    expect(avisoTokens("12.000")).toContain("16.000");
    expect(avisoTokens("16000")).toBeNull();
    expect(avisoTokens("64000")).toBeNull();
    expect(avisoTokens("12")).toBeNull();
    expect(avisoTokens("abc")).toBeNull();
    expect(validar({ ...aFormulario(prefs), maxTokens: "8000" }, prefs)).toEqual({});
  });

  it("solo envía las opciones del proveedor que tiene clave y modelos", () => {
    const f = {
      ...aFormulario(prefs),
      modelo: "claude-opus-5-5",
      effort: "max" as const,
      modeloGemini: "gemini-4-argon",
      razonamiento: "low" as const,
      modo: "relleno" as const,
      umbral: 50,
      maxTokens: "32000",
      maxRetries: "2",
    };
    expect(aCuerpo(f, prefs)).toEqual({
      modelo: "claude-opus-5-5",
      effort: "max",
      gemini: { modelo: "gemini-4-argon", razonamiento: "low" },
      jev: { modo: "relleno", umbral: 0.5 },
      max_tokens: 32000,
      max_retries: 2,
    });
    expect(aCuerpo(f, { ...prefs, gemini_key: false })).not.toHaveProperty("gemini");
    const sinAnthropic = aCuerpo(f, { ...prefs, api_key: false });
    expect(sinAnthropic).not.toHaveProperty("modelo");
    expect(sinAnthropic).not.toHaveProperty("effort");
    expect(aCuerpo(f, { ...prefs, modelos_gemini: [] })).not.toHaveProperty("gemini");
    expect(aCuerpo(f, { ...prefs, api_key: false, gemini_key: false })).toEqual({
      jev: { modo: "relleno", umbral: 0.5 },
      max_tokens: 32000,
      max_retries: 2,
    });
  });

  it("solo envía el proveedor cuando el usuario lo cambió", () => {
    const f = aFormulario(prefs);
    expect(aCuerpo(f, prefs)).not.toHaveProperty("proveedor");
    expect(aCuerpo({ ...f, proveedor: "gemini" }, prefs)).toMatchObject({ proveedor: "gemini" });
    expect(aCuerpo({ ...f, proveedor: "gemini" }, { ...prefs, proveedor: "gemini" })).not.toHaveProperty("proveedor");
    expect(aCuerpo({ ...f, proveedor: "anthropic" }, { ...prefs, proveedor: "gemini" })).toMatchObject({ proveedor: "anthropic" });
  });

  it("valida rangos, enteros y modelos desconocidos", () => {
    const f = aFormulario(prefs);
    expect(validar(f, prefs)).toEqual({});
    expect(validar({ ...f, maxTokens: "64001" }, prefs).max_tokens).toBeTruthy();
    expect(validar({ ...f, maxTokens: "12,5" }, prefs).max_tokens).toBeTruthy();
    expect(validar({ ...f, maxTokens: "" }, prefs).max_tokens).toBeTruthy();
    expect(validar({ ...f, maxTokens: "3999" }, prefs).max_tokens).toBeTruthy();
    expect(validar({ ...f, maxTokens: "4000" }, prefs).max_tokens).toBeUndefined();
    expect(validar({ ...f, maxTokens: "10" }, prefs).max_tokens).toBeTruthy();
    expect(validar({ ...f, maxRetries: "-1" }, prefs).max_retries).toBeTruthy();
    expect(validar({ ...f, maxRetries: "0" }, prefs).max_retries).toBeUndefined();
    expect(validar({ ...f, maxRetries: "6" }, prefs).max_retries).toBeTruthy();
    expect(validar({ ...f, modelo: "otro" }, prefs).modelo).toBeTruthy();
    expect(validar({ ...f, umbral: 101 }, prefs).umbral).toBeTruthy();
  });

  it("valida el modelo y el nivel de Gemini solo con su clave", () => {
    const f = aFormulario(prefs);
    expect(validar({ ...f, modeloGemini: "gemini-4-carbon" }, prefs).gemini_modelo).toBe("Elija uno de los modelos disponibles.");
    expect(validar({ ...f, modeloGemini: "gemini-4-argon" }, prefs).razonamiento).toBe("Elija un nivel que admita el modelo.");
    expect(validar({ ...f, modeloGemini: "gemini-4-argon", razonamiento: "high" }, prefs)).toEqual({});
    expect(validar({ ...f, modeloGemini: "gemini-4-carbon" }, { ...prefs, gemini_key: false })).toEqual({});
    expect(validar({ ...f, modelo: "otro" }, { ...prefs, api_key: false })).toEqual({});
  });

  it("ajusta el nivel al cambiar a un modelo que no lo admite", () => {
    expect(nivelAjustado(prefs, "gemini-4-argon", "xhigh")).toBe("high");
    expect(nivelAjustado(prefs, "gemini-4-argon", "low")).toBe("low");
    expect(nivelAjustado(prefs, "gemini-4-hydrogen", "xhigh")).toBe("xhigh");
    expect(nivelAjustado({ ...prefs, razonamientos_gemini: { x: ["low", "medium"] } }, "x", "xhigh")).toBe("medium");
  });

  it("interpreta los errores del servidor", () => {
    const campos = leerErrorServidor(new ErrorApi(422, { errores: [{ campo: "jev.umbral", mensaje: "debe ser un número finito." }] }, "Error 422"), "x");
    expect(campos).toEqual({ campos: { umbral: "Debe ser un número finito." }, generales: [] });
    const gemini = leerErrorServidor(
      new ErrorApi(422, { errores: [{ campo: "gemini.razonamiento", mensaje: "con gemini-4-argon debe ser uno de: low, medium o high." }, { campo: "proveedor", mensaje: "no." }] }, "Error 422"),
      "x",
    );
    expect(gemini.campos).toEqual({ razonamiento: "Con gemini-4-argon debe ser uno de: low, medium o high.", proveedor: "No." });
    expect(leerErrorServidor(new ErrorApi(422, { errores: [{ campo: "gemini.modelo", mensaje: "m." }] }, "Error 422"), "x").campos).toEqual({ gemini_modelo: "M." });
    expect(leerErrorServidor(new ErrorApi(422, "Clave inválida.", "Clave inválida."), "x").generales).toEqual(["Clave inválida."]);
    expect(leerErrorServidor(new ErrorApi(502, null, "Error 502"), "x").generales).toEqual([MENSAJE_NO_DISPONIBLE]);
    expect(leerErrorServidor(new ErrorApi(200, null, MENSAJE_RESPUESTA), "No se pudo conectar.").generales).toEqual([MENSAJE_RESPUESTA]);
    expect(leerErrorServidor(new ErrorApi(400, null, "Error 400"), "No se pudo.").generales).toEqual(["No se pudo."]);
    expect(leerErrorServidor(new TypeError("Failed to fetch"), "Sin conexión.").generales).toEqual(["Sin conexión."]);
    expect(leerErrorServidor(new ErrorApi(0, null, MENSAJE_RED), "x").generales).toEqual([MENSAJE_RED]);
  });
});
