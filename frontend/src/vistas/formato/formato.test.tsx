import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FormatoCuerpo, FormatoRespuesta } from "../../api/contrato";
import { toasts } from "../../estado";
import { coincidir, navegar, ruta } from "../../rutas";
import Formato from "./index";
import { mensajeServidor } from "../../api/cliente";
import { CAMPOS_MOCK, DOCUMENTOS_MOCK, VALORES_MOCK } from "./mock";

interface Llamada {
  metodo: string;
  ruta: string;
  cuerpo: FormatoCuerpo | undefined;
}

const respuestaBase = (): FormatoRespuesta => ({
  campos: CAMPOS_MOCK,
  valores: structuredClone(VALORES_MOCK),
  plantilla_gen: "B",
  documentos: DOCUMENTOS_MOCK,
  version: "v1",
  aviso: null,
});

const json = (cuerpo: unknown, estado = 200) =>
  new Response(JSON.stringify(cuerpo), { status: estado, headers: { "Content-Type": "application/json" } });

let llamadas: Llamada[] = [];

function simular(manejador: (llamada: Llamada) => Response | Promise<Response>) {
  llamadas = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const llamada: Llamada = {
        metodo: init?.method ?? "GET",
        ruta: url,
        cuerpo: typeof init?.body === "string" ? (JSON.parse(init.body) as FormatoCuerpo) : undefined,
      };
      llamadas.push(llamada);
      return manejador(llamada);
    }),
  );
}

const servidorNormal = () =>
  simular((l) => {
    if (l.metodo === "PUT" && l.cuerpo) return json({ ...respuestaBase(), valores: l.cuerpo.valores, plantilla_gen: l.cuerpo.plantilla_gen });
    return json(respuestaBase());
  });

async function montar() {
  const vista = render(<Formato />);
  await screen.findByRole("heading", { level: 2, name: "Despacho" });
  return vista;
}

const escribir = (etiqueta: string | RegExp, valor: string) => fireEvent.input(screen.getByLabelText(etiqueta), { target: { value: valor } });
const barra = () => screen.queryByRole("region", { name: "Cambios sin guardar" });
const marco = () => screen.getByRole("region", { name: /^Vista previa:/ });
const marcados = (clave: string) => Array.from(marco().querySelectorAll<HTMLElement>("[data-c]")).filter((el) => el.dataset.c === clave);

beforeEach(() => {
  toasts.value = [];
  history.replaceState(null, "", "/");
  ruta.value = coincidir("");
  servidorNormal();
});

