import type { CasoResumen } from "../api/contrato";
import type { EtapaPaso } from "../ui";

interface EstadoAvance {
  estado: string;
  job_activo?: string | null;
  resumen?: { decision?: { accion?: string } | null } | null;
}

const LIMITE: Record<CasoResumen["etapa"], EtapaPaso> = {
  0: "documentos",
  1: "proceso",
  2: "decision",
  3: "decision",
  4: "fallo",
};

export function limiteCaso(resumen: CasoResumen | null, estado: EstadoAvance | null): EtapaPaso {
  if (!estado?.job_activo) {
    if (estado?.estado === "terminado") return "fallo";
    if (estado?.estado === "esperando_decision") return "decision";
  }
  if (resumen) return LIMITE[resumen.etapa];
  if (estado?.resumen?.decision?.accion === "decidir") return "decision";
  if (estado?.estado === "corriendo" || (estado?.estado === "error" && estado.resumen && Object.keys(estado.resumen).length > 0)) return "proceso";
  return "documentos";
}
