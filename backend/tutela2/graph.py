from __future__ import annotations

import hashlib
import json
import logging
import traceback
import unicodedata
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ValidationError

from tutela2 import agencia, apoderados, citas, confirmacion_citas, contexto_documentos, correcciones, defensas, entidades, eventos, expediente, fallos, formulas, hitos, ingest, lint, marcadores_reparto, prompts, relleno, termino
from tutela2.config import Config
from tutela2.cuentas import cuenta
from tutela2.jev import JevClient, cliente_jev
from tutela2.jev_metadatos import FALLO_APERTURA, verificar_apertura
from tutela2.llm import ErrorLLM, LLMClient, leer_secciones, seccion
from tutela2.models import (
    AperturaLLM,
    ApoderadosLLM,
    CasoConcretoLLM,
    CitaVerificada,
    ConsideracionesLLM,
    Decision,
    Doc,
    Estado,
    Identificacion,
    Ingesta,
    LlamadaIA,
    Metadatos,
    MetadatosLLM,
    Pagina,
)

log = logging.getLogger("tutela2")

REGLA_DE_ORO = "Regla de oro: cambia la cita, nunca la tesis."


def estado_inicial(caso_dir: Path, cfg: Config, ing: Ingesta) -> Estado:
    return {
        "caso_dir": str(caso_dir),
        "config": cfg.model_dump(mode="json"),
        "ingesta": ing.model_dump(mode="json"),
        "metadatos": ing.metadatos.model_dump(mode="json"),
        "apertura": None,
        "consideraciones": None,
        "citas": [],
        "decisiones": [],
        "caso": None,
        "errores": [],
        "alertas": {},
        "intentos": {},
        "sin_reintento": {},
        "bitacora": list(ing.llamadas_jev),
        "salidas": {},
        "jev_metadatos": None,
        "jev_fallo_apertura": None,
        "apoderados": None,
    }


def _json(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False, indent=2)


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _unicos(mensajes: list[str]) -> list[str]:
    return list(dict.fromkeys(mensajes))


def _bloqueantes(mensajes: list[str]) -> list[str]:
    return [m for m in mensajes if m.startswith("BLOQUEA:")]


_ETIQUETA_EXTENSION = {
    "antecedentes": "antecedentes (hechos y contestaciones sumados)",
    "consideraciones": "consideraciones (solo tu parte; el sistema antepone otras piezas)",
}
_SECCIONES_INSTRUCCION = ("AGENCIA OFICIOSA", "EXTENSION", "LIMITES", "SENTENCIAS HITO", "LISTAS", "ERRORES", "EDAD DE LAS CITAS", "INSTRUCCION")


def _extension(cfg: Config, campos: tuple[str, ...]) -> str:
    return "\n".join(
        f"{_ETIQUETA_EXTENSION.get(c, c)}: entre {cfg.rango_palabras[c][0]} y {cfg.rango_palabras[c][1]} palabras"
        for c in campos
    )


def _instrucciones(user: str) -> str:
    secs = leer_secciones(user)
    return "\n\n".join(f"=== {t} ===\n{secs[t]}" for t in _SECCIONES_INSTRUCCION if t in secs)


def _ultima_decision(state: Estado) -> dict | None:
    decisiones = state.get("decisiones") or []
    return decisiones[-1] if decisiones else None


NODOS_CON_BLOQUEO = ("apertura", "consideraciones", "caso_concreto")


def reglas_sin_cumplir(alertas: dict[str, list[str]] | None) -> dict[str, list[str]]:
    """Los errores bloqueantes que cada nodo dejó sin resolver.

    Cada validador reescribe las alertas de su nodo con lo que encontró en su última pasada, y con un bloqueante pendiente el
    grafo repite la llamada hasta ``max_intentos``: lo que sobrevive en reposo es, por construcción, lo que se agotó sin resolver.
    """
    pendientes = {nodo: _bloqueantes((alertas or {}).get(nodo) or []) for nodo in NODOS_CON_BLOQUEO}
    return {nodo: mensajes for nodo, mensajes in pendientes.items() if mensajes}


def _correcciones(state: Estado, nodo: str, rehacer: str | None, previa: str | None = None) -> list[str]:
    partes = []
    d = _ultima_decision(state)
    rehaciendo = bool(rehacer and ((d and d["accion"] == rehacer) or state.get("rehacer_pedido") == rehacer))
    errores_vigentes = state.get("errores") or []
    reintento = state.get("intentos", {}).get(nodo, 0) > 0 and bool(errores_vigentes)
    errores = errores_vigentes if reintento else (reglas_sin_cumplir(state.get("alertas")).get(nodo, []) if rehaciendo else [])
    if (reintento or rehaciendo) and state.get(previa or ""):
        partes.append(seccion("SALIDA ANTERIOR", _json(state[previa])))
    if errores:
        partes.append(seccion("ERRORES", "\n".join(f"- {e}" for e in errores)))
    if rehaciendo and d and d["accion"] == rehacer and d.get("instruccion"):
        partes.append(seccion("INSTRUCCION", d["instruccion"]))
    return partes


def _llamar(
    cliente: LLMClient,
    cfg: Config,
    state: Estado,
    nodo: str,
    user: str,
    schema: type[BaseModel],
    etapa: str | None = None,
    *,
    lectura_parcial: bool = False,
) -> tuple[Any, dict, dict]:
    system, prompt_id = prompts.prompt_para(nodo, cfg, lectura_parcial=lectura_parcial)
    intentos = dict(state.get("intentos") or {})
    intento = intentos.get(nodo, 0) + 1
    log.info("%s: llamada al modelo, intento %d", nodo, intento)
    _contar_llamada(nodo)
    modelo = cfg.modelo_para(nodo)
    etapa = etapa or nodo
    eventos.emitir(
        etapa,
        "lee",
        f"Llamada al modelo {modelo}{' (proveedor fake)' if cfg.llm.proveedor == 'fake' else ''}, "
        f"intento {intento}: {len(user)} caracteres de entrada.",
        {"nodo": nodo, "intento": intento, "modelo": modelo, "proveedor": cfg.llm.proveedor, "caracteres_entrada": len(user)},
    )
    try:
        salida, meta = cliente.estructurado(nodo, system, user, schema, cfg)
    except Exception as e:
        eventos.emitir(
            etapa,
            "error",
            f"La llamada al modelo falló en el intento {intento}: "
            + (str(e) if isinstance(e, ErrorLLM) else "error inesperado; el detalle consta en el registro del servidor."),
            {"nodo": nodo, "intento": intento, "tipo_error": type(e).__name__},
        )
        try:
            fallos.registrar(
                Path(state["caso_dir"]),
                {
                    "nodo": nodo,
                    "fecha": _ahora(),
                    "exitos": sum(1 for b in state.get("bitacora") or [] if b.get("nodo") == nodo),
                    "proveedor": cfg.llm.proveedor,
                    "modelo_pedido": cfg.modelo_para(nodo),
                    "max_tokens": cfg.llm.max_tokens,
                    "effort": cfg.effort_para(nodo),
                    "sin_coste": bool(getattr(e, "sin_coste", False)),
                    "familia": getattr(e, "familia", None),
                    "prompt_id": prompt_id,
                    "sha256_entrada": _sha(user),
                    "tipo_error": type(e).__name__,
                    "error": str(e),
                    "detalle": getattr(e, "detalle", None),
                },
            )
        except OSError:
            log.exception("%s: no se pudo registrar la llamada fallida", nodo)
        raise
    salida = schema.model_validate(salida.model_dump())
    log.info("%s: respuesta recibida (%s tokens de salida)", nodo, meta.get("tokens_salida") or "?")
    eventos.emitir(
        etapa,
        "escribe",
        f"Respuesta del modelo recibida: {meta.get('tokens_salida') or '?'} tokens de salida.",
        {
            "nodo": nodo,
            "intento": intento,
            "modelo_efectivo": meta.get("modelo_efectivo"),
            "tokens_entrada": meta.get("tokens_entrada"),
            "tokens_salida": meta.get("tokens_salida"),
        },
    )
    llamada = LlamadaIA(
        nodo=nodo,
        intento=intento,
        proveedor=cfg.llm.proveedor,
        modelo_pedido=cfg.modelo_para(nodo),
        modelo_efectivo=meta.get("modelo_efectivo"),
        prompt_id=prompt_id,
        sha256_instrucciones=_sha(system),
        sha256_entrada=_sha(user),
        instrucciones=_instrucciones(user),
        sha256_salida=_sha(salida.model_dump_json()),
        fecha=_ahora(),
        tokens_entrada=meta.get("tokens_entrada"),
        tokens_salida=meta.get("tokens_salida"),
    )
    intentos[nodo] = intento
    return salida, llamada.model_dump(mode="json"), intentos


