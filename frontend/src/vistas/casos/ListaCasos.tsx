import type { ComponentChildren } from "preact";
import { Fragment } from "preact";
import { useEffect, useId, useMemo, useRef, useState } from "preact/hooks";
import { api, ErrorApi, esCasoNoEncontrado } from "../../api";
import type { CasoEliminado, CasoRestaurado, CasoResumen } from "../../api/contrato";
import { mostrarToast, plural, pluralizar, versionCasos } from "../../estado";
import { consulta, reemplazarConsulta, ruta } from "../../rutas";
import { Aviso, Boton, cx, Dialogo, Vacio } from "../../ui";
import { estadoDe, generales, infoProceso, PROCESOS, procesoDe, propiasVisibles, type TipoProceso } from "./facetas";
import { hrefCaso } from "./agrupar";
import { Ficha, FichaCompacta } from "./Ficha";
import {
  activos,
  AGRUPACIONES,
  agruparPor,
  contar,
  conteoPestanas,
  datosFila,
  deserializar,
  deshacer,
  elegirEstado,
  elegirProceso,
  fechasDescartadas,
  inicial,
  limpiar,
  ORDENES,
  ordenarPor,
  pasa,
  predicados,
  procesoActivo,
  quitarFiltro,
  serializar,
  sugerencia,
  terminadosOcultos,
  type Agrupacion,
  type Filtros,
  type Orden,
} from "./filtros";
import { IconoLupa, IconoProceso } from "./iconos";
import { mensajeError } from "./subida";
import { Tablero } from "./Tablero";
import "./lista.css";

export interface PropsListaCasos {
  casos: readonly CasoResumen[];
  /** Página de un proceso: lo fija, agrupa por estado y se titula «Casos». Sin él es «Mi trabajo» de Inicio. */
  proceso?: TipoProceso;
  /** Ocupa el lugar de la lista mientras carga o si falló. */
  aviso?: ComponentChildren;
  /** Se muestra si no hay ningún caso. */
  vacio?: ComponentChildren;
  /** El padre quita el caso de su lista. Sin él las filas no ofrecen eliminar. Para recargar, el padre sigue `versionCasos`. */
  alEliminado?: (id: string) => void;
  /** La última recarga falló: lo que se ve es de la carga anterior. */
  desactualizada?: boolean;
  /** Pide la lista de nuevo (el botón del aviso de `desactualizada`). */
  alActualizar?: () => void;
}

const PAGINA = 10;

const textoOcultos = (n: number) => (n === 1 ? "1 caso terminado coincide y está oculto." : `${n} casos terminados coinciden y están ocultos.`);
const CLAVE_DENSIDAD = "judicabot:densidad";
const MS_DESHACER = 10_000;

function leerCompacta(): boolean {
  try {
    return localStorage.getItem(CLAVE_DENSIDAD) === "compacta";
  } catch {
    return false;
  }
}

function guardarCompacta(compacta: boolean): void {
  try {
    localStorage.setItem(CLAVE_DENSIDAD, compacta ? "compacta" : "fichas");
  } catch {
    return;
  }
}

/** El aviso puede seguir abierto en otra vista: recarga la que se vea, no la que eliminó. */
async function restaurar(caso: CasoResumen, entrada: string, titulo: string): Promise<void> {
  try {
    await api.post<CasoRestaurado>(`/api/papelera/${encodeURIComponent(entrada)}/restaurar`);
  } catch (e) {
    mostrarToast(`No se pudo restaurar el caso. ${mensajeError(e, "Intente de nuevo.")}`, { tipo: "error" });
    return;
  }
  versionCasos.value += 1;
  // Toasts dejó el foco en el contenido al quitar el aviso: vuelve al encabezado si la lista sigue ahí.
  const foco = document.activeElement;
  if (!foco || foco === document.body || foco.id === "contenido") document.getElementById(titulo)?.focus();
  mostrarToast(`Se restauró «${caso.nombre}».`);
}

function AvisoActualizacion({ alActualizar }: { alActualizar?: () => void }) {
  return (
    <Aviso
      tipo="alerta"
      class="aviso-desactualizada"
      titulo="No se pudo actualizar la lista"
      acciones={alActualizar && <Boton onClick={alActualizar}>Actualizar</Boton>}
    >
      Se muestran los casos de la última carga correcta: los estados y los plazos pueden haber cambiado.
    </Aviso>
  );
}

