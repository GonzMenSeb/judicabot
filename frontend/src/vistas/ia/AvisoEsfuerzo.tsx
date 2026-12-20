import type { RiesgoEsfuerzo } from "../../api/contrato";
import { Boton } from "../../ui";

export function AvisoEsfuerzo({ riesgo, onUsar }: { riesgo: RiesgoEsfuerzo; onUsar: () => void }) {
  return (
    <div class={`ia-riesgo ia-riesgo-${riesgo.nivel}`}>
      <p role="status">{riesgo.aviso}</p>
      <Boton onClick={onUsar}>Usar {riesgo.alternativa}</Boton>
    </div>
  );
}
