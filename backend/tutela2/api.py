from __future__ import annotations

import ast
import copy
import json
import logging
import shutil
import sqlite3
import threading
from collections.abc import Callable
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator, get_args

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import ValidationError

from tutela2 import config as cfgmod
from tutela2 import ediciones as ed
from tutela2 import (
    agencia,
    agregar,
    almacenamiento,
    citas,
    confirmacion_citas,
    contexto_documentos,
    correcciones,
    descarte,
    estado_apoderados,
    eventos,
    expediente,
    fallos,
    graph,
    hilos,
    ingest,
    lint,
    llm,
    marcadores_reparto,
    prompts,
    registro_apoderados,
    render,
    resumen_caso,
    riesgo_salida,
    salidas,
    validacion,
    vigencia,
)
from tutela2.config import Config
from tutela2.models import CitaVerificada, DatosAuto, Decision, Ingesta, Metadatos, Rol, normalizar_decision

log = logging.getLogger("tutela2")


def config_default() -> dict:
    return Config().model_dump()


def prompts_default() -> dict[str, str]:
    return prompts.prompts_default()


def _respuesta(
    estado: str,
    caso_dir: Path,
    *,
    ok: bool = True,
    payload: dict | None = None,
    resumen: dict | None = None,
    error: str | None = None,
) -> dict:
    return {
        "ok": ok,
        "estado": estado,
        "payload": payload,
        "salidas": salidas.listar(caso_dir),
        "resumen": resumen or {},
        "error": error,
    }


def _con_mayuscula(texto: str) -> str:
    return texto[:1].upper() + texto[1:]


def _doc_resumen(ing: Ingesta, d: Any, visible: Callable[[str], str]) -> dict:
    return {
        "doc_id": d.doc_id,
        "ruta": d.ruta,
        "nombre": d.nombre,
        "rol": d.rol,
        "rol_origen": d.rol_origen,
        "evidencia": visible(d.evidencia),
        "paginas": len(d.paginas),
        "paginas_sin_texto": sum(1 for p in d.paginas if p.sin_texto),
        "ruido": d.ruido,
        "ajeno": d.doc_id in ing.docs_ajenos,
        "revisar": d.doc_id in ing.docs_revisar and not d.ruido,
        "jev_rol": d.jev_rol,
        "jev_confianza": d.jev_confianza,
        "jev_umbral": d.jev_umbral,
        "motivo_ilegible": d.motivo_ilegible or None,
        "rol_si_es_del_caso": d.rol_si_es_del_caso if d.rol == "otro" and d.rol_origen != "usuario" else None,
        "motivo_pertenencia": _con_mayuscula(visible(d.motivo_pertenencia)) if d.motivo_pertenencia and not d.ruido else None,
    }


def _resumen_ingesta(caso_dir: Path, ing: Ingesta) -> dict:
    visible = ingest.con_nombres_de_archivo(ing)
    ruidosos = {d.doc_id for d in ing.documentos if d.ruido}
    try:
        guardado = expediente.leer_auto(caso_dir)
        auto_ilegible = False
    except expediente.AutoIlegible as e:
        guardado = e.recuperado
        auto_ilegible = True
    md = expediente.metadatos_con_partes(ing.metadatos, guardado)
    efectivo = expediente.auto_efectivo(caso_dir, md, guardado or DatosAuto())
    auto = efectivo.model_dump(mode="json", exclude={"accionada_revisada", *expediente.campos_de_agencia_vacios(efectivo)})
    auto["accionada"] = "; ".join(md.accionadas) or None
    return {
        "n_documentos": len(ing.documentos),
        "documentos": [_doc_resumen(ing, d, visible) for d in ing.documentos],
        "faltantes": ing.faltantes,
        "obligatorios_sin_texto": [d.doc_id for d in ingest.obligatorios_sin_texto(ing)],
        "sin_lectura": [d.doc_id for d in ing.documentos_sin_lectura()],
        "esperados_faltantes": ing.esperados_faltantes,
        "alertas": [visible(a) for a in _alertas_de_partes(ing, guardado, md) if a not in ing.alertas_servidor],
        "alertas_servidor": ing.alertas_servidor,
        "docs_ajenos": ing.docs_ajenos,
        "docs_revisar": [i for i in ing.docs_revisar if i not in ruidosos],
        "sin_leer": agregar.pendientes(caso_dir),
        "metadatos": md.model_dump(mode="json"),
        "auto": auto,
        "auto_ilegible": auto_ilegible,
    }


def _alertas_de_partes(ing: Ingesta, guardado: DatosAuto | None, md: Metadatos) -> list[str]:
    anterior = expediente.accionada_anterior(guardado)
    alertas = ing.alertas
    if agencia.confirmada(md):
        alertas = [*(a for a in alertas if not agencia.es_alerta_de_deteccion(a)), agencia.alerta_confirmada(md)]
    if not anterior or anterior == ", ".join(md.accionadas):
        return alertas
    aviso = (
        f"El auto anterior guardó «{anterior}» separado por comas; no se puede distinguir qué comas son parte de un nombre. "
        "Se conservan los datos de la lectura. Revise el campo Accionada en Documentos y guarde las correcciones; separe varias partes con punto y coma."
    )
    return [*alertas, aviso]


def _resumen(valores: dict) -> dict:
    decisiones = valores.get("decisiones") or []
    return {
        "metadatos": marcadores_reparto.limpiar_metadatos(valores.get("metadatos")),
        "jev_metadatos": valores.get("jev_metadatos"),
        "apertura": valores.get("apertura"),
        "consideraciones": valores.get("consideraciones"),
        "citas": valores.get("citas") or [],
        "caso_concreto": valores.get("caso"),
        "decision": decisiones[-1] if decisiones else None,
        "alertas": valores.get("alertas") or {},
        "errores": valores.get("errores") or [],
        "reglas_sin_cumplir": graph.reglas_sin_cumplir(valores.get("alertas")),
        "bitacora": valores.get("bitacora") or [],
        "salidas": valores.get("salidas") or {},
    }


def _borrar_hilo(caso_dir: Path) -> None:
    for sufijo in ("", "-wal", "-shm"):
        (caso_dir / f"hilo.sqlite{sufijo}").unlink(missing_ok=True)
    (caso_dir / "decision.json").unlink(missing_ok=True)
    (caso_dir / fallos.ARCHIVO).unlink(missing_ok=True)
    (caso_dir / ed.ARCHIVO).unlink(missing_ok=True)
    (caso_dir / ed.LOG).unlink(missing_ok=True)


@contextmanager
def _grafo(caso_dir: Path, cfg: Config, cliente: Any = None) -> Iterator[tuple[Any, dict]]:
    conexion = sqlite3.connect(caso_dir / "hilo.sqlite", check_same_thread=False)
    try:
        checkpointer = SqliteSaver(conexion)
        hilo = hilos.configuracion(checkpointer, caso_dir)
        yield graph.construir(cfg, cliente, checkpointer, caso_dir=caso_dir.resolve()), hilo
    finally:
        conexion.close()


_LECTOR: Any = None
_CANDADO_LECTOR = threading.Lock()


@contextmanager
def _grafo_de_lectura(caso_dir: Path) -> Iterator[tuple[Any, dict]]:
    """Grafo para leer el estado sin ejecutar nada: compilar el de LangGraph cuesta más que leer el checkpoint.

    Los nodos y los canales no cambian de un caso a otro (solo los cierres de los nodos usan la configuración y el
    cliente, y get_state no los ejecuta), así que se compila una vez y cada lectura toma una copia con su propio SqliteSaver.
    """
    global _LECTOR
    if _LECTOR is None:
        with _CANDADO_LECTOR:
            if _LECTOR is None:
                _LECTOR = graph.construir(Config(), None, None)
    conexion = sqlite3.connect(caso_dir / "hilo.sqlite", check_same_thread=False)
    try:
        lector = copy.copy(_LECTOR)
        lector.checkpointer = SqliteSaver(conexion)
        yield lector, hilos.configuracion(lector.checkpointer, caso_dir)
    finally:
        conexion.close()


