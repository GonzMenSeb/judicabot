import { crearCaso, correr, expect, idDeCaso, test } from "../apoyo";

const beforeunloadPrevenido = (page: import("@playwright/test").Page) =>
  page.evaluate(() => {
    const evento = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(evento);
    return evento.defaultPrevented;
  });

test("Documentos: el error de guardar sale dentro de la barra fija, a la vista aunque la página esté desplazada", async ({ page, vigilante }) => {
  vigilante.permitir(500, /\/revision$/);
  await crearCaso(page, "Caso sintético: error visible al guardar");
  await page.route("**/api/casos/*/revision", (ruta) =>
    ruta.fulfill({ status: 500, contentType: "text/plain", body: "Internal Server Error" }),
  );
  await page.getByLabel("Firmante", { exact: true }).fill("Persona de prueba");
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  const antes = await page.evaluate(() => window.scrollY);
  expect(antes).toBeGreaterThan(300);

  await page.getByRole("button", { name: "Guardar cambios" }).click();
  const barra = page.locator(".docs-accion");
  const alerta = barra.getByRole("alert");
  await expect(alerta).toContainText("El servidor tuvo un problema (código 500)");
  await expect(alerta).not.toContainText("Error 500");
  await expect(alerta).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole("alert")).toHaveCount(1);
  expect(await page.evaluate(() => window.scrollY)).toBe(antes);
  await expect(barra.getByRole("button", { name: "Guardar cambios" })).toBeEnabled();
});

test("Documentos: un caso que ya se inició en otra pestaña muestra lo que dijo el servidor, no «ejecución en curso»", async ({ page, request, vigilante }) => {
  vigilante.permitir(409, /\/revision$/);
  const nombre = "Caso sintético: pestaña vieja";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await page.getByRole("combobox", { name: "Rol de 004.pdf" }).selectOption("anexo");
  await correr(request, id, { cmd: "iniciar" });

  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.locator(".docs-accion")).toContainText("El caso ya se inició; la revisión de documentos ya no es posible. Lo que cambió en los roles y en los datos del auto no se guardó.");
  await expect(page.getByText("Ya hay una ejecución en curso")).toHaveCount(0);
  await expect(page.locator(".docs-accion").getByRole("link", { name: "Ver el borrador" })).toBeVisible();
});

