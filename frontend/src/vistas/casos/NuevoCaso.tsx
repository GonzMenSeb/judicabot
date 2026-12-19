import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import type { JSX } from "preact";
import { api, ErrorApi, esAbortado } from "../../api";
import type { CasoRepetido } from "../../api/contrato";
import { mostrarToast, plural, versionCasos } from "../../estado";
import { navegar, precargar } from "../../rutas/router";
import { Aviso, Boton, cx, Dialogo } from "../../ui";
import { useGuardiaSalida } from "../formato/guardia";
import { Arbol, ArbolEjemplo } from "./Arbol";
import {
  archivosElegidos,
  archivosSoltados,
  carpetasLeidas,
  clasificarSeleccion,
  formatoTamano,
  MAX_ARCHIVOS,
  MAX_BYTES_NOMBRE,
  MAX_NOMBRE_CASO,
  nombreDemasiadoLargo,
  nombreGenerico,
  resumirSeleccion,
  sinOcultos,
} from "./carpeta";
import type { ArchivoSeleccionado, Clasificacion } from "./carpeta";
import { useSoltarGlobal } from "./soltar";
import {
  buscarRepetidos,
  consejoOmitidos,
  cuerpoCaso,
  mensajeArchivoIlegible,
  mensajeError,
  MENSAJE_CARPETA_ILEGIBLE,
  MENSAJE_SUBIDA_SIN_RESPUESTA,
  primerArchivoIlegible,
  resumenOmitidos,
  subirCaso,
} from "./subida";

type Fase = "vacio" | "leyendo" | "listo" | "subiendo";

const SIN_ARCHIVOS = "No se encontraron archivos en lo que eligió.";

const MOTIVO_REPETIDO = { archivos: "los mismos archivos", nombre: "el mismo nombre" } as const;

/** Lo que impide crear el caso, en el orden en que la persona lo arreglaría; el servidor lo rechazaría igual, pero tarde. */
function problemasDe(seleccion: ArchivoSeleccionado[], clase: Clasificacion): string[] {
  const rutas = seleccion.map((x) => x.ruta);
  const problemas: string[] = [];
  if (seleccion.length > MAX_ARCHIVOS) {
    problemas.push(
      `Eligió ${plural(seleccion.length, "archivo")} y se admiten hasta ${MAX_ARCHIVOS} por caso. ¿Es la carpeta del expediente? Suelte solo la carpeta 01PrimeraInstancia o la carpeta del caso.`,
    );
  }
  const carpetas = carpetasLeidas(clase);
  if (carpetas.length > 1) {
    problemas.push(
      `Eligió ${carpetas.length} carpetas distintas (${carpetas.map((c) => `«${c}»`).join(", ")}) y se mezclarían en un solo caso. Suelte una carpeta por caso; si son partes del mismo expediente, suelte la carpeta que las contiene.`,
    );
  }
  const larga = nombreDemasiadoLargo(rutas);
  if (larga) {
    problemas.push(
      `El nombre «${larga.length > 60 ? `${larga.slice(0, 60)}…` : larga}» es demasiado largo: un archivo o una carpeta admite hasta ${MAX_BYTES_NOMBRE} bytes (una letra con tilde ocupa 2). Renómbrelo y vuelva a elegir la carpeta.`,
    );
  }
  if (clase.leidos.length === 0) {
    problemas.push(
      clase.omitidos.length === 0 && clase.ignorados.length > 0
        ? `Lo que eligió solo trae carpetas de segunda instancia (${clase.ignorados.map((c) => `«${c}»`).join(", ")}), que no se leen. Suelte la carpeta 01PrimeraInstancia o la carpeta completa del caso.`
        : `Lo que eligió no trae ningún documento que el sistema pueda leer. ${consejoOmitidos(clase.omitidos)} Si no es la carpeta del expediente, elija otra.`,
    );
  }
  return problemas;
}

