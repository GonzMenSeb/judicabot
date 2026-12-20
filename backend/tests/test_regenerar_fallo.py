"""Un fallo terminado se puede regenerar sin llamar al proveedor, y un fallo que no se puede regenerar se conserva (JUDI-43, #70).

Los casos anteriores a la vista previa no tienen ``fallo.vista.json`` y el aviso del paso Fallo no ofrecía ninguna salida:
el servidor rechazaba toda orden sobre un caso terminado.
"""

from __future__ import annotations

import hashlib
import json
import threading
import zipfile

import pytest
from fastapi.testclient import TestClient
from test_graph import DECISION, FALLO_DOCX, ClienteConGuionDeCaso, Verificador, ingesta_sintetica
from test_integridad_fallo import ClienteQueCorrigeElCasoAlRehacer
from rendimiento import escalar

from tutela2 import api, expediente, ingest, llm, render, salidas, server, vista
from tutela2 import citas as citas_real
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient

PRINCIPAL = salidas.PRINCIPAL
VISTA = "/".join([*PRINCIPAL, vista.ARCHIVOS["fallo"]])


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


@pytest.fixture
def caso(tmp_path, monkeypatch):
    carpeta = tmp_path / "caso-regenerar"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    return carpeta


class ClienteContado(FakeClient):
    """El proveedor falso, que además cuenta cada llamada: regenerar no puede hacer ninguna."""

    def __init__(self):
        super().__init__()
        self.total = 0

    def estructurado(self, nodo, system, user, schema, cfg):
        self.total += 1
        return super().estructurado(nodo, system, user, schema, cfg)


def terminado(caso, monkeypatch, cliente=None):
    cliente = cliente or ClienteContado()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(caso)
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    return cliente


def huellas(caso) -> dict[str, str]:
    base = caso / "salidas"
    return {p.relative_to(base).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(base.rglob("*")) if p.is_file()}


def sin_respaldos(caso) -> bool:
    return not list(caso.glob(".regenerando-*"))


def test_un_caso_anterior_a_la_vista_previa_recupera_la_vista_sin_llamar_al_proveedor(caso, monkeypatch):
    cliente = terminado(caso, monkeypatch)
    llamadas = cliente.total
    (caso / "salidas" / VISTA).unlink()
    assert api.estado(caso)["estado"] == "terminado"
    decision_antes = (caso / "decision.json").read_bytes()

    r = api.regenerar_fallo(caso)

    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert cliente.total == llamadas
    datos = vista.Vista.model_validate_json((caso / "salidas" / VISTA).read_bytes())
    assert datos.tipo == "fallo" and datos.sha256 == hashlib.sha256((caso / "salidas" / FALLO_DOCX).read_bytes()).hexdigest()
    assert (caso / "decision.json").read_bytes() == decision_antes
    assert r["resumen"]["decision"]["accion"] == "decidir"
    assert FALLO_DOCX in r["salidas"] and sin_respaldos(caso)


def test_regenerar_reemplaza_los_documentos_finales_con_lo_que_el_caso_ya_guardo(caso, monkeypatch):
    terminado(caso, monkeypatch)
    antes = huellas(caso)
    (caso / "salidas" / FALLO_DOCX).write_bytes(b"editado en el servidor")
    (caso / "salidas" / "por_radicar" / "OficioRemiteCorteConstitucional.docx").unlink()

    r = api.regenerar_fallo(caso)

    assert r["ok"], r["error"]
    despues = huellas(caso)
    assert set(despues) == set(antes)
    assert despues[FALLO_DOCX] == antes[FALLO_DOCX]
    assert "por_radicar/OficioRemiteCorteConstitucional.docx" in despues
    registradas = r["resumen"]["salidas"]
    assert FALLO_DOCX in registradas and "por_radicar/OficioRemiteCorteConstitucional.docx" in registradas
    assert all(despues[rel] == sha for rel, sha in registradas.items())


def test_un_fallo_con_reglas_sin_cumplir_sigue_marcado_tras_regenerarlo_y_no_gasta_llamadas(caso, monkeypatch):
    cliente = terminado(caso, monkeypatch, ClienteQueCorrigeElCasoAlRehacer())
    llamadas = len(cliente.llamadas)
    pendientes = api.estado(caso)["resumen"]["reglas_sin_cumplir"]
    assert list(pendientes) == ["caso_concreto"]

    r = api.regenerar_fallo(caso)

    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert r["resumen"]["reglas_sin_cumplir"] == pendientes
    assert len(cliente.llamadas) == llamadas


