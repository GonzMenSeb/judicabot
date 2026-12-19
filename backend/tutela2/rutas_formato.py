from __future__ import annotations

from typing import Annotated, Any, Awaitable, Callable, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, field_validator

from tutela2 import formato_global
from tutela2.config import Despacho
from tutela2.formato_global import MAX_LINEA, MAX_LINEAS, MAX_TEXTO, CampoFormato, DocumentoFormato
from tutela2.models import limpiar_control

Texto = Annotated[str, Field(max_length=MAX_TEXTO)]
Lineas = Annotated[list[Annotated[str, Field(max_length=MAX_LINEA)]], Field(max_length=MAX_LINEAS)]


def _recortar(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        return [x.strip() if isinstance(x, str) else x for x in v if not (isinstance(x, str) and not x.strip())]
    return v


class DespachoEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: Texto
    nombre_corto: Texto
    nombre_cuerpo: Texto
    ciudad: Texto
    juez: Texto
    cargo_juez: Texto
    escribiente: Texto
    cargo_escribiente: Texto
    firmante_oficio: Texto
    cargo_firmante_oficio: Texto
    cargo_evaluador: Texto
    pie: Texto
    correo: Texto
    telefono_correo: Texto
    cierre_fallo: Texto
    cierre_auto: Texto
    pie_fallo: Lineas
    pie_auto: Lineas
    firma_correo: Lineas

    @field_validator("*", mode="before")
    @classmethod
    def _normalizar(cls, v: Any) -> Any:
        return _recortar(limpiar_control(v))

    @field_validator(*sorted(formato_global.OBLIGATORIOS), mode="after")
    @classmethod
    def _no_vacio(cls, v: str) -> str:
        if not v:
            raise ValueError(formato_global.MENSAJE_OBLIGATORIO)
        return v


class FormatoCuerpo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valores: DespachoEntrada
    plantilla_gen: Literal["A", "B"]
    version_base: str | None = Field(
        default=None,
        description="`version` del formato que se leyó. Si ya no es la vigente se responde 409 (codigo: formato_cambiado) y no se guarda "
        "nada. Los clientes anteriores pueden omitirla (sin comprobación de versión).",
    )


class FormatoRespuesta(BaseModel):
    campos: list[CampoFormato]
    valores: Despacho
    plantilla_gen: Literal["A", "B"]
    documentos: list[DocumentoFormato]
    version: str
    aviso: str | None = Field(
        description="Texto para quien abre la pantalla cuando el archivo del formato guardado existe y no se pudo leer (los valores que se "
        "muestran son entonces los de fábrica, no los guardados) o cuando este guardado acaba de reemplazar un archivo ilegible y dejó una "
        "copia. `null` si no hay nada que avisar."
    )


class FormatoAplicado(BaseModel):
    valores: Despacho
    plantilla_gen: Literal["A", "B"]


class FormatoErrorCampo(BaseModel):
    campo: str
    mensaje: str


class FormatoErroresDetalle(BaseModel):
    errores: list[FormatoErrorCampo]


class FormatoErrores(BaseModel):
    detail: FormatoErroresDetalle


def _mensaje(e: Any) -> str:
    from tutela2.server import _mensaje_config

    ctx = e.get("ctx") or {}
    entrada = e.get("input")
    if e["type"] == "value_error" and ctx.get("error"):
        return str(ctx["error"])
    if e["type"] == "string_too_long" and isinstance(entrada, str) and ctx.get("max_length") is not None:
        return f"debe tener como máximo {ctx['max_length']} caracteres; tiene {len(entrada)}."
    if e["type"] == "too_long" and isinstance(entrada, list) and ctx.get("max_length") is not None:
        return f"debe tener como máximo {ctx['max_length']} líneas; tiene {len(entrada)}."
    return _mensaje_config(e)


def _errores(errores: Any) -> list[dict[str, str]]:
    salida = []
    for e in errores:
        if e["type"] == "json_invalid":
            salida.append({"campo": "", "mensaje": "no es un JSON válido."})
            continue
        loc = [str(p) for p in e["loc"]]
        if loc and loc[0] == "body":
            loc = loc[1:]
        if len(loc) > 1 and loc[0] == "valores":
            loc = loc[1:]
        salida.append({"campo": ".".join(loc), "mensaje": _mensaje(e)})
    return salida


class _RutaFormato(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        original = super().get_route_handler()

        async def manejador(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                return JSONResponse({"detail": {"errores": _errores(exc.errors())}}, status_code=422)

        return manejador


router = APIRouter(route_class=_RutaFormato, tags=["formato"])


def _respuesta(aviso: str | None = None) -> FormatoRespuesta:
    despacho, plantilla = formato_global.vigente()
    return FormatoRespuesta(
        campos=list(formato_global.CATALOGO),
        valores=despacho,
        plantilla_gen=plantilla,
        documentos=list(formato_global.DOCUMENTOS),
        version=formato_global.version_de(despacho, plantilla),
        aviso=aviso or formato_global.aviso_archivo(),
    )


@router.get("/api/formato", response_model=FormatoRespuesta)
def obtener_formato() -> FormatoRespuesta:
    return _respuesta()


@router.put(
    "/api/formato",
    response_model=FormatoRespuesta,
    responses={
        409: {"description": "El formato cambió desde la versión que se leyó (codigo: formato_cambiado): no se guardó nada."},
        422: {"model": FormatoErrores},
    },
)
def guardar_formato(body: FormatoCuerpo) -> FormatoRespuesta:
    try:
        copia = formato_global.guardar_formato(Despacho.model_validate(body.valores.model_dump()), body.plantilla_gen, body.version_base)
    except formato_global.FormatoCambiado as exc:
        raise HTTPException(409, {"codigo": "formato_cambiado", "mensaje": str(exc)}) from exc
    return _respuesta(formato_global.AVISO_COPIA.format(copia=copia.name) if copia else None)


ESTADOS_CAMBIABLES = frozenset({"sin_iniciar", "revision", "incompleto"})


@router.post(
    "/api/casos/{caso_id}/formato",
    response_model=FormatoAplicado,
    responses={
        404: {"description": "Caso no encontrado."},
        409: {
            "description": "La redacción ya inició, hay una ejecución en curso o el formato guardado no se puede leer (y lo vigente sería el de fábrica): "
            "el caso conserva su formato."
        },
    },
)
def aplicar_formato_al_caso(caso_id: str) -> FormatoAplicado:
    from tutela2 import server

    api = server._api()
    with server._LOCK:
        caso_dir = server._dir_caso(caso_id)
        if aviso := formato_global.aviso_archivo():
            raise HTTPException(409, aviso)
        if any(j["caso"] == caso_id and j["estado"] == "corriendo" for j in server.JOBS.values()):
            raise HTTPException(409, "Hay una ejecución en curso para este caso: espere a que termine.")
        estado = api.estado(caso_dir)
        if estado["estado"] not in ESTADOS_CAMBIABLES or estado.get("historial_perdido"):
            raise HTTPException(
                409,
                "La redacción de este caso ya inició: conserva el formato que tenía. "
                "El formato solo se puede cambiar antes de «Iniciar redacción».",
            )
        despacho, plantilla = formato_global.aplicar_vigente_a_caso(caso_dir)
        if estado["estado"] != "sin_iniciar":
            revision = api.revisar(caso_dir)
            if not revision["ok"]:
                raise HTTPException(
                    500,
                    "Se guardó el formato del caso, pero no se pudieron volver a generar los documentos previos. "
                    "Intente aplicar el formato de nuevo; si vuelve a fallar, avise a quien administra la herramienta.",
                )
    return FormatoAplicado(valores=despacho, plantilla_gen=plantilla)
