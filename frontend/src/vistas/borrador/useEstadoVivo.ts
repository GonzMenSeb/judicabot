import { useEffect, useRef } from "preact/hooks";
import { api, esAbortado } from "../../api";
import type { EstadoCaso } from "./tipos";

/** Cada cuánto se vuelve a pedir el estado mientras hay una redacción en curso. */
export const MS_SONDEO_REDACCION = 3_000;

export const sigueCorriendo = (estado: EstadoCaso): boolean => Boolean(estado.job_activo) || estado.estado === "corriendo";

/** Lo que identifica en qué punto está el caso: si cambia, lo que la pantalla muestra ya no es lo vigente. */
export function firmaEstado(estado: EstadoCaso | null): string {
  if (!estado) return "";
  const payload = estado.payload ?? null;
  return [estado.estado, estado.job_activo ?? "", payload?.previo_sha256 ?? "", payload?.punto_decision ?? ""].join("|");
}

export type MotivoCambio = "termino" | "cambio";

interface Vigente {
  corriendo: boolean;
  firma: string;
  quieto: boolean;
  alCambiar: (actual: EstadoCaso, motivo: MotivoCambio) => void;
}

/**
 * Mantiene al día lo que el Borrador muestra del caso. Mientras una redacción corre (esta pestaña, otra o la línea de comandos)
 * pide el estado cada pocos segundos y, al terminar, avisa para que la pantalla vuelva a leer el borrador. En reposo no sondea:
 * al volver a la pestaña (visible o con foco) lo pide una vez y avisa si el caso cambió. Con `quieto` (hay texto sin guardar)
 * no avisa de un cambio en reposo para no pisar lo que se escribe; una redacción en curso no deja escribir.
 */
export function useEstadoVivo(
  caso: string | undefined,
  estado: EstadoCaso | null,
  alCambiar: (actual: EstadoCaso, motivo: MotivoCambio) => void,
  quieto: boolean,
): void {
  const corriendo = estado !== null && sigueCorriendo(estado);
  const vigente = useRef<Vigente>({ corriendo, firma: "", quieto, alCambiar });
  vigente.current = { corriendo, firma: firmaEstado(estado), quieto, alCambiar };
  const leido = estado !== null;

  useEffect(() => {
    if (!caso || !leido) return;
    const control = new AbortController();
    let temporizador: ReturnType<typeof setTimeout> | undefined;
    let enVuelo = false;

    const programar = () => {
      clearTimeout(temporizador);
      if (vigente.current.corriendo) temporizador = setTimeout(leer, MS_SONDEO_REDACCION);
    };
    const leer = () => {
      if (enVuelo || control.signal.aborted) return;
      enVuelo = true;
      api.get<EstadoCaso>(`/api/casos/${encodeURIComponent(caso)}/estado`, { signal: control.signal }).then(
        (actual) => {
          enVuelo = false;
          if (control.signal.aborted) return;
          const antes = vigente.current;
          if (firmaEstado(actual) !== antes.firma && !antes.quieto) {
            antes.alCambiar(actual, antes.corriendo && !sigueCorriendo(actual) ? "termino" : "cambio");
          }
          programar();
        },
        (e: unknown) => {
          enVuelo = false;
          if (!esAbortado(e) && !control.signal.aborted) programar();
        },
      );
    };
    const alVolver = () => {
      if (document.visibilityState !== "hidden") leer();
    };

    programar();
    document.addEventListener("visibilitychange", alVolver);
    window.addEventListener("focus", alVolver);
    return () => {
      control.abort();
      clearTimeout(temporizador);
      document.removeEventListener("visibilitychange", alVolver);
      window.removeEventListener("focus", alVolver);
    };
  }, [caso, leido, corriendo]);
}