def _fusionar_metadatos(codigo: Metadatos, modelo: MetadatosLLM) -> Metadatos:
    datos = codigo.model_dump()
    for campo, valor in modelo.model_dump().items():
        if valor != "" and not datos.get(campo):
            datos[campo] = valor
    return Metadatos.model_validate(datos)


_ETAPA_VALIDACION = {"consideraciones": "verificacion"}
_ETAPA_EN_FRASE = {"apertura": "la apertura", "consideraciones": "las consideraciones", "caso_concreto": "el caso concreto"}

_LLAMADAS_DE_LA_CORRIDA: ContextVar[dict[str, int] | None] = ContextVar("llamadas_de_la_corrida", default=None)


def abrir_conteo_de_llamadas() -> Token:
    """Empieza a contar, por nodo, las llamadas al modelo que hace la corrida en curso (cada una puede cobrarse)."""
    return _LLAMADAS_DE_LA_CORRIDA.set({})


def cerrar_conteo_de_llamadas(token: Token) -> dict[str, int]:
    conteo = _LLAMADAS_DE_LA_CORRIDA.get() or {}
    _LLAMADAS_DE_LA_CORRIDA.reset(token)
    return dict(conteo)


def llamadas_de_la_corrida() -> dict[str, int]:
    return dict(_LLAMADAS_DE_LA_CORRIDA.get() or {})


def _contar_llamada(nodo: str) -> None:
    conteo = _LLAMADAS_DE_LA_CORRIDA.get()
    if conteo is not None:
        conteo[nodo] = conteo.get(nodo, 0) + 1


def _firma_de_bloqueantes(bloqueantes: list[str]) -> list[str]:
    return sorted(" ".join(m.split()) for m in bloqueantes)


NODOS_SIN_REPETIR_ERRORES_IGUALES = ("consideraciones",)


def _es_de_un_solo_reintento(mensaje: str) -> bool:
    """Los bloqueos que se piden una vez más y no se repiten con la misma lista en ningún nodo: el texto de relleno y los
    párrafos sin ``reparo_ids``. El modelo ya recibió el marcador exacto o el pedido de etiquetar; si el intento siguiente deja
    lo mismo, otra llamada solo cobra otra vez."""
    return relleno.es_bloqueo(mensaje) or (mensaje.startswith(lint.BLOQUEA) and lint.FRAGMENTO_SIN_ETIQUETAS in mensaje)


def _repite_el_intento_anterior(state: Estado, nodo: str, bloqueantes: list[str]) -> bool:
    """El intento que se acaba de validar dejó exactamente los mismos errores bloqueantes que el anterior del mismo ciclo:
    el modelo ya recibió esa lista y no cambió nada que la validación vea, así que repetir la llamada solo cobra otra vez."""
    if state.get("intentos", {}).get(nodo, 0) < 2:
        return False
    if nodo not in NODOS_SIN_REPETIR_ERRORES_IGUALES and not all(_es_de_un_solo_reintento(m) for m in bloqueantes):
        return False
    previos = _bloqueantes((state.get("alertas") or {}).get(nodo) or [])
    return bool(previos) and _firma_de_bloqueantes(previos) == _firma_de_bloqueantes(bloqueantes)


def _hay_reintento(state: Estado, cfg: Config, nodo: str) -> bool:
    """Lo decide el cierre de la validación y lo lee el enrutador: con errores bloqueantes y sin haber agotado los intentos,
    salvo que el último intento haya repetido los errores del anterior (`sin_reintento`)."""
    return bool(state.get("errores")) and state.get("intentos", {}).get(nodo, 0) < cfg.max_intentos and nodo not in (state.get("sin_reintento") or {})


SIN_AVANCE_EN_CITAS = "no ganó citas verificadas y las citas sin respaldo cambiaron de sentencia"
IGUALES_AL_ANTERIOR = "mismos errores que el intento anterior"
BASTAN_LAS_POR_REVISAR = "los pasajes «para revisar» cubren el mínimo si el juez los confirma"


def _cierre_validacion(
    state: Estado, cfg: Config, nodo: str, mensajes: list[str], *, repetido_antes: bool = False, parada: str | None = None
) -> dict:
    """``parada`` es el motivo por el que otra llamada no iba a arreglar los bloqueos aunque el texto de los errores cambie (hoy:
    ``SIN_AVANCE_EN_CITAS`` o ``BASTAN_LAS_POR_REVISAR``); los errores idénticos al intento anterior se reconocen aquí mismo."""
    mensajes = _unicos(mensajes)
    bloqueantes = _bloqueantes(mensajes)
    intento = state.get("intentos", {}).get(nodo, 0)
    agotados = bool(bloqueantes) and intento >= cfg.max_intentos
    iguales = repetido_antes or _repite_el_intento_anterior(state, nodo, bloqueantes)
    repetido = bool(bloqueantes) and not agotados and (iguales or parada is not None)
    razon = parada if parada == BASTAN_LAS_POR_REVISAR else IGUALES_AL_ANTERIOR if iguales or parada is None else parada
    if bloqueantes:
        log.warning(
            "%s: %s%s",
            nodo,
            cuenta(len(bloqueantes), "error bloqueante", "errores bloqueantes"),
            ""
            if agotados
            else "; no se repite la llamada: son los mismos del intento anterior"
            if repetido and razon == IGUALES_AL_ANTERIOR
            else f"; no se repite la llamada: {razon}"
            if repetido and razon == BASTAN_LAS_POR_REVISAR
            else f"; no se repite la llamada: el intento {razon}"
            if repetido
            else "; se repite la llamada",
        )
        for e in bloqueantes[:3]:
            log.warning("  %s", e[:240])
    agotado = "Se agotó el único intento" if cfg.max_intentos == 1 else f"Se agotaron los {cfg.max_intentos} intentos"
    if agotados:
        mensajes.append(f"ALERTA: {agotado} de {nodo} sin resolver los errores bloqueantes; revise manualmente.")
    elif repetido and razon == IGUALES_AL_ANTERIOR:
        mensajes.append(
            f"ALERTA: El intento {intento} de {_ETAPA_EN_FRASE.get(nodo, nodo)} dejó los mismos errores bloqueantes que el anterior; "
            "no se repitió la llamada al modelo porque no iba a cambiar el resultado. Quedaron reglas de calidad sin cumplir: revise manualmente."
        )
    elif repetido and razon == BASTAN_LAS_POR_REVISAR:
        mensajes.append(
            f"ALERTA: El intento {intento} de {_ETAPA_EN_FRASE.get(nodo, nodo)} quedó por debajo del mínimo de citas verificadas, pero {razon}; "
            "no se repitió la llamada al modelo porque otra repetición no iba a conseguir lo que una confirmación resuelve. Mientras el "
            "juez no confirme esos pasajes, quedan el bloqueo y la marca de falta en el documento."
        )
    elif repetido:
        mensajes.append(
            f"ALERTA: El intento {intento} de {_ETAPA_EN_FRASE.get(nodo, nodo)} {razon}; no se repitió la llamada al modelo porque otra "
            "repetición no iba a conseguir las citas que faltan. Quedaron reglas de calidad sin cumplir: revise manualmente."
        )
    n_alertas = sum(1 for m in mensajes if m.startswith("ALERTA:"))
    if not bloqueantes:
        texto = f"Validación sin errores bloqueantes: {n_alertas} alerta{'' if n_alertas == 1 else 's'} para revisar."
    elif agotados:
        texto = f"{agotado} con {cuenta(len(bloqueantes), 'error bloqueante', 'errores bloqueantes')} sin resolver; queda para revisión manual."
    elif repetido and razon == IGUALES_AL_ANTERIOR:
        texto = (
            f"{cuenta(len(bloqueantes), 'error bloqueante', 'errores bloqueantes')}, los mismos del intento anterior; "
            "no se repite la llamada y queda para revisión manual."
        )
    elif repetido and razon == BASTAN_LAS_POR_REVISAR:
        texto = f"{cuenta(len(bloqueantes), 'error bloqueante', 'errores bloqueantes')}; {razon}: no se repite la llamada y queda para su confirmación."
    elif repetido:
        texto = f"{cuenta(len(bloqueantes), 'error bloqueante', 'errores bloqueantes')}; el intento {razon}: no se repite la llamada y queda para revisión manual."
    else:
        texto = f"{cuenta(len(bloqueantes), 'error bloqueante', 'errores bloqueantes')}; se repite la llamada (intento {intento + 1} de {cfg.max_intentos})."
    eventos.emitir(
        _ETAPA_VALIDACION.get(nodo, nodo),
        "verifica",
        texto,
        {"nodo": nodo, "intento": intento, "bloqueantes": [e[:240] for e in bloqueantes[:3]], "n_bloqueantes": len(bloqueantes), "n_alertas": n_alertas},
    )
    sin_reintento = {k: v for k, v in (state.get("sin_reintento") or {}).items() if k != nodo}
    if repetido:
        sin_reintento[nodo] = razon
    return {
        "errores": bloqueantes,
        "alertas": {**(state.get("alertas") or {}), nodo: mensajes},
        "sin_reintento": sin_reintento,
    }


