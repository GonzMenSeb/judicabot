from __future__ import annotations

import copy
import errno
import hashlib
import http.client
import json
import logging
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from tutela2 import proveedores
from tutela2.config import Config
from tutela2.models import LlamadaIA, limpiar_control
from tutela2.proveedores import clave_valida

log = logging.getLogger("tutela2.jev")

MAX_CHARS_ERROR = 300
SONDEO_S = 0.1
MIN_ESPERA_S = 0.001
TROZO_BYTES = 65536
SIN_ACCION = "Puede continuar sin esa opinión."
ACCION_TRANSITORIA = "Puede continuar sin esa opinión o intentarlo de nuevo más tarde."
ACCIONES = {
    "clave_invalida": "Avise al administrador del sistema (JEV_API_KEY) o agregue su propia clave de Jev en Configuración > Inteligencia artificial > Mis proveedores.",
    "clave_rechazada": "Si es la clave de la administración, avise al administrador del sistema; si es la suya, revísela en Configuración > Inteligencia artificial > Mis proveedores.",
    "no_disponible": ACCION_TRANSITORIA,
    "saturado": ACCION_TRANSITORIA,
    "tiempo_agotado": ACCION_TRANSITORIA,
    "ilegible": ACCION_TRANSITORIA,
    "red": "Revise la conexión a internet o el proxy del despacho. " + ACCION_TRANSITORIA,
    "conexion_cortada": "Revise la conexión a internet o el proxy del despacho. " + ACCION_TRANSITORIA,
    "rechazada": "Informe al administrador del sistema. " + SIN_ACCION,
    "redireccion": "Informe al administrador del sistema. " + SIN_ACCION,
    "configuracion": "Corrija jev.timeout_s en la configuración del caso. " + SIN_ACCION,
    "omitida": "",
    "inesperado": "Si se repite, informe al administrador del sistema. " + SIN_ACCION,
}
MENSAJE_INESPERADO = "Ocurrió un error inesperado al consultar a Jev."
MENSAJE_OMITIDA = "Se siguió sin Jev por decisión del usuario."
NO_TRANSMITIDA = (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError)
ERRNO_SIN_RUTA = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN}


class ErrorJev(Exception):
    """Fallo de una consulta a Jev.

    ``str(error)`` es el texto para la pantalla y la declaración de uso de IA: sin cuerpos HTTP ni reprs de Python.
    El detalle técnico va al log. ``enviada`` es verdadero si el cuerpo pudo llegar a TypeSafe AI.
    """

    def __init__(
        self, mensaje: str = "", enviada: bool = False, reintentable: bool = True, causa: str = "inesperado"
    ) -> None:
        super().__init__(mensaje)
        self.enviada = enviada
        self.reintentable = reintentable
        self.causa = causa
        self.fallos_previos: list[ErrorJev] = []

    @property
    def accion(self) -> str:
        return ACCIONES.get(self.causa, SIN_ACCION)

    @property
    def explicacion(self) -> str:
        return f"{self} {self.accion}".strip()


@dataclass
class RespuestaJev:
    modelo: str
    respuestas: dict[str, dict]
    tokens_entrada: int
    tokens_salida: int
    fallos_previos: list[ErrorJev] = field(default_factory=list)


class JevClient(Protocol):
    def preguntar(self, estado: str | dict, preguntas: dict[str, dict], modelo: str) -> RespuestaJev: ...


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Abandonada(Exception):
    pass


