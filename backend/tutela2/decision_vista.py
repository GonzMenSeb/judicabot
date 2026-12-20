from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections import OrderedDict
from datetime import date
from pathlib import Path
from typing import Any, Literal, get_args, get_origin

from pydantic import BaseModel, TypeAdapter, ValidationError

from tutela2 import formulas, termino
from tutela2.models import (
    MSG_PUNTO_VACIO,
    PLAZO_MAXIMO,
    Alcance,
    Decision,
    DisposicionDerecho,
    DisposicionReparo,
    Fechas,
    Metadatos,
    Orden,
    Plazo,
    colapsar_texto,
    limpiar_control,
    normalizar_decision,
)

log = logging.getLogger("tutela2.decision_vista")

MAX_TEXTO = 5_000
MAX_FECHA = 64
MAX_CLAVE = 64
MAX_LISTA = 50
MAX_REPAROS = 100
MAX_ORDEN_NUMERALES = 200
MAX_LITERALES = 26
ESPERA_SQLITE_S = 0.5
CACHE_MAX = 128

ERROR_INTERNO = "No se pudo armar la vista previa del RESUELVE."

MSG_ORDEN_INCOMPLETA = "Cada orden necesita destinatario y conducta."
MSG_PLAZO = "El plazo de cada orden debe ser mayor que cero."
MSG_COMPULSA = "La compulsa de copias necesita indicar respecto de quién."
MSG_LIBRE_VACIO = "Hay un numeral libre vacío."


def _opciones(modelo: type[BaseModel], campo: str) -> tuple[str, ...]:
    anotacion = modelo.model_fields[campo].annotation
    for candidata in (anotacion, *get_args(anotacion)):
        if get_origin(candidata) is Literal:
            return tuple(get_args(candidata))
    raise TypeError(f"{modelo.__name__}.{campo} no es un Literal")


ACCIONES = _opciones(Decision, "accion")
RESULTADOS = _opciones(Decision, "resultado")
SUSTITUTIVAS = _opciones(Decision, "sustitutiva")
DISPOSICIONES_REPARO = _opciones(DisposicionReparo, "disposicion")
DISPOSICIONES_DERECHO = _opciones(DisposicionDerecho, "disposicion")
VERBOS = _opciones(Orden, "verbo")
UNIDADES = _opciones(Plazo, "unidad")
TIPOS_ALCANCE = _opciones(Alcance, "tipo")
CAUSALES = tuple(formulas.CAUSALES)

_TEXTOS = {
    "instruccion": "La instrucción",
    "eje": "El eje",
    "decidido_por": "El nombre de quien decide",
    "previo_sha256": "El identificador del borrador previo",
    "etiqueta_encabezado": "La etiqueta del encabezado",
}
_TEXTOS_COLAPSADOS = frozenset({"instruccion", "eje"})
_ORDEN_CAMPOS = {nombre: i for i, nombre in enumerate(Decision.model_fields)}
_ENTERO = TypeAdapter(int)
_Hallazgos = list[tuple[str, str]]


def _limpio(texto: str) -> str:
    return limpiar_control(texto).encode("utf-8", "replace").decode("utf-8")


def _lista_o(opciones: tuple[str, ...]) -> str:
    return ", ".join(opciones[:-1]) + " o " + opciones[-1]


def _texto(
    v: Any, campo: str, etiqueta: str, h: _Hallazgos, maximo: int = MAX_TEXTO, colapsar: bool = False
) -> str | None:
    if v is None:
        return None
    if not isinstance(v, str):
        h.append((campo, f"{etiqueta} debe ser texto."))
        return None
    v = _limpio(v)
    if colapsar:
        v = colapsar_texto(v)
    if len(v) > maximo:
        h.append((campo, f"{etiqueta} supera los {maximo:,} caracteres permitidos.".replace(",", ".")))
        v = v[:maximo]
    return v


def _obligatorio(v: Any, campo: str, etiqueta: str, falta: str, h: _Hallazgos, colapsar: bool = False) -> str | None:
    texto = _texto(v, campo, etiqueta, h, colapsar=colapsar)
    if (texto is None and v is None) or (texto is not None and not texto.strip()):
        h.append((campo, falta))
        return None
    return texto


