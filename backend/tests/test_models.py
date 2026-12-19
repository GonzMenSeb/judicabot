import json
from datetime import date

import pytest
from anthropic.lib._parse._transform import to_json_output_format
from pydantic import ValidationError
from test_graph import ingesta_sintetica

from tutela2.config import Config
from tutela2.llm import esquema_gemini
from tutela2.models import (
    MSG_DERECHOS_AMPARAR,
    MSG_DERECHOS_NEGAR_AMPARA,
    MSG_MISMO_TERMINO,
    AbogadoLLM,
    Apoderado,
    ApoderadosLLM,
    Cadena,
    DatosAuto,
    Decision,
    DisposicionDerecho,
    Doc,
    Estado,
    EvidenciaDoc,
    Fechas,
    Identificacion,
    Ingesta,
    MencionLLM,
    Metadatos,
    MetadatosLLM,
    Orden,
    ParteLLM,
    ParteSinApoderado,
    Plazo,
    Poder,
    PoderLLM,
)


def _decision(**kw):
    return Decision(accion="decidir", resultado="REVOCAR", sustitutiva="NEGAR", eje="x", **kw)


def DD(derecho: str, disposicion: str = "AMPARA") -> DisposicionDerecho:
    return DisposicionDerecho(derecho=derecho, disposicion=disposicion)


def test_orden_numerales_invalido():
    assert any("zzz" in e for e in _decision(orden_numerales=["zzz"]).errores())


def test_orden_numerales_valido():
    d = _decision(
        orden_numerales=["resultado", "sustitutiva", "negacion", "notificar", "orden:0"],
        ordenes=[Orden(destinatario="X", conducta="y")],
    )
    assert d.errores() == []


def _amparar(**kw):
    return Decision(
        accion="decidir",
        resultado="REVOCAR",
        sustitutiva="AMPARAR",
        eje="x",
        ordenes=[Orden(destinatario="la EPS", conducta="c")],
        **kw,
    )


def test_amparar_sin_derechos_amparados_bloquea():
    assert _amparar(derechos=[DD("salud", "NIEGA")]).errores() == [MSG_DERECHOS_AMPARAR]
    assert _amparar(derechos=[DD("salud", "NIEGA"), DD("mínimo vital", "SIN_PRONUNCIAMIENTO")]).errores() == [MSG_DERECHOS_AMPARAR]
    assert _amparar(derechos=[]).errores() == []  # sin derechos el backend toma los invocados, que errores() no conoce
    assert _amparar(derechos=[DD("salud"), DD("mínimo vital", "NIEGA")]).errores() == []


def test_amparar_sin_derechos_amparados_no_bloquea_si_se_confirma_o_se_niega():
    confirmar = Decision(accion="decidir", resultado="CONFIRMAR", eje="x", derechos=[DD("salud", "NIEGA")])
    assert confirmar.errores() == []
    assert _decision(derechos=[DD("salud", "NIEGA")]).errores() == []


def test_negar_con_derechos_en_ampara_advierte():
    mixto = _decision(decidido_por="Juez", derechos=[DD("salud"), DD("mínimo vital", "NIEGA")])
    assert mixto.advertencias() == [
        "Con «Negar el amparo» no aparecen en el RESUELVE los derechos en «Ampara»: salud. "
        "Para amparar unos derechos y negar otros, elija «Amparar» y marque «Niega» en los que se niegan."
    ]
    assert mixto.advertencias() == [MSG_DERECHOS_NEGAR_AMPARA.format(lista="salud")]
    todos = _decision(decidido_por="Juez", derechos=[DD("salud"), DD("mínimo vital")])
    assert todos.advertencias() == []


def test_la_advertencia_de_derechos_va_despues_de_la_de_decidido_por_y_no_aplica_a_otros_casos():
    mixto = [DD("salud"), DD("mínimo vital", "NIEGA")]
    avisos = _decision(decidido_por="", derechos=mixto).advertencias()
    assert len(avisos) == 2 and avisos[0].startswith("Decidido por") and avisos[1] == MSG_DERECHOS_NEGAR_AMPARA.format(lista="salud")
    assert _amparar(decidido_por="Juez", derechos=mixto).advertencias() == []
    assert Decision(accion="decidir", resultado="CONFIRMAR", sustitutiva="NEGAR", decidido_por="Juez", derechos=mixto).advertencias() == []
    assert Decision(accion="rehacer_apertura", instruccion="x", sustitutiva="NEGAR", derechos=mixto).advertencias() == []


