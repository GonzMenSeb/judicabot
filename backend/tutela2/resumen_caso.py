"""Resumen cacheado por caso para GET /api/casos.

Fuente: una sola llamada a api.estado por reconstrucción. El resultado se guarda en
<caso>/.resumen.json junto con la firma (st_mtime_ns) de caso.json, hilo.sqlite, hilo.sqlite-wal,
decision.json, config.json, salidas/ e insumos/. Si la firma coincide se lee el JSON sin abrir el grafo.

La firma no distingue dos escrituras dentro del mismo tick del reloj del núcleo (4 ms con CONFIG_HZ=250, hasta 10 ms
con 100): comparten mtime. Como construir firma justo después de que se escribieron los archivos, una escritura posterior
del mismo tick dejaría la firma intacta y el caché con el estado viejo hasta el próximo cambio. Por eso firma_asentada
no firma mientras algún mtime esté a menos de VENTANA_NS (el tick más largo) del reloj: espera a que pasen y vuelve a
firmar, a lo sumo INTENTOS_ASENTAR veces. Desde ahí toda escritura nueva trae un mtime distinto. Solo espera quien
reconstruye justo después de escribir (hasta VENTANA_NS); leer con el caché vigente nunca espera, ni los archivos
viejos o fechados en el futuro.

estado: el de api.estado (sin_iniciar, incompleto, revision, esperando_decision, terminado, error),
o "corriendo" cuando el caso tiene un job activo (se aplica al listar con con_job; no se cachea).

etapa (0-4), a partir de estado:
  sin_iniciar, incompleto, revision -> 0 (documentos)
  esperando_decision                -> 2 (decisión; el borrador ya está listo)
  terminado                         -> 4 (fallo listo)
  error con valores del grafo       -> 3 si la última decisión registrada es accion "decidir"
                                       (falló la redacción final), si no 1 (falló apertura o consideraciones)
  error sin valores del grafo       -> 0 (caso ilegible o corrupto)
  corriendo (según cmd del job)     -> nuevo 0; iniciar 1; continuar la etapa cacheada;
                                       decidir 1 si decision.json trae accion rehacer_*, si no 3

siguiente_paso: texto fijo por estado (SIGUIENTE_PASO). Si api.estado marca historial_perdido (salidas o decisión sin
un hilo que las respalde, o un hilo dañado) es siempre "Revisar el historial perdido", con cualquier estado.

n_alertas: len(alertas) si es lista (ingesta) o la suma de los largos si es dict (grafo); +1 con historial_perdido.
radicado: cui_2a o, si falta, cui_1a de los metadatos. radicado_1a: cui_1a siempre (el de la tutela, el fallo y la
impugnación, que es el que la funcionaria tiene a mano; la lista lo busca aunque la ficha muestre el de segunda). nombre: contenido de <caso>/.nombre o, si no
existe, el id. actualizado: la mayor mtime de los archivos de la firma, en ISO 8601 UTC.

proceso: tipo de proceso del caso; hoy siempre "segunda" (segunda instancia de tutela).
segunda: datos propios de la segunda instancia para filtrar la lista (ver resumen_segunda.datos): decisión del
a quo, impugnante, resultado y sustitutiva de la decisión, derechos, pruebas nuevas, citas por revisar y
discrepancia con Jev. Es None solo si el estado no se pudo leer (respuesta ilegible o resumen_de_error); en
cualquier otro caso trae todas las claves, con None o [] donde falta el dato. n_citas_revisar y jev_discrepa
solo se informan mientras el caso espera la decisión; con_job (estado corriendo) los vuelve a poner en None.

creado, termino: de <caso>/.datos_caso.json (ver tutela2.termino). creado es el instante de creación del caso o
None si es anterior a ese archivo. termino es el término para fallar efectivo, {inicio, dias, unidad}: el guardado
o, si no lo hay, el propuesto desde la fecha de reparto (override de auto.json o acta de reparto) con 20 días
hábiles; None si no hay término ni fecha de reparto. Los hechos cacheados dependen de caso.json, auto.json y
.datos_caso.json, que por eso se rastrean.

vence, dias_restantes: el plazo del término respecto de hoy (termino.plazo). Dependen de la fecha, así que nunca se
cachean: _completo los calcula en cada lectura con termino.hoy(), y por ello todo resumen que sale de aquí
(leer, actualizar, resumen_de_error y, a partir de ellos, con_job) los trae al día. Son None si el caso terminó o no
hay término.

VERSION 4: el resumen cacheado trae además radicado_1a (3 trajo creado y termino). VERSION 5: «terminado» exige la decisión y los
archivos finales, y un paso cuyo resultado se guardó sin cerrarse es un caso interrumpido (api._clasificar_caso): un caché de la
versión anterior puede traer «terminado» para un caso sin decisión y, mientras su firma coincida, se seguiría sirviendo.
Un caché de otra versión, o con otras claves, se descarta en _leer_cache y se reconstruye al leerlo o, al arrancar, en calentar.
"""

