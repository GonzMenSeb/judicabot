import { useState } from "preact/hooks";
import { api, ErrorApi } from "../../api";
import type { JobInicio, ProveedorCaso } from "../../api/contrato";
import { cargarEstadoServidor, casoActual, DATOS_PROVEEDOR, estadoServidor, jobActual, mostrarToast, proveedorSinClave } from "../../estado";
import { navegar } from "../../rutas";
import { Aviso, Boton, Dialogo } from "../../ui";
import { esCasoCambiado, pasoActual } from "../casoCambiado";
import { ETIQUETA_ETAPA, resumenReglas } from "../reglas";
import type { GrupoReglas } from "../reglas";

interface Props {
  caso: string;
  grupos: readonly GrupoReglas[];
  proveedor?: ProveedorCaso | null;
  /** Hay una ejecución en curso: no se puede pedir otra. */
  ocupado?: boolean;
}

/**
 * El fallo se generó aunque el sistema agotó sus intentos sin cumplir reglas de calidad. Este aviso lo dice en el fallo, aparte
 * de las alertas ordinarias, y deja volver a redactar el caso concreto; esa acción envía el expediente a la IA otra vez, así que
 * pide confirmación y no se dispara sola.
 */
export function RevisionRequerida({ caso, grupos, proveedor = null, ocupado = false }: Props) {
  const [confirmando, setConfirmando] = useState(false);
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rehacible = grupos.some((g) => g.nodo === "caso_concreto");
  const soloAntes = grupos.some((g) => g.nodo !== "caso_concreto");

  const rehacer = async () => {
    setEnviando(true);
    setError(null);
    try {
      await cargarEstadoServidor(true);
      const sinClave = proveedorSinClave(estadoServidor.value, proveedor);
      if (sinClave) {
        setError(`Falta la clave de la API de ${DATOS_PROVEEDOR[sinClave].corto}: configúrela en Inteligencia artificial antes de rehacer el caso concreto.`);
        return;
      }
      const { job_id } = await api.post<JobInicio>(`/api/casos/${encodeURIComponent(caso)}/run`, { cmd: "rehacer_caso" });
      casoActual.value = caso;
      jobActual.value = job_id;
      setConfirmando(false);
      navegar(`#/segunda/${encodeURIComponent(caso)}/proceso`);
    } catch (e) {
      if (esCasoCambiado(e)) {
        const paso = pasoActual(caso, e.detalle.estado);
        mostrarToast(e.message, { tipo: "alerta", ms: 0, accion: { texto: paso.texto, alHacer: () => navegar(paso.href) } });
        setConfirmando(false);
      } else if (e instanceof ErrorApi && e.estado === 409) {
        mostrarToast("Ya hay una ejecución en curso para este caso.", { tipo: "alerta" });
        setConfirmando(false);
      } else {
        setError(e instanceof Error && e.message ? e.message : "No se pudo pedir que se rehaga el caso concreto.");
      }
    } finally {
      setEnviando(false);
    }
  };

  return (
    <>
      <Aviso
        tipo="alerta"
        titulo="Requiere revisión: el fallo se generó con reglas de calidad sin cumplir"
        class="fallo-revision"
        acciones={
          rehacible && (
            <Boton onClick={() => setConfirmando(true)} disabled={ocupado} aria-describedby="fallo-revision-nota">
              Rehacer el caso concreto
            </Boton>
          )
        }
      >
        <p>{resumenReglas(grupos)} No lo firme sin revisar lo que sigue.</p>
        {grupos.map((g) => (
          <section key={g.nodo} aria-label={ETIQUETA_ETAPA[g.nodo]}>
            <h3>{ETIQUETA_ETAPA[g.nodo]}</h3>
            <ul>
              {g.reglas.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </section>
        ))}
        <p id="fallo-revision-nota" class="fallo-revision-nota">
          {rehacible
            ? "Puede pedir que el modelo vuelva a redactar el caso concreto con estos errores a la vista, o corregirlo a mano en el Word."
            : "Corríjalo a mano en el Word antes de firmar."}
          {soloAntes && " Lo anterior al caso concreto ya no se puede rehacer desde aquí."}
        </p>
      </Aviso>
      <Dialogo
        abierto={confirmando}
        titulo="¿Rehacer el caso concreto?"
        onCerrar={() => {
          if (!enviando) setConfirmando(false);
        }}
        acciones={
          <>
            <Boton onClick={() => setConfirmando(false)} disabled={enviando}>
              Cancelar
            </Boton>
            <Boton variante="primario" cargando={enviando} onClick={() => void rehacer()}>
              Rehacer el caso concreto
            </Boton>
          </>
        }
      >
        <p>
          Se enviará de nuevo el expediente al proveedor de IA, con el caso concreto anterior y las reglas que no se cumplieron, y puede generar un cobro. Al terminar
          se vuelven a generar el fallo y los documentos finales: el fallo actual se reemplaza y sus ediciones en Word no se conservan.
        </p>
        {error && (
          <Aviso tipo="error" titulo="No se pudo rehacer">
            {error}
          </Aviso>
        )}
      </Dialogo>
    </>
  );
}
