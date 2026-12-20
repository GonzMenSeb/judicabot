from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_graph import Verificador, ingesta_sintetica
from rendimiento import escalar

from tutela2 import api, ingest, server, validacion
from tutela2 import citas as citas_real
from tutela2 import config as cfgmod
from tutela2.config import Config, ConfigInvalida, JevConfig, LLMConfig


def _valido() -> dict:
    return json.loads(Config().model_dump_json())


def _con(*cambios: tuple[tuple[str, ...], object]) -> dict:
    datos = _valido()
    for ruta, valor in cambios:
        destino = datos
        for parte in ruta[:-1]:
            destino = destino[parte]
        destino[ruta[-1]] = valor
    return datos


INVALIDOS = [
    pytest.param((("rango_palabras",), {"antecedentes": []}), "rango_palabras", "«antecedentes» debe ser [mínimo, máximo]", id="rango-vacio"),
    pytest.param((("rango_palabras", "caso_concreto"), [1]), "rango_palabras", "«caso_concreto» debe ser [mínimo, máximo]", id="rango-un-valor"),
    pytest.param((("rango_palabras", "caso_concreto"), [3000, 100]), "rango_palabras", "0 ≤ mínimo ≤ máximo", id="rango-invertido"),
    pytest.param((("rango_palabras", "caso_concreto"), [-5, 100]), "rango_palabras", "0 ≤ mínimo ≤ máximo", id="rango-negativo"),
    pytest.param((("rango_palabras", "zzz"), [1, 2]), "rango_palabras", "la sección «zzz» no existe", id="rango-seccion-desconocida"),
    pytest.param((("llm", "timeout_s"), -1), "llm.timeout_s", "debe ser mayor que 0", id="timeout-negativo"),
    pytest.param((("llm", "timeout_s"), 0), "llm.timeout_s", "debe ser mayor que 0", id="timeout-cero"),
    pytest.param((("llm", "max_retries"), -3), "llm.max_retries", "debe ser al menos 0", id="reintentos-negativos"),
    pytest.param((("llm", "max_tokens"), 0), "llm.max_tokens", "debe ser mayor que 0", id="tokens-cero"),
    pytest.param((("llm", "max_tokens"), -10), "llm.max_tokens", "debe ser mayor que 0", id="tokens-negativos"),
    pytest.param((("llm", "modelo"), "  "), "llm.modelo", "no puede estar vacío", id="modelo-vacio"),
    pytest.param((("llm", "modelo_por_nodo"), {"inexistente": "x"}), "llm.modelo_por_nodo", "el nodo «inexistente» no existe", id="nodo-de-modelo-desconocido"),
    pytest.param((("llm", "effort_por_nodo"), {"inexistente": "low"}), "llm.effort_por_nodo", "el nodo «inexistente» no existe", id="nodo-de-esfuerzo-desconocido"),
    pytest.param((("jev", "concurrencia"), -1), "jev.concurrencia", "debe ser al menos 0", id="concurrencia-negativa"),
    pytest.param((("jev", "max_chars_cabecera"), -1), "jev.max_chars_cabecera", "debe ser al menos 0", id="cabecera-negativa"),
    pytest.param((("jev", "max_chars_sentido"), -1), "jev.max_chars_sentido", "debe ser al menos 0", id="sentido-negativo"),
    pytest.param((("max_intentos",), 0), "max_intentos", "debe ser al menos 1", id="intentos-cero"),
    pytest.param((("max_intentos",), -3), "max_intentos", "debe ser al menos 1", id="intentos-negativos"),
    pytest.param((("ngram",), 0), "ngram", "debe ser al menos 1", id="ngram-cero"),
    pytest.param((("ngram",), -1), "ngram", "debe ser al menos 1", id="ngram-negativo"),
    pytest.param((("cobertura_ok",), 5), "cobertura_ok", "debe ser como máximo 1", id="cobertura-ok-sobre-uno"),
    pytest.param((("cobertura_ok",), -1), "cobertura_ok", "debe ser al menos 0", id="cobertura-ok-negativa"),
    pytest.param((("cobertura_alerta",), 0.9), "cobertura_alerta", "no puede superar cobertura_ok", id="alerta-sobre-ok"),
    pytest.param((("cobertura_ok",), 0.3), "cobertura_alerta", "no puede superar cobertura_ok", id="ok-bajo-la-alerta-por-defecto"),
    pytest.param((("min_palabras_cita",), -5), "min_palabras_cita", "debe ser al menos 0", id="palabras-de-cita-negativas"),
    pytest.param((("min_citas_ok",), -1), "min_citas_ok", "debe ser al menos 0", id="citas-minimas-negativas"),
    pytest.param((("max_bloques_tematicos",), 0), "max_bloques_tematicos", "debe ser al menos 1", id="bloques-cero"),
    pytest.param((("jaccard_duplicados",), 2), "jaccard_duplicados", "debe ser como máximo 1", id="jaccard-sobre-uno"),
    pytest.param((("max_chars_documento",), -1), "max_chars_documento", "debe ser al menos 0", id="chars-documento-negativos"),
    pytest.param((("max_chars_documentos_caso",), -1), "max_chars_documentos_caso", "debe ser al menos 0", id="chars-caso-negativos"),
]


