from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_ingest import ACTA, ADMISORIO, CONCEDE, CUI, ESCRITO, FALLO, IMPUGNACION, NOTIFICA, P1, escribir, por_nombre
from rendimiento import escalar

from tutela2 import agregar, api, ingest, server
from tutela2.config import Config, JevConfig
from tutela2.jev import FakeJev
from tutela2.models import Ingesta

pytestmark = pytest.mark.usefixtures("dataset_sintetico")

SIN_RASGOS = "Lorem ipsum dolor sit amet consectetur adipiscing elit."
RAIZ = "Caso/01PrimeraInstancia/C01Principal/"
TEXTOS = {
    "001ActaReparto.txt": ACTA.format(rad=CUI, clase="TUTELA"),
    "002Escrito.txt": ESCRITO,
    "003Admite.txt": ADMISORIO,
    "004Fallo.txt": FALLO,
    "006Concede.txt": CONCEDE,
    "007NotificaFallo.txt": NOTIFICA,
}
IMPUGNACION_TXT = ("005Correo.txt", IMPUGNACION)


def choice(rol: str, confianza: float = 0.97) -> dict:
    return {"rol": {"type": "choice", "choice": rol, "confidence": confianza, "probabilidades": {rol: confianza}, "probabilities": {rol: confianza}}}


