import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import type { APIRequestContext, Page } from "@playwright/test";
import { capturar, casosDir, copiarInsumos, crearCaso, elegirCarpeta, expect, idDeCaso, test } from "../apoyo";

async function sinToasts(page: Page): Promise<void> {
  const cerrar = page.locator(".toast").getByRole("button", { name: "Cerrar aviso" });
  while ((await cerrar.count()) > 0) await cerrar.first().click();
  await expect(page.locator(".toast")).toHaveCount(0);
}

async function capturarVentana(page: Page, nombre: string): Promise<void> {
  await sinToasts(page);
  for (const [ancho, alto] of [
    [1440, 900],
    [390, 844],
  ] as const) {
    await page.setViewportSize({ width: ancho, height: alto });
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: join(import.meta.dirname, "..", "capturas", `${nombre}-${ancho}.png`) });
    if (ancho === 390) expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${nombre}: desborde horizontal a 390 px`).toBeLessThanOrEqual(1);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

const HAIKU = "claude-haiku-5-5";
const preferencias = () => join(casosDir(), ".preferencias.json");

let guardadas: Buffer | null = null;

test.beforeEach(async ({ request }) => {
  guardadas = existsSync(preferencias()) ? readFileSync(preferencias()) : null;
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
});

test.afterEach(async ({ request }) => {
  if (guardadas === null) rmSync(preferencias(), { force: true });
  else writeFileSync(preferencias(), guardadas);
  await request.get("/api/ia");
});

async function guardarEsfuerzo(request: APIRequestContext, modelo: string, effort: string): Promise<void> {
  expect((await request.put("/api/ia", { data: { modelo, effort } })).ok()).toBeTruthy();
}

const leerIa = async (request: APIRequestContext) => (await (await request.get("/api/ia")).json()) as { modelo: string; effort: string };

test("ia: elegir Haiku con xhigh avisa junto al esfuerzo, ofrece high y no guarda nada hasta pulsar Guardar", async ({ page, request }) => {
  await guardarEsfuerzo(request, "claude-sonnet-5-5", "xhigh");
  await page.goto("/#/ia");
  const panel = page.getByRole("dialog", { name: "Configuración" });
  const esfuerzo = panel.getByRole("combobox", { name: "Esfuerzo de razonamiento" });
  await expect(esfuerzo).toHaveValue("xhigh");
  await expect(panel.locator(".ia-riesgo")).toHaveCount(0);

  await panel.getByRole("region", { name: "Modelo de Anthropic" }).locator("label", { hasText: "Haiku 5.5" }).click();
  const aviso = panel.locator(".ia-riesgo");
  await expect(aviso).toContainText("Con Haiku 5.5 y esfuerzo xhigh, la redacción de un expediente grande puede agotar el tope de salida");
  await expect(aviso.getByRole("button", { name: "Usar high" })).toBeVisible();
  await capturar(page, "27-ia-aviso-esfuerzo", panel.locator(".ia-razonamiento"));
  expect(await leerIa(request)).toMatchObject({ modelo: "claude-sonnet-5-5", effort: "xhigh" });

  await aviso.getByRole("button", { name: "Usar high" }).click();
  await expect(esfuerzo).toHaveValue("high");
  await expect(esfuerzo).toBeFocused();
  await expect(panel.locator(".ia-riesgo")).toContainText("deja poco margen bajo el tope de salida");
  expect(await leerIa(request)).toMatchObject({ modelo: "claude-sonnet-5-5", effort: "xhigh" });

  await panel.getByRole("button", { name: "Usar medium" }).click();
  await expect(panel.locator(".ia-riesgo")).toHaveCount(0);
  await panel.getByRole("button", { name: "Guardar cambios" }).click();
  await expect.poll(() => leerIa(request)).toMatchObject({ modelo: HAIKU, effort: "medium" });
});

test("ia: lo ya guardado con Haiku y xhigh se avisa al abrir y no se cambia solo", async ({ page, request }) => {
  await guardarEsfuerzo(request, HAIKU, "xhigh");
  await page.goto("/#/ia");
  const panel = page.getByRole("dialog", { name: "Configuración" });
  await expect(panel.locator(".ia-riesgo")).toContainText("puede agotar el tope de salida");
  await expect(panel.getByRole("combobox", { name: "Esfuerzo de razonamiento" })).toHaveValue("xhigh");
  expect(await leerIa(request)).toMatchObject({ modelo: HAIKU, effort: "xhigh" });
});

const TEXTO_DEL_MEMORIAL = "Memorial de la entidad vinculada. Se oponen a las pretensiones por los motivos que se exponen a continuación. ".repeat(20);

test("Documentos: un expediente grande con Haiku y xhigh avisa en la barra, un clic baja a high y el caso se puede iniciar", async ({ page, request }) => {
  test.setTimeout(120_000);
  await guardarEsfuerzo(request, HAIKU, "xhigh");
  const nombre = "Expediente sintético grande con Haiku";
  const carpeta = copiarInsumos("esfuerzo-expediente-grande");
  for (let i = 0; i < 14; i++) writeFileSync(join(carpeta, "C01Principal", `${String(100 + i)}Memorial.txt`), `Memorial número ${i + 1}. ${TEXTO_DEL_MEMORIAL}`);
  await page.goto("/#/segunda");
  await elegirCarpeta(page, carpeta);
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await page.getByRole("button", { name: "Crear caso y revisar documentos" }).click();
  await expect(async () => {
    const otro = page.getByRole("button", { name: "Crear otro caso de todos modos" });
    if (await otro.isVisible()) await otro.click();
    expect(page.url()).toMatch(/\/documentos$/);
  }).toPass({ timeout: 30_000 });
  const id = await idDeCaso(request, nombre);

  const barra = page.locator(".docs-accion");
  const aviso = barra.locator(".docs-accion-riesgo");
  await expect(aviso).toContainText(/Este expediente es grande \(\d+ documentos\)\. Con Haiku 5\.5 y esfuerzo xhigh, la apertura puede agotar el tope de salida \(64\.000 tokens\)/);
  await expect(aviso).toHaveAttribute("data-nivel", "alto");
  const estimado = ((await (await request.get(`/api/casos/${id}/estado`)).json()) as { resumen: { riesgo_salida: { documentos: number; caracteres: number } } }).resumen.riesgo_salida;
  expect(estimado.documentos).toBeGreaterThanOrEqual(20);
  await expect(barra.getByRole("button", { name: "Iniciar redacción" })).toBeEnabled();
  await capturarVentana(page, "27-documentos-aviso-esfuerzo");

  await barra.getByRole("button", { name: "Usar esfuerzo high" }).click();
  await expect(page.locator(".toast").filter({ hasText: "Esfuerzo de razonamiento: high." })).toBeVisible();
  await expect.poll(() => leerIa(request)).toMatchObject({ modelo: HAIKU, effort: "high" });
  await expect(aviso).toHaveAttribute("data-nivel", "poco_margen");
  await expect(aviso).toContainText("la apertura deja poco margen bajo el tope de salida");
  await expect(barra.getByRole("button", { name: "Usar esfuerzo medium" })).toBeVisible();

  await barra.getByRole("button", { name: "Iniciar redacción" }).click();
  await page.waitForURL(/\/proceso$/);
  await expect(page.getByRole("link", { name: "Ver el borrador" })).toBeVisible({ timeout: 60_000 });
});

const CORTAR_EN_CONSIDERACIONES = `
import sys
from pathlib import Path
from tutela2 import api, llm

