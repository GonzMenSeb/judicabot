import type {
  Alcance,
  Causal,
  DecisionCuerpo,
  DerechoForm,
  DisposicionDerecho,
  DisposicionReparo,
  EntidadSel,
  Formulario,
  Hallazgo,
  OrdenForm,
  PayloadDecision,
  PronunciamientoForm,
  Resultado,
  Sentido,
  SustitutivaApi,
  SustitutivaForm,
  Unidad,
  Verbo,
} from "./tipos";
import { diaLocal, errorDeFecha, ETIQUETA } from "../../estado/fechas";

export const RESULTADOS: readonly (readonly [Resultado, string])[] = [
  ["CONFIRMAR", "Confirmar"],
  ["REVOCAR", "Revocar"],
  ["MODIFICAR", "Modificar"],
];

export const SUSTITUTIVAS: readonly (readonly [SustitutivaForm, string, string])[] = [
  ["AMPARAR", "Amparar", "Se conceden los derechos y se imparten órdenes."],
  ["NEGAR", "Negar el amparo", "Se niegan las pretensiones."],
  ["IMPROCEDENTE", "Declarar improcedente", "No se estudia de fondo."],
  ["CARENCIA", "Carencia actual de objeto", "Hecho superado, daño consumado o situación sobreviniente."],
];

export const CARENCIAS: readonly (readonly [SustitutivaApi, string])[] = [
  ["CARENCIA_HECHO_SUPERADO", "Hecho superado"],
  ["CARENCIA_DANO_CONSUMADO", "Daño consumado"],
  ["CARENCIA_SOBREVINIENTE", "Situación sobreviniente"],
];

export const ALCANCES: readonly (readonly [Alcance, string])[] = [
  ["TOTAL", "Toda la sentencia"],
  ["PARCIAL", "Solo un numeral o aspecto"],
];

export const SENTIDOS: readonly (readonly [Sentido, string])[] = [
  ["NEGAR", "Negar el amparo"],
  ["AMPARAR", "Amparar"],
  ["IMPROCEDENTE", "Declarar improcedente"],
];

export const CAUSALES: readonly (readonly [Causal, string])[] = [
  ["COSA_JUZGADA", "Cosa juzgada constitucional"],
  ["SUBSIDIARIEDAD", "Subsidiariedad"],
];

export const DISPOSICIONES_REPARO: readonly (readonly [DisposicionReparo, string])[] = [
  ["ACOGE", "Acoge"],
  ["DESESTIMA", "Desestima"],
  ["ACOGE_PARCIAL", "Acoge parcialmente"],
  ["REFORMULA", "Reformula"],
  ["ABSORBIDO", "Absorbido por otro reparo"],
];

export const DISPOSICIONES_DERECHO: readonly (readonly [DisposicionDerecho, string])[] = [
  ["AMPARA", "Ampara"],
  ["NIEGA", "Niega"],
  ["SIN_PRONUNCIAMIENTO", "Sin pronunciamiento"],
];

export const VERBOS: readonly Verbo[] = ["ORDENAR", "PREVENIR", "ADVERTIR"];

export const UNIDADES: readonly (readonly [Unidad, string])[] = [
  ["horas_habiles", "horas hábiles"],
  ["dias_habiles", "días hábiles"],
  ["horas", "horas"],
  ["dias", "días"],
];

export const MSG = {
  resultado: "Falta el resultado (CONFIRMAR, REVOCAR o MODIFICAR).",
  sustitutiva: "Falta la decisión sustitutiva (AMPARAR, NEGAR, ...).",
  carencia: "Falta indicar el tipo de carencia actual de objeto.",
  eje: "Falta el eje: 2 a 5 líneas con el porqué de la decisión.",
  sinOrdenes: "Si se ampara, hay que indicar al menos una orden.",
  derechosAmparar: "Al amparar, deje al menos un derecho en «Ampara» (si no hay ninguno, agréguelo en «Otro derecho»).",
  alcance: "Con un alcance parcial, complete «en cuanto…» con lo que se revoca o modifica de la sentencia.",
  ordenIncompleta: "Cada orden necesita destinatario y conducta.",
  plazo: "El plazo de cada orden debe ser mayor que cero.",
  plazoEntero: "El plazo de cada orden debe ser un número entero.",
  libreVacio: "Hay un numeral libre vacío.",
  compulsa: "La compulsa de copias necesita indicar respecto de quién.",
  decididoPorVacio: "Decidido por está vacío: en la declaración de uso de IA constará «no consta».",
  decididoPorPlaceholder: "Decidido por parece un valor de prueba: confirme que sea el nombre de quien decide.",
} as const;

