import type { Effort, NivelRiesgoEsfuerzo, ProveedorCaso } from "../../api/contrato";

export const ROLES = [
  { id: "acta_reparto_1a", etiqueta: "Acta de reparto de primera instancia" },
  { id: "acta_reparto_2a", etiqueta: "Acta de reparto de la impugnación" },
  { id: "escrito_tutela", etiqueta: "Escrito de tutela" },
  { id: "subsanacion", etiqueta: "Subsanación" },
  { id: "auto_admisorio", etiqueta: "Auto admisorio" },
  { id: "auto_inadmisorio", etiqueta: "Auto inadmisorio" },
  { id: "auto_vinculacion", etiqueta: "Auto de vinculación" },
  { id: "contestacion", etiqueta: "Contestación" },
  { id: "fallo_a_quo", etiqueta: "Fallo de primera instancia" },
  { id: "impugnacion", etiqueta: "Impugnación" },
  { id: "auto_concede_impugnacion", etiqueta: "Auto que concede la impugnación" },
  { id: "notificacion", etiqueta: "Notificación" },
  { id: "correo", etiqueta: "Correo" },
  { id: "memorial", etiqueta: "Memorial" },
  { id: "indice", etiqueta: "Índice" },
  { id: "anexo", etiqueta: "Anexo" },
  { id: "producto_despacho", etiqueta: "Producto del despacho" },
  { id: "otro", etiqueta: "Otro" },
] as const;

export type RolDoc = (typeof ROLES)[number]["id"];

export const OBLIGATORIOS: readonly RolDoc[] = ["escrito_tutela", "fallo_a_quo", "impugnacion"];

export const etiquetaRol = (rol: string): string => ROLES.find((r) => r.id === rol)?.etiqueta ?? rol;

export interface DocResumen {
  doc_id: string;
  ruta: string;
  nombre: string;
  rol: RolDoc;
  rol_origen: "contenido" | "usuario" | "jev";
  evidencia: string;
  paginas: number;
  paginas_sin_texto: number;
  ruido: boolean;
  ajeno: boolean;
  revisar: boolean;
  jev_rol: string | null;
  jev_confianza: number | null;
  jev_umbral: number | null;
  /** Por qué no se pudo abrir el archivo (vacío, dañado, con contraseña…); null si se abrió. */
  motivo_ilegible?: string | null;
  /** Rol que le correspondía por su contenido antes de que su radicado lo dejara como «Otro»; lo recupera al confirmar que es del caso. */
  rol_si_es_del_caso?: RolDoc | null;
  /** Por qué su radicado no es el del caso y qué pasa con él (ajeno, para revisar); null si no se trata de eso. */
  motivo_pertenencia?: string | null;
}

export interface DatosAuto {
  fecha: string | null;
  fecha_reparto: string | null;
  accionante: string | null;
  accionada: string | null;
  firmante: string | null;
  cargo_firmante: string | null;
  /** Quien actúa como agente oficioso de la titular (que va en `accionante`); null mientras el despacho no lo confirme. */
  agente_oficioso?: string | null;
  /** «f» agente oficiosa, «m» agente oficioso. */
  agente_oficioso_genero?: string | null;
}

export type ClaveAuto = keyof DatosAuto;
export const CLAVES_DE_AGENCIA = ["agente_oficioso", "agente_oficioso_genero"] as const;
export type ClaveDeAgencia = (typeof CLAVES_DE_AGENCIA)[number];

/** Aviso anticipado de la apertura: el modelo y el esfuerzo que rigen pueden agotar el tope de salida con un expediente de este tamaño. */
export interface RiesgoSalida {
  nivel: NivelRiesgoEsfuerzo;
  modelo: string;
  esfuerzo: Effort;
  alternativa: Effort;
  documentos: number;
  caracteres: number;
  max_tokens: number;
  /** Falso cuando el config.json del caso fija el esfuerzo de la apertura: bajarlo en Inteligencia artificial no lo cambiaría. */
  ajustable: boolean;
  mensaje: string;
}

