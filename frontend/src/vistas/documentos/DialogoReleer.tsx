import { Boton, Dialogo } from "../../ui";

export interface PropsDialogoReleer {
  abierto: boolean;
  sinGuardar: string | null;
  onCancelar: () => void;
  onConfirmar: () => void;
}

export function DialogoReleer({ abierto, sinGuardar, onCancelar, onConfirmar }: PropsDialogoReleer) {
  return (
    <Dialogo
      abierto={abierto}
      titulo="¿Volver a leer el expediente?"
      onCerrar={onCancelar}
      acciones={
        <>
          <Boton onClick={onCancelar} data-enfoque>
            Cancelar
          </Boton>
          <Boton variante="primario" onClick={onConfirmar}>
            Volver a leer
          </Boton>
        </>
      }
    >
      <p>
        Se leen de nuevo los documentos con la configuración actual; si Jev está encendido y hay clave, se le consulta otra vez. Se conservan los roles que usted fijó y guardó.
      </p>
      {sinGuardar && <p class="sub">Los cambios sin guardar de esta pantalla ({sinGuardar}) se pierden.</p>}
    </Dialogo>
  );
}