afterEach(() => {
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

describe("Formato de documentos", () => {
  it("genera el formulario desde el catálogo, con los tres tipos de campo", async () => {
    await montar();
    for (const grupo of ["Despacho", "Firmas", "Contacto", "Cierres y pies de página"]) {
      expect(screen.getByRole("heading", { level: 2, name: grupo })).toBeTruthy();
    }
    expect(screen.getByLabelText("Nombre del juez").tagName).toBe("INPUT");
    expect(screen.getByLabelText("Nombre del despacho (encabezado del fallo)").tagName).toBe("TEXTAREA");
    const lista = screen.getByRole("group", { name: "Líneas del juzgado en la firma de los correos" });
    expect(within(lista).getAllByRole("textbox")).toHaveLength(2);
    expect((screen.getByRole("radio", { name: /Generación B/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText(/Los casos nuevos usan el formato guardado automáticamente/)).toBeTruthy();
    expect(barra()).toBeNull();
    const pestanas = within(screen.getByRole("group", { name: "Documento de la vista previa" })).getAllByRole("button");
    expect(pestanas.map((b) => b.textContent)).toEqual(["Fallo", "Auto", "Oficio", "Correos", "Formato de calidad"]);
    expect(pestanas[0]?.getAttribute("aria-pressed")).toBe("true");
  });

  it("no muestra ningún aviso del archivo cuando el formato guardado se leyó bien", async () => {
    await montar();
    expect(screen.queryByText("Archivo del formato guardado")).toBeNull();
  });

  it("avisa, con la razón del servidor, que el archivo guardado no se pudo leer y lo que se muestra es de fábrica", async () => {
    const aviso = "El archivo del formato guardado (.formato.json) no se pudo leer: no es un JSON válido (línea 12, columna 3). Mientras no se corrija, la aplicación usa los datos que trae de fábrica.";
    simular(() => json({ ...respuestaBase(), aviso }));
    await montar();
    expect(screen.getByText("Archivo del formato guardado")).toBeTruthy();
    expect(screen.getByText(/\(\.formato\.json\) no se pudo leer: no es un JSON válido \(línea 12, columna 3\)/)).toBeTruthy();
    expect(barra()).toBeNull();
  });

  it("al guardar sobre un archivo ilegible muestra lo que dijo el servidor: se guardó y dónde quedó la copia", async () => {
    const aviso = "El archivo del formato guardado (.formato.json) no se pudo leer: está vacío.";
    const copia = "Se guardó el formato. El archivo anterior no se podía leer: se conservó una copia como «.formato.json.20261219T150000Z.bak» en la carpeta de casos del servidor.";
    simular((l) => {
      if (l.metodo === "PUT" && l.cuerpo) return json({ ...respuestaBase(), valores: l.cuerpo.valores, plantilla_gen: l.cuerpo.plantilla_gen, aviso: copia });
      return json({ ...respuestaBase(), aviso });
    });
    await montar();
    expect(screen.getByText(/está vacío/)).toBeTruthy();
    escribir("Nombre del juez", "Ana Pérez");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await screen.findByText(/se conservó una copia como «\.formato\.json\.20261219T150000Z\.bak»/);
    expect(screen.queryByText(/está vacío/)).toBeNull();
    expect(barra()).toBeNull();
  });

  it("deja el título y las migas al panel de configuración", async () => {
    await montar();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Migas de pan" })).toBeNull();
    expect(screen.getByText(/Lo que escriba aquí aparece en el fallo/)).toBeTruthy();
  });

  it("arma la vista previa con los valores en edición y muestra la barra de cambios", async () => {
    await montar();
    escribir("Nombre del juez", "Ana Pérez");
    expect(marcados("juez")[0]?.textContent).toBe("ANA PÉREZ");
    const b = barra();
    expect(b).not.toBeNull();
    expect(within(b as HTMLElement).getByText(/Se aplican a los casos nuevos/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Descartar" }));
    expect(barra()).toBeNull();
    expect((screen.getByLabelText("Nombre del juez") as HTMLInputElement).value).toBe(VALORES_MOCK.juez);
    expect(marcados("juez")[0]?.textContent).toBe(VALORES_MOCK.juez);
  });

  it("resalta el campo enfocado y cambia al documento donde aparece", async () => {
    await montar();
    fireEvent.focus(screen.getByLabelText("Nombre del juez"));
    expect(marcados("juez")[0]?.classList.contains("foco")).toBe(true);

    fireEvent.focus(screen.getByLabelText("Correo electrónico del despacho"));
    const pestanas = screen.getByRole("group", { name: "Documento de la vista previa" });
    expect(within(pestanas).getByRole("button", { name: "Correos" }).getAttribute("aria-pressed")).toBe("true");
    expect(marcados("correo")[0]?.classList.contains("foco")).toBe(true);
    expect(marcados("juez")[0]?.classList.contains("foco")).toBe(false);
  });

  it("permite saltar a un documento desde «Aparece en»", async () => {
    await montar();
    const grupo = screen.getByRole("group", { name: "Documentos donde aparece: Cargo del evaluador" });
    fireEvent.click(within(grupo).getByRole("button", { name: "Formato de calidad" }));
    expect(marcados("cargo_evaluador")[0]?.classList.contains("foco")).toBe(true);
  });

  it("cambia la plantilla, vuelve al fallo y avisa si el campo enfocado no aplica", async () => {
    await montar();
    fireEvent.focus(screen.getByLabelText("Pie de página del fallo (plantilla A)"));
    expect(screen.getByText(/no aparece en esta vista previa con la plantilla B/)).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: /Generación A/ }));
    expect(barra()).not.toBeNull();
    expect(marcados("pie")).toHaveLength(2);
    expect(marcados("pie_fallo")).toHaveLength(0);
  });

  it("guarda el formato completo y reemplaza el estado con la respuesta", async () => {
    await montar();
    escribir("Ciudad", "Bogotá");
    fireEvent.click(screen.getByRole("radio", { name: /Generación A/ }));
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));

    await waitFor(() => expect(barra()).toBeNull());
    const put = llamadas.find((l) => l.metodo === "PUT");
    expect(put?.ruta).toBe("/api/formato");
    expect(put?.cuerpo?.plantilla_gen).toBe("A");
    expect(put?.cuerpo?.valores.ciudad).toBe("Bogotá");
    expect(Object.keys(put?.cuerpo?.valores ?? {}).sort()).toEqual(Object.keys(VALORES_MOCK).sort());
    const toast = toasts.value.find((t) => t.texto.startsWith("Formato guardado"));
    expect(toast?.texto).toMatch(/paso «Documentos», antes de «Iniciar redacción»/);
    expect(toast?.tipo).toBe("ok");
    expect((screen.getByLabelText("Ciudad") as HTMLInputElement).value).toBe("Bogotá");
  });

  it("muestra los errores 422 por campo, enfoca el primero y los limpia al editar", async () => {
    simular((l) =>
      l.metodo === "PUT"
        ? json({ detail: { errores: [{ campo: "ciudad", mensaje: "debe ser texto." }, { campo: "pie_fallo.1", mensaje: "tiene un valor no válido." }, { campo: "", mensaje: "no es un JSON válido." }] } }, 422)
        : json(respuestaBase()),
    );
    await montar();
    escribir("Nombre del juez", "Ana");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));

    const ciudad = (await screen.findByLabelText("Ciudad")) as HTMLInputElement;
    await waitFor(() => expect(ciudad.getAttribute("aria-invalid")).toBe("true"));
    expect(screen.getByText("Debe ser texto.").id).toBe("f-ciudad-error");
    expect(ciudad.getAttribute("aria-describedby")).toContain("f-ciudad-error");
    expect(screen.getByText("Línea 2: tiene un valor no válido.").id).toBe("f-pie_fallo-error-1");
    expect(screen.getByRole("alert").textContent).toContain("No es un JSON válido.");
    await waitFor(() => expect(document.activeElement).toBe(ciudad));
    expect(barra()).not.toBeNull();

    escribir("Ciudad", "Cali");
    expect(screen.queryByText("Debe ser texto.")).toBeNull();
    expect(ciudad.getAttribute("aria-invalid")).toBeNull();
  });

  it("muestra el error de guardado que no es de validación sin perder los cambios", async () => {
    simular((l) => (l.metodo === "PUT" ? json({ detail: "Disco lleno" }, 500) : json(respuestaBase())));
    await montar();
    escribir("Ciudad", "Cali");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Disco lleno");
    expect(barra()).not.toBeNull();
    expect((screen.getByLabelText("Ciudad") as HTMLInputElement).value).toBe("Cali");
  });

  it("ofrece reintentar cuando falla la carga", async () => {
    let intentos = 0;
    simular(() => (++intentos === 1 ? json({ detail: "Servidor caído" }, 503) : json(respuestaBase())));
    render(<Formato />);
    expect((await screen.findByRole("alert")).textContent).toContain("Servidor caído");
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    await screen.findByRole("heading", { level: 2, name: "Despacho" });
    expect(intentos).toBe(2);
  });
});

