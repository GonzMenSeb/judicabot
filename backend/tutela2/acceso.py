from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import time
from html import escape
from typing import Literal
from urllib.parse import parse_qs

from fastapi import Request
from fastapi.requests import HTTPConnection
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

COOKIE = "judicabot_acceso"
EXENTAS = {"/healthz"}
MAX_FALLOS = 5
VENTANA_S = 300
VIGENCIA_S = 30 * 24 * 3600
MAX_CLIENTES = 4096
MAX_CUERPO_LOGIN = 8192
MAX_CAMPOS_LOGIN = 16

_fallos: dict[str, list[float]] = {}
_DESTINO = re.compile(r"#/[\x21-\x7e]{0,1022}")
_SCRIPT_DESTINO = 'var d=document.getElementById("destino");if(d&&location.hash.length>1)d.value=location.hash;'
_CSP_FORMULARIO = (
    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; "
    f"script-src 'sha256-{base64.b64encode(hashlib.sha256(_SCRIPT_DESTINO.encode()).digest()).decode()}'"
)


def password() -> str:
    return os.environ.get("JUDICABOT_PASSWORD", "")


def a_bytes(texto: str) -> bytes:
    """Los bytes con los que se comparan contraseñas, fichas y cookies: un texto con sustitutos aislados (el JSON
    los permite, y el entorno trae así los bytes que no son UTF-8) no debe romper la comparación."""
    return texto.encode("utf-8", "surrogatepass")


def _token(pw: str) -> str:
    return hmac.new(a_bytes(pw), b"judicabot-acceso", hashlib.sha256).hexdigest()


def ficha_extension(pw: str) -> str:
    return hmac.new(a_bytes(pw), b"judicabot-extension", hashlib.sha256).hexdigest()


def _agrupar(direccion: str) -> str:
    try:
        ip = ipaddress.ip_address(direccion)
    except ValueError:
        return "desconocido"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return direccion


def _cliente(conexion: HTTPConnection) -> str:
    return _agrupar(conexion.client.host) if conexion.client else "desconocido"


def _podar(ahora: float) -> None:
    vencidos = [c for c, ts in _fallos.items() if not ts or ahora - ts[-1] >= VENTANA_S]
    for cliente in vencidos:
        del _fallos[cliente]


def _bloqueado(cliente: str) -> bool:
    ahora = time.monotonic()
    recientes = [t for t in _fallos.get(cliente, []) if ahora - t < VENTANA_S]
    if recientes:
        _fallos[cliente] = recientes
    else:
        _fallos.pop(cliente, None)
    return len(recientes) >= MAX_FALLOS


def verificar_contrasena(cliente: str, enviada: str, pw: str) -> Literal["ok", "mal", "bloqueado"]:
    if _bloqueado(cliente):
        return "bloqueado"
    if cliente not in _fallos and len(_fallos) >= MAX_CLIENTES:
        _podar(time.monotonic())
        if len(_fallos) >= MAX_CLIENTES:
            return "bloqueado"
    if hmac.compare_digest(a_bytes(enviada), a_bytes(pw)):
        _fallos.pop(cliente, None)
        return "ok"
    _fallos.setdefault(cliente, []).append(time.monotonic())
    return "mal"


def _formulario(error: str = "", estado: int = 200, destino: str = "") -> HTMLResponse:
    aviso = f'<p class="e">{escape(error)}</p>' if error else ""
    cuerpo = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>judicabot</title>
