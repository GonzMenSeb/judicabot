from __future__ import annotations

import pytest

from tutela2.clasificar import (
    candidato,
    clasificar,
    radicado_corto_del_caso,
    radicados_cortos,
    resolver_caso,
)
from tutela2.models import Doc, Pagina

PREFIJO = "05001408803320270000100"[:21]
CUI = PREFIJO + "00"
OTRO_CUI = "76001310300820150054300"


def doc(texto: str | list[str], nombre: str = "001.pdf", doc_id: str = "1a-001") -> Doc:
    paginas = [texto] if isinstance(texto, str) else texto
    return Doc(
        doc_id=doc_id,
        ruta=nombre,
        nombre=nombre,
        instancia="1a",
        rol="otro",
        sha256=doc_id,
        paginas=[
            Pagina(n=i, texto=t, sin_texto=len(t) < 30)
            for i, t in enumerate(paginas, 1)
        ],
    )


def rol(texto: str | list[str], nombre: str = "001.pdf") -> str:
    return clasificar(doc(texto, nombre))[0]


ACTA = """REPÚBLICA DE COLOMBIA Página 1 RAMA JUDICIAL ACTA INDIVIDUAL DE REPARTO Fecha: 9/02/2027 8:12:44 a. m.
NÚMERO RADICACIÓN: {rad} CLASE PROCESO: {clase} NÚMERO DESPACHO: 003 SECUENCIA: 1
REPARTIDO AL DESPACHO: JUZGADO MUNICIPAL PENAL 033 MEDELLIN
CÉDULA DE CIUDADANIA 12345678 MARIA PRUEBA DEMANDANTE/ACCIONANTE"""

ESCRITO = """Medellín, 9 de febrero de 2027
Señor JUEZ CONSTITUCIONAL (REPARTO)
ACCIÓN DE TUTELA
Accionante: MARIA PRUEBA. Accionada: ENTIDAD PRUEBA S.A.
HECHOS
1. La accionante solicitó un servicio y no obtuvo respuesta.
PRETENSIONES
Solicito se ordene a la accionada responder."""

CONTESTACION = f"""Medellín, 4 de marzo de 2027
Señor JUEZ TREINTA Y TRES PENAL MUNICIPAL
Ref. Radicado acción de tutela {CUI}
Accionante: MARIA PRUEBA
Contestación a la acción de tutela. HECHOS
Me opongo a las pretensiones. Solicito se declare improcedente."""

ADMISORIO = """CONSTANCIA. Señora Juez, se recibió la acción de tutela. A Despacho.
Oficial Mayor
JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS
Medellín, nueve (9) de febrero de dos mil veintisiete (2027)
Vistos los requisitos del Decreto 2591 de 1991, SE ADMITE la presente acción de tutela instaurada por MARIA PRUEBA.
Notifíquese y cúmplase."""

CONCEDE = """JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS
Medellín, veinticuatro (24) de marzo de dos mil veintisiete (2027)
Vista la constancia que antecede, concédase en el efecto devolutivo, la impugnación interpuesta por la accionante.
Cúmplase."""

FALLO_PAGINA = (
    "JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS DE MEDELLÍN\n"
    "Accionante MARIA PRUEBA. Acción de tutela. ANTECEDENTES. CONSIDERACIONES. Competencia. RESUELVE: PRIMERO. Niega el amparo. "
    + "texto de relleno de la providencia "
    * 60
)

CORREO_JUZGADO = "Outlook {asunto} Desde Juzgado 33 Penal Municipal Control Garantías - Antioquia - Medellín <pmpal33med@cendoj.ramajudicial.gov.co> Fecha Vie 2027-05-21 13:50 Para {para} {cuerpo}"


@pytest.mark.parametrize(
    "clase,rad,esperado",
    [
        ("TUTELA", "05001408803320270045900", "acta_reparto_1a"),
        ("IMPUGNACIÓN TUTELA", "05001408803320270045900", "acta_reparto_2a"),
        ("TUTELA", "05001408803320270045901", "acta_reparto_2a"),
    ],
)
def test_acta(clase, rad, esperado):
    assert rol(ACTA.format(rad=rad, clase=clase)) == esperado


def test_indice():
    assert (
        rol(
            "Consejo Superior ÍNDICE DEL EXPEDIENTE JUDICIAL ELECTRÓNICO Ciudad MEDELLÍN Despacho Judicial"
        )
        == "indice"
    )


def test_escrito_de_tutela_y_contestacion_no_se_confunden():
    assert rol(ESCRITO) == "escrito_tutela"
    assert rol(CONTESTACION) == "contestacion"


def test_escrito_sin_saludo_de_reparto():
    texto = "ACCIONANTE: MARIA PRUEBA ACCIONADO: ENTIDAD PRUEBA ASUNTO: Acción de tutela por vulneración de derechos. HECHOS 1. Algo ocurrió. PRETENSIONES Solicito amparo."
    assert rol(texto) == "escrito_tutela"


def test_autos_iniciales():
    assert rol(ADMISORIO) == "auto_admisorio"
    assert (
        rol(
            "JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. Se asume el conocimiento de la acción de tutela promovida por MARIA PRUEBA."
        )
        == "auto_admisorio"
    )
    assert (
        rol(
            "Constancia: la tutela fue recibida. JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. SE INADMITE la acción de tutela; subsane en tres días."
        )
        == "auto_inadmisorio"
    )
    asume_tras_inadmision = "Constancia: luego de inadmitirse la acción de tutela, fue subsanada. JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. SE ADMITE la acción de tutela."
    assert rol(asume_tras_inadmision) == "auto_admisorio"
    vinculacion = "JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. AUTO. Se ordena la vinculación a la litis de ENTIDAD PRUEBA S.A. dentro de la acción de tutela."
    assert rol(vinculacion) == "auto_vinculacion"


def test_auto_que_concede_impugnacion():
    assert rol(CONCEDE) == "auto_concede_impugnacion"
    secretarial = "JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. La accionante allegó escrito de impugnación el 19 de marzo; está en término, en tanto se concede."
    assert rol(secretarial) == "auto_concede_impugnacion"


def test_fallo_exige_estructura_y_extension():
    assert rol([FALLO_PAGINA] * 6) == "fallo_a_quo"
    assert rol([FALLO_PAGINA] * 2) == "otro"


def test_fallo_de_una_sola_pagina_larga():
    assert rol(["\n".join([FALLO_PAGINA] * 6)]) == "fallo_a_quo"


def test_fallo_sin_la_palabra_resuelve():
    pagina = FALLO_PAGINA.replace("RESUELVE", "DECISIÓN")
    assert rol([pagina] * 6) == "fallo_a_quo"


def test_impugnacion_escrita_por_la_parte():
    texto = "Cali 3 de mayo de 2027 SEÑOR(A): JUZGADO TREINTA Y TRES PENAL MUNICIPAL E. S. D. Ref.: RECURSO DE IMPUGNACIÓN CONTRA EL FALLO DE TUTELA. Accionante: MARIA PRUEBA"
    assert rol([texto] + ["argumentos del recurso " * 10] * 3) == "impugnacion"
    titulo = (
        "ACCIÓN DE TUTELA IMPUGNACIÓN Señores Juzgado 33 Penal Municipal Cali, 7 de mayo de 2027 Impugnación sobre fallo de tutela. "
        + "texto " * 20
    )
    assert rol(titulo) == "impugnacion"


