import { ErrorApi } from "../../api/cliente";
import type { PreferenciasIa, PreferenciasIaCuerpo, ProveedorNuevo, ProveedorVista, ProveedoresEstado } from "../../api/contrato";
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
  jev_key: true,
  jev_key_invalida: false,
  jev: { modo: "apagado", umbral: 0.9 },
  effort: "high",
  max_tokens: 64000,
  max_retries: 1,
  guia_esfuerzo: {
    "claude-haiku-5-5": {
      recomendado: "high",
      riesgos: {
        xhigh: {
          nivel: "alto",
          alternativa: "high",
          aviso:
            "Con Haiku 5.5 y esfuerzo xhigh, la redacción de un expediente grande puede agotar el tope de salida: la respuesta se corta después de varios minutos y esa llamada se cobra completa. Para este modelo se recomienda high.",
        },
        max: {
          nivel: "alto",
          alternativa: "high",
          aviso:
            "Con Haiku 5.5 y esfuerzo max, la redacción de un expediente grande puede agotar el tope de salida: la respuesta se corta después de varios minutos y esa llamada se cobra completa. Para este modelo se recomienda high.",
        },
        high: {
          nivel: "poco_margen",
          alternativa: "medium",
          aviso: "Con Haiku 5.5 y esfuerzo high, la redacción de un expediente grande deja poco margen bajo el tope de salida y puede cortarse. Con medium el modelo razona menos y deja más margen.",
        },
      },
    },
  },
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

const admin = (id: string, tipo: ProveedorVista["tipo"], nombre: string): ProveedorVista => ({
  id,
  tipo,
  nombre,
  origen: "administracion",
  modelo: null,
  estado: "lista",
  mensaje: null,
  predeterminado: true,
  activo: true,
  eliminable: false,
});

let propios: ProveedorVista[] = [];
let activoRedaccion = "admin-anthropic";
let activoJev = "admin-jev";

function proveedores(): ProveedoresEstado {
  const redaccion = [admin("admin-anthropic", "anthropic", "Anthropic"), ...propios.filter((p) => p.tipo !== "jev")];
  const jev = [admin("admin-jev", "jev", "Jev (TypeSafe AI)"), ...propios.filter((p) => p.tipo === "jev")];
  return {
    propios_permitidos: true,
    max_propios: 6,
    propios_persisten: false,
    redaccion: { activo: activoRedaccion, predeterminado: "admin-anthropic", proveedores: redaccion.map((p) => ({ ...p, activo: p.id === activoRedaccion })) },
    jev: { activo: activoJev, predeterminado: "admin-jev", proveedores: jev.map((p) => ({ ...p, activo: p.id === activoJev })) },
    ajustes_guardados: [],
  };
}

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

const idDe = (ruta: string) => decodeURIComponent(/\/api\/ia\/proveedores\/([^/]+)/.exec(ruta)?.[1] ?? "");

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
  { metodo: "GET", ruta: "/api/ia/proveedores", respuesta: () => proveedores() },
  {
    metodo: "POST",
    ruta: "/api/ia/proveedores",
    respuesta: ({ cuerpo }) => {
      const nuevo = cuerpo as ProveedorNuevo;
      if (!nuevo.clave.trim()) throw new ErrorApi(422, `La clave de ${nuevo.tipo === "jev" ? "Jev" : nuevo.tipo === "gemini" ? "Gemini" : "Anthropic"} no puede estar vacía.`, "Error 422");
      const id = `propio-${propios.length + 1}`;
      propios = [
        ...propios,
        { id, tipo: nuevo.tipo, nombre: nuevo.nombre ?? `${nuevo.tipo === "gemini" ? "Gemini" : nuevo.tipo === "jev" ? "Jev" : "Anthropic"} (propio)`, origen: "propio", modelo: nuevo.modelo ?? null, estado: "lista", mensaje: null, predeterminado: false, activo: false, eliminable: true },
      ];
      if (nuevo.tipo === "jev") activoJev = id;
      else activoRedaccion = id;
      return proveedores();
    },
  },
  {
    metodo: "PUT",
    ruta: /\/api\/ia\/proveedores\/[^/]+\/activo$/,
    respuesta: ({ ruta }) => {
      const id = idDe(ruta);
      const tipo = id === "admin-jev" ? "jev" : propios.find((p) => p.id === id)?.tipo;
      if (tipo === "jev") activoJev = id;
      else activoRedaccion = id;
      return proveedores();
    },
  },
  {
    metodo: "DELETE",
    ruta: /\/api\/ia\/proveedores\/[^/]+$/,
    respuesta: ({ ruta }) => {
      const id = idDe(ruta);
      if (id.startsWith("admin-")) throw new ErrorApi(403, "El proveedor de la administración no se puede quitar desde la aplicación.", "Error 403");
      propios = propios.filter((p) => p.id !== id);
      if (activoRedaccion === id) activoRedaccion = "admin-anthropic";
      if (activoJev === id) activoJev = "admin-jev";
      return proveedores();
    },
  },
  { metodo: "POST", ruta: "/api/ia/restablecer", respuesta: () => proveedores() },
];
