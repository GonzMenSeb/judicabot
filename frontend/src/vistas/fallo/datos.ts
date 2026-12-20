import { plural } from "../../estado";
import type { Vista } from "../../api/contrato";
import { gruposDeReglas } from "../reglas";
import type { Alertas, AvisosFallo, AvisoFallo, CitaEstado, CitaResumen, Destino, EstadoCaso, GrupoSalidas, Salida } from "./tipos";

export const CARPETA_PRINCIPAL = "02SegundaInstancia/C01Principal";

const NOMBRES: [RegExp, string][] = [
  [/^\d*ActaRepartoSegunda/, "Acta de reparto de la impugnación"],
  [/^\d*AutoAsumeSegunda/, "Auto que asume el conocimiento"],
  [/^\d*FormatoCalificacion/, "Formato Factor Calidad"],
  [/^OficioRemiteCorteConstitucional/, "Oficio a la Corte Constitucional"],
  [/^NotificacionFalloPartes/, "Notificación del fallo a las partes"],
  [/^EnvioFormatoCalidad/, "Envío del formato de calidad"],
  [/^RemisionCompulsaCopias/, "Remisión de la compulsa de copias"],
  [/^declaracion_ia/, "Declaración de uso de IA"],
  [/^informe_verificacion/, "Informe de verificación y pendientes"],
  [/^previo\./, "Borrador previo"],
  [/^requerimiento\./, "Requerimiento de documentos"],
];

const GRUPOS: { carpeta: string; titulo: string }[] = [
  { carpeta: CARPETA_PRINCIPAL, titulo: "Para el expediente" },
  { carpeta: "por_radicar", titulo: "Por radicar" },
  { carpeta: "borradores_correo", titulo: "Borradores de correo" },
  { carpeta: "trabajo", titulo: "Documentos de trabajo" },
];

const ETIQUETAS_ALERTA: Record<string, string> = {
  ingesta: "Documentos",
  apertura: "Apertura",
  lectura_apertura: "Lectura del borrador",
  consideraciones: "Consideraciones",
  caso_concreto: "Caso concreto",
  documentos_caso: "Documentos del caso",
};

const MAX_LISTA = 4;

export const nombreArchivo = (ruta: string): string => ruta.slice(ruta.lastIndexOf("/") + 1);
const carpetaDe = (ruta: string): string => (ruta.includes("/") ? ruta.slice(0, ruta.lastIndexOf("/")) : "");

export function nombreLegible(ruta: string): string {
  const archivo = nombreArchivo(ruta);
  const conocido = NOMBRES.find(([patron]) => patron.test(archivo));
  return conocido ? conocido[1] : archivo.replace(/\.[^.]+$/, "");
}

export const esDescargable = (ruta: string): boolean => {
  const archivo = nombreArchivo(ruta);
  return !archivo.startsWith(".") && !archivo.endsWith(".vista.json");
};

export function rutaFallo(archivos: readonly string[]): string | null {
  const candidatos = archivos.filter((r) => /^\d*FalloSegunda[^/]*\.docx$/.test(nombreArchivo(r)));
  return candidatos.find((r) => carpetaDe(r) === CARPETA_PRINCIPAL) ?? candidatos[0] ?? null;
}

export function urlSalida(caso: string, ruta: string): string {
  return `/api/casos/${encodeURIComponent(caso)}/salidas/${ruta.split("/").map(encodeURIComponent).join("/")}`;
}

export const urlZip = (caso: string): string => `/api/casos/${encodeURIComponent(caso)}/zip`;

export function agruparSalidas(
  archivos: readonly string[],
  principal: string | null,
  pendientes?: Readonly<Record<string, readonly string[]>> | null,
): GrupoSalidas[] {
  const grupos = new Map<string, GrupoSalidas>();
  for (const { carpeta, titulo } of GRUPOS) grupos.set(carpeta, { clave: carpeta, titulo, salidas: [] });
  for (const ruta of [...archivos].sort()) {
    if (ruta === principal || !esDescargable(ruta)) continue;
    const carpeta = carpetaDe(ruta);
    let grupo = grupos.get(carpeta);
    if (!grupo) {
      grupo = { clave: carpeta, titulo: carpeta || "Otros archivos", salidas: [] };
      grupos.set(carpeta, grupo);
    }
    const salida: Salida = { ruta, archivo: nombreArchivo(ruta), nombre: nombreLegible(ruta), faltas: pendientes?.[ruta] ?? [] };
    grupo.salidas.push(salida);
  }
  return [...grupos.values()].filter((g) => g.salidas.length > 0);
}

const MARCA_FALTA = /(⟦[^⟧]*⟧)/;

export interface TrozoFalta {
  texto: string;
  falta: boolean;
}

