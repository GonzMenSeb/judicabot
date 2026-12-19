import type { CasoResumen } from "../api/contrato";
import { Aviso, Boton } from "../ui";
import type { EtapaPaso } from "../ui";

interface EstadoAvance {
  estado: string;
  job_activo?: string | null;
  resumen?: { decision?: { accion?: string } | null } | null;
}

const LIMITE: Record<CasoResumen["etapa"], EtapaPaso> = {
  0: "documentos",
  1: "proceso",
  2: "decision",
  3: "decision",
  4: "fallo",
};

export function limiteCaso(resumen: CasoResumen | null, estado: EstadoAvance | null): EtapaPaso {
  if (!estado?.job_activo) {
    if (estado?.estado === "terminado") return "fallo";
    if (estado?.estado === "esperando_decision") return "decision";
  }
  if (resumen) return LIMITE[resumen.etapa];
  if (estado?.resumen?.decision?.accion === "decidir") return "decision";
  if (estado?.estado === "corriendo" || (estado?.estado === "error" && estado.resumen && Object.keys(estado.resumen).length > 0)) return "proceso";
  return "documentos";
}

/** Por qué un caso en error no avanza: una corrección que no se aplicó, el fallo que quedó a medias con la decisión ya guardada, o la redacción que no terminó. */
export type Interrupcion = "correccion" | "decision" | "redaccion";

interface EstadoInterrumpible {
  estado: string;
  error?: string | null;
  job_activo?: string | null;
  resumen?: { decision?: { accion?: string; instruccion?: string } | null } | null;
}

/** La instrucción en una sola línea y de largo acotado (con «…» si se cortó), para citarla en un aviso. */
export function resumirInstruccion(texto: string, max = 140): string {
  const plano = texto.replace(/\s+/g, " ").trim();
  return plano.length > max ? `${plano.slice(0, max - 1).trimEnd()}…` : plano;
}

/** Lo dice la última decisión del caso: sin ejecución en curso, `rehacer_*` es una corrección fallida y `decidir` una decisión ya guardada. */
export function interrupcionDe(estado: EstadoInterrumpible | null): Interrupcion | null {
  if (!estado || estado.estado !== "error" || estado.job_activo) return null;
  const accion = estado.resumen?.decision?.accion;
  if (accion === "decidir") return "decision";
  return accion?.startsWith("rehacer") ? "correccion" : "redaccion";
}

const TITULO_INTERRUPCION: Record<Interrupcion, string> = {
  correccion: "Su última corrección no se pudo aplicar",
  decision: "El fallo quedó a medias",
  redaccion: "La redacción quedó a medias",
};

const TITULO_DOCK: Record<Interrupcion, string> = {
  correccion: "Corrección sin aplicar",
  decision: "Fallo sin terminar",
  redaccion: "Borrador sin terminar",
};

const MOTIVO_INTERRUPCION: Record<Interrupcion, string> = {
  correccion: "Lo que ve es el borrador anterior. Continúe o descarte la corrección desde Proceso antes de pedir otra.",
  decision: "La decisión ya está guardada. Continúe la generación del fallo desde Proceso.",
  redaccion: "Todavía no hay un borrador completo que decidir. Continúe la redacción desde Proceso.",
};

/** Lo que la barra inferior del borrador dice mientras el caso sigue en error. */
export const mensajeDock = (interrupcion: Interrupcion) => ({
  tono: "alerta" as const,
  titulo: TITULO_DOCK[interrupcion],
  linea: MOTIVO_INTERRUPCION[interrupcion],
});

export function AvisoInterrupcion({ caso, estado }: { caso: string; estado: EstadoInterrumpible | null }) {
  const interrupcion = interrupcionDe(estado);
  if (!interrupcion) return null;
  const instruccion = resumirInstruccion(estado?.resumen?.decision?.instruccion ?? "");
  const previa =
    interrupcion === "correccion"
      ? `${instruccion ? `Pidió: «${instruccion}». ` : ""}Lo que ve es el borrador anterior, sin cambios. `
      : interrupcion === "decision"
        ? "La decisión ya está guardada. "
        : "";
  return (
    <Aviso
      tipo="error"
      class="bor-aviso"
      titulo={TITULO_INTERRUPCION[interrupcion]}
      acciones={
        <Boton href={`#/segunda/${encodeURIComponent(caso)}/proceso`} variante="primario">
          Ir al proceso para continuar
        </Boton>
      }
    >
      {previa}
      {estado?.error ?? "El proceso quedó a medias."}
    </Aviso>
  );
}
