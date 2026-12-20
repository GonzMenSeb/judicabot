import { afterEach, describe, expect, it, vi } from "vitest";
import type { Bloque, CitaVista } from "../../api/contrato";
import { porcentaje } from "../../estado";
import {
  agruparBloques,
  casoOracion,
  claveCorreccionVista,
  claveDeCita,
  claveRevisados,
  construirIndice,
  construirRevision,
  dividirMotivos,
  filasJev,
  guardarRevisados,
  guardarCorreccionVista,
  humanizarAlerta,
  leerCorreccionVista,
  leerRevisados,
  marcasDelIndice,
  redaccionPorNodo,
  seccionesDeCitas,
  tituloDelCaso,
  unidadesDe,
} from "./datos";
import { APODERADOS_BORRADOR, ESTADO_BORRADOR, VISTA_BORRADOR } from "./mock";
import type { LlamadaBitacora } from "./tipos";

const claveDe = (id: string): string => claveDeCita(VISTA_BORRADOR.citas.find((c) => c.id === id)!);

const md = { impugnante_rol: "accionante", impugnante: "Marta", decision_a_quo: "negó el amparo" };

describe("valores de la ingesta", () => {
  it("conserva comillas escapadas y vuelve espacio los saltos", () => {
    const a = humanizarAlerta(
      "apertura",
      "En metadatos, campo accionadas, la ingesta extrajo ['O\\'Brien', 'a\\nb'] y el modelo leyó ['X']; se conserva el de la ingesta, verifique cuál es correcto.",
      false,
    );
    if (a.detalle?.tipo !== "comparar") throw new Error("falta el detalle");
    expect(a.detalle.lecturas[0]?.valores).toEqual(["O'Brien", "a b"]);
  });
});

describe("filasJev", () => {
  it("distingue coincide, difiere y sin comparar", () => {
    const filas = filasJev(
      {
        umbral: 0.8,
        preguntas: {
          sentido_fallo: { choice: "niega", confidence: 0.97 },
          sentido_clausula: { choice: "niega", confidence: 0.62 },
          rol_impugnante: { choice: "accionada", confidence: 0.9 },
        },
        coincide: { sentido: null, rol_impugnante: false },
      },
      md,
    );
    expect(filas.map((f) => f.estado)).toEqual(["sin_comparar", "difiere"]);
    expect(filas[0]?.motivo).toMatch(/62\s*%.*80\s*%/);
    expect(filas[0]?.borrador.principal).toBe("Negó el amparo");
    expect(filas[1]?.jev.principal).toBe("Accionada");
  });

  it("las filas que difieren llevan la ayuda y las no comparadas su explicación", () => {
    const filas = filasJev(
      {
        umbral: 0.8,
        preguntas: {
          sentido_fallo: { choice: "niega", confidence: 0.97 },
          sentido_clausula: { choice: "ampara", confidence: 0.9 },
          rol_impugnante: { choice: "accionada", confidence: 0.9 },
        },
        coincide: { sentido: false, rol_impugnante: false },
      },
      md,
    );
    expect(filas[0]?.motivo).toBe("Revise la frase del borrador que describe la decisión de primera instancia (I y III) antes de decidir.");
    expect(filas[1]?.motivo).toBe("Revise quién impugna en la sección IV.");
    const coinciden = filasJev(
      { umbral: 0.8, preguntas: { rol_impugnante: { choice: "accionante", confidence: 0.9 } }, coincide: { rol_impugnante: true } },
      md,
    );
    expect(coinciden[0]?.motivo).toBeNull();
  });

  it("nunca marca difiere cuando coincide es null y explica la lectura ausente", () => {
    const filas = filasJev(
      { umbral: 0.8, preguntas: { sentido_fallo: { choice: "ampara", confidence: 0.9 } }, coincide: { sentido: null, rol_impugnante: null } },
      md,
    );
    expect(filas).toHaveLength(1);
    expect(filas[0]?.estado).toBe("sin_comparar");
    expect(filas[0]?.motivo).toMatch(/Jev no pudo leer la frase del borrador/);
  });

  it("devuelve vacío sin lecturas y conserva claves desconocidas", () => {
    expect(filasJev(null, md)).toEqual([]);
    expect(filasJev({ preguntas: {} }, md)).toEqual([]);
    const filas = filasJev({ preguntas: { rol_impugnante: { choice: "tercero", confidence: 1 } }, coincide: { rol_impugnante: true } }, md);
    expect(filas[0]?.jev.principal).toBe("tercero");
    expect(filas[0]?.estado).toBe("coincide");
  });
});

describe("dividirMotivos", () => {
  it("parte tras el punto y descarta vacíos", () => {
    expect(dividirMotivos("Primero. Segundo; tercero. Cuarto.")).toEqual(["Primero. Segundo; tercero. Cuarto."]);
    expect(dividirMotivos("A.; B.;   C.")).toEqual(["A.", "B.", "C."]);
    expect(dividirMotivos("A.; ")).toEqual(["A."]);
    expect(dividirMotivos(null)).toEqual([]);
    expect(dividirMotivos("")).toEqual([]);
  });
});

