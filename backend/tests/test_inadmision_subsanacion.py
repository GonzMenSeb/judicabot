"""#268: el auto inadmisorio y la subsanación del accionante tienen rol propio.

Documentos sintéticos (partes y radicado inventados) con el proveedor falso. Que el modelo real cuente bien la inadmisión y su
corrección a partir de lo que recibe no se puede comprobar aquí: solo qué recibe, con qué rol, y que el código avisa si lo que
escribió ignora el auto o la subsanación.
"""

from __future__ import annotations

from typing import get_args

import pytest
from test_clasificar import CUI, ESCRITO, JUZGADO_DE, PERSONA_DE, correo_de_escritorio, doc, rol
from test_ingest import ADMISORIO, FALLO, IMPUGNACION, P1, escribir
from test_jev_roles import choice

from tutela2 import api, contexto_documentos, graph, ingest, lint, prompts
from tutela2.clasificar import EVIDENCIA_SIN_ROL, clasificar, inadmite
from tutela2.config import Config, JevConfig
from tutela2.jev import FakeJev
from tutela2.jev_roles import ROLES_JEV, DESCRIPCIONES_ROL, pregunta_rol, segunda_opinion
from tutela2.llm import FakeClient
from tutela2.models import AperturaLLM, Ingesta, MetadatosLLM, Rol

pytestmark = pytest.mark.usefixtures("dataset_sintetico")

AUTO_INADMISORIO = (
    "JUZGADO TREINTA Y TRES PENAL MUNICIPAL CON FUNCIÓN DE CONTROL DE GARANTÍAS\n"
    f"Medellín, nueve (9) de febrero de dos mil veintisiete (2027)\nRadicado: {CUI}\nAUTO\n"
    "Se recibió la acción de tutela instaurada por MARIA PRUEBA contra ENTIDAD PRUEBA S.A. El escrito no está firmado ni trae los "
    "datos de identidad de la accionante. Por lo anterior SE INADMITE la acción de tutela y se concede el término de tres (3) días "
    "para que la subsane, so pena de rechazo.\nNotifíquese y cúmplase.\nJUEZ"
)
SUBSANACION = (
    "Medellín, 11 de febrero de 2027\nSeñor\nJUEZ TREINTA Y TRES PENAL MUNICIPAL\nE.S.D.\n"
    "REFERENCIA: ACCIÓN DE TUTELA RAD. 2027-00001\nASUNTO: SUBSANACIÓN DEL ESCRITO DE TUTELA\n"
    "Yo, MARIA PRUEBA, identificada con cédula de ciudadanía 43.123.456 de Medellín, firmo el escrito de tutela y aporto mis datos "
    "de identidad y de contacto.\nAtentamente,\n[firma]\nMARIA PRUEBA\nC.C. 43.123.456\nCarrera 1 No. 2-3, Medellín\nmaria@correo.com"
)
HECHOS = "El escrito se firma ahora y no cambia lo narrado: la entidad no resolvió la solicitud de la accionante. " * 30


def inadmisorio_largo() -> str:
    paginas = [AUTO_INADMISORIO.rsplit("Notifíquese", 1)[0] + HECHOS] + [HECHOS] * 4 + ["Notifíquese y cúmplase.\nJUEZ"]
    return "\f".join(paginas)


@pytest.mark.parametrize(
    "texto,evidencia",
    [
        (AUTO_INADMISORIO, "SE INADMITE"),
        ("Constancia: la tutela fue recibida. JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. SE INADMITE la acción de tutela; subsane en tres días.", "SE INADMITE"),
        ("JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. Inadmítase la acción de tutela por falta de firma. Notifíquese.", "Inadmítase"),
    ],
)
def test_el_auto_que_inadmite_es_auto_inadmisorio_y_cita_el_verbo(texto, evidencia):
    r, ev = clasificar(doc(texto))
    assert r == "auto_inadmisorio" and evidencia.lower() in ev.lower()


def test_el_rechazo_no_es_inadmision():
    assert rol("JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. Se rechaza la acción de tutela por improcedente. Notifíquese.") == "otro"


def test_un_auto_admisorio_tras_la_inadmision_sigue_siendo_admisorio():
    asume = "Constancia: luego de inadmitirse la acción de tutela, fue subsanada. JUZGADO TREINTA Y CUATRO PENAL MUNICIPAL Medellín. SE ADMITE la acción de tutela."
    assert rol(asume) == "auto_admisorio"


