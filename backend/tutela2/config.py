from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError, ValidationInfo, field_validator, model_validator

from tutela2 import almacenamiento, validacion
from tutela2.models import limpiar_control

log = logging.getLogger("tutela2")

ARCHIVO = "config.json"
NODOS_LLM = ("apertura", "apoderados", "consideraciones", "caso_concreto")
MODELOS = ("claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5")
MODELOS_GEMINI = ("gemini-4-argon", "gemini-4-carbon", "gemini-4-hydrogen")
CATALOGO = {"anthropic": MODELOS, "gemini": MODELOS_GEMINI}
MODELO_GEMINI = "gemini-4-argon"
ESFUERZOS = ("low", "medium", "high", "xhigh", "max")
NIVELES_GEMINI = ("low", "medium", "high", "xhigh")
RAZONAMIENTOS_GEMINI = {
    "gemini-4-argon": ("low", "medium", "high"),
    "gemini-4-carbon": ("low", "medium", "high"),
    "gemini-4-hydrogen": ("low", "medium", "high", "xhigh"),
}
RAZONAMIENTO_GEMINI = "high"
RESPALDO_CLIENTE = {"claude-haiku-5-5": "claude-sonnet-5-5"}
TOKENS_MIN = 4000
TOKENS_MAX = 64000
VARIABLE_MODELOS_PERMITIDOS = "TUTELA2_MODELOS_PERMITIDOS"
VARIABLE_CACHE = "TUTELA2_CACHE_DIR"
VARIABLE_CONSULTA_VIGENCIA = "TUTELA2_CONSULTA_VIGENCIA"
MODOS_CONSULTA_REALES = ("extension", "directa", "apagada")
"""Modos de consulta de la vigencia que se pueden fijar con TUTELA2_CONSULTA_VIGENCIA; ``fake`` solo
llega con el proveedor falso, para que un certificado ficticio nunca deje en verde a un abogado real."""


def _modelos_pedidos() -> set[str]:
    return {m.strip() for m in os.environ.get(VARIABLE_MODELOS_PERMITIDOS, "").split(",") if m.strip()}


def modelos_permitidos(proveedor: str = "anthropic") -> tuple[str, ...]:
    """TUTELA2_MODELOS_PERMITIDOS (ids separados por comas) restringe los modelos del catálogo del proveedor; apagada, rigen todos."""
    catalogo = CATALOGO[proveedor]
    pedidos = _modelos_pedidos()
    return tuple(m for m in catalogo if m in pedidos) if pedidos else catalogo


def modelo_permitido(modelo: str, proveedor: str | None = None) -> bool:
    proveedores = [proveedor] if proveedor in CATALOGO else list(CATALOGO)
    return not _modelos_pedidos() or any(modelo in modelos_permitidos(p) for p in proveedores)


def niveles_admitidos(proveedor: str, modelo: str) -> tuple[str, ...] | None:
    if proveedor == "gemini":
        return RAZONAMIENTOS_GEMINI.get(modelo, NIVELES_GEMINI)
    return ESFUERZOS if proveedor == "anthropic" else None


NombreModelo = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class LLMConfig(BaseModel):
    proveedor: Literal["anthropic", "gemini", "fake"] = "anthropic"
    modelo: NombreModelo = "claude-sonnet-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    max_tokens: int = Field(64000, gt=0)
    timeout_s: float = Field(1200.0, gt=0, allow_inf_nan=False)
    max_retries: int = Field(1, ge=0)
    fallbacks_default: bool = True
    modelo_por_nodo: dict[str, str] = {}
    effort_por_nodo: dict[str, str] = {}

    @field_validator("modelo_por_nodo", "effort_por_nodo")
    @classmethod
    def _nodos_conocidos(cls, valor: dict[str, str]) -> dict[str, str]:
        desconocidos = [n for n in valor if n not in NODOS_LLM]
        if desconocidos:
            *cabeza, cola = NODOS_LLM
            raise ValueError(f"el nodo «{desconocidos[0]}» no existe; use {', '.join(cabeza)} o {cola}.")
        return valor


