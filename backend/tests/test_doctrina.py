"""Consideraciones (V) neutrales y citas con la jerarquía del despacho (#249, #254).

Todos los casos son sintéticos (partes, entidades y radicados inventados) y los textos del modelo están escritos a mano: el
proveedor fake no puede juzgar la calidad de una redacción, así que aquí se prueba lo que el código sí puede comprobar."""

from __future__ import annotations

import pytest

from tutela2 import defensas, lint
from tutela2.models import (
    AperturaLLM,
    BloqueLLM,
    CasoConcretoLLM,
    CitaVerificada,
    ConsideracionesLLM,
    Contestacion,
    Decision,
    DisposicionReparo,
    MetadatosLLM,
    Metadatos,
    ParrafoLLM,
    Reparo,
)

REPAROS = [
    Reparo(id="R1", sintesis="La accionada no es el canal oficial", doc_id="d", cita_literal="x"),
    Reparo(id="R2", sintesis="La negativa carece de motivación", doc_id="d", cita_literal="x"),
    Reparo(id="R3", sintesis="Faltó la queja previa ante la vigilancia", doc_id="d", cita_literal="x"),
]

EQUILIBRADA = (
    "El derecho de petición se satisface cuando la autoridad o el particular que presta un servicio público emite una respuesta de "
    "fondo, clara, precisa y congruente con lo solicitado. Sin embargo, la respuesta solo es exigible desde que la solicitud llega "
    "efectivamente al sujeto llamado a resolverla, y corresponde a quien afirma haberla enviado acreditar el medio y la fecha del "
    "envío. Por su parte, quien recibe la solicitud no puede ampararse en formalismos para dejarla sin respuesta, salvo que la ley "
    "haya previsto un canal exclusivo y lo haya dado a conocer. Cuando se discute la recepción, el juez verifica el canal "
    "utilizado, la identidad del destinatario y los soportes de entrega."
)
UNILATERAL = (
    "Quien dispone de un canal digital de atención al público responde por la solicitud que por allí se le dirige. La entidad que "
    "recibe una petición está obligada a darle trámite y a resolverla de fondo dentro del término legal. Las exigencias "
    "adicionales que la entidad imponga al ciudadano para dar trámite a su solicitud vulneran el derecho de petición. El "
    "ciudadano que envía su solicitud por un medio habilitado cumple con la carga que le corresponde y la autoridad debe "
    "contestarla. En todos los casos corresponde a la entidad demostrar que no recibió la solicitud, pues es quien controla sus "
    "canales de recepción."
)


def cons(*bloques: tuple[str, str, list[str]], procedibilidad: str = "El requisito de inmediatez exige un plazo razonable.") -> ConsideracionesLLM:
    return ConsideracionesLLM(
        procedibilidad=procedibilidad,
        bloques=[BloqueLLM(titulo=t, texto=x, reparo_ids=r) for t, x, r in bloques],
        citas=[],
    )


def cv(id_: str, tipo: str = "T", numero: int = 200, anio: int = 2022, estado: str = "ok", reparos: list[str] | None = None, **extra) -> CitaVerificada:
    return CitaVerificada(
        id=id_, sentencia_original=f"{tipo}-{numero} de {anio}", sentencia_norm=f"{tipo}-{numero:03d}/{anio % 100:02d}",
        tipo=tipo, numero=numero, anio=anio, texto_citado=f"Fragmento literal de {id_}.", reparo_ids=reparos or [], estado=estado, **extra,
    )


def decision(resultado: str = "CONFIRMAR", sustitutiva: str = "NEGAR", **disposiciones: str) -> Decision:
    return Decision(
        accion="decidir", resultado=resultado, sustitutiva=sustitutiva,
        por_reparo=[DisposicionReparo(reparo_id=r, disposicion=d) for r, d in disposiciones.items()],
    )


def alertas(msgs: list[str]) -> list[str]:
    assert all(m.startswith(("ALERTA: ", "BLOQUEA: ")) for m in msgs)
    return [m for m in msgs if m.startswith("ALERTA: ")]


