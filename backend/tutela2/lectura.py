from __future__ import annotations

import re
import unicodedata

from tutela2.citas import RE_SENTENCIA, normalizar_texto
from tutela2.letras import letras_a_numero, numero_a_letras
from tutela2.normas import _TIPO

_ORDINAL = "º°ª"
_SEPARADORES = r"[\s,./\-]*"

_MESES = {
    "enero": 1, "ene": 1, "febrero": 2, "feb": 2, "marzo": 3, "mar": 3, "abril": 4, "abr": 4,
    "mayo": 5, "may": 5, "junio": 6, "jun": 6, "julio": 7, "jul": 7, "agosto": 8, "ago": 8,
    "septiembre": 9, "setiembre": 9, "sept": 9, "sep": 9, "octubre": 10, "oct": 10,
    "noviembre": 11, "nov": 11, "diciembre": 12, "dic": 12,
}


def plegar(texto: str) -> str:
    """Minúsculas y sin tildes; conserva la puntuación y los signos ordinales (º, °, ª)."""
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if not unicodedata.combining(c))


def entero_en_letras(palabras: str) -> int | None:
    t = " ".join(plegar(palabras).split())
    total = 0
    for patron, factor, solo_singular in ((r"millon|millones", 10**6, True), (r"mil", 1000, False)):
        m = re.match(rf"^(?:(.+?)\s+)?({patron})\b\s*(.*)$", t)
        if m:
            if m.group(1):
                n = letras_a_numero(m.group(1))
            else:
                n = None if solo_singular and m.group(2) == "millones" else 1
            if n is None:
                return None
            total += n * factor
            t = m.group(3)
    if t:
        n = letras_a_numero(t)
        if n is None:
            return None
        total += n
    return total or None


_MILES_CON_APOSTROFO = re.compile(r"(?<=\d)['’‘´`ʼ](?=\d{3}(?!\d))")


def normalizar_miles(texto: str) -> str:
    """«1'800.000» y «1’800.000» pasan a «1.800.000»: el apóstrofo separa los millones en muchos documentos."""
    return _MILES_CON_APOSTROFO.sub(".", texto)


_NUMERO = re.compile(r"(?<![\d.,])\d{1,3}(?:[.,]\d{3})+(?!\d)|(?<![\d.,])\d{6,}(?!\d)")
_ANTES_DE_UN_MONTO = re.compile(r"\$\s*$")
_DESPUES_DE_UN_MONTO = re.compile(r"\s*(?:pesos|cop\b|m/?cte|mcte|m\.l\.)", re.I)
_MONTO_EN_LETRAS = re.compile(r"((?:[a-záéíóúñ]+\s+){1,9}?)(?:de\s+)?pesos\b", re.I)


def montos_en_letras(texto: str) -> set[str]:
    plano = " ".join(texto.split())
    montos = set()
    for m in _MONTO_EN_LETRAS.finditer(plano):
        palabras = m.group(1).split()
        for k in range(len(palabras)):
            n = entero_en_letras(" ".join(palabras[k:]))
            if n is not None:
                if n >= 100_000:
                    montos.add(str(n))
                break
    return montos


def numeros_largos(texto: str) -> dict[str, bool]:
    """Cada número de 6 o más dígitos (o con separadores de miles) con sus cifras sin separadores; el valor dice si
    alguna de sus menciones es un monto en pesos (con «$» antes o «pesos» después) y no un identificador."""
    texto = normalizar_miles(texto)
    halladas: dict[str, bool] = {}
    for m in _NUMERO.finditer(texto):
        n = re.sub(r"\D", "", m.group())
        if len(n) < 6:
            continue
        es_monto = bool(
            _ANTES_DE_UN_MONTO.search(texto[max(0, m.start() - 4) : m.start()])
            or _DESPUES_DE_UN_MONTO.match(texto, m.end())
        )
        halladas[n] = halladas.get(n, False) or es_monto
    for n in montos_en_letras(texto):
        halladas[n] = True
    return halladas


