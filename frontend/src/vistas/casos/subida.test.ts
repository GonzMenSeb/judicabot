import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErrorApi, mensajeSinTexto, MENSAJE_SESION_VENCIDA, sesionVencida } from "../../api";
import { archivoDe, XhrFalso } from "./utilesPrueba";
import { buscarRepetidos, consejoOmitidos, cuerpoCaso, MENSAJE_RED, mensajeArchivoIlegible, mensajeError, primerArchivoIlegible, resumenOmitidos, subirCaso } from "./subida";
import { json, simularFetch } from "./utilesPrueba";

beforeEach(() => {
  XhrFalso.ultimo = null;
  vi.stubGlobal("XMLHttpRequest", XhrFalso);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const lista = [
  { archivo: archivoDe("c/01/a.pdf"), ruta: "c/01/a.pdf" },
  { archivo: archivoDe("c/b.pdf"), ruta: "c/b.pdf" },
];

describe("cuerpoCaso", () => {
  it("manda cada archivo en el campo files con su ruta relativa como nombre", () => {
    const datos = cuerpoCaso(lista, "");
    expect((datos.getAll("files") as File[]).map((f) => f.name)).toEqual(["c/01/a.pdf", "c/b.pdf"]);
    expect(datos.has("nombre")).toBe(false);
  });

  it("incluye el nombre recortado cuando se escribe", () => {
    expect(cuerpoCaso(lista, "  Tutela 7  ").get("nombre")).toBe("Tutela 7");
  });
});

describe("subirCaso", () => {
  it("informa el progreso real y resuelve con la respuesta", async () => {
    const progreso = vi.fn();
    const promesa = subirCaso(cuerpoCaso(lista, ""), progreso);
    const xhr = XhrFalso.ultimo!;
    expect([xhr.metodo, xhr.url]).toEqual(["POST", "/api/casos"]);
    xhr.progreso(25, 100);
    xhr.progreso(100, 100);
    xhr.responder(200, { id: "c-1", n_insumos: 2 });
    await expect(promesa).resolves.toEqual({ id: "c-1", n_insumos: 2 });
    expect(progreso.mock.calls.map((c) => c[0])).toEqual([0.25, 1, 1]);
  });

  it("rechaza con ErrorApi y el detalle del servidor", async () => {
    const promesa = subirCaso(cuerpoCaso(lista, ""), vi.fn());
    XhrFalso.ultimo!.responder(422, { detail: { mensaje: "Campo requerido" } });
    const error = await promesa.catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ErrorApi);
    expect((error as ErrorApi).estado).toBe(422);
    expect(mensajeError(error, "x")).toBe("Campo requerido");
  });

  it("un 422 de validación de FastAPI no deja pasar su texto en inglés", async () => {
    const promesa = subirCaso(cuerpoCaso(lista, ""), vi.fn());
    XhrFalso.ultimo!.responder(422, { detail: [{ type: "missing", loc: ["body", "files"], msg: "Field required" }] });
    const error = await promesa.catch((e: unknown) => e);
    expect(mensajeError(error, "x")).toBe(mensajeSinTexto(422));
    expect(mensajeError(error, "x")).not.toMatch(/Field required/);
  });

  it("rechaza con el aviso de sesión vencida ante un 401 y marca la sesión", async () => {
    sesionVencida.value = false;
    const promesa = subirCaso(cuerpoCaso(lista, ""), vi.fn());
    XhrFalso.ultimo!.responder(401, { detail: "No autenticado" });
    const error = (await promesa.catch((e: unknown) => e)) as ErrorApi;
    expect(error.estado).toBe(401);
    expect(mensajeError(error, "x")).toBe(MENSAJE_SESION_VENCIDA);
    expect(sesionVencida.value).toBe(true);
    const otra = subirCaso(cuerpoCaso(lista, ""), vi.fn());
    XhrFalso.ultimo!.responder(200, { id: "c-2", n_insumos: 1 });
    await otra;
    expect(sesionVencida.value).toBe(false);
  });

  it("rechaza con estado 0 ante un fallo de red", async () => {
    const promesa = subirCaso(cuerpoCaso(lista, ""), vi.fn());
    XhrFalso.ultimo!.fallarRed();
    const error = (await promesa.catch((e: unknown) => e)) as ErrorApi;
    expect(error.estado).toBe(0);
    expect(mensajeError(error, "x")).toBe(MENSAJE_RED);
  });

  it("aborta el XHR con la señal y rechaza con AbortError", async () => {
    const control = new AbortController();
    const promesa = subirCaso(cuerpoCaso(lista, ""), vi.fn(), control.signal);
    control.abort();
    expect(XhrFalso.ultimo!.abortado).toBe(true);
    await expect(promesa).rejects.toMatchObject({ name: "AbortError" });
  });

  it("no envía nada si la señal ya estaba abortada", async () => {
    const control = new AbortController();
    control.abort();
    await expect(subirCaso(cuerpoCaso(lista, ""), vi.fn(), control.signal)).rejects.toMatchObject({ name: "AbortError" });
    expect(XhrFalso.ultimo).toBeNull();
  });

  it("trata una respuesta 2xx sin id como error", async () => {
    const promesa = subirCaso(cuerpoCaso(lista, ""), vi.fn());
    XhrFalso.ultimo!.responder(200, "no es json");
    await expect(promesa).rejects.toBeInstanceOf(ErrorApi);
  });
});

describe("mensajeError", () => {
  it("lee detalles de texto, de lista y de {errores}", () => {
    expect(mensajeError(new ErrorApi(409, "Ya existe", "Ya existe"), "x")).toBe("Ya existe");
    expect(mensajeError(new ErrorApi(422, { errores: [{ campo: "a", mensaje: "Uno" }, { campo: "b", mensaje: "Dos" }] }, "Error 422"), "x")).toBe("Uno Dos");
  });

  it("tiene mensajes de respaldo por estado", () => {
    expect(mensajeError(new ErrorApi(409, null, "Error 409"), "x")).toMatch(/en curso/);
    expect(mensajeError(new ErrorApi(422, null, "Error 422"), "x")).toMatch(/no aceptó/);
    expect(mensajeError(new ErrorApi(500, null, "Error 500"), "x")).toMatch(/problema/);
  });

  it("trata TypeError como fallo de red y lo demás con el texto por defecto", () => {
    expect(mensajeError(new TypeError("Failed to fetch"), "x")).toBe(MENSAJE_RED);
    expect(mensajeError(new Error("raro"), "por defecto")).toBe("por defecto");
  });
});

describe("primerArchivoIlegible", () => {
  const ilegible = (ruta: string) => {
    const archivo = archivoDe(ruta);
    Object.defineProperty(archivo, "slice", { value: () => ({ arrayBuffer: () => Promise.reject(new DOMException("x", "NotFoundError")) }) });
    return { archivo, ruta };
  };

  it("devuelve null si todos se leen", async () => {
    expect(await primerArchivoIlegible(lista)).toBeNull();
    expect(await primerArchivoIlegible([])).toBeNull();
  });

  it("devuelve la ruta del primero que falla, también pasado el primer lote de 64", async () => {
    const muchos = Array.from({ length: 150 }, (_, i) => ({ archivo: archivoDe(`c/f${i}.pdf`), ruta: `c/f${i}.pdf` }));
    muchos[100] = ilegible("c/roto-100.pdf");
    muchos[120] = ilegible("c/roto-120.pdf");
    expect(await primerArchivoIlegible(muchos)).toBe("c/roto-100.pdf");
  });
});

describe("mensajes de la subida", () => {
  it("el del archivo ilegible lo nombra y dice qué hacer", () => {
    const mensaje = mensajeArchivoIlegible("C01Principal/005.pdf");
    expect(mensaje).toContain("«C01Principal/005.pdf»");
    expect(mensaje).toContain("vuelva a elegir la carpeta");
    expect(mensaje).not.toMatch(/conectar|red\b/);
  });

  it("consejoOmitidos siempre dice qué se lee y suma un consejo por tipo", () => {
    expect(consejoOmitidos(["a.xyz"])).toBe("Solo se leen PDF, .docx y .txt.");
    expect(consejoOmitidos(["a.ZIP", "b.rar"])).toBe("Solo se leen PDF, .docx y .txt. Los archivos comprimidos no se abren: descomprímalos y suelte la carpeta 01PrimeraInstancia.");
    expect(consejoOmitidos(["a.HEIC", "b.xlsx"])).toContain("Las imágenes no se leen");
    expect(consejoOmitidos(["a.HEIC", "b.xlsx"])).toContain("Las hojas de cálculo y presentaciones no se leen");
  });

  it("resumenOmitidos nombra los primeros y cuenta el resto", () => {
    expect(resumenOmitidos(["x/a.zip", "b.png"])).toBe("«a.zip», «b.png»");
    expect(resumenOmitidos(["a", "b", "c", "d", "e"])).toBe("«a», «b», «c» y 2 más");
  });
});

describe("buscarRepetidos", () => {
  it("manda nombre y, de cada archivo, ruta y tamaño; nunca el contenido", async () => {
    const llamadas = simularFetch({ "POST /api/casos/repetidos": () => json({ repetidos: [{ id: "x", nombre: "X", motivo: "archivos" }] }) });
    expect(await buscarRepetidos(lista, "  Tutela 7 ")).toEqual([{ id: "x", nombre: "X", motivo: "archivos" }]);
    expect(llamadas[0]?.cuerpo).toEqual({ nombre: "Tutela 7", archivos: [{ ruta: "c/01/a.pdf", tam: 1 }, { ruta: "c/b.pdf", tam: 1 }] });
  });

  it("un nombre vacío va como null", async () => {
    const llamadas = simularFetch({ "POST /api/casos/repetidos": () => json({ repetidos: [] }) });
    await buscarRepetidos(lista, "  ");
    expect((llamadas[0]?.cuerpo as { nombre: unknown }).nombre).toBeNull();
  });

  it("ante cualquier fallo devuelve vacío: el aviso nunca bloquea", async () => {
    simularFetch({ "POST /api/casos/repetidos": () => json({ detail: "boom" }, 500) });
    expect(await buscarRepetidos(lista, "")).toEqual([]);
    simularFetch({});
    expect(await buscarRepetidos(lista, "")).toEqual([]);
  });

  it("pero un abort sí se propaga", async () => {
    const control = new AbortController();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new DOMException("abortado", "AbortError");
      }),
    );
    control.abort();
    await expect(buscarRepetidos(lista, "", control.signal)).rejects.toMatchObject({ name: "AbortError" });
  });
});
