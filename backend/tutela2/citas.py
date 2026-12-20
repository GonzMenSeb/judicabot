from __future__ import annotations

import csv
import io
import json
import logging
import math
import re
import time
import unicodedata
import urllib.error
import urllib.request
from http.client import HTTPException
from bisect import bisect_right
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable, Literal, NamedTuple
from urllib.parse import urlparse

from tutela2 import almacenamiento, eventos
from tutela2.config import VARIABLE_CACHE, Config
from tutela2.cuentas import cuenta
from tutela2.models import CitaPropuesta, CitaVerificada

log = logging.getLogger("tutela2")

BASE_RELATORIA = "https://www.corteconstitucional.gov.co/relatoria"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)
MIN_BYTES_PAGINA = 20_000
MARCA_PROVIDENCIA = b"encabezado.js"
MARCAS_SHELL = (b"data-beasties-container", b"<app-root")
VENTANA_MARCA = 1024
VENTANA_SHELL = 16_384
EDAD_MAX_DATASET_S = 30 * 24 * 3600
TIMEOUT_S = 60
VENTANA_ID = 6000
MARCA_NOTAS = "\ue001"
RUTA_NORMAS = Path(__file__).parent / "assets" / "normas_citables.json"
NGRAMA_NORMA = 4
NGRAMA_CERCANO = 3
UMBRAL_PASAJE_CERCANO = 0.5
MAX_PALABRAS_PASAJE = 150
UMBRAL_RELEVANCIA = 0.45
UMBRAL_CUENTA = 0.75
SOLAPE_COPIA = 0.8
NGRAMA_COPIA = 4
MAX_CANDIDATOS = 3
MIN_TERMINOS_REGLA = 4
LARGO_RAIZ = 6
MAX_SENTENCIAS_POR_VERIFICACION = 8
MIN_TOKENS_ORACION_CERCANA = 5
PREFIJO_REGLA = "Regla de las citas:"
PRIMER_ANIO_DE_CUATRO_CIFRAS = 1000

NOMBRES_FEMENINOS = {
    "gloria", "diana", "clara", "maria", "cristina", "natalia", "paola",
    "adriana", "carmenza", "carolina", "catalina", "karena", "ligia", "lina",
    "lucy", "marcela", "martha", "myriam",
}
NO_PONENTES = {"sala plena", "conjuez"}
COLUMNAS_DATASET = ("sentencia", "magistrado_a", "fecha_sentencia")

RE_SENTENCIA = re.compile(
    r"\b(SU|T|C)(?:\s?[-.‑–]\s?|\s)?(\d{1,4})([A-Z])?"
    r"(?:\s?[-/]\s?(\d{4}|\d{2})|\s+(?i:de|del)\s+(\d{4}))(?![\dA-Za-z])"
)
RE_MP_DECLARADO = re.compile(
    r"(?i:\bM\.?\s?P\.?|magistrad[oa](?:\s+ponente)?)\s*:?\s*(?i:Dra?\.?\s+)?"
    r"([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+){1,4})"
)

_PARENTESIS = re.compile(r"\([^()]{0,300}\)")
_CORCHETES = re.compile(r"\[[^\[\]]{0,300}\]")
_INVISIBLES = re.compile("[­​-‏⁠﻿]")
_MARCAS = re.compile("[̀-ͯ]")
_NO_ALFANUM = re.compile(r"[^a-z0-9ñ]+")
_ESPACIOS = re.compile(r"\s+")
_ID_NOTA = re.compile(r"ftn\d+")


class ErrorDataset(RuntimeError):
    pass


MENSAJE_SIN_DATASET = (
    "No se pudo obtener el dataset de sentencias de la Corte Constitucional, que se usa para verificar las citas, y el "
    "servidor no tiene una copia. Revise la conexión del servidor con datos.gov.co (o abra la aplicación desde un equipo con "
    "acceso a internet, para que el navegador lo cargue) y pulse «Continuar»; el detalle consta en el registro del servidor."
)
MENSAJE_DATASET_INVALIDO = (
    "El archivo que se descargó como dataset de sentencias no tiene el formato esperado y el servidor no tiene otra copia. "
    "Avise al administrador; el detalle consta en el registro del servidor."
)
MENSAJE_DATASET_ILEGIBLE = (
    "La copia local del dataset de sentencias está dañada o incompleta. Pulse «Continuar» para que el servidor la descargue "
    "de nuevo; si persiste, avise al administrador."
)


def _anio4(s: str) -> int:
    v = int(s)
    if len(s) == 4:
        return v
    return 1900 + v if v >= 92 else 2000 + v


def _clave(tipo: str, numero: int, sufijo: str, anio: int) -> str:
    return f"{tipo}-{numero:03d}{sufijo}/{anio % 100:02d}"


def _partes(m: re.Match) -> tuple[str, int, str, int]:
    tipo, numero, sufijo, a2, a4 = m.groups()
    return tipo, int(numero), sufijo or "", _anio4(a2 or a4)


def identificar_sentencia(s: str) -> tuple[str, int, str, int] | None:
    """(tipo, número, letra, año) de una sentencia como el dataset la escribe: ``T-539A/93`` lleva la letra ``A`` pegada al número."""
    m = RE_SENTENCIA.search(s.strip().upper())
    return _partes(m) if m else None


def normalizar_sentencia(s: str) -> tuple[str, int, int] | None:
    partes = identificar_sentencia(s)
    return None if partes is None or partes[2] else (partes[0], partes[1], partes[3])


def clave_dataset(tipo: str, numero: int, anio: int, sufijo: str = "") -> str:
    return _clave(tipo, numero, sufijo, anio)


def sentencias_en_texto(texto: str) -> set[str]:
    partes = (_partes(m) for m in RE_SENTENCIA.finditer(texto))
    return {_clave(*p) for p in partes if p[3] >= PRIMER_ANIO_DE_CUATRO_CIFRAS}


def url_relatoria(tipo: str, numero: int, anio: int, sufijo: str = "") -> str:
    aa = anio % 100
    nombre = f"SU{numero:03d}{sufijo}-{aa:02d}" if tipo == "SU" else f"{tipo}-{numero:03d}{sufijo}-{aa:02d}"
    return f"{BASE_RELATORIA}/{anio}/{nombre}.htm"


def _indexar(texto: str) -> dict[str, dict]:
    lector = csv.DictReader(io.StringIO(texto))
    faltan = [c for c in COLUMNAS_DATASET if c not in (lector.fieldnames or [])]
    if faltan:
        raise ValueError(f"Al CSV le faltan columnas: {', '.join(faltan)}.")
    indice = {f["sentencia"].strip(): f for f in lector if f.get("sentencia")}
    if not indice:
        raise ValueError("El CSV no trae ninguna sentencia.")
    return indice


def _guardar(datos: bytes, destino: Path) -> None:
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        almacenamiento.escribir_atomico(destino, datos)
    except OSError as e:
        motivo = almacenamiento.describir(e, destino.parent) or f"No se pudo guardar {destino} ({e.strerror or e})."
        raise almacenamiento.ErrorAlmacenamiento(
            f"{motivo} Revise la carpeta de caché ({VARIABLE_CACHE} o cache_dir)."
        ) from e


def guardar_dataset(datos: bytes, destino: Path) -> None:
    _indexar(datos.decode("utf-8-sig"))
    _guardar(datos, destino)


