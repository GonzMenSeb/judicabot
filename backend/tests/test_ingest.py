from __future__ import annotations

import os
import sys
import threading
import time
import types
import unicodedata
from pathlib import Path

import pytest
from docx import Document
from pypdf import PdfWriter
from rendimiento import escalar

from tutela2 import eventos, ingest
from tutela2.config import Config
from tutela2.documentos.correos import destinatarios_propuestos
from tutela2.ingest import (
    ROLES_ESPERADOS,
    ROLES_OBLIGATORIOS,
    extraer_cuis,
    fechas_en,
    ingerir,
    reaplicar,
    texto_para_llm,
)
from tutela2.models import Doc, Ingesta, Pagina

CUI = "05001408803320270000100"
OTRO_CUI = "76001310300820150054300"

ACTA = """\
                         ACTA INDIVIDUAL DE REPARTO                          Fecha: 27/03/2027 3:30:10 p. m.
NÚMERO RADICACIÓN:
                                   {rad}  CLASE PROCESO: {clase} NÚMERO DESPACHO: 003
        TIPO ID          IDENTIFICACIÓN                    NOMBRE                APELLIDO                  PARTE
                                                  ENTIDAD DE PRUEBA S.A. DE MEDELLIN                    DEMANDADO/INDICIADO/CAUS
                                                                                                        ANTE
CÉDULA DE CIUDADANIA                      12345678 MARIA                   PRUEBA UNO                    DEMANDANTE/ACCIONANTE
NIT                                       80000000019 OTRA EMPRESA DE PRUEBA                             DEMANDADO/INDICIADO/CAUS
"""

ESCRITO = "Medellín, 9 de febrero de 2027\nSeñor JUEZ CONSTITUCIONAL (REPARTO)\nACCIÓN DE TUTELA\nAccionante: MARIA PRUEBA\nHECHOS\n1. Algo ocurrió.\nPRETENSIONES\nSolicito amparo.\n"

ADMISORIO = (
    f"CONSTANCIA. Señora Juez, se recibió la acción de tutela.\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL\n"
    f"Medellín, veintitrés (23) de febrero de dos mil veintisiete (2027)\nRadicado: {CUI}\nSE ADMITE la presente acción de tutela. Notifíquese.\n"
)


def fallo(nombre_juzgado: str, cui: str = CUI) -> str:
    cabecera = (
        f"{nombre_juzgado}\nMedellín, doce (12) de marzo de dos mil veintisiete (2027)\nRadicado {cui}\n"
        "Accionante MARIA PRUEBA. Acción de tutela. ANTECEDENTES. CONSIDERACIONES. Competencia. RESUELVE: PRIMERO. Niega el amparo.\n"
    )
    return "\f".join([cabecera] + ["relleno de la providencia " * 100] * 5)


FALLO = fallo(
    "JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIONES DE CONTROL DE GARANTÍAS DE MEDELLÍN"
)

IMPUGNACION = "Outlook Radicación de impugnación a la sentencia\nDesde Maria Prueba <maria@correo.com>\nFecha Lun 2027-03-22 09:05\nPara Juzgado 33 <pmpal33med@cendoj.ramajudicial.gov.co>\nAdjunto escrito.\n"

CONCEDE = f"JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nMedellín, veintisiete (27) de marzo de dos mil veintisiete (2027)\nRadicado: {CUI}\nConcédase la impugnación interpuesta.\n"

NOTIFICA = "Outlook Comunicación de la sentencia\nDesde Juzgado 33 Penal Municipal <pmpal33med@cendoj.ramajudicial.gov.co>\nFecha Mié 2027-03-17 15:20\nPara Maria <maria@correo.com>\nCordial saludo.\n"

P1 = "01PrimeraInstancia/C01Principal/"
P2 = "02SegundaInstancia/C01Principal/"


def escribir(base: Path, rel: str, texto: str) -> Path:
    ruta = base / "insumos" / rel
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8")
    return ruta


def pdf_en_blanco(ruta: Path, paginas: int = 1) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    w = PdfWriter()
    for _ in range(paginas):
        w.add_blank_page(width=200, height=200)
    with ruta.open("wb") as f:
        w.write(f)


def por_nombre(ing: Ingesta, nombre: str):
    return next(d for d in ing.documentos if d.nombre == nombre)


@pytest.mark.parametrize(
    "texto,esperados",
    [
        ("Radicado 05001 40 88 033 2027 00123 00", ["05001408803320270012300"]),
        ("Radicado: 050014088033 2027-00123 00", ["05001408803320270012300"]),
        ("050014088034-2027-00456-00", ["05001408803420270045600"]),
        ("05001408803320270012301", ["05001408803320270012301"]),
        ("05001 40 09 035 2027 00789 00​​", ["05001400903520270078900"]),
        ("radicado 050014009035202700789", []),
        ("050014088034-2027-00456", []),
        ("12 050014088034-2027-00456-00", []),
        ("050014088033202700123000", []),
        ("0b7c1d44-5e21-4a9f-9c3d-12ab34cd56ef 7113920", []),
        (
            "05001408803320270012300 y 05001408803320270012301",
            ["05001408803320270012300", "05001408803320270012301"],
        ),
    ],
)
def test_extraer_cuis(texto, esperados):
    assert extraer_cuis(texto) == esperados


@pytest.mark.parametrize(
    "texto,iso",
    [
        (
            "Medellín, treinta (30) de abril de dos mil veintisiete (2.027)",
            "2027-04-30",
        ),
        (
            "Medellín, doce (12) de marzo de dos mil veintisiete (2027)",
            "2027-03-12",
        ),
        ("veinte (20) de enero de 2027, a las 10:12", "2027-01-20"),
        ("Cali, 7 de mayo de 2027", "2027-05-07"),
        ("viernes, 14 de mayo de 2027", "2027-05-14"),
        ("Fecha: 11/05/2027 9:15:30 a. m.", "2027-05-11"),
        ("Fecha Mar 4/05/2027 7:45 AM", "2027-05-04"),
        ("Fecha Vie 2027-05-21 13:50", "2027-05-21"),
        ("el 31 de febrero de 2027", None),
        ("29/9/27, 14:09", None),
        ("RAD 2027-00530", None),
    ],
)
def test_fechas_en(texto, iso):
    halladas = fechas_en(texto)
    assert (halladas[0][1] if halladas else None) == iso


def test_es_certificado_exige_encabezado_y_marcas():
    cert = "Cámara de Comercio de Ciudad Prueba\nSede Virtual\nCERTIFICADO DE EXISTENCIA Y REPRESENTACIÓN LEGAL\nCÓDIGO DE VERIFICACIÓN: X"
    mencion = "Se aportó como prueba el certificado de existencia y representación legal de la sociedad accionada."
    sin_marcas = "CERTIFICADO DE EXISTENCIA Y REPRESENTACIÓN LEGAL de la sociedad"
    assert ingest._es_certificado(cert)
    assert not ingest._es_certificado(mencion)
    assert not ingest._es_certificado(sin_marcas)
    assert not ingest._es_certificado("x" * 400 + cert)


def test_partes_tabla_acta():
    acc, dem = ingest._partes_tabla(ACTA)
    assert acc == ["MARIA PRUEBA UNO"]
    assert dem == ["ENTIDAD DE PRUEBA S.A. DE MEDELLIN", "OTRA EMPRESA DE PRUEBA"]


def test_partes_etiquetas():
    texto = "Accionante: ANA PRUEBA\nAccionado   EMPRESA UNO S.A.\nVinculado: OTRA S.A.\nAccionado\n"
    acc, dem = ingest._partes_etiquetas(texto)
    assert acc == ["ANA PRUEBA"]
    assert dem == ["EMPRESA UNO S.A."]


def caso_sintetico(base: Path, con_acta_2a: bool = True) -> None:
    escribir(base, P1 + "001ActaReparto.txt", ACTA.format(rad=CUI, clase="TUTELA"))
    escribir(base, P1 + "002Escrito.txt", ESCRITO)
    escribir(base, P1 + "003Admite.txt", ADMISORIO)
    escribir(base, P1 + "004Fallo.txt", FALLO)
    escribir(base, P1 + "005Correo.txt", IMPUGNACION)
    escribir(base, P1 + "006Concede.txt", CONCEDE)
    escribir(base, P1 + "007NotificaFallo.txt", NOTIFICA)
    if con_acta_2a:
        escribir(
            base,
            P1 + "008Acta.txt",
            ACTA.format(rad=CUI[:21] + "01", clase="IMPUGNACIÓN TUTELA"),
        )
    escribir(
        base,
        P1 + "030Ajeno.txt",
        f"Constancia de otro trámite, radicado {OTRO_CUI}\n" + "a" * 60,
    )
    escribir(
        base,
        P1 + "031Copia.txt",
        "Documento sin radicado, texto de prueba. " + "hechos " * 20,
    )
    escribir(
        base,
        P1 + "031CopiaMemorial.txt",
        "Documento sin radicado, texto de prueba. " + "hechos " * 20,
    )
    cert = (
        "Cámara de Comercio de Ciudad Prueba\nCERTIFICADO DE EXISTENCIA Y REPRESENTACIÓN LEGAL\nCÓDIGO DE VERIFICACIÓN: ABC\n"
        + "datos " * 10
    )
    escribir(
        base,
        P1 + "009RespuestaEmpresa.txt",
        "Contestación de la empresa. " + "defensa " * 20 + ("\f" + cert) * 3,
    )
    escribir(base, P1 + "010SoloCertificado.txt", "\f".join([cert] * 3))
    escribir(
        base, P2 + "001AutoAsume.txt", f"Radicado {CUI}. Texto que no debe filtrarse."
    )
    escribir(base, P2 + "003FalloSegunda.txt", "Dato SOLO_EN_EL_FALLO " + "r" * 40)


