export type EstadoCasoApi =
  | "sin_iniciar"
  | "revision"
  | "incompleto"
  | "esperando_decision"
  | "terminado"
  | "error"
  | "corriendo";

export type ProcesoCaso = "segunda";

export type SentidoAQuo = "ampara" | "niega" | "improcedente" | "carencia_actual_de_objeto" | "otro";
export type ImpugnanteCaso = "accionante" | "accionada" | "vinculada" | "otro" | "varios";
export type ResultadoCaso = "CONFIRMAR" | "REVOCAR" | "MODIFICAR";
export type SustitutivaCaso =
  | "AMPARAR"
  | "NEGAR"
  | "IMPROCEDENTE"
  | "CARENCIA_HECHO_SUPERADO"
  | "CARENCIA_DANO_CONSUMADO"
  | "CARENCIA_SOBREVINIENTE";

/**
 * Datos propios de la segunda instancia para filtrar la lista. Todos pueden faltar (null, o [] en derechos).
 * resultado y sustitutiva solo vienen si ya hay una decisión "decidir"; n_citas_revisar y jev_discrepa, solo
 * mientras el caso espera la decisión.
 */
export interface DatosSegunda {
  decision_a_quo: SentidoAQuo | null;
  impugnante: ImpugnanteCaso | null;
  resultado: ResultadoCaso | null;
  sustitutiva: SustitutivaCaso | null;
  derechos: string[];
  pruebas_nuevas: boolean | null;
  n_citas_revisar: number | null;
  jev_discrepa: boolean | null;
}

export type UnidadTermino = "habiles" | "calendario";

/**
 * Término para fallar: el despacho recibió el expediente el día `inicio` (AAAA-MM-DD, "Recibido el") y cuenta con `dias`
 * (1 a 365) desde el día siguiente, en días hábiles (sin fines de semana ni festivos) o calendario (si vence en un día no
 * hábil, pasa al siguiente hábil).
 */
export interface Termino {
  inicio: string;
  dias: number;
  unidad: UnidadTermino;
}

/**
 * GET y PUT /api/casos/{id}/termino. termino es el guardado o, mientras no se guarde (por_defecto), el propuesto desde
 * fecha_reparto: 20 días hábiles. Sin fecha de reparto ni término guardado no hay término. vence y dias_restantes
 * (ver CasoResumen) son null si no hay término o el caso terminó.
 */
export interface TerminoRespuesta {
  termino: Termino | null;
  por_defecto: boolean;
  fecha_reparto: string | null;
  vence: string | null;
  dias_restantes: number | null;
}

export interface CasoRef {
  id: string;
  nombre: string;
  /** Instante de creación de ese caso (ISO 8601); null en los casos anteriores a ese dato. Sirve para distinguir casos del mismo nombre. */
  creado?: string | null;
  /** Su última actividad (ISO 8601): el respaldo de `creado`. */
  actualizado?: string | null;
}

export interface CasoResumen {
  id: string;
  nombre: string;
  proceso: ProcesoCaso;
  /** El de segunda instancia (cui_2a) o, si falta, el de primera. */
  radicado: string | null;
  /** El de primera instancia (el de la tutela, el fallo y la impugnación), aunque `radicado` muestre el de segunda. */
  radicado_1a: string | null;
  accionante: string | null;
  accionadas: string[];
  juzgado_a_quo: string | null;
  estado: EstadoCasoApi;
  etapa: 0 | 1 | 2 | 3 | 4;
  siguiente_paso: string;
  n_insumos: number;
  n_alertas: number;
  job_activo: string | null;
  actualizado: string;
  /** null solo si el estado del caso no se pudo leer. */
  segunda: DatosSegunda | null;
  /** Instante de creación del caso (ISO 8601 con desfase); null en los casos anteriores a este dato. */
  creado: string | null;
  /** Término efectivo: el guardado o el propuesto desde la fecha de reparto; null si no hay ninguno. */
  termino: Termino | null;
  /** Día de vencimiento (AAAA-MM-DD), calculado por el servidor al día; null si no hay término o el caso terminó. */
  vence: string | null;
  /**
   * 0 el día del vencimiento, positivo antes (días que faltan, en la unidad del término: hábiles después de hoy hasta
   * vence, o corridos) y negativo después (atraso). null cuando vence es null.
   */
  dias_restantes: number | null;
  /** Los otros casos con el mismo radicado (el expediente se subió más de una vez). */
  mismo_radicado?: CasoRef[];
}

