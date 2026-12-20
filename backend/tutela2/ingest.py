from __future__ import annotations

import codecs
import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from .clasificar import (
    MIN_CHARS_FALLO,
    candidato,
    clasificar,
    extraer_cuis,
    largo_visible,
    miles,
    remitente,
    resolver_caso,
    texto_cabecera,
)
from .clasificar import plano as _plano
from . import agencia, almacenamiento, contexto_documentos, eventos, marcadores_reparto, radicado_ajeno, recursos
from .config import VARIABLE_CACHE, Config
from .contexto_documentos import AVISO_REVISAR
from .cuentas import cuenta
from .jev import JevClient, cliente_jev
from .jev_roles import OpinionRol, aplicar, segunda_opinion
from .letras import letras_a_entero, letras_a_numero
from .models import Doc, Fechas, Ingesta, Metadatos, Pagina, Rol
from .radicado import Juzgado, juzgado_de_radicado, nombre_juzgado
from .radicado_ajeno import Declaracion

log = logging.getLogger("tutela2")

MIN_CHARS_PAGINA = 30
OCR_DPI = 300
MAX_PIXELES_OCR = 36_000_000
OCR_TIMEOUT_PAGINA_S = 120.0
OCR_TIMEOUT_EXPEDIENTE_S = 1800.0
EXTENSIONES = {".pdf", ".docx", ".txt"}
ROLES_OBLIGATORIOS = ("escrito_tutela", "fallo_a_quo", "impugnacion")
ROLES_ESPERADOS = ("auto_admisorio", "auto_concede_impugnacion", "acta_reparto_2a")


def _limpiar(texto: str) -> str:
    return texto.replace("​", "").replace("﻿", "").replace("\xa0", " ").strip()


def es_segunda(carpeta: str) -> bool:
    c = _plano(carpeta)
    return (
        re.match(r"02(?!\d)", c) is not None
        or "segunda" in c
        or re.match(r"\s*2\s*(?:a|da|nda)?[\s._-]*instancia", c) is not None
        or re.search(r"\bcircuito\b", c) is not None
    )


def _es_primera(carpeta: str) -> bool:
    c = _plano(carpeta)
    return re.match(r"01(?!\d)\W*(?:primera|1a|instancia)", c) is not None or "primera" in c


_PDFIUM = threading.RLock()


def _max_hilos() -> int:
    """Trabajadores de lectura: los que calcula recursos.plan_ocr según la memoria del contenedor y sus CPU (o TUTELA2_OCR_WORKERS)."""
    return recursos.plan_ocr().trabajadores


_POOL = threading.Lock()
_POOL_COMPARTIDO: tuple[int, ThreadPoolExecutor] | None = None


def _pool_lectura() -> ThreadPoolExecutor:
    """El único grupo de trabajadores del proceso: todos los casos que se leen a la vez comparten estos hilos, en vez de abrir
    uno propio por caso (con 3 casos y 6 CPU eran 18 tesseract a la vez)."""
    global _POOL_COMPARTIDO
    n = _max_hilos()
    with _POOL:
        if _POOL_COMPARTIDO is None or _POOL_COMPARTIDO[0] != n:
            if _POOL_COMPARTIDO is not None:
                _POOL_COMPARTIDO[1].shutdown(wait=False)
            recursos.evitar_fragmentacion()
            _POOL_COMPARTIDO = (n, ThreadPoolExecutor(max_workers=n, thread_name_prefix="lectura"))
        return _POOL_COMPARTIDO[1]


_OMP = threading.Lock()
_OMP_USUARIOS = 0
_OMP_PREVIO: str | None = None


@contextmanager
def _un_hilo_por_tesseract():
    """OMP_THREAD_LIMIT=1 mientras haya alguna lectura en curso; el valor anterior se restituye al terminar la última.

    La variable es del proceso: con dos casos leyéndose a la vez, guardar y restituir por caso dejaba el valor del primero."""
    global _OMP_USUARIOS, _OMP_PREVIO
    with _OMP:
        if _OMP_USUARIOS == 0:
            _OMP_PREVIO = os.environ.get("OMP_THREAD_LIMIT")
            os.environ["OMP_THREAD_LIMIT"] = "1"
        _OMP_USUARIOS += 1
    try:
        yield
    finally:
        with _OMP:
            _OMP_USUARIOS -= 1
            if _OMP_USUARIOS == 0:
                if _OMP_PREVIO is None:
                    os.environ.pop("OMP_THREAD_LIMIT", None)
                else:
                    os.environ["OMP_THREAD_LIMIT"] = _OMP_PREVIO


def _sha256(ruta: Path) -> str:
    with ruta.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _partir(texto: str) -> list[str]:
    partes = texto.split("\f")
    if texto.endswith("\f"):
        partes.pop()
    return partes


def _textos_pdfium(ruta: Path) -> list[str]:
    import pypdfium2

    with _PDFIUM:
        pdf = pypdfium2.PdfDocument(str(ruta))
        try:
            return [p.get_textpage().get_text_range() for p in pdf]
        finally:
            pdf.close()


def _textos_pypdf(ruta: Path) -> list[str]:
    try:
        lector = PdfReader(str(ruta))
        if lector.is_encrypted:
            lector.decrypt("")
        return [p.extract_text() or "" for p in lector.pages]
    except Exception as e:
        try:
            return _textos_pdfium(ruta)
        except Exception:
            raise e


def _textos_pdf(ruta: Path) -> list[str]:
    if shutil.which("pdftotext"):
        try:
            r = subprocess.run(
                ["pdftotext", "-layout", "-enc", "UTF-8", str(ruta), "-"],
                capture_output=True,
                timeout=180,
            )
            if r.returncode == 0:
                return _partir(r.stdout.decode("utf-8", errors="replace"))
            log.warning("pdftotext falló en %s, se usa pypdf", ruta.name)
        except (subprocess.TimeoutExpired, OSError) as e:
            log.warning(
                "pdftotext no disponible para %s (%s), se usa pypdf", ruta.name, e
            )
    return _textos_pypdf(ruta)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def _texto_parrafo(p) -> str:
    partes: list[str] = []

    def rec(e) -> None:
        for c in e:
            if c.tag == _W + "t":
                partes.append(c.text or "")
            elif c.tag == _W + "tab":
                partes.append(" ")
            elif c.tag == _W + "br":
                partes.append("\n")
            elif c.tag not in (_W + "txbxContent", _MC_FALLBACK):
                rec(c)

    rec(p)
    return "".join(partes)


def _cuadros_de_texto(p):
    for tb in p.iter(_W + "txbxContent"):
        for a in tb.iterancestors():
            if a is p:
                yield tb
                break
            if a.tag in (_W + "txbxContent", _MC_FALLBACK):
                break


def _lineas_docx(el) -> list[str]:
    lineas: list[str] = []
    for hijo in el.iterchildren():
        if hijo.tag == _W + "p":
            lineas.append(_texto_parrafo(hijo))
            for tb in _cuadros_de_texto(hijo):
                lineas += _lineas_docx(tb)
        elif hijo.tag == _W + "tbl":
            for fila in hijo.iterchildren(_W + "tr"):
                celdas = [
                    " ".join(x.strip() for x in _lineas_docx(c) if x.strip())
                    for c in fila.iterchildren(_W + "tc")
                ]
                lineas.append(" | ".join(celdas))
        elif hijo.tag != _MC_FALLBACK and hijo.tag != _W + "sectPr":
            lineas += _lineas_docx(hijo)
    return lineas


def _textos_docx(ruta: Path) -> list[str]:
    doc = Document(str(ruta))
    lineas: list[str] = []
    vistos: set[str] = set()
    for sec in doc.sections:
        for hf in (sec.header, sec.footer):
            if hf.is_linked_to_previous:
                continue
            bloque = "\n".join(_lineas_docx(hf._element))
            if bloque.strip() and bloque not in vistos:
                vistos.add(bloque)
                lineas.append(bloque)
    lineas += _lineas_docx(doc.element.body)
    return ["\n".join(lineas)]


class NoEsTexto(Exception):
    """Un archivo con extensión .txt que en realidad es binario (un PDF, un Word, una imagen) o trae bytes nulos."""


_FIRMAS_BINARIAS = (b"%PDF-", b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"Rar!", b"7z\xbc\xaf")
AVISO_ANSI = (
    "no está en UTF-8: se leyó como Windows-1252 (ANSI). Revise que las tildes y la «ñ» salgan bien en la evidencia; "
    "si no, guárdelo como UTF-8 (o conviértalo a PDF) y cree el caso de nuevo."
)


def _decodificar_txt(ruta: Path) -> tuple[str, str | None]:
    crudo = ruta.read_bytes()
    if not crudo:
        raise ValueError("archivo vacío")
    if crudo.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return crudo.decode("utf-32", errors="replace"), None
    if crudo.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return crudo.decode("utf-16", errors="replace"), None
    if crudo.startswith(_FIRMAS_BINARIAS) or b"\x00" in crudo:
        raise NoEsTexto(ruta.name)
    try:
        return crudo.decode("utf-8"), None
    except UnicodeDecodeError:
        return crudo.decode("cp1252", errors="replace"), AVISO_ANSI


def _leer_txt(ruta: Path) -> tuple[str, str | None]:
    """El texto de un .txt y, si hubo que adivinar su codificación, el aviso para quien lo revisa.

    Lee UTF-8 (con o sin BOM) y UTF-16/32 con BOM; cualquier otra cosa se toma por Windows-1252, que es lo que guarda el Bloc de
    notas «ANSI». Un archivo vacío o con firma de PDF, Word, imagen o comprimido (o con bytes nulos) no es texto. Los saltos de
    línea de Windows (``\\r\\n``) y de Mac antiguo (``\\r``) pasan a ``\\n``, como hacía ``Path.read_text``."""
    texto, aviso = _decodificar_txt(ruta)
    return texto.replace("\r\n", "\n").replace("\r", "\n"), aviso


def _textos(ruta: Path) -> list[str]:
    ext = ruta.suffix.lower()
    if ext == ".pdf":
        return _textos_pdf(ruta)
    if ext == ".docx":
        return _textos_docx(ruta)
    return _partir(_leer_txt(ruta)[0])


def _ocr_disponible() -> bool:
    if not shutil.which("tesseract"):
        return False
    try:
        import pypdfium2  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return True


_PALABRA = re.compile(r"[^\W\d_]+")
MIN_TOKENS_LEGIBLE = 20
MIN_PROPORCION_LEGIBLE = 0.4


def _legible(texto: str) -> bool:
    tokens = texto.split()
    if len(tokens) < MIN_TOKENS_LEGIBLE:
        return True
    buenos = sum(
        1
        for t in tokens
        if _PALABRA.fullmatch(t.strip(".,;:()\"'")) and re.search(r"[aeiouáéíóú]", t.lower())
    )
    return buenos / len(tokens) >= MIN_PROPORCION_LEGIBLE


class _PdfOcr:
    def __init__(self, ruta: Path) -> None:
        self._ruta = ruta
        self._pdf = None

    def __getitem__(self, i: int):
        with _PDFIUM:
            if self._pdf is None:
                import pypdfium2

                self._pdf = pypdfium2.PdfDocument(str(self._ruta))
            return self._pdf[i]

    def close(self) -> None:
        with _PDFIUM:
            pdf, self._pdf = self._pdf, None
            if pdf is not None:
                pdf.close()


def _max_pixeles() -> int:
    """MAX_PIXELES_OCR, o menos si el presupuesto de memoria del contenedor no deja que una sola página ocupe tanto."""
    return min(MAX_PIXELES_OCR, recursos.plan_ocr().pixeles_max)


COBERTURA_IMAGEN_ESCANEADA = 0.6


def _escala_nativa(pagina, ancho_pt: float, alto_pt: float) -> float | None:
    """Escala a la que la imagen que cubre la página se dibuja píxel a píxel; None si no hay una (o si no se puede saber).

    Un PDF que declara 72 dpi para un escaneo de 300 dpi (pasa cuando la herramienta que convirtió las imágenes a PDF no recibió la densidad) tiene una página de metros:
    renderizarla a 300 dpi solo estira la imagen. Más píxeles que los de la imagen no traen más texto."""
    try:
        import pypdfium2.raw as raw

        mejor = None
        for objeto in pagina.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=1):
            izquierda, abajo, derecha, arriba = objeto.get_bounds()
            ancho, alto = derecha - izquierda, arriba - abajo
            px_ancho, px_alto = objeto.get_px_size()
            if min(ancho, alto, px_ancho, px_alto) <= 0 or ancho * alto < COBERTURA_IMAGEN_ESCANEADA * ancho_pt * alto_pt:
                continue
            escala = max(px_ancho / ancho, px_alto / alto)
            mejor = escala if mejor is None else max(mejor, escala)
        return mejor
    except Exception:
        return None


def _escala_ocr(ancho_pt: float, alto_pt: float, pagina=None) -> float:
    """Escala de render para el OCR: la de OCR_DPI, o menor si la imagen pasaría de _max_pixeles() (una A2 a 300 dpi son 35 millones;
    una A0 queda en unos 150 dpi, donde el texto de 11 pt se sigue leyendo). Con la ``pagina`` a mano, una escala reducida nunca pasa
    de la resolución propia de la imagen escaneada que la llena."""
    escala = OCR_DPI / 72
    area = ancho_pt * alto_pt * escala * escala
    tope = _max_pixeles()
    if area <= tope:
        return escala
    escala *= (tope / area) ** 0.5
    nativa = _escala_nativa(pagina, ancho_pt, alto_pt) if pagina is not None else None
    return min(escala, nativa) if nativa else escala


def _pixeles_de_la_pagina(pdf, n: int) -> float:
    """Los píxeles que tendrá la imagen de la página ``n`` para el OCR (lo que fija su costo en memoria)."""
    with _PDFIUM:
        pagina = pdf[n - 1]
        try:
            ancho, alto = pagina.get_size()
            escala = _escala_ocr(ancho, alto, pagina)
            return ancho * escala * alto * escala
        finally:
            pagina.close()


def _renderizar(pdf, n: int):
    with _PDFIUM:
        pagina = pdf[n - 1]
        try:
            ancho, alto = pagina.get_size()
            return pagina.render(scale=_escala_ocr(ancho, alto, pagina)).to_pil()
        finally:
            pagina.close()


def _de_cache(f: Path) -> str | None:
    try:
        return f.read_text(encoding="utf-8")
    except OSError:
        return None


class OcrTiempoAgotado(Exception):
    """El OCR de una página pasó del tiempo máximo y se cortó, o la fase de OCR del expediente se quedó sin tiempo."""

    def __init__(self, causa: str) -> None:
        super().__init__(causa)
        self.causa = causa


def _es_tiempo_agotado(e: BaseException) -> bool:
    return isinstance(e, OcrTiempoAgotado) or (isinstance(e, RuntimeError) and "timeout" in str(e).lower())


