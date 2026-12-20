import { fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Vista } from "../../api/contrato";
import { casoActual, estadoServidor, jobActual, toasts } from "../../estado";
import { calcularAvisos } from "./datos";
import Fallo from "./index";

const P = "02SegundaInstancia/C01Principal";
const ARCHIVOS = [`${P}/003FalloSegunda202600412.docx`, `${P}/fallo.vista.json`, "trabajo/informe_verificacion.docx"];

const VISTA: Vista = {
  tipo: "fallo",
  sha256: "abc",
  paginas: [{ bloques: [{ id: "p1", tipo: "parrafo", origen: "modelo", seccion: null, segmentos: [{ texto: "Texto del fallo" }] }] }],
  citas: [],
  indice: [],
};

const BLOQUEO = "BLOQUEA: Ningún párrafo del caso concreto contiene un marcador de una cita verificada. Regla: use [[CITA:id]]; no lo transcriba.";
const AGOTADOS = "ALERTA: Se agotaron los 3 intentos de caso_concreto sin resolver los errores bloqueantes; revise manualmente.";

interface Servidor {
  estado: Record<string, unknown>;
  runs: unknown[];
  runStatus: number;
  runDetalle: unknown;
  claves: boolean;
}

let servidor: Servidor;
const json = (cuerpo: unknown, status = 200) => new Response(JSON.stringify(cuerpo), { status, headers: { "Content-Type": "application/json" } });

const estadoTerminado = (resumen: Record<string, unknown>) => ({
  ok: true,
  estado: "terminado",
  salidas: ARCHIVOS,
  job_activo: null,
  proveedor_llm: "anthropic",
  resumen: { citas: [], ...resumen },
});