def _es_ultima_pasada(state: Estado, cfg: Config, nodo: str, mensajes: list[str], parada: str | None = None) -> bool:
    """Tras esta validación no habrá otra llamada al modelo: se agotaron los intentos, el intento repite los errores del anterior o ``parada``."""
    bloqueantes = _bloqueantes(_unicos(mensajes))
    if not bloqueantes:
        return True
    return state.get("intentos", {}).get(nodo, 0) >= cfg.max_intentos or parada is not None or _repite_el_intento_anterior(state, nodo, bloqueantes)


def _cierre_con_guardias(
    state: Estado,
    cfg: Config,
    nodo: str,
    mensajes: list[str],
    guardias: list[tuple[list[str], list[str]]],
    parada: str | None = None,
) -> tuple[dict, bool]:
    """Cierra la validación con las guardias del texto del modelo: cada una es ``(bloqueos, avisos)``.

    Mientras otra llamada pueda arreglarlo, los bloqueos se suman a los errores y el nodo se repite con ellos. En la última
    pasada ya no hay quién los arregle: los bloqueos se cambian por sus avisos al juez y se devuelve ``True`` para que el nodo
    deje en el estado el texto corregido (sin el marcador, por ejemplo)."""
    bloqueos = [m for b, _ in guardias for m in b]
    if not bloqueos:
        return _cierre_validacion(state, cfg, nodo, mensajes, parada=parada), False
    if not _es_ultima_pasada(state, cfg, nodo, [*mensajes, *bloqueos], parada):
        return _cierre_validacion(state, cfg, nodo, [*mensajes, *bloqueos], parada=parada), False
    avisos = [m for _, a in guardias for m in a]
    intento = state.get("intentos", {}).get(nodo, 0)
    repetido = intento < cfg.max_intentos and _repite_el_intento_anterior(state, nodo, _bloqueantes(_unicos([*mensajes, *bloqueos])))
    log.warning("%s: ya no hay otra llamada; se corrige el texto del modelo y se avisa al juez (%s)", nodo, cuenta(len(avisos), "aviso"))
    eventos.emitir(
        _ETAPA_VALIDACION.get(nodo, nodo),
        "verifica",
        f"Texto del modelo corregido en {_ETAPA_EN_FRASE.get(nodo, nodo)}: {cuenta(len(avisos), 'aviso')} para el juez.",
        {"nodo": nodo, "n_avisos": len(avisos)},
    )
    return _cierre_validacion(state, cfg, nodo, [*mensajes, *avisos], repetido_antes=repetido, parada=parada), True


def _exigir_dataset(cfg: Config) -> None:
    """Falla antes de pagar la redacción si el dataset de sentencias, que solo se usa al verificar las citas, no se puede obtener."""
    if cfg.llm.proveedor != "fake" and not citas.dataset_vigente(cfg):
        citas.cargar_dataset(cfg)


def nodo_apertura(state: Estado, cfg: Config, cliente: LLMClient) -> dict:
    _exigir_dataset(cfg)
    ing = Ingesta.model_validate(state["ingesta"])
    plan = contexto_documentos.apertura(ing, cfg.max_chars_documento)
    if plan.recortes:
        _emitir_recortes("apertura", plan)
    user = "\n".join(
        [
            seccion("DOCUMENTOS", plan.texto),
            *([seccion(contexto_documentos.TITULO_OMISIONES, plan.omitidos)] if plan.omitidos else []),
            seccion("METADATOS", _json(ing.metadatos.para_el_modelo())),
            *([seccion("AGENCIA OFICIOSA", agencia.instrucciones_para_el_modelo(ing.metadatos, "apertura"))] if agencia.confirmada(ing.metadatos) else []),
            seccion("EXTENSION", _extension(cfg, ("antecedentes", "sentencia_impugnada", "impugnacion"))),
            *_correcciones(state, "apertura", "rehacer_apertura", "apertura"),
        ]
    )
    ap, llamada, intentos = _llamar(cliente, cfg, state, "apertura", user, AperturaLLM, lectura_parcial=bool(plan.recortes))
    fusionados = _fusionar_metadatos(ing.metadatos, ap.metadatos)
    metadatos, alertas_de_agencia = agencia.identificacion_de_la_titular(fusionados, ing)
    if fusionados.accionante_identificacion and not metadatos.accionante_identificacion:
        # El render y la vista del RESUELVE rellenan lo que falta con la lectura cruda del modelo: la descartada tampoco puede volver por ahí.
        ap.metadatos.accionante_identificacion = ""
    cotejo = _cotejar_accionadas(ing, ap.metadatos)
    if cotejo is not None and cotejo.aplicada:
        metadatos = metadatos.model_copy(update={"accionadas": cotejo.lista})
    ap = entidades.nombrar_contestaciones(ap, [*metadatos.accionadas, *metadatos.vinculadas])
    return {
        "apertura": ap.model_dump(mode="json"),
        "metadatos": metadatos.model_dump(mode="json"),
        "intentos": intentos,
        "bitacora": [llamada],
        "alertas": {
            **(state.get("alertas") or {}),
            "ingesta": [*ing.alertas, *alertas_de_agencia],
            "lectura_apertura": [r.aviso() for r in plan.recortes],
        },
    }


_CAMPOS_COMPARABLES = ("juzgado_a_quo", "accionante", "accionadas", "vinculadas", "impugnante", "impugnante_rol")


def _clave_comparable(valor: Any) -> Any:
    def uno(v: str) -> str:
        return unicodedata.normalize("NFC", " ".join(v.split())).casefold()

    if isinstance(valor, list):
        return sorted(uno(v) for v in valor)
    return uno(valor) if isinstance(valor, str) else valor


def _cotejar_accionadas(ing: Ingesta, modelo: MetadatosLLM) -> entidades.Cotejo | None:
    a, b = ing.metadatos.accionadas, modelo.accionadas
    if not (a and b) or _clave_comparable(a) == _clave_comparable(b):
        return None
    return entidades.cotejar_accionadas(ing, modelo)


def _verificar_metadatos(ap: AperturaLLM, ing: Ingesta) -> list[str]:
    mensajes: list[str] = []
    modelo = ap.metadatos.model_dump()
    for campo, valor in modelo.items():
        textos = [valor] if isinstance(valor, str) else valor
        for texto in filter(None, textos):
            mensajes += [
                f"{m.rstrip('.')} (metadatos, campo {campo})." for m in lint.datos_ajenos(texto, ing)
            ]
    codigo = ing.metadatos.model_dump()
    for campo in _CAMPOS_COMPARABLES:
        a, b = codigo.get(campo), modelo.get(campo)
        if campo == "accionante" and ing.metadatos.agente_oficioso and b and agencia.misma_persona(b, ing.metadatos.agente_oficioso):
            continue
        if campo != "accionadas" and a and b and not entidades.misma_lectura(a, b, numero=campo == "juzgado_a_quo"):
            mensajes.append(
                f"{lint.ALERTA}En metadatos, campo {campo}, la ingesta extrajo {a!r} y el modelo leyó {b!r}; "
                "se conserva el de la ingesta, verifique cuál es correcto."
            )
    if (cotejo := _cotejar_accionadas(ing, ap.metadatos)) and cotejo.con_diferencias:
        mensajes.append(entidades.mensaje_accionadas(cotejo))
    return mensajes


