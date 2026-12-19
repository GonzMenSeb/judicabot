import { casosDir, crearCaso, expect, idDeCaso, test } from "../apoyo";
import { existsSync } from "node:fs";
import { join } from "node:path";

test("eliminar con el teclado: el foco pasa a «Deshacer», el aviso espera y Enter restaura el caso", async ({ page, request }) => {
  const nombre = "Caso para eliminar con teclado";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await page.goto("/#/segunda");
  const lista = page.getByRole("region", { name: "Casos" });
  const ficha = lista.getByRole("article").filter({ hasText: nombre });
  await ficha.getByRole("button", { name: `Eliminar: ${nombre}` }).focus();
  await page.keyboard.press("Enter");
  const dialogo = page.getByRole("dialog", { name: "¿Eliminar este caso?" });
  await expect(dialogo.getByRole("button", { name: "Cancelar" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(dialogo.getByRole("button", { name: "Eliminar caso" })).toBeFocused();
  await page.keyboard.press("Enter");

  const aviso = page.locator(".toast").filter({ hasText: `Se eliminó «${nombre}».` });
  const deshacer = aviso.getByRole("button", { name: "Deshacer" });
  await expect(deshacer).toBeFocused();
  expect(existsSync(join(casosDir(), id))).toBe(false);

  await page.waitForTimeout(10_500);
  await expect(aviso).toBeVisible();
  await expect(deshacer).toBeFocused();

  await page.keyboard.press("Enter");
  await expect(page.locator(".toast").filter({ hasText: `Se restauró «${nombre}».` })).toBeVisible();
  await expect(ficha).toHaveCount(1);
  expect(existsSync(join(casosDir(), id))).toBe(true);
  await expect(lista.getByRole("heading", { name: "Casos", level: 2 })).toBeFocused();
});

test("eliminar con el teclado: Escape cierra el aviso y el foco queda en el contenido, no en <body>", async ({ page, request }) => {
  const nombre = "Caso para descartar el aviso";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await page.goto("/#/segunda");
  const ficha = page.getByRole("region", { name: "Casos" }).getByRole("article").filter({ hasText: nombre });
  await ficha.getByRole("button", { name: `Eliminar: ${nombre}` }).focus();
  await page.keyboard.press("Enter");
  const dialogo = page.getByRole("dialog", { name: "¿Eliminar este caso?" });
  await expect(dialogo.getByRole("button", { name: "Cancelar" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(dialogo.getByRole("button", { name: "Eliminar caso" })).toBeFocused();
  await page.keyboard.press("Enter");
  const aviso = page.locator(".toast").filter({ hasText: `Se eliminó «${nombre}».` });
  await expect(aviso.getByRole("button", { name: "Deshacer" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(aviso).toHaveCount(0);
  await expect(page.locator("#contenido")).toBeFocused();
  expect(existsSync(join(casosDir(), id))).toBe(false);
});

test("Documentos nombra el proveedor y el modelo que usará el caso, y a quién se envía el texto", async ({ page, request }) => {
  const nombre = "Caso con proveedor propio";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const base = `/api/casos/${id}`;
  const frase = page.getByText(/Redactar apertura y consideraciones/);

  await page.goto(`/#/segunda/${id}/documentos`);
  await expect(frase).toHaveText(/con Sonnet 5\.5 tarda unos minutos.*Se envía el texto de los documentos a Anthropic\./);

  const config = (await (await request.get(`${base}/config`)).json()) as { llm: Record<string, unknown> };
  for (const [llm, esperado, noDebe] of [
    [{ proveedor: "gemini" }, /con Gemini 4 Argon tarda.*a Gemini \(Google\)\./, /Sonnet|Anthropic/],
    [{ proveedor: "anthropic", modelo: "claude-haiku-5-5" }, /con Haiku 5\.5 tarda.*a Anthropic\./, /Sonnet/],
    [{ proveedor: "fake" }, /con el proveedor de prueba tarda unos minutos y se detiene antes de la decisión\.$/, /Se envía|Sonnet|Anthropic/],
  ] as const) {
    const guardado = await request.put(`${base}/config`, { data: { ...config, llm: { ...config.llm, ...llm } } });
    expect(guardado.ok()).toBeTruthy();
    await page.reload();
    await expect(frase).toHaveText(esperado);
    await expect(frase).not.toHaveText(noDebe);
  }
  expect((await request.put(`${base}/config`, { data: config })).ok()).toBeTruthy();
});

test("Inteligencia artificial avisa que el texto del expediente sale al proveedor, con el art. 8.6", async ({ page }) => {
  await page.goto("/#/configuracion/ia");
  const aviso = page.locator(".aviso").filter({ hasText: "El texto del expediente sale del despacho" });
  await expect(aviso).toContainText("Al redactar, el servidor envía a Anthropic el texto de los documentos del caso");
  await expect(aviso).toContainText("art. 8.6 del Acuerdo PCSJA24-12243");
  await page.locator("label", { hasText: "Gemini (Google)" }).first().click();
  await expect(aviso).toContainText("envía a Gemini (Google)");
});
