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

/** Vuelve a leer lo que la pantalla muestra; dice si quedó al día (si no, el hook lo vuelve a intentar). */
export type AlCambiar = (actual: EstadoCaso, motivo: MotivoCambio) => Promise<boolean>;

interface Vigente {
  corriendo: boolean;
  firma: string;
  quieto: boolean;
  alCambiar: AlCambiar;
}

/**
 * Mantiene al día lo que el Borrador muestra del caso. Mientras una redacción corre (esta pestaña, otra o la línea de comandos)
 * pide el estado cada pocos segundos y, al terminar, avisa para que la pantalla vuelva a leer el borrador. En reposo no sondea:
 * al volver a la pestaña (visible o con foco) lo pide una vez y avisa si el caso cambió. Con `quieto` (hay texto sin guardar)
 * no avisa de un cambio en reposo para no pisar lo que se escribe; una redacción en curso no deja escribir. Mientras una lectura
 * está en curso no pide otra (no se cancelan unas a otras) y, si no quedó al día, vuelve a intentarlo sola.
 */
export function useEstadoVivo(caso: string | undefined, estado: EstadoCaso | null, alCambiar: AlCambiar, quieto: boolean): void {
  const corriendo = estado !== null && sigueCorriendo(estado);
  const vigente = useRef<Vigente>({ corriendo, firma: "", quieto, alCambiar });
  vigente.current = { corriendo, firma: firmaEstado(estado), quieto, alCambiar };
  const leido = estado !== null;

  useEffect(() => {
    if (!caso || !leido) return;
    const control = new AbortController();
    let temporizador: ReturnType<typeof setTimeout> | undefined;
    let enVuelo = false;

    const programar = (reintentar = false) => {
      clearTimeout(temporizador);
      if (reintentar || vigente.current.corriendo) temporizador = setTimeout(() => void leer(), MS_SONDEO_REDACCION);
    };
    const leer = async () => {
      if (enVuelo || control.signal.aborted) return;
      enVuelo = true;
      let reintentar = false;
      try {
        const actual = await api.get<EstadoCaso>(`/api/casos/${encodeURIComponent(caso)}/estado`, { signal: control.signal });
        const antes = vigente.current;
        if (!control.signal.aborted && firmaEstado(actual) !== antes.firma && !antes.quieto) {
          reintentar = !(await antes.alCambiar(actual, antes.corriendo && !sigueCorriendo(actual) ? "termino" : "cambio"));
        }
      } catch (e) {
        if (esAbortado(e)) return;
      } finally {
        enVuelo = false;
      }
      if (!control.signal.aborted) programar(reintentar);
    };
    const alVolver = () => {
      if (document.visibilityState !== "hidden") void leer();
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