def test_ingesta_sintetica(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    m = ing.metadatos
    assert (m.cui_1a, m.cui_2a) == (CUI, CUI[:21] + "01")
    assert m.accionante == "MARIA PRUEBA UNO"
    assert m.accionadas == [
        "ENTIDAD DE PRUEBA S.A. DE MEDELLIN",
        "OTRA EMPRESA DE PRUEBA",
    ]
    f = m.fechas
    assert (
        f.admision,
        f.fallo_a_quo,
        f.notificacion_fallo,
        f.impugnacion,
        f.concesion_impugnacion,
        f.reparto_2a,
    ) == (
        "2027-02-23",
        "2027-03-12",
        "2027-03-17",
        "2027-03-22",
        "2027-03-27",
        "2027-03-27",
    )
    roles = {d.nombre: d.rol for d in ing.documentos}
    assert (
        roles["001ActaReparto.txt"] == "acta_reparto_1a"
        and roles["008Acta.txt"] == "acta_reparto_2a"
    )
    assert (
        roles["002Escrito.txt"] == "escrito_tutela"
        and roles["003Admite.txt"] == "auto_admisorio"
    )
    assert (
        roles["004Fallo.txt"] == "fallo_a_quo"
        and roles["005Correo.txt"] == "impugnacion"
    )
    assert (
        roles["006Concede.txt"] == "auto_concede_impugnacion"
        and roles["007NotificaFallo.txt"] == "notificacion"
    )
    assert all(
        d.instancia == "1a" and d.evidencia and d.rol_origen == "contenido"
        for d in ing.documentos
    )
    assert ing.faltantes == [] and ing.esperados_faltantes == []


def test_instancia_por_carpeta_y_ignorados(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    assert ing.ignorados == ["02SegundaInstancia"]
    assert any("02SegundaInstancia" in a for a in ing.alertas)
    assert not any("02SegundaInstancia" in d.ruta for d in ing.documentos)
    assert not any(d.rol == "producto_despacho" for d in ing.documentos)
    assert "SOLO_EN_EL_FALLO" not in texto_para_llm(
        ing
    ) and "no debe filtrarse" not in texto_para_llm(ing)


def test_carpeta_del_caso_con_segunda_mal_escrita(tmp_path):
    escribir(tmp_path, "05001/01PrimeraInstancia/002Escrito.txt", ESCRITO)
    escribir(tmp_path, "05001/02SegundaInstacia/001Algo.txt", "x" * 50)
    escribir(tmp_path, "05001/Segunda/001Algo.txt", "x" * 50)
    ing = ingerir(tmp_path, Config())
    assert [d.nombre for d in ing.documentos] == ["002Escrito.txt"]
    assert ing.ignorados == ["05001/02SegundaInstacia", "05001/Segunda"]


def test_nombre_del_archivo_no_decide_la_instancia(tmp_path):
    escribir(
        tmp_path, P1 + "001ActaRepartoSegunda.txt", ACTA.format(rad=CUI, clase="TUTELA")
    )
    ing = ingerir(tmp_path, Config())
    d = ing.documentos[0]
    assert d.instancia == "1a" and d.rol == "acta_reparto_1a"


def test_acta_de_segunda_ya_no_es_obligatoria(tmp_path):
    caso_sintetico(tmp_path, con_acta_2a=False)
    ing = ingerir(tmp_path, Config())
    assert ROLES_OBLIGATORIOS == ("escrito_tutela", "fallo_a_quo", "impugnacion")
    assert ing.faltantes == [] and ing.completo
    assert ing.esperados_faltantes == ["acta_reparto_2a"]
    assert ing.metadatos.fechas.reparto_2a is None


def test_ajenos_y_duplicados(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    ajeno = por_nombre(ing, "030Ajeno.txt")
    assert ing.docs_ajenos == [ajeno.doc_id]
    assert por_nombre(ing, "006Concede.txt").doc_id not in ing.docs_ajenos
    assert por_nombre(ing, "031Copia.txt").doc_id not in ing.docs_ajenos
    copia = por_nombre(ing, "031CopiaMemorial.txt")
    assert copia.ruido and copia.motivo_ruido.startswith("Duplicado exacto de ")
    assert not por_nombre(ing, "031Copia.txt").ruido
    contestacion = por_nombre(ing, "009RespuestaEmpresa.txt")
    assert [p.ruido for p in contestacion.paginas] == [
        False,
        True,
        True,
        True,
    ] and not contestacion.ruido
    solo = por_nombre(ing, "010SoloCertificado.txt")
    assert solo.ruido and "Certificado" in solo.motivo_ruido
    texto = texto_para_llm(ing, max_chars=100000)
    assert (
        "030Ajeno" not in texto
        and "031CopiaMemorial" not in texto
        and "010SoloCertificado" not in texto
    )
    assert (
        "CÓDIGO DE VERIFICACIÓN" not in texto and "Contestación de la empresa" in texto
    )


def test_documento_obligatorio_nunca_se_excluye_como_ajeno(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "005Correo.txt",
        IMPUGNACION.replace("Adjunto escrito.", f"Radicado {OTRO_CUI}"),
    )
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "005Correo.txt")
    assert d.rol == "impugnacion" and d.doc_id not in ing.docs_ajenos
    assert any(d.doc_id in a and "revisar" in a for a in ing.alertas)
    assert ing.faltantes == []


def test_ajeno_solo_mira_las_dos_primeras_paginas(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "011Memorial.txt",
        "Memorial sin radicado. "
        + "x" * 40
        + f"\f{'y' * 40}\f{'z' * 40}\f Radicado {OTRO_CUI}",
    )
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "011Memorial.txt").doc_id not in ing.docs_ajenos


def test_faltantes_y_carpeta_vacia(tmp_path):
    escribir(tmp_path, P1 + "004Escrito.txt", ESCRITO)
    ing = ingerir(tmp_path, Config())
    assert ing.faltantes == ["fallo_a_quo", "impugnacion"]
    assert ing.esperados_faltantes == list(ROLES_ESPERADOS)
    assert not ing.completo and any("CUI" in a for a in ing.alertas)
    ing = ingerir(tmp_path / "otro", Config())
    assert (
        ing.faltantes == list(ROLES_OBLIGATORIOS)
        and ing.documentos == []
        and ing.alertas
    )


def test_alertas_son_lectura_mas_derivadas(tmp_path):
    caso_sintetico(tmp_path)
    (tmp_path / "insumos" / P1 / "foto.jpg").write_bytes(b"\xff\xd8")
    ing = ingerir(tmp_path, Config())
    assert any("foto.jpg" in a for a in ing.alertas_lectura)
    assert ing.alertas[: len(ing.alertas_lectura)] == ing.alertas_lectura
    assert len(ing.alertas) > len(ing.alertas_lectura)


def test_juzgado_a_quo_desde_el_fallo(tmp_path):
    caso_sintetico(tmp_path)
    m = ingerir(tmp_path, Config()).metadatos
    assert (
        m.juzgado_a_quo
        == "Juzgado Treinta y Tres Penal Municipal con Funciones de Control de Garantías de Medellín"
    )
    assert (
        m.juzgado_a_quo_numero,
        m.juzgado_a_quo_funcion,
        m.juzgado_a_quo_letras,
    ) == (33, "control_garantias", "Treinta y Tres")
    assert m.juzgado_a_quo_plural and not m.juzgado_a_quo_derivado


def test_juzgado_a_quo_singular_y_forma_con_numero(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "004Fallo.txt",
        fallo(
            "Juzgado Treinta y Tres (33) Penal Municipal con Función de Control de Garantías de Medellín"
        ),
    )
    m = ingerir(tmp_path, Config()).metadatos
    assert not m.juzgado_a_quo_plural and not m.juzgado_a_quo_derivado
    assert (
        m.juzgado_a_quo
        == "Juzgado Treinta y Tres Penal Municipal con Función de Control de Garantías de Medellín"
    )


@pytest.mark.parametrize(
    "singulares, plurales, esperado_plural",
    [(3, 1, False), (1, 3, True), (2, 2, False)],
)
def test_juzgado_a_quo_funcion_por_mayoria(
    tmp_path, singulares, plurales, esperado_plural
):
    caso_sintetico(tmp_path)
    base = "Juzgado Treinta y Tres Penal Municipal con {} de Control de Garantías de Medellín"
    menciones = ["Funciones"] * plurales + ["Función"] * singulares
    escribir(
        tmp_path,
        P1 + "004Fallo.txt",
        fallo("\n".join(base.format(x) for x in menciones)),
    )
    m = ingerir(tmp_path, Config()).metadatos
    assert m.juzgado_a_quo_plural is esperado_plural


def test_juzgado_a_quo_derivado_del_radicado_si_no_aparece(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "004Fallo.txt", fallo("JUZGADO 33 PENAL MUNICIPAL"))
    ing = ingerir(tmp_path, Config())
    assert (
        ing.metadatos.juzgado_a_quo_derivado
        and ing.metadatos.juzgado_a_quo_letras == "Treinta y Tres"
    )
    assert any("se deriva del radicado" in a for a in ing.alertas)


def test_juzgado_a_quo_discrepante_alerta(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "004Fallo.txt",
        fallo(
            "Juzgado Catorce Penal Municipal con Función de Control de Garantías de Medellín"
        ),
    )
    ing = ingerir(tmp_path, Config())
    assert (
        ing.metadatos.juzgado_a_quo_derivado
        and ing.metadatos.juzgado_a_quo_numero == 33
    )
    assert any("no coincide con el número del radicado" in a for a in ing.alertas)


@pytest.mark.parametrize(
    "mencion,motivo",
    [
        ("JUZGADO NOVENO PENAL MUNICIPAL DE CONTROL DE GARANTÍAS", None),
        ("JUZGADO 9º PENAL MUNICIPAL DE CONTROL DE GARANTÍAS", None),
        ("JUZGADO NOVENO (8) PENAL MUNICIPAL DE CONTROL DE GARANTÍAS", "entre paréntesis"),
        ("JUZGADO OCTAVO PENAL MUNICIPAL DE CONTROL DE GARANTÍAS", "no coincide con el número"),
        ("JUZGADO NOVENO PENAL MUNICIPAL DE CONOCIMIENTO", "función distinta"),
        ("JUZGADO NOVENO PENAL MUNICIPAL DE EJECUCIÓN", "no permite leer el nombre completo"),
        ("JUZGADO NOVENO PENAL DEL CIRCUITO DE CONTROL DE GARANTÍAS", "no se pudo identificar"),
        (None, "no hay fallo"),
    ],
)
def test_juzgado_variante_y_menciones_que_no_lo_acreditan(mencion, motivo):
    cui = "05001408800920260041200"
    docs = [Doc(doc_id="d1", ruta="fallo.txt", nombre="fallo.txt", instancia="1a", sha256="", rol="fallo_a_quo", paginas=[Pagina(n=1, texto=mencion)])] if mencion else []
    alertas = []
    datos = ingest._juzgado_a_quo(docs, cui, alertas)
    assert datos["juzgado_a_quo"] == "Juzgado Noveno Penal Municipal con Función de Control de Garantías de Medellín"
    assert datos["juzgado_a_quo_derivado"] == bool(motivo)
    if motivo:
        [aviso] = alertas
        assert motivo in aviso and "se deriva del radicado" in aviso and "Verifique el nombre" in aviso
    else:
        assert alertas == []


def test_reaplicar_cambia_roles_sin_releer(tmp_path):
    caso_sintetico(tmp_path, con_acta_2a=False)
    ing = ingerir(tmp_path, Config())
    nota = por_nombre(ing, "031Copia.txt")
    acta = por_nombre(ing, "001ActaReparto.txt")
    for f in (tmp_path / "insumos").rglob("*.txt"):
        f.unlink()
    nuevo = reaplicar(
        ing, {nota.doc_id: "acta_reparto_2a", acta.doc_id: "acta_reparto_1a"}
    )
    d = por_nombre(nuevo, "031Copia.txt")
    assert d.rol == "acta_reparto_2a" and d.rol_origen == "usuario" and d.evidencia
    assert por_nombre(nuevo, "001ActaReparto.txt").rol_origen == "contenido"
    assert nuevo.esperados_faltantes == []
    assert nuevo.documentos[0].paginas == ing.documentos[0].paginas
    assert por_nombre(
        ing, "031Copia.txt"
    ).rol != "acta_reparto_2a" and ing.esperados_faltantes == ["acta_reparto_2a"]


def test_reaplicar_recalcula_faltantes_y_metadatos(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    impug = por_nombre(ing, "005Correo.txt")
    quitado = reaplicar(ing, {impug.doc_id: "correo"})
    assert (
        quitado.faltantes == ["impugnacion"]
        and quitado.metadatos.fechas.impugnacion is None
    )
    restituido = reaplicar(quitado, {impug.doc_id: "impugnacion"})
    assert (
        restituido.faltantes == []
        and restituido.metadatos.fechas.impugnacion == "2027-03-22"
    )
    assert (
        restituido.ignorados == ing.ignorados
        and restituido.alertas_lectura == ing.alertas_lectura
    )
    assert Ingesta.model_validate(restituido.model_dump(mode="json")) == restituido


def test_reaplicar_conserva_el_rol_del_usuario_frente_a_un_ajeno(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    ajeno = por_nombre(ing, "030Ajeno.txt")
    nuevo = reaplicar(ing, {ajeno.doc_id: "impugnacion"})
    assert por_nombre(nuevo, "030Ajeno.txt").doc_id not in nuevo.docs_ajenos


def test_texto_para_llm_roles_y_truncado(tmp_path):
    escribir(tmp_path, P1 + "004Escrito.txt", ESCRITO + "a" * 500)
    escribir(tmp_path, P1 + "017Fallo.txt", FALLO)
    ing = ingerir(tmp_path, Config())
    solo_fallo = texto_para_llm(ing, {"fallo_a_quo"}, 100000)
    assert (
        solo_fallo.startswith("### DOC 1a-002 | fallo_a_quo | 017Fallo.txt")
        and "Escrito" not in solo_fallo
    )
    recortado = texto_para_llm(ing, None, 100)
    assert recortado.count("[... TRUNCADO ...]") == 2
    texto_para_llm(ing, None, 100)
    assert sum("truncado" in a for a in ing.alertas) == 2
    assert Ingesta.model_validate(ing.model_dump(mode="json")) == ing


def test_pdf_sin_texto_obligatorio_alerta_con_nombre_y_paginas(tmp_path):
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004EscritoTutela.pdf", paginas=2)
    ing = ingerir(tmp_path, Config(ocr=True, cache_dir=str(tmp_path / "cache")))
    d = por_nombre(ing, "004EscritoTutela.pdf")
    assert (
        d.rol == "escrito_tutela"
        and [p.sin_texto for p in d.paginas] == [True, True]
        and not any(p.ocr for p in d.paginas)
    )
    assert any("004EscritoTutela.pdf" in a and "1, 2" in a for a in ing.alertas)


def test_pdf_sin_texto_no_obligatorio_no_alerta_por_pagina(tmp_path):
    pdf_en_blanco(tmp_path / "insumos" / "anexo.pdf", paginas=2)
    ing = ingerir(tmp_path, Config(ocr=False))
    assert not any("sin texto" in a for a in ing.alertas)


def test_ocr_aplicado_cuando_esta_disponible(tmp_path, monkeypatch):
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004EscritoTutela.pdf", paginas=2)

    def falso_ocr(pdf, n, sha, dir_cache):
        return "texto leído por ocr " * 3 if n == 1 else ""

    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    monkeypatch.setattr(ingest, "_ocr_pagina", falso_ocr)
    ing = ingerir(tmp_path, Config(ocr=True, cache_dir=str(tmp_path / "cache")))
    p1, p2 = ing.documentos[0].paginas
    assert p1.ocr and not p1.sin_texto and p2.sin_texto and not p2.ocr
    assert not any("OCR no disponible" in a for a in ing.alertas)


def test_ocr_desactivado_no_lo_invoca(tmp_path, monkeypatch):
    pdf_en_blanco(tmp_path / "insumos" / "a.pdf")
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    monkeypatch.setattr(
        ingest, "_ocr_pagina", lambda *a: pytest.fail("no debía invocarse")
    )
    ing = ingerir(tmp_path, Config(ocr=False))
    assert ing.documentos[0].paginas[0].sin_texto


class _PaginaFalsa:
    def get_size(self):
        return (612, 792)

    def render(self, scale):
        return self

    def to_pil(self):
        return "imagen"

    def close(self):
        pass


def test_cache_de_ocr_por_sha_y_pagina(tmp_path, monkeypatch):
    llamadas: list[str] = []
    falso = types.SimpleNamespace(
        image_to_string=lambda imagen, lang, config=None, timeout=0: (
            llamadas.append(imagen),
            "  texto reconocido  ",
        )[1]
    )
    monkeypatch.setitem(sys.modules, "pytesseract", falso)
    cache = tmp_path / "ocr"
    assert (
        ingest._ocr_pagina([_PaginaFalsa()] * 2, 2, "abc", cache) == "texto reconocido"
    )
    assert (cache / "abc" / "2.txt").read_text(encoding="utf-8") == "texto reconocido"
    assert (
        ingest._ocr_pagina([_PaginaFalsa()] * 2, 2, "abc", cache) == "texto reconocido"
    )
    assert len(llamadas) == 1
    ingest._ocr_pagina([_PaginaFalsa()] * 2, 1, "abc", cache)
    ingest._ocr_pagina([_PaginaFalsa()] * 2, 2, "otro", cache)
    assert len(llamadas) == 3
    assert not list(cache.rglob("*.tmp"))


def test_ocr_usa_la_cache_al_releer(tmp_path, monkeypatch):
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004EscritoTutela.pdf", paginas=1)
    llamadas: list[str] = []
    falso = types.SimpleNamespace(
        image_to_string=lambda imagen, lang, config=None, timeout=0: (
            llamadas.append(imagen),
            "texto del ocr " * 4,
        )[1]
    )
    monkeypatch.setitem(sys.modules, "pytesseract", falso)
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    import pypdfium2

    monkeypatch.setattr(pypdfium2, "PdfDocument", lambda ruta: _PdfFalso())
    cfg = Config(ocr=True, cache_dir=str(tmp_path / "cache"))
    primera = ingerir(tmp_path, cfg)
    segunda = ingerir(tmp_path, cfg)
    assert primera.documentos[0].paginas[0].ocr and segunda.documentos[0].paginas[0].ocr
    assert len(llamadas) == 1


class _PdfFalso:
    def __getitem__(self, i):
        return _PaginaFalsa()

    def close(self):
        pass


def test_omp_thread_limit_solo_mientras_corre_el_pool(tmp_path, monkeypatch):
    escribir(tmp_path, P1 + "004Escrito.txt", ESCRITO)
    vistos: list[str | None] = []
    original = ingest._leer_documento

    def espia(*args):
        vistos.append(os.environ.get("OMP_THREAD_LIMIT"))
        return original(*args)

    monkeypatch.setattr(ingest, "_leer_documento", espia)
    monkeypatch.delenv("OMP_THREAD_LIMIT", raising=False)
    ingerir(tmp_path, Config())
    assert vistos == ["1"] and "OMP_THREAD_LIMIT" not in os.environ
    monkeypatch.setenv("OMP_THREAD_LIMIT", "4")
    ingerir(tmp_path, Config())
    assert os.environ["OMP_THREAD_LIMIT"] == "4"


def test_pypdf_si_no_hay_pdftotext(tmp_path, monkeypatch):
    pdf_en_blanco(tmp_path / "insumos" / "a.pdf", paginas=3)
    monkeypatch.setattr(ingest.shutil, "which", lambda nombre: None)
    ing = ingerir(tmp_path, Config(ocr=False))
    assert len(ing.documentos[0].paginas) == 3 and all(
        p.sin_texto for p in ing.documentos[0].paginas
    )


def test_fallo_en_docx_de_una_sola_pagina(tmp_path):
    caso_sintetico(tmp_path)
    ruta = tmp_path / "insumos" / P1 / "004Fallo.txt"
    ruta.unlink()
    doc = Document()
    for parrafo in FALLO.split("\f"):
        doc.add_paragraph(parrafo)
    doc.save(tmp_path / "insumos" / P1 / "004Fallo.docx")
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "004Fallo.docx")
    assert len(d.paginas) == 1 and d.rol == "fallo_a_quo"
    assert ing.faltantes == []


def test_pdf_corrupto_no_rompe(tmp_path):
    ruta = tmp_path / "insumos" / "01PrimeraInstancia" / "004EscritoTutela.pdf"
    ruta.parent.mkdir(parents=True)
    ruta.write_bytes(b"esto no es un pdf")
    ing = ingerir(tmp_path, Config())
    assert ing.documentos[0].paginas == []
    [alerta] = [a for a in ing.alertas if "No se pudo leer" in a]
    assert alerta.startswith("No se pudo leer «004EscritoTutela.pdf»: no es un PDF válido o está dañado")
    assert "Vuelva a descargarlo" not in alerta and "guárdelo de nuevo como PDF" in alerta
    assert str(tmp_path) not in alerta and "Stream" not in alerta and "1a-001" not in alerta
    assert ing.documentos[0].motivo_ilegible.startswith("no es un PDF válido")


def test_formatos(tmp_path):
    ruta = tmp_path / "insumos" / "01PrimeraInstancia" / "004EscritoTutela.docx"
    ruta.parent.mkdir(parents=True)
    doc = Document()
    doc.add_paragraph(
        "Primer párrafo del escrito, con texto suficiente. Señor JUEZ (REPARTO). ACCIÓN DE TUTELA. HECHOS. PRETENSIONES."
    )
    tabla = doc.add_table(rows=1, cols=2)
    tabla.rows[0].cells[0].text = "Accionante"
    tabla.rows[0].cells[1].text = "Persona de prueba"
    doc.save(ruta)
    (ruta.parent / "foto.jpg").write_bytes(b"\xff\xd8")
    (ruta.parent / ".DS_Store").write_bytes(b"x")
    ing = ingerir(tmp_path, Config())
    assert [d.nombre for d in ing.documentos] == ["004EscritoTutela.docx"]
    assert ing.documentos[0].rol == "escrito_tutela"
    assert (
        "Primer párrafo" in ing.documentos[0].texto()
        and "Accionante | Persona de prueba" in ing.documentos[0].texto()
    )
    assert any("foto.jpg" in a and "formato no soportado" in a for a in ing.alertas)


OFICIO_Y_SENTENCIA = (
    "Medellín, veintiuno (21) de agosto de dos mil veintisiete (2027)\n\nOficio No. 986\n"
    "Les adjunto el fallo de tutela.\n\f"
    "JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIONES DE CONTROL DE GARANTÍAS DE MEDELLÍN\n"
    f"Medellín, veinte (20) de agosto de dos mil veintisiete (2027)\nRadicado {CUI}\n"
    "Acción de tutela. ANTECEDENTES. CONSIDERACIONES. Competencia. RESUELVE: PRIMERO. Niega.\n"
)


def test_fecha_del_fallo_ignora_el_oficio_de_notificacion():
    assert ingest._fecha_encabezado(OFICIO_Y_SENTENCIA) == "2027-08-20"
    assert ingest._fecha_encabezado("Medellín, 3 de marzo de 2027\nTexto.") == "2027-03-03"


def oficio_largo(relleno: int, con_numeral: bool = False, encabezado: str = "Medellín, veinte (20) de agosto de dos mil veintisiete (2027)") -> str:
    """Oficio de notificación de `relleno` caracteres (con el espaciado de pdftotext -layout) y luego la sentencia."""
    lineas = ["Asunto:" + " " * 60 + "Notificación del fallo de tutela, radicado " + CUI] * (relleno // 110)
    if con_numeral:
        lineas.insert(2, "1. Copia del fallo de tutela.")
    return (
        "Medellín, veintiuno (21) de agosto de dos mil veintisiete (2027)\n\nOficio No. 986\n"
        + "\n".join(lineas)
        + "\nLes adjunto el fallo de tutela.\nAtentamente,\nSecretaría\n\f"
        + f"JUZGADO TREINTA Y TRES PENAL MUNICIPAL DE MEDELLÍN\n{encabezado}\nRadicado {CUI}\n"
        "Acción de tutela. ANTECEDENTES. CONSIDERACIONES. Competencia. RESUELVE: PRIMERO. Niega.\n"
    )


@pytest.mark.parametrize("con_numeral", [False, True])
@pytest.mark.parametrize("relleno", [200, 1600, 3000])
def test_fecha_del_fallo_tras_un_oficio_largo_no_es_la_del_oficio(relleno, con_numeral):
    assert ingest._fecha_encabezado(oficio_largo(relleno, con_numeral)) == "2027-08-20"


@pytest.mark.parametrize("relleno", [200, 1600, 3000])
def test_fecha_ilegible_tras_un_oficio_largo_queda_vacia_y_no_es_la_del_oficio(relleno):
    assert ingest._fecha_encabezado(oficio_largo(relleno, encabezado="Medellín, 20.VIII.2027")) is None


CUERPO_CON_FECHAS = (
    "\nRadicado: 05001408800920270012300\nHECHOS\nPrimero. La accionante sufrió una lesión y su médico tratante\n"
    "tratante, circunstancia que fue puesta en conocimiento del empleador el 20 de agosto de 2027.\n"
    "Según la accionante, el 15 de junio de 2027 se presentó la solicitud.\n20 de agosto de 2027 la accionante pidió.\n"
)


@pytest.mark.parametrize(
    "texto,iso",
    [
        ("Medellín, septiembre 28 de 2026", "2026-09-28"),
        ("28 de Septiembre del año 2026", "2026-09-28"),
        ("28 de sep de 2026", "2026-09-28"),
        ("28-sep-2026", "2026-09-28"),
        ("28 septiembre 2026", "2026-09-28"),
        ("veintiocho de septiembre de 2026", "2026-09-28"),
        ("28 de septiembre de dos mil veintiséis", "2026-09-28"),
        ("veintiocho de septiembre de dos mil veintiséis", "2026-09-28"),
        ("dos (2) de octubre de dos mil veintiséis", "2026-10-02"),
        ("treinta y uno (31) de octubre de dos mil veintiséis (2026)", "2026-10-31"),
        ("1º de octubre de 2026", "2026-10-01"),
        ("a los veintiocho (28) días del mes de septiembre de dos mil veintiséis (2026)", "2026-09-28"),
        ("a los 28 días del mes de septiembre de 2026", "2026-09-28"),
        ("septiembre veintiocho (28) de dos mil veintiséis (2026)", "2026-09-28"),
        ("31 de febrero de dos mil veintisiete", None),
        ("Decreto 2591 de 1991 y ley 100 de 1993", None),
        ("la sentencia T-760 de 2008", None),
    ],
)
def test_fechas_en_formatos_con_mes_en_letras(texto, iso):
    halladas = fechas_en(texto)
    assert (halladas[0][1] if halladas else None) == iso


@pytest.mark.parametrize(
    "encabezado,iso",
    [
        ("Medellín, veintiocho (28) de septiembre de dos mil veintiséis (2026)", "2026-09-28"),
        ("Medellín, 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín, septiembre 28 de 2026", "2026-09-28"),
        ("Medellín, 28 de Septiembre del año 2026", "2026-09-28"),
        ("Medellín, 28 de sep de 2026", "2026-09-28"),
        ("Medellín, 28-sep-2026", "2026-09-28"),
        ("Medellín, 28 septiembre 2026", "2026-09-28"),
        ("Medellín, veintiocho de septiembre de 2026", "2026-09-28"),
        ("Medellín, 28 de septiembre de dos mil veintiséis", "2026-09-28"),
        ("Medellín, dos (2) de octubre de dos mil veintiséis", "2026-10-02"),
        ("Medellín, veintiocho de septiembre de dos mil veintiséis", "2026-09-28"),
        ("Medellín, 1º de octubre de 2026", "2026-10-01"),
        ("Medellín, treinta y uno (31) de octubre de dos mil veintiséis (2026)", "2026-10-31"),
        ("Medellín, a los veintiocho (28) días del mes de septiembre de dos mil veintiséis (2026)", "2026-09-28"),
        ("Medellín, septiembre veintiocho (28) de dos mil veintiséis (2026)", "2026-09-28"),
        ("Medellín D.C., 28 de septiembre de 2026", "2026-09-28"),
        ("Bogotá D.C., 28 de septiembre de 2026", "2026-09-28"),
        ("Santiago de Cali, 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín (Antioquia), 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín, Antioquia, 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín - Antioquia, 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín, lun. 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín, martes 6 de octubre de 2026", "2026-10-06"),
        ("MEDELLÍN, septiembre 28 de 2026", "2026-09-28"),
        ("Medellín, 28/09/2026", "2026-09-28"),
        ("Medellín, 2026-09-28", "2026-09-28"),
        ("Medellín,   28 de septiembre de 2026", "2026-09-28"),  # sangrado de pdftotext -layout tras la coma
        ("Medellín," + " " * 40 + "veintiocho (28) de septiembre de dos mil veintiséis (2026)", "2026-09-28"),
        ("Medellín, lunes veintiocho (28) de septiembre de dos mil veintiséis (2026)", "2026-09-28"),
        ("Medellín, miércoles siete (7) de octubre de dos mil veintiséis (2026)", "2026-10-07"),
        ("Medellín, a veintiocho (28) de septiembre de dos mil veintiséis", "2026-09-28"),
        ("Medellín, martes, 6 de octubre de 2026", "2026-10-06"),
        ("Medellín, a 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín,   a 28 de septiembre de 2026", "2026-09-28"),  # sangrado de pdftotext -layout y luego «a»
        ("Medellín,    a veintiocho (28) de septiembre de dos mil veintiséis (2026)", "2026-09-28"),
        ("Medellín, Antioquia. 28 de septiembre de 2026", "2026-09-28"),
        ("San Pedro de los Milagros, 28 de septiembre de 2026", "2026-09-28"),
        ("veintiocho (28) de septiembre de dos mil veintiséis (2026)", "2026-09-28"),  # tras «SENTENCIA» en otro renglón
        ("Sentencia No. 12\nMedellín, 28 de septiembre de 2026", "2026-09-28"),
        ("Radicado 05001408800920270012300\nMedellín, 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín, 28 de septiembre de 2026            Radicado 05001408800920270012300", "2026-09-28"),
        ("Fecha: 28 de septiembre de 2026", "2026-09-28"),
        ("Fecha: 2026-09-28", "2026-09-28"),
        ("Fecha del fallo: 28 de septiembre de 2026", "2026-09-28"),
        ("Fecha de la providencia: 28 de septiembre de 2026", "2026-09-28"),
        ("28 de septiembre de 2026", "2026-09-28"),
        # encabezado ilegible: None, nunca la fecha de un hecho del cuerpo
        ("Medellín, Sept. 28/26", None),
        ("Medellín, 28.IX.2026", None),
        ("Medellín 28 de septiembre de 2026", None),
        ("Medellín, 31 de abril de 2026", None),
    ],
)
def test_fecha_del_encabezado_no_se_sustituye_por_una_fecha_del_cuerpo(encabezado, iso):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) == iso


def test_fecha_del_fallo_ilegible_queda_vacia_y_avisa(tmp_path):
    caso_sintetico(tmp_path)
    ilegible = FALLO.replace(
        "Medellín, doce (12) de marzo de dos mil veintisiete (2027)",
        "Medellín, 12.III.2027\nSegún la accionante, el 15 de febrero de 2027 radicó la solicitud.",
    )
    escribir(tmp_path, P1 + "004Fallo.txt", ilegible)
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.fechas.fallo_a_quo is None
    assert any(
        "No se pudo leer la fecha del fallo de primera instancia en el encabezado de «004Fallo.txt»; saldrá como "
        "⟦FALTA: fecha⟧ en el fallo y ⟦FALTA: fecha de la providencia⟧ en el formato de calidad" in a
        for a in ing.alertas
    )


def test_fecha_del_fallo_en_letras_sin_cifras_se_lee_y_no_avisa(tmp_path):
    caso_sintetico(tmp_path)
    en_letras = FALLO.replace(
        "Medellín, doce (12) de marzo de dos mil veintisiete (2027)", "Medellín, doce de marzo de dos mil veintisiete"
    )
    escribir(tmp_path, P1 + "004Fallo.txt", en_letras)
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.fechas.fallo_a_quo == "2027-03-12"
    assert not any("No se pudo leer la fecha" in a for a in ing.alertas)


def test_fecha_de_admision_ilegible_avisa(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "003Admite.txt", ADMISORIO.replace("veintitrés (23) de febrero de dos mil veintisiete (2027)", "23.II.2027"))
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.fechas.admision is None
    assert any("No se pudo leer la fecha del auto admisorio en el encabezado de «003Admite.txt»" in a for a in ing.alertas)


def test_caso_sintetico_conserva_las_fechas_y_no_trae_alertas_de_fecha(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    fechas = ing.metadatos.fechas
    assert (fechas.admision, fechas.fallo_a_quo, fechas.concesion_impugnacion) == ("2027-02-23", "2027-03-12", "2027-03-27")
    assert not any("No se pudo leer la fecha" in a for a in ing.alertas)


@pytest.mark.parametrize(
    "encabezado", ["Medellín, septiembre 28 de 2026", "Fecha: 28 de septiembre de 2026"]
)
def test_fecha_del_encabezado_con_saltos_de_linea_de_windows(encabezado):  # pdfium devuelve \r\n
    texto = ("JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + CUERPO_CON_FECHAS).replace("\n", "\r\n")
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


def test_fecha_del_encabezado_en_columna_junto_al_membrete():  # pdftotext -layout
    texto = "REPÚBLICA DE COLOMBIA\nJUZGADO NOVENO PENAL MUNICIPAL            Medellín, septiembre 28 de 2026\nSENTENCIA\n" + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


def test_fecha_del_encabezado_en_columna_partida_en_dos_renglones():  # pdftotext -layout parte la fecha de la columna
    texto = (
        "REPÚBLICA DE COLOMBIA\nJUZGADO NOVENO PENAL MUNICIPAL            Medellín, 28 de\nseptiembre de 2026\nSENTENCIA\n"
        + CUERPO_CON_FECHAS
    )
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


def test_fecha_al_final_de_un_renglon_justificado_del_cuerpo_no_es_encabezado():
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nMedellín, 28.IX.2027\nPrimero. La accionante radicó la solicitud ante la entidad   el   20 de agosto de 2027.\n"
    assert ingest._fecha_encabezado(texto) is None


def test_fecha_del_encabezado_con_tildes_descompuestas():  # NFD: «i» + acento combinante
    texto = unicodedata.normalize("NFD", "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nMedellín, miércoles 7 de octubre de 2026" + CUERPO_CON_FECHAS)
    assert ingest._fecha_encabezado(texto) == "2026-10-07"


@pytest.mark.parametrize(
    "texto",
    [
        "JUZGADO NOVENO PENAL MUNICIPAL\nINFORME SECRETARIAL\nA despacho del señor Juez la presente acción de tutela, recibida el\n"
        "15 de junio de 2026.\n\nMedellín, 16 de junio de 2026\nRadicado 05001\nSE ADMITE la acción.\n",
        "JUZGADO NOVENO PENAL MUNICIPAL\nFecha de radicación: 15 de junio de 2026\nMedellín, 16 de junio de 2026\nRadicado 05001\n",
        "JUZGADO NOVENO PENAL MUNICIPAL\nFECHA: 15/06/2026\nSentencia No. 12\nMedellín, 16 de junio de 2026\nRadicado 05001\n",
        "JUZGADO NOVENO PENAL MUNICIPAL\nFecha de reparto: 15 de junio de 2026\nSENTENCIA\n15 de junio de 2026\nMedellín, 16 de junio de 2026\n",
    ],
)
def test_una_fecha_anterior_al_encabezado_con_ciudad_no_lo_desplaza(texto):
    assert ingest._fecha_encabezado(texto) == "2026-06-16"


ENCABEZADOS_ILEGIBLES = [
    "Medellín, 28.IX.2026",
    "Medellín 28 de septiembre de 2026",
    "Medellín, Sept. 28/26",
    "medellín, 28 de septiembre de 2026",
    "Medellín; 28 de septiembre de 2026",
    "Medellín – 28 de septiembre de 2026",
    "Bogotá D.C. 28 de septiembre de 2026",  # un punto sin coma no separa el lugar de la fecha
    "Medellín. 28 de septiembre de 2026",
    "28.IX.2026",
    "Fecha: 28/09/26",
    "Medellín, 28 IX 2026",
    "Medellín, 28/9/26",
    "Medellín,   Sept. 28/26",  # con sangrado tras la coma
]
CUERPOS_CON_FECHAS = [
    "Primero. La entidad respondió mediante oficio del\n20 de agosto de 2026,\nSegundo. Otra cosa.\n",
    "Primero. La accionante radicó la solicitud el\n15 de junio de 2026.\nSegundo. Otra cosa.\n",
    "Primero. La accionante presentó la petición así:\nMedellín, 15 de junio de 2026\nSeñores EPS SURA\n",
    "Primero. Bogotá, 3 de mayo de 2026: la accionante radicó la solicitud.\n",
    "Primero. Posteriormente, 15 de junio de 2026 ocurrió el hecho.\n",
    "Primero. La accionante afirma lo siguiente.\nFecha de radicación: 15 de junio de 2026\n",
    "Primero. La accionante afirma lo siguiente.\nFecha de reparto: 15 de junio de 2026\n",
    "Primero. La accionante afirma lo siguiente.\nFecha: 15/06/2026\n",
    "Primero. La accionante afirma lo siguiente.\n15 de junio de 2026\n",
]


@pytest.mark.parametrize("encabezado", ENCABEZADOS_ILEGIBLES)
@pytest.mark.parametrize("cuerpo", CUERPOS_CON_FECHAS)
@pytest.mark.parametrize("seccion", ["", "Radicado 05001408800920270012300\nHECHOS\n"])
def test_encabezado_ilegible_no_se_sustituye_por_una_fecha_del_cuerpo(encabezado, cuerpo, seccion):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + "\n" + seccion + cuerpo
    assert ingest._fecha_encabezado(texto) is None


@pytest.mark.parametrize("cuerpo", CUERPOS_CON_FECHAS)
def test_rotulo_de_fecha_antes_de_un_encabezado_ilegible_no_vale(cuerpo):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nFecha: 15/06/2026\nSENTENCIA\nMedellín, 28.IX.2026\n" + cuerpo
    assert ingest._fecha_encabezado(texto) is None


def test_fecha_en_el_cuerpo_tras_hechos_no_es_encabezado_aunque_no_haya_otra():
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nRadicado 05001\nHECHOS\nMedellín, 15 de junio de 2026\nSeñores EPS SURA\n"
    assert ingest._fecha_encabezado(texto) is None


def test_fecha_del_encabezado_lejos_del_inicio_no_se_lee():
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\n" + "Texto de relleno sin cifras. " * 120 + "\nMedellín, 15 de junio de 2026\n"
    assert ingest._fecha_encabezado(texto) is None


# Un membrete, una dirección o un teléfono antes del encabezado (en un DOCX, los encabezados y pies de sección van
# primero en el texto) no son un encabezado ilegible: el que sigue se lee.
LINEAS_ANTES_DEL_ENCABEZADO = [
    "Palacio de Justicia, Piso 3",
    "Edificio José Félix de Restrepo, Carrera 52 No. 42-43",
    "Edificio José Félix de Restrepo, Piso 5 Oficina 502",
    "Sede Medellín, Carrera 52 No. 42-43",
    "Centro Administrativo, Oficina 12",
    "Centro Administrativo La Alpujarra, Piso 3",
    "Complejo Judicial, Torre 2",
    "Sala Penal, Despacho 4",
    "Tutela, 1ª instancia",
    "Auto Interlocutorio, 12 de 2026",
    "Tel. (4) 23-25-55",
    "Carrera 52 No. 42-43, Piso 12",
    "Teléfono 4 385-55-55",
    "Calle 44 No. 52-165, Medellín",
]


@pytest.mark.parametrize("linea", LINEAS_ANTES_DEL_ENCABEZADO)
@pytest.mark.parametrize(
    "fecha", ["Medellín, veintiocho (28) de septiembre de dos mil veintiséis (2026)", "Medellín, 28 de septiembre de 2026"]
)
def test_membrete_o_direccion_antes_del_encabezado_no_lo_vuelve_ilegible(linea, fecha):
    texto = f"JUZGADO NOVENO PENAL MUNICIPAL\n{linea}\nSENTENCIA\n{fecha}" + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


# Un encabezado legible que solo menciona un oficio (a menos de VENTANA_OFICIO caracteres) no se confunde con el
# de un oficio de notificación: la fecha es la suya, nunca una fecha del cuerpo que viene después.
ENCABEZADO_QUE_MENCIONA_UN_OFICIO = (
    "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nMedellín, 28 de septiembre de 2026\n"
    "Radicado: 05001408800920260012300\nAccionante: Juan Pérez\n"
)


@pytest.mark.parametrize(
    "oficio",
    [
        "Mediante oficio No. 1234 la entidad respondió.\n",
        "Se adjunta el fallo de primera instancia.\n",
        "Con oficio 55 se notificó.\n",
    ],
)
@pytest.mark.parametrize(
    "cuerpo",
    [
        "La accionante radicó la solicitud ante la entidad el\n15 de junio de 2026.\n",  # fecha de un renglón partido
        "Se radicó la solicitud el\n15/06/2026\n",
        "El término vence así:\n15 de junio de 2026\n",  # fecha sola
        "Fecha: 15 de junio de 2026\n",
    ],
)
@pytest.mark.parametrize("seccion", ["HECHOS\nPrimero. x\n", "ANTECEDENTES\nPrimero. x\n"])
def test_encabezado_que_menciona_un_oficio_conserva_su_fecha(oficio, cuerpo, seccion):
    texto = ENCABEZADO_QUE_MENCIONA_UN_OFICIO + oficio + cuerpo + seccion
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


def test_renglon_de_cuerpo_con_forma_de_encabezado_junto_a_un_oficio_nunca_da_la_fecha_del_cuerpo():
    # «Posteriormente, <fecha> ocurrió…» tiene forma de «Ciudad, fecha» ilegible: puede dejar la fecha vacía (con
    # aviso), pero nunca devolver la del cuerpo.
    for orden in (0, 1):
        pie = ["Mediante oficio No. 1234 la entidad respondió.\n", "Posteriormente, 15 de junio de 2026 ocurrió el hecho.\n"]
        texto = ENCABEZADO_QUE_MENCIONA_UN_OFICIO + "".join(pie[::-1] if orden else pie) + "HECHOS\nPrimero. x\n"
        assert ingest._fecha_encabezado(texto) in ("2026-09-28", None)


@pytest.mark.parametrize("oficio", ["Mediante oficio No. 1234 la entidad respondió.\n", "Se adjunta el fallo de primera instancia.\n"])
def test_ciudad_y_fecha_citadas_en_el_cuerpo_no_reemplazan_un_encabezado_que_menciona_un_oficio(oficio):
    texto = (
        ENCABEZADO_QUE_MENCIONA_UN_OFICIO
        + oficio
        + "HECHOS\nPrimero. La accionante presentó la petición así:\nMedellín, 15 de junio de 2026\nSeñores EPS SURA\n"
    )
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


# Numerales que `str.isdigit()` da por cifras pero `int()` no lee (¹ ² ③ ⑩…) y marcas ordinales pegadas a una cifra
# («026ª», «261º»): el lector de fechas no debe lanzar nunca, porque una excepción aborta la ingesta entera del caso
# (main no lanzaba: solo leía \d). El numeral rompe el día o el año, así que main no leía ninguna de estas.
SIN_FECHA_POR_NUMERAL = [
    "el 15{c} de mayo de 2026",
    "texto {c} de septiembre de 2026",
    "Medellín, 28 de septiembre de {c}",
    "Medellín, 28 de septiembre de {c}{c}{c}{c}",
    "28 de septiembre de 20{c}6",
    "28{c} de septiembre de 2026",
    "{c} de mayo de 2026",
    "mayo {c} de 2026",
    "mayo 2{c} de 2026",
    "sep {c} de 2026",
    "28 de sep de {c}",
    "veintiocho ({c}) de septiembre de 2026",
    "veintiocho de septiembre de {c} mil veintiséis",
]
# main sí las leía: el numeral está fuera de la fecha (llamada a pie de página, marca ordinal tras el año)
CON_FECHA_PESE_AL_NUMERAL = [
    "28 de septiembre de 2026{c}",
    "28 de septiembre de 2026{c} y más texto",
    "{c} 28 de septiembre de 2026",
]
MARCAS_PEGADAS_A_UNA_CIFRA = [  # ninguna es una fecha: el día de 3 cifras o el año de 3 cifras con marca
    "28 de sep de 026ª",
    "sep 261º",
    "mar091º",
    "28 de septiembre de 026ª",
    "28 de septiembre de 261º",
    "28 de septiembre de 1.23º",
    "261º de septiembre de 2026",
    "septiembre 261º de 2026",
    "091º de marzo de 2026",
    "1.234º de septiembre de 2026",
    "28 de septiembre de 0º",
    "28 de septiembre de 20º26",
]


def _numerales_que_no_son_cifras() -> list[str]:
    return [c for c in map(chr, range(sys.maxunicode + 1)) if c.isnumeric() and not c.isdecimal()]


def test_fechas_en_no_lanza_con_numerales_que_no_son_cifras_y_lee_lo_mismo_que_main():
    mal = []
    for c in _numerales_que_no_son_cifras():
        for plantilla in SIN_FECHA_POR_NUMERAL:
            for texto in (plantilla.format(c=c), plantilla.format(c=c + c)):
                try:
                    halladas = fechas_en(texto)
                except Exception as e:  # noqa: BLE001
                    mal.append((texto, repr(e)))
                else:
                    if halladas:
                        mal.append((texto, halladas))
        for plantilla in CON_FECHA_PESE_AL_NUMERAL:
            texto = plantilla.format(c=c)
            try:
                halladas = [iso for _, iso in fechas_en(texto)]
            except Exception as e:  # noqa: BLE001
                mal.append((texto, repr(e)))
            else:
                if halladas != ["2026-09-28"]:
                    mal.append((texto, halladas))
    assert not mal, f"{len(mal)} casos, p. ej. {mal[:5]}"


@pytest.mark.parametrize("texto", MARCAS_PEGADAS_A_UNA_CIFRA)
def test_fechas_en_no_lanza_con_marcas_ordinales_pegadas_a_una_cifra(texto):
    assert fechas_en(texto) == []


@pytest.mark.parametrize(
    "texto,iso",
    [
        ("28 de septiembre de 2026º", "2026-09-28"),  # main lee el año y deja la marca
        ("28 de septiembre de 2.026ª", "2026-09-28"),
        ("28º de septiembre de 2026", "2026-09-28"),
        ("1° de octubre de 2026", "2026-10-01"),
    ],
)
def test_fechas_en_lee_una_marca_ordinal_tras_el_dia_o_el_anio(texto, iso):
    assert [i for _, i in fechas_en(texto)] == [iso]


@pytest.mark.parametrize(
    "texto,iso",
    [
        ("28 de septiembre de dos mil (2026)", "2026-09-28"),  # main lee el año entre paréntesis
        ("veintiocho (28) de septiembre de dos mil veintiséls (2026)", "2026-09-28"),  # OCR en la palabra del año
        ("(28) de septiembre del año dos mil veintiséls (2.026)", "2026-09-28"),
        ("28 de septiembre de dos mil veintiséls (2026) y más texto", "2026-09-28"),
        # sin el año en cifras, «dos mil» solo es lo que queda de un año ilegible: nunca el 2000
        ("28 de septiembre de dos mil veintis3is", None),
        ("veintiocho (28) de septiembre de dos mil veintiséls", None),
        ("28 de septiembre de dos mil", None),
        ("28 de septiembre de mil novecientos", None),
        ("28 de septiembre de dos mil veinte y seis", None),  # «veinte y seis» no se lee: no vale «dos mil veinte»
        ("28 de septiembre de dos mil veinte y seis (2026)", "2026-09-28"),
        ("28 de septiembre de dos mil veintiséis", "2026-09-28"),
        ("28 de septiembre de dos mil diez", "2010-09-28"),
    ],
)
def test_fechas_en_el_anio_entre_parentesis_manda_y_dos_mil_solo_no_es_un_anio(texto, iso):
    halladas = fechas_en(texto)
    assert (halladas[0][1] if halladas else None) == iso


def test_fecha_del_encabezado_con_la_palabra_del_anio_ilegible_vale_por_su_parentesis():
    cabecera = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n"
    assert ingest._fecha_encabezado(cabecera + "Medellín, veintiocho (28) de septiembre de dos mil veintiséls (2026)" + CUERPO_CON_FECHAS) == "2026-09-28"
    assert ingest._fecha_encabezado(cabecera + "Medellín, veintiocho de septiembre de dos mil veintis3is" + CUERPO_CON_FECHAS) is None


def test_fechas_en_con_cifras_de_otros_alfabetos_lee_lo_mismo_que_main():
    # \d y int() de main aceptan las cifras decimales de cualquier alfabeto: «２８ de septiembre de ２０２６»
    for texto in ("２８ de septiembre de ２０２６", "٢٨ de septiembre de ٢٠٢٦", "२८ de septiembre de २०२६"):
        assert [i for _, i in fechas_en(texto)] == ["2026-09-28"]
    assert [i for _, i in fechas_en("２８/０９/２０２６")] == ["2026-09-28"]


@pytest.mark.parametrize(
    "encabezado",
    [
        "Medellín, 28 de septiembre de ²⁰²⁶",
        "Medellín, 28 de septiembre de 026ª",
        "Medellín, 15¹ de septiembre de 2026",
        "Medellín, 28 de septiembre de 2026¹.5",
        "Expediente digital recibido el 15¹ de febrero de 2027.",
        "Expediente digital recibido el 15 de febrero de ②⓪②⑦.",
    ],
)
def test_fecha_del_encabezado_no_lanza_con_numerales_que_no_son_cifras(encabezado):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) in (None, "2026-09-28")  # nunca una excepción ni una fecha del cuerpo
    legible = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nMedellín, 28 de septiembre de 2026\n" + encabezado + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(legible) == "2026-09-28"


def test_fecha_del_encabezado_no_lanza_con_ningun_numeral_que_no_es_cifra():
    mal = []
    for c in _numerales_que_no_son_cifras():
        for encabezado in (
            f"Medellín, 28 de septiembre de {c}{c}{c}{c}",
            f"Medellín, 15{c} de septiembre de 2026",
            f"Expediente recibido el 15{c} de febrero de 2026.\nMedellín, 28 de septiembre de 2026",
        ):
            texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + CUERPO_CON_FECHAS
            try:
                fecha = ingest._fecha_encabezado(texto)
            except Exception as e:  # noqa: BLE001
                mal.append((encabezado, repr(e)))
            else:
                if fecha not in (None, "2026-09-28"):
                    mal.append((encabezado, fecha))
    assert not mal, f"{len(mal)} casos, p. ej. {mal[:5]}"


def test_un_numeral_raro_en_el_encabezado_del_fallo_no_aborta_la_ingesta(tmp_path):
    caso_sintetico(tmp_path)
    con_marca = FALLO.replace(
        "Medellín, doce (12) de marzo", "Expediente digital recibido el 15¹ de febrero de 2027.\nMedellín, doce (12) de marzo"
    )
    assert con_marca != FALLO
    escribir(tmp_path, P1 + "004Fallo.txt", con_marca)
    ing = ingerir(tmp_path, Config())  # antes: ValueError: invalid literal for int() with base 10: '¹'
    assert ing.metadatos.fechas.fallo_a_quo == "2027-03-12"
    assert not any("No se pudo leer la fecha" in a for a in ing.alertas)
    ilegible = FALLO.replace("Medellín, doce (12) de marzo de dos mil veintisiete (2027)", "Medellín, 12 de marzo de ²⁰²⁷")
    escribir(tmp_path, P1 + "004Fallo.txt", ilegible)
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.fechas.fallo_a_quo is None
    assert any("No se pudo leer la fecha del fallo de primera instancia" in a for a in ing.alertas)


SENUELOS_DE_FECHA = ["Fecha: 15/06/2026", "15 de junio de 2026", "Fecha de la providencia: 15 de junio de 2026"]


@pytest.mark.parametrize("senuelo", SENUELOS_DE_FECHA)
@pytest.mark.parametrize("antes", [False, True])
@pytest.mark.parametrize(
    "encabezado,iso",
    [
        ("Lugar y fecha: Medellín, 28 de septiembre de 2026", "2026-09-28"),
        ("Ciudad y fecha: Medellín, 28 de septiembre de 2026", "2026-09-28"),
        ("Fecha: Medellín, 28 de septiembre de 2026", "2026-09-28"),
        ("FECHA: Medellín, septiembre 28 de 2026", "2026-09-28"),
        ("Lugar y fecha: Medellín - Antioquia, veintiocho (28) de septiembre de dos mil veintiséis (2026)", "2026-09-28"),
        # el rótulo no vuelve legible un encabezado ilegible, y la fecha del señuelo tampoco lo sustituye
        ("Lugar y fecha: Medellín, 28.IX.2026", None),
        ("Fecha: Medellín, Sept. 28/26", None),
        ("Lugar y fecha: Medellín 28 de septiembre de 2026", None),
    ],
)
def test_encabezado_con_rotulo_de_lugar_y_fecha_no_se_sustituye_por_otra_fecha(encabezado, iso, antes, senuelo):
    linea = [encabezado, senuelo] if not antes else [senuelo, encabezado]
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + "\n".join(linea) + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) == iso


@pytest.mark.parametrize("senuelo", SENUELOS_DE_FECHA)
@pytest.mark.parametrize(
    "encabezado", ["Medellín, 15¹ de septiembre de 2026", "Medellín, 28② de septiembre de 2026", "Medellín, 28* de septiembre de 2026"]
)
def test_signo_pegado_al_dia_del_encabezado_lo_vuelve_ilegible_y_no_lo_sustituye_otra_fecha(encabezado, senuelo):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + "\n" + senuelo + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) is None


# Encabezado con fecha que no se lee y que no es «Ciudad, fecha» (un título o un número antes del lugar, el día entre
# paréntesis sin resolver, un resto en minúsculas tras la fecha): tiene forma de encabezado, así que ningún «Fecha:» ni
# fecha sola cerca (señuelo) lo sustituye. Main los leía cuando eran la primera fecha del texto.
ENCABEZADOS_CON_TITULO_O_SEPARADOR = [
    "Sentencia No. 123 - Medellín, 28 de septiembre de 2026",
    "Sentencia de tutela No. 123, Medellín, 28 de septiembre de 2026",
    "Sentencia de primera instancia No. 123, Medellín, 28 de septiembre de 2026",
    "Medellín, Antioquia: 28 de septiembre de 2026",  # con una coma o un título antes, los dos puntos sí dan forma de encabezado
    "Sentencia No. 123, Medellín: 28 de septiembre de 2026",
    "Medellín, diez y seis (16) de septiembre de dos mil veintiséis (2026)",
    "Medellín, veinte y ocho (28) de septiembre de dos mil veintiséis (2026)",
    "Medellín, (28) de septiembre de 2026",
    "Medellín - Antioquia - 28 de septiembre de 2026",
    "Medellín (Ant) - 28 de septiembre de 2026",
    "Bogotá D.C. - 28 de septiembre de 2026",
    "SENTENCIA No. 12 / Medellín, 28 de septiembre de 2026",
    "Medellín, veintiocho (28) de septiembre de dos mil veintiséis (2026), siendo las 10:00 a.m.",
]


@pytest.mark.parametrize("senuelo", SENUELOS_DE_FECHA)
@pytest.mark.parametrize("antes", [False, True])
@pytest.mark.parametrize("encabezado", ENCABEZADOS_CON_TITULO_O_SEPARADOR)
def test_encabezado_con_titulo_o_separador_que_no_se_lee_no_se_sustituye_por_un_senuelo(encabezado, antes, senuelo):
    linea = [senuelo, encabezado] if antes else [encabezado, senuelo]
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + "\n".join(linea) + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) is None


