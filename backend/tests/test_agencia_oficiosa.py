"""#265: con agencia oficiosa el RESUELVE ampara a la titular de los derechos y no a quien actúa por ella. Partes, cédulas y radicado sintéticos."""

from __future__ import annotations

import json

import pytest
from docx import Document
from test_api import sin_red  # noqa: F401  (fixture)
from test_expediente import _caso
from test_graph import DECISION, FALLO_DOCX
from test_ingest import ACTA, CUI, ESCRITO, P1, escribir, ingerir
from test_render import construir_estado, lineas

from tutela2 import agencia, api, apoderados, decision_vista, defensas, entidades, expediente, formulas, lint, llm, render
from tutela2.config import Config
from tutela2.documentos import auto as doc_auto
from tutela2.documentos import correos, oficio
from tutela2.models import (
    AperturaLLM,
    Contestacion,
    DatosAuto,
    Decision,
    DisposicionDerecho,
    Doc,
    Fechas,
    Ingesta,
    Metadatos,
    Pagina,
)

AGENTE = "LUCRECIA AGENTE PRUEBA"
TITULAR = "VALERIA TITULAR PRUEBA"
CC_AGENTE = "52111222"
CC_TITULAR = "1020333444"
CC_TITULAR_PUNTOS = "1.020.333.444"
FILA_AGENTE = f"CÉDULA DE CIUDADANIA                      {CC_AGENTE} LUCRECIA              AGENTE PRUEBA                 DEMANDANTE/ACCIONANTE\n"
FILA_TITULAR = f"CÉDULA DE CIUDADANIA                      {CC_TITULAR} VALERIA              TITULAR PRUEBA                DEMANDANTE/ACCIONANTE\n"
ACTA_DE_DOS = ACTA.replace("CÉDULA DE CIUDADANIA                      12345678 MARIA                   PRUEBA UNO                    DEMANDANTE/ACCIONANTE\n", FILA_AGENTE + FILA_TITULAR)
ESCRITO_DE_AGENCIA = ESCRITO.replace("Accionante: MARIA PRUEBA\n", f"Accionante: {AGENTE}\nActúo como agente oficiosa de mi hija {TITULAR}, mayor de edad.\n")


def md(**kw) -> Metadatos:
    base = dict(
        cui_2a="05001408801820260053001",
        accionante=TITULAR,
        agente_oficioso=AGENTE,
        agente_oficioso_genero="f",
        accionadas=["Fuente Beta S.A."],
        accionante_tratamiento="la señora",
        accionante_identificacion=f"identificada con cédula de ciudadanía {CC_TITULAR}",
        juzgado_a_quo_numero=18,
        juzgado_a_quo_funcion="control_garantias",
        juzgado_a_quo_letras="Dieciocho",
        resultado_a_quo="negó el amparo",
        derechos_invocados=["salud", "vida digna"],
        fechas=Fechas(fallo_a_quo="2026-10-06", reparto_2a="2026-10-20"),
    )
    base.update(kw)
    return Metadatos(**base)


def sin_agencia(**kw) -> Metadatos:
    return md(accionante=AGENTE, agente_oficioso=None, agente_oficioso_genero=None, **kw)


def amparar(**kw) -> Decision:
    base = dict(accion="decidir", resultado="MODIFICAR", sustitutiva="AMPARAR", eje="x", decidido_por="Oficial Mayor")
    base.update(kw)
    return Decision(**base)


def doc_acta(texto: str = ACTA_DE_DOS, doc_id: str = "2a-001") -> Doc:
    return Doc(doc_id=doc_id, ruta="2a/001Acta.txt", nombre="001Acta.txt", instancia="2a", rol="acta_reparto_2a", sha256="a" * 64, paginas=[Pagina(n=1, texto=texto)])


def ingesta_de(*textos: str, **meta) -> Ingesta:
    docs = [doc_acta(t, f"2a-{i:03d}") for i, t in enumerate(textos or (ACTA_DE_DOS,), 1)]
    return Ingesta(documentos=docs, metadatos=md(**meta))


# --- detección: las mismas señales de antes, sin aplicar nada ---------------------------------------------------------


def test_varios_accionantes_se_guardan_y_el_primero_sigue_siendo_el_accionante(tmp_path):
    escribir(tmp_path, P1 + "001Acta.txt", ACTA_DE_DOS.format(rad=CUI, clase="TUTELA"))
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.accionante == AGENTE
    assert ing.metadatos.accionantes == [AGENTE, TITULAR]
    assert ing.metadatos.agente_oficioso is None
    alerta = next(a for a in ing.alertas if "varios accionantes" in a)
    assert f"({AGENTE}; {TITULAR})" in alerta and f"se usó el primero ({AGENTE})" in alerta
    assert agencia.MARCA in alerta and "ajustar a mano" not in alerta


