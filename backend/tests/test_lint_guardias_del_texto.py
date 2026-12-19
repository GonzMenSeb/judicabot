from __future__ import annotations

import pytest

from tutela2 import citas, lint
from tutela2.models import (
    AperturaLLM,
    BloqueLLM,
    CasoConcretoLLM,
    CitaVerificada,
    ConsideracionesLLM,
    Contestacion,
    Doc,
    Fechas,
    Ingesta,
    Metadatos,
    MetadatosLLM,
    Pagina,
    ParrafoLLM,
    Reparo,
)


def _bloquea(msgs: list[str]) -> list[str]:
    assert all(m.startswith(("BLOQUEA: ", "ALERTA: ")) for m in msgs)
    return [m for m in msgs if m.startswith("BLOQUEA: ")]


def _alerta(msgs: list[str]) -> list[str]:
    return [m for m in msgs if m.startswith("ALERTA: ")]


def _ing(*textos: str) -> Ingesta:
    docs = [
        Doc(
            doc_id=f"1a-00{i}", ruta=f"{i}.pdf", nombre=f"{i}.pdf", instancia="1a", rol="escrito_tutela", sha256=str(i),
            paginas=[Pagina(n=1, texto=t)],
        )
        for i, t in enumerate(textos, 1)
    ]
    return Ingesta(documentos=docs, metadatos=Metadatos(fechas=Fechas()))


PROSA_5_DE_OCTUBRE = "La impugnación se presentó el 5 de octubre de 2026."
EL_5_DE_OCTUBRE_EN_EL_DOCUMENTO = [
    "Dado en Medellín, a los cinco (5) días del mes de octubre de dos mil veintiséis (2026).",
    "A los cinco días del mes de octubre de 2026 se radicó el escrito.",
    "Medellín, 5 de octubre, 2026.",
    "Medellín, octubre 5, 2026.",
    "Recibido el 05/10/26 en la secretaría.",
    "Fecha: 05-oct-2026.",
    "Fecha: 05/oct/2026.",
    "Fecha: 2026.10.05",
    "el día 5 de octubre del año 2026",
    "el cinco (5) de octubre de dos mil veintiséis",
    "el 5 de octubre de dos mil veintiséis",
    "Fecha de notificación: 5 de Octubre/2026",
    "Medellín, 5 de octubre de 2026.",
]


@pytest.mark.parametrize("fuente", EL_5_DE_OCTUBRE_EN_EL_DOCUMENTO)
def test_datos_ajenos_la_fecha_del_documento_en_cualquier_formato_no_bloquea_la_del_modelo(fuente):
    assert lint.datos_ajenos(PROSA_5_DE_OCTUBRE, _ing(fuente)) == []


@pytest.mark.parametrize("fuente", EL_5_DE_OCTUBRE_EN_EL_DOCUMENTO)
def test_datos_ajenos_otra_fecha_del_modelo_sigue_bloqueando_con_cualquier_formato_en_el_documento(fuente):
    msgs = lint.datos_ajenos("La impugnación se presentó el 6 de octubre de 2026.", _ing(fuente))
    assert len(msgs) == len(_bloquea(msgs)) == 1 and "06/10/2026" in msgs[0]


@pytest.mark.parametrize("prosa", EL_5_DE_OCTUBRE_EN_EL_DOCUMENTO)
def test_datos_ajenos_la_fecha_del_modelo_en_cualquier_formato_se_compara_con_la_del_documento(prosa):
    assert lint.datos_ajenos(prosa, _ing("Medellín, 5 de octubre de 2026.")) == []
    msgs = lint.datos_ajenos(prosa, _ing("Medellín, 6 de octubre de 2026."))
    assert len(msgs) == len(_bloquea(msgs)) == 1 and "05/10/2026" in msgs[0]


@pytest.mark.parametrize(
    "prosa",
    [
        "El fallo se notificó el 30 de octubre de 2026.",
        "El fallo se notificó el treinta (30) de octubre de 2026.",
        "El fallo se notificó el treinta de octubre de 2026.",
        "El fallo se notificó el treinta de octubre del 2026.",
        "El fallo se notificó el treinta de octubre de dos mil veintiséis.",
        "El fallo se notificó el 30/10/26.",
    ],
)
def test_datos_ajenos_una_fecha_inventada_se_bloquea_con_el_dia_en_letras_y_el_anio_en_cifras(prosa):
    msgs = lint.datos_ajenos(prosa, _ing("El fallo se notificó el 3 de octubre de 2026."))
    assert len(msgs) == len(_bloquea(msgs)) == 1 and "30/10/2026" in msgs[0]


@pytest.mark.parametrize(
    "prosa,fecha",
    [
        ("El fallo se notificó el treinta y uno de diciembre de 2026.", "31/12/2026"),
        ("El fallo se notificó el primero de noviembre de 2026.", "01/11/2026"),
        ("El fallo se notificó el primero (1º) de noviembre de 2026.", "01/11/2026"),
    ],
)
def test_datos_ajenos_otras_fechas_inventadas_en_letras_se_bloquean(prosa, fecha):
    msgs = lint.datos_ajenos(prosa, _ing("El fallo se notificó el 3 de octubre de 2026."))
    assert len(_bloquea(msgs)) == 1 and fecha in msgs[0]


