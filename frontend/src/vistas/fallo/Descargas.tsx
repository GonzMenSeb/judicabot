import { useState } from "preact/hooks";
import { descargarArchivo, ErrorApi } from "../../api";
import { plural } from "../../estado";
import { Aviso, Boton, Chip } from "../../ui";
import type { TonoChip } from "../../ui";
import { faltanSalidas, nombreArchivo, urlSalida, urlZip } from "./datos";
import type { AvisosFallo, EstadoCaso, GrupoSalidas } from "./tipos";

interface Props {
  caso: string;
  principal: string | null;
  grupos: GrupoSalidas[];
  avisos: AvisosFallo;
  estado: EstadoCaso | null;
  /** El fallo se generó con reglas de calidad sin cumplir: el chip no lo da por listo. */
  requiereRevision?: boolean;
  onActualizar?: () => void;
  /** Con un caso terminado y sin una ejecución en curso: abre la confirmación para volver a generar el fallo con lo ya guardado. */
  onRegenerar?: () => void;
}

const ETIQUETA_ESTADO: Record<EstadoCaso["estado"], string> = {
  sin_iniciar: "Caso sin iniciar",
  revision: "Documentos en revisión",
  incompleto: "Documentos incompletos",
  esperando_decision: "Esperando su decisión",
  corriendo: "Proceso en curso",
  terminado: "Fallo generado",
  error: "Proceso con error",
};

const figuraTerminado = (estado: EstadoCaso | null): boolean => !estado || (estado.estado === "terminado" && !estado.job_activo);

function estadoChip(estado: EstadoCaso | null, hayFallo: boolean, requiereRevision: boolean): { tono: TonoChip; texto: string } {
  if (!estado || figuraTerminado(estado) || faltanSalidas(estado)) {
    if (!hayFallo) return { tono: "mal", texto: "Falta el archivo del fallo" };
    if (faltanSalidas(estado)) return { tono: "alerta", texto: "Faltan archivos del caso" };
    return requiereRevision ? { tono: "alerta", texto: "Requiere revisión" } : { tono: "ok", texto: "Fallo generado" };
  }
  if (estado.job_activo) return { tono: "info", texto: "Proceso en curso" };
  return { tono: estado.estado === "error" ? "mal" : "alerta", texto: ETIQUETA_ESTADO[estado.estado] };
}

interface FalloDescarga {
  mensaje: string;
  sesion: boolean;
}

