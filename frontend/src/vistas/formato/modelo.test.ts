import { describe, expect, it } from "vitest";
import { CAMPOS_MOCK, VALORES_MOCK } from "./mock";
import { agrupar, cantidadErrores, combinarConElVigente, con, cuerpoParaGuardar, erroresDeLongitud, esSucio, leerErrores, lineas, SIN_ERRORES, sinErroresEditados, texto } from "./modelo";

describe("modelo del formato", () => {
  it("agrupa los campos por grupo en el orden del catálogo", () => {
    const secciones = agrupar(CAMPOS_MOCK);
    expect(secciones.map((s) => s.grupo)).toEqual(["Despacho", "Firmas", "Contacto", "Cierres y pies de página"]);
    expect(secciones.flatMap((s) => s.campos)).toHaveLength(CAMPOS_MOCK.length);
  });

  it("lee texto y líneas tolerando tipos inesperados", () => {
    expect(texto(VALORES_MOCK, "ciudad")).toBe("Medellín");
    expect(texto(VALORES_MOCK, "firma_correo")).toContain("\n");
    expect(texto(VALORES_MOCK, "inexistente")).toBe("");
    expect(lineas(VALORES_MOCK, "pie_auto")).toHaveLength(2);
    expect(lineas(VALORES_MOCK, "ciudad")).toEqual(["Medellín"]);
    expect(lineas(VALORES_MOCK, "inexistente")).toEqual([]);
  });

  it("detecta cambios de valores y de plantilla", () => {
    const base = { valores: VALORES_MOCK, plantilla: "B" as const };
    expect(esSucio(base, { ...base })).toBe(false);
    expect(esSucio({ ...base, plantilla: "A" }, base)).toBe(true);
    expect(esSucio({ ...base, valores: con(VALORES_MOCK, "juez", "Otra") }, base)).toBe(true);
  });

  it("descarta las líneas vacías de las listas al guardar y conserva el resto", () => {
    const valores = con(con(VALORES_MOCK, "pie_auto", ["uno", "  ", "", "dos"]), "ciudad", " Bogotá ");
    const cuerpo = cuerpoParaGuardar({ valores, plantilla: "A" }, CAMPOS_MOCK);
    expect(cuerpo.plantilla_gen).toBe("A");
    expect(cuerpo.valores.pie_auto).toEqual(["uno", "dos"]);
    expect(cuerpo.valores.ciudad).toBe(" Bogotá ");
  });

  it("asigna los errores por campo, con el prefijo de listas, y deja el resto como generales", () => {
    const errores = leerErrores(
      { errores: [{ campo: "ciudad", mensaje: "debe ser texto." }, { campo: "pie_fallo.1", mensaje: "tiene un valor no válido." }, { campo: "", mensaje: "no es un JSON válido." }, { campo: "plantilla_gen", mensaje: "valor no válido." }] },
      CAMPOS_MOCK,
    );
    expect(errores?.porCampo).toEqual({ ciudad: "Debe ser texto." });
    expect(errores?.porLinea).toEqual({ pie_fallo: { 1: "Línea 2: tiene un valor no válido." } });
    expect(errores?.generales).toEqual(["No es un JSON válido.", "plantilla_gen: Valor no válido."]);
    expect(leerErrores("texto", CAMPOS_MOCK)).toBeNull();
    expect(leerErrores({}, CAMPOS_MOCK)).toBeNull();
  });
});

