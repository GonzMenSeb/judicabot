import { act, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApoderadosRespuesta, Vista } from "../../api/contrato";
import { estadoServidor, jobActual, toasts } from "../../estado";
import Borrador from "./index";
import { CASO_MOCK_BORRADOR, ESTADO_BORRADOR, VISTA_BORRADOR } from "./mock";
import type { EstadoCaso } from "./tipos";
import { firmaEstado, MS_SONDEO_REDACCION } from "./useEstadoVivo";

const CASO = CASO_MOCK_BORRADOR;
const HUELLA_1 = "1".repeat(64);
const HUELLA_2 = "2".repeat(64);
const SIN_VISTA = "El borrador existe, pero no tiene vista previa: se generó antes de que existiera o la vista no se pudo guardar.";

const SIN_IDENTIFICACION: ApoderadosRespuesta = {
  identificacion: "no_disponible",
  apoderados: [],
  sin_apoderado: [],
  alertas: [],
  consulta: { activa: false, extension: "no_conectada", modo: "extension", pausa_hasta: null },
  bloquea_decision: false,
  editable: true,
};

class Falla {
  constructor(
    readonly estado: number,
    readonly detail: string,
  ) {}
}

const vistaCon = (sha256: string): Vista => ({ ...structuredClone(VISTA_BORRADOR), sha256 });
const conEstado = (estado: EstadoCaso["estado"], extra: Partial<EstadoCaso> = {}): EstadoCaso => ({ ...structuredClone(ESTADO_BORRADOR), estado, ...extra });
const esperando = (huella: string): EstadoCaso => conEstado("esperando_decision", { payload: { previo_sha256: huella, punto_decision: `p-${huella[0]}` } });

interface Servidor {
  estado: EstadoCaso;
  vista: Vista | Falla;
  regenerar: () => Vista | Falla;
  llamadas: { metodo: string; ruta: string }[];
  /** Mientras no se resuelva, la lectura del borrador no responde. */
  esperaVista: Promise<void> | null;
}

function responder(cuerpo: unknown): Response {
  if (cuerpo instanceof Falla) {
    return new Response(JSON.stringify({ detail: cuerpo.detail }), { status: cuerpo.estado, headers: { "Content-Type": "application/json" } });
  }
  return new Response(JSON.stringify(cuerpo), { status: 200, headers: { "Content-Type": "application/json" } });
}

function servidor(inicial: Partial<Servidor> = {}): Servidor {
  const s: Servidor = { estado: esperando(HUELLA_1), vista: vistaCon(HUELLA_1), regenerar: () => new Falla(500, "No se pudo."), llamadas: [], esperaVista: null, ...inicial };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const metodo = init?.method ?? "GET";
      s.llamadas.push({ metodo, ruta: url });
      if (metodo === "POST" && url.endsWith("/vista/borrador/regenerar")) {
        const nueva = s.regenerar();
        if (!(nueva instanceof Falla)) s.vista = nueva;
        return responder(nueva);
      }
      if (url.endsWith("/vista/borrador")) {
        await s.esperaVista;
        return responder(s.vista);
      }
      if (url.endsWith("/estado")) return responder(s.estado);
      if (url.endsWith("/apoderados")) return responder(SIN_IDENTIFICACION);
      return responder(new Falla(404, "No hay."));
    }),
  );
  return s;
}

const cuantas = (s: Servidor, termina: string) => s.llamadas.filter((l) => l.metodo === "GET" && l.ruta.endsWith(termina)).length;
const hrefDeDecision = () => screen.getByText("Pasar a la decisión").closest("a")?.getAttribute("href") ?? null;
const textosDeToasts = () => toasts.value.map((t) => t.texto);

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  location.hash = "";
  estadoServidor.value = null;
  jobActual.value = null;
  toasts.value = [];
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const avanzar = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const documentoYEstado = async () => {
  await screen.findByRole("heading", { level: 3, name: "II. ANTECEDENTES DEL CASO" });
  await screen.findByText(/puntos? por revisar/);
  await avanzar(100);
};
const aviso = () => screen.findAllByText(/Hay una redacción en curso para este caso/);

