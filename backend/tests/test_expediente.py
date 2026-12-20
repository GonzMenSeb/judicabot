from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from pydantic import ValidationError
from test_doc_formato import celda
from test_graph import DECISION, Verificador, ingesta_sintetica
from test_render import construir_estado

from tutela2 import api, expediente, ingest, render, salidas, termino, vista
from tutela2 import citas as citas_real
from tutela2.config import Config, LLMConfig
from tutela2.documentos import auto as doc_auto
from tutela2.models import (
    MSG_DECIDIDO_POR_PLACEHOLDER,
    MSG_DECIDIDO_POR_VACIO,
    CitaVerificada,
    DatosAuto,
    Decision,
    Doc,
    Fechas,
    Metadatos,
    Pagina,
)

PRINCIPAL = "02SegundaInstancia/C01Principal"
ACTA = b"%PDF-1.4 acta de ejemplo"
COMPULSA = {"organo": "Comisión Seccional de Disciplina Judicial de Antioquia", "respecto_de": "la funcionaria encargada"}


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


def _caso(tmp_path, monkeypatch, con_acta: bool, ajustar=None):
    carpeta = tmp_path / "caso-x"
    (carpeta / "insumos" / "2a").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    ing = ingesta_sintetica()
    if con_acta:
        (carpeta / "insumos" / "2a" / "001ActaRepartoSegunda.pdf").write_bytes(ACTA)
    else:
        ing.documentos = [d for d in ing.documentos if d.rol != "acta_reparto_2a"]
    if ajustar:
        ajustar(ing)
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ing, raising=False)
    return carpeta


def test_numerados():
    assert expediente.numerados(["ActaRepartoSegunda.pdf", "AutoAsumeSegunda202600530.docx"]) == [
        "001ActaRepartoSegunda.pdf",
        "002AutoAsumeSegunda202600530.docx",
    ]


def test_numerados_reserva_el_001_para_el_acta():
    assert expediente.numerados([None, "AutoAsumeSegunda1.docx", "FalloSegunda1.docx"]) == [
        "002AutoAsumeSegunda1.docx",
        "003FalloSegunda1.docx",
    ]
    assert expediente.numerados(["ActaRepartoSegunda.pdf", "AutoAsumeSegunda1.docx"])[0] == "001ActaRepartoSegunda.pdf"


def test_previos_sin_acta_empiezan_en_002(tmp_path, monkeypatch):
    carpeta = _caso(tmp_path, monkeypatch, con_acta=False)
    r = api.nuevo(carpeta)
    assert r["estado"] == "revision"
    assert r["salidas"] == [f"{PRINCIPAL}/002AutoAsumeSegunda202600001.docx"]


def _parrafos(ruta) -> list[str]:
    return [p.text for p in Document(ruta).paragraphs]


def test_sin_acta_el_expediente_completo_sigue_en_002_y_los_adjuntos_son_pdf(tmp_path, monkeypatch):
    carpeta = _caso(tmp_path, monkeypatch, con_acta=False)
    api.nuevo(carpeta)
    api.iniciar(carpeta)
    decision = {**DECISION, "generar_formato": True, "compulsa": COMPULSA, "fecha_fallo": "2026-10-20", "fecha_oficio": "2026-10-21"}
    r = api.decidir(carpeta, decision)
    assert r["estado"] == "terminado", r["error"]
    principal = sorted(s for s in r["salidas"] if s.startswith(PRINCIPAL))
    assert principal == [
        f"{PRINCIPAL}/002AutoAsumeSegunda202600001.docx",
        f"{PRINCIPAL}/003FalloSegunda202600001.docx",
        f"{PRINCIPAL}/004FormatoCalificacion202600001.docx",
    ]
    base = carpeta / "salidas" / "borradores_correo"
    assert "Adjunto: 003FalloSegunda202600001.pdf" in _parrafos(base / "NotificacionFalloPartes.docx")
    assert "Adjunto: 004FormatoCalificacion202600001.pdf" in _parrafos(base / "EnvioFormatoCalidad.docx")
    assert "Adjunto: 003FalloSegunda202600001.pdf" in _parrafos(base / "RemisionCompulsaCopias.docx")


def test_auto_firmante_del_formulario_llega_al_auto_generado(tmp_path, monkeypatch):
    carpeta = _caso(tmp_path, monkeypatch, con_acta=True)
    api.nuevo(carpeta)
    api.revisar(carpeta, auto={"firmante": "Juan Prueba Perez", "cargo_firmante": "Juez (E)"})
    efectivo = expediente.auto_efectivo(carpeta, Metadatos())
    assert (efectivo.firmante, efectivo.cargo_firmante) == ("Juan Prueba Perez", "Juez (E)")
    auto = carpeta / "salidas" / PRINCIPAL / "002AutoAsumeSegunda202600001.docx"
    assert _parrafos(auto)[-2:] == ["JUAN PRUEBA PEREZ", "JUEZ (E)"]