def nodo_validar_apertura(state: Estado, cfg: Config, jev: JevClient | None = None) -> dict:
    ap = AperturaLLM.model_validate(state["apertura"])
    ing = Ingesta.model_validate(state["ingesta"])
    mensajes = list(lint.anclas_literales(ap, ing))

    secciones = {
        "antecedentes": ap.antecedentes_hechos,
        "sentencia_impugnada": ap.sentencia_impugnada,
        "impugnacion": ap.impugnacion,
    }
    prosa = {**secciones, **{f"contestacion de {c.entidad}": c.texto for c in ap.contestaciones}}
    for campo, texto in prosa.items():
        mensajes += lint.lint_prosa(texto, campo)
        mensajes += lint.datos_ajenos(texto, ing)
        mensajes += lint.residuos(texto)
    antecedentes = "\n\n".join([ap.antecedentes_hechos, *(c.texto for c in ap.contestaciones)])
    medidas = {**secciones, "antecedentes": antecedentes}
    for campo, texto in medidas.items():
        mensajes += lint.extension(texto, cfg.rango_palabras[campo], campo)
    mensajes += _verificar_metadatos(ap, ing)
    mensajes += lint.inadmision_en_antecedentes(ap, ing)
    previo_fallo = state.get("jev_fallo_apertura")
    if previo_fallo and state.get("intentos", {}).get("apertura", 0) > 1:
        alertas_jev, llamadas_jev, metadatos_jev = [previo_fallo], [], None
    else:
        alertas_jev, llamadas_jev, metadatos_jev = verificar_apertura(ing, ap, jev, cfg)
    fallo_jev = next((a for a in alertas_jev if a.startswith(FALLO_APERTURA)), None)
    mensajes += alertas_jev
    mensajes += lint.duplicados_apertura(ap, cfg.jaccard_duplicados)

    ids = [r.id for r in ap.reparos]
    if not ids:
        mensajes.append("ALERTA: No se identificó ningún reparo en el escrito de impugnación; revíselo.")
    if len(set(ids)) != len(ids):
        mensajes.append("BLOQUEA: Los identificadores de reparo (R1, R2, ...) deben ser únicos.")
    parrafos_impugnacion = [p for p in ap.impugnacion.split("\n\n") if p.strip()]
    if len(parrafos_impugnacion) < len(ids):
        mensajes.append("ALERTA: La sección de impugnación tiene menos párrafos que reparos; puede faltar alguno.")
    corpus = relleno.Corpus.de_ingesta(ing)
    md = Metadatos.model_validate(state.get("metadatos") or ing.metadatos.model_dump(mode="json"))
    hallados = [
        *relleno.hallar(ap, corpus, "apertura", relleno.OMITIDOS | {"metadatos"}),
        *relleno.hallar(md, corpus, "metadatos"),
    ]
    cierre, corregir = _cierre_con_guardias(
        state, cfg, "apertura", mensajes, [(relleno.bloqueos(hallados), relleno.avisos_de_lo_quitado(hallados))]
    )
    corregido = {}
    if corregir and hallados:
        corregido = {
            "apertura": relleno.quitar(ap, corpus).model_dump(mode="json"),
            "metadatos": relleno.quitar(md, corpus).model_dump(mode="json"),
        }
    return {
        **cierre,
        **corregido,
        "bitacora": llamadas_jev,
        "jev_metadatos": metadatos_jev,
        "jev_fallo_apertura": fallo_jev,
    }


def _con_identificacion(state: Estado, ident: Identificacion) -> dict:
    _espejar_identificacion(Path(state["caso_dir"]), ident)
    return {
        "apoderados": ident.model_dump(mode="json"),
        "alertas": {**(state.get("alertas") or {}), "apoderados": list(ident.alertas)},
    }


def _espejar_identificacion(caso_dir: Path, ident: Identificacion) -> None:
    """Copia la identificación al registro del caso, que lee la pestaña Apoderados, y pone en la cola de
    consultas de vigencia las cédulas verificadas (la cola no hace nada si la consulta está apagada).
    Si algo falla, solo se registra: la corrida sigue y el borrador ofrece subir el certificado."""
    if not caso_dir.is_dir():
        return
    from tutela2 import registro_apoderados, vigencia

    try:
        registro_apoderados.espejar(caso_dir, ident)
    except Exception as e:
        log.warning("apoderados: no se pudo copiar la identificación al registro del caso (%s)", type(e).__name__)
        return
    try:
        vigencia.COLA.encolar(caso_dir, [a.cedula for a in ident.apoderados if a.cedula])
    except Exception as e:
        log.warning("apoderados: no se pudo poner en cola la consulta de vigencia (%s)", type(e).__name__)


def nodo_apoderados(state: Estado, cfg: Config, cliente: LLMClient) -> dict:
    """Identifica a los abogados de las partes. Nunca detiene ni repite la corrida: si falla, deja una alerta.

    Se omite si está desactivado o si ni el expediente ni las partes de los metadatos cambiaron desde
    la última identificación (``rehacer_apertura`` conserva así los mismos ids; si corrige las partes,
    la identificación se rehace con ellas). Sus eventos van en la etapa de apertura y no llevan
    números de cédula.
    """
    if not cfg.apoderados.activo:
        return {}
    ing = Ingesta.model_validate(state["ingesta"])
    md = Metadatos.model_validate(state["metadatos"])
    anterior = state.get("apoderados") or {}
    if anterior.get("ingesta_sha") == apoderados.huella_ingesta(ing) and anterior.get("metadatos_sha") == apoderados.huella_partes(md):
        eventos.emitir(
            "apertura",
            "verifica",
            "Apoderados: ni el expediente ni las partes cambiaron; se conserva la identificación anterior.",
            {"nodo": "apoderados"},
        )
        return {}
    texto, alertas_texto = ingest.paginas_para_apoderados(ing, cfg.apoderados.max_chars)
    n_paginas, n_docs = texto.count("\n[p. "), texto.count("### DOC ")
    eventos.emitir(
        "apertura",
        "lee",
        f"Identificación de apoderados: {cuenta(n_paginas, 'página pertinente', 'páginas pertinentes')} de {cuenta(n_docs, 'documento')}.",
        {"nodo": "apoderados", "paginas": n_paginas, "documentos": n_docs, "caracteres": len(texto)},
    )
    salida: dict = {}
    propuesta = ApoderadosLLM()
    if texto:
        user = "\n".join(
            [
                seccion("DOCUMENTOS", texto),
                seccion("METADATOS", _json({c: getattr(md, c) for c in apoderados.CAMPOS_PARTES})),
            ]
        )
        try:
            propuesta, llamada, intentos = _llamar(cliente, cfg, state, "apoderados", user, ApoderadosLLM, etapa="apertura")
        except Exception as e:
            log.warning("apoderados: la identificación falló (%s); la corrida sigue con una alerta", type(e).__name__)
            return _con_identificacion(state, Identificacion(alertas=[*alertas_texto, apoderados.ALERTA_FALLA]))
        salida = {"intentos": intentos, "bitacora": [llamada]}
    try:
        ident = apoderados.verificar(propuesta, ing, md)
    except Exception as e:
        marco = traceback.extract_tb(e.__traceback__)[-1]
        log.error(
            "apoderados: falló la verificación (%s en %s:%s); la corrida sigue con una alerta",
            type(e).__name__,
            Path(marco.filename).name,
            marco.lineno,
        )
        ident = Identificacion(alertas=[apoderados.ALERTA_FALLA_VERIFICACION])
    ident.alertas = list(dict.fromkeys([*alertas_texto, *ident.alertas]))
    con_poder = sum(1 for a in ident.apoderados if a.poderes)
    eventos.emitir(
        "apertura",
        "verifica",
        f"Apoderados: {len(ident.apoderados)} identificado{'' if len(ident.apoderados) == 1 else 's'}, "
        f"{con_poder} con poder hallado; {len(ident.sin_apoderado)} parte{'' if len(ident.sin_apoderado) == 1 else 's'} "
        "sin abogado.",
        {
            "nodo": "apoderados",
            "apoderados": len(ident.apoderados),
            "con_poder": con_poder,
            "sin_apoderado": len(ident.sin_apoderado),
            "alertas": len(ident.alertas),
        },
    )
    return {**salida, **_con_identificacion(state, ident)}