# «Medellín: <fecha>» tiene la misma forma que «Admitida: <fecha>»: con solo los dos puntos no se sabe si hay un lugar. Es una
# señal más débil que las de arriba y solo vuelve ilegible el encabezado si va antes de la fecha que se leería (la fecha
# sola o «Fecha:»). Si el señuelo va antes no se distingue de un encabezado legible con otra fecha tras él: se lee el señuelo.
@pytest.mark.parametrize("senuelo", SENUELOS_DE_FECHA)
def test_encabezado_con_dos_puntos_no_se_sustituye_por_un_senuelo_que_va_despues(senuelo):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nMedellín: 28 de septiembre de 2026\n" + senuelo + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) is None
    assert ingest._leer_encabezado(texto) == (None, True)


def test_encabezado_con_dos_puntos_sin_otra_fecha_no_se_sustituye_por_una_del_cuerpo():
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nMedellín: 28 de septiembre de 2026" + CUERPO_CON_FECHAS
    assert ingest._leer_encabezado(texto) == (None, True)


def test_fecha_del_encabezado_con_otra_fecha_con_rotulo_no_listado_no_pierde_la_fecha_del_encabezado():
    # «Admitida:» no es un lugar ni un rótulo de la lista: tiene la forma de «Medellín: <fecha>». Con la fecha del
    # encabezado («Fecha:» o sola) antes, esa otra fecha no la vuelve ilegible (antes: None y aviso falso)
    texto = (
        "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nFecha: 28 de septiembre de 2026\nAdmitida: 15 de junio de 2026\n"
        "Radicado: 05001\nHECHOS\nPrimero. El 20 de agosto de 2026 pidió.\n"
    )
    assert ingest._leer_encabezado(texto) == ("2026-09-28", False)