def test_datos_ajenos_la_fecha_legitima_con_el_dia_en_letras_no_bloquea():
    ing = _ing("El fallo se notificó el 3 de octubre de 2026.")
    assert lint.datos_ajenos("El fallo se notificó el tres de octubre de 2026.", ing) == []
    assert lint.datos_ajenos("El fallo se notificó el tres (3) de octubre de dos mil veintiséis.", ing) == []


def test_datos_ajenos_una_fecha_imposible_en_letras_se_reporta_como_invalida():
    msgs = lint.datos_ajenos("Se notificó el treinta de febrero de 2026.", _ing("Sin fechas."))
    assert len(msgs) == 1 and "no es una fecha válida" in msgs[0]


NORMAS_CON_FECHA = [
    "Conforme al Decreto 2591 del 19 de noviembre de 1991, la acción es preferente.",
    "La Resolución 2481 del 24 de diciembre de 2020 del Ministerio actualizó el plan de beneficios.",
    "La Constitución de 1991 y la Ley 1437 del 18 de enero de 2011 (CPACA).",
    "El Decreto Ley 2591 del 19 de noviembre de 1991 regula la acción de tutela.",
    "Según la Circular Externa 003 de 5 de octubre de 2026 de la Superintendencia.",
]


@pytest.mark.parametrize("prosa", NORMAS_CON_FECHA)
def test_datos_ajenos_la_fecha_de_una_norma_no_es_un_dato_del_caso(prosa):
    assert lint.datos_ajenos(prosa, _ing("La EPS niega el servicio.")) == []


def test_datos_ajenos_la_fecha_del_caso_junto_a_una_norma_sigue_comprobandose():
    prosa = "Conforme al Decreto 2591 del 19 de noviembre de 1991, el fallo se profirió el 15 de marzo de 2026."
    msgs = lint.datos_ajenos(prosa, _ing("La EPS niega el servicio."))
    assert len(msgs) == len(_bloquea(msgs)) == 1 and "15/03/2026" in msgs[0] and "1991" not in msgs[0]
    assert lint.datos_ajenos(prosa, _ing("Se profirió el 15 de marzo de 2026.")) == []


def test_datos_ajenos_si_el_expediente_cita_la_misma_norma_su_fecha_se_comprueba():
    ing = _ing("La EPS negó con la Resolución 0452 del 5 de octubre de 2026.")
    assert lint.datos_ajenos("La Resolución 452 del 5 de octubre de 2026 negó el servicio.", ing) == []
    msgs = lint.datos_ajenos("La Resolución 0452 del 6 de octubre de 2026 negó el servicio.", ing)
    assert len(_bloquea(msgs)) == 1 and "06/10/2026" in msgs[0]
    assert lint.datos_ajenos("La Resolución 2481 del 24 de diciembre de 2020 actualizó el plan.", ing) == []


@pytest.mark.parametrize(
    "fuente",
    [
        "La EPS negó con la Resolución 0452 del 05/10/2026.",
        "La EPS negó con la Resolución No. 0452 de 05-10-2026.",
        "La EPS negó con la Resolución 0452 de octubre 5 de 2026.",
        "La EPS negó con la Resolución 0452 del cinco (5) de octubre de dos mil veintiséis (2026).",
        "La EPS negó con la Resolución 0452.",
        "La EPS negó con la Resolución 0452 de 2026.",
    ],
)
def test_datos_ajenos_la_fecha_alterada_de_un_acto_del_caso_bloquea_sea_cual_sea_el_formato_de_la_fuente(fuente):
    msgs = lint.datos_ajenos("La Resolución 0452 del 6 de octubre de 2026 negó el servicio.", _ing(fuente))
    assert len(_bloquea(msgs)) == 1 and "06/10/2026" in msgs[0]


@pytest.mark.parametrize(
    "fuente",
    [
        "La EPS negó con la Resolución 0452 del 05/10/2026.",
        "La EPS negó con la Resolución No. 0452 de 05-10-2026.",
        "La EPS negó con la Resolución 0452 de octubre 5 de 2026.",
    ],
)
def test_datos_ajenos_la_fecha_exacta_de_un_acto_del_caso_pasa_sea_cual_sea_el_formato_de_la_fuente(fuente):
    assert lint.datos_ajenos("La Resolución 452 del 5 de octubre de 2026 negó el servicio.", _ing(fuente)) == []


@pytest.mark.parametrize(
    "fuente",
    [
        "Se invoca el Decreto 2591 de 1991 y el artículo 86.",
        "Se invoca el Decreto 2591 y la Ley 1437.",
        "Se invoca la Ley 100 de 1993 y el Decreto 2591 de 1991.",
    ],
)
def test_datos_ajenos_la_fecha_de_una_ley_o_decreto_que_el_expediente_cita_sin_fecha_completa_no_bloquea(fuente):
    prosa = "Conforme al Decreto 2591 del 19 de noviembre de 1991 y a la Ley 100 del 23 de diciembre de 1993, la acción es preferente."
    assert lint.datos_ajenos(prosa, _ing(fuente)) == []