def test_con_un_solo_accionante_no_hay_lista_ni_alerta_de_agencia(tmp_path):
    escribir(tmp_path, P1 + "001Acta.txt", ACTA.format(rad=CUI, clase="TUTELA"))
    escribir(tmp_path, P1 + "002Escrito.txt", ESCRITO)
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.accionantes == []
    assert not any(agencia.es_alerta_de_deteccion(a) for a in ing.alertas)


@pytest.mark.parametrize(
    "frase",
    ["Actúo como agente oficiosa de mi hija", "obrando en mi calidad de agente oficioso de su padre", "El agente oficioso de la señora Fulana, su hijo, presenta"],
)
def test_el_escrito_que_dice_actuar_como_agente_oficioso_alerta_aunque_haya_un_solo_accionante(tmp_path, frase):
    escribir(tmp_path, P1 + "001Acta.txt", ACTA.format(rad=CUI, clase="TUTELA"))
    escribir(tmp_path, P1 + "002Escrito.txt", ESCRITO.replace("HECHOS\n", f"{frase}.\nHECHOS\n"))
    ing = ingerir(tmp_path, Config())
    assert ing.metadatos.accionantes == [] and ing.metadatos.agente_oficioso is None
    alertas = [a for a in ing.alertas if agencia.es_alerta_de_deteccion(a)]
    assert len(alertas) == 1 and "002Escrito.txt" in alertas[0] and "el amparo saldrá a nombre del accionante leído" in alertas[0]


def test_la_mencion_general_de_la_figura_no_alerta(tmp_path):
    escribir(tmp_path, P1 + "001Acta.txt", ACTA.format(rad=CUI, clase="TUTELA"))
    general = "El artículo 10 del Decreto 2591 de 1991 permite la tutela mediante agente oficioso cuando el titular no pueda promoverla.\n"
    escribir(tmp_path, P1 + "002Escrito.txt", ESCRITO.replace("HECHOS\n", f"{general}HECHOS\n"))
    assert not any(agencia.es_alerta_de_deteccion(a) for a in ingerir(tmp_path, Config()).alertas)


def test_con_varios_accionantes_el_escrito_no_agrega_una_segunda_alerta(tmp_path):
    escribir(tmp_path, P1 + "001Acta.txt", ACTA_DE_DOS.format(rad=CUI, clase="TUTELA"))
    escribir(tmp_path, P1 + "002Escrito.txt", ESCRITO_DE_AGENCIA)
    assert sum(agencia.es_alerta_de_deteccion(a) for a in ingerir(tmp_path, Config()).alertas) == 1


# --- lo guardado en Documentos: se confirma, se valida y nunca se deduce -----------------------------------------------


def test_sin_confirmar_el_accionante_sigue_siendo_el_primero_y_no_hay_agente():
    m = expediente.metadatos_con_partes(sin_agencia(accionantes=[AGENTE, TITULAR]), DatosAuto())
    assert m.accionante == AGENTE and m.agente_oficioso is None and m.accionantes == [AGENTE, TITULAR]


def test_la_confirmacion_hace_a_la_titular_el_accionante_y_deja_al_agente_aparte():
    guardado = DatosAuto(accionante=TITULAR, agente_oficioso=AGENTE, agente_oficioso_genero="f")
    m = expediente.metadatos_con_partes(sin_agencia(accionantes=[AGENTE, TITULAR]), guardado)
    assert (m.accionante, m.agente_oficioso, m.agente_oficioso_genero) == (TITULAR, AGENTE, "f")
    assert agencia.confirmada(m)


@pytest.mark.parametrize(
    "guardado",
    [
        DatosAuto(agente_oficioso=AGENTE, agente_oficioso_genero="f"),
        DatosAuto(accionante=AGENTE.title(), agente_oficioso=AGENTE, agente_oficioso_genero="f"),
        DatosAuto(accionante=TITULAR),
    ],
    ids=["sin titular", "la misma persona", "sin agente"],
)
def test_un_auto_json_incompleto_o_incoherente_no_confirma_la_agencia(guardado):
    m = expediente.metadatos_con_partes(sin_agencia(), guardado)
    assert m.agente_oficioso is None and not agencia.confirmada(m)
    efectivo = expediente.auto_efectivo(None, sin_agencia(), guardado)
    assert efectivo.agente_oficioso is None and efectivo.agente_oficioso_genero is None


