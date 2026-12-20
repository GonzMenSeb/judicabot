import type { CasoResumen } from "../../api/contrato";
import { enumerar, fechaRelativa, plural } from "../../estado";
import { hoyColombiaLocal } from "../../estado/fechas";
import { rotularRepetidos } from "../../estado/repetidos";
import { Boton, Chip, cx } from "../../ui";
import { accionDe, descripcionAvance, hrefCaso, partesDe, tonoDe, tramosDe, varianteDe } from "./agrupar";
import { estadoDe, infoEstado, infoProceso, procesoDe, textoPlazo, tituloPlazo, tonoPlazo, type DatoFila } from "./facetas";
import { IconoPapelera, IconoProceso } from "./iconos";
import "./ficha.css";

export interface PropsFicha {
  caso: CasoResumen;
  nivel?: 3 | 4;
  /** Línea superior con el proceso del caso (Inicio con varios procesos a la vista). */
  mostrarProceso?: boolean;
  /** Datos propios del proceso; `eco` los resalta porque explican por qué el caso pasa los filtros. */
  datos?: readonly Dato[];
  /** Sin él la fila no ofrece eliminar. */
  alEliminar?: (caso: CasoResumen) => void;
}

const fechaLarga = new Intl.DateTimeFormat("es-CO", { dateStyle: "long", timeStyle: "short" });

function Cuando({ iso, clase }: { iso: string; clase?: string }) {
  const fecha = new Date(iso);
  const titulo = Number.isNaN(fecha.getTime()) ? undefined : `Última actividad: ${fechaLarga.format(fecha)}`;
  return (
    <small class={clase} title={titulo}>
      {fechaRelativa(iso)}
    </small>
  );
}

const Alertas = ({ n }: { n: number }) =>
  n > 0 ? (
    <Chip tono="alerta" title="Alertas detectadas al leer el expediente">
      {plural(n, "alerta")}
    </Chip>
  ) : null;

/** Aviso de que el expediente se subió más de una vez: el título dice con qué caso comparte radicado. */
const Repetido = ({ caso }: { caso: CasoResumen }) => {
  const otros = caso.mismo_radicado ?? [];
  if (otros.length === 0) return null;
  const rotulos = rotularRepetidos(caso, otros);
  return (
    <Chip tono="alerta" title={`Mismo radicado que ${enumerar(rotulos.otros)}${rotulos.propio ? `. Este caso: ${rotulos.propio}` : ""}`}>
      Repetido
    </Chip>
  );
};

/** El chip del término para fallar, en el tono de su baldosa (tonoPlazo); el título dice desde cuándo corre y la regla. */
function Plazo({ caso }: { caso: CasoResumen }) {
  const texto = textoPlazo(caso, hoyColombiaLocal());
  return texto ? (
    <Chip tono={tonoPlazo(caso)} title={tituloPlazo(caso)}>
      {texto}
    </Chip>
  ) : null;
}

type Dato = DatoFila & { eco?: boolean };

/** Los datos propios como chips; los que reflejan un filtro elegido van resaltados (.dato.eco). */
const Datos = ({ datos }: { datos: readonly Dato[] }) => (
  <>
    {datos.map((d) => (
      <Chip key={d.texto} tono={d.eco ? "neutro" : d.tono} title={d.texto} class={cx("dato", d.eco && "eco")}>
        {d.texto}
      </Chip>
    ))}
  </>
);

function Accion({ caso, clase }: { caso: CasoResumen; clase?: string }) {
  const accion = accionDe(caso.estado);
  return (
    <Boton href={hrefCaso(caso)} variante={varianteDe(caso.estado)} class={clase} aria-label={`${accion}: ${caso.nombre}`}>
      {accion}
    </Boton>
  );
}