def _edad_de_las_citas(state: Estado) -> str:
    """Solo en un reintento que ya va a ocurrir por otra causa: la edad de las citas del intento anterior, para que el modelo pueda preferir
    sentencias posteriores al corte sin que cueste una llamada más."""
    if not (state.get("intentos", {}).get("consideraciones", 0) > 0 and state.get("errores")):
        return ""
    previas = [cv for cv in (CitaVerificada.model_validate(c) for c in state.get("citas") or []) if cv.anio]
    if not previas:
        return ""
    hoy = termino.hoy().year
    corte = hoy - lint.ANIOS_CITA_ACTUAL
    detalle = ", ".join(f"{cv.id} {cv.sentencia_norm or cv.sentencia_original} ({cv.anio}, {cuenta(hoy - cv.anio, 'año')})" for cv in previas)
    antiguas = sum(1 for cv in previas if cv.anio < corte)
    return (
        f"Citas del intento anterior: {detalle}. {antiguas} de {len(previas)} son anteriores a {corte}. Si la doctrina sobre el punto lo "
        f"permite, sustituye o complementa con sentencias de {corte} en adelante que reiteren o unifiquen la regla, sin inventar; si no, "
        "conserva la que corresponde."
    )


def nodo_consideraciones(state: Estado, cfg: Config, cliente: LLMClient) -> dict:
    _exigir_dataset(cfg)
    ap = AperturaLLM.model_validate(state["apertura"])
    md = Metadatos.model_validate(state["metadatos"])
    limites = f"Máximo de bloques temáticos: {cfg.max_bloques_tematicos}"
    limites += f"\nReparos que deben quedar respaldados por al menos una cita: {', '.join(r.id for r in ap.reparos) or 'ninguno'}"
    if cfg.verificar_relatoria:
        limites += (
            f"\nMínimo de citas verificadas: {cfg.min_citas_ok}"
            f"\nMínimo de palabras por cita: {cfg.min_palabras_cita}"
        )
        if cfg.min_citas_ok > 0:
            limites += (
                f"\nCitas que debes proponer: al menos {cfg.min_citas_ok} sentencias distintas en total, aunque haya menos reparos "
                f"que ese número ({len(ap.reparos)}); cada una con su `regla` y, solo si recuerdas el fragmento palabra por palabra, "
                "su `texto_citado` (si no, déjalo vacío: el sistema lo toma de la sentencia)"
            )
    else:
        limites += "\nSin verificación contra la relatoría, `texto_citado` debe ser un fragmento literal: el sistema no puede tomarlo de la sentencia"
    limites += (
        f"\nVigencia de las citas: prefiere sentencias de {termino.hoy().year - lint.ANIOS_CITA_ACTUAL} en adelante cuando la doctrina "
        "sobre el punto lo permita, sin inventar; una anterior solo si es la que originó o unificó la regla y ninguna posterior la modificó"
    )
    user = "\n".join(
        [
            seccion("REPAROS", _json([{"id": r.id, "sintesis": r.sintesis} for r in ap.reparos])),
            seccion("DERECHOS", _json(md.derechos_invocados)),
            seccion("SENTENCIA IMPUGNADA", ap.sentencia_impugnada),
            seccion("IMPUGNACION", ap.impugnacion),
            seccion("DEFENSAS", defensas.defensas_anonimas(ap, md)),
            seccion("LIMITES", limites),
            *([seccion("SENTENCIAS HITO", hito)] if (hito := hitos.seccion_para_el_modelo(md.derechos_invocados)) else []),
            seccion("EXTENSION", _extension(cfg, ("consideraciones",))),
            *_correcciones(state, "consideraciones", "rehacer_consideraciones", "consideraciones"),
            *([seccion("EDAD DE LAS CITAS", edad)] if (edad := _edad_de_las_citas(state)) else []),
        ]
    )
    cons, llamada, intentos = _llamar(cliente, cfg, state, "consideraciones", user, ConsideracionesLLM)
    return {"consideraciones": cons.model_dump(mode="json"), "intentos": intentos, "bitacora": [llamada]}


def _unir_motivos(motivos: list[str]) -> str:
    texto = " ".join(m.strip() for m in motivos) or "sin detalle"
    return texto if texto.endswith((".", "!", "?")) else f"{texto}."


def _registrar_cierre_de_consideraciones(state: Estado, cfg: Config, verificadas: list[CitaVerificada], cierre: dict) -> None:
    """Una línea por ciclo de consideraciones, cuando ya no habrá otra llamada al modelo: cuántas se hicieron (cada una puede
    cobrarse), cómo quedaron las citas y por qué se cerró. Sin datos del caso."""
    if _hay_reintento({**state, **cierre}, cfg, "consideraciones"):
        return
    intentos = state.get("intentos", {}).get("consideraciones", 0)
    errores = cierre["errores"]
    ok = sum(1 for cv in verificadas if cv.estado == "ok")
    rechazadas = sum(1 for cv in verificadas if cv.estado == "rechazada")
    elegidas = sum(1 for cv in verificadas if cv.pasaje_del_sistema)
    confirmadas = sum(1 for cv in verificadas if cv.confirmada_por_el_juez)
    sin_relevancia = sum(1 for cv in verificadas if cv.resolucion == "sin_relevancia")
    sin_bloqueo = rechazadas if _minimo_cubierto(cfg, verificadas) else 0
    bajo_la_barra = sum(1 for cv in verificadas if cv.pasaje_del_sistema_a_revisar)
    copiados = sum(1 for cv in verificadas if cv.copiado_del_sistema)
    para_revisar = [cv for cv in verificadas if cv.estado == "alerta"]
    sin_acceso = lint.citas_sin_acceso(verificadas)
    sin_ubicar = [cv for cv in para_revisar if cv.pagina_ok and cv.seccion == "desconocida"]
    sin_mayoria = [cv for cv in para_revisar if cv.resolucion == "sin_mayoria"]
    causas = [
        *([f"{len(sin_acceso)} sin acceso a la relatoría"] if sin_acceso else []),
        *([f"{len(sin_ubicar)} sin ubicar en la decisión de la mayoría"] if sin_ubicar else []),
        *([f"{len(sin_mayoria)} sin poder delimitar la mayoría para elegir el pasaje"] if sin_mayoria else []),
        *([f"{cuenta(bajo_la_barra, 'pasaje del sistema', 'pasajes del sistema')} bajo el {citas.UMBRAL_CUENTA:.0%} de cercanía"] if bajo_la_barra else []),
    ]
    revisar = f"{len(para_revisar)} para revisar" + (f" ({', '.join(causas)})" if causas else "")
    de_verificadas = [
        *([f"{elegidas} con el pasaje elegido por el sistema"] if elegidas else []),
        *([f"{confirmadas} confirmadas por el juez"] if confirmadas else []),
    ]
    de_rechazadas = [
        *([f"{sin_relevancia} sin pasaje pertinente en la sentencia"] if sin_relevancia else []),
        *([f"{sin_bloqueo} sin bloquear porque el mínimo ya se cumple"] if sin_bloqueo else []),
    ]
    if not errores:
        motivo = "sin errores bloqueantes"
        if sin_acceso and ok < cfg.min_citas_ok:
            motivo += "; el mínimo de citas verificadas queda sin cumplir solo por falta de acceso a la relatoría (alerta, sin repetir la llamada)"
    elif "consideraciones" in cierre["sin_reintento"]:
        razon = cierre["sin_reintento"]["consideraciones"]
        bloqueantes = cuenta(len(errores), "error bloqueante", "errores bloqueantes")
        motivo = (
            f"{bloqueantes} iguales a los del intento anterior (no se repitió la llamada)"
            if razon == IGUALES_AL_ANTERIOR
            else f"{bloqueantes}; {razon}: {lint.frase_de_confirmaciones(verificadas, cfg.min_citas_ok)} (no se repitió la llamada)"
            if razon == BASTAN_LAS_POR_REVISAR
            else f"{bloqueantes} y el último intento {razon} (no se repitió la llamada)"
        )
    else:
        motivo = f"se agotaron los {cfg.max_intentos} intentos con {cuenta(len(errores), 'error bloqueante', 'errores bloqueantes')}"
    (log.warning if errores else log.info)(
        "consideraciones: %s; citas: %s, %s, %s%s; cierre: %s",
        cuenta(intentos, "intento"),
        cuenta(ok, "verificada") + (f" ({'; '.join(de_verificadas)})" if de_verificadas else ""),
        cuenta(rechazadas, "rechazada") + (f" ({'; '.join(de_rechazadas)})" if de_rechazadas else ""),
        revisar,
        f"; copiados del sistema: {copiados}" if copiados else "",
        motivo,
    )


