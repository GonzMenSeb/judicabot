import { CLAVES_AUTO, CLAVES_DE_AGENCIA } from "./tipos";
import { Aviso } from "../../ui";
import type { ClaveAuto, ClaveDeAgencia, DatosAuto } from "./tipos";
import type { TerminoRespuesta } from "../../api/contrato";
import { FECHA_MAX, FECHA_MIN } from "../../estado/fechas";
import { FormAgencia } from "./FormAgencia";
import { FormTermino } from "./FormTermino";
import type { CampoTermino } from "./FormTermino";
import { vistaAgencia } from "./revision";
import type { EdicionAuto, TextosAuto } from "./revision";
import type { EdicionTermino } from "./termino";

const CAMPOS: Record<Exclude<ClaveAuto, ClaveDeAgencia>, { etiqueta: string; tipo: "date" | "text" }> = {
  fecha: { etiqueta: "Fecha del auto", tipo: "date" },
  fecha_reparto: { etiqueta: "Fecha de reparto", tipo: "date" },
  accionante: { etiqueta: "Accionante", tipo: "text" },
  accionada: { etiqueta: "Accionada", tipo: "text" },
  firmante: { etiqueta: "Firmante", tipo: "text" },
  cargo_firmante: { etiqueta: "Cargo del firmante", tipo: "text" },
};

const ORDEN = ["fecha", ...CLAVES_AUTO.filter((c) => c !== "fecha" && !(CLAVES_DE_AGENCIA as readonly string[]).includes(c))] as readonly Exclude<ClaveAuto, ClaveDeAgencia>[];

export interface PropsFormAuto {
  base: DatosAuto;
  edicion: EdicionAuto;
  editable: boolean;
  autoIlegible: boolean;
  onCambio: (clave: ClaveAuto, valor: string) => void;
  /** Los accionantes que nombra el acta cuando son varios: las opciones de la agencia oficiosa. */
  accionantes?: readonly string[];
  onAgencia?: (activa: boolean) => void;
  onTitular?: (valor: string) => void;
  /** Lo que impide guardar cada campo (el texto del servidor para las fechas). */
  errores?: TextosAuto;
  /** Lo que conviene revisar de un campo sin impedir guardar. */
  avisos?: TextosAuto;
  /** El término para fallar; null si no se pudo leer (entonces no se muestra el grupo). */
  termino?: TerminoRespuesta | null;
  edicionTermino?: EdicionTermino;
  onCambioTermino?: (campo: CampoTermino, valor: string) => void;
  /** El término se puede editar aunque el resto del formulario no (caso ya redactado, salvo terminado o en curso). */
  terminoEditable?: boolean;
  onGuardarTermino?: () => void;
  guardandoTermino?: boolean;
  /** Aviso de que «Recibido el» es posterior a hoy; con confirmación, ver FormTermino. */
  avisoTermino?: string | null;
  pideConfirmarTermino?: boolean;
  terminoConfirmado?: boolean;
  onConfirmarTermino?: (confirmado: boolean) => void;
}

export function FormAuto({
  base,
  edicion,
  editable,
  autoIlegible,
  onCambio,
  accionantes = [],
  onAgencia = () => {},
  onTitular = () => {},
  errores = {},
  avisos = {},
  termino = null,
  edicionTermino = {},
  onCambioTermino = () => {},
  terminoEditable = editable,
  onGuardarTermino,
  guardandoTermino,
  avisoTermino = null,
  pideConfirmarTermino = false,
  terminoConfirmado = false,
  onConfirmarTermino = () => {},
}: PropsFormAuto) {
  return (
    <section class="docs-bloque" aria-labelledby="docs-auto-t">
      <h2 id="docs-auto-t">Datos del auto que asume el conocimiento</h2>
      {autoIlegible ? (
        <Aviso tipo="alerta" titulo="No se pudieron leer todos los datos guardados del auto">
          {editable
            ? "Se muestran los valores que se pudieron recuperar y los sugeridos por el expediente. Compárelos con el auto original, corríjalos y pulse «Guardar datos recuperados del auto» antes de iniciar la redacción."
            : "No use los valores sugeridos como datos confirmados. Pida al administrador restaurar una copia válida de auto.json antes de generar documentos."}
        </Aviso>
      ) : (
        <p class="sub">Se leyeron del expediente. Los nombres de las partes se usan en todos los documentos.</p>
      )}
      <div class="docs-rejilla">
        {ORDEN.filter((clave) => !(clave === "accionante" && vistaAgencia(base, edicion).activa)).map((clave) => {
          const { etiqueta, tipo } = CAMPOS[clave];
          const error = errores[clave];
          const aviso = error ? undefined : avisos[clave];
          const mensaje = error ?? aviso;
          const fecha = tipo === "date" ? { min: FECHA_MIN, max: FECHA_MAX } : {};
          return (
            <div class="campo" key={clave}>
              <label for={`auto-${clave}`}>{etiqueta}</label>
              <input
                id={`auto-${clave}`}
                type={tipo}
                {...fecha}
                value={edicion[clave] ?? base[clave] ?? ""}
                disabled={!editable}
                aria-invalid={error ? "true" : undefined}
                aria-describedby={mensaje ? `auto-${clave}-mensaje` : undefined}
                onInput={(e) => onCambio(clave, e.currentTarget.value)}
              />
              {mensaje && (
                <p id={`auto-${clave}-mensaje`} class={`docs-mensaje ${error ? "docs-error" : "docs-alerta"}`}>
                  {mensaje}
                </p>
              )}
            </div>
          );
        })}
      </div>
      <FormAgencia
        base={base}
        edicion={edicion}
        editable={editable}
        accionantes={accionantes}
        errores={errores}
        onAgencia={onAgencia}
        onCambio={onCambio}
        onTitular={onTitular}
      />
      {termino && (
        <FormTermino
          respuesta={termino}
          edicion={edicionTermino}
          editable={terminoEditable}
          onCambio={onCambioTermino}
          onGuardar={editable ? undefined : onGuardarTermino}
          guardando={guardandoTermino}
          aviso={avisoTermino}
          pideConfirmar={pideConfirmarTermino}
          confirmado={terminoConfirmado}
          onConfirmar={onConfirmarTermino}
        />
      )}
      {editable && (
        <>
          <p class="docs-ayuda">Corrija los nombres incompletos. Si hay varias accionadas, sepárelas con punto y coma (;).</p>
          <p class="docs-ayuda">El accionante y la accionada no se pueden dejar en blanco: si los vacía, al guardar se usa el nombre leído del expediente.</p>
          <p class="docs-ayuda">
            Si deja vacía la fecha del auto, al guardar se propone el siguiente día hábil después del reparto (sin fines de semana ni festivos).
          </p>
          <p class="docs-ayuda">Si deja vacíos el firmante y su cargo, el auto sale firmado por el juez y el cargo configurados para el despacho.</p>
        </>
      )}
    </section>
  );
}
