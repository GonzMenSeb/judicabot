from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from test_ediciones_api import montar_caso, simular_job
from test_graph import DECISION
from tutela2 import api, correcciones, llm, rutas_vista, server
from tutela2.llm import ErrorLLM

PROHIBIDOS = ("estado:", "pestaña Ejecutar", "Continuar ejecución", "use continuar", "tutela2 continuar")


@pytest.fixture
def caso(tmp_path, monkeypatch):
    return montar_caso(tmp_path, monkeypatch)[0]


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.delenv("JUDICABOT_PASSWORD", raising=False)
    server.JOBS.clear()
    rutas_vista._cache.clear()
    yield TestClient(server.app, base_url="http://127.0.0.1")
    server.JOBS.clear()


def run(http, caso, cuerpo: dict):
    return http.post(f"/api/casos/{caso.name}/run", json=cuerpo)


def version(caso) -> dict:
    return {k: api.estado(caso)["payload"][k] for k in ("previo_sha256", "punto_decision")}


def terminar(caso) -> None:
    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]


def interrumpir_decision(caso, monkeypatch) -> None:
    class SinRespuesta(llm.FakeClient):
        def estructurado(self, nodo, *_):
            raise ErrorLLM(f"Fallo sintético en {nodo}.")

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: SinRespuesta())
    assert not api.decidir(caso, DECISION)["ok"]
    assert api.estado(caso)["estado"] == "error"


def sin_trabajo_nuevo(http, caso) -> None:
    assert server.JOBS == {}
    assert http.get(f"/api/casos/{caso.name}/estado").json()["job_activo"] is None


def test_iniciar_sobre_un_caso_ya_iniciado_no_crea_un_trabajo_que_falla(http, caso, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: pytest.fail("No debe preparar la IA con el caso ya iniciado"))
    r = run(http, caso, {"cmd": "iniciar"})
    assert r.status_code == 409
    detalle = r.json()["detail"]
    assert detalle["codigo"] == "caso_cambiado" and detalle["estado"] == "esperando_decision"
    assert detalle["mensaje"].startswith("El caso ya cambió: la redacción ya se inició y terminó")
    assert not any(p in detalle["mensaje"] for p in PROHIBIDOS)
    sin_trabajo_nuevo(http, caso)


@pytest.mark.parametrize("descartar", [False, True])
def test_iniciar_dice_si_el_fallo_ya_esta_generado(http, caso, descartar):
    terminar(caso)
    r = run(http, caso, {"cmd": "iniciar", "descartar": descartar})
    assert r.status_code == 409
    detalle = r.json()["detail"]
    assert detalle["codigo"] == "caso_cambiado" and detalle["estado"] == "terminado"
    assert "el fallo ya está generado" in detalle["mensaje"]
    sin_trabajo_nuevo(http, caso)


def test_decidir_con_la_version_de_la_pantalla_sobre_un_fallo_ya_generado_dice_que_la_decision_ya_se_envio(http, caso):
    enviada = {**DECISION, **version(caso)}
    terminar(caso)
    decision_guardada = (caso / "decision.json").read_bytes()
    r = run(http, caso, {"cmd": "decidir", "decision": enviada})
    assert r.status_code == 409
    detalle = r.json()["detail"]
    assert detalle["codigo"] == "caso_cambiado" and detalle["estado"] == "terminado"
    assert detalle["mensaje"] == "El caso ya cambió: la decisión ya fue enviada y el fallo ya está generado. La suya no se aplicó."
    assert (caso / "decision.json").read_bytes() == decision_guardada
    sin_trabajo_nuevo(http, caso)


def test_decidir_con_la_decision_ya_guardada_pero_el_fallo_a_medias_manda_a_continuar_desde_proceso(http, caso, monkeypatch):
    enviada = {**DECISION, **version(caso)}
    interrumpir_decision(caso, monkeypatch)
    r = run(http, caso, {"cmd": "decidir", "decision": enviada})
    assert r.status_code == 409
    detalle = r.json()["detail"]
    assert detalle["codigo"] == "caso_cambiado" and detalle["estado"] == "error"
    assert detalle["mensaje"] == (
        "El caso ya cambió: la decisión ya fue enviada y la generación del fallo quedó a medias. "
        "La suya no se aplicó; continúela desde Proceso con «Continuar»."
    )
    assert not any(p in detalle["mensaje"] for p in PROHIBIDOS)
    sin_trabajo_nuevo(http, caso)


