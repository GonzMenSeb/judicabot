from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from tutela2 import proveedores

ARCHIVO = "fallos_ia.jsonl"

_VARIABLES_SECRETAS = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "JEV_API_KEY", "JUDICABOT_PASSWORD")
_PATRON_SECRETO = re.compile(r"sk-ant-[A-Za-z0-9_\-]{6,}|AIza[0-9A-Za-z_\-]{16,}|Bearer\s+[A-Za-z0-9._\-]{16,}")
_OCULTO = "«clave oculta»"


def depurar(texto: str) -> str:
    """Quita de un texto técnico las claves del servidor y cualquier cosa con forma de clave de API."""
    for variable in _VARIABLES_SECRETAS:
        valor = os.environ.get(variable, "").strip()
        if len(valor) >= 8:
            texto = texto.replace(valor, _OCULTO)
    for valor in proveedores.secretos():
        texto = texto.replace(valor, _OCULTO)
    return _PATRON_SECRETO.sub(_OCULTO, texto)


def registrar(caso_dir: Path, registro: dict) -> None:
    registro = {k: depurar(v) if isinstance(v, str) else v for k, v in registro.items()}
    with (Path(caso_dir) / ARCHIVO).open("a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")


def leer(caso_dir: Path | str | None) -> list[dict]:
    if not caso_dir:
        return []
    ruta = Path(caso_dir) / ARCHIVO
    if not ruta.exists():
        return []
    registros = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        try:
            registros.append(json.loads(linea))
        except json.JSONDecodeError:
            continue
    return registros


NOMBRES_PROVEEDOR = {"anthropic": "Anthropic", "gemini": "Gemini"}
VARIABLE_CLAVE = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}
_MODELO_A_PROVEEDOR = (("claude", "anthropic"), ("gemini", "gemini"))


def nombre_proveedor(proveedor: str | None = None, modelo: str | None = None) -> str:
    """Nombre con el que el usuario conoce al proveedor; si el registro no lo trae, se deduce del modelo pedido."""
    if proveedor not in NOMBRES_PROVEEDOR:
        proveedor = next((p for prefijo, p in _MODELO_A_PROVEEDOR if (modelo or "").startswith(prefijo)), None)
    return NOMBRES_PROVEEDOR.get(proveedor or "", "el proveedor de IA")


def miles(n: object) -> str:
    return f"{n:,}".replace(",", ".") if isinstance(n, int) and not isinstance(n, bool) else "?"


@dataclass(frozen=True)
class Familia:
    """Causa de un fallo de la llamada a la IA.

    ``sin_coste``: el fallo ocurrió antes de que el proveedor recibiera o cobrara el expediente, así que no cuenta
    para el tope de reintentos. ``patron`` reconoce el texto de ``error`` de las líneas de ``fallos_ia.jsonl``
    escritas antes de que ``graph._llamar`` guardara la familia y la marca ``sin_coste``.

    ``motivo`` dice qué pasó, en una frase neutra que también sirve en la declaración de uso de IA y en el aviso del
    tope de reintentos; ``guia`` dice qué hacer. Ambos admiten ``{proveedor}``, ``{modelo}``, ``{max_tokens}``,
    ``{razonamiento}`` y ``{ajuste}``. El mensaje que ve el usuario es ``motivo`` y ``guia`` seguidos.
    """

    clave: str
    sin_coste: bool
    patron: re.Pattern[str]
    motivo: str
    guia: str = ""


def _p(texto: str) -> re.Pattern[str]:
    return re.compile(texto, re.IGNORECASE)


NUNCA = re.compile(r"(?!)")
PEDIR_CLAVE = "Reemplácela en Inteligencia artificial y pulse «Continuar»."
_REINTENTAR = "Pulse «Continuar» para reintentar; si persiste, avise al administrador."