def test_la_impugnacion_que_cita_el_fallo_no_es_fallo():
    texto = "SEÑOR JUEZ E. S. D. Ref.: IMPUGNACIÓN DE FALLO DE TUTELA. " + FALLO_PAGINA
    assert rol([texto] + [FALLO_PAGINA] * 6) == "impugnacion"


def test_correo_externo_con_impugnacion():
    texto = "Outlook Radicación de impugnación a la sentencia Desde Maria Prueba <maria@correo.com> Fecha Lun 2027-03-22 09:05 Para Juzgado 33 <pmpal33med@cendoj.ramajudicial.gov.co> Adjunto escrito."
    assert rol(texto) == "impugnacion"
    sin_asunto = "Outlook Documento adjunto Desde Maria Prueba <maria@correo.com> Fecha Mié 12/05/2027 3:17 PM Para Juzgado 33 <pmpal33med@cendoj.ramajudicial.gov.co> SEÑOR JUEZ: interpongo recurso de impugnación contra el fallo de tutela."
    assert rol(sin_asunto) == "impugnacion"


def test_correo_externo_que_no_es_impugnacion():
    contestacion = "Outlook Contestación de la acción Desde Entidad <notif@entidad.com> Fecha Mar 18/05/2027 8:41 AM Para Juzgado 33 <pmpal33med@cendoj.ramajudicial.gov.co> Se adjunta respuesta. No hay impugnaciones."
    assert rol(contestacion) == "contestacion"
    assert (
        rol(
            "Outlook Consulta general Desde Maria <m@correo.com> Fecha Mar 18/05/2027 8:41 AM Para Juzgado 33 <j@cendoj.ramajudicial.gov.co> Quisiera saber el estado."
        )
        == "correo"
    )


def test_correo_del_juzgado_que_trae_una_impugnacion():
    citado = (
        "Se acusa recibido. Cordialmente, Juzgado 33. De: Maria Prueba <maria@correo.com> Enviado: miércoles, 16 de junio de 2027 "
        "Para: Juzgado 33 <pmpal33med@cendoj.ramajudicial.gov.co> Asunto: Re: Comunicación de la sentencia Es una impugnación al fallo."
    )
    assert (
        rol(
            CORREO_JUZGADO.format(
                asunto="Re: Comunicación de la sentencia",
                para="Maria <maria@correo.com>",
                cuerpo=citado,
            )
        )
        == "impugnacion"
    )


def test_correo_del_juzgado_que_remite_una_ampliacion_de_la_impugnacion():
    texto = CORREO_JUZGADO.format(
        asunto="RV: Ampliación de los argumentos de la impugnación",
        para="Juzgado 3 Penal Circuito <pcto03med@cendoj.ramajudicial.gov.co>",
        cuerpo="Se remite memorial allegado por la parte accionante.",
    )
    assert rol(texto) == "impugnacion"


@pytest.mark.parametrize(
    "asunto,para,esperado",
    [
        (
            "Aviso de providencia que concede la impugnación",
            "Maria <maria@correo.com>",
            "notificacion",
        ),
        (
            "Notificación: providencia que concede la impugnación con sus anexos",
            "Maria <maria@correo.com>",
            "notificacion",
        ),
        ("Comunicación de la sentencia", "Maria <maria@correo.com>", "notificacion"),
        (
            "Envío del expediente por impugnación",
            "Juzgado 3 <pcto03med@cendoj.ramajudicial.gov.co>",
            "correo",
        ),
    ],
)
def test_correos_del_juzgado(asunto, para, esperado):
    assert (
        rol(CORREO_JUZGADO.format(asunto=asunto, para=para, cuerpo="Cordial saludo."))
        == esperado
    )


def test_correo_sin_encabezado_desde():
    texto = "3/6/27, 11:20 Elementos enviados: Juzgado 33 Penal Municipal - Outlook Microsoft se completó la entrega. Asunto: Notificación de la acción de tutela 2027-00987. SE ADMITE la acción de tutela."
    assert rol(texto) == "notificacion"


def test_dos_impugnaciones_son_impugnacion():
    a = "SEÑOR JUEZ E. S. D. Ref.: IMPUGNACIÓN FALLO de la accionante. " + "texto " * 10
    b = (
        "Señores JUZGADO PENAL MUNICIPAL ASUNTO: IMPUGNACIÓN FALLO de la accionada. "
        + "texto " * 10
    )
    assert rol(a) == "impugnacion" and rol(b) == "impugnacion"


def test_el_contenido_manda_sobre_el_nombre():
    assert rol(ESCRITO, "005AutoAdmisorio.pdf") == "escrito_tutela"
    assert (
        rol(
            ACTA.format(rad="05001408803320270045900", clase="TUTELA"),
            "011FalloTutela.pdf",
        )
        == "acta_reparto_1a"
    )
    assert rol(ESCRITO, "001.pdf") == rol(ESCRITO, "002EscritoTutela.pdf")


def test_el_nombre_solo_desempata_sin_texto():
    vacio = doc([""], "004EscritoTutela.pdf")
    assert clasificar(vacio)[0] == "escrito_tutela"
    assert (
        clasificar(doc([""], "011ActaRepartoImpugnacion.pdf"))[0] == "acta_reparto_2a"
    )
    assert clasificar(doc([""], "001.pdf"))[0] == "otro"


def test_vinculacion_vs_admision_por_nombre_en_caso_ambiguo():
    ambiguo = "JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL. AUTO. Se admite la acción de tutela de MARIA PRUEBA. Se ordena la vinculación a la litis de OTRA S.A."
    assert clasificar(doc(ambiguo, "006VinculaEntidad.pdf"))[0] == "auto_vinculacion"
    assert clasificar(doc(ambiguo, "003AutoAdmite.pdf"))[0] == "auto_admisorio"


def test_evidencia_citada_y_corta():
    for texto in (
        ESCRITO,
        ADMISORIO,
        CONCEDE,
        [FALLO_PAGINA] * 6,
        ACTA.format(rad="05001408803320270045900", clase="TUTELA"),
    ):
        r, ev = clasificar(doc(texto))
        assert r != "otro" and 0 < len(ev) <= 160


def test_sentencia_de_otro_radicado_no_es_fallo_a_quo():
    propia = doc(
        [f"{FALLO_PAGINA} Radicado {CUI}"] + [FALLO_PAGINA] * 5, "a.pdf", "1a-001"
    )
    ajena = doc(
        [f"{FALLO_PAGINA} Radicado {OTRO_CUI}"] + [FALLO_PAGINA] * 5, "b.pdf", "1a-002"
    )
    docs = [propia, ajena]
    for d in docs:
        d.rol, d.evidencia = clasificar(d)
    assert [d.rol for d in docs] == ["fallo_a_quo", "fallo_a_quo"]
    resolver_caso(docs, PREFIJO)
    assert [d.rol for d in docs] == ["fallo_a_quo", "otro"]
    assert "otro radicado" in ajena.evidencia


