import type { APIRequestContext } from "@playwright/test";
import { capturar, correr, crearCaso, decisionSintetica, descargar, expect, idDeCaso, parrafosDocx, test } from "../apoyo";

const JUEZ_NUEVO = "JUEZ DE PRUEBA E2E";
const JUEZ_ORIGINAL = "SANTIAGO ALEJANDRO CADAVID DUQUE";

const juezDe = async (request: APIRequestContext, id: string): Promise<string> =>
  ((await (await request.get(`/api/casos/${id}/config`)).json()) as { despacho: { juez: string } }).despacho.juez;

test.describe.configure({ mode: "serial" });

test("formato: editar un campo, guardar y conservar tras recargar", async ({ page, request }) => {
  await page.goto("/#/formato");
  await expect(page).toHaveURL(/#\/configuracion\/formato$/);
  await expect(page.getByRole("dialog", { name: "Configuración" }).getByRole("heading", { name: "Formato de documentos", level: 1 })).toBeVisible();
  const juez = page.getByRole("textbox", { name: "Nombre del juez", exact: true });
  await expect(juez).toHaveValue(JUEZ_ORIGINAL);
  await expect(page.getByRole("region", { name: "Cambios sin guardar" })).toHaveCount(0);
  await juez.fill(JUEZ_NUEVO);
  await expect(page.getByRole("region", { name: "Cambios sin guardar" })).toBeVisible();
  await expect(page.getByRole("region", { name: /Vista previa: Fallo/ })).toContainText(JUEZ_NUEVO);
  await capturar(page, "14-formato-editado");
  await page.getByRole("button", { name: "Guardar formato" }).click();
  await expect(page.getByRole("region", { name: "Cambios sin guardar" })).toBeHidden();
  const guardado = (await (await request.get("/api/formato")).json()) as { valores: { juez: string } };
  expect(guardado.valores.juez).toBe(JUEZ_NUEVO);
  await page.reload();
  await expect(page).toHaveURL(/#\/configuracion\/formato$/);
  await expect(page.getByRole("textbox", { name: "Nombre del juez", exact: true })).toHaveValue(JUEZ_NUEVO);
  await capturar(page, "15-formato-guardado");
});

test("formato: la guardia de cambios sin guardar y descartar", async ({ page }) => {
  await page.goto("/#/formato");
  const ciudad = page.getByRole("textbox", { name: "Ciudad", exact: true });
  await expect(ciudad).toHaveValue("Medellín");
  await ciudad.fill("Bogotá");
  const panel = page.getByRole("dialog", { name: "Configuración" });
  const cerrar = panel.getByRole("button", { name: "Cerrar configuración" });
  await cerrar.click();
  const dialogo = page.getByRole("dialog", { name: "Hay cambios sin guardar" });
  await expect(dialogo).toBeVisible();
  await expect(dialogo.getByRole("button", { name: "Seguir editando" })).toBeFocused();
  await dialogo.getByRole("button", { name: "Seguir editando" }).click();
  await expect(dialogo).toBeHidden();
  await expect(page).toHaveURL(/#\/configuracion\/formato$/);
  await expect(panel).toBeVisible();
  await expect(ciudad).toHaveValue("Bogotá");
  await capturar(page, "16-formato-guardia");
  await page.getByRole("button", { name: "Descartar" }).click();
  await expect(ciudad).toHaveValue("Medellín");
  await ciudad.fill("Cali");
  await page.keyboard.press("Escape");
  await dialogo.getByRole("button", { name: "Salir sin guardar" }).click();
  await expect(page).toHaveURL(/#\/$/);
  await expect(panel).toBeHidden();
  await expect(page.getByRole("heading", { name: "Elige el proceso a realizar" })).toBeVisible();
  await expect
    .poll(
      () =>
        page.evaluate(() => {
          const evento = new Event("beforeunload", { cancelable: true });
          window.dispatchEvent(evento);
          return evento.defaultPrevented;
        }),
      { message: "tras salir sin guardar no debe quedar la guardia de beforeunload", timeout: 5000 },
    )
    .toBe(false);
  await page.goto("/#/formato");
  await expect(page.getByRole("textbox", { name: "Ciudad", exact: true })).toHaveValue("Medellín");
});

test("formato: señala los datos obligatorios y enfoca solo la línea que excede el límite", async ({ page, vigilante }) => {
  vigilante.permitir(422, /\/api\/formato$/);
  await page.goto("/#/formato");
  const juez = page.getByRole("textbox", { name: "Nombre del juez", exact: true });
  const guardar = page.getByRole("button", { name: "Guardar formato" });
  await expect(juez).toHaveAttribute("aria-required", "true");
  await juez.fill("  ");
  await guardar.click();
  await expect(juez).toBeFocused();
  await expect(juez).toHaveAttribute("aria-invalid", "true");
  await expect(juez).toHaveAccessibleDescription(/no puede quedar vacío/i);
  await juez.fill(JUEZ_NUEVO);
  const pie = page.getByRole("group", { name: "Pie de página del fallo (plantilla B)" });
  const primera = pie.getByRole("textbox").nth(0);
  const segunda = pie.getByRole("textbox").nth(1);
  await primera.fill("Línea válida");
  await segunda.fill("x".repeat(201));
  await expect(pie.getByText("201 de 200 caracteres: acórtelo")).toBeVisible();
  await guardar.click();
  await expect(segunda).toBeFocused();
  await expect(segunda).toHaveAttribute("aria-invalid", "true");
  await expect(primera).not.toHaveAttribute("aria-invalid", "true");
  await capturar(page, "formato-linea-invalida");
});

test("formato: desde Documentos se aplica el formato vigente a un caso antes de iniciar", async ({ page, request }) => {
  const nombre = "Caso formato pendiente";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  expect(await juezDe(request, id)).toBe(JUEZ_NUEVO);
  await page.getByRole("banner").getByRole("link", { name: /^Configuración/ }).click();
  const panel = page.getByRole("dialog", { name: "Configuración" });
  await panel.getByRole("textbox", { name: "Nombre del juez", exact: true }).fill(JUEZ_ORIGINAL);
  await panel.getByRole("button", { name: "Guardar formato" }).click();
  await expect(panel.getByRole("region", { name: "Cambios sin guardar" })).toHaveCount(0);
  await panel.getByRole("button", { name: "Cerrar configuración" }).click();
  const formato = page.getByRole("region", { name: "Formato de los documentos" });
  await expect(formato).toContainText(JUEZ_NUEVO);
  await formato.getByRole("button", { name: "Usar el formato actual" }).click();
  await expect(formato).toContainText("Coincide con el formato de Configuración.");
  expect(await juezDe(request, id)).toBe(JUEZ_ORIGINAL);
  const auto = await descargar(page, page.getByRole("link", { name: /Descargar Auto que asume el conocimiento/ }), "formato-aplicado");
  expect(parrafosDocx(auto.ruta).join("\n")).toContain(JUEZ_ORIGINAL);
  await page.getByRole("banner").getByRole("link", { name: /^Configuración/ }).click();
  await panel.getByRole("textbox", { name: "Nombre del juez", exact: true }).fill(JUEZ_NUEVO);
  await panel.getByRole("button", { name: "Guardar formato" }).click();
  await expect(panel.getByRole("region", { name: "Cambios sin guardar" })).toHaveCount(0);
});

test("formato: un caso nuevo usa el formato guardado y el existente conserva el suyo", async ({ page, request }) => {
  test.setTimeout(120_000);
  const idA = await idDeCaso(request, "Caso A amparo");
  await crearCaso(page, "Caso C formato");
  const idC = await idDeCaso(request, "Caso C formato");
  expect(await juezDe(request, idC)).toBe(JUEZ_NUEVO);
  expect(await juezDe(request, idA)).toBe(JUEZ_ORIGINAL);

  await correr(request, idC, { cmd: "iniciar" });
  await correr(request, idC, { cmd: "decidir", decision: decisionSintetica() });
  await page.goto(`/#/segunda/${idC}/fallo`);
  const nuevo = await descargar(page, page.getByRole("link", { name: "Descargar fallo" }), "formato-c");
  const textoNuevo = parrafosDocx(nuevo.ruta).join("\n");
  expect(textoNuevo).toContain(JUEZ_NUEVO);
  expect(textoNuevo).not.toContain(JUEZ_ORIGINAL);

  await page.goto(`/#/segunda/${idA}/fallo`);
  const viejo = await descargar(page, page.getByRole("link", { name: "Descargar fallo" }), "formato-a");
  const textoViejo = parrafosDocx(viejo.ruta).join("\n");
  expect(textoViejo).toContain(JUEZ_ORIGINAL);
  expect(textoViejo).not.toContain(JUEZ_NUEVO);
  await page.goto(`/#/segunda/${idA}/documentos`);
  const formato = page.getByRole("region", { name: "Formato de los documentos" });
  await expect(formato).toContainText("El caso conserva su formato.");
  await expect(formato.getByRole("button", { name: "Usar el formato actual" })).toHaveCount(0);
});
