from __future__ import annotations

import io
import logging
import os
import re
import shutil
import stat
import sys
import time
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from test_api import sin_red  # noqa: F401
from test_ingest import (
    ACTA,
    CUI,
    FALLO,
    JUZGADO_33,
    OTRO_CUI,
    P1,
    OcrFalso,
    _escaneados,
    _PdfDe,
    caso_sintetico,
    escribir,
    fallo,
    pdf_en_blanco,
    por_nombre,
)
from test_jev_ingesta import SOMBRA, choice
from rendimiento import escalar

from tutela2 import api, ingest, render, server
from tutela2.config import Config, JevConfig, LLMConfig
from tutela2.jev import FakeJev
from tutela2.models import Ingesta

SIN_OCR = Config(ocr=False)


def _bytes_pdf(paginas: int = 1) -> bytes:
    w = PdfWriter()
    for _ in range(paginas):
        w.add_blank_page(width=200, height=200)
    destino = io.BytesIO()
    w.write(destino)
    return destino.getvalue()


def _alertas_de(ing: Ingesta, nombre: str) -> list[str]:
    return [a for a in ing.alertas if f"«{nombre}»" in a]


# --- #61: alertas para el juez ------------------------------------------------------------------------------------------


def test_un_archivo_que_no_se_abre_se_explica_en_espanol_con_el_paso_siguiente_y_sin_rutas(tmp_path, caplog):
    clave = PdfWriter()
    clave.add_blank_page(width=200, height=200)
    clave.encrypt("secreto")
    cifrado = io.BytesIO()
    clave.write(cifrado)
    escribir(tmp_path, P1 + "001Escrito.txt", "Escrito de tutela. " * 10)
    base = tmp_path / "insumos" / P1
    (base / "vacio.pdf").write_bytes(b"")
    (base / "html.pdf").write_bytes(b"<html><body>Descarga fallida</body></html>")
    (base / "cortado.pdf").write_bytes(_bytes_pdf()[:100])
    (base / "corrupto.docx").write_bytes(b"PK\x03\x04basura")
    (base / "clave.pdf").write_bytes(cifrado.getvalue())
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        ing = ingest.ingerir(tmp_path, SIN_OCR)

    esperado = {
        "vacio.pdf": ("el archivo está vacío (0 bytes)", "Vuelva a descargarlo"),
        "html.pdf": ("no es un PDF válido o está dañado", "guárdelo de nuevo como PDF"),
        "cortado.pdf": ("no es un PDF válido o está dañado", "guárdelo de nuevo como PDF"),
        "corrupto.docx": ("no es un documento de Word válido o está dañado", "guárdelo de nuevo como .docx o PDF"),
        "clave.pdf": ("el PDF está protegido con contraseña", "Quite la protección"),
    }
    for nombre, (causa, accion) in esperado.items():
        [alerta] = _alertas_de(ing, nombre)
        assert alerta.startswith(f"No se pudo leer «{nombre}»: {causa}") and accion in alerta
        assert str(tmp_path) not in alerta and not re.search(r"1a-\d{3}|Stream|Cannot read|Package not found|not been decrypted", alerta)
        assert causa in por_nombre(ing, nombre).motivo_ilegible
    assert por_nombre(ing, "001Escrito.txt").motivo_ilegible == ""
    assert "Package not found" in caplog.text and str(tmp_path) in caplog.text


def test_los_formatos_que_no_se_leen_dicen_como_convertirlos(tmp_path):
    escribir(tmp_path, P1 + "001Escrito.txt", "Escrito de tutela. " * 10)
    (tmp_path / "insumos" / P1 / "foto.jpg").write_bytes(b"\xff\xd8\xff")
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    [alerta] = [a for a in ing.alertas if "foto.jpg" in a]
    assert "formato no soportado (.jpg)" in alerta and "conviértalo a PDF" in alerta