ROTULOS_DE_OTRA_FECHA_NO_LISTADOS = ["Remitida", "Concedida", "Impugnación", "Anexo", "Sala", "Accionante"]
ENCABEZADOS_CON_FECHA_SOLA = ["Fecha: 28 de septiembre de 2026", "28 de septiembre de 2026", "Fecha de la providencia: 28/09/2026"]


@pytest.mark.parametrize("encabezado", ENCABEZADOS_CON_FECHA_SOLA)
@pytest.mark.parametrize("rotulo", ROTULOS_DE_OTRA_FECHA_NO_LISTADOS)
def test_otra_fecha_con_rotulo_no_listado_tras_el_encabezado_con_fecha_sola_no_lo_vuelve_ilegible(encabezado, rotulo):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + "\n" + rotulo + ": 15 de junio de 2026" + CUERPO_CON_FECHAS
    assert ingest._leer_encabezado(texto) == ("2026-09-28", False)


@pytest.mark.parametrize("encabezado", ENCABEZADOS_CON_FECHA_SOLA)
@pytest.mark.parametrize("rotulo", ROTULOS_DE_OTRA_FECHA_NO_LISTADOS)
def test_otra_fecha_con_rotulo_no_listado_antes_del_encabezado_con_fecha_sola_nunca_da_esa_otra_fecha(encabezado, rotulo):
    # va antes y tiene la forma de «Medellín: <fecha>»: no se lee ninguna (vacío y aviso), nunca la otra fecha
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + rotulo + ": 15 de junio de 2026\n" + encabezado + CUERPO_CON_FECHAS
    assert ingest._leer_encabezado(texto) == (None, True)


