import { useEffect, useId, useRef, useState } from "preact/hooks";
import { api, esAbortado, mensajeDeError } from "../../api";
import type { ModoJev, PreferenciasIa, Proveedor, RazonamientoGemini } from "../../api/contrato";
import { cargarEstadoServidor, claveDe, DATOS_PROVEEDOR, mostrarToast, nombreModelo, porcentaje } from "../../estado";
import { Aviso, Boton, Cargando, DialogoSalida } from "../../ui";
import { DATOS_CLAVE, DialogoClave } from "./DialogoClave";
import type { TipoClave } from "./DialogoClave";
import {
  aCuerpo,
  aFormulario,
  avisoTokens,
  CAMPOS_AVANZADOS,
  ESFUERZOS,
  igual,
  leerErrorServidor,
  MAX_REINTENTOS,
  MAX_TOKENS,
  MIN_TOKENS,
  NIVELES_GEMINI,
  nivelAjustado,
  nivelesDe,
  separaMiles,
  validar,
} from "./formulario";
import type { CampoForm, ErroresForm, Formulario } from "./formulario";
import { opcionesModelo, OPCIONES_JEV } from "./modelos";
import { useGuardiaSalida } from "../formato/guardia";
import { Origen } from "./Origen";
import { Tarjetas } from "./Tarjetas";
import "./estilos.css";

function EstadoClave({ hay, textoSi, textoNo, accion, onAccion }: { hay: boolean; textoSi: string; textoNo: string; accion: [string, string]; onAccion: () => void }) {
  return (
    <div class="ia-clave">
      <div class="estado-clave" role="status">
        <span class={hay ? "punto" : "punto mal"} aria-hidden="true" />
        <span>{hay ? textoSi : textoNo}</span>
      </div>
      <Boton onClick={onAccion}>{hay ? accion[0] : accion[1]}</Boton>
    </div>
  );
}

const describe = (id: string, error?: string) => (error ? `${id}-d ${id}-e` : `${id}-d`);

const FAMILIA: Record<Proveedor, string> = { anthropic: "Modelos Claude", gemini: "Modelos Gemini" };

const opcionesProveedor = (p: PreferenciasIa) =>
  (["anthropic", "gemini"] as const).map((valor) => ({
    valor,
    titulo: DATOS_PROVEEDOR[valor].nombre,
    detalle: `${FAMILIA[valor]}. ${claveDe(p, valor) ? "Clave lista." : "Sin clave."}`,
  }));

const MEMORIA = "La clave vive solo en la memoria del servidor: no se guarda en disco y se pierde al reiniciarlo.";

function MensajeError({ id, texto }: { id: string; texto?: string }) {
  return texto ? (
    <p class="ia-error" id={id}>
      {texto}
    </p>
  ) : null;
}

