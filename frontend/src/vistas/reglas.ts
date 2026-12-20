import { enumerar, plural } from "../estado";

export type NodoReglas = "apertura" | "consideraciones" | "caso_concreto";

export interface GrupoReglas {
  nodo: NodoReglas;
  /** El nombre de la etapa con su artículo, para frases corridas: «la apertura». */
  etapa: string;
  reglas: string[];
}

export type ReglasSinCumplir = Partial<Record<NodoReglas, string[]>>;

const ETAPAS: readonly (readonly [NodoReglas, string])[] = [
  ["apertura", "la apertura"],
  ["consideraciones", "las consideraciones"],
  ["caso_concreto", "el caso concreto"],
];

export const ETIQUETA_ETAPA: Record<NodoReglas, string> = {
  apertura: "Apertura (secciones II a IV)",
  consideraciones: "Consideraciones (sección V)",
  caso_concreto: "Caso concreto (sección VI)",
};

const CORTES_AL_MODELO = [/\s*Regla de las citas:.*$/s, /\s*Regla de oro:.*$/s, /\s*Regla:.*$/s];
/** Lo que falta cuando los pasajes «para revisar» bastan para el mínimo: el juez los confirma, el modelo no se vuelve a llamar. */
const CONFIRMACIONES_DEL_JUEZ = /(?:Falta 1 confirmación|Faltan \d+ confirmaciones) del juez/;

/**
 * Lo que un error bloqueante significa para quien revisa. El validador redacta sus errores como instrucciones para el
 * modelo («Sustituya las citas…», «Regla: …»); aquí se deja el hecho y se quita lo que solo le sirve al modelo.
 */
export function explicarBloqueo(mensaje: string): string {
  const texto = mensaje.replace(/^BLOQUEA:\s*/, "").trim();
  const sinInstrucciones = CORTES_AL_MODELO.reduce((t, corte) => t.replace(corte, ""), texto).trim();
  let m: RegExpExecArray | null;
  if ((m = /^Las consideraciones tienen (\d+) citas? verificadas?(?: distintas?)?; se exigen? al menos (\d+)/.exec(texto))) {
    const [, tiene = "0", exige = "0"] = m;
    const n = Number(tiene);
    const noCuentan = [...texto.matchAll(/^- Cita (\S+) \((.+?)\):/gm)].map((c) => `${c[1]} (${c[2]})`);
    const juez = CONFIRMACIONES_DEL_JUEZ.exec(texto)?.[0].toLowerCase();
    return (
      `Las consideraciones tienen ${n === 1 ? "1 cita verificada" : `${n} citas verificadas`} y ${exige === "1" ? "se exige" : "se exigen"} al menos ${exige}${juez ? `: ${juez}` : ""}.` +
      (noCuentan.length > 0 ? ` Citas que no cuentan: ${noCuentan.join(", ")}.` : "")
    );
  }
  if ((m = /^La cita (\S+) \((.+?)\) fue rechazada:\s*(.*)$/s.exec(sinInstrucciones))) {
    const motivo = (m[3] ?? "").trim();
    const propio = motivo !== "" && !motivo.startsWith("su detalle está en");
    return `La cita ${m[1]} (${m[2]}) fue rechazada${propio ? `: ${motivo}` : "."}`;
  }
  if ((m = /^El marcador \[\[CITA:([^\]]+)\]\] no corresponde a ninguna cita (?:verificada|propuesta)/.exec(texto))) {
    return `El texto remite a una cita (${m[1]}) que no está entre las verificadas.`;
  }
  if ((m = /^El marcador \[\[CITA:([^\]]+)\]\] usa una cita rechazada \((.+?)\)/.exec(texto))) {
    return `El texto se apoya en la cita ${m[1]} (${m[2]}), que fue rechazada.`;
  }
  return sinInstrucciones.replace(/un marcador de una cita verificada/, "una cita de jurisprudencia verificada");
}

const esLista = (v: unknown): v is string[] => Array.isArray(v) && v.every((x) => typeof x === "string");