/** El servidor no escribe en letras un plazo de 1.000.000 o más (`PLAZO_MAXIMO` en `models.py`). */
export const PLAZO_MAXIMO = 999_999;
export const msgPlazoMaximo = (orden: number) => `El plazo de la orden ${orden} no puede superar 999.999.`;
export const msgMismoTermino = (orden: number) =>
  `«Mismo término» de la orden ${orden}: no hay una orden anterior con plazo a la que referirse. Desmárquelo y fije un plazo propio, o revise el orden de los numerales.`;

export function conTerminoPrevio(ordenes: DecisionCuerpo["ordenes"], claves: string[]): Set<number> {
  const porClave = new Map(ordenes.map((_, i) => [`orden:${i}`, i]));
  const salida = new Set<number>();
  let conTermino = false;
  for (const clave of new Set([...claves, ...porClave.keys()])) {
    const i = porClave.get(clave);
    const o = i === undefined ? undefined : ordenes[i];
    if (i === undefined || !o) continue;
    if (conTermino) salida.add(i);
    if (o.verbo !== "ORDENAR") conTermino = false;
    else if (!o.mismo_termino) conTermino = Number.isInteger(o.plazo.n) && o.plazo.n > 0 && o.plazo.n <= PLAZO_MAXIMO;
  }
  return salida;
}

const DECIDIDO_POR_PLACEHOLDERS = new Set(["john doe", "prueba", "caso sintetico"]);
const TILDES: Record<string, string> = { á: "a", é: "e", í: "i", ó: "o", ú: "u", ü: "u" };

export function esPlaceholderDecididoPor(nombre: string): boolean {
  const normal = nombre
    .toLowerCase()
    .replace(/[áéíóúü]/g, (c) => TILDES[c] ?? c)
    .replace(/[\s_-]+/g, " ")
    .trim();
  return DECIDIDO_POR_PLACEHOLDERS.has(normal);
}

export function limpiarTexto(texto: string): string {
  return texto.replace(/\u258E/g, " ").replace(/\s+/g, " ").trim();
}

export const admiteAmpliado = (f: Formulario): boolean => f.resultado === "REVOCAR" || f.resultado === "MODIFICAR";

export interface ParteDelCaso {
  nombre: string;
  rol: "Accionada" | "Vinculada";
}

/** Las partes del caso que ofrece «Frente a»: accionadas y vinculadas, sin repetir. */
export function partesDelCaso(payload: PayloadDecision | null): ParteDelCaso[] {
  const vistas = new Set<string>();
  const partes: ParteDelCaso[] = [];
  for (const [lista, rol] of [[payload?.accionadas, "Accionada"], [payload?.vinculadas, "Vinculada"]] as const) {
    for (const nombre of lista ?? []) {
      const limpio = limpiarTexto(nombre);
      if (!limpio || vistas.has(limpio.toLowerCase())) continue;
      vistas.add(limpio.toLowerCase());
      partes.push({ nombre: limpio, rol });
    }
  }
  return partes;
}

/** Marca o desmarca una entidad (por su nombre en el caso). */
export const alternarEntidad = (lista: EntidadSel[], nombre: string): EntidadSel[] =>
  lista.some((e) => e.nombre === nombre) ? lista.filter((e) => e.nombre !== nombre) : [...lista, { nombre, texto: "" }];

export function agregarEntidad(lista: EntidadSel[], nombre: string): EntidadSel[] {
  const limpio = limpiarTexto(nombre);
  return !limpio || lista.some((e) => e.nombre.toLowerCase() === limpio.toLowerCase()) ? lista : [...lista, { nombre: limpio, texto: "" }];
}

export const corregirEntidad = (lista: EntidadSel[], nombre: string, texto: string): EntidadSel[] =>
  lista.map((e) => (e.nombre === nombre ? { ...e, texto } : e));

/** Cómo viaja la entidad: lo que el juez corrigió o, si no, el nombre del caso (el servidor le antepone «el» o «la»). */
const entidadEnviada = (e: EntidadSel): string => limpiarTexto(e.texto) || e.nombre;

