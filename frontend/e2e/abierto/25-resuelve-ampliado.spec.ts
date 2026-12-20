import { join } from "node:path";
import type { APIRequestContext, Locator, Page } from "@playwright/test";
import { capturar, casosDir, correr, crearCaso, expect, idDeCaso, parrafosDocx, test } from "../apoyo";

const ACCIONADAS = ["Fuente Beta S.A.", "Operador Alfa S.A.", "Operador Gamma S.A."];
const VINCULADAS = ["Entidad Delta"];
const EN_CUANTO = "declaró la configuración de la cosa juzgada respecto del derecho fundamental de petición";

const eje = (p: Page) => p.getByRole("textbox", { name: "Por qué, en pocas líneas" });
const enviar = (p: Page) => p.getByRole("button", { name: "Enviar decisión y redactar" });
const resuelve = (p: Page) => p.getByLabel("Numerales del RESUELVE").locator("li");

async function conProveedorFalso(request: APIRequestContext, id: string): Promise<void> {
  const cfg = await (await request.get(`/api/casos/${id}/config`)).json();
  expect((await request.put(`/api/casos/${id}/config`, { data: { ...cfg, llm: { ...cfg.llm, proveedor: "fake" } } })).ok()).toBeTruthy();
}

async function fotos(page: Page, nombre: string, zonas: Locator[]): Promise<void> {
  const quieto = await page.addStyleTag({ content: "header, .dec-barra, .toasts { display: none !important; } .dec-hoja { position: static !important; max-height: none !important; }" });
  for (const [ancho, alto] of [
    [1440, 900],
    [390, 844],
  ] as const) {
    await page.setViewportSize({ width: ancho, height: alto });
    for (const [i, zona] of zonas.entries()) {
      await zona.scrollIntoViewIfNeeded();
      await zona.screenshot({ path: join(import.meta.dirname, "..", "capturas", `${nombre}-${i + 1}-${ancho}.png`) });
    }
  }
  await quieto.evaluate((el) => (el as HTMLElement).remove());
  await page.setViewportSize({ width: 1440, height: 900 });
}

/** Las partes del caso sintético del e2e no tienen por qué ser las que el formulario ofrece: se inventan para este flujo. */
async function conPartes(page: Page): Promise<void> {
  await page.route(/\/api\/casos\/[^/]+\/estado$/, async (route) => {
    const respuesta = await route.fetch();
    const cuerpo = await respuesta.json();
    if (cuerpo.payload) cuerpo.payload = { ...cuerpo.payload, accionadas: ACCIONADAS, vinculadas: VINCULADAS };
    await route.fulfill({ response: respuesta, json: cuerpo });
  });
}

