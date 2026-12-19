from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from tutela2 import almacenamiento, validacion
from tutela2 import config as cfgmod
from tutela2.config import Config, Despacho

log = logging.getLogger("tutela2.formato_global")

ARCHIVO = ".formato.json"

MAX_TEXTO = 500
MAX_LINEAS = 20
MAX_LINEA = 200


class CampoFormato(BaseModel):
    clave: str
    etiqueta: str
    ayuda: str
    tipo: Literal["texto", "texto_largo", "lista"]
    grupo: str
    documentos: list[str]
    obligatorio: bool = False
    max_caracteres: int = MAX_TEXTO
    max_lineas: int | None = None


class DocumentoFormato(BaseModel):
    id: str
    nombre: str


DOCUMENTOS: tuple[DocumentoFormato, ...] = (
    DocumentoFormato(id="fallo", nombre="Fallo de segunda instancia"),
    DocumentoFormato(id="auto", nombre="Auto que asume conocimiento"),
    DocumentoFormato(id="oficio", nombre="Oficio a la Corte Constitucional"),
    DocumentoFormato(id="correos", nombre="Borradores de correo"),
    DocumentoFormato(id="formato", nombre="Formato de calidad"),
    DocumentoFormato(id="informe", nombre="Informe de verificación"),
    DocumentoFormato(id="declaracion_ia", nombre="Declaración de uso de inteligencia artificial"),
    DocumentoFormato(id="requerimiento", nombre="Requerimiento de documentos faltantes"),
)


def _campo(clave: str, etiqueta: str, ayuda: str, tipo: str, grupo: str, *documentos: str, obligatorio: bool = False) -> CampoFormato:
    lista = tipo == "lista"
    return CampoFormato(
        clave=clave,
        etiqueta=etiqueta,
        ayuda=ayuda,
        tipo=tipo,
        grupo=grupo,
        documentos=list(documentos),
        obligatorio=obligatorio,
        max_caracteres=MAX_LINEA if lista else MAX_TEXTO,
        max_lineas=MAX_LINEAS if lista else None,
    )


