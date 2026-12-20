from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import zipfile
from datetime import datetime
from io import BytesIO

import pytest
from docx import Document
from fastapi.testclient import TestClient
from langgraph.types import Command
from test_contexto_documentos import piezas_largas
from test_graph import AUTO, DECISION, FALLO_DOCX, Verificador, _doc, ingesta_sintetica

from tutela2 import (
    api,
    cli,
    correcciones,
    decision_vista,
    descarte,
    ediciones,
    fallos,
    graph,
    ingest,
    llm,
    registro_apoderados,
    render,
    resumen_caso,
    server,
    termino,
)
from tutela2 import citas as citas_real
from tutela2 import config as cfgmod
from tutela2.config import Config, JevConfig, LLMConfig
from tutela2.jev import FakeJev
from tutela2.letras import fecha_larga
from tutela2.llm import ErrorLLM
from tutela2.models import Identificacion, Ingesta


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


@pytest.fixture
def caso(tmp_path, monkeypatch):
    carpeta = tmp_path / "caso-api"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    real = ingest.reaplicar
    monkeypatch.setattr(ingest, "reaplicar", lambda ing, roles: real(ing, roles).model_copy(update={"metadatos": ing.metadatos}))
    return carpeta


def test_flujo_nuevo_revisar_iniciar_decidir(caso):
    r = api.nuevo(caso)
    assert r["ok"] and r["estado"] == "revision"
    resumen = r["resumen"]
    doc = next(d for d in resumen["documentos"] if d["doc_id"] == "1a-003")
    assert doc["rol"] == "contestacion" and doc["rol_origen"] == "contenido"
    assert set(doc) == {
        "doc_id", "ruta", "nombre", "rol", "rol_origen", "evidencia", "paginas", "paginas_sin_texto", "ruido", "ajeno",
        "revisar", "jev_rol", "jev_confianza", "jev_umbral", "motivo_ilegible", "rol_si_es_del_caso", "motivo_pertenencia",
    }
    assert doc["ajeno"] is False and doc["revisar"] is False and resumen["docs_revisar"] == []
    assert doc["jev_rol"] is None and doc["jev_confianza"] is None and doc["jev_umbral"] is None
    assert resumen["auto"]["accionante"] == "Marta Ejemplo" and resumen["auto"]["fecha"] == "2026-10-06"
    assert "esperados_faltantes" in resumen and "alertas" in resumen and resumen["metadatos"]["accionante"] == "Marta Ejemplo"

    r = api.revisar(caso, {"1a-003": "anexo"}, {"fecha": "2026-10-07", "accionada": "Otra Entidad"})
    assert r["ok"] and r["estado"] == "revision", r["error"]
    doc = next(d for d in r["resumen"]["documentos"] if d["doc_id"] == "1a-003")
    assert doc["rol"] == "anexo" and doc["rol_origen"] == "usuario"
    assert r["resumen"]["auto"]["fecha"] == "2026-10-07" and r["resumen"]["auto"]["accionada"] == "Otra Entidad"
    assert json.loads((caso / "auto.json").read_text(encoding="utf-8"))["fecha"] == "2026-10-07"
    assert Ingesta.model_validate_json((caso / "caso.json").read_text(encoding="utf-8")).documentos[2].rol == "anexo"
    assert r["salidas"] == [AUTO]

    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert FALLO_DOCX in r["salidas"] and "trabajo/previo.docx" in r["salidas"]

    r = api.revisar(caso, {"1a-003": "contestacion"}, None)
    assert not r["ok"] and r["error"]
    assert api.iniciar(caso)["ok"] is False


def _iniciar_con_borrador(caso):
    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    return r["resumen"]


def _version_de(estado):
    return {k: estado["payload"][k] for k in ("previo_sha256", "punto_decision")}


def test_decision_obsoleta_no_crea_job_ni_cambia_la_auditoria(caso, monkeypatch):
    assert api.nuevo(caso)["ok"]
    inicial = api.iniciar(caso)
    version1 = _version_de(inicial)
    cfg = cfgmod.cargar(caso).model_copy(update={"max_bloques_tematicos": 1})
    (caso / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    correccion = {"accion": "rehacer_consideraciones", "instruccion": "Combine los bloques en la sección V."}
    nueva = api.decidir(caso, {**correccion, **version1})
    assert nueva["ok"] and nueva["estado"] == "esperando_decision"
    version2 = _version_de(nueva)
    assert version2["previo_sha256"] != version1["previo_sha256"]
    assert nueva["resumen"]["decision"]["previo_sha256"] == version1["previo_sha256"]
    previo = caso / "salidas/trabajo/previo.docx"
    assert version2["previo_sha256"] == correcciones.huella(previo)

    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    monkeypatch.setattr(server, "JOBS", {})
    http = TestClient(server.app, base_url="http://127.0.0.1")
    url = f"/api/casos/{caso.name}"
    archivos = (caso / "hilo.sqlite", caso / "decision.json", previo)
    antes = [archivo.read_bytes() for archivo in archivos]
    cliente = llm.FakeClient()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: pytest.fail("No debe preparar la IA al rechazar una versión"))
    for enviada in ({**DECISION, **version1}, {**correccion, "previo_sha256": version1["previo_sha256"]}, {**DECISION, "punto_decision": version2["punto_decision"]}):
        respuesta = http.post(f"{url}/run", json={"cmd": "decidir", "decision": enviada})
        assert respuesta.status_code == 409
        assert respuesta.json()["detail"]["codigo"] == "borrador_cambiado"
        assert api.decidir(caso, enviada)["error"] == api.BORRADOR_CAMBIADO
    assert server.JOBS == {}
    assert [archivo.read_bytes() for archivo in archivos] == antes
    assert api.estado(caso)["resumen"]["decision"] == nueva["resumen"]["decision"]
    assert not (caso / "salidas" / FALLO_DOCX).exists()

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    fin = api.decidir(caso, {**DECISION, **version2})
    assert fin["ok"] and fin["estado"] == "terminado"
    assert [nodo for nodo, _ in cliente.llamadas] == ["caso_concreto"]
    assert fin["resumen"]["decision"]["previo_sha256"] == version2["previo_sha256"]
    assert fin["resumen"]["decision"]["previo_verificado"] is True
    guardada = json.loads((caso / "decision.json").read_text(encoding="utf-8"))
    assert guardada["previo_sha256"] == version2["previo_sha256"] and "punto_decision" not in guardada
    informe = Document(caso / "salidas/trabajo/declaracion_ia.docx")
    assert ["Borrador previo (sha256)", version2["previo_sha256"]] in [
        [celda.text for celda in fila.cells] for tabla in informe.tables for fila in tabla.rows
    ]


def test_decidir_rechaza_version_si_falta_el_docx(caso, monkeypatch):
    assert api.nuevo(caso)["ok"]
    version = _version_de(api.iniciar(caso))
    (caso / "salidas/trabajo/previo.docx").unlink()
    assert api.estado(caso)["payload"]["previo_sha256"] is None
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: pytest.fail("No debe preparar la IA sin el borrador"))
    assert api.decidir(caso, {**DECISION, **version})["error"] == api.BORRADOR_CAMBIADO
    assert not (caso / "decision.json").exists()


def test_cli_conserva_contrato_sin_version_y_distingue_la_auditoria(caso, capsys):
    assert api.nuevo(caso)["ok"]
    version = _version_de(api.iniciar(caso))
    archivo = caso / "entrada.json"
    argv = ["decidir", "--caso", str(caso), "--decision", str(archivo)]
    archivo.write_text(json.dumps({**DECISION, "previo_sha256": "0" * 64}), encoding="utf-8")
    assert cli.main(argv) == 1
    assert json.loads(capsys.readouterr().out)["error"] == api.BORRADOR_CAMBIADO
    assert not (caso / "decision.json").exists()
    archivo.write_text(json.dumps({**DECISION, "previo_verificado": True}), encoding="utf-8")
    assert cli.main(argv) == 0
    decision = json.loads(capsys.readouterr().out)["resumen"]["decision"]
    assert decision["previo_sha256"] == version["previo_sha256"]
    assert decision["previo_verificado"] is False
    informe = Document(caso / "salidas/trabajo/declaracion_ia.docx")
    assert ["Borrador previo (sha256)", f"{version['previo_sha256']} (versión no comprobada)"] in [
        [celda.text for celda in fila.cells] for tabla in informe.tables for fila in tabla.rows
    ]