def test_orden_numerales_indice_fuera_de_rango():
    assert any("orden:3" in e for e in _decision(orden_numerales=["orden:3"]).errores())
    assert any("libre:1" in e for e in _decision(numerales_libres=["a"], orden_numerales=["libre:1"]).errores())


def test_fechas_iso():
    assert "La fecha del fallo no es válida." in _decision(fecha_fallo="2026-13-01").errores()
    assert "La fecha del fallo no es válida." in _decision(fecha_fallo="٢٠٢٦-١١-١٧").errores()
    assert "La fecha del oficio no es válida." in _decision(fecha_oficio="２０２６-１１-１７").errores()
    assert "La fecha del oficio no es válida." in _decision(fecha_oficio="xx").errores()
    assert _decision(fecha_fallo="2026-10-21", fecha_oficio="2026-10-22").errores() == []


def test_fechas_con_el_anio_fuera_de_2000_a_2100_son_errores_de_cada_campo():
    d = _decision(fecha_fallo="0026-11-17", fecha_oficio="20266-01-01")
    assert d.errores_de_fechas() == [
        ("fecha_fallo", "El año de la fecha del fallo debe estar entre 2000 y 2100 (indicó 0026)."),
        ("fecha_oficio", "El año de la fecha del oficio debe estar entre 2000 y 2100 (indicó 20266)."),
    ]
    assert [m for _, m in d.errores_de_fechas()] == d.errores()[-2:]
    assert _decision(fecha_fallo="9999-12-31").errores_de_fechas()[0][0] == "fecha_fallo"
    assert _decision().errores_de_fechas() == [] and _decision(fecha_fallo="2000-01-01", fecha_oficio="2100-12-31").errores() == []


HOY = date(2026, 11, 4)


def _avisos(md=None, hoy=HOY, **cambios):
    return _decision(**cambios).advertencias_de_fechas(md or ingesta_sintetica().metadatos, hoy)


def test_fecha_del_fallo_anterior_al_reparto_o_al_fallo_de_primera_instancia_se_avisa_sin_bloquear():
    [(campo, mensaje)] = _avisos(fecha_fallo="2026-09-30")
    assert campo == "fecha_fallo"
    assert mensaje == "La fecha del fallo (30 de septiembre de 2026) es anterior a la fecha de reparto (5 de octubre de 2026): revise que sea correcta."
    assert _decision(fecha_fallo="2026-09-30").errores() == []
    sin_reparto = ingesta_sintetica().metadatos.model_copy(update={"fechas": Fechas(fallo_a_quo="2026-09-21")})
    [(_, mensaje)] = _avisos(sin_reparto, fecha_fallo="2026-09-20")
    assert mensaje == "La fecha del fallo (20 de septiembre de 2026) es anterior al fallo de primera instancia (21 de septiembre de 2026): revise que sea correcta."
    assert _avisos(sin_reparto, fecha_fallo="2026-09-21") == []


def test_fecha_del_fallo_posterior_a_hoy_se_avisa_y_la_fecha_valida_no_avisa():
    [(campo, mensaje)] = _avisos(fecha_fallo="2026-11-05")
    assert campo == "fecha_fallo"
    assert mensaje == "La fecha del fallo (5 de noviembre de 2026) es posterior a hoy (4 de noviembre de 2026): revise que sea correcta."
    assert _avisos(fecha_fallo="2026-11-04") == [] and _avisos(fecha_fallo="2026-10-05") == [] and _avisos() == []
    assert _avisos(hoy=None, fecha_fallo="2062-11-05") == []


