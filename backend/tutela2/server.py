from __future__ import annotations

import functools
import importlib
import ipaddress
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import threading
import unicodedata
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Literal, NoReturn

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import Receive, Scope, Send

from tutela2 import acceso, agregar, almacenamiento, hosts, recursos
from tutela2 import config as cfgmod
from tutela2 import fallos, festivos, termino, validacion
from tutela2.config import Config
from tutela2.esquemas import SalidasRespuesta
from tutela2.estaticos import SIN_GZIP, CabecerasEstaticas
from tutela2 import jev
from tutela2 import proveedores
from tutela2.models import limpiar_control
from tutela2.preferencias import Preferencias

log = logging.getLogger("tutela2.server")

STATIC = Path(__file__).parent / "static"
REPO = Path(__file__).resolve().parents[2]
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
# Comandos que ejecutan el grafo: mientras uno corre, ``hilo.sqlite`` solo tiene checkpoints intermedios.
CMDS_GRAFO = frozenset({"iniciar", "continuar", "decidir", "rehacer_caso", "regenerar_fallo"})
_JOB_ACTUAL: ContextVar[str | None] = ContextVar("job_actual", default=None)

ARCHIVO_ARRANQUE = "servidor.json"


def _ruta_arranque() -> Path:
    """Junto a la caché (en la imagen Docker, dentro del volumen de datos), no entre los casos."""
    return Config().cache_dir_path() / ARCHIVO_ARRANQUE


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _marcar_arranque() -> None:
    """Anota en la carpeta de caché que el servidor arrancó y avisa si el anterior no se apagó con orden.

    Un proceso al que el sistema mata por falta de memoria (OOM) o con kill -9 no escribe nada al morir; la anotación que dejó
    sin «apagado» es la única huella, y es lo que permite decir, al volver a arrancar, que lo que estaba en curso quedó interrumpido."""
    ruta = _ruta_arranque()
    try:
        previo = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previo = None
    if isinstance(previo, dict) and previo.get("inicio") and not previo.get("apagado"):
        log.warning(
            "El servidor anterior (iniciado %s) no terminó con un apagado ordenado: lo habitual es que el sistema lo cortara por falta "
            "de memoria (OOM) o que lo matara con kill. Las ejecuciones que tenía en curso quedaron interrumpidas; cada caso afectado "
            "ofrece «Continuar» (o «Volver a leer el expediente» en la lectura), y nada se reanuda solo.",
            str(previo["inicio"])[:40],
        )
    try:
        almacenamiento.escribir_atomico(ruta, json.dumps({"inicio": _ahora(), "apagado": None, "revision": os.environ.get("JUDICABOT_REVISION") or None}))
    except OSError as e:
        log.warning("No se pudo anotar el arranque en %s: %s", ruta, e.strerror or e)


def _marcar_apagado() -> None:
    ruta = _ruta_arranque()
    try:
        actual = json.loads(ruta.read_text(encoding="utf-8"))
        if isinstance(actual, dict) and actual.get("inicio"):
            almacenamiento.escribir_atomico(ruta, json.dumps({**actual, "apagado": _ahora()}))
    except (OSError, ValueError):
        pass


def _calentar_resumenes() -> None:
    from tutela2 import papelera, resumen_caso

    try:
        papelera.purgar(casos_dir())
    except Exception:
        log.warning("No se pudo purgar la papelera", exc_info=True)
    try:
        resumen_caso.calentar(casos_dir())
    except Exception:
        log.warning("No se pudo calentar la caché de resúmenes", exc_info=True)


@asynccontextmanager
async def _ciclo_de_vida(aplicacion: FastAPI) -> AsyncIterator[None]:
    from tutela2 import vigencia

    aplicacion.state.calentamiento = threading.Thread(target=_calentar_resumenes, name="calentar-resumenes", daemon=True)
    aplicacion.state.calentamiento.start()
    # La cola de consultas de vigencia corre en su propio hilo y despierta al conectarse la extensión.
    vigencia.COLA.iniciar()
    try:
        yield
    finally:
        vigencia.COLA.detener()
        _marcar_apagado()


app = FastAPI(title="Tutela 2ª instancia", lifespan=_ciclo_de_vida)
HOSTS_LOCALES = ("127.0.0.1", "localhost", "::1")
ALLOWED_HOSTS, ALLOWED_HOSTS_DESCARTADOS = hosts.leer_entorno(os.environ.get("ALLOWED_HOSTS"))
app.add_middleware(GZipMiddleware, minimum_size=500, exclude_content_types=SIN_GZIP)
app.add_middleware(acceso.Compuerta)
app.add_middleware(CabecerasEstaticas)
app.add_middleware(hosts.HostsPermitidos, permitidos=ALLOWED_HOSTS)


class RunBody(BaseModel):
    cmd: Literal["nuevo", "iniciar", "decidir", "continuar", "rehacer_caso", "regenerar_fallo"]
    decision: dict[str, Any] | None = Field(
        default=None,
        description="Para decidir o pedir correcciones. Envíe previo_sha256 del borrador revisado y, al decidir "
        "desde /estado, punto_decision de ese mismo payload. Si no coinciden se devuelve 409. "
        "Los clientes anteriores pueden omitir ambos (sin comprobación de versión).",
    )
    forzar: bool = False
    confirmar_sin_texto: list[str] = Field(
        default_factory=list,
        description="Al iniciar, doc_id de las piezas obligatorias que se acepta no poder leer.",
    )
    descartar: bool = Field(
        default=False,
        description="Confirma que nuevo/iniciar descarten el borrador, la decisión y el fallo ya generados (antes se guarda una copia en la papelera).",
    )
    solo_agregados: bool = Field(
        default=False,
        description="Con nuevo: tras agregar documentos a un caso ya leído, no vuelve a consultar a Jev por los archivos que ya tenían su opinión; "
        "solo por los agregados. Todos los archivos se leen de nuevo en el servidor (el OCR queda en caché).",
    )