describe("humanizarAlerta", () => {
  it("texto truncado: nota con el número en es-CO y origen de archivo", () => {
    const a = humanizarAlerta(
      "ingesta",
      "1a-007 007_007Respuesta_Anexos.pdf: texto truncado a 120000 caracteres para el LLM.",
      false,
    );
    expect(a).toMatchObject({
      nivel: "info",
      origen: "Archivo 1a-007",
      titulo: "El modelo leyó solo una parte de este documento",
      linea: "007_007Respuesta_Anexos.pdf",
      detalle: {
        tipo: "archivo",
        archivo: "007_007Respuesta_Anexos.pdf",
        nota: `Se le entregaron los primeros ${(120000).toLocaleString("es-CO")} caracteres; lo que sigue no se tuvo en cuenta al redactar.`,
      },
    });
    expect(a.detalle).toMatchObject({ nota: expect.stringContaining("120.000") });
  });

  it("páginas sin texto legible, en singular y plural", () => {
    const varias = humanizarAlerta("ingesta", "1a-002 002_Escrito.pdf (escrito_tutela): páginas sin texto legible: 3, 4.", false);
    expect(varias).toMatchObject({
      nivel: "info",
      origen: "Archivo 1a-002",
      titulo: "Páginas 3, 4 sin texto legible",
      detalle: { tipo: "archivo", archivo: "002_Escrito.pdf", nota: "El modelo no pudo leer esas páginas." },
    });
    const una = humanizarAlerta("ingesta", "1a-002 002_Escrito.pdf (escrito_tutela): páginas sin texto legible: 7.", false);
    expect(una.titulo).toBe("Página 7 sin texto legible");
    expect(una.detalle).toMatchObject({ nota: "El modelo no pudo leer esa página." });
  });

  it("extensión de antecedentes, con línea completa y origen de la apertura", () => {
    const a = humanizarAlerta("apertura", "antecedentes: tiene 1202 palabras, por encima del máximo esperado (510 a 1140).", false);
    expect(a).toEqual({
      nivel: "alerta",
      origen: "Apertura · II a IV",
      titulo: "Los antecedentes son más largos de lo esperado",
      linea: "1202 palabras; se esperaban entre 510 y 1140.",
      lineaCompleta: true,
      detalle: null,
    });
  });

  it("concordancia de cada campo de extensión, por encima y por debajo", () => {
    const t = (nodo: string, campo: string, lado: "encima del máximo" | "debajo del mínimo") =>
      humanizarAlerta(nodo, `${campo}: tiene 9 palabras, por ${lado} esperado (1 a 2).`, false).titulo;
    expect(t("apertura", "antecedentes", "debajo del mínimo")).toBe("Los antecedentes son más cortos de lo esperado");
    expect(t("apertura", "sentencia_impugnada", "encima del máximo")).toBe("La sentencia impugnada es más larga de lo esperado");
    expect(t("apertura", "sentencia_impugnada", "debajo del mínimo")).toBe("La sentencia impugnada es más corta de lo esperado");
    expect(t("apertura", "impugnacion", "encima del máximo")).toBe("La impugnación es más larga de lo esperado");
    expect(t("consideraciones", "consideraciones", "encima del máximo")).toBe("Las consideraciones son más largas de lo esperado");
    expect(t("consideraciones", "consideraciones", "debajo del mínimo")).toBe("Las consideraciones son más cortas de lo esperado");
    expect(t("caso_concreto", "caso concreto", "encima del máximo")).toBe("El caso concreto es más largo de lo esperado");
    expect(t("caso_concreto", "caso concreto", "debajo del mínimo")).toBe("El caso concreto es más corto de lo esperado");
  });

  it("campo de extensión desconocido", () => {
    const a = humanizarAlerta("apertura", "contestaciones: tiene 30 palabras, por debajo del mínimo esperado (50 a 80).", false);
    expect(a.titulo).toBe("Contestaciones: 30 palabras");
    expect(a.linea).toBe("30 palabras; se esperaban entre 50 y 80.");
  });

  it("origen de las consideraciones", () => {
    const a = humanizarAlerta("consideraciones", "consideraciones: tiene 9 palabras, por debajo del mínimo esperado (1 a 2).", false);
    expect(a.origen).toBe("Consideraciones · V");
  });

  it("metadatos con dos lecturas en listas de Python", () => {
    const a = humanizarAlerta(
      "apertura",
      "En metadatos, campo accionadas, la ingesta extrajo ['EPS HORIZONTE SALUD S.A.S.', 'SUPERINTENDENCIA NACIONAL DE SALUD'] y el modelo leyó ['EPS Horizonte Salud S.A.S.', 'Superintendencia Nacional de Salud – Supersalud']; se conserva el de la ingesta, verifique cuál es correcto.",
      false,
    );
    expect(a).toEqual({
      nivel: "alerta",
      origen: "Apertura · II a IV",
      titulo: "Accionadas: dos lecturas distintas",
      linea: "Se conservó la que se extrajo del expediente.",
      lineaCompleta: false,
      detalle: {
        tipo: "comparar",
        lecturas: [
          { etiqueta: "Extraído del expediente · se conservó", valores: ["EPS HORIZONTE SALUD S.A.S.", "SUPERINTENDENCIA NACIONAL DE SALUD"] },
          { etiqueta: "Leído por el modelo", valores: ["EPS Horizonte Salud S.A.S.", "Superintendencia Nacional de Salud – Supersalud"] },
        ],
      },
    });
  });

  it("metadatos con valores simples, con comillas dobles y con campos con nombre propio", () => {
    const a = humanizarAlerta(
      "apertura",
      `En metadatos, campo juzgado_a_quo, la ingesta extrajo 'Juzgado 9' y el modelo leyó "Juzgado d'Or"; se conserva el de la ingesta, verifique cuál es correcto.`,
      false,
    );
    expect(a.titulo).toBe("Juzgado de primera instancia: dos lecturas distintas");
    expect(a.detalle).toMatchObject({
      lecturas: [
        { valores: ["Juzgado 9"] },
        { valores: ["Juzgado d'Or"] },
      ],
    });
    const rol = humanizarAlerta(
      "apertura",
      "En metadatos, campo impugnante_rol, la ingesta extrajo accionante y el modelo leyó accionada; se conserva el de la ingesta, verifique cuál es correcto.",
      false,
    );
    expect(rol.titulo).toBe("Calidad de quien impugna: dos lecturas distintas");
    expect(rol.detalle).toMatchObject({ lecturas: [{ valores: ["accionante"] }, { valores: ["accionada"] }] });
    const otro = humanizarAlerta(
      "apertura",
      "En metadatos, campo cui_2a, la ingesta extrajo 'a' y el modelo leyó 'b'; se conserva el de la ingesta, verifique cuál es correcto.",
      false,
    );
    expect(otro.titulo).toBe("Cui 2a: dos lecturas distintas");
  });

  it("formato desconocido: BLOQUEA es mal y el resto es alerta, con el mensaje completo", () => {
    const largo = "Jev lee el sentido del fallo como 'niega' (97 %); verifique decision_a_quo.";
    expect(humanizarAlerta("apertura", largo, false)).toEqual({
      nivel: "alerta",
      origen: "Apertura · II a IV",
      titulo: largo,
      linea: null,
      lineaCompleta: false,
      detalle: null,
    });
    const bloquea = humanizarAlerta("consideraciones", "La cita c3 (sentencia T-999 de 2019) fue rechazada: no aparece.", true);
    expect(bloquea).toMatchObject({
      nivel: "mal",
      origen: "Consideraciones · V",
      titulo: "La cita c3 (sentencia T-999 de 2019) fue rechazada: no aparece.",
      linea: expect.stringContaining("«Pedir correcciones»"),
      detalle: null,
    });
  });

  it("traduce el mínimo de citas para el despacho y orienta a pedir correcciones", () => {
    const minimo =
      "Las consideraciones tienen 1 cita verificada; se exigen al menos 2 (propuestas: 2; rechazadas: 1; para revisar: 0, que no cuentan). " +
      "Citas que no cuentan:\n- Cita c2 (SU-082 de 1995, rechazada): el pasaje no se localizó.\n" +
      "Regla: cada cita es un fragmento literal de la ratio decidendi. Sustituya las citas rechazadas o insuficientes por otras que cumplan la regla y no acorte el fragmento para que pase.";
    const item = humanizarAlerta("consideraciones", minimo, true);
    expect(item.nivel).toBe("mal");
    expect(item.titulo).toBe("Las consideraciones tienen 1 cita verificada y se exigen al menos 2. Citas que no cuentan: c2 (SU-082 de 1995, rechazada).");
    expect(item.titulo).not.toMatch(/Regla|Sustituya|no acorte/);
    expect(item.linea).toContain("«Pedir correcciones»");
    expect(item.linea).toContain("rehacer las consideraciones");
  });

  it("explica el agotamiento de intentos sin el nombre interno del nodo", () => {
    const item = humanizarAlerta("consideraciones", "Se agotaron los 3 intentos de consideraciones sin resolver los errores bloqueantes; revise manualmente.", false);
    expect(item).toMatchObject({ nivel: "alerta", titulo: "El sistema agotó sus 3 intentos con las consideraciones" });
    expect(item.linea).toContain("Corregir antes de firmar");
  });

  it("nodos sin secciones usan solo su etiqueta", () => {
    expect(humanizarAlerta("documentos_caso", "algo raro", false).origen).toBe("Documentos");
    expect(humanizarAlerta("ingesta", "algo raro", false).origen).toBe("Archivo");
    expect(humanizarAlerta("otro_nodo", "algo raro", false).origen).toBe("Otro nodo");
  });
});

