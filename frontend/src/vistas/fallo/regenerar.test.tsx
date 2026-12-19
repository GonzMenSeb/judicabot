import { fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Vista } from "../../api/contrato";
import { casoActual, estadoServidor, jobActual, toasts } from "../../estado";
import Fallo from "./index";

const P = "02SegundaInstancia/C01Principal";
const ARCHIVOS = [`${P}/003FalloSegunda202600412.docx`, "trabajo/informe_verificacion.docx"];
const MOTIVO = "El fallo existe, pero no tiene vista previa: se generó antes de que existiera o la vista no se pudo guardar.";

const VISTA: Vista = {
  tipo: "fallo",
  sha256: "abc",
  paginas: [{ bloques: [{ id: "p1", tipo: "parrafo", origen: "modelo", seccion: null, segmentos: [{ texto: "Texto del fallo" }] }] }],
  citas: [],
  indice: [],
};

interface Servidor {
  vista: "ok" | "sin_vista";
  estado: Record<string, unknown>;
  runs: unknown[];
  runStatus: number;
  runDetalle: unknown;
  pidioEstadoServidor: boolean;
}

let servidor: Servidor;
const json = (cuerpo: unknown, status = 200) => new Response(JSON.stringify(cuerpo), { status, headers: { "Content-Type": "application/json" } });
const terminado = (extra: Record<string, unknown> = {}) => ({ ok: true, estado: "terminado", salidas: ARCHIVOS, job_activo: null, proveedor_llm: "anthropic", resumen: { citas: [] }, ...extra });

