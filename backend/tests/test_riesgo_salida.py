from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from test_graph import Verificador, _doc, ingesta_sintetica

from tutela2 import api, fallos, ingest, llm, riesgo_salida, server
from tutela2 import citas as citas_real
from tutela2 import config as cfgmod
from tutela2 import preferencias as pref
from tutela2.config import ESFUERZOS, MODELOS, Config, LLMConfig
from tutela2.contexto_documentos import Contexto
from tutela2.llm import FakeClient
from tutela2.models import Ingesta

HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"
VARIABLES = ("TUTELA2_MODELO", "TUTELA2_EFFORT", "TUTELA2_MAX_TOKENS", "TUTELA2_PROVEEDOR_LLM", "TUTELA2_MODELOS_PERMITIDOS", "TUTELA2_PROVEEDOR")


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    for var in VARIABLES:
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    monkeypatch.setattr(pref, "_APLICADAS", {})
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


def _cfg(modelo: str = HAIKU, effort: str = "xhigh", **llm_extra) -> Config:
    return Config(llm=LLMConfig(proveedor="fake", modelo=modelo, effort=effort, **llm_extra), verificar_relatoria=False)


def _plan(documentos: int, caracteres: int) -> Contexto:
    return Contexto("x" * caracteres, [], "", documentos)


# --- la tabla -------------------------------------------------------------------------------------------------------


def test_la_tabla_solo_dice_lo_que_se_midio():
    assert set(riesgo_salida.GUIAS) == {HAIKU}
    guia = riesgo_salida.GUIAS[HAIKU]
    assert guia.recomendado == "high"
    assert {e: (r.nivel, r.alternativa) for e, r in guia.riesgos.items()} == {
        "xhigh": ("alto", "high"),
        "max": ("alto", "high"),
        "high": ("poco_margen", "medium"),
    }
    assert riesgo_salida.riesgo_de(SONNET, "xhigh") is None
    assert riesgo_salida.riesgo_de("claude-opus-5-5", "max") is None
    assert riesgo_salida.riesgo_de(HAIKU, "medium") is None and riesgo_salida.riesgo_de(HAIKU, "low") is None


def test_la_tabla_es_coherente_con_los_esfuerzos_y_modelos_del_catalogo():
    for modelo, guia in riesgo_salida.GUIAS.items():
        assert modelo in MODELOS and guia.recomendado in ESFUERZOS
        assert guia.riesgos.get(guia.recomendado, riesgo_salida.Riesgo("poco_margen", "")).nivel != "alto"
        for esfuerzo, riesgo in guia.riesgos.items():
            assert esfuerzo in ESFUERZOS and riesgo.alternativa in ESFUERZOS
            assert ESFUERZOS.index(riesgo.alternativa) < ESFUERZOS.index(esfuerzo)
            siguiente = guia.riesgos.get(riesgo.alternativa)
            assert siguiente is None or siguiente.nivel != "alto"


def test_ningun_modelo_arranca_con_un_esfuerzo_que_agote_el_tope():
    defecto = LLMConfig().effort
    assert defecto == "high"
    for modelo in MODELOS:
        encontrado = riesgo_salida.riesgo_de(modelo, defecto)
        assert encontrado is None or encontrado[1].nivel != "alto"


# --- /api/ia ------------------------------------------------------------------------------------------------------