class _Conexiones:
    """Los sockets de una consulta, para cortarlos desde fuera cuando se agota el plazo o se sigue sin Jev."""

    def __init__(self) -> None:
        self._cerrojo = threading.Lock()
        self._sockets: list[socket.socket] = []
        self._cortada = False

    def anotar(self, conexion: socket.socket) -> None:
        with self._cerrojo:
            if not self._cortada:
                self._sockets.append(conexion)
                return
        self._cortar(conexion)
        raise _Abandonada()

    def cortar(self) -> None:
        with self._cerrojo:
            self._cortada = True
            sockets, self._sockets = self._sockets, []
        for conexion in sockets:
            self._cortar(conexion)

    @staticmethod
    def _cortar(conexion: socket.socket) -> None:
        try:
            conexion.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def _abridor(conexiones: _Conexiones) -> urllib.request.OpenerDirector:
    class Http(http.client.HTTPConnection):
        def connect(self) -> None:
            super().connect()
            conexiones.anotar(self.sock)

    class Https(http.client.HTTPSConnection):
        def connect(self) -> None:
            super().connect()
            conexiones.anotar(self.sock)

    class ManejadorHttp(urllib.request.HTTPHandler):
        def http_open(self, req: urllib.request.Request) -> Any:
            return self.do_open(Http, req)

    class ManejadorHttps(urllib.request.HTTPSHandler):
        def https_open(self, req: urllib.request.Request) -> Any:
            return self.do_open(Https, req)

    return urllib.request.build_opener(_SinRedireccion, ManejadorHttp, ManejadorHttps)


def descripcion_error(error: Exception) -> str:
    return str(error) if isinstance(error, ErrorJev) else MENSAJE_INESPERADO


def como_error_jev(error: Exception) -> ErrorJev:
    if isinstance(error, ErrorJev):
        return error
    log.warning("Error inesperado al consultar a Jev (%s).", type(error).__name__)
    return ErrorJev(MENSAJE_INESPERADO, causa="inesperado")


def _tiempo_agotado(error: Exception) -> bool:
    return isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)


def _no_transmitida(error: Exception) -> bool:
    razon = error.reason if isinstance(error, urllib.error.URLError) else None
    return isinstance(razon, NO_TRANSMITIDA) or (
        isinstance(razon, OSError) and getattr(razon, "errno", None) in ERRNO_SIN_RUTA
    )


def _serializar(valor: Any) -> str:
    return valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False)


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _entero(valor: Any) -> int:
    return valor if isinstance(valor, int) else 0


def _detalle_error(e: urllib.error.HTTPError) -> str:
    try:
        return e.read(MAX_CHARS_ERROR * 4).decode("utf-8", "replace")[:MAX_CHARS_ERROR]
    except (OSError, http.client.HTTPException):
        return ""
    finally:
        e.close()


def _error_http(e: urllib.error.HTTPError) -> ErrorJev:
    codigo = e.code
    log.warning("Jev respondió %s: %r", codigo, _detalle_error(e))
    if codigo in (401, 403):
        return ErrorJev(f"Jev rechazó la clave (error {codigo}).", enviada=True, reintentable=False, causa="clave_rechazada")
    if codigo == 429:
        return ErrorJev(f"Jev está saturado en este momento (error {codigo}).", enviada=True, causa="saturado")
    if codigo >= 500 or codigo in (408, 425):
        return ErrorJev(f"Jev no está disponible ahora (error {codigo}).", enviada=True, causa="no_disponible")
    if 300 <= codigo < 400:
        return ErrorJev(
            f"Jev respondió con una redirección inesperada (error {codigo}).",
            enviada=True,
            reintentable=False,
            causa="redireccion",
        )
    return ErrorJev(f"Jev no aceptó la consulta (error {codigo}).", enviada=True, reintentable=False, causa="rechazada")


def _error_conexion(e: Exception, timeout_s: float) -> ErrorJev:
    if _tiempo_agotado(e):
        return ErrorJev(f"Jev no respondió en {timeout_s:g} s.", enviada=True, reintentable=False, causa="tiempo_agotado")
    log.warning("Error de conexión con Jev: %r", e)
    if _no_transmitida(e):
        return ErrorJev("No se pudo establecer la conexión con Jev.", causa="red")
    return ErrorJev("Se cortó la conexión con Jev antes de recibir su respuesta.", enviada=True, causa="conexion_cortada")


