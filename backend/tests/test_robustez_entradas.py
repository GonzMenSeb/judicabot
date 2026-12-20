from __future__ import annotations

import errno
import json
import sqlite3
from pathlib import Path

import pytest
from test_ediciones_api import caso as caso_real  # noqa: F401
from test_ediciones_api import http, montaje  # noqa: F401
from test_graph import DECISION
from test_ingest import P1, escribir, por_nombre
from test_server import _entorno_intacto, _subir, api, cliente  # noqa: F401
from test_server import caso as caso_servidor  # noqa: F401

from tutela2 import almacenamiento, contexto_documentos, formato_global, ingest, preferencias, resumen_caso, server, termino
from tutela2 import api as api_real
from tutela2.config import Config, Despacho
from tutela2.models import normalizar_decision

PIEZA = "apertura.antecedentes_hechos"
SUSTITUTO = "\ud83d"
SIN_CRUDO = ("[Errno", "readonly", "I/O error", "sqlite", "Traceback")


def _sin_crudo(texto: str) -> None:
    for crudo in SIN_CRUDO:
        assert crudo not in texto.replace("hilo.sqlite", ""), texto


def _lleno(*args, **kwargs):
    raise sqlite3.OperationalError("database or disk is full")


def _solo_lectura(*args, **kwargs):
    raise sqlite3.OperationalError("attempt to write a readonly database")


def _error_de_es(*args, **kwargs):
    raise sqlite3.OperationalError("disk I/O error")


def _danado(*args, **kwargs):
    raise sqlite3.DatabaseError("file is not a database")


@pytest.mark.parametrize(
    ("falla", "codigo"),
    [(_lleno, 507), (_solo_lectura, 503), (_error_de_es, 503), (_danado, 409)],
    ids=["disco lleno", "solo lectura", "error de E/S", "historial dañado"],
)
def test_las_ediciones_traducen_los_errores_del_historial_en_vez_de_mostrar_el_de_sqlite(http, caso_real, monkeypatch, falla, codigo):
    for nombre in ("ediciones", "editar_pieza", "restaurar_pieza", "resolver_pieza"):
        monkeypatch.setattr(api_real, nombre, falla)
    base = f"/api/casos/{caso_real.name}/ediciones"
    respuestas = [
        http.get(base),
        http.put(f"{base}/{PIEZA}", json={"parrafo": 0, "original": "a", "texto": "b"}),
        http.delete(f"{base}/{PIEZA}"),
        http.post(f"{base}/{PIEZA}/resolver", json={"elecciones": []}),
    ]
    for r in respuestas:
        assert r.status_code == codigo, r.text
        _sin_crudo(r.json()["detail"])
        assert "historial" in r.json()["detail"]


@pytest.mark.parametrize(
    ("error", "codigo", "frase"),
    [
        (OSError(errno.ENOSPC, "No space left on device", "/data/casos/x/.datos_caso.json.ab.tmp"), 507, "No hay espacio libre"),
        (OSError(errno.EACCES, "Permission denied", "/data/casos/x/.datos_caso.json.ab.tmp"), 503, "no tiene permiso"),
        (OSError(errno.EROFS, "Read-only file system", "/data/casos/x/.datos_caso.json.ab.tmp"), 503, "solo lectura"),
    ],
)
def test_guardar_el_termino_con_el_disco_roto_responde_503_o_507_en_espanol(cliente, caso_servidor, monkeypatch, error, codigo, frase):
    def falla(caso_dir, nuevo):
        raise error

    monkeypatch.setattr(termino, "guardar_termino", falla)
    r = cliente.put(f"/api/casos/{caso_servidor}/termino", json={"inicio": "2026-11-10", "dias": 5, "unidad": "habiles"})
    assert r.status_code == codigo and frase in r.json()["detail"]
    assert "[Errno" not in r.json()["detail"]


def test_un_error_inesperado_al_guardar_el_termino_no_repite_el_texto_de_la_excepcion(cliente, caso_servidor, monkeypatch):
    def falla(caso_dir, nuevo):
        raise OSError("algo interno en /srv/secreto/casos")

    monkeypatch.setattr(termino, "guardar_termino", falla)
    r = cliente.put(f"/api/casos/{caso_servidor}/termino", json={"inicio": "2026-11-10", "dias": 5, "unidad": "habiles"})
    assert r.status_code == 500 and r.json()["detail"].startswith("No se pudo guardar el término")
    assert "/srv/secreto" not in r.json()["detail"]


@pytest.mark.parametrize("falla", [_lleno, _error_de_es, _danado], ids=["disco lleno", "error de E/S", "historial dañado"])
def test_las_comprobaciones_previas_de_run_traducen_los_errores_del_historial(cliente, caso_servidor, api, falla):
    api.modulo.cambio_del_caso = falla
    r = cliente.post(f"/api/casos/{caso_servidor}/run", json={"cmd": "iniciar"})
    assert r.status_code in (507, 503, 409), r.text
    assert isinstance(r.json()["detail"], str)
    _sin_crudo(r.json()["detail"])
    assert not server.JOBS


