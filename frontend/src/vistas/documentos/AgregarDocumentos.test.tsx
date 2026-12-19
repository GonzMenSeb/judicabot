import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EstadoServidor, InsumosAgregados } from "../../api/contrato";
import { estadoServidor, toasts } from "../../estado";
import { archivoDe, json, simularFetch } from "../casos/utilesPrueba";
import type { Respuestas } from "../casos/utilesPrueba";
import { BotonesAgregar, DialogoAgregar, useAgregarDocumentos } from "./AgregarDocumentos";
import Documentos from "./index";
import type { DocResumen, EstadoCaso, ResumenIngesta } from "./tipos";

const RESULTADO: InsumosAgregados = { id: "c1", agregados: 1, repetidos: 0, n_insumos: 5, sin_leer: 1 };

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

function doc(n: number, rol: DocResumen["rol"]): DocResumen {
  const nombre = `${String(n).padStart(3, "0")}.pdf`;
  return {
    doc_id: `d${n}`,
    ruta: `01PrimeraInstancia/C01Principal/${nombre}`,
    nombre,
    rol,
    rol_origen: "contenido",
    evidencia: `Evidencia ${n}`,
    paginas: 2,
    paginas_sin_texto: 0,
    ruido: false,
    ajeno: false,
    revisar: false,
    jev_rol: null,
    jev_confianza: null,
    jev_umbral: null,
  };
}

function ingesta(extra: Partial<ResumenIngesta> = {}): ResumenIngesta {
  const documentos = [doc(1, "escrito_tutela"), doc(2, "fallo_a_quo")];
  return {
    n_documentos: documentos.length,
    documentos,
    faltantes: ["impugnacion"],
    esperados_faltantes: [],
    alertas: [],
    docs_ajenos: [],
    docs_revisar: [],
    auto: { fecha: "2026-10-22", fecha_reparto: "2026-10-21", accionante: "MARTA QUINTERO", accionada: "EPS HORIZONTE", firmante: null, cargo_firmante: null },
    ...extra,
  };
}

const estado = (res: ResumenIngesta, extra: Partial<EstadoCaso> = {}): EstadoCaso => ({
  ok: true,
  estado: res.faltantes.length ? "incompleto" : "revision",
  salidas: [],
  resumen: res,
  error: null,
  job_activo: null,
  ...extra,
});

const resumenCaso = {
  id: "c1",
  nombre: "Quintero c. EPS",
  radicado: null,
  accionante: null,
  accionadas: [],
  juzgado_a_quo: null,
  estado: "incompleto",
  etapa: 0,
  siguiente_paso: "",
  n_insumos: 2,
  n_alertas: 0,
  job_activo: null,
  actualizado: "2026-11-03T10:00:00Z",
};

function Arnes({ ocupado, alAgregar }: { ocupado?: boolean; alAgregar: (r: InsumosAgregados) => void }) {
  const control = useAgregarDocumentos("c1", alAgregar);
  return (
    <>
      <BotonesAgregar control={control} ocupado={ocupado} />
      <DialogoAgregar control={control} />
    </>
  );
}

const seleccionar = (contenedor: ParentNode, archivos: File[], indice = 0) =>
  fireEvent.change(contenedor.querySelectorAll<HTMLInputElement>('input[type="file"]')[indice]!, { target: { files: archivos } });

const entradasDe = (cuerpo: unknown): string[][] =>
  cuerpo instanceof FormData ? Array.from(cuerpo.entries(), ([clave, valor]) => [clave, valor instanceof File ? valor.name : String(valor)]) : [];

const subidas = (llamadas: { metodo: string; ruta: string; cuerpo: unknown }[]) => llamadas.filter((l) => l.metodo === "POST" && l.ruta === "/api/casos/c1/insumos");