test("Documentos: salir con cambios sin guardar pide confirmación; guardar quita la advertencia", async ({ page }) => {
  await crearCaso(page, "Caso sintético: salir sin guardar");
  const url = page.url();
  await page.getByRole("combobox", { name: "Rol de 004.pdf" }).selectOption("anexo");
  expect(await beforeunloadPrevenido(page)).toBe(true);

  await page.getByRole("navigation", { name: "Migas de pan" }).getByRole("link", { name: "Segunda instancia" }).click();
  const aviso = page.getByRole("dialog", { name: "Hay cambios sin guardar" });
  await expect(aviso).toContainText("1 rol cambiado");
  expect(page.url()).toBe(url);
  await aviso.getByRole("button", { name: "Seguir editando" }).click();
  await expect(aviso).toBeHidden();
  await expect(page.getByRole("combobox", { name: "Rol de 004.pdf" })).toHaveValue("anexo");

  await page.evaluate(() => history.back());
  await expect(aviso).toBeVisible();
  await aviso.getByRole("button", { name: "Seguir editando" }).click();

  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  expect(await beforeunloadPrevenido(page)).toBe(false);
  await page.getByRole("navigation", { name: "Migas de pan" }).getByRole("link", { name: "Segunda instancia" }).click();
  await expect(page).toHaveURL(/#\/segunda$/);
});

test("Documentos: vaciar el accionante dice que se usa el nombre leído, antes y después de guardar", async ({ page, request }) => {
  const nombre = "Caso sintético: accionante vacío";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const accionante = page.getByLabel("Accionante", { exact: true });
  const leido = await accionante.inputValue();
  expect(leido).not.toBe("");
  await accionante.fill("   ");
  await expect(page.getByText("Vacío: al guardar se usará el nombre leído del expediente")).toBeVisible();
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  await expect(page.getByText(`«Accionante» quedó con el nombre leído del expediente (${leido})`)).toBeVisible();
  await expect(accionante).toHaveValue(leido);
  const estado = (await (await request.get(`/api/casos/${id}/estado`)).json()) as { resumen: { auto: { accionante: string } } };
  expect(estado.resumen.auto.accionante).toBe(leido);
});

test("Inteligencia artificial: cerrar el panel o cambiar de sección con el modo de Jev sin guardar pide confirmación", async ({ page }) => {
  await page.goto("/#/configuracion/ia");
  const panel = page.getByRole("dialog", { name: "Configuración" });
  await panel.locator("label", { hasText: "Sombra" }).click();
  await expect(panel.getByText("Hay cambios sin guardar.")).toBeVisible();
  const aviso = page.getByRole("dialog", { name: "Hay cambios sin guardar" });

  await page.keyboard.press("Escape");
  await expect(aviso).toBeVisible();
  await aviso.getByRole("button", { name: "Seguir editando" }).click();
  await panel.getByRole("button", { name: "Cerrar configuración" }).click();
  await expect(aviso).toBeVisible();
  await aviso.getByRole("button", { name: "Seguir editando" }).click();
  await panel.getByRole("link", { name: /Formato de documentos/ }).click();
  await expect(aviso).toBeVisible();
  await expect(page).toHaveURL(/#\/configuracion\/ia$/);
  await aviso.getByRole("button", { name: "Salir sin guardar" }).click();
  await expect(page).toHaveURL(/#\/configuracion\/formato$/);
});

test("Borrador: un arrastre que termina fuera del diálogo no lo cierra, y lo escrito sobrevive a cerrarlo y volver a abrirlo", async ({ page, request }) => {
  const nombre = "Caso sintético: correcciones sin perder texto";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  await page.goto(`/#/segunda/${id}/borrador`);
  await page.getByRole("button", { name: "Pedir correcciones" }).click();
  const dialogo = page.getByRole("dialog", { name: "Pedir correcciones al borrador" });
  await dialogo.locator("label.bor-dlg-opcion", { hasText: "Rehacer las consideraciones" }).click();
  const campo = dialogo.getByLabel("Qué debe corregir");
  const texto = "El a quo declaró improcedente la acción; no la negó. Corregir en antecedentes y citar el artículo 86.";
  await campo.fill(texto);

  const caja = await campo.boundingBox();
  if (!caja) throw new Error("El cuadro de texto no tiene caja");
  await page.mouse.move(caja.x + 20, caja.y + 20);
  await page.mouse.down();
  await page.mouse.move(5, 5, { steps: 10 });
  await page.mouse.up();
  await expect(dialogo).toBeVisible();
  await expect(campo).toHaveValue(texto);

  await page.mouse.click(5, 5);
  await expect(dialogo).toBeHidden();
  await page.getByRole("button", { name: "Pedir correcciones" }).click();
  await expect(campo).toHaveValue(texto);
  await expect(dialogo.getByRole("radio", { name: /Rehacer las consideraciones/ })).toBeChecked();
  await page.keyboard.press("Escape");
  await expect(dialogo).toBeHidden();
  await page.getByRole("button", { name: "Pedir correcciones" }).click();
  await expect(campo).toHaveValue(texto);
});

test("Formato: el error de guardar sale dentro de la barra fija y no mueve el panel", async ({ page, vigilante }) => {
  vigilante.permitir(500, /\/api\/formato$/);
  await page.setViewportSize({ width: 1440, height: 800 });
  await page.route("**/api/formato", (ruta) =>
    ruta.request().method() === "PUT" ? ruta.fulfill({ status: 500, contentType: "text/plain", body: "Internal Server Error" }) : ruta.continue(),
  );
  await page.goto("/#/configuracion/formato");
  await page.getByRole("textbox", { name: "Nombre del juez", exact: true }).fill("JUEZ DE PRUEBA DEL ERROR");
  const barra = page.getByRole("region", { name: "Cambios sin guardar" });
  await expect(barra).toBeVisible();
  await page.locator(".panel-contenido").evaluate((el) => (el.scrollTop = el.scrollHeight));
  const antes = await page.locator(".panel-contenido").evaluate((el) => el.scrollTop);

  await page.getByRole("button", { name: "Guardar formato" }).click();
  const alerta = barra.getByRole("alert");
  await expect(alerta).toContainText("No se pudo guardar el formato");
  await expect(alerta).toContainText("Sus cambios siguen aquí.");
  await expect(alerta).toBeInViewport({ ratio: 1 });
  expect(await page.locator(".panel-contenido").evaluate((el) => el.scrollTop)).toBe(antes);
});