def bloquea(msgs: list[str]) -> list[str]:
    return [m for m in msgs if m.startswith("BLOQUEA: ")]


# --- V neutral: lo inequívoco bloquea, lo demás avisa con la oración exacta --------------------------------------------------------


@pytest.mark.parametrize(
    "oracion",
    [
        "En el presente caso la solicitud no llegó al sujeto obligado.",
        "En el asunto sub examine la respuesta fue extemporánea.",
        "El caso bajo estudio exige verificar el canal de recepción.",
    ],
)
def test_una_referencia_inequivoca_al_caso_bloquea_y_cita_la_oracion(oracion):
    msgs = lint.neutralidad_doctrinal(cons(("Recepción", f"{EQUILIBRADA} {oracion}", ["R1"])))
    (bloqueo,) = bloquea(msgs)
    assert f"«{oracion}»" in bloqueo and "bloque 1 («Recepción»)" in bloqueo
    assert "no la aplique ni se refiera al caso" in bloqueo


def test_la_referencia_al_caso_dentro_de_una_oracion_con_cita_no_bloquea():
    texto = f"{EQUILIBRADA} En la [[CITA:c1]], la Corte resolvió un asunto que en el presente caso no se discute de la misma forma."
    assert bloquea(lint.neutralidad_doctrinal(cons(("Recepción", texto, ["R1"])))) == []


@pytest.mark.parametrize(
    ("oracion", "motivo"),
    [
        ("La accionada respondió que el canal utilizado no era el oficial.", "atribuye actuaciones o alegaciones a una parte"),
        ("El accionante allegó una captura de pantalla del envío.", "atribuye actuaciones o alegaciones a una parte"),
        ("Obra en el expediente la constancia de envío.", "da por probado o valora lo que consta en el expediente"),
        ("Se acreditó que la solicitud llegó al buzón institucional.", "da por probado o valora lo que consta en el expediente"),
        ("Quedó demostrado que la entidad no dio respuesta de fondo.", "da por probado o valora lo que consta en el expediente"),
        ("Al impugnante le asiste razón en cuanto al canal.", "anticipa el sentido de la decisión o da la razón a una parte"),
        ("Por ello el fallo debe revocarse.", "anticipa el sentido de la decisión o da la razón a una parte"),
    ],
)
def test_valorar_lo_ocurrido_o_tomar_partido_avisa_sin_bloquear_y_cita_la_oracion(oracion, motivo):
    msgs = lint.neutralidad_doctrinal(cons(("Recepción", f"{EQUILIBRADA} {oracion}", ["R1"])))
    assert bloquea(msgs) == []
    (aviso,) = alertas(msgs)
    assert f"«{oracion}»" in aviso and motivo in aviso
    assert "debe servir para decidir en cualquier sentido" in aviso


@pytest.mark.parametrize(
    "oracion",
    [
        "Cuando se acredite que la solicitud fue enviada por un canal habilitado, la entidad debe darle trámite.",
        "Cuando el accionante afirma que radicó la solicitud, le corresponde aportar el soporte del envío.",
        "El juez verifica si el accionante acude a la tutela después de un plazo razonable.",
        "La autoridad accionada debe responder de fondo, de manera clara y congruente con lo pedido.",
        "No cabe confirmar o revocar sin analizar cada requisito de procedibilidad.",
    ],
)
def test_doctrina_legitima_con_palabras_parecidas_no_avisa(oracion):
    assert lint.neutralidad_doctrinal(cons(("Recepción", f"{EQUILIBRADA} {oracion}", ["R1"]))) == []


def test_un_bloque_equilibrado_no_avisa_y_uno_de_una_sola_tesis_si():
    assert lint.neutralidad_doctrinal(cons(("Recepción", EQUILIBRADA, ["R1"]))) == []
    (aviso,) = alertas(lint.neutralidad_doctrinal(cons(("Recepción", UNILATERAL, ["R1"]))))
    assert "bloque 1 («Recepción»)" in aviso and "ninguna salvedad, excepción ni regla en sentido contrario" in aviso
    assert "solo la tesis de una parte" in aviso


