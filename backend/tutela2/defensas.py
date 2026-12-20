"""Las tesis de las demás partes, sin nombres, para que las consideraciones (V) expongan doctrina que sirva a cualquiera de las dos.

V se redactaba viendo solo los reparos del impugnante y la doctrina salía inclinada hacia su tesis. Este módulo arma, con las
contestaciones ya leídas, la síntesis que se le entrega al modelo: sin nombres de partes ni radicados, porque V no puede
contener datos del caso (`lint.guardia_p3` bloquea los que se cuelen)."""

from __future__ import annotations

import re

from tutela2 import lectura
from tutela2.citas import normalizar_texto
from tutela2.models import AperturaLLM, Contestacion, Metadatos

MAX_PALABRAS_DEFENSA = 250
MIN_LETRAS_NOMBRE_UNICO = 6
_SUFIJOS_SOCIETARIOS = {"sas", "sa", "ltda", "esp"}
OMITIDO = "[dato omitido]"
SIN_DEFENSAS = (
    "Ninguna: las accionadas y vinculadas guardaron silencio o no contestaron. Expón igualmente, para cada reparo, las reglas "
    "que sostendrían la tesis contraria a la del impugnante."
)

_VOCALES = {"a": "aáàäâ", "e": "eéèëê", "i": "iíìïî", "o": "oóòöô", "u": "uúùüû"}
_SUFIJO_SOCIETARIO = r"[\s,]+(?:s\.?\s?a\.?\s?s\.?|s\.?\s?a\.?|ltda\.?|e\.?\s?s\.?\s?p\.?)"
_RADICADO = re.compile(r"(?<!\d)\d(?:[ \-]?\d){22}(?!\d)")
_NUMERO_LARGO = re.compile(r"(?<![\d.])\d[\d.]{6,}\d(?![\d.])")


def _palabra(p: str) -> str:
    return "".join(f"[{_VOCALES[c]}]" if c in _VOCALES else re.escape(c) for c in p)


def _patron_del_nombre(nombre: str) -> re.Pattern[str] | None:
    palabras = [p for p in normalizar_texto(nombre or "", False).split() if p not in _SUFIJOS_SOCIETARIOS and len(p) > 1]
    if len(palabras) == 1 and len(palabras[0]) < MIN_LETRAS_NOMBRE_UNICO:
        return None
    if not palabras:
        return None
    nombre_en_texto = r"[\W_]+".join(_palabra(p) for p in palabras)
    return re.compile(rf"(?<!\w)(?:(?:el|la|los|las)\s+)?{nombre_en_texto}(?:{_SUFIJO_SOCIETARIO})?(?!\w)", re.IGNORECASE)


def _rol(entidad: str, md: Metadatos) -> str:
    norm = f" {normalizar_texto(entidad, False)} "
    for rol, nombres in (("accionada", md.accionadas), ("vinculada", md.vinculadas)):
        for nombre in nombres:
            patron = lectura.patron_de_nombre(nombre)
            if patron is not None and patron.search(norm):
                return rol
    return "otra"


_ETIQUETA = {"accionada": "una de las accionadas", "vinculada": "una de las vinculadas", "otra": "una de las entidades"}


def _sin_nombres(texto: str, md: Metadatos, contestacion: Contestacion) -> str:
    nombres = [(md.accionante, "el accionante"), (md.agente_oficioso, "el accionante")]
    nombres += [(n, "una de las accionadas") for n in md.accionadas]
    nombres += [(n, "una de las vinculadas") for n in md.vinculadas]
    nombres.append((contestacion.entidad, _ETIQUETA[_rol(contestacion.entidad, md)]))
    for nombre, etiqueta in sorted(nombres, key=lambda x: -len(x[0] or "")):
        patron = _patron_del_nombre(nombre)
        if patron is not None:
            texto = patron.sub(etiqueta, texto)
    texto = _RADICADO.sub(OMITIDO, texto)
    return _NUMERO_LARGO.sub(OMITIDO, texto)


def _recortar(texto: str) -> str:
    palabras = texto.split()
    return texto if len(palabras) <= MAX_PALABRAS_DEFENSA else "[…] " + " ".join(palabras[-MAX_PALABRAS_DEFENSA:])


def defensas_anonimas(ap: AperturaLLM, md: Metadatos) -> str:
    lineas = []
    for c in ap.contestaciones:
        if c.silencio or not c.texto.strip():
            continue
        etiqueta = _ETIQUETA[_rol(c.entidad, md)]
        lineas.append(f"- Lo que sostiene {etiqueta}: {_recortar(' '.join(_sin_nombres(c.texto, md, c).split()))}")
    return "\n".join(lineas) or SIN_DEFENSAS
