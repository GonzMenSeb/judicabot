"""Los valores con los que se publica judicabot detrás de un proxy (`ALLOWED_HOSTS` con el nombre público, `localhost`
y la dirección de loopback; `FORWARDED_ALLOW_IPS` con una única red CIDR) recorren la misma pila que arma Uvicorn al
arrancar, con peticiones sintéticas desde pares de dentro y de fuera de esa red."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from rendimiento import escalar

from tutela2 import server

BACKEND = Path(__file__).resolve().parents[1]
PUBLICO = "judicabot.example.test"
RED = "172.31.99.0/28"
PROXY = "172.31.99.2"
AJENO = "172.31.99.100"
EXTERNO = "192.0.2.77"
CLIENTE = "198.51.100.7"

PROGRAMA = f"""
import json
import uvicorn
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from tutela2 import acceso, server

opciones = {{}}
uvicorn.run = lambda app, **kwargs: opciones.update(kwargs)
server.main()
configuracion = uvicorn.Config(server.app, **opciones)
configuracion.load()

vistos = []
verificar = acceso.verificar_contrasena
acceso.verificar_contrasena = lambda cliente, enviada, pw: (vistos.append(cliente), verificar(cliente, enviada, pw))[1]


def cliente(par, host):
    return TestClient(configuracion.loaded_app, client=(par, 50000), base_url=f"http://{{host}}", follow_redirects=False)


def entrar(par, cabeceras):
    vistos.clear()
    r = cliente(par, "{PUBLICO}").post(
        "/login", data={{"password": "clave-de-prueba"}}, headers=cabeceras
    )
    return {{"estado": r.status_code, "seguro": "Secure" in r.headers.get("set-cookie", ""), "cliente": vistos[0] if vistos else None}}


def cierre(par, host):
    try:
        with cliente(par, host).websocket_connect("ws://" + host + "/api/extension") as ws:
            ws.send_json({{"tipo": "hola", "version": "1.2.0", "contrasena": "otra"}})
            ws.receive_json()
    except WebSocketDisconnect as e:
        return e.code
    return None


