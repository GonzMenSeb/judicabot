import { render, screen } from "@testing-library/preact";
import { describe, expect, it } from "vitest";
import { AccionFinal } from "./Acciones";

const REGLAS = {
  caso_concreto: ["BLOQUEA: Ningún párrafo del caso concreto contiene un marcador de una cita verificada. Regla: use [[CITA:id]]."],
};

describe("AccionFinal con reglas de calidad sin cumplir", () => {
  it("un fallo con reglas sin cumplir no se presenta como listo: dice que requiere revisión y cuáles", () => {
    render(<AccionFinal caso="c1" estado="terminado" reglas={REGLAS} />);
    expect(screen.getByText("El fallo se generó, pero requiere revisión.")).toBeTruthy();
    expect(screen.queryByText(/El fallo y los documentos están listos/)).toBeNull();
    expect(screen.getByText(/No se cumplió 1 regla de calidad: 1 en el caso concreto\./)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ver el fallo y la revisión" }).getAttribute("href")).toBe("#/segunda/c1/fallo");
    expect(document.querySelector(".tz-fin-revision")).not.toBeNull();
  });

  it("un borrador con reglas sin cumplir avisa antes de pedir la decisión", () => {
    render(<AccionFinal caso="c1" estado="esperando_decision" reglas={{ apertura: ["BLOQUEA: Los identificadores de reparo (R1, R2, ...) deben ser únicos."] }} />);
    expect(screen.getByText("El borrador está listo, pero requiere revisión. Faltan sus decisiones.")).toBeTruthy();
    expect(screen.getByText(/1 en la apertura/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ver el borrador" }).getAttribute("href")).toBe("#/segunda/c1/borrador");
  });

  it("sin reglas sin cumplir conserva los mensajes de siempre", () => {
    const { unmount } = render(<AccionFinal caso="c1" estado="terminado" reglas={{}} />);
    expect(screen.getByText("El fallo y los documentos están listos.")).toBeTruthy();
    expect(document.querySelector(".tz-fin-revision")).toBeNull();
    unmount();
    render(<AccionFinal caso="c1" estado="esperando_decision" />);
    expect(screen.getByText("El borrador está listo. Faltan sus decisiones.")).toBeTruthy();
  });
});
