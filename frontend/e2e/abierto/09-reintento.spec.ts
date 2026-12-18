import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { casosDir, correr, crearCaso, decisionSintetica, expect, idDeCaso, test } from "../apoyo";

const fallarCasoConcreto = `
import json, sys
from pathlib import Path
from tutela2 import api, fallos, llm

class SinRespuesta:
    def estructurado(self, nodo, *args):
        assert nodo == "caso_concreto", nodo
        raise llm.ErrorLLM("Se interrumpió la lectura de la respuesta de prueba.")

caso = Path(sys.argv[1])
llm.cliente_para = lambda cfg: SinRespuesta()
assert api.decidir(caso, json.loads(sys.argv[2]))["estado"] == "error"
for _ in range(2):
    assert api.continuar(caso)["estado"] == "error"
assert len(fallos.leer(caso)) == 3
assert api.estado(caso)["tope_intentos"] is True
`;

test("Proceso confirma el costo y reanuda el mismo caso con tope tras recargar", async ({ page, request }) => {
  const nombre = "Caso sintético: reintento de redacción";
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const apiCaso = `/api/casos/${id}`;
  await correr(request, id, { cmd: "iniciar" });

  const carpeta = join(casosDir(), id);
  const archivoDecision = join(carpeta, "decision.json");
  const archivoPrevio = join(carpeta, "salidas", "trabajo", "previo.docx");
  const borrador = readFileSync(archivoPrevio);
  execFileSync("uv", ["run", "python", "-I", "-c", fallarCasoConcreto, carpeta, JSON.stringify(decisionSintetica())], {
    cwd: resolve(import.meta.dirname, "../../../backend"),
    env: { ...process.env, TUTELA2_PROVEEDOR: "fake", JEV_API_KEY: "" },
    stdio: "pipe",
  });
  const decision = readFileSync(archivoDecision);
  const bloqueado = await request.post(`${apiCaso}/run`, { data: { cmd: "continuar" } });
  expect(bloqueado.ok()).toBeTruthy();
  const { job_id } = await bloqueado.json();
  await expect.poll(async () => (await (await request.get(`/api/jobs/${job_id}`)).json()).resultado?.tope_intentos).toBe(true);
  const bitacora = readFileSync(join(carpeta, "fallos_ia.jsonl"));
  expect(bitacora.toString().trim().split("\n")).toHaveLength(3);
  expect(readFileSync(archivoPrevio)).toEqual(borrador);

  const peticiones: unknown[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && new URL(r.url()).pathname === `${apiCaso}/run`) peticiones.push(r.postDataJSON());
  });
  const reintentar = page.getByRole("button", { name: "Reintentar de todos modos" });
  await page.goto(`/#/segunda/${id}/proceso`);
  await expect(reintentar).toBeVisible();
  await page.reload();
  await reintentar.click();
  const confirmacion = page.getByRole("dialog", { name: "¿Reintentar de todos modos?" });
  await expect(confirmacion.getByText(/puede volver a\s+cobrarse/)).toBeVisible();
  await confirmacion.getByRole("button", { name: "Cancelar" }).click();
  await expect(confirmacion).toBeHidden();
  expect(peticiones).toEqual([]);
  expect(readFileSync(join(carpeta, "fallos_ia.jsonl"))).toEqual(bitacora);

  await reintentar.click();
  await confirmacion.getByRole("button", { name: "Reintentar", exact: true }).click();
  await expect(page.getByRole("link", { name: "Ver el fallo" })).toHaveAttribute("href", `#/segunda/${id}/fallo`);
  expect(peticiones).toEqual([{ cmd: "continuar", forzar: true }]);
  expect(readFileSync(archivoDecision)).toEqual(decision);
  expect(readFileSync(archivoPrevio)).toEqual(borrador);
  const final = await (await request.get(`${apiCaso}/estado`)).json();
  expect(final).toMatchObject({ estado: "terminado", tope_intentos: false });
  expect(final.resumen.bitacora.map((llamada: { nodo: string }) => llamada.nodo)).toEqual([
    "apertura", "apoderados", "consideraciones", "caso_concreto",
  ]);
});