def test_el_resumen_del_caso_muestra_los_archivos_y_no_los_identificadores_internos(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "010FalloCopia.txt", FALLO + "\fpágina adicional " + "texto " * 100)
    (tmp_path / "insumos" / P1 / "vacio.pdf").write_bytes(b"")
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    assert "se conserva 1a-" in por_nombre(ing, "004Fallo.txt").evidencia
    ing = ingest.reaplicar(ing, {por_nombre(ing, "007NotificaFallo.txt").doc_id: "fallo_a_quo"})
    assert any("1a-" in a for a in ing.alertas)
    resumen = api._resumen_ingesta(tmp_path, ing)
    assert not any(re.search(r"\b1a-\d{3}\b", a) for a in resumen["alertas"])
    assert not any(re.search(r"\b1a-\d{3}\b", d["evidencia"]) for d in resumen["documentos"])
    assert "se conserva «010FalloCopia.txt»" in next(d for d in resumen["documentos"] if d["nombre"] == "004Fallo.txt")["evidencia"]
    [repetidos] = [a for a in resumen["alertas"] if a.startswith("Hay más de un documento")]
    assert "con el rol «Fallo de primera instancia»" in repetidos and "«007NotificaFallo.txt»" in repetidos
    assert "fallo_a_quo" not in repetidos and "Deje el rol solo en el que corresponde" in repetidos
    vacio = next(d for d in resumen["documentos"] if d["nombre"] == "vacio.pdf")
    assert vacio["motivo_ilegible"] == "el archivo está vacío (0 bytes)" and vacio["paginas"] == 0
    assert next(d for d in resumen["documentos"] if d["nombre"] == "004Fallo.txt")["motivo_ilegible"] is None


def test_las_paginas_sin_texto_de_una_pieza_obligatoria_usan_su_etiqueta_y_dicen_que_hacer(tmp_path):
    escribir(tmp_path, P1 + "002Escrito.txt", "Medellín, 9 de febrero de 2027\nSeñor JUEZ\nACCIÓN DE TUTELA\nHECHOS\nPRETENSIONES\nSolicito amparo.\n")
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    d = por_nombre(ing, "002Escrito.txt")
    d.paginas.append(d.paginas[0].model_copy(update={"n": 2, "texto": "", "sin_texto": True}))
    ing = ingest.reaplicar(ing, {})
    [alerta] = [a for a in ing.alertas if "páginas sin texto legible" in a]
    assert "(Escrito de tutela)" in alerta and "escrito_tutela" not in alerta
    assert alerta.endswith("El modelo no las leerá: pida una versión legible de esas páginas.")


def test_los_avisos_del_servidor_van_aparte_de_los_del_expediente(tmp_path, monkeypatch):
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004Escrito.pdf", paginas=1)
    monkeypatch.setattr(ingest.shutil, "which", lambda nombre: None)
    ing = ingest.ingerir(tmp_path, Config(ocr=True, cache_dir=str(tmp_path / "cache")))
    assert len(ing.alertas_servidor) == 2
    sin_pdftotext, sin_ocr = ing.alertas_servidor
    assert "pdftotext" in sin_pdftotext and "Avise a quien administra el servidor" in sin_pdftotext
    assert sin_ocr.startswith("OCR no disponible en el servidor") and "pida versiones" in sin_ocr
    assert all(a in ing.alertas for a in ing.alertas_servidor)
    resumen = api._resumen_ingesta(tmp_path, ing)
    assert resumen["alertas_servidor"] == ing.alertas_servidor
    assert not set(resumen["alertas_servidor"]) & set(resumen["alertas"])
    assert ingest.reaplicar(ing, {}).alertas_servidor == ing.alertas_servidor


def test_sin_problemas_del_servidor_no_hay_avisos_del_servidor(tmp_path):
    caso_sintetico(tmp_path)
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    assert ing.alertas_servidor == [] and api._resumen_ingesta(tmp_path, ing)["alertas_servidor"] == []