export function agregarPronunciamiento(f: Formulario): Formulario {
  const nuevo: PronunciamientoForm = { id: f.siguienteId, sentido: "NEGAR", frente: [] };
  return { ...f, pronunciamientos: [...f.pronunciamientos, nuevo], siguienteId: f.siguienteId + 1 };
}

export const editarPronunciamiento = (f: Formulario, id: number, parche: Partial<PronunciamientoForm>): Formulario => ({
  ...f,
  pronunciamientos: f.pronunciamientos.map((p) => (p.id === id ? { ...p, ...parche } : p)),
});

const ORDINALES = ["PRIMERO", "SEGUNDO", "TERCERO", "CUARTO", "QUINTO", "SEXTO", "SÉPTIMO", "OCTAVO", "NOVENO"];
const DECENAS = ["", "DÉCIMO", "VIGÉSIMO", "TRIGÉSIMO"];

export function ordinal(i: number): string {
  if (i < 10) return ORDINALES[i - 1] ?? `NUMERAL ${i}`;
  if (i >= 40) return `NUMERAL ${i}`;
  const decena = DECENAS[Math.floor(i / 10)] ?? "";
  return i % 10 === 0 ? decena : `${decena} ${ORDINALES[(i % 10) - 1]}`;
}

export const lineas = (texto: string): string[] =>
  texto
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

export function fechaLarga(iso: string): string {
  const fecha = diaLocal(iso);
  return fecha ? fecha.toLocaleDateString("es-CO", { day: "numeric", month: "long", year: "numeric" }) : iso;
}

export function ordenNueva(id: number): OrdenForm {
  return {
    id,
    verbo: "ORDENAR",
    destinatario: "",
    conducta: "",
    n: "48",
    unidad: "horas_habiles",
    via: true,
    condicion: "",
    mismo: false,
  };
}

/** La disposición con la que se propone un reparo: al confirmar la impugnación no prospera; en cualquier otro caso se acoge. */
export const disposicionDeReparo = (resultado: Formulario["resultado"]): DisposicionReparo => (resultado === "CONFIRMAR" ? "DESESTIMA" : "ACOGE");

/**
 * Cambia el resultado y, con él, la disposición de los reparos que el juez no ha elegido (los que siguen en la propuesta del
 * resultado anterior): confirmar no puede dejar «el reparo prospera» por una elección que nadie hizo.
 */
export function elegirResultado(f: Formulario, resultado: Resultado): Formulario {
  const anterior = disposicionDeReparo(f.resultado);
  const nueva = disposicionDeReparo(resultado);
  const reparos = f.reparos.map((r) => (!r.tocada && r.disposicion === anterior ? { ...r, disposicion: nueva } : r));
  return { ...f, resultado, reparos };
}

export function derechoExtraido(id: number, nombre: string, disposicion: DisposicionDerecho = "AMPARA"): DerechoForm {
  return { id, nombre, disposicion, propio: false };
}

/** La disposición con la que nace un derecho nuevo: bajo «Negar el amparo» se niega; en cualquier otro caso se ampara. */
const disposicionInicial = (f: Formulario): DisposicionDerecho => (sustitutivaEfectiva(f) === "NEGAR" ? "NIEGA" : "AMPARA");

export function formularioInicial(payload: PayloadDecision | null, juez: string): Formulario {
  const extraidos = payload?.derechos_invocados ?? [];
  const derechos = extraidos.map((nombre, i) => derechoExtraido(i + 1, nombre));
  return {
    resultado: "",
    sustitutiva: "",
    causal: "",
    eje: "",
    decididoPor: esPlaceholderDecididoPor(juez) ? "" : juez,
    reparos: (payload?.reparos ?? []).map((r) => ({ id: r.id, disposicion: "ACOGE", nota: "" })),
    derechos,
    derechosBase: [...extraidos],
    ordenes: [],
    desvincular: "",
    prevenir: "",
    compulsa: false,
    organo: "",
    respectoDe: "",
    hechosRef: "",
    alcance: "TOTAL",
    numeral: "",
    enCuanto: "",
    frente: [],
    pronunciamientos: [],
    confirmaResto: false,
    puntos: "",
    notificar: true,
    remitir: true,
    generarFormato: true,
    fechaFallo: "",
    fechaOficio: "",
    etiqueta: "",
    libres: [],
    orden: [],
    reordenado: false,
    siguienteId: derechos.length + 1,
  };
}

