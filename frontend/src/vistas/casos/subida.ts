import { api, ErrorApi, errorSesionVencida, esAbortado, MENSAJE_RED, sesionVencida } from "../../api";
import type { CasoRepetido, CrearCasoRespuesta, RepetidosRespuesta, SubidaPrevia } from "../../api/contrato";
import type { ArchivoSeleccionado } from "./carpeta";

export { MENSAJE_RED };

export const MENSAJE_SUBIDA_SIN_RESPUESTA =
  "No se pudo enviar la carpeta al servidor. Revise su conexión; si la conexión está bien, vuelva a elegir la carpeta (puede que algún archivo haya cambiado de lugar).";

/** El archivo que ya no se puede leer: lo movieron, lo modificaron o lo tiene abierto otro programa. */
export function mensajeArchivoIlegible(ruta: string): string {
  return `No se pudo leer «${ruta}». Puede que se haya movido, modificado o que otro programa lo esté usando; si está en OneDrive o Drive, debe estar descargado en este equipo. Cierre el archivo y vuelva a elegir la carpeta.`;
}

export const MENSAJE_CARPETA_ILEGIBLE =
  "No se pudo leer la carpeta que soltó: algún archivo no se puede abrir (está en uso, solo en línea o sin permiso). Ciérrelo, o elija la carpeta con «Elegir carpeta».";

const LOTE_COMPROBACION = 64;

/** Lee un byte de cada archivo y devuelve la ruta del primero que no se puede leer (null si todos se leen). */
export async function primerArchivoIlegible(archivos: ArchivoSeleccionado[]): Promise<string | null> {
  for (let i = 0; i < archivos.length; i += LOTE_COMPROBACION) {
    const lote = archivos.slice(i, i + LOTE_COMPROBACION);
    const fallos = await Promise.all(
      lote.map((a) =>
        a.archivo
          .slice(0, 1)
          .arrayBuffer()
          .then(() => null, () => a.ruta),
      ),
    );
    const fallo = fallos.find((ruta) => ruta !== null);
    if (fallo) return fallo;
  }
  return null;
}

/** Los casos que ya tienen estos mismos archivos o este nombre. El aviso nunca impide subir: ante cualquier fallo, sin avisos. */
export async function buscarRepetidos(archivos: ArchivoSeleccionado[], nombre: string, signal?: AbortSignal): Promise<CasoRepetido[]> {
  const cuerpo: SubidaPrevia = {
    nombre: nombre.trim() || null,
    archivos: archivos.map(({ archivo, ruta }) => ({ ruta, tam: archivo.size })),
  };
  const plazo = AbortSignal.timeout(5000);
  try {
    return (await api.post<RepetidosRespuesta>("/api/casos/repetidos", cuerpo, { signal: signal ? AbortSignal.any([signal, plazo]) : plazo })).repetidos;
  } catch (e) {
    if (signal?.aborted || esAbortado(e)) throw e;
    return [];
  }
}

const CONSEJOS_FORMATO: [RegExp, string][] = [
  [/\.(zip|rar|7z|tar|gz)$/i, "Los archivos comprimidos no se abren: descomprímalos y suelte la carpeta 01PrimeraInstancia."],
  [/\.(jpe?g|png|gif|bmp|tiff?|heic|webp)$/i, "Las imágenes no se leen: conviértalas a PDF."],
  [/\.(doc|rtf|odt)$/i, "Los .doc, .rtf y .odt no se leen: guárdelos como .docx o PDF."],
  [/\.(xlsx?|csv|pptx?)$/i, "Las hojas de cálculo y presentaciones no se leen: expórtelas a PDF."],
];

/** Qué hacer con los archivos que el sistema no lee, según lo que sean (zip, imágenes, Word antiguo, Excel). */
export function consejoOmitidos(rutas: string[]): string {
  const consejos = CONSEJOS_FORMATO.filter(([patron]) => rutas.some((r) => patron.test(r))).map(([, texto]) => texto);
  return ["Solo se leen PDF, .docx y .txt.", ...consejos].join(" ");
}

export function resumenOmitidos(rutas: string[], max = 3): string {
  const nombres = rutas.slice(0, max).map((r) => `«${r.split("/").pop() ?? r}»`);
  const mas = rutas.length - nombres.length;
  return mas > 0 ? `${nombres.join(", ")} y ${mas} más` : nombres.join(", ");
}