def test_auto_efectivo_lleva_al_agente_y_a_la_titular_a_los_datos_del_auto():
    guardado = DatosAuto(accionante=TITULAR, agente_oficioso=AGENTE, agente_oficioso_genero="m")
    efectivo = expediente.auto_efectivo(None, sin_agencia(), guardado)
    assert (efectivo.accionante, efectivo.agente_oficioso, efectivo.agente_oficioso_genero) == (TITULAR, AGENTE, "m")


def cambios_a_auto(tmp_path, cambios):
    return expediente.auto_con_cambios(tmp_path, Metadatos(), cambios)


def test_guardar_la_agencia_exige_titular_distinta_y_calidad(tmp_path):
    with pytest.raises(expediente.AutoInvalido) as e:
        cambios_a_auto(tmp_path, {"agente_oficioso": AGENTE})
    assert {x["campo"] for x in e.value.errores} == {"auto.accionante", "auto.agente_oficioso_genero"}
    with pytest.raises(expediente.AutoInvalido) as e:
        cambios_a_auto(tmp_path, {"accionante": AGENTE, "agente_oficioso": AGENTE.title(), "agente_oficioso_genero": "f"})
    assert [x["campo"] for x in e.value.errores] == ["auto.agente_oficioso"]
    assert "personas distintas" in e.value.errores[0]["mensaje"]
    with pytest.raises(expediente.AutoInvalido) as e:
        cambios_a_auto(tmp_path, {"accionante": TITULAR, "agente_oficioso": AGENTE})
    assert [x["campo"] for x in e.value.errores] == ["auto.agente_oficioso_genero"]


def test_quitar_al_agente_borra_tambien_su_calidad(tmp_path):
    (tmp_path / "auto.json").write_text(DatosAuto(accionante=TITULAR, agente_oficioso=AGENTE, agente_oficioso_genero="f").model_dump_json(), encoding="utf-8")
    nuevo = cambios_a_auto(tmp_path, {"agente_oficioso": None})
    assert nuevo.agente_oficioso is None and nuevo.agente_oficioso_genero is None and nuevo.accionante == TITULAR


def test_un_auto_sin_los_campos_nuevos_se_lee_igual(tmp_path):
    (tmp_path / "auto.json").write_text(json.dumps({"fecha": "2026-10-21", "accionante": "ANA PRUEBA", "accionada": "EPS UNO"}), encoding="utf-8")
    guardado = expediente.leer_auto(tmp_path)
    assert guardado is not None and guardado.agente_oficioso is None and guardado.agente_oficioso_genero is None
    assert expediente.metadatos_con_partes(Metadatos(accionante="X Y"), guardado).accionante == "ANA PRUEBA"


# --- el RESUELVE es de la titular --------------------------------------------------------------------------------------


def test_el_amparo_es_de_la_titular_con_su_tratamiento_y_su_cedula():
    texto = {n.clave: n.texto for n in formulas.numerales(amparar(derechos=[DisposicionDerecho(derecho="salud")]), md())}["sustitutiva"]
    assert texto == f"AMPARAR el derecho fundamental a la salud de la señora {TITULAR}, identificada con cédula de ciudadanía {CC_TITULAR_PUNTOS}."
    assert "AGENTE" not in texto and "OFICIOS" not in texto


@pytest.mark.parametrize("sustitutiva", ["AMPARAR", "NEGAR", "IMPROCEDENTE", "CARENCIA_HECHO_SUPERADO", "CARENCIA_DANO_CONSUMADO", "CARENCIA_SOBREVINIENTE"])
@pytest.mark.parametrize("resultado", ["REVOCAR", "MODIFICAR"])
def test_ningun_numeral_nombra_al_agente(resultado, sustitutiva):
    decision = amparar(resultado=resultado, sustitutiva=sustitutiva, derechos=[DisposicionDerecho(derecho="salud"), DisposicionDerecho(derecho="vida digna", disposicion="NIEGA")])
    numerales = formulas.numerales(decision, md())
    assert any(TITULAR in n.texto for n in numerales)
    assert not any("LUCRECIA" in n.texto or "AGENTE" in n.texto for n in numerales)


def test_el_amparo_por_entidad_y_el_parcial_tambien_son_de_la_titular():
    decision = amparar(
        resultado="REVOCAR",
        derechos=[DisposicionDerecho(derecho="salud"), DisposicionDerecho(derecho="vida digna", disposicion="NIEGA")],
        frente_a=["Fuente Beta S.A."],
        pronunciamientos=[{"sentido": "IMPROCEDENTE", "frente_a": ["Operador Alfa S.A."]}],
    )
    texto = "\n".join(n.texto for n in formulas.numerales(decision, md(accionadas=["Fuente Beta S.A.", "Operador Alfa S.A."])))
    assert f"de la señora {TITULAR}" in texto and f"promovida por la señora {TITULAR}" in texto and f"solicitado por la señora {TITULAR}" in texto
    assert "LUCRECIA" not in texto