export interface CrearCasoRespuesta {
  id: string;
  n_insumos: number;
}

/**
 * POST /api/casos/{id}/insumos: `agregados` se guardaron, `repetidos` ya estaban con el mismo contenido, `n_insumos` son los
 * archivos del caso ahora y `sin_leer` los que la lectura guardada no incluye. Agregar no lee ni llama a ningún modelo.
 */
export interface InsumosAgregados {
  id: string;
  agregados: number;
  repetidos: number;
  n_insumos: number;
  sin_leer: number;
}

export interface ArchivoPrevio {
  ruta: string;
  tam: number;
}

/** POST /api/casos/repetidos: lo que se va a subir (nombre y ruta y tamaño de cada archivo), sin los archivos. */
export interface SubidaPrevia {
  nombre?: string | null;
  archivos: ArchivoPrevio[];
}

export type MotivoRepetido = "archivos" | "nombre";

export interface CasoRepetido {
  id: string;
  nombre: string;
  motivo: MotivoRepetido;
}

export interface RepetidosRespuesta {
  repetidos: CasoRepetido[];
}

export interface CasoEliminado {
  id: string;
  papelera: string;
}

export interface CasoRestaurado {
  id: string;
}

export interface SalidasRespuesta {
  archivos: string[];
  /** Por cada .docx generado con marcadores `⟦FALTA: …⟧` (ruta dentro de `salidas/`), esos marcadores. */
  pendientes: { [key: string]: string[] };
  /** Los .docx que no se pudieron abrir para buscar marcadores: no se sabe si tienen datos sin completar. */
  sin_revisar: string[];
}

export type TipoCampo = "texto" | "texto_largo" | "lista";

export interface CampoFormato {
  clave: string;
  etiqueta: string;
  ayuda: string;
  tipo: TipoCampo;
  grupo: string;
  documentos: string[];
  obligatorio: boolean;
  max_caracteres: number;
  max_lineas?: number | null;
}

export interface Despacho {
  nombre: string;
  nombre_corto: string;
  nombre_cuerpo: string;
  ciudad: string;
  juez: string;
  cargo_juez: string;
  escribiente: string;
  cargo_escribiente: string;
  firmante_oficio: string;
  cargo_firmante_oficio: string;
  cargo_evaluador: string;
  pie: string;
  correo: string;
  telefono_correo: string;
  cierre_fallo: string;
  cierre_auto: string;
  pie_fallo: string[];
  pie_auto: string[];
  firma_correo: string[];
}

export interface FormatoRespuesta {
  campos: CampoFormato[];
  valores: Despacho;
  plantilla_gen: "A" | "B";
  documentos: { id: string; nombre: string }[];
  /** Identifica el contenido guardado: se devuelve como `version_base` al guardar para no reemplazar lo que otro guardó antes. */
  version: string;
  /** El archivo guardado no se pudo leer (y `valores` son los de fábrica), o este guardado acaba de reemplazar uno ilegible y dejó una copia. */
  aviso: string | null;
}

export interface FormatoCuerpo {
  valores: Despacho;
  plantilla_gen: "A" | "B";
  version_base?: string | null;
}

/** `detail` del 409 de PUT /api/formato cuando el formato ya no es el que la pantalla leyó. */
export interface DetalleFormatoCambiado {
  codigo: "formato_cambiado";
  mensaje: string;
}

export function esDetalleFormatoCambiado(detalle: unknown): detalle is DetalleFormatoCambiado {
  if (typeof detalle !== "object" || detalle === null) return false;
  const { codigo, mensaje } = detalle as Record<string, unknown>;
  return codigo === "formato_cambiado" && typeof mensaje === "string";
}

export interface FormatoAplicado {
  valores: Despacho;
  plantilla_gen: "A" | "B";
}

export type EtapaEvento =
  | "ingesta"
  | "apertura"
  | "consideraciones"
  | "verificacion"
  | "caso_concreto"
  | "documentos"
  | "sistema";
export type TipoEvento = "lee" | "razona" | "escribe" | "verifica" | "sistema" | "error";

