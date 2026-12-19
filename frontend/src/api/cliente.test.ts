import { afterEach, describe, expect, it, vi } from "vitest";
import { api, comprobarSesion, descargarArchivo, ErrorApi, esCasoNoEncontrado, esSesionVencida, MENSAJE_NO_DISPONIBLE, MENSAJE_RED, MENSAJE_RESPUESTA, mensajeDeError, mensajeServidor, mensajeSinTexto } from "./cliente";
import { MENSAJE_SESION_VENCIDA, sesionVencida } from "./sesion";
import { esDetalleDescarte } from "./contrato";

afterEach(() => {
  vi.unstubAllGlobals();
  sesionVencida.value = false;
});

const respuesta = (cuerpo: unknown, status: number) =>
  new Response(JSON.stringify(cuerpo), { status, headers: { "Content-Type": "application/json" } });

describe("peticion: errores de red", () => {
  it("convierte el TypeError de fetch en un ErrorApi con estado 0 y un mensaje claro", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const error = await api.get("/api/casos").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ErrorApi);
    expect(error).toMatchObject({ estado: 0, detalle: null, message: MENSAJE_RED });
    expect(MENSAJE_RED).not.toMatch(/fetch/i);
  });

  it("no toca los abortos de la petición", async () => {
    const aborto = new DOMException("Aborted", "AbortError");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(aborto));
    await expect(api.get("/api/casos")).rejects.toBe(aborto);
  });

  it("deja pasar los demás errores sin cambiarlos", async () => {
    const otro = new RangeError("raro");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(otro));
    await expect(api.get("/api/casos")).rejects.toBe(otro);
  });

  it("sigue convirtiendo las respuestas de error en ErrorApi con su detalle", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "Caso no encontrado." }, 404)));
    const error = await api.get("/api/casos/x/estado").catch((e: unknown) => e);
    expect(error).toMatchObject({ estado: 404, detalle: "Caso no encontrado.", message: "Caso no encontrado." });
  });
});

describe("peticion: sesión vencida", () => {
  it("convierte el 401 en un mensaje que dice que hay que volver a entrar y marca la sesión como vencida", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "No autenticado" }, 401)));
    const error = await api.get("/api/casos").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ErrorApi);
    expect(error).toMatchObject({ estado: 401, message: MENSAJE_SESION_VENCIDA, detalle: MENSAJE_SESION_VENCIDA });
    expect(esSesionVencida(error)).toBe(true);
    expect(MENSAJE_SESION_VENCIDA).toMatch(/Entre de nuevo/);
    expect(sesionVencida.value).toBe(true);
  });

  it("sigue siendo el mismo mensaje aunque el 401 no traiga cuerpo", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("", { status: 401 })));
    await expect(api.post("/api/casos/x/run", { cmd: "iniciar" })).rejects.toMatchObject({ message: MENSAJE_SESION_VENCIDA });
  });

  it("otros errores no marcan la sesión como vencida", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "No." }, 403)));
    await api.get("/api/x").catch(() => undefined);
    expect(sesionVencida.value).toBe(false);
    expect(esSesionVencida(new ErrorApi(403, null, "x"))).toBe(false);
    expect(esSesionVencida(new Error("401"))).toBe(false);
  });

  it("una llamada que vuelve a pasar limpia la marca", async () => {
    sesionVencida.value = true;
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ ok: true }, 200)));
    await api.get("/api/casos");
    expect(sesionVencida.value).toBe(false);
  });

  it("comprobarSesion distingue sesión vencida, vigente y sin red", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "x" }, 401)));
    expect(await comprobarSesion()).toBe("vencida");
    expect(sesionVencida.value).toBe(true);
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    expect(await comprobarSesion()).toBe("desconocida");
    expect(sesionVencida.value).toBe(true);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({}, 200)));
    expect(await comprobarSesion()).toBe("vigente");
    expect(sesionVencida.value).toBe(false);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "Falló." }, 500)));
    expect(await comprobarSesion()).toBe("desconocida");
  });
});

describe("peticion: detalle con objeto", () => {
  it("un 422 con detail { mensaje, errores } deja message en el texto de mensaje y conserva el objeto", async () => {
    const detail = { mensaje: "Su decisión no se aplicó: x.", errores: [] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail }, 422)));
    const error = await api.post("/api/casos/x/run", {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ErrorApi);
    expect(error).toMatchObject({ estado: 422, detalle: detail, message: "Su decisión no se aplicó: x." });
  });

  it.each([{ errores: [] }, { mensaje: "   ", errores: [] }, { mensaje: 4 }])(
    "sin un mensaje de texto útil en %j dice en español que el servidor no aceptó lo enviado",
    async (detail) => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail }, 422)));
      const error = await api.post("/api/casos/x/run", {}).catch((e: unknown) => e);
      expect(error).toMatchObject({ estado: 422, detalle: detail, message: mensajeSinTexto(422) });
      expect((error as ErrorApi).message).toMatch(/no aceptó lo enviado/);
    },
  );
});

