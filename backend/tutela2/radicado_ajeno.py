from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Literal

from .clasificar import ENCABEZADO, menciona_radicado, texto_cabecera
from .menciones_radicado import Mencion, menciones
from .models import Doc

MIN_MENCIONES_DOMINANTE = 2


@dataclass(frozen=True)
class Caso:
    """Los radicados que son del caso: el suyo y los de los procesos que sus piezas principales ligan a él.

    `cuis` guarda los radicados de 21 dígitos (un CUI sin las dos últimas, que solo dicen la instancia) y `cortos` los
    «AAAA-NNNNN»; el radicado del caso está en ambos."""

    prefijo: str
    cuis: frozenset[str]
    cortos: frozenset[str]

    @property
    def corto(self) -> str:
        return f"{self.prefijo[12:16]}-{self.prefijo[16:21]}"


@dataclass(frozen=True)
class Declaracion:
    """El radicado ajeno que declara un documento que no nombra ninguno del caso.

    `tipo` es «ajena» o «errata» (todos sus radicados ajenos difieren en un dígito del del caso); `donde`, «encabezado» o
    «texto» (sin radicado en el encabezado, uno domina el texto); `ids`, los radicados ajenos como se comparan (CUI de 23
    dígitos o «AAAA-NNNNN»); `mismo_juzgado`, si alguno podría ser de otro proceso del mismo juzgado (un CUI con su mismo
    código de despacho o un radicado corto, que no dice el juzgado)."""

    tipo: Literal["ajena", "errata"]
    ids: tuple[str, ...]
    donde: Literal["encabezado", "texto"]
    mismo_juzgado: bool
    menciones: int = 0


def crear_caso(prefijo: str, ligadas: Iterable[Mencion] = ()) -> Caso:
    cuis, cortos = {prefijo}, {f"{prefijo[12:16]}-{prefijo[16:21]}"}
    for m in ligadas:
        cortos.add(m.anio_y_consecutivo)
        if m.forma == "cui":
            cuis.add(m.clave[:21])
    return Caso(prefijo, frozenset(cuis), frozenset(cortos))


def es_del_caso(m: Mencion, caso: Caso) -> bool:
    if m.forma == "corto":
        return m.clave in caso.cortos
    ident = m.clave[:21]
    return ident in caso.cuis or (ident[:12] == caso.prefijo[:12] and m.anio_y_consecutivo in caso.cortos)


def _a_un_digito(a: str, b: str) -> bool:
    """Si `a` es `b` con un dígito cambiado o dos dígitos contiguos intercambiados (la errata de digitación)."""
    if len(a) != len(b):
        return False
    dif = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return len(dif) == 1 or (len(dif) == 2 and dif[1] == dif[0] + 1 and a[dif[0]] == b[dif[1]] and a[dif[1]] == b[dif[0]])


def es_errata(m: Mencion, caso: Caso) -> bool:
    if m.forma == "cui":
        return _a_un_digito(m.clave[:21], caso.prefijo)
    return _a_un_digito(m.clave.replace("-", ""), caso.corto.replace("-", ""))


def declaradas(d: Doc, *, solo_renglones: bool = False) -> list[Mencion]:
    """Los radicados que un documento declara en su encabezado: los CUIs de su cabecera (las dos primeras páginas) y los
    radicados cortos de sus primeros renglones; con `solo_renglones`, de ambas formas solo los de los primeros renglones."""
    return [m for m in menciones(texto_cabecera(d)) if m.inicio < ENCABEZADO or (m.forma == "cui" and not solo_renglones)]


def ligadas_al_caso(docs: Iterable[Doc], prefijo: str) -> list[Mencion]:
    """Los otros radicados que nombran, junto al del caso, los primeros renglones de las piezas principales: procesos acumulados o
    ligados (no los que una sentencia cite más adelante como precedente)."""
    caso = crear_caso(prefijo)
    ligadas: list[Mencion] = []
    for d in docs:
        halladas = declaradas(d, solo_renglones=True)
        if any(es_del_caso(m, caso) for m in halladas):
            ligadas += [m for m in halladas if not es_del_caso(m, caso)]
    return ligadas


def _ids(ms: list[Mencion]) -> tuple[str, ...]:
    vistos: dict[str, str] = {}
    for m in ms:
        vistos.setdefault(m.clave[:21] if m.forma == "cui" else m.clave, m.clave)
    return tuple(vistos.values())


def declaracion(d: Doc, caso: Caso) -> Declaracion | None:
    """El radicado ajeno que declara `d`, o None si es del caso o no se sabe.

    Es ajeno si en el encabezado declara radicados y ninguno es del caso, o si no declara ninguno en el encabezado pero otro
    domina el texto (al menos dos menciones, más que cualquier otro); y en ambos casos si en ninguna parte del documento
    aparece el del caso, con lo que una pieza que solo cita otro proceso como referencia no cuenta. Un documento cuyo rol fijó
    el usuario nunca lo es."""
    if d.rol_origen == "usuario":
        return None
    encabezado = declaradas(d)
    if any(es_del_caso(m, caso) for m in encabezado) or menciona_radicado(texto_cabecera(d), caso.prefijo):
        return None
    texto = d.texto()
    todas = menciones(texto)
    if menciona_radicado(texto, caso.prefijo) or any(es_del_caso(m, caso) for m in todas):
        return None
    if encabezado:
        ajenos, donde, veces = encabezado, "encabezado", len(encabezado)
    else:
        conteo = Counter(m.anio_y_consecutivo for m in todas).most_common(2)
        if not conteo or conteo[0][1] < MIN_MENCIONES_DOMINANTE or (len(conteo) > 1 and conteo[1][1] == conteo[0][1]):
            return None
        ajenos, donde, veces = [m for m in todas if m.anio_y_consecutivo == conteo[0][0]], "texto", conteo[0][1]
    return Declaracion(
        "errata" if all(es_errata(m, caso) for m in ajenos) else "ajena",
        _ids(ajenos),
        donde,
        any(m.forma == "corto" or m.clave[:12] == caso.prefijo[:12] for m in ajenos),
        veces,
    )
