import { avisoAutoLejosDelReparto, avisoPosteriorAHoy, errorAutoAnteriorAlReparto, errorDeFecha, ETIQUETA } from "../../estado/fechas";
import { CLAVES_AUTO, CLAVES_DE_AGENCIA, OBLIGATORIOS } from "./tipos";
import type { ClaveAuto, ClaveDeAgencia, DatosAuto, DocResumen, ResumenIngesta, RevisionCuerpo, RolDoc } from "./tipos";

export type CambiosRoles = Record<string, RolDoc>;
/** Lo editado en el formulario; `agencia` (la casilla) y `titular` no son campos del auto: con agencia oficiosa la titular es el `accionante` que se guarda. */
export type EdicionAuto = Partial<Record<ClaveAuto, string>> & { agencia?: boolean; titular?: string };

export interface VistaAgencia {
  activa: boolean;
  agente: string;
  genero: string;
  titular: string;
}

/** La agencia oficiosa tal como la ve el formulario: lo guardado y, encima, lo editado. La titular no se propone: la elige el despacho. */
export function vistaAgencia(base: DatosAuto, edicion: EdicionAuto): VistaAgencia {
  const guardada = Boolean(base.agente_oficioso);
  return {
    activa: edicion.agencia ?? guardada,
    agente: edicion.agente_oficioso ?? base.agente_oficioso ?? "",
    genero: edicion.agente_oficioso_genero ?? base.agente_oficioso_genero ?? "",
    titular: edicion.titular ?? (guardada ? (base.accionante ?? "") : ""),
  };
}

const esDeAgencia = (clave: ClaveAuto): clave is ClaveDeAgencia => (CLAVES_DE_AGENCIA as readonly string[]).includes(clave);

const normal = (texto: string): string =>
  texto
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();

const calidad = (genero: string): string => (genero === "f" ? "agente oficiosa" : "agente oficioso");

/** «AGENTE, COMO AGENTE OFICIOSA DE TITULAR» como saldrá en el encabezado del fallo; null mientras falte algo. */
export function encabezadoDeAgencia(v: VistaAgencia): string | null {
  const [agente, titular] = [v.agente.trim(), v.titular.trim()];
  return agente && titular && v.genero ? `${agente}, como ${calidad(v.genero)} de ${titular}`.toUpperCase() : null;
}

function cambiosDeAgencia(base: DatosAuto, edicion: EdicionAuto): Partial<DatosAuto> {
  const v = vistaAgencia(base, edicion);
  const guardada = Boolean(base.agente_oficioso);
  if (!v.activa) return guardada ? { agente_oficioso: null, agente_oficioso_genero: null } : {};
  const [agente, titular] = [v.agente.trim(), v.titular.trim()];
  if (!agente && !guardada) return {};
  const cambios: Partial<DatosAuto> = {};
  if (agente !== (base.agente_oficioso ?? "")) cambios.agente_oficioso = agente || null;
  if (v.genero !== (base.agente_oficioso_genero ?? "")) cambios.agente_oficioso_genero = v.genero || null;
  // El servidor exige la titular explícita al guardar la agencia: se envía aunque sea el nombre que ya se leyó.
  if (titular !== (base.accionante ?? "") || Object.keys(cambios).length > 0) cambios.accionante = titular || null;
  return cambios;
}

export function cambiosAuto(base: DatosAuto, edicion: EdicionAuto): Partial<DatosAuto> {
  const cambios: Partial<DatosAuto> = {};
  const enAgencia = vistaAgencia(base, edicion).activa;
  for (const clave of CLAVES_AUTO) {
    if (esDeAgencia(clave) || (clave === "accionante" && enAgencia)) continue;
    const valor = edicion[clave];
    if (valor === undefined) continue;
    const limpio = valor.trim();
    if (limpio !== (base[clave] ?? "")) cambios[clave] = limpio || null;
  }
  return { ...cambios, ...cambiosDeAgencia(base, edicion) };
}

export type TextosAuto = Partial<Record<ClaveAuto, string>>;

const valorAuto = (base: DatosAuto, edicion: EdicionAuto, clave: ClaveAuto): string => (edicion[clave] ?? base[clave] ?? "").trim();

