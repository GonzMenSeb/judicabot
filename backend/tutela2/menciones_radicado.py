from __future__ import annotations

import re
from typing import Literal, NamedTuple

Forma = Literal["corto", "cui"]

_CUI = re.compile(r"(?<!\d)(?<!\d[ \-])(?:\d[ \-]?){22}\d(?!\d)(?![ \-]\d)")
_RAYA = r"[\-–—/]"
_CORTO = re.compile(
    rf"(?<![\d/])(?<!\d[\-–—])(?<!\d[\-–—] )(20\d{{2}})(?P<sep> ?{_RAYA} ?| )(\d{{5}})"
    rf"(?:(?: ?[\-–—] ?| )?0[01])?(?![\d/\-–—])"
)
_ROTULO = re.compile(
    r"\b(?:radicad[oa]s?|radicaci[oó]n|rad|expediente|exp|proceso|tutela|cui|referencia|ref)\b\.?"
    r"(?:\s*(?:n[uú]mero|n[oº°]?|nro|num)\b\.?)?\s*[:#.\-–—]?\s*$",
    re.I,
)
_VENTANA_ROTULO = 40
_CERO_ANCHO = "\u200b"


class Mencion(NamedTuple):
    """Un radicado que nombra un texto: dónde (`inicio:fin`, sobre el texto tal cual), de qué forma, con qué rótulo y cuál es.

    `etiqueta` es el rótulo que lo antecede tal como está escrito («Rad. No», «Radicado», «Expediente»), vacío si va suelto.
    `clave` es lo que sirve para comparar: los 23 dígitos si es un CUI y «AAAA-NNNNN» si es un radicado corto."""

    inicio: int
    fin: int
    forma: Forma
    etiqueta: str
    clave: str

    @property
    def anio_y_consecutivo(self) -> str:
        """«AAAA-NNNNN»: lo que un CUI y un radicado corto del mismo proceso tienen en común."""
        return f"{self.clave[12:16]}-{self.clave[16:21]}" if self.forma == "cui" else self.clave


def _etiqueta(texto: str, inicio: int) -> str:
    m = _ROTULO.search(texto[max(0, inicio - _VENTANA_ROTULO) : inicio])
    return " ".join(m.group().split()).rstrip(" :#-–—") if m else ""


def menciones(texto: str) -> list[Mencion]:
    """Los radicados que nombra `texto`, en el orden en que aparecen: CUIs de 23 dígitos (con o sin separadores) y
    radicados cortos «AAAA-NNNNN» («Rad. 2027-00987», «Radicado: 2027-00987-00», «RAD 2027/00987»).

    Con un espacio como único separador («Expediente No. 2027 00987») solo vale si lo antecede un rótulo; sin él sería
    demasiado fácil confundirlo con dos números sueltos. Un CUI incompleto, una fecha («2027-09-28») y los dígitos de un
    CUI no son radicados cortos."""
    original = texto
    posiciones = [i for i, c in enumerate(texto) if c != _CERO_ANCHO]
    texto = texto.replace(_CERO_ANCHO, "")
    halladas: list[Mencion] = []
    partes, pos = [], 0
    for m in _CUI.finditer(texto):
        halladas.append(Mencion(m.start(), m.end(), "cui", _etiqueta(texto, m.start()), re.sub(r"\D", "", m.group())))
        partes += [texto[pos : m.start()], " " * (m.end() - m.start())]
        pos = m.end()
    partes.append(texto[pos:])
    for m in _CORTO.finditer("".join(partes)):
        etiqueta = _etiqueta(texto, m.start())
        if m["sep"] == " " and not etiqueta:
            continue
        halladas.append(Mencion(m.start(), m.end(), "corto", etiqueta, f"{m.group(1)}-{m.group(3)}"))
    if len(texto) == len(original):
        return sorted(halladas)
    return sorted(m._replace(inicio=posiciones[m.inicio], fin=posiciones[m.fin - 1] + 1) for m in halladas)
