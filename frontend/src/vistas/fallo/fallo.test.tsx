import { fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Bloque, Vista } from "../../api/contrato";
import type { EstadoCaso } from "./tipos";

const get = vi.hoisted(() => vi.fn());

vi.mock("../../api", async (importar) => {
  const real = await importar<typeof import("../../api")>();
  return { ...real, api: { ...real.api, get: (...args: unknown[]) => get(...args) } };
});

import { ErrorApi } from "../../api";
import Fallo from "./index";

const P = "02SegundaInstancia/C01Principal";
const ARCHIVOS = [
  `${P}/001ActaRepartoSegunda.pdf`,
  `${P}/003FalloSegunda202600412.docx`,
  `${P}/fallo.vista.json`,
  "por_radicar/OficioRemiteCorteConstitucional.docx",
  "trabajo/declaracion_ia.docx",
];

const b = (id: string, tipo: Bloque["tipo"], ...segmentos: Bloque["segmentos"]): Bloque => ({ id, tipo, origen: "modelo", seccion: id === "t1" ? "s" : null, segmentos });
const pie = (n: number): Bloque => b(`pie-${n}`, "pie", { texto: "Pie del juzgado" });

const RELATORIA = "https://www.corteconstitucional.gov.co/relatoria/2008/T-760-08.htm";

const VISTA: Vista = {
  tipo: "fallo",
  sha256: "abc",
  paginas: [
    { bloques: [b("e1", "parrafo", { texto: "JUZGADO DE PRUEBA", negrita: true }), b("t1", "titulo", { texto: "I. ASUNTO" }), b("p1", "parrafo", { texto: "<img src=x onerror=alert(1)> Texto del asunto" }), pie(1)] },
    {
      bloques: [
        b("p2", "parrafo", { texto: "Según " }, { texto: "(sentencia SU-508 de 2020)", cita_id: "c2" }, { texto: " y " }, { texto: "(sentencia T-760 de 2008)", cita_id: "c1" }),
        pie(2),
      ],
    },
    { bloques: [b("p3", "resuelve_numeral", { texto: "PRIMERO: REVOCAR", negrita: true }), pie(3)] },
  ],
  citas: [
    { id: "c2", texto: "x", fuente: "sentencia SU-508 de 2020", cobertura: 0.7, estado: "revisar", detalle: "Cobertura baja" },
    { id: "c1", texto: "y", fuente: "sentencia T-760 de 2008", cobertura: 1, estado: "verificada", detalle: null, url: RELATORIA },
  ],
  indice: [{ id: "t1", titulo: "I. ASUNTO" }],
};

const ESTADO: EstadoCaso = {
  estado: "terminado",
  salidas: ARCHIVOS,
  resumen: { alertas: { ingesta: ["Una página no tiene texto."] }, citas: [] },
  job_activo: null,
};

const RESUMEN = { id: "caso-1", nombre: "Quintero c. EPS", radicado: "05001408800920260041200", juzgado_a_quo: "Juzgado 9 Penal Municipal", etapa: 4 };

function responder(parcial: { vista?: unknown; salidas?: unknown; estado?: unknown; resumen?: unknown } = {}) {
  const respuestas = { vista: VISTA, salidas: { archivos: ARCHIVOS, pendientes: {}, sin_revisar: [] }, estado: ESTADO, resumen: RESUMEN, ...parcial };
  get.mockImplementation((ruta: string) => {
    const clave = ruta.endsWith("/vista/fallo") ? "vista" : ruta.endsWith("/salidas") ? "salidas" : ruta.endsWith("/estado") ? "estado" : ruta.endsWith("/resumen") ? "resumen" : null;
    if (!clave) return Promise.reject(new ErrorApi(404, "sin ruta", "sin ruta"));
    const valor = respuestas[clave];
    return valor instanceof Error ? Promise.reject(valor) : Promise.resolve(valor);
  });
}

beforeEach(() => {
  get.mockReset();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(URL, "createObjectURL");
  Reflect.deleteProperty(URL, "revokeObjectURL");
});