def test_un_error_de_sqlite_que_no_es_del_disco_sigue_siendo_500(cliente, caso_servidor, api):
    def bloqueada(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    api.modulo.cambio_del_caso = bloqueada
    sin_excepciones = type(cliente)(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    assert sin_excepciones.post(f"/api/casos/{caso_servidor}/run", json={"cmd": "iniciar"}).status_code == 500


def test_los_mensajes_del_disco_no_repiten_la_palabra_disco_cuando_no_hay_ruta():
    sin_ruta = almacenamiento.describir(OSError(errno.ENOSPC, "No space left on device"))
    assert sin_ruta == "No hay espacio libre en el disco. Libere espacio e intente de nuevo."
    con_ruta = almacenamiento.describir(OSError(errno.ENOSPC, "No space left on device", "/data/casos/a"))
    assert con_ruta == "No hay espacio libre en el disco para escribir en /data/casos/a. Libere espacio e intente de nuevo."
    assert almacenamiento.describir(OSError(errno.EROFS, "ro", "/data/casos/a")) == "/data/casos/a está en un disco de solo lectura. Monte el volumen con permiso de escritura."


def test_el_codigo_http_de_sqlite_distingue_disco_lleno_de_lo_demas():
    assert almacenamiento.codigo_http(sqlite3.OperationalError("database or disk is full")) == 507
    assert almacenamiento.codigo_http(sqlite3.OperationalError("unable to open database file")) == 503
    assert almacenamiento.codigo_http(sqlite3.OperationalError("database is locked")) is None
    assert almacenamiento.traducir(sqlite3.OperationalError("database is locked")) is None
    assert almacenamiento.traducir(sqlite3.DatabaseError("malformed")) == (409, almacenamiento.HILO_DANADO)


@pytest.mark.parametrize(
    "cuerpo",
    ['{"punto": NaN, "otro": Infinity}', '{"punto": "suelto \\ud83d"}', '{"punto": ' + "[" * 5000 + "]" * 5000 + "}"],
    ids=["NaN", "sustituto suelto", "anidado"],
)
def test_un_cuerpo_invalido_responde_422_sin_repetir_lo_recibido(cliente, caso_servidor, cuerpo):
    ruta = f"/api/casos/{caso_servidor}/descartar-correccion"
    sin_excepciones = type(cliente)(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    r = sin_excepciones.post(ruta, content=cuerpo, headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    for error in r.json()["detail"]:
        assert set(error) == {"type", "loc", "msg"}
    assert "suelto" not in r.text and "Infinity" not in r.text


def test_un_arreglo_anidado_a_miles_de_niveles_se_rechaza_con_422(cliente):
    sin_excepciones = type(cliente)(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    r = sin_excepciones.post("/api/modelo", content="[" * 5000 + "]" * 5000, headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body"]


def test_la_validacion_de_siempre_conserva_el_donde_y_el_porque(cliente):
    r = cliente.post("/api/modelo", json={})
    assert r.status_code == 422
    assert r.json()["detail"] == [{"type": "missing", "loc": ["body", "modelo"], "msg": "Field required"}]


def test_una_clave_de_mas_de_1024_caracteres_se_rechaza_y_no_toca_el_entorno(cliente, monkeypatch):
    for ruta, prefijo in (("/api/api-key", "sk-ant-"), ("/api/gemini-key", ""), ("/api/jev-key", "")):
        r = cliente.post(ruta, json={"key": prefijo + "a" * 5000})
        assert r.status_code == 422 and "demasiado larga" in r.json()["detail"], ruta
    import os

    assert not any(len(valor) > 1024 for valor in os.environ.values())


def test_el_modelo_rechazado_no_se_repite_completo_en_el_mensaje(cliente):
    r = cliente.post("/api/modelo", json={"modelo": "x" * 100_000})
    assert r.status_code == 422 and len(r.text) < 400


def test_normalizar_decision_quita_los_sustitutos_sueltos_de_todos_los_textos():
    decision = normalizar_decision(
        {
            **DECISION,
            "decidido_por": f"Juez {SUSTITUTO}",
            "etiqueta_encabezado": f"Etiqueta {SUSTITUTO}",
            "derechos": [{"derecho": f"salud {SUSTITUTO}", "disposicion": "AMPARA"}],
            "ordenes": [{**DECISION["ordenes"][0], "destinatario": f"la EPS {SUSTITUTO}", "condicion": f"si {SUSTITUTO}"}],
        }
    )
    json.dumps(decision, ensure_ascii=False).encode("utf-8")
    assert decision["decidido_por"] == "Juez " and decision["derechos"][0]["derecho"] == "salud "


def test_decidir_con_un_sustituto_suelto_en_un_texto_libre_termina_el_caso(montaje):
    caso, _ = montaje()
    r = api_real.decidir(caso, {**DECISION, "decidido_por": f"Juez {SUSTITUTO}", "etiqueta_encabezado": f"Sentencia {SUSTITUTO}"})
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert SUSTITUTO not in (caso / "decision.json").read_text(encoding="utf-8")


def test_la_configuracion_con_un_sustituto_suelto_se_guarda_limpia(cliente, caso_servidor):
    cfg = cliente.get(f"/api/casos/{caso_servidor}/config").json()
    cuerpo = json.dumps({**cfg, "dataset_csv_url": f"https://ejemplo.test/a{SUSTITUTO}b"})
    r = cliente.put(f"/api/casos/{caso_servidor}/config", content=cuerpo, headers={"content-type": "application/json"})
    assert r.status_code == 200 and r.json()["dataset_csv_url"] == "https://ejemplo.test/ab"


def _txt(tmp_path: Path, contenido: bytes, nombre: str = "escrito.txt") -> Path:
    ruta = tmp_path / nombre
    ruta.write_bytes(contenido)
    return ruta


TEXTO = "Acción de tutela. Señor Juez: la accionante MARÍA NÚÑEZ solicita el amparo de su mínimo vital y su salud."


@pytest.mark.parametrize(
    "contenido",
    [
        TEXTO.encode("utf-8"),
        b"\xef\xbb\xbf" + TEXTO.encode("utf-8"),
        TEXTO.encode("utf-16"),
        b"\xff\xfe\x00\x00" + TEXTO.encode("utf-32-le"),
    ],
    ids=["utf-8", "utf-8 con BOM", "utf-16 con BOM", "utf-32 con BOM"],
)
def test_un_txt_en_utf_se_lee_completo_y_sin_aviso(tmp_path, contenido):
    paginas, alertas, ilegible = ingest._leer_documento(_txt(tmp_path, contenido), "1a-001")
    assert ilegible == "" and alertas == []
    assert paginas[0].texto == TEXTO


@pytest.mark.parametrize("fin", ["\r\n", "\r"], ids=["CRLF", "CR"])
@pytest.mark.parametrize("codificar", [lambda t: t.encode("utf-8"), lambda t: t.encode("utf-16"), lambda t: t.encode("cp1252")], ids=["utf-8", "utf-16", "ansi"])
def test_un_txt_con_saltos_de_linea_de_windows_se_lee_con_saltos_normales(tmp_path, fin, codificar):
    texto = f"Antecedentes del caso{fin}RESUELVE{fin}Primero. Se confirma la sentencia de primera instancia."
    paginas, _, ilegible = ingest._leer_documento(_txt(tmp_path, codificar(texto)), "1a-004")
    assert ilegible == "" and "\r" not in paginas[0].texto
    assert paginas[0].texto.splitlines()[1] == "RESUELVE"
    assert contexto_documentos._RESUELVE.search(paginas[0].texto)


def test_un_txt_en_ansi_se_lee_como_windows_1252_y_avisa(tmp_path):
    paginas, alertas, ilegible = ingest._leer_documento(_txt(tmp_path, TEXTO.encode("cp1252")), "1a-002")
    assert ilegible == "" and paginas[0].texto == TEXTO and "�" not in paginas[0].texto
    assert alertas == [f"1a-002 escrito.txt: {ingest.AVISO_ANSI}"] and "Windows-1252" in alertas[0]


@pytest.mark.parametrize(
    ("contenido", "causa"),
    [
        (b"", "el archivo está vacío (0 bytes)"),
        (b"%PDF-1.7\n%\xe4\xfc\xf6\xdf\n" + bytes(range(256)) * 4, "no es un archivo de texto"),
        (b"PK\x03\x04" + bytes(100), "no es un archivo de texto"),
        (b"Hola\x00mundo\x00" * 50, "no es un archivo de texto"),
    ],
    ids=["vacío", "pdf renombrado", "docx renombrado", "bytes nulos"],
)
def test_un_txt_vacio_o_binario_se_trata_como_un_archivo_ilegible(tmp_path, contenido, causa):
    paginas, alertas, ilegible = ingest._leer_documento(_txt(tmp_path, contenido), "1a-003")
    assert paginas == [] and ilegible.startswith(causa)
    assert alertas == [f"No se pudo leer «escrito.txt»: {ilegible}. {alertas[0].split('. ', 1)[1]}"]
    assert "Errno" not in alertas[0]


def test_los_txt_ilegibles_o_en_ansi_quedan_explicados_en_el_caso(tmp_path):
    escribir(tmp_path, P1 + "001Escrito.txt", "Escrito de tutela. " * 10)
    base = tmp_path / "insumos" / P1
    (base / "vacio.txt").write_bytes(b"")
    (base / "renombrado.txt").write_bytes(b"%PDF-1.4\n" + bytes(300))
    (base / "ansi.txt").write_bytes(("Acción de tutela, señor Juez. " * 10).encode("cp1252"))
    ing = ingest.ingerir(tmp_path, Config(ocr=False))

    assert por_nombre(ing, "001Escrito.txt").motivo_ilegible == ""
    assert por_nombre(ing, "vacio.txt").motivo_ilegible == "el archivo está vacío (0 bytes)"
    assert por_nombre(ing, "renombrado.txt").motivo_ilegible.startswith("no es un archivo de texto")
    assert por_nombre(ing, "ansi.txt").motivo_ilegible == ""
    assert "�" not in por_nombre(ing, "ansi.txt").texto() and "Acción de tutela, señor Juez." in por_nombre(ing, "ansi.txt").texto()
    for nombre in ("vacio.txt", "renombrado.txt"):
        assert any(a.startswith(f"No se pudo leer «{nombre}»") for a in ing.alertas)
    assert any("ansi.txt" in a and "Windows-1252" in a for a in ing.alertas)


def test_la_escala_del_ocr_respeta_el_tope_de_pixeles():
    normal = ingest._escala_ocr(612, 792)
    assert normal == pytest.approx(ingest.OCR_DPI / 72)
    a2 = ingest._escala_ocr(1191, 1684)
    assert a2 == pytest.approx(ingest.OCR_DPI / 72)
    a1, a0 = ingest._escala_ocr(1684, 2384), ingest._escala_ocr(2384, 3370)
    assert 200 / 72 < a1 < ingest.OCR_DPI / 72
    assert 150 / 72 <= a0 < a1
    for lado in (3000, 14400, 200_000):
        escala = ingest._escala_ocr(lado, lado)
        assert escala < ingest.OCR_DPI / 72
        assert (lado * escala) ** 2 <= ingest.MAX_PIXELES_OCR * 1.0001


def test_renderizar_una_pagina_enorme_no_pasa_del_tope_de_pixeles(tmp_path, monkeypatch):
    from pypdf import PdfWriter

    monkeypatch.setattr(ingest, "MAX_PIXELES_OCR", 2_000_000)
    ruta = tmp_path / "enorme.pdf"
    escritor = PdfWriter()
    escritor.add_blank_page(14400, 14400)
    with ruta.open("wb") as f:
        escritor.write(f)
    pdf = ingest._PdfOcr(ruta)
    try:
        imagen = ingest._renderizar(pdf, 1)
    finally:
        pdf.close()
    ancho, alto = imagen.size
    assert ancho * alto <= 2_000_000 * 1.01


def test_el_formato_global_con_bom_se_lee(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path))
    despacho = Despacho(nombre="JUZGADO PRIMERO PENAL MUNICIPAL DE PRUEBA", juez="JUEZ DE PRUEBA")
    formato_global.guardar_formato(despacho, "A")
    ruta = formato_global.archivo_formato()
    ruta.write_bytes(b"\xef\xbb\xbf" + ruta.read_bytes())
    leido = formato_global.leer_formato()
    assert leido is not None and leido[0].juez == "JUEZ DE PRUEBA" and leido[1] == "A"


def test_las_preferencias_con_bom_se_leen(tmp_path):
    archivo = tmp_path / ".preferencias.json"
    archivo.write_bytes(b"\xef\xbb\xbf" + json.dumps({"effort": "low", "max_tokens": 32000}).encode())
    prefs = preferencias.leer(archivo)
    assert prefs.effort == "low" and prefs.max_tokens == 32000


def test_un_enlace_simbolico_dentro_de_casos_no_es_un_caso(tmp_path):
    raiz = tmp_path / "casos"
    (raiz / "real").mkdir(parents=True)
    fuera = tmp_path / "otro"
    fuera.mkdir()
    (raiz / "enlace").symlink_to(fuera, target_is_directory=True)
    (raiz / "roto").symlink_to(tmp_path / "no-existe", target_is_directory=True)
    assert resumen_caso.nombres_de_casos(raiz) == ["real"]


def test_la_lista_de_casos_no_escribe_fuera_de_casos_por_un_enlace(cliente, tmp_path):
    raiz = server.casos_dir()
    raiz.mkdir(parents=True, exist_ok=True)
    fuera = tmp_path / "archivo-externo"
    fuera.mkdir()
    (raiz / "enlace").symlink_to(fuera, target_is_directory=True)
    assert cliente.get("/api/casos").json() == []
    assert list(fuera.iterdir()) == []