def test_regenerar_no_reabre_la_decision_y_decidir_sigue_rechazando_un_caso_terminado(caso, monkeypatch):
    cliente = terminado(caso, monkeypatch)
    api.regenerar_fallo(caso)
    r = api.decidir(caso, {**DECISION, "resultado": "CONFIRMAR"})
    assert not r["ok"] and r["estado"] == "terminado" and "la decisión ya fue enviada" in r["error"] and "La suya no se aplicó" in r["error"]
    assert json.loads((caso / "decision.json").read_text(encoding="utf-8"))["resultado"] == DECISION["resultado"]
    assert cliente.total == len(cliente.llamadas)


@pytest.mark.parametrize("etapa", ["sin_hilo", "esperando_decision"])
def test_solo_se_regenera_el_fallo_de_un_caso_terminado_y_no_se_toca_nada(caso, monkeypatch, etapa):
    cliente = ClienteContado()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    if etapa == "esperando_decision":
        api.nuevo(caso)
        api.iniciar(caso)
        antes, llamadas = huellas(caso), cliente.total
    else:
        antes, llamadas = {}, 0

    r = api.regenerar_fallo(caso)

    assert not r["ok"] and r["estado"] == ("esperando_decision" if etapa == "esperando_decision" else "sin_iniciar")
    assert r["error"]
    assert cliente.total == llamadas and (huellas(caso) if etapa != "sin_hilo" else {}) == antes
    assert sin_respaldos(caso)


def test_si_falla_al_armar_los_documentos_se_conserva_el_fallo_anterior_y_el_caso_sigue_terminado(caso, monkeypatch):
    cliente = terminado(caso, monkeypatch)
    antes = huellas(caso)
    estado_antes = api.estado(caso)

    def romper(*args, **kwargs):
        raise RuntimeError("la plantilla no se pudo leer")

    # ``generar_previos`` ya vació C01Principal cuando se arma el fallo: lo que pasó por ahí tiene que volver.
    monkeypatch.setattr(render, "render_fallo", romper)
    r = api.regenerar_fallo(caso)

    assert not r["ok"] and r["estado"] == "terminado"
    assert "No se pudo regenerar el fallo: la plantilla no se pudo leer. Se conservaron el fallo y los documentos que ya tenía el caso." in r["error"]
    assert huellas(caso) == antes and sin_respaldos(caso)
    despues = api.estado(caso)
    assert despues["estado"] == "terminado" and despues["ok"] and despues["resumen"]["salidas"] == estado_antes["resumen"]["salidas"]
    assert cliente.total == len(cliente.llamadas)


def test_si_falla_tambien_la_restitucion_la_copia_no_se_borra_y_el_aviso_dice_donde_esta(caso, monkeypatch):
    terminado(caso, monkeypatch)
    antes = huellas(caso)
    monkeypatch.setattr(render, "render_fallo", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("falla")))
    monkeypatch.setattr(salidas.shutil, "rmtree", _rmtree_que_no_puede_con_salidas(salidas.shutil.rmtree))

    r = api.regenerar_fallo(caso)

    assert not r["ok"]
    copias = list(caso.glob(".regenerando-*"))
    assert len(copias) == 1 and f"«{copias[0].name}»" in r["error"] and "Avise a quien administra" in r["error"]
    assert {p.relative_to(copias[0] / "salidas").as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in (copias[0] / "salidas").rglob("*") if p.is_file()} == antes


def _rmtree_que_no_puede_con_salidas(real):
    def rmtree(ruta, *args, **kwargs):
        if str(ruta).endswith("/salidas") and ".regenerando-" not in str(ruta):
            raise PermissionError(13, "Permission denied", str(ruta))
        return real(ruta, *args, **kwargs)

    return rmtree


def test_no_regenera_si_el_acta_que_incluyo_el_expediente_ya_no_esta_entre_los_documentos(caso, monkeypatch):
    acta = caso / "insumos" / "2a" / "001ActaRepartoSegunda.pdf"
    acta.parent.mkdir(parents=True)
    acta.write_bytes(b"%PDF-1.4 acta")
    terminado(caso, monkeypatch)
    assert any((caso / "salidas").joinpath(*PRINCIPAL).glob("*ActaRepartoSegunda*"))
    antes = huellas(caso)
    acta.unlink()

    r = api.regenerar_fallo(caso)

    assert not r["ok"] and r["estado"] == "terminado" and "acta de reparto" in r["error"] and "No se cambió nada" in r["error"]
    assert huellas(caso) == antes and sin_respaldos(caso)
    acta.write_bytes(b"%PDF-1.4 acta")
    assert api.regenerar_fallo(caso)["ok"]


def test_con_el_acta_presente_regenerar_conserva_la_numeracion_y_el_acta(caso, monkeypatch):
    acta = caso / "insumos" / "2a" / "001ActaRepartoSegunda.pdf"
    acta.parent.mkdir(parents=True)
    acta.write_bytes(b"%PDF-1.4 acta")
    terminado(caso, monkeypatch)
    antes = sorted(p.name for p in (caso / "salidas").joinpath(*PRINCIPAL).iterdir())
    r = api.regenerar_fallo(caso)
    assert r["ok"], r["error"]
    assert sorted(p.name for p in (caso / "salidas").joinpath(*PRINCIPAL).iterdir()) == antes
    assert expediente.hay_acta(caso, ingesta_sintetica())


