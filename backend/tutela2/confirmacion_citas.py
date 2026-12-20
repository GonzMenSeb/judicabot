"""La confirmación del juez de un pasaje que el sistema propuso «para revisar» (judicabot#278).

Un pasaje que el código eligió en la sentencia y cuya cercanía con la regla no llega a la barra (``citas.UMBRAL_CUENTA``) queda
«para revisar» y no cuenta para el mínimo de citas verificadas. Quien lo lee y está de acuerdo lo confirma: la confirmación se guarda en
la carpeta del caso (``citas_confirmadas.json``) con la sentencia, la huella de la regla y la huella del pasaje, de modo que una cita
regenerada con otro pasaje, o para otra regla, no queda confirmada. Una cita confirmada cuenta como verificada igual que una que
superó la barra, pero sigue marcada: su estado es ``ok`` con ``resolucion`` ``confirmada`` y su primer motivo lo dice.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable

from tutela2 import almacenamiento
from tutela2.citas import normalizar_texto
from tutela2.models import CitaVerificada

log = logging.getLogger("tutela2")

ARCHIVO = "citas_confirmadas.json"
VERSION = 1
PREFIJO_CONFIRMADA = "Confirmada por el juez"


class ErrorConfirmacion(Exception):
    """No se puede confirmar o quitar la confirmación; ``estado`` es el código HTTP y el mensaje ya está en español."""

    def __init__(self, estado: int, mensaje: str):
        super().__init__(mensaje)
        self.estado = estado


def huella(texto: str) -> str:
    return hashlib.sha256(normalizar_texto(texto, False).encode("utf-8")).hexdigest()


def huella_del_pasaje(cv: CitaVerificada) -> str:
    return huella(cv.texto_citado)


def _clave(cv: CitaVerificada) -> tuple[str, str, str]:
    return cv.sentencia_norm or "", huella(cv.regla_evaluada or cv.regla), huella_del_pasaje(cv)


def _clave_de(registro: dict) -> tuple[str, str, str]:
    return registro.get("sentencia", ""), registro.get("regla_sha256", ""), registro.get("pasaje_sha256", "")


def leer(caso_dir: Path | str) -> list[dict]:
    """Las confirmaciones guardadas; un archivo ausente o ilegible es una lista vacía (nada queda confirmado por error)."""
    ruta = Path(caso_dir) / ARCHIVO
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        registros = datos["confirmadas"]
        return [r for r in registros if isinstance(r, dict)] if isinstance(registros, list) else []
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError, KeyError) as e:
        log.warning("No se pudo leer %s: %s; ninguna cita queda confirmada por él.", ruta, e)
        return []


def guardar(caso_dir: Path | str, registros: list[dict]) -> None:
    ruta = Path(caso_dir) / ARCHIVO
    if not registros:
        ruta.unlink(missing_ok=True)
        return
    almacenamiento.escribir_atomico(ruta, json.dumps({"version": VERSION, "confirmadas": registros}, ensure_ascii=False, indent=2))


def _fecha() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def registro_de(cv: CitaVerificada) -> dict:
    return {
        "sentencia": cv.sentencia_norm or "",
        "regla_sha256": huella(cv.regla_evaluada or cv.regla),
        "pasaje_sha256": huella_del_pasaje(cv),
        "fecha": _fecha(),
    }


def _motivo(cv: CitaVerificada, fecha: str) -> str:
    dia = fecha[:10]
    return (
        f"{PREFIJO_CONFIRMADA}: el juez confirmó el {dia} que el pasaje que el sistema propuso de la sentencia "
        f"{cv.sentencia_norm or cv.sentencia_original} respalda la regla «{cv.regla_evaluada or cv.regla}»; cuenta para el mínimo de citas "
        "y sigue marcada como pasaje elegido por el sistema."
    )


def marcar(cv: CitaVerificada, fecha: str) -> None:
    """Pasa una cita «para revisar» a confirmada: cuenta como verificada y lo dice su primer motivo."""
    cv.estado, cv.resolucion = "ok", "confirmada"
    cv.motivos.insert(0, _motivo(cv, fecha))


def desmarcar(cv: CitaVerificada) -> None:
    """Devuelve una cita confirmada a «para revisar»."""
    cv.estado, cv.resolucion = "alerta", "sistema_a_revisar"
    cv.motivos = [m for m in cv.motivos if not m.startswith(PREFIJO_CONFIRMADA)]


def aplicar(citas: Iterable[CitaVerificada], caso_dir: Path | str | None) -> int:
    """Marca como confirmadas las citas «para revisar» que coinciden con una confirmación guardada del caso; devuelve cuántas."""
    if not caso_dir:
        return 0
    guardadas = {_clave_de(r): r for r in leer(caso_dir)}
    if not guardadas:
        return 0
    n = 0
    for cv in citas:
        registro = guardadas.get(_clave(cv)) if cv.resolucion == "sistema_a_revisar" and cv.sentencia_norm else None
        if registro is not None:
            marcar(cv, str(registro.get("fecha") or _fecha()))
            n += 1
    return n


def cambiar(caso_dir: Path | str, cv: CitaVerificada, confirmar: bool) -> tuple[list[dict], str]:
    """Guarda (o quita) la confirmación de ``cv``; devuelve la lista anterior, para devolverla a su lugar si lo que sigue falla, y la fecha."""
    anteriores = leer(caso_dir)
    clave = _clave(cv)
    restantes = [r for r in anteriores if _clave_de(r) != clave]
    nuevo = registro_de(cv)
    guardar(caso_dir, [*restantes, nuevo] if confirmar else restantes)
    return anteriores, nuevo["fecha"]
