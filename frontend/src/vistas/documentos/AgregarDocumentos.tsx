import { useMemo, useRef, useState } from "preact/hooks";
import type { JSX, RefObject } from "preact";
import { api } from "../../api";
import type { InsumosAgregados } from "../../api/contrato";
import { plural } from "../../estado";
import { Aviso, Boton, Dialogo } from "../../ui";
import { archivosElegidos, clasificarSeleccion, formatoTamano, MAX_ARCHIVOS, MAX_BYTES_NOMBRE, nombreDemasiadoLargo, resumirSeleccion, sinOcultos } from "../casos/carpeta";
import type { ArchivoSeleccionado, Clasificacion } from "../casos/carpeta";
import { consejoOmitidos, cuerpoInsumos, mensajeArchivoIlegible, mensajeError, primerArchivoIlegible, resumenOmitidos } from "../casos/subida";

/** Lo que impide agregar la selección, antes de subirla: el servidor lo rechazaría igual, pero tarde. */
function problemasDe(seleccion: ArchivoSeleccionado[], leidos: number, omitidos: string[], ignorados: string[]): string[] {
  const problemas: string[] = [];
  if (seleccion.length > MAX_ARCHIVOS) {
    problemas.push(`Eligió ${plural(seleccion.length, "archivo")} y se admiten hasta ${MAX_ARCHIVOS} por subida. Elija menos archivos o una carpeta más pequeña.`);
  }
  const larga = nombreDemasiadoLargo(seleccion.map((x) => x.ruta));
  if (larga) {
    problemas.push(
      `El nombre «${larga.length > 60 ? `${larga.slice(0, 60)}…` : larga}» es demasiado largo: un archivo o una carpeta admite hasta ${MAX_BYTES_NOMBRE} bytes (una letra con tilde ocupa 2). Renómbrelo y vuelva a elegirlo.`,
    );
  }
  if (leidos === 0) {
    problemas.push(
      omitidos.length === 0 && ignorados.length > 0
        ? `Lo que eligió solo trae carpetas de segunda instancia (${ignorados.map((c) => `«${c}»`).join(", ")}), que no se leen.`
        : `Lo que eligió no trae ningún documento que el sistema pueda leer. ${consejoOmitidos(omitidos)}`,
    );
  }
  return problemas;
}

export interface ControlAgregar {
  seleccion: ArchivoSeleccionado[];
  subiendo: boolean;
  error: string | null;
  resumen: ReturnType<typeof resumirSeleccion>;
  analisis: { clase: Clasificacion; problemas: string[] };
  archivosRef: RefObject<HTMLInputElement>;
  carpetaRef: RefObject<HTMLInputElement>;
  elegir: (ev: JSX.TargetedEvent<HTMLInputElement>) => void;
  cerrar: () => void;
  agregar: () => Promise<void>;
}

/**
 * Agregar archivos a un caso que aún no inició la redacción: elegirlos, confirmar (el diálogo dice qué se lee y qué no) y subirlos.
 * Los botones y el diálogo son componentes aparte para que el diálogo quede con los demás al final de la pantalla.
 */
export function useAgregarDocumentos(caso: string, alAgregar: (resultado: InsumosAgregados) => void): ControlAgregar {
  const [seleccion, setSeleccion] = useState<ArchivoSeleccionado[]>([]);
  const [subiendo, setSubiendo] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const archivosRef = useRef<HTMLInputElement>(null);
  const carpetaRef = useRef<HTMLInputElement>(null);

  const resumen = useMemo(() => resumirSeleccion(seleccion), [seleccion]);
  const analisis = useMemo(() => {
    const clase = clasificarSeleccion(seleccion.map((x) => x.ruta));
    return { clase, problemas: problemasDe(seleccion, clase.leidos.length, clase.omitidos, clase.ignorados) };
  }, [seleccion]);

  const elegir = (ev: JSX.TargetedEvent<HTMLInputElement>) => {
    const input = ev.currentTarget;
    const lista = sinOcultos(archivosElegidos(input.files));
    input.value = "";
    if (lista.length === 0) return;
    setError(null);
    setSeleccion(lista);
  };

  const cerrar = () => {
    if (subiendo) return;
    setSeleccion([]);
    setError(null);
  };

  const agregar = async () => {
    if (subiendo || analisis.problemas.length > 0) return;
    setSubiendo(true);
    setError(null);
    try {
      const ilegible = await primerArchivoIlegible(seleccion);
      if (ilegible !== null) {
        setSeleccion([]);
        setError(mensajeArchivoIlegible(ilegible));
        return;
      }
      const resultado = await api.post<InsumosAgregados>(`/api/casos/${encodeURIComponent(caso)}/insumos`, cuerpoInsumos(seleccion));
      setSeleccion([]);
      alAgregar(resultado);
    } catch (e) {
      setError(mensajeError(e, "No se pudieron agregar los documentos."));
    } finally {
      setSubiendo(false);
    }
  };

  return { seleccion, subiendo, error, resumen, analisis, archivosRef, carpetaRef, elegir, cerrar, agregar };
}