@pytest.fixture
def casos(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    return tmp_path / "casos"


@pytest.fixture
def cliente(casos) -> TestClient:
    server.JOBS.clear()
    return TestClient(server.app, base_url="http://127.0.0.1")


def test_api_ia_expone_la_guia_de_esfuerzo_solo_del_modelo_medido(cliente):
    guia = cliente.get("/api/ia").json()["guia_esfuerzo"]
    assert set(guia) == {HAIKU}
    assert guia[HAIKU]["recomendado"] == "high"
    riesgos = guia[HAIKU]["riesgos"]
    assert {e: (r["nivel"], r["alternativa"]) for e, r in riesgos.items()} == {
        "xhigh": ("alto", "high"),
        "max": ("alto", "high"),
        "high": ("poco_margen", "medium"),
    }
    assert "Haiku 5.5" in riesgos["xhigh"]["aviso"] and "agotar el tope de salida" in riesgos["xhigh"]["aviso"] and "high" in riesgos["xhigh"]["aviso"]
    assert "poco margen" in riesgos["high"]["aviso"] and "medium" in riesgos["high"]["aviso"]
    assert all(r["aviso"].count("{") == 0 for r in riesgos.values())


def test_elegir_el_modelo_pequeno_no_cambia_el_esfuerzo_y_lo_guardado_no_se_pisa(cliente):
    r = cliente.put("/api/ia", json={"modelo": HAIKU})
    assert r.status_code == 200 and r.json()["modelo"] == HAIKU and r.json()["effort"] == "high"
    assert r.json()["origen"]["effort"]["fuente"] == "defecto"
    r = cliente.put("/api/ia", json={"modelo": HAIKU, "effort": "xhigh"})
    leido = cliente.get("/api/ia").json()
    assert leido["effort"] == "xhigh" and leido["origen"]["effort"]["fuente"] == "guardado"
    assert leido["guia_esfuerzo"][HAIKU]["riesgos"]["xhigh"]["nivel"] == "alto"
    assert cliente.put("/api/ia", json=leido).status_code == 200


def test_openapi_documenta_la_guia_de_esfuerzo(cliente):
    esquemas = cliente.get("/openapi.json").json()["components"]["schemas"]
    assert "guia_esfuerzo" in esquemas["IAEstado"]["properties"]
    assert set(esquemas["IARiesgoEsfuerzo"]["properties"]) == {"nivel", "alternativa", "aviso"}
    assert set(esquemas["IAGuiaModelo"]["properties"]) == {"recomendado", "riesgos"}


# --- el aviso anticipado de la apertura -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("documentos", "caracteres", "avisa"),
    [
        (25, 10_000, True),
        (riesgo_salida.UMBRAL_DOCUMENTOS, 10_000, True),
        (riesgo_salida.UMBRAL_DOCUMENTOS - 1, 10_000, False),
        (3, riesgo_salida.UMBRAL_CARACTERES, True),
        (3, riesgo_salida.UMBRAL_CARACTERES - 1, False),
        (7, 40_000, False),
        (0, 0, False),
    ],
)
def test_solo_un_expediente_grande_dispara_el_aviso(documentos, caracteres, avisa):
    estimado = riesgo_salida.estimar_apertura(_plan(documentos, caracteres), _cfg())
    assert (estimado is not None) is avisa


def test_el_aviso_dice_el_nivel_la_alternativa_y_cuanto_pesa_el_expediente():
    estimado = riesgo_salida.estimar_apertura(_plan(25, 310_000), _cfg(effort="xhigh"))
    assert estimado == {
        "nivel": "alto",
        "modelo": HAIKU,
        "esfuerzo": "xhigh",
        "alternativa": "high",
        "documentos": 25,
        "caracteres": 310_000,
        "max_tokens": 64000,
        "ajustable": True,
        "mensaje": estimado["mensaje"],
    }
    assert "25 documentos" in estimado["mensaje"] and "Haiku 5.5" in estimado["mensaje"] and "64.000 tokens" in estimado["mensaje"]
    assert "agotar el tope de salida" in estimado["mensaje"] and "xhigh" in estimado["mensaje"]
    alto = riesgo_salida.estimar_apertura(_plan(25, 310_000), _cfg(effort="high", max_tokens=32000))
    assert alto["nivel"] == "poco_margen" and alto["alternativa"] == "medium" and "32.000 tokens" in alto["mensaje"] and "poco margen" in alto["mensaje"]


@pytest.mark.parametrize(
    ("modelo", "effort"),
    [(HAIKU, "medium"), (HAIKU, "low"), (SONNET, "xhigh"), (SONNET, "max"), ("claude-opus-5-5", "xhigh")],
)
def test_lo_que_no_se_midio_no_avisa_por_grande_que_sea_el_expediente(modelo, effort):
    assert riesgo_salida.estimar_apertura(_plan(60, 2_000_000), _cfg(modelo, effort)) is None