export function sustitutivaEfectiva(f: Formulario): SustitutivaForm {
  return f.resultado === "CONFIRMAR" ? "" : f.sustitutiva;
}

const esApi = (s: SustitutivaForm): s is SustitutivaApi => s !== "" && s !== "CARENCIA";

const ordenEnBlanco = (o: OrdenForm) => !o.destinatario.trim() && !o.conducta.trim();

export const admiteOrdenes = (f: Formulario): boolean => sustitutivaEfectiva(f) !== "";

const sentidosAdicionales = (f: Formulario): Sentido[] => (admiteAmpliado(f) ? f.pronunciamientos.map((p) => p.sentido) : []);

/** Los derechos se piden al amparar o negar, también en un pronunciamiento adicional. */
export function usaDerechos(f: Formulario): boolean {
  const s = sustitutivaEfectiva(f);
  return s === "AMPARAR" || s === "NEGAR" || sentidosAdicionales(f).some((x) => x === "AMPARAR" || x === "NEGAR");
}

/** Al negar, los derechos pasan a «Niega»; al volver a amparar sin ninguno en «Ampara», regresan a «Ampara» (un amparo parcial armado
 *  se conserva). Los «Sin pronunciamiento» no se tocan. */
function derechosAl(derechos: DerechoForm[], s: SustitutivaForm): DerechoForm[] {
  const cambiar = (de: DisposicionDerecho, a: DisposicionDerecho) => derechos.map((d) => (d.disposicion === de ? { ...d, disposicion: a } : d));
  if (s === "NEGAR") return cambiar("AMPARA", "NIEGA");
  if (s === "AMPARAR" && !derechos.some((d) => d.disposicion === "AMPARA")) return cambiar("NIEGA", "AMPARA");
  return derechos;
}

export function elegirSustitutiva(f: Formulario, s: SustitutivaForm): Formulario {
  const siguiente: Formulario = { ...f, sustitutiva: s, causal: s === "IMPROCEDENTE" ? f.causal : "", derechos: derechosAl(f.derechos, s) };
  if (s === "AMPARAR" && f.ordenes.length === 0) {
    return { ...siguiente, ordenes: [ordenNueva(f.siguienteId)], siguienteId: f.siguienteId + 1 };
  }
  if (s !== "AMPARAR" && f.sustitutiva === "AMPARAR") {
    return { ...siguiente, ordenes: f.ordenes.filter((o) => !ordenEnBlanco(o)) };
  }
  return siguiente;
}

export function agregarOrden(f: Formulario): Formulario {
  return { ...f, ordenes: [...f.ordenes, ordenNueva(f.siguienteId)], siguienteId: f.siguienteId + 1 };
}

export function agregarLibre(f: Formulario): Formulario {
  return { ...f, libres: [...f.libres, { id: f.siguienteId, texto: "" }], siguienteId: f.siguienteId + 1 };
}

export function agregarDerecho(f: Formulario, nombre: string): Formulario {
  const limpio = nombre.trim();
  if (!limpio) return f;
  const derechos = [...f.derechos, { id: f.siguienteId, nombre: limpio, disposicion: disposicionInicial(f), propio: true }];
  return { ...f, derechos, siguienteId: f.siguienteId + 1 };
}

export function clavesVigentes(f: Formulario): string[] {
  const k = ["resultado"];
  if (f.resultado && f.resultado !== "CONFIRMAR") k.push("sustitutiva");
  if (sustitutivaEfectiva(f) === "AMPARAR" && f.derechos.some((d) => d.disposicion === "NIEGA")) k.push("negacion");
  if (admiteAmpliado(f)) f.pronunciamientos.forEach((p) => k.push(`pronunciamiento#${p.id}`));
  if (admiteOrdenes(f)) f.ordenes.forEach((o) => k.push(`orden#${o.id}`));
  if (lineas(f.prevenir).length) k.push("prevenir");
  if (lineas(f.desvincular).length) k.push("desvincular");
  if (f.compulsa) k.push("compulsa");
  f.libres.forEach((l) => k.push(`libre#${l.id}`));
  if (admiteAmpliado(f) && (f.confirmaResto || lineas(f.puntos).length)) k.push("confirmacion");
  if (f.notificar) k.push("notificar");
  if (f.remitir) k.push("remitir");
  return k;
}