/** Los errores bloqueantes sin resolver por etapa, ya explicados y sin repetidos; vacío si el servidor no los informa. */
export function gruposDeReglas(crudo: unknown): GrupoReglas[] {
  if (typeof crudo !== "object" || crudo === null) return [];
  const mapa = crudo as Record<string, unknown>;
  return ETAPAS.flatMap(([nodo, etapa]) => {
    const mensajes = mapa[nodo];
    if (!esLista(mensajes)) return [];
    const reglas = [...new Set(mensajes.map(explicarBloqueo).filter((r) => r !== ""))];
    return reglas.length > 0 ? [{ nodo, etapa, reglas }] : [];
  });
}

export const totalReglas = (grupos: readonly GrupoReglas[]): number => grupos.reduce((n, g) => n + g.reglas.length, 0);

/** «No se cumplieron 3 reglas de calidad: 1 en la apertura y 2 en el caso concreto.» */
export function resumenReglas(grupos: readonly GrupoReglas[]): string {
  const n = totalReglas(grupos);
  if (n === 0) return "";
  const donde = enumerar(grupos.map((g) => `${g.reglas.length} en ${g.etapa}`));
  return `${n === 1 ? "No se cumplió" : "No se cumplieron"} ${plural(n, "regla")} de calidad: ${donde}.`;
}

const GUIA_ANTES_DE_DECIDIR: Partial<Record<NodoReglas, string>> = {
  apertura: "la apertura",
  consideraciones: "las consideraciones",
};

/**
 * Cómo se lee en el borrador un error bloqueante o el aviso de que se agotaron los intentos: en lenguaje del despacho y, para la
 * apertura y las consideraciones, con lo que se puede hacer (no impide decidir, pero se corrige pidiendo una corrección).
 * `null` si el mensaje es otro.
 */
export function explicarAlerta(nodo: string, mensaje: string, bloquea: boolean): { nivel: "mal" | "alerta"; titulo: string; linea: string | null; lineaCompleta: true; detalle: null } | null {
  const agotados = /^Se agot(?:aron los (\d+) intentos|ó el único intento) de (\w+) sin resolver los errores bloqueantes; revise manualmente\.$/.exec(mensaje);
  if (agotados) {
    const etapa = ETAPAS.find(([n]) => n === agotados[2])?.[1];
    return {
      nivel: "alerta",
      titulo: `El sistema agotó ${agotados[1] ? `sus ${agotados[1]} intentos` : "su único intento"}${etapa ? ` con ${etapa}` : ""}`,
      linea: "Quedaron reglas de calidad sin cumplir: están en «Corregir antes de firmar».",
      lineaCompleta: true,
      detalle: null,
    };
  }
  if (!bloquea) return null;
  const etapa = GUIA_ANTES_DE_DECIDIR[nodo as NodoReglas];
  return {
    nivel: "mal",
    titulo: explicarBloqueo(mensaje),
    linea: !etapa
      ? null
      : CONFIRMACIONES_DEL_JUEZ.test(mensaje)
        ? "No impide decidir, pero debe resolverse antes de firmar: confirme en las citas «para revisar» el pasaje que respalde su regla. No llama al modelo."
        : `No impide decidir, pero debe corregirse antes de firmar. Use «Pedir correcciones» para rehacer ${etapa}: el sistema le envía este error al modelo.`,
    lineaCompleta: true,
    detalle: null,
  };
}

/** Lo que dice la barra inferior del borrador de los puntos por revisar: ninguno impide decidir, pero lo de «Corregir antes de firmar» sí impide firmar. */
export function lineaDePendientes(revisados: number, total: number, porCorregir: number): string {
  const resto =
    porCorregir > 0
      ? `No impiden decidir, pero ${porCorregir === 1 ? "1 punto debe corregirse" : `${porCorregir} puntos deben corregirse`} antes de firmar.`
      : "No bloquean la decisión.";
  return `Lleva ${revisados} de ${total}. ${resto}`;
}

export const avisoDePendientes = (hayPorCorregir: boolean): string =>
  hayPorCorregir ? "Nada de esto impide decidir, pero lo de «Corregir antes de firmar» debe resolverse antes de firmar." : "Nada de esto bloquea la decisión.";

/** Los puntos de «Corregir antes de firmar» (nivel «mal» de las citas) que aún no se marcaron como revisados. */
export const contarPorCorregir = (items: readonly { nivel: string; grupo: string; clave: string }[], revisados: ReadonlySet<string>): number =>
  items.filter((i) => i.nivel === "mal" && i.grupo === "citas" && !revisados.has(i.clave)).length;