def test_datos_ajenos_la_fecha_de_una_ley_o_decreto_que_el_expediente_si_fecha_se_sigue_comprobando():
    ing = _ing("Se invoca el Decreto 2591 del 19 de noviembre de 1991.")
    assert lint.datos_ajenos("Conforme al Decreto 2591 del 19 de noviembre de 1991, la acción es preferente.", ing) == []
    msgs = lint.datos_ajenos("Conforme al Decreto 2591 del 18 de noviembre de 1991, la acción es preferente.", ing)
    assert len(_bloquea(msgs)) == 1 and "18/11/1991" in msgs[0]


@pytest.mark.parametrize(
    "fuente,prosa",
    [
        ("Su ingreso es de $1'800.000 mensuales.", "Su ingreso es de $1.800.000 mensuales."),
        ("Su ingreso es de $1’800.000 mensuales.", "Su ingreso es de $1.800.000 mensuales."),
        ("Su ingreso es de $1.800.000 mensuales.", "Su ingreso es de $1'800.000 mensuales."),
        ("Su ingreso es de $1.800.000 mensuales.", "Su ingreso es de $1800000 mensuales."),
        ("Su cédula es 1'020.304.050.", "identificada con cédula de ciudadanía 1.020.304.050"),
        ("Su cédula es 1.020.304.050.", "identificada con cédula de ciudadanía 1'020.304.050"),
    ],
)
def test_datos_ajenos_el_apostrofo_de_millones_es_la_misma_cifra(fuente, prosa):
    assert lint.datos_ajenos(prosa, _ing(fuente)) == []


def test_datos_ajenos_el_apostrofo_no_oculta_una_cifra_distinta():
    msgs = lint.datos_ajenos("Su ingreso es de $1'900.000.", _ing("Su ingreso es de $1'800.000 mensuales."))
    assert len(_bloquea(msgs)) == 1 and "$1.900.000" in msgs[0]


@pytest.mark.parametrize(
    "prosa",
    [
        "Según la Resolución 000229 de 2020 del Ministerio de Salud, el servicio está cubierto.",
        "Según la Resolución No. 000229 de 2020, el servicio está cubierto.",
        "Según la Circular Externa 000008 del 3 de marzo de 2020, el servicio está cubierto.",
    ],
)
def test_datos_ajenos_el_numero_de_una_norma_no_es_un_identificador(prosa):
    assert lint.datos_ajenos(prosa, _ing("La EPS niega el servicio.")) == []


@pytest.mark.parametrize(
    "prosa",
    [
        "La accionante, con cédula 000229, pide el servicio.",
        "Según la Resolución 000229 del Ministerio de Salud, el servicio está cubierto.",
        "El accionante se identifica con 1020304050 y la Resolución 2481 de 2020 aplica.",
    ],
)
def test_datos_ajenos_un_numero_largo_que_no_es_el_de_una_norma_con_su_anio_sigue_bloqueando(prosa):
    msgs = lint.datos_ajenos(prosa, _ing("La EPS niega el servicio."))
    assert len(msgs) == len(_bloquea(msgs)) == 1 and "cédula, NIT u otro identificador" in msgs[0]


@pytest.mark.parametrize(
    "prosa,cifra",
    [
        ("Su ingreso neto es de $1.100.000.", "$1.100.000"),
        ("Su ingreso neto es de 1'100.000 pesos.", "$1.100.000"),
        ("Equivale a $1.750.905 al mes.", "$1.750.905"),
        ("Debe cuarenta y siete millones de pesos.", "$47.000.000"),
    ],
)
def test_datos_ajenos_un_monto_ausente_se_nombra_como_cifra_y_no_como_cedula(prosa, cifra):
    msgs = lint.datos_ajenos(prosa, _ing("Recibe una pensión de $1.800.000 y paga arriendo de $700.000."))
    assert len(msgs) == len(_bloquea(msgs)) == 1
    assert f"La cifra {cifra}" in msgs[0] and "cédula" not in msgs[0] and "sin recalcularlas" in msgs[0]


def test_datos_ajenos_un_identificador_ausente_sigue_hablando_de_cedulas():
    msgs = lint.datos_ajenos("Con cédula 9876543 del accionante.", _ing("Sin datos."))
    assert len(msgs) == 1 and "El número 9876543 (cédula, NIT u otro identificador" in msgs[0]


def _cons(procedibilidad: str, *textos: str) -> ConsideracionesLLM:
    bloques = [BloqueLLM(titulo="Subsidiariedad", texto=t, reparo_ids=["R1"]) for t in textos]
    return ConsideracionesLLM(procedibilidad=procedibilidad, bloques=bloques, citas=[])


