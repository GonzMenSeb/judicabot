import type { ComponentChildren } from "preact";
import type { Formulario } from "./tipos";

export type Cambiar = (fn: (f: Formulario) => Formulario) => void;

export interface PropsSeccion {
  f: Formulario;
  cambiar: Cambiar;
  err: (campo: string) => string | undefined;
}

export function atributos(id: string, error?: string, ayuda?: boolean) {
  const descripcion = [ayuda ? `${id}-ayuda` : "", error ? `${id}-error` : ""].filter(Boolean).join(" ");
  return { id, "aria-invalid": error ? ("true" as const) : undefined, "aria-describedby": descripcion || undefined };
}

interface PropsCampo {
  id: string;
  etiqueta: string;
  ayuda?: string;
  error?: string | undefined;
  class?: string;
  children: ComponentChildren;
}

export function Campo({ id, etiqueta, ayuda, error, class: clase, children }: PropsCampo) {
  return (
    <div class={`campo${clase ? ` ${clase}` : ""}`}>
      <label for={id}>{etiqueta}</label>
      {children}
      {ayuda && <small id={`${id}-ayuda`}>{ayuda}</small>}
      {error && (
        <small class="dec-error" id={`${id}-error`}>
          {error}
        </small>
      )}
    </div>
  );
}

interface PropsCasilla {
  id: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  children: ComponentChildren;
  disabled?: boolean;
  nota?: string;
  error?: string | undefined;
}

export function Casilla({ id, checked, onChange, children, disabled, nota, error }: PropsCasilla) {
  const descripcion = [nota ? `${id}-nota` : "", error ? `${id}-error` : ""].filter(Boolean).join(" ");
  return (
    <div class="dec-casilla">
      <label class="dec-interr" for={id}>
        <input id={id} type="checkbox" checked={checked} disabled={disabled} aria-invalid={error ? "true" : undefined} aria-describedby={descripcion || undefined} onChange={(e) => onChange(e.currentTarget.checked)} />
        <span>{children}</span>
      </label>
      {nota && <small id={`${id}-nota`}>{nota}</small>}
      {error && (
        <small class="dec-error" id={`${id}-error`}>
          {error}
        </small>
      )}
    </div>
  );
}

export function Seccion({ titulo, sub, id, children, oculta }: { titulo: string; sub?: string; id: string; children: ComponentChildren; oculta?: boolean }) {
  if (oculta) return null;
  return (
    <section class="dec-sec" aria-labelledby={`${id}-t`}>
      <h2 id={`${id}-t`}>{titulo}</h2>
      {sub && <p class="sub">{sub}</p>}
      {children}
    </section>
  );
}

