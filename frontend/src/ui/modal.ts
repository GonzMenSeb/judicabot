import { signal } from "@preact/signals";
import type { RefObject } from "preact";
import { useEffect, useRef } from "preact/hooks";

const FOCALIZABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export const CLASE_FONDO_BLOQUEADO = "dialogo-abierto";
const CLASE_CON_BARRA = "con-barra";

let abiertos = 0;
const pila: HTMLDialogElement[] = [];
export const modalActivo = signal<HTMLDialogElement | null>(null);

export function bloquearFondo(): () => void {
  const raiz = document.documentElement;
  if (abiertos === 0) raiz.classList.toggle(CLASE_CON_BARRA, window.innerWidth > raiz.clientWidth);
  abiertos += 1;
  raiz.classList.add(CLASE_FONDO_BLOQUEADO);
  return () => {
    abiertos = Math.max(0, abiertos - 1);
    if (abiertos === 0) raiz.classList.remove(CLASE_FONDO_BLOQUEADO, CLASE_CON_BARRA);
  };
}

function focalizables(raiz: HTMLElement): HTMLElement[] {
  return Array.from(raiz.querySelectorAll<HTMLElement>(FOCALIZABLE)).filter((e) => !e.closest("[hidden]") && e.closest("dialog") === raiz);
}

export function useModal(ref: RefObject<HTMLDialogElement>, abierto: boolean, onCerrar: () => void, retorno?: string): void {
  const cerrar = useRef(onCerrar);
  cerrar.current = onCerrar;
  const destino = useRef(retorno);
  destino.current = retorno;

  useEffect(() => {
    const dialogo = ref.current;
    if (!dialogo || !abierto) return;
    const previo = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null;
    if (typeof dialogo.showModal === "function") {
      if (!dialogo.open) dialogo.showModal();
    } else {
      dialogo.setAttribute("open", "");
    }
    const soltarFondo = bloquearFondo();
    pila.push(dialogo);
    modalActivo.value = dialogo;
    const inicial = dialogo.querySelector<HTMLElement>("[autofocus], [data-enfoque]") ?? focalizables(dialogo)[0];
    (inicial ?? dialogo).focus();

    const alTeclear = (e: KeyboardEvent) => {
      if (e.target instanceof Element && e.target.closest("dialog") !== dialogo) return;
      if (e.key === "Escape") {
        e.preventDefault();
        cerrar.current();
        return;
      }
      if (e.key !== "Tab") return;
      const lista = focalizables(dialogo);
      const primero = lista[0];
      const ultimo = lista[lista.length - 1];
      if (!primero || !ultimo) {
        e.preventDefault();
        dialogo.focus();
        return;
      }
      const activo = document.activeElement;
      if (e.shiftKey && (activo === primero || activo === dialogo)) {
        e.preventDefault();
        ultimo.focus();
      } else if (!e.shiftKey && activo === ultimo) {
        e.preventDefault();
        primero.focus();
      }
    };
    const alCancelar = (e: Event) => {
      e.preventDefault();
      cerrar.current();
    };
    dialogo.addEventListener("keydown", alTeclear);
    dialogo.addEventListener("cancel", alCancelar);
    return () => {
      dialogo.removeEventListener("keydown", alTeclear);
      dialogo.removeEventListener("cancel", alCancelar);
      if (typeof dialogo.close === "function") {
        if (dialogo.open) dialogo.close();
      } else {
        dialogo.removeAttribute("open");
      }
      soltarFondo();
      pila.splice(pila.indexOf(dialogo), 1);
      modalActivo.value = pila.at(-1) ?? null;
      const elegido = destino.current ? document.querySelector<HTMLElement>(destino.current) : null;
      const foco = elegido ?? previo;
      if (foco?.isConnected) foco.focus();
    };
  }, [abierto]);
}

interface GestoFondo {
  desdeFondo: boolean;
  soltadoDentro: boolean;
}

/** Cierra solo con un clic completo sobre el fondo del `<dialog>`: pulsar y soltar sobre él. Un arrastre que empezó o terminó en el contenido no cierra. */
export function useCierreEnFondo(onCerrar: () => void) {
  const gesto = useRef<GestoFondo>({ desdeFondo: false, soltadoDentro: false });
  return {
    onMouseDown: (e: MouseEvent) => {
      gesto.current = { desdeFondo: e.target === e.currentTarget, soltadoDentro: false };
    },
    onMouseUp: (e: MouseEvent) => {
      if (e.target !== e.currentTarget) gesto.current.soltadoDentro = true;
    },
    onClick: (e: MouseEvent) => {
      const { desdeFondo, soltadoDentro } = gesto.current;
      gesto.current = { desdeFondo: false, soltadoDentro: false };
      if (desdeFondo && !soltadoDentro && e.target === e.currentTarget) onCerrar();
    },
  };
}