export function clavesOrdenadas(f: Formulario): string[] {
  const vigentes = clavesVigentes(f);
  if (!f.reordenado) return vigentes;
  return [...f.orden.filter((k) => vigentes.includes(k)), ...vigentes.filter((k) => !f.orden.includes(k))];
}

function indiceDe(lista: { id: number }[], id: string): number {
  return lista.findIndex((x) => x.id === Number(id));
}

export function aClaveApi(f: Formulario, interna: string): string {
  const [tipo = "", id = ""] = interna.split("#");
  if (tipo === "orden") return `orden:${indiceDe(f.ordenes, id)}`;
  if (tipo === "libre") return `libre:${indiceDe(f.libres, id)}`;
  if (tipo === "pronunciamiento") return `pronunciamiento:${indiceDe(f.pronunciamientos, id)}`;
  return interna;
}

export function aClaveInterna(f: Formulario, api: string): string | null {
  const [tipo = "", i = ""] = api.split(":");
  const lista = tipo === "orden" ? f.ordenes : tipo === "libre" ? f.libres : tipo === "pronunciamiento" ? f.pronunciamientos : null;
  if (!lista) return api;
  const item = lista[Number(i)];
  return item ? `${tipo}#${item.id}` : null;
}

export function moverClave(f: Formulario, interna: string, destino: string | number): Formulario {
  const claves = clavesOrdenadas(f);
  const desde = claves.indexOf(interna);
  const hasta = typeof destino === "number" ? desde + destino : claves.indexOf(destino);
  if (desde < 0 || hasta < 0 || hasta >= claves.length || hasta === desde) return f;
  const nuevas = [...claves];
  nuevas.splice(desde, 1);
  nuevas.splice(hasta, 0, interna);
  return { ...f, orden: nuevas, reordenado: true };
}

/** El plazo que viaja. Si la orden no lo usa (PREVENIR, ADVERTIR o «mismo término») va entero: el servidor no lo valida
 *  en ese caso, pero el modelo rechazaría un decimal («La decisión no tiene el formato esperado.»). */
export function plazoEnviado(o: OrdenForm, mismo: boolean): number {
  const n = Number(o.n) || 0;
  return o.verbo === "ORDENAR" && !mismo ? n : Math.trunc(n);
}

export function aDecision(f: Formulario): DecisionCuerpo {
  const sustitutiva = sustitutivaEfectiva(f);
  const respecto = f.respectoDe.trim();
  const organo = f.organo.trim();
  const ampliado = admiteAmpliado(f);
  const frente = ampliado ? f.frente.map(entidadEnviada) : [];
  const puntos = ampliado ? lineas(f.puntos).map(limpiarTexto) : [];
  return {
    accion: "decidir",
    resultado: f.resultado || null,
    ...(ampliado && f.alcance === "PARCIAL" ? { alcance: { tipo: "PARCIAL" as const, numeral: limpiarTexto(f.numeral), en_cuanto: limpiarTexto(f.enCuanto) } } : {}),
    sustitutiva: esApi(sustitutiva) ? sustitutiva : null,
    causal: sustitutiva === "IMPROCEDENTE" && f.causal ? f.causal : null,
    ...(frente.length ? { frente_a: frente } : {}),
    ...(ampliado && f.pronunciamientos.length
      ? { pronunciamientos: f.pronunciamientos.map((p) => ({ sentido: p.sentido, frente_a: p.frente.map(entidadEnviada) })) }
      : {}),
    ...(ampliado && (f.confirmaResto || puntos.length) ? { confirmacion: { en_lo_demas: f.confirmaResto, puntos } } : {}),
    eje: limpiarTexto(f.eje),
    por_reparo: f.reparos.map((r) => ({ reparo_id: r.id, disposicion: r.disposicion, nota: limpiarTexto(r.nota) })),
    derechos: usaDerechos(f) ? f.derechos.filter((d) => d.nombre.trim()).map((d) => ({ derecho: d.nombre.trim(), disposicion: d.disposicion })) : [],
    ordenes: admiteOrdenes(f)
      ? f.ordenes.map((o) => ({
          mismo_termino: o.mismo,
          verbo: o.verbo,
          destinatario: o.destinatario.trim(),
          via_representante: o.via,
          conducta: limpiarTexto(o.conducta),
          plazo: { n: plazoEnviado(o, o.mismo), unidad: o.unidad },
          condicion: o.condicion.trim(),
        }))
      : [],
    desvincular: lineas(f.desvincular),
    prevenir: lineas(f.prevenir),
    compulsa: f.compulsa
      ? { respecto_de: respecto, hechos_ref: f.hechosRef.trim(), ...(organo ? { organo } : {}) }
      : null,
    numerales: { notificar: f.notificar, remitir_corte: f.remitir },
    decidido_por: f.decididoPor.trim(),
    generar_formato: f.generarFormato,
    fecha_fallo: f.fechaFallo || null,
    fecha_oficio: f.fechaOficio || null,
    etiqueta_encabezado: f.etiqueta.trim(),
    numerales_libres: f.libres.map((l) => limpiarTexto(l.texto)),
    orden_numerales: f.reordenado ? clavesOrdenadas(f).map((k) => aClaveApi(f, k)) : [],
  };
}

