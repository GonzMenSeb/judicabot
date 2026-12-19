import { effect } from "@preact/signals";
import { useEffect, useRef } from "preact/hooks";
import { cerrarToast, pausarToast, reanudarToast, toasts, type Toast } from "../estado/toasts";
import { cx } from "./clases";
import { modalActivo } from "./modal";

export function Toasts() {
  return (
    <div class="toasts" role="status" aria-live="polite">
      {toasts.value.map((t) => (
        <ItemToast key={t.id} toast={t} />
      ))}
    </div>
  );
}

/** Con acción no se cierra por tiempo mientras el foco o el puntero están dentro (WCAG 2.2.1); al salir vuelve a contar. */
function ItemToast({ toast: t }: { toast: Toast }) {
  const dentro = useRef({ foco: false, puntero: false });
  const aviso = useRef<HTMLDivElement>(null);
  const accionRef = useRef<HTMLButtonElement>(null);
  // Con un diálogo modal abierto el resto del documento es inerte y el foco no entra: espera a que se cierre.
  useEffect(() => {
    if (!t.enfocar) return;
    let hecho = false;
    return effect(() => {
      if (hecho || modalActivo.value !== null) return;
      hecho = true;
      accionRef.current?.focus({ preventScroll: true });
    });
  }, []);
  /** Un aviso con el foco dentro se va y el foco pasa al contenido, no a <body>. */
  const quitar = () => {
    if (aviso.current?.contains(document.activeElement)) document.getElementById("contenido")?.focus({ preventScroll: true });
    cerrarToast(t.id);
  };
  const marcar = (motivo: "foco" | "puntero", si: boolean) => {
    if (!t.accion) return;
    const antes = dentro.current.foco || dentro.current.puntero;
    dentro.current[motivo] = si;
    const ahora = dentro.current.foco || dentro.current.puntero;
    if (ahora && !antes) pausarToast(t.id);
    else if (!ahora && antes) reanudarToast(t.id);
  };
  const accion = t.accion;
  return (
    <div
      ref={aviso}
      class={cx("toast", t.tipo !== "info" && t.tipo)}
      onKeyDown={(e) => {
        if (e.key === "Escape") quitar();
      }}
      onPointerEnter={() => marcar("puntero", true)}
      onPointerLeave={() => marcar("puntero", false)}
      onFocusIn={() => marcar("foco", true)}
      onFocusOut={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) marcar("foco", false);
      }}
    >
      <span>{t.texto}</span>
      {accion && (
        <button
          ref={accionRef}
          type="button"
          class="accion"
          onClick={(e) => {
            // El botón se va con el aviso: el foco pasa al contenido en vez de caer en <body>.
            if (document.activeElement === e.currentTarget) document.getElementById("contenido")?.focus({ preventScroll: true });
            cerrarToast(t.id);
            accion.alHacer();
          }}
        >
          {accion.texto}
        </button>
      )}
      <button type="button" aria-label="Cerrar aviso" onClick={quitar}>
        ×
      </button>
    </div>
  );
}