from __future__ import annotations

import functools
import importlib
import json
import logging
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import sleep, time_ns
from typing import Any, Callable, Iterator

from tutela2 import marcadores_reparto, resumen_segunda, salidas
from tutela2 import termino as plazos

log = logging.getLogger("tutela2.resumen_caso")

ARCHIVO = ".resumen.json"
NOMBRE = ".nombre"
VERSION = 5
VENTANA_NS = 10_000_000
INTENTOS_ASENTAR = 5
PROCESO = "segunda"
RASTREADOS = (
    "caso.json", "hilo.sqlite", "hilo.sqlite-wal", "decision.json", "config.json", "salidas", "insumos",
    plazos.AUTO, plazos.ARCHIVO, "/".join(("salidas", *salidas.PRINCIPAL)), "salidas/por_radicar",
    "salidas/borradores_correo", "salidas/trabajo",
)

ESTADOS = ("sin_iniciar", "revision", "incompleto", "esperando_decision", "terminado", "error")
SIGUIENTE_PASO = {
    "sin_iniciar": "Procesar los documentos",
    "incompleto": "Completar los documentos",
    "revision": "Revisar los documentos",
    "esperando_decision": "Revisar el borrador y decidir",
    "terminado": "Ver el fallo",
    "error": "Revisar el error",
    "corriendo": "Ver el avance",
}
SIGUIENTE_PASO_REANUDAR = "Continuar la ejecución"
SIGUIENTE_PASO_HISTORIAL_PERDIDO = "Revisar el historial perdido"
ETAPA_POR_ESTADO = {"sin_iniciar": 0, "incompleto": 0, "revision": 0, "esperando_decision": 2, "terminado": 4}
CLAVES = frozenset(
    {
        "nombre", "radicado", "radicado_1a", "accionante", "accionadas", "juzgado_a_quo", "estado", "etapa",
        "siguiente_paso", "n_alertas", "n_insumos", "actualizado", "proceso", "segunda", "creado", "termino",
    }
)


def firma(caso_dir: Path) -> list[int | None]:
    prefijo = os.fspath(caso_dir) + os.sep
    resultado: list[int | None] = []
    for nombre in RASTREADOS:
        try:
            resultado.append(os.stat(prefijo + nombre).st_mtime_ns)
        except OSError:
            resultado.append(None)
    return resultado


def firma_asentada(caso_dir: Path) -> list[int | None]:
    sig = firma(caso_dir)
    for _ in range(INTENTOS_ASENTAR):
        ahora = time_ns()
        recientes = [n for n in sig if n is not None and ahora - VENTANA_NS < n <= ahora + VENTANA_NS]
        if not recientes:
            break
        sleep((max(recientes) + VENTANA_NS - ahora) / 1e9)
        sig = firma(caso_dir)
    return sig


def _contar_insumos(caso_dir: Path) -> int:
    insumos = caso_dir / "insumos"
    return sum(1 for f in insumos.rglob("*") if f.is_file()) if insumos.is_dir() else 0


def _nombre(caso_dir: Path) -> str:
    try:
        texto = (caso_dir / NOMBRE).read_text(encoding="utf-8").strip()
    except OSError:
        texto = ""
    return texto or caso_dir.name


def _n_alertas(alertas: Any) -> int:
    if isinstance(alertas, dict):
        return sum(len(v) for v in alertas.values() if isinstance(v, (list, tuple)))
    if isinstance(alertas, (list, tuple)):
        return len(alertas)
    return 0


def _actualizado(sig: list[int | None], caso_dir: Path) -> str:
    validas = [n for n in sig if n is not None]
    try:
        ns = max(validas) if validas else caso_dir.stat().st_mtime_ns
    except OSError:
        ns = 0
    return datetime.fromtimestamp(ns / 1e9, timezone.utc).isoformat(timespec="seconds")


