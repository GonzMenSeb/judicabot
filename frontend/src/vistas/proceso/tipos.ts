import type { EstadoCasoApi, ProveedorCaso } from "../../api/contrato";

export interface EstadoCaso {
  estado: EstadoCasoApi;
  error: string | null;
  job_activo: string | null;
  resumen?: { decision?: { accion?: string } | null } | null;
  tope_intentos?: boolean;
  correccion_descartable?: string;
  correccion_descartada?: boolean;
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