/** La papelera de la fila; con un job en curso deja un hueco del mismo tamaño para que las acciones sigan alineadas. */
function Eliminar({ caso, alEliminar, tam }: { caso: CasoResumen; alEliminar?: (caso: CasoResumen) => void; tam: number }) {
  if (!alEliminar) return null;
  if (caso.job_activo) return <span class="hueco" aria-hidden="true" />;
  return (
    <Boton variante="fantasma" class="borrar" aria-label={`Eliminar: ${caso.nombre}`} title="Eliminar caso" onClick={() => alEliminar(caso)}>
      <IconoPapelera tam={tam} />
    </Boton>
  );
}

export function Ficha({ caso, nivel = 4, mostrarProceso, datos, alEliminar }: PropsFicha) {
  const Titulo = `h${nivel}` as const;
  const partes = partesDe(caso);
  const proceso = procesoDe(caso);
  return (
    <article class={cx("ficha", tonoDe(caso.estado))}>
      <div class="datos">
        {mostrarProceso && (
          <p class="ceja">
            <IconoProceso tipo={proceso} />
            {infoProceso(proceso).corto}
          </p>
        )}
        <Titulo>{caso.nombre}</Titulo>
        <div class="meta">
          {caso.radicado && (
            <span class="radicado" title={caso.radicado_1a && caso.radicado_1a !== caso.radicado ? `Radicado de 1ª instancia: ${caso.radicado_1a}` : undefined}>
              Radicado {caso.radicado}
            </span>
          )}
          {caso.juzgado_a_quo && <span title={caso.juzgado_a_quo}>{caso.juzgado_a_quo}</span>}
        </div>
        {partes && (
          <p class="partes" title={partes}>
            {partes}
          </p>
        )}
        {datos && datos.length > 0 && (
          <div class="extras">
            <Datos datos={datos} />
          </div>
        )}
      </div>
      <div class="avance">
        <div class="seg4" role="img" aria-label={descripcionAvance(caso.etapa)}>
          {tramosDe(caso.etapa).map((tramo, i) => (
            <i key={i} class={tramo || undefined} />
          ))}
        </div>
        <div class="siguiente">
          <small>{caso.siguiente_paso}</small>
          <Plazo caso={caso} />
          <Repetido caso={caso} />
          <Alertas n={caso.n_alertas} />
        </div>
      </div>
      <div class="accion">
        <div class="accion-fila">
          <Accion caso={caso} />
          <Eliminar caso={caso} alEliminar={alEliminar} tam={18} />
        </div>
        <Cuando iso={caso.actualizado} />
      </div>
    </article>
  );
}

/**
 * La misma ficha en una línea, para la vista Compacta. El enlace conserva el nombre accesible de la ficha. De los
 * datos propios solo muestra el primero de los resaltados, para que la fila siga siendo una línea.
 */
export function FichaCompacta({ caso, nivel = 4, mostrarProceso, datos = [], alEliminar }: PropsFicha) {
  const Titulo = `h${nivel}` as const;
  const estado = estadoDe(caso);
  const sub = [mostrarProceso && infoProceso(procesoDe(caso)).corto, caso.radicado && `Radicado ${caso.radicado}`, caso.juzgado_a_quo]
    .filter(Boolean)
    .join(" · ");
  return (
    <article class={cx("fila-c", tonoDe(caso.estado), `e-${estado}`)}>
      <span class="punto-estado" title={infoEstado(estado).etiqueta} aria-hidden="true" />
      <div class="c-nombre">
        <Titulo title={caso.nombre}>{caso.nombre}</Titulo>
        {sub && <small title={sub}>{sub}</small>}
      </div>
      <p class="c-sig">{caso.siguiente_paso}</p>
      <div class="c-marcas">
        <Plazo caso={caso} />
        <Datos datos={datos.filter((d) => d.eco).slice(0, 1)} />
        <Repetido caso={caso} />
        <Alertas n={caso.n_alertas} />
      </div>
      <Cuando iso={caso.actualizado} clase="c-cuando" />
      <div class="fin">
        <Accion caso={caso} clase="chico" />
        <Eliminar caso={caso} alEliminar={alEliminar} tam={17} />
      </div>
    </article>
  );
}