export interface ResumenIngesta {
  n_documentos: number;
  documentos: DocResumen[];
  faltantes: string[];
  obligatorios_sin_texto?: string[];
  /** Documentos recibidos sin rol que no se pueden leer (escaneados sin texto o dañados): pueden ser una pieza de las que faltan. */
  sin_lectura?: string[];
  esperados_faltantes: string[];
  alertas: string[];
  /** Avisos que solo resuelve quien administra el servidor (falta OCR o pdftotext, caché sin permisos). */
  alertas_servidor?: string[];
  avisos_contexto?: string[];
  riesgo_salida?: RiesgoSalida | null;
  docs_ajenos: string[];
  docs_revisar: string[];
  /** Archivos agregados al caso (rutas relativas a la carpeta de documentos) que esta lectura no incluye. */
  sin_leer?: string[];
  auto: DatosAuto;
  auto_ilegible?: boolean;
  /** Los accionantes que nombra el acta cuando son varios: de ahí se elige a la titular y a quien actúa por ella. */
  metadatos?: { accionantes?: string[] | null };
}

export type EstadoApi = "sin_iniciar" | "revision" | "incompleto" | "esperando_decision" | "corriendo" | "terminado" | "error";

export interface EstadoCaso {
  ok: boolean;
  estado: EstadoApi;
  salidas: string[];
  resumen: Partial<ResumenIngesta> | null;
  error: string | null;
  job_activo?: string | null;
  ingesta?: ResumenIngesta;
  proveedor_llm?: ProveedorCaso | null;
  /** El modelo que usará el caso (su config.json con las variables y las preferencias encima); null si el config no se pudo leer. */
  modelo_llm?: string | null;
  /** Salidas o decisión de una redacción anterior sin un hilo que las respalde (o con el hilo dañado). */
  historial_perdido?: boolean;
  trabajo_previo?: string[];
}

export interface RevisionCuerpo {
  roles?: Record<string, string>;
  auto?: Partial<DatosAuto>;
}

export interface JobEstado {
  id: string;
  caso: string;
  /** «identificar» es el trabajo que identifica a los apoderados de un caso anterior (POST …/apoderados/identificar). */
  cmd: "nuevo" | "iniciar" | "decidir" | "continuar" | "identificar";
  estado: "corriendo" | "terminado" | "error";
  error: string | null;
  /** Respuesta de la API al terminar; `papelera` es la entrada donde se guardó la copia de lo descartado. */
  resultado?: { papelera?: string } | null;
}

export interface SalidaPrevia {
  ruta: string;
  titulo: string;
  archivo: string;
}

export const CLAVES_AUTO: readonly ClaveAuto[] = ["fecha_reparto", "fecha", "accionante", "accionada", "firmante", "cargo_firmante", ...CLAVES_DE_AGENCIA];

export function ingestaDe(estado: EstadoCaso): ResumenIngesta | null {
  const fuente = estado.ingesta ?? estado.resumen;
  return fuente && Array.isArray(fuente.documentos) ? (fuente as ResumenIngesta) : null;
}

const PREVIAS: readonly [RegExp, string][] = [
  [/ActaRepartoSegunda/, "Acta de reparto de la impugnación"],
  [/AutoAsumeSegunda/, "Auto que asume el conocimiento"],
  [/requerimiento/, "Requerimiento de documentos faltantes"],
];

export function salidasPrevias(salidas: string[]): SalidaPrevia[] {
  const resultado: SalidaPrevia[] = [];
  for (const [patron, titulo] of PREVIAS) {
    const ruta = salidas.find((s) => patron.test(s));
    if (ruta) resultado.push({ ruta, titulo, archivo: ruta.split("/").pop() ?? ruta });
  }
  return resultado;
}

export const urlSalida = (caso: string, ruta: string): string =>
  `/api/casos/${encodeURIComponent(caso)}/salidas/${ruta.split("/").map(encodeURIComponent).join("/")}`;
