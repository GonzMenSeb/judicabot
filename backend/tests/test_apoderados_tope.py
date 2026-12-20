"""Identificar apoderados con un expediente largo (#255).

Tres entidades con abogado y una contestación de 79 páginas con poderes, certificados y anexos: el tope de lo que lee
el modelo no puede dejar sin lugar a la firma de una apoderada, y la red de seguridad avisa una vez por archivo, con el
nombre que consta junto a cada tarjeta. Todo con partes, abogados y radicado inventados y el proveedor de prueba."""

from __future__ import annotations

import json
import re

import pytest
from test_apoderados import ACCIONANTE, certificado, doc, expediente, sin_red  # noqa: F401

from tutela2 import apoderados, ingest, llm
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient
from tutela2.models import ApoderadosLLM, Ingesta

OPERADOR_A = "ORBITA MOVIL DE COLOMBIA S.A.S."
OPERADOR_B = "CONEXIONES DEL NORTE S.A.S."
SECRETARIA = "SECRETARÍA DE TECNOLOGÍAS DE LA INFORMACIÓN DE MEDELLÍN"
ABOGADA_A = "ANDREA PAOLA GIRALDO MONTOYA"
ABOGADA_B = "LAURA MARCELA OSORIO RENDÓN"
ABOGADO_C = "SANDRA PATRICIA VELEZ ARANGO"
REPRESENTANTE_B = "JORGE ENRIQUE PALACIO VARGAS"
RELLENO = " ".join(["La entidad actúa por intermedio de su apoderado y sostiene que el servicio se prestó con normalidad."] * 30)


def _cuerpo(prefijo: str, n: int) -> list[str]:
    return [f"{prefijo}, página {i}. El apoderado de la entidad expone lo siguiente. {RELLENO}" for i in range(2, n + 1)]


def contestacion_de_a() -> list[str]:
    primera = (
        f"Medellín\nSeñor Juez\nReferencia: contestación. Accionante {ACCIONANTE}. Accionada {OPERADOR_A}.\n{RELLENO}\n"
        f"La suscrita abogada {ABOGADA_A}, con T.P. No. 287.415 del C. S. de la J., obrando como apoderada de {OPERADOR_A}."
    )
    return [primera, *_cuerpo("Contestación de A", 60)]


def contestacion_de_b() -> list[str]:
    """79 páginas: oficio (1), texto (2 a 13), firma (14), poder (15), certificados (16 a 52), anexos (53 a 74) y más certificados."""
    paginas = [f"Medellín\nOficio remisorio\nSeñor Juez\nReferencia: contestación. Accionante {ACCIONANTE}. Accionada {OPERADOR_B}."]
    paginas += _cuerpo("Contestación de B", 13)[:12]
    paginas.append(
        f"Cordialmente,\nLa suscrita doctora {ABOGADA_B}, apoderada de {OPERADOR_B}, identificada con C.C. 43.222.111 y T.P. 311.234 del C. S. de la J."
    )
    paginas.append(
        f"Poder especial\n{REPRESENTANTE_B}, representante legal de {OPERADOR_B}, confiero poder especial, amplio y suficiente a la doctora {ABOGADA_B}, "
        "T.P. 311.234, para que conteste la acción de tutela."
    )
    paginas.append(certificado(nombrado=REPRESENTANTE_B, sociedad=OPERADOR_B) + "\n" + "Registro mercantil. " * 200)
    paginas += [f"Cámara de Comercio, hoja {i}. Matrícula mercantil y objeto social. " + "Texto del certificado. " * 200 for i in range(17, 53)]
    tarjetas = ["366", "4482", "4446673", "1234", "2301", "55123", "777", "9120", "88123", "4410", "365", "612", "7003", "2288"]
    paginas += [f"Anexo {i}. {RELLENO}\nRevisor fiscal\nT.P. {tarjetas[(i - 53) % len(tarjetas)]}\n" + "Estado financiero. " * 150 for i in range(53, 75)]
    paginas += [f"Cámara de Comercio, hoja {i}. Texto del certificado. " + "Texto del certificado. " * 200 for i in range(75, 80)]
    return paginas


def contestacion_de_c() -> list[str]:
    return [f"Señor Juez\nContestación de {SECRETARIA}\nLa abogada doctora {ABOGADO_C}, apoderada, T.P. 150.331.\nAtentamente"]


def expediente_largo() -> Ingesta:
    return expediente(
        doc("1a-005", "contestacion", contestacion_de_a()),
        doc("1a-010", "contestacion", contestacion_de_b()),
        doc("1a-012", "contestacion", contestacion_de_c()),
        accionadas=(OPERADOR_A, OPERADOR_B),
        vinculadas=(SECRETARIA,),
    )


