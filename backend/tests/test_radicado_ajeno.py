from __future__ import annotations

import pytest
from test_ingest import ACTA, CUI, OTRO_CUI, P1, caso_sintetico, escribir, por_nombre

from tutela2 import api, contexto_documentos, ingest
from tutela2.config import Config
from tutela2.ingest import ingerir, reaplicar, texto_para_llm
from tutela2.models import Ingesta

MISMO_JUZGADO = "05001408803320270099900"
OTRO_JUZGADO = "05001408800920270099900"
EN_ELLA = "Accionante: PEDRO OTROPARTE contra OTRA EPS DE PRUEBA"


def memorial(encabezado: str, cuerpo: str = "", partes: str = EN_ELLA) -> str:
    return (
        f"JUZGADO TREINTA Y TRES PENAL MUNICIPAL DE MEDELLÍN\n{encabezado}\n{partes}\n"
        f"MEMORIAL DE CUMPLIMIENTO\nSolicito que se tenga por cumplido el fallo.\n{cuerpo}\n" + "texto del memorial " * 30
    )


def en_tres_paginas(primera: str, ultima: str) -> str:
    """El memorial en su primera página y, tras una página de relleno, el texto que queda fuera del encabezado."""
    return "\f".join([primera, "página intermedia del memorial " * 40, ultima])


def caso(tmp_path, **memoriales: str):
    caso_sintetico(tmp_path)
    for nombre, texto in memoriales.items():
        escribir(tmp_path, P1 + f"04{nombre}.txt", texto)
    return ingerir(tmp_path, Config())


def estado(ing: Ingesta, nombre: str) -> str:
    d = por_nombre(ing, f"04{nombre}.txt")
    return "ajeno" if d.doc_id in ing.docs_ajenos else "revisar" if d.doc_id in ing.docs_revisar else "propio"


def en_contexto(ing: Ingesta, nombre: str) -> bool:
    return f"### DOC {por_nombre(ing, f'04{nombre}.txt').doc_id} " in texto_para_llm(ing, max_chars=500_000)


def alertas(ing: Ingesta, nombre: str) -> list[str]:
    d = por_nombre(ing, f"04{nombre}.txt")
    return [a for a in ing.alertas if a.startswith(f"{d.doc_id} ")]


# --- un memorial de otro radicado del mismo juzgado ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "encabezado,esperado",
    [
        (f"Radicado {MISMO_JUZGADO}", MISMO_JUZGADO),
        (f"RAD. 05001 40 88 033 2027 00999 00", MISMO_JUZGADO),
        ("Rad. No 2027-00999", "2027-00999"),
        ("Radicado: 2027-00999-00", "2027-00999"),
        ("RAD 2027/00999", "2027-00999"),
        ("Expediente No. 2027 00999", "2027-00999"),
        ("Ref. T-2027-00999", "2027-00999"),
    ],
)
def test_un_memorial_de_otro_radicado_del_mismo_juzgado_es_ajeno_aunque_nombre_al_juzgado(tmp_path, encabezado, esperado):
    ing = caso(tmp_path, Ajeno=memorial(encabezado))
    d = por_nombre(ing, "04Ajeno.txt")
    assert d.rol == "memorial" and estado(ing, "Ajeno") == "ajeno"
    assert not en_contexto(ing, "Ajeno") and "PEDRO OTROPARTE" not in texto_para_llm(ing, max_chars=500_000)
    [alerta] = alertas(ing, "Ajeno")
    assert "04Ajeno.txt" in alerta and esperado in alerta and "no se entrega al modelo" in alerta and "No es ajeno: conservar" in alerta
    assert d.motivo_pertenencia == alerta.split(": ", 1)[1]


def test_el_motivo_del_documento_ajeno_llega_al_resumen_de_la_api(tmp_path):
    ing = caso(tmp_path, Ajeno=memorial(f"Radicado {MISMO_JUZGADO}"), Propio=memorial(f"Radicado {CUI}", partes="Accionante: MARIA PRUEBA UNO"))
    filas = {f["nombre"]: f for f in api._resumen_ingesta(tmp_path, ing)["documentos"]}
    ajeno, propio = filas["04Ajeno.txt"], filas["04Propio.txt"]
    assert ajeno["ajeno"] is True and ajeno["revisar"] is False
    assert ajeno["motivo_pertenencia"].startswith("Sus CUIs (") and MISMO_JUZGADO in ajeno["motivo_pertenencia"]
    assert propio["ajeno"] is False and propio["motivo_pertenencia"] is None