def _ocr_pagina(pdf, n: int, sha: str, dir_cache: Path) -> str:
    import pytesseract

    f = dir_cache / sha / f"{n}.txt"
    en_cache = _de_cache(f)
    if en_cache is not None:
        return en_cache
    with recursos.PRESUPUESTO_OCR.reservar(recursos.costo_pagina(_pixeles_de_la_pagina(pdf, n))):
        imagen = _renderizar(pdf, n)
        try:
            crudo = pytesseract.image_to_string(imagen, lang="spa", config="--psm 1", timeout=OCR_TIMEOUT_PAGINA_S)
        except RuntimeError as e:
            if _es_tiempo_agotado(e):
                raise OcrTiempoAgotado("pagina") from e
            raise
        finally:
            del imagen
    texto = _limpiar(crudo)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(texto, encoding="utf-8")
        tmp.replace(f)
    except OSError as e:
        log.warning("No se pudo escribir la caché de OCR %s: %s", f, e)
    return texto


_VOLVER_A_DESCARGAR = "Vuelva a descargarlo o pida otra copia y cree el caso de nuevo."
_GUARDAR_DE_NUEVO = "Ábralo y guárdelo de nuevo como PDF, o pida otra copia, y cree el caso de nuevo."


def _causa_de_lectura(ruta: Path, e: Exception) -> tuple[str, str]:
    """Qué le pasó a un archivo que no se pudo abrir y qué puede hacer quien lo subió, en español y sin rutas del servidor.

    El detalle técnico de la excepción (que puede ser inglés y traer la ruta del disco) va solo al registro."""
    tamano = ruta.stat().st_size if ruta.exists() else -1
    if tamano == 0:
        return "el archivo está vacío (0 bytes)", _VOLVER_A_DESCARGAR
    ext = ruta.suffix.lower()
    if ext == ".pdf":
        if type(e).__name__ in ("FileNotDecryptedError", "WrongPasswordError"):
            return (
                "el PDF está protegido con contraseña",
                "Quite la protección (ábralo y guárdelo sin contraseña) o pida una copia sin protección, y cree el caso de nuevo.",
            )
        return (
            "no es un PDF válido o está dañado (por ejemplo, una descarga cortada o una página web guardada como PDF)",
            _GUARDAR_DE_NUEVO,
        )
    if ext == ".docx":
        return (
            "no es un documento de Word válido o está dañado",
            "Ábralo en Word y guárdelo de nuevo como .docx o PDF, o pida otra copia, y cree el caso de nuevo.",
        )
    if isinstance(e, NoEsTexto):
        return (
            "no es un archivo de texto (parece un PDF, un Word, una imagen o un comprimido con la extensión .txt)",
            "Ábralo con su programa, guárdelo como PDF (o como texto en UTF-8) y cree el caso de nuevo.",
        )
    return "no se pudo abrir el archivo", "Compruebe que se abre en su equipo o pida otra copia, y cree el caso de nuevo."


def _leer_documento(ruta: Path, doc_id: str) -> tuple[list[Pagina], list[str], str]:
    """(páginas, alertas, por qué no se pudo abrir el archivo; vacío si se abrió)."""
    alertas: list[str] = []
    try:
        if ruta.suffix.lower() == ".txt":
            texto, aviso = _leer_txt(ruta)
            textos = _partir(texto)
            if aviso:
                alertas.append(f"{doc_id} {ruta.name}: {aviso}")
        else:
            textos = _textos(ruta)
    except Exception as e:
        log.warning("No se pudo leer %s: %s", ruta, e)
        causa, accion = _causa_de_lectura(ruta, e)
        return [], [f"No se pudo leer «{ruta.name}»: {causa}. {accion}"], causa
    paginas = []
    for i, t in enumerate(textos, 1):
        t = _limpiar(t)
        paginas.append(Pagina(n=i, texto=t, sin_texto=len(t) < MIN_CHARS_PAGINA))
    if ruta.suffix.lower() == ".docx" and sum(len(p.texto) for p in paginas) < MIN_CHARS_PAGINA:
        alertas.append(
            f"{doc_id} {ruta.name}: el Word no tiene texto extraíble; conviértalo a PDF."
        )
    return paginas, alertas, ""


def _necesita_ocr(ruta: Path, paginas: list[Pagina]) -> bool:
    return ruta.suffix.lower() == ".pdf" and any(p.sin_texto for p in paginas)


def _emitir_documento(d: Doc, paginas: list[Pagina], alertas: list[str], _motivo: str, n_hecho: int, n_total: int) -> None:
    n_ocr = sum(1 for p in paginas if p.ocr)
    n_sin = sum(1 for p in paginas if p.sin_texto)
    eventos.emitir(
        "ingesta",
        "lee",
        f"{d.ruta}: {len(paginas)} página{'' if len(paginas) == 1 else 's'}"
        + (f", {n_ocr} {'leída' if n_ocr == 1 else 'leídas'} con OCR" if n_ocr else "")
        + (f", {n_sin} sin texto legible" if n_sin else "")
        + ".",
        {
            "doc_id": d.doc_id,
            "archivo": d.ruta,
            "paginas": len(paginas),
            "ocr": n_ocr,
            "sin_texto": n_sin,
            "alertas": alertas,
            "n_hecho": n_hecho,
            "n_total": n_total,
        },
    )


def _leer_expediente(
    archivos: list[Path], docs: list[Doc], dir_cache: Path | None
) -> list[tuple[list[Pagina], list[str], str]]:
    leidos: list = [None] * len(docs)
    terminados = 0

    def terminar(i: int) -> None:
        nonlocal terminados
        terminados += 1
        _emitir_documento(docs[i], *leidos[i], terminados, len(docs))

    pool = _pool_lectura()
    futuros = {
        pool.submit(_leer_documento, ruta, d.doc_id): i
        for i, (ruta, d) in enumerate(zip(archivos, docs))
    }
    try:
        con_ocr: list[int] = []
        for futuro in as_completed(futuros):
            i = futuros[futuro]
            leidos[i] = futuro.result()
            if dir_cache is not None and _necesita_ocr(archivos[i], leidos[i][0]):
                con_ocr.append(i)
            else:
                terminar(i)
        if con_ocr:
            _leer_con_ocr(pool, sorted(con_ocr), archivos, docs, leidos, dir_cache, terminar)
    finally:
        for futuro in futuros:
            futuro.cancel()
    return leidos


def _leer_con_ocr(
    pool: ThreadPoolExecutor,
    indices: list[int],
    archivos: list[Path],
    docs: list[Doc],
    leidos: list[tuple[list[Pagina], list[str], str]],
    dir_cache: Path,
    terminar,
) -> None:
    pdfs = {i: _PdfOcr(archivos[i]) for i in indices}
    textos: dict[int, dict[int, str]] = {i: {} for i in indices}
    fallos: dict[int, dict[int, BaseException]] = {i: {} for i in indices}
    cola: list[tuple[int, int]] = []
    total = 0
    for i in indices:
        for p in leidos[i][0]:
            if not p.sin_texto:
                continue
            total += 1
            texto = _de_cache(dir_cache / docs[i].sha256 / f"{p.n}.txt")
            if texto is None:
                cola.append((i, p.n))
            else:
                textos[i][p.n] = texto
    hecho = total - len(cola)
    eventos.emitir(
        "ingesta",
        "lee",
        f"OCR: {cuenta(len(indices), 'documento escaneado', 'documentos escaneados')}, "
        f"{cuenta(total, 'página', 'páginas')} por leer"
        + (f" ({hecho} ya en caché)" if hecho else "")
        + ".",
        {"ocr_documentos": len(indices), "ocr_paginas": total, "desde_cache": hecho},
    )
    pendientes = Counter(i for i, _ in cola)
    candado = threading.Lock()
    primer_fallo: dict[int, int] = {}
    plazo = time.monotonic() + OCR_TIMEOUT_EXPEDIENTE_S
    sin_tiempo: list[tuple[int, int]] = []

    def reconocer(i: int, n: int) -> str | None:
        with candado:
            tope = primer_fallo.get(i)
        if tope is not None and n > tope:
            return None
        try:
            if time.monotonic() > plazo:
                raise OcrTiempoAgotado("expediente")
            return _ocr_pagina(pdfs[i], n, docs[i].sha256, dir_cache)
        except Exception:
            with candado:
                primer_fallo[i] = min(primer_fallo.get(i, n), n)
            raise

    def cerrar(i: int) -> None:
        paginas, alertas, _ = leidos[i]
        nombre = archivos[i].name
        for p in paginas:
            if not p.sin_texto:
                continue
            if p.n in fallos[i]:
                e = fallos[i][p.n]
                log.warning("OCR falló en %s, página %s: %r", nombre, p.n, e.__cause__ or e)
                if isinstance(e, OcrTiempoAgotado) and e.causa == "expediente":
                    sin_tiempo.append((i, sum(1 for q in paginas if q.sin_texto and q.n >= p.n)))
                elif _es_tiempo_agotado(e):
                    alertas.append(
                        f"«{nombre}»: el OCR de la página {p.n} tardó más de {OCR_TIMEOUT_PAGINA_S:g} s y se cortó; esa página y las siguientes "
                        f"quedan sin leer. Use «Volver a leer el expediente» para intentarlo de nuevo (lo ya leído queda guardado) "
                        "o pida una versión del archivo con texto."
                    )
                else:
                    alertas.append(
                        f"«{nombre}»: el OCR falló en la página {p.n}; esa página y las siguientes quedan sin leer. "
                        "Use «Volver a leer el expediente» para intentarlo de nuevo o pida una versión del archivo con texto."
                    )
                break
            texto = textos[i][p.n]
            if len(texto) >= MIN_CHARS_PAGINA and _legible(texto):
                p.texto, p.ocr, p.sin_texto = texto, True, False
        pdfs[i].close()
        terminar(i)

    futuros: dict = {}
    try:
        for i in indices:
            if not pendientes[i]:
                cerrar(i)
        futuros = {pool.submit(reconocer, i, n): (i, n) for i, n in cola}
        for futuro in as_completed(futuros):
            i, n = futuros[futuro]
            hecho += 1
            error = futuro.exception()
            if error is not None:
                fallos[i][n] = error
                if _es_tiempo_agotado(error) and not (isinstance(error, OcrTiempoAgotado) and error.causa == "expediente"):
                    eventos.emitir(
                        "ingesta",
                        "lee",
                        f"OCR: {docs[i].ruta}, la página {n} tardó más de {OCR_TIMEOUT_PAGINA_S:g} s y se omitió.",
                        {"doc_id": docs[i].doc_id, "archivo": docs[i].ruta, "pagina": n, "ocr_tiempo_agotado": True},
                    )
            elif (texto := futuro.result()) is not None:
                textos[i][n] = texto
                eventos.emitir(
                    "ingesta",
                    "lee",
                    f"OCR: {docs[i].ruta}, página {n} de {len(leidos[i][0])}.",
                    {
                        "doc_id": docs[i].doc_id,
                        "archivo": docs[i].ruta,
                        "pagina": n,
                        "paginas": len(leidos[i][0]),
                        "ocr": True,
                        "n_ocr_hecho": hecho,
                        "n_ocr_total": total,
                    },
                )
            pendientes[i] -= 1
            if not pendientes[i]:
                cerrar(i)
    finally:
        for futuro in futuros:
            futuro.cancel()
        for pdf in pdfs.values():
            pdf.close()
        recursos.devolver_memoria()
        log.info("OCR terminado (%s): %s.", cuenta(total, "página"), recursos.uso_de_memoria())
    if sin_tiempo:
        sin_tiempo.sort()
        nombres = [archivos[i].name for i, _ in sin_tiempo]
        quienes = ", ".join(f"«{n}»" for n in nombres[:3]) + (f" y {len(nombres) - 3} más" if len(nombres) > 3 else "")
        leidos[sin_tiempo[0][0]][1].append(
            f"Se agotó el tiempo máximo del OCR del expediente ({OCR_TIMEOUT_EXPEDIENTE_S / 60:g} min): quedaron sin leer "
            f"{cuenta(sum(n for _, n in sin_tiempo), 'página', 'páginas')} de {cuenta(len(sin_tiempo), 'documento escaneado', 'documentos escaneados')} "
            f"({quienes}). Lo ya leído queda guardado: use «Volver a leer el expediente» para continuar desde ahí."
        )
        eventos.emitir(
            "ingesta",
            "lee",
            "OCR: se agotó el tiempo máximo del expediente; se deja sin leer lo que falta.",
            {"ocr_tiempo_agotado": True, "ocr_documentos_sin_leer": len(sin_tiempo)},
        )


_CERTIFICADO = "certificado de existencia y representacion legal"


def _es_certificado(texto: str) -> bool:
    n = re.sub(r"\s+", " ", _plano(texto))
    i = n.find(_CERTIFICADO)
    return 0 <= i < 200 and ("codigo de verificacion" in n or "camara de comercio" in n)


_MESES = {
    m: i
    for i, m in enumerate(
        "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
        1,
    )
}
_F_NUM = re.compile(r"(?<![\d/.\-])(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})(?![\d/])")
_F_ISO = re.compile(r"(?<![\d\-])(\d{4})-(\d{2})-(\d{2})(?![\d\-])")
_FECHA_CORREO = re.compile(r"^[ \t]*Fecha[ \t]+[^\W\d_]{2,4}\.?[ \t]+(\S+)", re.M)


def _iso(a: str, m: str | int, d: str) -> str | None:
    try:
        return date(int(a), int(m), int(d)).isoformat()
    except ValueError:
        return None


_ABREVIATURAS = {m[:3]: i for m, i in _MESES.items()} | {"set": 9}
_MES = re.compile(
    r"(?<![^\W\d_])(" + "|".join(sorted([*_MESES, *_ABREVIATURAS], key=len, reverse=True)) + r")(?![^\W\d_])\.?",
    re.I,
)
# Una cifra (con puntos de millar y marca ordinal opcionales) o una palabra. Qué es cada token lo dice la alternativa que
# casó (`_es_cifra`), no `str.isdigit()`: ¹ ² ③ pasan `isdigit()` y casan como palabra, pero `int()` no los lee. Solo
# las cifras 0-9 llegan a `int()` (`_fechas` pasa antes las cifras de otros alfabetos a 0-9).
_TOKEN = re.compile(r"(?P<cifra>[0-9]+(?:\.[0-9]{3})?[º°ª]?)|[^\W\d_]+")
_ORDINAL = "º°ª"


def _es_cifra(token: re.Match[str]) -> bool:
    return token.lastgroup == "cifra"


_NO_ASCII = re.compile(r"[^\x00-\x7f]")