/**
 * Lo que impide guardar las fechas del auto que el usuario editó (el servidor aplica lo mismo y es quien decide).
 * Solo se revisan las fechas editadas: las demás vienen del servidor ya válidas. La fecha del auto solo se compara con el
 * reparto si se editó: si no, el servidor la deriva del reparto al guardar.
 */
export function erroresAuto(base: DatosAuto, edicion: EdicionAuto): TextosAuto {
  const errores: TextosAuto = {};
  for (const [clave, etiqueta] of [
    ["fecha_reparto", ETIQUETA.reparto],
    ["fecha", ETIQUETA.auto],
  ] as const) {
    const valor = valorAuto(base, edicion, clave);
    const motivo = edicion[clave] !== undefined && valor ? errorDeFecha(valor, etiqueta) : null;
    if (motivo) errores[clave] = motivo;
  }
  if (!errores.fecha && !errores.fecha_reparto && edicion.fecha !== undefined) {
    const orden = errorAutoAnteriorAlReparto(valorAuto(base, edicion, "fecha"), valorAuto(base, edicion, "fecha_reparto"));
    if (orden) errores.fecha = orden;
  }
  return { ...errores, ...erroresDeAgencia(base, edicion) };
}

/** Con la casilla marcada hacen falta el agente, su calidad y la titular, y no pueden ser la misma persona; el servidor aplica lo mismo. */
function erroresDeAgencia(base: DatosAuto, edicion: EdicionAuto): TextosAuto {
  const v = vistaAgencia(base, edicion);
  if (!v.activa) return {};
  if (!v.agente.trim()) return { agente_oficioso: "Elija quién actúa como agente oficioso, o desmarque «Agencia oficiosa»." };
  if (!v.titular.trim()) return { accionante: "Elija la titular de los derechos: es a quien se ampara." };
  if (normal(v.agente) === normal(v.titular)) return { agente_oficioso: "El agente oficioso y la titular de los derechos deben ser personas distintas." };
  return v.genero ? {} : { agente_oficioso_genero: "Indique si es agente oficiosa o agente oficioso." };
}

/** Lo que vale pero conviene revisar: un reparto posterior a hoy, un auto muy posterior al reparto, o un accionante o accionada vaciados (se repone el nombre leído). No impide guardar. */
export function avisosAuto(base: DatosAuto, edicion: EdicionAuto, hoy: string): TextosAuto {
  const avisos: TextosAuto = {};
  const [fecha, reparto] = [valorAuto(base, edicion, "fecha"), valorAuto(base, edicion, "fecha_reparto")];
  const deReparto = avisoPosteriorAHoy(ETIQUETA.reparto, reparto, hoy);
  if (deReparto) avisos.fecha_reparto = deReparto;
  const deAuto = avisoAutoLejosDelReparto(fecha, reparto);
  if (deAuto) avisos.fecha = deAuto;
  for (const [clave] of PARTES) {
    const leido = (base[clave] ?? "").trim();
    if (leido && edicion[clave] !== undefined && edicion[clave].trim() === "") {
      avisos[clave] = "Vacío: al guardar se usará el nombre leído del expediente; este campo no se puede dejar en blanco. Si no se leyó ninguno, el auto saldrá con el marcador de «falta».";
    }
  }
  return avisos;
}

const PARTES: readonly (readonly ["accionante" | "accionada", string])[] = [
  ["accionante", "Accionante"],
  ["accionada", "Accionada"],
];

/** Qué pasó con el accionante o la accionada que el usuario vació: el servidor repone el nombre leído del expediente o, si no se leyó ninguno, queda el marcador de falta. */
export function textoPartesRestauradas(enviado: Partial<DatosAuto> | undefined, guardado: DatosAuto | undefined): string | null {
  const textos = PARTES.flatMap(([clave, etiqueta]) => {
    if (!enviado || enviado[clave] !== null) return [];
    const leido = guardado?.[clave]?.trim();
    return [
      leido
        ? `«${etiqueta}» quedó con el nombre leído del expediente (${leido}): este campo no se puede dejar vacío. Si no es correcto, escriba el nombre correcto.`
        : `«${etiqueta}» quedó vacío: no se leyó ningún nombre en el expediente y el auto saldrá con el marcador ⟦FALTA: ${clave}⟧. Escriba el nombre para completarlo.`,
    ];
  });
  return textos.length ? textos.join(" ") : null;
}

