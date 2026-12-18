from __future__ import annotations

import os
import socket
import urllib.error
import urllib.request

import pytest

from tutela2.config import VARIABLE_CACHE, Config


def test_la_red_externa_esta_bloqueada_aunque_el_codigo_trague_el_error(red_bloqueada):
    with pytest.raises(OSError, match="sin red"):
        socket.getaddrinfo("datos.gov.co", 443)
    with pytest.raises(urllib.error.URLError, match="sin red"):
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            "https://www.corteconstitucional.gov.co/relatoria/2022/T-200-22.htm", timeout=1
        )
    with socket.socket() as s, pytest.raises(OSError, match="sin red"):
        s.connect(("93.184.216.34", 80))
    assert red_bloqueada == ["datos.gov.co", "www.corteconstitucional.gov.co", "93.184.216.34:80"]
    red_bloqueada.clear()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_el_bucle_local_no_se_bloquea(red_bloqueada, host):
    familia = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(familia) as s:
        s.settimeout(0.2)
        try:
            s.connect((host, 9))
        except OSError:
            pass
    assert red_bloqueada == []


def test_la_cache_heredada_del_shell_no_manda_sobre_el_cache_dir_de_la_prueba(tmp_path):
    assert VARIABLE_CACHE not in os.environ
    assert Config(cache_dir=str(tmp_path / "cache")).cache_path() == tmp_path / "cache"
