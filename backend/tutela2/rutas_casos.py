from __future__ import annotations

import errno
import logging
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import ValidationError

from tutela2 import agregar, almacenamiento, descarte, ingest, papelera, resumen_caso, termino, vigencia
from tutela2.esquemas import (
    CasoCreado,
    CasoEliminado,
    CasoResumen,
    CasoRestaurado,
    InsumosAgregados,
    RepetidosRespuesta,
    SubidaPrevia,
    Termino,
    TerminoRespuesta,
)

log = logging.getLogger("tutela2.rutas_casos")

router = APIRouter()

MAX_ARCHIVOS = 1000
MAX_NOMBRE_CASO = 150
EXTENSIONES_LEIDAS = "PDF, .docx o .txt"


def _jobs_activos() -> dict[str, tuple[str, str]]:
    from tutela2 import server

    with server._LOCK:
        return {j["caso"]: (j["id"], j["cmd"]) for j in server.JOBS.values() if j["estado"] == "corriendo"}


@router.get("/api/casos", response_model=list[CasoResumen])
def listar_casos() -> list[dict[str, Any]]:
    from tutela2 import server

    raiz = server.casos_dir()
    if not raiz.is_dir():
        if raiz.exists():
            raise HTTPException(503, f"CASOS_DIR={raiz} no es una carpeta; revise la variable de entorno.")
        return []
    activos = _jobs_activos()
    return _con_mismo_radicado([_resumen_de(raiz / nombre, activos.get(nombre)) for nombre in resumen_caso.nombres_de_casos(raiz)])


def _resumen_de(caso_dir: Path, job: tuple[str, str] | None) -> dict[str, Any]:
    try:
        resumen = resumen_caso.leer(caso_dir, tolerar_obsoleto=job is not None)
        try:
            CasoResumen.model_validate(resumen)
        except ValidationError:
            log.warning("Resumen inválido en %s; se reconstruye", caso_dir.name)
            resumen = resumen_caso.actualizar(caso_dir)
    except Exception:
        log.exception("No se pudo leer el resumen de %s", caso_dir.name)
        resumen = resumen_caso.resumen_de_error(caso_dir)
    return resumen_caso.con_job(resumen, *job, caso_dir) if job else resumen


def _digitos(radicado: str | None) -> str:
    return re.sub(r"\D", "", radicado or "")


