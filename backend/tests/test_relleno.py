"""Marcadores de relleno y de control en el texto del modelo (#270): qué se reconoce, qué nunca se toca y cómo se quita.

Los textos son escritos a mano, con partes e identificadores inventados; el patrón es conservador (véase tutela2/relleno.py)
y esta batería fija sus dos lados: cada forma de marcador se reconoce, y una sigla con guion bajo, una cita, un radicado, un
nombre de archivo o una frase con «todo» no se confunden con uno.
"""

from __future__ import annotations

import pytest

from tutela2 import relleno
from tutela2.models import BloqueLLM, CasoConcretoLLM, ConsideracionesLLM, ParrafoLLM

CIERRE_DEL_INCIDENTE = (
    "Los requisitos de legitimación, inmediatez y subsidiaria se examinan a continuación a la luz de los reparos."
)


def marcadores(texto: str, corpus: relleno.Corpus | None = None) -> list[str]:
    return [m.texto for m in relleno.buscar(texto, corpus)]


@pytest.mark.parametrize(
    "texto, esperado",
    [
        pytest.param(f"{CIERRE_DEL_INCIDENTE} ARREGLO_PLACEHOLDER_NO_USAR", ["ARREGLO_PLACEHOLDER_NO_USAR"], id="incidente-1"),
        pytest.param("Se atiende la inquietud del impugnante. ARREGLO_PLACEHOLDER_NO_USAR_2", ["ARREGLO_PLACEHOLDER_NO_USAR_2"], id="incidente-2"),
        pytest.param("El Despacho NOMBRE_DEL_ACCIONANTE_AQUI considera que procede.", ["NOMBRE_DEL_ACCIONANTE_AQUI"], id="tres-trozos"),
        pytest.param("Concluye así. FECHA_DE_LA_SENTENCIA", ["FECHA_DE_LA_SENTENCIA"], id="tres-trozos-sin-vocabulario"),
        pytest.param("El Despacho considera que NO_USAR este párrafo.", ["NO_USAR"], id="dos-trozos-con-vocabulario"),
        pytest.param("Concluye así. TEXTO_AQUI", ["TEXTO_AQUI"], id="dos-trozos-aqui"),
        pytest.param("El Despacho considera, PLACEHOLDER, que procede.", ["PLACEHOLDER"], id="placeholder-mayusculas"),
        pytest.param("Aquí va un placeholder del párrafo.", ["placeholder"], id="placeholder-minusculas"),
        pytest.param("Lorem ipsum dolor sit amet, consectetur.", ["Lorem ipsum"], id="lorem"),
        pytest.param("Concluye así. [TODO]", ["[TODO]"], id="todo-entre-corchetes"),
        pytest.param("TODO: citar la sentencia.", ["TODO:"], id="todo-con-dos-puntos"),
        pytest.param("Concluye así.\nTODO\nSigue otro párrafo.", ["TODO"], id="todo-solo-en-su-linea"),
        pytest.param("Concluye así. TODO", ["TODO"], id="todo-al-final"),
        pytest.param("Pendiente de verificar (FIXME).", ["(FIXME)"], id="fixme-entre-parentesis"),
        pytest.param("El accionante, identificado con C.C. XXX, acudió.", ["XXX"], id="xxx"),
        pytest.param("El accionante, identificado con C.C. XXXXXXXX, acudió.", ["XXXXXXXX"], id="xxx-largo"),
        pytest.param("El Despacho {{nombre_del_accionante}} considera.", ["{{nombre_del_accionante}}"], id="llaves-dobles"),
        pytest.param("Según {% if reparo %} el reparo.", ["{% if reparo %}"], id="jinja"),
        pytest.param("El valor ${monto} se pagó.", ["${monto}"], id="dolar-llaves"),
        pytest.param("La accionante {nombre} acudió.", ["{nombre}"], id="llaves-simples"),
        pytest.param("La accionante <<NOMBRE>> acudió.", ["<<NOMBRE>>"], id="angulares-dobles"),
        pytest.param("La accionante <nombre del accionante> acudió.", ["<nombre del accionante>"], id="angulares"),
        pytest.param("Primer párrafo.<br>Segundo párrafo.", ["<br>"], id="html"),
        pytest.param("La accionante [NOMBRE DEL ACCIONANTE] acudió.", ["[NOMBRE DEL ACCIONANTE]"], id="corchetes-en-mayusculas"),
        pytest.param("Dos marcas: ARREGLO_X_Y y {{fecha}}.", ["ARREGLO_X_Y", "{{fecha}}"], id="varias"),
    ],
)
def test_cada_forma_de_marcador_se_reconoce(texto, esperado):
    assert marcadores(texto) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        pytest.param("La ARL_EPS respondió que no hay mora.", id="sigla-con-un-guion-bajo"),
        pytest.param("Se trata de la sigla EPS_SUBSIDIADA, que consta en el escrito.", id="dos-trozos-sin-vocabulario"),
        pytest.param("Así lo dijo la Corte en la [[CITA:c1]] y en la [[CITA:ARREGLO_PLACEHOLDER_NO_USAR]].", id="marcadores-de-cita"),
        pytest.param("Falta la fecha: ⟦FALTA: fecha_de_la_sentencia⟧ y ⟦FALTA: NOMBRE_DEL_JUEZ_AQUI⟧.", id="marcas-del-sistema"),
        pytest.param("Véase la Sentencia T-200 de 2022 y la SU-082/95, radicado 05001-40-09-001-2026-00001-00.", id="citas-y-radicados"),
        pytest.param("Memorial 1a-014_ESCRITO_TUTELA_FINAL.pdf, folio 3.", id="nombre-de-archivo-con-prefijo"),
        pytest.param("Dispuso todo lo necesario, y en TODO caso el Despacho decide.", id="la-palabra-todo"),
        pytest.param("El oficio dice: «TODO EL TERRITORIO NACIONAL» y «SE ORDENA TODO LO ANTERIOR».", id="todo-en-mayusculas-dentro-de-una-cita"),
        pytest.param("Conforme al artículo XXX de la Constitución y al numeral XXX del reglamento.", id="numero-romano"),
        pytest.param("Una cuantía <50 salarios y > 10 días: a < b.", id="menor-y-mayor-que"),
        pytest.param("Contacto: Juan Pérez <juan.perez@correo.test> y <https://ejemplo.test/a>.", id="correo-y-enlace-entre-angulares"),
        pytest.param("Según el texto <<hecho superado>>, procede.", id="comillas-angulares-en-minuscula"),
        pytest.param("Lo anotó así: [sic] y […] y [énfasis añadido] y [1].", id="corchetes-de-cita"),
        pytest.param("Pagó { mora } y {1} y {} ni deuda.", id="llaves-que-no-son-identificador"),
        pytest.param("El SMLMV, la DIAN, la UVR, el ICBF y la ESE no son marcadores.", id="siglas"),
    ],
)
def test_lo_legitimo_nunca_se_toca(texto):
    assert marcadores(texto) == []


