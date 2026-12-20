"""Combinaciones de modelo y esfuerzo que pueden agotar el tope de salida, y el aviso anticipado de la apertura.

El esfuerzo de razonamiento gasta tokens de salida del mismo tope que la respuesta escrita (``max_tokens``). Con Haiku 5.5 y
esfuerzo ``xhigh`` la apertura de un expediente de unos 25 documentos agotó los 64.000 tokens después de unos 4 minutos, y con
``high`` terminó con 55.241 (judicabot#282). ``GUIAS`` es la tabla de lo observado: solo lo que se vio, modelo por modelo; otro
modelo u otro esfuerzo no avisan de nada que no se haya medido. Quien mida otra combinación la agrega aquí, sin tocar la pantalla.

El aviso anticipado no llama al modelo: mira el texto que la apertura va a leer (``contexto_documentos.apertura``). Los umbrales
de «expediente grande» están anclados en un solo caso real y son deliberadamente bajos: avisan sin bloquear."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from tutela2.config import ESFUERZOS, Config
from tutela2.contexto_documentos import Contexto
from tutela2.cuentas import cuenta
from tutela2.fallos import miles

NODO = "apertura"
UMBRAL_DOCUMENTOS = 20
UMBRAL_CARACTERES = 200_000

Nivel = Literal["alto", "poco_margen"]

_AVISO_GENERAL: dict[Nivel, str] = {
    "alto": (
        "Con {modelo} y esfuerzo {esfuerzo}, la redacción de un expediente grande puede agotar el tope de salida: "
        "la respuesta se corta después de varios minutos y esa llamada se cobra completa. Para este modelo se recomienda {recomendado}."
    ),
    "poco_margen": (
        "Con {modelo} y esfuerzo {esfuerzo}, la redacción de un expediente grande deja poco margen bajo el tope de salida y puede cortarse. "
        "Con {alternativa} el modelo razona menos y deja más margen."
    ),
}
_AVISO_APERTURA: dict[Nivel, str] = {
    "alto": (
        "Este expediente es grande ({documentos}). Con {modelo} y esfuerzo {esfuerzo}, la apertura puede agotar el tope de salida "
        "({tope} tokens): la respuesta se corta después de varios minutos y esa llamada se cobra completa."
    ),
    "poco_margen": (
        "Este expediente es grande ({documentos}). Con {modelo} y esfuerzo {esfuerzo}, la apertura deja poco margen bajo el tope de salida "
        "({tope} tokens) y puede cortarse."
    ),
}


@dataclass(frozen=True)
class Riesgo:
    nivel: Nivel
    alternativa: str


@dataclass(frozen=True)
class Guia:
    nombre: str
    recomendado: str
    riesgos: dict[str, Riesgo]


GUIAS: dict[str, Guia] = {
    "claude-haiku-5-5": Guia(
        "Haiku 5.5",
        "high",
        {"xhigh": Riesgo("alto", "high"), "max": Riesgo("alto", "high"), "high": Riesgo("poco_margen", "medium")},
    )
}


def riesgo_de(modelo: str, esfuerzo: str) -> tuple[Guia, Riesgo] | None:
    guia = GUIAS.get(modelo)
    riesgo = guia.riesgos.get(esfuerzo) if guia else None
    return (guia, riesgo) if guia and riesgo else None


def aviso_general(guia: Guia, esfuerzo: str, riesgo: Riesgo) -> str:
    return _AVISO_GENERAL[riesgo.nivel].format(modelo=guia.nombre, esfuerzo=esfuerzo, recomendado=guia.recomendado, alternativa=riesgo.alternativa)


def expediente_grande(documentos: int, caracteres: int) -> bool:
    return documentos >= UMBRAL_DOCUMENTOS or caracteres >= UMBRAL_CARACTERES


def guia_para_la_api() -> dict[str, dict[str, Any]]:
    """La tabla tal como la ve la pantalla de Inteligencia artificial: por modelo, su recomendado y, por esfuerzo, nivel, alternativa y aviso."""
    return {
        modelo: {
            "recomendado": guia.recomendado,
            "riesgos": {
                esfuerzo: {"nivel": r.nivel, "alternativa": r.alternativa, "aviso": aviso_general(guia, esfuerzo, r)}
                for esfuerzo, r in guia.riesgos.items()
            },
        }
        for modelo, guia in GUIAS.items()
    }


def estimar_apertura(plan: Contexto, cfg: Config) -> dict[str, Any] | None:
    """El aviso de Documentos antes de «Iniciar redacción», o ``None`` si la combinación no está en la tabla o el expediente no es grande.

    ``ajustable`` es falso cuando el config.json del caso fija el esfuerzo de la apertura: bajarlo en Inteligencia artificial no lo cambiaría."""
    modelo, esfuerzo = cfg.modelo_para(NODO), cfg.effort_para(NODO)
    encontrado = riesgo_de(modelo, esfuerzo)
    caracteres = len(plan.texto)
    if encontrado is None or not expediente_grande(plan.documentos, caracteres):
        return None
    guia, riesgo = encontrado
    mensaje = _AVISO_APERTURA[riesgo.nivel].format(
        documentos=cuenta(plan.documentos, "documento"), modelo=guia.nombre, esfuerzo=esfuerzo, tope=miles(cfg.llm.max_tokens)
    )
    return {
        "nivel": riesgo.nivel,
        "modelo": modelo,
        "esfuerzo": esfuerzo,
        "alternativa": riesgo.alternativa,
        "documentos": plan.documentos,
        "caracteres": caracteres,
        "max_tokens": cfg.llm.max_tokens,
        "ajustable": NODO not in cfg.llm.effort_por_nodo,
        "mensaje": mensaje,
    }


def sugerir_tras_corte(nodo: str, cfg: Config) -> dict[str, Any] | None:
    """El esfuerzo que se ofrece cuando un paso se cortó por el tope de salida: el de la tabla si la combinación está en ella y, si no, un nivel menos.

    ``None`` si el esfuerzo del paso no se cambia desde Inteligencia artificial (Gemini lo llama razonamiento; el config.json del caso
    puede fijar el de un paso) o si ya es el más bajo."""
    if cfg.llm.proveedor == "gemini" or nodo in cfg.llm.effort_por_nodo:
        return None
    modelo, esfuerzo = cfg.modelo_para(nodo), cfg.effort_para(nodo)
    encontrado = riesgo_de(modelo, esfuerzo)
    if encontrado:
        sugerido = encontrado[1].alternativa
    else:
        posicion = ESFUERZOS.index(esfuerzo)
        sugerido = ESFUERZOS[posicion - 1] if posicion else None
    return {"nodo": nodo, "modelo": modelo, "actual": esfuerzo, "sugerido": sugerido} if sugerido else None
