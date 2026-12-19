import { ErrorApi } from "../api";
import { esDetalleCasoCambiado } from "../api/contrato";
import type { DetalleCasoCambiado, EstadoCasoApi } from "../api/contrato";

/** El 409 de POST /run con el que el servidor dice que el caso ya no está donde la acción pedida lo supone: no es una ejecución en curso ni un fallo. */
export const esCasoCambiado = (e: unknown): e is ErrorApi & { detalle: DetalleCasoCambiado } =>
  e instanceof ErrorApi && e.estado === 409 && esDetalleCasoCambiado(e.detalle);

/** El paso del caso donde sigue el trabajo, según el estado que el servidor informa. */
export function pasoActual(caso: string, estado: EstadoCasoApi): { href: string; texto: string } {
  const base = `#/segunda/${encodeURIComponent(caso)}`;
  switch (estado) {
    case "terminado":
      return { href: `${base}/fallo`, texto: "Ver el fallo" };
    case "esperando_decision":
      return { href: `${base}/borrador`, texto: "Ver el borrador" };
    case "error":
      return { href: `${base}/proceso`, texto: "Ir al proceso para continuar" };
    case "corriendo":
      return { href: `${base}/proceso`, texto: "Ver el proceso" };
    default:
      return { href: `${base}/documentos`, texto: "Ir a documentos" };
  }
}
