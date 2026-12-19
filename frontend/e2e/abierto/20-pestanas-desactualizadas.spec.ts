import { execFileSync } from "node:child_process";
import { rmSync } from "node:fs";
import { join, resolve } from "node:path";
import type { APIRequestContext, Page } from "@playwright/test";
import { capturar, casosDir, correr, crearCaso, decisionSintetica, expect, idDeCaso, test } from "../apoyo";

const interrumpir = `
import json, sys
from pathlib import Path
from tutela2 import api, llm

class SinRespuesta:
    def estructurado(self, nodo, *args):
        raise llm.ErrorLLM(f"Fallo sintético en {nodo}.")

caso = Path(sys.argv[1])
llm.cliente_para = lambda cfg: SinRespuesta()
assert not api.decidir(caso, json.loads(sys.argv[2]))["ok"]
assert api.estado(caso)["estado"] == "error"
`;

function decidirYFallar(id: string, decision: Record<string, unknown>): void {
  execFileSync("uv", ["run", "python", "-I", "-c", interrumpir, join(casosDir(), id), JSON.stringify(decision)], {
    cwd: resolve(import.meta.dirname, "../../../backend"),
    env: { ...process.env, TUTELA2_PROVEEDOR: "fake", JEV_API_KEY: "" },
    stdio: "pipe",
  });
}

async function casoEnDocumentos(page: Page, request: APIRequestContext, nombre: string): Promise<string> {
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
  await crearCaso(page, nombre);
  return idDeCaso(request, nombre);
}

async function casoRedactado(page: Page, request: APIRequestContext, nombre: string): Promise<string> {
  const id = await casoEnDocumentos(page, request, nombre);
  await correr(request, id, { cmd: "iniciar" });
  return id;
}

const eje = (p: Page) => p.getByRole("textbox", { name: "Por qué, en pocas líneas" });

async function llenarDecision(page: Page, id: string): Promise<void> {
  await page.goto(`/#/segunda/${id}/borrador`);
  await page.getByRole("link", { name: "Pasar a la decisión" }).click();
  await page.getByText("Confirmar", { exact: true }).click();
  await eje(page).fill("Se confirma por las razones que se comprobaron en el expediente sintético.");
  await page.getByLabel("Disposición del reparo R1").selectOption("REFORMULA");
}

async function enviarDecision(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Enviar decisión y redactar" }).click();
  await page.getByRole("button", { name: "Enviar decisión", exact: true }).click();
}

async function versionDelBorrador(request: APIRequestContext, id: string): Promise<Record<string, string>> {
  const { payload } = (await (await request.get(`/api/casos/${id}/estado`)).json()) as { payload: Record<string, string> };
  return { previo_sha256: payload.previo_sha256 ?? "", punto_decision: payload.punto_decision ?? "" };
}

test("Documentos: «Iniciar redacción» de una pestaña vieja dice que el caso ya cambió y no abre un Proceso que falla", async ({ page, request, vigilante }) => {
  vigilante.permitir(409, /\/run$/);
  const id = await casoEnDocumentos(page, request, "Caso sintético: iniciar desde una pestaña vieja");
  await correr(request, id, { cmd: "iniciar" });

  await page.getByRole("button", { name: "Iniciar redacción" }).click();
  const aviso = page.locator(".docs-accion");
  await expect(aviso).toContainText("El caso ya cambió: la redacción ya se inició y terminó, y el borrador espera la decisión. No se inició otra redacción.");
  await expect(aviso.getByRole("link", { name: "Ver el borrador" }).first()).toHaveAttribute("href", `#/segunda/${id}/borrador`);
  await expect(page).toHaveURL(new RegExp(`#/segunda/${id}/documentos$`));
  await expect(page.getByText("La ejecución se detuvo")).toHaveCount(0);
  await expect(page.getByText("Ya hay una ejecución en curso")).toHaveCount(0);
  expect((await (await request.get(`/api/casos/${id}/estado`)).json()).job_activo).toBeNull();
  await capturar(page, "18-iniciar-pestana-vieja", aviso);
});