def _interpretar(crudo: bytes) -> RespuestaJev:
    try:
        datos = json.loads(crudo.decode("utf-8"))
    except ValueError as e:
        log.warning("Jev devolvió una respuesta que no es JSON (%d bytes).", len(crudo))
        raise ErrorJev("La respuesta de Jev no se pudo leer.", enviada=True, causa="ilegible") from e
    respuestas = datos.get("answers") if isinstance(datos, dict) else None
    if not isinstance(respuestas, dict) or not all(isinstance(v, dict) for v in respuestas.values()):
        log.warning("La respuesta de Jev no trae las respuestas esperadas (answers).")
        raise ErrorJev("La respuesta de Jev no se pudo leer.", enviada=True, causa="ilegible")
    uso = datos.get("usage")
    uso = uso if isinstance(uso, dict) else {}
    return RespuestaJev(
        modelo=limpiar_control(str(datos.get("model") or "")),
        respuestas=respuestas,
        tokens_entrada=_entero(uso.get("input_tokens")),
        tokens_salida=_entero(uso.get("output_tokens")),
    )


class HttpJev:
    """Cliente HTTP de Jev.

    ``timeout_s`` es la espera máxima de toda la consulta, reintentos incluidos, y no solo de cada operación del
    socket. ``omitir`` es la señal de «seguir sin Jev»: al activarla se abandona la consulta en curso y no se
    inicia ninguna más.
    """

    def __init__(
        self,
        clave: str,
        timeout_s: float,
        reintentos: int = 1,
        pausa_s: float = 1.0,
        base_url: str = "https://api.typesafe.ai",
        omitir: threading.Event | None = None,
        al_rechazar: Callable[[], None] | None = None,
    ) -> None:
        self.clave = clave
        self.timeout_s = timeout_s
        self.reintentos = reintentos
        self.pausa_s = pausa_s
        self.base_url = base_url.rstrip("/")
        self.omitir = omitir
        self.al_rechazar = al_rechazar

    def _omitida(self) -> bool:
        return self.omitir is not None and self.omitir.is_set()

    def preguntar(self, estado: str | dict, preguntas: dict[str, dict], modelo: str) -> RespuestaJev:
        cuerpo = json.dumps({"state": estado, "model": modelo, "questions": preguntas}, ensure_ascii=False)
        datos = cuerpo.encode("utf-8")
        limite = time.monotonic() + max(self.timeout_s, 0)
        previos: list[ErrorJev] = []
        for intento in range(self.reintentos + 1):
            try:
                resp = self._enviar(datos, limite)
            except ErrorJev as e:
                if e.causa == "clave_rechazada" and self.al_rechazar is not None:
                    self.al_rechazar()
                e.fallos_previos = list(previos)
                pausa = self.pausa_s * 2**intento
                if not e.reintentable or intento == self.reintentos or time.monotonic() + pausa >= limite:
                    raise
                previos.append(e)
                time.sleep(pausa)
                continue
            resp.fallos_previos = previos
            return resp
        raise AssertionError("inalcanzable")

    def _enviar(self, datos: bytes, limite: float) -> RespuestaJev:
        if not clave_valida(self.clave):
            raise ErrorJev(
                "La clave de Jev tiene caracteres no válidos (solo se admiten caracteres ASCII visibles, sin espacios).",
                reintentable=False,
                causa="clave_invalida",
            )
        if self.timeout_s <= 0:
            raise ErrorJev(
                "El tiempo máximo de espera de Jev debe ser mayor que 0.", reintentable=False, causa="configuracion"
            )
        if self._omitida():
            raise ErrorJev(MENSAJE_OMITIDA, reintentable=False, causa="omitida")
        req = urllib.request.Request(
            f"{self.base_url}/v1/systemone",
            data=datos,
            method="POST",
            headers={"Authorization": f"Bearer {self.clave}", "Content-Type": "application/json"},
        )
        return _interpretar(self._esperar(req, limite))

    def _esperar(self, req: urllib.request.Request, limite: float) -> bytes:
        abandonada = threading.Event()
        terminada = threading.Event()
        conexiones = _Conexiones()
        salida: dict[str, Any] = {}

        def trabajo() -> None:
            try:
                salida["crudo"] = self._intercambiar(req, abandonada, conexiones, limite)
            except BaseException as e:
                salida["error"] = e
            finally:
                terminada.set()

        threading.Thread(target=trabajo, name="jev-peticion", daemon=True).start()
        while not terminada.wait(SONDEO_S):
            if self._omitida():
                abandonada.set()
                conexiones.cortar()
                raise ErrorJev(MENSAJE_OMITIDA, enviada=True, reintentable=False, causa="omitida")
            if time.monotonic() >= limite:
                abandonada.set()
                conexiones.cortar()
                raise ErrorJev(
                    f"Jev no respondió en {self.timeout_s:g} s.", enviada=True, reintentable=False, causa="tiempo_agotado"
                )
        if "error" in salida:
            raise salida["error"]
        return salida["crudo"]

    def _intercambiar(
        self, req: urllib.request.Request, abandonada: threading.Event, conexiones: _Conexiones, limite: float
    ) -> bytes:
        try:
            with _abridor(conexiones).open(req, timeout=max(limite - time.monotonic(), MIN_ESPERA_S)) as resp:
                trozos: list[bytes] = []
                while not abandonada.is_set():
                    trozo = resp.read1(TROZO_BYTES)
                    if not trozo:
                        break
                    trozos.append(trozo)
            return b"".join(trozos)
        except urllib.error.HTTPError as e:
            if abandonada.is_set():
                e.close()
                raise _Abandonada() from None
            raise _error_http(e) from None
        except (OSError, http.client.HTTPException) as e:
            if abandonada.is_set():
                raise _Abandonada() from None
            raise _error_conexion(e, self.timeout_s) from None
        except ValueError:
            raise ErrorJev(
                "No se pudo armar la petición a Jev; revise el tiempo máximo configurado.",
                reintentable=False,
                causa="configuracion",
            ) from None