describe("Fallo", () => {
  it("muestra las páginas, las descargas y los avisos con datos reales", async () => {
    responder();
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByRole("heading", { name: "Vista previa del fallo" })).toBeTruthy();
    expect(screen.getAllByRole("region", { name: /^Página \d de 3$/ })).toHaveLength(3);
    expect(screen.getByText("JUZGADO DE PRUEBA").tagName).toBe("STRONG");
    expect(screen.getAllByText("Pie del juzgado")).toHaveLength(3);

    const fallo = screen.getByRole("link", { name: "Descargar fallo" });
    expect(fallo.getAttribute("href")).toBe(`/api/casos/caso-1/salidas/${P}/003FalloSegunda202600412.docx`);
    expect(fallo.getAttribute("download")).toBe("003FalloSegunda202600412.docx");
    expect(screen.getByRole("link", { name: "Descargar todo (.zip)" }).getAttribute("href")).toBe("/api/casos/caso-1/zip");
    expect(screen.getByRole("link", { name: "Descargar Acta de reparto de la impugnación" })).toBeTruthy();
    expect(screen.queryByText("fallo.vista.json")).toBeNull();
    expect(screen.getByRole("heading", { name: "Por radicar" })).toBeTruthy();
    expect(screen.getByText("Fallo generado")).toBeTruthy();

    const aside = screen.getByRole("complementary", { name: "Descargas" });
    expect(within(aside).getByText(/Hay una cita con alerta \(sentencia SU-508 de 2020\): el \.docx la trae sin marca/)).toBeTruthy();
    expect(within(aside).getByText("Ver las citas y sus motivos")).toBeTruthy();
    expect(within(aside).getByText(/El proceso registró 1 alerta/)).toBeTruthy();
    expect(within(aside).getByText(/declaración de uso de IA/)).toBeTruthy();
    expect(within(aside).getByText("Quedó por radicar: Oficio a la Corte Constitucional.")).toBeTruthy();
  });

  it("pinta el texto del expediente como texto, nunca como HTML", async () => {
    responder();
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByText(/Texto del asunto/);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText(/<img src=x onerror=alert\(1\)>/)).toBeTruthy();
  });

  it("marca las citas con alerta y las anuncia a lectores de pantalla", async () => {
    responder();
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByText("(sentencia SU-508 de 2020)");
    const cita = container.querySelector(".cita.revisar");
    expect(cita?.getAttribute("title")).toBe("Cobertura baja");
    expect(cita?.textContent).toContain("cita con alerta");
  });

  it("enlaza a la relatoría las citas verificadas con URL y deja las demás sin enlace", async () => {
    responder();
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByText("(sentencia T-760 de 2008)");
    const enlaces = container.querySelectorAll(".visor a");
    expect(enlaces.length).toBe(1);
    const enlace = enlaces[0] as HTMLAnchorElement;
    expect(enlace.getAttribute("href")).toBe(RELATORIA);
    expect(enlace.getAttribute("target")).toBe("_blank");
    expect(enlace.getAttribute("rel")).toBe("noopener noreferrer");
    expect(enlace.classList.contains("cita")).toBe(true);
    expect(enlace.textContent).toContain("(sentencia T-760 de 2008)");
    expect(enlace.textContent).toContain("se abre en una pestaña nueva");
    expect(container.querySelector(".cita.revisar")?.tagName).toBe("SPAN");
  });

  it("no enlaza una cita con alerta aunque traiga URL", async () => {
    const vista = structuredClone(VISTA);
    vista.citas = vista.citas.map((c) => ({ ...c, url: RELATORIA }));
    responder({ vista });
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByText("(sentencia SU-508 de 2020)");
    expect(container.querySelector(".cita.revisar")?.tagName).toBe("SPAN");
    expect(container.querySelectorAll(".visor a").length).toBe(1);
  });

  it("cambia de página con las flechas y con las miniaturas", async () => {
    responder();
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByRole("heading", { name: "Vista previa del fallo" });
    const grupo = container.querySelector<HTMLElement>(".visor")!;
    const actual = () => screen.getByRole("button", { current: "page" }).getAttribute("aria-label");
    expect(actual()).toBe("Ir a la página 1");
    fireEvent.keyDown(grupo, { key: "ArrowRight" });
    expect(actual()).toBe("Ir a la página 2");
    expect(screen.getByRole("status", { name: "" }).textContent).toBeTruthy();
    fireEvent.keyDown(grupo, { key: "ArrowRight" });
    fireEvent.keyDown(grupo, { key: "ArrowRight" });
    expect(actual()).toBe("Ir a la página 3");
    fireEvent.keyDown(grupo, { key: "ArrowLeft" });
    expect(actual()).toBe("Ir a la página 2");
    fireEvent.click(screen.getByRole("button", { name: "Ir a la página 1" }));
    expect(actual()).toBe("Ir a la página 1");
    expect((screen.getByRole("button", { name: "Página anterior" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("avisa que el fallo aún no existe (404) y enlaza a la etapa correcta", async () => {
    responder({
      vista: new ErrorApi(404, "El fallo aún no existe.", "El fallo aún no existe."),
      salidas: { archivos: [`${P}/001ActaRepartoSegunda.pdf`] },
      estado: { estado: "esperando_decision", salidas: [], resumen: {}, job_activo: null },
    });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText("Aún no hay fallo para este caso")).toBeTruthy();
    const enlace = screen.getByRole("link", { name: "Ir a la decisión" });
    expect(enlace.getAttribute("href")).toBe("#/segunda/caso-1/decision");
    expect(screen.queryByRole("link", { name: "Descargar fallo" })).toBeNull();
  });

  it("con el proceso corriendo y sin fallo dice que sigue en curso y enlaza al avance", async () => {
    responder({
      vista: new ErrorApi(404, "El fallo aún no existe.", "El fallo aún no existe."),
      salidas: { archivos: [`${P}/001ActaRepartoSegunda.pdf`] },
      estado: { estado: "corriendo", salidas: [], resumen: {}, job_activo: "j1" },
    });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText("El proceso sigue en curso; el fallo se genera al terminar.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ver el avance" }).getAttribute("href")).toBe("#/segunda/caso-1/proceso");
  });

  it("si el fallo existe sin vista previa, ofrece la descarga y lo explica", async () => {
    responder({ vista: new ErrorApi(404, "sin vista", "sin vista") });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText("El fallo no tiene vista previa")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
  });

  it("avisa que el fallo es de una redacción anterior si el caso perdió su historial", async () => {
    responder({ estado: { ...ESTADO, estado: "revision", historial_perdido: true } });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText(/Este fallo es de una redacción anterior: el caso perdió su historial de redacción/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
  });

  it("sin historial perdido no muestra ese aviso", async () => {
    responder();
    render(<Fallo caso="caso-1" />);
    await screen.findByRole("heading", { name: "Vista previa del fallo" });
    expect(screen.queryByText(/redacción anterior/)).toBeNull();
  });

  it("muestra el estado real cuando el caso no está terminado", async () => {
    responder({ estado: { ...ESTADO, estado: "error", error: "x" } });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText("Proceso con error")).toBeTruthy();
  });

  it("muestra un error de API y permite reintentar cuando no hay nada más que mostrar", async () => {
    const roto = new ErrorApi(500, "Fallo interno", "Fallo interno");
    responder({ vista: roto, salidas: roto, estado: roto });
    render(<Fallo caso="caso-1" />);
    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain("No se pudo cargar el fallo");
    expect(alerta.textContent).toContain("Fallo interno");
    responder();
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByRole("heading", { name: "Vista previa del fallo" })).toBeTruthy();
  });

  it("pide solo el resumen de este caso y lo usa en la cabecera", async () => {
    responder();
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByRole("heading", { level: 1, name: "Quintero c. EPS" })).toBeTruthy();
    expect(screen.getByText("Radicado 05001408800920260041200")).toBeTruthy();
    const rutas = get.mock.calls.map((c) => c[0]);
    expect(rutas).toContain("/api/casos/caso-1/resumen");
    expect(rutas).not.toContain("/api/casos");
  });

  it("si el resumen falla, la cabecera sale de los metadatos del estado", async () => {
    responder({
      resumen: new ErrorApi(500, "boom", "boom"),
      estado: { ...ESTADO, resumen: { ...ESTADO.resumen, metadatos: { cui_2a: "05001-2", juzgado_a_quo: "Juzgado de metadatos" } } },
    });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText("Radicado 05001-2")).toBeTruthy();
    expect(screen.getByText("Juzgado de metadatos")).toBeTruthy();
  });

  it("reconoce el caso inexistente por el detalle de la vista", async () => {
    responder({
      vista: new ErrorApi(404, "Caso no encontrado.", "Caso no encontrado."),
      salidas: new ErrorApi(500, "x", "x"),
      estado: new ErrorApi(500, "x", "x"),
    });
    render(<Fallo caso="x" />);
    expect(await screen.findByText("No se encontró el caso")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
  });

  it("distingue un caso inexistente", async () => {
    const noExiste = new ErrorApi(404, "Caso no encontrado.", "Caso no encontrado.");
    responder({ vista: noExiste, salidas: noExiste, estado: noExiste });
    render(<Fallo caso="x" />);
    await waitFor(() => expect(screen.getByText("No se encontró el caso")).toBeTruthy());
    expect(screen.getByRole("link", { name: "Volver a los casos" }).getAttribute("href")).toBe("#/segunda");
  });
});