describe("el Borrador sigue una redacción en curso hasta que termina", () => {
  it("al terminar, quita el aviso, habilita «Pasar a la decisión» y muestra el borrador nuevo", async () => {
    const s = servidor({ estado: conEstado("corriendo", { job_activo: "j-1" }), vista: vistaCon(HUELLA_1) });
    render(<Borrador caso={CASO} />);
    await screen.findByText("Hay una redacción en curso para este caso. El borrador puede cambiar cuando termine.");
    expect(screen.getByText("Podrá decidir cuando termine.")).toBeTruthy();
    expect(hrefDeDecision()).toBeNull();

    s.estado = esperando(HUELLA_2);
    s.vista = vistaCon(HUELLA_2);
    await avanzar(MS_SONDEO_REDACCION + 100);

    await waitFor(() => expect(screen.queryByText(/Hay una redacción en curso para este caso/)).toBeNull());
    expect(screen.queryByText("Podrá decidir cuando termine.")).toBeNull();
    expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_2}`);
    expect(cuantas(s, "/vista/borrador")).toBe(2);
    expect(textosDeToasts()).toEqual(["La redacción terminó: el borrador se actualizó."]);
  });

  it("sigue preguntando mientras el servidor diga que la redacción corre y no vuelve a leer el borrador", async () => {
    const s = servidor({ estado: conEstado("corriendo", { job_activo: "j-1" }) });
    render(<Borrador caso={CASO} />);
    await aviso();
    await avanzar(MS_SONDEO_REDACCION * 3 + 300);
    expect(cuantas(s, "/estado")).toBeGreaterThanOrEqual(4);
    expect(cuantas(s, "/vista/borrador")).toBe(1);
    expect(textosDeToasts()).toEqual([]);
  });

  it("si la redacción termina con un error, lo dice en vez de dar el borrador por listo", async () => {
    const s = servidor({ estado: conEstado("corriendo", { job_activo: "j-1" }) });
    render(<Borrador caso={CASO} />);
    await aviso();
    s.estado = conEstado("error", { error: "El proceso quedó a medias en las consideraciones.", resumen: { ...ESTADO_BORRADOR.resumen, decision: { accion: "rehacer_consideraciones", instruccion: "Aclare." } } });
    await avanzar(MS_SONDEO_REDACCION + 100);
    await screen.findByText("Su última corrección no se pudo aplicar");
    expect(screen.queryByText(/Hay una redacción en curso/)).toBeNull();
    expect(textosDeToasts()).toEqual([]);
  });

  it("una lectura del borrador más lenta que el sondeo no se cancela cada 3 s: termina y deja la pantalla al día", async () => {
    let soltar: () => void = () => {};
    const s = servidor({ estado: conEstado("corriendo", { job_activo: "j-1" }) });
    render(<Borrador caso={CASO} />);
    await aviso();
    s.estado = esperando(HUELLA_2);
    s.vista = vistaCon(HUELLA_2);
    s.esperaVista = new Promise<void>((ok) => (soltar = ok));

    await avanzar(MS_SONDEO_REDACCION * 4 + 300);
    expect(cuantas(s, "/vista/borrador")).toBe(2);
    expect(cuantas(s, "/estado")).toBe(3);
    expect(hrefDeDecision()).toBeNull();

    soltar();
    await waitFor(() => expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_2}`));
    expect(screen.queryByText(/Hay una redacción en curso para este caso/)).toBeNull();
    expect(textosDeToasts()).toEqual(["La redacción terminó: el borrador se actualizó."]);
  });

  it("si el borrador nuevo no se pudo leer, no dice que se actualizó, avisa que puede estar desactualizado y lo reintenta solo", async () => {
    const s = servidor({ estado: conEstado("corriendo", { job_activo: "j-1" }) });
    render(<Borrador caso={CASO} />);
    await aviso();
    s.estado = esperando(HUELLA_2);
    s.vista = new Falla(500, "Falla");

    await avanzar(MS_SONDEO_REDACCION + 100);
    await screen.findByText(/No se pudo actualizar el borrador: lo que ve puede estar desactualizado/);
    expect(textosDeToasts()).toEqual([]);
    expect(hrefDeDecision()).toBeNull();
    expect((await aviso()).length).toBeGreaterThan(0);

    s.vista = vistaCon(HUELLA_2);
    await avanzar(MS_SONDEO_REDACCION + 100);
    await waitFor(() => expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_2}`));
    expect(screen.queryByText(/lo que ve puede estar desactualizado/)).toBeNull();
    expect(screen.queryByText(/Hay una redacción en curso para este caso/)).toBeNull();
    expect(textosDeToasts()).toEqual(["La redacción terminó: el borrador se actualizó."]);
  });

  it("si la redacción terminó sin dejar borrador, adopta el estado y lo dice en vez de quedarse en «en curso»", async () => {
    const s = servidor({ estado: conEstado("corriendo", { job_activo: "j-1" }), vista: new Falla(404, "El borrador aún no existe.") });
    render(<Borrador caso={CASO} />);
    await screen.findByText("El borrador aún no está listo");
    s.estado = conEstado("error", { error: "El proceso quedó a medias en la apertura.", resumen: { ...ESTADO_BORRADOR.resumen, decision: null } });
    await avanzar(MS_SONDEO_REDACCION + 100);
    await screen.findByText("La redacción quedó a medias");
    expect(screen.queryByText(/Esta pantalla se actualiza sola/)).toBeNull();
    expect(screen.queryByText(/No se pudo actualizar el borrador/)).toBeNull();
  });

  it("sin borrador todavía, la pantalla «aún no está listo» se actualiza sola cuando aparece", async () => {
    const s = servidor({ estado: conEstado("corriendo", { job_activo: "j-1" }), vista: new Falla(404, "El borrador aún no existe.") });
    render(<Borrador caso={CASO} />);
    await screen.findByText("El borrador aún no está listo");
    expect(screen.getByText(/Esta pantalla se actualiza sola cuando termine\./)).toBeTruthy();

    s.estado = esperando(HUELLA_1);
    s.vista = vistaCon(HUELLA_1);
    await avanzar(MS_SONDEO_REDACCION + 100);

    await screen.findByRole("heading", { level: 3, name: "II. ANTECEDENTES DEL CASO" });
    expect(screen.queryByText("El borrador aún no está listo")).toBeNull();
    expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_1}`);
  });
});