CATALOGO: tuple[CampoFormato, ...] = (
    _campo(
        "nombre",
        "Nombre del despacho (encabezado del fallo)",
        "Título que encabeza el fallo, el informe de verificación y la declaración de uso de IA, con la ciudad si así "
        "se firma. En el fallo con la plantilla B sale siempre en mayúsculas.",
        "texto_largo", "Despacho", "fallo", "informe", "declaracion_ia",
        obligatorio=True,
    ),
    _campo(
        "nombre_corto",
        "Nombre del despacho sin la ciudad",
        "Título del auto que asume conocimiento y del oficio a la Corte Constitucional. Escríbalo sin la ciudad: "
        "esta se toma del campo «Ciudad» y se imprime en la línea de la fecha.",
        "texto_largo", "Despacho", "auto", "oficio",
        obligatorio=True,
    ),
    _campo(
        "nombre_cuerpo",
        "Nombre del despacho dentro del texto",
        "Aparece en la frase «En mérito de lo expuesto, el …» de la parte resolutiva del fallo, en la firma del "
        "requerimiento de documentos y como autor de los archivos de Word del fallo, el borrador y los documentos "
        "internos (informe, declaración de uso de IA y requerimiento).",
        "texto_largo", "Despacho", "fallo", "requerimiento",
        obligatorio=True,
    ),
    _campo(
        "ciudad",
        "Ciudad",
        "Va antes de la fecha en el fallo, en el auto, en el oficio, en la declaración de uso de IA y en el "
        "requerimiento (por ejemplo, «Medellín, tres (03) de noviembre de dos mil veintiséis (2026)»). En el formato "
        "de calidad las casillas «Distrito» y «Municipio» dicen siempre «MEDELLÍN», y al nombre del juzgado de "
        "primera instancia se le quita siempre el sufijo « DE MEDELLÍN»: ese texto del documento es fijo y no cambia "
        "con este campo.",
        "texto", "Despacho", "fallo", "auto", "oficio", "declaracion_ia", "requerimiento",
        obligatorio=True,
    ),
    _campo(
        "juez",
        "Nombre del juez",
        "Firma del fallo, del auto y de la declaración de uso de IA. También se usa como evaluador en el formato de "
        "calidad y en el correo de remisión de compulsa de copias.",
        "texto", "Firmas", "fallo", "auto", "correos", "formato", "declaracion_ia",
        obligatorio=True,
    ),
    _campo(
        "cargo_juez",
        "Cargo del juez",
        "Se imprime debajo del nombre del juez en el fallo y en el auto.",
        "texto", "Firmas", "fallo", "auto",
        obligatorio=True,
    ),
    _campo(
        "escribiente",
        "Nombre del escribiente",
        "Firma la constancia del auto y cierra los borradores de correo.",
        "texto", "Firmas", "auto", "correos",
        obligatorio=True,
    ),
    _campo(
        "cargo_escribiente",
        "Cargo del escribiente",
        "Se imprime debajo del nombre del escribiente en el auto y en los borradores de correo.",
        "texto", "Firmas", "auto", "correos",
        obligatorio=True,
    ),
    _campo(
        "firmante_oficio",
        "Nombre de quien firma el oficio",
        "Firma del oficio con el que se remite el expediente a la Corte Constitucional.",
        "texto", "Firmas", "oficio",
        obligatorio=True,
    ),
    _campo(
        "cargo_firmante_oficio",
        "Cargo de quien firma el oficio",
        "Se imprime debajo del nombre de quien firma el oficio.",
        "texto", "Firmas", "oficio",
        obligatorio=True,
    ),
    _campo(
        "cargo_evaluador",
        "Cargo del evaluador",
        "Cargo que se escribe junto al nombre del juez en el formato de calidad.",
        "texto", "Firmas", "formato",
        obligatorio=True,
    ),
    _campo(
        "correo",
        "Correo electrónico del despacho",
        "Va en la firma de los borradores de correo y bajo el nombre del despacho en el requerimiento de documentos. "
        "En el borrador de la remisión de compulsa de copias, la dirección de destino (la oficina de reparto, "
        "ofjudmed@cendoj.ramajudicial.gov.co) es texto fijo del documento y no cambia con este campo.",
        "texto", "Contacto", "correos", "requerimiento",
    ),
    _campo(
        "telefono_correo",
        "Teléfono en la firma de los correos",
        "Va al final de la firma de los borradores de correo.",
        "texto", "Contacto", "correos",
    ),
    _campo(
        "firma_correo",
        "Líneas del juzgado en la firma de los correos",
        "Una línea por renglón. Van entre el cargo del escribiente y el correo del despacho.",
        "lista", "Contacto", "correos",
    ),
    _campo(
        "cierre_fallo",
        "Fórmula de cierre del fallo",
        "Línea centrada que va antes de la firma del juez (por ejemplo, «NOTIFÍQUESE Y CÚMPLASE»).",
        "texto", "Cierres y pies de página", "fallo",
        obligatorio=True,
    ),
    _campo(
        "cierre_auto",
        "Fórmula de cierre del auto",
        "Línea centrada que va antes de la firma del juez en el auto.",
        "texto", "Cierres y pies de página", "auto",
        obligatorio=True,
    ),
    _campo(
        "pie",
        "Pie de página del fallo (plantilla A)",
        "Una sola línea al pie de cada página del fallo con la plantilla A; la plantilla B usa las líneas de «Pie de "
        "página del fallo (plantilla B)». También es el pie de los documentos internos (informe de verificación, "
        "declaración de uso de IA y requerimiento).",
        "texto_largo", "Cierres y pies de página", "fallo", "informe", "declaracion_ia", "requerimiento",
    ),
    _campo(
        "pie_fallo",
        "Pie de página del fallo (plantilla B)",
        "Una línea por renglón. Solo se usa con la plantilla B.",
        "lista", "Cierres y pies de página", "fallo",
    ),
    _campo(
        "pie_auto",
        "Pie de página del auto",
        "Una línea por renglón al pie del auto que asume conocimiento.",
        "lista", "Cierres y pies de página", "auto",
    ),
)


OBLIGATORIOS: frozenset[str] = frozenset(c.clave for c in CATALOGO if c.obligatorio)


MENSAJE_OBLIGATORIO = "no puede quedar vacío: sin este dato, los documentos donde aparece saldrían con un hueco."


def archivo_formato() -> Path:
    from tutela2.server import casos_dir

    return casos_dir() / ARCHIVO