def test_fecha_del_oficio_anterior_al_fallo_o_a_hoy_se_avisa():
    [(campo, mensaje)] = _avisos(fecha_fallo="2026-10-20", fecha_oficio="2026-10-19")
    assert campo == "fecha_oficio"
    assert mensaje == "La fecha del oficio (19 de octubre de 2026) es anterior a la fecha del fallo (20 de octubre de 2026): revise que sea correcta."
    [(campo, mensaje)] = _avisos(fecha_oficio="2026-11-03")
    assert campo == "fecha_oficio" and "anterior a la fecha del fallo (4 de noviembre de 2026)" in mensaje
    assert _avisos(fecha_fallo="2026-10-20", fecha_oficio="2026-10-20") == [] and _avisos(fecha_oficio="2026-11-05") == []


def test_las_advertencias_de_fechas_solo_valen_al_decidir_y_ignoran_fechas_invalidas():
    rehacer = Decision(accion="rehacer_apertura", instruccion="x", fecha_fallo="2020-01-01")
    assert rehacer.advertencias_de_fechas(ingesta_sintetica().metadatos, HOY) == []
    assert _avisos(fecha_fallo="0026-11-17", fecha_oficio="xx") == []


def test_numeral_libre_vacio():
    assert _decision(numerales_libres=["  "]).errores()
    assert _decision(numerales_libres=["texto"]).errores() == []


def test_config_despacho():
    d = Config().despacho
    assert d.pie_fallo[1] == "Palacio de Justicia Carrera 52 número 42 – 73. Piso 19"
    assert d.juez == "SANTIAGO ALEJANDRO CADAVID DUQUE"
    assert d.correo == "pcto03med@cendoj.ramajudicial.gov.co"
    assert d.cierre_fallo == "NOTIFÍQUESE Y CÚMPLASE"
    assert len(d.pie_auto) == 2


def test_esquema_anterior_se_carga():
    ing = Ingesta.model_validate({
        "documentos": [{
            "doc_id": "d1", "ruta": "a", "nombre": "a", "instancia": "1a",
            "rol": "otro", "sha256": "x", "paginas": [],
        }],
    })
    assert ing.esperados_faltantes == [] and ing.alertas_lectura == [] and ing.ignorados == []
    assert ing.documentos[0].evidencia == "" and ing.documentos[0].rol_origen == "contenido"
    d = Decision.model_validate({"accion": "decidir", "resultado": "CONFIRMAR", "sustitutiva": "NEGAR", "eje": "x"})
    assert d.numerales_libres == [] and d.generar_formato is False and d.fecha_fallo is None
    assert d.etiqueta_encabezado == ""


def test_rol_anexo():
    Doc(doc_id="d", ruta="r", nombre="n", instancia="1a", rol="anexo", sha256="x", paginas=[])


def test_metadatos_nuevos():
    m = Metadatos()
    assert m.impugnantes == [] and m.resultado_a_quo is None and m.resultado_a_quo_se is None
    assert m.genero_accionadas is None and m.genero_vinculadas is None
    m = MetadatosLLM()
    assert m.impugnantes == [] and m.resultado_a_quo == "" and m.resultado_a_quo_se == ""
    assert m.genero_accionadas == "" and m.genero_vinculadas == ""
    m = Metadatos()
    assert m.juzgado_a_quo_plural is False and m.juzgado_a_quo_derivado is False
    assert not hasattr(MetadatosLLM(), "juzgado_a_quo_numero")
    assert Orden(destinatario="X", conducta="y").mismo_termino is False
    assert DatosAuto().fecha is None


def test_confirmar_no_exige_sustitutiva():
    d = Decision.model_validate({"accion": "decidir", "resultado": "CONFIRMAR", "eje": "x"})
    assert d.errores() == []
    d = Decision.model_validate({"accion": "decidir", "resultado": "REVOCAR", "eje": "x"})
    assert any("sustitutiva" in e for e in d.errores())


def test_metadatos_llm_normaliza_enums_y_nulos():
    m = MetadatosLLM.model_validate(
        {"impugnante_rol": " Accionante ", "genero_accionadas": "F", "genero_vinculadas": "M", "accionante": None, "accionadas": None}
    )
    assert (m.impugnante_rol, m.genero_accionadas, m.genero_vinculadas) == ("accionante", "f", "m")
    assert m.accionante == "" and m.accionadas == []