def identificar(ing: Ingesta, tope: int = 150_000):
    texto, alertas = ingest.paginas_para_apoderados(ing, tope)
    user = llm.seccion("DOCUMENTOS", texto) + "\n" + llm.seccion(
        "METADATOS", json.dumps({c: getattr(ing.metadatos, c) for c in apoderados.CAMPOS_PARTES}, ensure_ascii=False)
    )
    propuesta, _ = FakeClient().estructurado("apoderados", "s", user, ApoderadosLLM, Config(llm=LLMConfig(proveedor="fake")))
    return texto, alertas, apoderados.verificar(propuesta, ing, ing.metadatos)


def paginas_de(texto: str, doc_id: str) -> list[int]:
    bloque = re.search(rf"### DOC {doc_id} \|.*?(?=\n\n### DOC |\Z)", texto, re.S)
    return [int(n) for n in re.findall(r"^\[p\. (\d+)\]", bloque.group(), re.M)] if bloque else []


def test_la_apoderada_que_firma_una_contestacion_larga_queda_identificada():
    ing = expediente_largo()
    texto, alertas, ident = identificar(ing)
    assert len(texto) <= 150_000
    assert {1, 14, 15} <= set(paginas_de(texto, "1a-010"))
    assert 1 in paginas_de(texto, "1a-012")
    assert sorted(a.nombre for a in ident.apoderados) == sorted([ABOGADA_A, ABOGADA_B, ABOGADO_C])
    por_nombre = {a.nombre: a for a in ident.apoderados}
    assert por_nombre[ABOGADA_B].parte == OPERADOR_B and por_nombre[ABOGADA_B].tarjeta == "311234"
    assert por_nombre[ABOGADA_B].poderes
    assert len(alertas) == 1 and alertas[0].startswith("ALERTA: Identificación de apoderados")


def test_con_tres_entidades_y_una_contestacion_larga_la_red_de_seguridad_no_inunda_el_fallo():
    _, _, ident = identificar(expediente_largo())
    assert len(ident.alertas) == 1
    assert ident.alertas[0].startswith("ALERTA: En 1a-010 (1a-010.pdf), constan ")
    assert "tarjetas profesionales que no corresponden a ningún apoderado identificado" in ident.alertas[0]


def test_el_tope_se_llena_por_niveles_y_por_turnos_entre_los_archivos():
    ing = expediente_largo()
    texto, _ = ingest.paginas_para_apoderados(ing, 30_000)
    assert len(texto) <= 30_000
    assert {1, 14, 15} <= set(paginas_de(texto, "1a-010"))
    assert {1} <= set(paginas_de(texto, "1a-005")) and 1 in paginas_de(texto, "1a-012")
    cuerpo_a = [n for n in paginas_de(texto, "1a-005") if n > 1]
    cuerpo_b = [n for n in paginas_de(texto, "1a-010") if 2 <= n <= 13]
    assert cuerpo_a and cuerpo_b and abs(len(cuerpo_a) - len(cuerpo_b)) <= 1
    assert not [n for n in paginas_de(texto, "1a-010") if n >= 16 and n != 53]


def test_el_orden_de_los_archivos_no_decide_quien_se_queda_sin_pagina():
    a, b, c = (doc("1a-005", "contestacion", contestacion_de_a()), doc("1a-010", "contestacion", contestacion_de_b()), doc("1a-012", "contestacion", contestacion_de_c()))
    kw = dict(accionadas=(OPERADOR_A, OPERADOR_B), vinculadas=(SECRETARIA,))
    for orden in ((a, b, c), (c, b, a), (b, c, a)):
        _, _, ident = identificar(expediente(*orden, **kw))
        assert {x.nombre for x in ident.apoderados} == {ABOGADA_A, ABOGADA_B, ABOGADO_C}


def test_lo_que_se_omite_va_de_menos_a_mas_pertinente():
    por_nivel = {
        "firma": "Señor Juez\nLa abogada doctora ANA MARÍA LÓPEZ RUIZ, apoderada, T.P. 99.887.\n",
        "cuerpo": "El apoderado de la entidad sostiene que el servicio se prestó.\n",
        "anexo": "Certificación de la entidad. El apoderado figura en el anexo.\n",
    }
    paginas = [por_nivel["firma"] + "x " * 300, por_nivel["cuerpo"] + "y " * 300, por_nivel["cuerpo"] + "z " * 300, por_nivel["firma"] + "w " * 300]
    ing = expediente(doc("1a-001", "contestacion", paginas), doc("1a-002", "anexo", [certificado() + " " + "c " * 1500]))
    texto, alertas = ingest.paginas_para_apoderados(ing, 2_400)
    assert paginas_de(texto, "1a-001")[0] == 1 and 4 in paginas_de(texto, "1a-001")
    assert "CERTIFICADO DE EXISTENCIA" not in texto
    assert len(alertas) == 1
    assert "Las páginas con firma, tarjeta profesional o poder se enviaron completas" in alertas[0]


