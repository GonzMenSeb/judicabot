from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
import test_ingest
from test_ingest import _cfg, _escaneados, ingerir, ocr_falso  # noqa: F401
from rendimiento import escalar

from tutela2 import ingest, recursos
from tutela2.recursos import MIB, Limite


class _PaginaEnorme(test_ingest._PaginaDe):
    def get_size(self):
        return (3000, 3000)


class _PdfEnorme(test_ingest._PdfDe):
    def __getitem__(self, i):
        return _PaginaEnorme(self.ocr, self.nombre, i + 1)


def _leer_a_la_vez(tmp_path: Path, casos: dict[str, dict[str, int]]) -> list:
    resultados: list = []

    def leer(nombre: str) -> None:
        resultados.append(ingerir(tmp_path / nombre, _cfg(tmp_path, f"cache-{nombre}")))

    for nombre, paginas in casos.items():
        _escaneados(tmp_path / nombre, **paginas)
    hilos = [threading.Thread(target=leer, args=(nombre,)) for nombre in casos]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(escalar(60))
    assert not any(h.is_alive() for h in hilos)
    return resultados


def test_varios_casos_que_se_leen_a_la_vez_comparten_los_mismos_trabajadores(tmp_path, ocr_falso, monkeypatch):
    monkeypatch.setattr(ingest, "_max_hilos", lambda: 2)
    ocr_falso.espera = lambda imagen: time.sleep(escalar(0.05))
    resultados = _leer_a_la_vez(tmp_path, {nombre: {"004Escrito": 4, "017Fallo": 3} for nombre in ("a", "b", "c")})
    assert len(resultados) == 3 and all(p.ocr for ing in resultados for d in ing.documentos for p in d.paginas)
    assert len(ocr_falso.llamadas) == 21
    assert ocr_falso.ocr_max == 2


def test_el_grupo_de_trabajadores_es_uno_solo_mientras_no_cambie_su_tamano(monkeypatch):
    monkeypatch.setattr(ingest, "_max_hilos", lambda: 3)
    primero = ingest._pool_lectura()
    assert ingest._pool_lectura() is primero and primero._max_workers == 3
    monkeypatch.setattr(ingest, "_max_hilos", lambda: 5)
    otro = ingest._pool_lectura()
    assert otro is not primero and otro._max_workers == 5


def test_los_trabajadores_de_lectura_son_los_que_calcula_el_plan(monkeypatch):
    plan = recursos.calcular_plan(Limite(3 * 512 * MIB, "prueba"), 6)
    monkeypatch.setattr(recursos, "plan_ocr", lambda: plan)
    assert ingest._max_hilos() == plan.trabajadores == 3


def test_las_paginas_grandes_esperan_su_turno_y_las_normales_siguen_a_la_vez(tmp_path, ocr_falso, monkeypatch):
    import pypdfium2

    plan = recursos.calcular_plan(Limite(2 * 1024 * MIB, "prueba"), 6)
    monkeypatch.setattr(recursos, "plan_ocr", lambda: plan)
    monkeypatch.setattr(ingest, "_max_hilos", lambda: 4)
    ocr_falso.espera = lambda imagen: time.sleep(escalar(0.05))
    monkeypatch.setattr(pypdfium2, "PdfDocument", lambda ruta: _PdfEnorme(ocr_falso, Path(ruta).stem))
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 3})
    ing = ingerir(tmp_path, _cfg(tmp_path))
    assert all(p.ocr for d in ing.documentos for p in d.paginas)
    assert ocr_falso.ocr_max == 1 and recursos.PRESUPUESTO_OCR.usado == 0

    monkeypatch.setattr(pypdfium2, "PdfDocument", lambda ruta: test_ingest._PdfDe(ocr_falso, Path(ruta).stem))
    ocr_falso.ocr_max = 0
    ing = ingerir(tmp_path, _cfg(tmp_path, "cache-normales"))
    assert all(p.ocr for d in ing.documentos for p in d.paginas)
    assert ocr_falso.ocr_max >= 3