export interface Evento {
  n: number;
  t: string;
  etapa: EtapaEvento;
  tipo: TipoEvento;
  texto: string;
  datos: Record<string, unknown> | null;
}

export interface FinJob {
  estado: "terminado" | "error";
  error: string | null;
}

export interface EventosJson {
  eventos: Evento[];
  estado: "corriendo" | "terminado" | "error";
  error: string | null;
}

export interface Segmento {
  texto: string;
  negrita?: boolean;
  cursiva?: boolean;
  cita_id?: string;
  /** Nombre de un abogado en el borrador previo; el estado se lee de `/apoderados`, no viene en la vista. */
  apoderado_id?: string;
}

export type TipoBloque =
  | "titulo"
  | "encabezado"
  | "parrafo"
  | "cita_bloque"
  | "lista"
  | "tabla"
  | "firma"
  | "pie"
  | "resuelve_numeral";

export interface Fuente {
  pieza: string;
  parrafo: number;
}

export interface Bloque {
  id: string;
  tipo: TipoBloque;
  origen: "plantilla" | "modelo";
  seccion: string | null;
  segmentos: Segmento[];
  fuente?: Fuente | null;
}

export interface PaginaVista {
  bloques: Bloque[];
}

export interface CitaVista {
  id: string;
  texto: string;
  fuente: string;
  cobertura: number | null;
  estado: "verificada" | "revisar" | "rechazada";
  detalle: string | null;
  url?: string | null;
  /** La relatoría no respondió: la referencia de esta cita lleva `⟦FALTA: …⟧` en el documento. */
  sin_relatoria?: boolean;
  /** El sistema propuso este pasaje «para revisar»: el juez puede confirmarlo para que cuente. */
  confirmable?: boolean;
  /** El juez confirmó este pasaje: cuenta como verificada y sigue marcada. */
  confirmada?: boolean;
  /** Huella del pasaje; la confirmación la devuelve para no confirmar uno que cambió. */
  pasaje_sha256?: string;
}

export interface Vista {
  tipo: "borrador" | "fallo";
  sha256: string;
  paginas: PaginaVista[];
  citas: CitaVista[];
  indice: { id: string; titulo: string }[];
}

export interface NumeralVista {
  clave: string;
  texto: string;
  negritas: string[];
}

export interface DecisionVistaRespuesta {
  numerales: NumeralVista[];
  faltantes: { campo: string; mensaje: string }[];
  errores: string[];
  advertencias: { campo: string; mensaje: string }[];
  encabezado: string;
  fecha_fallo: string;
  fecha_por_defecto: boolean;
}

export interface PiezaEdicion {
  parrafos: string[];
  editados: number[];
  modificada: boolean;
  avisos: string[];
}

export interface TrozoOk {
  tipo: "ok";
  parrafos: string[];
}

export interface TrozoConflicto {
  tipo: "conflicto";
  mio: string[];
  nuevo: string[];
  mio_permitido: boolean;
}

export interface ConflictoEdicion {
  pieza: string;
  etiqueta: string;
  huerfana: boolean;
  trozos: (TrozoOk | TrozoConflicto)[];
}

export interface EdicionesRespuesta {
  editable: boolean;
  motivo: string | null;
  piezas: Record<string, PiezaEdicion>;
  conflictos: ConflictoEdicion[];
}

export interface EdicionCuerpo {
  parrafo: number;
  original: string;
  texto: string;
}

export interface ResolverCuerpo {
  elecciones: ("mio" | "nuevo")[];
}

export type ModoJev = "apagado" | "sombra" | "relleno";
export type Effort = "low" | "medium" | "high" | "xhigh" | "max";
export type Proveedor = "anthropic" | "gemini";
export type ProveedorCaso = Proveedor | "fake";
export type RazonamientoGemini = "low" | "medium" | "high" | "xhigh";

export interface PreferenciasGemini {
  modelo: string;
  razonamiento: RazonamientoGemini;
}

export type FuenteIa = "guardado" | "entorno" | "defecto";

/** De dónde sale un valor vigente; `variable` nombra la variable TUTELA2_* del servidor cuando la fuente es el entorno. */
export interface OrigenIa {
  fuente: FuenteIa;
  variable: string | null;
}

