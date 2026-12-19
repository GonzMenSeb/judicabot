import { capturar, correr, crearCaso, decisionSintetica, descargar, expect, idDeCaso, parrafosDocx, test } from "../apoyo";

test("Fallo: avisa de los datos por completar de los demás documentos y los marca en su fila de descarga", async ({ page, request }) => {
  test.setTimeout(120_000);
  const nombre = "Caso sintético: pendientes de otros documentos";
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  const compulsa = { organo: "Comisión Seccional de Disciplina Judicial de Antioquia", respecto_de: "el funcionario que dilató el trámite", hechos_ref: "" };
  await correr(request, id, { cmd: "decidir", decision: { ...decisionSintetica(), compulsa } });

  const salidas = await (await request.get(`/api/casos/${id}/salidas`)).json();
  expect(salidas.pendientes).toEqual({ "borradores_correo/RemisionCompulsaCopias.docx": ["⟦FALTA: link del expediente⟧"] });
  expect(salidas.sin_revisar).toEqual([]);

  await page.goto(`/#/segunda/${id}/fallo`);
  const avisos = page.getByRole("region", { name: "Antes de firmar" });
  await expect(avisos).toContainText(
    "Hay 1 dato por completar en 1 documento (Remisión de la compulsa de copias). Están marcados como ⟦FALTA: …⟧ en cada .docx; complételos antes de firmar o enviar.",
  );
  await avisos.locator("li").filter({ hasText: "Hay 1 dato por completar" }).locator("summary").click();
  await expect(avisos.getByText("Remisión de la compulsa de copias: ⟦FALTA: link del expediente⟧")).toBeVisible();

  const enlace = page.getByRole("link", { name: "Descargar Remisión de la compulsa de copias (1 dato por completar)" });
  await expect(enlace.locator("xpath=ancestor::div[contains(@class,'otro')]")).toContainText("1 dato por completar");
  await expect(page.getByRole("link", { name: "Descargar Oficio a la Corte Constitucional" })).toBeVisible();
  await expect(page.locator(".otro").filter({ hasText: "Oficio a la Corte Constitucional" })).not.toContainText("por completar");
  await capturar(page, "22-fallo-pendientes-otros", avisos);

  const correo = await descargar(page, enlace, "remision-compulsa");
  expect(parrafosDocx(correo.ruta).join("\n")).toContain("⟦FALTA: link del expediente⟧");
});

test("Decisión: Prevenir y Desvincular no repiten la «a» que el juez ya escribió", async ({ page, request }) => {
  const nombre = "Caso sintético: destinatarios con preposición";
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  await page.goto(`/#/segunda/${id}/decision`);

  await page.getByText("Revocar", { exact: true }).click();
  await page.locator("label.dec-opcion", { hasText: "Amparar" }).click();
  await page.getByRole("textbox", { name: "Prevenir" }).fill("a la EPS HORIZONTE SALUD S.A.S.\nal Banco Ejemplo");
  await page.getByRole("textbox", { name: "Desvincular" }).fill("a la ADRES\nel Ministerio de Salud");
  await expect(page.getByText("Con artículo: «la ADRES», «el Ministerio X».")).toBeVisible();

  const resuelve = page.getByRole("complementary", { name: "Vista previa del RESUELVE" });
  await expect(resuelve).toContainText("PREVENIR a la EPS HORIZONTE SALUD S.A.S. y al Banco Ejemplo para que");
  await expect(resuelve).toContainText("DESVINCULAR de la presente acción de tutela a la ADRES y al Ministerio de Salud");
  const texto = (await resuelve.innerText()).replace(/\s+/g, " ");
  expect(texto).not.toMatch(/\b(a|al) (a|al)\b/i);
});
