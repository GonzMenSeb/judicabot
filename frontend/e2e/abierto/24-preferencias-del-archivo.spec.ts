import type { APIRequestContext, Page } from "@playwright/test";
import { casosDir, expect, test } from "../apoyo";
import { existsSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const archivo = () => join(casosDir(), ".preferencias.json");

async function asegurarClave(page: Page, request: APIRequestContext): Promise<void> {
  const { api_key: conClave } = (await (await request.get("/api/ia")).json()) as { api_key: boolean };
  if (conClave) return;
  await page.getByRole("region", { name: "Anthropic" }).getByRole("button", { name: "Agregar clave" }).click();
  const dialogo = page.getByRole("dialog", { name: /^Agregar la clave/ });
  await dialogo.getByLabel("Clave de la API de Anthropic").fill("sk-ant-e2e-sin-uso");
  await dialogo.getByRole("button", { name: "Guardar clave" }).click();
  await expect(page.getByRole("region", { name: "Anthropic" }).getByText("Hay una clave lista.")).toBeVisible();
}

test("borrar o editar a mano .preferencias.json con el servidor encendido surte efecto y no se atribuye a una variable del servidor", async ({ page, request }) => {
  if (existsSync(archivo())) rmSync(archivo());
  await page.goto("/#/configuracion/ia");
  await asegurarClave(page, request);
  expect((await request.put("/api/ia", { data: { proveedor: "anthropic", modelo: "claude-haiku-5-5" } })).ok()).toBeTruthy();
  await page.reload();
  await expect(page.getByRole("radio", { name: /^Haiku 5\.5/ })).toBeChecked();
  await expect(page.getByText(/Lo fija el servidor con/)).toHaveCount(0);

  writeFileSync(archivo(), JSON.stringify({ proveedor: "anthropic", modelo: "claude-opus-5-5" }));
  await page.reload();
  await expect(page.getByRole("radio", { name: /^Opus 5\.5/ })).toBeChecked();
  await expect(page.getByText(/Lo fija el servidor con/)).toHaveCount(0);
  expect(((await (await request.get("/api/estado-servidor")).json()) as { modelo: string }).modelo).toBe("claude-opus-5-5");

  rmSync(archivo());
  await page.reload();
  await expect(page.getByRole("radio", { name: /^Sonnet 5\.5/ })).toBeChecked();
  await expect(page.getByText(/Lo fija el servidor con/)).toHaveCount(0);
  const ia = (await (await request.get("/api/ia")).json()) as { modelo: string; origen: Record<string, { fuente: string; variable: string | null }> };
  expect(ia.modelo).toBe("claude-sonnet-5-5");
  expect(ia.origen.modelo).toEqual({ fuente: "defecto", variable: null });
  expect(ia.origen.proveedor).toEqual({ fuente: "defecto", variable: null });
});
