import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, ErrorApi, mensajeDeError } from "../../api";
import type { ApoderadosRespuesta, CasoResumen, DetalleCasoCambiado, JobInicio, ProveedorCaso } from "../../api/contrato";
import { interrupcionDe, limiteCaso } from "../avanceCaso";
import { DATOS_PROVEEDOR, estadoServidor, jobActual, proveedorSinClave, useTitulo } from "../../estado";
import { consulta, navegar } from "../../rutas";
import { Aviso, Boton, Cargando, CasoNoEncontrado, Dialogo, Migas, Pasos, useBarraFija, Vacio } from "../../ui";
import { bloqueantes, listaNombres } from "../borrador/apoderados";
import { esCasoCambiado, pasoActual } from "../casoCambiado";
import type { PropsVista } from "../tipos";
import { esBorradorCambiado, esHuellaBorrador } from "../versionBorrador";
import { borrarBorrador, guardarBorrador, leerBorrador } from "./almacen";
import {
  aClaveApi,
  aClaveInterna,
  aDecision,
  advertenciasLocales,
  CAUSALES,
  clavesOrdenadas,
  combinar,
  esPlaceholderDecididoPor,
  fechaLarga,
  formularioInicial,
  hallazgosLocales,
  idDeCampo,
  leerHallazgos,
  moverClave,
  partesDelCaso,
  resumenCorto,
} from "./formulario";
import { Confirmacion } from "./Pronunciamientos";
import { Resuelve } from "./Resuelve";
import type { Cambiar } from "./Secciones";
import { Derechos, Ordenes, Otras, QueDecide, Reparos, Salida } from "./Secciones";
import type { Causal, ConfigCaso, Formulario, Hallazgo, PayloadDecision, RespuestaEstado } from "./tipos";
import { useVistaPrevia } from "./useVistaPrevia";
import "./estilos.css";

interface Datos {
  estado: RespuestaEstado & { job_activo?: string | null };
  config: ConfigCaso | null;
}

const codificar = encodeURIComponent;

const CAUSAL_TEXTO: Record<Causal, string> = Object.fromEntries(CAUSALES) as Record<Causal, string>;

function enfocar(id: string | null): boolean {
  const el = id ? document.getElementById(id) : null;
  const objetivo = el?.matches("input, textarea, select, button") ? el : el?.querySelector<HTMLElement>("input, textarea, select, button");
  if (!objetivo) return false;
  objetivo.focus();
  objetivo.scrollIntoView?.({ block: "center" });
  return true;
}

const mensajeDe = (e: unknown): string => mensajeDeError(e, "No se pudo completar la operación.");

const CAMPOS_DE_FECHA: ReadonlySet<string> = new Set(["fecha_fallo", "fecha_oficio"]);
const EN_CURSO = "Ya hay una ejecución en curso para este caso.";
const RECHAZADA = "Su decisión no se aplicó: corrija los campos marcados y vuelva a enviarla.";
const SIN_VERSION = "No se pudo comprobar la versión del borrador. Revise el borrador actual y vuelva a Decisión. Si no aparece, consulte el estado en Proceso.";
const BORRADOR_CAMBIADO = "El borrador cambió desde que abrió esta pantalla. Revise el borrador actual antes de volver a enviar.";
const esBloqueoApoderados = (mensaje: string) => mensaje.startsWith("Hay apoderados no verificados");

function accionDelError(mensaje: string, base: string) {
  if (mensaje === RECHAZADA) return undefined; // no hay proceso que ver: la decisión no llegó a aplicarse
  if (mensaje.startsWith("Falta la clave de la API")) return <Boton href="#/configuracion/ia">Ir a Inteligencia artificial</Boton>;
  if (mensaje.startsWith("Hay conflictos de edición")) return <Boton href={`${base}/borrador`}>Resolver en el borrador</Boton>;
  if (esBloqueoApoderados(mensaje)) return <Boton href={`${base}/borrador`}>Ir al borrador</Boton>;
  return <Boton href={`${base}/proceso`}>Ver el proceso</Boton>;
}

