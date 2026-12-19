from __future__ import annotations

import ipaddress
import socket
from pathlib import Path

import pytest
from corte_sintetica import csv_bytes

from tutela2 import citas
from tutela2.config import VARIABLE_CACHE, Config


@pytest.fixture(scope="session", autouse=True)
def sin_cache_heredada():
    """Quita la TUTELA2_CACHE_DIR del shell que lanza pytest (la imagen Docker la fija): mandaría sobre todo ``cache_dir`` de las pruebas.

    No cambia la precedencia que prueban ``test_config_entorno`` y compañía: ellas la ponen ellas mismas dentro de la prueba.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv(VARIABLE_CACHE, raising=False)
        yield


@pytest.fixture(scope="module")
def dataset_sintetico(tmp_path_factory) -> Path:
    """Siembra un dataset de la Corte sintético (las dos sentencias que cita el proveedor falso) en una caché propia.

    Es opt-in y de módulo: apunta TUTELA2_CACHE_DIR a una carpeta temporal solo mientras corre el módulo que lo pide,
    así ``citas.cargar_dataset`` lo lee de la caché vigente, sin descargar nada y sin tocar ``~/.cache/tutela2``.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(VARIABLE_CACHE, str(tmp_path_factory.mktemp("cache_dataset")))
        ruta = citas.ruta_dataset(Config())
        citas.guardar_dataset(csv_bytes(), ruta)
        yield ruta


def _es_local(host: object) -> bool:
    texto = host.decode() if isinstance(host, bytes) else host
    if texto in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(str(texto).split("%")[0]).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def red_bloqueada() -> list[str]:
    """Ninguna prueba sale a la red: un intento de abrir una conexión no local la hace fallar, aunque el código lo trague.

    Devuelve los destinos intentados; una prueba que ejercita el bloqueo los vacía antes de terminar. No pide la fixture
    ``monkeypatch`` para no cambiar el orden en que se deshacen las de cada prueba (``test_server`` comprueba el entorno al cerrar).
    """
    intentos: list[str] = []
    resolver, conectar = socket.getaddrinfo, socket.socket.connect

    def bloquear(destino: str) -> OSError:
        intentos.append(destino)
        return OSError(f"Prueba hermética: sin red, se intentó conectar con {destino}.")

    def getaddrinfo(host, *args, **kwargs):
        if not _es_local(host):
            raise bloquear(str(host))
        return resolver(host, *args, **kwargs)

    def connect(self, direccion):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _es_local(direccion[0]):
            raise bloquear(f"{direccion[0]}:{direccion[1]}")
        return conectar(self, direccion)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket, "getaddrinfo", getaddrinfo)
        mp.setattr(socket.socket, "connect", connect)
        yield intentos
    assert not intentos, f"La prueba intentó usar la red: {intentos}"


@pytest.fixture(autouse=True)
def proveedores_propios_limpios():
    """Los proveedores propios, sus claves y las claves rechazadas viven en la memoria del proceso: ninguna prueba hereda los de otra."""
    from tutela2 import proveedores

    proveedores.reiniciar()
    yield
    proveedores.reiniciar()
