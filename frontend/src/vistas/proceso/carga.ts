import { api, esAbortado, esTrabajoNoEncontrado } from "../../api";
import { casoActual, jobActual } from "../../estado";
import type { Carga, EstadoCaso, InfoJob } from "./tipos";

export async function cargar(caso: string, signal: AbortSignal): Promise<Carga> {
  const estado = await api.get<EstadoCaso>(`/api/casos/${encodeURIComponent(caso)}/estado`, { signal });
  if (!estado.job_activo && (estado.tope_intentos || estado.correccion_descartada)) return { estado, jobId: null, jobPerdido: false };
  const candidato = estado.job_activo ?? jobActual.peek();
  if (!candidato) return { estado, jobId: null, jobPerdido: false };

  let job: InfoJob | null = null;
  let jobPerdido = false;
  try {
    job = await api.get<InfoJob>(`/api/jobs/${encodeURIComponent(candidato)}`, { signal });
  } catch (error) {
    if (esAbortado(error)) throw error;
    jobPerdido = esTrabajoNoEncontrado(error);
  }
  if (job && job.caso !== caso) job = null;

  if (estado.job_activo) return { estado, jobId: estado.job_activo, jobPerdido: false };
  if (job) return { estado, jobId: job.id, jobPerdido: false };
  if (jobPerdido) {
    if (jobActual.peek() === candidato) jobActual.value = null;
    return { estado, jobId: null, jobPerdido: true };
  }
  if (casoActual.peek() === caso) return { estado, jobId: candidato, jobPerdido: false };
  return { estado, jobId: null, jobPerdido: false };
}
