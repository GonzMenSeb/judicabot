/**
 * Política de las fechas que escribe una persona; es la del servidor (backend/tutela2/fechas.py) y los mensajes son
 * los mismos: los fija backend/tests/fixtures/fechas_mensajes.json, que leen las pruebas de las dos partes.
 *
 * Una fecha escrita vale si es un día real AAAA-MM-DD con año entre ANIO_MIN y ANIO_MAX: el campo de fecha del
 * navegador acepta «26» como el año 0026 y un dígito de más como 20266. Eso se rechaza siempre. Lo que depende de otras
 * fechas (el auto anterior al reparto) se rechaza donde ambas se editan juntas; una fecha posterior a hoy solo se avisa.
 *
 * Con el servidor coinciden la política, los errores y los avisos «posterior a hoy» (los fija el fixture). Es solo de la
 * pantalla, porque el servidor no lo comprueba, el aviso de un auto a más de DIAS_AUTO_TRAS_REPARTO días del reparto.
 */

export const ANIO_MIN = 2000;
export const ANIO_MAX = 2100;
export const FECHA_MIN = "2000-01-01";
export const FECHA_MAX = "2100-12-31";
export const DIAS_AUTO_TRAS_REPARTO = 30;

export const ETIQUETA = {
  auto: "la fecha del auto",
  reparto: "la fecha de reparto",
  recibido: "la fecha «Recibido el»",
  fallo: "la fecha del fallo",
  oficio: "la fecha del oficio",
  desde: "la fecha «Desde»",
  hasta: "la fecha «Hasta»",
} as const;

const FORMA = /^(\d+)-(\d{2})-(\d{2})$/;
const DIA_MS = 86_400_000;

const inicialMayuscula = (texto: string) => texto.charAt(0).toUpperCase() + texto.slice(1);

/** El día real AAAA-MM-DD como fecha local (a mediodía); null si no existe. Vale para cualquier año de cuatro cifras, también 0026. */
export function diaLocal(iso: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) return null;
  const [anio, mes, dia] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const fecha = new Date(2000, 0, 1, 12);
  fecha.setFullYear(anio, mes - 1, dia);
  return fecha.getFullYear() === anio && fecha.getMonth() === mes - 1 && fecha.getDate() === dia ? fecha : null;
}

const largo = new Intl.DateTimeFormat("es-CO", { day: "numeric", month: "long", year: "numeric" });

/** «8 de octubre de 2026»; "" si no es un día real. */
export function fechaLargaEs(iso: string): string {
  const dia = diaLocal(iso);
  return dia ? largo.format(dia) : "";
}

/** El día de hoy en Colombia (UTC−5) como AAAA-MM-DD, sea cual sea la zona horaria del navegador. */
export function hoyColombia(ahora: Date = new Date()): string {
  const partes = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Bogota", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(ahora);
  const de = (tipo: string) => partes.find((p) => p.type === tipo)?.value ?? "";
  return `${de("year")}-${de("month")}-${de("day")}`;
}

/** La fecha local de hoy en Colombia, para las funciones que cuentan días con Date (a mediodía, como diaLocal). */
export function hoyColombiaLocal(ahora: Date = new Date()): Date {
  return diaLocal(hoyColombia(ahora)) ?? ahora;
}

/** Días de a a b (negativo si b es anterior); 0 si alguna no es un día real. */
export function diasEntre(a: string, b: string): number {
  const [da, db] = [diaLocal(a), diaLocal(b)];
  return da && db ? Math.round((db.getTime() - da.getTime()) / DIA_MS) : 0;
}

const msgInvalida = (etiqueta: string) => `${inicialMayuscula(etiqueta)} no es válida.`;
const msgAnio = (etiqueta: string, anio: string) => `El año de ${etiqueta} debe estar entre ${ANIO_MIN} y ${ANIO_MAX} (indicó ${anio}).`;

/** El motivo por el que el texto no sirve como fecha escrita, o null si es un día real con año dentro del rango. */
export function errorDeFecha(valor: string, etiqueta: string): string | null {
  const m = FORMA.exec(valor);
  if (!m) return msgInvalida(etiqueta);
  const anio = m[1] ?? "";
  if (anio.length !== 4 || Number(anio) < ANIO_MIN || Number(anio) > ANIO_MAX) return msgAnio(etiqueta, anio);
  return diaLocal(valor) ? null : msgInvalida(etiqueta);
}

/** Si el texto cumple la política: para decidir si un valor se aplica o se descarta. */
export const fechaValida = (valor: string): boolean => errorDeFecha(valor, "") === null;

/** La fecha del auto no puede ser anterior a la de reparto; ambas se editan en el mismo formulario. Se comparan fechas ya válidas. */
export function errorAutoAnteriorAlReparto(auto: string, reparto: string): string | null {
  if (!auto || !reparto || !fechaValida(auto) || !fechaValida(reparto) || auto >= reparto) return null;
  return `La fecha del auto (${fechaLargaEs(auto)}) no puede ser anterior a la fecha de reparto (${fechaLargaEs(reparto)}).`;
}

/** El auto que asume el conocimiento sale pocos días después del reparto: más de 30 días suele ser un año mal escrito. */
export function avisoAutoLejosDelReparto(auto: string, reparto: string): string | null {
  if (!auto || !reparto || !fechaValida(auto) || !fechaValida(reparto) || diasEntre(reparto, auto) <= DIAS_AUTO_TRAS_REPARTO) return null;
  return `La fecha del auto (${fechaLargaEs(auto)}) es más de ${DIAS_AUTO_TRAS_REPARTO} días posterior a la fecha de reparto (${fechaLargaEs(reparto)}): revise que sea correcta.`;
}

/** Aviso (no error) de una fecha posterior a hoy; hoy es el día de Colombia (hoyColombia). */
export function avisoPosteriorAHoy(etiqueta: string, dia: string, hoy: string): string | null {
  if (!dia || !fechaValida(dia) || dia <= hoy) return null;
  return `${inicialMayuscula(etiqueta)} (${fechaLargaEs(dia)}) es posterior a hoy (${fechaLargaEs(hoy)}): revise que sea correcta.`;
}
