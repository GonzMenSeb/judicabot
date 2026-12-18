from __future__ import annotations

from typing import Any

from pydantic import ValidationError

MENSAJES = {
    "int_parsing": "debe ser un número entero.",
    "int_from_float": "debe ser un número entero, sin decimales.",
    "float_parsing": "debe ser un número.",
    "bool_parsing": "debe ser Sí o No.",
    "missing": "es obligatorio.",
    "string_type": "debe ser texto.",
    "list_type": "debe ser una lista.",
    "dict_type": "debe ser un objeto.",
    "extra_forbidden": "no es un campo reconocido.",
    "literal_error": "no es una de las opciones permitidas.",
    "enum": "no es una de las opciones permitidas.",
}


def mensaje_campo(e: Any) -> str:
    """Mensaje en español para un error de validación de pydantic (un elemento de ``ValidationError.errors()``)."""
    tipo = e["type"]
    if tipo in MENSAJES:
        return MENSAJES[tipo]
    ctx = e.get("ctx") or {}
    if tipo in ("greater_than", "greater_than_equal") and ctx.get("gt", ctx.get("ge")) is not None:
        return f"debe ser {'mayor que' if tipo == 'greater_than' else 'al menos'} {ctx.get('gt', ctx.get('ge'))}."
    if tipo in ("string_too_long", "too_long") and ctx.get("max_length") is not None:
        return f"debe tener como máximo {ctx['max_length']} {'caracteres' if tipo == 'string_too_long' else 'elementos'}."
    if tipo in ("less_than", "less_than_equal") and ctx.get("lt", ctx.get("le")) is not None:
        return f"debe ser {'menor que' if tipo == 'less_than' else 'como máximo'} {ctx.get('lt', ctx.get('le'))}."
    return "tiene un valor no válido."


def motivos(exc: ValidationError) -> str:
    """Un motivo por campo, en una línea y en español; los validadores propios ya traen su texto (``value_error``)."""
    partes = []
    for e in exc.errors():
        propio = (e.get("ctx") or {}).get("error")
        texto = str(propio) if e["type"] == "value_error" and propio else mensaje_campo(e)
        partes.append(f"{'.'.join(str(p) for p in e['loc'])}: {texto}")
    return " ".join(partes)


def errores_por_campo(exc: ValidationError) -> list[dict[str, str]]:
    return [{"campo": ".".join(str(p) for p in e["loc"]), "mensaje": mensaje_campo(e)} for e in exc.errors()]