def test_una_sigla_de_tres_trozos_que_consta_en_el_expediente_no_es_del_modelo():
    corpus = relleno.Corpus(["Anexo adjunto: ANEXO_1_HISTORIA_CLINICA.pdf, y la sigla ARL_EPS_AFP del formulario."])
    texto = "El accionante aportó el archivo «ANEXO_1_HISTORIA_CLINICA.pdf» y la sigla ARL_EPS_AFP; luego ANEXO_2_OTRO_ARCHIVO."
    assert marcadores(texto) == ["ANEXO_1_HISTORIA_CLINICA", "ARL_EPS_AFP", "ANEXO_2_OTRO_ARCHIVO"]
    assert marcadores(texto, corpus) == ["ANEXO_2_OTRO_ARCHIVO"]


def test_el_nombre_de_un_documento_del_expediente_tambien_es_del_caso():
    from test_graph import ingesta_sintetica

    ing = ingesta_sintetica()
    ing.documentos[0].nombre = "ESCRITO_DE_TUTELA_FIRMADO.pdf"
    corpus = relleno.Corpus.de_ingesta(ing)
    assert marcadores("Se leyó el archivo ESCRITO_DE_TUTELA_FIRMADO.pdf.", corpus) == []
    assert marcadores("Se leyó el archivo ESCRITO_DE_TUTELA_INVENTADO.pdf.", corpus) == ["ESCRITO_DE_TUTELA_INVENTADO"]


def test_lo_que_escribe_el_juez_en_la_decision_no_exime_al_marcador():
    from test_graph import ingesta_sintetica

    ing = ingesta_sintetica()
    ing.documentos.append(
        ing.documentos[0].model_copy(update={"doc_id": "decision", "paginas": [ing.documentos[0].paginas[0].model_copy(update={"texto": "ARREGLO_PLACEHOLDER_NO_USAR"})]})
    )
    assert marcadores("Cierra. ARREGLO_PLACEHOLDER_NO_USAR", relleno.Corpus.de_ingesta(ing)) == ["ARREGLO_PLACEHOLDER_NO_USAR"]


@pytest.mark.parametrize(
    "texto, esperado",
    [
        pytest.param(f"{CIERRE_DEL_INCIDENTE} ARREGLO_PLACEHOLDER_NO_USAR", CIERRE_DEL_INCIDENTE, id="al-final"),
        pytest.param("El Despacho ARREGLO_A_B considera que procede.", "El Despacho considera que procede.", id="en-medio"),
        pytest.param("Cierra la idea. ARREGLO_A_B.", "Cierra la idea.", id="con-punto-detras"),
        pytest.param("Primer párrafo.\n\nARREGLO_A_B\n\nSegundo párrafo.", "Primer párrafo.\n\nSegundo párrafo.", id="parrafo-solo-con-el-marcador"),
        pytest.param("Primer párrafo.\nARREGLO_A_B\nSegundo.", "Primer párrafo.\nSegundo.", id="linea-sola"),
        pytest.param("Según el archivo «ARREGLO_A_B» consta.", "Según el archivo consta.", id="entre-comillas"),
        pytest.param("Considera que, ARREGLO_A_B", "Considera que.", id="coma-colgante"),
        pytest.param("Uno {{nombre}} dos <br> tres.", "Uno dos tres.", id="varias"),
        pytest.param("Texto limpio, sin marcadores.\n\nOtro párrafo.", "Texto limpio, sin marcadores.\n\nOtro párrafo.", id="sin-marcadores"),
    ],
)
def test_quitar_deja_el_texto_ordenado(texto, esperado):
    assert relleno.reemplazar(texto, relleno.buscar(texto)) == esperado


