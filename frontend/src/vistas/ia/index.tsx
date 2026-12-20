import type { ComponentChildren } from "preact";
import { useEffect, useId, useRef, useState } from "preact/hooks";
import { api, esAbortado, mensajeDeError } from "../../api";
import type { ModoJev, PreferenciasIa, ProveedorVista, ProveedoresEstado, RazonamientoGemini } from "../../api/contrato";
import { cargarEstadoServidor, claveDe, estadoServidor, mostrarToast, nombreModelo, porcentaje } from "../../estado";
import { Aviso, Boton, Cargando, DialogoSalida } from "../../ui";
import {
  aCuerpo,
  aFormulario,
  avisoTokens,
  CAMPOS_AVANZADOS,
  conservarEdiciones,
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
import { AvisoEsfuerzo } from "./AvisoEsfuerzo";
import { Origen } from "./Origen";
import { Proveedores } from "./Proveedores";
import { Tarjetas } from "./Tarjetas";
import "./estilos.css";

const describe = (id: string, error?: string) => (error ? `${id}-d ${id}-e` : `${id}-d`);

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
  const [prov, setProv] = useState<ProveedoresEstado | null>(null);
  const idUmbral = useId();
  const idTokens = useId();
  const idReintentos = useId();
  const idEsfuerzo = useId();
  const idModelo = useId();
  const idModeloGemini = useId();
  const idNivel = useId();
  const idModo = useId();
  const idProximamente = useId();
  const idMod = useId();

  useEffect(() => {
    const controlador = new AbortController();
    setErrorCarga(null);
    Promise.all([api.get<PreferenciasIa>("/api/ia", { signal: controlador.signal }), api.get<ProveedoresEstado>("/api/ia/proveedores", { signal: controlador.signal })]).then(
      ([datos, proveedores]) => {
        setBase(datos);
        setForm(aFormulario(datos));
        setProv(proveedores);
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
      void api.get<ProveedoresEstado>("/api/ia/proveedores").then(setProv, () => undefined);
    } catch (err) {
      const { campos, generales: otros } = leerErrorServidor(err, "No se pudieron guardar las preferencias.");
      setErrServidor(campos);
      setGenerales(otros);
      mostrarErrores(campos);
    } finally {
      setGuardando(false);
    }
  };

  const cambioProveedores = (nuevo: ProveedoresEstado) => {
    setProv(nuevo);
    void cargarEstadoServidor(true);
  };

  const restablecer = async () => {
    try {
      const nuevo = await api.post<ProveedoresEstado>("/api/ia/restablecer", {});
      const ia = await api.get<PreferenciasIa>("/api/ia");
      setProv(nuevo);
      setForm((f) => (f && base ? conservarEdiciones(f, base, ia) : aFormulario(ia)));
      setBase(ia);
      void cargarEstadoServidor(true);
      mostrarToast("Se restablecieron los ajustes: ahora rige lo que fija la administración.", { tipo: "ok" });
    } catch (err) {
      mostrarToast(leerErrorServidor(err, "No se pudieron restablecer los ajustes.").generales.join(" "), { tipo: "error" });
    }
  };

  const cabecera = <p class="sub">Quién redacta los borradores y con qué clave.</p>;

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

  if (!base || !form || !prov) {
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
  const activo: ProveedorVista = prov.redaccion.proveedores.find((p) => p.id === prov.redaccion.activo) ?? prov.redaccion.proveedores[0]!;
  const jevActivo: ProveedorVista = prov.jev.proveedores.find((p) => p.id === prov.jev.activo) ?? prov.jev.proveedores[0]!;
  const esGemini = activo.tipo === "gemini";
  const riesgoEsfuerzo = esGemini ? undefined : base.guia_esfuerzo[activo.modelo ?? form.modelo]?.riesgos[form.effort];
  const estado = cambios ? "Hay cambios sin guardar." : guardado ? "Cambios guardados." : "";
  const jevListo = jevActivo.estado === "lista" || jevActivo.estado === "rechazada";
  const servidor = estadoServidor.value;
  const sinClaveActiva = servidor !== null && !claveDe(servidor, esGemini ? "gemini" : "anthropic");

  const filaSelector = (id: string, etiqueta: string, ayuda: string, opciones: { valor: string; texto: string }[], valor: string, campos: CampoForm[], onCambio: (v: string) => void, origen?: ComponentChildren) => (
    <div class="campo ia-razonamiento">
      <label for={id}>{etiqueta}</label>
      <select id={id} value={valor} aria-describedby={describe(id, errores[campos[0]!])} aria-invalid={errores[campos[0]!] ? "true" : undefined} onChange={(ev) => onCambio(ev.currentTarget.value)}>
        {opciones.map((o) => (
          <option key={o.valor} value={o.valor}>
            {o.texto}
          </option>
        ))}
      </select>
      <small id={`${id}-d`}>{ayuda}</small>
      {origen}
      <MensajeError id={`${id}-e`} texto={errores[campos[0]!]} />
    </div>
  );

  return (
    <div data-vista="ia" class="ia">
      {cabecera}
      {base.aviso && (
        <Aviso tipo="alerta" titulo="Archivo de preferencias">
          {base.aviso}
        </Aviso>
      )}
      <form ref={raiz} onSubmit={guardar} noValidate>
        <Proveedores estado={prov} base={base} onCambio={cambioProveedores} onRestablecer={restablecer} />

        <section class="ia-sec" aria-labelledby={`${idMod}-t`}>
          <h2 id={`${idMod}-t`}>{esGemini ? "Modelo de Gemini" : "Modelo de Anthropic"}</h2>
          <p class="sub">
            {sinClaveActiva && `Todavía no hay una clave lista para ${esGemini ? "Gemini" : "Anthropic"}: estas opciones rigen en cuanto la haya. `}Vale para el proveedor que redacta ahora. Las opciones del otro proveedor se guardan y
            vuelven cuando lo elija.
          </p>
          {activo.modelo ? (
            <Aviso class="prov-modelo-fijo" tipo="info" titulo={`«${activo.nombre}» fija el modelo ${nombreModelo(activo.modelo)}`}>
              Mientras este proveedor esté en uso, rige ese modelo. Para otro modelo, quite el proveedor y vuelva a agregarlo.
            </Aviso>
          ) : esGemini ? (
            sinModelosGemini ? (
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
              </>
            )
          ) : sinModelos ? (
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
            </>
          )}
          {esGemini
            ? filaSelector(
                idNivel,
                "Nivel de razonamiento",
                `Solo los niveles que admite ${nombreModelo(activo.modelo ?? form.modeloGemini)}. Más razonamiento piensa más a fondo, pero tarda más y cuesta más.`,
                NIVELES_GEMINI.filter((o) => nivelesDe(base, activo.modelo ?? form.modeloGemini).includes(o.valor)).map((o) => ({ valor: o.valor, texto: o.texto })),
                form.razonamiento,
                ["razonamiento"],
                (v) => editar({ razonamiento: v as RazonamientoGemini }, ["razonamiento"]),
                <Origen origen={base.origen["gemini.razonamiento"]} />,
              )
            : filaSelector(
                idEsfuerzo,
                "Esfuerzo de razonamiento",
                "Más esfuerzo razona más a fondo, pero tarda más y cuesta más.",
                ESFUERZOS.map((o) => ({ valor: o.valor, texto: o.texto })),
                form.effort,
                ["effort"],
                (v) => editar({ effort: v as Formulario["effort"] }, ["effort"]),
                <>
                  {riesgoEsfuerzo && (
                    <AvisoEsfuerzo
                      riesgo={riesgoEsfuerzo}
                      onUsar={() => {
                        editar({ effort: riesgoEsfuerzo.alternativa }, ["effort"]);
                        document.getElementById(idEsfuerzo)?.focus();
                      }}
                    />
                  )}
                  <Origen origen={base.origen.effort} />
                </>,
              )}
        </section>

        <section class="ia-sec" aria-labelledby={`${idModo}-t`}>
          <h2 id={`${idModo}-t`}>Jev, segunda opinión: modo</h2>
          <p class="sub" id={`${idModo}-d`}>
            Verifica los roles de los documentos y los datos del fallo de primera instancia. Nunca decide el sentido del fallo. El modo rige cuando se lee el expediente (al crear el caso o con «Volver a leer el
            expediente», en Documentos): los casos ya leídos no cambian hasta entonces. La clave se elige arriba, en Mis proveedores.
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
                Con Jev encendido se envían a TypeSafe AI fragmentos del expediente: la cabecera de cada documento y la cola del fallo de primera instancia, nunca el expediente completo.{" "}
                {jevListo
                  ? `Se consulta con ${jevActivo.origen === "administracion" ? "la clave que configuró la administración" : `su propia clave («${jevActivo.nombre}»)`}. `
                  : "Todavía no hay una clave de Jev lista, así que no se le consulta aunque esté encendido. "}
                Antes de usarlo con casos reales, confirme que sus términos cumplen el artículo 8.6 del Acuerdo PCSJA24-12243.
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
          <p>Si sale ahora, pierde los cambios que hizo en las preferencias de Inteligencia artificial (modelo o modo de Jev): no se aplicaron.</p>
        </DialogoSalida>
      )}
    </div>
  );
}