def test_el_encabezado_nombra_a_ambas_y_la_calidad_sigue_el_genero_elegido():
    fila = dict((c, v) for c, _, v in formulas.filas_encabezado(md(), None))["accionante"]
    assert fila == f"{AGENTE}, COMO AGENTE OFICIOSA DE {TITULAR}"
    fila_m = dict((c, v) for c, _, v in formulas.filas_encabezado(md(agente_oficioso_genero="m"), None))["accionante"]
    assert fila_m == f"{AGENTE}, COMO AGENTE OFICIOSO DE {TITULAR}"
    assert dict((c, v) for c, _, v in formulas.filas_encabezado(md(agente_oficioso_genero=None), None))["accionante"].endswith(f"COMO AGENTE OFICIOSO DE {TITULAR}")


def test_sin_agencia_el_encabezado_y_el_resuelve_no_cambian():
    m = sin_agencia()
    assert agencia.parte_actora(m) == m.accionante == AGENTE
    assert dict((c, v) for c, _, v in formulas.filas_encabezado(m, None))["accionante"] == AGENTE
    assert agencia.parte_actora(Metadatos()) is None
    assert Metadatos().para_el_modelo().keys() == {k for k in Metadatos.model_fields} - {"accionantes", "agente_oficioso", "agente_oficioso_genero"}


def test_los_metadatos_viajan_al_modelo_con_la_agencia_solo_cuando_se_confirmo():
    assert "agente_oficioso" not in sin_agencia(accionantes=[AGENTE, TITULAR]).para_el_modelo()
    assert "accionantes" not in md(accionantes=[AGENTE, TITULAR]).para_el_modelo()
    viaja = md().para_el_modelo()
    assert viaja["accionante"] == TITULAR and viaja["agente_oficioso"] == AGENTE and viaja["agente_oficioso_genero"] == "f"


# --- los demás documentos ----------------------------------------------------------------------------------------------


def test_el_auto_que_asume_nombra_al_agente_y_a_la_titular(tmp_path):
    datos = DatosAuto(fecha="2026-10-21", fecha_reparto="2026-10-20", accionante=TITULAR, accionada="Fuente Beta S.A.", agente_oficioso=AGENTE, agente_oficioso_genero="f")
    ruta = doc_auto.render_auto(md(), datos, Config(), tmp_path / "auto.docx")
    assert f"Accionante: {AGENTE}, como agente oficiosa de {TITULAR}" in [p.text for p in Document(str(ruta)).paragraphs]
    sin = doc_auto.render_auto(sin_agencia(), DatosAuto(fecha="2026-10-21", fecha_reparto="2026-10-20", accionante=AGENTE, accionada="Fuente Beta S.A."), Config(), tmp_path / "sin.docx")
    assert f"Accionante: {AGENTE}" in [p.text for p in Document(str(sin)).paragraphs]


def test_el_oficio_a_la_corte_nombra_a_ambas(tmp_path):
    textos = [p.text for p in Document(str(oficio.render_oficio(md(), "2026-10-21", Config(), tmp_path / "o.docx"))).paragraphs]
    assert f"Accionante: {AGENTE}, COMO AGENTE OFICIOSA DE {TITULAR}" in textos
    sin = [p.text for p in Document(str(oficio.render_oficio(sin_agencia(), "2026-10-21", Config(), tmp_path / "s.docx"))).paragraphs]
    assert f"Accionante: {AGENTE}" in sin


def test_el_correo_de_notificacion_y_el_de_compulsa(tmp_path):
    ing = Ingesta(documentos=[], metadatos=md(cui_1a="05001408801820260053000"))
    d = Document(str(correos.render_notificacion(md(), ing, Config(), None, tmp_path / "n.docx")))
    celdas = [c.text for t in d.tables for f in t.rows for c in f.cells]
    assert f"{AGENTE}, COMO AGENTE OFICIOSA DE {TITULAR}" in celdas
    decision = amparar(compulsa={"respecto_de": "la funcionaria encargada"})
    prosa = [p.text for p in Document(str(correos.render_compulsa(md(), decision, Config(), "003Fallo.docx", tmp_path / "c.docx"))).paragraphs]
    assert any(f"donde es accionante {TITULAR}." in p for p in prosa)
    assert not any("LUCRECIA" in p for p in prosa)


