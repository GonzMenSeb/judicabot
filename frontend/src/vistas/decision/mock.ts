import type { MockRuta } from "../../api/mock";
import type { DecisionVistaRespuesta, NumeralVista } from "../../api/contrato";
import type { DecisionCuerpo, PayloadDecision } from "./tipos";

const CASO = "quintero-bedoya";

const payload: PayloadDecision = {
  previo_sha256: "0".repeat(64),
  punto_decision: "punto-sintetico",
  reparos: [
    { id: "R1", sintesis: "El a quo no valoró la orden médica vigente que prescribe el tratamiento." },
    { id: "R2", sintesis: "Se desconoció el carácter fundamental del derecho a la salud de una persona con enfermedad crónica." },
  ],
  decision_a_quo: "Declaró improcedente la acción de tutela",
  impugnante: "Marta Inés Quintero Bedoya",
  impugnante_rol: "accionante",
  impugnantes: [],
  derechos_invocados: ["salud", "mínimo vital"],
  accionadas: ["Nueva EPS S.A."],
  vinculadas: ["Secretaría de Salud de Medellín"],
  pruebas_nuevas_2a: [],
  fecha_hoy: "2026-11-03",
  errores: [],
};

const falta = (nombre: string) => `⟦FALTA: ${nombre}⟧`;
const ARTICULO = /^(el|la|los|las)\s+/i;
const conArticulo = (d: string) => (ARTICULO.test(d) ? d : d === "salud" ? "la salud" : `el ${d}`);
const sinArticulo = (d: string) => d.replace(ARTICULO, "");
const UNIDADES: Record<string, string> = { horas_habiles: "horas hábiles", dias_habiles: "días hábiles", horas: "horas", dias: "días" };

const ENCABEZADO_RESULTADO: Record<string, string> = { CONFIRMAR: "CONFIRMA", REVOCAR: "REVOCA", MODIFICAR: "MODIFICA" };
const ENCABEZADO_SUSTITUTIVA: Record<string, string> = {
  AMPARAR: "",
  NEGAR: "NIEGA",
  IMPROCEDENTE: "DECLARA IMPROCEDENTE",
  CARENCIA_HECHO_SUPERADO: "DECLARA HECHO SUPERADO",
  CARENCIA_DANO_CONSUMADO: "DECLARA DAÑO CONSUMADO",
  CARENCIA_SOBREVINIENTE: "DECLARA SITUACIÓN SOBREVINIENTE",
};
const ENCABEZADO_CAUSAL: Record<string, string> = { COSA_JUZGADA: "POR COSA JUZGADA", SUBSIDIARIEDAD: "POR SUBSIDIARIEDAD" };
const MOTIVO_CAUSAL: Record<string, string> = {
  COSA_JUZGADA: "por configurarse el fenómeno de la cosa juzgada constitucional.",
  SUBSIDIARIEDAD: "por no cumplirse el requisito de subsidiariedad.",
};
const PLACEHOLDERS_DECIDIDO_POR = new Set(["john doe", "prueba", "caso sintetico"]);

function encabezadoDe(d: DecisionCuerpo): string {
  if (d.etiqueta_encabezado.trim()) return d.etiqueta_encabezado.trim();
  if (!d.resultado) return falta("decisión");
  const base = ENCABEZADO_RESULTADO[d.resultado] ?? "";
  if (d.resultado !== "CONFIRMAR" && (d.alcance || d.frente_a?.length || d.pronunciamientos?.length || d.confirmacion)) {
    return d.alcance && d.resultado === "REVOCAR" ? `${base} PARCIALMENTE` : base;
  }
  if (d.resultado === "CONFIRMAR" || !d.sustitutiva) return base;
  let extra = ENCABEZADO_SUSTITUTIVA[d.sustitutiva] ?? "";
  if (d.sustitutiva === "IMPROCEDENTE" && d.causal) extra = `${extra} ${ENCABEZADO_CAUSAL[d.causal] ?? ""}`.trim();
  return extra ? `${base} Y ${extra}` : base;
}

function advertenciasDe(d: DecisionCuerpo): DecisionVistaRespuesta["advertencias"] {
  const nombre = d.decidido_por.trim();
  if (!nombre) return [{ campo: "decidido_por", mensaje: "Decidido por está vacío: en la declaración de uso de IA constará «no consta»." }];
  const normal = nombre.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[\s_-]+/g, " ").trim();
  return PLACEHOLDERS_DECIDIDO_POR.has(normal)
    ? [{ campo: "decidido_por", mensaje: "Decidido por parece un valor de prueba: confirme que sea el nombre de quien decide." }]
    : [];
}

function hoyISO(): string {
  const ahora = new Date();
  return `${ahora.getFullYear()}-${String(ahora.getMonth() + 1).padStart(2, "0")}-${String(ahora.getDate()).padStart(2, "0")}`;
}

