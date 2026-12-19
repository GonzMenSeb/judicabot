import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { capturar, casosDir, correr, crearCaso, decisionSintetica, descargar, expect, idDeCaso, parrafosDocx, test } from "../apoyo";

test("fallo: un caso terminado antes de la vista previa se regenera con confirmación y sin proveedor, y si falla conserva el fallo", async ({ page, request, vigilante }) => {
  test.setTimeout(120_000);
  const nombre = "Caso fallo sin vista previa";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const base = `/api/casos/${id}`;
  await correr(request, id, { cmd: "iniciar" });
  await correr(request, id, { cmd: "decidir", decision: decisionSintetica() });

  await page.goto(`/#/segunda/${id}/fallo`);
  const enlace = page.getByRole("link", { name: "Descargar fallo" });
  const ruta = (await enlace.getAttribute("href"))!.replace(`${base}/salidas/`, "");
  const docx = join(casosDir(), id, "salidas", decodeURIComponent(ruta));
  const archivoVista = join(dirname(docx), "fallo.vista.json");
  const original = readFileSync(docx);
  rmSync(archivoVista);

  vigilante.permitir(404, /\/vista\/fallo$/);
  await page.reload();
  const aviso = page.getByRole("status").filter({ hasText: "El fallo no tiene vista previa" });
  await expect(aviso).toContainText(/se generó antes de que existiera o la vista no se pudo guardar/);
  await expect(aviso).toContainText(/sin llamar a la IA/);
  await expect(page.getByText(/Vuelva a generarlo/i)).toHaveCount(0);

  await aviso.getByRole("button", { name: "Regenerar el fallo" }).click();
  const dialogo = page.getByRole("dialog", { name: "¿Regenerar el fallo?" });
  await expect(dialogo).toContainText("No se envía nada al proveedor de IA ni se genera ningún cobro");
  await expect(dialogo).toContainText("la decisión no cambia");
  await expect(dialogo).toContainText("ediciones que haya hecho en Word a una copia descargada no pasan al fallo nuevo");
  await capturar(page, "fallo-regenerar-confirmar", dialogo);
  await dialogo.getByRole("button", { name: "Cancelar" }).click();
  await expect(dialogo).toBeHidden();
  expect(() => readFileSync(archivoVista)).toThrow();

  await aviso.getByRole("button", { name: "Regenerar el fallo" }).click();
  await dialogo.getByRole("button", { name: "Regenerar el fallo" }).click();
  await expect(page).toHaveURL(new RegExp(`#/segunda/${id}/proceso$`));
  await expect(page.getByText("El fallo y los documentos están listos.")).toBeVisible();
  await expect(page.getByText(/no se llama a la IA/)).toBeVisible();
  await page.getByRole("link", { name: "Ver el fallo" }).click();
  await expect(page.getByRole("region", { name: "Vista previa del fallo" })).toBeVisible();
  expect(readFileSync(archivoVista).length).toBeGreaterThan(0);
  expect(readFileSync(docx).equals(original)).toBe(true);

  const decision = await (await request.get(`${base}/estado`)).json();
  expect(decision.estado).toBe("terminado");
  expect(decision.resumen.decision.accion).toBe("decidir");
  const otra = await request.post(`${base}/run`, { data: { cmd: "decidir", decision: { ...decisionSintetica(), resultado: "CONFIRMAR" } } });
  expect(otra.status()).toBe(409);
  expect(((await otra.json()) as { detail: { codigo: string; estado: string; mensaje: string } }).detail).toMatchObject({
    codigo: "caso_cambiado",
    estado: "terminado",
    mensaje: expect.stringContaining("La suya no se aplicó"),
  });

  const auto = join(casosDir(), id, "auto.json");
  writeFileSync(auto, "{no es json");
  try {
    await page.getByRole("complementary", { name: "Descargas" }).getByRole("button", { name: "Regenerar el fallo" }).click();
    await page.getByRole("dialog", { name: "¿Regenerar el fallo?" }).getByRole("button", { name: "Regenerar el fallo" }).click();
    const alerta = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
    await expect(alerta).toContainText(/No se pudo regenerar el fallo/);
    await expect(alerta).toContainText(/Se conservaron el fallo y los documentos que ya tenía el caso/);
    await expect(alerta.getByRole("button", { name: "Continuar" })).toHaveCount(0);
    await capturar(page, "fallo-regenerar-fallida", alerta);
    await alerta.getByRole("link", { name: "Ver el fallo" }).click();
  } finally {
    rmSync(auto, { force: true });
  }
  await expect(page.getByRole("region", { name: "Vista previa del fallo" })).toBeVisible();
  expect(readFileSync(docx).equals(original)).toBe(true);
  const descargado = await descargar(page, page.getByRole("link", { name: "Descargar fallo" }), "regenerado");
  expect(parrafosDocx(descargado.ruta).length).toBeGreaterThan(5);
});