def test_el_fallo_y_el_informe_llevan_el_encabezado_con_agencia_y_el_pendiente(tmp_path):
    estado = construir_estado()
    estado["metadatos"] = md(accionadas=["BANCO EJEMPLO S.A."], vinculadas=["CLÍNICA MODELO S.A."]).model_dump(mode="json")
    fallo = lineas(render.render_fallo(estado, Config(), tmp_path / "fallo.docx"))
    assert any(f"{AGENTE}, COMO AGENTE OFICIOSA DE {TITULAR}" in x for x in fallo)
    resuelve = [x for x in fallo if x.startswith("SEGUNDO")]
    assert resuelve and TITULAR in resuelve[0] and "LUCRECIA" not in resuelve[0]
    pendiente = agencia.pendiente_de_firma(md())
    informe = lineas(render.render_informe(estado, Config(), tmp_path / "informe.docx", pendientes=[pendiente]))
    assert any(pendiente in x for x in informe)


def test_la_declaracion_de_uso_de_ia_registra_la_agencia_como_decision_humana(tmp_path):
    estado = construir_estado()
    estado["metadatos"] = md().model_dump(mode="json")
    con = lineas(render.render_declaracion_ia(estado, Config(), tmp_path / "con.docx"))
    assert any("Agencia oficiosa (agente y titular)" in x and "humano" in x and "La IA no la dedujo ni la aplicó" in x for x in con)
    assert any(x.startswith("Agencia oficiosa |") and AGENTE in x and TITULAR in x for x in con)
    assert any("identificación y tratamiento de la titular de los derechos" in x for x in con)
    sin_estado = construir_estado()
    sin = lineas(render.render_declaracion_ia(sin_estado, Config(), tmp_path / "sin.docx"))
    assert not any("Agencia oficiosa" in x for x in sin) and any("identificación y tratamiento del accionante" in x for x in sin)


def test_el_pendiente_de_firma_va_a_los_pendientes_del_informe_solo_con_agencia():
    decision = amparar()
    con = expediente._pendientes_fijos(decision, Ingesta(documentos=[], metadatos=md()), True, "2026-10-21")
    assert agencia.pendiente_de_firma(md()) in con
    sin = expediente._pendientes_fijos(decision, Ingesta(documentos=[], metadatos=sin_agencia()), True, "2026-10-21")
    assert not any("Agencia oficiosa" in x for x in sin)


# --- el agente también es una parte: no se cuela en los análisis que no pueden tener datos del caso ------------------------


def test_el_agente_cuenta_como_parte_accionante_para_apoderados_defensas_cotejo_y_lint():
    assert [(p.nombre, p.rol) for p in apoderados._partes_de(md()) if p.rol == "accionante"] == [(TITULAR, "accionante"), (AGENTE, "accionante")]
    anonima = defensas._sin_nombres(f"Dijo que {AGENTE} y {TITULAR} no probaron nada.", md(), Contestacion(entidad="Fuente Beta S.A.", texto="x"))
    assert "LUCRECIA" not in anonima and "VALERIA" not in anonima
    cons = _consideraciones_que_nombran(AGENTE)
    assert any("al agente oficioso" in m and AGENTE in m for m in lint.guardia_p3(cons, md()))
    assert lint.guardia_p3(_consideraciones_que_nombran("otra persona cualquiera"), md()) == []


def _consideraciones_que_nombran(nombre: str):
    from tutela2.models import BloqueLLM, ConsideracionesLLM

    return ConsideracionesLLM(procedibilidad=f"La acción de {nombre} cumple la subsidiariedad.", bloques=[BloqueLLM(titulo="Salud", reparo_ids=["R1"], texto="Texto doctrinal.")], citas=[])


def test_cotejo_de_accionadas_no_toma_al_agente_por_una_accionada():
    ing = Ingesta(documentos=[], metadatos=md(accionadas=["Fuente Beta S.A."]))
    modelo = AperturaLLM.model_validate({"metadatos": {"accionadas": ["Fuente Beta S.A.", AGENTE]}, "cronologia": [], "antecedentes_hechos": "x", "contestaciones": [], "sentencia_impugnada": "x", "impugnacion": "x", "reparos": []}).metadatos
    cotejo = entidades.cotejar_accionadas(ing, modelo)
    assert not cotejo.ampliada and [m for n, m in cotejo.de_mas if n == AGENTE] == [entidades.OTRA_PARTE]


# --- la cédula que imprime el RESUELVE es la de la titular --------------------------------------------------------------


def con_ident(texto: str, **kw) -> Metadatos:
    return md(accionante_identificacion=texto, **kw)


