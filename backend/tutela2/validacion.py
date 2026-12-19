from __future__ import annotations

import json
from pathlib import Path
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
    "float_type": "debe ser un número.",
    "int_type": "debe ser un número entero.",
    "bool_type": "debe ser Sí o No.",
    "model_type": "debe ser un objeto.",
    "finite_number": "debe ser un número finito.",
    "string_too_short": "no puede estar vacío.",
}


def mensaje_campo(e: Any) -> str:
    """Mensaje en español para un error de validación de pydantic (un elemento de ``ValidationError.errors()``)."""
    tipo = e["type"]
    ctx = e.get("ctx") or {}
    if tipo == "literal_error" and ctx.get("expected"):
        opciones = str(ctx["expected"]).replace("'", "").replace(" or ", " o ")
        return f"debe ser uno de: {opciones}."
    if tipo == "value_error" and ctx.get("error"):
        return str(ctx["error"])
    if tipo in MENSAJES:
        return MENSAJES[tipo]
    if tipo in ("greater_than", "greater_than_equal") and ctx.get("gt", ctx.get("ge")) is not None:
        return f"debe ser {'mayor que' if tipo == 'greater_than' else 'al menos'} {ctx.get('gt', ctx.get('ge'))}."
    if tipo in ("string_too_long", "too_long") and ctx.get("max_length") is not None:
        return f"debe tener como máximo {ctx['max_length']} {'caracteres' if tipo == 'string_too_long' else 'elementos'}."
    if tipo in ("less_than", "less_than_equal") and ctx.get("lt", ctx.get("le")) is not None:
        return f"debe ser {'menor que' if tipo == 'less_than' else 'como máximo'} {ctx.get('lt', ctx.get('le'))}."
    return "tiene un valor no válido."


def motivos(exc: ValidationError) -> str:
    """Un motivo por campo, en una línea y en español; los validadores propios ya traen su texto (``value_error``)."""
    return " ".join(f"{'.'.join(str(p) for p in e['loc'])}: {mensaje_campo(e)}" for e in exc.errors())


def errores_por_campo(exc: ValidationError) -> list[dict[str, str]]:
    return [{"campo": ".".join(str(p) for p in e["loc"]), "mensaje": mensaje_campo(e)} for e in exc.errors()]


def leer_json_objeto(ruta: Path) -> tuple[dict[str, Any] | None, str | None]:
    """El contenido de un archivo JSON que debe ser un objeto, o por qué no se pudo leer (en español y sin rutas): ``(datos, None)`` o ``(None, motivo)``."""
    try:
        texto = ruta.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return None, "no está guardado en UTF-8 (parece ANSI o Latin-1)"
    except OSError:
        return None, "el servidor no puede abrirlo (revise sus permisos)"
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as e:
        return None, "está vacío" if not texto.strip() else f"no es un JSON válido (línea {e.lineno}, columna {e.colno})"
    except RecursionError:
        return None, "no es un JSON válido (demasiados niveles anidados)"
    except ValueError:
        return None, "no es un JSON válido (un número tiene demasiados dígitos)"
    if not isinstance(datos, dict):
        return None, "debe contener un objeto JSON entre llaves"
    return datos, None
