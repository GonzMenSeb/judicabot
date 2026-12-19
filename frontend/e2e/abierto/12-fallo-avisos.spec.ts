import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { capturar, casosDir, correr, crearCaso, decisionSintetica, descargar, expect, idDeCaso, parrafosDocx, test } from "../apoyo";

test("fallo: marca pendientes y conserva las descargas cuando se daña la vista", async ({ page, request, vigilante }) => {
  test.setTimeout(120_000);
  const nombre = "Caso fallo con un pendiente";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const base = `/api/casos/${id}`;
  const config = await (await request.get(`${base}/config`)).json();
  expect((await request.put(`${base}/config`, { data: { ...config, despacho: { ...config.despacho, juez: "" } } })).ok()).toBeTruthy();
  await correr(request, id, { cmd: "iniciar" });
  await correr(request, id, { cmd: "decidir", decision: decisionSintetica() });

  await page.goto(`/#/segunda/${id}/fallo`);
  const visor = page.getByRole("region", { name: "Vista previa del fallo" });
  await expect(visor.locator("mark.falta").filter({ hasText: /⟦FALTA: NOMBRE DEL JUEZ⟧/i })).toBeVisible();
  const avisos = page.getByRole("region", { name: "Antes de firmar" });
  await expect(avisos).toContainText(/datos? por completar/);
  await expect(avisos).toContainText("Hay 1 dato por completar en 1 documento (Declaración de uso de IA).");
  await avisos.locator("li").filter({ hasText: /El fallo tiene \d+ datos? por completar/ }).locator("summary").click();
  await expect(avisos.getByText("⟦FALTA: NOMBRE DEL JUEZ⟧", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Descargar Declaración de uso de IA (1 dato por completar)" })).toBeVisible();
  await capturar(page, "fallo-pendientes", avisos);

  const enlace = page.getByRole("link", { name: "Descargar fallo" });
  const ruta = (await enlace.getAttribute("href"))!.replace(`${base}/salidas/`, "");
  const docx = join(casosDir(), id, "salidas", decodeURIComponent(ruta));
  const archivoVista = join(dirname(docx), "fallo.vista.json");
  const contenido = readFileSync(archivoVista);
  vigilante.permitir(404, /\/vista\/fallo$/);
  try {
    writeFileSync(archivoVista, "{incompleto");
    await page.reload();
    await expect(page.getByText(/el archivo de la vista está dañado/)).toBeVisible();
    await expect(page.getByText(/ábralo en Word y revíselo allí antes de firmar/)).toBeVisible();
    await expect(page.getByText(/Vuelva a generarlo/i)).toHaveCount(0);
    const fallo = await descargar(page, enlace, "vista-dañada");
    expect(parrafosDocx(fallo.ruta).join("\n")).toMatch(/⟦FALTA: NOMBRE DEL JUEZ⟧/i);
  } finally {
    writeFileSync(archivoVista, contenido);
  }
  renameSync(docx, `${docx}.bak`);
  try {
    await page.reload();
    await expect(visor).toBeVisible();
    await expect(page.getByText("Falta el archivo del fallo (.docx)")).toBeVisible();
    await expect(page.getByText(/no se incluirá en el .zip/)).toBeVisible();
    await expect(enlace).toHaveCount(0);
    await expect(page.getByText("Fallo generado", { exact: true })).toHaveCount(0);
  } finally {
    renameSync(`${docx}.bak`, docx);
  }
});

test("decisión: ofrece «Mismo término» solo tras una orden con plazo y orienta la conducta", async ({ page, request }) => {
  const nombre = "Caso decisión con dos órdenes";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  await page.goto(`/#/segunda/${id}/decision`);
  await page.getByRole("radiogroup", { name: "Resultado" }).getByText("Revocar", { exact: true }).click();
  await page.getByRole("radiogroup", { name: "En su lugar, el Despacho" }).getByText("Amparar", { exact: true }).click();
  await page.getByRole("textbox", { name: "Por qué, en pocas líneas" }).fill("El a quo omitió la orden médica.");
  const primera = page.getByRole("group", { name: "Orden 1", exact: true });
  const segunda = page.getByRole("group", { name: "Orden 2", exact: true });
  const mismo = "Mismo término de la orden anterior";
  const conducta = "autorice y entregue el medicamento prescrito sin dilaciones";
  await primera.getByText("Más opciones").click();
  await expect(primera.getByRole("checkbox", { name: mismo })).toBeDisabled();
  await expect(primera.getByRole("textbox", { name: "Qué debe hacer" })).toHaveAttribute("placeholder", conducta);
  await primera.getByRole("textbox", { name: "Qué debe hacer" }).fill(conducta);
  await primera.getByRole("textbox", { name: "Destinatario" }).fill("la EPS HORIZONTE");
  const resuelve = page.getByRole("complementary", { name: "Vista previa del RESUELVE" });
  await expect(resuelve).toContainText(new RegExp(`providencia, ${conducta}`));
  await page.getByRole("button", { name: "Agregar orden" }).click();
  await segunda.getByText("Más opciones").click();
  await segunda.getByRole("checkbox", { name: mismo }).check();
  await primera.getByRole("combobox", { name: "Verbo" }).selectOption("PREVENIR");
  await expect(primera.getByRole("spinbutton", { name: "Plazo" })).toHaveCount(0);
  await expect(primera.getByText(/PREVENIR no lleva plazo/)).toBeVisible();
  await segunda.getByRole("textbox", { name: "Destinatario" }).fill("la EPS HORIZONTE");
  await segunda.getByRole("textbox", { name: "Qué debe hacer" }).fill("informe sobre el cumplimiento");
  await page.getByRole("button", { name: "Enviar decisión y redactar" }).click();
  await expect(segunda.getByRole("checkbox", { name: mismo })).toHaveAttribute("aria-invalid", "true");
  await segunda.getByRole("checkbox", { name: mismo }).uncheck();
  await expect(segunda.getByRole("spinbutton", { name: "Plazo" })).toBeEnabled();
  await expect(resuelve).toContainText(`para que ${conducta}`);
  await capturar(page, "decision-plazos", primera);
});
