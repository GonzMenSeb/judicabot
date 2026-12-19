import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toasts, versionCasos } from "../../estado";
import { NuevoCaso } from "./NuevoCaso";
import { MENSAJE_SUBIDA_SIN_RESPUESTA, mensajeArchivoIlegible } from "./subida";
import { archivoDe, json, simularFetch, XhrFalso } from "./utilesPrueba";

beforeEach(() => {
  history.replaceState(null, "", "/");
  toasts.value = [];
  XhrFalso.ultimo = null;
  vi.stubGlobal("XMLHttpRequest", XhrFalso);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const entradas = (contenedor: Element) => contenedor.querySelectorAll<HTMLInputElement>('input[type="file"]');

function elegir(contenedor: Element, archivos: File[]) {
  fireEvent.change(entradas(contenedor)[0]!, { target: { files: archivos } });
}

const elegirRutas = (contenedor: Element, rutas: string[]) => elegir(contenedor, rutas.map((r) => archivoDe(r)));

function archivoIlegible(ruta: string): File {
  const archivo = archivoDe(ruta);
  Object.defineProperty(archivo, "slice", {
    value: () => ({ arrayBuffer: () => Promise.reject(new DOMException("The requested file could not be read", "NotReadableError")) }),
  });
  return archivo;
}

const botonCrear = () => screen.getByRole("button", { name: /^Crear (caso y revisar documentos|otro caso de todos modos)$/ }) as HTMLButtonElement;
const textoDeAvisos = () => Array.from(document.querySelectorAll(".aviso")).map((a) => a.textContent ?? "");
const hayAviso = (patron: RegExp) => textoDeAvisos().some((t) => patron.test(t));

async function crear() {
  fireEvent.click(await screen.findByRole("button", { name: /^Crear (caso y revisar documentos|otro caso de todos modos)$/ }));
}

describe("lo que se avisa antes de subir", () => {
  beforeEach(() => {
    simularFetch({});
  });

  it("un .zip solo: dice qué hacer, no deja crear y no sube nada", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["zipdir/Tutela 2026-00412.zip"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(hayAviso(/no trae ningún documento que el sistema pueda leer.*Solo se leen PDF, \.docx y \.txt.*descomprímalos y suelte la carpeta 01PrimeraInstancia/)).toBe(true);
    expect(screen.getByText("Se leerán 0 de 1 archivo.")).toBeTruthy();
    expect(botonCrear().disabled).toBe(true);
    fireEvent.submit(container.querySelector("form")!);
    await new Promise((ok) => setTimeout(ok, 20));
    expect(XhrFalso.ultimo).toBeNull();
  });

  it("solo imágenes y Word antiguo: un consejo por cada tipo", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["sinpdf/foto.jpg", "sinpdf/escrito.doc", "sinpdf/leeme.txt.bak"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    const texto = textoDeAvisos().join(" ");
    expect(texto).toContain("Las imágenes no se leen: conviértalas a PDF.");
    expect(texto).toContain("Los .doc, .rtf y .odt no se leen: guárdelos como .docx o PDF.");
    expect(texto).not.toContain("comprimidos");
    expect(botonCrear().disabled).toBe(true);
  });

  it("con algo legible avisa de lo que se omite y deja crear", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["Exp/01PrimeraInstancia/001.pdf", "Exp/01PrimeraInstancia/002.docx", "Exp/01PrimeraInstancia/Tutela.zip", "Exp/01PrimeraInstancia/foto.png", "Exp/Thumbs.db"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(screen.getByText("Se leerán 2 de 5 archivos.")).toBeTruthy();
    expect(hayAviso(/No se leerán 2 archivos \(«foto\.png», «Tutela\.zip»\): se guardan con el caso, pero el sistema no los abre\. Solo se leen PDF/)).toBe(true);
    expect(botonCrear().disabled).toBe(false);
  });

  it("sin omitidos dice cuántos se leen, sin avisos", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["Exp/001.pdf", "Exp/002.pdf"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(screen.getByText("Se leerán los 2 archivos.")).toBeTruthy();
    expect(textoDeAvisos()).toEqual([]);
  });

  it("solo carpetas de segunda instancia: lo dice con el nombre de la carpeta", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["Caso/02SegundaInstancia/a.pdf", "Caso/02SegundaInstancia/b.pdf"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(hayAviso(/solo trae carpetas de segunda instancia \(«02SegundaInstancia»\), que no se leen/)).toBe(true);
    expect(botonCrear().disabled).toBe(true);
  });

  it("varias carpetas a la vez: no las mezcla en un caso «caso» sin avisar", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["Expediente A/001.pdf", "Expediente B/001.pdf", "Expediente B/002.pdf"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(hayAviso(/Eligió 2 carpetas distintas \(«Expediente A», «Expediente B»\) y se mezclarían en un solo caso\. Suelte una carpeta por caso/)).toBe(true);
    expect(botonCrear().disabled).toBe(true);
  });

  it("la primera y la segunda instancia hermanas son un solo caso, no varias carpetas", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["01PrimeraInstancia/C01/001.pdf", "02SegundaInstancia/x.pdf"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(textoDeAvisos().filter((t) => /carpetas distintas/.test(t))).toEqual([]);
    expect(botonCrear().disabled).toBe(false);
  });

  it("más de 1000 archivos: avisa antes de subir, en español y con el tope", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, Array.from({ length: 1001 }, (_, i) => `Documentos/f${i}.txt`));
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(hayAviso(/Eligió 1\.?001 archivos y se admiten hasta 1000 por caso\. ¿Es la carpeta del expediente\?/)).toBe(true);
    expect(botonCrear().disabled).toBe(true);
  });

  it("exactamente 1000 archivos se aceptan", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, Array.from({ length: 1000 }, (_, i) => `Documentos/f${i}.txt`));
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(textoDeAvisos().filter((t) => /se admiten hasta/.test(t))).toEqual([]);
    expect(botonCrear().disabled).toBe(false);
  });

  it("un nombre de archivo de más de 255 bytes se señala por su nombre", async () => {
    const largo = `${"ñ".repeat(128)}.pdf`;
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, [`Exp/${largo}`]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(hayAviso(/es demasiado largo: un archivo o una carpeta admite hasta 255 bytes \(una letra con tilde ocupa 2\)/)).toBe(true);
    expect(botonCrear().disabled).toBe(true);
  });

  it("el nombre del caso no pasa de 150 caracteres", async () => {
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["Exp/001.pdf"]);
    const campo = (await screen.findByLabelText("Nombre del caso (opcional)")) as HTMLInputElement;
    expect(campo.maxLength).toBe(150);
  });
});

