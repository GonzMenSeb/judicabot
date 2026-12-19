from __future__ import annotations

import importlib.util
import json
import re
import shutil
from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

from tutela2 import api, ingest, radicado, salidas, server, vista
from tutela2 import config as cfgmod
from tutela2.models import Identificacion, Ingesta

pytestmark = pytest.mark.skipif(
    not (shutil.which("soffice") and shutil.which("pdftotext")), reason="requiere soffice y pdftotext"
)

ROLES = {
    "001.pdf": "acta_reparto_1a",
    "002.pdf": "escrito_tutela",
    "003.pdf": "auto_admisorio",
    "004.pdf": "contestacion",
    "005.pdf": "fallo_a_quo",
    "006.pdf": "impugnacion",
    "007.pdf": "auto_concede_impugnacion",
    "008.pdf": "notificacion",
    "009.pdf": "acta_reparto_2a",
}


def _modulo():
    ruta = Path(__file__).resolve().parents[1] / "scripts" / "caso_sintetico.py"
    spec = importlib.util.spec_from_file_location("caso_sintetico", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def caso(tmp_path_factory, dataset_sintetico) -> tuple[object, Path, dict]:
    modulo = _modulo()
    carpeta = tmp_path_factory.mktemp("sintetico")
    modulo.generar(carpeta)
    modulo.preparar(carpeta, "fake")
    resultados = modulo.ejecutar(carpeta, modulo.DECISION_POR_DEFECTO)
    return modulo, carpeta, resultados


def _ingesta(carpeta: Path) -> Ingesta:
    return Ingesta.model_validate_json((carpeta / "caso.json").read_text(encoding="utf-8"))


def test_genera_nueve_pdf_con_nombres_neutros(caso) -> None:
    _, carpeta, _ = caso
    nombres = sorted(p.name for p in (carpeta / "01PrimeraInstancia" / "C01Principal").iterdir())
    assert nombres == sorted(ROLES)


def test_ingesta_completa(caso) -> None:
    _, carpeta, resultados = caso
    assert resultados["nuevo"]["estado"] == "revision", resultados["nuevo"]["error"]
    ing = _ingesta(carpeta)
    assert ing.faltantes == []
    assert ing.esperados_faltantes == []
    assert ing.docs_ajenos == []


def test_clasifica_los_nueve_documentos(caso) -> None:
    _, carpeta, _ = caso
    obtenidos = {d.nombre: d.rol for d in _ingesta(carpeta).documentos}
    assert obtenidos == ROLES


def test_juzgado_de_origen_es_el_noveno_de_control_de_garantias(caso) -> None:
    _, carpeta, _ = caso
    meta = _ingesta(carpeta).metadatos
    assert meta.juzgado_a_quo_numero == 9
    assert meta.juzgado_a_quo_funcion == "control_garantias"
    assert meta.juzgado_a_quo_derivado is False
    assert meta.juzgado_a_quo == "Juzgado Noveno Penal Municipal con Función de Control de Garantías de Medellín"
    assert meta.cui_2a == meta.cui_1a[:21] + "01"


def test_flujo_completo_fake_termina_con_el_arbol_de_salidas(caso) -> None:
    modulo, carpeta, resultados = caso
    assert resultados["iniciar"]["estado"] == "esperando_decision", resultados["iniciar"]["error"]
    r = resultados["decidir"]
    assert r["estado"] == "terminado", r["error"]
    corto = radicado.corto(_ingesta(carpeta).metadatos.cui_2a)
    esperadas = {
        "02SegundaInstancia/C01Principal/001ActaRepartoSegunda.pdf",
        f"02SegundaInstancia/C01Principal/002AutoAsumeSegunda{corto}.docx",
        f"02SegundaInstancia/C01Principal/003FalloSegunda{corto}.docx",
        f"02SegundaInstancia/C01Principal/004FormatoCalificacion{corto}.docx",
        "borradores_correo/EnvioFormatoCalidad.docx",
        "borradores_correo/NotificacionFalloPartes.docx",
        "por_radicar/OficioRemiteCorteConstitucional.docx",
        "trabajo/declaracion_ia.docx",
        "trabajo/informe_verificacion.docx",
        "trabajo/previo.docx",
    }
    assert set(r["salidas"]) == esperadas, sorted(set(r["salidas"]) ^ esperadas)


def test_identifica_a_la_abogada_de_la_accionada_con_la_cadena_confirmada(caso) -> None:
    modulo, carpeta, _ = caso
    cfg = cfgmod.cargar(carpeta, entorno=False)
    assert cfg.apoderados.consulta == "fake"
    with api._grafo(carpeta, cfg) as (g, hilo):
        ident = Identificacion.model_validate(g.get_state(hilo).values["apoderados"])
    [ap] = ident.apoderados
    assert (ap.nombre, ap.parte, ap.rol_parte) == (modulo.ABOGADA, modulo.ACCIONADA, "accionada")
    assert ap.cedula == modulo.CEDULA_ABOGADA_PLANA and ap.cedula[-1] not in "089"
    assert ap.tarjeta == modulo.TARJETA_ABOGADA_PLANA
    [poder] = ap.poderes
    assert poder.otorgante == modulo.REPRESENTANTE and poder.cadena.estado == "confirmada"
    assert ap.ajenos == [] and ap.motivos == [] and ident.alertas == []
    assert [p.nombre for p in ident.sin_apoderado] == [modulo.ACCIONANTE]
    contestacion = _ingesta(carpeta).documentos[3]
    assert contestacion.rol == "contestacion" and [p.ruido for p in contestacion.paginas][-1] is True


def test_el_borrador_marca_a_la_abogada_y_el_fallo_no(caso) -> None:
    modulo, carpeta, _ = caso
    cfg = cfgmod.cargar(carpeta, entorno=False)
    with api._grafo(carpeta, cfg) as (g, hilo):
        [ap] = Identificacion.model_validate(g.get_state(hilo).values["apoderados"]).apoderados

    def marcas(ruta: Path) -> list[tuple[str, str, str]]:
        v = json.loads(ruta.read_text(encoding="utf-8"))
        return [
            (b["seccion"], s["texto"], s["apoderado_id"])
            for p in v["paginas"]
            for b in p["bloques"]
            for s in b["segmentos"]
            if "apoderado_id" in s
        ]

    previo = salidas.trabajo(carpeta) / vista.ARCHIVOS["borrador"]
    assert marcas(previo) == [("antecedentes-del-caso", modulo.ABOGADA.title(), ap.id)]
    assert marcas(salidas.principal(carpeta) / vista.ARCHIVOS["fallo"]) == []


@pytest.fixture(scope="module")
def multilinea(tmp_path_factory, dataset_sintetico):
    modulo = _modulo()
    modulo.ACCIONANTE = "MARÍA DEL PILAR DE LOS ÁNGELES RODRÍGUEZ HERNÁNDEZ DE LA CRUZ Y GONZÁLEZ RESTREPO"
    modulo.ACCIONADA = "SECRETARÍA SECCIONAL DE SALUD Y PROTECCIÓN SOCIAL DE ANTIOQUIA"
    modulo._partes_acta = lambda: [
        ["CÉDULA DE CIUDADANIA", modulo.CEDULA_PLANA, "MARÍA DEL PILAR DE LOS ÁNGELES", "RODRÍGUEZ HERNÁNDEZ DE LA CRUZ Y GONZÁLEZ RESTREPO", "DEMANDANTE/ACCIONANTE"],
        ["NIT", modulo.NIT_PLANO, "SECRETARÍA SECCIONAL DE SALUD Y PROTECCIÓN SOCIAL", "DE ANTIOQUIA", "DEMANDADO/INDICIADO/CAUSANTE"],
    ]
    orig = modulo._parrafos_fallo
    modulo._parrafos_fallo = lambda: [
        tuple(p.replace("CON FUNCIÓN DE CONTROL DE GARANTÍAS", "DE CONTROL DE GARANTÍAS") if isinstance(p, str) else p for p in bloque)
        for bloque in orig()
    ]
    carpeta = tmp_path_factory.mktemp("multilinea")
    modulo.generar(carpeta)
    return modulo, carpeta


def _texto_docx(ruta: Path) -> str:
    return "\n".join("".join(t.text or "" for t in p.iter(qn("w:t"))) for p in Document(ruta).element.body.iter(qn("w:p")))


@pytest.mark.parametrize("columnas", [True, False], ids=["pdftotext", "pypdf"])
def test_pdf_de_acta_reconstruye_nombres_o_avisa_si_pierde_columnas(multilinea, columnas):
    modulo, origen = multilinea
    extraer = ingest._textos_pdf if columnas else ingest._textos_pypdf
    [texto] = extraer(origen / "01PrimeraInstancia/C01Principal/001.pdf")
    assert re.search(r"PILAR DE LOS[^\n]*\n[^\n]*ÁNGELES", texto)
    alertas = []
    partes = ingest._partes_tabla(texto, alertas)
    if columnas:
        assert partes == ([modulo.ACCIONANTE], [modulo.ACCIONADA]) and not alertas
    else:
        assert partes == ([], [])
        assert any("nombre del accionante" in a for a in alertas)
        assert any("nombre de la accionada" in a for a in alertas)


@pytest.mark.parametrize("corregir", [False, True], ids=["texto-completo", "revisar-en-documentos"])
def test_partes_y_juzgado_en_todos_los_documentos(multilinea, tmp_path, monkeypatch, corregir):
    modulo, origen = multilinea
    carpeta = tmp_path / "caso"
    shutil.copytree(origen / "01PrimeraInstancia", carpeta / "01PrimeraInstancia")
    modulo.preparar(carpeta, "fake")
    monkeypatch.setenv("TUTELA2_PROVEEDOR", "fake")
    if corregir:
        extraer = ingest._textos_pdf

        def pdf(ruta):
            paginas = extraer(ruta)
            if ruta.name == "005.pdf":
                return [re.sub(r"DE\s+CONTROL\s+DE\s+GARANTÍAS", "DE EJECUCIÓN", p, flags=re.I) for p in paginas]
            if ruta.name in {"001.pdf", "009.pdf"}:
                return [p.replace("ÁNGELES", "ROTO: ÁNGELES").replace("DE ANTIOQUIA", "CAUSANTE") for p in paginas]
            return paginas

        monkeypatch.setattr(ingest, "_textos_pdf", pdf)
    nuevo = api.nuevo(carpeta)
    assert nuevo["estado"] == "revision", nuevo["error"]
    md = _ingesta(carpeta).metadatos
    assert md.juzgado_a_quo == "Juzgado Noveno Penal Municipal con Función de Control de Garantías de Medellín"
    assert md.juzgado_a_quo_derivado is corregir
    accionante, accionadas = modulo.ACCIONANTE, [modulo.ACCIONADA]
    if corregir:
        assert any("nombre del accionante en el acta" in a for a in nuevo["resumen"]["alertas"])
        assert any("nombre de la accionada en el acta" in a for a in nuevo["resumen"]["alertas"])
        assert any("se deriva del radicado" in a for a in nuevo["resumen"]["alertas"])
        assert md.accionante is None and md.accionadas == []
        accionadas += ["COOPERATIVA FICTICIA, SEDE NORTE"]
        monkeypatch.setenv("CASOS_DIR", str(tmp_path))
        with TestClient(server.app, base_url="http://127.0.0.1") as cliente:
            r = cliente.put("/api/casos/caso/revision", json={"auto": {"accionante": accionante, "accionada": "; ".join(accionadas)}})
        assert r.status_code == 200, r.text
        assert r.json()["resumen"]["auto"]["accionada"] == "; ".join(accionadas)
        assert api.estado(carpeta)["resumen"]["metadatos"]["accionadas"] == accionadas
    else:
        assert (md.accionante, md.accionadas) == (accionante, accionadas)
    iniciado = api.iniciar(carpeta)
    assert iniciado["estado"] == "esperando_decision", iniciado["error"]
    assert iniciado["resumen"]["metadatos"]["accionante"] == accionante
    decision = {**modulo.DECISION_POR_DEFECTO, "ordenes": [{**modulo.DECISION_POR_DEFECTO["ordenes"][0], "destinatario": accionadas[0]}]}
    final = api.decidir(carpeta, decision)
    assert final["estado"] == "terminado", final["error"]
    for clave in ("AutoAsume", "FalloSegunda", "OficioRemite", "NotificacionFallo", "previo.docx"):
        [salida] = [r for r in final["salidas"] if clave in r]
        texto = _texto_docx(salidas.raiz(carpeta) / salida)
        assert accionante in texto, clave
        assert all(n in texto for n in accionadas), clave
        if clave == "FalloSegunda":
            assert "Juzgado Noveno (9) Penal Municipal" in texto
            assert accionante in next(p for p in texto.splitlines() if "AMPARAR" in p)
        if clave == "previo.docx":
            assert ("se deriva del radicado" in texto) is corregir
    informe = _texto_docx(salidas.trabajo(carpeta) / "informe_verificacion.docx")
    assert ("se deriva del radicado" in informe) is corregir


def test_aislar_proveedor_ignora_el_entorno_de_gemini(tmp_path, monkeypatch) -> None:
    from tutela2 import config as cfgmod

    modulo = _modulo()
    modulo.generar(tmp_path)
    modulo.preparar(tmp_path, "anthropic")
    monkeypatch.setenv("TUTELA2_PROVEEDOR_LLM", "gemini")
    monkeypatch.setenv("TUTELA2_GEMINI_MODELO", "gemini-4-argon")
    monkeypatch.setenv("TUTELA2_GEMINI_RAZONAMIENTO", "high")
    assert cfgmod.cargar(tmp_path).llm.proveedor == "gemini"
    modulo.aislar_proveedor()
    cfg = cfgmod.cargar(tmp_path)
    assert cfg.llm.proveedor == "anthropic" and cfg.llm.modelo == "claude-sonnet-5-5"