def _minimo_cubierto(cfg: Config, verificadas: list[CitaVerificada]) -> bool:
    """Ya hay tantas citas verificadas distintas como exige el mínimo (y al menos una): una cita rechazada de más no justifica repetir la
    redacción, que se paga."""
    return cfg.verificar_relatoria and lint.minimo_cumplido(verificadas, cfg.min_citas_ok)


def _sin_cubrir(verificadas: list[CitaVerificada]) -> set[str]:
    """Las sentencias cuya cita no cuenta por culpa de la cita misma: rechazadas, o con un pasaje del sistema que no llega a la barra."""
    return {cv.sentencia_norm or cv.sentencia_original for cv in verificadas if cv.estado == "rechazada" or cv.pasaje_del_sistema_a_revisar}


def _bastan_las_por_revisar(cfg: Config, verificadas: list[CitaVerificada]) -> str | None:
    """Las verificadas más los pasajes «para revisar» que el juez puede confirmar (sin las rechazadas ni las que no se pudieron verificar por
    acceso) ya cubren el mínimo: lo que falta lo resuelve una confirmación suya (judicabot#288), no otra llamada pagada que busque otro pasaje."""
    return BASTAN_LAS_POR_REVISAR if cfg.verificar_relatoria and lint.bastan_las_confirmaciones(verificadas, cfg.min_citas_ok) else None


def _sin_avance_en_citas(state: Estado, previas: list[CitaVerificada], verificadas: list[CitaVerificada]) -> str | None:
    """Desde el segundo intento: si el último no ganó citas verificadas y las sentencias que no cuentan cambiaron (alguna es nueva), el modelo
    está cambiando de sentencia sin conseguir ninguna; otra llamada solo cobraría otra vez."""
    if state.get("intentos", {}).get("consideraciones", 0) < 2 or not previas:
        return None
    ganadas = lint.recuento_de_citas(verificadas)[0] - lint.recuento_de_citas(previas)[0]
    return SIN_AVANCE_EN_CITAS if ganadas <= 0 and _sin_cubrir(verificadas) - _sin_cubrir(previas) else None


def _mensajes_de_citas(
    cfg: Config, verificadas: list[CitaVerificada], cons: ConsideracionesLLM, ap: AperturaLLM
) -> tuple[list[str], list[str]]:
    """Lo que las citas verificadas le dicen a quien revisa: un mensaje por cita que no cuenta limpia, el mínimo de citas y, aparte, la
    jerarquía del despacho. Solo depende de las citas, así que la confirmación del juez recalcula estos mensajes y deja los demás."""
    mensajes: list[str] = []
    minimo = lint.minimo_citas_ok(verificadas, cfg.min_citas_ok, cfg.min_palabras_cita) if cfg.verificar_relatoria else []
    detalle_en_minimo = any(m.startswith("BLOQUEA:") for m in minimo)
    cubierto = _minimo_cubierto(cfg, verificadas)
    for cv in verificadas:
        if cv.estado == "rechazada" and cubierto:
            mensajes.append(
                f"ALERTA: La cita {cv.id} ({cv.sentencia_original}) no se pudo respaldar con un pasaje de la sentencia: "
                f"{_unir_motivos(cv.motivos)} Como el mínimo de citas verificadas "
                "ya se cumple, no se repitió la redacción: en el documento queda ⟦FALTA: cita rechazada …⟧ en su lugar; sustitúyala o "
                "quítela antes de firmar."
            )
        elif cv.estado == "rechazada":
            detalle = (
                "su detalle está en la lista de citas que no cuentan del error del mínimo de citas verificadas."
                if detalle_en_minimo
                else _unir_motivos(cv.motivos)
            )
            mensajes.append(f"BLOQUEA: La cita {cv.id} ({cv.sentencia_original}) fue rechazada: {detalle} {REGLA_DE_ORO}")
        elif cv.estado == "alerta":
            mensajes.append(f"ALERTA: La cita {cv.id} ({cv.sentencia_original}) requiere revisión: {_unir_motivos(cv.motivos)}")
        elif cv.pasaje_del_sistema:
            mensajes.append(f"ALERTA: La cita {cv.id} ({cv.sentencia_original}) requiere confirmación: {_unir_motivos(cv.motivos[:1])}")
    mensajes += minimo
    return mensajes, lint.cobertura_citas_consideraciones(cons, verificadas, ap.reparos, termino.hoy().year)


MENSAJES_DE_CIERRE_DE_REINTENTOS = ("ALERTA: Se agotó", "ALERTA: El intento ")


def cambios_por_confirmacion(valores: dict, cfg: Config, nuevas: list[CitaVerificada]) -> dict:
    """El estado que cambia cuando el juez confirma (o deja de confirmar) un pasaje «para revisar»: las citas y, de lo que se dijo en
    ``alertas`` de las consideraciones, solo lo que depende de ellas. Si ya no queda ningún bloqueo, se van también los avisos de que
    se agotaron los intentos. No llama al modelo ni vuelve a verificar nada."""
    cons = ConsideracionesLLM.model_validate(valores["consideraciones"])
    ap = AperturaLLM.model_validate(valores["apertura"])
    viejas = [CitaVerificada.model_validate(c) for c in valores.get("citas") or []]
    antes = {m for lista in _mensajes_de_citas(cfg, viejas, cons, ap) for m in lista}
    por_cita, jerarquia = _mensajes_de_citas(cfg, nuevas, cons, ap)
    alertas = dict(valores.get("alertas") or {})
    conservadas = [m for m in alertas.get("consideraciones") or [] if m not in antes]
    mensajes = _unicos([*conservadas, *por_cita, *jerarquia])
    if not _bloqueantes(mensajes):
        mensajes = [m for m in mensajes if not m.startswith(MENSAJES_DE_CIERRE_DE_REINTENTOS)]
    alertas["consideraciones"] = mensajes
    return {"citas": [cv.model_dump(mode="json") for cv in nuevas], "alertas": alertas, "errores": _bloqueantes(mensajes)}


