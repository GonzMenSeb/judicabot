import { useEffect } from "preact/hooks";
import { comprobarSesion, sesionVencida } from "../api";
import { cargarEstadoServidor, mostrarToast } from "../estado";
import { Aviso } from "./Aviso";

/** Con la sesión vencida, entrar en otra pestaña basta: al volver aquí se comprueba sola y lo escrito no se pierde. */
export function AvisoSesion() {
  useEffect(() => {
    const volver = async () => {
      if (document.visibilityState !== "visible" || !sesionVencida.value) return;
      if ((await comprobarSesion()) !== "vigente") return;
      void cargarEstadoServidor(true);
      mostrarToast("Sesión restablecida. Repita la acción que no se completó.", { tipo: "ok" });
    };
    window.addEventListener("focus", volver);
    document.addEventListener("visibilitychange", volver);
    return () => {
      window.removeEventListener("focus", volver);
      document.removeEventListener("visibilitychange", volver);
    };
  }, []);

  return (
    <div class="aviso-sesion">
      <Aviso
        tipo="alerta"
        titulo="Su sesión venció"
        acciones={
          <a class="btn primario" href="/login" target="_blank" rel="noopener">
            Entrar de nuevo
          </a>
        }
      >
        Entre de nuevo en la pestaña que se abre y vuelva aquí: lo que escribió en esta pantalla se conserva. Después repita la acción que no se completó.
      </Aviso>
    </div>
  );
}
