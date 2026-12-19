export const PREFIJO = "https://www.corteconstitucional.gov.co/relatoria/";
export const URL_VIGENCIA = "https://vigenciaspublicas.ramajudicial.gov.co/Certificados.aspx";
export const DESCARGA_MS = 60_000;
export const LATIDO_MS = 20_000;
export const REINTENTO_MS = 5_000;
export const APERTURA_MS = 15_000;
export const RESPUESTA_LATIDO_MS = 8_000;
export const CLAVE_EN_MEMORIA_MS = 120_000;
export const SERVIDOR_POR_DEFECTO = "https://judicabot.web.vespiridion.org";
export const PERMISO_RELATORIA = `${PREFIJO}*`;
export const SONDEO_MS = 5_000;
export const MARGEN_SONDEO_MS = 2 * SONDEO_MS;
export const DETALLE_BLOQUEO = "bloqueo";

const ESQUEMAS_SOCKET = { "https:": "wss:", "http:": "ws:" };
const LATIDO = JSON.stringify({ tipo: "latido" });
const VACIO = new Uint8Array(0);
const TERMINALES = new Set(["rechazada", "bloqueada", "ficha_vencida", "host_no_permitido", "sin_conexion_inicial"]);
const ERRORES_DESCARGA = {
  permiso: "Falta el permiso de Chrome para leer la relatoría",
  tiempo: "La consulta tardó más de 60 segundos",
  red: "El navegador no pudo descargar la página; revise el acceso al sitio, la conexión, la VPN o los filtros de red",
};
const OPCIONES = Object.freeze({ credentials: "omit", cache: "no-store", redirect: "follow", referrerPolicy: "no-referrer" });
// La página de vigencia está detrás de varios servidores: el GET deja dos cookies de afinidad
// (ApplicationGatewayAffinity y ApplicationGatewayAffinityCORS) y, si el POST no las devuelve, cae en
// otro servidor que no reconoce el formulario y responde un error 500. Por eso, y solo para la vigencia,
// el navegador guarda y devuelve las cookies que esa misma página pone; no hay sesión ni datos personales.
// Sin seguir redirecciones, tampoco en el GET: con las cookies incluidas, seguir una redirección enviaría
// al destino las cookies que el navegador tenga para él antes de poder revisar la dirección.
const OPCIONES_VIGENCIA = Object.freeze({ ...OPCIONES, credentials: "include", redirect: "manual" });

// Las únicas consultas públicas que hace la extensión. Cualquier otra dirección, método o campo se
// rechaza aquí, antes de salir del navegador, aunque lo pida el servidor de judicabot.
export const SERVICIOS = Object.freeze([
  Object.freeze({
    nombre: "relatoria",
    host: "www.corteconstitucional.gov.co",
    prefijo: "/relatoria/",
    metodos: Object.freeze(["GET"]),
  }),
  Object.freeze({
    nombre: "vigencia",
    host: "vigenciaspublicas.ramajudicial.gov.co",
    ruta: "/Certificados.aspx",
    metodos: Object.freeze(["GET", "POST"]),
    // Los tres campos ocultos de la página, abogado (ddlCalidad=1), cédula de ciudadanía
    // (ddlTipoDocumento=1) y el número de cédula. Nada más sale hacia la Rama Judicial.
    campos: Object.freeze({
      __VIEWSTATE: /^[A-Za-z0-9+/=]{1,100000}$/,
      __VIEWSTATEGENERATOR: /^[0-9A-F]{8}$/,
      __EVENTVALIDATION: /^[A-Za-z0-9+/=]{1,20000}$/,
      ddlCalidad: /^1$/,
      ddlTipoDocumento: /^1$/,
      txtDocumento: /^[0-9]{5,10}$/,
      btnTpVigente: /^Generar$/,
    }),
    maxCuerpo: 256_000,
    maxRespuesta: 2_000_000,
    devuelveTipo: true,
  }),
]);

export function servicioDe(url, metodo = "GET") {
  let destino;
  try {
    destino = new URL(url);
  } catch {
    return null;
  }
  if (destino.protocol !== "https:" || destino.username !== "" || destino.password !== "") return null;
  if (destino.pathname.includes("%")) return null;
  const servicio = SERVICIOS.find((s) => s.host === destino.host);
  if (servicio === undefined || !servicio.metodos.includes(metodo)) return null;
  if (servicio.prefijo !== undefined) return destino.pathname.startsWith(servicio.prefijo) ? servicio : null;
  return destino.href === `https://${servicio.host}${servicio.ruta}` ? servicio : null;
}