def test_arbol_completo_con_formato_y_compulsa(tmp_path, monkeypatch):
    carpeta = _caso(tmp_path, monkeypatch, con_acta=True)
    assert api.nuevo(carpeta)["salidas"] == [
        f"{PRINCIPAL}/001ActaRepartoSegunda.pdf",
        f"{PRINCIPAL}/002AutoAsumeSegunda202600001.docx",
    ]
    assert (carpeta / "salidas" / PRINCIPAL / "001ActaRepartoSegunda.pdf").read_bytes() == ACTA
    assert api.iniciar(carpeta)["estado"] == "esperando_decision"
    decision = {**DECISION, "generar_formato": True, "compulsa": COMPULSA, "fecha_fallo": "2026-10-20", "fecha_oficio": "2026-10-21"}
    r = api.decidir(carpeta, decision)
    assert r["estado"] == "terminado", r["error"]
    assert r["salidas"] == sorted(
        [
            f"{PRINCIPAL}/001ActaRepartoSegunda.pdf",
            f"{PRINCIPAL}/002AutoAsumeSegunda202600001.docx",
            f"{PRINCIPAL}/003FalloSegunda202600001.docx",
            f"{PRINCIPAL}/004FormatoCalificacion202600001.docx",
            "por_radicar/OficioRemiteCorteConstitucional.docx",
            "borradores_correo/NotificacionFalloPartes.docx",
            "borradores_correo/EnvioFormatoCalidad.docx",
            "borradores_correo/RemisionCompulsaCopias.docx",
            "trabajo/previo.docx",
            "trabajo/informe_verificacion.docx",
            "trabajo/declaracion_ia.docx",
        ]
    )
    hashes = r["resumen"]["salidas"]
    assert hashes
    for rel, sha in hashes.items():
        assert hashlib.sha256((carpeta / "salidas" / rel).read_bytes()).hexdigest() == sha
    fallo = carpeta / "salidas" / PRINCIPAL / "003FalloSegunda202600001.docx"
    oficio = carpeta / "salidas/por_radicar/OficioRemiteCorteConstitucional.docx"
    assert f"Medellín, {render.fecha_larga('2026-10-20')}" in _parrafos(fallo)
    assert f"Medellín, {render.fecha_larga('2026-10-21')}" in _parrafos(oficio)
    formato = Document(carpeta / "salidas" / PRINCIPAL / "004FormatoCalificacion202600001.docx")
    assert [celda(formato, 0, c).text for c in (2, 4, 6)] == ["20", "10", "2026"]


def test_el_expediente_conserva_una_sola_fecha_si_pasa_la_medianoche(tmp_path, monkeypatch):
    dias = iter([date(2026, 12, 31)])
    monkeypatch.setattr(termino, "hoy", lambda: next(dias, date(2027, 1, 1)))
    estado = construir_estado()
    estado["decisiones"][1]["generar_formato"] = True
    expediente.generar_final(tmp_path, estado, Config())

    raiz = tmp_path / "salidas"
    principal = raiz / PRINCIPAL
    encabezado = "Medellín, treinta y uno (31) de diciembre de dos mil veintiséis (2026)"
    assert encabezado in _parrafos(next(principal.glob("003Fallo*.docx")))
    assert encabezado in _parrafos(raiz / "por_radicar/OficioRemiteCorteConstitucional.docx")
    assert encabezado in _parrafos(raiz / "trabajo/declaracion_ia.docx")
    formato = Document(next(principal.glob("004Formato*.docx")))
    assert [celda(formato, 0, c).text for c in (2, 4, 6)] == ["31", "12", "2026"]
    assert "31 de diciembre de 2026" in _seccion_pendientes_del_informe(tmp_path)[0]


def test_sin_formato_no_hay_004_ni_envio(tmp_path, monkeypatch):
    carpeta = _caso(tmp_path, monkeypatch, con_acta=True)
    api.nuevo(carpeta)
    api.iniciar(carpeta)
    r = api.decidir(carpeta, DECISION)
    assert r["estado"] == "terminado", r["error"]
    assert not any(s.startswith(f"{PRINCIPAL}/004") for s in r["salidas"])
    assert "borradores_correo/EnvioFormatoCalidad.docx" not in r["salidas"]
    assert "borradores_correo/RemisionCompulsaCopias.docx" not in r["salidas"]