export function validar(d: DecisionCuerpo): Hallazgo[] {
  const e: Hallazgo[] = [];
  if (!d.resultado) e.push({ campo: "resultado", mensaje: MSG.resultado });
  if (!d.sustitutiva && d.resultado !== "CONFIRMAR") e.push({ campo: "sustitutiva", mensaje: MSG.sustitutiva });
  if (!d.eje) e.push({ campo: "eje", mensaje: MSG.eje });
  if (d.alcance && !d.alcance.en_cuanto) e.push({ campo: "alcance.en_cuanto", mensaje: MSG.alcance });
  const ampara = d.sustitutiva === "AMPARAR" || Boolean(d.pronunciamientos?.some((p) => p.sentido === "AMPARAR"));
  if (ampara && !d.ordenes.length) e.push({ campo: "ordenes", mensaje: MSG.sinOrdenes });
  if (ampara && !d.derechos.some((x) => x.disposicion === "AMPARA")) e.push({ campo: "derechos", mensaje: MSG.derechosAmparar });
  const terminos = conTerminoPrevio(d.ordenes, d.orden_numerales);
  d.ordenes.forEach((o, i) => {
    if (!o.destinatario) e.push({ campo: `ordenes.${i}.destinatario`, mensaje: MSG.ordenIncompleta });
    if (!o.conducta) e.push({ campo: `ordenes.${i}.conducta`, mensaje: MSG.ordenIncompleta });
    if (o.verbo === "ORDENAR" && o.mismo_termino && !terminos.has(i)) e.push({ campo: `ordenes.${i}.mismo_termino`, mensaje: msgMismoTermino(i + 1) });
    if (o.verbo === "ORDENAR" && !o.mismo_termino) {
      const n = o.plazo.n;
      if (!Number.isInteger(n)) e.push({ campo: `ordenes.${i}.plazo.n`, mensaje: MSG.plazoEntero });
      else if (n <= 0) e.push({ campo: `ordenes.${i}.plazo.n`, mensaje: MSG.plazo });
      else if (n > PLAZO_MAXIMO) e.push({ campo: `ordenes.${i}.plazo.n`, mensaje: msgPlazoMaximo(i + 1) });
    }
  });
  d.numerales_libres.forEach((t, i) => {
    if (!t) e.push({ campo: `numerales_libres.${i}`, mensaje: MSG.libreVacio });
  });
  if (d.compulsa && !d.compulsa.respecto_de) e.push({ campo: "compulsa.respecto_de", mensaje: MSG.compulsa });
  for (const [campo, valor, etiqueta] of [
    ["fecha_fallo", d.fecha_fallo, ETIQUETA.fallo],
    ["fecha_oficio", d.fecha_oficio, ETIQUETA.oficio],
  ] as const) {
    const motivo = valor ? errorDeFecha(valor, etiqueta) : null;
    if (motivo) e.push({ campo, mensaje: motivo });
  }
  return e;
}

export function hallazgosLocales(f: Formulario): Hallazgo[] {
  const hallazgos = validar(aDecision(f));
  if (f.sustitutiva === "CARENCIA" && f.resultado && f.resultado !== "CONFIRMAR") {
    return hallazgos.map((h) => (h.campo === "sustitutiva" ? { ...h, mensaje: MSG.carencia } : h));
  }
  return hallazgos;
}