# --- #59: presente pero ilegible no es lo mismo que ausente ---------------------------------------------------------------


@pytest.fixture
def escaneados(tmp_path) -> Ingesta:
    caso_sintetico(tmp_path)
    (tmp_path / "insumos" / P1 / "004Fallo.txt").unlink()
    (tmp_path / "insumos" / P1 / "005Correo.txt").unlink()
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004.pdf", paginas=5)
    pdf_en_blanco(tmp_path / "insumos" / P1 / "005.pdf", paginas=2)
    return ingest.ingerir(tmp_path, SIN_OCR)


def _texto_docx(ruta: Path) -> str:
    return "\n".join(p.text for p in Document(ruta).paragraphs)


def test_los_escaneos_sin_texto_se_distinguen_de_las_piezas_que_no_llegaron(tmp_path, escaneados):
    ing = escaneados
    assert ing.faltantes == ["fallo_a_quo", "impugnacion"]
    assert [d.nombre for d in ing.documentos_sin_lectura()] == ["004.pdf", "005.pdf"]
    resumen = api._resumen_ingesta(tmp_path, ing)
    assert resumen["sin_lectura"] == [por_nombre(ing, "004.pdf").doc_id, por_nombre(ing, "005.pdf").doc_id]
    assert [d["paginas_sin_texto"] for d in resumen["documentos"] if d["doc_id"] in resumen["sin_lectura"]] == [5, 2]


def test_el_requerimiento_no_pide_reenviar_lo_que_si_se_recibio_pero_no_se_pudo_leer(tmp_path, escaneados):
    ruta = render.render_requerimiento(escaneados, Config(), tmp_path / "requerimiento.docx")
    texto = _texto_docx(ruta)
    assert "no se identificaron entre los que se pudieron leer los siguientes" in texto
    assert "Fallo de tutela de primera instancia" in texto and "Escrito de impugnación" in texto
    assert "los archivos «004.pdf», «005.pdf», cuyo contenido no se pudo leer" in texto
    assert "versión legible (con texto que se pueda seleccionar)" in texto
    assert "reenvío del expediente completo" not in texto and "no se encuentran adjuntos" not in texto


def test_el_requerimiento_de_siempre_se_conserva_cuando_nada_es_ilegible(tmp_path):
    caso_sintetico(tmp_path, con_acta_2a=True)
    (tmp_path / "insumos" / P1 / "004Fallo.txt").unlink()
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    assert ing.faltantes == ["fallo_a_quo"] and ing.documentos_sin_lectura() == []
    texto = _texto_docx(render.render_requerimiento(ing, Config(), tmp_path / "requerimiento.docx"))
    assert "no se encuentran adjuntos los siguientes" in texto and "reenvío del expediente completo" in texto
    assert "cuyo contenido no se pudo leer" not in texto


def test_un_documento_ilegible_con_rol_fijado_a_mano_ya_no_es_un_candidato(tmp_path, escaneados):
    fallo_ciego = por_nombre(escaneados, "004.pdf")
    ing = ingest.reaplicar(escaneados, {fallo_ciego.doc_id: "fallo_a_quo"})
    assert [d.nombre for d in ing.documentos_sin_lectura()] == ["005.pdf"]
    assert ing.faltantes == ["impugnacion"]
    texto = _texto_docx(render.render_requerimiento(ing, Config(), tmp_path / "requerimiento.docx"))
    assert "el archivo «005.pdf», cuyo contenido no se pudo leer" in texto and "004.pdf" not in texto


def test_un_archivo_danado_tambien_puede_ser_la_pieza_que_falta(tmp_path):
    caso_sintetico(tmp_path)
    (tmp_path / "insumos" / P1 / "004Fallo.txt").unlink()
    (tmp_path / "insumos" / P1 / "004.pdf").write_bytes(b"")
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    assert ing.faltantes == ["fallo_a_quo"] and [d.nombre for d in ing.documentos_sin_lectura()] == ["004.pdf"]


