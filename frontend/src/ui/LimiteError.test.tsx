import { fireEvent, render, screen } from "@testing-library/preact";
import { useState } from "preact/hooks";
import { describe, expect, it, vi } from "vitest";
import { LimiteError } from "./LimiteError";

function Rota({ falla }: { falla: boolean }) {
  if (falla) throw new Error("boom");
  return <p>contenido sano</p>;
}

describe("LimiteError", () => {
  it("muestra a los hijos mientras no fallen", () => {
    render(
      <LimiteError alFallar={() => <p>cayó</p>}>
        <Rota falla={false} />
      </LimiteError>,
    );
    expect(screen.getByText("contenido sano")).toBeTruthy();
  });

  it("si un hijo lanza al dibujarse, muestra lo de alFallar y registra el error", () => {
    const registro = vi.fn();
    render(
      <LimiteError alFallar={(e) => <p>cayó: {(e as Error).message}</p>} alRegistrar={registro}>
        <Rota falla />
      </LimiteError>,
    );
    expect(screen.getByText("cayó: boom")).toBeTruthy();
    expect(screen.queryByText("contenido sano")).toBeNull();
    expect(registro).toHaveBeenCalledOnce();
  });

  it("registra en la consola por defecto", () => {
    const consola = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(
      <LimiteError alFallar={() => <p>cayó</p>}>
        <Rota falla />
      </LimiteError>,
    );
    expect(consola).toHaveBeenCalled();
    consola.mockRestore();
  });

  it("un hijo que sigue sano no se ve afectado por otro límite que cayó", () => {
    function Dos() {
      const [n, setN] = useState(0);
      return (
        <>
          <LimiteError alFallar={() => <p>cayó A</p>} alRegistrar={() => undefined}>
            <Rota falla />
          </LimiteError>
          <LimiteError alFallar={() => <p>cayó B</p>}>
            <button onClick={() => setN(n + 1)}>sumar {n}</button>
          </LimiteError>
        </>
      );
    }
    render(<Dos />);
    expect(screen.getByText("cayó A")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "sumar 0" }));
    expect(screen.getByRole("button", { name: "sumar 1" })).toBeTruthy();
  });
});