/** `ocupado`: hay algo en marcha en esta pantalla (guardar, iniciar, leer); mientras tanto no se agrega. */
export function BotonesAgregar({ control, ocupado }: { control: ControlAgregar; ocupado?: boolean }) {
  const { archivosRef, carpetaRef, elegir, error, seleccion } = control;
  return (
    <>
      <span class="docs-agregar-botones">
        <Boton onClick={() => archivosRef.current?.click()} disabled={ocupado}>
          Agregar documentos
        </Boton>
        <Boton
          variante="fantasma"
          disabled={ocupado}
          onClick={() => {
            if (carpetaRef.current) {
              carpetaRef.current.webkitdirectory = true;
              carpetaRef.current.click();
            }
          }}
        >
          Agregar una carpeta
        </Boton>
      </span>
      <input ref={archivosRef} type="file" multiple hidden tabIndex={-1} aria-hidden="true" onChange={elegir} />
      <input ref={carpetaRef} type="file" multiple hidden tabIndex={-1} aria-hidden="true" onChange={elegir} />
      {error && seleccion.length === 0 && (
        <Aviso tipo="error" class="docs-agregar-error">
          {error}
        </Aviso>
      )}
    </>
  );
}

export function DialogoAgregar({ control }: { control: ControlAgregar }) {
  const { seleccion, subiendo, error, resumen, analisis, cerrar, agregar } = control;
  return (
    <Dialogo
      abierto={seleccion.length > 0}
      titulo={`¿Agregar ${plural(resumen.total, "archivo")} a este caso?`}
      onCerrar={cerrar}
      acciones={
        <>
          <Boton data-enfoque disabled={subiendo} onClick={cerrar}>
            Cancelar
          </Boton>
          <Boton variante="primario" cargando={subiendo} disabled={analisis.problemas.length > 0} onClick={() => void agregar()}>
            {subiendo ? "Agregando…" : "Agregar al caso"}
          </Boton>
        </>
      }
    >
      <div class="docs-agregar-resumen">
        <strong>{resumen.raiz ?? "Archivos seleccionados"}</strong>
        <span>
          {plural(resumen.total, "archivo")} ({formatoTamano(resumen.bytes)}): se leerán {analisis.clase.leidos.length}.
        </span>
      </div>
      {analisis.problemas.map((problema) => (
        <Aviso key={problema} tipo="error">
          {problema}
        </Aviso>
      ))}
      {analisis.clase.omitidos.length > 0 && analisis.clase.leidos.length > 0 && (
        <Aviso tipo="alerta">
          Se guardarán, pero no se leerán, {plural(analisis.clase.omitidos.length, "archivo")} que el sistema no lee ({resumenOmitidos(analisis.clase.omitidos)}).{" "}
          {consejoOmitidos(analisis.clase.omitidos)}
        </Aviso>
      )}
      <p class="sub">
        Se guardan en el caso sin reemplazar ninguno de los que ya tiene; los que ya estén con el mismo contenido se omiten. Agregarlos no los lee ni consulta ningún
        modelo: el expediente se lee después, en un paso aparte que usted pide. No hay forma de quitar un archivo agregado, solo de cambiarle el rol.
      </p>
      {error && <Aviso tipo="error">{error}</Aviso>}
    </Dialogo>
  );
}