# --- #145: la alerta de Jev se recalcula con el rol vigente ------------------------------------------------------------


def _con_discrepancia(tmp_path) -> Ingesta:
    escribir(tmp_path, P1 + "doc01.txt", FALLO)
    ing = ingest.ingerir(tmp_path, SOMBRA, jev=FakeJev(choice("impugnacion", 0.98)))
    assert [a for a in ing.alertas if "Jev sugiere" in a]
    return ing


def test_aceptar_la_sugerencia_de_jev_retira_la_alerta(tmp_path):
    ing = _con_discrepancia(tmp_path)
    nuevo = ingest.reaplicar(ing, {ing.documentos[0].doc_id: "impugnacion"})
    d = nuevo.documentos[0]
    assert (d.rol, d.rol_origen) == ("impugnacion", "usuario")
    assert not [a for a in nuevo.alertas if "Jev sugiere" in a] and not [a for a in nuevo.alertas_lectura if "Jev" in a]


def test_fijar_otro_rol_a_mano_tambien_retira_la_alerta_porque_ya_se_reviso(tmp_path):
    ing = _con_discrepancia(tmp_path)
    nuevo = ingest.reaplicar(ing, {ing.documentos[0].doc_id: "anexo"})
    assert nuevo.documentos[0].rol == "anexo"
    assert not [a for a in nuevo.alertas if "Jev sugiere" in a]


def test_sin_tocar_el_documento_la_alerta_sigue_y_no_se_duplica(tmp_path):
    ing = _con_discrepancia(tmp_path)
    nuevo = ingest.reaplicar(ing, {})
    [alerta] = [a for a in nuevo.alertas if "Jev sugiere" in a]
    assert alerta == [a for a in ing.alertas if "Jev sugiere" in a][0]
    assert "«Impugnación»" in alerta and "98 % de confianza" in alerta and "«Fallo de primera instancia»" in alerta
    assert "Aceptar" in alerta and "doc01.txt" in alerta and "0.98" not in alerta and "1a-001" not in alerta


def test_una_alerta_de_jev_guardada_por_una_version_anterior_no_sobrevive_a_reaplicar(tmp_path):
    ing = _con_discrepancia(tmp_path)
    vieja = "1a-001 doc01.txt: Jev sugiere el rol impugnacion (confianza 0.98) y el documento quedó como fallo_a_quo; revisar."
    ing = ing.model_copy(update={"alertas_lectura": [vieja], "alertas": [vieja]})
    nuevo = ingest.reaplicar(ing, {ing.documentos[0].doc_id: "impugnacion"})
    assert not [a for a in nuevo.alertas if "Jev" in a]


def test_por_la_api_guardar_la_sugerencia_aceptada_limpia_la_alerta_del_resumen(tmp_path, monkeypatch, sin_red):
    caso = tmp_path / "caso"
    escribir(caso, P1 + "doc01.txt", FALLO)
    (caso / "config.json").write_text(
        Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False, jev=JevConfig(modo="sombra")).model_dump_json(), encoding="utf-8"
    )
    monkeypatch.setattr(ingest, "cliente_jev", lambda cfg: FakeJev(choice("impugnacion", 0.98)))
    nuevo = api.nuevo(caso)
    assert nuevo["ok"], nuevo["error"]
    [alerta] = [a for a in nuevo["resumen"]["alertas"] if "Jev sugiere" in a]
    assert alerta.startswith("«doc01.txt»: Jev sugiere el rol «Impugnación»")
    doc_id = nuevo["resumen"]["documentos"][0]["doc_id"]
    revisado = api.revisar(caso, {doc_id: "impugnacion"}, None)
    assert revisado["ok"], revisado["error"]
    assert not [a for a in revisado["resumen"]["alertas"] if "Jev" in a]
    assert not [a for a in api.estado(caso)["resumen"]["alertas"] if "Jev" in a]


