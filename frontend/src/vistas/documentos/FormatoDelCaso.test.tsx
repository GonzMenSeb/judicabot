import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toasts } from "../../estado";
import { configuracion } from "../../rutas";
import { VALORES_MOCK } from "../formato/mock";
import { difiere, FormatoDelCaso } from "./FormatoDelCaso";

interface Llamada {
  metodo: string;
  ruta: string;
}

type Salida = { estado: number; cuerpo: unknown };

const ok = (cuerpo: unknown): Salida => ({ estado: 200, cuerpo });
const NUEVO = { ...VALORES_MOCK, juez: "JUEZ NUEVO POSTERIOR", ciudad: "Barranquilla" };

function instalar(rutas: Record<string, () => Salida>) {
  const llamadas: Llamada[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (ruta: string, init?: RequestInit) => {
      const metodo = init?.method ?? "GET";
      llamadas.push({ metodo, ruta });
      const manejador = rutas[`${metodo} ${ruta}`];
      const salida = manejador ? manejador() : { estado: 404, cuerpo: { detail: "sin ruta" } };
      return { ok: salida.estado < 400, status: salida.estado, json: async () => salida.cuerpo };
    }),
  );
  return llamadas;
}

const formato = (valores = VALORES_MOCK, plantilla_gen: "A" | "B" = "B") => ok({ campos: [], valores, plantilla_gen, documentos: [] });
const config = (despacho = VALORES_MOCK, plantilla_gen: "A" | "B" = "B") => ok({ despacho, plantilla_gen });

