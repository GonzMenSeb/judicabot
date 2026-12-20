import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EstadoServidor } from "../../api/contrato";
import { estadoServidor, toasts } from "../../estado";
import Documentos from "./index";
import { cambiosAuto, encabezadoDeAgencia, erroresAuto, vistaAgencia } from "./revision";
import type { DatosAuto, DocResumen, EstadoCaso, ResumenIngesta } from "./tipos";

const AGENTE = "LUCRECIA AGENTE PRUEBA";
const TITULAR = "VALERIA TITULAR PRUEBA";

const AUTO: DatosAuto = { fecha: "2026-10-22", fecha_reparto: "2026-10-21", accionante: AGENTE, accionada: "FUENTE BETA S.A.", firmante: null, cargo_firmante: null };
const GUARDADA: DatosAuto = { ...AUTO, accionante: TITULAR, agente_oficioso: AGENTE, agente_oficioso_genero: "f" };

describe("la agencia oficiosa en los datos del auto", () => {
  it("sin agencia no cambia nada: ni se envía ni se pide", () => {
    expect(vistaAgencia(AUTO, {})).toEqual({ activa: false, agente: "", genero: "", titular: "" });
    expect(cambiosAuto(AUTO, {})).toEqual({});
    expect(cambiosAuto(AUTO, { accionante: "OTRA PERSONA" })).toEqual({ accionante: "OTRA PERSONA" });
    expect(erroresAuto(AUTO, {})).toEqual({});
  });

  it("marcar la casilla sin elegir a nadie no guarda nada pero impide guardar con un motivo", () => {
    const edicion = { agencia: true };
    expect(cambiosAuto(AUTO, edicion)).toEqual({});
    expect(erroresAuto(AUTO, edicion)).toEqual({ agente_oficioso: "Elija quién actúa como agente oficioso, o desmarque «Agencia oficiosa»." });
  });

  it("la titular no se propone: hay que elegirla aunque el accionante leído ya sea ella", () => {
    const edicion = { agencia: true, agente_oficioso: AGENTE, agente_oficioso_genero: "f" };
    expect(erroresAuto({ ...AUTO, accionante: TITULAR }, edicion)).toEqual({ accionante: "Elija la titular de los derechos: es a quien se ampara." });
  });

  it("agente y titular distintos y con calidad se envían juntos, con la titular como accionante", () => {
    const edicion = { agencia: true, agente_oficioso: AGENTE, agente_oficioso_genero: "f", titular: TITULAR };
    expect(erroresAuto(AUTO, edicion)).toEqual({});
    expect(cambiosAuto(AUTO, edicion)).toEqual({ agente_oficioso: AGENTE, agente_oficioso_genero: "f", accionante: TITULAR });
  });

  it("la titular que ya era el accionante leído se envía igual: el servidor la exige explícita", () => {
    const edicion = { agencia: true, agente_oficioso: AGENTE, agente_oficioso_genero: "m", titular: TITULAR };
    expect(cambiosAuto({ ...AUTO, accionante: TITULAR }, edicion)).toEqual({ agente_oficioso: AGENTE, agente_oficioso_genero: "m", accionante: TITULAR });
  });

  it("la misma persona en los dos campos, aunque cambien tildes, mayúsculas o espacios, no se acepta", () => {
    const edicion = { agencia: true, agente_oficioso: "  lucrecia  agente prueba ", agente_oficioso_genero: "f", titular: AGENTE };
    expect(erroresAuto(AUTO, edicion)).toEqual({ agente_oficioso: "El agente oficioso y la titular de los derechos deben ser personas distintas." });
  });

  it("sin calidad no se acepta", () => {
    expect(erroresAuto(AUTO, { agencia: true, agente_oficioso: AGENTE, titular: TITULAR })).toEqual({ agente_oficioso_genero: "Indique si es agente oficiosa o agente oficioso." });
  });

  it("lo guardado se ve tal cual y sin tocarlo no hay cambios; desmarcar la agencia envía el borrado", () => {
    expect(vistaAgencia(GUARDADA, {})).toEqual({ activa: true, agente: AGENTE, genero: "f", titular: TITULAR });
    expect(cambiosAuto(GUARDADA, {})).toEqual({});
    expect(erroresAuto(GUARDADA, {})).toEqual({});
    expect(cambiosAuto(GUARDADA, { agencia: false })).toEqual({ agente_oficioso: null, agente_oficioso_genero: null });
  });

  it("cambiar solo la calidad o la titular de una agencia guardada envía la titular con él", () => {
    expect(cambiosAuto(GUARDADA, { agente_oficioso_genero: "m" })).toEqual({ agente_oficioso_genero: "m", accionante: TITULAR });
    expect(cambiosAuto(GUARDADA, { titular: "OTRA TITULAR PRUEBA" })).toEqual({ accionante: "OTRA TITULAR PRUEBA" });
  });

  it("el encabezado de la vista previa sigue la calidad elegida", () => {
    expect(encabezadoDeAgencia({ activa: true, agente: AGENTE, genero: "f", titular: TITULAR })).toBe(`${AGENTE}, COMO AGENTE OFICIOSA DE ${TITULAR}`);
    expect(encabezadoDeAgencia({ activa: true, agente: AGENTE, genero: "m", titular: TITULAR })).toBe(`${AGENTE}, COMO AGENTE OFICIOSO DE ${TITULAR}`);
    expect(encabezadoDeAgencia({ activa: true, agente: AGENTE, genero: "", titular: TITULAR })).toBeNull();
  });
});