def test_resolver_rechaza_rutas_fuera(tmp_path):
    (tmp_path / "salidas" / "trabajo").mkdir(parents=True)
    (tmp_path / "salidas" / "trabajo" / "a.docx").write_bytes(b"x")
    assert salidas.resolver(tmp_path, "trabajo/a.docx").read_bytes() == b"x"
    for malo in ("../x", "/etc/passwd", "trabajo/../../x", "..\\x", ""):
        with pytest.raises(ValueError):
            salidas.resolver(tmp_path, malo)
    with pytest.raises(FileNotFoundError):
        salidas.resolver(tmp_path, "trabajo/no.docx")


def test_resolver_rechaza_enlace_que_escapa(tmp_path):
    (tmp_path / "salidas").mkdir()
    (tmp_path / "secreto.txt").write_text("s")
    (tmp_path / "salidas" / "enlace.txt").symlink_to(tmp_path / "secreto.txt")
    with pytest.raises(ValueError):
        salidas.resolver(tmp_path, "enlace.txt")


def test_zip_y_listar(tmp_path):
    (tmp_path / "salidas" / "a" / "b").mkdir(parents=True)
    (tmp_path / "salidas" / "a" / "b" / "c.txt").write_text("c")
    (tmp_path / "salidas" / "d.txt").write_text("d")
    assert salidas.listar(tmp_path) == ["a/b/c.txt", "d.txt"]
    assert salidas.listar(tmp_path / "nada") == []
    with zipfile.ZipFile(BytesIO(salidas.zip_bytes(tmp_path))) as z:
        assert sorted(z.namelist()) == ["a/b/c.txt", "d.txt"]


def test_buzon_del_juzgado_desde_la_ultima_notificacion():
    ing = ingesta_sintetica()
    texto = "Asunto: notificación\nDe: Juzgado Origen <juzgado.origen@cendoj.ramajudicial.gov.co>\nPara: otra@ejemplo.com\n"
    ing.documentos.append(
        Doc(doc_id="1a-090", ruta="n.txt", nombre="n.txt", instancia="1a", rol="notificacion", sha256="0", paginas=[Pagina(n=1, texto=texto)])
    )
    assert expediente._buzon_juzgado(ing) == "juzgado.origen@cendoj.ramajudicial.gov.co"
    assert expediente._buzon_juzgado(ingesta_sintetica()) is None


def _notificacion(doc_id: str, ruta: str, correo: str) -> Doc:
    return Doc(
        doc_id=doc_id, ruta=ruta, nombre=ruta, instancia="1a", rol="notificacion", sha256=doc_id,
        paginas=[Pagina(n=1, texto=f"De: Juzgado <{correo}>\nPara: otra@ejemplo.com\n")],
    )


@pytest.mark.parametrize("variante", ["ajeno", "revisar", "ruido"])
def test_buzon_del_juzgado_ignora_notificacion_posterior_no_confiable(variante):
    ing = ingesta_sintetica()
    valida = _notificacion("1a-090", "a/001.txt", "juzgado.origen@cendoj.ramajudicial.gov.co")
    posterior = _notificacion("1a-091", "a/009.txt", "otro.despacho@ejemplo.gov.co")
    if variante == "ajeno":
        ing.docs_ajenos = [posterior.doc_id]
    elif variante == "revisar":
        ing.docs_revisar = [posterior.doc_id]
    else:
        posterior.ruido = True
    ing.documentos += [valida, posterior]
    assert expediente._buzon_juzgado(ing) == "juzgado.origen@cendoj.ramajudicial.gov.co"
    ing.documentos.remove(valida)
    assert expediente._buzon_juzgado(ing) is None


def _doc_extra(doc_id: str, nombre: str, **cambios) -> Doc:
    return Doc(
        doc_id=doc_id, ruta=f"1a/{nombre}", nombre=nombre, instancia="1a", rol="memorial", sha256=doc_id,
        paginas=[Pagina(n=1, texto="Texto de un documento adicional del expediente.")], **cambios,
    )


def _capturar_pendientes(monkeypatch) -> list[list[str] | None]:
    vistos: list[list[str] | None] = []
    original = render.render_informe

    def espia(estado, cfg, ruta, pendientes=None):
        vistos.append(pendientes)
        return original(estado, cfg, ruta, pendientes=pendientes)

    monkeypatch.setattr(render, "render_informe", espia)
    return vistos


def _seccion_pendientes_del_informe(carpeta) -> list[str]:
    parrafos = _parrafos(carpeta / "salidas" / "trabajo" / "informe_verificacion.docx")
    inicio = next(i for i, p in enumerate(parrafos) if p.endswith(" PENDIENTES Y VALORES POR DEFECTO"))
    fin = next(i for i, p in enumerate(parrafos) if p.endswith(" BITÁCORA DE LLAMADAS A LA IA"))
    return parrafos[inicio + 1 : fin]


def _con_cita_con_alerta_sin_usar(estado: dict) -> dict:
    estado["citas"].append(
        {**estado["citas"][1], "id": "c4", "texto_citado": "QUOTE_C4 que el texto no cita.", "motivos": ["Solo en notas al pie."]}
    )
    return estado


