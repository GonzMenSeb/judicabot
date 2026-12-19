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
export const MENSAJE_NO_DISPONIBLE = "El servidor no está disponible en este momento (puede estar actualizándose). Espere unos segundos e intente de nuevo.";
export const mensajeServidor = (estado: number) =>
  `El servidor tuvo un problema (código ${estado}). Intente de nuevo en un momento; si persiste, avise a quien administra la herramienta.`;

const MENSAJES_RECHAZO: Record<number, string> = {
  400: "El servidor no aceptó lo enviado. Revise los datos e intente de nuevo.",
  403: "El servidor negó el acceso a esta acción. Si debería tenerlo, avise a quien administra la herramienta.",
  404: "El servidor no encontró lo que se pidió. Recargue la página e intente de nuevo.",
  408: "El servidor tardó demasiado en recibir la solicitud. Intente de nuevo.",
  409: "Puede haber otra operación en curso para este caso, o el caso cambió de estado. Recargue la página e intente de nuevo.",
  413: "Lo que se intentó enviar es demasiado grande para el servidor.",
  422: "El servidor no aceptó lo enviado. Revise los datos e intente de nuevo.",
  429: "El servidor está recibiendo demasiadas solicitudes. Espere unos segundos e intente de nuevo.",
};

/** Qué decir cuando el servidor no trae un texto propio: nunca «Error 502», ni texto en inglés del proxy o de FastAPI. */
export function mensajeSinTexto(estado: number): string {
  if (estado < 400) return MENSAJE_RESPUESTA;
  if (estado === 502 || estado === 503 || estado === 504) return MENSAJE_NO_DISPONIBLE;
  if (estado >= 500) return mensajeServidor(estado);
  return MENSAJES_RECHAZO[estado] ?? `El servidor rechazó la solicitud (código ${estado}). Intente de nuevo; si persiste, avise a quien administra la herramienta.`;
}

export const esSesionVencida = (error: unknown): boolean => error instanceof ErrorApi && error.estado === 401;

export const esCasoNoEncontrado = (error: unknown): boolean =>
  error instanceof ErrorApi && error.estado === 404 && typeof error.detalle === "string" && /^Caso no encontrado/i.test(error.detalle);

/** Los trabajos viven en la memoria del servidor: un 404 «Job no encontrado» es que ya no lo tiene (se reinició), no un corte de red. */
export const esTrabajoNoEncontrado = (error: unknown): boolean =>
  error instanceof ErrorApi && error.estado === 404 && typeof error.detalle === "string" && /^Job no encontrado/i.test(error.detalle);

const TEXTO_DE_SERVIDOR_EN_INGLES = /^(?:not found|method not allowed|internal server error|bad gateway|service unavailable|gateway time-?out)\.?$/i;

/** El texto que el servidor escribió para el usuario en `detail` (un texto o `{mensaje}`), o null si no hay o es el texto en inglés de un proxy o de Starlette. */
export function textoDelServidor(detalle: unknown): string | null {
  if (typeof detalle === "string") return detalle.trim() === "" || TEXTO_DE_SERVIDOR_EN_INGLES.test(detalle.trim()) ? null : detalle;
  if (typeof detalle === "object" && detalle !== null && "mensaje" in detalle && typeof detalle.mensaje === "string" && detalle.mensaje.trim() !== "") return detalle.mensaje;
  return null;
}

const mensajeDe = (detalle: unknown, estado: number): string => textoDelServidor(detalle) ?? mensajeSinTexto(estado);

/** El texto de un error para mostrarlo: el de `ErrorApi` ya es definitivo; otro error es un fallo del código y su texto técnico no se muestra. */
export const mensajeDeError = (error: unknown, porDefecto: string): string => (error instanceof ErrorApi && error.message ? error.message : porDefecto);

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
