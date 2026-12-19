import { useMemo } from "preact/hooks";
import { plural } from "../../estado";
import { construirArbol, contarArchivos, esCarpetaPrimera } from "./carpeta";
import type { NodoCarpeta } from "./carpeta";
import { IconoArchivo, IconoCarpeta } from "./iconos";

const MAX_LISTADOS = 3;

function Archivos({ nombres }: { nombres: string[] }) {
  if (nombres.length === 0) return null;
  if (nombres.length <= MAX_LISTADOS) {
    return (
      <>
        {nombres.map((nombre) => (
          <li key={nombre}>
            <span class="n archivos">
              <IconoArchivo nombre={nombre} /> {nombre}
            </span>
          </li>
        ))}
      </>
    );
  }
  const primero = nombres[0] ?? "";
  const ultimo = nombres[nombres.length - 1] ?? "";
  return (
    <li>
      <span class="n archivos">
        <IconoArchivo nombre={primero} /> {primero} … {ultimo}
        <small>{plural(nombres.length, "archivo")}</small>
      </span>
    </li>
  );
}

interface PropsCarpeta {
  nodo: NodoCarpeta;
  nombre: string;
  /** Ruta de la carpeta dentro de lo que se guardará (sin la carpeta raíz común); "" para la raíz. */
  rel: string;
  ignoradas: ReadonlySet<string>;
}

function Carpeta({ nodo, nombre, rel, ignoradas }: PropsCarpeta) {
  const ignorada = rel !== "" && ignoradas.has(rel);
  const objetivo = !ignorada && esCarpetaPrimera(nodo.nombre);
  const clase = ignorada ? "ignorada" : objetivo ? "objetivo" : undefined;
  return (
    <li class={clase}>
      <span class="n">
        <IconoCarpeta color={objetivo ? "#1e5a6e" : ignorada ? "#a9b6bd" : undefined} /> {nombre}
        {objetivo && <span class="etq">esta</span>}
      </span>
      {ignorada && <small>no se lee · {plural(contarArchivos(nodo), "archivo")}</small>}
      {!ignorada && (nodo.carpetas.length > 0 || nodo.archivos.length > 0) && (
        <ul>
          {nodo.carpetas.map((hija) => (
            <Carpeta key={hija.ruta} nodo={hija} nombre={hija.nombre} rel={rel ? `${rel}/${hija.nombre}` : hija.nombre} ignoradas={ignoradas} />
          ))}
          <Archivos nombres={nodo.archivos} />
        </ul>
      )}
    </li>
  );
}

/** `ignoradas`: las carpetas que el servidor salta (`Clasificacion.ignorados`), con su ruta sin la raíz común. */
export function Arbol({ rutas, ignoradas }: { rutas: string[]; ignoradas: readonly string[] }) {
  const raiz = useMemo(() => construirArbol(rutas), [rutas]);
  const conjunto = useMemo(() => new Set(ignoradas), [ignoradas]);
  return (
    <ul class="arbol" aria-label="Contenido de la carpeta">
      <Carpeta nodo={raiz} nombre={raiz.nombre || "Archivos seleccionados"} rel="" ignoradas={conjunto} />
    </ul>
  );
}

export function ArbolEjemplo() {
  return (
    <ul class="arbol" aria-hidden="true">
      <li>
        <span class="n">
          <IconoCarpeta /> Tutela 2026-00412
        </span>
        <ul>
          <li class="objetivo">
            <span class="n">
              <IconoCarpeta color="#1e5a6e" /> 01PrimeraInstancia <span class="etq">esta</span>
            </span>
            <ul>
              <li>
                <span class="n">
                  <IconoCarpeta /> C01Principal
                </span>
                <ul>
                  <li>
                    <span class="n archivos">
                      <IconoArchivo nombre="001.pdf" /> 001.pdf … 009.pdf
                    </span>
                  </li>
                </ul>
              </li>
            </ul>
          </li>
          <li class="ignorada">
            <span class="n">
              <IconoCarpeta color="#a9b6bd" /> 02SegundaInstancia
            </span>
            <small>no se lee</small>
          </li>
        </ul>
      </li>
    </ul>
  );
}