class JevConfig(BaseModel):
    modo: Literal["apagado", "sombra", "relleno"] = "apagado"
    modelo: NombreModelo = "jev-latest"
    umbral_confianza: float = Field(0.9, ge=0, le=1)
    timeout_s: float = Field(60.0, gt=0, allow_inf_nan=False)
    max_chars_cabecera: int = Field(1500, ge=0)
    max_chars_sentido: int = Field(2500, ge=0)
    concurrencia: int = Field(6, ge=0)


class ApoderadosConfig(BaseModel):
    """Identificación de los abogados del expediente y consulta de la vigencia de su tarjeta profesional.

    ``consulta`` es apagada por defecto: la consulta automática en la Rama Judicial (que envía el
    número de cédula del abogado) solo se enciende cuando la URNA y el área jurídica lo aprueben por
    escrito, con ``"consulta": "extension"`` (o ``"directa"``, solo en servidores en Colombia) en el
    config.json del caso o con TUTELA2_CONSULTA_VIGENCIA para toda la instalación. Apagada, nada se
    pone en cola ni sale hacia la Rama Judicial y el borrador ofrece subir el certificado a mano."""

    activo: bool = True
    consulta: Literal["extension", "directa", "fake", "apagada"] = "apagada"
    max_chars: int = Field(150_000, gt=0)


class Despacho(BaseModel):
    nombre: str = "JUZGADO TERCERO PENAL DEL CIRCUITO CON FUNCIÓN DE CONOCIMIENTO DE MEDELLÍN"
    nombre_corto: str = "JUZGADO TERCERO PENAL DEL CIRCUITO CON FUNCIÓN DE CONOCIMIENTO"
    nombre_cuerpo: str = "Juzgado Tercero Penal del Circuito con Función de Conocimiento de Medellín"
    ciudad: str = "Medellín"
    juez: str = "SANTIAGO ALEJANDRO CADAVID DUQUE"
    cargo_juez: str = "JUEZ"
    escribiente: str = "John Mendoza"
    cargo_escribiente: str = "Escribiente"
    firmante_oficio: str = "JOHN MANUEL MENDOZA"
    cargo_firmante_oficio: str = "Escribiente"
    cargo_evaluador: str = "Juez 3° Penal del Circuito de Conocimiento"
    pie: str = "Juzgado Tercero Penal del Circuito con Funciones de Conocimiento Medellín"
    correo: str = "pcto03med@cendoj.ramajudicial.gov.co"
    telefono_correo: str = "Tel: 6042328525 Ext. 2903"
    cierre_fallo: str = "NOTIFÍQUESE Y CÚMPLASE"
    cierre_auto: str = "NOTIFÍQUESE Y CÚMPLASE"
    pie_fallo: list[str] = [
        "Juzgado Tercero Penal del Circuito con Funciones de Conocimiento Medellín",
        "Palacio de Justicia Carrera 52 número 42 – 73. Piso 19",
        "Correo electrónico: pcto03med@cendoj.ramajudicial.gov.co",
    ]
    pie_auto: list[str] = [
        "Juzgado Tercero Penal del Circuito con Función de Conocimiento, Edificio José Félix de Restrepo Carrera 52 # 42 – 73, Medellín, Antioquia",
        "Correo Electrónico pcto03med@cendoj.ramajudicial.gov.co, Teléfono 2328525 Ext. 92903",
    ]
    firma_correo: list[str] = [
        "Juzgado 3 Penal del Circuito con Funciones",
        "de Conocimiento de Medellín",
    ]

    @field_validator("*", mode="before")
    @classmethod
    def _sin_control(cls, v: Any) -> Any:
        return limpiar_control(v)

    @model_validator(mode="before")
    @classmethod
    def _nombre_corto_heredado(cls, datos: Any) -> Any:
        if isinstance(datos, dict) and "nombre_corto" not in datos and isinstance(datos.get("nombre"), str):
            return {**datos, "nombre_corto": limpiar_control(datos["nombre"]).replace(" DE MEDELLÍN", "")}
        return datos


RANGO_PALABRAS = {
    "antecedentes": [510, 1140],
    "sentencia_impugnada": [165, 560],
    "impugnacion": [155, 830],
    "consideraciones": [600, 2050],
    "caso_concreto": [930, 3280],
}


