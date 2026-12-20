from __future__ import annotations

import pytest
from test_graph import _doc, ingesta_sintetica

from tutela2 import contexto_documentos as contexto
from tutela2.config import Config
from tutela2.llm import seccion
from tutela2.models import Ingesta


def piezas_largas() -> Ingesta:
    ing = ingesta_sintetica()
    fallo, recurso = ing.documentos[3:5]
    fallo.paginas += _doc("1a", 90, "otro", "extra.pdf", [
        *(f"Página sintética {i}. " + "Historia del caso. " * 170 for i in range(2, 54)),
        "RESUELVE:\nTERCERO: Numeral definitivo ZZCOLA005.\nJuez Ejemplo, ZZJUEZ",
    ]).paginas
    recurso.paginas += _doc("1a", 91, "otro", "extra.pdf", [
        *(f"Página sintética {i}. " + "Motivos de inconformidad. " * 130 for i in range(3, 46)),
        "TERCER REPARO ZZREPARO3\nPETICIÓN\nQue se revoque el fallo ZZPETICION.",
    ]).paginas
    for d in (fallo, recurso):
        for i, pagina in enumerate(d.paginas, 1):
            pagina.n = i
    return ing


def test_decisivos_conservan_inicio_resuelve_firma_y_reparos_finales():
    ing = piezas_largas()
    original = ing.model_dump()
    cfg = Config()
    apertura = contexto.apertura(ing, cfg.max_chars_documento)
    caso = contexto.caso_concreto(ing, cfg)
    for plan in (apertura, caso):
        for marca in ("El Juzgado Primero Municipal negó", "RESUELVE:", "ZZCOLA005", "ZZJUEZ", "ZZREPARO3", "ZZPETICION"):
            assert marca in plan.texto
        assert "[p. 54]\nRESUELVE" in plan.texto and "[p. 46]\nTERCER REPARO" in plan.texto
        assert [r.doc.rol for r in plan.recortes] == ["fallo_a_quo", "impugnacion"]
        assert all(r.paginas for r in plan.recortes)
        assert plan.texto.count("[... TRUNCADO ...]") == 2
        assert not plan.omitidos
    assert contexto.apertura(ing, cfg.max_chars_documento) == apertura
    assert ing.model_dump() == original


@pytest.mark.parametrize(
    "rol,encabezado",
    [("fallo_a_quo", "RESUELVE:\n"), ("impugnacion", "TERCER REPARO\n")],
)
def test_prioriza_encabezado_decisivo_antes_de_anexos_y_conserva_pagina(rol, encabezado):
    d = _doc("1a", 1, rol, "extenso.pdf", ["Inicio" * 40, "Fundamentos " * 50 + "\n" + encabezado + "DECISIVO", "Anexo " * 140 + "Fin"])
    plan = contexto.apertura(Ingesta(documentos=[d]), 300)
    assert "Inicio" in plan.texto and f"[p. 2]\n{encabezado}DECISIVO" in plan.texto and plan.texto.endswith("Fin")
    assert plan.texto.count("[... TRUNCADO ...]") == 2
    assert plan.recortes[0].paginas == "1–3"
    assert len(plan.texto.split("\n", 1)[1]) <= 300


@pytest.mark.parametrize("rol", ["fallo_a_quo", "impugnacion", "contestacion"])
@pytest.mark.parametrize("diferencia", [-1, 0, 1])
def test_limite_por_archivo_cuenta_marcadores_y_rotulos(rol, diferencia):
    d = _doc("1a", 2, rol, "archivo.pdf", ["A" * 100, "B" * 100, "C" * 100])
    ing = Ingesta(documentos=[d])
    original = contexto.apertura(ing, 1000).texto
    cupo = len(original.split("\n", 1)[1]) + diferencia
    limitado = contexto.apertura(ing, cupo)
    assert len(limitado.texto.split("\n", 1)[1]) <= cupo
    assert bool(limitado.recortes) is (diferencia < 0)
    if diferencia >= 0:
        assert limitado.texto == original
    elif rol == "contestacion":
        assert not limitado.texto.endswith("C")
    else:
        assert limitado.texto.endswith("C")