# --- #144: el OCR tiene un tiempo máximo y falla de forma recuperable ------------------------------------------------------


class OcrQueAgota(OcrFalso):
    def __init__(self) -> None:
        super().__init__()
        self.agotan: set[str] = set()
        self.plazos: list[float] = []

    def reconocer(self, imagen, lang, config=None, timeout=0):
        self.plazos.append(timeout)
        if imagen in self.agotan:
            with self.candado:
                self.llamadas.append(imagen)
            raise RuntimeError("Tesseract process timeout")
        return super().reconocer(imagen, lang, config, timeout)


@pytest.fixture
def ocr(monkeypatch):
    import pypdfium2

    falso = OcrQueAgota()
    monkeypatch.setitem(sys.modules, "pytesseract", type(sys)("pytesseract"))
    sys.modules["pytesseract"].image_to_string = falso.reconocer
    monkeypatch.setattr(pypdfium2, "PdfDocument", lambda ruta: _PdfDe(falso, Path(ruta).stem))
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    monkeypatch.setattr(ingest, "_max_hilos", lambda: 4)
    monkeypatch.delenv("OMP_THREAD_LIMIT", raising=False)
    monkeypatch.delenv("TUTELA2_CACHE_DIR", raising=False)
    return falso


def _cfg(tmp_path: Path) -> Config:
    return Config(ocr=True, cache_dir=str(tmp_path / "cache"))


def test_cada_pagina_se_reconoce_con_un_tiempo_maximo(tmp_path, ocr, monkeypatch):
    monkeypatch.setattr(ingest, "OCR_TIMEOUT_PAGINA_S", 7.0)
    _escaneados(tmp_path, **{"004Escrito": 2})
    ingest.ingerir(tmp_path, _cfg(tmp_path))
    assert ocr.plazos == [7.0, 7.0]


def test_una_pagina_que_pasa_del_tiempo_se_corta_con_una_alerta_y_el_resto_de_la_lectura_sigue(tmp_path, ocr, monkeypatch, caplog):
    monkeypatch.setattr(ingest, "OCR_TIMEOUT_PAGINA_S", 7.0)
    ocr.agotan = {"004Escrito-p2"}
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2})
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        ing = ingest.ingerir(tmp_path, _cfg(tmp_path))
    escrito, fallo_ = ing.documentos
    assert [(p.ocr, p.sin_texto) for p in escrito.paginas] == [(True, False), (False, True), (False, True)]
    assert all(p.ocr for p in fallo_.paginas)
    [alerta] = [a for a in ing.alertas if "004Escrito.pdf" in a]
    assert "el OCR de la página 2 tardó más de 7 s y se cortó" in alerta and "Volver a leer el expediente" in alerta
    assert "Tesseract process timeout" not in alerta and "Tesseract process timeout" in caplog.text
    assert not (tmp_path / "cache" / "ocr-psm1" / escrito.sha256 / "2.txt").exists()
    assert (tmp_path / "cache" / "ocr-psm1" / escrito.sha256 / "1.txt").exists()


def test_volver_a_leer_continua_desde_la_cache_y_recupera_la_pagina_que_se_corto(tmp_path, ocr, monkeypatch):
    ocr.agotan = {"004Escrito-p2"}
    _escaneados(tmp_path, **{"004Escrito": 3})
    primera = ingest.ingerir(tmp_path, _cfg(tmp_path))
    assert [p.sin_texto for p in primera.documentos[0].paginas] == [False, True, True]
    ocr.agotan, ocr.llamadas = set(), []
    segunda = ingest.ingerir(tmp_path, _cfg(tmp_path))
    assert [p.sin_texto for p in segunda.documentos[0].paginas] == [False, False, False]
    assert "004Escrito-p2" in ocr.llamadas and "004Escrito-p1" not in ocr.llamadas
    assert not [a for a in segunda.alertas if "OCR" in a]


