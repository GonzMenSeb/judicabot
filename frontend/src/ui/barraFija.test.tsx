import { cleanup, render } from "@testing-library/preact";
import { useRef } from "preact/hooks";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useBarraFija, VARIABLE_BARRA_FIJA } from "./barraFija";

function Barra({ aviso }: { aviso?: boolean }) {
  const barra = useRef<HTMLDivElement>(null);
  useBarraFija(barra);
  return (
    <div ref={barra} data-testid="barra">
      {aviso && <p>Aviso</p>}
    </div>
  );
}

const reserva = () => document.documentElement.style.getPropertyValue(VARIABLE_BARRA_FIJA);

function altoDeLaBarra(alto: () => number) {
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.dataset.testid === "barra" ? alto() : 0;
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("useBarraFija", () => {
  it("publica el alto de la barra más un respiro mientras está montada y lo quita al desmontarla", () => {
    altoDeLaBarra(() => 77);
    const { unmount } = render(<Barra />);
    expect(reserva()).toBe("93px");
    unmount();
    expect(reserva()).toBe("");
  });

  it("vuelve a medir cuando la barra cambia de alto con un nuevo render", () => {
    let alto = 77;
    altoDeLaBarra(() => alto);
    const { rerender } = render(<Barra />);
    expect(reserva()).toBe("93px");
    alto = 230;
    rerender(<Barra aviso />);
    expect(reserva()).toBe("246px");
  });

  it("vuelve a medir al cambiar el tamaño de la ventana", () => {
    let alto = 77;
    altoDeLaBarra(() => alto);
    render(<Barra />);
    alto = 150;
    window.dispatchEvent(new Event("resize"));
    expect(reserva()).toBe("166px");
  });

  it("sin alto medible no deja la variable puesta", () => {
    altoDeLaBarra(() => 0);
    render(<Barra />);
    expect(reserva()).toBe("");
  });
});
