import { useState } from "preact/hooks";
import { api, mensajeDeError } from "../../api";
import type { CitaVista } from "../../api/contrato";
import { Boton } from "../../ui";
import "./confirmar.css";

export interface PropsConfirmarCita {
  caso: string;
  cita: CitaVista;
  /** Vuelve a leer el borrador, el estado y las alertas: la confirmación cambia cuántas citas cuentan. */
  alCambiar: () => Promise<void>;
}

/**
 * El juez confirma un pasaje que el sistema propuso «para revisar» (o quita la confirmación). Viaja aparte del borrador: solo se
 * descarga al abrir el detalle de una cita confirmable o confirmada.
 */
export function ConfirmarCita({ caso, cita, alCambiar }: PropsConfirmarCita) {
  const [ocupada, setOcupada] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const confirmada = cita.confirmada === true;
  const ruta = `/api/casos/${encodeURIComponent(caso)}/citas/${encodeURIComponent(cita.id)}/confirmacion`;

  const cambiar = async () => {
    setOcupada(true);
    setError(null);
    try {
      await (confirmada ? api.delete(ruta) : api.put(ruta, { pasaje_sha256: cita.pasaje_sha256 }));
      await alCambiar();
    } catch (e) {
      setError(mensajeDeError(e, "No se pudo guardar la confirmación. Intente de nuevo."));
    } finally {
      setOcupada(false);
    }
  };

  return (
    <div class="bor-confirmar">
      <p>
        {confirmada
          ? "Usted confirmó este pasaje: cuenta como cita verificada, pero sigue marcada como pasaje elegido por el sistema."
          : "El sistema propuso este pasaje, pero no se acerca lo bastante a la regla como para contarlo. Si lo leyó y respalda la regla, confírmelo para que cuente como verificado."}
      </p>
      <Boton variante={confirmada ? "secundario" : "primario"} cargando={ocupada} onClick={cambiar}>
        {confirmada ? "Quitar la confirmación" : "Confirmar que respalda la regla"}
      </Boton>
      {error && (
        <p class="bor-confirmar-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