def test_el_expediente_tiene_un_tiempo_maximo_de_ocr_y_lo_que_falta_se_deja_para_otra_lectura(tmp_path, ocr, monkeypatch):
    monkeypatch.setattr(ingest, "OCR_TIMEOUT_EXPEDIENTE_S", -1.0)
    _escaneados(tmp_path, **{"004Escrito": 3, "017Fallo": 2, "020Anexo": 4})
    ing = ingest.ingerir(tmp_path, _cfg(tmp_path))
    assert ocr.llamadas == []
    assert all(p.sin_texto and not p.ocr for d in ing.documentos for p in d.paginas)
    [alerta] = [a for a in ing.alertas if "tiempo máximo del OCR" in a]
    assert "quedaron sin leer 9 páginas de 3 documentos escaneados" in alerta
    assert "«004Escrito.pdf», «017Fallo.pdf», «020Anexo.pdf»" in alerta and "Lo ya leído queda guardado" in alerta
    assert not [a for a in ing.alertas if "el OCR falló" in a or "tardó más" in a]
    monkeypatch.setattr(ingest, "OCR_TIMEOUT_EXPEDIENTE_S", 1800.0)
    completa = ingest.ingerir(tmp_path, _cfg(tmp_path))
    assert all(p.ocr for d in completa.documentos for p in d.paginas) and not [a for a in completa.alertas if "OCR" in a]


def test_el_fallo_del_ocr_que_no_es_de_tiempo_no_filtra_el_detalle_tecnico(tmp_path, ocr, caplog):
    ocr.falla_en = {"004Escrito-p1"}
    _escaneados(tmp_path, **{"004Escrito": 2})
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        ing = ingest.ingerir(tmp_path, _cfg(tmp_path))
    [alerta] = [a for a in ing.alertas if "el OCR falló" in a]
    assert "página 1" in alerta and "tesseract murió" not in alerta and "tesseract murió" in caplog.text


