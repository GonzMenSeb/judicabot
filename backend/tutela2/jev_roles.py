from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import get_args

from . import eventos
from .clasificar import EVIDENCIA_SIN_ROL, EVIDENCIA_SIN_TEXTO, MAX_EVIDENCIA, inadmite, texto_cabecera
from .config import Config
from .cuentas import cuenta
from .jev import ErrorJev, JevClient, RespuestaJev, como_error_jev, llamadas_de_consulta
from .models import Doc, Rol

ROLES_JEV: tuple[Rol, ...] = tuple(r for r in get_args(Rol) if r not in ("producto_despacho", "otro")) + ("otro",)
ROLES_UNICOS: tuple[Rol, ...] = ("fallo_a_quo", "acta_reparto_2a")
EVIDENCIA_JEV = "El código no halló rasgos del documento; el rol lo propone Jev."

INSTRUCCIONES_ROL = (
    "¿Qué papel cumple este documento dentro de un expediente de acción de tutela? "
    "El estado trae 'Nombre del archivo:' y un fragmento inicial del documento. "
    "Elige el rol que mejor lo describe teniendo en cuenta ambos: cuando el contenido sea claro, "
    "prima sobre el nombre del archivo; cuando el fragmento sea parcial, ambiguo o tenga ruido de "
    "lectura, apóyate en 'Nombre del archivo:' para desambiguar o completar. Si ni por su contenido "
    "ni por el nombre del archivo encaja con claridad en un rol, elige 'otro'."
)

DESCRIPCIONES_ROL: dict[str, str] = {
    "acta_reparto_1a": "Acta individual de reparto de la tutela en primera instancia: formato de la Rama Judicial con radicación, clase de proceso y despacho al que se repartió.",
    "acta_reparto_2a": "Acta individual de reparto de la impugnación de una tutela, que asigna el expediente al juzgado que decidirá la segunda instancia.",
    "escrito_tutela": "Escrito con el que el accionante presenta la acción de tutela ante el juez: hechos, pretensiones y solicitud de amparo.",
    "subsanacion": "Escrito o correo del accionante que responde a un auto inadmisorio: corrige o completa la tutela (firma, identificación, hechos o pretensiones) dentro del plazo que el juzgado le dio; no es la tutela original ni una impugnación.",
    "auto_admisorio": "Auto del juzgado que admite la tutela, avoca su conocimiento y la pone en trámite; no el que la inadmite.",
    "auto_inadmisorio": "Auto del juzgado que inadmite la tutela y le da al accionante un plazo para subsanarla (corregirla o completarla) antes de decidir si la admite; no es el auto que la admite.",
    "auto_vinculacion": "Auto del juzgado que ordena vincular al trámite de la tutela a otras entidades o personas.",
    "contestacion": "Respuesta o informe que la accionada o una vinculada presenta al juzgado frente a la tutela: contestación o descargos.",
    "fallo_a_quo": "Sentencia de primera instancia de la tutela, con antecedentes, consideraciones y una parte RESUELVE en la que el juez decide.",
    "impugnacion": "Escrito o correo con que una parte impugna o apela el fallo de primera instancia de la tutela.",
    "auto_concede_impugnacion": "Auto breve del juzgado de primera instancia que concede la impugnación y remite el expediente al superior.",
    "notificacion": "Constancia o correo del juzgado que notifica o comunica una providencia a las partes.",
    "correo": "Mensaje de correo electrónico que no es una notificación, una impugnación ni una contestación.",
    "memorial": "Escrito breve de una parte dirigido al juzgado durante el trámite, titulado o nombrado memorial, que no es la tutela, la contestación ni la impugnación.",
    "indice": "Índice del expediente digital o electrónico: lista de los documentos que lo componen.",
    "anexo": "Documento aportado como prueba o soporte, como una cédula, un poder, una historia clínica o un certificado, que no es un escrito del proceso.",
    "otro": "Ninguno de los anteriores, o no se puede determinar ni por su contenido ni por el nombre del archivo.",
}