def test_metadatos_vacios_del_modelo_pasan_a_none_en_los_del_codigo():
    m = Metadatos.model_validate(MetadatosLLM().model_dump())
    assert m.impugnante_rol is None and m.genero_accionadas is None and m.accionante is None


def _evidencia(**kw) -> EvidenciaDoc:
    return EvidenciaDoc(**{"doc_id": "1a-004", "pagina": 2, "cita": "confiero poder especial al doctor Pedro Ficticio", **kw})


def test_identificacion_ida_y_vuelta_por_json():
    poder = Poder(
        tipo="poder",
        evidencia=_evidencia(cobertura=0.92, inicio=10, fin=58),
        otorgante="Ana Gerente",
        parte="Sociedad Ficticia S.A.S.",
        cadena=Cadena(estado="confirmada", otorgante="Ana Gerente", cargo="representante legal", evidencia=_evidencia(doc_id="1a-005", pagina=1, ocr=True)),
    )
    ident = Identificacion(
        ingesta_sha="abc",
        apoderados=[
            Apoderado(
                id="ap-0123456789",
                nombre="Pedro Ficticio",
                parte="Sociedad Ficticia S.A.S.",
                rol_parte="accionada",
                tipo_persona="juridica",
                cedula="43000021",
                tarjeta="97551",
                cedula_fuente=_evidencia(),
                menciones=[_evidencia(pagina=1)],
                poderes=[poder],
                ajenos=[poder.model_copy(update={"parte": "Otra Parte"})],
                motivos=["No se halló poder para Otra Parte."],
            )
        ],
        sin_apoderado=[ParteSinApoderado(nombre="Juana Pérez", rol_parte="accionante", nota="actúa en nombre propio")],
        alertas=["ALERTA: x"],
        documentos_revisados=7,
    )
    datos = json.loads(ident.model_dump_json())
    assert Identificacion.model_validate(datos) == ident
    assert datos["version"] == 1 and datos["apoderados"][0]["poderes"][0]["cadena"]["evidencia"]["ocr"] is True


def test_modelos_de_apoderados_por_defecto():
    ident = Identificacion()
    assert (ident.version, ident.ingesta_sha, ident.apoderados, ident.sin_apoderado, ident.alertas, ident.documentos_revisados) == (1, "", [], [], [], 0)
    ev = _evidencia()
    assert (ev.cobertura, ev.ocr, ev.inicio, ev.fin) == (0.0, False, None, None)
    p = Poder(tipo="sustitucion", evidencia=ev)
    assert p.cadena == Cadena() and p.cadena.estado == "no_aplica" and p.cadena.evidencia is None
    assert Poder(tipo="poder", evidencia=ev).cadena is not p.cadena
    a = Apoderado(id="ap-x", nombre="N", parte="P")
    assert (a.rol_parte, a.tipo_persona, a.cedula, a.tarjeta, a.cedula_fuente) == ("otro", "natural", None, None, None)
    assert a.menciones == a.poderes == a.ajenos == a.motivos == []


@pytest.mark.parametrize(
    "modelo, datos",
    [
        (Cadena, {"estado": "inventada"}),
        (Poder, {"tipo": "mandato", "evidencia": {"doc_id": "d", "pagina": 1, "cita": "c"}}),
        (Apoderado, {"id": "ap-x", "nombre": "N", "parte": "P", "tipo_persona": "otra"}),
        (ParteSinApoderado, {"nombre": "N", "rol_parte": "impugnante"}),
    ],
)
def test_modelos_de_apoderados_rechazan_valores_fuera_del_dominio(modelo, datos):
    with pytest.raises(ValidationError):
        modelo.model_validate(datos)


def test_estado_declara_apoderados():
    assert "apoderados" in Estado.__annotations__


def _modelos_llm() -> list[type]:
    return [ApoderadosLLM, ParteLLM, AbogadoLLM, MencionLLM, PoderLLM]


