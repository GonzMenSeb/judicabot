import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DecisionVistaRespuesta, EstadoServidor } from "../../api/contrato";
import { estadoServidor } from "../../estado";
import { consulta } from "../../rutas";
import { APODERADOS_BORRADOR } from "../borrador/mock";
import Decision from "./index";
import { formularioInicial } from "./formulario";
import type { PayloadDecision } from "./tipos";

const CASO = "caso-1";

const payload: PayloadDecision = {
  previo_sha256: "a".repeat(64),
  punto_decision: "punto-1",
  reparos: [{ id: "R1", sintesis: "El a quo no valoró la orden médica." }],
  decision_a_quo: "Declaró improcedente la acción de tutela",
  impugnante: "Marta Quintero",
  impugnante_rol: "accionante",
  derechos_invocados: ["salud"],
  pruebas_nuevas_2a: [],
  fecha_hoy: "2026-11-03",
  errores: [],
};

interface Llamada {
  url: string;
  metodo: string;
  cuerpo: any;
  signal: AbortSignal | null;
}

interface Opciones {
  estado?: unknown;
  juez?: string;
  vista?: (cuerpo: any) => DecisionVistaRespuesta | Response | Promise<Response>;
  run?: () => Response;
  resumen?: () => Response | Promise<Response>;
  proveedor?: string;
  apoderados?: () => unknown;
}

const json = (datos: unknown, estado = 200) =>
  new Response(JSON.stringify(datos), { status: estado, headers: { "Content-Type": "application/json" } });

const SUSTITUTIVA_ENCABEZADO: Record<string, string> = { NEGAR: "NIEGA", IMPROCEDENTE: "DECLARA IMPROCEDENTE", AMPARAR: "" };

function encabezadoFalso(c: any): string {
  if (!c.resultado) return "";
  const base = { CONFIRMAR: "CONFIRMA", REVOCAR: "REVOCA", MODIFICAR: "MODIFICA" }[c.resultado as string] ?? "";
  const extra = c.resultado === "CONFIRMAR" ? "" : (SUSTITUTIVA_ENCABEZADO[c.sustitutiva] ?? "");
  const causal = c.sustitutiva === "IMPROCEDENTE" && c.causal === "COSA_JUZGADA" ? " POR COSA JUZGADA" : "";
  return extra ? `${base} Y ${extra}${causal}` : base;
}

const numeralesDe = (cuerpo: any): DecisionVistaRespuesta => ({
  numerales: [
    { clave: "resultado", texto: `${cuerpo.resultado ?? "⟦FALTA: resultado⟧"} la sentencia de primera instancia.`, negritas: [cuerpo.resultado ?? ""] },
    { clave: "notificar", texto: "NOTIFICAR esta providencia a las partes.", negritas: ["NOTIFICAR"] },
    { clave: "remitir", texto: "REMITIR el expediente a la Corte.", negritas: ["REMITIR"] },
  ],
  faltantes: [],
  errores: [],
  advertencias: [],
  encabezado: encabezadoFalso(cuerpo),
  fecha_fallo: cuerpo.fecha_fallo ?? "2026-11-04",
  fecha_por_defecto: !cuerpo.fecha_fallo,
});

function servidor(opciones: Opciones = {}) {
  const llamadas: Llamada[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const metodo = init.method ?? "GET";
      const cuerpo = typeof init.body === "string" ? JSON.parse(init.body) : null;
      llamadas.push({ url, metodo, cuerpo, signal: (init.signal as AbortSignal | undefined) ?? null });
      if (url.endsWith("/estado")) {
        return json(
          opciones.estado ?? { ok: true, estado: "esperando_decision", payload, salidas: [], resumen: {}, error: null, job_activo: null, proveedor_llm: opciones.proveedor ?? "fake" },
        );
      }
      if (url.endsWith("/config")) {
        return json({ despacho: { juez: opciones.juez ?? "Juez Demo", cierre_fallo: "NOTIFÍQUESE Y CÚMPLASE" } });
      }
      if (url === `/api/casos/${CASO}/resumen`) {
        return opciones.resumen ? opciones.resumen() : json({ id: CASO, nombre: "Quintero c. EPS", radicado: "2026-00412", juzgado_a_quo: "Juzgado 9 Penal", etapa: 2 });
      }
      if (url.endsWith("/decision/vista")) {
        const r = opciones.vista ? await opciones.vista(cuerpo) : numeralesDe(cuerpo);
        return r instanceof Response ? r : json(r);
      }
      if (url.endsWith("/run")) return opciones.run ? opciones.run() : json({ job_id: "j-1" });
      if (url.endsWith("/apoderados") && opciones.apoderados) return json(opciones.apoderados());
      return json({ detail: "no encontrado" }, 404);
    }),
  );
  return llamadas;
}

const vistas = (llamadas: Llamada[]) => llamadas.filter((l) => l.url.endsWith("/decision/vista"));

beforeEach(() => {
  sessionStorage.clear();
  location.hash = "";
  consulta.value = "";
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  estadoServidor.value = null;
});

async function montar() {
  const r = render(<Decision caso={CASO} />);
  await screen.findByRole("heading", { name: "Qué decide" });
  return r;
}

const estadoBarra = () => document.getElementById("dec-estado")?.textContent ?? "";
const elegir = (nombre: string) => fireEvent.click(screen.getByRole("radio", { name: new RegExp(nombre) }));
const escribir = (etiqueta: RegExp | string, valor: string) => fireEvent.input(screen.getByLabelText(etiqueta), { target: { value: valor } });