def campos_desde_estado(respuesta: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(respuesta, dict):
        respuesta = {"estado": "error", "resumen": {}}
    estado = respuesta.get("estado")
    if estado not in ESTADOS:
        estado = "error"
    resumen = respuesta.get("resumen") or {}
    meta = resumen.get("metadatos") or {}
    if estado == "error":
        if resumen:
            decision = resumen.get("decision") or {}
            etapa = 3 if decision.get("accion") == "decidir" else 1
            siguiente = SIGUIENTE_PASO["error"] if respuesta.get("salidas_incompletas") else SIGUIENTE_PASO_REANUDAR
        else:
            etapa, siguiente = 0, SIGUIENTE_PASO["error"]
    else:
        etapa, siguiente = ETAPA_POR_ESTADO[estado], SIGUIENTE_PASO[estado]
    sin_datos = estado == "error" and not resumen
    n_alertas = _n_alertas(resumen.get("alertas"))
    if respuesta.get("historial_perdido"):
        siguiente, n_alertas = SIGUIENTE_PASO_HISTORIAL_PERDIDO, n_alertas + 1
    return {
        "radicado": meta.get("cui_2a") or meta.get("cui_1a") or None,
        "radicado_1a": meta.get("cui_1a") or None,
        "accionante": meta.get("accionante") or None,
        "accionadas": [a for a in (meta.get("accionadas") or []) if isinstance(a, str)],
        "juzgado_a_quo": meta.get("juzgado_a_quo") or None,
        "estado": estado,
        "etapa": etapa,
        "siguiente_paso": siguiente,
        "n_alertas": n_alertas,
        "proceso": PROCESO,
        "segunda": None if sin_datos else resumen_segunda.datos(estado, resumen),
    }


def _leer_estado(caso_dir: Path) -> dict[str, Any] | None:
    try:
        return importlib.import_module("tutela2.api").estado(caso_dir)
    except Exception:
        log.warning("No se pudo leer el estado de %s", caso_dir.name, exc_info=True)
        return None


def construir(caso_dir: Path) -> tuple[list[int | None], dict[str, Any]]:
    sig = firma_asentada(caso_dir)
    respuesta = _leer_estado(caso_dir)
    datos = {
        "nombre": _nombre(caso_dir),
        **campos_desde_estado(respuesta),
        "n_insumos": _contar_insumos(caso_dir),
        "actualizado": _actualizado(sig, caso_dir),
        "creado": plazos.leer(caso_dir)["creado"],
        "termino": plazos.efectivo(caso_dir, respuesta)[0],
    }
    return sig, datos


def _leer_cache(caso_dir: Path) -> dict[str, Any] | None:
    try:
        with open(os.fspath(caso_dir) + os.sep + ARCHIVO, encoding="utf-8") as f:
            doc = json.load(f)
        valido = doc["v"] == VERSION and isinstance(doc["firma"], list) and set(doc["datos"]) == CLAVES
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return doc if valido else None


def _escribir(caso_dir: Path, documento: dict[str, Any]) -> None:
    tmp = caso_dir / f".resumen.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_text(json.dumps(documento, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, caso_dir / ARCHIVO)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _completo(caso_dir: Path, datos: dict[str, Any]) -> dict[str, Any]:
    plazo = plazos.plazo(datos.get("termino"), datos.get("estado"), plazos.hoy()) or {"vence": None, "dias_restantes": None}
    partes = marcadores_reparto.limpiar_metadatos({c: datos.get(c) for c in ("accionante", "accionadas")})
    return {"id": caso_dir.name, **datos, **partes, "accionante": partes["accionante"] or None, **plazo, "job_activo": None}


_VUELOS: dict[str, list[Any]] = {}
_GUARDA_VUELOS = threading.Lock()


@contextmanager
def _un_solo_vuelo(caso_dir: Path) -> Iterator[None]:
    """Un solo hilo a la vez reconstruye el resumen de un caso; los demás esperan y reaprovechan su resultado.

    Sin esto, cada petición de la lista y el hilo de calentamiento reconstruían los mismos casos a la vez (con 5 pestañas
    en frío, cinco veces el trabajo, todo compitiendo por el GIL). El candado vive solo mientras alguien lo usa.
    """
    clave = os.path.realpath(caso_dir)
    with _GUARDA_VUELOS:
        entrada = _VUELOS.get(clave)
        if entrada is None:
            entrada = _VUELOS[clave] = [threading.Lock(), 0]
        entrada[1] += 1
    try:
        with entrada[0]:
            yield
    finally:
        with _GUARDA_VUELOS:
            entrada[1] -= 1
            if not entrada[1]:
                del _VUELOS[clave]


def _reconstruir(caso_dir: Path) -> dict[str, Any]:
    sig, datos = construir(caso_dir)
    try:
        _escribir(caso_dir, {"v": VERSION, "firma": sig, "datos": datos})
    except OSError:
        log.warning("No se pudo guardar %s de %s", ARCHIVO, caso_dir.name, exc_info=True)
    return _completo(caso_dir, datos)


def actualizar(caso_dir: Path) -> dict[str, Any]:
    caso_dir = Path(caso_dir)
    with _un_solo_vuelo(caso_dir):
        return _reconstruir(caso_dir)


def _vigente(cache: dict[str, Any] | None, caso_dir: Path, tolerar_obsoleto: bool) -> bool:
    return cache is not None and (tolerar_obsoleto or cache["firma"] == firma(caso_dir))


def leer(caso_dir: Path, tolerar_obsoleto: bool = False) -> dict[str, Any]:
    caso_dir = Path(caso_dir)
    cache = _leer_cache(caso_dir)
    if _vigente(cache, caso_dir, tolerar_obsoleto):
        return _completo(caso_dir, cache["datos"])
    with _un_solo_vuelo(caso_dir):
        cache = _leer_cache(caso_dir)
        if _vigente(cache, caso_dir, tolerar_obsoleto):
            return _completo(caso_dir, cache["datos"])
        return _reconstruir(caso_dir)


def _etapa_corriendo(cmd: str, etapa_cache: int, caso_dir: Path) -> int:
    if cmd == "nuevo":
        return 0
    if cmd == "iniciar":
        return 1
    if cmd == "decidir":
        try:
            accion = json.loads((caso_dir / "decision.json").read_text(encoding="utf-8")).get("accion")
        except (OSError, ValueError, AttributeError):
            accion = None
        return 1 if isinstance(accion, str) and accion.startswith("rehacer") else 3
    return etapa_cache


def _sin_pendientes_de_decision(segunda: Any) -> Any:
    if not isinstance(segunda, dict):
        return segunda
    return {**segunda, "n_citas_revisar": None, "jev_discrepa": None}


def con_job(resumen: dict[str, Any], job_id: str, cmd: str, caso_dir: Path) -> dict[str, Any]:
    return {
        **resumen,
        "segunda": _sin_pendientes_de_decision(resumen.get("segunda")),
        "estado": "corriendo",
        "etapa": _etapa_corriendo(cmd, resumen["etapa"], Path(caso_dir)),
        "siguiente_paso": SIGUIENTE_PASO["corriendo"],
        "job_activo": job_id,
    }


def resumen_de_error(caso_dir: Path) -> dict[str, Any]:
    caso_dir = Path(caso_dir)
    return _completo(
        caso_dir,
        {
            "nombre": caso_dir.name,
            **campos_desde_estado(None),
            "segunda": None,
            "n_insumos": 0,
            "actualizado": _actualizado([], caso_dir),
            "creado": plazos.leer(caso_dir)["creado"],
            "termino": plazos.efectivo(caso_dir, None)[0],
        },
    )


NO_SON_CASOS = frozenset({"lost+found"})


def es_nombre_de_caso(nombre: str) -> bool:
    """Carpetas que viven en CASOS_DIR sin ser un caso: las ocultas (``.papelera``, ``.cache``) y ``lost+found`` de un ext4 nuevo."""
    return not nombre.startswith(".") and nombre not in NO_SON_CASOS


def nombres_de_casos(raiz: Path) -> list[str]:
    with os.scandir(raiz) as entradas:
        return sorted(e.name for e in entradas if es_nombre_de_caso(e.name) and e.is_dir(follow_symlinks=False))


def calentar(raiz: Path) -> None:
    raiz = Path(raiz)
    if not raiz.is_dir():
        return
    for nombre in nombres_de_casos(raiz):
        try:
            leer(raiz / nombre)
        except Exception:
            log.warning("No se pudo calentar el resumen de %s", nombre, exc_info=True)


def tras_transicion(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def envoltura(caso_dir: str | Path, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(caso_dir, *args, **kwargs)
        finally:
            destino = Path(caso_dir).resolve()
            if destino.is_dir():
                try:
                    actualizar(destino)
                except Exception:
                    log.warning("No se pudo actualizar el resumen de %s", destino.name, exc_info=True)

    return envoltura