def test_un_solo_fallo_del_caso():
    uno = doc(
        [f"{FALLO_PAGINA} Radicado {CUI}"] + [FALLO_PAGINA] * 5, "a.pdf", "1a-001"
    )
    otro = doc(
        [f"{FALLO_PAGINA} Radicado {CUI}"] + [FALLO_PAGINA] * 8, "b.pdf", "1a-002"
    )
    for d in (uno, otro):
        d.rol = "fallo_a_quo"
    resolver_caso([uno, otro], PREFIJO)
    assert (uno.rol, otro.rol) == ("otro", "fallo_a_quo")


def test_la_ultima_acta_de_impugnacion_es_la_vigente():
    a, b, c = (doc("x" * 40, f"{i}.pdf", f"1a-00{i}") for i in range(1, 4))
    a.rol, b.rol, c.rol = "acta_reparto_2a", "acta_reparto_1a", "acta_reparto_2a"
    resolver_caso([a, b, c], PREFIJO)
    assert (a.rol, b.rol, c.rol) == ("otro", "acta_reparto_1a", "acta_reparto_2a")


def test_resolver_caso_sin_prefijo_no_falla():
    d = doc([FALLO_PAGINA] * 6)
    d.rol = "fallo_a_quo"
    resolver_caso([d], None)
    assert d.rol == "fallo_a_quo"


def test_acta_de_impugnacion_con_columnas_en_otro_orden():
    texto = (
        "ACTA INDIVIDUAL DE REPARTO Fecha: 9/02/2027\nNÚMERO RADICACIÓN:\nCLASE PROCESO:\n"
        "NÚMERO DESPACHO:\nREPARTIDO AL DESPACHO:\n" + PREFIJO + "01\nIMPUGNACIÓN TUTELA\n003"
    )
    assert rol(texto) == "acta_reparto_2a"
    solo_cui = texto.replace("IMPUGNACIÓN TUTELA", "TUTELA")
    assert rol(solo_cui) == "acta_reparto_2a"
    primera = solo_cui.replace(PREFIJO + "01", PREFIJO + "00")
    assert rol(primera) == "acta_reparto_1a"


def test_correo_de_outlook_con_arroba_mal_leida_por_ocr():
    texto = (
        "Outlook IMPUGNACIÓN CONTRA EL FALLO DE TUTELA\nBandeja de entrada\n"
        "Desde relaciones financieras <relacionesfinancierasO gmail.com> Fecha Lun 2027-03-22\n"
        "Para Juzgado 33 <pmpal33med@cendoj.ramajudicial.gov.co>\nAdjunto escrito."
    )
    assert rol(texto) == "impugnacion"


def test_bandeja_sin_encabezado_con_asunto_de_impugnacion():
    texto = "Bandeja de entrada\nIMPUGNACIÓN CONTRA EL FALLO\nDesde algo ilegible\n" + "x" * 40
    assert rol(texto) == "impugnacion"
    assert rol("Bandeja de entrada\nCitación a audiencia\n" + "x" * 40) == "correo"


def test_admisorio_con_se_dispone_la_tramitacion_y_vinculacion():
    texto = (
        "JUZGADO PENAL MUNICIPAL\nMedellín, 9 de febrero de 2027\n"
        "Se dispone la tramitación de esta acción de tutela y, de manera oficiosa, se ordena la vinculación de la entidad."
    )
    r, ev = clasificar(doc(texto, "005.pdf"))
    assert r == "auto_admisorio" and "tramitaci" in ev


def test_auto_con_oficios_anexos_no_cuenta_las_paginas_del_anexo():
    auto = "JUZGADO PENAL MUNICIPAL\nMedellín, 9 de febrero de 2027\nSe concede la impugnación contra el fallo de tutela.\nNOTIFÍQUESE Y CÚMPLASE"
    paginas = [auto, "oficio anexo " * 10, "oficio anexo " * 10, "oficio anexo " * 10, "oficio anexo " * 10]
    assert rol(paginas, "003.pdf") == "auto_concede_impugnacion"
    sin_firma = [auto.replace("NOTIFÍQUESE", "")] + paginas[1:]
    assert rol(sin_firma, "003.pdf") == "otro"


def test_sentencia_del_circuito_no_desplaza_a_la_municipal():
    municipal = doc(
        ["JUZGADO TREINTA Y TRES PENAL MUNICIPAL " + f"Radicado {CUI} " + FALLO_PAGINA]
        + [FALLO_PAGINA] * 2,
        "a.pdf",
        "1a-001",
    )
    circuito = doc(
        ["JUZGADO TERCERO PENAL DEL CIRCUITO " + f"Radicado {CUI} " + FALLO_PAGINA]
        + [FALLO_PAGINA] * 8,
        "b.pdf",
        "1a-002",
    )
    for d in (municipal, circuito):
        d.rol = "fallo_a_quo"
    resolver_caso([municipal, circuito], PREFIJO)
    assert (municipal.rol, circuito.rol) == ("fallo_a_quo", "otro")


FALLO_CORTO = (
    "REPÚBLICA DE COLOMBIA\nRAMA JUDICIAL\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS\n"
    "Medellín, 12 de marzo de 2027\nSENTENCIA DE TUTELA\nAccionante: MARIA PRUEBA\nAccionada: ENTIDAD PRUEBA S.A.\n"
    "ANTECEDENTES\nLa accionante promovió tutela contra ENTIDAD PRUEBA S.A. por no responder su derecho de petición.\n"
    "CONSIDERACIONES\nCompetencia. Este Despacho es competente para decidir la acción de tutela.\n"
    "RESUELVE\nPRIMERO: Tutelar el derecho de petición de la accionante.\n"
    "SEGUNDO: Si no fuere impugnada esta decisión dentro de los tres días siguientes a su notificación, "
    "envíese a la Corte Constitucional para su eventual revisión.\nNotifíquese y cúmplase.\nJUEZ"
)


def test_fallo_corto_con_titulos_y_cierre_es_fallo():
    r, ev = clasificar(doc(FALLO_CORTO))
    assert r == "fallo_a_quo" and 0 < len(ev) <= 160


def test_fallo_corto_que_nombra_a_un_juzgado_junto_a_senora():
    texto = FALLO_CORTO.replace(
        "La accionante promovió",
        "La señora MARIA PRUEBA, quien reclama un pago al Juzgado Quince Laboral del Circuito de Medellín, promovió",
    )
    assert rol(texto) == "fallo_a_quo"


AUTO_CORTO = (
    "JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nMedellín, 5 de octubre de 2027\nAUTO\nANTECEDENTES\n"
    "La señora MARIA PRUEBA promovió acción de tutela.\nCONSIDERACIONES\nEl Despacho es competente.\n"
    "RESUELVE\n{resuelve}\nNotifíquese y cúmplase.\nJUEZ"
)


