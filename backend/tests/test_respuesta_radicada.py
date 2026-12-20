"""#264: una respuesta de entidad cuya referencia dice «ACCIÓN DE TUTELA (RAD. No 2026-00495)» no es el escrito de tutela.

Documentos sintéticos (partes, entidades y radicado inventados) con la estructura de las dos contestaciones de la beta: un
membrete de entidad, el renglón de referencia con el radicado corto y la respuesta, sin decir «contestación» ni «respuesta» en
los primeros 700 caracteres. Con testigos que deben seguir como estaban: la tutela real que cita un radicado, la que empieza con
la misma referencia sin radicado y el auto del juzgado.
"""

from __future__ import annotations

import pytest
from test_clasificar import TUTELA_DE_LA_PERSONA, doc, rol
from test_ingest import ESCRITO, IMPUGNACION, P1, escribir, fallo

from tutela2 import contexto_documentos, ingest
from tutela2.clasificar import candidato, clasificar
from tutela2.config import Config, JevConfig
from tutela2.jev import FakeJev

CUI_DEL_CASO = "05001408803320260049500"
FALLO = fallo("JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIONES DE CONTROL DE GARANTÍAS DE MEDELLÍN", CUI_DEL_CASO)
REFERENCIA = "REFERENCIA: ACCIÓN DE TUTELA (RAD. No 2026-00495) ACCIONANTE: MARIA PRUEBA ACCIONADO: SECRETARÍA DE MOVILIDAD DE VILLA INVENTADA"
RELLENO = "La entidad revisó el expediente administrativo del accionante y conserva el soporte de cada actuación. " * 40


def respuesta_de_movilidad(referencia: str = REFERENCIA) -> list[str]:
    primera = (
        "ALCALDÍA DE VILLA INVENTADA\nSECRETARÍA DE MOVILIDAD - DIRECCIÓN JURÍDICA Y DE PROCESOS\n"
        "Carrera 12 No. 34-56, Edificio Centro Administrativo, Piso 4. Teléfono (604) 555 0100\n"
        "Correo institucional: juridica@movilidad.villainventada.test\nOficio SM-DJ-2027-001234\n"
        "Villa Inventada, 12 de febrero de 2027\nSeñor\nJUEZ TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS\nE.S.D.\n"
        f"{referencia}\n"
        "JUAN INVENTADO, identificado con cédula de ciudadanía 12.345.678, actuando en calidad de Director Jurídico de la Secretaría "
        "de Movilidad de Villa Inventada, entidad accionada, y dentro del término concedido por el despacho, me pronuncio sobre "
        "la acción de la referencia.\nFRENTE A LOS HECHOS\n1. Es cierto que el accionante presentó una solicitud de prescripción.\n"
    )
    ultima = (
        "PRETENSIONES\nSolicito respetuosamente al despacho declarar la improcedencia de la acción, porque la entidad resolvió la "
        "solicitud dentro del término legal.\nAtentamente,\nJUAN INVENTADO\nDirector Jurídico"
    )
    return [primera + RELLENO, RELLENO, ultima]


def respuesta_del_simit() -> list[str]:
    primera = (
        "Bogotá D.C., 12 de febrero de 2027\nDoctor\nJUEZ TREINTA Y TRES PENAL MUNICIPAL\nVilla Inventada\n"
        "REF: ACCIÓN DE TUTELA RAD. 2026-00495\nACCIONANTE: MARIA PRUEBA\nACCIONADOS: SECRETARÍA DE MOVILIDAD DE VILLA INVENTADA\n"
        "VINCULADO: FEDERACIÓN INVENTADA DE MUNICIPIOS - SIMIT\nRespetado doctor:\n"
        "LUIS INVENTADO, apoderado de la Federación, atiende el auto que la vinculó al trámite.\nHECHOS\n"
        "Primero: la Federación no administra los comparendos de Villa Inventada.\n"
    )
    ultima = (
        "FALTA DE LEGITIMACIÓN EN LA CAUSA POR PASIVA\nLa Federación solo opera la plataforma de consulta.\n"
        "PETICIÓN\nSolicito se desvincule a la Federación de la presente acción.\nCordialmente,\nLUIS INVENTADO\nT.P. 123456"
    )
    return [primera + RELLENO, ultima]


