"""Los nombres de las partes sin los marcadores que el sistema de reparto escribe en la fila del acta (#266).

El acta de reparto lista a cada parte con un tipo de documento y un número («CÉDULA DE CIUDADANIA 12345678», «NIT 900000001»).
Cuando la parte no tiene documento el sistema escribe «SIN DOCUMENTO» y, si el registro viene de una migración, «MIGRA» y un
código «SD» de trece dígitos: «SIN DOCUMENTO- MIGRA SD0000990108625 NOMBRE DE LA EMPRESA». Si la lectura de la tabla no separa esas
celdas, el marcador queda dentro del nombre y llega al encabezado del fallo, al auto, al oficio y a los correos.

Qué se quita, y nada más (la lista es cerrada a propósito: un nombre legítimo con palabras parecidas no se toca):

* Al comienzo del nombre, en cadena y en cualquier orden: ``SIN DOCUMENTO`` con su guion o dos puntos; ``MIGRA`` (la palabra
  entera, y solo si va tras ``SIN DOCUMENTO`` o un código ``SD``, o delante de uno); un código ``SD`` (cinco o más dígitos tras
  ``SIN DOCUMENTO`` o ``MIGRA``; diez o más en cualquier posición de la cadena); un número de identificación de seis o más dígitos,
  con puntos y dígito de verificación («43.999.101», «900.000.412-0»); y un rótulo de documento (NIT, C.C., C.E., cédula de
  ciudadanía o de extranjería, pasaporte) cuando lo sigue uno de esos números.
* En cualquier lugar: un código ``SD`` con diez o más dígitos, que no es una palabra ni forma parte de ningún nombre.

No se quitan palabras sueltas que también son nombres («Migraciones Colombia», «Sindicato…», «Sin Fronteras», «Documentos
Seguros», «SD Ingeniería», «NIT Soluciones», «3M Colombia», «MIGRA S.A.S.»): el marcador tiene que ser el marcador completo.
Un nombre que no trae marcadores se devuelve idéntico, sin siquiera normalizar los espacios. Si solo quedaban marcadores, el
resultado es la cadena vacía: no hay nombre que leer.
"""

from __future__ import annotations

import re
from typing import Any

_LETRA = "A-Za-zÁÉÍÓÚÜÑáéíóúüñ"
_FIN_DE_PALABRA = rf"(?![\d{_LETRA}])"
_SEPARADOR = r"[\s\-–—:]*"

_NUMERO = r"(?:\d{1,3}(?:\.\d{3}){2,}|\d{3}\.\d{3}|\d{6,})(?:\s?-\s?\d)?(?!\d)"
_ROTULO = (
    r"(?:NIT|N\.I\.T\.|C\.\s?C\.|C\.\s?E\.|CC|CE|C[ÉE]DULA(?:\s+DE\s+(?:CIUDADAN[ÍI]A|EXTRANJER[ÍI]A))?|PASAPORTE)"
    rf"{_FIN_DE_PALABRA}"
)

_SIN_DOCUMENTO = re.compile(rf"SIN\s+DOCUMENTO{_FIN_DE_PALABRA}{_SEPARADOR}", re.I)
_MIGRA = re.compile(rf"MIGRA{_FIN_DE_PALABRA}{_SEPARADOR}", re.I)
_CODIGO_SD_EN_CADENA = re.compile(rf"SD\d{{5,}}(?!\d){_SEPARADOR}", re.I)
_CODIGO_SD_DIEZ_EN_CADENA = re.compile(rf"SD\d{{10,}}(?!\d){_SEPARADOR}", re.I)
_CODIGO_SD_DIEZ = re.compile(rf"(?<![\d{_LETRA}])SD\d{{10,}}(?!\d)", re.I)
_IDENTIFICACION_ROTULADA = re.compile(rf"{_ROTULO}\s*(?:N[o°º]\.?\s*)?[:#]?\s*{_NUMERO}{_SEPARADOR}", re.I)
_IDENTIFICACION = re.compile(rf"{_NUMERO}{_SEPARADOR}")
_SEPARADORES_DE_BORDE = " \t-–—:;,"


def limpiar_nombre(nombre: str) -> str:
    """El nombre sin los marcadores del sistema de reparto; el mismo texto si no traía ninguno."""
    resto = nombre.lstrip()
    quitado = False
    marcado = False
    while resto:
        if m := _SIN_DOCUMENTO.match(resto):
            marcado = True
        elif (m := _MIGRA.match(resto)) and (marcado or _CODIGO_SD_EN_CADENA.match(resto, m.end())):
            marcado = True
        elif (m := _CODIGO_SD_DIEZ_EN_CADENA.match(resto)) or (marcado and (m := _CODIGO_SD_EN_CADENA.match(resto))):
            marcado = True
        elif (m := _IDENTIFICACION_ROTULADA.match(resto)) or (m := _IDENTIFICACION.match(resto)):
            pass
        else:
            break
        resto, quitado = resto[m.end() :], True
    sueltos = _CODIGO_SD_DIEZ.sub(" ", resto)
    if not quitado and sueltos == resto:
        return nombre
    return " ".join(sueltos.split()).strip(_SEPARADORES_DE_BORDE)


def limpiar_nombres(nombres: list[str]) -> list[str]:
    """La lista sin marcadores, sin los nombres que solo eran marcadores y sin repetidos que la limpieza haya igualado."""
    if not all(isinstance(n, str) for n in nombres):
        return nombres
    limpios = [limpiar_nombre(n) for n in nombres]
    if limpios == nombres:
        return nombres
    return list(dict.fromkeys(n for n in limpios if n))


def limpiar_lista_con_punto_y_coma(texto: str) -> str:
    """El campo «Accionada» del auto: nombres separados por «;», cada uno sin marcadores."""
    if not isinstance(texto, str):
        return texto
    partes = texto.split(";")
    limpias = [limpiar_nombre(p) if p.strip() else p for p in partes]
    if limpias == partes:
        return texto
    return "; ".join(p.strip() for p in limpias if p.strip())


CAMPOS_DE_UN_NOMBRE = ("accionante", "agente_oficioso")
CAMPOS_DE_VARIOS_NOMBRES = ("accionadas", "vinculadas", "accionantes")


def limpiar_campo(valor: Any) -> Any:
    """Un campo de metadatos que es un nombre (o una lista de nombres), de cualquier origen: texto, lista o lo que no se reconozca."""
    if isinstance(valor, str):
        return limpiar_nombre(valor)
    if isinstance(valor, list):
        return limpiar_nombres(valor)
    return valor


def limpiar_metadatos(md: Any) -> Any:
    """Una copia de los metadatos crudos (un diccionario del estado o de caso.json) con los nombres de las partes sin marcadores.

    Lo que no es un diccionario se devuelve tal cual: se usa al leer estados que pueden venir incompletos o dañados."""
    if not isinstance(md, dict):
        return md
    cambios = {c: limpiar_campo(md[c]) for c in (*CAMPOS_DE_UN_NOMBRE, *CAMPOS_DE_VARIOS_NOMBRES) if c in md}
    cambios = {c: v for c, v in cambios.items() if v != md[c]}
    return {**md, **cambios} if cambios else md