def test_las_citas_con_alerta_que_el_fallo_cita_salen_en_los_pendientes_del_informe_y_no_en_el_cuerpo(tmp_path):
    estado = _con_cita_con_alerta_sin_usar(construir_estado())
    expediente.generar_final(tmp_path, estado, Config())

    lineas = [p for p in _seccion_pendientes_del_informe(tmp_path) if p.startswith("Cita con alerta")]
    assert lineas == [
        "Cita con alerta, sin marca en los .docx: Sentencia SU-082 de 1995, con ponencia del Magistrado Jorge Arango Mejía (c2). "
        "Cobertura parcial. Compárela con la relatoría antes de firmar."
    ]

    fallo = next((tmp_path / "salidas" / PRINCIPAL).glob("003Fallo*.docx"))
    cuerpo = "\n".join(_parrafos(fallo))
    assert "Cita con alerta" not in cuerpo and "QUOTE_C2" in cuerpo
    assert not any("SU-082" in marca for marca in expediente._faltas_en(fallo))
    pendientes, _ = expediente.pendientes_por_documento(tmp_path)
    assert not any("alerta" in marca.lower() for marcas in pendientes.values() for marca in marcas)


def test_los_pendientes_de_citas_con_alerta_coinciden_con_las_que_cuenta_la_vista_del_fallo(tmp_path):
    estado = _con_cita_con_alerta_sin_usar(construir_estado())
    expediente.generar_final(tmp_path, estado, Config())
    datos = json.loads((tmp_path / "salidas" / PRINCIPAL / "fallo.vista.json").read_text(encoding="utf-8"))
    citadas = vista.ids_citados(datos)
    con_alerta = [c["id"] for c in datos["citas"] if c["estado"] == "revisar" and c["id"] in citadas]
    informe = [p for p in _seccion_pendientes_del_informe(tmp_path) if p.startswith("Cita con alerta")]
    assert con_alerta == ["c2"] and len(informe) == len(con_alerta)
    assert "c4" in {c["id"] for c in datos["citas"]} and not any("(c4)" in linea for linea in informe)


def test_el_pendiente_de_una_cita_con_alerta_nombra_su_radicado_del_dataset_si_lo_trae():
    cv = CitaVerificada(
        id="c3", sentencia_original="T-200/22", sentencia_norm="T-200/22", tipo="T", numero=200, anio=2022,
        texto_citado="x", en_dataset=True, mp_dataset="José Fernando Reyes Cuartas", radicado_dataset="T-7493956",
        pagina_ok=True, cobertura=0.7, estado="alerta", motivos=["Cobertura parcial."],
    )
    (linea,) = expediente._pendientes_de_citas({"citas": [cv.model_dump(mode="json")]}, Path("/no/existe"))
    assert linea.startswith(
        "Cita con alerta, sin marca en los .docx: Sentencia T-200 de 2022 (radicado T-7493956), con ponencia del Magistrado José Fernando Reyes Cuartas (c3)."
    )


def test_la_cita_con_alerta_lleva_su_motivo_sin_el_pasaje_cercano_y_con_la_url():
    cv = CitaVerificada(
        id="c3", sentencia_original="T-200/22", sentencia_norm="T-200/22", tipo="T", numero=200, anio=2022,
        texto_citado="x", en_dataset=True, mp_dataset="José Fernando Reyes Cuartas", pagina_ok=True, cobertura=0.7,
        estado="alerta", url="https://www.corteconstitucional.gov.co/relatoria/2022/T-200-22.htm",
        motivos=[
            "Solo el 70% del texto citado aparece literalmente en la sentencia T-200/22; se exige al menos el 80%. Compárelo con la relatoría.",
            "La cita agrega «zzz10», «zzz25», que no está en la fuente.",
            "El pasaje más cercano en la sentencia T-200/22 dice textualmente: «otro texto». Si lo usa, cópielo sin ningún cambio.",
            citas_real.PREFIJO_REGLA + " una regla.",
        ],
    )
    (linea,) = expediente._pendientes_de_citas({"citas": [cv.model_dump(mode="json")]}, Path("/no/existe"))
    assert linea == (
        "Cita con alerta, sin marca en los .docx: Sentencia T-200 de 2022, con ponencia del Magistrado José Fernando Reyes Cuartas (c3). "
        "Solo el 70% del texto citado aparece literalmente en la sentencia T-200/22; se exige al menos el 80%. Compárelo con la relatoría. "
        "La cita agrega «zzz10», «zzz25», que no está en la fuente. "
        "Compárela con la relatoría (https://www.corteconstitucional.gov.co/relatoria/2022/T-200-22.htm) antes de firmar."
    )


