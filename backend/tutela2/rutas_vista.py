from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import ValidationError

from tutela2 import salidas, vista

log = logging.getLogger("tutela2.rutas_vista")

router = APIRouter()

RELATIVAS = {
    "borrador": f"trabajo/{vista.ARCHIVOS['borrador']}",
    "fallo": "/".join([*salidas.PRINCIPAL, vista.ARCHIVOS["fallo"]]),
}
NOMBRES = {"borrador": "El borrador", "fallo": "El fallo"}
MAX_CACHE = 64
_cache: dict[Path, tuple[tuple[int, int], bytes]] = {}
_candado = threading.Lock()


def _hay_docx(caso_dir: Path, tipo: str) -> bool:
    if tipo == "borrador":
        return (salidas.trabajo(caso_dir) / "previo.docx").is_file()
    carpeta = salidas.principal(caso_dir)
    return carpeta.is_dir() and any(carpeta.glob("*FalloSegunda*.docx"))


def _leer(ruta: Path) -> bytes:
    st = ruta.stat()
    clave = (st.st_mtime_ns, st.st_size)
    with _candado:
        guardado = _cache.get(ruta)
    if guardado is not None and guardado[0] == clave:
        return guardado[1]
    contenido = ruta.read_bytes()
    vista.Vista.model_validate_json(contenido)
    with _candado:
        _cache.pop(ruta, None)
        _cache[ruta] = (clave, contenido)
        while len(_cache) > MAX_CACHE:
            _cache.pop(next(iter(_cache)))
    return contenido


@router.get("/api/casos/{caso_id}/vista/{tipo}", response_model=vista.Vista)
def obtener_vista(caso_id: str, tipo: Literal["borrador", "fallo"]) -> Response:
    from tutela2.server import _dir_caso

    caso_dir = _dir_caso(caso_id)
    try:
        ruta = salidas.resolver(caso_dir, RELATIVAS[tipo])
        contenido = _leer(ruta)
    except FileNotFoundError as exc:
        if _hay_docx(caso_dir, tipo):
            raise HTTPException(
                404,
                f"{NOMBRES[tipo]} existe, pero no tiene vista previa: se generó antes de que existiera o la vista no se pudo guardar.",
            ) from exc
        raise HTTPException(404, f"{NOMBRES[tipo]} aún no existe.") from exc
    except ValidationError as exc:
        log.warning("La vista previa de %s de %s no se puede leer: %s", tipo, caso_id, exc.error_count())
        raise HTTPException(404, f"{NOMBRES[tipo]} no tiene una vista previa legible: el archivo de la vista está dañado.") from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(404, "Vista no encontrada.") from exc
    return Response(contenido, media_type="application/json")


NO_REGENERADA = (
    "No se pudo generar la vista previa del borrador. Intente de nuevo; si persiste, avise a quien administra la herramienta."
)


@router.post(
    "/api/casos/{caso_id}/vista/borrador/regenerar",
    response_model=vista.Vista,
    responses={
        404: {"description": "Caso no encontrado."},
        409: {"description": "Hay una ejecución en curso o el caso ya no espera su decisión."},
        500: {"description": "No se pudo escribir la vista previa."},
    },
)
def regenerar_vista_borrador(caso_id: str) -> Response:
    from tutela2 import server

    caso_dir = server._dir_caso(caso_id)
    api = server._api()
    with server._LOCK:
        if any(j["caso"] == caso_id and j["estado"] == "corriendo" for j in server.JOBS.values()):
            raise HTTPException(409, "Hay una redacción en curso para este caso: espere a que termine.")
        try:
            api.regenerar_previo(caso_dir)
        except api.PrevioNoRegenerable as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            log.exception("No se pudo regenerar la vista previa del borrador de %s", caso_id)
            raise HTTPException(500, NO_REGENERADA) from exc
    try:
        return Response(_leer(salidas.resolver(caso_dir, RELATIVAS["borrador"])), media_type="application/json")
    except (FileNotFoundError, ValidationError, ValueError, OSError) as exc:
        log.warning("La vista previa del borrador de %s no se pudo escribir al regenerarla", caso_id, exc_info=True)
        raise HTTPException(500, NO_REGENERADA) from exc