export default function Decision({ caso }: PropsVista) {
  const [datos, setDatos] = useState<Datos | null>(null);
  const [resumen, setResumen] = useState<CasoResumen | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sinCaso, setSinCaso] = useState(false);
  const [intento, setIntento] = useState(0);

  useEffect(() => {
    if (!caso) return;
    const control = new AbortController();
    const base = `/api/casos/${codificar(caso)}`;
    setError(null);
    setSinCaso(false);
    Promise.all([
      api.get<Datos["estado"]>(`${base}/estado`, { signal: control.signal }),
      api.get<ConfigCaso>(`${base}/config`, { signal: control.signal }).catch(() => null),
    ]).then(
      ([estado, config]) => {
        if (control.signal.aborted) return;
        if (estado.estado === "terminado") borrarBorrador(caso);
        setDatos({ estado, config });
      },
      (e: unknown) => {
        if (control.signal.aborted) return;
        if (e instanceof ErrorApi && e.estado === 404) setSinCaso(true);
        else setError(mensajeDe(e));
      },
    );
    return () => control.abort();
  }, [caso, intento]);

  useEffect(() => {
    if (!caso) return;
    const control = new AbortController();
    setResumen(null);
    api.get<CasoResumen>(`/api/casos/${codificar(caso)}/resumen`, { signal: control.signal }).then(setResumen, () => {});
    return () => control.abort();
  }, [caso]);

  const nombre = resumen?.nombre ?? caso ?? "";
  useTitulo(nombre ? `Decisión · ${nombre}` : "Decisión");

  if (!caso) return <Vacio titulo="Falta el caso">Elija un caso desde la lista de casos de segunda instancia.</Vacio>;

  if (sinCaso) {
    return (
      <div data-vista="decision">
        <Migas items={[{ texto: "Inicio", href: "#/" }, { texto: "Segunda instancia", href: "#/segunda" }, { texto: caso }]} />
        <CasoNoEncontrado />
      </div>
    );
  }

  const base = `#/segunda/${codificar(caso)}`;
  const previoMostrado = new URLSearchParams(consulta.value).get("previo");

  return (
    <div data-vista="decision">
      <Migas items={[{ texto: "Inicio", href: "#/" }, { texto: "Segunda instancia", href: "#/segunda" }, { texto: nombre }]} />
      <div class="dec-cabeza">
        <h1 class="titulo">{nombre}</h1>
        {resumen && (
          <div class="dec-meta">
            {resumen.radicado && <span>Radicado {resumen.radicado}</span>}
            {resumen.juzgado_a_quo && <span>{resumen.juzgado_a_quo}</span>}
          </div>
        )}
      </div>
      <Pasos caso={caso} actual="decision" limite={limiteCaso(resumen, datos?.estado ?? null)} hrefDecision={previoMostrado === null ? undefined : `${base}/decision?previo=${encodeURIComponent(previoMostrado)}`} />
      {error && (
        <Aviso tipo="error" titulo="No se pudo cargar la decisión" acciones={<Boton onClick={() => setIntento((n) => n + 1)}>Reintentar</Boton>}>
          {error}
        </Aviso>
      )}
      {!error && !datos && <Cargando texto="Cargando la decisión…" />}
      {datos && <Contenido caso={caso} datos={datos} base={base} previoMostrado={previoMostrado} />}
    </div>
  );
}

function mensajeInterrumpido(estado: Datos["estado"]): string {
  const detalle = estado.error ?? "El proceso quedó a medias.";
  const interrupcion = interrupcionDe(estado);
  if (interrupcion === "decision") return `La decisión ya está guardada: no hace falta enviarla otra vez. ${detalle}`;
  if (interrupcion === "correccion") return `Su última corrección del borrador no se pudo aplicar, así que todavía no hay una decisión que enviar. ${detalle}`;
  if (estado.resumen && Object.keys(estado.resumen).length > 0) {
    return `La redacción del borrador no terminó, así que todavía no hay una decisión que tomar. ${detalle}`;
  }
  return detalle;
}