export function urlPermitida(url) {
  return servicioDe(url)?.nombre === "relatoria";
}

// Devuelve el cuerpo application/x-www-form-urlencoded si el formulario trae exactamente los campos
// del servicio, cada uno con un valor permitido; si no, null.
export function cuerpoPermitido(nombre, formulario) {
  const servicio = SERVICIOS.find((s) => s.nombre === nombre);
  const reglas = servicio?.campos;
  if (reglas === undefined || formulario === null || typeof formulario !== "object" || Array.isArray(formulario)) return null;
  const campos = Object.keys(reglas);
  if (Object.keys(formulario).length !== campos.length || !campos.every((campo) => Object.hasOwn(formulario, campo))) return null;
  if (!campos.every((campo) => typeof formulario[campo] === "string" && reglas[campo].test(formulario[campo]))) return null;
  const cuerpo = new URLSearchParams(campos.map((campo) => [campo, formulario[campo]])).toString();
  return cuerpo.length <= servicio.maxCuerpo ? cuerpo : null;
}

// Qué se descarga y con qué opciones de fetch: [servicio, opciones], o el motivo del rechazo.
export function prepararPedido(mensaje) {
  if (mensaje.tipo === "pedido") {
    // El mensaje de la versión 1.0.0: solo páginas de la relatoría, siempre con GET.
    const servicio = servicioDe(mensaje.url, "GET");
    return servicio?.nombre === "relatoria" ? [servicio, { ...OPCIONES }] : "URL fuera de la relatoría";
  }
  const { servicio: nombre, url, metodo, formulario } = mensaje;
  const servicio = metodo === "GET" || metodo === "POST" ? servicioDe(url, metodo) : null;
  if (servicio === null || servicio.nombre !== nombre) return "pedido fuera de los servicios permitidos";
  const opciones = servicio.nombre === "vigencia" ? OPCIONES_VIGENCIA : OPCIONES;
  if (metodo === "GET") return formulario == null ? [servicio, { ...opciones }] : "formulario no permitido";
  const cuerpo = cuerpoPermitido(nombre, formulario);
  if (cuerpo === null) return "formulario no permitido";
  return [
    servicio,
    {
      ...opciones,
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: cuerpo,
      // Sin seguir redirecciones: un 307 o un 308 reenviaría el formulario a otra dirección antes de revisarla.
      redirect: "manual",
    },
  ];
}

// "legible", "bloqueada" (la petición llega pero el navegador no deja leer la respuesta: acceso al sitio retenido o
// una política del equipo, que `permissions.contains` no refleja) o "inalcanzable". La Corte no envía cabeceras CORS,
// así que sin permiso de host `fetch` falla como en un corte de red, y solo la misma petición en `no-cors` sí llega.
// La primera no sigue redirecciones (con permiso, una redirección ya cuenta como lectura); `no-cors` exige seguirlas.
export async function sondearRelatoria(descargar) {
  try {
    await descargar(PREFIJO, { ...OPCIONES, redirect: "manual", signal: AbortSignal.timeout(SONDEO_MS) });
    return "legible";
  } catch (error) {
    if (error?.name === "TimeoutError") return "inalcanzable";
  }
  try {
    await descargar(PREFIJO, { ...OPCIONES, mode: "no-cors", signal: AbortSignal.timeout(SONDEO_MS) });
    return "bloqueada";
  } catch {
    return "inalcanzable";
  }
}

export function urlSocket(servidor) {
  const destino = new URL("/api/extension", servidor);
  const esquema = ESQUEMAS_SOCKET[destino.protocol];
  if (!esquema) throw new Error(`El servidor debe empezar por https:// o http://: ${servidor}`);
  destino.protocol = esquema;
  return destino.href;
}

export function armarEntrega(id, codigo, cuerpo, detalle, extra = {}) {
  const cabecera = new TextEncoder().encode(JSON.stringify({ id, codigo, detalle, ...extra }) + "\n");
  const entrega = new Uint8Array(cabecera.length + cuerpo.length);
  entrega.set(cabecera);
  entrega.set(cuerpo, cabecera.length);
  return entrega;
}