test("el RESUELVE con revocación parcial, pronunciamientos por entidad y confirmación llega al fallo", async ({ page, request }) => {
  test.setTimeout(150_000);
  const nombre = "Caso RESUELVE parcial y por entidad";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await conProveedorFalso(request, id);
  await correr(request, id, { cmd: "iniciar" });
  await conPartes(page);
  await page.goto(`/#/segunda/${id}/decision`);
  await expect(page.getByRole("heading", { name: "Qué decide" })).toBeVisible();
  await expect(page.getByRole("group", { name: "Alcance" })).toHaveCount(0);

  await page.getByText("Revocar", { exact: true }).click();
  await expect(page.getByRole("radiogroup", { name: "Alcance" })).toBeVisible();
  await expect(page.getByLabel("Exclusivamente en cuanto…")).toHaveCount(0);
  await page.getByText("Solo un numeral o aspecto", { exact: true }).click();
  await page.getByRole("textbox", { name: "Numeral o numerales de la sentencia" }).fill("primero");
  await page.getByText("Negar el amparo", { exact: true }).first().click();
  await eje(page).fill("El Despacho considera que no se configuró la cosa juzgada y que el amparo no procede frente a las entidades indicadas.");
  await enviar(page).click();
  await expect(page.locator("#dec-alcance-cuanto-error")).toContainText("Con un alcance parcial, complete «en cuanto…»");
  await expect(page.getByRole("textbox", { name: "Exclusivamente en cuanto…" })).toBeFocused();
  await expect(page.getByRole("dialog", { name: "¿Enviar la decisión?" })).toHaveCount(0);
  await fotos(page, "25-error", [page.getByRole("radiogroup", { name: "Alcance" }).locator("xpath=..")]);
  await page.getByRole("textbox", { name: "Exclusivamente en cuanto…" }).fill(EN_CUANTO);
  await expect(page.locator("#dec-alcance-cuanto-error")).toHaveCount(0);
  await expect(page.locator("#dec-resultado-error, #dec-sustitutiva-error")).toHaveCount(0);

  const principal = page.locator("#dec-frente-0").locator("xpath=ancestor::fieldset");
  await principal.getByRole("checkbox", { name: "Fuente Beta S.A." }).check();
  await principal.getByRole("checkbox", { name: "Operador Alfa S.A." }).check();
  await principal.getByRole("textbox", { name: "Cómo se nombra «Fuente Beta S.A.» en el RESUELVE" }).fill("la Fuente Beta S.A.");

  await page.getByRole("button", { name: "Agregar otro pronunciamiento" }).click();
  const otro1 = page.getByRole("group", { name: "Otro pronunciamiento 1" });
  await otro1.getByRole("checkbox", { name: "Operador Gamma S.A." }).check();
  await page.getByRole("button", { name: "Agregar otro pronunciamiento" }).click();
  const otro2 = page.getByRole("group", { name: "Otro pronunciamiento 2" });
  await otro2.getByLabel("Qué decide").selectOption("IMPROCEDENTE");
  await otro2.getByRole("textbox", { name: /Otra entidad/ }).fill("la EPS Épsilon");
  await otro2.getByRole("button", { name: "Agregar entidad" }).click();
  await expect(otro2.getByRole("checkbox", { name: "la EPS Épsilon" })).toBeChecked();
  await expect(otro2.getByText("No figura entre las partes del caso")).toBeVisible();

  await page.getByRole("button", { name: "+ Desvinculación de Entidad Delta" }).click();
  await page.getByRole("textbox", { name: "Puntos concretos que se confirman" }).press("End");
  await page.getByRole("textbox", { name: "Puntos concretos que se confirman" }).pressSequentially("\nla abstención de imponer sanciones derivadas de temeridad procesal");

  const lista = resuelve(page);
  await expect(lista).toHaveCount(7);
  await expect(lista.nth(0)).toContainText(`REVOCAR PARCIALMENTE el numeral primero de la sentencia proferida el`);
  await expect(lista.nth(0)).toContainText(`exclusivamente en cuanto ${EN_CUANTO}, de conformidad`);
  await expect(lista.nth(1)).toContainText("NEGAR el amparo solicitado por");
  await expect(lista.nth(1)).toContainText("frente a la Fuente Beta S.A. y el Operador Alfa S.A., por las razones expuestas en este proveído.");
  await expect(lista.nth(2)).toContainText("frente al Operador Gamma S.A., por las razones");
  await expect(lista.nth(3)).toContainText("DECLARAR IMPROCEDENTE la acción de tutela promovida por");
  await expect(lista.nth(3)).toContainText("frente a la EPS Épsilon, por las razones");
  await expect(lista.nth(4)).toContainText(
    "CONFIRMAR la providencia impugnada, singularmente en lo relativo a la desvinculación de Entidad Delta y a la abstención de imponer sanciones derivadas de temeridad procesal",
  );
  await expect(page.locator("#dec-estado")).toHaveText("Listo para enviar.");
  await expect(page.getByText(/frente a quién/)).toHaveCount(0);
  await capturar(page, "25-resuelve-parcial-y-por-entidad", page.getByRole("heading", { name: "Qué decide" }));
  await fotos(page, "25-estados", [
    page.locator("section[aria-labelledby='dec-decide-t']"),
    page.locator("section[aria-labelledby='dec-confirma-t']"),
    page.getByRole("complementary", { name: "Vista previa del RESUELVE" }),
  ]);

  await enviar(page).click();
  const dialogo = page.getByRole("dialog", { name: "¿Enviar la decisión?" });
  await expect(dialogo).toContainText("Resultado: REVOCAR (parcial)");
  await expect(dialogo.getByText("REVOCA PARCIALMENTE", { exact: true })).toBeVisible();
  await fotos(page, "25-envio", [dialogo]);
  await dialogo.getByRole("button", { name: "Enviar decisión", exact: true }).click();
  await expect(page.getByRole("link", { name: "Ver el fallo" })).toBeVisible({ timeout: 90_000 });

  const salidas = (await (await request.get(`/api/casos/${id}/salidas`)).json()) as { archivos: string[] };
  const fallo = join(casosDir(), id, "salidas", salidas.archivos.find((r) => /FalloSegunda.*\.docx$/.test(r)) as string);
  const parrafos = parrafosDocx(fallo);
  expect(parrafos).toContain("REVOCA PARCIALMENTE");
  expect(parrafos).not.toContain("REVOCA Y NIEGA");
  const numerales = parrafos.filter((p) => /^(PRIMERO|SEGUNDO|TERCERO|CUARTO|QUINTO|SEXTO|SÉPTIMO): /.test(p));
  expect(numerales).toHaveLength(7);
  expect(numerales[0]).toMatch(/^PRIMERO: REVOCAR PARCIALMENTE el numeral primero de la sentencia proferida el /);
  expect(numerales[1]).toContain("frente a la Fuente Beta S.A. y el Operador Alfa S.A., por las razones expuestas en este proveído.");
  expect(numerales[2]).toContain("TERCERO: NEGAR el amparo solicitado por");
  expect(numerales[3]).toMatch(/^CUARTO: DECLARAR IMPROCEDENTE .* frente a la EPS Épsilon, por las razones/);
  expect(numerales[4]).toMatch(/^QUINTO: CONFIRMAR la providencia impugnada, singularmente en lo relativo a la desvinculación de Entidad Delta y a la abstención/);
});