@pytest.fixture
def tesseract_colgado(tmp_path, monkeypatch):
    pytest.importorskip("pytesseract")
    pytest.importorskip("pypdfium2")
    pil = pytest.importorskip("PIL.Image")
    binarios = tmp_path / "bin"
    binarios.mkdir()
    falso = binarios / "tesseract"
    falso.write_text('#!/bin/sh\ncase "$1" in --version) echo "tesseract 5.3.0"; exit 0;; esac\nexec sleep 600\n', encoding="utf-8")
    falso.chmod(falso.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{binarios}{os.pathsep}{os.environ['PATH']}")
    pagina = pil.new("RGB", (400, 400), "white")
    destino = io.BytesIO()
    pagina.save(destino, "PDF", resolution=100)
    yield destino.getvalue()
    for proceso in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            if proceso.read_bytes().startswith(b"sleep\x00600"):
                os.kill(int(proceso.parent.name), 9)
        except (OSError, ValueError):
            pass


def _esperar(cliente: TestClient, job_id: str, limite_s: float) -> dict:
    limite = time.monotonic() + escalar(limite_s)
    while time.monotonic() < limite:
        job = cliente.get(f"/api/jobs/{job_id}").json()
        if job["estado"] != "corriendo":
            return job
        time.sleep(0.1)
    raise AssertionError(f"el trabajo seguía «corriendo» pasados {limite_s:g} s")


def test_un_tesseract_colgado_no_deja_el_caso_corriendo_ni_bloquea_el_reintento(tmp_path, monkeypatch, tesseract_colgado):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.setenv("TUTELA2_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("TUTELA2_PROVEEDOR", "fake")
    monkeypatch.setattr(ingest, "OCR_TIMEOUT_PAGINA_S", 1.5, raising=False)
    server.JOBS.clear()
    cliente = TestClient(server.app, base_url="http://127.0.0.1")
    subida = cliente.post(
        "/api/casos", data={"nombre": "Escaneado"}, files=[("files", ("Raiz/01PrimeraInstancia/escaneado.pdf", tesseract_colgado, "application/pdf"))]
    )
    caso = subida.json()["id"]
    for intento in (1, 2):
        job = cliente.post(f"/api/casos/{caso}/run", json={"cmd": "nuevo"})
        assert job.status_code == 200, f"el intento {intento} se rechazó: {job.text}"
        final = _esperar(cliente, job.json()["job_id"], 40)
        assert final["estado"] == "terminado", final["error"]
    resumen = cliente.get(f"/api/casos/{caso}/estado").json()["resumen"]
    [alerta] = [a for a in resumen["alertas"] if "OCR" in a]
    assert "«escaneado.pdf»" in alerta and "tardó más de 1.5 s" in alerta
    assert resumen["documentos"][0]["paginas_sin_texto"] == 1


# --- #124: la identificación no es parte del nombre -------------------------------------------------------------------------


def _acta_con(cedula: str, nit: str) -> str:
    def linea(tipo="", identificacion="", nombre="", apellido="", parte=""):
        return f"{tipo:24}{identificacion:16}{nombre:22}{apellido:22}{parte}".rstrip()

    return "\n".join(
        [
            linea("TIPO ID", "IDENTIFICACIÓN", "NOMBRE", "APELLIDO", "PARTE"),
            linea("CÉDULA DE CIUDADANIA", cedula, "MARTA INÉS", "QUINTERO BEDOYA", "DEMANDANTE/ACCIONANTE"),
            linea("NIT", nit, "EPS HORIZONTE", "SALUD S.A.S.", "DEMANDADO/INDICIADO/CAUSANTE"),
            "GENERADO AUTOMÁTICAMENTE",
        ]
    )


@pytest.mark.parametrize(
    "cedula,nit",
    [
        ("43999101", "800000412"),
        ("43.999.101", "800.000.412-0"),
        ("43999101", "800000412-0"),
        ("1.017.234.567", "900123456-7"),
        ("43.999.101", "800.000.412 - 0"),
        ("999.101", "800.000.412"),
    ],
)
def test_la_cedula_y_el_nit_no_quedan_dentro_del_nombre_con_ningun_formato(cedula, nit):
    alertas: list[str] = []
    acc, dem = ingest._partes_tabla(_acta_con(cedula, nit), alertas)
    assert (acc, dem) == (["MARTA INÉS QUINTERO BEDOYA"], ["EPS HORIZONTE SALUD S.A.S."]) and not alertas


def test_un_nombre_que_empieza_por_un_numero_no_se_toma_y_se_avisa():
    alertas: list[str] = []
    acc, dem = ingest._partes_tabla(_acta_con("43 999 101", "800 000 412 - 0"), alertas)
    assert (acc, dem) == ([], [])
    assert any("nombre del accionante" in a for a in alertas) and any("nombre de la accionada" in a for a in alertas)


def test_un_nombre_que_empieza_con_un_digito_pero_es_una_razon_social_se_conserva():
    acc, dem = ingest._partes_tabla(_acta_con("43.999.101", "800.000.412-0").replace("EPS HORIZONTE", "3M COLOMBIA"), [])
    assert dem == ["3M COLOMBIA SALUD S.A.S."]


def test_el_auto_y_los_metadatos_salen_sin_la_identificacion_cuando_el_acta_la_trae_con_puntos_y_digito_de_verificacion(tmp_path):
    caso_sintetico(tmp_path)
    acta = ACTA.format(rad=CUI, clase="TUTELA").replace("12345678", "12.345.678").replace("80000000019", "800.000.000-1")
    escribir(tmp_path, P1 + "001ActaReparto.txt", acta)
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    assert ing.metadatos.accionante == "MARIA PRUEBA UNO"
    assert ing.metadatos.accionadas == ["ENTIDAD DE PRUEBA S.A. DE MEDELLIN", "OTRA EMPRESA DE PRUEBA"]
    resumen = api._resumen_ingesta(tmp_path, ing)
    assert resumen["auto"]["accionante"] == "MARIA PRUEBA UNO" and resumen["auto"]["accionada"] == "ENTIDAD DE PRUEBA S.A. DE MEDELLIN; OTRA EMPRESA DE PRUEBA"
    assert not any(re.search(r"\d{2,}", a) for a in resumen["alertas"] if "nombre" in a)


# --- #78: confirmar un fallo degradado por su radicado devuelve el rol que le correspondía --------------------------------


@pytest.fixture
def dos_fallos(tmp_path) -> Ingesta:
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "010FalloConError.txt", fallo(JUZGADO_33, OTRO_CUI))
    return ingest.ingerir(tmp_path, SIN_OCR)


def test_el_fallo_degradado_por_su_radicado_recuerda_el_rol_que_le_correspondia(tmp_path, dos_fallos):
    degradado = por_nombre(dos_fallos, "010FalloConError.txt")
    assert degradado.rol == "otro" and degradado.rol_si_es_del_caso == "fallo_a_quo"
    assert degradado.doc_id in dos_fallos.docs_revisar + dos_fallos.docs_ajenos
    assert por_nombre(dos_fallos, "004Fallo.txt").rol_si_es_del_caso is None
    resumen = api._resumen_ingesta(tmp_path, dos_fallos)
    assert next(d for d in resumen["documentos"] if d["doc_id"] == degradado.doc_id)["rol_si_es_del_caso"] == "fallo_a_quo"
    assert next(d for d in resumen["documentos"] if d["nombre"] == "004Fallo.txt")["rol_si_es_del_caso"] is None


def test_confirmar_con_el_rol_recordado_lo_recupera_y_avisa_que_ahora_hay_dos_fallos(dos_fallos):
    degradado = por_nombre(dos_fallos, "010FalloConError.txt")
    nuevo = ingest.reaplicar(dos_fallos, {degradado.doc_id: degradado.rol_si_es_del_caso})
    d = por_nombre(nuevo, "010FalloConError.txt")
    assert (d.rol, d.rol_origen) == ("fallo_a_quo", "usuario")
    assert d.doc_id not in nuevo.docs_revisar and d.doc_id not in nuevo.docs_ajenos
    [aviso] = [a for a in nuevo.alertas if a.startswith("Hay más de un documento con el rol «Fallo de primera instancia»")]
    assert "010FalloConError.txt" in aviso and "004Fallo.txt" in aviso


def test_el_rol_recordado_no_se_ofrece_una_vez_que_el_usuario_fijo_el_rol(tmp_path, dos_fallos):
    degradado = por_nombre(dos_fallos, "010FalloConError.txt")
    nuevo = ingest.reaplicar(dos_fallos, {degradado.doc_id: "otro"})
    resumen = api._resumen_ingesta(tmp_path, nuevo)
    assert next(d for d in resumen["documentos"] if d["doc_id"] == degradado.doc_id)["rol_si_es_del_caso"] is None


def test_el_fallo_unico_con_otro_radicado_sigue_siendo_fallo_y_no_se_degrada(tmp_path):
    caso_sintetico(tmp_path)
    escribir(tmp_path, P1 + "004Fallo.txt", fallo(JUZGADO_33, OTRO_CUI))
    ing = ingest.ingerir(tmp_path, SIN_OCR)
    d = por_nombre(ing, "004Fallo.txt")
    assert d.rol == "fallo_a_quo" and d.rol_si_es_del_caso is None and ing.faltantes == []


@pytest.fixture(autouse=True)
def _sin_procesos_colgados():
    yield
    server.JOBS.clear()