def _cifras_ascii(texto: str) -> str:
    """Las cifras decimales de otros alfabetos («２８», «٢٨») pasan a 0-9, carácter por carácter: las posiciones no
    cambian. Main las leía (`\\d` e `int()` las aceptan) y no deben dejar de leerse."""
    if texto.isascii():
        return texto
    return _NO_ASCII.sub(lambda m: str(unicodedata.decimal(m.group())) if m.group().isdecimal() else m.group(), texto)


_ENTRE_DIA_Y_MES = re.compile(r"[\s\-/.º°ª()]*(?:de[\s\-/.]*)?")
_DIAS_DEL_MES = re.compile(r"\s+d[ií]as?\s+del\s+mes\s+de\s*$", re.I)  # «a los veintiocho (28) días del mes de septiembre»


def _dia_antes(izq: str) -> tuple[int, int] | None:
    """Día que precede al mes: «28», «1º» o «veintiocho» (con o sin «(28)»). Devuelve (día, posición)."""
    tokens = list(_TOKEN.finditer(izq))
    j = len(tokens)
    if j and _plano(tokens[j - 1].group()) == "de":
        j -= 1
    if j == 0 or not _ENTRE_DIA_Y_MES.fullmatch(_plano(izq[tokens[j - 1].end() :])):
        return None
    ultimo = tokens[j - 1]
    if _es_cifra(ultimo):
        dia = ultimo.group().rstrip(_ORDINAL)
        if len(dia) > 2:
            return None
        # «veintiocho (28)», con a lo sumo una palabra más antes (día de la semana, «a»); sin cruzar renglones
        en_letras = re.search(r"((?:[^\W\d_]+[ \t]+){0,2}[^\W\d_]+)[ \t]*\([ \t]*$", izq[: ultimo.start()])
        if en_letras:
            palabras = list(re.finditer(r"[^\W\d_]+", en_letras.group(1)))
            for k in range(1, len(palabras) + 1):
                ini = palabras[-k].start()
                if letras_a_entero(en_letras.group(1)[ini:]) == int(dia):
                    return int(dia), en_letras.start(1) + ini
        return int(dia), ultimo.start()
    for k in range(min(3, j), 0, -1):
        grupo = tokens[j - k : j]
        if any(_es_cifra(g) for g in grupo):
            continue
        n = letras_a_entero(" ".join(g.group() for g in grupo))
        if n and 1 <= n <= 31:
            return n, grupo[0].start()
    return None


def _dia_despues(der: str) -> tuple[int, int] | None:
    """Día que sigue al mes: «28» o «veintiocho (28)». Devuelve (día, fin)."""
    d = re.match(r"\s*([0-9]{1,2})(?![0-9])", der)
    if d:
        return int(d.group(1)), d.end()
    d = re.match(r"\s*((?:[^\W\d_]+[ \t]+){0,2}[^\W\d_]+)[ \t]*\(\s*([0-9]{1,2})\s*\)", der)
    if d and letras_a_entero(d.group(1)) == int(d.group(2)):
        return int(d.group(2)), d.end()
    return None


def _anio_despues(der: str) -> tuple[int, int] | None:
    """Año que sigue al mes: «2026», «2.026» o «dos mil veintiséis» (con o sin «(2026)»). Devuelve (año, fin)."""
    tokens = list(_TOKEN.finditer(der))
    i = 0
    while i < len(tokens) and _plano(tokens[i].group()) in ("de", "del", "ano"):
        i += 1
    if i >= len(tokens):
        return None
    primero = tokens[i]
    if _es_cifra(primero):
        anio = primero.group().rstrip(_ORDINAL).replace(".", "")  # «2026º» se lee como en main; «026ª», «261º», no
        return (int(anio), primero.end()) if len(anio) == 4 else None
    palabras = []
    for t in tokens[i : i + 6]:
        if _es_cifra(t):
            break
        palabras.append(t)
    if palabras:  # «dos mil veintiséls (2026)»: con el año entre paréntesis tras las palabras manda cuando lo hay, como en main
        cierre = re.match(r"\s*\(\s*([0-9]\.?[0-9]{3})\s*\)", der[palabras[-1].end() :])
        if cierre:
            return int(cierre.group(1).replace(".", "")), palabras[-1].end() + cierre.end()
    for k in range(len(palabras), 0, -1):
        if k < len(palabras) and _plano(palabras[k].group()) == "y":  # «dos mil veinte y seis»: la «y» sigue el número
            continue
        n = letras_a_entero(" ".join(p.group() for p in palabras[:k]))
        if n and 1900 <= n <= 2100 and n % 100:  # «dos mil» solo es lo que queda de un año ilegible («dos mil veintis3is»)
            fin = palabras[k - 1].end()
            entre_parentesis = re.match(r"\s*\(\s*\d\.?\d{3}\s*\)", der[fin:])
            return n, fin + (entre_parentesis.end() if entre_parentesis else 0)
    return None


def _fechas_con_mes(texto: str) -> list[tuple[int, int, str | None]]:
    """Fechas con el mes escrito (completo o abreviado), con día y año en cifras o en letras, en el orden
    «día de mes de año» («28 de sep. de 2026», «veintiocho de septiembre de dos mil veintiséis»,
    «28-sep-2026») o «mes día de año» («septiembre 28 de 2026»). Devuelve (inicio, fin, ISO)."""
    halladas = []
    for m in _MES.finditer(texto):
        clave = _plano(m.group(1))
        mes = _MESES.get(clave) or _ABREVIATURAS.get(clave[:3])
        desde = max(0, m.start() - 60)
        izq, der = texto[desde : m.start()], texto[m.end() : m.end() + 90]
        dia = _dia_antes(_DIAS_DEL_MES.sub(" de ", izq))
        if dia is not None:
            anio = _anio_despues(der)
            if anio:
                halladas.append((desde + dia[1], m.end() + anio[1], _iso(str(anio[0]), mes, str(dia[0]))))
            continue
        d = _dia_despues(der)
        anio = _anio_despues(der[d[1] :]) if d else None
        if d and anio:
            halladas.append((m.start(), m.end() + d[1] + anio[1], _iso(str(anio[0]), mes, str(d[0]))))
    return halladas


def _fechas(texto: str) -> list[tuple[int, int, str]]:
    """Todas las fechas del texto como (inicio, fin, ISO), por posición."""
    texto = _cifras_ascii(texto)
    halladas = _fechas_con_mes(texto)
    halladas += [
        (m.start(), m.end(), _iso(m.group(3), m.group(2), m.group(1)))
        for m in _F_NUM.finditer(texto)
    ]
    halladas += [
        (m.start(), m.end(), _iso(m.group(1), m.group(2), m.group(3)))
        for m in _F_ISO.finditer(texto)
    ]
    return sorted((pos, fin, iso) for pos, fin, iso in halladas if iso)


def fechas_en(texto: str) -> list[tuple[int, str]]:
    return [(pos, iso) for pos, _, iso in _fechas(texto)]


_OFICIO = re.compile(r"oficio\s+(?:no|n[°º.]|\d)|adjunt\w+\s+(?:el\s+)?(?:fallo|sentencia)")
VENTANA_OFICIO = 500
ZONA_ENCABEZADO = 1500  # caracteres desde el inicio; el encabezado no está más lejos
MAX_REINICIOS = 200  # renglones, tras un oficio de notificación, desde los que se vuelve a buscar el encabezado

_PALABRA_MAYUS = r"[A-ZÁÉÍÓÚÑ][^\W\d_]*\.?(?:[A-Z]\.)*"
_LUGAR = rf"{_PALABRA_MAYUS}(?:\s+(?:(?:de|del|la|las|los|y)\s+)*{_PALABRA_MAYUS}){{0,3}}(?:\s*\([^)\d]*\))?"
_LUGARES = rf"{_LUGAR}(?:(?:\s*,\s*|\s+[-–—]\s+){_LUGAR})?"  # «Medellín», «Medellín, Antioquia», «Medellín - Antioquia»
# hueco entre columnas (pdftotext -layout): 3 o más espacios, o un tabulador; no la sangría tras una coma
# («Medellín,   a 28 de …»), que sigue siendo parte del renglón; o « | », con que `_lineas_docx` une las celdas de una
# fila de tabla de un DOCX («JUZGADO … | Medellín, 28 de …»)
_COLUMNAS = re.compile(r"(?<![,\s])\s{3,}|\t|\s\|\s")
# rótulo antes del lugar: «Lugar y fecha: Medellín, …», «Ciudad y fecha: …», «Fecha: Medellín, …»
_ROTULO_DE_LUGAR = r"(?i:(?:(?:lugar|ciudad)\s+y\s+)?fecha\s*:\s*)?"
_ANTES_DE_LA_FECHA = r"(?:(?:a|el)\s+)?(?:[^\W\d_]{3,10}\.?,?\s*)?"  # «a», día de la semana (con o sin coma)
# «Medellín, », «Bogotá D.C., », «Santiago de Cali, », «San Pedro de los Milagros, », «Medellín (Antioquia), »,
# «Medellín, Antioquia, », «Medellín, Antioquia. », «Medellín, martes, », «Medellín, a ». El punto en vez de la coma solo vale
# tras un segundo lugar separado por coma («Medellín, Antioquia. »): un punto sin coma («Informe secretarial. », «Rad. »,
# «Ref. », «Constancia. », «Bogotá D.C. ») no separa un lugar de la fecha y es lo que tiene un rótulo, no un encabezado.
_CIUDAD_Y_COMA = re.compile(
    rf"^\s*{_ROTULO_DE_LUGAR}(?:{_LUGARES}\s*,\s*|{_LUGAR}\s*,\s*{_LUGAR}(?<=\.)\s+){_ANTES_DE_LA_FECHA}$"
)
_CIUDAD_SOLA = re.compile(rf"^\s*{_ROTULO_DE_LUGAR}{_LUGARES}\s*$")  # «Medellín » (sin coma)
# «medellín, » (minúscula), «Medellín; », «Medellín – »: tiene forma de lugar y separador pero no se lee como encabezado
_LUGAR_CON_SEPARADOR = re.compile(
    rf"^\s*{_ROTULO_DE_LUGAR}[^\W\d_][^\W\d_.]*(?:\s+(?:(?:de|del|la|las|los|y)\s+)*[^\W\d_.]+){{0,3}}\s*[,;–—-]\s*(?:[^\W\d_]{{3,10}}\.?,?\s*)?$"
)
# «Bogotá D.C. - », «Medellín; » (con coma, `_CIUDAD_Y_COMA`), con el «a»/«el» y el día de la semana tras el separador.
# Con ese separador no se lee como encabezado (solo cuenta como un encabezado que no se lee).
_DESPUES_DEL_SEPARADOR = r"\s*(?:(?:a|el)\s+)?(?:(?i:lun|mar|mi[eé]|jue|vie|s[aá]b|dom)[^\W\d_]*\.?,?\s*)?$"
_LUGAR_Y_SEPARADOR = re.compile(rf"^\s*{_LUGARES}\s*[;–—-]{_DESPUES_DEL_SEPARADOR}")
_LUGAR_Y_DOS_PUNTOS = re.compile(rf"^\s*{_LUGARES}\s*:{_DESPUES_DEL_SEPARADOR}")
# «Medellín: » tiene la misma forma que «Admitida: », «Presentada: » o «Plazo: », que dan otra fecha: una sola palabra (o un
# nombre) y los dos puntos no dicen si hay un lugar, así que es una señal más débil (`parece_encabezado`). Con una coma
# («Medellín, Antioquia: ») o un título antes del lugar («Sentencia No. 123, Medellín: ») ya tiene forma de encabezado.
_UN_LUGAR_Y_DOS_PUNTOS = re.compile(rf"^\s*{_LUGAR}\s*:{_DESPUES_DEL_SEPARADOR}")
_ROTULO_DE_OTRA_FECHA = re.compile(
    r"^\s*(?:fecha\b|(?:reparto|radicad[oa]|radicaci[oó]n|vence|vencimiento|notificaci[oó]n|t[eé]rmino|asunto|referencia|"
    r"recibid[oa]|ingreso|admitid[oa]|admisi[oó]n|presentad[oa]|presentaci[oó]n|audiencia|informe|plazo|traslado)\b)",
    re.I,
)
_SEPARADOR_DE_TITULO = re.compile(r"[,;:/]|\s[-–—]\s|[–—]")  # «Sentencia No. 123 - Medellín, », «Sentencia de tutela No. 123, Medellín, »
# renglón «Ciudad, <fecha>» cuya fecha no se pudo leer («Medellín, 28.IX.2026», «Medellín, Sept. 28/26»). Las cifras
# deben tener forma de fecha (día y mes en números romanos o separados por «/.-», día y mes escrito, mes escrito y
# día): un membrete o una dirección («Palacio de Justicia, Piso 3», «Sede Medellín, Carrera 52 No. 42-43», «Tutela,
# 1ª instancia») no son un encabezado ilegible.
_MES_ESCRITO = rf"(?i:(?:{'|'.join(_ABREVIATURAS)})[^\W\d_]*)"
_CIUDAD_Y_CIFRAS = re.compile(
    rf"^\s*{_ROTULO_DE_LUGAR}{_LUGARES}\s*,\s*(?:(?:a|el)\s+)?(?:"
    rf"(?:{_MES_ESCRITO}\.?,?\s*)\d{{1,2}}(?!\d)"  # «Sept. 28/26»
    rf"|(?:[^\W\d_]{{3,10}}\.?,?\s*)?\d{{1,2}}(?!\d)"
    rf"(?:[/.\-]\s*(?:\d{{1,2}}|[IVX]{{1,4}})\s*[/.\-]\s*\d"  # «28.IX.2026», «28/9/26»
    rf"|[^\s\d]{{0,2}}\s*(?:de\s+)?{_MES_ESCRITO}"  # «28 de septiembrre de 2026», «31 de abril de 2026», «15¹ de septiembre»
    rf"|\s+[IVX]{{1,4}}\b)"  # «28 IX 2026»
    rf")"
)
# fecha en cifras o números romanos que el lector no entiende: «28.IX.2026», «28/09/26». El mes es 1-12 o romano
# («Tel. (4) 23-25-55» no es una fecha).
_FECHA_DUDOSA = re.compile(
    r"(?<![\d/.\-])\d{1,2}[/.\-](?:[IVX]{1,4}|0?[1-9]|1[0-2])[/.\-]\d{2,4}(?![\d/])", re.I
)
_ROTULO_FECHA = re.compile(
    r"^\s*(?:fecha(?:\s+(?:de\s+la|del|de)\s+(?:providencia|sentencia|auto|fallo|decisi[oó]n))?\s*:?\s*)?$", re.I
)
# primer renglón del cuerpo: el encabezado queda antes
_INICIO_SECCION = r"^[ \t]*(?:(?:[IVX]+|\d{1,2})[.)\-][ \t]*)?"
_TITULO_SECCION = r"(?:HECHOS|ANTECEDENTES|CONSIDERACIONES|FUNDAMENTOS|PRETENSIONES)\b|PRIMERO[.:)\-]"
_SECCION = re.compile(_INICIO_SECCION + rf"(?:{_TITULO_SECCION}|\d{{1,2}}[.)][ \t])", re.M | re.I)
# lo mismo sin los párrafos numerados, que también pueden ser los de un oficio de notificación
_SECCION_TITULADA = re.compile(_INICIO_SECCION + rf"(?:{_TITULO_SECCION})", re.M | re.I)