@pytest.mark.parametrize(
    "paginas,en_la_evidencia",
    [
        (respuesta_de_movilidad(), "ACCIÓN DE TUTELA (RAD. No 2026-00495)"),
        (respuesta_del_simit(), "ACCIÓN DE TUTELA RAD. 2026-00495"),
    ],
    ids=["secretaria_de_movilidad", "simit"],
)
def test_la_respuesta_cuya_referencia_trae_el_radicado_es_contestacion_y_dice_por_que(paginas, en_la_evidencia):
    r, evidencia = clasificar(doc(paginas))
    assert r == "contestacion"
    assert en_la_evidencia in evidencia and "ya radicada" in evidencia
    assert "(p. " in evidencia and "«" in evidencia


@pytest.mark.parametrize(
    "referencia",
    [
        "REFERENCIA: ACCIÓN DE TUTELA (RAD. No 2026-00495) ACCIONANTE: MARIA PRUEBA ACCIONADO: SECRETARÍA DE MOVILIDAD",
        "Ref: Acción de tutela Radicado No. 2026-00495-00. Accionante: MARIA PRUEBA. Accionado: SECRETARÍA DE MOVILIDAD",
        "REF.: ACCIÓN DE TUTELA RAD 2026/00495 ACCIONANTE: MARIA PRUEBA",
        "Referencia: Acción de tutela No. 2026-00495\nAccionante: MARIA PRUEBA\nAccionado: SECRETARÍA DE MOVILIDAD",
        "Asunto: Acción de tutela\nAccionante: MARIA PRUEBA\nAccionado: SECRETARÍA DE MOVILIDAD\nExpediente No. 2026 00495",
        "RADICADO: 2026-00495\nREFERENCIA: ACCIÓN DE TUTELA\nACCIONANTE: MARIA PRUEBA",
        "Referencia: Acción de tutela - Rad. 2026 - 00495 - Accionante: MARIA PRUEBA",
    ],
)
def test_las_formas_del_radicado_corto_en_la_referencia(referencia):
    assert rol(respuesta_de_movilidad(referencia)) == "contestacion"


@pytest.mark.parametrize(
    "respuesta",
    [
        "obrando como entidad vinculada, me pronuncio sobre la acción",
        "en mi condición de representante legal de la sociedad accionada, atiendo la acción",
        "Frente a los hechos de la tutela, aclaro lo siguiente",
        "Solicito al despacho negar el amparo por improcedente",
    ],
)
def test_cada_rasgo_de_respuesta_basta_con_el_radicado_en_la_referencia(respuesta):
    texto = (
        f"Villa Inventada, 12 de febrero de 2027\nSeñor Juez\nE.S.D.\n{REFERENCIA}\n{respuesta}.\nHECHOS\n1. Es cierto.\n"
        "PRETENSIONES\nSolicito al despacho resolver.\n"
    )
    assert rol(texto) == "contestacion"


def test_el_nombre_del_archivo_decide_solo_junto_al_radicado_de_la_referencia():
    sin_rasgos = (
        f"Villa Inventada, 12 de febrero de 2027\nSeñor Juez\nE.S.D.\n{REFERENCIA}\nHECHOS\n1. Es cierto.\nPRETENSIONES\nSolicito al despacho resolver.\n"
    )
    assert clasificar(doc(sin_rasgos, "008RespuestaSecretaria.pdf"))[0] == "contestacion"
    assert "008RespuestaSecretaria.pdf" in clasificar(doc(sin_rasgos, "008RespuestaSecretaria.pdf"))[1]
    assert rol(sin_rasgos, "008Documento.pdf") not in ("contestacion", "escrito_tutela")
    sin_radicado = sin_rasgos.replace(" (RAD. No 2026-00495)", "")
    assert clasificar(doc(sin_radicado, "008RespuestaSecretaria.pdf"))[0] == "escrito_tutela"
    assert rol(sin_rasgos, "008RespuestaAutoInadmisorio.pdf") != "contestacion"


