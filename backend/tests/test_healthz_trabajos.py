"""``/healthz?trabajos=1`` dice cuántos trabajos corren, solo a quien llama desde dentro del contenedor (el despliegue de Jenkins
espera ese número antes de recrear el contenedor para no cortar un trabajo del juez). Por Traefik no se entera nadie."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tutela2 import server


@pytest.fixture
def trabajos(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.delenv("JUDICABOT_PASSWORD", raising=False)
    monkeypatch.delenv("JUDICABOT_REVISION", raising=False)
    activos = {
        "a": {"estado": "corriendo"},
        "b": {"estado": "terminado"},
        "c": {"estado": "corriendo"},
        "d": {"estado": "error"},
    }
    monkeypatch.setattr(server, "JOBS", activos)
    return activos


def _cliente(host: str = "127.0.0.1") -> TestClient:
    return TestClient(server.app, base_url="http://127.0.0.1", client=(host, 50000))


def test_sin_el_parametro_la_sonda_responde_lo_de_siempre(trabajos):
    assert _cliente().get("/healthz").json() == {"status": "ok"}


def test_desde_el_bucle_local_con_el_parametro_dice_cuantos_trabajos_corren(trabajos):
    r = _cliente().get("/healthz?trabajos=1")
    assert r.status_code == 200 and r.json() == {"status": "ok", "trabajos_activos": "2"}


def test_sin_trabajos_corriendo_dice_cero(trabajos, monkeypatch):
    monkeypatch.setattr(server, "JOBS", {"b": {"estado": "terminado"}})
    assert _cliente("::1").get("/healthz?trabajos").json()["trabajos_activos"] == "0"


def test_con_la_revision_de_la_imagen_las_dos_cosas_conviven(trabajos, monkeypatch):
    monkeypatch.setenv("JUDICABOT_REVISION", "abc1234")
    assert _cliente().get("/healthz?trabajos=1").json() == {"status": "ok", "revision": "abc1234", "trabajos_activos": "2"}


@pytest.mark.parametrize("host", ["172.18.0.5", "203.0.113.9", "testclient"])
def test_desde_otra_direccion_el_parametro_se_ignora(trabajos, host):
    assert _cliente(host).get("/healthz?trabajos=1").json() == {"status": "ok"}


@pytest.mark.parametrize("cabecera", ["X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "Forwarded"])
def test_con_cabeceras_de_proxy_el_parametro_se_ignora_aunque_el_par_sea_local(trabajos, cabecera):
    r = _cliente().get("/healthz?trabajos=1", headers={cabecera: "203.0.113.9"})
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_la_contrasena_no_hace_falta_pero_el_numero_sigue_siendo_solo_local(trabajos, monkeypatch):
    monkeypatch.setenv("JUDICABOT_PASSWORD", "clave-de-prueba")
    assert _cliente().get("/healthz?trabajos=1", follow_redirects=False).json()["trabajos_activos"] == "2"
    assert "trabajos_activos" not in _cliente("172.18.0.5").get("/healthz?trabajos=1", follow_redirects=False).json()
