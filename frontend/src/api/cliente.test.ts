import { afterEach, describe, expect, it, vi } from "vitest";
import { api, comprobarSesion, ErrorApi, esCasoNoEncontrado, esSesionVencida, MENSAJE_RED } from "./cliente";
import { MENSAJE_SESION_VENCIDA, sesionVencida } from "./sesion";
import { esDetalleDescarte } from "./contrato";

afterEach(() => {
  vi.unstubAllGlobals();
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
  afterEach(() => {
    sesionVencida.value = false;
  });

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
    "sin un mensaje de texto útil en %j sigue siendo «Error 422»",
    async (detail) => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respuesta({ detail }, 422)));
      const error = await api.post("/api/casos/x/run", {}).catch((e: unknown) => e);
      expect(error).toMatchObject({ estado: 422, detalle: detail, message: "Error 422" });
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