function Contenido({ caso, datos, base, previoMostrado }: { caso: string; datos: Datos; base: string; previoMostrado: string | null }) {
  const { estado } = datos;
  if (estado.estado === "esperando_decision" && estado.payload) {
    return <Editor key={`${estado.payload.punto_decision}:${estado.payload.previo_sha256}`} caso={caso} payload={estado.payload} proveedor={estado.proveedor_llm ?? null} config={datos.config} bloqueado={Boolean(estado.job_activo)} base={base} avisosContexto={estado.resumen?.avisos_contexto ?? []} previoMostrado={previoMostrado} />;
  }
  // Una ejecución en curso manda sobre el estado: el hilo a medias se lee como «error» o «terminado».
  const enCurso = Boolean(estado.job_activo) || estado.estado === "corriendo";
  const perdido = !enCurso && Boolean(estado.historial_perdido);
  const sinIniciar = !enCurso && !perdido && (estado.estado === "sin_iniciar" || estado.estado === "revision" || estado.estado === "incompleto");
  const terminado = !enCurso && !perdido && estado.estado === "terminado";
  const interrumpido = !enCurso && !perdido && !sinIniciar && !terminado && estado.estado === "error";
  const mensaje = enCurso
    ? "Hay una ejecución en curso para este caso."
    : perdido
      ? "Este caso perdió su historial de redacción: no hay una decisión pendiente. Vuelva a Documentos para iniciar la redacción de nuevo."
      : sinIniciar
        ? "Todavía no se ha iniciado la redacción: la decisión llega después del borrador. Primero revise los documentos y use «Iniciar redacción»."
        : terminado
        ? "La decisión ya fue enviada y el fallo está generado."
        : estado.estado === "error"
          ? mensajeInterrumpido(estado)
          : "No hay una decisión pendiente en este momento.";
  return (
    <Vacio
      titulo="Decisión"
      accion={
        <Boton variante={terminado ? "sello" : "secundario"} href={`${base}/${terminado ? "fallo" : perdido || sinIniciar ? "documentos" : "proceso"}`}>
          {terminado ? "Ver el fallo" : perdido || sinIniciar ? "Ir a documentos" : interrumpido ? "Ir al proceso para continuar" : "Ir al proceso"}
        </Boton>
      }
    >
      {mensaje}
      {estado.error && !terminado && !enCurso && !perdido && !sinIniciar && !interrumpido && <span> {estado.error}</span>}
    </Vacio>
  );
}

interface PropsEditor {
  caso: string;
  payload: PayloadDecision;
  proveedor: ProveedorCaso | null;
  config: ConfigCaso | null;
  bloqueado: boolean;
  base: string;
  avisosContexto: string[];
  previoMostrado: string | null;
}

function AvisosDeLectura({ avisos }: { avisos: string[] }) {
  if (!avisos.length) return null;
  return (
    <div class="dec-avisos">
      <Aviso tipo="alerta" class="aviso-lectura" titulo="El modelo no leerá todo el expediente al redactar el caso concreto">
        <ul>{avisos.map((aviso) => <li key={aviso}>{aviso}</li>)}</ul>
      </Aviso>
    </div>
  );
}