def _con_mismo_radicado(resumenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cada resumen con los otros casos que tienen su radicado: subir dos veces el mismo expediente deja dos casos iguales."""
    por_radicado: dict[str, list[dict[str, Any]]] = {}
    for resumen in resumenes:
        por_radicado.setdefault(_digitos(resumen.get("radicado")), []).append(resumen)
    salida = []
    for resumen in resumenes:
        radicado = _digitos(resumen.get("radicado"))
        repetidos = (
            [
                {"id": o["id"], "nombre": o["nombre"], "creado": o.get("creado"), "actualizado": o.get("actualizado")}
                for o in por_radicado[radicado]
                if o["id"] != resumen["id"]
            ]
            if radicado
            else []
        )
        salida.append({**resumen, "mismo_radicado": repetidos})
    return salida


@router.get("/api/casos/{caso_id}/resumen", response_model=CasoResumen)
def resumen_del_caso(caso_id: str) -> dict[str, Any]:
    from tutela2 import server

    caso_dir = server._dir_caso(caso_id)
    resumen = _resumen_de(caso_dir, _jobs_activos().get(caso_id))
    if not _digitos(resumen.get("radicado")):
        return resumen
    otros = [resumen]
    raiz = caso_dir.parent
    for nombre in resumen_caso.nombres_de_casos(raiz):
        if nombre == caso_id:
            continue
        try:
            otros.append(resumen_caso.leer(raiz / nombre, tolerar_obsoleto=True))
        except Exception:
            log.warning("No se pudo leer el resumen de %s para buscar repetidos", nombre, exc_info=True)
    return _con_mismo_radicado(otros)[0]


def _huella_de_insumos(insumos: Path) -> list[tuple[str, int]]:
    """Ruta relativa y tamaño de cada archivo guardado de un caso: con eso se reconoce que dos subidas son la misma carpeta."""
    huella: list[tuple[str, int]] = []
    try:
        for ruta in insumos.rglob("*"):
            if ruta.is_file():
                huella.append((ruta.relative_to(insumos).as_posix(), ruta.stat().st_size))
    except OSError:
        return []
    return sorted(huella)


def _normal(nombre: str) -> str:
    return " ".join(nombre.split()).casefold()


MAX_REPETIDOS = 5


@router.post(
    "/api/casos/repetidos",
    response_model=RepetidosRespuesta,
    responses={400: {"description": "La subida no es válida (ver `detail`)."}},
)
def comprobar_repetidos(cuerpo: SubidaPrevia) -> dict[str, Any]:
    """Avisa, sin impedir nada, de los casos que ya tienen los mismos archivos (ruta y tamaño) o el mismo nombre escrito."""
    from tutela2 import server

    try:
        rutas = [server.sanear_ruta(a.ruta) for a in cuerpo.archivos]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    sizes = {r: a.tam for r, a in zip(rutas, cuerpo.archivos)}
    visibles = [r for r in rutas if not server.es_oculta(r)]
    finales = server.quitar_carpeta_raiz(visibles)
    huella = sorted(("/".join(f), sizes[v]) for v, f in zip(visibles, finales))
    escrito = _normal(cuerpo.nombre or "")
    raiz = server.casos_dir()
    repetidos: list[dict[str, str]] = []
    if raiz.is_dir():
        for caso_id in resumen_caso.nombres_de_casos(raiz):
            nombre = resumen_caso._nombre(raiz / caso_id)
            if huella and _huella_de_insumos(raiz / caso_id / "insumos") == huella:
                repetidos.append({"id": caso_id, "nombre": nombre, "motivo": "archivos"})
            elif escrito and _normal(nombre) == escrito:
                repetidos.append({"id": caso_id, "nombre": nombre, "motivo": "nombre"})
    repetidos.sort(key=lambda r: (r["motivo"] != "archivos", not escrito or _normal(r["nombre"]) != escrito))
    return {"repetidos": repetidos[:MAX_REPETIDOS]}


def _crear_carpetas(base: Path, partes: tuple[str, ...]) -> None:
    # Sin parents=True: si el caso se eliminó durante la subida, falla en vez de recrear su carpeta.
    for i in range(1, len(partes) + 1):
        base.joinpath(*partes[:i]).mkdir(exist_ok=True)


def _validar_subida(rutas: list[tuple[str, ...]]) -> None:
    """Rechaza, con un mensaje que dice qué hacer, lo que la ingesta no podría leer o el sistema de archivos no guardaría."""
    from tutela2 import server

    for ruta in rutas:
        for parte in ruta:
            if len(parte.encode("utf-8")) > server.MAX_BYTES_NOMBRE:
                raise HTTPException(
                    400,
                    f"El nombre «{parte[:60]}…» es demasiado largo: un archivo o una carpeta admite hasta {server.MAX_BYTES_NOMBRE} bytes "
                    "(una letra con tilde ocupa 2). Renómbrelo y vuelva a subir la carpeta.",
                )
    clasificadas = ingest.clasificar_rutas(rutas)
    if clasificadas.leidos:
        return
    if clasificadas.ignorados and not clasificadas.omitidos:
        raise HTTPException(
            400,
            "Lo que eligió solo trae carpetas de segunda instancia («" + "», «".join(clasificadas.ignorados) + "»), que no se leen. "
            "Suelte la carpeta 01PrimeraInstancia o la carpeta completa del caso.",
        )
    raise HTTPException(
        400,
        f"Lo que eligió no trae ningún documento que el sistema pueda leer ({EXTENSIONES_LEIDAS}). Si descargó el expediente "
        "como .zip, descomprímalo y suelte la carpeta 01PrimeraInstancia; si son imágenes o fotos, conviértalas a PDF.",
    )


def _nombre_del_caso(nombre: str | None, raiz_comun: str | None) -> str:
    escrito = (nombre or "").strip()
    if len(escrito) > MAX_NOMBRE_CASO:
        raise HTTPException(
            400, f"El nombre del caso es demasiado largo ({len(escrito)} caracteres): use hasta {MAX_NOMBRE_CASO}."
        )
    return escrito or (raiz_comun or "caso")[:MAX_NOMBRE_CASO].strip() or "caso"


def _archivos_de_la_subida(files: list[UploadFile]) -> tuple[list[tuple[UploadFile, tuple[str, ...]]], str | None]:
    """Cada archivo con su ruta ya saneada y sin la carpeta raíz común, y el nombre de esa carpeta (o None); rechaza con 400 lo que no se leería."""
    from tutela2 import server

    try:
        rutas = [server.sanear_ruta(f.filename) for f in files]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    pares = [(f, r) for f, r in zip(files, rutas) if not server.es_oculta(r)]
    if not pares:
        raise HTTPException(400, "No se recibió ningún archivo.")
    originales = [r for _, r in pares]
    rutas_finales = server.quitar_carpeta_raiz(originales)
    repetidas = sorted("/".join(r) for r, n in Counter(rutas_finales).items() if n > 1)
    if repetidas:
        raise HTTPException(400, f"Hay archivos con la misma ruta: {', '.join(repetidas)}.")
    raiz_comun = originales[0][0] if len(rutas_finales[0]) != len(originales[0]) else None
    _validar_subida(rutas_finales)
    return [(f, ruta) for (f, _), ruta in zip(pares, rutas_finales)], raiz_comun


@router.post(
    "/api/casos",
    response_model=CasoCreado,
    responses={400: {"description": "La subida no se puede guardar (sin documentos legibles, nombre demasiado largo, más de 1000 archivos o rutas repetidas); `detail` dice qué hacer."}},
)
def crear_caso(nombre: str | None = Form(None), files: list[UploadFile] = File(...)) -> dict[str, Any]:
    from tutela2 import formato_global, server

    pares, raiz_comun = _archivos_de_la_subida(files)
    nombre = _nombre_del_caso(nombre, raiz_comun)

    caso_id, caso_dir = server._crear_dir_caso(nombre)
    insumos = (caso_dir / "insumos").resolve()
    try:
        for f, ruta in pares:
            destino = insumos.joinpath(*ruta)
            try:
                if not destino.resolve().is_relative_to(insumos):
                    raise HTTPException(400, f"Ruta no permitida: {'/'.join(ruta)}")
                _crear_carpetas(insumos.parent, ("insumos", *ruta[:-1]))
                with destino.open("wb") as out:
                    shutil.copyfileobj(f.file, out)
            except FileNotFoundError as exc:
                raise HTTPException(404, "Caso no encontrado.") from exc
            except (FileExistsError, NotADirectoryError, IsADirectoryError) as exc:
                raise HTTPException(400, f"La ruta {'/'.join(ruta)} choca con otra: un nombre no puede ser archivo y carpeta a la vez.") from exc
            except OSError as exc:
                if exc.errno != errno.ENAMETOOLONG:
                    raise
                raise HTTPException(400, f"La ruta {'/'.join(ruta)} es demasiado larga para guardarla. Acorte los nombres de las carpetas y vuelva a subir.") from exc
        try:
            (caso_dir / resumen_caso.NOMBRE).write_text(nombre, encoding="utf-8")
            formato_global.copiar_a_caso(caso_dir)
            termino.crear(caso_dir)
        except FileNotFoundError as exc:
            if caso_dir.is_dir():
                raise
            raise HTTPException(404, "Caso no encontrado.") from exc
    except BaseException:
        shutil.rmtree(caso_dir, ignore_errors=True)
        raise
    try:
        resumen_caso.actualizar(caso_dir)
    except Exception:
        log.warning("No se pudo escribir el resumen inicial de %s", caso_id, exc_info=True)
    log.info("Caso %s creado con %d archivos", caso_id, len(pares))
    return {"id": caso_id, "n_insumos": len(pares)}


def _comprobar_que_acepta_documentos(caso_id: str, caso_dir: Path) -> None:
    """Solo se agregan documentos con el caso quieto y antes de redactar: lo redactado dependió de los documentos que había."""
    from tutela2 import server

    raiz = server.casos_dir()
    if any(j["estado"] == "corriendo" and (j["caso"] == caso_id or (raiz / j["caso"]).resolve() == caso_dir) for j in server.JOBS.values()):
        raise HTTPException(409, "Hay una ejecución en curso para este caso. Espere a que termine para agregar documentos.")
    if not caso_dir.is_dir():
        raise HTTPException(404, "Caso no encontrado.")
    trabajo = descarte.trabajo_previo(caso_dir)
    if trabajo:
        raise HTTPException(
            409,
            f"La redacción de este caso ya inició (tiene {descarte.enumerar(trabajo)}) y ya no se pueden agregar documentos: lo redactado se basó en los que había. "
            "Para incluirlos, suba el expediente completo como un caso nuevo; este se puede eliminar desde la lista de casos y queda 30 días en la papelera.",
        )


@router.post(
    "/api/casos/{caso_id}/insumos",
    response_model=InsumosAgregados,
    responses={
        400: {"description": "La subida no se puede guardar: nada legible, rutas inválidas o repetidas, o un archivo distinto en la misma ruta; `detail` dice qué hacer."},
        404: {"description": "Caso no encontrado."},
        409: {"description": "Hay una ejecución en curso o la redacción del caso ya inició."},
    },
)
def agregar_insumos(caso_id: str, files: list[UploadFile] = File(...)) -> dict[str, Any]:
    """Agrega archivos a ``insumos/`` de un caso que aún no inició la redacción. No reemplaza archivos, no lee ni llama a ningún modelo."""
    from tutela2 import server

    caso_dir = server._dir_caso(caso_id)
    if (server.casos_dir() / caso_id).is_symlink():
        raise HTTPException(404, "Caso no encontrado.")
    pares, _ = _archivos_de_la_subida(files)
    _comprobar_que_acepta_documentos(caso_id, caso_dir)
    paso = agregar.preparar(server.casos_dir())
    try:
        subidas = agregar.guardar(paso, [(ruta, f.file) for f, ruta in pares])
        with server._LOCK:
            _comprobar_que_acepta_documentos(caso_id, caso_dir)
            try:
                resultado = agregar.confirmar(caso_dir, subidas)
            except agregar.ConflictoInsumos as exc:
                raise HTTPException(400, str(exc)) from exc
    finally:
        agregar.descartar(paso)
    if resultado.agregados:
        try:
            resumen_caso.actualizar(caso_dir)
        except Exception:
            log.warning("No se pudo actualizar el resumen de %s", caso_id, exc_info=True)
    log.info("Caso %s: %d archivos agregados, %d ya estaban", caso_id, len(resultado.agregados), len(resultado.repetidos))
    return {
        "id": caso_id,
        "agregados": len(resultado.agregados),
        "repetidos": len(resultado.repetidos),
        "n_insumos": server._contar_insumos(caso_dir),
        "sin_leer": len(agregar.pendientes(caso_dir)),
    }


def _caso_dir(caso_id: str) -> Path:
    from tutela2 import server

    return server._dir_caso(caso_id)


def _respuesta_termino(caso_dir: Path) -> dict[str, Any]:
    return termino.describir(caso_dir, resumen_caso._leer_estado(caso_dir))


@router.get("/api/casos/{caso_id}/termino", response_model=TerminoRespuesta)
def leer_termino(caso_dir: Path = Depends(_caso_dir)) -> dict[str, Any]:
    return _respuesta_termino(caso_dir)


@router.put("/api/casos/{caso_id}/termino", response_model=TerminoRespuesta)
def fijar_termino(cuerpo: Termino, caso_dir: Path = Depends(_caso_dir)) -> dict[str, Any]:
    try:
        termino.guardar_termino(caso_dir, cuerpo)
    except OSError as exc:
        log.exception("No se pudo guardar el término de %s", caso_dir.name)
        codigo, mensaje = almacenamiento.respuesta_http(exc, caso_dir, "No se pudo guardar el término")
        raise HTTPException(codigo, mensaje) from exc
    try:
        resumen_caso.actualizar(caso_dir)
    except Exception:
        log.warning("No se pudo actualizar el resumen de %s", caso_dir.name, exc_info=True)
    return _respuesta_termino(caso_dir)


def _purgar_papelera(raiz: Path) -> None:
    try:
        papelera.purgar(raiz)
    except Exception:
        log.warning("No se pudo purgar la papelera", exc_info=True)


@router.delete(
    "/api/casos/{caso_id}",
    response_model=CasoEliminado,
    responses={404: {"description": "Caso no encontrado."}, 409: {"description": "Hay una ejecución en curso para este caso."}},
)
def eliminar_caso(caso_id: str) -> dict[str, Any]:
    from tutela2 import server

    server._dir_caso(caso_id)
    raiz = server.casos_dir().resolve()
    with server._LOCK:
        if any(j["caso"] == caso_id and j["estado"] == "corriendo" for j in server.JOBS.values()):
            raise HTTPException(409, "Hay una ejecución en curso para este caso. Espere a que termine para eliminarlo.")
        if not (raiz / caso_id).is_dir():
            raise HTTPException(404, "Caso no encontrado.")
        entrada = papelera.mover(raiz, caso_id)
    # Las consultas de vigencia que esperaba el caso ya no le sirven a nadie: no se envían.
    vigencia.COLA.retirar(raiz / caso_id)
    log.info("Caso %s enviado a la papelera como %s", caso_id, entrada)
    _purgar_papelera(raiz)
    return {"id": caso_id, "papelera": entrada}


@router.post(
    "/api/papelera/{entrada}/restaurar",
    response_model=CasoRestaurado,
    responses={404: {"description": "No se encontró el caso en la papelera."}, 409: {"description": "Ya hay otro caso con ese identificador."}},
)
def restaurar_caso(entrada: str) -> dict[str, Any]:
    from tutela2 import server

    raiz = server.casos_dir().resolve()
    with server._LOCK:
        encontrada = papelera.entrada_existente(raiz, entrada)
        if encontrada is None:
            raise HTTPException(404, "No se encontró el caso en la papelera.")
        caso_id, origen = encontrada
        destino = raiz / caso_id
        if destino.exists() or destino.is_symlink():
            raise HTTPException(409, "Ya hay otro caso con ese identificador.")
        origen.rename(destino)
    log.info("Caso %s restaurado desde la papelera (%s)", caso_id, entrada)
    return {"id": caso_id}