def test_el_aviso_sigue_al_modelo_y_al_esfuerzo_de_la_apertura_no_a_los_generales():
    grande = _plan(25, 310_000)
    cfg = _cfg(SONNET, "xhigh")
    assert riesgo_salida.estimar_apertura(grande, cfg) is None
    cfg.llm.modelo_por_nodo = {"apertura": HAIKU}
    assert riesgo_salida.estimar_apertura(grande, cfg)["nivel"] == "alto"
    fijo = _cfg(HAIKU, "medium")
    assert riesgo_salida.estimar_apertura(grande, fijo) is None
    fijo.llm.effort_por_nodo = {"apertura": "xhigh"}
    estimado = riesgo_salida.estimar_apertura(grande, fijo)
    assert estimado["esfuerzo"] == "xhigh" and estimado["ajustable"] is False
    otro_paso = _cfg(HAIKU, "medium")
    otro_paso.llm.effort_por_nodo = {"consideraciones": "xhigh"}
    assert riesgo_salida.estimar_apertura(grande, otro_paso) is None


def _contestaciones(ing: Ingesta, cuantas: int, texto: str) -> Ingesta:
    ing.documentos += [_doc("1a", 100 + i, "contestacion", f"Respuesta{i}.pdf", [f"Contestación {i}. {texto}"]) for i in range(cuantas)]
    return ing


@pytest.fixture
def crear_caso(tmp_path, monkeypatch):
    def crear(ing: Ingesta, cfg: Config, carpeta=None):
        carpeta = carpeta or tmp_path / "caso-riesgo"
        (carpeta / "insumos").mkdir(parents=True)
        cfgmod.guardar(carpeta, cfg)
        monkeypatch.setattr(ingest, "ingerir", lambda d, c: ing, raising=False)
        return carpeta

    return crear


def test_la_revision_lleva_el_aviso_con_lo_que_la_apertura_de_verdad_va_a_leer(crear_caso, monkeypatch):
    caso = crear_caso(_contestaciones(ingesta_sintetica(), 18, "Hechos y fundamentos. " * 40), _cfg(effort="xhigh"))
    r = api.nuevo(caso)
    riesgo = r["resumen"]["riesgo_salida"]
    assert r["estado"] == "revision" and riesgo["nivel"] == "alto" and riesgo["alternativa"] == "high" and riesgo["ajustable"] is True
    assert api.estado(caso)["resumen"]["riesgo_salida"] == riesgo

    cliente = FakeClient()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    enviado = llm.leer_secciones(next(u for n, u in cliente.llamadas if n == "apertura"))["DOCUMENTOS"]
    assert enviado.count("### DOC ") == riesgo["documentos"]
    assert abs(len(enviado) - riesgo["caracteres"]) <= 2


def test_un_expediente_pequeno_o_un_esfuerzo_medido_no_llevan_aviso(crear_caso):
    pequeno = crear_caso(ingesta_sintetica(), _cfg(effort="xhigh"))
    assert api.nuevo(pequeno)["resumen"]["riesgo_salida"] is None
    cfgmod.guardar(pequeno, _cfg(effort="medium"))
    assert api.estado(pequeno)["resumen"]["riesgo_salida"] is None


def test_bajar_el_esfuerzo_en_las_preferencias_apaga_el_aviso_sin_tocar_el_config_del_caso(crear_caso, cliente, casos):
    caso = crear_caso(_contestaciones(ingesta_sintetica(), 18, "Hechos y fundamentos. " * 40), _cfg(effort="xhigh"), casos / "grande")
    antes = api.nuevo(caso)["resumen"]["riesgo_salida"]
    assert antes["esfuerzo"] == "xhigh"
    guardado = (caso / cfgmod.ARCHIVO).read_text(encoding="utf-8")
    estado = f"/api/casos/{caso.name}/estado"
    assert cliente.put("/api/ia", json={"modelo": HAIKU, "effort": antes["alternativa"]}).status_code == 200
    despues = cliente.get(estado).json()["resumen"]["riesgo_salida"]
    assert despues["nivel"] == "poco_margen" and despues["esfuerzo"] == "high" and despues["alternativa"] == "medium"
    assert cliente.put("/api/ia", json={"effort": "medium"}).status_code == 200
    assert cliente.get(estado).json()["resumen"]["riesgo_salida"] is None
    assert (caso / cfgmod.ARCHIVO).read_text(encoding="utf-8") == guardado