def test_numero_de_sentencia_antes_del_lugar_no_deja_que_el_renglon_fecha_que_sigue_sea_el_encabezado():
    texto = (
        "JUZGADO NOVENO PENAL MUNICIPAL\nSentencia No. 123 - Medellín, 28 de septiembre de 2026\n"
        "Fecha: 15/06/2026\nRadicado: 05001408800920260012300\nHECHOS\nPrimero. El 20 de agosto de 2026 la accionante pidió.\n"
    )
    assert ingest._fecha_encabezado(texto) is None
    assert ingest._leer_encabezado(texto) == (None, True)


@pytest.mark.parametrize("senuelo", SENUELOS_DE_FECHA)
def test_fecha_con_rotulo_junto_a_otro_texto_del_renglon_no_se_sustituye_por_un_senuelo(senuelo):
    texto = (
        "JUZGADO NOVENO PENAL MUNICIPAL\nRadicado: 05001408800920260012300      Fecha: 28 de septiembre de 2026\n"
        + senuelo + CUERPO_CON_FECHAS
    )
    assert ingest._fecha_encabezado(texto) is None


# Lo que sí se lee: una línea con otra fecha y su rótulo («Fecha de radicación:», «Reparto:», «Asunto: …el <fecha>»)
# no es un encabezado ilegible, y «Ciudad, fecha» manda sobre ella.
LINEAS_CON_OTRA_FECHA = [
    "Asunto: Tutela por hechos ocurridos el 15 de junio de 2026",
    "Asunto: Tutela, hechos del 15 de junio de 2026",
    "Fecha de radicación: 15 de junio de 2026",
    "Fecha de Radicación: 15 de junio de 2026",
    "FECHA DE REPARTO: 15 de junio de 2026",
    "Reparto: 15 de junio de 2026",
    "Radicación: 15 de junio de 2026",
    "Vence: 20 de octubre de 2026",
    "Recibido: 15 de junio de 2026",
    "Admitida: 15 de junio de 2026",
    "Admisión: 15 de junio de 2026",
    "Presentada: 15 de junio de 2026",
    "Audiencia: 15 de junio de 2026",
    "Informe: 15 de junio de 2026",
    "Plazo: 15 de junio de 2026",
]


@pytest.mark.parametrize("antes", [False, True])
@pytest.mark.parametrize("linea", LINEAS_CON_OTRA_FECHA)
@pytest.mark.parametrize("rotulo", ["Fecha: 28 de septiembre de 2026", "28 de septiembre de 2026", "Fecha de la providencia: 28/09/2026"])
def test_otra_fecha_con_su_rotulo_no_vuelve_ilegible_un_encabezado_con_fecha_sola(linea, antes, rotulo):
    lineas = [linea, rotulo] if antes else [rotulo, linea]
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + "\n".join(lineas) + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


@pytest.mark.parametrize("linea", LINEAS_CON_OTRA_FECHA)
def test_otra_fecha_con_su_rotulo_no_desplaza_un_encabezado_con_ciudad(linea):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + linea + "\nMedellín, 28 de septiembre de 2026" + CUERPO_CON_FECHAS
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


# «<Palabra(s)>. <fecha>» no es un «Ciudad, fecha»: un punto sin coma no separa un lugar de la fecha. Solo se lee con un
# departamento o región tras una coma («Medellín, Antioquia. 28 de …»). Una línea de informe, constancia o referencia
# («Informe secretarial. 15 de junio de …», «Rad. 15/06/2026», «Ref.», «Fdo.») jamás sustituye a un encabezado que main leía.
COLA_DEL_FALLO = "Radicado: 05001408800920260012300\nHECHOS\nPrimero. El 20 de agosto de 2026 la accionante pidió.\n"


def test_informe_secretarial_con_punto_y_fecha_antes_del_encabezado_no_lo_sustituye():
    texto = (
        "JUZGADO NOVENO PENAL MUNICIPAL\nINFORME SECRETARIAL. 15 de junio de 2026. Al Despacho del señor Juez la acción de tutela.\n"
        "Medellín, 28 de septiembre de 2026\nSENTENCIA\n" + COLA_DEL_FALLO
    )
    assert ingest._leer_encabezado(texto) == (None, True)  # main leía 2026-09-28: vacío y aviso, nunca el informe


def test_constancia_secretarial_con_punto_y_fecha_tras_el_encabezado_con_fecha_no_lo_sustituye():
    texto = (
        "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nFecha: 28 de septiembre de 2026\n"
        "Constancia Secretarial. 15 de junio de 2026. Se deja constancia del reparto.\n" + COLA_DEL_FALLO
    )
    assert ingest._leer_encabezado(texto) == (None, True)


def test_rad_con_punto_y_fecha_tras_una_fecha_sola_no_la_sustituye():
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n28 de septiembre de 2026\nRad. 15/06/2026\n" + COLA_DEL_FALLO
    assert ingest._leer_encabezado(texto) == (None, True)


ROTULOS_CON_PUNTO = [
    "Informe Secretarial", "INFORME SECRETARIAL", "Constancia Secretarial", "Constancia", "Rad", "Ref", "Exp", "Fdo", "Of",
    "Notif", "Vto", "Reparto", "Fecha Reparto", "Fecha de Reparto", "Admitida", "Radicado", "Sentencia", "Providencia",
]
FECHAS_CON_PUNTO = [
    "15 de junio de 2026",
    "15 de junio de 2026. Al Despacho del señor Juez la acción de tutela.",
    "15/06/2026",
    "junio 15 de 2026",
    "quince (15) de junio de dos mil veintiséis (2026)",
]
ENCABEZADOS_CON_OTRA_FECHA_CON_PUNTO = [
    "Medellín, 28 de septiembre de 2026",
    "Medellín, Antioquia, 28 de septiembre de 2026",
    "Fecha: 28 de septiembre de 2026",
    "Fecha de la providencia: 28 de septiembre de 2026",
    "28 de septiembre de 2026",
]


@pytest.mark.parametrize("fecha", FECHAS_CON_PUNTO)
@pytest.mark.parametrize("rotulo", ROTULOS_CON_PUNTO)
def test_palabra_con_punto_y_otra_fecha_nunca_sustituye_al_encabezado(rotulo, fecha):
    mal = []
    for encabezado in ENCABEZADOS_CON_OTRA_FECHA_CON_PUNTO:
        for antes in (False, True):
            linea = [f"{rotulo}. {fecha}", encabezado] if antes else [encabezado, f"{rotulo}. {fecha}"]
            texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + "\n".join(linea) + "\n" + COLA_DEL_FALLO
            leido = ingest._fecha_encabezado(texto)
            if leido not in (None, "2026-09-28"):
                mal.append((antes, encabezado, leido))
    assert not mal, mal


@pytest.mark.parametrize("fecha", FECHAS_CON_PUNTO)
@pytest.mark.parametrize("rotulo", ROTULOS_CON_PUNTO)
def test_palabra_con_punto_y_otra_fecha_tras_un_encabezado_con_ciudad_no_lo_desplaza(rotulo, fecha):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\nMedellín, 28 de septiembre de 2026\n" + f"{rotulo}. {fecha}\n" + COLA_DEL_FALLO
    assert ingest._fecha_encabezado(texto) == "2026-09-28"


@pytest.mark.parametrize(
    "encabezado,iso",
    [
        ("Medellín, Antioquia. 28 de septiembre de 2026", "2026-09-28"),
        ("Bogotá, Cundinamarca. 28 de septiembre de 2026", "2026-09-28"),
        ("Santiago de Cali, Valle del Cauca. 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín, Antioquia. a 28 de septiembre de 2026", "2026-09-28"),
        ("Medellín, Antioquia. martes 29 de septiembre de 2026", "2026-09-29"),
        ("Lugar y fecha: Medellín, Antioquia. 29 de septiembre de 2026", "2026-09-29"),
    ],
)
def test_ciudad_con_departamento_tras_una_coma_y_un_punto_se_sigue_leyendo(encabezado, iso):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + "\n" + COLA_DEL_FALLO
    assert ingest._leer_encabezado(texto) == (iso, False)


@pytest.mark.parametrize("encabezado", ["Bogotá D.C. 28 de septiembre de 2026", "Medellín. 28 de septiembre de 2026", "Medellín - Antioquia. 28 de septiembre de 2026"])
def test_lugar_con_punto_y_sin_coma_no_se_lee_como_encabezado(encabezado):
    texto = "JUZGADO NOVENO PENAL MUNICIPAL\nSENTENCIA\n" + encabezado + "\n" + COLA_DEL_FALLO
    assert ingest._leer_encabezado(texto) == (None, True)


def test_encabezado_ilegible_con_titulo_tras_un_oficio_no_da_la_fecha_del_oficio():
    texto = (
        "Medellín, veintiuno (21) de agosto de dos mil veintisiete (2027)\n\nOficio No. 986\n"
        "Les adjunto el fallo de tutela.\n\f"
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL DE MEDELLÍN\n"
        "Sentencia No. 123 - Medellín, 20 de agosto de 2027\nFecha: 15/06/2027\n"
        "Radicado 05001408800920270012300\nACCIÓN DE TUTELA. ANTECEDENTES. RESUELVE: PRIMERO. Niega.\n"
    )
    assert ingest._fecha_encabezado(texto) is None


def _docx_con_tabla(ruta: Path, celdas: list[str], resto: str = "HECHOS") -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    tabla = doc.add_table(rows=1, cols=len(celdas))
    for i, texto in enumerate(celdas):
        tabla.rows[0].cells[i].text = texto
    doc.add_paragraph("SENTENCIA")
    for linea in (resto + CUERPO_CON_FECHAS.split("HECHOS", 1)[1]).splitlines():
        doc.add_paragraph(linea)
    doc.save(ruta)


@pytest.mark.parametrize(
    "celdas,iso",
    [
        (["JUZGADO NOVENO PENAL MUNICIPAL DE MEDELLÍN", "Medellín, 28 de septiembre de 2026"], "2026-09-28"),
        (["JUZGADO NOVENO PENAL MUNICIPAL DE MEDELLÍN", "Sentencia No. 12", "Medellín, 28 de septiembre de 2026"], "2026-09-28"),
        (["", "Medellín, 28 de septiembre de 2026"], "2026-09-28"),
        (["Medellín, 28 de septiembre de 2026", "Sentencia No. 12"], "2026-09-28"),
        (["JUZGADO NOVENO PENAL MUNICIPAL DE MEDELLÍN", "Medellín, septiembre 28 de 2026"], "2026-09-28"),
        (["JUZGADO NOVENO PENAL MUNICIPAL DE MEDELLÍN", "Medellín, 28.IX.2026"], None),  # ilegible: vacío, no la del cuerpo
    ],
)
def test_fecha_del_encabezado_en_una_fila_de_tabla_de_un_docx(tmp_path, celdas, iso):
    ruta = tmp_path / "004Fallo.docx"
    _docx_con_tabla(ruta, celdas)
    texto = "\n".join(ingest._textos_docx(ruta))
    assert " | " in texto or len(celdas) == 1  # las celdas de una fila se unen con « | »
    assert ingest._fecha_encabezado(texto) == iso


def test_partes_tabla_sin_documento_y_nombre_en_dos_lineas():
    texto = (
        "        TIPO ID          IDENTIFICACIÓN        NOMBRE        APELLIDO        PARTE\n"
        "CÉDULA DE CIUDADANIA       12345678 MARIA          PRUEBA UNO        DEMANDANTE/ACCIONANTE\n"
        "SIN DOCUMENTO              SDCONCEJAL PEDRO         PRUEBA DOS        DEMANDADO/INDICIADO/CAUS\n"
        "                                                                      ANTE\n"
        "NIT                        90000000012 SEGUROS DE PRUEBA S.A          DEMANDADO/INDICIADO/CAUS\n"
        "                           ARL PRUEBA                                 ANTE\n"
    )
    acc, dem = ingest._partes_tabla(texto)
    assert acc == ["MARIA PRUEBA UNO"]
    assert dem == ["CONCEJAL PEDRO PRUEBA DOS", "SEGUROS DE PRUEBA S.A ARL PRUEBA"]


@pytest.mark.parametrize("apellido,continuacion,esperado", [
    ("DE LA", "CRUZ", ["ANA MARÍA DE LA CRUZ"]),
    ("DE LA", "CAUSANTE", []),
    ("DE LA", "", []),
])
def test_partes_en_columnas_no_usa_el_rol_como_apellido(apellido, continuacion, esperado):
    def linea(tipo="", identificacion="", nombre="", apellido="", parte=""):
        return f"{tipo:24}{identificacion:16}{nombre:22}{apellido:22}{parte}".rstrip()

    texto = "\n".join([
        linea("TIPO ID", "IDENTIFICACIÓN", "NOMBRE", "APELLIDO", "PARTE"),
        linea("CÉDULA DE CIUDADANIA", "12345678", "ANA MARÍA", apellido, "DEMANDANTE/ACCIONANTE"),
        linea(apellido=continuacion),
        linea("NIT", "800000001", "EPS FICTICIA", parte="DEMANDADO/INDICIADO/"),
        linea(parte="CAUSANTE"),
        "GENERADO AUTOMÁTICAMENTE",
    ])
    alertas = []
    assert ingest._partes_tabla(texto, alertas) == (esperado, ["EPS FICTICIA"])
    assert any("nombre del accionante" in a for a in alertas) is not bool(esperado)


def test_partes_tabla_despues_del_numero_de_pagina():
    alertas = []
    assert ingest._partes_tabla("Página 1 de 1\n" + ACTA, alertas) == (
        ["MARIA PRUEBA UNO"], ["ENTIDAD DE PRUEBA S.A. DE MEDELLIN", "OTRA EMPRESA DE PRUEBA"]
    )
    assert not alertas


