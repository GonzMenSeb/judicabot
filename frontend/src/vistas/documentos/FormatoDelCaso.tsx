import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { api, cancelable, ErrorApi } from "../../api";
import type { Despacho, FormatoAplicado, FormatoRespuesta } from "../../api/contrato";
import { mostrarToast } from "../../estado";
import { configuracion } from "../../rutas";
import { Aviso, Boton } from "../../ui";

interface FormatoCaso {
  despacho: Despacho;
  plantilla_gen: "A" | "B";
}

interface Comparacion {
  caso: FormatoCaso;
  vigente: FormatoAplicado;
  /** El archivo del formato guardado no se pudo leer: lo «vigente» es lo de fábrica, no lo que se guardó. */
  aviso?: string | null;
}

export interface PropsFormatoDelCaso {
  caso: string;
  editable: boolean;
  sinIniciar?: boolean;
  enCurso?: boolean;
  onAplicado: () => void;
}

const iguales = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

export function difiere({ caso, vigente }: Comparacion): boolean {
  if (caso.plantilla_gen !== vigente.plantilla_gen) return true;
  return (Object.keys(vigente.valores) as (keyof Despacho)[]).some((clave) => !iguales(caso.despacho[clave], vigente.valores[clave]));
}

export function FormatoDelCaso({ caso, editable, sinIniciar, enCurso, onAplicado }: PropsFormatoDelCaso) {
  const [datos, setDatos] = useState<Comparacion | null>(null);
  const [aplicando, setAplicando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const panelAbierto = configuracion.value !== null;
  const base = `/api/casos/${encodeURIComponent(caso)}`;
  const nuevaSenal = useRef(cancelable()).current;

  const leer = useCallback(async () => {
    const signal = nuevaSenal();
    try {
      const [config, vigente] = await Promise.all([api.get<FormatoCaso>(`${base}/config`, { signal }), api.get<FormatoRespuesta>("/api/formato", { signal })]);
      if (!signal.aborted) setDatos({ caso: config, vigente: { valores: vigente.valores, plantilla_gen: vigente.plantilla_gen }, aviso: vigente.aviso });
    } catch {
      if (!signal.aborted) setDatos(null);
    }
  }, [base, nuevaSenal]);

  useEffect(() => {
    if (!panelAbierto) void leer();
    return () => { nuevaSenal(); };
  }, [leer, nuevaSenal, panelAbierto]);

  if (!datos?.caso.despacho || !datos.vigente.valores) return null;

  const aplicar = async () => {
    setAplicando(true);
    setError(null);
    try {
      await api.post<FormatoAplicado>(`${base}/formato`);
      mostrarToast(sinIniciar ? "Formato actual aplicado a este caso. Se usará al procesar los documentos." : "Formato actual aplicado a este caso. Los documentos previos se rehicieron con él.", { tipo: "ok" });
      onAplicado();
    } catch (e) {
      setError(e instanceof ErrorApi ? e.message : "No se pudo aplicar el formato. Intente de nuevo.");
      if (e instanceof ErrorApi && e.estado === 409) onAplicado();
    } finally {
      await leer();
      setAplicando(false);
    }
  };

  const distinto = difiere(datos);
  const { despacho, plantilla_gen } = datos.caso;
  return (
    <section class="docs-bloque" aria-labelledby="docs-formato-t">
      <h2 id="docs-formato-t">Formato de los documentos</h2>
      <p class="sub">
        Este caso usa: {despacho.juez || "sin juez"} · {despacho.ciudad || "sin ciudad"} · Generación {plantilla_gen}.
      </p>
      {error && <Aviso tipo="error">{error}</Aviso>}
      {datos.aviso ? (
        <Aviso tipo="alerta" titulo="El formato guardado en Configuración no se pudo leer">
          {datos.aviso}
        </Aviso>
      ) : (
        <>
          {!distinto && !error && <p class="docs-ayuda">Coincide con el formato de Configuración.</p>}
          {(distinto || error) && editable && (
            <Aviso
              tipo="alerta"
              titulo={distinto ? "El formato de Configuración es distinto del de este caso." : undefined}
              acciones={
                <Boton onClick={() => void aplicar()} cargando={aplicando}>
                  Usar el formato actual
                </Boton>
              }
            >
              Si quiere generar los documentos con el formato de Configuración, use el botón antes de iniciar la redacción.
            </Aviso>
          )}
          {distinto && !editable && (
            <Aviso tipo="info">
              El formato de Configuración es distinto del de este caso. {enCurso ? "Espere a que termine la ejecución para ver si aún se puede aplicar." : "El caso conserva su formato. Para usar el nuevo, cree otro caso."}
            </Aviso>
          )}
        </>
      )}
    </section>
  );
}