def _fecha_encabezado(texto: str) -> str | None:
    """Fecha del encabezado de la providencia. Solo vale la que está en el encabezado (el comienzo del
    documento, antes del cuerpo), en dos niveles: primero «Ciudad, <fecha>» (lugar con mayúsculas, coma y, si
    acaso, el día de la semana antes de la fecha) y solo si no hay ninguna así, la fecha sola en su renglón
    (con «Fecha:» opcional). Si el encabezado no se puede leer devuelve None en vez de sustituirlo por una fecha
    del cuerpo (hechos, términos): un renglón «Ciudad, <fecha>» que no se entiende (cifras, números romanos o
    mes escrito de una forma que el lector no reconoce) o una fecha en cifras que no se entiende. Lo que no se
    detecta es un encabezado ilegible sin cifras ni mes («Medellín, XXVIII de septiembre…», con el día en
    romanos): si antes del primer renglón de cuerpo hay una fecha con forma de «Ciudad, fecha» o sola en su
    renglón, esa se lee.
    Tampoco sustituye al encabezado la fecha sola ni «Fecha:» cuando hay otra fecha con forma de encabezado que no se
    lee: va tras un lugar, o un título y un lugar, y un separador («Sentencia No. 123 - Medellín, 28 de …»,
    «Medellín, Antioquia: …», «Medellín, diez y seis (16) de …»; `parece_encabezado`) o tras un «Fecha:» con más texto
    en el renglón. Esa señal es más débil que una «Ciudad, fecha» legible, que manda: un renglón «Ciudad, fecha» citado
    antes del primer renglón de cuerpo gana a un encabezado de este tipo. Una sola palabra y los dos puntos («Medellín: …»,
    «Admitida: …») es una señal aún más débil, porque tiene la forma de otra fecha con su rótulo: solo cuenta si va antes de
    la fecha sola o «Fecha:» que se leería («Fecha: 28 de …» ⏎ «Admitida: 15 de …» se lee; al revés no se lee ninguna).
    Un punto en vez de la coma solo vale tras un departamento separado por coma («Medellín, Antioquia. 28 de …»): «Informe
    secretarial. 15 de …», «Rad. 15/06/2026», «Ref.», «Bogotá D.C. 28 de …» no son una «Ciudad, fecha». Tienen forma de lugar
    sin coma: antes de una «Ciudad, fecha», o junto a una fecha sola o «Fecha:», dejan la fecha vacía con aviso (nunca la
    suya); tras una «Ciudad, fecha» no la desplazan."""
    return _leer_encabezado(unicodedata.normalize("NFC", texto)[:6000])[0]


