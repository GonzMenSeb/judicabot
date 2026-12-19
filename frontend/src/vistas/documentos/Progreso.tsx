import { useEffect, useRef, useState } from "preact/hooks";
import { api, esAbortado, esTrabajoNoEncontrado } from "../../api";
import { Aviso, Boton } from "../../ui";
import { Seguimiento } from "../proceso/Seguimiento";
import type { JobEstado } from "./tipos";

const INTERVALO_MS = 1200;
const ESPERA_MAX_MS = 5000;
const FALLOS_PARA_AVISAR = 3;

function Espera() {
  const [segundos, setSegundos] = useState(0);

  useEffect(() => {
    const inicio = Date.now();
    const reloj = setInterval(() => setSegundos(Math.floor((Date.now() - inicio) / 1000)), 1000);
    return () => clearInterval(reloj);
  }, []);

  return (
    <section class="docs-progreso" role="status" aria-live="polite">
      <span class="giro" aria-hidden="true" />
      <div>
        <b>Leyendo el expediente…</b>
        <p class="sub">
          Se extrae el texto de cada PDF, se asigna su rol y se genera el auto que asume el conocimiento. Lleva {segundos} s.
        </p>
      </div>
    </section>
  );
}

interface PropsProgreso {
  jobId: string;
  /** El trabajo terminó (bien o con error): solo se avisa cuando el servidor lo confirma. */
  onFin: (job: JobEstado) => void;
  /** El servidor ya no tiene el trabajo (se reinició): no se sabe cómo terminó. */
  onPerdido: () => void;
}

export function Progreso({ jobId, onFin, onPerdido }: PropsProgreso) {
  const fin = useRef(onFin);
  fin.current = onFin;
  const perdido = useRef(onPerdido);
  perdido.current = onPerdido;
  const [sinRespuesta, setSinRespuesta] = useState(false);
  const comprobar = useRef<() => void>(() => undefined);

  useEffect(() => {
    const control = new AbortController();
    let temporizador: ReturnType<typeof setTimeout> | undefined;
    let consultando = false;
    let fallos = 0;
    setSinRespuesta(false);
    const consultar = async () => {
      if (consultando) return;
      consultando = true;
      clearTimeout(temporizador);
      try {
        const job = await api.get<JobEstado>(`/api/jobs/${encodeURIComponent(jobId)}`, { signal: control.signal });
        fallos = 0;
        setSinRespuesta(false);
        if (job.estado === "corriendo") temporizador = setTimeout(consultar, INTERVALO_MS);
        else fin.current(job);
      } catch (error) {
        if (esAbortado(error)) return;
        if (esTrabajoNoEncontrado(error)) {
          perdido.current();
          return;
        }
        fallos += 1;
        if (fallos >= FALLOS_PARA_AVISAR) setSinRespuesta(true);
        temporizador = setTimeout(consultar, Math.min(INTERVALO_MS * 2 ** (fallos - 1), ESPERA_MAX_MS));
      } finally {
        consultando = false;
      }
    };
    comprobar.current = () => void consultar();
    void consultar();
    return () => {
      control.abort();
      clearTimeout(temporizador);
    };
  }, [jobId]);

  return (
    <>
      {sinRespuesta && (
        <Aviso
          tipo="alerta"
          titulo="No se pudo comprobar si el expediente se leyó"
          acciones={<Boton onClick={() => comprobar.current()}>Comprobar de nuevo</Boton>}
        >
          No hay respuesta del servidor. La lectura pudo terminar o no; no se da por leída hasta que el servidor lo confirme. Se sigue intentando.
        </Aviso>
      )}
      {typeof EventSource === "undefined" ? <Espera /> : <Seguimiento incrustado jobId={jobId} />}
    </>
  );
}