class Config(BaseModel):
    plantilla_gen: Literal["A", "B"] = "B"
    despacho: Despacho = Despacho()
    llm: LLMConfig = LLMConfig()
    jev: JevConfig = JevConfig()
    apoderados: ApoderadosConfig = ApoderadosConfig()
    max_intentos: int = Field(3, ge=1)
    ocr: bool = True
    verificar_relatoria: bool = True
    cobertura_ok: float = Field(0.8, ge=0, le=1, allow_inf_nan=False)
    cobertura_alerta: float = Field(0.5, ge=0, le=1, allow_inf_nan=False, validate_default=True)
    min_citas_ok: int = Field(2, ge=0)
    min_palabras_cita: int = Field(25, ge=0)
    ngram: int = Field(6, ge=1)
    exigir_mp: bool = True
    max_bloques_tematicos: int = Field(3, ge=1)
    permitir_listas_caso: bool = False
    jaccard_duplicados: float = Field(0.5, ge=0, le=1, allow_inf_nan=False)
    rango_palabras: dict[str, list[int]] = Field(default_factory=lambda: {k: list(v) for k, v in RANGO_PALABRAS.items()})
    max_chars_documento: int = Field(120000, ge=0)
    max_chars_documentos_caso: int = Field(300000, ge=0)
    dataset_csv_url: str = "https://www.datos.gov.co/resource/v2k4-2t8s.csv?$limit=50000"
    cache_dir: str = "~/.cache/tutela2"
    prompts_override: dict[str, str] = {}

    @field_validator("cobertura_alerta")
    @classmethod
    def _alerta_no_supera_ok(cls, valor: float, info: ValidationInfo) -> float:
        ok = info.data.get("cobertura_ok")
        if ok is not None and valor > ok:
            raise ValueError(f"no puede superar cobertura_ok ({ok}).")
        return valor

    @field_validator("rango_palabras")
    @classmethod
    def _rango_completo(cls, valor: dict[str, list[int]]) -> dict[str, list[int]]:
        secciones = list(RANGO_PALABRAS)
        *cabeza, cola = secciones
        for nombre, rango in valor.items():
            if nombre not in RANGO_PALABRAS:
                raise ValueError(f"la sección «{nombre}» no existe; use {', '.join(cabeza)} o {cola}.")
            if len(rango) != 2 or not 0 <= rango[0] <= rango[1] or rango[1] < 1:
                raise ValueError(f"«{nombre}» debe ser [mínimo, máximo]: dos enteros con 0 ≤ mínimo ≤ máximo; recibió {rango}.")
        return {**{k: list(v) for k, v in RANGO_PALABRAS.items()}, **valor}

    def modelo_para(self, nodo: str) -> str:
        modelo = self.llm.modelo_por_nodo.get(nodo)
        catalogo = CATALOGO.get(self.llm.proveedor)
        return modelo if modelo and (catalogo is None or modelo in catalogo) else self.llm.modelo

    def effort_para(self, nodo: str) -> str:
        admitidos = niveles_admitidos(self.llm.proveedor, self.modelo_para(nodo))
        for effort in (self.llm.effort_por_nodo.get(nodo), self.llm.effort):
            if effort and (admitidos is None or effort in admitidos):
                return effort
        return RAZONAMIENTO_GEMINI if RAZONAMIENTO_GEMINI in admitidos else admitidos[-1]

    def cache_dir_path(self) -> Path:
        """TUTELA2_CACHE_DIR, si está definida y no vacía, manda sobre cache_dir (los config.json de caso ya guardan el valor por defecto).

        No crea la carpeta: sirve para leer de la caché sin exigir que se pueda escribir en ella."""
        return Path(os.environ.get(VARIABLE_CACHE, "").strip() or self.cache_dir).expanduser()

    def cache_path(self) -> Path:
        """``cache_dir_path`` ya creada; si no se puede crear, ``ErrorAlmacenamiento`` con el motivo y la variable a revisar."""
        p = self.cache_dir_path()
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            origen = VARIABLE_CACHE if os.environ.get(VARIABLE_CACHE, "").strip() else "cache_dir"
            motivo = almacenamiento.describir(e, p) or f"No se pudo crear la carpeta de caché {p} ({e.strerror or e})."
            raise almacenamiento.ErrorAlmacenamiento(f"{motivo} Revise {origen}.") from e
        return p