describe("el árbol dice lo mismo que hará el servidor", () => {
  const arbol = () => screen.getByRole("list", { name: "Contenido de la carpeta" });

  it.each(["Fallo segunda instancia 2026-00412", "Tutela Juzgado Penal del Circuito de Cali", "02SegundaInstancia"])(
    "la carpeta raíz «%s» no se marca como ignorada y se ve su contenido",
    async (raiz) => {
      simularFetch({});
      const { container } = render(<NuevoCaso />);
      elegirRutas(container, [`${raiz}/C01Principal/001.pdf`, `${raiz}/C01Principal/002.pdf`]);
      await screen.findByRole("heading", { name: "Carpeta lista" });
      expect(within(arbol()).queryByText(/no se lee/)).toBeNull();
      expect(within(arbol()).getByText("001.pdf")).toBeTruthy();
      expect(within(arbol()).getByText("002.pdf")).toBeTruthy();
      expect(screen.getByText("Se leerán los 2 archivos.")).toBeTruthy();
    },
  );

  it("la carpeta de segunda instancia hermana de la primera sí se marca como «no se lee», con su número de archivos", async () => {
    simularFetch({});
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["Tutela/01PrimeraInstancia/001.pdf", "Tutela/02SegundaInstancia/a.pdf", "Tutela/02SegundaInstancia/b/c.pdf"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(within(arbol()).getByText("no se lee · 2 archivos")).toBeTruthy();
    expect(within(arbol()).getAllByText(/no se lee/)).toHaveLength(1);
  });

  it("una subcarpeta con «segunda» dentro de la primera instancia se lee, como hace el servidor", async () => {
    simularFetch({});
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["T/01PrimeraInstancia/C01/001.pdf", "T/01PrimeraInstancia/Anexos segunda/002.pdf"]);
    await screen.findByRole("heading", { name: "Carpeta lista" });
    expect(within(arbol()).queryByText(/no se lee/)).toBeNull();
    expect(screen.getByText("Se leerán los 2 archivos.")).toBeTruthy();
  });
});