def nodo_verificar_consideraciones(state: Estado, cfg: Config) -> dict:
    cons = ConsideracionesLLM.model_validate(state["consideraciones"])
    ap = AperturaLLM.model_validate(state["apertura"])
    md = Metadatos.model_validate(state["metadatos"])

    contexto = lint.contexto_de_citas(cons)
    propuestas = [c if c.regla.strip() else c.model_copy(update={"regla": contexto.get(c.id, "")}) for c in cons.citas]
    previas = [CitaVerificada.model_validate(c) for c in state.get("citas") or []]
    verificadas = citas.verificar_citas(propuestas, cfg, citas.cargar_dataset(cfg))
    citas.reclasificar_copias(verificadas, previas, cfg)
    confirmacion_citas.aplicar(verificadas, state.get("caso_dir"))
    por_estado = {e: sum(1 for cv in verificadas if cv.estado == e) for e in ("ok", "alerta", "rechazada")}
    eventos.emitir(
        "verificacion",
        "verifica",
        f"Informe de citas: {cuenta(por_estado['ok'], 'verificada')}, {por_estado['alerta']} para revisar, {cuenta(por_estado['rechazada'], 'rechazada')}.",
        por_estado,
    )
    mensajes, jerarquia = _mensajes_de_citas(cfg, verificadas, cons, ap)
    bloqueos_de_citas = set(_bloqueantes(mensajes))
    mensajes += lint.marcadores_consideraciones(cons)
    mensajes += lint.guardia_p3(cons, md)
    mensajes += lint.neutralidad_doctrinal(cons)
    mensajes += jerarquia
    textos = {"procedibilidad": cons.procedibilidad, **{f"bloque {i}": b.texto for i, b in enumerate(cons.bloques, 1)}}
    for campo, texto in textos.items():
        mensajes += lint.lint_prosa(texto, f"consideraciones, {campo}")
        mensajes += lint.residuos(texto)
        mensajes += lint.jurisprudencia_sin_cita(texto, f"consideraciones, {campo}")
    mensajes += lint.extension("\n\n".join(textos.values()), cfg.rango_palabras["consideraciones"], "consideraciones")
    mensajes += lint.duplicados_consideraciones(cons, cfg.jaccard_duplicados)
    mensajes += lint.cobertura_reparos(
        [b.reparo_ids for b in cons.bloques],
        ap.reparos,
        textos=[f"{b.titulo}\n{b.texto}" for b in cons.bloques],
        donde="consideraciones",
        unidad=("bloque", "bloques"),
    )
    if len(cons.bloques) > cfg.max_bloques_tematicos:
        mensajes.append(
            f"ALERTA: Hay {len(cons.bloques)} bloques temáticos y el máximo configurado es {cfg.max_bloques_tematicos}."
        )

    corpus = relleno.Corpus.de_ingesta(state["ingesta"])
    hallados = relleno.hallar(cons, corpus, "consideraciones")
    otros_bloqueos = [m for m in _bloqueantes(mensajes) if m not in bloqueos_de_citas] + relleno.bloqueos(hallados)
    parada = None if otros_bloqueos else _bastan_las_por_revisar(cfg, verificadas) or _sin_avance_en_citas(state, previas, verificadas)
    cierre, corregir = _cierre_con_guardias(
        state,
        cfg,
        "consideraciones",
        mensajes,
        [(relleno.bloqueos(hallados), relleno.avisos_de_lo_quitado(hallados))],
        parada,
    )
    corregido = {"consideraciones": relleno.quitar(cons, corpus).model_dump(mode="json")} if corregir and hallados else {}
    _registrar_cierre_de_consideraciones(state, cfg, verificadas, cierre)
    return {"citas": [cv.model_dump(mode="json") for cv in verificadas], **cierre, **corregido}


def _payload_decision(state: Estado) -> dict:
    ap = state["apertura"]
    md = marcadores_reparto.limpiar_metadatos(state["metadatos"])
    return {
        "reparos": ap["reparos"],
        "decision_a_quo": md.get("decision_a_quo"),
        "impugnante": md.get("impugnante"),
        "impugnante_rol": md.get("impugnante_rol"),
        "derechos_invocados": md.get("derechos_invocados", []),
        "impugnantes": md.get("impugnantes", []),
        "resultado_a_quo": md.get("resultado_a_quo"),
        "accionante_tratamiento": md.get("accionante_tratamiento"),
        "accionante_identificacion": md.get("accionante_identificacion"),
        "pruebas_nuevas_2a": ap.get("pruebas_nuevas_2a", []),
        "citas": [
            {
                k: c.get(k)
                for k in (
                    "id",
                    "sentencia_original",
                    "estado",
                    "cobertura",
                    "mp_dataset",
                    "fecha_dataset",
                    "url",
                    "motivos",
                )
            }
            for c in state.get("citas") or []
        ],
        "alertas": state.get("alertas") or {},
        "accionadas": md.get("accionadas", []),
        "vinculadas": md.get("vinculadas", []),
        "fecha_hoy": termino.hoy().isoformat(),
    }


def _errores_validacion(e: ValidationError) -> list[str]:
    return [
        f"Campo '{'.'.join(str(p) for p in err['loc']) or 'decision'}' inválido: {err['msg']}." for err in e.errors()
    ]


def nodo_decision(state: Estado) -> dict:
    payload = _payload_decision(state)
    errores: list[str] = []
    while True:
        valor = interrupt({**payload, "errores": errores})
        try:
            decision = Decision.model_validate(valor)
        except ValidationError as e:
            errores = _errores_validacion(e)
            continue
        errores = decision.errores()
        if not errores:
            break

    intentos = dict(state.get("intentos") or {})
    if decision.accion == "rehacer_apertura":
        intentos.update(apertura=0, consideraciones=0)
    elif decision.accion == "rehacer_consideraciones":
        intentos["consideraciones"] = 0
    else:
        intentos["caso_concreto"] = 0
    registro = {**decision.model_dump(mode="json", exclude=decision.extensiones_vacias()), "fecha": _ahora()}
    return {"decisiones": [registro], "intentos": intentos, "errores": [], "restauracion_correccion": None}


def _reparos_con_disposicion(ap: AperturaLLM, decision: Decision) -> list[dict]:
    disposiciones = {d.reparo_id: d for d in decision.por_reparo}
    salida = []
    for r in ap.reparos:
        d = disposiciones.get(r.id)
        salida.append(
            {
                "id": r.id,
                "sintesis": r.sintesis,
                "disposicion": d.disposicion if d else "SIN_DISPOSICION_EXPRESA",
                "nota": d.nota if d else "",
            }
        )
    return salida


def _emitir_recortes(nodo: str, plan: contexto_documentos.Contexto) -> None:
    omitidos = sum(r.omitido for r in plan.recortes)
    parciales = len(plan.recortes) - omitidos
    eventos.emitir(
        nodo, "lee",
        f"Por el límite de lectura, archivos recibidos en parte: {parciales}; archivos no recibidos: {omitidos}.",
        {"parciales": parciales, "omitidos": omitidos},
    )


_CLAVES_DETERMINACIONES = ("prevenir", "desvincular", "compulsa")


def _ordenes_renderizadas(decision: Decision, md: Metadatos) -> str:
    lineas = [
        "- " + "\n  ".join([n.texto, *n.literales])
        for n in formulas.numerales(decision, md)
        if n.clave.startswith(("orden:", "libre:")) or n.clave in _CLAVES_DETERMINACIONES
    ]
    return "\n".join(lineas)


def nodo_caso_concreto(state: Estado, cfg: Config, cliente: LLMClient) -> dict:
    ap = AperturaLLM.model_validate(state["apertura"])
    cons = ConsideracionesLLM.model_validate(state["consideraciones"])
    md = Metadatos.model_validate(state["metadatos"])
    ing = Ingesta.model_validate(state["ingesta"])
    decision = Decision.model_validate(_ultima_decision(state))
    plan = contexto_documentos.caso_concreto(ing, cfg)
    if plan.recortes:
        _emitir_recortes("caso_concreto", plan)
    verificadas = [CitaVerificada.model_validate(c) for c in state.get("citas") or []]
    disponibles = [
        {
            "id": cv.id,
            "marcador": f"[[CITA:{cv.id}]]",
            "referencia": citas.formatear_referencia(cv),
            "estado": cv.estado,
            "texto_citado": cv.texto_citado,
            "reparo_ids": cv.reparo_ids,
        }
        for cv in verificadas
        if cv.estado in ("ok", "alerta")
    ]
    contestaciones = "\n\n".join(f"{c.entidad}: {c.texto}" for c in ap.contestaciones)
    cronologia = "\n".join(f"{e.fecha or 's. f.'} | {e.hecho} ({e.doc_id}) «{e.cita_literal}»" for e in ap.cronologia)
    bloques = "\n\n".join(f"{b.titulo}\n{b.texto}" for b in cons.bloques)
    excluidos = {"accion", "instruccion", "decidido_por", "previo_sha256", "previo_verificado", *decision.extensiones_vacias()}
    if not {"AMPARAR", "NEGAR"} & set(decision.sentidos()):
        excluidos.add("derechos")
    user = "\n".join(
        [
            seccion("DECISION", _json(decision.model_dump(mode="json", exclude=excluidos))),
            seccion("ORDENES", _ordenes_renderizadas(decision, md) or "Ninguna"),
            seccion("REPAROS", _json(_reparos_con_disposicion(ap, decision))),
            seccion("METADATOS", _json(md.para_el_modelo())),
            *([seccion("AGENCIA OFICIOSA", agencia.instrucciones_para_el_modelo(md, "caso_concreto"))] if agencia.confirmada(md) else []),
            seccion("ANTECEDENTES", ap.antecedentes_hechos + "\n\n" + contestaciones),
            seccion("CRONOLOGIA", cronologia),
            seccion("DOCUMENTOS", plan.texto),
            *([seccion(contexto_documentos.TITULO_OMISIONES, plan.omitidos)] if plan.omitidos else []),
            seccion("SENTENCIA IMPUGNADA", ap.sentencia_impugnada),
            seccion("IMPUGNACION", ap.impugnacion),
            seccion("PRUEBAS NUEVAS", _json(ap.pruebas_nuevas_2a)),
            seccion("CONSIDERACIONES", cons.procedibilidad + "\n\n" + bloques),
            seccion("CITAS", _json(disponibles)),
            seccion("EXTENSION", _extension(cfg, ("caso_concreto",))),
            seccion("LISTAS", "permitidas" if cfg.permitir_listas_caso else "no permitidas"),
            *_correcciones(state, "caso_concreto", "rehacer_caso_concreto", "caso"),
        ]
    )
    caso, llamada, intentos = _llamar(cliente, cfg, state, "caso_concreto", user, CasoConcretoLLM, lectura_parcial=bool(plan.recortes))
    alertas = {k: v for k, v in (state.get("alertas") or {}).items()}
    alertas["documentos_caso"] = [r.aviso(caso=True) for r in plan.recortes]
    return {"caso": caso.model_dump(mode="json"), "intentos": intentos, "bitacora": [llamada], "alertas": alertas}


