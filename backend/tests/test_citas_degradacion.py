"""La verificación de citas se degrada con honestidad: lo que no se pudo comprobar queda «para revisar», no aborta ni se rechaza."""

from __future__ import annotations

import errno
import http.client
import http.server
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from test_citas import _csv_bytes, _extension, _p, _pagina, _red, _red_bloqueada, _verificar

from tutela2 import citas, eventos, extension
from tutela2.config import Config
from tutela2.extension import Entrega

URLOPEN_REAL = urllib.request.urlopen
URL_T200 = citas.url_relatoria("T", 200, 2022)
PAGINA_DE_BLOQUEO = (
    b"<html><head><title>Acceso denegado</title></head><body>"
    + b"Su acceso ha sido bloqueado por el proxy institucional. " * 600
    + b"</body></html>"
)
DETALLE_AJENA = "la página recibida no es la providencia T-200/22"


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    def _falla(req, timeout=None):
        raise urllib.error.URLError("sin red en los tests")

    monkeypatch.setattr(urllib.request, "urlopen", _falla)


@pytest.fixture
def cfg(tmp_path) -> Config:
    c = Config(cache_dir=str(tmp_path / "cache"))
    (c.cache_path() / "cc_sentencias.csv").write_bytes(_csv_bytes())
    return c


def _vencer_dataset(cfg: Config) -> None:
    vieja = time.time() - 40 * 24 * 3600
    os.utime(citas.ruta_dataset(cfg), (vieja, vieja))


@pytest.fixture
def activo():
    buffer = eventos.Buffer()
    token = eventos.activar(buffer)
    yield buffer
    eventos.desactivar(token)


def _textos(buffer: eventos.Buffer) -> list[str]:
    return [e["texto"] for e in buffer.leer(0)[0]]


# --- #37: un corte de red a mitad de la descarga del dataset ---


