"""Agencia oficiosa (#265): quien presentó la tutela actúa por otra persona y el amparo es de la titular de los derechos.

El despacho la confirma en Documentos (auto.json guarda al agente, su calidad y, en «accionante», a la titular); nada se
aplica por lo que lea el código. Con la agencia confirmada ``Metadatos.accionante`` es la titular, así que el amparo, las
órdenes y la identificación del RESUELVE siguen siendo los de «el accionante»; solo los encabezados nombran también al agente.
"""

from __future__ import annotations

import re
from typing import Literal

from tutela2 import lectura
from tutela2.citas import normalizar_texto
from tutela2.models import Ingesta, Metadatos

MARCA = "«Agencia oficiosa» (Datos del auto)"
VENTANA_DEL_NOMBRE = 120
_NUMERO = re.compile(r"(?<![\w.])(?:\d{1,3}(?:\.\d{3})+|\d{6,})(?![\w])")


def es_alerta_de_deteccion(alerta: str) -> bool:
    return MARCA in alerta


def alerta_de_varios_accionantes(documento: str, nombres: list[str]) -> str:
    return (
        f"{documento}: hay varios accionantes ({'; '.join(nombres)}), posible agencia oficiosa; se usó el primero ({nombres[0]}). "
        f"Si una de ellas actúa como agente oficiosa de otra, indíquelo en {MARCA} en vez de escribirla en «Accionante»."
    )


def alerta_del_escrito(documento: str) -> str:
    return (
        f"{documento}: el texto dice que quien presenta la tutela actúa como agente oficioso. Si actúa por otra persona, indíquelo en "
        f"{MARCA} y escriba allí a la titular de los derechos; mientras no lo confirme, el amparo saldrá a nombre del accionante leído."
    )


def calidad(genero: str | None) -> str:
    return "agente oficiosa" if genero == "f" else "agente oficioso"


def misma_persona(a: str | None, b: str | None) -> bool:
    return normalizar_texto(a or "", False) == normalizar_texto(b or "", False)


def confirmada(md: Metadatos) -> bool:
    return bool((md.agente_oficioso or "").strip() and (md.accionante or "").strip())


def con_agente(accionante: str | None, agente: str | None, genero: str | None) -> str | None:
    """«AGENTE, como agente oficiosa de TITULAR» para los encabezados; sin agente, el accionante tal cual."""
    if not (agente or "").strip() or not (accionante or "").strip():
        return accionante
    return f"{agente.strip()}, como {calidad(genero)} de {accionante.strip()}"


def parte_actora(md: Metadatos) -> str | None:
    return con_agente(md.accionante, md.agente_oficioso, md.agente_oficioso_genero) if confirmada(md) else md.accionante


def alerta_confirmada(md: Metadatos) -> str:
    return (
        f"Agencia oficiosa confirmada en Documentos: {md.agente_oficioso} actúa como {calidad(md.agente_oficioso_genero)} de {md.accionante}. "
        f"El amparo, las órdenes y la identificación del RESUELVE son de {md.accionante}; revise el tratamiento y la identificación antes de firmar."
    )


def pendiente_de_firma(md: Metadatos) -> str:
    return (
        f"Agencia oficiosa: {md.agente_oficioso} actúa como {calidad(md.agente_oficioso_genero)} de {md.accionante}. "
        f"El encabezado, el auto, el oficio y el correo de notificación nombran a ambas; el RESUELVE ampara a {md.accionante}. "
        "Verifique que el tratamiento y la identificación del RESUELVE sean los de la titular y no los de quien actúa por ella."
    )


def instrucciones_para_el_modelo(md: Metadatos, nodo: Literal["apertura", "caso_concreto"]) -> str:
    agente, titular = md.agente_oficioso, md.accionante
    comun = (
        f"El despacho confirmó que {agente} presentó esta tutela como {calidad(md.agente_oficioso_genero)} de {titular}. "
        f"{titular} es quien tiene los derechos y es el accionante de este fallo; {agente} actúa por ella y no es la accionante."
    )
    if nodo == "caso_concreto":
        return f"{comun}\nRefiérete a {titular} como la persona cuyos derechos se resuelven; menciona a {agente} solo como quien actuó en su nombre."
    return (
        f"{comun}\n"
        f"- En los antecedentes cuenta que la acción la presentó {agente} en nombre de {titular}, y atribuye a {titular} los hechos, los derechos y las pretensiones.\n"
        f"- `accionante` es {titular}. `accionante_tratamiento` y `accionante_identificacion` son los de {titular}, nunca los de {agente}: "
        f"la cédula de {agente} no puede ir en `accionante_identificacion`. Si el expediente no trae la identificación de {titular}, déjala vacía.\n"
        f"- `impugnante` e `impugnantes` nombran a quien impugnó tal como consta; si fue {agente}, con su calidad de agente oficioso de {titular}."
    )


def _normalizado(texto: str) -> str:
    return normalizar_texto(_NUMERO.sub(lambda m: re.sub(r"\D", "", m.group()), texto), False)


def _cercania(posiciones: list[int], donde: int) -> int | None:
    distancias = [abs(p - donde) for p in posiciones if abs(p - donde) <= VENTANA_DEL_NOMBRE]
    return min(distancias) if distancias else None


def _atribucion(numero: str, ing: Ingesta, titular: re.Pattern[str], agente: re.Pattern[str]) -> set[str]:
    vistas: set[str] = set()
    for texto in ing.textos_visibles():
        norm = _normalizado(texto)
        for aparicion in re.finditer(rf"(?<!\d){numero}(?!\d)", norm):
            de_titular = _cercania([m.start() for m in titular.finditer(norm)], aparicion.start())
            de_agente = _cercania([m.start() for m in agente.finditer(norm)], aparicion.start())
            if de_agente is not None and (de_titular is None or de_agente <= de_titular):
                vistas.add("agente")
            elif de_titular is not None:
                vistas.add("titular")
    return vistas


def identificacion_de_la_titular(md: Metadatos, ing: Ingesta) -> tuple[Metadatos, list[str]]:
    """Con agencia oficiosa el RESUELVE imprime la identificación de la titular: la que el modelo leyó se conserva solo si su
    número consta en los documentos junto al nombre de la titular y no junto al del agente; si no, no se imprime."""
    ident = (md.accionante_identificacion or "").strip()
    numeros = {re.sub(r"\D", "", m.group()) for m in _NUMERO.finditer(ident)}
    if not confirmada(md) or not numeros:
        return md, []
    titular, agente = lectura.patron_de_nombre(md.accionante or ""), lectura.patron_de_nombre(md.agente_oficioso or "")
    if titular is None or agente is None:
        motivo = "no se pudo comprobar de quién es"
    else:
        vistas = {v for n in numeros for v in _atribucion(n, ing, titular, agente)}
        if vistas == {"titular"}:
            return md, []
        motivo = "consta junto al nombre de quien actúa como agente oficioso" if "agente" in vistas else "no consta en los documentos junto al nombre de la titular"
    aviso = (
        f"Agencia oficiosa: no se imprimió la identificación «{ident}» de {md.accionante} en el RESUELVE porque {motivo}. "
        "Si corresponde a la titular, agréguela a mano en el .docx."
    )
    return md.model_copy(update={"accionante_identificacion": None}), [aviso]
