import { DETALLE_BLOQUEO, SERVIDOR_POR_DEFECTO } from "./puente.js";

const TEXTOS = {
  conectada: (servidor) => `Conectada a ${servidor}.`,
  conectando: (servidor) => `Conectando con ${servidor}…`,
  sin_contrasena: () => "Escriba la contraseña de judicabot para conectar.",
  rechazada: () => "El servidor rechazó la contraseña.",
  ficha_vencida: () => "El servidor ya no acepta la ficha guardada. Vuelva a escribir la contraseña de judicabot.",
  bloqueada: () => "Demasiados intentos. Espere unos minutos.",
  sin_permiso: (_servidor, detalle) =>
    detalle === DETALLE_BLOQUEO
      ? "Chrome no deja a la extensión leer la relatoría. En chrome://extensions → Detalles → Acceso al sitio, compruebe que www.corteconstitucional.gov.co esté permitido. Si ya lo está, una política de este equipo lo bloquea: pida al administrador que permita esta extensión en ese sitio."
      : "Falta permiso para leer la relatoría. En chrome://extensions → Detalles → Acceso al sitio, permita www.corteconstitucional.gov.co. Si el equipo no lo permite, consulte al administrador.",
  host_no_permitido: (servidor) => `Judicabot no permite la dirección ${servidor}. Verifíquela o pida al administrador que la agregue a ALLOWED_HOSTS.`,
  sin_conexion_inicial: (servidor) => `No se pudo conectar con ${servidor}. Revise la dirección y vuelva a escribir la contraseña.`,
  desconectada: (servidor) => `Sin conexión con ${servidor}; se reintenta sola.`,
};

const formulario = document.getElementById("formulario");
const campoServidor = document.getElementById("servidor");
const campoContrasena = document.getElementById("contrasena");
const boton = document.getElementById("conectar");
const linea = document.getElementById("estado");

async function mostrarEstado() {
  const { servidor, estado, detalle } = await chrome.storage.local.get(["servidor", "estado", "detalle"]);
  const texto = TEXTOS[estado]?.(servidor || SERVIDOR_POR_DEFECTO, detalle) ?? "";
  linea.textContent = estado === "desconectada" && detalle ? `${texto} (${detalle})` : texto;
}

formulario.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  boton.disabled = true;
  try {
    const respuesta = await chrome.runtime.sendMessage({
      tipo: "configurar",
      servidor: new URL(campoServidor.value).origin,
      contrasena: campoContrasena.value,
    });
    if (respuesta?.ok) campoContrasena.value = "";
    else linea.textContent = "No se pudo guardar la configuración. Intente de nuevo.";
  } catch {
    linea.textContent = "No se pudo conectar. Revise la dirección de judicabot e intente de nuevo.";
  } finally {
    boton.disabled = false;
  }
});

chrome.storage.onChanged.addListener((_cambios, area) => {
  if (area === "local") mostrarEstado();
});

const { servidor } = await chrome.storage.local.get("servidor");
campoServidor.value = servidor || SERVIDOR_POR_DEFECTO;
mostrarEstado();
