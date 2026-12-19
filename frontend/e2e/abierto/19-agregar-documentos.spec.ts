import type { APIRequestContext, Page } from "@playwright/test";
import { copyFileSync, existsSync, mkdirSync, readdirSync, rmSync } from "node:fs";
import { join } from "node:path";
import { capturar, casosDir, crearCaso, elegirCarpeta, expect, idDeCaso, iniciarRedaccion, insumos, raiz, test } from "../apoyo";

const principal = () => join(insumos(), "C01Principal");

/** Una carpeta 01PrimeraInstancia con solo los PDF indicados del expediente sintético (el 006 es la impugnación). */
function parcial(nombre: string, pdfs: string[]): string {
  const base = join(raiz(), "carpetas", nombre, "01PrimeraInstancia", "C01Principal");
  rmSync(join(raiz(), "carpetas", nombre), { recursive: true, force: true });
  mkdirSync(base, { recursive: true });
  for (const pdf of pdfs) copyFileSync(join(principal(), pdf), join(base, pdf));
  return join(raiz(), "carpetas", nombre, "01PrimeraInstancia");
}

async function crearIncompleto(page: Page, request: APIRequestContext, nombre: string, pdfs: string[]): Promise<string> {
  await page.goto("/#/segunda");
  await elegirCarpeta(page, parcial(nombre, pdfs));
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await page.getByRole("button", { name: "Crear caso y revisar documentos" }).click();
  await page.waitForURL(/#\/segunda\/[^/]+\/documentos$/);
  await expect(page.getByText("Faltan piezas obligatorias")).toBeVisible();
  return idDeCaso(request, nombre);
}

const PRIMEROS_CINCO = ["001.pdf", "002.pdf", "003.pdf", "004.pdf", "005.pdf"];
const insumosDe = (id: string) => join(casosDir(), id, "insumos");

test("agregar la impugnación que faltaba: se guarda, se avisa que no se lee, se lee a pedido y entonces se puede iniciar", async ({ page, request }) => {
  const nombre = "Caso incompleto para completar";
  const id = await crearIncompleto(page, request, nombre, PRIMEROS_CINCO);
  await expect(page.getByText("Falta: Impugnación")).toBeVisible();
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeDisabled();
  await expect(page.getByText(/agréguelos a este caso con «Agregar documentos»/)).toBeVisible();

  const [selector] = await Promise.all([page.waitForEvent("filechooser"), page.getByRole("button", { name: "Agregar documentos" }).click()]);
  await selector.setFiles(join(principal(), "006.pdf"));
  const dialogo = page.getByRole("dialog", { name: "¿Agregar 1 archivo a este caso?" });
  await expect(dialogo).toBeVisible();
  await expect(dialogo.getByText(/Agregarlos no los lee ni consulta ningún modelo/)).toBeVisible();
  await capturar(page, "27-agregar-confirmar");
  expect(existsSync(join(insumosDe(id), "006.pdf"))).toBe(false);
  await dialogo.getByRole("button", { name: "Agregar al caso" }).click();
  await expect(dialogo).toBeHidden();

  const aviso = page.locator(".aviso-sin-leer");
  await expect(aviso).toBeVisible();
  await expect(aviso.getByText("006.pdf")).toBeVisible();
  await expect(page.locator(".toast").filter({ hasText: "Se agregaron 1 archivo. Aún no se leen" })).toBeVisible();
  await expect(page.getByText("Falta: Impugnación")).toBeVisible();
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeDisabled();
  await capturar(page, "28-agregar-sin-leer", aviso);
  expect(existsSync(join(insumosDe(id), "006.pdf"))).toBe(true);
  expect(existsSync(join(casosDir(), id, "agregados.json"))).toBe(true);
  expect((await (await request.get(`/api/casos/${id}/resumen`)).json()).n_insumos).toBe(6);

  const bloqueado = await request.post(`/api/casos/${id}/run`, { data: { cmd: "iniciar" } });
  expect(bloqueado.status()).toBe(422);
  expect((await bloqueado.json()).detail.codigo).toBe("archivos_sin_leer");

  await aviso.getByRole("button", { name: "Leer los archivos agregados" }).click();
  const lectura = page.getByRole("dialog", { name: "¿Leer los archivos agregados?" });
  await expect(lectura.getByText(/No se llama al modelo que redacta/)).toBeVisible();
  await lectura.getByRole("button", { name: "Leer los archivos agregados" }).click();

  await expect(page.getByText("Están las piezas obligatorias")).toBeVisible({ timeout: 30_000 });
  await expect(aviso).toBeHidden();
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeEnabled();
  await expect(page.getByText("6 documentos").first()).toBeVisible();
  expect(existsSync(join(casosDir(), id, "agregados.json"))).toBe(false);
  await capturar(page, "29-agregar-leido");
});

test("volver a elegir la carpeta completa solo agrega lo que faltaba y dice cuántos ya estaban", async ({ page, request }) => {
  const nombre = "Caso al que se vuelve a subir la carpeta";
  const id = await crearIncompleto(page, request, nombre, PRIMEROS_CINCO);
  const antes = readdirSync(join(insumosDe(id), "C01Principal")).sort();
  expect(antes).toEqual(PRIMEROS_CINCO);

  const [selector] = await Promise.all([page.waitForEvent("filechooser"), page.getByRole("button", { name: "Agregar una carpeta" }).click()]);
  await selector.setFiles(insumos());
  const dialogo = page.getByRole("dialog", { name: "¿Agregar 9 archivos a este caso?" });
  await expect(dialogo).toBeVisible();
  await dialogo.getByRole("button", { name: "Agregar al caso" }).click();
  await expect(dialogo).toBeHidden();
  await expect(page.locator(".toast").filter({ hasText: "Se agregaron 4 archivos; 5 archivos ya estaban." })).toBeVisible();
  expect(readdirSync(join(insumosDe(id), "C01Principal")).sort()).toEqual(["001.pdf", "002.pdf", "003.pdf", "004.pdf", "005.pdf", "006.pdf", "007.pdf", "008.pdf", "009.pdf"]);

  const otro = new FormData();
  otro.append("files", new Blob(["%PDF-otro contenido"]), "C01Principal/001.pdf");
  otro.append("files", new Blob(["%PDF-nuevo"]), "suelto.pdf");
  const respuesta = await request.post(`/api/casos/${id}/insumos`, { multipart: otro });
  expect(respuesta.status()).toBe(400);
  expect((await respuesta.json()).detail).toMatch(/misma ruta y distinto contenido: «C01Principal\/001\.pdf»/);
  expect(existsSync(join(insumosDe(id), "suelto.pdf"))).toBe(false);
});

test("con la redacción iniciada ya no se agregan documentos: ni el botón ni la API", async ({ page, request }) => {
  const nombre = "Caso con la redacción iniciada";
  await crearCaso(page, nombre);
  await expect(page.getByRole("button", { name: "Agregar documentos" })).toBeVisible();
  const id = await idDeCaso(request, nombre);
  await iniciarRedaccion(page);
  await expect(async () => {
    expect((await (await request.get(`/api/casos/${id}/estado`)).json()).estado).toBe("esperando_decision");
  }).toPass({ timeout: 60_000 });

  await page.goto(`/#/segunda/${id}/documentos`);
  await expect(page.getByText("La redacción ya inició; la clasificación de los documentos no se puede cambiar.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Agregar documentos" })).toHaveCount(0);
  const antes = readdirSync(join(insumosDe(id), "C01Principal")).length;
  const r = await request.post(`/api/casos/${id}/insumos`, {
    multipart: { files: { name: "extra.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-extra") } },
  });
  expect(r.status()).toBe(409);
  expect((await r.json()).detail).toMatch(/ya inició/);
  expect(readdirSync(join(insumosDe(id), "C01Principal")).length).toBe(antes);
  expect(existsSync(join(insumosDe(id), "extra.pdf"))).toBe(false);
});