def test_un_bloque_corto_o_la_procedibilidad_no_se_miden_por_contrapeso():
    corto = "La carencia actual de objeto se configura cuando desaparece la afectación. Debe verificarse su desaparición real."
    assert lint.neutralidad_doctrinal(cons(("Carencia", corto, ["R1"]), procedibilidad=UNILATERAL)) == []


def test_los_ejemplos_del_prompt_de_consideraciones_no_avisan():
    ejemplos = [
        "Respecto al principio de inmediatez, en la [[CITA:c1]], la Corte Constitucional reiteró que, aun cuando la acción de amparo no está sujeta a un término expreso de caducidad, la solicitud debe interponerse dentro de un plazo razonable y proporcionado a contar desde el momento en que acaeció la presunta vulneración o amenaza de la garantía fundamental, exigencia que procura garantizar que la tutela cumpla su propósito de remedio urgente.",
        "A su turno, el principio de subsidiariedad determina que la acción de tutela reviste un carácter residual y extraordinario, por lo que no está llamada a desplazar los medios ordinarios de defensa judicial ni a constituirse en un cauce paralelo o instancia adicional para reabrir debates sustanciales asignados por el legislador a la jurisdicción ordinaria.",
        "Únicamente de manera excepcional se habilita la procedencia del amparo existiendo mecanismos ordinarios cuando se demuestra que estos carecen de idoneidad o eficacia para neutralizar la afectación, o cuando la intervención del juez constitucional se requiere con el fin de evitar la ocurrencia de un perjuicio irremediable.",
        "La caracterización dogmática del perjuicio irremediable no se satisface con afirmaciones subjetivas o indeterminadas, sino que demanda la concurrencia estricta de cuatro subreglas operativas: que el daño sea inminente, que sea grave, que las medidas para evitarlo resulten urgentes y que la respuesta judicial sea impostergable e inaplazable.",
    ]
    assert lint.neutralidad_doctrinal(cons(("Perjuicio", ejemplos[3], []), procedibilidad="\n\n".join(ejemplos[:3]))) == []


# --- V frente a la decisión ------------------------------------------------------------------------------------------------------


def test_un_bloque_unilateral_sobre_un_reparo_desestimado_se_vuelve_a_avisar_tras_la_decision():
    c = cons(("Recepción", UNILATERAL, ["R1"]))
    (aviso,) = lint.consideraciones_vs_decision(c, decision(R1="DESESTIMA"))
    assert aviso.startswith("ALERTA: ") and "el reparo R1 (que el Despacho desestimó)" in aviso
    assert "puede leerse como respaldo de la tesis que el Despacho no acogió" in aviso


def test_el_mismo_bloque_no_avisa_si_la_decision_acoge_el_reparo_o_si_esta_equilibrado():
    assert lint.consideraciones_vs_decision(cons(("Recepción", UNILATERAL, ["R1"])), decision("REVOCAR", "AMPARAR", R1="ACOGE")) == []
    assert lint.consideraciones_vs_decision(cons(("Recepción", EQUILIBRADA, ["R1"])), decision(R1="DESESTIMA")) == []


def test_sin_disposicion_expresa_el_resultado_define_el_sentido_del_reparo():
    c = cons(("Recepción", UNILATERAL, ["R1"]))
    assert len(lint.consideraciones_vs_decision(c, decision("CONFIRMAR", "NEGAR"))) == 1
    assert lint.consideraciones_vs_decision(c, decision("MODIFICAR", "AMPARAR")) == []
    assert lint.consideraciones_vs_decision(c, decision("REVOCAR", "AMPARAR")) == []


def test_una_oracion_que_toma_partido_se_muestra_junto_al_reparo_decidido():
    texto = f"{EQUILIBRADA} Al impugnante le asiste razón en cuanto al canal."
    (aviso,) = lint.consideraciones_vs_decision(cons(("Recepción", texto, ["R2"])), decision("REVOCAR", "AMPARAR", R2="ACOGE"))
    assert "el reparo R2 (que el Despacho acogió)" in aviso and "«Al impugnante le asiste razón en cuanto al canal.»" in aviso
    assert "no contradicen el sentido de la decisión" in aviso