export function advertenciasLocales(f: Formulario): Hallazgo[] {
  const nombre = f.decididoPor.trim();
  if (!nombre) return [{ campo: "decidido_por", mensaje: MSG.decididoPorVacio }];
  if (esPlaceholderDecididoPor(nombre)) return [{ campo: "decidido_por", mensaje: MSG.decididoPorPlaceholder }];
  return [];
}

/** Los `{campo, mensaje}` de un 422 de la compuerta (`detail.errores`); `null` si el detalle no los trae. */
export function leerHallazgos(detalle: unknown): Hallazgo[] | null {
  if (typeof detalle !== "object" || detalle === null || !("errores" in detalle) || !Array.isArray(detalle.errores)) return null;
  const hallazgos: Hallazgo[] = [];
  for (const e of detalle.errores as unknown[]) {
    if (typeof e !== "object" || e === null) continue;
    if (!("campo" in e) || typeof e.campo !== "string" || !("mensaje" in e) || typeof e.mensaje !== "string") continue;
    hallazgos.push({ campo: e.campo, mensaje: e.mensaje });
  }
  return hallazgos.length ? hallazgos : null;
}

export function combinar(locales: Hallazgo[], servidor: Hallazgo[]): Hallazgo[] {
  const campos = new Set(locales.map((h) => h.campo));
  const vistos = new Set<string>();
  return [...locales, ...servidor.filter((h) => !campos.has(h.campo))].filter((h) => {
    const clave = `${h.campo}|${h.mensaje}`;
    if (vistos.has(clave)) return false;
    vistos.add(clave);
    return true;
  });
}

export function resumenCorto(h: Hallazgo): string {
  const { campo, mensaje } = h;
  if (campo === "resultado") return "el resultado";
  if (campo === "sustitutiva") return mensaje === MSG.carencia ? "el tipo de carencia" : "la decisión sustitutiva";
  if (campo === "eje") return "el porqué";
  if (campo === "alcance.en_cuanto") return "en cuanto a qué se revoca o modifica";
  if (campo === "ordenes") return "al menos una orden";
  if (campo === "derechos") return "al menos un derecho en «Ampara»";
  if (/^ordenes\.\d+\.(destinatario|conducta)$/.test(campo)) return "destinatario y conducta en cada orden";
  if (/^ordenes\.\d+\.plazo/.test(campo)) return "el plazo de cada orden";
  if (/^ordenes\.\d+\.mismo_termino$/.test(campo)) return "corregir «Mismo término» (no hay una orden anterior con plazo)";
  if (campo === "compulsa.respecto_de") return "respecto de quién se compulsa";
  if (campo === "fecha_fallo") return "una fecha del fallo válida";
  if (campo === "fecha_oficio") return "una fecha del oficio válida";
  if (campo.startsWith("numerales_libres.")) return "el texto de un numeral libre";
  return mensaje.replace(/\.$/, "");
}

export function idDeCampo(f: Formulario, campo: string): string | null {
  const orden = /^ordenes\.(\d+)\.(destinatario|conducta|plazo|mismo)/.exec(campo);
  if (orden) {
    const o = f.ordenes[Number(orden[1])];
    return o ? `dec-orden-${o.id}-${orden[2]}` : null;
  }
  const libre = /^numerales_libres\.(\d+)$/.exec(campo);
  if (libre) {
    const l = f.libres[Number(libre[1])];
    return l ? `dec-libre-${l.id}` : null;
  }
  if (campo === "derechos") {
    const primero = f.derechos[0];
    return primero ? `dec-derecho-${primero.id}-disposicion` : "dec-derecho-nuevo";
  }
  const simples: Record<string, string> = {
    resultado: "dec-resultado",
    sustitutiva: "dec-sustitutiva",
    eje: "dec-eje",
    decidido_por: "dec-por",
    fecha_fallo: "dec-fecha-fallo",
    fecha_oficio: "dec-fecha-oficio",
    etiqueta_encabezado: "dec-etiqueta",
    "alcance.en_cuanto": "dec-alcance-cuanto",
    ordenes: "dec-agregar-orden",
    "compulsa.respecto_de": "dec-compulsa-respecto",
    compulsa: "dec-compulsa-respecto",
    "compulsa.organo": "dec-compulsa-organo",
    "compulsa.hechos_ref": "dec-compulsa-hechos",
  };
  return simples[campo] ?? null;
}

