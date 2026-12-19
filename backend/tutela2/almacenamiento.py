from __future__ import annotations

import errno
import os
import shutil
import sqlite3
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

SIN_PERMISO = frozenset({errno.EACCES, errno.EPERM})
SIN_ESPACIO = frozenset({errno.ENOSPC, errno.EDQUOT, errno.EFBIG})


HILO_DANADO = (
    "El historial de redacción de este caso (hilo.sqlite) está dañado y no se puede leer. Para recuperar el caso hay "
    "que volver a procesar los documentos, lo que descarta el borrador, la decisión y el fallo generados."
)


class ErrorAlmacenamiento(OSError):
    """Una carpeta del servidor (casos o caché) no se puede usar; el mensaje ya está en español y dice qué revisar."""


def usuario() -> str:
    getuid = getattr(os, "getuid", None)
    return f"uid={getuid()}" if getuid else "el usuario del servidor"


def _motivo(e: OSError) -> str:
    if e.errno in SIN_PERMISO:
        return f"no es escribible por {usuario()}; revise los permisos de la carpeta o del volumen"
    if e.errno == errno.EROFS:
        return "está en un disco de solo lectura; monte el volumen con permiso de escritura"
    if e.errno == errno.ENOSPC:
        return "no tiene espacio libre en el disco"
    if e.errno == errno.EDQUOT:
        return "agotó la cuota de disco"
    if e.errno in (errno.ENOTDIR, errno.EEXIST):
        return "no es una carpeta"
    return f"no se puede usar ({e.strerror or e})"


def _es_del_disco(e: BaseException) -> bool:
    """Un ``OSError`` de permisos o de solo lectura solo es del disco si nombra un archivo: sin él puede ser de un socket."""
    if not isinstance(e, OSError):
        return False
    if e.errno in SIN_ESPACIO:
        return True
    return e.errno in SIN_PERMISO | {errno.EROFS} and e.filename is not None


def describir(e: BaseException, ruta: str | Path | None = None) -> str | None:
    """Texto accionable en español para un fallo del disco que el operador puede corregir; ``None`` si es otra cosa."""
    if isinstance(e, ErrorAlmacenamiento):
        return str(e)
    if isinstance(e, sqlite3.OperationalError):
        mensaje = str(e).lower()
        donde = f" ({ruta})" if ruta else ""
        if "database or disk is full" in mensaje:
            return f"No hay espacio libre en el disco para guardar el historial del caso{donde}. Libere espacio e intente de nuevo."
        if "disk i/o error" in mensaje:
            return f"Error de lectura o escritura en el disco al usar el historial del caso{donde}. Revise el estado del disco y su espacio libre."
        if "readonly database" in mensaje:
            return f"El servidor no puede escribir el historial del caso{donde} ({usuario()}). Revise los permisos de la carpeta."
        if "unable to open database file" in mensaje:
            return f"El servidor no puede abrir el historial del caso{donde} ({usuario()}). Revise los permisos de la carpeta y del archivo hilo.sqlite."
        return None
    if not _es_del_disco(e):
        return None
    donde = e.filename or ruta
    if e.errno in SIN_PERMISO:
        return f"El servidor no tiene permiso de acceso a {donde or 'el disco'} ({usuario()}). Revise los permisos de la carpeta o del volumen."
    if e.errno == errno.EROFS:
        return (f"{donde} está en un disco de solo lectura" if donde else "El disco es de solo lectura") + ". Monte el volumen con permiso de escritura."
    if e.errno == errno.ENOSPC:
        return f"No hay espacio libre en el disco{f' para escribir en {donde}' if donde else ''}. Libere espacio e intente de nuevo."
    if e.errno == errno.EDQUOT:
        return f"Se agotó la cuota de disco{f' al escribir en {donde}' if donde else ''}. Libere espacio e intente de nuevo."
    if e.errno == errno.EFBIG:
        return f"El archivo que se escribía{f' en {donde}' if donde else ''} excede el tamaño máximo que permite el sistema."
    return None


