import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, ErrorApi, esAbortado, mensajeDeError } from "../../api";
import { esDetalleFormatoCambiado } from "../../api/contrato";
import type { CampoFormato, Despacho, FormatoRespuesta } from "../../api/contrato";
import { mostrarToast } from "../../estado";
import { Aviso, Boton, Cargando, DialogoSalida } from "../../ui";
import { Formulario } from "./Formulario";
import { Previa } from "./Previa";
import { useGuardiaSalida } from "./guardia";
import { agrupar, cantidadErrores, combinarConElVigente, cuerpoParaGuardar, erroresDeLongitud, esSucio, leerErrores, SIN_ERRORES, sinErroresEditados } from "./modelo";
import type { ErroresFormato, EstadoFormato, Plantilla } from "./modelo";
import "./estilos.css";

interface Carga {
  campos: CampoFormato[];
  documentos: FormatoRespuesta["documentos"];
  guardado: EstadoFormato;
  /** La versión del formato que esta pantalla leyó: al guardar se devuelve para no reemplazar lo que otro guardó antes. */
  version: string;
  /** El archivo guardado no se pudo leer (lo que se muestra es lo de fábrica) o este guardado dejó una copia de uno ilegible. */
  aviso: string | null;
}

const aCarga = (r: FormatoRespuesta): Carga => ({
  campos: r.campos,
  documentos: r.documentos,
  guardado: { valores: r.valores, plantilla: r.plantilla_gen },
  version: r.version,
  aviso: r.aviso,
});

/** Lo que pasó cuando el formato ya no era el que esta pantalla leyó: se cargó el vigente con los cambios de quien edita encima. */
interface FormatoCambiado {
  mensaje: string;
  choques: string[];
  quedanCambios: boolean;
}

const mensajeDe = (e: unknown) => mensajeDeError(e, "Ocurrió un error inesperado en la pantalla. Recargue la página e intente de nuevo.");

const mismoEstado = (a: EstadoFormato, b: EstadoFormato): boolean => !esSucio(a, b);

export const AVISO_CASOS_EXISTENTES =
  "Para aplicar el formato a un caso ya creado, abra «Documentos» y pulse «Usar el formato actual» antes de «Iniciar redacción». Los casos ya iniciados conservan su formato.";