export default function InteligenciaArtificial() {
  const raiz = useRef<HTMLFormElement>(null);
  const [base, setBase] = useState<PreferenciasIa | null>(null);
  const [form, setForm] = useState<Formulario | null>(null);
  const [errorCarga, setErrorCarga] = useState<string | null>(null);
  const [intento, setIntento] = useState(0);
  const [intentado, setIntentado] = useState(false);
  const [errServidor, setErrServidor] = useState<ErroresForm>({});
  const [generales, setGenerales] = useState<string[]>([]);
  const [guardando, setGuardando] = useState(false);
  const [guardado, setGuardado] = useState(false);
  const [avanzado, setAvanzado] = useState(false);
  const [claveAbierta, setClaveAbierta] = useState<TipoClave | null>(null);
  const idUmbral = useId();
  const idTokens = useId();
  const idReintentos = useId();
  const idProveedor = useId();
  const idEsfuerzo = useId();
  const idModelo = useId();
  const idModeloGemini = useId();
  const idNivel = useId();
  const idModo = useId();
  const idProximamente = useId();

  useEffect(() => {
    const controlador = new AbortController();
    setErrorCarga(null);
    api.get<PreferenciasIa>("/api/ia", { signal: controlador.signal }).then(
      (datos) => {
        setBase(datos);
        setForm(aFormulario(datos));
      },
      (err: unknown) => {
        if (!esAbortado(err)) setErrorCarga(mensajeDeError(err, "No se pudieron cargar las preferencias. Recargue la página e intente de nuevo."));
      },
    );
    return () => controlador.abort();
  }, [intento]);

  const cambios = base !== null && form !== null && !igual(form, aFormulario(base));
  const guardia = useGuardiaSalida(cambios);

  const enfocarInvalido = () => {
    setTimeout(() => raiz.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(), 0);
  };

  const editar = (cambios: Partial<Formulario>, campos: CampoForm[]) => {
    setForm((f) => (f ? { ...f, ...cambios } : f));
    setGuardado(false);
    setGenerales([]);
    setErrServidor((e) => {
      const nuevo = { ...e };
      for (const c of campos) delete nuevo[c];
      return nuevo;
    });
  };

  const mostrarErrores = (errores: ErroresForm) => {
    if (CAMPOS_AVANZADOS.some((c) => errores[c])) setAvanzado(true);
    enfocarInvalido();
  };

  const guardar = async (e: Event) => {
    e.preventDefault();
    if (!base || !form) return;
    setGuardado(false);
    setGenerales([]);
    const locales = validar(form, base);
    setIntentado(true);
    if (Object.keys(locales).length) {
      mostrarErrores(locales);
      return;
    }
    if (igual(form, aFormulario(base))) return;
    setGuardando(true);
    try {
      const nuevo = await api.put<PreferenciasIa>("/api/ia", aCuerpo(form, base));
      setBase(nuevo);
      setForm(aFormulario(nuevo));
      setErrServidor({});
      setIntentado(false);
      setGuardado(true);
      mostrarToast("Preferencias guardadas.", { tipo: "ok" });
      void cargarEstadoServidor(true);
    } catch (err) {
      const { campos, generales: otros } = leerErrorServidor(err, "No se pudieron guardar las preferencias.");
      setErrServidor(campos);
      setGenerales(otros);
      mostrarErrores(campos);
    } finally {
      setGuardando(false);
    }
  };

  const claveGuardada = (tipo: TipoClave) => {
    setBase((b) => (b ? { ...b, api_key: tipo === "anthropic" || b.api_key, gemini_key: tipo === "gemini" || b.gemini_key, jev_key: tipo === "jev" || b.jev_key, jev_key_invalida: tipo === "jev" ? false : b.jev_key_invalida } : b));
    setClaveAbierta(null);
    mostrarToast(`Clave de ${DATOS_CLAVE[tipo].proveedor} guardada.`, { tipo: "ok" });
    void cargarEstadoServidor(true);
  };

  const cabecera = <p class="sub">Qué modelo redacta los borradores y con qué clave.</p>;

  if (errorCarga) {
    return (
      <div data-vista="ia" class="ia">
        {cabecera}
        <Aviso tipo="error" titulo="No se pudieron cargar las preferencias" acciones={<Boton onClick={() => setIntento((n) => n + 1)}>Reintentar</Boton>}>
          {errorCarga}
        </Aviso>
      </div>
    );
  }

  if (!base || !form) {
    return (
      <div data-vista="ia" class="ia">
        {cabecera}
        <Cargando texto="Cargando preferencias…" />
      </div>
    );
  }

  const errores: ErroresForm = { ...(intentado ? validar(form, base) : {}), ...errServidor };
  const encendido = form.modo !== "apagado";
  const sinModelos = base.modelos.length === 0;
  const modeloNoPermitido = !base.modelos.includes(base.modelo);
  const sinModelosGemini = base.modelos_gemini.length === 0;
  const modeloGeminiNoPermitido = !base.modelos_gemini.includes(base.gemini.modelo);
  const nombreActivo = DATOS_PROVEEDOR[form.proveedor].nombre;
  const estado = cambios ? "Hay cambios sin guardar." : guardado ? "Cambios guardados." : "";

  return (
    <div data-vista="ia" class="ia">
      {cabecera}
      {base.aviso && (
        <Aviso tipo="alerta" titulo="Archivo de preferencias">
          {base.aviso}
        </Aviso>
      )}
      <form ref={raiz} onSubmit={guardar} noValidate>
        <section class="ia-sec" aria-labelledby={`${idProveedor}-t`}>
          <h2 id={`${idProveedor}-t`}>Proveedor</h2>
          <p class="sub" id={`${idProveedor}-d`}>
            Quién redacta los borradores. Vale para todos los casos desde la siguiente redacción.
          </p>
          <Tarjetas
            nombre="proveedor"
            legenda="Proveedor"
            class="ia-tarjetas-dos"
            opciones={opcionesProveedor(base)}
            valor={form.proveedor}
            onCambio={(v) => editar({ proveedor: v as Proveedor }, ["proveedor"])}
            idDescripcion={`${idProveedor}-d`}
            idError={errores.proveedor ? `${idProveedor}-e` : undefined}
          />
          <Origen origen={base.origen.proveedor} />
          <MensajeError id={`${idProveedor}-e`} texto={errores.proveedor} />
          {!claveDe(base, form.proveedor) && (
            <Aviso class="ia-aviso-clave" tipo="alerta" titulo={`Falta la clave de ${nombreActivo}`}>
              La redacción no funcionará hasta que agregue la clave en la sección {nombreActivo}, más abajo.
            </Aviso>
          )}
          <Aviso tipo="info" titulo="El texto del expediente sale del despacho">
            Al redactar, el servidor envía a {nombreActivo} el texto de los documentos del caso, con los datos personales que contengan. Antes de usarlo con casos reales, confirme que los
            términos de su cuenta excluyen el entrenamiento y la conservación de lo que se envía (art. 8.6 del Acuerdo PCSJA24-12243).
          </Aviso>
        </section>

        <section class="ia-sec" aria-labelledby="ia-anthropic-t">
          <h2 id="ia-anthropic-t">Anthropic</h2>
          <p class="sub">{MEMORIA}</p>
          <EstadoClave
            hay={base.api_key}
            textoSi="Hay una clave lista."
            textoNo="No hay clave. Agréguela para elegir el modelo de Anthropic."
            accion={["Reemplazar clave", "Agregar clave"]}
            onAccion={() => setClaveAbierta("anthropic")}
          />
          {base.api_key && (
            <div class="ia-opciones">
              <h3 id={`${idModelo}-t`}>Modelo</h3>
              {sinModelos ? (
                <Aviso tipo="alerta" titulo="No hay modelos permitidos en este servidor">
                  La configuración del servidor (TUTELA2_MODELOS_PERMITIDOS) no deja ningún modelo disponible, así que la redacción no funcionará hasta que se corrija.
                </Aviso>
              ) : (
                <>
                  {modeloNoPermitido && (
                    <Aviso tipo="alerta" titulo="El modelo guardado no está permitido en este servidor">
                      El modelo guardado ({nombreModelo(base.modelo)}) no está entre los que este servidor permite, y la redacción fallará mientras no elija uno de los disponibles y guarde.
                    </Aviso>
                  )}
                  <div>
                    <Tarjetas
                      nombre="modelo"
                      legenda="Modelo de Anthropic"
                      opciones={opcionesModelo(base.modelos)}
                      valor={form.modelo}
                      onCambio={(v) => editar({ modelo: v }, ["modelo"])}
                      idError={errores.modelo ? `${idModelo}-e` : undefined}
                    />
                    <Origen origen={base.origen.modelo} />
                    <MensajeError id={`${idModelo}-e`} texto={errores.modelo} />
                  </div>
                  <div class="campo ia-razonamiento">
                    <label for={idEsfuerzo}>Esfuerzo de razonamiento</label>
                    <select
                      id={idEsfuerzo}
                      value={form.effort}
                      aria-describedby={describe(idEsfuerzo, errores.effort)}
                      aria-invalid={errores.effort ? "true" : undefined}
                      onChange={(ev) => editar({ effort: ev.currentTarget.value as Formulario["effort"] }, ["effort"])}
                    >
                      {ESFUERZOS.map((o) => (
                        <option key={o.valor} value={o.valor}>
                          {o.texto}
                        </option>
                      ))}
                    </select>
                    <small id={`${idEsfuerzo}-d`}>Más esfuerzo razona más a fondo, pero tarda más y cuesta más.</small>
                    <Origen origen={base.origen.effort} />
                    <MensajeError id={`${idEsfuerzo}-e`} texto={errores.effort} />
                  </div>
                </>
              )}
            </div>
          )}
        </section>

        <section class="ia-sec" aria-labelledby="ia-gemini-t">
          <h2 id="ia-gemini-t">Gemini (Google)</h2>
          <p class="sub">{MEMORIA}</p>
          <Aviso class="ia-aviso-datos" tipo="alerta" titulo="Con una clave gratuita, Google puede usar lo que se envía">
            Si la clave es del nivel gratuito, Google puede usar el contenido que recibe y las respuestas para mejorar sus productos, y personas pueden revisarlo. Para casos reales use una clave de un
            proyecto de Google Cloud con la facturación activa: con ella Google no usa las instrucciones ni las respuestas para mejorar sus productos (
            <a href="https://aistudio.google.com/docs/terms" target="_blank" rel="noreferrer">
              Condiciones adicionales de la API de Gemini
            </a>
            ).
          </Aviso>
          <EstadoClave
            hay={base.gemini_key}
            textoSi="Hay una clave lista."
            textoNo="No hay clave. Agréguela para elegir el modelo de Gemini."
            accion={["Reemplazar clave", "Agregar clave"]}
            onAccion={() => setClaveAbierta("gemini")}
          />
          {base.gemini_key && (
            <div class="ia-opciones">
              <h3 id={`${idModeloGemini}-t`}>Modelo</h3>
              {sinModelosGemini ? (
                <Aviso tipo="alerta" titulo="No hay modelos de Gemini permitidos en este servidor">
                  La configuración del servidor (TUTELA2_MODELOS_PERMITIDOS) no deja ningún modelo de Gemini disponible, así que con este proveedor la redacción no funcionará hasta que se corrija.
                </Aviso>
              ) : (
                <>
                  {modeloGeminiNoPermitido && (
                    <Aviso tipo="alerta" titulo="El modelo de Gemini guardado no está permitido en este servidor">
                      El modelo guardado ({nombreModelo(base.gemini.modelo)}) no está entre los que este servidor permite, y la redacción con Gemini fallará mientras no elija uno de los disponibles y guarde.
                    </Aviso>
                  )}
                  <div>
                    <Tarjetas
                      nombre="modelo-gemini"
                      legenda="Modelo de Gemini"
                      opciones={opcionesModelo(base.modelos_gemini)}
                      valor={form.modeloGemini}
                      onCambio={(v) => editar({ modeloGemini: v, razonamiento: nivelAjustado(base, v, form.razonamiento) }, ["gemini_modelo", "razonamiento"])}
                      idError={errores.gemini_modelo ? `${idModeloGemini}-e` : undefined}
                    />
                    <Origen origen={base.origen["gemini.modelo"]} />
                    <MensajeError id={`${idModeloGemini}-e`} texto={errores.gemini_modelo} />
                  </div>
                  <div class="campo ia-razonamiento">
                    <label for={idNivel}>Nivel de razonamiento</label>
                    <select
                      id={idNivel}
                      value={form.razonamiento}
                      aria-describedby={describe(idNivel, errores.razonamiento)}
                      aria-invalid={errores.razonamiento ? "true" : undefined}
                      onChange={(ev) => editar({ razonamiento: ev.currentTarget.value as RazonamientoGemini }, ["razonamiento"])}
                    >
                      {NIVELES_GEMINI.filter((o) => nivelesDe(base, form.modeloGemini).includes(o.valor)).map((o) => (
                        <option key={o.valor} value={o.valor}>
                          {o.texto}
                        </option>
                      ))}
                    </select>
                    <small id={`${idNivel}-d`}>Solo los niveles que admite {nombreModelo(form.modeloGemini)}. Más razonamiento piensa más a fondo, pero tarda más y cuesta más.</small>
                    <Origen origen={base.origen["gemini.razonamiento"]} />
                    <MensajeError id={`${idNivel}-e`} texto={errores.razonamiento} />
                  </div>
                </>
              )}
            </div>
          )}
        </section>

        <section class="ia-sec" aria-labelledby={`${idModo}-t`}>
          <h2 id={`${idModo}-t`}>Jev, segunda opinión</h2>
          <p class="sub" id={`${idModo}-d`}>
            Verifica los roles de los documentos y los datos del fallo de primera instancia. Nunca decide el sentido del fallo. El modo rige cuando se lee el expediente (al crear el caso o con «Volver a leer el
            expediente», en Documentos): los casos ya leídos no cambian hasta entonces.
          </p>
          <Tarjetas
            nombre="jev"
            legenda="Modo de Jev"
            opciones={OPCIONES_JEV}
            valor={form.modo}
            onCambio={(v) => editar({ modo: v as ModoJev }, ["modo"])}
            idDescripcion={`${idModo}-d`}
            idError={errores.modo ? `${idModo}-e` : undefined}
          />
          <Origen origen={base.origen["jev.modo"]} />
          {base.origen["jev.modo"]?.fuente === "defecto" && (
            <small class="ia-origen">Sin ajuste del servidor ni guardado aquí, cada caso usa el modo de su config.json (apagado por defecto).</small>
          )}
          <MensajeError id={`${idModo}-e`} texto={errores.modo} />
          {encendido && (
            <div class="ia-jev-detalle">
              <Aviso tipo="alerta" titulo="Esta información sale del despacho">
                Con Jev encendido se envían a TypeSafe AI fragmentos del expediente: la cabecera de cada documento y la cola del fallo de primera instancia, nunca el expediente completo. Antes de usarlo con
                casos reales, confirme que sus términos cumplen el artículo 8.6 del Acuerdo PCSJA24-12243.
              </Aviso>
              <div class="campo">
                <label for={idUmbral}>Confianza mínima de Jev</label>
                <div class="ia-rango">
                  <input
                    id={idUmbral}
                    type="range"
                    min={0}
                    max={100}
                    step={1}
                    value={form.umbral}
                    aria-valuetext={porcentaje(form.umbral / 100)}
                    aria-describedby={describe(idUmbral, errores.umbral)}
                    aria-invalid={errores.umbral ? "true" : undefined}
                    onInput={(ev) => editar({ umbral: Number(ev.currentTarget.value) }, ["umbral"])}
                  />
                  <output for={idUmbral}>{porcentaje(form.umbral / 100)}</output>
                </div>
                <small id={`${idUmbral}-d`}>Jev solo se tiene en cuenta cuando su confianza llega a este valor; por debajo, su opinión se ignora.</small>
                <Origen origen={base.origen["jev.umbral"]} />
                <MensajeError id={`${idUmbral}-e`} texto={errores.umbral} />
              </div>
              <EstadoClave
                hay={base.jev_key}
                textoSi="Hay una clave de Jev lista."
                textoNo={
                  base.jev_key_invalida
                    ? "La clave de Jev de la variable JEV_API_KEY no es válida: solo admite caracteres ASCII visibles, sin espacios ni saltos de línea. Corríjala o ingrese una nueva con el botón; mientras tanto no se le consulta."
                    : "No hay clave de Jev. Sin ella no se le consulta, aunque esté encendido."
                }
                accion={base.jev_key_invalida ? ["Reemplazar clave", "Reemplazar clave"] : ["Reemplazar clave", "Agregar clave"]}
                onAccion={() => setClaveAbierta("jev")}
              />
            </div>
          )}
        </section>

        <section class="ia-sec">
          <details class="avanzado" open={avanzado} onToggle={(ev) => setAvanzado(ev.currentTarget.open)}>
            <summary>Opciones avanzadas</summary>
            <div class="ia-campos">
              <div class="campo">
                <label for={idTokens}>Máximo de tokens de salida</label>
                <input
                  id={idTokens}
                  type="text"
                  inputMode="numeric"
                  autocomplete="off"
                  value={form.maxTokens}
                  aria-describedby={describe(idTokens, errores.max_tokens)}
                  aria-invalid={errores.max_tokens ? "true" : undefined}
                  onInput={(ev) => editar({ maxTokens: ev.currentTarget.value }, ["max_tokens"])}
                />
                <small id={`${idTokens}-d`}>
                  Entre {separaMiles(MIN_TOKENS)} y {separaMiles(MAX_TOKENS)}; puede escribirlo con o sin punto de miles (32.000 o 32000). Súbalo
                  si una respuesta se corta.
                </small>
                {!errores.max_tokens && avisoTokens(form.maxTokens) && (
                  <small class="ia-aviso-campo" role="status">
                    {avisoTokens(form.maxTokens)}
                  </small>
                )}
                <Origen origen={base.origen.max_tokens} />
                <MensajeError id={`${idTokens}-e`} texto={errores.max_tokens} />
              </div>
              <div class="campo">
                <label for={idReintentos}>Reintentos por llamada</label>
                <input
                  id={idReintentos}
                  type="number"
                  inputMode="numeric"
                  min={0}
                  max={MAX_REINTENTOS}
                  step={1}
                  value={form.maxRetries}
                  aria-describedby={describe(idReintentos, errores.max_retries)}
                  aria-invalid={errores.max_retries ? "true" : undefined}
                  onInput={(ev) => editar({ maxRetries: ev.currentTarget.value }, ["max_retries"])}
                />
                <small id={`${idReintentos}-d`}>Entre 0 y {MAX_REINTENTOS}. Veces que se vuelve a intentar una llamada al modelo si falla.</small>
                <Origen origen={base.origen.max_retries} />
                <MensajeError id={`${idReintentos}-e`} texto={errores.max_retries} />
              </div>
              <div class="campo">
                <span class="ia-etiqueta">Instrucciones del modelo</span>
                <div class="ia-prox">
                  <Boton disabled aria-describedby={idProximamente}>
                    Editar instrucciones
                  </Boton>
                  <span id={idProximamente} class="ia-proximamente">
                    Próximamente
                  </span>
                </div>
              </div>
            </div>
          </details>
        </section>

        {generales.length > 0 && (
          <Aviso class="ia-aviso-guardar" tipo="error" titulo="No se pudo guardar">
            {generales.map((g) => (
              <p key={g}>{g}</p>
            ))}
          </Aviso>
        )}
        <div class="ia-guardar">
          <p class="ia-estado" role="status">
            {estado}
          </p>
          <Boton variante="primario" type="submit" cargando={guardando}>
            Guardar cambios
          </Boton>
        </div>
      </form>
      {guardia.destino !== null && (
        <DialogoSalida abierto onQuedarse={guardia.quedarse} onSalir={guardia.salir}>
          <p>Si sale ahora, pierde los cambios que hizo en las preferencias de Inteligencia artificial (proveedor, modelo o modo de Jev): no se aplicaron.</p>
        </DialogoSalida>
      )}
      <DialogoClave
        tipo={claveAbierta}
        existente={claveAbierta === "jev" ? base.jev_key : claveAbierta === "gemini" ? base.gemini_key : base.api_key}
        onCerrar={() => setClaveAbierta(null)}
        onGuardada={claveGuardada}
      />
    </div>
  );
}
