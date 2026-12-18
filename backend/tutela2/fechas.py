"""Política de las fechas que escribe una persona: la misma en el servidor y en la interfaz (frontend/src/estado/fechas.ts).

Una fecha escrita es válida si es un día real AAAA-MM-DD con año entre ANIO_MIN y ANIO_MAX: el campo de fecha del
navegador acepta «26» como el año 0026 y un dígito de más como 20266, y ni 0026 ni 20266 son fechas de un caso.
Eso se rechaza siempre. Lo que depende de otras fechas es otra cosa:
  - la fecha del auto no puede ser anterior a la de reparto: ambas se editan en el mismo formulario, así que se rechaza;
  - una fecha anterior al reparto o posterior a hoy, donde no se pueden corregir las demás (la decisión), se avisa sin
    impedir nada: la fecha de reparto sale de lo que se leyó del acta y puede estar mal.

Los mensajes son los mismos en la interfaz; tests/fixtures/fechas_mensajes.json los fija para las dos.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from tutela2.letras import fecha_corta

ANIO_MIN = 2000
ANIO_MAX = 2100
FECHA_MIN = date(ANIO_MIN, 1, 1)
FECHA_MAX = date(ANIO_MAX, 12, 31)

AUTO = "la fecha del auto"
REPARTO = "la fecha de reparto"
RECIBIDO = "la fecha «Recibido el»"
FALLO = "la fecha del fallo"
OFICIO = "la fecha del oficio"

_FORMA = re.compile(r"([0-9]+)-([0-9]{2})-([0-9]{2})")
_REVISE = "revise que sea correcta."


def _inicial_mayuscula(texto: str) -> str:
    return texto[:1].upper() + texto[1:]


def _largo(dia: date) -> str:
    return fecha_corta(dia.isoformat())


def msg_invalida(etiqueta: str) -> str:
    return f"{_inicial_mayuscula(etiqueta)} no es válida."


def msg_anio(etiqueta: str, anio: str) -> str:
    return f"El año de {etiqueta} debe estar entre {ANIO_MIN} y {ANIO_MAX} (indicó {anio})."


def msg_auto_anterior_al_reparto(auto: date, reparto: date) -> str:
    return f"La fecha del auto ({_largo(auto)}) no puede ser anterior a la fecha de reparto ({_largo(reparto)})."


def msg_posterior_a_hoy(etiqueta: str, dia: date, hoy: date) -> str:
    return f"{_inicial_mayuscula(etiqueta)} ({_largo(dia)}) es posterior a hoy ({_largo(hoy)}): {_REVISE}"


def msg_anterior_a(etiqueta: str, dia: date, referencia: str, otra: date) -> str:
    """`referencia` lleva su preposición: «a la fecha de reparto», «al fallo de primera instancia»."""
    return f"{_inicial_mayuscula(etiqueta)} ({_largo(dia)}) es anterior {referencia} ({_largo(otra)}): {_REVISE}"


def error_de_fecha(valor: Any, etiqueta: str) -> str | None:
    """El motivo por el que `valor` no sirve como fecha escrita, o None si es un día real con año dentro del rango."""
    if not isinstance(valor, str) or not (m := _FORMA.fullmatch(valor)):
        return msg_invalida(etiqueta)
    anio = int(m.group(1))
    if len(m.group(1)) != 4 or not ANIO_MIN <= anio <= ANIO_MAX:
        return msg_anio(etiqueta, m.group(1))
    try:
        date(anio, int(m.group(2)), int(m.group(3)))
    except ValueError:
        return msg_invalida(etiqueta)
    return None


def en_rango(valor: date | None) -> date | None:
    """`valor` si su año está dentro del rango, o None; para las fechas que no escribió una persona (el acta de reparto)."""
    return valor if valor is not None and FECHA_MIN <= valor <= FECHA_MAX else None


def dia(valor: Any) -> date | None:
    """El día de una fecha escrita que cumple la política, o None."""
    if error_de_fecha(valor, "") is not None:
        return None
    return date.fromisoformat(valor)
