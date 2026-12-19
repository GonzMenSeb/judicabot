import { execFileSync } from "node:child_process";
import { join } from "node:path";
import type { Page } from "@playwright/test";
import { capturar, copiarInsumos, elegirCarpeta, expect, test } from "../apoyo";

const PREPARAR = `
from pathlib import Path
import sys

carpeta = Path(sys.argv[1])
(carpeta / "005.pdf").unlink()
(carpeta / "005_nota.txt").write_text("Lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore.", encoding="utf-8")
(carpeta / "004b_memorial.txt").write_text("MEMORIAL. Solicito copia del expediente. " * 6, encoding="utf-8")
`;

const jev = `http://127.0.0.1:${process.env.E2E_PUERTO_JEV}`;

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

test.afterEach(async ({ request }) => {
  await request.post(`${jev}/__modo`, { data: { modo: "ok" } });
});

test("jev (relleno): la fila dice «Sugerido por Jev» y el panel distingue la pieza que solo cubre Jev", async ({ page, request }) => {
  test.setTimeout(120_000);
  expect((await request.put("/api/ia", { data: { jev: { modo: "relleno" } } })).ok()).toBeTruthy();
  const carpeta = copiarInsumos("jev-relleno");
  execFileSync("uv", ["run", "--project", "../backend", "python", "-I", "-c", PREPARAR, join(carpeta, "C01Principal")]);
  await crearDesde(page, carpeta, "Caso sintético: relleno de Jev");

  const fila = page.getByLabel("Rol de 005_nota.txt").locator("xpath=ancestor::li");
  await expect(page.getByRole("combobox", { name: "Rol de 005_nota.txt" })).toHaveValue("fallo_a_quo");
  await expect(fila.locator(".docs-jev.sugerido")).toContainText(/Sugerido por Jev · 97\s%\sde confianza/);
  const delCodigo = page.getByLabel("Rol de 002.pdf").locator("xpath=ancestor::li").locator(".docs-jev");
  await expect(delCodigo).not.toContainText("Sugerido por Jev");

  const piezas = page.locator(".aviso", { hasText: "Hay piezas obligatorias que solo sugiere Jev" });
  await expect(piezas).toContainText("Fallo de primera instancia (solo la sugiere Jev: 005_nota.txt)");
  await expect(piezas).not.toContainText("Escrito de tutela (solo");
  await capturar(page, "jev-06-sugerido");

  await fila.getByRole("checkbox", { name: "Confirmar el rol sugerido por Jev" }).check();
  await expect(page.locator(".aviso", { hasText: "Están las piezas obligatorias" })).toBeVisible();
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  await expect(fila.getByText(/Sugerido por Jev/)).toHaveCount(0);
  await expect(fila).toContainText("Asignado por usted");
});

test("jev (sombra): la alerta de discrepancia desaparece cuando se acepta la sugerencia", async ({ page, request }) => {
  test.setTimeout(120_000);
  expect((await request.put("/api/ia", { data: { jev: { modo: "sombra" } } })).ok()).toBeTruthy();
  const carpeta = copiarInsumos("jev-aceptar");
  execFileSync("uv", ["run", "--project", "../backend", "python", "-I", "-c", PREPARAR, join(carpeta, "C01Principal")]);
  await crearDesde(page, carpeta, "Caso sintético: aceptar a Jev");

  const alertas = page.locator(".aviso", { hasText: "Alertas de la lectura" });
  await expect(alertas).toContainText("«004b_memorial.txt»: Jev sugiere el rol «Contestación» (97 % de confianza) y el documento quedó como «Memorial».");
  await expect(alertas).not.toContainText("contestacion");
  await capturar(page, "jev-07-discrepancia");

  await page.getByRole("button", { name: /Aceptar Contestación como rol de 004b_memorial\.txt/ }).click();
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Rol de 004b_memorial.txt" })).toHaveValue("contestacion");
  await expect(alertas.getByRole("listitem").filter({ hasText: /004b_memorial\.txt.*Jev sugiere/ })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("combobox", { name: "Rol de 004b_memorial.txt" })).toHaveValue("contestacion");
  await expect(page.getByRole("listitem").filter({ hasText: /004b_memorial\.txt.*Jev sugiere/ })).toHaveCount(0);
  await capturar(page, "jev-08-aceptada");
});