@pytest.mark.parametrize("modelo", _modelos_llm(), ids=lambda m: m.__name__)
def test_esquema_de_apoderados_es_estricto_y_describe_cada_campo(modelo):
    esquema = modelo.model_json_schema()
    defs = esquema.get("$defs", {})
    for nodo in [esquema, *defs.values()]:
        assert nodo["required"] == list(nodo["properties"])
        assert all(p.get("description") for p in nodo["properties"].values())
    assert "anyOf" not in json.dumps(esquema)


def test_esquema_de_apoderados_para_anthropic_y_gemini():
    formato = to_json_output_format(ApoderadosLLM)
    assert formato["type"] == "json_schema"
    defs = formato["schema"]["$defs"]
    assert set(defs) == {"ParteLLM", "AbogadoLLM", "MencionLLM", "PoderLLM"}
    for nombre, nodo in [("raíz", formato["schema"]), *defs.items()]:
        assert nodo["required"] == list(nodo["properties"]), nombre
        assert nodo.get("additionalProperties") is False, nombre
    assert defs["PoderLLM"]["properties"]["tipo"]["enum"] == ["poder", "sustitucion", "certificado_existencia"]
    assert defs["ParteLLM"]["properties"]["rol_parte"]["enum"] == ["accionante", "accionada", "vinculada", "otro"]
    convertido = esquema_gemini(ApoderadosLLM)
    poder = convertido["properties"]["abogados"]["items"]["properties"]["poderes"]["items"]
    assert poder["required"] == list(PoderLLM.model_fields) and poder["properties"]["certificado_pagina"]["type"] == "integer"
    assert "$ref" not in json.dumps(convertido)


def test_apoderados_llm_normaliza_nulos_y_enums():
    salida = ApoderadosLLM.model_validate(
        {
            "partes": [
                {"nombre": "Sociedad Ficticia S.A.S.", "rol_parte": " Accionadas ", "con_abogado": True},
                {"nombre": None, "rol_parte": "Vinculada", "con_abogado": None},
                {"nombre": "X", "rol_parte": None, "con_abogado": False},
            ],
            "abogados": [
                {
                    "nombre": "Pedro Ficticio",
                    "parte": "Sociedad Ficticia S.A.S.",
                    "cedula_texto": None,
                    "tarjeta_texto": "97.551",
                    "menciones": None,
                    "poderes": [
                        {"tipo": "Sustitución", "doc_id": "1a-004", "pagina": "3", "cita": "c", "otorgante": None,
                         "cargo_otorgante": None, "certificado_doc_id": None, "certificado_pagina": None},
                        {"tipo": "certificado de existencia", "doc_id": "1a-005", "pagina": 1, "cita": "c", "otorgante": "",
                         "cargo_otorgante": "", "certificado_doc_id": "", "certificado_pagina": 0},
                        {"tipo": None, "doc_id": "1a-006", "pagina": 2, "cita": "c", "otorgante": "Ana",
                         "cargo_otorgante": "representante legal", "certificado_doc_id": "1a-005", "certificado_pagina": 1},
                    ],
                }
            ],
        }
    )
    assert [(p.rol_parte, p.con_abogado, p.nombre) for p in salida.partes] == [
        ("accionada", True, "Sociedad Ficticia S.A.S."),
        ("vinculada", False, ""),
        ("otro", False, "X"),
    ]
    abogado = salida.abogados[0]
    assert abogado.cedula_texto == "" and abogado.tarjeta_texto == "97.551" and abogado.menciones == []
    assert [p.tipo for p in abogado.poderes] == ["sustitucion", "certificado_existencia", "poder"]
    assert abogado.poderes[0].pagina == 3 and abogado.poderes[0].otorgante == "" and abogado.poderes[0].certificado_pagina == 0
    assert ApoderadosLLM.model_validate({"partes": None, "abogados": None}) == ApoderadosLLM()
    assert ApoderadosLLM.model_validate_json(salida.model_dump_json()) == salida
    with pytest.raises(ValidationError):
        PoderLLM.model_validate({"tipo": "mandato"})
    with pytest.raises(ValidationError):
        ParteLLM.model_validate({"rol_parte": "juez"})


