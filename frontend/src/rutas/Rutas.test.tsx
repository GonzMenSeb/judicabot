import { act, render, screen, waitFor } from "@testing-library/preact";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Rutas, mostrada } from "./Rutas";
import { coincidir, ruta, sincronizar } from "./router";

vi.mock("../vistas/inicio", () => ({ default: () => <div data-vista="inicio"><h1>Inicio</h1></div> }));
vi.mock("../vistas/borrador", () => ({
  default: () => {
    throw new Error("falla al dibujar");
  },
}));

const irA = async (hash: string) => {
  await act(async () => {
    history.replaceState(null, "", hash);
    sincronizar();
  });
};

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  mostrada.value = null;
  history.replaceState(null, "", "/");
  ruta.value = coincidir("");
});

describe("Rutas: una vista que lanza al dibujarse", () => {
  it("muestra un aviso con salida en vez de dejar la pantalla congelada, y navegar a otra vista lo supera", async () => {
    render(<Rutas />);
    await screen.findByRole("heading", { name: "Inicio" });

    await irA("#/segunda/c1/borrador");
    const aviso = await screen.findByText("Esta pantalla no se pudo mostrar");
    expect(aviso.closest(".aviso")?.textContent).toMatch(/avise a quien administra/);
    expect(screen.getByRole("button", { name: "Recargar" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Inicio" })).toBeNull();

    const inicio = screen.getByRole("link", { name: "Ir al inicio" });
    expect(inicio.getAttribute("href")).toBe("#/");
    await irA("#/");
    await waitFor(() => expect(screen.queryByText("Esta pantalla no se pudo mostrar")).toBeNull());
    expect(await screen.findByRole("heading", { name: "Inicio" })).toBeTruthy();
  });
});
