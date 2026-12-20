import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mensajeServidor } from "../../api/cliente";
import type { AjusteGuardado, PreferenciasIa, ProveedorVista, ProveedoresEstado } from "../../api/contrato";
import { estadoServidor as senalServidor, toasts } from "../../estado";
import { Configuracion } from "../../rutas/Configuracion";
import { coincidir, configuracion, ruta } from "../../rutas/router";
import InteligenciaArtificial from "./index";

const base = (): PreferenciasIa => ({
  proveedor: "anthropic",
  modelo: "claude-sonnet-5-5",
  modelos: ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"],
  gemini: { modelo: "gemini-4-argon", razonamiento: "high" },
  modelos_gemini: ["gemini-4-argon", "gemini-4-carbon", "gemini-4-hydrogen"],
  razonamientos_gemini: {
    "gemini-4-argon": ["low", "medium", "high"],
    "gemini-4-carbon": ["low", "medium", "high"],
    "gemini-4-hydrogen": ["low", "medium", "high", "xhigh"],
  },
  api_key: true,
  gemini_key: false,
  jev_key: false,
  jev_key_invalida: false,
  jev: { modo: "apagado", umbral: 0.9 },
  effort: "high",
  max_tokens: 64000,
  max_retries: 1,
  guia_esfuerzo: {
    "claude-haiku-5-5": {
      recomendado: "high",
      riesgos: {
        xhigh: { nivel: "alto", alternativa: "high", aviso: "Con Haiku 5.5 y esfuerzo xhigh, la redacción de un expediente grande puede agotar el tope de salida. Para este modelo se recomienda high." },
        high: { nivel: "poco_margen", alternativa: "medium", aviso: "Con Haiku 5.5 y esfuerzo high, la redacción de un expediente grande deja poco margen bajo el tope de salida." },
      },
    },
  },
  origen: {},
  aviso: null,
});

interface Respuesta {
  estado?: number;
  cuerpo: unknown;
}
type Manejador = (cuerpo: unknown) => Respuesta;