def test_el_juez_puede_conservar_un_ajeno_y_entonces_entra_al_modelo_sin_marca(tmp_path):
    ing = caso(tmp_path, Ajeno=memorial(f"Radicado {MISMO_JUZGADO}"))
    d = por_nombre(ing, "04Ajeno.txt")
    nuevo = reaplicar(ing, {d.doc_id: d.rol})
    assert estado(nuevo, "Ajeno") == "propio" and en_contexto(nuevo, "Ajeno")
    assert ingest.AVISO_REVISAR not in texto_para_llm(nuevo, max_chars=500_000)
    assert por_nombre(nuevo, "04Ajeno.txt").motivo_pertenencia == "" and not alertas(nuevo, "Ajeno")


def test_el_ajeno_mide_lo_mismo_con_o_sin_radicado_corto_o_largo_y_no_gasta_el_presupuesto_del_caso_concreto(tmp_path):
    contestacion = (
        "Señor Juez\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL DE MEDELLÍN\nRef. Acción de tutela, radicado {rad}\nAccionante: {quien}\n"
        "CONTESTACIÓN DE LA ACCIÓN DE TUTELA\nEn calidad de representante legal de la entidad accionada rindo informe.\n"
    )
    propias = {
        "A": contestacion.format(rad=CUI, quien="MARIA PRUEBA UNO") + "Defensa propia de la entidad. " * 600,
        "B": contestacion.format(rad=CUI, quien="MARIA PRUEBA UNO") + "Otra defensa de la entidad. " * 600,
    }
    ajena = contestacion.format(rad=MISMO_JUZGADO, quien="PEDRO OTROPARTE") + "Defensa en el otro proceso. " * 2500
    solo_propias = caso(tmp_path / "a", **propias)
    con_ajena = caso(tmp_path / "b", **propias, Ajena=ajena)
    assert por_nombre(con_ajena, "04Ajena.txt").rol == "contestacion" and estado(con_ajena, "Ajena") == "ajeno"
    cfg = Config(max_chars_documentos_caso=45_000, max_chars_documento=45_000)

    def sin_ids(c):
        texto = c.texto
        for doc in con_ajena.documentos + solo_propias.documentos:
            texto = texto.replace(f"DOC {doc.doc_id} ", "DOC ")
        return texto, [(r.doc.nombre, r.paginas, r.resumidas) for r in c.recortes], c.omitidos

    assert sin_ids(contexto_documentos.caso_concreto(con_ajena, cfg)) == sin_ids(contexto_documentos.caso_concreto(solo_propias, cfg))
    assert sin_ids(contexto_documentos.apertura(con_ajena, 45_000)) == sin_ids(contexto_documentos.apertura(solo_propias, 45_000))
    assert "Defensa en el otro proceso" not in contexto_documentos.caso_concreto(con_ajena, cfg).texto
    assert "Defensa propia de la entidad" in contexto_documentos.caso_concreto(con_ajena, cfg).texto


# --- lo que no es de otro radicado -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "encabezado",
    [
        f"Radicado {CUI}",
        f"Radicado {CUI[:21]}01",
        "Rad. 2027-00001",
        "Radicado: 2027-00001-00",
        "Expediente No. 2027 00001",
        f"Radicado {CUI} (segunda instancia {CUI[:21]}01)",
        f"Radicado {MISMO_JUZGADO} y {CUI}",
    ],
)
def test_un_memorial_del_caso_no_se_marca_aunque_traiga_el_radicado_de_primera_o_de_segunda_instancia(tmp_path, encabezado):
    ing = caso(tmp_path, Propio=memorial(encabezado, partes="Accionante: MARIA PRUEBA UNO"))
    assert estado(ing, "Propio") == "propio" and en_contexto(ing, "Propio") and not alertas(ing, "Propio")


def test_una_pieza_que_cita_otro_proceso_como_referencia_junto_al_del_caso_no_se_marca(tmp_path):
    cita = f"Se refiere al proceso {MISMO_JUZGADO} y a la tutela 2027-00999 del mismo despacho, como antecedente."
    ing = caso(
        tmp_path,
        Citante=memorial(f"Radicado {CUI}", cuerpo=cita, partes="Accionante: MARIA PRUEBA UNO"),
        Citador=memorial("Señor Juez", cuerpo=f"{cita} Nuestro proceso es el {CUI}.", partes="Accionante: MARIA PRUEBA UNO"),
        CitadoAlFinal=en_tres_paginas(memorial("Señor Juez"), f"Radicado {CUI}. {cita} {cita}"),
    )
    assert [estado(ing, n) for n in ("Citante", "Citador", "CitadoAlFinal")] == ["propio"] * 3
    assert all(en_contexto(ing, n) for n in ("Citante", "Citador", "CitadoAlFinal"))
    assert not [a for n in ("Citante", "Citador", "CitadoAlFinal") for a in alertas(ing, n)]