@pytest.mark.parametrize(
    "texto",
    [
        SUBSANACION,
        "SUBSANACIÓN\nSeñor Juez. Yo, MARIA PRUEBA, firmo la tutela y anexo copia de mi cédula.\nC.C. 43.123.456",
        "Señor Juez E.S.D. Radicado 2027-00001. En cumplimiento del auto del 9 de febrero de 2027 mediante el cual se inadmitió la "
        "acción de tutela, allego copia de mi cédula y firmo el escrito.\nMARIA PRUEBA\nC.C. 43.123.456",
        "Señor Juez E.S.D. Radicado 2027-00001. Subsano la acción de tutela que el despacho inadmitió: firmo y anexo mi identificación.",
        "Señor Juez E.S.D. Me permito subsanar la acción de tutela inadmitida por el auto del 9 de febrero de 2027, firmando el escrito.",
    ],
)
def test_la_subsanacion_del_accionante_es_subsanacion(texto):
    assert rol(texto) == "subsanacion"


def test_la_subsanacion_que_repite_el_titulo_de_tutela_y_el_radicado_no_es_escrito_ni_contestacion():
    r, ev = clasificar(doc(SUBSANACION + "\nHECHOS\n1. Lo narrado no cambia.\nPRETENSIONES\nSolicito se tutelen mis derechos."))
    assert r == "subsanacion" and "SUBSANACIÓN" in ev.upper()


@pytest.mark.parametrize(
    "asunto,cuerpo",
    [
        ("Subsanación tutela 2027-00001", "Adjunto el escrito firmado.\nMARIA PRUEBA\nC.C. 43.123.456\nCarrera 1 No. 2-3"),
        ("RE: Auto inadmisorio tutela 2027-00001", "Adjunto el escrito firmado y copia de mi cédula.\nMARIA PRUEBA\nC.C. 43.123.456"),
        ("RE: Tutela 2027-00001", "En cumplimiento del auto del 9 de febrero que inadmitió la tutela me permito subsanar firmando el escrito."),
    ],
)
@pytest.mark.parametrize("orden", ["outlook", "thunderbird"])
def test_el_correo_del_accionante_que_subsana_no_queda_como_correo(asunto, cuerpo, orden):
    assert rol(correo_de_escritorio(PERSONA_DE, asunto, cuerpo, para=JUZGADO_DE, orden=orden)) == "subsanacion"


def test_el_correo_del_juzgado_que_notifica_la_inadmision_sigue_siendo_notificacion():
    texto = correo_de_escritorio(JUZGADO_DE, "AUTO INADMISORIO TUTELA 2027-00001", "Se notifica el auto del 9 de febrero.", para="maria@correo.com")
    assert rol(texto) == "notificacion"


def test_un_correo_corriente_sigue_siendo_correo():
    assert rol(correo_de_escritorio(PERSONA_DE, "Consulta sobre mi caso", "¿Cómo va el trámite?", para=JUZGADO_DE)) == "correo"


@pytest.mark.parametrize(
    "texto,esperado",
    [
        (
            "Contestación a la acción de tutela. Señor Juez E.S.D. Radicado 2027-00001. Subsanamos la falla de la plataforma y hoy "
            "funciona. HECHOS 1. Es cierto. Solicito negar el amparo.",
            "contestacion",
        ),
        (ESCRITO.replace("HECHOS", "HECHOS\n0. En 2025 el juzgado inadmitió mi tutela anterior y la subsané en término."), "escrito_tutela"),
    ],
    ids=["contestacion_que_subsana_su_sistema", "tutela_que_cuenta_una_inadmision_anterior"],
)
def test_lo_que_solo_menciona_la_subsanacion_o_la_inadmision_conserva_su_rol(texto, esperado):
    assert rol(texto) == esperado


@pytest.mark.parametrize(
    "texto,esperado",
    [
        (
            "Contestación a la acción de tutela. Señor Juez E.S.D. Radicado 2027-00001. El juzgado inadmitió la tutela y la accionante "
            "la subsanó y allegó subsanación el 11 de febrero. HECHOS 1. Es cierto. Solicito negar el amparo.",
            "contestacion",
        ),
        (ADMISORIO.replace("SE ADMITE", "La accionante subsanó la tutela inadmitida y allegó subsanación. SE ADMITE"), "auto_admisorio"),
    ],
    ids=["contestacion_que_cuenta_la_subsanacion_de_otro", "admisorio_que_cuenta_que_la_accionante_subsano"],
)
def test_la_tercera_persona_que_cuenta_una_subsanacion_no_la_convierte_en_subsanacion(texto, esperado):
    assert rol(texto) == esperado