INSTITUCIONES_EN_ABSTRACTO = [
    ("vinculadas", "Superintendencia Nacional de Salud", "Cuando el ordenamiento prevé ante la Superintendencia Nacional de Salud un mecanismo jurisdiccional, la tutela solo procede si ese medio carece de idoneidad (artículo 41 de la Ley 1122 de 2007)."),
    ("accionadas", "Fiscalía General de la Nación", "Frente a actuaciones de la Fiscalía General de la Nación dentro de un proceso penal, la tutela es excepcional por existir recursos ordinarios."),
    ("vinculadas", "Corte Suprema de Justicia", "La Corte Suprema de Justicia, como máximo órgano de la jurisdicción ordinaria, fija el alcance de los recursos extraordinarios."),
    ("vinculadas", "Defensoría del Pueblo", "La Defensoría del Pueblo puede interponer la acción de tutela en nombre de cualquier persona que lo solicite."),
    ("vinculadas", "Procuraduría General de la Nación", "La Procuraduría General de la Nación ejerce el control disciplinario."),
    ("accionadas", "Registraduría Nacional del Estado Civil", "La Registraduría Nacional del Estado Civil es la autoridad competente para la expedición de documentos de identidad."),
    ("accionadas", "Ministerio de Salud y Protección Social", "Al Ministerio de Salud y Protección Social le corresponde definir los servicios cubiertos con cargo a la UPC."),
    ("accionadas", "Instituto Nacional Penitenciario y Carcelario", "El Instituto Nacional Penitenciario y Carcelario debe garantizar condiciones dignas de reclusión."),
]


@pytest.mark.parametrize("campo,nombre,texto", INSTITUCIONES_EN_ABSTRACTO)
def test_guardia_p3_una_institucion_nacional_puede_nombrarse_en_abstracto(campo, nombre, texto):
    md = Metadatos(accionante="Marta Inés Quintero Bedoya", **{campo: [nombre]})
    assert lint.guardia_p3(_cons(texto), md) == []


@pytest.mark.parametrize(
    "campo,nombre,texto",
    [
        ("accionadas", "Fiscalía General de la Nación", "En el presente caso, la Fiscalía General de la Nación vulneró el debido proceso."),
        ("accionadas", "Fiscalía General de la Nación", "La accionada Fiscalía General de la Nación omitió responder la petición."),
        ("vinculadas", "Superintendencia Nacional de Salud", "La Superintendencia Nacional de Salud, vinculada al trámite, no contestó."),
        ("vinculadas", "Superintendencia Nacional de Salud", "El expediente muestra que la Superintendencia Nacional de Salud guardó silencio."),
        ("accionadas", "Ministerio de Salud y Protección Social", "La entidad accionada, Ministerio de Salud y Protección Social, negó el medicamento."),
    ],
)
def test_guardia_p3_la_identificacion_de_la_parte_concreta_sigue_bloqueando(campo, nombre, texto):
    md = Metadatos(accionante="Marta Inés Quintero Bedoya", **{campo: [nombre]})
    msgs = lint.guardia_p3(_cons(texto), md)
    assert len(msgs) == len(_bloquea(msgs)) == 1 and nombre in msgs[0] and texto[:30] in msgs[0]


def test_guardia_p3_una_institucion_en_abstracto_no_oculta_la_misma_en_otra_oracion_como_parte():
    texto = "La Defensoría del Pueblo puede interponer tutelas. Aquí la Defensoría del Pueblo, accionada, no respondió."
    md = Metadatos(accionante="Marta Inés Quintero Bedoya", accionadas=["Defensoría del Pueblo"])
    msgs = lint.guardia_p3(_cons(texto), md)
    assert len(_bloquea(msgs)) == 1 and "accionada, no respondió" in msgs[0]


@pytest.mark.parametrize(
    "campo,nombre,texto",
    [
        ("accionadas", "Secretaría de Salud", "Las entidades territoriales, a través de la Secretaría de Salud departamental o distrital, prestan los servicios."),
        ("vinculadas", "Secretaría Seccional de Salud de Antioquia", "La Secretaría Seccional de Salud de Antioquia presta servicios no incluidos."),
        ("accionadas", "Hospital Mental de Antioquia", "El Hospital Mental de Antioquia atiende a pacientes psiquiátricos."),
        ("accionadas", "Nueva EPS S.A.", "La Nueva EPS debe autorizar el procedimiento."),
        ("accionadas", "Mi Ministerio Privado S.A.S.", "Mi Ministerio Privado presta servicios."),
    ],
)
def test_guardia_p3_las_entidades_que_no_son_nacionales_ni_constitucionales_siguen_bloqueando(campo, nombre, texto):
    md = Metadatos(accionante="Marta Inés Quintero Bedoya", **{campo: [nombre]})
    msgs = lint.guardia_p3(_cons(texto), md)
    assert len(msgs) == len(_bloquea(msgs)) == 1


