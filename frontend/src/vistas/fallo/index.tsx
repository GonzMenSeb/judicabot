import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { api, cancelable, ErrorApi, esAbortado, esCasoNoEncontrado, mensajeDeError } from "../../api";
import type { CasoResumen, Vista } from "../../api/contrato";
import { useTitulo } from "../../estado";
import { Aviso, Boton, Cargando, CasoNoEncontrado, LimiteError, Migas, Pasos } from "../../ui";
import type { EtapaPaso } from "../../ui";
import type { PropsVista } from "../tipos";
import { gruposDeReglas } from "../reglas";
import { Descargas } from "./Descargas";
import { DialogoRegenerar } from "./Regenerar";
import { RevisionRequerida } from "./Revision";
import { Visor } from "./Visor";
import {
  agruparSalidas,
  calcularAvisos,
  citasDeEstado,
  citasDeVista,
  destinoSinFallo,
  esVistaLegible,
  faltanSalidas,
  faltasDeVista,
  rutaFallo,
} from "./datos";
import type { EstadoCaso, InfoCaso, SalidasRespuesta } from "./tipos";
import { limiteCaso } from "../avanceCaso";
import "./estilos.css";

interface SinVista {
  motivo: string;
  reintentable: boolean;
}

type Carga =
  | { fase: "cargando" }
  | { fase: "no_existe" }
  | { fase: "error"; mensaje: string }
  | {
      fase: "listo";
      vista: Vista | null;
      sinVista: SinVista | null;
      archivos: string[];
      pendientes: Record<string, string[]> | null;
      sinRevisar: string[];
      estado: EstadoCaso | null;
      info: InfoCaso | null;
      limite: EtapaPaso;
    };

const VISTA_ILEGIBLE = "La vista previa del fallo tiene una forma que esta pantalla no puede dibujar.";

type Resultado<T> = { ok: true; valor: T } | { ok: false; error: unknown };

const capturar = <T,>(promesa: Promise<T>): Promise<Resultado<T>> =>
  promesa.then(
    (valor) => ({ ok: true as const, valor }),
    (error: unknown) => ({ ok: false as const, error }),
  );

const esEstado = (error: unknown, estado: number) => error instanceof ErrorApi && error.estado === estado;

const mensajeDe = (error: unknown) => mensajeDeError(error, "Ocurrió un error inesperado en la pantalla. Recargue la página e intente de nuevo.");

function infoDe(resumen: CasoResumen | null, caso: string, estado: EstadoCaso | null): InfoCaso | null {
  if (resumen) return resumen;
  const md = estado?.resumen?.metadatos;
  if (!md) return null;
  return { nombre: caso, radicado: md.cui_2a ?? md.cui_1a ?? null, juzgado_a_quo: md.juzgado_a_quo ?? null };
}

