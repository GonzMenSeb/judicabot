import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import type { Page } from "@playwright/test";
import { capturar, casosDir, claveAdministracion, claveJevAdministracion, crearCaso, expect, test } from "../apoyo";

const panel = (page: Page) => page.getByRole("dialog", { name: "Configuración" });
const proveedores = (page: Page) => panel(page).getByRole("region", { name: "Mis proveedores" });
const filaDe = (page: Page, nombre: string) => proveedores(page).locator("li.prov-op", { has: page.getByRole("radio", { name: nombre, exact: true }) });
const preferencias = () => join(casosDir("administracion"), ".preferencias.json");

async function abrirIa(page: Page): Promise<void> {
  await page.goto("/#/configuracion/ia");
  await expect(panel(page).getByRole("heading", { name: "Mis proveedores" })).toBeVisible();
}

test("con la clave de la administración no hay nada que configurar ni ninguna pregunta por claves", async ({ page, request }) => {
  await abrirIa(page);
  const anthropic = filaDe(page, "Anthropic");
  await expect(page.getByRole("radio", { name: "Anthropic", exact: true })).toBeChecked();
  await expect(anthropic.getByText("Administración", { exact: true })).toBeVisible();
  await expect(anthropic.getByText("Predeterminado", { exact: true })).toBeVisible();
  await expect(anthropic.getByText("Lista. La configuró la administración; no se prueba con el proveedor hasta usarla.")).toBeVisible();
  await expect(anthropic.getByText(/La clave no se muestra y no se puede cambiar ni quitar desde la aplicación/)).toBeVisible();
  await expect(anthropic.getByRole("button")).toHaveCount(0);
  await expect(proveedores(page).getByText("Ya puede trabajar: la administración dejó un proveedor listo.")).toBeVisible();
  await expect(proveedores(page).getByText("Lo que agregue aquí se pierde al reiniciar el servidor")).toBeVisible();
  await expect(page.getByText(/^Falta la clave de/)).toHaveCount(0);
  await expect(page.getByRole("banner").getByRole("link", { name: /^Configuración/ })).toHaveAccessibleName("Configuración");
  await expect(panel(page).getByRole("navigation", { name: "Secciones de configuración" }).getByRole("link", { name: /Inteligencia artificial/ }).locator(".punto")).toHaveClass("punto");
  await capturar(page, "25-proveedores-solo-administracion");

  const servidor = (await (await request.get("/api/estado-servidor")).json()) as Record<string, unknown>;
  expect(servidor).toMatchObject({ api_key: true, clave_origen: "administracion", clave_estado: "lista", jev_key: true });
  const textos = [JSON.stringify(servidor), await (await request.get("/api/ia")).text(), await (await request.get("/api/ia/proveedores")).text(), await page.content()];
  for (const texto of textos) {
    expect(texto).not.toContain(claveAdministracion());
    expect(texto).not.toContain(claveJevAdministracion());
  }
});

test("Documentos inicia la redacción sin preguntar por ninguna clave y dice con qué clave se envía el texto", async ({ page }) => {
  await crearCaso(page, "Caso sin pregunta de clave");
  const frase = page.getByText(/Redactar apertura y consideraciones/);
  await expect(frase).toContainText("Se envía el texto de los documentos a Anthropic, con la clave que configuró la administración.");
  await capturar(page, "25a-documentos-sin-clave-que-pedir");
  await page.getByRole("button", { name: "Iniciar redacción" }).click();
  await expect(page).toHaveURL(/\/proceso$/);
  await expect(page.getByRole("textbox", { name: "Clave de la API" })).toHaveCount(0);
});

test("el proveedor de la administración no se puede quitar ni reemplazar desde la aplicación", async ({ request }) => {
  for (const id of ["admin-anthropic", "admin-jev"]) {
    const r = await request.delete(`/api/ia/proveedores/${id}`);
    expect(r.status()).toBe(403);
    expect((await r.json()) as { detail: string }).toEqual({ detail: "El proveedor de la administración no se puede quitar desde la aplicación." });
  }
  const r = await request.post("/api/api-key", { data: { key: "sk-ant-e2e-clave-ficticia-propia-del-usuario" } });
  expect(r.ok()).toBeTruthy();
  const estado = (await (await request.get("/api/ia/proveedores")).json()) as { redaccion: { proveedores: { id: string; estado: string }[] } };
  expect(estado.redaccion.proveedores.find((p) => p.id === "admin-anthropic")?.estado).toBe("lista");
  expect((await request.delete("/api/ia/proveedores/propio-anthropic")).ok()).toBeTruthy();
});

