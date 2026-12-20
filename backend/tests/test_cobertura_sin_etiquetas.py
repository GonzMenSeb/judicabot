"""Cobertura de los reparos cuando el modelo no etiqueta los párrafos (#270): la matriz de casos.

Con ``reparo_ids`` vacío en todos los párrafos, el texto puede tratar cada reparo y aun así salían tantas alertas «no se trata»
como reparos. Ahora, con los textos a la vista, es una sola alerta que dice que no hubo etiquetas y qué reparos parece tratar el
texto (por su identificador, su número u ordinal, o las raíces que distinguen su síntesis); con ``exigir_etiquetas`` es el
bloqueo que pide etiquetar. Con alguna etiqueta, o sin los textos, se conserva el aviso por reparo de siempre.
"""

from __future__ import annotations

import pytest

from tutela2 import lint
from tutela2.models import Decision, DisposicionReparo, Reparo

BLOQUEA, ALERTA = lint.BLOQUEA, lint.ALERTA

REPAROS = [
    Reparo(id="R1", sintesis="El juez desconoció la urgencia del procedimiento quirúrgico ordenado por el médico tratante", doc_id="1a-005", cita_literal="x"),
    Reparo(id="R2", sintesis="La entidad nunca autorizó los insumos hospitalarios requeridos para la recuperación", doc_id="1a-005", cita_literal="x"),
    Reparo(id="R3", sintesis="No se valoraron los conceptos médicos aportados con la tutela sobre la inmediatez", doc_id="1a-005", cita_literal="x"),
]
TEXTOS_CON_IDS = [
    "Sobre el reparo R1, el Despacho considera que el juez sí valoró lo ocurrido.",
    "En cuanto al R2, la entidad respondió dentro del término.",
    "El reparo R3 tampoco prospera.",
    "Frente a las órdenes, el plazo de cuarenta y ocho (48) horas es proporcional.",
]
SIN_ETIQUETAS = [[], [], [], []]


def msgs(ids=SIN_ETIQUETAS, textos=TEXTOS_CON_IDS, reparos=REPAROS, decision=None, **kw):
    return lint.cobertura_reparos(ids, reparos, decision, textos=textos, **kw)


def test_todos_sin_etiquetas_y_el_texto_nombra_cada_reparo_es_una_sola_alerta_que_no_los_da_por_faltantes():
    [m] = msgs()
    assert m.startswith(ALERTA + "Caso concreto: el modelo no etiquetó los párrafos")
    assert "ninguno de los 4 párrafos indica en reparo_ids los reparos que trata" in m
    assert "Por el texto, parece tratar los reparos R1, R2 y R3; compruébelo antes de firmar." in m
    assert "no se trata en ningún párrafo" not in m


def test_el_mismo_caso_con_exigir_etiquetas_bloquea_y_pide_los_identificadores():
    [m] = msgs(exigir_etiquetas=True)
    assert m.startswith(BLOQUEA + "Caso concreto: ninguno de los 4 párrafos indica en reparo_ids los reparos que trata.")
    assert "reparos (R1, R2, R3) que resuelve" in m and "procedibilidad" in m


def test_el_texto_que_no_nombra_ningun_reparo_se_dice_sin_inventar_cobertura():
    [m] = msgs(textos=["El Despacho analiza el asunto.", "Otra consideración general sin relación."])
    assert "Por el texto tampoco se encontró ninguna referencia a los reparos: revíselo antes de firmar." in m


def test_si_el_texto_trata_unos_y_no_otros_la_alerta_los_separa():
    [m] = msgs(textos=["Sobre el reparo R1, el Despacho decide.", "Una consideración sin relación."])
    assert "parece tratar el reparo R1, pero no se encontró ninguna referencia a los reparos R2 y R3: revise si falta" in m


@pytest.mark.parametrize(
    "texto, tratados",
    [
        pytest.param("En cuanto al primer reparo, no prospera. El segundo reparo tampoco.", {"R1", "R2"}, id="ordinales"),
        pytest.param("El reparo 3 es infundado y el reparo número 1 también.", {"R3", "R1"}, id="numeros"),
        pytest.param("El reparo R10 no es el R1.", {"R1"}, id="id-sin-confundir-R10-con-R1"),
        pytest.param("La r1 minúscula no es un identificador, ni xR2.", set(), id="solo-el-identificador-exacto"),
        pytest.param(
            "El Despacho observa que el juez no desconoció la urgencia del procedimiento quirúrgico ordenado por el médico.",
            {"R1"},
            id="raices-de-la-sintesis",
        ),
        pytest.param("El Despacho observa que la urgencia es un asunto de salud.", set(), id="una-sola-palabra-no-basta"),
    ],
)
def test_como_se_deduce_lo_que_trata_el_texto(texto, tratados):
    assert lint.reparos_tratados_en_el_texto([texto], REPAROS) == tratados


def test_con_alguna_etiqueta_se_conserva_el_aviso_por_reparo():
    m = msgs(ids=[["R1"], [], [], []])
    assert m == [
        f"{ALERTA}El reparo R2 no se trata en ningún párrafo ni bloque.",
        f"{ALERTA}El reparo R3 no se trata en ningún párrafo ni bloque.",
    ]
    assert msgs(ids=[["R1"], ["R2", "R3"], [], []]) == []


def test_las_etiquetas_con_identificadores_que_no_existen_no_cuentan_como_vacias():
    m = msgs(ids=[["R9"], [], [], []])
    assert [x.split(" ")[3] for x in m] == ["R1", "R2", "R3"]


def test_los_reparos_absorbidos_no_se_exigen():
    decision = Decision(
        accion="decidir", resultado="CONFIRMAR", sustitutiva="NEGAR",
        por_reparo=[DisposicionReparo(reparo_id="R2", disposicion="ABSORBIDO"), DisposicionReparo(reparo_id="R3", disposicion="ABSORBIDO")],
    )
    [m] = msgs(decision=decision, exigir_etiquetas=True)
    assert "reparos (R1) que resuelve" in m
    todos = Decision(
        accion="decidir", resultado="CONFIRMAR", sustitutiva="NEGAR",
        por_reparo=[DisposicionReparo(reparo_id=r.id, disposicion="ABSORBIDO") for r in REPAROS],
    )
    assert msgs(decision=todos) == [] and msgs(decision=todos, exigir_etiquetas=True) == []


def test_sin_reparos_o_sin_parrafos_no_hay_nada_que_etiquetar():
    assert msgs(reparos=[]) == []
    assert msgs(ids=[], textos=[]) == [f"{ALERTA}El reparo {r.id} no se trata en ningún párrafo ni bloque." for r in REPAROS]


def test_sin_los_textos_se_conserva_el_comportamiento_de_siempre():
    assert lint.cobertura_reparos([[], []], REPAROS) == [f"{ALERTA}El reparo {r.id} no se trata en ningún párrafo ni bloque." for r in REPAROS]
    assert lint.cobertura_reparos(["R1", "R2", "R3"], REPAROS) == []


def test_un_solo_parrafo_y_las_consideraciones_concuerdan():
    [uno] = msgs(ids=[[]], textos=["Sobre el reparo R1."])
    assert "el único párrafo no indica en reparo_ids" in uno
    [bloques] = lint.cobertura_reparos([[], []], REPAROS, textos=["a", "b"], donde="consideraciones", unidad=("bloque", "bloques"))
    assert bloques.startswith(ALERTA + "Consideraciones: el modelo no etiquetó los bloques") and "ninguno de los 2 bloques" in bloques