describe("seccionesDeCitas y marcasDelIndice", () => {
  it("asocia cada cita con el título en oración de su sección", () => {
    expect(seccionesDeCitas(VISTA_BORRADOR)).toEqual({
      c1: "V. Consideraciones",
      c2: "V. Consideraciones",
      c3: "V. Consideraciones",
    });
  });

  it("cita sin sección da cadena vacía", () => {
    const vista = structuredClone(VISTA_BORRADOR);
    for (const p of vista.paginas) for (const b of p.bloques) if (b.segmentos.some((s) => s.cita_id === "c1")) b.seccion = null;
    expect(seccionesDeCitas(vista).c1).toBe("");
  });

  it("marca la sección y el último subtítulo, con mal si hay una rechazada", () => {
    expect(marcasDelIndice(VISTA_BORRADOR)).toEqual({
      consideraciones: { n: 2, mal: true },
      "consideraciones-5": { n: 1, mal: false },
      "consideraciones-9": { n: 1, mal: true },
    });
  });

  it("cuenta cada cita una sola vez aunque aparezca en varios segmentos de la sección", () => {
    const vista = structuredClone(VISTA_BORRADOR);
    for (const p of vista.paginas)
      for (const b of p.bloques) {
        const i = b.segmentos.findIndex((s) => s.cita_id === "c2");
        if (i >= 0) b.segmentos.splice(i, 0, { ...b.segmentos[i]! });
      }
    expect(marcasDelIndice(vista)).toEqual(marcasDelIndice(VISTA_BORRADOR));
  });

  it("cuenta una vez los nombres de abogados por revisar o no verificados, con el estado de /apoderados", () => {
    const porId = new Map(APODERADOS_BORRADOR.apoderados.map((a) => [a.id, a]));
    const marcas = marcasDelIndice(VISTA_BORRADOR, porId);
    expect(marcas["antecedentes-del-caso"]).toEqual({ n: 2, mal: true, apoderados: 2 });
    // Las citas siguen igual: los abogados verificados no marcan nada.
    expect(marcas.consideraciones).toEqual({ n: 2, mal: true });
    const verdes = new Map([...porId].map(([id, a]) => [id, { ...a, estado: "verificado" as const }]));
    expect(marcasDelIndice(VISTA_BORRADOR, verdes)["antecedentes-del-caso"]).toBeUndefined();
    const ambar = new Map([...porId].map(([id, a]) => [id, { ...a, estado: "revisar" as const }]));
    expect(marcasDelIndice(VISTA_BORRADOR, ambar)["antecedentes-del-caso"]).toEqual({ n: 3, mal: false, apoderados: 3 });
  });

  it("sin el estado de los apoderados sus nombres no marcan el índice", () => {
    expect(marcasDelIndice(VISTA_BORRADOR)["antecedentes-del-caso"]).toBeUndefined();
  });

  it("sin citas por revisar no hay marcas", () => {
    const vista = { ...VISTA_BORRADOR, citas: VISTA_BORRADOR.citas.map((c): CitaVista => ({ ...c, estado: "verificada" })) };
    expect(marcasDelIndice(vista)).toEqual({});
  });
});