def _booleano(v: Any, campo: str, etiqueta: str, h: _Hallazgos) -> bool | None:
    if v is None or isinstance(v, bool):
        return v
    h.append((campo, f"{etiqueta} debe ser Sí o No."))
    return None


def _opcion(v: Any, campo: str, etiqueta: str, opciones: tuple[str, ...], h: _Hallazgos) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, str) and v in opciones:
        return v
    h.append((campo, f"{etiqueta} no tiene un valor permitido: use {_lista_o(opciones)}."))
    return None


def _lista(v: Any, campo: str, etiqueta: str, h: _Hallazgos, maximo: int = MAX_LISTA) -> list[Any]:
    if v is None:
        return []
    if not isinstance(v, list):
        h.append((campo, f"{etiqueta} debe ser una lista."))
        return []
    if len(v) > maximo:
        h.append((campo, f"{etiqueta} admite como máximo {maximo} elementos."))
        return v[:maximo]
    return v


def _nombres(v: Any, campo: str, etiqueta: str, h: _Hallazgos, maximo: int = MAX_LISTA) -> list[str]:
    salida = []
    for i, x in enumerate(_lista(v, campo, etiqueta, h, maximo)):
        texto = _texto(x, f"{campo}.{i}", f"El elemento {i + 1} de la lista", h)
        if texto is not None and texto.strip():
            salida.append(texto)
    return salida


def _reparos(v: Any, h: _Hallazgos) -> list[dict[str, Any]]:
    salida = []
    for i, x in enumerate(_lista(v, "por_reparo", "Las disposiciones por reparo", h, MAX_REPAROS)):
        base, n = f"por_reparo.{i}", i + 1
        if not isinstance(x, dict):
            h.append((base, f"La disposición del reparo {n} no es válida."))
            continue
        reparo_id = _obligatorio(
            x.get("reparo_id"), f"{base}.reparo_id", f"El identificador del reparo {n}",
            f"Falta indicar a qué reparo corresponde la disposición {n}.", h,
        )
        if reparo_id is None:
            continue
        item: dict[str, Any] = {"reparo_id": reparo_id}
        disposicion = _opcion(
            x.get("disposicion"), f"{base}.disposicion", f"La disposición del reparo {n}", DISPOSICIONES_REPARO, h
        )
        if disposicion:
            item["disposicion"] = disposicion
        nota = _texto(x.get("nota"), f"{base}.nota", f"La nota del reparo {n}", h, colapsar=True)
        if nota is not None:
            item["nota"] = nota
        salida.append(item)
    return salida


def _derechos(v: Any, h: _Hallazgos) -> list[dict[str, Any]]:
    salida = []
    for i, x in enumerate(_lista(v, "derechos", "Los derechos", h)):
        base, n = f"derechos.{i}", i + 1
        if not isinstance(x, dict):
            h.append((base, f"El derecho {n} no es válido."))
            continue
        derecho = _obligatorio(
            x.get("derecho"), f"{base}.derecho", f"El nombre del derecho {n}", f"Falta el nombre del derecho {n}.", h
        )
        if derecho is None:
            continue
        item: dict[str, Any] = {"derecho": derecho}
        disposicion = _opcion(
            x.get("disposicion"), f"{base}.disposicion", f"La disposición del derecho {n}", DISPOSICIONES_DERECHO, h
        )
        if disposicion:
            item["disposicion"] = disposicion
        salida.append(item)
    return salida


def _plazo(v: Any, campo: str, n: int, h: _Hallazgos) -> dict[str, Any] | None:
    if v is None:
        return None
    if not isinstance(v, dict):
        h.append((campo, f"El plazo de la orden {n} no es válido."))
        return None
    plazo: dict[str, Any] = {}
    unidad = _opcion(v.get("unidad"), f"{campo}.unidad", f"La unidad del plazo de la orden {n}", UNIDADES, h)
    if unidad:
        plazo["unidad"] = unidad
    bruto = v.get("n")
    if bruto is None or bruto == "":
        return plazo
    try:
        if isinstance(bruto, bool):
            raise ValueError
        cantidad = _ENTERO.validate_python(bruto)
    except (ValidationError, ValueError, TypeError):
        h.append((f"{campo}.n", "El plazo de cada orden debe ser un número entero."))
        return plazo
    if cantidad <= 0:
        h.append((f"{campo}.n", MSG_PLAZO))
    elif cantidad > PLAZO_MAXIMO:
        h.append((f"{campo}.n", f"El plazo de la orden {n} no puede superar {PLAZO_MAXIMO:,}.".replace(",", ".")))
    else:
        plazo["n"] = cantidad
    return plazo