export function crearPuente({
  crearSocket,
  descargar,
  almacen,
  reloj,
  version,
  alCambiarEstado,
  tienePermiso = async () => true,
  sondear = async () => "legible",
}) {
  let actual = null;
  let reintentoPendiente = false;
  let turno = 0;
  let enCurso = null;
  let clave = null;
  let venceClave = null;
  let bloqueada = false;
  let sondeo = null;

  const vivo = () => actual !== null && actual.socket.readyState <= 1;

  function cancelar(conexion, campo) {
    if (conexion[campo] !== null) reloj.cancelar(conexion[campo]);
    conexion[campo] = null;
  }

  function olvidarClave() {
    clave = null;
    if (venceClave !== null) reloj.cancelar(venceClave);
    venceClave = null;
  }

  function soltar() {
    if (actual === null) return;
    const conexion = actual;
    actual = null;
    cancelar(conexion, "latido");
    cancelar(conexion, "plazo");
    conexion.socket.close();
  }

  function perder(conexion) {
    if (actual !== conexion) return;
    soltar();
    alCambiarEstado("desconectada", "");
    reintentar();
  }

  function sondearUnaVez() {
    sondeo ??= Promise.resolve()
      .then(sondear)
      .catch(() => "inalcanzable")
      .finally(() => {
        sondeo = null;
      });
    return sondeo;
  }

  function publicarAcceso(conexion = actual) {
    if (conexion?.lista && actual === conexion) alCambiarEstado(bloqueada ? "sin_permiso" : "conectada", bloqueada ? DETALLE_BLOQUEO : "");
  }

  async function actualizarPermiso(conexion = actual, comprobar = false) {
    if (!conexion?.lista) return;
    const permitido = await tienePermiso();
    if (!permitido) bloqueada = false;
    else if (comprobar || bloqueada) {
      const lectura = await sondearUnaVez();
      if (lectura === "bloqueada") bloqueada = true;
      else if (lectura === "legible" || comprobar) bloqueada = false;
    }
    if (actual !== conexion) return;
    if (!permitido) alCambiarEstado("sin_permiso", "");
    else publicarAcceso(conexion);
  }

  function reintentar() {
    if (reintentoPendiente) return;
    reintentoPendiente = true;
    reloj.luego(REINTENTO_MS, () => {
      reintentoPendiente = false;
      conectar();
    });
  }

  async function traer(mensaje) {
    const preparado = prepararPedido(mensaje);
    if (typeof preparado === "string") return [null, VACIO, preparado];
    const [servicio, opciones] = preparado;
    const legado = mensaje.tipo === "pedido";
    const inicio = Date.now();
    try {
      if (servicio.nombre === "relatoria" && (bloqueada || !(await tienePermiso()))) {
        return [null, VACIO, ERRORES_DESCARGA.permiso, { causa: "permiso" }];
      }
      const respuesta = await descargar(mensaje.url, { ...opciones, signal: AbortSignal.timeout(DESCARGA_MS) });
      if (respuesta.type === "opaqueredirect" || servicioDe(respuesta.url)?.nombre !== servicio.nombre) {
        return [null, VACIO, legado ? "redirección fuera de la relatoría" : "redirección no permitida"];
      }
      const tope = servicio.maxRespuesta;
      if (tope !== undefined && Number(respuesta.headers?.get("content-length") ?? 0) > tope) {
        return [null, VACIO, "respuesta demasiado grande"];
      }
      const cuerpo = new Uint8Array(await respuesta.arrayBuffer());
      if (tope !== undefined && cuerpo.length > tope) return [null, VACIO, "respuesta demasiado grande"];
      const extra = servicio.devuelveTipo ? { tipo: respuesta.headers?.get("content-type") ?? null } : {};
      return [respuesta.status, cuerpo, "", extra];
    } catch (error) {
      let causa = error?.name === "TimeoutError" ? "tiempo" : "red";
      const cabe = Date.now() - inicio <= DESCARGA_MS - MARGEN_SONDEO_MS;
      if (causa === "red" && servicio.nombre === "relatoria" && cabe && (await sondearUnaVez()) === "bloqueada") {
        bloqueada = true;
        publicarAcceso();
        causa = "permiso";
      }
      return [null, VACIO, ERRORES_DESCARGA[causa], { causa }];
    }
  }

  async function atender(socket, mensaje) {
    const [codigo, cuerpo, detalle, extra] = await traer(mensaje);
    if (socket.readyState === 1) socket.send(armarEntrega(mensaje.id, codigo, cuerpo, detalle, extra));
  }

  async function abrir(mio, manual) {
    const { servidor, ficha, estado, detalle } = await almacen.leer();
    if (mio !== turno) return;
    const conClave = clave !== null;
    if (!manual && !conClave && TERMINALES.has(estado)) {
      alCambiarEstado(estado, detalle ?? "");
      return;
    }
    if (!conClave && typeof ficha !== "string") {
      alCambiarEstado("sin_contrasena", "");
      return;
    }
    alCambiarEstado("conectando", "");
    let socket;
    try {
      socket = crearSocket(urlSocket(servidor || SERVIDOR_POR_DEFECTO));
    } catch {
      alCambiarEstado("desconectada", "");
      return reintentar();
    }
    const conexion = { socket, latido: null, plazo: null, lista: false };
    actual = conexion;
    conexion.plazo = reloj.luego(APERTURA_MS, () => perder(conexion));
    socket.onopen = () => {
      if (actual !== conexion) return;
      socket.send(JSON.stringify({ tipo: "hola", version, ...(conClave ? { contrasena: clave } : { ficha }) }));
    };
    socket.onmessage = (evento) => {
      if (actual !== conexion || typeof evento.data !== "string") return;
      let mensaje;
      try {
        mensaje = JSON.parse(evento.data);
      } catch {
        return;
      }
      if (!conexion.lista && mensaje?.tipo === "listo" && typeof mensaje.ficha === "string") {
        cancelar(conexion, "plazo");
        conexion.lista = true;
        olvidarClave();
        almacen.guardar({ ficha: mensaje.ficha });
        actualizarPermiso(conexion, true);
        conexion.latido = reloj.cada(LATIDO_MS, () => {
          if (actual !== conexion) return;
          if (socket.readyState !== 1 || conexion.plazo !== null) return perder(conexion);
          if (mensaje.latido === true) conexion.plazo = reloj.luego(RESPUESTA_LATIDO_MS, () => perder(conexion));
          socket.send(LATIDO);
        });
      } else if (conexion.lista && mensaje?.tipo === "latido") {
        cancelar(conexion, "plazo");
      } else if (conexion.lista && (mensaje?.tipo === "pedido" || mensaje?.tipo === "pedir")) {
        atender(socket, mensaje);
      }
    };
    socket.onerror = () => perder(conexion);
    socket.onclose = (evento) => {
      if (actual !== conexion) return;
      soltar();
      if (evento.code === 4401) {
        olvidarClave();
        const usandoClave = conClave && !conexion.lista;
        if (!usandoClave) almacen.guardar({ ficha: null });
        alCambiarEstado(usandoClave ? "rechazada" : "ficha_vencida", "");
      } else if (evento.code === 4429) {
        olvidarClave();
        alCambiarEstado("bloqueada", "");
      } else if (evento.code === 4403) {
        olvidarClave();
        alCambiarEstado("host_no_permitido", "");
      } else {
        alCambiarEstado("desconectada", "");
        reintentar();
      }
    };
  }

  async function conectar(contrasena) {
    const manual = contrasena !== undefined;
    if (!manual) {
      if (vivo()) return actualizarPermiso();
      if (enCurso) return enCurso;
    } else {
      olvidarClave();
      if (contrasena) {
        clave = contrasena;
        venceClave = reloj.luego(CLAVE_EN_MEMORIA_MS, () => {
          olvidarClave();
          ++turno;
          enCurso = null;
          soltar();
          alCambiarEstado("sin_conexion_inicial", "");
        });
      }
    }
    const mio = ++turno;
    soltar();
    enCurso = abrir(mio, manual);
    try {
      await enCurso;
    } finally {
      if (mio === turno) enCurso = null;
    }
  }

  return { conectar, actualizarPermiso, abierto: () => actual?.lista === true && actual.socket.readyState === 1 };
}