@pytest.mark.parametrize(
    "resuelve",
    [
        "PRIMERO: Negar la nulidad solicitada.",
        "PRIMERO: Asúmase el conocimiento de la acción de tutela. SEGUNDO: Notifíquese a la accionada, que dentro de los tres días siguientes a su notificación rinda informe.",
        "PRIMERO: Dar trámite a la acción de tutela. SEGUNDO: la accionada rendirá informe dentro de los tres días siguientes a su notificación.",
        "PRIMERO: Declarar la nulidad. Si fuere impugnada esta decisión, se remitirá al superior.",
        "PRIMERO: Requerir a la accionada para que cumpla el fallo. Procede la impugnación del auto.",
        "PRIMERO: Se admite la acción de tutela. Si fuere impugnada esta decisión, remítase.",
    ],
)
def test_auto_corto_con_antecedentes_consideraciones_y_resuelve_no_es_fallo(resuelve):
    assert rol(AUTO_CORTO.format(resuelve=resuelve)) != "fallo_a_quo"


def test_texto_corto_sin_titulos_de_seccion_no_es_fallo():
    corrido = (
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL Medellín, 12 de marzo de 2027. Acción de tutela de MARIA PRUEBA. Antecedentes: "
        "pidió respuesta. Consideraciones: competencia del despacho. Resuelve: tutelar el derecho. Si fuere impugnada, remítase."
    )
    assert rol(corrido) == "otro"


def test_escrito_dirigido_al_juez_con_las_tres_partes_no_es_fallo():
    escrito = "Señor JUEZ PENAL MUNICIPAL E.S.D.\nRef. Alegatos de la accionada\n" + FALLO_CORTO
    assert rol(escrito) != "fallo_a_quo"
    r, ev = clasificar(doc(escrito))
    assert r in ("otro", "contestacion")


def test_el_aviso_dice_por_que_un_fallo_corto_no_se_acepto():
    corrido = (
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL Medellín, 12 de marzo de 2027. Acción de tutela de MARIA PRUEBA. Antecedentes: "
        "pidió respuesta. Consideraciones: competencia del despacho. Resuelve: tutelar el derecho."
    )
    motivo = candidato(doc(corrido), "fallo_a_quo")
    assert motivo is not None and "corto" in motivo and "Resuelve" in motivo
    assert candidato(doc(FALLO_CORTO), "fallo_a_quo") is None
    assert candidato(doc("x" * 60), "fallo_a_quo") is None


TUTELA_DE_LA_PERSONA = (
    "Medellín, 14 de septiembre de 2027\nSeñor\nJUEZ DE TUTELAS (REPARTO)\nE. S. D.\n"
    "Referencia: ACCIÓN DE TUTELA de MARIA PRUEBA contra ENTIDAD PRUEBA S.A.S.\n"
    "Respetado juez: promuevo acción de tutela contra ENTIDAD PRUEBA S.A.S., {motivo}, y vulnerar mis derechos fundamentales.\n"
    "HECHOS\n1. Soy afiliada a la entidad.\n2. Radiqué la solicitud y no hubo trámite.\nPRETENSIONES\nSolicito se ordene a la accionada resolver."
)


@pytest.mark.parametrize(
    "motivo",
    [
        "por no dar respuesta de fondo a mis solicitudes",
        "por no dar\nrespuesta de fondo a mis solicitudes",
        "por negarse a entregar el informe de la junta médica",
        "porque no contesta mis llamadas ni mis correos",
        "por no tramitar la impugnación de mi dictamen de pérdida de capacidad laboral",
        "por negarse a apelar la decisión de la junta",
        "porque la entidad se niega a dar respuesta",
    ],
)
def test_escrito_de_tutela_aunque_hable_de_respuesta_informe_o_impugnacion(motivo):
    assert rol(TUTELA_DE_LA_PERSONA.format(motivo=motivo)) == "escrito_tutela"


@pytest.mark.parametrize(
    "titulo",
    [
        "Referencia: ACCIÓN DE TUTELA - DERECHO DE PETICIÓN - FALTA DE RESPUESTA",
        "Asunto: Acción de tutela - Falta de respuesta",
        "Referencia: Radicado 2027-00001. Acción de tutela - Sin respuesta a la petición",
    ],
)
def test_tutela_por_falta_de_respuesta_no_es_contestacion(titulo):
    texto = TUTELA_DE_LA_PERSONA.format(motivo="por no resolver mi solicitud").replace(
        "Referencia: ACCIÓN DE TUTELA de MARIA PRUEBA contra ENTIDAD PRUEBA S.A.S.", titulo
    )
    assert rol(texto) == "escrito_tutela"


def test_la_persona_que_narra_su_impugnacion_en_los_hechos_sigue_siendo_tutela():
    texto = TUTELA_DE_LA_PERSONA.format(motivo="por no resolver mi solicitud").replace(
        "2. Radiqué", "2. IMPUGNO ante la junta su decisión, sin respuesta. 3. Radiqué"
    )
    assert rol(texto) == "escrito_tutela"


def test_el_escrito_de_tutela_no_arrastra_a_la_contestacion_ni_a_la_impugnacion():
    assert rol(CONTESTACION) == "contestacion"
    contestacion_con_tutela = CONTESTACION.replace("HECHOS", "RESPUESTA A LOS HECHOS")
    assert rol(contestacion_con_tutela) == "contestacion"
    impugna = "Señor JUEZ TREINTA Y TRES PENAL MUNICIPAL E.S.D. Ref.: IMPUGNACIÓN del fallo de tutela. Accionante: MARIA PRUEBA. " + "texto " * 20
    assert rol(impugna) == "impugnacion"


@pytest.mark.parametrize(
    "presentacion",
    [
        "Ref: Acción de tutela 2027-00001\nMe permito dar respuesta a la acción de tutela de la referencia.",
        "Ref: Acción de tutela 2027-00001\nPor medio del presente doy respuesta a la acción de tutela.",
        "Ref: Respuesta a la acción de tutela 2027-00001",
        "Referencia: Escrito de respuesta a la acción de tutela",
        "Referencia: Radicado 2027-00001. Respuesta a la acción de tutela",
        "Asunto: Rad. 2027-00001-01 – Memorial de respuesta a la acción de tutela",
    ],
)
def test_respuesta_explicita_con_hechos_y_pretensiones_no_es_tutela(presentacion):
    texto = (
        f"Medellín, 4 de marzo de 2027\nSeñor Juez\n{presentacion}\n"
        "HECHOS\n1. La entidad atendió la solicitud.\nPRETENSIONES\nSolicito se declare improcedente."
    )
    assert rol(texto) == "contestacion"


def test_el_aviso_dice_por_que_un_escrito_parecido_a_la_tutela_no_se_acepto():
    informe = TUTELA_DE_LA_PERSONA.format(motivo="por no responder").replace("Referencia: ACCIÓN DE TUTELA de", "Referencia: Informe de la acción de tutela de")
    assert rol(informe) != "escrito_tutela"
    assert "otra pieza" in (candidato(doc(informe), "escrito_tutela") or "")
    con_radicado = TUTELA_DE_LA_PERSONA.format(motivo="por no responder").replace("E. S. D.", f"E. S. D.\nRadicado {CUI}")
    assert rol(con_radicado) != "escrito_tutela"
    assert "ya trae un radicado" in (candidato(doc(con_radicado), "escrito_tutela") or "")
    assert candidato(doc(TUTELA_DE_LA_PERSONA.format(motivo="por no responder")), "escrito_tutela") is None