def test_el_estado_aplica_lo_guardado_aunque_el_servidor_acabe_de_arrancar(crear_caso, cliente, casos):
    caso = crear_caso(_contestaciones(ingesta_sintetica(), 18, "Hechos y fundamentos. " * 40), Config(llm=LLMConfig(proveedor="fake")), casos / "grande")
    api.nuevo(caso)
    assert cliente.get(f"/api/casos/{caso.name}/estado").json()["resumen"]["riesgo_salida"] is None
    casos.joinpath(".preferencias.json").write_text('{"modelo": "claude-haiku-5-5", "effort": "xhigh"}', encoding="utf-8")
    assert "TUTELA2_EFFORT" not in os.environ
    riesgo = cliente.get(f"/api/casos/{caso.name}/estado").json()["resumen"]["riesgo_salida"]
    assert riesgo["nivel"] == "alto" and riesgo["modelo"] == HAIKU and riesgo["esfuerzo"] == "xhigh"


# --- el corte por el tope de salida ---------------------------------------------------------------------------------


class CortaEn:
    """Responde como el proveedor falso salvo en el paso que se corta por el tope de salida, con el error real de ``llm``."""

    def __init__(self, nodo: str):
        self.nodo = nodo
        self.real = FakeClient()
        self.llamadas: list[str] = []

    def estructurado(self, nodo, system, user, schema, cfg):
        self.llamadas.append(nodo)
        if nodo == self.nodo:
            raise llm._error("tokens", cfg, nodo, detalle=f"La respuesta se cortó por el límite de tokens ({cfg.llm.max_tokens}) (stop_reason=max_tokens).")
        return self.real.estructurado(nodo, system, user, schema, cfg)


@pytest.fixture
def caso_con_haiku(crear_caso):
    return crear_caso(ingesta_sintetica(), _cfg(effort="xhigh"))


def test_el_corte_deja_el_mensaje_de_siempre_y_ofrece_bajar_el_esfuerzo(caso_con_haiku, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: CortaEn("apertura"))
    api.nuevo(caso_con_haiku)
    api.iniciar(caso_con_haiku)
    r = api.estado(caso_con_haiku)
    assert r["estado"] == "error" and "La respuesta se cortó por el límite de salida (64.000 tokens)" in r["error"]
    assert "Baje el esfuerzo de razonamiento en Inteligencia artificial y pulse «Continuar»" in r["error"]
    assert r["sugerencia_esfuerzo"] == {"nodo": "apertura", "modelo": HAIKU, "actual": "xhigh", "sugerido": "high"}
    assert fallos.leer(caso_con_haiku)[0]["effort"] == "xhigh"


def test_tras_bajar_el_esfuerzo_ya_no_se_ofrece_y_el_tope_de_reintentos_se_reinicia(caso_con_haiku, monkeypatch):
    cliente = CortaEn("apertura")
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(caso_con_haiku)
    api.iniciar(caso_con_haiku)
    api.continuar(caso_con_haiku)
    api.continuar(caso_con_haiku)
    detenido = api.estado(caso_con_haiku)
    assert detenido["tope_intentos"] is True and cliente.llamadas == ["apertura"] * 3
    assert detenido["sugerencia_esfuerzo"]["sugerido"] == "high"

    cfgmod.guardar(caso_con_haiku, _cfg(effort="high"))
    estado = api.estado(caso_con_haiku)
    assert estado["tope_intentos"] is False and estado["sugerencia_esfuerzo"] is None

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: FakeClient())
    fin = api.continuar(caso_con_haiku)
    assert fin["estado"] == "esperando_decision" and fin["ok"] is True