@pytest.mark.parametrize("copiar_y_renombrar", [False, True])
def test_decidir_caso_restaurado_conserva_el_borrador_y_publica_el_fallo(caso, tmp_path, monkeypatch, copiar_y_renombrar):
    acta = caso / "insumos/2a/001ActaRepartoSegunda.pdf"
    acta.parent.mkdir()
    acta.write_bytes(b"Acta sintetica")
    assert api.nuevo(caso)["ok"]
    assert api.revisar(caso, {"1a-003": "anexo"}, {"firmante": "Firmante de prueba"})["ok"]
    antes = _iniciar_con_borrador(caso)
    pieza = "apertura.antecedentes_hechos"
    original = api.ediciones(caso)["piezas"][pieza]["parrafos"][0]
    marca = "Esta frase se corrigió a mano antes del traslado."
    api.editar_pieza(caso, pieza, 0, original, f"{original} {marca}")
    guardados = {
        p: (caso / p).read_bytes()
        for p in ("caso.json", "auto.json", ediciones.ARCHIVO, "salidas/trabajo/previo.docx", str(acta.relative_to(caso)))
    }
    base = tmp_path / "restaurados"
    base.mkdir()
    restaurado = base / ("con-nuevo-nombre" if copiar_y_renombrar else caso.name)
    if copiar_y_renombrar:
        shutil.copytree(caso, restaurado)
    else:
        caso.rename(restaurado)

    monkeypatch.setenv("CASOS_DIR", str(base))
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
    url = f"/api/casos/{restaurado.name}"
    estado = http.get(f"{url}/estado").json()
    assert estado["estado"] == "esperando_decision"
    assert _version_de(estado)["previo_sha256"] == correcciones.huella(restaurado / "salidas/trabajo/previo.docx")
    assert estado["resumen"]["bitacora"] == antes["bitacora"]
    assert estado["resumen"]["citas"] == antes["citas"]
    hilo = restaurado / "hilo.sqlite"
    checkpoint = hilo.read_bytes()
    assert not api.revisar(restaurado)["ok"]
    assert not api.iniciar(restaurado)["ok"]
    assert hilo.read_bytes() == checkpoint
    assert all((restaurado / p).read_bytes() == contenido for p, contenido in guardados.items())

    r = http.post(f"{url}/run", json={"cmd": "decidir", "decision": {**DECISION, **_version_de(estado)}})
    assert r.status_code == 200, r.text
    assert fin.wait(timeout=10)
    trabajo = http.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert trabajo["estado"] == "terminado", trabajo["error"]
    respuesta = http.get(f"{url}/estado").json()
    assert respuesta["estado"] == "terminado" and respuesta["error"] is None
    assert respuesta["resumen"]["decision"]["previo_verificado"] is True
    assert respuesta["resumen"]["bitacora"][: len(antes["bitacora"])] == antes["bitacora"]
    assert respuesta["resumen"]["citas"] == antes["citas"]
    esperados = {
        FALLO_DOCX, "por_radicar/OficioRemiteCorteConstitucional.docx", "borradores_correo/NotificacionFalloPartes.docx",
        "trabajo/informe_verificacion.docx", "trabajo/declaracion_ia.docx", "trabajo/previo.docx",
    }
    assert esperados <= set(respuesta["salidas"])
    assert all((restaurado / "salidas" / p).is_file() for p in esperados)
    assert all((restaurado / p).read_bytes() == contenido for p, contenido in guardados.items())
    fallo = Document(restaurado / "salidas" / FALLO_DOCX)
    assert marca in "\n".join(p.text for p in fallo.paragraphs)
    auto = Document(restaurado / "salidas" / AUTO)
    assert "FIRMANTE DE PRUEBA" in "\n".join(p.text for p in auto.paragraphs)
    assert http.get(f"{url}/vista/fallo").status_code == 200
    descarga = http.get(f"{url}/zip")
    assert descarga.status_code == 200
    with zipfile.ZipFile(BytesIO(descarga.content)) as archivo:
        assert esperados <= set(archivo.namelist())
    resumen = next(c for c in http.get("/api/casos").json() if c["id"] == restaurado.name)
    assert (resumen["estado"], resumen["siguiente_paso"]) == ("terminado", "Ver el fallo")
    if copiar_y_renombrar:
        assert (caso / "hilo.sqlite").read_bytes() == checkpoint
        assert not (caso / "decision.json").exists() and not (caso / "salidas" / FALLO_DOCX).exists()
    else:
        assert not caso.exists()


def test_continuar_caso_movido_registra_el_fallo_local_y_no_repite_el_borrador(caso, tmp_path, monkeypatch):
    assert api.nuevo(caso)["ok"]
    antes = _iniciar_con_borrador(caso)
    base = tmp_path / "otra-raiz"
    base.mkdir()
    actual = caso.rename(base / caso.name)

    class FallaCaso(llm.FakeClient):
        def estructurado(self, nodo, *_):
            assert nodo == "caso_concreto"
            raise ErrorLLM("Fallo sintético del caso concreto.")

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: FallaCaso())
    respuesta = api.decidir(actual, DECISION)
    assert not respuesta["ok"] and respuesta["estado"] == "error"
    assert [f["nodo"] for f in fallos.leer(actual)] == ["caso_concreto"]
    decision = (actual / "decision.json").read_bytes()
    assert not caso.exists()
    cliente = llm.FakeClient()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    respuesta = api.continuar(actual)
    assert respuesta["ok"] and respuesta["estado"] == "terminado", respuesta["error"]
    assert set(nodo for nodo, _ in cliente.llamadas) == {"caso_concreto"}
    assert respuesta["resumen"]["bitacora"][: len(antes["bitacora"])] == antes["bitacora"]
    assert (actual / "decision.json").read_bytes() == decision
    assert (actual / "salidas" / FALLO_DOCX).is_file() and not caso.exists()


def test_historial_ambiguo_no_se_reinicia_ni_pierde_las_ediciones(caso):
    assert api.nuevo(caso)["ok"] and api.iniciar(caso)["ok"]
    pieza = "apertura.antecedentes_hechos"
    original = api.ediciones(caso)["piezas"][pieza]["parrafos"][0]
    api.editar_pieza(caso, pieza, 0, original, f"{original} Corrección guardada.")
    with sqlite3.connect(caso / "hilo.sqlite") as con:
        con.execute("INSERT INTO checkpoints (thread_id, checkpoint_id) VALUES ('otro-hilo', '0')")
        hilos = con.execute("SELECT DISTINCT thread_id FROM checkpoints ORDER BY thread_id").fetchall()
    previo = caso / "salidas/trabajo/previo.docx"
    contenido = previo.read_bytes()
    capa = (caso / ediciones.ARCHIVO).read_bytes()
    for operacion in (api.estado, api.revisar, api.iniciar, api.continuar, lambda c: api.decidir(c, DECISION)):
        respuesta = operacion(caso)
        assert not respuesta["ok"] and respuesta["estado"] == "error"
        assert "identificar un único historial" in respuesta["error"]
    with sqlite3.connect(caso / "hilo.sqlite") as con:
        assert hilos == con.execute("SELECT DISTINCT thread_id FROM checkpoints ORDER BY thread_id").fetchall()
    assert previo.read_bytes() == contenido and not (caso / "decision.json").exists()
    assert (caso / ediciones.ARCHIVO).read_bytes() == capa


def test_no_termina_si_el_render_no_escribe_el_fallo(caso, monkeypatch):
    assert api.nuevo(caso)["ok"] and api.iniciar(caso)["ok"]
    with monkeypatch.context() as mp:
        mp.setattr(render, "render_fallo", lambda *args, **kwargs: None)
        respuesta = api.decidir(caso, DECISION)
    assert not respuesta["ok"] and respuesta["estado"] == "error"
    assert api.estado(caso)["estado"] == "error"
    assert not (caso / "salidas" / FALLO_DOCX).exists()
    assert api.continuar(caso)["estado"] == "terminado"


def test_no_anuncia_fallo_terminado_con_salidas_incompletas(caso):
    assert api.nuevo(caso)["ok"] and api.iniciar(caso)["ok"]
    assert api.decidir(caso, DECISION)["estado"] == "terminado"
    assert resumen_caso.leer(caso)["estado"] == "terminado"
    (caso / "salidas" / FALLO_DOCX).unlink()
    sin_fallo = resumen_caso.leer(caso)
    assert (sin_fallo["estado"], sin_fallo["siguiente_paso"]) == ("error", "Revisar el error")
    previo = (caso / "salidas/trabajo/previo.docx").read_bytes()
    decision = (caso / "decision.json").read_bytes()
    for respuesta in (api.estado(caso), api.continuar(caso)):
        assert not respuesta["ok"] and respuesta["estado"] == "error"
        assert "faltan archivos finales" in respuesta["error"]
    assert (caso / "salidas/trabajo/previo.docx").read_bytes() == previo
    assert (caso / "decision.json").read_bytes() == decision


def test_continuar_sin_checkpoint_no_da_por_buena_una_copia_incompleta(caso):
    assert api.nuevo(caso)["ok"]
    hilo = caso / "hilo.sqlite"
    hilo.touch()
    respuesta = api.continuar(caso)
    assert not respuesta["ok"] and "No hay un historial de redacción" in respuesta["error"]
    assert hilo.is_file()


@pytest.mark.parametrize("personalizado", [False, True])
def test_avisos_documentos_anticipan_exactamente_los_recortes_de_cada_fase(caso, monkeypatch, personalizado):
    ing = piezas_largas()
    for n, rol in enumerate(["memorial", "anexo", "otro"], 10):
        ing.documentos.append(_doc("1a", n, rol, f"{n:03}.pdf", [f"ZZPIEZA{n} " + "Hecho sintético. " * 5700]))
    monkeypatch.setattr(ingest, "ingerir", lambda *_: ing)
    llamadas = {}
    if personalizado:
        cfg = cfgmod.cargar(caso)
        cfg.prompts_override = {"apertura": "Redacta el borrador.", "caso_concreto": "Aplica la decisión judicial."}
        cfgmod.guardar(caso, cfg)

    class Captura(llm.FakeClient):
        def estructurado(self, nodo, system, user, schema, cfg):
            llamadas[nodo] = (system, llm.leer_secciones(user))
            return super().estructurado(nodo, system, user, schema, cfg)

    monkeypatch.setattr(llm, "cliente_para", lambda *_: Captura())
    preapertura = api.nuevo(caso)["resumen"]["avisos_contexto"]
    assert len(preapertura) == 2
    assert "sección III" in preapertura[0] and "reparos y las peticiones" in preapertura[1]
    assert api.estado(caso)["resumen"]["avisos_contexto"] == preapertura
    assert llamadas == {}

    invocado = api.iniciar(caso)
    assert invocado["estado"] == "esperando_decision", invocado.get("error")
    assert "caso_concreto" not in llamadas
    _, apertura = llamadas["apertura"]
    assert all(m in apertura["DOCUMENTOS"] for m in ("ZZCOLA005", "ZZJUEZ", "ZZREPARO3", "ZZPETICION", "ZZPIEZA12"))
    assert invocado["resumen"]["alertas"]["lectura_apertura"] == [
        v.replace("recibirá", "recibió").replace("quedará", "quedó") for v in preapertura
    ]

    (caso / "caso.json").write_text(ing.model_copy(update={"documentos": []}).model_dump_json(), encoding="utf-8")
    predecision = api.estado(caso)["resumen"]["avisos_contexto"]
    assert len(predecision) == 5
    assert "010.pdf" in predecision[2] and "recibirá solo una parte" in predecision[2]
    assert "011.pdf" in predecision[3] and "no recibirá ningún texto" in predecision[3]
    assert "012.pdf" in predecision[4] and "no recibirá ningún texto" in predecision[4]

    terminado = api.decidir(caso, DECISION)
    assert terminado["estado"] == "terminado", terminado.get("error")
    system, concreto = llamadas["caso_concreto"]
    assert system.startswith("Aplica la decisión judicial.") is personalizado
    assert "ni deduzcas que un hecho o una prueba no consta" in system
    assert all(m in concreto["DOCUMENTOS"] for m in ("ZZCOLA005", "ZZJUEZ", "ZZREPARO3", "ZZPETICION", "ZZPIEZA10"))
    assert all(m not in concreto["DOCUMENTOS"] for m in ("ZZPIEZA11", "ZZPIEZA12"))
    assert concreto["DOCUMENTOS OMITIDOS"] == "1a-011, 1a-012"
    assert terminado["resumen"]["alertas"]["documentos_caso"] == [
        v.replace("recibirá", "recibió").replace("quedará", "quedó") for v in predecision
    ]


