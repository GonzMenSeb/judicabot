import { Boton, Dialogo } from "../../ui";
import { etiquetaRol } from "./tipos";
import type { DocResumen } from "./tipos";

export interface PropsDialogoRevisar {
  abierto: boolean;
  documentos: DocResumen[];
  sinTexto: DocResumen[];
  onVolver: () => void;
  onContinuar: () => void;
}

function Lista({ documentos }: { documentos: DocResumen[] }) {
  return (
    <ul class="docs-revisar-lista">
      {documentos.map((d) => (
        <li key={d.doc_id}>
          <b>{d.nombre}</b> <small>{etiquetaRol(d.rol)}</small>
        </li>
      ))}
    </ul>
  );
}

export function DialogoRevisar({ abierto, documentos, sinTexto, onVolver, onContinuar }: PropsDialogoRevisar) {
  const ilegibles = sinTexto.length > 0;
  return (
    <Dialogo
      abierto={abierto}
      titulo={ilegibles ? "Piezas obligatorias sin texto legible" : "Hay documentos para revisar"}
      onCerrar={onVolver}
      acciones={
        <>
          <Boton onClick={onVolver} data-enfoque>
            Volver a revisar
          </Boton>
          <Boton variante="primario" onClick={onContinuar}>
            {ilegibles ? "Redactar de todos modos" : "Continuar de todos modos"}
          </Boton>
        </>
      }
    >
      {ilegibles && (
        <>
          <p>
            No se pudo leer ningún texto de estas piezas obligatorias: el modelo redactará sin verlas. Si continúa, el borrador puede omitir o deformar lo que
            dicen, así que contrástelo con los originales.
          </p>
          <Lista documentos={sinTexto} />
        </>
      )}
      {documentos.length > 0 && (
        <>
          {ilegibles && <h3>Hay documentos para revisar</h3>}
          <p class="sub">
            Su encabezado es de otro radicado, pero el texto nombra a las partes de este caso o el radicado difiere en un solo dígito del del caso. Si sigue sin confirmarlos, se entregan al modelo con una marca de «para
            revisar».
          </p>
          <Lista documentos={documentos} />
        </>
      )}
    </Dialogo>
  );
}