beforeEach(() => {
  toasts.value = [];
  configuracion.value = null;
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("difiere", () => {
  it("compara los campos del formato y la plantilla, también las listas", () => {
    const vigente = { valores: VALORES_MOCK, plantilla_gen: "B" as const };
    expect(difiere({ caso: { despacho: { ...VALORES_MOCK }, plantilla_gen: "B" }, vigente })).toBe(false);
    expect(difiere({ caso: { despacho: { ...VALORES_MOCK, juez: "OTRO" }, plantilla_gen: "B" }, vigente })).toBe(true);
    expect(difiere({ caso: { despacho: { ...VALORES_MOCK }, plantilla_gen: "A" }, vigente })).toBe(true);
    expect(difiere({ caso: { despacho: { ...VALORES_MOCK, pie_fallo: ["otra línea"] }, plantilla_gen: "B" }, vigente })).toBe(true);
  });

  it("ignora los campos de la configuración del caso que no son del formato", () => {
    const vigente = { valores: VALORES_MOCK, plantilla_gen: "B" as const };
    expect(difiere({ caso: { despacho: { ...VALORES_MOCK, extra: "x" } as typeof VALORES_MOCK, plantilla_gen: "B" }, vigente })).toBe(false);
  });
});

describe("FormatoDelCaso", () => {
  it("con el mismo formato lo dice y no ofrece aplicar nada", async () => {
    instalar({ "GET /api/casos/c1/config": () => config(), "GET /api/formato": () => formato() });
    render(<FormatoDelCaso caso="c1" editable onAplicado={() => {}} />);

    expect(await screen.findByText("Coincide con el formato de Configuración.")).toBeTruthy();
    expect(screen.getByText(/Este caso usa: .* · Generación B\./)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Usar el formato actual" })).toBeNull();
  });

  it("si el formato guardado no se pudo leer lo avisa, no afirma que coincide y no ofrece aplicar lo de fábrica", async () => {
    const aviso = "El archivo del formato guardado (.formato.json) no se pudo leer: no es un JSON válido (línea 3, columna 1).";
    instalar({ "GET /api/casos/c1/config": () => config(), "GET /api/formato": () => ok({ ...(formato(NUEVO, "A").cuerpo as object), aviso }) });
    render(<FormatoDelCaso caso="c1" editable onAplicado={() => {}} />);

    expect(await screen.findByText("El formato guardado en Configuración no se pudo leer")).toBeTruthy();
    expect(screen.getByText(/no es un JSON válido \(línea 3, columna 1\)/)).toBeTruthy();
    expect(screen.queryByText("Coincide con el formato de Configuración.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Usar el formato actual" })).toBeNull();
    expect(screen.queryByText("El formato de Configuración es distinto del de este caso.")).toBeNull();
  });

  it("si el formato cambió y el caso aún no inició la redacción ofrece usar el actual", async () => {
    instalar({ "GET /api/casos/c1/config": () => config(), "GET /api/formato": () => formato(NUEVO, "A") });
    render(<FormatoDelCaso caso="c1" editable onAplicado={() => {}} />);

    expect(await screen.findByText("El formato de Configuración es distinto del de este caso.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Usar el formato actual" })).toBeTruthy();
    expect(screen.queryByText("Coincide con el formato de Configuración.")).toBeNull();
  });

  it("si la redacción ya inició no deja cambiarlo y dice qué hacer", async () => {
    instalar({ "GET /api/casos/c1/config": () => config(), "GET /api/formato": () => formato(NUEVO) });
    render(<FormatoDelCaso caso="c1" editable={false} onAplicado={() => {}} />);

    expect(await screen.findByText(/El caso conserva su formato\. Para usar el nuevo, cree otro caso\./)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Usar el formato actual" })).toBeNull();
  });

  it("al aplicar, llama al servidor, avisa, recarga el caso y pasa a coincidir", async () => {
    let aplicado = false;
    const llamadas = instalar({
      "GET /api/casos/c1/config": () => (aplicado ? config(NUEVO, "A") : config()),
      "GET /api/formato": () => formato(NUEVO, "A"),
      "POST /api/casos/c1/formato": () => {
        aplicado = true;
        return ok({ valores: NUEVO, plantilla_gen: "A" });
      },
    });
    const onAplicado = vi.fn();
    render(<FormatoDelCaso caso="c1" editable onAplicado={onAplicado} />);

    fireEvent.click(await screen.findByRole("button", { name: "Usar el formato actual" }));

    expect(await screen.findByText("Coincide con el formato de Configuración.")).toBeTruthy();
    expect(llamadas.filter((l) => l.metodo === "POST").map((l) => l.ruta)).toEqual(["/api/casos/c1/formato"]);
    expect(onAplicado).toHaveBeenCalledTimes(1);
    expect(toasts.value.map((t) => t.texto)).toEqual(["Formato actual aplicado a este caso. Los documentos previos se rehicieron con él."]);
    expect(screen.getByText(/JUEZ NUEVO POSTERIOR · Barranquilla · Generación A\./)).toBeTruthy();
  });

  it("si el servidor responde 409 muestra su mensaje, recarga el caso y no avisa de éxito", async () => {
    const onAplicado = vi.fn();
    instalar({
      "GET /api/casos/c1/config": () => config(),
      "GET /api/formato": () => formato(NUEVO),
      "POST /api/casos/c1/formato": () => ({ estado: 409, cuerpo: { detail: "La redacción de este caso ya inició: conserva su formato." } }),
    });
    render(<FormatoDelCaso caso="c1" editable onAplicado={onAplicado} />);

    fireEvent.click(await screen.findByRole("button", { name: "Usar el formato actual" }));

    expect(await screen.findByText("La redacción de este caso ya inició: conserva su formato.")).toBeTruthy();
    expect(onAplicado).toHaveBeenCalledTimes(1);
    expect(toasts.value).toEqual([]);
  });

  it("si falla por otra causa conserva el botón para reintentar", async () => {
    instalar({
      "GET /api/casos/c1/config": () => config(),
      "GET /api/formato": () => formato(NUEVO),
      "POST /api/casos/c1/formato": () => ({ estado: 503, cuerpo: { detail: "No se pudo escribir en el disco: sin espacio." } }),
    });
    render(<FormatoDelCaso caso="c1" editable onAplicado={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Usar el formato actual" }));

    expect(await screen.findByText("No se pudo escribir en el disco: sin espacio.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Usar el formato actual" })).toBeTruthy();
  });

  it("si no se puede leer la configuración del caso o el formato, no muestra nada", async () => {
    const llamadas = instalar({ "GET /api/casos/c1/config": () => config() });
    const { container } = render(<FormatoDelCaso caso="c1" editable onAplicado={() => {}} />);

    await waitFor(() => expect(llamadas.length).toBe(2));
    expect(container.innerHTML).toBe("");
  });

  it("al cerrar el panel de Configuración vuelve a leer el formato vigente", async () => {
    let vigente = formato();
    const llamadas = instalar({ "GET /api/casos/c1/config": () => config(), "GET /api/formato": () => vigente });
    configuracion.value = "formato";
    render(<FormatoDelCaso caso="c1" editable onAplicado={() => {}} />);

    expect(llamadas).toEqual([]);

    vigente = formato(NUEVO, "A");
    configuracion.value = null;

    expect(await screen.findByRole("button", { name: "Usar el formato actual" })).toBeTruthy();
    expect(llamadas.filter((l) => l.ruta === "/api/formato")).toHaveLength(1);
  });
});
