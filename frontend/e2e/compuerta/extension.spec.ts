import { chromium, expect, test } from "@playwright/test";
import { resolve } from "node:path";

test("la extensión se conecta al servidor con compuerta y recuerda solo la ficha tras reiniciar", async ({ baseURL }, testInfo) => {
  if (!baseURL || !process.env.E2E_CLAVE) throw new Error("Falta configurar el servidor con compuerta");
  const carpeta = resolve(import.meta.dirname, "../../../extension");
  const perfil = testInfo.outputPath("perfil-chrome");
  const abrir = () => chromium.launchPersistentContext(perfil, {
    channel: "chromium",
    args: [`--disable-extensions-except=${carpeta}`, `--load-extension=${carpeta}`],
  });

  for (const reinicio of [false, true]) {
    const contexto = await abrir();
    try {
      const trabajador = contexto.serviceWorkers()[0] ?? await contexto.waitForEvent("serviceworker");
      const id = new URL(trabajador.url()).hostname;
      const ventana = await contexto.newPage();
      await ventana.goto(`chrome-extension://${id}/ventana.html`);
      if (!reinicio) {
        await expect(ventana.getByText("Escriba la contraseña de judicabot para conectar.")).toBeVisible();
        await ventana.locator("#servidor").fill(baseURL);
        await ventana.locator("#contrasena").fill(process.env.E2E_CLAVE);
        await ventana.getByRole("button", { name: "Conectar", exact: true }).click();
      }
      await expect(ventana.getByText(`Conectada a ${baseURL}.`)).toBeVisible();
      await expect(ventana.locator("#contrasena")).toHaveValue("");
      const claves = await trabajador.evaluate(async () => {
        const extension = (globalThis as unknown as { chrome: { storage: { local: { get: (campos: null) => Promise<Record<string, unknown>> } } } }).chrome;
        return Object.keys(await extension.storage.local.get(null)).sort();
      });
      expect(claves).toEqual(["detalle", "estado", "ficha", "servidor"]);
    } finally {
      await contexto.close();
    }
  }
});
