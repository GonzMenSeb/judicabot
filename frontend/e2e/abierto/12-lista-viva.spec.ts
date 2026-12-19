import type { Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { CasoResumen } from "../../src/api/contrato";
import { casosMock } from "../../src/vistas/casos/mock";
import { capturar, correr, crearCaso, expect, idDeCaso, insumos, test } from "../apoyo";

function caso(id: string, cambios: Partial<CasoResumen> = {}): CasoResumen {
  return { ...casosMock[2]!, id, nombre: id, vence: null, termino: null, dias_restantes: null, ...cambios };
}

async function listaControlada(page: Page, inicial: CasoResumen[]) {
  const api = { lista: inicial, peticiones: 0, falla: false };
  await page.route("**/api/casos", async (ruta) => {
    api.peticiones++;
    await ruta.fulfill(api.falla ? { status: 503, json: { detail: "No se pudo leer la lista" } } : { json: api.lista });
  });
  return api;
}

const porPreparar = (n: number) => Array.from({ length: n }, (_, i) => caso(`Turno ${String(i + 1).padStart(2, "0")}`, {
  actualizado: `2026-12-${String(n - i).padStart(2, "0")}T10:00:00Z`,
}));

test("Casos: pagina cada grupo y actualiza los trabajos sin perder la búsqueda ni lo expandido", async ({ page, vigilante }) => {
  const muchos = porPreparar(12);
  const corriendo = caso("Turno en curso", { estado: "corriendo", etapa: 1, job_activo: "trabajo-1" });
  const api = await listaControlada(page, [
    ...muchos.map((c) => ({ ...c, vence: "2026-12-08", dias_restantes: -10 })),
    corriendo,
    caso("Otro juzgado"),
  ]);
  await page.clock.install();
  await page.goto("/#/segunda");
  const buscar = page.getByRole("searchbox", { name: "Buscar casos" });
  await buscar.fill("Turno");
  const preparar = page.getByRole("region", { name: "Por preparar 12", exact: true });
  await expect(preparar.getByRole("article")).toHaveCount(10);
  await expect(page.getByRole("region", { name: "En redacción 1", exact: true })).toBeVisible();
  await capturar(page, "12-grupos-lista", preparar);
  await preparar.getByRole("button", { name: "Mostrar 2 más de Por preparar" }).press("Enter");
  await expect(preparar.getByRole("article")).toHaveCount(12);
  await expect(preparar.getByRole("link", { name: /Turno 11/ })).toBeFocused();

  api.lista = [...muchos, { ...corriendo, estado: "error", job_activo: null, siguiente_paso: "Continuar la ejecución" }, caso("Otro juzgado")];
  await page.clock.fastForward(5_000);
  await expect(page.getByRole("region", { name: "Con error 1", exact: true }).getByText("Continuar la ejecución")).toBeVisible();
  await expect(preparar.getByRole("article")).toHaveCount(12);
  await expect(buscar).toHaveValue("Turno");
  await expect(page.getByRole("heading", { name: "Otro juzgado" })).toHaveCount(0);

  vigilante.permitir(503, /\/api\/casos$/);
  api.falla = true;
  await page.clock.fastForward(30_000);
  await expect(page.getByText("No se pudo actualizar la lista")).toBeVisible();
  await expect(preparar.getByRole("article")).toHaveCount(12);
  api.falla = false;
  api.lista = [...muchos, { ...corriendo, estado: "esperando_decision", etapa: 2, job_activo: null, siguiente_paso: "Revisar el borrador y decidir" }];
  await page.getByRole("button", { name: "Actualizar", exact: true }).click();
  await expect(page.getByRole("region", { name: "Por decidir 1", exact: true }).getByText("Revisar el borrador y decidir")).toBeVisible();
  await expect(page.getByText("No se pudo actualizar la lista")).toHaveCount(0);
});

test("Mi trabajo: vuelve a consultar al cruzar la medianoche de Bogotá en una pestaña oculta", async ({ page }) => {
  const vence = caso("Plazo de prueba", { vence: "2026-12-19", dias_restantes: 1, termino: { inicio: "2026-12-18", dias: 1, unidad: "calendario" } });
  const api = await listaControlada(page, [vence]);
  await page.clock.install({ time: new Date("2026-12-19T04:59:10Z") });
  await page.addInitScript(() => {
    const estado = { valor: "visible" };
    Object.defineProperty(document, "visibilityState", { get: () => estado.valor, set: (valor: string) => { estado.valor = valor; } });
  });
  await page.goto("/#/");
  const trabajo = page.getByRole("region", { name: "Mi trabajo" });
  await expect(trabajo.getByText("Vence mañana")).toBeVisible();
  expect(api.peticiones).toBe(1);
  const visibilidad = (valor: DocumentVisibilityState) => page.evaluate((v) => {
    Reflect.set(document, "visibilityState", v);
    document.dispatchEvent(new Event("visibilitychange"));
  }, valor);

  await visibilidad("hidden");
  api.lista = [{ ...vence, dias_restantes: 0, estado: "esperando_decision", etapa: 2 }];
  await page.clock.fastForward(60_000);
  expect(api.peticiones).toBe(1);
  await visibilidad("visible");
  await expect(trabajo.getByText("Vence hoy", { exact: true })).toBeVisible();
  await expect(page.getByText("1 espera su decisión")).toBeVisible();

  api.lista = [{ ...vence, dias_restantes: -1 }];
  await page.clock.fastForward(30_000);
  await expect(trabajo.getByRole("button", { name: "Vencidos: 1 caso" })).toBeVisible();
});

test("Casos: un filtro de sentido explica los terminados ocultos y el botón conserva el sentido", async ({ page }) => {
  const revoca = { ...casosMock[4]!.segunda!, resultado: "REVOCAR" as const };
  await listaControlada(page, [
    caso("Fallo revocado", { estado: "terminado", etapa: 4, segunda: revoca }),
    caso("Fallo confirmado", { estado: "terminado", etapa: 4, segunda: { ...revoca, resultado: "CONFIRMAR" } }),
    caso("Expediente abierto"),
  ]);
  await page.goto("/#/segunda");
  await page.getByRole("button", { name: /^Sentido 2ª inst/ }).click();
  await page.getByRole("checkbox", { name: /Revoca/ }).check();
  await page.keyboard.press("Escape");
  await expect(page.getByText("1 caso terminado coincide y está oculto.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Fallo revocado" })).toHaveCount(0);
  await capturar(page, "12-terminados-ocultos", page.getByText("Ningún caso abierto coincide con estos filtros."));
  await page.getByRole("button", { name: "Ver los terminados (1)" }).click();
  await expect(page.getByRole("heading", { name: "Fallo revocado" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Fallo confirmado" })).toHaveCount(0);
  expect(page.url()).toContain("s.segunda.sentido=revoca");
});

test("Casos: busca por ambos radicados y muestra la accionada sin duplicar el título", async ({ page }) => {
  const primera = "05001408800920260041200";
  const segunda = "05001408800920260041201";
  await listaControlada(page, [
    caso("Marta Inés Quintero Bedoya", { radicado: segunda, radicado_1a: primera, accionante: "MARTA INÉS QUINTERO BEDOYA", accionadas: ["EPS Horizonte"] }),
    caso("Caso sin accionante", { radicado: null, accionante: null, accionadas: ["EPS Ceiba"] }),
  ]);
  await page.goto("/#/segunda");
  await expect(page.getByText("c. EPS Ceiba", { exact: true })).toBeVisible();
  const buscar = page.getByRole("searchbox", { name: "Buscar casos" });
  for (const q of ["05001-40-88-009-2026-00412-00", segunda]) {
    await buscar.fill(q);
    await expect(page.getByRole("heading", { name: "Marta Inés Quintero Bedoya" })).toBeVisible();
    await expect(page.getByText("c. EPS Horizonte", { exact: true })).toBeVisible();
    await expect(page.getByTitle(`Radicado de 1ª instancia: ${primera}`)).toHaveText(`Radicado ${segunda}`);
    await expect(page.getByRole("heading", { name: "Caso sin accionante" })).toHaveCount(0);
  }
});

test("Casos: recoge el nuevo estado de un trabajo real del proveedor fake sin recargar la página", async ({ page, request }) => {
  const nombre = "Trabajo API y lista viva";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  await page.clock.install();
  await page.goto(`/#/segunda?q=${encodeURIComponent(nombre)}`);
  await expect(page.getByRole("region", { name: "Por preparar 1", exact: true })).toBeVisible();
  await correr(request, id, { cmd: "iniciar" });
  await page.clock.fastForward(30_000);
  await expect(page.getByRole("region", { name: "Por decidir 1", exact: true })).toBeVisible();
  await expect(page.getByRole("searchbox", { name: "Buscar casos" })).toHaveValue(nombre);
});

test("Una URL o el historial no dan por hechos pasos de un caso sin iniciar", async ({ page, request, vigilante }) => {
  const nombre = "Caso sin iniciar para navegación";
  const archivo = "C01Principal/001.pdf";
  const creado = await request.post("/api/casos", { multipart: {
    nombre,
    files: { name: archivo, mimeType: "application/pdf", buffer: readFileSync(join(insumos(), archivo)) },
  } });
  expect(creado.ok()).toBeTruthy();
  const { id } = await creado.json() as { id: string };
  vigilante.permitir(404, /\/vista\/(borrador|fallo)$/);
  const base = `/#/segunda/${id}`;
  const pasos = page.getByRole("navigation", { name: "Pasos del caso" });
  const verificar = async (nombrePaso: string) => {
    const ir = page.getByRole("link", { name: /^Ir a documentos$/i });
    await expect(ir).toHaveAttribute("href", `#/segunda/${id}/documentos`);
    await expect(pasos.getByRole("link", { name: /^Documentos/ })).not.toContainText("(hecho)");
    await expect(pasos.locator("[aria-current=step]")).toContainText(`${nombrePaso} (paso actual)`);
    await expect(pasos.getByText("(hecho)", { exact: true })).toHaveCount(0);
    await expect(pasos.getByText("(aún no disponible)", { exact: true })).toHaveCount(3);
  };

  for (const [ruta, paso] of [["proceso", "Proceso"], ["borrador", "Borrador"], ["decision", "Decisión"], ["fallo", "Fallo"]] as const) {
    await page.goto(`${base}/${ruta}`);
    await verificar(paso);
  }
  await page.goBack();
  await verificar("Decisión");
  await page.goForward();
  await verificar("Fallo");
  await page.getByRole("link", { name: /^Ir a documentos$/i }).click();
  await expect(page).toHaveURL(/\/documentos$/);
  await expect(page.getByText("Los documentos aún no se han leído", { exact: false })).toBeVisible();
});