def test_v_que_anuncia_un_resultado_distinto_al_decidido_se_avisa():
    texto = f"{EQUILIBRADA} El Despacho revocará el fallo de primera instancia y amparará los derechos."
    msgs = lint.consideraciones_vs_decision(cons(("Recepción", texto, ["R1"])), decision("CONFIRMAR", "NEGAR", R1="DESESTIMA"))
    assert any("anuncia REVOCAR como el resultado, pero el juez decidió CONFIRMAR" in m for m in msgs)
    assert any("anuncia AMPARAR como la decisión sustitutiva, pero el juez decidió NEGAR" in m for m in msgs)
    assert all(m.startswith("ALERTA: ") for m in msgs)


def test_sin_decision_de_fondo_no_hay_contraste():
    assert lint.consideraciones_vs_decision(cons(("Recepción", UNILATERAL, ["R1"])), Decision(accion="rehacer_consideraciones")) == []


# --- citas de V: una por reparo y por bloque, con la jerarquía del despacho -----------------------------------------------------------


def test_reparos_sin_cita_se_avisan_juntos_con_la_regla_del_despacho():
    c = cons(("Recepción", "Regla sobre el canal. En la [[CITA:c1]], la Corte lo explicó.", ["R1"]), ("Motivación", "Regla sin cita.", ["R2", "R3"]))
    msgs = lint.cobertura_citas_consideraciones(c, [cv("c1", "SU", 12, 2020, reparos=["R1"])], REPAROS, 2026)
    sin_cita = next(m for m in msgs if "no cuentan con ninguna cita" in m)
    assert sin_cita.startswith("ALERTA: Jerarquía de citas: los reparos R2 y R3 ")
    assert "respondan exactamente a cada reparo" in sin_cita
    assert any("el bloque 2 («Motivación») no cita ninguna sentencia" in m for m in msgs)
    assert not any("antes que las T" in m or "anterior" in m for m in msgs)


def test_un_bloque_con_marcador_respalda_al_reparo_aunque_la_cita_no_lo_enumere():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1", "R2", "R3"]))
    assert lint.cobertura_citas_consideraciones(c, [cv("c1", "SU", 12, 2020)], REPAROS, 2026) == []


def test_el_reparo_que_solo_tiene_citas_que_no_se_pudieron_consultar_lo_dice():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1", "R2", "R3"]))
    sin_acceso = cv("c1", "SU", 12, 2020, estado="alerta", relatoria="inaccesible")
    (msg,) = lint.cobertura_citas_consideraciones(c, [sin_acceso], REPAROS, 2026)
    assert "los reparos R1, R2 y R3 solo cuentan con citas que no se pudieron consultar en la relatoría" in msg
    assert "barra de relevancia" not in msg and "espera su confirmación" not in msg


def bajo_la_barra(id_: str, numero: int = 12, **extra) -> CitaVerificada:
    """Una cita cuyo pasaje eligió el sistema y no llegó a la barra de relevancia (#287): la relatoría sí se consultó."""
    return cv(id_, "SU", numero, 2020, estado="alerta", resolucion="sistema_a_revisar", pagina_ok=True, **extra)


def test_el_reparo_cuyo_pasaje_no_llego_a_la_barra_no_dice_que_la_relatoria_no_se_pudo_consultar():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1", "R2", "R3"]))
    (msg,) = [m for m in lint.cobertura_citas_consideraciones(c, [bajo_la_barra("c1")], REPAROS, 2026) if "solo cuentan" in m]
    assert msg == (
        "ALERTA: Jerarquía de citas: los reparos R1, R2 y R3 solo cuentan con citas cuyo pasaje no alcanzó la barra de relevancia (75%) "
        "y espera su confirmación; lea el pasaje en el detalle de la cita y confírmelo si respalda la regla antes de firmar."
    )
    assert "no se pudieron" not in msg and "relatoría" not in msg