def test_una_cita_con_alerta_por_falta_de_relatoria_no_se_anuncia_como_sin_marca_porque_ya_la_lleva(tmp_path):
    estado = construir_estado()
    estado["citas"][1].update(relatoria="inaccesible", pagina_ok=False, cobertura=None, url="https://example.test/SU082-95.htm")
    expediente.generar_final(tmp_path, estado, Config())

    assert not [p for p in _seccion_pendientes_del_informe(tmp_path) if p.startswith("Cita con alerta")]
    fallo = next((tmp_path / "salidas" / PRINCIPAL).glob("003Fallo*.docx"))
    assert any("cita sin verificar contra la relatoría" in marca for marca in expediente._faltas_en(fallo))
    datos = json.loads((tmp_path / "salidas" / PRINCIPAL / "fallo.vista.json").read_text(encoding="utf-8"))
    por_id = {c["id"]: c for c in datos["citas"]}
    assert por_id["c2"]["estado"] == "revisar" and por_id["c2"]["sin_relatoria"] is True
    assert "sin_relatoria" not in por_id["c1"] and "sin_relatoria" not in por_id["c3"]


def test_la_vista_no_marca_sin_relatoria_en_una_cita_con_alerta_cuya_pagina_si_se_leyo(tmp_path):
    expediente.generar_final(tmp_path, construir_estado(), Config())
    datos = json.loads((tmp_path / "salidas" / PRINCIPAL / "fallo.vista.json").read_text(encoding="utf-8"))
    assert all("sin_relatoria" not in c for c in datos["citas"])


def test_sin_la_vista_del_fallo_se_listan_todas_las_citas_con_alerta(tmp_path):
    estado = _con_cita_con_alerta_sin_usar(construir_estado())
    lineas = expediente._pendientes_de_citas(estado, tmp_path)
    assert [linea.split("(c")[1][:1] for linea in lineas] == ["2", "4"]


def test_un_motivo_larguisimo_de_una_cita_con_alerta_se_recorta():
    cv = CitaVerificada(id="c9", sentencia_original="T-1/92", estado="alerta", texto_citado="x", motivos=["palabra " * 200])
    texto = expediente._motivo_de_alerta(cv)
    assert len(texto) <= expediente.MAX_CHARS_MOTIVO_ALERTA and texto.endswith("…")


def test_faltas_del_docx_cubre_cuerpo_tablas_anidadas_encabezado_y_pie(tmp_path):
    doc = Document()
    doc.add_paragraph("Sin marcador ⟦otra cosa⟧ ni nada.")
    partido = doc.add_paragraph()
    partido.add_run("Texto ⟦FALTA: nom")
    partido.add_run("bre⟧ y más")
    doc.add_paragraph("repetido ⟦FALTA: nombre⟧")
    celda = doc.add_table(rows=1, cols=2).cell(0, 1)
    celda.text = "⟦FALTA: en tabla⟧"
    celda.add_table(rows=1, cols=1).cell(0, 0).text = "⟦FALTA: tabla anidada⟧"
    seccion = doc.sections[0]
    seccion.header.paragraphs[0].text = "⟦FALTA: encabezado⟧"
    seccion.footer.paragraphs[0].text = "⟦FALTA: pie⟧"
    ruta = tmp_path / "d.docx"
    doc.save(ruta)
    assert expediente._faltas_en(ruta) == [
        "⟦FALTA: nombre⟧",
        "⟦FALTA: en tabla⟧",
        "⟦FALTA: tabla anidada⟧",
        "⟦FALTA: encabezado⟧",
        "⟦FALTA: pie⟧",
    ]
    vacio = tmp_path / "v.docx"
    Document().save(vacio)
    assert expediente._faltas_en(vacio) == []


def _decision(**cambios) -> Decision:
    return Decision.model_validate({**DECISION, **cambios})


def test_pendientes_fijos_completo_no_lista_nada():
    assert expediente._pendientes_fijos(_decision(fecha_fallo="2026-10-20"), ingesta_sintetica(), True, "2026-10-20") == []


def test_pendientes_fijos_fecha_por_defecto_y_oficio():
    ing = ingesta_sintetica()
    [con_oficio] = expediente._pendientes_fijos(_decision(fecha_oficio="2026-10-21"), ing, True, "2026-11-04")
    [sin_oficio] = expediente._pendientes_fijos(_decision(), ing, True, "2026-11-04")
    assert con_oficio == "Fecha del fallo: no se indicó; se usó la fecha de hoy (4 de noviembre de 2026)."
    assert sin_oficio == con_oficio + " El oficio a la Corte Constitucional usa la misma fecha."


def _escribir_auto(carpeta, **datos):
    (carpeta / "auto.json").write_text(json.dumps(datos), encoding="utf-8")