const FALTA_IMPUGNANTE = "⟦FALTA: impugnante⟧";
const FALTA_RESULTADO = "⟦FALTA: resultado del fallo de primera instancia⟧";

function vistaConFaltas(): Vista {
  const vista = structuredClone(VISTA);
  const [primera, segunda] = vista.paginas;
  primera?.bloques.splice(2, 1, b("p1", "parrafo", { texto: `Contra el fallo impugnó ${FALTA_IMPUGNANTE} por considerar que el juez ` }, { texto: "erró", negrita: true }));
  segunda?.bloques.unshift(b("p4", "parrafo", { texto: `La primera instancia ${FALTA_RESULTADO}, y luego ${FALTA_RESULTADO}.` }));
  return vista;
}

describe("Fallo: datos por completar", () => {
  it("resalta cada marcador ⟦FALTA …⟧ en la vista previa, como lo hace el .docx", async () => {
    responder({ vista: vistaConFaltas() });
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByRole("heading", { name: "Vista previa del fallo" });
    const marcas = Array.from(container.querySelectorAll<HTMLElement>(".visor mark.falta"));
    expect(marcas.map((m) => m.textContent?.replace("Dato por completar: ", ""))).toEqual([FALTA_IMPUGNANTE, FALTA_RESULTADO, FALTA_RESULTADO]);
    expect(marcas[0]?.querySelector(".solo-lectura")?.textContent).toBe("Dato por completar: ");
    expect(container.querySelector(".visor")?.textContent).toContain("Contra el fallo impugnó ");
    expect(Array.from(container.querySelectorAll(".visor strong")).map((e) => e.textContent)).toContain("erró");
  });

  it("no marca nada cuando el texto no trae marcadores", async () => {
    responder();
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByRole("heading", { name: "Vista previa del fallo" });
    expect(container.querySelectorAll("mark.falta")).toHaveLength(0);
  });

  it("también resalta un marcador dentro de una cita o de una celda de tabla o del pie", async () => {
    const vista = structuredClone(VISTA);
    vista.paginas[0]?.bloques.splice(
      2,
      1,
      b("tabla-1", "tabla", { texto: "Impugnante", negrita: true }, { texto: FALTA_IMPUGNANTE }),
      b("p9", "parrafo", { texto: `Cita ${FALTA_RESULTADO}`, cita_id: "c2" }),
    );
    vista.paginas[2]?.bloques.push(b("pie-x", "pie", { texto: "⟦FALTA: pie del despacho⟧" }));
    responder({ vista });
    const { container } = render(<Fallo caso="caso-1" />);
    await screen.findByRole("heading", { name: "Vista previa del fallo" });
    expect(container.querySelectorAll("table mark.falta")).toHaveLength(1);
    expect(container.querySelectorAll(".cita mark.falta")).toHaveLength(1);
    expect(container.querySelectorAll("footer mark.falta")).toHaveLength(1);
  });

  it("«Antes de firmar» cuenta los datos por completar y los lista sin repetir", async () => {
    responder({ vista: vistaConFaltas() });
    render(<Fallo caso="caso-1" />);
    const aside = await screen.findByRole("complementary", { name: "Descargas" });
    expect(within(aside).getByText(/El fallo tiene 3 datos por completar\. Están resaltados en amarillo/)).toBeTruthy();
    const items = Array.from(aside.querySelectorAll(".detalle-avisos")).flatMap((d) => Array.from(d.querySelectorAll("li")).map((li) => li.textContent));
    expect(items).toContain(FALTA_IMPUGNANTE);
    expect(items).toContain(`${FALTA_RESULTADO} (2 veces)`);
  });

  it("con un solo marcador habla en singular y sin marcadores no avisa de datos por completar", async () => {
    const una = structuredClone(VISTA);
    una.paginas[0]?.bloques.push(b("p5", "parrafo", { texto: FALTA_IMPUGNANTE }));
    responder({ vista: una });
    const primera = render(<Fallo caso="caso-1" />);
    expect(await screen.findByText(/El fallo tiene 1 dato por completar\./)).toBeTruthy();
    primera.unmount();

    responder();
    render(<Fallo caso="caso-1" />);
    await screen.findByRole("heading", { name: "Vista previa del fallo" });
    expect(screen.queryByText(/por completar/)).toBeNull();
  });

  describe("en los demás documentos", () => {
    const AUTO = `${P}/002AutoAsumeSegunda1.docx`;
    const ARCHIVOS_CON_AUTO = [...ARCHIVOS, AUTO, "borradores_correo/NotificacionFalloPartes.docx"];

    const salidas = (extra: Record<string, unknown> = {}) => ({
      archivos: ARCHIVOS_CON_AUTO,
      pendientes: {
        [AUTO]: ["⟦FALTA: fecha de reparto⟧", "⟦FALTA: fecha⟧"],
        "borradores_correo/NotificacionFalloPartes.docx": ["⟦FALTA: destinatarios⟧"],
      },
      sin_revisar: [],
      ...extra,
    });

    it("«Antes de firmar» cuenta los datos por completar de los demás .docx, los nombra y los lista", async () => {
      responder({ salidas: salidas() });
      render(<Fallo caso="caso-1" />);
      const aside = await screen.findByRole("complementary", { name: "Descargas" });
      expect(
        within(aside).getByText(/Hay 3 datos por completar en 2 documentos \(Auto que asume el conocimiento, Notificación del fallo a las partes\)\. Están marcados como ⟦FALTA: …⟧ en cada \.docx; complételos antes de firmar o enviar\./),
      ).toBeTruthy();
      const aviso = within(aside).getByText(/Hay 3 datos por completar/).closest("li") as HTMLElement;
      expect(within(aviso).getByText("Ver los datos por completar")).toBeTruthy();
      expect(Array.from(aviso.querySelectorAll(".detalle-avisos li")).map((li) => li.textContent)).toEqual([
        "Auto que asume el conocimiento: ⟦FALTA: fecha de reparto⟧",
        "Auto que asume el conocimiento: ⟦FALTA: fecha⟧",
        "Notificación del fallo a las partes: ⟦FALTA: destinatarios⟧",
      ]);
    });

    it("marca en cada fila de descarga el documento que trae datos por completar", async () => {
      responder({ salidas: salidas() });
      render(<Fallo caso="caso-1" />);
      const aside = await screen.findByRole("complementary", { name: "Descargas" });
      const enlace = within(aside).getByRole("link", { name: "Descargar Auto que asume el conocimiento (2 datos por completar)" });
      const fila = enlace.closest(".otro") as HTMLElement;
      expect(within(fila).getByText("2 datos por completar").getAttribute("title")).toBe("⟦FALTA: fecha de reparto⟧ · ⟦FALTA: fecha⟧");
      expect(within(aside).getByRole("link", { name: "Descargar Notificación del fallo a las partes (1 dato por completar)" })).toBeTruthy();
      const limpio = within(aside).getByRole("link", { name: "Descargar Oficio a la Corte Constitucional" });
      expect(within(limpio.closest(".otro") as HTMLElement).queryByText(/por completar/)).toBeNull();
    });

    it("no repite en este aviso los marcadores del propio fallo, que ya salen de su vista previa", async () => {
      const fallo = ARCHIVOS.find((r) => /FalloSegunda/.test(r)) as string;
      responder({ vista: vistaConFaltas(), salidas: salidas({ pendientes: { [fallo]: [FALTA_IMPUGNANTE] } }) });
      render(<Fallo caso="caso-1" />);
      const aside = await screen.findByRole("complementary", { name: "Descargas" });
      expect(within(aside).getByText(/El fallo tiene 3 datos por completar/)).toBeTruthy();
      expect(within(aside).queryByText(/en \d+ documentos?/)).toBeNull();
    });

    it("con marcadores solo en el fallo, o ninguno, no avisa de otros documentos", async () => {
      responder({ salidas: salidas({ pendientes: {} }) });
      render(<Fallo caso="caso-1" />);
      await screen.findByRole("heading", { name: "Vista previa del fallo" });
      expect(screen.queryByText(/por completar/)).toBeNull();
    });

    it("dice qué documentos no se pudieron revisar y no los da por limpios", async () => {
      responder({ salidas: salidas({ pendientes: {}, sin_revisar: [AUTO] }) });
      render(<Fallo caso="caso-1" />);
      expect(
        await screen.findByText(/No se pudo comprobar si este documento tiene datos por completar \(Auto que asume el conocimiento\)\. Ábralo en Word y busque los marcadores ⟦FALTA …⟧ antes de firmar o enviar\./),
      ).toBeTruthy();
    });

    it("si no se pudo consultar la lista de archivos o el servidor no informa los pendientes, lo dice en vez de callar", async () => {
      const aviso = /No se pudo comprobar si los demás documentos tienen datos por completar/;
      responder({ salidas: new ErrorApi(502, "Error 502", "Error 502") });
      const primera = render(<Fallo caso="caso-1" />);
      expect(await screen.findByText(aviso)).toBeTruthy();
      primera.unmount();

      responder({ salidas: { archivos: ARCHIVOS } });
      render(<Fallo caso="caso-1" />);
      expect(await screen.findByText(aviso)).toBeTruthy();
    });
  });

  it("sin vista previa recuerda buscar los marcadores en el .docx, porque no puede listarlos", async () => {
    responder({ vista: new ErrorApi(404, "El fallo existe, pero no tiene vista previa.", "El fallo existe, pero no tiene vista previa.") });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText(/Sin vista previa no se pueden listar los datos por completar/)).toBeTruthy();
  });
});