@pytest.mark.parametrize("cambio, campo, mensaje", INVALIDOS)
def test_el_modelo_rechaza_los_valores_que_romperian_la_redaccion(cambio, campo, mensaje):
    with pytest.raises(ValidationError) as exc:
        Config.model_validate(_con(cambio))
    assert exc.value.errors()[0]["loc"] == tuple(campo.split("."))
    assert mensaje in validacion.motivos(exc.value)


def test_los_valores_en_el_limite_se_aceptan():
    cfg = Config.model_validate(
        _con(
            (("max_intentos",), 1),
            (("ngram",), 1),
            (("min_palabras_cita",), 0),
            (("min_citas_ok",), 0),
            (("max_bloques_tematicos",), 1),
            (("cobertura_ok",), 1),
            (("cobertura_alerta",), 1),
            (("jaccard_duplicados",), 0),
            (("llm", "max_retries"), 0),
            (("llm", "max_tokens"), 1),
            (("llm", "timeout_s"), 0.5),
            (("jev", "concurrencia"), 0),
            (("jev", "max_chars_cabecera"), 0),
            (("jev", "max_chars_sentido"), 0),
            (("max_chars_documento",), 0),
            (("max_chars_documentos_caso",), 0),
            (("rango_palabras", "antecedentes"), [0, 1]),
        )
    )
    assert cfg.max_intentos == 1 and cfg.llm.max_retries == 0 and cfg.rango_palabras["antecedentes"] == [0, 1]


@pytest.mark.parametrize("valor", [float("inf"), float("-inf"), float("nan")])
def test_los_decimales_no_finitos_se_rechazan(valor):
    for cambio in ((("llm", "timeout_s"), valor), (("cobertura_ok",), valor), (("jaccard_duplicados",), valor)):
        with pytest.raises(ValidationError):
            Config.model_validate(_con(cambio))


def test_un_rango_de_palabras_parcial_se_completa_con_los_valores_por_defecto():
    cfg = Config.model_validate({"rango_palabras": {"caso_concreto": [900, 3000]}})
    assert cfg.rango_palabras == {**cfgmod.RANGO_PALABRAS, "caso_concreto": [900, 3000]}
    Config().rango_palabras["antecedentes"][0] = 1
    assert Config().rango_palabras == cfgmod.RANGO_PALABRAS


def test_la_configuracion_por_defecto_sigue_siendo_valida_ida_y_vuelta():
    assert Config.model_validate_json(Config().model_dump_json()) == Config()
    assert Config(llm=LLMConfig(proveedor="fake"), jev=JevConfig(modo="sombra")).jev.modo == "sombra"