describe("errores por línea de una lista", () => {
  it("conserva el índice de la línea y su largo real en vez de marcar todo el campo", () => {
    const errores = leerErrores(
      { errores: [{ campo: "pie_fallo.1", mensaje: "debe tener como máximo 200 caracteres; tiene 201." }, { campo: "pie_fallo.2", mensaje: "debe tener como máximo 200 caracteres; tiene 300." }] },
      CAMPOS_MOCK,
    );
    expect(errores?.porCampo).toEqual({});
    expect(errores?.porLinea).toEqual({
      pie_fallo: { 1: "Línea 2: debe tener como máximo 200 caracteres; tiene 201.", 2: "Línea 3: debe tener como máximo 200 caracteres; tiene 300." },
    });
    expect(cantidadErrores(errores ?? SIN_ERRORES)).toBe(2);
  });

  it("lleva el número de renglón del servidor (sin vacíos) al de la caja que ve el usuario", () => {
    const valores = con(VALORES_MOCK, "pie_auto", ["", "larga", "  ", "otra larga"]);
    const errores = leerErrores({ errores: [{ campo: "pie_auto.0", mensaje: "es larga." }, { campo: "pie_auto.1", mensaje: "es larga." }] }, CAMPOS_MOCK, valores);
    expect(Object.keys(errores?.porLinea.pie_auto ?? {})).toEqual(["1", "3"]);
    expect(errores?.porLinea.pie_auto?.[1]).toBe("Línea 2: es larga.");
    expect(errores?.porLinea.pie_auto?.[3]).toBe("Línea 4: es larga.");
  });

  it("deja el error de la lista entera (demasiadas líneas) en el campo", () => {
    const errores = leerErrores({ errores: [{ campo: "pie_fallo", mensaje: "debe tener como máximo 20 líneas; tiene 21." }] }, CAMPOS_MOCK);
    expect(errores?.porCampo).toEqual({ pie_fallo: "Debe tener como máximo 20 líneas; tiene 21." });
    expect(errores?.porLinea).toEqual({});
  });

  it("detecta por su cuenta las líneas y los textos que exceden el límite, ignorando los espacios sobrantes", () => {
    const valores = con(con(con(VALORES_MOCK, "pie_fallo", ["ok", "b".repeat(250), "  " + "c".repeat(200) + "  "]), "juez", "j".repeat(501)), "pie_auto", Array.from({ length: 21 }, (_, i) => `l${i}`));
    const errores = erroresDeLongitud(valores, CAMPOS_MOCK);
    expect(errores?.porLinea).toEqual({ pie_fallo: { 1: "Línea 2: debe tener como máximo 200 caracteres; tiene 250." } });
    expect(errores?.porCampo).toEqual({ juez: "Debe tener como máximo 500 caracteres; tiene 501.", pie_auto: "Debe tener como máximo 20 líneas; tiene 21." });
    expect(erroresDeLongitud(VALORES_MOCK, CAMPOS_MOCK)).toBeNull();
  });

  it("al editar una línea solo se quita el error de esa línea; si cambia el número de líneas, se quitan todos", () => {
    const antes = con(VALORES_MOCK, "pie_fallo", ["a".repeat(250), "ok", "b".repeat(300)]);
    const errores = { porCampo: {}, generales: [], porLinea: { pie_fallo: { 0: "Línea 1: larga.", 2: "Línea 3: larga." } } };
    const corregida = sinErroresEditados(errores, antes, con(antes, "pie_fallo", ["corta", "ok", "b".repeat(300)]));
    expect(corregida.porLinea).toEqual({ pie_fallo: { 2: "Línea 3: larga." } });
    expect(sinErroresEditados(errores, antes, con(antes, "pie_fallo", ["a".repeat(250), "ok"])).porLinea).toEqual({});
    expect(sinErroresEditados(errores, antes, antes)).toBe(errores);
    expect(sinErroresEditados(errores, antes, con(antes, "ciudad", "Cali"))).toBe(errores);
  });
});

describe("combinar lo que se editó con el formato que otro guardó", () => {
  const base = { valores: VALORES_MOCK, plantilla: "B" as const };

  it("conserva lo propio, toma lo ajeno y no marca choque cuando cada quien cambió un dato distinto", () => {
    const mio = { ...base, valores: con(VALORES_MOCK, "ciudad", "Pereira") };
    const vigente = { ...base, valores: con(VALORES_MOCK, "juez", "JUEZ DE LA OTRA PESTAÑA") };
    const { estado, choques } = combinarConElVigente(base, mio, vigente);
    expect(estado.valores).toEqual({ ...VALORES_MOCK, ciudad: "Pereira", juez: "JUEZ DE LA OTRA PESTAÑA" });
    expect(estado.plantilla).toBe("B");
    expect(choques).toEqual([]);
  });

  it("si los dos cambiaron el mismo dato con valores distintos, deja el propio y lo reporta", () => {
    const mio = { ...base, valores: con(VALORES_MOCK, "juez", "MI JUEZ") };
    const vigente = { ...base, valores: con(VALORES_MOCK, "juez", "SU JUEZ") };
    const { estado, choques } = combinarConElVigente(base, mio, vigente);
    expect(texto(estado.valores, "juez")).toBe("MI JUEZ");
    expect(choques).toEqual(["juez"]);
  });

  it("no reporta choque si los dos escribieron lo mismo", () => {
    const igual = { ...base, valores: con(VALORES_MOCK, "juez", "MISMO") };
    const { estado, choques } = combinarConElVigente(base, igual, igual);
    expect(esSucio(estado, igual)).toBe(false);
    expect(choques).toEqual([]);
  });

  it("compara las listas por contenido", () => {
    const mio = { ...base, valores: con(VALORES_MOCK, "pie_auto", ["una"]) };
    const vigente = { ...base, valores: con(VALORES_MOCK, "pie_auto", ["otra", "distinta"]) };
    const { estado, choques } = combinarConElVigente(base, mio, vigente);
    expect(lineas(estado.valores, "pie_auto")).toEqual(["una"]);
    expect(choques).toEqual(["pie_auto"]);
  });

  it("la plantilla cambiada aquí se conserva y la que no se tocó es la vigente", () => {
    expect(combinarConElVigente(base, { ...base, plantilla: "A" }, base).estado.plantilla).toBe("A");
    expect(combinarConElVigente(base, base, { ...base, plantilla: "A" }).estado.plantilla).toBe("A");
    expect(combinarConElVigente(base, { ...base, plantilla: "A" }, { ...base, plantilla: "A" })).toMatchObject({ estado: { plantilla: "A" }, choques: [] });
  });
});
