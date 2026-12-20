import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { APIRequestContext, Locator, Page } from "@playwright/test";
import { capturar, casosDir, copiarInsumos, correr, elegirCarpeta, expect, idDeCaso, parrafosDocx, test } from "../apoyo";

const AGENTE = "MARTA INÉS QUINTERO BEDOYA";
const TITULAR = "LUCÍA FERNANDA QUINTERO MESA";
const CEDULA_AGENTE = "43999101";
const CEDULA_TITULAR = "1020333444";
const CEDULA_TITULAR_PUNTOS = "1.020.333.444";
const CEDULA_AGENTE_PUNTOS = "43.999.101";

/** Las partes se inventan para este flujo: el acta nombra a las dos accionantes y el resto del expediente es el sintético de siempre. */
function acta(radicado: string, clase: string, despacho: string, fecha: string, secuencia: string, juez: string): string {
  return `                                            REPÚBLICA DE COLOMBIA
                                                  RAMA JUDICIAL
                       ACTA INDIVIDUAL DE REPARTO               Fecha: ${fecha}
NÚMERO RADICACIÓN:
${radicado}
CLASE PROCESO: ${clase}
NÚMERO DESPACHO:             009     SECUENCIA: ${secuencia}
TIPO REPARTO:          EN LÍNEA      FECHA REPARTO: ${fecha}
REPARTIDO AL DESPACHO:               ${despacho}
JUEZ / MAGISTRADO:           ${juez}
TIPO ID                  IDENTIFICACIÓN         NOMBRE                APELLIDO                PARTE

CÉDULA DE CIUDADANIA     ${CEDULA_AGENTE}               MARTA INÉS            QUINTERO BEDOYA         DEMANDANTE/ACCIONANTE

CÉDULA DE CIUDADANIA     ${CEDULA_TITULAR}             LUCÍA FERNANDA        QUINTERO MESA           DEMANDANTE/ACCIONANTE

NIT                      800000412              EPS HORIZONTE         SALUD S.A.S.            DEMANDADO/INDICIADO/
                                                                                              CAUSANTE




                                          GENERADO AUTOMÁTICAMENTE
                                               SERVIDOR JUDICIAL
`;
}

function carpetaConDosAccionantes(): string {
  const carpeta = copiarInsumos("agencia-oficiosa");
  const principal = join(carpeta, "C01Principal");
  for (const pdf of ["001.pdf", "009.pdf"]) rmSync(join(principal, pdf));
  writeFileSync(join(principal, "001.txt"), acta("05001408800920260041200", "TUTELA", "JUZGADO MUNICIPAL - PENAL CONTROL DE GARANTIAS 009 MEDELLIN", "14/09/2026 4:48:30 p. m.", "6614001", "RICARDO ALBERTO SALAZAR NIETO"));
  writeFileSync(join(principal, "009.txt"), acta("05001408800920260041201", "IMPUGNACIÓN TUTELA", "JUZGADO DE CIRCUITO - PENAL FUNCIÓN DE CONOCIMIENTO 003 MEDELLIN", "07/10/2026 10:07:03 a. m.", "6691002", "PATRICIA ELENA RESTREPO ZULUAGA"));
  return carpeta;
}

async function conProveedorFalso(request: APIRequestContext, id: string): Promise<void> {
  const cfg = await (await request.get(`/api/casos/${id}/config`)).json();
  expect((await request.put(`/api/casos/${id}/config`, { data: { ...cfg, llm: { ...cfg.llm, proveedor: "fake" } } })).ok()).toBeTruthy();
}

async function fotos(page: Page, nombre: string, zonas: Locator[]): Promise<void> {
  const quieto = await page.addStyleTag({ content: "header, .dec-barra, .docs-accion, .toasts { display: none !important; } .dec-hoja { position: static !important; max-height: none !important; }" });
  for (const [ancho, alto] of [
    [1440, 900],
    [390, 844],
  ] as const) {
    await page.setViewportSize({ width: ancho, height: alto });
    for (const [i, zona] of zonas.entries()) {
      await zona.scrollIntoViewIfNeeded();
      await zona.screenshot({ path: join(import.meta.dirname, "..", "capturas", `${nombre}-${i + 1}-${ancho}.png`) });
    }
    const desborde = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect.soft(desborde, `${nombre}: desborde horizontal a ${ancho} px`).toBeLessThanOrEqual(1);
  }
  await quieto.evaluate((el) => (el as HTMLElement).remove());
  await page.setViewportSize({ width: 1440, height: 900 });
}