class FakeJev:
    def __init__(self, respuestas: dict[str, dict] | Callable[[str | dict, dict], dict]) -> None:
        self._respuestas = respuestas
        self.llamadas: list[tuple[str | dict, dict]] = []

    def preguntar(self, estado: str | dict, preguntas: dict[str, dict], modelo: str) -> RespuestaJev:
        self.llamadas.append((estado, preguntas))
        crudas = self._respuestas(estado, preguntas) if callable(self._respuestas) else self._respuestas
        respuestas = copy.deepcopy(crudas)
        return RespuestaJev(
            modelo="jev-fake",
            respuestas=respuestas,
            tokens_entrada=(len(_serializar(estado)) + len(_serializar(preguntas))) // 4,
            tokens_salida=len(_serializar(respuestas)) // 4,
        )


_OMISION: ContextVar[threading.Event | None] = ContextVar("jev_omision", default=None)
_OMISIONES: dict[str, threading.Event] = {}
_CERROJO = threading.Lock()


def abrir_omision(job_id: str) -> tuple[threading.Event, Token]:
    """Registra la señal de «seguir sin Jev» del trabajo y la deja activa para los clientes que se creen en este contexto."""
    senal = threading.Event()
    with _CERROJO:
        _OMISIONES[job_id] = senal
    return senal, _OMISION.set(senal)


def cerrar_omision(job_id: str, token: Token) -> None:
    _OMISION.reset(token)
    with _CERROJO:
        _OMISIONES.pop(job_id, None)


def omitir_jev(job_id: str) -> bool:
    """Activa la señal del trabajo; falso si ya terminó o no tiene."""
    with _CERROJO:
        senal = _OMISIONES.get(job_id)
    if senal is None:
        return False
    senal.set()
    return True


