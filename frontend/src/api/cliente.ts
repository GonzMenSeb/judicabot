import type { Metodo } from "./mock";
import { MENSAJE_SESION_VENCIDA, sesionVencida } from "./sesion";

export class ErrorApi extends Error {
  readonly estado: number;
  readonly detalle: unknown;

  constructor(estado: number, detalle: unknown, mensaje: string) {
    super(mensaje);
    this.name = "ErrorApi";
    this.estado = estado;
    this.detalle = detalle;
  }
}

export interface Opciones {
  signal?: AbortSignal;
  cuerpo?: unknown;
}

export const esAbortado = (error: unknown): boolean => error instanceof DOMException && error.name === "AbortError";

export const MENSAJE_RED = "No se pudo conectar con el servidor. Revise su conexión e intente de nuevo.";
export const MENSAJE_RESPUESTA = "El servidor respondió algo que la aplicación no entiende. Intente de nuevo; si persiste, avise a quien administra la herramienta.";
export const mensajeServidor = (estado: number) =>
  `El servidor tuvo un problema (código ${estado}). Intente de nuevo en un momento; si persiste, avise a quien administra la herramienta.`;

export const esSesionVencida = (error: unknown): boolean => error instanceof ErrorApi && error.estado === 401;

export const esCasoNoEncontrado = (error: unknown): boolean =>
  error instanceof ErrorApi && error.estado === 404 && typeof error.detalle === "string" && /^Caso no encontrado/i.test(error.detalle);

/** Los trabajos viven en la memoria del servidor: un 404 «Job no encontrado» es que ya no lo tiene (se reinició), no un corte de red. */
export const esTrabajoNoEncontrado = (error: unknown): boolean =>
  error instanceof ErrorApi && error.estado === 404 && typeof error.detalle === "string" && /^Job no encontrado/i.test(error.detalle);

function mensajeDe(detalle: unknown, estado: number): string {
  if (typeof detalle === "string" && detalle.trim() !== "") return detalle;
  if (typeof detalle === "object" && detalle !== null && "mensaje" in detalle && typeof detalle.mensaje === "string" && detalle.mensaje.trim() !== "") return detalle.mensaje;
  return estado >= 500 ? mensajeServidor(estado) : `Error ${estado}`;
}

async function errorDeRespuesta(respuesta: Response): Promise<ErrorApi> {
  if (respuesta.status === 401) return errorSesionVencida();
  const cuerpo: unknown = await respuesta.json().catch(() => null);
  const detalle = typeof cuerpo === "object" && cuerpo !== null && "detail" in cuerpo ? cuerpo.detail : null;
  return new ErrorApi(respuesta.status, detalle, mensajeDe(detalle, respuesta.status));
}

async function pedir(ruta: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(ruta, init);
  } catch (error) {
    if (!esAbortado(error) && error instanceof TypeError) throw new ErrorApi(0, null, MENSAJE_RED);
    throw error;
  }
}

export async function peticion<T>(metodo: Metodo, ruta: string, opciones: Opciones = {}): Promise<T> {
  if (import.meta.env.VITE_MOCK) {
    const { resolverMock } = await import("./mock");
    const simulada = resolverMock({ metodo, ruta, cuerpo: opciones.cuerpo });
    if (simulada) return (await simulada) as T;
  }

  const cabeceras: Record<string, string> = { Accept: "application/json" };
  const init: RequestInit = { method: metodo, headers: cabeceras };
  if (opciones.signal) init.signal = opciones.signal;
  if (opciones.cuerpo instanceof FormData) {
    init.body = opciones.cuerpo;
  } else if (opciones.cuerpo !== undefined) {
    cabeceras["Content-Type"] = "application/json";
    init.body = JSON.stringify(opciones.cuerpo);
  }

  const respuesta = await pedir(ruta, init);
  if (!respuesta.ok) throw await errorDeRespuesta(respuesta);
  if (respuesta.status === 204) {
    sesionVencida.value = false;
    return undefined as T;
  }
  try {
    const cuerpo: unknown = await respuesta.json();
    sesionVencida.value = false;
    return cuerpo as T;
  } catch (error) {
    if (esAbortado(error)) throw error;
    throw new ErrorApi(respuesta.status, null, MENSAJE_RESPUESTA);
  }
}

/** Baja un archivo con `fetch` para que un error del servidor llegue a la página en vez de cancelar la descarga sin avisar. */
export async function descargarArchivo(ruta: string, nombre: string): Promise<void> {
  const respuesta = await pedir(ruta, {});
  if (!respuesta.ok) throw await errorDeRespuesta(respuesta);
  const url = URL.createObjectURL(await respuesta.blob());
  const enlace = document.createElement("a");
  enlace.href = url;
  enlace.download = nombre;
  document.body.append(enlace);
  enlace.click();
  enlace.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** El servidor ya no reconoce la sesión: avisa a toda la interfaz y deja un mensaje que dice qué hacer, no «No autenticado». */
export function errorSesionVencida(): ErrorApi {
  sesionVencida.value = true;
  return new ErrorApi(401, MENSAJE_SESION_VENCIDA, MENSAJE_SESION_VENCIDA);
}

export type EstadoSesion = "vigente" | "vencida" | "desconocida";

/** Pregunta al servidor con una llamada barata si la sesión sigue valiendo; una respuesta 401 marca la sesión como vencida. */
export async function comprobarSesion(): Promise<EstadoSesion> {
  try {
    await peticion("GET", "/api/estado-servidor");
  } catch (error) {
    return esSesionVencida(error) ? "vencida" : "desconocida";
  }
  return "vigente";
}

export const api = {
  get: <T>(ruta: string, opciones?: Opciones) => peticion<T>("GET", ruta, opciones),
  post: <T>(ruta: string, cuerpo?: unknown, opciones?: Opciones) => peticion<T>("POST", ruta, { ...opciones, cuerpo }),
  put: <T>(ruta: string, cuerpo?: unknown, opciones?: Opciones) => peticion<T>("PUT", ruta, { ...opciones, cuerpo }),
  delete: <T>(ruta: string, opciones?: Opciones) => peticion<T>("DELETE", ruta, opciones),
};

export function cancelable(): () => AbortSignal {
  let controlador: AbortController | null = null;
  return () => {
    controlador?.abort();
    controlador = new AbortController();
    return controlador.signal;
  };
}
