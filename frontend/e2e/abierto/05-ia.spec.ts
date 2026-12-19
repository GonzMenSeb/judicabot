import type { Page } from "@playwright/test";
import { capturar, expect, quitarProveedoresPropios, test } from "../apoyo";

const regionModelo = (page: Page, nombre: string) => page.getByRole("dialog", { name: "Configuración" }).getByRole("region", { name: nombre });
const tarjeta = (page: Page, region: string, texto: string) => regionModelo(page, region).locator("label", { hasText: texto });

async function agregarProveedor(page: Page, etiqueta: string, valor: string, gemini = false): Promise<void> {
  await page.getByRole("region", { name: "Mis proveedores" }).getByRole("button", { name: "Agregar proveedor propio" }).click();
  const dialogo = page.getByRole("dialog", { name: "Agregar un proveedor propio" });
  if (gemini) await dialogo.locator("label", { hasText: "Gemini (Google)" }).click();
  await dialogo.getByLabel(etiqueta).fill(valor);
  await dialogo.getByRole("button", { name: "Guardar y usar" }).click();
  await expect(dialogo).toBeHidden();
}

const enlaceDeIa = (page: Page) =>
  page.getByRole("dialog", { name: "Configuración" }).getByRole("navigation", { name: "Secciones de configuración" }).getByRole("link", { name: /Inteligencia artificial/ });