export function ListaCasos({ casos, proceso, aviso, vacio, alEliminado, desactualizada, alActualizar }: PropsListaCasos) {
  const id = useId();
  const [pendiente, setPendiente] = useState<CasoResumen | null>(null);
  const [eliminando, setEliminando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cuerpo = useRef<HTMLDivElement>(null);
  /** «Eliminar caso» se activó con el teclado: el foco pasa a «Deshacer» (el aviso se cierra a los 10 s y está al final de la página). */
  const conTeclado = useRef(false);
  /** El botón que abrió el diálogo ya no existe (o la recarga tras un 409 lo quitará): el foco pasa al encabezado de la lista. */
  const enfocarTitulo = useRef(false);
  const sinLista = Boolean(aviso) || casos.length === 0;
  const eraSinLista = useRef(sinLista);
  if (eraSinLista.current !== sinLista) {
    // Con la lista vacía (o cargando) el encabezado es otro elemento que con casos: si lo tiene el foco, pasa al nuevo y no cae en <body>.
    if (document.activeElement === document.getElementById(id)) enfocarTitulo.current = true;
    eraSinLista.current = sinLista;
  }

  useEffect(() => {
    if (!enfocarTitulo.current) return;
    enfocarTitulo.current = false;
    document.getElementById(id)?.focus();
  });

  // En Inicio la lista desaparece con el último caso: el foco va al contenido, una vez cerrado el diálogo.
  useEffect(
    () => () => {
      if (enfocarTitulo.current) setTimeout(() => document.getElementById("contenido")?.focus());
    },
    [],
  );

  useEffect(() => {
    const dialogo = cuerpo.current?.closest("dialog");
    if (error && dialogo && !dialogo.contains(document.activeElement)) dialogo.querySelector<HTMLElement>(".btn.peligro")?.focus();
  }, [error]);

  const cerrar = () => {
    setPendiente(null);
    setEliminando(false);
    setError(null);
  };
  const quitar = (caso: CasoResumen, enfocarAviso = false) => {
    enfocarTitulo.current = !enfocarAviso;
    alEliminado?.(caso.id);
  };

  const eliminar = async () => {
    const caso = pendiente;
    if (!caso || eliminando) return;
    const teclado = conTeclado.current;
    conTeclado.current = false;
    setEliminando(true);
    setError(null);
    try {
      const { papelera } = await api.delete<CasoEliminado>(`/api/casos/${encodeURIComponent(caso.id)}`);
      cerrar();
      quitar(caso, teclado);
      mostrarToast(`Se eliminó «${caso.nombre}».`, {
        ms: MS_DESHACER,
        enfocar: teclado,
        accion: { texto: "Deshacer", alHacer: () => void restaurar(caso, papelera, id) },
      });
    } catch (e) {
      if (esCasoNoEncontrado(e)) {
        cerrar();
        quitar(caso);
        mostrarToast("El caso ya no existía.");
      } else if (e instanceof ErrorApi && e.estado === 409) {
        cerrar();
        enfocarTitulo.current = true;
        mostrarToast(mensajeError(e, "El caso está ocupado."), { tipo: "alerta" });
        versionCasos.value += 1;
      } else {
        setEliminando(false);
        setError(mensajeError(e, "Intente de nuevo."));
      }
    }
  };

  return (
    <section class="trabajo" aria-labelledby={id}>
      {sinLista ? (
        <>
          <div class="cabeza-trabajo">
            <h2 id={id} tabIndex={-1}>
              {proceso ? "Casos" : "Mi trabajo"}
            </h2>
          </div>
          {desactualizada && <AvisoActualizacion alActualizar={alActualizar} />}
          {aviso ?? vacio}
        </>
      ) : (
        <Lista casos={casos} proceso={proceso} id={id} alEliminar={alEliminado && setPendiente} desactualizada={desactualizada} alActualizar={alActualizar} />
      )}
      <Dialogo
        abierto={pendiente !== null}
        titulo="¿Eliminar este caso?"
        onCerrar={() => {
          if (!eliminando) cerrar();
        }}
        acciones={
          <>
            <Boton data-enfoque disabled={eliminando} onClick={cerrar}>
              Cancelar
            </Boton>
            <Boton
              variante="peligro"
              cargando={eliminando}
              onKeyDown={(e) => {
                conTeclado.current = e.key === "Enter" || e.key === " ";
              }}
              onClick={() => void eliminar()}
            >
              {eliminando ? "Eliminando…" : "Eliminar caso"}
            </Boton>
          </>
        }
      >
        {pendiente && (
          <div ref={cuerpo}>
            <div class="caso-eliminar">
              <strong>{pendiente.nombre}</strong>
              {pendiente.radicado && <span>Radicado {pendiente.radicado}</span>}
            </div>
            <p class="explica-eliminar">Se quitará de la lista con sus documentos, el borrador y el fallo. Podrá deshacerlo justo después.</p>
            {error && (
              <div class="error-eliminar" role="alert">
                <strong>No se pudo eliminar el caso</strong>
                {error}
              </div>
            )}
          </div>
        )}
      </Dialogo>
    </section>
  );
}

interface PropsLista {
  casos: readonly CasoResumen[];
  proceso?: TipoProceso;
  id: string;
  alEliminar?: (caso: CasoResumen) => void;
  desactualizada?: boolean;
  alActualizar?: () => void;
}

function Lista({ casos, proceso, id, alEliminar, desactualizada, alActualizar }: PropsLista) {
  const defaults = useMemo(() => inicial(proceso), [proceso]);
  const leer = (q: string) => deserializar(q, { defaults, casos });
  const [filtros, setFiltros] = useState(() => leer(consulta.peek()));
  /** Fechas de la URL que no se pudieron aplicar (año fuera de 2000–2100…): se avisan y la URL se corrige a lo aplicado. */
  const [descartadas, setDescartadas] = useState(() => fechasDescartadas(consulta.peek()));
  const [guardado, setGuardado] = useState<Filtros | null>(null);
  /** Casos que se ven de más en cada grupo («Mostrar más»); sin agrupar, el grupo «todos». */
  const [ampliados, setAmpliados] = useState<Readonly<Record<string, number>>>({});
  const [compacta, setCompacta] = useState(leerCompacta);
  const escrita = useRef(consulta.peek());
  const vista = useRef(ruta.peek().vista);
  const cuenta = useRef<HTMLParagraphElement>(null);
  const buscar = useRef<HTMLInputElement>(null);
  const enfocar = useRef(false);
  /** Enlace del primer caso que trajo «Mostrar más», para no perder el foco al desmontarse el botón. */
  const primeroNuevo = useRef<string | null>(null);

  // Atrás/Adelante u otro cambio de la consulta que no escribió esta lista.
  const externa = consulta.value;
  useEffect(() => {
    if (externa === escrita.current || ruta.peek().vista !== vista.current) return;
    escrita.current = externa;
    const leidos = leer(externa);
    const fuera = fechasDescartadas(externa);
    setFiltros(leidos);
    setDescartadas(fuera);
    setGuardado(null);
    setAmpliados({});
    if (fuera.length) {
      escrita.current = serializar(leidos, defaults);
      reemplazarConsulta(escrita.current);
    }
  }, [externa]);

  useEffect(() => {
    if (!descartadas.length || ruta.peek().vista !== vista.current) return;
    escrita.current = serializar(filtros, defaults);
    reemplazarConsulta(escrita.current);
  }, []);

  useEffect(() => {
    if (!enfocar.current) return;
    enfocar.current = false;
    (cuenta.current?.querySelector("button") ?? buscar.current)?.focus();
  });

  useEffect(() => {
    const href = primeroNuevo.current;
    if (!href) return;
    primeroNuevo.current = null;
    const enlaces = cuenta.current?.closest(".trabajo")?.querySelectorAll<HTMLAnchorElement>("a[href]") ?? [];
    [...enlaces].find((a) => a.getAttribute("href") === href)?.focus();
  });

  const escribir = (f: Filtros) => {
    setFiltros(f);
    escrita.current = serializar(f, defaults);
    // Mientras carga la página siguiente esta lista sigue montada: no escribir en la URL ajena.
    if (ruta.peek().vista === vista.current) reemplazarConsulta(escrita.current);
  };
  const cambiar = (f: Filtros) => {
    if (f.fecha !== filtros.fecha || f.desde !== filtros.desde || f.hasta !== filtros.hasta) setDescartadas([]);
    escribir(f);
    setGuardado(null);
    setAmpliados({});
  };
  const cambiarYEnfocar = (f: Filtros, nuevoGuardado: Filtros | null = null) => {
    cambiar(f);
    setGuardado(nuevoGuardado);
    enfocar.current = true;
  };
  const verCompacta = (si: boolean) => {
    setCompacta(si);
    guardarCompacta(si);
  };

  const hoy = new Date();
  const proc = procesoActivo(filtros, casos);
  const alcance = useMemo(() => (filtros.proceso === "todos" ? casos : casos.filter((c) => procesoDe(c) === filtros.proceso)), [casos, filtros.proceso]);
  const facetas = useMemo(() => generales(proc, alcance), [proc, alcance]);
  const propias = useMemo(() => propiasVisibles(proc, alcance), [proc, alcance]);
  const todas = [...facetas, ...propias];
  const preds = predicados(filtros, hoy);
  const visibles = casos.filter((c) => pasa(c, preds));
  const aplicados = activos(filtros, defaults, todas, hoy);
  const ordenados = ordenarPor(visibles, filtros.orden);
  const grupos = agruparPor(ordenados, filtros.agrupar, (grupo) => PAGINA + (ampliados[grupo] ?? 0));
  const agrupado = filtros.agrupar !== "ninguno";
  const nivel = agrupado ? 4 : 3;
  const ocultos = aplicados.length > 0 ? terminadosOcultos(casos, preds, filtros, defaults) : 0;
  const verOcultos = () => cambiarYEnfocar(elegirEstado(filtros, "terminado"));

  let sinResultados: ComponentChildren = null;
  if (alcance.length === 0) {
    // Pestaña de un proceso que aún no tiene casos: no hay filtro que quitar.
    const info = infoProceso(filtros.proceso);
    sinResultados = (
      <Vacio class="sin-resultados" titulo={`Todavía no hay casos de ${info.corto}.`}>
        {info.proximamente && "Este proceso llegará próximamente."}
      </Vacio>
    );
  } else if (visibles.length === 0) {
    const terminados = aplicados.length === 0 ? contar(casos, preds, "estado", (c) => estadoDe(c) === "terminado") : 0;
    const sug = terminados ? null : sugerencia(casos, filtros, defaults, todas, hoy);
    const soloBusqueda = aplicados.length === 1 && aplicados[0]!.clave === "q";
    sinResultados = terminados ? (
      <Vacio
        titulo="No hay casos abiertos"
        accion={
          <Boton variante="primario" onClick={() => cambiarYEnfocar(elegirEstado(filtros, "terminado"))}>
            Ver los terminados ({terminados})
          </Boton>
        }
      />
    ) : (
      <Vacio
        class="sin-resultados"
        titulo={
          ocultos
            ? "Ningún caso abierto coincide con estos filtros."
            : soloBusqueda
              ? `Ningún caso coincide con «${filtros.q.trim()}».`
              : "Ningún caso coincide con estos filtros."
        }
        accion={
          <>
            {ocultos > 0 && (
              <Boton variante="primario" onClick={verOcultos}>
                Ver los terminados ({ocultos})
              </Boton>
            )}
            {sug && (
              <Boton variante={ocultos ? "secundario" : "primario"} onClick={() => cambiarYEnfocar(quitarFiltro(filtros, sug.clave, defaults))}>
                Quitar {sug.texto} · {plural(sug.n, "caso")}
              </Boton>
            )}
          </>
        }
      >
        {ocultos > 0 && textoOcultos(ocultos)}
      </Vacio>
    );
  }

  // En Inicio siempre: también los procesos sin casos, para que se vean y se puedan elegir.
  const pestanas = !proceso && conteoPestanas(casos, preds);

  return (
    <>
      <div class="cabeza-trabajo">
        <h2 id={id} tabIndex={-1}>
          {proceso ? "Casos" : "Mi trabajo"}
        </h2>
        <label class="buscar">
          <IconoLupa />
          <input
            ref={buscar}
            type="search"
            autocomplete="off"
            placeholder="Radicado, partes o juzgado"
            aria-label="Buscar casos"
            value={filtros.q}
            onInput={(e) => cambiar({ ...filtros, q: e.currentTarget.value })}
          />
        </label>
      </div>
      {desactualizada && <AvisoActualizacion alActualizar={alActualizar} />}
      {pestanas && (
        <div class="pestanas" role="group" aria-label="Proceso">
          {PROCESOS.map((p) => (
            <button
              key={p.id}
              type="button"
              class="pestana"
              aria-pressed={filtros.proceso === p.id}
              onClick={() => cambiar(elegirProceso(filtros, p.id, casos))}
            >
              {p.id !== "todos" && <IconoProceso tipo={p.id} />}
              {p.corto}
              <span class="conteo">{pestanas[p.id]}</span>
            </button>
          ))}
        </div>
      )}
      <Tablero
        casos={casos}
        filtros={filtros}
        defaults={defaults}
        preds={preds}
        generales={facetas}
        propias={propias}
        proceso={proc}
        hoy={hoy}
        visibles={visibles.length}
        estadoCambiado={aplicados.some((a) => a.clave === "estado")}
        cambiar={cambiar}
      />
      {descartadas.length > 0 && (
        <Aviso
          tipo="alerta"
          class="aviso-fechas"
          titulo="No se aplicó una fecha de «Trabajado»"
          acciones={
            <button type="button" class="enlace" onClick={() => setDescartadas([])}>
              Cerrar
            </button>
          }
        >
          {descartadas.map((d) => (
            <p key={d.lado}>
              {d.motivo} El enlace traía «{d.valor.slice(0, 24)}».
            </p>
          ))}
        </Aviso>
      )}
      <div class="resultados">
        <p class="lista-cuenta" ref={cuenta}>
          <span role="status">
            <b>{visibles.length}</b> {aplicados.length ? `de ${plural(alcance.length, "caso")}` : pluralizar(visibles.length, "caso abierto", "casos abiertos")}
          </span>
          {ocultos > 0 && visibles.length > 0 && (
            <span class="ocultos">
              {textoOcultos(ocultos)}
              <button type="button" class="enlace" onClick={verOcultos}>
                Ver los terminados
              </button>
            </span>
          )}
          {aplicados.length > 0 && (
            <button
              type="button"
              class="enlace"
              onClick={() => {
                const r = limpiar(filtros, defaults);
                cambiarYEnfocar(r.filtros, r.deshacer);
              }}
            >
              Limpiar filtros
            </button>
          )}
          {guardado && aplicados.length === 0 && (
            <>
              Filtros limpiados.
              <button type="button" class="enlace" onClick={() => cambiarYEnfocar(deshacer(filtros, guardado))}>
                Deshacer
              </button>
            </>
          )}
        </p>
        <div class="lista-orden">
          <label>
            Ordenar
            <select value={filtros.orden} onChange={(e) => escribir({ ...filtros, orden: e.currentTarget.value as Orden })}>
              {ORDENES.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.etiqueta}
                </option>
              ))}
            </select>
          </label>
          <label>
            Agrupar
            <select value={filtros.agrupar} onChange={(e) => escribir({ ...filtros, agrupar: e.currentTarget.value as Agrupacion })}>
              {AGRUPACIONES.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.etiqueta}
                </option>
              ))}
            </select>
          </label>
          <div class="densidad" role="group" aria-label="Densidad de la lista">
            <button type="button" aria-pressed={!compacta} aria-label="Fichas" title="Fichas" onClick={() => verCompacta(false)}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true">
                <rect x="3" y="4" width="18" height="7" rx="2" />
                <rect x="3" y="13" width="18" height="7" rx="2" />
              </svg>
            </button>
            <button type="button" aria-pressed={compacta} aria-label="Compacta" title="Compacta" onClick={() => verCompacta(true)}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
                <path d="M4 6h16M4 10h16M4 14h16M4 18h16" />
              </svg>
            </button>
          </div>
        </div>
      </div>
      {sinResultados}
      {grupos.map((g) => {
        const faltan = g.total - g.casos.length;
        const fichas = (
          <div class={cx("fichas", compacta && "compacta")}>
            {g.casos.map((caso) => {
              const Fila = compacta ? FichaCompacta : Ficha;
              return (
                <Fila key={caso.id} caso={caso} nivel={nivel} mostrarProceso={!proc} datos={proc ? datosFila(caso, filtros) : undefined} alEliminar={alEliminar} />
              );
            })}
          </div>
        );
        const mas = faltan > 0 && g.siguiente && (
          <div class="mas">
            <Boton
              aria-label={agrupado ? `Mostrar ${Math.min(PAGINA, faltan)} más de ${g.titulo}` : undefined}
              onClick={() => {
                primeroNuevo.current = hrefCaso(g.siguiente!);
                setAmpliados({ ...ampliados, [g.id]: (ampliados[g.id] ?? 0) + PAGINA });
              }}
            >
              Mostrar {Math.min(PAGINA, faltan)} más
            </Boton>
          </div>
        );
        return agrupado ? (
          <section key={g.id} class="grupo" aria-labelledby={`${id}-${g.id}`}>
            <h3 id={`${id}-${g.id}`}>
              {g.titulo} <span>{g.total}</span>
            </h3>
            {fichas}
            {mas}
          </section>
        ) : (
          <Fragment key={g.id}>
            {fichas}
            {mas}
          </Fragment>
        );
      })}
    </>
  );
}