def test_si_el_caso_no_aparece_y_el_documento_nombra_a_las_partes_la_cita_deja_el_documento_para_revisar_no_excluido(tmp_path):
    cita = "Se cita la tutela 2027-00999 una sola vez."
    ing = caso(tmp_path, Citante=memorial("Señor Juez", cuerpo=cita, partes="Accionante: MARIA PRUEBA UNO"))
    assert estado(ing, "Citante") == "revisar" and en_contexto(ing, "Citante")


def test_una_sentencia_que_cita_precedentes_con_su_radicado_no_se_marca(tmp_path):
    precedentes = "Precedentes: radicado 05001408800120250011200 y radicado 2025-00113, ambos del mismo despacho."
    ing = caso(tmp_path, Sentencia=memorial(f"Radicado {CUI}", cuerpo=precedentes, partes="Accionante: MARIA PRUEBA UNO"))
    assert estado(ing, "Sentencia") == "propio"


def test_un_radicado_que_el_fallo_cita_como_precedente_mas_adelante_no_liga_otro_proceso_al_caso(tmp_path):
    from test_ingest import FALLO

    caso_sintetico(tmp_path)
    paginas = FALLO.split("\f")
    paginas[1] += f" Como precedente se cita el proceso {MISMO_JUZGADO}."
    escribir(tmp_path, P1 + "004Fallo.txt", "\f".join(paginas))
    escribir(tmp_path, P1 + "04Otro.txt", memorial(f"Radicado {MISMO_JUZGADO}"))
    ing = ingerir(tmp_path, Config())
    assert por_nombre(ing, "004Fallo.txt").rol == "fallo_a_quo" and estado(ing, "Otro") == "ajeno"


def test_un_radicado_ajeno_que_solo_domina_el_texto_es_ajeno_si_el_del_caso_no_aparece(tmp_path):
    base = memorial("Señor Juez")
    ing = caso(
        tmp_path,
        Domina=en_tres_paginas(base, f"En el proceso {MISMO_JUZGADO} y como dije, el radicado 2027-00999 sigue vigente."),
        UnaVez=en_tres_paginas(base, f"Se cita una vez el proceso {MISMO_JUZGADO}."),
        Empate=en_tres_paginas(base, "Radicado 2027-00999, radicado 2027-00888, radicado 2027-00999 y radicado 2027-00888."),
        ConElDelCaso=en_tres_paginas(base, f"Radicado 2027-00999, radicado 2027-00999 y {CUI}."),
        ConElCortoDelCaso=en_tres_paginas(base, "Radicado 2027-00999, radicado 2027-00999 y radicado 2027-00001."),
    )
    estados = [estado(ing, n) for n in ("Domina", "UnaVez", "Empate", "ConElDelCaso", "ConElCortoDelCaso")]
    assert estados == ["ajeno", "propio", "propio", "propio", "propio"]
    [alerta] = alertas(ing, "Domina")
    assert "no trae radicado en el encabezado" in alerta and "2027-00999" in alerta and not en_contexto(ing, "Domina")


def test_los_radicados_de_procesos_ligados_en_una_pieza_principal_no_son_ajenos(tmp_path):
    caso_sintetico(tmp_path)
    acumulada = "05001408803320270000500"
    escribir(
        tmp_path,
        P1 + "003Admite.txt",
        (
            f"CONSTANCIA. Señora Juez, se recibió la acción de tutela.\nJUZGADO TREINTA Y TRES PENAL MUNICIPAL\n"
            f"Medellín, veintitrés (23) de febrero de dos mil veintisiete (2027)\nRadicado: {CUI}, acumulado al {acumulada}\n"
            "SE ADMITE la presente acción de tutela. Notifíquese.\n"
        ),
    )
    escribir(tmp_path, P1 + "040Acumulado.txt", memorial(f"Radicado {acumulada}"))
    escribir(tmp_path, P1 + "041AcumuladoCorto.txt", memorial("Rad. 2027-00005"))
    escribir(tmp_path, P1 + "042Otro.txt", memorial(f"Radicado {MISMO_JUZGADO}"))
    ing = ingerir(tmp_path, Config())
    docs = {n: por_nombre(ing, n) for n in ("040Acumulado.txt", "041AcumuladoCorto.txt", "042Otro.txt")}
    assert [d.doc_id in ing.docs_ajenos for d in docs.values()] == [False, False, True]
    assert not [a for a in ing.alertas if docs["040Acumulado.txt"].doc_id in a]