def test_leer_auto_descarta_las_fechas_fuera_de_la_politica_y_conserva_lo_demas(tmp_path):
    assert expediente.leer_auto(tmp_path) is None
    _escribir_auto(tmp_path, fecha="0026-10-08", fecha_reparto="9999-12-31", firmante="Ana")
    auto = expediente.leer_auto(tmp_path)
    assert (auto.fecha, auto.fecha_reparto, auto.firmante) == (None, None, "Ana")
    _escribir_auto(tmp_path, fecha="2026-10-08", fecha_reparto=" 2026-10-07 ")
    auto = expediente.leer_auto(tmp_path)
    assert (auto.fecha, auto.fecha_reparto) == ("2026-10-08", "2026-10-07")
    _escribir_auto(tmp_path, fecha=20261008, fecha_reparto="xx")
    assert expediente.leer_auto(tmp_path) == DatosAuto()


def test_un_auto_guardado_con_fechas_absurdas_se_vuelve_a_derivar_del_acta(tmp_path):
    md = ingesta_sintetica().metadatos
    _escribir_auto(tmp_path, fecha="0026-10-08", fecha_reparto="0026-10-07", accionante="Otra Persona")
    efectivo = expediente.auto_efectivo(tmp_path, md)
    assert (efectivo.fecha, efectivo.fecha_reparto, efectivo.accionante) == ("2026-10-06", "2026-10-05", "Otra Persona")


def test_el_auto_por_defecto_ignora_un_reparto_del_acta_fuera_de_rango():
    md = ingesta_sintetica().metadatos.model_copy(update={"fechas": Fechas(reparto_2a="0026-10-05")})
    auto = doc_auto.auto_por_defecto(md)
    assert auto.fecha is None and auto.fecha_reparto is None


def test_auto_con_cambios_suma_lo_guardado_y_conserva_las_fechas_explicitas(tmp_path):
    md = ingesta_sintetica().metadatos
    _escribir_auto(tmp_path, fecha="2026-10-14", firmante="Ana")
    nuevo = expediente.auto_con_cambios(tmp_path, md, {"fecha_reparto": "2026-10-09", "cargo_firmante": "Secretaria", "otro": "x"})
    assert (nuevo.fecha, nuevo.fecha_reparto, nuevo.firmante, nuevo.cargo_firmante) == ("2026-10-14", "2026-10-09", "Ana", "Secretaria")
    assert expediente.auto_con_cambios(tmp_path, md, {"fecha": "2026-10-05"}).fecha == "2026-10-05"
    assert expediente.auto_con_cambios(tmp_path, md, {"fecha": None}).fecha is None


def test_auto_con_cambios_rechaza_cada_fecha_con_su_motivo_y_el_campo(tmp_path):
    md = ingesta_sintetica().metadatos
    with pytest.raises(expediente.AutoInvalido) as e:
        expediente.auto_con_cambios(tmp_path, md, {"fecha": "0001-01-01", "fecha_reparto": "20266-10-07"})
    assert e.value.errores == [
        {"campo": "auto.fecha", "mensaje": "El año de la fecha del auto debe estar entre 2000 y 2100 (indicó 0001)."},
        {"campo": "auto.fecha_reparto", "mensaje": "El año de la fecha de reparto debe estar entre 2000 y 2100 (indicó 20266)."},
    ]
    assert str(e.value) == " ".join(x["mensaje"] for x in e.value.errores)


def test_auto_con_cambios_rechaza_un_auto_anterior_al_reparto_del_acta_o_al_editado(tmp_path):
    md = ingesta_sintetica().metadatos
    con_acta = "La fecha del auto (1 de octubre de 2026) no puede ser anterior a la fecha de reparto (5 de octubre de 2026)."
    with pytest.raises(expediente.AutoInvalido) as e:
        expediente.auto_con_cambios(tmp_path, md, {"fecha": "2026-10-01"})
    assert e.value.errores == [{"campo": "auto.fecha", "mensaje": con_acta}]
    with pytest.raises(expediente.AutoInvalido) as e:
        expediente.auto_con_cambios(tmp_path, md, {"fecha": "2026-10-08", "fecha_reparto": "2026-10-20"})
    assert e.value.errores[0]["mensaje"].endswith("fecha de reparto (20 de octubre de 2026).")
    _escribir_auto(tmp_path, fecha="2026-10-08")
    with pytest.raises(expediente.AutoInvalido):
        expediente.auto_con_cambios(tmp_path, md, {"fecha_reparto": "2026-10-20"})
    assert expediente.auto_con_cambios(tmp_path, md, {"fecha_reparto": "2026-10-08"}).fecha_reparto == "2026-10-08"
    sin_acta = md.model_copy(update={"fechas": Fechas()})
    assert expediente.auto_con_cambios(tmp_path, sin_acta, {"fecha": "2026-10-01"}).fecha == "2026-10-01"