def test_el_reparo_singular_concuerda_con_la_causa():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1"]))
    (msg,) = [m for m in lint.cobertura_citas_consideraciones(c, [bajo_la_barra("c1")], [REPAROS[0]], 2026) if "solo cuenta" in m]
    assert "el reparo R1 solo cuenta con citas cuyo pasaje no alcanzó la barra de relevancia" in msg


@pytest.mark.parametrize("relatoria", ["inaccesible", "no_publicada"])
def test_la_relatoria_que_no_respondio_o_no_publica_la_sentencia_es_una_cita_que_no_se_pudo_consultar(relatoria):
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1"]))
    (msg,) = lint.cobertura_citas_consideraciones(c, [cv("c1", "SU", 12, 2020, estado="alerta", relatoria=relatoria)], [REPAROS[0]], 2026)
    assert msg == (
        "ALERTA: Jerarquía de citas: el reparo R1 solo cuenta con citas que no se pudieron consultar en la relatoría; "
        "ábralas en la relatoría y verifíquelas a mano antes de firmar."
    )


def test_la_verificacion_apagada_no_consulto_la_relatoria():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1"]))
    (msg,) = lint.cobertura_citas_consideraciones(c, [cv("c1", "SU", 12, 2020, estado="alerta")], [REPAROS[0]], 2026)
    assert "solo cuenta con citas que no se pudieron consultar en la relatoría" in msg


@pytest.mark.parametrize("extra", [{"resolucion": "sin_mayoria"}, {"cobertura": 0.7}, {"seccion": "desconocida"}])
def test_las_demas_citas_en_alerta_con_la_relatoria_consultada_conservan_el_texto_de_siempre(extra):
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1"]))
    cita = cv("c1", "SU", 12, 2020, estado="alerta", pagina_ok=True, **extra)
    (msg,) = lint.cobertura_citas_consideraciones(c, [cita], [REPAROS[0]], 2026)
    assert msg == (
        "ALERTA: Jerarquía de citas: el reparo R1 solo cuenta con citas que no se pudieron verificar contra la relatoría; "
        "verifíquelas a mano antes de firmar."
    )


def test_un_reparo_con_las_dos_causas_las_dice_las_dos_en_un_solo_aviso():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]] y la [[CITA:c2]], la Corte lo explicó.", ["R1"]))
    citas = [cv("c1", "SU", 12, 2020, estado="alerta", relatoria="inaccesible"), bajo_la_barra("c2", numero=13)]
    msgs = lint.cobertura_citas_consideraciones(c, citas, [REPAROS[0]], 2026)
    assert msgs == [
        "ALERTA: Jerarquía de citas: el reparo R1 solo cuenta con citas que no se pudieron consultar en la relatoría "
        "(ábralas en la relatoría y verifíquelas a mano) y con citas cuyo pasaje no alcanzó la barra de relevancia (75%) y espera su "
        "confirmación (lea el pasaje en el detalle de la cita y confírmelo si respalda la regla); resuélvalas antes de firmar."
    ]


def test_los_reparos_con_causas_distintas_se_agrupan_por_causa_sin_multiplicar_los_avisos():
    c = cons(
        ("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1"]),
        ("Motivación", "Regla. En la [[CITA:c2]], la Corte lo explicó.", ["R2", "R3"]),
    )
    citas = [cv("c1", "SU", 12, 2020, estado="alerta", relatoria="inaccesible", reparos=["R1"]), bajo_la_barra("c2", numero=13, reparos=["R2", "R3"])]
    (msg,) = lint.cobertura_citas_consideraciones(c, citas, REPAROS, 2026)
    assert msg == (
        "ALERTA: Jerarquía de citas: el reparo R1 solo cuenta con citas que no se pudieron consultar en la relatoría; ábralas en la "
        "relatoría y verifíquelas a mano antes de firmar. Los reparos R2 y R3 solo cuentan con citas cuyo pasaje no alcanzó la barra de "
        "relevancia (75%) y espera su confirmación; lea el pasaje en el detalle de la cita y confírmelo si respalda la regla antes de firmar."
    )