describe("editor de listas", () => {
  const lista = () => screen.getByRole("group", { name: "Líneas del juzgado en la firma de los correos" });
  const valoresLista = () => within(lista()).getAllByRole("textbox").map((i) => (i as HTMLInputElement).value);

  it("agrega, reordena y quita líneas con foco y nombres accesibles", async () => {
    await montar();
    fireEvent.click(within(lista()).getByRole("button", { name: "Agregar línea" }));
    expect(valoresLista()).toEqual(["Juzgado 3 Penal del Circuito con Funciones", "de Conocimiento de Medellín", ""]);
    await waitFor(() => expect(document.activeElement).toBe(within(lista()).getAllByRole("textbox")[2]));

    fireEvent.input(within(lista()).getAllByRole("textbox")[2] as HTMLElement, { target: { value: "Tercera" } });
    fireEvent.click(within(lista()).getByRole("button", { name: "Subir línea 3 de Líneas del juzgado en la firma de los correos" }));
    expect(valoresLista()).toEqual(["Juzgado 3 Penal del Circuito con Funciones", "Tercera", "de Conocimiento de Medellín"]);
    expect(within(lista()).getByRole("button", { name: "Subir línea 1 de Líneas del juzgado en la firma de los correos" }).hasAttribute("disabled")).toBe(true);

    fireEvent.click(within(lista()).getByRole("button", { name: "Quitar línea 1 de Líneas del juzgado en la firma de los correos" }));
    expect(valoresLista()).toEqual(["Tercera", "de Conocimiento de Medellín"]);
    expect(barra()).not.toBeNull();
    expect(marcados("firma_correo")[0]?.innerHTML).toBe("Tercera<br>de Conocimiento de Medellín");
  });

  it("refleja las líneas en la vista previa y descarta las vacías al guardar", async () => {
    await montar();
    fireEvent.click(within(lista()).getByRole("button", { name: "Agregar línea" }));
    fireEvent.input(within(lista()).getAllByRole("textbox")[0] as HTMLElement, { target: { value: "Cambiada" } });
    fireEvent.click(within(screen.getByRole("group", { name: "Documento de la vista previa" })).getByRole("button", { name: "Correos" }));
    expect(marcados("firma_correo")[0]?.textContent).toContain("Cambiada");

    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await waitFor(() => expect(barra()).toBeNull());
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo?.valores.firma_correo).toEqual(["Cambiada", "de Conocimiento de Medellín"]);
  });
});

