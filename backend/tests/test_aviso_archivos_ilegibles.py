from __future__ import annotations

import errno
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tutela2 import almacenamiento, formato_global, validacion
from tutela2 import preferencias as pref
from tutela2 import server
from tutela2.config import Despacho

VARIABLES = (
    "TUTELA2_MODELO",
    "TUTELA2_JEV_MODO",
    "TUTELA2_JEV_UMBRAL",
    "TUTELA2_EFFORT",
    "TUTELA2_MAX_TOKENS",
    "TUTELA2_MAX_RETRIES",
    "TUTELA2_PROVEEDOR_LLM",
    "TUTELA2_GEMINI_MODELO",
    "TUTELA2_GEMINI_RAZONAMIENTO",
    "TUTELA2_MODELOS_PERMITIDOS",
    "TUTELA2_PROVEEDOR",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "JEV_API_KEY",
)


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    for var in VARIABLES:
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    monkeypatch.setattr(pref, "_APLICADAS", {})


@pytest.fixture
def casos(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    carpeta = tmp_path / "casos"
    carpeta.mkdir()
    return carpeta


@pytest.fixture
def cliente(casos) -> TestClient:
    server.JOBS.clear()
    return TestClient(server.app, base_url="http://127.0.0.1")


def _formato_valido(juez: str = "JUEZ PROPIO") -> str:
    return json.dumps({"valores": Despacho(juez=juez).model_dump(), "plantilla_gen": "A"}, ensure_ascii=False)


def _copias(casos: Path, nombre: str) -> list[Path]:
    return sorted(casos.glob(f"{nombre}.*.bak"))


ILEGIBLES = {
    "coma final": (_formato_valido().replace('"plantilla_gen": "A"', '"plantilla_gen": "A",').replace('"A"}', '"A",}').encode(), "no es un JSON válido (línea 1"),
    "vacío": (b"", "está vacío"),
    "no es un objeto": (b"[1, 2]", "debe contener un objeto JSON entre llaves"),
    "ANSI": ('{"valores": {"juez": "José Ñandú"}}'.encode("latin-1"), "no está guardado en UTF-8"),
    "sin valores": (b'{"plantilla_gen": "A"}', "le falta el campo «valores»"),
    "valores no válidos": (b'{"valores": {"juez": 7}, "plantilla_gen": "A"}', "los datos del despacho no son válidos"),
    "plantilla inválida": (json.dumps({"valores": {}, "plantilla_gen": "Z"}).encode(), "«plantilla_gen» debe ser A o B"),
}


def test_sin_archivo_o_con_un_archivo_sano_no_hay_aviso(cliente, casos):
    assert cliente.get("/api/formato").json()["aviso"] is None
    (casos / ".formato.json").write_text(_formato_valido(), encoding="utf-8")
    r = cliente.get("/api/formato").json()
    assert r["aviso"] is None and r["valores"]["juez"] == "JUEZ PROPIO"
    (casos / ".formato.json").write_bytes(b"\xef\xbb\xbf" + _formato_valido().encode())
    assert cliente.get("/api/formato").json()["aviso"] is None


@pytest.mark.parametrize("contenido", ILEGIBLES.values(), ids=ILEGIBLES.keys())
def test_un_formato_ilegible_se_avisa_con_el_motivo_y_dice_que_se_usa_lo_de_fabrica(cliente, casos, contenido):
    crudo, motivo = contenido
    (casos / ".formato.json").write_bytes(crudo)
    r = cliente.get("/api/formato").json()
    assert r["valores"] == Despacho().model_dump()
    assert r["aviso"].startswith("El archivo del formato guardado (.formato.json) no se pudo leer: ") and motivo in r["aviso"]
    assert "datos que trae de fábrica" in r["aviso"] and "copia" in r["aviso"]
    assert str(casos) not in r["aviso"] and "Traceback" not in r["aviso"]


def test_guardar_sobre_un_formato_ilegible_deja_una_copia_y_lo_dice(cliente, casos):
    roto = b'{"valores": {"juez": "PERDIDO"},}'
    (casos / ".formato.json").write_bytes(roto)
    actual = cliente.get("/api/formato").json()
    valores = {**actual["valores"], "juez": "JUEZ NUEVO"}
    r = cliente.put("/api/formato", json={"valores": valores, "plantilla_gen": "A", "version_base": actual["version"]})
    assert r.status_code == 200, r.text
    [copia] = _copias(casos, ".formato.json")
    assert copia.read_bytes() == roto
    assert r.json()["aviso"] == formato_global.AVISO_COPIA.format(copia=copia.name) and copia.name in r.json()["aviso"]
    assert r.json()["valores"]["juez"] == "JUEZ NUEVO"
    assert json.loads((casos / ".formato.json").read_text(encoding="utf-8"))["valores"]["juez"] == "JUEZ NUEVO"
    assert cliente.get("/api/formato").json()["aviso"] is None


def test_guardar_sobre_un_formato_sano_o_inexistente_no_deja_copias(cliente, casos):
    actual = cliente.get("/api/formato").json()
    cuerpo = {"valores": {**actual["valores"], "juez": "UNO"}, "plantilla_gen": "B", "version_base": actual["version"]}
    r = cliente.put("/api/formato", json=cuerpo)
    assert r.status_code == 200 and r.json()["aviso"] is None
    r = cliente.put("/api/formato", json={**cuerpo, "valores": {**cuerpo["valores"], "juez": "DOS"}, "version_base": r.json()["version"]})
    assert r.status_code == 200 and r.json()["aviso"] is None
    assert _copias(casos, ".formato.json") == []


def test_si_no_se_puede_guardar_la_copia_no_se_pisa_el_archivo_ilegible(cliente, casos, monkeypatch):
    roto = b"{no es json"
    (casos / ".formato.json").write_bytes(roto)
    actual = cliente.get("/api/formato").json()

    def sin_espacio(ruta):
        raise OSError(errno.ENOSPC, "No space left on device", str(ruta))

    monkeypatch.setattr(almacenamiento, "copia_de_respaldo", sin_espacio)
    r = cliente.put("/api/formato", json={"valores": actual["valores"], "plantilla_gen": "B", "version_base": actual["version"]})
    assert r.status_code == 507
    assert (casos / ".formato.json").read_bytes() == roto


def test_dos_copias_en_el_mismo_segundo_no_se_pisan(tmp_path):
    ruta = tmp_path / ".formato.json"
    ruta.write_text("uno", encoding="utf-8")
    primera = almacenamiento.copia_de_respaldo(ruta)
    ruta.write_text("dos", encoding="utf-8")
    segunda = almacenamiento.copia_de_respaldo(ruta)
    assert primera != segunda and primera.read_text(encoding="utf-8") == "uno" and segunda.read_text(encoding="utf-8") == "dos"
    assert primera.name.startswith(".formato.json.") and primera.suffix == ".bak"


PREFS_ILEGIBLES = {
    "coma final": (b'{"effort": "low",}', "no se pudo leer: no es un JSON válido"),
    "vacío": (b"", "no se pudo leer: está vacío"),
    "no es un objeto": (b'"low"', "no se pudo leer: debe contener un objeto JSON entre llaves"),
    "ANSI": ('{"modelo": "ñ"}'.encode("latin-1"), "no se pudo leer: no está guardado en UTF-8"),
}


def test_sin_archivo_de_preferencias_o_con_uno_sano_no_hay_aviso(cliente, casos):
    assert cliente.get("/api/ia").json()["aviso"] is None
    (casos / ".preferencias.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"effort": "low"}).encode())
    r = cliente.get("/api/ia").json()
    assert r["aviso"] is None and r["effort"] == "low"


@pytest.mark.parametrize("contenido", PREFS_ILEGIBLES.values(), ids=PREFS_ILEGIBLES.keys())
def test_unas_preferencias_ilegibles_se_avisan_con_el_motivo(cliente, casos, contenido):
    crudo, motivo = contenido
    (casos / ".preferencias.json").write_bytes(crudo)
    r = cliente.get("/api/ia").json()
    assert r["aviso"].startswith("El archivo de preferencias (.preferencias.json) ") and motivo in r["aviso"]
    assert "valores por defecto" in r["aviso"] and "copia" in r["aviso"]
    assert str(casos) not in r["aviso"]


def test_unos_valores_que_se_ignoran_se_nombran_y_la_politica_de_modelos_no_cuenta(cliente, casos, monkeypatch):
    (casos / ".preferencias.json").write_text(json.dumps({"effort": "mucho", "desconocida": 1, "max_tokens": 32000}), encoding="utf-8")
    r = cliente.get("/api/ia").json()
    assert r["max_tokens"] == 32000 and r["effort"] == "high"
    assert "tiene valores que no se pueden usar y se ignoran" in r["aviso"]
    assert "«effort» (debe ser uno de:" in r["aviso"] and "«desconocida» (no es un campo reconocido)" in r["aviso"]
    assert "max_tokens" not in r["aviso"]

    (casos / ".preferencias.json").write_text(json.dumps({"modelo": "claude-opus-5-5"}), encoding="utf-8")
    monkeypatch.setenv("TUTELA2_MODELOS_PERMITIDOS", "claude-sonnet-5-5")
    r = cliente.get("/api/ia").json()
    assert r["aviso"] is None and r["modelo"] == "claude-sonnet-5-5"


def test_guardar_ia_sobre_un_archivo_ilegible_deja_una_copia_y_lo_dice(cliente, casos):
    roto = b'{"effort": "low", "max_tokens": 32000,}'
    (casos / ".preferencias.json").write_bytes(roto)
    r = cliente.put("/api/ia", json={"effort": "medium"})
    assert r.status_code == 200, r.text
    [copia] = _copias(casos, ".preferencias.json")
    assert copia.read_bytes() == roto
    assert r.json()["aviso"] == pref.AVISO_COPIA.format(copia=copia.name)
    assert r.json()["effort"] == "medium"
    assert json.loads((casos / ".preferencias.json").read_text(encoding="utf-8")) == {"effort": "medium"}
    assert cliente.get("/api/ia").json()["aviso"] is None


def test_guardar_ia_con_valores_ignorados_tambien_conserva_lo_que_se_descarta(cliente, casos):
    original = json.dumps({"effort": "mucho", "max_tokens": 32000})
    (casos / ".preferencias.json").write_text(original, encoding="utf-8")
    r = cliente.put("/api/ia", json={"max_retries": 2})
    assert r.status_code == 200
    [copia] = _copias(casos, ".preferencias.json")
    assert copia.read_text(encoding="utf-8") == original
    assert json.loads((casos / ".preferencias.json").read_text(encoding="utf-8")) == {"max_tokens": 32000, "max_retries": 2}


def test_elegir_modelo_sobre_un_archivo_ilegible_tambien_deja_la_copia(cliente, casos):
    (casos / ".preferencias.json").write_bytes(b"{x")
    assert cliente.post("/api/modelo", json={"modelo": "claude-haiku-5-5"}).status_code == 200
    assert len(_copias(casos, ".preferencias.json")) == 1


def test_guardar_ia_sobre_un_archivo_sano_no_deja_copias(cliente, casos):
    (casos / ".preferencias.json").write_text(json.dumps({"effort": "low"}), encoding="utf-8")
    r = cliente.put("/api/ia", json={"effort": "medium"})
    assert r.status_code == 200 and r.json()["aviso"] is None
    assert _copias(casos, ".preferencias.json") == []


def test_leer_json_objeto_dice_por_que_no_pudo(tmp_path):
    ruta = tmp_path / "x.json"
    ruta.write_text('{"a": 1}', encoding="utf-8")
    assert validacion.leer_json_objeto(ruta) == ({"a": 1}, None)
    assert validacion.leer_json_objeto(tmp_path / "no-existe.json")[1] == "el servidor no puede abrirlo (revise sus permisos)"
    ruta.write_text("[" * 100000, encoding="utf-8")
    assert validacion.leer_json_objeto(ruta)[0] is None


def test_no_se_aplica_a_un_caso_un_formato_guardado_que_no_se_pudo_leer(cliente, casos, monkeypatch):
    from tutela2 import config as cfgmod
    from tutela2.config import Config

    caso = casos / "caso-1"
    caso.mkdir()
    propio = Despacho(juez="JUEZ DEL CASO")
    cfgmod.guardar(caso, Config(despacho=propio, plantilla_gen="A"))
    (casos / ".formato.json").write_bytes(b'{"valores": {},}')
    r = cliente.post("/api/casos/caso-1/formato")
    assert r.status_code == 409 and "no se pudo leer" in r.json()["detail"] and "datos que trae de fábrica" in r.json()["detail"]
    assert cfgmod.cargar(caso, entorno=False).despacho == propio


def test_devolver_el_get_con_su_aviso_se_acepta_y_el_aviso_no_se_guarda(cliente, casos):
    (casos / ".preferencias.json").write_bytes(b"{x")
    leido = cliente.get("/api/ia").json()
    assert leido["aviso"]
    leido["effort"] = "max"
    r = cliente.put("/api/ia", json=leido)
    assert r.status_code == 200 and r.json()["effort"] == "max"
    assert "aviso" not in json.loads((casos / ".preferencias.json").read_text(encoding="utf-8"))


def test_un_modelo_que_no_existe_o_un_nivel_que_el_modelo_no_admite_si_se_avisan_y_se_respaldan(cliente, casos):
    (casos / ".preferencias.json").write_text(json.dumps({"modelo": "claude-inventado", "effort": "low"}), encoding="utf-8")
    r = cliente.get("/api/ia").json()
    assert "«modelo» (no es un modelo permitido)" in r["aviso"] and r["modelo"] == "claude-sonnet-5-5" and r["effort"] == "low"
    assert cliente.put("/api/ia", json={"effort": "medium"}).status_code == 200
    assert len(_copias(casos, ".preferencias.json")) == 1

    incompatible = {"proveedor": "gemini", "gemini": {"modelo": "gemini-4-carbon", "razonamiento": "xhigh"}}
    (casos / ".preferencias.json").write_text(json.dumps(incompatible), encoding="utf-8")
    r = cliente.get("/api/ia").json()
    assert "«gemini.razonamiento» (con gemini-4-carbon debe ser uno de: low, medium, high)" in r["aviso"]


def test_un_modelo_valido_que_solo_deja_fuera_la_politica_del_servidor_no_se_avisa_pero_uno_inventado_si(cliente, casos, monkeypatch):
    monkeypatch.setenv("TUTELA2_MODELOS_PERMITIDOS", "claude-sonnet-5-5")
    (casos / ".preferencias.json").write_text(json.dumps({"modelo": "claude-opus-5-5"}), encoding="utf-8")
    assert cliente.get("/api/ia").json()["aviso"] is None
    (casos / ".preferencias.json").write_text(json.dumps({"modelo": "claude-inventado"}), encoding="utf-8")
    assert "«modelo»" in cliente.get("/api/ia").json()["aviso"]


def test_un_numero_de_miles_de_digitos_es_un_archivo_ilegible_y_no_un_500(cliente, casos):
    enorme = ('{"max_tokens": ' + "9" * 5000 + "}").encode()
    (casos / ".preferencias.json").write_bytes(enorme)
    r = cliente.get("/api/ia")
    assert r.status_code == 200 and "un número tiene demasiados dígitos" in r.json()["aviso"]
    r = cliente.put("/api/ia", json={"effort": "low"})
    assert r.status_code == 200
    assert _copias(casos, ".preferencias.json")[0].read_bytes() == enorme

    (casos / ".formato.json").write_bytes(('{"plantilla_gen": ' + "9" * 5000 + "}").encode())
    r = cliente.get("/api/formato")
    assert r.status_code == 200 and "un número tiene demasiados dígitos" in r.json()["aviso"]
    actual = r.json()
    r = cliente.put("/api/formato", json={"valores": actual["valores"], "plantilla_gen": "B", "version_base": actual["version"]})
    assert r.status_code == 200 and len(_copias(casos, ".formato.json")) == 1