describe("Decisión: render con datos", () => {
  it("muestra el contexto, el caso, los reparos y la vista previa vacía", async () => {
    servidor();
    await montar();
    expect(screen.getByRole("heading", { level: 1, name: "Quintero c. EPS" })).toBeTruthy();
    expect(screen.getByText("Declaró improcedente la acción de tutela")).toBeTruthy();
    expect(screen.getByText("El a quo no valoró la orden médica.")).toBeTruthy();
    expect(screen.getByLabelText("Disposición del reparo R1")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Órdenes" })).toBeNull();
    expect(screen.getByText(/Elija qué decide/)).toBeTruthy();
    expect(estadoBarra()).toContain("Para enviar falta: el resultado");
  });

  it("muestra derechos solo al amparar o negar, órdenes con cualquier sustitutiva y las negritas del servidor", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    expect(await screen.findByText("REVOCAR", { selector: "b" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Órdenes" })).toBeNull();
    elegir("Amparar");
    expect(screen.getByRole("heading", { name: "Órdenes" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Derechos invocados" })).toBeTruthy();
    expect(screen.getByLabelText("Destinatario")).toBeTruthy();
    expect(screen.getByText("NOTIFÍQUESE Y CÚMPLASE")).toBeTruthy();
    elegir("Declarar improcedente");
    expect(screen.getByRole("heading", { name: "Órdenes" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Derechos invocados" })).toBeNull();
    elegir("Negar");
    expect(screen.getByRole("heading", { name: "Órdenes" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Derechos invocados" })).toBeTruthy();
    elegir("Confirmar");
    expect(screen.queryByRole("heading", { name: "Órdenes" })).toBeNull();
  });

  it("al cargar un caso que ya no espera decisión explica y enlaza al fallo", async () => {
    servidor({ estado: { ok: true, estado: "terminado", payload: null, salidas: [], resumen: {}, error: null } });
    render(<Decision caso={CASO} />);
    expect(await screen.findByText(/La decisión ya fue enviada/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ver el fallo" }).getAttribute("href")).toBe(`#/segunda/${CASO}/fallo`);
  });

  const MEDIAS = "El proceso quedó a medias en apertura. Use continuar para reanudarlo.";

  function verEnCurso() {
    expect(screen.getByText(/Hay una ejecución en curso para este caso\./)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ir al proceso" }).getAttribute("href")).toBe(`#/segunda/${CASO}/proceso`);
    expect(screen.queryByText(/La decisión ya está guardada/)).toBeNull();
    expect(screen.queryByText(/La decisión ya fue enviada/)).toBeNull();
    expect(screen.queryByText(/quedó a medias/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Ver el fallo" })).toBeNull();
  }

  it("durante una ejecución dice que está en curso aunque el estado diga error", async () => {
    servidor({ estado: { ok: false, estado: "error", error: MEDIAS, payload: null, salidas: [], resumen: {}, job_activo: "j1" } });
    render(<Decision caso={CASO} />);
    await screen.findByText(/Hay una ejecución en curso para este caso\./);
    verEnCurso();
  });

  it("durante una ejecución dice que está en curso aunque el estado diga terminado", async () => {
    servidor({ estado: { ok: true, estado: "terminado", error: null, payload: null, salidas: [], resumen: {}, job_activo: "j1" } });
    render(<Decision caso={CASO} />);
    await screen.findByText(/Hay una ejecución en curso para este caso\./);
    verEnCurso();
  });

  it("con estado corriendo dice que está en curso", async () => {
    servidor({ estado: { ok: true, estado: "corriendo", error: null, payload: null, salidas: [], resumen: {}, job_activo: "j1" } });
    render(<Decision caso={CASO} />);
    await screen.findByText(/Hay una ejecución en curso para este caso\./);
    verEnCurso();
  });

  it("con el historial perdido dice que no hay decisión pendiente y lleva a Documentos", async () => {
    servidor({ estado: { ok: true, estado: "revision", payload: null, salidas: [], resumen: {}, error: null, historial_perdido: true, trabajo_previo: ["la decisión del juez"] } });
    render(<Decision caso={CASO} />);
    expect(await screen.findByText(/Este caso perdió su historial de redacción: no hay una decisión pendiente/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ir a documentos" }).getAttribute("href")).toBe(`#/segunda/${CASO}/documentos`);
    expect(screen.queryByText(/Genere primero el borrador previo/)).toBeNull();
  });

  it("una ejecución en curso manda sobre el historial perdido", async () => {
    servidor({ estado: { ok: true, estado: "revision", payload: null, salidas: [], resumen: {}, error: null, job_activo: "j1", historial_perdido: true } });
    render(<Decision caso={CASO} />);
    await screen.findByText(/Hay una ejecución en curso para este caso\./);
    expect(screen.queryByText(/perdió su historial/)).toBeNull();
  });

  it("sin ejecución en curso el error del estado sigue explicándose", async () => {
    servidor({ estado: { ok: false, estado: "error", error: MEDIAS, payload: null, salidas: [], resumen: {}, job_activo: null } });
    render(<Decision caso={CASO} />);
    expect(await screen.findByText(/quedó a medias en apertura/)).toBeTruthy();
    expect(screen.queryByText(/La decisión ya está guardada/)).toBeNull();
    expect(screen.queryByText(/todavía no hay una decisión/)).toBeNull();
  });

  it("si falla la redacción final no pide volver a enviar la decisión guardada", async () => {
    servidor({ estado: { ok: false, estado: "error", error: "Falló el fallo", payload: null, salidas: [], resumen: { decision: { accion: "decidir" } }, job_activo: null } });
    render(<Decision caso={CASO} />);
    expect(await screen.findByText(/La decisión ya está guardada: no hace falta enviarla otra vez\. Falló el fallo/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ir al proceso para continuar" }).getAttribute("href")).toBe(`#/segunda/${CASO}/proceso`);
  });

  it("tras una corrección fallida no dice que la decisión está guardada: dice que no hay decisión que enviar", async () => {
    servidor({
      estado: {
        ok: false,
        estado: "error",
        error: "El proceso quedó a medias en las consideraciones. Use «Continuar» para reanudarlo.",
        payload: null,
        salidas: [],
        resumen: { decision: { accion: "rehacer_consideraciones" } },
        job_activo: null,
      },
    });
    render(<Decision caso={CASO} />);

    const texto = (await screen.findByText(/Su última corrección del borrador no se pudo aplicar/)).textContent ?? "";
    expect(texto).toContain("todavía no hay una decisión que enviar");
    expect(texto.match(/quedó a medias/g)).toHaveLength(1);
    expect(screen.queryByText(/La decisión ya está guardada/)).toBeNull();
    expect(screen.getByRole("link", { name: "Ir al proceso para continuar" }).getAttribute("href")).toBe(`#/segunda/${CASO}/proceso`);
  });

  it("si la primera redacción falló no dice que la decisión está guardada ni vuelca el error dos veces", async () => {
    servidor({
      estado: {
        ok: false,
        estado: "error",
        error: "El proceso quedó a medias en apertura. Error del proveedor (InternalServerError): boom. Use «Continuar» para reanudarlo.",
        payload: null,
        salidas: [],
        resumen: { apertura: null, decision: null },
        job_activo: null,
      },
    });
    render(<Decision caso={CASO} />);

    const texto = (await screen.findByText(/La redacción del borrador no terminó, así que todavía no hay una decisión que tomar/)).textContent ?? "";
    expect(texto.match(/quedó a medias/g)).toHaveLength(1);
    expect(texto.match(/InternalServerError/g)).toHaveLength(1);
    expect(screen.queryByText(/La decisión ya está guardada/)).toBeNull();
  });
});

describe("Decisión: resumen del caso", () => {
  it("pide solo el resumen de este caso, no la lista completa", async () => {
    const llamadas = servidor();
    await montar();
    await screen.findByRole("heading", { level: 1, name: "Quintero c. EPS" });
    const urls = llamadas.map((l) => l.url);
    expect(urls).toContain(`/api/casos/${CASO}/resumen`);
    expect(urls).not.toContain("/api/casos");
  });

  it("pinta el editor sin esperar el resumen y completa la cabecera cuando llega", async () => {
    let entregar: (r: Response) => void = () => {};
    servidor({ resumen: () => new Promise<Response>((ok) => (entregar = ok)) });
    await montar();
    expect(screen.getByRole("heading", { level: 1, name: CASO })).toBeTruthy();
    expect(screen.queryByText(/Radicado/)).toBeNull();

    entregar(json({ id: CASO, nombre: "Quintero c. EPS", radicado: "2026-00412", juzgado_a_quo: "Juzgado 9 Penal", etapa: 3 }));
    expect(await screen.findByRole("heading", { level: 1, name: "Quintero c. EPS" })).toBeTruthy();
    expect(screen.getByText("Radicado 2026-00412")).toBeTruthy();
  });

  it("sigue mostrando el editor si el resumen falla", async () => {
    servidor({ resumen: () => json({ detail: "boom" }, 500) });
    await montar();
    expect(screen.getByRole("heading", { level: 1, name: CASO })).toBeTruthy();
  });
});

describe("Decisión: errores de la API", () => {
  it("muestra el error de carga y permite reintentar", async () => {
    let falla = true;
    const fetchFalso = vi.fn(async (url: string) => {
      if (url.endsWith("/estado")) return falla ? json({ detail: "Fallo interno." }, 500) : json({ ok: true, estado: "esperando_decision", payload, salidas: [], resumen: {}, error: null, job_activo: null });
      return json({ detail: "no encontrado" }, 404);
    });
    vi.stubGlobal("fetch", fetchFalso);
    render(<Decision caso={CASO} />);
    expect(await screen.findByText("Fallo interno.")).toBeTruthy();
    falla = false;
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByRole("heading", { name: "Qué decide" })).toBeTruthy();
  });

  it("si no hay conexión muestra un mensaje claro y permite reintentar", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<Decision caso={CASO} />);
    expect(await screen.findByText("No se pudo conectar con el servidor. Revise su conexión e intente de nuevo.")).toBeTruthy();
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeTruthy();
  });

  it("si el caso no existe lo dice, enlaza a la lista y no ofrece reintentar", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Caso no encontrado." }, 404)));
    render(<Decision caso={CASO} />);
    expect(await screen.findByText("No se encontró el caso")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Volver a los casos" }).getAttribute("href")).toBe("#/segunda");
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Qué decide" })).toBeNull();
  });

  it("si falla la vista previa avisa y reintenta sin perder el formulario", async () => {
    let falla = true;
    servidor({ vista: (c) => (falla ? json({ detail: "Servidor caído" }, 500) : numeralesDe(c)) });
    await montar();
    escribir("Por qué, en pocas líneas", "Mi eje");
    elegir("Revocar");
    expect(await screen.findByText(/No se pudo actualizar la vista previa/)).toBeTruthy();
    falla = false;
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("REVOCAR", { selector: "b" })).toBeTruthy();
    expect((screen.getByLabelText("Por qué, en pocas líneas") as HTMLTextAreaElement).value).toBe("Mi eje");
  });

  it("muestra el error del servidor al enviar y no navega", async () => {
    servidor({ run: () => json({ detail: "Ya hay una ejecución en curso para este caso." }, 409) });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    fireEvent.click(await screen.findByRole("button", { name: "Enviar decisión" }));
    expect(await screen.findByText("No se pudo enviar la decisión")).toBeTruthy();
    expect(location.hash).toBe("");
  });

  it("un 409 por conflictos de edición muestra el motivo del servidor y lleva al borrador, no al proceso", async () => {
    const motivo = "Hay conflictos de edición sin resolver en el borrador: resuélvalos antes de decidir.";
    servidor({ run: () => json({ detail: motivo }, 409) });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    fireEvent.click(await screen.findByRole("button", { name: "Enviar decisión" }));
    expect(await screen.findByText(motivo)).toBeTruthy();
    expect(screen.queryByText("Ya hay una ejecución en curso para este caso.")).toBeNull();
    expect(screen.getByRole("link", { name: "Resolver en el borrador" }).getAttribute("href")).toBe(`#/segunda/${CASO}/borrador`);
    expect(screen.queryByRole("link", { name: "Ver el proceso" })).toBeNull();
  });

  it("un 409 por una ejecución en curso sigue llevando al proceso", async () => {
    servidor({ run: () => json({ detail: "Ya hay una ejecución en curso para este caso." }, 409) });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    fireEvent.click(await screen.findByRole("button", { name: "Enviar decisión" }));
    expect(await screen.findByText("Ya hay una ejecución en curso para este caso.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ver el proceso" }).getAttribute("href")).toBe(`#/segunda/${CASO}/proceso`);
  });
});

describe("Decisión: apoderados no verificados", () => {
  const BLOQUEO = "Hay apoderados no verificados sin revisar: CARLOS EDUARDO PINEDA RUIZ. Márquelos como revisados en el borrador.";
  const sinBloqueo = () => ({
    ...structuredClone(APODERADOS_BORRADOR),
    apoderados: APODERADOS_BORRADOR.apoderados.map((a) => ({ ...a, bloquea: false })),
    bloquea_decision: false,
  });
  const enviarBoton = () => screen.getByRole("button", { name: "Enviar decisión y redactar" }) as HTMLButtonElement;

  it("con un apoderado no verificado sin revisar deshabilita el envío y enlaza al borrador", async () => {
    const llamadas = servidor({ apoderados: () => APODERADOS_BORRADOR });
    await montar();
    const aviso = (await screen.findByText("Hay apoderados no verificados sin revisar")).closest("[role=alert]") as HTMLElement;
    expect(aviso.textContent).toContain("CARLOS EDUARDO PINEDA RUIZ: márquelo como revisado en la pestaña Apoderados del borrador");
    expect(within(aviso).getByRole("link", { name: "Ir al borrador" }).getAttribute("href")).toBe(`#/segunda/${CASO}/borrador`);
    expect(enviarBoton().disabled).toBe(true);
    expect(estadoBarra()).toBe("Revise en el borrador los apoderados no verificados antes de enviar.");
    expect(llamadas.some((l) => l.url === `/api/casos/${CASO}/apoderados`)).toBe(true);
  });

  it("con varios nombra a todos en plural", async () => {
    const varios = structuredClone(APODERADOS_BORRADOR);
    varios.apoderados = varios.apoderados.map((a) => ({ ...a, estado: "no_verificado", bloquea: true }));
    servidor({ apoderados: () => varios });
    await montar();
    const aviso = (await screen.findByText("Hay apoderados no verificados sin revisar")).closest("[role=alert]") as HTMLElement;
    expect(aviso.textContent).toContain(
      "CARLOS EDUARDO PINEDA RUIZ, LUIS FERNANDO OSPINA ARANGO y ANDREA PAOLA GIRALDO MONTOYA: márquelos como revisados en la pestaña Apoderados",
    );
  });

  it("sin bloqueos o si no se pudo leer la lista, el envío sigue habilitado", async () => {
    servidor({ apoderados: sinBloqueo });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    expect(enviarBoton().disabled).toBe(false);
    expect(screen.queryByText("Hay apoderados no verificados sin revisar")).toBeNull();
  });

  it("muestra el 409 del bloqueo tal como lo explica el servidor y vuelve a leer los apoderados", async () => {
    let lecturas = 0;
    const llamadas = servidor({
      apoderados: () => {
        lecturas += 1;
        return lecturas === 1 ? sinBloqueo() : APODERADOS_BORRADOR;
      },
      run: () => json({ detail: BLOQUEO }, 409),
    });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(enviarBoton());
    fireEvent.click(await screen.findByRole("button", { name: "Enviar decisión" }));
    const error = (await screen.findByText("No se pudo enviar la decisión")).closest("[role=alert]") as HTMLElement;
    expect(error.textContent).toContain(BLOQUEO);
    expect(error.textContent).not.toContain("Ya hay una ejecución en curso");
    expect(within(error).getByRole("link", { name: "Ir al borrador" }).getAttribute("href")).toBe(`#/segunda/${CASO}/borrador`);
    await waitFor(() => expect(llamadas.filter((l) => l.url.endsWith("/apoderados")).length).toBe(2));
    expect(await screen.findByText("Hay apoderados no verificados sin revisar")).toBeTruthy();
    expect(enviarBoton().disabled).toBe(true);
    expect(location.hash).toBe("");
  });

  it("un 409 por una ejecución en curso conserva su mensaje y enlaza al proceso", async () => {
    servidor({ run: () => json({ detail: "Ya hay una ejecución en curso para este caso." }, 409) });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(enviarBoton());
    fireEvent.click(await screen.findByRole("button", { name: "Enviar decisión" }));
    const error = (await screen.findByText("No se pudo enviar la decisión")).closest("[role=alert]") as HTMLElement;
    expect(error.textContent).toContain("Ya hay una ejecución en curso para este caso.");
    expect(within(error).getByRole("link", { name: "Ver el proceso" })).toBeTruthy();
  });
});

describe("Decisión: clave del proveedor activo", () => {
  const servidorIa = (extra: Partial<EstadoServidor>): EstadoServidor => ({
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
    modelos: [],
    modelos_gemini: [],
    festivos: [],
    ...extra,
  });

  async function intentarEnviar() {
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
  }

  it("con Gemini activo y sin su clave no envía y enlaza a Inteligencia artificial", async () => {
    const llamadas = servidor({ proveedor: "gemini" });
    estadoServidor.value = servidorIa({ proveedor: "gemini", modelo: "gemini-4-argon" });
    await intentarEnviar();
    const aviso = (await screen.findByText(/Falta la clave de la API de Gemini/)).closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain("configúrela en Inteligencia artificial");
    expect(within(aviso).getByRole("link", { name: "Ir a Inteligencia artificial" }).getAttribute("href")).toBe("#/configuracion/ia");
    expect(screen.queryByRole("heading", { name: "¿Enviar la decisión?" })).toBeNull();
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
  });

  it("avisa la clave del proveedor que resuelve el caso aunque el servidor muestre otro", async () => {
    const llamadas = servidor({ proveedor: "gemini" });
    estadoServidor.value = servidorIa({ proveedor: "anthropic", api_key: true, gemini_key: false });
    await intentarEnviar();
    expect(await screen.findByText(/Falta la clave de la API de Gemini/)).toBeTruthy();
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
  });

  it("con la clave del proveedor del caso no exige la del proveedor que muestra el servidor", async () => {
    servidor({ proveedor: "anthropic" });
    estadoServidor.value = servidorIa({ proveedor: "gemini", api_key: true, gemini_key: false });
    await intentarEnviar();
    expect(await screen.findByRole("heading", { name: "¿Enviar la decisión?" })).toBeTruthy();
    expect(screen.queryByText(/Falta la clave/)).toBeNull();
  });

  it("con el proveedor del caso en fake no pide ninguna clave", async () => {
    servidor({ proveedor: "fake" });
    estadoServidor.value = servidorIa({ api_key: false, gemini_key: false });
    await intentarEnviar();
    expect(await screen.findByRole("heading", { name: "¿Enviar la decisión?" })).toBeTruthy();
  });

  it("con Anthropic activo y sin su clave nombra a Anthropic", async () => {
    servidor({ proveedor: "anthropic" });
    estadoServidor.value = servidorIa({ api_key: false, gemini_key: true });
    await intentarEnviar();
    expect(await screen.findByText(/Falta la clave de la API de Anthropic/)).toBeTruthy();
  });

  it("con la clave del proveedor activo abre la confirmación", async () => {
    servidor({ proveedor: "gemini" });
    estadoServidor.value = servidorIa({ proveedor: "gemini", api_key: false, gemini_key: true });
    await intentarEnviar();
    expect(await screen.findByRole("heading", { name: "¿Enviar la decisión?" })).toBeTruthy();
    expect(screen.queryByText(/Falta la clave/)).toBeNull();
  });
});

describe("Decisión: interacción principal", () => {
  it("cancela la petición anterior y espera 250 ms antes de pedir la siguiente", async () => {
    const llamadas = servidor({
      vista: (c) =>
        c.eje === "primero"
          ? new Promise<Response>(() => undefined)
          : numeralesDe(c),
    });
    await montar();
    elegir("Revocar");
    escribir("Por qué, en pocas líneas", "primero");
    await waitFor(() => expect(vistas(llamadas).some((l) => l.cuerpo.eje === "primero")).toBe(true));
    const primera = vistas(llamadas).find((l) => l.cuerpo.eje === "primero");
    escribir("Por qué, en pocas líneas", "segundo");
    expect(vistas(llamadas).some((l) => l.cuerpo.eje === "segundo")).toBe(false);
    await waitFor(() => expect(vistas(llamadas).some((l) => l.cuerpo.eje === "segundo")).toBe(true));
    expect(primera?.signal?.aborted).toBe(true);
  });

  it("valida al enviar, muestra errores por campo y no abre el diálogo", async () => {
    servidor();
    await montar();
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    expect(await screen.findByText("Revise la decisión antes de enviarla")).toBeTruthy();
    expect(document.getElementById("dec-eje-error")?.textContent).toContain("Falta el eje");
    expect(screen.queryByRole("heading", { name: "¿Enviar la decisión?" })).toBeNull();
  });

  it("completa una decisión, confirma en el diálogo, envía y va al proceso", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    escribir("Por qué, en pocas líneas", "El a quo omitió la orden médica.");
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "autorice el medicamento");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    const dialogo = await screen.findByRole("heading", { name: "¿Enviar la decisión?" });
    expect(dialogo).toBeTruthy();
    fireEvent.click(within(dialogo.closest("dialog") as HTMLElement).getByRole("button", { name: "Enviar decisión" }));
    await waitFor(() => expect(location.hash).toBe(`#/segunda/${CASO}/proceso`));
    const run = llamadas.find((l) => l.url.endsWith("/run"));
    expect(run?.metodo).toBe("POST");
    expect(run?.cuerpo.cmd).toBe("decidir");
    expect(run?.cuerpo.decision).toMatchObject({
      previo_sha256: payload.previo_sha256,
      punto_decision: payload.punto_decision,
      accion: "decidir",
      resultado: "REVOCAR",
      sustitutiva: "AMPARAR",
      eje: "El a quo omitió la orden médica.",
      decidido_por: "Juez Demo",
      por_reparo: [{ reparo_id: "R1", disposicion: "ACOGE", nota: "" }],
      derechos: [{ derecho: "salud", disposicion: "AMPARA" }],
      ordenes: [{ destinatario: "la EPS HORIZONTE", conducta: "autorice el medicamento", plazo: { n: 48, unidad: "horas_habiles" } }],
    });
  });

  it("reordena los numerales con el teclado y lo envía como orden_numerales", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Confirmar");
    const subir = await screen.findByRole("button", { name: "Subir el numeral SEGUNDO" });
    fireEvent.click(subir);
    await waitFor(() => {
      const ultima = vistas(llamadas).at(-1);
      expect(ultima?.cuerpo.orden_numerales).toEqual(["notificar", "resultado", "remitir"]);
    });
  });

  it("conserva lo escrito al salir y volver (sessionStorage)", async () => {
    servidor();
    const primera = await montar();
    escribir("Por qué, en pocas líneas", "Texto que no debe perderse");
    elegir("Modificar");
    primera.unmount();
    await montar();
    expect((screen.getByLabelText("Por qué, en pocas líneas") as HTMLTextAreaElement).value).toBe("Texto que no debe perderse");
    expect((screen.getByRole("radio", { name: "Modificar" }) as HTMLInputElement).checked).toBe(true);
  });

  it("se puede corregir el nombre de un derecho extraído", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    escribir("Nombre del derecho 1", "la salud integral");
    escribir("Por qué, en pocas líneas", "El a quo omitió la orden médica.");
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "autorice el medicamento");
    expect(screen.getByLabelText("Disposición del derecho la salud integral")).toBeTruthy();
    const dialogo = await abrirDialogo();
    fireEvent.click(dialogo.getByRole("button", { name: "Enviar decisión" }));
    await waitFor(() => expect(location.hash).toBe(`#/segunda/${CASO}/proceso`));
    const run = llamadas.find((l) => l.url.endsWith("/run"));
    expect(run?.cuerpo.decision.derechos).toEqual([{ derecho: "la salud integral", disposicion: "AMPARA" }]);
  });

  it("AMPARAR con todos los derechos en «Niega» no está listo para enviar", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    escribir("Por qué, en pocas líneas", "Procede parcialmente.");
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "autorice el medicamento");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.change(screen.getByLabelText("Disposición del derecho salud"), { target: { value: "NIEGA" } });
    await waitFor(() => expect(estadoBarra()).toContain("Para enviar falta: al menos un derecho en «Ampara»."));
    fireEvent.change(screen.getByLabelText("Disposición del derecho salud"), { target: { value: "AMPARA" } });
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
  });

  it("al enviar sin derecho amparado muestra el motivo bajo la lista y enfoca el primer selector", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    escribir("Por qué, en pocas líneas", "Procede parcialmente.");
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "autorice el medicamento");
    fireEvent.change(screen.getByLabelText("Disposición del derecho salud"), { target: { value: "NIEGA" } });
    await waitFor(() => expect(estadoBarra()).toContain("Para enviar falta: al menos un derecho en «Ampara»."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Disposición del derecho salud")));
    const ayuda = Array.from(document.querySelectorAll("small.dec-error")).map((x) => x.textContent);
    expect(ayuda).toContain("Al amparar, deje al menos un derecho en «Ampara» (si no hay ninguno, agréguelo en «Otro derecho»).");
  });

  it("al negar, los derechos se ofrecen en «Niega» y el agregado nace en «Niega»", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    elegir("Negar");
    expect((screen.getByLabelText("Disposición del derecho salud") as HTMLSelectElement).value).toBe("NIEGA");
    escribir("Otro derecho", "debido proceso");
    fireEvent.click(screen.getByRole("button", { name: "Agregar derecho" }));
    expect((screen.getByLabelText("Disposición del derecho debido proceso") as HTMLSelectElement).value).toBe("NIEGA");
    await waitFor(() =>
      expect(ultimaVista(llamadas)?.derechos).toEqual([
        { derecho: "salud", disposicion: "NIEGA" },
        { derecho: "debido proceso", disposicion: "NIEGA" },
      ]),
    );
  });

  it("explica en pantalla cómo forzar el artículo del derecho y del órgano", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    const ayuda = document.getElementById("dec-derecho-nuevo-ayuda");
    expect(ayuda?.textContent).toContain("«la pensión de sobrevivientes»");
    expect(screen.getByLabelText("Otro derecho").getAttribute("aria-describedby")).toBe("dec-derecho-nuevo-ayuda");
    fireEvent.click(screen.getByLabelText(/Compulsar copias/));
    expect(document.getElementById("dec-compulsa-organo-ayuda")?.textContent).toContain("«el Consejo Seccional de la Judicatura…»");
    expect(screen.getByLabelText("Órgano").getAttribute("aria-describedby")).toBe("dec-compulsa-organo-ayuda");
  });

  it("al rehacer la apertura el borrador guardado reconcilia los derechos con el payload nuevo", async () => {
    const estadoCon = (derechos: string[], punto = payload.punto_decision) => ({
      ok: true,
      estado: "esperando_decision",
      payload: { ...payload, derechos_invocados: derechos, punto_decision: punto },
      salidas: [],
      resumen: {},
      error: null,
      job_activo: null,
      proveedor_llm: "fake",
    });
    servidor({ estado: estadoCon(["salud", "mínimo vital"]) });
    const primera = await montar();
    elegir("Revocar");
    elegir("Amparar");
    fireEvent.change(screen.getByLabelText("Disposición del derecho salud"), { target: { value: "NIEGA" } });
    primera.unmount();

    const llamadas = servidor({ estado: estadoCon(["salud", "vida", "dignidad humana"], "punto-2") });
    await montar();
    expect(screen.getByLabelText("Disposición del derecho vida")).toBeTruthy();
    expect(screen.getByLabelText("Disposición del derecho dignidad humana")).toBeTruthy();
    expect(screen.queryByLabelText("Disposición del derecho mínimo vital")).toBeNull();
    expect((screen.getByLabelText("Disposición del derecho salud") as HTMLSelectElement).value).toBe("NIEGA");
    await waitFor(() =>
      expect(ultimaVista(llamadas)?.derechos).toEqual([
        { derecho: "salud", disposicion: "NIEGA" },
        { derecho: "vida", disposicion: "AMPARA" },
        { derecho: "dignidad humana", disposicion: "AMPARA" },
      ]),
    );
  });
});

const ultimaVista = (llamadas: Llamada[]) => vistas(llamadas).at(-1)?.cuerpo;
const abrirDialogo = async () => {
  await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
  fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
  const titulo = await screen.findByRole("heading", { name: "¿Enviar la decisión?" });
  return within(titulo.closest("dialog") as HTMLElement);
};

describe("Decisión: confirmar el envío", () => {
  it("al abrir «¿Enviar la decisión?» el foco queda en «Revisar», no en la acción que no se puede deshacer", async () => {
    servidor();
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    const dialogo = await abrirDialogo();
    await waitFor(() => expect(document.activeElement).toBe(dialogo.getByRole("button", { name: "Revisar" })));
    expect(document.activeElement).not.toBe(dialogo.getByRole("button", { name: "Enviar decisión" }));
  });
});

describe("Decisión: versión del borrador", () => {
  const enviar = () => screen.getByRole("button", { name: "Enviar decisión y redactar" }) as HTMLButtonElement;
  const estadoCon = (cambios: Partial<PayloadDecision>) => ({
    ok: true, estado: "esperando_decision", payload: { ...payload, ...cambios }, error: null, proveedor_llm: "fake",
  });

  it.each([{ previo_sha256: undefined }, { punto_decision: undefined }])("no permite enviar sin una versión completa (%j)", async (cambios) => {
    const llamadas = servidor({ estado: estadoCon(cambios) });
    await montar();
    expect(enviar().disabled).toBe(true);
    expect(screen.getByText(/No se pudo comprobar la versión del borrador/)).toBeTruthy();
    fireEvent.click(enviar());
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
  });

  it("no adopta un DOCX distinto al mostrado al salir de Borrador", async () => {
    consulta.value = `previo=${"b".repeat(64)}`;
    const llamadas = servidor();
    await montar();
    expect(enviar().disabled).toBe(true);
    expect(screen.getByText(/El borrador cambió desde que abrió esta pantalla/)).toBeTruthy();
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
  });

  it("tras el 409 conserva el eje pero no asocia una nota antigua a un reparo reutilizado", async () => {
    servidor({ run: () => json({ detail: { codigo: "borrador_cambiado", mensaje: "El borrador cambió. Revise el borrador actual." } }, 409) });
    const primera = await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Eje que se conserva.");
    fireEvent.change(screen.getByLabelText("Disposición del reparo R1"), { target: { value: "REFORMULA" } });
    const dialogo = await abrirDialogo();
    fireEvent.click(dialogo.getByRole("button", { name: "Enviar decisión" }));
    expect(await screen.findByText(/El borrador cambió. Revise el borrador actual/)).toBeTruthy();
    expect(enviar().disabled).toBe(true);
    primera.unmount();

    const previo = "b".repeat(64);
    const actual = estadoCon({ previo_sha256: previo, punto_decision: "punto-2", reparos: [{ id: "R1", sintesis: "Un reparo diferente." }] });
    servidor({ estado: actual });
    const sinRevisar = await montar();
    expect(enviar().disabled).toBe(true);
    expect((screen.getByLabelText("Disposición del reparo R1") as HTMLSelectElement).value).toBe("DESESTIMA");
    sinRevisar.unmount();

    consulta.value = `previo=${previo}`;
    const llamadas = servidor({ estado: actual });
    await montar();
    expect((screen.getByLabelText("Por qué, en pocas líneas") as HTMLTextAreaElement).value).toBe("Eje que se conserva.");
    expect(screen.getByText("Un reparo diferente.")).toBeTruthy();
    expect(await screen.findByText(/Se conservó lo que escribió/)).toBeTruthy();
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
    fireEvent.click((await abrirDialogo()).getByRole("button", { name: "Enviar decisión" }));
    expect(llamadas.find((l) => l.url.endsWith("/run"))?.cuerpo.decision).toMatchObject({ previo_sha256: previo, punto_decision: "punto-2" });
  });
});

describe("Decisión: el caso cambió mientras la pantalla estaba abierta", () => {
  const enviar = () => screen.getByRole("button", { name: "Enviar decisión y redactar" }) as HTMLButtonElement;

  async function enviarConElCasoCambiado(detalle: Record<string, unknown>) {
    const llamadas = servidor({ run: () => json({ detail: detalle }, 409) });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Eje que se conserva.");
    fireEvent.change(screen.getByLabelText("Disposición del reparo R1"), { target: { value: "REFORMULA" } });
    fireEvent.click((await abrirDialogo()).getByRole("button", { name: "Enviar decisión" }));
    return llamadas;
  }

  it("si otra pestaña ya envió la decisión y el fallo está listo, lo dice y lleva al fallo, no al borrador", async () => {
    const mensaje = "El caso ya cambió: la decisión ya fue enviada y el fallo ya está generado. La suya no se aplicó.";
    await enviarConElCasoCambiado({ codigo: "caso_cambiado", estado: "terminado", mensaje });
    const aviso = await screen.findByRole("alert");
    expect(within(aviso).getByText("El caso ya cambió")).toBeTruthy();
    expect(within(aviso).getByText(mensaje)).toBeTruthy();
    expect(within(aviso).getByRole("link", { name: "Ver el fallo" }).getAttribute("href")).toBe("#/segunda/caso-1/fallo");
    expect(screen.queryByText(/El borrador cambió/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Revisar el borrador actual" })).toBeNull();
    expect(screen.queryByText(/Su decisión no se envió/)).toBeNull();
    expect(enviar().disabled).toBe(true);
    expect((screen.getByLabelText("Por qué, en pocas líneas") as HTMLTextAreaElement).value).toBe("Eje que se conserva.");
  });

  it("si la decisión de la otra pestaña quedó a medias, manda a continuar desde Proceso", async () => {
    const mensaje =
      "El caso ya cambió: la decisión ya fue enviada y la generación del fallo quedó a medias. La suya no se aplicó; continúela desde Proceso con «Continuar».";
    await enviarConElCasoCambiado({ codigo: "caso_cambiado", estado: "error", mensaje });
    const aviso = await screen.findByRole("alert");
    expect(within(aviso).getByText(mensaje)).toBeTruthy();
    expect(within(aviso).getByRole("link", { name: "Ir al proceso para continuar" }).getAttribute("href")).toBe("#/segunda/caso-1/proceso");
    expect(enviar().disabled).toBe(true);
  });

  it("un 409 de otro borrador sigue pidiendo revisar el borrador actual", async () => {
    await enviarConElCasoCambiado({ codigo: "borrador_cambiado", mensaje: "El borrador cambió. Revise el borrador actual." });
    expect(await screen.findByRole("link", { name: "Revisar el borrador actual" })).toBeTruthy();
    expect(screen.queryByText("El caso ya cambió")).toBeNull();
  });
});

describe("Decisión: disposición de los reparos según el resultado", () => {
  const disposicion = () => (screen.getByLabelText("Disposición del reparo R1") as HTMLSelectElement).value;

  it("al confirmar propone «Desestima» y lo envía así; al revocar vuelve a «Acoge»", async () => {
    const llamadas = servidor();
    await montar();
    expect(disposicion()).toBe("ACOGE");
    elegir("Confirmar");
    expect(disposicion()).toBe("DESESTIMA");
    await waitFor(() => expect(ultimaVista(llamadas)?.por_reparo).toEqual([{ reparo_id: "R1", disposicion: "DESESTIMA", nota: "" }]));
    elegir("Revocar");
    expect(disposicion()).toBe("ACOGE");
  });

  it("lo que el juez elige a mano no lo cambia el resultado", async () => {
    servidor();
    await montar();
    elegir("Confirmar");
    fireEvent.change(screen.getByLabelText("Disposición del reparo R1"), { target: { value: "ACOGE_PARCIAL" } });
    elegir("Revocar");
    expect(disposicion()).toBe("ACOGE_PARCIAL");
    elegir("Confirmar");
    expect(disposicion()).toBe("ACOGE_PARCIAL");
  });
});

describe("Decisión: fecha del fallo", () => {
  it("no precarga la fecha: muestra «hoy (por defecto)» y no envía fecha_fallo", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Confirmar");
    expect((screen.getByLabelText("Fecha del fallo") as HTMLInputElement).value).toBe("");
    expect(screen.getByText("hoy (por defecto)")).toBeTruthy();
    await waitFor(() => expect(ultimaVista(llamadas)?.resultado).toBe("CONFIRMAR"));
    expect(ultimaVista(llamadas)?.fecha_fallo).toBeNull();
    expect(await screen.findByText(/se usa la fecha de hoy \(4 de noviembre de 2026\)/)).toBeTruthy();
  });

  it("envía la fecha solo cuando el usuario la edita y permite volver a la de hoy", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Confirmar");
    escribir("Fecha del fallo", "2026-12-01");
    expect(screen.queryByText("hoy (por defecto)")).toBeNull();
    await waitFor(() => expect(ultimaVista(llamadas)?.fecha_fallo).toBe("2026-12-01"));
    fireEvent.click(screen.getByRole("button", { name: "Usar la de hoy" }));
    expect(screen.getByText("hoy (por defecto)")).toBeTruthy();
    await waitFor(() => expect(ultimaVista(llamadas)?.fecha_fallo).toBeNull());
  });
});

describe("Decisión: política de fechas", () => {
  const MOTIVO_FALLO = "El año de la fecha del fallo debe estar entre 2000 y 2100 (indicó 0026).";

  it("marca al instante un año de dos cifras (0026) en la fecha del fallo, sin esperar a enviar, y no deja enviar", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    escribir("Fecha del fallo", "0026-11-17");
    const campo = screen.getByLabelText("Fecha del fallo") as HTMLInputElement;
    expect(await screen.findByText(MOTIVO_FALLO)).toBeTruthy();
    expect(campo.getAttribute("aria-invalid")).toBe("true");
    expect(campo.min).toBe("2000-01-01");
    expect(campo.max).toBe("2100-12-31");
    expect(estadoBarra()).toContain("Para enviar falta: una fecha del fallo válida");
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    expect(screen.queryByRole("heading", { name: "¿Enviar la decisión?" })).toBeNull();
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
    escribir("Fecha del fallo", "2026-11-17");
    await waitFor(() => expect(screen.queryByText(MOTIVO_FALLO)).toBeNull());
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
  });

  it("abre «Más opciones» y marca el año fuera de rango de la fecha del oficio", async () => {
    servidor();
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    escribir("Fecha del oficio a la Corte", "20266-01-01");
    expect(await screen.findByText("El año de la fecha del oficio debe estar entre 2000 y 2100 (indicó 20266).")).toBeTruthy();
    expect(document.querySelector("details.dec-mas:last-of-type")?.hasAttribute("open")).toBe(true);
    expect(estadoBarra()).toContain("una fecha del oficio válida");
  });

  it("el diálogo muestra la fecha completa que se imprimirá y las fechas válidas no se tocan", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    escribir("Fecha del fallo", "2026-11-17");
    escribir("Fecha del oficio a la Corte", "2026-11-18");
    await waitFor(() => expect(ultimaVista(llamadas)?.fecha_fallo).toBe("2026-11-17"));
    const dialogo = await abrirDialogo();
    expect((await dialogo.findByText(/Fecha del fallo:/)).textContent).toContain("17 de noviembre de 2026");
    fireEvent.click(dialogo.getByRole("button", { name: "Enviar decisión" }));
    await waitFor(() => expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(true));
    const envio = llamadas.find((l) => l.url.endsWith("/run"))!;
    expect(envio.cuerpo.decision).toMatchObject({ fecha_fallo: "2026-11-17", fecha_oficio: "2026-11-18" });
  });

  it("muestra el aviso del servidor sobre una fecha dudosa junto a los demás avisos y deja enviar", async () => {
    const aviso = "La fecha del fallo (30 de septiembre de 2026) es anterior a la fecha de reparto (5 de octubre de 2026): revise que sea correcta.";
    servidor({ vista: (c) => ({ ...numeralesDe(c), advertencias: [{ campo: "fecha_fallo", mensaje: aviso }] }) });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    escribir("Fecha del fallo", "2026-09-30");
    const visible = await screen.findByText(aviso);
    expect(visible.closest("#dec-avisos")).toBeTruthy();
    expect(estadoBarra()).toContain("Listo para enviar.");
    const dialogo = await abrirDialogo();
    expect(dialogo.getByText(aviso)).toBeTruthy();
    expect(dialogo.getByRole("button", { name: "Enviar decisión" })).toBeTruthy();
  });
});

describe("Decisión: avisos que no bloquean", () => {
  it("muestra las advertencias del servidor aparte de los faltantes y no impide enviar", async () => {
    servidor({ vista: (c) => ({ ...numeralesDe(c), advertencias: [{ campo: "decision", mensaje: "Aviso del servidor de prueba." }] }) });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    const aviso = await screen.findByText("Aviso del servidor de prueba.");
    expect(aviso.closest("#dec-avisos")).toBeTruthy();
    expect(aviso.closest("[role=status]")).toBeTruthy();
    expect(estadoBarra()).toContain("Listo para enviar.");
    expect(document.getElementById("dec-resumen-errores")).toBeNull();
    const dialogo = await abrirDialogo();
    expect(dialogo.getByText("Aviso del servidor de prueba.")).toBeTruthy();
    expect(dialogo.getByRole("button", { name: "Enviar decisión" })).toBeTruthy();
  });

  it("no prefija «Decidido por» con un valor de prueba de la configuración y avisa de que está vacío", async () => {
    servidor({ juez: "John Doe" });
    await montar();
    expect((screen.getByLabelText("Decidido por") as HTMLInputElement).value).toBe("");
    const aviso = screen.getByText("Decidido por está vacío: en la declaración de uso de IA constará «no consta».");
    expect(aviso.closest("#dec-avisos")).toBeTruthy();
    expect(screen.getByLabelText("Decidido por").getAttribute("aria-describedby")).toContain("dec-avisos");
  });

  it("avisa al escribir un valor de prueba y deja de avisar con un nombre real", async () => {
    servidor();
    await montar();
    expect(screen.queryByText(/Decidido por (está vacío|parece)/)).toBeNull();
    escribir("Decidido por", "caso_sintetico");
    expect(screen.getByText("Decidido por parece un valor de prueba: confirme que sea el nombre de quien decide.")).toBeTruthy();
    escribir("Decidido por", "Ana Pérez");
    expect(screen.queryByText(/Decidido por (está vacío|parece)/)).toBeNull();
    expect(document.getElementById("dec-avisos")).toBeNull();
  });
});

describe("Decisión: diálogo de confirmación", () => {
  it("muestra el encabezado calculado, la fecha por defecto, el formato y quién decide", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    elegir("Declarar improcedente");
    escribir("Por qué, en pocas líneas", "Ya hubo un fallo.");
    const dialogo = await abrirDialogo();
    expect(await dialogo.findByText("REVOCA Y DECLARA IMPROCEDENTE", { selector: "b" })).toBeTruthy();
    const fecha = dialogo.getByText(/Fecha del fallo:/);
    expect(fecha.textContent).toContain("4 de noviembre de 2026");
    expect(fecha.querySelector(".dec-defecto")?.textContent).toContain("por defecto");
    expect(dialogo.getByText(/Formato Factor Calidad: se genera/)).toBeTruthy();
    expect(dialogo.getByText("Juez Demo")).toBeTruthy();
    expect(dialogo.getByText("Juez Demo").className).not.toContain("dec-defecto");
  });

  it("no marca como por defecto una fecha elegida y dice si no se genera el formato", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    escribir("Fecha del fallo", "2026-12-01");
    fireEvent.click(screen.getByLabelText("Generar el Formato Factor Calidad"));
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    await waitFor(() => expect(ultimaVista(llamadas)?.fecha_fallo).toBe("2026-12-01"));
    const dialogo = await abrirDialogo();
    const fecha = await dialogo.findByText(/Fecha del fallo:/);
    expect(fecha.textContent).toContain("1 de diciembre de 2026");
    expect(fecha.querySelector(".dec-defecto")).toBeNull();
    expect(dialogo.getByText("Formato Factor Calidad: no se genera")).toBeTruthy();
  });

  it("distingue «Decidido por» vacío o de prueba y repite los avisos", async () => {
    servidor({ juez: "" });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    const dialogo = await abrirDialogo();
    const por = dialogo.getByText(/sin nombre/);
    expect(por.className).toContain("dec-defecto");
    expect(dialogo.getByText("Decidido por está vacío: en la declaración de uso de IA constará «no consta».")).toBeTruthy();
  });
});

describe("Decisión: causal de la improcedencia", () => {
  it("ofrece la causal solo con IMPROCEDENTE, la envía y la refleja en el encabezado del diálogo", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    expect(screen.queryByRole("radiogroup", { name: /Causal/ })).toBeNull();
    elegir("Declarar improcedente");
    const grupo = screen.getByRole("radiogroup", { name: /Causal de la improcedencia/ });
    expect(within(grupo).getAllByRole("radio").map((r) => (r as HTMLInputElement).labels?.[0]?.textContent?.trim())).toEqual([
      "Sin causal",
      "Cosa juzgada constitucional",
      "Subsidiariedad",
    ]);
    expect((within(grupo).getByRole("radio", { name: "Sin causal" }) as HTMLInputElement).checked).toBe(true);
    expect(ultimaVista(llamadas)?.causal ?? null).toBeNull();
    fireEvent.click(within(grupo).getByRole("radio", { name: "Cosa juzgada constitucional" }));
    await waitFor(() => expect(ultimaVista(llamadas)?.causal).toBe("COSA_JUZGADA"));
    escribir("Por qué, en pocas líneas", "Hay cosa juzgada.");
    const dialogo = await abrirDialogo();
    expect(await dialogo.findByText("REVOCA Y DECLARA IMPROCEDENTE POR COSA JUZGADA", { selector: "b" })).toBeTruthy();
    expect(dialogo.getByText("Causal: Cosa juzgada constitucional")).toBeTruthy();
  });

  it("la limpia al cambiar de sustitutiva y la envía vacía", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    elegir("Declarar improcedente");
    fireEvent.click(screen.getByRole("radio", { name: "Subsidiariedad" }));
    await waitFor(() => expect(ultimaVista(llamadas)?.causal).toBe("SUBSIDIARIEDAD"));
    elegir("Negar");
    expect(screen.queryByRole("radiogroup", { name: /Causal/ })).toBeNull();
    await waitFor(() => expect(ultimaVista(llamadas)?.sustitutiva).toBe("NEGAR"));
    expect(ultimaVista(llamadas)?.causal).toBeNull();
    elegir("Declarar improcedente");
    expect((screen.getByRole("radio", { name: "Sin causal" }) as HTMLInputElement).checked).toBe(true);
  });
});

describe("Decisión: órdenes sin amparar", () => {
  it("permite una orden ADVERTIR al negar y la envía con su verbo", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    elegir("Negar");
    escribir("Por qué, en pocas líneas", "No hay vulneración.");
    expect(screen.queryByLabelText("Destinatario")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Agregar orden" }));
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "no vuelva a omitir la entrega");
    fireEvent.change(screen.getByLabelText("Verbo"), { target: { value: "ADVERTIR" } });
    const dialogo = await abrirDialogo();
    fireEvent.click(dialogo.getByRole("button", { name: "Enviar decisión" }));
    await waitFor(() => expect(location.hash).toBe(`#/segunda/${CASO}/proceso`));
    const run = llamadas.find((l) => l.url.endsWith("/run"));
    expect(run?.cuerpo.decision.sustitutiva).toBe("NEGAR");
    expect(run?.cuerpo.decision.ordenes).toMatchObject([{ verbo: "ADVERTIR", destinatario: "la EPS HORIZONTE", conducta: "no vuelva a omitir la entrega" }]);
  });

  it("al pasar de amparar a negar descarta la orden en blanco y no bloquea el envío", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    expect(screen.getByLabelText("Destinatario")).toBeTruthy();
    elegir("Negar");
    escribir("Por qué, en pocas líneas", "No hay vulneración.");
    expect(screen.queryByLabelText("Destinatario")).toBeNull();
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
  });
});

