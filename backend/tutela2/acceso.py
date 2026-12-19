from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time
from html import escape
from typing import Literal
from urllib.parse import parse_qs

from fastapi import Request
from fastapi.requests import HTTPConnection
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

COOKIE = "judicabot_acceso"
EXENTAS = {"/healthz"}
MAX_FALLOS = 5
VENTANA_S = 300
VIGENCIA_S = 30 * 24 * 3600

_fallos: dict[str, list[float]] = {}
_DESTINO = re.compile(r"#/[\x21-\x7e]{0,1022}")
_SCRIPT_DESTINO = 'var d=document.getElementById("destino");if(d&&location.hash.length>1)d.value=location.hash;'
_CSP_FORMULARIO = (
    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; "
    f"script-src 'sha256-{base64.b64encode(hashlib.sha256(_SCRIPT_DESTINO.encode()).digest()).decode()}'"
)


def password() -> str:
    return os.environ.get("JUDICABOT_PASSWORD", "")


def _token(pw: str) -> str:
    return hmac.new(pw.encode(), b"judicabot-acceso", hashlib.sha256).hexdigest()


def ficha_extension(pw: str) -> str:
    return hmac.new(pw.encode(), b"judicabot-extension", hashlib.sha256).hexdigest()


def _cliente(conexion: HTTPConnection) -> str:
    reenviado = conexion.headers.get("x-forwarded-for")
    if reenviado:
        return reenviado.split(",")[-1].strip()
    return conexion.client.host if conexion.client else "desconocido"


def _bloqueado(cliente: str) -> bool:
    ahora = time.monotonic()
    recientes = [t for t in _fallos.get(cliente, []) if ahora - t < VENTANA_S]
    _fallos[cliente] = recientes
    return len(recientes) >= MAX_FALLOS


def verificar_contrasena(cliente: str, enviada: str, pw: str) -> Literal["ok", "mal", "bloqueado"]:
    if _bloqueado(cliente):
        return "bloqueado"
    if hmac.compare_digest(enviada.encode(), pw.encode()):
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
    seguro = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    respuesta.set_cookie(
        COOKIE, _token(pw), max_age=VIGENCIA_S, httponly=True, samesite="lax", secure=seguro
    )
    return respuesta


async def _login(request: Request, pw: str) -> Response:
    if request.method == "GET":
        return _formulario()
    campos = parse_qs((await request.body()).decode())
    enviado = campos.get("password", [""])[0]
    destino = campos.get("destino", [""])[0]
    if not _DESTINO.fullmatch(destino):
        destino = ""
    resultado = verificar_contrasena(_cliente(request), enviado, pw)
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
    if hmac.compare_digest(request.cookies.get(COOKIE, ""), _token(pw)):
        return await call_next(request)
    if request.url.path.startswith("/api"):
        return JSONResponse({"detail": "No autenticado"}, status_code=401)
    return RedirectResponse("/login", status_code=303)
