import { describe, expect, it } from "vitest";
import type { Vista } from "../../api/contrato";
import {
  agruparSalidas,
  calcularAvisos,
  citasDeEstado,
  citasDeVista,
  destinoSinFallo,
  esVistaLegible,
  faltasDeVista,
  nombreLegible,
  partirFaltas,
  rutaFallo,
  urlSalida,
} from "./datos";
import type { EstadoCaso } from "./tipos";

const P = "02SegundaInstancia/C01Principal";
const ARCHIVOS = [
  `${P}/001ActaRepartoSegunda.pdf`,
  `${P}/002AutoAsumeSegunda202600412.docx`,
  `${P}/003FalloSegunda202600412.docx`,
  `${P}/fallo.vista.json`,
  "borradores_correo/NotificacionFalloPartes.docx",
  "por_radicar/OficioRemiteCorteConstitucional.docx",
  "trabajo/declaracion_ia.docx",
  "trabajo/informe_verificacion.docx",
  "trabajo/previo.vista.json",
  "otra/rara.docx",
];

describe("salidas", () => {
  it("encuentra el fallo principal y escapa la ruta en la URL", () => {
    expect(rutaFallo(ARCHIVOS)).toBe(`${P}/003FalloSegunda202600412.docx`);
    expect(rutaFallo([`${P}/001ActaRepartoSegunda.pdf`])).toBeNull();
    expect(urlSalida("caso uno", "a b/c#d.docx")).toBe("/api/casos/caso%20uno/salidas/a%20b/c%23d.docx");
  });

  it("da nombres legibles y cae al nombre del archivo si no conoce el patrón", () => {
    expect(nombreLegible("trabajo/declaracion_ia.docx")).toBe("Declaración de uso de IA");
    expect(nombreLegible(`${P}/004FormatoCalificacion202600412.docx`)).toBe("Formato Factor Calidad");
    expect(nombreLegible("otra/rara.docx")).toBe("rara");
    expect(nombreLegible("trabajo/informe_verificacion.docx")).toBe("Informe de verificación y pendientes");
  });

  it("agrupa por carpeta, oculta las vistas JSON y excluye el fallo principal", () => {
    const grupos = agruparSalidas(ARCHIVOS, rutaFallo(ARCHIVOS));
    expect(grupos.map((g) => g.titulo)).toEqual(["Para el expediente", "Por radicar", "Borradores de correo", "Documentos de trabajo", "otra"]);
    const todos = grupos.flatMap((g) => g.salidas.map((s) => s.archivo));
    expect(todos).not.toContain("fallo.vista.json");
    expect(todos).not.toContain("previo.vista.json");
    expect(todos).not.toContain("003FalloSegunda202600412.docx");
    expect(grupos[0]?.salidas.map((s) => s.nombre)).toEqual(["Acta de reparto de la impugnación", "Auto que asume el conocimiento"]);
  });
});

const vista = (citas: Vista["citas"], citadas: string[]): Vista => ({
  tipo: "fallo",
  sha256: "x",
  paginas: [
    {
      bloques: [
        {
          id: "b1",
          tipo: "parrafo",
          origen: "modelo",
          seccion: "s",
          segmentos: citadas.map((id) => ({ texto: `(${id})`, cita_id: id })),
        },
      ],
    },
  ],
  citas,
  indice: [],
});

const cv = (id: string, estado: Vista["citas"][number]["estado"]): Vista["citas"][number] => ({
  id,
  texto: "t",
  fuente: `fuente ${id}`,
  cobertura: null,
  estado,
  detalle: null,
});

