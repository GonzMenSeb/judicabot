import { defineConfig, devices } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";

async function puertoLibre(): Promise<number> {
  const servidor = createServer();
  await new Promise<void>((ok) => servidor.listen(0, "127.0.0.1", ok));
  const direccion = servidor.address();
  await new Promise((ok) => servidor.close(ok));
  if (!direccion || typeof direccion === "string") throw new Error("No se obtuvo un puerto libre");
  return direccion.port;
}

process.env.E2E_RAIZ ??= mkdtempSync(join(tmpdir(), "judicabot-e2e-"));
process.env.E2E_PUERTO_ABIERTO ??= String(await puertoLibre());
process.env.E2E_PUERTO_COMPUERTA ??= String(await puertoLibre());
process.env.E2E_PUERTO_JEV ??= String(await puertoLibre());
process.env.E2E_PUERTO_JEV_APP ??= String(await puertoLibre());
process.env.E2E_PUERTO_ADMINISTRACION ??= String(await puertoLibre());
process.env.E2E_PUERTO_SINCLAVE ??= String(await puertoLibre());
process.env.E2E_CLAVE ??= "e2e-clave-de-acceso";
process.env.E2E_CLAVE_ADMINISTRACION ??= "sk-ant-e2e-clave-ficticia-de-la-administracion";
process.env.E2E_CLAVE_JEV_ADMINISTRACION ??= "jev-e2e-clave-ficticia-de-la-administracion";

const raiz = process.env.E2E_RAIZ;
const urlAbierto = `http://127.0.0.1:${process.env.E2E_PUERTO_ABIERTO}`;
const urlCompuerta = `http://127.0.0.1:${process.env.E2E_PUERTO_COMPUERTA}`;
const urlJev = `http://127.0.0.1:${process.env.E2E_PUERTO_JEV_APP}`;
const urlAdministracion = `http://127.0.0.1:${process.env.E2E_PUERTO_ADMINISTRACION}`;
const urlSinClave = `http://127.0.0.1:${process.env.E2E_PUERTO_SINCLAVE}`;

function servidor(
  nombre: string,
  puerto: string,
  url: string,
  extra: Record<string, string> = {},
  arranque = "tutela2-ui",
  preparar = "true",
) {
  const casos = join(raiz, nombre, "casos");
  return {
    command: `rm -rf "${join(raiz, nombre)}" && mkdir -p "${casos}" && ${preparar} && exec uv run --project ../backend ${arranque}`,
    url: `${url}/healthz`,
    reuseExistingServer: false,
    timeout: 90_000,
    stdout: "ignore" as const,
    stderr: (process.env.E2E_LOG ? "pipe" : "ignore") as "pipe" | "ignore",
    env: {
      ...(process.env as Record<string, string>),
      PORT: puerto,
      HOST: "127.0.0.1",
      CASOS_DIR: casos,
      TUTELA2_PROVEEDOR: "fake",
      ANTHROPIC_API_KEY: "",
      JEV_API_KEY: "",
      JUDICABOT_PASSWORD: "",
      ...extra,
    },
  };
}

export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/globalSetup.ts",
  globalTeardown: "./e2e/globalTeardown.ts",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: process.env.CI ? [["list"], ["junit", { outputFile: "e2e-results.xml" }]] : "list",
  use: { trace: "retain-on-failure", viewport: { width: 1440, height: 900 }, locale: "es-CO" },
  projects: [
    {
      name: "administracion",
      testDir: "e2e/administracion",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, baseURL: urlAdministracion },
    },
    {
      name: "sinclave",
      testDir: "e2e/sinclave",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, baseURL: urlSinClave },
    },
    {
      name: "abierto",
      testDir: "e2e/abierto",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, baseURL: urlAbierto },
    },
    {
      name: "jev",
      testDir: "e2e/jev",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, baseURL: urlJev },
    },
    {
      name: "compuerta",
      testDir: "e2e/compuerta",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, baseURL: urlCompuerta },
    },
  ],
  webServer: [
    servidor(
      "administracion",
      process.env.E2E_PUERTO_ADMINISTRACION,
      urlAdministracion,
      {
        ANTHROPIC_API_KEY_FILE: join(raiz, "administracion", "secretos", "anthropic_api_key"),
        JEV_API_KEY: process.env.E2E_CLAVE_JEV_ADMINISTRACION,
        TUTELA2_MODELO: "claude-sonnet-5-5",
        TUTELA2_EFFORT: "high",
      },
      "tutela2-ui",
      `mkdir -p "${join(raiz, "administracion", "secretos")}" && printf '%s' '${process.env.E2E_CLAVE_ADMINISTRACION}' > "${join(raiz, "administracion", "secretos", "anthropic_api_key")}" && printf '%s' '{"modelo":"claude-opus-5-5","effort":"low"}' > "${join(raiz, "administracion", "casos", ".preferencias.json")}"`,
    ),
    servidor("sinclave", process.env.E2E_PUERTO_SINCLAVE, urlSinClave),
    servidor("abierto", process.env.E2E_PUERTO_ABIERTO, urlAbierto),
    servidor("compuerta", process.env.E2E_PUERTO_COMPUERTA, urlCompuerta, {
      JUDICABOT_PASSWORD: process.env.E2E_CLAVE,
      ANTHROPIC_API_KEY: "e2e-clave-sin-uso",
    }),
    servidor(
      "jev",
      process.env.E2E_PUERTO_JEV_APP,
      urlJev,
      { JEV_API_KEY: "e2e-clave-de-jev", NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost" },
      "python ../backend/scripts/servidor_e2e_jev.py",
    ),
  ],
});