describe("un archivo que cambió después de elegirlo (#31)", () => {
  it("lo nombra, vuelve a pedir la carpeta y no manda nada al servidor ni lo achaca a la red", async () => {
    const llamadas = simularFetch({});
    const { container } = render(<NuevoCaso />);
    elegir(container, [archivoDe("Exp/001.pdf"), archivoIlegible("Exp/C01Principal/005.pdf")]);
    fireEvent.input(await screen.findByLabelText("Nombre del caso (opcional)"), { target: { value: "Mi tutela" } });
    await crear();
    expect((await screen.findByRole("alert")).textContent).toBe(mensajeArchivoIlegible("Exp/C01Principal/005.pdf"));
    expect(screen.getByRole("alert").textContent).not.toMatch(/conexión al servidor|No se pudo conectar/);
    expect(screen.getByRole("button", { name: "Elegir carpeta" })).toBeTruthy();
    expect(XhrFalso.ultimo).toBeNull();
    expect(llamadas).toEqual([]);

    elegirRutas(container, ["Exp/001.pdf", "Exp/C01Principal/005.pdf"]);
    expect(((await screen.findByLabelText("Nombre del caso (opcional)")) as HTMLInputElement).value).toBe("Mi tutela");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("si falla durante el envío sin respuesta del servidor y un archivo ya no se lee, dice cuál; si todos se leen, dice que puede ser la conexión", async () => {
    simularFetch({});
    const { container } = render(<NuevoCaso />);
    const roto = archivoDe("Exp/C01Principal/005.pdf");
    elegir(container, [archivoDe("Exp/001.pdf"), roto]);
    await crear();
    await waitFor(() => expect(XhrFalso.ultimo).not.toBeNull());
    Object.defineProperty(roto, "slice", {
      value: () => ({ arrayBuffer: () => Promise.reject(new DOMException("changed", "NotReadableError")) }),
    });
    act(() => XhrFalso.ultimo!.fallarRed());
    expect((await screen.findByRole("alert")).textContent).toBe(mensajeArchivoIlegible("Exp/C01Principal/005.pdf"));

    elegirRutas(container, ["Exp/001.pdf", "Exp/002.pdf"]);
    XhrFalso.ultimo = null;
    await crear();
    await waitFor(() => expect(XhrFalso.ultimo).not.toBeNull());
    act(() => XhrFalso.ultimo!.fallarRed());
    expect((await screen.findByRole("alert")).textContent).toBe(MENSAJE_SUBIDA_SIN_RESPUESTA);
    expect(screen.getByRole("button", { name: "Crear caso y revisar documentos" })).toBeTruthy();
  });

  it("al soltar una carpeta que el navegador no puede leer no muestra el texto crudo en inglés", async () => {
    simularFetch({});
    render(<NuevoCaso />);
    const raiz = {
      isFile: false,
      isDirectory: true,
      fullPath: "/x",
      createReader: () => ({
        readEntries: (_ok: unknown, mal: (e: unknown) => void) => mal(new DOMException("A URI supplied to the API was malformed", "EncodingError")),
      }),
    };
    fireEvent.dragEnter(document, { dataTransfer: { types: ["Files"] } });
    fireEvent.drop(document, { dataTransfer: { types: ["Files"], items: [{ kind: "file", webkitGetAsEntry: () => raiz }], files: [] } });
    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toMatch(/^No se pudo leer la carpeta que soltó: algún archivo no se puede abrir/);
    expect(alerta.textContent).not.toMatch(/URI|malformed/);
  });
});

describe("expediente que ya está cargado (#33)", () => {
  const repetido = { id: "tutela-1", nombre: "Tutela 1", motivo: "archivos" } as const;

  it("avisa antes de crear, ofrece abrir el existente y solo crea otro si se confirma", async () => {
    const llamadas = simularFetch({
      "POST /api/casos/repetidos": () => json({ repetidos: [repetido] }),
      "POST /api/casos/tutela-1-2/run": () => json({ job_id: "j1" }),
    });
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["T/a.pdf", "T/b.pdf"]);
    fireEvent.input(await screen.findByLabelText("Nombre del caso (opcional)"), { target: { value: "Tutela 1" } });
    await crear();

    expect(await screen.findByText("Parece que este expediente ya está cargado")).toBeTruthy();
    expect(hayAviso(/Ya hay un caso con los mismos archivos: «Tutela 1»\. Si es el mismo expediente, ábralo en lugar de crear otro/)).toBe(true);
    expect(screen.getByRole("link", { name: "Abrir «Tutela 1»" }).getAttribute("href")).toBe("#/segunda/tutela-1/documentos");
    expect(XhrFalso.ultimo).toBeNull();
    expect(llamadas.find((l) => l.ruta === "/api/casos/repetidos")?.cuerpo).toEqual({
      nombre: "Tutela 1",
      archivos: [
        { ruta: "T/a.pdf", tam: 1 },
        { ruta: "T/b.pdf", tam: 1 },
      ],
    });

    await crear();
    await waitFor(() => expect(XhrFalso.ultimo).not.toBeNull());
    expect(llamadas.filter((l) => l.ruta === "/api/casos/repetidos")).toHaveLength(1);
    act(() => XhrFalso.ultimo!.responder(200, { id: "tutela-1-2", n_insumos: 2 }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/tutela-1-2/documentos"));
  });

  it("cambiar el nombre vuelve a comprobar", async () => {
    let n = 0;
    const llamadas = simularFetch({
      "POST /api/casos/repetidos": () => json({ repetidos: n++ === 0 ? [{ ...repetido, motivo: "nombre" }] : [] }),
    });
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["T/a.pdf"]);
    fireEvent.input(await screen.findByLabelText("Nombre del caso (opcional)"), { target: { value: "Tutela 1" } });
    await crear();
    expect(await screen.findByText(/Ya hay un caso con el mismo nombre: «Tutela 1»/)).toBeTruthy();
    fireEvent.input(screen.getByLabelText("Nombre del caso (opcional)"), { target: { value: "Tutela 7" } });
    expect(screen.queryByText("Parece que este expediente ya está cargado")).toBeNull();
    await crear();
    await waitFor(() => expect(XhrFalso.ultimo).not.toBeNull());
    expect(llamadas.filter((l) => l.ruta === "/api/casos/repetidos")).toHaveLength(2);
  });

  it("si la comprobación falla, sube igual: el aviso nunca bloquea", async () => {
    simularFetch({ "POST /api/casos/repetidos": () => json({ detail: "no" }, 500) });
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["T/a.pdf"]);
    await crear();
    await waitFor(() => expect(XhrFalso.ultimo).not.toBeNull());
    expect(screen.queryByText("Parece que este expediente ya está cargado")).toBeNull();
  });

  it("sin repetidos sube sin avisos", async () => {
    simularFetch({ "POST /api/casos/repetidos": () => json({ repetidos: [] }) });
    const { container } = render(<NuevoCaso />);
    elegirRutas(container, ["T/a.pdf"]);
    await crear();
    await waitFor(() => expect(XhrFalso.ultimo).not.toBeNull());
    expect(textoDeAvisos().filter((t) => /ya está cargado|Ya hay un caso/.test(t))).toEqual([]);
  });
});

describe("cancelar o salir mientras se guarda (#122)", () => {
  async function subiendo(contenedor: Element) {
    elegirRutas(contenedor, ["T/a.pdf", "T/b.pdf"]);
    await crear();
    await waitFor(() => expect(XhrFalso.ultimo).not.toBeNull());
    return XhrFalso.ultimo!;
  }

  const enlaceAfuera = () => {
    const enlace = document.createElement("a");
    enlace.href = "#/otra";
    enlace.textContent = "Ir a otra página";
    document.body.append(enlace);
    return enlace;
  };

  it("cancelar antes de que termine de enviarse lo dice y no deja un caso a medias", async () => {
    simularFetch({});
    const { container } = render(<NuevoCaso />);
    const xhr = await subiendo(container);
    act(() => xhr.progreso(40, 100));
    fireEvent.click(await screen.findByRole("button", { name: "Cancelar" }));
    expect(xhr.abortado).toBe(true);
    expect(await screen.findByRole("button", { name: "Elegir otra carpeta" })).toBeTruthy();
    expect(toasts.value.map((t) => t.texto)).toEqual(["Subida cancelada. No se creó ningún caso."]);
  });

  it("con todo enviado ya no ofrece cancelar: dice que el caso se creará de todos modos", async () => {
    simularFetch({});
    const { container } = render(<NuevoCaso />);
    const xhr = await subiendo(container);
    act(() => xhr.progreso(100, 100));
    expect(await screen.findByText("Guardando los archivos en el servidor…")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancelar" })).toBeNull();
    expect(screen.getByText("Ya se envió: el caso se creará de todos modos.")).toBeTruthy();
  });

  it("salir a otra página durante el envío pide confirmación; quedarse sigue subiendo", async () => {
    simularFetch({});
    const { container, unmount } = render(<NuevoCaso />);
    const xhr = await subiendo(container);
    act(() => xhr.progreso(30, 100));
    const enlace = enlaceAfuera();
    try {
      fireEvent.click(enlace);
      expect(location.hash).toBe("");
      const dialogo = await screen.findByRole("dialog", { hidden: true });
      expect(within(dialogo).getByText("Si sale ahora se cancela la subida y no se crea ningún caso.")).toBeTruthy();
      fireEvent.click(within(dialogo).getByRole("button", { name: "Seguir aquí", hidden: true }));
      await waitFor(() => expect(screen.queryByText(/se cancela la subida/)).toBeNull());
      expect(xhr.abortado).toBe(false);

      fireEvent.click(enlace);
      fireEvent.click(await screen.findByRole("button", { name: "Salir y cancelar la subida", hidden: true }));
      await waitFor(() => expect(location.hash).toBe("#/otra"));
      unmount();
      expect(xhr.abortado).toBe(true);
    } finally {
      enlace.remove();
    }
  });

  it("salir con todo enviado no aborta: el caso se crea y se avisa al terminar", async () => {
    const llamadas = simularFetch({ "POST /api/casos/c-9/run": () => json({ job_id: "j9" }) });
    const { container, unmount } = render(<NuevoCaso />);
    const xhr = await subiendo(container);
    act(() => xhr.progreso(100, 100));
    await screen.findByText("Guardando los archivos en el servidor…");
    const enlace = enlaceAfuera();
    try {
      fireEvent.click(enlace);
      const dialogo = await screen.findByRole("dialog", { hidden: true });
      expect(within(dialogo).getByText(/ya se enviaron y el servidor está guardando el caso: se creará de todos modos/)).toBeTruthy();
      fireEvent.click(within(dialogo).getByRole("button", { name: "Salir de todos modos", hidden: true }));
      await waitFor(() => expect(location.hash).toBe("#/otra"));
    } finally {
      enlace.remove();
    }
    unmount();
    expect(xhr.abortado).toBe(false);

    const version = versionCasos.value;
    act(() => xhr.responder(200, { id: "c-9", n_insumos: 2 }));
    await waitFor(() => expect(toasts.value.map((t) => t.texto)).toEqual(["Caso «T» creado con 2 archivos."]));
    await waitFor(() => expect(llamadas.some((l) => l.ruta === "/api/casos/c-9/run")).toBe(true));
    await waitFor(() => expect(versionCasos.value).toBe(version + 1));
    expect(location.hash).toBe("#/otra");
  });

  it("al terminar la subida navega al caso sin que la guardia de salida se lo impida", async () => {
    simularFetch({ "POST /api/casos/c-1/run": () => json({ job_id: "j1" }) });
    const { container } = render(<NuevoCaso />);
    const xhr = await subiendo(container);
    act(() => xhr.responder(200, { id: "c-1", n_insumos: 2 }));
    await waitFor(() => expect(location.hash).toBe("#/segunda/c-1/documentos"));
    expect(screen.queryByText("La subida sigue en curso")).toBeNull();
  });
});
