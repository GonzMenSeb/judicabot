import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EstadoServidor } from "../../api/contrato";
import { estadoServidor, toasts } from "../../estado";
import Documentos from "./index";
import { documentosSinLectura, piezasSoloDeJev } from "./revision";
import type { DocResumen, EstadoCaso, ResumenIngesta } from "./tipos";

interface Llamada {
  metodo: string;
  ruta: string;
  cuerpo: unknown;
}

type Salida = { estado: number; cuerpo: unknown };

const ok = (cuerpo: unknown): Salida => ({ estado: 200, cuerpo });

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
    jev_rol: null,
    jev_confianza: null,
    jev_umbral: null,
    ...extra,
  };
}

const COMPLETOS = [doc(1, "escrito_tutela"), doc(2, "fallo_a_quo"), doc(3, "impugnacion")];

function ingesta(documentos: DocResumen[], extra: Partial<ResumenIngesta> = {}): ResumenIngesta {
  return {
    n_documentos: documentos.length,
    documentos,
    faltantes: [],
    esperados_faltantes: [],
    alertas: [],
    docs_ajenos: documentos.filter((d) => d.ajeno).map((d) => d.doc_id),
    docs_revisar: documentos.filter((d) => d.revisar).map((d) => d.doc_id),
    auto: { fecha: "2026-10-22", fecha_reparto: "2026-10-21", accionante: "MARTA QUINTERO", accionada: "EPS HORIZONTE", firmante: null, cargo_firmante: null },
    ...extra,
  };
}