@pytest.fixture
def servidor(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.setenv("TUTELA2_PROVEEDOR", "fake")
    server.JOBS.clear()
    return TestClient(server.app, base_url="http://127.0.0.1")


def _subir(servidor: TestClient, textos: dict[str, str]) -> str:
    files = [("files", (RAIZ + nombre, texto.encode(), "text/plain")) for nombre, texto in textos.items()]
    r = servidor.post("/api/casos", data={"nombre": "Expediente"}, files=files)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _agregar(servidor: TestClient, caso: str, textos: dict[str, str]):
    files = [("files", (RAIZ + nombre, texto.encode(), "text/plain")) for nombre, texto in textos.items()]
    return servidor.post(f"/api/casos/{caso}/insumos", files=files)


def _estado(servidor: TestClient, caso: str) -> dict:
    e = servidor.get(f"/api/casos/{caso}/estado").json()
    return {**e, "ingesta": e.get("ingesta") or e["resumen"]}


def _correr(servidor: TestClient, caso: str, cuerpo: dict) -> dict:
    r = servidor.post(f"/api/casos/{caso}/run", json=cuerpo)
    assert r.status_code == 200, r.text
    limite = time.time() + escalar(60)
    while time.time() < limite:
        job = servidor.get(f"/api/jobs/{r.json()['job_id']}").json()
        if job["estado"] != "corriendo":
            return job
        time.sleep(0.05)
    raise AssertionError("el job no terminó")


def test_completar_un_expediente_incompleto_sin_subir_todo_de_nuevo(servidor, tmp_path):
    caso = _subir(servidor, TEXTOS)
    assert _correr(servidor, caso, {"cmd": "nuevo"})["estado"] == "terminado"
    antes = _estado(servidor, caso)
    assert antes["estado"] == "incompleto" and antes["ingesta"]["faltantes"] == ["impugnacion"]
    assert antes["ingesta"]["sin_leer"] == []
    assert any("requerimiento" in s for s in antes["salidas"])

    r = _agregar(servidor, caso, {**TEXTOS, "002Escrito.txt": ESCRITO, IMPUGNACION_TXT[0]: IMPUGNACION_TXT[1]})
    assert r.status_code == 200
    assert (r.json()["agregados"], r.json()["repetidos"], r.json()["sin_leer"]) == (1, 6, 1)

    durante = _estado(servidor, caso)
    assert durante["estado"] == "incompleto" and durante["ingesta"]["faltantes"] == ["impugnacion"]
    assert durante["ingesta"]["sin_leer"] == ["01PrimeraInstancia/C01Principal/005Correo.txt"]
    assert servidor.get(f"/api/casos/{caso}/resumen").json()["n_insumos"] == 7

    job = _correr(servidor, caso, {"cmd": "nuevo", "solo_agregados": True})
    assert job["estado"] == "terminado", job["error"]
    despues = _estado(servidor, caso)
    assert despues["estado"] == "revision" and despues["ingesta"]["faltantes"] == []
    assert despues["ingesta"]["sin_leer"] == [] and despues["ingesta"]["n_documentos"] == 7
    assert not (tmp_path / "casos" / caso / agregar.ARCHIVO).exists()
    assert not any("requerimiento" in s for s in despues["salidas"])


def test_no_se_inicia_la_redaccion_con_archivos_agregados_sin_leer(servidor, tmp_path):
    caso = _subir(servidor, {**TEXTOS, IMPUGNACION_TXT[0]: IMPUGNACION_TXT[1]})
    assert _correr(servidor, caso, {"cmd": "nuevo"})["estado"] == "terminado"
    assert _estado(servidor, caso)["estado"] == "revision"
    assert _agregar(servidor, caso, {"008Anexo.txt": SIN_RASGOS}).json()["agregados"] == 1

    r = servidor.post(f"/api/casos/{caso}/run", json={"cmd": "iniciar"})
    assert r.status_code == 422 and r.json()["detail"]["codigo"] == "archivos_sin_leer"
    assert "«01PrimeraInstancia/C01Principal/008Anexo.txt»" in r.json()["detail"]["mensaje"]
    assert server.JOBS and all(j["cmd"] == "nuevo" for j in server.JOBS.values())

    resultado = api.iniciar(tmp_path / "casos" / caso)
    assert resultado["ok"] is False and resultado["estado"] == "revision" and "no incluye" in resultado["error"]
    assert not (tmp_path / "casos" / caso / "hilo.sqlite").exists()

    assert _correr(servidor, caso, {"cmd": "nuevo", "solo_agregados": True})["estado"] == "terminado"
    job = _correr(servidor, caso, {"cmd": "iniciar"})
    assert job["estado"] == "terminado", job["error"]
    assert _estado(servidor, caso)["estado"] == "esperando_decision"

    r = _agregar(servidor, caso, {"009Otro.txt": SIN_RASGOS})
    assert r.status_code == 409 and "ya inició" in r.json()["detail"]
    assert not (tmp_path / "casos" / caso / "insumos" / "009Otro.txt").exists()


def test_los_roles_y_el_auto_que_se_fijaron_se_conservan_al_leer_lo_agregado(servidor, tmp_path):
    caso = _subir(servidor, TEXTOS)
    assert _correr(servidor, caso, {"cmd": "nuevo"})["estado"] == "terminado"
    docs = _estado(servidor, caso)["ingesta"]["documentos"]
    anexo = next(d for d in docs if d["nombre"] == "003Admite.txt")["doc_id"]
    r = servidor.put(f"/api/casos/{caso}/revision", json={"roles": {anexo: "anexo"}, "auto": {"firmante": "Ana Ejemplo"}})
    assert r.status_code == 200, r.text

    assert _agregar(servidor, caso, {"000Antes.txt": SIN_RASGOS, IMPUGNACION_TXT[0]: IMPUGNACION_TXT[1]}).json()["agregados"] == 2
    assert _correr(servidor, caso, {"cmd": "nuevo", "solo_agregados": True})["estado"] == "terminado"

    despues = _estado(servidor, caso)["ingesta"]
    admite = next(d for d in despues["documentos"] if d["nombre"] == "003Admite.txt")
    assert (admite["rol"], admite["rol_origen"]) == ("anexo", "usuario")
    assert despues["auto"]["firmante"] == "Ana Ejemplo"
    assert admite["doc_id"] != anexo


def _caso_en_disco(tmp_path: Path, textos: dict[str, str]) -> Path:
    base = tmp_path / "caso"
    for nombre, texto in textos.items():
        escribir(base, P1 + nombre, texto)
    (base / "config.json").write_text(Config(jev=JevConfig(modo="relleno")).model_dump_json(), encoding="utf-8")
    return base


def test_ingerir_con_la_lectura_previa_solo_consulta_a_jev_por_lo_nuevo(tmp_path):
    caso = _caso_en_disco(tmp_path, {"doc01.txt": SIN_RASGOS, "doc02.txt": FALLO})
    cfg = Config(jev=JevConfig(modo="relleno"))
    primero = FakeJev(choice("escrito_tutela", 0.97))
    previa = ingest.ingerir(caso, cfg, jev=primero)
    assert len(primero.llamadas) == 2

    escribir(caso, P1 + "doc00.txt", SIN_RASGOS)
    segundo = FakeJev(choice("impugnacion", 0.95))
    ing = ingest.ingerir(caso, cfg, jev=segundo, previa=previa)
    assert len(segundo.llamadas) == 1 and len(ing.llamadas_jev) == 1
    nuevo, viejo, fallo = (por_nombre(ing, n) for n in ("doc00.txt", "doc01.txt", "doc02.txt"))
    assert (nuevo.jev_rol, nuevo.jev_confianza) == ("impugnacion", 0.95)
    assert (viejo.jev_rol, viejo.jev_confianza) == ("escrito_tutela", 0.97)
    assert (fallo.jev_rol, fallo.jev_confianza) == ("escrito_tutela", 0.97)
    assert (viejo.rol, viejo.rol_origen) == ("escrito_tutela", "jev") and (fallo.rol, fallo.rol_origen) == ("fallo_a_quo", "contenido")

    completo = FakeJev(choice("impugnacion", 0.95))
    ingest.ingerir(caso, cfg, jev=completo)
    assert len(completo.llamadas) == 3


def test_con_la_lectura_previa_se_conserva_la_opinion_aunque_ya_no_haya_cliente(tmp_path, monkeypatch):
    caso = _caso_en_disco(tmp_path, {"doc01.txt": SIN_RASGOS})
    cfg = Config(jev=JevConfig(modo="sombra"))
    previa = ingest.ingerir(caso, cfg, jev=FakeJev(choice("escrito_tutela", 0.97)))
    escribir(caso, P1 + "doc02.txt", SIN_RASGOS)
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    ing = ingest.ingerir(caso, cfg, previa=previa)
    assert por_nombre(ing, "doc01.txt").jev_rol == "escrito_tutela" and por_nombre(ing, "doc02.txt").jev_rol is None
    assert ing.llamadas_jev == []


def test_en_modo_apagado_la_lectura_previa_no_trae_opiniones_de_vuelta(tmp_path):
    caso = _caso_en_disco(tmp_path, {"doc01.txt": SIN_RASGOS})
    previa = ingest.ingerir(caso, Config(jev=JevConfig(modo="sombra")), jev=FakeJev(choice("escrito_tutela", 0.97)))
    fake = FakeJev(choice("escrito_tutela", 0.97))
    ing = ingest.ingerir(caso, Config(), jev=fake, previa=previa)
    assert fake.llamadas == [] and ing.documentos[0].jev_rol is None


def test_nuevo_solo_agregados_suma_las_llamadas_y_no_repite_las_hechas(tmp_path, monkeypatch):
    caso = _caso_en_disco(tmp_path, {"doc01.txt": SIN_RASGOS, "doc02.txt": FALLO})
    fakes = [FakeJev(choice("escrito_tutela", 0.97)), FakeJev(choice("escrito_tutela", 0.97)), FakeJev(choice("escrito_tutela", 0.97))]
    monkeypatch.setattr(ingest, "cliente_jev", lambda cfg: fakes.pop(0))
    assert api.nuevo(caso)["ok"]
    escribir(caso, P1 + "doc03.txt", SIN_RASGOS)
    assert api.nuevo(caso, solo_agregados=True)["ok"]
    assert len(fakes) == 1
    ing = Ingesta.model_validate_json((caso / "caso.json").read_text(encoding="utf-8"))
    assert len(ing.llamadas_jev) == 3 and all(d.jev_rol == "escrito_tutela" for d in ing.documentos)
    assert api.nuevo(caso)["ok"]
    assert not fakes
    assert len(Ingesta.model_validate_json((caso / "caso.json").read_text(encoding="utf-8")).llamadas_jev) == 6


def test_leer_el_expediente_borra_la_lista_de_agregados_aunque_no_se_pida_solo_lo_agregado(tmp_path):
    caso = _caso_en_disco(tmp_path, {"doc01.txt": FALLO})
    assert api.nuevo(caso)["ok"]
    escribir(caso, P1 + "doc02.txt", SIN_RASGOS)
    agregar._anotar(caso, [P1 + "doc02.txt"])
    assert api.nuevo(caso)["ok"]
    assert agregar.pendientes(caso) == [] and not (caso / agregar.ARCHIVO).exists()


def test_una_lectura_que_falla_deja_la_lista_de_agregados(tmp_path, monkeypatch):
    caso = _caso_en_disco(tmp_path, {"doc01.txt": FALLO})
    assert api.nuevo(caso)["ok"]
    escribir(caso, P1 + "doc02.txt", SIN_RASGOS)
    agregar._anotar(caso, [P1 + "doc02.txt"])
    monkeypatch.setattr(ingest, "ingerir", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disco")))
    assert api.nuevo(caso)["ok"] is False
    assert agregar.pendientes(caso) == [P1 + "doc02.txt"]


def test_el_resumen_de_ingesta_lista_lo_pendiente(tmp_path):
    caso = _caso_en_disco(tmp_path, {"doc01.txt": FALLO})
    assert api.nuevo(caso)["resumen"]["sin_leer"] == []
    escribir(caso, P1 + "doc02.txt", SIN_RASGOS)
    agregar._anotar(caso, [P1 + "doc02.txt"])
    assert api.estado(caso)["resumen"]["sin_leer"] == [P1 + "doc02.txt"]
    assert json.loads((caso / agregar.ARCHIVO).read_text(encoding="utf-8")) == {"rutas": [P1 + "doc02.txt"]}
