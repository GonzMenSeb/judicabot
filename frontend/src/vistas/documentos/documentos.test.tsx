import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EstadoServidor, Evento, TerminoRespuesta } from "../../api/contrato";
import { estadoServidor, toasts } from "../../estado";
import Documentos from "./index";
import { Progreso } from "./Progreso";
import { diasDe, fechaLarga, textoRestantes } from "./termino";
import type { DocResumen, EstadoCaso, ResumenIngesta } from "./tipos";

interface Llamada {
  metodo: string;
  ruta: string;
  cuerpo: unknown;
}

type Salida = { estado: number; cuerpo: unknown };
type Manejador = (cuerpo: unknown) => Salida;

const ok = (cuerpo: unknown): Salida => ({ estado: 200, cuerpo });
const cuerpoDe = (llamadas: Llamada[], ruta = "/api/casos/c1/run") => llamadas.filter((l) => l.metodo === "POST" && l.ruta === ruta).map((l) => l.cuerpo);
const fallo = (estado: number, detail: string): Salida => ({ estado, cuerpo: { detail } });

function instalar(rutas: Record<string, Manejador>) {
  const llamadas: Llamada[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (ruta: string, init?: RequestInit) => {
      const metodo = init?.method ?? "GET";
      const cuerpo = init?.body ? JSON.parse(String(init.body)) : undefined;
      llamadas.push({ metodo, ruta, cuerpo });
      const manejador = rutas[`${metodo} ${ruta.split("?")[0]}`];
      const salida = manejador ? manejador(cuerpo) : fallo(404, `sin ruta ${metodo} ${ruta}`);
      return { ok: salida.estado < 400, status: salida.estado, json: async () => salida.cuerpo };
    }),
  );
  return llamadas;
}

function doc(n: number, rol: DocResumen["rol"], extra: Partial<DocResumen> = {}): DocResumen {
  const nombre = `${String(n).padStart(3, "0")}.pdf`;
  return {
    doc_id: `d${n}`,
    ruta: `01PrimeraInstancia/C01Principal/${nombre}`,
    nombre,
    rol,
    rol_origen: "contenido",
    evidencia: `Evidencia del documento ${n}`,
    paginas: 2,
    paginas_sin_texto: 0,
    ruido: false,
    ajeno: false,
    revisar: false,
    jev_rol: rol,
    jev_confianza: 0.97,
    jev_umbral: 0.9,
    ...extra,
  };
}

function ingesta(documentos: DocResumen[], extra: Partial<ResumenIngesta> = {}): ResumenIngesta {
  return {
    n_documentos: documentos.length,
    documentos,
    faltantes: [],
    esperados_faltantes: [],
    alertas: [],
    docs_ajenos: [],
    docs_revisar: [],
    auto: {
      fecha: "2026-10-22",
      fecha_reparto: "2026-10-21",
      accionante: "MARTA QUINTERO",
      accionada: "EPS HORIZONTE",
      firmante: null,
      cargo_firmante: null,
    },
    ...extra,
  };
}

const DOCS = [
  doc(1, "escrito_tutela", { jev_confianza: 0.98 }),
  doc(2, "fallo_a_quo"),
  doc(3, "impugnacion"),
  doc(4, "otro", { jev_rol: "memorial", jev_confianza: 0.94, paginas_sin_texto: 1 }),
];

const estadoRevision = (res: ResumenIngesta = ingesta(DOCS)): EstadoCaso => ({
  ok: true,
  estado: res.faltantes.length ? "incompleto" : "revision",
  salidas: ["02SegundaInstancia/C01Principal/002AutoAsumeSegunda1.docx", "trabajo/previo.docx"],
  resumen: res,
  error: null,
  job_activo: null,
});

const resumenCaso = (n_insumos = 4) => ({
  id: "c1",
  nombre: "Quintero c. EPS",
  radicado: "05001408800920260041200",
  accionante: null,
  accionadas: [],
  juzgado_a_quo: "Juzgado 9 Penal Municipal",
  estado: "revision",
  etapa: 0,
  siguiente_paso: "",
  n_insumos,
  n_alertas: 0,
  job_activo: null,
  actualizado: "2026-11-03T10:00:00Z",
});

const servidor: EstadoServidor = {
  proveedor: "anthropic",
  api_key: true,
  gemini_key: false,
  jev_key: false,
  jev_key_invalida: false,
  clave_origen: "administracion",
  clave_estado: "lista",
  clave_mensaje: null,
  propios_permitidos: true,
  modelo: "claude-sonnet-5-5",
  modelos: ["claude-sonnet-5-5"],
  modelos_gemini: ["gemini-4-argon"],
  festivos: [],
};

function base(estado: EstadoCaso, extra: Record<string, Manejador> = {}) {
  return instalar({
    "GET /api/casos/c1/estado": () => ok(estado),
    "GET /api/casos/c1/resumen": () => ok(resumenCaso()),
    "GET /api/estado-servidor": () => ok(servidor),
    ...extra,
  });
}

const HOY_PRUEBA = "2026-12-18T12:00:00-05:00";