describe("avisos", () => {
  it("cuenta solo las citas que aparecen en el texto del fallo", () => {
    const citas = citasDeVista(vista([cv("c1", "verificada"), cv("c2", "revisar"), cv("c3", "rechazada")], ["c1", "c2"]));
    expect(citas).toEqual([
      { fuente: "fuente c1", estado: "verificada" },
      { fuente: "fuente c2", estado: "revisar" },
    ]);
  });

  it("Revise separa las citas rechazadas (llevan marca) de las con alerta (no la llevan) y menciona el informe solo si existe", () => {
    const citas = citasDeEstado([
      { id: "c2", sentencia_original: "sentencia SU-508 de 2020", sentencia_norm: "SU-508 de 2020", estado: "alerta", motivos: ["Solo el 70% del texto citado aparece literalmente."] },
      { id: "c3", sentencia_original: "sentencia T-999 de 2019", estado: "rechazada" },
      { id: "c1", sentencia_original: "sentencia T-760 de 2008", estado: "ok" },
    ]);
    const con = calcularAvisos({ citas, alertas: {}, archivos: ARCHIVOS });
    expect(con.revise.map((a) => a.clave)).toEqual(["citas", "citas-alerta"]);
    expect(con.revise[0]?.texto).toBe("Quedó una cita rechazada (sentencia T-999 de 2019). El informe de verificación la detalla.");
    expect(con.revise[1]?.texto).toBe(
      "Hay una cita con alerta (SU-508 de 2020): el .docx la trae sin marca, pero no quedó verificada. Compárela con la relatoría antes de firmar. " +
        "El informe de verificación la lista en «Pendientes y valores por defecto».",
    );
    expect(con.revise[1]?.detalle).toEqual(["SU-508 de 2020: Solo el 70% del texto citado aparece literalmente."]);
    const sin = calcularAvisos({ citas, alertas: {}, archivos: [] });
    expect(sin.revise.map((a) => a.texto).join(" ")).not.toContain("informe");
  });

  it("las citas con alerta se cuentan una por una, con el motivo que dio la verificación y sin el pasaje cercano", () => {
    const motivo = [
      "Solo el 70% del texto citado aparece literalmente en la sentencia T-200/22; se exige al menos el 80%. Compárelo con la relatoría.",
      "La cita agrega «zzz10», «zzz25», que no está en la fuente.",
      "El pasaje más cercano en la sentencia T-200/22 dice textualmente: «Inmediatez persona causa subregla; incapacidad.». Si lo usa, cópielo sin ningún cambio y con al menos 25 palabras.",
    ].join("; ");
    const v = vista(
      [
        { ...cv("c1", "verificada") },
        { ...cv("c3", "revisar"), fuente: "Sentencia T-200 de 2022", detalle: motivo },
        { ...cv("c5", "revisar"), fuente: "Sentencia T-200 de 2022", detalle: null },
        cv("c6", "rechazada"),
      ],
      ["c1", "c3", "c5", "c6"],
    );
    const avisos = calcularAvisos({ citas: citasDeVista(v), alertas: {}, archivos: [] });
    const alerta = avisos.revise.find((a) => a.clave === "citas-alerta");
    expect(alerta?.texto).toContain("Hay 2 citas con alerta (Sentencia T-200 de 2022): el .docx las trae sin marca, pero no quedaron verificadas. Compárelas con la relatoría");
    expect(alerta?.detalle).toEqual([
      "Sentencia T-200 de 2022: Solo el 70% del texto citado aparece literalmente en la sentencia T-200/22; se exige al menos el 80%. Compárelo con la relatoría. La cita agrega «zzz10», «zzz25», que no está en la fuente.",
      "Sentencia T-200 de 2022: requiere revisión.",
    ]);
  });

  it("la cita con alerta que ya lleva ⟦FALTA⟧ por falta de relatoría no se anuncia como «sin marca»", () => {
    const v = vista(
      [{ ...cv("c1", "revisar"), fuente: "SU-082 de 1995", sin_relatoria: true, detalle: "No se pudo consultar la relatoría." }, { ...cv("c2", "revisar"), fuente: "T-200 de 2022", detalle: "Solo el 70%." }],
      ["c1", "c2"],
    );
    const citas = citasDeVista(v);
    expect(citas.map((c) => c.conMarca)).toEqual([true, undefined]);
    const alerta = calcularAvisos({ citas, alertas: {}, archivos: [] }).revise.find((a) => a.clave === "citas-alerta");
    expect(alerta?.texto).toContain("Hay una cita con alerta (T-200 de 2022)");
    expect(alerta?.detalle).toEqual(["T-200 de 2022: Solo el 70%."]);
    const soloMarcada = calcularAvisos({ citas: [{ fuente: "SU-082 de 1995", estado: "revisar", conMarca: true }], alertas: {}, archivos: [] });
    expect(soloMarcada.revise).toEqual([]);
    const delEstado = citasDeEstado([{ id: "c1", sentencia_original: "SU-082/95", estado: "alerta", relatoria: "inaccesible" }]);
    expect(delEstado[0]?.conMarca).toBe(true);
  });

  it("un motivo larguísimo se recorta", () => {
    const largo = "x ".repeat(400);
    const avisos = calcularAvisos({ citas: [{ fuente: "T-1", estado: "revisar", motivo: largo }], alertas: {}, archivos: [] });
    const linea = avisos.revise[0]?.detalle?.[0] ?? "";
    expect(linea.length).toBeLessThan(280);
    expect(linea.endsWith("…")).toBe(true);
  });

  it("no inventa avisos: sin citas problemáticas, sin alertas y sin archivos no hay nada", () => {
    const avisos = calcularAvisos({ citas: citasDeEstado([{ id: "c1", sentencia_original: "T-1", estado: "ok" }]), alertas: [], archivos: [] });
    expect(avisos.revise).toEqual([]);
    expect(avisos.recuerde).toEqual([]);
    expect(avisos.citasVerificadas).toBe(1);
    expect(calcularAvisos({ citas: null, alertas: undefined, archivos: [] })).toEqual({ revise: [], recuerde: [], citasVerificadas: 0 });
  });

  it("las alertas del proceso excluyen las que ya son de una cita y limpian el prefijo", () => {
    const avisos = calcularAvisos({
      citas: [],
      alertas: {
        consideraciones: ["ALERTA: La cita c2 (SU-508 de 2020) requiere revisión: x.", "ALERTA: El bloque 2 es largo.", "ALERTA: El bloque 2 es largo."],
        ingesta: ["Una página no tiene texto."],
      },
      archivos: [],
    });
    expect(avisos.revise[0]?.detalle).toEqual(["Consideraciones: El bloque 2 es largo.", "Documentos: Una página no tiene texto."]);
    expect(avisos.revise[0]?.texto).toContain("2 alertas");
  });

  it("Recuerde sale de los archivos realmente generados", () => {
    const avisos = calcularAvisos({ citas: null, alertas: null, archivos: ARCHIVOS });
    expect(avisos.recuerde.map((a) => a.clave)).toEqual(["ia", "radicar", "correos"]);
    expect(avisos.recuerde[1]?.texto).toBe("Quedó por radicar: Oficio a la Corte Constitucional.");
    expect(calcularAvisos({ citas: null, alertas: null, archivos: [`${P}/003FalloSegunda202600412.docx`] }).recuerde).toEqual([]);
  });
});