test("Decisión: si otra pestaña ya envió la decisión y el fallo está listo, dice que la suya no se aplicó y lleva al fallo", async ({ page, request, vigilante }) => {
  vigilante.permitir(409, /\/run$/);
  const id = await casoRedactado(page, request, "Caso sintético: decisión de otra pestaña");
  await llenarDecision(page, id);
  await correr(request, id, { cmd: "decidir", decision: { ...decisionSintetica(), ...(await versionDelBorrador(request, id)) } });
  expect((await (await request.get(`/api/casos/${id}/estado`)).json()).estado).toBe("terminado");

  await enviarDecision(page);
  const aviso = page.getByRole("alert").filter({ hasText: "El caso ya cambió" });
  await expect(aviso).toContainText("El caso ya cambió: la decisión ya fue enviada y el fallo ya está generado. La suya no se aplicó.");
  await expect(aviso.getByRole("link", { name: "Ver el fallo" })).toHaveAttribute("href", `#/segunda/${id}/fallo`);
  await expect(page.getByText(/El borrador cambió/)).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Revisar el borrador actual" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Enviar decisión y redactar" })).toBeDisabled();
  await expect(eje(page)).toHaveValue(/expediente sintético/);
  await expect(page.getByText(/estado: terminado/)).toHaveCount(0);
  await capturar(page, "18-decision-otra-pestana-terminado", aviso);
});

test("Decisión: si la decisión de otra pestaña quedó a medias, manda a continuar desde Proceso sin términos internos", async ({ page, request, vigilante }) => {
  vigilante.permitir(409, /\/run$/);
  const id = await casoRedactado(page, request, "Caso sintético: decisión de otra pestaña a medias");
  await llenarDecision(page, id);
  decidirYFallar(id, decisionSintetica());

  await enviarDecision(page);
  const aviso = page.getByRole("alert").filter({ hasText: "El caso ya cambió" });
  await expect(aviso).toContainText("la decisión ya fue enviada y la generación del fallo quedó a medias. La suya no se aplicó; continúela desde Proceso con «Continuar».");
  await expect(aviso).not.toContainText("estado:");
  await expect(aviso).not.toContainText("pestaña Ejecutar");
  await expect(aviso.getByRole("link", { name: "Ir al proceso para continuar" })).toHaveAttribute("href", `#/segunda/${id}/proceso`);
  expect((await (await request.get(`/api/casos/${id}/estado`)).json()).job_activo).toBeNull();
  await capturar(page, "18-decision-otra-pestana-a-medias", aviso);
});