describe("Fallo: sin vista previa o con una vista dañada", () => {
  it("no promete regenerar el fallo: dice la causa que da el servidor y qué hacer con el .docx", async () => {
    const motivo = "El fallo existe, pero no tiene vista previa: se generó antes de que existiera o la vista no se pudo guardar.";
    responder({ vista: new ErrorApi(404, motivo, motivo) });
    render(<Fallo caso="caso-1" />);
    const aviso = await screen.findByText("El fallo no tiene vista previa");
    const texto = aviso.parentElement?.textContent ?? "";
    expect(texto).toContain(motivo);
    expect(texto).toContain("ábralo en Word y revíselo allí antes de firmar");
    expect(texto).not.toMatch(/vuelva a generarlo/i);
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
    expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Descargar todo (.zip)" })).toBeTruthy();
  });

  it("un archivo de vista dañado (404 del servidor) deja las descargas y dice que el archivo está dañado", async () => {
    const motivo = "El fallo no tiene una vista previa legible: el archivo de la vista está dañado.";
    responder({ vista: new ErrorApi(404, motivo, motivo) });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText(/el archivo de la vista está dañado/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
  });

  it("un error al pedir la vista (500, texto que no es JSON) no tira la pantalla: avisa, deja las descargas y permite reintentar", async () => {
    responder({ vista: new ErrorApi(500, null, "El servidor tuvo un problema (código 500). Intente de nuevo en un momento.") });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText(/No se pudo cargar la vista previa: El servidor tuvo un problema/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
    expect(screen.queryByText("No se pudo cargar el fallo")).toBeNull();
    responder();
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByRole("heading", { name: "Vista previa del fallo" })).toBeTruthy();
  });

  it.each([
    ["sin citas", { tipo: "fallo", sha256: "x", paginas: [{ bloques: [] }] }],
    ["sin bloques", { tipo: "fallo", sha256: "x", paginas: [{}], citas: [], indice: [] }],
    ["sin segmentos", { tipo: "fallo", sha256: "x", paginas: [{ bloques: [{ id: "a", tipo: "parrafo" }] }], citas: [], indice: [] }],
    ["no es un objeto", []],
  ])("una vista con otra forma (%s) no deja «Cargando el fallo…» para siempre", async (_nombre, vista) => {
    responder({ vista });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText("El fallo no tiene vista previa")).toBeTruthy();
    expect(screen.queryByText("Cargando el fallo…")).toBeNull();
    expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
  });
});