def test_la_cedula_de_la_titular_junto_a_su_nombre_se_conserva():
    m, avisos = agencia.identificacion_de_la_titular(con_ident(f"identificada con cédula de ciudadanía {CC_TITULAR_PUNTOS}"), ingesta_de())
    assert m.accionante_identificacion and avisos == []


def test_la_cedula_del_agente_no_se_imprime_como_la_de_la_titular():
    m, avisos = agencia.identificacion_de_la_titular(con_ident(f"identificada con cédula de ciudadanía {CC_AGENTE}"), ingesta_de())
    assert m.accionante_identificacion is None and m.accionante == TITULAR
    assert len(avisos) == 1 and CC_AGENTE in avisos[0] and "quien actúa como agente oficioso" in avisos[0] and "agréguela a mano" in avisos[0]


def test_una_cedula_que_no_consta_junto_a_la_titular_tampoco_se_imprime():
    m, avisos = agencia.identificacion_de_la_titular(con_ident("identificada con cédula de ciudadanía 99.888.777"), ingesta_de())
    assert m.accionante_identificacion is None and "no consta en los documentos junto al nombre de la titular" in avisos[0]


def test_la_cedula_junto_a_los_dos_nombres_se_descarta_por_prudencia():
    texto = f"{ACTA_DE_DOS}\nMi hija {TITULAR} y yo, {AGENTE}, c.c. {CC_TITULAR}."
    m, _ = agencia.identificacion_de_la_titular(con_ident(f"identificada con cédula de ciudadanía {CC_TITULAR}"), ingesta_de(texto))
    assert m.accionante_identificacion is None


def test_sin_numero_en_la_identificacion_o_sin_agencia_nada_cambia():
    solo_texto = con_ident("identificada con cédula de ciudadanía")
    assert agencia.identificacion_de_la_titular(solo_texto, ingesta_de()) == (solo_texto, [])
    ajena = sin_agencia(accionante_identificacion=f"identificada con cédula de ciudadanía {CC_AGENTE}")
    assert agencia.identificacion_de_la_titular(ajena, ingesta_de()) == (ajena, [])


def test_nombres_de_una_sola_palabra_no_permiten_atribuir_la_cedula():
    m, avisos = agencia.identificacion_de_la_titular(con_ident(f"identificada con cédula de ciudadanía {CC_TITULAR}", accionante="Valeria"), ingesta_de())
    assert m.accionante_identificacion is None and "no se pudo comprobar de quién es" in avisos[0]


def test_las_instrucciones_al_modelo_nombran_a_los_dos_y_prohiben_la_cedula_del_agente():
    apertura = agencia.instrucciones_para_el_modelo(md(), "apertura")
    assert f"{AGENTE} presentó esta tutela como agente oficiosa de {TITULAR}" in apertura
    assert f"la cédula de {AGENTE} no puede ir en `accionante_identificacion`" in apertura
    caso = agencia.instrucciones_para_el_modelo(md(agente_oficioso_genero="m"), "caso_concreto")
    assert "agente oficioso de" in caso and TITULAR in caso


# --- de punta a punta con el proveedor falso ---------------------------------------------------------------------------


class Cliente(llm.FakeClient):
    """El proveedor falso con una lectura de la apertura escrita a mano: el modelo se equivoca y pone la cédula del agente."""

    def __init__(self, identificacion: str):
        super().__init__()
        self.identificacion = identificacion

    def _apertura(self, secs):
        ap = super()._apertura(secs)
        ap.metadatos.accionante_identificacion = self.identificacion
        ap.metadatos.accionante_tratamiento = "la señora"
        return ap


def preparar(tmp_path, monkeypatch, identificacion: str = f"identificada con cédula de ciudadanía {CC_TITULAR}"):
    def ajustar(ing):
        ing.documentos = [d for d in ing.documentos if d.rol != "acta_reparto_2a"] + [doc_acta()]
        ing.metadatos = ing.metadatos.model_copy(update={"accionante": AGENTE, "accionantes": [AGENTE, TITULAR], "accionante_tratamiento": "la señora"})

    carpeta = _caso(tmp_path, monkeypatch, con_acta=False, ajustar=ajustar)
    cliente = Cliente(identificacion)
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    return carpeta, cliente


def confirmar(carpeta):
    respuesta = api.revisar(carpeta, auto={"accionante": TITULAR, "agente_oficioso": AGENTE, "agente_oficioso_genero": "f"})
    assert respuesta["ok"], respuesta
    return respuesta


def parrafos_del_fallo(carpeta) -> list[str]:
    return [p.text for p in Document(str(carpeta / "salidas" / FALLO_DOCX)).paragraphs] + [
        c.text for t in Document(str(carpeta / "salidas" / FALLO_DOCX)).tables for f in t.rows for c in f.cells
    ]