describe("construirIndice", () => {
  it("marca como anexo los títulos sin numeral romano", () => {
    const entradas = construirIndice(VISTA_BORRADOR);
    expect(entradas.find((e) => e.id === "consideraciones")).toMatchObject({ titulo: "V. Consideraciones", sub: false, anexo: false });
    expect(entradas.find((e) => e.id === "informe-de-citas")).toMatchObject({ titulo: "Informe de citas", sub: false, anexo: true });
    expect(entradas.find((e) => e.id === "alertas-por-nodo")?.anexo).toBe(true);
    expect(entradas.find((e) => e.id === "consideraciones-5")).toMatchObject({ sub: true, anexo: false });
  });
});

describe("construirRevision", () => {
  const secciones = seccionesDeCitas(VISTA_BORRADOR);
  const jev = filasJev(ESTADO_BORRADOR.resumen?.jev_metadatos, ESTADO_BORRADOR.resumen?.metadatos);
  const items = construirRevision(VISTA_BORRADOR.citas, ESTADO_BORRADOR.resumen?.alertas, jev, secciones);

  it("ordena por nivel y, dentro de cada uno, citas, Jev y alertas", () => {
    const { ingesta = [], apertura = [] } = (ESTADO_BORRADOR.resumen?.alertas ?? {}) as Record<string, string[]>;
    expect(items.map((i) => [i.nivel, i.clave])).toEqual([
      ["mal", claveDe("c3")],
      ["alerta", claveDe("c2")],
      ["alerta", "jev-sentido"],
      ["alerta", `alerta-apertura-${apertura[1]}`],
      ["alerta", `alerta-apertura-${apertura[2]}`],
      ["info", `alerta-ingesta-${ingesta[0]}`],
      ["info", `alerta-ingesta-${ingesta[1]}`],
      ["ok", claveDe("c1")],
      ["ok", "jev-rol"],
    ]);
  });

  it("las claves dependen del contenido: no cambian si cambia el orden de las alertas", () => {
    const alertas = { apertura: ["ALERTA: uno", "ALERTA: dos"], ingesta: ["x"] };
    const invertidas = { ingesta: ["x"], apertura: ["ALERTA: dos", "ALERTA: uno"] };
    const claves = (a: unknown) => construirRevision([], a as never, [], {}).map((i) => i.clave).sort();
    expect(claves(alertas)).toEqual(["alerta-apertura-ALERTA: dos", "alerta-apertura-ALERTA: uno", "alerta-ingesta-x"]);
    expect(claves(invertidas)).toEqual(claves(alertas));
  });

  it("quita los elementos con una clave repetida", () => {
    const r = construirRevision([], { apertura: ["ALERTA: igual", "ALERTA: igual", "ALERTA: otra"] }, [], {});
    expect(r.map((i) => i.clave)).toEqual(["alerta-apertura-ALERTA: igual", "alerta-apertura-ALERTA: otra"]);
  });

  it("la clave de una cita incluye su sentencia: si una corrección reasigna los ids, lo revisado no pasa a otra sentencia", () => {
    const antes: CitaVista = { id: "c2", texto: "t", fuente: "sentencia T-200 de 2022", cobertura: 0.9, estado: "revisar", detalle: null };
    const despues: CitaVista = { ...antes, fuente: "sentencia T-300 de 2023" };
    const revisados = new Set(construirRevision([antes], null, [], {}).map((i) => i.clave));
    const vigentes = construirRevision([despues], null, [], {}).map((i) => i.clave);
    expect(vigentes.some((k) => revisados.has(k))).toBe(false);
    expect(construirRevision([{ ...antes }], null, [], {}).map((i) => i.clave).every((k) => revisados.has(k))).toBe(true);
  });

  it("la clave de una cita incluye su estado", () => {
    const base: CitaVista = { id: "c9", texto: "t", fuente: "f", cobertura: 0.9, estado: "verificada", detalle: null };
    const clave = (c: CitaVista) => construirRevision([c], null, [], {})[0]?.clave;
    expect(clave(base)).toMatch(/^cita-c9-verificada-.+-f$/);
    expect(clave({ ...base, estado: "rechazada" })).toMatch(/^cita-c9-rechazada-.+-f$/);
    expect(clave({ ...base, estado: "rechazada" })).not.toBe(clave(base));
  });

  it("pliega la alerta de la cita rechazada y la de Jev que ya muestra su fila", () => {
    const textos = items.map((i) => i.titulo);
    expect(textos.some((t) => t.startsWith("La cita c3"))).toBe(false);
    expect(textos.some((t) => t.startsWith("Jev lee"))).toBe(false);
  });

  it("describe las citas con origen, línea y detalle", () => {
    const c1 = items.find((i) => i.clave === claveDe("c1"));
    expect(c1).toMatchObject({
      nivel: "ok",
      origen: "Cita · V. Consideraciones",
      titulo: "Sentencia T-760 de 2008, M.P. Manuel José Cepeda Espinosa",
      linea: `Verificada · cobertura ${porcentaje(0.98)}`,
      marca: { tipo: "cita", id: "c1" },
      detalle: { tipo: "cita", motivos: [] },
    });
    const c2 = items.find((i) => i.clave === claveDe("c2"));
    expect(c2?.linea).toBe("La cobertura del fragmento citado es 71 %. Compare con la relatoría antes de firmar.");
    expect(items.find((i) => i.clave === claveDe("c3"))?.linea).toBe("No aparece en el dataset de la Corte Constitucional.");
  });

  it("la cita que el juez confirmó cuenta como comprobada pero su línea dice quién la confirmó", () => {
    const citas: CitaVista[] = [
      { id: "z8", texto: "t", fuente: "sentencia T-1 de 2020", cobertura: 0.6, estado: "verificada", detalle: "Confirmada por el juez: lo aceptó.", confirmada: true },
    ];
    const [item] = construirRevision(citas, null, [], {});
    expect(item).toMatchObject({ nivel: "ok", linea: "Confirmada por el juez · pasaje que eligió el sistema" });
  });

  it("cita sin motivos usa la etiqueta del estado y sin fuente usa el id", () => {
    const citas: CitaVista[] = [{ id: "z9", texto: "t", fuente: "", cobertura: null, estado: "revisar", detalle: null }];
    const [item] = construirRevision(citas, null, [], {});
    expect(item).toMatchObject({ clave: expect.stringMatching(/^cita-z9-revisar-.+-$/), origen: "Cita", titulo: "z9", linea: "Con alerta", nivel: "alerta" });
  });

  it("describe las filas de Jev", () => {
    const sentido = items.find((i) => i.clave === "jev-sentido");
    expect(sentido).toMatchObject({
      nivel: "alerta",
      origen: "Jev · no coincide",
      titulo: "Sentido del fallo de primera instancia",
      linea: "Borrador: Declaró improcedente la acción de tutela · Jev: Niega el amparo",
      detalle: { tipo: "jev" },
      marca: null,
    });
    expect(items.find((i) => i.clave === "jev-rol")?.origen).toBe("Jev · coincide");
  });

  it("Jev sin comparar es info y los datos faltantes se rotulan", () => {
    const fila = {
      id: "x",
      etiqueta: "X",
      borrador: { principal: null, secundario: null },
      jev: { principal: null, confianza: null, nota: null },
      estado: "sin_comparar" as const,
      motivo: null,
    };
    const [item] = construirRevision([], null, [fila], {});
    expect(item).toMatchObject({ nivel: "info", origen: "Jev · sin comparar", linea: "Borrador: Sin dato · Jev: Sin lectura" });
  });

  it("sin filas de Jev conserva la alerta de Jev como fila de revisión", () => {
    const sinJev = construirRevision([], ESTADO_BORRADOR.resumen?.alertas, [], {});
    expect(sinJev.some((i) => i.titulo.startsWith("Jev lee"))).toBe(true);
  });

  it("alerta de una cita que no existe se conserva", () => {
    const r = construirRevision([], { consideraciones: ["BLOQUEA: La cita c9 (sentencia X) fue rechazada: no aparece."] }, [], {});
    expect(r).toHaveLength(1);
    expect(r[0]).toMatchObject({ nivel: "mal", clave: "alerta-consideraciones-BLOQUEA: La cita c9 (sentencia X) fue rechazada: no aparece." });
  });

  it("acepta alertas como lista y quita los prefijos", () => {
    const lista = construirRevision([], ["ALERTA: x", "BLOQUEA: y"], [], {});
    expect(lista.map((i) => [i.titulo, i.nivel, i.origen])).toEqual([
      ["y", "mal", "Archivo"],
      ["x", "alerta", "Archivo"],
    ]);
  });

  it("pone citas, Jev y alertas en el grupo de citas y las alertas de apoderados en el suyo", () => {
    const r = construirRevision(
      VISTA_BORRADOR.citas,
      { apertura: ["ALERTA: x"], apoderados: ["ALERTA: Según el modelo, la Clínica actúa por medio de abogado, pero no se pudo comprobar."] },
      [],
      {},
    );
    const claves = new Map(VISTA_BORRADOR.citas.map((c) => [c.id, claveDeCita(c)]));
    expect(r.filter((i) => i.grupo === "apoderados").map((i) => [i.clave, i.origen, i.nivel])).toEqual([
      ["alerta-apoderados-ALERTA: Según el modelo, la Clínica actúa por medio de abogado, pero no se pudo comprobar.", "Apoderados", "alerta"],
    ]);
    expect(r.filter((i) => i.grupo === "citas").map((i) => i.clave)).toEqual([claves.get("c3"), claves.get("c2"), "alerta-apertura-ALERTA: x", claves.get("c1")]);
  });

  it("la clave de una cita depende de su texto: una cita nueva con la misma sentencia y el mismo estado no hereda el «Revisado»", () => {
    const antes: CitaVista = { id: "c1", texto: "Pasaje que el modelo escribió antes de la corrección.", fuente: "T-200/22", cobertura: 0.7, estado: "revisar", detalle: "Solo el 70%." };
    const clave = (c: CitaVista) => construirRevision([c], null, [], {})[0]!.clave;
    expect(clave({ ...antes })).toBe(clave(antes));
    expect(clave({ ...antes, texto: "Otro pasaje de la misma sentencia." })).not.toBe(clave(antes));
    expect(clave({ ...antes, texto: antes.texto.replace("antes", "ahora") })).not.toBe(clave(antes));
    expect(clave({ ...antes, estado: "rechazada" })).not.toBe(clave(antes));
  });

  it("tolera alertas ausentes", () => {
    expect(construirRevision([], undefined, [], {})).toEqual([]);
    expect(construirRevision([], {}, [], {})).toEqual([]);
    expect(construirRevision([], null, [], {})).toEqual([]);
  });
});