class RevisionBody(BaseModel):
    roles: dict[str, str] | None = None
    auto: dict[str, Any] | None = None


class DescartarCorreccionBody(BaseModel):
    punto: str = Field(min_length=1, max_length=128)




class ApiKeyBody(BaseModel):
    key: str


class ModeloBody(BaseModel):
    modelo: str


class EstadoServidor(BaseModel):
    proveedor: Literal["anthropic", "gemini"]
    api_key: bool
    gemini_key: bool
    jev_key: bool
    jev_key_invalida: bool
    clave_origen: Literal["administracion", "propio"] = Field(
        description="De quién es la clave que usaría hoy el proveedor que redacta: la de la administración o la de un proveedor propio del usuario."
    )
    clave_estado: Literal["lista", "sin_clave", "invalida", "ilegible", "rechazada"] = Field(
        description="Estado de esa clave; «lista» es que está presente y bien formada (no se prueba con el proveedor hasta usarla)."
    )
    clave_mensaje: str | None = Field(description="Qué pasa y quién debe corregirlo cuando la clave no está lista; `null` si está lista.")
    propios_permitidos: bool = Field(description="`false` si la administración no deja agregar proveedores propios en este servidor.")
    modelo: str
    modelos: list[str]
    modelos_gemini: list[str]
    festivos: list[str]


class JobInicio(BaseModel):
    job_id: str


def casos_dir() -> Path:
    return Path(os.environ.get("CASOS_DIR") or REPO / "casos").expanduser()


def _api():
    return importlib.import_module("tutela2.api")


def _salidas():
    return importlib.import_module("tutela2.salidas")


def _slug(nombre: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sin_tildes.lower()).strip("-")


def sanear_ruta(nombre: str | None) -> tuple[str, ...]:
    if not nombre or "\x00" in nombre:
        raise ValueError("Nombre de archivo inválido.")
    texto = nombre.replace("\\", "/")
    if texto.startswith("/") or re.match(r"[A-Za-z]:", texto):
        raise ValueError(f"No se admiten rutas absolutas: {nombre}")
    partes = [unicodedata.normalize("NFC", p) for p in texto.split("/") if p not in ("", ".")]
    if not partes or ".." in partes:
        raise ValueError(f"Ruta no permitida: {nombre}")
    return tuple(partes)


def es_oculta(ruta: tuple[str, ...]) -> bool:
    return any(p.startswith(".") for p in ruta)