@pytest.mark.parametrize("anterior,avisar", [("EPS A, IPS B", False), ("EPS EJEMPLO, SEDE NORTE", True)])
def test_accionada_guardada_antes_no_fusiona_partes_y_se_puede_confirmar(caso, monkeypatch, anterior, avisar):
    ing = ingesta_sintetica()
    ing.metadatos.accionadas = ["EPS A", "IPS B"]
    monkeypatch.setattr(ingest, "ingerir", lambda *_: ing)
    api.nuevo(caso)
    (caso / "auto.json").write_text(json.dumps({"accionada": anterior}), encoding="utf-8")

    resumen = api.estado(caso)["resumen"]
    assert resumen["metadatos"]["accionadas"] == ["EPS A", "IPS B"]
    assert resumen["auto"]["accionada"] == "EPS A; IPS B"
    assert any("El auto anterior guardó" in a for a in resumen["alertas"]) is avisar
    assert api.revisar(caso, auto={"firmante": "Ana Ejemplo"})["resumen"]["metadatos"]["accionadas"] == ["EPS A", "IPS B"]

    corregida = "EPS EJEMPLO, SEDE NORTE"
    assert api.revisar(caso, auto={"accionada": corregida})["ok"]
    resumen = api.iniciar(caso)["resumen"]
    assert resumen["metadatos"]["accionadas"] == [corregida]
    assert not any("El auto anterior guardó" in a for a in resumen["alertas"]["ingesta"])


def test_documento_para_revisar_se_expone_y_no_bloquea_iniciar(caso, monkeypatch):
    ing = ingesta_sintetica().model_copy(update={"docs_revisar": ["1a-003"]})
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ing, raising=False)
    r = api.nuevo(caso)
    assert r["ok"] and r["estado"] == "revision", r["error"]
    marcas = {d["doc_id"]: (d["ajeno"], d["revisar"]) for d in r["resumen"]["documentos"]}
    assert marcas["1a-003"] == (False, True)
    assert {k for k, v in marcas.items() if v[1]} == {"1a-003"}
    assert r["resumen"]["docs_revisar"] == ["1a-003"] and r["resumen"]["docs_ajenos"] == []
    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]


def test_documento_para_revisar_que_es_ruido_no_pide_confirmacion(caso, monkeypatch):
    ing = ingesta_sintetica()
    ing.docs_revisar = ["1a-003", "1a-004"]
    next(d for d in ing.documentos if d.doc_id == "1a-003").ruido = True
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ing, raising=False)
    r = api.nuevo(caso)
    assert r["ok"], r["error"]
    docs = {d["doc_id"]: d for d in r["resumen"]["documentos"]}
    assert (docs["1a-003"]["ruido"], docs["1a-003"]["revisar"]) == (True, False)
    assert (docs["1a-004"]["ruido"], docs["1a-004"]["revisar"]) == (False, True)
    assert r["resumen"]["docs_revisar"] == ["1a-004"]


def test_revisar_rechaza_documento_o_rol_invalido(caso):
    api.nuevo(caso)
    assert not api.revisar(caso, {"no-existe": "anexo"}, None)["ok"]
    assert not api.revisar(caso, {"1a-003": "inventado"}, None)["ok"]


def test_revisar_sin_ingesta(caso):
    r = api.revisar(caso, None, None)
    assert not r["ok"] and r["estado"] == "sin_iniciar"


def test_iniciar_incompleto_no_corre_el_grafo(caso, monkeypatch):
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(["impugnacion"]), raising=False)
    r = api.nuevo(caso)
    assert r["estado"] == "incompleto" and "trabajo/requerimiento.docx" in r["salidas"]
    r = api.iniciar(caso)
    assert not r["ok"] and r["estado"] == "incompleto"
    assert not (caso / "hilo.sqlite").exists()


def test_revisar_actualiza_el_requerimiento(caso, monkeypatch):
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(["impugnacion"]), raising=False)
    api.nuevo(caso)
    caso_json = caso / "caso.json"
    ing = Ingesta.model_validate_json(caso_json.read_text(encoding="utf-8"))
    ing.faltantes = []
    caso_json.write_text(ing.model_dump_json(), encoding="utf-8")
    r = api.revisar(caso, None, {"accionante": "Otra Persona"})
    assert r["estado"] == "revision" and "trabajo/requerimiento.docx" not in r["salidas"]


def test_decidir_antes_de_iniciar_no_bloquea_el_caso(caso):
    api.nuevo(caso)
    r = api.decidir(caso, DECISION)
    assert not r["ok"] and r["estado"] == "revision"
    assert not (caso / "hilo.sqlite").exists()
    assert api.iniciar(caso)["estado"] == "esperando_decision"


def test_hilo_vacio_no_impide_iniciar(caso):
    api.nuevo(caso)
    (caso / "hilo.sqlite").write_bytes(b"")
    assert api.revisar(caso, None, {"accionada": "X"})["ok"]
    (caso / "hilo.sqlite").write_bytes(b"")
    assert api.iniciar(caso)["estado"] == "esperando_decision"


def test_control_en_auto_se_limpia_y_conserva_el_002(caso):
    api.nuevo(caso)
    r = api.revisar(caso, None, {"accionante": "Ana\x0bPérez"})
    assert r["ok"] and r["salidas"] == [AUTO]
    assert "\x0b" not in (caso / "auto.json").read_text(encoding="utf-8")


