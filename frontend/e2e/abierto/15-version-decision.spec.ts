import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import type { Page } from "@playwright/test";
import { casosDir, crearCaso, esperarJob, expect, idDeCaso, iniciarRedaccion, parrafosDocx, test } from "../apoyo";

const eje = (p: Page) => p.getByRole("textbox", { name: "Por qué, en pocas líneas" });
const enviar = (p: Page) => p.getByRole("button", { name: "Enviar decisión y redactar" });

test("una decisión en otra pestaña no se aplica a un borrador rehecho", async ({ page, context, request, vigilante }, info) => {
  const nombre = "Caso versión de la decisión";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const url = `/api/casos/${id}`;
  const base = `/#/segunda/${id}`;
  const caso = join(casosDir(), id);
  const previo = () => createHash("sha256").update(readFileSync(join(caso, "salidas/trabajo/previo.docx"))).digest("hex");
  const estado = async () => (await request.get(`${url}/estado`)).json();
  await iniciarRedaccion(page);
  const cfg = await (await request.get(`${url}/config`)).json();
  // El proveedor falso combina los bloques al fijar este límite; cambiar solo la instrucción no cambia su texto.
  expect((await request.put(`${url}/config`, { data: { ...cfg, llm: { ...cfg.llm, proveedor: "fake" }, max_bloques_tematicos: 1 } })).ok()).toBeTruthy();
  await page.getByRole("link", { name: "Ver el borrador" }).click();
  await page.getByRole("link", { name: "Pasar a la decisión" }).click();
  const v1 = previo();
  await expect(page).toHaveURL(new RegExp(`/decision\\?previo=${v1}$`));
  await page.getByText("Confirmar", { exact: true }).click();
  await eje(page).fill("Se confirma por las razones que se comprobaron en el expediente sintético.");
  await page.getByLabel("Disposición del reparo R1").selectOption("REFORMULA");

  const otra = await context.newPage();
  await otra.goto(`${base}/borrador`);
  await otra.getByRole("button", { name: "Pedir correcciones" }).click();
  await otra.getByText("Rehacer las consideraciones", { exact: true }).click();
  await otra.getByRole("textbox", { name: "Qué debe corregir" }).fill("Integre las consideraciones en un solo bloque.");
  const correccion = otra.waitForResponse((r) => r.url().endsWith(`${url}/run`), { timeout: 15_000 });
  await otra.getByRole("button", { name: "Rehacer", exact: true }).click();
  const aceptada = await correccion;
  expect(aceptada.status()).toBe(200);
  await esperarJob(request, (await aceptada.json()).job_id);
  const v2 = previo();
  expect(v2).not.toBe(v1);
  const archivoDecision = join(caso, "decision.json");
  const antes = readFileSync(archivoDecision, "utf-8");
  expect(JSON.parse(antes).previo_sha256).toBe(v1);

  vigilante.permitir(409, /\/run$/);
  const rechazada = page.waitForResponse((r) => r.url().endsWith(`${url}/run`), { timeout: 15_000 });
  await enviar(page).click();
  await page.getByRole("button", { name: "Enviar decisión", exact: true }).click();
  const conflicto = await rechazada;
  expect(conflicto.status()).toBe(409);
  expect((await conflicto.json()).detail.codigo).toBe("borrador_cambiado");
  await expect(page.getByRole("alert")).toContainText("Su decisión no se envió");
  await expect(enviar(page)).toBeDisabled();
  await expect(eje(page)).toHaveValue(/expediente sintético/);
  await expect(page).toHaveURL(new RegExp(`/decision\\?previo=${v1}$`));
  expect(readFileSync(archivoDecision, "utf-8")).toBe(antes);
  expect((await estado()).job_activo).toBeNull();
  expect((await estado()).resumen.decision.accion).toBe("rehacer_consideraciones");
  expect(existsSync(join(caso, "salidas/trabajo/declaracion_ia.docx"))).toBe(false);
  await page.getByRole("alert").scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("decision-obsoleta.png") });

  await page.getByRole("link", { name: "Revisar el borrador actual" }).click();
  await expect(page.getByRole("article", { name: /Borrador del fallo/ })).toBeVisible();
  await page.getByRole("link", { name: "Pasar a la decisión" }).click();
  await expect(page).toHaveURL(new RegExp(`/decision\\?previo=${v2}$`));
  await expect(eje(page)).toHaveValue(/expediente sintético/);
  await expect(page.getByLabel("Disposición del reparo R1")).toHaveValue("DESESTIMA");
  await expect(page.getByText(/Se conservó lo que escribió/)).toBeVisible();
  expect(readFileSync(archivoDecision, "utf-8")).toBe(antes);
  await enviar(page).click();
  await page.getByRole("button", { name: "Enviar decisión", exact: true }).click();
  await expect(page.getByRole("link", { name: "Ver el fallo" })).toBeVisible();
  expect((await estado()).resumen.decision).toMatchObject({ accion: "decidir", previo_sha256: v2, previo_verificado: true });
  expect(parrafosDocx(join(caso, "salidas/trabajo/declaracion_ia.docx"))).toContain(v2);
});