def quitar_carpeta_raiz(rutas: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    if rutas and all(len(r) > 1 for r in rutas) and len({r[0] for r in rutas}) == 1:
        return [r[1:] for r in rutas]
    return rutas


MAX_BYTES_NOMBRE = 255
MAX_SLUG = 80


def _dir_caso(caso_id: str) -> Path:
    from tutela2 import resumen_caso

    raiz = casos_dir().resolve()
    if "\x00" in caso_id or len(caso_id.encode("utf-8")) > MAX_BYTES_NOMBRE or not resumen_caso.es_nombre_de_caso(caso_id):
        raise HTTPException(404, "Caso no encontrado.")
    try:
        d = (raiz / caso_id).resolve()
        existe = d.parent == raiz and d.is_dir()
    except (OSError, ValueError):
        existe = False
    if not existe:
        raise HTTPException(404, "Caso no encontrado.")
    return d


def _ruta_salida(caso_id: str, archivo: str) -> Path:
    caso_dir = _dir_caso(caso_id)
    try:
        ruta = _salidas().resolver(caso_dir, archivo).resolve()
    except (ValueError, FileNotFoundError, OSError) as exc:
        raise HTTPException(404, "Archivo no encontrado.") from exc
    if not ruta.is_file() or not ruta.is_relative_to((caso_dir / "salidas").resolve()):
        raise HTTPException(404, "Archivo no encontrado.")
    return ruta


def _crear_dir_caso(nombre: str) -> tuple[str, Path]:
    from tutela2 import papelera

    base = _slug(nombre)[:MAX_SLUG].strip("-") or "caso"
    raiz = casos_dir()
    raiz.mkdir(parents=True, exist_ok=True)
    n = 1
    with _LOCK:
        en_papelera = papelera.ids(raiz)
        while True:
            caso_id = base if n == 1 else f"{base}-{n}"
            n += 1
            if caso_id in en_papelera:
                continue
            try:
                (raiz / caso_id).mkdir()
                return caso_id, raiz / caso_id
            except FileExistsError:
                pass


def _contar_insumos(caso_dir: Path) -> int:
    insumos = caso_dir / "insumos"
    return sum(1 for f in insumos.rglob("*") if f.is_file()) if insumos.is_dir() else 0


def _trabajo_activo(caso_id: str) -> dict[str, Any] | None:
    with _LOCK:
        return next((j for j in JOBS.values() if j["caso"] == caso_id and j["estado"] == "corriendo"), None)


def _job_activo(caso_id: str) -> str | None:
    job = _trabajo_activo(caso_id)
    return job["id"] if job else None


def _estado_api(caso_dir: Path) -> dict[str, Any]:
    try:
        return dict(_api().estado(caso_dir))
    except Exception as exc:
        log.exception("No se pudo leer el estado de %s", caso_dir.name)
        codigo, mensaje = almacenamiento.respuesta_http(exc, caso_dir, "No se pudo leer el estado del caso")
        raise HTTPException(codigo, mensaje) from exc


class _JobHandler(logging.Handler):
    def __init__(self, job: dict[str, Any]):
        super().__init__()
        self.job = job

    def emit(self, record: logging.LogRecord) -> None:
        if _JOB_ACTUAL.get() == self.job["id"]:
            if record.exc_info or record.exc_text:
                record = logging.makeLogRecord({**record.__dict__, "exc_info": None, "exc_text": None})
            self.job["log"].append(self.format(record))


def _registrar_llamadas_al_modelo(cmd: str, llamadas: dict[str, int]) -> None:
    """Cuántas llamadas al modelo hizo la corrida (cada una puede cobrarse), por nodo; nada si no hizo ninguna."""
    if llamadas:
        detalle = ", ".join(f"{nodo} {n}" for nodo, n in llamadas.items())
        log.info("Llamadas al modelo en %s: %d (%s)", cmd, sum(llamadas.values()), detalle)


def _ejecutar(job: dict[str, Any], fn: Callable[[], dict[str, Any]]) -> None:
    from tutela2 import eventos, graph

    buffer = eventos.buffer(job["id"]) or eventos.crear(job["id"])
    logger = logging.getLogger("tutela2")
    if logger.getEffectiveLevel() > logging.INFO:
        logger.setLevel(logging.INFO)
    handler = _JobHandler(job)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
    logger.addHandler(handler)
    token = _JOB_ACTUAL.set(job["id"])
    token_eventos = eventos.activar(buffer)
    _, token_omision = jev.abrir_omision(job["id"])
    token_llamadas = graph.abrir_conteo_de_llamadas()
    estado, error, resultado = "terminado", None, None
    try:
        eventos.emitir("sistema", "sistema", f"Inicio de «{job['cmd']}» en el caso {job['caso']}.", {"cmd": job["cmd"], "caso": job["caso"]})
        log.info("Inicio de %s", job["cmd"])
        resultado = fn()
        if isinstance(resultado, dict) and resultado.get("ok") is False:
            estado, error = "error", resultado.get("error") or "La operación falló."
        _registrar_llamadas_al_modelo(job["cmd"], graph.llamadas_de_la_corrida())
        log.info("Fin de %s: %s", job["cmd"], estado)
    except Exception as exc:
        detalle = fallos.depurar(str(exc))
        _registrar_llamadas_al_modelo(job["cmd"], graph.llamadas_de_la_corrida())
        log.exception("Falló %s: %s", job["cmd"], detalle)
        estado, error = "error", detalle or type(exc).__name__
    finally:
        graph.cerrar_conteo_de_llamadas(token_llamadas)
        jev.cerrar_omision(job["id"], token_omision)
        eventos.desactivar(token_eventos)
        _JOB_ACTUAL.reset(token)
        logger.removeHandler(handler)
    job["resultado"], job["error"] = resultado, error
    job["estado"] = estado
    eventos.finalizar(buffer, job["cmd"], estado, error)


def _comando(
    cmd: str,
    caso_dir: Path,
    decision: dict[str, Any] | None,
    forzar: bool = False,
    descartar: bool = False,
    confirmar_sin_texto: list[str] | None = None,
    solo_agregados: bool = False,
) -> dict[str, Any]:
    from tutela2 import preferencias

    api = _api()
    preferencias.aplicar_entorno(preferencias.leer_que_rige(_preferencias()))
    # ``descartar`` y ``solo_agregados`` solo se pasan cuando son verdaderos: los módulos falsos de las pruebas definen ``nuevo(caso_dir)``.
    if cmd == "nuevo":
        opciones = {**({"descartar": True} if descartar else {}), **({"solo_agregados": True} if solo_agregados else {})}
        return api.nuevo(caso_dir, **opciones)
    if cmd == "iniciar":
        if confirmar_sin_texto:
            return api.iniciar(caso_dir, descartar=descartar, confirmar_sin_texto=confirmar_sin_texto)
        return api.iniciar(caso_dir, descartar=True) if descartar else api.iniciar(caso_dir)
    if cmd == "continuar":
        return api.continuar(caso_dir, forzar)
    if cmd == "rehacer_caso":
        return api.rehacer_caso_concreto(caso_dir)
    if cmd == "regenerar_fallo":
        return api.regenerar_fallo(caso_dir)
    return api.decidir(caso_dir, decision)


_mensaje_config = validacion.mensaje_campo


def _errores_config(exc: ValidationError) -> dict[str, Any]:
    return {"errores": validacion.errores_por_campo(exc)}


_problema_de_casos: list[str | None] = [None]


def _registrar_salud_de_casos(problema: str | None) -> None:
    """Deja una línea en el registro cuando CASOS_DIR deja de poder escribirse o se recupera; no una por cada chequeo."""
    if problema == _problema_de_casos[0]:
        return
    _problema_de_casos[0] = problema
    if problema:
        log.error("CASOS_DIR no se puede usar: %s", problema)
    else:
        log.info("CASOS_DIR vuelve a poder escribirse.")


_CABECERAS_DE_PROXY = ("x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded")


def _es_sonda_local(request: Request) -> bool:
    """Una petición hecha desde dentro del contenedor (``docker exec``): del bucle local y sin cabeceras de proxy. Por Traefik no lo es."""
    cliente = request.client.host if request.client else ""
    return cliente in ("127.0.0.1", "::1") and not any(c in request.headers for c in _CABECERAS_DE_PROXY)


@app.get(
    "/healthz",
    response_model=dict[str, str],
    responses={503: {"description": "La carpeta de casos (CASOS_DIR) no se puede escribir; el detalle va en `almacenamiento`."}},
)
def healthz(request: Request) -> Any:
    estado = {"status": "ok"}
    if revision := os.environ.get("JUDICABOT_REVISION"):
        estado["revision"] = revision
    if "trabajos" in request.query_params and _es_sonda_local(request):
        with _LOCK:
            estado["trabajos_activos"] = str(sum(1 for j in JOBS.values() if j["estado"] == "corriendo"))
    problema = almacenamiento.problema_carpeta(casos_dir(), solo_si_existe=True)
    _registrar_salud_de_casos(problema)
    if problema:
        return JSONResponse({**estado, "status": "error", "almacenamiento": f"CASOS_DIR: {problema}"}, status_code=503)
    if problema := almacenamiento.problema_carpeta(Config().cache_dir_path(), solo_si_existe=True):
        estado["cache"] = problema
    return estado


def _dist() -> Path:
    return STATIC / "dist"


def _shell() -> Path | None:
    indice_dist = _dist() / "index.html"
    return indice_dist if indice_dist.is_file() else None


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def indice() -> Response:
    shell = _shell()
    if shell is None:
        return PlainTextResponse("Falta compilar el frontend (pnpm build).", status_code=503)
    return FileResponse(shell)


@app.get("/api/config-default")
def config_default() -> Any:
    return _api().config_default()


@app.get("/api/prompts-default")
def prompts_default() -> Any:
    return _api().prompts_default()


def _preferencias() -> Path:
    return casos_dir() / ".preferencias.json"


def preferencias_efectivas() -> Preferencias:
    """Lo que rige ahora: el archivo se vuelve a leer cada vez y las variables de este proceso se ajustan a lo que dice,
    así que borrarlo o editarlo a mano con el servidor encendido surte efecto sin reiniciar."""
    from tutela2 import preferencias

    guardadas = preferencias.leer_que_rige(_preferencias())
    preferencias.aplicar_entorno(guardadas)
    return proveedores.con_proveedor_propio(preferencias.efectivas(guardadas))


def modelo_actual() -> str:
    from tutela2 import preferencias

    return preferencias.modelo_activo(preferencias_efectivas())


def llm_del_caso(caso_dir: Path) -> tuple[str | None, str | None]:
    """(proveedor, modelo) que de verdad usará el caso: su config.json con las variables TUTELA2_* y las preferencias encima."""
    from tutela2 import preferencias

    try:
        cfg = cfgmod.cargar(caso_dir, entorno=False)
    except (ValueError, OSError):
        return None, None
    llm = preferencias.superponer(cfg, preferencias_efectivas()).llm
    return llm.proveedor, llm.modelo


def proveedor_del_caso(caso_dir: Path) -> str | None:
    return llm_del_caso(caso_dir)[0]


def _festivos_cercanos() -> list[str]:
    anio = termino.hoy().year
    return sorted(dia.isoformat() for a in (anio - 1, anio, anio + 1) for dia in festivos.festivos(a))


@app.get("/api/estado-servidor", response_model=EstadoServidor)
def estado_servidor() -> dict[str, Any]:
    from tutela2 import preferencias

    efectivas = preferencias_efectivas()
    proveedor = preferencias.proveedor_activo(efectivas)
    clave = proveedores.resolver(proveedor)
    jev_key, jev_key_invalida = proveedores.estado_jev()
    return {
        "proveedor": proveedor,
        "api_key": proveedores.clave_lista("anthropic"),
        "gemini_key": proveedores.clave_lista("gemini"),
        "jev_key": jev_key,
        "jev_key_invalida": jev_key_invalida,
        "clave_origen": clave.origen,
        "clave_estado": clave.estado,
        "clave_mensaje": proveedores.describir(clave.estado, proveedor, clave.origen),
        "propios_permitidos": proveedores.propios_permitidos(),
        "modelo": preferencias.modelo_activo(efectivas),
        "modelos": list(cfgmod.modelos_permitidos()),
        "modelos_gemini": list(cfgmod.modelos_permitidos("gemini")),
        "festivos": _festivos_cercanos(),
    }


@app.post("/api/modelo")
def elegir_modelo(body: ModeloBody) -> dict[str, str]:
    permitidos = cfgmod.modelos_permitidos()
    if body.modelo not in permitidos:
        raise HTTPException(422, f"Modelo no permitido: {body.modelo[:80]}. Modelos permitidos: {', '.join(permitidos) or 'ninguno'}.")
    from tutela2 import preferencias

    preferencias.actualizar(_preferencias(), preferencias.Preferencias(modelo=body.modelo))
    return {"modelo": body.modelo}


def _clave_propia(tipo: str, body: ApiKeyBody) -> None:
    """Las rutas de siempre para guardar una clave: ahora agregan (o reemplazan) un proveedor propio del usuario y lo eligen.

    Ya no pisan la variable de entorno, así que la clave de la administración no se pierde."""
    try:
        proveedores.agregar(tipo, body.key, id=f"propio-{tipo}")
    except proveedores.ErrorProveedor as e:
        raise HTTPException(e.estado, str(e)) from e


@app.post("/api/api-key", deprecated=True, description="Obsoleta: use POST /api/ia/proveedores.")
def guardar_api_key(body: ApiKeyBody) -> dict[str, bool]:
    _clave_propia("anthropic", body)
    return {"api_key": True}


@app.post("/api/gemini-key", deprecated=True, description="Obsoleta: use POST /api/ia/proveedores.")
def guardar_gemini_key(body: ApiKeyBody) -> dict[str, bool]:
    _clave_propia("gemini", body)
    return {"gemini_key": True}


@app.post("/api/jev-key", deprecated=True, description="Obsoleta: use POST /api/ia/proveedores.")
def guardar_jev_key(body: ApiKeyBody) -> dict[str, bool]:
    _clave_propia("jev", body)
    return {"jev_key": True}


@app.get("/api/casos/{caso_id}/config")
def leer_config(caso_id: str) -> dict[str, Any]:
    return cfgmod.cargar(_dir_caso(caso_id), entorno=False).model_dump()


@app.put("/api/casos/{caso_id}/config")
def escribir_config(caso_id: str, body: dict[str, Any]) -> dict[str, Any]:
    caso_dir = _dir_caso(caso_id)
    try:
        cfg = Config.model_validate(limpiar_control(body))
    except ValidationError as exc:
        raise HTTPException(422, _errores_config(exc)) from exc
    cfgmod.guardar(caso_dir, cfg)
    return cfg.model_dump()


@app.get(
    "/api/casos/{caso_id}/estado",
    description="Cuando el caso espera una decisión, payload incluye previo_sha256 del DOCX (null si falta) "
    "y punto_decision del estado presentado. Devuélvalos dentro de decision al enviar desde esa vista.",
)
def estado_caso(caso_id: str) -> dict[str, Any]:
    caso_dir = _dir_caso(caso_id)
    # El job se consulta antes que el hilo: si termina entre las dos lecturas, lo peor es un «corriendo» de más
    # que el siguiente sondeo corrige; al revés se leería un checkpoint intermedio con el job ya terminado.
    job = _trabajo_activo(caso_id)
    preferencias_efectivas()
    resultado = _estado_api(caso_dir)
    if (caso_dir / "hilo.sqlite").exists() and (caso_dir / "caso.json").exists():
        try:
            api = _api()
            resultado["ingesta"] = api._resumen_ingesta(caso_dir, api._cargar_ingesta(caso_dir))
        except Exception:
            log.exception("No se pudo leer la ingesta de %s", caso_id)
    resultado["job_activo"] = job["id"] if job else None
    if job:
        # Mientras corre un trabajo las salidas y el hilo pueden estar a medias: no es un historial perdido.
        resultado.pop("historial_perdido", None)
        resultado.pop("trabajo_previo", None)
    if job and job["cmd"] in CMDS_GRAFO:
        # Un grafo a medias no es un error ni un fallo terminado; lo demás (resumen, salidas, ingesta) se conserva.
        resultado.update(estado="corriendo", ok=True, error=None, payload=None)
        resultado.pop("tope_intentos", None)
        resultado.pop("correccion_descartable", None)
        resultado.pop("correccion_descartada", None)
    resultado["proveedor_llm"], resultado["modelo_llm"] = llm_del_caso(caso_dir)
    return resultado


@app.post(
    "/api/casos/{caso_id}/descartar-correccion",
    responses={409: {"description": "Hay una ejecución en curso o ya no se puede descartar esa corrección."}},
)
def descartar_correccion(caso_id: str, body: DescartarCorreccionBody) -> dict[str, bool]:
    from tutela2.correcciones import NoDescartable

    caso_dir = _dir_caso(caso_id)
    with _LOCK:
        if not caso_dir.is_dir():
            raise HTTPException(404, "Caso no encontrado.")
        if any(j["caso"] == caso_id and j["estado"] == "corriendo" for j in JOBS.values()):
            raise HTTPException(409, "Ya hay una ejecución en curso para este caso.")
        try:
            resultado = _api().descartar_correccion(caso_dir, body.punto)
        except NoDescartable as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            log.exception("No se pudo descartar la corrección de %s", caso_id)
            raise HTTPException(500, "No se pudo completar el descarte. Recargue Proceso para consultar el estado.") from exc
        if not resultado["ok"]:
            raise HTTPException(500, resultado["error"])
    return {"ok": True}


def _bloqueo_apoderados(caso_dir: Path) -> str | None:
    """Aviso anticipado de la compuerta de apoderados; ``api.decidir`` la vuelve a aplicar y falla cerrado."""
    from tutela2 import estado_apoderados, registro_apoderados

    try:
        pendientes = estado_apoderados.bloqueos(caso_dir)
    except registro_apoderados.RegistroInvalido as e:
        return str(e)
    except Exception:
        log.exception("No se pudo revisar el estado de los apoderados de %s", caso_dir.name)
        return None
    return estado_apoderados.mensaje_bloqueo(pendientes) if pendientes else None


def _aviso_sin_texto(caso_dir: Path, confirmados: list[str]) -> str | None:
    """Aviso anticipado de piezas obligatorias sin texto; ``api.iniciar`` lo vuelve a aplicar con la ingesta que lee."""
    from tutela2 import ingest
    from tutela2.models import Ingesta

    try:
        ing = Ingesta.model_validate_json((caso_dir / "caso.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return ingest.aviso_sin_texto(ing, confirmados) if ing.completo else None


@app.post(
    "/api/casos/{caso_id}/run",
    response_model=JobInicio,
    responses={409: {"description": "El borrador cambió (codigo: borrador_cambiado), el caso ya no admite la acción porque cambió de "
        "estado (codigo: caso_cambiado, con su estado actual), hay una ejecución en curso, hay revisiones pendientes, o el caso ya "
        "tiene trabajo y falta `descartar`."}},
)
def ejecutar(caso_id: str, body: RunBody) -> dict[str, str]:
    caso_dir = _dir_caso(caso_id)
    if body.cmd == "decidir":
        if not body.decision:
            raise HTTPException(422, "Falta la decisión.")
        from tutela2 import decision_vista

        # Antes de crear el trabajo: una decisión que el grafo rechazaría no debe terminar como una ejecución «terminada».
        rechazos = decision_vista.faltantes_de(body.decision)
        if rechazos:
            motivos = " ".join(dict.fromkeys(r["mensaje"] for r in rechazos))
            raise HTTPException(422, {"mensaje": f"Su decisión no se aplicó: {motivos}", "errores": rechazos})
    from collections import deque

    from tutela2 import descarte, ediciones, eventos, expediente

    job = {"id": uuid.uuid4().hex, "caso": caso_id, "cmd": body.cmd, "estado": "corriendo", "log": deque(maxlen=200), "resultado": None, "error": None}
    with _LOCK:
        if not caso_dir.is_dir():
            raise HTTPException(404, "Caso no encontrado.")
        if any(j["caso"] == caso_id and j["estado"] == "corriendo" for j in JOBS.values()):
            raise HTTPException(409, "Ya hay una ejecución en curso para este caso.")
        if body.cmd in ("iniciar", "decidir", "rehacer_caso", "regenerar_fallo") and (cambio := _api().cambio_del_caso(caso_dir, body.cmd)):
            raise HTTPException(409, {"codigo": "caso_cambiado", **cambio})
        if not body.descartar and body.cmd in ("nuevo", "iniciar"):
            # En «iniciar» solo cuenta el trabajo sin un hilo que lo respalde: con un hilo sano api.iniciar responde «ya se inició».
            trabajo = descarte.trabajo_previo(caso_dir) if body.cmd == "nuevo" else descarte.trabajo_huerfano(caso_dir)
            if trabajo:
                raise HTTPException(409, descarte.detalle(trabajo, body.cmd))
        if body.cmd == "iniciar":
            if aviso := agregar.aviso(agregar.pendientes(caso_dir)):
                raise HTTPException(422, {"codigo": "archivos_sin_leer", "mensaje": aviso})
            aviso = _aviso_sin_texto(caso_dir, body.confirmar_sin_texto)
            if aviso:
                raise HTTPException(422, {"codigo": "obligatorios_sin_texto", "mensaje": aviso})
        if body.cmd == "decidir":
            api = _api()
            if not api.previo_vigente(caso_dir, body.decision):
                raise HTTPException(409, {"codigo": "borrador_cambiado", "mensaje": api.BORRADOR_CAMBIADO})
        if body.cmd == "decidir" and ediciones.hay_conflictos(caso_dir):
            raise HTTPException(409, "Hay conflictos de edición sin resolver en el borrador: resuélvalos antes de decidir.")
        if body.cmd == "iniciar" or (body.cmd == "decidir" and body.decision.get("accion") == "decidir"):
            try:
                expediente.leer_auto(caso_dir)
            except expediente.AutoIlegible as e:
                raise HTTPException(422, str(e)) from e
            except OSError as e:
                raise HTTPException(503, almacenamiento.describir(e, caso_dir) or "No se pudo leer auto.json. Pida al administrador revisar el disco del caso.") from e
        # Mismo orden que ``api.decidir`` y el Dock: primero los conflictos de edición, luego los apoderados.
        if body.cmd == "decidir" and body.decision.get("accion") == "decidir":
            bloqueo = _bloqueo_apoderados(caso_dir)
            if bloqueo:
                raise HTTPException(409, bloqueo)
        JOBS[job["id"]] = job
        eventos.crear(job["id"])
        for viejo in [i for i, j in JOBS.items() if j["estado"] != "corriendo"][:-50]:
            del JOBS[viejo]
            eventos.olvidar(viejo)
    extra = {"confirmar_sin_texto": body.confirmar_sin_texto} if body.confirmar_sin_texto else {}
    if body.cmd == "nuevo" and body.solo_agregados:
        extra["solo_agregados"] = True
    threading.Thread(
        target=_ejecutar,
        args=(job, lambda: _comando(body.cmd, caso_dir, body.decision, body.forzar, body.descartar, **extra)),
        daemon=True,
    ).start()
    return {"job_id": job["id"]}


@app.get("/api/jobs/{job_id}")
def leer_job(job_id: str) -> dict[str, Any]:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, "Job no encontrado.")
    return {**job, "log": list(job["log"])[-200:]}


@app.post(
    "/api/jobs/{job_id}/omitir-jev",
    responses={404: {"description": "Job no encontrado."}, 409: {"description": "La ejecución ya terminó."}},
)
def omitir_jev(job_id: str) -> dict[str, bool]:
    from tutela2 import eventos

    if job_id not in JOBS:
        raise HTTPException(404, "Job no encontrado.")
    if not jev.omitir_jev(job_id):
        raise HTTPException(409, "La ejecución ya terminó.")
    buffer = eventos.buffer(job_id)
    if buffer is not None:
        buffer.agregar(
            "sistema", "sistema", "Se sigue sin la segunda opinión de Jev por decisión del usuario.", {"jev": "omitido"}
        )
    return {"omitida": True}


FALLO_REVISION = (
    "No se pudo guardar la revisión por un error del servidor; lo guardado puede haber quedado incompleto. "
    "Intente de nuevo y compruebe los datos que muestra la pantalla; si persiste, avise a quien administra la herramienta."
)


@app.put("/api/casos/{caso_id}/revision")
def revisar(caso_id: str, body: RevisionBody) -> dict[str, Any]:
    caso_dir = _dir_caso(caso_id)
    with _LOCK:
        if not caso_dir.is_dir():
            raise HTTPException(404, "Caso no encontrado.")
        if any(j["caso"] == caso_id and j["estado"] == "corriendo" for j in JOBS.values()):
            raise HTTPException(409, "Ya hay una ejecución en curso para este caso.")
        try:
            resultado = dict(_api().revisar(caso_dir, body.roles, body.auto))
        except Exception as exc:
            log.exception("No se pudo guardar la revisión de %s", caso_id)
            codigo, mensaje = almacenamiento.respuesta_http(exc, caso_dir, "No se pudo guardar la revisión")
            raise HTTPException(codigo, mensaje) from exc
    if resultado.get("ok") is False:
        con_hilo = resultado.get("estado") in ("esperando_decision", "error", "terminado")
        mensaje = resultado.get("error") or "No se pudo guardar la revisión."
        if errores := resultado.get("errores"):
            raise HTTPException(422, {"mensaje": mensaje, "errores": errores})
        if codigo := resultado.get("codigo_http"):
            raise HTTPException(codigo, mensaje if codigo != 500 else FALLO_REVISION)
        raise HTTPException(409 if con_hilo else 422, mensaje)
    return resultado


@app.get("/api/casos/{caso_id}/salidas", response_model=SalidasRespuesta)
def listar_salidas(caso_id: str) -> dict[str, Any]:
    from tutela2 import expediente

    caso_dir = _dir_caso(caso_id)
    pendientes, sin_revisar = expediente.pendientes_por_documento(caso_dir)
    return {"archivos": _salidas().listar(caso_dir), "pendientes": pendientes, "sin_revisar": sin_revisar}


@app.get("/api/casos/{caso_id}/salidas/{archivo:path}")
def descargar_salida(caso_id: str, archivo: str) -> FileResponse:
    ruta = _ruta_salida(caso_id, archivo)
    return FileResponse(ruta, filename=ruta.name, media_type=DOCX if ruta.suffix == ".docx" else None)


@app.get("/api/casos/{caso_id}/zip", responses={404: {"description": "Caso no encontrado o sin archivos generados."}})
def descargar_zip(caso_id: str) -> Response:
    caso_dir = _dir_caso(caso_id)
    if not _salidas().listar(caso_dir):
        raise HTTPException(404, "Este caso aún no tiene archivos generados para descargar.")
    contenido = _salidas().zip_bytes(caso_dir)
    return Response(
        contenido,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{caso_id}.zip"'},
    )


@functools.cache
def _servidor_assets(directorio: Path) -> StaticFiles:
    return StaticFiles(directory=directorio)


class _Assets:
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        directorio = _dist() / "assets"
        if not directorio.is_dir():
            raise HTTPException(404, "Not Found")
        await _servidor_assets(directorio)(scope, receive, send)


for _modulo in (
    "rutas_casos",
    "rutas_formato",
    "rutas_eventos",
    "rutas_vista",
    "rutas_decision",
    "rutas_ia",
    "rutas_dataset",
    "rutas_extension",
    "rutas_ediciones",
    "rutas_citas",
    "rutas_apoderados",
    "rutas_ajustes_apoderados",
    "rutas_expediente",
    "rutas_proveedores",
):
    try:
        _m = importlib.import_module(f"tutela2.{_modulo}")
    except ModuleNotFoundError as exc:
        if exc.name != f"tutela2.{_modulo}":
            raise
    else:
        app.include_router(_m.router)

app.mount("/assets", _Assets(), name="assets")


def _respuesta_spa(ruta: str) -> FileResponse | None:
    shell = _shell()
    if shell is None or any(ruta == p or ruta.startswith(p + "/") for p in ("/api", "/assets")):
        return None
    dist = _dist().resolve()
    try:
        archivo = (dist / ruta.lstrip("/")).resolve()
        existe = archivo.is_file() and archivo.is_relative_to(dist)
    except (ValueError, OSError):
        existe = False
    if existe:
        return FileResponse(archivo)
    return None if Path(ruta).suffix else FileResponse(shell)


@app.exception_handler(cfgmod.ConfigInvalida)
async def config_invalida(request: Request, exc: cfgmod.ConfigInvalida) -> Response:
    log.error("%s %s: %s", request.method, request.url.path, exc)
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(OSError)
async def error_de_disco(request: Request, exc: OSError) -> Response:
    codigo = almacenamiento.codigo_http(exc)
    if codigo is None:
        raise exc
    log.error("%s %s: %s", request.method, request.url.path, almacenamiento.describir(exc))
    return JSONResponse({"detail": almacenamiento.describir(exc)}, status_code=codigo)


@app.exception_handler(sqlite3.DatabaseError)
async def error_del_historial(request: Request, exc: sqlite3.DatabaseError) -> Response:
    traducido = almacenamiento.traducir(exc)
    if traducido is None:
        raise exc
    codigo, mensaje = traducido
    log.error("%s %s: %s (%s)", request.method, request.url.path, mensaje, exc)
    return JSONResponse({"detail": mensaje}, status_code=codigo)


def _a_salvo(texto: object) -> str:
    return str(texto).encode("utf-8", "replace").decode("utf-8")


@app.exception_handler(RequestValidationError)
async def cuerpo_invalido(request: Request, exc: RequestValidationError) -> Response:
    """El 422 de siempre sin repetir lo recibido (``input``, ``ctx``): un ``NaN`` o un sustituto Unicode suelto no se pueden devolver."""
    errores = [
        {"type": _a_salvo(e["type"]), "loc": [p if isinstance(p, int) else _a_salvo(p) for p in e["loc"]], "msg": _a_salvo(e["msg"])}
        for e in exc.errors()
    ]
    return JSONResponse({"detail": errores}, status_code=422)


_ERRORES_DE_FORMULARIO = (
    (
        re.compile(r"Too many (?:files|fields)\. Maximum number of (?:files|fields) is (\d+)\."),
        "Son demasiados archivos: se admiten hasta {0} por caso. ¿Es la carpeta del expediente? "
        "Suelte solo la carpeta 01PrimeraInstancia o la carpeta del caso.",
    ),
    (
        re.compile(r"(?:Field|Part) exceeded maximum size of (\d+)KB\."),
        "Un dato del formulario pasa de {0} KB. Use un nombre de caso más corto.",
    ),
    (
        re.compile(r"Invalid multipart data\.|Missing boundary in multipart\.|The Content-Disposition header field .*"),
        "La subida llegó incompleta o dañada. Vuelva a elegir la carpeta e intente de nuevo.",
    ),
)


def _en_espanol(detalle: object) -> object:
    """Los mensajes en inglés de Starlette al leer un formulario con archivos, como el tope de 1000 archivos."""
    if not isinstance(detalle, str):
        return detalle
    for patron, texto in _ERRORES_DE_FORMULARIO:
        if encontrado := patron.fullmatch(detalle):
            return texto.format(*encontrado.groups())
    return detalle


@app.exception_handler(StarletteHTTPException)
async def http_o_spa(request: Request, exc: StarletteHTTPException) -> Response:
    if exc.status_code == 404 and request.method in ("GET", "HEAD"):
        respuesta = _respuesta_spa(request.url.path)
        if respuesta is not None:
            return respuesta
    if exc.status_code == 400 and request.method == "POST":
        exc = StarletteHTTPException(exc.status_code, _en_espanol(exc.detail), exc.headers)
    return await http_exception_handler(request, exc)


def _salir(mensaje: str) -> NoReturn:
    print(f"tutela2-ui: error: {mensaje}", file=sys.stderr)
    raise SystemExit(2)


def _puerto(crudo: str) -> int:
    texto = crudo.strip()
    if not texto:
        return 8000
    if not (texto.isascii() and texto.isdigit() and 1 <= int(texto) <= 65535):
        _salir(f"PORT debe ser un entero entre 1 y 65535; valor recibido: {crudo!r}.")
    return int(texto)


def _proxies_de_confianza(crudo: str) -> list[str]:
    proxies = []
    for texto in filter(None, (valor.strip() for valor in crudo.split(","))):
        try:
            red = ipaddress.ip_network(texto)
            if not red.prefixlen or "%" in texto:
                raise ValueError
        except ValueError:
            _salir("FORWARDED_ALLOW_IPS debe contener solo IP o redes CIDR de proxies de confianza, sin comodines ni redes /0.")
        proxies.append(str(red))
    return proxies


def _registrar_acceso(host: str, proxies: list[str]) -> None:
    """Deja en el registro con qué nombres se puede abrir judicabot y de qué proxies se fía; un nombre mal escrito en
    `ALLOWED_HOSTS` se ignora (nunca se abre de más) y se avisa aquí en lugar de dejar a todos con un 400 sin explicación."""
    for descartado in ALLOWED_HOSTS_DESCARTADOS:
        log.warning(
            "ALLOWED_HOSTS: se ignora %r, debe ser un nombre de host (por ejemplo judicabot.example.com o *.example.com) "
            "sin esquema, puerto ni ruta.",
            descartado[:100],
        )
    crudo = os.environ.get("ALLOWED_HOSTS")
    if crudo is not None and len(ALLOWED_HOSTS_DESCARTADOS) == len([p for p in crudo.split(",") if p.strip()]):
        log.warning("ALLOWED_HOSTS no tiene ningún nombre válido (está vacía o se ignoraron todos): se usan los nombres locales.")
    log.info("Nombres permitidos (ALLOWED_HOSTS): %s. /healthz responde con cualquier nombre.", ", ".join(ALLOWED_HOSTS))
    if host not in HOSTS_LOCALES and hosts.es_local(ALLOWED_HOSTS):
        log.warning(
            "HOST=%s atiende a otras máquinas, pero ALLOWED_HOSTS solo permite nombres locales: quien abra judicabot "
            "con otro nombre recibirá un 400. Agregue el nombre con el que se abre a ALLOWED_HOSTS.",
            host,
        )
    if proxies:
        log.info("Se aceptan cabeceras de reenvío solo de los proxies de FORWARDED_ALLOW_IPS: %s.", ", ".join(proxies))
    else:
        log.info("FORWARDED_ALLOW_IPS no configurada: no se confía en cabeceras de reenvío.")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = os.environ.get("HOST", "").strip() or "127.0.0.1"
    puerto = _puerto(os.environ.get("PORT", ""))
    if host not in HOSTS_LOCALES and not acceso.password():
        _salir(f"JUDICABOT_PASSWORD es obligatoria cuando HOST no es local (HOST={host}).")
    proxies = _proxies_de_confianza(os.environ.get("FORWARDED_ALLOW_IPS", ""))
    _registrar_acceso(host, proxies)
    try:
        almacenamiento.preparar_carpeta(casos_dir(), "CASOS_DIR")
    except almacenamiento.ErrorAlmacenamiento as e:
        _salir(str(e))
    cache = Config().cache_dir_path()
    try:
        almacenamiento.preparar_carpeta(cache, cfgmod.VARIABLE_CACHE if os.environ.get(cfgmod.VARIABLE_CACHE, "").strip() else "cache_dir")
    except almacenamiento.ErrorAlmacenamiento as e:
        log.warning("%s Se sigue sin caché: el OCR se repetirá en cada lectura y no se podrá guardar el dataset de sentencias.", e)
    proveedores.registrar_arranque(_preferencias())
    from tutela2 import ingest

    recursos.registrar_plan(tope_pixeles=ingest.MAX_PIXELES_OCR)
    _marcar_arranque()
    uvicorn.run(app, host=host, port=puerto, proxy_headers=bool(proxies), forwarded_allow_ips=proxies)


if __name__ == "__main__":
    main()