def test_control_en_decision_no_rompe_el_ensamblado(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    d = {**DECISION, "eje": DECISION["eje"] + "\x0bfin"}
    r = api.decidir(caso, d)
    assert r["ok"] and r["estado"] == "terminado", r["error"]


def _parrafos_fallo(caso) -> list[str]:
    from docx import Document

    return [p.text for p in Document(str(caso / "salidas" / FALLO_DOCX)).paragraphs]


def test_la_decision_se_normaliza_antes_de_escribir_decision_json(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    d = {
        **DECISION,
        "eje": "▎ La entidad no acreditó\n▎ la autorización.",
        "ordenes": [{**DECISION["ordenes"][0], "conducta": "▎ autorice\n▎ el procedimiento ordenado"}],
        "numerales_libres": ["▎ CONFIRMAR   en lo demás.\n"],
        "por_reparo": [{"reparo_id": "R1", "disposicion": "ACOGE", "nota": "▎ la nota\n  del reparo"}],
        "decidido_por": "  Oficial\nMayor ",
    }
    original = json.loads(json.dumps(d))
    r = api.decidir(caso, d)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert d == original
    guardada = json.loads((caso / "decision.json").read_text(encoding="utf-8"))
    assert guardada["eje"] == "La entidad no acreditó la autorización."
    assert guardada["ordenes"][0]["conducta"] == "autorice el procedimiento ordenado"
    assert guardada["numerales_libres"] == ["CONFIRMAR en lo demás."]
    assert guardada["por_reparo"][0]["nota"] == "la nota del reparo"
    assert guardada["decidido_por"] == original["decidido_por"]
    assert set(guardada) == set(original)
    texto = "\n".join(_parrafos_fallo(caso))
    assert "▎" not in texto and "autorice el procedimiento ordenado." in texto


def test_improcedente_con_causal_y_advertir_sin_amparar_llega_al_fallo(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    d = {
        "accion": "decidir",
        "resultado": "REVOCAR",
        "sustitutiva": "IMPROCEDENTE",
        "causal": "COSA_JUZGADA",
        "eje": "Existe un trámite de tutela previo con identidad de partes, causa y objeto.",
        "ordenes": [
            {
                "verbo": "ADVERTIR",
                "destinatario": "la señora Marta Ejemplo",
                "conducta": "en caso de considerar incumplida la orden previa, deberá acudir ante el juzgado que la profirió",
            }
        ],
        "decidido_por": "Oficial Mayor",
    }
    r = api.decidir(caso, d)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    parrafos = _parrafos_fallo(caso)
    assert any(p.startswith("SEGUNDO: DECLARAR IMPROCEDENTE") and "cosa juzgada constitucional" in p for p in parrafos)
    assert (
        "TERCERO: ADVERTIR a la señora Marta Ejemplo que en caso de considerar incumplida la orden previa, "
        "deberá acudir ante el juzgado que la profirió."
    ) in parrafos
    from docx import Document

    celdas = [c.text for t in Document(str(caso / "salidas" / FALLO_DOCX)).tables for fila in t.rows for c in fila.cells]
    assert "REVOCA Y DECLARA IMPROCEDENTE POR COSA JUZGADA" in celdas


@pytest.fixture(
    params=[
        ("2026-12-31T23:59:59+00:00", "2026-12-31"),
        ("2027-01-01T00:30:00+00:00", "2026-12-31"),
        ("2027-01-01T04:59:59+00:00", "2026-12-31"),
        ("2027-01-01T05:00:00+00:00", "2027-01-01"),
    ],
    ids=lambda par: par[0],
)
def reloj_colombia(request, monkeypatch):
    instante, fecha = request.param

    class Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(instante).astimezone(tz)

    monkeypatch.setattr(termino, "datetime", Reloj)
    monkeypatch.setattr(graph, "datetime", Reloj)
    return instante, fecha


def test_fecha_del_requerimiento_en_colombia(caso, monkeypatch, reloj_colombia):
    from docx import Document

    _, fecha = reloj_colombia
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(["impugnacion"]))
    assert api.nuevo(caso)["estado"] == "incompleto"
    doc = Document(caso / "salidas/trabajo/requerimiento.docx")
    assert doc.paragraphs[0].text == f"Medellín, {fecha_larga(fecha)}"


def test_oficio_sin_fecha_fallo_usa_hoy(caso, reloj_colombia):
    from docx import Document

    instante, fecha = reloj_colombia
    api.nuevo(caso)
    assert api.iniciar(caso)["payload"]["fecha_hoy"] == fecha
    vista = decision_vista.decision_vista(DECISION, ingesta_sintetica().metadatos)
    assert vista["fecha_por_defecto"] is True and vista["fecha_fallo"] == fecha
    r = api.decidir(caso, {**DECISION, "fecha_fallo": None, "fecha_oficio": None})
    assert r["ok"], r["error"]
    assert r["resumen"]["decision"]["fecha"] == instante
    assert r["resumen"]["decision"]["fecha_fallo"] is None
    assert f"Medellín, {fecha_larga(fecha)}" in _parrafos_fallo(caso)
    oficio = Document(caso / "salidas/por_radicar/OficioRemiteCorteConstitucional.docx")
    texto = "\n".join(p.text for p in oficio.paragraphs)
    assert "FALTA" not in texto and f"Medellín, {fecha_larga(fecha)}" in texto


def test_nuevo_conserva_roles_y_auto(caso):
    api.nuevo(caso)
    api.revisar(caso, {"1a-003": "anexo"}, {"fecha": "2026-10-07"})
    r = api.nuevo(caso)
    assert r["ok"], r["error"]
    doc = next(d for d in r["resumen"]["documentos"] if d["doc_id"] == "1a-003")
    assert doc["rol"] == "anexo" and doc["rol_origen"] == "usuario"
    assert r["resumen"]["auto"]["fecha"] == "2026-10-07"
    assert json.loads((caso / "auto.json").read_text(encoding="utf-8"))["fecha"] == "2026-10-07"


def _terminado(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]


def _sin_hilo(caso):
    for sufijo in ("", "-wal", "-shm"):
        (caso / f"hilo.sqlite{sufijo}").unlink(missing_ok=True)


TRES = ["el borrador", "la decisión del juez", "el fallo con sus documentos"]


def test_nuevo_sobre_un_caso_terminado_se_niega_sin_descartar(caso):
    _terminado(caso)
    r = api.nuevo(caso)
    assert r["ok"] is False and r["estado"] == "terminado" and r["trabajo_previo"] == TRES
    assert "el borrador, la decisión del juez y el fallo con sus documentos" in r["error"]
    assert "--descartar" in r["error"] and "papelera" in r["error"]
    assert (caso / "hilo.sqlite").exists() and (caso / "decision.json").exists() and (caso / "salidas" / FALLO_DOCX).exists()
    assert not (caso.parent / ".papelera").exists()
    r = api.nuevo(caso, descartar=True)
    assert r["ok"] and r["estado"] == "revision"
    assert not (caso / "decision.json").exists() and not (caso / "hilo.sqlite").exists()
    assert r["salidas"] == [AUTO]


def test_nuevo_esperando_decision_conserva_el_borrador(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.nuevo(caso)
    assert r["ok"] is False and r["estado"] == "esperando_decision" and r["trabajo_previo"] == ["el borrador"]
    assert (caso / "salidas" / "trabajo" / "previo.docx").exists() and (caso / "hilo.sqlite").exists()


def test_nuevo_con_una_ingesta_fallida_no_descarta_el_trabajo(caso, monkeypatch):
    _terminado(caso)

    def falla(d, c):
        raise RuntimeError("no se pudo leer")

    monkeypatch.setattr(ingest, "ingerir", falla, raising=False)
    assert api.nuevo(caso, descartar=True)["ok"] is False
    assert (caso / "hilo.sqlite").exists() and (caso / "decision.json").exists()
    assert not (caso.parent / ".papelera").exists()


def test_sin_hilo_con_salidas_avisa_historial_perdido(caso):
    _terminado(caso)
    _sin_hilo(caso)
    r = api.estado(caso)
    assert r["estado"] == "revision" and r["historial_perdido"] is True and r["trabajo_previo"] == TRES


def test_hilo_vaciado_avisa_historial_perdido(caso):
    _terminado(caso)
    (caso / "hilo.sqlite").write_bytes(b"")
    r = api.estado(caso)
    assert r["estado"] == "revision" and r["historial_perdido"] is True and r["trabajo_previo"] == TRES


def test_un_caso_sano_no_avisa_historial_perdido(caso):
    assert "historial_perdido" not in api.estado(caso)
    api.nuevo(caso)
    assert "historial_perdido" not in api.estado(caso)
    api.iniciar(caso)
    assert "historial_perdido" not in api.estado(caso)
    api.decidir(caso, DECISION)
    assert "historial_perdido" not in api.estado(caso)


def test_iniciar_sin_historial_se_niega_y_con_descartar_rehace(caso):
    _terminado(caso)
    _sin_hilo(caso)
    r = api.iniciar(caso)
    assert r["ok"] is False and r["trabajo_previo"] == TRES and "cuyo historial se perdió" in r["error"]
    assert not (caso / "hilo.sqlite").exists() and (caso / "decision.json").exists()
    r = api.iniciar(caso, descartar=True)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    assert not (caso / "decision.json").exists() and not (caso / "salidas" / "por_radicar").exists()
    assert not (caso / "salidas" / FALLO_DOCX).exists()
    assert "historial_perdido" not in api.estado(caso)


def test_iniciar_con_hilo_vacio_no_pierde_la_decision_al_negarse(caso):
    _terminado(caso)
    (caso / "hilo.sqlite").write_bytes(b"")
    r = api.iniciar(caso)
    assert r["ok"] is False and "la decisión del juez" in r["error"]
    assert (caso / "decision.json").exists()


def test_revisar_sin_historial_se_niega(caso):
    _terminado(caso)
    _sin_hilo(caso)
    fallo = caso / "salidas" / FALLO_DOCX
    antes = fallo.read_bytes()
    vistas = sorted((caso / "salidas").rglob("*.vista.json"))
    assert any("Fallo" in v.name or "fallo" in v.name for v in vistas)
    auto = (caso / "auto.json").read_bytes() if (caso / "auto.json").exists() else None
    r = api.revisar(caso, None, {"accionada": "X"})
    assert r["ok"] is False and "cuyo historial se perdió" in r["error"]
    assert fallo.read_bytes() == antes and sorted((caso / "salidas").rglob("*.vista.json")) == vistas
    assert ((caso / "auto.json").read_bytes() if (caso / "auto.json").exists() else None) == auto


def test_iniciar_con_hilo_sano_no_se_confunde_con_historial_perdido(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.iniciar(caso)
    assert r["ok"] is False and "ya se inició" in r["error"] and "trabajo_previo" not in r


def test_hilo_danado_da_mensaje_en_espanol(caso):
    _terminado(caso)
    (caso / "hilo.sqlite").write_bytes(b"basura" * 100)
    r = api.estado(caso)
    assert r["estado"] == "error" and r["error"] == api.HILO_DANADO
    assert "file is not a database" not in r["error"]
    assert r["historial_perdido"] is True and r["trabajo_previo"] == TRES


def test_un_hilo_bloqueado_no_se_presenta_como_danado(caso):
    r = api._fallo(caso, sqlite3.OperationalError("database is locked"))
    assert r["error"] == "database is locked" and "historial_perdido" not in r


def test_nuevo_sobre_un_hilo_ilegible_se_niega_sin_descartar(caso):
    api.nuevo(caso)
    (caso / "hilo.sqlite").write_bytes(b"basura" * 100)
    r = api.nuevo(caso)
    assert r["ok"] is False and r["trabajo_previo"] == ["el avance de la redacción"]
    assert (caso / "hilo.sqlite").read_bytes() == b"basura" * 100
    assert api.nuevo(caso, descartar=True)["ok"]
    assert descarte.trabajo_previo(caso) == []


def test_error_sin_repr_de_excepcion(caso, monkeypatch):
    class Caido:
        def estructurado(self, *a, **k):
            raise ErrorLLM("No hay credenciales.")

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: Caido())
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.estado(caso)
    assert r["estado"] == "error" and "No hay credenciales." in r["error"]
    assert "ErrorLLM" not in r["error"] and "'No hay" not in r["error"]
    assert "en la apertura" in r["error"] and "en apertura" not in r["error"] and "«Continuar»" in r["error"]


def test_modelo_fuera_de_la_lista_permitida_no_arranca_el_grafo(caso, monkeypatch):
    monkeypatch.setenv("TUTELA2_MODELOS_PERMITIDOS", "claude-sonnet-5-5")
    api.nuevo(caso)
    cfgmod.guardar(caso, Config(llm=LLMConfig(modelo="claude-opus-5-5")))
    r = api.iniciar(caso)
    assert r["ok"] is False and r["estado"] == "error"
    assert "claude-opus-5-5" in r["error"] and "TUTELA2_MODELOS_PERMITIDOS" in r["error"]
    assert not (caso / "hilo.sqlite").exists()


class _Contador:
    def __init__(self):
        self.llamadas = 0

    def estructurado(self, *a, **k):
        self.llamadas += 1
        raise ErrorLLM("El modelo rechazó la solicitud.")


def test_fallo_del_cliente_deja_rastro(caso, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: _Contador())
    api.nuevo(caso)
    api.iniciar(caso)
    registros = fallos.leer(caso)
    assert len(registros) == 1
    r = registros[0]
    assert r["nodo"] == "apertura" and r["tipo_error"] == "ErrorLLM" and "rechazó" in r["error"]
    assert len(r["sha256_entrada"]) == 64 and r["prompt_id"] and r["modelo_pedido"] and r["fecha"]
    assert (caso / "fallos_ia.jsonl").read_text(encoding="utf-8").count("\n") == 1


def test_continuar_respeta_el_tope_y_forzar_reintenta(caso, monkeypatch):
    cliente = _Contador()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(caso)
    api.iniciar(caso)
    api.continuar(caso)
    assert api.estado(caso)["tope_intentos"] is False
    api.continuar(caso)
    assert cliente.llamadas == 3
    e = api.estado(caso)
    assert e["estado"] == "error" and e["tope_intentos"] is True
    assert "Reintentar de todos modos" in e["error"] and "la apertura" in e["error"]
    r = api.continuar(caso)
    assert cliente.llamadas == 3
    assert r["ok"] is False and r["tope_intentos"] is True
    assert "último motivo: " in r["error"] and "rechazó la respuesta" in r["error"] and "Reintentar de todos modos" in r["error"]
    assert "último error" not in r["error"] and "ErrorLLM" not in r["error"]
    assert "falló 3 veces seguidas en la apertura" in r["error"] and "Inteligencia artificial" in r["error"]
    r = api.continuar(caso, forzar=True)
    assert cliente.llamadas == 4
    assert len(fallos.leer(caso)) == 4


def test_cli_reanuda_una_correccion_atascada_sin_descartar_el_borrador(caso, monkeypatch, capsys):
    assert api.nuevo(caso)["ok"]
    inicial = api.iniciar(caso)
    assert inicial["estado"] == "esperando_decision"
    ingesta = (caso / "caso.json").read_bytes()
    previo = caso / "salidas" / "trabajo" / "previo.docx"
    borrador = previo.read_bytes()

    cliente = _Contador()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    correccion = {"accion": "rehacer_consideraciones", "instruccion": "Aclare la procedibilidad."}
    assert api.decidir(caso, correccion)["estado"] == "error"
    args = ["continuar", "--caso", str(caso)]
    for _ in range(2):
        assert cli.main(args) == 1
        capsys.readouterr()
    guardada = (caso / "decision.json").read_bytes()
    assert api.estado(caso)["tope_intentos"] is True
    assert previo.read_bytes() == borrador
    assert "desde Proceso" in api.decidir(caso, DECISION)["error"]
    assert (caso / "decision.json").read_bytes() == guardada
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["tope_intentos"] is True
    assert cliente.llamadas == 3

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: llm.FakeClient())
    assert cli.main(args + ["--forzar"]) == 0
    fin = json.loads(capsys.readouterr().out)
    assert fin["estado"] == "esperando_decision" and fin["tope_intentos"] is False
    assert fin["resumen"]["decision"]["instruccion"] == correccion["instruccion"]
    assert fin["resumen"]["apertura"] == inicial["resumen"]["apertura"]
    assert (caso / "decision.json").read_bytes() == guardada
    assert (caso / "caso.json").read_bytes() == ingesta
    assert api.decidir(caso, DECISION)["estado"] == "terminado"


@pytest.mark.parametrize("accion", ["rehacer_apertura", "rehacer_consideraciones"])
def test_descartar_recupera_borrador_ediciones_y_decision_anterior_sin_ia(caso, monkeypatch, accion):
    assert api.nuevo(caso)["ok"] and api.iniciar(caso)["ok"]
    decision = caso / "decision.json"
    assert api.decidir(caso, {"accion": "rehacer_consideraciones", "instruccion": "Primera corrección."})["ok"]
    decision_previa = decision.read_bytes()
    anterior = api.estado(caso)
    pieza = "apertura.antecedentes_hechos"
    parrafo = anterior["resumen"]["apertura"]["antecedentes_hechos"].split("\n\n")[0]
    editado = api.editar_pieza(caso, pieza, 0, parrafo, "Párrafo editado por la persona.")
    antes_de_corregir = api.estado(caso)
    previo = caso / "salidas" / "trabajo" / "previo.docx"
    archivos = {p: p.read_bytes() for p in (previo, caso / ediciones.ARCHIVO, caso / "caso.json")}

    cliente = _Contador()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    correccion = {"accion": accion, "instruccion": "Corrección que falla."}
    assert not api.decidir(caso, correccion)["ok"]
    for _ in range(2):
        assert not api.continuar(caso)["ok"]
    detenido = api.continuar(caso)
    assert detenido["tope_intentos"] and cliente.llamadas == 3
    ruta_fallos = caso / fallos.ARCHIVO
    log_fallos = ruta_fallos.read_bytes()
    ruta_ediciones = caso / ediciones.LOG
    log_ediciones = ruta_ediciones.read_bytes()

    def prohibido(cfg):
        pytest.fail("No se debe crear un cliente para descartar una corrección")

    monkeypatch.setattr(llm, "cliente_para", prohibido)
    punto = detenido["correccion_descartable"]
    restaurado = api.descartar_correccion(caso, punto)
    assert restaurado["ok"] and restaurado["estado"] == "esperando_decision"
    assert not restaurado["tope_intentos"]
    for campo in ("apertura", "consideraciones", "citas", "decision", "bitacora"):
        assert restaurado["resumen"][campo] == anterior["resumen"][campo]
    assert {k: v for k, v in restaurado["payload"].items() if k != "punto_decision"} == {
        k: v for k, v in antes_de_corregir["payload"].items() if k != "punto_decision"
    }
    assert _version_de(restaurado)["punto_decision"] != _version_de(antes_de_corregir)["punto_decision"]
    assert api.decidir(caso, {**DECISION, **_version_de(antes_de_corregir)})["error"] == api.BORRADOR_CAMBIADO
    assert api.ediciones(caso) == editado
    assert {p: p.read_bytes() for p in archivos} == archivos
    assert decision.read_bytes() == decision_previa
    assert ruta_fallos.read_bytes() == log_fallos
    assert ruta_ediciones.read_bytes() == log_ediciones
    with api._grafo(caso, cfgmod.cargar(caso)) as (g, hilo):
        fallido = g.get_state({**hilo, "configurable": {**hilo["configurable"], "checkpoint_id": punto}})
        assert fallido.values["decisiones"][-1]["instruccion"] == correccion["instruccion"]
    with pytest.raises(correcciones.NoDescartable, match="estado del caso cambió"):
        api.descartar_correccion(caso, punto)

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    assert not api.decidir(caso, correccion)["ok"]
    assert not api.estado(caso)["tope_intentos"]
    assert not api.continuar(caso)["ok"]
    assert cliente.llamadas == 5
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: llm.FakeClient())
    assert api.continuar(caso, forzar=True)["estado"] == "esperando_decision"
    assert "correccion_descartable" not in api.estado(caso)
    assert api.decidir(caso, DECISION)["estado"] == "terminado"


@pytest.mark.parametrize("mover", [False, True])
def test_descartar_tras_redaccion_parcial_conserva_llamadas_y_reanuda_el_descarte_local(caso, monkeypatch, mover):
    assert api.nuevo(caso)["ok"]
    anterior = _iniciar_con_borrador(caso)
    fake = llm.FakeClient()
    llamar = fake.estructurado

    def estructurado(nodo, *args):
        if nodo == "consideraciones":
            raise ErrorLLM("Interrupción sintética después de corregir la apertura.")
        return llamar(nodo, *args)

    monkeypatch.setattr(fake, "estructurado", estructurado)
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: fake)
    assert not api.decidir(caso, {"accion": "rehacer_apertura", "instruccion": "Revisar la apertura."})["ok"]
    detenido = api.estado(caso)
    assert len(detenido["resumen"]["bitacora"]) > len(anterior["bitacora"])
    original = correcciones.restaurar_archivo

    def interrumpir(state):
        if not mover:
            original(state)
        raise OSError("Interrupción sintética al restaurar decision.json.")

    monkeypatch.setattr(correcciones, "restaurar_archivo", interrumpir)
    with pytest.raises(OSError, match="sintética"):
        api.descartar_correccion(caso, detenido["correccion_descartable"])
    assert (caso / "decision.json").exists() == mover
    assert api.estado(caso)["estado"] == "error"

    contenido = (caso / "salidas/trabajo/previo.docx").read_bytes()
    actual = caso.rename(caso.with_name("caso-restaurado")) if mover else caso
    monkeypatch.setattr(correcciones, "restaurar_archivo", original)
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: pytest.fail("La restauración pendiente es local"))
    restaurado = api.continuar(actual)
    assert restaurado["estado"] == "esperando_decision" and restaurado["correccion_descartada"]
    assert restaurado["resumen"]["bitacora"] == detenido["resumen"]["bitacora"]
    assert restaurado["resumen"]["citas"] == anterior["citas"]
    assert not (actual / "decision.json").exists()
    assert (actual / "salidas/trabajo/previo.docx").read_bytes() == contenido
    if mover:
        assert not caso.exists()


