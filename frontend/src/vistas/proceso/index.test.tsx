import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Evento } from "../../api/contrato";
import { casoActual, estadoServidor, jobActual, toasts } from "../../estado";
import Proceso from "./index";
import { Seguimiento } from "./Seguimiento";

class FuenteSimulada {
  static instancias: FuenteSimulada[] = [];
  readonly url: string;
  cerrada = false;
  private oyentes = new Map<string, Array<(ev: Event) => void>>();

  constructor(url: string) {
    this.url = url;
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

const evento = (n: number, etapa: Evento["etapa"], tipo: Evento["tipo"] = "lee", texto = `paso ${n}`): Evento => ({
  n,
  t: new Date(Date.UTC(2026, 10, 3, 12, 0, n * 5)).toISOString(),
  etapa,
  tipo,
  texto,
  datos: null,
});

interface Servidor {
  estado: Record<string, unknown>;
  estadoStatus: number;
  resumen: Record<string, unknown>;
  llamadas: string[];
  jobs: Record<string, { caso: string; cmd: string }>;
  nuevoJob: string;
  runs: unknown[];
  descartes: unknown[];
  descarteStatus: number;
  claves: { api_key?: boolean; gemini_key?: boolean } | null;
  claveGuardada: unknown;
  preferencias: unknown[];
  preferenciasStatus: number;
  jobStatus: number | null;
  /** Mientras no se resuelva, la lectura del estado del caso no responde. */
  esperaEstado: Promise<void> | null;
}

let servidor: Servidor;

const json = (cuerpo: unknown, status = 200) => new Response(JSON.stringify(cuerpo), { status, headers: { "Content-Type": "application/json" } });

function instalarFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (ruta: string, init?: RequestInit) => {
      const metodo = init?.method ?? "GET";
      servidor.llamadas.push(ruta);
      if (/^\/api\/casos\/c1\/resumen$/.test(ruta)) return json(servidor.resumen);
      if (/^\/api\/casos\/c1\/estado$/.test(ruta)) {
        await servidor.esperaEstado;
        return json(servidor.estado, servidor.estadoStatus);
      }
      if (ruta === "/api/estado-servidor" && servidor.claves) {
        return json({ proveedor: "anthropic", api_key: false, gemini_key: false, jev_key: false, jev_key_invalida: false, modelo: "claude-sonnet-5-5", modelos: [], modelos_gemini: [], festivos: [], ...servidor.claves });
      }
      if (metodo === "POST" && ruta === "/api/ia/proveedores") {
        servidor.claveGuardada = JSON.parse(String(init?.body));
        servidor.claves = { ...servidor.claves, [(servidor.claveGuardada as { tipo: string }).tipo === "gemini" ? "gemini_key" : "api_key"]: true };
        return json({ ok: true });
      }
      if (metodo === "PUT" && ruta === "/api/ia") {
        servidor.preferencias.push(JSON.parse(String(init?.body)));
        return servidor.preferenciasStatus === 200 ? json({}) : json({ detail: "No se pudo guardar." }, servidor.preferenciasStatus);
      }
      if (metodo === "POST" && ruta === "/api/casos/c1/run") {
        servidor.runs.push(JSON.parse(String(init?.body)));
        return json({ job_id: servidor.nuevoJob });
      }
      if (metodo === "POST" && ruta === "/api/casos/c1/descartar-correccion") {
        servidor.descartes.push(JSON.parse(String(init?.body)));
        if (servidor.descarteStatus !== 200) return json({ detail: "El estado del caso cambió. Recargue Proceso antes de descartar la corrección." }, servidor.descarteStatus);
        servidor.estado = { ok: true, estado: "esperando_decision", error: null, job_activo: null, correccion_descartada: true, resumen: {} };
        return json({ ok: true });
      }
      const job = /^\/api\/jobs\/([^/]+)$/.exec(ruta)?.[1];
      if (job) {
        if (servidor.jobStatus) return json({ detail: "boom" }, servidor.jobStatus);
        const datos = servidor.jobs[job];
        return datos ? json({ id: job, estado: "corriendo", error: null, ...datos }) : json({ detail: "Job no encontrado." }, 404);
      }
      return json({ detail: "no mockeado" }, 404);
    }),
  );
}

const ultima = () => FuenteSimulada.instancias[FuenteSimulada.instancias.length - 1]!;
const emitir = (tipo: string, datos?: unknown) => act(() => ultima().emitir(tipo, datos));

async function montar(caso = "c1") {
  render(<Proceso caso={caso} />);
  await waitFor(() => expect(FuenteSimulada.instancias.length).toBeGreaterThan(0));
}

const etapa = (nombre: RegExp) => screen.getByRole("button", { name: nombre });