describe("destino cuando no hay fallo", () => {
  const estado = (e: Partial<EstadoCaso>): EstadoCaso => ({ estado: "revision", ...e });
  it("elige la etapa que corresponde al estado real", () => {
    expect(destinoSinFallo("c", estado({ estado: "esperando_decision" })).destino.href).toBe("#/segunda/c/decision");
    expect(destinoSinFallo("c", estado({ estado: "revision" })).destino.href).toBe("#/segunda/c/documentos");
    expect(destinoSinFallo("c", estado({ estado: "error", error: "Falló" })).destino.href).toBe("#/segunda/c/proceso");
    expect(destinoSinFallo("c", estado({ job_activo: "j1" })).destino.href).toBe("#/segunda/c/proceso");
    expect(destinoSinFallo("c", null).destino.href).toBe("#/segunda");
  });

  it("no repite el encabezado cuando el error del servidor ya empieza por «El proceso quedó a medias»", () => {
    const propio = "El proceso quedó a medias en la apertura. Intente de nuevo en unos minutos con «Continuar».";
    expect(destinoSinFallo("c", estado({ estado: "error", error: propio })).texto).toBe(propio);
    expect(destinoSinFallo("c", estado({ estado: "error", error: "Falló" })).texto).toBe("El proceso quedó a medias: Falló");
  });
});