@pytest.mark.parametrize("cambio", ["decision", "ediciones", "apoderados"])
def test_no_descarta_si_cambiaron_archivos_que_la_restauracion_no_puede_reconciliar(caso, monkeypatch, cambio):
    assert api.nuevo(caso)["ok"] and api.iniciar(caso)["ok"]
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: _Contador())
    assert not api.decidir(caso, {"accion": "rehacer_apertura", "instruccion": "Revisar apertura."})["ok"]
    punto = api.estado(caso)["correccion_descartable"]
    if cambio == "apoderados":
        registro_apoderados.espejar(caso, Identificacion(alertas=["Identificación distinta."]))
        ruta = registro_apoderados.ruta(caso)
    else:
        ruta = caso / ("decision.json" if cambio == "decision" else ediciones.ARCHIVO)
        ruta.write_text('{"ajeno_a_la_correccion": true}', encoding="utf-8")
    bytes_antes = ruta.read_bytes()
    assert "correccion_descartable" not in api.estado(caso)
    with pytest.raises(correcciones.NoDescartable):
        api.descartar_correccion(caso, punto)
    assert ruta.read_bytes() == bytes_antes and api.estado(caso)["estado"] == "error"


@pytest.mark.parametrize("tenia_correccion", [False, True])
def test_no_descarta_una_correccion_pedida_antes_de_guardar_el_estado_anterior(caso, tenia_correccion):
    assert api.nuevo(caso)["ok"] and api.iniciar(caso)["ok"]
    correccion = {"accion": "rehacer_consideraciones", "instruccion": "Corrección antigua."}
    if tenia_correccion:
        assert api.decidir(caso, correccion)["ok"]
    ruta = caso / "decision.json"
    enviada = json.dumps(correccion).encode()
    ruta.write_bytes(enviada)
    previo = caso / "salidas" / "trabajo" / "previo.docx"
    with api._grafo(caso, cfgmod.cargar(caso), _Contador()) as (g, hilo):
        with pytest.raises(ErrorLLM):
            g.invoke(
                Command(
                    update={"decision_previa_correccion": None},
                    resume={**correccion, "previo_sha256": correcciones.huella(previo)},
                ),
                hilo, durability="sync",
            )
        punto = correcciones.punto(g.get_state(hilo))
    assert "correccion_descartable" not in api.estado(caso)
    with pytest.raises(correcciones.NoDescartable, match="antes de que se guardara"):
        api.descartar_correccion(caso, punto)
    assert ruta.read_bytes() == enviada and api.estado(caso)["estado"] == "error"


