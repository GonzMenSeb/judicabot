import type { OrigenIa } from "../../api/contrato";

export function Origen({ origen, id }: { origen: OrigenIa | undefined; id?: string }) {
  if (origen?.fuente !== "entorno") return null;
  return (
    <small class="ia-origen" id={id}>
      Lo fija el servidor con {origen.variable ?? "una variable de entorno"}. Si lo cambia aquí y guarda, lo guardado manda sobre la variable.
    </small>
  );
}