def test_sin_rasgos_de_respuesta_el_radicado_en_la_referencia_le_quita_la_tutela_sin_volverlo_contestacion():
    sin_rasgos = (
        f"Villa Inventada, 12 de febrero de 2027\nSeñor Juez\nE.S.D.\n{REFERENCIA}\nHECHOS\n1. Es cierto.\nPRETENSIONES\nSolicito al despacho resolver.\n"
    )
    r, evidencia = clasificar(doc(sin_rasgos, "008Documento.pdf"))
    assert r == "otro"
    motivo = candidato(doc(sin_rasgos, "008Documento.pdf"), "escrito_tutela")
    assert motivo is not None and "ACCIÓN DE TUTELA (RAD. No 2026-00495)" in motivo and "no dice presentarla" in motivo


@pytest.mark.parametrize(
    "narra",
    [
        "La accionante presentó acción de tutela contra esta entidad y manifestó bajo juramento que no presentó otra.",
        "La accionante instauró la acción de tutela de la referencia; solicitó que se ordene resolver su petición.",
        "El accionante interpuso tutela y declaró bajo la gravedad del juramento no haber presentado otra.",
    ],
)
def test_la_respuesta_que_cuenta_en_tercera_persona_que_la_accionante_presento_la_tutela_sigue_siendo_respuesta(narra):
    texto = (
        f"Villa Inventada, 12 de febrero de 2027\nSeñor Juez\nE.S.D.\n{REFERENCIA}\n{narra}\nFRENTE A LOS HECHOS\n1. Es cierto.\n"
        "PRETENSIONES\nSolicito al despacho declarar la improcedencia de la acción."
    )
    assert rol(texto) == "contestacion"


def test_una_tutela_real_que_cita_el_radicado_de_otro_tramite_sigue_siendo_tutela():
    texto = TUTELA_DE_LA_PERSONA.format(motivo="por no resolver mi solicitud").replace(
        "Referencia: ACCIÓN DE TUTELA de MARIA PRUEBA contra ENTIDAD PRUEBA S.A.S.",
        "Referencia: ACCIÓN DE TUTELA de MARIA PRUEBA contra ENTIDAD PRUEBA S.A.S. por la mora en el proceso ejecutivo Rad. 2024-00123",
    )
    assert "2024-00123" in texto
    assert rol(texto) == "escrito_tutela"


@pytest.mark.parametrize(
    "agrega",
    [
        "Frente a los hechos, la entidad no ha respondido.",
        "Solicito al despacho negar toda excusa de improcedencia que alegue la entidad.",
        "Actúo en calidad de agente de mi hija, quien figura como accionante frente a la entidad accionada.",
    ],
)
def test_lo_que_suena_a_respuesta_no_le_quita_la_tutela_al_escrito_que_dice_presentarla(agrega):
    texto = TUTELA_DE_LA_PERSONA.format(motivo="por no resolver mi solicitud").replace(
        "Referencia: ACCIÓN DE TUTELA de MARIA PRUEBA", "Referencia: ACCIÓN DE TUTELA Rad. 2026-00495 de MARIA PRUEBA"
    ) + f"\n{agrega}"
    assert rol(texto) == "escrito_tutela"


@pytest.mark.parametrize(
    "marca",
    [
        "Respetado juez: presento acción de tutela contra la entidad",
        "Manifiesto bajo la gravedad del juramento que no he presentado otra acción de tutela por estos hechos.",
        "Actúo en nombre propio.",
        "Bajo la gravedad de juramento afirmo que no he presentado otra tutela.",
    ],
)
def test_cada_rasgo_de_quien_presenta_su_tutela_prevalece_sobre_los_de_respuesta(marca):
    texto = (
        f"Villa Inventada, 12 de febrero de 2027\nSeñor Juez\nE.S.D.\n{REFERENCIA}\n{marca}.\nFrente a los hechos, solicito declarar improcedente la defensa.\n"
        "HECHOS\n1. La entidad no respondió.\nPRETENSIONES\nSolicito se ordene a la accionada resolver.\n"
    )
    assert rol(texto) == "escrito_tutela"


def test_la_tutela_que_empieza_con_la_misma_referencia_sin_radicado_sigue_siendo_tutela():
    sin_radicado = REFERENCIA.replace(" (RAD. No 2026-00495)", "")
    texto = (
        f"Villa Inventada, 12 de febrero de 2027\nSeñor\nJUEZ CONSTITUCIONAL (REPARTO)\nE.S.D.\n{sin_radicado}\n"
        "Presento acción de tutela contra la Secretaría de Movilidad por no resolver mi petición.\nHECHOS\n1. Pedí la prescripción.\n"
        "PRETENSIONES\nSolicito se ordene a la entidad resolver mi petición."
    )
    assert rol(texto) == "escrito_tutela"
    assert candidato(doc(texto), "escrito_tutela") is None