describe("guardia de salida", () => {
  const enlaceExterno = () => {
    const a = document.createElement("a");
    a.href = "#/segunda";
    a.textContent = "Ir a los casos";
    document.body.append(a);
    return a;
  };

  it("pide confirmación al seguir un enlace con cambios sin guardar", async () => {
    await montar();
    escribir("Ciudad", "Cali");
    const enlace = enlaceExterno();
    fireEvent.click(enlace);
    expect(location.hash).toBe("");
    const dialogo = await screen.findByRole("dialog", { hidden: true });
    expect(within(dialogo).getByText(/pierde los cambios/)).toBeTruthy();

    fireEvent.click(within(dialogo).getByRole("button", { name: "Seguir editando", hidden: true }));
    await waitFor(() => expect(screen.queryByText(/pierde los cambios/)).toBeNull());
    expect(location.hash).toBe("");

    fireEvent.click(enlace);
    fireEvent.click(await screen.findByRole("button", { name: "Salir sin guardar", hidden: true }));
    await waitFor(() => expect(location.hash).toBe("#/segunda"));
    enlace.remove();
  });

  it("no interviene sin cambios", async () => {
    await montar();
    const enlace = enlaceExterno();
    fireEvent.click(enlace);
    await waitFor(() => expect(location.hash).toBe("#/segunda"));
    expect(screen.queryByText(/pierde los cambios/)).toBeNull();
    enlace.remove();
  });

  it("pide confirmación ante una navegación programática, como cerrar la configuración", async () => {
    await montar();
    escribir("Ciudad", "Cali");
    await waitFor(() => expect(barra()).not.toBeNull());
    await act(async () => {
      navegar("#/segunda");
    });
    expect(location.hash).toBe("");
    expect(await screen.findByText(/pierde los cambios/)).toBeTruthy();

    fireEvent.click(await screen.findByRole("button", { name: "Salir sin guardar", hidden: true }));
    await waitFor(() => expect(location.hash).toBe("#/segunda"));
  });

  it("cancela las navegaciones del historial cuando el navegador lo permite", async () => {
    const navegacion = new EventTarget();
    Object.defineProperty(window, "navigation", { value: navegacion, configurable: true });
    try {
      await montar();
      escribir("Ciudad", "Cali");
      await waitFor(() => expect(barra()).not.toBeNull());
      const intentar = (cancelable: boolean, url = "http://localhost:3000/#/segunda", sameDocument = true, navigationType = "push") => {
        const evento = Object.assign(new Event("navigate", { cancelable }), { destination: { url, sameDocument }, navigationType });
        navegacion.dispatchEvent(evento);
        return evento.defaultPrevented;
      };
      await act(async () => {
        expect(intentar(false)).toBe(false);
        expect(intentar(true, "http://localhost:3000/otra", false)).toBe(false);
        expect(intentar(true, "http://localhost:3000/#/configuracion/ia", true, "replace")).toBe(false);
        expect(intentar(true)).toBe(true);
      });
      expect(await screen.findByText(/pierde los cambios/)).toBeTruthy();

      fireEvent.click(await screen.findByRole("button", { name: "Salir sin guardar", hidden: true }));
      await waitFor(() => expect(location.hash).toBe("#/segunda"));
    } finally {
      Reflect.deleteProperty(window, "navigation");
    }
  });

  it("avisa antes de cerrar la pestaña solo con cambios", async () => {
    await montar();
    const sin = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(sin);
    expect(sin.defaultPrevented).toBe(false);

    escribir("Ciudad", "Cali");
    const con = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(con);
    expect(con.defaultPrevented).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Descartar" }));
    const despues = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(despues);
    expect(despues.defaultPrevented).toBe(false);
  });
});


