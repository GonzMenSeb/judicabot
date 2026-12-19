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