def _leer_encabezado(texto: str, relectura: bool = False) -> tuple[str | None, bool]:
    """(fecha, hay un encabezado que no se lee) del comienzo de `texto`. Ver `_fecha_encabezado`.
    `relectura`: `texto` empieza en un renglón posterior a un oficio de notificación. Ahí solo vale una
    «Ciudad, fecha» propia (o un encabezado ilegible): la fecha sola y «Fecha:» serían fechas del oficio o
    del cuerpo, no de la providencia, y un encabezado legible que solo menciona un oficio no debe acabar
    leyéndose desde una fecha del cuerpo."""
    seccion = _SECCION.search(texto)
    zona = min(seccion.start() if seccion else len(texto), ZONA_ENCABEZADO)
    fechas = [f for f in _fechas(texto[: zona + 200]) if f[0] < zona]

    def ini_renglon(pos: int) -> int:
        return texto.rfind("\n", 0, pos) + 1

    def fin_renglon(pos: int) -> int:
        fin = texto.find("\n", pos)
        return fin if fin >= 0 else len(texto)

    def antes_de(pos: int) -> str:
        return texto[ini_renglon(pos) : pos]

    def columna(pos: int) -> str:  # «JUZGADO …      Medellín, » en columnas (pdftotext -layout)
        antes = antes_de(pos)
        sin_cola = antes.rstrip()
        return _COLUMNAS.split(sin_cola)[-1] + antes[len(sin_cola) :]

    def cola(fin: int) -> str:  # \r: saltos de línea de pdfium
        return texto[fin : fin_renglon(fin)].strip("\r")

    def con_ciudad(pos: int, fin: int) -> bool:
        if not _CIUDAD_Y_COMA.search(columna(pos)):
            return False
        resto = re.split(r"[ \t]{3,}", cola(fin))[0]  # otra columna a la derecha
        return not re.match(r"[\s.,;:)\-–—]*[a-záéíóúüñ]", resto)  # «…2026: la accionante radicó», «…2026 ocurrió»

    def a_medias(pos: int) -> bool:  # el renglón anterior sigue en este: «…mediante oficio del» ⏎ «20 de agosto…»
        previo = texto[: ini_renglon(pos)].rstrip()
        linea = previo[previo.rfind("\n") + 1 :].rstrip()
        ultima = re.search(r"([^\W\d_]+)[\s)\"'»”]*$", linea)
        return bool(linea) and (linea[-1] in ",;" or bool(ultima and ultima.group(1)[0].islower()))

    def sola(pos: int, fin: int) -> bool:
        antes = antes_de(pos)
        if not _ROTULO_FECHA.match(antes) or cola(fin).strip(" .,;\t"):
            return False
        return antes.strip() != "" or not a_medias(pos)

    def propias(candidatas: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
        return [c for c in candidatas if not _OFICIO.search(_plano(texto[c[0] : c[0] + VENTANA_OFICIO]))]

    def parece_encabezado(pos: int) -> int:
        """2 si la fecha va tras un lugar (o un título y un lugar) y un separador, o tras un «Fecha:» con más texto en su
        renglón: tiene forma de encabezado. 1 si solo va tras «<Palabra>: » (señal débil, ver `_UN_LUGAR_Y_DOS_PUNTOS`).
        0 si no. Se mira cada tramo tras un separador porque lo que va antes del lugar puede ser cualquier título
        («Sentencia de tutela No. 123, Medellín, »)."""
        col = columna(pos)
        if re.match(r"\d{1,2}\s*\)", texto[pos:]):  # «Medellín, (28) de …», «diez y seis (16) de …»: el día en paréntesis no se resolvió
            col = re.sub(r"(?:[^\W\d_]+[ \t]+){0,3}\(\s*$", "", col)
        col = re.sub(r"\s*\([^)\d]*\)", "", col)  # «Medellín (Ant) - »
        if _ROTULO_FECHA.match(col):  # «Radicado …      Fecha: <fecha>»
            return 2 if col.strip() else 0
        if _ROTULO_DE_OTRA_FECHA.match(col):  # «Fecha de radicación: », «Reparto: », «Asunto: »
            return 0
        tramos = [col] + [col[m.end() :] for m in _SEPARADOR_DE_TITULO.finditer(col)]
        if any(r.match(t) for t in tramos for r in (_CIUDAD_Y_COMA, _CIUDAD_SOLA, _LUGAR_CON_SEPARADOR)) or any(
            _LUGAR_Y_SEPARADOR.match(t) and not _ROTULO_DE_OTRA_FECHA.match(t) for t in tramos
        ):
            return 2
        if any(_LUGAR_Y_DOS_PUNTOS.match(t) and not _ROTULO_DE_OTRA_FECHA.match(t) for t in tramos):
            return 1 if _UN_LUGAR_Y_DOS_PUNTOS.match(col) else 2
        return 0

    ciudad = [f for f in fechas if con_ciudad(f[0], f[1])]
    leidos = {ini_renglon(f[0]) for f in ciudad}
    # Renglón con aire de «Ciudad, fecha» que no se leyó: el encabezado existe pero es ilegible
    # («Medellín, 28.IX.2026», «Medellín 28 de septiembre de 2026», «medellín, 28 de …») o fecha que no se entiende.
    sin_leer = [
        m.start()
        for m in re.finditer(r"^.*\S.*$", texto[:zona], re.M)
        if m.start() not in leidos and any(_CIUDAD_Y_CIFRAS.match(c) for c in _COLUMNAS.split(m.group()))
    ]
    sin_leer += [
        ini_renglon(f[0])
        for f in fechas
        if f not in ciudad
        and not _ROTULO_FECHA.match(antes_de(f[0]))
        and (_CIUDAD_SOLA.match(columna(f[0])) or _LUGAR_CON_SEPARADOR.match(columna(f[0])))
    ]
    sin_leer += [
        ini_renglon(m.start())
        for m in _FECHA_DUDOSA.finditer(texto[:zona])
        if not any(f[0] < m.end() and m.start() < f[1] for f in fechas)
    ]
    ciudad = [f for f in ciudad if f[0] < min(sin_leer, default=len(texto))]
    if ciudad:
        if propias(ciudad):
            return propias(ciudad)[0][2], False
        # Solo hay oficios de notificación: la providencia empieza después, aunque el oficio sea largo (o
        # traiga numerales). Se vuelve a leer el comienzo desde cada renglón con texto que sigue al oficio y
        # que está antes del cuerpo de la providencia (el primer HECHOS, ANTECEDENTES…): una «Ciudad, fecha»
        # citada en el cuerpo no es su encabezado. Si ninguna relectura da una «Ciudad, fecha» propia ni un
        # encabezado ilegible, vale la primera «Ciudad, fecha»: un encabezado legible que solo menciona un
        # oficio (dentro de VENTANA_OFICIO) conserva su fecha.
        if not relectura:
            ini = ciudad[-1][1]
            cuerpo = _SECCION_TITULADA.search(texto, ini)
            limite = cuerpo.start() if cuerpo else len(texto)
            for m in list(re.finditer(r"\n(?=[^\S\n]*\S)", texto[ini:limite]))[:MAX_REINICIOS]:
                fecha, ilegible = _leer_encabezado(texto[ini + m.end() :], relectura=True)
                if fecha or ilegible:
                    return fecha, ilegible
            return ciudad[0][2], False
        return None, False
    # Hay encabezado y no se lee: ni la fecha sola ni «Fecha:» lo sustituyen. Una «Ciudad, fecha» legible manda sobre todo
    # esto, y por eso las fechas con forma de encabezado (`parece_encabezado`), que son una señal más débil, solo cuentan
    # aquí: un renglón «Reparto: <fecha>» antes de un «Medellín, <fecha>» no desplaza al encabezado legible.
    solas = [f for f in fechas if sola(f[0], f[1])]
    elegidas = propias(solas) or solas
    # «<Palabra>: <fecha>» (señal débil) solo vuelve ilegible el encabezado si va antes de la fecha que se leería: tras ella
    # es otra fecha con su rótulo («Fecha: 28 de septiembre …» ⏎ «Admitida: 15 de junio …»). En la relectura (tras un oficio)
    # no hay fecha sola que valga, y cualquiera cuenta.
    limite_debil = elegidas[0][0] if elegidas and not relectura else len(texto)
    if sin_leer or any(
        not sola(f[0], f[1]) and (fuerza := parece_encabezado(f[0])) and (fuerza == 2 or f[0] < limite_debil) for f in fechas
    ):
        return None, True
    if relectura:
        return None, False
    return (elegidas[0][2] if elegidas else None), False


def _fecha_correo(texto: str) -> str | None:
    m = _FECHA_CORREO.search(texto[:4000])
    halladas = fechas_en(m.group(1)) if m else []
    return halladas[0][1] if halladas else None


_FILA_PARTE = re.compile(
    r"\b(DEMANDANTE\s*/\s*ACCION\w*|DEMANDADO\s*/\s*INDICIADO\s*/?\s*(?:CAUS\w*)?)\s*$",
    re.I,
)
_CABECERA_PARTES = re.compile(r"\bNOMBRE[ \t]+APELLIDO[ \t]+PARTE\b", re.I)
_FIN_PARTES = re.compile(r"^\s*(?:GENERADO\b|SERVIDOR JUDICIAL\b|OBSERVACIONES?\b|FIRMA\b|P[ÁA]GINA\b)", re.I)
_CELDA = re.compile(r"\S.*?(?=[ \t]{2,}|$)")
_ID = re.compile(r"(?<![\w.])[A-Z]{0,3}(?:\d{1,3}(?:\.\d{3})+|\d{5,})(?: ?- ?\d)?(?!\w)")
_TIPO_ID = re.compile(
    r"^(?:C[ÉE]DULA\s+DE\s+(?:CIUDADAN[ÍI]A|EXTRANJER[ÍI]A)|NIT|SIN\s+DOCUMENTO(?:\s*[-–—](?:\s*MIGRA\b)?)?|PASAPORTE|TARJETA\s+DE\s+IDENTIDAD|REGISTRO\s+CIVIL|PERMISO\s+\w+(?:\s+\w+){0,3}?)\s+"
)
_ETIQUETA_PARTE = re.compile(
    r"^[ \t]*(?:(Accionantes?|Accionad[oa]s?|Demandad[oa]s?|Vinculad[oa]s?)(?:[ \t]*:[ \t]*|[ \t]{2,})"
    r"|(ACCIONANTES?|ACCIONAD[OA]S?|DEMANDAD[OA]S?|VINCULAD[OA]S?)[ \t]*:?[ \t]+)(\S.*)$"
)


def _nombre_fila(contenido: str) -> str:
    contenido = contenido.lstrip()
    tipo = _TIPO_ID.match(contenido)
    resto = contenido[tipo.end() :] if tipo else contenido
    i = _ID.match(resto)
    if i:
        return resto[i.end() :].lstrip()
    if tipo and re.match(r"SIN\s+DOCUMENTO", tipo.group()):
        resto = re.sub(r"^SD(?=\s|[A-ZÁÉÍÓÚÑ])\s*", "", resto)
    return resto.lstrip()


_NUMERO_INICIAL = re.compile(r"[\d.\-–]*\d[\d.\-–]*(?:\s|$)")


def _nombre_dudoso(nombre: str) -> bool:
    palabras = _plano(nombre).split()
    return (
        not palabras
        or palabras[-1].rstrip(".,;:") in {"de", "del", "la", "las", "los", "y"}
        or _NUMERO_INICIAL.match(nombre) is not None
        or bool(re.search(r"\b(?:DEMANDANTE|DEMANDADO|INDICIADO|CAUSANTE|ACCIONANTE|ANTE)\b|[/:⟦�]", nombre, re.I))
    )


def _nombre_en_columnas(lineas: list[str], columnas: tuple[int, int, int]) -> str | None:
    _, apellido, parte = columnas
    valores: tuple[list[str], list[str]] = ([], [])
    for linea in lineas:
        for celda in _CELDA.finditer(linea.rstrip()):
            inicio = celda.start()
            valor = celda.group()
            if abs(inicio - parte) <= 3 and re.fullmatch(r"(?:ACCION|CAUS)?ANTE", valor, re.I):
                continue
            col = int(abs(inicio - apellido) <= 3)
            if abs(inicio - columnas[col]) > 3 or celda.end() > parte:
                return None
            valores[col].append(valor)
    return " ".join([*valores[0], *valores[1]])


def _partes_tabla(texto: str, avisos: list[str] | None = None) -> tuple[list[str], list[str]]:
    accionantes: list[str] = []
    accionadas: list[str] = []
    lineas = texto.expandtabs().splitlines()
    en_tabla = False
    columnas = None
    fila: list[str] = []
    tiene_id = False

    def cerrar() -> None:
        if not fila:
            return
        marca = next(((i, m) for i, s in enumerate(fila) if (m := _FILA_PARTE.search(s))), None)
        if not marca:
            if avisos is not None and tiene_id:
                avisos.append("No se pudo leer el rol o el nombre de una parte del acta; revise la fila en el original y corríjala en Documentos.")
            return
        i, m = marca
        es_accionante = m[1].upper().startswith("DEMANDANTE")
        rol = "del accionante" if es_accionante else "de la accionada"
        izquierda = fila[i][:m.start()]
        resto = fila[i + 1:]
        prefijo = _nombre_fila(izquierda)
        nombre = " ".join(prefijo.split())
        sufijo = "ACCIONANTE" if es_accionante else "CAUSANTE"
        rol_alineado = columnas is not None and abs(m.start() - columnas[2]) <= 3
        if len(resto) == 1 and resto[0].strip().upper() in {sufijo, "ANTE"} and (
            not rol_alineado or not resto[0][0].isspace() or abs(len(resto[0]) - len(resto[0].lstrip()) - m.start()) <= 3
        ):
            resto = []
        if (i or resto) and rol_alineado:
            celdas = [*fila[:i], izquierda, *resto]
            celdas[0] = _nombre_fila(celdas[0]).rjust(len(celdas[0]))
            nombre = _nombre_en_columnas(celdas, columnas)
        elif i:
            nombre = None
        elif resto:
            antiguo = re.fullmatch(r"[ \t]+(.+?)[ \t]{2,}ANTE\s*", resto[0], re.I) if len(resto) == 1 else None
            nombre = f"{nombre} {antiguo[1].strip()}" if antiguo and m[1].upper().endswith("/CAUS") else None
        nombre = marcadores_reparto.limpiar_nombre(nombre) if nombre else nombre
        if not nombre or _nombre_dudoso(nombre):
            if avisos is not None:
                avisos.append(f"No se pudo leer completo el nombre {rol} en el acta; verifíquelo en el original y corríjalo en Documentos.")
            return
        (accionantes if es_accionante else accionadas).append(nombre)

    for linea in lineas:
        if cabecera := _CABECERA_PARTES.search(linea):
            cerrar()
            fila, tiene_id = [], False
            en_tabla = True
            columnas = None
            if re.search(r" {2,}", cabecera.group()):
                columnas = tuple(cabecera.start() + m.start() for m in re.finditer(r"\S+", cabecera.group()))
            continue
        if (en_tabla or fila) and _FIN_PARTES.match(linea):
            cerrar()
            break
        nuevo_id = bool(en_tabla and (_TIPO_ID.match(linea.strip()) or _ID.match(linea.strip())))
        marca = _FILA_PARTE.search(linea)
        if nuevo_id or (marca and (not tiene_id or any(_FILA_PARTE.search(s) for s in fila))):
            cerrar()
            fila, tiene_id = [linea], nuevo_id
            continue
        if not linea.strip():
            cerrar()
            fila, tiene_id = [], False
        elif fila:
            fila.append(linea)
    else:
        cerrar()
    return accionantes, accionadas


def _partes_etiquetas(texto: str) -> tuple[list[str], list[str]]:
    accionantes: list[str] = []
    accionadas: list[str] = []
    lineas = texto.splitlines()
    for k, linea in enumerate(lineas):
        m = _ETIQUETA_PARTE.match(linea)
        if not m:
            continue
        etiqueta = _plano(m.group(1) or m.group(2))
        valor = [m.group(3)]
        for sig in lineas[k + 1 : k + 4]:
            if not sig.strip() or not sig[0].isspace() or _ETIQUETA_PARTE.match(sig):
                break
            valor.append(sig)
        nombre = marcadores_reparto.limpiar_nombre(" ".join(" ".join(valor).split()))
        if not nombre:
            continue
        if etiqueta.startswith(("accionante", "demandante")):
            accionantes.append(nombre)
        elif not etiqueta.startswith("vinculad"):
            accionadas.append(nombre)
    return accionantes, accionadas


def _unicos(valores: list[str]) -> list[str]:
    return list(dict.fromkeys(valores))


def _un_accionante(acc: list[str], d: Doc, alertas: list[str] | None) -> tuple[str | None, list[str]]:
    """El primer accionante y, si son varios, todos: el despacho decide en Documentos si uno actúa como agente oficioso de otro."""
    unicos = _unicos(acc)
    varios = unicos if len(unicos) > 1 else []
    if varios and alertas is not None:
        alertas.append(agencia.alerta_de_varios_accionantes(f"{d.doc_id} {d.nombre}", varios))
    return (unicos[0] if unicos else None), varios


_AGENTE_OFICIOSO = re.compile(
    r"\b(?:como|en\s+(?:mi\s+)?(?:calidad|condicion)\s+de|obrando\s+como|actuando\s+como)\s+agente\s+oficios[oa]s?\b"
    r"|\bagente\s+oficios[oa]\s+de\s+(?:mi|su|la\s+senora|el\s+senor)\b"
)


def _escrito_con_agencia(utiles: list[Doc]) -> Doc | None:
    """El escrito de tutela en que quien lo presenta dice actuar como agente oficioso (no la mención general de la figura)."""
    for d in utiles:
        if d.rol == "escrito_tutela" and not d.ruido and _AGENTE_OFICIOSO.search(_plano(" ".join(d.texto().split()))):
            return d
    return None


def _primera_pagina(d: Doc) -> str:
    return d.paginas[0].texto if d.paginas else ""


def _partes_acta(utiles: list[Doc], alertas: list[str] | None = None) -> tuple[Doc, list[str], list[str]] | None:
    actas = [d for d in utiles if d.rol == "acta_reparto_2a"]
    actas += [d for d in utiles if d.rol == "acta_reparto_1a"]
    dudosa = None
    for d in actas:
        avisos: list[str] = []
        acc, dem = _partes_tabla(_primera_pagina(d), avisos)
        if avisos and dudosa is None:
            dudosa = d
        if alertas is not None:
            if not (acc or dem or avisos):
                avisos.append("No se pudieron leer los nombres de las partes en el acta; revise el original y corríjalos en Documentos.")
            alertas.extend(f"{d.doc_id} {d.nombre}: {aviso}" for aviso in _unicos(avisos))
            for nombres, parte in ((acc, "del accionante"), (dem, "de la accionada")):
                if not nombres and (acc or dem) and not any(parte in a for a in avisos):
                    alertas.append(f"{d.doc_id} {d.nombre}: No se pudo leer el nombre {parte} en el acta; revíselo y corríjalo en Documentos.")
        if acc or dem:
            return d, acc, dem
    return (dudosa, [], []) if dudosa is not None else None


def _extraer_partes(
    utiles: list[Doc], alertas: list[str] | None = None
) -> tuple[str | None, list[str], list[str]]:
    acta = _partes_acta(utiles, alertas)
    if acta is not None:
        d, acc, dem = acta
        accionante, varios = _un_accionante(acc, d, alertas)
        return accionante, _unicos(dem), varios
    for d in (d for d in utiles if d.rol in ("fallo_a_quo", "auto_admisorio")):
        acc, dem = _partes_etiquetas(_primera_pagina(d))
        if acc or dem:
            if alertas is not None:
                leidos = [f"accionante: {', '.join(acc)}"] if acc else []
                if dem:
                    leidos.append(f"accionada(s): {', '.join(dem)}")
                alertas.append(
                    f"{d.doc_id} {d.nombre}: no hay acta de reparto legible; se leyeron sus etiquetas ({'; '.join(leidos)}). "
                    "Verifique que los nombres estén completos y corríjalos en Documentos si hace falta."
                )
            accionante, varios = _un_accionante([n for n in acc if not _nombre_dudoso(n)], d, alertas)
            return accionante, _unicos([n for n in dem if not _nombre_dudoso(n)]), varios
    if alertas is not None and utiles and acta is None:
        alertas.append("No se pudieron leer los nombres del accionante ni de la accionada; revíselos en el expediente y complételos en Documentos.")
    return None, [], []


_AMPLIACION = re.compile(r"ampliaci|adicion|complement")


def _asunto(d: Doc) -> str:
    t = _plano(d.texto()[:600])
    i = t.find("desde")
    return t[: i if i >= 0 else 300]


def _extraer_fechas(utiles: list[Doc]) -> Fechas:
    def primero(rol: str) -> Doc | None:
        return next((d for d in utiles if d.rol == rol), None)

    def encabezado(rol: str) -> str | None:
        d = primero(rol)
        return _fecha_encabezado(d.texto()) if d else None

    acta = next((d for d in utiles if d.rol == "acta_reparto_2a"), None)
    reparto = fechas_en(_primera_pagina(acta)) if acta else []
    fallo = encabezado("fallo_a_quo")
    notificaciones = [
        f
        for d in utiles
        if d.rol == "notificacion"
        and re.search(r"fallo|sentencia", _asunto(d) + " " + _plano(d.nombre))
        and (f := _fecha_correo(d.texto()))
        and (not fallo or f >= fallo)
    ]
    impugnaciones = [d for d in utiles if d.rol == "impugnacion"]
    principales = [
        d for d in impugnaciones if not _AMPLIACION.search(_asunto(d) + " " + _plano(d.nombre))
    ] or impugnaciones
    fechas_impugnacion = [f for d in principales if (f := _fecha_correo(d.texto()))]
    if not fechas_impugnacion and principales:
        fechas_impugnacion = [f for f in [_fecha_encabezado(principales[0].texto())] if f]
    fecha_impugnacion = min(fechas_impugnacion, default=None)
    return Fechas(
        admision=encabezado("auto_admisorio"),
        fallo_a_quo=fallo,
        notificacion_fallo=min(notificaciones, default=None),
        impugnacion=fecha_impugnacion,
        concesion_impugnacion=encabezado("auto_concede_impugnacion"),
        reparto_2a=reparto[0][1] if reparto else None,
    )


@dataclass(frozen=True)
class RutasClasificadas:
    """Qué hace la ingesta con cada archivo: ``leidos`` se leen, ``omitidos`` tienen un formato que no se lee (se avisa) e
    ``ignorados`` son las carpetas de segunda instancia (con todo lo que contienen). Rutas relativas a ``insumos/``."""

    leidos: list[tuple[str, ...]]
    omitidos: list[tuple[str, ...]]
    ignorados: list[str]


def _es_basura(nombre: str) -> bool:
    return nombre.startswith((".", "~$")) or nombre.lower() == "thumbs.db"


def clasificar_rutas(rutas: Iterable[tuple[str, ...]]) -> RutasClasificadas:
    """La regla de ``_recolectar`` sobre rutas de archivos, para decidir antes de guardar nada qué se leería.

    Una carpeta de segunda instancia solo se ignora al nivel de la primera carpeta «primera» (o en la raíz de ``insumos/``
    si no hay ninguna), y una que además se llama «primera» (``01PrimeraInstancia Circuito de Cali``) es de primera. El
    frontend repite la regla en ``clasificarSeleccion`` (``carpeta.ts``): los dos lados se comprueban con
    ``tests/fixtures/subida_reglas.json``.
    """
    ordenadas = sorted(rutas, key=lambda r: "/".join(r).casefold())
    nivel = min((i for r in ordenadas for i, c in enumerate(r[:-1]) if _es_primera(c)), default=0)
    leidos: list[tuple[str, ...]] = []
    omitidos: list[tuple[str, ...]] = []
    ignorados: list[str] = []
    for partes in ordenadas:
        if _es_basura(partes[-1]):
            continue
        if len(partes) > nivel + 1 and es_segunda(partes[nivel]) and not _es_primera(partes[nivel]):
            carpeta = "/".join(partes[: nivel + 1])
            if carpeta not in ignorados:
                ignorados.append(carpeta)
        elif Path(partes[-1]).suffix.lower() in EXTENSIONES:
            leidos.append(partes)
        else:
            omitidos.append(partes)
    return RutasClasificadas(leidos, omitidos, ignorados)


def _recolectar(base: Path) -> tuple[list[Path], list[str], list[str]]:
    clasificadas = clasificar_rutas(p.relative_to(base).parts for p in base.rglob("*") if p.is_file())
    alertas = [
        f"{'/'.join(r)}: formato no soportado ({Path(r[-1]).suffix or 'sin extensión'}); se omite. "
        "Solo se leen PDF, Word (.docx) y texto (.txt): si es parte del expediente, conviértalo a PDF y cree el caso de nuevo."
        for r in clasificadas.omitidos
    ]
    return [base.joinpath(*r) for r in clasificadas.leidos], alertas, clasificadas.ignorados


def _cuis_cabecera(d: Doc) -> Counter:
    return Counter(extraer_cuis(texto_cabecera(d)))


ROLES_ANCLA = (
    "escrito_tutela",
    "auto_admisorio",
    "fallo_a_quo",
    "impugnacion",
    "auto_concede_impugnacion",
)


@dataclass
class _Discrepancia:
    fuente: str
    elegido: str
    propios: dict[str, list[Doc]]
    apoyo: dict[str, int]
    empate: bool


def _por_prefijo(fuente: list[Doc]) -> dict[str, list[Doc]]:
    """Documentos que traen cada radicado (sus primeros 21 dígitos) en el encabezado; un voto por documento."""
    por_prefijo: dict[str, list[Doc]] = {}
    for d in fuente:
        for prefijo in dict.fromkeys(cui[:21] for cui in _cuis_cabecera(d)):
            por_prefijo.setdefault(prefijo, []).append(d)
    return por_prefijo


def _decidir_prefijo(docs: list[Doc]) -> tuple[str | None, _Discrepancia | None]:
    """Radicado del caso y, si los documentos que lo fijan no coinciden entre sí, en qué discrepan.

    Lo fijan las actas de reparto; sin ellas, las piezas principales; sin ellas, cualquier documento. Si esos documentos
    traen radicados distintos (p. ej. el acta de otro proceso), decide cuántos documentos del expediente traen cada uno y,
    en un empate, el del acta de la impugnación y luego el primero por orden de archivo: nunca el azar de un recuento."""
    actas = [d for d in docs if d.rol in ("acta_reparto_2a", "acta_reparto_1a")]
    anclas = [d for d in docs if d.rol in ROLES_ANCLA]
    fuentes = (
        (actas, "las actas de reparto"),
        (anclas, "las piezas principales (escrito, auto, fallo e impugnación)"),
        (docs, "los documentos"),
    )
    for fuente, nombre in fuentes:
        propios = _por_prefijo(fuente)
        if not propios:
            continue
        if len(propios) == 1:
            return next(iter(propios)), None
        todos = _por_prefijo(docs)
        apoyo = {p: len(todos.get(p, [])) for p in propios}
        empatados = [p for p in propios if apoyo[p] == max(apoyo.values())]
        preferidos = [
            p
            for d in sorted(actas, key=lambda d: d.rol != "acta_reparto_2a")
            for p in dict.fromkeys(cui[:21] for cui in _cuis_cabecera(d))
            if p in empatados
        ]
        elegido = (preferidos or empatados)[0]
        return elegido, _Discrepancia(nombre, elegido, propios, apoyo, len(empatados) > 1)
    return None, None


def _prefijo_caso(docs: list[Doc]) -> str | None:
    return _decidir_prefijo(docs)[0]


def _alerta_discrepancia(d: _Discrepancia) -> str:
    detalle = "; ".join(
        f"{prefijo} en {', '.join(x.nombre for x in docs)}" for prefijo, docs in d.propios.items()
    )
    if d.empate:
        decide = f"ningún otro documento desempata; se toma {d.elegido} por ser el del acta de la impugnación o el primero por orden de archivo"
    else:
        otros = " y ".join(f"{n} el {p}" for p, n in d.apoyo.items() if p != d.elegido)
        decide = f"se toma {d.elegido} porque en todo el expediente lo traen {d.apoyo[d.elegido]} documentos, frente a {otros}"
    return (
        f"Radicados distintos entre {d.fuente}: {detalle}; {decide}. Los documentos con otro radicado quedan «ajenos» o «para "
        "revisar»; si el radicado correcto es el otro, retire el documento equivocado y vuelva a procesar."
    )


_JUZGADO_PENAL = re.compile(
    r"juzgado\s+(\d+|[^\W\d_]+(?:\s+y\s+[^\W\d_]+)?)\s+(?:\(\s*\d+\s*\)\s+)?penal\s+municipal"
)
_JUZGADO = re.compile(
    r"\bJuzgado\s+(\d{1,3}[º°]?|[^\W\d_]+(?:\s+(?:y\s+)?[^\W\d_]+){0,2}?)"
    r"\s+(?:\(\s*(\d{1,3})\s*\)\s+)?Penal\s+Municipal\b",
    re.I,
)
_FUNCION_JUZGADO = re.compile(
    r"(?:\s+de\s+Medell[ií]n\b)?,?\s+(?:con\s+Funci(ón|ones|on)\s+)?de\s+(Conocimiento|Control\s+de\s+Garant[ií]as)\b",
    re.I,
)


def _titulo(letras: str) -> str:
    return " ".join(
        p.lower() if p.lower() == "y" else p.capitalize() for p in letras.split()
    )


def _juzgado_a_quo(docs: list[Doc], cui_1a: str | None, alertas: list[str]) -> dict:
    ref = juzgado_de_radicado(cui_1a) if cui_1a else None
    if ref is None:
        return {}
    fallo = next((d for d in docs if d.rol == "fallo_a_quo" and not d.ruido), None)
    texto = fallo.texto() if fallo else ""
    hallados: list[int] = []
    coincidentes: list[tuple[str, bool]] = []
    motivo = ""
    for m in _JUZGADO.finditer(texto):
        n = m.group(1).rstrip("º°")
        numero = int(n) if n.isdecimal() else letras_a_numero(n)
        if numero is not None:
            hallados.append(numero)
        if numero != ref.numero:
            continue
        if m[2] and int(m[2]) != numero:
            motivo = "el número entre paréntesis no coincide con el nombre escrito"
            continue
        f = _FUNCION_JUZGADO.match(texto, m.end())
        if not f:
            continue
        funcion = "control_garantias" if "garant" in _plano(f[2]) else "conocimiento"
        if funcion != ref.funcion:
            motivo = "el fallo de 1.ª instancia nombra un juzgado de función distinta a la del radicado"
            continue
        letras = ref.letras if n.isdecimal() or numero <= 10 else _titulo(n)
        coincidentes.append((letras, (f[1] or "").lower() == "ones"))
    if coincidentes:
        if motivo:
            alertas.append(f"Juzgado de origen: {motivo}; se conserva la mención que sí coincide con el radicado. Verifique el nombre.")
        j = Juzgado(
            numero=ref.numero,
            funcion=ref.funcion,
            letras=Counter(letras for letras, _ in coincidentes).most_common(1)[0][0],
            plural=2 * sum(plural for _, plural in coincidentes) > len(coincidentes),
        )
        derivado = False
    else:
        j, derivado = ref, True
        if not motivo:
            if hallados and ref.numero not in hallados:
                motivo = f"el juzgado nombrado en el fallo no coincide con el número del radicado ({ref.numero})"
            elif hallados:
                motivo = "la mención del juzgado en el fallo no permite leer el nombre completo"
            else:
                motivo = "no se pudo identificar el juzgado en el fallo de 1.ª instancia" if fallo else "no hay fallo de 1.ª instancia legible"
        alertas.append(f"Juzgado de origen: {motivo}; se deriva del radicado como «{nombre_juzgado(j, 'cuerpo')}». Verifique el nombre antes de usarlo.")
    return {
        "juzgado_a_quo": nombre_juzgado(j, "cuerpo"),
        "juzgado_a_quo_numero": j.numero,
        "juzgado_a_quo_funcion": j.funcion,
        "juzgado_a_quo_letras": j.letras,
        "juzgado_a_quo_plural": j.plural,
        "juzgado_a_quo_derivado": derivado,
    }


def _palabras(texto: str) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9]+", _plano(texto))) + " "