describe("esCasoNoEncontrado", () => {
  it("reconoce el 404 del caso, con o sin punto final", () => {
    expect(esCasoNoEncontrado(new ErrorApi(404, "Caso no encontrado.", "Caso no encontrado."))).toBe(true);
    expect(esCasoNoEncontrado(new ErrorApi(404, "Caso no encontrado", "x"))).toBe(true);
  });

  it("no confunde otros 404 ni otros errores", () => {
    expect(esCasoNoEncontrado(new ErrorApi(404, "El borrador aún no existe.", "x"))).toBe(false);
    expect(esCasoNoEncontrado(new ErrorApi(404, null, "x"))).toBe(false);
    expect(esCasoNoEncontrado(new ErrorApi(500, "Caso no encontrado.", "x"))).toBe(false);
    expect(esCasoNoEncontrado(new Error("Caso no encontrado."))).toBe(false);
  });
});

describe("esDetalleDescarte", () => {
  const detalle = { codigo: "trabajo_previo", mensaje: "Este caso ya tiene el borrador.", trabajo: ["el borrador"] };

  it("reconoce el detalle del 409 de nuevo/iniciar y su mensaje llega al ErrorApi", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: detalle }, 409)));
    const error = await api.post("/api/casos/x/run", { cmd: "nuevo" }).catch((e: unknown) => e);
    expect(error).toMatchObject({ estado: 409, message: "Este caso ya tiene el borrador." });
    expect(esDetalleDescarte((error as ErrorApi).detalle)).toBe(true);
  });

  it.each([null, "Ya hay una ejecución en curso para este caso.", { mensaje: "x" }, { ...detalle, codigo: "otro" }, { ...detalle, trabajo: "el borrador" }, { ...detalle, trabajo: [1] }])(
    "rechaza %j",
    (valor) => {
      expect(esDetalleDescarte(valor)).toBe(false);
    },
  );
});

describe("peticion: mensajes que dicen qué hacer", () => {
  it("un 500 sin cuerpo JSON explica el problema y qué hacer, sin «Error»", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("Internal Server Error", { status: 500 })));
    const error = await api.put("/api/formato", {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ErrorApi);
    expect(error).toMatchObject({ estado: 500, detalle: null, message: mensajeServidor(500) });
    expect((error as ErrorApi).message).toMatch(/avise a quien administra/);
    expect((error as ErrorApi).message).not.toMatch(/^Error/);
  });

  it.each([502, 503, 504])("un %i con la página HTML del proxy dice que el servidor no está disponible (puede estar actualizándose)", async (estado) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html><h1>502 Bad Gateway</h1><hr>nginx</html>", { status: estado, headers: { "Content-Type": "text/html" } })));
    const error = await api.get("/api/casos").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ErrorApi);
    expect(error).toMatchObject({ estado, detalle: null, message: MENSAJE_NO_DISPONIBLE });
    expect(MENSAJE_NO_DISPONIBLE).toMatch(/actualizándose/);
    expect(MENSAJE_NO_DISPONIBLE).not.toMatch(/\b50[234]\b|bad gateway|nginx/i);
  });

  it.each([400, 403, 404, 408, 409, 413, 418, 422, 429, 500, 502, 503, 504])(
    "un %i sin texto propio nunca se muestra como «Error N» ni deja un mensaje vacío",
    async (estado) => {
      for (const cuerpo of [new Response("", { status: estado }), new Response("Not Found", { status: estado }), respuesta({ detail: "Not Found" }, estado)]) {
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue(cuerpo));
        const error = (await api.get("/api/x").catch((e: unknown) => e)) as ErrorApi;
        expect(error.message).toBe(mensajeSinTexto(estado));
        expect(error.message).not.toMatch(/^Error \d|not found|internal server/i);
        expect(error.message.length).toBeGreaterThan(20);
      }
    },
  );

  it("un 422 de validación de FastAPI no muestra su texto en inglés", async () => {
    const detail = [{ type: "missing", loc: ["body", "inicio"], msg: "Field required", input: {} }];
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail }, 422)));
    const error = (await api.put("/api/casos/x/termino", {}).catch((e: unknown) => e)) as ErrorApi;
    expect(error).toMatchObject({ estado: 422, detalle: detail, message: mensajeSinTexto(422) });
    expect(error.message).not.toMatch(/Field required/);
  });

  it("un detail en inglés de Starlette (Not Found, Method Not Allowed) se cambia por un mensaje en español", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "Method Not Allowed" }, 405)));
    const error = (await api.put("/api/x", {}).catch((e: unknown) => e)) as ErrorApi;
    expect(error).toMatchObject({ estado: 405, detalle: "Method Not Allowed" });
    expect(error.message).toBe(mensajeSinTexto(405));
    expect(error.message).not.toMatch(/Method Not Allowed/);
  });

  it("mensajeDeError muestra el texto de un ErrorApi y no el de un error del código", () => {
    expect(mensajeDeError(new ErrorApi(409, "Texto del servidor.", "Texto del servidor."), "por defecto")).toBe("Texto del servidor.");
    expect(mensajeDeError(new TypeError("Cannot read properties of undefined (reading 'x')"), "por defecto")).toBe("por defecto");
    expect(mensajeDeError(new SyntaxError("Unexpected token '<', \"<html>\" is not valid JSON"), "por defecto")).toBe("por defecto");
    expect(mensajeDeError("x", "por defecto")).toBe("por defecto");
  });

  it("un 5xx con un detail de texto conserva el texto del servidor", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "El servidor no tiene permiso de acceso a la carpeta." }, 503)));
    const error = await api.put("/api/formato", {}).catch((e: unknown) => e);
    expect(error).toMatchObject({ estado: 503, message: "El servidor no tiene permiso de acceso a la carpeta." });
  });

  it("un 5xx con un detail que no es texto usa el mensaje del estado", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: [{ msg: "x" }] }, 500)));
    expect(await api.get("/api/x").catch((e: unknown) => e)).toMatchObject({ estado: 500, message: mensajeServidor(500) });
  });

  it("un 401 dice que la sesión venció y qué hacer, aunque el servidor diga «No autenticado»", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail: "No autenticado" }, 401)));
    const error = await api.get("/api/casos").catch((e: unknown) => e);
    expect(error).toMatchObject({ estado: 401, message: MENSAJE_SESION_VENCIDA });
    expect(MENSAJE_SESION_VENCIDA).toMatch(/Entre de nuevo/);
  });

  it("un 4xx poco común sin detalle dice el código y qué hacer en vez de «Error N»", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("", { status: 418 })));
    const error = (await api.get("/api/x").catch((e: unknown) => e)) as ErrorApi;
    expect(error).toMatchObject({ estado: 418, message: mensajeSinTexto(418) });
    expect(error.message).toMatch(/código 418/);
    expect(error.message).not.toMatch(/^Error/);
  });

  it("una respuesta correcta que no es JSON (un portal o un proxy) no filtra el texto técnico del navegador", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>proxy</html>", { status: 200, headers: { "Content-Type": "text/html" } })));
    const error = await api.get("/api/formato").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ErrorApi);
    expect(error).toMatchObject({ estado: 200, detalle: null, message: MENSAJE_RESPUESTA });
    expect((error as ErrorApi).message).not.toMatch(/JSON|token|<html/i);
  });

  it("un 204 sigue devolviendo undefined", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(api.delete("/api/casos/x")).resolves.toBeUndefined();
  });
});