/** Parte un texto en trozos normales y marcadores `⟦FALTA: …⟧`, los que el `.docx` resalta en amarillo. */
export function partirFaltas(texto: string): TrozoFalta[] {
  if (!texto.includes("⟦")) return [{ texto, falta: false }];
  return texto
    .split(MARCA_FALTA)
    .filter((t) => t !== "")
    .map((t) => ({ texto: t, falta: t.startsWith("⟦") && t.endsWith("⟧") }));
}

export function faltasDeVista(vista: Vista): string[] {
  const marcas: string[] = [];
  for (const pagina of vista.paginas)
    for (const bloque of pagina.bloques)
      for (const segmento of bloque.segmentos)
        for (const trozo of partirFaltas(segmento.texto)) if (trozo.falta) marcas.push(trozo.texto);
  return marcas;
}

/** Una vista que el servidor entregó pero no tiene la forma que el visor necesita: no se dibuja, para no dejar la pantalla congelada. */
export function esVistaLegible(vista: unknown): vista is Vista {
  if (typeof vista !== "object" || vista === null) return false;
  const v = vista as Partial<Vista>;
  return (
    Array.isArray(v.paginas) &&
    Array.isArray(v.citas) &&
    v.citas.every((c) => typeof c?.id === "string" && typeof c.fuente === "string") &&
    v.paginas.every((p) => Array.isArray(p?.bloques) && p.bloques.every((b) =>
      Array.isArray(b?.segmentos) && b.segmentos.every((s) => typeof s?.texto === "string"),
    ))
  );
}

export function citasDeVista(vista: Vista): CitaResumen[] {
  const citadas = new Set<string>();
  for (const pagina of vista.paginas)
    for (const bloque of pagina.bloques)
      for (const segmento of bloque.segmentos) if (segmento.cita_id) citadas.add(segmento.cita_id);
  return vista.citas.filter((c) => citadas.has(c.id)).map((c) => ({ fuente: c.fuente, estado: c.estado, motivo: c.detalle ?? undefined, conMarca: c.sin_relatoria === true ? true : undefined }));
}

const ESTADO_CITA: Record<CitaEstado["estado"], CitaResumen["estado"]> = {
  ok: "verificada",
  alerta: "revisar",
  rechazada: "rechazada",
};

export function citasDeEstado(citas: readonly CitaEstado[]): CitaResumen[] {
  return citas.map((c) => ({ fuente: c.sentencia_norm || c.sentencia_original, estado: ESTADO_CITA[c.estado], motivo: c.motivos?.join(" ") || undefined, conMarca: c.relatoria ? true : undefined }));
}

function lista(fuentes: string[]): string {
  const unicas = [...new Set(fuentes)];
  const visibles = unicas.slice(0, MAX_LISTA).join(", ");
  return unicas.length > MAX_LISTA ? `${visibles} y ${unicas.length - MAX_LISTA} más` : visibles;
}

function textoRechazadas(citas: readonly CitaResumen[], hayInforme: boolean): string | null {
  const rechazadas = citas.filter((c) => c.estado === "rechazada").map((c) => c.fuente);
  if (rechazadas.length === 0) return null;
  const n = rechazadas.length;
  const cierre = hayInforme ? ` El informe de verificación ${n === 1 ? "la detalla" : "las detalla"}.` : "";
  return `${n === 1 ? "Quedó una cita rechazada" : `Quedaron ${n} citas rechazadas`} (${lista(rechazadas)}).${cierre}`;
}

const PASAJE_CERCANO = /El pasaje más cercano[\s\S]*?Si lo usa, cópielo sin ningún cambio[^.]*\./;

function resumirMotivo(motivo: string | undefined): string {
  const limpio = (motivo ?? "").replace(PASAJE_CERCANO, "").replace(/([.!?]); /g, "$1 ").replace(/;?\s*$/, "").replace(/\s+/g, " ").trim();
  return limpio.length > 260 ? `${limpio.slice(0, 257).trimEnd()}…` : limpio;
}

/** Las citas «con alerta» que se leyeron en la relatoría no llevan marca en el cuerpo del .docx: se anuncian aquí, con su motivo, y en los pendientes del informe. */
function avisoCitasConAlerta(citas: readonly CitaResumen[], hayInforme: boolean): AvisoFallo | null {
  const alertas = citas.filter((c) => c.estado === "revisar" && !c.conMarca);
  if (alertas.length === 0) return null;
  const una = alertas.length === 1;
  const informe = hayInforme ? ` El informe de verificación ${una ? "la lista" : "las lista"} en «Pendientes y valores por defecto».` : "";
  return {
    clave: "citas-alerta",
    texto:
      `${una ? "Hay una cita con alerta" : `Hay ${alertas.length} citas con alerta`} (${lista(alertas.map((c) => c.fuente))}): ` +
      `el .docx ${una ? "la trae" : "las trae"} sin marca, pero ${una ? "no quedó verificada" : "no quedaron verificadas"}. ` +
      `Compárela${una ? "" : "s"} con la relatoría antes de firmar.${informe}`,
    detalle: alertas.map((c) => `${c.fuente}: ${resumirMotivo(c.motivo) || "requiere revisión."}`),
  };
}

