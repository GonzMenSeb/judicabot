import { render, screen, within } from "@testing-library/preact";
import { describe, expect, it } from "vitest";
import { AvisoInterrupcion, interrupcionDe, mensajeDock, resumirInstruccion } from "./avanceCaso";

describe("resumirInstruccion", () => {
  it("colapsa espacios y saltos de línea", () => {
    expect(resumirInstruccion("  El a quo\n\n declaró   improcedente.  ")).toBe("El a quo declaró improcedente.");
  });

  it("deja intacto lo que cabe", () => {
    expect(resumirInstruccion("a".repeat(140))).toBe("a".repeat(140));
  });

  it("corta lo que pasa del máximo y añade «…» sin superarlo", () => {
    const resumen = resumirInstruccion("palabra ".repeat(40));
    expect(resumen.endsWith("…")).toBe(true);
    expect(resumen.length).toBeLessThanOrEqual(140);
    expect(resumirInstruccion("abcdefghij", 5)).toBe("abcd…");
  });
});

describe("interrupcionDe", () => {
  const error = (decision: { accion?: string } | null, extra: Record<string, unknown> = {}) => ({ estado: "error", job_activo: null, resumen: { decision }, ...extra });

  it("distingue una decisión guardada, una corrección fallida y una redacción que no terminó", () => {
    expect(interrupcionDe(error({ accion: "decidir" }))).toBe("decision");
    expect(interrupcionDe(error({ accion: "rehacer_apertura" }))).toBe("correccion");
    expect(interrupcionDe(error({ accion: "rehacer_consideraciones" }))).toBe("correccion");
    expect(interrupcionDe(error(null))).toBe("redaccion");
    expect(interrupcionDe({ estado: "error" })).toBe("redaccion");
  });

  it("no hay interrupción sin error, con una ejecución en curso ni sin estado", () => {
    expect(interrupcionDe(null)).toBeNull();
    expect(interrupcionDe({ estado: "esperando_decision", resumen: { decision: { accion: "rehacer_apertura" } } })).toBeNull();
    expect(interrupcionDe(error({ accion: "decidir" }, { job_activo: "j1" }))).toBeNull();
  });

  it("la barra del borrador da un título y un motivo para cada interrupción", () => {
    for (const interrupcion of ["correccion", "decision", "redaccion"] as const) {
      const { titulo, linea } = mensajeDock(interrupcion);
      expect(titulo).not.toBe("");
      expect(linea).toContain("desde Proceso");
    }
  });
});

describe("AvisoInterrupcion", () => {
  it("cita lo que se pidió y dice que lo que se ve es el borrador anterior", () => {
    render(
      <AvisoInterrupcion
        caso="c 1"
        estado={{ estado: "error", error: "Quedó a medias.", resumen: { decision: { accion: "rehacer_apertura", instruccion: "  Corrija\nlas fechas. " } } }}
      />,
    );
    const aviso = screen.getByRole("alert");
    expect(within(aviso).getByText("Su última corrección no se pudo aplicar")).toBeTruthy();
    expect(aviso.textContent).toContain("Pidió: «Corrija las fechas.». Lo que ve es el borrador anterior, sin cambios. Quedó a medias.");
    expect(within(aviso).getByRole("link", { name: "Ir al proceso para continuar" }).getAttribute("href")).toBe("#/segunda/c%201/proceso");
  });

  it("no inventa lo que se pidió ni un error que no hay", () => {
    render(<AvisoInterrupcion caso="c1" estado={{ estado: "error", resumen: { decision: { accion: "rehacer_apertura" } } }} />);
    expect(screen.getByRole("alert").textContent).toContain("Su última corrección no se pudo aplicarLo que ve es el borrador anterior, sin cambios. El proceso quedó a medias.");
  });

  it("no pinta nada si el caso no está interrumpido", () => {
    const { container } = render(<AvisoInterrupcion caso="c1" estado={{ estado: "esperando_decision" }} />);
    expect(container.textContent).toBe("");
  });
});