function numeralesDe(d: DecisionCuerpo): NumeralVista[] {
  const por = new Map<string, NumeralVista>();
  const resultado = d.alcance && d.resultado === "REVOCAR" ? "REVOCAR PARCIALMENTE" : (d.resultado ?? falta("resultado"));
  const sentencia = "la sentencia proferida el veintiocho (28) de septiembre de dos mil veintiséis (2026) por el Juzgado Noveno Penal Municipal con Función de Control de Garantías de Medellín";
  if (d.alcance) {
    por.set("resultado", {
      clave: "resultado",
      texto: `${resultado} ${d.alcance.numeral ? `el numeral ${d.alcance.numeral} de ` : ""}${sentencia}, exclusivamente en cuanto ${d.alcance.en_cuanto || falta("alcance de la revocación")}, de conformidad con lo expuesto en la parte motiva de este proveído.`,
      negritas: [resultado],
    });
  } else por.set("resultado", {
    clave: "resultado",
    texto: `${resultado} la sentencia proferida el veintiocho (28) de septiembre de dos mil veintiséis (2026) por el Juzgado Noveno Penal Municipal con Función de Control de Garantías de Medellín, que declaró improcedente la acción de tutela, de conformidad con lo expuesto en la parte motiva de este proveído.`,
    negritas: [resultado],
  });
  if (d.resultado !== "CONFIRMAR") {
    const amparados = d.derechos.filter((x) => x.disposicion === "AMPARA").map((x) => conArticulo(x.derecho));
    const lista = amparados.length ? amparados.join(" y ") : falta("derechos");
    const textos: Record<string, [string, string]> = {
      AMPARAR: ["AMPARAR", `AMPARAR los derechos fundamentales a ${lista} de MARTA INÉS QUINTERO BEDOYA.`],
      NEGAR: ["NEGAR", "NEGAR el amparo solicitado por MARTA INÉS QUINTERO BEDOYA, por las razones expuestas en la parte motiva."],
      IMPROCEDENTE: ["DECLARAR IMPROCEDENTE", `DECLARAR IMPROCEDENTE la acción de tutela promovida por MARTA INÉS QUINTERO BEDOYA, ${(d.causal && MOTIVO_CAUSAL[d.causal]) || "por las razones expuestas en la parte motiva."}`],
    };
    const [negrita, texto] = (d.sustitutiva && textos[d.sustitutiva]) || [
      d.sustitutiva ? "DECLARAR LA CARENCIA ACTUAL DE OBJETO" : "",
      d.sustitutiva
        ? "DECLARAR LA CARENCIA ACTUAL DE OBJETO en la acción de tutela promovida por MARTA INÉS QUINTERO BEDOYA, por las razones expuestas en la parte motiva."
        : falta("decisión sustitutiva"),
    ];
    por.set("sustitutiva", { clave: "sustitutiva", texto, negritas: negrita ? [negrita] : [] });
  }
  (d.pronunciamientos ?? []).forEach((p, i) => {
    const frente = p.frente_a.length ? ` frente a ${p.frente_a.join(" y ")}` : "";
    const verbo = { NEGAR: "NEGAR el amparo solicitado por", IMPROCEDENTE: "DECLARAR IMPROCEDENTE la acción de tutela promovida por", AMPARAR: "AMPARAR los derechos fundamentales de" }[p.sentido];
    por.set(`pronunciamiento:${i}`, { clave: `pronunciamiento:${i}`, texto: `${verbo} MARTA INÉS QUINTERO BEDOYA${frente}, por las razones expuestas en la parte motiva.`, negritas: [verbo.split(" ").slice(0, p.sentido === "IMPROCEDENTE" ? 2 : 1).join(" ")] });
  });
  d.ordenes.forEach((o, i) => {
    const dest = o.destinatario || falta("destinatario");
    const conducta = (o.conducta || falta("conducta")).replace(/[ .:;,]+$/, "");
    const via = o.via_representante ? " a través de su representante legal y/o quien haga sus veces," : "";
    const termino = o.mismo_termino ? "dentro del mismo término" : `dentro de ${o.plazo.n} ${UNIDADES[o.plazo.unidad] ?? o.plazo.unidad} a la notificación de esta providencia`;
    por.set(`orden:${i}`, { clave: `orden:${i}`, texto: `${o.verbo} a ${dest}${via} que, ${termino}, ${conducta}.`, negritas: [o.verbo, sinArticulo(dest)] });
  });
  if (d.prevenir.length) por.set("prevenir", { clave: "prevenir", texto: `PREVENIR a ${d.prevenir.join(" y a ")} para que, en lo sucesivo, no vuelva a incurrir en las acciones u omisiones que dieron lugar a la presente acción de tutela.`, negritas: ["PREVENIR"] });
  if (d.desvincular.length) por.set("desvincular", { clave: "desvincular", texto: `DESVINCULAR de la presente acción de tutela a ${d.desvincular.join(" y a ")}, por las razones expuestas en la parte motiva de esta providencia.`, negritas: ["DESVINCULAR"] });
  if (d.compulsa) {
    const organo = d.compulsa.organo ?? "Comisión Seccional de Disciplina Judicial de Antioquia";
    por.set("compulsa", { clave: "compulsa", texto: `COMPULSAR COPIAS ante la ${organo} para que, de estimarlo pertinente, adelante las actuaciones a que haya lugar respecto de ${d.compulsa.respecto_de || falta("respecto de quién")}.`, negritas: ["COMPULSAR COPIAS"] });
  }
  d.numerales_libres.forEach((t, i) => por.set(`libre:${i}`, { clave: `libre:${i}`, texto: t || falta("texto libre"), negritas: [] }));
  if (d.confirmacion) {
    const puntos = d.confirmacion.puntos.length ? `, singularmente en lo relativo a ${d.confirmacion.puntos.join(" y ")}` : "";
    por.set("confirmacion", { clave: "confirmacion", texto: `CONFIRMAR${d.confirmacion.en_lo_demas ? " en lo demás" : ""} la providencia impugnada${puntos}, de conformidad con lo expuesto en la parte motiva de este proveído.`, negritas: ["CONFIRMAR"] });
  }
  if (d.numerales.notificar) por.set("notificar", { clave: "notificar", texto: "NOTIFICAR esta providencia a las partes por el medio más expedito, de conformidad con lo dispuesto en el artículo 30 del Decreto 2591 de 1991.", negritas: ["NOTIFICAR"] });
  if (d.numerales.remitir_corte) por.set("remitir", { clave: "remitir", texto: "REMITIR el expediente a la Honorable Corte Constitucional para su eventual revisión.", negritas: ["REMITIR"] });
  const claves = [...new Set([...d.orden_numerales, ...por.keys()])].filter((k) => por.has(k));
  return claves.map((k) => por.get(k) as NumeralVista);
}