test("agregar un proveedor propio, elegirlo, volver al de la administración y quitar solo el propio", async ({ page, request }) => {
  await abrirIa(page);
  await proveedores(page).getByRole("button", { name: "Agregar proveedor propio" }).click();
  const dialogo = page.getByRole("dialog", { name: "Agregar un proveedor propio" });
  await dialogo.getByLabel("Nombre (opcional)").fill("Mi cuenta de Gemini");
  await dialogo.locator("label", { hasText: "Gemini (Google)" }).click();
  await expect(dialogo.getByText("Con una clave gratuita, Google puede usar lo que se envía")).toBeVisible();
  await dialogo.getByLabel("Clave de la API de Gemini").fill("AIza-e2e-clave-ficticia-propia-del-usuario");
  await dialogo.getByLabel("Modelo (opcional)").selectOption("gemini-4-carbon");
  await capturar(page, "26a-proveedores-agregar");
  await dialogo.getByRole("button", { name: "Guardar y usar" }).click();

  const propia = page.getByRole("radio", { name: "Mi cuenta de Gemini", exact: true });
  await expect(propia).toBeChecked();
  await expect(filaDe(page, "Mi cuenta de Gemini").getByText("Modelo fijado: Gemini 4 Carbon")).toBeVisible();
  await expect(panel(page).getByRole("region", { name: "Modelo de Gemini" })).toBeVisible();
  await expect(panel(page).getByText(/usando su propia clave «Mi cuenta de Gemini»|usando su propia clave \(«Mi cuenta de Gemini»\)/)).toBeVisible();
  await expect(panel(page).getByText("«Mi cuenta de Gemini» fija el modelo Gemini 4 Carbon")).toBeVisible();
  await capturar(page, "26-proveedores-con-propio");
  const servidor = (await (await request.get("/api/estado-servidor")).json()) as Record<string, unknown>;
  expect(servidor).toMatchObject({ proveedor: "gemini", clave_origen: "propio", modelo: "gemini-4-carbon" });
  expect(await page.content()).not.toContain("AIza-e2e-clave-ficticia-propia-del-usuario");

  await panel(page).getByRole("button", { name: "Cerrar configuración" }).click();
  await crearCaso(page, "Caso con proveedor propio");
  await expect(page.getByText(/Redactar apertura y consideraciones/)).toContainText("Se envía el texto de los documentos a Gemini (Google), con su propia clave.");
  await page.goto("/#/configuracion/ia");

  await page.getByRole("radio", { name: "Anthropic", exact: true }).click();
  await expect(page.getByRole("radio", { name: "Anthropic", exact: true })).toBeChecked();
  await expect(panel(page).getByRole("region", { name: "Modelo de Anthropic" })).toBeVisible();
  await expect(proveedores(page).getByText(/usando la clave que configuró la administración/)).toBeVisible();
  expect(((await (await request.get("/api/estado-servidor")).json()) as { clave_origen: string }).clave_origen).toBe("administracion");

  await filaDe(page, "Mi cuenta de Gemini").getByRole("button", { name: "Quitar Mi cuenta de Gemini" }).click();
  await page.getByRole("dialog", { name: "¿Quitar «Mi cuenta de Gemini»?" }).getByRole("button", { name: "Quitar proveedor" }).click();
  await expect(page.getByRole("radio", { name: "Mi cuenta de Gemini" })).toHaveCount(0);
  await expect(page.getByRole("radio", { name: "Anthropic", exact: true })).toBeChecked();
  expect(JSON.stringify(await (await request.get("/api/ia/proveedores")).json())).not.toContain("AIza");
});

