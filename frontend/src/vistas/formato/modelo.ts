import type { CampoFormato, Despacho, FormatoCuerpo } from "../../api/contrato";

export type Plantilla = "A" | "B";

export interface Seccion {
  grupo: string;
  campos: CampoFormato[];
}

export interface EstadoFormato {
  valores: Despacho;
  plantilla: Plantilla;
}

export interface ErroresFormato {
  porCampo: Record<string, string>;
  porLinea: Record<string, Record<number, string>>;
  generales: string[];
}

export const SIN_ERRORES: ErroresFormato = { porCampo: {}, porLinea: {}, generales: [] };

export const cantidadErrores = (e: ErroresFormato): number =>
  Object.keys(e.porCampo).length + Object.values(e.porLinea).reduce((n, l) => n + Object.keys(l).length, 0);

const registro = (valores: Despacho) => valores as unknown as Record<string, unknown>;

export function texto(valores: Despacho, clave: string): string {
  const valor = registro(valores)[clave];
  if (Array.isArray(valor)) return valor.join("\n");
  return typeof valor === "string" ? valor : "";
}

export function lineas(valores: Despacho, clave: string): string[] {
  const valor = registro(valores)[clave];
  if (Array.isArray(valor)) return valor.map(String);
  return typeof valor === "string" && valor ? [valor] : [];
}

export function con(valores: Despacho, clave: string, valor: string | string[]): Despacho {
  return { ...valores, [clave]: valor };
}

export function agrupar(campos: readonly CampoFormato[]): Seccion[] {
  const secciones: Seccion[] = [];
  for (const campo of campos) {
    const existente = secciones.find((s) => s.grupo === campo.grupo);
    if (existente) existente.campos.push(campo);
    else secciones.push({ grupo: campo.grupo, campos: [campo] });
  }
  return secciones;
}

export const esSucio = (actual: EstadoFormato, guardado: EstadoFormato): boolean =>
  actual.plantilla !== guardado.plantilla || JSON.stringify(actual.valores) !== JSON.stringify(guardado.valores);

export interface Combinacion {
  estado: EstadoFormato;
  /** Los datos que cambiaron los dos lados con valores distintos; se conservó el de quien edita. */
  choques: string[];
}

/**
 * Pone lo que quien edita cambió sobre el formato vigente. `base` es lo que leyó al abrir, `mio` lo que tiene en pantalla y
 * `vigente` lo que hay guardado ahora: lo que no tocó se queda como lo guardó la otra persona y lo que tocó se conserva.
 */
export function combinarConElVigente(base: EstadoFormato, mio: EstadoFormato, vigente: EstadoFormato): Combinacion {
  const distinto = (a: unknown, b: unknown) => JSON.stringify(a) !== JSON.stringify(b);
  const valores = { ...registro(vigente.valores) };
  const choques: string[] = [];
  for (const [clave, valor] of Object.entries(registro(mio.valores))) {
    if (!distinto(valor, registro(base.valores)[clave])) continue;
    if (distinto(registro(vigente.valores)[clave], registro(base.valores)[clave]) && distinto(registro(vigente.valores)[clave], valor)) choques.push(clave);
    valores[clave] = valor;
  }
  // La plantilla solo tiene dos valores: si se cambió aquí, es la que se quiere; si no, queda la vigente.
  const plantilla = mio.plantilla !== base.plantilla ? mio.plantilla : vigente.plantilla;
  return { estado: { valores: valores as unknown as Despacho, plantilla }, choques };
}

export function cuerpoParaGuardar(actual: EstadoFormato, campos: readonly CampoFormato[]): FormatoCuerpo {
  let valores = actual.valores;
  for (const campo of campos) {
    if (campo.tipo === "lista") valores = con(valores, campo.clave, lineas(valores, campo.clave).filter((l) => l.trim() !== ""));
  }
  return { valores, plantilla_gen: actual.plantilla };
}

const mayuscula = (s: string) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

export const mensajeLinea = (indice: number, mensaje: string): string => `Línea ${indice + 1}: ${mensaje.charAt(0).toLowerCase()}${mensaje.slice(1)}`;

/** Los renglones que el servidor recibe son los no vacíos: lleva el número de renglón del servidor al de la caja. */
function posicionEnCaja(valores: Despacho | undefined, clave: string, indiceServidor: number): number {
  if (!valores) return indiceServidor;
  const posiciones = lineas(valores, clave).flatMap((l, i) => (l.trim() !== "" ? [i] : []));
  return posiciones[indiceServidor] ?? indiceServidor;
}

