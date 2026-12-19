import type { Page } from "@playwright/test";
import { capturar, correr, crearCaso, decisionSintetica, espiarEventos, expect, idDeCaso, iniciarRedaccion, leerEventos, test } from "../apoyo";

const CLAVE = process.env.E2E_CLAVE ?? "";
const AVISO = "Su sesión venció";

async function entrar(page: Page, clave = CLAVE): Promise<void> {
  await page.getByPlaceholder("Contraseña").fill(clave);
  await page.getByRole("button", { name: "Entrar" }).click();
}

test.describe.configure({ mode: "serial" });

test("sin sesión: la interfaz redirige al acceso y la API responde 401", async ({ page, request, vigilante }) => {
  vigilante.permitir(401, /\/api\//);
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByPlaceholder("Contraseña")).toBeVisible();
  await capturar(page, "20-acceso");
  const api = await request.get("/api/casos");
  expect(api.status()).toBe(401);
  expect((await request.get("/healthz")).status()).toBe(200);
});

test("contraseña incorrecta no abre la sesión y la correcta sí", async ({ page, vigilante }) => {
  vigilante.permitir(401, /\/login$/);
  await page.goto("/login");
  await page.getByPlaceholder("Contraseña").fill("incorrecta");
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page.getByText("Contraseña incorrecta.")).toBeVisible();
  await page.getByPlaceholder("Contraseña").fill(CLAVE);
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "Elige el proceso a realizar", level: 1 })).toBeVisible();
  const cookies = await page.context().cookies();
  const acceso = cookies.find((c) => c.name === "judicabot_acceso");
  expect(acceso?.httpOnly).toBe(true);
  expect(acceso?.sameSite).toBe("Lax");
});

test("con sesión: la interfaz y el SSE funcionan detrás de la compuerta", async ({ page, context }) => {
  test.setTimeout(120_000);
  await espiarEventos(page);
  await page.goto("/login");
  await page.getByPlaceholder("Contraseña").fill(CLAVE);
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page).toHaveURL(/\/$/);

  await crearCaso(page, "Caso protegido");
  await expect(page.getByText("Están las piezas obligatorias")).toBeVisible();

  const flujo = page.waitForResponse((r) => /\/api\/jobs\/[^/]+\/eventos/.test(r.url()));
  await iniciarRedaccion(page);
  const respuesta = await flujo;
  expect(respuesta.status()).toBe(200);
  expect(respuesta.headers()["content-type"]).toContain("text/event-stream");
  await expect(page.getByRole("link", { name: "Ver el borrador" })).toBeVisible();
  await expect(page.getByText("Ejecución terminada")).toBeVisible();
  const sse = await leerEventos(page);
  expect(sse?.eventos).toBeGreaterThanOrEqual(10);
  expect(sse?.fin).toContain("terminado");
  await capturar(page, "21-proceso-protegido");

  const jobs = (await (await context.request.get("/api/casos")).json()) as { id: string; job_activo: string | null }[];
  expect(jobs.length).toBe(1);
  const sinSesion = await (await import("@playwright/test")).request.newContext({ baseURL: page.url().split("#")[0] ?? "" });
  expect((await sinSesion.get("/api/casos")).status()).toBe(401);
  await sinSesion.dispose();
});

test("si vence la sesión antes de descargar, el Fallo avisa y permite volver a entrar", async ({ page, context, vigilante }) => {
  await page.goto("/login");
  await page.getByPlaceholder("Contraseña").fill(CLAVE);
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page).toHaveURL(/\/$/);
  const id = await idDeCaso(context.request, "Caso protegido");
  await correr(context.request, id, { cmd: "decidir", decision: decisionSintetica() });
  await page.goto(`/#/segunda/${id}/fallo`);
  const enlace = page.getByRole("link", { name: "Descargar fallo" });
  await expect(enlace).toBeVisible();
  await context.clearCookies();
  vigilante.permitir(401, /\/salidas\/.*FalloSegunda.*\.docx$/);
  await enlace.click();
  await expect(page.getByText(AVISO, { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/fallo$/);
  const [otra] = await Promise.all([context.waitForEvent("page"), page.getByRole("link", { name: "Volver a entrar" }).click()]);
  await expect(otra).toHaveURL(/\/login$/);
  await expect(otra.getByPlaceholder("Contraseña")).toBeVisible();
  await entrar(otra);
  await expect(otra).toHaveURL(/\/$/);
  await otra.close();
  await expect(page).toHaveURL(/\/fallo$/);
});

test("un enlace guardado sobrevive a la pantalla de acceso, también tras equivocarse de contraseña", async ({ page, vigilante }) => {
  vigilante.permitir(401, /\/login$/);
  await page.goto("/#/segunda?e=decidir,error&f=semana");
  await expect(page).toHaveURL(/\/login#\/segunda\?e=decidir,error&f=semana$/);
  await entrar(page, "incorrecta");
  await expect(page.getByText("Contraseña incorrecta.")).toBeVisible();
  await entrar(page);
  await expect(page).toHaveURL(/\/#\/segunda\?e=decidir(,|%2C)error&f=semana$/);
  await expect(page.getByRole("heading", { name: "Fallos de tutela de segunda instancia", level: 1 })).toBeVisible();
});

test("una página de acceso sin enlace guardado entra en Inicio", async ({ page }) => {
  await page.goto("/login");
  await entrar(page);
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "Elige el proceso a realizar", level: 1 })).toBeVisible();
});