/** `alto`: con ese esfuerzo la redacción de un expediente grande agotó el tope de salida; `poco_margen`: terminó, cerca del tope. */
export type NivelRiesgoEsfuerzo = "alto" | "poco_margen";

export interface RiesgoEsfuerzo {
  nivel: NivelRiesgoEsfuerzo;
  alternativa: Effort;
  aviso: string;
}

export interface GuiaModelo {
  recomendado: Effort;
  riesgos: Record<string, RiesgoEsfuerzo>;
}

export interface PreferenciasIa {
  proveedor: Proveedor;
  modelo: string;
  modelos: string[];
  gemini: PreferenciasGemini;
  modelos_gemini: string[];
  razonamientos_gemini: Record<string, RazonamientoGemini[]>;
  api_key: boolean;
  gemini_key: boolean;
  jev_key: boolean;
  jev_key_invalida: boolean;
  jev: { modo: ModoJev; umbral: number };
  effort: Effort;
  max_tokens: number;
  max_retries: number;
  /** Por modelo, su esfuerzo recomendado y los esfuerzos que pueden agotar el tope de salida; un modelo que no figura no tiene nada medido. */
  guia_esfuerzo: Record<string, GuiaModelo>;
  /** Claves: proveedor, modelo, effort, gemini.modelo, gemini.razonamiento, jev.modo, jev.umbral, max_tokens, max_retries. */
  origen: Record<string, OrigenIa>;
  /** El archivo de preferencias no se pudo usar (entero o en parte), o este guardado acaba de reemplazar uno así y dejó una copia. */
  aviso: string | null;
}

/** Solo lo que cambió: lo que no se envía no se guarda y sigue valiendo lo que fije el servidor. */
export interface PreferenciasIaCuerpo {
  proveedor?: Proveedor;
  modelo?: string;
  effort?: Effort;
  gemini?: Partial<PreferenciasGemini>;
  jev?: { modo?: ModoJev; umbral?: number };
  max_tokens?: number;
  max_retries?: number;
}

export type EstadoClave = "lista" | "sin_clave" | "invalida" | "ilegible" | "rechazada";
export type OrigenClave = "administracion" | "propio";

export interface EstadoServidor {
  proveedor: Proveedor;
  api_key: boolean;
  gemini_key: boolean;
  jev_key: boolean;
  jev_key_invalida: boolean;
  /** De quién es la clave que usaría hoy el proveedor que redacta: la de la administración o la de un proveedor propio del usuario. */
  clave_origen: OrigenClave;
  /** Estado de esa clave; «lista» es que está presente y bien formada (no se prueba con el proveedor hasta usarla). */
  clave_estado: EstadoClave;
  /** Qué pasa y quién debe corregirlo cuando la clave no está lista; `null` si está lista. */
  clave_mensaje: string | null;
  /** `false` si la administración no deja agregar proveedores propios en este servidor. */
  propios_permitidos: boolean;
  modelo: string;
  modelos: string[];
  modelos_gemini: string[];
  /** Festivos (AAAA-MM-DD) del año anterior, el actual y el siguiente, en orden. */
  festivos: string[];
}

export interface EstadoDataset {
  vigente: boolean;
  url: string;
}

export interface RunCuerpo {
  cmd: "nuevo" | "iniciar" | "decidir" | "continuar" | "rehacer_caso" | "regenerar_fallo";
  decision?: Record<string, unknown>;
  forzar?: boolean;
  confirmar_sin_texto?: string[];
  /** Confirma que nuevo/iniciar descarten el trabajo ya generado; el servidor guarda antes una copia en la papelera. */
  descartar?: boolean;
  /** Con nuevo, tras agregar documentos: Jev solo se consulta por los archivos agregados; su opinión sobre los demás se conserva. */
  solo_agregados?: boolean;
}

/** `detail` del 409 de POST /run cuando nuevo/iniciar descartarían trabajo y falta `descartar`. */
export interface DetalleDescarte {
  codigo: "trabajo_previo";
  mensaje: string;
  trabajo: string[];
}

export function esDetalleDescarte(detalle: unknown): detalle is DetalleDescarte {
  if (typeof detalle !== "object" || detalle === null) return false;
  const { codigo, mensaje, trabajo } = detalle as Record<string, unknown>;
  return codigo === "trabajo_previo" && typeof mensaje === "string" && Array.isArray(trabajo) && trabajo.every((t) => typeof t === "string");
}

