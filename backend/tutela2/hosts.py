"""Nombres con los que se puede abrir judicabot (`ALLOWED_HOSTS`).

La comprobación va por fuera de la pantalla de acceso: un nombre no permitido no llega ni al formulario de
contraseña ni a la emisión de la cookie. Lo único que atiende con cualquier nombre es `/healthz`, para que la
sonda de salud del contenedor o del orquestador no dependa de cómo se publique el servidor.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from html import escape

from starlette.responses import HTMLResponse, JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger("tutela2.hosts")

POR_DEFECTO = ("127.0.0.1", "localhost", "[::1]")
EXENTAS = frozenset({"/healthz"})
CIERRE_HOST_NO_PERMITIDO = 4403
MAX_MOSTRADO = 100
MAX_REGISTRADOS = 64
CABECERAS_PAGINA = {"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"}

_registrados: set[str] = set()

_ETIQUETA = r"[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?"
_NOMBRE = rf"(?:\[[0-9a-f:.]+\]|{_ETIQUETA}(?:\.{_ETIQUETA})*)"
_HOST = re.compile(rf"(?P<nombre>{_NOMBRE})\.?(?::[0-9]*)?")
_PATRON = re.compile(rf"\*|(?:\*\.)?{_NOMBRE}")


def nombre_del_host(cabecera: str | None) -> str | None:
    """El nombre de la cabecera `Host` sin el puerto ni el punto final, en minúsculas; None si no es un nombre válido."""
    if cabecera is None:
        return None
    coincide = _HOST.fullmatch(cabecera.strip().lower())
    return coincide["nombre"] if coincide else None


def leer_entorno(valor: str | None) -> tuple[list[str], list[str]]:
    """Los patrones válidos de `ALLOWED_HOSTS` y los descartados.

    Una variable ausente, vacía o sin ningún patrón válido deja los nombres locales: nunca «cualquiera»."""
    candidatos = [p.strip().lower() for p in (valor or "").split(",") if p.strip()]
    validos = [p for p in candidatos if _PATRON.fullmatch(p)]
    descartados = [p for p in candidatos if p not in validos]
    return (validos or list(POR_DEFECTO)), descartados


def es_local(patrones: Iterable[str]) -> bool:
    return set(patrones) <= set(POR_DEFECTO)


def _coincide(nombre: str, patron: str) -> bool:
    return patron == "*" or nombre == patron or (patron.startswith("*.") and nombre.endswith(patron[1:]))


def _pagina(nombre: str) -> str:
    mostrado = escape(nombre)
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>judicabot</title>
<style>
body{{font-family:system-ui,sans-serif;background:#f4f4f2;display:grid;place-items:center;min-height:100vh;margin:0}}
main{{background:#fff;padding:2rem;border-radius:8px;box-shadow:0 1px 6px #0002;width:min(32rem,90vw)}}
h1{{font-size:1.2rem;margin:0 0 1rem}}
p{{line-height:1.5}}
code{{background:#f4f4f2;padding:.1rem .3rem;border-radius:4px;overflow-wrap:anywhere}}
</style></head><body>
<main>
<h1>Este nombre no está permitido</h1>
<p>judicabot no atiende las peticiones que llegan con el nombre <code>{mostrado}</code>.</p>
<p>Abra judicabot con la dirección que le dio el administrador. Si es la correcta, pídale que agregue este nombre a la variable <code>ALLOWED_HOSTS</code> del servidor.</p>
</main></body></html>"""


def _detalle(nombre: str) -> str:
    return (
        f"Este servidor no atiende el nombre «{nombre}». Abra judicabot con la dirección que le dio el "
        "administrador o pídale que agregue este nombre a ALLOWED_HOSTS."
    )


class HostsPermitidos:
    def __init__(self, app: ASGIApp, permitidos: Iterable[str]) -> None:
        self.app = app
        self.permitidos = tuple(permitidos)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or "*" in self.permitidos:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope["path"] in EXENTAS:
            await self.app(scope, receive, send)
            return
        crudo = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"host"), None)
        nombre = nombre_del_host(crudo)
        if nombre is not None and any(_coincide(nombre, p) for p in self.permitidos):
            await self.app(scope, receive, send)
            return
        mostrado = (nombre or (crudo or "").strip() or "(sin nombre)")[:MAX_MOSTRADO]
        self._registrar(mostrado, scope)
        await self._rechazar(scope, receive, send, mostrado)

    def _registrar(self, mostrado: str, scope: Scope) -> None:
        if mostrado in _registrados or len(_registrados) >= MAX_REGISTRADOS:
            return
        _registrados.add(mostrado)
        log.warning(
            "Se rechazó el nombre %r (%s %r): no está en ALLOWED_HOSTS. Para permitirlo, agréguelo a esa variable.",
            mostrado,
            scope.get("method", "WS"),
            scope["path"][:MAX_MOSTRADO],
        )

    async def _rechazar(self, scope: Scope, receive: Receive, send: Send, mostrado: str) -> None:
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": CIERRE_HOST_NO_PERMITIDO, "reason": "host no permitido"})
            return
        if scope["path"].startswith("/api"):
            respuesta = JSONResponse({"detail": _detalle(mostrado)}, status_code=400, headers={"Cache-Control": "no-store"})
        else:
            respuesta = HTMLResponse(_pagina(mostrado), status_code=400, headers=CABECERAS_PAGINA)
        await respuesta(scope, receive, send)