def _ordenes(v: Any, h: _Hallazgos) -> list[dict[str, Any]]:
    salida = []
    falta_destinatario = formulas._falta("destinatario")
    falta_conducta = formulas._falta("conducta")
    for i, x in enumerate(_lista(v, "ordenes", "Las órdenes", h)):
        base, n = f"ordenes.{i}", i + 1
        if not isinstance(x, dict):
            h.append((base, f"La orden {n} no es válida."))
            salida.append({"destinatario": falta_destinatario, "conducta": falta_conducta})
            continue
        orden: dict[str, Any] = {}
        verbo = _opcion(x.get("verbo"), f"{base}.verbo", f"El verbo de la orden {n}", VERBOS, h)
        if verbo:
            orden["verbo"] = verbo
        orden["destinatario"] = _obligatorio(
            x.get("destinatario"), f"{base}.destinatario", f"El destinatario de la orden {n}", MSG_ORDEN_INCOMPLETA, h
        ) or falta_destinatario
        orden["conducta"] = _obligatorio(
            x.get("conducta"), f"{base}.conducta", f"La conducta de la orden {n}", MSG_ORDEN_INCOMPLETA, h, colapsar=True
        ) or falta_conducta
        for clave, etiqueta in (("via_representante", "La vía del representante"), ("mismo_termino", "El mismo término")):
            valor = _booleano(x.get(clave), f"{base}.{clave}", f"{etiqueta} de la orden {n}", h)
            if valor is not None:
                orden[clave] = valor
        condicion = _texto(x.get("condicion"), f"{base}.condicion", f"La condición de la orden {n}", h)
        if condicion is not None:
            orden["condicion"] = condicion
        orden["literales"] = _nombres(
            x.get("literales"), f"{base}.literales", f"Los literales de la orden {n}", h, MAX_LITERALES
        )
        # El plazo solo se exige a quien lo usa; con ``[]`` los errores del plazo sin uso se descartan y ``_plazo`` sigue limpiando.
        usa_plazo = (verbo or "ORDENAR") == "ORDENAR" and x.get("mismo_termino") is not True
        plazo = _plazo(x.get("plazo"), f"{base}.plazo", n, h if usa_plazo else [])
        if plazo is not None:
            orden["plazo"] = plazo
        salida.append(orden)
    return salida


def _compulsa(v: Any, h: _Hallazgos) -> dict[str, Any] | None:
    if v is None or v is False:
        return None
    if not isinstance(v, dict):
        h.append(("compulsa", "La compulsa de copias no es válida."))
        return None
    compulsa: dict[str, Any] = {}
    organo = _texto(v.get("organo"), "compulsa.organo", "El órgano de la compulsa", h)
    if organo is not None and organo.strip():
        compulsa["organo"] = organo
    hechos = _texto(v.get("hechos_ref"), "compulsa.hechos_ref", "La referencia a los hechos de la compulsa", h)
    if hechos is not None:
        compulsa["hechos_ref"] = hechos
    compulsa["respecto_de"] = _obligatorio(
        v.get("respecto_de"), "compulsa.respecto_de", "La persona de la compulsa", MSG_COMPULSA, h
    ) or formulas._falta("respecto de quién")
    return compulsa