export function cuerpoCaso(archivos: ArchivoSeleccionado[], nombre: string): FormData {
  const datos = new FormData();
  const limpio = nombre.trim();
  if (limpio) datos.append("nombre", limpio);
  for (const { archivo, ruta } of archivos) datos.append("files", archivo, ruta);
  return datos;
}

function textosDe(detalle: unknown): string[] {
  if (typeof detalle === "string") return [detalle];
  if (Array.isArray(detalle)) return detalle.flatMap(textosDe);
  if (typeof detalle === "object" && detalle !== null) {
    const registro = detalle as Record<string, unknown>;
    if (Array.isArray(registro.errores)) return registro.errores.flatMap(textosDe);
    if (typeof registro.mensaje === "string") return [registro.mensaje];
    if (typeof registro.msg === "string") return [registro.msg];
  }
  return [];
}

export function mensajeError(error: unknown, porDefecto: string): string {
  if (error instanceof ErrorApi) {
    if (error.estado === 0) return MENSAJE_RED;
    const textos = textosDe(error.detalle);
    if (textos.length > 0) return textos.join(" ");
    if (error.estado === 409) return "Ya hay una operación en curso para este caso.";
    if (error.estado === 422) return "El servidor no aceptó los datos enviados.";
    if (error.estado >= 500) return "El servidor tuvo un problema. Intente de nuevo en unos instantes.";
    return error.message || porDefecto;
  }
  if (error instanceof TypeError) return MENSAJE_RED;
  return porDefecto;
}

function respuestaJson(texto: string): { detail?: unknown } & Partial<CrearCasoRespuesta> {
  try {
    const valor: unknown = JSON.parse(texto);
    return typeof valor === "object" && valor !== null ? valor : {};
  } catch {
    return {};
  }
}

function simularProgreso(alProgreso: (fraccion: number) => void, signal?: AbortSignal): Promise<void> {
  return new Promise((ok, mal) => {
    let paso = 0;
    const reloj = setInterval(() => {
      paso += 1;
      alProgreso(Math.min(paso / 6, 1));
      if (paso >= 6) {
        clearInterval(reloj);
        ok();
      }
    }, 250);
    signal?.addEventListener("abort", () => {
      clearInterval(reloj);
      mal(new DOMException("Subida cancelada", "AbortError"));
    });
  });
}

export async function subirCaso(
  datos: FormData,
  alProgreso: (fraccion: number) => void,
  signal?: AbortSignal,
): Promise<CrearCasoRespuesta> {
  if (import.meta.env.VITE_MOCK) {
    await simularProgreso(alProgreso, signal);
    return api.post<CrearCasoRespuesta>("/api/casos", datos);
  }
  return new Promise<CrearCasoRespuesta>((ok, mal) => {
    if (signal?.aborted) {
      mal(new DOMException("Subida cancelada", "AbortError"));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/casos");
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.addEventListener("progress", (ev) => {
      if (ev.lengthComputable && ev.total > 0) alProgreso(ev.loaded / ev.total);
    });
    xhr.upload.addEventListener("load", () => alProgreso(1));
    xhr.addEventListener("load", () => {
      const cuerpo = respuestaJson(xhr.responseText);
      if (xhr.status >= 200 && xhr.status < 300 && typeof cuerpo.id === "string") {
        sesionVencida.value = false;
        alProgreso(1);
        ok({ id: cuerpo.id, n_insumos: cuerpo.n_insumos ?? 0 });
        return;
      }
      if (xhr.status === 401) {
        mal(errorSesionVencida());
        return;
      }
      const detalle = cuerpo.detail ?? null;
      const textos = textosDe(detalle);
      mal(new ErrorApi(xhr.status, detalle, textos.join(" ") || `Error ${xhr.status}`));
    });
    xhr.addEventListener("error", () => mal(new ErrorApi(0, null, MENSAJE_RED)));
    xhr.addEventListener("abort", () => mal(new DOMException("Subida cancelada", "AbortError")));
    signal?.addEventListener("abort", () => xhr.abort());
    xhr.send(datos);
  });
}
