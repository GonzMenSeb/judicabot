from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from test_graph import Verificador, ingesta_sintetica
from rendimiento import escalar

from tutela2 import api, cli, eventos, ingest, llm, server
from tutela2 import citas as citas_real
from tutela2.config import Config, LLMConfig
from tutela2.models import Doc, Ingesta, Pagina

ESCRITO_ID, FALLO_ID, IMPUGNACION_ID = "1a-001", "1a-004", "1a-005"


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


@pytest.fixture
def caso(tmp_path):
    carpeta = tmp_path / "caso-sin-texto"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    return carpeta


def _ciegas(ing: Ingesta, *ids: str) -> Ingesta:
    for d in ing.documentos:
        if d.doc_id in ids:
            d.paginas = [Pagina(n=p.n, texto="", sin_texto=True) for p in d.paginas]
    return ing


def _con(monkeypatch, caso: Path, *ciegas: str) -> dict:
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: _ciegas(ingesta_sintetica(), *ciegas), raising=False)
    return api.nuevo(caso)


def _doc(doc_id: str, rol: str, paginas: list[str]) -> Doc:
    return Doc(
        doc_id=doc_id,
        ruta=f"{doc_id}.pdf",
        nombre=f"{doc_id}.pdf",
        instancia="1a",
        rol=rol,
        sha256=doc_id,
        paginas=[Pagina(n=n, texto=t, sin_texto=not t) for n, t in enumerate(paginas, 1)],
    )


def _ids(ing: Ingesta) -> list[str]:
    return [d.doc_id for d in ingest.obligatorios_sin_texto(ing)]


def test_un_expediente_legible_no_tiene_piezas_sin_texto():
    assert _ids(ingesta_sintetica()) == []


@pytest.mark.parametrize(
    "ciegas",
    [(FALLO_ID,), (IMPUGNACION_ID,), (ESCRITO_ID,), (FALLO_ID, IMPUGNACION_ID), (ESCRITO_ID, FALLO_ID, IMPUGNACION_ID)],
)
def test_pieza_obligatoria_con_todas_las_paginas_sin_texto_se_marca(ciegas):
    assert sorted(_ids(_ciegas(ingesta_sintetica(), *ciegas))) == sorted(ciegas)


def test_una_pagina_con_texto_basta_para_que_la_pieza_se_lea():
    ing = ingesta_sintetica()
    fallo = next(d for d in ing.documentos if d.doc_id == FALLO_ID)
    fallo.paginas = [Pagina(n=1, texto="", sin_texto=True), Pagina(n=2, texto=fallo.paginas[0].texto)]
    assert _ids(ing) == []


def test_otro_documento_legible_del_mismo_rol_cubre_la_pieza():
    ing = _ciegas(ingesta_sintetica(), FALLO_ID)
    ing.documentos.append(_doc("1a-010", "fallo_a_quo", ["Texto legible del fallo de primera instancia."]))
    assert _ids(ing) == []
    ing.documentos.pop()
    ing.documentos.append(_doc("1a-010", "fallo_a_quo", [""]))
    assert sorted(_ids(ing)) == [FALLO_ID, "1a-010"]


def test_el_texto_de_ruido_no_llega_al_modelo_y_no_cubre_la_pieza():
    ing = ingesta_sintetica()
    escrito = next(d for d in ing.documentos if d.doc_id == ESCRITO_ID)
    escrito.ruido = True
    assert _ids(ing) == [ESCRITO_ID]
    escrito.ruido = False
    escrito.paginas = [Pagina(n=1, texto="Certificado de existencia", ruido=True), Pagina(n=2, texto="", sin_texto=True)]
    assert _ids(ing) == [ESCRITO_ID]
    escrito.paginas = [Pagina(n=1, texto="Certificado de existencia", ruido=True), Pagina(n=2, texto="Hechos de la tutela.")]
    assert _ids(ing) == []


