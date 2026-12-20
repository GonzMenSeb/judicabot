"""El juez confirma un pasaje que el sistema propuso «para revisar» (judicabot#278).

Todo es sintético: sentencias, páginas de la relatoría y partes inventadas; el modelo es un fake con salidas escritas a mano y la
relatoría se instala en la caché. Lo que estas pruebas no pueden decir: cómo lo vive el juez con una relatoría y una sentencia reales.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from test_graph import DECISION, ingesta_sintetica
from test_integridad_citas import (  # noqa: F401  (fixtures)
    R_DEBIDO_PROCESO,
    R_PETICION,
    R_SUBSIDIARIEDAD,
    SU082,
    SU712,
    T892,
    Modelo,
    cfg,
    sin_red,
)

from tutela2 import api, citas, confirmacion_citas, expediente, graph, ingest, llm, salidas, server, vista
from tutela2.config import Config
from tutela2.models import CitaVerificada

class ModeloContado(Modelo):
    def __init__(self, *args):
        super().__init__(*args)
        self.total = 0

    def estructurado(self, nodo, system, user, schema, cfg):
        self.total += 1
        return super().estructurado(nodo, system, user, schema, cfg)


@pytest.fixture
def caso(tmp_path, monkeypatch, cfg):  # noqa: F811
    carpeta = tmp_path / "caso-confirmar"
    (carpeta / "insumos").mkdir(parents=True)
    (carpeta / "config.json").write_text(Config.model_validate(cfg.model_dump()).model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    return carpeta


GUION = [(T892, R_SUBSIDIARIEDAD, ""), (SU712, R_DEBIDO_PROCESO, "")]


def esperando(caso, monkeypatch, guion=GUION):
    modelo = ModeloContado(guion)
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: modelo)
    api.nuevo(caso)
    r = api.iniciar(caso)
    assert r["estado"] == "esperando_decision", r["error"]
    return modelo


def citas_del_caso(caso) -> dict[str, CitaVerificada]:
    with api._grafo(caso, api.cfgmod.cargar(caso)) as (g, hilo):
        return {c["id"]: CitaVerificada.model_validate(c) for c in g.get_state(hilo).values["citas"]}


def alertas_del_caso(caso) -> list[str]:
    with api._grafo(caso, api.cfgmod.cargar(caso)) as (g, hilo):
        return g.get_state(hilo).values["alertas"]["consideraciones"]


def marcas(caso, ruta="trabajo/previo.docx") -> list[str]:
    return expediente._faltas_en(caso / "salidas" / ruta)


def sha(caso, cita_id="c2") -> str:
    return confirmacion_citas.huella_del_pasaje(citas_del_caso(caso)[cita_id])


# --- confirmar mientras el caso espera la decisión -----------------------------------------------------------------------------


def test_confirmar_el_pasaje_cuenta_para_el_minimo_quita_el_bloqueo_y_regenera_el_borrador_sin_llamar_al_modelo(caso, monkeypatch):
    modelo = esperando(caso, monkeypatch)
    llamadas = modelo.total
    antes = citas_del_caso(caso)
    assert (antes["c2"].estado, antes["c2"].resolucion) == ("alerta", "sistema_a_revisar")
    assert [m for m in alertas_del_caso(caso) if m.startswith("BLOQUEA:") and "se exigen al menos 2" in m]
    assert any("citas de jurisprudencia (hay 1 cita verificada y 0 por verificar y 1 con pasaje por confirmar" in m for m in marcas(caso))
    huella_antes = hashlib.sha256((caso / "salidas" / "trabajo" / "previo.docx").read_bytes()).hexdigest()

    r = api.confirmar_cita(caso, "c2", sha(caso), True)

    assert r == {"id": "c2", "confirmada": True, "verificadas": 2, "faltan": 0}
    assert modelo.total == llamadas
    c2 = citas_del_caso(caso)["c2"]
    assert (c2.estado, c2.resolucion, c2.confirmada_por_el_juez, c2.pasaje_del_sistema) == ("ok", "confirmada", True, False)
    assert c2.motivos[0].startswith("Confirmada por el juez") and "Pasaje propuesto por el sistema" in " ".join(c2.motivos)
    alertas = alertas_del_caso(caso)
    assert not [m for m in alertas if m.startswith("BLOQUEA:")] and not [m for m in alertas if "La cita c2" in m]
    assert not [m for m in marcas(caso) if "citas de jurisprudencia" in m]
    assert hashlib.sha256((caso / "salidas" / "trabajo" / "previo.docx").read_bytes()).hexdigest() != huella_antes
    estado = api.estado(caso)
    assert estado["estado"] == "esperando_decision" and estado["payload"]["previo_sha256"] != huella_antes
    assert graph.reglas_sin_cumplir({"consideraciones": alertas}) == {}


def avisos_de_jerarquia(caso) -> list[str]:
    return [m for m in alertas_del_caso(caso) if m.startswith("ALERTA: Jerarquía de citas: los reparos")]


def test_el_aviso_de_jerarquia_dice_que_el_pasaje_espera_confirmacion_y_la_confirmacion_lo_quita(caso, monkeypatch):
    esperando(caso, monkeypatch, guion=[(SU712, R_DEBIDO_PROCESO, "")])
    c1 = citas_del_caso(caso)["c1"]
    assert (c1.estado, c1.resolucion, c1.pagina_ok, c1.relatoria) == ("alerta", "sistema_a_revisar", True, None)
    (aviso,) = avisos_de_jerarquia(caso)
    assert aviso == (
        "ALERTA: Jerarquía de citas: los reparos R1, R2 y R3 solo cuentan con citas cuyo pasaje no alcanzó la barra de relevancia (75%) "
        "y espera su confirmación; lea el pasaje en el detalle de la cita y confírmelo si respalda la regla antes de firmar."
    )

    api.confirmar_cita(caso, "c1", sha(caso, "c1"), True)
    assert avisos_de_jerarquia(caso) == []

    api.confirmar_cita(caso, "c1", None, False)
    assert avisos_de_jerarquia(caso) == [aviso]


def test_el_aviso_de_jerarquia_dice_que_no_se_pudo_consultar_la_relatoria_cuando_el_servidor_no_la_obtuvo(caso, monkeypatch):
    inaccesible = citas.Relatoria(None, "inaccesible", "HTTP 403")
    monkeypatch.setattr(citas, "consultar_relatoria", lambda url, cfg: inaccesible)
    esperando(caso, monkeypatch, guion=[(SU712, R_DEBIDO_PROCESO, "")])
    c1 = citas_del_caso(caso)["c1"]
    assert (c1.estado, c1.relatoria, c1.pagina_ok, c1.resolucion) == ("alerta", "inaccesible", False, None)
    (aviso,) = avisos_de_jerarquia(caso)
    assert aviso == (
        "ALERTA: Jerarquía de citas: los reparos R1, R2 y R3 solo cuentan con citas que no se pudieron consultar en la relatoría; "
        "ábralas en la relatoría y verifíquelas a mano antes de firmar."
    )


def test_la_confirmacion_queda_en_la_carpeta_del_caso_con_la_sentencia_la_regla_y_el_pasaje(caso, monkeypatch):
    esperando(caso, monkeypatch)
    api.confirmar_cita(caso, "c2", sha(caso), True)
    (registro,) = json.loads((caso / confirmacion_citas.ARCHIVO).read_text(encoding="utf-8"))["confirmadas"]
    c2 = citas_del_caso(caso)["c2"]
    assert registro["sentencia"] == "SU-712/13"
    assert registro["pasaje_sha256"] == confirmacion_citas.huella(c2.texto_citado)
    assert registro["regla_sha256"] == confirmacion_citas.huella(R_DEBIDO_PROCESO)
    assert registro["fecha"].startswith("20") and R_DEBIDO_PROCESO not in json.dumps(registro)


def test_quitar_la_confirmacion_devuelve_la_cita_a_para_revisar_y_el_marcador_del_borrador(caso, monkeypatch):
    modelo = esperando(caso, monkeypatch)
    api.confirmar_cita(caso, "c2", sha(caso), True)
    llamadas = modelo.total

    r = api.confirmar_cita(caso, "c2", None, False)

    assert r == {"id": "c2", "confirmada": False, "verificadas": 1, "faltan": 1}
    c2 = citas_del_caso(caso)["c2"]
    assert (c2.estado, c2.resolucion) == ("alerta", "sistema_a_revisar")
    assert not any(m.startswith("Confirmada por el juez") for m in c2.motivos)
    assert [m for m in alertas_del_caso(caso) if m.startswith("BLOQUEA:") and "se exigen al menos 2" in m]
    assert any("1 con pasaje por confirmar" in m for m in marcas(caso))
    assert not (caso / confirmacion_citas.ARCHIVO).exists() and modelo.total == llamadas


def test_confirmar_dos_veces_o_quitar_sin_haber_confirmado_no_cambia_nada(caso, monkeypatch):
    esperando(caso, monkeypatch)
    estado = api.estado(caso)["payload"]["previo_sha256"]
    assert api.confirmar_cita(caso, "c2", None, False)["confirmada"] is False
    assert api.estado(caso)["payload"]["previo_sha256"] == estado
    api.confirmar_cita(caso, "c2", sha(caso), True)
    asentada = api.estado(caso)["payload"]["previo_sha256"]
    assert api.confirmar_cita(caso, "c2", sha(caso), True)["confirmada"] is True
    assert api.estado(caso)["payload"]["previo_sha256"] == asentada


def test_lo_que_no_se_puede_confirmar_se_rechaza_con_su_motivo(caso, monkeypatch):
    esperando(caso, monkeypatch)
    for cita, huella, estado, texto in (
        ("c1", None, 409, "Solo se confirma un pasaje que el sistema propuso «para revisar»"),
        ("c9", None, 404, "no tiene esa cita"),
        ("c2", "0" * 64, 409, "El pasaje de la cita cambió"),
    ):
        with pytest.raises(confirmacion_citas.ErrorConfirmacion) as e:
            api.confirmar_cita(caso, cita, huella, True)
        assert e.value.estado == estado and texto in str(e.value)
    assert not (caso / confirmacion_citas.ARCHIVO).exists() and citas_del_caso(caso)["c2"].resolucion == "sistema_a_revisar"


def test_un_caso_sin_borrador_no_admite_confirmaciones(tmp_path):
    carpeta = tmp_path / "vacio"
    carpeta.mkdir()
    with pytest.raises(confirmacion_citas.ErrorConfirmacion) as e:
        api.confirmar_cita(carpeta, "c1", None, True)
    assert e.value.estado == 409


# --- la vista dice qué se puede confirmar y qué ya se confirmó ---------------------------------------------------------------------


def test_la_vista_del_borrador_marca_lo_confirmable_y_lo_confirmado_con_la_huella_del_pasaje(caso, monkeypatch):
    esperando(caso, monkeypatch)
    leer = lambda: {c["id"]: c for c in json.loads((caso / "salidas" / "trabajo" / vista.ARCHIVOS["borrador"]).read_text(encoding="utf-8"))["citas"]}  # noqa: E731
    antes = leer()
    assert antes["c2"]["estado"] == "revisar" and antes["c2"]["confirmable"] is True and antes["c2"]["pasaje_sha256"] == sha(caso)
    assert "confirmable" not in antes["c1"] and "confirmada" not in antes["c1"] and "pasaje_sha256" not in antes["c1"]
    api.confirmar_cita(caso, "c2", sha(caso), True)
    despues = leer()
    assert despues["c2"]["estado"] == "verificada" and despues["c2"]["confirmada"] is True and "confirmable" not in despues["c2"]
    assert despues["c2"]["pasaje_sha256"] == sha(caso) and "Confirmada por el juez" in despues["c2"]["detalle"]


# --- ya con el fallo: se regenera con el mecanismo de #207 -------------------------------------------------------------------------


def terminado(caso, monkeypatch):
    modelo = esperando(caso, monkeypatch)
    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    return modelo


def fallo_docx(caso):
    return next(salidas.principal(caso).glob("*FalloSegunda*.docx"))


def test_confirmar_con_el_fallo_hecho_regenera_el_fallo_su_vista_el_informe_y_la_decision_no_cambia(caso, monkeypatch):
    modelo = terminado(caso, monkeypatch)
    llamadas = modelo.total
    ruta = fallo_docx(caso)
    assert any("citas de jurisprudencia (hay 1 cita verificada y 0 por verificar y 1 con pasaje por confirmar" in m for m in expediente._faltas_en(ruta))
    decision = (caso / "decision.json").read_bytes()
    antes = hashlib.sha256(ruta.read_bytes()).hexdigest()

    r = api.confirmar_cita(caso, "c2", sha(caso), True)

    assert r["confirmada"] is True and r["faltan"] == 0 and modelo.total == llamadas
    ruta = fallo_docx(caso)
    assert hashlib.sha256(ruta.read_bytes()).hexdigest() != antes
    assert not [m for m in expediente._faltas_en(ruta) if "citas de jurisprudencia" in m]
    assert (caso / "decision.json").read_bytes() == decision and api.estado(caso)["estado"] == "terminado"
    datos = json.loads((ruta.parent / vista.ARCHIVOS["fallo"]).read_text(encoding="utf-8"))
    c2 = next(c for c in datos["citas"] if c["id"] == "c2")
    assert (c2["estado"], c2["confirmada"]) == ("verificada", True) and "confirmable" not in c2
    assert citas_del_caso(caso)["c2"].resolucion == "confirmada"


def test_quitar_la_confirmacion_con_el_fallo_hecho_vuelve_a_poner_el_marcador(caso, monkeypatch):
    terminado(caso, monkeypatch)
    api.confirmar_cita(caso, "c2", sha(caso), True)
    api.confirmar_cita(caso, "c2", None, False)
    assert any("1 con pasaje por confirmar" in m for m in expediente._faltas_en(fallo_docx(caso)))
    assert citas_del_caso(caso)["c2"].resolucion == "sistema_a_revisar" and not (caso / confirmacion_citas.ARCHIVO).exists()


def test_si_no_se_puede_regenerar_el_fallo_la_confirmacion_no_queda_ni_en_el_archivo_ni_en_el_estado(caso, monkeypatch):
    terminado(caso, monkeypatch)
    antes = hashlib.sha256(fallo_docx(caso).read_bytes()).hexdigest()

    def falla(*a, **k):
        raise RuntimeError("disco lleno")

    monkeypatch.setattr(graph, "nodo_ensamblar", falla)
    with pytest.raises(confirmacion_citas.ErrorConfirmacion) as e:
        api.confirmar_cita(caso, "c2", sha(caso), True)
    assert e.value.estado == 500 and "No se pudo regenerar el fallo" in str(e.value)
    assert not (caso / confirmacion_citas.ARCHIVO).exists()
    assert citas_del_caso(caso)["c2"].resolucion == "sistema_a_revisar"
    assert hashlib.sha256(fallo_docx(caso).read_bytes()).hexdigest() == antes and api.estado(caso)["estado"] == "terminado"


# --- una cita regenerada solo queda confirmada si es el mismo pasaje para la misma regla -------------------------------------------


def cita(**campos) -> CitaVerificada:
    base = dict(
        id="c2", sentencia_original="SU-712/13", sentencia_norm="SU-712/13", texto_citado="Un pasaje literal de la sentencia.",
        regla="La regla del modelo.", estado="alerta", resolucion="sistema_a_revisar",
    )
    return CitaVerificada(**{**base, **campos})


def test_aplicar_solo_confirma_el_mismo_pasaje_de_la_misma_sentencia_para_la_misma_regla(tmp_path):
    original = cita()
    confirmacion_citas.cambiar(tmp_path, original, True)
    distintas = [
        cita(texto_citado="Otro pasaje distinto de la misma sentencia."),
        cita(regla="Otra regla del modelo."),
        cita(sentencia_norm="T-200/22"),
        cita(estado="ok", resolucion="sistema"),
    ]
    mismas = [cita(), cita(texto_citado="  Un pasaje   LITERAL de la sentencia "), cita(id="c7")]
    assert confirmacion_citas.aplicar(distintas, tmp_path) == 0 and all(c.resolucion != "confirmada" for c in distintas)
    assert confirmacion_citas.aplicar(mismas, tmp_path) == 3
    assert all((c.estado, c.resolucion) == ("ok", "confirmada") for c in mismas)


def test_aplicar_usa_la_regla_evaluada_si_el_modelo_la_reescribio(tmp_path):
    confirmacion_citas.cambiar(tmp_path, cita(regla="La regla original.", regla_evaluada=""), True)
    reescrita = cita(regla="La regla reescrita a la medida.", regla_evaluada="La regla original.", copiado_del_sistema=True)
    assert confirmacion_citas.aplicar([reescrita], tmp_path) == 1


@pytest.mark.parametrize("contenido", ["{no es json", '{"confirmadas": 3}', '{"confirmadas": ["x", 4]}', "[]"])
def test_un_archivo_de_confirmaciones_ilegible_no_confirma_nada(tmp_path, contenido):
    (tmp_path / confirmacion_citas.ARCHIVO).write_text(contenido, encoding="utf-8")
    c = cita()
    assert confirmacion_citas.aplicar([c], tmp_path) == 0 and c.resolucion == "sistema_a_revisar"


def test_al_volver_a_verificar_las_citas_la_confirmacion_guardada_se_reaplica_y_queda_en_la_linea_del_cierre(caso, monkeypatch, caplog):
    import logging

    esperando(caso, monkeypatch)
    api.confirmar_cita(caso, "c2", sha(caso), True)
    cfg_caso = api.cfgmod.cargar(caso)
    with api._grafo(caso, cfg_caso) as (g, hilo):
        valores = {**g.get_state(hilo).values, "caso_dir": str(caso), "citas": [], "intentos": {"consideraciones": 1}}
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="tutela2"):
        cambios = graph.nodo_verificar_consideraciones(valores, cfg_caso)
    por_id = {c["id"]: c for c in cambios["citas"]}
    assert (por_id["c2"]["estado"], por_id["c2"]["resolucion"]) == ("ok", "confirmada") and cambios["errores"] == []
    (cierre,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("consideraciones: 1 intento;")]
    assert "2 verificadas (1 con el pasaje elegido por el sistema; 1 confirmadas por el juez)" in cierre


# --- la ruta -------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def cliente_http(caso, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    return TestClient(server.app, base_url="http://127.0.0.1")


def test_la_ruta_confirma_y_quita_con_el_cuerpo_y_las_respuestas_esperadas(caso, monkeypatch, cliente_http):
    esperando(caso, monkeypatch)
    url = f"/api/casos/{caso.name}/citas/c2/confirmacion"
    r = cliente_http.put(url, json={"pasaje_sha256": sha(caso)})
    assert r.status_code == 200 and r.json() == {"id": "c2", "confirmada": True, "verificadas": 2, "faltan": 0}
    r = cliente_http.delete(url)
    assert r.status_code == 200 and r.json() == {"id": "c2", "confirmada": False, "verificadas": 1, "faltan": 1}
    assert cliente_http.put(url, json={"pasaje_sha256": "0" * 64}).status_code == 409
    assert cliente_http.put(f"/api/casos/{caso.name}/citas/c1/confirmacion", json={}).status_code == 409
    assert cliente_http.put(f"/api/casos/{caso.name}/citas/c9/confirmacion", json={}).status_code == 404
    assert cliente_http.put("/api/casos/no-existe/citas/c2/confirmacion", json={}).status_code == 404


def test_la_ruta_no_confirma_con_una_redaccion_en_curso(caso, monkeypatch, cliente_http):
    esperando(caso, monkeypatch)
    monkeypatch.setitem(server.JOBS, "j-1", {"caso": caso.name, "estado": "corriendo"})
    try:
        r = cliente_http.put(f"/api/casos/{caso.name}/citas/c2/confirmacion", json={"pasaje_sha256": sha(caso)})
    finally:
        server.JOBS.pop("j-1", None)
    assert r.status_code == 409 and "redacción en curso" in r.json()["detail"]
    assert not (caso / confirmacion_citas.ARCHIVO).exists()


def test_la_ruta_responde_500_en_espanol_si_algo_inesperado_falla(caso, monkeypatch, cliente_http):
    esperando(caso, monkeypatch)

    def falla(*a, **k):
        raise OSError("fallo del disco")

    monkeypatch.setattr(api, "confirmar_cita", falla)
    r = cliente_http.put(f"/api/casos/{caso.name}/citas/c2/confirmacion", json={})
    assert r.status_code == 500 and "No se pudo guardar la confirmación" in r.json()["detail"] and "disco" not in r.json()["detail"]