reenviado = {{"X-Forwarded-Proto": "https", "X-Forwarded-For": "{CLIENTE}"}}
salida = {{
    "opciones": {{k: opciones[k] for k in ("proxy_headers", "forwarded_allow_ips")}},
    "hosts": server.ALLOWED_HOSTS,
    "healthz": {{
        host: [cliente(par, host).get("/healthz").json() for par in ("127.0.0.1", "{EXTERNO}")]
        for host in ("localhost", "127.0.0.1", "{PUBLICO}", "ajeno.example")
    }},
    "publico": {{
        ruta: cliente("{PROXY}", "{PUBLICO}").get(ruta).status_code for ruta in ("/login", "/", "/api/casos")
    }},
    "ajeno": {{
        host: [cliente("{PROXY}", host).get(ruta).status_code for ruta in ("/login", "/", "/api/casos")]
        for host in ("ajeno.example", "otro.{PUBLICO}", "{PUBLICO}.ajeno.example")
    }},
    "entrar_proxy": entrar("{PROXY}", reenviado),
    "entrar_proxy_sin_cabeceras": entrar("{PROXY}", {{}}),
    "entrar_otro_par_de_la_red": entrar("{AJENO}", reenviado),
    "entrar_externo": entrar("{EXTERNO}", reenviado),
    "entrar_loopback": entrar("127.0.0.1", reenviado),
    "websocket": {{"publico": cierre("{PROXY}", "{PUBLICO}"), "ajeno": cierre("{PROXY}", "ajeno.example")}},
}}
print(json.dumps(salida))
"""


@pytest.fixture
def desplegado(tmp_path):
    def lanzar(**variables: str) -> subprocess.CompletedProcess[str]:
        entorno = {
            k: v for k, v in os.environ.items() if k not in ("ALLOWED_HOSTS", "FORWARDED_ALLOW_IPS", "HOST", "PORT", "TUTELA2_PROVEEDOR")
        }
        entorno.update(
            {
                "HOST": "0.0.0.0",
                "JUDICABOT_PASSWORD": "clave-de-prueba",
                "CASOS_DIR": str(tmp_path / "casos"),
                "TUTELA2_CACHE_DIR": str(tmp_path / "cache"),
                "TUTELA2_PROVEEDOR": "fake",
                **variables,
            }
        )
        return subprocess.run([sys.executable, "-c", PROGRAMA], cwd=BACKEND, env=entorno, capture_output=True, text=True, timeout=escalar(180))

    return lanzar


def _salida(proceso: subprocess.CompletedProcess[str]) -> dict:
    assert proceso.returncode == 0, proceso.stderr
    return json.loads(proceso.stdout.strip().splitlines()[-1])


def test_con_los_valores_del_despliegue_la_pila_de_uvicorn_atiende_al_nombre_publico_y_a_las_sondas_locales(desplegado):
    s = _salida(desplegado(ALLOWED_HOSTS=f" {PUBLICO}, localhost ,127.0.0.1", FORWARDED_ALLOW_IPS=RED))
    assert s["hosts"] == [PUBLICO, "localhost", "127.0.0.1"]
    assert s["opciones"] == {"proxy_headers": True, "forwarded_allow_ips": [RED]}
    for host, respuestas in s["healthz"].items():
        assert all(r["status"] == "ok" for r in respuestas), host
    assert s["publico"] == {"/login": 200, "/": 303, "/api/casos": 401}
    assert s["ajeno"] == {host: [400, 400, 400] for host in s["ajeno"]}
    assert s["websocket"] == {"publico": 4401, "ajeno": 4403}


def test_el_reenvio_solo_cuenta_desde_un_par_dentro_de_la_red_configurada(desplegado):
    s = _salida(desplegado(ALLOWED_HOSTS=f"{PUBLICO},localhost,127.0.0.1", FORWARDED_ALLOW_IPS=RED))
    assert s["entrar_proxy"] == {"estado": 303, "seguro": True, "cliente": CLIENTE}
    assert s["entrar_proxy_sin_cabeceras"] == {"estado": 303, "seguro": False, "cliente": PROXY}
    assert s["entrar_otro_par_de_la_red"] == {"estado": 303, "seguro": False, "cliente": AJENO}
    assert s["entrar_externo"] == {"estado": 303, "seguro": False, "cliente": EXTERNO}
    assert s["entrar_loopback"] == {"estado": 303, "seguro": False, "cliente": "127.0.0.1"}


def test_sin_forwarded_allow_ips_no_se_confia_en_ningun_par_ni_en_loopback(desplegado):
    s = _salida(desplegado(ALLOWED_HOSTS=PUBLICO))
    assert s["opciones"] == {"proxy_headers": False, "forwarded_allow_ips": []}
    assert s["entrar_proxy"] == {"estado": 303, "seguro": False, "cliente": PROXY}
    assert s["entrar_loopback"] == {"estado": 303, "seguro": False, "cliente": "127.0.0.1"}
    assert s["publico"] == {"/login": 200, "/": 303, "/api/casos": 401}


def test_sin_allowed_hosts_solo_se_atienden_los_nombres_locales_y_healthz_responde_con_cualquiera(desplegado):
    s = _salida(desplegado(FORWARDED_ALLOW_IPS=RED))
    assert s["hosts"] == ["127.0.0.1", "localhost", "[::1]"]
    assert s["publico"] == {"/login": 400, "/": 400, "/api/casos": 400}
    assert all(r["status"] == "ok" for respuestas in s["healthz"].values() for r in respuestas)


@pytest.fixture
def arrancar(monkeypatch, tmp_path):
    llamadas: list[dict] = []
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.setenv("TUTELA2_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: llamadas.append(kwargs))

    def main(proxies: str | None) -> list[dict]:
        if proxies is not None:
            monkeypatch.setenv("FORWARDED_ALLOW_IPS", proxies)
        server.main()
        return llamadas

    return main


@pytest.mark.parametrize(("valor", "esperado"), [(None, []), ("", []), ("  ", []), (" , ", []), (RED, [RED]), (f" {RED} ,", [RED]), (PROXY, [f"{PROXY}/32"])])
def test_el_arranque_confia_solo_en_lo_que_se_configura(arrancar, valor, esperado):
    opciones = arrancar(valor)[0]
    assert opciones["forwarded_allow_ips"] == esperado and opciones["proxy_headers"] is bool(esperado)


@pytest.mark.parametrize("valor", ["*", "0.0.0.0/0", "::/0", "proxy.interno", f"{RED},*", "172.31.99.0/33", "fe80::1%eth0", "unix:/run/proxy.sock"])
def test_una_lista_de_proxies_mal_formada_detiene_el_arranque_con_una_linea_clara(arrancar, capsys, valor):
    with pytest.raises(SystemExit) as salida:
        arrancar(valor)
    assert salida.value.code == 2
    err = capsys.readouterr().err
    assert "FORWARDED_ALLOW_IPS debe contener solo IP o redes CIDR" in err and "Traceback" not in err