def _alcance(v: Any, h: _Hallazgos) -> dict[str, Any] | None:
    if v is None:
        return None
    if not isinstance(v, dict):
        h.append(("alcance", "El alcance de la decisión no es válido."))
        return None
    alcance: dict[str, Any] = {}
    tipo = _opcion(v.get("tipo"), "alcance.tipo", "El tipo de alcance", TIPOS_ALCANCE, h)
    if tipo:
        alcance["tipo"] = tipo
    for campo, etiqueta in (("numeral", "El numeral del alcance"), ("en_cuanto", "El texto «en cuanto» del alcance")):
        texto = _texto(v.get(campo), f"alcance.{campo}", etiqueta, h, colapsar=True)
        if texto is not None:
            alcance[campo] = texto
    return alcance


def _pronunciamientos(v: Any, h: _Hallazgos) -> list[dict[str, Any]]:
    salida = []
    for i, x in enumerate(_lista(v, "pronunciamientos", "Los pronunciamientos", h)):
        base, n = f"pronunciamientos.{i}", i + 1
        if not isinstance(x, dict):
            h.append((base, f"El pronunciamiento {n} no es válido."))
            salida.append({})
            continue
        item: dict[str, Any] = {}
        sentido = _opcion(x.get("sentido"), f"{base}.sentido", f"El sentido del pronunciamiento {n}", SUSTITUTIVAS, h)
        if sentido:
            item["sentido"] = sentido
        item["frente_a"] = _nombres(x.get("frente_a"), f"{base}.frente_a", f"Las entidades del pronunciamiento {n}", h)
        salida.append(item)
    return salida


def _confirmacion(v: Any, h: _Hallazgos) -> dict[str, Any] | None:
    if v is None:
        return None
    if not isinstance(v, dict):
        h.append(("confirmacion", "La confirmación de la decisión no es válida."))
        return None
    confirmacion: dict[str, Any] = {}
    en_lo_demas = _booleano(v.get("en_lo_demas"), "confirmacion.en_lo_demas", "Confirmar en lo demás", h)
    if en_lo_demas is not None:
        confirmacion["en_lo_demas"] = en_lo_demas
    puntos = []
    for i, x in enumerate(_lista(v.get("puntos"), "confirmacion.puntos", "Los puntos confirmados", h)):
        texto = _texto(x, f"confirmacion.puntos.{i}", f"El punto confirmado {i + 1}", h, colapsar=True)
        puntos.append(texto if texto is not None else "")
    confirmacion["puntos"] = puntos
    return confirmacion


def _estandar(v: Any, h: _Hallazgos) -> dict[str, Any]:
    if v is None:
        return {}
    if not isinstance(v, dict):
        h.append(("numerales", "Los numerales estándar no son válidos."))
        return {}
    salida = {}
    for clave, etiqueta in (("notificar", "Notificar"), ("remitir_corte", "Remitir a la Corte")):
        valor = _booleano(v.get(clave), f"numerales.{clave}", etiqueta, h)
        if valor is not None:
            salida[clave] = valor
    return salida


def _libres(v: Any, h: _Hallazgos) -> list[str]:
    salida = []
    for i, x in enumerate(_lista(v, "numerales_libres", "Los numerales libres", h)):
        campo = f"numerales_libres.{i}"
        texto = _texto(x, campo, f"El numeral libre {i + 1}", h, colapsar=True)
        salida.append(texto if texto is not None else "")
    return salida


def _claves(v: Any, h: _Hallazgos) -> list[str]:
    salida = []
    for i, x in enumerate(_lista(v, "orden_numerales", "El orden de los numerales", h, MAX_ORDEN_NUMERALES)):
        texto = _texto(x, f"orden_numerales.{i}", f"La clave {i + 1} del orden", h, MAX_CLAVE)
        if texto is not None:
            salida.append(texto)
    return salida