describe("construirRevision, alertas", () => {
  const citas = VISTA_BORRADOR.citas;
  const claves = (a: unknown) => construirRevision(citas, a as never, [], {}).filter((i) => i.clave.startsWith("alerta-"));

  it("pliega solo los avisos de cita rechazada o por revisar", () => {
    expect(claves({ consideraciones: ["BLOQUEA: La cita c3 (sentencia T-999 de 2019) fue rechazada: no aparece.", "ALERTA: La cita c2 (SU-508) requiere revisión: baja."] })).toEqual([]);
  });

  it("conserva el aviso de cita sin marcador", () => {
    expect(claves({ consideraciones: ["BLOQUEA: La cita c1 (T-760 de 2008) no se usa en ningún marcador del texto."] })).toHaveLength(1);
  });

  it("acepta un texto suelto por nodo y no falla con elementos nulos", () => {
    expect(claves({ apertura: "ALERTA: algo pasó" })).toHaveLength(1);
    expect(claves({ apertura: ["ALERTA: algo pasó", null, 3] })).toHaveLength(2);
    expect(claves(["ALERTA: uno", null])).toHaveLength(1);
  });
});

describe("alertas de formato desconocido", () => {
  const titulos = (alertas: unknown) =>
    construirRevision([], alertas as never, [], {}).map((i) => i.titulo);

  it("no produce [object Object], títulos vacíos ni una fila por carácter", () => {
    expect(titulos([{ a: 1 }])).toEqual(['{"a":1}']);
    expect(titulos({ apertura: [{ x: 1 }] })).toEqual(['{"x":1}']);
    expect(titulos(["", "ALERTA: x"])).toEqual(["x"]);
    expect(titulos("hola")).toEqual(["hola"]);
    expect(titulos({ apertura: "una sola" })).toEqual(["una sola"]);
  });
});

