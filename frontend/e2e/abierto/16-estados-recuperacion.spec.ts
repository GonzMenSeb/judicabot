import { execFileSync } from "node:child_process";
import { join, resolve } from "node:path";
import type { APIRequestContext, Page } from "@playwright/test";
import { capturar, casosDir, correr, crearCaso, decisionSintetica, expect, idDeCaso, test } from "../apoyo";

const interrumpir = `
import json, sys
from pathlib import Path
from tutela2 import api, llm

class SinRespuesta:
    def estructurado(self, nodo, *args):
        assert nodo == sys.argv[2], nodo
        raise llm.ErrorLLM(f"Fallo sintético en {nodo}.")

caso = Path(sys.argv[1])
llm.cliente_para = lambda cfg: SinRespuesta()
assert not api.decidir(caso, json.loads(sys.argv[3]))["ok"]
assert api.estado(caso)["estado"] == "error"
`;

const CORRECCION = { accion: "rehacer_consideraciones", instruccion: "Aclare la procedibilidad: el a quo declaró improcedente, no negó." };

async function casoRedactado(page: Page, request: APIRequestContext, nombre: string): Promise<string> {
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  return id;
}

function fallarEn(id: string, nodo: string, decision: Record<string, unknown>): void {
  execFileSync("uv", ["run", "python", "-I", "-c", interrumpir, join(casosDir(), id), nodo, JSON.stringify(decision)], {
    cwd: resolve(import.meta.dirname, "../../../backend"),
    env: { ...process.env, TUTELA2_PROVEEDOR: "fake", JEV_API_KEY: "" },
    stdio: "pipe",
  });
}

function vigilarEjecuciones(page: Page): unknown[] {
  const lanzadas: unknown[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/api\/casos\/[^/]+\/(run|continuar|descartar-correccion)$/.test(new URL(r.url()).pathname)) lanzadas.push(r.postDataJSON());
  });
  return lanzadas;
}

test("una corrección que falló se explica en Proceso, Borrador y Decisión sin decir que la decisión está guardada", async ({ page, request }) => {
  const id = await casoRedactado(page, request, "Caso sintético: corrección fallida");
  fallarEn(id, "consideraciones", CORRECCION);
  const lanzadas = vigilarEjecuciones(page);

  await page.goto(`/#/segunda/${id}/proceso`);
  const bloque = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
  await expect(bloque.getByText(/Su corrección no se aplicó: el borrador sigue como estaba antes de pedirla\. .*Fallo sintético en consideraciones\./)).toBeVisible();
  await expect(bloque.getByRole("link", { name: "Volver al borrador" })).toHaveAttribute("href", `#/segunda/${id}/borrador`);
  await expect(bloque.getByRole("link", { name: "Volver a documentos" })).toHaveCount(0);
  await capturar(page, "16-correccion-fallida-proceso", bloque);

  await bloque.getByRole("link", { name: "Volver al borrador" }).click();
  const aviso = page.getByRole("alert").filter({ hasText: "Su última corrección no se pudo aplicar" });
  await expect(aviso).toContainText("Pidió: «Aclare la procedibilidad: el a quo declaró improcedente, no negó.»");
  await expect(aviso).toContainText("Lo que ve es el borrador anterior, sin cambios.");
  await expect(aviso).not.toContainText("ya está guardada");
  await expect(aviso.getByRole("link", { name: "Ir al proceso para continuar" })).toHaveAttribute("href", `#/segunda/${id}/proceso`);
  await expect(page.getByText("Corrección sin aplicar", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Pasar a la decisión" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Pedir correcciones" })).toBeDisabled();
  await capturar(page, "16-correccion-fallida-borrador", aviso);

  await page.goto(`/#/segunda/${id}/decision`);
  await expect(page.getByText(/Su última corrección del borrador no se pudo aplicar, así que todavía no hay una decisión que enviar/)).toBeVisible();
  await expect(page.getByText(/ya está guardada/)).toHaveCount(0);
  await page.getByRole("link", { name: "Ir al proceso para continuar" }).click();
  await expect(page).toHaveURL(new RegExp(`#/segunda/${id}/proceso$`));
  expect(lanzadas).toEqual([]);
});

