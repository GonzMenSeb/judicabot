from __future__ import annotations

import base64
import hashlib
import re
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from tutela2 import acceso, papelera, server

FORMULARIO = {"content-type": "application/x-www-form-urlencoded"}


@pytest.fixture(autouse=True)
def registros_limpios():
    acceso._fallos.clear()
    yield
    acceso._fallos.clear()


@pytest.fixture
def cliente(monkeypatch) -> TestClient:
    monkeypatch.setenv("JUDICABOT_PASSWORD", "clave-de-prueba")
    acceso._fallos.clear()
    return TestClient(server.app, base_url="http://127.0.0.1", follow_redirects=False)


def test_sin_cookie_redirige_al_login(cliente):
    r = cliente.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_api_sin_cookie_da_401(cliente):
    assert cliente.get("/api/config-default").status_code == 401


def test_healthz_no_exige_contrasena(cliente):
    assert cliente.get("/healthz").status_code == 200


def test_healthz_informa_la_revision_solo_si_la_imagen_la_trae(cliente, monkeypatch):
    monkeypatch.delenv("JUDICABOT_REVISION", raising=False)
    assert cliente.get("/healthz").json() == {"status": "ok"}
    monkeypatch.setenv("JUDICABOT_REVISION", "abc1234")
    assert cliente.get("/healthz").json() == {"status": "ok", "revision": "abc1234"}


