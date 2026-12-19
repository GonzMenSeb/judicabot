import type { Page, Request } from "@playwright/test";
import { crearCaso, expect, idDeCaso, test } from "./../apoyo";

const NOMBRE = "Caso fechas";

const escrituras = (page: Page): Request[] => {
  const hechas: Request[] = [];
  page.on("request", (r) => {
    if (["PUT", "POST", "DELETE"].includes(r.method())) hechas.push(r);
  });
  return hechas;
};

test("Documentos: años absurdos se rechazan al instante y «Recibido el» futuro pide confirmación", async ({ page, request }) => {
  test.setTimeout(120_000);
  await crearCaso(page, NOMBRE);
  const id = await idDeCaso(request, NOMBRE);
  const antes = await (await request.get(`/api/casos/${id}/termino`)).json();
  const hechas = escrituras(page);

  const reparto = page.getByLabel("Fecha de reparto");
  await expect(reparto).toBeVisible();
  await reparto.fill("0026-10-07");
  await expect(page.getByText("El año de la fecha de reparto debe estar entre 2000 y 2100 (indicó 0026).").first()).toBeVisible();
  await expect(reparto).toHaveAttribute("aria-invalid", "true");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  expect(hechas.map((r) => `${r.method()} ${r.url()}`)).toEqual([]);

  await reparto.fill("20266-10-07");
  await expect(page.getByText(/\(indicó 20266\)/).first()).toBeVisible();
  await reparto.fill(antes.fecha_reparto);
  await expect(reparto).not.toHaveAttribute("aria-invalid", "true");

  const recibido = page.getByLabel("Recibido el");
  await recibido.fill("2062-11-17");
  await expect(page.getByText(/La fecha «Recibido el» \(17 de noviembre de 2062\) es posterior a hoy/)).toBeVisible();
  const confirmar = page.getByRole("checkbox", { name: /La fecha «Recibido el» es correcta/ });
  await expect(confirmar).not.toBeChecked();
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText(/es posterior a hoy: corríjala o marque que es correcta antes de guardar/)).toBeVisible();
  expect(hechas).toHaveLength(0);
  expect((await (await request.get(`/api/casos/${id}/termino`)).json()).termino.inicio).toBe(antes.termino.inicio);

  await confirmar.check();
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page.getByText("Cambios guardados.")).toBeVisible();
  expect((await (await request.get(`/api/casos/${id}/termino`)).json()).termino.inicio).toBe("2062-11-17");
});

test("Casos: «Trabajado» no aplica un año de dos cifras y un enlace con uno lo avisa", async ({ page }) => {
  test.setTimeout(120_000);
  await crearCaso(page, `${NOMBRE} lista`);
  const hechas = escrituras(page);
  await page.goto("/#/segunda");
  await page.getByRole("button", { name: "Trabajado" }).click();
  const dialogo = page.getByRole("dialog", { name: /^Trabajado/ });
  const hasta = dialogo.getByLabel("Hasta");
  await hasta.fill("0026-11-17");
  await expect(hasta).toHaveValue("0026-11-17");
  await expect(dialogo.getByText("El año de la fecha «Hasta» debe estar entre 2000 y 2100 (indicó 0026). No se aplicó.")).toBeVisible();
  expect(page.url()).not.toContain("h=");
  await expect(page.getByRole("button", { name: /^Trabajado: / })).toHaveCount(0);
  await expect(page.locator(".lista-cuenta")).not.toContainText("0 de");

  await page.goto("about:blank");
  await page.goto("/#/segunda?h=0026-11-17");
  await expect(page.getByText(/El enlace traía «0026-11-17»/)).toBeVisible();
  expect(page.url()).not.toContain("h=");
  await page.reload();
  await expect(page.getByText(/El enlace traía/)).toHaveCount(0);
  expect(hechas).toHaveLength(0);
});