def test_etiquetas_exigen_forma_de_etiqueta_y_juntan_continuaciones():
    texto = (
        "Accionado: EMPRESA UNO S.A., EMPRESA\n      DOS S.A.\n\n"
        "entidad\naccionada y las entidades vinculadas, remitiéndoseles copia\n"
        "Accionada y las entidades vinculadas\nACCIONANTE MARIA PRUEBA\n"
    )
    acc, dem = ingest._partes_etiquetas(texto)
    assert dem == ["EMPRESA UNO S.A., EMPRESA DOS S.A."]
    assert acc == ["MARIA PRUEBA"]


def test_alerta_si_las_partes_salen_de_etiquetas(tmp_path):
    escribir(tmp_path, P1 + "003Admite.txt", ADMISORIO + "Accionado: EMPRESA PRUEBA S.A.\n")
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.accionadas == ["EMPRESA PRUEBA S.A."]
    assert any("no hay acta de reparto legible" in a for a in ing.alertas)


def test_legible_descarta_basura_de_ocr():
    assert not ingest._legible("9/L1Gv 1 0Ge695-99G8-PAPp-3P|9-LZ0DPOGa " * 10)
    assert ingest._legible("el juzgado resolvió la acción de tutela interpuesta " * 5)
    assert ingest._legible("NÚMERO RADICACIÓN 123")


def test_ocr_usa_psm_1_y_descarta_pagina_ilegible(tmp_path, monkeypatch):
    configs: list[str | None] = []
    basura = "9/L1Gv 1 0Ge695-99G8-PAPp-3P|9-LZ0DPOGa " * 10
    falso = types.SimpleNamespace(
        image_to_string=lambda imagen, lang, config=None, timeout=0: (
            configs.append(config),
            basura,
        )[1]
    )
    monkeypatch.setitem(sys.modules, "pytesseract", falso)
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    import pypdfium2

    monkeypatch.setattr(pypdfium2, "PdfDocument", lambda ruta: _PdfFalso())
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004EscritoTutela.pdf", paginas=1)
    ing = ingerir(tmp_path, Config(ocr=True, cache_dir=str(tmp_path / "cache")))
    assert configs == ["--psm 1"]
    assert ing.documentos[0].paginas[0].sin_texto


class OcrFalso:
    def __init__(self) -> None:
        self.candado = threading.Lock()
        self.llamadas: list[str] = []
        self.render_activos = self.render_max = 0
        self.ocr_activos = self.ocr_max = 0
        self.omp: set[str | None] = set()
        self.espera = None
        self.falla_en: set[str] = set()

    @staticmethod
    def texto(imagen: str) -> str:
        return " ".join([f"texto reconocido {imagen}"] * 3)

    def reconocer(self, imagen, lang, config=None, timeout=0):
        with self.candado:
            self.llamadas.append(imagen)
            self.omp.add(os.environ.get("OMP_THREAD_LIMIT"))
            self.ocr_activos += 1
            self.ocr_max = max(self.ocr_max, self.ocr_activos)
        try:
            if self.espera:
                self.espera(imagen)
            if imagen in self.falla_en:
                raise RuntimeError("tesseract murió")
            return f"  {self.texto(imagen)}  "
        finally:
            with self.candado:
                self.ocr_activos -= 1


class _PaginaDe:
    def __init__(self, ocr: OcrFalso, nombre: str, n: int) -> None:
        self.ocr, self.nombre, self.n = ocr, nombre, n

    def get_size(self):
        return (612, 792)

    def render(self, scale):
        with self.ocr.candado:
            self.ocr.render_activos += 1
            self.ocr.render_max = max(self.ocr.render_max, self.ocr.render_activos)
        time.sleep(0.02)
        with self.ocr.candado:
            self.ocr.render_activos -= 1
        return self

    def to_pil(self):
        return f"{self.nombre}-p{self.n}"

    def close(self):
        pass


class _PdfDe:
    def __init__(self, ocr: OcrFalso, nombre: str) -> None:
        self.ocr, self.nombre = ocr, nombre

    def __getitem__(self, i):
        return _PaginaDe(self.ocr, self.nombre, i + 1)

    def close(self):
        pass


@pytest.fixture
def ocr_falso(monkeypatch):
    import pypdfium2

    ocr = OcrFalso()
    monkeypatch.setitem(sys.modules, "pytesseract", types.SimpleNamespace(image_to_string=ocr.reconocer))
    monkeypatch.setattr(pypdfium2, "PdfDocument", lambda ruta: _PdfDe(ocr, Path(ruta).stem))
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    monkeypatch.setattr(ingest, "_max_hilos", lambda: 4)
    monkeypatch.delenv("OMP_THREAD_LIMIT", raising=False)
    monkeypatch.delenv("TUTELA2_CACHE_DIR", raising=False)
    return ocr


def _escaneados(base: Path, **paginas: int) -> None:
    for nombre, n in paginas.items():
        pdf_en_blanco(base / "insumos" / P1 / f"{nombre}.pdf", paginas=n)


def _cfg(tmp_path: Path, nombre: str = "cache") -> Config:
    return Config(ocr=True, cache_dir=str(tmp_path / nombre))


def test_ocr_paralelo_por_paginas_da_el_mismo_resultado_que_en_serie(tmp_path, ocr_falso, monkeypatch):
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2, "020Anexo": 4})
    escribir(tmp_path, P1 + "030Nota.txt", ESCRITO)
    resultados = {}
    for hilos in (1, 4):
        monkeypatch.setattr(ingest, "_max_hilos", lambda h=hilos: h)
        resultados[hilos] = ingerir(tmp_path, _cfg(tmp_path, f"cache{hilos}"))
    serie, paralelo = resultados[1], resultados[4]
    assert paralelo.model_dump() == serie.model_dump()
    assert [d.doc_id for d in paralelo.documentos] == ["1a-001", "1a-002", "1a-003", "1a-004"]
    assert [d.nombre for d in paralelo.documentos] == ["004Escrito.pdf", "017Fallo.pdf", "020Anexo.pdf", "030Nota.txt"]
    for d in paralelo.documentos[:3]:
        stem = Path(d.nombre).stem
        assert [p.n for p in d.paginas] == list(range(1, len(d.paginas) + 1))
        for p in d.paginas:
            assert (p.texto, p.ocr, p.sin_texto) == (OcrFalso.texto(f"{stem}-p{p.n}"), True, False)
            en_disco = tmp_path / "cache4" / "ocr-psm1" / d.sha256 / f"{p.n}.txt"
            assert en_disco.read_text(encoding="utf-8") == p.texto
    assert not paralelo.documentos[3].paginas[0].ocr


def test_dos_paginas_ocr_de_un_mismo_documento_corren_a_la_vez(tmp_path, ocr_falso):
    barrera = threading.Barrier(2, timeout=escalar(5))
    ocr_falso.espera = lambda imagen: barrera.wait()
    _escaneados(tmp_path, **{"004Escrito": 2})
    ing = ingerir(tmp_path, _cfg(tmp_path))
    assert [p.ocr for p in ing.documentos[0].paginas] == [True, True]
    assert not any("el OCR falló" in a for a in ing.alertas)
    assert ocr_falso.ocr_max == 2


def test_el_render_de_pdfium_se_serializa_y_el_reconocimiento_no(tmp_path, ocr_falso):
    barrera = threading.Barrier(2, timeout=escalar(5))
    ocr_falso.espera = lambda imagen: barrera.wait()
    _escaneados(tmp_path, **{"004Escrito": 4, "017Fallo": 2})
    ing = ingerir(tmp_path, _cfg(tmp_path))
    assert all(p.ocr for d in ing.documentos for p in d.paginas)
    assert ocr_falso.render_max == 1 and ocr_falso.ocr_max == 2


def test_ocr_corre_con_omp_thread_limit_1_y_lo_restituye(tmp_path, ocr_falso):
    _escaneados(tmp_path, **{"004Escrito": 2, "017Fallo": 2})
    ingerir(tmp_path, _cfg(tmp_path))
    assert ocr_falso.omp == {"1"} and "OMP_THREAD_LIMIT" not in os.environ


def test_si_falla_una_pagina_solo_se_conservan_las_anteriores_y_hay_una_alerta(tmp_path, ocr_falso):
    ocr_falso.falla_en = {"004Escrito-p2"}
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2})
    ing = ingerir(tmp_path, _cfg(tmp_path))
    escrito, fallo = ing.documentos
    assert [(p.ocr, p.sin_texto) for p in escrito.paginas] == [(True, False), (False, True), (False, True)]
    assert [(p.ocr, p.sin_texto) for p in fallo.paginas] == [(True, False)] * 2
    fallos = [a for a in ing.alertas if "el OCR falló" in a]
    assert len(fallos) == 1 and "«004Escrito.pdf»" in fallos[0] and "página 2" in fallos[0]
    assert "tesseract murió" not in fallos[0] and "Volver a leer el expediente" in fallos[0]


def test_la_segunda_lectura_sale_de_la_cache_sin_reconocer(tmp_path, ocr_falso):
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2})
    primera = ingerir(tmp_path, _cfg(tmp_path))
    assert len(ocr_falso.llamadas) == 5
    segunda = ingerir(tmp_path, _cfg(tmp_path))
    assert len(ocr_falso.llamadas) == 5
    assert segunda.model_dump() == primera.model_dump()


@pytest.fixture
def buffer_job():
    buffer = eventos.Buffer()
    token = eventos.activar(buffer)
    yield buffer
    eventos.desactivar(token)


def _lee(buffer: eventos.Buffer) -> list[dict]:
    return [e for e in buffer.leer(0)[0] if e["etapa"] == "ingesta" and e["tipo"] == "lee"]


def _de_documento(e: dict) -> bool:
    return bool(e["datos"]) and "paginas" in e["datos"] and "pagina" not in e["datos"]


def _de_pagina(e: dict) -> bool:
    return bool(e["datos"]) and "pagina" in e["datos"]


def _de_arranque(e: dict) -> bool:
    return bool(e["datos"]) and "ocr_documentos" in e["datos"]


def test_el_evento_de_cada_documento_sale_al_terminar_no_en_orden_de_archivo(tmp_path, ocr_falso, buffer_job):
    _escaneados(tmp_path, **{"004Escrito": 2})
    escribir(tmp_path, P1 + "030Nota.txt", ESCRITO)
    ingerir(tmp_path, _cfg(tmp_path))
    lee = _lee(buffer_job)
    documentos = [e for e in lee if _de_documento(e)]
    assert [e["datos"]["doc_id"] for e in documentos] == ["1a-002", "1a-001"]
    assert [(e["datos"]["n_hecho"], e["datos"]["n_total"]) for e in documentos] == [(1, 2), (2, 2)]
    posicion = {id(e): i for i, e in enumerate(lee)}
    [arranque] = [e for e in lee if _de_arranque(e)]
    assert posicion[id(documentos[0])] < posicion[id(arranque)] < posicion[id(documentos[1])]
    assert all(set(e["datos"]) >= {"doc_id", "archivo", "paginas", "ocr", "sin_texto", "alertas", "n_hecho", "n_total"} for e in documentos)


def test_arranque_del_ocr_y_un_evento_por_pagina_con_contador(tmp_path, ocr_falso, buffer_job):
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2})
    ingerir(tmp_path, _cfg(tmp_path))
    lee = _lee(buffer_job)
    [arranque] = [e for e in lee if _de_arranque(e)]
    assert arranque["texto"] == "OCR: 2 documentos escaneados, 5 páginas por leer."
    assert arranque["datos"] == {"ocr_documentos": 2, "ocr_paginas": 5, "desde_cache": 0}
    paginas = [e for e in lee if _de_pagina(e)]
    assert len(paginas) == 5
    assert sorted(e["datos"]["n_ocr_hecho"] for e in paginas) == [1, 2, 3, 4, 5]
    assert {e["datos"]["n_ocr_total"] for e in paginas} == {5}
    assert all(set(e["datos"]) == {"doc_id", "archivo", "pagina", "paginas", "ocr", "n_ocr_hecho", "n_ocr_total"} for e in paginas)
    assert all(e["datos"]["ocr"] is True for e in paginas)
    por_doc = {(e["datos"]["doc_id"], e["datos"]["pagina"]): e for e in paginas}
    assert set(por_doc) == {("1a-001", 1), ("1a-001", 2), ("1a-001", 3), ("1a-002", 1), ("1a-002", 2)}
    ejemplo = por_doc[("1a-001", 2)]
    assert ejemplo["texto"] == f"OCR: {P1}004Escrito.pdf, página 2 de 3."
    assert ejemplo["datos"]["archivo"] == f"{P1}004Escrito.pdf" and ejemplo["datos"]["paginas"] == 3
    posicion = {id(e): i for i, e in enumerate(lee)}
    assert all(posicion[id(arranque)] < posicion[id(e)] for e in paginas)
    for d in ("1a-001", "1a-002"):
        [final] = [e for e in lee if _de_documento(e) and e["datos"]["doc_id"] == d]
        assert all(posicion[id(e)] < posicion[id(final)] for (doc, _), e in por_doc.items() if doc == d)
        assert final["datos"]["ocr"] == (3 if d == "1a-001" else 2)


def test_arranque_en_singular(tmp_path, ocr_falso, buffer_job):
    _escaneados(tmp_path, **{"004Escrito": 1})
    ingerir(tmp_path, _cfg(tmp_path))
    [arranque] = [e for e in _lee(buffer_job) if _de_arranque(e)]
    assert arranque["texto"] == "OCR: 1 documento escaneado, 1 página por leer."


def test_las_paginas_desde_cache_no_emiten_evento(tmp_path, ocr_falso, buffer_job):
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2})
    ingerir(tmp_path, _cfg(tmp_path))
    buffer_job.agregar("sistema", "sistema", "corte")
    desde = buffer_job.leer(0)[0][-1]["n"]
    ingerir(tmp_path, _cfg(tmp_path))
    nuevos = [e for e in buffer_job.leer(desde)[0] if e["etapa"] == "ingesta" and e["tipo"] == "lee"]
    assert not [e for e in nuevos if _de_pagina(e)]
    [arranque] = [e for e in nuevos if _de_arranque(e)]
    assert arranque["texto"] == "OCR: 2 documentos escaneados, 5 páginas por leer (5 ya en caché)."
    assert arranque["datos"] == {"ocr_documentos": 2, "ocr_paginas": 5, "desde_cache": 5}
    documentos = [e for e in nuevos if _de_documento(e)]
    assert sorted(e["datos"]["ocr"] for e in documentos) == [2, 3]
    assert sorted(e["datos"]["n_hecho"] for e in documentos) == [1, 2]


def test_con_cache_parcial_el_contador_llega_al_total_con_un_solo_evento_de_pagina(tmp_path, ocr_falso, buffer_job):
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2})
    primera = ingerir(tmp_path, _cfg(tmp_path))
    borrada = tmp_path / "cache" / "ocr-psm1" / primera.documentos[0].sha256 / "2.txt"
    borrada.unlink()
    buffer_job.agregar("sistema", "sistema", "corte")
    desde = buffer_job.leer(0)[0][-1]["n"]
    segunda = ingerir(tmp_path, _cfg(tmp_path))
    nuevos = [e for e in buffer_job.leer(desde)[0] if e["etapa"] == "ingesta" and e["tipo"] == "lee"]
    [arranque] = [e for e in nuevos if _de_arranque(e)]
    assert arranque["datos"] == {"ocr_documentos": 2, "ocr_paginas": 5, "desde_cache": 4}
    [pagina] = [e for e in nuevos if _de_pagina(e)]
    assert (pagina["datos"]["pagina"], pagina["datos"]["n_ocr_hecho"], pagina["datos"]["n_ocr_total"]) == (2, 5, 5)
    assert segunda.model_dump() == primera.model_dump()
    assert len(ocr_falso.llamadas) == 6


def test_sin_paginas_escaneadas_no_hay_evento_de_arranque_del_ocr(tmp_path, ocr_falso, buffer_job):
    escribir(tmp_path, P1 + "030Nota.txt", ESCRITO)
    ingerir(tmp_path, _cfg(tmp_path))
    lee = _lee(buffer_job)
    assert not [e for e in lee if _de_arranque(e) or _de_pagina(e)]
    [documento] = [e for e in lee if _de_documento(e)]
    assert (documento["datos"]["n_hecho"], documento["datos"]["n_total"]) == (1, 1)


def test_un_documento_ilegible_cuenta_como_terminado(tmp_path, ocr_falso, buffer_job):
    ruta = tmp_path / "insumos" / P1 / "004Escrito.pdf"
    ruta.parent.mkdir(parents=True)
    ruta.write_bytes(b"esto no es un pdf")
    escribir(tmp_path, P1 + "030Nota.txt", ESCRITO)
    ingerir(tmp_path, _cfg(tmp_path))
    documentos = [e for e in _lee(buffer_job) if _de_documento(e)]
    assert sorted(e["datos"]["n_hecho"] for e in documentos) == [1, 2]
    assert {e["datos"]["n_total"] for e in documentos} == {2}