def test_sin_confirmar_la_alerta_se_queda_y_el_amparo_sigue_siendo_del_primer_accionante(tmp_path, monkeypatch):
    carpeta, _ = preparar(tmp_path, monkeypatch)
    resumen = api.nuevo(carpeta)["resumen"]
    assert resumen["metadatos"]["accionantes"] == [AGENTE, TITULAR] and resumen["metadatos"]["agente_oficioso"] is None
    assert resumen["auto"]["accionante"] == AGENTE and not {"agente_oficioso", "agente_oficioso_genero"} & set(resumen["auto"])


def test_confirmada_la_agencia_el_estado_el_fallo_y_los_documentos_son_de_la_titular(tmp_path, monkeypatch):
    carpeta, cliente = preparar(tmp_path, monkeypatch)
    api.nuevo(carpeta)
    revision = confirmar(carpeta)
    resumen = revision["resumen"] if "resumen" in revision else revision["ingesta"]
    assert resumen["metadatos"]["accionante"] == TITULAR and resumen["metadatos"]["agente_oficioso"] == AGENTE
    assert resumen["auto"]["accionante"] == TITULAR and resumen["auto"]["agente_oficioso"] == AGENTE and resumen["auto"]["agente_oficioso_genero"] == "f"
    assert any("Agencia oficiosa confirmada en Documentos" in a for a in resumen["alertas"])
    assert not any(agencia.es_alerta_de_deteccion(a) for a in resumen["alertas"])

    estado = api.iniciar(carpeta)
    assert estado["ok"], estado
    apertura = next(u for n, u in cliente.llamadas if n == "apertura")
    assert "=== AGENCIA OFICIOSA ===" in apertura and f"{AGENTE} presentó esta tutela como agente oficiosa de {TITULAR}" in apertura
    assert '"agente_oficioso": "LUCRECIA AGENTE PRUEBA"' in apertura and '"accionantes"' not in apertura
    metadatos = estado["resumen"]["metadatos"]
    assert (metadatos["accionante"], metadatos["agente_oficioso"]) == (TITULAR, AGENTE)
    assert any("Agencia oficiosa confirmada" in a for a in estado["resumen"]["alertas"]["ingesta"])

    decision = {**DECISION, "resultado": "MODIFICAR", "sustitutiva": "AMPARAR", "derechos": [{"derecho": "salud", "disposicion": "AMPARA"}], "ordenes": [{"destinatario": "Entidad Prestadora Uno", "conducta": "autorice el procedimiento ordenado"}]}
    final = api.decidir(carpeta, decision)
    assert final["ok"] and final["estado"] == "terminado", final["error"]

    fallo = parrafos_del_fallo(carpeta)
    assert any(f"{AGENTE}, COMO AGENTE OFICIOSA DE {TITULAR}" in x for x in fallo)
    segundo = next(x for x in fallo if x.startswith("SEGUNDO"))
    assert f"de la señora {TITULAR}, identificada con cédula de ciudadanía" in segundo and "LUCRECIA" not in segundo
    assert CC_AGENTE not in "\n".join(fallo)

    por_radicar = [p.text for p in Document(str(carpeta / "salidas" / "por_radicar" / "OficioRemiteCorteConstitucional.docx")).paragraphs]
    assert f"Accionante: {AGENTE}, COMO AGENTE OFICIOSA DE {TITULAR}" in por_radicar
    auto = [p.text for p in Document(str(carpeta / "salidas" / "02SegundaInstancia" / "C01Principal" / "002AutoAsumeSegunda202600001.docx")).paragraphs]
    assert f"Accionante: {AGENTE}, como agente oficiosa de {TITULAR}" in auto
    informe = lineas(carpeta / "salidas" / "trabajo" / "informe_verificacion.docx")
    assert any(agencia.pendiente_de_firma(Metadatos.model_validate(metadatos)) in x for x in informe)
    declaracion = lineas(carpeta / "salidas" / "trabajo" / "declaracion_ia.docx")
    assert any("Agencia oficiosa (agente y titular)" in x for x in declaracion)
    assert any("=== AGENCIA OFICIOSA ===" in x or "AGENCIA OFICIOSA" in x for x in declaracion)