function vistaDe(cuerpo: unknown): DecisionVistaRespuesta {
  const d = cuerpo as DecisionCuerpo;
  const faltantes: DecisionVistaRespuesta["faltantes"] = [];
  if (!d.resultado) faltantes.push({ campo: "resultado", mensaje: "Falta el resultado (CONFIRMAR, REVOCAR o MODIFICAR)." });
  if (!d.sustitutiva && d.resultado !== "CONFIRMAR") faltantes.push({ campo: "sustitutiva", mensaje: "Falta la decisión sustitutiva (AMPARAR, NEGAR, ...)." });
  if (!d.eje) faltantes.push({ campo: "eje", mensaje: "Falta el eje: 2 a 5 líneas con el porqué de la decisión." });
  if (d.sustitutiva === "AMPARAR" && !d.ordenes.length) faltantes.push({ campo: "ordenes", mensaje: "Si se ampara, hay que indicar al menos una orden." });
  d.ordenes.forEach((o, i) => {
    if (!o.destinatario) faltantes.push({ campo: `ordenes.${i}.destinatario`, mensaje: "Cada orden necesita destinatario y conducta." });
    if (!o.conducta) faltantes.push({ campo: `ordenes.${i}.conducta`, mensaje: "Cada orden necesita destinatario y conducta." });
  });
  return {
    numerales: numeralesDe(d),
    faltantes,
    errores: [...new Set(faltantes.map((f) => f.mensaje))],
    advertencias: advertenciasDe(d),
    encabezado: encabezadoDe(d),
    fecha_fallo: d.fecha_fallo || hoyISO(),
    fecha_por_defecto: !d.fecha_fallo,
  };
}

export const mocks: MockRuta[] = [
  {
    metodo: "GET",
    ruta: `/api/casos/${CASO}/estado`,
    respuesta: { ok: true, estado: "esperando_decision", payload, salidas: [], resumen: {}, error: null, job_activo: null },
  },
  {
    metodo: "GET",
    ruta: `/api/casos/${CASO}/config`,
    respuesta: { despacho: { juez: "Santiago Alejandro Cadavid Duque", cierre_fallo: "NOTIFÍQUESE Y CÚMPLASE" }, llm: { proveedor: "fake" } },
  },
  { metodo: "POST", ruta: /^\/api\/casos\/[^/]+\/decision\/vista$/, respuesta: ({ cuerpo }) => vistaDe(cuerpo) },
  { metodo: "POST", ruta: `/api/casos/${CASO}/run`, respuesta: { job_id: "job-decision-demo" } },
];
