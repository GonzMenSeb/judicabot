import { useEffect, useState } from "preact/hooks";
import { api, ErrorApi, esAbortado } from "../../api";
import type { CasoResumen } from "../../api/contrato";
import { useTitulo } from "../../estado";
import { Aviso, Boton, Cargando, CasoNoEncontrado, Migas, Pasos, Vacio } from "../../ui";
import { limiteCaso } from "../avanceCaso";
import type { PropsVista } from "../tipos";
import { AccionFinal, BloqueError, baseCaso } from "./Acciones";
import { Seguimiento } from "./Seguimiento";
import { cargar } from "./carga";
import type { EstadoCaso } from "./tipos";
import "./estilos.css";

type Origen =
  | { fase: "cargando" }
  | { fase: "no_existe" }
  | { fase: "error"; mensaje: string }
  | { fase: "job"; jobId: string }
  | { fase: "sin_job"; estado: EstadoCaso; jobPerdido: boolean };

function VistaProceso({ caso }: { caso: string }) {
  const [origen, setOrigen] = useState<Origen>({ fase: "cargando" });
  const [version, setVersion] = useState(0);
  const [resumen, setResumen] = useState<CasoResumen | null>(null);
  const [estado, setEstado] = useState<EstadoCaso | null>(null);
  const [perdidoVisto, setPerdidoVisto] = useState(false);

  const nombre = resumen?.nombre ?? caso;
  useTitulo(`Proceso · ${nombre}`);

  useEffect(() => {
    const control = new AbortController();
    setResumen(null);
    setPerdidoVisto(false);
    api.get<CasoResumen>(`/api/casos/${encodeURIComponent(caso)}/resumen`, { signal: control.signal }).then(setResumen, () => {});
    return () => control.abort();
  }, [caso]);

  useEffect(() => {
    const control = new AbortController();
    setOrigen({ fase: "cargando" });
    setEstado(null);
    cargar(caso, control.signal).then(
      (carga) => {
        if (carga.jobId) {
          setOrigen({ fase: "job", jobId: carga.jobId });
        } else {
          setOrigen({ fase: "sin_job", estado: carga.estado, jobPerdido: carga.jobPerdido });
        }
        setEstado(carga.estado);
      },
      (error) => {
        if (esAbortado(error)) return;
        if (error instanceof ErrorApi && error.estado === 404) {
          setOrigen({ fase: "no_existe" });
          return;
        }
        setOrigen({ fase: "error", mensaje: error instanceof Error ? error.message : "No se pudo consultar el caso." });
      },
    );
    return () => control.abort();
  }, [caso, version]);

  const reintentar = () => setVersion((v) => v + 1);
  const perderse = () => {
    setPerdidoVisto(true);
    reintentar();
  };
  const nuevoJob = (jobId: string) => {
    setPerdidoVisto(false);
    setEstado(null);
    setOrigen({ fase: "job", jobId });
  };

  if (origen.fase === "no_existe") {
    return (
      <div data-vista="proceso">
        <Migas items={[{ texto: "Inicio", href: "#/" }, { texto: "Segunda instancia", href: "#/segunda" }, { texto: caso }]} />
        <CasoNoEncontrado />
      </div>
    );
  }

  return (
    <div data-vista="proceso">
      <Migas items={[{ texto: "Inicio", href: "#/" }, { texto: "Segunda instancia", href: "#/segunda" }, { texto: nombre }]} />
      <header class="tz-cabeza">
        <h1 class="titulo">{nombre}</h1>
        {resumen && (resumen.radicado || resumen.juzgado_a_quo) && (
          <div class="tz-meta">
            {resumen.radicado && <span>Radicado {resumen.radicado}</span>}
            {resumen.juzgado_a_quo && <span>{resumen.juzgado_a_quo}</span>}
          </div>
        )}
      </header>
      <Pasos caso={caso} actual="proceso" limite={limiteCaso(resumen, estado)} />

      {origen.fase === "cargando" && <Cargando texto="Consultando el estado del caso…" />}
      {origen.fase === "error" && (
        <Aviso
          tipo="error"
          titulo="No se pudo consultar el caso"
          acciones={<Boton onClick={reintentar}>Reintentar</Boton>}
        >
          {origen.mensaje}
        </Aviso>
      )}
      {origen.fase === "job" && (
        <Seguimiento
          key={`${origen.jobId}:${version}`}
          caso={caso}
          jobId={origen.jobId}
          alNuevoJob={nuevoJob}
          alReintentar={reintentar}
          alPerderse={perderse}
          alEstado={setEstado}
        />
      )}
      {origen.fase === "sin_job" && (
        <SinEjecucion caso={caso} estado={origen.estado} jobPerdido={origen.jobPerdido || perdidoVisto} alNuevoJob={nuevoJob} alReintentar={reintentar} />
      )}
    </div>
  );
}

interface PropsSin {
  caso: string;
  estado: EstadoCaso;
  jobPerdido: boolean;
  alNuevoJob: (jobId: string) => void;
  alReintentar: () => void;
}

function SinEjecucion({ caso, estado, jobPerdido, alNuevoJob, alReintentar }: PropsSin) {
  if (estado.estado === "esperando_decision" || estado.estado === "terminado") {
    return (
      <>
        <p class="sub tz-aviso">No hay una ejecución en curso.</p>
        <AccionFinal caso={caso} estado={estado.estado} reglas={estado.resumen?.reglas_sin_cumplir} />
      </>
    );
  }
  if (estado.estado === "error") {
    return (
      <BloqueError
        caso={caso}
        mensaje={estado.error ?? "El proceso quedó a medias."}
        accion={estado.resumen?.decision?.accion ?? null}
        perdida={jobPerdido}
        tope={Boolean(estado.tope_intentos)}
        correccion={estado.correccion_descartable}
        esfuerzo={estado.sugerencia_esfuerzo ?? null}
        proveedor={estado.proveedor_llm ?? null}
        alNuevoJob={alNuevoJob}
        alReintentar={alReintentar}
      />
    );
  }
  return (
    <Vacio
      titulo="Todavía no se ha iniciado la redacción"
      accion={
        <Boton variante="primario" href={`${baseCaso(caso)}/documentos`}>
          Ir a documentos
        </Boton>
      }
    >
      Revise los documentos del expediente y use «Iniciar redacción» para ver el proceso en vivo.
    </Vacio>
  );
}

export default function Proceso({ caso }: PropsVista) {
  if (!caso) return <Vacio titulo="Falta indicar el caso" />;
  return <VistaProceso caso={caso} />;
}
