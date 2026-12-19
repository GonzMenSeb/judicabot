import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { capturar, correr, crearCaso, decisionSintetica, descargas, expect, idDeCaso, parrafosDocx, test } from "../apoyo";

test("Fallo: las citas con alerta no llevan marca en el .docx, pero se anuncian con su motivo en «Antes de firmar» y en los pendientes del informe, con el mismo número", async ({ page, request }) => {
  test.setTimeout(120_000);
  const nombre = "Caso sintético: citas con alerta";
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  await correr(request, id, { cmd: "decidir", decision: decisionSintetica() });

  const bajar = async (ruta: string, destino: string): Promise<string[]> => {
    const r = await request.get(`/api/casos/${id}/salidas/${ruta}`);
    expect(r.ok()).toBeTruthy();
    const archivo = join(descargas(), destino);
    writeFileSync(archivo, await r.body());
    return parrafosDocx(archivo);
  };

  const vista = await (await request.get(`/api/casos/${id}/vista/fallo`)).json();
  const citadas = new Set<string>(vista.paginas.flatMap((p: { bloques: { segmentos: { cita_id?: string }[] }[] }) => p.bloques.flatMap((b) => b.segmentos.flatMap((s) => (s.cita_id ? [s.cita_id] : [])))));
  const conAlerta = vista.citas.filter((c: { id: string; estado: string }) => c.estado === "revisar" && citadas.has(c.id));
  expect(conAlerta.length).toBeGreaterThan(0);

  await page.goto(`/#/segunda/${id}/fallo`);
  const avisos = page.getByRole("region", { name: "Antes de firmar" });
  const item = avisos.locator("li").filter({ hasText: /con alerta/ });
  await expect(item).toContainText(`${conAlerta.length === 1 ? "Hay una cita con alerta" : `Hay ${conAlerta.length} citas con alerta`}`);
  await expect(item).toContainText("sin marca");
  await item.locator("summary").click();
  await expect(item.locator("details li")).toHaveCount(conAlerta.length);
  await expect(item.locator("details li").first()).toContainText("No se verificó el texto en la relatoría");
  await capturar(page, "23-citas-con-alerta", avisos);

  const informe = await bajar("trabajo/informe_verificacion.docx", "informe-citas-con-alerta.docx");
  const lineas = informe.filter((p) => p.startsWith("Cita con alerta, sin marca en los .docx:"));
  expect(lineas).toHaveLength(conAlerta.length);
  for (const linea of lineas) expect(linea).toContain("Compárela con la relatoría");

  const fallo = (await (await request.get(`/api/casos/${id}/salidas`)).json()).archivos.find((r: string) => /FalloSegunda.*\.docx$/.test(r)) as string;
  const cuerpo = (await bajar(fallo, "fallo-citas-con-alerta.docx")).join("\n");
  expect(cuerpo).not.toContain("Cita con alerta");
});