def _limpiar(parcial: dict[str, Any], h: _Hallazgos) -> dict[str, Any]:
    d: dict[str, Any] = {}
    d["accion"] = _opcion(parcial.get("accion"), "accion", "La acción", ACCIONES, h) or "decidir"
    for campo, etiqueta in _TEXTOS.items():
        texto = _texto(parcial.get(campo), campo, etiqueta, h, colapsar=campo in _TEXTOS_COLAPSADOS)
        if texto is not None:
            d[campo] = texto
    for campo, etiqueta, opciones in (
        ("resultado", "El resultado", RESULTADOS),
        ("sustitutiva", "La decisión sustitutiva", SUSTITUTIVAS),
    ):
        valor = _opcion(parcial.get(campo), campo, etiqueta, opciones, h)
        if valor:
            d[campo] = valor
    causal = _opcion(parcial.get("causal"), "causal", "La causal de improcedencia", CAUSALES, h)
    if causal:
        d["causal"] = causal
    formato = _booleano(parcial.get("generar_formato"), "generar_formato", "Generar el formato", h)
    if formato is not None:
        d["generar_formato"] = formato
    for campo, etiqueta in (("fecha_fallo", "La fecha del fallo"), ("fecha_oficio", "La fecha del oficio")):
        texto = _texto(parcial.get(campo), campo, etiqueta, h, MAX_FECHA)
        if texto is not None and texto.strip():
            d[campo] = texto.strip()
    alcance = _alcance(parcial.get("alcance"), h)
    if alcance is not None:
        d["alcance"] = alcance
    d["frente_a"] = _nombres(parcial.get("frente_a"), "frente_a", "La lista «frente a»", h)
    d["pronunciamientos"] = _pronunciamientos(parcial.get("pronunciamientos"), h)
    confirmacion = _confirmacion(parcial.get("confirmacion"), h)
    if confirmacion is not None:
        d["confirmacion"] = confirmacion
    d["por_reparo"] = _reparos(parcial.get("por_reparo"), h)
    d["derechos"] = _derechos(parcial.get("derechos"), h)
    d["ordenes"] = _ordenes(parcial.get("ordenes"), h)
    d["desvincular"] = _nombres(parcial.get("desvincular"), "desvincular", "La lista de partes a desvincular", h)
    d["prevenir"] = _nombres(parcial.get("prevenir"), "prevenir", "La lista de partes a prevenir", h)
    compulsa = _compulsa(parcial.get("compulsa"), h)
    if compulsa is not None:
        d["compulsa"] = compulsa
    d["numerales"] = _estandar(parcial.get("numerales"), h)
    d["numerales_libres"] = _libres(parcial.get("numerales_libres"), h)
    d["orden_numerales"] = _claves(parcial.get("orden_numerales"), h)
    return d


_CAMPO_POR_ERROR = (
    ("Para rehacer", "instruccion"),
    ("Falta el resultado", "resultado"),
    ("Falta la decisión sustitutiva", "sustitutiva"),
    ("Falta el eje", "eje"),
    ("Si se ampara", "ordenes"),
    ("Al amparar, deje", "derechos"),
    ("Con «Negar el amparo»", "derechos"),
    ("Con un alcance parcial", "alcance.en_cuanto"),
    ("Con «Confirmar» se confirma toda", "resultado"),
    ("Con «Revocar» toda la sentencia", "confirmacion"),
    ("Hay varios pronunciamientos", "pronunciamientos"),
    ("Clave de numeral inválida", "orden_numerales"),
    ("Decidido por", "decidido_por"),
    ("Con «Confirmar» la impugnación", "por_reparo"),
    ("Con «Revocar» la impugnación", "por_reparo"),
)


_PLAZO_DE_ORDEN = re.compile(r"^El plazo de la orden (\d+)\b")
_SENTIDO_DE_PRONUNCIAMIENTO = re.compile(r"^El pronunciamiento (\d+) no indica qué se decide")
_ENTIDAD_REPETIDA = re.compile(r" aparece en más de un pronunciamiento\.$")
_MISMO_TERMINO_DE_ORDEN = re.compile(r"^«Mismo término» de la orden (\d+)\b")