export function Descargas({ caso, principal, grupos, avisos, estado, requiereRevision = false, onActualizar, onRegenerar }: Props) {
  const chip = estadoChip(estado, principal !== null, requiereRevision);
  const [fallida, setFallida] = useState<FalloDescarga | null>(null);
  const hayAvisos = avisos.revise.length > 0 || avisos.recuerde.length > 0 || avisos.citasVerificadas > 0;

  const bajar = (ruta: string, nombre: string) => (e: MouseEvent) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    setFallida(null);
    descargarArchivo(ruta, nombre).catch((error: unknown) => {
      const mensaje = error instanceof Error && error.message ? error.message : "No se pudo descargar el archivo.";
      setFallida({ mensaje, sesion: error instanceof ErrorApi && error.estado === 401 });
    });
  };

  return (
    <aside class="res-lat" aria-label="Descargas">
      <section aria-labelledby="fallo-titulo-descarga">
        <Chip tono={chip.tono}>{chip.texto}</Chip>
        <h2 id="fallo-titulo-descarga">Fallo de segunda instancia</h2>
        {principal && <p class="sub archivo-principal">{nombreArchivo(principal)}</p>}
        {!principal && (figuraTerminado(estado) || faltanSalidas(estado)) && (
          <Aviso tipo="error" titulo="Falta el archivo del fallo (.docx)">
            El .docx no está entre los archivos del servidor y no se incluirá en el .zip. No firme hasta recuperarlo: avise a quien administra la herramienta.
          </Aviso>
        )}
        {principal && faltanSalidas(estado) && (
          <Aviso tipo="error" titulo="Faltan archivos finales del caso">
            {estado?.error ?? "Faltan archivos finales de este caso."}
          </Aviso>
        )}
        {fallida && (
          <Aviso
            tipo="error"
            titulo="No se pudo descargar el archivo"
            acciones={
              fallida.sesion ? (
                <a class="btn secundario" href="/login" target="_blank" rel="noopener">Volver a entrar</a>
              ) : (
                onActualizar && <Boton onClick={onActualizar}>Actualizar la lista de archivos</Boton>
              )
            }
          >
            {fallida.mensaje}
          </Aviso>
        )}
        <div class="acciones">
          {principal && (
            <Boton variante="primario" grande href={urlSalida(caso, principal)} download={nombreArchivo(principal)} onClick={bajar(urlSalida(caso, principal), nombreArchivo(principal))}>
              Descargar fallo
            </Boton>
          )}
          <Boton href={urlZip(caso)} download={`${caso}.zip`} onClick={bajar(urlZip(caso), `${caso}.zip`)}>
            Descargar todo (.zip)
          </Boton>
          {onRegenerar && (
            <Boton variante="fantasma" onClick={onRegenerar}>
              Regenerar el fallo
            </Boton>
          )}
        </div>
      </section>

      {hayAvisos && (
        <section aria-label="Antes de firmar">
          <ul class="antes-firmar">
            {avisos.revise.map((a) => (
              <li key={a.clave}>
                <Chip tono="alerta">Revise</Chip>
                <span>
                  {a.texto}
                  {a.detalle && (
                    <details class="detalle-avisos">
                      <summary>{a.clave === "alertas" ? "Ver las alertas" : a.clave === "citas-alerta" ? "Ver las citas y sus motivos" : "Ver los datos por completar"}</summary>
                      <ul>
                        {a.detalle.map((d, i) => (
                          <li key={i}>{d}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </span>
              </li>
            ))}
            {avisos.revise.length === 0 && avisos.citasVerificadas > 0 && (
              <li>
                <Chip tono="ok">Citas</Chip>
                <span>
                  {avisos.citasVerificadas === 1
                    ? "La cita del fallo quedó verificada."
                    : `Las ${avisos.citasVerificadas} citas del fallo quedaron verificadas.`}
                </span>
              </li>
            )}
            {avisos.recuerde.map((a) => (
              <li key={a.clave}>
                <Chip tono="info">Recuerde</Chip>
                <span>{a.texto}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {grupos.length > 0 && (
        <section class="otros" aria-labelledby="fallo-titulo-otros">
          <h2 id="fallo-titulo-otros">Demás archivos del caso</h2>
          {grupos.map((grupo) => (
            <div key={grupo.clave} role="group" aria-labelledby={`fallo-grupo-${grupo.clave}`}>
              <h3 id={`fallo-grupo-${grupo.clave}`}>{grupo.titulo}</h3>
              {grupo.salidas.map((salida) => (
                <div class="otro" key={salida.ruta}>
                  <span>
                    {salida.nombre}
                    {salida.faltas.length > 0 && (
                      <Chip tono="alerta" title={salida.faltas.join(" · ")}>
                        {plural(salida.faltas.length, "dato")} por completar
                      </Chip>
                    )}
                    <small>{salida.archivo}</small>
                  </span>
                  <Boton
                    href={urlSalida(caso, salida.ruta)}
                    download={salida.archivo}
                    aria-label={salida.faltas.length > 0 ? `Descargar ${salida.nombre} (${plural(salida.faltas.length, "dato")} por completar)` : `Descargar ${salida.nombre}`}
                    onClick={bajar(urlSalida(caso, salida.ruta), salida.archivo)}
                  >
                    Descargar
                  </Boton>
                </div>
              ))}
            </div>
          ))}
        </section>
      )}
    </aside>
  );
}
