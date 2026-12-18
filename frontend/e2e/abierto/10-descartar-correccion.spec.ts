import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { capturar, casosDir, correr, crearCaso, decisionSintetica, expect, idDeCaso, test } from "../apoyo";

const fallarCorreccion = `
import sys
from pathlib import Path
from tutela2 import api, llm

class SinRespuesta:
    def estructurado(self, nodo, *args):
        assert nodo == "consideraciones", nodo
        raise llm.ErrorLLM("La corrección sintética no recibió respuesta.")

caso = Path(sys.argv[1])
llm.cliente_para = lambda cfg: SinRespuesta()
assert not api.decidir(caso, {"accion": "rehacer_consideraciones", "instruccion": "Aclare la procedibilidad."})["ok"]
for _ in range(2):
    assert not api.continuar(caso)["ok"]
assert api.estado(caso)["tope_intentos"]
`;

test("Proceso permite descartar la corrección sin clave y decidir sobre el mismo borrador editado", async ({ page, request }) => {
  const nombre = "Caso sintético: descartar corrección";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const apiCaso = `/api/casos/${id}`;
  await correr(request, id, { cmd: "iniciar" });
  const antes = await (await request.get(`${apiCaso}/estado`)).json();
  const original = antes.resumen.apertura.antecedentes_hechos.split("\n\n")[0];
  const texto = "Este párrafo conserva la edición de la persona.";
  const edicion = await request.put(`${apiCaso}/ediciones/apertura.antecedentes_hechos`, { data: { parrafo: 0, original, texto } });
  expect(edicion.ok()).toBeTruthy();

  const carpeta = join(casosDir(), id);
  const archivoPrevio = join(carpeta, "salidas", "trabajo", "previo.docx");
  const archivoFallos = join(carpeta, "fallos_ia.jsonl");
  const previo = readFileSync(archivoPrevio);
  execFileSync("uv", ["run", "python", "-I", "-c", fallarCorreccion, carpeta], {
    cwd: resolve(import.meta.dirname, "../../../backend"),
    env: { ...process.env, TUTELA2_PROVEEDOR: "fake", JEV_API_KEY: "" },
  });
  const fallos = readFileSync(archivoFallos);
  const peticiones: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") peticiones.push(new URL(r.url()).pathname);
  });
  await page.goto(`/#/segunda/${id}/proceso`);
  await expect(page.getByRole("button", { name: "Reintentar de todos modos" })).toBeVisible();
  await page.reload();
  const descartar = page.getByRole("button", { name: "Descartar la corrección y volver al borrador anterior" });
  await descartar.click();
  const confirmacion = page.getByRole("dialog", { name: "¿Descartar la corrección fallida?" });
  await expect(confirmacion.getByText(/no se hará otra llamada a la IA/)).toBeVisible();
  await capturar(page, "10-descartar-correccion", confirmacion);
  await confirmacion.getByRole("button", { name: "Cancelar" }).click();
  await expect(confirmacion).toBeHidden();
  expect(peticiones).toEqual([]);
  expect(existsSync(join(carpeta, "decision.json"))).toBeTruthy();

  await descartar.click();
  await confirmacion.getByRole("button", { name: "Descartar la corrección", exact: true }).click();
  await expect(page.getByRole("link", { name: "Ver el borrador" })).toBeVisible();
  expect(peticiones).toEqual([`${apiCaso}/descartar-correccion`]);
  expect(existsSync(join(carpeta, "decision.json"))).toBeFalsy();
  expect(readFileSync(archivoPrevio)).toEqual(previo);
  expect(readFileSync(archivoFallos)).toEqual(fallos);
  const restaurado = await (await request.get(`${apiCaso}/estado`)).json();
  expect(restaurado).toMatchObject({
    estado: "esperando_decision", tope_intentos: false,
    resumen: { decision: null, citas: antes.resumen.citas, bitacora: antes.resumen.bitacora },
  });
  await page.getByRole("link", { name: "Ver el borrador" }).click();
  await expect(page.getByText(texto, { exact: true })).toBeVisible();
  await correr(request, id, { cmd: "decidir", decision: decisionSintetica() });
  expect((await (await request.get(`${apiCaso}/estado`)).json()).estado).toBe("terminado");
});