beforeEach(() => {
  location.hash = "#/segunda/c1/documentos";
  estadoServidor.value = servidor;
  toasts.value = [];
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(HOY_PRUEBA));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("Documentos", () => {
  it("si guardar los cambios descubre otro recorte, muestra el aviso antes de iniciar", async () => {
    const texto = "002.pdf: el modelo recibirá solo una parte del texto por el límite de lectura.";
    const llamadas = base(estadoRevision(), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision(ingesta(DOCS, { avisos_contexto: [texto] }))),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);
    fireEvent.change(await screen.findByRole("combobox", { name: "Rol de 004.pdf" }), { target: { value: "memorial" } });
    const iniciar = screen.getByRole<HTMLButtonElement>("button", { name: "Iniciar redacción" });
    fireEvent.click(iniciar);
    expect(await screen.findByText(texto)).toBeTruthy();
    expect(cuerpoDe(llamadas)).toEqual([]);
    await waitFor(() => expect(iniciar.disabled).toBe(false));
    fireEvent.click(iniciar);
    await waitFor(() => expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar" }]));
  });

  describe("aviso anticipado del tope de salida", () => {
    const riesgo = (extra: Partial<NonNullable<ResumenIngesta["riesgo_salida"]>> = {}): NonNullable<ResumenIngesta["riesgo_salida"]> => ({
      nivel: "alto",
      modelo: "claude-haiku-5-5",
      esfuerzo: "xhigh",
      alternativa: "high",
      documentos: 25,
      caracteres: 310000,
      max_tokens: 64000,
      ajustable: true,
      mensaje: "Este expediente es grande (25 documentos). Con Haiku 5.5 y esfuerzo xhigh, la apertura puede agotar el tope de salida (64.000 tokens).",
      ...extra,
    });

    it("lo muestra en la barra de Iniciar redacción sin impedir iniciar", async () => {
      const llamadas = base(estadoRevision(ingesta(DOCS, { riesgo_salida: riesgo() })), { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
      render(<Documentos caso="c1" />);
      const barra = (await screen.findByRole("button", { name: "Iniciar redacción" })).closest(".docs-accion") as HTMLElement;
      expect(within(barra).getByText(/Este expediente es grande \(25 documentos\)\. Con Haiku 5\.5 y esfuerzo xhigh/)).toBeTruthy();
      expect(barra.querySelector(".docs-accion-riesgo")?.getAttribute("data-nivel")).toBe("alto");
      expect(within(barra).getByRole("button", { name: "Usar esfuerzo high" })).toBeTruthy();
      const iniciar = within(barra).getByRole<HTMLButtonElement>("button", { name: "Iniciar redacción" });
      expect(iniciar.disabled).toBe(false);
      fireEvent.click(iniciar);
      await waitFor(() => expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar" }]));
    });

    it("con un clic guarda el esfuerzo más bajo, vuelve a leer el caso y deja de avisar de lo que ya no aplica", async () => {
      let guardado: unknown = null;
      const llamadas = base(estadoRevision(ingesta(DOCS, { riesgo_salida: riesgo() })), {
        "GET /api/casos/c1/estado": () => ok(estadoRevision(ingesta(DOCS, { riesgo_salida: guardado ? null : riesgo() }))),
        "PUT /api/ia": (cuerpo) => {
          guardado = cuerpo;
          return ok({});
        },
      });
      render(<Documentos caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Usar esfuerzo high" }));
      await waitFor(() => expect(screen.queryByText(/Este expediente es grande/)).toBeNull());
      expect(guardado).toEqual({ effort: "high" });
      expect(llamadas.filter((l) => l.metodo === "GET" && l.ruta === "/api/casos/c1/estado")).toHaveLength(2);
      expect(llamadas.some((l) => l.ruta === "/api/estado-servidor" && l.metodo === "GET")).toBe(true);
      expect(toasts.value.map((t) => t.texto)).toContain("Esfuerzo de razonamiento: high. Rige para todos los casos; puede cambiarlo en Inteligencia artificial.");
    });

    it("si no se pudo guardar el esfuerzo lo dice junto a los botones y no pierde el aviso", async () => {
      base(estadoRevision(ingesta(DOCS, { riesgo_salida: riesgo({ nivel: "poco_margen", esfuerzo: "high", alternativa: "medium", mensaje: "Con Haiku 5.5 y esfuerzo high, la apertura deja poco margen." }) })), {
        "PUT /api/ia": () => fallo(500, "No se pudo guardar."),
      });
      render(<Documentos caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Usar esfuerzo medium" }));
      expect(await screen.findByText("No se pudo guardar.")).toBeTruthy();
      expect(screen.getByText(/deja poco margen/)).toBeTruthy();
      expect(document.querySelector(".docs-accion-riesgo")?.getAttribute("data-nivel")).toBe("poco_margen");
    });

    it("no ofrece el botón cuando el config.json del caso fija el esfuerzo, pero sí avisa", async () => {
      base(estadoRevision(ingesta(DOCS, { riesgo_salida: riesgo({ ajustable: false, mensaje: "Este expediente es grande (25 documentos). Con Haiku 5.5 y esfuerzo xhigh. El esfuerzo de la apertura lo fija el config.json de este caso." }) })));
      render(<Documentos caso="c1" />);
      expect(await screen.findByText(/lo fija el config\.json de este caso/)).toBeTruthy();
      expect(screen.queryByRole("button", { name: /Usar esfuerzo/ })).toBeNull();
    });

    it("no muestra nada sin aviso del servidor ni cuando faltan piezas y no se puede iniciar", async () => {
      base(estadoRevision(ingesta(DOCS, { riesgo_salida: null })));
      render(<Documentos caso="c1" />);
      await screen.findByRole("button", { name: "Iniciar redacción" });
      expect(document.querySelector(".docs-accion-riesgo")).toBeNull();
      cleanup();
      base(estadoRevision(ingesta(DOCS, { faltantes: ["fallo_a_quo"], riesgo_salida: riesgo() })));
      render(<Documentos caso="c1" />);
      await screen.findByRole("button", { name: "Iniciar redacción" });
      expect(document.querySelector(".docs-accion-riesgo")).toBeNull();
    });
  });

  it("avisa que el auto está dañado, no permite iniciar y guarda todos los datos solo al confirmar la recuperación", async () => {
    const res = ingesta(DOCS, { auto_ilegible: true });
    const llamadas = base(estadoRevision(res), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
    });
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("No se pudieron leer todos los datos guardados del auto")).toBeTruthy();
    expect(screen.getByText(/Compárelos con el auto original/)).toBeTruthy();
    const iniciar = screen.getByRole<HTMLButtonElement>("button", { name: "Iniciar redacción" });
    expect(iniciar.disabled).toBe(true);
    expect(llamadas.some((l) => l.ruta.endsWith("/revision"))).toBe(false);

    fireEvent.input(screen.getByLabelText("Firmante", { exact: true }), { target: { value: "Ana Ejemplo" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar datos recuperados del auto" }));
    await waitFor(() => expect(iniciar.disabled).toBe(false));
    expect(llamadas.find((l) => l.ruta.endsWith("/revision"))?.cuerpo).toEqual({ auto: { ...res.auto, firmante: "Ana Ejemplo" } });
    expect(screen.queryByText("No se pudieron leer todos los datos guardados del auto")).toBeNull();
    expect(cuerpoDe(llamadas)).toEqual([]);
  });

  it("si ya se inició la redacción, explica cómo restaurar el auto y no permite editarlo", async () => {
    const res = ingesta(DOCS, { auto_ilegible: true });
    base({ ...estadoRevision(), estado: "esperando_decision", ingesta: res });
    render(<Documentos caso="c1" />);

    expect(await screen.findByText(/Pida al administrador restaurar una copia válida de auto.json/)).toBeTruthy();
    expect(screen.getByLabelText<HTMLInputElement>("Firmante", { exact: true }).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Guardar datos recuperados del auto" })).toBeNull();
  });

  it("muestra los documentos con rol, confianza de Jev y evidencia", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);

    expect(await screen.findByRole("heading", { name: "Quintero c. EPS", level: 1 })).toBeTruthy();
    expect((screen.getByLabelText("Rol de 001.pdf") as HTMLSelectElement).value).toBe("escrito_tutela");
    expect(screen.getByText(/98\s%\sde confianza/)).toBeTruthy();
    expect(document.querySelector(".docs-jev.discrepa")?.textContent).toMatch(/Jev propone Memorial, 94\s%\sde confianza/);
    expect(screen.getByText("Están las piezas obligatorias")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Descargar Auto que asume el conocimiento/ }).getAttribute("href")).toBe(
      "/api/casos/c1/salidas/02SegundaInstancia/C01Principal/002AutoAsumeSegunda1.docx",
    );
    expect(screen.queryByText("Evidencia del documento 1")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Evidencia de 001\.pdf/ }));
    expect(screen.getByText("Evidencia del documento 1")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Evidencia de 001\.pdf/ }).getAttribute("aria-expanded")).toBe("true");
  });

  it("una opinión de Jev por debajo del umbral no se resalta como discrepancia ni ofrece aceptarla", async () => {
    base(
      estadoRevision(
        ingesta([
          doc(1, "escrito_tutela", { jev_confianza: 0.98 }),
          doc(2, "otro", { jev_rol: "anexo", jev_confianza: 0.97 }),
          doc(3, "otro", { jev_rol: "memorial", jev_confianza: 0.5 }),
        ]),
      ),
    );
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 003.pdf");
    const alta = (await screen.findByLabelText("Rol de 002.pdf")).closest(".docs-fila")!.querySelector(".docs-jev")!;
    expect(alta.className).toContain("discrepa");
    expect(within(alta as HTMLElement).getByRole("button", { name: /Aceptar Anexo como rol de 002\.pdf/ })).toBeTruthy();

    const baja = screen.getByLabelText("Rol de 003.pdf").closest(".docs-fila")!.querySelector(".docs-jev")! as HTMLElement;
    expect(baja.className).toContain("bajo");
    expect(baja.className).not.toContain("discrepa");
    expect(baja.textContent).toMatch(/Jev sugiere Memorial, 50\s%\sde confianza/);
    expect(baja.textContent).toContain("Por debajo del umbral: Jev no actúa y esta opinión se ignora.");
    expect(within(baja).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("button", { name: /Aceptar Memorial/ })).toBeNull();
    expect((screen.getByLabelText("Rol de 003.pdf") as HTMLSelectElement).value).toBe("otro");
  });

  it("una opinión de Jev sin umbral guardado (casos anteriores) se sigue tratando como discrepancia", async () => {
    base(estadoRevision(ingesta([doc(1, "otro", { jev_rol: "memorial", jev_confianza: 0.5, jev_umbral: null })])));
    render(<Documentos caso="c1" />);

    expect(await screen.findByRole("button", { name: /Aceptar Memorial como rol de 001\.pdf/ })).toBeTruthy();
  });

  it("el selector ofrece Subsanación y Auto inadmisorio; Jev puede proponer el primero y no cambia en silencio el otro", async () => {
    base(
      estadoRevision(
        ingesta([
          doc(1, "correo", { jev_rol: "subsanacion", jev_confianza: 0.97 }),
          doc(2, "auto_inadmisorio", { jev_rol: "auto_admisorio", jev_confianza: 0.97 }),
        ]),
      ),
    );
    render(<Documentos caso="c1" />);

    const selector = (await screen.findByLabelText("Rol de 001.pdf")) as HTMLSelectElement;
    const etiquetas = Array.from(selector.options).map((o) => o.textContent);
    expect(etiquetas).toContain("Subsanación");
    expect(etiquetas).toContain("Auto inadmisorio");
    fireEvent.click(screen.getByRole("button", { name: /Aceptar Subsanación como rol de 001\.pdf/ }));
    expect((screen.getByLabelText("Rol de 001.pdf") as HTMLSelectElement).value).toBe("subsanacion");
    expect((screen.getByLabelText("Rol de 002.pdf") as HTMLSelectElement).value).toBe("auto_inadmisorio");
    expect(screen.getByRole("button", { name: /Aceptar Auto admisorio como rol de 002\.pdf/ })).toBeTruthy();
  });

  it("ofrece volver a leer el expediente y, al confirmar, lanza «nuevo» sin descartar", async () => {
    let leido = false;
    const llamadas = base(estadoRevision(), {
      "GET /api/casos/c1/estado": () => ok(leido ? estadoRevision() : estadoRevision()),
      "POST /api/casos/c1/run": () => ok({ job_id: "j8" }),
      "GET /api/jobs/j8": () => {
        leido = true;
        return ok({ id: "j8", caso: "c1", cmd: "nuevo", estado: "terminado", error: null, resultado: { ok: true } });
      },
    });
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Volver a leer el expediente" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a leer el expediente?" })).closest("dialog") as HTMLElement;
    expect(within(dialogo).getByText(/Se conservan los roles que usted fijó y guardó/)).toBeTruthy();
    expect(within(dialogo).queryByText(/Los cambios sin guardar/)).toBeNull();
    expect(cuerpoDe(llamadas)).toEqual([]);

    fireEvent.click(within(dialogo).getByRole("button", { name: "Volver a leer" }));
    await waitFor(() => expect(leido).toBe(true));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "nuevo" }]);
    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
  });

  it("al volver a leer avisa de los cambios sin guardar y los descarta al terminar", async () => {
    base(estadoRevision(), {
      "POST /api/casos/c1/run": () => ok({ job_id: "j8" }),
      "GET /api/jobs/j8": () => ok({ id: "j8", caso: "c1", cmd: "nuevo", estado: "terminado", error: null, resultado: { ok: true } }),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 004.pdf");
    fireEvent.click(screen.getByRole("button", { name: /Aceptar Memorial como rol de 004\.pdf/ }));
    fireEvent.click(screen.getByRole("button", { name: "Volver a leer el expediente" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a leer el expediente?" })).closest("dialog") as HTMLElement;
    expect(within(dialogo).getByText(/Los cambios sin guardar de esta pantalla \(1 rol cambiado\) se pierden\./)).toBeTruthy();

    fireEvent.click(within(dialogo).getByRole("button", { name: "Volver a leer" }));
    await waitFor(() => expect((screen.getByLabelText("Rol de 004.pdf") as HTMLSelectElement).value).toBe("otro"));
    expect(screen.queryByText(/rol cambiado/)).toBeNull();
  });

  it("cancelar el diálogo de volver a leer no envía nada", async () => {
    const llamadas = base(estadoRevision());
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Volver a leer el expediente" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a leer el expediente?" })).closest("dialog") as HTMLElement;
    fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(dialogo.hasAttribute("open")).toBe(false));
    expect(llamadas.filter((l) => l.metodo === "POST")).toEqual([]);
  });

  it("no ofrece volver a leer si la redacción ya inició", async () => {
    base({ ...estadoRevision(), estado: "esperando_decision" });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    expect(screen.queryByRole("button", { name: "Volver a leer el expediente" })).toBeNull();
  });

  it("ofrece usar el formato actual si cambió después de crear el caso, y solo mientras la redacción no inicia", async () => {
    const despacho = { juez: "JUEZ DEL CASO", ciudad: "Medellín" };
    const rutas = {
      "GET /api/casos/c1/config": () => ok({ despacho, plantilla_gen: "B" }),
      "GET /api/formato": () => ok({ campos: [], valores: { ...despacho, juez: "JUEZ NUEVO" }, plantilla_gen: "B", documentos: [] }),
    };
    base(estadoRevision(), rutas);
    render(<Documentos caso="c1" />);

    expect(await screen.findByRole("button", { name: "Usar el formato actual" })).toBeTruthy();
    expect(screen.getByText(/JUEZ DEL CASO · Medellín · Generación B\./)).toBeTruthy();

    cleanup();
    base({ ...estadoRevision(), estado: "esperando_decision" }, rutas);
    render(<Documentos caso="c1" />);

    expect(await screen.findByText(/El caso conserva su formato\. Para usar el nuevo, cree otro caso\./)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Usar el formato actual" })).toBeNull();
  });

  it("indica Reglas del código cuando Jev no opinó y muestra faltantes y esperados", async () => {
    const sinJev = { jev_rol: null, jev_confianza: null, jev_umbral: null };
    base(
      estadoRevision(
        ingesta([doc(1, "escrito_tutela", sinJev), doc(2, "impugnacion", sinJev)], {
          faltantes: ["fallo_a_quo"],
          esperados_faltantes: ["auto_admisorio"],
        }),
      ),
    );
    render(<Documentos caso="c1" />);

    expect(await screen.findAllByText("Reglas del código")).toHaveLength(2);
    expect(screen.getByText("Faltan piezas obligatorias")).toBeTruthy();
    expect(screen.getByText("No se encontró (se continúa sin ello)").parentElement?.textContent).toContain("Auto admisorio.");
    expect((screen.getByRole("button", { name: "Iniciar redacción" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("avisa que el radicado ya está en otro caso y enlaza a él (#33)", async () => {
    base(estadoRevision(), {
      "GET /api/casos/c1/resumen": () =>
        ok({ ...resumenCaso(), nombre: "Caso original", mismo_radicado: [{ id: "c1-2", nombre: "Quintero c. EPS" }, { id: "c1-3", nombre: "Otra copia" }] }),
    });
    render(<Documentos caso="c1" />);

    const aviso = (await screen.findByText("Este radicado ya está en otro caso")).closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain("Hay otros 2 casos con el mismo radicado: «Quintero c. EPS» y «Otra copia».");
    expect(aviso.textContent).toContain("elimine el que no vaya a usar desde la lista de casos");
    expect(within(aviso).getByRole("link", { name: "Abrir «Quintero c. EPS»" }).getAttribute("href")).toBe("#/segunda/c1-2/documentos");
    expect(within(aviso).getByRole("link", { name: "Abrir «Otra copia»" }).getAttribute("href")).toBe("#/segunda/c1-3/documentos");
  });

  it("con casos del mismo nombre el aviso y los enlaces dicen cuándo se creó cada uno (#256)", async () => {
    const nombre = "01PrimeraInstancia";
    base(estadoRevision(), {
      "GET /api/casos/c1/resumen": () =>
        ok({
          ...resumenCaso(),
          nombre,
          creado: "2026-12-18T15:20:00-05:00",
          mismo_radicado: [
            { id: "c1-2", nombre, creado: "2026-12-19T09:05:00-05:00" },
            { id: "c1-3", nombre, creado: null, actualizado: "2026-12-20T10:00:00-05:00" },
          ],
        }),
    });
    render(<Documentos caso="c1" />);

    const aviso = (await screen.findByText("Este radicado ya está en otro caso")).closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain(
      "Hay otros 2 casos con el mismo radicado: «01PrimeraInstancia» (creado el 19 dic. 2026, 9:05 a. m.) y «01PrimeraInstancia» (última actividad: 20 dic. 2026, 10:00 a. m.); este caso es «01PrimeraInstancia» (creado el 18 dic. 2026, 3:20 p. m.).",
    );
    expect(within(aviso).getByRole("link", { name: "Abrir «01PrimeraInstancia» (creado el 19 dic. 2026, 9:05 a. m.)" }).getAttribute("href")).toBe("#/segunda/c1-2/documentos");
    expect(within(aviso).getByRole("link", { name: "Abrir «01PrimeraInstancia» (última actividad: 20 dic. 2026, 10:00 a. m.)" }).getAttribute("href")).toBe("#/segunda/c1-3/documentos");
  });

  it("sin otro caso con el mismo radicado no muestra ese aviso", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);
    await screen.findByLabelText("Rol de 001.pdf");
    expect(screen.queryByText("Este radicado ya está en otro caso")).toBeNull();
  });

  it("cuando faltan piezas, dice cómo completarlas: agregar los archivos a este caso, sin subir todo de nuevo (#34)", async () => {
    base(estadoRevision(ingesta([doc(1, "escrito_tutela"), doc(2, "fallo_a_quo")], { faltantes: ["impugnacion"] })));
    render(<Documentos caso="c1" />);
    const nota = await screen.findByText(/Si algún documento está mal clasificado, corrija su rol\./);
    expect(nota.textContent).toContain("agréguelos a este caso con «Agregar documentos»");
    expect(nota.textContent).toContain("se conservan sus correcciones");
    expect(nota.textContent).not.toContain("suba de nuevo la carpeta completa");
    expect(screen.getByRole("button", { name: "Agregar documentos" })).toBeTruthy();
  });

  it("un caso.json dañado se lee en español y ofrece volver a procesar (#94)", async () => {
    const dañado =
      "No se pudo leer el resultado de la lectura de este caso (caso.json está dañado o es de una versión anterior). Pulse «Procesar los documentos» para volver a leerlos; se pierden los roles que corrigió a mano.";
    base(
      { ok: false, estado: "error", salidas: [], resumen: {}, error: dañado, job_activo: null },
      { "GET /api/casos/c1/resumen": () => ok({ ...resumenCaso(), estado: "error" }) },
    );
    render(<Documentos caso="c1" />);
    expect((await screen.findByRole("alert")).textContent).toBe(dañado);
    expect(screen.queryByText(/validation error|pydantic/i)).toBeNull();
    expect(screen.getByRole("button", { name: "Procesar los documentos" })).toBeTruthy();
  });

  it("avisa antes de iniciar que el config.json del caso no es válido, sin ocultar los documentos ya leídos", async () => {
    const aviso =
      "El config.json del caso «c1» no es válido: max_intentos: debe ser al menos 1. Pida al administrador que lo corrija o lo restaure desde una copia y vuelva a intentar.";
    base({ ...estadoRevision(), ok: false, error: aviso });
    render(<Documentos caso="c1" />);
    expect((await screen.findByRole("alert")).textContent).toContain(aviso);
    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
    expect(screen.queryByText("Los documentos aún no se han leído")).toBeNull();
    expect(screen.queryByText(/La redacción ya inició/)).toBeNull();
    expect(screen.queryByText(/validation error|pydantic/i)).toBeNull();
  });

  it("sin error de configuración no muestra ningún aviso rojo al revisar los documentos", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);
    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("muestra el error de la API y permite reintentar", async () => {
    let intento = 0;
    base(estadoRevision(), {
      "GET /api/casos/c1/estado": () => (++intento === 1 ? fallo(500, "No se pudo leer el estado del caso: boom") : ok(estadoRevision())),
    });
    render(<Documentos caso="c1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("No se pudo leer el estado del caso: boom");
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
  });

  it("si no hay conexión muestra un mensaje claro y no el error técnico del navegador", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<Documentos caso="c1" />);

    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain("No se pudo conectar con el servidor. Revise su conexión e intente de nuevo.");
    expect(alerta.textContent).not.toContain("Failed to fetch");
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeTruthy();
  });

  it("pide solo el resumen de este caso, no la lista completa", async () => {
    const llamadas = base(estadoRevision());
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    const rutas = llamadas.map((l) => l.ruta);
    expect(rutas).toContain("/api/casos/c1/resumen");
    expect(rutas).not.toContain("/api/casos");
    expect(screen.getByText("Radicado 05001408800920260041200")).toBeTruthy();
  });

  it("sigue mostrando los documentos si el resumen falla", async () => {
    base(estadoRevision(), { "GET /api/casos/c1/resumen": () => fallo(500, "boom") });
    render(<Documentos caso="c1" />);

    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "c1", level: 1 })).toBeTruthy();
  });

  it("si el caso no existe lo dice y vuelve a la lista, sin ofrecer reintentar", async () => {
    base(estadoRevision(), { "GET /api/casos/c1/estado": () => fallo(404, "Caso no encontrado.") });
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("No se encontró el caso")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Volver a los casos" }).getAttribute("href")).toBe("#/segunda");
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
    expect(screen.queryByLabelText("Rol de 001.pdf")).toBeNull();
  });

  it("acepta la propuesta de Jev, guarda los roles y la bandeja inicia la redacción", async () => {
    const llamadas = base(estadoRevision(), {
      "PUT /api/casos/c1/revision": () => ok({ ...estadoRevision(), error: null }),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 004.pdf");
    fireEvent.click(screen.getByRole("button", { name: /Aceptar Memorial como rol de 004\.pdf/ }));
    expect((screen.getByLabelText("Rol de 004.pdf") as HTMLSelectElement).value).toBe("memorial");
    expect(screen.getByText(/1 rol cambiado/)).toBeTruthy();

    fireEvent.input(screen.getByLabelText("Accionante"), { target: { value: "ANA PÉREZ" } });
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    const put = llamadas.find((l) => l.metodo === "PUT");
    expect(put?.cuerpo).toEqual({ roles: { d4: "memorial" }, auto: { accionante: "ANA PÉREZ" } });
    expect(llamadas.find((l) => l.metodo === "POST" && l.ruta === "/api/casos/c1/run")?.cuerpo).toEqual({ cmd: "iniciar" });
  });

  it("no inicia si el cambio de roles deja el caso incompleto", async () => {
    const llamadas = base(estadoRevision(), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision(ingesta(DOCS, { faltantes: ["impugnacion"] }))),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 003.pdf");
    fireEvent.change(screen.getByLabelText("Rol de 003.pdf"), { target: { value: "anexo" } });
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    expect((await screen.findByText(/Faltan piezas obligatorias: Impugnación/)).textContent).toContain("Corrija los roles");
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
    expect(location.hash).toBe("#/segunda/c1/documentos");
  });

  it("pide la clave de la API antes de iniciar cuando falta", async () => {
    let clave = false;
    const llamadas = base(estadoRevision(), {
      "GET /api/estado-servidor": () => ok({ ...servidor, api_key: clave }),
      "POST /api/ia/proveedores": () => {
        clave = true;
        return ok({ api_key: true });
      },
      "POST /api/casos/c1/run": () => ok({ job_id: "j2" }),
    });
    estadoServidor.value = { ...servidor, api_key: false };
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const campo = await screen.findByLabelText("Clave de la API");
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);

    fireEvent.input(campo, { target: { value: "sk-ant-prueba" } });
    fireEvent.click(within(document.querySelector("dialog") as HTMLElement).getByRole("button", { name: "Guardar y continuar" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.find((l) => l.ruta === "/api/ia/proveedores")?.cuerpo).toEqual({ tipo: "anthropic", clave: "sk-ant-prueba" });
  });

  it("con la clave de la administración lista no hay ninguna pregunta por claves: inicia directo", async () => {
    const llamadas = base(estadoRevision(), { "POST /api/casos/c1/run": () => ok({ job_id: "j2" }) });
    estadoServidor.value = servidor;
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(screen.queryByLabelText("Clave de la API")).toBeNull();
    expect(llamadas.some((l) => l.ruta === "/api/ia/proveedores")).toBe(false);
  });

  it("si la administración no configuró la clave lo dice junto al botón, y al iniciar explica quién debe corregirlo y deja usar uno propio", async () => {
    const mensaje = "La administración todavía no configuró la clave de Anthropic. Avise al administrador del sistema, o agregue su propio proveedor.";
    let clave = false;
    const sin = (): EstadoServidor => ({ ...servidor, api_key: clave, clave_estado: clave ? "lista" : "sin_clave", clave_mensaje: clave ? null : mensaje });
    const llamadas = base(estadoRevision(), {
      "GET /api/estado-servidor": () => ok(sin()),
      "POST /api/ia/proveedores": () => {
        clave = true;
        return ok({});
      },
      "POST /api/casos/c1/run": () => ok({ job_id: "j2" }),
    });
    estadoServidor.value = sin();
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    expect(screen.getByText(mensaje)).toBeTruthy();
    expect(screen.queryByText(/Se envía el texto de los documentos/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const campo = await screen.findByLabelText("Clave de la API");
    const dialogo = campo.closest("dialog") as HTMLElement;
    expect(dialogo.querySelector("h2")?.textContent).toBe("No hay una clave lista para redactar");
    expect(dialogo.textContent).toContain(mensaje);
    expect(dialogo.textContent).toContain("Mientras tanto puede agregar su propio proveedor y usarlo desde ya.");
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
    fireEvent.input(campo, { target: { value: "sk-ant-prueba" } });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Guardar y continuar" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
  });

  it("si la administración no permite proveedores propios, el diálogo solo explica y no pide ninguna clave", async () => {
    const mensaje = "La administración configuró la clave de Anthropic en un archivo que no se puede leer. Avise al administrador del sistema.";
    const sin: EstadoServidor = { ...servidor, api_key: false, clave_estado: "ilegible", clave_mensaje: mensaje, propios_permitidos: false };
    base(estadoRevision(), { "GET /api/estado-servidor": () => ok(sin) });
    estadoServidor.value = sin;
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const dialogo = (await screen.findByRole("heading", { name: "No hay una clave lista para redactar" })).closest("dialog") as HTMLElement;
    expect(within(dialogo).queryByLabelText("Clave de la API")).toBeNull();
    expect(dialogo.textContent).toContain("Este servidor no permite proveedores propios: hace falta que la administración corrija la clave.");
    expect(within(dialogo).getByRole("button", { name: "Entendido" })).toBeTruthy();
  });

  it("con una clave propia en uso la frase dice que se envía con su propia clave", async () => {
    base(estadoRevision());
    estadoServidor.value = { ...servidor, clave_origen: "propio" };
    render(<Documentos caso="c1" />);
    expect((await screen.findByText(/Redactar apertura y consideraciones/)).textContent).toBe(
      "Redactar apertura y consideraciones con Sonnet 5.5 tarda unos minutos y se detiene antes de la decisión. Se envía el texto de los documentos a Anthropic, con su propia clave.",
    );
  });

  it("con Gemini activo pide la clave de Gemini aunque haya clave de Anthropic", async () => {
    let clave = false;
    const gemini = (): EstadoServidor => ({ ...servidor, proveedor: "gemini", modelo: "gemini-4-argon", gemini_key: clave });
    const llamadas = base(estadoRevision(), {
      "GET /api/estado-servidor": () => ok(gemini()),
      "POST /api/ia/proveedores": () => {
        clave = true;
        return ok({ gemini_key: true });
      },
      "POST /api/casos/c1/run": () => ok({ job_id: "j3" }),
    });
    estadoServidor.value = gemini();
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const campo = await screen.findByLabelText("Clave de la API");
    const dialogo = campo.closest("dialog") as HTMLElement;
    expect(dialogo.textContent).toContain("la clave de la API de Gemini");
    fireEvent.click(await within(dialogo).findByRole("button", { name: "Guardar y continuar" }));
    expect(await within(dialogo).findByText("Escriba la clave de la API de Gemini.")).toBeTruthy();

    fireEvent.input(campo, { target: { value: "AIza-prueba" } });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Guardar y continuar" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.filter((l) => l.ruta === "/api/ia/proveedores").map((l) => l.cuerpo)).toEqual([{ tipo: "gemini", clave: "AIza-prueba" }]);
  });

  it("con Gemini activo y su clave lista no pide la de Anthropic", async () => {
    const gemini: EstadoServidor = { ...servidor, proveedor: "gemini", api_key: false, gemini_key: true };
    base(estadoRevision(), { "GET /api/estado-servidor": () => ok(gemini), "POST /api/casos/c1/run": () => ok({ job_id: "j4" }) });
    estadoServidor.value = gemini;
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
  });

  it("pide la clave del proveedor que resuelve el caso aunque el servidor muestre otro", async () => {
    const llamadas = base({ ...estadoRevision(), proveedor_llm: "gemini" }, { "POST /api/casos/c1/run": () => ok({ job_id: "j5" }) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const campo = await screen.findByLabelText("Clave de la API");
    expect((campo.closest("dialog") as HTMLElement).textContent).toContain("la clave de la API de Gemini");
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
  });

  it("con la clave del proveedor del caso no pide la del proveedor del servidor", async () => {
    const gemini: EstadoServidor = { ...servidor, proveedor: "gemini", gemini_key: false };
    base({ ...estadoRevision(), proveedor_llm: "anthropic" }, { "GET /api/estado-servidor": () => ok(gemini), "POST /api/casos/c1/run": () => ok({ job_id: "j6" }) });
    estadoServidor.value = gemini;
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
  });

  it("con el proveedor del caso en fake no pide ninguna clave", async () => {
    const sinClaves: EstadoServidor = { ...servidor, api_key: false };
    base({ ...estadoRevision(), proveedor_llm: "fake" }, { "GET /api/estado-servidor": () => ok(sinClaves), "POST /api/casos/c1/run": () => ok({ job_id: "j7" }) });
    estadoServidor.value = sinClaves;
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
  });

  describe("la frase junto a «Iniciar redacción» dice a quién se envía el expediente", () => {
    const frase = async () => (await screen.findByText(/Redactar apertura y consideraciones/)).textContent;

    it("con el proveedor y el modelo del servidor nombra el modelo y al proveedor que recibe el texto", async () => {
      base(estadoRevision());
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      expect(await frase()).toBe("Redactar apertura y consideraciones con Sonnet 5.5 tarda unos minutos y se detiene antes de la decisión. Se envía el texto de los documentos a Anthropic, con la clave que configuró la administración.");
    });

    it("si el caso fija otro proveedor y modelo (config.json), nombra los del caso y no los del servidor", async () => {
      base({ ...estadoRevision(), proveedor_llm: "gemini", modelo_llm: "gemini-4-argon" });
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      const texto = await frase();
      expect(texto).toContain("con Gemini 4 Argon");
      expect(texto).toContain("a Gemini (Google).");
      expect(texto).not.toContain("con la clave");
      expect(texto).not.toContain("Sonnet");
      expect(texto).not.toContain("Anthropic");
    });

    it("si el proveedor del caso no es el activo pero la administración dejó su clave lista, lo dice; con una clave propia activa dice que es propia", async () => {
      base({ ...estadoRevision(), proveedor_llm: "gemini", modelo_llm: "gemini-4-argon" });
      estadoServidor.value = { ...servidor, gemini_key: true };
      const { unmount } = render(<Documentos caso="c1" />);
      expect(await frase()).toContain("a Gemini (Google), con la clave que configuró la administración.");
      unmount();
      estadoServidor.value = { ...servidor, proveedor: "gemini", gemini_key: true, clave_origen: "propio" };
      render(<Documentos caso="c1" />);
      expect(await frase()).toContain("a Gemini (Google), con su propia clave.");
    });

    it("si el caso fija otro modelo del mismo proveedor, nombra ese modelo", async () => {
      base({ ...estadoRevision(), proveedor_llm: "anthropic", modelo_llm: "claude-haiku-5-5" });
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      const texto = await frase();
      expect(texto).toContain("con Haiku 5.5");
      expect(texto).not.toContain("Sonnet");
    });

    it("con el proveedor de prueba no dice que se envíe nada ni nombra un modelo del servidor", async () => {
      base({ ...estadoRevision(), proveedor_llm: "fake", modelo_llm: "claude-sonnet-5-5" });
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      const texto = await frase();
      expect(texto).toBe("Redactar apertura y consideraciones con el proveedor de prueba tarda unos minutos y se detiene antes de la decisión.");
    });

    it("tras guardar cambios sigue nombrando el proveedor y el modelo del caso aunque la respuesta del guardado no los traiga", async () => {
      base(
        { ...estadoRevision(), proveedor_llm: "gemini", modelo_llm: "gemini-4-argon" },
        { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) },
      );
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      expect(await frase()).toContain("con Gemini 4 Argon");
      fireEvent.change(await screen.findByRole("combobox", { name: "Rol de 004.pdf" }), { target: { value: "memorial" } });
      fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
      await waitFor(() => expect(toasts.value.map((t) => t.texto)).toContain("Cambios guardados."));
      const texto = await frase();
      expect(texto).toContain("con Gemini 4 Argon");
      expect(texto).toContain("a Gemini (Google).");
      expect(texto).not.toContain("Sonnet");
    });

    it("tras guardar cambios un caso de prueba sigue sin anunciar ningún envío", async () => {
      base({ ...estadoRevision(), proveedor_llm: "fake", modelo_llm: "claude-sonnet-5-5" }, { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      expect(await frase()).toContain("con el proveedor de prueba");
      fireEvent.change(await screen.findByRole("combobox", { name: "Rol de 004.pdf" }), { target: { value: "memorial" } });
      fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
      await waitFor(() => expect(toasts.value.map((t) => t.texto)).toContain("Cambios guardados."));
      expect(await frase()).not.toContain("Se envía");
    });

    it("si las preferencias de IA cambian con la pantalla abierta (panel de Configuración), vuelve a preguntar por el modelo y el proveedor del caso", async () => {
      let efectivo: Partial<EstadoCaso> = { proveedor_llm: "anthropic", modelo_llm: "claude-sonnet-5-5" };
      instalar({
        "GET /api/casos/c1/estado": () => ok({ ...estadoRevision(), ...efectivo }),
        "GET /api/casos/c1/resumen": () => ok(resumenCaso()),
        "GET /api/estado-servidor": () => ok(servidor),
      });
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      expect(await frase()).toContain("con Sonnet 5.5");

      efectivo = { proveedor_llm: "anthropic", modelo_llm: "claude-haiku-5-5" };
      act(() => void (estadoServidor.value = { ...servidor, modelo: "claude-haiku-5-5" }));
      await waitFor(async () => expect(await frase()).toContain("con Haiku 5.5"));

      efectivo = { proveedor_llm: "gemini", modelo_llm: "gemini-4-argon" };
      act(() => void (estadoServidor.value = { ...servidor, proveedor: "gemini", modelo: "gemini-4-argon" }));
      await waitFor(async () => expect(await frase()).toContain("a Gemini (Google), con la clave que configuró la administración."));
      expect(await frase()).toContain("con Gemini 4 Argon");
    });

    it("si el servidor no informa el modelo del caso (config ilegible) conserva el del servidor", async () => {
      base({ ...estadoRevision(), proveedor_llm: null, modelo_llm: null });
      estadoServidor.value = servidor;
      render(<Documentos caso="c1" />);
      expect(await frase()).toContain("con Sonnet 5.5");
    });
  });

  it("al cerrar con Escape el diálogo de la clave devuelve el foco a «Iniciar redacción»", async () => {
    base(estadoRevision(), { "GET /api/estado-servidor": () => ok({ ...servidor, api_key: false }) });
    estadoServidor.value = { ...servidor, api_key: false };
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    const iniciar = screen.getByRole("button", { name: "Iniciar redacción" }) as HTMLButtonElement;
    new MutationObserver(() => {
      if (!iniciar.disabled || document.activeElement !== iniciar) return;
      iniciar.disabled = false;
      iniciar.blur();
      iniciar.disabled = true;
    }).observe(iniciar, { attributes: true, attributeFilter: ["disabled"] });

    iniciar.focus();
    fireEvent.click(iniciar);
    const campo = await screen.findByLabelText("Clave de la API");
    await waitFor(() => expect(document.activeElement).toBe(campo));

    fireEvent.keyDown(campo, { key: "Escape" });
    await waitFor(() => expect(document.querySelector("dialog")?.hasAttribute("open")).toBe(false));
    expect(document.activeElement).toBe(iniciar);
  });

  it("avisa cuando ya hay una ejecución en curso (409)", async () => {
    base(estadoRevision(), { "POST /api/casos/c1/run": () => fallo(409, "Ya hay una ejecución en curso para este caso.") });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    expect(await screen.findByText("Ya hay una ejecución en curso para este caso.")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Ver el proceso" })[0]?.getAttribute("href")).toBe("#/segunda/c1/proceso");
    expect(location.hash).toBe("#/segunda/c1/documentos");
  });

  it("con un job activo no muestra el error transitorio del estado", async () => {
    base(
      {
        ...estadoRevision(),
        estado: "error",
        error: "El proceso quedó a medias en apertura. Use continuar para reanudarlo.",
        job_activo: "j1",
      },
      { "GET /api/jobs/j1": () => ok({ id: "j1", caso: "c1", cmd: "iniciar", estado: "corriendo", error: null }) },
    );
    render(<Documentos caso="c1" />);

    expect((await screen.findAllByText("Hay una ejecución en curso para este caso.")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/El proceso quedó a medias en apertura/)).toBeNull();
  });

  it("con estado corriendo muestra solo el aviso en curso", async () => {
    base(
      { ...estadoRevision(), estado: "corriendo", error: null, job_activo: "j1" },
      { "GET /api/jobs/j1": () => ok({ id: "j1", caso: "c1", cmd: "iniciar", estado: "corriendo", error: null }) },
    );
    render(<Documentos caso="c1" />);

    expect((await screen.findAllByText("Hay una ejecución en curso para este caso.")).length).toBeGreaterThan(0);
    expect(screen.queryByRole("alert")).toBeNull();
    expect((screen.getByLabelText("Rol de 001.pdf") as HTMLSelectElement).disabled).toBe(true);
  });

  it("ofrece procesar un caso sin iniciar y muestra los documentos al terminar", async () => {
    let leido = false;
    const llamadas = base(
      { ok: true, estado: "sin_iniciar", salidas: [], resumen: {}, error: null, job_activo: null },
      {
        "GET /api/casos/c1/estado": () => ok(leido ? estadoRevision() : { ok: true, estado: "sin_iniciar", salidas: [], resumen: {}, error: null, job_activo: null }),
        "POST /api/casos/c1/run": () => ok({ job_id: "j3" }),
        "GET /api/jobs/j3": () => {
          leido = true;
          return ok({ id: "j3", caso: "c1", cmd: "nuevo", estado: "terminado", error: null });
        },
      },
    );
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Procesar los documentos" }));
    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
    expect(llamadas.find((l) => l.metodo === "POST")?.cuerpo).toEqual({ cmd: "nuevo" });
  });

  it("dice «Expediente leído.» una sola vez, cuando el servidor confirma que el trabajo terminó", async () => {
    let leido = false;
    base(
      { ok: true, estado: "sin_iniciar", salidas: [], resumen: {}, error: null, job_activo: null },
      {
        "GET /api/casos/c1/estado": () => ok(leido ? estadoRevision() : { ok: true, estado: "sin_iniciar", salidas: [], resumen: {}, error: null, job_activo: null }),
        "POST /api/casos/c1/run": () => ok({ job_id: "j3" }),
        "GET /api/jobs/j3": () => {
          leido = true;
          return ok({ id: "j3", caso: "c1", cmd: "nuevo", estado: "terminado", error: null, resultado: { ok: true } });
        },
      },
    );
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Procesar los documentos" }));
    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
    expect(toasts.value.map((t) => t.texto)).toEqual(["Expediente leído."]);
    expect(screen.queryByText(/No se pudo confirmar la lectura/)).toBeNull();
  });

  it("si el servidor ya no tiene el trabajo de lectura no dice que el expediente se leyó y muestra lo guardado", async () => {
    const llamadas = base(
      { ok: true, estado: "sin_iniciar", salidas: [], resumen: {}, error: null, job_activo: null },
      {
        "POST /api/casos/c1/run": () => ok({ job_id: "j3" }),
        "GET /api/jobs/j3": () => fallo(404, "Job no encontrado."),
      },
    );
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Procesar los documentos" }));
    expect(await screen.findByText(/No se pudo confirmar la lectura del expediente: el servidor ya no tiene ese trabajo/)).toBeTruthy();
    expect(toasts.value).toEqual([]);
    expect(screen.queryByText("Expediente leído.")).toBeNull();
    expect(screen.getByRole("heading", { name: "Los documentos aún no se han leído" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Procesar los documentos" })).toBeTruthy();
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "nuevo" }]);
  });

  it("si se pierde el trabajo de una nueva lectura conserva lo que había sin guardar", async () => {
    base(estadoRevision(), {
      "POST /api/casos/c1/run": () => ok({ job_id: "j8" }),
      "GET /api/jobs/j8": () => fallo(404, "Job no encontrado."),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 004.pdf");
    fireEvent.click(screen.getByRole("button", { name: /Aceptar Memorial como rol de 004\.pdf/ }));
    fireEvent.click(screen.getByRole("button", { name: "Volver a leer el expediente" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a leer el expediente?" })).closest("dialog") as HTMLElement;
    fireEvent.click(within(dialogo).getByRole("button", { name: "Volver a leer" }));

    expect(await screen.findByText(/No se pudo confirmar la lectura del expediente/)).toBeTruthy();
    expect(toasts.value).toEqual([]);
    expect((screen.getByLabelText("Rol de 004.pdf") as HTMLSelectElement).value).toBe("memorial");
    expect(screen.getByText(/1 rol cambiado/)).toBeTruthy();
  });

  const SIN_LEER: EstadoCaso = { ok: true, estado: "sin_iniciar", salidas: [], resumen: {}, error: null, job_activo: null };
  const TRABAJO = ["el borrador", "la decisión del juez", "el fallo con sus documentos"];
  const MENSAJE_NUEVO =
    "Este caso ya tiene el borrador, la decisión del juez y el fallo con sus documentos. Volver a procesar los documentos los descarta; antes se guarda una copia del caso en la papelera, donde se puede recuperar durante 30 días.";
  const conflictoDescarte = (mensaje = MENSAJE_NUEVO): Salida => ({ estado: 409, cuerpo: { detail: { codigo: "trabajo_previo", mensaje, trabajo: TRABAJO } } });
  const terminado = (): EstadoCaso => ({ ...estadoRevision(), estado: "terminado", salidas: ["trabajo/previo.docx"], ingesta: ingesta(DOCS) });

  it("si procesar responde 409 por trabajo previo, recarga y pide confirmar antes de descartar", async () => {
    let avanzo = false;
    let jobs = 0;
    const llamadas = base(SIN_LEER, {
      "GET /api/casos/c1/estado": () => ok(avanzo ? terminado() : SIN_LEER),
      "POST /api/casos/c1/run": (cuerpo) => {
        if ((cuerpo as { descartar?: boolean }).descartar) {
          jobs += 1;
          return ok({ job_id: "j9" });
        }
        avanzo = true;
        return conflictoDescarte();
      },
      "GET /api/jobs/j9": () => ok({ id: "j9", caso: "c1", cmd: "nuevo", estado: "terminado", error: null, resultado: { ok: true, papelera: "c1@20261118T200000000000Z" } }),
    });
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Procesar los documentos" }));
    const titulo = await screen.findByRole("heading", { name: "¿Volver a procesar los documentos?" });
    const dialogo = titulo.closest("dialog") as HTMLElement;
    expect(within(dialogo).getByText(MENSAJE_NUEVO)).toBeTruthy();
    expect(within(dialogo).getByText(/Si este caso avanzó en otra pestaña o ventana, cancele/)).toBeTruthy();
    // La pantalla ya cambió a la rama con ingesta y el diálogo no se perdió con la recarga.
    expect(await screen.findByLabelText("Rol de 001.pdf")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "¿Volver a procesar los documentos?" })).toBeTruthy();
    expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/estado").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText("Ya hay una ejecución en curso para este caso.")).toBeNull();
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "nuevo" }]);

    fireEvent.click(within(dialogo).getByRole("button", { name: "Descartar y volver a procesar" }));
    await waitFor(() => expect(jobs).toBe(1));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "nuevo" }, { cmd: "nuevo", descartar: true }]);
    await waitFor(() => expect(toasts.value.map((t) => t.texto)).toEqual([expect.stringMatching(/Lo anterior se descartó y una copia del caso quedó en la papelera durante 30 días \(c1@20261118T200000000000Z\)/)]));
  });

  it("cancelar el descarte no envía nada", async () => {
    const llamadas = base(SIN_LEER, { "POST /api/casos/c1/run": () => conflictoDescarte() });
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Procesar los documentos" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a procesar los documentos?" })).closest("dialog") as HTMLElement;
    expect(document.activeElement).toBe(within(dialogo).getByRole("button", { name: "Cancelar" }));
    fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));

    await waitFor(() => expect(dialogo.hasAttribute("open")).toBe(false));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "nuevo" }]);
    expect(location.hash).toBe("#/segunda/c1/documentos");
  });

  it("si el descarte confirmado falla, lo dice y no vuelve a abrir el diálogo", async () => {
    base(SIN_LEER, {
      "POST /api/casos/c1/run": (cuerpo) => ((cuerpo as { descartar?: boolean }).descartar ? fallo(500, "Disco lleno.") : conflictoDescarte()),
    });
    render(<Documentos caso="c1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Procesar los documentos" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a procesar los documentos?" })).closest("dialog") as HTMLElement;
    fireEvent.click(within(dialogo).getByRole("button", { name: "Descartar y volver a procesar" }));

    expect(await screen.findByText("Disco lleno.")).toBeTruthy();
    expect(dialogo.hasAttribute("open")).toBe(false);
  });

  const perdido = (extra: Partial<EstadoCaso> = {}): EstadoCaso => ({
    ...estadoRevision(),
    salidas: ["trabajo/previo.docx", "02SegundaInstancia/C01Principal/003FalloSegunda1.docx"],
    historial_perdido: true,
    trabajo_previo: ["la decisión del juez"],
    ...extra,
  });

  it("con el historial perdido avisa, deja los roles de solo lectura y pide confirmar antes de iniciar", async () => {
    const llamadas = base(perdido(), { "POST /api/casos/c1/run": () => ok({ job_id: "j7" }) });
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Este caso perdió su historial de redacción")).toBeTruthy();
    expect(screen.getByText(/Tiene la decisión del juez de una redacción anterior/)).toBeTruthy();
    expect(screen.getByText(/antes se guarda una copia del caso en la papelera/)).toBeTruthy();
    expect(screen.queryByText(/La redacción ya inició/)).toBeNull();
    expect((screen.getByLabelText("Rol de 001.pdf") as HTMLSelectElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const titulo = await screen.findByRole("heading", { name: "¿Iniciar la redacción de nuevo?" });
    const dialogo = titulo.closest("dialog") as HTMLElement;
    expect(within(dialogo).getByText(/Este caso tiene la decisión del juez de una redacción anterior cuyo historial se perdió\. Iniciar la redacción los descarta; antes se guarda una copia/)).toBeTruthy();
    expect(screen.queryByLabelText("Clave de la API")).toBeNull();
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);

    fireEvent.click(within(dialogo).getByRole("button", { name: "Descartar e iniciar" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", descartar: true }]);
  });

  it("cancelar el descarte de «Iniciar redacción» no envía nada y la confirmación no se arrastra", async () => {
    const llamadas = base(perdido(), { "POST /api/casos/c1/run": () => ok({ job_id: "j7" }) });
    render(<Documentos caso="c1" />);

    await screen.findByText("Este caso perdió su historial de redacción");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Iniciar la redacción de nuevo?" })).closest("dialog") as HTMLElement;
    fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(dialogo.hasAttribute("open")).toBe(false));
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    expect(await screen.findByRole("heading", { name: "¿Iniciar la redacción de nuevo?" })).toBeTruthy();
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
  });

  it("confirmar el descarte de «Iniciar redacción» conserva la confirmación a través del diálogo de la clave", async () => {
    let clave = false;
    const llamadas = base(perdido(), {
      "GET /api/estado-servidor": () => ok({ ...servidor, api_key: clave }),
      "POST /api/ia/proveedores": () => {
        clave = true;
        return ok({ api_key: true });
      },
      "POST /api/casos/c1/run": () => ok({ job_id: "j7" }),
    });
    estadoServidor.value = { ...servidor, api_key: false };
    render(<Documentos caso="c1" />);

    await screen.findByText("Este caso perdió su historial de redacción");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Iniciar la redacción de nuevo?" })).closest("dialog") as HTMLElement;
    fireEvent.click(within(dialogo).getByRole("button", { name: "Descartar e iniciar" }));

    const campo = await screen.findByLabelText("Clave de la API");
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
    fireEvent.input(campo, { target: { value: "sk-ant-prueba" } });
    fireEvent.click(within(campo.closest("dialog") as HTMLElement).getByRole("button", { name: "Guardar y continuar" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", descartar: true }]);
  });

  it("si el servidor responde 409 de descarte a «Iniciar redacción» (estado viejo), recarga y pide confirmar", async () => {
    const llamadas = base(estadoRevision(), {
      "POST /api/casos/c1/run": () => conflictoDescarte("Este caso tiene el borrador de una redacción anterior cuyo historial se perdió. Iniciar la redacción los descarta; antes se guarda una copia."),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Iniciar la redacción de nuevo?" })).closest("dialog") as HTMLElement;
    expect(within(dialogo).getByText(/Este caso tiene el borrador de una redacción anterior/)).toBeTruthy();
    expect(screen.queryByText("Ya hay una ejecución en curso para este caso.")).toBeNull();
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar" }]);
  });

  it("con un hilo dañado ofrece volver a procesar los documentos", async () => {
    let jobs = 0;
    const llamadas = base(
      {
        ok: false,
        estado: "error",
        salidas: ["trabajo/previo.docx"],
        resumen: null,
        error: "El historial de redacción de este caso (hilo.sqlite) está dañado y no se puede leer.",
        job_activo: null,
        ingesta: ingesta(DOCS),
        historial_perdido: true,
        trabajo_previo: ["el borrador"],
      },
      {
        "POST /api/casos/c1/run": (cuerpo) => {
          if ((cuerpo as { descartar?: boolean }).descartar) {
            jobs += 1;
            return ok({ job_id: "j8" });
          }
          return conflictoDescarte();
        },
        "GET /api/jobs/j8": () => ok({ id: "j8", caso: "c1", cmd: "nuevo", estado: "terminado", error: null }),
      },
    );
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Este caso perdió su historial de redacción")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Volver a procesar los documentos" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a procesar los documentos?" })).closest("dialog") as HTMLElement;
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "nuevo" }]);

    fireEvent.click(within(dialogo).getByRole("button", { name: "Descartar y volver a procesar" }));
    await waitFor(() => expect(jobs).toBe(1));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "nuevo" }, { cmd: "nuevo", descartar: true }]);
  });

  it("sin historial perdido no muestra el aviso ni el diálogo", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    expect(screen.queryByText("Este caso perdió su historial de redacción")).toBeNull();
    expect(screen.queryByRole("heading", { name: "¿Iniciar la redacción de nuevo?" })).toBeNull();
    expect((screen.getByLabelText("Rol de 001.pdf") as HTMLSelectElement).disabled).toBe(false);
  });

  it("deja la clasificación en solo lectura cuando la redacción ya inició", async () => {
    base({ ...estadoRevision(), estado: "esperando_decision", ingesta: ingesta(DOCS), resumen: { alertas: [] } as EstadoCaso["resumen"] });
    render(<Documentos caso="c1" />);

    const rol = (await screen.findByLabelText("Rol de 001.pdf")) as HTMLSelectElement;
    expect(rol.disabled).toBe(true);
    expect(screen.getByRole("link", { name: "Ver el borrador" }).getAttribute("href")).toBe("#/segunda/c1/borrador");
    expect(screen.queryByRole("button", { name: "Iniciar redacción" })).toBeNull();
  });
});

