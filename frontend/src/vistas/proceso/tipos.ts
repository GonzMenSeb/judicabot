import type { Effort, EstadoCasoApi, ProveedorCaso } from "../../api/contrato";
import type { ReglasSinCumplir } from "../reglas";

/** El esfuerzo que se ofrece cuando un paso se cortó por el tope de salida con el esfuerzo que rige ahora. */
export interface SugerenciaEsfuerzo {
  nodo: string;
  modelo: string;
  actual: Effort;
  sugerido: Effort;
}

export interface EstadoCaso {
  estado: EstadoCasoApi;
  error: string | null;
  job_activo: string | null;
  resumen?: { decision?: { accion?: string } | null; reglas_sin_cumplir?: ReglasSinCumplir } | null;
  tope_intentos?: boolean;
  correccion_descartable?: string;
  correccion_descartada?: boolean;
  sugerencia_esfuerzo?: SugerenciaEsfuerzo | null;
  proveedor_llm?: ProveedorCaso | null;
}

export interface InfoJob {
  id: string;
  caso: string;
  cmd: string;
  estado: "corriendo" | "terminado" | "error";
  error: string | null;
}

export interface Carga {
  estado: EstadoCaso;
  jobId: string | null;
  /** El servidor ya no tiene el trabajo que la pestaña recordaba (se reinició): no hay nada que seguir, solo el estado guardado. */
  jobPerdido: boolean;
}
