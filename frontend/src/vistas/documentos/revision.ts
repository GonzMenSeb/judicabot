import { avisoAutoLejosDelReparto, avisoPosteriorAHoy, errorAutoAnteriorAlReparto, errorDeFecha, ETIQUETA } from "../../estado/fechas";
import { CLAVES_AUTO, OBLIGATORIOS } from "./tipos";
import type { ClaveAuto, DatosAuto, DocResumen, ResumenIngesta, RevisionCuerpo, RolDoc } from "./tipos";

export type CambiosRoles = Record<string, RolDoc>;
export type EdicionAuto = Partial<Record<ClaveAuto, string>>;

export function cambiosAuto(base: DatosAuto, edicion: EdicionAuto): Partial<DatosAuto> {
  const cambios: Partial<DatosAuto> = {};
  for (const clave of CLAVES_AUTO) {
    const valor = edicion[clave];
    if (valor === undefined) continue;
    const limpio = valor.trim();
    if (limpio !== (base[clave] ?? "")) cambios[clave] = limpio || null;
  }
  return cambios;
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
  return errores;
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