describe("campos obligatorios, líneas largas y avisos de guardado", () => {
  const caja = (etiqueta: string) => screen.getByLabelText(etiqueta) as HTMLInputElement;
  const lineasDe = (etiqueta: string) => within(screen.getByRole("group", { name: etiqueta })).getAllByRole("textbox") as HTMLInputElement[];

  it("marca los datos obligatorios, no los opcionales, y lo explica", async () => {
    await montar();
    for (const etiqueta of ["Ciudad", "Nombre del juez", "Nombre del escribiente", "Nombre del despacho (encabezado del fallo)"]) {
      expect(caja(etiqueta).getAttribute("aria-required")).toBe("true");
    }
    for (const etiqueta of ["Correo electrónico del despacho", "Pie de página del fallo (plantilla A)", "Teléfono en la firma de los correos"]) {
      expect(caja(etiqueta).getAttribute("aria-required")).toBeNull();
    }
    expect(screen.getByLabelText("Ciudad").closest(".fmt-campo")?.querySelector(".fmt-obligatorio")?.textContent).toBe("*");
    expect(screen.getByLabelText("Correo electrónico del despacho").closest(".fmt-campo")?.querySelector(".fmt-obligatorio")).toBeNull();
    expect(screen.getByText(/son obligatorios: sin ellos los documentos saldrían con un hueco/)).toBeTruthy();
  });

  it("muestra el motivo de un dato obligatorio vacío que rechaza el servidor y enfoca ese campo", async () => {
    simular((l) =>
      l.metodo === "PUT"
        ? json({ detail: { errores: [{ campo: "ciudad", mensaje: "no puede quedar vacío: sin este dato, los documentos donde aparece saldrían con un hueco." }] } }, 422)
        : json(respuestaBase()),
    );
    await montar();
    escribir("Ciudad", "   ");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    expect(await screen.findByText(/^No puede quedar vacío: sin este dato/)).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(caja("Ciudad")));
    expect(screen.getByRole("alert").textContent).toContain("cada uno dice qué corregir");
  });

  it("marca solo la línea larga, dice cuál es y cuánto tiene, y la enfoca", async () => {
    simular((l) =>
      l.metodo === "PUT"
        ? json({ detail: { errores: [{ campo: "pie_fallo.1", mensaje: "debe tener como máximo 200 caracteres; tiene 201." }, { campo: "pie_fallo.2", mensaje: "debe tener como máximo 200 caracteres; tiene 300." }] } }, 422)
        : json(respuestaBase()),
    );
    await montar();
    escribir("Nombre del juez", "Ana");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    const mensaje = await screen.findByText("Línea 2: debe tener como máximo 200 caracteres; tiene 201.");
    expect(screen.getAllByText(/debe tener como máximo 200 caracteres/)).toHaveLength(2);
    const lineas = lineasDe("Pie de página del fallo (plantilla B)");
    expect(lineas.map((i) => i.getAttribute("aria-invalid"))).toEqual([null, "true", "true"]);
    expect(lineas[1]?.getAttribute("aria-describedby")).toBe(mensaje.id);
    await waitFor(() => expect(document.activeElement).toBe(lineas[1]));
    escribir(/línea 2 de 3/, "corta");
    expect(screen.queryByText(/Línea 2: debe tener/)).toBeNull();
    expect(lineasDe("Pie de página del fallo (plantilla B)").map((i) => i.getAttribute("aria-invalid"))).toEqual([null, null, "true"]);
  });

  it("detecta una línea larga antes de enviar: no hay petición, solo esa línea queda marcada y hay un contador", async () => {
    await montar();
    const lista = within(screen.getByRole("group", { name: "Pie de página del auto" }));
    fireEvent.click(lista.getByRole("button", { name: "Agregar línea" }));
    const [primera, segunda, vacia] = lineasDe("Pie de página del auto");
    fireEvent.input(primera as HTMLElement, { target: { value: "x".repeat(250) } });
    fireEvent.input(segunda as HTMLElement, { target: { value: "ok corta" } });
    expect(vacia?.value).toBe("");
    expect(screen.getByText("250 de 200 caracteres: acórtelo")).toBeTruthy();
    expect(screen.queryByText(/\d+ de 200 caracteres/, { selector: "[id$=cuenta-1]" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    expect(await screen.findByText("Línea 1: debe tener como máximo 200 caracteres; tiene 250.")).toBeTruthy();
    expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
    expect(lineasDe("Pie de página del auto").map((i) => i.getAttribute("aria-invalid"))).toEqual(["true", null, null]);
    await waitFor(() => expect(document.activeElement).toBe(lineasDe("Pie de página del auto")[0]));
  });

  it("detecta un texto largo en un campo de una línea sin enviar nada", async () => {
    await montar();
    escribir("Nombre del juez", "j".repeat(501));
    expect(screen.getByText("501 de 500 caracteres: acórtelo")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    expect(await screen.findByText("Debe tener como máximo 500 caracteres; tiene 501.")).toBeTruthy();
    expect(llamadas.some((l) => l.metodo === "PUT")).toBe(false);
  });

  it("asigna el error al renglón correcto aunque haya una línea vacía antes", async () => {
    simular((l) =>
      l.metodo === "PUT" ? json({ detail: { errores: [{ campo: "pie_auto.0", mensaje: "es una prueba." }] } }, 422) : json(respuestaBase()),
    );
    await montar();
    const lista = within(screen.getByRole("group", { name: "Pie de página del auto" }));
    fireEvent.click(lista.getByRole("button", { name: "Agregar línea" }));
    const cajas = lineasDe("Pie de página del auto");
    fireEvent.input(cajas[0] as HTMLElement, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    expect(await screen.findByText("Línea 2: es una prueba.")).toBeTruthy();
    expect(lineasDe("Pie de página del auto").map((i) => i.getAttribute("aria-invalid"))).toEqual([null, "true", null]);
  });

  it("conserva lo que se escribe mientras se guarda y lo dice", async () => {
    let soltar: () => void = () => undefined;
    const espera = new Promise<void>((ok) => {
      soltar = ok;
    });
    simular(async (l) => {
      if (l.metodo === "PUT" && l.cuerpo) {
        await espera;
        return json({ ...respuestaBase(), valores: l.cuerpo.valores, plantilla_gen: l.cuerpo.plantilla_gen });
      }
      return json(respuestaBase());
    });
    await montar();
    escribir("Ciudad", "Pereira");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await waitFor(() => expect(llamadas.some((l) => l.metodo === "PUT")).toBe(true));
    escribir("Nombre del juez", "JUEZ ESCRITO MIENTRAS GUARDA");

    soltar();
    await waitFor(() => expect(toasts.value.length).toBeGreaterThan(0));
    expect(caja("Nombre del juez").value).toBe("JUEZ ESCRITO MIENTRAS GUARDA");
    expect(caja("Ciudad").value).toBe("Pereira");
    expect(barra()).not.toBeNull();
    const toast = toasts.value[0];
    expect(toast?.texto).toMatch(/mientras se guardaba/);
    expect(toast?.tipo).toBe("alerta");
    expect(llamadas.find((l) => l.metodo === "PUT")?.cuerpo?.valores.juez).toBe(VALORES_MOCK.juez);

    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await waitFor(() => expect(barra()).toBeNull());
    expect(llamadas.filter((l) => l.metodo === "PUT").at(-1)?.cuerpo?.valores.juez).toBe("JUEZ ESCRITO MIENTRAS GUARDA");
  });

  it("envía la versión que leyó y toma la que devuelve el servidor para el siguiente guardado", async () => {
    let n = 1;
    simular((l) => {
      if (l.metodo === "PUT" && l.cuerpo) return json({ ...respuestaBase(), valores: l.cuerpo.valores, plantilla_gen: l.cuerpo.plantilla_gen, version: `v${++n}` });
      return json(respuestaBase());
    });
    await montar();
    escribir("Nombre del juez", "UNO");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await waitFor(() => expect(barra()).toBeNull());
    escribir("Nombre del juez", "DOS");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await waitFor(() => expect(llamadas.filter((l) => l.metodo === "PUT")).toHaveLength(2));
    expect(llamadas.filter((l) => l.metodo === "PUT").map((l) => l.cuerpo?.version_base)).toEqual(["v1", "v2"]);
  });

  describe("cuando otra pestaña guardó antes", () => {
    const MENSAJE =
      "El formato cambió desde que abrió esta pantalla: otra pestaña u otra persona lo guardó. Sus cambios no se guardaron para no reemplazar los de esa persona.";
    const otraPestana = (cambios: Partial<typeof VALORES_MOCK>, plantilla: "A" | "B" = "B") => ({
      ...respuestaBase(),
      valores: { ...structuredClone(VALORES_MOCK), ...cambios },
      plantilla_gen: plantilla,
      version: "v2",
    });

    function servidorConOtraPestana(vigente: ReturnType<typeof otraPestana>) {
      let guardado = false;
      simular((l) => {
        if (l.metodo === "PUT" && l.cuerpo) {
          if (!guardado && l.cuerpo.version_base !== vigente.version) {
            guardado = true;
            return json({ detail: { codigo: "formato_cambiado", mensaje: MENSAJE } }, 409);
          }
          return json({ ...vigente, valores: l.cuerpo.valores, plantilla_gen: l.cuerpo.plantilla_gen, version: "v3" });
        }
        return json(guardado ? vigente : respuestaBase());
      });
    }

    it("no da por guardado lo que no se guardó: conserva lo suyo, trae lo de la otra pestaña y lo dice", async () => {
      servidorConOtraPestana(otraPestana({ juez: "JUEZ NUEVO DESDE PESTAÑA B" }));
      await montar();
      escribir("Ciudad", "Pereira");
      fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));

      const aviso = await screen.findByText("El formato cambió desde otra pestaña");
      const alerta = aviso.closest(".aviso") as HTMLElement;
      expect(alerta.textContent).toContain(MENSAJE);
      expect(alerta.textContent).toContain("con sus cambios encima: revíselos y guárdelos de nuevo");
      expect(alerta.textContent).not.toContain("También cambió");
      expect(caja("Ciudad").value).toBe("Pereira");
      expect(caja("Nombre del juez").value).toBe("JUEZ NUEVO DESDE PESTAÑA B");
      expect(barra()).not.toBeNull();
      expect(toasts.value).toEqual([]);

      fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
      await waitFor(() => expect(barra()).toBeNull());
      const puts = llamadas.filter((l) => l.metodo === "PUT");
      expect(puts.map((l) => l.cuerpo?.version_base)).toEqual(["v1", "v2"]);
      expect(puts[1]?.cuerpo?.valores).toMatchObject({ ciudad: "Pereira", juez: "JUEZ NUEVO DESDE PESTAÑA B" });
      expect(screen.queryByText("El formato cambió desde otra pestaña")).toBeNull();
      expect(toasts.value[0]?.tipo).toBe("ok");
    });

    it("lo que se escribe mientras se trae el formato vigente tampoco se pierde", async () => {
      let soltar: () => void = () => {};
      const lectura = new Promise<void>((ok) => (soltar = ok));
      const vigente = otraPestana({ juez: "JUEZ NUEVO DESDE PESTAÑA B" });
      let chocado = false;
      simular(async (l) => {
        if (l.metodo === "PUT") {
          chocado = true;
          return json({ detail: { codigo: "formato_cambiado", mensaje: MENSAJE } }, 409);
        }
        if (chocado) {
          await lectura;
          return json(vigente);
        }
        return json(respuestaBase());
      });
      await montar();
      escribir("Ciudad", "Pereira");
      fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
      await waitFor(() => expect(llamadas.filter((l) => l.metodo === "GET")).toHaveLength(2));
      escribir("Nombre del despacho (encabezado del fallo)", "DESPACHO ESCRITO MIENTRAS SE TRAE LO VIGENTE");
      fireEvent.click(screen.getByRole("radio", { name: /Generación A/ }));

      soltar();
      await screen.findByText("El formato cambió desde otra pestaña");
      expect(caja("Ciudad").value).toBe("Pereira");
      expect(caja("Nombre del despacho (encabezado del fallo)").value).toBe("DESPACHO ESCRITO MIENTRAS SE TRAE LO VIGENTE");
      expect((screen.getByRole("radio", { name: /Generación A/ }) as HTMLInputElement).checked).toBe(true);
      expect(caja("Nombre del juez").value).toBe("JUEZ NUEVO DESDE PESTAÑA B");
      expect(barra()).not.toBeNull();
    });

    it("si las dos pestañas cambiaron el mismo dato, conserva el suyo y lo nombra", async () => {
      servidorConOtraPestana(otraPestana({ juez: "JUEZ DE LA OTRA PESTAÑA" }));
      await montar();
      escribir("Nombre del juez", "MI JUEZ");
      fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));

      const alerta = (await screen.findByText("El formato cambió desde otra pestaña")).closest(".aviso") as HTMLElement;
      expect(alerta.textContent).toContain("También cambió este dato en la otra pestaña: Nombre del juez. Se conservó lo suyo");
      expect(caja("Nombre del juez").value).toBe("MI JUEZ");
    });

    it("si la otra pestaña guardó justo lo que se había escrito, no deja cambios pendientes", async () => {
      servidorConOtraPestana(otraPestana({ ciudad: "Pereira" }));
      await montar();
      escribir("Ciudad", "Pereira");
      fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));

      const alerta = (await screen.findByText("El formato cambió desde otra pestaña")).closest(".aviso") as HTMLElement;
      expect(alerta.textContent).toContain("lo guardado ya incluye lo que usted había escrito");
      expect(barra()).toBeNull();
    });

    it("descartar quita el aviso y deja el formato vigente", async () => {
      servidorConOtraPestana(otraPestana({ juez: "JUEZ NUEVO DESDE PESTAÑA B" }));
      await montar();
      escribir("Ciudad", "Pereira");
      fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
      await screen.findByText("El formato cambió desde otra pestaña");
      fireEvent.click(screen.getByRole("button", { name: "Descartar" }));
      expect(screen.queryByText("El formato cambió desde otra pestaña")).toBeNull();
      expect(caja("Ciudad").value).toBe(VALORES_MOCK.ciudad);
      expect(caja("Nombre del juez").value).toBe("JUEZ NUEVO DESDE PESTAÑA B");
    });

    it("si no se puede leer el formato vigente, lo dice y no pierde lo escrito", async () => {
      simular((l) => (l.metodo === "PUT" ? json({ detail: { codigo: "formato_cambiado", mensaje: MENSAJE } }, 409) : l.ruta === "/api/formato" && llamadas.filter((x) => x.metodo === "GET").length > 1 ? json({ detail: "x" }, 500) : json(respuestaBase())));
      await montar();
      escribir("Ciudad", "Pereira");
      fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
      const alerta = await screen.findByText(/No se pudo leer el formato actual/);
      expect(alerta.textContent).toContain(MENSAJE);
      expect(alerta.textContent).toContain("Sus cambios siguen aquí.");
      expect(caja("Ciudad").value).toBe("Pereira");
      expect(toasts.value).toEqual([]);
    });
  });

  it("sin cambios durante el guardado, el formulario toma lo que devuelve el servidor (ya recortado)", async () => {
    simular((l) =>
      l.metodo === "PUT" && l.cuerpo
        ? json({ ...respuestaBase(), valores: { ...l.cuerpo.valores, ciudad: l.cuerpo.valores.ciudad.trim() }, plantilla_gen: l.cuerpo.plantilla_gen })
        : json(respuestaBase()),
    );
    await montar();
    escribir("Ciudad", "Bogotá ");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await waitFor(() => expect(barra()).toBeNull());
    expect(caja("Ciudad").value).toBe("Bogotá");
  });

  it("muestra el motivo del servidor cuando el disco falla, con el consejo, y deja los cambios", async () => {
    const motivo = "El servidor no tiene permiso de acceso a /casos/.formato.tmp (uid=1001). Revise los permisos de la carpeta o del volumen.";
    simular((l) => (l.metodo === "PUT" ? json({ detail: motivo }, 503) : json(respuestaBase())));
    await montar();
    escribir("Ciudad", "Cali");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain("No se pudo guardar el formato");
    expect(alerta.textContent).toContain(motivo);
    expect(caja("Ciudad").value).toBe("Cali");
    expect(barra()).not.toBeNull();
  });

  it("el error de guardado sale dentro de la barra fija, junto a «Guardar formato», y los cambios siguen ahí", async () => {
    simular((l) => (l.metodo === "PUT" ? json({ detail: "No se pudo guardar el formato: disco lleno." }, 500) : json(respuestaBase())));
    await montar();
    escribir("Ciudad", "Cali");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));

    const alerta = await within(barra() as HTMLElement).findByRole("alert");
    expect(alerta.textContent).toContain("No se pudo guardar el formato: disco lleno.");
    expect(alerta.textContent).toContain("Sus cambios siguen aquí.");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(within(barra() as HTMLElement).getByRole("button", { name: "Guardar formato" })).toBeTruthy();
    expect(caja("Ciudad").value).toBe("Cali");
  });

  it("el error de guardado desaparece al descartar los cambios y no se queda para el siguiente intento", async () => {
    let falla = true;
    simular((l) => {
      if (l.metodo !== "PUT") return json(respuestaBase());
      return falla ? json({ detail: "No se pudo guardar el formato: disco lleno." }, 500) : json({ ...respuestaBase(), valores: l.cuerpo?.valores });
    });
    await montar();
    escribir("Ciudad", "Cali");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Descartar" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    falla = false;
    escribir("Ciudad", "Pereira");
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    await waitFor(() => expect(barra()).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("un 5xx sin cuerpo explica qué hacer en vez de «Error 500»", async () => {
    simular((l) => (l.metodo === "PUT" ? new Response("Internal Server Error", { status: 500 }) : json(respuestaBase())));
    await montar();
    escribir("Ciudad", "Cali");
    fireEvent.click(screen.getByRole("button", { name: "Guardar formato" }));
    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain(mensajeServidor(500));
    expect(alerta.textContent).not.toContain("Error 500");
  });

  it("al cargar, un 502 o una respuesta que no es JSON no filtran texto técnico", async () => {
    simular(() => new Response("<html>proxy</html>", { status: 200, headers: { "Content-Type": "text/html" } }));
    render(<Formato />);
    const alerta = await screen.findByRole("alert");
    expect(alerta.textContent).toContain("No se pudo cargar el formato de los documentos");
    expect(alerta.textContent).not.toMatch(/JSON|token|<html/i);
    expect(alerta.textContent).toMatch(/avise a quien administra/);
  });

  it("dice en el aviso fijo qué hacer para que un caso ya creado use el formato", async () => {
    await montar();
    expect(screen.getByText(/Los casos ya iniciados conservan su formato/)).toBeTruthy();
    expect(screen.getByText(/abra «Documentos» y pulse «Usar el formato actual» antes de «Iniciar redacción»/)).toBeTruthy();
  });
});
