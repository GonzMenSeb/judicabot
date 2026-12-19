import { esHuellaBorrador } from "../versionBorrador";
import { sanear } from "./formulario";
import type { Formulario, PayloadDecision } from "./tipos";

const clave = (caso: string) => `judicabot:decision:${caso}`;

export interface BorradorGuardado {
  formulario: Formulario;
  anterior: boolean;
}

export function leerBorrador(caso: string, payload: PayloadDecision): BorradorGuardado | null {
  try {
    const crudo = sessionStorage.getItem(clave(caso));
    if (!crudo) return null;
    const datos = JSON.parse(crudo);
    const cambio = !esHuellaBorrador(datos.previo) || datos.previo !== payload.previo_sha256 || datos.punto !== payload.punto_decision;
    const anterior = cambio || datos.anterior === true;
    const formulario = sanear(datos.formulario ?? datos, payload, cambio);
    return formulario ? { formulario, anterior } : null;
  } catch {
    return null;
  }
}

export function guardarBorrador(caso: string, payload: PayloadDecision, formulario: Formulario, anterior: boolean): void {
  try {
    sessionStorage.setItem(clave(caso), JSON.stringify({ previo: payload.previo_sha256, punto: payload.punto_decision, formulario, anterior }));
  } catch {
    return;
  }
}

export function borrarBorrador(caso: string): void {
  try {
    sessionStorage.removeItem(clave(caso));
  } catch {
    return;
  }
}
