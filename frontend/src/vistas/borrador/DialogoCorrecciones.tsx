import { useEffect, useState } from "preact/hooks";
import { api, ErrorApi } from "../../api";
import type { JobInicio, ProveedorCaso } from "../../api/contrato";
import { cargarEstadoServidor, DATOS_PROVEEDOR, estadoServidor, proveedorSinClave } from "../../estado";
import { Aviso, Boton, Dialogo } from "../../ui";
import { esBorradorCambiado } from "../versionBorrador";
import { avisosDeAlcance } from "./alcance";
import type { CorreccionCuerpo } from "./tipos";
import "./dialogo.css";

type Accion = CorreccionCuerpo["decision"]["accion"];

const OPCIONES: { valor: Accion; secciones: string; titulo: string; detalle: string }[] = [
  {
    valor: "rehacer_apertura",
    secciones: "Secciones I a IV",
    titulo: "Rehacer la apertura",
    detalle:
      "Asunto (partes y resultado de primera instancia), antecedentes, sentencia impugnada e impugnación. Después las consideraciones se rehacen desde cero: las correcciones que ya pidió sobre ellas no se conservan.",
  },
  {
    valor: "rehacer_consideraciones",
    secciones: "Sección V",
    titulo: "Rehacer las consideraciones",
    detalle: "Solo la sección V. La apertura se conserva.",
  },
];

export interface PropsDialogoCorrecciones {
  abierto: boolean;
  caso: string;
  previo: string | null;
  proveedor?: ProveedorCaso | null;
  onRecargar: () => Promise<void>;
  onCerrar: () => void;
  onEnviado: (jobId: string) => void;
}

const FALTA_CLAVE = "Falta la clave de la API";