def test_auto_con_cambios_no_traga_los_errores_que_no_son_de_fechas(tmp_path):
    with pytest.raises(ValidationError):
        expediente.auto_con_cambios(tmp_path, ingesta_sintetica().metadatos, {"accionante": 7})


def test_pendientes_fijos_anota_la_fecha_dudosa_que_eligio_el_juez():
    ing = ingesta_sintetica()
    decision = _decision(fecha_fallo="2026-09-30", fecha_oficio="2026-09-29")
    assert expediente._pendientes_fijos(decision, ing, True, "2026-09-30", date(2026, 11, 4)) == [
        "La fecha del fallo (30 de septiembre de 2026) es anterior a la fecha de reparto (5 de octubre de 2026): revise que sea correcta.",
        "La fecha del oficio (29 de septiembre de 2026) es anterior a la fecha del fallo (30 de septiembre de 2026): revise que sea correcta.",
    ]
    [futura] = expediente._pendientes_fijos(_decision(fecha_fallo="2026-11-05"), ing, True, "2026-11-05", date(2026, 11, 4))
    assert futura.startswith("La fecha del fallo (5 de noviembre de 2026) es posterior a hoy (4 de noviembre de 2026)")


def test_pendientes_fijos_formato_solo_si_se_genera():
    ing = ingesta_sintetica()
    base = _decision(fecha_fallo="2026-10-20")
    assert expediente._pendientes_fijos(base, ing, True, "2026-10-20") == []
    assert expediente._pendientes_fijos(base.model_copy(update={"generar_formato": True}), ing, True, "2026-10-20") == [
        "Formato de calidad: se generó sin puntajes ni motivación; los completa quien evalúa."
    ]


@pytest.mark.parametrize(
    ("valor", "mensaje"),
    [
        ("", MSG_DECIDIDO_POR_VACIO),
        ("  ", MSG_DECIDIDO_POR_VACIO),
        ("John Doe", MSG_DECIDIDO_POR_PLACEHOLDER),
        ("caso_sintetico", MSG_DECIDIDO_POR_PLACEHOLDER),
        ("Prueba", MSG_DECIDIDO_POR_PLACEHOLDER),
    ],
)
def test_pendientes_fijos_decidido_por_vacio_o_de_prueba(valor, mensaje):
    decision = _decision(decidido_por=valor, fecha_fallo="2026-10-20")
    assert expediente._pendientes_fijos(decision, ingesta_sintetica(), True, "2026-10-20") == [mensaje]


def test_pendientes_fijos_acta_ausente_por_documento_o_por_ingesta():
    decision = _decision(fecha_fallo="2026-10-20")
    esperado = [
        "Acta de reparto de segunda instancia: no se encontró; el expediente se generó sin ella "
        "y la numeración empieza en 002."
    ]
    assert expediente._pendientes_fijos(decision, ingesta_sintetica(), False, "2026-10-20") == esperado
    ing = ingesta_sintetica()
    ing.esperados_faltantes = ["acta_reparto_2a"]
    assert expediente._pendientes_fijos(decision, ing, True, "2026-10-20") == esperado
    ing.esperados_faltantes = ["auto_admisorio"]
    assert expediente._pendientes_fijos(decision, ing, True, "2026-10-20") == []


def test_pendientes_fijos_documentos_revisar_y_ajenos():
    ing = ingesta_sintetica()
    ing.documentos += [
        _doc_extra("1a-050", "CartaAlJuzgado.pdf"),
        _doc_extra("1a-051", "Escaneo.pdf", ruido=True),
        _doc_extra("1a-052", "OtroCaso.pdf"),
        _doc_extra("1a-053", "OtroCasoRevisado.pdf"),
    ]
    ing.docs_revisar = ["1a-050", "1a-051", "1a-053", "9z-999"]
    ing.docs_ajenos = ["1a-052", "1a-053"]
    assert expediente._pendientes_fijos(_decision(fecha_fallo="2026-10-20"), ing, True, "2026-10-20") == [
        "Documento para revisar incluido en el análisis con una marca de advertencia: CartaAlJuzgado.pdf.",
        "Documento para revisar excluido del análisis: Escaneo.pdf.",
        "Documento para revisar excluido del análisis: OtroCasoRevisado.pdf.",
        "Documento para revisar excluido del análisis: 9z-999.",
        "Documento ajeno excluido del análisis: OtroCaso.pdf.",
        "Documento ajeno excluido del análisis: OtroCasoRevisado.pdf.",
    ]


