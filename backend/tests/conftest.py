from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path
from unittest import mock

import pytest
import rendimiento
from corte_sintetica import csv_bytes

from tutela2 import citas
from tutela2.config import VARIABLE_CACHE, Config


def pytest_report_header(config) -> str:
    return rendimiento.descripcion()


@pytest.fixture(scope="session", autouse=True)
def sin_cache_heredada():
    """Quita la TUTELA2_CACHE_DIR del shell que lanza pytest (la imagen Docker la fija): mandaría sobre todo ``cache_dir`` de las pruebas.

    No cambia la precedencia que prueban ``test_config_entorno`` y compañía: ellas la ponen ellas mismas dentro de la prueba.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv(VARIABLE_CACHE, raising=False)
        yield


@pytest.fixture(autouse=True)
def entorno_restaurado():
    """Cada prueba termina con el ``os.environ`` con el que empezó.

    La app vuelca en el entorno del proceso las preferencias guardadas (``TUTELA2_*``, claves) y algunas pruebas la ejercitan sin
    ``monkeypatch``: lo que dejaban quedaba como entorno de la prueba siguiente del mismo proceso (``TUTELA2_JEV_MODO=apagado``
    rompía la lectura con Jev de otro archivo). En serie eso pasaba por el orden alfabético; con ``pytest -n`` cada trabajador
    trae otro orden y la prueba que fallaba cambiaba de una corrida a otra.

    Es autouse y no pide ``monkeypatch``: se deshace después de que cada prueba haya deshecho lo suyo."""
    with mock.patch.dict(os.environ):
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


@pytest.fixture(scope="session")
def memoria_del_equipo(tmp_path_factory) -> Path:
    carpeta = tmp_path_factory.mktemp("equipo")
    (carpeta / "meminfo").write_text("MemTotal:       16777216 kB\n", encoding="utf-8")
    return carpeta


@pytest.fixture(autouse=True)
def recursos_del_equipo(memoria_del_equipo):
    """El plan del OCR (trabajadores, presupuesto de memoria, tope de píxeles) sale del cgroup y de las CPU de la máquina que corre
    las pruebas: aquí es siempre el de un equipo de 16 GiB sin cgroup, para que ningún resultado dependa del contenedor de CI.

    Va con ``MonkeyPatch.context`` por la misma razón que ``sin_cache_heredada``: no pide la fixture ``monkeypatch``."""
    from tutela2 import recursos

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(recursos, "RAIZ_CGROUP", memoria_del_equipo / "sin-cgroup")
        mp.setattr(recursos, "PROCESO_CGROUP", memoria_del_equipo / "sin-proceso")
        mp.setattr(recursos, "MEMINFO", memoria_del_equipo / "meminfo")
        mp.setattr(os, "sched_getaffinity", lambda pid: set(range(8)), raising=False)
        mp.delenv(recursos.VARIABLE_TRABAJADORES, raising=False)
        recursos.reiniciar_plan()
        yield
    recursos.reiniciar_plan()


@pytest.fixture(autouse=True)
def proveedores_propios_limpios():
    """Los proveedores propios, sus claves y las claves rechazadas viven en la memoria del proceso: ninguna prueba hereda los de otra."""
    from tutela2 import proveedores

    proveedores.reiniciar()
    yield
    proveedores.reiniciar()