const SIN_JEV = { jev_rol: null, jev_confianza: null, jev_umbral: null };
const paraRevisar = (n: number, extra: Partial<DocResumen> = {}) => doc(n, "otro", { revisar: true, evidencia: "Cartas del a quo", ...SIN_JEV, ...extra });
const conRevisar = (ids: number[] = [5]) =>
  ingesta([...DOCS, ...ids.map((n) => paraRevisar(n))], { docs_revisar: ids.map((n) => `d${n}`) });
const filaDe = (nombre: string) => screen.getByLabelText(`Rol de ${nombre}`).closest("li") as HTMLElement;
const dialogoRevisar = async () =>
  (await screen.findByRole("heading", { name: "Hay documentos para revisar" })).closest("dialog") as HTMLElement;
const CONFIRMAR = { name: "Es de este caso: confirmar" };

describe("Documentos para revisar", () => {
  it("marca «Para revisar» distinto de «Ajeno»: el documento sigue incluido, con su rol, y explica el motivo", async () => {
    const res = ingesta([...DOCS, paraRevisar(5), doc(6, "otro", { ajeno: true, ...SIN_JEV })], { docs_revisar: ["d5"], docs_ajenos: ["d6"] });
    base(estadoRevision(res));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    const revisar = within(filaDe("005.pdf"));
    expect(revisar.getByText("Para revisar")).toBeTruthy();
    expect(revisar.queryByText("Ajeno")).toBeNull();
    expect(revisar.getByText(/encabezado es de otro radicado.*nombra a las partes.*marca/)).toBeTruthy();
    expect((screen.getByLabelText("Rol de 005.pdf") as HTMLSelectElement).disabled).toBe(false);
    expect((screen.getByLabelText("Rol de 005.pdf") as HTMLSelectElement).value).toBe("otro");
    expect(revisar.getByRole("checkbox", CONFIRMAR)).toBeTruthy();

    const ajeno = within(filaDe("006.pdf"));
    expect(ajeno.getByText("Ajeno")).toBeTruthy();
    expect(ajeno.queryByText("Para revisar")).toBeNull();
    expect(ajeno.queryByRole("checkbox", CONFIRMAR)).toBeNull();
    expect(within(filaDe("001.pdf")).queryByText("Para revisar")).toBeNull();
  });

  it("un documento ajeno dice qué radicado declara y que no llega al modelo, y se puede conservar con una casilla", async () => {
    const motivo = "Sus radicados (2027-00999) no corresponden al caso 050014088033202700001; se trata como ajeno: no se entrega al modelo.";
    const res = ingesta([...DOCS, doc(6, "memorial", { ajeno: true, motivo_pertenencia: motivo, ...SIN_JEV })], { docs_ajenos: ["d6"] });
    const llamadas = base(estadoRevision(res), { "PUT /api/casos/c1/revision": () => ok(estadoRevision(ingesta(DOCS))) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 006.pdf");
    const fila = within(filaDe("006.pdf"));
    expect(fila.getByText("Ajeno")).toBeTruthy();
    expect(fila.getByText(motivo)).toBeTruthy();
    fireEvent.click(fila.getByRole("checkbox", { name: "No es ajeno: conservar" }));
    expect(fila.getByText("Confirmado al guardar: se entrega al modelo.")).toBeTruthy();
    expect(fila.queryByText(motivo)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ roles: { d6: "memorial" } }));
  });

  it("un documento ajeno de un caso guardado antes de esta versión sigue diciendo que no llega al modelo", async () => {
    const res = ingesta([...DOCS, doc(6, "otro", { ajeno: true, ...SIN_JEV })], { docs_ajenos: ["d6"] });
    base(estadoRevision(res));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 006.pdf");
    expect(within(filaDe("006.pdf")).getByText("Sus radicados no corresponden a este caso: no se entrega al modelo.")).toBeTruthy();
  });

  it("un documento para revisar con motivo propio lo muestra en lugar del texto general", async () => {
    const motivo = "Sus CUIs (05001408803320270000900) difieren en un solo dígito del radicado del caso 050014088033202700001.";
    const res = ingesta([...DOCS, paraRevisar(5, { motivo_pertenencia: motivo })], { docs_revisar: ["d5"] });
    base(estadoRevision(res));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    expect(within(filaDe("005.pdf")).getByText(motivo)).toBeTruthy();
  });

  it("confirmar reenvía el rol del documento y, al guardar, deja de estar para revisar", async () => {
    const confirmado = ingesta([...DOCS, paraRevisar(5, { rol_origen: "usuario", revisar: false })]);
    const llamadas = base(estadoRevision(conRevisar()), { "PUT /api/casos/c1/revision": () => ok(estadoRevision(confirmado)) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    fireEvent.click(within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR));
    expect((within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText(/1 rol cambiado/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(within(filaDe("005.pdf")).queryByText("Para revisar")).toBeNull());
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ roles: { d5: "otro" } });
    expect(within(filaDe("005.pdf")).queryByRole("checkbox", CONFIRMAR)).toBeNull();
  });

  it("desmarcar la confirmación deshace el cambio", async () => {
    base(estadoRevision(conRevisar()));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    const casilla = within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR) as HTMLInputElement;
    fireEvent.click(casilla);
    fireEvent.click(casilla);
    expect(casilla.checked).toBe(false);
    expect(screen.queryByRole("button", { name: "Guardar cambios" })).toBeNull();
  });

  it("elegir el rol que ya tenía también confirma el documento", async () => {
    base(estadoRevision(conRevisar()));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    fireEvent.change(screen.getByLabelText("Rol de 005.pdf"), { target: { value: "anexo" } });
    fireEvent.change(screen.getByLabelText("Rol de 005.pdf"), { target: { value: "otro" } });
    expect((within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR) as HTMLInputElement).checked).toBe(true);
  });

  it("al iniciar con documentos sin confirmar pide confirmación, los lista y no bloquea", async () => {
    const llamadas = base(estadoRevision(conRevisar([5, 6])), { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const dialogo = within(await dialogoRevisar());
    expect(dialogo.getByText("005.pdf")).toBeTruthy();
    expect(dialogo.getByText("006.pdf")).toBeTruthy();
    expect(dialogo.queryByText("001.pdf")).toBeNull();
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);

    fireEvent.click(dialogo.getByRole("button", { name: "Continuar de todos modos" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.find((l) => l.ruta === "/api/casos/c1/run")?.cuerpo).toEqual({ cmd: "iniciar" });
    expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
  });

  it("«Volver a revisar» cierra el diálogo sin iniciar", async () => {
    const llamadas = base(estadoRevision(conRevisar()));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const dialogo = await dialogoRevisar();
    fireEvent.click(within(dialogo).getByRole("button", { name: "Volver a revisar" }));

    await waitFor(() => expect(dialogo.hasAttribute("open")).toBe(false));
    expect(screen.queryByRole("heading", { name: "Hay documentos para revisar" })).toBeNull();
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
    expect(location.hash).toBe("#/segunda/c1/documentos");
  });

  it("solo lista los que siguen sin confirmar", async () => {
    base(estadoRevision(conRevisar([5, 6])), { "PUT /api/casos/c1/revision": () => ok(estadoRevision(conRevisar([6]))) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    fireEvent.click(within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR));
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    const dialogo = within(await dialogoRevisar());
    expect(dialogo.getByText("006.pdf")).toBeTruthy();
    expect(dialogo.queryByText("005.pdf")).toBeNull();
  });

  it("si todos los documentos para revisar están confirmados no pregunta: guarda y redacta", async () => {
    const llamadas = base(estadoRevision(conRevisar()), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision(ingesta([...DOCS, paraRevisar(5, { revisar: false, rol_origen: "usuario" })]))),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    fireEvent.click(within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR));
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(screen.queryByRole("heading", { name: "Hay documentos para revisar" })).toBeNull();
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ roles: { d5: "otro" } });
  });

  it("sin documentos para revisar inicia directamente", async () => {
    const llamadas = base(estadoRevision(), { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(screen.queryByRole("heading", { name: "Hay documentos para revisar" })).toBeNull();
    expect(llamadas.some((l) => l.ruta === "/api/casos/c1/run")).toBe(true);
  });

  it("tras confirmar el diálogo, la clave faltante se pide una sola vez y no se vuelve a preguntar por los documentos", async () => {
    let clave = false;
    const llamadas = base(estadoRevision(conRevisar()), {
      "GET /api/estado-servidor": () => ok({ ...servidor, api_key: clave }),
      "POST /api/ia/proveedores": () => {
        clave = true;
        return ok({ api_key: true });
      },
      "POST /api/casos/c1/run": () => ok({ job_id: "j2" }),
    });
    estadoServidor.value = { ...servidor, api_key: false };
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    fireEvent.click(within(await dialogoRevisar()).getByRole("button", { name: "Continuar de todos modos" }));
    const campo = await screen.findByLabelText("Clave de la API");
    fireEvent.input(campo, { target: { value: "sk-ant-prueba" } });
    fireEvent.click(within(campo.closest("dialog") as HTMLElement).getByRole("button", { name: "Guardar y continuar" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/run")).toHaveLength(1);
  });
});

describe("Piezas obligatorias sin texto legible", () => {
  const cuerpoDe = (llamadas: Llamada[]) => llamadas.filter((l) => l.metodo === "POST" && l.ruta === "/api/casos/c1/run").map((l) => l.cuerpo);
  const ciega = (d: DocResumen): DocResumen => ({ ...d, paginas_sin_texto: d.paginas });
  const conCiegas = (ids: number[], extra: Partial<ResumenIngesta> = {}) =>
    ingesta(
      DOCS.map((d) => (ids.includes(Number(d.doc_id.slice(1))) ? ciega(d) : d)),
      { obligatorios_sin_texto: ids.map((n) => `d${n}`), ...extra },
    );
  const dialogoSinTexto = async () =>
    (await screen.findByRole("heading", { name: "Piezas obligatorias sin texto legible" })).closest("dialog") as HTMLElement;
  const iniciar = () => fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

  it("no marca en verde la pieza que no se puede leer: la señala y avisa que se pedirá confirmar", async () => {
    base(estadoRevision(conCiegas([2])));
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Hay piezas obligatorias sin texto legible")).toBeTruthy();
    expect(screen.queryByText("Están las piezas obligatorias")).toBeNull();
    expect(screen.queryByText("Faltan piezas obligatorias")).toBeNull();
    expect(screen.getByText(/002\.pdf sin texto legible/)).toBeTruthy();
    expect(screen.getByText(/Al iniciar la redacción se le pedirá confirmar que continúa de todos modos/)).toBeTruthy();
    const piezas = document.querySelectorAll(".docs-piezas > span");
    expect(piezas).toHaveLength(3);
    expect(piezas[0]?.textContent).toContain("Escrito de tutela");
    expect(piezas[0]?.textContent).not.toContain("sin texto");
    expect(piezas[1]?.textContent).toContain("002.pdf sin texto legible");
    expect((screen.getByRole("button", { name: "Iniciar redacción" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("al iniciar pide confirmar, explica el efecto en español, lista la pieza y no inicia", async () => {
    const llamadas = base(estadoRevision(conCiegas([2])));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 002.pdf");
    iniciar();
    const dialogo = within(await dialogoSinTexto());
    expect(dialogo.getByText(/el modelo redactará sin verlas/)).toBeTruthy();
    expect(dialogo.getByText(/contrástelo con los originales/)).toBeTruthy();
    expect(dialogo.getByText("002.pdf")).toBeTruthy();
    expect(dialogo.getByText("Fallo de primera instancia")).toBeTruthy();
    expect(dialogo.queryByText("003.pdf")).toBeNull();
    expect(dialogo.queryByRole("heading", { name: "Hay documentos para revisar" })).toBeNull();
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);

    fireEvent.click(dialogo.getByRole("button", { name: "Volver a revisar" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Piezas obligatorias sin texto legible" })).toBeNull());
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
    expect(location.hash).toBe("#/segunda/c1/documentos");
  });

  it("«Redactar de todos modos» envía la confirmación de esa pieza y navega al proceso", async () => {
    const llamadas = base(estadoRevision(conCiegas([2])), { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 002.pdf");
    iniciar();
    fireEvent.click(within(await dialogoSinTexto()).getByRole("button", { name: "Redactar de todos modos" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", confirmar_sin_texto: ["d2"] }]);
    expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
  });

  it("con las tres piezas sin texto las lista y confirma las tres", async () => {
    const llamadas = base(estadoRevision(conCiegas([1, 2, 3])), { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 001.pdf");
    iniciar();
    const dialogo = within(await dialogoSinTexto());
    for (const nombre of ["001.pdf", "002.pdf", "003.pdf"]) expect(dialogo.getByText(nombre)).toBeTruthy();
    fireEvent.click(dialogo.getByRole("button", { name: "Redactar de todos modos" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", confirmar_sin_texto: ["d1", "d2", "d3"] }]);
  });

  it("un fallo con alguna página legible, o un documento sin texto de otro rol, inicia directamente", async () => {
    const parcial = ingesta(DOCS.map((d) => (d.doc_id === "d2" ? { ...d, paginas: 3, paginas_sin_texto: 2 } : d)), { obligatorios_sin_texto: [] });
    const llamadas = base(estadoRevision(parcial), { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Están las piezas obligatorias")).toBeTruthy();
    expect(screen.queryByText("Hay piezas obligatorias sin texto legible")).toBeNull();
    iniciar();

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(screen.queryByRole("heading", { name: "Piezas obligatorias sin texto legible" })).toBeNull();
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar" }]);
  });

  it("sin el dato del servidor lo calcula con las páginas y los roles del resumen", async () => {
    base(estadoRevision(ingesta(DOCS.map((d) => (d.doc_id === "d3" ? ciega(d) : d)))));
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Hay piezas obligatorias sin texto legible")).toBeTruthy();
    expect(screen.getByText(/003\.pdf sin texto legible/)).toBeTruthy();
  });

  it("un documento de ruido con texto, como un certificado, no cubre la pieza: el modelo no lo recibe", async () => {
    const certificado = { ...DOCS[0]!, ruido: true };
    base(estadoRevision(ingesta([certificado, ...DOCS.slice(1)])));
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Hay piezas obligatorias sin texto legible")).toBeTruthy();
    expect(screen.getByText(/001\.pdf sin texto legible/)).toBeTruthy();
  });

  it("documentos forzados a mano: tras guardar los roles la pieza sigue pendiente de confirmar y no dice que está", async () => {
    const d5 = doc(5, "otro", { paginas: 5, paginas_sin_texto: 5, ...SIN_JEV });
    const d6 = doc(6, "otro", { paginas: 2, paginas_sin_texto: 2, ...SIN_JEV });
    const inicial = ingesta([DOCS[0]!, d5, d6], { faltantes: ["fallo_a_quo", "impugnacion"] });
    const forzados = [
      { ...d5, rol: "fallo_a_quo" as const, rol_origen: "usuario" as const },
      { ...d6, rol: "impugnacion" as const, rol_origen: "usuario" as const },
    ];
    const guardado = ingesta([DOCS[0]!, ...forzados], { obligatorios_sin_texto: ["d5", "d6"] });
    const llamadas = base(estadoRevision(inicial), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision(guardado)),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await screen.findByText("Faltan piezas obligatorias");
    fireEvent.change(screen.getByLabelText("Rol de 005.pdf"), { target: { value: "fallo_a_quo" } });
    fireEvent.change(screen.getByLabelText("Rol de 006.pdf"), { target: { value: "impugnacion" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    expect(await screen.findByText("Hay piezas obligatorias sin texto legible")).toBeTruthy();
    expect(screen.queryByText("Están las piezas obligatorias")).toBeNull();
    expect(screen.getByText(/005\.pdf sin texto legible/)).toBeTruthy();
    expect(screen.getByText(/006\.pdf sin texto legible/)).toBeTruthy();
    await waitFor(() => expect((screen.getByRole("button", { name: "Iniciar redacción" }) as HTMLButtonElement).disabled).toBe(false));
    iniciar();
    fireEvent.click(within(await dialogoSinTexto()).getByRole("button", { name: "Redactar de todos modos" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.filter((l) => l.metodo === "PUT")).toHaveLength(1);
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", confirmar_sin_texto: ["d5", "d6"] }]);
  });

  it("con un cambio de rol sin guardar pregunta por la pieza que quedaría sin texto, y la guarda al confirmar", async () => {
    const blanco = doc(4, "otro", { paginas: 2, paginas_sin_texto: 2, ...SIN_JEV });
    const inicial = ingesta([...DOCS.slice(0, 3), blanco]);
    const guardado = ingesta(
      [DOCS[0]!, DOCS[1]!, { ...DOCS[2]!, rol: "anexo", rol_origen: "usuario" }, { ...blanco, rol: "impugnacion", rol_origen: "usuario" }],
      { obligatorios_sin_texto: ["d4"] },
    );
    const llamadas = base(estadoRevision(inicial), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision(guardado)),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 004.pdf");
    fireEvent.change(screen.getByLabelText("Rol de 003.pdf"), { target: { value: "anexo" } });
    fireEvent.change(screen.getByLabelText("Rol de 004.pdf"), { target: { value: "impugnacion" } });
    iniciar();
    const dialogo = within(await dialogoSinTexto());
    expect(dialogo.getByText("004.pdf")).toBeTruthy();
    expect(dialogo.getByText("Impugnación")).toBeTruthy();
    expect(llamadas.some((l) => l.metodo === "PUT" || l.ruta.endsWith("/run"))).toBe(false);
    fireEvent.click(dialogo.getByRole("button", { name: "Redactar de todos modos" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ roles: { d3: "anexo", d4: "impugnacion" } });
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", confirmar_sin_texto: ["d4"] }]);
  });

  it("si otro documento legible cubre el rol elegido no pregunta: guarda y redacta", async () => {
    const blanco = doc(4, "otro", { paginas: 2, paginas_sin_texto: 2, ...SIN_JEV });
    const inicial = ingesta([...DOCS.slice(0, 3), blanco]);
    const guardado = ingesta([...DOCS.slice(0, 3), { ...blanco, rol: "fallo_a_quo", rol_origen: "usuario" }], { obligatorios_sin_texto: [] });
    const llamadas = base(estadoRevision(inicial), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision(guardado)),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 004.pdf");
    fireEvent.change(screen.getByLabelText("Rol de 004.pdf"), { target: { value: "fallo_a_quo" } });
    iniciar();

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(screen.queryByRole("heading", { name: "Piezas obligatorias sin texto legible" })).toBeNull();
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar" }]);
  });

  it("junto a documentos para revisar muestra ambos avisos en un solo diálogo y confirma solo la pieza sin texto", async () => {
    const res = ingesta([...DOCS.map((d) => (d.doc_id === "d2" ? ciega(d) : d)), paraRevisar(5)], {
      docs_revisar: ["d5"],
      obligatorios_sin_texto: ["d2"],
    });
    const llamadas = base(estadoRevision(res), { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    iniciar();
    const dialogo = within(await dialogoSinTexto());
    expect(dialogo.getByRole("heading", { name: "Hay documentos para revisar" })).toBeTruthy();
    expect(dialogo.getByText("002.pdf")).toBeTruthy();
    expect(dialogo.getByText("005.pdf")).toBeTruthy();
    fireEvent.click(dialogo.getByRole("button", { name: "Redactar de todos modos" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", confirmar_sin_texto: ["d2"] }]);
  });

  it("tras confirmar, la clave faltante se pide una sola vez y no se vuelve a preguntar por la pieza", async () => {
    let clave = false;
    const llamadas = base(estadoRevision(conCiegas([2])), {
      "GET /api/estado-servidor": () => ok({ ...servidor, api_key: clave }),
      "POST /api/ia/proveedores": () => {
        clave = true;
        return ok({ api_key: true });
      },
      "POST /api/casos/c1/run": () => ok({ job_id: "j2" }),
    });
    estadoServidor.value = { ...servidor, api_key: false };
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 002.pdf");
    iniciar();
    fireEvent.click(within(await dialogoSinTexto()).getByRole("button", { name: "Redactar de todos modos" }));
    const campo = await screen.findByLabelText("Clave de la API");
    fireEvent.input(campo, { target: { value: "sk-ant-prueba" } });
    fireEvent.click(within(campo.closest("dialog") as HTMLElement).getByRole("button", { name: "Guardar y continuar" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar", confirmar_sin_texto: ["d2"] }]);
  });

  it("si el servidor rechaza con 422 porque la pantalla estaba desactualizada, lo muestra, recarga y no navega", async () => {
    let cargas = 0;
    const mensaje = "Piezas obligatorias sin texto legible: Fallo de primera instancia (002.pdf). El modelo no podrá leerlas y redactará sin ellas; confirme que desea continuar de todos modos.";
    const llamadas = base(estadoRevision(), {
      "GET /api/casos/c1/estado": () => ok(++cargas === 1 ? estadoRevision() : estadoRevision(conCiegas([2]))),
      "POST /api/casos/c1/run": () => ({ estado: 422, cuerpo: { detail: { codigo: "obligatorios_sin_texto", mensaje } } }),
    });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 002.pdf");
    iniciar();

    expect(await screen.findByText(mensaje)).toBeTruthy();
    expect(location.hash).toBe("#/segunda/c1/documentos");
    expect(await screen.findByText("Hay piezas obligatorias sin texto legible")).toBeTruthy();
    expect(cuerpoDe(llamadas)).toEqual([{ cmd: "iniciar" }]);
  });
});

describe("Datos del auto: firma", () => {
  it("muestra firmante y cargo del firmante, vacíos si no se fijaron, y explica el valor por defecto", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);

    const firmante = (await screen.findByLabelText("Firmante")) as HTMLInputElement;
    const cargo = screen.getByLabelText("Cargo del firmante") as HTMLInputElement;
    expect(firmante.value).toBe("");
    expect(cargo.value).toBe("");
    expect(firmante.disabled).toBe(false);
    expect(screen.getByText(/Si deja vacíos el firmante y su cargo/)).toBeTruthy();
  });

  it("precarga los valores guardados", async () => {
    const res = ingesta(DOCS);
    res.auto = { ...res.auto, firmante: "ANA PÉREZ", cargo_firmante: "JUEZA" };
    base(estadoRevision(res));
    render(<Documentos caso="c1" />);

    expect(((await screen.findByLabelText("Firmante")) as HTMLInputElement).value).toBe("ANA PÉREZ");
    expect((screen.getByLabelText("Cargo del firmante") as HTMLInputElement).value).toBe("JUEZA");
  });

  it("guarda firmante y cargo con la revisión del auto", async () => {
    const llamadas = base(estadoRevision(), { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);

    fireEvent.input(await screen.findByLabelText("Firmante"), { target: { value: "  Ana Pérez  " } });
    fireEvent.input(screen.getByLabelText("Cargo del firmante"), { target: { value: "Jueza" } });
    expect(screen.getByText(/datos del auto editados/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    await waitFor(() => expect(llamadas.some((l) => l.metodo === "PUT")).toBe(true));
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ auto: { firmante: "Ana Pérez", cargo_firmante: "Jueza" } });
  });

  it("vaciar un firmante guardado lo envía como null para volver al valor por defecto", async () => {
    const res = ingesta(DOCS);
    res.auto = { ...res.auto, firmante: "ANA PÉREZ" };
    const llamadas = base(estadoRevision(res), { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);

    fireEvent.input(await screen.findByLabelText("Firmante"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    await waitFor(() => expect(llamadas.some((l) => l.metodo === "PUT")).toBe(true));
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ auto: { firmante: null } });
  });

  it("en solo lectura los campos de firma están deshabilitados", async () => {
    base({ ...estadoRevision(), estado: "esperando_decision", ingesta: ingesta(DOCS), resumen: { alertas: [] } as EstadoCaso["resumen"] });
    render(<Documentos caso="c1" />);

    expect(((await screen.findByLabelText("Firmante")) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByLabelText("Cargo del firmante") as HTMLInputElement).disabled).toBe(true);
  });
});

const TERMINO_PROPUESTO: TerminoRespuesta = {
  termino: { inicio: "2026-10-21", dias: 20, unidad: "habiles" },
  por_defecto: true,
  fecha_reparto: "2026-10-21",
  vence: "2026-11-20",
  dias_restantes: 3,
};

const SIN_TERMINO: TerminoRespuesta = { termino: null, por_defecto: false, fecha_reparto: null, vence: null, dias_restantes: null };

function conTermino(respuesta: TerminoRespuesta, extra: Record<string, Manejador> = {}, estado: EstadoCaso = estadoRevision()) {
  return base(estado, { "GET /api/casos/c1/termino": () => ok(respuesta), ...extra });
}

const campo = (nombre: string) => screen.getByLabelText(nombre) as HTMLInputElement;
const grupoTermino = () => screen.findByRole("group", { name: /Término para fallar/ });

describe("Documentos: término para fallar", () => {
  it("propone el término desde la fecha de reparto, lo marca por defecto y muestra el vencimiento", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO);
    render(<Documentos caso="c1" />);

    const grupo = await grupoTermino();
    expect(within(grupo).getByText("por defecto")).toBeTruthy();
    expect(campo("Recibido el").value).toBe("2026-10-21");
    expect(campo("Plazo (días)").value).toBe("20");
    expect(campo("Se cuentan en días").value).toBe("habiles");
    expect(within(grupo).getByText("Vence el viernes 20 de noviembre de 2026")).toBeTruthy();
    expect(grupo.textContent).toContain("faltan 3 días hábiles");
    expect(within(grupo).getByText(/Propuesto desde la fecha de reparto/)).toBeTruthy();
    expect(screen.queryByText("Sin fecha de reparto no se puede calcular el plazo.")).toBeNull();
    expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/termino")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Guardar cambios" })).toBeNull();
  });

  it("un término guardado no se marca por defecto", async () => {
    conTermino({ ...TERMINO_PROPUESTO, termino: { inicio: "2026-10-26", dias: 30, unidad: "calendario" }, por_defecto: false, vence: "2026-11-25", dias_restantes: 8 });
    render(<Documentos caso="c1" />);

    const grupo = await grupoTermino();
    expect(within(grupo).queryByText("por defecto")).toBeNull();
    expect(campo("Recibido el").value).toBe("2026-10-26");
    expect(campo("Se cuentan en días").value).toBe("calendario");
    expect(grupo.textContent).toContain("Vence el miércoles 25 de noviembre de 2026 · faltan 8 días calendario");
  });

  it("sin fecha de reparto avisa que no se puede calcular el plazo", async () => {
    conTermino(SIN_TERMINO);
    render(<Documentos caso="c1" />);

    const grupo = await grupoTermino();
    expect(within(grupo).getByText("Sin fecha de reparto no se puede calcular el plazo.")).toBeTruthy();
    expect(campo("Recibido el").value).toBe("");
    expect(campo("Plazo (días)").value).toBe("20");
    expect(grupo.textContent).not.toContain("Vence el");
    expect(within(grupo).queryByText("por defecto")).toBeNull();
  });

  it("si el término no se puede leer no muestra el grupo y el resto sigue funcionando", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);

    expect(await screen.findByLabelText("Fecha de reparto")).toBeTruthy();
    expect(screen.queryByRole("group", { name: /Término para fallar/ })).toBeNull();
    expect(screen.queryByLabelText("Recibido el")).toBeNull();
  });

  it("en el vencimiento muestra vence hoy y los días de atraso", async () => {
    conTermino({ ...TERMINO_PROPUESTO, vence: "2026-11-17", dias_restantes: 0 });
    const { unmount } = render(<Documentos caso="c1" />);
    expect((await grupoTermino()).textContent).toContain("Vence el martes 17 de noviembre de 2026 · vence hoy");
    unmount();
    cleanup();
    conTermino({ ...TERMINO_PROPUESTO, vence: "2026-11-12", dias_restantes: -2 });
    render(<Documentos caso="c1" />);
    expect((await grupoTermino()).textContent).toContain("Vence el jueves 12 de noviembre de 2026 · venció hace 2 días hábiles");
  });

  it("un caso terminado no muestra vencimiento pero sí el término", async () => {
    conTermino({ ...TERMINO_PROPUESTO, vence: null, dias_restantes: null, por_defecto: false });
    render(<Documentos caso="c1" />);

    const grupo = await grupoTermino();
    expect(campo("Recibido el").value).toBe("2026-10-21");
    expect(grupo.textContent).not.toContain("Vence el");
    expect(within(grupo).queryByText("Sin fecha de reparto no se puede calcular el plazo.")).toBeNull();
  });

  it("al editarlo ofrece guardar, deja de mostrar el vencimiento viejo y lo guarda con PUT sin tocar la revisión", async () => {
    const guardado: TerminoRespuesta = {
      termino: { inicio: "2026-10-21", dias: 15, unidad: "calendario" },
      por_defecto: false,
      fecha_reparto: "2026-10-21",
      vence: "2026-11-05",
      dias_restantes: -8,
    };
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/termino": () => ok(guardado) });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "15" } });
    fireEvent.change(campo("Se cuentan en días"), { target: { value: "calendario" } });
    expect(screen.getByText(/término editado/)).toBeTruthy();
    expect(screen.queryByText(/Vence el/)).toBeNull();
    expect(screen.queryByText("por defecto")).toBeNull();
    expect(screen.getByText("El vencimiento se calcula al guardar.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(await screen.findByText(/Vence el jueves 5 de noviembre de 2026/)).toBeTruthy();
    const puts = llamadas.filter((l) => l.metodo === "PUT");
    expect(puts).toHaveLength(1);
    expect(puts[0]).toMatchObject({ ruta: "/api/casos/c1/termino", cuerpo: { inicio: "2026-10-21", dias: 15, unidad: "calendario" } });
    expect(screen.queryByText("por defecto")).toBeNull();
    expect(campo("Plazo (días)").value).toBe("15");
    expect(screen.queryByRole("button", { name: "Guardar cambios" })).toBeNull();
    expect(screen.getByText(/venció hace 8 días calendario/)).toBeTruthy();
  });

  it("volver al valor original deja de contar como cambio", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO);
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "21" } });
    expect(screen.getByRole("button", { name: "Guardar cambios" })).toBeTruthy();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "20" } });
    expect(screen.queryByRole("button", { name: "Guardar cambios" })).toBeNull();
    expect(screen.getByText(/Vence el viernes 20 de noviembre/)).toBeTruthy();
    expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
  });

  it("junto con otros cambios guarda primero la revisión y después el término, y solo entonces inicia", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
      "PUT /api/casos/c1/termino": () => ok({ ...TERMINO_PROPUESTO, termino: { inicio: "2026-10-22", dias: 20, unidad: "habiles" }, por_defecto: false }),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Accionante"), { target: { value: "ANA PÉREZ" } });
    fireEvent.input(campo("Recibido el"), { target: { value: "2026-10-22" } });
    expect(screen.getByText(/datos del auto editados y término editado/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    const orden = llamadas.filter((l) => l.metodo !== "GET").map((l) => `${l.metodo} ${l.ruta}`);
    expect(orden).toEqual(["PUT /api/casos/c1/revision", "PUT /api/casos/c1/termino", "POST /api/casos/c1/run"]);
    expect(llamadas.find((l) => l.ruta.endsWith("/revision"))?.cuerpo).toEqual({ auto: { accionante: "ANA PÉREZ" } });
    expect(llamadas.find((l) => l.ruta.endsWith("/termino") && l.metodo === "PUT")?.cuerpo).toEqual({ inicio: "2026-10-22", dias: 20, unidad: "habiles" });
  });

  it("si el término es inválido no guarda nada ni inicia y dice qué falta", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/revision": () => ok(estadoRevision()), "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Accionante"), { target: { value: "ANA PÉREZ" } });
    for (const malo of ["0", "366", "1.5", "", "diez"]) {
      fireEvent.input(campo("Plazo (días)"), { target: { value: malo } });
      expect(screen.getByText("El plazo debe ser un número entero de 1 a 365 días.")).toBeTruthy();
    }
    fireEvent.input(campo("Plazo (días)"), { target: { value: "10" } });
    fireEvent.input(campo("Recibido el"), { target: { value: "" } });
    expect(screen.getAllByText("Indique el día en que se recibió el expediente.")).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(screen.getAllByText("Indique el día en que se recibió el expediente.")).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(screen.getAllByText("Indique el día en que se recibió el expediente.")).toHaveLength(2));
    expect(llamadas.filter((l) => l.metodo !== "GET")).toEqual([]);
    expect(campo("Accionante").value).toBe("ANA PÉREZ");
  });

  it("si el servidor rechaza el término conserva lo editado, avisa y no inicia", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/termino": () => ({ estado: 422, cuerpo: { detail: [{ loc: ["body", "dias"], msg: "mal" }] } }),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    expect((await screen.findByText(/El término no es válido/)).textContent).toMatch(/1 a 365 días/);
    expect(campo("Plazo (días)").value).toBe("30");
    expect(llamadas.some((l) => l.ruta.endsWith("/run"))).toBe(false);
    expect(location.hash).toBe("#/segunda/c1/documentos");
  });

  it("si el servidor falla al guardar el término muestra su mensaje y deja reintentar", async () => {
    let intento = 0;
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/termino": () => (++intento === 1 ? fallo(500, "No se pudo guardar el término: disco lleno") : ok({ ...TERMINO_PROPUESTO, por_defecto: false })),
    });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "25" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect((await screen.findByRole("alert")).textContent).toContain("No se pudo guardar el término: disco lleno");
    expect(campo("Plazo (días)").value).toBe("25");

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Guardar cambios" })).toBeNull());
    expect(llamadas.filter((l) => l.metodo === "PUT")).toHaveLength(2);
  });

  it("al cambiar la fecha de reparto vuelve a pedir el término propuesto", async () => {
    let pedidos = 0;
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "GET /api/casos/c1/termino": () =>
        ok(++pedidos === 1 ? TERMINO_PROPUESTO : { ...TERMINO_PROPUESTO, termino: { inicio: "2026-10-28", dias: 20, unidad: "habiles" }, fecha_reparto: "2026-10-28", vence: "2026-11-30" }),
      "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
    });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-28" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    expect(campo("Recibido el").value).toBe("2026-10-28");
    expect(await screen.findByText(/Vence el lunes 30 de noviembre de 2026/)).toBeTruthy();
    expect(llamadas.some((l) => l.metodo === "PUT" && l.ruta.endsWith("/termino"))).toBe(false);
    expect(screen.getByText("por defecto")).toBeTruthy();
  });

  it("mientras es el propuesto, «Recibido el» sigue a la fecha de reparto editada y no muestra el vencimiento viejo", async () => {
    conTermino(TERMINO_PROPUESTO);
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-28" } });
    expect(campo("Recibido el").value).toBe("2026-10-28");
    expect(screen.queryByText(/Vence el/)).toBeNull();
    expect(screen.getByText("por defecto")).toBeTruthy();
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-21" } });
    expect(campo("Recibido el").value).toBe("2026-10-21");
    expect(screen.getByText(/Vence el viernes 20 de noviembre/)).toBeTruthy();
  });

  it("si cambia la fecha de reparto y el plazo en un mismo guardado, el término se guarda desde la fecha nueva", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
      "PUT /api/casos/c1/termino": () => ok({ ...TERMINO_PROPUESTO, termino: { inicio: "2026-11-10", dias: 30, unidad: "habiles" }, por_defecto: false }),
    });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-11-10" } });
    fireEvent.input(campo("Plazo (días)"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    await waitFor(() => expect(screen.queryByText("por defecto")).toBeNull());
    expect(llamadas.find((l) => l.ruta.endsWith("/revision"))?.cuerpo).toEqual({ auto: { fecha_reparto: "2026-11-10" } });
    expect(llamadas.find((l) => l.ruta.endsWith("/termino") && l.metodo === "PUT")?.cuerpo).toEqual({ inicio: "2026-11-10", dias: 30, unidad: "habiles" });
  });

  it("tras cambiar el rol de un documento vuelve a pedir el término propuesto", async () => {
    let pedidos = 0;
    const llamadas = conTermino(SIN_TERMINO, {
      "GET /api/casos/c1/termino": () => ok(++pedidos === 1 ? SIN_TERMINO : TERMINO_PROPUESTO),
      "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
    });
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Sin fecha de reparto no se puede calcular el plazo.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Rol de 003.pdf"), { target: { value: "anexo" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    await waitFor(() => expect(campo("Recibido el").value).toBe("2026-10-21"));
    expect(screen.queryByText("Sin fecha de reparto no se puede calcular el plazo.")).toBeNull();
    expect(llamadas.some((l) => l.metodo === "PUT" && l.ruta.endsWith("/termino"))).toBe(false);
  });

  it("al iniciar la redacción confirma el término propuesto aunque no se haya tocado", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/termino": () => ok({ ...TERMINO_PROPUESTO, por_defecto: false }),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.filter((l) => l.metodo !== "GET").map((l) => `${l.metodo} ${l.ruta}`)).toEqual(["PUT /api/casos/c1/termino", "POST /api/casos/c1/run"]);
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ inicio: "2026-10-21", dias: 20, unidad: "habiles" });
  });

  it("al iniciar no vuelve a guardar un término que ya estaba guardado", async () => {
    const llamadas = conTermino({ ...TERMINO_PROPUESTO, por_defecto: false }, { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
  });

  it("con la redacción ya hecha el término se puede corregir y se guarda con su propio botón", async () => {
    const guardado: TerminoRespuesta = { ...TERMINO_PROPUESTO, termino: { inicio: "2026-10-21", dias: 25, unidad: "habiles" }, por_defecto: false, vence: "2026-11-27" };
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/termino": () => ok(guardado) }, {
      ...estadoRevision(),
      estado: "esperando_decision",
      ingesta: ingesta(DOCS),
      resumen: { alertas: [] } as EstadoCaso["resumen"],
    });
    render(<Documentos caso="c1" />);

    const grupo = await grupoTermino();
    expect(campo("Plazo (días)").disabled).toBe(false);
    expect(campo("Recibido el").disabled).toBe(false);
    expect(campo("Se cuentan en días").disabled).toBe(false);
    expect(campo("Accionante").disabled).toBe(true);
    expect(within(grupo).queryByRole("button", { name: "Guardar término" })).toBeNull();

    fireEvent.input(campo("Plazo (días)"), { target: { value: "25" } });
    fireEvent.click(within(grupo).getByRole("button", { name: "Guardar término" }));

    expect(await screen.findByText(/Vence el viernes 27 de noviembre de 2026/)).toBeTruthy();
    expect(llamadas.filter((l) => l.metodo === "PUT")).toHaveLength(1);
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ inicio: "2026-10-21", dias: 25, unidad: "habiles" });
    expect(screen.queryByRole("button", { name: "Guardar término" })).toBeNull();
  });

  it("en un caso terminado o en curso el término es solo lectura pero se ve el vencimiento", async () => {
    conTermino({ ...TERMINO_PROPUESTO, por_defecto: false }, {}, { ...estadoRevision(), estado: "terminado", ingesta: ingesta(DOCS), resumen: { alertas: [] } as EstadoCaso["resumen"] });
    render(<Documentos caso="c1" />);

    const grupo = await grupoTermino();
    expect(campo("Recibido el").disabled).toBe(true);
    expect(campo("Plazo (días)").disabled).toBe(true);
    expect(campo("Se cuentan en días").disabled).toBe(true);
    expect(grupo.textContent).toContain("Vence el viernes 20 de noviembre de 2026");
    expect(within(grupo).queryByText(/Propuesto desde/)).toBeNull();
  });

  it("el mensaje de validación queda ligado al campo inválido", async () => {
    conTermino(TERMINO_PROPUESTO);
    render(<Documentos caso="c1" />);

    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "" } });
    const mensaje = screen.getByText("El plazo debe ser un número entero de 1 a 365 días.");
    expect(mensaje.getAttribute("role")).toBeNull();
    expect(campo("Plazo (días)").getAttribute("aria-invalid")).toBe("true");
    expect(campo("Plazo (días)").getAttribute("aria-describedby")).toBe(mensaje.id);
    expect(campo("Recibido el").getAttribute("aria-invalid")).toBeNull();

    fireEvent.input(campo("Plazo (días)"), { target: { value: "10" } });
    fireEvent.input(campo("Recibido el"), { target: { value: "" } });
    expect(campo("Recibido el").getAttribute("aria-invalid")).toBe("true");
    expect(campo("Recibido el").getAttribute("aria-describedby")).toBe(screen.getByText("Indique el día en que se recibió el expediente.").id);
    expect(campo("Plazo (días)").getAttribute("aria-invalid")).toBeNull();
  });

  it("no mezcla el término de un caso con el de otro al cambiar de caso", async () => {
    conTermino(TERMINO_PROPUESTO);
    const { rerender } = render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "99" } });

    instalar({
      "GET /api/casos/c2/estado": () => ok(estadoRevision()),
      "GET /api/casos/c2/resumen": () => ok({ ...resumenCaso(), id: "c2" }),
      "GET /api/casos/c2/termino": () => ok({ ...TERMINO_PROPUESTO, termino: { inicio: "2026-11-02", dias: 12, unidad: "habiles" }, por_defecto: false }),
      "GET /api/estado-servidor": () => ok(servidor),
    });
    rerender(<Documentos caso="c2" />);
    await waitFor(() => expect(campo("Recibido el").value).toBe("2026-11-02"));
    expect(campo("Plazo (días)").value).toBe("12");
    expect(screen.queryByRole("button", { name: "Guardar cambios" })).toBeNull();
  });
});

const PUTS = (llamadas: Llamada[]) => llamadas.filter((l) => l.metodo === "PUT").map((l) => l.ruta.replace("/api/casos/c1/", ""));
const HOY_TEXTO = "18 de diciembre de 2026";

describe("Documentos: política de fechas", () => {
  const motivoReparto = "El año de la fecha de reparto debe estar entre 2000 y 2100 (indicó 0026).";

  it("marca al instante un año de dos cifras (0026) en la fecha de reparto, no guarda nada y se corrige al editar", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);
    await grupoTermino();

    expect(campo("Fecha de reparto").min).toBe("2000-01-01");
    expect(campo("Fecha de reparto").max).toBe("2100-12-31");
    expect(campo("Fecha del auto").min).toBe("2000-01-01");
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "0026-10-07" } });
    const mensaje = screen.getByText(motivoReparto);
    expect(mensaje.id).toBe("auto-fecha_reparto-mensaje");
    expect(campo("Fecha de reparto").getAttribute("aria-invalid")).toBe("true");
    expect(campo("Fecha de reparto").getAttribute("aria-describedby")).toBe(mensaje.id);
    expect(campo("Recibido el").value).toBe("2026-10-21");

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(screen.getAllByText(motivoReparto)).toHaveLength(2);
    expect(PUTS(llamadas)).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(screen.getAllByText(motivoReparto).length).toBeGreaterThan(0));
    expect(llamadas.filter((l) => l.metodo !== "GET")).toEqual([]);

    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-28" } });
    expect(screen.queryByText(motivoReparto)).toBeNull();
    expect(campo("Fecha de reparto").getAttribute("aria-invalid")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(PUTS(llamadas)).toEqual(["revision"]));
    expect(llamadas.find((l) => l.ruta.endsWith("/revision"))?.cuerpo).toEqual({ auto: { fecha_reparto: "2026-10-28" } });
  });

  it.each([
    ["0001-01-01", "0001"],
    ["20266-10-07", "20266"],
    ["9999-12-31", "9999"],
  ])("rechaza el año %s de la fecha del auto con el motivo del campo", async (valor, anio) => {
    const llamadas = conTermino(TERMINO_PROPUESTO);
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Fecha del auto"), { target: { value: valor } });
    expect(screen.getByText(`El año de la fecha del auto debe estar entre 2000 y 2100 (indicó ${anio}).`).id).toBe("auto-fecha-mensaje");
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(PUTS(llamadas)).toEqual([]);
  });

  it("no deja una fecha del auto anterior a la de reparto (la editada o la leída) y acepta el mismo día", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Fecha del auto"), { target: { value: "2026-10-20" } });
    const anterior = "La fecha del auto (20 de octubre de 2026) no puede ser anterior a la fecha de reparto (21 de octubre de 2026).";
    expect(screen.getByText(anterior).id).toBe("auto-fecha-mensaje");
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(PUTS(llamadas)).toEqual([]);
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-19" } });
    expect(screen.queryByText(anterior)).toBeNull();
    fireEvent.input(campo("Fecha del auto"), { target: { value: "2026-10-19" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(PUTS(llamadas)).toEqual(["revision"]));
    expect(llamadas.find((l) => l.ruta.endsWith("/revision"))?.cuerpo).toEqual({ auto: { fecha: "2026-10-19", fecha_reparto: "2026-10-19" } });
  });

  it("conserva las fechas explícitas válidas tal como se escribieron", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-09" } });
    fireEvent.input(campo("Fecha del auto"), { target: { value: "2026-10-14" } });
    expect(document.querySelectorAll(".docs-mensaje")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(PUTS(llamadas)).toEqual(["revision"]));
    expect(llamadas.find((l) => l.ruta.endsWith("/revision"))?.cuerpo).toEqual({ auto: { fecha_reparto: "2026-10-09", fecha: "2026-10-14" } });
  });

  it("avisa sin bloquear de un auto a más de 30 días del reparto y de un reparto posterior a hoy", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Fecha del auto"), { target: { value: "2062-10-08" } });
    const aviso = screen.getByText(/La fecha del auto \(8 de octubre de 2062\) es más de 30 días posterior a la fecha de reparto \(21 de octubre de 2026\): revise que sea correcta\./);
    expect(aviso.className).toContain("docs-alerta");
    expect(campo("Fecha del auto").getAttribute("aria-invalid")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(PUTS(llamadas)).toEqual(["revision"]));
    expect(llamadas.find((l) => l.ruta.endsWith("/revision"))?.cuerpo).toEqual({ auto: { fecha: "2062-10-08" } });

    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2027-01-05" } });
    expect(screen.getByText(`La fecha de reparto (5 de enero de 2027) es posterior a hoy (${HOY_TEXTO}): revise que sea correcta.`)).toBeTruthy();
  });

  it("marca «Recibido el» fuera de 2000–2100 con el motivo del servidor, ligado al campo, y no guarda", async () => {
    const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    expect(campo("Recibido el").min).toBe("2000-01-01");
    expect(campo("Recibido el").max).toBe("2100-12-31");
    fireEvent.input(campo("Firmante"), { target: { value: "Firmante Prueba" } });
    fireEvent.input(campo("Recibido el"), { target: { value: "0202-11-17" } });
    const mensaje = screen.getByText("El año de la fecha «Recibido el» debe estar entre 2000 y 2100 (indicó 0202).");
    expect(campo("Recibido el").getAttribute("aria-invalid")).toBe("true");
    expect(campo("Recibido el").getAttribute("aria-describedby")).toBe(mensaje.id);
    expect(screen.queryByText("El vencimiento se calcula al guardar.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(screen.getAllByText(mensaje.textContent ?? "")).toHaveLength(2));
    fireEvent.input(campo("Recibido el"), { target: { value: "20266-10-07" } });
    expect(screen.getByText(/\(indicó 20266\)/)).toBeTruthy();
    expect(llamadas.filter((l) => l.metodo !== "GET")).toEqual([]);
    expect(screen.queryByText(/Los datos del auto sí se guardaron/)).toBeNull();
  });

  it("si el servidor rechaza las fechas del auto no guarda nada, marca el campo y se limpia al corregir", async () => {
    const motivo = "La fecha del auto (20 de octubre de 2026) no puede ser anterior a la fecha de reparto (28 de octubre de 2026).";
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/revision": () => ({ estado: 422, cuerpo: { detail: { mensaje: motivo, errores: [{ campo: "auto.fecha", mensaje: motivo }] } } }),
    });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-28" } });
    fireEvent.input(campo("Plazo (días)"), { target: { value: "25" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    expect(await screen.findByText("No se guardó ningún cambio: corrija las fechas marcadas del auto.")).toBeTruthy();
    expect(screen.getByText(motivo).id).toBe("auto-fecha-mensaje");
    expect(campo("Fecha del auto").getAttribute("aria-invalid")).toBe("true");
    expect(PUTS(llamadas)).toEqual(["revision"]);
    expect(campo("Plazo (días)").value).toBe("25");
    expect(campo("Fecha de reparto").value).toBe("2026-10-28");

    fireEvent.input(campo("Fecha del auto"), { target: { value: "2026-10-29" } });
    expect(screen.queryByText(motivo)).toBeNull();
    expect(screen.queryByText("No se guardó ningún cambio: corrija las fechas marcadas del auto.")).toBeNull();
  });

  it("al volver a leer el expediente se descartan también las fechas que el servidor había rechazado", async () => {
    const motivo = "La fecha del auto (20 de octubre de 2026) no puede ser anterior a la fecha de reparto (28 de octubre de 2026).";
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/revision": () => ({ estado: 422, cuerpo: { detail: { mensaje: motivo, errores: [{ campo: "auto.fecha", mensaje: motivo }] } } }),
      "POST /api/casos/c1/run": () => ok({ job_id: "j8" }),
      "GET /api/jobs/j8": () => ok({ id: "j8", caso: "c1", cmd: "nuevo", estado: "terminado", error: null, resultado: { ok: true } }),
    });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Fecha de reparto"), { target: { value: "2026-10-28" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(await screen.findByText("No se guardó ningún cambio: corrija las fechas marcadas del auto.")).toBeTruthy();
    expect(campo("Fecha del auto").getAttribute("aria-invalid")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Volver a leer el expediente" }));
    const dialogo = (await screen.findByRole("heading", { name: "¿Volver a leer el expediente?" })).closest("dialog") as HTMLElement;
    fireEvent.click(within(dialogo).getByRole("button", { name: "Volver a leer" }));
    await waitFor(() => expect(llamadas.some((l) => l.metodo === "POST" && l.ruta.endsWith("/run"))).toBe(true));
    await waitFor(() => expect(screen.queryByText(motivo)).toBeNull());
    expect(screen.queryByText("No se guardó ningún cambio: corrija las fechas marcadas del auto.")).toBeNull();
    expect((await screen.findByLabelText("Fecha del auto") as HTMLInputElement).getAttribute("aria-invalid")).toBeNull();
    expect((screen.getByLabelText("Fecha de reparto") as HTMLInputElement).value).toBe("2026-10-21");
  });

  it("si el auto se guarda y el término es rechazado lo dice, con el motivo, y conserva lo editado del término", async () => {
    const motivo = "El año de la fecha «Recibido el» debe estar entre 2000 y 2100 (indicó 2101).";
    const llamadas = conTermino(TERMINO_PROPUESTO, {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
      "PUT /api/casos/c1/termino": () => ({ estado: 422, cuerpo: { detail: [{ type: "fecha_invalida", loc: ["body", "inicio"], msg: motivo }] } }),
    });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Firmante"), { target: { value: "Firmante Prueba" } });
    fireEvent.input(campo("Plazo (días)"), { target: { value: "25" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    const aviso = await screen.findByText(/Los datos del auto sí se guardaron, pero el término no\./);
    expect(aviso.textContent).toBe(`Los datos del auto sí se guardaron, pero el término no. ${motivo}`);
    expect(PUTS(llamadas)).toEqual(["revision", "termino"]);
    expect(campo("Plazo (días)").value).toBe("25");
    expect(screen.getByText("término editado.")).toBeTruthy();
  });

  describe("«Recibido el» posterior a hoy", () => {
    const FUTURA = "2062-11-17";
    const avisoFuturo = `La fecha «Recibido el» (17 de noviembre de 2062) es posterior a hoy (${HOY_TEXTO}): revise que sea correcta.`;
    const casilla = () => screen.getByRole("checkbox", { name: /La fecha «Recibido el» es correcta/ }) as HTMLInputElement;

    it("avisa junto al campo y exige marcar que es correcta antes de guardar", async () => {
      const llamadas = conTermino(TERMINO_PROPUESTO, { "PUT /api/casos/c1/termino": () => ok({ ...TERMINO_PROPUESTO, termino: { inicio: FUTURA, dias: 20, unidad: "habiles" }, por_defecto: false }) });
      render(<Documentos caso="c1" />);
      await grupoTermino();
      expect(screen.queryByRole("checkbox", { name: /es correcta/ })).toBeNull();
      fireEvent.input(campo("Recibido el"), { target: { value: FUTURA } });
      expect(screen.getByText(avisoFuturo).className).toContain("docs-alerta");
      expect(campo("Recibido el").getAttribute("aria-invalid")).toBeNull();
      expect(casilla().checked).toBe(false);

      fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
      expect(await screen.findByText(/La fecha «Recibido el» es posterior a hoy: corríjala o marque que es correcta antes de guardar\./)).toBeTruthy();
      expect(PUTS(llamadas)).toEqual([]);

      fireEvent.click(casilla());
      fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
      await waitFor(() => expect(PUTS(llamadas)).toEqual(["termino"]));
      expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ inicio: FUTURA, dias: 20, unidad: "habiles" });
    });

    it("la confirmación vale solo para esa fecha: otra fecha futura vuelve a pedirla", async () => {
      conTermino(TERMINO_PROPUESTO);
      render(<Documentos caso="c1" />);
      await grupoTermino();
      fireEvent.input(campo("Recibido el"), { target: { value: FUTURA } });
      fireEvent.click(casilla());
      expect(casilla().checked).toBe(true);
      fireEvent.input(campo("Recibido el"), { target: { value: "2062-11-18" } });
      expect(casilla().checked).toBe(false);
      fireEvent.input(campo("Recibido el"), { target: { value: "2026-12-18" } });
      expect(screen.queryByRole("checkbox", { name: /es correcta/ })).toBeNull();
      expect(screen.queryByText(/es posterior a hoy/)).toBeNull();
    });

    it("con la redacción ya hecha «Guardar término» espera la confirmación", async () => {
      const llamadas = conTermino({ ...TERMINO_PROPUESTO, por_defecto: false }, { "PUT /api/casos/c1/termino": () => ok({ ...TERMINO_PROPUESTO, por_defecto: false }) }, {
        ...estadoRevision(),
        estado: "esperando_decision",
        ingesta: ingesta(DOCS),
        resumen: { alertas: [] } as EstadoCaso["resumen"],
      });
      render(<Documentos caso="c1" />);
      const grupo = await grupoTermino();
      fireEvent.input(campo("Recibido el"), { target: { value: FUTURA } });
      const guardar = within(grupo).getByRole("button", { name: "Guardar término" }) as HTMLButtonElement;
      expect(guardar.disabled).toBe(true);
      fireEvent.click(casilla());
      expect(guardar.disabled).toBe(false);
      fireEvent.click(guardar);
      await waitFor(() => expect(PUTS(llamadas)).toEqual(["termino"]));
    });

    it("un reparto futuro arrastra «Recibido el»: iniciar la redacción no guarda el propuesto sin confirmarlo", async () => {
      let pedidos = 0;
      const futuro: TerminoRespuesta = { ...TERMINO_PROPUESTO, termino: { inicio: "2062-10-07", dias: 20, unidad: "habiles" }, fecha_reparto: "2062-10-07" };
      const llamadas = conTermino(TERMINO_PROPUESTO, {
        "GET /api/casos/c1/termino": () => ok(++pedidos === 1 ? TERMINO_PROPUESTO : futuro),
        "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
        "PUT /api/casos/c1/termino": () => ok({ ...futuro, por_defecto: false }),
        "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
      });
      render(<Documentos caso="c1" />);
      await grupoTermino();
      fireEvent.input(campo("Fecha de reparto"), { target: { value: "2062-10-07" } });
      expect(campo("Recibido el").value).toBe("2062-10-07");
      expect(screen.getByText(/La fecha «Recibido el» \(7 de octubre de 2062\) es posterior a hoy/)).toBeTruthy();

      fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
      expect(await screen.findByText(/marque que es correcta antes de guardar/)).toBeTruthy();
      expect(llamadas.filter((l) => l.metodo !== "GET")).toEqual([]);

      fireEvent.click(casilla());
      fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
      await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
      expect(llamadas.filter((l) => l.metodo !== "GET").map((l) => `${l.metodo} ${l.ruta}`)).toEqual([
        "PUT /api/casos/c1/revision",
        "PUT /api/casos/c1/termino",
        "POST /api/casos/c1/run",
      ]);
      expect(llamadas.find((l) => l.metodo === "PUT" && l.ruta.endsWith("/termino"))?.cuerpo).toEqual({ inicio: "2062-10-07", dias: 20, unidad: "habiles" });
    });

    it("si al guardar los roles el término propuesto pasa a una fecha futura, no se guarda sin confirmarla", async () => {
      let pedidos = 0;
      const futuro: TerminoRespuesta = { ...TERMINO_PROPUESTO, termino: { inicio: FUTURA, dias: 20, unidad: "habiles" }, fecha_reparto: FUTURA };
      const llamadas = conTermino(TERMINO_PROPUESTO, {
        "GET /api/casos/c1/termino": () => ok(++pedidos === 1 ? TERMINO_PROPUESTO : futuro),
        "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
        "PUT /api/casos/c1/termino": () => ok({ ...futuro, por_defecto: false }),
        "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
      });
      render(<Documentos caso="c1" />);
      await grupoTermino();
      fireEvent.click(screen.getByRole("button", { name: /Aceptar Memorial como rol de 004\.pdf/ }));
      expect(screen.queryByRole("checkbox", { name: /es correcta/ })).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
      const aviso = await screen.findByText(/Los cambios sí se guardaron, pero el término no\./);
      expect(aviso.textContent).toContain("La fecha «Recibido el» (17 de noviembre de 2062) es posterior a hoy");
      expect(llamadas.filter((l) => l.metodo !== "GET").map((l) => `${l.metodo} ${l.ruta}`)).toEqual(["PUT /api/casos/c1/revision"]);
      expect(location.hash).toBe("#/segunda/c1/documentos");
      expect(campo("Recibido el").value).toBe(FUTURA);

      fireEvent.click(casilla());
      fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
      await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
      expect(llamadas.filter((l) => l.metodo !== "GET").map((l) => `${l.metodo} ${l.ruta}`)).toEqual([
        "PUT /api/casos/c1/revision",
        "PUT /api/casos/c1/termino",
        "POST /api/casos/c1/run",
      ]);
      expect(llamadas.find((l) => l.metodo === "PUT" && l.ruta.endsWith("/termino"))?.cuerpo).toEqual({ inicio: FUTURA, dias: 20, unidad: "habiles" });
    });

    it("un término ya guardado con fecha futura se avisa pero no pide confirmar mientras no se toque", async () => {
      const llamadas = conTermino(
        { ...TERMINO_PROPUESTO, termino: { inicio: FUTURA, dias: 20, unidad: "habiles" }, por_defecto: false },
        { "POST /api/casos/c1/run": () => ok({ job_id: "j1" }) },
      );
      render(<Documentos caso="c1" />);
      await grupoTermino();
      expect(screen.getByText(avisoFuturo)).toBeTruthy();
      expect(screen.queryByRole("checkbox", { name: /es correcta/ })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
      await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
      expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
    });
  });
});

describe("término: funciones", () => {
  it("fechaLarga arma el día de calendario sin correrlo por la zona horaria", () => {
    expect(fechaLarga("2026-11-20")).toBe("viernes 20 de noviembre de 2026");
    expect(fechaLarga("2026-01-01")).toBe("jueves 1 de enero de 2026");
    expect(fechaLarga("2026-12-31")).toBe("jueves 31 de diciembre de 2026");
    expect(fechaLarga("20-11-2026")).toBeNull();
    expect(fechaLarga("")).toBeNull();
  });

  it("diasDe acepta solo enteros de 1 a 365", () => {
    expect([diasDe("1"), diasDe(" 365 "), diasDe("20")]).toEqual([1, 365, 20]);
    for (const malo of ["0", "366", "-3", "1.5", "1e2", "", " ", "veinte", "0020"]) expect(diasDe(malo)).toBeNull();
  });

  it("textoRestantes usa la unidad del término y concuerda en número", () => {
    const t = (dias_restantes: number | null, unidad: "habiles" | "calendario" = "habiles"): TerminoRespuesta => ({
      termino: { inicio: "2026-10-21", dias: 20, unidad },
      por_defecto: false,
      fecha_reparto: null,
      vence: "2026-11-20",
      dias_restantes,
    });
    expect(textoRestantes(t(0))).toBe("vence hoy");
    expect(textoRestantes(t(1))).toBe("falta 1 día hábil");
    expect(textoRestantes(t(3))).toBe("faltan 3 días hábiles");
    expect(textoRestantes(t(2, "calendario"))).toBe("faltan 2 días calendario");
    expect(textoRestantes(t(-1))).toBe("venció hace 1 día hábil");
    expect(textoRestantes(t(-4, "calendario"))).toBe("venció hace 4 días calendario");
    expect(textoRestantes(t(1, "calendario"))).toBe("falta 1 día calendario");
    expect(textoRestantes(t(null))).toBeNull();
    expect(textoRestantes({ ...t(2), termino: null })).toBeNull();
  });
});

class FuenteSimulada {
  static instancias: FuenteSimulada[] = [];
  private oyentes = new Map<string, Array<(ev: Event) => void>>();
  cerrada = false;

  constructor(readonly url: string) {
    FuenteSimulada.instancias.push(this);
  }

  addEventListener(tipo: string, oyente: (ev: Event) => void) {
    this.oyentes.set(tipo, [...(this.oyentes.get(tipo) ?? []), oyente]);
  }

  close() {
    this.cerrada = true;
  }

  emitir(tipo: string, datos?: unknown) {
    const ev = datos === undefined ? new Event(tipo) : new MessageEvent(tipo, { data: JSON.stringify(datos) });
    this.oyentes.get(tipo)?.forEach((o) => o(ev));
  }
}

const evento = (n: number, texto: string, extra: Partial<Evento> = {}): Evento => ({
  n,
  t: new Date(Date.UTC(2026, 11, 3, 12, 0, n * 4)).toISOString(),
  etapa: "ingesta",
  tipo: "lee",
  texto,
  datos: null,
  ...extra,
});

const fuente = () => FuenteSimulada.instancias[FuenteSimulada.instancias.length - 1]!;
const emitir = (tipo: string, datos?: unknown) => act(() => fuente().emitir(tipo, datos));
const avanzar = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

async function montarProgreso(job: () => Salida = () => ok({ id: "j1", caso: "c1", cmd: "nuevo", estado: "corriendo", error: null })) {
  const alTerminar = vi.fn();
  const alPerderse = vi.fn();
  const llamadas = instalar({ "GET /api/jobs/j1": job });
  render(<Progreso jobId="j1" onFin={alTerminar} onPerdido={alPerderse} />);
  await avanzar(0);
  return { alTerminar, alPerderse, llamadas };
}

describe("Progreso de la lectura", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FuenteSimulada.instancias = [];
    vi.stubGlobal("EventSource", FuenteSimulada);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("muestra la barra superior, la etapa de lectura y la línea de tiempo con los pasos", async () => {
    await montarProgreso();
    expect(fuente().url).toBe("/api/jobs/j1/eventos");

    emitir("open");
    emitir("evento", evento(1, "Se leen 3 archivos de insumos (3 PDF).", { datos: { archivos: 3 } }));
    emitir("evento", evento(2, "01PrimeraInstancia/C01Principal/009_009RespuestaEntidad.pdf: 8 páginas."));
    emitir("evento", evento(3, "Están los documentos obligatorios: escrito_tutela.", { tipo: "verifica" }));

    expect(screen.getByRole("heading", { level: 2, name: "Lectura del expediente" })).toBeTruthy();
    expect(screen.getByText("Se leen 3 archivos de insumos (3 PDF).")).toBeTruthy();
    expect(screen.getByText("01PrimeraInstancia/C01Principal/009_009RespuestaEntidad.pdf: 8 páginas.")).toBeTruthy();
    expect(screen.getByText("Están los documentos obligatorios: escrito_tutela.")).toBeTruthy();
    expect(screen.getAllByText("Lee")).toHaveLength(2);
    expect(screen.getByText("Verifica")).toBeTruthy();
    expect(screen.getByText("00:04")).toBeTruthy();

    const barra = document.querySelector(".tz-top")!;
    expect(barra.textContent).toContain("Tiempo");
    expect(barra.textContent).toContain("Modelo");
    expect(barra.textContent).toMatch(/Pasos\s*3/);
    expect(screen.getByText("Conectado · Lectura del expediente")).toBeTruthy();
    expect(screen.getByText("Esperando el siguiente paso…")).toBeTruthy();
  });

  it("lista las seis etapas: la lectura en curso y las otras cinco pendientes", async () => {
    await montarProgreso();
    emitir("evento", evento(1, "Se leen 2 archivos.", { datos: { archivos: 2 } }));

    const etapas = within(screen.getByRole("list", { name: "Etapas del proceso" })).getAllByRole("button");
    expect(etapas).toHaveLength(6);
    expect(etapas[0]!.textContent).toContain("Lectura del expediente");
    expect(etapas[0]!.textContent).toContain("(en curso)");
    const pendientes = ["Apertura", "Consideraciones", "Verificación de citas", "Caso concreto", "Documentos"];
    pendientes.forEach((titulo, i) => {
      expect(etapas[i + 1]!.textContent).toContain(titulo);
      expect(etapas[i + 1]!.textContent).toContain("(pendiente)");
    });
  });

  it("clasifica en la lectura los eventos reales de la ingesta, incluidos el aviso del sistema y la fase de OCR", async () => {
    await montarProgreso();
    emitir("evento", evento(1, "Inicio de «nuevo» en el caso c1.", { etapa: "sistema", tipo: "sistema" }));
    expect(screen.getByRole("heading", { level: 2, name: "Mensajes del sistema" })).toBeTruthy();

    emitir("evento", evento(2, "Se leen 2 archivos de insumos (2 PDF).", { datos: { archivos: 2 } }));
    emitir("evento", evento(3, "OCR: 1 documento escaneado, 5 páginas por leer.", { datos: { ocr_documentos: 1, ocr_paginas: 5, desde_cache: 0 } }));
    emitir("evento", evento(4, "OCR: 02.pdf, página 1 de 5.", { datos: { doc_id: "1a-002", archivo: "02.pdf", pagina: 1, paginas: 5, ocr: true, n_ocr_hecho: 1, n_ocr_total: 5 } }));
    emitir("evento", evento(5, "02.pdf: 5 páginas, 5 leídas con OCR.", { datos: { doc_id: "1a-002", n_hecho: 1, n_total: 2 } }));
    emitir("evento", evento(6, "Segunda opinión de Jev (modo sombra): 2 consultas.", { tipo: "verifica" }));
    emitir("evento", evento(7, "02.pdf: rol escrito_tutela (origen: contenido).", { datos: { doc_id: "1a-002", rol: "escrito_tutela" } }));

    expect(screen.getByRole("heading", { level: 2, name: "Lectura del expediente" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Lectura del expediente/ }).textContent).toContain("7 pasos");
    expect(screen.getByText("Inicio de «nuevo» en el caso c1.")).toBeTruthy();
    expect(screen.getByText("OCR: 1 documento escaneado, 5 páginas por leer.")).toBeTruthy();
    expect(screen.getByText("OCR: 02.pdf, página 1 de 5.")).toBeTruthy();
    expect(screen.getByText("Segunda opinión de Jev (modo sombra): 2 consultas.")).toBeTruthy();
  });

  it("mientras se espera a Jev avisa y ofrece seguir sin él; al responder el aviso desaparece", async () => {
    await montarProgreso();
    emitir("evento", evento(1, "Se leen 2 archivos.", { datos: { archivos: 2 } }));
    expect(screen.queryByRole("button", { name: "Seguir sin Jev" })).toBeNull();

    emitir(
      "evento",
      evento(2, "Consultando la segunda opinión de Jev sobre 2 documentos (espera máxima de 60 s por consulta; puede seguir sin Jev).", {
        tipo: "verifica",
        datos: { jev: "consultando", documentos: 2, timeout_s: 60 },
      }),
    );
    expect(screen.getByText("Esperando la segunda opinión de Jev")).toBeTruthy();
    expect(screen.getByText(/Se espera su respuesta hasta 60 s por consulta/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Seguir sin Jev" })).toBeTruthy();

    emitir("evento", evento(3, "Segunda opinión de Jev (modo sombra): 2 consultas.", { tipo: "verifica", datos: { jev: "listo" } }));
    expect(screen.queryByRole("button", { name: "Seguir sin Jev" })).toBeNull();
    expect(screen.queryByText("Esperando la segunda opinión de Jev")).toBeNull();
  });

  it("«Seguir sin Jev» avisa al servidor y espera el evento que lo confirma", async () => {
    const { llamadas } = await montarProgreso();
    llamadas.length = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (ruta: string, init?: RequestInit) => {
        llamadas.push({ metodo: init?.method ?? "GET", ruta, cuerpo: undefined });
        return { ok: true, status: 200, json: async () => ({ omitida: true }) };
      }),
    );
    emitir("evento", evento(1, "Consultando la segunda opinión de Jev.", { tipo: "verifica", datos: { jev: "consultando", timeout_s: 30 } }));

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Seguir sin Jev" }));
    });
    expect(llamadas).toEqual([{ metodo: "POST", ruta: "/api/jobs/j1/omitir-jev", cuerpo: undefined }]);
    expect((screen.getByRole("button", { name: "Seguir sin Jev" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Se cancela la espera; la lectura sigue sin la opinión de Jev/)).toBeTruthy();

    emitir("evento", evento(2, "Se sigue sin la segunda opinión de Jev por decisión del usuario.", { etapa: "sistema", tipo: "sistema", datos: { jev: "omitido" } }));
    expect(screen.queryByRole("button", { name: "Seguir sin Jev" })).toBeNull();
  });

  it("si el trabajo ya terminó al pulsar «Seguir sin Jev» no muestra un error", async () => {
    await montarProgreso();
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 409, json: async () => ({ detail: "La ejecución ya terminó." }) })));
    emitir("evento", evento(1, "Consultando la segunda opinión de Jev.", { tipo: "verifica", datos: { jev: "consultando" } }));

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Seguir sin Jev" }));
    });
    expect(toasts.value).toEqual([]);
  });

  it("si no se pudo avisar al servidor, lo dice y deja volver a intentarlo", async () => {
    await montarProgreso();
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 500, json: async () => ({ detail: "boom" }) })));
    emitir("evento", evento(1, "Consultando la segunda opinión de Jev.", { tipo: "verifica", datos: { jev: "consultando" } }));

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Seguir sin Jev" }));
    });
    await avanzar(0);
    expect(toasts.value.map((t) => t.texto)).toEqual(["boom"]);
    expect((screen.getByRole("button", { name: "Seguir sin Jev" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("al terminar el trabajo el aviso de Jev no queda colgado", async () => {
    await montarProgreso();
    emitir("evento", evento(1, "Consultando la segunda opinión de Jev.", { tipo: "verifica", datos: { jev: "consultando" } }));
    expect(screen.getByRole("button", { name: "Seguir sin Jev" })).toBeTruthy();
    emitir("fin", { estado: "error", error: "boom" });
    expect(screen.queryByRole("button", { name: "Seguir sin Jev" })).toBeNull();
  });

  it("al terminar no muestra bloques de final ni consulta el estado del caso", async () => {
    const { llamadas } = await montarProgreso();
    emitir("evento", evento(1, "Se leen 1 archivos.", { datos: { archivos: 1 } }));
    emitir("fin", { estado: "terminado", error: null });
    await avanzar(0);

    expect(screen.getByText("Ejecución terminada")).toBeTruthy();
    expect(screen.queryByText("Comprobando el estado del caso…")).toBeNull();
    expect(screen.queryByText("La ejecución terminó.")).toBeNull();
    expect(screen.queryByRole("link", { name: "Ir a documentos" })).toBeNull();
    expect(screen.queryByText(/El borrador está listo|El fallo y los documentos están listos/)).toBeNull();
    expect(llamadas.some((l) => l.ruta.includes("/api/casos/"))).toBe(false);
  });

  it("si el proceso termina con error no muestra «La ejecución se detuvo»: lo decide la pantalla de documentos", async () => {
    const { llamadas } = await montarProgreso();
    emitir("evento", evento(1, "No se pudo leer 02.pdf.", { tipo: "error" }));
    emitir("fin", { estado: "error", error: "El OCR falló." });
    await avanzar(0);

    expect(screen.getByText("Ejecución detenida por un error")).toBeTruthy();
    expect(screen.getByText("No se pudo leer 02.pdf.")).toBeTruthy();
    expect(screen.queryByText("La ejecución se detuvo")).toBeNull();
    expect(screen.queryByRole("button", { name: "Continuar" })).toBeNull();
    expect(llamadas.some((l) => l.ruta.includes("/api/casos/"))).toBe(false);
  });

  it("si se pierde la conexión con los eventos lo dice en la barra, sin aviso ni «Reintentar»", async () => {
    await montarProgreso();
    emitir("evento", evento(1, "Se leen 1 archivos."));
    for (let i = 0; i < 9; i++) {
      emitir("error");
      await avanzar(5000);
    }

    expect(screen.getByText("Sin conexión con el servidor")).toBeTruthy();
    expect(screen.queryByText("Se perdió la conexión con el servidor")).toBeNull();
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
  });

  it("sondea el job cada 1200 ms y avisa una sola vez al terminar", async () => {
    let consultas = 0;
    const { alTerminar } = await montarProgreso(() => {
      consultas += 1;
      return ok({ id: "j1", caso: "c1", cmd: "nuevo", estado: consultas < 3 ? "corriendo" : "terminado", error: null });
    });
    expect(consultas).toBe(1);

    await avanzar(1199);
    expect(consultas).toBe(1);
    await avanzar(1);
    expect(consultas).toBe(2);
    expect(alTerminar).not.toHaveBeenCalled();

    await avanzar(1200);
    expect(consultas).toBe(3);
    expect(alTerminar).toHaveBeenCalledTimes(1);
    expect(alTerminar.mock.calls[0]![0]).toMatchObject({ id: "j1", estado: "terminado" });

    await avanzar(10_000);
    expect(consultas).toBe(3);
  });

  it("si el sondeo falla no da la lectura por terminada: avisa que no pudo comprobarla y sigue intentando", async () => {
    let consultas = 0;
    let respuesta: Salida = fallo(500, "boom");
    const { alTerminar, alPerderse } = await montarProgreso(() => {
      consultas += 1;
      return respuesta;
    });

    expect(screen.queryByText("No se pudo comprobar si el expediente se leyó")).toBeNull();
    await avanzar(1200);
    await avanzar(2400);
    expect(consultas).toBe(3);
    expect(screen.getByText("No se pudo comprobar si el expediente se leyó")).toBeTruthy();
    expect(screen.getByText(/no se da por leída hasta que el servidor lo confirme/)).toBeTruthy();
    expect(alTerminar).not.toHaveBeenCalled();
    expect(alPerderse).not.toHaveBeenCalled();

    await avanzar(4800);
    expect(consultas).toBe(4);
    respuesta = ok({ id: "j1", caso: "c1", cmd: "nuevo", estado: "terminado", error: null });
    await avanzar(5000);
    expect(alTerminar).toHaveBeenCalledTimes(1);
    expect(alTerminar.mock.calls[0]![0]).toMatchObject({ estado: "terminado" });
  });

  it("«Comprobar de nuevo» consulta el trabajo al instante y quita el aviso si responde que sigue corriendo", async () => {
    let consultas = 0;
    let respuesta: Salida = fallo(500, "boom");
    const { alTerminar } = await montarProgreso(() => {
      consultas += 1;
      return respuesta;
    });
    await avanzar(1200);
    await avanzar(2400);
    expect(screen.getByText("No se pudo comprobar si el expediente se leyó")).toBeTruthy();

    respuesta = ok({ id: "j1", caso: "c1", cmd: "nuevo", estado: "corriendo", error: null });
    const antes = consultas;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Comprobar de nuevo" }));
    });
    await avanzar(0);
    expect(consultas).toBe(antes + 1);
    expect(screen.queryByText("No se pudo comprobar si el expediente se leyó")).toBeNull();
    expect(alTerminar).not.toHaveBeenCalled();
  });

  it("si el servidor ya no tiene el trabajo lo avisa como perdido, no como terminado, y deja de sondear", async () => {
    const { alTerminar, alPerderse, llamadas } = await montarProgreso(() => fallo(404, "Job no encontrado."));

    expect(alPerderse).toHaveBeenCalledTimes(1);
    expect(alTerminar).not.toHaveBeenCalled();
    const antes = llamadas.length;
    await avanzar(10_000);
    expect(llamadas.length).toBe(antes);
  });

  it("un 404 que no es del trabajo cuenta como una comprobación fallida", async () => {
    const { alPerderse, alTerminar } = await montarProgreso(() => fallo(404, "No encontrado."));

    await avanzar(10_000);
    expect(alPerderse).not.toHaveBeenCalled();
    expect(alTerminar).not.toHaveBeenCalled();
    expect(screen.getByText("No se pudo comprobar si el expediente se leyó")).toBeTruthy();
  });

  it("al desmontar deja de sondear y cierra el flujo de eventos", async () => {
    const { alTerminar, llamadas } = await montarProgreso();
    const antes = llamadas.length;

    cleanup();
    await avanzar(10_000);

    expect(llamadas.length).toBe(antes);
    expect(fuente().cerrada).toBe(true);
    expect(alTerminar).not.toHaveBeenCalled();
  });

  it("sin EventSource muestra el spinner y el reloj, sin barra ni línea de tiempo, y sigue sondeando", async () => {
    vi.stubGlobal("EventSource", undefined);
    let consultas = 0;
    const { alTerminar } = await montarProgreso(() => {
      consultas += 1;
      return ok({ id: "j1", caso: "c1", cmd: "nuevo", estado: consultas < 2 ? "corriendo" : "terminado", error: null });
    });

    expect(FuenteSimulada.instancias).toHaveLength(0);
    expect(screen.getByText("Leyendo el expediente…")).toBeTruthy();
    expect(document.querySelector(".giro")).toBeTruthy();
    expect(screen.getByText(/Lleva 0 s\./)).toBeTruthy();
    expect(document.querySelector(".tz-top")).toBeNull();
    expect(screen.queryByRole("list", { name: "Etapas del proceso" })).toBeNull();

    await avanzar(3000);
    expect(screen.getByText(/Lleva 3 s\./)).toBeTruthy();
    expect(alTerminar).toHaveBeenCalledTimes(1);
  });
});

