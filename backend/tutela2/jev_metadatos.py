from __future__ import annotations

from typing import Any

from tutela2 import eventos, lint
from tutela2.clasificar import texto_cabecera
from tutela2.config import Config
from tutela2.jev import MAX_CHARS_ERROR, JevClient, RespuestaJev, como_error_jev, llamadas_de_consulta
from tutela2.models import AperturaLLM, Doc, Ingesta

NODO = "metadatos"
FALLO_APERTURA = f"{lint.ALERTA}Jev no pudo verificar los metadatos de la apertura."
NOMBRES_PREGUNTA = {
    "sentido_fallo": "el sentido del fallo de primera instancia",
    "sentido_clausula": "la frase del borrador sobre la decisión de primera instancia",
    "rol_impugnante": "quién impugna",
}
DESCARTES = {
    "sin_respuesta": "no respondió",
    "fuera_de_catalogo": "propuso una opción que no existe para",
    "sin_confianza": "no dio una confianza válida para",
}
SENTIDOS: tuple[str, ...] = ("ampara", "niega", "improcedente", "carencia_actual_de_objeto", "otro")
ROLES_IMPUGNANTE: tuple[str, ...] = ("accionante", "accionada", "vinculada", "otro")
ETIQUETA_SENTIDO = {
    "ampara": "ampara",
    "niega": "niega el amparo",
    "improcedente": "declara improcedente",
    "carencia_actual_de_objeto": "carencia actual de objeto",
    "otro": "otro o indeterminado",
}
ETIQUETA_ROL = {"accionante": "accionante", "accionada": "accionada", "vinculada": "vinculada", "otro": "otro"}

_DESCRIPCION_SENTIDOS = {
    "ampara": "Concede el amparo: la acción de tutela prospera y se protegen derechos fundamentales de la parte accionante.",
    "niega": "Niega el amparo: examina el fondo y concluye que no se vulneró ningún derecho fundamental.",
    "improcedente": "Declara improcedente la acción de tutela, sin decidir de fondo la vulneración alegada.",
    "carencia_actual_de_objeto": "Declara la carencia actual de objeto (hecho superado, daño consumado o situación sobreviniente).",
    "otro": "Ninguna de las anteriores, o no se puede determinar.",
}
_DESCRIPCION_ROLES = {
    "accionante": "Quien presentó la acción de tutela.",
    "accionada": "Entidad o persona contra quien se dirige la acción de tutela.",
    "vinculada": "Entidad o persona que el juez vinculó al trámite sin ser la accionada.",
    "otro": "Ninguna de las anteriores, o no se puede determinar.",
}


def _pregunta(instrucciones: str, opciones: tuple[str, ...], descripciones: dict[str, str]) -> dict:
    return {
        "type": "choice",
        "instructions": instrucciones,
        "criteria": {o: descripciones[o] for o in opciones},
    }


PREGUNTAS = {
    "sentido_fallo": _pregunta(
        "Lee solo el campo fallo_resolutivo, el tramo final de una sentencia de tutela de primera instancia. "
        "¿Qué decide la sentencia sobre la acción de tutela?",
        SENTIDOS,
        _DESCRIPCION_SENTIDOS,
    ),
    "sentido_clausula": _pregunta(
        "Lee solo el campo clausula, que resume en pasado la decisión de una sentencia de tutela de primera "
        "instancia. ¿Qué decisión describe?",
        SENTIDOS,
        _DESCRIPCION_SENTIDOS,
    ),
    "rol_impugnante": _pregunta(
        "Lee el campo escrito_impugnacion y los nombres de accionante, accionadas y vinculadas. ¿En qué calidad "
        "dentro del trámite de tutela actúa quien presenta la impugnación?",
        ROLES_IMPUGNANTE,
        _DESCRIPCION_ROLES,
    ),
}
_OPCIONES = {"sentido_fallo": SENTIDOS, "sentido_clausula": SENTIDOS, "rol_impugnante": ROLES_IMPUGNANTE}
_FUENTE = {
    "sentido_fallo": "fallo_resolutivo",
    "sentido_clausula": "clausula",
    "rol_impugnante": "escrito_impugnacion",
}


def _visibles(ing: Ingesta, rol: str) -> list[Doc]:
    return [d for d in ing.documentos if d.rol == rol and not d.ruido and d.doc_id not in ing.docs_ajenos]


def _cola_del_fallo(ing: Ingesta, limite: int) -> str:
    for d in _visibles(ing, "fallo_a_quo"):
        texto = "\n".join(p.texto for p in d.paginas if p.texto and not p.ruido).strip()
        if texto:
            return texto[max(len(texto) - limite, 0) :]
    return ""


def _cabecera_de_la_impugnacion(ing: Ingesta, limite: int) -> str:
    for d in _visibles(ing, "impugnacion"):
        texto = texto_cabecera(d).strip()[: max(limite, 0)]
        if texto:
            return texto
    return ""


def _estado(ing: Ingesta, ap: AperturaLLM, cfg: Config) -> dict[str, Any]:
    estado: dict[str, Any] = {}
    if fallo := _cola_del_fallo(ing, cfg.jev.max_chars_sentido):
        estado["fallo_resolutivo"] = fallo
    if ap.metadatos.decision_a_quo:
        estado["clausula"] = ap.metadatos.decision_a_quo
    if escrito := _cabecera_de_la_impugnacion(ing, cfg.jev.max_chars_cabecera):
        estado["escrito_impugnacion"] = escrito
        for campo in ("impugnante", "accionante", "accionadas", "vinculadas"):
            if valor := getattr(ing.metadatos, campo) or getattr(ap.metadatos, campo):
                estado[campo] = valor
    return estado


