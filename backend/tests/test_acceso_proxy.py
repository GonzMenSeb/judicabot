from urllib.parse import urlencode

from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from tutela2 import acceso, server


def test_arranque_solo_configura_como_proxies_las_direcciones_explicitas(monkeypatch, tmp_path):
    opciones = {}
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", " 127.0.0.1, 192.0.2.0/28, 2001:db8::2 ")
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.setenv("TUTELA2_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: opciones.update(kwargs))
    server.main()
    assert opciones["proxy_headers"] is True
    assert opciones["forwarded_allow_ips"] == ["127.0.0.1/32", "192.0.2.0/28", "2001:db8::2/128"]


def test_el_proxy_configurado_termina_https_y_el_cliente_recibe_una_cookie_segura(monkeypatch):
    monkeypatch.setenv("JUDICABOT_PASSWORD", "clave-de-prueba")
    proxy = "192.0.2.2"
    app = ProxyHeadersMiddleware(server.app, trusted_hosts=server._proxies_de_confianza(proxy))
    cliente = TestClient(app, client=(proxy, 50000), base_url="http://localhost", follow_redirects=False)
    cabeceras = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "198.51.100.10"}
    cabeceras["Content-Type"] = "application/x-www-form-urlencoded"
    clientes = []
    verificar = acceso.verificar_contrasena

    def observar(direccion, enviada, configurada):
        clientes.append(direccion)
        return verificar(direccion, enviada, configurada)

    monkeypatch.setattr(acceso, "verificar_contrasena", observar)
    respuesta = cliente.post("/login", content=urlencode({"password": "clave-de-prueba"}), headers=cabeceras)
    assert respuesta.status_code == 303 and "Secure" in respuesta.headers["set-cookie"]
    assert clientes == ["198.51.100.10"]
