import { render, screen } from "@testing-library/preact";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Vista } from "../../api/contrato";

const get = vi.hoisted(() => vi.fn());

vi.mock("../../api", async (importar) => {
  const real = await importar<typeof import("../../api")>();
  return { ...real, api: { ...real.api, get: (...args: unknown[]) => get(...args) } };
});
vi.mock("./Visor", () => ({
  Visor: () => {
    throw new Error("falla al dibujar");
  },
}));

import Fallo from "./index";

const P = "02SegundaInstancia/C01Principal";
const VISTA: Vista = {
  tipo: "fallo",
  sha256: "x",
  paginas: [{ bloques: [{ id: "p", tipo: "parrafo", origen: "modelo", seccion: null, segmentos: [{ texto: "hola" }] }] }],
  citas: [],
  indice: [],
};

beforeEach(() => {
  get.mockReset();
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  get.mockImplementation((ruta: string) => {
    if (ruta.endsWith("/vista/fallo")) return Promise.resolve(VISTA);
    if (ruta.endsWith("/salidas")) return Promise.resolve({ archivos: [`${P}/003FalloSegunda1.docx`] });
    if (ruta.endsWith("/estado")) return Promise.resolve({ estado: "terminado", salidas: [], resumen: {}, job_activo: null });
    return Promise.resolve({ id: "c", nombre: "Caso", radicado: null, juzgado_a_quo: null, etapa: 4 });
  });
});

describe("Fallo: el visor se cae al dibujar", () => {
  it("el límite de error muestra el aviso y conserva las descargas en vez de congelar la pantalla", async () => {
    render(<Fallo caso="caso-1" />);
    expect(await screen.findByText("El fallo no tiene vista previa")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Descargar fallo" })).toBeTruthy();
    expect(screen.queryByText("Cargando el fallo…")).toBeNull();
  });
});
