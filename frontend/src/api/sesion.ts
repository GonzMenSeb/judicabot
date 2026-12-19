import { signal } from "@preact/signals";

export const MENSAJE_SESION_VENCIDA = "Su sesión venció. Entre de nuevo para continuar.";

/** Verdadera desde que el servidor responde 401 a una llamada de la interfaz hasta que una llamada vuelve a pasar. */
export const sesionVencida = signal(false);