const estadoDe = (res: ResumenIngesta): EstadoCaso => ({
  ok: true,
  estado: res.faltantes.length ? "incompleto" : "revision",
  salidas: [],
  resumen: res,
  error: null,
  job_activo: null,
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

function base(estado: EstadoCaso, extra: Record<string, (cuerpo: unknown) => Salida> = {}) {
  return instalar({
    "GET /api/casos/c1/estado": () => ok(estado),
    "GET /api/casos/c1/resumen": () =>
      ok({ id: "c1", nombre: "Quintero c. EPS", radicado: "05001408800920260041200", accionante: null, accionadas: [], juzgado_a_quo: "Juzgado 9", estado: "revision", etapa: 0, siguiente_paso: "", n_insumos: 4, n_alertas: 0, job_activo: null, actualizado: "2026-11-03T10:00:00Z" }),
    "GET /api/estado-servidor": () => ok(servidor),
    ...extra,
  });
}

const filaDe = (nombre: string) => screen.getByLabelText(`Rol de ${nombre}`).closest("li") as HTMLElement;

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

describe("Sugerido por Jev (relleno)", () => {
  const DE_JEV = doc(4, "fallo_a_quo", {
    rol_origen: "jev",
    jev_rol: "fallo_a_quo",
    jev_confianza: 0.93,
    jev_umbral: 0.9,
    evidencia: "El código no halló rasgos del documento; el rol lo propone Jev.",
  });
  const SOLO_JEV = [doc(1, "escrito_tutela"), DE_JEV, doc(3, "impugnacion")];

  it("la fila dice «Sugerido por Jev» con su confianza, y la de un documento clasificado por el código no", async () => {
    base(estadoDe(ingesta([...SOLO_JEV, doc(5, "anexo", { jev_rol: "anexo", jev_confianza: 0.96, jev_umbral: 0.9 })])));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 004.pdf");
    const sugerido = within(filaDe("004.pdf")).getByText(/Sugerido por Jev/);
    expect(sugerido.closest(".docs-jev")?.textContent).toMatch(/Sugerido por Jev · 93\s%\sde confianza/);
    const delCodigo = filaDe("005.pdf").querySelector(".docs-jev")!;
    expect(delCodigo.textContent).toMatch(/Jev\s96\s%\sde confianza/);
    expect(delCodigo.textContent).not.toContain("Sugerido por Jev");
  });

  it("la pieza obligatoria que solo cubre Jev se marca en el panel, con el documento y qué revisar", async () => {
    base(estadoDe(ingesta(SOLO_JEV)));
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Hay piezas obligatorias que solo sugiere Jev")).toBeTruthy();
    const panel = screen.getByText("Hay piezas obligatorias que solo sugiere Jev").closest(".aviso") as HTMLElement;
    expect(panel.textContent).toMatch(/Fallo de primera instancia \(solo la sugiere Jev: 004\.pdf\)/);
    expect(panel.textContent).toMatch(/Escrito de tutela/);
    expect(panel.textContent).not.toMatch(/Escrito de tutela \(solo/);
    expect(panel.textContent).toMatch(/El código no halló rasgos de «Fallo de primera instancia» en esos documentos/);
    expect(screen.queryByText("Están las piezas obligatorias")).toBeNull();
  });

  it("si otro documento del código cubre la misma pieza, el panel no la marca", async () => {
    base(estadoDe(ingesta([...SOLO_JEV, doc(6, "fallo_a_quo")])));
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Están las piezas obligatorias")).toBeTruthy();
    expect(screen.queryByText(/solo la sugiere Jev/)).toBeNull();
  });

  it("confirmar el rol sugerido lo envía al guardar y la pieza deja de figurar como sugerida por Jev", async () => {
    const confirmado = ingesta([doc(1, "escrito_tutela"), { ...DE_JEV, rol_origen: "usuario" }, doc(3, "impugnacion")]);
    const llamadas = base(estadoDe(ingesta(SOLO_JEV)), { "PUT /api/casos/c1/revision": () => ok(estadoDe(confirmado)) });
    render(<Documentos caso="c1" />);

    await screen.findByText("Hay piezas obligatorias que solo sugiere Jev");
    expect(within(filaDe("001.pdf")).queryByRole("checkbox")).toBeNull();
    fireEvent.click(within(filaDe("004.pdf")).getByRole("checkbox", { name: "Confirmar el rol sugerido por Jev" }));
    expect(screen.queryByText(/solo la sugiere Jev/)).toBeNull();
    expect(screen.getByText("Están las piezas obligatorias")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(within(filaDe("004.pdf")).queryByRole("checkbox")).toBeNull());
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ roles: { d4: "fallo_a_quo" } });
    expect(within(filaDe("004.pdf")).queryByText(/Sugerido por Jev/)).toBeNull();
  });

  it("cambiar el rol sugerido por otro también lo saca de las piezas sugeridas por Jev", async () => {
    base(estadoDe(ingesta(SOLO_JEV)));
    render(<Documentos caso="c1" />);

    await screen.findByText("Hay piezas obligatorias que solo sugiere Jev");
    fireEvent.change(screen.getByLabelText("Rol de 004.pdf"), { target: { value: "anexo" } });
    expect(screen.queryByText(/solo la sugiere Jev/)).toBeNull();
    expect(screen.queryByText("Hay piezas obligatorias que solo sugiere Jev")).toBeNull();
  });

  it("piezasSoloDeJev ignora documentos ajenos, ruido o por confirmar", () => {
    const res = ingesta([doc(1, "fallo_a_quo", { rol_origen: "jev", ajeno: true }), doc(2, "impugnacion", { rol_origen: "jev", ruido: true })]);
    expect(piezasSoloDeJev(res)).toEqual({});
    expect(Object.keys(piezasSoloDeJev(ingesta(SOLO_JEV)))).toEqual(["fallo_a_quo"]);
  });
});

describe("Un documento que no se puede leer no es lo mismo que uno que falta", () => {
  const ESCANEADOS = [
    doc(1, "escrito_tutela"),
    doc(5, "otro", { paginas: 5, paginas_sin_texto: 5, evidencia: "Sin texto legible." }),
    doc(6, "otro", { paginas: 2, paginas_sin_texto: 2, evidencia: "Sin texto legible." }),
  ];
  const RES = ingesta(ESCANEADOS, { faltantes: ["fallo_a_quo", "impugnacion"], sin_lectura: ["d5", "d6"] });

  it("el aviso de piezas que faltan nombra los archivos sin texto legible y dice qué hacer", async () => {
    base(estadoDe(RES));
    render(<Documentos caso="c1" />);

    const panel = (await screen.findByText("Faltan piezas obligatorias")).closest(".aviso") as HTMLElement;
    expect(panel.textContent).toMatch(/«005\.pdf» y «006\.pdf» no tienen texto legible \(son imagen o no se pudieron abrir\): pueden ser las piezas que faltan/);
    expect(panel.textContent).toMatch(/asigne el rol a mano en la lista; si no, pida versiones legibles/);
    expect(panel.textContent).toMatch(/requerimiento de abajo ya distingue/);
  });

  it("sin piezas que falten no se menciona a los archivos ilegibles en el aviso", async () => {
    base(estadoDe(ingesta([...COMPLETOS, doc(5, "otro", { paginas: 1, paginas_sin_texto: 1 })], { sin_lectura: ["d5"] })));
    render(<Documentos caso="c1" />);

    expect(await screen.findByText("Están las piezas obligatorias")).toBeTruthy();
    expect(screen.queryByText(/pueden ser las piezas/)).toBeNull();
  });

  it("al asignarle un rol a uno de ellos, deja de listarse como posible pieza", async () => {
    base(estadoDe(RES));
    render(<Documentos caso="c1" />);

    await screen.findByText("Faltan piezas obligatorias");
    fireEvent.change(screen.getByLabelText("Rol de 005.pdf"), { target: { value: "fallo_a_quo" } });
    const panel = screen.getByText("Faltan piezas obligatorias").closest(".aviso") as HTMLElement;
    expect(panel.textContent).toMatch(/«006\.pdf» no tiene texto legible/);
    expect(panel.textContent).not.toContain("005.pdf");
    expect(documentosSinLectura(RES, { d5: "fallo_a_quo" }).map((d) => d.nombre)).toEqual(["006.pdf"]);
  });

  it("la fila marca «Sin texto legible» y, si el archivo no se abrió, dice por qué", async () => {
    const roto = doc(7, "otro", { paginas: 0, paginas_sin_texto: 0, motivo_ilegible: "el archivo está vacío (0 bytes)", evidencia: "Sin texto legible." });
    base(estadoDe(ingesta([...ESCANEADOS, roto], { faltantes: ["fallo_a_quo", "impugnacion"], sin_lectura: ["d5", "d6", "d7"] })));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 007.pdf");
    expect(within(filaDe("005.pdf")).getByText("Sin texto legible")).toBeTruthy();
    expect(within(filaDe("001.pdf")).queryByText("Sin texto legible")).toBeNull();
    const fila = within(filaDe("007.pdf"));
    expect(fila.getByText("No se pudo leer")).toBeTruthy();
    expect(fila.getByText("No se pudo leer: el archivo está vacío (0 bytes)")).toBeTruthy();
    expect(fila.queryByText(/0 páginas/)).toBeNull();
  });
});

describe("Alertas de la lectura", () => {
  it("los avisos del servidor van aparte de los del expediente y dicen a quién avisar", async () => {
    const servidorOcr = "OCR no disponible en el servidor (falta tesseract): las páginas escaneadas no se pueden leer. Avise a quien administra el servidor.";
    base(estadoDe(ingesta(COMPLETOS, { alertas: ["No se pudo leer «x.pdf»: el archivo está vacío (0 bytes). Vuelva a descargarlo."], alertas_servidor: [servidorOcr] })));
    render(<Documentos caso="c1" />);

    const lectura = (await screen.findByText("Alertas de la lectura")).closest(".aviso") as HTMLElement;
    expect(within(lectura).getByText(/No se pudo leer «x\.pdf»/)).toBeTruthy();
    expect(lectura.textContent).not.toContain("OCR no disponible");
    const admin = screen.getByText("Aviso para quien administra el servidor").closest(".aviso") as HTMLElement;
    expect(within(admin).getByText(servidorOcr)).toBeTruthy();
  });

  it("sin avisos del servidor no aparece su bloque", async () => {
    base(estadoDe(ingesta(COMPLETOS, { alertas: ["Una alerta."] })));
    render(<Documentos caso="c1" />);

    await screen.findByText("Alertas de la lectura");
    expect(screen.queryByText("Aviso para quien administra el servidor")).toBeNull();
  });
});

describe("Confirmar un documento degradado por su radicado", () => {
  const CONFIRMAR = { name: "Es de este caso: confirmar" };
  const DEGRADADO = doc(5, "otro", {
    revisar: true,
    rol_si_es_del_caso: "fallo_a_quo",
    evidencia: "Sentencia de otro radicado (05001408800920260099900); hay otra del caso.",
  });
  const RES = ingesta([doc(1, "escrito_tutela"), doc(3, "impugnacion"), DEGRADADO], { faltantes: ["fallo_a_quo"], docs_revisar: ["d5"] });

  it("dice qué rol recupera, y confirmar lo pone en el selector y lo envía al guardar", async () => {
    const guardado = ingesta([...COMPLETOS.slice(0, 1), doc(3, "impugnacion"), doc(5, "fallo_a_quo", { rol_origen: "usuario" })]);
    const llamadas = base(estadoDe(RES), { "PUT /api/casos/c1/revision": () => ok(estadoDe(guardado)) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    expect(within(filaDe("005.pdf")).getByText(/Por su contenido es «Fallo de primera instancia»: al confirmarlo recupera ese rol/)).toBeTruthy();
    expect((screen.getByLabelText("Rol de 005.pdf") as HTMLSelectElement).value).toBe("otro");

    fireEvent.click(within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR));
    expect((screen.getByLabelText("Rol de 005.pdf") as HTMLSelectElement).value).toBe("fallo_a_quo");
    expect(within(filaDe("005.pdf")).queryByText(/al confirmarlo recupera/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(screen.getByText("Están las piezas obligatorias")).toBeTruthy());
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ roles: { d5: "fallo_a_quo" } });
  });

  it("desmarcar la confirmación devuelve el documento a «Otro» sin cambios pendientes", async () => {
    base(estadoDe(RES));
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 005.pdf");
    const casilla = within(filaDe("005.pdf")).getByRole("checkbox", CONFIRMAR) as HTMLInputElement;
    fireEvent.click(casilla);
    fireEvent.click(casilla);
    expect(casilla.checked).toBe(false);
    expect((screen.getByLabelText("Rol de 005.pdf") as HTMLSelectElement).value).toBe("otro");
    expect(screen.queryByRole("button", { name: "Guardar cambios" })).toBeNull();
  });

  it("sin rol que recuperar, confirmar conserva el rol vigente como siempre", async () => {
    const llamadas = base(estadoDe(ingesta([...COMPLETOS, doc(8, "otro", { revisar: true })])), { "PUT /api/casos/c1/revision": () => ok(estadoDe(ingesta(COMPLETOS))) });
    render(<Documentos caso="c1" />);

    await screen.findByLabelText("Rol de 008.pdf");
    expect(within(filaDe("008.pdf")).queryByText(/al confirmarlo recupera/)).toBeNull();
    fireEvent.click(within(filaDe("008.pdf")).getByRole("checkbox", CONFIRMAR));
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(llamadas.some((l) => l.metodo === "PUT")).toBe(true));
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo).toEqual({ roles: { d8: "otro" } });
  });
});