test("Jev se elige aparte: su clave propia no cambia quien redacta", async ({ page, request }) => {
  await abrirIa(page);
  await proveedores(page).getByRole("button", { name: "Agregar mi clave de Jev" }).click();
  const dialogo = page.getByRole("dialog", { name: "Agregar mi clave de Jev" });
  await dialogo.getByLabel("Clave de Jev").fill("jev-e2e-clave-ficticia-propia-del-usuario");
  await dialogo.getByLabel("Modelo (opcional)").fill("jev-e2e-modelo");
  await dialogo.getByRole("button", { name: "Guardar y usar" }).click();
  await expect(page.getByRole("radio", { name: "Mi clave de Jev", exact: true })).toBeChecked();
  await expect(page.getByRole("radio", { name: "Anthropic", exact: true })).toBeChecked();
  await page.locator("label", { hasText: "Sombra" }).click();
  await expect(panel(page).getByText(/Se consulta con su propia clave \(«Mi clave de Jev»\)/)).toBeVisible();
  const estado = (await (await request.get("/api/ia/proveedores")).json()) as { jev: { activo: string; proveedores: { id: string; modelo: string | null }[] } };
  expect(estado.jev.proveedores.find((p) => p.id === estado.jev.activo)?.modelo).toBe("jev-e2e-modelo");

  await page.getByRole("radio", { name: "Jev (TypeSafe AI)", exact: true }).click();
  await expect(page.getByRole("radio", { name: "Jev (TypeSafe AI)", exact: true })).toBeChecked();
  await filaDe(page, "Mi clave de Jev").getByRole("button", { name: "Quitar Mi clave de Jev" }).click();
  await page.getByRole("dialog", { name: "¿Quitar «Mi clave de Jev»?" }).getByRole("button", { name: "Quitar proveedor" }).click();
  await expect(page.getByRole("radio", { name: "Mi clave de Jev" })).toHaveCount(0);
  await page.locator("label", { hasText: "Apagado" }).click();
});

test("lo guardado antes que la administración reemplaza no tapa lo que fija la consola y se puede restablecer", async ({ page, request }) => {
  await abrirIa(page);
  const aviso = proveedores(page).getByText("Hay ajustes guardados que difieren de la administración").locator("xpath=ancestor::div[contains(@class,'aviso')][1]");
  await expect(aviso).toBeVisible();
  await expect(aviso).toContainText("Modelo de Anthropic: guardado «claude-opus-5-5»; la administración fija «claude-sonnet-5-5» (TUTELA2_MODELO).");
  await expect(aviso).toContainText("Esfuerzo de razonamiento: guardado «low»; la administración fija «high» (TUTELA2_EFFORT).");
  await expect(aviso.getByText("No rige: se usa el de la administración")).toHaveCount(2);
  await expect(page.getByRole("radio", { name: /^Sonnet 5\.5/ })).toBeChecked();
  await expect(panel(page).getByRole("combobox", { name: "Esfuerzo de razonamiento" })).toHaveValue("high");
  expect(((await (await request.get("/api/estado-servidor")).json()) as { modelo: string }).modelo).toBe("claude-sonnet-5-5");
  await capturar(page, "28-proveedores-ajustes-guardados", aviso);

  await aviso.getByRole("button", { name: "Restablecer a la configuración de la administración" }).click();
  await expect(page.getByText("Hay ajustes guardados que difieren de la administración")).toHaveCount(0);
  expect(JSON.parse(existsSync(preferencias()) ? readFileSync(preferencias(), "utf-8") : "{}")).toEqual({});

  await page.locator("label", { hasText: "Opus 5.5" }).click();
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Hay ajustes guardados que difieren de la administración")).toBeVisible();
  await expect(proveedores(page).getByText("Rige: usted lo fijó")).toBeVisible();
  expect(JSON.parse(readFileSync(preferencias(), "utf-8"))).toEqual({ modelo: "claude-opus-5-5", fijadas: ["modelo"] });
  expect(((await (await request.get("/api/estado-servidor")).json()) as { modelo: string }).modelo).toBe("claude-opus-5-5");
  await aviso.getByRole("button", { name: "Restablecer a la configuración de la administración" }).click();
  await expect(page.getByRole("radio", { name: /^Sonnet 5\.5/ })).toBeChecked();
});