test("Borrador: sin vista previa, dice la verdad y la regenera sin llamar al modelo; la decisión sigue ligada al mismo borrador", async ({ page, request, vigilante }) => {
  vigilante.permitir(404, /\/vista\/borrador$/);
  const id = await casoRedactado(page, request, "Caso sintético: sin vista previa");
  const antes = await versionDelBorrador(request, id);
  rmSync(join(casosDir(), id, "salidas", "trabajo", "previo.vista.json"));
  expect((await request.get(`/api/casos/${id}/vista/borrador`)).status()).toBe(404);

  await page.goto(`/#/segunda/${id}/borrador`);
  const vacio = page.locator(".vacio");
  await expect(vacio).toContainText("La vista previa del borrador no está disponible");
  await expect(vacio).toContainText("El borrador existe, pero no tiene vista previa");
  await expect(page.getByText("El borrador aún no está listo")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Volver a documentos" })).toHaveCount(0);
  await capturar(page, "18-borrador-sin-vista", vacio);

  await page.getByRole("button", { name: "Generar de nuevo la vista previa" }).click();
  await expect(page.getByRole("article", { name: /Borrador del fallo/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Pedir correcciones" })).toBeEnabled();
  await expect(page.getByRole("link", { name: "Pasar a la decisión" })).toHaveAttribute("href", new RegExp(`/decision\\?previo=${antes.previo_sha256}$`));
  expect(await versionDelBorrador(request, id)).toEqual(antes);
  expect((await request.get(`/api/casos/${id}/vista/borrador`)).status()).toBe(200);
});

test("Proceso: tras un segundo fallo, mientras se lee el estado no ofrece volver a ningún lado y después vuelve a la decisión", async ({ page, request }) => {
  const id = await casoRedactado(page, request, "Caso sintético: segundo fallo");
  decidirYFallar(id, decisionSintetica());
  await page.goto(`/#/segunda/${id}/proceso`);
  const bloque = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
  await expect(bloque.getByRole("link", { name: "Volver a la decisión" })).toBeVisible();

  let retener = true;
  await page.route(`**/api/casos/${id}/estado`, async (ruta) => {
    if (retener) await new Promise((ok) => setTimeout(ok, 1500));
    await ruta.continue();
  });
  await page.route(`**/api/casos/${id}/run`, (ruta) => ruta.fulfill({ json: { job_id: "job-que-falla" } }));
  await page.route("**/api/jobs/job-que-falla", (ruta) =>
    ruta.fulfill({ json: { id: "job-que-falla", caso: id, cmd: "continuar", estado: "corriendo", error: null, log: [] } }),
  );
  await page.route("**/api/jobs/job-que-falla/eventos*", (ruta) =>
    ruta.fulfill({
      contentType: "text/event-stream",
      body: 'event: fin\ndata: {"estado":"error","error":"Fallo sintético otra vez."}\n\n',
    }),
  );
  await bloque.getByRole("button", { name: "Continuar", exact: true }).click();
  await expect(page.getByText("Comprobando el estado del caso…")).toBeVisible();
  await expect(page.getByRole("link", { name: /^Volver a/ })).toHaveCount(0);

  retener = false;
  const segundo = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
  await expect(segundo.getByRole("link", { name: "Volver a la decisión" })).toHaveAttribute("href", `#/segunda/${id}/decision`);
  await expect(segundo.getByRole("link", { name: "Volver a documentos" })).toHaveCount(0);
});

test("Formato: lo que guardó otra pestaña no se pisa en silencio; se conserva lo suyo y se avisa", async ({ page, context, request, vigilante }) => {
  vigilante.permitir(409, /\/api\/formato$/);
  const original = (await (await request.get("/api/formato")).json()) as { valores: Record<string, unknown>; plantilla_gen: string };
  const otra = await context.newPage();
  try {
    await page.goto("/#/configuracion/formato");
    await otra.goto("/#/configuracion/formato");
    const juezEn = (p: Page) => p.getByRole("textbox", { name: "Nombre del juez", exact: true });
    const ciudadEn = (p: Page) => p.getByRole("textbox", { name: "Ciudad", exact: true });
    await expect(juezEn(page)).toHaveValue(String(original.valores["juez"]));
    await expect(juezEn(otra)).toHaveValue(String(original.valores["juez"]));

    await juezEn(otra).fill("JUEZ NUEVO DESDE LA OTRA PESTAÑA");
    await otra.getByRole("button", { name: "Guardar formato" }).click();
    await expect(otra.getByRole("region", { name: "Cambios sin guardar" })).toBeHidden();

    await ciudadEn(page).fill("Pereira");
    await page.getByRole("button", { name: "Guardar formato" }).click();
    const aviso = page.locator(".aviso", { hasText: "El formato cambió desde otra pestaña" });
    await expect(aviso).toContainText("Sus cambios no se guardaron para no reemplazar los de esa persona.");
    await expect(aviso).toContainText("con sus cambios encima");
    await expect(juezEn(page)).toHaveValue("JUEZ NUEVO DESDE LA OTRA PESTAÑA");
    await expect(ciudadEn(page)).toHaveValue("Pereira");
    await expect(page.getByRole("region", { name: "Cambios sin guardar" })).toBeVisible();
    const sinTocar = (await (await request.get("/api/formato")).json()) as { valores: { ciudad: string; juez: string } };
    expect(sinTocar.valores).toMatchObject({ ciudad: original.valores["ciudad"], juez: "JUEZ NUEVO DESDE LA OTRA PESTAÑA" });
    await capturar(page, "18-formato-otra-pestana", aviso);

    await page.getByRole("button", { name: "Guardar formato" }).click();
    await expect(page.getByRole("region", { name: "Cambios sin guardar" })).toBeHidden();
    const final = (await (await request.get("/api/formato")).json()) as { valores: { ciudad: string; juez: string } };
    expect(final.valores).toMatchObject({ ciudad: "Pereira", juez: "JUEZ NUEVO DESDE LA OTRA PESTAÑA" });
  } finally {
    await otra.close();
    expect((await request.put("/api/formato", { data: { valores: original.valores, plantilla_gen: original.plantilla_gen } })).ok()).toBeTruthy();
  }
});