def _leer_archivo(ruta: Path) -> tuple[tuple[Despacho, str] | None, str | None]:
    """``(formato, None)`` si el archivo se lee, o ``(None, motivo)`` con el porqué, en español, si existe y no se puede usar."""
    datos, motivo = validacion.leer_json_objeto(ruta)
    if datos is None:
        return None, motivo
    try:
        despacho = Despacho.model_validate(datos["valores"])
    except KeyError:
        return None, "le falta el campo «valores»"
    except ValidationError as e:
        return None, f"los datos del despacho no son válidos ({validacion.motivos(e)})"
    plantilla = datos.get("plantilla_gen")
    if plantilla not in ("A", "B"):
        return None, "el campo «plantilla_gen» debe ser A o B"
    return (despacho, plantilla), None


def leer_formato() -> tuple[Despacho, str] | None:
    ruta = archivo_formato()
    if not ruta.is_file():
        return None
    formato, motivo = _leer_archivo(ruta)
    if motivo is not None:
        log.warning("%s no se pudo leer (%s); se ignora.", ruta, motivo)
    return formato


AVISO_ILEGIBLE = (
    "El archivo del formato guardado (" + ARCHIVO + ") no se pudo leer: {motivo}. Mientras no se corrija, la aplicación usa los datos "
    "que trae de fábrica y no los que usted guardó, y los casos nuevos saldrán con ellos. Si guarda ahora, el archivo dañado se "
    "conserva como copia junto a él (con la extensión .bak) y se reemplaza por lo que ve en pantalla."
)
AVISO_COPIA = (
    "Se guardó el formato. El archivo anterior no se podía leer: se conservó una copia como «{copia}» en la carpeta de casos del servidor."
)


def aviso_archivo() -> str | None:
    """Qué decirle a quien abre el formato si el archivo guardado existe y no se pudo leer; ``None`` si no hay nada que avisar."""
    ruta = archivo_formato()
    if not ruta.is_file():
        return None
    _, motivo = _leer_archivo(ruta)
    return None if motivo is None else AVISO_ILEGIBLE.format(motivo=motivo)


def vigente() -> tuple[Despacho, str]:
    return leer_formato() or (Despacho(), Config().plantilla_gen)


MENSAJE_CAMBIADO = (
    "El formato cambió desde que abrió esta pantalla: otra pestaña u otra persona lo guardó. "
    "Sus cambios no se guardaron para no reemplazar los de esa persona."
)


class FormatoCambiado(Exception):
    """Quien guarda partió de una versión del formato que ya no es la vigente; el mensaje ya está en español."""


def version_de(despacho: Despacho, plantilla_gen: str) -> str:
    """Identifica el contenido del formato: dos lecturas con los mismos valores tienen la misma versión."""
    canonico = json.dumps({"valores": despacho.model_dump(), "plantilla_gen": plantilla_gen}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


_CANDADO = threading.Lock()


def guardar_formato(despacho: Despacho, plantilla_gen: str, version_base: str | None = None) -> Path | None:
    """Escribe el formato. Con ``version_base`` solo si sigue siendo la versión vigente: si no, ``FormatoCambiado``.

    Si el archivo que se reemplaza existe y no se podía leer, antes se guarda una copia y se devuelve su ruta: un archivo
    editado a mano que quedó mal no se pierde sin avisar."""
    ruta = archivo_formato()
    contenido = json.dumps(
        {"valores": despacho.model_dump(), "plantilla_gen": plantilla_gen}, ensure_ascii=False, indent=2
    )
    with _CANDADO:
        if version_base is not None and version_base != version_de(*vigente()):
            raise FormatoCambiado(MENSAJE_CAMBIADO)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        copia = almacenamiento.copia_de_respaldo(ruta) if ruta.is_file() and _leer_archivo(ruta)[1] is not None else None
        fd, temporal = tempfile.mkstemp(dir=ruta.parent, prefix=".formato-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(contenido)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporal, ruta)
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise
        return copia


def copiar_a_caso(caso_dir: Path) -> None:
    formato = leer_formato()
    if formato is None:
        return
    escribir_en_caso(caso_dir, *formato)


def aplicar_vigente_a_caso(caso_dir: Path) -> tuple[Despacho, str]:
    """Escribe en el caso el formato vigente aunque aún no se haya guardado ninguno (entonces, el que trae el código)."""
    formato = vigente()
    escribir_en_caso(caso_dir, *formato)
    return formato


def escribir_en_caso(caso_dir: Path, despacho: Despacho, plantilla: str) -> None:
    cfg = cfgmod.cargar(caso_dir, entorno=False)
    cfg.despacho = despacho
    cfg.plantilla_gen = plantilla
    cfgmod.guardar(caso_dir, cfg)