def _nombra_alguno(palabras: str, nombres: list[str]) -> bool:
    frases = (" ".join(_palabras(n).split()) for n in nombres)
    return any(len(f) >= 6 and f" {f} " in palabras for f in frases)


def _nombra_juzgado(texto: str, numero: int) -> bool:
    for m in _JUZGADO_PENAL.finditer(_plano(texto)):
        n = m.group(1)
        if (int(n) if n.isdigit() else letras_a_numero(n)) == numero:
            return True
    return False


def _rotulo_ids(ids: Iterable[str]) -> str:
    return "CUIs" if all(len(i) == 23 for i in ids) else "radicados"


def _nombra_al_caso(
    d: Doc, accionantes: list[str], accionadas: list[str], juzgado: Juzgado | None, *, mismo_juzgado: bool = False
) -> str | None:
    """A qué del caso alude el texto de un documento de otro radicado, para dejarlo «para revisar» en vez de «ajeno».

    Si el otro radicado puede ser de este mismo juzgado, el nombre del juzgado y el de la accionada (que un juzgado y una EPS
    reciben en muchos procesos) no distinguen nada: solo cuenta el del accionante."""
    texto = d.texto()
    palabras = _palabras(texto)
    if _nombra_alguno(palabras, accionantes):
        return "al accionante"
    if mismo_juzgado:
        return None
    if _nombra_alguno(palabras, accionadas):
        return "a la accionada"
    if juzgado is not None and _nombra_juzgado(texto, juzgado.numero):
        return "al juzgado de primera instancia"
    return None


def _alertas_fechas(legibles: list[Doc], fechas: Fechas) -> list[str]:
    alertas = []
    for rol, valor, de_que, marca in (
        ("fallo_a_quo", fechas.fallo_a_quo, "del fallo de primera instancia", "⟦FALTA: fecha⟧ en el fallo y ⟦FALTA: fecha de la providencia⟧ en el formato de calidad"),
        ("auto_admisorio", fechas.admision, "del auto admisorio", "⟦FALTA: fecha de admisión⟧ en el formato de calidad"),
    ):
        d = next((d for d in legibles if d.rol == rol), None)
        if d is not None and valor is None:
            alertas.append(
                f"No se pudo leer la fecha {de_que} en el encabezado de «{d.nombre}»; saldrá como {marca}. "
                "Verifíquela en el documento y complétela a mano."
            )
    return alertas


_USO_DEL_AJENO = "no se entrega al modelo. Si es de este caso, marque «No es ajeno: conservar» en Documentos y guarde."


def _motivo_ajeno(decl: Declaracion, prefijo: str) -> str:
    rotulo, ids = _rotulo_ids(decl.ids), ", ".join(decl.ids)
    if decl.donde == "encabezado":
        sus = f"sus {rotulo} ({ids})"
    else:
        sus = f"no trae radicado en el encabezado y el que domina su texto ({decl.menciones} menciones) es otro: sus {rotulo} ({ids})"
    return f"{sus} no corresponden al caso {prefijo}; se trata como ajeno: {_USO_DEL_AJENO}"


def _motivo_errata(decl: Declaracion, prefijo: str) -> str:
    rotulo, ids = _rotulo_ids(decl.ids), ", ".join(decl.ids)
    return (
        f"sus {rotulo} ({ids}) difieren en un solo dígito del radicado del caso {prefijo}: puede ser una errata o un proceso vecino; "
        "queda para revisar y se entrega al modelo con una marca. Si es de este caso, confírmelo en Documentos y guarde."
    )