JUZGADO_DE = "Juzgado 33 Penal Municipal Control Garantías - Antioquia - Medellín <pmpal33med@cendoj.ramajudicial.gov.co>"
ACCIONADA_DE = "ENTIDAD PRUEBA S.A.S. <notificaciones@entidadprueba.ejemplo.test>"
PERSONA_DE = "Maria Prueba <maria@correo.com>"


def correo_de_escritorio(de: str, asunto: str, cuerpo: str, para: str = "maria@correo.com; notificaciones@entidadprueba.ejemplo.test", orden: str = "outlook") -> str:
    if orden == "outlook":
        return f"De: {de}\nEnviado el: martes, 6 de abril de 2027 9:54\nPara: {para}\nAsunto: {asunto}\n\n{cuerpo}"
    return f"Asunto: {asunto}\nDe: {de}\nFecha: 6/04/2027 9:54\nPara: {para}\n\n{cuerpo}"


@pytest.mark.parametrize("orden", ["outlook", "thunderbird"])
def test_correo_de_notificacion_con_de_enviado_el_para_asunto(orden):
    texto = correo_de_escritorio(
        JUZGADO_DE,
        "NOTIFICACIÓN AUTO QUE CONCEDE IMPUGNACIÓN TUTELA 2027-00412",
        "Por medio del presente notifico el auto por el cual se concede la impugnación. Se concede la impugnación contra el fallo.",
        orden=orden,
    )
    assert rol(texto) == "notificacion"


def test_el_auto_que_concede_sigue_siendo_auto_aunque_traiga_de_para_asunto():
    memo = (
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nDe: Secretaría\nPara: Juez\nAsunto: Impugnación\nFecha: 6 de abril de 2027\n"
        "Se concede la impugnación contra el fallo de tutela. Notifíquese y cúmplase."
    )
    assert rol(memo) == "auto_concede_impugnacion"


@pytest.mark.parametrize(
    "nota",
    [
        "De: Secretaría\nEnviado el: martes\nPara: Juez\nAsunto: Notificación\nSe notifica el fallo.",
        "NOTA INTERNA\nDe: Oficina Judicial\nPara: Juzgado 33\nAsunto: Reparto de tutela\nSe remite el reparto de la tutela de MARIA PRUEBA.",
    ],
)
def test_nota_con_de_para_asunto_pero_sin_direccion_no_es_correo(nota):
    assert rol(nota) == "otro"


def test_el_correo_externo_que_cita_la_concesion_no_es_el_auto():
    texto = correo_de_escritorio(
        PERSONA_DE,
        "RE: NOTIFICACION AUTO QUE CONCEDE IMPUGNACION TUTELA 2027-00412",
        "Recibido, muchas gracias.",
        para="pmpal33med@cendoj.ramajudicial.gov.co",
    )
    assert rol(texto) == "correo"


@pytest.mark.parametrize(
    "asunto",
    [
        "Pronunciamiento sobre la impugnación - tutela 2027-00412",
        "Oposición a la impugnación - tutela 2027-00412",
        "Alegatos sobre la impugnación - tutela 2027-00412",
        "Traslado de impugnación - tutela 2027-00412",
    ],
)
def test_correo_de_la_accionada_que_solo_menciona_la_impugnacion_no_es_impugnacion(asunto):
    texto = correo_de_escritorio(
        ACCIONADA_DE,
        asunto,
        "Respetados señores: nos pronunciamos frente a la impugnación presentada por la accionante contra el fallo y solicitamos que se confirme.",
        para="pmpal33med@cendoj.ramajudicial.gov.co",
    )
    assert rol(texto) != "impugnacion"


@pytest.mark.parametrize(
    "asunto,cuerpo",
    [
        ("IMPUGNACIÓN FALLO TUTELA 2027-00412", "Adjunto el escrito."),
        ("Tutela 2027-00412 Maria Prueba", "Buenas tardes, adjunto escrito de impugnación contra el fallo."),
        ("RE: NOTIFICACION AUTO QUE CONCEDE IMPUGNACION TUTELA 2027-00412", "Señor Juez: IMPUGNO el fallo del 28 de marzo de 2027 por las razones adjuntas."),
    ],
)
def test_correo_de_una_persona_que_interpone_la_impugnacion(asunto, cuerpo):
    texto = correo_de_escritorio(PERSONA_DE, asunto, cuerpo, para="pmpal33med@cendoj.ramajudicial.gov.co")
    assert rol(texto) == "impugnacion"


@pytest.mark.parametrize(
    "cuerpo",
    [
        "Presento oportunamente la impugnación contra la sentencia.",
        "Me permito presentar y sustentar la impugnación.",
        "Me permito interponer y sustentar el recurso de apelación.",
        "Adjunto sustentación del recurso de apelación.",
        "Adjunto respetuosamente el escrito de sustentación de la impugnación.",
    ],
)
def test_el_correo_con_formula_de_presentacion_o_sustentacion_es_impugnacion(cuerpo):
    assert rol(correo_de_escritorio(PERSONA_DE, "Tutela 2027-00001", cuerpo)) == "impugnacion"


def test_correo_de_la_accionada_que_cuenta_la_impugnacion_de_otro():
    cuerpo = "Informamos que la accionante presentó impugnación contra el fallo y que la entidad ya pagó."
    texto = correo_de_escritorio(ACCIONADA_DE, "Tutela 2027-00412", cuerpo, para="pmpal33med@cendoj.ramajudicial.gov.co")
    assert rol(texto) == "correo"


@pytest.mark.parametrize("asunto,esperado", [("Contestación de tutela", "contestacion"), ("Tutela 2027-00001", "correo")])
@pytest.mark.parametrize(
    "cuerpo",
    [
        "Adjunto respuesta a la impugnación presentada por la accionante.",
        "Presento mi respuesta a la impugnación de la accionante y solicito confirmar el fallo.",
        "Adjunto copia del auto que concede la impugnación.",
        "Presento oportunamente la contestación a la impugnación de la accionante.",
        "Me permito presentar y sustentar los descargos frente a la impugnación.",
        "Adjunto respetuosamente el escrito de respuesta al recurso de apelación.",
    ],
)
def test_adjuntar_o_presentar_otra_pieza_no_interpone_impugnacion(asunto, esperado, cuerpo):
    assert rol(correo_de_escritorio(ACCIONADA_DE, asunto, cuerpo)) == esperado


@pytest.mark.parametrize("separador", [" ", "\n"])
@pytest.mark.parametrize(
    "cuerpo,esperado",
    [
        ("Interpongo impugnación contra el fallo.", "impugnacion"),
        ("Recibí la notificación. Presento impugnación contra el fallo.", "impugnacion"),
        ("Presento respuesta a la impugnación de la accionante.", "notificacion"),
        ("Acuso recibo. La accionante presentó impugnación contra el fallo.", "notificacion"),
        ("No interpongo impugnación contra el fallo.", "notificacion"),
    ],
)
def test_correo_reenviado_distingue_la_impugnacion_del_asunto_heredado(separador, cuerpo, esperado):
    reenviado = separador.join([
        "Se remite el mensaje de la parte.",
        f"De: {PERSONA_DE}",
        "Enviado: martes, 6 de abril de 2027 09:54",
        "Para: pmpal33med@cendoj.ramajudicial.gov.co",
        "Asunto: RE: NOTIFICACIÓN DE SENTENCIA",
        cuerpo,
    ])
    texto = correo_de_escritorio(JUZGADO_DE, "RV: NOTIFICACIÓN DE SENTENCIA", reenviado)
    assert rol(texto) == esperado


