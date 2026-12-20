from __future__ import annotations

from typing import Any, Awaitable, Callable, Literal

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, ValidationError

from tutela2 import config as cfgmod
from tutela2 import preferencias as pref
from tutela2 import proveedores, riesgo_salida


class IAJev(BaseModel):
    modo: pref.Modo
    umbral: float


class IAGemini(BaseModel):
    modelo: pref.ModeloGemini
    razonamiento: pref.RazonamientoGemini


class IAOrigen(BaseModel):
    fuente: Literal["guardado", "entorno", "defecto"]
    variable: str | None


class IARiesgoEsfuerzo(BaseModel):
    nivel: riesgo_salida.Nivel = Field(
        description="`alto`: con este esfuerzo la redacción de un expediente grande agotó el tope de salida; `poco_margen`: terminó, cerca del tope."
    )
    alternativa: pref.Effort = Field(description="El esfuerzo que se ofrece en su lugar.")
    aviso: str


class IAGuiaModelo(BaseModel):
    recomendado: pref.Effort
    riesgos: dict[str, IARiesgoEsfuerzo] = Field(description="Solo los esfuerzos con riesgo conocido, por nombre del esfuerzo.")


class IAEstado(BaseModel):
    proveedor: pref.Proveedor
    modelo: pref.Modelo
    modelos: list[str]
    gemini: IAGemini
    modelos_gemini: list[str]
    razonamientos_gemini: dict[str, list[pref.RazonamientoGemini]]
    api_key: bool
    gemini_key: bool
    jev_key: bool
    jev_key_invalida: bool
    jev: IAJev
    effort: pref.Effort
    max_tokens: int
    max_retries: int
    guia_esfuerzo: dict[str, IAGuiaModelo] = Field(
        description="Por modelo, el esfuerzo recomendado y las combinaciones de esfuerzo que pueden agotar el tope de salida. "
        "Un modelo que no figura no tiene nada medido."
    )
    origen: dict[str, IAOrigen]
    aviso: str | None = Field(
        description="Texto para quien abre la pantalla cuando el archivo de preferencias existe y no se pudo usar (entero o en parte: rigen "
        "entonces los valores por defecto y las variables TUTELA2_*, no lo guardado) o cuando este guardado acaba de reemplazar un archivo "
        "así y dejó una copia. `null` si no hay nada que avisar."
    )


class IAErrorCampo(BaseModel):
    campo: str
    mensaje: str


class IAErroresDetalle(BaseModel):
    errores: list[IAErrorCampo]


class IAErrores(BaseModel):
    detail: IAErroresDetalle


def _mensaje(e: dict[str, Any]) -> str:
    from tutela2.server import _mensaje_config

    tipo = e["type"]
    if tipo == "modelo_no_permitido":
        permitidos = e["ctx"]["permitidos"]
        if not permitidos:
            return f"no hay modelos permitidos en este servidor ({cfgmod.VARIABLE_MODELOS_PERMITIDOS})."
        *cabeza, cola = permitidos
        opciones = f"{', '.join(cabeza)} o {cola}" if cabeza else cola
        return f"debe ser uno de: {opciones}."
    if tipo == "razonamiento_no_admitido":
        *cabeza, cola = e["ctx"]["admitidos"]
        return f"con {e['ctx']['modelo']} debe ser uno de: {', '.join(cabeza)} o {cola}."
    if tipo == "literal_error":
        opciones = str((e.get("ctx") or {}).get("expected", "")).replace("'", "").replace(" or ", " o ")
        return f"debe ser uno de: {opciones}."
    if tipo == "finite_number":
        return "debe ser un número finito."
    if tipo == "json_invalid":
        return "no es un JSON válido."
    if tipo in ("model_attributes_type", "model_type"):
        return "debe ser un objeto."
    return _mensaje_config(e)


def _errores(errores: Any) -> list[dict[str, str]]:
    salida = []
    for e in errores:
        loc = [str(p) for p in e["loc"]]
        if loc and loc[0] == "body":
            loc = [] if e["type"] == "json_invalid" else loc[1:]
        salida.append({"campo": ".".join(loc), "mensaje": _mensaje(e)})
    return salida


class _RutaIA(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        original = super().get_route_handler()

        async def manejador(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                return JSONResponse({"detail": {"errores": _errores(exc.errors())}}, status_code=422)

        return manejador


router = APIRouter(route_class=_RutaIA, tags=["ia"])


def _o(valor: Any, defecto: Any) -> Any:
    return defecto if valor is None else valor


def _estado(aviso: str | None = None) -> IAEstado:
    from tutela2 import server

    guardadas = pref.leer_que_rige(server._preferencias())
    pref.aplicar_entorno(guardadas)
    vigentes = pref.efectivas(guardadas)
    llm, jev = cfgmod.LLMConfig(), cfgmod.JevConfig()
    claves = server.estado_servidor()
    return IAEstado(
        proveedor=pref.proveedor_activo(proveedores.con_proveedor_propio(vigentes)),
        modelo=_o(vigentes.modelo, llm.modelo),
        modelos=list(cfgmod.modelos_permitidos()),
        gemini=IAGemini(
            modelo=_o(vigentes.gemini.modelo, cfgmod.MODELO_GEMINI),
            razonamiento=_o(vigentes.gemini.razonamiento, cfgmod.RAZONAMIENTO_GEMINI),
        ),
        modelos_gemini=list(cfgmod.modelos_permitidos("gemini")),
        razonamientos_gemini={m: list(n) for m, n in cfgmod.RAZONAMIENTOS_GEMINI.items()},
        api_key=claves["api_key"],
        gemini_key=claves["gemini_key"],
        jev_key=claves["jev_key"],
        jev_key_invalida=claves["jev_key_invalida"],
        jev=IAJev(modo=_o(vigentes.jev.modo, jev.modo), umbral=_o(vigentes.jev.umbral, jev.umbral_confianza)),
        effort=_o(vigentes.effort, llm.effort),
        max_tokens=_o(vigentes.max_tokens, llm.max_tokens),
        max_retries=_o(vigentes.max_retries, llm.max_retries),
        guia_esfuerzo=riesgo_salida.guia_para_la_api(),
        origen=pref.origenes(guardadas, vigentes),
        aviso=aviso or pref.aviso_archivo(server._preferencias()),
    )


@router.get("/api/ia", response_model=IAEstado)
def obtener_ia() -> IAEstado:
    return _estado()


@router.put("/api/ia", response_model=IAEstado, responses={422: {"model": IAErrores}})
def guardar_ia(body: pref.Preferencias) -> IAEstado:
    from tutela2 import server

    try:
        _, copia = pref.actualizar_con_copia(server._preferencias(), body)
    except ValidationError as exc:
        raise RequestValidationError([{**e, "loc": ("body", *e["loc"])} for e in exc.errors()]) from exc
    return _estado(pref.AVISO_COPIA.format(copia=copia.name) if copia else None)