def test_el_pasaje_confirmado_por_el_juez_cuenta_como_verificado_y_el_aviso_desaparece():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1", "R2", "R3"]))
    confirmada = cv("c1", "SU", 12, 2020, estado="ok", resolucion="confirmada", pagina_ok=True)
    assert lint.cobertura_citas_consideraciones(c, [confirmada], REPAROS, 2026) == []


def test_una_cita_verificada_de_mas_basta_aunque_otra_no_haya_llegado_a_la_barra():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]] y la [[CITA:c2]], la Corte lo explicó.", ["R1"]))
    assert lint.cobertura_citas_consideraciones(c, [cv("c1", "SU", 12, 2020), bajo_la_barra("c2", numero=13)], [REPAROS[0]], 2026) == []


def test_las_citas_rechazadas_no_respaldan_ningun_reparo():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1", "R2", "R3"]))
    (msg,) = [m for m in lint.cobertura_citas_consideraciones(c, [cv("c1", estado="rechazada")], REPAROS, 2026) if "no cuentan" in m]
    assert "los reparos R1, R2 y R3 no cuentan con ninguna cita" in msg


def test_jerarquia_pide_su_o_c_y_sentencias_actuales_y_lo_dice_cuando_no_se_cumple():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]] y la [[CITA:c2]], la Corte lo explicó.", ["R1", "R2", "R3"]))
    viejas = [cv("c1", "T", 225, 1993), cv("c2", "T", 360, 2022)]
    msgs = lint.cobertura_citas_consideraciones(c, viejas, REPAROS, 2026)
    assert len(msgs) == 2
    assert "ninguna de las sentencias citadas es de unificación (SU) ni de constitucionalidad (C)" in msgs[0]
    assert "T-225 de 1993 es anterior a 2011" in msgs[1] and "T-360" not in msgs[1]


def test_con_su_actual_que_cubre_todo_no_hay_avisos_de_jerarquia():
    c = cons(("Recepción", "Regla. En la [[CITA:c1]], la Corte lo explicó.", ["R1", "R2", "R3"]))
    assert lint.cobertura_citas_consideraciones(c, [cv("c1", "SU", 12, 2020)], REPAROS, 2026) == []


# --- el mínimo de citas verificadas cuando la relatoría no responde (403) ------------------------------------------------------------


def sin_acceso(id_: str, tipo: str, numero: int, anio: int) -> CitaVerificada:
    return cv(id_, tipo, numero, anio, estado="alerta", relatoria="inaccesible")


def test_el_minimo_incumplido_por_un_403_no_bloquea_pero_nombra_la_cita_y_dice_que_no_se_cumple():
    (msg,) = lint.minimo_citas_ok([cv("c1", "T", 225, 1993), sin_acceso("c2", "C", 774, 2001)], 2, 25)
    assert msg.startswith("ALERTA: ") and "BLOQUEA" not in msg
    assert "tienen 1 cita verificada y se exigen al menos 2: el mínimo no se cumple" in msg
    assert "La cita c2 (C-774 de 2001) no se pudo verificar porque la relatoría de la Corte no respondió desde el servidor" in msg
    assert "no repite la redacción" in msg and "Verifique esa cita en la relatoría antes de firmar" in msg


def test_el_minimo_incumplido_por_un_403_en_varias_citas_usa_el_plural():
    (msg,) = lint.minimo_citas_ok([sin_acceso("c1", "T", 225, 1993), sin_acceso("c2", "C", 774, 2001)], 2, 25)
    assert "tienen 0 citas verificadas" in msg
    assert "Las citas c1 (T-225 de 1993), c2 (C-774 de 2001) no se pudieron verificar" in msg and "no están rechazadas" in msg
    assert "Verifique esas citas" in msg


# --- caso concreto (VI): una regla de V por argumento de fondo, sin repetir --------------------------------------------------------


