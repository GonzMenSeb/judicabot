"""Qué queda en disco, y qué ofrece la app, cuando el sistema mata el proceso (OOM, kill -9) en mitad de un trabajo.

Un hijo real recibe SIGKILL dentro de un nodo del grafo o de la lectura; el padre hace de servidor reiniciado: sin registro de
trabajos en memoria (``server.JOBS`` vacío), solo con lo que quedó en la carpeta del caso."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from rendimiento import escalar

from tutela2 import api, server

pytestmark = pytest.mark.skipif(
    not (shutil.which("soffice") and shutil.which("pdftotext")), reason="requiere soffice y pdftotext"
)

BACKEND = Path(__file__).resolve().parents[1]

HIJO = """
import json, os, signal, sys
from pathlib import Path
from tutela2 import api, graph, ingest

caso, donde, cmd = Path(sys.argv[1]), sys.argv[2], sys.argv[3]

def morir(*args, **kwargs):
    os.kill(os.getpid(), signal.SIGKILL)

if donde == "lectura":
    ingest._leer_expediente = morir
else:
    setattr(graph, "nodo_" + donde, morir)
if cmd == "nuevo":
    api.nuevo(caso, descartar=True)
elif cmd == "iniciar":
    api.iniciar(caso)
else:
    api.decidir(caso, json.loads(sys.argv[4]))
"""


HIJO_CHECKPOINT = """
import json, os, signal, sys, threading
from pathlib import Path
from langgraph.checkpoint.sqlite import SqliteSaver
from tutela2 import api

caso, cmd, canal, momento = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
original = SqliteSaver.put_writes
original_put = SqliteSaver.put
escrita = threading.Event()

def morir():
    os.kill(os.getpid(), signal.SIGKILL)

def escritura(self, config, writes, *args, **kwargs):
    es = any(c == canal for c, _ in writes)
    if es and momento == "antes":
        morir()
    resultado = original(self, config, writes, *args, **kwargs)
    if es and momento == "despues":
        escrita.set()
    return resultado

def checkpoint(self, config, checkpoint, metadata, versiones, *args, **kwargs):
    if momento == "despues" and canal in versiones:
        escrita.wait(60)
        morir()
    return original_put(self, config, checkpoint, metadata, versiones, *args, **kwargs)

SqliteSaver.put_writes = escritura
SqliteSaver.put = checkpoint
if cmd == "iniciar":
    api.iniciar(caso)
else:
    api.decidir(caso, json.loads(sys.argv[5]))