def test_login_correcto_da_acceso(cliente):
    r = cliente.post("/login", content="password=clave-de-prueba", headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 303 and acceso.COOKIE in r.headers["set-cookie"]
    assert "HttpOnly" in r.headers["set-cookie"]
    assert cliente.get("/api/config-default").status_code == 200


def test_login_incorrecto_no_da_cookie(cliente):
    r = cliente.post("/login", content="password=otra", headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 401 and "set-cookie" not in r.headers


def test_bloqueo_tras_demasiados_fallos(cliente):
    cabeceras = {"content-type": "application/x-www-form-urlencoded"}
    for _ in range(acceso.MAX_FALLOS):
        cliente.post("/login", content="password=x", headers=cabeceras)
    r = cliente.post("/login", content="password=clave-de-prueba", headers=cabeceras)
    assert r.status_code == 429


def test_cambiar_la_contrasena_invalida_las_cookies(cliente, monkeypatch):
    cliente.post("/login", content="password=clave-de-prueba", headers={"content-type": "application/x-www-form-urlencoded"})
    monkeypatch.setenv("JUDICABOT_PASSWORD", "nueva")
    assert cliente.get("/api/config-default").status_code == 401


def test_sin_contrasena_configurada_no_hay_compuerta(monkeypatch):
    monkeypatch.delenv("JUDICABOT_PASSWORD", raising=False)
    c = TestClient(server.app, base_url="http://127.0.0.1", follow_redirects=False)
    assert c.get("/api/config-default").status_code == 200


def test_eliminar_y_restaurar_sin_cookie_dan_401(cliente, tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path))
    (tmp_path / "caso").mkdir()
    (tmp_path / "otro").mkdir()
    entrada = papelera.mover(tmp_path, "otro")
    restaurar = f"/api/papelera/{entrada}/restaurar"
    assert cliente.delete("/api/casos/caso").status_code == 401
    assert cliente.post(restaurar).status_code == 401
    assert (tmp_path / "caso").is_dir() and not (tmp_path / "otro").exists()
    cliente.post("/login", content="password=clave-de-prueba", headers={"content-type": "application/x-www-form-urlencoded"})
    assert cliente.delete("/api/casos/caso").status_code == 200
    assert cliente.post(restaurar).status_code == 200
    assert not (tmp_path / "caso").exists() and (tmp_path / "otro").is_dir()


def _entrar(cliente, **campos):
    return cliente.post("/login", content=urlencode(campos), headers=FORMULARIO)


def test_head_y_otros_metodos_a_login_no_cuentan_como_contrasenas_fallidas(cliente):
    for _ in range(acceso.MAX_FALLOS + 2):
        assert cliente.head("/login").status_code == 200
        assert cliente.options("/login").status_code == 405
        assert cliente.delete("/login").status_code == 405
        assert cliente.put("/login").status_code == 405
    assert cliente.delete("/login").headers["allow"] == "GET, HEAD, POST"
    assert acceso._fallos == {}
    assert _entrar(cliente, password="clave-de-prueba").status_code == 303


def test_login_sin_campo_de_contrasena_es_400_y_no_cuenta(cliente):
    r = cliente.post("/login", content="", headers=FORMULARIO)
    assert r.status_code == 400 and "Escriba la contraseña" in r.text
    assert acceso._fallos == {}
    assert _entrar(cliente, password="clave-de-prueba").status_code == 303


def test_acceso_directo_https_admite_contrasena_unicode(cliente, monkeypatch):
    clave = "Secretaría & sección 2"
    monkeypatch.setenv("JUDICABOT_PASSWORD", clave)
    with TestClient(server.app, base_url="https://127.0.0.1", follow_redirects=False) as seguro:
        respuesta = _entrar(seguro, password=clave)
        assert respuesta.status_code == 303 and "Secure" in respuesta.headers["set-cookie"]
        assert seguro.get("/api/config-default").status_code == 200


def _conexion(host: str | None):
    return SimpleNamespace(client=SimpleNamespace(host=host) if host else None)


@pytest.mark.parametrize(
    ("direccion", "esperado"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:1111:2222:3333:4444", "2001:db8:1:2::/64"),
        ("::ffff:203.0.113.9", "203.0.113.9"),
        (None, "desconocido"),
    ],
)
def test_el_cliente_es_la_direccion_del_socket_agrupando_ipv6_por_prefijo(direccion, esperado):
    assert acceso._cliente(_conexion(direccion)) == esperado


def test_el_registro_de_fallos_tiene_tope_y_conserva_a_los_bloqueados(monkeypatch):
    monkeypatch.setattr(acceso, "MAX_CLIENTES", 10)
    for _ in range(acceso.MAX_FALLOS):
        acceso.verificar_contrasena("bloqueado", "x", "clave")
    for i in range(50):
        acceso.verificar_contrasena(f"cliente-{i}", "x", "clave")
        assert len(acceso._fallos) <= 10
    assert acceso.verificar_contrasena("bloqueado", "clave", "clave") == "bloqueado"


def test_un_cliente_sin_fallos_recientes_no_deja_rastro(monkeypatch):
    acceso.verificar_contrasena("c", "x", "clave")
    monkeypatch.setattr(acceso, "VENTANA_S", -1)
    assert acceso.verificar_contrasena("c", "clave", "clave") == "ok"
    assert acceso._fallos == {}
    acceso.verificar_contrasena("d", "x", "clave")
    assert acceso._bloqueado("d") is False
    assert acceso._fallos == {}


def test_la_api_sin_sesion_responde_401_en_espanol_con_la_accion(cliente):
    r = cliente.get("/api/casos")
    assert r.status_code == 401 and r.json() == {"detail": acceso.SESION_VENCIDA}
    assert "Entre de nuevo" in acceso.SESION_VENCIDA


def test_los_modulos_de_la_interfaz_sin_sesion_responden_401_y_no_el_login_en_html(cliente):
    for ruta in ("/assets/Configuracion-abc123.js", "/assets/inexistente.css"):
        r = cliente.get(ruta, headers={"sec-fetch-mode": "cors", "sec-fetch-dest": "script"})
        assert r.status_code == 401 and r.headers["content-type"] == "application/json"
        assert cliente.get(ruta).status_code == 401


def test_una_peticion_que_no_es_navegacion_no_se_redirige_al_login(cliente):
    assert cliente.get("/marca.svg", headers={"sec-fetch-mode": "no-cors", "sec-fetch-dest": "image"}).status_code == 401
    assert cliente.get("/", headers={"sec-fetch-mode": "cors"}).status_code == 401


def test_una_navegacion_sin_sesion_si_se_redirige_al_login(cliente):
    for cabeceras in ({"sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}, {}):
        r = cliente.get("/segunda", headers=cabeceras)
        assert r.status_code == 303 and r.headers["location"] == "/login"


def test_el_formulario_de_acceso_lleva_el_destino_y_su_script_cabe_en_la_politica(cliente):
    r = cliente.get("/login")
    assert 'name="destino"' in r.text
    script = re.search(r"<script>(.*?)</script>", r.text, re.S).group(1)
    resumen = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    politica = r.headers["content-security-policy"]
    assert f"script-src 'sha256-{resumen}'" in politica and "unsafe-inline'" not in politica.split("script-src")[1]
    assert "location.hash" in script and "default-src 'none'" in politica
    assert "no-store" in r.headers["cache-control"]


def test_las_demas_paginas_html_conservan_la_politica_general(cliente):
    cliente.post("/login", content="password=clave-de-prueba", headers=FORMULARIO)
    r = cliente.get("/docs")
    assert "content-security-policy" not in r.headers


@pytest.mark.parametrize("destino", ["#/segunda/caso-1/borrador", "#/segunda?e=decidir,error&f=semana&pl=vencido", "#/configuracion/formato", "#/"])
def test_tras_entrar_se_vuelve_a_la_vista_que_se_tenia(cliente, destino):
    r = cliente.post("/login", content=urlencode({"destino": destino, "password": "clave-de-prueba"}), headers=FORMULARIO)
    assert r.status_code == 303 and r.headers["location"] == f"/{destino}"


def test_si_la_contrasena_falla_el_formulario_conserva_el_destino(cliente):
    destino = "#/segunda?e=decidir&f=semana"
    r = _entrar(cliente, destino=destino, password="mala")
    assert r.status_code == 401 and "Contraseña incorrecta" in r.text
    assert 'value="#/segunda?e=decidir&amp;f=semana"' in r.text
