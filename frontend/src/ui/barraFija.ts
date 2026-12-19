import { useLayoutEffect } from "preact/hooks";
import type { RefObject } from "preact";

/** Alto de la barra fija inferior que hay montada más un respiro; `estilos/ui.css` lo usa como `scroll-padding-bottom` de la página. */
export const VARIABLE_BARRA_FIJA = "--barra-fija-reserva";
const RESPIRO_PX = 16;

/**
 * Una barra con `position: fixed; bottom: 0` tapa lo que queda detrás de ella, y el navegador solo desplaza la página para
 * mostrar un elemento con foco si está fuera de la ventana. Mientras la barra esté montada, publica su alto para que el
 * foco con Tab siempre quede por encima. Se mide en cada render (un aviso la agranda) y al cambiar el tamaño de la ventana.
 */
export function useBarraFija(barra: RefObject<HTMLElement>): void {
  useLayoutEffect(() => {
    const raiz = document.documentElement;
    const medir = () => {
      const alto = barra.current?.offsetHeight ?? 0;
      if (alto > 0) raiz.style.setProperty(VARIABLE_BARRA_FIJA, `${alto + RESPIRO_PX}px`);
      else raiz.style.removeProperty(VARIABLE_BARRA_FIJA);
    };
    medir();
    window.addEventListener("resize", medir);
    return () => {
      window.removeEventListener("resize", medir);
      raiz.style.removeProperty(VARIABLE_BARRA_FIJA);
    };
  });
}
