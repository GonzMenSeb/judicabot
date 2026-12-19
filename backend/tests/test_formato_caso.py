from __future__ import annotations

import importlib.util
import shutil
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tutela2 import config as cfgmod
from tutela2 import formato_global, server
from tutela2.config import Config, Despacho

from test_formato_global import despacho_centinela, parrafos_docx

NUEVO = Despacho(juez="JUEZ NUEVO POSTERIOR", ciudad="Barranquilla")


@pytest.fixture
def cliente(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    return TestClient(server.app, base_url="http://127.0.0.1")


@pytest.fixture
def api(monkeypatch) -> types.SimpleNamespace:
    llamadas: list[Path] = []
    estado = {"estado": "revision"}

    def revisar(caso_dir):
        llamadas.append(Path(caso_dir))
        return {"ok": True, "estado": "revision", "error": None}

    fake = types.ModuleType("tutela2.api")
    fake.estado = lambda caso_dir: dict(estado)
    fake.revisar = revisar
    monkeypatch.setitem(sys.modules, "tutela2.api", fake)
    return types.SimpleNamespace(llamadas=llamadas, estado=estado)


def crear_caso(tmp_path: Path, nombre: str = "caso-1", despacho: Despacho | None = None, plantilla: str = "B") -> Path:
    caso = tmp_path / "casos" / nombre
    caso.mkdir(parents=True)
    cfg = Config(despacho=despacho or Despacho(), plantilla_gen=plantilla, max_intentos=7)
    cfgmod.guardar(caso, cfg)
    return caso


def guardar_global(cliente, despacho: Despacho, plantilla: str = "A") -> None:
    r = cliente.put("/api/formato", json={"valores": despacho.model_dump(), "plantilla_gen": plantilla})
    assert r.status_code == 200


def test_aplicar_escribe_el_formato_vigente_en_el_caso_y_rehace_los_previos(cliente, tmp_path, api) -> None:
    caso = crear_caso(tmp_path)
    guardar_global(cliente, NUEVO, "A")
    assert cfgmod.cargar(caso, entorno=False).despacho.juez != NUEVO.juez

    r = cliente.post("/api/casos/caso-1/formato")

    assert r.status_code == 200
    assert r.json() == {"valores": NUEVO.model_dump(), "plantilla_gen": "A"}
    cfg = cfgmod.cargar(caso, entorno=False)
    assert cfg.despacho == NUEVO and cfg.plantilla_gen == "A" and cfg.max_intentos == 7
    assert api.llamadas == [caso.resolve()]
    assert cliente.get("/api/casos/caso-1/config").json()["despacho"]["juez"] == NUEVO.juez


def test_aplicar_sin_formato_guardado_deja_el_del_codigo(cliente, tmp_path, api) -> None:
    caso = crear_caso(tmp_path, despacho=NUEVO, plantilla="A")
    r = cliente.post("/api/casos/caso-1/formato")
    assert r.status_code == 200
    cfg = cfgmod.cargar(caso, entorno=False)
    assert cfg.despacho == Despacho() and cfg.plantilla_gen == Config().plantilla_gen


def test_aplicar_a_un_caso_sin_config_ni_ingesta_escribe_el_formato_y_no_rehace_previos(cliente, tmp_path, api) -> None:
    caso = tmp_path / "casos" / "vacio"
    caso.mkdir(parents=True)
    guardar_global(cliente, NUEVO)
    api.estado["estado"] = "sin_iniciar"
    assert cliente.post("/api/casos/vacio/formato").status_code == 200
    assert cfgmod.cargar(caso, entorno=False).despacho == NUEVO
    assert api.llamadas == []


@pytest.mark.parametrize("estado", ["esperando_decision", "corriendo", "terminado", "error"])
def test_aplicar_se_niega_si_la_redaccion_ya_inicio_y_no_cambia_nada(cliente, tmp_path, api, estado) -> None:
    caso = crear_caso(tmp_path)
    antes = (caso / "config.json").read_bytes()
    guardar_global(cliente, NUEVO)
    api.estado["estado"] = estado

    r = cliente.post("/api/casos/caso-1/formato")

    assert r.status_code == 409
    assert "ya inició" in r.json()["detail"] and "Iniciar redacción" in r.json()["detail"]
    assert (caso / "config.json").read_bytes() == antes
    assert api.llamadas == []


def test_aplicar_se_niega_con_el_historial_perdido(cliente, tmp_path, api) -> None:
    caso = crear_caso(tmp_path)
    antes = (caso / "config.json").read_bytes()
    guardar_global(cliente, NUEVO)
    api.estado.update(estado="revision", historial_perdido=True)
    assert cliente.post("/api/casos/caso-1/formato").status_code == 409
    assert (caso / "config.json").read_bytes() == antes


def test_aplicar_se_niega_mientras_corre_un_trabajo(cliente, tmp_path, api, monkeypatch) -> None:
    caso = crear_caso(tmp_path)
    antes = (caso / "config.json").read_bytes()
    guardar_global(cliente, NUEVO)
    monkeypatch.setitem(server.JOBS, "j1", {"id": "j1", "caso": "caso-1", "estado": "corriendo"})
    try:
        r = cliente.post("/api/casos/caso-1/formato")
    finally:
        server.JOBS.pop("j1", None)
    assert r.status_code == 409 and "ejecución en curso" in r.json()["detail"]
    assert (caso / "config.json").read_bytes() == antes


def test_aplicar_a_un_caso_que_no_existe_responde_404(cliente, api) -> None:
    assert cliente.post("/api/casos/nada/formato").status_code == 404


def test_aplicar_propaga_el_error_de_los_previos_sin_dejar_un_500_opaco(cliente, tmp_path, api, monkeypatch) -> None:
    crear_caso(tmp_path)
    guardar_global(cliente, NUEVO)
    monkeypatch.setattr(sys.modules["tutela2.api"], "revisar", lambda caso_dir: {"ok": False, "error": "No se pudo generar el auto."})
    r = cliente.post("/api/casos/caso-1/formato")
    assert r.status_code == 500 and "no se pudieron volver a generar" in r.json()["detail"]
    assert "Intente aplicar el formato de nuevo" in r.json()["detail"]
    assert cfgmod.cargar(tmp_path / "casos" / "caso-1", entorno=False).despacho == NUEVO


def test_aplicar_con_el_disco_sin_permiso_responde_503_en_espanol(cliente, tmp_path, api, monkeypatch) -> None:
    crear_caso(tmp_path)
    guardar_global(cliente, NUEVO)

    def fallar(*args, **kwargs):
        raise PermissionError(13, "Permission denied", str(tmp_path / "casos" / "caso-1" / "config.json"))

    monkeypatch.setattr(cfgmod, "guardar", fallar)
    r = cliente.post("/api/casos/caso-1/formato")
    assert r.status_code == 503 and "permiso" in r.json()["detail"]


def test_openapi_declara_la_ruta_para_aplicar_el_formato(cliente) -> None:
    ruta = cliente.get("/openapi.json").json()["paths"]["/api/casos/{caso_id}/formato"]["post"]
    assert ruta["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/FormatoAplicado")
    assert {"404", "409"} <= set(ruta["responses"])


@pytest.fixture
def caso_en_revision(tmp_path, monkeypatch, dataset_sintetico) -> Path:
    if not (shutil.which("soffice") and shutil.which("pdftotext")):
        pytest.skip("requiere soffice y pdftotext")
    ruta = Path(__file__).resolve().parents[1] / "scripts" / "caso_sintetico.py"
    spec = importlib.util.spec_from_file_location("caso_sintetico", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    caso = tmp_path / "casos" / "real"
    caso.mkdir(parents=True)
    modulo.generar(caso)
    modulo.preparar(caso, "fake")
    from tutela2 import api

    resultado = api.nuevo(caso)
    assert resultado["estado"] == "revision", resultado["error"]
    return caso


def test_aplicar_con_la_api_real_regenera_el_auto_con_el_formato_nuevo(caso_en_revision, cliente) -> None:
    from tutela2 import salidas

    (auto,) = salidas.principal(caso_en_revision).glob("*AutoAsume*.docx")
    antes = "\n".join(parrafos_docx(auto))
    centinela = despacho_centinela()
    guardar_global(cliente, centinela, "A")
    assert centinela.juez not in antes and centinela.nombre_corto not in antes

    r = cliente.post("/api/casos/real/formato")

    assert r.status_code == 200, r.text
    (auto,) = salidas.principal(caso_en_revision).glob("*AutoAsume*.docx")
    despues = "\n".join(parrafos_docx(auto))
    assert centinela.nombre_corto in despues and centinela.juez in despues
    assert cfgmod.cargar(caso_en_revision, entorno=False).despacho == centinela
    assert formato_global.vigente()[0] == centinela
    assert cliente.get("/api/casos/real/estado").json()["estado"] == "revision"


def test_aplicar_con_la_api_real_se_niega_tras_iniciar(caso_en_revision, cliente) -> None:
    from tutela2 import api

    resultado = api.iniciar(caso_en_revision)
    assert resultado["estado"] == "esperando_decision", resultado["error"]
    guardar_global(cliente, despacho_centinela())
    antes = (caso_en_revision / "config.json").read_bytes()
    r = cliente.post("/api/casos/real/formato")
    assert r.status_code == 409
    assert (caso_en_revision / "config.json").read_bytes() == antes