def _mensaje_error(error: Any) -> str:
    if isinstance(error, BaseException):
        return str(error.args[0]) if error.args and isinstance(error.args[0], str) else str(error)
    texto = str(error)
    try:
        nodo = ast.parse(texto, mode="eval").body
        if isinstance(nodo, ast.Call) and nodo.args and not nodo.keywords:
            valor = ast.literal_eval(nodo.args[0])
            if isinstance(valor, str):
                return valor
    except (SyntaxError, ValueError):
        pass
    return texto


def _a_medias(etapa: str, fallas: str, *, al_terminar: bool = False) -> str:
    fallas = fallas.strip()
    if fallas and fallas[-1] not in ".!?":
        fallas += "."
    reanudar = "" if "Continuar" in fallas else "Use «Continuar» para reanudarlo."
    donde = f"al terminar {etapa}" if al_terminar else f"en {etapa}"
    return " ".join(p for p in (f"El proceso quedó a medias {donde}.", fallas, reanudar) if p)


NODO_FINAL = "ensamblar"


def _grafo_cerrado(snap: Any) -> bool:
    """El grafo llegó a su fin y ese fin ya está en un checkpoint propio.

    LangGraph guarda lo que devuelve un nodo (``put_writes``) y, en otra transacción, el checkpoint del paso siguiente
    (``put``). Si el proceso muere entre las dos, ``get_state`` no trae ``next`` (todas las tareas de ese paso ya tienen su
    resultado) pero sí las tareas, con sus resultados ya aplicados a los valores: se ve igual que un grafo terminado.
    Solo el último nodo lleva a ese estado por su cuenta; cualquier otra tarea sin cerrar es un paso que aún no terminó.
    """
    return not snap.next and all(t.name == NODO_FINAL for t in snap.tasks)


def _decision_guardada(caso_dir: Path) -> Decision | None:
    """La decisión de decision.json si el archivo existe, se puede interpretar y es una decisión que decide el caso (acción, resultado y eje); si no, ``None``.

    No vuelve a aplicar ``Decision.errores()``: parte de esas reglas dependen de la fecha de hoy y un fallo ya generado no
    puede dejar de estar terminado porque pase el tiempo.
    """
    try:
        decision = Decision.model_validate_json((caso_dir / "decision.json").read_bytes())
    except (OSError, ValueError):
        return None
    return decision if decision.accion == "decidir" and decision.resultado and decision.eje.strip() else None


SIN_DECISION = (
    "El proceso de este caso figura como terminado, pero no hay una decisión guardada que lo respalde (el archivo de la "
    "decisión falta o no se puede leer). No se da por terminado ni se puede generar el fallo. "
    "Avise a quien administra la herramienta antes de volver a procesar los documentos."
)
SALIDAS_FALTANTES = (
    "La decisión quedó registrada, pero faltan archivos finales en esta carpeta. "
    "Pida al administrador recuperar las salidas de este caso de una copia completa. "
    "No vuelva a procesar los documentos."
)


def _decision_faltante(valores: dict, caso_dir: Path) -> bool:
    """Si un grafo cerrado no tiene la decisión que lo respalda: ni en el historial ni en decision.json."""
    decisiones = valores.get("decisiones") or []
    return not decisiones or (decisiones[-1] or {}).get("accion") != "decidir" or _decision_guardada(caso_dir) is None


def _salidas_faltantes(valores: dict, caso_dir: Path) -> bool:
    existentes = set(salidas.listar(caso_dir))
    return bool(set(valores.get("salidas") or {}) - existentes) or not salidas.hay_fallo(existentes)


def _clasificar(snap: Any) -> tuple[str, dict | None, str | None]:
    pendientes = [i for t in snap.tasks for i in t.interrupts]
    if pendientes:
        return "esperando_decision", pendientes[0].value, None
    if snap.next:
        fallas = "; ".join(_mensaje_error(t.error) for t in snap.tasks if t.error)
        return "error", None, _a_medias(", ".join(_ETAPAS.get(n, n) for n in snap.next), fallas)
    if not _grafo_cerrado(snap):
        return "error", None, _a_medias(", ".join(_ETAPAS.get(t.name, t.name) for t in snap.tasks), "", al_terminar=True)
    if snap.values:
        return "terminado", None, None
    return "sin_iniciar", None, None


def _clasificar_caso(snap: Any, caso_dir: Path) -> tuple[str, dict | None, str | None]:
    """El estado del caso: lo que dice el checkpoint, y «terminado» solo con la decisión que lo respalda.

    Con los archivos finales perdidos el caso sigue terminado para las órdenes que los vuelven a armar (regenerar el fallo,
    rehacer el caso concreto); ``_clasificar_visible`` es lo que se le muestra a quien revisa.
    """
    estado, payload, error = _clasificar(snap)
    if estado == "terminado" and _decision_faltante(dict(snap.values), caso_dir):
        return "error", None, SIN_DECISION
    return estado, payload, error


def _clasificar_visible(snap: Any, caso_dir: Path) -> tuple[str, dict | None, str | None]:
    """El estado que se muestra: «terminado» exige además los archivos finales que el historial registra y el .docx del fallo."""
    estado, payload, error = _clasificar_caso(snap, caso_dir)
    if estado == "terminado" and _salidas_faltantes(dict(snap.values), caso_dir):
        return "error", None, SALIDAS_FALTANTES
    return estado, payload, error


def _regenerar_previo(caso_dir: Path, cfg: Config, valores: dict, capa: dict) -> None:
    render.render_previo(ed.aplicar({**valores, "caso_dir": str(caso_dir)}, capa), cfg, salidas.trabajo(caso_dir) / "previo.docx")


def _guardar_capa(caso_dir: Path, cfg: Config, valores: dict, antes: dict, capa: dict, eventos: list[dict]) -> None:
    """Renderiza el previo con la capa candidata y solo entonces la guarda y la registra.

    Si el render falla no queda una capa guardada que el previo (y su hash) no refleje; si falla el guardado, el
    previo se vuelve a generar con la capa anterior. Si, ya guardada la capa, falla solo la línea de auditoría, la
    capa y el previo ya son coherentes y no se deshace nada.
    """
    _regenerar_previo(caso_dir, cfg, valores, capa)
    try:
        ed.guardar(caso_dir, capa)
    except BaseException:
        with suppress(Exception):
            _regenerar_previo(caso_dir, cfg, valores, antes)
        raise
    for evento in eventos:
        ed.registrar(caso_dir, **evento)


def _sincronizar(caso_dir: Path, cfg: Config, valores: dict, regenerar: bool = False) -> tuple[dict, bool]:
    leida = ed.leer(caso_dir)
    capa, eventos = ed.sincronizar(valores, leida)
    cambio = bool(eventos) or capa != leida
    if cambio:
        _guardar_capa(caso_dir, cfg, valores, leida, capa, eventos)
    elif regenerar:
        _regenerar_previo(caso_dir, cfg, valores, capa)
    return capa, cambio


def _leer_estado(g: Any, hilo: dict, cfg: Config, caso_dir: Path, regenerar_previo: bool = False) -> dict:
    snap = g.get_state(hilo)
    estado, payload, error = _clasificar_visible(snap, caso_dir)
    valores = dict(snap.values)
    if estado == "esperando_decision" and regenerar_previo:
        _sincronizar(caso_dir, cfg, valores, regenerar=True)
    if estado == "esperando_decision":
        payload = {**payload, "previo_sha256": _huella_previo(caso_dir), "punto_decision": correcciones.punto(snap)}
    tope = _mensaje_tope(snap, cfg, caso_dir) if estado == "error" else None
    respuesta = _respuesta(
        estado, caso_dir, ok=estado != "error", payload=payload, resumen=_resumen(valores), error=tope or error
    )
    respuesta["tope_intentos"] = tope is not None
    if estado == "error":
        respuesta["sugerencia_esfuerzo"] = _sugerencia_esfuerzo(snap, cfg, caso_dir)
    if estado == "error" and _grafo_cerrado(snap):
        respuesta["salidas_incompletas"] = True
    if estado == "esperando_decision" and valores.get("ingesta") is not None:
        plan = contexto_documentos.caso_concreto(Ingesta.model_validate(valores["ingesta"]), cfg)
        respuesta["resumen"]["avisos_contexto"] = [r.aviso(caso=True, previo=True) for r in plan.recortes]
    if estado == "esperando_decision" and valores.get("restauracion_correccion"):
        respuesta["correccion_descartada"] = True
    if estado == "error":
        if correcciones.en_restauracion(snap):
            respuesta["correccion_descartable"] = correcciones.punto(snap)
        else:
            try:
                correcciones.plan(snap, caso_dir)
            except correcciones.NoDescartable:
                pass
            except Exception:
                log.warning("No se pudo comprobar si se puede descartar la corrección de %s", caso_dir.name, exc_info=True)
            else:
                respuesta["correccion_descartable"] = correcciones.punto(snap)
    return respuesta