describe("revisados", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  const SHA = "a".repeat(64);
  const OTRA_SHA = "b".repeat(64);

  it("arma la clave solo con el caso", () => {
    expect(claveRevisados("c1")).toBe("judicabot:revisados:c1");
  });

  it("ida y vuelta", () => {
    const clave = claveRevisados("c1");
    expect(leerRevisados(clave).size).toBe(0);
    guardarRevisados(clave, new Set(["cita-c1-verificada", "jev-rol"]));
    expect([...leerRevisados(clave)].sort()).toEqual(["cita-c1-verificada", "jev-rol"]);
  });

  it("tras una corrección, la cita que el modelo vuelve a escribir (misma sentencia y estado, otro texto) sale como pendiente", () => {
    const clave = claveRevisados("c1");
    const cita = (texto: string): CitaVista => ({ id: "c3", texto, fuente: "T-200/22", cobertura: 0.7, estado: "revisar", detalle: null });
    const antes = construirRevision([cita("Primer pasaje.")], null, [], {});
    guardarRevisados(clave, new Set(antes.map((i) => i.clave)), new Set(antes.map((i) => i.clave)));
    const despues = construirRevision([cita("Segundo pasaje.")], null, [], {});
    const vigentes = new Set(despues.map((i) => i.clave));
    expect(leerRevisados(clave, vigentes).size).toBe(0);
    const igual = construirRevision([cita("Primer pasaje.")], null, [], {});
    expect([...leerRevisados(clave, new Set(igual.map((i) => i.clave)))]).toEqual(antes.map((i) => i.clave));
  });

  it("JSON corrupto, valor que no es arreglo de cadenas o getItem que lanza dan vacío", () => {
    const clave = claveRevisados("c1");
    localStorage.setItem(clave, "{no es json");
    expect(leerRevisados(clave).size).toBe(0);
    localStorage.setItem(clave, '{"a":1}');
    expect(leerRevisados(clave).size).toBe(0);
    localStorage.setItem(clave, '["a", 2]');
    expect(leerRevisados(clave).size).toBe(0);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("bloqueado");
    });
    expect(leerRevisados(clave).size).toBe(0);
  });

  it("al leer descarta lo que ya no está entre los elementos vigentes", () => {
    const clave = claveRevisados("c1");
    localStorage.setItem(clave, JSON.stringify(["cita-c1-verificada", "cita-c2-revisar", "alerta-apertura-vieja"]));
    expect([...leerRevisados(clave, new Set(["cita-c1-verificada", "alerta-apertura-nueva"]))]).toEqual(["cita-c1-verificada"]);
    expect(leerRevisados(clave).size).toBe(3);
  });

  it("al guardar descarta lo que ya no está entre los elementos vigentes", () => {
    const clave = claveRevisados("c1");
    guardarRevisados(clave, new Set(["a", "b", "c"]), new Set(["b", "c", "d"]));
    expect(JSON.parse(localStorage.getItem(clave) ?? "null")).toEqual(["b", "c"]);
  });

  it("sin elementos vigentes (aún no se leyeron las alertas) no poda nada", () => {
    const clave = claveRevisados("c1");
    guardarRevisados(clave, new Set(["alerta-apertura-x", "cita-c1-verificada"]));
    expect([...leerRevisados(clave)].sort()).toEqual(["alerta-apertura-x", "cita-c1-verificada"]);
  });

  it("guardar borra solo los revisados antiguos (con sha) del mismo caso y respeta los demás", () => {
    localStorage.setItem(`${claveRevisados("c1")}:${SHA}`, '["a"]');
    localStorage.setItem(`${claveRevisados("c1")}:${OTRA_SHA}`, '["a"]');
    localStorage.setItem(`${claveRevisados("c2")}:${SHA}`, '["a"]');
    localStorage.setItem(claveRevisados("c2"), '["x"]');
    localStorage.setItem(claveRevisados("c10"), '["y"]');
    localStorage.setItem("otra", "x");
    guardarRevisados(claveRevisados("c1"), new Set(["b"]));
    expect(localStorage.getItem(`${claveRevisados("c1")}:${SHA}`)).toBeNull();
    expect(localStorage.getItem(`${claveRevisados("c1")}:${OTRA_SHA}`)).toBeNull();
    expect(localStorage.getItem(`${claveRevisados("c2")}:${SHA}`)).not.toBeNull();
    expect(localStorage.getItem(claveRevisados("c2"))).toBe('["x"]');
    expect(localStorage.getItem(claveRevisados("c10"))).toBe('["y"]');
    expect(localStorage.getItem("otra")).toBe("x");
    expect([...leerRevisados(claveRevisados("c1"))]).toEqual(["b"]);
  });

  it("guardar no toca las claves de otros casos cuyo id empieza igual", () => {
    localStorage.setItem(`${claveRevisados("c1:x")}`, '["z"]');
    guardarRevisados(claveRevisados("c1"), new Set(["b"]));
    expect(localStorage.getItem(claveRevisados("c1:x"))).toBe('["z"]');
  });

  it("guardar no lanza si el almacenamiento falla", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("lleno");
    });
    expect(() => guardarRevisados("k", new Set(["a"]))).not.toThrow();
  });
});

