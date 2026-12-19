import type { ComponentChildren } from "preact";
import { Boton } from "./Boton";
import { Dialogo } from "./Dialogo";

export interface PropsDialogoSalida {
  abierto: boolean;
  onQuedarse: () => void;
  onSalir: () => void;
  children?: ComponentChildren;
}

/** La confirmación de una guardia de salida (`useGuardiaSalida`): `children` dice qué se pierde. */
export function DialogoSalida({ abierto, onQuedarse, onSalir, children }: PropsDialogoSalida) {
  return (
    <Dialogo
      abierto={abierto}
      titulo="Hay cambios sin guardar"
      onCerrar={onQuedarse}
      acciones={
        <>
          <Boton data-enfoque onClick={onQuedarse}>
            Seguir editando
          </Boton>
          <Boton variante="peligro" onClick={onSalir}>
            Salir sin guardar
          </Boton>
        </>
      }
    >
      {children}
    </Dialogo>
  );
}