export function sanear(crudo: unknown, payload: PayloadDecision | null, reiniciarReparos = false): Formulario | null {
  if (typeof crudo !== "object" || crudo === null) return null;
  const f = crudo as Formulario;
  const listas = [f.reparos, f.derechos, f.ordenes, f.libres, f.orden];
  if (!listas.every(Array.isArray) || typeof f.eje !== "string" || typeof f.siguienteId !== "number") return null;
  const reparos = (payload?.reparos ?? []).map(
    (r) => (!reiniciarReparos ? f.reparos.find((x) => x.id === r.id) : undefined) ?? { id: r.id, disposicion: disposicionDeReparo(f.resultado), nota: "" },
  );
  const causal = CAUSALES.some(([c]) => c === f.causal) ? f.causal : "";
  const inicial = formularioInicial(null, "");
  const ampliado = {
    alcance: f.alcance === "PARCIAL" ? f.alcance : inicial.alcance,
    numeral: typeof f.numeral === "string" ? f.numeral : inicial.numeral,
    enCuanto: typeof f.enCuanto === "string" ? f.enCuanto : inicial.enCuanto,
    frente: entidadesGuardadas(f.frente),
    pronunciamientos: pronunciamientosGuardados(f.pronunciamientos),
    confirmaResto: f.confirmaResto === true,
    puntos: typeof f.puntos === "string" ? f.puntos : inicial.puntos,
  };
  return { ...f, ...ampliado, causal, reparos, ...reconciliarDerechos(f, payload) };
}

/** Un borrador guardado antes de existir estos campos no los trae; uno dañado no hace perder el resto del formulario. */
function entidadesGuardadas(crudo: unknown): EntidadSel[] {
  if (!Array.isArray(crudo)) return [];
  return crudo.filter((e): e is EntidadSel => typeof e?.nombre === "string" && typeof e?.texto === "string");
}

function pronunciamientosGuardados(crudo: unknown): PronunciamientoForm[] {
  if (!Array.isArray(crudo)) return [];
  return crudo
    .filter((p) => typeof p?.id === "number" && SENTIDOS.some(([s]) => s === p.sentido))
    .map((p) => ({ id: p.id, sentido: p.sentido, frente: entidadesGuardadas(p.frente) }));
}

const normal = (s: string) => s.trim().replace(/\s+/g, " ").toLowerCase();

/**
 * Si la extracción de derechos cambió respecto de la que usó el borrador (`derechosBase`), rearma el bloque de
 * derechos extraídos en el orden de la extracción nueva. Conserva la disposición y el nombre corregido de los que
 * siguen vigentes y deja al final los que agregó el juez. Los extraídos del formulario quedan siempre alineados
 * posición a posición con `derechosBase`.
 */
export function reconciliarDerechos(f: Formulario, payload: PayloadDecision | null): Partial<Formulario> {
  const base = f.derechosBase;
  if (!payload || !Array.isArray(base) || !base.every((b) => typeof b === "string")) return {};
  const nuevos = payload.derechos_invocados ?? [];
  if (base.length === nuevos.length && base.every((b, i) => normal(b) === normal(nuevos[i] ?? ""))) return {};
  const extraidos = f.derechos.filter((d) => !d.propio);
  if (extraidos.length !== base.length) return {}; // no se puede alinear con la base: se deja como está
  // El k-ésimo derecho extraído guardado nació de base[k] (aunque el juez le haya cambiado el nombre).
  const guardados = new Map<string, DerechoForm[]>();
  extraidos.forEach((d, k) => {
    const clave = normal(base[k] ?? "");
    guardados.set(clave, [...(guardados.get(clave) ?? []), d]);
  });
  const propios = f.derechos.filter((d) => d.propio);
  let id = f.siguienteId;
  const derechos = nuevos.map((nombre): DerechoForm => {
    const clave = normal(nombre);
    const guardado = guardados.get(clave)?.shift();
    if (guardado) return guardado; // sigue vigente: conserva disposición y nombre corregido
    const i = propios.findIndex((d) => normal(d.nombre) === clave);
    const [igual] = i >= 0 ? propios.splice(i, 1) : [];
    if (igual) return { ...igual, propio: false }; // el juez ya lo había agregado: no se duplica
    return derechoExtraido(id++, nombre, disposicionInicial(f));
  });
  return { derechos: [...derechos, ...propios], derechosBase: [...nuevos], siguienteId: id };
}