MAX_NOMBRES_ALERTA = 3
REPETIR_LECTURA = "Para repetir la consulta, use «Volver a leer el expediente»."
DESCARTES = {
    "sin_respuesta": "no respondió la pregunta sobre el rol",
    "fuera_de_catalogo": "propuso un rol que no existe en el catálogo",
    "sin_confianza": "no dio una confianza válida para el rol propuesto",
}


@dataclass
class OpinionRol:
    doc_id: str
    rol: Rol
    confianza: float
    probabilidades: dict[str, float]
    llamada: dict


@dataclass
class OpinionDescartada:
    doc: Doc
    causa: str


def pregunta_rol(invertir: bool = False) -> dict[str, dict]:
    roles = ROLES_JEV[::-1] if invertir else ROLES_JEV
    return {
        "rol": {
            "type": "choice",
            "instructions": INSTRUCCIONES_ROL,
            "criteria": {r: DESCRIPCIONES_ROL[r] for r in roles},
        }
    }


def estado_rol(doc: Doc, max_chars: int) -> str | None:
    cabecera = texto_cabecera(doc)[:max_chars]
    if not cabecera.strip():
        return None
    return f"Nombre del archivo: {doc.nombre}\n\n{cabecera}"


def _numero(valor: object) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def _probabilidad(valor: object) -> bool:
    return _numero(valor) and 0 <= valor <= 1


def _leer(doc: Doc, llamada: dict, resp: RespuestaJev) -> OpinionRol | OpinionDescartada:
    r = resp.respuestas.get("rol")
    if not isinstance(r, dict):
        return OpinionDescartada(doc, "sin_respuesta")
    etiqueta = r.get("choice")
    if not isinstance(etiqueta, str) or etiqueta not in ROLES_JEV:
        return OpinionDescartada(doc, "fuera_de_catalogo")
    confianza = r.get("confidence")
    if not _numero(confianza) or not 0 <= confianza <= 1:
        return OpinionDescartada(doc, "sin_confianza")
    crudas = r.get("probabilities")
    probabilidades = {str(k): float(v) for k, v in crudas.items() if _probabilidad(v)} if isinstance(crudas, dict) else {}
    return OpinionRol(
        doc_id=doc.doc_id,
        rol=etiqueta,
        confianza=float(confianza),
        probabilidades=probabilidades,
        llamada=llamada,
    )


def _documentos(n: int, total: int, nombres: list[str]) -> str:
    cuantos = f"{n} de {total} {'documento' if total == 1 else 'documentos'}"
    if n > MAX_NOMBRES_ALERTA:
        return cuantos
    return f"{cuantos} ({', '.join(nombres)})"


def _alertas_descartes(descartadas: list[OpinionDescartada], total: int) -> list[str]:
    alertas = []
    for causa, texto in DESCARTES.items():
        nombres = [d.doc.nombre for d in descartadas if d.causa == causa]
        if nombres:
            alertas.append(f"Jev {texto} en {_documentos(len(nombres), total, nombres)}; se ignora su opinión.")
    return alertas


def _alerta_fallo(errores: list[ErrorJev], sin_opinion: int, total: int) -> str:
    error = next((e for e in errores if e.causa == "omitida"), errores[0] if errores else None)
    cuantos = f"{sin_opinion} de {total} {'documento' if total == 1 else 'documentos'}"
    causa = f" {error.explicacion}" if error else ""
    return f"Jev no pudo dar su segunda opinión sobre {cuantos}.{causa} {REPETIR_LECTURA}"


