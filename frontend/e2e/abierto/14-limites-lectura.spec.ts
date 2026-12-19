import { execFileSync } from "node:child_process";
import { join } from "node:path";
import {
  capturar, copiarInsumos, correr, decisionSintetica, elegirCarpeta, expect, idDeCaso, iniciarRedaccion, test,
} from "../apoyo";

const AMPLIAR_PDFS = `
from pathlib import Path
import math, sys
from pypdf import PdfReader, PdfWriter

carpeta = Path(sys.argv[1])
fallo = PdfReader(carpeta / "005.pdf")
recurso = PdfReader(carpeta / "006.pdf")
relleno = fallo.pages[1]
largo = len(relleno.extract_text())

def escribir(nombre, inicio, largo_objetivo, fin):
    writer = PdfWriter()
    for page in inicio:
        writer.add_page(page)
    for _ in range(math.ceil(largo_objetivo / largo)):
        writer.add_page(relleno)
    for page in fin:
        writer.add_page(page)
    writer.write(carpeta / nombre)

escribir("005.pdf", fallo.pages[:1], 173000, fallo.pages[1:])
escribir("006.pdf", recurso.pages[:1], 151000, recurso.pages[1:])
for i in range(10, 13):
    escribir(f"{i:03}.pdf", [], 87000 + (i - 10) * 4000, [])
`;

test("los límites de lectura se avisan antes de iniciar y antes de decidir", async ({ page, request }) => {
  test.setTimeout(120_000);
  const nombre = "Expediente sintético extenso";
  const carpeta = copiarInsumos("lectura-extensa");
  execFileSync("uv", ["run", "--project", "../backend", "python", "-I", "-c", AMPLIAR_PDFS, join(carpeta, "C01Principal")]);
  await page.goto("/#/segunda");
  await elegirCarpeta(page, carpeta);
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await page.getByRole("button", { name: "Crear caso y revisar documentos" }).click();
  await expect(async () => {
    const otro = page.getByRole("button", { name: "Crear otro caso de todos modos" });
    if (await otro.isVisible()) await otro.click();
    expect(page.url()).toMatch(/\/documentos$/);
  }).toPass();
  const id = await idDeCaso(request, nombre);
  const ruta = (etapa: string) => `/#/segunda/${id}/${etapa}`;
  const avisoBorrador = page.getByRole("status").filter({ hasText: "Antes de iniciar: el modelo no leerá todo el texto" });
  await expect(avisoBorrador).toBeVisible();
  await expect(avisoBorrador.getByText(/005\.pdf:.*recibirá solo una parte.*páginas.*RESUELVE y la firma/)).toBeVisible();
  await expect(avisoBorrador.getByText(/006\.pdf:.*recibirá solo una parte.*reparos y las peticiones/)).toBeVisible();
  await expect(avisoBorrador).not.toContainText("010.pdf");
  await capturar(page, "lectura-documentos");
  await page.getByRole("combobox", { name: "Rol de 010.pdf" }).selectOption("contestacion");
  await page.getByRole("combobox", { name: "Rol de 011.pdf" }).selectOption("memorial");
  await page.getByRole("combobox", { name: "Rol de 012.pdf" }).selectOption("anexo");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();

  await iniciarRedaccion(page);
  await page.getByRole("link", { name: "Ver el borrador" }).click();
  const panel = page.getByRole("complementary", { name: "Antes de decidir" });
  await expect(panel.locator(".bor-fila-titulo").filter({ hasText: /005\.pdf:.*recibió solo una parte.*RESUELVE y la firma/ })).toBeVisible();
  await expect(panel.locator(".bor-fila-titulo").filter({ hasText: /006\.pdf:.*recibió solo una parte.*reparos y las peticiones/ })).toBeVisible();
  await page.goto(ruta("decision"));
  const avisoCaso = page.getByRole("status").filter({ hasText: "El modelo no leerá todo el expediente al redactar el caso concreto" });
  await expect(avisoCaso.getByText(/010\.pdf:.*recibirá solo una parte/)).toBeVisible();
  await expect(avisoCaso.getByText(/011\.pdf:.*no recibirá ningún texto/)).toBeVisible();
  await expect(avisoCaso.getByText(/012\.pdf:.*no recibirá ningún texto/)).toBeVisible();
  await expect(avisoCaso).toContainText("antes de afirmar que un hecho o una prueba no consta");
  await expect(page.getByRole("button", { name: "Enviar decisión y redactar" })).toBeEnabled();
  await capturar(page, "lectura-decision");

  await correr(request, id, { cmd: "decidir", decision: decisionSintetica() });
  await page.goto(ruta("fallo"));
  const antesDeFirmar = page.getByRole("region", { name: "Antes de firmar" });
  await antesDeFirmar.getByText("Ver las alertas").click();
  await expect(antesDeFirmar.getByText(/Lectura del borrador:.*005\.pdf:.*recibió solo una parte/)).toBeVisible();
  await expect(antesDeFirmar.getByText(/012\.pdf:.*no recibió ningún texto/)).toBeVisible();
});