@pytest.mark.parametrize("diferencia", [-1, 0, 1])
def test_limite_agrupado_cuenta_encabezados_y_separadores(diferencia):
    docs = [
        _doc("1a", 1, "fallo_a_quo", "Fallo.pdf", ["antecedentes", "FALLO: " + "a" * 150 + "FIRMA"]),
        _doc("1a", 2, "impugnacion", "Recurso.pdf", ["razones  " * 30, "PETICIÓN"]),
    ]
    ing = Ingesta(documentos=docs, docs_revisar=[docs[1].doc_id])
    original = contexto.caso_concreto(ing, Config()).texto
    limite = len(original) + diferencia
    limitado = contexto.caso_concreto(ing, Config(max_chars_documentos_caso=limite))
    assert len(limitado.texto) <= limite
    assert contexto.AVISO_REVISAR in limitado.texto and "PETICIÓN" in limitado.texto
    assert [r.doc.nombre for r in limitado.recortes] == (["Recurso.pdf"] if diferencia < 0 else [])
    if diferencia >= 0:
        assert limitado.texto == original


def test_roles_y_omisiones_sin_exponer_ajenos_ruidosos_ni_productos():
    otros = ["otro", "anexo", "memorial", "contestacion", "notificacion", "otro", "otro", "producto_despacho"]
    docs = [_doc("1a", i, rol, f"Pieza{i}.pdf", [f"MARCA{i} " + "Prueba sintética " * 3500]) for i, rol in enumerate(otros, 10)]
    docs[6].ruido = True
    ing = Ingesta(documentos=docs, docs_ajenos=[docs[5].doc_id], docs_revisar=[docs[3].doc_id])
    cfg = Config(max_chars_documentos_caso=100_000, max_chars_documento=50_000)
    plan = contexto.caso_concreto(ing, cfg)
    assert plan.texto.startswith(f"### DOC {docs[3].doc_id} | contestacion |")
    assert contexto.AVISO_REVISAR in plan.texto
    assert "MARCA13" in plan.texto and "MARCA12" in plan.texto
    assert all(f"MARCA{i}" not in plan.texto for i in (10, 11, 14, 15, 16, 17))
    assert [r.doc.nombre for r in plan.recortes] == ["Pieza13.pdf", "Pieza12.pdf", "Pieza11.pdf", "Pieza10.pdf"]
    assert plan.omitidos == "1a-011, 1a-010"
    aviso = seccion(contexto.TITULO_OMISIONES, plan.omitidos)
    assert len(plan.texto) + 1 + len(aviso) <= cfg.max_chars_documentos_caso


@pytest.mark.parametrize("limite", [0, 23, 70, 200, 300])
def test_presupuesto_muy_pequeno_no_envia_solo_encabezados_y_limita_aviso(limite):
    doc = _doc("1a", 1, "otro", "Nombre de archivo exageradamente largo " * 12, ["No cabe. " * 150])
    ing = Ingesta(documentos=[doc])
    plan = contexto.caso_concreto(ing, Config(max_chars_documentos_caso=limite))
    assert plan.texto == ""
    assert plan.recortes == [contexto.Recorte(doc)]
    if plan.omitidos:
        assert doc.doc_id in plan.omitidos
        assert len(seccion(contexto.TITULO_OMISIONES, plan.omitidos)) <= limite


# --- las contestaciones no compiten por orden de archivo ni se quedan sin una página (#250) ----------------------------