describe("el Borrador en reposo al volver a la pestaña", () => {
  it("no pregunta por su cuenta mientras nada corre", async () => {
    const s = servidor();
    render(<Borrador caso={CASO} />);
    await documentoYEstado();
    await avanzar(60_000);
    expect(cuantas(s, "/estado")).toBe(1);
  });

  it("si el caso cambió en otra pestaña (otro borrador), vuelve a leerlo y lo dice", async () => {
    const s = servidor();
    render(<Borrador caso={CASO} />);
    await documentoYEstado();
    expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_1}`);

    s.estado = esperando(HUELLA_2);
    s.vista = vistaCon(HUELLA_2);
    act(() => void window.dispatchEvent(new Event("focus")));

    await waitFor(() => expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_2}`));
    expect(textosDeToasts()).toEqual(["El caso cambió mientras tenía esta pantalla abierta: se actualizó el borrador."]);
  });

  it("si nada cambió, no vuelve a leer el borrador ni avisa", async () => {
    const s = servidor();
    render(<Borrador caso={CASO} />);
    await documentoYEstado();
    act(() => void window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(cuantas(s, "/estado")).toBe(2));
    expect(cuantas(s, "/vista/borrador")).toBe(1);
    expect(textosDeToasts()).toEqual([]);
  });

  it("si otra pestaña inició una redacción, muestra el aviso y empieza a seguirla", async () => {
    const s = servidor();
    render(<Borrador caso={CASO} />);
    await documentoYEstado();
    s.estado = conEstado("corriendo", { job_activo: "j-9" });
    act(() => void window.dispatchEvent(new Event("focus")));
    await aviso();
    expect(textosDeToasts()).toEqual([]);

    s.estado = esperando(HUELLA_2);
    s.vista = vistaCon(HUELLA_2);
    await avanzar(MS_SONDEO_REDACCION + 100);
    await waitFor(() => expect(screen.queryByText(/Hay una redacción en curso para este caso/)).toBeNull());
    expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_2}`);
  });
});

describe("el Borrador sin vista previa cuando el caso espera la decisión", () => {
  it("dice lo que dijo el servidor, no «aún no está listo», y ofrece generarla de nuevo", async () => {
    servidor({ vista: new Falla(404, SIN_VISTA) });
    render(<Borrador caso={CASO} />);
    await screen.findByText("La vista previa del borrador no está disponible");
    expect(screen.getByText(new RegExp(SIN_VISTA.slice(0, 40)))).toBeTruthy();
    expect(screen.queryByText("El borrador aún no está listo")).toBeNull();
    expect(screen.getByRole("link", { name: "Ver el proceso" }).getAttribute("href")).toBe(`#/segunda/${CASO}/proceso`);
    expect(screen.queryByRole("link", { name: "Volver a documentos" })).toBeNull();
    expect(screen.getByRole("button", { name: "Generar de nuevo la vista previa" })).toBeTruthy();
  });

  it("al generarla de nuevo muestra el borrador con su barra para pedir correcciones y pasar a la decisión", async () => {
    const s = servidor({ vista: new Falla(404, SIN_VISTA), regenerar: () => vistaCon(HUELLA_1) });
    render(<Borrador caso={CASO} />);
    fireEvent.click(await screen.findByRole("button", { name: "Generar de nuevo la vista previa" }));

    await screen.findByRole("heading", { level: 3, name: "II. ANTECEDENTES DEL CASO" });
    expect(s.llamadas.filter((l) => l.metodo === "POST").map((l) => l.ruta)).toEqual([`/api/casos/${CASO}/vista/borrador/regenerar`]);
    expect(screen.queryByText("La vista previa del borrador no está disponible")).toBeNull();
    expect(screen.getByRole("button", { name: "Pedir correcciones" })).toBeTruthy();
    expect(hrefDeDecision()).toBe(`#/segunda/${CASO}/decision?previo=${HUELLA_1}`);
    expect(textosDeToasts()).toEqual(["Se generó de nuevo la vista previa del borrador."]);
  });

  it("si no se pudo generar, lo dice y deja volver a intentarlo", async () => {
    const mensaje = "No se pudo generar la vista previa del borrador. Intente de nuevo; si persiste, avise a quien administra la herramienta.";
    servidor({ vista: new Falla(404, SIN_VISTA), regenerar: () => new Falla(500, mensaje) });
    render(<Borrador caso={CASO} />);
    fireEvent.click(await screen.findByRole("button", { name: "Generar de nuevo la vista previa" }));
    await screen.findByText(mensaje);
    expect(screen.getByText("La vista previa del borrador no está disponible")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Generar de nuevo la vista previa" }) as HTMLButtonElement).disabled).toBe(false);
    expect(textosDeToasts()).toEqual([]);
  });

  it("si el caso cambió mientras tanto, muestra el motivo del servidor y vuelve a leer el estado", async () => {
    const motivo = "La vista previa del borrador solo se puede volver a generar mientras el caso espera su decisión.";
    const s = servidor({ vista: new Falla(404, SIN_VISTA), regenerar: () => new Falla(409, motivo) });
    render(<Borrador caso={CASO} />);
    fireEvent.click(await screen.findByRole("button", { name: "Generar de nuevo la vista previa" }));
    await screen.findByText(motivo);
    await waitFor(() => expect(cuantas(s, "/estado")).toBeGreaterThanOrEqual(2));
  });

  it("con una vista dañada también se puede generar de nuevo", async () => {
    servidor({ vista: new Falla(404, "El borrador no tiene una vista previa legible: el archivo de la vista está dañado.") });
    render(<Borrador caso={CASO} />);
    await screen.findByText(/el archivo de la vista está dañado/);
    expect(screen.getByRole("button", { name: "Generar de nuevo la vista previa" })).toBeTruthy();
  });
});

describe("firmaEstado", () => {
  it("cambia con el estado, la ejecución, el borrador y el punto de la decisión, y no con lo demás", () => {
    const base = esperando(HUELLA_1);
    expect(firmaEstado(base)).toBe(firmaEstado({ ...structuredClone(base), error: "otro texto", proveedor_llm: "gemini" }));
    expect(firmaEstado(base)).not.toBe(firmaEstado(esperando(HUELLA_2)));
    expect(firmaEstado(base)).not.toBe(firmaEstado({ ...base, job_activo: "j" }));
    expect(firmaEstado(base)).not.toBe(firmaEstado({ ...base, payload: { ...base.payload, punto_decision: "otro" } }));
    expect(firmaEstado(base)).not.toBe(firmaEstado(conEstado("error")));
    expect(firmaEstado(null)).toBe("");
  });
});