describe("Documentos: los errores de lo que se pide se ven junto a los botones", () => {
  const barra = () => document.querySelector(".docs-accion") as HTMLElement;
  const cambiarRol = async () => fireEvent.change(await screen.findByRole("combobox", { name: "Rol de 004.pdf" }), { target: { value: "memorial" } });

  it("un error al guardar los cambios sale dentro de la barra fija, no arriba de la página", async () => {
    base(estadoRevision(), { "PUT /api/casos/c1/revision": () => fallo(500, "No se pudo guardar la revisión: disco lleno.") });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    const alerta = await within(barra()).findByRole("alert");
    expect(alerta.textContent).toBe("No se pudo guardar la revisión: disco lleno.");
    expect(screen.getAllByRole("alert").every((a) => barra().contains(a))).toBe(true);
    expect(within(barra()).getByRole("button", { name: "Guardar cambios" })).toBeTruthy();
  });

  it("un error al iniciar la redacción sale dentro de la barra fija", async () => {
    base(estadoRevision(), { "POST /api/casos/c1/run": () => fallo(500, "No se pudo iniciar: el servicio de IA no responde.") });
    render(<Documentos caso="c1" />);
    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    expect((await within(barra()).findByRole("alert")).textContent).toBe("No se pudo iniciar: el servicio de IA no responde.");
    expect(screen.getAllByRole("alert").every((a) => barra().contains(a))).toBe(true);
  });

  it("un error al guardar solo el término (caso ya redactado) sale en la barra, no arriba", async () => {
    base({ ...estadoRevision(), estado: "esperando_decision" }, {
      "GET /api/casos/c1/termino": () => ok(TERMINO_PROPUESTO),
      "PUT /api/casos/c1/termino": () => fallo(500, "No se pudo guardar el término: disco lleno"),
    });
    render(<Documentos caso="c1" />);
    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar término" }));

    expect((await within(barra()).findByRole("alert")).textContent).toBe("No se pudo guardar el término: disco lleno");
    expect(screen.getAllByRole("alert").every((a) => barra().contains(a))).toBe(true);
  });

  it("el error se quita de la barra al reintentar con éxito", async () => {
    let intento = 0;
    base(estadoRevision(), { "PUT /api/casos/c1/revision": () => (++intento === 1 ? fallo(500, "No se pudo guardar la revisión: disco lleno.") : ok(estadoRevision())) });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await within(barra()).findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });
});