const resuelve = (p: Page) => p.getByLabel("Numerales del RESUELVE").locator("li");

test("con agencia oficiosa el despacho confirma quién es la titular y el RESUELVE ampara a la titular", async ({ page, request }) => {
  test.setTimeout(180_000);
  const nombre = "Caso agencia oficiosa";
  await page.goto("/#/segunda");
  await elegirCarpeta(page, carpetaConDosAccionantes());
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await page.getByRole("button", { name: "Crear caso y revisar documentos" }).click();
  await expect(page).toHaveURL(/#\/segunda\/[^/]+\/documentos$/);
  const id = await idDeCaso(request, nombre);
  await conProveedorFalso(request, id);

  const alerta = page.getByText(/hay varios accionantes/);
  await expect(alerta).toContainText(`(${AGENTE}; ${TITULAR}), posible agencia oficiosa; se usó el primero (${AGENTE})`);
  await expect(alerta).toContainText("«Agencia oficiosa» (Datos del auto)");
  await expect(alerta).not.toContainText("ajustar a mano");
  const grupo = page.getByRole("group", { name: "Agencia oficiosa", exact: true });
  await expect(grupo).toContainText(`el amparo saldrá a nombre de ${AGENTE}`);
  await expect(page.getByRole("textbox", { name: "Accionante" })).toHaveValue(AGENTE);
  await expect(page.getByRole("button", { name: "Guardar cambios" })).toHaveCount(0);
  await fotos(page, "26-agencia-sin-confirmar", [page.locator("section[aria-labelledby='docs-auto-t']")]);

  await grupo.getByRole("checkbox", { name: /actúa como agente oficioso/ }).check();
  await expect(page.getByRole("textbox", { name: "Accionante" })).toHaveCount(0);
  await expect(page.locator("#auto-agente_oficioso-mensaje")).toContainText("Elija quién actúa como agente oficioso");
  await page.getByRole("button", { name: "Iniciar redacción" }).click();
  await expect(page.getByText("Elija quién actúa como agente oficioso, o desmarque «Agencia oficiosa».")).toHaveCount(2);
  await expect(page).toHaveURL(/\/documentos$/);

  const agente = grupo.getByLabel("Agente oficioso (quien actúa por otra persona)");
  const titular = grupo.getByLabel("Titular de los derechos (a quien se ampara)");
  await expect(agente.locator("option")).toHaveText(["Elija una persona", AGENTE, TITULAR]);
  await agente.selectOption(AGENTE);
  await titular.selectOption(AGENTE);
  await grupo.getByRole("radio", { name: "agente oficiosa" }).check();
  await expect(page.locator("#auto-agente_oficioso-mensaje")).toContainText("deben ser personas distintas");
  await titular.selectOption(TITULAR);
  await expect(page.locator("#auto-agente_oficioso-mensaje")).toHaveCount(0);
  await expect(grupo).toContainText(`El encabezado dirá «${AGENTE}, COMO AGENTE OFICIOSA DE ${TITULAR}».`);
  await expect(grupo).toContainText(`serán de ${TITULAR}`);
  await fotos(page, "26-agencia-confirmada", [page.locator("section[aria-labelledby='docs-auto-t']")]);

  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  await expect(page.getByText(/hay varios accionantes/)).toHaveCount(0);
  await expect(page.getByText(`Agencia oficiosa confirmada en Documentos: ${AGENTE} actúa como agente oficiosa de ${TITULAR}.`)).toBeVisible();
  await page.reload();
  await expect(titular).toHaveValue(TITULAR);
  await expect(agente).toHaveValue(AGENTE);
  await expect(grupo.getByRole("radio", { name: "agente oficiosa" })).toBeChecked();
  await expect(page.getByRole("button", { name: "Guardar cambios" })).toHaveCount(0);

  const auto = JSON.parse(readFileSync(join(casosDir(), id, "auto.json"), "utf-8")) as Record<string, string>;
  expect(auto).toMatchObject({ accionante: TITULAR, agente_oficioso: AGENTE, agente_oficioso_genero: "f" });

  // El tratamiento y la identificación los lee el modelo; el proveedor falso devuelve lo que el caso trae en sus metadatos.
  const archivoCaso = join(casosDir(), id, "caso.json");
  const caso = JSON.parse(readFileSync(archivoCaso, "utf-8")) as { metadatos: Record<string, unknown> };
  Object.assign(caso.metadatos, { accionante_tratamiento: "la señora", accionante_identificacion: `identificada con cédula de ciudadanía ${CEDULA_TITULAR_PUNTOS}` });
  writeFileSync(archivoCaso, JSON.stringify(caso));
  await correr(request, id, { cmd: "iniciar" });

  await page.goto(`/#/segunda/${id}/decision`);
  await page.getByText("Revocar", { exact: true }).click();
  await page.locator("label.dec-opcion", { hasText: "Amparar" }).click();
  await page.getByRole("textbox", { name: "Por qué, en pocas líneas" }).fill("Se revoca porque la falta de pago compromete el mínimo vital de la titular; caso sintético.");
  const orden = page.getByRole("group", { name: "Orden 1" });
  await orden.getByLabel("Destinatario").fill("la EPS HORIZONTE SALUD S.A.S.");
  await orden.getByLabel("Plazo", { exact: true }).fill("48");
  await orden.getByLabel("Qué debe hacer").fill("pague las incapacidades médicas pendientes de la titular");
  const lista = resuelve(page);
  await expect(lista.nth(1)).toContainText(`AMPARAR`);
  await expect(lista.nth(1)).toContainText(`de la señora ${TITULAR}, identificada con cédula de ciudadanía ${CEDULA_TITULAR_PUNTOS}.`);
  await expect(lista.nth(1)).not.toContainText(AGENTE);
  await expect(lista.nth(1)).not.toContainText(CEDULA_AGENTE_PUNTOS);
  await fotos(page, "26-agencia-resuelve", [page.getByRole("complementary", { name: "Vista previa del RESUELVE" })]);
  await capturar(page, "26-agencia-decision");

  await page.getByRole("button", { name: "Enviar decisión y redactar" }).click();
  await page.getByRole("dialog", { name: "¿Enviar la decisión?" }).getByRole("button", { name: "Enviar decisión", exact: true }).click();
  await expect(page.getByRole("link", { name: "Ver el fallo" })).toBeVisible({ timeout: 90_000 });

  await page.goto(`/#/segunda/${id}/fallo`);
  await expect(page.getByRole("region", { name: "Antes de firmar" })).toContainText(/El proceso registró \d+ alertas?/);
  await expect(page.getByText(`Agencia oficiosa confirmada en Documentos: ${AGENTE} actúa como agente oficiosa de ${TITULAR}.`).first()).toBeAttached();
  const salidas = (await (await request.get(`/api/casos/${id}/salidas`)).json()) as { archivos: string[] };
  const ruta = (patron: RegExp) => join(casosDir(), id, "salidas", salidas.archivos.find((r) => patron.test(r)) as string);
  const fallo = parrafosDocx(ruta(/FalloSegunda.*\.docx$/));
  expect(fallo).toContain(`${AGENTE}, COMO AGENTE OFICIOSA DE ${TITULAR}`);
  const segundo = fallo.find((p) => p.startsWith("SEGUNDO")) as string;
  expect(segundo).toContain(`AMPARAR`);
  expect(segundo).toContain(`de la señora ${TITULAR}, identificada con cédula de ciudadanía ${CEDULA_TITULAR_PUNTOS}`);
  expect(segundo).not.toContain(AGENTE);
  expect(segundo).not.toContain(CEDULA_AGENTE_PUNTOS);
  expect(parrafosDocx(ruta(/OficioRemiteCorteConstitucional\.docx$/))).toContain(`Accionante: ${AGENTE}, COMO AGENTE OFICIOSA DE ${TITULAR}`);
  expect(parrafosDocx(ruta(/AutoAsumeSegunda.*\.docx$/))).toContain(`Accionante: ${AGENTE}, como agente oficiosa de ${TITULAR}`);
});
