"""Arranca la aplicación con un Jev falso local, solo para las pruebas e2e del navegador.

Levanta en el mismo proceso un servidor HTTP que imita ``POST /v1/systemone`` y hace que
``HttpJev`` le hable a él en lugar de a TypeSafe AI. El modo se cambia con ``POST /__modo``
(``{"modo": "ok" | "bajo" | "502" | "html200" | "cuelga"}``) sin tocar el código de la aplicación.
Uso: ``E2E_PUERTO_JEV=<puerto> python scripts/servidor_e2e_jev.py`` (el resto, como ``tutela2-ui``).
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROLES = {
    "001": "acta_reparto_1a",
    "002": "escrito_tutela",
    "003": "auto_admisorio",
    "004": "contestacion",
    "005": "fallo_a_quo",
    "006": "impugnacion",
    "007": "auto_concede_impugnacion",
    "008": "notificacion",
    "009": "acta_reparto_2a",
}
ESTADO = {"modo": "ok", "peticiones": 0}
LIBERAR = threading.Event()


def _opcion(eleccion: str, confianza: float) -> dict:
    return {"type": "choice", "choice": eleccion, "confidence": confianza, "probabilities": {eleccion: confianza}}


def respuesta(estado: object, preguntas: dict) -> dict:
    respuestas: dict[str, dict] = {}
    if "rol" in preguntas:
        nombre = estado.split("\n", 1)[0] if isinstance(estado, str) else ""
        rol = next((r for clave, r in ROLES.items() if clave in nombre), "otro")
        respuestas["rol"] = _opcion("otro", 0.5) if ESTADO["modo"] == "bajo" else _opcion(rol, 0.97)
    for pregunta in ("sentido_fallo", "sentido_clausula"):
        if pregunta in preguntas:
            respuestas[pregunta] = _opcion("ampara", 0.97)
    if "rol_impugnante" in preguntas:
        respuestas["rol_impugnante"] = _opcion("accionada", 0.95)
    return {"model": "jev-e2e", "answers": respuestas, "usage": {"input_tokens": 10, "output_tokens": 2}}


class Manejador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: object) -> None:
        pass

    def _enviar(self, codigo: int, cuerpo: bytes, tipo: str = "application/json") -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self) -> None:
        self._enviar(200, json.dumps(ESTADO).encode())

    def do_POST(self) -> None:
        cuerpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/__modo":
            ESTADO["modo"], ESTADO["peticiones"] = cuerpo["modo"], 0
            LIBERAR.set()
            LIBERAR.clear()
            return self._enviar(200, json.dumps(ESTADO).encode())
        ESTADO["peticiones"] += 1
        modo = ESTADO["modo"]
        if modo == "502":
            return self._enviar(502, b"<html><body><h1>502 Bad Gateway</h1>nginx/1.18.0</body></html>", "text/html")
        if modo == "html200":
            return self._enviar(200, b"<html>Service Unavailable - maintenance</html>", "text/html")
        if modo == "cuelga":
            LIBERAR.wait(600)
            return None
        self._enviar(200, json.dumps(respuesta(cuerpo.get("state"), cuerpo.get("questions", {}))).encode())


class Servidor(ThreadingHTTPServer):
    daemon_threads = True


def main() -> None:
    puerto = int(os.environ["E2E_PUERTO_JEV"])
    servidor = Servidor(("127.0.0.1", puerto), Manejador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()

    from tutela2 import jev
    from tutela2.server import main as arrancar

    original = jev.HttpJev.__init__

    def init(self: jev.HttpJev, clave: str, timeout_s: float, *args: object, **kwargs: object) -> None:
        kwargs["base_url"] = f"http://127.0.0.1:{puerto}"
        original(self, clave, timeout_s, *args, **kwargs)

    jev.HttpJev.__init__ = init  # type: ignore[method-assign]
    arrancar()


if __name__ == "__main__":
    main()
