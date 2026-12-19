import type { Termino, TerminoRespuesta, UnidadTermino } from "../../api/contrato";
import { textoDiasRestantes } from "../../estado";
import { diaLocal, errorDeFecha, ETIQUETA, fechaValida } from "../../estado/fechas";

export const DIAS_POR_DEFECTO = 20;
export const DIAS_MAXIMO = 365;

/** Lo que el usuario ha cambiado del término; los campos sin tocar no están. dias es el texto del campo. */
export interface EdicionTermino {
  inicio?: string;
  dias?: string;
  unidad?: UnidadTermino;
}

export interface ValoresTermino {
  inicio: string;
  dias: string;
  unidad: UnidadTermino;
}

const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const SEMANA = ["domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado"];

/** Los valores que muestra el formulario: lo editado, o si no el término vigente, o si no los de un término nuevo. */
export function valoresTermino(base: Termino | null, edicion: EdicionTermino): ValoresTermino {
  return {
    inicio: edicion.inicio ?? base?.inicio ?? "",
    dias: edicion.dias ?? String(base?.dias ?? DIAS_POR_DEFECTO),
    unidad: edicion.unidad ?? base?.unidad ?? "habiles",
  };
}

/** Un entero de 1 a 365 escrito con dígitos, o null. */
export function diasDe(texto: string): number | null {
  const limpio = texto.trim();
  if (!/^\d{1,3}$/.test(limpio)) return null;
  const n = Number(limpio);
  return n >= 1 && n <= DIAS_MAXIMO ? n : null;
}

export function terminoEditado(base: Termino | null, edicion: EdicionTermino): boolean {
  const actual = valoresTermino(base, edicion);
  const original = valoresTermino(base, {});
  return actual.inicio !== original.inicio || actual.unidad !== original.unidad || actual.dias.trim() !== original.dias;
}

const MSG_DIAS = `El plazo debe ser un número entero de 1 a ${DIAS_MAXIMO} días.`;

/** El motivo de cada campo del término que no se puede guardar. «Recibido el» usa la política de fechas del servidor. */
export function erroresDeTermino(valores: ValoresTermino): { inicio?: string; dias?: string } {
  const errores: { inicio?: string; dias?: string } = {};
  const inicio = valores.inicio ? errorDeFecha(valores.inicio, ETIQUETA.recibido) : "Indique el día en que se recibió el expediente.";
  if (inicio) errores.inicio = inicio;
  if (diasDe(valores.dias) === null) errores.dias = MSG_DIAS;
  return errores;
}

export function errorTermino(valores: ValoresTermino): string | null {
  const errores = erroresDeTermino(valores);
  return errores.inicio ?? errores.dias ?? null;
}

/** El término que se guarda, o null si no se editó o lo editado no es válido (ver errorTermino). */
export function cuerpoTermino(base: Termino | null, edicion: EdicionTermino): Termino | null {
  if (!terminoEditado(base, edicion)) return null;
  const valores = valoresTermino(base, edicion);
  const dias = diasDe(valores.dias);
  return fechaValida(valores.inicio) && dias !== null ? { inicio: valores.inicio, dias, unidad: valores.unidad } : null;
}

/** Una fecha AAAA-MM-DD que cumple la política de fechas (lo que el servidor acepta como inicio del término), o null. */
export function fechaDeInicio(texto: string | undefined): string | null {
  return texto !== undefined && fechaValida(texto) ? texto : null;
}

/** El motivo de un 422 de PUT /termino: lo que el servidor dice de «Recibido el» (detail de FastAPI: [{loc, msg}]); si no, un texto general. */
export function motivoDelServidor(detalle: unknown): string {
  const lista = Array.isArray(detalle) ? (detalle as { loc?: unknown; msg?: unknown }[]) : [];
  const inicio = lista.find((e) => Array.isArray(e?.loc) && e.loc.at(-1) === "inicio" && typeof e.msg === "string")?.msg as string | undefined;
  return inicio ?? `El término no es válido: indique el día de recibido y un plazo de 1 a ${DIAS_MAXIMO} días.`;
}

/**
 * El término tal como lo verá el usuario si guarda: mientras es el propuesto (o no hay), "Recibido el" sigue a la
 * fecha de reparto que se está editando. El vencimiento calculado ya no vale hasta guardar.
 */
export function conRepartoEditado(respuesta: TerminoRespuesta, reparto: string | undefined): TerminoRespuesta {
  const inicio = fechaDeInicio(reparto);
  if (!inicio || !(respuesta.por_defecto || respuesta.termino === null) || respuesta.termino?.inicio === inicio) return respuesta;
  const propio = respuesta.termino;
  return {
    ...respuesta,
    termino: { inicio, dias: propio?.dias ?? DIAS_POR_DEFECTO, unidad: propio?.unidad ?? "habiles" },
    por_defecto: true,
    fecha_reparto: inicio,
    vence: null,
    dias_restantes: null,
  };
}

/** "miércoles 18 de noviembre de 2026", con la fecha como día de calendario local para que no la corra la zona horaria. */
export function fechaLarga(iso: string): string | null {
  const dia = diaLocal(iso);
  return dia ? `${SEMANA[dia.getDay()]} ${dia.getDate()} de ${MESES[dia.getMonth()]} de ${dia.getFullYear()}` : null;
}

/**
 * "faltan 2 días hábiles", "vence hoy" o "venció hace 1 día calendario" (el texto del chip de la lista, en minúscula
 * porque va tras "Vence el …"); null si el servidor no calculó el plazo.
 */
export function textoRestantes(respuesta: TerminoRespuesta): string | null {
  const { termino, dias_restantes: n } = respuesta;
  if (!termino || n === null) return null;
  const texto = textoDiasRestantes(n, termino.unidad);
  return texto.charAt(0).toLowerCase() + texto.slice(1);
}
