import { useState } from "preact/hooks";
import { api, ErrorApi } from "../../api";
import type { JobInicio, Proveedor, ProveedorCaso, RunCuerpo } from "../../api/contrato";
import { cargarEstadoServidor, casoActual, estadoServidor, jobActual, mostrarToast, proveedorSinClave } from "../../estado";
import { Aviso, Boton, Dialogo } from "../../ui";
import { DialogoClave } from "../documentos/DialogoClave";
import { gruposDeReglas, resumenReglas } from "../reglas";
import type { EstadoCaso, SugerenciaEsfuerzo } from "./tipos";

export const baseCaso = (caso: string) => `#/segunda/${encodeURIComponent(caso)}`;

export function AccionFinal({ caso, estado, reglas }: { caso: string; estado: EstadoCaso["estado"]; reglas?: unknown }) {
  const grupos = gruposDeReglas(reglas);
  if (estado === "esperando_decision") {
    if (grupos.length > 0) {
      return (
        <div class="tz-fin tz-fin-revision" role="status">
          <div class="tz-fin-texto">
            <b>El borrador está listo, pero requiere revisión. Faltan sus decisiones.</b>
            <span>{resumenReglas(grupos)} Revise lo señalado en el borrador y pida correcciones si hace falta antes de decidir.</span>
          </div>
          <Boton variante="sello" grande href={`${baseCaso(caso)}/borrador`}>
            Ver el borrador
          </Boton>
        </div>
      );
    }
    return (
      <div class="tz-fin" role="status">
        <b>El borrador está listo. Faltan sus decisiones.</b>
        <Boton variante="sello" grande href={`${baseCaso(caso)}/borrador`}>
          Ver el borrador
        </Boton>
      </div>
    );
  }
  if (estado === "terminado") {
    if (grupos.length > 0) {
      return (
        <div class="tz-fin tz-fin-revision" role="status">
          <div class="tz-fin-texto">
            <b>El fallo se generó, pero requiere revisión.</b>
            <span>{resumenReglas(grupos)} Revise lo señalado en el fallo antes de firmar.</span>
          </div>
          <Boton variante="primario" grande href={`${baseCaso(caso)}/fallo`}>
            Ver el fallo y la revisión
          </Boton>
        </div>
      );
    }
    return (
      <div class="tz-fin" role="status">
        <b>El fallo y los documentos están listos.</b>
        <Boton variante="primario" grande href={`${baseCaso(caso)}/fallo`}>
          Ver el fallo
        </Boton>
      </div>
    );
  }
  return null;
}

interface PropsError {
  caso: string;
  mensaje: string;
  /** La última decisión del caso (`decidir` o `rehacer_*`): dice a dónde se vuelve y qué se explica. `undefined`: aún no se sabe el estado del caso, así que no se ofrece a dónde volver. */
  accion: string | null | undefined;
  /** El servidor ya no tiene el trabajo que se seguía: se reinició y la ejecución quedó a medias. */
  perdida?: boolean;
  tope?: boolean;
  /** La ejecución falló pero el caso sigue terminado, con el fallo de antes (una regeneración que no se pudo hacer): no hay nada que continuar. */
  terminado?: boolean;
  correccion?: string;
  /** La ejecución se cortó por el tope de salida: bajar el esfuerzo a este nivel y pulsar «Continuar» retoma el mismo caso. */
  esfuerzo?: SugerenciaEsfuerzo | null;
  proveedor?: ProveedorCaso | null;
  alNuevoJob: (jobId: string) => void;
  alReintentar: () => void;
}

function destinoDe(accion: string | null): { ruta: string; texto: string } {
  if (accion === "decidir") return { ruta: "decision", texto: "Volver a la decisión" };
  if (accion?.startsWith("rehacer")) return { ruta: "borrador", texto: "Volver al borrador" };
  return { ruta: "documentos", texto: "Volver a documentos" };
}