def codigo_http(e: BaseException) -> int | None:
    """503 si el servidor no puede escribir por permisos o configuración; 507 si no hay espacio; ``None`` si no aplica."""
    if isinstance(e, ErrorAlmacenamiento):
        return 503
    if isinstance(e, sqlite3.OperationalError) and describir(e) is not None:
        return 507 if "database or disk is full" in str(e).lower() else 503
    if _es_del_disco(e):
        return 507 if e.errno in SIN_ESPACIO else 503
    return None


def hilo_ilegible(e: BaseException) -> bool:
    """Archivo que no es una base o está corrupta; «database is locked» y «no such table» son transitorios o de esquema."""
    return isinstance(e, sqlite3.DatabaseError) and not isinstance(e, sqlite3.OperationalError)


def traducir(e: BaseException, ruta: str | Path | None = None) -> tuple[int, str] | None:
    """Código HTTP y texto en español de un fallo del disco o del historial que quien administra puede corregir; ``None`` si es otra cosa."""
    if hilo_ilegible(e):
        return 409, HILO_DANADO
    texto = describir(e, ruta)
    return None if texto is None else (codigo_http(e) or 503, texto)


def respuesta_http(e: BaseException, ruta: str | Path | None, fallo: str) -> tuple[int, str]:
    """``traducir`` y, si no es del disco, un 500 con ``fallo`` en español y sin el texto crudo de la excepción (ese va al registro)."""
    return traducir(e, ruta) or (500, f"{fallo}. Intente de nuevo; si persiste, avise a quien administra la herramienta.")


def escribir_atomico(ruta: Path, datos: str | bytes) -> None:
    """Escribe en un temporal de la misma carpeta y lo renombra: una escritura interrumpida no deja el archivo a medias."""
    temporal = ruta.with_name(f".{ruta.name}.{uuid.uuid4().hex}.tmp")
    try:
        if isinstance(datos, str):
            temporal.write_text(datos, encoding="utf-8")
        else:
            temporal.write_bytes(datos)
        os.replace(temporal, ruta)
    except BaseException:
        temporal.unlink(missing_ok=True)
        raise


def copia_de_respaldo(ruta: Path) -> Path:
    """Copia ``ruta`` junto a ella como ``<nombre>.<AAAAMMDDTHHMMSSZ>.bak`` (hora UTC) y devuelve la copia; nunca pisa otra.

    Es lo que se hace antes de reemplazar un archivo editado a mano que no se pudo leer: lo que había no se pierde."""
    sello = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    destino = ruta.with_name(f"{ruta.name}.{sello}.bak")
    n = 1
    while destino.exists():
        n += 1
        destino = ruta.with_name(f"{ruta.name}.{sello}-{n}.bak")
    shutil.copy2(ruta, destino)
    return destino


def preparar_carpeta(ruta: Path, nombre: str) -> None:
    """Crea la carpeta si falta y comprueba que se puede escribir en ella (un archivo de prueba que se borra)."""
    try:
        ruta.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=ruta) as prueba:
            prueba.write(b"x")
            prueba.flush()
    except OSError as e:
        raise ErrorAlmacenamiento(f"{nombre}={ruta} {_motivo(e)}.") from e


def problema_carpeta(ruta: Path, *, solo_si_existe: bool = False) -> str | None:
    """Motivo, en español, por el que no se puede escribir en la carpeta (o no se podría crear); no crea nada."""
    actual = ruta
    while not os.path.lexists(actual):
        if solo_si_existe or actual == actual.parent:
            return None
        actual = actual.parent
    if not os.path.isdir(actual):
        return f"{actual} no es una carpeta."
    if not os.access(actual, os.W_OK | os.X_OK):
        return f"{actual} no es escribible por {usuario()}; revise los permisos de la carpeta o del volumen."
    return None