def _campos_del_error(mensaje: str, dec: Decision) -> list[str]:
    if mensaje == MSG_LIBRE_VACIO:
        return [f"numerales_libres.{i}" for i, t in enumerate(dec.numerales_libres) if not t.strip()]
    if mensaje == MSG_PUNTO_VACIO:
        return [f"confirmacion.puntos.{i}" for i, t in enumerate(dec.confirmacion.puntos) if not t.strip()]
    if (m := _SENTIDO_DE_PRONUNCIAMIENTO.match(mensaje)):
        return [f"pronunciamientos.{int(m.group(1)) - 1}.sentido"]
    if _ENTIDAD_REPETIDA.search(mensaje):
        return ["pronunciamientos"]
    if (m := _PLAZO_DE_ORDEN.match(mensaje)):
        return [f"ordenes.{int(m.group(1)) - 1}.plazo.n"]
    for campo, motivo in dec.errores_de_fechas():
        if mensaje == motivo:
            return [campo]
    if (m := _MISMO_TERMINO_DE_ORDEN.match(mensaje)):
        return [f"ordenes.{int(m.group(1)) - 1}.mismo_termino"]
    for prefijo, campo in _CAMPO_POR_ERROR:
        if mensaje.startswith(prefijo):
            return [campo]
    return ["decision"]


def _faltantes(dec: Decision, hallazgos: _Hallazgos) -> list[tuple[str, str]]:
    faltantes = list(hallazgos)
    campos = {c for c, _ in hallazgos}
    for mensaje in dec.errores():
        for campo in _campos_del_error(mensaje, dec):
            if campo not in campos:
                faltantes.append((campo, mensaje))
    unicos = dict.fromkeys(faltantes)
    return sorted(unicos, key=lambda f: _ORDEN_CAMPOS.get(f[0].split(".")[0], len(_ORDEN_CAMPOS)))


def vista_error(mensaje: str) -> dict[str, Any]:
    return {
        "numerales": [],
        "faltantes": [],
        "errores": [mensaje],
        "advertencias": [],
        "encabezado": "",
        "fecha_fallo": "",
        "fecha_por_defecto": False,
    }


def _evaluar(parcial: dict[str, Any]) -> tuple[Decision, _Hallazgos]:
    hallazgos: _Hallazgos = []
    dec = Decision.model_validate(_limpiar(parcial, hallazgos))
    return dec, _faltantes(dec, hallazgos)


MSG_SIN_ACCION = "Falta indicar la acción de la decisión: decidir, rehacer_apertura o rehacer_consideraciones."
MSG_FORMATO = "La decisión no tiene el formato esperado."


def faltantes_de(parcial: Any) -> list[dict[str, str]]:
    """Lo que impide aceptar la decisión: los faltantes de la vista previa más lo que solo el grafo rechazaría."""
    if not isinstance(parcial, dict):
        return [{"campo": "decision", "mensaje": "La decisión debe ser un objeto."}]
    try:
        _, faltantes = _evaluar(parcial)
        if parcial.get("accion") not in ACCIONES and not any(c == "accion" for c, _ in faltantes):
            faltantes.append(("accion", MSG_SIN_ACCION))  # _limpiar asume «decidir» para que la vista funcione a medias
        if not faltantes:
            # Lo que verá el grafo: ``api.decidir`` normaliza el cuerpo y ``nodo_decision`` corre ``errores()`` sobre el modelo
            # sin la limpieza de la vista (que recorta fechas y descarta valores). Aquí se repite exactamente eso.
            crudo = Decision.model_validate(normalizar_decision(parcial))
            faltantes = [(c, m) for m in crudo.errores() for c in _campos_del_error(m, crudo)]
    except Exception:
        # La ruta de la vista previa (``rutas_decision.vista_decision``) también atrapa todo: una decisión que revienta
        # la limpieza no es una decisión aplicable, y un 500 con traza no le sirve al juez.
        log.warning("La decisión no se pudo evaluar", exc_info=True)
        return [{"campo": "decision", "mensaje": MSG_FORMATO}]
    return [{"campo": c, "mensaje": m} for c, m in faltantes]


def decision_vista(parcial: Any, md: Metadatos, hoy: date | None = None) -> dict[str, Any]:
    if not isinstance(parcial, dict):
        return vista_error("La decisión debe ser un objeto.")
    dec, faltantes = _evaluar(parcial)
    return {
        "numerales": [
            {"clave": n.clave, "texto": n.texto, "negritas": list(n.negritas)} for n in formulas.numerales(dec, md)
        ],
        "faltantes": [{"campo": c, "mensaje": m} for c, m in faltantes],
        "errores": list(dict.fromkeys(m for _, m in faltantes)),
        "advertencias": [
            *({"campo": c, "mensaje": m} for m in dec.advertencias() for c in _campos_del_error(m, dec)),
            *({"campo": c, "mensaje": m} for c, m in dec.advertencias_de_fechas(md, hoy or termino.hoy())),
        ],
        "encabezado": formulas.encabezado_decision(dec),
        "fecha_fallo": dec.fecha_fallo or (hoy or termino.hoy()).isoformat(),
        "fecha_por_defecto": dec.fecha_fallo is None,
    }


