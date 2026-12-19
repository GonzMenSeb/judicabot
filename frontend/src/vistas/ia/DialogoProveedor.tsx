import { useId, useState } from "preact/hooks";
import { api } from "../../api";
import type { ProveedorNuevo, ProveedoresEstado, Proveedor, TipoProveedor } from "../../api/contrato";
import { DATOS_PROVEEDOR } from "../../estado";
import { Aviso, Boton, Dialogo } from "../../ui";
import { leerErrorServidor } from "./formulario";
import { opcionesModelo } from "./modelos";
import { Tarjetas } from "./Tarjetas";

export type GrupoDialogo = "redaccion" | "jev";

export interface PropsDialogoProveedor {
  grupo: GrupoDialogo | null;
  modelos: readonly string[];
  modelosGemini: readonly string[];
  onCerrar: () => void;
  onAgregado: (estado: ProveedoresEstado, nombre: string) => void;
}

const DATOS: Record<TipoProveedor, { etiqueta: string; marcador: string; vacio: string }> = {
  anthropic: { etiqueta: "Clave de la API de Anthropic", marcador: "sk-ant-…", vacio: "Escriba la clave de la API de Anthropic." },
  gemini: { etiqueta: "Clave de la API de Gemini", marcador: "AIza…", vacio: "Escriba la clave de la API de Gemini." },
  jev: { etiqueta: "Clave de Jev", marcador: "", vacio: "Escriba la clave de Jev." },
};

export function DialogoProveedor({ grupo, modelos, modelosGemini, onCerrar, onAgregado }: PropsDialogoProveedor) {
  return (
    <Dialogo abierto={grupo !== null} titulo={grupo === "jev" ? "Agregar mi clave de Jev" : "Agregar un proveedor propio"} onCerrar={onCerrar}>
      {grupo && <FormularioProveedor grupo={grupo} modelos={modelos} modelosGemini={modelosGemini} onCerrar={onCerrar} onAgregado={onAgregado} />}
    </Dialogo>
  );
}

function FormularioProveedor({ grupo, modelos, modelosGemini, onCerrar, onAgregado }: Omit<PropsDialogoProveedor, "grupo"> & { grupo: GrupoDialogo }) {
  const [redaccion, setRedaccion] = useState<Proveedor>("anthropic");
  const [nombre, setNombre] = useState("");
  const [clave, setClave] = useState("");
  const [modelo, setModelo] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [guardando, setGuardando] = useState(false);
  const idNombre = useId();
  const idClave = useId();
  const idModelo = useId();
  const tipo: TipoProveedor = grupo === "jev" ? "jev" : redaccion;
  const datos = DATOS[tipo];
  const catalogo = redaccion === "gemini" ? modelosGemini : modelos;

  const guardar = async (e?: Event) => {
    e?.preventDefault();
    const valor = clave.trim();
    if (!valor) {
      setError(datos.vacio);
      return;
    }
    setGuardando(true);
    setError(null);
    const cuerpo: ProveedorNuevo = { tipo, clave: valor, ...(nombre.trim() ? { nombre: nombre.trim() } : {}), ...(modelo.trim() ? { modelo: modelo.trim() } : {}) };
    try {
      const estado = await api.post<ProveedoresEstado>("/api/ia/proveedores", cuerpo);
      setClave("");
      const lista = grupo === "jev" ? estado.jev : estado.redaccion;
      onAgregado(estado, lista.proveedores.find((p) => p.id === lista.activo)?.nombre ?? nombre.trim());
    } catch (err) {
      setError(leerErrorServidor(err, "No se pudo guardar el proveedor.").generales.join(" "));
      setGuardando(false);
    }
  };

  return (
    <form class="ia-form-clave prov-campos" onSubmit={(e) => void guardar(e)} autocomplete="off" noValidate>
      <p class="sub">
        Se guarda solo en la memoria del servidor: no queda en disco, no se vuelve a mostrar y se pierde si el servidor se reinicia. El proveedor de la administración sigue disponible.
      </p>
      {grupo === "redaccion" && (
        <Tarjetas
          nombre="proveedor-nuevo"
          legenda="Proveedor"
          class="ia-tarjetas-dos prov-tipo"
          opciones={(["anthropic", "gemini"] as const).map((valor) => ({ valor, titulo: DATOS_PROVEEDOR[valor].nombre, detalle: valor === "gemini" ? "Modelos Gemini" : "Modelos Claude" }))}
          valor={redaccion}
          onCambio={(v) => {
            setRedaccion(v as Proveedor);
            setModelo("");
            setError(null);
          }}
        />
      )}
      {tipo === "gemini" && (
        <Aviso tipo="alerta" titulo="Con una clave gratuita, Google puede usar lo que se envía">
          Para casos reales use una clave de un proyecto de Google Cloud con la facturación activa.
        </Aviso>
      )}
      <div class="campo">
        <label for={idNombre}>Nombre (opcional)</label>
        <input id={idNombre} type="text" autocomplete="off" maxLength={40} value={nombre} placeholder={grupo === "jev" ? "Mi clave de Jev" : `${DATOS_PROVEEDOR[redaccion].corto} (propio)`} onInput={(e) => setNombre(e.currentTarget.value)} />
        <small>Así aparecerá en la lista.</small>
      </div>
      <div class="campo">
        <label for={idClave}>{datos.etiqueta}</label>
        <input
          id={idClave}
          type="password"
          data-enfoque
          autocomplete="off"
          autocapitalize="off"
          spellcheck={false}
          placeholder={datos.marcador}
          value={clave}
          aria-invalid={error ? "true" : undefined}
          onInput={(e) => {
            setClave(e.currentTarget.value);
            setError(null);
          }}
        />
      </div>
      <div class="campo">
        <label for={idModelo}>Modelo (opcional)</label>
        {grupo === "jev" ? (
          <>
            <input id={idModelo} type="text" autocomplete="off" value={modelo} placeholder="jev-latest" onInput={(e) => setModelo(e.currentTarget.value)} />
            <small>Si lo deja vacío se usa el modelo que fije el servidor.</small>
          </>
        ) : (
          <>
            <select id={idModelo} value={modelo} onChange={(e) => setModelo(e.currentTarget.value)}>
              <option value="">El de Preferencias (recomendado)</option>
              {opcionesModelo(catalogo).map((o) => (
                <option key={o.valor} value={o.valor}>
                  {o.titulo}
                </option>
              ))}
            </select>
            <small>Si elige uno, este proveedor siempre lo usa mientras esté en uso.</small>
          </>
        )}
      </div>
      {error && <Aviso tipo="error">{error}</Aviso>}
      <div class="acciones">
        <Boton onClick={onCerrar}>Cancelar</Boton>
        <Boton variante="primario" type="submit" cargando={guardando}>
          Guardar y usar
        </Boton>
      </div>
    </form>
  );
}