test("ia: cambiar modelo, modo de Jev y avanzadas persiste tras recargar", async ({ page, request }) => {
  await quitarProveedoresPropios(request);
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await page.goto("/#/ia");
  await expect(page).toHaveURL(/#\/configuracion\/ia$/);
  const panel = page.getByRole("dialog", { name: "Configuración" });
  await expect(panel.getByRole("heading", { name: "Inteligencia artificial", level: 1 })).toBeVisible();
  const enlaceIa = enlaceDeIa(page);
  await expect(enlaceIa).toHaveAttribute("aria-current", "page");
  await expect(enlaceIa).toContainText("Sonnet 5.5");
  await expect(page.getByRole("radio", { name: "Anthropic (propio)", exact: true })).toBeChecked();
  const engranaje = page.getByRole("banner").getByRole("link", { name: /^Configuración/ });
  await expect(page.getByText("Falta la clave de la administración")).toHaveCount(2);
  await expect(enlaceIa.locator(".punto")).toHaveClass("punto");
  await expect(engranaje).toHaveAccessibleName("Configuración");
  await expect(page.getByRole("radio", { name: /^Sonnet 5.5/ })).toBeChecked();
  await capturar(page, "17-ia");

  await tarjeta(page, "Modelo de Anthropic", "Opus 5.5").click();
  await tarjeta(page, "Jev, segunda opinión: modo", "Sombra").click();
  await page.getByRole("combobox", { name: "Esfuerzo de razonamiento" }).selectOption("medium");
  await page.getByText("Opciones avanzadas").click();
  const tokens = page.getByRole("textbox", { name: "Máximo de tokens de salida" });
  await tokens.fill("0");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(tokens).toHaveAttribute("aria-invalid", "true");
  await tokens.fill("32000");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(tokens).not.toHaveAttribute("aria-invalid", "true");

  await expect
    .poll(async () => ((await (await request.get("/api/ia")).json()) as { modelo: string; jev: { modo: string }; effort: string; max_tokens: number }))
    .toMatchObject({ proveedor: "anthropic", modelo: "claude-opus-5-5", jev: { modo: "sombra" }, effort: "medium", max_tokens: 32000 });

  await page.reload();
  await expect(page.getByRole("radio", { name: /^Opus 5.5/ })).toBeChecked();
  await expect(page.getByRole("radio", { name: /^Sombra/ })).toBeChecked();
  await expect(page.getByRole("combobox", { name: "Esfuerzo de razonamiento" })).toHaveValue("medium");
  await page.getByText("Opciones avanzadas").click();
  await expect(page.getByRole("textbox", { name: "Máximo de tokens de salida" })).toHaveValue("32000");
  await expect(enlaceIa).toContainText("Opus 5.5");
  await capturar(page, "18-ia-guardada");

  await tarjeta(page, "Modelo de Anthropic", "Sonnet 5.5").click();
  await tarjeta(page, "Jev, segunda opinión: modo", "Apagado").click();
  await page.getByRole("combobox", { name: "Esfuerzo de razonamiento" }).selectOption("high");
  await page.getByRole("textbox", { name: "Máximo de tokens de salida" }).fill("64000");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect
    .poll(async () => ((await (await request.get("/api/ia")).json()) as { modelo: string; jev: { modo: string } }))
    .toMatchObject({ modelo: "claude-sonnet-5-5", jev: { modo: "apagado" } });
});

test("ia: con un proveedor propio de Gemini aparecen sus modelos y sus niveles, y se puede activar y desactivar", async ({ page, request }) => {
  await page.goto("/#/");
  const engranaje = page.getByRole("banner").getByRole("link", { name: /^Configuración/ });
  await engranaje.click();
  await expect(page).toHaveURL(/#\/configuracion\/formato$/);
  const enlaceIa = enlaceDeIa(page);
  await enlaceIa.click();
  await expect(page).toHaveURL(/#\/configuracion\/ia$/);
  await expect(page.getByRole("dialog", { name: "Configuración" }).getByRole("heading", { name: "Inteligencia artificial", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Modelo de Gemini" })).toHaveCount(0);

  await agregarProveedor(page, "Clave de la API de Gemini", "AIza-e2e-sin-uso", true);
  const gemini = page.getByRole("region", { name: "Modelo de Gemini" });
  await expect(page.getByRole("radio", { name: "Gemini (propio)", exact: true })).toBeChecked();
  await expect(page.getByText("Con una clave gratuita, Google puede usar lo que se envía")).toBeVisible();
  await capturar(page, "19-ia-gemini-propio");
  await expect(enlaceIa).toContainText("Gemini 4 Argon");
  await expect(enlaceIa.locator(".punto")).toHaveClass("punto");
  await expect(engranaje).toHaveAccessibleName("Configuración");
  await expect(page.getByRole("radio", { name: /^Gemini 4 Argon/ })).toBeChecked();
  const nivel = gemini.getByRole("combobox", { name: "Nivel de razonamiento" });
  await expect(nivel.locator("option")).toHaveText(["Bajo (low)", "Medio (medium)", "Alto (high)"]);
  await gemini.locator("label", { hasText: "Gemini 4 Hydrogen" }).click();
  await expect(nivel.locator("option")).toHaveText(["Bajo (low)", "Medio (medium)", "Alto (high)", "Muy alto (xhigh)"]);
  await nivel.selectOption("xhigh");
  await page.getByRole("button", { name: "Guardar cambios" }).click();

  await expect
    .poll(async () => (await (await request.get("/api/ia")).json()) as Record<string, unknown>)
    .toMatchObject({ proveedor: "gemini", gemini: { modelo: "gemini-4-hydrogen", razonamiento: "xhigh" }, modelo: "claude-sonnet-5-5" });
  const servidor = (await (await request.get("/api/estado-servidor")).json()) as Record<string, unknown>;
  expect(servidor).toMatchObject({ proveedor: "gemini", gemini_key: true, modelo: "gemini-4-hydrogen", clave_origen: "propio" });
  expect(JSON.stringify(servidor)).not.toContain("AIza");

  await page.reload();
  await expect(page.getByRole("radio", { name: "Gemini (propio)", exact: true })).toBeChecked();
  await expect(page.getByRole("radio", { name: /^Gemini 4 Hydrogen/ })).toBeChecked();
  await expect(nivel).toHaveValue("xhigh");
  await expect(enlaceIa).toContainText("Gemini 4 Hydrogen");
  await expect(enlaceIa.locator(".punto")).toHaveClass("punto");
  await capturar(page, "19b-ia-gemini");

  await page.getByRole("radio", { name: "Anthropic (propio)", exact: true }).click();
  await expect.poll(async () => ((await (await request.get("/api/estado-servidor")).json()) as { proveedor: string }).proveedor).toBe("anthropic");
  await page.getByRole("button", { name: "Quitar Gemini (propio)" }).click();
  await page.getByRole("dialog", { name: "¿Quitar «Gemini (propio)»?" }).getByRole("button", { name: "Quitar proveedor" }).click();
  await expect(page.getByRole("radio", { name: "Gemini (propio)" })).toHaveCount(0);
});
