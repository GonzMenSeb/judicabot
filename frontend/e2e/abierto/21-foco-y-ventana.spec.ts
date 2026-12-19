import type { Page } from "@playwright/test";
import { correr, crearCaso, decisionSintetica, expect, idDeCaso, tabularHasta, test } from "../apoyo";

const VENTANA = { width: 1280, height: 720 };

/** Los elementos con foco, de una recorrida con Tab, que quedan debajo de una barra fija inferior (o a menos de 24 px de ella). */
async function paradasTapadas(page: Page, selectorBarra: string, paradas: number): Promise<string[]> {
  await page.locator("main").focus();
  const tapadas: string[] = [];
  for (let n = 1; n <= paradas; n++) {
    await page.keyboard.press("Tab");
    const tapada = await page.evaluate((selector) => {
      const activo = document.activeElement as HTMLElement | null;
      const barra = document.querySelector(selector);
      if (!activo || !barra || barra.contains(activo)) return null;
      const caja = (activo.closest("label") ?? activo).getBoundingClientRect();
      if (caja.width < 2 || caja.height < 2) return null;
      const tope = barra.getBoundingClientRect().top;
      if (caja.top <= tope - 24 || caja.top >= window.innerHeight) return null;
      const nombre = (activo.getAttribute("aria-label") ?? activo.textContent ?? activo.id).trim().replace(/\s+/g, " ").slice(0, 40);
      return `${activo.tagName.toLowerCase()} «${nombre}» en y=${Math.round(caja.top)} con la barra en y=${Math.round(tope)}`;
    }, selectorBarra);
    if (tapada) tapadas.push(`Tab ${n}: ${tapada}`);
  }
  return tapadas;
}

test("Documentos: con Tab el elemento con foco nunca queda debajo de la barra fija de abajo", async ({ page }) => {
  await page.setViewportSize(VENTANA);
  await crearCaso(page, "Caso sintético: foco en Documentos");
  await expect(page.locator(".docs-accion")).toBeVisible();
  expect(await paradasTapadas(page, ".docs-accion", 90)).toEqual([]);
});

test("Decisión: con Tab el elemento con foco nunca queda debajo de la barra fija de abajo", async ({ page, request }) => {
  const nombre = "Caso sintético: foco en Decisión";
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  await page.setViewportSize(VENTANA);
  await page.goto(`/#/segunda/${id}/decision`);
  await expect(page.getByRole("heading", { name: "Qué decide" })).toBeVisible();
  expect(await paradasTapadas(page, ".dec-barra", 90)).toEqual([]);
});

test("Fallo: la columna lateral cabe en la ventana y con Tab la última descarga queda a la vista", async ({ page, request }) => {
  test.setTimeout(120_000);
  const nombre = "Caso sintético: columna lateral del fallo";
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  await correr(request, id, { cmd: "decidir", decision: decisionSintetica() });
  await page.setViewportSize(VENTANA);
  await page.goto(`/#/segunda/${id}/fallo`);
  const lateral = page.locator(".res-lat");
  const ultima = lateral.getByRole("link", { name: /Descargar Informe de verificación/ });
  await expect(ultima).toBeAttached();

  const columna = await lateral.boundingBox();
  expect(columna?.height).toBeLessThanOrEqual(VENTANA.height);
  await tabularHasta(page, ultima);
  const caja = await ultima.boundingBox();
  expect(caja?.y).toBeGreaterThanOrEqual(0);
  expect((caja?.y ?? 0) + (caja?.height ?? 0)).toBeLessThanOrEqual(VENTANA.height);
  await expect(ultima).toBeInViewport({ ratio: 1 });
});

test("un nombre de caso largo y sin espacios no desplaza la pantalla en horizontal en una ventana angosta", async ({ page, request, vigilante }) => {
  vigilante.permitir(404, /\/vista\/(fallo|borrador)$/);
  const nombre = "2026-00412_QUINTERO_BEDOYA_vs_EPS_HORIZ";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  for (const ancho of [390, 320]) {
    await page.setViewportSize({ width: ancho, height: 844 });
    for (const paso of ["documentos", "proceso", "decision", "fallo"]) {
      await page.goto(`/#/segunda/${id}/${paso}`);
      await expect(page.getByRole("navigation", { name: "Migas de pan" })).toContainText(nombre);
      const desborde = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(desborde, `${paso} a ${ancho} px`).toBeLessThanOrEqual(0);
    }
  }
});