_NUMERO_DE_NORMA = (
    rf"(?P<tipo>{_TIPO}(?:\s+(?:externa|interna|conjunta|[uú]nica))?)\s+(?:(?:No\.?|N\.º|N°|número)\s*)?"
    r"(?P<num>[A-Z]{0,8}\d+(?:[-.]\d+)*)"
)
_REFERENCIA_A_NORMA = re.compile(
    _NUMERO_DE_NORMA + r"\s*(?:de|del|/)\s*(?:"
    r"\d{1,2}\s+de\s+[a-záéíóúñ]+(?:\s+de|\s*[,/])?\s*"
    r"|[a-záéíóúñ]+\s+\d{1,2}\s*,?\s*(?:de\s+)?"
    r"|\d{1,2}\s*[/\-.]\s*\d{1,2}\s*[/\-.]\s*"
    r")?(?P<anio>\d{4}|(?<=[/\-.])\d{2}(?!\d))",
    re.I,
)
_MENCION_DE_NORMA = re.compile(_NUMERO_DE_NORMA, re.I)
_TIPOS_DE_NORMA_GENERAL = {"ley", "decreto"}


def _clave_de_norma(m: re.Match[str]) -> tuple[str, str]:
    tipo = re.split(r"[\s-]+", plegar(m["tipo"]))[0]
    return tipo, re.sub(r"[.\s\-]", "", m["num"]).upper().lstrip("0")


def normas_del_caso(texto: str) -> frozenset[tuple[str, str]]:
    """(tipo, número) de las normas de un texto cuya fecha puede ser un dato del caso y no solo de la norma: toda
    resolución, acuerdo o circular que cite (suelen ser actos de las partes, de cualquier forma que se escriba su fecha) y
    toda norma, de cualquier tipo, que el texto fecha por completo («Resolución 0452 del 05/10/2026»). Una ley o un decreto
    citados solo por su número o su año («Decreto 2591 de 1991») no entran: su fecha es de la norma y no la dice el caso."""
    claves = {
        k
        for k in (_clave_de_norma(m) for m in _MENCION_DE_NORMA.finditer(texto))
        if k[0] not in _TIPOS_DE_NORMA_GENERAL
    }
    claves |= {_clave_de_norma(m) for m in _REFERENCIA_A_NORMA.finditer(texto) if fechas(m.group())}
    return frozenset(claves)


def sin_normas(texto: str, conservar: frozenset[tuple[str, str]] | set[tuple[str, str]] = frozenset()) -> str:
    """Quita del texto las referencias a normas (número, año y fecha de la norma), que no son datos del caso, salvo las
    de `conservar` (`normas_del_caso` de los documentos): esas pueden ser un acto del caso y su fecha se comprueba."""
    return _REFERENCIA_A_NORMA.sub(lambda m: m.group() if _clave_de_norma(m) in conservar else " ", texto)


_DIAS_EN_LETRAS = "|".join(
    p.replace(" ", r"\s+")
    for p in sorted({plegar(numero_a_letras(n)) for n in range(1, 32)} | {"primero"}, key=len, reverse=True)
)
_MES = "(" + "|".join(sorted(_MESES, key=len, reverse=True)) + ")"
_MES_SUELTO = re.compile(rf"(?<![a-z]){_MES}(?![a-z])")
_DIA_ANTES_DEL_MES = re.compile(
    rf"(?:(?<![a-z])(?P<letras>{_DIAS_EN_LETRAS})(?![a-z])\s*(?:\(\s*(?P<parentesis>\d{{1,2}})\s*[{_ORDINAL}]?\s*\))?"
    rf"|(?<![\d.,])(?P<cifras>\d{{1,2}})[{_ORDINAL}]?\s*\)?)"
    rf"\s*(?:(?:dias?\s+)?del\s+mes\s+)?(?:(?:de|del)\s+)?{_SEPARADORES}$"
)
_DIA_DESPUES_DEL_MES = re.compile(
    rf"{_SEPARADORES}(?:(?P<cifras>\d{{1,2}})(?!\d)[{_ORDINAL}]?"
    rf"|(?<![a-z])(?P<letras>{_DIAS_EN_LETRAS})(?![a-z])\s*(?:\(\s*(?P<parentesis>\d{{1,2}})\s*\))?)"
)
_ANIO_DESPUES_DEL_MES = re.compile(
    rf"{_SEPARADORES}(?:(?:de|del)\s+)?(?:ano\s+)?"
    r"(?:(?P<cifras>\d{4}|\d\.\d{3})(?!\d)|(?P<letras>(?:[a-z]+\s+){0,8}[a-z]+)(?:\s*\(\s*(?P<entre_parentesis>\d{4})\s*\))?)"
)
_FECHA_NUMERICA = re.compile(r"(?<![\d/.\-])(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})(?!\d)")
_FECHA_NUMERICA_CORTA = re.compile(r"(?<![\d/.\-])(\d{1,2})[/\-](\d{1,2})[/\-](\d{2})(?!\d)(?![/\-.]\d)")
_FECHA_ISO = re.compile(r"(?<![\d\-/.])(\d{4})([-/.])(\d{2})([-/.])(\d{2})(?!\d)")