export default function Formato() {
  const [carga, setCarga] = useState<Carga | null>(null);
  const [actual, setActual] = useState<EstadoFormato | null>(null);
  const [errorCarga, setErrorCarga] = useState<string | null>(null);
  const [intento, setIntento] = useState(0);
  const [documento, setDocumento] = useState("fallo");
  const [foco, setFoco] = useState<string | null>(null);
  const [guardando, setGuardando] = useState(false);
  const [errores, setErrores] = useState<ErroresFormato>(SIN_ERRORES);
  const [errorGuardado, setErrorGuardado] = useState<string | null>(null);
  const [cambiado, setCambiado] = useState<FormatoCambiado | null>(null);
  const enfocarError = useRef(false);
  const actualRef = useRef<EstadoFormato | null>(null);
  actualRef.current = actual;

  useEffect(() => {
    const control = new AbortController();
    setErrorCarga(null);
    api.get<FormatoRespuesta>("/api/formato", { signal: control.signal }).then(
      (r) => {
        const nueva = aCarga(r);
        setCarga(nueva);
        setActual(nueva.guardado);
        setDocumento(r.documentos.some((d) => d.id === "fallo") ? "fallo" : (r.documentos[0]?.id ?? "fallo"));
      },
      (e: unknown) => {
        if (!esAbortado(e)) setErrorCarga(mensajeDe(e));
      },
    );
    return () => control.abort();
  }, [intento]);

  const secciones = useMemo(() => (carga ? agrupar(carga.campos) : []), [carga]);
  const sucio = carga !== null && actual !== null && esSucio(actual, carga.guardado);
  const guardia = useGuardiaSalida(sucio);

  useEffect(() => {
    if (sucio) document.activeElement?.scrollIntoView?.({ block: "nearest" });
  }, [sucio]);

  useLayoutEffect(() => {
    if (!enfocarError.current || !carga) return;
    enfocarError.current = false;
    const primero = carga.campos.find((c) => errores.porCampo[c.clave] || errores.porLinea[c.clave]);
    const control = primero ? document.getElementById(`f-${primero.clave}`) : null;
    if (!primero || !control) return;
    const lineas = Object.keys(errores.porLinea[primero.clave] ?? {}).map(Number);
    const objetivo = control.matches("input, textarea") ? control : control.querySelectorAll<HTMLElement>("input")[lineas.length > 0 ? Math.min(...lineas) : 0];
    objetivo?.focus();
  }, [errores, carga]);

  const hayErrorGeneral = errores.generales.length > 0;
  useEffect(() => {
    if (hayErrorGeneral) document.getElementById("fmt-error-guardado")?.scrollIntoView?.({ block: "nearest" });
  }, [hayErrorGeneral]);

  if (errorCarga !== null) {
    return (
      <div data-vista="formato">
        <Aviso
          tipo="error"
          titulo="No se pudo cargar el formato de los documentos"
          acciones={
            <Boton onClick={() => setIntento((n) => n + 1)}>Reintentar</Boton>
          }
        >
          {errorCarga}
        </Aviso>
      </div>
    );
  }
  if (!carga || !actual) {
    return (
      <div data-vista="formato">
        <Cargando texto="Cargando el formato…" />
      </div>
    );
  }

  const cambiarValores = (valores: Despacho) => {
    setErrores((e) => sinErroresEditados(e, actual.valores, valores));
    setActual({ ...actual, valores });
  };
  const fallaPorLongitud = (enviado: EstadoFormato) => {
    const largos = erroresDeLongitud(enviado.valores, carga.campos);
    if (!largos) return false;
    setErrores(largos);
    setErrorGuardado(null);
    enfocarError.current = true;
    return true;
  };
  const cambiarPlantilla = (plantilla: Plantilla) => {
    setActual({ ...actual, plantilla });
    setDocumento("fallo");
    setFoco(null);
  };
  const alEnfocar = (campo: CampoFormato) => {
    setFoco(campo.clave);
    const primero = campo.documentos[0];
    if (!campo.documentos.includes(documento) && primero) setDocumento(primero);
  };
  const ver = (campo: CampoFormato, id: string) => {
    setFoco(campo.clave);
    setDocumento(id);
  };
  const descartar = () => {
    setActual(carga.guardado);
    setErrores(SIN_ERRORES);
    setErrorGuardado(null);
    setCambiado(null);
    setFoco(null);
  };
  const etiquetaDe = (clave: string) => carga.campos.find((c) => c.clave === clave)?.etiqueta ?? clave;
  /** El servidor no guardó nada porque otra pestaña u otra persona guardó antes: se trae lo vigente y se conserva lo que quien edita cambió. */
  const alCambiarElFormato = async (mensaje: string, alEnviar: EstadoFormato) => {
    try {
      const nueva = aCarga(await api.get<FormatoRespuesta>("/api/formato"));
      // El formulario sigue editable mientras se lee: se combina lo que hay al terminar, no lo que había al chocar.
      const combinado = combinarConElVigente(carga.guardado, actualRef.current ?? alEnviar, nueva.guardado);
      setCarga(nueva);
      setActual(combinado.estado);
      setErrores(SIN_ERRORES);
      setCambiado({ mensaje, choques: combinado.choques, quedanCambios: esSucio(combinado.estado, nueva.guardado) });
    } catch (e) {
      setErrorGuardado(`${mensaje} No se pudo leer el formato actual (${mensajeDe(e)}) Recargue la página para verlo.`);
    }
  };
  const guardar = async () => {
    if (guardando) return;
    const enviado = actual;
    if (fallaPorLongitud(enviado)) return;
    setGuardando(true);
    setErrorGuardado(null);
    try {
      const respuesta = await api.put<FormatoRespuesta>("/api/formato", { ...cuerpoParaGuardar(enviado, carga.campos), version_base: carga.version });
      const nueva = aCarga(respuesta);
      const vigente = actualRef.current ?? enviado;
      const editadoMientras = !mismoEstado(vigente, enviado);
      setCarga(nueva);
      setActual((previo) => (previo && mismoEstado(previo, enviado) ? nueva.guardado : (previo ?? nueva.guardado)));
      setErrores(SIN_ERRORES);
      setCambiado(null);
      mostrarToast(
        editadoMientras
          ? "Formato guardado, pero quedaron cambios que escribió mientras se guardaba: revíselos y guárdelos de nuevo."
          : "Formato guardado. Los casos nuevos lo usan; a uno ya creado se le aplica desde su paso «Documentos», antes de «Iniciar redacción».",
        { tipo: editadoMientras ? "alerta" : "ok", ms: editadoMientras ? 0 : 9000 },
      );
    } catch (e) {
      if (e instanceof ErrorApi && e.estado === 409 && esDetalleFormatoCambiado(e.detalle)) {
        await alCambiarElFormato(e.message, actualRef.current ?? enviado);
        return;
      }
      const detalle = e instanceof ErrorApi && e.estado === 422 ? leerErrores(e.detalle, carga.campos, enviado.valores) : null;
      if (detalle) {
        const quedan = sinErroresEditados(detalle, enviado.valores, actualRef.current?.valores ?? enviado.valores);
        setErrores({ ...quedan, generales: detalle.generales });
        enfocarError.current = true;
      } else {
        setErrorGuardado(mensajeDe(e));
      }
    } finally {
      setGuardando(false);
    }
  };

  const nErrores = cantidadErrores(errores);
  return (
    <div data-vista="formato" data-sucio={sucio ? "" : undefined}>
      <p class="sub fmt-intro">
        Lo que escriba aquí aparece en el fallo, el auto, el oficio y los correos. La vista previa muestra dónde. Los datos con <span aria-hidden="true">*</span>
        <span class="solo-lectura">asterisco</span> son obligatorios: sin ellos los documentos saldrían con un hueco.
      </p>
      {carga.aviso && (
        <Aviso tipo="alerta" titulo="Archivo del formato guardado" class="fmt-aviso">
          {carga.aviso}
        </Aviso>
      )}
      <Aviso class="fmt-aviso">
        <strong>Los casos nuevos usan el formato guardado automáticamente.</strong> {AVISO_CASOS_EXISTENTES}
      </Aviso>
      {cambiado && (
        <Aviso tipo="alerta" titulo="El formato cambió desde otra pestaña" class="fmt-aviso">
          <p>
            {cambiado.mensaje} Ya se cargó el formato que hay guardado ahora
            {cambiado.quedanCambios ? ", con sus cambios encima: revíselos y guárdelos de nuevo." : "; lo guardado ya incluye lo que usted había escrito."}
          </p>
          {cambiado.choques.length > 0 && (
            <p>
              También cambió {cambiado.choques.length === 1 ? "este dato" : "estos datos"} en la otra pestaña: {cambiado.choques.map(etiquetaDe).join(", ")}. Se conservó lo suyo;
              confirme que es lo que quiere.
            </p>
          )}
        </Aviso>
      )}
      <div id="fmt-error-guardado">
        {(nErrores > 0 || errores.generales.length > 0) && (
          <Aviso tipo="error" titulo="El formato no se guardó" class="fmt-aviso">
            {errores.generales.map((g) => (
              <p key={g}>{g}</p>
            ))}
            {nErrores > 0 && <p>Revise los campos marcados: cada uno dice qué corregir.</p>}
          </Aviso>
        )}
      </div>
      <div class="fmt-dos">
        <Formulario
          secciones={secciones}
          documentos={carga.documentos}
          valores={actual.valores}
          plantilla={actual.plantilla}
          errores={errores}
          onValores={cambiarValores}
          onPlantilla={cambiarPlantilla}
          onFoco={alEnfocar}
          onVer={ver}
        />
        <Previa
          documentos={carga.documentos}
          campos={carga.campos}
          documento={documento}
          valores={actual.valores}
          plantilla={actual.plantilla}
          foco={foco}
          onDocumento={setDocumento}
        />
      </div>
      {sucio && (
        <div class="fmt-barra" role="region" aria-label="Cambios sin guardar">
          {errorGuardado !== null && (
            <Aviso tipo="error" titulo="No se pudo guardar el formato" class="fmt-aviso-barra">
              {errorGuardado} Sus cambios siguen aquí.
            </Aviso>
          )}
          <div>
            <p role="status">
              <b>Hay cambios sin guardar.</b> Se aplican a los casos nuevos.
            </p>
            <Boton onClick={descartar} disabled={guardando}>
              Descartar
            </Boton>
            <Boton variante="primario" grande cargando={guardando} onClick={guardar}>
              Guardar formato
            </Boton>
          </div>
        </div>
      )}
      <DialogoSalida abierto={guardia.destino !== null} onQuedarse={guardia.quedarse} onSalir={guardia.salir}>
        <p>Si sale ahora, pierde los cambios que hizo en el formato de los documentos.</p>
      </DialogoSalida>
    </div>
  );
}