def test_la_pista_del_nombre_sin_texto_usa_los_roles_nuevos():
    assert clasificar(doc("", "003AutoInadmisorio.pdf"))[0] == "auto_inadmisorio"
    assert clasificar(doc("", "004SubsanacionTutela.pdf"))[0] == "subsanacion"
    assert clasificar(doc("", "005AutoAdmisorio.pdf"))[0] == "auto_admisorio"


def test_inadmite_distingue_al_juzgado_que_inadmite_del_escrito_que_lo_cuenta():
    assert inadmite(doc(AUTO_INADMISORIO)) and inadmite(doc(inadmisorio_largo()))
    assert not inadmite(doc(SUBSANACION)) and not inadmite(doc(ESCRITO)) and not inadmite(doc(ADMISORIO))


def test_los_roles_nuevos_son_aditivos_y_los_viejos_siguen_siendo_los_mismos():
    roles = get_args(Rol)
    viejos = (
        "acta_reparto_1a acta_reparto_2a escrito_tutela auto_admisorio auto_vinculacion contestacion fallo_a_quo impugnacion "
        "auto_concede_impugnacion notificacion correo memorial indice anexo producto_despacho otro"
    ).split()
    assert [r for r in roles if r not in ("subsanacion", "auto_inadmisorio")] == viejos
    assert set(ingest.ETIQUETAS_ROL) == set(roles)
    assert ingest.ETIQUETAS_ROL["subsanacion"] == "Subsanación" and ingest.ETIQUETAS_ROL["auto_inadmisorio"] == "Auto inadmisorio"


def test_jev_recibe_los_dos_roles_en_la_misma_pregunta_cerrada_y_puede_proponerlos():
    pregunta = pregunta_rol()
    assert list(pregunta) == ["rol"] and pregunta["rol"]["type"] == "choice"
    criterios = pregunta["rol"]["criteria"]
    assert tuple(criterios) == ROLES_JEV and ROLES_JEV[-1] == "otro"
    assert {"subsanacion", "auto_inadmisorio"} <= set(criterios)
    assert "inadmit" in criterios["auto_inadmisorio"].lower() or "inadmite" in criterios["auto_inadmisorio"].lower()
    assert "no es el auto que la admite" in criterios["auto_inadmisorio"] and "no el que la inadmite" in criterios["auto_admisorio"]
    assert "responde a un auto inadmisorio" in criterios["subsanacion"]
    assert all(DESCRIPCIONES_ROL[r].strip() for r in ROLES_JEV)
    for propuesto in ("subsanacion", "auto_inadmisorio"):
        opiniones, alertas = segunda_opinion([doc(SUBSANACION)], FakeJev(choice(propuesto)), Config(jev=JevConfig(modo="sombra")))
        assert [o.rol for o in opiniones] == [propuesto] and alertas == []


def caso_con_inadmision(tmp_path, *, con_admisorio: bool = True, largo: bool = False):
    escribir(tmp_path, P1 + "002EscritoTutela.txt", ESCRITO + "\f" + HECHOS)
    escribir(tmp_path, P1 + "003AutoInadmisorio.txt", inadmisorio_largo() if largo else AUTO_INADMISORIO)
    escribir(tmp_path, P1 + "004Subsanacion.txt", SUBSANACION)
    if con_admisorio:
        escribir(tmp_path, P1 + "005AutoAdmisorio.txt", ADMISORIO)
    escribir(tmp_path, P1 + "006Fallo.txt", FALLO)
    escribir(tmp_path, P1 + "007Correo.txt", IMPUGNACION)
    return tmp_path


def test_el_expediente_con_inadmision_lee_los_dos_roles_y_la_fecha_de_admision_es_la_del_admisorio(tmp_path):
    ing = ingest.ingerir(caso_con_inadmision(tmp_path), Config())
    por_nombre = {d.nombre: d for d in ing.documentos}
    assert por_nombre["003AutoInadmisorio.txt"].rol == "auto_inadmisorio" and por_nombre["003AutoInadmisorio.txt"].rol_origen == "contenido"
    assert por_nombre["004Subsanacion.txt"].rol == "subsanacion"
    assert por_nombre["002EscritoTutela.txt"].rol == "escrito_tutela" and por_nombre["005AutoAdmisorio.txt"].rol == "auto_admisorio"
    assert ing.metadatos.fechas.admision == "2027-02-23"
    assert ing.faltantes == [] and "auto_admisorio" not in ing.esperados_faltantes
    assert not any("más de un documento" in a for a in ing.alertas)