class Corta:
    real = llm.FakeClient()

    def estructurado(self, nodo, system, user, schema, cfg):
        if nodo == "consideraciones":
            raise llm._error("tokens", cfg, nodo, detalle="La respuesta se cortó por el límite de tokens (64000) (stop_reason=max_tokens).")
        return self.real.estructurado(nodo, system, user, schema, cfg)

caso = Path(sys.argv[1])
llm.cliente_para = lambda cfg: Corta()
api.iniciar(caso)
for _ in range(int(sys.argv[2])):
    api.continuar(caso)
estado = api.estado(caso)
assert estado["estado"] == "error" and estado["sugerencia_esfuerzo"]["sugerido"] == "high", estado
assert estado["tope_intentos"] is (sys.argv[2] == "2")
`;

function cortarEn(id: string, continuaciones: number): void {
  execFileSync("uv", ["run", "python", "-I", "-c", CORTAR_EN_CONSIDERACIONES, join(casosDir(), id), String(continuaciones)], {
    cwd: resolve(import.meta.dirname, "../../../backend"),
    env: { ...process.env, TUTELA2_PROVEEDOR: "fake", TUTELA2_MODELO: HAIKU, TUTELA2_EFFORT: "xhigh", JEV_API_KEY: "" },
    stdio: "pipe",
  });
}

function vigilarEjecuciones(page: Page): unknown[] {
  const lanzadas: unknown[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/api\/casos\/[^/]+\/run$/.test(new URL(r.url()).pathname)) lanzadas.push(r.postDataJSON());
  });
  return lanzadas;
}

const MENSAJE_DEL_CORTE = /La respuesta se cortó por el límite de salida \(64\.000 tokens\)\. Baje el esfuerzo de razonamiento en Inteligencia artificial y pulse «Continuar»\./;

for (const [cortes, titulo] of [
  [0, "tras un corte por el tope de salida Proceso conserva el mensaje, ofrece high y Continuar retoma sin repetir lo ya redactado"],
  [2, "tras tres cortes seguidos bajar el esfuerzo reinicia el tope de reintentos y deja Continuar en lugar de Reintentar de todos modos"],
] as const) {
  test(`Proceso: ${titulo}`, async ({ page, request }) => {
    test.setTimeout(120_000);
    await guardarEsfuerzo(request, HAIKU, "xhigh");
    const nombre = `Caso sintético: corte por tope ${cortes + 1}`;
    await crearCaso(page, nombre);
    const id = await idDeCaso(request, nombre);
    cortarEn(id, cortes);
    const lanzadas = vigilarEjecuciones(page);
    const bitacora = join(casosDir(), id, "fallos_ia.jsonl");
    expect(readFileSync(bitacora, "utf8").trim().split("\n")).toHaveLength(cortes + 1);

    await page.goto(`/#/segunda/${id}/proceso`);
    const alerta = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
    if (cortes === 0) await expect(alerta).toContainText(MENSAJE_DEL_CORTE);
    else await expect(alerta.getByRole("button", { name: "Reintentar de todos modos" })).toBeVisible();
    await expect(alerta.getByRole("button", { name: "Cambiar a esfuerzo high" })).toBeVisible();
    await expect(alerta.getByRole("link", { name: "Ir a Inteligencia artificial" })).toBeVisible();
    await sinToasts(page);
    await capturar(page, `27-proceso-corte-${cortes + 1}`);

    await alerta.getByRole("button", { name: "Cambiar a esfuerzo high" }).click();
    await expect.poll(() => leerIa(request)).toMatchObject({ modelo: HAIKU, effort: "high" });
    const nueva = page.getByRole("alert").filter({ hasText: "La ejecución se detuvo" });
    await expect(nueva.getByRole("button", { name: "Continuar" })).toBeVisible();
    await expect(nueva.getByRole("button", { name: "Cambiar a esfuerzo high" })).toHaveCount(0);
    await expect(nueva.getByRole("button", { name: "Reintentar de todos modos" })).toHaveCount(0);
    expect(lanzadas).toEqual([]);

    await page.reload();
    await expect(page.getByRole("button", { name: "Continuar" })).toBeVisible();
    await page.getByRole("button", { name: "Continuar" }).click();
    await expect(page.getByRole("link", { name: "Ver el borrador" })).toBeVisible({ timeout: 60_000 });
    expect(lanzadas).toEqual([{ cmd: "continuar" }]);

    const final = (await (await request.get(`/api/casos/${id}/estado`)).json()) as { estado: string; resumen: { bitacora: { nodo: string }[] } };
    expect(final.estado).toBe("esperando_decision");
    expect(final.resumen.bitacora.map((llamada) => llamada.nodo)).toEqual(["apertura", "apoderados", "consideraciones"]);
    expect(readFileSync(bitacora, "utf8").trim().split("\n")).toHaveLength(cortes + 1);
  });
}