def test_segunda_solo_en_la_carpeta_hermana_de_la_primera(tmp_path):
    escribir(tmp_path, "01PrimeraInstancia/C01Principal/002Escrito.txt", ESCRITO)
    escribir(tmp_path, "01PrimeraInstancia/C01Principal/Sub/02 Anexos/003Escrito.txt", ESCRITO)
    escribir(tmp_path, "2ª Instancia/C01Principal/001Algo.txt", "x" * 50)
    escribir(tmp_path, "Impugnación Circuito/001Algo.txt", "x" * 50)
    ing = ingerir(tmp_path, Config())
    assert sorted(d.nombre for d in ing.documentos) == ["002Escrito.txt", "003Escrito.txt"]
    assert sorted(ing.ignorados) == ["2ª Instancia", "Impugnación Circuito"]


def test_alerta_si_se_descarta_una_sentencia_candidata(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "040OtroFallo.txt", fallo("JUZGADO TERCERO PENAL DEL CIRCUITO DE MEDELLÍN"))
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "040OtroFallo.txt").rol == "otro"
    assert any("040OtroFallo.txt" in a and "Otra sentencia" in a for a in ing.alertas)


def test_reaplicar_respeta_rol_del_usuario_en_documento_ajeno(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    ajeno = por_nombre(ing, "030Ajeno.txt")
    assert ajeno.doc_id in ing.docs_ajenos
    nuevo = reaplicar(ing, {ajeno.doc_id: "auto_concede_impugnacion"})
    assert ajeno.doc_id not in nuevo.docs_ajenos
    assert not any("se trata como ajeno" in a and ajeno.doc_id in a for a in nuevo.alertas)


def test_reaplicar_alerta_con_dos_fallos(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    notif = por_nombre(ing, "007NotificaFallo.txt")
    nuevo = reaplicar(ing, {notif.doc_id: "fallo_a_quo"})
    assert any("más de un documento con el rol «Fallo de primera instancia»" in a for a in nuevo.alertas)


def test_fecha_de_notificacion_e_impugnacion_por_contenido(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "002aNotificaAdmision.txt",
        "Outlook Notificación del auto admisorio\nDesde Juzgado 33 Penal Municipal <pmpal33med@cendoj.ramajudicial.gov.co>\nFecha Mar 2027-02-24 10:00\nPara Maria\nCordial saludo.\n",
    )
    escribir(
        tmp_path,
        P1 + "005aAmpliacion.txt",
        "Outlook Ampliación de la impugnación\nDesde Maria Prueba <maria@correo.com>\nFecha Lun 2027-03-20 09:05\nPara Juzgado 33 <pmpal33med@cendoj.ramajudicial.gov.co>\nAmplío la impugnación a la sentencia.\n",
    )
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "005aAmpliacion.txt").rol == "impugnacion"
    assert por_nombre(ing, "002aNotificaAdmision.txt").rol == "notificacion"
    f = ing.metadatos.fechas
    assert f.notificacion_fallo == "2027-03-17"
    assert f.impugnacion == "2027-03-22"


def test_docx_con_cuadro_de_texto_encabezado_y_tabla_anidada(tmp_path):
    from docx.oxml import parse_xml

    ruta = tmp_path / "insumos" / P1 / "004Fallo.docx"
    ruta.parent.mkdir(parents=True)
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "ENCABEZADO DE PRUEBA"
    p = doc.add_paragraph("Cuerpo.")
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    p._p.append(
        parse_xml(
            f'<w:r {ns}><w:pict><w:txbxContent><w:p><w:r><w:t>TEXTO EN CUADRO</w:t></w:r></w:p></w:txbxContent></w:pict></w:r>'
        )
    )
    tabla = doc.add_table(rows=1, cols=1)
    interna = tabla.rows[0].cells[0].add_table(rows=1, cols=1)
    interna.rows[0].cells[0].text = "CELDA ANIDADA"
    doc.save(ruta)
    texto = "\n".join(ingest._textos_docx(ruta))
    assert "TEXTO EN CUADRO" in texto and "ENCABEZADO DE PRUEBA" in texto
    assert "CELDA ANIDADA" in texto and texto.count("TEXTO EN CUADRO") == 1


def test_docx_casi_vacio_alerta_la_causa(tmp_path):
    ruta = tmp_path / "insumos" / P1 / "004Fallo.docx"
    ruta.parent.mkdir(parents=True)
    Document().save(ruta)
    ing = ingerir(tmp_path, Config())
    assert any("conviértalo a PDF" in a for a in ing.alertas)


def test_docx_largo_toma_la_cabecera_por_caracteres(tmp_path):
    caso_sintetico(tmp_path)
    ruta = tmp_path / "insumos" / P1 / "004Escrito.docx"
    doc = Document()
    doc.add_paragraph(ESCRITO + "relleno " * 1000 + f"Anexo de otro trámite {OTRO_CUI}")
    doc.save(ruta)
    ing = ingerir(tmp_path, Config())
    assert not any("004Escrito.docx" in a and "CUI" in a for a in ing.alertas)


PDF_CON_TEXTO = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 300]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
    b"4 0 obj<</Length 44>>stream\nBT /F1 12 Tf 20 150 Td (TEXTO DE PRUEBA) Tj ET\nendstream endobj\n"
    b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R/Size 6>>\n%%EOF\n"
)


def test_respaldo_pdfium_cuando_pypdf_falla(tmp_path, monkeypatch):
    ruta = tmp_path / "a.pdf"
    ruta.write_bytes(PDF_CON_TEXTO)

    def falla(*a, **k):
        raise RuntimeError("cryptography>=3.1 is required for AES algorithm")

    monkeypatch.setattr(ingest, "PdfReader", falla)
    monkeypatch.setattr(ingest.shutil, "which", lambda nombre: None)
    assert "TEXTO DE PRUEBA" in "".join(ingest._textos_pdf(ruta))


def test_alerta_si_falta_pdftotext(tmp_path, monkeypatch):
    pdf_en_blanco(tmp_path / "insumos" / "a.pdf")
    monkeypatch.setattr(ingest.shutil, "which", lambda nombre: None)
    ing = ingerir(tmp_path, Config(ocr=False))
    assert any("pdftotext" in a for a in ing.alertas)


def test_subcarpetas_numeradas_dentro_de_primera_no_son_segunda(tmp_path):
    escribir(tmp_path, P1 + "003Escrito.txt", ESCRITO)
    escribir(tmp_path, P1 + "010AnexosTutela/a.txt", "anexo " * 20)
    escribir(tmp_path, P1 + "024ImpugnacionAccionante/escrito.txt", "impugno " * 20)
    ing = ingerir(tmp_path, Config())
    assert ing.ignorados == []
    assert any("024ImpugnacionAccionante" in d.ruta for d in ing.documentos)


def test_ocr_con_pdf_que_pdfium_no_abre_genera_alerta(tmp_path, monkeypatch):
    import pypdfium2

    def falla(*a, **k):
        raise pypdfium2.PdfiumError("Data format error")

    monkeypatch.setattr(pypdfium2, "PdfDocument", falla)
    monkeypatch.setitem(sys.modules, "pytesseract", types.SimpleNamespace(image_to_string=lambda *a, **k: "x"))
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    pdf_en_blanco(tmp_path / "insumos" / "x.pdf", paginas=2)
    ing = ingerir(tmp_path, Config(ocr=True, cache_dir=str(tmp_path / "cache")))
    alertas = [a for a in ing.alertas if "el OCR falló" in a]
    assert len(alertas) == 1 and "«x.pdf»" in alertas[0] and "Data format error" not in alertas[0]
    assert all(p.sin_texto and not p.ocr for p in ing.documentos[0].paginas)


def test_varios_accionantes_no_se_unen(tmp_path):
    acta = ACTA + (
        "CÉDULA DE CIUDADANIA                      87654321 ANA                   OTRA PRUEBA                    DEMANDANTE/ACCIONANTE\n"
    )
    escribir(tmp_path, P1 + "001Acta.txt", acta.format(rad=CUI, clase="TUTELA"))
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.accionante == "MARIA PRUEBA UNO"
    assert any("varios accionantes" in a and "ANA OTRA PRUEBA" in a for a in ing.alertas)


def test_reaplicar_confirmar_mismo_rol_rescata_ajeno(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    ajeno = por_nombre(ing, "030Ajeno.txt")
    assert ajeno.doc_id in ing.docs_ajenos
    nuevo = reaplicar(ing, {ajeno.doc_id: ajeno.rol})
    assert nuevo.docs_ajenos == []
    assert por_nombre(nuevo, "030Ajeno.txt").rol_origen == "usuario"


def ajena(base: Path, nombre: str, texto: str) -> None:
    escribir(base, P1 + nombre, f"Constancia de otro trámite, radicado {OTRO_CUI}\n{texto}\n" + "a" * 60)


def test_ajeno_sin_nombres_del_caso_sigue_ajeno(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    assert ing.docs_revisar == []
    assert por_nombre(ing, "030Ajeno.txt").doc_id in ing.docs_ajenos


@pytest.mark.parametrize(
    "texto",
    [
        "Solicitud presentada por MARIA PRUEBA UNO ante otro despacho.",
        "Se reclama a ENTIDAD DE PRUEBA S.A. DE MEDELLIN el cumplimiento.",
        "Respuesta de otra empresa de prueba al requerimiento.",
        "Oficio dirigido al Juzgado 33 Penal Municipal de Medellín.",
        "Oficio dirigido al Juzgado Treinta y Tres Penal Municipal con Funciones de Control de Garantías.",
        "Oficio dirigido al Juzgado Treinta y Tres (33) Penal Municipal.",
        "Desde Juzgado 33 Penal Municipal Control Garantías - Antioquia - Medellín",
    ],
)
def test_ajeno_que_nombra_al_caso_queda_para_revisar(tmp_path, texto):
    caso_sintetico(tmp_path)
    ajena(tmp_path, "032Cartas.txt", texto)
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "032Cartas.txt")
    assert ing.docs_revisar == [d.doc_id]
    assert d.doc_id not in ing.docs_ajenos
    assert ing.docs_ajenos == [por_nombre(ing, "030Ajeno.txt").doc_id]
    assert any(d.doc_id in a and "para revisar" in a for a in ing.alertas)
    assert not any(d.doc_id in a and "se trata como ajeno" in a for a in ing.alertas)
    assert ing.faltantes == []
    assert Ingesta.model_validate(ing.model_dump(mode="json")) == ing


def test_para_revisar_llega_al_modelo_con_linea_de_marca(tmp_path):
    caso_sintetico(tmp_path)
    ajena(tmp_path, "032Cartas.txt", "Solicitud presentada por MARIA PRUEBA UNO.")
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "032Cartas.txt")
    texto = texto_para_llm(ing, max_chars=100000)
    cabecera = f"### DOC {d.doc_id} | {d.rol} | 032Cartas.txt\n"
    assert cabecera + ingest.AVISO_REVISAR + "\n[p. 1]\n" in texto
    assert "Solicitud presentada por MARIA PRUEBA UNO." in texto
    assert texto.count(ingest.AVISO_REVISAR) == 1
    assert "030Ajeno" not in texto
    solo = texto_para_llm(ing, {d.rol}, 100000)
    assert ingest.AVISO_REVISAR in solo


def test_marca_de_revisar_no_cuenta_en_el_truncado(tmp_path):
    caso_sintetico(tmp_path)
    ajena(tmp_path, "032Cartas.txt", "MARIA PRUEBA UNO " + "x" * 400)
    ing = ingerir(tmp_path, Config())
    texto = texto_para_llm(ing, max_chars=50)
    assert ingest.AVISO_REVISAR in texto and "[... TRUNCADO ...]" in texto


@pytest.mark.parametrize(
    "texto",
    [
        "Solicitud presentada por MARIA PRUEBA UNOS.",
        "Solicitud presentada por MARIA PRUEBA.",
        "Solicitud sobre otra EMPRESA en la EPS de prueba.",
        "Oficio dirigido al Juzgado 34 Penal Municipal de Medellín.",
        "Oficio dirigido al Juzgado 133 Penal Municipal de Medellín.",
        "Oficio dirigido al Juzgado 33 Civil Municipal de Medellín.",
    ],
)
def test_nombres_parciales_o_de_otro_juzgado_no_rescatan(tmp_path, texto):
    caso_sintetico(tmp_path)
    ajena(tmp_path, "032Cartas.txt", texto)
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "032Cartas.txt")
    assert d.doc_id in ing.docs_ajenos and ing.docs_revisar == []


def test_sin_acta_no_se_rescata_por_nombre_de_partes(tmp_path):
    escribir(tmp_path, P1 + "002Escrito.txt", ESCRITO)
    escribir(tmp_path, P1 + "003Admite.txt", ADMISORIO)
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO)
    escribir(tmp_path, P1 + "005Correo.txt", IMPUGNACION)
    ajena(tmp_path, "032Cartas.txt", "Solicitud presentada por MARIA PRUEBA UNO y por MARIA PRUEBA.")
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "032Cartas.txt")
    assert ing.metadatos.cui_1a == CUI
    assert d.doc_id in ing.docs_ajenos and ing.docs_revisar == []


def test_sin_acta_se_rescata_por_el_juzgado_a_quo(tmp_path):
    escribir(tmp_path, P1 + "002Escrito.txt", ESCRITO)
    escribir(tmp_path, P1 + "003Admite.txt", ADMISORIO)
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO)
    escribir(tmp_path, P1 + "005Correo.txt", IMPUGNACION)
    ajena(tmp_path, "032Cartas.txt", "Escrito al Juzgado 33 Penal Municipal.")
    ing = ingerir(tmp_path, Config())
    assert ing.docs_revisar == [por_nombre(ing, "032Cartas.txt").doc_id]


def test_para_revisar_no_alimenta_los_metadatos(tmp_path):
    caso_sintetico(tmp_path, con_acta_2a=False)
    escribir(
        tmp_path,
        P1 + "008Acta.txt",
        ACTA.format(rad=OTRO_CUI, clase="IMPUGNACIÓN TUTELA"),
    )
    ing = ingerir(tmp_path, Config())
    acta = por_nombre(ing, "008Acta.txt")
    assert acta.rol == "acta_reparto_2a"
    assert ing.docs_revisar == [acta.doc_id]
    assert ing.esperados_faltantes == ["acta_reparto_2a"]
    assert ing.metadatos.fechas.reparto_2a is None


def test_reaplicar_confirmar_mismo_rol_saca_el_documento_de_revisar(tmp_path):
    caso_sintetico(tmp_path)
    ajena(tmp_path, "032Cartas.txt", "Solicitud presentada por MARIA PRUEBA UNO.")
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "032Cartas.txt")
    assert ing.docs_revisar == [d.doc_id]
    nuevo = reaplicar(ing, {d.doc_id: d.rol})
    assert nuevo.docs_revisar == [] and nuevo.docs_ajenos == ing.docs_ajenos
    assert por_nombre(nuevo, "032Cartas.txt").rol_origen == "usuario"
    assert ingest.AVISO_REVISAR not in texto_para_llm(nuevo, max_chars=100000)
    assert not any("para revisar" in a and d.doc_id in a for a in nuevo.alertas)


def test_reaplicar_conserva_revisar_si_no_se_toca_el_documento(tmp_path):
    caso_sintetico(tmp_path)
    ajena(tmp_path, "032Cartas.txt", "Solicitud presentada por MARIA PRUEBA UNO.")
    ing = ingerir(tmp_path, Config())
    escrito = por_nombre(ing, "002Escrito.txt")
    nuevo = reaplicar(ing, {escrito.doc_id: "memorial"})
    assert nuevo.docs_revisar == ing.docs_revisar


# --- clasificación e identidad del caso (judicabot#41-47, #78, #79, #81) ---------------------------------------------

JUZGADO_33 = "JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIONES DE CONTROL DE GARANTÍAS DE MEDELLÍN"

FALLO_CORTO = (
    f"{JUZGADO_33}\nMedellín, doce (12) de marzo de dos mil veintisiete (2027)\nRadicado {CUI}\nSENTENCIA DE TUTELA\n"
    "Accionante: MARIA PRUEBA UNO\nANTECEDENTES\nLa accionante promovió tutela por su derecho de petición.\n"
    "CONSIDERACIONES\nCompetencia. El Despacho es competente.\nRESUELVE\nPRIMERO: Tutelar el derecho de petición.\n"
    "SEGUNDO: Si no fuere impugnada esta decisión, envíese a la Corte Constitucional para su eventual revisión.\n"
    "Notifíquese y cúmplase.\n"
)

CIERRE_DE_FALLO = "SEGUNDO: Si no fuere impugnada esta decisión, envíese a la Corte Constitucional para su eventual revisión.\n"