_avisadas: set[str] = set()


def _avisar_consulta_invalida(valor: str) -> None:
    """Avisa una vez por valor (``cargar`` corre en cada petición) de que TUTELA2_CONSULTA_VIGENCIA no se entiende."""
    if valor in _avisadas:
        return
    _avisadas.add(valor)
    log.warning(
        "%s no tiene un modo válido (%s): la consulta automática de la vigencia queda apagada",
        VARIABLE_CONSULTA_VIGENCIA,
        ", ".join(MODOS_CONSULTA_REALES),
    )


class ConfigInvalida(ValueError):
    """El config.json de un caso no se puede usar; el mensaje ya está en español y dice qué archivo y qué corregir."""


def _leer_archivo(f: Path) -> Config:
    caso = f.parent.name
    corregir = "Pida al administrador que lo corrija o lo restaure desde una copia y vuelva a intentar."
    try:
        texto = f.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as e:
        raise ConfigInvalida(
            f"El config.json del caso «{caso}» no se puede leer: no está guardado en UTF-8 (parece ANSI o Latin-1). "
            "Pida al administrador que lo guarde de nuevo como UTF-8 y vuelva a intentar."
        ) from e
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as e:
        donde = "está vacío" if not texto.strip() else f"no es un JSON válido (línea {e.lineno}, columna {e.colno})"
        raise ConfigInvalida(f"El config.json del caso «{caso}» no se puede leer: {donde}. {corregir}") from e
    if not isinstance(datos, dict):
        raise ConfigInvalida(f"El config.json del caso «{caso}» no se puede leer: debe contener un objeto JSON entre llaves. {corregir}")
    try:
        return Config.model_validate(datos)
    except ValidationError as e:
        raise ConfigInvalida(f"El config.json del caso «{caso}» no es válido: {validacion.motivos(e)} {corregir}") from e


def cargar(caso_dir: str | Path, entorno: bool = True) -> Config:
    """La configuración del caso; con ``entorno``, con las preferencias y variables de entorno encima.

    La consulta de la vigencia: TUTELA2_CONSULTA_VIGENCIA (``extension``, ``directa`` o ``apagada``)
    manda sobre el config.json del caso, que guarda el valor por defecto de cuando se escribió; con
    cualquier otro valor no vacío queda apagada (y se avisa en el registro). El proveedor falso la deja
    en ``fake``, y ``fake`` sin el proveedor falso queda apagada."""
    f = Path(caso_dir) / ARCHIVO
    cfg = _leer_archivo(f) if f.exists() else Config()
    if entorno:
        from tutela2 import preferencias

        from tutela2 import proveedores

        preferencias.superponer(cfg, proveedores.con_proveedor_propio(preferencias.desde_entorno()))
        if modelo_jev := proveedores.modelo_jev():
            cfg.jev.modelo = modelo_jev
        modo = os.environ.get(VARIABLE_CONSULTA_VIGENCIA, "").strip().lower()
        if modo in MODOS_CONSULTA_REALES:
            cfg.apoderados.consulta = modo
        elif modo:
            # Un valor que no se entiende («off», «no», «fake»…) apaga la consulta: quien lo puso quería
            # cambiarla y, ante la duda, nada sale hacia la Rama Judicial.
            _avisar_consulta_invalida(modo)
            cfg.apoderados.consulta = "apagada"
        if os.environ.get("TUTELA2_PROVEEDOR", "").strip() == "fake":
            cfg.llm.proveedor = "fake"
            cfg.verificar_relatoria = False
            cfg.apoderados.consulta = "fake"
        elif cfg.apoderados.consulta == "fake" and cfg.llm.proveedor != "fake":
            cfg.apoderados.consulta = "apagada"
    return cfg


def guardar(caso_dir: str | Path, cfg: Config) -> None:
    almacenamiento.escribir_atomico(Path(caso_dir) / ARCHIVO, cfg.model_dump_json(indent=2))