def test_si_no_caben_ni_las_firmas_la_alerta_lo_dice_sin_tranquilizar():
    paginas = [f"Señor Juez\nLa abogada doctora ANA MARÍA LÓPEZ RUIZ, apoderada, T.P. 99.88{i}.\n" + "x " * 400 for i in range(6)]
    ing = expediente(doc("1a-001", "contestacion", paginas))
    texto, alertas = ingest.paginas_para_apoderados(ing, 1_800)
    assert len(texto) <= 1_800
    assert alertas[0].endswith("Puede faltar algún abogado o poder.")
    assert "se enviaron completas" not in alertas[0]


@pytest.mark.parametrize(
    ("tope", "esperado"),
    [(3_000, "se omitió 1 página (1a-001: 1)"), (2_000, "se omitieron 2 páginas (1a-001: 2)")],
)
def test_la_alerta_del_tope_concuerda_en_numero_y_dice_de_que_archivos(tope, esperado):
    paginas = [f"Contestación, página {i}. El apoderado judicial responde.\n" + "x " * 400 for i in range(1, 5)]
    ing = expediente(doc("1a-001", "contestacion", paginas))
    texto, alertas = ingest.paginas_para_apoderados(ing, tope)
    assert len(alertas) == 1 and f"superan el tope de {tope} caracteres; {esperado}." in alertas[0]
    assert paginas_de(texto, "1a-001")[0] == 1 and 4 in paginas_de(texto, "1a-001")


def test_el_archivo_con_muchas_paginas_omitidas_se_nombra_primero():
    ing = expediente_largo()
    _, alertas = ingest.paginas_para_apoderados(ing, 150_000)
    m = re.search(r"se omitieron (\d+) páginas \(([^)]*)\)", alertas[0])
    assert m and int(m.group(1)) > 40
    pares = [p.split(": ") for p in m.group(2).split(", ")]
    assert [int(n) for _, n in pares] == sorted((int(n) for _, n in pares), reverse=True)
    assert {d for d, _ in pares} <= {"1a-005", "1a-010", "1a-012"}


def test_sin_tope_excedido_no_hay_alerta_y_siguen_las_mismas_paginas():
    ing = expediente(doc("1a-001", "contestacion", contestacion_de_c()))
    texto, alertas = ingest.paginas_para_apoderados(ing, 150_000)
    assert alertas == [] and paginas_de(texto, "1a-001") == [1]


# --- La red de seguridad ---


def hallazgos(*escritos: str) -> list[str]:
    ing = expediente(doc("1a-001", "contestacion", list(escritos)))
    return apoderados.verificar(ApoderadosLLM(), ing, ing.metadatos).alertas


def test_un_archivo_con_varias_tarjetas_da_una_sola_alerta_con_los_nombres():
    pagina_1 = f"Atentamente,\n\n{ABOGADA_B}\nC.C. 43.222.111\nT.P. 311.234 del C.S. de la J.\nApoderada"
    pagina_2 = f"Poder especial. Confiero poder al doctor CARLOS ALBERTO RÍOS MESA, abogado con T.P. No. 99.887 del C. S. de la J."
    pagina_3 = "Estados financieros\nRevisor fiscal\nT.P. 4482"
    alertas = hallazgos(pagina_1, pagina_2, pagina_3)
    assert alertas == [
        "ALERTA: En 1a-001 (1a-001.pdf), constan 3 tarjetas profesionales que no corresponden a ningún apoderado identificado: "
        f"311234 junto al nombre {ABOGADA_B} (p. 1); 99887 junto al nombre CARLOS ALBERTO RÍOS MESA (p. 2); "
        "1 número sin nombre al lado (p. 3); revise si actúa un abogado que no se identificó."
    ]


def test_una_sola_tarjeta_conserva_el_formato_de_siempre_y_agrega_el_nombre():
    [alerta] = hallazgos(f"{ABOGADA_B}, abogada con T.P. 311.234.")
    assert alerta == (
        f"ALERTA: En 1a-001 (1a-001.pdf), p. 1, consta la tarjeta profesional 311234 junto al nombre {ABOGADA_B}, que no "
        "corresponde a ningún apoderado identificado; revise si actúa un abogado que no se identificó."
    )
    [sin_nombre] = hallazgos("Folio 12\nT.P. 55123")
    assert sin_nombre == (
        "ALERTA: En 1a-001 (1a-001.pdf), p. 1, consta la tarjeta profesional 55123, que no corresponde a ningún apoderado "
        "identificado; revise si actúa un abogado que no se identificó."
    )