beforeEach(() => {
  servidor = { estado: estadoTerminado({}), runs: [], runStatus: 200, runDetalle: "Ya hay una ejecución en curso para este caso.", claves: true };
  estadoServidor.value = null;
  jobActual.value = null;
  casoActual.value = null;
  toasts.value = [];
  location.hash = "#/segunda/c1/fallo";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (ruta: string, init?: RequestInit) => {
      if (ruta === "/api/casos/c1/vista/fallo") return json(VISTA);
      if (ruta === "/api/casos/c1/salidas") return json({ archivos: ARCHIVOS });
      if (ruta === "/api/casos/c1/estado") return json(servidor.estado);
      if (ruta === "/api/casos/c1/resumen") return json({ id: "c1", nombre: "Quintero c. EPS", radicado: null, juzgado_a_quo: null, etapa: 4 });
      if (ruta === "/api/estado-servidor") {
        return json({ proveedor: "anthropic", api_key: servidor.claves, gemini_key: false, jev_key: false, jev_key_invalida: false, modelo: "claude-sonnet-5-5", modelos: [], modelos_gemini: [], festivos: [] });
      }
      if (init?.method === "POST" && ruta === "/api/casos/c1/run") {
        servidor.runs.push(JSON.parse(String(init.body)));
        return servidor.runStatus === 200 ? json({ job_id: "j9" }) : json({ detail: servidor.runDetalle }, servidor.runStatus);
      }
      return json({ detail: "no mockeado" }, 404);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Fallo con reglas de calidad sin cumplir", () => {
  it("lo dice aparte de las alertas, con el texto para el despacho, y el chip no lo da por listo", async () => {
    servidor.estado = estadoTerminado({
      reglas_sin_cumplir: { caso_concreto: [BLOQUEO] },
      alertas: { ingesta: ["Una página no tiene texto."], caso_concreto: [BLOQUEO, AGOTADOS] },
    });
    render(<Fallo caso="c1" />);
    const aviso = await screen.findByText("Requiere revisión: el fallo se generó con reglas de calidad sin cumplir");
    expect(aviso).toBeTruthy();
    expect(screen.getByText(/No se cumplió 1 regla de calidad: 1 en el caso concreto\./)).toBeTruthy();
    expect(screen.getByText("Ningún párrafo del caso concreto contiene una cita de jurisprudencia verificada.")).toBeTruthy();
    expect(screen.queryByText(/Regla:|\[\[CITA|BLOQUEA/)).toBeNull();
    const aside = screen.getByRole("complementary", { name: "Descargas" });
    expect(within(aside).getByText("Requiere revisión")).toBeTruthy();
    expect(within(aside).queryByText("Fallo generado")).toBeNull();
    expect(within(aside).getByText(/El proceso registró 1 alerta/)).toBeTruthy();
    expect(within(aside).queryByText(/Se agotaron/)).toBeNull();
  });

  it("con un solo intento el aviso de que se agotó tampoco aparece entre las alertas del proceso", async () => {
    const uno = "ALERTA: Se agotó el único intento de caso_concreto sin resolver los errores bloqueantes; revise manualmente.";
    servidor.estado = estadoTerminado({
      reglas_sin_cumplir: { caso_concreto: [BLOQUEO] },
      alertas: { ingesta: ["Una página no tiene texto."], caso_concreto: [BLOQUEO, uno] },
    });
    render(<Fallo caso="c1" />);
    await screen.findByText("Requiere revisión: el fallo se generó con reglas de calidad sin cumplir");
    const aside = screen.getByRole("complementary", { name: "Descargas" });
    expect(within(aside).getByText(/El proceso registró 1 alerta/)).toBeTruthy();
    expect(within(aside).queryByText(/único intento/)).toBeNull();
  });

  it("sin reglas sin cumplir no muestra el aviso y el fallo figura como generado", async () => {
    render(<Fallo caso="c1" />);
    expect(await screen.findByText("Fallo generado")).toBeTruthy();
    expect(screen.queryByText(/Requiere revisión/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Rehacer el caso concreto" })).toBeNull();
  });

  it("rehacer el caso concreto pide confirmación, avisa del cobro y solo entonces lanza la ejecución", async () => {
    servidor.estado = estadoTerminado({ reglas_sin_cumplir: { caso_concreto: [BLOQUEO] }, alertas: { caso_concreto: [BLOQUEO, AGOTADOS] } });
    render(<Fallo caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Rehacer el caso concreto" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Rehacer el caso concreto?", hidden: true });
    expect(within(dialogo).getByText(/puede generar un cobro/)).toBeTruthy();
    expect(servidor.runs).toEqual([]);
    fireEvent.click(within(dialogo).getByRole("button", { name: "Rehacer el caso concreto" }));
    await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "rehacer_caso" }]));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c1/proceso"));
    expect(jobActual.value).toBe("j9");
    expect(casoActual.value).toBe("c1");
  });

  it("si el caso ya cambió desde otra pestaña, dice el motivo del servidor y ofrece ir al paso actual, no «ejecución en curso»", async () => {
    const mensaje = "El caso ya cambió: solo se puede rehacer el caso concreto de un fallo ya generado, y este caso ya no lo tiene.";
    servidor.runStatus = 409;
    servidor.runDetalle = { codigo: "caso_cambiado", estado: "esperando_decision", mensaje };
    servidor.estado = estadoTerminado({ reglas_sin_cumplir: { caso_concreto: [BLOQUEO] } });
    render(<Fallo caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Rehacer el caso concreto" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Rehacer el caso concreto?", hidden: true });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Rehacer el caso concreto" }));

    await waitFor(() => expect(toasts.value.map((t) => t.texto)).toEqual([mensaje]));
    expect(toasts.value[0]?.accion?.texto).toBe("Ver el borrador");
    toasts.value[0]?.accion?.alHacer();
    expect(location.hash).toBe("#/segunda/c1/borrador");
    expect(location.hash).not.toBe("#/segunda/c1/proceso");
    expect(jobActual.value).toBeNull();
  });

  it("sin la clave del proveedor no lanza nada y lo explica", async () => {
    servidor.claves = false;
    servidor.estado = estadoTerminado({ reglas_sin_cumplir: { caso_concreto: [BLOQUEO] } });
    render(<Fallo caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Rehacer el caso concreto" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Rehacer el caso concreto?", hidden: true });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Rehacer el caso concreto" }));
    expect(await within(dialogo).findByText(/Falta la clave de la API de/)).toBeTruthy();
    expect(servidor.runs).toEqual([]);
  });

  it("si lo bloqueante viene de antes del caso concreto no ofrece rehacerlo y dice que se corrige a mano", async () => {
    servidor.estado = estadoTerminado({ reglas_sin_cumplir: { consideraciones: ["BLOQUEA: Los identificadores de reparo (R1, R2, ...) deben ser únicos."] } });
    render(<Fallo caso="c1" />);
    expect(await screen.findByText(/Corríjalo a mano en el Word antes de firmar/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Rehacer el caso concreto" })).toBeNull();
  });
});

describe("calcularAvisos con reglas sin cumplir", () => {
  const alertas = { ingesta: ["Una página no tiene texto."], caso_concreto: [BLOQUEO, AGOTADOS] };

  it("saca los bloqueantes y el agotamiento de las alertas ordinarias", () => {
    const sin = calcularAvisos({ citas: [], alertas, archivos: ARCHIVOS });
    expect(sin.revise.find((a) => a.clave === "alertas")?.detalle?.some((l) => l.includes("BLOQUEA") || l.includes("Se agotaron"))).toBe(true);
    const con = calcularAvisos({ citas: [], alertas, reglas: { caso_concreto: [BLOQUEO] }, archivos: ARCHIVOS });
    expect(con.revise.find((a) => a.clave === "alertas")?.detalle).toEqual(["Documentos: Una página no tiene texto."]);
  });
});