# Única tabla de familias del error del proveedor; ``llm`` la consulta por ``clave`` y ``sin_coste(registro)`` por el
# texto de las líneas antiguas. El orden importa: gana la primera que casa.
FAMILIAS: tuple[Familia, ...] = (
    Familia(
        "clave_ausente",
        True,
        re.compile(r"^(No hay credenciales para el proveedor|Falta la clave de la API)"),
        "Falta la clave de la API de {proveedor}.",
        "Agréguela en Inteligencia artificial y vuelva a intentarlo.",
    ),
    Familia(
        "clave_invalida",
        True,
        _p(r"tiene caracteres no válidos"),
        "La clave de la API de {proveedor} ({variable}) tiene caracteres no válidos (solo se admite ASCII visible, sin espacios ni saltos de línea).",
        "Avise al administrador del sistema (la clave la configura la administración) o agregue su propio proveedor en Inteligencia artificial.",
    ),
    Familia(
        "clave_ilegible",
        True,
        _p(r"archivo que no se puede leer"),
        "La clave de {proveedor} que configuró la administración está en un archivo que no se puede leer.",
        "Avise al administrador del sistema, o agregue su propio proveedor en Inteligencia artificial.",
    ),
    Familia(
        "conexion_indeterminada",
        False,
        re.compile(r"^Error del proveedor \(APIConnectionError\)"),
        "Se perdió la conexión con {proveedor} (red del servidor, proxy o corte del servicio).",
        _REINTENTAR,
    ),
    Familia(
        "saldo",
        True,
        _p(r"credit balance is too low"),
        "La cuenta de {proveedor} no tiene saldo suficiente.",
        "Recargue crédito en la consola de {proveedor} y pulse «Continuar».",
    ),
    Familia(
        "clave_gemini",
        True,
        _p(r"API key not valid"),
        "{proveedor} rechazó la clave de la API: no es válida, fue revocada o no tiene permiso para este modelo.",
        PEDIR_CLAVE,
    ),
    Familia(
        "contexto",
        False,
        _p(r"prompt is too long|exceeds the maximum number of tokens|model_context_window_exceeded"),
        "El expediente es demasiado largo para el modelo {modelo}.",
        "Elija un modelo con más capacidad en Inteligencia artificial o avise al administrador.",
    ),
    Familia(
        "credenciales",
        True,
        re.compile(
            r"^Error del proveedor \((AuthenticationError|PermissionDeniedError)\)"
            r"|^Error del proveedor \(ClientError\): 40[13] "
        ),
        "{proveedor} rechazó la clave de la API: no es válida, fue revocada o no tiene permiso para este modelo.",
        PEDIR_CLAVE,
    ),
    Familia(
        "modelo",
        False,
        re.compile(r"^Error del proveedor \(NotFoundError\)|^Error del proveedor \(ClientError\): 404 "),
        "El modelo {modelo} no está disponible para esta cuenta de {proveedor} (pudo haber sido retirado).",
        "Elija otro en Inteligencia artificial y pulse «Continuar».",
    ),
    Familia(
        "limite",
        True,
        re.compile(r"^Error del proveedor \(RateLimitError\)|^Error del proveedor \(ClientError\): 429 "),
        "{proveedor} limitó las peticiones: se agotó la cuota o el ritmo de uso permitido.",
        "Espere un minuto y pulse «Continuar»; si se repite, revise el plan de la cuenta.",
    ),
    Familia(
        "servicio",
        True,
        re.compile(
            r"^Error del proveedor \((OverloadedError|InternalServerError|ServiceUnavailableError|DeadlineExceededError|ServerError)\)"
        ),
        "El servicio de {proveedor} no responde o está saturado.",
        "Intente de nuevo en unos minutos con «Continuar».",
    ),
    Familia(
        "conexion",
        True,
        re.compile(r"^Error del proveedor \(ConnectError\)"),
        "No se pudo establecer la conexión con {proveedor}.",
        "Revise la conexión a internet del servidor (y el proxy de la red) y pulse «Continuar».",
    ),
    Familia(
        "tiempo_agotado",
        False,
        re.compile(r"^Error del proveedor \((APITimeoutError|\w*Timeout\w*)\)", re.IGNORECASE),
        "{proveedor} tardó más de lo permitido en responder.",
        "Pulse «Continuar» para reintentar; si se repite, baje {razonamiento} en Inteligencia artificial.",
    ),
    Familia(
        "corte",
        False,
        re.compile(r"^Error del proveedor \((RemoteProtocolError|ReadError|WriteError|CloseError|\w*ProtocolError)\)"),
        "La conexión con {proveedor} se interrumpió antes de terminar la respuesta.",
        "Pulse «Continuar» para reintentar; si persiste, revise la red o el proxy.",
    ),
    Familia(
        "rechazo",
        False,
        _p(
            r"stop_reason=refusal|finish_reason=(SAFETY|RECITATION|BLOCKLIST|PROHIBITED_CONTENT|SPII)|block_reason=|rechaz\w+ la solicitud|bloqueó la solicitud"
        ),
        "{proveedor} detuvo o rechazó la respuesta (filtros de seguridad, de contenido u otra restricción del servicio).",
        "Pulse «Continuar» para reintentar; si persiste, pruebe con otro modelo o proveedor en Inteligencia artificial.",
    ),
    Familia(
        "tokens",
        False,
        _p(r"límite de tokens|límite de salida|stop_reason=max_tokens|finish_reason=MAX_TOKENS"),
        "La respuesta se cortó por el límite de salida ({max_tokens} tokens).",
        "{ajuste} y pulse «Continuar».",
    ),
    Familia(
        "esquema",
        False,
        _p(r"no cumple el esquema|no tiene el formato esperado"),
        "La respuesta de {proveedor} no tiene el formato esperado.",
        _REINTENTAR,
    ),
    Familia(
        "respuesta_alterada",
        False,
        _p(r"no devolvió una salida estructurada|llegó vacía o alterada"),
        "La respuesta de {proveedor} llegó vacía o alterada (¿un proxy o filtro de la red?).",
        _REINTENTAR,
    ),
    Familia(
        "repeticion",
        False,
        _p(r"lazo de repetición"),
        "El modelo entró en un lazo de repetición en dos intentos seguidos y se abortó la respuesta.",
        "Pulse «Continuar» para reintentar.",
    ),
    Familia(
        "solicitud",
        False,
        re.compile(
            r"^Error del proveedor \((BadRequestError|UnprocessableEntityError|RequestTooLargeError)\)"
            r"|^Error del proveedor \(ClientError\): 4(00|13|22) "
        ),
        "{proveedor} rechazó la solicitud por un error en su contenido o en las opciones del modelo.",
        "Avise al administrador: el detalle técnico consta en el registro del caso.",
    ),
    Familia(
        "desconocido",
        False,
        NUNCA,
        "La llamada a {proveedor} falló por un motivo no previsto.",
        _REINTENTAR,
    ),
)