def _dia(m: re.Match[str]) -> int | None:
    if m["cifras"]:
        return int(m["cifras"])
    if m["parentesis"]:
        return int(m["parentesis"])
    return letras_a_numero(m["letras"])


def _anio_en_letras(texto: str) -> int | None:
    palabras = texto.split()
    for k in range(len(palabras), 0, -1):
        n = entero_en_letras(" ".join(palabras[:k]))
        if n is not None and 1900 <= n <= 2100:
            return n
    return None


def _anio(der: str) -> int | None:
    m = _ANIO_DESPUES_DEL_MES.match(der)
    if m is None:
        return None
    if m["cifras"]:
        return int(m["cifras"].replace(".", ""))
    if m["entre_parentesis"]:
        return int(m["entre_parentesis"])
    return _anio_en_letras(m["letras"])


def _anio_de_dos_cifras(dos: str) -> int:
    v = int(dos)
    return 1900 + v if v >= 92 else 2000 + v


def _fechas_con_mes(t: str) -> set[tuple[int, int, int]]:
    halladas = set()
    for m in _MES_SUELTO.finditer(t):
        mes = _MESES[m.group(1)]
        izq, der = t[max(0, m.start() - 80) : m.start()], t[m.end() : m.end() + 100]
        antes = _DIA_ANTES_DEL_MES.search(izq)
        if antes:
            dia, anio = _dia(antes), _anio(der)
        else:
            despues = _DIA_DESPUES_DEL_MES.match(der)
            dia = _dia(despues) if despues else None
            anio = _anio(der[despues.end() :]) if despues else None
        if dia is not None and anio is not None:
            halladas.add((anio, mes, dia))
    return halladas


def fechas(texto: str) -> set[tuple[int, int, int]]:
    """(año, mes, día) de cada fecha del texto en cualquiera de las formas usuales: «5/10/2026», «05/10/26»,
    «2026-10-05», «2026.10.05», «5 de octubre de 2026», «5 de octubre, 2026», «octubre 5, 2026», «05-oct-2026»,
    «5 de octubre del año 2026», «cinco (5) de octubre de dos mil veintiséis», «treinta de octubre de 2026» y
    «a los cinco (5) días del mes de octubre de dos mil veintiséis (2026)». Las de día o mes imposibles se devuelven
    tal cual (el llamador las reporta); las de año de dos cifras solo si son válidas."""
    t = plegar(texto)
    halladas = {(int(a), int(m), int(d)) for d, m, a in _FECHA_NUMERICA.findall(t)}
    for a, sep1, m, sep2, d in _FECHA_ISO.findall(t):
        if "." not in (sep1, sep2) or (1 <= int(m) <= 12 and 1 <= int(d) <= 31):
            halladas.add((int(a), int(m), int(d)))
    for d, m, a in _FECHA_NUMERICA_CORTA.findall(t):
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31:
            halladas.add((_anio_de_dos_cifras(a), int(m), int(d)))
    return halladas | _fechas_con_mes(t)