"""


def _sintetico():
    ruta = BACKEND / "scripts" / "caso_sintetico.py"
    spec = importlib.util.spec_from_file_location("caso_sintetico", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def base(tmp_path_factory, dataset_sintetico):
    """Un caso sintético ya leído (``nuevo``): cada prueba trabaja sobre su copia."""
    modulo = _sintetico()
    carpeta = tmp_path_factory.mktemp("base")
    modulo.generar(carpeta)
    modulo.preparar(carpeta, "fake")
    assert api.nuevo(carpeta, descartar=True)["estado"] == "revision"
    return modulo, carpeta


@pytest.fixture
def servidor(tmp_path, monkeypatch, base):
    modulo, origen = base
    casos = tmp_path / "casos"
    caso = casos / "caso-interrumpido"
    shutil.copytree(origen, caso)
    monkeypatch.setenv("CASOS_DIR", str(casos))
    monkeypatch.setattr(server, "JOBS", {})
    return modulo, caso, TestClient(server.app, base_url="http://127.0.0.1")


def _matar_en(caso: Path, donde: str, cmd: str, *extra: str) -> None:
    entorno = {**os.environ, "TUTELA2_PROVEEDOR": "fake", "PYTHONPATH": str(BACKEND)}
    hijo = subprocess.run([sys.executable, "-c", HIJO, str(caso), donde, cmd, *extra], cwd=BACKEND, env=entorno, capture_output=True, timeout=escalar(180))
    assert hijo.returncode == -9, hijo.stderr.decode()[-800:]


def _lanzar_hijo_en_el_checkpoint(caso: Path, cmd: str, canal: str, momento: str, *extra: str) -> subprocess.Popen:
    entorno = {**os.environ, "TUTELA2_PROVEEDOR": "fake", "PYTHONPATH": str(BACKEND)}
    return subprocess.Popen(
        [sys.executable, "-c", HIJO_CHECKPOINT, str(caso), cmd, canal, momento, *extra],
        cwd=BACKEND, env=entorno, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


def _matar_en_el_checkpoint(caso: Path, cmd: str, canal: str, momento: str, *extra: str) -> None:
    hijo = _lanzar_hijo_en_el_checkpoint(caso, cmd, canal, momento, *extra)
    _, error = hijo.communicate(timeout=escalar(180))
    assert hijo.returncode == -9, error.decode()[-800:]


def _lo_que_ve_el_usuario(cliente: TestClient, caso: Path) -> dict:
    estado = cliente.get(f"/api/casos/{caso.name}/estado").json()
    lista = {c["id"]: c for c in cliente.get("/api/casos").json()}
    assert lista[caso.name]["estado"] == estado["estado"] and lista[caso.name].get("job_activo") is None
    assert estado["job_activo"] is None
    assert cliente.get("/api/jobs/de-antes-del-reinicio").status_code == 404
    return estado


def test_un_servidor_muerto_en_mitad_de_la_redaccion_deja_el_caso_para_continuar(servidor):
    _, caso, cliente = servidor
    _matar_en(caso, "consideraciones", "iniciar")
    estado = _lo_que_ve_el_usuario(cliente, caso)
    assert estado["estado"] == "error" and estado["ok"] is False
    assert "quedó a medias en las consideraciones" in estado["error"] and "«Continuar»" in estado["error"]
    reanudado = api.continuar(caso)
    assert reanudado["estado"] == "esperando_decision" and reanudado["ok"]
    assert _lo_que_ve_el_usuario(cliente, caso)["estado"] == "esperando_decision"


def test_un_servidor_muerto_al_generar_el_fallo_conserva_la_decision_y_deja_continuar(servidor):
    modulo, caso, cliente = servidor
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    _matar_en(caso, "caso_concreto", "decidir", json.dumps(modulo.DECISION_POR_DEFECTO))
    estado = _lo_que_ve_el_usuario(cliente, caso)
    assert estado["estado"] == "error" and "quedó a medias en el caso concreto" in estado["error"]
    assert estado["resumen"]["decision"]["accion"] == "decidir"
    assert (caso / "decision.json").exists()
    terminado = api.continuar(caso)
    assert terminado["estado"] == "terminado" and terminado["ok"]
    assert any(p.name.endswith(".docx") for p in (caso / "salidas").rglob("*FalloSegunda*"))


def test_un_servidor_muerto_en_mitad_de_la_lectura_deja_el_caso_para_volver_a_leer(servidor):
    _, caso, cliente = servidor
    (caso / "caso.json").unlink()
    _matar_en(caso, "lectura", "nuevo")
    estado = _lo_que_ve_el_usuario(cliente, caso)
    assert estado["estado"] == "sin_iniciar" and estado["ok"] is True and not (caso / "hilo.sqlite").exists()
    assert cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": "nuevo"}).status_code == 200
    job = next(iter(server.JOBS.values()))
    for _ in range(int(600 * escalar(1))):
        if job["estado"] != "corriendo":
            break
        time.sleep(0.2)
    assert job["estado"] == "terminado"
    assert _lo_que_ve_el_usuario(cliente, caso)["estado"] == "revision"


def _esperar_trabajo(cliente: TestClient, caso: Path, cmd: str) -> dict:
    assert cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": cmd}).status_code == 200
    job = next(j for j in server.JOBS.values() if j["caso"] == caso.name and j["cmd"] == cmd)
    for _ in range(int(900 * escalar(1))):
        if job["estado"] != "corriendo":
            break
        time.sleep(0.2)
    assert job["estado"] == "terminado", job["error"]
    return job


def test_un_servidor_muerto_justo_tras_guardar_las_consideraciones_no_deja_el_caso_terminado(servidor):
    """#263: el resultado del nodo ya está guardado y el checkpoint del paso siguiente no; antes se leía como un caso terminado."""
    _, caso, cliente = servidor
    _matar_en_el_checkpoint(caso, "iniciar", "branch:to:verificar_consideraciones", "despues")
    estado = _lo_que_ve_el_usuario(cliente, caso)
    assert estado["estado"] == "error" and estado["ok"] is False and "salidas_incompletas" not in estado
    assert estado["error"] == "El proceso quedó a medias al terminar las consideraciones. Use «Continuar» para reanudarlo."
    assert estado["resumen"]["consideraciones"] is not None and estado["resumen"]["decision"] is None
    assert not any(p.name.endswith(".docx") for p in (caso / "salidas").rglob("*FalloSegunda*"))
    fila = next(c for c in cliente.get("/api/casos").json() if c["id"] == caso.name)
    assert fila["estado"] == "error" and fila["siguiente_paso"] == "Continuar la ejecución"
    for cmd in ("regenerar_fallo", "rehacer_caso"):
        r = cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": cmd})
        assert r.status_code == 409 and r.json()["detail"]["codigo"] == "caso_cambiado" and "Continuar" in r.json()["detail"]["mensaje"]
    assert server.JOBS == {}
    _esperar_trabajo(cliente, caso, "continuar")
    assert _lo_que_ve_el_usuario(cliente, caso)["estado"] == "esperando_decision"