function simular(rutas: Record<string, Manejador>) {
  const llamadas: { clave: string; cuerpo: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (ruta: string, init?: RequestInit) => {
      const clave = `${init?.method ?? "GET"} ${ruta}`;
      const cuerpo = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      llamadas.push({ clave, cuerpo });
      const manejador = rutas[clave];
      if (!manejador) throw new Error(`sin simulación para ${clave}`);
      const r = manejador(cuerpo);
      return new Response(JSON.stringify(r.cuerpo), { status: r.estado ?? 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return llamadas;
}

const estadoServidor: Manejador = () => ({
  cuerpo: { proveedor: "anthropic", api_key: true, gemini_key: false, jev_key: false, jev_key_invalida: false, clave_origen: "administracion", clave_estado: "lista", clave_mensaje: null, propios_permitidos: true, modelo: "claude-sonnet-5-5", modelos: [], modelos_gemini: [] },
});

const fusionar = (estado: PreferenciasIa, cuerpo: unknown): PreferenciasIa => {
  const c = cuerpo as Partial<PreferenciasIa>;
  return { ...estado, ...c, jev: { ...estado.jev, ...c.jev }, gemini: { ...estado.gemini, ...c.gemini } };
};

const adminAnthropic = (extra: Partial<ProveedorVista> = {}): ProveedorVista => ({
  id: "admin-anthropic",
  tipo: "anthropic",
  nombre: "Anthropic",
  origen: "administracion",
  modelo: null,
  estado: "lista",
  mensaje: null,
  predeterminado: true,
  activo: true,
  eliminable: false,
  ...extra,
});
const adminGemini = (extra: Partial<ProveedorVista> = {}): ProveedorVista => ({ ...adminAnthropic(), id: "admin-gemini", tipo: "gemini", nombre: "Gemini (Google)", predeterminado: false, activo: false, ...extra });
const adminJev = (extra: Partial<ProveedorVista> = {}): ProveedorVista => ({ ...adminAnthropic(), id: "admin-jev", tipo: "jev", nombre: "Jev (TypeSafe AI)", ...extra });
const propio = (id: string, tipo: ProveedorVista["tipo"], nombre: string, extra: Partial<ProveedorVista> = {}): ProveedorVista => ({
  id,
  tipo,
  nombre,
  origen: "propio",
  modelo: null,
  estado: "lista",
  mensaje: null,
  predeterminado: false,
  activo: false,
  eliminable: true,
  ...extra,
});

const provBase = (redaccion: ProveedorVista[] = [adminAnthropic()], jev: ProveedorVista[] = [adminJev()], extra: Partial<ProveedoresEstado> = {}): ProveedoresEstado => ({
  propios_permitidos: true,
  max_propios: 6,
  propios_persisten: false,
  redaccion: { activo: redaccion.find((p) => p.activo)?.id ?? "", predeterminado: redaccion.find((p) => p.predeterminado)?.id ?? "", proveedores: redaccion },
  jev: { activo: jev.find((p) => p.activo)?.id ?? "", predeterminado: jev.find((p) => p.predeterminado)?.id ?? "", proveedores: jev },
  ajustes_guardados: [],
  ...extra,
});

async function montar(extra: Record<string, Manejador> = {}, inicial: PreferenciasIa = base(), prov: ProveedoresEstado = provBase()) {
  const llamadas = simular({
    "GET /api/ia": () => ({ cuerpo: inicial }),
    "GET /api/ia/proveedores": () => ({ cuerpo: prov }),
    "GET /api/estado-servidor": estadoServidor,
    ...extra,
  });
  render(<InteligenciaArtificial />);
  await screen.findByRole("heading", { name: "Mis proveedores" });
  return llamadas;
}

const guardar = () => screen.getByRole("button", { name: "Guardar cambios" });
const seccion = (nombre: string) => screen.getByRole("region", { name: nombre });
const textos = (radios: HTMLElement[]) => radios.map((r) => r.closest("label")?.querySelector("b")?.textContent);

beforeEach(() => {
  toasts.value = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Inteligencia artificial", () => {
  it("muestra el modelo y Jev apagado con los datos del servidor, sin secciones de claves", async () => {
    await montar();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Migas de pan" })).toBeNull();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Mis proveedores", "Modelo de Anthropic", "Jev, segunda opinión: modo"]);
    const modelos = within(seccion("Modelo de Anthropic")).getAllByRole("radio");
    expect(textos(modelos)).toEqual(["Sonnet 5.5", "Opus 5.5", "Haiku 5.5"]);
    expect((screen.getByRole("radio", { name: /Sonnet 5\.5/ }) as HTMLInputElement).checked).toBe(true);
    expect((within(seccion("Modelo de Anthropic")).getByLabelText("Esfuerzo de razonamiento") as HTMLSelectElement).value).toBe("high");
    expect((screen.getByRole("radio", { name: /Apagado/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.queryByText(/artículo 8\.6/)).toBeNull();
    expect(screen.queryByLabelText("Confianza mínima de Jev")).toBeNull();
    expect(screen.queryByText(/no está permitido en este servidor/)).toBeNull();
    expect(screen.queryByText(/No hay modelos permitidos/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Agregar clave|Reemplazar clave/ })).toBeNull();
    expect(screen.queryByText(/Falta la clave de/)).toBeNull();
  });

  it("avisa siempre que el texto del expediente sale al proveedor que redacta, con la condición del art. 8.6", async () => {
    await montar();
    const aviso = screen.getByText("El texto del expediente sale del despacho").closest(".aviso") as HTMLElement;
    expect(within(seccion("Mis proveedores")).getByText("El texto del expediente sale del despacho")).toBeTruthy();
    expect(aviso.textContent).toContain("Al redactar, el servidor envía a Anthropic el texto de los documentos del caso, con los datos personales que contengan,");
    expect(aviso.textContent).toContain("usando la clave que configuró la administración");
    expect(aviso.textContent).toContain("confirme que los términos de esa cuenta excluyen el entrenamiento y la conservación de lo que se envía (art. 8.6 del Acuerdo PCSJA24-12243)");
  });

  it("al encender Jev avisa que la información sale del despacho y pide el umbral; la clave se elige arriba", async () => {
    await montar();
    fireEvent.click(screen.getByRole("radio", { name: /Sombra/ }));
    expect(screen.getByText(/artículo 8\.6 del Acuerdo PCSJA24-12243/)).toBeTruthy();
    expect(screen.getByText("Esta información sale del despacho")).toBeTruthy();
    expect(screen.getByText(/Se consulta con la clave que configuró la administración/)).toBeTruthy();
    expect(within(seccion("Jev, segunda opinión: modo")).queryByRole("button", { name: /clave/i })).toBeNull();
    const umbral = screen.getByLabelText("Confianza mínima de Jev") as HTMLInputElement;
    expect(umbral.value).toBe("90");
    fireEvent.input(umbral, { target: { value: "75" } });
    expect(screen.getByText("Hay cambios sin guardar.")).toBeTruthy();
    expect(umbral.getAttribute("aria-valuetext")).toMatch(/75/);
  });

  it("explica que el modo de Jev rige cuando se lee el expediente y cómo repetir la lectura", async () => {
    await montar();
    const descripcion = within(seccion("Jev, segunda opinión: modo")).getByText(/El modo rige cuando se lee el expediente/);
    expect(descripcion.textContent).toContain("«Volver a leer el expediente», en Documentos");
    expect(descripcion.textContent).toContain("los casos ya leídos no cambian hasta entonces");
  });

  it("con Jev encendido y sin clave de Jev lista dice que no se le consulta", async () => {
    await montar({}, { ...base(), jev: { modo: "sombra", umbral: 0.9 } }, provBase([adminAnthropic()], [adminJev({ estado: "sin_clave", mensaje: "La administración todavía no configuró la clave de Jev. Avise al administrador del sistema, o agregue su propio proveedor." })]));
    expect(screen.getByText(/Todavía no hay una clave de Jev lista, así que no se le consulta aunque esté encendido/)).toBeTruthy();
    expect(screen.queryByText(/Se consulta con/)).toBeNull();
  });

  it("guarda los cambios, confirma y refresca el estado del servidor", async () => {
    const llamadas = await montar({
      "PUT /api/ia": (cuerpo) => ({ cuerpo: fusionar(base(), cuerpo) }),
    });
    fireEvent.click(screen.getByRole("radio", { name: /Opus 5\.5/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Relleno/ }));
    fireEvent.input(screen.getByLabelText("Confianza mínima de Jev"), { target: { value: "80" } });
    fireEvent.click(guardar());

    await screen.findByText("Cambios guardados.");
    const put = llamadas.find((l) => l.clave === "PUT /api/ia");
    expect(put?.cuerpo).toEqual({
      modelo: "claude-opus-5-5",
      jev: { modo: "relleno", umbral: 0.8 },
    });
    expect(toasts.value.map((t) => t.texto)).toContain("Preferencias guardadas.");
    await waitFor(() => expect(llamadas.some((l) => l.clave === "GET /api/estado-servidor")).toBe(true));
    expect(screen.queryByText("Hay cambios sin guardar.")).toBeNull();
  });

  it("no muestra aviso del archivo de preferencias cuando se leyó bien", async () => {
    await montar();
    expect(screen.queryByText("Archivo de preferencias")).toBeNull();
  });

  it("avisa, con la razón del servidor, que el archivo de preferencias no se pudo usar y rigen los valores por defecto", async () => {
    const aviso = "El archivo de preferencias (.preferencias.json) no se pudo leer: no es un JSON válido (línea 2, columna 1). Mientras no se corrija, rigen los valores por defecto del servidor.";
    await montar({}, { ...base(), aviso });
    expect(screen.getByText("Archivo de preferencias")).toBeTruthy();
    expect(screen.getByText(/\(\.preferencias\.json\) no se pudo leer: no es un JSON válido \(línea 2, columna 1\)/)).toBeTruthy();
  });

  it("al guardar sobre un archivo ilegible muestra dónde quedó la copia que dejó el servidor", async () => {
    const copia = "Se guardaron las preferencias. El archivo anterior no se podía usar: se conservó una copia como «.preferencias.json.20261219T150000Z.bak» en la carpeta de casos del servidor.";
    await montar(
      { "PUT /api/ia": (cuerpo) => ({ cuerpo: { ...fusionar(base(), cuerpo), aviso: copia } }) },
      { ...base(), aviso: "El archivo de preferencias (.preferencias.json) no se pudo leer: está vacío." },
    );
    expect(screen.getByText(/está vacío/)).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: /Opus 5\.5/ }));
    fireEvent.click(guardar());
    await screen.findByText(/se conservó una copia como «\.preferencias\.json\.20261219T150000Z\.bak»/);
    expect(screen.queryByText(/está vacío/)).toBeNull();
  });

  it("no envía nada si no hay cambios", async () => {
    const llamadas = await montar();
    fireEvent.click(guardar());
    await Promise.resolve();
    expect(llamadas.some((l) => l.clave === "PUT /api/ia")).toBe(false);
  });

  it("valida las opciones avanzadas, las despliega y no llama al servidor", async () => {
    const llamadas = await montar();
    const detalles = document.querySelector("details") as HTMLDetailsElement;
    expect(detalles.open).toBe(false);
    fireEvent.input(screen.getByLabelText("Máximo de tokens de salida"), { target: { value: "0" } });
    fireEvent.input(screen.getByLabelText("Reintentos por llamada"), { target: { value: "9" } });
    fireEvent.click(guardar());

    expect(await screen.findByText("Escriba un valor entre 4.000 y 64.000 tokens, por ejemplo 32000.")).toBeTruthy();
    expect(screen.getByText("Escriba un número entero entre 0 y 5.")).toBeTruthy();
    expect(screen.getByLabelText("Máximo de tokens de salida").getAttribute("aria-invalid")).toBe("true");
    expect(detalles.open).toBe(true);
    expect(llamadas.some((l) => l.clave === "PUT /api/ia")).toBe(false);

    fireEvent.input(screen.getByLabelText("Máximo de tokens de salida"), { target: { value: "32000" } });
    expect(screen.queryByText("Escriba un valor entre 4.000 y 64.000 tokens, por ejemplo 32000.")).toBeNull();
  });

  it("acepta el punto de miles en el máximo de tokens y envía el número entero", async () => {
    const llamadas = await montar({
      "PUT /api/ia": (cuerpo) => ({ cuerpo: { ...base(), ...(cuerpo as object), api_key: true, jev_key: false, modelos: base().modelos } }),
    });
    const campo = screen.getByLabelText("Máximo de tokens de salida");
    expect(campo.getAttribute("type")).toBe("text");
    fireEvent.input(campo, { target: { value: "32.000" } });
    fireEvent.click(guardar());
    await waitFor(() => expect(llamadas.some((l) => l.clave === "PUT /api/ia")).toBe(true));
    const put = llamadas.find((l) => l.clave === "PUT /api/ia");
    expect(put?.cuerpo).toMatchObject({ max_tokens: 32000 });
    expect(screen.queryByText(/Escriba solo dígitos/)).toBeNull();
  });

  it("avisa que un máximo de tokens bajo corta el borrador, pero deja guardarlo", async () => {
    const llamadas = await montar({
      "PUT /api/ia": (cuerpo) => ({ cuerpo: { ...base(), ...(cuerpo as object), api_key: true, jev_key: false, modelos: base().modelos } }),
    });
    fireEvent.input(screen.getByLabelText("Máximo de tokens de salida"), { target: { value: "8000" } });
    expect(screen.getByText("Con menos de 16.000 tokens es probable que el borrador se corte.")).toBeTruthy();
    fireEvent.click(guardar());
    await waitFor(() => expect(llamadas.some((l) => l.clave === "PUT /api/ia")).toBe(true));
  });

  it("avisa junto al esfuerzo cuando el modelo y el esfuerzo elegidos pueden agotar el tope de salida y ofrece la alternativa sin guardar nada", async () => {
    const llamadas = await montar({ "PUT /api/ia": (cuerpo) => ({ cuerpo: fusionar(base(), cuerpo) }) });
    const modelo = within(seccion("Modelo de Anthropic"));
    const esfuerzo = modelo.getByLabelText("Esfuerzo de razonamiento") as HTMLSelectElement;
    expect(document.querySelector(".ia-riesgo")).toBeNull();
    fireEvent.change(esfuerzo, { target: { value: "xhigh" } });
    expect(document.querySelector(".ia-riesgo")).toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: /Haiku 5\.5/ }));
    const alto = document.querySelector(".ia-riesgo") as HTMLElement;
    expect(alto.classList.contains("ia-riesgo-alto")).toBe(true);
    expect(within(alto).getByText(/Con Haiku 5\.5 y esfuerzo xhigh, la redacción de un expediente grande puede agotar el tope de salida/)).toBeTruthy();
    expect(esfuerzo.parentElement?.contains(alto)).toBe(true);
    expect(llamadas.some((l) => l.clave === "PUT /api/ia")).toBe(false);

    fireEvent.click(within(alto).getByRole("button", { name: "Usar high" }));
    expect(esfuerzo.value).toBe("high");
    expect(document.activeElement).toBe(esfuerzo);
    const margen = document.querySelector(".ia-riesgo") as HTMLElement;
    expect(margen.classList.contains("ia-riesgo-poco_margen")).toBe(true);
    expect(within(margen).getByText(/deja poco margen bajo el tope de salida/)).toBeTruthy();
    expect(screen.getByText("Hay cambios sin guardar.")).toBeTruthy();

    fireEvent.click(within(margen).getByRole("button", { name: "Usar medium" }));
    expect(esfuerzo.value).toBe("medium");
    expect(document.querySelector(".ia-riesgo")).toBeNull();
    fireEvent.click(guardar());
    await screen.findByText("Cambios guardados.");
    expect(llamadas.find((l) => l.clave === "PUT /api/ia")?.cuerpo).toEqual({ modelo: "claude-haiku-5-5", effort: "medium" });
  });

  it("con Haiku y xhigh ya guardados avisa al abrir la pantalla y no cambia lo guardado", async () => {
    const llamadas = await montar({}, { ...base(), modelo: "claude-haiku-5-5", effort: "xhigh", origen: { effort: { fuente: "guardado", variable: null } } });
    const esfuerzo = within(seccion("Modelo de Anthropic")).getByLabelText("Esfuerzo de razonamiento") as HTMLSelectElement;
    expect(esfuerzo.value).toBe("xhigh");
    expect(screen.getByText(/puede agotar el tope de salida/)).toBeTruthy();
    expect(screen.queryByText("Hay cambios sin guardar.")).toBeNull();
    expect(llamadas.some((l) => l.clave.startsWith("PUT"))).toBe(false);
  });

  it("no avisa con un modelo sin nada medido, con Gemini ni con un esfuerzo que no figura en la guía", async () => {
    await montar({}, { ...base(), modelo: "claude-opus-5-5", effort: "max" });
    expect(document.querySelector(".ia-riesgo")).toBeNull();
    cleanup();
    await montar({}, { ...base(), modelo: "claude-haiku-5-5", effort: "medium" });
    expect(document.querySelector(".ia-riesgo")).toBeNull();
    cleanup();
    await montar({}, { ...base(), proveedor: "gemini", gemini_key: true, modelo: "claude-haiku-5-5", effort: "xhigh" }, provBase([adminAnthropic({ activo: false }), adminGemini({ activo: true })]));
    expect(document.querySelector(".ia-riesgo")).toBeNull();
  });

  it("con un proveedor propio que fija el modelo avisa según ese modelo y no según la tarjeta guardada", async () => {
    const propia = propio("propio-1", "anthropic", "Mi cuenta", { activo: true, modelo: "claude-haiku-5-5" });
    await montar({}, { ...base(), modelo: "claude-opus-5-5", effort: "xhigh" }, provBase([adminAnthropic({ activo: false }), propia]));
    expect(screen.getByText(/Con Haiku 5\.5 y esfuerzo xhigh/)).toBeTruthy();
  });

  it("muestra los errores de campo que devuelve el servidor", async () => {
    await montar({
      "PUT /api/ia": () => ({
        estado: 422,
        cuerpo: { detail: { errores: [{ campo: "max_tokens", mensaje: "debe ser menor o igual a 64000." }, { campo: "otro", mensaje: "no admitido." }] } },
      }),
    });
    fireEvent.input(screen.getByLabelText("Máximo de tokens de salida"), { target: { value: "5000" } });
    fireEvent.click(guardar());

    expect(await screen.findByText("Debe ser menor o igual a 64000.")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("otro: No admitido.");
    expect(screen.getByLabelText("Máximo de tokens de salida").getAttribute("aria-invalid")).toBe("true");
    expect(screen.queryByText("Cambios guardados.")).toBeNull();
  });

  it("muestra un error general cuando el servidor falla", async () => {
    await montar({ "PUT /api/ia": () => ({ estado: 500, cuerpo: { detail: null } }) });
    fireEvent.click(screen.getByRole("radio", { name: /Haiku/ }));
    fireEvent.click(guardar());
    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain(mensajeServidor(500));
    expect(alerta.textContent).not.toMatch(/Error 500/);
    expect(screen.getByText("Hay cambios sin guardar.")).toBeTruthy();
  });

  it("ofrece reintentar cuando no se pueden cargar las preferencias", async () => {
    let intentos = 0;
    simular({
      "GET /api/ia": () => (++intentos === 1 ? { estado: 500, cuerpo: { detail: "Fallo del servidor." } } : { cuerpo: base() }),
      "GET /api/ia/proveedores": () => ({ cuerpo: provBase() }),
    });
    render(<InteligenciaArtificial />);
    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain("No se pudieron cargar las preferencias");
    expect(alerta.textContent).toContain("Fallo del servidor.");
    fireEvent.click(within(alerta).getByRole("button", { name: "Reintentar" }));
    await screen.findByRole("heading", { name: "Mis proveedores" });
    expect(intentos).toBe(2);
  });

  it("deja el editor de instrucciones desactivado con la nota Próximamente", async () => {
    await montar();
    const boton = screen.getByRole("button", { name: "Editar instrucciones" }) as HTMLButtonElement;
    expect(boton.disabled).toBe(true);
    expect(boton.getAttribute("aria-describedby")).toBe(screen.getByText("Próximamente").id);
  });
});

