from __future__ import annotations

import json
import logging
import os

import pytest
from test_api import caso, sin_red  # noqa: F401

from tutela2 import almacenamiento, api, expediente

ROTO = "{no es json"


def _sin_jerga(texto: str) -> None:
    for jerga in ("validation error", "pydantic", "Invalid JSON", "errors.pydantic.dev", "Ingesta", "DatosAuto"):
        assert jerga not in texto


def test_un_caso_json_ilegible_se_dice_en_espanol_y_dice_que_hacer(caso):
    assert api.nuevo(caso)["ok"]
    (caso / "caso.json").write_text(ROTO, encoding="utf-8")
    r = api.estado(caso)
    assert r["estado"] == "error" and r["ok"] is False
    assert r["error"] == api.INGESTA_ILEGIBLE and "Procesar los documentos" in r["error"]
    _sin_jerga(r["error"])


@pytest.mark.parametrize("contenido", [ROTO, "", "[]", '{"documentos": "x"}', "\x00\x01"])
def test_procesar_de_nuevo_reescribe_un_caso_json_ilegible_y_avisa_de_los_roles(caso, contenido):
    api.nuevo(caso)
    api.revisar(caso, {"1a-003": "anexo"}, None)
    (caso / "caso.json").write_text(contenido, encoding="utf-8")
    r = api.nuevo(caso)
    assert r["ok"] and r["estado"] == "revision", r["error"]
    assert api.ROLES_NO_CONSERVADOS in r["resumen"]["alertas"]
    doc = next(d for d in r["resumen"]["documentos"] if d["doc_id"] == "1a-003")
    assert doc["rol_origen"] != "usuario"
    json.loads((caso / "caso.json").read_text(encoding="utf-8"))
    assert api.estado(caso)["estado"] == "revision"


def test_un_caso_json_sano_no_agrega_el_aviso_de_roles(caso):
    api.nuevo(caso)
    r = api.nuevo(caso)
    assert api.ROLES_NO_CONSERVADOS not in r["resumen"]["alertas"]


def test_no_se_descarta_el_trabajo_si_falla_la_lectura_de_un_caso_danado(caso, monkeypatch):
    assert api.nuevo(caso)["ok"]
    anterior = caso / "caso.json"
    anterior.write_text(ROTO, encoding="utf-8")
    decision = caso / "decision.json"
    decision.write_text("{}", encoding="utf-8")

    def falla(*args):
        raise ValueError("No se pudieron leer los insumos")

    monkeypatch.setattr(api.ingest, "ingerir", falla)
    assert not api.nuevo(caso, descartar=True)["ok"]
    assert anterior.read_text(encoding="utf-8") == ROTO
    assert decision.read_text(encoding="utf-8") == "{}"


def test_un_caso_json_ilegible_tambien_se_dice_en_espanol_al_revisar_e_iniciar(caso):
    api.nuevo(caso)
    (caso / "caso.json").write_text(ROTO, encoding="utf-8")
    for r in (api.revisar(caso, {"1a-003": "anexo"}, None), api.iniciar(caso)):
        assert r["ok"] is False and r["error"] == api.INGESTA_ILEGIBLE


def test_el_detalle_tecnico_del_caso_json_ilegible_queda_en_el_registro_no_en_la_respuesta(caso, caplog):
    api.nuevo(caso)
    (caso / "caso.json").write_text(ROTO, encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="tutela2"):
        r = api.estado(caso)
    _sin_jerga(r["error"])
    assert any("Invalid JSON" in str(rec.args) for rec in caplog.records)


def test_un_auto_json_ilegible_no_impide_revisar_y_se_reescribe(caso):
    api.nuevo(caso)
    (caso / "auto.json").write_text(ROTO, encoding="utf-8")
    r = api.revisar(caso, None, {"accionante": "Ana Ejemplo"})
    assert r["ok"], r["error"]
    assert json.loads((caso / "auto.json").read_text(encoding="utf-8"))["accionante"] == "Ana Ejemplo"


def test_un_auto_json_ilegible_no_rompe_los_documentos_generados(caso):
    api.nuevo(caso)
    (caso / "auto.json").write_text(ROTO, encoding="utf-8")
    r = api.revisar(caso, {"1a-003": "anexo"}, None)
    assert r["ok"], r["error"]


def test_leer_auto_distingue_ausente_ilegible_y_sano(tmp_path):
    assert expediente.leer_auto(tmp_path) is None
    (tmp_path / "auto.json").write_text(ROTO, encoding="utf-8")
    assert expediente.leer_auto(tmp_path) is None
    (tmp_path / "auto.json").write_text('{"accionante": "Ana"}', encoding="utf-8")
    assert expediente.leer_auto(tmp_path).accionante == "Ana"


def test_escribir_atomico_reemplaza_sin_dejar_temporales(tmp_path):
    ruta = tmp_path / "caso.json"
    almacenamiento.escribir_atomico(ruta, "uno")
    almacenamiento.escribir_atomico(ruta, "dos")
    assert ruta.read_text(encoding="utf-8") == "dos"
    almacenamiento.escribir_atomico(tmp_path / "d.json", b"bytes")
    assert (tmp_path / "d.json").read_bytes() == b"bytes"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["caso.json", "d.json"]


def test_una_escritura_interrumpida_deja_el_archivo_anterior_intacto(tmp_path, monkeypatch):
    ruta = tmp_path / "caso.json"
    ruta.write_text("bueno", encoding="utf-8")

    def corta(origen, destino):
        raise OSError("se cortó")

    monkeypatch.setattr(os, "replace", corta)
    with pytest.raises(OSError):
        almacenamiento.escribir_atomico(ruta, "a medias")
    assert ruta.read_text(encoding="utf-8") == "bueno"
    assert [p.name for p in tmp_path.iterdir()] == ["caso.json"]


def test_nuevo_y_revisar_escriben_caso_json_de_forma_atomica(caso, monkeypatch):
    escritas = []
    real = almacenamiento.escribir_atomico
    monkeypatch.setattr(almacenamiento, "escribir_atomico", lambda ruta, datos: (escritas.append(ruta.name), real(ruta, datos))[1])
    api.nuevo(caso)
    api.revisar(caso, {"1a-003": "anexo"}, {"accionante": "Ana"})
    assert escritas.count("caso.json") == 2 and "auto.json" in escritas