@pytest.mark.parametrize("final", [False, True])
def test_descartar_no_rebobina_la_redaccion_ordinaria(caso, monkeypatch, final):
    assert api.nuevo(caso)["ok"]
    if final:
        assert api.iniciar(caso)["ok"]
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: _Contador())
    assert not (api.decidir(caso, DECISION) if final else api.iniciar(caso))["ok"]
    assert "correccion_descartable" not in api.estado(caso)
    with api._grafo(caso, cfgmod.cargar(caso)) as (g, hilo):
        punto = correcciones.punto(g.get_state(hilo))
    with pytest.raises(correcciones.NoDescartable, match="No hay una corrección fallida"):
        api.descartar_correccion(caso, punto)


class _SinCoste:
    def __init__(self):
        self.llamadas = 0

    def estructurado(self, *a, **k):
        self.llamadas += 1
        raise ErrorLLM("Error del proveedor (OverloadedError): saturado", sin_coste=True)


def test_fallos_sin_coste_no_cuentan_para_el_tope(caso, monkeypatch):
    cliente = _SinCoste()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(caso)
    respuestas = [api.iniciar(caso)] + [api.continuar(caso) for _ in range(4)]
    assert cliente.llamadas == 5
    assert not any(r.get("tope_intentos") for r in respuestas)
    assert api.estado(caso)["tope_intentos"] is False
    registros = fallos.leer(caso)
    assert len(registros) == 5 and all(r["sin_coste"] is True for r in registros)
    assert all(r["max_tokens"] == cfgmod.cargar(caso).llm.max_tokens for r in registros)


def test_registros_viejos_sin_coste_se_reconocen_por_el_texto(tmp_path):
    textos = [
        "No hay credenciales para el proveedor (ANTHROPIC_API_KEY): Could not resolve authentication method.",
        "Error del proveedor (OverloadedError): Error code: 529 - {'type': 'error'}",
        "Error del proveedor (RateLimitError): Error code: 429",
        "Error del proveedor (InternalServerError): Error code: 503",
        "Error del proveedor (BadRequestError): Error code: 400 - Your credit balance is too low to access the Anthropic API.",
        "Error del proveedor (ClientError): 400 INVALID_ARGUMENT. API key not valid. Please pass a valid API key.",
        "Error del proveedor (ServerError): 503 UNAVAILABLE.",
        "Error del proveedor (ConnectError): Connection error.",
        "Falta la clave de la API de Anthropic (ANTHROPIC_API_KEY): agréguela en Inteligencia artificial y vuelva a intentarlo.",
    ]
    for texto in textos:
        fallos.registrar(tmp_path, {"nodo": "apertura", "exitos": 0, "error": texto})
    assert api._fallos_consecutivos("apertura", [], tmp_path) == []
    fallos.registrar(tmp_path, {"nodo": "apertura", "exitos": 0, "error": "La respuesta del modelo no cumple el esquema: x"})
    assert [f["error"] for f in api._fallos_consecutivos("apertura", [], tmp_path)] == [
        "La respuesta del modelo no cumple el esquema: x"
    ]


def test_los_tiempos_agotados_y_los_cortes_cuentan_aunque_el_registro_sea_viejo(tmp_path):
    for texto in (
        "Error del proveedor (APITimeoutError): Request timed out.",
        "Error del proveedor (RemoteProtocolError): peer closed connection without sending complete message body",
        "El modelo rechazó la solicitud (stop_reason=refusal).",
        "La respuesta se cortó por el límite de tokens (8000); aumente llm.max_tokens.",
    ):
        fallos.registrar(tmp_path, {"nodo": "apertura", "exitos": 0, "error": texto})
    assert len(api._fallos_consecutivos("apertura", [], tmp_path)) == 4


@pytest.mark.parametrize("marca", [{}, {"sin_coste": True}])
def test_los_envoltorios_de_conexion_viejos_no_prueban_que_no_hubo_envio(tmp_path, marca):
    fallos.registrar(
        tmp_path, {"nodo": "apertura", "exitos": 0, "error": "Error del proveedor (APIConnectionError): Connection error.", **marca}
    )
    assert len(api._fallos_consecutivos("apertura", [], tmp_path)) == 1


def test_la_marca_sin_coste_del_registro_manda_sobre_el_texto(tmp_path):
    fallos.registrar(tmp_path, {"nodo": "apertura", "exitos": 0, "error": "algo raro", "sin_coste": True})
    fallos.registrar(
        tmp_path, {"nodo": "apertura", "exitos": 0, "error": "Error del proveedor (OverloadedError): x", "sin_coste": False}
    )
    assert [f["error"] for f in api._fallos_consecutivos("apertura", [], tmp_path)] == [
        "Error del proveedor (OverloadedError): x"
    ]


def test_cambiar_el_modelo_reinicia_el_tope(caso, monkeypatch):
    cliente = _Contador()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(caso)
    api.iniciar(caso)
    api.continuar(caso)
    api.continuar(caso)
    assert api.continuar(caso)["tope_intentos"] is True and cliente.llamadas == 3
    cfgmod.guardar(caso, Config(llm=LLMConfig(proveedor="fake", max_tokens=32000), verificar_relatoria=False))
    assert api.estado(caso)["tope_intentos"] is False
    api.continuar(caso)
    assert cliente.llamadas == 4
    cfgmod.guardar(caso, Config(llm=LLMConfig(proveedor="fake", modelo="otro-modelo", max_tokens=32000), verificar_relatoria=False))
    api.continuar(caso)
    assert cliente.llamadas == 5


def _anthropic_sin_clave(caso, monkeypatch):
    cfgmod.guardar(caso, Config(llm=LLMConfig(proveedor="anthropic"), verificar_relatoria=False))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_iniciar_sin_clave_falla_antes_de_abrir_el_hilo(caso, monkeypatch):
    api.nuevo(caso)
    _anthropic_sin_clave(caso, monkeypatch)
    r = api.iniciar(caso)
    assert r["ok"] is False
    assert "Falta la clave de la API de Anthropic" in r["error"] and "Could not resolve" not in r["error"]
    assert not (caso / "hilo.sqlite").exists()
    assert fallos.leer(caso) == []


def test_decidir_sin_clave_no_consume_la_decision(caso, monkeypatch):
    api.nuevo(caso)
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    antes = api.estado(caso)
    _anthropic_sin_clave(caso, monkeypatch)
    r = api.decidir(caso, {"accion": "rehacer_consideraciones", "instruccion": "x"})
    assert r["ok"] is False and "Falta la clave de la API de Anthropic" in r["error"]
    assert api.estado(caso)["estado"] == "esperando_decision" == antes["estado"]
    assert not (caso / "decision.json").exists()
    assert fallos.leer(caso) == []


def test_continuar_sin_clave_no_registra_fallos_ni_cuenta_para_el_tope(caso, monkeypatch):
    real = llm.cliente_para
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: _Contador())
    api.nuevo(caso)
    api.iniciar(caso)
    assert len(fallos.leer(caso)) == 1
    monkeypatch.setattr(llm, "cliente_para", real)
    _anthropic_sin_clave(caso, monkeypatch)
    for _ in range(4):
        r = api.continuar(caso)
        assert r["ok"] is False and "Falta la clave de la API de Anthropic" in r["error"]
        assert not r.get("tope_intentos")
    assert len(fallos.leer(caso)) == 1
    assert api.estado(caso)["tope_intentos"] is False
    cfgmod.guardar(caso, Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False))
    r = api.continuar(caso)
    assert r["ok"] is True and r["estado"] == "esperando_decision", r["error"]