def _ingesta_con_decision(ing: Ingesta, decision: Decision, ordenes: str = "") -> Ingesta:
    texto = json.dumps(
        decision.model_dump(mode="json", exclude={"previo_sha256", "previo_verificado", *decision.extensiones_vacias()}), ensure_ascii=False
    )
    fuente = Doc(
        doc_id="decision",
        ruta="decision",
        nombre="decision",
        instancia="2a",
        rol="otro",
        sha256=_sha(texto),
        paginas=[Pagina(n=1, texto=texto), *([Pagina(n=2, texto=ordenes)] if ordenes else [])],
    )
    return ing.model_copy(update={"documentos": [*ing.documentos, fuente]})


def nodo_validar_caso(state: Estado, cfg: Config) -> dict:
    caso = CasoConcretoLLM.model_validate(state["caso"])
    ap = AperturaLLM.model_validate(state["apertura"])
    cons = ConsideracionesLLM.model_validate(state["consideraciones"])
    decision = Decision.model_validate(_ultima_decision(state))
    md = Metadatos.model_validate(state["metadatos"])
    ing_expediente = Ingesta.model_validate(state["ingesta"])
    ing = _ingesta_con_decision(ing_expediente, decision, _ordenes_renderizadas(decision, md))
    verificadas = [CitaVerificada.model_validate(c) for c in state.get("citas") or []]

    textos = {"problema jurídico": caso.problema_juridico, "conclusión": caso.conclusion}
    textos.update({f"párrafo {i}": p.texto for i, p in enumerate(caso.parrafos, 1)})
    mensajes: list[str] = []
    for campo, texto in textos.items():
        mensajes += lint.lint_prosa(texto, f"caso concreto, {campo}", permitir_listas=cfg.permitir_listas_caso)
        mensajes += lint.datos_ajenos(texto, ing)
        mensajes += lint.residuos(texto)
    mensajes += lint.subconjunto_citas(caso, verificadas, ing)
    mensajes += lint.cita_verificada_en_caso(caso, verificadas, not cfg.verificar_relatoria)
    mensajes += lint.pasajes_entre_comillas(caso, ing, verificadas)
    mensajes += lint.coherencia_decision(caso, decision)
    mensajes += lint.plazos_en_caso(caso, decision)

    def cobertura(exigir: bool) -> list[str]:
        return lint.cobertura_reparos(
            [p.reparo_ids for p in caso.parrafos], ap.reparos, decision, textos=[p.texto for p in caso.parrafos], exigir_etiquetas=exigir
        )

    exigidas, aceptadas = cobertura(True), cobertura(False)
    if exigidas == aceptadas:
        mensajes += aceptadas
    mensajes += lint.cita_por_argumento(caso, verificadas, decision)
    mensajes += lint.repeticiones_en_caso(caso, cons, verificadas)
    mensajes += lint.consideraciones_vs_decision(cons, decision)
    mensajes += lint.extension("\n\n".join(textos.values()), cfg.rango_palabras["caso_concreto"], "caso concreto")
    mensajes += lint.duplicados_caso(caso, cfg.jaccard_duplicados)
    corpus = relleno.Corpus.de_ingesta(ing_expediente)
    hallados = relleno.hallar(caso, corpus, "caso concreto")
    guardias = [(relleno.bloqueos(hallados), relleno.avisos_de_lo_quitado(hallados))]
    if exigidas != aceptadas:
        guardias.append((exigidas, aceptadas))
    cierre, corregir = _cierre_con_guardias(state, cfg, "caso_concreto", mensajes, guardias)
    corregido = {"caso": relleno.quitar(caso, corpus).model_dump(mode="json")} if corregir and hallados else {}
    return {**cierre, **corregido}


def nodo_ensamblar(state: Estado, cfg: Config) -> dict:
    eventos.emitir(
        "documentos",
        "escribe",
        f"Generación del fallo con la plantilla {cfg.plantilla_gen} y de los documentos del expediente.",
        {"plantilla_gen": cfg.plantilla_gen},
    )
    salidas = expediente.generar_final(Path(state["caso_dir"]), dict(state), cfg)
    for archivo, sha in salidas.items():
        eventos.emitir("documentos", "escribe", f"Documento generado: {archivo}.", {"archivo": archivo, "sha256": sha})
    return {"salidas": salidas, "rehacer_pedido": None}


def construir(
    cfg: Config, llm: LLMClient, checkpointer: Any, jev: JevClient | None = None, *, caso_dir: Path | None = None
):
    verificador_jev = jev if jev is not None else cliente_jev(cfg)

    def local(state: Estado) -> Estado:
        return {**state, "caso_dir": str(caso_dir)} if caso_dir is not None else state

    def tras_validar_apertura(state: Estado) -> Literal["apertura", "apoderados"]:
        return "apertura" if _hay_reintento(state, cfg, "apertura") else "apoderados"

    def tras_verificar(state: Estado) -> Literal["consideraciones", "decision"]:
        return "consideraciones" if _hay_reintento(state, cfg, "consideraciones") else "decision"

    def tras_decision(state: Estado) -> Literal["apertura", "consideraciones", "caso_concreto", "restaurar_decision"]:
        if state.get("restauracion_correccion"):
            return "restaurar_decision"
        accion = _ultima_decision(state)["accion"]
        if accion == "rehacer_apertura":
            return "apertura"
        if accion == "rehacer_consideraciones":
            return "consideraciones"
        return "caso_concreto"

    def tras_validar_caso(state: Estado) -> Literal["caso_concreto", "ensamblar"]:
        return "caso_concreto" if _hay_reintento(state, cfg, "caso_concreto") else "ensamblar"

    g = StateGraph(Estado)
    g.add_node("apertura", lambda s: nodo_apertura(local(s), cfg, llm))
    g.add_node("validar_apertura", lambda s: nodo_validar_apertura(s, cfg, verificador_jev))
    g.add_node("apoderados", lambda s: nodo_apoderados(local(s), cfg, llm))
    g.add_node("consideraciones", lambda s: nodo_consideraciones(local(s), cfg, llm))
    g.add_node("verificar_consideraciones", lambda s: nodo_verificar_consideraciones(s, cfg))
    g.add_node("decision", nodo_decision)
    g.add_node("restaurar_decision", lambda s: correcciones.restaurar_archivo(local(s)))
    g.add_node("caso_concreto", lambda s: nodo_caso_concreto(local(s), cfg, llm))
    g.add_node("validar_caso", lambda s: nodo_validar_caso(s, cfg))
    g.add_node("ensamblar", lambda s: nodo_ensamblar(local(s), cfg))

    g.add_edge(START, "apertura")
    g.add_edge("apertura", "validar_apertura")
    g.add_conditional_edges("validar_apertura", tras_validar_apertura)
    g.add_edge("apoderados", "consideraciones")
    g.add_edge("consideraciones", "verificar_consideraciones")
    g.add_conditional_edges("verificar_consideraciones", tras_verificar)
    g.add_conditional_edges("decision", tras_decision)
    g.add_edge("restaurar_decision", "decision")
    g.add_edge("caso_concreto", "validar_caso")
    g.add_conditional_edges("validar_caso", tras_validar_caso)
    g.add_edge("ensamblar", END)
    return g.compile(checkpointer=checkpointer)
