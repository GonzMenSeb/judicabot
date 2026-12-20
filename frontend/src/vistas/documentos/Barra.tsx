import type { ComponentChildren } from "preact";
import { useRef } from "preact/hooks";
import { Boton, useBarraFija } from "../../ui";
import type { EstadoApi, RiesgoSalida } from "./tipos";

export interface PropsBarra {
  caso: string;
  estado: EstadoApi;
  enCurso: boolean;
  resumenCambios: string | null;
  autoIlegible: boolean;
  autoEditable: boolean;
  /** Hay archivos agregados que la lectura no incluye: no se inicia hasta leerlos. */
  sinLeer?: boolean;
  modelo: string | null;
  /** El proveedor que recibe el texto de los documentos al redactar; null con el proveedor de prueba, que no envía nada. */
  enviaA?: string | null;
  /** La clave de la administración para el proveedor del caso no está lista: qué pasa y quién debe corregirlo (reemplaza a la frase de siempre). */
  claveProblema?: string | null;
  guardando: boolean;
  iniciando: boolean;
  /** Con el modelo y el esfuerzo que rigen, la apertura de este expediente puede agotar el tope de salida: se avisa, sin impedir iniciar. */
  riesgoSalida?: RiesgoSalida | null;
  bajandoEsfuerzo?: boolean;
  onGuardar: () => void;
  onIniciar: () => void;
  onBajarEsfuerzo?: () => void;
  /** El resultado de lo último que se pidió aquí (un error al guardar o iniciar): junto a los botones, siempre a la vista. */
  aviso?: ComponentChildren;
}

const destino = (caso: string, etapa: string) => `#/segunda/${encodeURIComponent(caso)}/${etapa}`;

export function Barra({ caso, estado, enCurso, resumenCambios, autoIlegible, autoEditable, sinLeer, modelo, enviaA, claveProblema, guardando, iniciando, riesgoSalida, bajandoEsfuerzo, onGuardar, onIniciar, onBajarEsfuerzo, aviso }: PropsBarra) {
  const barra = useRef<HTMLDivElement>(null);
  useBarraFija(barra);
  let texto: string;
  let accion;
  if (enCurso) {
    texto = "Hay una ejecución en curso para este caso.";
    accion = (
      <Boton variante="primario" grande href={destino(caso, "proceso")}>
        Ver el proceso
      </Boton>
    );
  } else if (estado === "revision" || estado === "incompleto") {
    texto =
      claveProblema ??
      `Redactar apertura y consideraciones${modelo ? ` con ${modelo}` : ""} tarda unos minutos y se detiene antes de la decisión.${enviaA ? ` Se envía el texto de los documentos a ${enviaA}.` : ""}`;
    const impedimento = autoIlegible
      ? "Guarde primero los datos recuperados del auto"
      : sinLeer
        ? "Lea primero los archivos agregados"
        : estado === "incompleto"
          ? "Faltan piezas obligatorias"
          : undefined;
    accion = (
      <>
        {(resumenCambios || (autoIlegible && autoEditable)) && (
          <Boton onClick={onGuardar} cargando={guardando} disabled={iniciando}>
            {autoIlegible && autoEditable ? "Guardar datos recuperados del auto" : "Guardar cambios"}
          </Boton>
        )}
        <Boton
          variante="primario"
          grande
          onClick={onIniciar}
          cargando={iniciando}
          disabled={autoIlegible || estado === "incompleto" || guardando || sinLeer}
          title={impedimento}
        >
          Iniciar redacción
        </Boton>
      </>
    );
  } else if (estado === "esperando_decision") {
    texto = "La redacción terminó. Revise el borrador y tome su decisión.";
    accion = (
      <Boton variante="primario" grande href={destino(caso, "borrador")}>
        Ver el borrador
      </Boton>
    );
  } else if (estado === "terminado") {
    texto = "El fallo está listo.";
    accion = (
      <Boton variante="primario" grande href={destino(caso, "fallo")}>
        Ver el fallo
      </Boton>
    );
  } else {
    texto = "La redacción quedó a medias.";
    accion = (
      <Boton variante="primario" grande href={destino(caso, "proceso")}>
        Ver el proceso
      </Boton>
    );
  }
  return (
    <div class="docs-accion" ref={barra}>
      {aviso && <div class="docs-accion-aviso">{aviso}</div>}
      {riesgoSalida && estado === "revision" && !enCurso && (
        <div class="docs-accion-riesgo" data-nivel={riesgoSalida.nivel}>
          <p role="status">{riesgoSalida.mensaje}</p>
          {riesgoSalida.ajustable && (
            <Boton onClick={onBajarEsfuerzo} cargando={bajandoEsfuerzo} disabled={iniciando || guardando}>
              Usar esfuerzo {riesgoSalida.alternativa}
            </Boton>
          )}
        </div>
      )}
      <div class="docs-accion-fila">
        <span class="docs-relleno">
          {resumenCambios && !enCurso && <b>{resumenCambios} </b>}
          {texto}
        </span>
        {accion}
      </div>
    </div>
  );
}