def test_las_listas_por_defecto_del_modelo_no_se_comparten():
    a, b = ApoderadosLLM.model_validate({"partes": None}), ApoderadosLLM()
    a.partes.append(ParteLLM(nombre="X"))
    assert b.partes == [] and ApoderadosLLM().partes == []


def _con_ordenes(*ordenes):
    return Decision(accion="decidir", resultado="REVOCAR", sustitutiva="AMPARAR", eje="x", ordenes=list(ordenes))


def _orden(n, **kw):
    return Orden(destinatario="la EPS X", conducta="cumpla", plazo=Plazo(n=n), **kw)


@pytest.mark.parametrize(
    "n, esperado",
    [
        (0, ["El plazo de la orden 1 debe ser mayor que cero."]),
        (-5, ["El plazo de la orden 1 debe ser mayor que cero."]),
        (1_000_000, ["El plazo de la orden 1 no puede superar 999.999."]),
        (10_000_000, ["El plazo de la orden 1 no puede superar 999.999."]),
        (1, []),
        (999_999, []),
    ],
)
def test_errores_rechaza_plazo_fuera_de_rango(n, esperado):
    assert _con_ordenes(_orden(n)).errores() == esperado


def test_errores_numera_la_orden_con_plazo_malo():
    assert _con_ordenes(_orden(48), _orden(0)).errores() == ["El plazo de la orden 2 debe ser mayor que cero."]


def test_errores_exige_a_que_referirse_cuando_la_orden_dice_mismo_termino():
    unica = _con_ordenes(_orden(0, mismo_termino=True))
    assert unica.errores() == [MSG_MISMO_TERMINO.format(n=1)]
    assert "no hay una orden anterior con plazo" in unica.errores()[0] and "Desmárquelo" in unica.errores()[0]
    previa_sin_plazo = _con_ordenes(Orden(verbo="PREVENIR", destinatario="la EPS X", conducta="cumpla"), _orden(0, mismo_termino=True))
    assert previa_sin_plazo.errores() == [MSG_MISMO_TERMINO.format(n=2)]
    cadena_rota = _con_ordenes(Orden(verbo="ADVERTIR", destinatario="la EPS X", conducta="cumpla"), _orden(0, mismo_termino=True), _orden(0, mismo_termino=True))
    assert cadena_rota.errores() == [MSG_MISMO_TERMINO.format(n=2), MSG_MISMO_TERMINO.format(n=3)]


def test_errores_acepta_mismo_termino_encadenado_a_una_orden_con_plazo():
    assert _con_ordenes(_orden(48), _orden(0, mismo_termino=True), _orden(0, mismo_termino=True)).errores() == []


def test_errores_ignora_mismo_termino_en_prevenir_y_advertir():
    ordenes = [Orden(verbo=v, destinatario="la EPS X", conducta="cumpla", mismo_termino=True) for v in ("PREVENIR", "ADVERTIR")]
    assert _con_ordenes(*ordenes).errores() == []


def test_mismo_termino_sigue_el_orden_del_resuelve():
    decision = _con_ordenes(_orden(48), _orden(0, mismo_termino=True))
    decision.orden_numerales = ["orden:1", "orden:0"]
    assert decision.errores() == [MSG_MISMO_TERMINO.format(n=2)]


def test_mismo_termino_no_hereda_un_plazo_invalido():
    assert _con_ordenes(_orden(0), _orden(0, mismo_termino=True)).errores() == [
        "El plazo de la orden 1 debe ser mayor que cero.", MSG_MISMO_TERMINO.format(n=2)
    ]


@pytest.mark.parametrize(
    "ordenes",
    [
        [Orden(verbo="ADVERTIR", destinatario="la EPS X", conducta="cumpla", plazo=Plazo(n=0))],
        [Orden(verbo="PREVENIR", destinatario="la EPS X", conducta="cumpla", plazo=Plazo(n=10_000_000))],
        [_orden(48), _orden(0, mismo_termino=True)],
    ],
)
def test_errores_ignora_el_plazo_que_no_se_usa(ordenes):
    assert _con_ordenes(*ordenes).errores() == []
