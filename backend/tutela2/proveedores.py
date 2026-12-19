from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from tutela2 import config as cfgmod
from tutela2.models import limpiar_control

log = logging.getLogger("tutela2.proveedores")

Grupo = Literal["redaccion", "jev"]
Estado = Literal["lista", "sin_clave", "invalida", "ilegible", "rechazada"]
Origen = Literal["administracion", "propio"]

TIPOS = ("anthropic", "gemini", "jev")
TIPOS_REDACCION = ("anthropic", "gemini")
NOMBRES = {"anthropic": "Anthropic", "gemini": "Gemini (Google)", "jev": "Jev (TypeSafe AI)"}
CORTOS = {"anthropic": "Anthropic", "gemini": "Gemini", "jev": "Jev"}
VARIABLE_CLAVE = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "jev": "JEV_API_KEY"}
VARIABLE_ARCHIVO = {tipo: f"{variable}_FILE" for tipo, variable in VARIABLE_CLAVE.items()}
VARIABLE_PROVEEDOR = "TUTELA2_PROVEEDOR_LLM"
VARIABLE_PROPIOS = "TUTELA2_PROVEEDORES_PROPIOS"
VARIABLE_MODELO_JEV = "TUTELA2_JEV_MODELO"
PREFIJO_CLAVE_ANTHROPIC = "sk-ant-"

MAX_CLAVE = 1024
MAX_BYTES_ARCHIVO = 4096
MAX_PROPIOS = 6
MAX_NOMBRE = 40
CLAVE_VALIDA = re.compile(r"[\x21-\x7e]+")
MODELO_JEV_VALIDO = re.compile(r"[A-Za-z0-9._:/-]{1,80}")

_CERROJO = threading.RLock()
_PROPIOS: dict[str, "Propio"] = {}
_ACTIVO: dict[str, str | None] = {"redaccion": None, "jev": None}
_RECHAZADAS: dict[str, str] = {}
_CACHE_ARCHIVOS: dict[str, tuple[tuple[int, int, int], "ClaveAdmin"]] = {}
_AVISADAS: set[str] = set()


def clave_valida(clave: str) -> bool:
    return CLAVE_VALIDA.fullmatch(clave) is not None


def grupo_de(tipo: str) -> Grupo:
    return "jev" if tipo == "jev" else "redaccion"


def _huella(clave: str) -> str:
    return hashlib.sha256(clave.encode("utf-8", "replace")).hexdigest()[:16]


def _avisar_una_vez(clave: str, texto: str, *args: object) -> None:
    with _CERROJO:
        if clave in _AVISADAS:
            return
        _AVISADAS.add(clave)
    log.warning(texto, *args)