def caso(*parrafos: tuple[list[str], str]) -> CasoConcretoLLM:
    return CasoConcretoLLM(
        problema_juridico="Corresponde al Despacho determinar si ...",
        parrafos=[ParrafoLLM(reparo_ids=r, texto=t) for r, t in parrafos],
        conclusion="Por lo anterior, se debe confirmar y negar.",
    )


CITAS_V = [cv("c1", "SU", 12, 2020, reparos=["R1"]), cv("c2", "T", 360, 2022, reparos=["R2"]), cv("c3", "T", 554, 2019, reparos=["R3"])]


def test_cada_argumento_de_fondo_cierra_con_la_cita_de_v_que_respalda_su_reparo():
    ok = caso((["R1"], "Hecho y razón. Como se explicó en la [[CITA:c1]]."), (["R2"], "Otro. Ver la [[CITA:c2]]."), (["R3"], "Y otro. Según la [[CITA:c3]]."))
    assert lint.cita_por_argumento(ok, CITAS_V, decision()) == []


def test_un_argumento_de_fondo_sin_marcador_avisa_con_las_citas_de_v_que_aplican():
    c = caso((["R1"], "Hecho y razón con la [[CITA:c1]]."), (["R2"], "Hecho y razón sin cita."))
    (msg,) = lint.cita_por_argumento(c, CITAS_V, decision())
    assert msg.startswith("ALERTA: Caso concreto, párrafo 2, que resuelve el reparo R2: no cierra con ninguna regla jurisprudencial de V")
    assert "[[CITA:c2]] (T-360 de 2022)" in msg and "[[CITA:c1]]" not in msg


def test_un_argumento_que_cierra_con_la_cita_de_otro_reparo_avisa_cual_si_lo_respalda():
    c = caso((["R1"], "Razón con la [[CITA:c1]]."), (["R2"], "Razón con la [[CITA:c1]]."))
    (msg,) = [m for m in lint.cita_por_argumento(c, CITAS_V, decision()) if "párrafo 2" in m]
    assert "cierra con [[CITA:c1]] (SU-012 de 2020), que en V respalda otros reparos" in msg and "[[CITA:c2]]" in msg


def test_la_misma_cita_no_cierra_dos_argumentos_si_v_trae_otra_aplicable():
    sueltas = [cv("c1", "SU", 12, 2020), cv("c2", "T", 360, 2022)]
    c = caso((["R1"], "Razón con la [[CITA:c1]]."), (["R2"], "Razón con la [[CITA:c1]]."))
    (msg,) = lint.cita_por_argumento(c, sueltas, decision())
    assert "la cita c1 (SU-012 de 2020) cierra los párrafos 1 y 2" in msg and "[[CITA:c2]]" in msg
    una_sola = [cv("c1", "SU", 12, 2020)]
    assert lint.cita_por_argumento(c, una_sola, decision()) == []


def test_si_v_no_trae_cita_para_el_reparo_el_aviso_lo_dice_sin_pedir_una_ajena():
    c = caso((["R1"], "Razón con la [[CITA:c1]]."), (["R3"], "Razón sin cita."))
    (msg,) = lint.cita_por_argumento(c, [cv("c1", "SU", 12, 2020, reparos=["R1"])], decision())
    assert "párrafo 2, que resuelve el reparo R3: queda sin respaldo jurisprudencial, porque V no trae ninguna cita para ese reparo" in msg


def test_los_parrafos_sin_reparo_o_de_reparos_absorbidos_no_necesitan_cita():
    c = caso(([], "Legitimación e inmediatez."), (["R2"], "Reparo absorbido."), (["R1"], "Razón con la [[CITA:c1]]."))
    assert lint.cita_por_argumento(c, CITAS_V, decision(R2="ABSORBIDO")) == []


def test_sin_citas_utilizables_la_regla_por_argumento_no_duplica_el_aviso_existente():
    c = caso((["R1"], "Sin cita."))
    assert lint.cita_por_argumento(c, [cv("c1", estado="rechazada")], decision()) == []


FRASE_DE_V = "la notificación por correo electrónico produce efectos cuando el destinatario la recibe efectivamente en su buzón institucional"


