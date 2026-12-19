import { Boton, Dialogo } from "../../ui";

export interface PropsDialogoReleer {
  abierto: boolean;
  /** Lee tras agregar documentos: Jev solo se consulta por los agregados. */
  soloAgregados?: boolean;
  sinGuardar: string | null;
  onCancelar: () => void;
  onConfirmar: () => void;
}

export function DialogoReleer({ abierto, soloAgregados, sinGuardar, onCancelar, onConfirmar }: PropsDialogoReleer) {
  return (
    <Dialogo
      abierto={abierto}
      titulo={soloAgregados ? "¿Leer los archivos agregados?" : "¿Volver a leer el expediente?"}
      onCerrar={onCancelar}
      acciones={
        <>
          <Boton onClick={onCancelar} data-enfoque>
            Cancelar
          </Boton>
          <Boton variante="primario" onClick={onConfirmar}>
            {soloAgregados ? "Leer los archivos agregados" : "Volver a leer"}
          </Boton>
        </>
      }
    >
      {soloAgregados ? (
        <p>
          Se leen todos los documentos del caso de nuevo, en este servidor y sin costo, para que los agregados cuenten. Si Jev está encendido y hay clave, solo se le consulta por los
          archivos agregados: su opinión sobre los demás se conserva. No se llama al modelo que redacta. Se conservan los roles que usted fijó y guardó.
        </p>
      ) : (
        <p>
          Se leen de nuevo los documentos con la configuración actual; si Jev está encendido y hay clave, se le consulta otra vez. Se conservan los roles que usted fijó y guardó.
        </p>
      )}
      {sinGuardar && <p class="sub">Los cambios sin guardar de esta pantalla ({sinGuardar}) se pierden.</p>}
    </Dialogo>
  );
}
