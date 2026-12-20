import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { ComponentChildren } from "preact";
import { api, cancelable, ErrorApi, esAbortado } from "../../api";
import { esDetalleDescarte } from "../../api/contrato";
import type { CasoResumen, InsumosAgregados, JobInicio, ProveedorCaso, RunCuerpo, Termino, TerminoRespuesta } from "../../api/contrato";
import { cargarEstadoServidor, claveDe, DATOS_PROVEEDOR, enumerar, estadoServidor, jobActual, casoActual, mostrarToast, nombreModelo, plural, proveedorDelCaso, proveedorSinClave, useTitulo } from "../../estado";
import { navegar } from "../../rutas";
import { Aviso, Boton, Cargando, CasoNoEncontrado, DialogoSalida, Migas, Vacio } from "../../ui";
import type { PropsVista } from "../tipos";
import { esCasoCambiado, pasoActual } from "../casoCambiado";
import { useGuardiaSalida } from "../formato/guardia";
import "./estilos.css";
import { BotonesAgregar, DialogoAgregar, useAgregarDocumentos } from "./AgregarDocumentos";
import { Barra } from "./Barra";
import { Cabeza } from "./Cabeza";
import { DialogoClave } from "./DialogoClave";
import { DialogoDescartar } from "./DialogoDescartar";
import { DialogoReleer } from "./DialogoReleer";
import { DialogoRevisar } from "./DialogoRevisar";
import { FilaDoc } from "./FilaDoc";
import { FormAuto } from "./FormAuto";
import { FormatoDelCaso } from "./FormatoDelCaso";
import { Generados } from "./Generados";
import { Progreso } from "./Progreso";
import { conRepartoEditado, cuerpoTermino, errorTermino, motivoDelServidor, terminoEditado, valoresTermino } from "./termino";
import type { EdicionTermino } from "./termino";
import type { CampoTermino } from "./FormTermino";
import { avisoPosteriorAHoy, ETIQUETA, hoyColombia } from "../../estado/fechas";
import { rotularRepetidos } from "../../estado/repetidos";
import { avisosAuto, cambiosAuto, cuerpoRevision, documentosSinLectura, erroresAuto, erroresDeRevision, hayCambios, obligatoriosSinTexto, piezasSoloDeJev, sinConfirmar, textoPartesRestauradas } from "./revision";
import type { CambiosRoles, EdicionAuto, TextosAuto } from "./revision";
import { OBLIGATORIOS, etiquetaRol, ingestaDe, salidasPrevias } from "./tipos";
import type { ClaveAuto, DatosAuto, DocResumen, EstadoCaso, JobEstado, ResumenIngesta, RolDoc } from "./tipos";

interface AvisoVista {
  tipo: "alerta" | "error" | "info";
  texto: string;
  enlace?: { texto: string; href: string };
  /** No viene de un botón de esta pantalla (la lectura se cortó sola): va arriba y no junto a los botones de la barra. */
  pasivo?: true;
}

interface Trabajo {
  id: string;
  cmd: JobEstado["cmd"];
}

/** Lo que el servidor se negó a descartar sin confirmación (409 «trabajo_previo»), a la espera de que el usuario confirme. */
interface Descarte {
  cmd: "nuevo" | "iniciar";
  mensaje: string;
}

const COPIA_EN_PAPELERA = "antes se guarda una copia del caso en la papelera, donde se puede recuperar durante 30 días";

const AUTO_VACIO: DatosAuto = { fecha: null, fecha_reparto: null, accionante: null, accionada: null, firmante: null, cargo_firmante: null };

const EN_CURSO = /ejecución en curso/i;

const hrefEtapa = (caso: string, etapa: string) => `#/segunda/${encodeURIComponent(caso)}/${etapa}`;

export default function Documentos({ caso }: PropsVista) {
  if (!caso) return <Vacio titulo="Falta indicar el caso" />;
  return <VistaDocumentos caso={caso} />;
}