def test_el_presupuesto_se_devuelve_aunque_el_ocr_de_una_pagina_falle(tmp_path, ocr_falso):
    ocr_falso.falla_en = {"004Escrito-p2"}
    _escaneados(tmp_path, **{"004Escrito": 3})
    ingerir(tmp_path, _cfg(tmp_path))
    assert recursos.PRESUPUESTO_OCR.usado == 0


@pytest.mark.parametrize("gib", [1, 1.5, 2, 4, 8])
def test_ninguna_pagina_se_renderiza_con_mas_pixeles_de_los_que_el_presupuesto_aguanta(monkeypatch, gib):
    plan = recursos.calcular_plan(Limite(int(gib * 1024 * MIB), "prueba"), 8)
    monkeypatch.setattr(recursos, "plan_ocr", lambda: plan)
    for ancho, alto in ((612, 792), (842, 1191), (1191, 1684), (1684, 2384), (2384, 3370), (14400, 14400)):
        escala = ingest._escala_ocr(ancho, alto)
        pixeles = ancho * alto * escala * escala
        assert pixeles <= min(ingest.MAX_PIXELES_OCR, plan.pixeles_max) * 1.0001
        assert recursos.costo_pagina(pixeles) <= max(plan.presupuesto, recursos.costo_pagina(recursos.PIXELES_PAGINA_TIPICA) * 2)
    assert ingest._escala_ocr(612, 792) == pytest.approx(ingest.OCR_DPI / 72)
    assert ingest._escala_ocr(595, 842) == pytest.approx(ingest.OCR_DPI / 72)


def test_con_2_gib_una_pagina_a2_se_lee_a_300_dpi_y_una_a0_a_unos_150(monkeypatch):
    plan = recursos.calcular_plan(Limite(2 * 1024 * MIB, "prueba"), 6)
    monkeypatch.setattr(recursos, "plan_ocr", lambda: plan)
    assert ingest._escala_ocr(1191, 1684) * 72 == pytest.approx(ingest.OCR_DPI)
    assert 145 < ingest._escala_ocr(2384, 3370) * 72 < 165


def test_con_1_gib_una_pagina_a_3_ya_baja_de_resolucion_pero_una_carta_no(monkeypatch):
    plan = recursos.calcular_plan(Limite(1024 * MIB, "prueba"), 6)
    monkeypatch.setattr(recursos, "plan_ocr", lambda: plan)
    assert ingest._escala_ocr(612, 792) * 72 == pytest.approx(ingest.OCR_DPI)
    assert ingest._escala_ocr(842, 1191) * 72 < ingest.OCR_DPI


def test_omp_thread_limit_con_lecturas_que_se_solapan_vale_1_hasta_que_termina_la_ultima(tmp_path, ocr_falso, monkeypatch):
    monkeypatch.delenv("OMP_THREAD_LIMIT", raising=False)
    monkeypatch.setattr(ingest, "_max_hilos", lambda: 2)
    b_corriendo, a_termino = threading.Event(), threading.Event()
    visto_por_b: list[str | None] = []

    def espera(imagen: str) -> None:
        if imagen.startswith("004Escrito"):
            assert b_corriendo.wait(escalar(10))
        else:
            b_corriendo.set()
            assert a_termino.wait(escalar(10))
            visto_por_b.append(os.environ.get("OMP_THREAD_LIMIT"))

    ocr_falso.espera = espera
    _escaneados(tmp_path / "a", **{"004Escrito": 1})
    _escaneados(tmp_path / "b", **{"017Fallo": 1})

    def leer_a() -> None:
        ingerir(tmp_path / "a", _cfg(tmp_path, "cache-a"))
        a_termino.set()

    hilo_a = threading.Thread(target=leer_a)
    hilo_a.start()
    for _ in range(200):
        if ocr_falso.llamadas:
            break
        time.sleep(0.01)
    assert ocr_falso.llamadas == ["004Escrito-p1"]
    hilo_b = threading.Thread(target=lambda: ingerir(tmp_path / "b", _cfg(tmp_path, "cache-b")))
    hilo_b.start()
    hilo_a.join(escalar(30))
    hilo_b.join(escalar(30))
    assert not hilo_a.is_alive() and not hilo_b.is_alive()
    assert visto_por_b == ["1"]
    assert "OMP_THREAD_LIMIT" not in os.environ


