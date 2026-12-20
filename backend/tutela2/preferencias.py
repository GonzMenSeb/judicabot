from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator
from pydantic_core import PydanticCustomError

from tutela2 import almacenamiento, validacion
from tutela2 import config as cfgmod

log = logging.getLogger("tutela2.preferencias")

ARCHIVO = ".preferencias.json"
MIN_TOKENS = cfgmod.TOKENS_MIN
MAX_TOKENS = cfgmod.TOKENS_MAX
MAX_REINTENTOS = 5

Proveedor = Literal["anthropic", "gemini"]
Modelo = Literal[cfgmod.MODELOS]
ModeloGemini = Literal[cfgmod.MODELOS_GEMINI]
Modo = Literal["apagado", "sombra", "relleno"]
Effort = Literal[cfgmod.ESFUERZOS]
RazonamientoGemini = Literal[cfgmod.NIVELES_GEMINI]

COMPLETAS = {"completas": True}
_SOLO_LECTURA = ("modelos", "modelos_gemini", "razonamientos_gemini", "api_key", "gemini_key", "jev_key", "jev_key_invalida", "guia_esfuerzo", "origen", "aviso")
_VARIABLES = {
    ("proveedor",): "TUTELA2_PROVEEDOR_LLM",
    ("modelo",): "TUTELA2_MODELO",
    ("gemini", "modelo"): "TUTELA2_GEMINI_MODELO",
    ("gemini", "razonamiento"): "TUTELA2_GEMINI_RAZONAMIENTO",
    ("jev", "modo"): "TUTELA2_JEV_MODO",
    ("jev", "umbral"): "TUTELA2_JEV_UMBRAL",
    ("effort",): "TUTELA2_EFFORT",
    ("max_tokens",): "TUTELA2_MAX_TOKENS",
    ("max_retries",): "TUTELA2_MAX_RETRIES",
}

CLAVE_FIJADAS = "fijadas"
CAMPOS = tuple(".".join(ruta) for ruta in _VARIABLES)
ETIQUETAS = {
    "proveedor": "Proveedor de redacción",
    "modelo": "Modelo de Anthropic",
    "gemini.modelo": "Modelo de Gemini",
    "gemini.razonamiento": "Nivel de razonamiento de Gemini",
    "jev.modo": "Modo de Jev",
    "jev.umbral": "Confianza mínima de Jev",
    "effort": "Esfuerzo de razonamiento",
    "max_tokens": "Máximo de tokens de salida",
    "max_retries": "Reintentos por llamada",
}

_LOCK = threading.RLock()
_APLICADAS: dict[str, str] = {}
_ORIGINALES: dict[str, str | None] = {}


