import { existsSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { capturar, casosDir, crearCaso, expect, test } from "../apoyo";

const archivo = (nombre: string) => join(casosDir(), nombre);
const copias = (nombre: string) => readdirSync(casosDir()).filter((n) => n.startsWith(`${nombre}.`) && n.endsWith(".bak"));

const FORMATO_ROTO = '{\n  "valores": {"juez": "JUEZ QUE SE PERDERÍA"},\n  "plantilla_gen": "A",\n}\n';
const PREFERENCIAS_ROTAS = '{"effort": "low", "max_tokens": 32000,}';

let anteriores: Record<string, Buffer | null> = {};

test.beforeEach(() => {
  anteriores = {};
  for (const nombre of [".formato.json", ".preferencias.json"]) anteriores[nombre] = existsSync(archivo(nombre)) ? readFileSync(archivo(nombre)) : null;
});

test.afterEach(() => {
  for (const [nombre, contenido] of Object.entries(anteriores)) {
    if (contenido === null) rmSync(archivo(nombre), { force: true });
    else writeFileSync(archivo(nombre), contenido);
    for (const copia of copias(nombre)) rmSync(archivo(copia), { force: true });
  }
});

test("formato: un archivo guardado que no se puede leer se avisa y, al guardar, deja una copia y lo dice", async ({ page }) => {
  writeFileSync(archivo(".formato.json"), FORMATO_ROTO);
  await page.goto("/#/formato");
  const panel = page.getByRole("dialog", { name: "Configuración" });
  const aviso = panel.getByRole("status").filter({ hasText: "Archivo del formato guardado" });
  await expect(aviso).toContainText("(.formato.json) no se pudo leer: no es un JSON válido (línea 4, columna 1)");
  await expect(aviso).toContainText("datos que trae de fábrica");
  await expect(panel.getByRole("textbox", { name: "Nombre del juez", exact: true })).toHaveValue("SANTIAGO ALEJANDRO CADAVID DUQUE");
  await capturar(page, "19-formato-archivo-ilegible");

  await panel.getByRole("textbox", { name: "Nombre del juez", exact: true }).fill("JUEZ DE PRUEBA E2E");
  await panel.getByRole("button", { name: "Guardar formato" }).click();
  await expect(panel.getByRole("region", { name: "Cambios sin guardar" })).toBeHidden();
  const [copia] = copias(".formato.json");
  expect(copias(".formato.json")).toHaveLength(1);
  expect(readFileSync(archivo(copia ?? ""), "utf8")).toBe(FORMATO_ROTO);
  await expect(panel.getByRole("status").filter({ hasText: "Archivo del formato guardado" })).toContainText(`se conservó una copia como «${copia}»`);
  expect(JSON.parse(readFileSync(archivo(".formato.json"), "utf8")).valores.juez).toBe("JUEZ DE PRUEBA E2E");

  await page.reload();
  await expect(panel.getByRole("textbox", { name: "Nombre del juez", exact: true })).toHaveValue("JUEZ DE PRUEBA E2E");
  await expect(panel.getByText("Archivo del formato guardado")).toHaveCount(0);
});

test("ia: unas preferencias que no se pueden leer se avisan y, al guardar, deja una copia y lo dice", async ({ page, request }) => {
  await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } });
  writeFileSync(archivo(".preferencias.json"), PREFERENCIAS_ROTAS);
  await page.goto("/#/ia");
  const panel = page.getByRole("dialog", { name: "Configuración" });
  const aviso = panel.getByRole("status").filter({ hasText: "Archivo de preferencias" });
  await expect(aviso).toContainText("(.preferencias.json) no se pudo leer: no es un JSON válido");
  await expect(aviso).toContainText("valores por defecto");
  await capturar(page, "20-ia-archivo-ilegible");

  await panel.locator("label", { hasText: "Haiku 5.5" }).click();
  await panel.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(panel.getByText("Cambios guardados.")).toBeVisible();
  const [copia] = copias(".preferencias.json");
  expect(copias(".preferencias.json")).toHaveLength(1);
  expect(readFileSync(archivo(copia ?? ""), "utf8")).toBe(PREFERENCIAS_ROTAS);
  await expect(panel.getByRole("status").filter({ hasText: "Archivo de preferencias" })).toContainText(`se conservó una copia como «${copia}»`);
  expect(JSON.parse(readFileSync(archivo(".preferencias.json"), "utf8")).modelo).toBe("claude-haiku-5-5");
});

test("documentos: con el formato guardado ilegible no dice que coincide con Configuración y avisa antes de iniciar la redacción", async ({ page }) => {
  await crearCaso(page, "Caso sintético: formato ilegible");
  await expect(page.getByText("Coincide con el formato de Configuración.")).toBeVisible();
  writeFileSync(archivo(".formato.json"), FORMATO_ROTO);
  await page.reload();
  const bloque = page.getByRole("region", { name: "Formato de los documentos" });
  await expect(bloque.getByText("El formato guardado en Configuración no se pudo leer")).toBeVisible();
  await expect(bloque).toContainText("(.formato.json) no se pudo leer: no es un JSON válido");
  await expect(bloque.getByText("Coincide con el formato de Configuración.")).toHaveCount(0);
  await expect(bloque.getByRole("button", { name: "Usar el formato actual" })).toHaveCount(0);
  await capturar(page, "21-documentos-formato-ilegible", bloque);
});
