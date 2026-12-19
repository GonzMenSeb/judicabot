import { render, screen, waitFor } from "@testing-library/preact";
import type { ComponentType } from "preact";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MENSAJE_NO_DISPONIBLE, MENSAJE_RESPUESTA, mensajeSinTexto } from "../api/cliente";
import Borrador from "./borrador";
import Casos from "./casos";
import Decision from "./decision";
import Documentos from "./documentos";
import Fallo from "./fallo";
import Formato from "./formato";
import InteligenciaArtificial from "./ia";
import Proceso from "./proceso";
import type { PropsVista } from "./tipos";

afterEach(() => vi.unstubAllGlobals());

const PANTALLAS: [string, ComponentType<PropsVista>][] = [
  ["Casos", Casos as ComponentType<PropsVista>],
  ["Documentos", Documentos],
  ["Proceso", Proceso],
  ["Borrador", Borrador],
  ["Decisión", Decision],
  ["Fallo", Fallo],
  ["Formato", Formato as ComponentType<PropsVista>],
  ["Inteligencia artificial", InteligenciaArtificial as ComponentType<PropsVista>],
];

const TECNICO = /\bError \d{3}\b|Unexpected token|is not valid JSON|<html|Bad Gateway|nginx|Field required|Internal Server Error|Not Found/i;

const FALLAS: [string, () => Response, string][] = [
  ["502 con la página HTML del proxy", () => new Response("<html><h1>502 Bad Gateway</h1><hr>nginx</html>", { status: 502, headers: { "Content-Type": "text/html" } }), MENSAJE_NO_DISPONIBLE],
  ["503 sin cuerpo", () => new Response("", { status: 503 }), MENSAJE_NO_DISPONIBLE],
  ["500 con texto plano", () => new Response("Internal Server Error", { status: 500 }), mensajeSinTexto(500)],
  ["200 con una página HTML (portal o proxy)", () => new Response("<html><body>Inicie sesión</body></html>", { status: 200, headers: { "Content-Type": "text/html" } }), MENSAJE_RESPUESTA],
  ["422 de validación de FastAPI", () => new Response(JSON.stringify({ detail: [{ type: "missing", loc: ["query", "x"], msg: "Field required" }] }), { status: 422, headers: { "Content-Type": "application/json" } }), mensajeSinTexto(422)],
];

describe("pantallas: un fallo del servidor sin texto propio se explica en español", () => {
  for (const [pantalla, Vista] of PANTALLAS) {
    describe(pantalla, () => {
      it.each(FALLAS)("%s", async (_nombre, respuesta, esperado) => {
        vi.stubGlobal("fetch", vi.fn(async () => respuesta()));
        render(<Vista caso="c1" />);
        await waitFor(() => expect(document.body.textContent).toContain(esperado));
        const avisos = screen.getAllByRole("alert").map((a) => a.textContent ?? "");
        expect(avisos.join(" ")).toContain(esperado);
        expect(document.body.textContent).not.toMatch(TECNICO);
      });
    });
  }
});