function useFallo(caso: string) {
  const [carga, setCarga] = useState<Carga>({ fase: "cargando" });
  const senal = useRef(cancelable());

  const cargar = useCallback(async () => {
    const signal = senal.current();
    const base = `/api/casos/${encodeURIComponent(caso)}`;
    setCarga({ fase: "cargando" });
    const [vista, salidas, estado, resumen] = await Promise.all([
      capturar(api.get<Vista>(`${base}/vista/fallo`, { signal })),
      capturar(api.get<SalidasRespuesta>(`${base}/salidas`, { signal })),
      capturar(api.get<EstadoCaso>(`${base}/estado`, { signal })),
      capturar(api.get<CasoResumen>(`${base}/resumen`, { signal })),
    ]);
    if (signal.aborted) return;
    const abortado = [vista, salidas, estado].find((r) => !r.ok && esAbortado(r.error));
    if (abortado) return;

    if ((!salidas.ok && esEstado(salidas.error, 404)) || (!vista.ok && esCasoNoEncontrado(vista.error))) {
      setCarga({ fase: "no_existe" });
      return;
    }
    const estadoCaso = estado.ok ? estado.valor : null;
    const archivos = salidas.ok ? salidas.valor.archivos : (estadoCaso?.salidas ?? []);
    if (!vista.ok && !esEstado(vista.error, 404) && rutaFallo(archivos) === null) {
      setCarga({ fase: "error", mensaje: mensajeDe(vista.error) });
      return;
    }
    let sinVista: SinVista | null = null;
    if (!vista.ok) {
      sinVista = esEstado(vista.error, 404)
        ? { motivo: mensajeDe(vista.error), reintentable: false }
        : { motivo: `No se pudo cargar la vista previa: ${mensajeDe(vista.error)}`, reintentable: true };
    } else if (!esVistaLegible(vista.valor)) {
      sinVista = { motivo: VISTA_ILEGIBLE, reintentable: false };
    }
    setCarga({
      fase: "listo",
      vista: vista.ok && !sinVista ? vista.valor : null,
      sinVista,
      archivos,
      pendientes: salidas.ok ? (salidas.valor.pendientes ?? null) : null,
      sinRevisar: salidas.ok ? (salidas.valor.sin_revisar ?? []) : [],
      estado: estadoCaso,
      info: infoDe(resumen.ok ? resumen.valor : null, caso, estadoCaso),
      limite: limiteCaso(resumen.ok ? resumen.valor : null, estadoCaso),
    });
  }, [caso]);

  useEffect(() => {
    void cargar();
    const cancelarPendiente = senal.current;
    return () => {
      cancelarPendiente();
    };
  }, [cargar]);

  return { carga, recargar: cargar };
}

function Cabeza({ caso, info, limite }: { caso: string; info: InfoCaso | null; limite: EtapaPaso }) {
  const nombre = info?.nombre ?? caso;
  return (
    <>
      <Migas items={[{ texto: "Inicio", href: "#/" }, { texto: "Segunda instancia", href: "#/segunda" }, { texto: nombre }]} />
      <header class="fallo-cabeza">
        <h1 class="titulo">{nombre}</h1>
        {info && (info.radicado || info.juzgado_a_quo) && (
          <div class="fallo-meta">
            {info.radicado && <span>Radicado {info.radicado}</span>}
            {info.juzgado_a_quo && <span>{info.juzgado_a_quo}</span>}
          </div>
        )}
      </header>
      <Pasos caso={caso} actual="fallo" limite={limite} />
    </>
  );
}

interface PropsSinVista {
  sinVista: SinVista;
  hayFallo: boolean;
  onReintentar: () => void;
  /** Solo con un caso terminado y sin una ejecución en curso: abre la confirmación para volver a generar el fallo y su vista previa. */
  onRegenerar?: () => void;
}

function SinVistaAviso({ sinVista, hayFallo, onReintentar, onRegenerar }: PropsSinVista) {
  const acciones =
    sinVista.reintentable || onRegenerar ? (
      <>
        {sinVista.reintentable && <Boton onClick={onReintentar}>Reintentar</Boton>}
        {onRegenerar && (
          <Boton variante={sinVista.reintentable ? "secundario" : "primario"} onClick={onRegenerar}>
            Regenerar el fallo
          </Boton>
        )}
      </>
    ) : undefined;
  return (
    <Aviso tipo="alerta" titulo="El fallo no tiene vista previa" acciones={acciones}>
      {sinVista.motivo} {hayFallo && "El fallo se puede descargar: ábralo en Word y revíselo allí antes de firmar."}
      {onRegenerar && " Regenerar el fallo vuelve a generar su vista previa con la decisión ya guardada, sin llamar a la IA."}
    </Aviso>
  );
}

