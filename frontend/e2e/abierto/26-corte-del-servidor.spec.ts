import { spawnSync } from "node:child_process";
import { join, resolve } from "node:path";
import type { APIRequestContext, Page } from "@playwright/test";
import { capturar, casosDir, correr, crearCaso, decisionSintetica, expect, idDeCaso, normalizar, test } from "../apoyo";

const matarTrasGuardar = `
import json, os, signal, sys
from pathlib import Path
from langgraph.checkpoint.sqlite import SqliteSaver
from tutela2 import api

caso, cmd, canal = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
original = SqliteSaver.put_writes

def put_writes(self, config, writes, *args, **kwargs):
    resultado = original(self, config, writes, *args, **kwargs)
    if any(c == canal for c, _ in writes):
        os.kill(os.getpid(), signal.SIGKILL)
    return resultado

SqliteSaver.put_writes = put_writes
if cmd == "iniciar":
    api.iniciar(caso)
else:
    api.decidir(caso, json.loads(sys.argv[4]))
`;

function cortarTrasGuardar(id: string, cmd: "iniciar" | "decidir", canal: string, decision: Record<string, unknown> = {}): void {
  const hijo = spawnSync("uv", ["run", "python", "-I", "-c", matarTrasGuardar, join(casosDir(), id), cmd, canal, JSON.stringify(decision)], {
    cwd: resolve(import.meta.dirname, "../../../backend"),
    env: { ...process.env, TUTELA2_PROVEEDOR: "fake", JEV_API_KEY: "" },
    stdio: "pipe",
    timeout: 120_000,
  });
  const muerto = hijo.signal === "SIGKILL" || hijo.status === 128 + 9;
  expect(muerto, `el proceso hijo debía morir con SIGKILL (estado ${hijo.status}): ${hijo.stderr?.toString().slice(-400)}`).toBe(true);
}

async function casoNuevo(page: Page, request: APIRequestContext, nombre: string): Promise<string> {
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  return idDeCaso(request, nombre);
}

async function noEsUnFalloTerminado(page: Page, id: string): Promise<void> {
  await expect(page.getByText("El fallo y los documentos están listos.")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Ver el fallo", exact: true })).toHaveCount(0);

  await page.goto(`/#/segunda/${id}/decision`);
  await expect(page.getByText("La decisión ya fue enviada y el fallo está generado.")).toHaveCount(0);

  await page.goto(`/#/segunda/${id}/fallo`);
  await expect(page.getByText("Aún no hay fallo para este caso")).toBeVisible();
  await expect(page.getByText("Falta el archivo del fallo (.docx)")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Regenerar el fallo" })).toHaveCount(0);
}

test("un servidor que muere justo al guardar las consideraciones deja el caso para continuar, no como fallo generado (#263)", async ({ page, request, vigilante }) => {
  test.setTimeout(180_000);
  vigilante.permitir(404, /\/vista\/fallo$/);
  const id = await casoNuevo(page, request, "Caso sintético: corte tras las consideraciones");
  cortarTrasGuardar(id, "iniciar", "branch:to:verificar_consideraciones");

  const estado = await (await request.get(`/api/casos/${id}/estado`)).json();
  expect(estado.estado).toBe("error");
  expect(estado.resumen.decision).toBeNull();

  await page.goto(`/#/segunda/${id}/proceso`);
  const aviso = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
  await expect(aviso).toContainText("El proceso quedó a medias al terminar las consideraciones. Use «Continuar» para reanudarlo.");
  await expect(aviso.getByRole("button", { name: "Continuar" })).toBeVisible();
  await expect(aviso.getByRole("link", { name: "Volver a documentos" })).toBeVisible();
  await capturar(page, "26-corte-tras-consideraciones-proceso", aviso);
  await noEsUnFalloTerminado(page, id);

  for (const cmd of ["regenerar_fallo", "rehacer_caso"]) {
    const rechazo = await request.post(`/api/casos/${id}/run`, { data: { cmd } });
    expect(rechazo.status()).toBe(409);
    const { detail } = (await rechazo.json()) as { detail: { codigo: string; estado: string; mensaje: string } };
    expect(detail.codigo).toBe("caso_cambiado");
    expect(detail.estado).toBe("error");
    expect(normalizar(detail.mensaje)).toContain("todavía no tiene un fallo generado");
  }

  await page.goto("/#/segunda");
  const tarjeta = page.getByRole("article").filter({ hasText: "Caso sintético: corte tras las consideraciones" });
  await expect(tarjeta).toContainText("Continuar la ejecución");
  await expect(tarjeta).toContainText(/Venció hace \d+ días? hábiles?/);
  await expect(tarjeta).not.toContainText("Ver el fallo");
  await capturar(page, "26-corte-tras-consideraciones-lista", tarjeta);

  await page.goto(`/#/segunda/${id}/proceso`);
  await aviso.getByRole("button", { name: "Continuar" }).click();
  await expect(page.getByRole("link", { name: "Ver el borrador" })).toBeVisible({ timeout: 60_000 });
  expect((await (await request.get(`/api/casos/${id}/estado`)).json()).estado).toBe("esperando_decision");
});

test("un servidor que muere justo al guardar la decisión se continúa hasta el fallo y no regenera uno sin decisión (#263)", async ({ page, request }) => {
  test.setTimeout(180_000);
  const id = await casoNuevo(page, request, "Caso sintético: corte tras la decisión");
  await correr(request, id, { cmd: "iniciar" });
  cortarTrasGuardar(id, "decidir", "decisiones", decisionSintetica());

  await page.goto(`/#/segunda/${id}/proceso`);
  const aviso = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
  await expect(aviso).toContainText("El proceso quedó a medias al terminar la decisión. Use «Continuar» para reanudarlo.");
  await expect(aviso.getByRole("link", { name: "Volver a la decisión" })).toBeVisible();
  await capturar(page, "26-corte-tras-la-decision-proceso", aviso);
  await expect(page.getByText("El fallo y los documentos están listos.")).toHaveCount(0);

  const rechazo = await request.post(`/api/casos/${id}/run`, { data: { cmd: "regenerar_fallo" } });
  expect(rechazo.status()).toBe(409);
  expect((await rechazo.json()).detail.estado).toBe("error");

  await aviso.getByRole("button", { name: "Continuar" }).click();
  await expect(page.getByText("El fallo y los documentos están listos.")).toBeVisible({ timeout: 60_000 });
  const final = await (await request.get(`/api/casos/${id}/estado`)).json();
  expect(final.estado).toBe("terminado");
  expect(final.resumen.decision.accion).toBe("decidir");
});