def test_correo_del_juzgado_que_reenvia_el_pronunciamiento_de_otra_parte_no_es_impugnacion():
    reenviado = (
        "Se remite. De: " + ACCIONADA_DE + " Enviado: martes Para: pmpal33med@cendoj.ramajudicial.gov.co "
        "Asunto: Pronunciamiento sobre la impugnación. Nos pronunciamos frente a la impugnación y pedimos confirmar."
    )
    texto = correo_de_escritorio(JUZGADO_DE, "RV: Pronunciamiento sobre la impugnación", reenviado, para="x@y.co")
    assert rol(texto) == "correo"


AUTO_ADMITE = (
    "JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS\nMedellín, 15 de septiembre de 2027\n"
    "Radicado {cui}\nSE ADMITE la acción de tutela promovida por MARIA PRUEBA contra ENTIDAD PRUEBA S.A.S. Notifíquese y cúmplase.\nJUEZ"
)
AUTO_CONCEDE = (
    "JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS\nMedellín, 6 de octubre de 2027\n"
    "Se concede la impugnación presentada por la accionante contra el fallo de tutela. Remítase al superior. Cúmplase.\nJUEZ"
)
FORMULAS_DE_SECRETARIA = [
    "SECRETARÍA\nINFORME SECRETARIAL: Señor Juez, le informo que se recibió la acción de tutela por reparto.\n",
    "Al Despacho de la señora Juez, le informo que la accionante presentó escrito.\n",
    "NOTA SECRETARIAL. Señora Jueza: el fallo fue notificado y se recibió escrito de impugnación.\n",
    "Señor Juez: me permito informar que se recibió la acción de tutela.\n",
    "Informe de Secretaría: Honorable Juez, se recibió la tutela.\n",
]


@pytest.mark.parametrize("formula", FORMULAS_DE_SECRETARIA)
def test_el_auto_se_reconoce_por_su_contenido_aunque_abra_con_una_nota_de_secretaria(formula):
    assert rol(formula + AUTO_ADMITE.format(cui=CUI)) == "auto_admisorio"
    assert rol(formula + AUTO_CONCEDE) == "auto_concede_impugnacion"


@pytest.mark.parametrize("formula", FORMULAS_DE_SECRETARIA)
def test_una_nota_de_secretaria_nunca_hace_de_un_auto_un_escrito_de_tutela(formula):
    nota = formula + "ACCIÓN DE TUTELA de MARIA PRUEBA contra ENTIDAD PRUEBA S.A.S.\n" + AUTO_ADMITE.format(cui=CUI)
    assert rol(nota) != "escrito_tutela"


def test_el_escrito_de_una_parte_que_dice_me_permito_informar_no_es_un_auto():
    escrito = (
        "Señor Juez\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL\nE.S.D.\nMe permito informar que la entidad pagó. "
        "Solicito se declare hecho superado y se admita el desistimiento de la acción de tutela."
    )
    assert rol(escrito) not in ("auto_admisorio", "auto_concede_impugnacion", "escrito_tutela")


# --- impugnación escrita con verbo o sin saludo al juez -------------------------------------------------------------

ENCABEZADO_PARTE = "Medellín, 1 de octubre de 2027\n{saludo}\nRef: Acción de tutela {cui} de MARIA PRUEBA\n"


@pytest.mark.parametrize(
    "saludo",
    [
        "Señor Juez\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL\nE.S.D.",
        "Dr. RICARDO SALAZAR\nJuez Treinta y Tres Penal Municipal",
        "Su Señoría\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL",
        "Cordial saludo,",
        "JUEZ TREINTA Y TRES PENAL MUNICIPAL\nCiudad",
        "Al Juzgado Treinta y Tres Penal Municipal\nMedellín",
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL",
    ],
)
@pytest.mark.parametrize(
    "acto",
    [
        "Yo, MARIA PRUEBA, IMPUGNO el fallo del 28 de septiembre de 2027.",
        "Por medio del presente me permito impugnar el fallo de tutela.",
        "Sustento la impugnación contra el fallo proferido por su Despacho.",
        "APELO la sentencia de tutela del 28 de septiembre.",
    ],
)
def test_impugnacion_con_verbo_y_cualquier_saludo(saludo, acto):
    texto = ENCABEZADO_PARTE.format(saludo=saludo, cui=CUI) + acto + " " + "argumentos " * 30
    assert rol(texto) == "impugnacion"


def test_impugnacion_con_titulo_de_recurso_de_apelacion_tras_la_fecha():
    texto = "Medellín, 1 de octubre de 2027\nRECURSO DE APELACIÓN\nContra la sentencia del 28 de septiembre de 2027\nMARIA PRUEBA, accionante. " + "argumentos " * 30
    assert rol(texto) == "impugnacion"


@pytest.mark.parametrize(
    "presentacion",
    [
        "Ref: Impugnación del fallo de tutela\nExpongo mis argumentos contra lo decidido.",
        "Ref: Acción de tutela\nInterpongo impugnación contra la sentencia.",
    ],
)
def test_la_impugnacion_sin_esd_que_cita_el_cierre_del_fallo_sigue_siendo_de_parte(presentacion):
    texto = (
        "Medellín, 22 de marzo de 2027\nSeñor Juez\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL\n"
        f"{presentacion}\nLa sentencia resolvió: «Niega el amparo. Notifíquese y cúmplase»."
    )
    assert rol(texto) == "impugnacion"


def test_el_auto_que_cita_el_recurso_de_la_parte_sigue_siendo_del_juzgado():
    auto = AUTO_CONCEDE.replace(
        "Se concede la impugnación", "El escrito decía: «Señor Juez, interpongo impugnación contra la sentencia». Se concede la impugnación"
    )
    assert rol(auto) == "auto_concede_impugnacion"


def test_el_auto_del_juzgado_que_menciona_la_impugnacion_no_es_impugnacion():
    auto = AUTO_CONCEDE.replace("Se concede la impugnación", "El Despacho no impugna ni apela; se concede la impugnación")
    assert rol(auto) == "auto_concede_impugnacion"
    fallo = FALLO_PAGINA + " Si no fuere impugnada esta decisión se enviará a la Corte. Yo, el Juez, la notifico."
    assert rol([fallo] * 6) == "fallo_a_quo"


def test_la_respuesta_de_la_accionada_que_dice_impugno_la_pretension_no_es_impugnacion():
    texto = (
        "Medellín, 4 de marzo de 2027\nSeñor JUEZ TREINTA Y TRES PENAL MUNICIPAL\nRef. Contestación de la acción de tutela de MARIA PRUEBA\n"
        "Me opongo a las pretensiones: impugno los hechos 3 y 4 por no ser ciertos. Solicito se declare improcedente la tutela. " + "texto " * 20
    )
    assert rol(texto) == "contestacion"


# --- dos fallos del mismo caso: manda la fecha del encabezado --------------------------------------------------------


