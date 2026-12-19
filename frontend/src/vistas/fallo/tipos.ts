import type { CasoResumen, EstadoCasoApi, ProveedorCaso, SalidasRespuesta } from "../../api/contrato";

export type { SalidasRespuesta };
import type { ReglasSinCumplir } from "../reglas";

export type Alertas = Record<string, string[]> | string[] | null | undefined;

export interface CitaEstado {
  id: string;
  sentencia_original: string;
  sentencia_norm?: string | null;
  estado: "ok" | "alerta" | "rechazada";
  motivos?: string[];
  cobertura?: number | null;
  /** «inaccesible» o «no_publicada»: la relatoría no se pudo leer y la referencia lleva `⟦FALTA⟧`. */
  relatoria?: string | null;
}

export interface MetadatosEstado {
  cui_1a?: string | null;
  cui_2a?: string | null;
  juzgado_a_quo?: string | null;
  accionante?: string | null;
}

export interface EstadoCaso {
  ok?: boolean;
  estado: EstadoCasoApi;
  salidas?: string[];
  resumen?: {
    decision?: { accion?: string } | null;
    citas?: CitaEstado[];
    alertas?: Alertas;
    reglas_sin_cumplir?: ReglasSinCumplir;
    metadatos?: MetadatosEstado | null;
  };
  error?: string | null;
  job_activo?: string | null;
  proveedor_llm?: ProveedorCaso | null;
  /** Salidas o decisión de una redacción anterior sin un hilo que las respalde (o con el hilo dañado). */
  historial_perdido?: boolean;
  /** Con `estado: "error"`: la decisión quedó registrada y el proceso terminó, pero faltan archivos finales en la carpeta del caso. */
  salidas_incompletas?: boolean;
}

export interface CitaResumen {
  fuente: string;
  estado: "verificada" | "revisar" | "rechazada";
  /** Por qué no quedó verificada, tal como lo dice la verificación. */
  motivo?: string;
  /** Su referencia ya lleva `⟦FALTA⟧` en el documento (no se pudo leer la relatoría). */
  conMarca?: boolean;
}

export interface Salida {
  ruta: string;
  archivo: string;
  nombre: string;
  /** Los marcadores `⟦FALTA: …⟧` que trae este .docx. */
  faltas: readonly string[];
}

export interface GrupoSalidas {
  clave: string;
  titulo: string;
  salidas: Salida[];
}

export interface AvisoFallo {
  clave: string;
  texto: string;
  detalle?: string[];
}

export interface AvisosFallo {
  revise: AvisoFallo[];
  recuerde: AvisoFallo[];
  citasVerificadas: number;
}

export interface Destino {
  texto: string;
  enlace: string;
  href: string;
}

export type InfoCaso = Pick<CasoResumen, "nombre" | "radicado" | "juzgado_a_quo">;