test("con la sesión vencida la interfaz lo dice, conserva la pantalla y se recupera al entrar en otra pestaña", async ({ page, context, vigilante }) => {
  vigilante.permitir(401, /\/api\//);
  await page.goto("/#/configuracion/formato");
  await entrar(page);
  const panel = page.getByRole("dialog", { name: "Configuración" });
  const juez = panel.getByRole("textbox", { name: "Nombre del juez", exact: true });
  await expect(juez).not.toHaveValue("");
  const original = await juez.inputValue();
  const cambio = "JUEZ DE PRUEBA SESIÓN";
  await juez.fill(cambio);
  const guardar = panel.getByRole("button", { name: "Guardar formato" });

  await context.clearCookies();
  await guardar.click();
  const aviso = panel.getByText(AVISO, { exact: true });
  await expect(aviso).toBeVisible();
  await expect(page.getByText("No autenticado")).toHaveCount(0);
  const volver = panel.getByRole("link", { name: "Entrar de nuevo" });
  await expect(volver).toHaveAttribute("target", "_blank");
  await expect(volver).toBeInViewport({ ratio: 1 });
  await capturar(page, "22-sesion-vencida");

  const [otra] = await Promise.all([context.waitForEvent("page"), volver.click()]);
  await expect(otra).toHaveURL(/\/login$/);
  await entrar(otra);
  await expect(otra).toHaveURL(/\/$/);
  await otra.close();

  await page.bringToFront();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(aviso).toBeHidden();
  await expect(page.getByText("Sesión restablecida. Repita la acción que no se completó.")).toBeVisible();
  await expect(page).toHaveURL(/#\/configuracion\/formato$/);
  await expect(juez).toHaveValue(cambio);
  await guardar.click();
  await expect(panel.getByRole("region", { name: "Cambios sin guardar" })).toBeHidden();
  await juez.fill(original);
  await guardar.click();
  await expect(panel.getByRole("region", { name: "Cambios sin guardar" })).toBeHidden();
});

test("con la sesión vencida una sección que aún no se descargó no se confunde con un fallo de la red", async ({ page, context, vigilante }) => {
  vigilante.permitir(401, /\/api\//);
  await page.goto("/login");
  await entrar(page);
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "Elige el proceso a realizar", level: 1 })).toBeVisible();

  await context.clearCookies();
  const modulo = page.waitForResponse((r) => r.url().includes("/assets/") && r.url().endsWith(".js") && r.status() === 303);
  const sesion = page.waitForResponse((r) => r.url().endsWith("/api/estado-servidor") && r.status() === 401);
  await page.getByRole("link", { name: /Configuración/ }).click();
  const respuesta = await modulo;
  expect(respuesta.headers().location).toBe("/login");
  expect((await sesion).headers()["content-type"]).toContain("application/json");
  await expect(page.getByText(AVISO, { exact: true })).toBeVisible();
  await expect(page.getByText("No se pudo cargar la sección.")).toBeVisible();
  await capturar(page, "23-sesion-vencida-seccion");
  const avisoDeChromium = /^Failed to load module script: Expected a JavaScript-or-Wasm module script but the server responded with a MIME type of "text\/html"\./;
  for (let i = vigilante.consola.length - 1; i >= 0; i--) {
    if (avisoDeChromium.test(vigilante.consola[i]!)) vigilante.consola.splice(i, 1);
  }
});

test("el diálogo activo permite volver a entrar sin perder lo escrito", async ({ page, context, vigilante }) => {
  vigilante.permitir(401, /\/api\//);
  await page.goto("/#/configuracion/ia");
  await entrar(page);
  await page.getByRole("region", { name: "Mis proveedores" }).getByRole("button", { name: "Agregar proveedor propio" }).click();
  const dialogo = page.getByRole("dialog", { name: "Agregar un proveedor propio" });
  const campo = dialogo.getByLabel("Clave de la API de Anthropic");
  const dato = "valor-sintetico-no-se-envia-a-un-proveedor";
  await campo.fill(dato);
  await context.clearCookies();
  await dialogo.getByRole("button", { name: "Guardar y usar" }).click();
  const volver = dialogo.getByRole("link", { name: "Entrar de nuevo" });
  await expect(volver).toBeVisible();
  const [otra] = await Promise.all([context.waitForEvent("page"), volver.click()]);
  await entrar(otra);
  await expect(otra).toHaveURL(/\/$/);
  await otra.close();
  await page.bringToFront();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(volver).toBeHidden();
  await expect(dialogo).toBeVisible();
  await expect(campo).toHaveValue(dato);
});