describe("Modelos permitidos por el servidor", () => {
  const radiosModelo = () => screen.queryAllByRole("radio", { name: /5\.5/ }) as HTMLInputElement[];
  const restringido = (): PreferenciasIa => ({ ...base(), modelo: "claude-opus-5-5", modelos: ["claude-sonnet-5-5"] });

  it("avisa que el modelo guardado no está permitido y no lo ofrece", async () => {
    await montar({}, restringido());
    const aviso = screen.getByText("El modelo guardado no está permitido en este servidor").closest(".aviso") as HTMLElement;
    expect(aviso.classList.contains("alerta")).toBe(true);
    expect(aviso.textContent).toContain("Opus 5.5");
    expect(aviso.textContent).toMatch(/la redacción fallará/);
    expect(radiosModelo().map((r) => r.closest("label")?.querySelector("b")?.textContent)).toEqual(["Sonnet 5.5"]);
    expect(radiosModelo().some((r) => r.checked)).toBe(false);
    expect(screen.queryByRole("radio", { name: /Opus/ })).toBeNull();
  });

  it("no guarda mientras no se elija uno permitido y retira el aviso al guardarlo", async () => {
    const llamadas = await montar(
      { "PUT /api/ia": (cuerpo) => ({ cuerpo: fusionar(restringido(), cuerpo) }) },
      restringido(),
    );
    fireEvent.click(screen.getByRole("radio", { name: /Sombra/ }));
    fireEvent.click(guardar());
    expect(await screen.findByText("Elija uno de los modelos disponibles.")).toBeTruthy();
    expect(llamadas.some((l) => l.clave === "PUT /api/ia")).toBe(false);
    expect(screen.getByText("El modelo guardado no está permitido en este servidor")).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: /Sonnet 5\.5/ }));
    expect(screen.queryByText("Elija uno de los modelos disponibles.")).toBeNull();
    fireEvent.click(guardar());
    await screen.findByText("Cambios guardados.");
    expect(llamadas.find((l) => l.clave === "PUT /api/ia")?.cuerpo).toEqual({ modelo: "claude-sonnet-5-5", jev: { modo: "sombra" } });
    expect(screen.queryByText("El modelo guardado no está permitido en este servidor")).toBeNull();
    expect(radiosModelo().filter((r) => r.checked).length).toBe(1);
  });

  it("no avisa del modelo guardado cuando sí está en la lista restringida", async () => {
    await montar({}, { ...base(), modelos: ["claude-sonnet-5-5", "claude-haiku-5-5"] });
    expect(screen.queryByText(/no está permitido en este servidor/)).toBeNull();
    expect(radiosModelo().map((r) => r.closest("label")?.querySelector("b")?.textContent)).toEqual(["Sonnet 5.5", "Haiku 5.5"]);
    expect((screen.getByRole("radio", { name: /Sonnet 5\.5/ }) as HTMLInputElement).checked).toBe(true);
  });

  it("explica que no hay ningún modelo permitido cuando la lista llega vacía", async () => {
    await montar({}, { ...base(), modelos: [] });
    const aviso = screen.getByText("No hay modelos permitidos en este servidor").closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain("TUTELA2_MODELOS_PERMITIDOS");
    expect(screen.queryByText("El modelo guardado no está permitido en este servidor")).toBeNull();
    expect(radiosModelo().length).toBe(0);
    expect(screen.getByRole("radio", { name: /Apagado/ })).toBeTruthy();
  });
});

