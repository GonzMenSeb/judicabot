import type { CasoRef } from "../api/contrato";

interface Fechado {
  nombre: string;
  creado?: string | null;
  actualizado?: string | null;
}

const MESES = ["ene.", "feb.", "mar.", "abr.", "may.", "jun.", "jul.", "ago.", "sep.", "oct.", "nov.", "dic."];

const enBogota = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/Bogota",
  year: "numeric",
  month: "numeric",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

const mismoNombre = (nombre: string) => nombre.trim().replace(/\s+/g, " ").toLocaleLowerCase("es");

/** «19 dic. 2026, 9:05 a. m.» en hora de Colombia, con segundos si se piden; "" si no es una fecha. */
function diaYHora(iso: string | null | undefined, segundos: boolean): string {
  const fecha = iso ? new Date(iso) : null;
  if (!fecha || Number.isNaN(fecha.getTime())) return "";
  const partes = Object.fromEntries(enBogota.formatToParts(fecha).map((p) => [p.type, p.value]));
  const de = (tipo: string): string => partes[tipo] ?? "";
  const hora = Number(de("hour"));
  const reloj = `${hora % 12 || 12}:${de("minute")}${segundos ? `:${de("second")}` : ""} ${hora < 12 ? "a. m." : "p. m."}`;
  return `${Number(de("day"))} ${MESES[Number(de("month")) - 1]} ${de("year")}, ${reloj}`;
}

function cuando(caso: Fechado, segundos: boolean): string {
  const fecha = diaYHora(caso.creado || caso.actualizado, segundos);
  return fecha && `${caso.creado ? "creado el" : "última actividad:"} ${fecha}`;
}

/**
 * Cómo nombrar los casos que comparten radicado con `propio`. Un nombre solo basta; si dos casos se llaman igual (subir
 * dos veces la misma carpeta deja «01PrimeraInstancia» dos veces) cada uno lleva cuándo se creó, o su última actividad si no
 * se sabe, con segundos si ni el minuto los distingue. `propio` es "" cuando ningún nombre se repite.
 */
export function rotularRepetidos(propio: Fechado, otros: readonly (CasoRef & Fechado)[]): { otros: string[]; propio: string } {
  const todos = [propio, ...otros];
  const iguales = (c: Fechado) => todos.filter((o) => mismoNombre(o.nombre) === mismoNombre(c.nombre));
  const segundos = todos.some((c) => iguales(c).some((o) => o !== c && cuando(o, false) === cuando(c, false)));
  const rotular = (c: Fechado) => {
    const fecha = iguales(c).length > 1 ? cuando(c, segundos) : "";
    return `«${c.nombre}»${fecha ? ` (${fecha})` : ""}`;
  };
  return { otros: otros.map(rotular), propio: iguales(propio).length > 1 ? rotular(propio) : "" };
}