def test_decidir_sin_version_tampoco_termina_como_un_trabajo_fallido(http, caso):
    terminar(caso)
    r = run(http, caso, {"cmd": "decidir", "decision": DECISION})
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "caso_cambiado"
    sin_trabajo_nuevo(http, caso)


def test_decidir_con_otro_borrador_sigue_siendo_borrador_cambiado(http, caso):
    r = run(http, caso, {"cmd": "decidir", "decision": {**DECISION, "previo_sha256": "0" * 64}})
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "borrador_cambiado"


def test_decidir_tras_una_correccion_fallida_pide_continuar_o_descartarla(caso, monkeypatch):
    class SinRespuesta(llm.FakeClient):
        def estructurado(self, nodo, *_):
            raise ErrorLLM(f"Fallo sintético en {nodo}.")

    correccion = {"accion": "rehacer_consideraciones", "instruccion": "Aclare la inmediatez.", **version(caso)}
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: SinRespuesta())
    assert not api.decidir(caso, correccion)["ok"]
    cambio = api.cambio_del_caso(caso, "decidir")
    assert cambio["estado"] == "error"
    assert cambio["mensaje"] == (
        "El caso ya cambió: una corrección del borrador se pidió y no se pudo aplicar, así que todavía no hay una decisión que enviar. "
        "Continúe o descarte la corrección desde Proceso."
    )


def test_rehacer_el_caso_concreto_de_un_caso_que_ya_no_tiene_fallo(http, caso):
    r = run(http, caso, {"cmd": "rehacer_caso"})
    assert r.status_code == 409
    detalle = r.json()["detail"]
    assert detalle["codigo"] == "caso_cambiado" and detalle["estado"] == "esperando_decision"
    assert detalle["mensaje"] == "El caso ya cambió: solo se puede rehacer el caso concreto de un fallo ya generado, y este caso ya no lo tiene."
    sin_trabajo_nuevo(http, caso)


def test_regenerar_el_fallo_de_un_caso_que_ya_no_lo_tiene(http, caso):
    r = run(http, caso, {"cmd": "regenerar_fallo"})
    assert r.status_code == 409
    detalle = r.json()["detail"]
    assert detalle["codigo"] == "caso_cambiado" and detalle["estado"] == "esperando_decision"
    assert detalle["mensaje"] == "El caso ya cambió: solo se puede regenerar el fallo de un caso que ya lo tiene, y este caso ya no lo tiene."
    assert api.regenerar_fallo(caso)["error"] == detalle["mensaje"]
    sin_trabajo_nuevo(http, caso)
    terminar(caso)
    assert api.cambio_del_caso(caso, "regenerar_fallo") is None
    r = run(http, caso, {"cmd": "regenerar_fallo"})
    assert r.status_code == 200


def test_lo_que_si_procede_sigue_creando_el_trabajo(http, caso):
    r = run(http, caso, {"cmd": "decidir", "decision": {**DECISION, **version(caso)}})
    assert r.status_code == 200
    job = r.json()["job_id"]
    for _ in range(200):
        if http.get(f"/api/jobs/{job}").json()["estado"] != "corriendo":
            break
    assert http.get(f"/api/jobs/{job}").json()["estado"] == "terminado"
    assert api.estado(caso)["estado"] == "terminado"


def test_una_ejecucion_en_curso_sigue_ganando_a_un_caso_cambiado(http, caso):
    terminar(caso)
    simular_job(caso.name)
    r = run(http, caso, {"cmd": "iniciar"})
    assert r.status_code == 409 and r.json()["detail"] == "Ya hay una ejecución en curso para este caso."


