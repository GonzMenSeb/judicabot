"""Sentencias hito curadas por el despacho (judicabot#280).

El despacho decide qué sentencia es «hito» para un derecho o un requisito de procedibilidad: el código no trae ninguna. El archivo
`assets/hitos.json` viene vacío y este módulo solo lo lee. Cuando el despacho lo llena:

* el prompt de las consideraciones las ofrece como candidatas preferidas (las de requisito, siempre; las de derecho, solo si el caso invoca
  ese derecho);
* la verificación las procesa primero, de modo que el tope de sentencias por verificación no las deja fuera;
* el aviso de «anterior a N años» no las marca: si el despacho la tiene por hito, su antigüedad no es el problema.

Un archivo ilegible o una entrada inválida se ignora con un aviso en el registro: nunca interrumpe una corrida.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Iterable, NamedTuple

from tutela2 import citas

log = logging.getLogger("tutela2")

RUTA = Path(__file__).parent / "assets" / "hitos.json"
REQUISITOS = ("inmediatez", "subsidiariedad", "perjuicio_irremediable")


class Hito(NamedTuple):
    sentencia: str
    derechos: tuple[str, ...]
    requisitos: tuple[str, ...]
    nota: str


def _lista(valor: object) -> tuple[str, ...]:
    return tuple(v.strip() for v in valor if isinstance(v, str) and v.strip()) if isinstance(valor, list) else ()


def _hito(entrada: object) -> Hito | None:
    if not isinstance(entrada, dict) or not isinstance(entrada.get("sentencia"), str):
        return None
    partes = citas.identificar_sentencia(entrada["sentencia"])
    derechos, requisitos = _lista(entrada.get("derechos")), _lista(entrada.get("requisitos"))
    if partes is None or not (derechos or requisitos) or any(r not in REQUISITOS for r in requisitos):
        return None
    nota = entrada.get("nota")
    return Hito(citas.clave_dataset(partes[0], partes[1], partes[3], partes[2]), derechos, requisitos, " ".join(nota.split()) if isinstance(nota, str) else "")


@lru_cache(maxsize=1)
def cargar() -> tuple[Hito, ...]:
    try:
        datos = json.loads(RUTA.read_text(encoding="utf-8"))
        entradas = datos["hitos"]
        if not isinstance(entradas, list):
            raise TypeError("«hitos» debe ser una lista")
    except (OSError, ValueError, TypeError, KeyError) as e:
        log.warning("No se pudo leer la lista de sentencias hito %s: %s", RUTA, e)
        return ()
    cargados = [(e, _hito(e)) for e in entradas]
    for entrada, hito in cargados:
        if hito is None:
            log.warning("Se ignora una entrada inválida de %s: %s", RUTA.name, str(entrada)[:120])
    return tuple(h for _, h in cargados if h is not None)


def es_hito(sentencia: str) -> bool:
    partes = citas.identificar_sentencia(sentencia)
    return partes is not None and any(h.sentencia == citas.clave_dataset(partes[0], partes[1], partes[3], partes[2]) for h in cargar())


def _derecho_invocado(hito_derecho: str, invocados: Iterable[str]) -> bool:
    buscado = citas.normalizar_texto(hito_derecho, False)
    return any(buscado in citas.normalizar_texto(d, False) for d in invocados)


def para_el_caso(derechos_invocados: Iterable[str]) -> list[Hito]:
    invocados = list(derechos_invocados)
    return [h for h in cargar() if h.requisitos or any(_derecho_invocado(d, invocados) for d in h.derechos)]


def seccion_para_el_modelo(derechos_invocados: Iterable[str]) -> str:
    """El texto de la sección ``SENTENCIAS HITO`` del mensaje, o una cadena vacía si el despacho no cargó ninguna aplicable."""
    elegidas = para_el_caso(derechos_invocados)
    if not elegidas:
        return ""
    lineas = [
        "El despacho tiene por hito estas sentencias. Prefiérelas cuando traten la regla que respalda la cita, y cítalas solo si estás "
        "seguro de que la tratan: no inventes qué dice una de ellas."
    ]
    for h in elegidas:
        para = ", ".join([*(r.replace("_", " ") for r in h.requisitos), *h.derechos])
        lineas.append(f"- {h.sentencia} ({para}){f': {h.nota}' if h.nota else ''}")
    return "\n".join(lineas)