beforeEach(() => {
  location.hash = "#/segunda/c1/documentos";
  estadoServidor.value = servidor;
  toasts.value = [];
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Agregar documentos a un caso", () => {
  it("pide confirmar, dice qué se lee y no sube nada hasta que se confirma", async () => {
    const llamadas = simularFetch({});
    const alAgregar = vi.fn();
    const { container } = render(<Arnes alAgregar={alAgregar} />);
    seleccionar(container, [archivoDe("005Correo.pdf"), archivoDe("foto.jpg")]);
    expect(await screen.findByRole("heading", { name: "¿Agregar 2 archivos a este caso?" })).toBeTruthy();
    expect(screen.getByText(/2 archivos \(2 B\): se leerán 1\./)).toBeTruthy();
    expect(screen.getByText(/Se guardarán, pero no se leerán, 1 archivo que el sistema no lee \(«foto\.jpg»\)/)).toBeTruthy();
    expect(screen.getByText(/Agregarlos no los lee ni consulta ningún modelo/)).toBeTruthy();
    expect(subidas(llamadas)).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: /¿Agregar/ })).toBeNull());
    expect(llamadas).toEqual([]);
    expect(alAgregar).not.toHaveBeenCalled();
  });

  it("al confirmar sube los archivos con su ruta relativa y avisa con la respuesta", async () => {
    const llamadas = simularFetch({ "POST /api/casos/c1/insumos": () => json(RESULTADO) });
    const alAgregar = vi.fn();
    const { container } = render(<Arnes alAgregar={alAgregar} />);
    seleccionar(container, [archivoDe("Caso/01PrimeraInstancia/C01Principal/005Correo.pdf"), archivoDe("Caso/01PrimeraInstancia/C01Principal/.DS_Store")], 1);
    fireEvent.click(await screen.findByRole("button", { name: "Agregar al caso" }));
    await waitFor(() => expect(alAgregar).toHaveBeenCalledWith(RESULTADO));
    expect(subidas(llamadas)).toHaveLength(1);
    expect(entradasDe(subidas(llamadas)[0]!.cuerpo)).toEqual([["files", "Caso/01PrimeraInstancia/C01Principal/005Correo.pdf"]]);
    await waitFor(() => expect(screen.queryByRole("heading", { name: /¿Agregar/ })).toBeNull());
  });

  it("sin ningún documento legible lo explica y no deja agregar", async () => {
    const llamadas = simularFetch({});
    const { container } = render(<Arnes alAgregar={vi.fn()} />);
    seleccionar(container, [archivoDe("Tutela.zip")]);
    expect(await screen.findByText(/no trae ningún documento que el sistema pueda leer/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Agregar al caso" }) as HTMLButtonElement).disabled).toBe(true);
    expect(llamadas).toEqual([]);
  });

  it("un nombre demasiado largo se avisa antes de subir", async () => {
    const { container } = render(<Arnes alAgregar={vi.fn()} />);
    seleccionar(container, [archivoDe(`${"é".repeat(200)}.pdf`)]);
    expect(await screen.findByText(/es demasiado largo/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Agregar al caso" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("si el servidor rechaza la subida muestra su motivo en el diálogo y no da por agregado nada", async () => {
    const motivo = "Ya hay otro archivo con la misma ruta y distinto contenido: «a.pdf». Los archivos del caso no se reemplazan: renombre los nuevos y vuelva a elegirlos. No se agregó ningún archivo.";
    simularFetch({ "POST /api/casos/c1/insumos": () => json({ detail: motivo }, 400) });
    const alAgregar = vi.fn();
    const { container } = render(<Arnes alAgregar={alAgregar} />);
    seleccionar(container, [archivoDe("a.pdf")]);
    fireEvent.click(await screen.findByRole("button", { name: "Agregar al caso" }));
    const dialogo = await screen.findByRole("dialog");
    expect(await within(dialogo).findByText(motivo)).toBeTruthy();
    expect(alAgregar).not.toHaveBeenCalled();
    expect((within(dialogo).getByRole("button", { name: "Agregar al caso" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("si el caso ya inició la redacción muestra el 409 tal cual", async () => {
    const motivo = "La redacción de este caso ya inició (tiene el borrador) y ya no se pueden agregar documentos: lo redactado se basó en los que había.";
    simularFetch({ "POST /api/casos/c1/insumos": () => json({ detail: motivo }, 409) });
    const { container } = render(<Arnes alAgregar={vi.fn()} />);
    seleccionar(container, [archivoDe("a.pdf")]);
    fireEvent.click(await screen.findByRole("button", { name: "Agregar al caso" }));
    expect(await screen.findByText(motivo)).toBeTruthy();
  });

  it("un archivo que ya no se puede leer en este equipo se dice con su ruta y no se sube", async () => {
    const llamadas = simularFetch({});
    const ilegible = archivoDe("Caso/a.pdf");
    Object.defineProperty(ilegible, "slice", { value: () => ({ arrayBuffer: () => Promise.reject(new DOMException("no se puede leer", "NotReadableError")) }) });
    const { container } = render(<Arnes alAgregar={vi.fn()} />);
    seleccionar(container, [ilegible, archivoDe("Caso/b.pdf")]);
    fireEvent.click(await screen.findByRole("button", { name: "Agregar al caso" }));
    expect(await screen.findByText(/No se pudo leer «Caso\/a\.pdf»/)).toBeTruthy();
    expect(llamadas).toEqual([]);
  });

  it("no agrega mientras la pantalla está ocupada", () => {
    render(<Arnes ocupado alAgregar={vi.fn()} />);
    expect((screen.getByRole("button", { name: "Agregar documentos" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Agregar una carpeta" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

function base(res: ResumenIngesta, extra: Respuestas = {}, conEstado: Partial<EstadoCaso> = {}) {
  return simularFetch({
    "GET /api/casos/c1/estado": () => json(estado(res, conEstado)),
    "GET /api/casos/c1/resumen": () => json(resumenCaso),
    "GET /api/estado-servidor": () => json(servidor),
    ...extra,
  });
}

describe("Documentos con archivos agregados", () => {
  it("ofrece agregar documentos a un caso que falta completar y apunta a esa acción", async () => {
    base(ingesta());
    render(<Documentos caso="c1" />);
    expect(await screen.findByText(/agréguelos a este caso con «Agregar documentos»/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Agregar documentos" })).toBeTruthy();
    expect(screen.queryByText("Hay archivos agregados que aún no se leen")).toBeNull();
  });

  it("tras agregar avisa que aún no se leen, recarga el caso y deja de ofrecer iniciar", async () => {
    let leidos = 0;
    const llamadas = base(ingesta(), {
      "POST /api/casos/c1/insumos": () => json(RESULTADO),
      "GET /api/casos/c1/estado": () => {
        leidos += 1;
        return json(estado(ingesta(leidos > 1 ? { sin_leer: ["01PrimeraInstancia/C01Principal/005Correo.pdf"] } : {})));
      },
    });
    const { container } = render(<Documentos caso="c1" />);
    await screen.findByRole("button", { name: "Agregar documentos" });
    seleccionar(container, [archivoDe("005Correo.pdf")]);
    fireEvent.click(await screen.findByRole("button", { name: "Agregar al caso" }));

    expect(await screen.findByText("Hay archivos agregados que aún no se leen")).toBeTruthy();
    expect(screen.getByText("01PrimeraInstancia/C01Principal/005Correo.pdf")).toBeTruthy();
    expect(screen.getByText(/no los cuenta hasta que se lean, y no se puede iniciar la redacción antes/)).toBeTruthy();
    expect(toasts.value.map((t) => t.texto)).toContain("Se agregaron 1 archivo. Aún no se leen: use «Leer los archivos agregados».");
    expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/estado")).toHaveLength(2);
    expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/run")).toEqual([]);
  });

  it("si lo enviado ya estaba en el caso lo dice y no promete nada que leer", async () => {
    base(ingesta(), { "POST /api/casos/c1/insumos": () => json({ ...RESULTADO, agregados: 0, repetidos: 3, sin_leer: 0 }) });
    const { container } = render(<Documentos caso="c1" />);
    await screen.findByRole("button", { name: "Agregar documentos" });
    seleccionar(container, [archivoDe("001.pdf")]);
    fireEvent.click(await screen.findByRole("button", { name: "Agregar al caso" }));
    await waitFor(() => expect(toasts.value.map((t) => t.texto)).toContain("Ese contenido ya estaba en el caso (3 archivos): no se agregó nada."));
    expect(screen.queryByText("Hay archivos agregados que aún no se leen")).toBeNull();
  });

  it("con archivos sin leer no se inicia la redacción; leerlos pide confirmar y envía solo_agregados", async () => {
    const res = ingesta({ faltantes: [], sin_leer: ["01PrimeraInstancia/C01Principal/008.pdf", "01PrimeraInstancia/C01Principal/009.pdf"] });
    const llamadas = base(res, { "POST /api/casos/c1/run": () => json({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);
    const iniciar = await screen.findByRole<HTMLButtonElement>("button", { name: "Iniciar redacción" });
    expect(iniciar.disabled).toBe(true);
    expect(iniciar.title).toBe("Lea primero los archivos agregados");
    fireEvent.click(iniciar);
    expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/run")).toEqual([]);

    fireEvent.click(screen.getByRole("button", { name: "Leer los archivos agregados" }));
    const dialogo = await screen.findByRole("dialog");
    expect(within(dialogo).getByRole("heading", { name: "¿Leer los archivos agregados?" })).toBeTruthy();
    expect(within(dialogo).getByText(/solo se le consulta por los archivos agregados: su opinión sobre los demás se conserva\. No se llama al modelo que redacta/)).toBeTruthy();
    expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/run")).toEqual([]);
    fireEvent.click(within(dialogo).getByRole("button", { name: "Leer los archivos agregados" }));
    await waitFor(() => expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/run").map((l) => l.cuerpo)).toEqual([{ cmd: "nuevo", solo_agregados: true }]));
  });

  it("el botón de volver a leer todo sigue pidiendo la lectura completa", async () => {
    const llamadas = base(ingesta({ faltantes: [] }), { "POST /api/casos/c1/run": () => json({ job_id: "j1" }) });
    render(<Documentos caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Volver a leer el expediente" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Volver a leer" }));
    await waitFor(() => expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/run").map((l) => l.cuerpo)).toEqual([{ cmd: "nuevo" }]));
  });

  it("si el servidor rechaza iniciar por archivos sin leer, lo muestra y recarga", async () => {
    const mensaje = "Hay 1 archivo agregado que la lectura del expediente no incluye («008.pdf»). Léalos antes de iniciar la redacción: de lo contrario el borrador se redactaría sin ellos.";
    const llamadas = base(ingesta({ faltantes: [] }), {
      "POST /api/casos/c1/run": () => json({ detail: { codigo: "archivos_sin_leer", mensaje } }, 422),
    });
    render(<Documentos caso="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Iniciar redacción" }));
    expect(await screen.findByText(mensaje)).toBeTruthy();
    await waitFor(() => expect(llamadas.filter((l) => l.ruta === "/api/casos/c1/estado").length).toBeGreaterThan(1));
  });

  it("con la redacción iniciada no se ofrece agregar ni leer", async () => {
    base(ingesta({ faltantes: [], sin_leer: ["x.pdf"] }), {}, { estado: "esperando_decision", ingesta: ingesta({ faltantes: [], sin_leer: ["x.pdf"] }) });
    render(<Documentos caso="c1" />);
    await screen.findByText("La redacción ya inició; la clasificación de los documentos no se puede cambiar.");
    expect(screen.queryByRole("button", { name: "Agregar documentos" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Leer los archivos agregados" })).toBeNull();
  });

  it("antes de la primera lectura también se puede agregar, sin prometer una lectura que no hubo", async () => {
    const llamadas = simularFetch({
      "GET /api/casos/c1/estado": () => json({ ok: true, estado: "sin_iniciar", salidas: [], resumen: null, error: null, job_activo: null }),
      "GET /api/casos/c1/resumen": () => json({ ...resumenCaso, estado: "sin_iniciar", n_insumos: 3 }),
      "GET /api/estado-servidor": () => json(servidor),
      "POST /api/casos/c1/insumos": () => json({ ...RESULTADO, n_insumos: 4, sin_leer: 0 }),
    });
    const { container } = render(<Documentos caso="c1" />);
    expect(await screen.findByRole("button", { name: "Procesar los documentos" })).toBeTruthy();
    seleccionar(container, [archivoDe("004.pdf")]);
    fireEvent.click(await screen.findByRole("button", { name: "Agregar al caso" }));
    await waitFor(() => expect(subidas(llamadas)).toHaveLength(1));
    await waitFor(() => expect(toasts.value.map((t) => t.texto)).toContain("Se agregaron 1 archivo."));
    await act(async () => {});
  });
});