describe("unidadesDe", () => {
  const bloque = (id: string, tipo: Bloque["tipo"], fuente?: Bloque["fuente"]): Bloque => ({ id, tipo, origen: "modelo", seccion: null, segmentos: [{ texto: id }], fuente: fuente ?? null });
  const vista = (...paginas: Bloque[][]) => ({ tipo: "borrador" as const, sha256: "x", citas: [], indice: [], paginas: paginas.map((bloques) => ({ bloques })) });
  const f = (pieza: string, parrafo: number) => ({ pieza, parrafo });

  it("sin fuentes no hay unidades", () => {
    expect(unidadesDe(vista([bloque("a", "parrafo"), bloque("b", "titulo")])).size).toBe(0);
  });

  it("agrupa bloques consecutivos con la misma pieza y párrafo, también entre páginas", () => {
    const u = unidadesDe(vista([bloque("a", "parrafo", f("p", 0)), bloque("b", "parrafo", f("p", 0))], [bloque("c", "parrafo", f("p", 0)), bloque("d", "parrafo", f("p", 1))]));
    expect([...new Set(u.values())].map((x) => [x.clave, x.pieza, x.parrafo, x.ids])).toEqual([
      ["p#0", "p", 0, ["a", "b", "c"]],
      ["p#1", "p", 1, ["d"]],
    ]);
    expect(u.get("a")).toBe(u.get("c"));
    expect(u.get("c")).not.toBe(u.get("d"));
  });

  it("la cita en bloque sin fuente que sigue a una unidad se suma a ella, también entre sus partes", () => {
    const u = unidadesDe(
      vista([bloque("a", "parrafo", f("p", 0)), bloque("q", "cita_bloque"), bloque("b", "parrafo", f("p", 0)), bloque("r", "cita_bloque"), bloque("c", "parrafo", f("p", 1))]),
    );
    expect(u.get("a")?.ids).toEqual(["a", "q", "b", "r"]);
    expect(u.get("c")?.ids).toEqual(["c"]);
  });

  it("un bloque sin fuente que no es cita en bloque corta la unidad", () => {
    const u = unidadesDe(vista([bloque("a", "parrafo", f("p", 0)), bloque("x", "parrafo"), bloque("b", "parrafo", f("p", 0))]));
    expect(u.has("x")).toBe(false);
    expect(u.get("a")).not.toBe(u.get("b"));
    expect(unidadesDe(vista([bloque("q", "cita_bloque"), bloque("a", "parrafo", f("p", 0))])).has("q")).toBe(false);
  });

  it("ignora los pies y distingue piezas con el mismo párrafo", () => {
    const u = unidadesDe(vista([bloque("a", "parrafo", f("p", 0)), bloque("pie", "pie"), bloque("b", "parrafo", f("q", 0))]));
    expect(u.has("pie")).toBe(false);
    expect(u.get("a")).not.toBe(u.get("b"));
    expect(unidadesDe(VISTA_BORRADOR).size).toBe(16);
  });
});