# --- errata -----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "encabezado",
    [
        "Radicado 05001408803320270000900",
        "Radicado 05001408803320270001000",
        "Radicado 05001408803320270000010",
        "Rad. 2027-00011",
        "Rad. 2027-00010",
    ],
)
def test_un_radicado_a_un_digito_del_del_caso_es_una_errata_que_se_avisa_y_no_excluye(tmp_path, encabezado):
    ing = caso(tmp_path, Errata=memorial(encabezado, partes="Accionante: MARIA PRUEBA UNO"))
    assert estado(ing, "Errata") == "revisar" and en_contexto(ing, "Errata")
    assert ingest.AVISO_REVISAR in texto_para_llm(ing, max_chars=500_000)
    [alerta] = alertas(ing, "Errata")
    assert "04Errata.txt" in alerta and "difieren en un solo dígito" in alerta and "errata" in alerta
    assert por_nombre(ing, "04Errata.txt").motivo_pertenencia == alerta.split(": ", 1)[1]


def test_dos_digitos_de_diferencia_ya_no_es_errata(tmp_path):
    ing = caso(tmp_path, Lejos=memorial("Radicado 05001408803320270002900"), Corto=memorial("Rad. 2027-00019"))
    assert estado(ing, "Lejos") == "ajeno" and estado(ing, "Corto") == "ajeno"


def test_una_errata_en_una_pieza_obligatoria_solo_se_avisa_como_siempre(tmp_path):
    from test_ingest import FALLO

    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO.replace(CUI, "05001408803320270000900"))
    ing = ingerir(tmp_path, Config())
    d = por_nombre(ing, "004Fallo.txt")
    assert d.rol == "fallo_a_quo" and d.doc_id not in ing.docs_ajenos
    [alerta] = [a for a in ing.alertas if a.startswith(f"{d.doc_id} ") and "figura como" in a]
    assert "difieren en un solo dígito" in alerta and "Se usa como tal" in alerta


# --- qué rescata a un ajeno -------------------------------------------------------------------------------------------------


def test_entre_radicados_del_mismo_juzgado_solo_el_nombre_del_accionante_rescata(tmp_path):
    ing = caso(
        tmp_path,
        Accionante=memorial(f"Radicado {MISMO_JUZGADO}", partes="Accionante: MARIA PRUEBA UNO"),
        Accionada=memorial(f"Radicado {MISMO_JUZGADO}", partes="Accionada: ENTIDAD DE PRUEBA S.A. DE MEDELLIN"),
        CortoAccionada=memorial("Rad. 2027-00999", partes="Accionada: ENTIDAD DE PRUEBA S.A. DE MEDELLIN"),
    )
    assert [estado(ing, n) for n in ("Accionante", "Accionada", "CortoAccionada")] == ["revisar", "ajeno", "ajeno"]
    assert en_contexto(ing, "Accionante") and not en_contexto(ing, "Accionada")


def test_entre_radicados_de_distinto_juzgado_se_conserva_el_rescate_por_la_accionada_o_el_juzgado(tmp_path):
    ing = caso(
        tmp_path,
        Accionada=memorial(f"Radicado {OTRO_JUZGADO}", partes="Accionada: ENTIDAD DE PRUEBA S.A. DE MEDELLIN"),
        Juzgado=memorial(f"Radicado {OTRO_CUI}", partes="Accionante: PEDRO OTROPARTE"),
    )
    assert [estado(ing, n) for n in ("Accionada", "Juzgado")] == ["revisar", "revisar"]


def test_un_documento_del_que_el_usuario_fijo_el_rol_nunca_se_marca(tmp_path):
    ing = caso(tmp_path, Ajeno=memorial(f"Radicado {MISMO_JUZGADO}"))
    d = por_nombre(ing, "04Ajeno.txt")
    nuevo = reaplicar(ing, {d.doc_id: "contestacion"})
    assert por_nombre(nuevo, "04Ajeno.txt").rol_origen == "usuario" and estado(nuevo, "Ajeno") == "propio"


def test_el_acta_de_reparto_del_caso_declara_su_propio_radicado(tmp_path):
    ing = caso(tmp_path, Ajeno=ACTA.format(rad=MISMO_JUZGADO, clase="TUTELA"))
    assert por_nombre(ing, "001ActaReparto.txt").doc_id not in ing.docs_ajenos