def test_los_fallos_por_clave_ausente_ya_registrados_no_cuentan(tmp_path):
    for _ in range(3):
        fallos.registrar(
            tmp_path,
            {"nodo": "apertura", "exitos": 0, "error": "No hay credenciales para el proveedor (ANTHROPIC_API_KEY): x"},
        )
    fallos.registrar(tmp_path, {"nodo": "apertura", "exitos": 0, "error": "El modelo rechazó la solicitud."})
    assert [f["error"] for f in api._fallos_consecutivos("apertura", [], tmp_path)] == ["El modelo rechazó la solicitud."]
    fallos.registrar(
        tmp_path,
        {"nodo": "caso_concreto", "exitos": 0, "error": "Falta la clave de la API de Gemini (GEMINI_API_KEY): agréguela en Inteligencia artificial y vuelva a intentarlo."},
    )
    assert api._fallos_consecutivos("caso_concreto", [], tmp_path) == []


def test_nuevo_borra_los_fallos(caso, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: _Contador())
    api.nuevo(caso)
    api.iniciar(caso)
    assert (caso / "fallos_ia.jsonl").exists()
    api.nuevo(caso, descartar=True)
    assert not (caso / "fallos_ia.jsonl").exists()


def test_fallos_consecutivos_no_depende_del_reloj(tmp_path):
    fecha = "2026-11-03T08:48:50+00:00"
    bitacora = [{"nodo": "apertura", "fecha": fecha}]
    fallos.registrar(tmp_path, {"nodo": "apertura", "fecha": fecha, "exitos": 0})
    fallos.registrar(tmp_path, {"nodo": "apertura", "fecha": fecha, "exitos": 1})
    assert len(api._fallos_consecutivos("apertura", bitacora, tmp_path)) == 1


def test_fecha_reparto_se_persiste_y_propone_fecha_habil(caso):
    api.nuevo(caso)
    r = api.revisar(caso, {}, {"fecha_reparto": "2026-10-09"})
    assert r["ok"], r["error"]
    assert r["resumen"]["auto"]["fecha_reparto"] == "2026-10-09"
    assert r["resumen"]["auto"]["fecha"] == "2026-10-13"
    assert json.loads((caso / "auto.json").read_text(encoding="utf-8"))["fecha_reparto"] == "2026-10-09"
    r = api.revisar(caso, {}, {"fecha": "2026-10-14"})
    assert r["resumen"]["auto"]["fecha"] == "2026-10-14" and r["resumen"]["auto"]["fecha_reparto"] == "2026-10-09"


def _texto_del_auto(caso) -> str:
    return "\n".join(p.text for p in Document(str(caso / "salidas" / AUTO)).paragraphs)


def test_revisar_rechaza_una_fecha_fuera_de_la_politica_sin_guardar_nada(caso):
    api.nuevo(caso)
    caso_json = (caso / "caso.json").read_bytes()
    previo = _texto_del_auto(caso)
    r = api.revisar(caso, {"1a-003": "anexo"}, {"fecha_reparto": "0026-10-07", "firmante": "Ana"})
    motivo = "El año de la fecha de reparto debe estar entre 2000 y 2100 (indicó 0026)."
    assert r["ok"] is False and r["estado"] == "revision"
    assert r["errores"] == [{"campo": "auto.fecha_reparto", "mensaje": motivo}] and r["error"] == motivo
    assert (caso / "caso.json").read_bytes() == caso_json
    assert not (caso / "auto.json").exists() and _texto_del_auto(caso) == previo
    assert next(d for d in r["resumen"]["documentos"] if d["doc_id"] == "1a-003")["rol"] == "contestacion"


@pytest.mark.parametrize(
    "auto",
    [
        {"fecha": "2026-10-01"},
        {"fecha": "0001-01-01", "fecha_reparto": "0001-01-01"},
        {"fecha_reparto": "9999-12-31"},
        {"fecha": "2026-13-01"},
        {"fecha": "26-10-08"},
    ],
)
def test_revisar_rechaza_las_fechas_invalidas_como_datos_y_no_como_un_fallo_de_ejecucion(caso, auto):
    api.nuevo(caso)
    r = api.revisar(caso, None, auto)
    assert r["ok"] is False and r["estado"] == "revision" and r["errores"]
    assert all(e["campo"] in ("auto.fecha", "auto.fecha_reparto") for e in r["errores"])
    assert not (caso / "auto.json").exists()


def test_revisar_conserva_las_fechas_explicitas_validas_en_el_documento(caso):
    api.nuevo(caso)
    r = api.revisar(caso, None, {"fecha_reparto": "2026-10-05", "fecha": "2026-10-05", "firmante": "Ana"})
    assert r["ok"], r["error"]
    assert r["resumen"]["auto"]["fecha"] == "2026-10-05" and r["resumen"]["auto"]["fecha_reparto"] == "2026-10-05"
    assert "cinco (05) de octubre de dos mil veintiséis (2026)" in _texto_del_auto(caso)
    r = api.revisar(caso, None, {"fecha": "2026-12-01"})
    assert r["ok"] and json.loads((caso / "auto.json").read_text(encoding="utf-8"))["fecha"] == "2026-12-01"


def test_un_auto_guardado_antes_con_fechas_absurdas_sigue_abriendo_y_se_corrige_al_guardar(caso):
    api.nuevo(caso)
    (caso / "auto.json").write_text(json.dumps({"fecha": "0026-10-08", "fecha_reparto": "0026-10-07"}), encoding="utf-8")
    assert api.estado(caso)["resumen"]["auto"]["fecha"] == "2026-10-06"
    r = api.revisar(caso, None, {"firmante": "Ana"})
    assert r["ok"], r["error"]
    assert json.loads((caso / "auto.json").read_text(encoding="utf-8"))["fecha"] is None
    assert "seis (06) de octubre de dos mil veintiséis (2026)" in _texto_del_auto(caso)