@pytest.mark.parametrize(
    "texto",
    [
        "La Defensoría del Pueblo protege los derechos fundamentales, pero la accionada Defensoría del Pueblo no respondió la petición.",
        "La Defensoría del Pueblo, en general, vela por los derechos; la Defensoría del Pueblo vinculada no contestó.",
        "La Defensoría del Pueblo protege los derechos, y aquí la Defensoría del Pueblo, que es la accionada, no respondió.",
    ],
)
def test_guardia_p3_una_mencion_abstracta_no_oculta_otra_de_la_misma_oracion_que_identifica_a_la_parte(texto):
    md = Metadatos(accionante="Marta Inés Quintero Bedoya", accionadas=["Defensoría del Pueblo"])
    msgs = lint.guardia_p3(_cons(texto), md)
    assert len(msgs) == len(_bloquea(msgs)) == 1 and "Defensoría del Pueblo" in msgs[0]


def test_guardia_p3_dos_menciones_abstractas_en_la_misma_oracion_siguen_sin_bloquear():
    md = Metadatos(accionante="Marta Inés Quintero Bedoya", accionadas=["Defensoría del Pueblo"])
    texto = "La Defensoría del Pueblo protege los derechos, y la Defensoría del Pueblo puede interponer tutelas por cualquier persona."
    assert lint.guardia_p3(_cons(texto), md) == []


def test_guardia_p3_una_persona_natural_siempre_bloquea():
    md = Metadatos(accionante="Marta Inés Quintero Bedoya", vinculadas=["Defensoría del Pueblo"])
    msgs = lint.guardia_p3(_cons("La Defensoría del Pueblo y Marta Inés Quintero Bedoya intervienen."), md)
    assert len(_bloquea(msgs)) == 1 and "al accionante «Marta Inés Quintero Bedoya»" in msgs[0]


@pytest.mark.parametrize(
    "nombre,texto",
    [
        ("Salud y Vida EPS", "A la Salud y Vida EPS le corresponde autorizar el servicio."),
        ("Salud y Vida EPS", "A la salud vida eps le corresponde autorizar el servicio."),
        ("Fundación Hospital y Clínica del Norte", "La Fundación Hospital y Clínica del Norte atiende urgencias."),
        ("Cooperativa de Trabajo y Servicios S.A.S.", "La Cooperativa de Trabajo y Servicios no pagó."),
        ("Juan C. Pérez", "El señor Juan C. Pérez compareció."),
        ("Juan C. Pérez", "El señor Juan Pérez compareció."),
        ("Juan Pérez", "El señor JUAN PÉREZ compareció."),
    ],
)
def test_guardia_p3_el_nombre_de_una_parte_con_y_o_con_iniciales_se_detecta_aunque_el_texto_lo_repita(nombre, texto):
    md = Metadatos(accionadas=[nombre])
    msgs = lint.guardia_p3(_cons(texto), md)
    assert len(msgs) == len(_bloquea(msgs)) == 1 and f"«{nombre}»" in msgs[0]


@pytest.mark.parametrize(
    "nombre,texto",
    [
        ("Salud y Vida EPS", "La salud y la vida son derechos fundamentales."),
        ("Salud Total", "Se protege la salud y total la vida."),
        ("Juan C. Pérez", "El señor Juan Carlos Pérez compareció."),
        ("Cooperativa de Trabajo y Servicios S.A.S.", "La cooperativa de trabajo asociado presta servicios."),
    ],
)
def test_guardia_p3_no_confunde_palabras_sueltas_con_el_nombre_de_una_parte(nombre, texto):
    md = Metadatos(accionadas=[nombre])
    assert lint.guardia_p3(_cons(texto), md) == []


def _caso(*parrafos: str) -> CasoConcretoLLM:
    return CasoConcretoLLM(
        problema_juridico="Corresponde determinar si procede.",
        parrafos=[ParrafoLLM(reparo_ids=["R1"], texto=p) for p in parrafos],
        conclusion="Se revocará.",
    )


CITA_T200 = CitaVerificada(
    id="c1", sentencia_original="T-200 de 2022", sentencia_norm="T-200/22", tipo="T", numero=200, anio=2022,
    texto_citado="La acción de tutela es residual.", estado="ok",
)


@pytest.mark.parametrize(
    "frase",
    [
        "El radicado interno de la EPS es T-2026-00123.",
        "El radicado interno de la EPS es T-2026-0123.",
        "El radicado T-2026-123456 corresponde a otro proceso.",
        "Según el expediente T-1234567 de la Corte.",
        "Consta el código XT-400 y el registro A-C-500.",
    ],
)
def test_subconjunto_citas_un_radicado_o_codigo_mas_largo_no_es_una_sentencia(frase):
    assert lint.subconjunto_citas(_caso(frase + " Así lo explicó la [[CITA:c1]]."), [CITA_T200]) == []


