import { useState } from "preact/hooks";
import { api, ErrorApi } from "../../api";
import type { Proveedor, ProveedoresEstado } from "../../api/contrato";
import { cargarEstadoServidor, DATOS_PROVEEDOR, estadoServidor } from "../../estado";
import { Aviso, Boton, Dialogo } from "../../ui";

export interface PropsDialogoClave {
  abierto: boolean;
  proveedor: Proveedor;
  onCerrar: () => void;
  onGuardada: () => void;
}

export function DialogoClave({ abierto, proveedor, onCerrar, onGuardada }: PropsDialogoClave) {
  const [clave, setClave] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [guardando, setGuardando] = useState(false);
  const { corto } = DATOS_PROVEEDOR[proveedor];
  const servidor = estadoServidor.value;
  const problema = servidor && servidor.proveedor === proveedor && servidor.clave_origen === "administracion" ? servidor.clave_mensaje : null;
  const permitido = servidor?.propios_permitidos !== false;

  const guardar = async (e?: Event) => {
    e?.preventDefault();
    const valor = clave.trim();
    if (!valor) {
      setError(`Escriba la clave de la API de ${corto}.`);
      return;
    }
    setGuardando(true);
    setError(null);
    try {
      await api.post<ProveedoresEstado>("/api/ia/proveedores", { tipo: proveedor, clave: valor });
      await cargarEstadoServidor(true);
      setClave("");
      onGuardada();
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo guardar la clave.");
    } finally {
      setGuardando(false);
    }
  };

  return (
    <Dialogo
      abierto={abierto}
      titulo="No hay una clave lista para redactar"
      onCerrar={onCerrar}
      acciones={
        permitido ? (
          <>
            <Boton onClick={onCerrar}>Cancelar</Boton>
            <Boton variante="primario" onClick={() => void guardar()} cargando={guardando}>
              Guardar y continuar
            </Boton>
          </>
        ) : (
          <Boton variante="primario" onClick={onCerrar}>
            Entendido
          </Boton>
        )
      }
    >
      <form id="docs-form-clave" class="docs-form-clave" onSubmit={(e) => void guardar(e)} autocomplete="off">
        {problema ? <p>{problema}</p> : <p class="sub">Para redactar, el modelo necesita la clave de la API de {corto}.</p>}
        {permitido ? (
          <>
            <p class="sub">
              {problema ? "Mientras tanto puede agregar su propio proveedor y usarlo desde ya. " : ""}Se guarda solo en la memoria del servidor mientras esté encendido: no queda en disco ni se vuelve a mostrar.
            </p>
            <div class="campo">
              <label for="docs-clave">Clave de la API</label>
              <input id="docs-clave" type="password" data-enfoque autocomplete="off" spellcheck={false} value={clave} onInput={(e) => setClave(e.currentTarget.value)} />
            </div>
          </>
        ) : (
          <p class="sub">Este servidor no permite proveedores propios: hace falta que la administración corrija la clave.</p>
        )}
        {error && <Aviso tipo="error">{error}</Aviso>}
      </form>
    </Dialogo>
  );
}
