import type { APIRequestContext, Page } from "@playwright/test";
import { appendFileSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { casosDir, copiarInsumos, crearCaso, elegirCarpeta, expect, idDeCaso, proxyLento, raiz, test } from "../apoyo";

const botonCrear = (page: Page) => page.getByRole("button", { name: /^Crear (caso y revisar documentos|otro caso de todos modos)$/ });
const arbol = (page: Page) => page.getByRole("list", { name: "Contenido de la carpeta" });

function expediente(distintivo: string, nombreCarpeta?: string): string {
  const ruta = copiarInsumos(distintivo, nombreCarpeta);
  appendFileSync(join(ruta, "C01Principal", "009.pdf"), `\n% ${distintivo}`);
  return ruta;
}

async function nombresDeCasos(request: APIRequestContext): Promise<string[]> {
  return ((await (await request.get("/api/casos")).json()) as { nombre: string }[]).map((c) => c.nombre);
}

test("una carpeta con un .zip y nada legible: avisa qué hacer, no deja crear y no crea ningún caso", async ({ page, request }) => {
  const base = join(raiz(), "carpetas", "solo-zip", "Tutela con zip");
  rmSync(join(raiz(), "carpetas", "solo-zip"), { recursive: true, force: true });
  mkdirSync(base, { recursive: true });
  writeFileSync(join(base, "Tutela 2026-00412.zip"), "PK\u0003\u0004 no es un zip de verdad");
  writeFileSync(join(base, "foto.jpg"), "no es una imagen");
  await page.goto("/#/segunda");
  await elegirCarpeta(page, base);

  await expect(page.getByText("Se leerán 0 de 2 archivos.")).toBeVisible();
  await expect(page.getByText(/no trae ningún documento que el sistema pueda leer/)).toBeVisible();
  await expect(page.getByText(/Los archivos comprimidos no se abren: descomprímalos y suelte la carpeta 01PrimeraInstancia/)).toBeVisible();
  await expect(page.getByText(/Las imágenes no se leen: conviértalas a PDF/)).toBeVisible();
  await expect(botonCrear(page)).toBeDisabled();
  expect(await nombresDeCasos(request)).not.toContain("Tutela con zip");
});

test("una carpeta con «segunda instancia» o «circuito» en su nombre no se marca como ignorada y el servidor lee los 9 documentos", async ({ page, request }) => {
  for (const [carpeta, nombreCaso] of [
    ["Fallo segunda instancia 2026-00412", "Caso carpeta segunda"],
    ["Tutela Juzgado Penal del Circuito de Cali", "Caso carpeta circuito"],
  ] as const) {
    const ruta = expediente(`nombre-${nombreCaso}`, carpeta);
    await page.goto("/#/segunda");
    await elegirCarpeta(page, ruta);
    await expect(arbol(page).getByText(/no se lee/)).toHaveCount(0);
    await expect(arbol(page).getByText(carpeta)).toBeVisible();
    await expect(page.getByText("Se leerán los 9 archivos.")).toBeVisible();
    await page.getByLabel("Nombre del caso (opcional)").fill(nombreCaso);
    await botonCrear(page).click();
    await page.waitForURL(/#\/segunda\/[^/]+\/documentos$/);
    await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible();
    await expect(page.getByText("9 documentos").first()).toBeVisible();
    await expect(page.getByText("Están las piezas obligatorias")).toBeVisible();
    expect(await nombresDeCasos(request)).toContain(nombreCaso);
  }
});

test("la carpeta de segunda instancia hermana de la primera sí se marca como ignorada, con su número de archivos", async ({ page }) => {
  const ruta = copiarInsumos("hermanas", "01PrimeraInstancia");
  const raizCaso = join(ruta, "..");
  mkdirSync(join(raizCaso, "02SegundaInstancia"), { recursive: true });
  writeFileSync(join(raizCaso, "02SegundaInstancia", "Auto.pdf"), "%PDF-1.4 sintético");
  writeFileSync(join(raizCaso, "Descarga.zip"), "PK\u0003\u0004 no es un zip de verdad");
  await page.goto("/#/segunda");
  await elegirCarpeta(page, raizCaso);
  await expect(arbol(page).getByText("no se lee · 1 archivo")).toBeVisible();
  await expect(arbol(page).getByText(/no se lee/)).toHaveCount(1);
  await expect(page.getByText("Se leerán 9 de 11 archivos.")).toBeVisible();
  await expect(page.getByText(/No se leerá 1 archivo \(«Descarga\.zip»\): se guarda con el caso, pero el sistema no lo abre/)).toBeVisible();
  await expect(botonCrear(page)).toBeEnabled();
});

test("soltar dos expedientes juntos no crea un solo caso mezclado", async ({ page, request }) => {
  const antes = await nombresDeCasos(request);
  const files = [expediente("carpeta-a", "Expediente A"), expediente("carpeta-b", "Expediente B")];
  await page.goto("/#/segunda");
  await expect(page.getByRole("heading", { name: "Nuevo caso" })).toBeVisible();
  const cdp = await page.context().newCDPSession(page);
  const datos = { x: 400, y: 400, data: { items: [], files, dragOperationsMask: 1 } };
  await cdp.send("Input.dispatchDragEvent", { type: "dragEnter", ...datos });
  await cdp.send("Input.dispatchDragEvent", { type: "dragOver", ...datos });
  await cdp.send("Input.dispatchDragEvent", { type: "drop", ...datos });
  await expect(page.getByRole("alert")).toContainText("Suelte una carpeta por caso");
  await expect(botonCrear(page)).toBeDisabled();
  expect(await nombresDeCasos(request)).toEqual(antes);
});

test("un archivo que cambió o desapareció tras elegir la carpeta se nombra, no se achaca a la red y se puede volver a elegir", async ({ page, request }) => {
  const ruta = copiarInsumos("cambia");
  const nombre = "Caso con archivo que cambia";
  await page.goto("/#/segunda");
  await elegirCarpeta(page, ruta);
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);

  appendFileSync(join(ruta, "C01Principal", "005.pdf"), "\n%% editado después de elegir la carpeta");
  await botonCrear(page).click();
  const alerta = page.getByRole("alert");
  await expect(alerta).toContainText("No se pudo leer «01PrimeraInstancia/C01Principal/005.pdf»");
  await expect(alerta).toContainText("vuelva a elegir la carpeta");
  await expect(alerta).not.toContainText("conectar");
  await expect(page.getByRole("heading", { name: "Nuevo caso" })).toBeVisible();
  expect(await nombresDeCasos(request)).not.toContain(nombre);

  await elegirCarpeta(page, ruta);
  await expect(page.getByLabel("Nombre del caso (opcional)")).toHaveValue(nombre);
  rmSync(join(ruta, "C01Principal", "006.pdf"));
  await botonCrear(page).click();
  await expect(page.getByRole("alert")).toContainText("No se pudo leer «01PrimeraInstancia/C01Principal/006.pdf»");

  await elegirCarpeta(page, ruta);
  await expect(page.getByText("Se leerán los 8 archivos.")).toBeVisible();
  await botonCrear(page).click();
  await page.waitForURL(/#\/segunda\/[^/]+\/documentos$/);
  expect(await nombresDeCasos(request)).toContain(nombre);
});

test("subir otra vez el mismo expediente avisa, ofrece abrir el existente y solo crea otro si se confirma; el radicado repetido se marca", async ({ page, request }) => {
  const nombre = "Caso subido dos veces";
  const ruta = expediente("expediente-duplicado");
  await page.goto("/#/segunda");
  await elegirCarpeta(page, ruta);
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await botonCrear(page).click();
  await page.waitForURL(/#\/segunda\/[^/]+\/documentos$/);
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible();
  const primero = await idDeCaso(request, nombre);
  const antes = (await nombresDeCasos(request)).length;

  await page.goto("/#/segunda");
  await elegirCarpeta(page, ruta);
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  await botonCrear(page).click();
  const aviso = page.locator(".aviso").filter({ hasText: "Parece que este expediente ya está cargado" });
  await expect(aviso).toBeVisible();
  await expect(aviso).toContainText("los mismos archivos");
  await expect(aviso.getByRole("link", { name: `Abrir «${nombre}»` })).toHaveAttribute("href", `#/segunda/${primero}/documentos`);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(aviso.getByRole("link", { name: `Abrir «${nombre}»` })).toBeInViewport();
  await page.setViewportSize({ width: 1440, height: 900 });
  expect((await nombresDeCasos(request)).length).toBe(antes);

  await page.getByRole("button", { name: "Crear otro caso de todos modos" }).click();
  await page.waitForURL(/#\/segunda\/[^/]+\/documentos$/);
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible();
  const segundo = page.url().match(/#\/segunda\/([^/]+)\/documentos$/)![1]!;
  expect(segundo).not.toBe(primero);
  await expect(page.locator(".aviso").filter({ hasText: "Este radicado ya está en otro caso" })).toContainText(`«${nombre}»`);

  const casos = (await (await request.get("/api/casos")).json()) as { id: string; mismo_radicado: { id: string }[] }[];
  expect(casos.find((c) => c.id === segundo)?.mismo_radicado.map((o) => o.id)).toContain(primero);
  expect(casos.find((c) => c.id === primero)?.mismo_radicado.map((o) => o.id)).toContain(segundo);
  await page.goto("/#/segunda");
  const lista = page.getByRole("region", { name: "Casos" });
  await expect(lista.getByRole("article").filter({ hasText: nombre }).getByText("Repetido").first()).toBeVisible();
});

test("más de 1000 archivos y un nombre de caso largo se resuelven antes de subir, con mensajes en español", async ({ page, request }) => {
  const mil = join(raiz(), "carpetas", "muchos", "Documentos");
  rmSync(join(raiz(), "carpetas", "muchos"), { recursive: true, force: true });
  mkdirSync(mil, { recursive: true });
  for (let i = 0; i < 1001; i++) writeFileSync(join(mil, `f${i}.txt`), `${i}`);
  await page.goto("/#/segunda");
  await elegirCarpeta(page, mil);
  await expect(page.getByText(/Eligió 1001 archivos y se admiten hasta 1000 por caso/)).toBeVisible();
  await expect(botonCrear(page)).toBeDisabled();
  await expect(page.getByText(/Too many files/)).toHaveCount(0);

  await page.goto("/#/segunda");
  await page.reload();
  await elegirCarpeta(page, expediente("nombre-largo"));
  const campo = page.getByLabel("Nombre del caso (opcional)");
  await campo.fill(`Tutela de MARTA INÉS QUINTERO BEDOYA contra EPS HORIZONTE SALUD ${"por derecho a la salud ".repeat(12)}`);
  await expect(campo).toHaveValue(/^.{150}$/);
  const largo = (await campo.inputValue()).trim();
  await botonCrear(page).click();
  await page.waitForURL(/#\/segunda\/[^/]+\/documentos$/);
  expect(await nombresDeCasos(request)).toContain(largo);
  const id = page.url().match(/#\/segunda\/([^/]+)\/documentos$/)![1]!;
  expect(id.length).toBeLessThanOrEqual(80);
});

test("cancelar mientras se comprueba lo dice y no crea el caso", async ({ page, request }) => {
  const proxy = await proxyLento([{ metodo: "POST", ruta: /\/api\/casos\/repetidos$/, ms: 6_000 }]);
  try {
    const nombre = "Caso cancelado al comprobar";
    await page.goto(`${proxy.url}/#/segunda`);
    await elegirCarpeta(page, copiarInsumos("cancela-comprobando"));
    await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
    await botonCrear(page).click();
    await expect(page.getByText("Comprobando los archivos…")).toBeVisible();
    await page.getByRole("button", { name: "Cancelar" }).click();
    await expect(page.locator(".toast").filter({ hasText: "Subida cancelada. No se creó ningún caso." })).toBeVisible();
    await expect(page.getByRole("button", { name: "Elegir otra carpeta" })).toBeVisible();
  expect(await nombresDeCasos(request)).not.toContain(nombre);
  } finally {
    await proxy.cerrar();
  }
});

test("cancelar antes de terminar de enviar aborta el POST y no crea un caso", async ({ page, request }) => {
  const ruta = expediente("cancela-enviando");
  writeFileSync(join(ruta, "C01Principal", "Anexo.txt"), "x".repeat(512 * 1024));
  const nombre = "Caso cancelado al enviar";
  await page.goto("/#/segunda");
  await elegirCarpeta(page, ruta);
  await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: 32 * 1024 });
  const envio = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/api/casos"));
  await botonCrear(page).click();
  await envio;
  await expect(page.getByText("Subiendo 10 archivos…")).toBeVisible();
  await page.getByRole("button", { name: "Cancelar", exact: true }).click();
  await expect(page.getByText("Subida cancelada. No se creó ningún caso.")).toBeVisible();
  expect(await nombresDeCasos(request)).not.toContain(nombre);
});

test("con todo enviado ya no se puede cancelar y salir pide confirmación; el caso se crea de todos modos y se avisa", async ({ page, request }) => {
  const proxy = await proxyLento([{ metodo: "POST", ruta: /\/api\/casos$/, ms: 7_000 }]);
  try {
    const nombre = "Caso que se sigue guardando";
    await page.goto(`${proxy.url}/#/segunda`);
    await elegirCarpeta(page, expediente("sigue-guardando"));
    await page.getByLabel("Nombre del caso (opcional)").fill(nombre);
    await botonCrear(page).click();
    await expect(page.getByText("Guardando los archivos en el servidor…")).toBeVisible();
    await expect(page.getByRole("button", { name: "Cancelar" })).toHaveCount(0);
    await expect(page.getByText("Ya se envió: el caso se creará de todos modos.")).toBeVisible();

    await page.getByRole("link", { name: "Inicio" }).first().click();
    const dialogo = page.getByRole("dialog", { name: "La subida sigue en curso" });
    await expect(dialogo).toBeVisible();
    await expect(dialogo).toContainText("se creará de todos modos y lo verá en la lista");
    await dialogo.getByRole("button", { name: "Seguir aquí" }).click();
    await expect(dialogo).toBeHidden();
    await expect(page.getByText("Guardando los archivos en el servidor…")).toBeVisible();

    await page.getByRole("link", { name: "Inicio" }).first().click();
    await dialogo.getByRole("button", { name: "Salir de todos modos" }).click();
    await expect(page).toHaveURL(/#\/$/);
    await expect(page.locator(".toast").filter({ hasText: `Caso «${nombre}» creado con 9 archivos.` })).toBeVisible({ timeout: 20_000 });
    await expect(page).toHaveURL(/#\/$/);
    expect(await nombresDeCasos(request)).toContain(nombre);
  } finally {
    await proxy.cerrar();
  }
});

test("un caso.json dañado se explica en español y «Procesar los documentos» lo reescribe", async ({ page, request }) => {
  const nombre = "Caso con caso.json dañado";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const archivo = join(casosDir(), id, "caso.json");
  writeFileSync(archivo, "{no es json");

  await page.goto(`/#/segunda/${id}/documentos`);
  await page.reload();
  const alerta = page.getByRole("alert").filter({ hasText: "No se pudo leer el resultado de la lectura de este caso" });
  await expect(alerta).toBeVisible();
  await expect(alerta).toContainText("Pulse «Procesar los documentos»");
  await expect(page.getByText(/validation error|pydantic|Invalid JSON/)).toHaveCount(0);

  await page.getByRole("button", { name: "Procesar los documentos" }).click();
  await expect(page.getByRole("button", { name: "Iniciar redacción" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/los roles que se habían corregido a mano no se conservaron/)).toBeVisible();
  await expect(page.getByText("9 documentos").first()).toBeVisible();
  const estado = (await (await request.get(`/api/casos/${id}/estado`)).json()) as { estado: string };
  expect(estado.estado).toBe("revision");
});

test("un auto.json incompleto conserva datos legibles y exige revisarlos antes de redactar", async ({ page, request }) => {
  const nombre = "Caso con auto.json dañado";
  await crearCaso(page, nombre);
  const id = await idDeCaso(request, nombre);
  const archivo = join(casosDir(), id, "auto.json");
  writeFileSync(archivo, '{"accionante": 7, "firmante": "Ana Ejemplo"}');
  await page.reload();

  const aviso = page.getByText("No se pudieron leer todos los datos guardados del auto");
  await expect(aviso).toBeVisible();
  await expect(page.getByLabel("Firmante", { exact: true })).toHaveValue("Ana Ejemplo");
  const iniciar = page.getByRole("button", { name: "Iniciar redacción" });
  await expect(iniciar).toBeDisabled();
  const rechazo = await request.post(`/api/casos/${id}/run`, { data: { cmd: "iniciar" } });
  expect(rechazo.status()).toBe(422);
  expect((await rechazo.json()).detail).toContain("Guardar datos recuperados del auto");

  await page.getByLabel("Accionante", { exact: true }).fill("Marta corregida");
  await page.getByRole("button", { name: "Guardar datos recuperados del auto" }).click();
  await expect(aviso).toBeHidden();
  await expect(iniciar).toBeEnabled();
  expect(JSON.parse(readFileSync(archivo, "utf8"))).toMatchObject({ accionante: "Marta corregida", firmante: "Ana Ejemplo" });
});