def test_sin_auto_admisorio_el_inadmisorio_no_lo_reemplaza_en_faltan_documentos(tmp_path):
    ing = ingest.ingerir(caso_con_inadmision(tmp_path, con_admisorio=False), Config())
    assert "auto_admisorio" in ing.esperados_faltantes
    assert ing.metadatos.fechas.admision is None


def test_el_modelo_recibe_el_auto_inadmisorio_y_la_subsanacion_con_su_rol(tmp_path):
    ing = ingest.ingerir(caso_con_inadmision(tmp_path), Config())
    cabeceras = [l for l in contexto_documentos.apertura(ing, 120_000).texto.splitlines() if l.startswith("### DOC")]
    assert any("| auto_inadmisorio | 003AutoInadmisorio.txt" in c for c in cabeceras)
    assert any("| subsanacion | 004Subsanacion.txt" in c for c in cabeceras)
    cfg = Config(max_chars_documentos_caso=150_000, max_chars_documento=100_000)
    caso = [l for l in contexto_documentos.caso_concreto(ing, cfg).texto.splitlines() if l.startswith("### DOC")]
    assert any("| subsanacion |" in c for c in caso) and not any("auto_inadmisorio" in c for c in caso)
    assert [c.split(" | ")[1] for c in caso].index("escrito_tutela") < [c.split(" | ")[1] for c in caso].index("subsanacion")


def test_el_prompt_de_apertura_nombra_los_dos_roles_tal_como_llegan_en_el_encabezado_del_documento():
    prompt = prompts.prompt_default("apertura")
    for nuevo in ("auto_inadmisorio", "subsanacion"):
        assert nuevo in get_args(Rol) and f"`{nuevo}`" in prompt


def apertura_con(antecedentes: str) -> AperturaLLM:
    return AperturaLLM(
        metadatos=MetadatosLLM(), cronologia=[], antecedentes_hechos=antecedentes, contestaciones=[], sentencia_impugnada="s", impugnacion="i", reparos=[]
    )


def test_los_antecedentes_que_ignoran_la_inadmision_y_la_subsanacion_dejan_una_alerta_por_cada_una(tmp_path):
    ing = ingest.ingerir(caso_con_inadmision(tmp_path), Config())
    avisos = lint.inadmision_en_antecedentes(apertura_con("La accionante presentó la tutela y el juzgado la admitió el 23 de febrero."), ing)
    assert len(avisos) == 2 and all(a.startswith(lint.ALERTA) for a in avisos)
    assert "003AutoInadmisorio.txt" in avisos[0] and "inadmitió" in avisos[0]
    assert "004Subsanacion.txt" in avisos[1] and "corrigió o completó" in avisos[1]


def test_los_antecedentes_que_cuentan_la_inadmision_y_su_correccion_no_dejan_alerta(tmp_path):
    ing = ingest.ingerir(caso_con_inadmision(tmp_path), Config())
    cuenta = "El juzgado inadmitió la tutela por falta de firma y la accionante la subsanó el 11 de febrero; luego se admitió."
    assert lint.inadmision_en_antecedentes(apertura_con(cuenta), ing) == []
    solo_inadmision = lint.inadmision_en_antecedentes(apertura_con("El juzgado inadmitió la tutela y se admitió después."), ing)
    assert len(solo_inadmision) == 1 and "subsanación" in solo_inadmision[0]


def test_sin_esos_documentos_o_con_ellos_ajenos_o_ruido_no_hay_alerta(tmp_path):
    ing = ingest.ingerir(caso_con_inadmision(tmp_path), Config())
    sin = Ingesta(documentos=[d for d in ing.documentos if d.rol not in ("auto_inadmisorio", "subsanacion")], metadatos=ing.metadatos)
    assert lint.inadmision_en_antecedentes(apertura_con("a"), sin) == []
    ajenos = ing.model_copy(update={"docs_ajenos": [d.doc_id for d in ing.documentos if d.rol in ("auto_inadmisorio", "subsanacion")]})
    assert lint.inadmision_en_antecedentes(apertura_con("a"), ajenos) == []


