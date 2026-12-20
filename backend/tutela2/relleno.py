"""Marcadores de relleno y de control que un modelo puede dejar en un texto del fallo (#270).

Un modelo a veces cierra un párrafo con un identificador que no es parte del texto («…a la luz de los reparos.
ARREGLO_PLACEHOLDER_NO_USAR»). Nada del repositorio lo contiene: lo escribe el modelo. Este módulo lo reconoce sin importar
de dónde venga, con un patrón conservador, y ofrece las tres respuestas que usan el grafo y el ensamblaje:

* ``hallar``: qué marcadores trae un texto, para bloquear el nodo y repetirlo con el marcador exacto;
* ``quitar``: la última salida, cuando ya no hay otra llamada que pueda arreglarlo: el texto sin el marcador;
* ``proteger``: la red de seguridad al generar los documentos, que cambia el marcador por una marca ⟦FALTA: …⟧.

Qué cuenta como marcador (lo demás nunca se toca):

* palabras en mayúscula unidas por guiones bajos si alguna es de relleno o de control (NO_USAR, TEXTO_AQUI,
  ARREGLO_PLACEHOLDER_NO_USAR) o, en lo que acaba de escribir el modelo, si son tres o más (FECHA_DE_LA_SENTENCIA); las siglas
  con un solo guion bajo (ARL_EPS) no lo son;
* PLACEHOLDER (en cualquier caja), lorem ipsum, TODO/TBD/FIXME usados como marca (entre corchetes, con dos puntos o solos al
  final de una oración; la palabra «todo» y un «TODO EL…» en mayúsculas no cuentan) y XXX suelto (menos como número romano:
  «artículo XXX»);
* restos de plantilla: {{…}}, {%…%}, ${…}, {nombre}, <<NOMBRE>>, <nombre> o <br> y [NOMBRE EN MAYÚSCULA].

Hay dos niveles. El genérico (tres trozos o más sin palabra de control) solo se aplica a la salida recién escrita por el modelo,
donde hay quien la repita; la red de seguridad de los documentos usa el estricto, porque allí llega también texto que no es
del modelo (la configuración del despacho, lo que escribe el juez) y una palabra con guiones bajos no prueba nada.

Lo que consta en los documentos del expediente (un nombre de archivo, un título citado, una sigla) es del caso, no del modelo:
un marcador que aparece tal cual en ellos no se toca. Los marcadores [[CITA:…]] y las marcas ⟦…⟧ del sistema se ignoran.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator

from pydantic import BaseModel, ValidationError

from tutela2.models import AperturaLLM, CasoConcretoLLM, ConsideracionesLLM, Ingesta, Metadatos

MARCA_EN_DOCUMENTO = "⟦FALTA: texto de relleno del modelo⟧"
"""Lo que deja la red de seguridad al generar los documentos donde había un marcador."""

FRAGMENTO_BLOQUEO = "contiene el texto de relleno"
"""Parte fija del mensaje que bloquea el nodo; graph la usa para reconocerlo y no repetir la llamada con la misma lista."""

OMITIDOS = frozenset({"id", "doc_id", "cita_literal", "fecha", "banco_id", "reparo_ids", "citas"})
"""Campos que no son texto del modelo: identificadores, el fragmento literal del expediente (ya lo comprueban las anclas) y
las citas propuestas (su fragmento viene de la sentencia y lo verifica citas)."""

_MAYUS = "A-ZÁÉÍÓÚÜÑ"
_TROZO = rf"[{_MAYUS}0-9]+"
_VOCABULARIO = frozenset(
    {
        "PLACEHOLDER", "USAR", "UTILIZAR", "BORRADOR", "RELLENO", "EJEMPLO", "INSERTAR", "COMPLETAR", "REEMPLAZAR",
        "TBD", "TODO", "FIXME", "XXX", "LOREM", "IPSUM", "DUMMY", "SAMPLE", "AQUI", "AQUÍ",
    }
)
_CONTEXTO_ROMANO = re.compile(
    r"(?i:art[íi]culo|art\.|numeral|cap[íi]tulo|t[íi]tulo|secci[óo]n|parte|tomo|siglo|libro|inciso|literal|aparte|par[áa]grafo|punto)\s+$"
)

_SERPIENTE = re.compile(rf"(?<![\w])[{_MAYUS}]{{2,}}(?:_{_TROZO})+(?![\w])")
_PLACEHOLDER = re.compile(r"(?<![\w])(?i:placeholders?)(?![\w])")
_LOREM = re.compile(r"(?<![\w])(?i:lorem(?:\s+ipsum)?|ipsum)(?![\w])")
_PENDIENTE = re.compile(
    r"(?<![\w])(?:[\[(<{]\s*(?:TODO|TBD|FIXME)\b[^\])>}\n]{0,40}[\])>}]|(?:TODO|TBD|FIXME)[ \t]*:)"
    r"|(?:^[ \t]*|(?<=[.!?:;]\s))(?P<t>(?:TODO|TBD|FIXME))(?=[ \t]*[.!?]?[ \t]*$)",
    re.MULTILINE,
)
_EQUIS = re.compile(r"(?<![\w/.\-])X{3,}(?![\w\-])")
_PLANTILLAS = (
    re.compile(r"\{\{[^{}\n]{1,80}\}\}"),
    re.compile(r"\{%[^{}\n]{1,80}%\}"),
    re.compile(r"\$\{[^{}\n]{1,60}\}"),
    re.compile(r"(?<![\w{])\{[A-Za-z_][A-Za-z0-9_.]{0,40}\}(?![\w}])"),
    re.compile(rf"<<[{_MAYUS}0-9 _.\-]{{2,60}}>>"),
    re.compile(r"(?<!<)<(?:[/!])?[A-Za-zÁÉÍÓÚÑáéíóúñ_][\wÁÉÍÓÚÑáéíóúñ]*(?:[ \t][^<>@:\n]{0,50})?/?>(?!>)"),
    re.compile(rf"\[[{_MAYUS}][{_MAYUS}0-9 _./\-]{{2,60}}\]"),
)
_MARCAS_DEL_SISTEMA = re.compile(r"\[\[[^\]]*\]\]|⟦[^⟧\n]*⟧")


@dataclass(frozen=True)
class Marca:
    texto: str
    inicio: int
    fin: int


@dataclass(frozen=True)
class Hallado:
    """Un marcador que sigue en un texto: dónde (etiqueta), cuál (marcador) y qué lo precedía (contexto)."""

    etiqueta: str
    marcador: str
    contexto: str


class Corpus:
    """Lo que consta en el expediente: el texto de cada documento y su nombre. Se arma solo si hace falta."""

    def __init__(self, textos: Iterable[str] | Callable[[], Iterable[str]] = ()):
        self._origen = textos
        self._plano: str | None = None

    @classmethod
    def de_ingesta(cls, ing: Ingesta | dict | None, tambien: Iterable[str] = ()) -> "Corpus":
        """El expediente y, además, los textos que el sistema trae de fuera y no son del modelo (``tambien``): los pasajes de las
        sentencias que inserta en el fallo."""
        extra = [t for t in tambien if t]
        if ing is None:
            return cls(extra)
        return cls(lambda: [*_textos_del_expediente(ing if isinstance(ing, Ingesta) else Ingesta.model_validate(ing)), *extra])

    def contiene(self, marcador: str) -> bool:
        if self._plano is None:
            origen = self._origen() if callable(self._origen) else self._origen
            self._plano = _plano("\n".join(origen))
        return _plano(marcador) in self._plano


def _plano(texto: str) -> str:
    return " ".join(unicodedata.normalize("NFC", texto).split())


def _textos_del_expediente(ing: Ingesta) -> Iterator[str]:
    for d in ing.documentos:
        if d.doc_id == "decision":
            continue
        yield d.nombre
        yield d.ruta
        for p in d.paginas:
            yield p.texto


def _enmascarar(texto: str) -> str:
    return _MARCAS_DEL_SISTEMA.sub(lambda m: " " * len(m.group()), texto)


def _candidatos(texto: str, generico: bool) -> Iterator[Marca]:
    for m in _SERPIENTE.finditer(texto):
        trozos = m.group().split("_")
        if _VOCABULARIO & set(trozos) or (generico and len(trozos) >= 3):
            yield Marca(m.group(), m.start(), m.end())
    for patron in (_PLACEHOLDER, _LOREM):
        for m in patron.finditer(texto):
            yield Marca(m.group(), m.start(), m.end())
    for m in _PENDIENTE.finditer(texto):
        a, b = (m.start("t"), m.end("t")) if m.group("t") else (m.start(), m.end())
        yield Marca(texto[a:b], a, b)
    for m in _EQUIS.finditer(texto):
        if len(m.group()) == 3 and _CONTEXTO_ROMANO.search(texto[max(0, m.start() - 24) : m.start()]):
            continue
        yield Marca(m.group(), m.start(), m.end())
    for patron in _PLANTILLAS:
        for m in patron.finditer(texto):
            yield Marca(m.group(), m.start(), m.end())


def buscar(texto: str, corpus: Corpus | None = None, generico: bool = True) -> list[Marca]:
    """Los marcadores del texto, en orden y sin solaparse, sin los que constan tal cual en el expediente."""
    if not texto:
        return []
    visibles: list[Marca] = []
    for marca in sorted(_candidatos(_enmascarar(texto), generico), key=lambda m: (m.inicio, -(m.fin - m.inicio))):
        if visibles and marca.inicio < visibles[-1].fin:
            continue
        visibles.append(marca)
    if corpus is None or not visibles:
        return visibles
    return [m for m in visibles if not corpus.contiene(m.texto)]


def reemplazar(texto: str, marcas: list[Marca], por: str | None = None) -> str:
    """El texto sin los marcadores (por=None, ordenando lo que queda alrededor) o con `por` en su lugar."""
    if not marcas:
        return texto
    if por is not None:
        for marca in reversed(marcas):
            texto = texto[: marca.inicio] + por + texto[marca.fin :]
        return texto
    for marca in reversed(marcas):
        antes, despues = texto[: marca.inicio], texto[marca.fin :]
        antes = antes.rstrip(" \t")
        if antes[-1:] in ("«", "(", '"', "“", "[") and despues[:1] in ("»", ")", '"', "”", "]"):
            antes, despues = antes[:-1].rstrip(" \t"), despues[1:]
        if antes[-1:] in (".", ";", ":", "!", "?", "…"):
            despues = re.sub(r"^[ \t]*[.,;:]+", "", despues)
        resto = despues.lstrip(" \t")
        if antes[-1:] in ("", "\n") and resto[:1] in ("", "\n"):
            despues = resto[1:]
        elif resto[:1] in ("", "\n") and antes[-1:] in (",", ";", ":"):
            antes = antes[:-1] + "."
        texto = antes + despues
    texto = re.sub(r"[ \t]{2,}", " ", texto)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


_CITA = re.compile(r"\[\[CITA:\s*([^\]\s]+)\s*\]\]")


def _contexto(texto: str, marca: Marca) -> str:
    antes = " ".join(_CITA.sub(r"[\1]", texto[: marca.inicio]).split())
    if antes:
        return "…" + antes[-70:].split(" ", 1)[1] if len(antes) > 70 and " " in antes[-70:] else antes[-70:]
    despues = " ".join(_CITA.sub(r"[\1]", texto[marca.fin :]).split())
    return despues[:70].rsplit(" ", 1)[0] + "…" if len(despues) > 70 else despues


_NOMBRES = {
    "problema_juridico": "problema jurídico",
    "conclusion": "conclusión",
    "antecedentes_hechos": "antecedentes",
    "sentencia_impugnada": "sentencia impugnada",
    "impugnacion": "impugnación",
    "titulo": "título",
    "sintesis": "síntesis",
}
_ELEMENTOS = {
    "parrafos": "párrafo",
    "bloques": "bloque",
    "contestaciones": "contestación",
    "reparos": "reparo",
    "cronologia": "cronología, evento",
    "pruebas_nuevas_2a": "pruebas nuevas, ítem",
}


def etiqueta(prefijo: str, ruta: tuple) -> str:
    partes = [prefijo]
    i = 0
    while i < len(ruta):
        clave = ruta[i]
        if isinstance(clave, str) and clave in _ELEMENTOS and i + 1 < len(ruta) and isinstance(ruta[i + 1], int):
            partes.append(f"{_ELEMENTOS[clave]} {ruta[i + 1] + 1}")
            i += 2
            if i < len(ruta) and ruta[i] == "texto":
                i += 1
            continue
        if clave != "texto":
            partes.append(_NOMBRES.get(clave, clave) if isinstance(clave, str) else str(clave + 1))
        i += 1
    return ", ".join(partes)


def _hojas(valor: Any, omitir: frozenset[str], ruta: tuple = ()) -> Iterator[tuple[tuple, str]]:
    if isinstance(valor, str):
        yield ruta, valor
    elif isinstance(valor, dict):
        for clave, hijo in valor.items():
            if clave not in omitir:
                yield from _hojas(hijo, omitir, (*ruta, clave))
    elif isinstance(valor, (list, tuple)):
        for i, hijo in enumerate(valor):
            yield from _hojas(hijo, omitir, (*ruta, i))


def _mapear(valor: Any, omitir: frozenset[str], cambiar: Callable[[str], str]) -> Any:
    if isinstance(valor, str):
        return cambiar(valor)
    if isinstance(valor, dict):
        return {k: (v if k in omitir else _mapear(v, omitir, cambiar)) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        nuevos = [_mapear(v, omitir, cambiar) for v in valor]
        return [n for v, n in zip(valor, nuevos) if not (isinstance(v, str) and v.strip() and not n.strip())]
    return valor


def hallar(
    modelo: BaseModel, corpus: Corpus | None, prefijo: str, omitir: frozenset[str] = OMITIDOS, generico: bool = True
) -> list[Hallado]:
    """Los marcadores de todo el texto que escribió el modelo en `modelo`, cada uno con su lugar y lo que lo precedía."""
    hallados: list[Hallado] = []
    for ruta, texto in _hojas(modelo.model_dump(mode="json"), omitir):
        for marca in buscar(texto, corpus, generico):
            hallados.append(Hallado(etiqueta(prefijo, ruta), marca.texto, _contexto(texto, marca)))
    return hallados


def quitar(
    modelo: BaseModel, corpus: Corpus | None, por: str | None = None, omitir: frozenset[str] = OMITIDOS, generico: bool = True
) -> BaseModel:
    """El mismo modelo sin los marcadores (o con `por` en su lugar); el mismo objeto si no había ninguno."""

    def cambiar(texto: str) -> str:
        return reemplazar(texto, buscar(texto, corpus, generico), por)

    datos = modelo.model_dump(mode="json")
    nuevos = _mapear(datos, omitir, cambiar)
    return modelo if nuevos == datos else type(modelo).model_validate(nuevos)


def proteger(modelo: BaseModel | None, corpus: Corpus | None) -> BaseModel | None:
    """Red de seguridad al generar los documentos: cada marcador pasa a ser una marca ⟦FALTA⟧ que el documento resalta."""
    return None if modelo is None else quitar(modelo, corpus, por=MARCA_EN_DOCUMENTO, generico=False)


_PIEZAS_DEL_ESTADO = (
    ("apertura", "apertura", AperturaLLM, OMITIDOS | {"metadatos"}),
    ("consideraciones", "consideraciones", ConsideracionesLLM, OMITIDOS),
    ("caso", "caso concreto", CasoConcretoLLM, OMITIDOS),
    ("metadatos", "metadatos", Metadatos, OMITIDOS),
)


def hallar_en_estado(estado: dict, corpus: Corpus | None) -> list[Hallado]:
    """Los marcadores que trae el texto del modelo guardado en el estado del caso (apertura, consideraciones, caso concreto
    y metadatos, incluidos los que el modelo leyó en la apertura)."""
    hallados: list[Hallado] = []
    for clave, prefijo, clase, omitir in _PIEZAS_DEL_ESTADO:
        if not estado.get(clave):
            continue
        try:
            hallados += hallar(clase.model_validate(estado[clave]), corpus, prefijo, omitir, generico=False)
        except ValidationError:
            continue
    if estado.get("apertura"):
        try:
            hallados += hallar(AperturaLLM.model_validate(estado["apertura"]).metadatos, corpus, "metadatos", generico=False)
        except ValidationError:
            pass
    return hallados


def _agrupar(hallados: list[Hallado]) -> dict[str, list[str]]:
    por_lugar: dict[str, list[str]] = {}
    for h in hallados:
        marcadores = por_lugar.setdefault(h.etiqueta, [])
        if h.marcador not in marcadores:
            marcadores.append(h.marcador)
    return por_lugar


def _citar(marcadores: list[str]) -> str:
    return ", ".join(f"«{m}»" for m in marcadores)


def bloqueos(hallados: list[Hallado]) -> list[str]:
    """Un error bloqueante por lugar, con el marcador exacto: es lo que el modelo recibe al repetir el nodo."""
    return [
        f"BLOQUEA: {lugar}: {FRAGMENTO_BLOQUEO} {_citar(marcadores)}, un marcador de relleno o de control que el modelo "
        "escribió y no forma parte del fallo. Escriba el texto sin él, y sin ningún otro marcador equivalente."
        for lugar, marcadores in _agrupar(hallados).items()
    ]


def avisos_de_lo_quitado(hallados: list[Hallado]) -> list[str]:
    """Lo que se quitó, dicho al juez con el marcador y lo que lo precedía, para que compruebe que el texto sigue completo."""
    vistos: set[tuple[str, str]] = set()
    avisos = []
    for h in hallados:
        if (h.etiqueta, h.marcador) in vistos:
            continue
        vistos.add((h.etiqueta, h.marcador))
        avisos.append(
            f"ALERTA: Se quitó el texto de relleno «{h.marcador}» en {h.etiqueta} (decía: «{h.contexto} {h.marcador}»). Lo escribió "
            "el modelo y no forma parte del fallo. Compruebe que el texto siga completo y se lea bien antes de firmar."
        )
    return avisos


def es_bloqueo(mensaje: str) -> bool:
    return mensaje.startswith("BLOQUEA: ") and FRAGMENTO_BLOQUEO in mensaje


def pendientes_de_documentos(hallados: list[Hallado]) -> list[str]:
    """Líneas de pendientes cuando la red de seguridad encuentra marcadores al generar los documentos."""
    return [
        f"Texto de relleno del modelo reemplazado por una marca ⟦FALTA⟧ al generar los documentos: {_citar(marcadores)} en {lugar}. "
        "Revise ese pasaje antes de firmar."
        for lugar, marcadores in _agrupar(hallados).items()
    ]


def marcadores_en_texto(texto: str, corpus: Corpus | None) -> list[str]:
    """Los marcadores que quedan a la vista en el texto de un documento ya generado (fuera de las marcas ⟦…⟧)."""
    return list(dict.fromkeys(m.texto for m in buscar(texto, corpus, generico=False)))
