import type { Page } from "@playwright/test";
import { capturar, crearCaso, expect, test } from "../apoyo";

const panel = (page: Page) => page.getByRole("dialog", { name: "Configuración" });
const MENSAJE = "La administración todavía no configuró la clave de Anthropic. Avise al administrador del sistema, o agregue su propio proveedor.";

test("sin clave de la administración el predeterminado sigue en la lista y dice quién debe corregirlo", async ({ page, request }) => {
  await page.goto("/#/configuracion/ia");
  const proveedores = panel(page).getByRole("region", { name: "Mis proveedores" });
  await expect(proveedores).toBeVisible();
  const anthropic = proveedores.locator("li.prov-op", { has: page.getByRole("radio", { name: "Anthropic", exact: true }) });
  await expect(anthropic.getByText("Predeterminado", { exact: true })).toBeVisible();
  await expect(anthropic.getByText("Sin clave: la administración todavía no la configuró.")).toBeVisible();
  await expect(anthropic.getByRole("button")).toHaveCount(0);
  const aviso = proveedores.getByText("Falta la clave de la administración").first().locator("xpath=ancestor::div[contains(@class,'aviso')][1]");
  await expect(aviso).toContainText(MENSAJE);
  await expect(aviso).toContainText("Mientras tanto la redacción no funcionará con este proveedor.");
  await expect(page.getByRole("banner").getByRole("link", { name: /^Configuración/ })).toHaveAccessibleName("Configuración, falta la clave");
  await capturar(page, "27-proveedores-clave-de-la-administracion-faltante");
  const estado = (await (await request.get("/api/estado-servidor")).json()) as Record<string, unknown>;
  expect(estado).toMatchObject({ api_key: false, clave_estado: "sin_clave", clave_origen: "administracion", clave_mensaje: MENSAJE });
});

test("Documentos lo dice junto al botón, no inicia sin clave y deja agregar una propia para seguir", async ({ page, request }) => {
  await crearCaso(page, "Caso sin clave de la administración");
  await expect(page.getByText(MENSAJE)).toBeVisible();
  await expect(page.getByText(/Se envía el texto de los documentos/)).toHaveCount(0);
  await page.getByRole("button", { name: "Iniciar redacción" }).click();
  const dialogo = page.getByRole("dialog", { name: "No hay una clave lista para redactar" });
  await expect(dialogo).toContainText(MENSAJE);
  await expect(dialogo).toContainText("Mientras tanto puede agregar su propio proveedor y usarlo desde ya.");
  await capturar(page, "27a-documentos-clave-de-la-administracion-faltante");
  await dialogo.getByLabel("Clave de la API").fill("sk-ant-e2e-clave-ficticia-propia-del-usuario");
  await dialogo.getByRole("button", { name: "Guardar y continuar" }).click();
  await expect(page).toHaveURL(/\/proceso$/);
  const estado = (await (await request.get("/api/estado-servidor")).json()) as Record<string, unknown>;
  expect(estado).toMatchObject({ api_key: true, clave_origen: "propio", clave_estado: "lista" });
  expect(JSON.stringify(estado)).not.toContain("sk-ant-e2e");
});
