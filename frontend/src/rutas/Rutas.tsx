import type { ComponentChildren } from "preact";
import { signal } from "@preact/signals";
import { useEffect, useRef } from "preact/hooks";
import { Aviso } from "../ui/Aviso";
import { Boton } from "../ui/Boton";
import { Cargando } from "../ui/Estados";
import { LimiteError } from "../ui/LimiteError";
import { cargadas, claveDe, fallida, precargar, ruta } from "./router";
import type { Ruta } from "./router";

export const mostrada = signal<Ruta | null>(null);

function PantallaCaida() {
  return (
    <Aviso
      tipo="error"
      titulo="Esta pantalla no se pudo mostrar"
      acciones={
        <>
          <Boton onClick={() => location.reload()}>Recargar</Boton>
          <Boton href="#/">Ir al inicio</Boton>
        </>
      }
    >
      Ocurrió un error al dibujarla; su trabajo en el servidor no se perdió. Recargue la página; si vuelve a pasar, avise a quien administra la herramienta.
    </Aviso>
  );
}

const conLimite = (ruta: Ruta, vista: ComponentChildren) => (
  <LimiteError key={claveDe(ruta)} alFallar={() => <PantallaCaida />}>
    {vista}
  </LimiteError>
);

export function Rutas() {
  const actual = ruta.value;
  const { vista } = actual;
  const Vista = cargadas.value[vista];
  const previa = useRef<Ruta | null>(null);
  const visible = Vista ? actual : null;

  useEffect(() => {
    void precargar(vista);
  }, [vista]);

  useEffect(() => {
    if (visible) mostrada.value = visible;
  }, [visible]);

  if (fallida.value === vista) {
    return (
      <p role="alert">
        No se pudo cargar la vista. <button onClick={() => location.reload()}>Recargar</button>
      </p>
    );
  }
  if (Vista) {
    previa.current = actual;
    return conLimite(actual, <Vista {...actual.params} />);
  }
  const anterior = previa.current;
  const VistaAnterior = anterior ? cargadas.value[anterior.vista] : undefined;
  if (anterior && VistaAnterior) return conLimite(anterior, <VistaAnterior {...anterior.params} />);
  return <Cargando />;
}