export function NuevoCaso() {
  const [fase, setFase] = useState<Fase>("vacio");
  const [seleccion, setSeleccion] = useState<ArchivoSeleccionado[]>([]);
  const [nombre, setNombre] = useState("");
  const [progreso, setProgreso] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [comprobando, setComprobando] = useState(false);
  const [repetidos, setRepetidos] = useState<CasoRepetido[] | null>(null);
  const carpetaRef = useRef<HTMLInputElement>(null);
  const archivosRef = useRef<HTMLInputElement>(null);
  const controlRef = useRef<AbortController | null>(null);
  const progresoRef = useRef(0);
  const montado = useRef(true);

  useEffect(() => {
    montado.current = true;
    return () => {
      montado.current = false;
      if (progresoRef.current < 1) controlRef.current?.abort();
    };
  }, []);

  const avanzar = (fraccion: number) => {
    progresoRef.current = fraccion;
    setProgreso(fraccion);
  };

  const fijar = (lista: ArchivoSeleccionado[]) => {
    const limpia = sinOcultos(lista);
    setSeleccion(limpia);
    setRepetidos(null);
    setFase(limpia.length > 0 ? "listo" : "vacio");
    setError(limpia.length > 0 ? null : SIN_ARCHIVOS);
  };

  const alSoltar = async (dt: DataTransfer) => {
    setFase("leyendo");
    setError(null);
    try {
      fijar(await archivosSoltados(dt));
    } catch {
      setSeleccion([]);
      setFase("vacio");
      setError(MENSAJE_CARPETA_ILEGIBLE);
    }
  };

  const arrastrando = useSoltarGlobal((dt) => void alSoltar(dt), fase !== "subiendo" && fase !== "leyendo");

  const alElegir = (ev: JSX.TargetedEvent<HTMLInputElement>) => {
    const input = ev.currentTarget;
    const lista = archivosElegidos(input.files);
    input.value = "";
    fijar(lista);
  };

  const resumen = useMemo(() => resumirSeleccion(seleccion), [seleccion]);
  const rutas = useMemo(() => seleccion.map((x) => x.ruta), [seleccion]);
  const subiendo = fase === "subiendo";
  const porcentaje = Math.floor(progreso * 100);
  const enviado = subiendo && !comprobando && progreso >= 1;
  const guardia = useGuardiaSalida(subiendo);
  const analisis = useMemo(() => {
    const clase = clasificarSeleccion(rutas);
    return { clase, problemas: problemasDe(seleccion, clase) };
  }, [seleccion, rutas]);

  const reiniciar = () => {
    setSeleccion([]);
    setNombre("");
    setError(null);
    setRepetidos(null);
    setFase("vacio");
  };

  const cancelar = () => {
    if (progresoRef.current < 1) controlRef.current?.abort();
  };

  const archivoIlegible = (ruta: string) => {
    setSeleccion([]);
    setRepetidos(null);
    setFase("vacio");
    setError(mensajeArchivoIlegible(ruta));
  };

  const crear = async (ev: Event) => {
    ev.preventDefault();
    if (seleccion.length === 0 || fase === "subiendo" || analisis.problemas.length > 0) return;
    const control = new AbortController();
    controlRef.current = control;
    setFase("subiendo");
    setComprobando(true);
    avanzar(0);
    setError(null);
    void precargar("documentos");
    try {
      const ilegible = await primerArchivoIlegible(seleccion);
      if (control.signal.aborted) throw new DOMException("Subida cancelada", "AbortError");
      if (ilegible !== null) {
        setComprobando(false);
        archivoIlegible(ilegible);
        return;
      }
      if (repetidos === null) {
        const encontrados = await buscarRepetidos(seleccion, nombre, control.signal);
        setRepetidos(encontrados);
        if (encontrados.length > 0) {
          setComprobando(false);
          setFase("listo");
          return;
        }
      }
      setComprobando(false);
      const creado = await subirCaso(cuerpoCaso(seleccion, nombre), avanzar, control.signal);
      const mostrado = nombre.trim() || sugerido;
      mostrarToast(`Caso «${mostrado}» creado con ${plural(creado.n_insumos, "archivo")}.`, { tipo: "ok" });
      const base = `/api/casos/${encodeURIComponent(creado.id)}`;
      try {
        await api.post(`${base}/run`, { cmd: "nuevo" });
      } catch (e) {
        if (!(e instanceof ErrorApi && e.estado === 409)) {
          mostrarToast(mensajeError(e, "No se pudo iniciar la lectura del expediente."), { tipo: "error" });
        }
      }
      if (montado.current) {
        guardia.sinGuardia(() => navegar(`#/segunda/${encodeURIComponent(creado.id)}/documentos`));
        reiniciar();
      } else {
        versionCasos.value += 1;
      }
    } catch (e) {
      setComprobando(false);
      if (esAbortado(e)) {
        if (montado.current) mostrarToast("Subida cancelada. No se creó ningún caso.", { tipo: "info" });
        setFase("listo");
        return;
      }
      if (!montado.current) {
        mostrarToast(mensajeError(e, "No se pudo crear el caso."), { tipo: "error" });
        return;
      }
      if (e instanceof ErrorApi && e.estado === 0) {
        const ilegible = await primerArchivoIlegible(seleccion);
        if (ilegible !== null) {
          archivoIlegible(ilegible);
          return;
        }
        setError(MENSAJE_SUBIDA_SIN_RESPUESTA);
      } else {
        setError(mensajeError(e, "No se pudo crear el caso."));
      }
      setFase("listo");
    }
  };

  const sugerido = Array.from(resumen.raiz ?? "caso").slice(0, MAX_NOMBRE_CASO).join("").trim() || "caso";
  const ayudaNombre = nombreGenerico(sugerido)
    ? `Si lo deja vacío se llamará «${sugerido}». Escriba un nombre para encontrarlo después en esta lista.`
    : `Si lo deja vacío se llamará «${sugerido}».`;

  return (
    <>
      <section class={cx("nuevo-caso", arrastrando && "activa")} aria-labelledby="nuevo-caso-titulo">
        {fase === "listo" || fase === "subiendo" ? (
          <form class="detectado" onSubmit={(ev) => void crear(ev)}>
            <h2 id="nuevo-caso-titulo">Carpeta lista</h2>
            <div class="resumen">
              <span>{resumen.raiz ?? "Archivos seleccionados"}</span>
              <span>
                {plural(resumen.total, "archivo")} ({formatoTamano(resumen.bytes)})
              </span>
            </div>
            <p class="lectura">
              {analisis.clase.leidos.length === resumen.total
                ? `Se leerán los ${plural(resumen.total, "archivo")}.`
                : `Se leerán ${analisis.clase.leidos.length} de ${plural(resumen.total, "archivo")}.`}
            </p>
            {analisis.problemas.map((problema) => (
              <Aviso key={problema} tipo="error">
                {problema}
              </Aviso>
            ))}
            {analisis.clase.omitidos.length > 0 && analisis.clase.leidos.length > 0 && (
              <Aviso tipo="alerta">
                {analisis.clase.omitidos.length === 1 ? "No se leerá" : "No se leerán"} {plural(analisis.clase.omitidos.length, "archivo")} ({resumenOmitidos(analisis.clase.omitidos)}):{" "}
                {analisis.clase.omitidos.length === 1 ? "se guarda con el caso, pero el sistema no lo abre." : "se guardan con el caso, pero el sistema no los abre."}{" "}
                {consejoOmitidos(analisis.clase.omitidos)}
              </Aviso>
            )}
            <div class="campo">
              <label for="nombre-caso">Nombre del caso (opcional)</label>
              <input
                id="nombre-caso"
                type="text"
                autocomplete="off"
                maxLength={MAX_NOMBRE_CASO}
                placeholder={resumen.raiz ?? "Por ejemplo: Tutela 2026-00412"}
                value={nombre}
                disabled={subiendo}
                onInput={(ev) => {
                  setNombre(ev.currentTarget.value);
                  setRepetidos(null);
                }}
              />
              <small>{ayudaNombre}</small>
            </div>
            {repetidos !== null && repetidos.length > 0 && (
              <Aviso
                tipo="alerta"
                class="aviso-repetidos"
                titulo="Parece que este expediente ya está cargado"
                acciones={repetidos.map((r) => (
                  <Boton key={r.id} href={`#/segunda/${encodeURIComponent(r.id)}/documentos`}>
                    Abrir «{r.nombre}»
                  </Boton>
                ))}
              >
                Ya hay un caso con {MOTIVO_REPETIDO[repetidos[0]?.motivo ?? "archivos"]}:{" "}
                {repetidos.map((r) => `«${r.nombre}»${r.motivo === repetidos[0]?.motivo ? "" : ` (${MOTIVO_REPETIDO[r.motivo]})`}`).join(", ")}. Si es el mismo
                expediente, ábralo en lugar de crear otro: las correcciones y los borradores no se trasladan entre copias. Si solo quiere completarlo, ábralo y use «Agregar documentos».
              </Aviso>
            )}
            {error && <Aviso tipo="error">{error}</Aviso>}
            {subiendo && (
              <div class="subida">
                <p role="status">
                  {comprobando ? "Comprobando los archivos…" : progreso >= 1 ? "Guardando los archivos en el servidor…" : `Subiendo ${plural(resumen.total, "archivo")}…`}
                </p>
                <div class="barra-subida" role="progressbar" aria-label="Progreso de la subida" aria-valuemin={0} aria-valuemax={100} aria-valuenow={porcentaje}>
                  <i style={{ width: `${porcentaje}%` }} />
                </div>
                <span class="porcentaje" aria-hidden="true">
                  {porcentaje} %
                </span>
              </div>
            )}
            <div class="acciones">
              <Boton type="submit" variante="primario" cargando={subiendo} disabled={analisis.problemas.length > 0}>
                {repetidos !== null && repetidos.length > 0 ? "Crear otro caso de todos modos" : "Crear caso y revisar documentos"}
              </Boton>
              {enviado ? (
                <span class="sub nota">Ya se envió: el caso se creará de todos modos.</span>
              ) : subiendo ? (
                <Boton variante="fantasma" onClick={cancelar}>
                  Cancelar
                </Boton>
              ) : (
                <Boton variante="fantasma" onClick={reiniciar}>
                  Elegir otra carpeta
                </Boton>
              )}
            </div>
          </form>
        ) : (
          <div class="texto">
            <h2 id="nuevo-caso-titulo">Nuevo caso</h2>
            <p class="sub">
              Suelte en cualquier parte de esta página la carpeta <b>01PrimeraInstancia</b> o la carpeta completa del caso.
            </p>
            <div class="acciones">
                <Boton variante="primario" onClick={() => {
                  if (carpetaRef.current) {
                    carpetaRef.current.webkitdirectory = true;
                    carpetaRef.current.click();
                  }
                }}>
                Elegir carpeta
              </Boton>
              <Boton variante="fantasma" onClick={() => archivosRef.current?.click()}>
                Elegir archivos
              </Boton>
              <span class="sub nota">Se conservan las subcarpetas.</span>
            </div>
            {fase === "leyendo" && <p class="sub" role="status">Leyendo la carpeta…</p>}
            {error && <Aviso tipo="error">{error}</Aviso>}
          </div>
        )}
        <div class="ilus">{seleccion.length > 0 ? <Arbol rutas={rutas} ignoradas={analisis.clase.ignorados} /> : <ArbolEjemplo />}</div>
        <input ref={carpetaRef} type="file" multiple hidden tabIndex={-1} aria-hidden="true" onChange={alElegir} />
        <input ref={archivosRef} type="file" multiple hidden tabIndex={-1} aria-hidden="true" onChange={alElegir} />
      </section>
      <Dialogo
        abierto={guardia.destino !== null}
        titulo="La subida sigue en curso"
        onCerrar={guardia.quedarse}
        acciones={
          <>
            <Boton data-enfoque onClick={guardia.quedarse}>
              Seguir aquí
            </Boton>
            <Boton variante="peligro" onClick={guardia.salir}>
              {enviado ? "Salir de todos modos" : "Salir y cancelar la subida"}
            </Boton>
          </>
        }
      >
        <p>
          {enviado
            ? "Los archivos ya se enviaron y el servidor está guardando el caso: se creará de todos modos y lo verá en la lista."
            : "Si sale ahora se cancela la subida y no se crea ningún caso."}
        </p>
      </Dialogo>
      {arrastrando && (
        <div class="soltar-global" aria-hidden="true">
          <div>
            <h2>Suelte la carpeta</h2>
            <p>Se creará un caso nuevo con ella.</p>
          </div>
        </div>
      )}
    </>
  );
}
