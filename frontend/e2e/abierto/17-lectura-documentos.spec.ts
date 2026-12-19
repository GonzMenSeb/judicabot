import { execFileSync } from "node:child_process";
import { join } from "node:path";
import { capturar, copiarInsumos, elegirCarpeta, expect, test } from "../apoyo";
import type { Page } from "@playwright/test";

const PREPARAR_ESCANEADOS = `
from pathlib import Path
import sys
from pypdf import PdfWriter

carpeta = Path(sys.argv[1])
for nombre, paginas in (("005.pdf", 5), ("006.pdf", 2)):
    w = PdfWriter()
    for _ in range(paginas):
        w.add_blank_page(595, 842)
    w.write(carpeta / nombre)
(carpeta / "vacio.pdf").write_bytes(b"")
(carpeta / "corrupto.docx").write_bytes(b"PK\\x03\\x04basura")
(carpeta / "foto.jpg").write_bytes(b"\\xff\\xd8\\xff")
`;

const PREPARAR_FALLO_CON_ERROR = `
from pathlib import Path
import sys

carpeta = Path(sys.argv[1])
cabecera = (
    "JUZGADO NOVENO PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS DE MEDELLÍN\\n"
    "Medellín, ocho (8) de octubre de dos mil veintiséis (2026)\\nRadicado 05001408800920260099900\\n"
    "Accionante MARTA INÉS QUINTERO BEDOYA contra EPS HORIZONTE SALUD S.A.S. Acción de tutela. ANTECEDENTES. CONSIDERACIONES. "
    "Competencia. RESUELVE: PRIMERO. Niega el amparo.\\n"
)
(carpeta / "010.txt").write_text("\\f".join([cabecera] + ["relleno de la providencia " * 100] * 5), encoding="utf-8")
`;

async function crearDesde(page: Page, carpeta: string, nombre: string): Promise<void> {
  await page.goto("/#/segunda");
  await elegirCarpeta(page, carpeta);
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await page.getByRole("button", { name: "Crear caso y revisar documentos" }).click();
  await expect(async () => {
    const otro = page.getByRole("button", { name: "Crear otro caso de todos modos" });
    if (await otro.isVisible()) await otro.click();
    expect(page.url()).toMatch(/\/documentos$/);
  }).toPass({ timeout: 30_000 });
}

test("lectura: archivos ilegibles y escaneos sin texto se explican en español, sin rutas ni identificadores internos", async ({ page }) => {
  test.setTimeout(120_000);
  const carpeta = copiarInsumos("lectura-ilegibles");
  execFileSync("uv", ["run", "--project", "../backend", "python", "-I", "-c", PREPARAR_ESCANEADOS, join(carpeta, "C01Principal")]);
  await crearDesde(page, carpeta, "Caso sintético: escaneados e ilegibles");

  const piezas = page.locator(".aviso", { hasText: "Faltan piezas obligatorias" });
  await expect(piezas).toBeVisible();
  await expect(piezas).toContainText("«005.pdf», «006.pdf», «corrupto.docx» y «vacio.pdf» no tienen texto legible (son imagen o no se pudieron abrir)");
  await expect(piezas).toContainText("pueden ser las piezas que faltan");
  await expect(piezas).toContainText("asigne el rol a mano en la lista; si no, pida versiones legibles");

  const alertas = page.locator(".aviso", { hasText: "Alertas de la lectura" });
  await expect(alertas).toContainText("No se pudo leer «vacio.pdf»: el archivo está vacío (0 bytes). Vuelva a descargarlo");
  await expect(alertas).toContainText("No se pudo leer «corrupto.docx»: no es un documento de Word válido o está dañado");
  await expect(alertas).toContainText("foto.jpg: formato no soportado (.jpg); se omite. Solo se leen PDF, Word (.docx) y texto (.txt)");
  const texto = await page.locator("main").innerText();
  for (const crudo of ["1a-0", "Package not found", "Cannot read an empty file", "Stream has ended", "/insumos/", "fallo_a_quo"]) {
    expect(texto, `la pantalla muestra «${crudo}»`).not.toContain(crudo);
  }

  const fila = (nombre: string) => page.getByLabel(`Rol de ${nombre}`).locator("xpath=ancestor::li");
  await expect(fila("005.pdf").getByText("Sin texto legible", { exact: true })).toBeVisible();
  await expect(fila("vacio.pdf").getByText("No se pudo leer", { exact: true })).toBeVisible();
  await expect(fila("vacio.pdf")).toContainText("No se pudo leer: el archivo está vacío (0 bytes)");
  await expect(fila("001.pdf").getByText("Sin texto legible")).toHaveCount(0);
  await capturar(page, "lectura-ilegibles");

  await expect(page.getByRole("link", { name: /Descargar Requerimiento de documentos faltantes/ })).toBeVisible();
  await page.getByRole("combobox", { name: "Rol de 005.pdf" }).selectOption("fallo_a_quo");
  await page.getByRole("combobox", { name: "Rol de 006.pdf" }).selectOption("impugnacion");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  await expect(page.locator(".aviso", { hasText: "Hay piezas obligatorias sin texto legible" })).toContainText("005.pdf sin texto legible");
  await expect(page.locator(".aviso", { hasText: "Faltan piezas obligatorias" })).toHaveCount(0);
});

test("lectura: confirmar un fallo con otro radicado le devuelve su rol y deja el aviso de que ahora hay dos", async ({ page }) => {
  test.setTimeout(120_000);
  const carpeta = copiarInsumos("lectura-fallo-con-error");
  execFileSync("uv", ["run", "--project", "../backend", "python", "-I", "-c", PREPARAR_FALLO_CON_ERROR, join(carpeta, "C01Principal")]);
  await crearDesde(page, carpeta, "Caso sintético: fallo con radicado distinto");

  const fila = page.getByLabel("Rol de 010.txt").locator("xpath=ancestor::li");
  await expect(fila.getByText("Para revisar", { exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Rol de 010.txt" })).toHaveValue("otro");
  await expect(fila).toContainText("Por su contenido es «Fallo de primera instancia»: al confirmarlo recupera ese rol");
  await capturar(page, "lectura-fallo-degradado");

  await fila.getByRole("checkbox", { name: "Es de este caso: confirmar" }).check();
  await expect(page.getByRole("combobox", { name: "Rol de 010.txt" })).toHaveValue("fallo_a_quo");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  await expect(fila.getByText("Para revisar")).toHaveCount(0);
  await expect(page.getByRole("combobox", { name: "Rol de 010.txt" })).toHaveValue("fallo_a_quo");
  const alertas = page.locator(".aviso", { hasText: "Alertas de la lectura" });
  await expect(alertas).toContainText("Hay más de un documento con el rol «Fallo de primera instancia»");
  await expect(alertas).toContainText("«010.txt»");
  await expect(alertas).not.toContainText("fallo_a_quo");
  await capturar(page, "lectura-fallo-confirmado");
});