def _vacio(valor: Any) -> bool:
    return valor in (None, "", []) or valor == Fechas()


def _rellenar(md: Metadatos, otro: Metadatos) -> Metadatos:
    faltan = {
        campo: getattr(otro, campo)
        for campo in Metadatos.model_fields
        if _vacio(getattr(md, campo)) and not _vacio(getattr(otro, campo))
    }
    return md.model_copy(update=faltan)


def _validar_md(crudo: Any) -> Metadatos | None:
    if not isinstance(crudo, dict):
        return None
    try:
        return Metadatos.model_validate(crudo)
    except ValidationError:
        return None


def _dic(valor: Any) -> dict[str, Any]:
    return valor if isinstance(valor, dict) else {}


def _md_de_valores(valores: dict[str, Any]) -> Metadatos | None:
    md: Metadatos | None = None
    for crudo in (
        valores.get("metadatos"),
        _dic(valores.get("ingesta")).get("metadatos"),
        _dic(valores.get("apertura")).get("metadatos"),
    ):
        otro = _validar_md(crudo)
        if otro is not None:
            md = otro if md is None else _rellenar(md, otro)
    return md


def _desde_hilo(caso_dir: Path) -> Metadatos | None:
    ruta = caso_dir / "hilo.sqlite"
    if not ruta.is_file():
        return None
    from langgraph.checkpoint.sqlite import SqliteSaver
    from tutela2 import hilos

    conexion = sqlite3.connect(ruta, timeout=ESPERA_SQLITE_S, check_same_thread=False)
    try:
        lector = SqliteSaver(conexion)
        punto = lector.get_tuple(hilos.configuracion(lector, caso_dir))
    finally:
        conexion.close()
    if punto is None:
        return None
    return _md_de_valores(_dic(punto.checkpoint.get("channel_values")))


def _desde_caso_json(caso_dir: Path) -> Metadatos | None:
    try:
        crudo = json.loads((caso_dir / "caso.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _validar_md(_dic(crudo).get("metadatos"))


_CACHE: OrderedDict[str, tuple[tuple, Metadatos]] = OrderedDict()
_CERROJO = threading.Lock()


def _firma(caso_dir: Path) -> tuple:
    firma = []
    for nombre in ("caso.json", "hilo.sqlite", "hilo.sqlite-wal"):
        try:
            info = (caso_dir / nombre).stat()
        except OSError:
            firma.append(None)
        else:
            firma.append((info.st_mtime_ns, info.st_size))
    return tuple(firma)


def metadatos_del_caso(caso_dir: str | Path) -> Metadatos:
    caso_dir = Path(caso_dir).resolve()
    clave = str(caso_dir)
    firma = _firma(caso_dir)
    with _CERROJO:
        acierto = _CACHE.get(clave)
        if acierto is not None and acierto[0] == firma:
            _CACHE.move_to_end(clave)
            return acierto[1]
    estable = True
    md: Metadatos | None = None
    try:
        md = _desde_hilo(caso_dir)
    except (sqlite3.Error, OSError):
        log.warning("No se pudo leer el hilo de %s; se usan los metadatos de la ingesta.", caso_dir.name, exc_info=True)
        estable = False
    except Exception:
        log.exception("El hilo de %s no se pudo interpretar; se usan los metadatos de la ingesta.", caso_dir.name)
    if md is None:
        md = _desde_caso_json(caso_dir)
    if md is None:
        md = Metadatos()
    if estable:
        with _CERROJO:
            _CACHE[clave] = (firma, md)
            _CACHE.move_to_end(clave)
            while len(_CACHE) > CACHE_MAX:
                _CACHE.popitem(last=False)
    return md