class _Estricto(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _exigir_permitido(valor: Any, proveedor: str) -> Any:
    permitidos = cfgmod.modelos_permitidos(proveedor)
    if isinstance(valor, str) and valor not in permitidos:
        raise PydanticCustomError("modelo_no_permitido", "modelo no permitido", {"permitidos": list(permitidos)})
    return valor


class JevPreferencias(_Estricto):
    modo: Modo | None = None
    umbral: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None = None


class GeminiPreferencias(_Estricto):
    modelo: ModeloGemini | None = None
    razonamiento: RazonamientoGemini | None = None

    @field_validator("modelo", mode="before")
    @classmethod
    def _modelo_permitido(cls, valor: Any) -> Any:
        return _exigir_permitido(valor, "gemini")

    @field_validator("razonamiento")
    @classmethod
    def _razonamiento_del_modelo(cls, valor: Any, info: ValidationInfo) -> Any:
        if valor is None or "modelo" not in info.data:
            return valor
        modelo = info.data["modelo"]
        if modelo is None:
            if not (info.context or {}).get("completas"):
                return valor
            modelo = cfgmod.MODELO_GEMINI
        admitidos = cfgmod.RAZONAMIENTOS_GEMINI[modelo]
        if valor not in admitidos:
            raise PydanticCustomError(
                "razonamiento_no_admitido", "nivel no admitido por el modelo", {"modelo": modelo, "admitidos": list(admitidos)}
            )
        return valor


class Preferencias(_Estricto):
    proveedor: Proveedor | None = None
    modelo: Modelo | None = None
    gemini: GeminiPreferencias = Field(default_factory=GeminiPreferencias)
    jev: JevPreferencias = Field(default_factory=JevPreferencias)
    effort: Effort | None = None
    max_tokens: Annotated[int, Field(ge=MIN_TOKENS, le=MAX_TOKENS)] | None = None
    max_retries: Annotated[int, Field(ge=0, le=MAX_REINTENTOS)] | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalizar(cls, datos: Any) -> Any:
        if not isinstance(datos, dict):
            return datos
        datos = {k: v for k, v in datos.items() if k not in _SOLO_LECTURA}
        for anidado in ("gemini", "jev"):
            if datos.get(anidado) is None:
                datos.pop(anidado, None)
        return datos

    @field_validator("modelo", mode="before")
    @classmethod
    def _modelo_permitido(cls, valor: Any) -> Any:
        return _exigir_permitido(valor, "anthropic")

    @field_validator("max_tokens", "max_retries", mode="before")
    @classmethod
    def _sin_booleanos(cls, valor: Any) -> Any:
        if isinstance(valor, bool):
            raise PydanticCustomError("int_parsing", "debe ser un número entero")
        return valor


def _a_dict(prefs: Preferencias) -> dict[str, Any]:
    datos = prefs.model_dump(exclude_none=True)
    for anidado in ("gemini", "jev"):
        if not datos.get(anidado):
            datos.pop(anidado, None)
    return datos


def _quitar(datos: dict[str, Any], ruta: tuple[Any, ...]) -> None:
    for parte in ruta[:-1]:
        datos = datos.get(parte) if isinstance(datos, dict) else None
        if not isinstance(datos, dict):
            return
    if ruta and isinstance(datos, dict):
        datos.pop(ruta[-1], None)


def _motivo(e: Any) -> str:
    ctx = e.get("ctx") or {}
    if e["type"] == "modelo_no_permitido":
        return "no es un modelo permitido"
    if e["type"] == "razonamiento_no_admitido":
        return f"con {ctx.get('modelo')} debe ser uno de: {', '.join(ctx.get('admitidos', []))}"
    return validacion.mensaje_campo(e).rstrip(".")


def _dejada_por_la_politica(e: Any) -> bool:
    """Un modelo que existe en el catálogo y solo lo deja fuera ``TUTELA2_MODELOS_PERMITIDOS``: política del servidor, no un archivo dañado."""
    if e["type"] != "modelo_no_permitido":
        return False
    return e.get("input") in (cfgmod.MODELOS_GEMINI if tuple(e["loc"]) == ("gemini", "modelo") else cfgmod.MODELOS)


def _depurar_con_ignoradas(bruto: Any, origen: str) -> tuple[Preferencias, list[str]]:
    """Las preferencias válidas de ``bruto`` y, de las que se descartaron, «campo (motivo)»; las que solo dejó fuera
    ``TUTELA2_MODELOS_PERMITIDOS`` no cuentan. Un nombre de modelo que no existe o un nivel de razonamiento que el modelo
    no admite sí: son valores que no sirven."""
    if not isinstance(bruto, dict):
        return Preferencias(), []
    bruto = copy.deepcopy(bruto)
    ignoradas: list[str] = []
    for _ in range(16):
        try:
            return Preferencias.model_validate(bruto, context=COMPLETAS), ignoradas
        except ValidationError as exc:
            for e in exc.errors():
                log.warning("Se ignora la preferencia %s de %s: %s", ".".join(map(str, e["loc"])), origen, e["type"])
                if not _dejada_por_la_politica(e):
                    ignoradas.append(f"«{'.'.join(map(str, e['loc']))}» ({_motivo(e)})")
                _quitar(bruto, e["loc"])
    return Preferencias(), ignoradas


def _depurar(bruto: Any, origen: str) -> Preferencias:
    return _depurar_con_ignoradas(bruto, origen)[0]


def _separar_fijadas(datos: Any) -> tuple[Any, frozenset[str]]:
    """Quita del objeto del archivo la lista ``fijadas`` (los ajustes que el usuario fijó a propósito sobre un valor de la administración)."""
    if not isinstance(datos, dict) or CLAVE_FIJADAS not in datos:
        return datos, frozenset()
    crudas = datos[CLAVE_FIJADAS]
    fijadas = frozenset(c for c in crudas if isinstance(c, str) and c in CAMPOS) if isinstance(crudas, list) else frozenset()
    return {k: v for k, v in datos.items() if k != CLAVE_FIJADAS}, fijadas


def _leer_completo(archivo: Path) -> tuple[Preferencias, str | None, frozenset[str]]:
    """Las preferencias del archivo, por qué no se pudo usar (si existe y no, entero o en parte; en español) y los ajustes fijados."""
    if not archivo.is_file():
        return Preferencias(), None, frozenset()
    datos, motivo = validacion.leer_json_objeto(archivo)
    if datos is None:
        return Preferencias(), f"no se pudo leer: {motivo}", frozenset()
    datos, fijadas = _separar_fijadas(datos)
    prefs, ignoradas = _depurar_con_ignoradas(datos, archivo.name)
    problema = f"tiene valores que no se pueden usar y se ignoran: {', '.join(ignoradas)}" if ignoradas else None
    return prefs, problema, fijadas


def _leer_con_problema(archivo: Path) -> tuple[Preferencias, str | None]:
    """Las preferencias del archivo y, si existe pero no se pudo usar (entero o en parte), por qué, en español."""
    prefs, problema, _ = _leer_completo(archivo)
    return prefs, problema


def leer(archivo: Path) -> Preferencias:
    return _leer_con_problema(archivo)[0]


def entorno_administrado(variable: str) -> str | None:
    """El valor que la administración dio a ``variable`` al arrancar el servidor: el del entorno sin lo que este proceso copió de lo guardado."""
    with _LOCK:
        valor = os.environ.get(variable)
        if variable in _APLICADAS and valor == _APLICADAS[variable]:
            return _ORIGINALES.get(variable)
    return valor


def desde_entorno_administrado() -> Preferencias:
    bruto: dict[str, Any] = {}
    for ruta, variable in _VARIABLES.items():
        valor = (entorno_administrado(variable) or "").strip()
        if valor:
            destino = bruto
            for parte in ruta[:-1]:
                destino = destino.setdefault(parte, {})
            destino[ruta[-1]] = valor
    return _depurar(bruto, "el entorno")


def _que_rigen(guardadas: Preferencias, fijadas: frozenset[str]) -> Preferencias:
    """Lo guardado que de verdad rige: un valor que la administración también fija solo manda si el usuario lo fijó a propósito.

    Lo guardado por versiones anteriores, o editado a mano, no tapa lo que la administración cambie después."""
    admin, propias = _a_dict(desde_entorno_administrado()), _a_dict(guardadas)
    datos = copy.deepcopy(propias)
    for ruta in _VARIABLES:
        if ".".join(ruta) not in fijadas and _valor(admin, ruta) is not None:
            _quitar(datos, ruta)
    if _valor(propias, ("gemini", "modelo")) is not None and _valor(datos, ("gemini", "modelo")) is None and "gemini.razonamiento" not in fijadas:
        _quitar(datos, ("gemini", "razonamiento"))
    return _depurar(datos, "lo guardado")


def leer_que_rige(archivo: Path) -> Preferencias:
    prefs, _, fijadas = _leer_completo(archivo)
    return _que_rigen(prefs, fijadas)


@dataclass(frozen=True)
class Ajuste:
    campo: str
    etiqueta: str
    guardado: str
    administracion: str
    variable: str
    rige: bool


def ajustes_guardados(archivo: Path) -> list[Ajuste]:
    """Lo guardado que difiere de lo que fija la administración, con si rige (el usuario lo fijó a propósito) o ya no (se usa el de la administración)."""
    prefs, _, fijadas = _leer_completo(archivo)
    admin, propias = _a_dict(desde_entorno_administrado()), _a_dict(prefs)
    ajustes = []
    for ruta, variable in _VARIABLES.items():
        campo = ".".join(ruta)
        guardado, fijado = _valor(propias, ruta), _valor(admin, ruta)
        if guardado is not None and fijado is not None and guardado != fijado:
            ajustes.append(Ajuste(campo, ETIQUETAS[campo], str(guardado), str(fijado), variable, campo in fijadas))
    return ajustes


AVISO_ILEGIBLE = (
    "El archivo de preferencias (" + ARCHIVO + ") {problema}. Mientras no se corrija, rigen los valores por defecto del servidor "
    "y las variables TUTELA2_* en lugar de lo que usted guardó. Si guarda ahora, el archivo se conserva como copia junto a él "
    "(con la extensión .bak) y se reemplaza solo por lo que ve en pantalla."
)
AVISO_COPIA = "Se guardaron las preferencias. El archivo anterior no se podía usar: se conservó una copia como «{copia}» en la carpeta de casos del servidor."


def aviso_archivo(archivo: Path) -> str | None:
    """Qué decirle a quien abre la pantalla de IA si el archivo de preferencias existe y no se pudo usar; ``None`` si no hay nada que avisar."""
    problema = _leer_con_problema(archivo)[1]
    return None if problema is None else AVISO_ILEGIBLE.format(problema=problema)


def _fusionar(base: dict[str, Any], cambios: dict[str, Any]) -> dict[str, Any]:
    for clave, valor in cambios.items():
        if isinstance(valor, dict) and isinstance(base.get(clave), dict):
            _fusionar(base[clave], valor)
        else:
            base[clave] = valor
    return base


def _escribir(archivo: Path, datos: dict[str, Any]) -> None:
    archivo.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=archivo.parent, prefix=f"{archivo.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        os.replace(tmp, archivo)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _datos_con_fijadas(datos: dict[str, Any], fijadas: Iterable[str]) -> dict[str, Any]:
    return {**datos, CLAVE_FIJADAS: sorted(fijadas)} if fijadas else datos


def actualizar_con_copia(archivo: Path, cambios: Preferencias) -> tuple[Preferencias, Path | None]:
    """Guarda ``cambios`` sobre lo que haya. Si el archivo existía y no se pudo usar (entero o en parte), antes se
    guarda una copia y se devuelve su ruta: lo que se descartaba no se pierde sin avisar.

    Lo que se guarda y difiere de un valor que la administración también fija queda anotado en ``fijadas``: así rige. Guardar
    el mismo valor que la administración no es un ajuste propio y no se anota, así que un cambio posterior de la consola sí rige."""
    with _LOCK:
        actuales, problema, fijadas = _leer_completo(archivo)
        nuevos = _a_dict(cambios)
        datos = _fusionar(_a_dict(actuales), nuevos)
        prefs = Preferencias.model_validate(datos, context=COMPLETAS)
        admin = _a_dict(desde_entorno_administrado())
        fijadas = frozenset(
            ".".join(ruta)
            for ruta in _VARIABLES
            if _valor(datos, ruta) is not None
            and _valor(admin, ruta) is not None
            and (".".join(ruta) in fijadas if _valor(nuevos, ruta) is None else _valor(nuevos, ruta) != _valor(admin, ruta))
        )
        copia = almacenamiento.copia_de_respaldo(archivo) if problema is not None else None
        _escribir(archivo, _datos_con_fijadas(datos, fijadas))
        aplicar_entorno(_que_rigen(prefs, fijadas))
        return prefs, copia


def quitar_campos(archivo: Path, campos: Iterable[str]) -> None:
    """Borra de lo guardado los ``campos`` (y su anotación de fijados): vuelve a regir lo que fije la administración o el valor por defecto."""
    quitar = set(campos)
    with _LOCK:
        actuales, problema, fijadas = _leer_completo(archivo)
        if not archivo.is_file() or not quitar & set(CAMPOS):
            return
        datos = _a_dict(actuales)
        for ruta in _VARIABLES:
            if ".".join(ruta) in quitar:
                _quitar(datos, ruta)
        fijadas = frozenset(c for c in fijadas if c not in quitar)
        prefs = Preferencias.model_validate(datos, context=COMPLETAS)
        if problema is not None:
            almacenamiento.copia_de_respaldo(archivo)
        _escribir(archivo, _datos_con_fijadas(datos, fijadas))
        aplicar_entorno(_que_rigen(prefs, fijadas))


def restablecer(archivo: Path) -> list[str]:
    """Quita de lo guardado todo lo que la administración también fija (rija o no); devuelve los campos que quitó."""
    with _LOCK:
        prefs, _, _ = _leer_completo(archivo)
        admin, propias = _a_dict(desde_entorno_administrado()), _a_dict(prefs)
        campos = [".".join(ruta) for ruta in _VARIABLES if _valor(admin, ruta) is not None and _valor(propias, ruta) is not None]
        if campos:
            quitar_campos(archivo, campos)
        return campos


def actualizar(archivo: Path, cambios: Preferencias) -> Preferencias:
    return actualizar_con_copia(archivo, cambios)[0]


def aplicar_entorno(prefs: Preferencias) -> None:
    """Pone lo guardado en las variables TUTELA2_* de este proceso, que es donde lo leen la configuración y el grafo.

    Una variable que el servidor ya traía al arrancar se recuerda la primera vez que se pisa y se devuelve cuando lo guardado
    desaparece (se borró o se editó el archivo, o dejó de poderse leer); una que solo existía por lo guardado se quita."""
    datos = _a_dict(prefs)
    fijar: dict[str, str] = {}
    for ruta, variable in _VARIABLES.items():
        valor: Any = datos
        for parte in ruta:
            valor = valor.get(parte) if isinstance(valor, dict) else None
        if valor is not None:
            fijar[variable] = str(valor)
    with _LOCK:
        for variable, valor in _APLICADAS.items():
            if variable in fijar:
                continue
            original = _ORIGINALES.pop(variable, None)
            if os.environ.get(variable) != valor:
                continue
            if original is None:
                del os.environ[variable]
            else:
                os.environ[variable] = original
        for variable in fijar:
            if variable not in _APLICADAS or os.environ.get(variable) != _APLICADAS[variable]:
                _ORIGINALES[variable] = os.environ.get(variable)
        for variable, valor in fijar.items():
            if os.environ.get(variable) != valor:
                os.environ[variable] = valor
        _APLICADAS.clear()
        _APLICADAS.update(fijar)


def desde_entorno() -> Preferencias:
    bruto: dict[str, Any] = {}
    for ruta, variable in _VARIABLES.items():
        valor = os.environ.get(variable, "").strip()
        if valor:
            destino = bruto
            for parte in ruta[:-1]:
                destino = destino.setdefault(parte, {})
            destino[ruta[-1]] = valor
    return _depurar(bruto, "el entorno")


def efectivas(guardadas: Preferencias) -> Preferencias:
    return _depurar(_fusionar(_a_dict(desde_entorno()), _a_dict(guardadas)), "el entorno")


def _valor(datos: dict[str, Any], ruta: tuple[str, ...]) -> Any:
    for parte in ruta:
        datos = datos.get(parte) if isinstance(datos, dict) else None
    return datos


def origenes(guardadas: Preferencias, vigentes: Preferencias) -> dict[str, dict[str, str | None]]:
    """De dónde sale cada preferencia vigente: lo guardado en la pantalla, una variable TUTELA2_* del servidor o el valor por defecto.

    Solo nombra la variable, nunca su valor: no pasa por aquí ninguna clave."""
    propias, efectivas_ = _a_dict(guardadas), _a_dict(vigentes)
    salida: dict[str, dict[str, str | None]] = {}
    for ruta, variable in _VARIABLES.items():
        vigente = _valor(efectivas_, ruta)
        if vigente is None:
            origen: dict[str, str | None] = {"fuente": "defecto", "variable": None}
        elif _valor(propias, ruta) == vigente:
            origen = {"fuente": "guardado", "variable": None}
        else:
            origen = {"fuente": "entorno", "variable": variable}
        salida[".".join(ruta)] = origen
    return salida


def proveedor_de_la_administracion() -> str:
    """El tipo de proveedor que la administración dejó como predeterminado (``TUTELA2_PROVEEDOR_LLM``; sin ella, Anthropic)."""
    return desde_entorno_administrado().proveedor or "anthropic"


def proveedor_activo(prefs: Preferencias) -> str:
    return prefs.proveedor or "anthropic"


def modelo_activo(prefs: Preferencias) -> str:
    if prefs.proveedor == "gemini":
        return prefs.gemini.modelo or cfgmod.MODELO_GEMINI
    return prefs.modelo or cfgmod.LLMConfig().modelo


def superponer(cfg: cfgmod.Config, prefs: Preferencias) -> cfgmod.Config:
    if prefs.proveedor is not None and cfg.llm.proveedor != "fake":
        cfg.llm.proveedor = prefs.proveedor
    if cfg.llm.proveedor == "gemini":
        propio = cfg.llm.modelo in cfgmod.MODELOS_GEMINI
        cfg.llm.modelo = prefs.gemini.modelo or (cfg.llm.modelo if propio else cfgmod.MODELO_GEMINI)
        cfg.llm.effort = prefs.gemini.razonamiento or (cfg.llm.effort if propio else cfgmod.RAZONAMIENTO_GEMINI)
    else:
        if prefs.modelo is not None:
            cfg.llm.modelo = prefs.modelo
        if prefs.effort is not None:
            cfg.llm.effort = prefs.effort
    if prefs.max_tokens is not None:
        cfg.llm.max_tokens = prefs.max_tokens
    if prefs.max_retries is not None:
        cfg.llm.max_retries = prefs.max_retries
    if prefs.jev.modo is not None:
        cfg.jev.modo = prefs.jev.modo
    if prefs.jev.umbral is not None:
        cfg.jev.umbral_confianza = prefs.jev.umbral
    return cfg