def alertas_de(ing: Ingesta, *claves: str) -> list[str]:
    return [a for a in ing.alertas if all(c in a for c in claves)]


def test_fallo_corto_se_reconoce_y_el_aviso_pide_verificarlo(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO_CORTO)
    ing = ingerir(tmp_path, Config())
    fallo_corto = por_nombre(ing, "004Fallo.txt")
    assert fallo_corto.rol == "fallo_a_quo"
    assert ing.faltantes == [] and ing.completo
    assert ing.metadatos.fechas.fallo_a_quo == "2027-03-12"
    assert alertas_de(ing, fallo_corto.doc_id, "es corto", "Verifique")
    assert not alertas_de(ing, "No se encontró el nombre del juzgado")


def test_texto_corto_con_antecedentes_consideraciones_y_resuelve_sin_cierre_no_es_fallo(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO_CORTO.replace(CIERRE_DE_FALLO, ""))
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "004Fallo.txt")
    assert d.rol == "otro" and ing.faltantes == ["fallo_a_quo"] and not ing.completo
    avisos = alertas_de(ing, d.doc_id, "podría ser la pieza que falta", "Fallo de primera instancia", "es corto")
    assert len(avisos) == 1 and "cámbiele el rol" in avisos[0]
    assert not alertas_de(ing, "No se encontró el nombre del juzgado")
    assert not alertas_de(ing, "se tomó como fallo")


def test_el_candidato_a_pieza_faltante_no_se_nombra_si_la_pieza_esta(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "012Auto.txt", FALLO_CORTO.replace(CIERRE_DE_FALLO, ""))
    ing = ingerir(tmp_path, Config())
    assert ing.faltantes == []
    assert not alertas_de(ing, "podría ser la pieza que falta")


def test_escrito_de_tutela_que_habla_de_respuesta_o_impugnacion_no_deja_el_caso_incompleto(tmp_path):
    caso_sintetico(tmp_path)
    tutela = ESCRITO.replace(
        "ACCIÓN DE TUTELA\n", "ACCIÓN DE TUTELA contra ENTIDAD DE PRUEBA S.A. por no tramitar la impugnación de mi dictamen y no dar respuesta de fondo\n"
    )
    escribir(tmp_path, P1 + "002Escrito.txt", tutela)
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "002Escrito.txt").rol == "escrito_tutela"
    assert ing.faltantes == []


def test_correo_de_notificacion_con_de_enviado_el_para_asunto(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "007NotificaFallo.txt",
        "De: Juzgado 33 Penal Municipal <pmpal33med@cendoj.ramajudicial.gov.co>\nEnviado el: miércoles, 17 de marzo de 2027 15:20\n"
        "Para: maria@correo.com; notificaciones@entidadprueba.ejemplo.test\nAsunto: NOTIFICACIÓN AUTO QUE CONCEDE IMPUGNACIÓN TUTELA 2027-00001\n\n"
        "Se concede la impugnación contra el fallo. Cordial saludo.\n",
    )
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "007NotificaFallo.txt").rol == "notificacion"
    assert por_nombre(ing, "006Concede.txt").rol == "auto_concede_impugnacion"
    assert destinatarios_propuestos(ing) == [
        "pmpal33med@cendoj.ramajudicial.gov.co",
        "maria@correo.com",
        "notificaciones@entidadprueba.ejemplo.test",
    ]
    assert not alertas_de(ing, "No se encontró el correo con que el juzgado notificó")
    assert not alertas_de(ing, "Hay más de un documento con el rol «Auto que concede la impugnación»")


def test_sin_correo_de_notificacion_se_avisa_que_los_borradores_saldran_sin_destinatarios(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "007NotificaFallo.txt", "Nota interna del despacho sobre el fallo. " + "texto " * 20)
    ing = ingerir(tmp_path, Config())
    assert not any(d.rol == "notificacion" for d in ing.documentos)
    aviso = alertas_de(ing, "No se encontró el correo con que el juzgado notificó", "destinatarios")
    assert len(aviso) == 1 and "revise su rol" in aviso[0]


def test_correo_de_la_accionada_que_solo_se_pronuncia_no_cuenta_como_impugnacion(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "010Pronuncia.txt",
        "De: ENTIDAD PRUEBA <notificaciones@entidadprueba.ejemplo.test>\nEnviado el: martes, 6 de abril de 2027 9:54\n"
        "Para: pmpal33med@cendoj.ramajudicial.gov.co\nAsunto: Pronunciamiento sobre la impugnación\n\nNos pronunciamos frente a la impugnación del fallo.\n",
    )
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "010Pronuncia.txt").rol == "correo"
    assert not alertas_de(ing, "Hay más de un documento con el rol «Impugnación»")


def test_dos_impugnaciones_se_avisan_con_el_remitente_de_cada_una(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "011Impugna.txt",
        "De: Otra Persona <otra@correo.com>\nEnviado el: miércoles, 24 de marzo de 2027 9:54\n"
        "Para: pmpal33med@cendoj.ramajudicial.gov.co\nAsunto: IMPUGNACIÓN fallo\n\nAdjunto escrito de impugnación.\n",
    )
    ing = ingerir(tmp_path, Config())
    aviso = alertas_de(ing, "Hay más de un documento con el rol «Impugnación»")
    assert len(aviso) == 1
    assert "(de Maria Prueba)" in aviso[0] and "(de Otra Persona)" in aviso[0] and "revise cada uno" in aviso[0]


def test_autos_con_informe_secretarial_se_reconocen_y_no_duplican_el_escrito_de_tutela(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "003Admite.txt",
        "SECRETARÍA\nINFORME SECRETARIAL: Señor Juez, le informo que se recibió por reparto la acción de tutela de MARIA PRUEBA UNO.\n" + ADMISORIO,
    )
    escribir(
        tmp_path,
        P1 + "006Concede.txt",
        "Al Despacho de la señora Juez, le informo que la accionante presentó escrito de impugnación.\n" + CONCEDE,
    )
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "003Admite.txt").rol == "auto_admisorio"
    assert por_nombre(ing, "006Concede.txt").rol == "auto_concede_impugnacion"
    assert [d.nombre for d in ing.documentos if d.rol == "escrito_tutela"] == ["002Escrito.txt"]
    assert ing.metadatos.fechas.admision == "2027-02-23" and ing.metadatos.fechas.concesion_impugnacion == "2027-03-27"
    assert not alertas_de(ing, "Hay más de un documento")


ROTULOS = {"escrito_tutela": "Escrito de tutela", "auto_admisorio": "Auto admisorio", "auto_concede_impugnacion": "Auto que concede la impugnación"}


@pytest.mark.parametrize("rol", ["escrito_tutela", "auto_admisorio", "auto_concede_impugnacion"])
def test_dos_documentos_con_el_mismo_rol_de_pieza_unica_se_avisan(tmp_path, rol):
    caso_sintetico(tmp_path)
    segundo = {
        "escrito_tutela": ESCRITO.replace("MARIA PRUEBA", "JUAN OTRO"),
        "auto_admisorio": ADMISORIO.replace("veintitrés (23)", "veinticuatro (24)"),
        "auto_concede_impugnacion": CONCEDE.replace("veintisiete (27)", "veintiocho (28)"),
    }[rol]
    escribir(tmp_path, P1 + "012Repetido.txt", segundo)
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "012Repetido.txt").rol == rol
    assert len(alertas_de(ing, f"Hay más de un documento con el rol «{ROTULOS[rol]}»", "012Repetido.txt")) == 1


@pytest.mark.parametrize(
    "encabezado",
    [
        "Al Juzgado Treinta y Tres Penal Municipal\nMedellín",
        "Dr. RICARDO SALAZAR\nJuez Treinta y Tres Penal Municipal",
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL",
    ],
)
def test_impugnacion_con_verbo_y_sin_saludo_de_juez(tmp_path, encabezado):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path,
        P1 + "005Correo.txt",
        f"Medellín, 22 de marzo de 2027\n{encabezado}\nRef: Tutela {CUI}\nYo, MARIA PRUEBA UNO, IMPUGNO el fallo del 12 de marzo de 2027. " + "argumentos " * 20,
    )
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "005Correo.txt").rol == "impugnacion"
    assert ing.faltantes == []
    assert ing.metadatos.fechas.impugnacion == "2027-03-22"


def test_escrito_que_solo_nombra_la_impugnacion_no_la_reemplaza_pero_se_senala_como_candidato(tmp_path):
    caso_sintetico(tmp_path, con_acta_2a=False)
    escribir(
        tmp_path,
        P1 + "005Correo.txt",
        f"Medellín, 22 de marzo de 2027\nJuzgado Treinta y Tres Penal Municipal\nRef: Tutela {CUI}\n"
        "La impugnación del fallo fue concedida por el despacho. Notifíquese y cúmplase. " + "texto " * 20,
    )
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "005Correo.txt")
    assert d.rol != "impugnacion" and ing.faltantes == ["impugnacion"]
    aviso = alertas_de(ing, d.doc_id, "podría ser la pieza que falta", "Impugnación")
    assert len(aviso) == 1 and "providencia del juzgado" in aviso[0]


def test_con_dos_fallos_del_caso_se_conserva_el_mas_reciente_y_el_aviso_da_las_dos_fechas(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "010FalloPosterior.txt", FALLO.replace("doce (12) de marzo", "treinta (30) de junio"))
    ing = ingerir(tmp_path, Config())
    anulado, vigente = por_nombre(ing, "004Fallo.txt"), por_nombre(ing, "010FalloPosterior.txt")
    assert (anulado.rol, vigente.rol) == ("otro", "fallo_a_quo")
    assert ing.metadatos.fechas.fallo_a_quo == "2027-06-30"
    aviso = alertas_de(ing, anulado.doc_id, "Otra sentencia del mismo caso")
    assert len(aviso) == 1
    assert "004Fallo.txt 12/03/2027" in aviso[0] and "010FalloPosterior.txt 30/06/2027" in aviso[0]
    assert "cámbiele el rol a «Fallo de primera instancia»" in aviso[0]


def test_el_orden_de_los_archivos_no_decide_entre_dos_fallos_con_fechas_distintas(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO.replace("doce (12) de marzo", "treinta (30) de junio"))
    escribir(tmp_path, P1 + "010FalloAnterior.txt", FALLO)
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "004Fallo.txt").rol == "fallo_a_quo"
    assert por_nombre(ing, "010FalloAnterior.txt").rol == "otro"
    assert ing.metadatos.fechas.fallo_a_quo == "2027-06-30"


def test_fallos_con_la_misma_fecha_se_desempatan_por_paginas_y_el_aviso_lo_dice(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "010FalloCopia.txt", FALLO + "\fpágina adicional " + "texto " * 100)
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "010FalloCopia.txt").rol == "fallo_a_quo"
    aviso = alertas_de(ing, "Otra sentencia del mismo caso", "por tener más páginas")
    assert len(aviso) == 1 and "12/03/2027" in aviso[0]


def test_el_unico_fallo_con_otro_cui_se_conserva_y_se_avisa(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "004Fallo.txt", fallo(JUZGADO_33, OTRO_CUI))
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "004Fallo.txt")
    assert d.rol == "fallo_a_quo" and d.doc_id not in ing.docs_ajenos
    assert ing.faltantes == [] and ing.completo
    aviso = alertas_de(ing, d.doc_id, "figura como «Fallo de primera instancia»", OTRO_CUI, "revisar")
    assert len(aviso) == 1 and "cámbiele el rol" in aviso[0]


def test_el_fallo_de_otro_cui_se_descarta_si_hay_otro_fallo_del_caso(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "010FalloAjeno.txt", fallo(JUZGADO_33, OTRO_CUI))
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "004Fallo.txt").rol == "fallo_a_quo"
    ajeno = por_nombre(ing, "010FalloAjeno.txt")
    assert ajeno.rol == "otro" and "Sentencia de otro radicado" in ajeno.evidencia


def foraneo(radicado: str, accionante: str = "JUAN OTRO", accionada: str = "OTRA EPS") -> str:
    return (
        f"JUZGADO NOVENO PENAL MUNICIPAL\nMedellín, quince (15) de septiembre de dos mil veintisiete (2027)\nRadicado {radicado}\n"
        f"SE ADMITE la acción de tutela promovida por {accionante} contra {accionada}. Notifíquese y cúmplase.\n"
    )


def test_documentos_de_otro_proceso_sin_cui_de_23_digitos_no_entran_como_si_fueran_del_caso(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "010AdmiteOtro.txt", foraneo("2026-00991"))
    escribir(tmp_path, P1 + "011AdmiteOtro2.txt", foraneo("2026-00992"))
    ing = ingerir(tmp_path, Config())
    primero, segundo = por_nombre(ing, "010AdmiteOtro.txt"), por_nombre(ing, "011AdmiteOtro2.txt")
    assert {primero.doc_id, segundo.doc_id} <= set(ing.docs_ajenos)
    assert por_nombre(ing, "003Admite.txt").doc_id not in ing.docs_ajenos
    assert alertas_de(ing, primero.doc_id, "sus radicados (2026-00991)", "se trata como ajeno")
    assert alertas_de(ing, segundo.doc_id, "sus radicados (2026-00992)", "se trata como ajeno")
    llm = texto_para_llm(ing, max_chars=100000)
    assert "JUAN OTRO" not in llm and "OTRA EPS" not in llm
    assert not alertas_de(ing, "Hay más de un documento con el rol «Auto admisorio»")


def test_documento_de_otro_radicado_corto_que_nombra_a_las_partes_del_caso_queda_para_revisar(tmp_path):
    caso_sintetico(tmp_path)
    escribir(
        tmp_path, P1 + "010AdmiteOtro.txt", foraneo("2026-00991", "MARIA PRUEBA UNO", "ENTIDAD DE PRUEBA S.A. DE MEDELLIN")
    )
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "010AdmiteOtro.txt")
    assert d.doc_id in ing.docs_revisar and d.doc_id not in ing.docs_ajenos
    assert alertas_de(ing, d.doc_id, "sus radicados (2026-00991)", "queda para revisar")


@pytest.mark.parametrize(
    "texto",
    [
        f"JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nMedellín, 16 de septiembre de 2027\nRadicado 2027-00001\nSE ADMITE la acción de tutela. Notifíquese y cúmplase.\n",
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nMedellín, 2027-09-16\nSE ADMITE la acción de tutela. Notifíquese y cúmplase.\n",
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nFecha 16/09/2027 8:12\nRad. 2027 - 00001 - 00\nSE ADMITE la acción de tutela. Notifíquese y cúmplase.\n",
    ],
)
def test_un_auto_con_el_radicado_corto_del_caso_o_con_una_fecha_no_es_ajeno(tmp_path, texto):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "010Admite2.txt", texto)
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "010Admite2.txt")
    assert d.doc_id not in ing.docs_ajenos and d.doc_id not in ing.docs_revisar
    assert not alertas_de(ing, d.doc_id, "no corresponden al caso")


def test_actas_con_radicados_distintos_se_resuelve_por_el_resto_del_expediente_y_se_avisa(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "001ActaReparto.txt", ACTA.format(rad="05001408800920260099900", clase="TUTELA"))
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.cui_1a == CUI
    aviso = alertas_de(ing, "Radicados distintos entre las actas de reparto")
    assert len(aviso) == 1
    assert "050014088009202600999 en 001ActaReparto.txt" in aviso[0] and "050014088033202700001 en 008Acta.txt" in aviso[0]
    assert "se toma 050014088033202700001 porque en todo el expediente lo traen" in aviso[0]
    acta_equivocada = por_nombre(ing, "001ActaReparto.txt")
    assert acta_equivocada.doc_id in ing.docs_revisar or acta_equivocada.doc_id in ing.docs_ajenos
    assert por_nombre(ing, "004Fallo.txt").rol == "fallo_a_quo" and ing.faltantes == []


def test_actas_con_radicados_distintos_y_sin_otro_documento_que_desempate_gana_la_de_la_impugnacion(tmp_path):
    escribir(tmp_path, P1 + "001ActaReparto.txt", ACTA.format(rad="05001408800920260099900", clase="TUTELA"))
    escribir(tmp_path, P1 + "002ActaImpugnacion.txt", ACTA.format(rad=CUI[:21] + "01", clase="IMPUGNACIÓN TUTELA"))
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.cui_1a == CUI
    aviso = alertas_de(ing, "Radicados distintos entre las actas de reparto", "ningún otro documento desempata")
    assert len(aviso) == 1 and "del acta de la impugnación o el primero por orden de archivo" in aviso[0]


def test_actas_del_mismo_caso_no_generan_aviso_de_radicados_distintos(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingerir(tmp_path, Config())
    assert not alertas_de(ing, "Radicados distintos")
    assert ing.metadatos.cui_1a == CUI and ing.metadatos.cui_2a == CUI[:21] + "01"