HILO_DANADO = almacenamiento.HILO_DANADO
_hilo_ilegible = almacenamiento.hilo_ilegible


def _fallo(caso_dir: Path, e: Exception) -> dict:
    del_disco = almacenamiento.describir(e, caso_dir)
    if del_disco:
        log.error("Falló la operación sobre %s: %s", caso_dir.name, del_disco)
    elif isinstance(e, ArchivoIlegible):
        log.error("Falló la operación sobre %s: %s (%s)", caso_dir.name, e, e.__cause__)
    elif isinstance(e, cfgmod.ConfigInvalida):
        log.error("Falló la operación sobre %s: %s", caso_dir.name, e)
    else:
        log.exception("Falló la operación sobre %s", caso_dir.name)
    if _hilo_ilegible(e):
        respuesta = _respuesta("error", caso_dir, ok=False, error=HILO_DANADO)
        respuesta["historial_perdido"] = True
        respuesta["trabajo_previo"] = descarte.trabajo_previo(caso_dir)
        return respuesta
    return _respuesta("error", caso_dir, ok=False, error=del_disco or str(e) or type(e).__name__)


class ArchivoIlegible(Exception):
    """Un archivo del caso que la aplicación escribió (``caso.json``) no se puede interpretar; el mensaje ya está en español."""


INGESTA_ILEGIBLE = (
    "No se pudo leer el resultado de la lectura de este caso (caso.json está dañado o es de una versión anterior). "
    "Pulse «Procesar los documentos» para volver a leerlos; se pierden los roles que corrigió a mano."
)
ROLES_NO_CONSERVADOS = (
    "No se pudo leer la lectura anterior del caso (caso.json estaba dañado): los documentos se leyeron de nuevo "
    "y los roles que se habían corregido a mano no se conservaron. Revise los roles."
)