/** El motivo por campo de un 422 de PUT /revision con `errores: [{campo: "auto.fecha", mensaje}]`; vacío si el detalle no los trae. */
export function erroresDeRevision(detalle: unknown): TextosAuto {
  const lista = typeof detalle === "object" && detalle !== null && "errores" in detalle && Array.isArray(detalle.errores) ? (detalle.errores as unknown[]) : [];
  const errores: TextosAuto = {};
  for (const e of lista) {
    if (typeof e !== "object" || e === null || !("campo" in e) || typeof e.campo !== "string" || !("mensaje" in e) || typeof e.mensaje !== "string") continue;
    const clave = e.campo.replace(/^auto\./, "");
    if ((CLAVES_AUTO as readonly string[]).includes(clave)) errores[clave as ClaveAuto] = e.mensaje;
  }
  return errores;
}

export function cuerpoRevision(roles: CambiosRoles, base: DatosAuto, edicion: EdicionAuto): RevisionCuerpo {
  const cuerpo: RevisionCuerpo = {};
  if (Object.keys(roles).length) cuerpo.roles = { ...roles };
  const auto = cambiosAuto(base, edicion);
  if (Object.keys(auto).length) cuerpo.auto = auto;
  return cuerpo;
}

export const hayCambios = (cuerpo: RevisionCuerpo): boolean => Boolean(cuerpo.roles || cuerpo.auto);

export const sinConfirmar = (documentos: readonly DocResumen[], roles: CambiosRoles): DocResumen[] =>
  documentos.filter((d) => d.revisar && !(d.doc_id in roles));

/**
 * Documentos de una pieza obligatoria de la que el modelo no podrá leer nada (ver `ingest.obligatorios_sin_texto`).
 * Sin cambios de rol sin guardar manda la lista del servidor; con ellos se calcula con los roles que quedarían.
 */
export function obligatoriosSinTexto(ingesta: ResumenIngesta, cambios: CambiosRoles = {}): DocResumen[] {
  if (!Object.keys(cambios).length && ingesta.obligatorios_sin_texto) {
    const ids = new Set(ingesta.obligatorios_sin_texto);
    return ingesta.documentos.filter((d) => ids.has(d.doc_id));
  }
  const cubiertos = ingesta.documentos.flatMap((d) => {
    const rol = cambios[d.doc_id];
    if (!rol && (d.ajeno || d.revisar)) return [];
    return OBLIGATORIOS.includes(rol ?? d.rol) ? [{ ...d, rol: rol ?? d.rol }] : [];
  });
  const legibles = new Set(cubiertos.filter((d) => !d.ruido && d.paginas_sin_texto < d.paginas).map((d) => d.rol));
  return cubiertos.filter((d) => !legibles.has(d.rol));
}

/**
 * Piezas obligatorias que están cubiertas solo por documentos a los que Jev les dio el rol (el código no halló rasgos de ninguna
 * pieza en ellos). Una pieza que el usuario fijó o confirmó a mano ya no cuenta como sugerida.
 */
export function piezasSoloDeJev(ingesta: ResumenIngesta, cambios: CambiosRoles = {}): Partial<Record<RolDoc, DocResumen[]>> {
  const cubren = new Map<RolDoc, DocResumen[]>();
  for (const d of ingesta.documentos) {
    const tocado = d.doc_id in cambios;
    const rol = cambios[d.doc_id] ?? d.rol;
    if (!OBLIGATORIOS.includes(rol) || d.ruido || ((d.ajeno || d.revisar) && !tocado)) continue;
    cubren.set(rol, [...(cubren.get(rol) ?? []), { ...d, rol_origen: tocado ? "usuario" : d.rol_origen }]);
  }
  const resultado: Partial<Record<RolDoc, DocResumen[]>> = {};
  for (const [rol, docs] of cubren) {
    if (docs.every((d) => d.rol_origen === "jev")) resultado[rol] = docs;
  }
  return resultado;
}

/** Documentos recibidos que no se pueden leer y que no se les ha dado rol: los que podrían ser la pieza que falta. */
export function documentosSinLectura(ingesta: ResumenIngesta, cambios: CambiosRoles = {}): DocResumen[] {
  const ids = new Set(ingesta.sin_lectura ?? []);
  return ingesta.documentos.filter((d) => ids.has(d.doc_id) && (cambios[d.doc_id] ?? d.rol) === "otro");
}