def estado_clave() -> tuple[bool, bool]:
    """(clave utilizable, hay una clave pero no es válida) de la clave de Jev que se usaría ahora (la propia elegida o la de la administración)."""
    return proveedores.estado_jev()


def cliente_jev(cfg: Config) -> JevClient | None:
    clave = proveedores.resolver("jev").clave
    if cfg.jev.modo == "apagado" or not clave:
        return None
    return HttpJev(clave, cfg.jev.timeout_s, omitir=_OMISION.get(), al_rechazar=lambda: proveedores.registrar_rechazo("jev"))


def transcribir_preguntas(preguntas: dict[str, dict]) -> str:
    bloques = []
    for nombre, pregunta in preguntas.items():
        lineas = [f"=== {nombre} ==="]
        if isinstance(pregunta, dict):
            if pregunta.get("instructions"):
                lineas.append(str(pregunta["instructions"]))
            criterios = pregunta.get("criteria")
            if isinstance(criterios, dict) and criterios:
                lineas.append("Opciones:")
                lineas += [f"- {opcion}: {descripcion}" for opcion, descripcion in criterios.items()]
        bloques.append("\n".join(lineas))
    return "\n\n".join(bloques)


def _llamada(
    nodo: str,
    estado: str | dict,
    preguntas: dict[str, dict],
    modelo_pedido: str,
    salida: str,
    intento: int = 1,
    **campos: Any,
) -> dict:
    return LlamadaIA(
        nodo=nodo,
        intento=intento,
        proveedor="jev",
        modelo_pedido=modelo_pedido,
        prompt_id=f"jev-{nodo}-v1",
        sha256_instrucciones=_sha(_serializar(preguntas)),
        instrucciones=transcribir_preguntas(preguntas),
        sha256_entrada=_sha(_serializar(estado)),
        sha256_salida=_sha(salida),
        fecha=_ahora(),
        **campos,
    ).model_dump(mode="json")


def llamada_ia(
    nodo: str,
    estado: str | dict,
    preguntas: dict[str, dict],
    resp: RespuestaJev,
    modelo_pedido: str | None = None,
    intento: int | None = None,
) -> dict:
    return _llamada(
        nodo,
        estado,
        preguntas,
        modelo_pedido or resp.modelo,
        _serializar(resp.respuestas),
        intento or len(resp.fallos_previos) + 1,
        modelo_efectivo=resp.modelo or None,
        tokens_entrada=resp.tokens_entrada,
        tokens_salida=resp.tokens_salida,
    )


def llamada_fallida(
    nodo: str,
    estado: str | dict,
    preguntas: dict[str, dict],
    modelo: str,
    error: Exception,
    intento: int | None = None,
) -> dict:
    previos = error.fallos_previos if isinstance(error, ErrorJev) else []
    return _llamada(
        nodo,
        estado,
        preguntas,
        modelo,
        "",
        intento or len(previos) + 1,
        error=descripcion_error(error)[:MAX_CHARS_ERROR],
    )


def llamadas_de_consulta(
    nodo: str, estado: str | dict, preguntas: dict[str, dict], modelo: str, resultado: RespuestaJev | Exception
) -> list[dict]:
    """Una llamada de la bitácora por cada envío que pudo llegar a TypeSafe AI, reintentos incluidos."""
    previos = getattr(resultado, "fallos_previos", [])
    llamadas = [
        llamada_fallida(nodo, estado, preguntas, modelo, e, intento=i) for i, e in enumerate(previos, 1) if e.enviada
    ]
    if isinstance(resultado, RespuestaJev):
        llamadas.append(llamada_ia(nodo, estado, preguntas, resultado, modelo_pedido=modelo))
    elif isinstance(resultado, ErrorJev) and resultado.enviada:
        llamadas.append(llamada_fallida(nodo, estado, preguntas, modelo, resultado))
    return llamadas