def fallo_con(cui: str, fecha: str, paginas: int, nombre: str, doc_id: str, juzgado: str = "JUZGADO TREINTA Y TRES PENAL MUNICIPAL") -> Doc:
    cabeza = f"{juzgado}\nMedellín, {fecha}\nRadicado {cui}\n{FALLO_PAGINA}"
    d = doc([cabeza] + [FALLO_PAGINA] * (paginas - 1), nombre, doc_id)
    d.rol = "fallo_a_quo"
    return d


FECHAS = {"1a-001": "2027-03-12", "1a-002": "2027-06-30"}


def test_con_dos_fallos_del_caso_se_conserva_el_mas_reciente_aunque_sea_mas_corto():
    original = fallo_con(CUI, "12 de marzo de 2027", 8, "005.pdf", "1a-001")
    nuevo = fallo_con(CUI, "30 de junio de 2027", 5, "010.pdf", "1a-002")
    resolver_caso([original, nuevo], PREFIJO, lambda d: FECHAS[d.doc_id])
    assert (original.rol, nuevo.rol) == ("otro", "fallo_a_quo")
    assert "1a-002" in original.evidencia and "reciente" in original.evidencia


def test_el_orden_de_los_archivos_no_decide_entre_dos_fallos():
    nuevo = fallo_con(CUI, "30 de junio de 2027", 5, "001.pdf", "1a-002")
    original = fallo_con(CUI, "12 de marzo de 2027", 8, "002.pdf", "1a-001")
    resolver_caso([nuevo, original], PREFIJO, lambda d: FECHAS[d.doc_id])
    assert (nuevo.rol, original.rol) == ("fallo_a_quo", "otro")


@pytest.mark.parametrize(
    "fechas",
    [
        {"1a-001": "2027-03-12", "1a-002": "2027-03-12"},
        {"1a-001": "2027-03-12", "1a-002": None},
        {"1a-001": None, "1a-002": None},
    ],
)
def test_sin_fechas_distintas_y_legibles_se_conserva_el_de_mas_paginas(fechas):
    corto = fallo_con(CUI, "12 de marzo de 2027", 5, "005.pdf", "1a-001")
    largo = fallo_con(CUI, "12 de marzo de 2027", 8, "010.pdf", "1a-002")
    resolver_caso([corto, largo], PREFIJO, lambda d: fechas[d.doc_id])
    assert (corto.rol, largo.rol) == ("otro", "fallo_a_quo")
    assert "más páginas" in corto.evidencia


def test_la_fecha_no_rescata_a_un_fallo_de_otro_radicado_ni_al_del_circuito():
    del_caso = fallo_con(CUI, "12 de marzo de 2027", 6, "005.pdf", "1a-001")
    ajeno_reciente = fallo_con(OTRO_CUI, "30 de junio de 2027", 6, "010.pdf", "1a-002")
    resolver_caso([del_caso, ajeno_reciente], PREFIJO, lambda d: FECHAS[d.doc_id])
    assert (del_caso.rol, ajeno_reciente.rol) == ("fallo_a_quo", "otro")
    municipal = fallo_con(CUI, "12 de marzo de 2027", 6, "005.pdf", "1a-001")
    circuito = fallo_con(CUI, "30 de junio de 2027", 6, "010.pdf", "1a-002", "JUZGADO TERCERO PENAL DEL CIRCUITO")
    resolver_caso([municipal, circuito], PREFIJO, lambda d: FECHAS[d.doc_id])
    assert (municipal.rol, circuito.rol) == ("fallo_a_quo", "otro")


# --- un fallo con otro radicado: único candidato se conserva ----------------------------------------------------------


def test_el_unico_fallo_con_otro_radicado_se_conserva_para_que_la_ingesta_avise():
    solo = fallo_con(OTRO_CUI, "12 de marzo de 2027", 6, "005.pdf", "1a-001")
    resolver_caso([solo], PREFIJO)
    assert solo.rol == "fallo_a_quo"


def test_dos_fallos_con_otro_radicado_se_conservan_uno_solo():
    uno = fallo_con(OTRO_CUI, "12 de marzo de 2027", 6, "005.pdf", "1a-001")
    otro = fallo_con(OTRO_CUI, "30 de junio de 2027", 6, "010.pdf", "1a-002")
    resolver_caso([uno, otro], PREFIJO, lambda d: FECHAS[d.doc_id])
    assert sorted(d.rol for d in (uno, otro)) == ["fallo_a_quo", "otro"]


# --- radicados cortos ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "texto,esperados",
    [
        ("Radicado 2027-00987 de la accionante", ["2027-00987"]),
        ("Rad. 2027 - 00987-01", ["2027-00987"]),
        ("2027/00987 y 2026-00412 y 2027-00987", ["2027-00987", "2026-00412"]),
        ("Medellín, 2027-09-28", []),
        ("Fecha 28/09/2027 8:12", []),
        ("Teléfono 3001234567 y cédula 12345678", []),
        (f"CUI {CUI}", []),
    ],
)
def test_radicados_cortos(texto, esperados):
    assert radicados_cortos(texto) == esperados


def test_radicado_corto_del_caso():
    assert radicado_corto_del_caso(PREFIJO) == "2027-00001"


# --- una contestación cuyo comienzo es el oficio remisorio de la apoderada (#250) ------------------------------------

PIE_DEL_OFICIO = "Atentamente,\nJULIANA APODERADA EJEMPLO\nC.C. 11.111.111 - T.P. 111.111 del C.S. de la J."


def oficio_remisorio(saludo: bool = True, remite: str = "adjuntamos respuesta a la Tutela de la referencia") -> str:
    destinatario = "Doctor\nANDRES JUEZ EJEMPLO\nJUEZ TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS\n" if saludo else ""
    return (
        f"Medellín, 3 de marzo de 2027\n{destinatario}Palacio de Justicia\nMedellín - Antioquia\n"
        f"RADICADO: {CUI}\nACCIONANTE: MARIA PRUEBA\nACCIONADA: OPERADORA EJEMPLO S.A.S.\n"
        "VINCULADOS: ENTIDAD UNO, ENTIDAD DOS, ENTIDAD TRES\nASUNTO: Remisión de documentos\n"
        "NOTIFICACIONES: Calle 10 # 20-30, Medellín; correo notificaciones@operadoraejemplo.example; teléfono 604 000 0000\n"
        "REFERENCIA INTERNA: gestión jurídica y de servicio al cliente, expediente 2027-A-000123 de la sociedad\nCordial saludo,\n"
        "JULIANA APODERADA EJEMPLO, mayor de edad, identificada con la cédula de ciudadanía número 11.111.111 y la tarjeta "
        "profesional número 111.111 del Consejo Superior de la Judicatura, obrando como apoderada especial de OPERADORA "
        f"EJEMPLO S.A.S., {remite}, junto con los anexos que la acompañan.\n{PIE_DEL_OFICIO}"
    )


