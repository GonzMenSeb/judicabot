from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from rendimiento import escalar

from tutela2 import acceso, hosts, server

BACKEND = Path(__file__).resolve().parents[1]
LOCALES = ["127.0.0.1", "localhost", "[::1]"]


@pytest.fixture
def clave(monkeypatch) -> str:
    monkeypatch.setenv("JUDICABOT_PASSWORD", "clave-de-prueba")
    acceso._fallos.clear()
    return "clave-de-prueba"


@pytest.fixture(autouse=True)
def nombres_sin_registrar():
    hosts._registrados.clear()
    yield
    hosts._registrados.clear()


def _cliente(host: str) -> TestClient:
    return TestClient(server.app, base_url=f"http://{host}", follow_redirects=False)


@pytest.mark.parametrize(
    ("cabecera", "esperado"),
    [
        ("localhost", "localhost"),
        ("LocalHost:8000", "localhost"),
        ("localhost.", "localhost"),
        ("localhost.:8000", "localhost"),
        ("127.0.0.1:19131", "127.0.0.1"),
        ("[::1]:8000", "[::1]"),
        ("[::1]", "[::1]"),
        ("servidor-juzgado:8000", "servidor-juzgado"),
        ("judicabot_app", "judicabot_app"),
        ("judicabot.web.example.org:", "judicabot.web.example.org"),
        (None, None),
        ("", None),
        ("   ", None),
        ("127.0.0.1:80:90", None),
        ("127.0.0.1:abc", None),
        ("a b", None),
        ("a/b", None),
        ("ñandú.example", None),
        ("[::1", None),
        ("localhost..", None),
        (".localhost", None),
    ],
)
def test_nombre_del_host(cabecera, esperado):
    assert hosts.nombre_del_host(cabecera) == esperado


@pytest.mark.parametrize("valor", [None, "", "   ", " , ,", "http://a.example", "a.example:8000", "a/b", "a*b", "**"])
def test_una_lista_vacia_o_sin_nombres_validos_deja_los_locales_y_nunca_todo_abierto(valor):
    validos, _ = hosts.leer_entorno(valor)
    assert validos == LOCALES and "*" not in validos


def test_leer_entorno_separa_lo_valido_de_lo_descartado():
    validos, descartados = hosts.leer_entorno(" Judicabot.Example.org, *.juzgado.gov.co ,192.168.1.10, http://x ,y:80,,[::1]")
    assert validos == ["judicabot.example.org", "*.juzgado.gov.co", "192.168.1.10", "[::1]"]
    assert descartados == ["http://x", "y:80"]
    assert hosts.leer_entorno("*") == (["*"], [])


def test_es_local():
    assert hosts.es_local(LOCALES) and hosts.es_local(["localhost"])
    assert not hosts.es_local(["judicabot.example.org"]) and not hosts.es_local(["*"])


def test_la_lista_por_defecto_del_servidor_son_los_nombres_locales():
    assert server.ALLOWED_HOSTS == LOCALES or os.environ.get("ALLOWED_HOSTS")


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:19131", "localhost", "localhost:8000", "LOCALHOST", "localhost.", "[::1]:19131", "[::1]"])
def test_los_nombres_locales_se_atienden(host):
    assert _cliente(host).get("/api/config-default").status_code == 200


@pytest.mark.parametrize("host", ["192.168.1.10:8000", "servidor-juzgado:8000", "0.0.0.0:19131", "[::2]:8000"])
def test_un_nombre_no_permitido_recibe_una_pagina_en_espanol_que_dice_cual(host):
    r = _cliente(host).get("/")
    nombre = host.split(":")[0] if not host.startswith("[") else host.split("]")[0] + "]"
    assert r.status_code == 400 and r.headers["content-type"].startswith("text/html")
    assert "Invalid host header" not in r.text
    assert "Este nombre no está permitido" in r.text and f"<code>{nombre}</code>" in r.text and "ALLOWED_HOSTS" in r.text
    assert "no-store" in r.headers["cache-control"] and "default-src 'none'" in r.headers["content-security-policy"]


def test_la_api_con_un_nombre_no_permitido_responde_400_en_espanol_en_json():
    r = _cliente("servidor-juzgado:8000").get("/api/casos")
    assert r.status_code == 400
    assert "servidor-juzgado" in r.json()["detail"] and "ALLOWED_HOSTS" in r.json()["detail"]


def test_un_nombre_no_configurado_muestra_la_ayuda_antes_que_la_pantalla_de_acceso(clave):
    cliente = _cliente("juzgado.example")
    assert cliente.get("/login").status_code == 400