export interface JobInicio {
  job_id: string;
}

/** `detail` del 409 de POST /run cuando el caso ya no está donde la acción pedida lo supone (otra pestaña, otra persona o la línea de comandos). */
export interface DetalleCasoCambiado {
  codigo: "caso_cambiado";
  mensaje: string;
  estado: EstadoCasoApi;
}

const ESTADOS_API: readonly string[] = ["sin_iniciar", "revision", "incompleto", "esperando_decision", "terminado", "error", "corriendo"];

export function esDetalleCasoCambiado(detalle: unknown): detalle is DetalleCasoCambiado {
  if (typeof detalle !== "object" || detalle === null) return false;
  const { codigo, mensaje, estado } = detalle as Record<string, unknown>;
  return codigo === "caso_cambiado" && typeof mensaje === "string" && typeof estado === "string" && ESTADOS_API.includes(estado);
}

export interface ErroresCampo {
  errores: { campo: string; mensaje: string }[];
}

export type RolDocumento =
  | "acta_reparto_1a"
  | "acta_reparto_2a"
  | "escrito_tutela"
  | "subsanacion"
  | "auto_admisorio"
  | "auto_inadmisorio"
  | "auto_vinculacion"
  | "contestacion"
  | "fallo_a_quo"
  | "impugnacion"
  | "auto_concede_impugnacion"
  | "notificacion"
  | "correo"
  | "memorial"
  | "indice"
  | "anexo"
  | "producto_despacho"
  | "otro";

export type RolParte = "accionante" | "accionada" | "vinculada" | "otro";
export type EstadoApoderado = "verificado" | "revisar" | "no_verificado";
export type FaseApoderado = "en_cola" | "consultando" | "necesita_ayuda" | "listo";
export type EstadoVigencia =
  | "vigente"
  | "vigente_obs"
  | "no_vigente"
  | "no_inscrito"
  | "otra_persona"
  | "ilegible"
  | "inaccesible"
  | "sin_cedula"
  | "sin_consultar";
export type EstadoPoder = "hallado" | "hallado_reserva" | "manual" | "sin_poder" | "ajeno" | "descartado";
export type EstadoCadena = "confirmada" | "contradicha" | "sin_certificado" | "no_aplica";
export type TipoPoder = "poder" | "sustitucion" | "certificado_existencia";
export type OrigenVigencia = "extension" | "directa" | "manual" | "fake";
export type EstadoExtension = "conectada" | "desactualizada" | "no_conectada";
export type ModoConsulta = "extension" | "directa" | "fake" | "apagada";

export interface Cotejo {
  ok: boolean | null;
  texto: string;
}

export interface EvidenciaVista {
  doc_id: string;
  documento: string;
  rol: RolDocumento | null;
  pagina: number;
  total_paginas: number | null;
  cita: string;
  ocr: boolean;
  inicio: number | null;
  fin: number | null;
}

export interface CadenaVista {
  estado: EstadoCadena;
  otorgante: string;
  cargo: string;
  evidencia: EvidenciaVista | null;
}

export interface VigenciaVista {
  estado: EstadoVigencia;
  fase: FaseApoderado;
  cedula: string | null;
  tarjeta_registro: string | null;
  consultado_en: string | null;
  origen: OrigenVigencia | null;
  certificado_url: string | null;
  numero_certificado: string | null;
  codigo_verificacion: string | null;
  detalle: string;
  /** La vigencia por sí sola deja al abogado sin verificar (en rojo): tarjeta no vigente, o cédula no inscrita que consta en
   * una página del expediente leída sin OCR. Una cédula no inscrita que pudo leerse o escribirse mal no lo es, aunque el
   * abogado quede sin verificar por otra razón (un poder de otra parte). */
  grave: boolean;
}

export interface PoderVista {
  estado: EstadoPoder;
  tipo: TipoPoder | null;
  evidencia: EvidenciaVista | null;
  otorgante: string;
  parte: string;
  cadena: CadenaVista | null;
  mencion: EvidenciaVista | null;
  documentos_revisados: number;
  /** El código halló un poder del abogado (aunque se muestre otro o se haya descartado): «Deshacer el descarte» vuelve a él. */
  hay_hallado: boolean;
}