@pytest.mark.parametrize("variante", ["ajeno", "revisar", "ruido"])
def test_acta_no_confiable_no_se_copia_ni_ocupa_el_001(tmp_path, monkeypatch, variante):
    def ajustar(ing):
        acta = next(d for d in ing.documentos if d.rol == "acta_reparto_2a")
        if variante == "ajeno":
            ing.docs_ajenos = [acta.doc_id]
        elif variante == "revisar":
            ing.docs_revisar = [acta.doc_id]
        else:
            acta.ruido = True

    vistos = _capturar_pendientes(monkeypatch)
    carpeta = _caso(tmp_path, monkeypatch, con_acta=True, ajustar=ajustar)
    assert api.nuevo(carpeta)["salidas"] == [f"{PRINCIPAL}/002AutoAsumeSegunda202600001.docx"]
    api.iniciar(carpeta)
    r = api.decidir(carpeta, {**DECISION, "fecha_fallo": "2026-10-20"})
    assert r["estado"] == "terminado", r["error"]
    assert not any("ActaRepartoSegunda" in s for s in r["salidas"])
    assert f"{PRINCIPAL}/003FalloSegunda202600001.docx" in r["salidas"]
    [pendientes] = vistos
    assert any(p.startswith("Acta de reparto de segunda instancia: no se encontró") for p in pendientes)


def test_informe_lista_pendientes_y_valores_por_defecto(tmp_path, monkeypatch):
    def ajustar(ing):
        ing.documentos += [_doc_extra("1a-050", "CartaAlJuzgado.pdf"), _doc_extra("1a-052", "OtroCaso.pdf")]
        ing.docs_revisar = ["1a-050"]
        ing.docs_ajenos = ["1a-052"]

    monkeypatch.setattr(termino, "hoy", lambda: date(2026, 11, 4))
    vistos = _capturar_pendientes(monkeypatch)
    carpeta = _caso(tmp_path, monkeypatch, con_acta=False, ajustar=ajustar)
    api.nuevo(carpeta)
    api.iniciar(carpeta)
    decision = {**DECISION, "generar_formato": True, "decidido_por": "caso_sintetico"}
    r = api.decidir(carpeta, decision)
    assert r["estado"] == "terminado", r["error"]

    [pendientes] = vistos
    fijos = [
        "Fecha del fallo: no se indicó; se usó la fecha de hoy (4 de noviembre de 2026)."
        " El oficio a la Corte Constitucional usa la misma fecha.",
        "Formato de calidad: se generó sin puntajes ni motivación; los completa quien evalúa.",
        MSG_DECIDIDO_POR_PLACEHOLDER,
        "Acta de reparto de segunda instancia: no se encontró; el expediente se generó sin ella "
        "y la numeración empieza en 002.",
        "Documento para revisar incluido en el análisis con una marca de advertencia: CartaAlJuzgado.pdf.",
        "Documento ajeno excluido del análisis: OtroCaso.pdf.",
    ]
    assert pendientes[: len(fijos)] == fijos
    faltas = pendientes[len(fijos) :]
    esperadas = [
        "003FalloSegunda202600001.docx: ⟦FALTA: juzgado a quo⟧",
        "004FormatoCalificacion202600001.docx: ⟦FALTA: fecha de admisión⟧",
        "NotificacionFalloPartes.docx: ⟦FALTA: destinatarios⟧",
    ]
    posiciones = [faltas.index(e) for e in esperadas]
    assert posiciones == sorted(posiciones)
    assert all(": ⟦FALTA" in f for f in faltas)
    assert not any(f.startswith(("previo.docx", "informe_verificacion.docx")) for f in faltas)
    assert len(pendientes) == len(set(pendientes))
    assert _seccion_pendientes_del_informe(carpeta) == pendientes


def test_informe_completo_solo_lista_los_marcadores_de_los_documentos(tmp_path, monkeypatch):
    vistos = _capturar_pendientes(monkeypatch)
    carpeta = _caso(tmp_path, monkeypatch, con_acta=True)
    api.nuevo(carpeta)
    api.iniciar(carpeta)
    r = api.decidir(carpeta, {**DECISION, "fecha_fallo": "2026-10-20"})
    assert r["estado"] == "terminado", r["error"]
    [pendientes] = vistos
    assert all(": ⟦FALTA" in p for p in pendientes)


def test_pendientes_no_incluyen_el_borrador_previo(tmp_path, monkeypatch):
    vistos = _capturar_pendientes(monkeypatch)
    carpeta = _caso(tmp_path, monkeypatch, con_acta=True)
    api.nuevo(carpeta)
    api.iniciar(carpeta)
    previo = Document()
    previo.add_paragraph("⟦FALTA: solo en el previo⟧")
    previo.save(carpeta / "salidas" / "trabajo" / "previo.docx")
    r = api.decidir(carpeta, {**DECISION, "fecha_fallo": "2026-10-20"})
    assert r["estado"] == "terminado", r["error"]
    [pendientes] = vistos
    assert not any("solo en el previo" in p for p in pendientes)
