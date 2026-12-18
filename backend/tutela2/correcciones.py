from __future__ import annotations

import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from langgraph.types import Overwrite
from pydantic import ValidationError

from tutela2 import ediciones, fallos, registro_apoderados, salidas
from tutela2.models import Decision, Estado, Identificacion

ACCIONES = frozenset({"rehacer_apertura", "rehacer_consideraciones"})
_PASOS = {
    "rehacer_apertura": {"apertura", "validar_apertura", "apoderados", "consideraciones", "verificar_consideraciones"},
    "rehacer_consideraciones": {"consideraciones", "verificar_consideraciones"},
}
_BORRADOR = (
    "apertura", "metadatos", "consideraciones", "citas", "alertas", "errores", "intentos",
    "jev_metadatos", "apoderados", "ediciones_humanas",
)


class NoDescartable(ValueError):
    pass


def leer_archivo(caso_dir: Path) -> bytes | None:
    try:
        return (caso_dir / "decision.json").read_bytes()
    except FileNotFoundError:
        return None


def huella(ruta: Path) -> str | None:
    try:
        return hashlib.sha256(ruta.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def punto(snap: Any) -> str:
    return snap.config["configurable"].get("checkpoint_id", "")


def en_restauracion(snap: Any) -> bool:
    return not snap.interrupts and snap.next in (("restaurar_decision",), ("decision",)) and bool(
        snap.values.get("restauracion_correccion")
    )


def plan(grafo: Any, snap: Any, caso_dir: Path) -> dict:
    decisiones = snap.values.get("decisiones") or []
    fallida = decisiones[-1] if decisiones else {}
    pasos = _PASOS.get(fallida.get("accion"), set())
    if snap.interrupts or len(snap.next) != 1 or snap.next[0] not in pasos:
        raise NoDescartable("No hay una corrección fallida que se pueda descartar.")

    anterior = snap
    while anterior.parent_config:
        anterior = grafo.get_state(anterior.parent_config)
        if anterior.next == ("decision",) and anterior.interrupts:
            break
    else:
        raise NoDescartable("No se encontró el punto de decisión anterior a la corrección.")

    previo = grafo.checkpointer.get_tuple(anterior.config).checkpoint["channel_values"]
    aceptadas = previo.get("decisiones") or []
    if decisiones[:-1] != aceptadas or not previo.get("apertura") or not previo.get("consideraciones"):
        raise NoDescartable("El historial no permite verificar cuál era el borrador anterior.")

    if fallida["accion"] == "rehacer_apertura":
        try:
            espejo = registro_apoderados.leer(caso_dir).identificacion
        except registro_apoderados.RegistroInvalido as exc:
            raise NoDescartable(str(exc)) from exc
        ident = previo.get("apoderados")
        if snap.values.get("apoderados") != ident or (espejo is not None and (not ident or espejo != Identificacion.model_validate(ident))):
            raise NoDescartable("La corrección cambió la identificación de apoderados. Reanude la corrección para conservar sus revisiones y ajustes.")

    guardado = snap.values.get("decision_previa_correccion")
    huella_previo = guardado["previo_sha256"] if guardado else fallida.get("previo_sha256")
    if not huella_previo or huella(salidas.trabajo(caso_dir) / "previo.docx") != huella_previo:
        raise NoDescartable("El archivo del borrador anterior falta o cambió después de pedir la corrección.")
    if guardado and guardado["ediciones_sha256"] != huella(caso_dir / ediciones.ARCHIVO):
        raise NoDescartable("El archivo de ediciones cambió después de pedir la corrección.")
    capa = ediciones.leer(caso_dir)
    sincronizada, eventos = ediciones.sincronizar(previo, capa)
    if capa != sincronizada or eventos or capa["conflictos"]:
        raise NoDescartable("No se puede volver al borrador sin reconciliar las ediciones guardadas.")

    espejo_actual = leer_archivo(caso_dir)
    if guardado is None:
        if aceptadas:
            raise NoDescartable("Esta corrección no guardó una copia del archivo de la decisión anterior.")
        try:
            decision = Decision.model_validate_json(espejo_actual or b"")
        except ValidationError as exc:
            raise NoDescartable("El archivo de la corrección ya no coincide con el historial.") from exc
        if decision.model_dump(mode="json", exclude={"previo_sha256"}) != {
            k: v for k, v in fallida.items() if k not in {"previo_sha256", "fecha"}
        }:
            raise NoDescartable("El archivo de la corrección ya no coincide con el historial.")
        guardado = {"anterior": None, "enviada": espejo_actual}
    if guardado["enviada"] != espejo_actual:
        raise NoDescartable("El archivo de la corrección cambió después de pedirla.")

    return {
        **{campo: previo.get(campo, [] if campo == "ediciones_humanas" else None) for campo in _BORRADOR},
        "decisiones": Overwrite(aceptadas),
        "decision_previa_correccion": None,
        "restauracion_correccion": {
            "anterior": guardado["anterior"], "enviada": guardado["enviada"], "checkpoint_fallido": punto(snap),
        },
        "fallos_anteriores_al_descarte": len(fallos.leer(caso_dir)),
    }


def restaurar_archivo(state: Estado) -> dict:
    restauracion = state["restauracion_correccion"]
    caso_dir = Path(state["caso_dir"])
    destino = caso_dir / "decision.json"
    actual = leer_archivo(caso_dir)
    anterior = restauracion["anterior"]
    if actual == anterior:
        return {}
    if actual != restauracion["enviada"]:
        raise NoDescartable("El archivo de la corrección cambió durante la restauración; no se sobrescribió.")
    if anterior is None:
        destino.unlink()
    else:
        with NamedTemporaryFile(dir=caso_dir, delete=False) as temporal:
            ruta = Path(temporal.name)
            try:
                temporal.write(anterior)
                temporal.close()
                ruta.replace(destino)
            finally:
                ruta.unlink(missing_ok=True)
    return {}