interface Llamada {
  metodo: string;
  ruta: string;
  cuerpo: unknown;
}
type Salida = { estado: number; cuerpo: unknown };

function instalar(rutas: Record<string, (cuerpo: unknown) => Salida>) {
  const llamadas: Llamada[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (ruta: string, init?: RequestInit) => {
      const metodo = init?.method ?? "GET";
      const cuerpo = init?.body ? JSON.parse(String(init.body)) : undefined;
      llamadas.push({ metodo, ruta, cuerpo });
      const manejador = rutas[`${metodo} ${ruta.split("?")[0]}`];
      const salida = manejador ? manejador(cuerpo) : { estado: 404, cuerpo: { detail: `sin ruta ${metodo} ${ruta}` } };
      return { ok: salida.estado < 400, status: salida.estado, json: async () => salida.cuerpo };
    }),
  );
  return llamadas;
}

const ok = (cuerpo: unknown): Salida => ({ estado: 200, cuerpo });

const doc = (n: number, rol: DocResumen["rol"]): DocResumen => ({
  doc_id: `d${n}`,
  ruta: `01PrimeraInstancia/C01Principal/00${n}.pdf`,
  nombre: `00${n}.pdf`,
  rol,
  rol_origen: "contenido",
  evidencia: "x",
  paginas: 2,
  paginas_sin_texto: 0,
  ruido: false,
  ajeno: false,
  revisar: false,
  jev_rol: null,
  jev_confianza: null,
  jev_umbral: null,
});

const alertaDeVarios = `d1 001.pdf: hay varios accionantes (${AGENTE}; ${TITULAR}), posible agencia oficiosa; se usó el primero (${AGENTE}). Si una de ellas actúa como agente oficiosa de otra, indíquelo en «Agencia oficiosa» (Datos del auto) en vez de escribirla en «Accionante».`;

function ingesta(auto: DatosAuto, accionantes: string[] | null = [AGENTE, TITULAR], alertas: string[] = [alertaDeVarios]): ResumenIngesta {
  const documentos = [doc(1, "escrito_tutela"), doc(2, "fallo_a_quo"), doc(3, "impugnacion")];
  return {
    n_documentos: 3,
    documentos,
    faltantes: [],
    esperados_faltantes: [],
    alertas,
    docs_ajenos: [],
    docs_revisar: [],
    auto,
    ...(accionantes ? { metadatos: { accionantes } } : {}),
  };
}

const estadoDe = (res: ResumenIngesta): EstadoCaso => ({ ok: true, estado: "revision", salidas: [], resumen: res, error: null, job_activo: null });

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

