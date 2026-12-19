import type { APIRequestContext, Page } from "@playwright/test";
import { capturar, crearCaso, expect, idDeCaso, test } from "../apoyo";

const jev = `http://127.0.0.1:${process.env.E2E_PUERTO_JEV}`;

async function modoDeJev(request: APIRequestContext, modo: string): Promise<void> {
  expect((await request.post(`${jev}/__modo`, { data: { modo } })).ok()).toBeTruthy();
}

/** Lanza un trabajo con Jev colgado y espera a que esté de verdad esperándolo; devuelve cómo soltarlo sin Jev. */
async function lanzarColgadoEnJev(request: APIRequestContext, id: string, cuerpo: Record<string, unknown>): Promise<() => Promise<void>> {
  await modoDeJev(request, "cuelga");
  const respuesta = await request.post(`/api/casos/${id}/run`, { data: cuerpo });
  expect(respuesta.status()).toBe(200);
  const { job_id: job } = (await respuesta.json()) as { job_id: string };
  await expect
    .poll(
      async () => {
        const { eventos } = (await (await request.get(`/api/jobs/${job}/eventos?formato=json`)).json()) as { eventos: { datos: Record<string, unknown> | null }[] };
        return eventos.some((e) => e.datos?.["jev"] === "consultando");
      },
      { timeout: 30_000, intervals: [300] },
    )
    .toBe(true);
  return async () => {
    expect((await request.post(`/api/jobs/${job}/omitir-jev`)).status()).toBe(200);
  };
}

const documento = (page: Page) => page.getByRole("article", { name: /Borrador del fallo/ });

test.beforeEach(async ({ request }) => {
  expect((await request.put("/api/ia", { data: { jev: { modo: "sombra" } } })).ok()).toBeTruthy();
  expect((await request.post("/api/api-key", { data: { key: "sk-ant-e2e-sin-uso" } })).ok()).toBeTruthy();
});

test.afterEach(async ({ request }) => {
  await modoDeJev(request, "ok");
});

test("Borrador: se actualiza solo cuando termina la redacción que estaba en curso, sin recargar", async ({ page, request, vigilante }) => {
  vigilante.permitir(404, /\/vista\/borrador$/);
  const nombre = "Caso sintético: Borrador al día";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const soltar = await lanzarColgadoEnJev(request, id, { cmd: "iniciar" });

  await page.goto(`/#/segunda/${id}/borrador`);
  await expect(page.getByText("El borrador aún no está listo")).toBeVisible();
  await expect(page.getByText("Esta pantalla se actualiza sola cuando termine.")).toBeVisible();
  await page.evaluate(() => ((window as unknown as { __sinRecargar: boolean }).__sinRecargar = true));
  await capturar(page, "18-borrador-redaccion-inicial-en-curso");

  await soltar();
  await expect(documento(page)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("El borrador aún no está listo")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Pasar a la decisión" })).toHaveAttribute("href", /#\/segunda\/.+\/decision\?previo=[a-f0-9]{64}$/);
  expect(await page.evaluate(() => (window as unknown as { __sinRecargar?: boolean }).__sinRecargar)).toBe(true);
});

test("Borrador: «Hay una redacción en curso» y «Pasar a la decisión» se resuelven solos cuando termina la corrección", async ({ page, request }) => {
  const nombre = "Caso sintético: corrección en curso";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  expect((await request.post(`/api/casos/${id}/run`, { data: { cmd: "iniciar" } })).ok()).toBeTruthy();
  await expect
    .poll(async () => (await (await request.get(`/api/casos/${id}/estado`)).json()).estado, { timeout: 60_000 })
    .toBe("esperando_decision");
  const { payload } = (await (await request.get(`/api/casos/${id}/estado`)).json()) as { payload: { previo_sha256: string; punto_decision: string } };

  const soltar = await lanzarColgadoEnJev(request, id, {
    cmd: "decidir",
    decision: { accion: "rehacer_apertura", instruccion: "Aclare los antecedentes.", previo_sha256: payload.previo_sha256, punto_decision: payload.punto_decision },
  });
  await page.goto(`/#/segunda/${id}/borrador`);
  await expect(page.getByText("Hay una redacción en curso para este caso. El borrador puede cambiar cuando termine.")).toBeVisible();
  await expect(page.getByText("Podrá decidir cuando termine.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Pasar a la decisión" })).toHaveCount(0);
  await page.evaluate(() => ((window as unknown as { __sinRecargar: boolean }).__sinRecargar = true));
  await capturar(page, "18-borrador-correccion-en-curso");

  await soltar();
  await expect(page.getByText(/Hay una redacción en curso/)).toHaveCount(0, { timeout: 30_000 });
  await expect(page.getByRole("link", { name: "Pasar a la decisión" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Pedir correcciones" })).toBeEnabled();
  await expect(page.getByText(/Se rehicieron las secciones I a IV según su corrección/)).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { __sinRecargar?: boolean }).__sinRecargar)).toBe(true);
  await capturar(page, "18-borrador-correccion-terminada");
});