@pytest.mark.parametrize(
    "frase,clave",
    [
        ("Según la T-300 el asunto es claro.", "T-300"),
        ("Según la sentencia SU-082 el asunto es claro.", "SU-082"),
        ("Según la C-349 y el expediente, la regla aplica.", "C-349"),
        ("Se cita la T-2026.", "T-2026"),
    ],
)
def test_subconjunto_citas_una_sentencia_sin_anio_sigue_bloqueando(frase, clave):
    msgs = lint.subconjunto_citas(_caso(frase + " Así lo explicó la [[CITA:c1]]."), [CITA_T200])
    assert len(msgs) == len(_bloquea(msgs)) == 1 and f"{clave.split('-')[0]}-{int(clave.split('-')[1]):03d}" in msgs[0]


@pytest.mark.parametrize(
    "frase",
    [
        "Según la sentencia C-349 la regla es clara.",
        "Según la C-349 la regla es clara.",
        "La Corte Constitucional, en la C-349, fijó la regla.",
        "El diagnóstico es C-349, y según la C-349 la regla es clara.",
    ],
)
def test_subconjunto_citas_un_codigo_del_expediente_no_excusa_una_sentencia_presentada_como_tal(frase):
    ing = _ing("Diagnóstico C-349 (tumor maligno de bronquio o pulmón).")
    msgs = lint.subconjunto_citas(_caso(frase + " Así lo explicó la [[CITA:c1]]."), [CITA_T200], ing)
    assert len(msgs) == len(_bloquea(msgs)) == 1 and "C-349" in msgs[0]


@pytest.mark.parametrize(
    "frase", ["El diagnóstico registrado es C-349.", "El código C-349 consta en la historia clínica.", "Se registró el C-349 (tumor maligno)."]
)
def test_subconjunto_citas_un_codigo_del_expediente_mencionado_como_codigo_sigue_sin_bloquear(frase):
    ing = _ing("Diagnóstico C-349 (tumor maligno de bronquio o pulmón).")
    assert lint.subconjunto_citas(_caso(frase + " Así lo explicó la [[CITA:c1]]."), [CITA_T200], ing) == []


@pytest.mark.parametrize("frase", ["La T-123 de 1980 fija la regla.", "La sentencia T-300 de 1234 fija la regla.", "La T-2026-1234 fija la regla."])
def test_subconjunto_citas_una_sentencia_con_un_anio_raro_pero_de_cuatro_cifras_sigue_bloqueando(frase):
    msgs = lint.subconjunto_citas(_caso(frase + " Así lo explicó la [[CITA:c1]]."), [CITA_T200])
    assert len(msgs) == len(_bloquea(msgs)) == 1


def test_sentencias_en_texto_un_anio_con_ceros_a_la_izquierda_es_un_codigo_y_no_una_sentencia():
    assert citas.sentencias_en_texto("El radicado T-2026-0123 y la sentencia T-200 de 2022.") == {"T-200/22"}
    assert citas.sentencias_en_texto("Ver T-2026/23 y C-001/92.") == {"T-2026/23", "C-001/92"}


def test_subconjunto_citas_un_codigo_que_consta_en_el_expediente_no_es_una_sentencia_sin_anio():
    caso = _caso(
        "El diagnóstico registrado es C-349 (tumor maligno). El formulario SU-1234 no fue diligenciado. "
        "Así lo explicó la [[CITA:c1]]."
    )
    assert len(_bloquea(lint.subconjunto_citas(caso, [CITA_T200]))) == 2
    ing = _ing("Diagnóstico: C-349. Formulario SU-1234 de la Superintendencia.")
    assert lint.subconjunto_citas(caso, [CITA_T200], ing) == []


def test_subconjunto_citas_una_sentencia_que_el_expediente_menciona_como_sentencia_sigue_bloqueando():
    caso = _caso("Según la T-760 el derecho a la salud es fundamental. Así lo explicó la [[CITA:c1]].")
    ing = _ing("El accionante invoca la sentencia T-760 de la Corte Constitucional y la Corte Constitucional, sentencias C-123 y T-300.")
    ing_sin_anio = _ing("El accionante invoca la sentencia T-760 sin precisar el año.")
    for expediente in (ing, ing_sin_anio):
        msgs = lint.subconjunto_citas(caso, [CITA_T200], expediente)
        assert len(msgs) == len(_bloquea(msgs)) == 1 and "T-760" in msgs[0]


CUERPO = "La accionante acudió a la tutela porque la EPS no pagó las incapacidades causadas entre el 15 de junio y el 12 de septiembre de 2026."


@pytest.mark.parametrize(
    "texto",
    [
        "ANTECEDENTES\n\n" + CUERPO,
        "II. ANTECEDENTES DEL CASO\n\n" + CUERPO,
        "Primer párrafo.\n\nIII. La sentencia impugnada\n\n" + CUERPO,
        "LA SENTENCIA IMPUGNADA\nEl juez de primera instancia negó el amparo y expuso las razones de su decisión.",
        "*Antecedentes*\n\n" + CUERPO,
        "Texto con *énfasis* en medio.",
        "El juez de primera instancia *negó* el amparo.",
        "Texto con _énfasis_ en medio.",
        "El juez _negó_.",
        "> " + CUERPO,
        "---\n" + CUERPO,
        "***\n" + CUERPO,
        "| Hecho | Fecha |\n|---|---|\n| Negativa | 15 de junio |",
        "**Antecedentes**\n\n" + CUERPO,
        "Hechos relevantes: " + CUERPO,
        "Antecedentes: " + CUERPO,
    ],
)
def test_lint_prosa_bloquea_titulos_en_texto_plano_y_marcas_de_markdown(texto):
    msgs = lint.lint_prosa(texto, "antecedentes")
    assert msgs and _bloquea(msgs) and all("antecedentes" in m for m in msgs)