def test_si_el_modelo_pone_la_cedula_del_agente_el_resuelve_sale_sin_cedula_y_con_aviso(tmp_path, monkeypatch):
    carpeta, _ = preparar(tmp_path, monkeypatch, identificacion=f"identificada con cédula de ciudadanía {CC_AGENTE}")
    api.nuevo(carpeta)
    confirmar(carpeta)
    estado = api.iniciar(carpeta)
    assert estado["ok"]
    assert estado["resumen"]["metadatos"]["accionante_identificacion"] is None
    assert estado["resumen"]["apertura"]["metadatos"]["accionante_identificacion"] == ""
    vista_previa = decision_vista.decision_vista({**DECISION, "resultado": "MODIFICAR", "derechos": [{"derecho": "salud", "disposicion": "AMPARA"}]}, decision_vista.metadatos_del_caso(carpeta))
    assert CC_AGENTE not in json.dumps(vista_previa["numerales"], ensure_ascii=False)
    assert any("no se imprimió la identificación" in a and CC_AGENTE in a for a in estado["resumen"]["alertas"]["ingesta"])
    final = api.decidir(carpeta, {**DECISION, "resultado": "MODIFICAR", "derechos": [{"derecho": "salud", "disposicion": "AMPARA"}]})
    assert final["ok"], final["error"]
    segundo = next(x for x in parrafos_del_fallo(carpeta) if x.startswith("SEGUNDO"))
    assert f"de la señora {TITULAR}." in segundo and CC_AGENTE not in segundo and "cédula" not in segundo


def test_un_auto_rechazado_no_cambia_nada_y_explica_el_campo(tmp_path, monkeypatch):
    carpeta, _ = preparar(tmp_path, monkeypatch)
    api.nuevo(carpeta)
    r = api.revisar(carpeta, auto={"agente_oficioso": AGENTE, "agente_oficioso_genero": "f"})
    assert r["ok"] is False and {e["campo"] for e in r["errores"]} == {"auto.accionante"}
    assert not (carpeta / "auto.json").exists()


def test_quitar_la_agencia_devuelve_el_encabezado_de_antes(tmp_path, monkeypatch):
    carpeta, _ = preparar(tmp_path, monkeypatch)
    api.nuevo(carpeta)
    confirmar(carpeta)
    r = api.revisar(carpeta, auto={"agente_oficioso": None})
    assert r["ok"]
    resumen = r.get("resumen") or r["ingesta"]
    assert resumen["metadatos"]["agente_oficioso"] is None and "agente_oficioso" not in resumen["auto"] and "agente_oficioso_genero" not in resumen["auto"]
    assert resumen["metadatos"]["accionante"] == TITULAR
    assert not any("Agencia oficiosa confirmada" in a for a in resumen["alertas"])


def test_la_huella_de_la_apertura_sin_agencia_no_cambia(tmp_path, monkeypatch):
    """El mensaje al modelo de un caso sin agencia es el de siempre: ni secciones ni claves nuevas."""
    carpeta = _caso(tmp_path, monkeypatch, con_acta=False)
    cliente = llm.FakeClient()
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    api.nuevo(carpeta)
    api.iniciar(carpeta)
    apertura = llm.leer_secciones(next(u for n, u in cliente.llamadas if n == "apertura"))
    assert set(apertura) == {"DOCUMENTOS", "METADATOS", "EXTENSION"}
    assert json.loads(apertura["METADATOS"]).keys() == set(Metadatos.model_fields) - {"accionantes", "agente_oficioso", "agente_oficioso_genero"}


def test_el_auto_json_de_un_caso_sin_agencia_no_lleva_los_campos_nuevos(tmp_path, monkeypatch):
    carpeta, _ = preparar(tmp_path, monkeypatch)
    api.nuevo(carpeta)
    assert api.revisar(carpeta, auto={"firmante": "Ana Pérez"})["ok"]
    assert set(json.loads((carpeta / "auto.json").read_text(encoding="utf-8"))) == set(DatosAuto.model_fields) - {"accionada_revisada", "agente_oficioso", "agente_oficioso_genero"}
    confirmar(carpeta)
    guardado = json.loads((carpeta / "auto.json").read_text(encoding="utf-8"))
    assert guardado["agente_oficioso"] == AGENTE and guardado["agente_oficioso_genero"] == "f" and guardado["accionante"] == TITULAR


@pytest.mark.parametrize("auto", [{"agente_oficioso_genero": "x"}, {"agente_oficioso": 12}], ids=["calidad desconocida", "agente que no es texto"])
def test_una_agencia_mal_formada_se_rechaza_sin_guardar_nada(tmp_path, monkeypatch, auto):
    carpeta, _ = preparar(tmp_path, monkeypatch)
    api.nuevo(carpeta)
    r = api.revisar(carpeta, auto={"accionante": TITULAR, "agente_oficioso": AGENTE, **auto})
    assert r["ok"] is False and "Datos del auto no válidos" in r["error"]
    assert not (carpeta / "auto.json").exists()