def _descargar_dataset(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return r.read()


def ruta_dataset(cfg: Config) -> Path:
    return cfg.cache_dir_path() / "cc_sentencias.csv"


@lru_cache(maxsize=4)
def _legible(ruta: str, mtime_ns: int, tam: int) -> bool:
    try:
        _indexar(Path(ruta).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, csv.Error):
        return False
    return True


def dataset_vigente(cfg: Config) -> bool:
    """Hay una copia local reciente que se puede leer: una dañada no cuenta, para que se vuelva a descargar o a subir."""
    ruta = ruta_dataset(cfg)
    try:
        st = ruta.stat()
        return (
            ruta.is_file()
            and time.time() - st.st_mtime < EDAD_MAX_DATASET_S
            and _legible(str(ruta), st.st_mtime_ns, st.st_size)
        )
    except OSError:
        return False


def _nota_dataset_vencido(cfg: Config) -> str:
    try:
        dias = int((time.time() - ruta_dataset(cfg).stat().st_mtime) // 86400)
    except OSError:
        return ""
    if dias * 86400 < EDAD_MAX_DATASET_S:
        return ""
    return f" La copia local del dataset es de hace {dias} días y no se pudo actualizar, así que puede no incluir sentencias recientes."


def motivo_sin_dataset(cfg: Config) -> str | None:
    """Por qué el servidor no podría guardar el dataset que le sube el navegador (ninguna copia local y la caché no se puede escribir); ``None`` si puede."""
    ruta = ruta_dataset(cfg)
    try:
        if ruta.is_file():
            return None
    except OSError:
        pass
    problema = almacenamiento.problema_carpeta(ruta.parent)
    return f"No se puede guardar el dataset de sentencias: la carpeta de caché {problema}" if problema else None


def cargar_dataset(cfg: Config) -> dict[str, dict]:
    ruta = ruta_dataset(cfg)
    if not dataset_vigente(cfg):
        try:
            datos = _descargar_dataset(cfg.dataset_csv_url)
            indice = _indexar(datos.decode("utf-8-sig"))
        except (OSError, HTTPException, ValueError, csv.Error) as e:
            if not ruta.is_file():
                log.error("No se pudo descargar el dataset de sentencias (%s) y no hay copia local en %s.", e, ruta)
                raise ErrorDataset(
                    MENSAJE_SIN_DATASET if isinstance(e, (OSError, HTTPException)) else MENSAJE_DATASET_INVALIDO
                ) from e
            log.warning("No se pudo actualizar el dataset (%s); se usa la copia local %s", e, ruta)
        else:
            try:
                _guardar(datos, ruta)
            except almacenamiento.ErrorAlmacenamiento as e:
                log.warning("No se pudo guardar el dataset descargado (%s); se usa sin guardarlo y se volverá a descargar.", e)
            return indice
    try:
        return _indexar(ruta.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, csv.Error) as e:
        log.error("La copia local del dataset es ilegible (%s): %s.", e, ruta)
        raise ErrorDataset(MENSAJE_DATASET_ILEGIBLE) from e


class _ExtractorTexto(HTMLParser):
    _OMITIR = {"script", "style", "title"}
    _BLOQUES = {
        "p", "br", "div", "tr", "td", "th", "li", "ul", "ol", "table", "blockquote",
        "h1", "h2", "h3", "h4", "h5", "h6", "hr", "pre",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self._omitir = 0
        self._nota = False
        self._notas_marcadas = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._OMITIR:
            self._omitir += 1
        elif tag == "a" and any("_ftn" in (v or "") for _, v in attrs):
            self._nota = True
        elif tag in self._BLOQUES:
            self._nota = False
            self.partes.append("\n")
            if tag == "div" and not self._notas_marcadas and any(k == "id" and _ID_NOTA.fullmatch(v or "") for k, v in attrs):
                self._notas_marcadas = True
                self.partes.append(f"{MARCA_NOTAS}\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._OMITIR:
            self._omitir = max(0, self._omitir - 1)
        elif tag == "a":
            self._nota = False
        elif tag in self._BLOQUES:
            self.partes.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._omitir and not self._nota:
            self.partes.append(_ESPACIOS.sub(" ", data))


def _html_a_texto(html: str) -> str:
    p = _ExtractorTexto()
    p.feed(html)
    p.close()
    lineas = (_ESPACIOS.sub(" ", ln).strip() for ln in "".join(p.partes).split("\n"))
    return "\n".join(ln for ln in lineas if ln)


def _decodificar(crudo: bytes) -> str:
    try:
        return crudo.decode("utf-8")
    except UnicodeDecodeError:
        return crudo.decode("cp1252", errors="replace")


class Relatoria(NamedTuple):
    texto: str | None
    estado: Literal["ok", "no_publicada", "inaccesible"]
    detalle: str = ""
    extension: Literal["no_conectada", "sin_respuesta", "rechazo"] | None = None
    ajena: bool = False


def _bajar_pagina(url: str) -> tuple[bytes | None, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.read(), ""
    except urllib.error.HTTPError as e:
        detalle = f"HTTP {e.code}"
    except (OSError, HTTPException) as e:
        detalle = str(getattr(e, "reason", None) or e) or type(e).__name__
    log.warning("No se pudo descargar %s: %s", url, detalle)
    return None, detalle


def _clasificar_pagina(crudo: bytes) -> tuple[Literal["ok", "no_publicada", "inaccesible"], str]:
    if MARCA_PROVIDENCIA not in crudo[:VENTANA_MARCA] and any(m in crudo[:VENTANA_SHELL] for m in MARCAS_SHELL):
        return "no_publicada", ""
    if len(crudo) < MIN_BYTES_PAGINA:
        return "inaccesible", "la respuesta es demasiado corta para ser una providencia"
    return "ok", ""


def _sentencia_de_url(url: str) -> tuple[str, int, int, str] | None:
    partes = identificar_sentencia(Path(urlparse(url).path).stem)
    return None if partes is None else (partes[0], partes[1], partes[3], partes[2])


def _clave_de_url(url: str) -> str:
    partes = _sentencia_de_url(url)
    return clave_dataset(*partes) if partes else url


def _es_pagina_de(url: str, texto: str) -> bool:
    partes = _sentencia_de_url(url)
    return partes is None or _pagina_corresponde(normalizar_texto(texto), *partes)


def consultar_relatoria(url: str, cfg: Config) -> Relatoria:
    destino = cfg.cache_dir_path() / "relatoria" / Path(urlparse(url).path).name
    en_cache = destino.is_file()
    sentencia = _clave_de_url(url)
    if en_cache:
        crudo, error = destino.read_bytes(), ""
    else:
        with eventos.esperando(
            "verificacion",
            "lee",
            f"Consultando la relatoría de la Corte para {sentencia} (puede tardar hasta {TIMEOUT_S:g} s).",
            lambda s: f"Sigue esperando la respuesta de la relatoría para {sentencia}: {s} s de hasta {TIMEOUT_S:g}.",
            {"sentencia": sentencia, "origen": "servidor", "espera_max_s": TIMEOUT_S},
        ):
            crudo, error = _bajar_pagina(url)
    por_extension = crudo is None
    if por_extension:
        from tutela2 import extension

        if extension.conectada():
            with eventos.esperando(
                "verificacion",
                "lee",
                f"Pidiendo la relatoría de {sentencia} a la extensión de judicabot (puede tardar hasta {extension.ESPERA_S / 60:g} minutos).",
                lambda s: f"Sigue esperando a la extensión de judicabot por {sentencia}: {s} s de hasta {extension.ESPERA_S:g}.",
                {"sentencia": sentencia, "origen": "extension", "espera_max_s": extension.ESPERA_S},
            ):
                entrega = extension.pedir_pagina(url)
        else:
            entrega = extension.pedir_pagina(url)
        if entrega.estado != "ok":
            detalle = error if entrega.estado == "no_conectada" else entrega.detalle
            return Relatoria(None, "inaccesible", detalle, entrega.estado)
        crudo = entrega.cuerpo
    estado, detalle = _clasificar_pagina(crudo)
    if estado == "inaccesible" and por_extension:
        return Relatoria(None, estado, detalle, "rechazo")
    if estado != "ok":
        return Relatoria(None, estado, detalle)
    texto = _html_a_texto(_decodificar(crudo))
    if not _es_pagina_de(url, texto):
        return Relatoria(None, "inaccesible", f"la página recibida no es la providencia {sentencia}", "rechazo" if por_extension else None, ajena=True)
    if not en_cache:
        try:
            destino.parent.mkdir(parents=True, exist_ok=True)
            almacenamiento.escribir_atomico(destino, crudo)
        except OSError as e:
            log.warning("No se pudo guardar la relatoría en la caché %s: %s", destino.parent, e)
    return Relatoria(texto, "ok")


def texto_relatoria(url: str, cfg: Config) -> str | None:
    return consultar_relatoria(url, cfg).texto


class SeccionesRelatoria(NamedTuple):
    mayoria: str
    votos: str
    resto: str
    delimitada: bool = True


_FIN_MAYORIA = re.compile(
    r"^(?:de\s+conformidad\s+con\s+lo\s+dispuesto\s+en\s+[^,]{0,120},\s*)?"
    r"(?:c[oó]piese|notif[ií]quese|comun[ií]quese|publ[ií]quese|c[uú]mplase)\b.{0,200}?"
    r"(?:c[uú]mplase|gaceta|expediente|arch[ií]vese)[^.]{0,80}\.?\s*$",
    re.IGNORECASE,
)
_FIRMA_VOTO = re.compile(
    r"^(?:con\s+)?(?:salvamento|aclaraci[oó]n)\b|\bvoto\s+(?:disidente|particular|concurrente|separado)\b",
    re.IGNORECASE,
)
_FIN_FIRMAS = re.compile(r"^secretari[oa](?:\s+general)?(?:\s*\(e\))?\s*$", re.IGNORECASE)
_TITULO_VOTO = re.compile(
    r"^(?:aclaraci[oó]n|salvamento)(?:\s+(?:y|o)\s+(?:aclaraci[oó]n|salvamento))?(?:\s+parcial)?\s+de\s+voto(?:\s+parcial)?\b"
    r"(?:\s+(?:a|de)\s+la\s+(?:sentencia|providencia|decisi[oó]n)\b.*"
    r"|\s+(?:del|de\s+(?:la|las|los))\s+magistrad[oa]s?\b.*)?\s*$",
    re.IGNORECASE,
)
_COMUNICADO = re.compile(r"^comunicado\b.{0,60}$", re.IGNORECASE)
_AUTO_ANEXO = re.compile(r"^auto\s+\d+\s*/\s*\d{2,4}\s*$", re.IGNORECASE)
_ANEXO = re.compile(
    r"^(?:(?:primer|segundo|tercer|cuarto|quinto)\s+)?anexo(?:\s+(?:n[oº°.]*\s*)?\w{1,4}){0,2}\s*$", re.IGNORECASE
)
MAX_LINEA_FIN_MAYORIA = 400
MAX_LINEA_TITULO_VOTO = 160
MAX_LINEA_COMUNICADO = 80
MAX_LINEA_ANEXO = 30
VENTANA_FIRMAS = 40


def _inicia_votos(linea: str) -> bool:
    return (len(linea) < MAX_LINEA_TITULO_VOTO and _TITULO_VOTO.match(linea) is not None) or (
        len(linea) < MAX_LINEA_COMUNICADO and _COMUNICADO.match(linea) is not None
    )


def _hay_firma_de_voto(lineas: list[str]) -> bool:
    return any(len(ln) < MAX_LINEA_TITULO_VOTO and _FIRMA_VOTO.search(ln) is not None for ln in lineas)


def _termina_votos(linea: str) -> bool:
    return _AUTO_ANEXO.match(linea) is not None or (
        len(linea) < MAX_LINEA_ANEXO and _ANEXO.match(linea) is not None
    )


@lru_cache(maxsize=8)
def separar_secciones(texto: str) -> SeccionesRelatoria:
    lineas = texto.split("\n")
    marca = next((k for k, ln in enumerate(lineas) if ln == MARCA_NOTAS), None)
    cuerpo = lineas if marca is None else lineas[:marca]
    notas = [] if marca is None else lineas[marca + 1 :]
    fin = next((k for k, ln in enumerate(cuerpo) if len(ln) < MAX_LINEA_FIN_MAYORIA and _FIN_MAYORIA.match(ln)), None)
    inicio = None
    base = fin
    if fin is not None:
        firmas = range(fin, min(len(cuerpo), fin + VENTANA_FIRMAS))
        base = next((k for k in firmas if _FIN_FIRMAS.match(cuerpo[k])), fin)
        inicio = next((k for k in range(base + 1, len(cuerpo)) if _inicia_votos(cuerpo[k])), None)
    if inicio is None:
        delimitada = fin is not None and not _hay_firma_de_voto(cuerpo[fin + 1 :])
        return SeccionesRelatoria("\n".join([*cuerpo, *notas]), "", "", delimitada)
    delimitada = not (base > fin and _hay_firma_de_voto(cuerpo[base + 1 : inicio]))
    final = next((k for k in range(inicio + 1, len(cuerpo)) if _termina_votos(cuerpo[k])), len(cuerpo))
    return SeccionesRelatoria(
        "\n".join(cuerpo[:inicio]), "\n".join(cuerpo[inicio:final]), "\n".join([*cuerpo[final:], *notas]), delimitada
    )


def _quitar(rx: re.Pattern, s: str) -> str:
    while True:
        s, n = rx.subn(" ", s)
        if not n:
            return s


def normalizar_texto(s: str, incisos: bool = True) -> str:
    s = _INVISIBLES.sub("", s)
    if incisos:
        s = _quitar(_CORCHETES, _quitar(_PARENTESIS, s))
    s = unicodedata.normalize("NFKD", s.replace("…", " ").lower()).replace("ñ", "ñ")
    return _NO_ALFANUM.sub(" ", _MARCAS.sub("", s)).strip()


_ENFASIS = (
    r"(?:subrayad[oa]s?|subrayas?|negrill[oa]s?|negrit[oa]s?|resaltad[oa]s?|resalta|destacad[oa]s?|destaca"
    r"|[eé]nfasis|cursivas?)"
)
_AUTOR_ENFASIS = (
    r"(?:(?:de|del|por)\s+)?(?:(?:el|la)\s+)?(?:despacho|juzgado|sala|suscrit[oa]|tribunal|ponente)"
)
_COLA_ENFASIS = (
    r"(?:(?:por\s+)?fuera\s+(?:de|del)\s+(?:el\s+)?texto(?:\s+original)?|a[ñn]adid[oa]s?|agregad[oa]s?"
    r"|propi[oa]s?|nuestr[oa]s?|intencional(?:es)?|del\s+texto\s+original|en\s+el\s+original"
    rf"|{_AUTOR_ENFASIS})"
)
_REF_SENTENCIA = rf"(?:sentencias?\s+)?{RE_SENTENCIA.pattern}"
_NOMBRE_PONENTE = r"[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+"
_PONENTE = (
    r"(?:M\.?\s?P\.?|magistrad[oa]s?\s+ponentes?)\s*:?\s*(?:Dra?\.?\s+)?"
    rf"(?-i:{_NOMBRE_PONENTE}(?:\s+(?:(?:de|del|la|los|las|y|e)\s+)*{_NOMBRE_PONENTE}){{0,8}})"
)
_OMISION = r"[(\[]\s*(?:\.{3}|…|\.\s\.\s\.)\s*[)\]]"
_NOTA_SENTENCIA = (
    r"[(\[]\s*(?:(?:cfr|ver)\.?\s*:?\s*)?(?:corte\s+constitucional\s*,?\s*)?"
    rf"{_REF_SENTENCIA}(?:\s*(?:,|;|y|e)\s*{_REF_SENTENCIA})*"
    rf"(?:\s*[,;.]\s*{_PONENTE}|\s+{_PONENTE})?\s*[)\]]"
)
_MARCAS_CITANTE = re.compile(
    rf"{_OMISION}"
    r"|[(\[]\s*sic\s*[)\]]"
    r"|[(\[]\s*citas?\s+internas?\s+omitid[oa]s?\s*[)\]]"
    rf"|[(\[]\s*(?:se\s+)?{_ENFASIS}(?:\s*(?:,|y|e)\s*{_ENFASIS})*(?:\s+{_COLA_ENFASIS})?\s*[)\]]"
    r"|\[\s*\d{1,3}\s*\]"
    rf"|{_NOTA_SENTENCIA}",
    re.IGNORECASE,
)
_NOTA_SENTENCIA_RX = re.compile(_NOTA_SENTENCIA, re.IGNORECASE)
_MARCA_NOTA_AL_PIE = re.compile(r"\[\s*\d{1,3}\s*\]")
_OMISION_RX = re.compile(rf"{_OMISION}|…|\.{{3}}")
_CORTE = "\ue000"
_EDICION_LETRA = re.compile(r"\[\s*([^\W\d_])\s*\]")
_CIERRE = {"(": ")", "[": "]"}


def _limpiar_marcas(s: str) -> str:
    return _quitar_marcas(_EDICION_LETRA.sub(r"\1", _INVISIBLES.sub("", s)))


def _limpiar_cita(s: str) -> str:
    return _limpiar_marcas(_OMISION_RX.sub(f" {_CORTE} ", _INVISIBLES.sub("", s)))


def _quitar_marcas(s: str) -> str:
    while True:
        s, n = _MARCAS_CITANTE.subn(" ", s)
        if not n:
            return s


@lru_cache(maxsize=8)
def _ngramas_fuente(texto: str, n: int, incisos: bool) -> frozenset[tuple[str, ...]]:
    grams: set[tuple[str, ...]] = set()
    for base in (_limpiar_marcas(texto), texto):
        t = normalizar_texto(base, incisos).split()
        grams.update(zip(*(t[i:] for i in range(n))))
    return frozenset(grams)


def _cobertura_modo(cita: list[str], texto: str, n: int, incisos: bool) -> float:
    n = min(n, len(cita))
    grams = list(zip(*(cita[i:] for i in range(n))))
    fuente = _ngramas_fuente(texto, n, incisos)
    return sum(g in fuente for g in grams) / len(grams)


def _pares(s: str) -> list[tuple[int, int]]:
    pila: list[tuple[str, int]] = []
    cerrados: list[tuple[int, int]] = []
    for i, c in enumerate(s):
        if c in _CIERRE:
            pila.append((c, i))
        elif c in ")]" and pila and _CIERRE[pila[-1][0]] == c:
            cerrados.append((pila.pop()[1], i + 1))
    return cerrados


def _grupos(s: str) -> list[tuple[int, int]]:
    cerrados = _pares(s)
    externos: list[tuple[int, int]] = []
    fin = -1
    for a, b in sorted(cerrados):
        if a >= fin:
            externos.append((a, b))
            fin = b
    return externos


def _analizar_cita(
    cita: str,
) -> tuple[list[str], list[str], list[tuple[int, int, str]], list[int]]:
    literal: list[str] = []
    plano: list[str] = []
    grupos: list[tuple[int, int, str]] = []
    cortes: list[int] = []
    pos = 0
    for a, b in [*_grupos(cita), (len(cita), len(cita))]:
        for k, trozo in enumerate(cita[pos:a].split(_CORTE)):
            if k:
                cortes.append(len(literal))
            t = normalizar_texto(trozo, False).split()
            literal += t
            plano += t
        g = normalizar_texto(cita[a:b], False).split()
        if g:
            grupos.append((len(literal), len(literal) + len(g), _ESPACIOS.sub(" ", cita[a:b]).strip()))
            literal += g
        pos = b
    return literal, plano, grupos, cortes


CONTEXTO_GRUPO = 4
MAX_CHARS_INCISO_FUENTE = 300


class _IndiceFuente:
    def __init__(self, texto: str) -> None:
        pares = [(a, b) for a, b in _pares(texto) if b - a <= MAX_CHARS_INCISO_FUENTE]
        cortes = sorted({x for par in pares for x in par})
        self.tokens: list[str] = []
        en: dict[int, int] = {}
        pos = 0
        for c in [*cortes, len(texto)]:
            self.tokens += normalizar_texto(texto[pos:c], False).split()
            en[c] = len(self.tokens)
            pos = c
        self.por_inicio: dict[int, int] = {}
        self.por_fin: dict[int, int] = {}
        for a, b in pares:
            i, j = en[a], en[b]
            if j > i:
                self.por_inicio[i] = max(j, self.por_inicio.get(i, j))
                self.por_fin[j] = min(i, self.por_fin.get(j, i))
        self.posiciones: dict[str, list[int]] = {}
        for k, t in enumerate(self.tokens):
            self.posiciones.setdefault(t, []).append(k)


@lru_cache(maxsize=8)
def _indices_fuente(texto: str) -> tuple[_IndiceFuente, ...]:
    return (_IndiceFuente(_limpiar_marcas(texto)), _IndiceFuente(texto))


def _contexto_coincide(ctx: list[str], idx: _IndiceFuente, pos: int, paso: int, saltos: int | None = None) -> bool:
    if not ctx:
        return True
    if saltos is None:
        saltos = len(ctx)
    tokens = idx.tokens
    k = pos if paso > 0 else pos - 1
    if 0 <= k < len(tokens) and tokens[k] == ctx[0]:
        if _contexto_coincide(ctx[1:], idx, pos + paso, paso, saltos):
            return True
    if saltos <= 0:
        return False
    if paso > 0:
        destino = idx.por_inicio.get(pos)
    else:
        destino = idx.por_fin.get(pos)
    return destino is not None and _contexto_coincide(ctx, idx, destino, paso, saltos - 1)


def _grupo_en_indice(g: list[str], izq: list[str], der: list[str], idx: _IndiceFuente) -> bool:
    for p in idx.posiciones.get(g[0], ()):
        q = p + len(g)
        if idx.tokens[p:q] != g:
            continue
        if _contexto_coincide(izq[::-1], idx, p, -1) and _contexto_coincide(der, idx, q, 1):
            return True
    return False


def _grupo_en_fuente(
    literal: list[str], grupo: tuple[int, int, str], cortes: list[int], texto: str
) -> bool:
    i, j, _ = grupo
    desde = max([0, i - CONTEXTO_GRUPO, *(c for c in cortes if c <= i)])
    hasta = min([len(literal), j + CONTEXTO_GRUPO, *(c for c in cortes if c >= j)])
    izqs = {False: literal[max(0, i - CONTEXTO_GRUPO) : i], True: literal[desde:i]}
    ders = {False: literal[j : j + CONTEXTO_GRUPO], True: literal[j:hasta]}
    vistos = set()
    for ti in (False, True):
        for td in (False, True):
            izq, der = izqs[ti], ders[td]
            clave = (tuple(izq), tuple(der))
            if clave in vistos or (not izq and not der):
                continue
            vistos.add(clave)
            recortado = (ti and izq != izqs[False]) or (td and der != ders[False])
            if recortado and len(izq) + len(der) < CONTEXTO_GRUPO:
                continue
            if any(_grupo_en_indice(literal[i:j], izq, der, idx) for idx in _indices_fuente(texto)):
                return True
    return False


def _grupo_fallido(cita: str, texto: str) -> str | None:
    literal, _, grupos, cortes = _analizar_cita(_limpiar_cita(cita))
    for g in grupos:
        if not _grupo_en_fuente(literal, g, cortes, texto):
            return g[2]
    return None


@lru_cache(maxsize=8)
def _fuente_plana(texto: str) -> str:
    return f" {normalizar_texto(texto, False)} "


def notas_ausentes(cita: str, texto: str, propia: str | None = None) -> list[str]:
    fuente = _fuente_plana(texto)
    ausentes: list[str] = []
    for m in _NOTA_SENTENCIA_RX.finditer(_MARCA_NOTA_AL_PIE.sub("", _INVISIBLES.sub("", cita))):
        nota = _ESPACIOS.sub(" ", m.group()).strip()
        if propia and sentencias_en_texto(nota) == {propia}:
            continue
        if f" {normalizar_texto(nota, False)} " not in fuente and nota not in ausentes:
            ausentes.append(nota)
    return ausentes


def motivo_parentesis(cita: str, texto: str) -> str | None:
    g = _grupo_fallido(cita, texto)
    if g is None:
        return None
    return f"El paréntesis «{g}» no aparece en ese punto de la fuente."


POLARIDAD = frozenset(
    "no nunca jamas tampoco ni sin solo solamente unicamente salvo excepto siempre nada nadie "
    "todo toda todos todas ningun ninguna ninguno ningunos ningunas".split()
)
TOPE_AGREGADOS = 0.79
MARGEN_VENTANA = 3
HOLGURA_DIAGONAL = 150
ANCHO_BIN = 16
MAX_POS_ANCLA = 400
MAX_VENTANAS = 8


class _Linea:
    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.posiciones: dict[str, list[int]] = {}
        for k, t in enumerate(tokens):
            self.posiciones.setdefault(t, []).append(k)


@lru_cache(maxsize=16)
def _linea_fuente(texto: str, incisos: bool, limpia: bool) -> _Linea:
    base = _limpiar_marcas(texto) if limpia else texto
    return _Linea(normalizar_texto(base, incisos).split())


def _a_una_edicion(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    corto, largo = sorted((a, b), key=len)
    return any(largo[:k] + largo[k + 1 :] == corto for k in range(len(largo)))


PREFIJOS_NEGACION = ("i", "in", "il", "im", "ir", "des", "no")
MAX_HUECO_POLARIDAD = 10
MAX_HUECO_CON_DIGITOS = 6
ENCABEZADO = frozenset("pagina exp expediente folio sentencia decreto ley".split())
CONECTORES_NUMERO = frozenset("de del y e".split())


def _tiene_digito(t: str) -> bool:
    return any(c.isdigit() for c in t)


def _abreviaturas(tokens: list[str]) -> set[int]:
    n = len(tokens)
    res: set[int] = set()
    for k, t in enumerate(tokens):
        if t != "no":
            continue
        j = k + 1
        if j < n and len(tokens[j]) == 1 and tokens[j].isalpha() and j + 1 < n and _tiene_digito(tokens[j + 1]):
            j += 1
        if j < n and _tiene_digito(tokens[j]):
            despues = tokens[j + 1] if j + 1 < n else None
            if despues is None or despues in CONECTORES_NUMERO or _tiene_digito(despues):
                res.add(k)
    return res


def _polares(tokens: list[str]) -> list[str]:
    abrev = _abreviaturas(tokens)
    return [t for k, t in enumerate(tokens) if t in POLARIDAD and k not in abrev]


def _difieren_en_prefijo_negativo(a: str, b: str) -> bool:
    corto, largo = sorted((a, b), key=len)
    return any(largo == p + corto for p in PREFIJOS_NEGACION)


def _casi_igual(t: str, s: str) -> bool:
    if t == s:
        return True
    if _difieren_en_prefijo_negativo(t, s):
        return False
    if (t.isdigit() and s in (t + "o", t + "a")) or (s.isdigit() and t in (s + "o", s + "a")):
        return True
    if len(t) < 4 or len(s) < 4 or t in POLARIDAD or s in POLARIDAD:
        return False
    return _a_una_edicion(t, s)


def _sin_explicar(cita: list[str], fuente: list[str]) -> list[str]:
    if "".join(cita) == "".join(fuente):
        return []
    return [t for t in cita if not any(_casi_igual(t, s) for s in fuente)]


def _ventanas(seg: list[str], linea: _Linea) -> list[tuple[int, int]]:
    diagonales: list[int] = []
    votos: Counter[int] = Counter()
    peso: Counter[int] = Counter()
    for i, t in enumerate(seg):
        pos = linea.posiciones.get(t, ())
        if len(pos) > MAX_POS_ANCLA:
            continue
        for p in pos:
            diagonales.append(p - i)
            votos[(p - i) // ANCHO_BIN] += 1
            peso[(p - i) // ANCHO_BIN] += 1 / len(pos)
    ventanas: list[tuple[int, int]] = []
    elegidos: list[int] = []
    for b in sorted(votos, key=lambda b: (-peso[b], b)):
        if votos[b] < 2 or len(ventanas) == MAX_VENTANAS:
            break
        if any(abs(b - e) <= 1 for e in elegidos):
            continue
        elegidos.append(b)
        centro = b * ANCHO_BIN + ANCHO_BIN // 2
        cerca = [d for d in diagonales if abs(d - centro) <= HOLGURA_DIAGONAL]
        lo = max(0, min(cerca) - MARGEN_VENTANA)
        hi = min(len(linea.tokens), max(cerca) + len(seg) + MARGEN_VENTANA)
        ventanas.append((lo, hi))
    return ventanas


def _hueco_omitido(ops: list, k: int, fuente: list[str]) -> bool:
    j1, j2 = ops[k][3:]
    if j2 - j1 <= 2:
        return True
    hueco = fuente[j1:j2]
    cabecera = any(t in ENCABEZADO for t in hueco)
    if any(_tiene_digito(t) for t in hueco):
        if cabecera or j2 - j1 > MAX_HUECO_CON_DIGITOS or not _polares(hueco):
            return False
    elif j2 - j1 > MAX_HUECO_CON_DIGITOS and (cabecera or not _polares(hueco)):
        return False
    return j2 - j1 <= MAX_HUECO_POLARIDAD and ops[k - 1][0] == "equal" and ops[k + 1][0] == "equal"


def _corridas_segmento(seg: list[str], fuente: list[str]) -> tuple[list[list[str]], list[str]]:
    corridas: list[list[str]] = []
    omitidas: list[str] = []
    ops = SequenceMatcher(None, seg, fuente, autojunk=False).get_opcodes()
    abrev_seg = _abreviaturas(seg)
    abrev_fuente = _abreviaturas(fuente)
    iguales = [k for k, op in enumerate(ops) if op[0] == "equal"]
    interior = range(iguales[0] + 1, iguales[-1]) if iguales else ()
    for k, (tag, i1, i2, j1, j2) in enumerate(ops):
        propia = [seg[i] for i in range(i1, i2) if i not in abrev_seg]
        if tag == "delete":
            if propia:
                corridas.append(propia)
        elif tag == "replace":
            extra = _sin_explicar(propia, fuente[j1:j2])
            if extra:
                corridas.append(extra)
        if tag in ("insert", "replace") and k in interior and _hueco_omitido(ops, k, fuente):
            propios = set(seg[i1:i2])
            omitidas += [
                fuente[j] for j in range(j1, j2) if fuente[j] in POLARIDAD and j not in abrev_fuente and fuente[j] not in propios
            ]
    return corridas, omitidas


Agregados = tuple[list[list[str]], list[str]]


def _clave_agregados(res: Agregados) -> tuple[int, int]:
    corridas, omitidas = res
    return (
        sum(map(len, corridas)) + len(omitidas),
        sum(t in POLARIDAD for c in corridas for t in c) + len(omitidas),
    )


def _agregados_en_linea(cita: list[str], cortes: list[int], linea: _Linea) -> Agregados:
    corridas: list[list[str]] = []
    omitidas: list[str] = []
    ini = 0
    for fin in [*sorted(cortes), len(cita)]:
        seg, ini = cita[ini:fin], max(ini, fin)
        if len(seg) < 2:
            continue
        mejor: Agregados | None = None
        for lo, hi in _ventanas(seg, linea):
            opcion = _corridas_segmento(seg, linea.tokens[lo:hi])
            if mejor is None or _clave_agregados(opcion) < _clave_agregados(mejor):
                mejor = opcion
            if not any(mejor):
                break
        if mejor:
            corridas += mejor[0]
            omitidas += mejor[1]
    return corridas, omitidas


def _corridas_agregadas(
    literal: list[str], plano: list[str], grupos: list[tuple[int, int, str]], cortes: list[int], texto: str
) -> Agregados:
    cortes_plano = [c - sum(j - i for i, j, _ in grupos if j <= c) for c in cortes]
    intentos = (
        (literal, cortes, False, True),
        (literal, cortes, False, False),
        (plano, cortes_plano, True, True),
        (plano, cortes_plano, True, False),
    )
    mejor: tuple[tuple[int, int], Agregados] | None = None
    for tokens, cs, incisos, limpia in intentos:
        res = _agregados_en_linea(tokens, cs, _linea_fuente(texto, incisos, limpia))
        if not any(res):
            return [], []
        clave = _clave_agregados(res)
        if mejor is None or clave < mejor[0]:
            mejor = (clave, res)
    return mejor[1]


def _tiene_polaridad(res: Agregados) -> bool:
    corridas, omitidas = res
    return bool(omitidas) or any(t in POLARIDAD for c in corridas for t in c)


def _frase_de_agregados(res: Agregados) -> str | None:
    corridas, omitidas = res
    motivos = []
    if corridas:
        palabras = ", ".join(f"«{' '.join(c)}»" for c in corridas)
        motivos.append(f"La cita agrega {palabras}, que no está en la fuente.")
    if omitidas:
        palabras = ", ".join(f"«{t}»" for t in dict.fromkeys(omitidas))
        motivos.append(f"La cita omite {palabras}, que sí está en la fuente.")
    return " ".join(motivos) or None


def motivo_agregados(cita: str, texto: str) -> str | None:
    literal, plano, grupos, cortes = _analizar_cita(_limpiar_cita(cita))
    if not literal or _grupo_fallido(cita, texto) is not None:
        return None
    return _frase_de_agregados(_corridas_agregadas(literal, plano, grupos, cortes, texto))


def _puntaje_ngramas(literal: list[str], plano: list[str], texto: str, n: int) -> float:
    puntajes = [_cobertura_modo(literal, texto, n, False)]
    if plano:
        puntajes.append(_cobertura_modo(plano, texto, n, True))
    return max(puntajes)


def puntaje_ngramas(cita: str, texto: str, n: int = 6) -> float:
    literal, plano, _, _ = _analizar_cita(_limpiar_cita(cita))
    return _puntaje_ngramas(literal, plano, texto, n) if literal else 0.0


class MedidaCobertura(NamedTuple):
    valor: float
    ngramas: float
    causa: Literal["parentesis", "polaridad"] | None = None
    detalle: str | None = None


def medir_cobertura(cita: str, texto: str, n: int = 6) -> MedidaCobertura | None:
    """`valor` es la cobertura que decide el estado: 0.0 cuando la cita pierde un paréntesis de la fuente o invierte la
    polaridad (`causa` y `detalle` dicen cuál). `ngramas` es la parte de la cita que coincide literalmente con la fuente
    en todo caso."""
    literal, plano, grupos, cortes = _analizar_cita(_limpiar_cita(cita))
    if not literal:
        return None
    ngramas = _puntaje_ngramas(literal, plano, texto, n)
    grupo = _grupo_fallido(cita, texto)
    if grupo is not None:
        return MedidaCobertura(0.0, ngramas, "parentesis", f"El paréntesis «{grupo}» no aparece en ese punto de la fuente.")
    if ngramas == 0.0:
        return MedidaCobertura(0.0, 0.0)
    res = _corridas_agregadas(literal, plano, grupos, cortes, texto)
    if _tiene_polaridad(res):
        return MedidaCobertura(0.0, ngramas, "polaridad", _frase_de_agregados(res))
    return MedidaCobertura(min(ngramas, TOPE_AGREGADOS) if res[0] else ngramas, ngramas)


def cobertura(cita: str, texto: str, n: int = 6) -> float | None:
    medida = medir_cobertura(cita, texto, n)
    return None if medida is None else medida.valor


def contar_palabras(cita: str) -> int:
    return len(_analizar_cita(_limpiar_cita(cita))[0])


def _tramos(literal: list[str], cortes: list[int]) -> list[list[str]]:
    return [literal[a:b] for a, b in zip([0, *cortes], [*cortes, len(literal)])]


def _tramo_mas_corto(cita: str) -> int | None:
    literal, _, _, cortes = _analizar_cita(_limpiar_cita(cita))
    largos = [len(t) for t in _tramos(literal, cortes) if t]
    return min(largos) if len(largos) > 1 else None


class NormaCitable(NamedTuple):
    norma: str
    articulo: str
    texto: str
    ngramas: frozenset[tuple[str, ...]]


def _ngramas(tokens: list[str], n: int) -> list[tuple[str, ...]]:
    return list(zip(*(tokens[i:] for i in range(n))))


@lru_cache(maxsize=1)
def normas_citables() -> tuple[NormaCitable, ...]:
    try:
        datos = json.loads(RUTA_NORMAS.read_text(encoding="utf-8"))
        return tuple(
            NormaCitable(
                e["norma"],
                e["articulo"],
                e["texto"],
                frozenset(_ngramas(normalizar_texto(e["texto"], False).split(), NGRAMA_NORMA)),
            )
            for e in datos
        )
    except (OSError, ValueError, TypeError, KeyError) as e:
        log.warning("No se pudo cargar el corpus de normas citables %s: %s", RUTA_NORMAS, e)
        return ()


def norma_transcrita(cita: str, umbral: float) -> tuple[str, str] | None:
    literal, _, _, cortes = _analizar_cita(_limpiar_cita(cita))
    grams = [g for tramo in _tramos(literal, cortes) for g in _ngramas(tramo, NGRAMA_NORMA)]
    if not grams:
        return None
    mejor: tuple[float, NormaCitable] | None = None
    for norma in normas_citables():
        puntaje = sum(g in norma.ngramas for g in grams) / len(grams)
        if mejor is None or puntaje > mejor[0]:
            mejor = (puntaje, norma)
    if mejor is None or mejor[0] < umbral:
        return None
    return mejor[1].norma, mejor[1].articulo


_CIERRES = "\"”»')]"
_APERTURAS = "\"“«'([¿¡"
_ABREVIATURAS = frozenset(
    "art arts no nos núm num sent dr dra cfr ver pág págs pag inc ss vs sr sra ed vol ibíd ibid op cit ord par parág cap fol fls".split()
)


class _FuenteCercana(NamedTuple):
    palabras: tuple[str, ...]
    tokens: tuple[str, ...]
    palabra_de_token: tuple[int, ...]
    oraciones: tuple[tuple[int, int, int], ...]


def _termina_oracion(palabra: str, siguiente: str) -> bool:
    nucleo = palabra.rstrip(_CIERRES)
    if not nucleo or nucleo[-1] not in ".?!":
        return False
    if nucleo[-1] == ".":
        raiz = nucleo.rstrip(".")
        interior = "." in raiz and not raiz.replace(".", "").isdigit()
        if len(raiz) <= 1 or interior or raiz.lower() in _ABREVIATURAS or (raiz.isdigit() and len(raiz) <= 2):
            return False
    inicial = siguiente.lstrip(_APERTURAS)[:1]
    return inicial.isupper() or inicial.isdigit()


@lru_cache(maxsize=8)
def _fuente_cercana(texto: str) -> _FuenteCercana:
    palabras: list[str] = []
    tokens: list[str] = []
    palabra_de_token: list[int] = []
    oraciones: list[tuple[int, int, int]] = []
    for n, linea in enumerate(texto.split("\n")):
        ws = linea.split()
        desde = len(palabras)
        for k, w in enumerate(ws):
            palabras.append(w)
            ts = normalizar_texto(w, False).split()
            tokens += ts
            palabra_de_token += [len(palabras) - 1] * len(ts)
            if k + 1 == len(ws) or _termina_oracion(w, ws[k + 1]):
                oraciones.append((desde, len(palabras), n))
                desde = len(palabras)
    return _FuenteCercana(tuple(palabras), tuple(tokens), tuple(palabra_de_token), tuple(oraciones))


def _ventana_mas_parecida(literal: list[str], tokens: tuple[str, ...]) -> tuple[float, list[int]]:
    grams = _ngramas(literal, NGRAMA_CERCANO)
    ids = {g: i for i, g in enumerate(dict.fromkeys(grams))}
    coincide = [ids.get(g, -1) for g in _ngramas(list(tokens), NGRAMA_CERCANO)]
    ancho = len(grams)
    presentes: Counter[int] = Counter()
    mejor, pos = 0, 0
    for k, x in enumerate(coincide):
        if x >= 0:
            presentes[x] += 1
        saliente = coincide[k - ancho] if k >= ancho else -1
        if saliente >= 0:
            presentes[saliente] -= 1
            if not presentes[saliente]:
                del presentes[saliente]
        if len(presentes) > mejor:
            mejor, pos = len(presentes), max(0, k - ancho + 1)
    cubiertos = sorted(
        {t for k in range(pos, min(pos + ancho, len(coincide))) if coincide[k] >= 0 for t in range(k, k + NGRAMA_CERCANO)}
    )
    return mejor / len(ids), cubiertos


def _vecina(oraciones: tuple[tuple[int, int, int], ...], a: int, b: int) -> tuple[int, int] | None:
    sig = b + 1 if b + 1 < len(oraciones) else None
    ant = a - 1 if a > 0 else None
    if sig is not None and oraciones[sig][2] == oraciones[b][2]:
        return a, sig
    if ant is not None and oraciones[ant][2] == oraciones[a][2]:
        return ant, b
    if sig is not None:
        return a, sig
    if ant is not None:
        return ant, b
    return None


def pasaje_mas_cercano(cita: str, texto: str, min_palabras: int = 0) -> str | None:
    literal = _analizar_cita(_limpiar_cita(cita))[0]
    fuente = _fuente_cercana(texto)
    if len(literal) < NGRAMA_CERCANO or len(fuente.tokens) < NGRAMA_CERCANO:
        return None
    parecido, cubiertos = _ventana_mas_parecida(literal, fuente.tokens)
    if parecido < UMBRAL_PASAJE_CERCANO:
        return None
    oraciones = fuente.oraciones
    inicios = [o[0] for o in oraciones]
    cubiertas = Counter(bisect_right(inicios, fuente.palabra_de_token[t]) - 1 for t in cubiertos)
    a, b = min(cubiertas), max(cubiertas)
    while a < b and cubiertas[a] < MIN_TOKENS_ORACION_CERCANA:
        a += 1
    while b > a and cubiertas[b] < MIN_TOKENS_ORACION_CERCANA:
        b -= 1

    def pasaje(a: int, b: int) -> str:
        return " ".join(fuente.palabras[oraciones[a][0] : oraciones[b][1]])

    while a < b and contar_palabras(pasaje(a, b)) > MAX_PALABRAS_PASAJE:
        if cubiertas[a] < cubiertas[b]:
            a += 1
        else:
            b -= 1
    while contar_palabras(pasaje(a, b)) < min_palabras:
        vecina = _vecina(oraciones, a, b)
        if vecina is None:
            return None
        a, b = vecina
    final = pasaje(a, b)
    return final if contar_palabras(final) <= 2 * MAX_PALABRAS_PASAJE else None


_VACIAS = frozenset(
    "a al algo algun alguna algunas alguno algunos ante antes aquel aquella aquellas aquellos asi aun aunque bajo cada como con contra "
    "cual cuales cuando cuyo de del desde donde dos el ella ellas ello ellos en entre era eran es esa esas ese eso esos esta estan estas "
    "este esto estos fue fueron ha han hasta hay la las le les lo los mas mientras muy ni no nos nuestro otra otras otro otros para pero "
    "poco por porque que quien quienes se sea sean segun ser si sido sin sobre sus su tal tambien tanto tras un una unas uno unos ya".split()
)


def _terminos(texto: str) -> frozenset[str]:
    """Raíces (las primeras ``LARGO_RAIZ`` letras) de las palabras con contenido: «razonable» y «razonabilidad» coinciden."""
    return frozenset(t[:LARGO_RAIZ] for t in normalizar_texto(texto, False).split() if len(t) >= 4 and t not in _VACIAS and not t.isdigit())


class _IndiceTerminos(NamedTuple):
    terminos: tuple[frozenset[str], ...]
    peso: dict[str, float]


@lru_cache(maxsize=8)
def _indice_de_terminos(texto: str) -> _IndiceTerminos:
    fuente = _fuente_cercana(texto)
    por_oracion = tuple(_terminos(" ".join(fuente.palabras[a:b])) for a, b, _ in fuente.oraciones)
    n = len(por_oracion)
    df = Counter(t for ts in por_oracion for t in ts)
    return _IndiceTerminos(por_oracion, {t: math.log(1 + n / (1 + c)) for t, c in df.items()})


class PasajeCandidato(NamedTuple):
    texto: str
    relevancia: float


def _pesos_de_consulta(indice: _IndiceTerminos, consulta_t: frozenset[str]) -> tuple[dict[str, float], float]:
    ausente = math.log(1 + len(indice.terminos))
    pesos = {t: indice.peso.get(t, ausente) for t in consulta_t}
    return pesos, sum(pesos.values())


def relevancia_del_pasaje(texto: str, pasaje: str, consulta: str) -> float:
    """La misma cercanía léxica que ``pasajes_candidatos`` calcula por ventana, para un pasaje que ya se tiene: la parte del peso de los
    términos de la consulta que aparece en él, con el peso de cada término tomado de ``texto`` (la mayoría de la sentencia)."""
    consulta_t = _terminos(consulta)
    pesos, total = _pesos_de_consulta(_indice_de_terminos(texto), consulta_t)
    if total <= 0:
        return 0.0
    presentes = _terminos(pasaje)
    return round(sum(pesos[t] for t in consulta_t if t in presentes) / total, 4)


def _gramas_de_copia(texto: str) -> frozenset[tuple[str, ...]]:
    return frozenset(_ngramas(normalizar_texto(texto, False).split(), NGRAMA_COPIA))


def coincide_con_pasaje(texto: str, pasaje: str) -> bool:
    """Si ``texto`` es ``pasaje`` o casi (uno contenido en el otro, módulo espacios, puntuación y mayúsculas, con un solape de 4-gramas de
    al menos ``SOLAPE_COPIA`` sobre el más corto)."""
    a, b = _gramas_de_copia(texto), _gramas_de_copia(pasaje)
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= SOLAPE_COPIA


def pasajes_candidatos(
    texto: str, consulta: str, min_palabras: int, excluidos: Iterable[str] = (), maximo: int = MAX_CANDIDATOS
) -> list[PasajeCandidato]:
    """Los pasajes literales de ``texto`` más cercanos a ``consulta``, de mejor a peor.

    Cada candidato es una ventana de una a tres oraciones seguidas del mismo párrafo, con las palabras exigidas. La relevancia es la
    parte del peso de los términos de la consulta que aparece en el pasaje; cada término pesa más cuanto más raro es en esa
    sentencia, así que «tutela» o «derecho» casi no cuentan. Es una medida léxica: dice si el pasaje trata lo mismo, no si lo respalda."""
    indice = _indice_de_terminos(texto)
    fuente = _fuente_cercana(texto)
    oraciones = fuente.oraciones
    consulta_t = _terminos(consulta)
    pesos, total = _pesos_de_consulta(indice, consulta_t)
    if total <= 0:
        return []
    ventanas: list[tuple[float, float, int, int]] = []
    for i, (inicio, _, linea) in enumerate(oraciones):
        presentes: set[str] = set()
        for j in range(i, min(i + 3, len(oraciones))):
            if oraciones[j][2] != linea:
                break
            presentes |= indice.terminos[j]
            palabras = oraciones[j][1] - inicio
            if palabras > 2 * MAX_PALABRAS_PASAJE:
                break
            relevancia = sum(pesos[t] for t in consulta_t if t in presentes) / total
            if relevancia > 0 and palabras >= min_palabras:
                ventanas.append((relevancia - 0.0003 * palabras, relevancia, i, j))
    previos = [f" {normalizar_texto(e)} " for e in excluidos]
    candidatos: list[PasajeCandidato] = []
    normas: list[str] = []
    for _, relevancia, i, j in sorted(ventanas, reverse=True):
        if len(candidatos) >= maximo:
            break
        pasaje = " ".join(fuente.palabras[oraciones[i][0] : oraciones[j][1]])
        if not min_palabras <= contar_palabras(pasaje) <= MAX_PALABRAS_PASAJE:
            continue
        norm = f" {normalizar_texto(pasaje)} "
        if any(o in norm or norm in o for o in (*previos, *normas)):
            continue
        normas.append(norm)
        candidatos.append(PasajeCandidato(pasaje, round(relevancia, 4)))
    return sorted(candidatos, key=lambda c: -c.relevancia)


def regla_de_citas(cfg: Config) -> str:
    minimo = f", con un mínimo de {cuenta(cfg.min_palabras_cita, 'palabra')}" if cfg.min_palabras_cita > 0 else ""
    return (
        f"{PREFIJO_REGLA} cada cita es un pasaje literal y exacto de la ratio decidendi de la mayoría "
        f"de la sentencia{minimo} (una a tres frases completas); no se admite texto de la Constitución ni del "
        "Decreto 2591 de 1991, ni pasajes de salvamentos o aclaraciones de voto. No acorte una cita para que "
        "pase la verificación: reemplácela por otro pasaje que cumpla la regla, o déjela con `texto_citado` vacío y la `regla` "
        "que respalda para que el sistema tome el pasaje de la sentencia."
    )


def _pagina_corresponde(texto_norm: str, tipo: str, numero: int, anio: int, sufijo: str = "") -> bool:
    patron = rf"\b{tipo.lower()}\s*0*{numero}{sufijo.lower()}\s+(?:de\s+)?(?:{anio}|{anio % 100:02d})\b"
    return re.search(patron, texto_norm[:VENTANA_ID]) is not None


_SIN_DATO_DEL_DATASET = frozenset({"", "s.d.", "s.d", "sd", "n/a", "na", "no aplica", "sin dato", "-", "--"})


def radicado_del_dataset(fila: dict) -> str | None:
    """El radicado (expediente) de la sentencia tal como lo registra el dataset oficial, p. ej. «T-7493956»; ninguno si el dataset
    no lo trae o dice «s.d.». Nunca se deduce de otra fuente: una cita sin radicado en el dataset sale sin él."""
    tipo = " ".join((fila.get("expediente_tipo") or "").split())
    numero = " ".join((fila.get("expediente_numero") or "").split())
    if numero.lower() in _SIN_DATO_DEL_DATASET or not any(c.isdigit() for c in numero):
        return None
    if tipo.lower() in _SIN_DATO_DEL_DATASET or numero.upper().startswith(f"{tipo.upper()}-"):
        return numero
    return f"{tipo}-{numero}"


def _ponentes(mp: str | None) -> list[str]:
    nombres = [n.strip() for n in (mp or "").split(";")]
    return [n for n in nombres if n and normalizar_texto(n) not in NO_PONENTES]


def _es_femenino(nombre: str) -> bool:
    primero = normalizar_texto(nombre).split()
    return bool(primero) and primero[0] in NOMBRES_FEMENINOS


def _mp_coincide(declarado: str, mp_dataset: str) -> bool:
    d = set(normalizar_texto(declarado).split())
    for nombre in _ponentes(mp_dataset):
        n = set(normalizar_texto(nombre).split())
        if n <= d or d <= n:
            return True
    return False


def verificar_citas(citas: list[CitaPropuesta], cfg: Config, dataset: dict[str, dict]) -> list[CitaVerificada]:
    from tutela2 import hitos

    paginas: dict[str, Relatoria] = {}

    def pagina(url: str) -> Relatoria:
        if url not in paginas:
            paginas[url] = consultar_relatoria(url, cfg)
        return paginas[url]

    eventos.emitir(
        "verificacion",
        "lee",
        f"Verificación de {cuenta(len(citas), 'cita')} contra el dataset de la Corte Constitucional ({cuenta(len(dataset), 'sentencia')}).",
        {"citas": len(citas), "dataset": len(dataset), "relatoria": cfg.verificar_relatoria},
    )
    resultado: dict[int, CitaVerificada] = {}
    usados: dict[str, list[str]] = {}
    consultadas: set[str] = set()
    for k in sorted(range(len(citas)), key=lambda k: (not hitos.es_hito(citas[k].sentencia), k)):
        c = citas[k]
        url = _url_de_propuesta(c)
        if url and url not in consultadas and len(consultadas) >= MAX_SENTENCIAS_POR_VERIFICACION:
            cv = _sobre_el_tope(c, url)
        else:
            if url:
                consultadas.add(url)
            cv = _verificar(c, cfg, dataset, pagina, usados)
        resultado[k] = cv
        cobertura_txt = f"cobertura {cv.cobertura:.0%}" if cv.cobertura is not None else "sin cobertura medida"
        motivo = f" {cv.motivos[0]}" if cv.motivos and cv.estado != "ok" else ""
        eventos.emitir(
            "verificacion",
            "verifica",
            f"Cita {cv.id} ({cv.sentencia_norm or cv.sentencia_original}): {_ETIQUETA_ESTADO[cv.estado]}, {cobertura_txt}.{motivo}",
            {
                "id": cv.id,
                "sentencia": cv.sentencia_norm or cv.sentencia_original,
                "estado": cv.estado,
                "cobertura": cv.cobertura,
                "en_dataset": cv.en_dataset,
                "motivos": cv.motivos,
            },
        )
    verificadas = [resultado[k] for k in range(len(citas))]
    for clave, aviso in _AVISO_SIN_ACCESO.items():
        sin_acceso = sorted({
            cv.sentencia_norm
            for cv in verificadas
            if cv.relatoria == "inaccesible" and cv.sentencia_norm and _causa_sin_acceso(paginas[cv.url]) == clave
        })
        if sin_acceso:
            eventos.emitir("verificacion", "verifica", aviso.format(lista=", ".join(sin_acceso)), {"sin_acceso": sin_acceso, "extension": clave})
    return verificadas


def _url_de_propuesta(c: CitaPropuesta) -> str | None:
    partes = identificar_sentencia(c.sentencia)
    return url_relatoria(partes[0], partes[1], partes[3], partes[2]) if partes else None


def _sobre_el_tope(c: CitaPropuesta, url: str) -> CitaVerificada:
    cv = CitaVerificada(id=c.id, sentencia_original=c.sentencia, texto_citado=c.texto_citado, reparo_ids=c.reparo_ids, regla=c.regla, url=url)
    cv.motivos.append(
        f"Se propusieron más de {MAX_SENTENCIAS_POR_VERIFICACION} sentencias distintas y solo se consultan {MAX_SENTENCIAS_POR_VERIFICACION} "
        "por verificación para acotar el tiempo y las descargas; deje las que respalden las reglas de los bloques."
    )
    return cv


def _causa_sin_acceso(relatoria: Relatoria) -> str | None:
    return "ajena" if relatoria.ajena else relatoria.extension


_AVISO_SIN_ACCESO = {
    None: "La relatoría de la Corte no respondió desde el servidor para {lista}: esas citas quedan para revisar, no rechazadas.",
    "ajena": (
        "La relatoría respondió con una página que no es la providencia para {lista} (puede ser el bloqueo de un filtro "
        "de red o una página de mantenimiento de la Corte): esas citas quedan para revisar, no rechazadas."
    ),
    "no_conectada": (
        "La relatoría de la Corte no respondió desde el servidor para {lista} y la extensión de judicabot no estaba "
        "conectada: esas citas quedan para revisar, no rechazadas."
    ),
    "rechazo": (
        "La relatoría de la Corte rechazó la petición de la extensión de judicabot para {lista}: esas citas quedan "
        "para revisar, no rechazadas."
    ),
    "sin_respuesta": (
        "La extensión de judicabot no pudo consultar la relatoría para {lista}: esas citas quedan para revisar, no rechazadas."
    ),
}


_ETIQUETA_ESTADO = {"ok": "verificada", "alerta": "para revisar", "rechazada": "rechazada"}


def _verificar(
    c: CitaPropuesta, cfg: Config, dataset: dict[str, dict], pagina, usados: dict[str, list[str]] | None = None
) -> CitaVerificada:
    cv = _contrastar(c, cfg, dataset, pagina)
    if not c.texto_citado.strip():
        return _sin_texto_del_modelo(c, cv, cfg, dataset, pagina, {} if usados is None else usados)
    cv = _aplicar_reglas_de_texto(cv, cfg)
    if cv.estado != "ok" and cv.pagina_ok and (cv._cobertura_anulada or _necesita_pasaje(cv, cfg)):
        _agregar_pasaje_cercano(cv, cfg, pagina(cv.url).texto)
    return cv


PREFIJO_PASAJE_DEL_SISTEMA = "Pasaje elegido por el sistema"
PREFIJO_PASAJE_A_REVISAR = "Pasaje propuesto por el sistema"
PREFIJO_PASAJE_CERCANO = "El pasaje más cercano"
MIN_RELEVANCIA_PARA_SUGERIR = 0.3


def _ofrecidos_del_intento_anterior(previas: Iterable[CitaVerificada]) -> dict[str, list[tuple[str, str]]]:
    """Por sentencia, los pasajes que el sistema ya puso delante del modelo o eligió en el intento anterior, cada uno con la regla contra la
    que se midió: el pasaje más cercano de una cita que no tenía pasaje pertinente, y el texto de las que el código eligió o el modelo copió."""
    salida: dict[str, list[tuple[str, str]]] = {}
    for p in previas:
        regla = p.regla_evaluada or p.regla
        if not p.sentencia_norm or not regla.strip():
            continue
        textos = [
            p.pasaje_cercano if p.resolucion == "sin_relevancia" else None,
            p.texto_citado if p.resolucion in ("sistema", "sistema_a_revisar") or p.copiado_del_sistema else None,
        ]
        salida.setdefault(p.sentencia_norm, []).extend((t, regla) for t in textos if t and t.strip())
    return salida


def _regla_del_pasaje_ofrecido(cv: CitaVerificada, texto: str, ofrecidos: dict[str, list[tuple[str, str]]]) -> str | None:
    """La regla original con la que el sistema midió un pasaje que ``texto`` repite, si lo repite."""
    if not cv.sentencia_norm:
        return None
    return next((regla for pasaje, regla in ofrecidos.get(cv.sentencia_norm, ()) if coincide_con_pasaje(texto, pasaje)), None)


def _clase_de_cercania(relevancia: float) -> Literal["sistema", "sistema_a_revisar", "sin_relevancia"]:
    if relevancia >= UMBRAL_CUENTA:
        return "sistema"
    return "sistema_a_revisar" if relevancia >= UMBRAL_RELEVANCIA else "sin_relevancia"


def _como_pasaje_del_sistema(cv: CitaVerificada, relevancia: float, descripcion: str) -> None:
    """``cv`` ya trae en ``texto_citado`` un pasaje literal y verificado que el código eligió: su cercanía con la regla decide si cuenta
    (``ok``) o si solo se propone al juez (``alerta``). Nunca se presenta como comprobada su pertinencia."""
    cv.resolucion = _clase_de_cercania(relevancia)
    if cv.resolucion == "sistema":
        cv.motivos.insert(
            0,
            f"{PREFIJO_PASAJE_DEL_SISTEMA}: {descripcion} (cercanía léxica del {relevancia:.0%}). Confirme que respalda esa regla antes de firmar.",
        )
        return
    cv.estado = "alerta"
    cv.motivos.insert(
        0,
        f"{PREFIJO_PASAJE_A_REVISAR} para revisar, con cercanía léxica del {relevancia:.0%} (se exige el {UMBRAL_CUENTA:.0%} para contarlo "
        f"como verificado): no cuenta para el mínimo de citas. {descripcion[:1].upper()}{descripcion[1:]}. Confirme en la relatoría que "
        "respalda esa regla antes de firmar.",
    )


def reclasificar_copias(verificadas: list[CitaVerificada], previas: Iterable[CitaVerificada], cfg: Config) -> None:
    """Las citas que el modelo entregó con un texto que repite un pasaje que el sistema ya había ofrecido o elegido en el intento anterior
    (``previas``) dejan de ser texto propio del modelo: se tratan como pasaje del sistema, medido contra la regla original."""
    ofrecidos = _ofrecidos_del_intento_anterior(previas)
    if not ofrecidos:
        return
    paginas: dict[str, Relatoria] = {}

    def pagina(url: str) -> Relatoria:
        if url not in paginas:
            paginas[url] = consultar_relatoria(url, cfg)
        return paginas[url]

    for cv in verificadas:
        if cv.resolucion is None and cv.texto_citado.strip():
            regla_original = _regla_del_pasaje_ofrecido(cv, cv.texto_citado, ofrecidos)
            if regla_original is not None:
                _tratar_copia_del_sistema(cv, regla_original, pagina)


def _tratar_copia_del_sistema(cv: CitaVerificada, regla_original: str, pagina) -> CitaVerificada:
    """El modelo devolvió como texto un pasaje que el sistema ya había ofrecido o elegido: se trata como pasaje del sistema y su cercanía se
    mide contra la regla original, no contra la que el modelo reescribió a la medida del pasaje."""
    cv.copiado_del_sistema = True
    cv.regla_evaluada = regla_original
    if cv.estado != "ok" or not cv.pagina_ok:
        cv.motivos = [m for m in cv.motivos if not m.startswith(PREFIJO_PASAJE_CERCANO)]
        cv.pasaje_cercano = None
        return cv
    mayoria = separar_secciones(pagina(cv.url).texto).mayoria
    relevancia = relevancia_del_pasaje(mayoria, cv.texto_citado, regla_original)
    nombre = cv.sentencia_norm or cv.sentencia_original
    cambio = f" y la reescribió como «{cv.regla}»" if cv.regla and cv.regla != regla_original else ""
    if _clase_de_cercania(relevancia) == "sin_relevancia":
        cv.estado = "rechazada"
        cv.resolucion = "sin_relevancia"
        cv.motivos.append(
            f"El texto citado es el pasaje de la sentencia {nombre} que el sistema ya había propuesto para la regla «{regla_original}»{cambio} "
            f"y que no la trata (cercanía léxica del {relevancia:.0%}; se exige al menos el {UMBRAL_RELEVANCIA:.0%}): copiarlo no lo vuelve "
            "pertinente. Cambie de sentencia por otra que sí trate esa regla."
        )
        return cv
    _como_pasaje_del_sistema(
        cv,
        relevancia,
        f"el modelo entregó como texto el pasaje de la sentencia {nombre} que el sistema ya había propuesto para la regla «{regla_original}»{cambio}, "
        "y se midió contra la regla original",
    )
    return cv


def _sin_texto_del_modelo(
    c: CitaPropuesta, cv: CitaVerificada, cfg: Config, dataset: dict[str, dict], pagina, usados: dict[str, list[str]]
) -> CitaVerificada:
    """El modelo nombró la sentencia y no entregó el texto: se busca en la propia sentencia (mayoría) el pasaje literal más
    cercano a la regla y se pasa por el verificador de siempre. Lo que el código elige no se presenta como comprobado en su relevancia."""
    regla = cv.regla
    nombre = cv.sentencia_norm or cv.sentencia_original
    if not cv.pagina_ok:
        if cv.estado == "alerta":
            causa = (
                "la verificación contra la relatoría está desactivada"
                if not cfg.verificar_relatoria
                else "la relatoría aún no publica el texto de la sentencia"
                if cv.relatoria == "no_publicada"
                else "la relatoría no respondió desde el servidor"
            )
            cv.motivos.append(
                f"El modelo propuso la sentencia {nombre}{f' para la regla «{regla}»' if regla else ''} sin entregar el texto y {causa}: "
                f"no se pudo elegir ni comprobar ningún pasaje, así que la cita queda sin fragmento. Búsquelo en {cv.url}."
            )
        return cv
    secciones = separar_secciones(pagina(cv.url).texto)
    if not secciones.delimitada:
        cv.estado = "alerta"
        cv.resolucion = "sin_mayoria"
        cv.motivos.append(
            f"No se pudo delimitar la decisión de la mayoría de la sentencia {nombre} en la relatoría, así que el sistema no eligió "
            f"ningún pasaje; búsquelo en {cv.url}."
        )
        return cv
    candidatos = (
        pasajes_candidatos(secciones.mayoria, regla, cfg.min_palabras_cita, usados.get(cv.sentencia_norm or "", ()))
        if len(_terminos(regla)) >= MIN_TERMINOS_REGLA
        else []
    )
    for cand in candidatos:
        if cand.relevancia < UMBRAL_RELEVANCIA:
            continue
        elegida = _aplicar_reglas_de_texto(_contrastar(c.model_copy(update={"texto_citado": cand.texto}), cfg, dataset, pagina), cfg)
        if elegida.estado == "ok":
            _como_pasaje_del_sistema(
                elegida,
                cand.relevancia,
                f"el modelo no entregó el texto y el código tomó de la decisión de la mayoría de la sentencia {nombre} el pasaje literal "
                f"más cercano a la regla «{regla}»",
            )
            usados.setdefault(cv.sentencia_norm or "", []).append(cand.texto)
            return elegida
    cv.resolucion = "sin_relevancia"
    mejor = candidatos[0].relevancia if candidatos else 0.0
    cv.motivos.append(
        f"Ningún pasaje de la decisión de la mayoría de la sentencia {nombre} se acerca lo bastante a la regla «{regla}» "
        f"(la mejor coincidencia es del {mejor:.0%} y se exige el {UMBRAL_RELEVANCIA:.0%}): la sentencia puede no tratar esa regla. "
        "Cambie de sentencia por otra que sí trate esa regla (con `texto_citado` vacío el sistema busca el pasaje) o, si recuerda el texto "
        "literal de esta, escríbalo sin cambiar una palabra; no reescriba la regla para ajustarla a un pasaje."
        if len(_terminos(regla)) >= MIN_TERMINOS_REGLA
        else f"La cita no trae el texto ni una regla de al menos {MIN_TERMINOS_REGLA} palabras con contenido, así que el sistema no puede "
        f"elegir un pasaje de la sentencia {nombre}. Indique en `regla` qué respalda esta sentencia."
    )
    if candidatos and mejor >= MIN_RELEVANCIA_PARA_SUGERIR and _pasaje_verificable(candidatos[0].texto, pagina(cv.url).texto, cfg, cv.sentencia_norm):
        cv.pasaje_cercano = candidatos[0].texto
    return cv


def _necesita_pasaje(cv: CitaVerificada, cfg: Config) -> bool:
    return cv.cobertura is None or cv.cobertura < cfg.cobertura_ok or cv.n_palabras < cfg.min_palabras_cita


def _pasaje_verificable(pasaje: str, texto: str, cfg: Config, sentencia: str | None) -> bool:
    cob = cobertura(pasaje, texto, cfg.ngram)
    return (
        cob is not None
        and cob >= cfg.cobertura_ok
        and contar_palabras(pasaje) >= cfg.min_palabras_cita
        and not notas_ausentes(pasaje, texto, sentencia)
        and norma_transcrita(pasaje, cfg.cobertura_ok) is None
    )


def _agregar_pasaje_cercano(cv: CitaVerificada, cfg: Config, texto: str) -> None:
    secciones = separar_secciones(texto)
    if not secciones.delimitada:
        return
    pasaje = pasaje_mas_cercano(cv.texto_citado, secciones.mayoria, cfg.min_palabras_cita)
    if pasaje is None or not _pasaje_verificable(pasaje, texto, cfg, cv.sentencia_norm):
        return
    minimo = f" y con al menos {cuenta(cfg.min_palabras_cita, 'palabra')}" if cfg.min_palabras_cita > 0 else ""
    motivo = (
        f"El pasaje más cercano en la sentencia {cv.sentencia_norm} dice textualmente: «{pasaje}». "
        f"Si lo usa, cópielo sin ningún cambio{minimo}."
    )
    cv.pasaje_cercano = pasaje
    antes_de_la_regla = len(cv.motivos) - 1 if cv.motivos and cv.motivos[-1].startswith(PREFIJO_REGLA) else len(cv.motivos)
    cv.motivos.insert(antes_de_la_regla, motivo)


def _plural(n: int, singular: str) -> str:
    return f"{n} {singular}" if n == 1 else f"{n} {singular}s"


def _aplicar_reglas_de_texto(cv: CitaVerificada, cfg: Config) -> CitaVerificada:
    motivos = []
    if cv.n_palabras < cfg.min_palabras_cita:
        motivos.append(
            f"La cita tiene {_plural(cv.n_palabras, 'palabra')} y el mínimo exigido es de {cfg.min_palabras_cita}."
        )
    minimo_tramo = cfg.min_palabras_cita // 2
    tramo = _tramo_mas_corto(cv.texto_citado)
    if tramo is not None and tramo < minimo_tramo:
        motivos.append(
            f"Un fragmento de la cita separado por omisiones «(...)» tiene {_plural(tramo, 'palabra')}; cada "
            f"fragmento debe tener al menos {minimo_tramo} (la mitad del mínimo de {cfg.min_palabras_cita})."
        )
    norma = norma_transcrita(cv.texto_citado, cfg.cobertura_ok)
    if norma:
        motivos.append(
            f"El texto citado reproduce {norma[0]}, artículo {norma[1]}: no se admite texto normativo como cita de jurisprudencia."
        )
    if motivos:
        cv.estado = "rechazada"
        cv.motivos.extend(motivos)
    if cv.estado == "rechazada" and (motivos or cv.pagina_ok):
        cv.motivos.append(regla_de_citas(cfg))
    return cv


def _ubicar_en_seccion(cv: CitaVerificada, cita: str, texto: str, cfg: Config) -> None:
    secciones = separar_secciones(texto)
    if not secciones.delimitada:
        cv.seccion = "desconocida"
        cv.estado = "alerta"
        cv.motivos.append(
            f"No se pudo delimitar la decisión de la mayoría de la sentencia {cv.sentencia_norm} en la relatoría "
            "(no se reconoce su cierre o la página trae votos separados con un formato no reconocido); verifique "
            "que el pasaje no sea de un salvamento o una aclaración de voto."
        )
        return
    if not secciones.votos:
        cv.seccion = "mayoria"
        return

    def puntaje(region: str) -> float:
        return puntaje_ngramas(cita, region, cfg.ngram) if region else 0.0

    en_mayoria = puntaje(secciones.mayoria)
    if en_mayoria >= cfg.cobertura_ok:
        cv.seccion = "mayoria"
        return
    en_votos = puntaje(secciones.votos)
    if en_votos >= cfg.cobertura_ok:
        cv.seccion = "salvamento"
        cv.estado = "rechazada"
        cv.motivos.append(
            f"El pasaje solo aparece en un voto separado (salvamento o aclaración de voto) de la sentencia "
            f"{cv.sentencia_norm}, no en la decisión de la mayoría; no puede presentarse como posición de la Corte."
        )
        return
    en_resto = puntaje(secciones.resto)
    if en_resto >= cfg.cobertura_ok or cv.estado == "ok":
        cv.seccion = "desconocida"
        cv.estado = "alerta"
        cv.motivos.append(
            f"El pasaje no se puede atribuir a la decisión de la mayoría de la sentencia {cv.sentencia_norm}: "
            "aparece solo en notas al pie o anexos, o repartido entre varias secciones; verifíquelo en la relatoría."
        )
        return
    cv.seccion = "mayoria" if en_mayoria >= max(en_votos, en_resto) else "desconocida"


def _motivo_sin_relatoria(cv: CitaVerificada, relatoria: Relatoria) -> str:
    if relatoria.estado == "no_publicada":
        return (
            f"La sentencia {cv.sentencia_norm} figura en el dataset oficial, pero la relatoría de la Corte aún no "
            f"publica su texto ({cv.url}); la cita no se pudo verificar."
        )
    if relatoria.ajena:
        a_quien = "a la extensión de judicabot" if relatoria.extension == "rechazo" else "al servidor"
        return (
            f"La relatoría respondió {a_quien} con una página que no es la providencia {cv.sentencia_norm}; puede ser el "
            "bloqueo de un filtro de red o una página de mantenimiento de la Corte. La cita no se pudo verificar y esto "
            f"no indica que la sentencia no exista. Verifique el pasaje en {cv.url}."
        )
    if relatoria.extension == "rechazo":
        if relatoria.detalle == "HTTP 404":
            return (
                "La relatoría no encontró la sentencia en esa dirección (HTTP 404); esto no indica que la sentencia "
                f"no exista. Verifique el pasaje en {cv.url}."
            )
        return (
            f"La relatoría de la Corte Constitucional rechazó la petición de la extensión de judicabot ({relatoria.detalle}); "
            f"la cita no se pudo verificar y esto no indica que la sentencia no exista. Verifique el pasaje en {cv.url}."
        )
    if relatoria.extension == "sin_respuesta":
        return (
            f"La extensión de judicabot no trajo la página de la relatoría ({relatoria.detalle}); la cita no se pudo "
            f"verificar y esto no indica que la sentencia no exista. Verifique el pasaje en {cv.url}."
        )
    causa = relatoria.detalle or "sin respuesta"
    bloqueo = " (la Corte puede bloquear las conexiones desde servidores fuera de Colombia)" if relatoria.detalle == "HTTP 403" else ""
    sin_extension = " y la extensión de judicabot no estaba conectada" if relatoria.extension == "no_conectada" else ""
    return (
        f"No se pudo consultar la relatoría de la Corte Constitucional desde el servidor ({causa}){bloqueo}{sin_extension}; "
        f"la cita no se pudo verificar y esto no indica que la sentencia no exista. Verifique el pasaje en {cv.url}."
    )


_LETRAS_NO_RECONOCIDAS = re.compile(r"\b(?:SU|T|C)[-.‑–\s]?\d{1,4}(?:[A-Z]{2,3}|[\s-][A-Z])(?=\s*[-/]\s*\d)")


def _motivo_identificador(sentencia: str) -> str:
    if _LETRAS_NO_RECONOCIDAS.search(sentencia.strip().upper()):
        return (
            f"No se pudo interpretar el identificador de la sentencia «{sentencia}»: después del número solo se reconoce una "
            "letra pegada a él, como en T-539A/93."
        )
    return f"No se pudo interpretar el identificador de la sentencia «{sentencia}»."


def _contrastar(c: CitaPropuesta, cfg: Config, dataset: dict[str, dict], pagina) -> CitaVerificada:
    cv = CitaVerificada(
        id=c.id,
        sentencia_original=c.sentencia,
        texto_citado=c.texto_citado,
        reparo_ids=c.reparo_ids,
        regla=" ".join(c.regla.split()),
        n_palabras=contar_palabras(c.texto_citado),
    )
    partes = identificar_sentencia(c.sentencia)
    if partes is None:
        cv.motivos.append(_motivo_identificador(c.sentencia))
        return cv
    tipo, numero, sufijo, anio = partes
    cv.tipo, cv.numero, cv.anio = tipo, numero, anio
    cv.sentencia_norm = clave_dataset(tipo, numero, anio, sufijo)
    cv.url = url_relatoria(tipo, numero, anio, sufijo)

    fila = dataset.get(cv.sentencia_norm)
    if fila is None:
        cv.motivos.append(
            f"La sentencia {cv.sentencia_norm} no figura en el dataset oficial de la Corte Constitucional."
            f"{_nota_dataset_vencido(cfg)}"
        )
        return cv
    cv.en_dataset = True
    cv.mp_dataset = (fila.get("magistrado_a") or "").strip() or None
    cv.fecha_dataset = (fila.get("fecha_sentencia") or "")[:10] or None
    cv.radicado_dataset = radicado_del_dataset(fila)

    if cv.fecha_dataset and cv.fecha_dataset[:4] != str(anio):
        cv.motivos.append(
            f"El año citado ({anio}) no coincide con la fecha de la sentencia en el dataset ({cv.fecha_dataset})."
        )
        return cv
    if not _ponentes(cv.mp_dataset):
        if cfg.exigir_mp:
            cv.motivos.append("El dataset no registra el magistrado ponente, que es obligatorio en la referencia.")
            return cv
    elif ";" in cv.mp_dataset or "(" in cv.mp_dataset:
        cv.motivos.append(f"El dataset registra una ponencia compuesta ({cv.mp_dataset}); revísela antes de firmar.")
    declarado = RE_MP_DECLARADO.search(c.sentencia)
    if declarado and cv.mp_dataset and not _mp_coincide(declarado.group(1), cv.mp_dataset):
        cv.motivos.append(
            f"El M.P. indicado ({declarado.group(1)}) no coincide con el del dataset ({cv.mp_dataset})."
        )
        return cv

    if not cfg.verificar_relatoria:
        cv.estado = "alerta"
        cv.motivos.append(
            "No se verificó el texto en la relatoría (verificación desactivada); solo se comprobó que la sentencia existe en el dataset."
        )
        return cv

    relatoria = pagina(cv.url)
    texto = relatoria.texto
    if texto is None:
        cv.estado = "alerta"
        cv.relatoria = relatoria.estado
        cv.motivos.append(_motivo_sin_relatoria(cv, relatoria))
        return cv
    cv.pagina_ok = True
    if not c.texto_citado.strip():
        return cv

    medida = medir_cobertura(c.texto_citado, texto, cfg.ngram)
    if medida is None:
        cv.motivos.append("La cita no tiene texto que se pueda verificar.")
        return cv
    cob = medida.valor
    cv._cobertura_anulada = medida.causa is not None
    cv.cobertura = round(medida.ngramas if medida.causa else cob, 4)
    notas = notas_ausentes(c.texto_citado, texto, cv.sentencia_norm) if cob >= cfg.cobertura_alerta else []
    if cob >= cfg.cobertura_ok and not notas:
        cv.estado = "ok"
    elif cob >= cfg.cobertura_alerta:
        cv.estado = "alerta"
        if cob < cfg.cobertura_ok:
            cv.motivos.append(
                f"Solo el {cob:.0%} del texto citado aparece literalmente en la sentencia {cv.sentencia_norm}; "
                f"se exige al menos el {cfg.cobertura_ok:.0%}. Compárelo con la relatoría."
            )
            agregados = motivo_agregados(c.texto_citado, texto)
            if agregados:
                cv.motivos.append(agregados)
        cv.motivos.extend(f"La nota «{n}» no aparece en la fuente; verifíquela." for n in notas)
    else:
        if medida.causa and medida.ngramas >= cfg.cobertura_alerta:
            cv.motivos.append(
                f"El {medida.ngramas:.0%} del texto citado aparece literalmente en la sentencia {cv.sentencia_norm}, pero la "
                "cita se rechaza por la diferencia que se indica a continuación."
            )
        else:
            cv.motivos.append(
                f"Solo el {medida.ngramas:.0%} del texto citado aparece literalmente en la sentencia {cv.sentencia_norm}; "
                "el pasaje no se localizó."
            )
        if medida.detalle and (medida.causa == "parentesis" or medida.ngramas >= cfg.cobertura_alerta):
            cv.motivos.append(medida.detalle)
    if cv.estado != "rechazada":
        _ubicar_en_seccion(cv, c.texto_citado, texto, cfg)
    return cv


def _frase_ponencia(nombres: list[str]) -> str:
    fem = [_es_femenino(n) for n in nombres]
    if len(nombres) == 1:
        return f"de la Magistrada {nombres[0]}" if fem[0] else f"del Magistrado {nombres[0]}"
    lista = ", ".join(nombres[:-1]) + f" y {nombres[-1]}"
    return f"de las Magistradas {lista}" if all(fem) else f"de los Magistrados {lista}"


_LETRA_DE_CLAVE = re.compile(r"^(?:SU|T|C)-\d+([A-Z])/\d{2}$")


def formatear_referencia(cv: CitaVerificada) -> str:
    if cv.tipo and cv.numero and cv.anio:
        letra = m[1] if (m := _LETRA_DE_CLAVE.match(cv.sentencia_norm or "")) else ""
        base = f"Sentencia {cv.tipo}-{cv.numero:03d}{letra} de {cv.anio}"
    else:
        base = f"Sentencia {cv.sentencia_original}"
    if cv.radicado_dataset:
        base = f"{base} (radicado {cv.radicado_dataset})"
    nombres = _ponentes(cv.mp_dataset)
    return f"{base}, con ponencia {_frase_ponencia(nombres)}" if nombres else base