const MENSAJE_DE_CITA = /^(ALERTA|BLOQUEA): La cita /;

const AGOTADOS = /^ALERTA: Se agot(?:aron los \d+ intentos|ó el único intento) de \w+ sin resolver los errores bloqueantes/;

function alertasDelProceso(alertas: Alertas, conReglas: boolean): string[] {
  if (!alertas) return [];
  const pares: [string, string][] = Array.isArray(alertas)
    ? alertas.map((m): [string, string] => ["ingesta", m])
    : Object.entries(alertas).flatMap(([origen, mensajes]) => (mensajes ?? []).map((m): [string, string] => [origen, m]));
  const vistos = new Set<string>();
  const salida: string[] = [];
  for (const [origen, mensaje] of pares) {
    if (MENSAJE_DE_CITA.test(mensaje)) continue;
    if (conReglas && (mensaje.startsWith("BLOQUEA:") || AGOTADOS.test(mensaje))) continue;
    const limpio = mensaje.replace(/^ALERTA: /, "");
    const linea = `${ETIQUETAS_ALERTA[origen] ?? origen}: ${limpio}`;
    if (vistos.has(linea)) continue;
    vistos.add(linea);
    salida.push(linea);
  }
  return salida;
}

export interface EntradaAvisos {
  citas: readonly CitaResumen[] | null;
  alertas: Alertas;
  /** Los errores bloqueantes sin resolver (`resumen.reglas_sin_cumplir`): van en su propio aviso, no entre las alertas. */
  reglas?: unknown;
  archivos: readonly string[];
  /** Los marcadores `⟦FALTA: …⟧` que trae el fallo; `null` si no hay vista para leerlos y `undefined` si no se pregunta por ellos. */
  faltas?: readonly string[] | null;
  /** Los marcadores de los demás .docx (`/salidas`), por ruta; `null` si no se pudieron consultar y `undefined` si no se pregunta por ellos. */
  pendientes?: Readonly<Record<string, readonly string[]>> | null;
  /** Los .docx que el servidor no pudo abrir para buscar marcadores. */
  sinRevisar?: readonly string[];
}

function avisoPendientesDeOtros(pendientes: Readonly<Record<string, readonly string[]>>, principal: string | null): AvisoFallo | null {
  const documentos = Object.entries(pendientes)
    .filter(([ruta, marcas]) => ruta !== principal && marcas.length > 0)
    .sort(([a], [b]) => a.localeCompare(b));
  if (documentos.length === 0) return null;
  const total = documentos.reduce((n, [, marcas]) => n + marcas.length, 0);
  const nombres = documentos.map(([ruta]) => nombreLegible(ruta)).join(", ");
  return {
    clave: "faltas-otros",
    texto: `Hay ${plural(total, "dato")} por completar en ${plural(documentos.length, "documento")} (${nombres}). Están marcados como ⟦FALTA: …⟧ en cada .docx; complételos antes de firmar o enviar.`,
    detalle: documentos.flatMap(([ruta, marcas]) => marcas.map((marca) => `${nombreLegible(ruta)}: ${marca}`)),
  };
}

function avisoSinRevisar(rutas: readonly string[]): AvisoFallo | null {
  if (rutas.length === 0) return null;
  const nombres = rutas.map(nombreLegible).join(", ");
  return {
    clave: "faltas-sin-revisar",
    texto: `No se pudo comprobar si ${rutas.length === 1 ? "este documento tiene" : "estos documentos tienen"} datos por completar (${nombres}). Ábralo${rutas.length === 1 ? "" : "s"} en Word y busque los marcadores ⟦FALTA …⟧ antes de firmar o enviar.`,
  };
}

function avisoFaltas(faltas: readonly string[]): AvisoFallo | null {
  if (faltas.length === 0) return null;
  const veces = new Map<string, number>();
  for (const f of faltas) veces.set(f, (veces.get(f) ?? 0) + 1);
  return {
    clave: "faltas",
    texto: `El fallo tiene ${plural(faltas.length, "dato")} por completar. Están resaltados en amarillo en la vista previa y en el .docx; complételos en Word antes de firmar.`,
    detalle: [...veces].map(([marca, n]) => (n > 1 ? `${marca} (${n} veces)` : marca)),
  };
}

