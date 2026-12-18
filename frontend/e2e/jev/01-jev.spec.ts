import type { APIRequestContext, Page } from "@playwright/test";
import { capturar, elegirCarpeta, expect, insumos, test } from "../apoyo";

const jev = `http://127.0.0.1:${process.env.E2E_PUERTO_JEV}`;

async function modoDeJev(request: APIRequestContext, modo: string): Promise<void> {
  expect((await request.post(`${jev}/__modo`, { data: { modo } })).ok()).toBeTruthy();
}

async function peticionesDeJev(request: APIRequestContext): Promise<number> {
  return ((await (await request.get(jev)).json()) as { peticiones: number }).peticiones;
}

async function empezarCaso(page: Page, nombre: string): Promise<void> {
  await page.goto("/#/segunda");
  await elegirCarpeta(page, insumos());
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await page.getByRole("button", { name: "Crear caso y revisar documentos" }).click();
}

const alertas = (page: Page) => page.getByRole("region", { name: "Alertas de la lectura" }).or(page.locator(".aviso", { hasText: "Alertas de la lectura" }));

test.beforeEach(async ({ request }) => {
  expect((await request.put("/api/ia", { data: { jev: { modo: "sombra" } } })).ok()).toBeTruthy();
  const ia = (await (await request.get("/api/ia")).json()) as { jev_key: boolean; jev_key_invalida: boolean };
  expect(ia).toMatchObject({ jev_key: true, jev_key_invalida: false });
});

test.afterEach(async ({ request }) => {
  await modoDeJev(request, "ok");
});

test("jev: un servicio caído deja una alerta clara y Volver a leer repite la consulta", async ({ page, request }) => {
  await modoDeJev(request, "502");
  await empezarCaso(page, "Caso sintético: Jev caído");
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible();

  const aviso = alertas(page).first();
  await expect(aviso).toContainText("Jev no pudo dar su segunda opinión sobre 9 de 9 documentos.");
  await expect(aviso).toContainText("Jev no está disponible ahora (error 502).");
  await expect(aviso).toContainText("Volver a leer el expediente");
  const pantalla = (await page.locator("main").innerText()).toLowerCase();
  for (const crudo of ["<html", "bad gateway", "nginx", "httperror", "traceback"]) expect(pantalla).not.toContain(crudo);
  await capturar(page, "jev-01-servicio-caido");

  await modoDeJev(request, "ok");
  await page.getByRole("button", { name: "Volver a leer el expediente" }).click();
  const confirmacion = page.getByRole("dialog", { name: "¿Volver a leer el expediente?" });
  await expect(confirmacion.getByText(/se le consulta otra vez/)).toBeVisible();
  await confirmacion.getByRole("button", { name: "Cancelar" }).click();
  await expect(confirmacion).toBeHidden();
  expect(await peticionesDeJev(request)).toBe(0);

  await page.getByRole("button", { name: "Volver a leer el expediente" }).click();
  await confirmacion.getByRole("button", { name: "Volver a leer", exact: true }).click();
  await expect(aviso).toBeHidden({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible();
  expect(await peticionesDeJev(request)).toBeGreaterThan(0);
  await capturar(page, "jev-02-releido");
});

test("jev: un servicio que no responde se deja con Seguir sin Jev y la lectura termina", async ({ page, request }) => {
  await modoDeJev(request, "cuelga");
  await empezarCaso(page, "Caso sintético: Jev colgado");

  const seguir = page.getByRole("button", { name: "Seguir sin Jev" });
  await expect(seguir).toBeVisible();
  await expect(page.getByText("Esperando la segunda opinión de Jev")).toBeVisible();
  await expect(page.getByText(/Se espera su respuesta hasta 60 s por consulta/)).toBeVisible();
  await capturar(page, "jev-03-esperando");

  const inicio = Date.now();
  await seguir.click();
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible({ timeout: 30_000 });
  expect(Date.now() - inicio).toBeLessThan(30_000);
  await expect(alertas(page).first()).toContainText("Se siguió sin Jev por decisión del usuario.");
  await capturar(page, "jev-04-sin-jev");
});

test("jev: una opinión por debajo del umbral se muestra atenuada, sin Aceptar", async ({ page, request }) => {
  await modoDeJev(request, "bajo");
  await empezarCaso(page, "Caso sintético: Jev bajo el umbral");
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible();

  const ignoradas = page.getByText("Por debajo del umbral: Jev no actúa y esta opinión se ignora.");
  await expect(ignoradas.first()).toBeVisible();
  await expect(page.getByRole("button", { name: /^Aceptar/ })).toHaveCount(0);
  await expect(page.locator(".docs-jev.discrepa")).toHaveCount(0);
  await expect(alertas(page)).toHaveCount(0);
  await capturar(page, "jev-05-bajo-umbral");
});
