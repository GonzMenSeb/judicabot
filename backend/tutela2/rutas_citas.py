"""La confirmación del juez de un pasaje que el sistema propuso «para revisar» (judicabot#278).

``PUT …/citas/{cita}/confirmacion`` confirma el pasaje (con la huella que quien revisa vio, para no confirmar uno que cambió) y
``DELETE`` quita la confirmación. La cita confirmada cuenta como verificada igual que una que superó la barra de cercanía, y sigue
marcada. No llama al modelo: ``api.confirmar_cita`` recalcula las alertas, el borrador previo y su vista, o regenera el fallo y sus
documentos si el caso ya terminó.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from tutela2.confirmacion_citas import ErrorConfirmacion

log = logging.getLogger("tutela2.rutas_citas")

router = APIRouter()

EN_CURSO = "Hay una redacción en curso para este caso: espere a que termine."
NO_CONFIRMADA = "No se pudo guardar la confirmación de la cita. Inténtelo de nuevo; si persiste, avise a quien administra la herramienta."


class ConfirmarCita(BaseModel):
    pasaje_sha256: str | None = None


class ConfirmacionCita(BaseModel):
    id: str
    confirmada: bool
    verificadas: int
    faltan: int


_RESPUESTAS = {
    404: {"description": "Caso o cita no encontrados."},
    409: {"description": "Hay una ejecución en curso, el caso no está donde se puede confirmar o el pasaje cambió."},
    500: {"description": "No se pudo guardar la confirmación."},
}


def _cambiar(caso_id: str, cita_id: str, pasaje_sha256: str | None, confirmar: bool) -> ConfirmacionCita:
    from tutela2 import server

    caso_dir = server._dir_caso(caso_id)
    api = server._api()
    with server._LOCK:
        if any(j["caso"] == caso_id and j["estado"] == "corriendo" for j in server.JOBS.values()):
            raise HTTPException(409, EN_CURSO)
        try:
            return ConfirmacionCita(**api.confirmar_cita(caso_dir, cita_id, pasaje_sha256, confirmar))
        except ErrorConfirmacion as exc:
            raise HTTPException(exc.estado, str(exc)) from exc
        except Exception as exc:
            log.exception("No se pudo cambiar la confirmación de la cita %s de %s", cita_id, caso_id)
            raise HTTPException(500, NO_CONFIRMADA) from exc


@router.put("/api/casos/{caso_id}/citas/{cita_id}/confirmacion", response_model=ConfirmacionCita, responses=_RESPUESTAS)
def confirmar_cita(caso_id: str, cita_id: str, cuerpo: ConfirmarCita) -> ConfirmacionCita:
    return _cambiar(caso_id, cita_id, cuerpo.pasaje_sha256, True)


@router.delete("/api/casos/{caso_id}/citas/{cita_id}/confirmacion", response_model=ConfirmacionCita, responses=_RESPUESTAS)
def quitar_confirmacion(caso_id: str, cita_id: str) -> ConfirmacionCita:
    return _cambiar(caso_id, cita_id, None, False)
