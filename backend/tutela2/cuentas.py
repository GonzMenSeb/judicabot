"""Un número con su sustantivo concordado, para los mensajes que dicen cuántos hay."""

from __future__ import annotations


def cuenta(n: int, singular: str, plural: str | None = None) -> str:
    """«1 cita», «2 citas»: el sustantivo va en singular solo con 1; sin ``plural`` se le añade una «s»."""
    return f"{n} {singular if n == 1 else plural or singular + 's'}"