@pytest.fixture
def carpeta(tmp_path):
    carpeta = tmp_path / "caso-prueba"
    carpeta.mkdir()
    return carpeta


def _escribir(carpeta, contenido: bytes) -> None:
    (carpeta / "config.json").write_bytes(contenido)


def test_cargar_tolera_el_bom_del_bloc_de_notas(carpeta):
    contenido = Config(max_intentos=2).model_dump_json(indent=2).encode("utf-8")
    _escribir(carpeta, b"\xef\xbb\xbf" + contenido)
    assert cfgmod.cargar(carpeta, entorno=False).max_intentos == 2


def test_cargar_con_json_invalido_nombra_el_archivo_el_caso_y_la_posicion(carpeta):
    _escribir(carpeta, b"{oops")
    with pytest.raises(ConfigInvalida) as exc:
        cfgmod.cargar(carpeta)
    texto = str(exc.value)
    assert "config.json" in texto and "«caso-prueba»" in texto and "línea 1, columna 2" in texto
    assert "Expecting" not in texto and "administrador" in texto


def test_cargar_con_codificacion_ansi_dice_que_hay_que_guardarlo_como_utf8(carpeta):
    contenido = Config(llm=LLMConfig(modelo="modelo-ñandú")).model_dump_json(indent=2)
    _escribir(carpeta, contenido.encode("cp1252"))
    with pytest.raises(ConfigInvalida) as exc:
        cfgmod.cargar(carpeta, entorno=False)
    texto = str(exc.value)
    assert "config.json" in texto and "«caso-prueba»" in texto and "UTF-8" in texto
    assert "codec" not in texto and "0x" not in texto


def test_cargar_un_archivo_vacio_o_que_no_es_un_objeto(carpeta):
    _escribir(carpeta, b"  \n")
    with pytest.raises(ConfigInvalida, match="está vacío"):
        cfgmod.cargar(carpeta)
    _escribir(carpeta, b"[1, 2]")
    with pytest.raises(ConfigInvalida, match="objeto JSON"):
        cfgmod.cargar(carpeta)


def test_cargar_con_valores_invalidos_los_explica_por_campo_y_en_espanol(carpeta):
    _escribir(carpeta, json.dumps({"llm": {"proveedor": "openai"}, "max_intentos": "tres", "ngram": 0}).encode("utf-8"))
    with pytest.raises(ConfigInvalida) as exc:
        cfgmod.cargar(carpeta)
    texto = str(exc.value)
    assert "config.json" in texto and "«caso-prueba»" in texto
    assert "llm.proveedor: debe ser uno de: anthropic, gemini o fake." in texto
    assert "max_intentos: debe ser un número entero." in texto
    assert "ngram: debe ser al menos 1." in texto
    for crudo in ("validation error", "pydantic", "https://", "Input should", "type=", "input_value"):
        assert crudo not in texto


def test_un_config_de_antes_con_el_rango_de_palabras_parcial_sigue_leyendose(carpeta):
    datos = _valido()
    datos["rango_palabras"] = {"caso_concreto": [900, 3000]}
    _escribir(carpeta, json.dumps(datos).encode("utf-8"))
    cfg = cfgmod.cargar(carpeta, entorno=False)
    assert cfg.rango_palabras["caso_concreto"] == [900, 3000]
    assert cfg.rango_palabras["antecedentes"] == cfgmod.RANGO_PALABRAS["antecedentes"]


def test_guardar_escribe_de_forma_atomica_y_no_deja_temporales(carpeta):
    cfgmod.guardar(carpeta, Config(max_intentos=4))
    assert cfgmod.cargar(carpeta, entorno=False).max_intentos == 4
    assert sorted(p.name for p in carpeta.iterdir()) == ["config.json"]