describe("Decisión: plazo y conducta de las órdenes", () => {
  it("explica cómo escribir la conducta y oculta el plazo para ADVERTIR y PREVENIR", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    const orden = within(screen.getByRole("group", { name: "Orden 1" }));
    const conducta = orden.getByLabelText("Qué debe hacer");
    expect(conducta.getAttribute("placeholder")).toBe("autorice y entregue el medicamento prescrito sin dilaciones");
    expect(orden.getByText(/subjuntivo y minúscula inicial/)).toBeTruthy();
    expect((orden.getByLabelText("Mismo término de la orden anterior") as HTMLInputElement).disabled).toBe(true);
    escribir("Plazo", "");
    for (const verbo of ["ADVERTIR", "PREVENIR"]) {
      fireEvent.change(orden.getByLabelText("Verbo"), { target: { value: verbo } });
      expect(orden.queryByLabelText("Plazo")).toBeNull();
      expect(orden.queryByLabelText("Unidad")).toBeNull();
      expect(orden.getByText(new RegExp(`${verbo} no lleva plazo`))).toBeTruthy();
    }
  });

  it("si se quita la orden que presta el plazo deja desmarcar «Mismo término»", async () => {
    servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    escribir("Por qué, en pocas líneas", "Se omitió la orden médica.");
    fireEvent.click(screen.getByRole("button", { name: "Agregar orden" }));
    const primera = within(screen.getByRole("group", { name: "Orden 1" }));
    const segunda = within(screen.getByRole("group", { name: "Orden 2" }));
    fireEvent.input(segunda.getByLabelText("Destinatario"), { target: { value: "la EPS" } });
    fireEvent.input(segunda.getByLabelText("Qué debe hacer"), { target: { value: "informe" } });
    const mismo = segunda.getByLabelText("Mismo término de la orden anterior") as HTMLInputElement;
    expect(mismo.disabled).toBe(false);
    fireEvent.click(mismo);
    fireEvent.click(primera.getByRole("button", { name: "Quitar orden" }));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    await waitFor(() => expect(mismo.getAttribute("aria-invalid")).toBe("true"));
    expect(mismo.disabled).toBe(false);
    fireEvent.click(mismo);
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
  });
});

