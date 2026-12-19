import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { api, cancelable, esAbortado } from "../../api";
import type { CasoResumen } from "../../api/contrato";
import { versionCasos } from "../../estado";
import { hoyColombia } from "../../estado/fechas";
import { useQuitados } from "./quitados";
import { mensajeError } from "./subida";

/** Cada cuánto se vuelve a pedir la lista mientras algún caso está en redacción. */
export const MS_CON_TRABAJO = 5_000;
/** Cada cuánto se vuelve a pedir en reposo: otra pestaña, la línea de comandos o un compañero pueden haber cambiado un caso. */
export const MS_EN_REPOSO = 30_000;
/** Al volver a la pestaña no se pide de nuevo si la lista se cargó hace menos de esto. */
export const MS_MINIMO_AL_VOLVER = 10_000;

export interface CasosVivos {
  /** null hasta la primera carga correcta. */
  casos: CasoResumen[] | null;
  /** Por qué falló la carga mientras no hay lista que mostrar. */
  error: string | null;
  /** Una recarga falló y lo que se muestra es de la última carga correcta. */
  desactualizada: boolean;
  /** Pide la lista ya, a petición de quien la ve. */
  recargar: () => void;
  /** El padre quitó el caso de la lista (eliminado): no vuelve aunque una carga anterior responda tarde. */
  quitar: (id: string) => void;
}

const visible = () => document.visibilityState !== "hidden";

/**
 * GET /api/casos con la lista viva: se vuelve a pedir sola cada pocos segundos mientras hay casos en redacción y cada 30 en
 * reposo (solo con la pestaña a la vista), al recuperar el foco o la visibilidad y al cambiar el día en Colombia (los
 * plazos se cuentan en el servidor con la fecha de hoy). Reemplaza el arreglo y deja intactos los filtros, la búsqueda y
 * la página, que viven en la lista. Una recarga que falla no borra lo que se ve: marca `desactualizada`.
 */
export function useCasos(): CasosVivos {
  const [casos, setCasos] = useState<CasoResumen[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [desactualizada, setDesactualizada] = useState(false);
  const nuevaSenal = useRef(cancelable()).current;
  const quitados = useQuitados();
  const hay = useRef(false);
  const enVuelo = useRef(0);
  const ultima = useRef({ ms: 0, dia: "" });

  const cargar = useCallback(
    async (enSegundoPlano: boolean) => {
      if (enSegundoPlano && enVuelo.current > 0) return;
      const signal = nuevaSenal();
      const carga = quitados.iniciar();
      const dia = hoyColombia();
      enVuelo.current += 1;
      if (!enSegundoPlano) setError(null);
      try {
        const lista = await api.get<CasoResumen[]>("/api/casos", { signal });
        if (signal.aborted) return;
        hay.current = true;
        ultima.current = { ms: Date.now(), dia };
        setCasos(quitados.filtrar(carga, lista));
        setError(null);
        setDesactualizada(false);
      } catch (e) {
        if (signal.aborted || esAbortado(e)) return;
        if (hay.current) setDesactualizada(true);
        else setError(mensajeError(e, "No se pudo cargar la lista de casos."));
      } finally {
        enVuelo.current -= 1;
      }
    },
    [nuevaSenal, quitados],
  );

  const version = versionCasos.value;
  useEffect(() => {
    void cargar(false);
    return () => void nuevaSenal();
  }, [cargar, nuevaSenal, version]);

  const conTrabajo = casos?.some((c) => c.estado === "corriendo" || c.job_activo != null) ?? false;
  useEffect(() => {
    const id = setInterval(() => {
      if (visible()) void cargar(true);
    }, conTrabajo ? MS_CON_TRABAJO : MS_EN_REPOSO);
    return () => clearInterval(id);
  }, [cargar, conTrabajo]);

  useEffect(() => {
    const alVolver = () => {
      const { ms, dia } = ultima.current;
      if (visible() && (Date.now() - ms >= MS_MINIMO_AL_VOLVER || hoyColombia() !== dia)) void cargar(true);
    };
    document.addEventListener("visibilitychange", alVolver);
    window.addEventListener("focus", alVolver);
    return () => {
      document.removeEventListener("visibilitychange", alVolver);
      window.removeEventListener("focus", alVolver);
    };
  }, [cargar]);

  const quitar = useCallback(
    (id: string) => {
      quitados.quitar(id);
      setCasos((lista) => lista && lista.filter((c) => c.id !== id));
    },
    [quitados],
  );

  const recargar = useCallback(() => void cargar(false), [cargar]);

  return { casos, error, desactualizada, recargar, quitar };
}