@pytest.fixture
def casos(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.setenv("TUTELA2_PROVEEDOR", "fake")
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    server.JOBS.clear()
    return tmp_path / "casos"


@pytest.fixture
def caso_dir(casos):
    carpeta = casos / "caso-uno"
    (carpeta / "insumos").mkdir(parents=True)
    cfgmod.guardar(carpeta, Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False))
    return carpeta


@pytest.fixture
def cliente(casos, caso_dir) -> TestClient:
    return TestClient(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)


def _esperar(cliente: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    limite = time.time() + escalar(timeout)
    while time.time() < limite:
        job = cliente.get(f"/api/jobs/{job_id}").json()
        if job["estado"] != "corriendo":
            return job
        time.sleep(0.02)
    raise AssertionError("el job no terminó")


def test_get_config_con_codificacion_invalida_es_422_y_no_500(cliente, caso_dir):
    (caso_dir / "config.json").write_bytes(Config(llm=LLMConfig(modelo="ñandú")).model_dump_json().encode("cp1252"))
    r = cliente.get("/api/casos/caso-uno/config")
    assert r.status_code == 422
    assert "config.json" in r.json()["detail"] and "UTF-8" in r.json()["detail"] and "«caso-uno»" in r.json()["detail"]


def test_get_config_tolera_el_bom_y_explica_el_json_invalido(cliente, caso_dir):
    (caso_dir / "config.json").write_bytes(b"\xef\xbb\xbf" + Config().model_dump_json().encode("utf-8"))
    assert cliente.get("/api/casos/caso-uno/config").status_code == 200
    (caso_dir / "config.json").write_text("{oops", encoding="utf-8")
    r = cliente.get("/api/casos/caso-uno/config")
    assert r.status_code == 422 and "no es un JSON válido (línea 1, columna 2)" in r.json()["detail"]


@pytest.mark.parametrize("cambio, campo, mensaje", INVALIDOS)
def test_put_config_rechaza_los_valores_invalidos_con_un_mensaje_por_campo(cliente, caso_dir, cambio, campo, mensaje):
    antes = (caso_dir / "config.json").read_bytes()
    r = cliente.put("/api/casos/caso-uno/config", json=_con(cambio))
    assert r.status_code == 422, r.text
    [error] = [e for e in r.json()["detail"]["errores"] if e["campo"] == campo]
    assert mensaje in error["mensaje"]
    assert (caso_dir / "config.json").read_bytes() == antes


@pytest.mark.parametrize("literal", ["Infinity", "-Infinity", "NaN"])
def test_put_config_con_un_decimal_no_finito_se_rechaza_en_vez_de_dejar_el_archivo_ilegible(cliente, caso_dir, literal):
    cuerpo = json.dumps(_valido()).replace('"timeout_s": 1200.0', f'"timeout_s": {literal}')
    r = cliente.put("/api/casos/caso-uno/config", content=cuerpo, headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert r.json()["detail"]["errores"] == [{"campo": "llm.timeout_s", "mensaje": "debe ser un número finito."}]
    assert cliente.get("/api/casos/caso-uno/config").status_code == 200


def test_put_config_completa_un_rango_de_palabras_parcial_y_lo_devuelve_completo(cliente, caso_dir):
    cuerpo = {**_valido(), "rango_palabras": {"caso_concreto": [900, 3000]}}
    r = cliente.put("/api/casos/caso-uno/config", json=cuerpo)
    assert r.status_code == 200
    esperado = {**cfgmod.RANGO_PALABRAS, "caso_concreto": [900, 3000]}
    assert r.json()["rango_palabras"] == esperado
    assert json.loads((caso_dir / "config.json").read_text(encoding="utf-8"))["rango_palabras"] == esperado


def test_put_config_valida_se_acepta_y_se_lee_de_vuelta(cliente, caso_dir):
    cuerpo = _con((("llm", "timeout_s"), 30), (("llm", "max_retries"), 0), (("max_intentos",), 2), (("cobertura_alerta",), 0.8))
    r = cliente.put("/api/casos/caso-uno/config", json=cuerpo)
    assert r.status_code == 200
    leido = cliente.get("/api/casos/caso-uno/config").json()
    assert leido["llm"]["timeout_s"] == 30 and leido["max_intentos"] == 2 and leido["cobertura_alerta"] == 0.8


def test_estado_de_un_caso_por_revisar_avisa_del_config_roto_sin_ocultar_los_documentos(cliente, caso_dir):
    assert api.nuevo(caso_dir)["estado"] == "revision"
    sano = cliente.get("/api/casos/caso-uno/estado").json()
    assert sano["estado"] == "revision" and sano["error"] is None and sano["resumen"]["documentos"]
    (caso_dir / "config.json").write_text('{"max_intentos": 0}', encoding="utf-8")
    roto = cliente.get("/api/casos/caso-uno/estado").json()
    assert roto["estado"] == "revision" and roto["ok"] is False
    assert "config.json" in roto["error"] and "max_intentos: debe ser al menos 1." in roto["error"]
    assert roto["resumen"]["documentos"] == sano["resumen"]["documentos"]
    cfgmod.guardar(caso_dir, Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False))
    assert cliente.get("/api/casos/caso-uno/estado").json()["error"] is None


def test_iniciar_con_el_config_roto_falla_con_el_mensaje_que_nombra_el_archivo(cliente, caso_dir):
    assert api.nuevo(caso_dir)["estado"] == "revision"
    (caso_dir / "config.json").write_bytes(b"{oops")
    job = _esperar(cliente, cliente.post("/api/casos/caso-uno/run", json={"cmd": "iniciar"}).json()["job_id"])
    assert job["estado"] == "error"
    assert "config.json" in job["error"] and "«caso-uno»" in job["error"] and "línea 1, columna 2" in job["error"]
    assert "Expecting" not in job["error"]


def test_continuar_con_el_config_roto_falla_con_el_mensaje_que_nombra_el_archivo(cliente, caso_dir):
    assert api.nuevo(caso_dir)["estado"] == "revision"
    assert api.iniciar(caso_dir)["estado"] == "esperando_decision"
    (caso_dir / "config.json").write_bytes(b"\xef\xbb\xbf" + b'{"max_intentos": 0}')
    job = _esperar(cliente, cliente.post("/api/casos/caso-uno/run", json={"cmd": "continuar"}).json()["job_id"])
    assert job["estado"] == "error"
    assert "config.json" in job["error"] and "max_intentos: debe ser al menos 1." in job["error"]
    assert "validation error" not in job["error"]


def test_estado_de_un_caso_ya_iniciado_con_el_config_roto_dice_que_archivo_corregir(cliente, caso_dir):
    assert api.nuevo(caso_dir)["estado"] == "revision"
    assert api.iniciar(caso_dir)["estado"] == "esperando_decision"
    (caso_dir / "config.json").write_text('{"llm": {"proveedor": "zzz"}, "max_intentos": "tres"}', encoding="utf-8")
    r = cliente.get("/api/casos/caso-uno/estado")
    assert r.status_code == 200
    estado = r.json()
    assert estado["estado"] == "error" and estado["ok"] is False
    assert "config.json" in estado["error"] and "llm.proveedor: debe ser uno de: anthropic, gemini o fake." in estado["error"]
    assert "validation error" not in estado["error"]
    cfgmod.guardar(caso_dir, Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False))
    assert cliente.get("/api/casos/caso-uno/estado").json()["estado"] == "esperando_decision"


def test_una_ruta_que_lee_la_configuracion_responde_422_y_no_500(cliente, caso_dir):
    assert api.nuevo(caso_dir)["estado"] == "revision"
    (caso_dir / "config.json").write_text("{oops", encoding="utf-8")
    r = cliente.post("/api/casos/caso-uno/formato")
    assert r.status_code == 422 and "config.json" in r.json()["detail"] and "«caso-uno»" in r.json()["detail"]