def test_lint_prosa_un_titulo_corto_en_minusculas_solo_alerta():
    msgs = lint.lint_prosa("Sobre la inmediatez\n\n" + CUERPO, "antecedentes")
    assert len(msgs) == len(_alerta(msgs)) == 1 and "línea" in msgs[0] and "1" in msgs[0]


@pytest.mark.parametrize(
    "texto",
    [
        CUERPO,
        CUERPO + "\n\n" + CUERPO,
        "El valor es 3 * 4 * 5 en la tabla.",
        "Consta en Auto_admisorio_2026.pdf y en juan_perez@example.org.",
        "Consta en el campo_x_y del formulario.",
        "Firma: ________________",
        "(*) Nota al pie del documento original.",
        "Primer párrafo.\n\nSe resuelve lo siguiente:\n\nSegundo párrafo.",
        "Primer párrafo.\n\nPRIMERO.\n\nSegundo párrafo.",
        "La accionante acudió a la tutela\nporque la EPS no pagó las incapacidades causadas en el año.",
        "Primer párrafo completo y con punto final.\n\nEl texto termina con una línea corta sin punto",
        "Marcador [[CITA:c_1]] y [[IMAGEN 2a-001 3 pie_de_foto]] en medio del texto.",
        "Primer reparo: la entidad alega que no se probó la vulneración.",
        "La suma de 5 > 3 y de 2 < 4 no se explica.\n\nOtro párrafo con la fecha 5 de octubre de 2026.",
    ],
)
def test_lint_prosa_no_bloquea_prosa_corrida_con_asteriscos_o_guiones_bajos_propios_del_texto(texto):
    assert lint.lint_prosa(texto, "antecedentes") == []


def test_lint_prosa_los_asteriscos_de_una_vineta_no_son_enfasis():
    msgs = lint.lint_prosa("Intro.\n* uno\n* dos\nCierre.", "caso concreto")
    assert len(msgs) == len(_alerta(msgs)) == 1 and "viñetas" in msgs[0]


def _contestacion(entidad: str, silencio: bool, texto: str) -> Contestacion:
    return Contestacion(entidad=entidad, silencio=silencio, texto=texto)


SILENCIO = (
    "{}, debidamente notificada del auto admisorio mediante correo electrónico, guardó absoluto silencio dentro del "
    "término concedido para pronunciarse sobre los hechos y pretensiones de la acción."
)
ENTIDADES = ["La Secretaría Seccional de Salud de Antioquia", "El Hospital Mental de Antioquia", "La Superintendencia Nacional de Salud"]


def _apertura(contestaciones: list[Contestacion], antecedentes: str = "") -> AperturaLLM:
    return AperturaLLM(
        metadatos=MetadatosLLM(), cronologia=[], antecedentes_hechos=antecedentes, contestaciones=contestaciones,
        sentencia_impugnada="", impugnacion="", reparos=[Reparo(id="R1", sintesis="s", doc_id="1a-001", cita_literal="x")],
    )


def test_duplicados_apertura_las_entidades_en_silencio_no_se_comparan_entre_si():
    ap = _apertura([_contestacion(e, True, SILENCIO.format(e)) for e in ENTIDADES])
    assert lint.duplicados_apertura(ap, 0.5) == []


def test_duplicados_apertura_dos_contestaciones_casi_identicas_que_no_son_silencio_se_nombran():
    ap = _apertura([_contestacion(e, False, SILENCIO.format(e)) for e in ENTIDADES[:2]])
    msgs = lint.duplicados_apertura(ap, 0.5)
    assert len(msgs) == len(_alerta(msgs)) == 1
    assert (
        "La contestación de La Secretaría Seccional de Salud de Antioquia y la contestación de El Hospital Mental de "
        "Antioquia son casi idénticos" in msgs[0]
    )


def test_duplicados_apertura_un_solo_aviso_por_conjunto_y_no_uno_por_pareja():
    ap = _apertura([_contestacion(e, False, SILENCIO.format(e)) for e in ENTIDADES])
    msgs = lint.duplicados_apertura(ap, 0.5)
    assert len(msgs) == 1 and "párrafo" not in msgs[0]
    for e in ENTIDADES:
        assert f"contestación de {e}" in msgs[0]
    assert "similitud entre 77% y 83%" in msgs[0]