export interface ApoderadoVista {
  id: string;
  nombre: string;
  parte: string;
  rol_parte: RolParte;
  tipo_persona: "natural" | "juridica";
  estado: EstadoApoderado;
  fase: FaseApoderado;
  motivos: string[];
  cedula: string | null;
  tarjeta: string | null;
  vigencia: VigenciaVista;
  poder: PoderVista;
  cotejos: Cotejo[];
  revisado: boolean;
  revision_vencida: boolean;
  bloquea: boolean;
  huella: string;
}

export interface ParteSinApoderadoVista {
  nombre: string;
  rol_parte: RolParte;
  nota: string;
}

export interface ConsultaEstado {
  activa: boolean;
  extension: EstadoExtension;
  modo: ModoConsulta;
  pausa_hasta: string | null;
}

export interface ApoderadosRespuesta {
  identificacion: "lista" | "no_disponible" | "fallida";
  apoderados: ApoderadoVista[];
  sin_apoderado: ParteSinApoderadoVista[];
  alertas: string[];
  consulta: ConsultaEstado;
  bloquea_decision: boolean;
  editable: boolean;
}

export interface RevisionCuerpo {
  revisado: boolean;
  nota?: string;
  /** La `huella` del apoderado que vio quien revisa; obligatoria para marcar como revisado (409 si el estado cambió). */
  huella?: string | null;
}

export interface ConsultarCuerpo {
  /** Apoderados cuya vigencia se consulta; sin ids, todos los del caso. */
  ids?: string[] | null;
  /** «Reintentar consulta automática»: consulta de nuevo aunque haya resultado, caché o se agotaran los intentos del día. */
  forzar?: boolean;
}

export interface PoderManualCuerpo {
  doc_id: string;
  pagina: number;
}

/** Correcciones a mano de un apoderado: un campo que no viene no cambia; uno en `null` quita esa corrección. */
export interface AjusteCuerpo {
  poder_manual?: PoderManualCuerpo | null;
  poder_descartado?: boolean | null;
  cedula?: string | null;
  nota?: string;
}

export interface PaginaExpediente {
  doc_id: string;
  documento: string;
  rol: RolDocumento;
  pagina: number;
  total: number;
  texto: string;
  ocr: boolean;
  es_pdf: boolean;
}

export type TipoProveedor = Proveedor | "jev";

export interface ProveedorVista {
  /** `admin-anthropic`, `admin-gemini` o `admin-jev` para los de la administración; `propio-…` para los del usuario. */
  id: string;
  tipo: TipoProveedor;
  nombre: string;
  origen: OrigenClave;
  /** El modelo que fija este proveedor propio; `null` usa el de las preferencias (y siempre en los de la administración). */
  modelo: string | null;
  /** `lista` es que la clave está presente y bien formada: no se prueba con el proveedor hasta usarla. Nunca se devuelve la clave. */
  estado: EstadoClave;
  /** Qué pasa y quién debe corregirlo cuando el estado no es `lista`. */
  mensaje: string | null;
  /** El proveedor que dejó la administración: no se puede quitar y es el que rige cuando el usuario no eligió otro. */
  predeterminado: boolean;
  activo: boolean;
  eliminable: boolean;
}

export interface GrupoProveedores {
  activo: string;
  predeterminado: string;
  proveedores: ProveedorVista[];
}

export interface AjusteGuardado {
  campo: string;
  etiqueta: string;
  guardado: string;
  /** Lo que fija la administración para ese ajuste. */
  administracion: string;
  variable: string;
  /** `true` si el usuario lo fijó a propósito y manda sobre la administración; `false` si es de antes y se usa el de la administración. */
  rige: boolean;
}

export interface ProveedoresEstado {
  /** `false` si la administración no deja agregar proveedores propios en este servidor. */
  propios_permitidos: boolean;
  max_propios: number;
  /** Siempre `false`: las claves propias viven solo en la memoria del servidor y se pierden al reiniciarlo. */
  propios_persisten: boolean;
  redaccion: GrupoProveedores;
  jev: GrupoProveedores;
  ajustes_guardados: AjusteGuardado[];
}

export interface ProveedorNuevo {
  tipo: TipoProveedor;
  clave: string;
  nombre?: string | null;
  modelo?: string | null;
}