def _pertenencia(
    docs: list[Doc],
    prefijo: str | None,
    ajenos_previos: dict[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """(documentos ajenos y por qué, documentos «para revisar» y por qué, alertas) según el radicado que declara cada uno.

    Un documento con radicados que no son los del caso (ver ``radicado_ajeno.declaracion``) es «ajeno» y no se entrega al
    modelo, salvo que su texto nombre al accionante (o, si el otro radicado es de otro juzgado, a la accionada o al juzgado de
    primera instancia: «para revisar», con marca) o que su radicado difiera en un solo dígito del del caso (errata: «para
    revisar»). Las piezas obligatorias solo se avisan."""
    if prefijo is None:
        return {}, {}, [
            "No se encontró ningún CUI de 23 dígitos; no se pudo verificar la pertenencia de los documentos al caso."
        ]
    ajenos_previos = ajenos_previos or {}
    ajenos: dict[str, str] = {}
    revisar: dict[str, str] = {}
    alertas: list[str] = []
    ligadas = radicado_ajeno.ligadas_al_caso(
        [d for d in docs if d.rol in ROLES_ANCLA or d.rol in ("acta_reparto_2a", "acta_reparto_1a")], prefijo
    )
    caso = radicado_ajeno.crear_caso(prefijo, ligadas)
    fuera = {d.doc_id: decl for d in docs if (decl := radicado_ajeno.declaracion(d, caso))}
    acta = _partes_acta(
        [
            d
            for d in docs
            if d.doc_id not in ajenos_previos
            and (d.doc_id not in fuera or d.rol in ROLES_OBLIGATORIOS)
        ]
    )
    accionantes = _unicos(acta[1]) if acta else []
    accionadas = _unicos(acta[2]) if acta else []
    juzgado = juzgado_de_radicado(prefijo + "00")
    for d in docs:
        motivo = ajenos_previos.get(d.doc_id)
        if motivo is None:
            decl = fuera.get(d.doc_id)
            if decl is None:
                continue
            ids = ", ".join(decl.ids)
            if d.rol in ROLES_OBLIGATORIOS:
                que = (
                    f"difieren en un solo dígito del radicado del caso {prefijo}"
                    if decl.tipo == "errata"
                    else f"no corresponden al caso {prefijo}"
                )
                alertas.append(
                    f"{d.doc_id} {d.nombre}: figura como «{ETIQUETAS_ROL[d.rol]}» pero sus {_rotulo_ids(decl.ids)} ({ids}) {que}; revisar. "
                    "Se usa como tal; si no es de este caso, cámbiele el rol."
                )
                continue
            if decl.tipo == "errata":
                revisar[d.doc_id] = motivo = _motivo_errata(decl, prefijo)
                alertas.append(f"{d.doc_id} {d.nombre}: {motivo}")
                continue
            nombra = _nombra_al_caso(d, accionantes, accionadas, juzgado, mismo_juzgado=decl.mismo_juzgado)
            if nombra:
                revisar[d.doc_id] = motivo = (
                    f"sus {_rotulo_ids(decl.ids)} ({ids}) no corresponden al caso {prefijo}, pero el texto nombra {nombra}; "
                    "queda para revisar y se entrega al modelo con una marca."
                )
                alertas.append(f"{d.doc_id} {d.nombre}: {motivo}")
                continue
            motivo = _motivo_ajeno(decl, prefijo)
        ajenos[d.doc_id] = motivo
        alertas.append(f"{d.doc_id} {d.nombre}: {motivo}")
    return ajenos, revisar, alertas


ETIQUETAS_ROL = {
    "acta_reparto_1a": "Acta de reparto de primera instancia",
    "acta_reparto_2a": "Acta de reparto de la impugnación",
    "escrito_tutela": "Escrito de tutela",
    "subsanacion": "Subsanación",
    "auto_admisorio": "Auto admisorio",
    "auto_inadmisorio": "Auto inadmisorio",
    "auto_vinculacion": "Auto de vinculación",
    "contestacion": "Contestación",
    "fallo_a_quo": "Fallo de primera instancia",
    "impugnacion": "Impugnación",
    "auto_concede_impugnacion": "Auto que concede la impugnación",
    "notificacion": "Notificación",
    "correo": "Correo",
    "memorial": "Memorial",
    "indice": "Índice",
    "anexo": "Anexo",
    "producto_despacho": "Producto del despacho",
    "otro": "Otro",
}
_ID_DOC = re.compile(r"(?<![\w-])\d[a-z]-\d{3,}(?![\w-])")


def con_nombres_de_archivo(ing: Ingesta) -> Callable[[str], str]:
    """Cambia en un texto el identificador interno de cada documento («1a-004», «1a-004 004.pdf») por el nombre de su archivo.

    Las alertas y la evidencia se guardan con el identificador porque el resto del sistema lo usa; quien las lee en pantalla
    conoce los documentos por su nombre."""
    nombres = {d.doc_id: d.nombre for d in ing.documentos}

    def cambiar(texto: str) -> str:
        for doc_id, nombre in nombres.items():
            for unido in (f"{doc_id} · {nombre}", f"{doc_id} {nombre}"):
                texto = texto.replace(unido, f"«{nombre}»")
        return _ID_DOC.sub(lambda m: f"«{nombres[m.group()]}»" if m.group() in nombres else m.group(), texto)

    return cambiar


PIEZAS_UNICAS = (
    "escrito_tutela",
    "auto_admisorio",
    "fallo_a_quo",
    "impugnacion",
    "auto_concede_impugnacion",
    "acta_reparto_2a",
)


def _fecha_fallo(d: Doc) -> str | None:
    return _fecha_encabezado(d.texto())


def _dmy(iso: str | None) -> str:
    return f"{iso[8:]}/{iso[5:7]}/{iso[:4]}" if iso else "no legible"


def _alerta_otra_sentencia(d: Doc, docs: list[Doc]) -> str:
    texto = f"{d.doc_id} {d.nombre}: {d.evidencia}"
    m = re.match(r"Otra sentencia del mismo caso; se conserva (\S+)", d.evidencia)
    conservado = next((x for x in docs if m and x.doc_id == m.group(1) and x.rol == "fallo_a_quo"), None)
    if conservado is None:
        return texto
    return (
        f"{texto} Fecha del encabezado: {d.nombre} {_dmy(_fecha_fallo(d))}, {conservado.nombre} {_dmy(_fecha_fallo(conservado))}. "
        f"Si el fallo impugnado es {d.nombre}, cámbiele el rol a «Fallo de primera instancia»."
    )


def _alerta_repetidos(rol: str, varios: list[Doc]) -> str:
    lista = ", ".join(
        f"{d.doc_id} {d.nombre}" + (f" (de {quien})" if (quien := remitente(d)) else "") for d in varios
    )
    if rol == "impugnacion":
        sigue = (
            "el modelo los recibe todos y la fecha de la impugnación sale del más antiguo. Dos escritos son normales si impugnaron "
            "dos partes; un correo que solo se pronuncia sobre la impugnación de otro no es una impugnación: revise cada uno"
        )
    elif rol == "escrito_tutela":
        sigue = "el modelo los recibe todos; verifique que sean del mismo caso"
    else:
        sigue = (
            "los metadatos (partes, juzgado y fechas) se leen del primero de la lista. Deje el rol solo en el que corresponde "
            "y cámbiele el rol a los demás"
        )
    return f"Hay más de un documento con el rol «{ETIQUETAS_ROL[rol]}» ({lista}); {sigue}."


def _derivar(
    docs: list[Doc],
    ignorados: list[str],
    alertas_lectura: list[str],
    llamadas_jev: list[dict] | None = None,
    alertas_servidor: list[str] | None = None,
) -> Ingesta:
    derivadas = [
        f"Se ignoró la carpeta {carpeta}: corresponde a segunda instancia y no se lee."
        for carpeta in ignorados
    ]

    for d in docs:
        d.cuis = list(Counter(extraer_cuis(d.texto())))
    prefijo, discrepancia = _decidir_prefijo(docs)
    ajenos_sin_jev = None
    if any(d.rol_origen == "jev" for d in docs):
        sin_jev = [
            d.model_copy(update={"rol": "otro"}) if d.rol_origen == "jev" else d
            for d in docs
        ]
        ajenos_sin_jev, _, _ = _pertenencia(sin_jev, _prefijo_caso(sin_jev))
    if discrepancia is not None:
        derivadas.append(_alerta_discrepancia(discrepancia))
    ajenos, revisar, alertas_pertenencia = _pertenencia(docs, prefijo, ajenos_sin_jev)
    derivadas += alertas_pertenencia
    for d in docs:
        d.motivo_pertenencia = ajenos.get(d.doc_id) or revisar.get(d.doc_id) or ""

    vistos: dict[str, str] = {}
    for d in docs:
        d.ruido, d.motivo_ruido = False, ""
        for p in d.paginas:
            p.ruido = not p.sin_texto and _es_certificado(p.texto)
        con_texto = [p for p in d.paginas if not p.sin_texto]
        if con_texto and all(p.ruido for p in con_texto):
            d.ruido, d.motivo_ruido = (
                True,
                "Certificado de existencia y representación legal",
            )
        elif d.sha256 in vistos:
            d.ruido, d.motivo_ruido = True, f"Duplicado exacto de {vistos[d.sha256]}"
        vistos.setdefault(d.sha256, d.doc_id)

    utiles = [d for d in docs if d.doc_id not in ajenos and d.doc_id not in revisar]
    presentes = {d.rol for d in utiles}
    faltantes = [r for r in ROLES_OBLIGATORIOS if r not in presentes]
    esperados = [r for r in ROLES_ESPERADOS if r not in presentes]
    for d in utiles:
        ciegas = [p.n for p in d.paginas if p.sin_texto]
        if d.rol in ROLES_OBLIGATORIOS and ciegas:
            derivadas.append(
                f"{d.doc_id} {d.nombre} ({ETIQUETAS_ROL[d.rol]}): páginas sin texto legible: {', '.join(map(str, ciegas))}. "
                "El modelo no las leerá: pida una versión legible de esas páginas."
            )

    for d in docs:
        if d.doc_id not in ajenos and d.rol == "otro" and d.evidencia.startswith(
            ("Otra sentencia del mismo caso", "Sentencia de otro radicado")
        ):
            derivadas.append(_alerta_otra_sentencia(d, docs))
    for rol in PIEZAS_UNICAS:
        varios = [d for d in utiles if d.rol == rol and not d.ruido]
        if len(varios) > 1:
            derivadas.append(_alerta_repetidos(rol, varios))
    for d in utiles:
        if d.rol == "fallo_a_quo" and not d.ruido and d.rol_origen == "contenido" and largo_visible(d) < MIN_CHARS_FALLO:
            derivadas.append(
                f"{d.doc_id} {d.nombre}: se tomó como fallo de primera instancia aunque es corto ({miles(largo_visible(d))} caracteres, "
                f"{cuenta(len(d.paginas), 'página')}): trae los títulos y el cierre de una sentencia de tutela. Verifique que sea la sentencia "
                "y no otra providencia; si no lo es, cámbiele el rol."
            )
    for rol in faltantes:
        for d in utiles:
            if not d.ruido and d.rol not in ROLES_OBLIGATORIOS and (motivo := candidato(d, rol)):
                derivadas.append(
                    f"{d.doc_id} {d.nombre} podría ser la pieza que falta ({ETIQUETAS_ROL[rol]}): {motivo}. "
                    f"Hoy figura como «{ETIQUETAS_ROL[d.rol]}»; si lo es, cámbiele el rol."
                )
    if utiles and not any(d.rol == "notificacion" and not d.ruido for d in utiles):
        derivadas.append(
            "No se encontró el correo con que el juzgado notificó la providencia (rol Notificación): los borradores de correo "
            "saldrán con «⟦FALTA: destinatarios⟧». Si ese correo está en el expediente, revise su rol."
        )
    if prefijo is not None:
        for d in utiles:
            if d.rol == "fallo_a_quo" and not d.ruido and (
                prefijo + "01" in _cuis_cabecera(d)
                or re.search(r"penal\s+del\s+circuito", _plano(texto_cabecera(d)[:1500]))
            ):
                derivadas.append(
                    f"{d.doc_id} {d.nombre}: el fallo de 1.ª instancia parece de un Juzgado Penal del Circuito o de la impugnación (segunda instancia); revisar."
                )

    accionante, accionadas, accionantes = _extraer_partes(utiles, derivadas)
    if not accionantes and (con_agencia := _escrito_con_agencia(utiles)) is not None:
        derivadas.append(agencia.alerta_del_escrito(f"{con_agencia.doc_id} {con_agencia.nombre}"))
    legibles = [d for d in utiles if not d.ruido]
    cui_1a_ = prefijo + "00" if prefijo else None
    metadatos = Metadatos(
        cui_1a=cui_1a_,
        cui_2a=prefijo + "01" if prefijo else None,
        accionante=accionante,
        accionadas=accionadas,
        accionantes=accionantes,
        fechas=_extraer_fechas(legibles),
        **_juzgado_a_quo(legibles, cui_1a_, derivadas),
    )
    derivadas += _alertas_fechas(legibles, metadatos.fechas)
    derivadas += alertas_jev(docs)
    return Ingesta(
        documentos=docs,
        docs_ajenos=list(ajenos),
        docs_revisar=list(revisar),
        faltantes=faltantes,
        esperados_faltantes=esperados,
        alertas=alertas_lectura + derivadas,
        alertas_lectura=alertas_lectura,
        alertas_servidor=list(alertas_servidor or []),
        ignorados=ignorados,
        metadatos=metadatos,
        llamadas_jev=list(llamadas_jev or []),
    )


def reaplicar(ing: Ingesta, roles: dict[str, Rol]) -> Ingesta:
    docs = [d.model_copy(deep=True) for d in ing.documentos]
    for d in docs:
        if d.doc_id in roles and (
            roles[d.doc_id] != d.rol
            or d.doc_id in ing.docs_ajenos
            or d.doc_id in ing.docs_revisar
            or d.rol_origen == "jev"
        ):
            d.rol, d.rol_origen = roles[d.doc_id], "usuario"
            d.evidencia = "Rol fijado por el usuario."
    fijados = {d.doc_id: d.rol for d in docs if d.rol_origen == "usuario"}
    if fijados:
        eventos.emitir(
            "ingesta",
            "lee",
            f"{'Se conserva' if len(fijados) == 1 else 'Se conservan'} {cuenta(len(fijados), 'rol fijado', 'roles fijados')} por el usuario.",
            {"roles": fijados},
        )
    sin_jev_viejas = [a for a in ing.alertas_lectura if "Jev sugiere el rol" not in a]
    nueva = _derivar(docs, list(ing.ignorados), sin_jev_viejas, ing.llamadas_jev, ing.alertas_servidor)
    if fijados:
        _emitir_faltantes(nueva)
    return nueva


def _opiniones_conservadas(docs: list[Doc], previa: Ingesta | None) -> dict[str, OpinionRol]:
    """La opinión de Jev que una lectura anterior ya obtuvo de cada archivo que no cambió (mismo contenido y nombre), por ``doc_id``.

    Jev solo ve el nombre y el encabezado del archivo, así que su opinión no depende de qué otros archivos tiene el caso.
    """
    if previa is None:
        return {}
    anteriores = {(d.sha256, d.nombre): d for d in previa.documentos if d.jev_rol and d.jev_confianza is not None}
    return {
        d.doc_id: OpinionRol(
            doc_id=d.doc_id,
            rol=anterior.jev_rol,
            confianza=anterior.jev_confianza,
            probabilidades=dict(anterior.jev_probabilidades),
            llamada={},
        )
        for d in docs
        if (anterior := anteriores.get((d.sha256, d.nombre))) is not None
    }


def alertas_jev(docs: list[Doc]) -> list[str]:
    """Las opiniones de Jev que llegan al umbral y discrepan del rol vigente de un documento que el usuario no ha fijado.

    Se calculan del estado actual de cada documento, no al leerlo: si el usuario acepta la sugerencia o fija otro rol,
    la alerta se retira en lugar de seguir diciendo cómo «quedó» el documento al ingerir."""
    alertas = []
    for d in docs:
        if (
            d.rol_origen == "usuario"
            or d.jev_rol is None
            or d.jev_confianza is None
            or d.jev_umbral is None
            or d.jev_confianza < d.jev_umbral
            or d.jev_rol == d.rol
        ):
            continue
        alertas.append(
            f"«{d.nombre}»: Jev sugiere el rol «{ETIQUETAS_ROL.get(d.jev_rol, d.jev_rol)}» ({round(d.jev_confianza * 100)} % de confianza) "
            f"y el documento quedó como «{ETIQUETAS_ROL.get(d.rol, d.rol)}». Si Jev tiene razón, use «Aceptar» en su fila; "
            "si no, fije el rol que corresponde y guarde."
        )
    return alertas


def _segunda_opinion_jev(
    docs: list[Doc], cfg: Config, jev: JevClient | None, previa: Ingesta | None = None
) -> tuple[list[str], list[dict]]:
    if cfg.jev.modo == "apagado":
        return [], []
    cliente = jev if jev is not None else cliente_jev(cfg)
    conservadas = _opiniones_conservadas(docs, previa)
    if cliente is None and not conservadas:
        return [], []
    llamadas: list[dict] = []
    nuevas: dict[str, OpinionRol] = {}
    alertas: list[str] = []
    pendientes = [d for d in docs if d.doc_id not in conservadas]
    if conservadas:
        eventos.emitir(
            "ingesta",
            "verifica",
            f"Se conserva la opinión de Jev sobre {len(conservadas)} de {cuenta(len(docs), 'documento ya leído', 'documentos ya leídos')}; "
            + (
                "no queda ningún documento por consultar."
                if not pendientes
                else f"solo se consulta por {'el restante' if len(pendientes) == 1 else f'los {len(pendientes)} restantes'}."
            ),
            {"jev": "conservada", "conservadas": len(conservadas), "por_consultar": len(pendientes)},
        )
    if cliente is not None and pendientes:
        consultadas, alertas = segunda_opinion(pendientes, cliente, cfg, llamadas=llamadas)
        nuevas = {o.doc_id: o for o in consultadas}
    opiniones = [o for d in docs if (o := conservadas.get(d.doc_id) or nuevas.get(d.doc_id)) is not None]
    ajenos = None
    if opiniones and cfg.jev.modo == "relleno":
        ajenos, _, _ = _pertenencia(docs, _prefijo_caso(docs))
    aplicar(docs, opiniones, cfg, ajenos=ajenos)
    return alertas, llamadas


def ingerir(caso_dir: Path, cfg: Config, jev: JevClient | None = None, previa: Ingesta | None = None) -> Ingesta:
    """Lee ``insumos/``. Con ``previa`` (la lectura guardada) Jev solo se consulta por los archivos que no estaban en ella."""
    base = Path(caso_dir) / "insumos"
    if not base.is_dir():
        return Ingesta(
            documentos=[],
            faltantes=list(ROLES_OBLIGATORIOS),
            esperados_faltantes=list(ROLES_ESPERADOS),
            alertas=[f"No existe la carpeta de insumos: {base}."],
        )
    archivos, alertas_lectura, ignorados = _recolectar(base)
    por_tipo = Counter(r.suffix.lower().lstrip(".").upper() for r in archivos)
    eventos.emitir(
        "ingesta",
        "lee",
        f"{'Se lee' if len(archivos) == 1 else 'Se leen'} {cuenta(len(archivos), 'archivo')} de insumos ({', '.join(f'{n} {t}' for t, n in sorted(por_tipo.items())) or 'ninguno'})"
        + (f"; {len(alertas_lectura)} con formato no soportado" if alertas_lectura else "")
        + (f"; {'se ignora' if len(ignorados) == 1 else 'se ignoran'} {cuenta(len(ignorados), 'carpeta')} de segunda instancia" if ignorados else "")
        + ".",
        {"archivos": len(archivos), "por_tipo": dict(por_tipo), "no_soportados": len(alertas_lectura), "ignorados": ignorados},
    )

    docs: list[Doc] = []
    for i, ruta in enumerate(archivos, 1):
        docs.append(
            Doc(
                doc_id=f"1a-{i:03d}",
                ruta=ruta.relative_to(base).as_posix(),
                nombre=ruta.name,
                instancia="1a",
                rol="otro",
                sha256=_sha256(ruta),
                paginas=[],
            )
        )

    ocr = cfg.ocr and _ocr_disponible()
    dir_cache = (cfg.cache_dir_path() / "ocr-psm1") if ocr else None
    with _un_hilo_por_tesseract():
        leidos = _leer_expediente(archivos, docs, dir_cache)
    for d, (paginas, alertas_pagina, motivo) in zip(docs, leidos):
        d.paginas = paginas
        d.motivo_ilegible = motivo
        alertas_lectura += alertas_pagina
    alertas_servidor: list[str] = []
    if not shutil.which("pdftotext") and any(
        r.suffix.lower() == ".pdf" for r in archivos
    ):
        alertas_servidor.append(
            "El servidor no tiene instalado pdftotext (poppler-utils): se usa un lector de PDF alternativo que ordena peor el texto "
            "y puede fallar con PDF cifrados. Avise a quien administra el servidor."
        )
    if dir_cache is not None and any(p.ocr for d in docs for p in d.paginas):
        if problema := almacenamiento.problema_carpeta(dir_cache):
            alertas_servidor.append(
                f"La caché del OCR no se puede escribir: {problema} El OCR se repetirá en cada lectura. Avise a quien administra el servidor "
                f"para que revise la carpeta de caché ({VARIABLE_CACHE} o cache_dir)."
            )
    if cfg.ocr and not ocr and any(p.sin_texto for d in docs for p in d.paginas):
        alertas_servidor.append(
            "OCR no disponible en el servidor (falta tesseract o el extra «ocr»): las páginas escaneadas no se pueden leer. "
            "Avise a quien administra el servidor; mientras tanto, pida versiones de esos documentos con texto."
        )
    alertas_lectura += alertas_servidor

    for d in docs:
        d.rol, d.evidencia = clasificar(d)
    prefijo = _prefijo_caso(docs)
    resolver_caso(docs, prefijo, _fecha_fallo)
    avisos_jev, llamadas_jev = _segunda_opinion_jev(docs, cfg, jev, previa)
    alertas_lectura += avisos_jev
    if cfg.jev.modo != "apagado":
        con_opinion = sum(1 for d in docs if d.jev_rol)
        del_modo = avisos_jev + alertas_jev(docs)
        eventos.emitir(
            "ingesta",
            "verifica",
            f"Segunda opinión de Jev (modo {cfg.jev.modo}): {cuenta(len(llamadas_jev), 'consulta')}, "
            f"{con_opinion} de {cuenta(len(docs), 'documento')} con rol propuesto, {cuenta(len(del_modo), 'alerta')}.",
            {"jev": "listo", "modo": cfg.jev.modo, "consultas": len(llamadas_jev), "con_opinion": con_opinion, "alertas": del_modo},
        )
    if cfg.jev.modo == "relleno":
        resolver_caso(docs, prefijo, _fecha_fallo)
        for d in docs:
            if d.rol_origen == "jev" and d.rol != d.jev_rol:
                d.rol_origen = "contenido"
    ing = _derivar(docs, ignorados, alertas_lectura, llamadas_jev, alertas_servidor)
    for d in ing.documentos:
        jev_txt = (
            f"; Jev propone {d.jev_rol} ({d.jev_confianza:.0%})"
            if d.jev_rol and d.jev_confianza is not None
            else (f"; Jev propone {d.jev_rol}" if d.jev_rol else "")
        )
        eventos.emitir(
            "ingesta",
            "lee",
            f"{d.ruta}: rol {d.rol} (origen: {d.rol_origen}){jev_txt}"
            + ("; ajeno al caso" if d.doc_id in ing.docs_ajenos else "")
            + ("; para revisar" if d.doc_id in ing.docs_revisar else "")
            + (f"; ruido: {d.motivo_ruido}" if d.ruido else "")
            + ".",
            {
                "doc_id": d.doc_id,
                "archivo": d.ruta,
                "rol": d.rol,
                "rol_origen": d.rol_origen,
                "evidencia": d.evidencia,
                "jev_rol": d.jev_rol,
                "jev_confianza": d.jev_confianza,
                "ajeno": d.doc_id in ing.docs_ajenos,
                "revisar": d.doc_id in ing.docs_revisar,
                "ruido": d.ruido,
            },
        )
    _emitir_faltantes(ing)
    return ing


ETIQUETAS_OBLIGATORIOS = {
    "escrito_tutela": "Escrito de tutela",
    "fallo_a_quo": "Fallo de primera instancia",
    "impugnacion": "Impugnación",
}


def obligatorios_sin_texto(ing: Ingesta) -> list[Doc]:
    """Documentos de una pieza obligatoria de la que el modelo no podrá leer ni una palabra.

    Una pieza cuenta como ilegible cuando ninguno de los documentos que la cubren (sin contar los ajenos ni los
    «para revisar») tiene una sola página con texto que llegue al modelo; los documentos y páginas de ruido
    (certificados, duplicados) no llegan, así que no cuentan. Con otro documento legible del mismo rol la pieza se lee.
    """
    fuera = set(ing.docs_ajenos) | set(ing.docs_revisar)
    cubiertos = [d for d in ing.documentos if d.rol in ROLES_OBLIGATORIOS and d.doc_id not in fuera]
    legibles = {
        d.rol
        for d in cubiertos
        if not d.ruido and any(not p.ruido and not p.sin_texto and p.texto.strip() for p in d.paginas)
    }
    return [d for d in cubiertos if d.rol not in legibles]


def aviso_sin_texto(ing: Ingesta, confirmados: list[str] | None) -> str | None:
    pendientes = [d for d in obligatorios_sin_texto(ing) if d.doc_id not in (confirmados or [])]
    if not pendientes:
        return None
    piezas = ", ".join(f"{ETIQUETAS_OBLIGATORIOS[d.rol]} ({d.nombre})" for d in pendientes)
    return (
        f"Piezas obligatorias sin texto legible: {piezas}. El modelo no podrá leerlas y redactará sin ellas; "
        "confirme que desea continuar de todos modos."
    )


def _emitir_faltantes(ing: Ingesta) -> None:
    sin_texto = obligatorios_sin_texto(ing)
    avisos = []
    if ing.faltantes:
        avisos.append(f"Faltan documentos obligatorios: {', '.join(ing.faltantes)}.")
    if sin_texto:
        avisos.append(f"Documentos obligatorios sin texto legible: {', '.join(d.nombre for d in sin_texto)}.")
    eventos.emitir(
        "ingesta",
        "verifica",
        (" ".join(avisos) or f"Están los documentos obligatorios: {', '.join(ROLES_OBLIGATORIOS)}.")
        + (f" No se encontraron: {', '.join(ing.esperados_faltantes)}." if ing.esperados_faltantes else "")
        + (f" {cuenta(len(ing.alertas), 'alerta')} de ingesta." if ing.alertas else ""),
        {"faltantes": ing.faltantes, "esperados_faltantes": ing.esperados_faltantes, "alertas": len(ing.alertas)},
    )


def texto_para_llm(
    ing: Ingesta, roles: set[str] | None = None, max_chars: int = 120000
) -> str:
    plan = contexto_documentos.apertura(ing, max_chars, roles)
    for recorte in plan.recortes:
        alerta = f"{recorte.doc.doc_id} {recorte.doc.nombre}: texto truncado a {max_chars} caracteres para el LLM."
        if alerta not in ing.alertas:
            ing.alertas.append(alerta)
    return plan.texto


ETIQUETA_CERTIFICADO = "· CERTIFICADO DE EXISTENCIA"
ROLES_ESCRITOS = ("escrito_tutela", "subsanacion", "contestacion", "impugnacion", "memorial")
_CLAVES_APODERADOS = re.compile(
    r"apoderad|abogad|poderdante|\bpoder(?:es)?\s+(?:especial|general|amplio)|\b(?:confiero|otorgo|sustituyo|reasumo)\b"
    r"|\bt\.\s?p\.|\btp\b|tarjeta\s+profesional|representante\s+legal|sustitucion\s+de(?:l)?\s+poder"
)
_IDENTIFICA_ABOGADO = re.compile(r"\bt\.\s?p\.|\btp\b|tarjeta\s+profesional")
_OTORGA_PODER = re.compile(
    r"\b(?:confiero|otorgo|sustituyo|reasumo)\b|\b(?:confiere|otorga|sustituye)n?\s+(?:el\s+|un\s+)?poder\b"
    r"|\bpoder\s+(?:especial|general|amplio)\b"
)
_NIVEL_FIRMA, _NIVEL_PODER, _NIVEL_CUERPO, _NIVEL_ANEXO, _NIVEL_CERTIFICADO = range(5)
_MARGEN_TRUNCADO = 500
_DOCS_EN_ALERTA = 4


def es_pagina_certificado(p: Pagina) -> bool:
    return not p.sin_texto and (p.ruido or _es_certificado(p.texto))


def documentos_para_apoderados(ing: Ingesta) -> list[Doc]:
    return [
        d
        for d in ing.documentos
        if d.doc_id not in ing.docs_ajenos
        and d.rol != "producto_despacho"
        and not (d.ruido and d.motivo_ruido.startswith("Duplicado"))
    ]


def paginas_para_apoderados(ing: Ingesta, max_chars: int = 150_000) -> tuple[str, list[str]]:
    """Páginas del expediente que sirven para identificar a los abogados y sus poderes.

    Toma las páginas que nombran poderes, apoderados, abogados, tarjetas profesionales o
    representantes legales; la primera página de cada escrito de parte y la última de su texto
    (donde se firma), y todas las páginas de certificados de existencia y representación (que
    ``texto_para_llm`` omite por ser ruido), marcadas con ``ETIQUETA_CERTIFICADO``. Usa el
    formato ``### DOC`` / ``[p. N]`` de ``texto_para_llm``, que no cambia.

    Si las páginas superan ``max_chars``, el tope se llena por niveles, de lo que más identifica
    a un abogado a lo que menos, y dentro de cada nivel por turnos entre los archivos, para que un
    archivo largo no deje sin lugar a los demás: 1) la primera página (el oficio o la portada), la
    última página del escrito (la firma) y las que traen una tarjeta profesional o un otorgamiento;
    2) los poderes anexos (``contexto_documentos.paginas_accesorias`` los distingue del escrito);
    3) el resto del texto del escrito que nombra apoderados o abogados; 4) los demás anexos; 5) los
    certificados de existencia, que son los más largos. Devuelve una alerta con lo omitido.
    """
    docs = documentos_para_apoderados(ing)
    candidatas: list[tuple[int, int, int, Doc, Pagina]] = []
    for i, d in enumerate(docs):
        legibles = [p for p in d.paginas if p.texto.strip() and not p.sin_texto]
        accesorias = contexto_documentos.paginas_accesorias(d)
        firma = [p.n for p in legibles if p.n not in accesorias and not es_pagina_certificado(p)]
        bordes = {legibles[0].n, firma[-1] if firma else legibles[0].n} if legibles and d.rol in ROLES_ESCRITOS else set()
        for p in legibles:
            plano = _plano(p.texto)
            if es_pagina_certificado(p):
                nivel = _NIVEL_CERTIFICADO
            elif not _CLAVES_APODERADOS.search(plano) and p.n not in bordes:
                continue
            elif p.n in accesorias:
                nivel = _NIVEL_PODER if _OTORGA_PODER.search(plano) else _NIVEL_ANEXO
            elif p.n in bordes or _IDENTIFICA_ABOGADO.search(plano) or _OTORGA_PODER.search(plano):
                nivel = _NIVEL_FIRMA
            else:
                nivel = _NIVEL_CUERPO
            candidatas.append((nivel, i, p.n, d, p))

    def encabezado(d: Doc) -> str:
        aviso = f"\n{AVISO_REVISAR}" if d.doc_id in ing.docs_revisar else ""
        return f"### DOC {d.doc_id} | {d.rol} | {d.nombre}{aviso}"

    turnos: dict[tuple[int, int], int] = {}
    ordenadas: list[tuple[int, int, int, int, Doc, Pagina]] = []
    for nivel, i, n, d, p in sorted(candidatas, key=lambda c: c[:3]):
        turno = turnos[(nivel, i)] = turnos.get((nivel, i), -1) + 1
        ordenadas.append((nivel, turno, i, n, d, p))

    restante = max_chars
    elegidas: dict[int, dict[int, str]] = {}
    omitidas: dict[int, int] = {}
    mas_alto = _NIVEL_CERTIFICADO + 1
    truncada = False
    for nivel, _, i, n, d, p in sorted(ordenadas, key=lambda c: c[:4]):
        rotulo = f"[p. {p.n}] {ETIQUETA_CERTIFICADO}" if es_pagina_certificado(p) else f"[p. {p.n}]"
        bloque = f"{rotulo}\n{p.texto}"
        extra = 0 if i in elegidas else len(encabezado(d)) + 3
        if len(bloque) + 1 + extra <= restante:
            elegidas.setdefault(i, {})[n] = bloque
            restante -= len(bloque) + 1 + extra
            continue
        mas_alto = min(mas_alto, nivel)
        if restante - extra > _MARGEN_TRUNCADO:
            elegidas.setdefault(i, {})[n] = bloque[: restante - extra - 30] + "\n[... TRUNCADO ...]"
            restante, truncada = 0, True
        else:
            omitidas[i] = omitidas.get(i, 0) + 1

    bloques = [
        f"{encabezado(docs[i])}\n" + "\n".join(paginas[n] for n in sorted(paginas))
        for i, paginas in sorted(elegidas.items())
    ]
    alertas: list[str] = []
    if omitidas or truncada:
        total = sum(omitidas.values())
        por_archivo = sorted(omitidas.items(), key=lambda t: (-t[1], t[0]))
        detalle = ", ".join(f"{docs[i].doc_id}: {k}" for i, k in por_archivo[:_DOCS_EN_ALERTA])
        if len(por_archivo) > _DOCS_EN_ALERTA:
            detalle += f" y {len(por_archivo) - _DOCS_EN_ALERTA} archivos más"
        partes = []
        if total:
            partes.append(f"se omitió 1 página ({detalle})" if total == 1 else f"se omitieron {total} páginas ({detalle})")
        if truncada:
            partes.append("se truncó una página")
        cierre = (
            "Las páginas con firma, tarjeta profesional o poder se enviaron completas; puede faltar un abogado que solo conste en las omitidas."
            if mas_alto >= _NIVEL_CUERPO
            else "Puede faltar algún abogado o poder."
        )
        alertas.append(
            f"ALERTA: Identificación de apoderados: las páginas pertinentes superan el tope de {max_chars} caracteres; "
            f"{' y '.join(partes)}. {cierre}"
        )
    return "\n\n".join(bloques), alertas