def test_un_auto_ilegible_no_destruye_el_fallo_ni_deja_el_caso_a_medias(caso, monkeypatch):
    terminado(caso, monkeypatch)
    antes = huellas(caso)
    (caso / "auto.json").write_text("{no es json", encoding="utf-8")

    r = api.regenerar_fallo(caso)

    assert not r["ok"] and r["estado"] == "terminado" and r["error"]
    assert huellas(caso) == antes and sin_respaldos(caso)
    assert api.estado(caso)["estado"] == "terminado"


def test_un_historial_con_datos_que_esta_version_no_entiende_se_explica_y_no_toca_los_archivos(caso, monkeypatch):
    terminado(caso, monkeypatch)
    antes = huellas(caso)
    with api._grafo(caso, Config(llm=LLMConfig(proveedor="fake"))) as (g, hilo):
        g.update_state(hilo, {"ingesta": {"documentos": "no es una lista"}}, as_node="ensamblar")

    r = api.regenerar_fallo(caso)

    assert not r["ok"] and r["estado"] == "terminado"
    assert r["error"].startswith("No se pudo regenerar el fallo: los datos que guardó el caso no están completos")
    assert r["error"].endswith("Se conservaron el fallo y los documentos que ya tenía el caso.")
    assert "pydantic" not in r["error"].lower() and "validation" not in r["error"].lower()
    assert huellas(caso) == antes and sin_respaldos(caso)


def test_regenerar_se_puede_repetir_y_da_los_mismos_archivos(caso, monkeypatch):
    terminado(caso, monkeypatch)
    assert api.regenerar_fallo(caso)["ok"]
    una = huellas(caso)
    assert api.regenerar_fallo(caso)["ok"]
    assert huellas(caso) == una


def test_todos_los_docx_generados_llevan_la_misma_fecha_en_el_zip(caso, monkeypatch):
    terminado(caso, monkeypatch)
    docx = sorted((caso / "salidas").rglob("*.docx"))
    assert len(docx) >= 7
    fechas = {p.relative_to(caso / "salidas").as_posix(): {i.date_time for i in zipfile.ZipFile(p).infolist()} for p in docx}
    assert fechas == {nombre: {(1980, 1, 1, 0, 0, 0)} for nombre in fechas}


def test_la_ruta_run_regenera_el_fallo_como_una_ejecucion_con_seguimiento_y_sin_proveedor(caso, monkeypatch):
    cliente = terminado(caso, monkeypatch)
    (caso / "salidas" / VISTA).unlink()
    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    monkeypatch.setattr(server, "JOBS", {})
    fin = threading.Event()
    ejecutar = server._ejecutar

    def notificar_fin(*args):
        try:
            ejecutar(*args)
        finally:
            fin.set()

    monkeypatch.setattr(server, "_ejecutar", notificar_fin)
    http = TestClient(server.app, base_url="http://127.0.0.1")
    url = f"/api/casos/{caso.name}"
    assert http.get(f"{url}/vista/fallo").status_code == 404

    r = http.post(f"{url}/run", json={"cmd": "regenerar_fallo"})
    assert r.status_code == 200, r.text
    assert fin.wait(timeout=escalar(30))
    trabajo = http.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert trabajo["estado"] == "terminado", trabajo["error"]
    assert trabajo["cmd"] == "regenerar_fallo"
    assert http.get(f"{url}/vista/fallo").status_code == 200
    assert http.get(f"{url}/estado").json()["estado"] == "terminado"
    assert cliente.total == len(cliente.llamadas)
    seguimiento = http.get(f"/api/jobs/{trabajo['id']}/eventos", params={"formato": "json"}).json()
    assert any("no se llama a la IA" in e["texto"] for e in seguimiento["eventos"])
    assert any(e["texto"].startswith("Documento generado: ") and "FalloSegunda" in e["texto"] for e in seguimiento["eventos"])


def test_la_ruta_run_no_regenera_mientras_hay_otra_ejecucion_del_caso(caso, monkeypatch):
    terminado(caso, monkeypatch)
    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    monkeypatch.setattr(server, "JOBS", {"j1": {"id": "j1", "caso": caso.name, "cmd": "continuar", "estado": "corriendo", "log": [], "resultado": None, "error": None}})
    http = TestClient(server.app, base_url="http://127.0.0.1")
    r = http.post(f"/api/casos/{caso.name}/run", json={"cmd": "regenerar_fallo"})
    assert r.status_code == 409
