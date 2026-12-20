import type { ProveedorCaso } from "../../api/contrato";

export type Resultado = "CONFIRMAR" | "REVOCAR" | "MODIFICAR";
export type SustitutivaApi =
  | "AMPARAR"
  | "NEGAR"
  | "IMPROCEDENTE"
  | "CARENCIA_HECHO_SUPERADO"
  | "CARENCIA_DANO_CONSUMADO"
  | "CARENCIA_SOBREVINIENTE";
export type SustitutivaForm = SustitutivaApi | "CARENCIA" | "";
export type DisposicionReparo = "ACOGE" | "DESESTIMA" | "ACOGE_PARCIAL" | "REFORMULA" | "ABSORBIDO";
export type DisposicionDerecho = "AMPARA" | "NIEGA" | "SIN_PRONUNCIAMIENTO";
export type Causal = "COSA_JUZGADA" | "SUBSIDIARIEDAD";
export type Alcance = "TOTAL" | "PARCIAL";
/** Lo que decide un pronunciamiento adicional (la interfaz no ofrece la carencia actual de objeto). */
export type Sentido = "NEGAR" | "AMPARAR" | "IMPROCEDENTE";
export type Verbo = "ORDENAR" | "PREVENIR" | "ADVERTIR";
export type Unidad = "horas_habiles" | "dias_habiles" | "horas" | "dias";

export interface ReparoPayload {
  id: string;
  sintesis?: string | null;
}

export interface PayloadDecision {
  previo_sha256?: string | null;
  punto_decision?: string;
  reparos?: ReparoPayload[];
  decision_a_quo?: string | null;
  impugnante?: string | null;
  impugnante_rol?: string | null;
  impugnantes?: string[];
  derechos_invocados?: string[];
  pruebas_nuevas_2a?: string[];
  /** Las partes del caso, de las que salen las entidades de «Frente a». Los casos anteriores pueden no traerlas. */
  accionadas?: string[];
  vinculadas?: string[];
  fecha_hoy?: string;
  errores?: string[];
}

export interface RespuestaEstado {
  ok: boolean;
  estado: string;
  payload: PayloadDecision | null;
  error: string | null;
  resumen?: { decision?: { accion?: string } | null; avisos_contexto?: string[] } | null;
  proveedor_llm?: ProveedorCaso | null;
  /** Salidas o decisión de una redacción anterior sin un hilo que las respalde (o con el hilo dañado). */
  historial_perdido?: boolean;
  trabajo_previo?: string[];
}

export interface ConfigCaso {
  despacho?: { juez?: string; cierre_fallo?: string };
}

export interface OrdenForm {
  id: number;
  verbo: Verbo;
  destinatario: string;
  conducta: string;
  n: string;
  unidad: Unidad;
  via: boolean;
  condicion: string;
  mismo: boolean;
}

export interface LibreForm {
  id: number;
  texto: string;
}

export interface DerechoForm {
  id: number;
  nombre: string;
  disposicion: DisposicionDerecho;
  propio: boolean;
}

export interface ReparoForm {
  id: string;
  disposicion: DisposicionReparo;
  nota: string;
  /** El juez eligió la disposición: ya no sigue al resultado. Opcional para no invalidar borradores anteriores. */
  tocada?: boolean;
}

/** Una entidad marcada en «Frente a»: `nombre` es como consta en el caso; `texto`, si el juez lo corrigió, como se escribe en el RESUELVE. */
export interface EntidadSel {
  nombre: string;
  texto: string;
}

export interface PronunciamientoForm {
  id: number;
  sentido: Sentido;
  frente: EntidadSel[];
}

export interface Formulario {
  resultado: Resultado | "";
  sustitutiva: SustitutivaForm;
  causal: Causal | "";
  eje: string;
  decididoPor: string;
  reparos: ReparoForm[];
  derechos: DerechoForm[];
  /** Derechos extraídos con los que se armó el formulario; opcional para no invalidar borradores anteriores. */
  derechosBase?: string[];
  ordenes: OrdenForm[];
  desvincular: string;
  prevenir: string;
  compulsa: boolean;
  organo: string;
  respectoDe: string;
  hechosRef: string;
  /** Con revocar o modificar: toda la sentencia o solo un numeral o aspecto («en cuanto…»). */
  alcance: Alcance;
  numeral: string;
  enCuanto: string;
  /** Entidades a las que alcanza la decisión sustitutiva; vacío = sin «frente a». */
  frente: EntidadSel[];
  pronunciamientos: PronunciamientoForm[];
  /** «CONFIRMAR en lo demás» y los puntos del a quo que se confirman (uno por línea). */
  confirmaResto: boolean;
  puntos: string;
  notificar: boolean;
  remitir: boolean;
  generarFormato: boolean;
  fechaFallo: string;
  fechaOficio: string;
  etiqueta: string;
  libres: LibreForm[];
  orden: string[];
  reordenado: boolean;
  siguienteId: number;
}

export interface OrdenCuerpo {
  mismo_termino: boolean;
  verbo: Verbo;
  destinatario: string;
  via_representante: boolean;
  conducta: string;
  plazo: { n: number; unidad: Unidad };
  condicion: string;
}

export interface DecisionCuerpo {
  accion: "decidir";
  resultado: Resultado | null;
  alcance?: { tipo: "PARCIAL"; numeral: string; en_cuanto: string };
  sustitutiva: SustitutivaApi | null;
  causal: Causal | null;
  frente_a?: string[];
  pronunciamientos?: { sentido: Sentido; frente_a: string[] }[];
  confirmacion?: { en_lo_demas: boolean; puntos: string[] };
  eje: string;
  por_reparo: { reparo_id: string; disposicion: DisposicionReparo; nota: string }[];
  derechos: { derecho: string; disposicion: DisposicionDerecho }[];
  ordenes: OrdenCuerpo[];
  desvincular: string[];
  prevenir: string[];
  compulsa: { respecto_de: string; hechos_ref: string; organo?: string } | null;
  numerales: { notificar: boolean; remitir_corte: boolean };
  decidido_por: string;
  generar_formato: boolean;
  fecha_fallo: string | null;
  fecha_oficio: string | null;
  etiqueta_encabezado: string;
  numerales_libres: string[];
  orden_numerales: string[];
}

export interface Hallazgo {
  campo: string;
  mensaje: string;
}