function Editor({ caso, payload, proveedor, config, bloqueado, base, avisosContexto, previoMostrado }: PropsEditor) {
  const [guardado] = useState(() => leerBorrador(caso, payload));
  const [f, setF] = useState<Formulario>(
    () => guardado?.formulario ?? formularioInicial(payload, config?.despacho?.juez ?? ""),
  );
  const erroresServidor = payload.errores ?? [];
  const [mostrar, setMostrar] = useState(erroresServidor.length > 0);
  const barra = useRef<HTMLDivElement>(null);
  useBarraFija(barra);
  const [confirmar, setConfirmar] = useState(false);
  const [enviando, setEnviando] = useState(false);
  const [errorEnvio, setErrorEnvio] = useState<string | null>(null);
  const [obsoleto, setObsoleto] = useState<string | null>(null);
  const [cambio, setCambio] = useState<DetalleCasoCambiado | null>(null);
  const [rechazo, setRechazo] = useState<{ cuerpo: string; hallazgos: Hallazgo[] } | null>(null);
  const [apoderados, setApoderados] = useState<ApoderadosRespuesta | null>(null);
  const [consultaApoderados, setConsultaApoderados] = useState(0);
  const cambiar: Cambiar = (fn) => setF(fn);

  useEffect(() => {
    const control = new AbortController();
    api.get<ApoderadosRespuesta>(`/api/casos/${codificar(caso)}/apoderados`, { signal: control.signal }).then(setApoderados, () => {});
    return () => control.abort();
  }, [caso, consultaApoderados]);

  const sinRevisar = bloqueantes(apoderados);
  const nombresSinRevisar = [...new Set(sinRevisar.map((a) => a.nombre))];
  const huella = esHuellaBorrador(payload.previo_sha256) ? payload.previo_sha256 : null;
  const punto = typeof payload.punto_decision === "string" && payload.punto_decision.trim() ? payload.punto_decision : null;
  const revisado = huella !== null && previoMostrado === huella;
  const borradorDistinto = (previoMostrado !== null && !revisado) || (guardado?.anterior && !revisado);
  const problemaVersion = obsoleto ?? (!huella || !punto ? SIN_VERSION : borradorDistinto ? BORRADOR_CAMBIADO : null);

  useEffect(() => {
    guardarBorrador(caso, payload, f, Boolean(obsoleto || borradorDistinto));
  }, [caso, payload, f, obsoleto, borradorDistinto]);

  const partes = useMemo(() => partesDelCaso(payload), [payload]);
  const decision = useMemo(() => aDecision(f), [f]);
  const cuerpoActual = useMemo(() => JSON.stringify(decision), [decision]);
  const vista = useVistaPrevia(caso, decision, f.resultado !== "");
  // Lo que el servidor rechazó solo vale mientras el formulario siga igual: al editar, vuelve a mandar la vista previa.
  const rechazados = useMemo(
    () => (rechazo && rechazo.cuerpo === cuerpoActual ? rechazo.hallazgos : []),
    [rechazo, cuerpoActual],
  );
  const hallazgos = useMemo(
    () => combinar(hallazgosLocales(f), [...(vista.pendiente || vista.error ? [] : (vista.datos?.faltantes ?? [])), ...rechazados]),
    [f, vista.pendiente, vista.datos, rechazados],
  );
  // Una fecha mal escrita es un dato errado, no un faltante: se marca en cuanto se escribe, sin esperar a enviar.
  const err = (campo: string) => (mostrar || CAMPOS_DE_FECHA.has(campo) ? hallazgos.find((h) => h.campo === campo)?.mensaje : undefined);
  const vistaLista = vista.datos && !vista.pendiente && !vista.error ? vista.datos : null;
  const avisos = useMemo(() => combinar(advertenciasLocales(f), vistaLista?.advertencias ?? []), [f, vistaLista]);

  const numerales = useMemo(() => {
    const base = vista.datos?.numerales ?? [];
    if (!vista.pendiente || !f.reordenado) return base;
    const orden = clavesOrdenadas(f).map((k) => aClaveApi(f, k));
    const rango = (c: string) => (orden.includes(c) ? orden.indexOf(c) : orden.length);
    return [...base].sort((a, b) => rango(a.clave) - rango(b.clave));
  }, [vista.datos, vista.pendiente, f]);

  const mover = (clave: string, delta: number) =>
    cambiar((x) => {
      const interna = aClaveInterna(x, clave);
      return interna ? moverClave(x, interna, delta) : x;
    });
  const soltar = (origen: string, destino: string) =>
    cambiar((x) => {
      const o = aClaveInterna(x, origen);
      const d = aClaveInterna(x, destino);
      return o && d ? moverClave(x, o, d) : x;
    });

  const cortos = [...new Set(hallazgos.map(resumenCorto))];
  const estado =
    problemaVersion
      ? "Revise la versión actual del borrador antes de enviar."
      : sinRevisar.length > 0
      ? "Revise en el borrador los apoderados no verificados antes de enviar."
      : cortos.length
        ? `Para enviar falta: ${cortos.join(", ")}.`
        : "Listo para enviar.";
  const faltanteServidor = hallazgos.map((h) => h.mensaje).filter((m, i, l) => l.indexOf(m) === i);

  const mostrarErrores = (lista: Hallazgo[] = hallazgos) => {
    setMostrar(true);
    const primero = lista.find((h) => idDeCampo(f, h.campo));
    requestAnimationFrame(() => enfocar(primero ? idDeCampo(f, primero.campo) : "dec-resumen-errores"));
  };

  // La vista previa puede llegar con faltantes cuando el diálogo ya está abierto: se cierra y se muestran los motivos.
  useEffect(() => {
    if (confirmar && !enviando && hallazgos.length > 0) {
      setConfirmar(false);
      mostrarErrores();
    }
  }, [confirmar, enviando, hallazgos]);

  const intentar = () => {
    if (problemaVersion) return;
    if (hallazgos.length) {
      mostrarErrores();
      return;
    }
    const sinClave = proveedorSinClave(estadoServidor.value, proveedor);
    if (sinClave) {
      setErrorEnvio(`Falta la clave de la API de ${DATOS_PROVEEDOR[sinClave].corto}: configúrela en Inteligencia artificial antes de enviar la decisión.`);
      return;
    }
    setErrorEnvio(null);
    setConfirmar(true);
  };

  const enviar = async () => {
    if (problemaVersion || !huella || !punto) return;
    if (hallazgos.length) {
      setConfirmar(false);
      mostrarErrores();
      return;
    }
    setEnviando(true);
    try {
      const { job_id } = await api.post<JobInicio>(`/api/casos/${codificar(caso)}/run`, {
        cmd: "decidir", decision: { ...decision, previo_sha256: huella, punto_decision: punto },
      });
      jobActual.value = job_id;
      navegar(`${base}/proceso`);
    } catch (e) {
      setConfirmar(false);
      setEnviando(false);
      if (esCasoCambiado(e)) {
        setCambio(e.detalle);
        setObsoleto(e.detalle.mensaje);
        requestAnimationFrame(() => enfocar("dec-caso-cambiado"));
        return;
      }
      if (esBorradorCambiado(e)) {
        setObsoleto(e.message);
        requestAnimationFrame(() => enfocar("dec-revisar-borrador"));
        return;
      }
      const rechazadosPorElServidor = e instanceof ErrorApi && e.estado === 422 ? leerHallazgos(e.detalle) : null;
      if (rechazadosPorElServidor) {
        setRechazo({ cuerpo: cuerpoActual, hallazgos: rechazadosPorElServidor });
        setErrorEnvio(RECHAZADA);
        mostrarErrores(combinar(hallazgos, rechazadosPorElServidor));
        return;
      }
      if (e instanceof ErrorApi && e.estado === 409) {
        // El servidor explica el 409 (conflictos de edición, apoderados sin revisar o una ejecución en curso).
        setErrorEnvio(typeof e.detalle === "string" && e.message ? e.message : EN_CURSO);
        setConsultaApoderados((n) => n + 1);
      } else {
        setErrorEnvio(mensajeDe(e));
      }
    }
  };

  const mensajesGenerales = [...new Set([...erroresServidor, ...(mostrar ? faltanteServidor : [])])];

  return (
    <>
      <Contexto payload={payload} />
      <AvisosDeLectura avisos={avisosContexto} />
      {cambio ? (
        <Aviso tipo="error" titulo="El caso ya cambió" acciones={<Boton id="dec-caso-cambiado" href={pasoActual(caso, cambio.estado).href}>{pasoActual(caso, cambio.estado).texto}</Boton>}>
          {cambio.mensaje}
        </Aviso>
      ) : problemaVersion ? (
        <Aviso tipo="error" titulo="No se puede enviar la decisión" acciones={<Boton id="dec-revisar-borrador" href={`${base}/borrador`}>Revisar el borrador actual</Boton>}>
          {problemaVersion} Su decisión no se envió.
        </Aviso>
      ) : guardado?.anterior && (
        <Aviso tipo="alerta" titulo="Revise los campos antes de volver a enviar">
          Se conservó lo que escribió cuando fue posible. Compruebe las disposiciones de los reparos y revise las órdenes y demás campos antes de confirmar.
        </Aviso>
      )}
      {bloqueado && (
        <Aviso tipo="info" acciones={<Boton href={`${base}/proceso`}>Ver el proceso</Boton>}>
          Hay una ejecución en curso para este caso. Espere a que termine para enviar la decisión.
        </Aviso>
      )}
      {sinRevisar.length > 0 && (
        <Aviso tipo="error" titulo="Hay apoderados no verificados sin revisar" acciones={<Boton href={`${base}/borrador`}>Ir al borrador</Boton>}>
          {`${listaNombres(nombresSinRevisar)}: ${nombresSinRevisar.length === 1 ? "márquelo como revisado" : "márquelos como revisados"} en la pestaña Apoderados del borrador para poder enviar la decisión.`}
        </Aviso>
      )}
      {mostrar && mensajesGenerales.length > 0 && (
        <div id="dec-resumen-errores" tabIndex={-1} class="dec-resumen-errores">
          <Aviso tipo="error" titulo="Revise la decisión antes de enviarla">
            <ul>
              {mensajesGenerales.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          </Aviso>
        </div>
      )}
      {avisos.length > 0 && (
        <div id="dec-avisos" class="dec-avisos">
          <Aviso tipo="alerta" titulo="Avisos que no impiden enviar la decisión">
            <ul>
              {avisos.map((a) => (
                <li key={`${a.campo}|${a.mensaje}`}>{a.mensaje}</li>
              ))}
            </ul>
          </Aviso>
        </div>
      )}
      {errorEnvio && (
        <Aviso
          tipo="error"
          titulo="No se pudo enviar la decisión"
          acciones={accionDelError(errorEnvio, base)}
        >
          {errorEnvio}
        </Aviso>
      )}
      <div class="dec-dos">
        <form class="dec-form" onSubmit={(e) => e.preventDefault()} noValidate aria-label="Decisión del juez">
          <QueDecide f={f} cambiar={cambiar} err={err} partes={partes} />
          <Reparos f={f} cambiar={cambiar} err={err} payload={payload} />
          <Derechos f={f} cambiar={cambiar} err={err} />
          <Ordenes f={f} cambiar={cambiar} err={err} />
          <Confirmacion f={f} cambiar={cambiar} err={err} partes={partes} />
          <Otras f={f} cambiar={cambiar} err={err} />
          <Salida f={f} cambiar={cambiar} err={err} fechaHoy={vistaLista?.fecha_por_defecto ? vistaLista.fecha_fallo : undefined} avisaDecididoPor={avisos.some((a) => a.campo === "decidido_por")} />
        </form>
        <Resuelve
          numerales={numerales}
          vacio={f.resultado === ""}
          pendiente={vista.pendiente}
          error={vista.error}
          cierre={config?.despacho?.cierre_fallo ?? ""}
          mensajes={vista.pendiente ? [] : (vista.datos?.errores ?? [])}
          onReintentar={vista.reintentar}
          onMover={mover}
          onSoltar={soltar}
        />
      </div>
      <div class="dec-barra" ref={barra}>
        <div>
          <span class="dec-estado" id="dec-estado" role="status" aria-live="polite">
            {estado}
          </span>
          <Boton href={`${base}/borrador`}>Volver al borrador</Boton>
          <Boton variante="sello" grande onClick={intentar} disabled={bloqueado || Boolean(problemaVersion) || sinRevisar.length > 0} cargando={enviando} aria-describedby="dec-estado">
            Enviar decisión y redactar
          </Boton>
        </div>
      </div>
      <Dialogo
        abierto={confirmar}
        titulo="¿Enviar la decisión?"
        onCerrar={() => {
          if (!enviando) setConfirmar(false);
        }}
        acciones={
          <>
            <Boton disabled={enviando} onClick={() => setConfirmar(false)} data-enfoque>
              Revisar
            </Boton>
            <Boton variante="sello" cargando={enviando} disabled={Boolean(problemaVersion) || hallazgos.length > 0} onClick={() => void enviar()}>
              Enviar decisión
            </Boton>
          </>
        }
      >
        <p>Con esto se redacta el caso concreto y se genera el fallo. Después de enviarla, la decisión no se puede cambiar desde esta pantalla.</p>
        {avisosContexto.length > 0 && (
          <Aviso tipo="alerta">El modelo no leerá todo el expediente. Use «Revisar» para volver a la lista de archivos afectados antes de enviar.</Aviso>
        )}
        <ul class="dec-confirmacion">
          {decision.resultado && <li>Resultado: {decision.resultado}{decision.alcance ? " (parcial)" : ""}</li>}
          {decision.sustitutiva && <li>En su lugar: {decision.sustitutiva.replace(/_/g, " ").toLowerCase()}</li>}
          {decision.causal && <li>Causal: {CAUSAL_TEXTO[decision.causal]}</li>}
          {decision.ordenes.length > 0 && <li>Órdenes: {decision.ordenes.length}</li>}
          {vistaLista && <li>Numerales del RESUELVE: {vistaLista.numerales.length}</li>}
          {vistaLista?.encabezado && (
            <li>
              Encabezado: <b>{vistaLista.encabezado}</b>
            </li>
          )}
          {vistaLista && (
            <li>
              Fecha del fallo: {fechaLarga(vistaLista.fecha_fallo)}
              {vistaLista.fecha_por_defecto && <span class="dec-defecto"> (por defecto)</span>}
            </li>
          )}
          {!vistaLista && (
            <li role="status">{vista.pendiente ? "Calculando el encabezado y la fecha…" : "No se pudo calcular el encabezado ni la fecha efectiva."}</li>
          )}
          <li>Formato Factor Calidad: {decision.generar_formato ? "se genera, con los puntajes en blanco" : "no se genera"}</li>
          <li>
            Decidido por:{" "}
            {decision.decidido_por ? (
              <span class={esPlaceholderDecididoPor(decision.decidido_por) ? "dec-defecto" : undefined}>{decision.decidido_por}</span>
            ) : (
              <span class="dec-defecto">sin nombre (constará «no consta»)</span>
            )}
          </li>
        </ul>
        {avisos.length > 0 && (
          <Aviso tipo="alerta" titulo="Revise antes de enviar">
            <ul>
              {avisos.map((a) => (
                <li key={`${a.campo}|${a.mensaje}`}>{a.mensaje}</li>
              ))}
            </ul>
          </Aviso>
        )}
      </Dialogo>
    </>
  );
}

function Contexto({ payload }: { payload: PayloadDecision }) {
  const impugnantes = (payload.impugnantes ?? []).filter(Boolean);
  const quien =
    impugnantes.length > 1
      ? impugnantes.join(", ")
      : payload.impugnante
        ? `${payload.impugnante}${payload.impugnante_rol ? ` (${payload.impugnante_rol})` : ""}`
        : "";
  const pruebas = payload.pruebas_nuevas_2a ?? [];
  if (!quien && !payload.decision_a_quo && pruebas.length === 0) return null;
  return (
    <div class="dec-contexto">
      {quien && (
        <div>
          <b>{impugnantes.length > 1 ? "Impugnan" : "Impugna"}</b>
          {quien}
        </div>
      )}
      {payload.decision_a_quo && (
        <div>
          <b>Decisión del a quo</b>
          {payload.decision_a_quo}
        </div>
      )}
      <div>
        <b>Pruebas nuevas</b>
        {pruebas.length ? pruebas.join("; ") : "Ninguna en segunda instancia"}
      </div>
    </div>
  );
}