def _una_linea(texto: str) -> str:
    return " ".join(str(texto).split())


def _confianza_valida(valor: Any) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and 0 <= valor <= 1


def _enumerar(nombres: list[str]) -> str:
    return nombres[0] if len(nombres) == 1 else f"{', '.join(nombres[:-1])} y {nombres[-1]}"


def _leer_respuestas(resp: RespuestaJev, preguntas: dict) -> tuple[dict[str, tuple[str, float]], list[str], str]:
    leidas: dict[str, tuple[str, float]] = {}
    descartes: dict[str, list[str]] = {causa: [] for causa in DESCARTES}
    for id_ in preguntas:
        bruta = resp.respuestas.get(id_)
        if not isinstance(bruta, dict):
            descartes["sin_respuesta"].append(NOMBRES_PREGUNTA[id_])
            continue
        etiqueta, confianza = bruta.get("choice"), bruta.get("confidence")
        if not isinstance(etiqueta, str) or etiqueta not in _OPCIONES[id_]:
            descartes["fuera_de_catalogo"].append(NOMBRES_PREGUNTA[id_])
        elif not _confianza_valida(confianza):
            descartes["sin_confianza"].append(NOMBRES_PREGUNTA[id_])
        else:
            leidas[id_] = (etiqueta, float(confianza))
    frases = [f"Jev {texto} {_enumerar(nombres)}" for causa, texto in DESCARTES.items() if (nombres := descartes[causa])]
    alertas = [f"{lint.ALERTA}{frase}; se ignora." for frase in frases]
    return leidas, alertas, "; ".join(frases) + "; se ignoró su opinión."


def firme(lectura: tuple[str, float] | None, umbral: float) -> bool:
    return lectura is not None and lectura[1] >= umbral


def verificar_apertura(
    ing: Ingesta, ap: AperturaLLM, cliente: JevClient | None, cfg: Config
) -> tuple[list[str], list[dict], dict | None]:
    if cliente is None or cfg.jev.modo == "apagado":
        return [], [], None
    estado = _estado(ing, ap, cfg)
    preguntas = {id_: p for id_, p in PREGUNTAS.items() if _FUENTE[id_] in estado}
    if not preguntas:
        return [], [], None
    eventos.emitir(
        "apertura",
        "verifica",
        f"Consultando la segunda opinión de Jev sobre los metadatos de la apertura "
        f"(espera máxima de {cfg.jev.timeout_s:g} s; puede seguir sin Jev).",
        {"jev": "consultando", "timeout_s": cfg.jev.timeout_s},
    )
    try:
        resp = cliente.preguntar(estado, preguntas, cfg.jev.modelo)
    except Exception as e:
        error = como_error_jev(e)
        eventos.emitir("apertura", "verifica", f"Jev no pudo verificar la apertura: {error}", {"jev": "fallo"})
        return (
            [f"{FALLO_APERTURA} {error.explicacion}"],
            llamadas_de_consulta(NODO, estado, preguntas, cfg.jev.modelo, error),
            None,
        )
    eventos.emitir("apertura", "verifica", "Jev respondió sobre los metadatos de la apertura.", {"jev": "listo"})
    bitacora = llamadas_de_consulta(NODO, estado, preguntas, cfg.jev.modelo, resp)
    leidas, alertas, motivo = _leer_respuestas(resp, preguntas)
    if not leidas:
        bitacora[-1]["error"] = motivo[:MAX_CHARS_ERROR]
    umbral = cfg.jev.umbral_confianza

    coincide_sentido = None
    fallo, clausula = leidas.get("sentido_fallo"), leidas.get("sentido_clausula")
    if firme(fallo, umbral) and firme(clausula, umbral):
        coincide_sentido = fallo[0] == clausula[0]
        if not coincide_sentido:
            alertas.append(
                f"{lint.ALERTA}Jev lee el sentido del fallo de primera instancia como «{ETIQUETA_SENTIDO[fallo[0]]}» "
                f"({fallo[1]:.0%}) y la frase del borrador sobre esa decisión («{_una_linea(estado['clausula'])}») como "
                f"«{ETIQUETA_SENTIDO[clausula[0]]}» ({clausula[1]:.0%}); verifique esa frase."
            )

    coincide_rol = None
    rol = leidas.get("rol_impugnante")
    esperado = ap.metadatos.impugnante_rol or ing.metadatos.impugnante_rol
    if esperado and firme(rol, umbral):
        coincide_rol = rol[0] == esperado
        if not coincide_rol:
            alertas.append(
                f"{lint.ALERTA}Jev lee al impugnante como «{ETIQUETA_ROL[rol[0]]}» ({rol[1]:.0%}) y el borrador registra "
                f"«{ETIQUETA_ROL.get(esperado, esperado)}»; verifique quién impugna."
            )

    jev_metadatos = (
        {
            "modelo": resp.modelo,
            "umbral": umbral,
            "preguntas": {id_: {"choice": e, "confidence": c} for id_, (e, c) in leidas.items()},
            "coincide": {"sentido": coincide_sentido, "rol_impugnante": coincide_rol},
        }
        if leidas
        else None
    )
    return alertas, bitacora, jev_metadatos