def test_la_api_directa_usa_los_mismos_textos_sin_terminos_internos(caso):
    antes = [api.iniciar(caso)["error"], api.rehacer_caso_concreto(caso)["error"]]
    terminar(caso)
    despues = [api.iniciar(caso)["error"], api.decidir(caso, DECISION)["error"]]
    assert "ya se inició" in antes[0] and "ya se inició" in despues[0]
    assert despues[1].endswith("La suya no se aplicó.")
    for m in antes + despues:
        assert m.startswith("El caso ya cambió: ") and not any(p in m for p in PROHIBIDOS)


def test_decidir_en_un_caso_sin_iniciar_no_habla_de_estado_interno(tmp_path, monkeypatch):
    carpeta = tmp_path / "casos" / "vacio"
    carpeta.mkdir(parents=True)
    r = api.decidir(carpeta, DECISION)
    assert r["error"] == "El caso ya cambió: todavía no se ha iniciado la redacción, así que no hay una decisión que enviar."
    assert api.cambio_del_caso(carpeta, "continuar") is None
    assert api.cambio_del_caso(carpeta, "decidir") is None


def test_borrador_regenerar_vuelve_a_escribir_la_vista_sin_llamar_al_modelo(http, caso, monkeypatch):
    previo = caso / "salidas/trabajo/previo.docx"
    vista = caso / "salidas/trabajo/previo.vista.json"
    huella = correcciones.huella(previo)
    original = json.loads(vista.read_text(encoding="utf-8"))
    vista.unlink()
    url = f"/api/casos/{caso.name}"
    assert http.get(f"{url}/vista/borrador").status_code == 404
    assert api.estado(caso)["estado"] == "esperando_decision"
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: pytest.fail("Regenerar la vista no debe llamar al modelo"))

    r = http.post(f"{url}/vista/borrador/regenerar")
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    assert r.json() == original and r.json()["sha256"] == huella
    assert correcciones.huella(previo) == huella
    assert http.get(f"{url}/vista/borrador").json() == original
    assert api.estado(caso)["payload"]["previo_sha256"] == huella


def test_borrador_regenerar_repara_una_vista_danada(http, caso):
    vista = caso / "salidas/trabajo/previo.vista.json"
    original = vista.read_bytes()
    vista.write_bytes(original[:200])
    url = f"/api/casos/{caso.name}"
    assert http.get(f"{url}/vista/borrador").status_code == 404
    assert http.post(f"{url}/vista/borrador/regenerar").status_code == 200
    assert http.get(f"{url}/vista/borrador").status_code == 200


def test_borrador_regenerar_se_niega_con_una_ejecucion_en_curso(http, caso):
    (caso / "salidas/trabajo/previo.vista.json").unlink()
    simular_job(caso.name)
    r = http.post(f"/api/casos/{caso.name}/vista/borrador/regenerar")
    assert r.status_code == 409 and r.json()["detail"] == "Hay una redacción en curso para este caso: espere a que termine."
    assert not (caso / "salidas/trabajo/previo.vista.json").exists()


def test_borrador_regenerar_solo_mientras_el_caso_espera_la_decision(http, caso):
    terminar(caso)
    r = http.post(f"/api/casos/{caso.name}/vista/borrador/regenerar")
    assert r.status_code == 409
    assert r.json()["detail"] == "La vista previa del borrador solo se puede volver a generar mientras el caso espera su decisión."
    assert http.post("/api/casos/no-existe/vista/borrador/regenerar").status_code == 404


def test_borrador_regenerar_dice_la_verdad_si_la_vista_no_se_pudo_escribir(http, caso, monkeypatch):
    vista = caso / "salidas/trabajo/previo.vista.json"
    vista.unlink()
    from tutela2 import vista as modulo

    def roto(*_a, **_k):
        raise OSError("disco lleno")

    monkeypatch.setattr(modulo, "guardar", roto)
    r = http.post(f"/api/casos/{caso.name}/vista/borrador/regenerar")
    assert r.status_code == 500 and r.json()["detail"] == rutas_vista.NO_REGENERADA
    assert not vista.exists()