function FalloCaso({ caso }: { caso: string }) {
  const { carga, recargar } = useFallo(caso);
  const [regenerando, setRegenerando] = useState(false);
  const info = carga.fase === "listo" ? carga.info : null;
  useTitulo(`Fallo · ${info?.nombre ?? caso}`);

  if (carga.fase === "cargando") return <Cargando texto="Cargando el fallo…" />;

  if (carga.fase === "no_existe" || carga.fase === "error") {
    return (
      <div data-vista="fallo" class="fallo">
        <Migas items={[{ texto: "Inicio", href: "#/" }, { texto: "Segunda instancia", href: "#/segunda" }, { texto: caso }]} />
        {carga.fase === "no_existe" ? (
          <CasoNoEncontrado />
        ) : (
          <Aviso tipo="error" titulo="No se pudo cargar el fallo" acciones={<Boton onClick={() => void recargar()}>Reintentar</Boton>}>
            {carga.mensaje}
          </Aviso>
        )}
      </div>
    );
  }

  const { vista, sinVista, archivos, estado } = carga;
  const principal = rutaFallo(archivos);

  if (!vista && !principal && estado?.estado !== "terminado" && !faltanSalidas(estado)) {
    const { texto, destino } = destinoSinFallo(caso, estado);
    return (
      <div data-vista="fallo" class="fallo">
        <Cabeza caso={caso} info={carga.info} limite={carga.limite} />
        <Aviso
          tipo="info"
          titulo="Aún no hay fallo para este caso"
          acciones={<Boton variante="primario" href={destino.href}>{destino.texto}</Boton>}
        >
          {texto}
        </Aviso>
      </div>
    );
  }

  const citas = vista ? citasDeVista(vista) : estado?.resumen?.citas ? citasDeEstado(estado.resumen.citas) : null;
  const reglas = estado?.estado === "terminado" ? estado.resumen?.reglas_sin_cumplir : undefined;
  const gruposReglas = gruposDeReglas(reglas);
  const avisos = calcularAvisos({
    citas,
    alertas: estado?.resumen?.alertas,
    reglas,
    archivos,
    faltas: vista ? faltasDeVista(vista) : null,
    pendientes: carga.pendientes,
    sinRevisar: carga.sinRevisar,
  });
  const grupos = agruparSalidas(archivos, principal, carga.pendientes);
  const onRegenerar = estado?.estado === "terminado" && !estado.job_activo ? () => setRegenerando(true) : undefined;

  return (
    <div data-vista="fallo" class="fallo">
      <Cabeza caso={caso} info={carga.info} limite="fallo" />
      <div class="dos res">
        <div>
          {estado?.historial_perdido && (
            <Aviso tipo="alerta" class="fallo-historial">
              Este fallo es de una redacción anterior: el caso perdió su historial de redacción. Si vuelve a iniciar la redacción, se reemplazará.
            </Aviso>
          )}
          {gruposReglas.length > 0 && (
            <RevisionRequerida caso={caso} grupos={gruposReglas} proveedor={estado?.proveedor_llm ?? null} ocupado={Boolean(estado?.job_activo)} />
          )}
          {vista ? (
            <LimiteError alFallar={() => <SinVistaAviso sinVista={{ motivo: VISTA_ILEGIBLE, reintentable: false }} hayFallo={Boolean(principal)} onReintentar={() => void recargar()} onRegenerar={onRegenerar} />}>
              <Visor vista={vista} />
            </LimiteError>
          ) : (
            <SinVistaAviso sinVista={sinVista ?? { motivo: "El fallo no tiene vista previa.", reintentable: false }} hayFallo={Boolean(principal)} onReintentar={() => void recargar()} onRegenerar={onRegenerar} />
          )}
        </div>
        <Descargas caso={caso} principal={principal} grupos={grupos} avisos={avisos} estado={estado} requiereRevision={gruposReglas.length > 0} onActualizar={() => void recargar()} onRegenerar={vista ? onRegenerar : undefined} />
      </div>
      {onRegenerar && <DialogoRegenerar caso={caso} abierto={regenerando} onCerrar={() => setRegenerando(false)} />}
    </div>
  );
}

export default function Fallo({ caso }: PropsVista) {
  if (!caso) {
    return (
      <div data-vista="fallo" class="fallo">
        <Aviso tipo="error" titulo="Falta el caso" acciones={<Boton href="#/segunda">Volver a los casos</Boton>}>
          La dirección no indica de qué caso es el fallo.
        </Aviso>
      </div>
    );
  }
  return <FalloCaso caso={caso} />;
}
