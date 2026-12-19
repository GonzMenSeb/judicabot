from __future__ import annotations

import json
import logging
import os

import pytest
from test_api import DECISION, caso, sin_red  # noqa: F401

from tutela2 import almacenamiento, api, expediente, salidas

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


@pytest.mark.parametrize("contenido", [ROTO, '{"firmante":"Ana Ejemplo","accionante":17,"fecha":"2026-10-07"}'])
def test_un_auto_json_ilegible_muestra_datos_recuperables_y_admite_reemplazo_confirmado(caso, contenido):
    assert api.nuevo(caso)["ok"]
    ruta = caso / "auto.json"
    ruta.write_text(contenido, encoding="utf-8")
    resumen = api.estado(caso)["resumen"]
    assert resumen["auto_ilegible"] is True
    assert resumen["auto"]["accionante"] == "Marta Ejemplo"
    assert resumen["auto"]["firmante"] == (None if contenido == ROTO else "Ana Ejemplo")
    assert resumen["auto"]["fecha"] == ("2026-10-06" if contenido == ROTO else "2026-10-07")
    r = api.revisar(caso, None, {**resumen["auto"], "accionante": "Marta corregida"})
    assert r["ok"], r["error"]
    assert r["resumen"]["auto_ilegible"] is False
    assert json.loads(ruta.read_text(encoding="utf-8")) == {**resumen["auto"], "accionante": "Marta corregida"}


def test_un_auto_json_ilegible_impide_regenerar_o_iniciar_sin_revisar_todos_los_datos(caso):
    assert api.nuevo(caso)["ok"]
    ruta = caso / "auto.json"
    anterior = (caso / "caso.json").read_bytes()
    salida = next(salidas.principal(caso).glob("*Auto*.docx"))
    auto_anterior = salida.read_bytes()
    ruta.write_text(ROTO, encoding="utf-8")
    roles = {"1a-003": "anexo"}
    for r in (api.revisar(caso, roles, None), api.revisar(caso, roles, {"accionante": "Ana"}), api.iniciar(caso)):
        assert r["estado"] == "revision" and r["ok"] is False
        assert "Guardar datos recuperados del auto" in r["error"]
        assert r["resumen"]["auto_ilegible"] is True
        _sin_jerga(r["error"])
    assert (caso / "caso.json").read_bytes() == anterior
    assert api.nuevo(caso)["resumen"]["auto_ilegible"] is True
    assert ruta.read_text(encoding="utf-8") == ROTO
    assert salida.read_bytes() == auto_anterior
    assert not (caso / "hilo.sqlite").exists()


def test_no_se_publica_el_auto_recuperado_si_falla_su_escritura(caso, monkeypatch):
    assert api.nuevo(caso)["ok"]
    ruta = caso / "auto.json"
    ruta.write_text(ROTO, encoding="utf-8")
    salida = next(salidas.principal(caso).glob("*Auto*.docx"))
    auto_anterior = salida.read_bytes()
    anterior = (caso / "caso.json").read_bytes()

    def falla(*_):
        raise OSError("Se interrumpió la escritura")

    monkeypatch.setattr(almacenamiento, "escribir_atomico", falla)
    r = api.revisar(caso, {"1a-003": "anexo"}, api.estado(caso)["resumen"]["auto"])
    assert not r["ok"]
    assert ruta.read_text(encoding="utf-8") == ROTO
    assert salida.read_bytes() == auto_anterior
    assert (caso / "caso.json").read_bytes() == anterior


def test_un_auto_json_ilegible_no_genera_el_fallo_ni_descarta_un_borrador(caso):
    assert api.nuevo(caso)["ok"]
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    ruta = caso / "auto.json"
    ruta.write_text(ROTO, encoding="utf-8")
    hilo = (caso / "hilo.sqlite").read_bytes()
    borrador = salidas.trabajo(caso) / "previo.docx"
    previo = borrador.read_bytes()
    r = api.decidir(caso, DECISION)
    assert not r["ok"] and r["estado"] == "esperando_decision"
    assert "restaurar una copia válida" in r["error"]
    ingesta = json.loads((caso / "caso.json").read_bytes())
    estado = {"ingesta": ingesta, "metadatos": ingesta["metadatos"], "decisiones": [DECISION]}
    with pytest.raises(expediente.AutoIlegible):
        expediente.generar_final(caso, estado, api.cfgmod.cargar(caso))
    assert not api.nuevo(caso, descartar=True)["ok"]
    assert (caso / "hilo.sqlite").read_bytes() == hilo
    assert borrador.read_bytes() == previo
    assert not (caso / "decision.json").exists()
    assert not list(salidas.principal(caso).glob("*FalloSegunda*"))


@pytest.mark.parametrize("contenido", [ROTO.encode(), b"[]", b"\xff"])
def test_leer_auto_distingue_ausente_ilegible_y_sano(tmp_path, contenido):
    assert expediente.leer_auto(tmp_path) is None
    (tmp_path / "auto.json").write_bytes(contenido)
    with pytest.raises(expediente.AutoIlegible):
        expediente.leer_auto(tmp_path)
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