function base(estado: EstadoCaso, extra: Record<string, (cuerpo: unknown) => Salida> = {}) {
  return instalar({
    "GET /api/casos/c1/estado": () => ok(estado),
    "GET /api/casos/c1/resumen": () =>
      ok({ id: "c1", nombre: "Caso de prueba", radicado: "05001408803320270000100", accionante: null, accionadas: [], juzgado_a_quo: "Juzgado 33", estado: "revision", etapa: 0, siguiente_paso: "", n_insumos: 3, n_alertas: 0, job_activo: null, actualizado: "2026-11-03T10:00:00Z" }),
    "GET /api/estado-servidor": () => ok(servidor),
    ...extra,
  });
}

beforeEach(() => {
  location.hash = "#/segunda/c1/documentos";
  estadoServidor.value = servidor;
  toasts.value = [];
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-18T12:00:00-05:00"));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const grupo = () => screen.findByRole("group", { name: "Agencia oficiosa" });
const campo = (nombre: string) => screen.getByLabelText<HTMLSelectElement | HTMLInputElement>(nombre);

describe("Documentos: la agencia oficiosa", () => {
  it("mientras no se confirme, la alerta se queda y el aviso del control dice a nombre de quién saldría el amparo", async () => {
    base(estadoDe(ingesta(AUTO)));
    render(<Documentos caso="c1" />);
    const g = await grupo();
    expect(screen.getByText(/posible agencia oficiosa/)).toBeTruthy();
    expect(within(g).getByText(new RegExp(`el amparo saldrá a nombre de ${AGENTE}`))).toBeTruthy();
    expect(within(g).getByRole<HTMLInputElement>("checkbox").checked).toBe(false);
    expect(screen.queryByLabelText(/Agente oficioso \(quien actúa/)).toBeNull();
    expect(campo("Accionante").value).toBe(AGENTE);
  });

  it("al marcar la casilla se eligen agente, calidad y titular entre los accionantes leídos y el Accionante deja de editarse aparte", async () => {
    const llamadas = base(estadoDe(ingesta(AUTO)), {
      "PUT /api/casos/c1/revision": () => ok(estadoDe(ingesta(GUARDADA, [AGENTE, TITULAR], []))),
      "POST /api/casos/c1/run": () => ok({ job_id: "j1" }),
    });
    render(<Documentos caso="c1" />);
    const g = await grupo();
    fireEvent.click(within(g).getByRole("checkbox"));
    expect(screen.queryByLabelText("Accionante")).toBeNull();
    const agente = campo("Agente oficioso (quien actúa por otra persona)") as HTMLSelectElement;
    const titular = campo("Titular de los derechos (a quien se ampara)") as HTMLSelectElement;
    expect([...agente.options].map((o) => o.textContent)).toEqual(["Elija una persona", AGENTE, TITULAR]);
    expect(titular.value).toBe("");

    expect(screen.getAllByText("Elija quién actúa como agente oficioso, o desmarque «Agencia oficiosa».").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Iniciar redacción" }));
    await waitFor(() => expect(screen.getAllByText("Elija quién actúa como agente oficioso, o desmarque «Agencia oficiosa».")).toHaveLength(2));
    expect(llamadas.some((l) => l.metodo === "PUT" || l.metodo === "POST")).toBe(false);

    fireEvent.change(agente, { target: { value: AGENTE } });
    expect(screen.getAllByText("Elija la titular de los derechos: es a quien se ampara.").length).toBeGreaterThan(0);
    fireEvent.change(titular, { target: { value: TITULAR } });
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "agente oficiosa" }).checked).toBe(false);
    expect(screen.getAllByText("Indique si es agente oficiosa o agente oficioso.").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("radio", { name: "agente oficiosa" }));
    expect(screen.getByText(new RegExp(`El encabezado dirá «${AGENTE}, COMO AGENTE OFICIOSA DE ${TITULAR}»`))).toBeTruthy();
    expect(screen.getByText(new RegExp(`serán de ${TITULAR}`))).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ auto: { agente_oficioso: AGENTE, agente_oficioso_genero: "f", accionante: TITULAR } }));
    await waitFor(() => expect(screen.queryByText(/posible agencia oficiosa/)).toBeNull());
    expect(campo("Titular de los derechos (a quien se ampara)").value).toBe(TITULAR);
    expect(campo("Agente oficioso (quien actúa por otra persona)").value).toBe(AGENTE);
  });

  it("la misma persona como agente y titular se rechaza antes de enviar", async () => {
    const llamadas = base(estadoDe(ingesta(AUTO)));
    render(<Documentos caso="c1" />);
    fireEvent.click(within(await grupo()).getByRole("checkbox"));
    fireEvent.change(campo("Agente oficioso (quien actúa por otra persona)"), { target: { value: AGENTE } });
    fireEvent.change(campo("Titular de los derechos (a quien se ampara)"), { target: { value: AGENTE } });
    fireEvent.click(screen.getByRole("radio", { name: "agente oficioso" }));
    expect(screen.getByText("El agente oficioso y la titular de los derechos deben ser personas distintas.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
  });

  it("con una agencia ya confirmada se ve y se puede quitar", async () => {
    const llamadas = base(estadoDe(ingesta(GUARDADA, [AGENTE, TITULAR], [])), { "PUT /api/casos/c1/revision": () => ok(estadoDe(ingesta({ ...AUTO, accionante: TITULAR }, [AGENTE, TITULAR], []))) });
    render(<Documentos caso="c1" />);
    const g = await grupo();
    expect(within(g).getByRole<HTMLInputElement>("checkbox").checked).toBe(true);
    expect(campo("Agente oficioso (quien actúa por otra persona)").value).toBe(AGENTE);
    expect(campo("Titular de los derechos (a quien se ampara)").value).toBe(TITULAR);
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "agente oficiosa" }).checked).toBe(true);
    fireEvent.click(within(g).getByRole("checkbox"));
    expect(screen.getByLabelText("Accionante")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ auto: { agente_oficioso: null, agente_oficioso_genero: null } }));
  });

  it("con un solo accionante leído (la agencia la dice el escrito) la titular se escribe y no hay lista", async () => {
    const llamadas = base(estadoDe(ingesta(AUTO, null, [])), { "PUT /api/casos/c1/revision": () => ok(estadoDe(ingesta(GUARDADA, null, []))) });
    render(<Documentos caso="c1" />);
    fireEvent.click(within(await grupo()).getByRole("checkbox"));
    const agente = campo("Agente oficioso (quien actúa por otra persona)");
    expect(agente.tagName).toBe("INPUT");
    fireEvent.input(agente, { target: { value: AGENTE } });
    fireEvent.input(campo("Titular de los derechos (a quien se ampara)"), { target: { value: TITULAR } });
    fireEvent.click(screen.getByRole("radio", { name: "agente oficiosa" }));
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ auto: { agente_oficioso: AGENTE, agente_oficioso_genero: "f", accionante: TITULAR } }));
  });

  it("si el servidor rechaza la agencia, el motivo aparece junto a su campo", async () => {
    base(estadoDe(ingesta(AUTO)), {
      "PUT /api/casos/c1/revision": () => ({ estado: 422, cuerpo: { detail: { mensaje: "x", errores: [{ campo: "auto.agente_oficioso", mensaje: "El agente oficioso y la titular de los derechos deben ser personas distintas." }] } } }),
    });
    render(<Documentos caso="c1" />);
    fireEvent.click(within(await grupo()).getByRole("checkbox"));
    fireEvent.change(campo("Agente oficioso (quien actúa por otra persona)"), { target: { value: AGENTE } });
    fireEvent.change(campo("Titular de los derechos (a quien se ampara)"), { target: { value: TITULAR } });
    fireEvent.click(screen.getByRole("radio", { name: "agente oficiosa" }));
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(await screen.findByText("No se guardó ningún cambio: corrija la agencia oficiosa marcada en los datos del auto.")).toBeTruthy();
    expect(screen.getAllByText("El agente oficioso y la titular de los derechos deben ser personas distintas.").length).toBeGreaterThan(0);
  });

  it("un caso sin varios accionantes y sin agencia solo ofrece la casilla, sin avisos", async () => {
    base(estadoDe(ingesta(AUTO, null, [])));
    render(<Documentos caso="c1" />);
    const g = await grupo();
    expect(within(g).queryByText(/varios accionantes/)).toBeNull();
    expect(within(g).getByRole<HTMLInputElement>("checkbox").checked).toBe(false);
    expect(campo("Accionante").value).toBe(AGENTE);
  });
});