def test_el_auto_del_juzgado_que_cita_el_radicado_no_es_una_contestacion():
    auto = (
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nVilla Inventada, 20 de febrero de 2027\n"
        f"{REFERENCIA}\nSe requiere a la entidad para que, frente a los hechos de la tutela, informe lo que sepa y solicite al "
        "despacho negar lo que no corresponda. HECHOS: ver el expediente.\n" + RELLENO + "\nNotifíquese y cúmplase.\nJUEZ"
    )
    assert rol(auto) != "contestacion"
    assert rol(auto) != "escrito_tutela"


def test_el_aviso_dice_por_que_la_respuesta_no_se_acepto_como_escrito_de_tutela():
    motivo = candidato(doc(respuesta_de_movilidad()), "escrito_tutela")
    assert motivo is not None
    assert "ACCIÓN DE TUTELA (RAD. No 2026-00495)" in motivo and "ya en trámite" in motivo
    assert candidato(doc(respuesta_del_simit()), "escrito_tutela") is not None


@pytest.fixture
def expediente(tmp_path):
    escribir(tmp_path, P1 + "002EscritoTutela.txt", "\f".join([ESCRITO, RELLENO]))
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO)
    escribir(tmp_path, P1 + "005Correo.txt", IMPUGNACION)
    escribir(tmp_path, P1 + "008RespuestaSecretaria.txt", "\f".join(respuesta_de_movilidad()))
    escribir(tmp_path, P1 + "014RespuestaSimit.txt", "\f".join(respuesta_del_simit()))
    return tmp_path


def test_el_expediente_queda_con_un_solo_escrito_y_las_dos_respuestas_en_contestaciones(expediente):
    ing = ingest.ingerir(expediente, Config())
    roles = {d.nombre: (d.rol, d.rol_origen) for d in ing.documentos}
    assert roles["002EscritoTutela.txt"] == ("escrito_tutela", "contenido")
    assert roles["008RespuestaSecretaria.txt"] == ("contestacion", "contenido")
    assert roles["014RespuestaSimit.txt"] == ("contestacion", "contenido")
    assert not any("más de un documento con el rol «Escrito de tutela»" in a for a in ing.alertas)
    plan = contexto_documentos.caso_concreto(ing, Config(max_chars_documentos_caso=150_000, max_chars_documento=100_000))
    cabeceras = [linea for linea in plan.texto.splitlines() if linea.startswith("### DOC")]
    assert sum("| contestacion |" in c for c in cabeceras) == 2
    assert sum("| escrito_tutela |" in c for c in cabeceras) == 1


def test_con_jev_de_acuerdo_el_juez_no_tiene_que_aceptar_nada(expediente):
    jev = FakeJev({"rol": {"type": "choice", "choice": "contestacion", "confidence": 1.0, "probabilities": {"contestacion": 1.0}}})
    ing = ingest.ingerir(expediente, Config(jev=JevConfig(modo="sombra")), jev=jev)
    respuestas = [d for d in ing.documentos if d.nombre.startswith(("008", "014"))]
    assert [d.rol for d in respuestas] == ["contestacion"] * 2 and all(d.jev_rol == "contestacion" for d in respuestas)
    sobre_las_respuestas = [a for a in ingest.alertas_jev(ing.documentos) if "008RespuestaSecretaria" in a or "014RespuestaSimit" in a]
    assert sobre_las_respuestas == []


def test_el_rol_fijado_a_mano_se_respeta(expediente):
    ing = ingest.ingerir(expediente, Config())
    respuesta = next(d for d in ing.documentos if d.nombre.startswith("008"))
    fijado = ingest.reaplicar(ing, {respuesta.doc_id: "escrito_tutela"})
    d = next(x for x in fijado.documentos if x.doc_id == respuesta.doc_id)
    assert (d.rol, d.rol_origen) == ("escrito_tutela", "usuario")