_POR_CLAVE = {f.clave: f for f in FAMILIAS}


class _Contexto(dict):
    def __missing__(self, clave: str) -> str:
        return "?"


def familia(clave: str) -> Familia:
    return _POR_CLAVE[clave]


def mensaje(clave: str, **contexto: object) -> str:
    """Texto para el usuario de una familia: qué pasó y qué hacer."""
    f = _POR_CLAVE[clave]
    return " ".join(t for t in (f.motivo, f.guia) if t).format_map(_Contexto(contexto))


def familia_de_texto(error: object) -> Familia | None:
    texto = str(error or "")
    return next((f for f in FAMILIAS if f.patron.search(texto)), None)


def clasificar(registro: dict) -> Familia:
    """Familia de una línea de ``fallos_ia.jsonl``: la guardada o, en las antiguas, la que reconoce el texto."""
    return _POR_CLAVE.get(registro.get("familia") or "") or familia_de_texto(registro.get("error")) or _POR_CLAVE["desconocido"]


def _contexto_de(registro: dict) -> _Contexto:
    modelo = registro.get("modelo_pedido")
    return _Contexto(
        proveedor=nombre_proveedor(registro.get("proveedor"), modelo),
        modelo=modelo or "elegido",
        max_tokens=miles(registro.get("max_tokens")),
        variable=VARIABLE_CLAVE.get(registro.get("proveedor") or "", "la variable de entorno"),
    )


def motivo(registro: dict) -> str:
    """Frase neutra, sin texto técnico, de por qué falló la llamada que describe la línea."""
    return clasificar(registro).motivo.format_map(_contexto_de(registro))


def mensaje_de(registro: dict) -> str:
    """Texto para el usuario de una línea: el que ya se guardó o, si es antigua, el de su familia."""
    if registro.get("familia") in _POR_CLAVE and registro.get("error"):
        return str(registro["error"])
    encontrada = familia_de_texto(registro.get("error"))
    if encontrada is None:
        return str(registro.get("error") or "") or mensaje("desconocido", **_contexto_de(registro))
    return " ".join(t for t in (encontrada.motivo, encontrada.guia) if t).format_map(_contexto_de(registro))


def sin_coste(registro: dict) -> bool:
    """Usa la marca guardada salvo en el envoltorio de conexión, que antes se marcaba sin conocer la causa."""
    guardada = _POR_CLAVE.get(registro.get("familia") or "")
    if guardada is not None:
        return bool(registro["sin_coste"]) if "sin_coste" in registro else guardada.sin_coste
    encontrada = familia_de_texto(registro.get("error"))
    if encontrada is not None and encontrada.clave == "conexion_indeterminada":
        return False
    if "sin_coste" in registro:
        return bool(registro["sin_coste"])
    return encontrada is not None and encontrada.sin_coste
