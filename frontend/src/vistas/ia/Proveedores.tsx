import { useId, useRef, useState } from "preact/hooks";
import { api } from "../../api";
import type { AjusteGuardado, EstadoClave, GrupoProveedores, PreferenciasIa, ProveedorVista, ProveedoresEstado } from "../../api/contrato";
import { mostrarToast, nombreModelo } from "../../estado";
import { Aviso, Boton, Chip, cx, Dialogo } from "../../ui";
import { DialogoProveedor } from "./DialogoProveedor";
import type { GrupoDialogo } from "./DialogoProveedor";
import { leerErrorServidor } from "./formulario";

const CORTO: Record<string, string> = { anthropic: "Anthropic", gemini: "Gemini", jev: "Jev" };

const ESTADO_CORTO: Record<Exclude<EstadoClave, "lista">, string> = {
  sin_clave: "Sin clave: la administración todavía no la configuró.",
  invalida: "La clave que configuró la administración no es válida.",
  ilegible: "El archivo con la clave de la administración no se puede leer.",
  rechazada: "El proveedor rechazó la clave de la administración.",
};

const TITULO_AVISO: Record<Exclude<EstadoClave, "lista">, string> = {
  sin_clave: "Falta la clave de la administración",
  invalida: "La clave de la administración no es válida",
  ilegible: "No se puede leer la clave de la administración",
  rechazada: "El proveedor rechazó la clave de la administración",
};

const Candado = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <rect x="5" y="11" width="14" height="9" rx="2" />
    <path d="M8 11V8a4 4 0 0 1 8 0v3" />
  </svg>
);

const listo = (e: EstadoClave) => e === "lista";

function textoEstado(p: ProveedorVista): string {
  if (p.estado === "lista") {
    return p.origen === "administracion"
      ? "Lista. La configuró la administración; no se prueba con el proveedor hasta usarla."
      : "Lista. Vive en la memoria del servidor; no se prueba con el proveedor hasta usarla.";
  }
  return p.origen === "administracion" ? ESTADO_CORTO[p.estado] : (p.mensaje ?? "El proveedor rechazó esta clave.");
}

function detalleModelo(p: ProveedorVista, base: PreferenciasIa): string | null {
  if (p.modelo) return p.tipo === "jev" ? `Modelo fijado: ${p.modelo}` : `Modelo fijado: ${nombreModelo(p.modelo)}`;
  if (p.tipo === "jev") return null;
  return `Modelo: ${nombreModelo(p.tipo === "gemini" ? base.gemini.modelo : base.modelo)} (el de Preferencias)`;
}

interface PropsFila {
  p: ProveedorVista;
  grupo: "redaccion" | "jev";
  base: PreferenciasIa;
  ocupado: boolean;
  onElegir: (p: ProveedorVista) => void;
  onQuitar: (p: ProveedorVista) => void;
}

function FilaProveedor({ p, grupo, base, ocupado, onElegir, onQuitar }: PropsFila) {
  const id = useId();
  const modelo = detalleModelo(p, base);
  const clase = p.estado === "lista" ? "" : p.estado === "sin_clave" ? "pendiente" : "malo";
  return (
    <li class={cx("prov-op", p.activo && "sel")}>
      <label class="prov-eleccion">
        <input type="radio" name={`proveedor-${grupo}`} value={p.id} checked={p.activo} disabled={ocupado} aria-labelledby={`${id}-t`} aria-describedby={`${id}-e ${id}-f`} onChange={() => onElegir(p)} />
        <span class="prov-texto">
          <span class="prov-titulo">
            <b id={`${id}-t`}>{p.nombre}</b>
            <Chip tono={p.origen === "administracion" ? "info" : "neutro"}>{p.origen === "administracion" ? "Administración" : "Propio"}</Chip>
            {p.predeterminado && <Chip>Predeterminado</Chip>}
          </span>
          <span class={cx("prov-estado", clase)} id={`${id}-e`}>
            <span class="punto" aria-hidden="true" />
            <span>{textoEstado(p)}</span>
          </span>
          {modelo && <small>{modelo}</small>}
          {p.origen === "administracion" ? (
            <small class="prov-fijo" id={`${id}-f`}>
              <Candado />
              <span>La clave no se muestra y no se puede cambiar ni quitar desde la aplicación. La administra el administrador del sistema.</span>
            </small>
          ) : (
            <small id={`${id}-f`}>La clave ya no se puede ver: solo se puede quitar este proveedor.</small>
          )}
        </span>
      </label>
      {p.eliminable && (
        <div class="prov-acciones">
          <Boton onClick={() => onQuitar(p)} aria-label={`Quitar ${p.nombre}`} disabled={ocupado}>
            Quitar
          </Boton>
        </div>
      )}
    </li>
  );
}