_SUFIJOS_SOCIETARIOS = {"sas", "sa", "ltda", "esp"}
_INSTITUCIONES_NACIONALES = (
    "superintendencia", "ministerio", "fiscalia general de la nacion", "defensoria del pueblo",
    "procuraduria general de la nacion", "contraloria general de la republica", "registraduria nacional del estado civil",
    "consejo nacional electoral", "corte suprema de justicia", "corte constitucional", "consejo de estado",
    "consejo superior de la judicatura", "comision nacional del servicio civil", "presidencia de la republica",
    "congreso de la republica", "instituto nacional", "agencia nacional", "unidad nacional", "policia nacional",
    "ejercito nacional", "armada nacional", "fuerza aerea colombiana", "instituto colombiano de bienestar familiar",
    "banco de la republica", "direccion de impuestos y aduanas nacionales", "administradora colombiana de pensiones",
    "unidad para la atencion y reparacion integral a las victimas",
)


def patron_de_nombre(nombre: str) -> re.Pattern[str] | None:
    """Expresión que halla el nombre en `normalizar_texto(texto, False)`; None si tiene menos de dos palabras comparables.
    Se ignoran los sufijos societarios; las palabras de una letra (iniciales, «y») son opcionales en el texto."""
    palabras = [p for p in normalizar_texto(nombre, False).split() if p not in _SUFIJOS_SOCIETARIOS]
    while palabras and len(palabras[0]) == 1:
        palabras.pop(0)
    if sum(len(p) > 1 for p in palabras) < 2:
        return None
    partes = [re.escape(palabras[0])]
    for p in palabras[1:]:
        partes.append(rf"\s+{re.escape(p)}" if len(p) > 1 else rf"(?:\s+{re.escape(p)})?")
    return re.compile(r"(?<![a-z0-9ñ])" + "".join(partes) + r"(?![a-z0-9ñ])")


def es_institucion_nacional(nombre: str) -> bool:
    n = normalizar_texto(nombre, False)
    return any(n == i or n.startswith(i + " ") for i in _INSTITUCIONES_NACIONALES)


_SIGLA_SIN_ANIO = re.compile(r"(?<![\w\-‑–/.])(SU|T|C)[-‑–](\d{3,4})(?![\dA-Za-z/]|[-‑–.]\w)")
_PRESENTADA_COMO_SENTENCIA = re.compile(
    r"(?:\b(?:sentencias?|providencias?|fallos?|jurisprudencia|corte\s+constitucional)\b[^\n.;]{0,25}|\b(?:la|las)\s+)$", re.I
)


def _siglas_sin_anio(texto: str, presentadas_como_sentencia: bool) -> set[tuple[str, int]]:
    sin_sentencias = RE_SENTENCIA.sub(" ", texto)
    return {
        (m.group(1), int(m.group(2)))
        for m in _SIGLA_SIN_ANIO.finditer(sin_sentencias)
        if bool(_PRESENTADA_COMO_SENTENCIA.search(sin_sentencias[max(0, m.start() - 40) : m.start()])) == presentadas_como_sentencia
    }


def siglas_sin_anio(texto: str) -> set[tuple[str, int]]:
    """(prefijo, número) de las siglas T-, C- y SU- sin año que no son parte de un código más largo («T-2026-00123»)."""
    return {(t, int(n)) for t, n in _SIGLA_SIN_ANIO.findall(RE_SENTENCIA.sub(" ", texto))}


def siglas_de_codigo(texto: str) -> set[tuple[str, int]]:
    """Las siglas sin año de un texto que no se presentan como una sentencia («diagnóstico C-349», «formulario SU-1234»):
    el mismo código en el texto del modelo no es una sentencia mencionada sin año."""
    return _siglas_sin_anio(texto, False)


def siglas_presentadas_como_sentencia(texto: str) -> set[tuple[str, int]]:
    """Las siglas sin año que el texto presenta como una sentencia («la sentencia C-349», «según la C-349»): un código con
    el mismo número en el expediente no las excusa."""
    return _siglas_sin_anio(texto, True)