test("una decisión sin los campos nuevos viaja y se escribe como antes", async ({ page, request }) => {
  test.setTimeout(150_000);
  const nombre = "Caso RESUELVE sin extensiones";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await conProveedorFalso(request, id);
  await correr(request, id, { cmd: "iniciar" });
  await conPartes(page);
  await page.goto(`/#/segunda/${id}/decision`);
  await page.getByText("Revocar", { exact: true }).click();
  await page.getByText("Negar el amparo", { exact: true }).first().click();
  await eje(page).fill("El Despacho niega el amparo por las razones que se comprobaron en el expediente sintético.");
  await expect(resuelve(page).first()).toContainText("REVOCAR la sentencia proferida el");
  await expect(resuelve(page).nth(1)).not.toContainText("frente a");
  await expect(page.getByRole("radiogroup", { name: "Alcance" })).toBeVisible();
  const enviada = page.waitForRequest((r) => r.url().endsWith(`/api/casos/${id}/run`) && r.method() === "POST");
  await enviar(page).click();
  await page.getByRole("button", { name: "Enviar decisión", exact: true }).click();
  const cuerpo = (await enviada).postDataJSON() as { decision: Record<string, unknown> };
  expect(Object.keys(cuerpo.decision)).not.toEqual(expect.arrayContaining(["alcance"]));
  for (const nuevo of ["alcance", "frente_a", "pronunciamientos", "confirmacion"]) expect(cuerpo.decision).not.toHaveProperty(nuevo);
  await expect(page.getByRole("link", { name: "Ver el fallo" })).toBeVisible({ timeout: 90_000 });
  const salidas = (await (await request.get(`/api/casos/${id}/salidas`)).json()) as { archivos: string[] };
  const parrafos = parrafosDocx(join(casosDir(), id, "salidas", salidas.archivos.find((r) => /FalloSegunda.*\.docx$/.test(r)) as string));
  expect(parrafos).toContain("REVOCA Y NIEGA");
  expect(parrafos.some((p) => /^PRIMERO: REVOCAR la sentencia proferida el /.test(p))).toBe(true);
});