def test_un_certificado_forzado_como_escrito_de_tutela_pide_confirmacion(tmp_path):
    from test_ingest import caso_sintetico, por_nombre

    caso_sintetico(tmp_path)
    ing = ingest.ingerir(tmp_path, Config(ocr=False))
    solo = por_nombre(ing, "010SoloCertificado.txt")
    escrito = por_nombre(ing, "002Escrito.txt")
    assert solo.ruido and "Certificado" in solo.motivo_ruido and _ids(ing) == []

    forzado = ingest.reaplicar(ing, {escrito.doc_id: "anexo", solo.doc_id: "escrito_tutela"})
    assert forzado.faltantes == [] and _ids(forzado) == [solo.doc_id]
    assert ingest.texto_para_llm(forzado, {"escrito_tutela"}) == ""
    assert "Escrito de tutela (010SoloCertificado.txt)" in ingest.aviso_sin_texto(forzado, None)


def test_documentos_ajenos_o_para_revisar_sin_texto_no_cuentan():
    ing = _ciegas(ingesta_sintetica(), FALLO_ID, IMPUGNACION_ID)
    ing.docs_ajenos, ing.docs_revisar = [FALLO_ID], [IMPUGNACION_ID]
    assert _ids(ing) == []


def test_documentos_sin_texto_de_otros_roles_no_cuentan():
    ing = _ciegas(ingesta_sintetica(), "1a-002", "1a-003", "1a-006")
    ing.documentos.append(_doc("1a-010", "anexo", [""]))
    assert _ids(ing) == []


def test_aviso_nombra_la_pieza_y_su_archivo_y_respeta_las_confirmadas():
    ing = _ciegas(ingesta_sintetica(), FALLO_ID, IMPUGNACION_ID)
    aviso = ingest.aviso_sin_texto(ing, None)
    assert "Fallo de primera instancia (006FalloTutela.pdf)" in aviso and "Impugnación (008ImpugnacionTutela.pdf)" in aviso
    assert "confirme" in aviso
    solo_impugnacion = ingest.aviso_sin_texto(ing, [FALLO_ID])
    assert "Impugnación" in solo_impugnacion and "Fallo de primera instancia" not in solo_impugnacion
    assert ingest.aviso_sin_texto(ing, [FALLO_ID, IMPUGNACION_ID]) is None
    assert ingest.aviso_sin_texto(ingesta_sintetica(), None) is None


def test_el_evento_de_verificacion_no_dice_que_estan_todas_cuando_una_no_se_lee():
    buffer = eventos.Buffer()
    token = eventos.activar(buffer)
    try:
        ingest._emitir_faltantes(_ciegas(ingesta_sintetica(), FALLO_ID))
        ingest._emitir_faltantes(ingesta_sintetica())
    finally:
        eventos.desactivar(token)
    textos = [e["texto"] for e in buffer.leer(0)[0]]
    assert "sin texto legible: 006FalloTutela.pdf" in textos[0] and not textos[0].startswith("Están")
    assert textos[1].startswith("Están los documentos obligatorios")


def test_resumen_expone_las_piezas_sin_texto_y_no_las_cuenta_como_faltantes(caso, monkeypatch):
    r = _con(monkeypatch, caso, FALLO_ID, IMPUGNACION_ID)
    assert r["ok"] and r["estado"] == "revision"
    assert r["resumen"]["faltantes"] == []
    assert r["resumen"]["obligatorios_sin_texto"] == [FALLO_ID, IMPUGNACION_ID]
    assert api.estado(caso)["resumen"]["obligatorios_sin_texto"] == [FALLO_ID, IMPUGNACION_ID]


def test_caso_legible_no_pide_confirmacion(caso, monkeypatch):
    r = _con(monkeypatch, caso)
    assert r["resumen"]["obligatorios_sin_texto"] == []
    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]