const fila = (nombre: string | RegExp) => screen.getByRole("radio", { name: nombre }).closest("li") as HTMLElement;
const dialogoAbierto = () => document.querySelector("dialog[open]") as HTMLElement;
const abrirDialogo = (boton: string) => {
  fireEvent.click(screen.getByRole("button", { name: boton }));
  return dialogoAbierto();
};
const llenar = (dialogo: HTMLElement, etiqueta: string, valor: string) => fireEvent.input(within(dialogo).getByLabelText(etiqueta), { target: { value: valor } });

describe("Mis proveedores", () => {
  it("con la administración lista no hay nada que configurar: el predeterminado va marcado, sin clave visible y sin Quitar", async () => {
    await montar();
    const lista = within(seccion("Mis proveedores"));
    const anthropic = within(fila("Anthropic"));
    expect((screen.getByRole("radio", { name: "Anthropic" }) as HTMLInputElement).checked).toBe(true);
    expect(anthropic.getByText("Administración")).toBeTruthy();
    expect(anthropic.getByText("Predeterminado")).toBeTruthy();
    expect(anthropic.getByText("Lista. La configuró la administración; no se prueba con el proveedor hasta usarla.")).toBeTruthy();
    expect(anthropic.getByText(/La clave no se muestra y no se puede cambiar ni quitar desde la aplicación/)).toBeTruthy();
    expect(anthropic.queryByRole("button")).toBeNull();
    expect(lista.queryByRole("button", { name: /^Quitar/ })).toBeNull();
    expect(lista.getByRole("button", { name: "Agregar proveedor propio" })).toBeTruthy();
    expect(lista.getByRole("button", { name: "Agregar mi clave de Jev" })).toBeTruthy();
    expect(lista.getByText("Ya puede trabajar: la administración dejó un proveedor listo. Agregue uno propio solo si prefiere usar su cuenta.")).toBeTruthy();
    expect(lista.getByText("Lo que agregue aquí se pierde al reiniciar el servidor")).toBeTruthy();
    expect(lista.getByText(/El de la administración siempre está disponible/)).toBeTruthy();
  });

  it("si la administración no configuró la clave, el predeterminado sigue en la lista y dice quién debe corregirlo", async () => {
    const mensaje = "La administración todavía no configuró la clave de Anthropic. Avise al administrador del sistema, o agregue su propio proveedor.";
    await montar({}, base(), provBase([adminAnthropic({ estado: "sin_clave", mensaje })]));
    const anthropic = within(fila("Anthropic"));
    expect(anthropic.getByText("Sin clave: la administración todavía no la configuró.")).toBeTruthy();
    expect(anthropic.queryByRole("button")).toBeNull();
    const aviso = screen.getByText("Falta la clave de la administración").closest(".aviso") as HTMLElement;
    expect(aviso.classList.contains("alerta")).toBe(true);
    expect(aviso.textContent).toContain(mensaje);
    expect(aviso.textContent).toContain("Mientras tanto la redacción no funcionará con este proveedor.");
    expect(screen.queryByText(/Ya puede trabajar/)).toBeNull();
  });

  it.each([
    ["invalida", "La clave de la administración no es válida", "La clave que configuró la administración no es válida."],
    ["ilegible", "No se puede leer la clave de la administración", "El archivo con la clave de la administración no se puede leer."],
    ["rechazada", "El proveedor rechazó la clave de la administración", "El proveedor rechazó la clave de la administración."],
  ] as const)("una clave de la administración %s se dice sin repetirla y con aviso de error", async (estado, titulo, corto) => {
    await montar({}, base(), provBase([adminAnthropic({ estado, mensaje: `Mensaje del servidor ${estado}. Avise al administrador del sistema.` })]));
    expect(within(fila("Anthropic")).getByText(corto)).toBeTruthy();
    const aviso = screen.getByText(titulo).closest(".aviso") as HTMLElement;
    expect(aviso.classList.contains("error")).toBe(true);
    expect(aviso.textContent).toContain(`Mensaje del servidor ${estado}. Avise al administrador del sistema.`);
  });

  it("agrega un proveedor propio sin conservar la clave en el navegador y lo deja en uso", async () => {
    const propia = propio("propio-1", "anthropic", "Mi cuenta", { activo: true, modelo: "claude-opus-5-5" });
    const llamadas = await montar({ "POST /api/ia/proveedores": () => ({ estado: 201, cuerpo: provBase([adminAnthropic({ activo: false }), propia]) }) });
    const dialogo = abrirDialogo("Agregar proveedor propio");
    expect(within(dialogo).getByRole("heading", { name: "Agregar un proveedor propio" })).toBeTruthy();
    expect(within(dialogo).getByText(/Se guarda solo en la memoria del servidor: no queda en disco, no se vuelve a mostrar y se pierde si el servidor se reinicia/)).toBeTruthy();
    const campo = within(dialogo).getByLabelText("Clave de la API de Anthropic") as HTMLInputElement;
    expect(campo.type).toBe("password");
    expect(campo.placeholder).toBe("sk-ant-…");
    llenar(dialogo, "Nombre (opcional)", "Mi cuenta");
    fireEvent.input(campo, { target: { value: "  sk-ant-secreta  " } });
    fireEvent.change(within(dialogo).getByLabelText("Modelo (opcional)"), { target: { value: "claude-opus-5-5" } });
    fireEvent.click(within(dialogo).getByRole("button", { name: "Guardar y usar" }));

    await waitFor(() => expect((screen.getByRole("radio", { name: "Mi cuenta" }) as HTMLInputElement).checked).toBe(true));
    expect(llamadas.find((l) => l.clave === "POST /api/ia/proveedores")?.cuerpo).toEqual({ tipo: "anthropic", clave: "sk-ant-secreta", nombre: "Mi cuenta", modelo: "claude-opus-5-5" });
    expect((screen.getByRole("radio", { name: "Anthropic" }) as HTMLInputElement).checked).toBe(false);
    expect(within(fila("Mi cuenta")).getByText("Propio")).toBeTruthy();
    expect(within(fila("Mi cuenta")).getByText("Modelo fijado: Opus 5.5")).toBeTruthy();
    expect(within(fila("Mi cuenta")).getByRole("button", { name: "Quitar Mi cuenta" })).toBeTruthy();
    expect(document.querySelector("dialog input")).toBeNull();
    expect(document.body.innerHTML).not.toContain("sk-ant-secreta");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    expect(toasts.value.map((t) => t.texto)).toContain("Se agregó «Mi cuenta» y ahora está en uso. La clave quedó solo en la memoria del servidor.");
    await waitFor(() => expect(llamadas.some((l) => l.clave === "GET /api/estado-servidor")).toBe(true));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("radio", { name: "Mi cuenta" })));
  });

  it("con un proveedor propio en uso el aviso de datos habla de su cuenta y el modelo fijado reemplaza a las tarjetas", async () => {
    const propia = propio("propio-1", "anthropic", "Mi cuenta", { activo: true, modelo: "claude-opus-5-5" });
    await montar({}, base(), provBase([adminAnthropic({ activo: false }), propia]));
    const aviso = screen.getByText("El texto del expediente sale del despacho").closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain("usando su propia clave («Mi cuenta»): valen los términos de su cuenta, no los del despacho");
    expect(aviso.textContent).not.toContain("configuró la administración");
    const modelo = within(seccion("Modelo de Anthropic"));
    expect(modelo.getByText("«Mi cuenta» fija el modelo Opus 5.5")).toBeTruthy();
    expect(modelo.queryAllByRole("radio")).toHaveLength(0);
    expect(modelo.getByLabelText("Esfuerzo de razonamiento")).toBeTruthy();
  });

  it("muestra el error del servidor dentro del diálogo, no marca el proveedor como agregado y no envía una clave vacía", async () => {
    const mensaje = "La clave de Anthropic debe empezar por «sk-ant-». Copie la clave completa desde la consola de Anthropic.";
    const llamadas = await montar({ "POST /api/ia/proveedores": () => ({ estado: 422, cuerpo: { detail: mensaje } }) });
    const dialogo = abrirDialogo("Agregar proveedor propio");
    fireEvent.click(within(dialogo).getByRole("button", { name: "Guardar y usar" }));
    expect(await within(dialogo).findByText("Escriba la clave de la API de Anthropic.")).toBeTruthy();
    expect(llamadas.some((l) => l.clave === "POST /api/ia/proveedores")).toBe(false);
    llenar(dialogo, "Clave de la API de Anthropic", "AIza-no-es-de-anthropic");
    fireEvent.click(within(dialogo).getByRole("button", { name: "Guardar y usar" }));
    expect((await within(dialogo).findByRole("alert")).textContent).toBe(mensaje);
    expect(document.querySelectorAll("ul.prov-lista input[type=radio]")).toHaveLength(2);
    expect(document.body.innerHTML).not.toContain("AIza-no-es-de-anthropic");
  });

  it("Cancelar descarta lo escrito", async () => {
    await montar();
    const dialogo = abrirDialogo("Agregar proveedor propio");
    llenar(dialogo, "Clave de la API de Anthropic", "sk-ant-x");
    fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(document.querySelector("dialog input")).toBeNull());
    const otro = abrirDialogo("Agregar proveedor propio");
    expect((within(otro).getByLabelText("Clave de la API de Anthropic") as HTMLInputElement).value).toBe("");
  });

  it("el diálogo de Gemini avisa de la clave gratuita y ofrece sus modelos; el de Jev pide la clave y un modelo opcional", async () => {
    const llamadas = await montar({ "POST /api/ia/proveedores": () => ({ estado: 201, cuerpo: provBase([adminAnthropic()], [adminJev({ activo: false }), propio("propio-2", "jev", "Mi clave de Jev", { activo: true })]) }) });
    const g = abrirDialogo("Agregar proveedor propio");
    fireEvent.click(within(g).getByRole("radio", { name: /Gemini/ }));
    expect(within(g).getByText("Con una clave gratuita, Google puede usar lo que se envía")).toBeTruthy();
    const modelos = Array.from((within(g).getByLabelText("Modelo (opcional)") as HTMLSelectElement).options).map((o) => o.text);
    expect(modelos).toEqual(["El de Preferencias (recomendado)", "Gemini 4 Argon", "Gemini 4 Carbon", "Gemini 4 Hydrogen"]);
    expect((within(g).getByLabelText("Clave de la API de Gemini") as HTMLInputElement).placeholder).toBe("AIza…");
    fireEvent.click(within(g).getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(document.querySelector("dialog input")).toBeNull());

    const j = abrirDialogo("Agregar mi clave de Jev");
    expect(within(j).getByRole("heading", { name: "Agregar mi clave de Jev" })).toBeTruthy();
    expect(within(j).queryByRole("radio")).toBeNull();
    llenar(j, "Clave de Jev", " jev-secreta ");
    fireEvent.click(within(j).getByRole("button", { name: "Guardar y usar" }));
    await waitFor(() => expect((screen.getByRole("radio", { name: "Mi clave de Jev" }) as HTMLInputElement).checked).toBe(true));
    expect(llamadas.find((l) => l.clave === "POST /api/ia/proveedores")?.cuerpo).toEqual({ tipo: "jev", clave: "jev-secreta" });
    expect(toasts.value.map((t) => t.texto)).toContain("Se agregó «Mi clave de Jev» y ahora está en uso. La clave quedó solo en la memoria del servidor.");
  });

  it("elegir otro proveedor es inmediato, avisa y cambia el aviso de datos y las opciones de modelo", async () => {
    const gemini = propio("propio-1", "gemini", "Mi Gemini");
    const llamadas = await montar(
      { "PUT /api/ia/proveedores/propio-1/activo": () => ({ cuerpo: provBase([adminAnthropic({ activo: false }), { ...gemini, activo: true }]) }) },
      base(),
      provBase([adminAnthropic(), gemini]),
    );
    expect(screen.queryByText("Con una clave gratuita, Google puede usar lo que se envía")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Mi Gemini" }));
    await waitFor(() => expect((screen.getByRole("radio", { name: "Mi Gemini" }) as HTMLInputElement).checked).toBe(true));
    expect(llamadas.some((l) => l.clave === "PUT /api/ia/proveedores/propio-1/activo")).toBe(true);
    expect(llamadas.some((l) => l.clave === "PUT /api/ia")).toBe(false);
    expect(toasts.value.map((t) => t.texto)).toContain("Ahora redacta con «Mi Gemini».");
    expect(screen.getByText("Con una clave gratuita, Google puede usar lo que se envía")).toBeTruthy();
    expect(screen.getByText(/Al redactar, el servidor envía a Gemini el texto/)).toBeTruthy();
    expect(screen.getByRole("region", { name: "Modelo de Gemini" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Modelo de Anthropic" })).toBeNull();
    await waitFor(() => expect(llamadas.some((l) => l.clave === "GET /api/estado-servidor")).toBe(true));
  });

  it("cambiar de proveedor no descarta lo que está editado ni deja de avisar que hay cambios sin guardar", async () => {
    const gemini = propio("propio-1", "gemini", "Mi Gemini");
    await montar({ "PUT /api/ia/proveedores/propio-1/activo": () => ({ cuerpo: provBase([adminAnthropic({ activo: false }), { ...gemini, activo: true }]) }) }, base(), provBase([adminAnthropic(), gemini]));
    fireEvent.click(screen.getByRole("radio", { name: /Haiku/ }));
    fireEvent.input(screen.getByLabelText("Reintentos por llamada"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("radio", { name: "Mi Gemini" }));
    await screen.findByRole("region", { name: "Modelo de Gemini" });
    expect(screen.getByText("Hay cambios sin guardar.")).toBeTruthy();
    expect((screen.getByLabelText("Reintentos por llamada") as HTMLInputElement).value).toBe("4");
  });

  it("un error al elegir deja el proveedor como estaba y lo dice en la lista", async () => {
    const gemini = propio("propio-1", "gemini", "Mi Gemini");
    await montar({ "PUT /api/ia/proveedores/propio-1/activo": () => ({ estado: 404, cuerpo: { detail: "Ese proveedor no existe." } }) }, base(), provBase([adminAnthropic(), gemini]));
    fireEvent.click(screen.getByRole("radio", { name: "Mi Gemini" }));
    expect(await screen.findByText("Ese proveedor no existe.")).toBeTruthy();
    expect((screen.getByRole("radio", { name: "Anthropic" }) as HTMLInputElement).checked).toBe(true);
  });

  it("quita solo un proveedor propio, pide confirmar y vuelve al de la administración", async () => {
    const propia = propio("propio-1", "anthropic", "Mi cuenta", { activo: true });
    const llamadas = await montar({ "DELETE /api/ia/proveedores/propio-1": () => ({ cuerpo: provBase([adminAnthropic()]) }) }, base(), provBase([adminAnthropic({ activo: false }), propia]));
    fireEvent.click(screen.getByRole("button", { name: "Quitar Mi cuenta" }));
    const dialogo = dialogoAbierto();
    expect(within(dialogo).getByRole("heading", { name: "¿Quitar «Mi cuenta»?" })).toBeTruthy();
    expect(dialogo.textContent).toContain("Es el que está en uso: pasará a usarse el proveedor de la administración.");
    fireEvent.click(within(dialogo).getByRole("button", { name: "Cancelar" }));
    expect(llamadas.some((l) => l.clave.startsWith("DELETE"))).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Quitar Mi cuenta" }));
    fireEvent.click(within(dialogoAbierto()).getByRole("button", { name: "Quitar proveedor" }));
    await waitFor(() => expect(screen.queryByRole("radio", { name: "Mi cuenta" })).toBeNull());
    expect((screen.getByRole("radio", { name: "Anthropic" }) as HTMLInputElement).checked).toBe(true);
    expect(toasts.value.map((t) => t.texto)).toContain("Se quitó «Mi cuenta». Ahora se usa «Anthropic», el de la administración.");
  });

  it("si la administración no permite proveedores propios no ofrece agregarlos y lo dice", async () => {
    await montar({}, base(), provBase([adminAnthropic()], [adminJev()], { propios_permitidos: false }));
    expect(screen.queryByRole("button", { name: "Agregar proveedor propio" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Agregar mi clave de Jev" })).toBeNull();
    expect(screen.getAllByText("La administración no permite agregar proveedores propios en este servidor. Se usa el de la administración.")).toHaveLength(2);
  });

  it("con el tope de proveedores propios pide quitar uno antes de agregar otro", async () => {
    const seis = Array.from({ length: 6 }, (_, n) => propio(`propio-${n}`, "anthropic", `Cuenta ${n}`));
    await montar({}, base(), provBase([adminAnthropic(), ...seis]));
    expect(screen.queryByRole("button", { name: "Agregar proveedor propio" })).toBeNull();
    expect(screen.getByText("Ya hay 6 proveedores propios: quite uno para agregar otro.")).toBeTruthy();
  });

  it("Jev se elige aparte de quien redacta", async () => {
    const jev = propio("propio-3", "jev", "Mi clave de Jev");
    const llamadas = await montar(
      { "PUT /api/ia/proveedores/propio-3/activo": () => ({ cuerpo: provBase([adminAnthropic()], [adminJev({ activo: false }), { ...jev, activo: true }]) }) },
      base(),
      provBase([adminAnthropic()], [adminJev(), jev]),
    );
    fireEvent.click(screen.getByRole("radio", { name: "Mi clave de Jev" }));
    await waitFor(() => expect((screen.getByRole("radio", { name: "Mi clave de Jev" }) as HTMLInputElement).checked).toBe(true));
    expect((screen.getByRole("radio", { name: "Anthropic" }) as HTMLInputElement).checked).toBe(true);
    expect(llamadas.some((l) => l.clave === "PUT /api/ia/proveedores/propio-3/activo")).toBe(true);
    expect(toasts.value.map((t) => t.texto)).toContain("Jev se consultará con «Mi clave de Jev».");
  });

  const ajustes = (): AjusteGuardado[] => [
    { campo: "modelo", etiqueta: "Modelo de Anthropic", guardado: "claude-opus-5-5", administracion: "claude-sonnet-5-5", variable: "TUTELA2_MODELO", rige: false },
    { campo: "effort", etiqueta: "Esfuerzo de razonamiento", guardado: "low", administracion: "high", variable: "TUTELA2_EFFORT", rige: true },
  ];

  it("lista los ajustes guardados que difieren de la administración y dice cuáles rigen", async () => {
    await montar({}, base(), provBase([adminAnthropic()], [adminJev()], { ajustes_guardados: ajustes() }));
    const aviso = screen.getByText("Hay ajustes guardados que difieren de la administración").closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain("Modelo de Anthropic: guardado «claude-opus-5-5»; la administración fija «claude-sonnet-5-5» (TUTELA2_MODELO).");
    expect(within(aviso).getByText("No rige: se usa el de la administración")).toBeTruthy();
    expect(within(aviso).getByText("Rige: usted lo fijó")).toBeTruthy();
    expect(within(aviso).getByRole("button", { name: "Restablecer a la configuración de la administración" })).toBeTruthy();
  });

  it("restablecer vuelve a leer las preferencias y conserva lo que se estaba editando", async () => {
    let vez = 0;
    const llamadas = await montar(
      {
        "POST /api/ia/restablecer": () => ({ cuerpo: provBase() }),
        "GET /api/ia": () => ({ cuerpo: ++vez === 1 ? { ...base(), modelo: "claude-opus-5-5", effort: "low" } : base() }),
      },
      base(),
      provBase([adminAnthropic()], [adminJev()], { ajustes_guardados: ajustes() }),
    );
    fireEvent.input(screen.getByLabelText("Reintentos por llamada"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Restablecer a la configuración de la administración" }));
    await waitFor(() => expect(screen.queryByText("Hay ajustes guardados que difieren de la administración")).toBeNull());
    expect(llamadas.filter((l) => l.clave === "GET /api/ia")).toHaveLength(2);
    expect((screen.getByRole("radio", { name: /Sonnet 5\.5/ }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Esfuerzo de razonamiento") as HTMLSelectElement).value).toBe("high");
    expect((screen.getByLabelText("Reintentos por llamada") as HTMLInputElement).value).toBe("4");
    expect(screen.getByText("Hay cambios sin guardar.")).toBeTruthy();
    expect(toasts.value.map((t) => t.texto)).toContain("Se restablecieron los ajustes: ahora rige lo que fija la administración.");
  });

  it("no incluye la extensión de consultas públicas ni su descarga", async () => {
    const llamadas = await montar();
    expect(screen.queryByText("Extensión de consultas públicas")).toBeNull();
    expect(screen.queryByRole("link", { name: "Descargar extensión (.zip)" })).toBeNull();
    expect(screen.queryByRole("list", { name: "Pasos para instalar la extensión" })).toBeNull();
    expect(screen.queryByText(/citas/)).toBeNull();
    expect(llamadas.some((l) => l.clave.includes("/api/extension"))).toBe(false);
  });
});

describe("Opciones de Gemini", () => {
  const gemini = () => provBase([adminAnthropic({ activo: false }), adminGemini({ activo: true })]);
  const conGemini = (extra: Partial<PreferenciasIa> = {}): PreferenciasIa => ({ ...base(), proveedor: "gemini", gemini_key: true, ...extra });
  const radiosGemini = () => within(seccion("Modelo de Gemini")).queryAllByRole("radio") as HTMLInputElement[];
  const nivel = () => within(seccion("Modelo de Gemini")).getByLabelText("Nivel de razonamiento") as HTMLSelectElement;
  const opcionesNivel = () => Array.from(nivel().options).map((o) => o.value);

  it("con Gemini en uso muestra sus modelos y niveles, y su aviso de clave gratuita", async () => {
    await montar({}, conGemini(), gemini());
    expect(textos(radiosGemini())).toEqual(["Gemini 4 Argon", "Gemini 4 Carbon", "Gemini 4 Hydrogen"]);
    expect(radiosGemini()[0]?.checked).toBe(true);
    expect(opcionesNivel()).toEqual(["low", "medium", "high"]);
    expect(screen.queryByRole("region", { name: "Modelo de Anthropic" })).toBeNull();
    const aviso = screen.getByText("Con una clave gratuita, Google puede usar lo que se envía").closest(".aviso") as HTMLElement;
    expect(aviso.classList.contains("alerta")).toBe(true);
    expect(aviso.textContent).toMatch(/nivel gratuito/);
    expect(aviso.textContent).toMatch(/personas pueden revisarlo/);
    expect(aviso.textContent).toMatch(/facturación activa/);
    const enlace = within(aviso).getByRole("link", { name: "Condiciones adicionales de la API de Gemini" });
    expect(enlace.getAttribute("href")).toBe("https://aistudio.google.com/docs/terms");
    expect(screen.getByText(/Al redactar, el servidor envía a Gemini el texto/)).toBeTruthy();
  });

  it("lista solo los niveles que admite el modelo y ajusta el nivel al cambiarlo; no envía el proveedor", async () => {
    const llamadas = await montar({ "PUT /api/ia": (cuerpo) => ({ cuerpo: fusionar(conGemini(), cuerpo) }) }, conGemini(), gemini());
    fireEvent.click(screen.getByRole("radio", { name: /^Gemini 4 Hydrogen/ }));
    expect(opcionesNivel()).toEqual(["low", "medium", "high", "xhigh"]);
    fireEvent.change(nivel(), { target: { value: "xhigh" } });
    expect(nivel().value).toBe("xhigh");
    fireEvent.click(screen.getByRole("radio", { name: /^Gemini 4 Carbon/ }));
    expect(opcionesNivel()).toEqual(["low", "medium", "high"]);
    expect(nivel().value).toBe("high");
    fireEvent.change(nivel(), { target: { value: "medium" } });
    fireEvent.click(guardar());
    await screen.findByText("Cambios guardados.");
    expect(llamadas.find((l) => l.clave === "PUT /api/ia")?.cuerpo).toEqual({ gemini: { modelo: "gemini-4-carbon", razonamiento: "medium" } });
  });

  it("muestra el error del servidor en el nivel de razonamiento", async () => {
    await montar(
      { "PUT /api/ia": () => ({ estado: 422, cuerpo: { detail: { errores: [{ campo: "gemini.razonamiento", mensaje: "con gemini-4-carbon debe ser uno de: low, medium o high." }] } } }) },
      conGemini(),
      gemini(),
    );
    fireEvent.click(screen.getByRole("radio", { name: /^Gemini 4 Carbon/ }));
    fireEvent.click(guardar());
    expect(await screen.findByText("Con gemini-4-carbon debe ser uno de: low, medium o high.")).toBeTruthy();
    expect(nivel().getAttribute("aria-invalid")).toBe("true");
  });

  it("avisa cuando el servidor no permite ningún modelo de Gemini o el guardado", async () => {
    await montar({}, conGemini({ modelos_gemini: [] }), gemini());
    expect(screen.getByText("No hay modelos de Gemini permitidos en este servidor")).toBeTruthy();
    expect(radiosGemini()).toHaveLength(0);
    cleanup();
    await montar({}, conGemini({ modelos_gemini: ["gemini-4-hydrogen"] }), gemini());
    const aviso = screen.getByText("El modelo de Gemini guardado no está permitido en este servidor").closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain("Gemini 4 Argon");
    expect(textos(radiosGemini())).toEqual(["Gemini 4 Hydrogen"]);
  });

  it("no envía nada que el usuario no tocó, para no pisar lo que fija el servidor", async () => {
    const llamadas = await montar({ "PUT /api/ia": (cuerpo) => ({ cuerpo: { ...conGemini(), ...(cuerpo as object) } }) }, conGemini(), gemini());
    fireEvent.input(screen.getByLabelText("Reintentos por llamada"), { target: { value: "3" } });
    fireEvent.click(guardar());
    await screen.findByText("Cambios guardados.");
    const put = llamadas.find((l) => l.clave === "PUT /api/ia")?.cuerpo as Record<string, unknown>;
    expect(put).toEqual({ max_retries: 3 });
  });

  it("si todavía no hay una clave lista para el proveedor en uso, las opciones de modelo lo dicen", async () => {
    senalServidor.value = { proveedor: "anthropic", api_key: false, gemini_key: false, jev_key: false, jev_key_invalida: false, clave_origen: "administracion", clave_estado: "sin_clave", clave_mensaje: "x", propios_permitidos: true, modelo: "claude-sonnet-5-5", modelos: [], modelos_gemini: [], festivos: [] };
    await montar({}, base(), provBase([adminAnthropic({ estado: "sin_clave", mensaje: "x" })]));
    expect(within(seccion("Modelo de Anthropic")).getByText(/Todavía no hay una clave lista para Anthropic: estas opciones rigen en cuanto la haya\./)).toBeTruthy();
    senalServidor.value = null;
  });

  it("el esfuerzo de Anthropic ya no está en las opciones avanzadas", async () => {
    await montar();
    const detalles = document.querySelector("details") as HTMLDetailsElement;
    expect(within(detalles).queryByLabelText("Esfuerzo de razonamiento")).toBeNull();
    expect(within(detalles).getByLabelText("Máximo de tokens de salida")).toBeTruthy();
    expect(within(detalles).getByLabelText("Reintentos por llamada")).toBeTruthy();
  });
});

describe("Inteligencia artificial: salir con cambios sin guardar", () => {
  const salida = () => new Event("beforeunload", { cancelable: true });
  const elegirHaiku = () => fireEvent.click(screen.getByRole("radio", { name: /Haiku/ }));

  beforeEach(() => {
    location.hash = "#/configuracion/ia";
  });

  it("al salir por un enlace con un modelo elegido sin guardar pide confirmar, y «Seguir editando» conserva la selección", async () => {
    await montar();
    elegirHaiku();
    const enlace = document.createElement("a");
    enlace.href = "#/configuracion/formato";
    document.body.append(enlace);
    fireEvent.click(enlace);
    enlace.remove();

    const dialogo = (await screen.findByRole("heading", { name: "Hay cambios sin guardar" })).closest("dialog") as HTMLElement;
    expect(dialogo.textContent).toContain("Inteligencia artificial");
    expect(location.hash).toBe("#/configuracion/ia");
    fireEvent.click(within(dialogo).getByRole("button", { name: "Seguir editando" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Hay cambios sin guardar" })).toBeNull());
    expect((screen.getByRole("radio", { name: /Haiku/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText("Hay cambios sin guardar.")).toBeTruthy();
  });

  it("«Salir sin guardar» navega al destino", async () => {
    await montar();
    elegirHaiku();
    const enlace = document.createElement("a");
    enlace.href = "#/configuracion/formato";
    document.body.append(enlace);
    fireEvent.click(enlace);
    enlace.remove();

    const dialogo = (await screen.findByRole("heading", { name: "Hay cambios sin guardar" })).closest("dialog") as HTMLElement;
    fireEvent.click(within(dialogo).getByRole("button", { name: "Salir sin guardar" }));
    await waitFor(() => expect(location.hash).toBe("#/configuracion/formato"));
  });

  it("recargar o cerrar la pestaña lo advierte con cambios y no sin ellos", async () => {
    await montar();
    const limpia = salida();
    window.dispatchEvent(limpia);
    expect(limpia.defaultPrevented).toBe(false);
    elegirHaiku();
    const sucia = salida();
    window.dispatchEvent(sucia);
    expect(sucia.defaultPrevented).toBe(true);
  });

  it("tras guardar ya no advierte", async () => {
    await montar({ "PUT /api/ia": (cuerpo) => ({ cuerpo: { ...base(), modelo: (cuerpo as { modelo: string }).modelo } }) });
    elegirHaiku();
    fireEvent.click(guardar());
    await waitFor(() => expect(toasts.value.some((t) => t.texto === "Preferencias guardadas.")).toBe(true));
    const evento = salida();
    window.dispatchEvent(evento);
    expect(evento.defaultPrevented).toBe(false);
  });

  it("cambiar el modo de Jev también cuenta como cambio sin guardar", async () => {
    await montar();
    const antes = salida();
    window.dispatchEvent(antes);
    expect(antes.defaultPrevented).toBe(false);
    const modos = within(seccion("Jev, segunda opinión: modo")).getAllByRole("radio");
    const otro = modos.find((r) => !(r as HTMLInputElement).checked);
    fireEvent.click(otro as HTMLElement);
    const despues = salida();
    window.dispatchEvent(despues);
    expect(despues.defaultPrevented).toBe(true);
  });
});

describe("Inteligencia artificial dentro del panel de Configuración", () => {
  async function abrirPanel() {
    simular({ "GET /api/ia": () => ({ cuerpo: base() }), "GET /api/ia/proveedores": () => ({ cuerpo: provBase() }), "GET /api/estado-servidor": estadoServidor });
    history.replaceState(null, "", "/");
    configuracion.value = null;
    ruta.value = coincidir("#/segunda");
    render(<Configuracion />);
    const cambio = new Promise((ok) => addEventListener("hashchange", ok, { once: true }));
    await act(async () => {
      location.hash = "#/configuracion/ia";
      await cambio;
    });
    const panel = await screen.findByRole("dialog", { name: "Configuración" });
    await within(panel).findByRole("heading", { name: "Mis proveedores" });
    fireEvent.click(within(panel).getByRole("radio", { name: /Haiku/ }));
    return panel;
  }

  const guardia = () => screen.findByRole("heading", { name: "Hay cambios sin guardar" });

  it.each([
    ["Escape", (panel: HTMLElement) => fireEvent.keyDown(within(panel).getByRole("radio", { name: /Haiku/ }), { key: "Escape" })],
    ["la X", (panel: HTMLElement) => fireEvent.click(within(panel).getByRole("button", { name: "Cerrar configuración" }))],
    [
      "un clic en el fondo",
      (panel: HTMLElement) => {
        fireEvent.mouseDown(panel);
        fireEvent.mouseUp(panel);
        fireEvent.click(panel);
      },
    ],
  ])("cerrar el panel con %s con un modelo sin guardar pide confirmación y no cierra", async (_como, cerrar) => {
    const panel = await abrirPanel();
    cerrar(panel);
    await guardia();
    expect(location.hash).toBe("#/configuracion/ia");
    expect((within(panel).getByRole("radio", { name: /Haiku/ }) as HTMLInputElement).checked).toBe(true);
  });

  it("cambiar a otra sección del panel con cambios sin guardar pide confirmación", async () => {
    const panel = await abrirPanel();
    fireEvent.click(within(within(panel).getByRole("navigation", { name: "Secciones de configuración" })).getByRole("link", { name: /Formato de documentos/ }));
    await guardia();
    expect(location.hash).toBe("#/configuracion/ia");
  });
});

describe("Valores que rigen y de dónde salen", () => {
  const entorno = (variable: string) => ({ fuente: "entorno" as const, variable });
  const delServidor = (): PreferenciasIa => ({
    ...base(),
    jev: { modo: "sombra", umbral: 0.7 },
    jev_key: true,
    effort: "low",
    max_tokens: 20000,
    max_retries: 3,
    origen: {
      "jev.modo": entorno("TUTELA2_JEV_MODO"),
      "jev.umbral": entorno("TUTELA2_JEV_UMBRAL"),
      effort: entorno("TUTELA2_EFFORT"),
      max_tokens: entorno("TUTELA2_MAX_TOKENS"),
    },
  });
  const radio = (nombre: RegExp) => screen.getByRole("radio", { name: nombre }) as HTMLInputElement;

  it("muestra a Jev encendido, con el aviso de privacidad, cuando lo enciende la variable del servidor", async () => {
    await montar({}, delServidor());
    expect(radio(/Sombra/).checked).toBe(true);
    expect(radio(/Apagado/).checked).toBe(false);
    const aviso = screen.getByText("Esta información sale del despacho").closest(".aviso") as HTMLElement;
    expect(aviso.textContent).toContain("TypeSafe AI");
    expect((screen.getByLabelText("Confianza mínima de Jev") as HTMLInputElement).value).toBe("70");
    expect(screen.getByText(/Se consulta con la clave que configuró la administración/)).toBeTruthy();
  });

  it("muestra el esfuerzo y los tokens que rigen y nombra la variable que los fija, sin ningún valor secreto", async () => {
    await montar({}, delServidor());
    expect((screen.getByLabelText("Esfuerzo de razonamiento") as HTMLSelectElement).value).toBe("low");
    expect((screen.getByLabelText("Máximo de tokens de salida") as HTMLInputElement).value).toBe("20000");
    expect(within(seccion("Jev, segunda opinión: modo")).getByText(/TUTELA2_JEV_MODO/).textContent).toContain("Lo fija el servidor con TUTELA2_JEV_MODO");
    expect(screen.getByText(/TUTELA2_JEV_UMBRAL/)).toBeTruthy();
    expect(screen.getByText(/TUTELA2_EFFORT/)).toBeTruthy();
    expect(screen.getByText(/TUTELA2_MAX_TOKENS/)).toBeTruthy();
    expect(screen.queryByText(/TUTELA2_MAX_RETRIES/)).toBeNull();
    expect(document.body.textContent).toMatch(/lo guardado manda sobre la variable/);
  });

  it("no habla de variables cuando el valor es el guardado o el de por defecto, pero avisa que cada caso puede fijar el modo de Jev", async () => {
    await montar({}, { ...base(), origen: { effort: { fuente: "guardado", variable: null }, "jev.modo": { fuente: "defecto", variable: null } } });
    expect(screen.queryByText(/Lo fija el servidor/)).toBeNull();
    expect(within(seccion("Jev, segunda opinión: modo")).getByText(/cada caso usa el modo de su config\.json/)).toBeTruthy();
  });

  it("guardar un solo ajuste no envía los valores que fija el servidor, y la respuesta los sigue marcando", async () => {
    const llamadas = await montar({ "PUT /api/ia": (cuerpo) => ({ cuerpo: { ...fusionar(delServidor(), cuerpo), origen: { ...delServidor().origen, max_retries: { fuente: "guardado", variable: null } } } }) }, delServidor());
    fireEvent.input(screen.getByLabelText("Reintentos por llamada"), { target: { value: "2" } });
    fireEvent.click(guardar());
    await screen.findByText("Cambios guardados.");
    expect(llamadas.find((l) => l.clave === "PUT /api/ia")?.cuerpo).toEqual({ max_retries: 2 });
    expect(screen.getByText(/TUTELA2_JEV_MODO/)).toBeTruthy();
    expect(radio(/Sombra/).checked).toBe(true);
  });

  it("al cambiar a mano un valor del servidor envía solo ese cambio", async () => {
    const llamadas = await montar(
      { "PUT /api/ia": (cuerpo) => ({ cuerpo: { ...fusionar(delServidor(), cuerpo), origen: { ...delServidor().origen, "jev.modo": { fuente: "guardado", variable: null } } } }) },
      delServidor(),
    );
    fireEvent.click(radio(/Apagado/));
    fireEvent.click(guardar());
    await screen.findByText("Cambios guardados.");
    expect(llamadas.find((l) => l.clave === "PUT /api/ia")?.cuerpo).toEqual({ jev: { modo: "apagado" } });
  });
});