export function DialogoCorrecciones({ abierto, caso, previo, proveedor, onRecargar, onCerrar, onEnviado }: PropsDialogoCorrecciones) {
  const [accion, setAccion] = useState<Accion | null>(null);
  const [instruccion, setInstruccion] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [intentado, setIntentado] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [obsoleto, setObsoleto] = useState(false);
  const [conservar, setConservar] = useState(false);
  const [previoAbierto, setPrevioAbierto] = useState(previo);

  useEffect(() => {
    if (!abierto || obsoleto) return;
    setPrevioAbierto(previo);
    if (conservar) {
      setConservar(false);
      return;
    }
    setAccion(null);
    setInstruccion("");
    setEnviando(false);
    setIntentado(false);
    setError(null);
  }, [abierto]);

  const avisos = avisosDeAlcance(instruccion, accion);
  const faltaInstruccion = instruccion.trim() === "";
  const faltaAccion = accion === null;

  async function enviar() {
    if (!previoAbierto || obsoleto) return;
    setIntentado(true);
    if (accion === null) {
      document.querySelector<HTMLElement>('input[name="bor-accion"]')?.focus();
      return;
    }
    if (faltaInstruccion) {
      document.getElementById("bor-instruccion")?.focus();
      return;
    }
    setEnviando(true);
    setError(null);
    await cargarEstadoServidor(true);
    const sinClave = proveedorSinClave(estadoServidor.value, proveedor);
    if (sinClave) {
      setEnviando(false);
      setError(`${FALTA_CLAVE} de ${DATOS_PROVEEDOR[sinClave].corto}: configúrela en Inteligencia artificial antes de pedir la corrección.`);
      return;
    }
    const cuerpo: CorreccionCuerpo = { cmd: "decidir", decision: { accion, instruccion: instruccion.trim(), previo_sha256: previoAbierto } };
    try {
      const { job_id } = await api.post<JobInicio>(`/api/casos/${encodeURIComponent(caso)}/run`, cuerpo);
      onEnviado(job_id);
    } catch (e) {
      setEnviando(false);
      if (esBorradorCambiado(e)) setObsoleto(true);
      setError(e instanceof ErrorApi ? e.message : "No se pudo enviar la solicitud. Revise la conexión e intente de nuevo.");
    }
  }

  return (
    <Dialogo
      abierto={abierto}
      titulo="Pedir correcciones al borrador"
      onCerrar={() => {
        if (!enviando) onCerrar();
      }}
      class="bor-dialogo"
      acciones={
        <>
          <Boton onClick={onCerrar} disabled={enviando}>
            Cancelar
          </Boton>
          <Boton variante="primario" cargando={enviando} disabled={obsoleto || !previoAbierto} onClick={() => void enviar()}>
            Rehacer
          </Boton>
        </>
      }
    >
      <p class="sub bor-dialogo-intro">El modelo vuelve a redactar la parte que elija, siguiendo su instrucción.</p>
      <p class="sub bor-dialogo-intro">Sus ediciones se conservan; si la corrección cambia los mismos párrafos, se le pedirá elegir.</p>
      <p id="bor-nota-plantilla" class="sub bor-dialogo-intro">
        Una corrección no cambia el texto fijo de la plantilla (encabezado, Competencia, Presupuestos generales de procedibilidad y párrafo de transición), y el
        RESUELVE sale de su decisión. Lo que redactó el modelo también puede corregirse a mano con «Editar texto».
      </p>
      <fieldset class="bor-dlg-opciones" aria-describedby={intentado && faltaAccion ? "bor-err-accion" : undefined}>
        <legend>¿Qué parte quiere rehacer?</legend>
        {OPCIONES.map((o) => (
          <label key={o.valor} class="bor-dlg-opcion">
            <input
              type="radio"
              name="bor-accion"
              aria-labelledby={`bor-op-${o.valor}`}
              aria-describedby={`bor-op-det-${o.valor}`}
              checked={accion === o.valor}
              onChange={() => setAccion(o.valor)}
            />
            <span class="bor-dlg-seccion">{o.secciones}</span>
            <b id={`bor-op-${o.valor}`}>{o.titulo}</b>
            <small id={`bor-op-det-${o.valor}`}>{o.detalle}</small>
          </label>
        ))}
        {intentado && faltaAccion && (
          <p id="bor-err-accion" class="bor-error" role="alert">
            Elija qué parte rehacer.
          </p>
        )}
      </fieldset>
      <div class="campo">
        <label for="bor-instruccion">Qué debe corregir</label>
        <textarea
          id="bor-instruccion"
          data-enfoque
          rows={4}
          value={instruccion}
          placeholder="Por ejemplo: el a quo declaró improcedente, no negó."
          aria-required="true"
          aria-invalid={intentado && faltaInstruccion ? "true" : undefined}
          aria-describedby={intentado && faltaInstruccion ? "bor-err-instruccion bor-avisos-alcance" : "bor-avisos-alcance"}
          onInput={(e) => setInstruccion(e.currentTarget.value)}
        />
        {/* Siempre presente, aunque vacía, para que el lector de pantalla anuncie los avisos que aparecen. No bloquean el envío. */}
        <div id="bor-avisos-alcance" role="status">
          {avisos.map((a) => (
            <Aviso key={a.id} tipo="alerta" class="bor-dialogo-aviso">
              {a.texto}
            </Aviso>
          ))}
        </div>
        {intentado && faltaInstruccion && (
          <p id="bor-err-instruccion" class="bor-error" role="alert">
            Escriba la instrucción: sin ella el modelo no sabe qué corregir.
          </p>
        )}
      </div>
      {error && (
        <Aviso
          tipo="error"
          class="bor-dialogo-error"
          acciones={obsoleto ? <Boton onClick={() => {
            setConservar(true);
            onCerrar();
            void onRecargar().then(() => {
              setObsoleto(false);
              setError(null);
            });
          }}>Actualizar el borrador</Boton> : error.startsWith(FALTA_CLAVE) ? <Boton href="#/configuracion/ia">Ir a Inteligencia artificial</Boton> : undefined}
        >
          {error}
        </Aviso>
      )}
    </Dialogo>
  );
}
