import type { ComponentChildren } from "preact";
import { useId, useRef } from "preact/hooks";
import { sesionVencida } from "../api/sesion";
import { AvisoSesion } from "./AvisoSesion";
import { cx } from "./clases";
import { modalActivo, useCierreEnFondo, useModal } from "./modal";

export { CLASE_FONDO_BLOQUEADO } from "./modal";

export interface PropsDialogo {
  abierto: boolean;
  titulo: string;
  onCerrar: () => void;
  acciones?: ComponentChildren;
  class?: string;
  children?: ComponentChildren;
}

export function Dialogo({ abierto, titulo, onCerrar, acciones, class: clase, children }: PropsDialogo) {
  const ref = useRef<HTMLDialogElement>(null);
  const idTitulo = useId();
  useModal(ref, abierto, onCerrar);
  const fondo = useCierreEnFondo(onCerrar);

  return (
    <dialog
      ref={ref}
      class={cx("dialogo", clase)}
      aria-labelledby={idTitulo}
      tabIndex={-1}
      {...fondo}
    >
      {abierto && (
        <div class="dialogo-cuerpo">
          <h2 id={idTitulo}>{titulo}</h2>
          {sesionVencida.value && modalActivo.value === ref.current && <AvisoSesion />}
          {children}
          {acciones && <div class="acciones">{acciones}</div>}
        </div>
      )}
    </dialog>
  );
}