describe("descargarArchivo", () => {
  const preparar = () => {
    const crear = vi.fn(() => "blob:archivo");
    const revocar = vi.fn();
    Object.assign(URL, { createObjectURL: crear, revokeObjectURL: revocar });
    const clic = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    return { crear, revocar, clic };
  };

  afterEach(() => {
    vi.restoreAllMocks();
    Reflect.deleteProperty(URL, "createObjectURL");
    Reflect.deleteProperty(URL, "revokeObjectURL");
  });

  it("baja el archivo y lo entrega con su nombre", async () => {
    const { crear, clic } = preparar();
    const fetchSimulado = vi.fn().mockResolvedValue(new Response("PK", { status: 200 }));
    vi.stubGlobal("fetch", fetchSimulado);
    let enlace: HTMLAnchorElement | undefined;
    clic.mockImplementation(function (this: HTMLAnchorElement) {
      enlace = this;
    });
    await descargarArchivo("/api/casos/c/salidas/a.docx", "a.docx");
    expect(fetchSimulado).toHaveBeenCalledWith("/api/casos/c/salidas/a.docx", {});
    expect(crear).toHaveBeenCalledOnce();
    expect(enlace?.download).toBe("a.docx");
    expect(enlace?.getAttribute("href")).toBe("blob:archivo");
    expect(document.querySelector("a[download]")).toBeNull();
  });

  it.each([
    [401, { detail: "No autenticado" }, MENSAJE_SESION_VENCIDA],
    [404, { detail: "Archivo no encontrado." }, "Archivo no encontrado."],
    [404, { detail: "Este caso aún no tiene archivos generados para descargar." }, "Este caso aún no tiene archivos generados para descargar."],
  ])("un %i no descarga nada y lanza el mensaje del servidor", async (estado, cuerpo, mensaje) => {
    const { crear, clic } = preparar();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta(cuerpo, estado)));
    const error = await descargarArchivo("/api/x", "x.docx").catch((e: unknown) => e);
    expect(error).toMatchObject({ estado, message: mensaje });
    expect(sesionVencida.value).toBe(estado === 401);
    expect(crear).not.toHaveBeenCalled();
    expect(clic).not.toHaveBeenCalled();
  });

  it("un 5xx sin cuerpo y un corte de red también llegan como errores en español", async () => {
    preparar();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("boom", { status: 502 })));
    expect(await descargarArchivo("/api/x", "x").catch((e: unknown) => e)).toMatchObject({ estado: 502, message: MENSAJE_NO_DISPONIBLE });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    expect(await descargarArchivo("/api/x", "x").catch((e: unknown) => e)).toMatchObject({ estado: 0, message: MENSAJE_RED });
  });
});
