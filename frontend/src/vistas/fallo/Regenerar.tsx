import { useState } from "preact/hooks";
import { api, ErrorApi } from "../../api";
import type { JobInicio } from "../../api/contrato";
import { casoActual, jobActual, mostrarToast } from "../../estado";
import { navegar } from "../../rutas";
import { Aviso, Boton, Dialogo } from "../../ui";
import { esCasoCambiado, pasoActual } from "../casoCambiado";

interface Props {
  caso: string;
  abierto: boolean;
  onCerrar: () => void;
}

/**
 * Vuelve a armar el fallo, su vista previa y los demás documentos con lo que el caso ya guardó. No envía nada a la IA y no cambia la
 * decisión, pero reemplaza lo que hay en el servidor, así que pide confirmación y dice qué se pierde.
 */
export function DialogoRegenerar({ caso, abierto, onCerrar }: Props) {
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cerrar = () => {
    if (enviando) return;
    setError(null);
    onCerrar();
  };

  const regenerar = async () => {
    setEnviando(true);
    setError(null);
    try {
      const { job_id } = await api.post<JobInicio>(`/api/casos/${encodeURIComponent(caso)}/run`, { cmd: "regenerar_fallo" });
      casoActual.value = caso;
      jobActual.value = job_id;
      onCerrar();
      navegar(`#/segunda/${encodeURIComponent(caso)}/proceso`);
    } catch (e) {
      if (esCasoCambiado(e)) {
        const paso = pasoActual(caso, e.detalle.estado);
        mostrarToast(e.message, { tipo: "alerta", ms: 0, accion: { texto: paso.texto, alHacer: () => navegar(paso.href) } });
        onCerrar();
      } else if (e instanceof ErrorApi && e.estado === 409) {
        mostrarToast("Ya hay una ejecución en curso para este caso.", { tipo: "alerta" });
        onCerrar();
      } else {
        setError(e instanceof Error && e.message ? e.message : "No se pudo pedir que se regenere el fallo.");
      }
    } finally {
      setEnviando(false);
    }
  };

  return (
    <Dialogo
      abierto={abierto}
      titulo="¿Regenerar el fallo?"
      class="fallo-regenerar"
      onCerrar={cerrar}
      acciones={
        <>
          <Boton onClick={cerrar} disabled={enviando}>
            Cancelar
          </Boton>
          <Boton variante="primario" cargando={enviando} onClick={() => void regenerar()}>
            Regenerar el fallo
          </Boton>
        </>
      }
    >
      <p>
        Se vuelven a armar el fallo, su vista previa y los demás documentos del caso (oficio, borradores de correo, declaración de uso de IA e informe de
        verificación) con la decisión, los textos y las citas que el caso ya tiene guardados.
      </p>
      <p>
        No se envía nada al proveedor de IA ni se genera ningún cobro, y la decisión no cambia: regenerar no sirve para decidir de otra manera.
      </p>
      <p>
        Lo que hay ahora en el servidor se reemplaza. Las ediciones que haya hecho en Word a una copia descargada no pasan al fallo nuevo, y si la decisión no
        fijó la fecha del fallo, el nuevo lleva la fecha de hoy. Si no se puede regenerar, se conservan el fallo y los documentos actuales.
      </p>
      {error && (
        <Aviso tipo="error" titulo="No se pudo regenerar">
          {error}
        </Aviso>
      )}
    </Dialogo>
  );
}