export function leerErrores(detalle: unknown, campos: readonly CampoFormato[], valores?: Despacho): ErroresFormato | null {
  if (typeof detalle !== "object" || detalle === null || !("errores" in detalle) || !Array.isArray(detalle.errores)) return null;
  const porClave = new Map(campos.map((c) => [c.clave, c]));
  const porCampo: Record<string, string> = {};
  const porLinea: Record<string, Record<number, string>> = {};
  const generales: string[] = [];
  for (const e of detalle.errores as unknown[]) {
    if (typeof e !== "object" || e === null) continue;
    const campo = "campo" in e && typeof e.campo === "string" ? e.campo : "";
    const mensaje = "mensaje" in e && typeof e.mensaje === "string" ? e.mensaje : "valor no válido.";
    const [clave = "", indice] = campo.split(".");
    const definicion = porClave.get(clave);
    if (!definicion) {
      generales.push(campo ? `${campo}: ${mayuscula(mensaje)}` : mayuscula(mensaje));
    } else if (definicion.tipo === "lista" && indice !== undefined && /^\d+$/.test(indice)) {
      const caja = posicionEnCaja(valores, clave, Number(indice));
      porLinea[clave] = { ...porLinea[clave], [caja]: mensajeLinea(caja, mensaje) };
    } else {
      const texto = mayuscula(mensaje);
      porCampo[clave] = porCampo[clave] ? `${porCampo[clave]} ${texto}` : texto;
    }
  }
  return { porCampo, porLinea, generales };
}

const sinEspacios = (valor: string) => valor.trim();
export const cantidadCaracteres = (valor: string): number => [...sinEspacios(valor)].length;

/** Lo mismo que el servidor rechazaría por largo, para avisar sin ir y volver. */
export function erroresDeLongitud(valores: Despacho, campos: readonly CampoFormato[]): ErroresFormato | null {
  const porCampo: Record<string, string> = {};
  const porLinea: Record<string, Record<number, string>> = {};
  for (const campo of campos) {
    if (campo.tipo === "lista") {
      const todas = lineas(valores, campo.clave);
      todas.forEach((l, i) => {
        const n = cantidadCaracteres(l);
        if (n > campo.max_caracteres) {
          porLinea[campo.clave] = { ...porLinea[campo.clave], [i]: mensajeLinea(i, `debe tener como máximo ${campo.max_caracteres} caracteres; tiene ${n}.`) };
        }
      });
      const llenas = todas.filter((l) => sinEspacios(l) !== "").length;
      if (campo.max_lineas != null && llenas > campo.max_lineas) porCampo[campo.clave] = `Debe tener como máximo ${campo.max_lineas} líneas; tiene ${llenas}.`;
    } else {
      const n = cantidadCaracteres(texto(valores, campo.clave));
      if (n > campo.max_caracteres) porCampo[campo.clave] = `Debe tener como máximo ${campo.max_caracteres} caracteres; tiene ${n}.`;
    }
  }
  const errores: ErroresFormato = { porCampo, porLinea, generales: [] };
  return cantidadErrores(errores) > 0 ? errores : null;
}

/** Deja los errores de lo que no cambió: un campo editado pierde los suyos y, en una lista, solo la línea editada. */
export function sinErroresEditados(errores: ErroresFormato, antes: Despacho, despues: Despacho): ErroresFormato {
  const registro = (v: Despacho) => v as unknown as Record<string, unknown>;
  const porCampo = { ...errores.porCampo };
  const porLinea = { ...errores.porLinea };
  let cambio = false;
  for (const clave of Object.keys(porCampo)) {
    if (JSON.stringify(registro(antes)[clave]) !== JSON.stringify(registro(despues)[clave])) {
      delete porCampo[clave];
      cambio = true;
    }
  }
  for (const clave of Object.keys(porLinea)) {
    const previas = lineas(antes, clave);
    const nuevas = lineas(despues, clave);
    if (JSON.stringify(previas) === JSON.stringify(nuevas)) continue;
    cambio = true;
    if (previas.length !== nuevas.length) {
      delete porLinea[clave];
      continue;
    }
    const quedan = Object.fromEntries(Object.entries(porLinea[clave] ?? {}).filter(([i]) => previas[Number(i)] === nuevas[Number(i)]));
    if (Object.keys(quedan).length > 0) porLinea[clave] = quedan;
    else delete porLinea[clave];
  }
  return cambio ? { ...errores, porCampo, porLinea } : errores;
}

let contador = 0;
export const nuevaClave = (): number => ++contador;

const CORTOS: Record<string, string> = {
  fallo: "Fallo",
  auto: "Auto",
  oficio: "Oficio",
  correos: "Correos",
  formato: "Formato de calidad",
};

export const nombreCorto = (id: string, documentos: readonly { id: string; nombre: string }[]): string =>
  CORTOS[id] ?? documentos.find((d) => d.id === id)?.nombre ?? id;