@pytest.mark.parametrize("canal,etapa", [("decisiones", "la decisión"), ("caso", "el caso concreto"), ("salidas", None)])
def test_un_servidor_muerto_justo_tras_guardar_la_decision_el_caso_concreto_o_los_documentos(servidor, canal, etapa):
    modulo, caso, cliente = servidor
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    _matar_en_el_checkpoint(caso, "decidir", canal, "despues", json.dumps(modulo.DECISION_POR_DEFECTO))
    estado = _lo_que_ve_el_usuario(cliente, caso)
    assert (caso / "decision.json").exists()
    if etapa is None:
        assert estado["estado"] == "terminado" and estado["ok"] is True
        assert any(p.name.endswith(".docx") for p in (caso / "salidas").rglob("*FalloSegunda*"))
        return
    assert estado["estado"] == "error" and "salidas_incompletas" not in estado
    assert estado["error"] == f"El proceso quedó a medias al terminar {etapa}. Use «Continuar» para reanudarlo."
    assert estado["resumen"]["decision"]["accion"] == "decidir"
    r = cliente.post(f"/api/casos/{caso.name}/run", json={"cmd": "regenerar_fallo"})
    assert r.status_code == 409 and r.json()["detail"]["estado"] == "error"
    _esperar_trabajo(cliente, caso, "continuar")
    final = _lo_que_ve_el_usuario(cliente, caso)
    assert final["estado"] == "terminado" and final["resumen"]["decision"]["accion"] == "decidir"
    assert any(p.name.endswith(".docx") for p in (caso / "salidas").rglob("*FalloSegunda*"))


def test_varios_casos_cortados_a_la_vez_en_distintos_puntos_se_ven_cada_uno_donde_quedaron(servidor):
    modulo, caso, cliente = servidor
    casos = caso.parent
    origen = caso
    for nombre in ("tras-la-decision", "tras-el-caso-concreto"):
        shutil.copytree(origen, casos / nombre)
        assert api.iniciar(casos / nombre)["estado"] == "esperando_decision"
    shutil.copytree(origen, casos / "tras-consideraciones")
    decision = json.dumps(modulo.DECISION_POR_DEFECTO)
    hijos = {
        "tras-consideraciones": _lanzar_hijo_en_el_checkpoint(casos / "tras-consideraciones", "iniciar", "branch:to:verificar_consideraciones", "despues"),
        "tras-la-decision": _lanzar_hijo_en_el_checkpoint(casos / "tras-la-decision", "decidir", "decisiones", "despues", decision),
        "tras-el-caso-concreto": _lanzar_hijo_en_el_checkpoint(casos / "tras-el-caso-concreto", "decidir", "caso", "despues", decision),
    }
    for nombre, hijo in hijos.items():
        _, error = hijo.communicate(timeout=escalar(240))
        assert hijo.returncode == -9, (nombre, error.decode()[-600:])
    lista = {c["id"]: c for c in cliente.get("/api/casos").json()}
    for nombre in hijos:
        carpeta = casos / nombre
        assert lista[nombre]["estado"] == "error" and lista[nombre]["siguiente_paso"] == "Continuar la ejecución", nombre
        assert cliente.get(f"/api/casos/{nombre}/estado").json()["estado"] == "error", nombre
        assert not any(p.name.endswith(".docx") for p in (carpeta / "salidas").rglob("*FalloSegunda*")), nombre
    for nombre in hijos:
        assert cliente.post(f"/api/casos/{nombre}/run", json={"cmd": "continuar"}).status_code == 200
    for _ in range(int(900 * escalar(1))):
        if all(j["estado"] != "corriendo" for j in server.JOBS.values()):
            break
        time.sleep(0.2)
    assert all(j["estado"] == "terminado" for j in server.JOBS.values()), [j["error"] for j in server.JOBS.values()]
    final = {c["id"]: c["estado"] for c in cliente.get("/api/casos").json()}
    assert final["tras-consideraciones"] == "esperando_decision"
    assert final["tras-la-decision"] == final["tras-el-caso-concreto"] == "terminado"
