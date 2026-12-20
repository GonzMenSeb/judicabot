# Clasificación determinista por contenido; no hay paso con LLM.
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from typing import Callable

from .menciones_radicado import menciones
from .models import Doc, Rol


def plano(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _plegar(s: str, saltos: bool = False) -> str:
    return "".join(
        c if saltos and c == "\n" else " " if c.isspace() else unicodedata.normalize("NFD", c)[0].lower()
        for c in s
    )


_CUI = re.compile(r"(?<!\d)(?<!\d[ \-])(?:\d[ \-]?){22}\d(?!\d)(?![ \-]\d)")


def extraer_cuis(texto: str) -> list[str]:
    return [re.sub(r"\D", "", m.group()) for m in _CUI.finditer(texto.replace("​", ""))]


def menciona_radicado(texto: str, prefijo: str) -> bool:
    anio, seq = prefijo[12:16], int(prefijo[16:21])
    corto = rf"{anio}[ \-/]?0*{seq}(?:[ \-]?0[01])?"
    return re.search(rf"(?<!\d)(?:{prefijo}|{corto})(?!\d)", texto) is not None


_RADICADO_CORTO = re.compile(r"(?<![\d/\-])(20\d{2}) ?[\-/] ?(\d{5})(?:[ \-]?0[01])?(?![\d/\-])")


def radicados_cortos(texto: str) -> list[str]:
    """Los radicados cortos «AAAA-NNNNN» que nombra el texto, sin repetir y en el orden en que aparecen.

    Solo reconoce la forma con año, guion o raya y cinco dígitos: así no confunde con ella una fecha («2026-09-28»)
    ni un CUI escrito con espacios."""
    vistos = {f"{m.group(1)}-{m.group(2)}": None for m in _RADICADO_CORTO.finditer(texto.replace("\u200b", ""))}
    return list(vistos)


def radicado_corto_del_caso(prefijo: str) -> str:
    return f"{prefijo[12:16]}-{prefijo[16:21]}"


MAX_EVIDENCIA = 160
ENCABEZADO = 1500
MAX_PAGINAS_AUTO = 4
MIN_CHARS_FALLO = 10000
CABECERA_DOCX = 4000
EVIDENCIA_SIN_TEXTO = "Sin texto legible."
EVIDENCIA_SIN_ROL = "Sin rasgos de ningún rol."


@dataclass
class _Vista:
    nombre: str
    original: str
    f: str
    g: str
    npag: int
    limites: list[int] = field(default_factory=list)

    def buscar(
        self, patron: str, fin: int | None = None, inicio: int = 0
    ) -> re.Match | None:
        return re.compile(patron).search(
            self.f, inicio, fin if fin is not None else len(self.f)
        )

    def cita(self, m: re.Match) -> str:
        return self.cita_rango(max(0, m.start() - 20), m.end() + 60)

    def cita_rango(self, a: int, b: int) -> str:
        return " ".join(self.original[a:b].split())[:MAX_EVIDENCIA]

    @cached_property
    def correo(self) -> _Correo | None:
        return _correo(self)

    @cached_property
    def autoria(self) -> str | None:
        return _autoria(self)

    @cached_property
    def tutela_ya_radicada(self) -> str | None:
        return _tutela_ya_radicada(self)

    @cached_property
    def respuesta(self) -> _Respuesta | None:
        return _respuesta_a_tutela_radicada(self)


def _vista(doc: Doc) -> _Vista:
    trozos: list[str] = []
    limites: list[int] = []
    pos = 0
    for p in doc.paginas:
        t = "" if p.sin_texto else p.texto
        trozos.append(t)
        pos += len(t) + 1
        limites.append(pos)
    original = "\n".join(trozos)
    return _Vista(
        doc.nombre, original, _plegar(original), _plegar(original, saltos=True), len(doc.paginas), limites
    )


# Las señales de abajo las comparten varias reglas. `f` es el texto sin tildes ni mayúsculas y con los saltos de línea
# convertidos en espacios; `g` es lo mismo conservando los saltos, para las reglas que miran el comienzo de un renglón;
# ambos tienen un carácter por cada carácter de `original`, así que un índice vale para los tres.
_DOMINIO_JUZGADO = "cendoj.ramajudicial.gov.co"
_IMPUG = re.compile(r"impugn|apelaci")
# El asunto de un correo que habla de la impugnación de otro (o del trámite del juzgado) no es el escrito que la interpone.
_OTRO_TRAMITE = re.compile(
    r"pronunci|oposici|opong|alegat|traslado|descorr|respuesta|contest|descargos|notific|concesi|concede"
)

# Quien interpone o sustenta una impugnación lo dice en primera persona («impugno», «presento impugnación», «me permito
# impugnar»); el que solo la menciona («la impugnación presentada por…») no. Se busca sobre el texto con tildes porque
# «presento» (yo) y «presentó» (él) solo se distinguen por ella.
_PROVIDENCIA = r"[^.]{0,60}?\b(?:fallo|sentencia|decisi[oó]n|providencia)\b"
_DETERMINANTE = r"(?:(?:la|una|el|un|mi|nuestr[oa])\s+)?"
_MODO_DE_PRESENTACION = r"(?:(?:\w+mente|hoy|en\s+pdf)\s+){0,2}"
_RECURSO_IMPUGNA = rf"{_DETERMINANTE}(?:formal\s+)?(?:recurso\s+de\s+)?(?:impugnaci[oó]n|apelaci[oó]n)\b"
_RECURSO_CONTRA_FALLO = rf"(?:{_RECURSO_IMPUGNA}|(?:(?:un|el|mi)\s+)?recurso\s+contra\b{_PROVIDENCIA})"
_VERBO_RADICAR = r"(?:interpongo|interponemos|presento|presentamos|formulo|formulamos|sustento|sustentamos)"
_INFINITIVO_RADICAR = r"(?:interponer|presentar|formular|sustentar)"
_NO_ANTES = re.compile(r"\bno\s+$")
_ACTO_IMPUGNA = re.compile(
    rf"\b{_VERBO_RADICAR}\s+(?:y\s+{_VERBO_RADICAR}\s+)?{_MODO_DE_PRESENTACION}{_RECURSO_CONTRA_FALLO}"
    rf"|\b(?:impugno|impugnamos|apelo|apelamos)\b{_PROVIDENCIA}"
    rf"|\b(?:me\s+permito|vengo\s+a|acudo\s+a|procedo\s+a)\s+(?:\w+\s+){{0,2}}?(?:impugnar|apelar)\b{_PROVIDENCIA}"
    rf"|\b(?:me\s+permito|vengo\s+a|acudo\s+a|procedo\s+a)\s+{_MODO_DE_PRESENTACION}"
    rf"{_INFINITIVO_RADICAR}\s+(?:y\s+{_INFINITIVO_RADICAR}\s+)?{_MODO_DE_PRESENTACION}{_RECURSO_CONTRA_FALLO}",
    re.I,
)


def _acto_impugna(v: _Vista, ini: int = 0, fin: int = ENCABEZADO) -> re.Match | None:
    """El verbo en primera persona que impugna, en la presentación del escrito: no cuenta el que viene tras «Hechos» o
    «Antecedentes», donde una tutela cuenta que la persona impugnó otra decisión (la de una junta, la de una entidad)."""
    if hechos := re.compile(r"\b(?:hechos|antecedentes)\b").search(v.f, ini, fin):
        fin = hechos.start()
    return next(
        (m for m in _ACTO_IMPUGNA.finditer(v.original, ini, fin) if not _NO_ANTES.search(v.f, ini, m.start())),
        None,
    )


@dataclass
class _Correo:
    remitente: str
    direccion: str
    asunto: str
    cuerpo_ini: int
    cita: str
    remitente_original: str
    asunto_ini: int = 0


_ENCABEZADO_CORREO = re.compile(
    r"desde\s+(.{1,200}?)\s*<([^>\s]+(?:@|[o0©]\s)[^>\s]*\.[^>\s]+)>\s*fecha\b"
)
_ETIQUETA_CORREO = re.compile(
    r"^[ \t]*(de|from|para|to|cc|asunto|subject|enviado(?:[ \t]+el)?|sent|fecha|date|datos[ \t]+adjuntos)[ \t]*:[ \t]*([^\n]*)",
    re.M,
)
_GRUPO_ETIQUETA = {
    "de": "de", "from": "de", "para": "para", "to": "para", "asunto": "asunto", "subject": "asunto",
    "enviado": "fecha", "enviado el": "fecha", "sent": "fecha", "fecha": "fecha", "date": "fecha",
}
_CITADO = re.compile(r"\b(?:de|from):\s*(.{1,120}?)<([^>\s]+@[^>\s]+)>")
_ADJUNTO_IMPUGNA = re.compile(
    rf"\b(?:adjunto|anexo|allego|allegamos|remito)\s+{_MODO_DE_PRESENTACION}{_DETERMINANTE}"
    rf"(?:(?:escrito|memorial)\s+de\s+)?(?:sustentacion\s+de(?:l\s+|\s+))?{_RECURSO_IMPUGNA}"
)
_IMPUG_CITADA = re.compile(
    rf"\b(?:(?:asunto|subject):\s*(?:(?:re|rv|fw):\s*)*(?:radicacion\s+de\s+)?|(?:es|se\s+trata\s+de)\s+una\s+){_RECURSO_IMPUGNA}"
)


def _correo(v: _Vista) -> _Correo | None:
    """Encabezado de un correo impreso, en cualquiera de sus formatos.

    «Desde <nombre> <dirección> Fecha …» (Outlook en la web, con el asunto antes) y las líneas «De: / Enviado el: / Para:
    / Asunto:» de Outlook de escritorio, o «Asunto: / De: / Fecha: / Para:» de Thunderbird, con al menos tres de ellas y una
    dirección: una nota interna con «De: / Para: / Asunto:» no tiene dirección y no es un correo."""
    if m := _ENCABEZADO_CORREO.search(v.f, 0, 1500):
        return _Correo(
            m.group(1), m.group(2), v.f[: m.start()], m.end(), v.cita(m), v.original[m.start(1) : m.end(1)].strip()
        )
    etiquetas: dict[str, re.Match] = {}
    ultima: re.Match | None = None
    for m in _ETIQUETA_CORREO.finditer(v.g, 0, 1500):
        if ultima is None:
            if m.start() > 400:
                return None
        elif m.start() - ultima.end() > 160:
            break
        if grupo := _GRUPO_ETIQUETA.get(" ".join(m.group(1).split())):
            if grupo == "de" and grupo in etiquetas:
                break
            etiquetas.setdefault(grupo, m)
        ultima = m
    if ultima is None or "de" not in etiquetas or len(etiquetas) < 3:
        return None
    de = etiquetas["de"].group(2)
    if "@" not in de and "@" not in (etiquetas["para"].group(2) if "para" in etiquetas else ""):
        return None
    direccion = re.search(r"<([^>\s]+)>", de) or re.search(r"(\S+@\S+)", de)
    quien = etiquetas["de"]
    remitente = de.split("<")[0].strip()
    asunto = etiquetas["asunto"].group(2) if "asunto" in etiquetas else ""
    inicio_cita = (etiquetas.get("asunto") or quien).start()
    return _Correo(
        remitente,
        direccion.group(1) if direccion else "",
        asunto,
        ultima.end(),
        v.cita_rango(inicio_cita, ultima.end() + 40),
        v.original[quien.start(2) : quien.end(2)].split("<")[0].strip(),
        etiquetas["asunto"].start(2) if "asunto" in etiquetas else 0,
    )


def _es_juzgado(remitente: str, direccion: str) -> bool:
    return _DOMINIO_JUZGADO in direccion or remitente.strip().startswith("juzgado")


def _interpone(v: _Vista, asunto: str, asunto_ini: int, ini: int, fin: int) -> str | None:
    """Evidencia de que quien escribe interpone o sustenta una impugnación; None si solo la menciona.

    Vale un verbo en primera persona en el comienzo del cuerpo (`ini`:`fin`) o un asunto que trata de la impugnación
    sin ser de otro trámite («Pronunciamiento sobre la impugnación», «Oposición a la impugnación», «RE: Notifica
    concesión de impugnación» son de quien responde o recibe la impugnación de otro)."""
    if (m := _acto_impugna(v, ini, fin)) and not re.search(r"contest|respuesta|descargos", asunto):
        return v.cita_rango(m.start(), m.end() + 40)
    if (m := _IMPUG.search(asunto)) and not _OTRO_TRAMITE.search(asunto):
        return v.cita_rango(max(0, asunto_ini + m.start() - 20), asunto_ini + m.end() + 60)
    if not _OTRO_TRAMITE.search(asunto) and (m := _ADJUNTO_IMPUGNA.search(v.f, ini, fin)):
        return v.cita_rango(m.start(), m.end() + 40)
    return None


def _clasificar_correo(v: _Vista, c: _Correo) -> tuple[Rol, str]:
    asunto = c.asunto
    cuerpo_ini = c.cuerpo_ini
    if _es_juzgado(c.remitente, c.direccion):
        citados = list(_CITADO.finditer(v.f, cuerpo_ini, cuerpo_ini + 4000))
        for i, q in enumerate(citados):
            if _es_juzgado(q.group(1), q.group(2)):
                continue
            fin = min(q.end() + 1500, citados[i + 1].start()) if i + 1 < len(citados) else q.end() + 1500
            if acto := _acto_impugna(v, q.end(), fin):
                return "impugnacion", v.cita(acto)
            tras = _IMPUG_CITADA.search(v.f, q.end(), fin) or _ADJUNTO_IMPUGNA.search(v.f, q.end(), fin)
            if tras and not _OTRO_TRAMITE.search(v.f, q.end(), tras.start()):
                return "impugnacion", v.cita(tras)
        if re.search(r"notific|concede|comunic|traslado", asunto):
            return "notificacion", c.cita
        if _IMPUG.search(asunto) and not _OTRO_TRAMITE.search(asunto) and re.search(
            r"ampliaci|argumentos|escrito|memorial|sustentaci", asunto
        ):
            return "impugnacion", c.cita
        if re.search(
            r"\bauto\b|fallo|sentencia|admi[st]|avoca|vincula|requerimiento|oficio|requiere",
            asunto,
        ):
            return "notificacion", c.cita
        return "correo", c.cita
    if evidencia := _interpone(v, asunto, c.asunto_ini, cuerpo_ini, cuerpo_ini + 900):
        return "impugnacion", evidencia
    if evidencia := _subsana(v, asunto, c.asunto_ini, cuerpo_ini, cuerpo_ini + 900):
        return "subsanacion", evidencia
    if re.search(r"contest|respuesta|descargos|informe", asunto):
        return "contestacion", c.cita
    return "correo", c.cita


# ¿Quién escribió el documento? `juzgado` (auto, sentencia, constancia) o `parte` (un escrito dirigido al juez);
# None si no hay rasgos de ninguno. Lo deciden, por orden: «E.S.D.» (solo lo escribe quien se dirige al juzgado); una nota
# secretarial al comienzo («Informe secretarial», «Secretaría», «Al Despacho… le informo»), cuyo «Señora Juez» es el del
# secretario; el saludo antes del nombre del juzgado (es el destinatario, no el autor), salvo una nota de Secretaría;
# el membrete del juzgado junto con «Notifíquese/Cúmplase»; y, al final, las señales por separado.
_ESD = re.compile(r"\be\.?\s?s\.?\s?[dh]\b")
_SALUDO = re.compile(
    r"(?:\b(?:senor(?:es|a|as)?|honorables?|doctor(?:a|es|as)?|respetad[oa]s?)\b|\bdra?\.)[^.\n]{0,60}?\b(?:juez|jueza|juzgado|magistrad\w+)\b|\bsu\s+senoria\b"
)
_AL_JUZGADO = re.compile(r"(?m)^[ \t]*(?:al|a\s+la|a\s+su)\s+(?:senor(?:a)?\s+)?(?:juez|jueza|juzgado)\b")
_ANTES_DE_SALUDO = frozenset(
    "la el los las del al de a por ante contra que y e o u con para un una".split()
)
_NOTA_SECRETARIAL = re.compile(
    r"\s*(?:constancia|informe\s+(?:de\s+)?secretari|nota\s+(?:de\s+)?secretari|secretaria\b"
    r"|a(?:l)?\s+despacho\b(?=.{0,200}?\b(?:informo|informando|informar|doy\s+cuenta|paso)\b))"
)
_MEMBRETE_AL_INICIO = re.compile(r"\s*(?:rad\.\s*no|juzgado|auto\s+n|rama\s+judicial)")
_CIERRE_JUEZ = re.compile(r"\b(?:notifiquese|comuniquese|cumplase)\b")


def _saludo_parte(v: _Vista) -> re.Match | None:
    """Saludo a un juez de quien le escribe: «Señor Juez», «Doctora … Jueza», «Dr.», «Su Señoría», «Al Juzgado…».

    Cuenta el que empieza en mayúscula y no sigue a un artículo ni a una etiqueta: «la señora X contra el Juzgado Quince» (un
    párrafo de la sentencia) y «Accionada: señor Juez…» no saludan a nadie."""
    for m in _SALUDO.finditer(v.f, 0, ENCABEZADO):
        i = m.start()
        if i == 0:
            return m
        if not v.original[i].isupper():
            continue
        antes = v.f[:i].rstrip()
        palabra = re.search(r"(\w+)$", antes)
        if antes.endswith(":") or (palabra and palabra.group(1) in _ANTES_DE_SALUDO):
            continue
        return m
    return _AL_JUZGADO.search(v.g, 0, ENCABEZADO)


def _membrete(v: _Vista) -> re.Match | None:
    """Membrete del juzgado: el documento abre con «Juzgado…» o «Rama Judicial», o hay un renglón en mayúsculas que empieza por «JUZGADO»."""
    if (m := _MEMBRETE_AL_INICIO.match(v.f)) or (m := re.compile(r"rama\s+judicial").search(v.f, 0, 150)):
        return m
    for m in re.compile(r"(?m)^[ \t]*juzgado\b[^\n]*").finditer(v.g, 0, ENCABEZADO):
        letras = [c for c in v.original[m.start() : m.end()] if c.isalpha()]
        if letras and sum(c.isupper() for c in letras) >= 0.8 * len(letras):
            return m
    return None


def _autoria(v: _Vista) -> str | None:
    if _ESD.search(v.f, 0, ENCABEZADO):
        return "parte"
    if _NOTA_SECRETARIAL.match(v.f):
        return "juzgado"
    membrete = _membrete(v)
    saludo = _saludo_parte(v)
    cierre = _CIERRE_JUEZ.search(v.f) is not None
    if membrete and cierre:
        if saludo and saludo.start() < membrete.start() and not re.match(
            r"[\s:,.]*(?:le\s+informo|me\s+permito\s+informar|paso\s+a\s+su\s+despacho)\b",
            v.f[saludo.end():membrete.start()],
        ):
            return "parte"
        return "juzgado"
    if saludo or _acto_impugna(v):
        return "parte"
    return "juzgado" if membrete or cierre else None


def _acta(v: _Vista) -> tuple[Rol, str] | None:
    fin = v.limites[0] if v.limites else 1200
    m = v.buscar(r"acta\s+individual\s+de\s+reparto", fin)
    if not m:
        return None
    clase = v.buscar(r"impugnaci\w*\s+tutela", fin)
    cui = v.buscar(r"(?<!\d)\d{21}01(?!\d)", fin)
    prueba = clase or cui
    return ("acta_reparto_2a" if prueba else "acta_reparto_1a"), v.cita(prueba or m)


# Una sentencia se reconoce por sus tres partes: antecedentes, consideraciones y resuelve. Con la extensión de un fallo
# corriente (`MIN_CHARS_FALLO`) basta que esas palabras estén en el texto; uno más corto solo se acepta si esas partes
# son títulos de sección (renglones propios) y trae el cierre de un fallo de tutela (la revisión de la
# Corte o la impugnación), porque un auto breve también nombra los hechos, la competencia y la decisión.
_GRUPOS_FALLO = (
    r"antecedentes|identidad\s+de\s+las\s+partes|\bhechos\b|pretensiones",
    r"consideraciones|problema\s+juridico|competencia|marco\s+normativo",
    r"\bresuelve\b|\bfalla\b|\bdecision\b|\bconceder\b|\btutelar\b|\bniega\b|improcedente",
)
_TITULOS_FALLO = (
    r"antecedentes|hechos|identidad\s+de\s+las\s+partes|pretensiones|sintesis|resumen",
    r"consideraciones|problema\s+juridico|competencia|marco\s+normativo|fundamentos",
    r"resuelve|falla|decision|en\s+merito\s+de\s+lo\s+expuesto",
)
_NUMERAL_TITULO = r"(?m)^[ \t]*(?:(?:[ivx]+|\d{1,2}|[a-z])[.)\-][ \t]*)?"
_VERBO_DE_AUTO = re.compile(
    r"\bse\s+(?:admite|avoca|inadmite)\b|\b(?:admitase|avocase|inadmitase)\b|\bse\s+concede\s+(?:la\s+)?(?:impugnaci|apelaci)"
)
_CIERRE_FALLO = re.compile(
    r"eventual\s+revision|corte\s+constitucional[^.]{0,60}\brevision"
    r"|contra\s+(?:esta|la\s+presente)\s+(?:sentencia|decision|providencia)\s+procede\s+(?:el\s+recurso\s+de\s+)?(?:la\s+)?impugnaci"
)


def _titulos_de_sentencia(v: _Vista) -> bool:
    return all(
        re.compile(_NUMERAL_TITULO + rf"(?:{grupo})\b" + (r"[^\n]*" if i == 2 else r"[^\n]{0,60}$")).search(v.g)
        for i, grupo in enumerate(_TITULOS_FALLO)
    )


def _fallo(v: _Vista) -> tuple[re.Match | None, str | None]:
    """(la sentencia que se reconoce, o por qué un documento que se le parece no se acepta)."""
    if not v.buscar(r"tutela") or not (v.buscar(_GRUPOS_FALLO[0]) and v.buscar(_GRUPOS_FALLO[1])):
        return None, None
    final = v.buscar(_GRUPOS_FALLO[2])
    if final is None:
        return None, None
    if v.autoria == "parte":
        return None, "empieza como un escrito dirigido al juez («Señor Juez…», «E.S.D.»), no como una providencia"
    largo = len(v.original)
    if largo < MIN_CHARS_FALLO:
        if _VERBO_DE_AUTO.search(v.f):
            return None, f"es corto ({miles(largo)} caracteres) y ordena como un auto («se admite», «se avoca» o «se concede la impugnación»)"
        if not (_titulos_de_sentencia(v) and _CIERRE_FALLO.search(v.f)):
            return None, (
                f"es corto ({miles(largo)} caracteres) y no trae como títulos Antecedentes, Consideraciones y Resuelve ni el cierre "
                "de un fallo de tutela (la revisión de la Corte Constitucional o la impugnación)"
            )
    return final, None


def _sentencia(v: _Vista) -> re.Match | None:
    return _fallo(v)[0]


def _paginas_auto(v: _Vista) -> int:
    m = v.buscar(r"notifiquese")
    if not m or not v.limites:
        return v.npag
    return min(v.npag, bisect_right(v.limites, m.start()) + 1)


def _concede(v: _Vista) -> re.Match | None:
    if _paginas_auto(v) > MAX_PAGINAS_AUTO or v.autoria == "parte":
        return None
    return v.buscar(
        r"conced\w+[\s,]+(?:[\w,]+\s+){0,6}?(?:impugnaci|apelaci|recurso)|(?:impugnaci|apelaci)\w*.{0,400}?\bse\s+concede\b",
        6000,
    )


_INADMITE = r"\bse\s+inadmite\b|\binadmitase\b|\binadmite\b|\binadmitir\b"


def inadmite(doc: Doc) -> bool:
    """El texto es de un juzgado (no de una parte) y inadmite la tutela, sea cual sea su extensión: no puede ser el auto admisorio."""
    v = _vista(doc)
    return v.autoria != "parte" and v.buscar(_INADMITE) is not None


def _auto_inicial(v: _Vista) -> tuple[Rol, str] | None:
    if (
        _paginas_auto(v) > MAX_PAGINAS_AUTO
        or v.autoria == "parte"
        or not v.buscar(r"juzgado|despacho")
    ):
        return None
    if m := v.buscar(_INADMITE):
        return "auto_inadmisorio", v.cita(m)
    if m := v.buscar(r"\brechaza\b"):
        return "otro", v.cita(m)
    if m := v.buscar(
        r"\bse\s+admite\b|\badmitase\b|\badmite\b|\badmitir\b|\bavocase\b|\bse\s+avoca\b|\bavoca\b|\bavocar\b|\bse\s+asume\b|\basume\s+(?:el\s+)?conocimiento|\basumir\s+el\s+conocimiento|dispone\s+(?:la\s+)?tramitaci"
    ):
        if v.buscar(r"tutela"):
            return "auto_admisorio", v.cita(m)
    if m := v.buscar(
        r"ordena\w*\s+la\s+vinculacion|vinculese|\bse\s+vincula\b|vinculacion\s+a\s+la\s+litis|vincular\s+a\b"
    ):
        return "auto_vinculacion", v.cita(m)
    return None


# El escrito que impugna se reconoce por su título (primer renglón, «Referencia/Asunto: Impugnación…» o un renglón que es
# solo «Recurso de apelación…») o por un verbo en primera persona. «Referencia: Acción de tutela … por no tramitar la
# impugnación de mi dictamen» menciona la impugnación de otro trámite: el sustantivo, lejos del rótulo, no la titula.
_PALABRAS_DE_TITULO = r"(?:(?!contra\b|por\b|para\b)[\w()/.]+[^\w\n]{1,4}){0,12}?"
_REFERENCIA = r"\b(?:ref(?:erencia)?\b\.?|asunto\b)\W{1,4}"
_RENGLON_DE_IMPUGNACION = re.compile(
    r"(?m)^[ \t]*((?:(?:escrito|memorial|recurso|sustentacion)\s+(?:de\s+)?(?:la\s+)?)*)(?:impugnaci|apelaci)\w*[^\n]{0,60}$"
)


def _renglon_de_impugnacion(v: _Vista) -> re.Match | None:
    for m in _RENGLON_DE_IMPUGNACION.finditer(v.g, 0, ENCABEZADO):
        letras = [c for c in v.original[m.start() : m.end()] if c.isalpha()]
        if m.group(1) or (letras and sum(c.isupper() for c in letras) >= 0.7 * len(letras)):
            return m
    return None


def _impugnacion_escrito(v: _Vista) -> re.Match | None:
    if v.autoria == "juzgado":
        return None
    for patron in (
        r"^\W*(?:accion\s+de\s+tutela\s+)?(?:escrito\s+de\s+|memorial\s+de\s+)?(?:impugnaci|apelaci)",
        _REFERENCIA + _PALABRAS_DE_TITULO + r"(?:impugnaci|apelaci)",
    ):
        m = re.compile(patron).search(v.g, 0, ENCABEZADO)
        if m and not _OTRO_TRAMITE.search(m.group()):
            return m
    if (m := _renglon_de_impugnacion(v)) or (m := _acto_impugna(v)):
        return m
    if v.autoria != "parte":
        return None
    m = v.buscar(r"(?:impugnaci|apelaci)\w*\s+(?:\w+\s+){0,2}(?:fallo|sentencia)", ENCABEZADO)
    return m if m and not _OTRO_TRAMITE.search(v.f[max(0, m.start() - 80) : m.start()]) else None


_RADICADO = re.compile(r"(?<!\d)(?:\d[ \-]?){20,22}\d(?!\d)")
_PIEZA_DE_RESPUESTA = r"contestaci|descargos|informe"
_OTRA_PIEZA = rf"{_PIEZA_DE_RESPUESTA}|impugnaci|apelaci"
_PREFIJO_DE_RESPUESTA = (
    r"(?:(?:rad(?:icado)?\b[. \t:]*)?(?:\d{4}[ \t-]+\d{5}(?:-\d{2})?|\d{23})[. \t:–—-]+)?"
    r"(?:(?:escrito|memorial)\s+de\s+)?"
)


def _titulo_de_otra_pieza(v: _Vista) -> re.Match | None:
    """El encabezado dice que el escrito es una contestación, un informe, unos descargos o una impugnación.

    Cuenta el título (primeras palabras de «Referencia/Asunto», un renglón que empieza así) o el verbo en primera persona
    («rindo informe», «me permito dar contestación»); no la palabra suelta en un párrafo, como en una tutela por «no dar
    respuesta» o «no tramitar la impugnación de mi dictamen»."""
    for patron in (
        _REFERENCIA + _PALABRAS_DE_TITULO + rf"(?:{_OTRA_PIEZA})",
        _REFERENCIA + _PREFIJO_DE_RESPUESTA + r"respuesta\b",
        rf"(?m)^[ \t]*(?:(?:{_OTRA_PIEZA})\w*|respuesta(?=[ \t]*(?:[:.]?[ \t]*$|a[ \t]+(?:los[ \t]+hechos|la[ \t]+(?:accion|tutela))\b)))",
        rf"(?<!no )\b(?:rindo|presento|doy|damos|me\s+permito\s+(?:dar|rendir|presentar))\s+(?:\w+\s+){{0,3}}?(?:{_PIEZA_DE_RESPUESTA}|respuesta\b)",
    ):
        if m := re.compile(patron).search(v.g, 0, 700):
            return m
    return None


# «REFERENCIA: ACCIÓN DE TUTELA (RAD. No 2026-00495) ACCIONANTE: …» es el renglón con que una entidad identifica la tutela que
# contesta: el radicado lo asigna el juzgado al recibirla, de modo que el escrito que la presenta todavía no lo tiene. Un radicado
# corto junto al título de la tutela descarta el escrito salvo que el documento diga presentar la tutela él mismo («presento acción
# de tutela», «(REPARTO)», el juramento de no haber presentado otra): una tutela real puede nombrar el radicado de otro trámite
# («Radicado 2027-00001» de la petición, de un proceso) en su referencia. Es contestación si además se pronuncia como parte
# accionada o vinculada.
_TITULO_DE_TUTELA = r"accion\s+de\s+tutela|accion\s+constitucional\s+de\s+tutela|amparo\s+constitucional"
_ANTES_DEL_TITULO, _DESPUES_DEL_TITULO = 200, 400
# Los verbos en primera persona («presento», «solicito», «subsano») solo se distinguen de la tercera («presentó», «solicitó», «subsanó»)
# por la tilde: estos patrones se buscan en el texto original, con tildes.
_LA_TUTELA = r"(?:(?:la|una|esta)\s+)?(?:presente\s+)?(?:acci[oó]n\s+(?:constitucional\s+)?de\s+)?tutela\b"
_PRESENTA_LA_TUTELA = re.compile(
    r"\b(?:presento|presentamos|interpongo|interponemos|instauro|instauramos|promuevo|promovemos|formulo|incoo|impetro|ejerzo)"
    rf"\s+{_LA_TUTELA}"
    r"|\b(?:me\s+permito|nos\s+permitimos|vengo\s+a|acudo\s+a|procedo\s+a)\s+(?:\w+\s+){0,2}?"
    rf"(?:presentar|interponer|instaurar|promover|formular|incoar|impetrar|ejercer)\s+{_LA_TUTELA}",
    re.I,
)
_JURA_SU_TUTELA = re.compile(
    r"\b(?:manifiesto|declaro|juro|afirmo)\s+(?:\w+\s+){0,2}?bajo\s+(?:la\s+gravedad\s+de(?:l)?\s+)?juramento"
    r"|\bbajo\s+(?:la\s+gravedad\s+de(?:l)?\s+)?juramento\s+(?:\w+\s+){0,3}?(?:manifiesto|declaro|afirmo|juro)\b"
    r"|\bno\s+he\s+(?:presentado|interpuesto|instaurado|promovido)\s+(?:otra|ninguna)\b",
    re.I,
)
_AL_JUEZ_DE_REPARTO = re.compile(r"(?:juez|jueza|juzgado|magistrad\w+)[^\n]{0,80}?\breparto\b")
_EN_NOMBRE_PROPIO = re.compile(r"\ben\s+nombre\s+propio\b")
_FRENTE_A_LOS_HECHOS = re.compile(
    r"(?:frente|respecto|referente|en\s+cuanto|con\s+relacion)\s+a\s+(?:los|cada\s+uno\s+de\s+los)\s+hechos"
    r"|respuesta\s+a\s+los\s+hechos|pronunciamiento\s+(?:frente|respecto|sobre)\s+(?:a\s+)?(?:los\s+)?hechos"
)
_PARTE_ACCIONADA = re.compile(
    r"\b(?:en\s+(?:mi\s+|su\s+|nuestra\s+)?(?:calidad|condicion)\s+de|obrando\s+como|actuando\s+como|como)\s+"
    r"(?:la\s+|el\s+)?(?:entidad\s+|ente\s+|parte\s+)?(?:accionad[oa]s?|vinculad[oa]s?)\b"
    r"|\b(?:en\s+(?:mi\s+|su\s+|nuestra\s+)?(?:calidad|condicion)\s+de|obrando\s+como|actuando\s+como)\s+"
    r"(?:(?!accionante)[^.]){0,200}?\b(?:accionad[oa]s?|vinculad[oa]s?)\b"
)
_PIDE_NEGAR = re.compile(
    r"\b(?:solicito|solicitamos|pido|pedimos|ruego)\b[^.]{0,240}?"
    r"(?:improcedenc\w+|improcedent\w+|desvincul\w+|desestim\w+"
    r"|\bnieg\w+\s+(?:el\s+)?(?:amparo|tutela|acci[oó]n|pretensi[oó]n\w*)|\bnegar\s+(?:el\s+)?(?:amparo|tutela|acci[oó]n|pretensi[oó]n\w*)"
    r"|abstenga\s+de\s+(?:tutelar|ampar\w+))",
    re.I,
)
_RESPUESTAS_EN_EL_TEXTO: tuple[tuple[str, Callable[[_Vista], re.Match | None]], ...] = (
    ("se pronuncia frente a los hechos de la tutela", lambda v: _FRENTE_A_LOS_HECHOS.search(v.f, 0, 12000)),
    ("se presenta como parte accionada o vinculada", lambda v: _PARTE_ACCIONADA.search(v.f, 0, 3000)),
    ("pide negar el amparo, declararlo improcedente o desvincularse", lambda v: _PIDE_NEGAR.search(v.original)),
)
_NO_ES_RESPUESTA_EL_NOMBRE = re.compile(r"inadmi|subsan")


@dataclass(frozen=True)
class _Respuesta:
    referencia: str
    rasgo: str
    detalle: str

    @property
    def evidencia(self) -> str:
        return f"Responde a una tutela ya radicada: la referencia dice «{self.referencia}» y el documento {self.rasgo} ({self.detalle})."


def _radicado_de_la_tutela(v: _Vista) -> tuple[int, int] | None:
    """El lugar (inicio, fin) de la referencia que une el título «Acción de tutela» con un radicado corto, en el encabezado."""
    cortos = [m for m in menciones(v.original[:ENCABEZADO]) if m.forma == "corto"]
    for titulo in re.compile(_TITULO_DE_TUTELA).finditer(v.f, 0, ENCABEZADO):
        for m in cortos:
            if titulo.start() - _ANTES_DEL_TITULO <= m.inicio and m.fin <= titulo.end() + _DESPUES_DEL_TITULO:
                fin = max(titulo.end(), m.fin)
                return v.g.rfind("\n", 0, min(titulo.start(), m.inicio)) + 1, fin + (v.original[fin : fin + 1] in (")", "]"))
    return None


def _presenta_su_tutela(v: _Vista) -> bool:
    return bool(
        _PRESENTA_LA_TUTELA.search(v.original, 0, 3 * ENCABEZADO)
        or _AL_JUEZ_DE_REPARTO.search(v.g, 0, ENCABEZADO)
        or _JURA_SU_TUTELA.search(v.original, 0, 12000)
        or _EN_NOMBRE_PROPIO.search(v.f, 0, 3 * ENCABEZADO)
    )


def _tutela_ya_radicada(v: _Vista) -> str | None:
    """La referencia que el documento cita («REFERENCIA: ACCIÓN DE TUTELA (RAD. No 2026-00495)») si trata de una tutela que ya
    tiene radicado, no es una pieza del juzgado y no dice presentar la tutela él mismo."""
    if v.autoria == "juzgado" or (lugar := _radicado_de_la_tutela(v)) is None or _presenta_su_tutela(v):
        return None
    return v.cita_rango(*lugar)


def _respuesta_a_tutela_radicada(v: _Vista) -> _Respuesta | None:
    if (referencia := v.tutela_ya_radicada) is None:
        return None
    if pista := _oficio_de_contestacion(v):
        rasgo, pagina, m = pista
        return _Respuesta(referencia, f"trae un rasgo de contestación: {rasgo[:1].lower() + rasgo[1:]}", f"p. {pagina}: «{v.cita_rango(m.start(), m.end() + 40)[:100]}»")
    for rasgo, buscar in _RESPUESTAS_EN_EL_TEXTO:
        if m := buscar(v):
            return _Respuesta(referencia, rasgo, f"p. {_pagina_de(v, m.start())}: «{v.cita_rango(m.start(), m.end() + 40)[:100]}»")
    if _nombre_dice_contestacion(v.nombre) and not _NO_ES_RESPUESTA_EL_NOMBRE.search(plano(v.nombre)):
        return _Respuesta(referencia, "se llama como una respuesta o una contestación", f"archivo {v.nombre}")
    return None


# El accionante que responde a un auto inadmisorio lo dice en su título («Subsanación», «Asunto: Subsanación de la tutela») o
# con un verbo en primera persona que nombra la inadmisión; quien contesta la tutela no subsana el escrito de otro.
_INADMISION = re.compile(r"inadmit\w*|inadmisori\w+|inadmision")
_TITULOS_DE_SUBSANACION = (
    _REFERENCIA + _PALABRAS_DE_TITULO + r"subsanaci",
    r"(?m)^[ \t]*(?:(?:escrito|memorial)\s+(?:de\s+)?)?(?:subsanaci|correccion\s+de\s+la\s+(?:accion|tutela))",
)
_SUBSANA = re.compile(
    r"\b(?:subsano|subsanamos|(?:me\s+permito|nos\s+permitimos|vengo\s+a|procedo\s+a|procedemos\s+a)\s+(?:\w+\s+){0,2}?subsanar)\b"
    r"|\b(?:cumplimiento|atenci[oó]n|respuesta)\s+(?:al|del|a\s+lo\s+(?:ordenado|dispuesto)\s+en\s+el)\s+auto\b[^.]{0,200}?\binadmit\w+",
    re.I,
)
_ADJUNTA_SUBSANACION = re.compile(r"\b(?:adjunto|anexo|allego|allegamos|remito)\s+(?:\w+\s+){0,3}?subsanaci\w+", re.I)


def _subsana(v: _Vista, asunto: str, asunto_ini: int, ini: int, fin: int) -> str | None:
    """Evidencia de que un correo de quien no es el juzgado subsana la tutela tras un auto inadmisorio; None si no."""
    if re.search(r"contest|descargos|informe", asunto):
        return None
    if m := re.search(r"subsan|inadmi", asunto):
        return v.cita_rango(max(0, asunto_ini + m.start() - 20), asunto_ini + m.end() + 60)
    if (m := _ADJUNTA_SUBSANACION.search(v.original, ini, fin)) or (
        (m := _SUBSANA.search(v.original, ini, fin)) and _INADMISION.search(v.f, ini, ini + 3000)
    ):
        return v.cita_rango(m.start(), m.end() + 40)
    return None


def _subsanacion(v: _Vista) -> re.Match | None:
    if v.autoria == "juzgado" or _titulo_de_otra_pieza(v):
        return None
    for patron in _TITULOS_DE_SUBSANACION:
        if m := re.compile(patron).search(v.g, 0, 700):
            return m
    if m := _ADJUNTA_SUBSANACION.search(v.original, 0, ENCABEZADO):
        return m
    if (m := _SUBSANA.search(v.original, 0, ENCABEZADO)) and _INADMISION.search(v.f, 0, 3 * ENCABEZADO):
        return m
    return None


def _escrito_tutela(v: _Vista) -> re.Match | None:
    return _escrito(v)[0]


def _escrito(v: _Vista) -> tuple[re.Match | None, str | None]:
    titulo = v.buscar(_TITULO_DE_TUTELA, ENCABEZADO)
    if not titulo:
        return None, None
    if not (
        v.buscar(r"\(?\s*reparto\s*\)?", ENCABEZADO)
        or (
            v.buscar(r"\bhechos\b", 8000)
            and v.buscar(r"pretension|solicito|pido\s+(?:al|a\s+su)|petitum|juramento", 12000)
        )
    ):
        return None, None
    if otra := _titulo_de_otra_pieza(v):
        return None, f"su encabezado es el de otra pieza («{v.cita_rango(otra.start(), otra.end() + 20)}»)"
    if radicado := _RADICADO.search(v.original[:ENCABEZADO]):
        return None, f"ya trae un radicado ({' '.join(radicado.group().split())}), que un escrito de tutela todavía no tiene"
    if referencia := v.tutela_ya_radicada:
        quien = f" y {v.respuesta.rasgo}" if v.respuesta else ""
        return None, f"su referencia cita el radicado de una tutela ya en trámite («{referencia}»), que un escrito de tutela todavía no tiene, y no dice presentarla{quien}"
    return titulo, None


def _motivo_impugnacion(v: _Vista) -> str | None:
    if not _IMPUG.search(v.f, 0, ENCABEZADO):
        return None
    if v.autoria == "juzgado":
        return "parece una providencia del juzgado (membrete o «Notifíquese y cúmplase»), no un escrito de una parte"
    return "menciona la impugnación pero no la interpone: no trae un verbo como «impugno» ni un título de impugnación"


def candidato(doc: Doc, rol: Rol) -> str | None:
    """Por qué un documento se parece a la pieza `rol` pero las reglas no lo aceptaron como tal (None si no se le parece)."""
    v = _vista(doc)
    if not v.original.strip():
        return None
    if rol == "fallo_a_quo":
        return _fallo(v)[1]
    if rol == "escrito_tutela":
        return _escrito(v)[1]
    if rol == "impugnacion":
        return _motivo_impugnacion(v)
    return None


def miles(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def largo_visible(doc: Doc) -> int:
    return len(_vista(doc).original)


def remitente(doc: Doc) -> str | None:
    c = _vista(doc).correo
    return c.remitente_original or None if c else None


_PISTAS_NOMBRE: tuple[tuple[str, Rol], ...] = (
    (r"actareparto", "acta_reparto_1a"),
    (r"escritotutela|demandatutela", "escrito_tutela"),
    (r"concede", "auto_concede_impugnacion"),
    (r"impugn|apelaci", "impugnacion"),
    (r"subsan", "subsanacion"),
    (r"inadmi", "auto_inadmisorio"),
    (r"admi|avoca", "auto_admisorio"),
    (r"vincula", "auto_vinculacion"),
    (r"fallo|sentencia", "fallo_a_quo"),
    (r"notifica", "notificacion"),
    (r"respuesta|contestacion", "contestacion"),
    (r"indice", "indice"),
)


def _por_nombre(nombre: str) -> tuple[Rol, str] | None:
    n = re.sub(r"[^a-z0-9]", "", plano(nombre.rsplit(".", 1)[0]))
    for patron, rol in _PISTAS_NOMBRE:
        if re.search(patron, n):
            if rol == "acta_reparto_1a" and re.search(
                r"impugn|segunda|cto|circuito", n
            ):
                rol = "acta_reparto_2a"
            return rol, f"Nombre del archivo: {nombre}"[:MAX_EVIDENCIA]
    return None


_VENTANA_OFICIO = 4000
_PAGINAS_CON_TITULO = 4
_VENTANA_TITULO = 800
_VERBO_DE_RESPUESTA = (
    r"(?:adjunt\w+|remit\w+|allego|allegamos|anexo|anexamos|aporto|aportamos|envio|enviamos|dar(?:le)?|damos|doy|dando"
    r"|presento|presentamos|emito|emitimos|(?:me|nos)\s+permit\w+|procedo\s+a|procedemos\s+a)"
)
_OBJETO_DE_RESPUESTA = (
    r"(?:a|al|de|del|frente\s+a)\s+(?:la\s+|el\s+|esta\s+)?(?:presente\s+|referida\s+)?"
    r"(?:accion\s+(?:constitucional\s+)?(?:de\s+)?(?:tutela|amparo)|tutela|requerimiento|auto\s+(?:admisorio|de\s+vinculacion)|notificacion)"
)
_PISTAS_DE_OFICIO: tuple[tuple[str, str], ...] = (
    (
        "Oficio que da respuesta a la tutela",
        rf"(?<!\bno )\b{_VERBO_DE_RESPUESTA}\s+(?:[\w,]+\s+){{0,4}}?(?:respuesta|contestaci\w+|descargos)\s+{_OBJETO_DE_RESPUESTA}",
    ),
    ("Informe de la accionada", r"(?<!\bno )\b(?:rind\w+|rendimos|rendir)\s+(?:[\w,]+\s+){0,3}?informe\b"),
    (
        "Oficio que contesta la tutela",
        r"(?<!\bno )\b(?:contestar|descorrer)\s+(?:[\w,]+\s+){0,3}?(?:la\s+)?(?:accion\s+(?:constitucional\s+)?(?:de\s+)?)?tutela",
    ),
    (
        "Oposición a las pretensiones",
        r"\b(?:me|nos)\s+opon\w+\s+(?:\w+\s+){0,3}?(?:las|todas\s+las|cada\s+una\s+de\s+las)\s+pretensiones",
    ),
    ("Falta de legitimación por pasiva", r"\blegitimacion\s+(?:de\s+)?(?:la\s+)?(?:en\s+la\s+)?causa\s+por\s+pasiva"),
)
_TITULO_DE_CONTESTACION = re.compile(
    r"(?m)^[ \t]*(?:escrito\s+de\s+|memorial\s+de\s+)?(?:(?:contestaci\w+|descargos)(?![^\n]{0,60}\b(?:peticion|solicitud|queja|reclamo|pqr))"
    r"|respuesta(?:\s+(?:a|de)\s+(?:la\s+)?(?:presente\s+)?(?:accion|tutela)|\s+a\s+los\s+hechos|(?=[ \t]*[:.]?[ \t]*$))"
    r"|pronunciamiento\s+(?:frente|respecto|sobre)\s+(?:a\s+)?(?:los\s+)?hechos)"
)


def _pagina_de(v: _Vista, posicion: int) -> int:
    return bisect_right(v.limites, posicion) + 1 if v.limites else 1


def _oficio_de_contestacion(v: _Vista) -> tuple[str, int, re.Match] | None:
    """Rasgo de que el documento es la respuesta de una accionada aunque su comienzo sea un oficio remisorio.

    Mira los primeros 4.000 caracteres (no solo los 700 que ocupan el radicado, el destinatario y la identificación de
    la apoderada en un oficio) y el comienzo de las primeras páginas, donde empieza la contestación propiamente dicha.
    Devuelve el rasgo, la página donde está y la coincidencia."""
    ventanas = [(0, _VENTANA_OFICIO)]
    for k in range(1, min(_PAGINAS_CON_TITULO, len(v.limites))):
        ventanas.append((v.limites[k - 1], v.limites[k - 1] + _VENTANA_TITULO))
    for a, b in ventanas:
        if m := _TITULO_DE_CONTESTACION.search(v.g, a, b):
            return "Título de contestación", _pagina_de(v, m.start()), m
    for rasgo, patron in _PISTAS_DE_OFICIO:
        if m := re.compile(patron).search(v.f, 0, _VENTANA_OFICIO):
            return rasgo, _pagina_de(v, m.start()), m
    return None


_NOMBRE_DE_ANEXO = re.compile(r"anexo|poder|certificad|cedula|soporte|prueba|adjunto")


def _nombre_dice_contestacion(nombre: str) -> bool:
    """El nombre del archivo dice «Respuesta» o «Contestación» y no lo presenta como un anexo suyo («RespuestaAnexo3», «Poder»)."""
    pista = _por_nombre(nombre)
    return pista is not None and pista[0] == "contestacion" and not _NOMBRE_DE_ANEXO.search(plano(nombre))


def _evidencia_contestacion(v: _Vista, nombre: str, pista: tuple[str, int, re.Match] | None) -> str:
    por_nombre = f"El nombre del archivo ({nombre}) también lo indica." if _nombre_dice_contestacion(nombre) else ""
    if pista is None:
        return f"Nombre del archivo: {nombre}; el texto no trae rasgos de otro rol."
    rasgo, pagina, m = pista
    cita = v.cita_rango(m.start(), m.end() + 40)[:100]
    return f"{rasgo} (p. {pagina}): «{cita}». {por_nombre}".strip()


def clasificar(doc: Doc) -> tuple[Rol, str]:
    v = _vista(doc)
    if not v.original.strip():
        return _por_nombre(doc.nombre) or ("otro", EVIDENCIA_SIN_TEXTO)
    if (r := _acta(v)) is not None:
        return r
    if v.buscar(r"indice\s+del\s+expediente|indice\s+electronico", 700):
        return "indice", v.cita(
            v.buscar(r"indice\s+(?:del\s+expediente|electronico)", 700)
        )
    if v.correo is not None:
        return _clasificar_correo(v, v.correo)
    if re.search(
        r"outlook|bandeja\s+de\s+entrada|elementos\s+enviados|gmail\s+-", v.f[:500]
    ):
        asunto = v.f[: max(v.f.find("desde"), 0) or 500]
        if (
            (hallado := _IMPUG.search(asunto))
            and not _OTRO_TRAMITE.search(asunto)
            and _DOMINIO_JUZGADO not in v.f[:900]
        ):
            return "impugnacion", v.cita(hallado)
        return ("notificacion" if "notific" in v.f[:900] else "correo"), v.cita(
            re.search(
                r"outlook|bandeja\s+de\s+entrada|elementos\s+enviados|gmail\s+-",
                v.f[:500],
            )
        )
    if (m := _impugnacion_escrito(v)) is not None:
        return "impugnacion", v.cita(m)
    if (m := _concede(v)) is not None:
        return "auto_concede_impugnacion", v.cita(m)
    if (m := _sentencia(v)) is not None:
        return "fallo_a_quo", v.cita(m)
    if (r := _auto_inicial(v)) is not None:
        if r[0] in ("auto_admisorio", "auto_vinculacion"):
            pista = _por_nombre(doc.nombre)
            if pista and pista[0] in ("auto_admisorio", "auto_vinculacion"):
                return pista[0], r[1]
        return r
    if (m := _subsanacion(v)) is not None:
        return "subsanacion", v.cita(m)
    if (m := _escrito_tutela(v)) is not None:
        return "escrito_tutela", v.cita(m)
    if (r := v.respuesta) is not None:
        return "contestacion", r.evidencia
    if (
        m := v.buscar(r"contestaci\w+|\brespuesta\b|descargos|rinde\s+informe", 700)
    ) is not None and v.autoria == "parte":
        return "contestacion", v.cita(m)
    if v.autoria != "juzgado" and (pista := _oficio_de_contestacion(v)) is not None:
        return "contestacion", _evidencia_contestacion(v, doc.nombre, pista)
    if (m := v.buscar(r"\bmemorial\b", ENCABEZADO)) is not None:
        return "memorial", v.cita(m)
    if v.autoria != "juzgado" and _nombre_dice_contestacion(doc.nombre):
        return "contestacion", _evidencia_contestacion(v, doc.nombre, None)
    return "otro", EVIDENCIA_SIN_ROL


def texto_cabecera(d: Doc) -> str:
    if d.nombre.lower().endswith(".docx"):
        return "\n".join(p.texto for p in d.paginas)[:CABECERA_DOCX]
    return "\n".join(p.texto for p in d.paginas[:2])


def _cabecera_cuis(d: Doc) -> list[str]:
    return list(Counter(extraer_cuis(texto_cabecera(d))))


def _fallo_de_otro_radicado(d: Doc, prefijo: str) -> list[str]:
    cuis = _cabecera_cuis(d)
    if cuis and not any(c.startswith(prefijo) for c in cuis) and not menciona_radicado(texto_cabecera(d), prefijo):
        return cuis
    return []


def _elegir_fallo(
    fallos: list[Doc], prefijo: str | None, fecha_de: Callable[[Doc], str | None] | None
) -> tuple[Doc, str]:
    """El fallo que se conserva entre varios y por qué (el motivo va a la evidencia de los otros).

    Primero manda lo que dice el expediente del fallo (su CUI es el del caso, no es del Circuito, es de un juzgado
    municipal); entre los que empatan, la fecha de su encabezado: el más reciente es el vigente, p. ej. el dictado tras
    una nulidad. Sin fechas legibles en todos, el que tiene más páginas y, a igualdad, el primero por orden de archivo."""

    def clave(d: Doc) -> tuple[bool, bool, bool]:
        cabeza = plano(texto_cabecera(d)[:1500])
        circuito = re.search(r"penal\s+del\s+circuito|juzgado[^.\n]{0,40}circuito", cabeza)
        return (
            prefijo is not None and any(c.startswith(prefijo) for c in _cabecera_cuis(d)),
            circuito is None,
            re.search(r"penal\s+municipal", cabeza) is not None,
        )

    mejor = max(clave(d) for d in fallos)
    finalistas = [d for d in fallos if clave(d) == mejor]
    motivo = "por su radicado y su juzgado" if len(finalistas) < len(fallos) else "por tener más páginas"
    if len(finalistas) > 1 and fecha_de is not None:
        fechas = {d.doc_id: fecha_de(d) for d in finalistas}
        if all(fechas.values()) and len(set(fechas.values())) > 1:
            reciente = max(fechas.values())
            finalistas = [d for d in finalistas if fechas[d.doc_id] == reciente]
            motivo = "por ser el más reciente"
    return max(finalistas, key=lambda d: len(d.paginas)), motivo


def resolver_caso(
    docs: list[Doc], prefijo: str | None, fecha_de: Callable[[Doc], str | None] | None = None
) -> None:
    """Deja un solo fallo y una sola acta de impugnación vigentes.

    Un fallo con el CUI de otro radicado solo se descarta si hay otro fallo del caso que lo sustituya: si es el único
    candidato (el CUI del encabezado pudo escribirse mal) se conserva y la ingesta avisa «sus CUIs no corresponden al
    caso; revisar», como con la impugnación. `fecha_de` lee la fecha del encabezado de un fallo."""
    fallos = [d for d in docs if d.rol == "fallo_a_quo"]
    if prefijo is not None:
        ajenos = {d.doc_id: cuis for d in fallos if (cuis := _fallo_de_otro_radicado(d, prefijo))}
        if len(ajenos) < len(fallos):
            for d in fallos:
                if d.doc_id in ajenos:
                    d.rol_si_es_del_caso = d.rol
                    d.rol, d.evidencia = (
                        "otro",
                        f"Sentencia de otro radicado ({', '.join(ajenos[d.doc_id])}); hay otra del caso."[:MAX_EVIDENCIA],
                    )
    fallos = [d for d in docs if d.rol == "fallo_a_quo"]
    if len(fallos) > 1:
        elegido, motivo = _elegir_fallo(fallos, prefijo, fecha_de)
        for d in fallos:
            if d is not elegido:
                d.rol, d.evidencia = (
                    "otro",
                    f"Otra sentencia del mismo caso; se conserva {elegido.doc_id} {motivo}."[:MAX_EVIDENCIA],
                )
    actas = [d for d in docs if d.rol == "acta_reparto_2a"]
    for d in actas[:-1]:
        d.rol, d.evidencia = (
            "otro",
            f"Acta de impugnación anterior a {actas[-1].doc_id}; la última es la vigente."[
                :MAX_EVIDENCIA
            ],
        )
