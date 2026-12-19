const MINUTO = 60;
const HORA = 3600;
const DIA = 86400;

const fechaLarga = new Intl.DateTimeFormat("es-CO", { day: "numeric", month: "short" });
const fechaConAnio = new Intl.DateTimeFormat("es-CO", { day: "numeric", month: "short", year: "numeric" });
const porcentajes = new Map<number, Intl.NumberFormat>();

export function fechaRelativa(iso: string, ahora: number = Date.now()): string {
  const fecha = new Date(iso);
  if (Number.isNaN(fecha.getTime())) return "";
  const segundos = Math.floor((ahora - fecha.getTime()) / 1000);
  if (segundos < 45) return "ahora mismo";
  if (segundos < HORA) return `hace ${Math.max(1, Math.round(segundos / MINUTO))} min`;
  if (segundos < DIA) return `hace ${Math.round(segundos / HORA)} h`;
  const dias = Math.floor(segundos / DIA);
  if (dias === 1) return "ayer";
  if (dias < 7) return `hace ${dias} días`;
  const formato = fecha.getFullYear() === new Date(ahora).getFullYear() ? fechaLarga : fechaConAnio;
  return formato.format(fecha);
}

const MESES_CORTOS = ["ene.", "feb.", "mar.", "abr.", "may.", "jun.", "jul.", "ago.", "sep.", "oct.", "nov.", "dic."];
const dos = (n: number) => String(n).padStart(2, "0");

/** Día local de la fecha como "AAAA-MM-DD" (no UTC: en Colombia las 8 p. m. siguen siendo el mismo día). */
export function diaIso(d: Date): string {
  return `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}`;
}

/** "19 oct." (o "19 oct. 2025" con `conAnio`) para un día "AAAA-MM-DD" (sin desfase de zona) o una marca de tiempo ISO (en hora local); "" si no es fecha. */
export function fechaCorta(iso: string, conAnio = false): string {
  const dia = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  const fecha = dia ? new Date(Number(dia[1]), Number(dia[2]) - 1, Number(dia[3])) : new Date(iso);
  if (!iso || Number.isNaN(fecha.getTime())) return "";
  const corta = `${fecha.getDate()} ${MESES_CORTOS[fecha.getMonth()]}`;
  return conAnio ? `${corta} ${dia ? dia[1] : fecha.getFullYear()}` : corta;
}

function pluralAutomatico(palabra: string): string {
  if (/ión$/.test(palabra)) return `${palabra.slice(0, -3)}iones`;
  if (/z$/.test(palabra)) return `${palabra.slice(0, -1)}ces`;
  if (/[aeiouáéíóú]$/.test(palabra)) return `${palabra}s`;
  return `${palabra}es`;
}

export function pluralizar(n: number, singular: string, plural: string = pluralAutomatico(singular)): string {
  return n === 1 ? singular : plural;
}

export function plural(n: number, singular: string, pluralForma?: string): string {
  return `${n} ${pluralizar(n, singular, pluralForma)}`;
}

/** "a", "a y b", "a, b y c"; con `max` y más elementos: "a, b, c, d y 2 más". */
export function enumerar(items: readonly string[], max?: number): string {
  const lista = max !== undefined && items.length > max ? [...items.slice(0, max), `${items.length - max} más`] : items;
  return lista.length < 2 ? lista.join("") : `${lista.slice(0, -1).join(", ")} y ${lista[lista.length - 1]}`;
}

/**
 * Los días que faltan para un término, en su unidad, con el mismo texto en la lista y en Documentos: "Faltan 3 días
 * hábiles", "Falta 1 día calendario", "Vence hoy" o "Venció hace 2 días hábiles". n es dias_restantes (0 = vence hoy).
 */
export function textoDiasRestantes(n: number, unidad: "habiles" | "calendario"): string {
  const [uno, varios] = unidad === "calendario" ? ["día calendario", "días calendario"] : ["día hábil", "días hábiles"];
  if (n === 0) return "Vence hoy";
  if (n < 0) return `Venció hace ${plural(-n, uno, varios)}`;
  return `${n === 1 ? "Falta" : "Faltan"} ${plural(n, uno, varios)}`;
}

export function porcentaje(fraccion: number | null | undefined, decimales = 0): string {
  if (fraccion === null || fraccion === undefined || !Number.isFinite(fraccion)) return "—";
  let formato = porcentajes.get(decimales);
  if (!formato) {
    formato = new Intl.NumberFormat("es", {
      style: "percent",
      minimumFractionDigits: decimales,
      maximumFractionDigits: decimales,
    });
    porcentajes.set(decimales, formato);
  }
  return formato.format(fraccion);
}

const mayuscula = (texto: string) => `${texto.charAt(0).toUpperCase()}${texto.slice(1)}`;

export function nombreModelo(id: string): string {
  const claude = /^claude-([a-z]+)-(\d+)-(\d+)$/.exec(id);
  if (claude) {
    const [, familia = "", mayor = "", menor = ""] = claude;
    return `${mayuscula(familia)} ${mayor}.${menor}`;
  }
  const gemini = /^gemini-(\d+(?:\.\d+)?)-([a-z]+)$/.exec(id);
  if (gemini) {
    const [, version = "", familia = ""] = gemini;
    return `Gemini ${version} ${mayuscula(familia)}`;
  }
  return id;
}
