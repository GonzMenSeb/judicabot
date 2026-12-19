import { useLayoutEffect, useRef, useState } from "preact/hooks";
import { navegarDirecto, protegerSalida, saliendoDelPanel, separar } from "../../rutas";

export interface GuardiaSalida {
  destino: string | null;
  salir: () => void;
  quedarse: () => void;
  /** Ejecuta una navegación propia (la que sigue a terminar lo que protegía la guardia) sin que la guardia la detenga. */
  sinGuardia: (navegar: () => void) => void;
}

interface EventoNavegar extends Event {
  destination: { url: string; sameDocument: boolean };
  navigationType: string;
}

const mismaPagina = (hash: string) => separar(hash)[0] === separar(location.hash)[0];
const esPrimario = (e: MouseEvent) => e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;

export function useGuardiaSalida(sucio: boolean): GuardiaSalida {
  const [destino, setDestino] = useState<string | null>(null);
  const libre = useRef(false);

  useLayoutEffect(() => {
    if (!sucio) return;

    const alDescargar = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    const alHacerClic = (e: MouseEvent) => {
      if (e.defaultPrevented || !esPrimario(e) || !(e.target instanceof Element)) return;
      const enlace = e.target.closest("a[href]");
      const href = enlace?.getAttribute("href");
      if (!href?.startsWith("#/") || mismaPagina(href) || enlace?.getAttribute("target") === "_blank") return;
      e.preventDefault();
      setDestino(href);
    };
    const alNavegar = (e: Event) => {
      const { destination, navigationType } = e as EventoNavegar;
      if (libre.current || saliendoDelPanel() || !e.cancelable || !destination.sameDocument || navigationType === "replace") return;
      const hash = new URL(destination.url).hash;
      if (mismaPagina(hash)) return;
      e.preventDefault();
      setDestino(hash);
    };
    const navegacion = (window as unknown as { navigation?: EventTarget }).navigation;

    addEventListener("beforeunload", alDescargar);
    document.addEventListener("click", alHacerClic, true);
    navegacion?.addEventListener("navigate", alNavegar);
    const soltarGuardia = protegerSalida((hash) => {
      if (libre.current || mismaPagina(hash)) return false;
      setDestino(hash);
      return true;
    });
    return () => {
      removeEventListener("beforeunload", alDescargar);
      document.removeEventListener("click", alHacerClic, true);
      navegacion?.removeEventListener("navigate", alNavegar);
      soltarGuardia();
    };
  }, [sucio]);

  const sinGuardia = (navegar: () => void) => {
    libre.current = true;
    try {
      navegar();
    } finally {
      libre.current = false;
    }
  };

  return {
    destino,
    quedarse: () => setDestino(null),
    salir: () => {
      if (destino === null) return;
      const adonde = destino;
      setDestino(null);
      sinGuardia(() => navegarDirecto(adonde));
    },
    sinGuardia,
  };
}