interface PropsGrupo {
  grupo: "redaccion" | "jev";
  datos: GrupoProveedores;
  estado: ProveedoresEstado;
  base: PreferenciasIa;
  ocupado: boolean;
  error: string | null;
  onElegir: (p: ProveedorVista) => void;
  onQuitar: (p: ProveedorVista) => void;
  onAgregar: (g: GrupoDialogo) => void;
}

function Grupo({ grupo, datos, estado, base, ocupado, error, onElegir, onQuitar, onAgregar }: PropsGrupo) {
  const id = useId();
  const predeterminado = datos.proveedores.find((p) => p.id === datos.predeterminado);
  const propios = datos.proveedores.filter((p) => p.origen === "propio").length;
  return (
    <div class="prov-grupo">
      <h3 id={`${id}-t`}>{grupo === "jev" ? "Segunda opinión (Jev)" : "Redacción de borradores"}</h3>
      <p class="sub">
        {grupo === "jev"
          ? "Jev no redacta: contesta preguntas cerradas sobre los documentos. Se elige aparte de quien redacta."
          : "Quién redacta los borradores. Vale para todos los casos desde la siguiente redacción."}
      </p>
      <ul class="prov-lista" role="radiogroup" aria-labelledby={`${id}-t`}>
        {datos.proveedores.map((p) => (
          <FilaProveedor key={p.id} p={p} grupo={grupo} base={base} ocupado={ocupado} onElegir={onElegir} onQuitar={onQuitar} />
        ))}
      </ul>
      {error && (
        <Aviso class="prov-aviso" tipo="error">
          {error}
        </Aviso>
      )}
      {predeterminado && predeterminado.origen === "administracion" && predeterminado.estado !== "lista" && (
        <Aviso class="prov-aviso" tipo={predeterminado.estado === "sin_clave" ? "alerta" : "error"} titulo={TITULO_AVISO[predeterminado.estado]}>
          {predeterminado.mensaje} {grupo === "jev" ? "Mientras tanto no se consulta a Jev." : "Mientras tanto la redacción no funcionará con este proveedor."}
        </Aviso>
      )}
      <div class="prov-agregar">
        {!estado.propios_permitidos ? (
          <p class="prov-nota">La administración no permite agregar proveedores propios en este servidor. Se usa el de la administración.</p>
        ) : propios >= estado.max_propios ? (
          <p class="prov-nota">Ya hay {estado.max_propios} proveedores propios: quite uno para agregar otro.</p>
        ) : (
          <Boton data-agregar={grupo} onClick={() => onAgregar(grupo)}>
            {grupo === "jev" ? "Agregar mi clave de Jev" : "Agregar proveedor propio"}
          </Boton>
        )}
      </div>
    </div>
  );
}

export function AvisoDatos({ activo }: { activo: ProveedorVista }) {
  const nombre = CORTO[activo.tipo];
  const propio = activo.origen === "propio";
  return (
    <>
      <Aviso class="prov-aviso" tipo="info" titulo="El texto del expediente sale del despacho">
        Al redactar, el servidor envía a {nombre} el texto de los documentos del caso, con los datos personales que contengan,{" "}
        {propio ? (
          <>
            usando su propia clave («{activo.nombre}»): valen los términos de su cuenta, no los del despacho. Antes de usarlo con casos reales, confirme que excluyen el entrenamiento y la
            conservación de lo que se envía (art. 8.6 del Acuerdo PCSJA24-12243).
          </>
        ) : (
          <>
            usando la clave que configuró la administración. Antes de usarlo con casos reales, confirme que los términos de esa cuenta excluyen el entrenamiento y la conservación de lo que se
            envía (art. 8.6 del Acuerdo PCSJA24-12243).
          </>
        )}
      </Aviso>
      {activo.tipo === "gemini" && (
        <Aviso class="prov-aviso" tipo="alerta" titulo="Con una clave gratuita, Google puede usar lo que se envía">
          Si la clave es del nivel gratuito, Google puede usar el contenido que recibe y las respuestas para mejorar sus productos, y personas pueden revisarlo. Para casos reales use una clave de un
          proyecto de Google Cloud con la facturación activa: con ella Google no usa las instrucciones ni las respuestas para mejorar sus productos (
          <a href="https://aistudio.google.com/docs/terms" target="_blank" rel="noreferrer">
            Condiciones adicionales de la API de Gemini
          </a>
          ).
        </Aviso>
      )}
    </>
  );
}