class ErrorProveedor(Exception):
    """Un cambio en la lista de proveedores que no se puede hacer; ``estado`` es el código HTTP y el mensaje ya está en español."""

    def __init__(self, estado: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.estado = estado


@dataclass(frozen=True)
class ClaveAdmin:
    estado: Literal["lista", "sin_clave", "invalida", "ilegible"]
    fuente: Literal["env", "archivo"] | None
    clave: str | None = field(default=None, repr=False)

    @property
    def huella(self) -> str | None:
        return _huella(self.clave) if self.clave else None


def _interpretar_archivo(ruta: Path, st: os.stat_result) -> ClaveAdmin:
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES_ARCHIVO:
        return ClaveAdmin("ilegible", "archivo")
    try:
        texto = ruta.read_bytes().decode("utf-8-sig").strip()
    except FileNotFoundError:
        return ClaveAdmin("sin_clave", "archivo")
    except (OSError, UnicodeDecodeError):
        return ClaveAdmin("ilegible", "archivo")
    if not texto or len(texto) > MAX_CLAVE:
        return ClaveAdmin("ilegible", "archivo")
    if not clave_valida(texto):
        return ClaveAdmin("invalida", "archivo", texto)
    return ClaveAdmin("lista", "archivo", texto)


def _desde_archivo(ruta: str) -> ClaveAdmin:
    destino = Path(ruta)
    try:
        st = destino.stat()
    except FileNotFoundError:
        return ClaveAdmin("sin_clave", "archivo")
    except OSError:
        return ClaveAdmin("ilegible", "archivo")
    firma = (st.st_ino, st.st_mtime_ns, st.st_size)
    with _CERROJO:
        previo = _CACHE_ARCHIVOS.get(ruta)
    if previo is not None and previo[0] == firma:
        return previo[1]
    resultado = _interpretar_archivo(destino, st)
    with _CERROJO:
        _CACHE_ARCHIVOS[ruta] = (firma, resultado)
    return resultado


def clave_admin(tipo: str) -> ClaveAdmin:
    """La clave que provee la administración para ``tipo``: ``X_FILE`` manda sobre ``X`` (el archivo se relee en cada uso)."""
    ruta = os.environ.get(VARIABLE_ARCHIVO[tipo], "").strip()
    if ruta:
        if os.environ.get(VARIABLE_CLAVE[tipo], "").strip():
            _avisar_una_vez(
                f"ambas-{tipo}", "%s y %s están definidas: manda el archivo y se ignora la variable.", VARIABLE_ARCHIVO[tipo], VARIABLE_CLAVE[tipo]
            )
        return _desde_archivo(ruta)
    clave = os.environ.get(VARIABLE_CLAVE[tipo], "").strip()
    if not clave:
        return ClaveAdmin("sin_clave", None)
    if not clave_valida(clave):
        return ClaveAdmin("invalida", "env", clave)
    return ClaveAdmin("lista", "env", clave)


@dataclass
class Propio:
    id: str
    grupo: Grupo
    tipo: str
    nombre: str
    modelo: str | None
    clave: str = field(repr=False)
    huella_rechazada: str | None = field(default=None, repr=False)

    @property
    def estado(self) -> Estado:
        return "rechazada" if self.huella_rechazada == _huella(self.clave) else "lista"


@dataclass(frozen=True)
class Resolucion:
    """La clave que se usaría ahora para ``tipo``: la del proveedor propio elegido o, si no, la de la administración."""

    tipo: str
    estado: Estado
    origen: Origen
    id: str
    nombre: str
    fuente: Literal["env", "archivo"] | None = None
    modelo: str | None = None
    clave: str | None = field(default=None, repr=False)

    @property
    def usable(self) -> bool:
        return self.estado in ("lista", "rechazada")


def id_admin(tipo: str) -> str:
    return f"admin-{tipo}"


def propios_permitidos() -> bool:
    valor = os.environ.get(VARIABLE_PROPIOS, "").strip().lower()
    if valor in ("", "permitidos"):
        return True
    _avisar_una_vez("propios", "%s no vale «permitidos»: no se admiten proveedores propios en este servidor.", VARIABLE_PROPIOS)
    return False


def activo(grupo: Grupo) -> Propio | None:
    with _CERROJO:
        id_ = _ACTIVO[grupo]
        propio = _PROPIOS.get(id_) if id_ else None
        if id_ and propio is None:
            _ACTIVO[grupo] = None
        return propio


def propios(grupo: Grupo | None = None) -> list[Propio]:
    with _CERROJO:
        return [p for p in _PROPIOS.values() if grupo is None or p.grupo == grupo]


def _estado_admin(tipo: str, ca: ClaveAdmin) -> Estado:
    with _CERROJO:
        if ca.estado == "lista" and _RECHAZADAS.get(tipo) == ca.huella:
            return "rechazada"
    return ca.estado


def estado_admin(tipo: str) -> tuple[Estado, ClaveAdmin]:
    ca = clave_admin(tipo)
    return _estado_admin(tipo, ca), ca


def resolver(tipo: str) -> Resolucion:
    propio = activo(grupo_de(tipo))
    if propio is not None and propio.tipo == tipo:
        return Resolucion(tipo, propio.estado, "propio", propio.id, propio.nombre, None, propio.modelo, propio.clave)
    estado, ca = estado_admin(tipo)
    return Resolucion(tipo, estado, "administracion", id_admin(tipo), NOMBRES[tipo], ca.fuente, None, ca.clave)


def clave_lista(tipo: str) -> bool:
    return resolver(tipo).usable


def estado_jev() -> tuple[bool, bool]:
    """(clave utilizable, hay una clave pero no es válida) de la clave de Jev que se usaría ahora."""
    r = resolver("jev")
    return r.usable, r.estado == "invalida"


def registrar_rechazo(tipo: str) -> None:
    """El proveedor respondió 401/403 a la clave que se usaba: se recuerda en memoria hasta que la clave cambie o se reinicie el servidor."""
    r = resolver(tipo)
    if r.clave is None:
        return
    with _CERROJO:
        if r.origen == "propio":
            propio = _PROPIOS.get(r.id)
            if propio is not None:
                propio.huella_rechazada = _huella(r.clave)
        else:
            _RECHAZADAS[tipo] = _huella(r.clave)


def secretos() -> list[str]:
    """Los valores de clave que hay que tachar de cualquier texto técnico: las de la administración y las propias."""
    valores: list[str] = []
    for tipo in TIPOS:
        crudo = os.environ.get(VARIABLE_CLAVE[tipo], "")
        valores += [crudo, crudo.strip(), clave_admin(tipo).clave or ""]
    with _CERROJO:
        valores += [p.clave for p in _PROPIOS.values()]
    return sorted({v for v in valores if len(v) >= 8}, key=len, reverse=True)


def modelo_jev() -> str | None:
    """El modelo de Jev que rige: el del proveedor propio elegido o ``TUTELA2_JEV_MODELO``; ``None`` deja el del caso."""
    propio = activo("jev")
    if propio is not None and propio.modelo:
        return propio.modelo
    valor = os.environ.get(VARIABLE_MODELO_JEV, "").strip()
    if not valor:
        return None
    if MODELO_JEV_VALIDO.fullmatch(valor) is None:
        _avisar_una_vez("modelo-jev", "%s no es un nombre de modelo válido: se usa el del caso.", VARIABLE_MODELO_JEV)
        return None
    return valor


def _clave_larga(tipo: str) -> str:
    return f"La clave de {CORTOS[tipo]} es demasiado larga (admite hasta {MAX_CLAVE} caracteres): copie solo la clave, sin el resto del texto."


def validar_clave(tipo: str, texto: str) -> str:
    clave = texto.strip()
    corto = CORTOS[tipo]
    if not clave:
        raise ErrorProveedor(422, f"La clave de {corto} no puede estar vacía.")
    if len(clave) > MAX_CLAVE:
        raise ErrorProveedor(422, _clave_larga(tipo))
    if not clave_valida(clave):
        raise ErrorProveedor(422, f"La clave de {corto} solo admite caracteres ASCII visibles, sin espacios ni saltos de línea.")
    if tipo == "anthropic" and not clave.startswith(PREFIJO_CLAVE_ANTHROPIC) and not os.environ.get("ANTHROPIC_BASE_URL", "").strip():
        raise ErrorProveedor(
            422, f"La clave de Anthropic debe empezar por «{PREFIJO_CLAVE_ANTHROPIC}». Copie la clave completa desde la consola de Anthropic."
        )
    return clave


def _validar_nombre(texto: str | None, tipo: str) -> str:
    nombre = limpiar_control(texto or "").strip()
    if len(nombre) > MAX_NOMBRE:
        raise ErrorProveedor(422, f"El nombre admite hasta {MAX_NOMBRE} caracteres.")
    return nombre or ("Mi clave de Jev" if tipo == "jev" else f"{CORTOS[tipo]} (propio)")


def _validar_modelo(texto: str | None, tipo: str) -> str | None:
    modelo = (texto or "").strip()
    if not modelo:
        return None
    if tipo == "jev":
        if MODELO_JEV_VALIDO.fullmatch(modelo) is None:
            raise ErrorProveedor(422, "El modelo de Jev solo admite letras, números y . _ : / - (hasta 80 caracteres).")
        return modelo
    permitidos = cfgmod.modelos_permitidos(tipo)
    if modelo not in permitidos:
        raise ErrorProveedor(422, f"Modelo no permitido: {modelo[:80]}. Modelos permitidos: {', '.join(permitidos) or 'ninguno'}.")
    return modelo


def agregar(tipo: str, clave: str, nombre: str | None = None, modelo: str | None = None, *, id: str | None = None) -> Propio:
    """Agrega (o, con un ``id`` que ya existe, reemplaza la clave de) un proveedor propio y lo deja elegido.

    La clave solo queda en la memoria de este proceso."""
    if tipo not in TIPOS:
        raise ErrorProveedor(422, "El tipo de proveedor no existe.")
    if not propios_permitidos():
        raise ErrorProveedor(403, "La administración no permite agregar proveedores propios en este servidor.")
    valida = validar_clave(tipo, clave)
    with _CERROJO:
        previo = _PROPIOS.get(id) if id else None
        if previo is None and len(_PROPIOS) >= MAX_PROPIOS:
            raise ErrorProveedor(409, f"Ya hay {MAX_PROPIOS} proveedores propios: quite uno para agregar otro.")
        if previo is not None and previo.tipo != tipo:
            raise ErrorProveedor(409, "Ese proveedor es de otro tipo.")
        nuevo = Propio(
            id=id or f"propio-{secrets.token_hex(4)}",
            grupo=grupo_de(tipo),
            tipo=tipo,
            nombre=_validar_nombre(nombre, tipo) if nombre or previo is None else previo.nombre,
            modelo=_validar_modelo(modelo, tipo) if modelo is not None or previo is None else previo.modelo,
            clave=valida,
        )
        _PROPIOS[nuevo.id] = nuevo
        _ACTIVO[nuevo.grupo] = nuevo.id
        return nuevo


def quitar(id: str) -> Propio:
    if id.startswith("admin-"):
        raise ErrorProveedor(403, "El proveedor de la administración no se puede quitar desde la aplicación.")
    with _CERROJO:
        propio = _PROPIOS.pop(id, None)
        if propio is None:
            raise ErrorProveedor(404, "Ese proveedor no existe.")
        if _ACTIVO[propio.grupo] == id:
            _ACTIVO[propio.grupo] = None
        return propio


def elegir_propio(id: str) -> Propio:
    with _CERROJO:
        propio = _PROPIOS.get(id)
        if propio is None:
            raise ErrorProveedor(404, "Ese proveedor no existe.")
        _ACTIVO[propio.grupo] = id
        return propio


def elegir_administracion(grupo: Grupo) -> None:
    with _CERROJO:
        _ACTIVO[grupo] = None


def reiniciar() -> None:
    """Olvida los proveedores propios, las claves rechazadas y la caché de archivos (lo que pasa al reiniciar el servidor; también entre pruebas)."""
    with _CERROJO:
        _PROPIOS.clear()
        _ACTIVO.update({"redaccion": None, "jev": None})
        _RECHAZADAS.clear()
        _CACHE_ARCHIVOS.clear()
        _AVISADAS.clear()


def con_proveedor_propio(prefs: Any) -> Any:
    """``prefs`` con el tipo y el modelo del proveedor propio elegido encima (si lo hay); no toca lo guardado ni las variables."""
    propio = activo("redaccion")
    if propio is None:
        return prefs
    cambios: dict[str, Any] = {"proveedor": propio.tipo}
    if propio.modelo and propio.tipo == "gemini":
        cambios["gemini"] = prefs.gemini.model_copy(update={"modelo": propio.modelo})
    elif propio.modelo:
        cambios["modelo"] = propio.modelo
    return prefs.model_copy(update=cambios)


def describir(estado: Estado, tipo: str, origen: Origen) -> str | None:
    """El texto, en español, de un estado que no es «lista»; ``None`` con la clave lista."""
    corto = CORTOS[tipo]
    if estado == "lista":
        return None
    if origen == "propio":
        return f"{corto} rechazó esta clave. Quite este proveedor o reemplácelo por otro."
    if estado == "sin_clave":
        return f"La administración todavía no configuró la clave de {corto}. Avise al administrador del sistema, o agregue su propio proveedor."
    if estado == "invalida":
        return (
            f"La clave que configuró la administración para {corto} no es válida (tiene espacios, saltos de línea o caracteres que no se admiten). "
            "Avise al administrador del sistema."
        )
    if estado == "ilegible":
        return f"La administración configuró la clave de {corto} en un archivo que no se puede leer. Avise al administrador del sistema."
    return f"{corto} rechazó la clave que configuró la administración. Avise al administrador del sistema."


def resumen_admin(archivo_preferencias: Path | None = None) -> dict[str, Any]:
    """Lo que provee la administración, sin ninguna clave: para ``tutela2 proveedores`` y para el registro del arranque."""
    from tutela2 import preferencias as pref

    defecto = pref.proveedor_de_la_administracion()

    def entrada(tipo: str) -> dict[str, Any]:
        estado, ca = estado_admin(tipo)
        return {"id": id_admin(tipo), "tipo": tipo, "origen": ca.fuente, "estado": estado, "predeterminado": tipo == defecto}

    tipos = [defecto] + [t for t in TIPOS_REDACCION if t != defecto and clave_admin(t).estado != "sin_clave"]
    ajustes = pref.ajustes_guardados(archivo_preferencias) if archivo_preferencias is not None else []
    return {
        "version": 1,
        "redaccion": {"predeterminado": id_admin(defecto), "proveedores": [entrada(t) for t in tipos]},
        "jev": {"predeterminado": id_admin("jev"), "proveedores": [{**entrada("jev"), "predeterminado": True}]},
        "propios_permitidos": propios_permitidos(),
        "ajustes_guardados": [{"campo": a.campo, "rige": a.rige} for a in ajustes],
    }


def registrar_arranque(archivo_preferencias: Path | None = None) -> None:
    """Una línea en el registro del arranque con el estado de lo que provee la administración (nunca una clave)."""
    resumen = resumen_admin(archivo_preferencias)
    partes = [f"{e['tipo']}={e['estado']}" + (f" ({e['origen']})" if e["origen"] else "") for g in ("redaccion", "jev") for e in resumen[g]["proveedores"]]
    log.info("Claves de la administración: %s. Predeterminado: %s.", ", ".join(partes), resumen["redaccion"]["predeterminado"])
