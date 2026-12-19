import { Component } from "preact";
import type { ComponentChildren } from "preact";

export interface PropsLimiteError {
  /** Qué se muestra cuando un componente de adentro lanza al dibujarse. */
  alFallar: (error: unknown) => ComponentChildren;
  /** Recibe el error para registrarlo; por defecto va a la consola. */
  alRegistrar?: (error: unknown) => void;
  children?: ComponentChildren;
}

interface EstadoLimite {
  error: { valor: unknown } | null;
}

/** Sin esto, una excepción al dibujar deja el DOM anterior congelado (un «Cargando…» eterno) y el error solo llega a la consola. */
export class LimiteError extends Component<PropsLimiteError, EstadoLimite> {
  override state: EstadoLimite = { error: null };

  override componentDidCatch(error: unknown): void {
    (this.props.alRegistrar ?? ((e) => console.error(e)))(error);
    this.setState({ error: { valor: error } });
  }

  override render() {
    const { error } = this.state;
    return error ? this.props.alFallar(error.valor) : this.props.children;
  }
}