describe("Documentos: un 409 no siempre es «ejecución en curso»", () => {
  const cambiarRol = async () => fireEvent.change(await screen.findByRole("combobox", { name: "Rol de 004.pdf" }), { target: { value: "memorial" } });
  const YA_INICIADO = "El caso ya se inició; la revisión de documentos ya no es posible.";

  it("si el caso ya se inició desde otra pestaña, muestra lo que dijo el servidor y dice que lo cambiado no se guardó", async () => {
    let iniciado = false;
    base(estadoRevision(), {
      "GET /api/casos/c1/estado": () => ok(iniciado ? { ...estadoRevision(), estado: "esperando_decision" } : estadoRevision()),
      "PUT /api/casos/c1/revision": () => {
        iniciado = true;
        return fallo(409, YA_INICIADO);
      },
    });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    const alerta = await screen.findByText(new RegExp(YA_INICIADO));
    expect(alerta.textContent).toBe(`${YA_INICIADO} Lo que cambió en los roles y en los datos del auto no se guardó.`);
    expect(screen.queryByText("Ya hay una ejecución en curso para este caso.")).toBeNull();
    expect(screen.queryByRole("link", { name: "Ver el proceso" })).toBeNull();
    await waitFor(() => expect(screen.getByText("La redacción terminó. Revise el borrador y tome su decisión.")).toBeTruthy());
    expect(screen.queryByText(/rol cambiado/)).toBeNull();
    expect(screen.queryByText(/Los roles cambiados se aplican al guardar/)).toBeNull();
  });

  it("si el caso ya se inició, el término editado sigue ahí y se puede guardar aparte", async () => {
    let iniciado = false;
    base(estadoRevision(), {
      "GET /api/casos/c1/estado": () => ok(iniciado ? { ...estadoRevision(), estado: "esperando_decision" } : estadoRevision()),
      "GET /api/casos/c1/termino": () => ok(TERMINO_PROPUESTO),
      "PUT /api/casos/c1/revision": () => {
        iniciado = true;
        return fallo(409, YA_INICIADO);
      },
      "PUT /api/casos/c1/termino": () => ok({ ...TERMINO_PROPUESTO, por_defecto: false }),
    });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    await grupoTermino();
    fireEvent.input(campo("Plazo (días)"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    await screen.findByText(/El caso ya se inició/);
    await waitFor(() => expect(screen.getByText("La redacción terminó. Revise el borrador y tome su decisión.")).toBeTruthy());
    expect(campo("Plazo (días)").value).toBe("30");
    const barra = document.querySelector(".docs-accion") as HTMLElement;
    expect(within(barra).getByText("término editado.")).toBeTruthy();
    expect(within(barra).queryByText(/rol cambiado/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Guardar término" }));
    await waitFor(() => expect(toasts.value.some((t) => t.texto === "Término guardado.")).toBe(true));
  });

  it("«Iniciar redacción» de una pestaña vieja: dice que el caso ya cambió, lleva al paso actual y no abre Proceso", async () => {
    const mensaje = "El caso ya cambió: la redacción ya se inició y terminó, y el borrador espera la decisión. No se inició otra redacción.";
    let iniciado = false;
    const llamadas = base(estadoRevision(), {
      "GET /api/casos/c1/estado": () => ok(iniciado ? { ...estadoRevision(), estado: "esperando_decision" } : estadoRevision()),
      "POST /api/casos/c1/run": () => {
        iniciado = true;
        return { estado: 409, cuerpo: { detail: { codigo: "caso_cambiado", estado: "esperando_decision", mensaje } } };
      },
    });
    render(<Documentos caso="c1" />);
    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));

    const alerta = await screen.findByText(mensaje);
    expect(alerta.textContent).toBe(mensaje);
    expect(screen.getAllByRole("link", { name: "Ver el borrador" })[0]?.getAttribute("href")).toBe("#/segunda/c1/borrador");
    expect(screen.queryByText("Ya hay una ejecución en curso para este caso.")).toBeNull();
    expect(location.hash).toBe("#/segunda/c1/documentos");
    await waitFor(() => expect(screen.getByText("La redacción terminó. Revise el borrador y tome su decisión.")).toBeTruthy());
    expect(llamadas.filter((l) => l.metodo === "POST").length).toBe(1);
  });

  it("un fallo interno (500) muestra su mensaje, no «ejecución en curso»", async () => {
    const texto = "No se pudo guardar la revisión por un error del servidor; lo guardado puede haber quedado incompleto. Intente de nuevo y compruebe los datos que muestra la pantalla; si persiste, avise a quien administra la herramienta.";
    base(estadoRevision(), { "PUT /api/casos/c1/revision": () => fallo(500, texto) });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    expect((await screen.findByRole("alert")).textContent).toBe(texto);
    expect(screen.queryByText(/ejecución en curso/)).toBeNull();
    expect((screen.getByRole("combobox", { name: "Rol de 004.pdf" }) as HTMLSelectElement).value).toBe("memorial");
  });

  it("una ejecución en curso de verdad sigue enlazando al proceso y conserva lo editado", async () => {
    base(estadoRevision(), { "PUT /api/casos/c1/revision": () => fallo(409, "Ya hay una ejecución en curso para este caso.") });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    expect(await screen.findByText("Ya hay una ejecución en curso para este caso.")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Ver el proceso" })[0]?.getAttribute("href")).toBe("#/segunda/c1/proceso");
    expect((screen.getByRole("combobox", { name: "Rol de 004.pdf" }) as HTMLSelectElement).value).toBe("memorial");
  });
});

describe("Documentos: vaciar el accionante o la accionada", () => {
  const campoAuto = (nombre: string) => screen.getByLabelText(nombre) as HTMLInputElement;
  const guardado = (accionante: string | null) => estadoRevision(ingesta(DOCS, { auto: { ...ingesta(DOCS).auto!, accionante } }));

  it("avisa antes de guardar que se usará el nombre leído, y el servidor lo repone", async () => {
    const llamadas = base(estadoRevision(), { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);
    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.input(campoAuto("Accionante"), { target: { value: "   " } });

    const nota = document.getElementById("auto-accionante-mensaje");
    expect(nota?.textContent).toBe(
      "Vacío: al guardar se usará el nombre leído del expediente; este campo no se puede dejar en blanco. Si no se leyó ninguno, el auto saldrá con el marcador de «falta».",
    );
    expect(campoAuto("Accionante").getAttribute("aria-describedby")).toBe("auto-accionante-mensaje");

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(toasts.value.some((t) => t.texto === "Cambios guardados.")).toBe(true));
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ auto: { accionante: null } });
    const aviso = toasts.value.find((t) => t.tipo === "alerta");
    expect(aviso?.texto).toBe(
      "«Accionante» quedó con el nombre leído del expediente (MARTA QUINTERO): este campo no se puede dejar vacío. Si no es correcto, escriba el nombre correcto.",
    );
    expect(campoAuto("Accionante").value).toBe("MARTA QUINTERO");
    expect(document.getElementById("auto-accionante-mensaje")).toBeNull();
  });

  it("si no se leyó ningún nombre y el servidor lo deja vacío, lo dice y avisa del marcador de falta", async () => {
    const llamadas = base(estadoRevision(), { "PUT /api/casos/c1/revision": () => ok(guardado(null)) });
    render(<Documentos caso="c1" />);
    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.input(campoAuto("Accionante"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(toasts.value.some((t) => t.tipo === "alerta")).toBe(true));
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ auto: { accionante: null } });
    expect(toasts.value.find((t) => t.tipo === "alerta")?.texto).toBe(
      "«Accionante» quedó vacío: no se leyó ningún nombre en el expediente y el auto saldrá con el marcador ⟦FALTA: accionante⟧. Escriba el nombre para completarlo.",
    );
  });

  it("no inventa un aviso si el nombre se cambió por otro o no había nombre leído", async () => {
    base(guardado(null), { "PUT /api/casos/c1/revision": () => ok(guardado("OTRA PERSONA")) });
    render(<Documentos caso="c1" />);
    await screen.findByLabelText("Rol de 001.pdf");
    fireEvent.input(campoAuto("Accionante"), { target: { value: "   " } });
    expect(document.getElementById("auto-accionante-mensaje")).toBeNull();
    fireEvent.input(campoAuto("Accionante"), { target: { value: "OTRA PERSONA" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(toasts.value.some((t) => t.texto === "Cambios guardados.")).toBe(true));
    expect(toasts.value.some((t) => t.tipo === "alerta")).toBe(false);
  });

  it("la ayuda del formulario dice que no se pueden dejar en blanco", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);
    expect(await screen.findByText(/El accionante y la accionada no se pueden dejar en blanco: si los vacía, al guardar se usa el nombre leído del expediente\./)).toBeTruthy();
  });
});

