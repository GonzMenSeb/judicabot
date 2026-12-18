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