def test_iniciar_con_una_pieza_sin_texto_se_detiene_sin_abrir_el_hilo_ni_llamar_al_modelo(caso, monkeypatch):
    _con(monkeypatch, caso, FALLO_ID)

    def no_debe_llamarse(cfg):
        raise AssertionError("no debe construirse el cliente del modelo")

    monkeypatch.setattr(llm, "cliente_para", no_debe_llamarse)
    r = api.iniciar(caso)
    assert not r["ok"] and r["estado"] == "revision"
    assert "Fallo de primera instancia (006FalloTutela.pdf)" in r["error"]
    assert r["resumen"]["obligatorios_sin_texto"] == [FALLO_ID]
    assert not (caso / "hilo.sqlite").exists() and not (caso / "decision.json").exists()
    assert api.estado(caso)["estado"] == "revision"


def test_iniciar_confirmado_redacta_y_deja_el_hilo(caso, monkeypatch):
    _con(monkeypatch, caso, FALLO_ID)
    r = api.iniciar(caso, confirmar_sin_texto=[FALLO_ID])
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    assert (caso / "hilo.sqlite").exists()


def test_confirmar_una_sola_de_varias_no_basta(caso, monkeypatch):
    _con(monkeypatch, caso, FALLO_ID, IMPUGNACION_ID)
    r = api.iniciar(caso, confirmar_sin_texto=[FALLO_ID])
    assert not r["ok"] and "Impugnación" in r["error"] and "Fallo de primera instancia" not in r["error"]
    assert not (caso / "hilo.sqlite").exists()
    r = api.iniciar(caso, confirmar_sin_texto=[FALLO_ID, IMPUGNACION_ID])
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]


def test_las_tres_piezas_sin_texto_piden_confirmar_las_tres(caso, monkeypatch):
    _con(monkeypatch, caso, ESCRITO_ID, FALLO_ID, IMPUGNACION_ID)
    r = api.iniciar(caso)
    assert not r["ok"] and r["resumen"]["obligatorios_sin_texto"] == [ESCRITO_ID, FALLO_ID, IMPUGNACION_ID]
    for pieza in ("Escrito de tutela", "Fallo de primera instancia", "Impugnación"):
        assert pieza in r["error"]
    r = api.iniciar(caso, confirmar_sin_texto=[ESCRITO_ID, FALLO_ID, IMPUGNACION_ID])
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]


def test_un_caso_incompleto_sigue_diciendo_que_faltan_piezas(caso, monkeypatch):
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: _ciegas(ingesta_sintetica(["impugnacion"]), FALLO_ID), raising=False)
    api.nuevo(caso)
    r = api.iniciar(caso, confirmar_sin_texto=[FALLO_ID])
    assert not r["ok"] and r["estado"] == "incompleto" and "Faltan documentos obligatorios: impugnacion" in r["error"]


def test_cli_pide_confirmar_con_los_ids_y_acepta_la_confirmacion(caso, monkeypatch, capsys):
    _con(monkeypatch, caso, FALLO_ID, IMPUGNACION_ID)
    assert cli.main(["iniciar", "--caso", str(caso)]) == 1
    salida = json.loads(capsys.readouterr().out)
    assert "--confirmar-sin-texto 1a-004 1a-005" in salida["error"]
    assert not (caso / "hilo.sqlite").exists()
    assert cli.main(["iniciar", "--caso", str(caso), "--confirmar-sin-texto", FALLO_ID, IMPUGNACION_ID]) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "esperando_decision"


def test_cli_de_un_caso_legible_inicia_sin_confirmar(caso, monkeypatch, capsys):
    _con(monkeypatch, caso)
    assert cli.main(["iniciar", "--caso", str(caso)]) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "esperando_decision"


def _pdf_en_blanco(ruta: Path, paginas: int) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    w = PdfWriter()
    for _ in range(paginas):
        w.add_blank_page(width=200, height=200)
    with ruta.open("wb") as f:
        w.write(f)