def test_la_ruta_de_revision_responde_422_con_el_motivo_por_campo(caso, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    api.nuevo(caso)
    cliente = TestClient(server.app, base_url="http://127.0.0.1")
    r = cliente.put(f"/api/casos/{caso.name}/revision", json={"auto": {"fecha": "0026-10-08", "fecha_reparto": "2026-10-07"}})
    assert r.status_code == 422
    motivo = "El año de la fecha del auto debe estar entre 2000 y 2100 (indicó 0026)."
    assert r.json()["detail"] == {"mensaje": motivo, "errores": [{"campo": "auto.fecha", "mensaje": motivo}]}
    assert not (caso / "auto.json").exists()
    r = cliente.put(f"/api/casos/{caso.name}/revision", json={"auto": {"fecha_reparto": "2026-10-07", "fecha": "2026-10-08"}})
    assert r.status_code == 200 and r.json()["resumen"]["auto"]["fecha"] == "2026-10-08"


def test_revisar_un_fallo_inesperado_lleva_su_codigo_http_y_no_se_confunde_con_un_caso_ya_iniciado(caso, monkeypatch):
    api.nuevo(caso)

    def romper(*args, **kwargs):
        raise OverflowError("date value out of range")

    monkeypatch.setattr(api.expediente, "generar_previos", romper)
    r = api.revisar(caso, None, {"firmante": "Ana"})
    assert r["ok"] is False and r["estado"] == "error"
    assert r["codigo_http"] == 500
    assert not (caso / "auto.json").exists()


def test_revisar_un_fallo_del_disco_lleva_el_codigo_que_le_corresponde(caso, monkeypatch):
    import errno

    api.nuevo(caso)

    def sin_espacio(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device", str(caso / "auto.json"))

    monkeypatch.setattr(api.expediente, "generar_previos", sin_espacio)
    r = api.revisar(caso, None, {"firmante": "Ana"})
    assert r["codigo_http"] == 507
    assert "No hay espacio libre en el disco" in r["error"]


def test_revisar_un_caso_ya_iniciado_no_marca_un_codigo_http(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.revisar(caso, {"1a-003": "anexo"}, None)
    assert r["ok"] is False and r["estado"] == "esperando_decision"
    assert "codigo_http" not in r
    assert r["error"] == "El caso ya se inició; la revisión de documentos ya no es posible."


@pytest.mark.parametrize("vacio", ["", "   ", "\t\n"])
def test_vaciar_el_accionante_o_la_accionada_se_guarda_como_sin_cambio_y_el_auto_usa_lo_leido(caso, vacio):
    api.nuevo(caso)
    leido = api.estado(caso)["resumen"]["auto"]
    r = api.revisar(caso, None, {"accionante": vacio, "accionada": vacio, "firmante": vacio, "cargo_firmante": vacio})
    assert r["ok"], r["error"]
    guardado = json.loads((caso / "auto.json").read_text(encoding="utf-8"))
    assert guardado["accionante"] is None and guardado["accionada"] is None
    assert guardado["firmante"] is None and guardado["cargo_firmante"] is None
    assert r["resumen"]["auto"]["accionante"] == leido["accionante"] and r["resumen"]["auto"]["accionada"] == leido["accionada"]
    texto = _texto_del_auto(caso)
    assert f"Accionante: {leido['accionante']}" in texto and "FALTA" not in texto


def test_la_ruta_de_revision_no_responde_409_ni_filtra_el_texto_tecnico_ante_un_fallo_inesperado(caso, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    api.nuevo(caso)
    cliente = TestClient(server.app, base_url="http://127.0.0.1")

    original = api.expediente.generar_previos

    def romper(*args, **kwargs):
        raise OverflowError("date value out of range")

    monkeypatch.setattr(api.expediente, "generar_previos", romper)
    r = cliente.put(f"/api/casos/{caso.name}/revision", json={"auto": {"firmante": "Ana"}})
    assert r.status_code == 500
    assert r.json()["detail"] == server.FALLO_REVISION
    assert "date value" not in r.text and "OverflowError" not in r.text
    monkeypatch.setattr(api.expediente, "generar_previos", original)
    assert cliente.put(f"/api/casos/{caso.name}/revision", json={"auto": {"firmante": "Ana"}}).status_code == 200


def test_la_ruta_de_revision_responde_409_con_el_texto_del_servidor_si_el_caso_ya_se_inicio(caso, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    api.nuevo(caso)
    api.iniciar(caso)
    cliente = TestClient(server.app, base_url="http://127.0.0.1")
    r = cliente.put(f"/api/casos/{caso.name}/revision", json={"roles": {"1a-003": "anexo"}})
    assert r.status_code == 409
    assert r.json()["detail"] == "El caso ya se inició; la revisión de documentos ya no es posible."


def test_la_ruta_de_revision_con_el_disco_lleno_responde_507_en_español(caso, monkeypatch):
    import errno

    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    api.nuevo(caso)
    cliente = TestClient(server.app, base_url="http://127.0.0.1")

    def sin_espacio(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device", str(caso / "auto.json"))

    monkeypatch.setattr(api.expediente, "generar_previos", sin_espacio)
    r = cliente.put(f"/api/casos/{caso.name}/revision", json={"auto": {"firmante": "Ana"}})
    assert r.status_code == 507
    assert "No hay espacio libre en el disco" in r.json()["detail"] and "No space left" not in r.json()["detail"]


def _ingesta_con_opinion_de_jev() -> Ingesta:
    ing = ingesta_sintetica()
    ing.documentos[2].jev_rol, ing.documentos[2].jev_confianza, ing.documentos[2].jev_umbral = "escrito_tutela", 0.93, 0.9
    ing.documentos[3].rol_origen = "jev"
    ing.documentos[3].jev_rol, ing.documentos[3].jev_confianza, ing.documentos[3].jev_umbral = ing.documentos[3].rol, 0.97, 0.85
    return ing


def test_resumen_expone_jev_rol_y_confianza(caso, monkeypatch):
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: _ingesta_con_opinion_de_jev(), raising=False)
    r = api.nuevo(caso)
    docs = {d["doc_id"]: d for d in r["resumen"]["documentos"]}
    assert (docs["1a-003"]["jev_rol"], docs["1a-003"]["jev_confianza"]) == ("escrito_tutela", 0.93)
    assert (docs["1a-004"]["jev_rol"], docs["1a-004"]["jev_confianza"], docs["1a-004"]["rol_origen"]) == ("fallo_a_quo", 0.97, "jev")
    assert (docs["1a-003"]["jev_umbral"], docs["1a-004"]["jev_umbral"]) == (0.9, 0.85)
    assert all(
        docs[i]["jev_rol"] is None and docs[i]["jev_confianza"] is None and docs[i]["jev_umbral"] is None
        for i in ("1a-001", "1a-002", "1a-005")
    )

    r = api.revisar(caso, {"1a-003": "anexo"}, None)
    doc = next(d for d in r["resumen"]["documentos"] if d["doc_id"] == "1a-003")
    assert (doc["rol"], doc["rol_origen"]) == ("anexo", "usuario")
    assert (doc["jev_rol"], doc["jev_confianza"], doc["jev_umbral"]) == ("escrito_tutela", 0.93, 0.9)
    assert api.estado(caso)["resumen"]["documentos"][2]["jev_rol"] == "escrito_tutela"


def _jev_que_responde(sentido: str, rol: str, confianza: float = 0.97) -> FakeJev:
    def responder(estado, preguntas):
        return {
            id_: {"type": "choice", "choice": rol if id_ == "rol_impugnante" else sentido, "confidence": confianza, "probabilities": {}}
            for id_ in preguntas
        }

    return FakeJev(responder)


def test_resumen_expone_jev_metadatos(caso, monkeypatch):
    cfgmod.guardar(caso, Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False, jev=JevConfig(modo="sombra")))
    jev = _jev_que_responde("niega", "accionante")
    monkeypatch.setattr(graph, "cliente_jev", lambda cfg: jev)
    api.nuevo(caso)
    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    assert jev.llamadas
    md = r["resumen"]["jev_metadatos"]
    assert set(md) == {"modelo", "umbral", "preguntas", "coincide"} and md["modelo"] == "jev-fake" and md["umbral"] == 0.9
    assert md["preguntas"]["rol_impugnante"] == {"choice": "accionante", "confidence": 0.97}
    assert md["preguntas"]["sentido_fallo"] == {"choice": "niega", "confidence": 0.97}
    assert set(md["coincide"]) == {"sentido", "rol_impugnante"}
    assert api.estado(caso)["resumen"]["jev_metadatos"] == md
    assert any(b.get("proveedor") == "jev" for b in r["resumen"]["bitacora"])


@pytest.mark.parametrize("clave", ["SECRETO-JEV\nx", "SECRETO-JEV\u2013x"])
def test_clave_de_jev_no_valida_no_detiene_la_redaccion_ni_se_filtra(caso, monkeypatch, clave):
    cfgmod.guardar(caso, Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False, jev=JevConfig(modo="sombra")))
    monkeypatch.setenv("JEV_API_KEY", clave)
    r = api.nuevo(caso)
    assert r["ok"], r["error"]
    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    assert any("Jev" in a for a in r["resumen"]["alertas"]["apertura"])
    assert r["resumen"]["jev_metadatos"] is None
    assert "SECRETO" not in json.dumps(r, default=str)
    assert not any(b"SECRETO-JEV" in p.read_bytes() for p in caso.rglob("*") if p.is_file())


def test_resumen_sin_jev_no_trae_metadatos_de_jev(caso):
    api.nuevo(caso)
    r = api.iniciar(caso)
    assert r["ok"], r["error"]
    assert r["resumen"]["jev_metadatos"] is None


class _Saturado:
    def __init__(self, sin_coste: bool = True):
        self.llamadas, self.sin_coste = 0, sin_coste

    def estructurado(self, *a, **k):
        self.llamadas += 1
        raise ErrorLLM(
            "El servicio de Anthropic no responde o está saturado. Intente de nuevo en unos minutos con «Continuar».",
            familia="servicio",
            sin_coste=self.sin_coste,
            detalle="OverloadedError: Error code: 529 - {'type': 'error', 'error': {'type': 'overloaded_error'}}",
        )


def test_el_fallo_del_proveedor_guarda_familia_y_detalle_y_muestra_solo_el_mensaje(caso, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: _Saturado())
    api.nuevo(caso)
    api.iniciar(caso)
    (registro,) = fallos.leer(caso)
    assert registro["familia"] == "servicio" and registro["sin_coste"] is True
    assert registro["error"].startswith("El servicio de Anthropic no responde")
    assert "overloaded_error" in registro["detalle"] and "overloaded_error" not in registro["error"]
    e = api.estado(caso)
    assert e["estado"] == "error"
    assert e["error"] == (
        "El proceso quedó a medias en la apertura. El servicio de Anthropic no responde o está saturado. "
        "Intente de nuevo en unos minutos con «Continuar»."
    )
    for jerga in ("OverloadedError", "ErrorLLM", "Error code", "529", "overloaded"):
        assert jerga not in e["error"]


def test_el_aviso_de_proceso_nombra_la_etapa_en_espanol_y_no_el_nodo_interno():
    from types import SimpleNamespace

    def snap(nodo, error=None):
        tarea = SimpleNamespace(error=error, interrupts=[])
        return SimpleNamespace(tasks=[tarea] if error else [], next=(nodo,), values={"x": 1})

    assert api._clasificar(snap("verificar_consideraciones"))[2] == (
        "El proceso quedó a medias en la verificación de las citas. Use «Continuar» para reanudarlo."
    )
    assert api._clasificar(snap("caso_concreto", ErrorLLM("Falla sintética.")))[2] == (
        "El proceso quedó a medias en el caso concreto. Falla sintética. Use «Continuar» para reanudarlo."
    )
    con_guia = ErrorLLM("Reemplace la clave y pulse «Continuar».")
    assert api._clasificar(snap("apertura", con_guia))[2] == (
        "El proceso quedó a medias en la apertura. Reemplace la clave y pulse «Continuar»."
    )


def test_el_tope_de_reintentos_explica_el_motivo_sin_texto_tecnico(caso, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: _Saturado(sin_coste=False))
    api.nuevo(caso)
    for _ in range(3):
        api.iniciar(caso) if not (caso / "hilo.sqlite").exists() else api.continuar(caso)
    r = api.continuar(caso)
    assert r["tope_intentos"] is True
    assert "(último motivo: El servicio de Anthropic no responde o está saturado)" in r["error"]
    assert "overloaded" not in r["error"] and "529" not in r["error"] and "Error code" not in r["error"]


def test_el_tope_traduce_las_lineas_que_se_escribieron_antes_de_guardar_la_familia(caso, monkeypatch):
    cliente = _Contador()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(caso)
    api.iniciar(caso)
    ruta = caso / fallos.ARCHIVO
    previo = fallos.leer(caso)[0]
    antiguo = {"nodo": "apertura", "exitos": 0, "proveedor": previo["proveedor"], "modelo_pedido": previo["modelo_pedido"], "max_tokens": previo["max_tokens"],
               "tipo_error": "ErrorLLM", "error": "Error del proveedor (APITimeoutError): Request timed out or interrupted."}
    with ruta.open("a", encoding="utf-8") as f:
        f.write(json.dumps(antiguo) + "\n" + json.dumps(antiguo) + "\n")
    r = api.continuar(caso)
    assert r["tope_intentos"] is True and "(último motivo: Anthropic tardó más de lo permitido en responder)" in r["error"]
    assert "APITimeoutError" not in r["error"]
