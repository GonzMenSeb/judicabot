"""Documentos que se agregan a un caso que ya existe (``POST /api/casos/{id}/insumos``).

Los archivos llegan primero a una carpeta de paso fuera de los casos (``CASOS_DIR/.subidas/<hex>``); se comprueba todo
contra lo que ya hay en ``insumos/`` y solo entonces se mueven a su lugar: o entran todos o ninguno. Nunca se
reemplaza un archivo, no se escribe a través de un enlace simbólico (ni se sale de ``insumos/``) y lo que ya estaba
con el mismo contenido no se guarda otra vez. Quien llama mueve los archivos con el candado del servidor tomado, para
que ningún trabajo empiece a leer ``insumos/`` mientras se mueven.

Agregar no lee: la lectura guardada del caso (``caso.json``) no incluye lo agregado hasta que se lee el expediente. Lo
que falta por leer queda anotado en ``agregados.json`` (antes de mover los archivos, para que un fallo no deje
archivos sin anotar) y ``nuevo`` lo borra al terminar la lectura; mientras tanto no se puede iniciar la redacción.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import shutil
import stat
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from tutela2.almacenamiento import ErrorAlmacenamiento, escribir_atomico
from tutela2.ingest import clasificar_rutas

log = logging.getLogger("tutela2.agregar")

CARPETA = ".subidas"
ARCHIVO = "agregados.json"
HORAS_DE_PASO = 24
MAX_RUTAS_EN_AVISO = 5


class ConflictoInsumos(ValueError):
    """Lo que se quiere agregar no se puede guardar sin cambiar o salirse de lo que ya hay; el mensaje ya está en español."""


@dataclass(frozen=True)
class Subida:
    ruta: tuple[str, ...]
    paso: Path
    tam: int
    sha256: str


@dataclass(frozen=True)
class Agregados:
    agregados: list[str]
    repetidos: list[str]


def _sha256(origen: BinaryIO) -> str:
    resumen = hashlib.sha256()
    for bloque in iter(lambda: origen.read(1 << 20), b""):
        resumen.update(bloque)
    return resumen.hexdigest()


def _abrir_sin_enlaces(ruta: Path) -> BinaryIO:
    return os.fdopen(os.open(ruta, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb")


def _sha256_de(ruta: Path) -> str:
    with _abrir_sin_enlaces(ruta) as f:
        return _sha256(f)


def _carpeta_normal(ruta: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(ruta).st_mode)
    except OSError:
        return False


def _limpiar_antiguas(base: Path) -> None:
    limite = time.time() - HORAS_DE_PASO * 3600
    try:
        with os.scandir(base) as entradas:
            viejas = [e.path for e in entradas if e.is_dir(follow_symlinks=False) and e.stat(follow_symlinks=False).st_mtime < limite]
    except OSError:
        return
    for ruta in viejas:
        shutil.rmtree(ruta, ignore_errors=True)


def preparar(raiz: Path) -> Path:
    """Crea la carpeta de paso de una subida. Está fuera de los casos: eliminar uno mientras se sube no la arrastra a la papelera."""
    base = Path(raiz) / CARPETA
    base.mkdir(exist_ok=True)
    if not _carpeta_normal(base):
        raise ErrorAlmacenamiento(f"{base} no es una carpeta normal (¿un enlace simbólico?): las subidas no se guardan a través de ella. Avise a quien administra la herramienta.")
    _limpiar_antiguas(base)
    paso = base / uuid.uuid4().hex
    paso.mkdir()
    return paso


def guardar(paso: Path, archivos: list[tuple[tuple[str, ...], BinaryIO]]) -> list[Subida]:
    subidas: list[Subida] = []
    for i, (ruta, origen) in enumerate(archivos):
        destino = paso / str(i)
        resumen = hashlib.sha256()
        tam = 0
        with destino.open("wb") as salida:
            for bloque in iter(lambda: origen.read(1 << 20), b""):
                resumen.update(bloque)
                tam += len(bloque)
                salida.write(bloque)
        subidas.append(Subida(ruta, destino, tam, resumen.hexdigest()))
    return subidas


def descartar(paso: Path) -> None:
    shutil.rmtree(paso, ignore_errors=True)


def _existentes(insumos: Path, tamanos: set[int]) -> dict[tuple[int, str], str]:
    """Los archivos de ``insumos/`` que la ingesta lee y cuyo tamaño coincide con alguno de los que se suben, por (tamaño, sha256) → su ruta.

    Un archivo que la ingesta ignora (una carpeta de segunda instancia, un formato que no lee) no cuenta: subir una copia legible suya sí aporta.
    """
    todos: dict[tuple[str, ...], int] = {}
    for carpeta, subcarpetas, nombres in os.walk(insumos, followlinks=False):
        subcarpetas[:] = [s for s in subcarpetas if not os.path.islink(os.path.join(carpeta, s))]
        for nombre in nombres:
            ruta = Path(carpeta, nombre)
            try:
                st = os.lstat(ruta)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                todos[ruta.relative_to(insumos).parts] = st.st_size
    encontrados: dict[tuple[int, str], str] = {}
    for partes in clasificar_rutas(todos).leidos:
        if todos[partes] not in tamanos:
            continue
        try:
            encontrados.setdefault((todos[partes], _sha256_de(insumos.joinpath(*partes))), "/".join(partes))
        except OSError:
            continue
    return encontrados


def _nombre(ruta: tuple[str, ...]) -> str:
    return "/".join(ruta)


def _enlace(ruta: tuple[str, ...]) -> str:
    return (
        f"«{_nombre(ruta)}» pasa por un enlace simbólico dentro de la carpeta del caso y no se escribe a través de él. "
        "No se agregó ningún archivo; avise a quien administra la herramienta."
    )


def _choque(ruta: tuple[str, ...]) -> str:
    return f"La ruta {_nombre(ruta)} choca con otra: un nombre no puede ser archivo y carpeta a la vez."


def _lista(rutas: list[str]) -> str:
    mostradas = ", ".join(f"«{r}»" for r in rutas[:MAX_RUTAS_EN_AVISO])
    return mostradas + (f" y {len(rutas) - MAX_RUTAS_EN_AVISO} más" if len(rutas) > MAX_RUTAS_EN_AVISO else "")


def _clasificar(insumos: Path, subida: Subida, existentes: dict[tuple[int, str], str]) -> tuple[str, str | None]:
    """«nuevo», «repetido» (con la ruta donde ya estaba) o «distinto» (la misma ruta con otro contenido); lanza si el camino no es seguro."""
    actual = insumos
    for parte in subida.ruta[:-1]:
        actual = actual / parte
        try:
            modo = os.lstat(actual).st_mode
        except FileNotFoundError:
            break
        if stat.S_ISLNK(modo):
            raise ConflictoInsumos(_enlace(subida.ruta))
        if not stat.S_ISDIR(modo):
            raise ConflictoInsumos(_choque(subida.ruta))
    else:
        destino = insumos.joinpath(*subida.ruta)
        try:
            modo = os.lstat(destino).st_mode
        except FileNotFoundError:
            pass
        else:
            if stat.S_ISLNK(modo):
                raise ConflictoInsumos(_enlace(subida.ruta))
            if not stat.S_ISREG(modo):
                raise ConflictoInsumos(_choque(subida.ruta))
            return ("repetido", _nombre(subida.ruta)) if _sha256_de(destino) == subida.sha256 else ("distinto", None)
    previo = existentes.get((subida.tam, subida.sha256))
    return ("repetido", previo) if previo else ("nuevo", None)


def _mover(insumos: Path, nuevas: list[Subida]) -> None:
    carpetas: list[Path] = []
    movidos: list[Path] = []
    try:
        for subida in nuevas:
            actual = insumos
            for parte in subida.ruta[:-1]:
                actual = actual / parte
                try:
                    actual.mkdir()
                except FileExistsError:
                    modo = os.lstat(actual).st_mode
                    if stat.S_ISLNK(modo):
                        raise ConflictoInsumos(_enlace(subida.ruta)) from None
                    if not stat.S_ISDIR(modo):
                        raise ConflictoInsumos(_choque(subida.ruta)) from None
                else:
                    carpetas.append(actual)
            destino = insumos.joinpath(*subida.ruta)
            if os.path.lexists(destino):
                raise ConflictoInsumos(_choque(subida.ruta))
            os.rename(subida.paso, destino)
            movidos.append(destino)
    except OSError as e:
        _deshacer(movidos, carpetas)
        if e.errno == errno.ENAMETOOLONG:
            raise ConflictoInsumos("Una ruta es demasiado larga para guardarla. Acorte los nombres de las carpetas y vuelva a elegir los archivos.") from e
        if isinstance(e, (FileExistsError, NotADirectoryError, IsADirectoryError)):
            raise ConflictoInsumos("Una ruta choca con otra: un nombre no puede ser archivo y carpeta a la vez.") from e
        raise
    except BaseException:
        _deshacer(movidos, carpetas)
        raise


def _deshacer(movidos: list[Path], carpetas: list[Path]) -> None:
    for ruta in reversed(movidos):
        ruta.unlink(missing_ok=True)
    for ruta in reversed(carpetas):
        try:
            ruta.rmdir()
        except OSError:
            log.warning("No se pudo quitar la carpeta %s al deshacer una subida", ruta)


def _anotados(caso_dir: Path) -> list[str]:
    try:
        datos = json.loads((Path(caso_dir) / ARCHIVO).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.warning("No se pudo leer %s de %s", ARCHIVO, caso_dir, exc_info=True)
        return []
    rutas = datos.get("rutas") if isinstance(datos, dict) else None
    return [r for r in rutas if isinstance(r, str)] if isinstance(rutas, list) else []


def _anotar(caso_dir: Path, rutas: list[str]) -> None:
    destino = Path(caso_dir) / ARCHIVO
    if rutas:
        escribir_atomico(destino, json.dumps({"rutas": rutas}, ensure_ascii=False, indent=2))
    else:
        destino.unlink(missing_ok=True)


def pendientes(caso_dir: Path) -> list[str]:
    """Archivos agregados que la lectura guardada del caso aún no incluye."""
    insumos = Path(caso_dir) / "insumos"
    return [r for r in _anotados(caso_dir) if (insumos / r).is_file()]


def limpiar(caso_dir: Path) -> None:
    """El expediente se leyó completo: ya no hay nada agregado por leer."""
    (Path(caso_dir) / ARCHIVO).unlink(missing_ok=True)


def aviso(rutas: list[str]) -> str | None:
    if not rutas:
        return None
    nombres = ", ".join(f"«{r}»" for r in rutas[:3]) + (f" y {len(rutas) - 3} más" if len(rutas) > 3 else "")
    cuantos = "Hay 1 archivo agregado" if len(rutas) == 1 else f"Hay {len(rutas)} archivos agregados"
    return (
        f"{cuantos} que la lectura del expediente no incluye ({nombres}). Léalos antes de iniciar la redacción: "
        "de lo contrario el borrador se redactaría sin ellos."
    )


def confirmar(caso_dir: Path, subidas: list[Subida]) -> Agregados:
    """Comprueba y mueve a ``insumos/`` lo que no estaba. Lanza ``ConflictoInsumos`` sin haber cambiado nada si algo no se puede guardar."""
    insumos = Path(caso_dir) / "insumos"
    if not _carpeta_normal(insumos):
        raise ConflictoInsumos("La carpeta de documentos de este caso no existe o no es una carpeta normal. No se agregó ningún archivo; avise a quien administra la herramienta.")
    existentes = _existentes(insumos, {s.tam for s in subidas})
    nuevas: list[Subida] = []
    repetidos: list[str] = []
    distintos: list[str] = []
    for subida in subidas:
        veredicto, donde = _clasificar(insumos, subida, existentes)
        if veredicto == "nuevo":
            nuevas.append(subida)
        elif veredicto == "repetido" and donde is not None:
            repetidos.append(donde)
        else:
            distintos.append(_nombre(subida.ruta))
    if distintos:
        raise ConflictoInsumos(
            f"Ya hay otro archivo con la misma ruta y distinto contenido: {_lista(distintos)}. Los archivos del caso no se reemplazan: "
            "renombre los nuevos y vuelva a elegirlos. No se agregó ningún archivo."
        )
    if nuevas:
        anotados = _anotados(caso_dir)
        _anotar(caso_dir, [*anotados, *(r for s in nuevas if (r := _nombre(s.ruta)) not in anotados)])
        try:
            _mover(insumos, nuevas)
        except BaseException:
            _anotar(caso_dir, anotados)
            raise
        os.utime(insumos)
    return Agregados([_nombre(s.ruta) for s in nuevas], repetidos)
