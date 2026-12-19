import { ErrorApi } from "../api";

export const esHuellaBorrador = (valor: unknown): valor is string => typeof valor === "string" && /^[a-f0-9]{64}$/.test(valor);

export function esBorradorCambiado(e: unknown): e is ErrorApi {
  return e instanceof ErrorApi && e.estado === 409 && typeof e.detalle === "object" && e.detalle !== null
    && "codigo" in e.detalle && e.detalle.codigo === "borrador_cambiado";
}