function AjustesGuardados({ ajustes, onRestablecer, ocupado }: { ajustes: AjusteGuardado[]; onRestablecer: () => void; ocupado: boolean }) {
  return (
    <Aviso
      class="prov-aviso aviso-repetidos"
      tipo="alerta"
      titulo="Hay ajustes guardados que difieren de la administración"
      acciones={
        <Boton onClick={onRestablecer} disabled={ocupado}>
          Restablecer a la configuración de la administración
        </Boton>
      }
    >
      <ul class="docs-alertas">
        {ajustes.map((a) => (
          <li key={a.campo}>
            <b>{a.etiqueta}:</b> guardado «{a.guardado}»; la administración fija «{a.administracion}» ({a.variable}).{" "}
            <Chip tono={a.rige ? "alerta" : "neutro"}>{a.rige ? "Rige: usted lo fijó" : "No rige: se usa el de la administración"}</Chip>
          </li>
        ))}
      </ul>
      <p class="prov-nota-ajustes">
        Los que «no rigen» son de antes y la administración los reemplaza. Los que «rigen» los fijó usted a propósito. Al restablecer se borran los guardados y vuelve a regir lo que fija la
        administración.
      </p>
    </Aviso>
  );
}

export interface PropsProveedores {
  estado: ProveedoresEstado;
  base: PreferenciasIa;
  onCambio: (estado: ProveedoresEstado) => void;
  onRestablecer: () => Promise<void>;
}