@pytest.fixture
def servidor_que_corta(monkeypatch):
    completo = _csv_bytes()

    class Corta(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:
            parte = completo[:30]
            self.send_response(200)
            if self.path == "/chunked":
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(f"{len(parte):x}\r\n".encode() + parte + b"\r\n")
            else:
                self.send_header("Content-Length", str(len(completo)))
                self.end_headers()
                self.wfile.write(parte)
            self.wfile.flush()
            self.close_connection = True

    servidor = http.server.HTTPServer(("127.0.0.1", 0), Corta)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    monkeypatch.setattr(urllib.request, "urlopen", URLOPEN_REAL)
    yield lambda ruta: f"http://127.0.0.1:{servidor.server_port}{ruta}"
    servidor.shutdown()
    servidor.server_close()


@pytest.mark.parametrize("ruta", ["/chunked", "/con-longitud"])
def test_un_corte_a_mitad_de_la_descarga_usa_la_copia_local_vencida(cfg, servidor_que_corta, ruta, caplog):
    cfg = cfg.model_copy(update={"dataset_csv_url": servidor_que_corta(ruta)})
    _vencer_dataset(cfg)
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        assert "T-200/22" in citas.cargar_dataset(cfg)
    assert any("se usa la copia local" in r.getMessage() and "IncompleteRead" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("ruta", ["/chunked", "/con-longitud"])
def test_un_corte_sin_copia_local_dice_que_es_la_conexion_y_no_el_formato(cfg, servidor_que_corta, ruta):
    cfg = cfg.model_copy(update={"dataset_csv_url": servidor_que_corta(ruta)})
    citas.ruta_dataset(cfg).unlink()
    with pytest.raises(citas.ErrorDataset) as error:
        citas.cargar_dataset(cfg)
    assert str(error.value) == citas.MENSAJE_SIN_DATASET


@pytest.mark.parametrize(
    "error",
    [
        http.client.IncompleteRead(b"abc", 100),
        http.client.BadStatusLine("HTTP/9"),
        http.client.InvalidURL("URL mal formada"),
        http.client.RemoteDisconnected("cerró sin responder"),
    ],
)
def test_cualquier_error_http_al_descargar_el_dataset_usa_la_copia_local(cfg, monkeypatch, error):
    _vencer_dataset(cfg)
    _red(monkeypatch, error=error)
    assert "T-200/22" in citas.cargar_dataset(cfg)


# --- #38: el caché es una optimización, no un requisito ---


def test_la_relatoria_descargada_se_verifica_aunque_el_cache_no_se_pueda_escribir(cfg, monkeypatch, caplog):
    _red(monkeypatch, _pagina("T-200-22"))

    def sin_espacio(self, datos):
        raise OSError(errno.ENOSPC, "No space left on device", str(self))

    monkeypatch.setattr(Path, "write_bytes", sin_espacio)
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        r = citas.consultar_relatoria(URL_T200, cfg)
    assert r.estado == "ok" and "idóneos" in (r.texto or "")
    assert any("No se pudo guardar la relatoría en la caché" in m.getMessage() for m in caplog.records)


def test_la_cita_se_verifica_con_la_pagina_en_memoria_si_el_cache_de_relatoria_es_un_archivo(cfg, monkeypatch):
    (cfg.cache_path() / "relatoria").write_text("no es una carpeta")
    _red(monkeypatch, _pagina("T-200-22"))
    (cv,) = _verificar(cfg, _p("T-200/22"))
    assert cv.estado == "ok" and cv.pagina_ok


def test_dos_escrituras_simultaneas_del_dataset_no_se_pisan(tmp_path):
    destino = tmp_path / "cache" / "cc_sentencias.csv"
    datos = _csv_bytes() + b"".join(
        f'"Tutela","T","1","Ana Ejemplo","Salas","T","T-{i:03d}/22","2022-01-01T00:00:00.000","s.d.","s.d."\n'.encode()
        for i in range(30_000)
    )
    errores: list[BaseException] = []
    salida = threading.Barrier(8)

    def guardar() -> None:
        salida.wait()
        try:
            citas.guardar_dataset(datos, destino)
        except BaseException as e:
            errores.append(e)

    for _ in range(3):
        hilos = [threading.Thread(target=guardar) for _ in range(8)]
        [h.start() for h in hilos]
        [h.join() for h in hilos]
    assert errores == []
    assert destino.read_bytes() == datos
    assert [f.name for f in destino.parent.iterdir()] == ["cc_sentencias.csv"]


def test_dos_trabajos_que_piden_la_misma_relatoria_a_la_vez_no_se_pisan(cfg, monkeypatch):
    _red(monkeypatch, _pagina("T-200-22"))
    errores: list[BaseException] = []
    salida = threading.Barrier(8)
    estados: list[str] = []

    def consultar() -> None:
        salida.wait()
        try:
            estados.append(citas.consultar_relatoria(URL_T200, cfg).estado)
        except BaseException as e:
            errores.append(e)

    hilos = [threading.Thread(target=consultar) for _ in range(8)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert errores == [] and estados == ["ok"] * 8
    assert [f.name for f in (cfg.cache_path() / "relatoria").iterdir()] == ["T-200-22.htm"]


# --- #117: una página 200 que no es la providencia es «inaccesible», no una cita rechazada ---


def test_una_pagina_larga_de_bloqueo_desde_la_extension_es_inaccesible_y_no_se_guarda(cfg, monkeypatch):
    _red_bloqueada(monkeypatch)
    _extension(monkeypatch, Entrega("ok", PAGINA_DE_BLOQUEO))
    r = citas.consultar_relatoria(URL_T200, cfg)
    assert r == citas.Relatoria(None, "inaccesible", DETALLE_AJENA, "rechazo", ajena=True)
    assert not (cfg.cache_path() / "relatoria").exists()


def test_una_pagina_larga_de_bloqueo_descargada_por_el_servidor_es_inaccesible_y_no_se_guarda(cfg, monkeypatch):
    _red(monkeypatch, PAGINA_DE_BLOQUEO)
    llamadas = _extension(monkeypatch, extension.NO_CONECTADA)
    r = citas.consultar_relatoria(URL_T200, cfg)
    assert r == citas.Relatoria(None, "inaccesible", DETALLE_AJENA, None, ajena=True)
    assert llamadas == [] and not (cfg.cache_path() / "relatoria").exists()


@pytest.mark.parametrize("via", ["extension", "servidor"])
def test_la_cita_con_una_pagina_de_bloqueo_queda_para_revisar_con_el_enlace_y_sin_decir_que_no_existe(cfg, monkeypatch, via):
    if via == "extension":
        _red_bloqueada(monkeypatch)
        _extension(monkeypatch, Entrega("ok", PAGINA_DE_BLOQUEO))
    else:
        _red(monkeypatch, PAGINA_DE_BLOQUEO)
    (cv,) = _verificar(cfg, _p("T-200/22"))
    assert cv.estado == "alerta" and cv.relatoria == "inaccesible" and not cv.pagina_ok and cv.cobertura is None
    (motivo,) = cv.motivos
    assert "no es la providencia T-200/22" in motivo and "filtro de red" in motivo
    assert "no indica que la sentencia no exista" in motivo and f"Verifique el pasaje en {cv.url}" in motivo
    assert ("a la extensión de judicabot" in motivo) is (via == "extension")


def test_el_aviso_del_proceso_dice_que_la_pagina_no_era_la_providencia(cfg, monkeypatch, activo):
    _red_bloqueada(monkeypatch)
    _extension(monkeypatch, Entrega("ok", PAGINA_DE_BLOQUEO))
    _verificar(cfg, _p("T-200/22"))
    avisos = [e for e in activo.leer(0)[0] if "sin_acceso" in (e["datos"] or {})]
    assert [e["datos"]["extension"] for e in avisos] == ["ajena"]
    assert avisos[0]["datos"]["sin_acceso"] == ["T-200/22"]
    assert "no es la providencia" in avisos[0]["texto"] and "no rechazadas" in avisos[0]["texto"]


def test_una_pagina_de_bloqueo_se_consulta_una_sola_vez_para_varias_citas(cfg, monkeypatch):
    llamadas = _red(monkeypatch, PAGINA_DE_BLOQUEO)
    resultado = _verificar(cfg, _p("T-200/22"), _p("T-200/22", id_="c2"))
    assert len(llamadas) == 1
    assert [r.estado for r in resultado] == ["alerta", "alerta"]


def test_una_cita_corta_con_una_pagina_de_bloqueo_sigue_rechazada_por_su_longitud(cfg, monkeypatch):
    _red(monkeypatch, PAGINA_DE_BLOQUEO)
    (cv,) = _verificar(cfg, _p("T-200/22", "La tutela es subsidiaria."))
    assert cv.estado == "rechazada" and cv.relatoria == "inaccesible"
    assert any("mínimo exigido" in m for m in cv.motivos)


# --- #116: avisar antes de esperar ---


def test_se_avisa_antes_de_esperar_a_la_extension_conectada(cfg, monkeypatch, activo):
    _red_bloqueada(monkeypatch)
    vistos: list[list[str]] = []

    def pedir_pagina(url: str, espera_s: float = extension.ESPERA_S) -> Entrega:
        vistos.append(_textos(activo))
        return Entrega("ok", _pagina("T-200-22"))

    monkeypatch.setattr(extension, "conectada", lambda: True)
    monkeypatch.setattr(extension, "pedir_pagina", pedir_pagina)
    assert citas.consultar_relatoria(URL_T200, cfg).estado == "ok"
    (antes,) = vistos
    assert antes[-1] == "Pidiendo la relatoría de T-200/22 a la extensión de judicabot (puede tardar hasta 2 minutos)."
    evento = activo.leer(0)[0][-1]
    assert (evento["etapa"], evento["tipo"]) == ("verificacion", "lee")
    assert evento["datos"] == {"sentencia": "T-200/22", "origen": "extension", "espera_max_s": extension.ESPERA_S}


def test_no_se_avisa_de_una_espera_a_la_extension_si_no_hay_ninguna_conectada(cfg, monkeypatch, activo):
    _red_bloqueada(monkeypatch)
    _extension(monkeypatch, extension.NO_CONECTADA)
    monkeypatch.setattr(extension, "conectada", lambda: False)
    citas.consultar_relatoria(URL_T200, cfg)
    assert not any("Pidiendo" in t for t in _textos(activo))


def test_se_avisa_antes_de_descargar_la_relatoria_y_no_si_esta_en_cache(cfg, monkeypatch, activo):
    vistos: list[list[str]] = []

    def bajar(url: str):
        vistos.append(_textos(activo))
        return _pagina("T-200-22"), ""

    monkeypatch.setattr(citas, "_bajar_pagina", bajar)
    citas.consultar_relatoria(URL_T200, cfg)
    assert vistos == [["Consultando la relatoría de la Corte para T-200/22 (puede tardar hasta 60 s)."]]
    antes = len(_textos(activo))
    citas.consultar_relatoria(URL_T200, cfg)
    assert len(_textos(activo)) == antes and len(vistos) == 1


def test_la_consulta_suelta_de_relatoria_sin_proceso_no_emite_ni_falla(cfg, monkeypatch):
    _red(monkeypatch, _pagina("T-200-22"))
    assert eventos._ACTUAL.get() is None
    assert citas.consultar_relatoria(URL_T200, cfg).estado == "ok"


def test_una_espera_larga_repite_el_aviso_con_los_segundos_y_deja_de_hacerlo_al_terminar(activo):
    with eventos.esperando("verificacion", "lee", "Esperando.", lambda s: f"Sigue esperando ({s} s).", {"x": 1}, cada_s=0.05):
        time.sleep(0.4)
    avisos = _textos(activo)
    assert avisos[0] == "Esperando." and len(avisos) >= 3
    assert all(t.startswith("Sigue esperando (") and t.endswith(" s).") for t in avisos[1:])
    n = len(avisos)
    time.sleep(0.2)
    assert len(_textos(activo)) == n
    assert all(e["datos"] == {"x": 1} for e in activo.leer(0)[0])


def test_una_espera_corta_solo_emite_el_aviso_inicial(activo):
    with eventos.esperando("verificacion", "lee", "Esperando.", lambda s: "tarde", cada_s=5):
        pass
    assert _textos(activo) == ["Esperando."]


def test_una_espera_que_falla_deja_de_avisar_y_propaga_el_error(activo):
    with pytest.raises(RuntimeError):
        with eventos.esperando("verificacion", "lee", "Esperando.", lambda s: "tarde", cada_s=0.05):
            raise RuntimeError("falló")
    n = len(_textos(activo))
    time.sleep(0.2)
    assert len(_textos(activo)) == n


def test_esperar_sin_proceso_activo_no_emite_ni_lanza():
    assert eventos._ACTUAL.get() is None
    with eventos.esperando("verificacion", "lee", "Esperando.", lambda s: "tarde", cada_s=0.01):
        time.sleep(0.05)