def test_duplicados_apertura_una_contestacion_en_silencio_copiada_de_otra_seccion_si_se_avisa():
    ap = _apertura([_contestacion(ENTIDADES[0], True, SILENCIO.format(ENTIDADES[0]))], antecedentes=SILENCIO.format("La EPS"))
    msgs = lint.duplicados_apertura(ap, 0.5)
    assert len(msgs) == 1 and msgs[0].startswith("ALERTA: Los antecedentes y la contestación de La Secretaría Seccional")


def test_duplicados_apertura_ubica_el_parrafo_dentro_de_una_seccion_larga():
    unico = "Primer hecho distinto: la accionante fue diagnosticada con una enfermedad huérfana que exige tratamiento continuo y especializado."
    ap = _apertura([], antecedentes=f"{unico}\n\n{SILENCIO.format('La EPS')}\n\n{SILENCIO.format('La IPS')}")
    msgs = lint.duplicados_apertura(ap, 0.5)
    assert len(msgs) == 1 and "El párrafo 2 de los antecedentes y el párrafo 3 de los antecedentes son casi idénticos" in msgs[0]


def test_duplicados_consideraciones_nombra_la_procedibilidad_y_los_bloques():
    cons = _cons(
        SILENCIO.format("La EPS"),
        SILENCIO.format("La IPS"),
        "Texto doctrinal distinto sobre la subsidiariedad de la acción de tutela frente a otros medios de defensa.",
    )
    msgs = lint.duplicados_consideraciones(cons, 0.5)
    assert len(msgs) == 1 and msgs[0].startswith("ALERTA: La procedibilidad y el bloque 1 son casi idénticos")


def test_duplicados_agrupa_tres_textos_iguales_en_un_aviso_sin_etiquetas():
    base = SILENCIO.format("La EPS")
    msgs = lint.duplicados([base, base, "Otro texto muy distinto sobre un asunto diferente del que no se habla aquí.", base], 0.5)
    assert len(msgs) == 1 and msgs[0].startswith("ALERTA: Los párrafos 1, 2 y 4 son casi idénticos (similitud entre 100% y 100%)")


def test_duplicados_los_grupos_solo_excluyen_las_parejas_del_mismo_grupo():
    base = SILENCIO.format("La EPS")
    textos = [base, base, base]
    assert lint.duplicados(textos, 0.5, grupos=["s", "s", "s"]) == []
    msgs = lint.duplicados(textos, 0.5, grupos=["s", "s", None])
    assert len(msgs) == 1 and "1, 2 y 3" in msgs[0]
    assert len(lint.duplicados(textos[:2], 0.5, grupos=[None, None])) == 1


def test_duplicados_con_etiquetas_conserva_las_mayusculas_de_los_nombres():
    base = SILENCIO.format("La EPS")
    msgs = lint.duplicados([base, base], 0.5, etiquetas=["la contestación de Nueva EPS S.A.", "la de Sura"])
    assert msgs == ["ALERTA: La contestación de Nueva EPS S.A. y la de Sura son casi idénticos (similitud 100%)."]


FUENTE_ANCLA = (
    "Esta hipótesis se presenta, cuando el juez constata (i) que la pretensión de la acción fue cumplida "
    "y (ii) que esta satisfacción surgió voluntariamente por parte de la accionada."
)


def test_anclas_literales_una_diferencia_junto_a_un_inciso_dice_la_cobertura_real():
    ing = Ingesta(documentos=[_ing(FUENTE_ANCLA).documentos[0]], metadatos=Metadatos(fechas=Fechas()))
    cita = FUENTE_ANCLA.replace("cumplida", "satisfecha")
    msgs = lint.anclas_literales(
        AperturaLLM(
            metadatos=MetadatosLLM(), cronologia=[], antecedentes_hechos="", contestaciones=[], sentencia_impugnada="",
            impugnacion="", reparos=[Reparo(id="R1", sintesis="s", doc_id="1a-001", cita_literal=cita)],
        ),
        ing,
    )
    assert len(msgs) == len(_bloquea(msgs)) == 1
    assert "cobertura 75%" in msgs[0] and "cobertura 0%" not in msgs[0]


def test_anclas_literales_un_inciso_inventado_en_una_cita_casi_literal_explica_el_rechazo():
    fuente = (
        "La subsidiariedad de la acción de tutela exige que el afectado agote los mecanismos ordinarios de defensa "
        "antes de acudir al juez constitucional, salvo que estos no resulten idóneos ni eficaces para evitar la "
        "consumación de un perjuicio irremediable sobre sus derechos fundamentales."
    )
    cita = fuente.replace("exige que el afectado", "exige que el afectado (ii)")
    ing = _ing(fuente)
    msgs = lint.anclas_literales(
        AperturaLLM(
            metadatos=MetadatosLLM(), cronologia=[], antecedentes_hechos="", contestaciones=[], sentencia_impugnada="",
            impugnacion="", reparos=[Reparo(id="R1", sintesis="s", doc_id="1a-001", cita_literal=cita)],
        ),
        ing,
    )
    assert len(msgs) == len(_bloquea(msgs)) == 1
    assert "coincide en un" in msgs[0] and "El paréntesis «(ii)» no aparece en ese punto de la fuente." in msgs[0]