def _cargar_ingesta(caso_dir: Path) -> Ingesta | None:
    caso_json = caso_dir / "caso.json"
    if not caso_json.exists():
        return None
    try:
        return Ingesta.model_validate_json(caso_json.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ArchivoIlegible(INGESTA_ILEGIBLE) from e


def _respuesta_revision(caso_dir: Path, ing: Ingesta, cfg: Config) -> dict:
    estado = "revision" if ing.completo else "incompleto"
    resumen = _resumen_ingesta(caso_dir, ing)
    plan = contexto_documentos.apertura(ing, cfg.max_chars_documento)
    resumen["avisos_contexto"] = [r.aviso(previo=True) for r in plan.recortes]
    resumen["riesgo_salida"] = riesgo_salida.estimar_apertura(plan, cfg)
    return _respuesta(estado, caso_dir, resumen=resumen)


def _revision_con_config(caso_dir: Path, ing: Ingesta) -> dict:
    """Los documentos por revisar aunque el config.json no se pueda usar: la pantalla avisa antes de iniciar y no oculta lo ya leído."""
    try:
        return _respuesta_revision(caso_dir, ing, cfgmod.cargar(caso_dir))
    except cfgmod.ConfigInvalida as e:
        respuesta = _respuesta_revision(caso_dir, ing, Config())
        respuesta.update(ok=False, error=str(e))
        return respuesta


def _generar_previos(caso_dir: Path, ing: Ingesta, cfg: Config, efectivo: DatosAuto, guardar_auto: DatosAuto | None = None) -> None:
    expediente.generar_previos(caso_dir, ing, cfg, efectivo, guardar_auto)
    requerimiento = salidas.trabajo(caso_dir) / "requerimiento.docx"
    if ing.completo:
        requerimiento.unlink(missing_ok=True)
    else:
        guardado = guardar_auto if guardar_auto is not None else expediente.leer_auto(caso_dir)
        md = expediente.metadatos_con_partes(ing.metadatos, guardado)
        render.render_requerimiento(ing.model_copy(update={"metadatos": md}), cfg, requerimiento)


def _rechazo_descarte(caso_dir: Path, trabajo: list[str], cmd: descarte.Comando) -> dict:
    """Respuesta de «nuevo», «iniciar» o «revisar» que se negó a descartar trabajo sin confirmación; no toca nada."""
    texto = descarte.mensaje(trabajo, cmd)
    if cmd != "revisar":
        texto += " Para hacerlo de todos modos, confirme el descarte (en la línea de comandos: --descartar)."
    try:
        actual = estado(caso_dir)["estado"]
    except Exception:
        actual = "error"
    respuesta = _respuesta(actual, caso_dir, ok=False, error=texto)
    respuesta["trabajo_previo"] = trabajo
    return respuesta


def _descartar_trabajo(caso_dir: Path) -> str | None:
    """Borra el hilo, la decisión y las salidas. Si había trabajo, antes lo copia a la papelera y devuelve la entrada.

    Si la copia falla (``descarte.ErrorRespaldo``) no se borra nada.
    """
    trabajo = descarte.trabajo_previo(caso_dir)
    entrada = descarte.respaldar(caso_dir) if trabajo else None
    if trabajo:
        log.warning(
            "%s: se descarta el trabajo anterior (%s) y se reinicia el caso; copia en la papelera: %s.",
            caso_dir.name,
            descarte.enumerar(trabajo),
            entrada,
        )
    _borrar_hilo(caso_dir)
    registro_apoderados.borrar(caso_dir)
    # Las consultas de vigencia que esperaba el caso anterior ya no le sirven a nadie.
    vigencia.COLA.retirar(caso_dir)
    shutil.rmtree(salidas.raiz(caso_dir), ignore_errors=True)
    return entrada


@resumen_caso.tras_transicion
def nuevo(caso_dir: str | Path, descartar: bool = False, solo_agregados: bool = False) -> dict:
    """Lee el expediente. Con ``solo_agregados`` no se vuelve a consultar a Jev por los archivos que ya tenían su opinión."""
    caso_dir = Path(caso_dir).resolve()
    try:
        trabajo = descarte.trabajo_previo(caso_dir)
        if trabajo and not descartar:
            return _rechazo_descarte(caso_dir, trabajo, "nuevo")
        cfg = cfgmod.cargar(caso_dir)
        roles_usuario: dict[str, str] = {}
        try:
            previa = _cargar_ingesta(caso_dir)
            roles_perdidos = False
        except ArchivoIlegible as e:
            log.warning("%s: se vuelve a leer el expediente sin los roles anteriores (%s)", caso_dir.name, e.__cause__)
            previa, roles_perdidos = None, True
        if previa is not None:
            roles_usuario = {d.sha256: d.rol for d in previa.documentos if d.rol_origen == "usuario"}
        ing = ingest.ingerir(caso_dir, cfg, previa=previa) if solo_agregados and previa is not None else ingest.ingerir(caso_dir, cfg)
        if roles_perdidos:
            ing = ing.model_copy(update={"alertas": [ROLES_NO_CONSERVADOS, *ing.alertas]})
        if previa is not None and previa.llamadas_jev:
            ing = ing.model_copy(update={"llamadas_jev": [*previa.llamadas_jev, *ing.llamadas_jev]})
        if roles_usuario:
            roles = {d.doc_id: roles_usuario[d.sha256] for d in ing.documentos if d.sha256 in roles_usuario}
            if roles:
                ing = ingest.reaplicar(ing, roles)
        try:
            efectivo = expediente.auto_efectivo(caso_dir, ing.metadatos)
        except expediente.AutoIlegible as e:
            if trabajo:
                return _respuesta("error", caso_dir, ok=False, error=str(e))
            almacenamiento.escribir_atomico(caso_dir / "caso.json", ing.model_dump_json(indent=2))
            agregar.limpiar(caso_dir)
            return _respuesta_revision(caso_dir, ing, cfg)
        # La ingesta ya salió bien: solo ahora se descarta, así que una ingesta fallida no destruye el trabajo.
        respaldo = _descartar_trabajo(caso_dir)
        almacenamiento.escribir_atomico(caso_dir / "caso.json", ing.model_dump_json(indent=2))
        agregar.limpiar(caso_dir)
        _generar_previos(caso_dir, ing, cfg, efectivo)
        respuesta = _respuesta_revision(caso_dir, ing, cfg)
        if respaldo:
            respuesta["papelera"] = respaldo
        return respuesta
    except Exception as e:
        return _fallo(caso_dir, e)


def _motivo_auto(cambios: Any) -> str | None:
    """Por qué `cambios` no puede ser un conjunto de campos del auto (no es un objeto o trae claves desconocidas), o None."""
    if not isinstance(cambios, dict):
        return "Los datos del auto deben ser un objeto con sus campos."
    campos = [campo for campo in DatosAuto.model_fields if campo in expediente.CAMPOS_AUTO]
    desconocidos = sorted(k for k in cambios if k not in campos)
    if desconocidos:
        return f"Campos del auto desconocidos: {', '.join(desconocidos)}. Los válidos son: {', '.join(campos)}."
    return None


@resumen_caso.tras_transicion
def revisar(caso_dir: str | Path, roles: dict[str, str] | None = None, auto: dict | None = None) -> dict:
    caso_dir = Path(caso_dir).resolve()
    try:
        # generar_previos rehace C01Principal y se llevaría el fallo de una redacción cuyo historial se perdió.
        perdido = descarte.trabajo_huerfano(caso_dir)
        if perdido:
            return _rechazo_descarte(caso_dir, perdido, "revisar")
        if _hilo_vigente(caso_dir):
            actual = estado(caso_dir)
            return _respuesta(
                actual["estado"], caso_dir, ok=False, error="El caso ya se inició; la revisión de documentos ya no es posible."
            )
        ing = _cargar_ingesta(caso_dir)
        if ing is None:
            return _respuesta("sin_iniciar", caso_dir, ok=False, error="El caso no tiene ingesta; use nuevo.")
        cfg = cfgmod.cargar(caso_dir)
        guardada = ing
        if auto is not None and (motivo_auto := _motivo_auto(auto)):
            return _respuesta("revision" if ing.completo else "incompleto", caso_dir, ok=False, error=motivo_auto)
        if roles:
            validos = set(get_args(Rol))
            ids = {d.doc_id for d in ing.documentos}
            malos = sorted(f"{k}={v}" for k, v in roles.items() if k not in ids or v not in validos)
            if malos:
                return _respuesta(
                    "revision" if ing.completo else "incompleto",
                    caso_dir,
                    ok=False,
                    error=f"Documento o rol inválido: {', '.join(malos)}.",
                )
            ing = ingest.reaplicar(ing, roles)
        try:
            nuevo_auto = expediente.auto_con_cambios(caso_dir, ing.metadatos, auto) if auto is not None else None
            efectivo = expediente.auto_efectivo(caso_dir, ing.metadatos, nuevo_auto)
        except expediente.AutoIlegible as e:
            respuesta = _respuesta_revision(caso_dir, guardada, cfg)
            respuesta.update(ok=False, error=str(e))
            return respuesta
        except expediente.AutoInvalido as e:
            # Antes de escribir nada: unos roles que sí eran válidos tampoco se guardan con un auto rechazado.
            respuesta = _respuesta_revision(caso_dir, guardada, cfg)
            respuesta.update(ok=False, error=str(e), errores=e.errores)
            return respuesta
        except ValidationError as e:
            return _respuesta(
                "revision" if ing.completo else "incompleto",
                caso_dir,
                ok=False,
                error=f"Datos del auto no válidos: {validacion.motivos(e)}",
            )
        _generar_previos(caso_dir, ing, cfg, efectivo, nuevo_auto)
        if roles:
            almacenamiento.escribir_atomico(caso_dir / "caso.json", ing.model_dump_json(indent=2))
        return _respuesta_revision(caso_dir, ing, cfg)
    except Exception as e:
        respuesta = _fallo(caso_dir, e)
        if not isinstance(e, ArchivoIlegible) and not respuesta.get("historial_perdido"):
            # Un fallo inesperado no es «el caso ya se inició»: la ruta lo distingue por este código y no lo responde como 409.
            respuesta["codigo_http"] = almacenamiento.codigo_http(e) or 500
        return respuesta


@resumen_caso.tras_transicion
def iniciar(caso_dir: str | Path, descartar: bool = False, confirmar_sin_texto: list[str] | None = None) -> dict:
    caso_dir = Path(caso_dir).resolve()
    try:
        perdido = descarte.trabajo_huerfano(caso_dir)
        if not perdido and _hilo_vigente(caso_dir):
            actual = estado(caso_dir)
            accion = ((actual.get("resumen") or {}).get("decision") or {}).get("accion")
            return _respuesta(actual["estado"], caso_dir, ok=False, error=mensaje_de_cambio("iniciar", actual["estado"], accion))
        ing = _cargar_ingesta(caso_dir)
        if ing is None:
            return _respuesta("sin_iniciar", caso_dir, ok=False, error="El caso no tiene ingesta; use nuevo.")
        if not ing.completo:
            return _respuesta(
                "incompleto",
                caso_dir,
                ok=False,
                resumen=_resumen_ingesta(caso_dir, ing),
                error=f"Faltan documentos obligatorios: {', '.join(ing.faltantes)}.",
            )
        if sin_leer := agregar.aviso(agregar.pendientes(caso_dir)):
            return _respuesta("revision", caso_dir, ok=False, resumen=_resumen_ingesta(caso_dir, ing), error=sin_leer)
        if perdido and not descartar:
            return _rechazo_descarte(caso_dir, perdido, "iniciar")
        try:
            guardado = expediente.leer_auto(caso_dir)
            efectivo = expediente.auto_efectivo(caso_dir, ing.metadatos, guardado or DatosAuto())
        except expediente.AutoIlegible as e:
            return _respuesta("revision", caso_dir, ok=False, error=str(e), resumen=_resumen_ingesta(caso_dir, ing))
        if aviso := ingest.aviso_sin_texto(ing, confirmar_sin_texto):
            return _respuesta("revision", caso_dir, ok=False, resumen=_resumen_ingesta(caso_dir, ing), error=aviso)
        cfg = cfgmod.cargar(caso_dir)
        cliente = llm.cliente_para(cfg)
        respaldo = None
        if perdido:
            # Ya pasaron las comprobaciones previas a la IA: un fallo de ellas no destruye el trabajo.
            respaldo = _descartar_trabajo(caso_dir)
            _generar_previos(caso_dir, ing, cfg, efectivo)
        md = expediente.metadatos_con_partes(ing.metadatos, guardado)
        ing = ing.model_copy(
            update={
                "metadatos": md,
                "alertas": _alertas_de_partes(ing, guardado, md),
                "accionadas_corregidas": bool(expediente.accionadas_corregidas(guardado)),
            }
        )
        with _grafo(caso_dir, cfg, cliente) as (g, hilo):
            g.invoke(graph.estado_inicial(caso_dir, cfg, ing), hilo, durability="sync")
            respuesta = _leer_estado(g, hilo, cfg, caso_dir, regenerar_previo=True)
        if respaldo:
            respuesta["papelera"] = respaldo
        return respuesta
    except Exception as e:
        return _fallo(caso_dir, e)


def _hilo_vigente(caso_dir: Path) -> bool:
    if not (caso_dir / "hilo.sqlite").exists():
        return False
    with _grafo_de_lectura(caso_dir) as (g, hilo):
        vacio = _clasificar_caso(g.get_state(hilo), caso_dir)[0] == "sin_iniciar"
    if vacio and descarte.hilo_con_datos(caso_dir):
        raise hilos.HistorialNoReconocido()
    return not vacio


def estado(caso_dir: str | Path) -> dict:
    caso_dir = Path(caso_dir).resolve()
    try:
        if (caso_dir / "hilo.sqlite").exists():
            cfg = cfgmod.cargar(caso_dir)
            with _grafo_de_lectura(caso_dir) as (g, hilo):
                respuesta = _leer_estado(g, hilo, cfg, caso_dir)
            if respuesta["estado"] != "sin_iniciar":
                return respuesta
            if descarte.hilo_con_datos(caso_dir):
                raise hilos.HistorialNoReconocido()
        ing = _cargar_ingesta(caso_dir)
        respuesta = _respuesta("sin_iniciar", caso_dir) if ing is None else _revision_con_config(caso_dir, ing)
        # Salidas o decisión sin un hilo que las respalde: el historial se perdió y «Iniciar redacción» las descartaría.
        perdido = descarte.trabajo_huerfano(caso_dir)
        if perdido:
            respuesta["historial_perdido"] = True
            respuesta["trabajo_previo"] = perdido
        return respuesta
    except Exception as e:
        return _fallo(caso_dir, e)


def _punto_del_caso(caso_dir: Path) -> tuple[str, str | None, str | None]:
    """El estado del hilo del caso, la acción de su última decisión (None si aún no hay) y el aviso del estado de error."""
    if not (caso_dir / "hilo.sqlite").exists():
        return "sin_iniciar", None, None
    with _grafo_de_lectura(caso_dir) as (g, hilo):
        snap = g.get_state(hilo)
    decisiones = snap.values.get("decisiones") or []
    estado, _, error = _clasificar_caso(snap, caso_dir)
    return estado, (decisiones[-1].get("accion") if decisiones else None), error


CMDS_DE_ESTADO = ("iniciar", "decidir", "rehacer_caso", "regenerar_fallo")
_YA_CAMBIO = "El caso ya cambió: "
_CONTINUAR = "continúela desde Proceso con «Continuar»"

_CAMBIOS = {
    ("iniciar", "esperando_decision"): "la redacción ya se inició y terminó, y el borrador espera la decisión. No se inició otra redacción.",
    ("iniciar", "terminado"): "la redacción ya se inició y el fallo ya está generado. No se inició otra redacción.",
    ("iniciar", "error"): f"la redacción ya se inició y quedó a medias. No se inició otra; {_CONTINUAR}.",
    ("decidir", "terminado"): "la decisión ya fue enviada y el fallo ya está generado. La suya no se aplicó.",
    ("decidir", "sin_iniciar"): "todavía no se ha iniciado la redacción, así que no hay una decisión que enviar.",
}


def mensaje_de_cambio(cmd: str, estado: str, accion: str | None = None, detalle: str | None = None) -> str:
    """Qué decir cuando el caso ya no está donde la acción pedida lo supone (otra pestaña, otra persona o la línea de comandos).

    Sin términos internos ni pantallas que no existen: dice qué cambió, qué no se aplicó y a dónde ir. ``detalle`` es el aviso propio
    del estado de error del caso, que dice cómo seguir.
    """
    if cmd == "rehacer_caso":
        if estado == "error" and detalle:
            return f"{_YA_CAMBIO}este caso todavía no tiene un fallo generado, así que no hay un caso concreto que rehacer. No se hizo nada. {detalle}"
        return _YA_CAMBIO + "solo se puede rehacer el caso concreto de un fallo ya generado, y este caso ya no lo tiene."
    if cmd == "regenerar_fallo":
        if estado == "error" and detalle:
            return f"{_YA_CAMBIO}este caso todavía no tiene un fallo generado, así que no hay un fallo que regenerar. No se hizo nada. {detalle}"
        return _YA_CAMBIO + "solo se puede regenerar el fallo de un caso que ya lo tiene, y este caso ya no lo tiene."
    if cmd == "decidir" and estado == "error":
        if accion == "decidir":
            return _YA_CAMBIO + f"la decisión ya fue enviada y la generación del fallo quedó a medias. La suya no se aplicó; {_CONTINUAR}."
        if accion and accion.startswith("rehacer"):
            return _YA_CAMBIO + "una corrección del borrador se pidió y no se pudo aplicar, así que todavía no hay una decisión que enviar. Continúe o descarte la corrección desde Proceso."
        return _YA_CAMBIO + f"la redacción del borrador quedó a medias, así que todavía no hay una decisión que enviar; {_CONTINUAR}."
    por_defecto = (
        "la redacción ya se inició. No se inició otra redacción."
        if cmd == "iniciar"
        else "el caso ya no espera una decisión. La suya no se aplicó."
    )
    return _YA_CAMBIO + _CAMBIOS.get((cmd, estado), por_defecto)


def cambio_del_caso(caso_dir: str | Path, cmd: str) -> dict | None:
    """``{estado, mensaje}`` si el caso ya no admite ``cmd`` (iniciar, decidir, rehacer_caso o regenerar_fallo) y la acción no se debe intentar.

    ``None`` si procede, si el comando no depende del estado o si no se puede leer: ahí decide la propia acción. Una decisión sobre un
    caso sin hilo tampoco se rechaza aquí: ``api.decidir`` lo dice.
    """
    caso_dir = Path(caso_dir).resolve()
    if cmd not in CMDS_DE_ESTADO:
        return None
    try:
        if cmd == "iniciar" and (descarte.trabajo_huerfano(caso_dir) or not _hilo_vigente(caso_dir)):
            return None
        actual, accion, error = _punto_del_caso(caso_dir)
    except Exception:
        log.warning("No se pudo comprobar si %s sigue admitiendo «%s»", caso_dir.name, cmd, exc_info=True)
        return None
    if (cmd == "decidir" and actual in ("esperando_decision", "sin_iniciar")) or (cmd in ("rehacer_caso", "regenerar_fallo") and actual == "terminado"):
        return None
    return {"estado": actual, "mensaje": mensaje_de_cambio(cmd, actual, accion, error)}


def _decision_valida(decision: dict) -> bool:
    try:
        return not Decision.model_validate(decision).errores()
    except ValidationError:
        return False


BORRADOR_CAMBIADO = (
    "El borrador cambió desde que abrió esta pantalla o ya no está disponible. "
    "Revise el borrador actual antes de volver a enviar."
)


def _huella_previo(caso_dir: Path) -> str | None:
    return correcciones.huella(salidas.trabajo(caso_dir) / "previo.docx")


def _exige_version(decision: dict) -> bool:
    return decision.get("previo_sha256", "") != "" or "punto_decision" in decision


def _version_coincide(decision: dict, snap: Any, huella: str | None) -> bool:
    return bool(huella and decision.get("previo_sha256") == huella) and (
        "punto_decision" not in decision or decision["punto_decision"] == correcciones.punto(snap)
    )


def previo_vigente(caso_dir: Path, decision: dict) -> bool:
    if not _exige_version(decision):
        return True
    if not (caso_dir / "hilo.sqlite").is_file():
        return False
    with _grafo_de_lectura(caso_dir) as (g, hilo):
        snap = g.get_state(hilo)
        return _clasificar_caso(snap, caso_dir)[0] == "esperando_decision" and _version_coincide(decision, snap, _huella_previo(caso_dir))


@resumen_caso.tras_transicion
def decidir(caso_dir: str | Path, decision: dict) -> dict:
    caso_dir = Path(caso_dir).resolve()
    try:
        if not (caso_dir / "hilo.sqlite").exists():
            actual = estado(caso_dir)
            return _respuesta(actual["estado"], caso_dir, ok=False, error=mensaje_de_cambio("decidir", "sin_iniciar"))
        cfg = cfgmod.cargar(caso_dir)
        with _grafo(caso_dir, cfg) as (g, hilo):
            antes = g.get_state(hilo)
        actual, _, _ = _clasificar_caso(antes, caso_dir)
        if actual != "esperando_decision":
            decisiones = antes.values.get("decisiones") or []
            accion = decisiones[-1].get("accion") if decisiones else None
            return _respuesta(actual, caso_dir, ok=False, error=mensaje_de_cambio("decidir", actual, accion))
        if not isinstance(decision, dict) or not decision:
            return _respuesta(actual, caso_dir, ok=False, error="Falta la decisión: debe ser un objeto con sus campos.")
        version_solicitada = _exige_version(decision)
        huella_previo = _huella_previo(caso_dir)
        if version_solicitada and not _version_coincide(decision, antes, huella_previo):
            return _respuesta(actual, caso_dir, ok=False, error=BORRADOR_CAMBIADO)
        valores = dict(antes.values)
        capa, sincronizado = _sincronizar(caso_dir, cfg, valores)
        if sincronizado:
            huella_previo = _huella_previo(caso_dir)
            if version_solicitada and not _version_coincide(decision, antes, huella_previo):
                return _respuesta(actual, caso_dir, ok=False, error=BORRADOR_CAMBIADO)
        if capa["conflictos"]:
            return _respuesta(
                actual,
                caso_dir,
                ok=False,
                error="Hay conflictos de edición sin resolver en el borrador: resuélvalos antes de continuar.",
            )
        with _grafo(caso_dir, cfg, llm.cliente_para(cfg)) as (g, hilo):
            if version_solicitada and (
                correcciones.punto(g.get_state(hilo)) != correcciones.punto(antes) or _huella_previo(caso_dir) != huella_previo
            ):
                return _respuesta(actual, caso_dir, ok=False, error=BORRADOR_CAMBIADO)
            decision = normalizar_decision(decision)
            if isinstance(decision, dict) and decision.get("accion") == "decidir":
                try:
                    expediente.leer_auto(caso_dir)
                    registro_apoderados.espejar_si_falta(caso_dir, lambda: antes.values.get("apoderados"))
                    pendientes = estado_apoderados.bloqueos(caso_dir)
                except (expediente.AutoIlegible, registro_apoderados.RegistroInvalido) as e:
                    return _respuesta(actual, caso_dir, ok=False, error=str(e))
                if pendientes:
                    return _respuesta(actual, caso_dir, ok=False, error=estado_apoderados.mensaje_bloqueo(pendientes))
            decision.pop("punto_decision", None)
            decision.pop("previo_verificado", None)
            enviada = json.dumps(decision, ensure_ascii=False, indent=2).encode("utf-8")
            if not decision.get("previo_sha256") and huella_previo:
                decision = {**decision, "previo_sha256": huella_previo}
            n_antes = len(antes.values.get("decisiones") or [])
            valida = _decision_valida(decision)
            actualizacion = ed.consolidar(valores, capa) if valida else {}
            if actualizacion:
                for pieza, e in capa["piezas"].items():
                    ed.registrar(caso_dir, "consolidar", pieza, e["ia"], e["texto"])
            if valida and decision["accion"] in correcciones.ACCIONES:
                actualizacion["decision_previa_correccion"] = {
                    "anterior": correcciones.leer_archivo(caso_dir),
                    "enviada": enviada,
                    "previo_sha256": huella_previo,
                    "ediciones_sha256": correcciones.huella(caso_dir / ed.ARCHIVO),
                    "decisiones": valores.get("decisiones") or [],
                    "estado": {campo: valores.get(campo) for campo in correcciones.BORRADOR},
                }
            if valida:
                almacenamiento.escribir_atomico(caso_dir / "decision.json", enviada)
            decision["previo_verificado"] = version_solicitada
            g.invoke(
                Command(update=actualizacion, resume=decision) if actualizacion else Command(resume=decision),
                hilo,
                durability="sync",
            )
            despues = g.get_state(hilo).values.get("decisiones") or []
            rehecho = len(despues) > n_antes and despues[-1]["accion"].startswith("rehacer")
            respuesta = _leer_estado(g, hilo, cfg, caso_dir, regenerar_previo=rehecho)
            if respuesta["estado"] == "esperando_decision" and (respuesta["payload"] or {}).get("errores"):
                respuesta["decision_rechazada"] = True
            return respuesta
    except Exception as e:
        return _fallo(caso_dir, e)


def _fallos_consecutivos(
    nodo: str, bitacora: list[dict], caso_dir: Path, cfg: Config | None = None, *, desde: int = 0
) -> list[dict]:
    """Fallos del nodo posteriores a su último éxito que cuentan para el tope de reintentos.

    No cuentan los que ``fallos.sin_coste`` identifica como no cobrables ni,
    si se da ``cfg``, los de otro proveedor, modelo, esfuerzo o ``max_tokens`` (cambiar la causa reinicia la cuenta). Una
    línea sin esos campos, escrita por una versión anterior, cuenta como coincidente.
    """
    exitos = [b for b in bitacora if b.get("nodo") == nodo]
    ultima = max((b.get("fecha") or "" for b in exitos), default="")
    registros = [
        f
        for f in fallos.leer(caso_dir)[desde:]
        if f.get("nodo") == nodo
        and (f["exitos"] == len(exitos) if "exitos" in f else (f.get("fecha") or "") > ultima)
        and not fallos.sin_coste(f)
    ]
    if cfg is None:
        return registros
    modelo, esfuerzo = cfg.modelo_para(nodo), cfg.effort_para(nodo)
    return [
        f
        for f in registros
        if f.get("proveedor", cfg.llm.proveedor) == cfg.llm.proveedor
        and f.get("modelo_pedido", modelo) == modelo
        and f.get("effort", esfuerzo) == esfuerzo
        and f.get("max_tokens", cfg.llm.max_tokens) == cfg.llm.max_tokens
    ]


# Etiqueta con artículo de cada nodo del grafo, para los mensajes que los nombran sin enseñar el nombre interno.
_ETAPAS = {
    "apertura": "la apertura",
    "validar_apertura": "la revisión de la apertura",
    "apoderados": "la identificación de los apoderados",
    "consideraciones": "las consideraciones",
    "verificar_consideraciones": "la verificación de las citas",
    "decision": "la decisión",
    "caso_concreto": "el caso concreto",
    "validar_caso": "la revisión del caso concreto",
    "ensamblar": "el armado de los documentos",
    "restaurar_decision": "la restauración del borrador anterior",
    "__start__": "el inicio de la redacción",
}


def _fallos_del_paso_pendiente(snap: Any, cfg: Config, caso_dir: Path) -> tuple[str, list[dict]] | None:
    if not snap.next:
        return None
    nodo = snap.next[0]
    return nodo, _fallos_consecutivos(
        nodo, snap.values.get("bitacora") or [], caso_dir, cfg, desde=snap.values.get("fallos_anteriores_al_descarte", 0)
    )


def _sugerencia_esfuerzo(snap: Any, cfg: Config, caso_dir: Path) -> dict | None:
    """Qué esfuerzo ofrecer si el paso pendiente se cortó por el tope de salida con el esfuerzo que rige ahora; si no, ``None``."""
    pendiente = _fallos_del_paso_pendiente(snap, cfg, caso_dir)
    if not pendiente or not pendiente[1]:
        return None
    nodo, seguidos = pendiente
    if fallos.clasificar(seguidos[-1]).clave != "tokens":
        return None
    return riesgo_salida.sugerir_tras_corte(nodo, cfg)


def _mensaje_tope(snap: Any, cfg: Config, caso_dir: Path) -> str | None:
    """Texto del tope de reintentos si el paso pendiente ya falló ``max_intentos`` veces seguidas; si no, ``None``."""
    pendiente = _fallos_del_paso_pendiente(snap, cfg, caso_dir)
    if pendiente is None:
        return None
    nodo, seguidos = pendiente
    if len(seguidos) < cfg.max_intentos:
        return None
    return (
        f"La llamada a la IA falló {'en' if len(seguidos) == 1 else f'{len(seguidos)} veces seguidas en'} {_ETAPAS.get(nodo, nodo)} "
        f"(último motivo: {fallos.motivo(seguidos[-1]).rstrip('.')}). Para evitar otro envío que podría generar "
        "un cobro, «Continuar» ya no la repite. Revise la clave y el modelo en Inteligencia "
        "artificial y, cuando haya corregido la causa, use «Reintentar de todos modos» "
        "(en la línea de comandos, `continuar --forzar`)."
    )


def _completar_descarte(g: Any, hilo: dict, cfg: Config, caso_dir: Path) -> dict:
    snap = g.get_state(hilo)
    if not correcciones.en_restauracion(snap):
        raise correcciones.NoDescartable("No se puede completar la restauración en este punto del historial.")
    g.invoke(None, hilo, durability="sync")
    return _leer_estado(g, hilo, cfg, caso_dir)


@resumen_caso.tras_transicion
def descartar_correccion(caso_dir: str | Path, punto: str) -> dict:
    caso_dir = Path(caso_dir).resolve()
    if not (caso_dir / "hilo.sqlite").is_file():
        raise correcciones.NoDescartable("No hay una corrección fallida que se pueda descartar.")
    cfg = cfgmod.cargar(caso_dir)
    with _grafo(caso_dir, cfg) as (g, hilo):
        snap = g.get_state(hilo)
        if not punto or punto != correcciones.punto(snap):
            raise correcciones.NoDescartable("El estado del caso cambió. Recargue Proceso antes de descartar la corrección.")
        if not correcciones.en_restauracion(snap):
            actualizacion = correcciones.plan(snap, caso_dir)
            g.update_state(hilo, actualizacion, as_node="decision")
        return _completar_descarte(g, hilo, cfg, caso_dir)


@resumen_caso.tras_transicion
def continuar(caso_dir: str | Path, forzar: bool = False) -> dict:
    caso_dir = Path(caso_dir).resolve()
    try:
        if not (caso_dir / "hilo.sqlite").exists():
            return _respuesta("sin_iniciar", caso_dir, ok=False, error="El caso no tiene un hilo; use nuevo.")
        cfg = cfgmod.cargar(caso_dir)
        with _grafo(caso_dir, cfg) as (g, hilo):
            if correcciones.en_restauracion(g.get_state(hilo)):
                return _completar_descarte(g, hilo, cfg, caso_dir)
        with _grafo(caso_dir, cfg, llm.cliente_para(cfg)) as (g, hilo):
            snap = g.get_state(hilo)
            actual, _, _ = _clasificar_caso(snap, caso_dir)
            if actual == "sin_iniciar":
                return _respuesta(actual, caso_dir, ok=False, error="No hay un historial de redacción que se pueda continuar.")
            if actual == "error" and _grafo_cerrado(snap):
                return _leer_estado(g, hilo, cfg, caso_dir)
            if actual == "error" and not forzar:
                respuesta = _leer_estado(g, hilo, cfg, caso_dir)
                if respuesta["tope_intentos"]:
                    return respuesta
            if actual == "error":
                g.invoke(None, hilo, durability="sync")
            sin_previo = actual == "esperando_decision" and not (salidas.trabajo(caso_dir) / "previo.docx").is_file()
            return _leer_estado(g, hilo, cfg, caso_dir, regenerar_previo=actual == "error" or sin_previo)
    except Exception as e:
        return _fallo(caso_dir, e)


def _motivo_regeneracion(e: Exception, caso_dir: Path) -> str:
    if isinstance(e, (ValidationError, KeyError)):
        return "los datos que guardó el caso no están completos o no tienen la forma que espera esta versión de la aplicación."
    detalle = almacenamiento.describir(e, caso_dir) or (str(e.args[0]) if e.args and isinstance(e.args[0], str) else str(e))
    detalle = detalle.strip() or type(e).__name__
    return detalle if detalle[-1] in ".!?" else f"{detalle}."


@resumen_caso.tras_transicion
def regenerar_fallo(caso_dir: str | Path, cambios_al_estado: dict | None = None) -> dict:
    """Vuelve a armar el fallo, su vista previa y los documentos finales de un caso terminado con lo que el caso ya guardó.

    No llama al proveedor de IA y no cambia la decisión: usa la decisión, los textos y las citas del historial del caso, y sus
    archivos y configuración de ahora. Es una acción pedida por quien revisa y reemplaza lo generado antes. Si algo falla, devuelve
    ``salidas/`` a como estaba y el caso sigue terminado, con el mismo fallo. ``cambios_al_estado`` (la confirmación de una cita por el
    juez) entra al estado junto con lo regenerado y solo si la regeneración sale bien.
    """
    caso_dir = Path(caso_dir).resolve()
    try:
        if not (caso_dir / "hilo.sqlite").exists():
            return _respuesta("sin_iniciar", caso_dir, ok=False, error="El caso no tiene un historial de redacción: no hay con qué regenerar el fallo.")
        cfg = cfgmod.cargar(caso_dir)
        with _grafo(caso_dir, cfg) as (g, hilo):
            snap = g.get_state(hilo)
            actual, _, aviso = _clasificar_caso(snap, caso_dir)
            if actual != "terminado":
                return _respuesta(actual, caso_dir, ok=False, error=mensaje_de_cambio("regenerar_fallo", actual, detalle=aviso))
            valores = {**snap.values, **(cambios_al_estado or {})}
            if not any((d or {}).get("accion") == "decidir" for d in valores.get("decisiones") or []):
                return _respuesta(actual, caso_dir, ok=False, error="El caso no tiene una decisión registrada: no hay con qué regenerar el fallo.")
            try:
                ing = Ingesta.model_validate(valores["ingesta"])
                con_acta = any(salidas.principal(caso_dir).glob("*ActaRepartoSegunda*"))
                if con_acta and not expediente.hay_acta(caso_dir, ing):
                    return _respuesta(
                        actual,
                        caso_dir,
                        ok=False,
                        error="El expediente anterior incluye el acta de reparto, pero ya no está entre los documentos del caso: "
                        "regenerarlo la dejaría fuera. No se cambió nada.",
                    )
                eventos.emitir(
                    "documentos",
                    "sistema",
                    "Se vuelve a generar el fallo con la decisión y los textos que ya tiene el caso; no se llama a la IA.",
                )
                with salidas.conservando(caso_dir):
                    cambios = graph.nodo_ensamblar({**valores, "caso_dir": str(caso_dir)}, cfg)
                    g.update_state(hilo, {**(cambios_al_estado or {}), **cambios}, as_node="ensamblar")
            except salidas.RestitucionFallida as e:
                return _respuesta(
                    actual,
                    caso_dir,
                    ok=False,
                    error="No se pudo regenerar el fallo y tampoco devolver los archivos anteriores a su lugar. Avise a quien administra la "
                    f"herramienta: la versión anterior quedó en la carpeta «{e.copia.name}» del caso.",
                )
            except Exception as e:
                log.exception("No se pudo regenerar el fallo de %s", caso_dir.name)
                return _respuesta(
                    actual,
                    caso_dir,
                    ok=False,
                    error=f"No se pudo regenerar el fallo: {_motivo_regeneracion(e, caso_dir)} Se conservaron el fallo y los documentos que ya tenía el caso.",
                )
            return _leer_estado(g, hilo, cfg, caso_dir)
    except Exception as e:
        return _fallo(caso_dir, e)


MOTIVO_NO_CONFIRMABLE = "El caso no está en un punto donde se pueda confirmar una cita: solo mientras espera la decisión o ya con el fallo."


def _confirmacion_hecha(citas_: list[CitaVerificada], cita_id: str, cfg: Config) -> dict:
    ok = lint.recuento_de_citas(citas_)[0]
    cv = next(c for c in citas_ if c.id == cita_id)
    return {
        "id": cita_id,
        "confirmada": cv.confirmada_por_el_juez,
        "verificadas": ok,
        "faltan": max(0, cfg.min_citas_ok - ok) if cfg.verificar_relatoria else 0,
    }


def confirmar_cita(caso_dir: str | Path, cita_id: str, pasaje_sha256: str | None, confirmar: bool) -> dict:
    """El juez confirma (o deja de confirmar) un pasaje que el sistema propuso «para revisar», sin llamar al modelo.

    La confirmación se guarda en la carpeta del caso con la sentencia, la regla y la huella del pasaje; la cita pasa a contar como
    verificada y sigue marcada, y lo que dependía de las citas se recalcula: las alertas del borrador, el borrador previo y su vista
    mientras el caso espera la decisión, o el fallo, su vista y los documentos finales (con el mecanismo de ``regenerar_fallo``) si ya
    está terminado. Si algo falla, el archivo de confirmaciones vuelve a como estaba. Devuelve ``{id, confirmada, verificadas, faltan}``;
    ``ErrorConfirmacion`` lleva el código HTTP de lo que impide hacerlo."""
    caso_dir = Path(caso_dir).resolve()
    if not (caso_dir / "hilo.sqlite").exists():
        raise confirmacion_citas.ErrorConfirmacion(409, "El caso no tiene un borrador: no hay citas que confirmar.")
    cfg = cfgmod.cargar(caso_dir)
    with _grafo(caso_dir, cfg) as (g, hilo):
        snap = g.get_state(hilo)
        actual, _, _ = _clasificar_caso(snap, caso_dir)
        if actual not in ("esperando_decision", "terminado"):
            raise confirmacion_citas.ErrorConfirmacion(409, MOTIVO_NO_CONFIRMABLE)
        valores = {**snap.values, "caso_dir": str(caso_dir)}
        citas_ = [CitaVerificada.model_validate(c) for c in valores.get("citas") or []]
        cv = next((c for c in citas_ if c.id == cita_id), None)
        if cv is None:
            raise confirmacion_citas.ErrorConfirmacion(404, "El caso no tiene esa cita.")
        if confirmar and cv.resolucion == "sistema_a_revisar":
            if pasaje_sha256 and pasaje_sha256 != confirmacion_citas.huella_del_pasaje(cv):
                raise confirmacion_citas.ErrorConfirmacion(409, "El pasaje de la cita cambió desde que lo vio: vuelva a leerlo antes de confirmarlo.")
        elif confirmar and cv.resolucion != "confirmada":
            raise confirmacion_citas.ErrorConfirmacion(409, "Solo se confirma un pasaje que el sistema propuso «para revisar».")
        elif not confirmar and cv.resolucion != "confirmada":
            return _confirmacion_hecha(citas_, cita_id, cfg)
        if confirmar == cv.confirmada_por_el_juez:
            return _confirmacion_hecha(citas_, cita_id, cfg)
        anteriores, fecha = confirmacion_citas.cambiar(caso_dir, cv, confirmar)
        try:
            if confirmar:
                confirmacion_citas.marcar(cv, fecha)
            else:
                confirmacion_citas.desmarcar(cv)
            cambios = graph.cambios_por_confirmacion(valores, cfg, citas_)
            if actual == "esperando_decision":
                g.update_state(hilo, cambios, as_node="verificar_consideraciones")
                g.invoke(None, hilo, durability="sync")
                _leer_estado(g, hilo, cfg, caso_dir, regenerar_previo=True)
                return _confirmacion_hecha(citas_, cita_id, cfg)
        except BaseException:
            confirmacion_citas.guardar(caso_dir, anteriores)
            raise
    respuesta = regenerar_fallo(caso_dir, cambios)
    if not respuesta.get("ok", True):
        confirmacion_citas.guardar(caso_dir, anteriores)
        raise confirmacion_citas.ErrorConfirmacion(500, str(respuesta.get("error") or "No se pudo regenerar el fallo."))
    return _confirmacion_hecha(citas_, cita_id, cfg)


@resumen_caso.tras_transicion
def rehacer_caso_concreto(caso_dir: str | Path) -> dict:
    """Vuelve a redactar el caso concreto de un fallo que se generó con reglas de calidad sin cumplir.

    Es una acción pedida por quien revisa: envía otra vez el expediente al proveedor de IA (con el caso concreto anterior y las
    reglas que no se cumplieron), repite el ciclo de validación completo y vuelve a generar los documentos finales. No se llama
    nunca por sí sola.
    """
    caso_dir = Path(caso_dir).resolve()
    try:
        if not (caso_dir / "hilo.sqlite").exists():
            return _respuesta("sin_iniciar", caso_dir, ok=False, error="El caso no tiene un hilo; use nuevo.")
        cfg = cfgmod.cargar(caso_dir)
        with _grafo(caso_dir, cfg, llm.cliente_para(cfg)) as (g, hilo):
            snap = g.get_state(hilo)
            actual, _, aviso = _clasificar_caso(snap, caso_dir)
            if actual != "terminado":
                return _respuesta(actual, caso_dir, ok=False, error=mensaje_de_cambio("rehacer_caso", actual, detalle=aviso))
            valores = dict(snap.values)
            if not graph.reglas_sin_cumplir(valores.get("alertas")).get("caso_concreto"):
                return _respuesta(
                    actual, caso_dir, ok=False, error="El caso concreto no tiene reglas de calidad sin cumplir: no hay nada que rehacer."
                )
            intentos = {**(valores.get("intentos") or {}), "caso_concreto": 0}
            g.update_state(
                hilo, {"intentos": intentos, "errores": [], "rehacer_pedido": "rehacer_caso_concreto"}, as_node="decision"
            )
            g.invoke(None, hilo, durability="sync")
            return _leer_estado(g, hilo, cfg, caso_dir)
    except Exception as e:
        return _fallo(caso_dir, e)


_MOTIVOS = {
    "sin_iniciar": "El caso aún no tiene un borrador.",
    "terminado": "El fallo ya se redactó: el borrador ya no se puede editar.",
    "error": "El proceso quedó a medias: continúe la ejecución antes de editar el borrador.",
}


class PrevioNoRegenerable(Exception):
    """El caso ya no está donde se puede volver a generar la vista previa del borrador; el mensaje ya está en español."""


def regenerar_previo(caso_dir: str | Path) -> None:
    """Vuelve a escribir el borrador previo y su vista previa con lo ya guardado del caso, sin llamar al modelo.

    Sirve cuando el borrador existe pero su vista previa falta (casos anteriores a la vista, o un fallo al escribirla).
    El mismo estado y las mismas ediciones dan el mismo DOCX, así que la huella que los formularios abiertos citan no cambia.
    """
    caso_dir = Path(caso_dir).resolve()
    cfg = cfgmod.cargar(caso_dir)
    actual, valores = _valores_del_hilo(caso_dir, cfg)
    if actual != "esperando_decision":
        raise PrevioNoRegenerable("La vista previa del borrador solo se puede volver a generar mientras el caso espera su decisión.")
    _sincronizar(caso_dir, cfg, valores, regenerar=True)


def _valores_del_hilo(caso_dir: Path, cfg: Config) -> tuple[str, dict]:
    if not (caso_dir / "hilo.sqlite").exists():
        return "sin_iniciar", {}
    with _grafo(caso_dir, cfg) as (g, hilo):
        snap = g.get_state(hilo)
    return _clasificar_caso(snap, caso_dir)[0], dict(snap.values)


def _motivo(estado: str) -> str:
    return _MOTIVOS.get(estado, "El borrador solo se puede editar mientras espera la decisión.")


def ediciones(caso_dir: str | Path) -> dict:
    caso_dir = Path(caso_dir).resolve()
    cfg = cfgmod.cargar(caso_dir)
    estado, valores = _valores_del_hilo(caso_dir, cfg)
    if estado != "esperando_decision":
        return ed.respuesta({}, ed.leer(caso_dir), editable=False, motivo=_motivo(estado))
    capa, _ = _sincronizar(caso_dir, cfg, valores)
    return ed.respuesta(valores, capa)


def _capa_vigente(caso_dir: Path) -> tuple[Config, dict, dict]:
    cfg = cfgmod.cargar(caso_dir)
    estado, valores = _valores_del_hilo(caso_dir, cfg)
    if estado != "esperando_decision":
        raise ed.ErrorEdicion(409, _motivo(estado))
    capa, _ = _sincronizar(caso_dir, cfg, valores)
    return cfg, valores, capa


def _cerrar_edicion(
    caso_dir: Path, cfg: Config, valores: dict, previa: dict, capa: dict, accion: str, pieza: str
) -> dict:
    if capa != previa:
        e = capa["piezas"].get(pieza)
        evento = {"accion": accion, "pieza": pieza, "ia": e["ia"] if e else None, "texto": e["texto"] if e else None}
        _guardar_capa(caso_dir, cfg, valores, previa, capa, [evento])
    return ed.respuesta(valores, capa)


def editar_pieza(caso_dir: str | Path, pieza: str, parrafo: int, original: str, texto: str) -> dict:
    caso_dir = Path(caso_dir).resolve()
    cfg, valores, capa = _capa_vigente(caso_dir)
    nueva = ed.editar(valores, capa, pieza, parrafo, original, texto)
    return _cerrar_edicion(caso_dir, cfg, valores, capa, nueva, "editar", pieza)


def restaurar_pieza(caso_dir: str | Path, pieza: str) -> dict:
    caso_dir = Path(caso_dir).resolve()
    cfg, valores, capa = _capa_vigente(caso_dir)
    huerfana = bool(capa["conflictos"].get(pieza, {}).get("huerfana"))
    nueva = ed.restaurar(valores, capa, pieza)
    return _cerrar_edicion(caso_dir, cfg, valores, capa, nueva, "descartar" if huerfana else "restaurar", pieza)


def resolver_pieza(caso_dir: str | Path, pieza: str, elecciones: list[str]) -> dict:
    caso_dir = Path(caso_dir).resolve()
    cfg, valores, capa = _capa_vigente(caso_dir)
    nueva = ed.resolver(valores, capa, pieza, elecciones)
    return _cerrar_edicion(caso_dir, cfg, valores, capa, nueva, "resolver", pieza)