def test_healthz_responde_con_cualquier_nombre_aunque_haya_contrasena(clave):
    for host in ("evil.example", "10.1.2.3:8000", "0.0.0.0:8000", "judicabot-contenedor"):
        r = _cliente(host).get("/healthz")
        assert r.status_code == 200 and r.json()["status"] == "ok"


def test_solo_healthz_esta_exento_del_nombre():
    cliente = _cliente("evil.example")
    for ruta in ("/healthz/", "/healthz/x", "/api/healthz", "/api/estado-servidor", "/assets/x.js"):
        assert cliente.get(ruta).status_code == 400


def test_el_websocket_de_la_extension_con_un_nombre_ajeno_se_cierra_con_4403():
    with pytest.raises(WebSocketDisconnect) as cierre:
        with _cliente("evil.example").websocket_connect("ws://evil.example/api/extension") as ws:
            ws.send_json({"tipo": "hola", "version": "1.1.0"})
            ws.receive_json()
    assert cierre.value.code == hosts.CIERRE_HOST_NO_PERMITIDO == 4403


def test_el_websocket_con_un_nombre_permitido_no_se_cierra_por_el_nombre(clave):
    with pytest.raises(WebSocketDisconnect) as cierre:
        with _cliente("127.0.0.1").websocket_connect("ws://127.0.0.1/api/extension") as ws:
            ws.send_json({"tipo": "hola", "version": "1.1.0"})
            ws.receive_json()
    assert cierre.value.code == 4401


def test_el_rechazo_se_registra_una_vez_por_nombre(caplog):
    cliente = _cliente("servidor-juzgado:8000")
    with caplog.at_level(logging.WARNING, logger="tutela2.hosts"):
        for _ in range(3):
            cliente.get("/")
        _cliente("otro.example").get("/")
    mensajes = [r.getMessage() for r in caplog.records]
    assert len(mensajes) == 2
    assert "'servidor-juzgado'" in mensajes[0] and "ALLOWED_HOSTS" in mensajes[0] and "GET '/'" in mensajes[0]


def _app(patrones: list[str]) -> TestClient:
    app = FastAPI()

    @app.get("/")
    def raiz() -> dict[str, str]:
        return {"ok": "si"}

    app.add_middleware(hosts.HostsPermitidos, permitidos=patrones)
    return TestClient(app, follow_redirects=False)


def test_un_comodin_de_subdominio_no_acepta_el_dominio_pelado_ni_sufijos_parecidos():
    patrones, _ = hosts.leer_entorno("*.juzgado.gov.co")
    for host, esperado in (("a.juzgado.gov.co", 200), ("a.b.juzgado.gov.co:8000", 200), ("juzgado.gov.co", 400), ("xjuzgado.gov.co", 400), ("a.juzgado.gov.co.evil.com", 400)):
        assert _app(patrones).get("/", headers={"host": host}).status_code == esperado, host


def test_el_asterisco_acepta_cualquier_nombre_valido_y_tambien_los_invalidos():
    cliente = _app(["*"])
    assert cliente.get("/", headers={"host": "lo-que-sea.example"}).status_code == 200


def test_un_patron_exacto_no_acepta_otro_puerto_de_otro_nombre():
    cliente = _app(["192.168.1.10"])
    assert cliente.get("/", headers={"host": "192.168.1.10:8000"}).status_code == 200
    assert cliente.get("/", headers={"host": "192.168.1.100"}).status_code == 400


@pytest.mark.parametrize("host", ["mi--juzgado.example.org", "xn--juzgdo-0wa.example.org"])
def test_los_nombres_con_guiones_se_pueden_configurar_y_visitar(host):
    patrones, descartados = hosts.leer_entorno(host.upper())
    assert patrones == [host] and not descartados
    assert _app(patrones).get("/", headers={"host": f"{host}:8000"}).status_code == 200


@pytest.fixture
def servidor_aparte(tmp_path):
    def lanzar(**entorno: str) -> subprocess.CompletedProcess[str]:
        codigo = (
            "import json, sys\n"
            "from fastapi.testclient import TestClient\n"
            "from tutela2 import server\n"
            "salidas = {}\n"
            "for host in ('127.0.0.1', 'localhost', 'judicabot.example.org', 'evil.example'):\n"
            "    c = TestClient(server.app, base_url=f'http://{host}', follow_redirects=False)\n"
            "    salidas[host] = [c.get('/healthz').status_code, c.get('/api/config-default').status_code]\n"
            "print(json.dumps({'hosts': server.ALLOWED_HOSTS, 'respuestas': salidas}))\n"
        )
        entorno_hijo = {k: v for k, v in os.environ.items() if k not in ("ALLOWED_HOSTS", "JUDICABOT_PASSWORD")}
        entorno_hijo.update({"CASOS_DIR": str(tmp_path / "casos"), **entorno})
        return subprocess.run([sys.executable, "-c", codigo], cwd=BACKEND, env=entorno_hijo, capture_output=True, text=True, timeout=escalar(120))

    return lanzar