export function calcularAvisos({ citas, alertas, reglas, archivos, faltas, pendientes, sinRevisar }: EntradaAvisos): AvisosFallo {
  const descargables = archivos.filter(esDescargable);
  const hayInforme = descargables.some((r) => /^informe_verificacion\./.test(nombreArchivo(r)));
  const revise: AvisoFallo[] = [];
  const recuerde: AvisoFallo[] = [];

  const delFallo = faltas ? avisoFaltas(faltas) : null;
  if (delFallo) revise.push(delFallo);
  if (faltas === null)
    recuerde.push({
      clave: "faltas",
      texto: "Sin vista previa no se pueden listar los datos por completar: busque en el .docx los marcadores ⟦FALTA …⟧, resaltados en amarillo.",
    });

  const deOtros = pendientes ? avisoPendientesDeOtros(pendientes, rutaFallo(archivos)) : null;
  if (deOtros) revise.push(deOtros);
  const sinComprobar = avisoSinRevisar(sinRevisar ?? []);
  if (sinComprobar) revise.push(sinComprobar);
  if (pendientes === null)
    recuerde.push({
      clave: "faltas-otros",
      texto: "No se pudo comprobar si los demás documentos tienen datos por completar: busque en cada .docx los marcadores ⟦FALTA …⟧ antes de firmar o enviar.",
    });

  const textoDeCitas = citas ? textoRechazadas(citas, hayInforme) : null;
  if (textoDeCitas) revise.push({ clave: "citas", texto: textoDeCitas });
  const deAlerta = citas ? avisoCitasConAlerta(citas, hayInforme) : null;
  if (deAlerta) revise.push(deAlerta);

  const delProceso = alertasDelProceso(alertas, gruposDeReglas(reglas).length > 0);
  if (delProceso.length > 0)
    revise.push({
      clave: "alertas",
      texto: `El proceso registró ${plural(delProceso.length, "alerta")}; revíselas antes de firmar.`,
      detalle: delProceso,
    });

  if (descargables.some((r) => /^declaracion_ia\./.test(nombreArchivo(r))))
    recuerde.push({ clave: "ia", texto: "Adjunte la declaración de uso de IA que exige el Acuerdo PCSJA24-12243." });

  const nombresEn = (carpeta: string) => descargables.filter((r) => carpetaDe(r) === carpeta).sort().map(nombreLegible);
  const porRadicar = nombresEn("por_radicar");
  if (porRadicar.length > 0) recuerde.push({ clave: "radicar", texto: `Quedó por radicar: ${porRadicar.join(", ")}.` });
  const correos = nombresEn("borradores_correo");
  if (correos.length > 0)
    recuerde.push({
      clave: "correos",
      texto: `${correos.length === 1 ? "Hay un borrador de correo" : `Hay ${correos.length} borradores de correo`} para revisar y enviar: ${correos.join(", ")}.`,
    });

  return { revise, recuerde, citasVerificadas: citas ? citas.filter((c) => c.estado === "verificada").length : 0 };
}

/** El servidor da por registrada la decisión, pero faltan archivos finales en la carpeta del caso: lo informa como error. */
export const faltanSalidas = (estado: EstadoCaso | null): boolean => estado?.estado === "error" && estado.salidas_incompletas === true;

export function destinoSinFallo(caso: string, estado: EstadoCaso | null): { texto: string; destino: Destino } {
  const base = `#/segunda/${encodeURIComponent(caso)}`;
  if (!estado) {
    return {
      texto: "Todavía no existe el fallo de este caso.",
      destino: { texto: "Volver a los casos", enlace: "casos", href: "#/segunda" },
    };
  }
  if (estado.job_activo) {
    return {
      texto: "El proceso sigue en curso; el fallo se genera al terminar.",
      destino: { texto: "Ver el avance", enlace: "proceso", href: `${base}/proceso` },
    };
  }
  switch (estado.estado) {
    case "esperando_decision":
      return {
        texto: "El fallo se redacta cuando usted toma la decisión; el caso la está esperando.",
        destino: { texto: "Ir a la decisión", enlace: "decision", href: `${base}/decision` },
      };
    case "error":
      return {
        texto: estado.error
          ? estado.error.startsWith("El proceso quedó a medias")
            ? estado.error
            : `El proceso quedó a medias: ${estado.error}`
          : "El proceso quedó a medias por un error.",
        destino: { texto: "Ver el proceso", enlace: "proceso", href: `${base}/proceso` },
      };
    case "terminado":
      return {
        texto: "El caso figura como terminado, pero no se encontró el fallo entre los archivos generados.",
        destino: { texto: "Ver el proceso", enlace: "proceso", href: `${base}/proceso` },
      };
    default:
      return {
        texto: "El caso todavía no ha pasado por la redacción: primero hay que revisar los documentos e iniciarla.",
        destino: { texto: "Ir a Documentos", enlace: "documentos", href: `${base}/documentos` },
      };
  }
}