def test_reemplazar_por_una_marca_la_deja_en_el_mismo_lugar():
    texto = "Cierra la idea. ARREGLO_A_B"
    assert relleno.reemplazar(texto, relleno.buscar(texto), relleno.MARCA_EN_DOCUMENTO) == f"Cierra la idea. {relleno.MARCA_EN_DOCUMENTO}"


def _caso(*textos: str, conclusion: str = "El Despacho decide.") -> CasoConcretoLLM:
    return CasoConcretoLLM(
        problema_juridico="Corresponde al Despacho determinar si procede.",
        parrafos=[ParrafoLLM(reparo_ids=["R1"], texto=t) for t in textos],
        conclusion=conclusion,
    )


def test_hallar_dice_donde_esta_cada_marcador_y_que_lo_precedia():
    caso = _caso("Primero.", f"{CIERRE_DEL_INCIDENTE} ARREGLO_PLACEHOLDER_NO_USAR", conclusion="Cierra. {{conclusion}}")
    hallados = relleno.hallar(caso, None, "caso concreto")
    assert [(h.etiqueta, h.marcador) for h in hallados] == [
        ("caso concreto, párrafo 2", "ARREGLO_PLACEHOLDER_NO_USAR"),
        ("caso concreto, conclusión", "{{conclusion}}"),
    ]
    assert hallados[0].contexto.endswith("a la luz de los reparos.")
    assert relleno.bloqueos(hallados)[0] == (
        "BLOQUEA: caso concreto, párrafo 2: contiene el texto de relleno «ARREGLO_PLACEHOLDER_NO_USAR», un marcador de relleno o de "
        "control que el modelo escribió y no forma parte del fallo. Escriba el texto sin él, y sin ningún otro marcador equivalente."
    )
    aviso = relleno.avisos_de_lo_quitado(hallados)[0]
    assert aviso.startswith("ALERTA: Se quitó el texto de relleno «ARREGLO_PLACEHOLDER_NO_USAR» en caso concreto, párrafo 2 (decía: «")
    assert "a la luz de los reparos. ARREGLO_PLACEHOLDER_NO_USAR»)." in aviso and aviso.endswith("antes de firmar.")


def test_los_identificadores_y_las_citas_propuestas_con_su_regla_y_su_pasaje_no_se_revisan():
    cons = ConsideracionesLLM.model_validate(
        {
            "procedibilidad": "Marco doctrinal.",
            "bloques": [{"titulo": "Título", "reparo_ids": ["R_X_Y"], "texto": "Texto [[CITA:c_1_x]].", "banco_id": "BANCO_ID_UNO"}],
            "citas": [
                {
                    "id": "c1",
                    "sentencia": "T-200 de 2022",
                    "regla": "La regla NO_USAR_ESTO de la sentencia, en una oración {{regla}}.",
                    "texto_citado": "pasaje FRAGMENTO_DE_LA_SENTENCIA literal",
                    "reparo_ids": [],
                }
            ],
        }
    )
    assert relleno.hallar(cons, None, "consideraciones") == []


def test_quitar_limpia_cada_campo_y_deja_intacto_lo_demas():
    cons = ConsideracionesLLM(
        procedibilidad="Marco. ARREGLO_A_B",
        bloques=[BloqueLLM(titulo="Hábeas data {{titulo}}", reparo_ids=["R1"], texto="Texto [[CITA:c1]]. TODO", banco_id=None)],
        citas=[],
    )
    limpio = relleno.quitar(cons, None)
    assert limpio.procedibilidad == "Marco."
    assert limpio.bloques[0].titulo == "Hábeas data" and limpio.bloques[0].texto == "Texto [[CITA:c1]]."
    assert limpio.bloques[0].reparo_ids == ["R1"]
    assert relleno.quitar(limpio, None) is limpio


def test_quitar_una_lista_de_cadenas_descarta_la_que_solo_era_el_marcador():
    from tutela2.models import Metadatos

    md = Metadatos(accionante="Marta Ejemplo", accionadas=["Entidad Uno", "ARREGLO_X_Y"], resultado_a_quo="declaró {{resultado}} la tutela")
    limpio = relleno.quitar(md, None)
    assert limpio.accionadas == ["Entidad Uno"] and limpio.resultado_a_quo == "declaró la tutela"
    assert [(h.etiqueta, h.marcador) for h in relleno.hallar(md, None, "metadatos")] == [
        ("metadatos, accionadas, 2", "ARREGLO_X_Y"),
        ("metadatos, resultado_a_quo", "{{resultado}}"),
    ]