test("un fallo que quedó a medias tras decidir dice que la decisión está guardada y se continúa a mano", async ({ page, request }) => {
  const id = await casoRedactado(page, request, "Caso sintético: fallo a medias");
  fallarEn(id, "caso_concreto", decisionSintetica());
  const lanzadas = vigilarEjecuciones(page);

  await page.goto(`/#/segunda/${id}/borrador`);
  const aviso = page.getByRole("alert").filter({ hasText: "El fallo quedó a medias" });
  await expect(aviso).toContainText("La decisión ya está guardada.");
  await expect(aviso).toContainText("Fallo sintético en caso_concreto.");
  await expect(page.getByText("Fallo sin terminar", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Pasar a la decisión" })).toHaveCount(0);
  await capturar(page, "16-fallo-a-medias-borrador", aviso);

  await page.goto(`/#/segunda/${id}/decision`);
  await expect(page.getByText("La decisión ya está guardada: no hace falta enviarla otra vez.")).toBeVisible();
  await expect(page.getByText(/no se pudo aplicar/)).toHaveCount(0);
  expect(lanzadas).toEqual([]);

  await page.goto(`/#/segunda/${id}/proceso`);
  const bloque = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
  await expect(bloque.getByRole("link", { name: "Volver a la decisión" })).toBeVisible();
  await expect(bloque).not.toContainText("Su corrección no se aplicó");
  expect(lanzadas).toEqual([]);

  await bloque.getByRole("button", { name: "Continuar", exact: true }).click();
  await expect(page.getByRole("link", { name: "Ver el fallo" })).toBeVisible();
  expect(lanzadas).toEqual([{ cmd: "continuar" }]);
  expect((await (await request.get(`/api/casos/${id}/estado`)).json()).estado).toBe("terminado");
});

test("si el servidor ya no tiene la ejecución que se seguía, Proceso lo dice y deja Continuar a mano", async ({ page, request, vigilante }) => {
  vigilante.permitir(404, /\/api\/jobs\/job-fantasma/);
  const id = await casoRedactado(page, request, "Caso sintético: ejecución perdida");
  fallarEn(id, "caso_concreto", decisionSintetica());
  const lanzadas = vigilarEjecuciones(page);

  let estados = 0;
  await page.route(`**/api/casos/${id}/estado`, async (ruta) => {
    estados += 1;
    if (estados > 1) return ruta.continue();
    const real = await (await ruta.fetch()).json();
    await ruta.fulfill({ json: { ...real, estado: "corriendo", ok: false, error: null, job_activo: "job-fantasma" } });
  });
  let consultas = 0;
  await page.route("**/api/jobs/job-fantasma", async (ruta) => {
    consultas += 1;
    if (consultas === 1) return ruta.fulfill({ json: { id: "job-fantasma", caso: id, cmd: "iniciar", estado: "corriendo", error: null, log: [] } });
    return ruta.fulfill({ status: 404, json: { detail: "Job no encontrado." } });
  });
  await page.route("**/api/jobs/job-fantasma/eventos*", (ruta) => ruta.abort("aborted"));

  await page.goto(`/#/segunda/${id}/proceso`);
  const bloque = page.getByRole("alert").filter({ hasText: "La ejecución se interrumpió" });
  await expect(bloque).toContainText("El servidor ya no tiene esta ejecución: se reinició o la perdió.");
  await expect(bloque).toContainText("El proceso quedó a medias en el caso concreto.");
  await expect(page.getByText("Reconectando…")).toHaveCount(0);
  await expect(page.getByText("Sin conexión con el servidor")).toHaveCount(0);
  await expect(bloque.getByRole("button", { name: "Continuar", exact: true })).toBeEnabled();
  await capturar(page, "16-ejecucion-perdida", bloque);
  expect(lanzadas).toEqual([]);
  expect(consultas).toBeGreaterThanOrEqual(2);
});

test("si el servidor ya no tiene la lectura del expediente, Documentos no la da por terminada", async ({ page, request, vigilante }) => {
  vigilante.permitir(404, /\/api\/jobs\/lectura-fantasma/);
  const id = await casoRedactado(page, request, "Caso sintético: lectura perdida");
  const lanzadas = vigilarEjecuciones(page);

  let estados = 0;
  await page.route(`**/api/casos/${id}/estado`, async (ruta) => {
    estados += 1;
    if (estados > 1) return ruta.continue();
    const real = await (await ruta.fetch()).json();
    await ruta.fulfill({ json: { ...real, job_activo: "lectura-fantasma" } });
  });
  let consultas = 0;
  await page.route("**/api/jobs/lectura-fantasma", (ruta) => {
    consultas += 1;
    if (consultas === 1) return ruta.fulfill({ json: { id: "lectura-fantasma", caso: id, cmd: "nuevo", estado: "corriendo", error: null, log: [] } });
    return ruta.fulfill({ status: 404, json: { detail: "Job no encontrado." } });
  });
  await page.route("**/api/jobs/lectura-fantasma/eventos*", (ruta) => ruta.abort("aborted"));

  await page.goto(`/#/segunda/${id}/documentos`);
  await page.reload();
  const alerta = page.getByRole("status").filter({ hasText: "No se pudo confirmar la lectura del expediente" });
  await expect(alerta).toContainText("el servidor ya no tiene ese trabajo");
  await expect(page.getByText("Expediente leído.")).toHaveCount(0);
  await expect(page.getByText("Reconectando…")).toHaveCount(0);
  await capturar(page, "16-lectura-perdida", alerta);
  expect(lanzadas).toEqual([]);
  expect(consultas).toBeGreaterThanOrEqual(2);
});