def segunda_opinion(
    docs: list[Doc],
    cliente: JevClient,
    cfg: Config,
    invertir: bool = False,
    llamadas: list[dict] | None = None,
) -> tuple[list[OpinionRol], list[str]]:
    preguntas = pregunta_rol(invertir)
    pendientes = [(d, e) for d in docs if (e := estado_rol(d, cfg.jev.max_chars_cabecera)) is not None]
    if not pendientes:
        return [], []
    eventos.emitir(
        "ingesta",
        "verifica",
        f"Consultando la segunda opinión de Jev sobre {cuenta(len(pendientes), 'documento')} "
        f"(espera máxima de {cfg.jev.timeout_s:g} s por consulta; puede seguir sin Jev).",
        {"jev": "consultando", "documentos": len(pendientes), "timeout_s": cfg.jev.timeout_s},
    )
    detenido = threading.Event()

    def consultar(par: tuple[Doc, str]) -> tuple[OpinionRol | OpinionDescartada | ErrorJev | None, list[dict]]:
        doc, estado = par
        if detenido.is_set():
            return None, []
        try:
            resp = cliente.preguntar(estado, preguntas, cfg.jev.modelo)
        except Exception as e:
            detenido.set()
            error = como_error_jev(e)
            return error, llamadas_de_consulta("roles", estado, preguntas, cfg.jev.modelo, error)
        registradas = llamadas_de_consulta("roles", estado, preguntas, cfg.jev.modelo, resp)
        opinion = _leer(doc, registradas[-1], resp)
        if isinstance(opinion, OpinionDescartada):
            registradas[-1]["error"] = f"Jev {DESCARTES[opinion.causa]}; se ignoró su opinión."
        return opinion, registradas

    with ThreadPoolExecutor(max_workers=max(1, cfg.jev.concurrencia)) as pool:
        resultados = list(pool.map(consultar, pendientes))

    opiniones: list[OpinionRol] = []
    descartadas: list[OpinionDescartada] = []
    errores: list[ErrorJev] = []
    sin_opinion = 0
    for r, registradas in resultados:
        if llamadas is not None:
            llamadas.extend(registradas)
        if isinstance(r, OpinionRol):
            opiniones.append(r)
        elif isinstance(r, OpinionDescartada):
            descartadas.append(r)
        else:
            sin_opinion += 1
            if r is not None:
                errores.append(r)
    alertas = _alertas_descartes(descartadas, len(pendientes))
    if sin_opinion:
        alertas.append(_alerta_fallo(errores, sin_opinion, len(pendientes)))
    return opiniones, alertas


def rellenable(doc: Doc, opinion: OpinionRol, docs: list[Doc]) -> bool:
    return (
        doc.rol == "otro"
        and doc.evidencia in (EVIDENCIA_SIN_TEXTO, EVIDENCIA_SIN_ROL)
        and doc.rol_origen == "contenido"
        and opinion.rol != "otro"
        and not (opinion.rol in ROLES_UNICOS and any(d is not doc and d.rol == opinion.rol for d in docs))
    )


def aplicar(docs: list[Doc], opiniones: list[OpinionRol], cfg: Config, *, ajenos: dict[str, str] | None = None) -> None:
    """Guarda cada opinión en su documento y, en modo relleno, asigna el rol a los que el código dejó sin rasgos.

    La discrepancia entre la opinión y el rol vigente no se registra aquí: la deriva la ingesta cada vez que revisa el
    caso (`ingest.alertas_jev`), para que deje de mostrarse cuando el usuario fija un rol o acepta la sugerencia."""
    if cfg.jev.modo == "apagado":
        return
    ajenos = ajenos or {}
    por_id = {d.doc_id: d for d in docs}
    for op in opiniones:
        doc = por_id.get(op.doc_id)
        if doc is None:
            continue
        doc.jev_rol = op.rol
        doc.jev_confianza = op.confianza
        doc.jev_umbral = cfg.jev.umbral_confianza
        doc.jev_probabilidades = dict(op.probabilidades)
        if op.confianza < cfg.jev.umbral_confianza:
            continue
        if cfg.jev.modo == "relleno" and rellenable(doc, op, docs):
            motivo = ajenos.get(doc.doc_id)
            if motivo is None and op.rol == "auto_admisorio" and inadmite(doc):
                motivo = "su texto inadmite la tutela; un auto inadmisorio no es el que la admite"
            if motivo is None:
                doc.rol, doc.rol_origen = op.rol, "jev"
                doc.evidencia = EVIDENCIA_JEV
                continue
            doc.evidencia = f"{doc.evidencia} No se rellena: {motivo}"[:MAX_EVIDENCIA]
