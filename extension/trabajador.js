import { crearPuente, PERMISO_RELATORIA, sondearRelatoria } from "./puente.js";

const puente = crearPuente({
  crearSocket: (url) => {
    const socket = new WebSocket(url);
    socket.binaryType = "arraybuffer";
    return socket;
  },
  descargar: (url, opciones) => fetch(url, opciones),
  sondear: () => sondearRelatoria((url, opciones) => fetch(url, opciones)),
  tienePermiso: () => chrome.permissions.contains({ origins: [PERMISO_RELATORIA] }).catch(() => false),
  almacen: {
    leer: () => chrome.storage.local.get(["servidor", "ficha", "estado", "detalle"]),
    guardar: (parcial) => chrome.storage.local.set(parcial),
  },
  reloj: {
    cada: (ms, fn) => setInterval(fn, ms),
    cancelar: (id) => clearInterval(id),
    luego: (ms, fn) => setTimeout(fn, ms),
  },
  version: chrome.runtime.getManifest().version,
  alCambiarEstado: (estado, detalle) => {
    chrome.storage.local.set({ estado, detalle });
    chrome.action.setBadgeText({ text: estado === "conectada" ? "" : "!" });
  },
});

chrome.runtime.onStartup.addListener(() => puente.conectar());
chrome.runtime.onInstalled.addListener(() => puente.conectar());
chrome.permissions.onAdded.addListener(() => puente.actualizarPermiso());
chrome.permissions.onRemoved.addListener(() => puente.actualizarPermiso());
chrome.alarms.onAlarm.addListener((alarma) => {
  if (alarma.name === "vigilia") puente.conectar();
});

chrome.runtime.onMessage.addListener((mensaje, _remitente, responder) => {
  if (mensaje?.tipo !== "configurar") return false;
  chrome.storage.local
    .get("servidor")
    .then(({ servidor }) =>
      chrome.storage.local.set(servidor === mensaje.servidor ? { servidor } : { servidor: mensaje.servidor, ficha: null }),
    )
    .then(() => puente.conectar(mensaje.contrasena))
    .then(
      () => responder({ ok: true }),
      () => responder({ ok: false }),
    );
  return true;
});

chrome.alarms.get("vigilia").then((alarma) => {
  if (!alarma) chrome.alarms.create("vigilia", { periodInMinutes: 0.5 });
});

puente.conectar();
