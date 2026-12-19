import { ErrorApi } from "../../api/cliente";
import type { PreferenciasIa, PreferenciasIaCuerpo } from "../../api/contrato";
import type { MockRuta } from "../../api/mock";

let preferencias: PreferenciasIa = {
  proveedor: "anthropic",
  modelo: "claude-sonnet-5-5",
  modelos: ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"],
  gemini: { modelo: "gemini-4-argon", razonamiento: "high" },
  modelos_gemini: ["gemini-4-argon", "gemini-4-carbon", "gemini-4-hydrogen"],
  razonamientos_gemini: {
    "gemini-4-argon": ["low", "medium", "high"],
    "gemini-4-carbon": ["low", "medium", "high"],
    "gemini-4-hydrogen": ["low", "medium", "high", "xhigh"],
  },
  api_key: true,
  gemini_key: false,
  jev_key: false,
  jev_key_invalida: false,
  jev: { modo: "apagado", umbral: 0.9 },
  effort: "high",
  max_tokens: 64000,
  max_retries: 1,
  origen: {
    proveedor: { fuente: "defecto", variable: null },
    modelo: { fuente: "defecto", variable: null },
    effort: { fuente: "defecto", variable: null },
    "gemini.modelo": { fuente: "defecto", variable: null },
    "gemini.razonamiento": { fuente: "defecto", variable: null },
    "jev.modo": { fuente: "defecto", variable: null },
    "jev.umbral": { fuente: "defecto", variable: null },
    max_tokens: { fuente: "defecto", variable: null },
    max_retries: { fuente: "defecto", variable: null },
  },
  aviso: null,
};

function errores(cuerpo: PreferenciasIaCuerpo): { campo: string; mensaje: string }[] {
  const lista: { campo: string; mensaje: string }[] = [];
  if (cuerpo.modelo !== undefined && !preferencias.modelos.includes(cuerpo.modelo)) lista.push({ campo: "modelo", mensaje: "debe ser uno de: claude-sonnet-5-5, claude-haiku-5-5 o claude-opus-5-5." });
  if (cuerpo.gemini?.modelo !== undefined && !preferencias.modelos_gemini.includes(cuerpo.gemini.modelo)) lista.push({ campo: "gemini.modelo", mensaje: "debe ser uno de: gemini-4-argon, gemini-4-carbon o gemini-4-hydrogen." });
  else if (cuerpo.gemini?.modelo !== undefined && cuerpo.gemini.razonamiento !== undefined && !(preferencias.razonamientos_gemini[cuerpo.gemini.modelo] ?? []).includes(cuerpo.gemini.razonamiento)) {
    lista.push({ campo: "gemini.razonamiento", mensaje: `con ${cuerpo.gemini.modelo} debe ser uno de: low, medium o high.` });
  }
  const umbral = cuerpo.jev?.umbral;
  if (umbral !== undefined && !(umbral >= 0 && umbral <= 1)) lista.push({ campo: "jev.umbral", mensaje: "debe estar entre 0 y 1." });
  const tokens = cuerpo.max_tokens;
  if (tokens !== undefined && (!Number.isInteger(tokens) || tokens < 4000 || tokens > 64000)) lista.push({ campo: "max_tokens", mensaje: "debe estar entre 4000 y 64000." });
  const reintentos = cuerpo.max_retries;
  if (reintentos !== undefined && (!Number.isInteger(reintentos) || reintentos < 0 || reintentos > 5)) lista.push({ campo: "max_retries", mensaje: "debe estar entre 0 y 5." });
  return lista;
}

const claveDe = (cuerpo: unknown): string => (typeof cuerpo === "object" && cuerpo !== null && "key" in cuerpo ? String(cuerpo.key).trim() : "");

export const mocks: MockRuta[] = [
  { metodo: "GET", ruta: "/api/ia", respuesta: () => structuredClone(preferencias) },
  {
    metodo: "PUT",
    ruta: "/api/ia",
    respuesta: ({ cuerpo }) => {
      const nuevo = cuerpo as PreferenciasIaCuerpo;
      const lista = errores(nuevo);
      if (lista.length) throw new ErrorApi(422, { errores: lista }, "Error 422");
      preferencias = { ...preferencias, ...nuevo, gemini: { ...preferencias.gemini, ...nuevo.gemini }, jev: { ...preferencias.jev, ...nuevo.jev } };
      return structuredClone(preferencias);
    },
  },
  {
    metodo: "POST",
    ruta: "/api/api-key",
    respuesta: ({ cuerpo }) => {
      if (!claveDe(cuerpo)) throw new ErrorApi(422, "La clave de Anthropic no puede estar vacía.", "La clave de Anthropic no puede estar vacía.");
      preferencias = { ...preferencias, api_key: true };
      return { api_key: true };
    },
  },
  {
    metodo: "POST",
    ruta: "/api/gemini-key",
    respuesta: ({ cuerpo }) => {
      if (!claveDe(cuerpo)) throw new ErrorApi(422, "La clave de Gemini no puede estar vacía.", "La clave de Gemini no puede estar vacía.");
      preferencias = { ...preferencias, gemini_key: true };
      return { gemini_key: true };
    },
  },
  {
    metodo: "POST",
    ruta: "/api/jev-key",
    respuesta: ({ cuerpo }) => {
      const clave = claveDe(cuerpo);
      if (!clave) throw new ErrorApi(422, "La clave de Jev no puede estar vacía.", "La clave de Jev no puede estar vacía.");
      if (!/^[\x21-\x7e]+$/.test(clave)) {
        const mensaje = "La clave de Jev solo admite caracteres ASCII visibles, sin espacios ni saltos de línea.";
        throw new ErrorApi(422, mensaje, mensaje);
      }
      preferencias = { ...preferencias, jev_key: true };
      return { jev_key: true };
    },
  },
];