CUERPO_DE_LA_RESPUESTA = [
    "La sociedad accionada atendió cada solicitud dentro del término legal. " + "Detalle de la gestión realizada. " * 60,
    "Frente a la pretensión de la accionante, la sociedad acreditó la entrega del servicio. " + "Soporte de la gestión. " * 60,
]
PAGINAS_DE_PODER = ["PODER ESPECIAL\nConfiero poder especial a la doctora Juliana Apoderada Ejemplo. " + "Facultades del poder. " * 40]
PAGINAS_DE_CERTIFICADO = [
    "CERTIFICADO DE EXISTENCIA Y REPRESENTACIÓN LEGAL\nCámara de Comercio de Medellín. " + "Datos de la matrícula. " * 40,
    "Continuación del certificado. " + "Datos de los representantes. " * 40,
]


def respuesta_con_oficio(nombre: str, saludo: bool = True, remite: str = "adjuntamos respuesta a la Tutela de la referencia") -> Doc:
    return doc([oficio_remisorio(saludo, remite), *CUERPO_DE_LA_RESPUESTA, *PAGINAS_DE_PODER, *PAGINAS_DE_CERTIFICADO], nombre)


def test_el_oficio_sintetico_pone_el_rasgo_pasados_los_700_caracteres():
    assert oficio_remisorio().lower().index("adjuntamos respuesta") > 700
    assert oficio_remisorio(saludo=False).lower().index("adjuntamos respuesta") > 700


@pytest.mark.parametrize("saludo", [True, False], ids=["con_saludo_al_juez", "sin_saludo_al_juez"])
@pytest.mark.parametrize("nombre", ["008_008RespuestaOperador.pdf", "008.pdf"], ids=["nombre_dice_respuesta", "nombre_neutro"])
def test_contestacion_con_oficio_remisorio_no_es_otro(saludo, nombre):
    r, evidencia = clasificar(respuesta_con_oficio(nombre, saludo))
    assert r == "contestacion"
    assert "adjuntamos respuesta a la Tutela" in evidencia and "p. 1" in evidencia
    assert ("nombre del archivo" in evidencia) is nombre.startswith("008_")


@pytest.mark.parametrize(
    "remite",
    [
        "damos respuesta a la acción de tutela de la referencia",
        "me permito remitir la contestación de la acción de tutela de la referencia",
        "allego los descargos frente a la tutela de la referencia",
        "con el fin de dar respuesta a la acción de tutela de la referencia",
        "rindo informe sobre los hechos de la tutela de la referencia",
        "para contestar la acción de tutela de la referencia",
    ],
)
def test_oficio_remisorio_con_otras_formulas_de_respuesta(remite):
    assert rol(oficio_remisorio(remite=remite).replace("Cordial saludo,", "x" * 700 + "\nCordial saludo,"), "008.pdf") == "contestacion"


def test_contestacion_cuyo_titulo_esta_en_la_segunda_pagina():
    oficio = oficio_remisorio(remite="adjuntamos los documentos de la referencia")
    texto = [oficio, "CONTESTACIÓN A LA ACCIÓN DE TUTELA\nLa sociedad se opone a las pretensiones. " + "Argumento. " * 80, *PAGINAS_DE_PODER]
    r, evidencia = clasificar(doc(texto, "008.pdf"))
    assert r == "contestacion" and "p. 2" in evidencia


def test_el_nombre_del_archivo_desempata_cuando_el_texto_no_trae_rasgos():
    texto = oficio_remisorio(remite="adjuntamos los documentos de la referencia")
    assert rol(texto, "008.pdf") == "otro"
    r, evidencia = clasificar(doc(texto, "008_008RespuestaOperador.pdf"))
    assert r == "contestacion"
    assert "008_008RespuestaOperador.pdf" in evidencia and "no trae rasgos de otro rol" in evidencia


@pytest.mark.parametrize("nombre", ["009RespuestaAnexo3.pdf", "010PoderRespuesta.pdf", "011CertificadoRespuesta.pdf"])
def test_el_nombre_de_un_anexo_de_la_respuesta_no_la_convierte_en_contestacion(nombre):
    assert rol(oficio_remisorio(remite="adjuntamos los documentos de la referencia"), nombre) == "otro"


def test_el_nombre_no_contradice_lo_que_dice_el_texto():
    assert rol("Señor JUEZ TREINTA Y TRES PENAL MUNICIPAL E.S.D. Ref.: IMPUGNACIÓN del fallo de tutela. Accionante: MARIA PRUEBA. " + "texto " * 20, "008Respuesta.pdf") == "impugnacion"
    assert rol(FALLO_PAGINA, "008Respuesta.pdf") != "contestacion"
    assert rol(ESCRITO, "008Respuesta.pdf") == "escrito_tutela"
    assert rol(CONCEDE, "008Respuesta.pdf") == "auto_concede_impugnacion"


def test_un_documento_del_juzgado_no_es_contestacion_aunque_el_nombre_diga_respuesta():
    oficio_del_juzgado = (
        "JUZGADO TREINTA Y TRES PENAL MUNICIPAL\nMedellín, 5 de marzo de 2027\n" + "x" * 700 +
        "\nSe remite la respuesta a la tutela al superior.\nNotifíquese y cúmplase."
    )
    assert rol(oficio_del_juzgado, "008Respuesta.pdf") == "otro"


@pytest.mark.parametrize(
    "texto",
    [
        "Medellín, 3 de marzo de 2027\nSeñor JUEZ\nRef. Acción de tutela\n" + "x" * 700 + "\nLa entidad no dio respuesta a mi petición y por eso presento esta acción de tutela.",
        "Medellín, 3 de marzo de 2027\nSeñor JUEZ\nMEMORIAL\n" + "x" * 700 + "\nAdjunto el informe médico de la accionante dentro de la tutela.",
        "Medellín, 3 de marzo de 2027\nSeñor JUEZ\n" + "x" * 700 + "\nAdjunto la respuesta de la EPS a mi petición, en el marco de la tutela.",
    ],
)
def test_menciones_de_respuesta_o_informe_ajenas_a_una_contestacion_no_la_son(texto):
    assert rol(texto, "012Memorial.pdf") != "contestacion"


@pytest.mark.parametrize("titulo", ["Contestación a su derecho de petición", "RESPUESTA A SU SOLICITUD", "Contestación de la queja radicada"])
def test_la_respuesta_de_una_entidad_a_una_peticion_o_queja_no_es_la_contestacion_de_la_tutela(titulo):
    carta = f"Medellín, 3 de marzo de 2027\n{titulo}\nSeñora MARIA PRUEBA\n" + "Le informamos el estado de su trámite. " * 30
    assert rol(carta, "012CartaEntidad.pdf") == "otro"


def test_el_rol_fijado_por_el_usuario_sobrevive_a_una_nueva_lectura():
    from tutela2.ingest import reaplicar
    from tutela2.models import Ingesta

    d = respuesta_con_oficio("008_008RespuestaOperador.pdf")
    d.rol, d.evidencia = clasificar(d)
    ing = Ingesta(documentos=[d])
    fijada = reaplicar(ing, {d.doc_id: "memorial"})
    assert fijada.documentos[0].rol == "memorial" and fijada.documentos[0].rol_origen == "usuario"
    otra_vez = reaplicar(fijada, {d.doc_id: "memorial"})
    assert otra_vez.documentos[0].rol == "memorial" and otra_vez.documentos[0].rol_origen == "usuario"
