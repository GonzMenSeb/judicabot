import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { capturar, casosDir, correr, crearCaso, expect, idDeCaso, test } from "../apoyo";

const proponerPasaje = `
import sys
from pathlib import Path
from tutela2 import api, config as cfgmod, graph
from tutela2.models import CitaVerificada

caso = Path(sys.argv[1])
cfg = cfgmod.cargar(caso)
with api._grafo(caso, cfg) as (g, hilo):
    valores = {**g.get_state(hilo).values, "caso_dir": str(caso)}
    citas = [CitaVerificada.model_validate(c) for c in valores["citas"]]
    cv = next(c for c in citas if c.estado == "alerta") if any(c.estado == "alerta" for c in citas) else citas[0]
    cv.estado, cv.resolucion, cv.cobertura = "alerta", "sistema_a_revisar", 0.6
    cv.motivos = ["Pasaje propuesto por el sistema: trata la regla, pero no se acerca lo bastante para contarlo."]
    cambios = graph.cambios_por_confirmacion(valores, cfg, citas)
    g.update_state(hilo, cambios, as_node="verificar_consideraciones")
    g.invoke(None, hilo, durability="sync")
    api._leer_estado(g, hilo, cfg, caso, regenerar_previo=True)
    print(cv.id)
`;

const proponer = (id: string): string =>
  execFileSync("uv", ["run", "python", "-I", "-c", proponerPasaje, join(casosDir(), id)], {
    cwd: resolve(import.meta.dirname, "../../../backend"),
    env: { ...process.env, TUTELA2_PROVEEDOR: "fake", JEV_API_KEY: "" },
    encoding: "utf-8",
    stdio: ["ignore", "pipe", "pipe"],
  })
    .trim()
    .split("\n")
    .pop() as string;

test("Borrador: el juez confirma el pasaje que el sistema propuso «para revisar», queda marcada como confirmada y puede quitarla; «Revisado» no confirma nada", async ({ page, request }) => {
  test.setTimeout(180_000);
  const nombre = "Caso sintético: confirmar un pasaje";
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  const cita = proponer(id);
  const archivo = join(casosDir(), id, "citas_confirmadas.json");
  const vista = async () => ((await (await request.get(`/api/casos/${id}/vista/borrador`)).json()) as { citas: { id: string; estado: string; confirmable?: boolean; confirmada?: boolean }[] }).citas.find((c) => c.id === cita)!;
  expect(await vista()).toMatchObject({ estado: "revisar", confirmable: true });

  await page.goto(`/#/segunda/${id}/borrador`);
  const panel = page.locator("#bor-panel");
  const marca = page.locator(`[data-cita="${cita}"]`).first();
  await expect(marca).toBeVisible();

  const revisado = panel.getByRole("button", { name: /^Revisado: / }).first();
  await revisado.click();
  await expect(revisado).toHaveAttribute("aria-pressed", "true");
  expect(await vista()).toMatchObject({ estado: "revisar", confirmable: true });
  expect(existsSync(archivo)).toBe(false);

  await marca.click();
  const detalle = page.locator("#bor-detalle");
  await expect(detalle.getByText("Con alerta")).toBeVisible();
  await expect(detalle.getByText(/no se acerca lo bastante a la regla como para contarlo/)).toBeVisible();
  await capturar(page, "28-confirmacion-pasaje-propuesto", detalle);

  await detalle.getByRole("button", { name: "Confirmar que respalda la regla" }).click();
  await expect(detalle.getByRole("button", { name: "Quitar la confirmación" })).toBeVisible();
  await expect(detalle.getByText("Confirmada por el juez", { exact: true })).toBeVisible();
  await expect(detalle.getByText("Verificada", { exact: true })).toHaveCount(0);
  await expect(detalle.getByText(/^Usted confirmó este pasaje/)).toBeVisible();
  await expect(detalle.getByText(/^Confirmada por el juez: el juez confirmó el .*sigue marcada como pasaje elegido por el sistema/)).toBeVisible();
  expect(await vista()).toMatchObject({ estado: "verificada", confirmada: true });
  expect(existsSync(archivo)).toBe(true);
  await capturar(page, "28-confirmacion-pasaje-confirmado", detalle);

  await page.reload();
  await page.locator(`[data-cita="${cita}"]`).first().click();
  await expect(page.locator("#bor-detalle").getByRole("button", { name: "Quitar la confirmación" })).toBeVisible();

  await page.locator("#bor-detalle").getByRole("button", { name: "Quitar la confirmación" }).click();
  await expect(page.locator("#bor-detalle").getByRole("button", { name: "Confirmar que respalda la regla" })).toBeVisible();
  await expect(page.locator("#bor-detalle").getByText("Con alerta")).toBeVisible();
  expect(await vista()).toMatchObject({ estado: "revisar", confirmable: true });
  expect(existsSync(archivo)).toBe(false);
});
