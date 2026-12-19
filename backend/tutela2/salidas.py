from __future__ import annotations

import io
import logging
import shutil
import tempfile
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

log = logging.getLogger("tutela2.salidas")

PRINCIPAL = ("02SegundaInstancia", "C01Principal")


def raiz(caso_dir: Path) -> Path:
    return Path(caso_dir) / "salidas"


def principal(caso_dir: Path) -> Path:
    return raiz(caso_dir).joinpath(*PRINCIPAL)


def por_radicar(caso_dir: Path) -> Path:
    return raiz(caso_dir) / "por_radicar"


def borradores(caso_dir: Path) -> Path:
    return raiz(caso_dir) / "borradores_correo"


def trabajo(caso_dir: Path) -> Path:
    return raiz(caso_dir) / "trabajo"


def listar(caso_dir: Path) -> list[str]:
    base = raiz(caso_dir)
    if not base.is_dir():
        return []
    return sorted(f.relative_to(base).as_posix() for f in base.rglob("*") if f.is_file() and ".vista.json" not in f.name)


def hay_fallo(archivos: Iterable[str]) -> bool:
    return any(p.parts[:-1] == PRINCIPAL and p.match("*FalloSegunda*.docx") for p in map(PurePosixPath, archivos))


class RestitucionFallida(Exception):
    """El bloque falló y además no se pudo devolver ``salidas/`` a como estaba; ``copia`` conserva la versión anterior."""

    def __init__(self, copia: Path):
        super().__init__(f"No se pudo restituir salidas/; la versión anterior quedó en {copia}.")
        self.copia = copia


@contextmanager
def conservando(caso_dir: Path) -> Iterator[None]:
    """Si el bloque falla, deja ``salidas/`` exactamente como estaba antes; si sale bien, descarta la copia.

    La copia se hace antes de tocar nada, así que si no se puede copiar el bloque ni empieza. Si el bloque falla y la
    restitución también, la copia se conserva (``RestitucionFallida``) en vez de borrarla.
    """
    caso_dir = Path(caso_dir)
    base = raiz(caso_dir)
    copia = Path(tempfile.mkdtemp(prefix=".regenerando-", dir=caso_dir))
    try:
        if base.is_dir():
            shutil.copytree(base, copia / base.name, symlinks=True)
    except BaseException:
        shutil.rmtree(copia, ignore_errors=True)
        raise
    try:
        yield
    except BaseException:
        try:
            shutil.rmtree(base, ignore_errors=True)
            if (copia / base.name).is_dir():
                (copia / base.name).rename(base)
        except Exception as restitucion:
            log.exception("No se pudo restituir salidas/ de %s; la copia quedó en %s", caso_dir.name, copia)
            raise RestitucionFallida(copia) from restitucion
        shutil.rmtree(copia, ignore_errors=True)
        raise
    shutil.rmtree(copia, ignore_errors=True)


def resolver(caso_dir: Path, rel: str) -> Path:
    if not rel or "\0" in rel or "\\" in rel:
        raise ValueError("Ruta inválida.")
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError("La ruta sale de salidas/.")
    base = raiz(caso_dir).resolve()
    ruta = (base / rel).resolve()
    if base not in ruta.parents:
        raise ValueError("La ruta sale de salidas/.")
    if not ruta.is_file():
        raise FileNotFoundError(rel)
    return ruta


def zip_bytes(caso_dir: Path) -> bytes:
    base = raiz(caso_dir)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in listar(caso_dir):
            z.write(base / rel, rel)
    return buffer.getvalue()