describe("datos por completar", () => {
  const una = (texto: string): Vista => ({
    tipo: "fallo",
    sha256: "x",
    paginas: [{ bloques: [{ id: "b", tipo: "parrafo", origen: "modelo", seccion: null, segmentos: [{ texto }, { texto: "⟦FALTA: fecha⟧", negrita: true }] }] }],
    citas: [],
    indice: [],
  });

  it("parte el texto en trozos normales y marcadores completos", () => {
    expect(partirFaltas("sin marcas")).toEqual([{ texto: "sin marcas", falta: false }]);
    expect(partirFaltas("a ⟦FALTA: x⟧ b⟦FALTA: y⟧")).toEqual([
      { texto: "a ", falta: false },
      { texto: "⟦FALTA: x⟧", falta: true },
      { texto: " b", falta: false },
      { texto: "⟦FALTA: y⟧", falta: true },
    ]);
    expect(partirFaltas("⟦FALTA: solo⟧")).toEqual([{ texto: "⟦FALTA: solo⟧", falta: true }]);
    expect(partirFaltas("abre ⟦ y no cierra")).toEqual([{ texto: "abre ⟦ y no cierra", falta: false }]);
  });

  it("junta los marcadores de toda la vista, también los pegados a texto corriente", () => {
    expect(faltasDeVista(una("El impugnante ⟦FALTA: impugnante⟧ dijo"))).toEqual(["⟦FALTA: impugnante⟧", "⟦FALTA: fecha⟧"]);
    expect(faltasDeVista(una("nada"))).toEqual(["⟦FALTA: fecha⟧"]);
  });

  it("calcula el aviso con el conteo y la lista sin repetidos; sin marcadores no hay aviso", () => {
    const con = calcularAvisos({ citas: [], alertas: null, archivos: [], faltas: ["⟦FALTA: a⟧", "⟦FALTA: b⟧", "⟦FALTA: a⟧"] });
    const aviso = con.revise.find((a) => a.clave === "faltas");
    expect(aviso?.texto).toMatch(/^El fallo tiene 3 datos por completar\./);
    expect(aviso?.detalle).toEqual(["⟦FALTA: a⟧ (2 veces)", "⟦FALTA: b⟧"]);
    expect(con.revise[0]?.clave).toBe("faltas");
    expect(calcularAvisos({ citas: [], alertas: null, archivos: [], faltas: [] }).revise).toEqual([]);
    expect(calcularAvisos({ citas: [], alertas: null, archivos: [] }).revise).toEqual([]);
    expect(calcularAvisos({ citas: [], alertas: null, archivos: [] }).recuerde).toEqual([]);
    expect(calcularAvisos({ citas: null, alertas: null, archivos: [], faltas: null }).recuerde.map((a) => a.clave)).toEqual(["faltas"]);
  });

  it("reconoce una vista legible y rechaza las que no tienen la forma que el visor necesita", () => {
    expect(esVistaLegible(una("x"))).toBe(true);
    expect(esVistaLegible({ ...una("x"), citas: undefined })).toBe(false);
    expect(esVistaLegible({ ...una("x"), paginas: [{}] })).toBe(false);
    expect(esVistaLegible({ ...una("x"), paginas: [{ bloques: [{ id: "a" }] }] })).toBe(false);
    expect(esVistaLegible(null)).toBe(false);
    expect(esVistaLegible([])).toBe(false);
    expect(esVistaLegible("texto")).toBe(false);
  });
});