<style>
body{{font-family:system-ui,sans-serif;background:#f4f4f2;display:grid;place-items:center;min-height:100vh;margin:0}}
form{{background:#fff;padding:2rem;border-radius:8px;box-shadow:0 1px 6px #0002;width:min(20rem,90vw)}}
h1{{font-size:1.2rem;margin:0 0 1rem}}
input,button{{width:100%;box-sizing:border-box;padding:.6rem;font-size:1rem;margin-top:.6rem}}
button{{cursor:pointer}}
.e{{color:#b00020;margin:.6rem 0 0}}
</style></head><body>
<form method="post" action="/login">
<h1>judicabot</h1>
<input type="hidden" name="destino" id="destino" value="{escape(destino)}">
<input type="password" name="password" placeholder="Contraseña" autofocus required>
{aviso}
<button type="submit">Entrar</button>
</form>
<script>{_SCRIPT_DESTINO}</script></body></html>"""
    return HTMLResponse(cuerpo, status_code=estado, headers={"Content-Security-Policy": _CSP_FORMULARIO})


def _con_cookie(respuesta: Response, request: Request, pw: str) -> Response:
    respuesta.set_cookie(
        COOKIE, _token(pw), max_age=VIGENCIA_S, httponly=True, samesite="lax", secure=request.scope["scheme"] == "https"
    )
    return respuesta


def _destino_seguro(valor: str) -> str:
    """El `#/ruta` de la vista que tenía abierta quien tuvo que volver a entrar, o vacío: solo cabe una ruta del
    cliente (empieza por `#/`, sin espacios ni caracteres de control), siempre dentro de este mismo servidor."""
    return valor if _DESTINO.fullmatch(valor) else ""


async def _cuerpo_acotado(request: Request) -> bytes | None:
    cuerpo = bytearray()
    async for trozo in request.stream():
        if len(cuerpo) + len(trozo) > MAX_CUERPO_LOGIN:
            return None
        cuerpo += trozo
    return bytes(cuerpo)


async def _login(request: Request, pw: str) -> Response:
    if request.method in ("GET", "HEAD"):
        return _formulario()
    if request.method != "POST":
        return Response(status_code=405, headers={"Allow": "GET, HEAD, POST"})
    formato = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if formato != "application/x-www-form-urlencoded":
        return _formulario("El formulario de acceso no tiene un formato válido.", 400)
    cuerpo = await _cuerpo_acotado(request)
    if cuerpo is None:
        return _formulario("La solicitud es demasiado grande.", 413)
    try:
        campos = parse_qs(cuerpo.decode("utf-8"), keep_blank_values=True, errors="strict", max_num_fields=MAX_CAMPOS_LOGIN)
    except ValueError:
        return _formulario("El formulario de acceso no tiene un formato válido.", 400)
    destino = _destino_seguro(campos.get("destino", [""])[0])
    if len(campos.get("password", [])) != 1:
        return _formulario("Escriba la contraseña.", 400, destino)
    resultado = verificar_contrasena(_cliente(request), campos["password"][0], pw)
    if resultado == "bloqueado":
        return _formulario("Demasiados intentos. Espere unos minutos.", 429, destino)
    if resultado == "ok":
        return _con_cookie(RedirectResponse(f"/{destino}", status_code=303), request, pw)
    return _formulario("Contraseña incorrecta.", 401, destino)


async def compuerta(request: Request, call_next) -> Response:
    pw = password()
    if not pw or request.url.path in EXENTAS:
        return await call_next(request)
    if request.url.path == "/login":
        return await _login(request, pw)
    if hmac.compare_digest(a_bytes(request.cookies.get(COOKIE, "")), a_bytes(_token(pw))):
        return await call_next(request)
    if request.url.path.startswith("/api"):
        return JSONResponse({"detail": "No autenticado"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


class _SeguirAlApp(Response):
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


class Compuerta:
    """``compuerta`` como middleware ASGI puro. Con ``app.middleware("http")`` (``BaseHTTPMiddleware``), un cliente que
    cierra la conexión antes de la primera respuesta de una ``FileResponse`` hacía lanzar ``RuntimeError("No response
    returned.")``, que uvicorn registraba como «Exception in ASGI application» en cada recarga."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def seguir(_: Request) -> Response:
            return _SeguirAlApp(self.app)

        respuesta = await compuerta(Request(scope, receive), seguir)
        await respuesta(scope, receive, send)