def test_omp_thread_limit_previo_se_restituye_tras_dos_lecturas_seguidas(tmp_path, ocr_falso, monkeypatch):
    monkeypatch.setenv("OMP_THREAD_LIMIT", "4")
    _escaneados(tmp_path, **{"004Escrito": 2})
    ingerir(tmp_path, _cfg(tmp_path))
    ingerir(tmp_path, _cfg(tmp_path, "otra-cache"))
    assert os.environ["OMP_THREAD_LIMIT"] == "4"


def _pdf_de_imagen(ruta: Path, ancho_px: int, alto_px: int, dpi: int) -> ingest._PdfOcr:
    from PIL import Image

    Image.new("L", (ancho_px, alto_px), 255).save(ruta, "PDF", resolution=dpi)
    return ingest._PdfOcr(ruta)


def _pixeles(imagen) -> int:
    return imagen.size[0] * imagen.size[1]


def test_un_escaneo_con_el_tamano_de_pagina_mal_declarado_se_lee_a_su_resolucion_propia(tmp_path):
    pdf = _pdf_de_imagen(tmp_path / "declarado-a-72.pdf", 2480, 3508, 72)
    try:
        assert ingest._escala_ocr(2480, 3508) > 1.9
        assert ingest._escala_ocr(2480, 3508, pdf[0]) == pytest.approx(1.0)
        imagen = ingest._renderizar(pdf, 1)
        assert abs(imagen.size[0] - 2480) <= 2 and abs(imagen.size[1] - 3508) <= 2
        assert ingest._pixeles_de_la_pagina(pdf, 1) == pytest.approx(2480 * 3508, rel=0.01)
    finally:
        pdf.close()


def test_un_escaneo_bien_declarado_se_sigue_leyendo_a_300_dpi(tmp_path):
    pdf = _pdf_de_imagen(tmp_path / "carta-300.pdf", 2550, 3300, 300)
    try:
        imagen = ingest._renderizar(pdf, 1)
        assert abs(imagen.size[0] - 2550) <= 2 and abs(imagen.size[1] - 3300) <= 2
    finally:
        pdf.close()


def test_la_resolucion_propia_de_la_imagen_nunca_sube_una_escala_ya_reducida_por_el_tope(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "MAX_PIXELES_OCR", 2_000_000)
    pdf = _pdf_de_imagen(tmp_path / "grande-300.pdf", 3000, 4000, 300)
    try:
        assert _pixeles(ingest._renderizar(pdf, 1)) <= 2_000_000 * 1.01
    finally:
        pdf.close()


def test_sin_una_imagen_que_llene_la_pagina_solo_manda_el_tope(tmp_path, monkeypatch):
    from pypdf import PdfWriter

    monkeypatch.setattr(ingest, "MAX_PIXELES_OCR", 1_000_000)
    ruta = tmp_path / "vacia.pdf"
    escritor = PdfWriter()
    escritor.add_blank_page(3000, 3000)
    with ruta.open("wb") as f:
        escritor.write(f)
    pdf = ingest._PdfOcr(ruta)
    try:
        pagina = pdf[0]
        assert ingest._escala_nativa(pagina, 3000, 3000) is None
        assert ingest._escala_ocr(3000, 3000, pagina) == ingest._escala_ocr(3000, 3000)
        assert _pixeles(ingest._renderizar(pdf, 1)) <= 1_000_000 * 1.01
    finally:
        pdf.close()


def test_el_tamano_de_las_paginas_falsas_de_las_pruebas_no_rompe_la_escala_nativa():
    assert ingest._escala_nativa(test_ingest._PaginaFalsa(), 612, 792) is None