def _respuestas(proceso: subprocess.CompletedProcess[str]) -> dict:
    assert proceso.returncode == 0, proceso.stderr
    return json.loads(proceso.stdout.strip().splitlines()[-1])


def test_allowed_hosts_vacia_no_deja_a_todos_en_400_ni_abre_todo(servidor_aparte):
    salida = _respuestas(servidor_aparte(ALLOWED_HOSTS=""))
    assert salida["hosts"] == LOCALES
    assert salida["respuestas"]["127.0.0.1"] == [200, 200] and salida["respuestas"]["localhost"] == [200, 200]
    assert salida["respuestas"]["evil.example"] == [200, 400]


def test_allowed_hosts_con_un_nombre_publico_lo_permite_y_healthz_sigue_respondiendo_en_local(servidor_aparte):
    salida = _respuestas(servidor_aparte(ALLOWED_HOSTS="judicabot.example.org"))
    assert salida["hosts"] == ["judicabot.example.org"]
    assert salida["respuestas"]["judicabot.example.org"] == [200, 200]
    assert salida["respuestas"]["127.0.0.1"] == [200, 400]
    assert salida["respuestas"]["evil.example"] == [200, 400]


def test_un_nombre_mal_escrito_en_allowed_hosts_se_ignora_sin_romper_el_arranque(servidor_aparte):
    salida = _respuestas(servidor_aparte(ALLOWED_HOSTS="judicabot.example.org:8000,*juzgado,http://x"))
    assert salida["hosts"] == LOCALES
    assert salida["respuestas"]["evil.example"] == [200, 400]


def _registrar(monkeypatch, caplog, host: str, permitidos: list[str], descartados: list[str] | None = None, env: str | None = None):
    monkeypatch.setattr(server, "ALLOWED_HOSTS", permitidos)
    monkeypatch.setattr(server, "ALLOWED_HOSTS_DESCARTADOS", descartados or [])
    if env is None:
        monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    else:
        monkeypatch.setenv("ALLOWED_HOSTS", env)
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    with caplog.at_level(logging.INFO, logger="tutela2.server"):
        server._registrar_acceso(host, [])
    return [r for r in caplog.records if r.levelno >= logging.WARNING], [r.getMessage() for r in caplog.records]


def test_el_arranque_avisa_si_se_publica_en_la_red_con_solo_nombres_locales(monkeypatch, caplog):
    avisos, todos = _registrar(monkeypatch, caplog, "0.0.0.0", LOCALES)
    assert len(avisos) == 1 and "HOST=0.0.0.0" in avisos[0].getMessage() and "ALLOWED_HOSTS" in avisos[0].getMessage()
    assert any("no se confía en cabeceras de reenvío" in m for m in todos)


def test_el_arranque_en_local_o_con_nombres_publicos_no_avisa(monkeypatch, caplog):
    assert _registrar(monkeypatch, caplog, "127.0.0.1", LOCALES)[0] == []
    caplog.clear()
    avisos, todos = _registrar(monkeypatch, caplog, "0.0.0.0", ["judicabot.example.org"], env="judicabot.example.org")
    assert avisos == [] and any("judicabot.example.org" in m and "/healthz" in m for m in todos)


def test_el_arranque_avisa_de_una_variable_vacia_y_de_los_nombres_ignorados(monkeypatch, caplog):
    avisos, _ = _registrar(monkeypatch, caplog, "127.0.0.1", LOCALES, env="")
    assert [a.getMessage() for a in avisos] == ["ALLOWED_HOSTS no tiene ningún nombre válido (está vacía o se ignoraron todos): se usan los nombres locales."]
    caplog.clear()
    avisos, _ = _registrar(monkeypatch, caplog, "127.0.0.1", ["a.example"], descartados=["a.example:8000"], env="a.example,a.example:8000")
    assert len(avisos) == 1 and "'a.example:8000'" in avisos[0].getMessage()
    caplog.clear()
    avisos, _ = _registrar(monkeypatch, caplog, "127.0.0.1", LOCALES, descartados=["http://x"], env="http://x")
    assert len(avisos) == 2