def test_flujo_real_de_documentos_forzados_a_mano_como_en_el_informe(caso):
    from test_ingest import ESCRITO, P1

    (caso / "insumos" / P1).mkdir(parents=True)
    (caso / "insumos" / P1 / "002Escrito.txt").write_text(ESCRITO, encoding="utf-8")
    _pdf_en_blanco(caso / "insumos" / P1 / "005.pdf", 5)
    _pdf_en_blanco(caso / "insumos" / P1 / "006.pdf", 2)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False, ocr=False)
    (caso / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")

    r = api.nuevo(caso)
    assert r["estado"] == "incompleto" and r["resumen"]["faltantes"] == ["fallo_a_quo", "impugnacion"]
    ids = {d["nombre"]: d["doc_id"] for d in r["resumen"]["documentos"]}
    assert r["resumen"]["obligatorios_sin_texto"] == []

    r = api.revisar(caso, {ids["005.pdf"]: "fallo_a_quo", ids["006.pdf"]: "impugnacion"})
    assert r["ok"] and r["estado"] == "revision" and r["resumen"]["faltantes"] == []
    ciegos = [ids["005.pdf"], ids["006.pdf"]]
    assert r["resumen"]["obligatorios_sin_texto"] == ciegos

    r = api.iniciar(caso)
    assert not r["ok"] and "005.pdf" in r["error"] and "006.pdf" in r["error"]
    assert not (caso / "hilo.sqlite").exists()
    r = api.iniciar(caso, confirmar_sin_texto=ciegos)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path))
    monkeypatch.delenv("JUDICABOT_PASSWORD", raising=False)
    server.JOBS.clear()
    return TestClient(server.app, base_url="http://127.0.0.1")


def _esperar(cliente: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    limite = time.time() + escalar(timeout)
    while time.time() < limite:
        job = cliente.get(f"/api/jobs/{job_id}").json()
        if job["estado"] != "corriendo":
            return job
        time.sleep(0.05)
    raise AssertionError("el job no terminó")


def test_run_iniciar_rechaza_con_422_antes_de_crear_el_trabajo(caso, cliente, monkeypatch):
    _con(monkeypatch, caso, FALLO_ID)
    r = cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": "iniciar"})
    assert r.status_code == 422
    detalle = r.json()["detail"]
    assert detalle["codigo"] == "obligatorios_sin_texto"
    assert "Fallo de primera instancia (006FalloTutela.pdf)" in detalle["mensaje"]
    assert not server.JOBS and not (caso / "hilo.sqlite").exists()
    r = cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": "iniciar", "confirmar_sin_texto": ["otro-id"]})
    assert r.status_code == 422 and not server.JOBS


def test_run_iniciar_confirmado_corre_la_redaccion(caso, cliente, monkeypatch):
    _con(monkeypatch, caso, FALLO_ID)
    r = cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": "iniciar", "confirmar_sin_texto": [FALLO_ID]})
    assert r.status_code == 200
    job = _esperar(cliente, r.json()["job_id"])
    assert job["estado"] == "terminado" and job["resultado"]["estado"] == "esperando_decision"


def test_run_iniciar_de_un_caso_legible_no_pide_confirmacion(caso, cliente, monkeypatch):
    _con(monkeypatch, caso)
    r = cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": "iniciar"})
    assert r.status_code == 200
    assert _esperar(cliente, r.json()["job_id"])["resultado"]["estado"] == "esperando_decision"


def test_run_iniciar_con_caso_json_ilegible_no_cambia_de_comportamiento(caso, cliente):
    (caso / "caso.json").write_text("{", encoding="utf-8")
    r = cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": "iniciar"})
    assert r.status_code == 200
    assert _esperar(cliente, r.json()["job_id"])["estado"] == "error"


def test_estado_del_caso_expone_las_piezas_sin_texto(caso, cliente, monkeypatch):
    _con(monkeypatch, caso, FALLO_ID)
    cuerpo = cliente.get(f"/api/casos/{caso.name}/estado").json()
    assert cuerpo["estado"] == "revision" and cuerpo["resumen"]["obligatorios_sin_texto"] == [FALLO_ID]