export function BloqueError({ caso, mensaje, accion, perdida = false, tope = false, terminado = false, correccion, esfuerzo = null, proveedor = null, alNuevoJob, alReintentar }: PropsError) {
  const [cargando, setCargando] = useState(false);
  const [confirmando, setConfirmando] = useState(false);
  const [confirmandoDescarte, setConfirmandoDescarte] = useState<string | null>(null);
  // Guarda si el intento que pidió la clave era forzado, para repetirlo igual al guardarla.
  const [pidiendoClave, setPidiendoClave] = useState<{ proveedor: Proveedor; forzar: boolean } | null>(null);

  const lanzar = async (forzar: boolean) => {
    setCargando(true);
    try {
      await cargarEstadoServidor(true);
      const sinClave = proveedorSinClave(estadoServidor.value, proveedor);
      if (sinClave) {
        setConfirmando(false);
        setPidiendoClave({ proveedor: sinClave, forzar });
        return;
      }
      const cuerpo: RunCuerpo = forzar ? { cmd: "continuar", forzar: true } : { cmd: "continuar" };
      const { job_id } = await api.post<JobInicio>(`/api/casos/${encodeURIComponent(caso)}/run`, cuerpo);
      casoActual.value = caso;
      jobActual.value = job_id;
      alNuevoJob(job_id);
    } catch (error) {
      if (error instanceof ErrorApi && error.estado === 409) {
        mostrarToast("Ya hay una ejecución en curso para este caso.", { tipo: "alerta" });
        alReintentar();
      } else {
        mostrarToast(error instanceof Error ? error.message : "No se pudo continuar la ejecución.", { tipo: "error" });
      }
    } finally {
      setCargando(false);
      setConfirmando(false);
    }
  };

  const cambiarEsfuerzo = async (sugerido: string) => {
    setCargando(true);
    try {
      await api.put("/api/ia", { effort: sugerido });
      mostrarToast(`Esfuerzo de razonamiento: ${sugerido}. Pulse «Continuar» para reanudar el caso en el paso que se cortó.`, { tipo: "ok" });
      alReintentar();
    } catch (error) {
      mostrarToast(error instanceof Error ? error.message : "No se pudo cambiar el esfuerzo de razonamiento.", { tipo: "error" });
    } finally {
      setCargando(false);
    }
  };

  const destino = accion === undefined ? null : destinoDe(accion);
  const correccionFallida = Boolean(accion?.startsWith("rehacer"));
  const descartar = async (punto: string) => {
    setCargando(true);
    try {
      await api.post(`/api/casos/${encodeURIComponent(caso)}/descartar-correccion`, { punto });
    } catch (error) {
      mostrarToast(error instanceof Error ? error.message : "No se pudo descartar la corrección.", { tipo: "error" });
    } finally {
      setCargando(false);
      setConfirmandoDescarte(null);
      alReintentar();
    }
  };
  return (
    <>
      <Aviso
        class={correccion ? "tz-aviso tz-aviso-correccion" : "tz-aviso"}
        tipo="error"
        titulo={perdida ? "La ejecución se interrumpió" : "La ejecución se detuvo"}
        acciones={
          <>
            {terminado ? (
              <Boton variante="primario" href={`${baseCaso(caso)}/fallo`}>
                Ver el fallo
              </Boton>
            ) : tope ? (
              <Boton variante="primario" disabled={cargando} onClick={() => setConfirmando(true)}>
                Reintentar de todos modos
              </Boton>
            ) : (
              <Boton variante="primario" cargando={cargando} onClick={() => void lanzar(false)}>
                Continuar
              </Boton>
            )}
            {correccion && (
              <Boton disabled={cargando} onClick={() => setConfirmandoDescarte(correccion)}>
                Descartar la corrección y volver al borrador anterior
              </Boton>
            )}
            {esfuerzo && (
              <Boton disabled={cargando} onClick={() => void cambiarEsfuerzo(esfuerzo.sugerido)}>
                Cambiar a esfuerzo {esfuerzo.sugerido}
              </Boton>
            )}
            {/Inteligencia artificial/.test(mensaje) && <Boton href="#/configuracion/ia">Ir a Inteligencia artificial</Boton>}
            {!terminado && destino && <Boton href={`${baseCaso(caso)}/${destino.ruta}`}>{destino.texto}</Boton>}
          </>
        }
      >
        {perdida && "El servidor ya no tiene esta ejecución: se reinició o la perdió. "}
        {correccionFallida && "Su corrección no se aplicó: el borrador sigue como estaba antes de pedirla. "}
        {mensaje}
      </Aviso>
      <Dialogo
        abierto={confirmando}
        titulo="¿Reintentar de todos modos?"
        onCerrar={() => {
          if (!cargando) setConfirmando(false);
        }}
        acciones={
          <>
            <Boton onClick={() => setConfirmando(false)} disabled={cargando}>
              Cancelar
            </Boton>
            <Boton variante="primario" cargando={cargando} onClick={() => void lanzar(true)}>
              Reintentar
            </Boton>
          </>
        }
      >
        <p>
          La IA ya falló varias veces seguidas en este paso. Un nuevo intento puede volver a enviar el expediente al proveedor y puede volver a
          cobrarse. Hágalo solo si ya corrigió la causa (por ejemplo, la clave o el modelo en Inteligencia artificial) o si el proveedor ya
          se recuperó.
        </p>
      </Dialogo>
      <Dialogo
        abierto={confirmandoDescarte !== null}
        titulo="¿Descartar la corrección fallida?"
        onCerrar={() => {
          if (!cargando) setConfirmandoDescarte(null);
        }}
        acciones={
          <>
            <Boton onClick={() => setConfirmandoDescarte(null)} disabled={cargando}>
              Cancelar
            </Boton>
            <Boton variante="primario" cargando={cargando} onClick={() => confirmandoDescarte && void descartar(confirmandoDescarte)}>
              Descartar la corrección
            </Boton>
          </>
        }
      >
        <p>Podrá decidir sobre el borrador anterior. Sus ediciones se conservan y no se hará otra llamada a la IA.</p>
      </Dialogo>
      <DialogoClave
        abierto={pidiendoClave !== null}
        proveedor={pidiendoClave?.proveedor ?? "anthropic"}
        onCerrar={() => setPidiendoClave(null)}
        onGuardada={() => {
          const forzar = pidiendoClave?.forzar ?? false;
          setPidiendoClave(null);
          void lanzar(forzar);
        }}
      />
    </>
  );
}