export function Proveedores({ estado, base, onCambio, onRestablecer }: PropsProveedores) {
  const [ocupado, setOcupado] = useState(false);
  const [errores, setErrores] = useState<{ redaccion: string | null; jev: string | null }>({ redaccion: null, jev: null });
  const [agregando, setAgregando] = useState<GrupoDialogo | null>(null);
  const [quitando, setQuitando] = useState<ProveedorVista | null>(null);
  const idSeccion = useId();
  const raiz = useRef<HTMLElement>(null);

  const activo = estado.redaccion.proveedores.find((p) => p.id === estado.redaccion.activo) ?? estado.redaccion.proveedores[0];
  const grupoDe = (p: ProveedorVista) => (p.tipo === "jev" ? "jev" : "redaccion");
  const error = (grupo: "redaccion" | "jev", texto: string | null) => setErrores((e) => ({ ...e, [grupo]: texto }));

  const elegir = async (p: ProveedorVista) => {
    const grupo = grupoDe(p);
    setOcupado(true);
    error(grupo, null);
    try {
      const nuevo = await api.put<ProveedoresEstado>(`/api/ia/proveedores/${encodeURIComponent(p.id)}/activo`);
      onCambio(nuevo);
      mostrarToast(grupo === "jev" ? `Jev se consultará con «${p.nombre}».` : `Ahora redacta con «${p.nombre}».`, { tipo: "ok" });
    } catch (err) {
      error(grupo, leerErrorServidor(err, "No se pudo cambiar el proveedor.").generales.join(" "));
    } finally {
      setOcupado(false);
    }
  };

  const quitar = async () => {
    const p = quitando;
    if (!p) return;
    const grupo = grupoDe(p);
    const lista = grupo === "jev" ? estado.jev : estado.redaccion;
    const defecto = lista.proveedores.find((x) => x.id === lista.predeterminado);
    setOcupado(true);
    try {
      const nuevo = await api.delete<ProveedoresEstado>(`/api/ia/proveedores/${encodeURIComponent(p.id)}`);
      setQuitando(null);
      onCambio(nuevo);
      mostrarToast(`Se quitó «${p.nombre}».${p.activo && defecto ? ` Ahora se usa «${defecto.nombre}», el de la administración.` : ""}`, { tipo: "ok" });
      setTimeout(() => raiz.current?.querySelector<HTMLElement>(grupo === "jev" ? '[data-agregar="jev"]' : '[data-agregar="redaccion"]')?.focus(), 0);
    } catch (err) {
      setQuitando(null);
      error(grupo, leerErrorServidor(err, "No se pudo quitar el proveedor.").generales.join(" "));
    } finally {
      setOcupado(false);
    }
  };

  const agregado = (nuevo: ProveedoresEstado, nombre: string) => {
    const grupo = agregando;
    setAgregando(null);
    onCambio(nuevo);
    mostrarToast(`Se agregó «${nombre}» y ahora está en uso. La clave quedó solo en la memoria del servidor.`, { tipo: "ok" });
    const lista = grupo === "jev" ? nuevo.jev : nuevo.redaccion;
    setTimeout(() => raiz.current?.querySelector<HTMLElement>(`input[type=radio][value="${lista.activo}"]`)?.focus(), 0);
  };

  const sinPropios = estado.redaccion.proveedores.every((p) => p.origen === "administracion");
  const defecto = estado.redaccion.proveedores.find((p) => p.id === estado.redaccion.predeterminado);
  const listaParaTrabajar = defecto !== undefined && listo(defecto.estado) && sinPropios && estado.jev.proveedores.every((p) => p.origen === "administracion");
  const agrupar = (grupo: "redaccion" | "jev") => (
    <Grupo
      grupo={grupo}
      datos={grupo === "jev" ? estado.jev : estado.redaccion}
      estado={estado}
      base={base}
      ocupado={ocupado}
      error={errores[grupo]}
      onElegir={(p) => void elegir(p)}
      onQuitar={setQuitando}
      onAgregar={setAgregando}
    />
  );

  return (
    <section class="ia-sec" aria-labelledby={`${idSeccion}-t`} ref={raiz}>
      <h2 id={`${idSeccion}-t`}>Mis proveedores</h2>
      <p class="sub">
        {listaParaTrabajar
          ? "Ya puede trabajar: la administración dejó un proveedor listo. Agregue uno propio solo si prefiere usar su cuenta."
          : "El proveedor de la administración siempre está en la lista y no se puede quitar. Puede agregar los suyos y elegir cuál se usa."}
      </p>
      {agrupar("redaccion")}
      {activo && <AvisoDatos activo={activo} />}
      {agrupar("jev")}
      {estado.ajustes_guardados.length > 0 && <AjustesGuardados ajustes={estado.ajustes_guardados} ocupado={ocupado} onRestablecer={() => void onRestablecer()} />}
      <Aviso class="prov-aviso prov-memoria" tipo="info" titulo="Lo que agregue aquí se pierde al reiniciar el servidor">
        Sus proveedores propios viven solo en la memoria del servidor: no se guardan en disco ni se vuelven a mostrar. Si el servidor se reinicia, tendrá que volver a escribirlos. El de la
        administración siempre está disponible.
      </Aviso>
      <DialogoProveedor grupo={agregando} modelos={base.modelos} modelosGemini={base.modelos_gemini} onCerrar={() => setAgregando(null)} onAgregado={agregado} />
      <Dialogo
        abierto={quitando !== null}
        titulo={quitando ? `¿Quitar «${quitando.nombre}»?` : "Quitar proveedor"}
        onCerrar={() => setQuitando(null)}
        acciones={
          <>
            <Boton onClick={() => setQuitando(null)}>Cancelar</Boton>
            <Boton variante="peligro" onClick={() => void quitar()} cargando={ocupado}>
              Quitar proveedor
            </Boton>
          </>
        }
      >
        {quitando && (
          <>
            <p>La clave se olvida en el servidor y no se puede recuperar desde aquí: para volver a usarla tendría que escribirla otra vez.</p>
            {quitando.activo && <p>Es el que está en uso: pasará a usarse el proveedor de la administración.</p>}
          </>
        )}
      </Dialogo>
    </section>
  );
}