function VistaDocumentos({ caso }: { caso: string }) {
  const [estado, setEstado] = useState<EstadoCaso | null>(null);
  const [info, setInfo] = useState<CasoResumen | null>(null);
  const [proveedor, setProveedor] = useState<ProveedorCaso | null>(null);
  const [modeloCaso, setModeloCaso] = useState<string | null>(null);
  const [errorCarga, setErrorCarga] = useState<string | null>(null);
  const [noExiste, setNoExiste] = useState(false);
  const [trabajo, setTrabajo] = useState<Trabajo | null>(null);
  const [cambios, setCambios] = useState<CambiosRoles>({});
  const [edicion, setEdicion] = useState<EdicionAuto>({});
  const [termino, setTermino] = useState<TerminoRespuesta | null>(null);
  const [edTermino, setEdTermino] = useState<EdicionTermino>({});
  const [erroresServidor, setErroresServidor] = useState<TextosAuto>({});
  const [fechaFuturaConfirmada, setFechaFuturaConfirmada] = useState<string | null>(null);
  const [abiertos, setAbiertos] = useState<ReadonlySet<string>>(new Set());
  const [aviso, setAviso] = useState<AvisoVista | null>(null);
  const [guardando, setGuardando] = useState(false);
  const [guardandoTermino, setGuardandoTermino] = useState(false);
  const [iniciando, setIniciando] = useState(false);
  const [bajandoEsfuerzo, setBajandoEsfuerzo] = useState(false);
  const [procesando, setProcesando] = useState(false);
  const [pidiendoClave, setPidiendoClave] = useState(false);
  const [confirmandoRevisar, setConfirmandoRevisar] = useState(false);
  const [confirmandoReleer, setConfirmandoReleer] = useState(false);
  const [confirmandoAgregados, setConfirmandoAgregados] = useState(false);
  const [descarte, setDescarte] = useState<Descarte | null>(null);
  const nuevaSenal = useRef(cancelable()).current;
  const iniciandoAhora = useRef(false);
  const descarteConfirmado = useRef(false);
  const sinTextoConfirmados = useRef<CambiosRoles>({});
  const base = `/api/casos/${encodeURIComponent(caso)}`;

  useTitulo(`Documentos · ${info?.nombre ?? caso}`);

  const cargar = useCallback(async () => {
    const signal = nuevaSenal();
    setErrorCarga(null);
    setNoExiste(false);
    try {
      const [est, resumen, plazo] = await Promise.all([
        api.get<EstadoCaso>(`${base}/estado`, { signal }),
        api.get<CasoResumen>(`${base}/resumen`, { signal }).catch(() => null),
        api.get<TerminoRespuesta>(`${base}/termino`, { signal }).catch(() => null),
      ]);
      let activo: Trabajo | null = null;
      if (est.job_activo) {
        const job = await api.get<JobEstado>(`/api/jobs/${encodeURIComponent(est.job_activo)}`, { signal }).catch(() => null);
        activo = { id: est.job_activo, cmd: job?.cmd ?? "iniciar" };
      }
      setEstado(est);
      setInfo(resumen);
      setTermino(plazo);
      setProveedor(est.proveedor_llm ?? null);
      setModeloCaso(est.modelo_llm ?? null);
      setTrabajo(activo);
    } catch (error) {
      if (esAbortado(error)) return;
      if (error instanceof ErrorApi && error.estado === 404) setNoExiste(true);
      setErrorCarga(error instanceof ErrorApi ? error.message : "No se pudo cargar el caso.");
    }
  }, [base, caso, nuevaSenal]);

  useEffect(() => {
    setEstado(null);
    setCambios({});
    setEdicion({});
    setTermino(null);
    setEdTermino({});
    setErroresServidor({});
    setFechaFuturaConfirmada(null);
    void cargar();
  }, [cargar]);

  // Guardar las preferencias de IA en el panel de Configuración cambia lo que usará el caso sin desmontar esta pantalla: se vuelve a preguntar solo eso.
  const servidorActual = estadoServidor.value;
  const claveServidor = servidorActual ? `${servidorActual.proveedor}|${servidorActual.modelo}` : "";
  const claveVista = useRef(claveServidor);
  useEffect(() => {
    if (claveServidor === claveVista.current) return;
    claveVista.current = claveServidor;
    void api.get<EstadoCaso>(`${base}/estado`).then(
      (est) => {
        setProveedor(est.proveedor_llm ?? null);
        setModeloCaso(est.modelo_llm ?? null);
      },
      () => {},
    );
  }, [claveServidor]);

  const ingesta: ResumenIngesta | null = estado ? ingestaDe(estado) : null;
  const autoBase = ingesta?.auto ?? AUTO_VACIO;
  const autoIlegible = ingesta?.auto_ilegible === true;
  // Con el historial perdido el servidor ya no acepta cambiar los roles ni el auto (borraría el fallo): solo lectura.
  const editable = Boolean(estado && (estado.estado === "revision" || estado.estado === "incompleto") && !trabajo && !estado.historial_perdido);
  const cuerpo = cuerpoRevision(cambios, autoBase, edicion);
  if (autoIlegible && editable) cuerpo.auto = { ...autoBase, ...cuerpo.auto };
  const nRoles = Object.keys(cambios).length;
  const sinLeer = ingesta?.sin_leer ?? [];
  const porConfirmar = ingesta ? sinConfirmar(ingesta.documentos, cambios) : [];
  const sinTexto = ingesta ? obligatoriosSinTexto(ingesta) : [];
  const sinTextoAlIniciar = ingesta && nRoles ? obligatoriosSinTexto(ingesta, cambios) : sinTexto;
  const soloJev = ingesta ? piezasSoloDeJev(ingesta, cambios) : {};
  const piezasDeJev = OBLIGATORIOS.filter((rol) => soloJev[rol]);
  const sinLectura = ingesta ? documentosSinLectura(ingesta, cambios) : [];
  const nAuto = Object.keys(cambiosAuto(autoBase, edicion)).length;
  // Mientras el término es el propuesto, "Recibido el" sigue a la fecha de reparto que se está editando.
  const terminoVista = termino && conRepartoEditado(termino, edicion.fecha_reparto);
  const terminoBase = terminoVista?.termino ?? null;
  const terminoEditable = Boolean(estado && estado.estado !== "terminado" && !trabajo);
  const terminoSucio = terminoVista !== null && terminoEditado(terminoBase, edTermino);
  const valoresVigentes = valoresTermino(terminoBase, edTermino);
  const errTermino = terminoSucio ? errorTermino(valoresVigentes) : null;
  // Las fechas del auto se revisan aquí con la política del servidor; lo que él rechace después se suma por campo.
  const erroresLocales = editable ? erroresAuto(autoBase, edicion) : {};
  const erroresDelAuto = { ...erroresServidor, ...erroresLocales };
  const avisosDelAuto = editable ? avisosAuto(autoBase, edicion, hoyColombia()) : {};
  const errAuto = Object.values(erroresLocales)[0] ?? null;
  // «Recibido el» posterior a hoy se avisa; guardarlo (o iniciar con el propuesto) pide confirmar que es correcto.
  const avisoTermino = terminoVista ? avisoPosteriorAHoy(ETIQUETA.recibido, valoresVigentes.inicio, hoyColombia()) : null;
  const pideConfirmarTermino = avisoTermino !== null && (terminoSucio || (editable && Boolean(terminoVista?.por_defecto)));
  const faltaConfirmarTermino = pideConfirmarTermino && fechaFuturaConfirmada !== valoresVigentes.inicio;
  const partes = [
    nRoles ? plural(nRoles, "rol cambiado", "roles cambiados") : null,
    nAuto ? "datos del auto editados" : null,
    terminoSucio && terminoEditable ? "término editado" : null,
  ].filter((p): p is string => p !== null);
  const resumenCambios = partes.length ? `${partes.length > 1 ? `${partes.slice(0, -1).join(", ")} y ${partes[partes.length - 1]}` : partes[0]}.` : null;
  // Lo que solo se puede guardar desde aquí: con la lectura en marcha o sin forma de guardarlo no hay nada que proteger.
  const sucio = !trabajo && !procesando && ((editable && (nRoles > 0 || nAuto > 0)) || (terminoEditable && terminoSucio));
  const guardia = useGuardiaSalida(sucio);

  const avisarError = (error: unknown, porDefecto: string, prefijo = "") => {
    if (error instanceof ErrorApi && error.estado === 409) {
      if (EN_CURSO.test(error.message)) {
        setAviso({
          tipo: "alerta",
          texto: "Ya hay una ejecución en curso para este caso.",
          enlace: { texto: "Ver el proceso", href: hrefEtapa(caso, "proceso") },
        });
      } else {
        // El caso cambió desde otra pestaña, otro equipo o la línea de comandos: los roles y el auto ya no se pueden aplicar; el término sí.
        const sinGuardar = nRoles > 0 || nAuto > 0 ? " Lo que cambió en los roles y en los datos del auto no se guardó." : "";
        const paso = esCasoCambiado(error) ? pasoActual(caso, error.detalle.estado) : null;
        setAviso({ tipo: "alerta", texto: `${prefijo}${error.message}${sinGuardar}`, ...(paso ? { enlace: { texto: paso.texto, href: paso.href } } : {}) });
        setCambios({});
        setEdicion({});
        setErroresServidor({});
      }
      void cargar();
      return;
    }
    setAviso({ tipo: "error", texto: prefijo + (error instanceof ErrorApi ? error.message : porDefecto) });
  };

  /** Lo que impide guardar hoy, o null: un término o una fecha del auto inválidos, o una fecha de recibido futura sin confirmar. */
  const bloqueo = (): AvisoVista | null => {
    const motivo = errTermino ?? errAuto;
    if (motivo) return { tipo: "error", texto: motivo };
    if (faltaConfirmarTermino) {
      return { tipo: "alerta", texto: "La fecha «Recibido el» es posterior a hoy: corríjala o marque que es correcta antes de guardar." };
    }
    return null;
  };

  /** El 409 «trabajo_previo»: la pestaña estaba desactualizada. Recarga lo que hay y pide confirmar antes de descartarlo. */
  const pedirDescarte = (error: unknown, cmd: Descarte["cmd"]): boolean => {
    if (!(error instanceof ErrorApi && error.estado === 409 && esDetalleDescarte(error.detalle))) return false;
    void cargar();
    setDescarte({ cmd, mensaje: error.detalle.mensaje });
    return true;
  };

  const recargarTermino = async (): Promise<TerminoRespuesta | null> => {
    const plazo = await api.get<TerminoRespuesta>(`${base}/termino`).catch(() => null);
    if (plazo) setTermino(plazo);
    return plazo;
  };

  /** conAutoGuardado: la revisión ya se guardó, así que el aviso de que el término no lo dice (no hay guardados a medias en silencio). */
  const guardarTermino = async (nuevo: Termino, conAutoGuardado = false): Promise<boolean> => {
    const prefijo = conAutoGuardado ? "Los datos del auto sí se guardaron, pero el término no. " : "";
    try {
      setTermino(await api.put<TerminoRespuesta>(`${base}/termino`, nuevo));
      setEdTermino({});
      return true;
    } catch (error) {
      if (error instanceof ErrorApi && error.estado === 422 && typeof error.detalle !== "string") {
        setAviso({ tipo: "error", texto: prefijo + motivoDelServidor(error.detalle) });
      } else {
        avisarError(error, "No se pudo guardar el término.", prefijo);
      }
      return false;
    }
  };

  /** Guarda lo editado. Con confirmar (al iniciar la redacción) también fija el término propuesto si el usuario no lo tocó. */
  const guardarRevision = async (confirmar = false): Promise<EstadoCaso | null> => {
    if (!estado) return null;
    const impedido = bloqueo();
    if (impedido) {
      setAviso(impedido);
      return null;
    }
    let actual: EstadoCaso = estado;
    let revisionGuardada = false;
    if (hayCambios(cuerpo)) {
      try {
        const respuesta = await api.put<EstadoCaso>(`${base}/revision`, cuerpo);
        actual = { ...respuesta, job_activo: null };
        setEstado(actual);
        setCambios({});
        setEdicion({});
        revisionGuardada = true;
        const repuestas = textoPartesRestauradas(cuerpo.auto, ingestaDe(actual)?.auto);
        if (repuestas) mostrarToast(repuestas, { tipo: "alerta", ms: 12000 });
      } catch (error) {
        const campos = error instanceof ErrorApi && error.estado === 422 ? erroresDeRevision(error.detalle) : {};
        if (Object.keys(campos).length) {
          setErroresServidor(campos);
          const soloAgencia = Object.keys(campos).every((clave) => clave === "accionante" || clave.startsWith("agente_oficioso"));
          setAviso({ tipo: "error", texto: `No se guardó ningún cambio: corrija ${soloAgencia ? "la agencia oficiosa marcada en los datos del auto" : "las fechas marcadas del auto"}.` });
        } else {
          avisarError(error, "No se pudo guardar la revisión.");
        }
        return null;
      }
    }
    let nuevoTermino = cuerpoTermino(terminoBase, edTermino);
    let vigente = termino;
    // Los roles y la fecha de reparto cambian el término propuesto: se vuelve a pedir si el usuario no lo editó.
    if (!nuevoTermino && revisionGuardada) vigente = (await recargarTermino()) ?? termino;
    if (!nuevoTermino && confirmar && vigente?.por_defecto && vigente.termino) {
      // Recalculado tras guardar los roles: el propuesto puede ser de una fecha futura que aún no se confirmó.
      const futura = fechaFuturaConfirmada === vigente.termino.inicio ? null : avisoPosteriorAHoy(ETIQUETA.recibido, vigente.termino.inicio, hoyColombia());
      if (futura) {
        setAviso({ tipo: "alerta", texto: `Los cambios sí se guardaron, pero el término no. ${futura} Marque que es correcta y vuelva a iniciar.` });
        return null;
      }
      nuevoTermino = vigente.termino;
    }
    if (nuevoTermino && !(await guardarTermino(nuevoTermino, revisionGuardada))) return null;
    return actual;
  };

  const guardarSoloTermino = async () => {
    setAviso(null);
    const impedido = bloqueo();
    if (impedido) {
      setAviso(impedido);
      return;
    }
    const nuevoTermino = cuerpoTermino(terminoBase, edTermino);
    if (!nuevoTermino) return;
    setGuardandoTermino(true);
    try {
      if (await guardarTermino(nuevoTermino)) mostrarToast("Término guardado.", { tipo: "ok" });
    } finally {
      setGuardandoTermino(false);
    }
  };

  const guardar = async () => {
    setAviso(null);
    setGuardando(true);
    try {
      if (await guardarRevision()) mostrarToast(autoIlegible && editable ? "Datos del auto recuperados y guardados." : "Cambios guardados.", { tipo: "ok" });
    } finally {
      setGuardando(false);
    }
  };

  const faltaClave = async (): Promise<boolean> => {
    await cargarEstadoServidor(true);
    return proveedorSinClave(estadoServidor.value, proveedor) !== null;
  };

  const iniciar = async () => {
    if (iniciandoAhora.current || autoIlegible) return;
    iniciandoAhora.current = true;
    setAviso(null);
    // La confirmación del descarte solo sobrevive a la reentrada deliberada por el diálogo de la clave.
    let reentrada = false;
    try {
      if (estado?.historial_perdido && !descarteConfirmado.current) {
        const perdido = estado.trabajo_previo?.length ? enumerar(estado.trabajo_previo) : "trabajo generado";
        setDescarte({
          cmd: "iniciar",
          mensaje: `Este caso tiene ${perdido} de una redacción anterior cuyo historial se perdió. Iniciar la redacción los descarta; ${COPIA_EN_PAPELERA}.`,
        });
        return;
      }
      if (sinLeer.length) {
        setAviso({ tipo: "alerta", texto: "Hay archivos agregados que la lectura no incluye. Léalos antes de iniciar la redacción." });
        return;
      }
      if (await faltaClave()) {
        reentrada = true;
        setPidiendoClave(true);
        return;
      }
      setIniciando(true);
      const guardado = await guardarRevision(true);
      if (!guardado) return;
      const revision = ingestaDe(guardado);
      if (guardado.estado !== "revision") {
        const faltan = (revision?.faltantes ?? []).map(etiquetaRol).join(", ");
        setAviso({ tipo: "alerta", texto: `Faltan piezas obligatorias${faltan ? `: ${faltan}` : ""}. Corrija los roles para iniciar la redacción.` });
        return;
      }
      if (revision?.avisos_contexto?.length && JSON.stringify(revision.avisos_contexto) !== JSON.stringify(ingesta?.avisos_contexto)) {
        setAviso({ tipo: "alerta", texto: "Se guardaron los cambios. Revise el nuevo aviso sobre lo que el modelo podrá leer antes de iniciar la redacción." });
        return;
      }
      const ilegibles = revision ? obligatoriosSinTexto(revision) : [];
      if (ilegibles.some((d) => sinTextoConfirmados.current[d.doc_id] !== d.rol)) {
        setConfirmandoRevisar(true);
        return;
      }
      const cuerpoRun: RunCuerpo = { cmd: "iniciar", ...(descarteConfirmado.current ? { descartar: true } : {}) };
      if (ilegibles.length) cuerpoRun.confirmar_sin_texto = ilegibles.map((d) => d.doc_id);
      descarteConfirmado.current = false;
      const { job_id } = await api.post<JobInicio>(`${base}/run`, cuerpoRun);
      casoActual.value = caso;
      jobActual.value = job_id;
      guardia.sinGuardia(() => navegar(hrefEtapa(caso, "proceso")));
    } catch (error) {
      if (error instanceof ErrorApi && error.estado === 422 && ["obligatorios_sin_texto", "archivos_sin_leer"].includes((error.detalle as { codigo?: string })?.codigo ?? "")) {
        setAviso({ tipo: "alerta", texto: error.message });
        void cargar();
      } else if (!pedirDescarte(error, "iniciar")) avisarError(error, "No se pudo iniciar la redacción.");
    } finally {
      if (!reentrada) descarteConfirmado.current = false;
      iniciandoAhora.current = false;
      setIniciando(false);
    }
  };

  const bajarEsfuerzo = async (esfuerzo: string) => {
    setBajandoEsfuerzo(true);
    try {
      await api.put("/api/ia", { effort: esfuerzo });
      void cargarEstadoServidor(true);
      await cargar();
      mostrarToast(`Esfuerzo de razonamiento: ${esfuerzo}. Rige para todos los casos; puede cambiarlo en Inteligencia artificial.`, { tipo: "ok" });
    } catch (error) {
      avisarError(error, "No se pudo cambiar el esfuerzo de razonamiento.");
    } finally {
      setBajandoEsfuerzo(false);
    }
  };

  const solicitarInicio = () => {
    if (iniciandoAhora.current || autoIlegible) return;
    sinTextoConfirmados.current = {};
    if (porConfirmar.length || sinTextoAlIniciar.length) setConfirmandoRevisar(true);
    else void iniciar();
  };

  const procesar = async (descartar = false, soloAgregados = false) => {
    setProcesando(true);
    setAviso(null);
    try {
      const cuerpoRun: RunCuerpo = { cmd: "nuevo", ...(descartar ? { descartar: true } : {}), ...(soloAgregados ? { solo_agregados: true } : {}) };
      const { job_id } = await api.post<JobInicio>(`${base}/run`, cuerpoRun);
      jobActual.value = job_id;
      setTrabajo({ id: job_id, cmd: "nuevo" });
    } catch (error) {
      if (!pedirDescarte(error, "nuevo")) avisarError(error, "No se pudo iniciar la lectura del expediente.");
    } finally {
      setProcesando(false);
    }
  };

  const confirmarDescarte = () => {
    if (!descarte) return;
    setDescarte(null);
    if (descarte.cmd === "nuevo") {
      void procesar(true);
    } else {
      descarteConfirmado.current = true;
      void iniciar();
    }
  };

  const cancelarDescarte = () => {
    descarteConfirmado.current = false;
    setDescarte(null);
  };

  const alAgregar = (resultado: InsumosAgregados) => {
    if (resultado.agregados === 0) {
      mostrarToast(`Ese contenido ya estaba en el caso (${plural(resultado.repetidos, "archivo")}): no se agregó nada.`, { tipo: "info" });
    } else {
      const repetidos = resultado.repetidos ? `; ${plural(resultado.repetidos, "archivo ya estaba", "archivos ya estaban")}` : "";
      const lectura = ingesta ? " Aún no se leen: use «Leer los archivos agregados»." : "";
      mostrarToast(`Se agregaron ${plural(resultado.agregados, "archivo")}${repetidos}.${lectura}`, { tipo: "ok", ms: 10000 });
    }
    void cargar();
  };

  const agregarDocs = useAgregarDocumentos(caso, alAgregar);

  const alPerderseLectura = () => {
    setTrabajo(null);
    setAviso({
      tipo: "alerta",
      pasivo: true,
      texto:
        "No se pudo confirmar la lectura del expediente: el servidor ya no tiene ese trabajo (probablemente se reinició). Esta pantalla muestra lo que quedó guardado; si faltan documentos, vuelva a procesarlos.",
    });
    void cargar();
  };

  const alTerminarLectura = (job: JobEstado) => {
    setTrabajo(null);
    if (job.estado !== "error") {
      setCambios({});
      setEdicion({});
      setEdTermino({});
      setErroresServidor({});
      setFechaFuturaConfirmada(null);
    }
    const copia = job.resultado?.papelera;
    if (job.estado === "error") setAviso({ tipo: "error", pasivo: true, texto: job.error || "La lectura del expediente falló." });
    else if (copia) {
      mostrarToast(`Expediente leído. Lo anterior se descartó y una copia del caso quedó en la papelera durante 30 días (${copia}).`, { tipo: "ok", ms: 12000 });
    } else mostrarToast("Expediente leído.", { tipo: "ok" });
    void cargar();
  };

  const cambiarRol = (doc: DocResumen, rol: RolDoc) => {
    setCambios((previo) => {
      const siguiente = { ...previo };
      if (rol === doc.rol && !doc.ajeno && !doc.revisar) delete siguiente[doc.doc_id];
      else siguiente[doc.doc_id] = rol;
      return siguiente;
    });
  };

  const conservar = (doc: DocResumen, marcado: boolean) => {
    setCambios((previo) => {
      const siguiente = { ...previo };
      const actual = previo[doc.doc_id] ?? doc.rol;
      if (marcado) siguiente[doc.doc_id] = actual === doc.rol && doc.rol_si_es_del_caso ? doc.rol_si_es_del_caso : actual;
      else if (actual !== doc.rol && actual !== doc.rol_si_es_del_caso) siguiente[doc.doc_id] = actual;
      else delete siguiente[doc.doc_id];
      return siguiente;
    });
  };

  const alternar = (doc: DocResumen) => {
    setAbiertos((previo) => {
      const siguiente = new Set(previo);
      if (!siguiente.delete(doc.doc_id)) siguiente.add(doc.doc_id);
      return siguiente;
    });
  };

  // Un aviso de validación o de rechazo no se queda pegado mientras se corrige.
  const cambiarAuto = (clave: ClaveAuto, valor: string) => {
    setAviso(null);
    setErroresServidor({});
    setEdicion((previo) => ({ ...previo, [clave]: valor }));
  };
  const cambiarAgencia = (activa: boolean) => {
    setAviso(null);
    setErroresServidor({});
    setEdicion((previo) => ({ ...previo, agencia: activa }));
  };
  const cambiarTitular = (valor: string) => {
    setAviso(null);
    setErroresServidor({});
    setEdicion((previo) => ({ ...previo, titular: valor }));
  };
  const cambiarTermino = (campo: CampoTermino, valor: string) => {
    setAviso(null);
    setEdTermino((previo) => ({ ...previo, [campo]: valor }));
  };

  const cabeza = <Cabeza caso={caso} info={info} nDocs={ingesta?.documentos.length} />;
  // El diálogo del descarte va aquí y no en una rama: tras el 409 la pantalla se recarga y puede cambiar de rama.
  const raiz = (hijos: ComponentChildren) => (
    <div data-vista="documentos" class="docs">
      {cabeza}
      {hijos}
      <DialogoDescartar
        abierto={descarte !== null}
        cmd={descarte?.cmd ?? "nuevo"}
        mensaje={descarte?.mensaje ?? ""}
        onCancelar={cancelarDescarte}
        onConfirmar={confirmarDescarte}
      />
      <DialogoSalida abierto={guardia.destino !== null} onQuedarse={guardia.quedarse} onSalir={guardia.salir}>
        <p>Si sale ahora, pierde lo que cambió en esta pantalla{resumenCambios ? `: ${resumenCambios.replace(/\.$/, "")}` : ""}.</p>
      </DialogoSalida>
      <DialogoAgregar control={agregarDocs} />
    </div>
  );

  if (!estado && noExiste) {
    return (
      <div data-vista="documentos" class="docs">
        <Migas items={[{ texto: "Inicio", href: "#/" }, { texto: "Segunda instancia", href: "#/segunda" }, { texto: caso }]} />
        <CasoNoEncontrado />
      </div>
    );
  }

  if (!estado) {
    return raiz(
      errorCarga ? (
        <Aviso tipo="error" acciones={<Boton onClick={() => void cargar()}>Reintentar</Boton>}>
          {errorCarga}
        </Aviso>
      ) : (
        <Cargando texto="Cargando los documentos…" />
      ),
    );
  }

  const avisoActual = aviso && (
    <Aviso
      tipo={aviso.tipo}
      acciones={aviso.enlace && <Boton href={aviso.enlace.href}>{aviso.enlace.texto}</Boton>}
    >
      {aviso.texto}
    </Aviso>
  );

  if (trabajo?.cmd === "nuevo") {
    return raiz(
      <>
        {avisoActual}
        <Progreso jobId={trabajo.id} onFin={alTerminarLectura} onPerdido={alPerderseLectura} />
      </>,
    );
  }

  if (!ingesta) {
    const nInsumos = info?.n_insumos;
    return raiz(
      <>
        {avisoActual}
        {estado.error && !trabajo && <Aviso tipo="error">{estado.error}</Aviso>}
        {trabajo ? (
          <Aviso tipo="info" acciones={<Boton href={hrefEtapa(caso, "proceso")}>Ver el proceso</Boton>}>
            Hay una ejecución en curso para este caso.
          </Aviso>
        ) : nInsumos === 0 ? (
          <Vacio titulo="Este caso no tiene archivos">Suba la carpeta del expediente desde la lista de casos.</Vacio>
        ) : (
          <section class="docs-bloque docs-inicio" aria-labelledby="docs-leer-t">
            <h2 id="docs-leer-t">Los documentos aún no se han leído</h2>
            <p class="sub">
              {nInsumos ? `El caso tiene ${plural(nInsumos, "archivo")}. ` : ""}Al procesarlos se lee y clasifica cada documento y se genera el auto que asume el
              conocimiento.
            </p>
            <div class="docs-inicio-acciones">
              <Boton variante="primario" grande cargando={procesando} onClick={() => void procesar()}>
                Procesar los documentos
              </Boton>
              <BotonesAgregar control={agregarDocs} ocupado={procesando} />
            </div>
            <FormatoDelCaso caso={caso} editable={estado.estado === "sin_iniciar" && !estado.historial_perdido} sinIniciar onAplicado={() => void cargar()} />
          </section>
        )}
      </>,
    );
  }

  const faltantes = ingesta.faltantes;
  const esperados = ingesta.esperados_faltantes;
  const alertas = ingesta.alertas;
  const alertasServidor = ingesta.alertas_servidor ?? [];
  const servidor = estadoServidor.value;
  const proveedorDeLaRedaccion = servidor ? (proveedor ?? servidor.proveedor) : null;
  const modelo = !servidor ? null : proveedorDeLaRedaccion === "fake" ? "el proveedor de prueba" : nombreModelo(modeloCaso ?? servidor.modelo);
  const origenClave = servidor && proveedorDeLaRedaccion === servidor.proveedor ? servidor.clave_origen : "administracion";
  const conOrigen = servidor && proveedorDeLaRedaccion && proveedorDeLaRedaccion !== "fake" && (proveedorDeLaRedaccion === servidor.proveedor || claveDe(servidor, proveedorDeLaRedaccion));
  const enviaA =
    proveedorDeLaRedaccion && proveedorDeLaRedaccion !== "fake"
      ? `${DATOS_PROVEEDOR[proveedorDeLaRedaccion].nombre}${conOrigen ? `, ${origenClave === "propio" ? "con su propia clave" : "con la clave que configuró la administración"}` : ""}`
      : null;
  const claveProblema =
    servidor && proveedorDeLaRedaccion === servidor.proveedor && servidor.clave_origen === "administracion" && servidor.clave_estado !== "lista" ? servidor.clave_mensaje : null;
  const previas = salidasPrevias(estado.salidas ?? []);

  const repetidos = info?.mismo_radicado ?? [];
  const rotulos = info ? rotularRepetidos(info, repetidos) : null;

  return raiz(
    <>
      {aviso?.pasivo && avisoActual}
      {repetidos.length > 0 && (
        <Aviso
          tipo="alerta"
          class="aviso-repetidos"
          titulo="Este radicado ya está en otro caso"
          acciones={repetidos.map((otro, i) => (
            <Boton key={otro.id} href={hrefEtapa(otro.id, "documentos")}>
              Abrir {rotulos?.otros[i] ?? `«${otro.nombre}»`}
            </Boton>
          ))}
        >
          {repetidos.length === 1 ? "Hay otro caso" : `Hay otros ${repetidos.length} casos`} con el mismo radicado: {enumerar(rotulos?.otros ?? [])}
          {rotulos?.propio ? `; este caso es ${rotulos.propio}` : ""}. Si subió
          el expediente dos veces, elimine el que no vaya a usar desde la lista de casos (queda 30 días en la papelera): cada copia se redacta por separado y pueden terminar con
          decisiones distintas.
        </Aviso>
      )}
      {estado.error && estado.estado === "error" && !trabajo && (
        <Aviso tipo="error" acciones={<Boton href={hrefEtapa(caso, "proceso")}>Ver el proceso</Boton>}>
          {estado.error}
        </Aviso>
      )}
      {estado.error && estado.estado !== "error" && !trabajo && <Aviso tipo="error">{estado.error}</Aviso>}
      {trabajo && (
        <Aviso tipo="info" acciones={<Boton href={hrefEtapa(caso, "proceso")}>Ver el proceso</Boton>}>
          Hay una ejecución en curso para este caso.
        </Aviso>
      )}
      {estado.historial_perdido && !trabajo && (
        <Aviso
          tipo="alerta"
          titulo="Este caso perdió su historial de redacción"
          acciones={
            <Boton onClick={() => void procesar()} cargando={procesando}>
              Volver a procesar los documentos
            </Boton>
          }
        >
          Tiene {enumerar(estado.trabajo_previo ?? [])} de una redacción anterior, pero el historial que los produjo ya no está disponible. Iniciar la redacción o volver
          a procesar los documentos los descarta ({COPIA_EN_PAPELERA}); mientras tanto no se pueden cambiar los roles ni los datos del auto.
        </Aviso>
      )}
      {!editable && !trabajo && !estado.historial_perdido && <Aviso>La redacción ya inició; la clasificación de los documentos no se puede cambiar.</Aviso>}
      {editable && sinLeer.length > 0 && (
        <Aviso
          tipo="alerta"
          class="aviso-sin-leer"
          titulo="Hay archivos agregados que aún no se leen"
          acciones={
            <Boton variante="primario" onClick={() => setConfirmandoAgregados(true)} cargando={procesando}>
              Leer los archivos agregados
            </Boton>
          }
        >
          <ul class="docs-alertas">
            {sinLeer.map((ruta) => (
              <li key={ruta}>{ruta}</li>
            ))}
          </ul>
          <span class="docs-nota">
            Lo que se ve abajo (piezas obligatorias, roles, alertas y datos del auto) no los cuenta hasta que se lean, y no se puede iniciar la redacción antes.
          </span>
        </Aviso>
      )}
      <div class="docs-avisos">
        {!trabajo && Boolean(ingesta.avisos_contexto?.length) && (
          <Aviso tipo="alerta" class="aviso-lectura" titulo="Antes de iniciar: el modelo no leerá todo el texto">
            <ul class="docs-alertas">
              {ingesta.avisos_contexto?.map((texto) => <li key={texto}>{texto}</li>)}
            </ul>
          </Aviso>
        )}
        <Aviso
          tipo={faltantes.length || sinTexto.length || piezasDeJev.length ? "alerta" : "ok"}
          titulo={
            faltantes.length
              ? "Faltan piezas obligatorias"
              : sinTexto.length
                ? "Hay piezas obligatorias sin texto legible"
                : piezasDeJev.length
                  ? "Hay piezas obligatorias que solo sugiere Jev"
                  : "Están las piezas obligatorias"
          }
        >
          <span class="docs-piezas">
            {OBLIGATORIOS.map((rol) => {
              const falta = faltantes.includes(rol);
              const ilegibles = sinTexto.filter((d) => d.rol === rol);
              const deJev = soloJev[rol] ?? [];
              return (
                <span key={rol}>
                  <span aria-hidden="true">{falta ? "✗" : ilegibles.length || deJev.length ? "⚠" : "✓"}</span>
                  {!ilegibles.length && !deJev.length && <span class="solo-lectura">{falta ? "Falta: " : "Está: "}</span>} {etiquetaRol(rol)}
                  {ilegibles.length > 0 && <span class="docs-sin-texto"> ({ilegibles.map((d) => d.nombre).join(", ")} sin texto legible)</span>}
                  {ilegibles.length === 0 && deJev.length > 0 && (
                    <span class="docs-sin-texto"> (solo la sugiere Jev: {deJev.map((d) => d.nombre).join(", ")})</span>
                  )}
                </span>
              );
            })}
          </span>
          {faltantes.length > 0 && sinLectura.length > 0 && (
            <span class="docs-nota">
              {enumerar(sinLectura.map((d) => `«${d.nombre}»`))} {sinLectura.length === 1 ? "no tiene texto legible (es imagen o no se pudo abrir)" : "no tienen texto legible (son imagen o no se pudieron abrir)"}:{" "}
              {sinLectura.length === 1 ? "puede ser" : "pueden ser"} {faltantes.length === 1 ? "la pieza que falta" : "las piezas que faltan"}. Si {sinLectura.length === 1 ? "lo es" : "lo son"}, asigne el rol a
              mano en la lista; si no, pida {sinLectura.length === 1 ? "una versión legible" : "versiones legibles"}. El requerimiento de abajo ya distingue lo que no se recibió de lo que no se pudo leer.
            </span>
          )}
          {piezasDeJev.length > 0 && (
            <span class="docs-nota">
              El código no halló rasgos de {enumerar(piezasDeJev.map((rol) => `«${etiquetaRol(rol)}»`))} en esos documentos: el rol lo asignó Jev. Revise que sean las piezas correctas y, si no lo son,
              cambie su rol.
            </span>
          )}
          {faltantes.length > 0 && editable && (
            <span class="docs-nota">
              Si algún documento está mal clasificado, corrija su rol. Si faltan archivos, agréguelos a este caso con «Agregar documentos»: no hace falta subir todo de nuevo y se
              conservan sus correcciones.
            </span>
          )}
          {sinTexto.length > 0 && (
            <span class="docs-nota">El modelo no podrá leer estas piezas. Al iniciar la redacción se le pedirá confirmar que continúa de todos modos.</span>
          )}
        </Aviso>
        {esperados.length > 0 && (
          <Aviso titulo="No se encontró (se continúa sin ello)">{esperados.map(etiquetaRol).join(", ")}.</Aviso>
        )}
        {alertas.length > 0 && (
          <Aviso tipo="alerta" titulo="Alertas de la lectura">
            <ul class="docs-alertas">
              {alertas.map((texto) => (
                <li key={texto}>{texto}</li>
              ))}
            </ul>
          </Aviso>
        )}
        {alertasServidor.length > 0 && (
          <Aviso tipo="info" class="aviso-servidor" titulo="Aviso para quien administra el servidor">
            <ul class="docs-alertas">
              {alertasServidor.map((texto) => (
                <li key={texto}>{texto}</li>
              ))}
            </ul>
          </Aviso>
        )}
      </div>
      {editable && (
        <div class="docs-agregar">
          <span>¿Faltan archivos o llegaron nuevos? Agréguelos a este caso sin subir todo de nuevo.</span>
          <BotonesAgregar control={agregarDocs} ocupado={procesando || guardando || iniciando} />
        </div>
      )}
      <ul class="docs-lista" aria-label="Documentos del expediente">
        {ingesta.documentos.map((doc) => (
          <FilaDoc
            key={doc.doc_id}
            doc={doc}
            rol={cambios[doc.doc_id] ?? doc.rol}
            tocado={doc.doc_id in cambios}
            editable={editable}
            abierto={abiertos.has(doc.doc_id)}
            onRol={cambiarRol}
            onConservar={conservar}
            onAlternar={alternar}
          />
        ))}
      </ul>
      {nRoles > 0 && <p class="docs-ayuda">Los roles cambiados se aplican al guardar; entonces se vuelve a revisar si están las piezas obligatorias y qué texto podrá leer el modelo.</p>}
      {editable && (
        <p class="docs-ayuda docs-releer">
          Si Jev no respondió o cambió su modo después de crear el caso, la lectura no lo refleja hasta que se repita. Se conservan los roles que usted fijó.{" "}
          <Boton variante="fantasma" onClick={() => setConfirmandoReleer(true)} cargando={procesando}>
            Volver a leer el expediente
          </Boton>
        </p>
      )}
      <FormAuto
        base={autoBase}
        edicion={edicion}
        editable={editable}
        autoIlegible={autoIlegible}
        onCambio={cambiarAuto}
        accionantes={ingesta.metadatos?.accionantes ?? []}
        onAgencia={cambiarAgencia}
        onTitular={cambiarTitular}
        errores={erroresDelAuto}
        avisos={avisosDelAuto}
        avisoTermino={avisoTermino}
        pideConfirmarTermino={pideConfirmarTermino}
        terminoConfirmado={!faltaConfirmarTermino}
        onConfirmarTermino={(marcado) => setFechaFuturaConfirmada(marcado ? valoresVigentes.inicio : null)}
        termino={terminoVista}
        edicionTermino={edTermino}
        onCambioTermino={cambiarTermino}
        terminoEditable={terminoEditable}
        onGuardarTermino={() => void guardarSoloTermino()}
        guardandoTermino={guardandoTermino}
      />
      <FormatoDelCaso caso={caso} editable={editable && !procesando && !guardando && !iniciando && !guardandoTermino} enCurso={Boolean(trabajo) || procesando || guardando || iniciando || guardandoTermino} onAplicado={() => void cargar()} />
      <Generados caso={caso} salidas={previas} />
      <Barra
        caso={caso}
        estado={estado.estado}
        enCurso={Boolean(trabajo)}
        resumenCambios={resumenCambios}
        autoIlegible={autoIlegible}
        autoEditable={editable}
        sinLeer={sinLeer.length > 0}
        modelo={modelo}
        enviaA={enviaA}
        claveProblema={claveProblema}
        guardando={guardando}
        iniciando={iniciando}
        riesgoSalida={ingesta.riesgo_salida ?? null}
        bajandoEsfuerzo={bajandoEsfuerzo}
        onGuardar={() => void guardar()}
        onIniciar={solicitarInicio}
        onBajarEsfuerzo={() => ingesta.riesgo_salida && void bajarEsfuerzo(ingesta.riesgo_salida.alternativa)}
        aviso={!aviso?.pasivo && avisoActual}
      />
      <DialogoClave
        abierto={pidiendoClave}
        proveedor={estadoServidor.value ? proveedorDelCaso(estadoServidor.value, proveedor) : "anthropic"}
        onCerrar={() => {
          setPidiendoClave(false);
          descarteConfirmado.current = false;
        }}
        onGuardada={() => {
          setPidiendoClave(false);
          void iniciar();
        }}
      />
      <DialogoReleer
        abierto={confirmandoReleer}
        sinGuardar={resumenCambios ? resumenCambios.replace(/\.$/, "") : null}
        onCancelar={() => setConfirmandoReleer(false)}
        onConfirmar={() => {
          setConfirmandoReleer(false);
          void procesar();
        }}
      />
      <DialogoReleer
        abierto={confirmandoAgregados}
        soloAgregados
        sinGuardar={resumenCambios ? resumenCambios.replace(/\.$/, "") : null}
        onCancelar={() => setConfirmandoAgregados(false)}
        onConfirmar={() => {
          setConfirmandoAgregados(false);
          void procesar(false, true);
        }}
      />
      <DialogoRevisar
        abierto={confirmandoRevisar}
        documentos={porConfirmar}
        sinTexto={sinTextoAlIniciar}
        onVolver={() => setConfirmandoRevisar(false)}
        onContinuar={() => {
          sinTextoConfirmados.current = Object.fromEntries(sinTextoAlIniciar.map((d) => [d.doc_id, d.rol]));
          setConfirmandoRevisar(false);
          void iniciar();
        }}
      />
    </>,
  );
}