describe("utilidades", () => {
  it("agrupa filas de tabla y viñetas consecutivas", () => {
    const b = (id: string, tipo: Bloque["tipo"]): Bloque => ({ id, tipo, origen: "plantilla", seccion: null, segmentos: [] });
    const grupos = agruparBloques([b("1", "parrafo"), b("2", "tabla"), b("3", "tabla"), b("4", "parrafo"), b("5", "lista"), b("6", "lista")]);
    expect(grupos.map((g) => g.tipo)).toEqual(["bloque", "tabla", "bloque", "lista"]);
    expect(grupos[1] && "bloques" in grupos[1] && grupos[1].bloques.length).toBe(2);
  });

  it("pasa a oración los títulos en mayúsculas", () => {
    expect(casoOracion("II. ANTECEDENTES DEL CASO")).toBe("II. Antecedentes del caso");
    expect(casoOracion("La salud y la continuidad")).toBe("La salud y la continuidad");
  });

  it("deriva el título del caso", () => {
    expect(tituloDelCaso("c1", { accionante: "A", accionadas: ["B", "C"] })).toBe("A c. B, C");
    expect(tituloDelCaso("c1", null)).toBe("c1");
  });
});

describe("redaccionPorNodo", () => {
  const llamada = (nodo: string, pedido: string, efectivo: string | null, extra: Partial<LlamadaBitacora> = {}): LlamadaBitacora => ({
    nodo,
    intento: 1,
    proveedor: "anthropic",
    modelo_pedido: pedido,
    modelo_efectivo: efectivo,
    ...extra,
  });

  it("toma el modelo de la última llamada de cada nodo, en el orden de las secciones", () => {
    const filas = redaccionPorNodo([
      llamada("consideraciones", "claude-sonnet-5-5", "claude-sonnet-5-5"),
      llamada("apertura", "claude-haiku-5-5", "claude-haiku-5-5"),
      llamada("apertura", "claude-sonnet-5-5", "claude-sonnet-5-5", { intento: 2 }),
    ]);
    expect(filas).toEqual([
      { nodo: "apertura", secciones: "Secciones II a IV", modelo: "Sonnet 5.5", pedido: null },
      { nodo: "consideraciones", secciones: "Sección V", modelo: "Sonnet 5.5", pedido: null },
    ]);
  });

  it("ignora las lecturas de Jev y los nodos que no escriben el borrador", () => {
    const filas = redaccionPorNodo([
      llamada("roles", "jev-1", "jev-1", { proveedor: "jev" }),
      llamada("apertura", "jev-1", "jev-1", { proveedor: "jev" }),
      llamada("caso_concreto", "claude-sonnet-5-5", "claude-sonnet-5-5"),
    ]);
    expect(filas).toEqual([]);
  });

  it("indica lo pedido solo cuando el modelo efectivo es otro y quita el sufijo de fecha", () => {
    const filas = redaccionPorNodo([
      llamada("apertura", "claude-haiku-5-5", "claude-sonnet-5-5"),
      llamada("consideraciones", "claude-sonnet-5-5", "claude-sonnet-5-5-20261001"),
    ]);
    expect(filas[0]).toMatchObject({ modelo: "Sonnet 5.5", pedido: "Haiku 5.5" });
    expect(filas[1]).toMatchObject({ modelo: "Sonnet 5.5", pedido: null });
  });

  it("usa el modelo pedido si no hay efectivo y tolera la bitácora ausente", () => {
    expect(redaccionPorNodo([llamada("apertura", "claude-opus-5-5", null)])[0]).toMatchObject({ modelo: "Opus 5.5", pedido: null });
    expect(redaccionPorNodo(undefined)).toEqual([]);
    expect(redaccionPorNodo(null)).toEqual([]);
    expect(redaccionPorNodo([])).toEqual([]);
  });
});

describe("corrección ya vista", () => {
  it("arma la clave solo con el caso", () => {
    expect(claveCorreccionVista("c1")).toBe("judicabot:correccion-vista:c1");
  });

  it("ida y vuelta, por caso", () => {
    expect(leerCorreccionVista("c1")).toBeNull();
    guardarCorreccionVista("c1", "2026-11-17T10:00:00+00:00");
    expect(leerCorreccionVista("c1")).toBe("2026-11-17T10:00:00+00:00");
    expect(leerCorreccionVista("c2")).toBeNull();
  });

  it("un valor que no es una cadena o un getItem que lanza dan null; un setItem que lanza no rompe", () => {
    localStorage.setItem(claveCorreccionVista("c1"), "{no es json");
    expect(leerCorreccionVista("c1")).toBeNull();
    localStorage.setItem(claveCorreccionVista("c1"), "42");
    expect(leerCorreccionVista("c1")).toBeNull();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("bloqueado");
    });
    expect(leerCorreccionVista("c1")).toBeNull();
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("bloqueado");
    });
    expect(() => guardarCorreccionVista("c1", "x")).not.toThrow();
  });
});