describe("Decisión: normalización del texto", () => {
  it("envía eje, notas, numerales libres y conductas sin ▎ ni saltos de línea", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    elegir("Amparar");
    escribir("Por qué, en pocas líneas", "  Primera\n\n  segunda \u258E línea ");
    escribir("Nota del reparo R1", "\u258E nota\n larga ");
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "autorice\n y entregue\u258E el medicamento ");
    fireEvent.click(screen.getByRole("button", { name: "Agregar un numeral de texto libre" }));
    escribir("Numeral libre 1", "\u258E OTRO\n numeral ");
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    const dialogo = await abrirDialogo();
    fireEvent.click(dialogo.getByRole("button", { name: "Enviar decisión" }));
    await waitFor(() => expect(location.hash).toBe(`#/segunda/${CASO}/proceso`));
    const decision = llamadas.find((l) => l.url.endsWith("/run"))?.cuerpo.decision;
    expect(decision.eje).toBe("Primera segunda línea");
    expect(decision.por_reparo[0].nota).toBe("nota larga");
    expect(decision.ordenes[0].conducta).toBe("autorice y entregue el medicamento");
    expect(decision.numerales_libres).toEqual(["OTRO numeral"]);
    expect(decision.fecha_fallo).toBeNull();
  });
});

describe("Decisión: vista previa fallida", () => {
  it("no muestra el encabezado ni los avisos de una respuesta anterior si la última petición falló", async () => {
    let falla = false;
    const llamadas = servidor({
      vista: (c) => {
        if (falla) return json({ detail: "Servidor caído" }, 500);
        return { ...numeralesDe(c), advertencias: [{ campo: "decision", mensaje: "Aviso viejo." }] };
      },
    });
    await montar();
    elegir("Confirmar");
    escribir("Por qué, en pocas líneas", "Se confirma.");
    expect(await screen.findByText("Aviso viejo.")).toBeTruthy();
    await waitFor(() => expect(ultimaVista(llamadas)?.eje).toBe("Se confirma."));
    falla = true;
    escribir("Por qué, en pocas líneas", "Se confirma otra vez.");
    expect(await screen.findByText(/No se pudo actualizar la vista previa/)).toBeTruthy();
    expect(screen.queryByText("Aviso viejo.")).toBeNull();
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    const dialogo = await abrirDialogo();
    expect(dialogo.getByText("No se pudo calcular el encabezado ni la fecha efectiva.")).toBeTruthy();
    expect(dialogo.queryByText(/Encabezado:/)).toBeNull();
  });

  it("con la vista previa caída no sigue exigiendo lo que faltaba en la última vista buena", async () => {
    let falla = false;
    const faltantes = [
      { campo: "sustitutiva", mensaje: "Falta la decisión sustitutiva (AMPARAR, NEGAR, ...)." },
      { campo: "eje", mensaje: "Falta el eje: 2 a 5 líneas con el porqué de la decisión." },
    ];
    const llamadas = servidor({ vista: (c) => (falla ? json({ detail: "Servidor caído" }, 502) : { ...numeralesDe(c), faltantes }) });
    await montar();
    elegir("Revocar");
    await waitFor(() => expect(ultimaVista(llamadas)?.resultado).toBe("REVOCAR"));
    await waitFor(() => expect(estadoBarra()).toContain("Para enviar falta: la decisión sustitutiva, el porqué"));
    falla = true;
    elegir("Amparar");
    escribir("Por qué, en pocas líneas", "El a quo omitió la orden médica.");
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "autorice el medicamento");
    expect(await screen.findByText(/No se pudo actualizar la vista previa/)).toBeTruthy();
    await waitFor(() => expect(estadoBarra()).toBe("Listo para enviar."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    expect(await screen.findByRole("heading", { name: "¿Enviar la decisión?" })).toBeTruthy();
    expect(screen.queryByText("Revise la decisión antes de enviarla")).toBeNull();
  });
});

describe("Decisión: la compuerta del servidor y la vista previa tardía", () => {
  const RECHAZADA = "Su decisión no se aplicó: corrija los campos marcados y vuelva a enviarla.";

  async function llenar() {
    elegir("Revocar");
    elegir("Amparar");
    escribir("Por qué, en pocas líneas", "El a quo omitió la orden médica.");
    escribir("Destinatario", "la EPS HORIZONTE");
    escribir("Qué debe hacer", "autorice el medicamento");
  }

  it("un 422 de la compuerta muestra los motivos en el formulario, no navega y desaparece al corregir", async () => {
    const mensaje = "Falta el eje: 2 a 5 líneas con el porqué de la decisión.";
    servidor({
      run: () => json({ detail: { mensaje: `Su decisión no se aplicó: ${mensaje}`, errores: [{ campo: "eje", mensaje }] } }, 422),
    });
    await montar();
    await llenar();
    const dialogo = await abrirDialogo();
    fireEvent.click(dialogo.getByRole("button", { name: "Enviar decisión" }));
    const aviso = (await screen.findByText("No se pudo enviar la decisión")).closest("[role=alert]") as HTMLElement;
    expect(aviso.textContent).toContain(RECHAZADA);
    expect(location.hash).toBe("");
    expect(document.getElementById("dec-eje-error")?.textContent).toContain("Falta el eje");
    expect(estadoBarra()).toBe("Para enviar falta: el porqué.");
    expect(screen.queryByRole("link", { name: "Ver el proceso" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "¿Enviar la decisión?" })).toBeNull();

    escribir("Por qué, en pocas líneas", "El a quo omitió la orden médica y la urgencia.");
    await waitFor(() => expect(document.getElementById("dec-eje-error")).toBeNull());
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
  });

  it("un 422 sin errores por campo sigue mostrando el texto del servidor", async () => {
    servidor({ run: () => json({ detail: "Falta la decisión." }, 422) });
    await montar();
    await llenar();
    const dialogo = await abrirDialogo();
    fireEvent.click(dialogo.getByRole("button", { name: "Enviar decisión" }));
    expect(await screen.findByText("Falta la decisión.")).toBeTruthy();
    expect(screen.queryByText(RECHAZADA)).toBeNull();
  });

  it("si la vista previa llega con faltantes con el diálogo abierto, el diálogo se cierra y no se envía", async () => {
    let entregar: (r: DecisionVistaRespuesta) => void = () => {};
    let ultimo: any = null;
    const llamadas = servidor({
      vista: (c) => {
        ultimo = c;
        return new Promise<Response>((ok) => {
          entregar = (r) => ok(json(r));
        });
      },
    });
    await montar();
    await llenar();
    await waitFor(() => expect(ultimaVista(llamadas)?.ordenes?.[0]?.conducta).toBe("autorice el medicamento"));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    expect(await screen.findByRole("heading", { name: "¿Enviar la decisión?" })).toBeTruthy();
    expect(screen.getByText("Calculando el encabezado y la fecha…")).toBeTruthy();

    const motivo = "fecha_fallo no es una fecha ISO válida: '20266-11-17'.";
    entregar({ ...numeralesDe(ultimo), faltantes: [{ campo: "fecha_fallo", mensaje: motivo }], errores: [motivo] });
    await waitFor(() => expect(screen.queryByRole("heading", { name: "¿Enviar la decisión?" })).toBeNull());
    expect((await screen.findAllByText(motivo)).length).toBeGreaterThan(0);
    expect(screen.getByText("Revise la decisión antes de enviarla")).toBeTruthy();
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
  });

  it("con la vista previa caída y un plazo de 10000000 no abre el diálogo", async () => {
    const llamadas = servidor({ vista: () => json({ detail: "Servidor caído" }, 500) });
    await montar();
    await llenar();
    escribir("Plazo", "10000000");
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    const error = await waitFor(() => {
      const el = document.querySelector('[id^="dec-orden-"][id$="-plazo-error"]');
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    expect(error.textContent).toBe("El plazo de la orden 1 no puede superar 999.999.");
    expect(screen.queryByRole("heading", { name: "¿Enviar la decisión?" })).toBeNull();
    expect(estadoBarra()).toContain("Para enviar falta: el plazo de cada orden");
    expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(false);
  });
});

describe("Decisión: RESUELVE ampliado (#253)", () => {
  const conPartes = {
    ok: true,
    estado: "esperando_decision",
    payload: { ...payload, accionadas: ["Fuente Beta S.A.", "Operador Alfa S.A."], vinculadas: ["Entidad Delta"] },
    salidas: [],
    resumen: {},
    error: null,
    job_activo: null,
    proveedor_llm: "fake",
  };
  const NUEVOS = ["alcance", "frente_a", "pronunciamientos", "confirmacion"];
  const ultimaVista = (llamadas: Llamada[]) => vistas(llamadas).at(-1)?.cuerpo;
  const casilla = (nombre: string, dentro?: HTMLElement) => (dentro ? within(dentro) : screen).getByRole("checkbox", { name: nombre });

  it("el alcance, la confirmación y «frente a» no aparecen sin resultado ni con «Confirmar»", async () => {
    servidor({ estado: conPartes });
    await montar();
    for (const resultado of ["Confirmar", null]) {
      if (resultado) elegir(resultado);
      expect(screen.queryByRole("radiogroup", { name: "Alcance" })).toBeNull();
      expect(screen.queryByRole("heading", { name: "Lo que se confirma del a quo" })).toBeNull();
      expect(screen.queryByText("Frente a (opcional)")).toBeNull();
    }
    elegir("Revocar");
    expect(screen.getByRole("radiogroup", { name: "Alcance" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Lo que se confirma del a quo" })).toBeTruthy();
    expect(screen.queryByText("Frente a (opcional)")).toBeNull();
    elegir("Negar");
    expect(screen.getByText("Frente a (opcional)")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Agregar otro pronunciamiento" })).toBeTruthy();
  });

  it("una decisión sin usar nada de esto viaja a la vista previa sin los campos nuevos", async () => {
    const llamadas = servidor({ estado: conPartes });
    await montar();
    elegir("Revocar");
    elegir("Negar");
    await waitFor(() => expect(Object.keys(ultimaVista(llamadas) ?? {})).toContain("sustitutiva"));
    for (const campo of NUEVOS) expect(ultimaVista(llamadas)).not.toHaveProperty(campo);
  });

  it("el alcance parcial pide el «en cuanto» y viaja limpio a la vista previa", async () => {
    const llamadas = servidor({ estado: conPartes });
    await montar();
    elegir("Revocar");
    elegir("Negar");
    elegir("Solo un numeral o aspecto");
    escribir("Numeral o numerales de la sentencia", " primero ");
    escribir("Exclusivamente en cuanto…", "declaró  la cosa juzgada");
    escribir("Por qué, en pocas líneas", "El Despacho no encuentra cosa juzgada.");
    await waitFor(() => expect(ultimaVista(llamadas)?.alcance).toEqual({ tipo: "PARCIAL", numeral: "primero", en_cuanto: "declaró la cosa juzgada" }));
    escribir("Exclusivamente en cuanto…", "");
    expect(estadoBarra()).toContain("Para enviar falta: ");
    expect(estadoBarra()).toContain("en cuanto a qué se revoca o modifica");
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    expect(await screen.findByText(/Con un alcance parcial, complete «en cuanto…»/, { selector: ".dec-error" })).toBeTruthy();
    await waitFor(() => expect(document.activeElement?.id).toBe("dec-alcance-cuanto"));
    elegir("Toda la sentencia");
    await waitFor(() => expect(ultimaVista(llamadas)).not.toHaveProperty("alcance"));
    expect(estadoBarra()).not.toContain("en cuanto");
  });

  it("«frente a» ofrece las partes del caso con su rol, deja corregir cómo se nombran y admite otra entidad", async () => {
    const llamadas = servidor({ estado: conPartes });
    await montar();
    elegir("Revocar");
    elegir("Negar");
    const grupo = screen.getByText("Frente a (opcional)").closest("fieldset") as HTMLElement;
    expect(within(grupo).getAllByRole("checkbox").map((c) => c.closest("label")?.textContent)).toEqual(["Fuente Beta S.A.", "Operador Alfa S.A.", "Entidad Delta"]);
    expect(within(grupo).getAllByText("Accionada")).toHaveLength(2);
    expect(within(grupo).getAllByText("Vinculada")).toHaveLength(1);
    fireEvent.click(casilla("Fuente Beta S.A.", grupo));
    fireEvent.click(casilla("Operador Alfa S.A.", grupo));
    fireEvent.input(within(grupo).getByLabelText("Cómo se nombra «Fuente Beta S.A.» en el RESUELVE"), { target: { value: "la Fuente Beta S.A." } });
    fireEvent.input(within(grupo).getByLabelText(/Otra entidad/), { target: { value: " la EPS  Épsilon " } });
    fireEvent.click(within(grupo).getByRole("button", { name: "Agregar entidad" }));
    expect(within(grupo).getByText("No figura entre las partes del caso")).toBeTruthy();
    await waitFor(() => expect(ultimaVista(llamadas)?.frente_a).toEqual(["la Fuente Beta S.A.", "Operador Alfa S.A.", "la EPS Épsilon"]));
    fireEvent.click(casilla("Operador Alfa S.A.", grupo));
    await waitFor(() => expect(ultimaVista(llamadas)?.frente_a).toEqual(["la Fuente Beta S.A.", "la EPS Épsilon"]));
  });

  it("sin las partes del caso (un caso anterior) «frente a» sigue funcionando con «Otra entidad»", async () => {
    const llamadas = servidor();
    await montar();
    elegir("Revocar");
    elegir("Negar");
    const grupo = screen.getByText("Frente a (opcional)").closest("fieldset") as HTMLElement;
    expect(within(grupo).getByText(/No se recibieron las partes del caso/)).toBeTruthy();
    fireEvent.input(within(grupo).getByLabelText(/Otra entidad/), { target: { value: "Operador Alfa S.A." } });
    fireEvent.keyDown(within(grupo).getByLabelText(/Otra entidad/), { key: "Enter" });
    await waitFor(() => expect(ultimaVista(llamadas)?.frente_a).toEqual(["Operador Alfa S.A."]));
  });

  it("otros pronunciamientos: cada uno con su sentido y sus entidades, y se pueden quitar", async () => {
    const llamadas = servidor({ estado: conPartes });
    await montar();
    elegir("Revocar");
    elegir("Negar");
    fireEvent.click(screen.getByRole("button", { name: "Agregar otro pronunciamiento" }));
    fireEvent.click(screen.getByRole("button", { name: "Agregar otro pronunciamiento" }));
    const uno = screen.getByRole("group", { name: "Otro pronunciamiento 1" });
    const dos = screen.getByRole("group", { name: "Otro pronunciamiento 2" });
    fireEvent.click(casilla("Operador Alfa S.A.", uno));
    fireEvent.change(within(dos).getByLabelText("Qué decide"), { target: { value: "IMPROCEDENTE" } });
    fireEvent.click(casilla("Entidad Delta", dos));
    await waitFor(() =>
      expect(ultimaVista(llamadas)?.pronunciamientos).toEqual([
        { sentido: "NEGAR", frente_a: ["Operador Alfa S.A."] },
        { sentido: "IMPROCEDENTE", frente_a: ["Entidad Delta"] },
      ]),
    );
    fireEvent.click(within(uno).getByRole("button", { name: "Quitar pronunciamiento" }));
    await waitFor(() => expect(ultimaVista(llamadas)?.pronunciamientos).toEqual([{ sentido: "IMPROCEDENTE", frente_a: ["Entidad Delta"] }]));
    expect(screen.queryByRole("group", { name: "Otro pronunciamiento 2" })).toBeNull();
  });

  it("un pronunciamiento que ampara abre los derechos y las órdenes aunque la sustitutiva sea otra", async () => {
    servidor({ estado: conPartes });
    await montar();
    elegir("Revocar");
    elegir("Declarar improcedente");
    expect(screen.queryByRole("heading", { name: "Derechos invocados" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Agregar otro pronunciamiento" }));
    expect(screen.getByRole("heading", { name: "Derechos invocados" })).toBeTruthy();
    const sentido = () => within(screen.getByRole("group", { name: "Otro pronunciamiento 1" })).getByLabelText("Qué decide");
    fireEvent.change(sentido(), { target: { value: "IMPROCEDENTE" } });
    expect(screen.queryByRole("heading", { name: "Derechos invocados" })).toBeNull();
    fireEvent.change(sentido(), { target: { value: "AMPARAR" } });
    expect(screen.getByRole("heading", { name: "Derechos invocados" })).toBeTruthy();
    elegir("Confirmar");
    expect(screen.queryByRole("heading", { name: "Derechos invocados" })).toBeNull();
    expect(screen.queryByText("Otros pronunciamientos")).toBeNull();
  });

  it("confirmación: «en lo demás», puntos y atajos por cada vinculada", async () => {
    const llamadas = servidor({ estado: conPartes });
    await montar();
    elegir("Modificar");
    fireEvent.click(screen.getByRole("checkbox", { name: "Confirmar en lo demás" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Desvinculación de Entidad Delta" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Desvinculación de Entidad Delta" }));
    escribir("Puntos concretos que se confirman", "la desvinculación de Entidad Delta\nla abstención de imponer sanciones");
    await waitFor(() =>
      expect(ultimaVista(llamadas)?.confirmacion).toEqual({ en_lo_demas: true, puntos: ["la desvinculación de Entidad Delta", "la abstención de imponer sanciones"] }),
    );
    expect(screen.getByLabelText("Puntos concretos que se confirman")).toHaveProperty("value", "la desvinculación de Entidad Delta\nla abstención de imponer sanciones");
    expect(screen.queryByRole("button", { name: /Desvinculación de Fuente/ })).toBeNull();
  });

  it("un borrador guardado antes de estos campos se abre completo y no los envía", async () => {
    const llamadas = servidor({ estado: conPartes });
    const { alcance, numeral, enCuanto, frente, pronunciamientos, confirmaResto, puntos, ...antiguo } = formularioInicial(payload, "Juez Demo");
    void [alcance, numeral, enCuanto, frente, pronunciamientos, confirmaResto, puntos];
    sessionStorage.setItem(
      `judicabot:decision:${CASO}`,
      JSON.stringify({ previo: payload.previo_sha256, punto: payload.punto_decision, anterior: false, formulario: { ...antiguo, resultado: "REVOCAR", sustitutiva: "NEGAR", eje: "Lo que escribió antes." } }),
    );
    await montar();
    expect((screen.getByLabelText("Por qué, en pocas líneas") as HTMLTextAreaElement).value).toBe("Lo que escribió antes.");
    expect(screen.getByRole("radiogroup", { name: "Alcance" })).toBeTruthy();
    await waitFor(() => expect(ultimaVista(llamadas)?.resultado).toBe("REVOCAR"));
    for (const campo of NUEVOS) expect(ultimaVista(llamadas)).not.toHaveProperty(campo);
  });

  it("al enviar, la decisión lleva los campos nuevos y el diálogo dice que es parcial", async () => {
    const llamadas = servidor({
      estado: conPartes,
      vista: (cuerpo) => ({ ...numeralesDe(cuerpo), encabezado: cuerpo.alcance ? "REVOCA PARCIALMENTE" : encabezadoFalso(cuerpo) }),
    });
    await montar();
    elegir("Revocar");
    elegir("Negar");
    elegir("Solo un numeral o aspecto");
    escribir("Exclusivamente en cuanto…", "declaró la cosa juzgada");
    escribir("Por qué, en pocas líneas", "El Despacho no encuentra cosa juzgada.");
    fireEvent.click(screen.getByRole("checkbox", { name: "Operador Alfa S.A." }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Confirmar en lo demás" }));
    await waitFor(() => expect(estadoBarra()).toContain("Listo para enviar."));
    fireEvent.click(screen.getByRole("button", { name: "Enviar decisión y redactar" }));
    const dialogo = await screen.findByRole("dialog", { name: "¿Enviar la decisión?" });
    expect(within(dialogo).getByText("Resultado: REVOCAR (parcial)")).toBeTruthy();
    expect(await within(dialogo).findByText("REVOCA PARCIALMENTE")).toBeTruthy();
    fireEvent.click(within(dialogo).getByRole("button", { name: "Enviar decisión" }));
    await waitFor(() => expect(llamadas.some((l) => l.url.endsWith("/run"))).toBe(true));
    const decision = llamadas.find((l) => l.url.endsWith("/run"))?.cuerpo.decision;
    expect(decision).toMatchObject({
      resultado: "REVOCAR",
      alcance: { tipo: "PARCIAL", numeral: "", en_cuanto: "declaró la cosa juzgada" },
      frente_a: ["Operador Alfa S.A."],
      confirmacion: { en_lo_demas: true, puntos: [] },
      previo_sha256: payload.previo_sha256,
      punto_decision: payload.punto_decision,
    });
    expect(decision).not.toHaveProperty("pronunciamientos");
  });
});