def test_el_nombre_se_toma_aunque_la_sociedad_vaya_entre_el_nombre_y_la_tarjeta():
    escrito = f"La suscrita doctora {ABOGADA_B.title()}, apoderada de {OPERADOR_B}, identificada con C.C. 43.222.111 y T.P. 311.234 del C. S. de la J."
    [alerta] = hallazgos(escrito)
    assert f"311234 junto al nombre {ABOGADA_B.title()}," in alerta
    assert "CONEXIONES" not in alerta


def test_el_nombre_puede_ir_despues_de_la_tarjeta():
    [alerta] = hallazgos(f"Obra la tarjeta profesional No. 311.234 de la abogada {ABOGADA_B.title()}.")
    assert f"311234 junto al nombre {ABOGADA_B.title()}," in alerta


@pytest.mark.parametrize(
    "escrito",
    [
        "Folio\nT.P. 366",
        "Estados financieros\nRevisor fiscal\nT.P. 612",
        "Referencia\nTP 777",
    ],
)
def test_un_numero_de_tres_digitos_sin_nombre_no_cuenta_como_tarjeta(escrito):
    assert hallazgos(escrito) == []


def test_un_numero_de_tres_digitos_con_nombre_si_cuenta():
    [alerta] = hallazgos(f"Doctora {ABOGADA_B} T.P. 366 del C. S. de la J.")
    assert f"tarjeta profesional 366 junto al nombre {ABOGADA_B}" in alerta


@pytest.mark.parametrize("escrito", ["Doctor CARLOS ALBERTO RÍOS MESA, T.P. 4446673", "Contador JUAN CARLOS PEREZ GOMEZ T.P. 123456-T"])
def test_ni_un_numero_de_siete_digitos_ni_el_de_un_contador_se_toman_por_la_tarjeta_de_un_abogado(escrito):
    assert hallazgos(escrito) == []


def test_el_nombre_de_una_parte_no_se_toma_por_el_de_un_abogado():
    [alerta] = hallazgos(f"Accionante: {ACCIONANTE}\nT.P. 45678")
    assert "junto al nombre" not in alerta and "consta la tarjeta profesional 45678," in alerta


def test_un_numero_avisado_en_un_archivo_no_se_repite_en_otro_y_cada_archivo_lleva_su_alerta():
    ing = expediente(
        doc("1a-001", "contestacion", [f"{ABOGADA_B}, abogada con T.P. 311.234."]),
        doc("1a-002", "memorial", [f"{ABOGADA_B}, abogada con T.P. 311.234.", f"{ABOGADO_C}, abogada con T.P. 150.331."]),
        doc("1a-003", "anexo", [f"{ABOGADO_C}, abogada con T.P. 150.331."]),
    )
    ident = apoderados.verificar(ApoderadosLLM(), ing, ing.metadatos)
    assert [a.split(",")[0] for a in ident.alertas] == ["ALERTA: En 1a-001 (1a-001.pdf)", "ALERTA: En 1a-002 (1a-002.pdf)"]
    assert "311234" in ident.alertas[0] and "311234" not in ident.alertas[1] and "150331" in ident.alertas[1]


def test_la_lista_de_tarjetas_con_nombre_tiene_tope_y_dice_cuantas_faltan():
    nombres = ["MARIA ELENA TORO ÁLVAREZ", "JUAN DAVID ARIAS PINEDA", "LUISA FERNANDA OSORIO DÍAZ", "PEDRO PABLO GÓMEZ RUIZ", "ANA LUCÍA MEJÍA SOTO", "DIEGO ARMANDO PÉREZ LUNA"]
    paginas = [f"{n}, abogado con T.P. {100_000 + 1_111 * i}." for i, n in enumerate(nombres)]
    [alerta] = hallazgos(*paginas)
    assert "constan 6 tarjetas profesionales" in alerta and "2 más con nombre" in alerta
    assert alerta.count("junto al nombre") == 4


def test_ninguna_alerta_de_tarjetas_lleva_una_cedula():
    escrito = f"{ABOGADA_B}, cédula 43.222.111, T.P. 311.234 y otra T.P. 4446673"
    alertas = hallazgos(escrito)
    assert alertas and "43222111" not in " ".join(alertas) and "43.222.111" not in " ".join(alertas) and "4446673" not in " ".join(alertas)