def test_vi_que_repite_diez_palabras_de_v_o_de_una_cita_avisa_con_la_oracion():
    v = cons(("Notificación", f"Regla: {FRASE_DE_V}. Salvo prueba en contrario.", ["R1"]))
    citas = [cv("c1", "SU", 12, 2020).model_copy(update={"texto_citado": "El peticionario debe indicar con claridad el medio por el cual desea recibir la respuesta de la autoridad."})]
    c = caso(
        (["R1"], f"Para el Despacho {FRASE_DE_V}, y eso no ocurrió."),
        (["R1"], "El peticionario debe indicar con claridad el medio por el cual desea recibir la respuesta, lo cual hizo."),
        (["R1"], "El Despacho aplica la regla a los hechos con sus propias palabras."),
    )
    msgs = lint.repeticiones_en_caso(c, v, citas)
    assert len(msgs) == 2
    assert "párrafo 1" in msgs[0] and "repite literalmente un fragmento de las consideraciones (V)" in msgs[0]
    assert "párrafo 2" in msgs[1] and "la cita c1 (SU-012 de 2020), que el sistema ya inserta" in msgs[1]


def test_vi_que_parafrasea_v_sin_copiar_diez_palabras_no_avisa():
    v = cons(("Notificación", f"Regla: {FRASE_DE_V}.", ["R1"]))
    c = caso((["R1"], "Como la notificación por correo solo produce efectos con la recepción efectiva, el Despacho verifica el buzón."))
    assert lint.repeticiones_en_caso(c, v, [cv("c1")]) == []


# --- las defensas llegan a V sin nombres --------------------------------------------------------------------------------------------


def apertura(*contestaciones: Contestacion) -> AperturaLLM:
    return AperturaLLM(
        metadatos=MetadatosLLM(), cronologia=[], antecedentes_hechos="", contestaciones=list(contestaciones),
        sentencia_impugnada="", impugnacion="", reparos=REPAROS,
    )


MD = Metadatos(accionante="Marta Ejemplo Pérez", accionadas=["Entidad Prestadora Uno S.A.S.", "Fondo Hipotético de Cesantías"], vinculadas=["Secretaría Ficticia de Salud"])


def test_las_defensas_se_entregan_sin_nombres_de_partes_ni_radicados():
    texto = (
        "La Entidad Prestadora Uno S.A.S. respondió que Marta Ejemplo Pérez, con cédula 1.234.567.890, no radicó la solicitud por el "
        "canal oficial y que el radicado 05001310900320260012300 corresponde a otro trámite. Solicita negar el amparo."
    )
    salida = defensas.defensas_anonimas(
        apertura(Contestacion(entidad="ENTIDAD PRESTADORA UNO", texto=texto), Contestacion(entidad="Fondo Hipotético de Cesantías", texto="Guardó silencio.", silencio=True)),
        MD,
    )
    assert "Entidad Prestadora" not in salida and "Marta" not in salida and "1.234.567.890" not in salida and "05001310900320260012300" not in salida
    assert "Fondo Hipotético" not in salida and "Guardó silencio" not in salida
    assert salida.startswith("- Lo que sostiene una de las accionadas: una de las accionadas respondió que el accionante, con cédula [dato omitido]")
    assert "Solicita negar el amparo." in salida


def test_sin_contestaciones_con_contenido_las_defensas_piden_exponer_la_tesis_contraria():
    salida = defensas.defensas_anonimas(apertura(Contestacion(entidad="Secretaría Ficticia de Salud", texto="x", silencio=True)), MD)
    assert salida == defensas.SIN_DEFENSAS and "tesis contraria a la del impugnante" in salida


def test_una_defensa_larga_conserva_el_final_donde_va_la_pretension():
    texto = " ".join(f"palabra{i}" for i in range(400)) + " Solicita declarar la improcedencia."
    (linea,) = defensas.defensas_anonimas(apertura(Contestacion(entidad="Otra Entidad Cualquiera", texto=texto)), MD).splitlines()
    assert "[…] palabra" in linea and linea.endswith("Solicita declarar la improcedencia.") and "palabra0 " not in linea
