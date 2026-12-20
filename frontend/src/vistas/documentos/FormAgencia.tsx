import type { ClaveAuto, DatosAuto } from "./tipos";
import { encabezadoDeAgencia, vistaAgencia } from "./revision";
import type { EdicionAuto, TextosAuto } from "./revision";

interface PropsPersona {
  id: string;
  etiqueta: string;
  valor: string;
  opciones: readonly string[];
  editable: boolean;
  error?: string;
  onCambio: (valor: string) => void;
}

/** Con varios accionantes leídos se elige entre ellos; con uno o ninguno (la agencia la dice el escrito) se escribe el nombre. */
function Persona({ id, etiqueta, valor, opciones, editable, error, onCambio }: PropsPersona) {
  const comun = { id, disabled: !editable, "aria-invalid": error ? ("true" as const) : undefined, "aria-describedby": error ? `${id}-mensaje` : undefined };
  const nombres = valor && !opciones.includes(valor) ? [...opciones, valor] : opciones;
  return (
    <div class="campo">
      <label for={id}>{etiqueta}</label>
      {opciones.length > 1 ? (
        <select {...comun} value={valor} onChange={(e) => onCambio(e.currentTarget.value)}>
          <option value="">Elija una persona</option>
          {nombres.map((nombre) => (
            <option key={nombre} value={nombre}>
              {nombre}
            </option>
          ))}
        </select>
      ) : (
        <input {...comun} type="text" value={valor} onInput={(e) => onCambio(e.currentTarget.value)} />
      )}
      {error && (
        <p id={`${id}-mensaje`} class="docs-mensaje docs-error">
          {error}
        </p>
      )}
    </div>
  );
}

export interface PropsFormAgencia {
  base: DatosAuto;
  edicion: EdicionAuto;
  editable: boolean;
  /** Los accionantes que nombra el acta cuando son varios. */
  accionantes: readonly string[];
  errores: TextosAuto;
  onAgencia: (activa: boolean) => void;
  onCambio: (clave: ClaveAuto, valor: string) => void;
  onTitular: (valor: string) => void;
}

/** El despacho confirma aquí que una persona actúa como agente oficioso de otra: nada se aplica por lo que lea el expediente. */
export function FormAgencia({ base, edicion, editable, accionantes, errores, onAgencia, onCambio, onTitular }: PropsFormAgencia) {
  const v = vistaAgencia(base, edicion);
  if (!editable && !v.activa) return null;
  const encabezado = encabezadoDeAgencia(v);
  const errorGenero = errores.agente_oficioso_genero;
  return (
    <fieldset class="docs-agencia">
      <legend>Agencia oficiosa</legend>
      {accionantes.length > 1 && !v.activa && (
        <p class="docs-ayuda docs-alerta">
          El expediente nombra a varios accionantes ({accionantes.join("; ")}). Mientras no confirme una agencia oficiosa, el amparo saldrá a nombre de {accionantes[0]}.
        </p>
      )}
      <label class="docs-confirma">
        <input type="checkbox" checked={v.activa} disabled={!editable} onChange={(e) => onAgencia(e.currentTarget.checked)} />
        <span>Quien presentó la tutela actúa como agente oficioso de otra persona</span>
      </label>
      {v.activa && (
        <>
          <div class="docs-rejilla">
            <Persona
              id="auto-agente_oficioso"
              etiqueta="Agente oficioso (quien actúa por otra persona)"
              valor={v.agente}
              opciones={accionantes}
              editable={editable}
              error={errores.agente_oficioso}
              onCambio={(valor) => onCambio("agente_oficioso", valor)}
            />
            <Persona
              id="auto-titular"
              etiqueta="Titular de los derechos (a quien se ampara)"
              valor={v.titular}
              opciones={accionantes}
              editable={editable}
              error={errores.accionante}
              onCambio={onTitular}
            />
            <fieldset class="docs-calidad" aria-describedby={errorGenero ? "auto-agente_oficioso_genero-mensaje" : undefined}>
              <legend>Calidad del agente</legend>
              {(
                [
                  ["f", "agente oficiosa"],
                  ["m", "agente oficioso"],
                ] as const
              ).map(([valor, etiqueta]) => (
                <label key={valor} class="docs-confirma">
                  <input
                    type="radio"
                    name="auto-agente_oficioso_genero"
                    value={valor}
                    checked={v.genero === valor}
                    disabled={!editable}
                    onChange={() => onCambio("agente_oficioso_genero", valor)}
                  />
                  <span>{etiqueta}</span>
                </label>
              ))}
              {errorGenero && (
                <p id="auto-agente_oficioso_genero-mensaje" class="docs-mensaje docs-error">
                  {errorGenero}
                </p>
              )}
            </fieldset>
          </div>
          {encabezado && (
            <p class="docs-ayuda docs-agencia-vista">
              El encabezado dirá «{encabezado}». El amparo, las órdenes y la identificación del RESUELVE serán de {v.titular.trim()}.
            </p>
          )}
        </>
      )}
    </fieldset>
  );
}