beforeEach(() => {
  FuenteSimulada.instancias = [];
  servidor = {
    estado: { ok: true, estado: "revision", error: null, job_activo: "j1", resumen: {} },
    estadoStatus: 200,
    resumen: { id: "c1", nombre: "Quintero c. EPS", radicado: "05001408800920260041200", juzgado_a_quo: "Juzgado 9 Penal Municipal", etapa: 1 },
    llamadas: [],
    jobs: { j1: { caso: "c1", cmd: "iniciar" } },
    nuevoJob: "j2",
    runs: [],
    descartes: [],
    descarteStatus: 200,
    claves: null,
    claveGuardada: null,
    preferencias: [],
    preferenciasStatus: 200,
    jobStatus: null,
    esperaEstado: null,
  };
  estadoServidor.value = null;
  jobActual.value = null;
  casoActual.value = null;
  toasts.value = [];
  instalarFetch();
  vi.stubGlobal("EventSource", FuenteSimulada);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("proceso en vivo", () => {
  it("agrupa los eventos por etapa y sigue la etapa activa", async () => {
    await montar();
    expect(ultima().url).toBe("/api/jobs/j1/eventos");
    emitir("open");
    emitir("evento", evento(1, "ingesta", "lee", "Abro la carpeta"));
    emitir("evento", evento(2, "ingesta", "verifica", "OCR listo"));
    emitir("evento", evento(3, "apertura", "escribe", "Redacto los antecedentes"));

    expect(await screen.findByRole("heading", { level: 2, name: "Apertura" })).toBeTruthy();
    expect(etapa(/Lectura del expediente/).textContent).toContain("2 pasos");
    expect(etapa(/^Apertura/).textContent).toContain("1 paso");
    expect(etapa(/^Apertura/).textContent).toContain("(en curso)");
    expect(etapa(/Lectura del expediente/).textContent).toContain("(completada)");
    expect(etapa(/Verificación de citas/).textContent).toContain("(pendiente)");
    expect(screen.getByText("Redacto los antecedentes")).toBeTruthy();
    expect(screen.queryByText("Abro la carpeta")).toBeNull();
    expect(screen.getByText("Conectado · Apertura")).toBeTruthy();
  });

  it("permite fijar una etapa y volver a seguir lo que ocurre", async () => {
    await montar();
    emitir("evento", evento(1, "ingesta", "lee", "Abro la carpeta"));
    emitir("evento", evento(2, "apertura", "lee", "Entrego los documentos"));

    fireEvent.click(etapa(/Lectura del expediente/));
    expect(screen.getByRole("heading", { level: 2, name: "Lectura del expediente" })).toBeTruthy();
    expect(screen.getByText("Abro la carpeta")).toBeTruthy();
    expect(etapa(/Lectura del expediente/).getAttribute("aria-pressed")).toBe("true");

    emitir("evento", evento(3, "apertura", "escribe", "Redacto"));
    expect(screen.getByRole("heading", { level: 2, name: "Lectura del expediente" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Volver a lo que ocurre ahora" }));
    expect(screen.getByRole("heading", { level: 2, name: "Apertura" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Volver a lo que ocurre ahora" })).toBeNull();
  });

  it("muestra «Razona» solo si llegan eventos de ese tipo", async () => {
    await montar();
    emitir("evento", evento(1, "ingesta", "lee", "Abro la carpeta"));
    expect(screen.queryByText("Razona")).toBeNull();
    expect(screen.getByText(/Pasos registrados por el sistema/)).toBeTruthy();

    emitir("evento", evento(2, "ingesta", "razona", "El fallo dice NIEGA"));
    expect(screen.getByText("Razona")).toBeTruthy();
    expect(screen.getByText(/Resumen del razonamiento del modelo/)).toBeTruthy();
  });

  it("pinta el texto del expediente como texto, nunca como HTML", async () => {
    await montar();
    const peligroso = '<img src="x" onerror="alert(1)"><b>negrita</b>';
    emitir("evento", evento(1, "ingesta", "lee", peligroso));
    expect(screen.getByText(peligroso)).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector(".tz-x b")).toBeNull();
  });

  it("al terminar con el borrador listo ofrece «Ver el borrador»", async () => {
    servidor.estado = { ok: true, estado: "esperando_decision", error: null, job_activo: "j1", resumen: {} };
    await montar();
    emitir("evento", evento(1, "verificacion", "verifica"));
    emitir("fin", { estado: "terminado", error: null });

    const enlace = await screen.findByRole("link", { name: "Ver el borrador" });
    expect(enlace.getAttribute("href")).toBe("#/segunda/c1/borrador");
    expect(screen.getByText("Ejecución terminada")).toBeTruthy();
    expect(ultima().cerrada).toBe(true);
  });

  it("al terminar con el fallo listo ofrece «Ver el fallo»", async () => {
    servidor.estado = { ok: true, estado: "terminado", error: null, job_activo: "j1", resumen: {} };
    await montar();
    emitir("evento", evento(1, "documentos", "escribe"));
    emitir("fin", { estado: "terminado", error: null });
    const enlace = await screen.findByRole("link", { name: "Ver el fallo" });
    expect(enlace.getAttribute("href")).toBe("#/segunda/c1/fallo");
  });

  it("en error muestra el mensaje y «Continuar» abre una nueva conexión", async () => {
    await montar();
    emitir("evento", evento(1, "consideraciones", "error", "El modelo respondió mal"));
    emitir("fin", { estado: "error", error: "No se pudo validar la respuesta del modelo." });

    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("No se pudo validar la respuesta del modelo.")).toBeTruthy();
    expect(within(alerta).getByRole("link", { name: "Volver a documentos" }).getAttribute("href")).toBe("#/segunda/c1/documentos");
    expect(etapa(/Consideraciones/).textContent).toContain("(con error)");

    const primera = ultima();
    fireEvent.click(within(alerta).getByRole("button", { name: "Continuar" }));
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(2));
    expect(servidor.runs).toEqual([{ cmd: "continuar" }]);
    expect(ultima().url).toBe("/api/jobs/j2/eventos");
    expect(primera.cerrada).toBe(true);
    expect(jobActual.value).toBe("j2");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("tras un fallo en vivo por clave ausente, «Continuar» pide la clave", async () => {
    servidor.estado = { ok: false, estado: "error", error: "Falta la clave.", job_activo: "j1", resumen: {}, proveedor_llm: "anthropic" };
    servidor.claves = { api_key: false };
    await montar();
    emitir("fin", {
      estado: "error",
      error: "Falta la clave de la API de Anthropic (ANTHROPIC_API_KEY): agréguela en Inteligencia artificial y vuelva a intentarlo.",
    });
    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByRole("link", { name: "Ir a Inteligencia artificial" }).getAttribute("href")).toBe("#/configuracion/ia");

    fireEvent.click(within(alerta).getByRole("button", { name: "Continuar" }));
    expect(await screen.findByLabelText("Clave de la API")).toBeTruthy();
    expect(servidor.runs).toEqual([]);
  });

  it("tras un fallo en vivo con tope, muestra el texto del tope y el botón", async () => {
    const tope =
      "La llamada a la IA falló 3 veces seguidas en la apertura (último error: El modelo rechazó la solicitud.). Revise la clave y el modelo en Inteligencia artificial y use «Reintentar de todos modos».";
    servidor.estado = { ok: false, estado: "error", error: tope, tope_intentos: true, job_activo: "j1", resumen: {}, proveedor_llm: "anthropic" };
    await montar();
    emitir("fin", { estado: "error", error: "El modelo rechazó la solicitud." });
    const alerta = await screen.findByRole("alert");
    expect(await within(alerta).findByText(tope)).toBeTruthy();
    expect(within(alerta).getByRole("button", { name: "Reintentar de todos modos" })).toBeTruthy();
    expect(within(alerta).queryByRole("button", { name: "Continuar" })).toBeNull();
  });

  describe("corte por el tope de salida", () => {
    const corte =
      "La respuesta se cortó por el límite de salida (64.000 tokens). Baje el esfuerzo de razonamiento en Inteligencia artificial y pulse «Continuar».";
    const sugerencia = { nodo: "apertura", modelo: "claude-haiku-5-5", actual: "xhigh", sugerido: "high" };

    it("deja el mensaje de siempre y ofrece bajar el esfuerzo con un botón que solo guarda la preferencia", async () => {
      servidor.estado = { ok: false, estado: "error", error: corte, job_activo: "j1", resumen: {}, proveedor_llm: "anthropic", sugerencia_esfuerzo: sugerencia };
      await montar();
      emitir("fin", { estado: "error", error: corte });
      const alerta = await screen.findByRole("alert");
      expect(await within(alerta).findByText(corte)).toBeTruthy();
      expect(within(alerta).getByRole("button", { name: "Continuar" })).toBeTruthy();
      expect(within(alerta).getByRole("link", { name: "Ir a Inteligencia artificial" })).toBeTruthy();

      servidor.estado = { ok: false, estado: "error", error: corte, job_activo: null, resumen: {}, proveedor_llm: "anthropic", sugerencia_esfuerzo: null };
      fireEvent.click(within(alerta).getByRole("button", { name: "Cambiar a esfuerzo high" }));
      await waitFor(() => expect(servidor.preferencias).toEqual([{ effort: "high" }]));
      await waitFor(() => expect(FuenteSimulada.instancias.length).toBe(2));
      emitir("fin", { estado: "error", error: corte });
      const nueva = await screen.findByRole("alert");
      expect(await within(nueva).findByRole("button", { name: "Continuar" })).toBeTruthy();
      expect(within(nueva).queryByRole("button", { name: "Cambiar a esfuerzo high" })).toBeNull();
      expect(toasts.value.map((t) => t.texto)).toContain("Esfuerzo de razonamiento: high. Pulse «Continuar» para reanudar el caso en el paso que se cortó.");
      expect(servidor.runs).toEqual([]);
    });

    it("tras bajar el esfuerzo, con el tope de reintentos reiniciado por el servidor vuelve «Continuar» en lugar de «Reintentar de todos modos»", async () => {
      const tope = "La llamada a la IA falló 3 veces seguidas en la apertura (último motivo: La respuesta se cortó por el límite de salida (64.000 tokens)). Use «Reintentar de todos modos».";
      servidor.estado = { ok: false, estado: "error", error: tope, tope_intentos: true, job_activo: "j1", resumen: {}, proveedor_llm: "anthropic", sugerencia_esfuerzo: sugerencia };
      await montar();
      emitir("fin", { estado: "error", error: corte });
      const alerta = await screen.findByRole("alert");
      expect(await within(alerta).findByRole("button", { name: "Reintentar de todos modos" })).toBeTruthy();
      servidor.estado = { ok: false, estado: "error", error: corte, tope_intentos: false, job_activo: null, resumen: {}, proveedor_llm: "anthropic", sugerencia_esfuerzo: null };
      fireEvent.click(within(alerta).getByRole("button", { name: "Cambiar a esfuerzo high" }));
      await waitFor(() => expect(FuenteSimulada.instancias.length).toBe(2));
      emitir("fin", { estado: "error", error: corte });
      expect(await screen.findByRole("button", { name: "Continuar" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Reintentar de todos modos" })).toBeNull();
    });

    it("si no se pudo guardar el esfuerzo lo dice y deja el botón para intentarlo de nuevo", async () => {
      servidor.preferenciasStatus = 500;
      servidor.estado = { ok: false, estado: "error", error: corte, job_activo: "j1", resumen: {}, proveedor_llm: "anthropic", sugerencia_esfuerzo: sugerencia };
      await montar();
      emitir("fin", { estado: "error", error: corte });
      fireEvent.click(await screen.findByRole("button", { name: "Cambiar a esfuerzo high" }));
      await waitFor(() => expect(toasts.value.some((t) => t.tipo === "error")).toBe(true));
      expect(screen.getByRole("button", { name: "Cambiar a esfuerzo high" })).toBeTruthy();
    });

    it("sin sugerencia del servidor (otro fallo, Gemini o esfuerzo fijado por el caso) no hay botón", async () => {
      servidor.estado = { ok: false, estado: "error", error: corte, job_activo: "j1", resumen: {}, proveedor_llm: "gemini" };
      await montar();
      emitir("fin", { estado: "error", error: corte });
      const alerta = await screen.findByRole("alert");
      expect(within(alerta).getByRole("button", { name: "Continuar" })).toBeTruthy();
      expect(within(alerta).queryByRole("button", { name: /Cambiar a esfuerzo/ })).toBeNull();
    });
  });

  it("si el error ocurrió después de guardar la decisión, «Volver» lleva a la decisión", async () => {
    servidor.jobs.j1 = { caso: "c1", cmd: "decidir" };
    servidor.estado = { ok: false, estado: "error", error: "Falló el fallo.", job_activo: "j1", resumen: { decision: { accion: "decidir" } } };
    await montar();
    emitir("fin", { estado: "error", error: null });
    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("La ejecución se detuvo antes de terminar.")).toBeTruthy();
    await waitFor(() => expect(within(alerta).getByRole("link", { name: "Volver a la decisión" }).getAttribute("href")).toBe("#/segunda/c1/decision"));
  });

  it("tras un fallo no ofrece a dónde volver hasta saber en qué estado quedó el caso", async () => {
    servidor.jobs.j1 = { caso: "c1", cmd: "decidir" };
    await montar();
    let soltar: () => void = () => {};
    servidor.esperaEstado = new Promise<void>((r) => (soltar = r));
    servidor.estado = { ok: false, estado: "error", error: "Falló el fallo.", job_activo: null, resumen: { decision: { accion: "decidir" } } };
    emitir("fin", { estado: "error", error: "Error del proveedor." });

    expect(await screen.findByText("Comprobando el estado del caso…")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("link", { name: /^Volver a/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Continuar" })).toBeNull();

    soltar();
    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByRole("link", { name: "Volver a la decisión" }).getAttribute("href")).toBe("#/segunda/c1/decision");
    expect(within(alerta).queryByRole("link", { name: "Volver a documentos" })).toBeNull();
    expect(screen.queryByText("Comprobando el estado del caso…")).toBeNull();
  });

  it("tras un segundo fallo sigue ofreciendo volver a la decisión, no a documentos", async () => {
    servidor.jobs.j1 = { caso: "c1", cmd: "decidir" };
    await montar();
    servidor.estado = { ok: false, estado: "error", error: "Falló el fallo.", job_activo: null, resumen: { decision: { accion: "decidir" } } };
    emitir("fin", { estado: "error", error: "Error del proveedor." });
    const primera = await screen.findByRole("alert");
    await waitFor(() => expect(within(primera).getByRole("link", { name: "Volver a la decisión" })).toBeTruthy());

    fireEvent.click(within(primera).getByRole("button", { name: "Continuar" }));
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(2));
    emitir("fin", { estado: "error", error: "Error del proveedor otra vez." });
    const segunda = await screen.findByRole("alert");
    await waitFor(() => expect(within(segunda).getByRole("link", { name: "Volver a la decisión" }).getAttribute("href")).toBe("#/segunda/c1/decision"));
    expect(within(segunda).queryByRole("link", { name: "Volver a documentos" })).toBeNull();
  });

  it("si no se puede leer el estado tras el fallo, muestra el error sin adivinar a dónde volver", async () => {
    await montar();
    servidor.estadoStatus = 500;
    emitir("fin", { estado: "error", error: "No se pudo validar la respuesta del modelo." });
    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("No se pudo validar la respuesta del modelo.")).toBeTruthy();
    expect(within(alerta).getByRole("button", { name: "Continuar" })).toBeTruthy();
    expect(within(alerta).queryByRole("link", { name: /^Volver a/ })).toBeNull();
  });

  it("si una regeneración del fallo falla y el caso sigue terminado, lleva al fallo que se conservó y no ofrece «Continuar» ni volver a la decisión", async () => {
    const motivo = "No se pudo regenerar el fallo: la plantilla no se pudo leer. Se conservaron el fallo y los documentos que ya tenía el caso.";
    servidor.jobs.j1 = { caso: "c1", cmd: "regenerar_fallo" };
    servidor.estado = { ok: true, estado: "revision", error: null, job_activo: "j1", resumen: {} };
    await montar();
    emitir("evento", evento(1, "documentos", "sistema", "Se vuelve a generar el fallo."));
    servidor.estado = { ok: true, estado: "terminado", error: null, job_activo: null, resumen: { decision: { accion: "decidir" } } };
    emitir("fin", { estado: "error", error: motivo });
    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("La ejecución se detuvo")).toBeTruthy();
    expect(alerta.textContent).toContain(motivo);
    await waitFor(() => expect(within(alerta).getByRole("link", { name: "Ver el fallo" }).getAttribute("href")).toBe("#/segunda/c1/fallo"));
    expect(within(alerta).queryByRole("button", { name: "Continuar" })).toBeNull();
    expect(within(alerta).queryByRole("link", { name: "Volver a la decisión" })).toBeNull();
    expect(servidor.runs).toEqual([]);
  });

  it("si falla una corrección, «Volver» lleva al borrador, que no cambió, y no a la decisión ni a documentos", async () => {
    servidor.jobs.j1 = { caso: "c1", cmd: "decidir" };
    servidor.estado = {
      ok: false,
      estado: "error",
      error: "El proceso quedó a medias en las consideraciones. Use «Continuar» para reanudarlo.",
      job_activo: "j1",
      resumen: { decision: { accion: "rehacer_consideraciones", instruccion: "Reescribir la sección V." } },
    };
    await montar();
    emitir("fin", { estado: "error", error: "Error del proveedor." });
    const alerta = await screen.findByRole("alert");
    await waitFor(() => expect(within(alerta).getByRole("link", { name: "Volver al borrador" }).getAttribute("href")).toBe("#/segunda/c1/borrador"));
    expect(within(alerta).queryByRole("link", { name: "Volver a la decisión" })).toBeNull();
    expect(within(alerta).queryByRole("link", { name: "Volver a documentos" })).toBeNull();
    expect(alerta.textContent).toContain("Su corrección no se aplicó: el borrador sigue como estaba antes de pedirla.");
  });

  it("reconecta con el cursor y muestra el estado de la conexión", async () => {
    await montar();
    emitir("open");
    emitir("evento", evento(1, "ingesta"));
    emitir("evento", evento(2, "ingesta"));
    expect(screen.getByText(/^Conectado/)).toBeTruthy();

    vi.useFakeTimers();
    const primera = ultima();
    emitir("error");
    expect(primera.cerrada).toBe(true);
    expect(screen.getByText("Reconectando…")).toBeTruthy();

    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(FuenteSimulada.instancias).toHaveLength(2);
    expect(ultima().url).toBe("/api/jobs/j1/eventos?desde=2");
    emitir("open");
    emitir("evento", evento(3, "ingesta"));
    expect(screen.getByText(/^Conectado/)).toBeTruthy();
    expect(screen.getByText("paso 3")).toBeTruthy();
    expect(screen.getAllByText("paso 2")).toHaveLength(1);
  });

  it("declara la pérdida de conexión y permite reintentar", async () => {
    await montar();
    emitir("evento", evento(1, "ingesta"));
    vi.useFakeTimers();
    for (let i = 0; i < 9; i++) {
      emitir("error");
      act(() => {
        vi.advanceTimersByTime(5000);
      });
    }
    vi.useRealTimers();
    expect(screen.getByText("Sin conexión con el servidor")).toBeTruthy();
    const aviso = await screen.findByText("Se perdió la conexión con el servidor");
    expect(aviso).toBeTruthy();

    const antes = FuenteSimulada.instancias.length;
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    await waitFor(() => expect(FuenteSimulada.instancias.length).toBe(antes + 1));
    expect(ultima().url).toBe("/api/jobs/j1/eventos");
    expect(screen.queryByText("Se perdió la conexión con el servidor")).toBeNull();
  });

  it("cierra la conexión al desmontar", async () => {
    const { unmount } = render(<Proceso caso="c1" />);
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    const fuente = ultima();
    expect(fuente.cerrada).toBe(false);
    unmount();
    expect(fuente.cerrada).toBe(true);
  });

  it("pausa el autoscroll si el usuario sube y lo retoma con el botón", async () => {
    await montar();
    emitir("evento", evento(1, "ingesta"));
    const panel = document.querySelector<HTMLElement>(".tz-der")!;
    Object.defineProperty(panel, "scrollHeight", { configurable: true, get: () => 1000 });
    Object.defineProperty(panel, "clientHeight", { configurable: true, value: 400 });

    emitir("evento", evento(2, "ingesta"));
    expect(panel.scrollTop).toBe(1000);

    panel.scrollTop = 100;
    fireEvent.scroll(panel);
    const ir = await screen.findByRole("button", { name: "Ir al último paso" });
    emitir("evento", evento(3, "ingesta"));
    expect(panel.scrollTop).toBe(100);

    fireEvent.click(ir);
    expect(panel.scrollTop).toBe(1000);
    expect(screen.queryByRole("button", { name: "Ir al último paso" })).toBeNull();
    emitir("evento", evento(4, "ingesta"));
    expect(panel.scrollTop).toBe(1000);
  });
});

describe("sin ejecución activa", () => {
  beforeEach(() => {
    vi.stubGlobal("EventSource", FuenteSimulada);
  });

  it("ofrece el borrador si ya está listo", async () => {
    servidor.estado = { ok: true, estado: "esperando_decision", error: null, job_activo: null, resumen: {} };
    render(<Proceso caso="c1" />);
    const enlace = await screen.findByRole("link", { name: "Ver el borrador" });
    expect(enlace.getAttribute("href")).toBe("#/segunda/c1/borrador");
    expect(FuenteSimulada.instancias).toHaveLength(0);
  });

  it("ofrece el fallo si el caso terminó", async () => {
    servidor.estado = { ok: true, estado: "terminado", error: null, job_activo: null, resumen: {} };
    render(<Proceso caso="c1" />);
    expect((await screen.findByRole("link", { name: "Ver el fallo" })).getAttribute("href")).toBe("#/segunda/c1/fallo");
  });

  it("lleva a documentos si la redacción no se ha iniciado", async () => {
    servidor.estado = { ok: true, estado: "revision", error: null, job_activo: null, resumen: {} };
    render(<Proceso caso="c1" />);
    const enlace = await screen.findByRole("link", { name: "Ir a documentos" });
    expect(enlace.getAttribute("href")).toBe("#/segunda/c1/documentos");
  });

  it("ofrece continuar si el caso quedó a medias", async () => {
    servidor.estado = { ok: false, estado: "error", error: "Quedó a medias en apertura.", job_activo: null, resumen: {} };
    render(<Proceso caso="c1" />);
    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("Quedó a medias en apertura.")).toBeTruthy();
    fireEvent.click(within(alerta).getByRole("button", { name: "Continuar" }));
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    expect(ultima().url).toBe("/api/jobs/j2/eventos");
  });

  it("sin el tope, «Continuar» no envía forzar", async () => {
    servidor.estado = { ok: false, estado: "error", error: "Quedó a medias en apertura.", job_activo: null, resumen: {} };
    render(<Proceso caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Continuar" }));
    await waitFor(() => expect(servidor.runs).toHaveLength(1));
    expect(servidor.runs[0]).toEqual({ cmd: "continuar" });
    expect(screen.queryByRole("button", { name: "Reintentar de todos modos" })).toBeNull();
  });

  describe("clave de la API", () => {
    const enError = (extra: Record<string, unknown> = {}) => {
      servidor.estado = { ok: false, estado: "error", error: "La ejecución quedó a medias.", job_activo: null, resumen: {}, ...extra };
    };

    it("sin la clave del proveedor, «Continuar» pide la clave antes de lanzar", async () => {
      enError({ proveedor_llm: "anthropic" });
      servidor.claves = { api_key: false };
      render(<Proceso caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Continuar" }));

      const campo = await screen.findByLabelText("Clave de la API");
      expect(screen.getByText("No hay una clave lista para redactar")).toBeTruthy();
      expect(servidor.runs).toEqual([]);

      fireEvent.input(campo, { target: { value: "sk-ant-prueba" } });
      fireEvent.click(within(campo.closest("dialog") as HTMLElement).getByRole("button", { name: "Guardar y continuar" }));
      await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar" }]));
      expect(servidor.claveGuardada).toEqual({ tipo: "anthropic", clave: "sk-ant-prueba" });
      await waitFor(() => expect(ultima().url).toBe("/api/jobs/j2/eventos"));
    });

    it("con la clave del proveedor, «Continuar» lanza sin diálogo", async () => {
      enError({ proveedor_llm: "anthropic" });
      servidor.claves = { api_key: true };
      render(<Proceso caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Continuar" }));
      await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar" }]));
      expect(screen.queryByLabelText("Clave de la API")).toBeNull();
    });

    it("pide la clave del proveedor del caso, no la del servidor", async () => {
      enError({ proveedor_llm: "gemini" });
      servidor.claves = { api_key: true, gemini_key: false };
      render(<Proceso caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Continuar" }));

      const campo = await screen.findByLabelText("Clave de la API");
      expect(within(campo.closest("dialog") as HTMLElement).getByText(/la clave de la API de Gemini/)).toBeTruthy();
      fireEvent.input(campo, { target: { value: "AIza-prueba" } });
      fireEvent.click(within(campo.closest("dialog") as HTMLElement).getByRole("button", { name: "Guardar y continuar" }));
      await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar" }]));
      expect(servidor.claveGuardada).toEqual({ tipo: "gemini", clave: "AIza-prueba" });
    });

    it("con el proveedor del caso en fake no pide clave", async () => {
      enError({ proveedor_llm: "fake" });
      servidor.claves = { api_key: false };
      render(<Proceso caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Continuar" }));
      await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar" }]));
      expect(screen.queryByLabelText("Clave de la API")).toBeNull();
    });

    it("si el servidor no informa de las claves, no bloquea", async () => {
      enError({ proveedor_llm: "anthropic" });
      render(<Proceso caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Continuar" }));
      await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar" }]));
    });

    it("ofrece ir a Inteligencia artificial solo si el mensaje la nombra", async () => {
      enError({ error: "Falta la clave de la API de Anthropic (ANTHROPIC_API_KEY): agréguela en Inteligencia artificial y vuelva a intentarlo." });
      const { unmount } = render(<Proceso caso="c1" />);
      expect((await screen.findByRole("link", { name: "Ir a Inteligencia artificial" })).getAttribute("href")).toBe("#/configuracion/ia");
      unmount();

      enError({ error: "El modelo rechazó la solicitud." });
      render(<Proceso caso="c1" />);
      await screen.findByRole("button", { name: "Continuar" });
      expect(screen.queryByRole("link", { name: "Ir a Inteligencia artificial" })).toBeNull();
    });
  });

  describe("tope de intentos", () => {
    const conTope = (extra: Record<string, unknown> = {}) => {
      servidor.estado = {
        ok: false,
        estado: "error",
        error: "La llamada a la IA falló 3 veces seguidas en la apertura (último error: x). Revise la clave y el modelo en Inteligencia artificial.",
        tope_intentos: true,
        job_activo: null,
        resumen: {},
        ...extra,
      };
    };

    it("ofrece reintentar de todos modos con confirmación", async () => {
      conTope();
      render(<Proceso caso="c1" />);
      const alerta = await screen.findByRole("alert");
      expect(within(alerta).queryByRole("button", { name: "Continuar" })).toBeNull();
      expect(within(alerta).getByRole("link", { name: "Ir a Inteligencia artificial" })).toBeTruthy();

      fireEvent.click(within(alerta).getByRole("button", { name: "Reintentar de todos modos" }));
      const dialogo = (await screen.findByText("¿Reintentar de todos modos?")).closest("dialog") as HTMLElement;
      expect(within(dialogo).getByText(/puede volver a cobrarse/)).toBeTruthy();
      expect(servidor.runs).toEqual([]);

      fireEvent.click(within(dialogo).getByRole("button", { name: "Reintentar" }));
      await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar", forzar: true }]));
      await waitFor(() => expect(ultima().url).toBe("/api/jobs/j2/eventos"));
    });

    it("usa el tope guardado aunque la vista recuerde una ejecución anterior", async () => {
      conTope();
      casoActual.value = "c1";
      jobActual.value = "j1";
      render(<Proceso caso="c1" />);
      expect(await screen.findByRole("button", { name: "Reintentar de todos modos" })).toBeTruthy();
      expect(servidor.llamadas).not.toContain("/api/jobs/j1");
      expect(FuenteSimulada.instancias).toHaveLength(0);
      expect(servidor.runs).toEqual([]);
    });

    it("«Cancelar» cierra la confirmación sin lanzar nada", async () => {
      conTope();
      render(<Proceso caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Reintentar de todos modos" }));
      const dialogo = (await screen.findByText("¿Reintentar de todos modos?")).closest("dialog") as HTMLElement;
      fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));
      await waitFor(() => expect(screen.queryByText("¿Reintentar de todos modos?")).toBeNull());
      expect(servidor.runs).toEqual([]);
    });

    it("sin clave, cierra la confirmación, pide la clave y lanza forzado al guardarla", async () => {
      conTope({ proveedor_llm: "anthropic" });
      servidor.claves = { api_key: false };
      render(<Proceso caso="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Reintentar de todos modos" }));
      const confirmar = (await screen.findByText("¿Reintentar de todos modos?")).closest("dialog") as HTMLElement;
      fireEvent.click(within(confirmar).getByRole("button", { name: "Reintentar" }));

      const campo = await screen.findByLabelText("Clave de la API");
      expect(screen.queryByText("¿Reintentar de todos modos?")).toBeNull();
      expect(servidor.runs).toEqual([]);

      fireEvent.input(campo, { target: { value: "sk-ant-prueba" } });
      fireEvent.click(within(campo.closest("dialog") as HTMLElement).getByRole("button", { name: "Guardar y continuar" }));
      await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar", forzar: true }]));
      expect(screen.queryByText("¿Reintentar de todos modos?")).toBeNull();
    });
  });

  describe("corrección fallida descartable", () => {
    const conCorreccion = (extra: Record<string, unknown> = {}) => {
      servidor.estado = {
        ok: false,
        estado: "error",
        error: "El proceso quedó a medias en consideraciones.",
        tope_intentos: false,
        correccion_descartable: "cp-1",
        job_activo: null,
        resumen: {},
        ...extra,
      };
    };
    const abrirConfirmacion = async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Descartar la corrección y volver al borrador anterior" }));
      return (await screen.findByText("¿Descartar la corrección fallida?")).closest("dialog") as HTMLElement;
    };

    it("pide confirmación, envía el punto y deja decidir sobre el borrador anterior sin lanzar la IA", async () => {
      conCorreccion();
      render(<Proceso caso="c1" />);
      const dialogo = await abrirConfirmacion();
      expect(within(dialogo).getByText(/no se hará otra llamada a la IA/)).toBeTruthy();
      expect(servidor.descartes).toEqual([]);

      fireEvent.click(within(dialogo).getByRole("button", { name: "Descartar la corrección" }));
      await waitFor(() => expect(servidor.descartes).toEqual([{ punto: "cp-1" }]));
      expect((await screen.findByRole("link", { name: "Ver el borrador" })).getAttribute("href")).toBe("#/segunda/c1/borrador");
      expect(servidor.runs).toEqual([]);
      expect(FuenteSimulada.instancias).toHaveLength(0);
    });

    it("«Cancelar» no envía nada", async () => {
      conCorreccion();
      render(<Proceso caso="c1" />);
      const dialogo = await abrirConfirmacion();
      fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));
      await waitFor(() => expect(screen.queryByText("¿Descartar la corrección fallida?")).toBeNull());
      expect(servidor.descartes).toEqual([]);
      expect(screen.getByRole("button", { name: "Continuar" })).toBeTruthy();
    });

    it("conserva el reintento y no ofrece descartar cuando el servidor no lo marca", async () => {
      conCorreccion({ correccion_descartable: undefined });
      render(<Proceso caso="c1" />);
      expect(await screen.findByRole("button", { name: "Continuar" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Descartar la corrección y volver al borrador anterior" })).toBeNull();
    });

    it("tras descartar no vuelve a mostrar la ejecución fallida que la vista recordaba", async () => {
      servidor.estado = { ok: true, estado: "esperando_decision", error: null, job_activo: null, correccion_descartada: true, resumen: {} };
      servidor.jobs.j1 = { caso: "c1", cmd: "decidir" };
      casoActual.value = "c1";
      jobActual.value = "j1";
      render(<Proceso caso="c1" />);
      expect(await screen.findByRole("link", { name: "Ver el borrador" })).toBeTruthy();
      expect(FuenteSimulada.instancias).toHaveLength(0);
    });

    it("si el servidor rechaza el descarte, avisa y recarga el estado sin tocar nada más", async () => {
      conCorreccion();
      servidor.descarteStatus = 409;
      render(<Proceso caso="c1" />);
      const dialogo = await abrirConfirmacion();
      fireEvent.click(within(dialogo).getByRole("button", { name: "Descartar la corrección" }));
      await waitFor(() => expect(toasts.value.map((t) => t.texto)).toEqual([expect.stringContaining("El estado del caso cambió")]));
      expect(servidor.runs).toEqual([]);
      expect(await screen.findByRole("button", { name: "Continuar" })).toBeTruthy();
    });
  });

  it("ignora un job recordado que pertenece a otro caso", async () => {
    servidor.estado = { ok: true, estado: "revision", error: null, job_activo: null, resumen: {} };
    servidor.jobs.jx = { caso: "otro", cmd: "iniciar" };
    jobActual.value = "jx";
    render(<Proceso caso="c1" />);
    await screen.findByRole("link", { name: "Ir a documentos" });
    expect(FuenteSimulada.instancias).toHaveLength(0);
  });

  it("usa el job recordado cuando pertenece al caso", async () => {
    servidor.estado = { ok: true, estado: "revision", error: null, job_activo: null, resumen: {} };
    servidor.jobs.jy = { caso: "c1", cmd: "iniciar" };
    jobActual.value = "jy";
    render(<Proceso caso="c1" />);
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    expect(ultima().url).toBe("/api/jobs/jy/eventos");
  });
});

describe("errores de la API", () => {
  it("muestra el error al consultar el estado y permite reintentar", async () => {
    servidor.estadoStatus = 500;
    servidor.estado = { detail: "Fallo interno del servidor." };
    render(<Proceso caso="c1" />);
    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("No se pudo consultar el caso")).toBeTruthy();
    expect(within(alerta).getByText("Fallo interno del servidor.")).toBeTruthy();

    servidor.estadoStatus = 200;
    servidor.estado = { ok: true, estado: "revision", error: null, job_activo: "j1", resumen: {} };
    fireEvent.click(within(alerta).getByRole("button", { name: "Reintentar" }));
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
  });

  it("si el caso no existe lo dice y no ofrece reintentar", async () => {
    servidor.estadoStatus = 404;
    servidor.estado = { detail: "Caso no encontrado." };
    render(<Proceso caso="c1" />);
    expect(await screen.findByText("No se encontró el caso")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Volver a los casos" }).getAttribute("href")).toBe("#/segunda");
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(FuenteSimulada.instancias).toHaveLength(0);
  });

  it("pide solo el resumen de este caso y lo muestra en la cabecera", async () => {
    await montar();
    expect(await screen.findByRole("heading", { level: 1, name: "Quintero c. EPS" })).toBeTruthy();
    expect(screen.getByText("Radicado 05001408800920260041200")).toBeTruthy();
    expect(servidor.llamadas).toContain("/api/casos/c1/resumen");
    expect(servidor.llamadas).not.toContain("/api/casos");
  });

  it("si «Continuar» responde 409 avisa y se conecta al job en curso", async () => {
    await montar();
    emitir("fin", { estado: "error", error: "Falló." });
    const alerta = await screen.findByRole("alert");

    servidor.estado = { ok: true, estado: "revision", error: null, job_activo: "j9", resumen: {} };
    servidor.jobs.j9 = { caso: "c1", cmd: "continuar" };
    const base = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (ruta: string, init?: RequestInit) =>
        init?.method === "POST" ? json({ detail: "Ya hay una ejecución en curso para este caso." }, 409) : base(ruta, init),
      ),
    );
    fireEvent.click(within(alerta).getByRole("button", { name: "Continuar" }));
    await waitFor(() => expect(ultima().url).toBe("/api/jobs/j9/eventos"));
    expect(toasts.value.some((t) => t.texto.includes("Ya hay una ejecución en curso"))).toBe(true);
  });
});

describe("seguimiento incrustado", () => {
  const alfa = () => undefined;
  const fin = { estado: "terminado", error: null };

  it("al terminar no pide el estado del caso ni muestra los bloques de final", async () => {
    render(<Seguimiento incrustado jobId="j1" />);
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    emitir("evento", evento(1, "ingesta"));
    emitir("fin", fin);

    expect(screen.getByText("Ejecución terminada")).toBeTruthy();
    await new Promise((r) => setTimeout(r, 30));
    expect(servidor.llamadas.filter((l) => l.includes("/api/casos/"))).toEqual([]);
    expect(screen.queryByText("Comprobando el estado del caso…")).toBeNull();
    expect(screen.queryByText("La ejecución terminó.")).toBeNull();
    expect(document.querySelector(".tz-fin")).toBeNull();
  });

  it("si termina con error no ofrece continuar ni volver", async () => {
    render(<Seguimiento incrustado jobId="j1" />);
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    emitir("evento", evento(1, "ingesta", "error", "Falló la lectura"));
    emitir("fin", { estado: "error", error: "Falló la lectura" });

    expect(screen.getByText("Ejecución detenida por un error")).toBeTruthy();
    expect(screen.queryByText("La ejecución se detuvo")).toBeNull();
    expect(screen.queryByRole("button", { name: "Continuar" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Volver a documentos" })).toBeNull();
  });

  it("sin la marca de incrustado, el mismo componente sí consulta el estado al terminar", async () => {
    render(<Seguimiento caso="c1" jobId="j1" alNuevoJob={alfa} alReintentar={alfa} alEstado={alfa} />);
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    emitir("evento", evento(1, "ingesta"));
    emitir("fin", fin);

    await waitFor(() => expect(servidor.llamadas).toContain("/api/casos/c1/estado"));
  });

  it("conserva la lista de las seis etapas con la primera en curso", async () => {
    render(<Seguimiento incrustado jobId="j1" />);
    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    emitir("evento", evento(1, "ingesta"));

    const etapas = within(screen.getByRole("list", { name: "Etapas del proceso" })).getAllByRole("button");
    expect(etapas).toHaveLength(6);
    expect(etapas[0]!.textContent).toContain("(en curso)");
    expect(etapas.slice(1).every((b) => b.textContent?.includes("(pendiente)"))).toBe(true);
  });
});

describe("ejecución interrumpida o conexión incierta", () => {
  const MEDIAS = "El proceso quedó a medias en la apertura. Use «Continuar» para reanudarlo.";

  beforeEach(() => {
    vi.stubGlobal("EventSource", FuenteSimulada);
  });

  const reiniciado = (extra: Record<string, unknown> = {}) => {
    servidor.jobs = {};
    servidor.estado = { ok: false, estado: "error", error: MEDIAS, job_activo: null, resumen: { apertura: null }, ...extra };
  };

  it("si el servidor se reinicia durante el seguimiento lo detecta al instante y ofrece Continuar sin lanzarlo", async () => {
    jobActual.value = "j1";
    casoActual.value = "c1";
    await montar();
    emitir("open");
    emitir("evento", evento(1, "apertura"));
    reiniciado();
    emitir("error");

    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("La ejecución se interrumpió")).toBeTruthy();
    expect(alerta.textContent).toContain("El servidor ya no tiene esta ejecución: se reinició o la perdió.");
    expect(alerta.textContent).toContain(MEDIAS);
    expect(screen.queryByText(/puede seguir en el servidor/)).toBeNull();
    expect(screen.queryByText("Se perdió la conexión con el servidor")).toBeNull();
    expect(FuenteSimulada.instancias.every((fuente) => fuente.cerrada)).toBe(true);
    expect(jobActual.value).toBeNull();
    expect(servidor.runs).toEqual([]);

    fireEvent.click(within(alerta).getByRole("button", { name: "Continuar" }));
    await waitFor(() => expect(servidor.runs).toEqual([{ cmd: "continuar" }]));
    await waitFor(() => expect(ultima().url).toBe("/api/jobs/j2/eventos"));
  });

  it("si la pestaña no había lanzado la ejecución y el servidor se reinicia mientras la sigue, también dice que se interrumpió", async () => {
    jobActual.value = null;
    casoActual.value = null;
    await montar();
    emitir("open");
    emitir("evento", evento(1, "apertura"));
    reiniciado();
    emitir("error");

    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("La ejecución se interrumpió")).toBeTruthy();
    expect(alerta.textContent).toContain("El servidor ya no tiene esta ejecución: se reinició o la perdió.");
    expect(within(alerta).getByRole("button", { name: "Continuar" })).toBeTruthy();
    expect(servidor.runs).toEqual([]);
  });

  it("al abrir Proceso con el id de una ejecución que el servidor ya no tiene, ofrece Continuar y no vuelve a conectar", async () => {
    jobActual.value = "j1";
    casoActual.value = "c1";
    reiniciado();
    render(<Proceso caso="c1" />);

    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("La ejecución se interrumpió")).toBeTruthy();
    expect(within(alerta).getByRole("button", { name: "Continuar" })).toBeTruthy();
    expect(FuenteSimulada.instancias).toHaveLength(0);
    expect(jobActual.value).toBeNull();
    expect(servidor.runs).toEqual([]);
  });

  it("si la ejecución perdida ya había terminado, ofrece el borrador sin hablar de un error", async () => {
    jobActual.value = "j1";
    casoActual.value = "c1";
    reiniciado({ ok: true, estado: "esperando_decision", error: null });
    render(<Proceso caso="c1" />);

    expect(await screen.findByRole("link", { name: "Ver el borrador" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(FuenteSimulada.instancias).toHaveLength(0);
  });

  it("un fallo pasajero al consultar la ejecución recordada no la da por perdida: la sigue", async () => {
    jobActual.value = "j1";
    casoActual.value = "c1";
    servidor.estado = { ok: false, estado: "error", error: MEDIAS, job_activo: null, resumen: {} };
    servidor.jobStatus = 503;
    render(<Proceso caso="c1" />);

    await waitFor(() => expect(FuenteSimulada.instancias).toHaveLength(1));
    expect(ultima().url).toBe("/api/jobs/j1/eventos");
    expect(screen.queryByText("La ejecución se interrumpió")).toBeNull();
    expect(jobActual.value).toBe("j1");
  });

  async function perderLaConexion(luegoDelMontaje: () => void = () => undefined) {
    await montar();
    emitir("evento", evento(1, "apertura"));
    luegoDelMontaje();
    vi.useFakeTimers();
    for (let i = 0; i < 9; i++) {
      emitir("error");
      act(() => {
        vi.advanceTimersByTime(5000);
      });
    }
    vi.useRealTimers();
  }

  it("con la conexión cortada pero el servidor diciendo que el caso quedó en error, ofrece Continuar y no dice que puede seguir", async () => {
    await perderLaConexion(() => {
      servidor.estado = { ok: false, estado: "error", error: MEDIAS, job_activo: null, resumen: {} };
    });

    const alerta = await screen.findByRole("alert");
    expect(within(alerta).getByText("La ejecución se detuvo")).toBeTruthy();
    expect(within(alerta).getByRole("button", { name: "Continuar" })).toBeTruthy();
    expect(screen.queryByText(/puede seguir en el servidor/)).toBeNull();
    expect(servidor.runs).toEqual([]);
  });

  it("con la conexión cortada y el servidor confirmando que sigue en curso, lo dice y ofrece reintentar", async () => {
    await perderLaConexion();

    expect(await screen.findByText("Se cortó el seguimiento en vivo")).toBeTruthy();
    expect(screen.getByText(/El servidor confirma que la ejecución sigue en curso/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeTruthy();
    expect(screen.queryByText(/puede seguir en el servidor\./)).toBeNull();
  });

  it("si tampoco responde el estado del caso, solo entonces dice que la ejecución puede seguir en el servidor", async () => {
    await perderLaConexion(() => {
      servidor.estadoStatus = 500;
    });

    expect(await screen.findByText("Se perdió la conexión con el servidor")).toBeTruthy();
    await waitFor(() => expect(servidor.llamadas.filter((l) => l === "/api/casos/c1/estado").length).toBeGreaterThan(1));
    expect(screen.getByText("La ejecución puede seguir en el servidor.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeTruthy();
  });

  it("una corrección fallida antes del reinicio explica que el borrador no cambió y ofrece volver a él", async () => {
    jobActual.value = "j1";
    casoActual.value = "c1";
    reiniciado({
      error: "El proceso quedó a medias en las consideraciones. Use «Continuar» para reanudarlo.",
      resumen: { decision: { accion: "rehacer_consideraciones", instruccion: "Reescribir la sección V." } },
    });
    render(<Proceso caso="c1" />);

    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain("El servidor ya no tiene esta ejecución");
    expect(alerta.textContent).toContain("Su corrección no se aplicó: el borrador sigue como estaba antes de pedirla.");
    expect(within(alerta).getByRole("link", { name: "Volver al borrador" }).getAttribute("href")).toBe("#/segunda/c1/borrador");
  });
});