def test_el_nodo_de_validacion_suma_la_alerta_y_no_bloquea(tmp_path):
    cfg = Config()
    ing = ingest.ingerir(caso_con_inadmision(tmp_path), cfg)
    entrada = graph.estado_inicial(None, cfg, ing)
    entrada["caso_dir"] = "caso"
    estado = {**entrada, **graph.nodo_apertura(entrada, cfg, FakeClient())}
    r = graph.nodo_validar_apertura(estado, cfg)
    assert any("auto inadmisorio" in a and a.startswith(lint.ALERTA) for a in r["alertas"]["apertura"])
    assert not any("auto inadmisorio" in e for e in r["errores"])


RELLENO = Config(jev=JevConfig(modo="relleno"))


def responde_por_nombre(rol_propuesto: str, confianza: float = 0.97):
    return FakeJev(lambda estado, preguntas: choice(rol_propuesto, confianza))


def test_jev_no_vuelve_admisorio_en_silencio_a_un_auto_que_inadmite_y_el_juez_ve_la_discrepancia(tmp_path):
    caso = caso_con_inadmision(tmp_path)
    ing = ingest.ingerir(caso, RELLENO, jev=responde_por_nombre("auto_admisorio"))
    d = next(x for x in ing.documentos if x.nombre == "003AutoInadmisorio.txt")
    assert (d.rol, d.rol_origen, d.jev_rol) == ("auto_inadmisorio", "contenido", "auto_admisorio")
    assert ing.metadatos.fechas.admision == "2027-02-23"
    alertas = [a for a in ingest.alertas_jev(ing.documentos) if "003AutoInadmisorio.txt" in a]
    assert len(alertas) == 1 and "Auto admisorio" in alertas[0] and "Auto inadmisorio" in alertas[0] and "Aceptar" in alertas[0]


def test_en_modo_relleno_un_inadmisorio_que_el_codigo_no_reconoce_tampoco_se_rellena_como_admisorio(tmp_path):
    caso = caso_con_inadmision(tmp_path, largo=True)
    ing = ingest.ingerir(caso, RELLENO, jev=responde_por_nombre("auto_admisorio"))
    d = next(x for x in ing.documentos if x.nombre == "003AutoInadmisorio.txt")
    assert (d.rol, d.rol_origen, d.evidencia.startswith(EVIDENCIA_SIN_ROL)) == ("otro", "contenido", True)
    assert "No se rellena" in d.evidencia and "inadmite" in d.evidencia
    assert ing.metadatos.fechas.admision == "2027-02-23"


def test_el_relleno_si_acepta_el_rol_correcto_del_mismo_documento(tmp_path):
    caso = caso_con_inadmision(tmp_path, largo=True)
    ing = ingest.ingerir(caso, RELLENO, jev=responde_por_nombre("auto_inadmisorio"))
    d = next(x for x in ing.documentos if x.nombre == "003AutoInadmisorio.txt")
    assert (d.rol, d.rol_origen) == ("auto_inadmisorio", "jev")


@pytest.mark.parametrize("nuevo", ["subsanacion", "auto_inadmisorio"])
def test_el_rol_fijado_a_mano_a_uno_de_los_roles_nuevos_se_acepta_y_se_conserva(tmp_path, nuevo):
    caso = caso_con_inadmision(tmp_path)
    api.nuevo(caso)
    correo = next(d for d in ingest.ingerir(caso, Config()).documentos if d.nombre == "007Correo.txt")
    r = api.revisar(caso, roles={correo.doc_id: nuevo})
    assert r["ok"] is True
    guardado = next(d for d in api._cargar_ingesta(caso).documentos if d.doc_id == correo.doc_id)
    assert (guardado.rol, guardado.rol_origen) == (nuevo, "usuario")


def test_un_caso_guardado_con_los_roles_viejos_se_lee_igual():
    viejo = {
        "documentos": [
            {"doc_id": "1a-001", "ruta": "a.pdf", "nombre": "a.pdf", "instancia": "1a", "rol": "otro", "sha256": "x", "paginas": [{"n": 1, "texto": "t"}]},
            {"doc_id": "1a-002", "ruta": "b.pdf", "nombre": "b.pdf", "instancia": "1a", "rol": "correo", "sha256": "y", "paginas": [{"n": 1, "texto": "t"}]},
        ]
    }
    ing = Ingesta.model_validate(viejo)
    assert [d.rol for d in ing.documentos] == ["otro", "correo"]
    assert [ingest.ETIQUETAS_ROL[d.rol] for d in ing.documentos] == ["Otro", "Correo"]