describe("Fallo: descargas", () => {
  const prepararDescarga = (respuesta: () => Response | Promise<Response>) => {
    const crear = vi.fn(() => "blob:fallo");
    Object.assign(URL, { createObjectURL: crear, revokeObjectURL: vi.fn() });
    const clic = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const peticion = vi.fn(async () => respuesta());
    vi.stubGlobal("fetch", peticion);
    return { crear, clic, peticion };
  };

  it("descarga con fetch y entrega el archivo con su nombre", async () => {
    responder();
    const { crear, peticion } = prepararDescarga(() => new Response("PK", { status: 200 }));
    render(<Fallo caso="caso-1" />);
    fireEvent.click(await screen.findByRole("link", { name: "Descargar fallo" }));
    await waitFor(() => expect(crear).toHaveBeenCalledOnce());
    expect(peticion).toHaveBeenCalledWith(`/api/casos/caso-1/salidas/${P}/003FalloSegunda202600412.docx`, {});
    expect(screen.queryByText("No se pudo descargar el archivo")).toBeNull();
  });

  it("deja que el navegador maneje el clic con modificadores (nueva pestaña, guardar como)", async () => {
    responder();
    const { peticion } = prepararDescarga(() => new Response("PK"));
    render(<Fallo caso="caso-1" />);
    const enlace = await screen.findByRole("link", { name: "Descargar fallo" });
    expect(fireEvent.click(enlace, { ctrlKey: true })).toBe(true);
    expect(peticion).not.toHaveBeenCalled();
  });

  it("si la sesión venció lo dice en la página y ofrece volver a entrar", async () => {
    responder();
    const { crear } = prepararDescarga(() => new Response(JSON.stringify({ detail: "No autenticado" }), { status: 401, headers: { "Content-Type": "application/json" } }));
    render(<Fallo caso="caso-1" />);
    fireEvent.click(await screen.findByRole("link", { name: "Descargar todo (.zip)" }));
    const alerta = await screen.findByText("No se pudo descargar el archivo");
    const texto = alerta.parentElement?.parentElement?.textContent ?? "";
    expect(texto).toContain("Su sesión venció. Entre de nuevo para continuar.");
    const volver = screen.getByRole("link", { name: "Volver a entrar" });
    expect(volver.getAttribute("href")).toBe("/login");
    expect(volver.getAttribute("target")).toBe("_blank");
    expect(crear).not.toHaveBeenCalled();
  });

  it("si el archivo ya no existe lo dice con el mensaje del servidor y ofrece actualizar la lista", async () => {
    responder();
    prepararDescarga(() => new Response(JSON.stringify({ detail: "Archivo no encontrado." }), { status: 404, headers: { "Content-Type": "application/json" } }));
    render(<Fallo caso="caso-1" />);
    fireEvent.click(await screen.findByRole("link", { name: "Descargar Oficio a la Corte Constitucional" }));
    expect(await screen.findByText("Archivo no encontrado.")).toBeTruthy();
    const llamadasAntes = get.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Actualizar la lista de archivos" }));
    await waitFor(() => expect(get.mock.calls.length).toBeGreaterThan(llamadasAntes));
  });

  it("un nuevo intento limpia el aviso anterior", async () => {
    responder();
    let falla = true;
    prepararDescarga(() => (falla ? new Response(JSON.stringify({ detail: "Archivo no encontrado." }), { status: 404 }) : new Response("PK")));
    render(<Fallo caso="caso-1" />);
    const enlace = await screen.findByRole("link", { name: "Descargar fallo" });
    fireEvent.click(enlace);
    expect(await screen.findByText("Archivo no encontrado.")).toBeTruthy();
    falla = false;
    fireEvent.click(enlace);
    await waitFor(() => expect(screen.queryByText("Archivo no encontrado.")).toBeNull());
  });

  it("si falta el .docx pero hay vista previa, no dice «Fallo generado» y explica que falta", async () => {
    const sinDocx = ARCHIVOS.filter((a) => !a.endsWith("003FalloSegunda202600412.docx"));
    responder({ salidas: { archivos: sinDocx }, estado: { ...ESTADO, salidas: sinDocx } });
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByRole("heading", { name: "Vista previa del fallo" })).toBeTruthy();
    expect(screen.queryByText("Fallo generado")).toBeNull();
    expect(screen.getByText("Falta el archivo del fallo")).toBeTruthy();
    expect(screen.getByText("Falta el archivo del fallo (.docx)")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Descargar fallo" })).toBeNull();
    expect(screen.getByRole("link", { name: "Descargar todo (.zip)" })).toBeTruthy();
  });

  describe("con salidas incompletas (el servidor lo informa como error aunque la decisión quedó registrada)", () => {
    const MENSAJE =
      "La decisión quedó registrada, pero faltan archivos finales en esta carpeta. Pida al administrador recuperar las salidas de este caso de una copia completa. No vuelva a procesar los documentos.";
    const incompleto = (archivos: string[]): EstadoCaso => ({
      ...ESTADO,
      ok: false,
      estado: "error",
      error: MENSAJE,
      salidas_incompletas: true,
      salidas: archivos,
      resumen: { ...ESTADO.resumen, decision: { accion: "decidir" } },
    });

    it("sin el .docx dice que falta el archivo del fallo, no «Proceso con error», y no ofrece descargarlo", async () => {
      const sinDocx = ARCHIVOS.filter((a) => !a.endsWith("003FalloSegunda202600412.docx"));
      responder({ salidas: { archivos: sinDocx }, estado: incompleto(sinDocx) });
      render(<Fallo caso="caso-1" />);
      expect(await screen.findByRole("heading", { name: "Vista previa del fallo" })).toBeTruthy();
      expect(screen.getByText("Falta el archivo del fallo")).toBeTruthy();
      expect(screen.getByText("Falta el archivo del fallo (.docx)")).toBeTruthy();
      expect(screen.getByText(/no se incluirá en el .zip/)).toBeTruthy();
      expect(screen.queryByText("Proceso con error")).toBeNull();
      expect(screen.queryByText("Fallo generado")).toBeNull();
      expect(screen.queryByRole("link", { name: "Descargar fallo" })).toBeNull();
      expect(screen.getByRole("link", { name: "Descargar todo (.zip)" })).toBeTruthy();
    });

    it("con el .docx y sin otros archivos finales no lo da por generado y muestra lo que explica el servidor", async () => {
      const sinOficio = ARCHIVOS.filter((a) => !a.endsWith("OficioRemiteCorteConstitucional.docx"));
      responder({ salidas: { archivos: sinOficio }, estado: incompleto(sinOficio) });
      render(<Fallo caso="caso-1" />);
      expect(await screen.findByRole("heading", { name: "Vista previa del fallo" })).toBeTruthy();
      expect(screen.getByText("Faltan archivos del caso")).toBeTruthy();
      expect(screen.getByText("Faltan archivos finales del caso")).toBeTruthy();
      expect(screen.getByText(MENSAJE)).toBeTruthy();
      expect(screen.queryByText("Proceso con error")).toBeNull();
      expect(screen.queryByText("Fallo generado")).toBeNull();
      expect(screen.queryByText("Falta el archivo del fallo (.docx)")).toBeNull();
      expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
    });

    it("sin vista previa ni .docx no dice «Aún no hay fallo» ni que el proceso quedó a medias", async () => {
      const sinFallo = ARCHIVOS.filter((a) => !a.endsWith(".docx") || a.startsWith("por_radicar"));
      responder({ vista: new ErrorApi(404, "sin vista", "sin vista"), salidas: { archivos: sinFallo }, estado: incompleto(sinFallo) });
      render(<Fallo caso="caso-1" />);
      expect(await screen.findByText("El fallo no tiene vista previa")).toBeTruthy();
      expect(screen.getByText("Falta el archivo del fallo (.docx)")).toBeTruthy();
      expect(screen.queryByText("Aún no hay fallo para este caso")).toBeNull();
      expect(screen.queryByText(/quedó a medias/)).toBeNull();
    });

    it("un error sin ese indicio sigue siendo «Proceso con error»", async () => {
      responder({ estado: { ...ESTADO, estado: "error", error: "x", salidas_incompletas: false } });
      render(<Fallo caso="caso-1" />);
      expect(await screen.findByText("Proceso con error")).toBeTruthy();
      expect(screen.queryByText("Faltan archivos del caso")).toBeNull();
    });
  });
});