describe("Documentos: salir con cambios sin guardar", () => {
  const cambiarRol = async () => fireEvent.change(await screen.findByRole("combobox", { name: "Rol de 004.pdf" }), { target: { value: "memorial" } });
  const salida = () => new Event("beforeunload", { cancelable: true });

  it("pide confirmar al salir por un enlace con roles o datos del auto editados, y «Seguir editando» conserva todo", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("link", { name: "Segunda instancia" }));

    const dialogo = (await screen.findByRole("heading", { name: "Hay cambios sin guardar" })).closest("dialog") as HTMLElement;
    expect(dialogo.textContent).toContain("Si sale ahora, pierde lo que cambió en esta pantalla: 1 rol cambiado.");
    expect(location.hash).toBe("#/segunda/c1/documentos");
    fireEvent.click(within(dialogo).getByRole("button", { name: "Seguir editando" }));
    await waitFor(() => expect(dialogo.hasAttribute("open")).toBe(false));
    expect(location.hash).toBe("#/segunda/c1/documentos");
    expect((screen.getByRole("combobox", { name: "Rol de 004.pdf" }) as HTMLSelectElement).value).toBe("memorial");
  });

  it("«Salir sin guardar» navega al destino pedido", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);
    fireEvent.input(await screen.findByLabelText("Accionante"), { target: { value: "OTRA PERSONA" } });
    fireEvent.click(screen.getByRole("link", { name: "Inicio" }));

    const dialogo = (await screen.findByRole("heading", { name: "Hay cambios sin guardar" })).closest("dialog") as HTMLElement;
    expect(dialogo.textContent).toContain("datos del auto editados");
    fireEvent.click(within(dialogo).getByRole("button", { name: "Salir sin guardar" }));
    await waitFor(() => expect(location.hash).toBe("#/"));
  });

  it("recargar o cerrar la pestaña con cambios sin guardar lo advierte; sin cambios no", async () => {
    base(estadoRevision());
    render(<Documentos caso="c1" />);
    await screen.findByLabelText("Rol de 001.pdf");
    const limpia = salida();
    window.dispatchEvent(limpia);
    expect(limpia.defaultPrevented).toBe(false);

    await cambiarRol();
    const sucia = salida();
    window.dispatchEvent(sucia);
    expect(sucia.defaultPrevented).toBe(true);
  });

  it("guardar quita la advertencia", async () => {
    base(estadoRevision(), { "PUT /api/casos/c1/revision": () => ok(estadoRevision()) });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(toasts.value.some((t) => t.texto === "Cambios guardados.")).toBe(true));
    const evento = salida();
    window.dispatchEvent(evento);
    expect(evento.defaultPrevented).toBe(false);
    fireEvent.click(screen.getByRole("link", { name: "Segunda instancia" }));
    expect(screen.queryByRole("heading", { name: "Hay cambios sin guardar" })).toBeNull();
  });

  it("iniciar la redacción guarda y navega al proceso sin pedir confirmación", async () => {
    base(estadoRevision(), {
      "PUT /api/casos/c1/revision": () => ok(estadoRevision()),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);
    await cambiarRol();
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(screen.queryByRole("heading", { name: "Hay cambios sin guardar" })).toBeNull();
  });

  describe("con el caso ya redactado, el término editado sin guardar", () => {
    const redactado = () =>
      base({ ...estadoRevision(), estado: "esperando_decision" }, {
        "GET /api/casos/c1/termino": () => ok(TERMINO_PROPUESTO),
        "PUT /api/casos/c1/termino": () => ok({ ...TERMINO_PROPUESTO, por_defecto: false }),
      });

    it("se refleja en la barra y pide confirmar antes de «Ver el borrador»", async () => {
      redactado();
      render(<Documentos caso="c1" />);
      await grupoTermino();
      expect(within(document.querySelector(".docs-accion") as HTMLElement).queryByText(/término editado/)).toBeNull();
      fireEvent.input(campo("Plazo (días)"), { target: { value: "30" } });

      expect(within(document.querySelector(".docs-accion") as HTMLElement).getByText("término editado.")).toBeTruthy();
      fireEvent.click(screen.getByRole("link", { name: "Ver el borrador" }));
      const dialogo = (await screen.findByRole("heading", { name: "Hay cambios sin guardar" })).closest("dialog") as HTMLElement;
      expect(dialogo.textContent).toContain("término editado");
      expect(location.hash).toBe("#/segunda/c1/documentos");
      const evento = salida();
      window.dispatchEvent(evento);
      expect(evento.defaultPrevented).toBe(true);
    });

    it("tras «Guardar término» ya no hay nada que proteger", async () => {
      redactado();
      render(<Documentos caso="c1" />);
      await grupoTermino();
      fireEvent.input(campo("Plazo (días)"), { target: { value: "30" } });
      fireEvent.click(screen.getByRole("button", { name: "Guardar término" }));
      await waitFor(() => expect(toasts.value.some((t) => t.texto === "Término guardado.")).toBe(true));
      const evento = salida();
      window.dispatchEvent(evento);
      expect(evento.defaultPrevented).toBe(false);
    });
  });
});