beforeEach(() => {
  servidor = { vista: "sin_vista", estado: terminado(), runs: [], runStatus: 200, runDetalle: null, pidioEstadoServidor: false };
  estadoServidor.value = null;
  jobActual.value = null;
  casoActual.value = null;
  toasts.value = [];
  location.hash = "#/segunda/c1/fallo";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (ruta: string, init?: RequestInit) => {
      if (ruta === "/api/casos/c1/vista/fallo") return servidor.vista === "ok" ? json(VISTA) : json({ detail: MOTIVO }, 404);
      if (ruta === "/api/casos/c1/salidas") return json({ archivos: ARCHIVOS });
      if (ruta === "/api/casos/c1/estado") return json(servidor.estado);
      if (ruta === "/api/casos/c1/resumen") return json({ id: "c1", nombre: "Quintero c. EPS", radicado: null, juzgado_a_quo: null, etapa: 4 });
      if (ruta === "/api/estado-servidor") {
        servidor.pidioEstadoServidor = true;
        return json({ proveedor: "anthropic", api_key: false, gemini_key: false, jev_key: false, jev_key_invalida: false, modelo: "m", modelos: [], modelos_gemini: [], festivos: [] });
      }
      if (init?.method === "POST" && ruta === "/api/casos/c1/run") {
        servidor.runs.push(JSON.parse(String(init.body)));
        return servidor.runStatus === 200 ? json({ job_id: "j7" }) : json({ detail: servidor.runDetalle }, servidor.runStatus);
      }
      return json({ detail: "no mockeado" }, 404);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Fallo: regenerar un fallo terminado", () => {
  it("el aviso de un fallo sin vista previa ofrece una acción real en vez de pedir algo que la aplicación no tiene", async () => {
    render(<Fallo caso="c1" />);
    const aviso = (await screen.findByText("El fallo no tiene vista previa")).closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain(MOTIVO);
    expect(aviso.textContent).toContain("sin llamar a la IA");
    expect(aviso.textContent).not.toMatch(/vuelva a generarlo/i);
    expect(within(aviso).getByRole("button", { name: "Regenerar el fallo" })).toBeTruthy();
  });

  it("pide confirmación, dice qué se reemplaza y que no cuesta nada, y solo entonces lanza la ejecución sin pedir la clave de la IA", async () => {
    render(<Fallo caso="c1" />);
    const aviso = (await screen.findByText("El fallo no tiene vista previa")).closest(".aviso") as HTMLElement;
    fireEvent.click(within(aviso).getByRole("button", { name: "Regenerar el fallo" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Regenerar el fallo?", hidden: true });
    const texto = dialogo.textContent ?? "";
    expect(texto).toContain("No se envía nada al proveedor de IA ni se genera ningún cobro");
    expect(texto).toContain("la decisión no cambia");
    expect(texto).toContain("Lo que hay ahora en el servidor se reemplaza");
    expect(texto).toMatch(/ediciones que haya hecho en Word a una copia descargada no pasan al fallo nuevo/);
    expect(texto).toContain("fecha de hoy");
    expect(texto).toContain("se conservan el fallo y los documentos actuales");
    expect(servidor.runs).toEqual([]);

    fireEvent.click(within(dialogo).getByRole("button", { name: "Regenerar el fallo" }));
    await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "regenerar_fallo" }]));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(jobActual.value).toBe("j7");
    expect(casoActual.value).toBe("c1");
    expect(servidor.pidioEstadoServidor).toBe(false);
  });

  it("cancelar no lanza nada", async () => {
    render(<Fallo caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Regenerar el fallo" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Regenerar el fallo?", hidden: true });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));
    expect(servidor.runs).toEqual([]);
    expect(location.hash).toBe("#/segunda/c1/fallo");
  });

  it("con la vista previa sana también se puede regenerar, desde las descargas", async () => {
    servidor.vista = "ok";
    render(<Fallo caso="c1" />);
    await screen.findByRole("heading", { name: "Vista previa del fallo" });
    const aside = screen.getByRole("complementary", { name: "Descargas" });
    fireEvent.click(within(aside).getByRole("button", { name: "Regenerar el fallo" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Regenerar el fallo?", hidden: true });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Regenerar el fallo" }));
    await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "regenerar_fallo" }]));
  });

  it("si el servidor dice que hay otra ejecución en curso, avisa y no navega", async () => {
    servidor.runStatus = 409;
    servidor.runDetalle = "Ya hay una ejecución en curso para este caso.";
    render(<Fallo caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Regenerar el fallo" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Regenerar el fallo?", hidden: true });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Regenerar el fallo" }));
    await waitFor(() => expect(servidor.runs).toHaveLength(1));
    expect(location.hash).toBe("#/segunda/c1/fallo");
    expect(jobActual.value).toBeNull();
  });

  it("si el caso ya cambió desde otra pestaña, dice el motivo del servidor y ofrece ir al paso actual, no «ejecución en curso»", async () => {
    const mensaje = "El caso ya cambió: solo se puede regenerar el fallo de un caso que ya lo tiene, y este caso ya no lo tiene.";
    servidor.runStatus = 409;
    servidor.runDetalle = { codigo: "caso_cambiado", estado: "error", mensaje };
    render(<Fallo caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Regenerar el fallo" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Regenerar el fallo?", hidden: true });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Regenerar el fallo" }));

    await waitFor(() => expect(toasts.value.map((t) => t.texto)).toEqual([mensaje]));
    expect(toasts.value[0]?.accion?.texto).toBe("Ir al proceso para continuar");
    toasts.value[0]?.accion?.alHacer();
    expect(location.hash).toBe("#/segunda/c1/proceso");
    expect(jobActual.value).toBeNull();
  });

  it("otro error del servidor se muestra en el diálogo, que sigue abierto para reintentar", async () => {
    servidor.runStatus = 503;
    servidor.runDetalle = "No se pudo escribir en la carpeta del caso.";
    render(<Fallo caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Regenerar el fallo" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Regenerar el fallo?", hidden: true });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Regenerar el fallo" }));
    expect(await within(dialogo).findByText("No se pudo regenerar")).toBeTruthy();
    expect(within(dialogo).getByText(/No se pudo escribir en la carpeta del caso/)).toBeTruthy();
    expect(location.hash).toBe("#/segunda/c1/fallo");
  });

  it.each([
    ["hay una ejecución en curso", { job_activo: "j1" }],
    ["el proceso quedó con un error", { estado: "error", ok: false, error: "El proceso quedó a medias." }],
  ])("no lo ofrece si %s", async (_, extra) => {
    servidor.estado = terminado(extra);
    render(<Fallo caso="c1" />);
    await screen.findByText("El fallo no tiene vista previa");
    expect(screen.queryByRole("button", { name: "Regenerar el fallo" })).toBeNull();
    expect(screen.queryByText(/sin llamar a la IA/)).toBeNull();
  });
});