def paginas_de(n: int, marca: str, ancho: int = 2700) -> list[str]:
    return [f"{marca}-P{i} " + "Texto sintético de la pieza. " * (ancho // 29) for i in range(1, n + 1)]


def contestacion_con_anexos(i: int, marca: str, cuerpo: int, anexos: int, nombre: str | None = None):
    """Un oficio, su cuerpo, y al final un poder y un certificado de varias páginas, como un expediente real."""
    oficio = f"{marca}-OFICIO adjuntamos respuesta a la Tutela de la referencia. " + "Oficio. " * 60
    texto = [
        oficio,
        *(f"{marca}-CUERPO{k} " + "Argumento de la accionada. " * 100 for k in range(1, cuerpo)),
        f"{marca}-PETICION Solicito se declare improcedente la acción. Atentamente, la apoderada.",
        f"PODER ESPECIAL\nConfiero poder especial a la doctora Juliana Apoderada. " + "Facultades del poder. " * 20 + f"{marca}-PODER " + "Facultades. " * 100,
        f"CERTIFICADO DE EXISTENCIA Y REPRESENTACIÓN LEGAL\nCámara de Comercio. " + "Matrícula mercantil. " * 20 + f"{marca}-CERT " + "Matrícula. " * 100,
        *(f"Continuación del certificado {k}. " + "Datos de la sociedad. " * 120 for k in range(anexos - 2)),
    ]
    return _doc("1a", i, "contestacion", nombre or f"{i:03}Respuesta{marca}.pdf", texto)


def caso_con_tres_contestaciones_largas() -> Ingesta:
    docs = [
        _doc("1a", 1, "escrito_tutela", "003Tutela.pdf", paginas_de(30, "TUTELA")),
        _doc("1a", 2, "fallo_a_quo", "006Fallo.pdf", [*paginas_de(40, "FALLO"), "RESUELVE:\nPRIMERO ZZFALLO"]),
        _doc("1a", 3, "impugnacion", "007Impugnacion.pdf", paginas_de(25, "IMPUG")),
        contestacion_con_anexos(5, "UNO", 35, 20),
        contestacion_con_anexos(8, "OPERADOR", 7, 28),
        contestacion_con_anexos(9, "TRES", 40, 20),
        _doc("1a", 10, "anexo", "Historia.pdf", paginas_de(10, "HISTORIA")),
        _doc("1a", 11, "anexo", "Soporte.pdf", paginas_de(10, "SOPORTE")),
    ]
    return Ingesta(documentos=docs)


def texto_de(plan, doc_id: str) -> str:
    bloques = plan.texto.split("\n\n### DOC ")
    return next((b for b in bloques if b.startswith(doc_id) or b.startswith(f"### DOC {doc_id}")), "")


def test_con_lo_decisivo_llenando_el_limite_ninguna_contestacion_queda_sin_leer():
    ing = caso_con_tres_contestaciones_largas()
    plan = contexto.caso_concreto(ing, Config())
    assert len(plan.texto) + len(seccion(contexto.TITULO_OMISIONES, plan.omitidos)) <= Config().max_chars_documentos_caso
    for doc_id, marca in (("1a-005", "UNO"), ("1a-008", "OPERADOR"), ("1a-009", "TRES")):
        bloque = texto_de(plan, doc_id)
        assert f"{marca}-OFICIO" in bloque, doc_id
        assert len(bloque) >= 15_000, (doc_id, len(bloque))
    assert plan.omitidos == "1a-010, 1a-011"
    assert all(r.doc.rol == "anexo" for r in plan.recortes if r.omitido)
    assert "ZZFALLO" in plan.texto


def test_el_reparto_entre_contestaciones_es_parejo_y_no_depende_del_orden_de_los_archivos():
    ing = caso_con_tres_contestaciones_largas()
    inverso = ing.model_copy(update={"documentos": [*ing.documentos[:3], *reversed(ing.documentos[3:6]), *ing.documentos[6:]]})
    cfg = Config()
    largos = [len(texto_de(contexto.caso_concreto(i, cfg), d)) for i in (ing, inverso) for d in ("1a-005", "1a-009")]
    assert max(largos) - min(largos) < 2_000


def test_la_contestacion_corta_se_lee_completa_y_su_sobrante_pasa_a_las_largas():
    ing = caso_con_tres_contestaciones_largas()
    corta = _doc("1a", 6, "contestacion", "006RespuestaCorta.pdf", ["CORTA-OFICIO " + "Respuesta breve. " * 200, "CORTA-FIN Firma."])
    ing = ing.model_copy(update={"documentos": [*ing.documentos, corta]})
    plan = contexto.caso_concreto(ing, Config())
    assert "CORTA-FIN" in plan.texto and all(r.doc.doc_id != "1a-006" for r in plan.recortes)
    largas = [len(texto_de(plan, d)) for d in ("1a-005", "1a-009")]
    assert min(largas) >= 20_000 and max(largas) - min(largas) < 6_000


def test_lo_decisivo_no_se_comprime_por_una_contestacion_pequena():
    docs = [
        _doc("1a", 2, "fallo_a_quo", "006Fallo.pdf", [*paginas_de(40, "FALLO"), "RESUELVE:\nPRIMERO ZZFALLO"]),
        _doc("1a", 3, "impugnacion", "007Impugnacion.pdf", [*paginas_de(40, "IMPUG"), "PETICIÓN\nZZPETICION"]),
        _doc("1a", 5, "contestacion", "005Respuesta.pdf", ["PEQUENA-OFICIO " + "Texto. " * 300]),
    ]
    plan = contexto.caso_concreto(Ingesta(documentos=docs), Config())
    assert "PEQUENA-OFICIO" in plan.texto and "ZZFALLO" in plan.texto and "ZZPETICION" in plan.texto
    fuera = {r.doc.doc_id: r for r in plan.recortes}
    assert "1a-005" not in fuera


def test_poderes_y_certificados_se_reducen_a_una_nota_antes_de_cortar_el_cuerpo():
    ing = caso_con_tres_contestaciones_largas()
    plan = contexto.caso_concreto(ing, Config())
    bloque = texto_de(plan, "1a-008")
    assert "OPERADOR-OFICIO" in bloque and "OPERADOR-CUERPO6" in bloque and "OPERADOR-PETICION" in bloque
    assert "OPERADOR-PODER" not in bloque and "OPERADOR-CERT" not in bloque
    nota = bloque[bloque.index("[... TRUNCADO ...] Las páginas"):]
    assert nota.startswith("[... TRUNCADO ...] Las páginas 9–36 parecen poderes, certificados u otros anexos y se omitieron")
    assert "Empiezan así: «PODER ESPECIAL" in nota
    recorte = next(r for r in plan.recortes if r.doc.doc_id == "1a-008")
    assert (recorte.paginas, recorte.resumidas) == ("", "9–36")
    assert not recorte.omitido
    aviso = recorte.aviso(caso=True)
    assert "recibió el texto del archivo salvo las páginas 9–36" in aviso and "parecen poderes, certificados u otros anexos" in aviso
    assert "solo recibió una nota" in aviso and "por el límite de lectura" in aviso


def test_el_aviso_dice_lo_que_se_corto_de_las_contestaciones_largas():
    plan = contexto.caso_concreto(caso_con_tres_contestaciones_largas(), Config())
    avisos = {r.doc.doc_id: r.aviso(caso=True) for r in plan.recortes}
    for doc_id in ("1a-005", "1a-009"):
        assert "quedó fuera texto de las páginas" in avisos[doc_id]
    assert "no recibió ningún texto" in avisos["1a-010"] and "no recibió ningún texto" in avisos["1a-011"]
    previos = [r.aviso(caso=True, previo=True) for r in plan.recortes]
    assert [a.replace("recibirá", "recibió").replace("quedará", "quedó") for a in previos] == list(avisos.values())


def test_sin_presion_la_contestacion_entra_completa_con_sus_poderes_y_sin_recorte():
    docs = [contestacion_con_anexos(5, "UNO", 4, 6)]
    plan = contexto.caso_concreto(Ingesta(documentos=docs), Config())
    assert plan.recortes == [] and "UNO-PODER" in plan.texto and "UNO-CERT" in plan.texto and "TRUNCADO" not in plan.texto


def test_el_aviso_de_paginas_resumidas_distingue_una_de_varias_y_de_las_cortadas():
    d = _doc("1a", 8, "contestacion", "008Respuesta.pdf", ["x"])
    uno = contexto.Recorte(d, "", "33").aviso(caso=True)
    varias_y_cortadas = contexto.Recorte(d, "53–79", "33–36").aviso(caso=True, previo=True)
    assert "el texto del archivo salvo la página 33, que parece un poder, un certificado u otro anexo y de la que solo recibió una nota" in uno
    assert "(quedará fuera texto de las páginas 53–79; de las páginas 33–36, que parecen poderes, certificados u otros anexos, solo recibirá una nota)" in varias_y_cortadas
    assert contexto.Recorte(d).omitido and not contexto.Recorte(d, "", "33").omitido


def test_la_apertura_tambien_reduce_poderes_y_certificados_antes_de_cortar_el_final():
    d = contestacion_con_anexos(8, "OPERADOR", 7, 28)
    plan = contexto.apertura(Ingesta(documentos=[d]), 45_000)
    assert "OPERADOR-PETICION" in plan.texto and "OPERADOR-PODER" not in plan.texto
    assert plan.omitidos == "" and [r.resumidas for r in plan.recortes] == ["9–36"]


def test_un_certificado_que_el_codigo_ya_descarto_cuenta_como_anexo_de_la_corrida():
    d = contestacion_con_anexos(8, "OPERADOR", 7, 28)
    d.paginas[9].ruido = True
    plan = contexto.apertura(Ingesta(documentos=[d]), 45_000)
    assert [r.resumidas for r in plan.recortes] == ["9, 11–36"]


@pytest.mark.parametrize(
    "paginas,esperadas",
    [
        (["Oficio de la apoderada.", "PODER ESPECIAL\nConfiero poder.", "Facultades del poder.", "Señor Juez\nContestación."], [False, True, True, False]),
        (["Oficio.", "Poder Judicial del Distrito.\nTexto del cuerpo."], [False, False]),
        (["PODER ESPECIAL\nConfiero poder.", "Cuerpo de la respuesta."], [False, False]),
        (["Oficio.", "Texto del cuerpo.", "Certificación expedida por la entidad.\nTexto.", "ACCIONANTE: MARIA PRUEBA\nTexto."], [False, False, True, False]),
        (["Oficio.", "Texto.", "Cámara de Comercio de Medellín\nTexto.", "Más texto del certificado.", "Cédula de ciudadanía 11.111.111"], [False, False, True, True, True]),
    ],
)
def test_paginas_accesorias_de_una_contestacion(paginas, esperadas):
    doc = _doc("1a", 1, "contestacion", "008Respuesta.pdf", paginas)
    marcas = contexto._accesorias(doc.paginas)
    assert [marcas[p.n] for p in doc.paginas] == esperadas


def _con_n_contestaciones(n: int, paginas: int = 34) -> Ingesta:
    docs = [
        _doc("1a", 1, "fallo_a_quo", "006Fallo.pdf", [*paginas_de(44, "FALLO"), "RESUELVE:\nPRIMERO ZZFALLO"]),
        _doc("1a", 2, "impugnacion", "007Impugnacion.pdf", [*paginas_de(44, "IMPUG"), "PETICIÓN\nZZPETICION"]),
        _doc("1a", 3, "escrito_tutela", "003Tutela.pdf", paginas_de(44, "TUTELA")),
        *(_doc("1a", 10 + i, "contestacion", f"{10 + i:03}Respuesta{i}.pdf", paginas_de(paginas, f"R{i}")) for i in range(n)),
    ]
    return Ingesta(documentos=docs)


def test_con_diez_contestaciones_cada_una_recibe_al_menos_su_minimo():
    plan = contexto.caso_concreto(_con_n_contestaciones(10), Config())
    for i in range(10):
        assert len(texto_de(plan, f"1a-{10 + i:03}")) >= 6_000, i
    assert plan.omitidos == "" and not any(r.omitido for r in plan.recortes)
    assert "ZZFALLO" in plan.texto and "### DOC 1a-003 " in plan.texto


def test_la_tutela_no_queda_sin_texto_porque_el_fallo_y_la_impugnacion_llenaron_el_limite():
    plan = contexto.caso_concreto(_con_n_contestaciones(3), Config())
    assert "TUTELA-P1" in plan.texto and "ZZFALLO" in plan.texto and "ZZPETICION" in plan.texto
    assert plan.omitidos == ""


def test_con_cuarenta_y_cinco_contestaciones_todas_siguen_con_algo_de_texto():
    plan = contexto.caso_concreto(_con_n_contestaciones(45), Config())
    assert plan.omitidos == "" and not any(r.omitido for r in plan.recortes)
    assert all(f"### DOC 1a-{10 + i:03} " in plan.texto for i in range(45))


def test_con_tantas_contestaciones_que_no_cabe_el_minimo_se_llenan_en_orden_y_el_aviso_dice_cuales_no_entraron():
    plan = contexto.caso_concreto(_con_n_contestaciones(130, paginas=6), Config())
    sin_texto = [r.doc.doc_id for r in plan.recortes if r.omitido]
    assert len(sin_texto) == 130 and plan.omitidos.startswith("1a-010, 1a-011")
    assert all(f"### DOC {doc_id} " not in plan.texto for doc_id in sin_texto)
    assert all("no recibió ningún texto" in r.aviso(caso=True) for r in plan.recortes if r.omitido)