def test_si_se_corta_otra_vez_con_el_esfuerzo_nuevo_se_ofrece_el_siguiente_nivel(caso_con_haiku, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: CortaEn("apertura"))
    api.nuevo(caso_con_haiku)
    api.iniciar(caso_con_haiku)
    cfgmod.guardar(caso_con_haiku, _cfg(effort="high"))
    api.continuar(caso_con_haiku)
    r = api.estado(caso_con_haiku)
    assert r["estado"] == "error" and r["sugerencia_esfuerzo"] == {"nodo": "apertura", "modelo": HAIKU, "actual": "high", "sugerido": "medium"}
    assert [f["effort"] for f in fallos.leer(caso_con_haiku)] == ["xhigh", "high"]


def test_continuar_tras_bajar_el_esfuerzo_no_repite_los_pasos_ya_redactados(caso_con_haiku, monkeypatch):
    cliente = CortaEn("consideraciones")
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(caso_con_haiku)
    api.iniciar(caso_con_haiku)
    r = api.estado(caso_con_haiku)
    assert r["estado"] == "error" and r["sugerencia_esfuerzo"]["nodo"] == "consideraciones"
    assert cliente.llamadas == ["apertura", "apoderados", "consideraciones"]
    previa = api.estado(caso_con_haiku)["resumen"]
    cfgmod.guardar(caso_con_haiku, _cfg(effort=r["sugerencia_esfuerzo"]["sugerido"]))

    reanudado = FakeClient()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: reanudado)
    fin = api.continuar(caso_con_haiku)
    assert fin["estado"] == "esperando_decision"
    assert [nodo for nodo, _ in reanudado.llamadas] == ["consideraciones"]
    assert fin["resumen"]["apertura"] == previa["apertura"]
    assert [b["nodo"] for b in fin["resumen"]["bitacora"]] == ["apertura", "apoderados", "consideraciones"]


def _cortada_en_apertura(caso, monkeypatch, cfg: Config):
    cfgmod.guardar(caso, cfg)
    monkeypatch.setattr(llm, "cliente_para", lambda c: CortaEn("apertura"))
    api.nuevo(caso)
    api.iniciar(caso)
    return api.estado(caso)


def test_sin_sugerencia_cuando_bajar_el_esfuerzo_no_lo_cambiaria_o_no_hay_donde_bajar(caso_con_haiku, monkeypatch):
    fijo = _cfg(effort="xhigh")
    fijo.llm.effort_por_nodo = {"apertura": "xhigh"}
    assert _cortada_en_apertura(caso_con_haiku, monkeypatch, fijo)["sugerencia_esfuerzo"] is None
    assert _cortada_en_apertura(caso_con_haiku, monkeypatch, _cfg(effort="low"))["sugerencia_esfuerzo"] is None
    gemini = Config(llm=LLMConfig(proveedor="gemini", modelo="gemini-4-hydrogen", effort="xhigh"), verificar_relatoria=False)
    assert _cortada_en_apertura(caso_con_haiku, monkeypatch, gemini).get("sugerencia_esfuerzo") is None


def test_un_modelo_sin_guia_baja_un_nivel_y_otro_fallo_no_ofrece_nada(caso_con_haiku, monkeypatch):
    r = _cortada_en_apertura(caso_con_haiku, monkeypatch, _cfg(SONNET, "max"))
    assert r["sugerencia_esfuerzo"] == {"nodo": "apertura", "modelo": SONNET, "actual": "max", "sugerido": "xhigh"}

    class Rechaza:
        def estructurado(self, nodo, *a):
            raise llm._error("rechazo", a[-1], nodo)

    cfgmod.guardar(caso_con_haiku, _cfg())
    monkeypatch.setattr(llm, "cliente_para", lambda c: Rechaza())
    api.nuevo(caso_con_haiku, descartar=True)
    api.iniciar(caso_con_haiku)
    r = api.estado(caso_con_haiku)
    assert r["estado"] == "error" and r["sugerencia_esfuerzo"] is None


def test_un_caso_sin_fallos_no_trae_sugerencia(caso_con_haiku):
    api.nuevo(caso_con_haiku)
    assert "sugerencia_esfuerzo" not in api.estado(caso_con_haiku)
