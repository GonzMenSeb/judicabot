"""Las entidades del caso en los metadatos y en las contestaciones de la sección II.

Dos decisiones deterministas que no dependen de que el modelo acierte:

* ``cotejar_accionadas``: cuando el modelo lee más accionadas que las que extrajo la ingesta (el acta de reparto nombra una y la
  tutela se dirige contra tres), su lista solo se usa si contiene a todas las de la ingesta y las demás constan en el escrito de
  tutela. Una lista distinta, o con entidades que no se pueden comprobar, nunca reemplaza a la de la ingesta, y la que el usuario
  corrigió en Documentos nunca se amplía. «Contiene» admite un nombre más completo (#266): si el modelo escribe todas las palabras
  propias del de la ingesta y más («FEDERACION NACIONAL» frente a «Federación Nacional de Ejemplos - FENAEJ») y su nombre consta completo
  en el escrito de tutela, se usa el del modelo; si no consta, o si el de la ingesta es el más largo, se conserva el de la ingesta y la
  alerta nombra los dos. Si el de la ingesta solo añade un departamento o una capital («… DE MEDELLIN ANTIOQUIA» frente a «… de Medellín», #279)
  y el del modelo consta en el escrito, son la misma entidad y se conserva el de la ingesta. Un nombre sin ninguna relación con el de la ingesta (un nombre comercial anterior frente a la razón social
  actual) no se resuelve nunca por su cuenta: no hay consulta externa que lo confirme.
* ``nombrar_contestaciones``: cada contestación abre nombrando a su entidad. Si el modelo escribe «La sociedad, por medio de su
  representante legal…», el párrafo no dice de quién es.

* ``misma_lectura``: la misma comparación de nombres para los demás campos de los metadatos (el juzgado, el accionante, las vinculadas…), de modo
  que la alerta de «la ingesta extrajo X y el modelo leyó Y» solo avise cuando las dos lecturas difieren en el contenido (#294).

Los nombres se comparan por sus palabras propias, sin tildes, mayúsculas, puntuación ni forma societaria (S.A.S., S.A., LTDA…):
dos nombres son la misma entidad solo si esas palabras son exactamente las mismas. Una sigla o un nombre abreviado que no
coincide no se empareja: se prefiere no reconocerla a confundir dos entidades.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from tutela2 import apoderados, lint
from tutela2.models import AperturaLLM, Contestacion, Ingesta, MetadatosLLM

MIN_LETRAS_NOMBRE_UNICO = 6
MAX_PALABRAS_NOMBRE = 20
VENTANA_APERTURA = 30

_FORMAS_SOCIETARIAS = frozenset("sas sa ltda esp sca bic cia ltd".split())
_PALABRA = re.compile(r"[a-z0-9]+")

EXTIENDE = "extiende"
CONTENIDO = "contenido"
NO_CONSTA = "no consta"
SIN_ESCRITO = "sin escrito"
OTRA_PARTE = "otra parte"


def _nucleo(nombre: str) -> list[str]:
    """Las palabras propias del nombre, sin tildes ni mayúsculas, sin partículas, iniciales sueltas ni forma societaria."""
    plano = apoderados.plegar((nombre or "").replace(".", ""))
    return sorted(
        {
            t
            for t in _PALABRA.findall(plano)
            if (len(t) > 1 or t.isdigit()) and not apoderados.es_particula(t) and t not in _FORMAS_SOCIETARIAS
        }
    )


def misma_entidad(a: str, b: str) -> bool:
    nucleo = _nucleo(a)
    return bool(nucleo) and nucleo == _nucleo(b)


def _singular(palabra: str) -> str:
    """El singular de una palabra sin tildes ni mayúsculas, solo para compararla: «funciones» y «función» dan la misma, «municipales» y
    «municipal», «juzgados» y «juzgado». Una palabra de menos de cinco letras («dos», «tres», «seis») y un número no se tocan; un plural
    irregular que no se reconoce queda como está, y dos lecturas que difieren por él siguen avisando."""
    if len(palabra) < 5 or palabra.isdigit():
        return palabra
    if palabra.endswith("ones"):
        return palabra[:-2]
    if palabra.endswith("ces"):
        return palabra[:-3] + "z"
    if palabra.endswith("es") and palabra[-3] in "lrnd":
        return palabra[:-2]
    if palabra.endswith("s") and palabra[-2] in "aeiou":
        return palabra[:-1]
    return palabra


def _clave_de_lectura(valor: str, numero: bool) -> tuple[str, ...]:
    nucleo = _nucleo(valor)
    if not nucleo:
        return ("=" + " ".join(apoderados.plegar(valor).split()),)
    return tuple(sorted({_singular(t) for t in nucleo})) if numero else tuple(nucleo)


def misma_lectura(a: str | list[str], b: str | list[str], *, numero: bool = False) -> bool:
    """Las dos lecturas de un campo de los metadatos (la de la ingesta y la del modelo) dicen lo mismo: se comparan como los nombres de las
    entidades (``misma_entidad``: sin tildes, mayúsculas, puntuación, partículas ni forma societaria, y una lista sin importar el orden) y,
    con ``numero``, también sin el número gramatical de sus palabras («Función» y «Funciones»). Ese último paso es solo para el nombre de un
    juzgado: en el de una persona o de una entidad una «s» de más cambia el nombre («Marcos» y «Marco»).

    No empareja un nombre que sobra o falta, otro número de juzgado, otra ciudad ni otra especialidad; tampoco aplica la lista de topónimos
    de ``cotejar_accionadas``: «… de Medellín» y «… de Medellín Antioquia» son dos lecturas distintas."""
    return sorted(_clave_de_lectura(v, numero) for v in (a if isinstance(a, list) else [a])) == sorted(
        _clave_de_lectura(v, numero) for v in (b if isinstance(b, list) else [b])
    )


def _secuencia(texto: str) -> list[str]:
    """Las palabras del texto en su orden, sin tildes ni mayúsculas, sin iniciales sueltas ni forma societaria."""
    plano = apoderados.plegar((texto or "").replace(".", ""))
    return [t for t in _PALABRA.findall(plano) if (len(t) > 1 or t.isdigit()) and t not in _FORMAS_SOCIETARIAS]


def _consta_en(nombre: str, escrito: str) -> bool:
    """El nombre aparece completo y seguido en el escrito (con otra puntuación, tildes o forma societaria, pero con las mismas
    palabras en el mismo orden): sus palabras sueltas, repartidas entre otras entidades, no bastan."""
    palabras = _secuencia(nombre)
    if not palabras or (len(palabras) == 1 and len(palabras[0]) < MIN_LETRAS_NOMBRE_UNICO):
        return False
    return f" {' '.join(palabras)} " in f" {' '.join(_secuencia(escrito))} "


def texto_del_escrito(ing: Ingesta) -> str:
    return "\n".join(
        p.texto
        for d in ing.documentos
        if d.rol == "escrito_tutela" and not d.ruido and d.doc_id not in ing.docs_ajenos
        for p in d.paginas
        if not p.ruido and p.texto
    )


@dataclass(frozen=True)
class Parecido:
    """Un nombre de la ingesta y uno del modelo que no son iguales pero uno contiene todas las palabras propias del otro (#266, #279)."""

    ingesta: str
    modelo: str
    relacion: str
    motivo: str | None
    toponimos: bool = False
    """Las palabras de más son solo nombres de departamento o de capital («… DE MEDELLIN ANTIOQUIA» frente a «… de Medellín»)."""

    @property
    def resuelto(self) -> bool:
        """Se dan por la misma entidad: el nombre del modelo consta completo en el escrito de tutela y, si el de la ingesta es el más
        largo, lo que le sobra son solo topónimos. Cualquier otra duda (palabras de más que no son topónimos, un nombre que no consta)
        deja las dos lecturas sin emparejar."""
        return self.motivo is None and (self.relacion == EXTIENDE or self.toponimos)

    @property
    def reemplaza(self) -> bool:
        return self.resuelto and self.relacion == EXTIENDE


@dataclass(frozen=True)
class Cotejo:
    """Las accionadas de la ingesta frente a las del modelo, y lo que se decidió con ellas."""

    ingesta: list[str]
    modelo: list[str]
    lista: list[str]
    ampliada: bool
    fijada: bool
    sin_par: list[str] = field(default_factory=list)
    de_mas: list[tuple[str, str | None]] = field(default_factory=list)
    """Lo que el modelo leyó y la ingesta no, con el motivo por el que no se comprobó (None: consta en el escrito de tutela)."""
    parecidos: list[Parecido] = field(default_factory=list)
    reemplazada: bool = False

    @property
    def agregadas(self) -> list[str]:
        return self.lista[len(self.ingesta) :] if self.ampliada else []

    @property
    def reemplazos(self) -> list[Parecido]:
        return [p for p in self.parecidos if p.reemplaza] if self.reemplazada else []

    @property
    def aplicada(self) -> bool:
        """La lista del encabezado no es la de la ingesta."""
        return self.ampliada or self.reemplazada

    @property
    def con_diferencias(self) -> bool:
        """Hay algo que decirle al juez: dos escrituras de la misma entidad (o un nombre con un departamento de más) no son una diferencia."""
        return bool(self.sin_par or self.de_mas or self.reemplazada)


_TOPONIMOS_TEXTO = (
    "amazonas|antioquia|arauca|atlantico|bolivar|boyaca|caldas|caqueta|casanare|cauca|cesar|choco|cordoba|cundinamarca|guainia|guaviare|huila|"
    "la guajira|magdalena|meta|narino|norte de santander|putumayo|quindio|risaralda|san andres|providencia|santander|sucre|tolima|"
    "valle del cauca|vaupes|vichada|bogota|dc|distrito capital|medellin|barranquilla|cartagena|tunja|manizales|florencia|yopal|popayan|"
    "valledupar|quibdo|monteria|inirida|san jose del guaviare|neiva|riohacha|santa marta|villavicencio|pasto|cucuta|mocoa|armenia|"
    "pereira|bucaramanga|sincelejo|ibague|cali|mitu|puerto carreno|leticia"
)
_TOPONIMOS = tuple(tuple(t.split()) for t in _TOPONIMOS_TEXTO.split("|"))


def _solo_toponimos(nombre: str, sobrantes: set[str]) -> bool:
    """Las palabras propias ``sobrantes`` de ``nombre`` son todas parte de un nombre de departamento o de capital de Colombia (lista cerrada,
    sin tildes ni mayúsculas). Una palabra suelta que también es otra cosa («valle», «norte», «santa») solo cuenta dentro de su nombre completo."""
    palabras = _secuencia(nombre)
    cubiertas: set[str] = set()
    for toponimo in _TOPONIMOS:
        n = len(toponimo)
        for i in range(len(palabras) - n + 1):
            if tuple(palabras[i : i + n]) == toponimo:
                cubiertas.update(toponimo)
    return bool(sobrantes) and sobrantes <= cubiertas


def _relacion(ingesta: str, modelo: str) -> tuple[str, set[str]] | None:
    """Cómo se relacionan dos nombres que no son la misma entidad: el del modelo tiene todas las palabras propias del de la ingesta y
    más (EXTIENDE) o el del modelo está contenido en el de la ingesta (CONTENIDO). Con el conjunto de palabras que sobran.

    El nombre que se amplía o que está contenido no puede constar solo de nombres de departamento o de capital («DE ANTIOQUIA»,
    «Antioquia»): no tiene ninguna palabra propia de la entidad, y emparejarlo con cualquiera que lo contenga confundiría entidades."""
    a, b = set(_nucleo(ingesta)), set(_nucleo(modelo))
    if not a or not b or a == b:
        return None
    if a < b and not _solo_toponimos(ingesta, a):
        return EXTIENDE, b - a
    if b < a and not _solo_toponimos(modelo, b):
        return CONTENIDO, a - b
    return None


def _motivo(nombre: str, otras: list[str], escrito: str) -> str | None:
    """Por qué el nombre que leyó el modelo no se puede dar por comprobado (None: consta completo en el escrito de tutela)."""
    if any(misma_entidad(nombre, o) for o in otras):
        return OTRA_PARTE
    if not escrito.strip():
        return SIN_ESCRITO
    return None if _consta_en(nombre, escrito) else NO_CONSTA


def _parecidos(
    ingesta: list[str], leidas: list[str], pares: dict[int, int], otras: list[str], escrito: str
) -> list[tuple[int, int, Parecido]]:
    """Por cada nombre de la ingesta sin igual, el único nombre libre del modelo que lo contiene o está contenido en él, con sus
    posiciones en las dos listas. Si hay dos candidatos, o el candidato lo es de otro nombre de la ingesta, no se emparejan: se prefiere
    no reconocerla a confundir dos entidades."""
    usados = set(pares.values())
    candidatos: dict[int, list[tuple[int, str, set[str]]]] = {}
    for i, nombre in enumerate(ingesta):
        if i in pares:
            continue
        for j, leida in enumerate(leidas):
            relacion = None if j in usados else _relacion(nombre, leida)
            if relacion and not any(misma_entidad(leida, leidas[k]) for k, _, _ in candidatos.get(i, [])):
                candidatos.setdefault(i, []).append((j, *relacion))
    reclamados = Counter(c[0] for cs in candidatos.values() for c in cs)
    emparejados = []
    for i, cs in candidatos.items():
        if len(cs) != 1 or reclamados[cs[0][0]] != 1:
            continue
        j, relacion, sobrantes = cs[0]
        largo = ingesta[i] if relacion == CONTENIDO else leidas[j]
        emparejados.append((i, j, Parecido(ingesta[i], leidas[j], relacion, _motivo(leidas[j], otras, escrito), _solo_toponimos(largo, sobrantes))))
    return emparejados


def cotejar_accionadas(ing: Ingesta, modelo: MetadatosLLM) -> Cotejo:
    """Cotejo de dos listas de accionadas que difieren.

    Cada nombre de la ingesta se empareja con uno del modelo si son la misma entidad o si el del modelo lo amplía y consta completo
    en el escrito de tutela (se usa el del modelo, #266), o si el de la ingesta solo añade un departamento o una capital al del modelo
    y este consta en el escrito (se conserva el de la ingesta, #279). ``ampliada`` solo si todos los de la ingesta quedaron emparejados y cada
    entidad de más del modelo consta en el escrito de tutela y no es el accionante ni una vinculada; si el usuario corrigió la lista en
    Documentos no se amplía ni se reemplaza nunca.
    """
    md = ing.metadatos
    ingesta = list(md.accionadas)
    leidas = list(modelo.accionadas)
    pares: dict[int, int] = {}
    for i, nombre in enumerate(ingesta):
        j = next((j for j, m in enumerate(leidas) if j not in pares.values() and misma_entidad(nombre, m)), None)
        if j is not None:
            pares[i] = j

    otras = [n for n in (md.accionante, md.agente_oficioso, modelo.accionante, *md.vinculadas, *modelo.vinculadas) if n]
    escrito = texto_del_escrito(ing)
    emparejados = _parecidos(ingesta, leidas, pares, otras, escrito)
    parecidos = [p for _, _, p in emparejados]
    resueltos = {i for i, _, p in emparejados if p.resuelto}
    sin_par = [nombre for i, nombre in enumerate(ingesta) if i not in pares and i not in resueltos]

    del_modelo = {*pares.values(), *(j for _, j, _ in emparejados)}
    vistas = [leidas[j] for j in del_modelo]
    de_mas: list[tuple[str, str | None]] = []
    for j, nombre in enumerate(leidas):
        if j in del_modelo or any(misma_entidad(nombre, v) for v in vistas):
            continue
        vistas.append(nombre)
        de_mas.append((nombre, _motivo(nombre, otras, escrito)))

    comprobadas = [n for n, motivo in de_mas if motivo is None]
    utilizable = not sin_par and not ing.accionadas_corregidas
    ampliada = utilizable and bool(comprobadas)
    reemplazada = utilizable and any(p.reemplaza for _, _, p in emparejados)
    en_mayuscula = all(n == n.upper() for n in ingesta)

    def con_la_escritura_de_la_ingesta(nombre: str) -> str:
        return " ".join(nombre.split()).upper() if en_mayuscula else " ".join(nombre.split())

    lista = list(ingesta)
    if reemplazada:
        for i, _, p in emparejados:
            if p.reemplaza:
                lista[i] = con_la_escritura_de_la_ingesta(p.modelo)
    if ampliada:
        lista += [con_la_escritura_de_la_ingesta(n) for n in comprobadas]
    return Cotejo(ingesta, leidas, lista, ampliada, ing.accionadas_corregidas, sin_par, de_mas, parecidos, reemplazada)


def _citar(nombres: list[str]) -> str:
    citados = [f"«{n}»" for n in nombres]
    return citados[0] if len(citados) == 1 else ", ".join(citados[:-1]) + " y " + citados[-1]


def _n(nombres: list[str], uno: str, varios: str) -> str:
    return uno if len(nombres) == 1 else varios


_DONDE = "en el escrito de tutela"
_MOTIVO = {
    None: (f"consta {_DONDE}", f"constan {_DONDE}"),
    NO_CONSTA: (f"no consta {_DONDE}", f"no constan {_DONDE}"),
    SIN_ESCRITO: (
        f"no se pudo comprobar {_DONDE}, que no está entre los documentos o no tiene texto legible",
        f"no se pudieron comprobar {_DONDE}, que no está entre los documentos o no tiene texto legible",
    ),
    OTRA_PARTE: ("figura además como accionante o vinculada", "figuran además como accionante o vinculada"),
}


def _frase_del_parecido(p: Parecido) -> str:
    """Qué relación hay entre dos nombres que no son iguales y por qué se emparejaron o no."""
    if p.relacion == EXTIENDE:
        if p.resuelto:
            return f"«{p.ingesta}» es solo una parte del nombre «{p.modelo}», que consta completo {_DONDE}"
        return f"«{p.modelo}» tiene todas las palabras de «{p.ingesta}» y más, pero {_MOTIVO[p.motivo][0]}"
    if p.resuelto:
        return (
            f"«{p.modelo}» está contenido en «{p.ingesta}», que solo añade el nombre de un departamento o de una capital, y «{p.modelo}» "
            f"consta {_DONDE}: se tomaron como la misma entidad"
        )
    if p.toponimos:
        return f"«{p.modelo}» está contenido en «{p.ingesta}», que solo añade el nombre de un departamento o de una capital, pero «{p.modelo}» {_MOTIVO[p.motivo][0]}"
    return f"«{p.modelo}» está contenido en «{p.ingesta}», que tiene palabras de más (no son un departamento ni una capital): no se tomaron como la misma entidad"


def mensaje_accionadas(c: Cotejo) -> str:
    """La alerta para el juez cuando las accionadas de la ingesta y las del modelo difieren: nombra la entidad que difiere, dice si
    consta en el escrito de tutela, qué nombre quedó en el encabezado y por qué, para que no tenga que comparar dos listas a ojo."""
    quien = "usted indicó en Documentos" if c.fijada else "la ingesta extrajo"
    origen = "lo que usted indicó" if c.fijada else "la lectura del expediente"
    diferencias = []
    con_parecido = {p.ingesta for p in c.parecidos}
    sin_relacion = [n for n in c.sin_par if n not in con_parecido]
    if sin_relacion:
        diferencias.append(f"{_citar(sin_relacion)} {_n(sin_relacion, 'no coincide', 'no coinciden')} con ninguna que leyó el modelo")
    diferencias += [_frase_del_parecido(p) for p in c.parecidos]
    grupos: dict[str | None, list[str]] = {}
    for nombre, motivo in c.de_mas:
        grupos.setdefault(motivo, []).append(nombre)
    for motivo, nombres in grupos.items():
        diferencias.append(f"{_citar(nombres)} no {_n(nombres, 'figura', 'figuran')} en {origen} y {_n(nombres, *_MOTIVO[motivo])}")
    texto = (
        f"{lint.ALERTA}En metadatos, campo accionadas, {quien} {_citar(c.ingesta)} y el modelo leyó {_citar(c.modelo)}: "
        f"{'; '.join(diferencias)}. "
    )
    if c.aplicada:
        if c.reemplazada:
            usados = [p.modelo for p in c.reemplazos]
            texto += (
                f"En el encabezado, el auto, el oficio y los correos se usó {_citar(usados)} en lugar de {_citar([p.ingesta for p in c.reemplazos])}; "
                f"verifique {_n(usados, 'que sea el nombre correcto', 'que sean los nombres correctos')}. "
            )
        if c.ampliada:
            nuevas = c.agregadas
            texto += (
                f"Se {_n(nuevas, 'agregó', 'agregaron')} a las accionadas del encabezado, el auto, el oficio y los correos; "
                f"verifique que {_n(nuevas, 'sea accionada', 'sean accionadas')} y no solo {_n(nuevas, 'vinculada', 'vinculadas')}."
            )
        sin_agregar = [n for n, motivo in c.de_mas if motivo is not None]
        if sin_agregar:
            texto += f" No se {_n(sin_agregar, 'agregó', 'agregaron')} {_citar(sin_agregar)}."
        return texto.rstrip()
    if c.sin_par and any(motivo != OTRA_PARTE for _, motivo in c.de_mas):
        texto += (
            "Si alguna de ellas es la misma entidad con otro nombre (un nombre comercial anterior o un cambio de razón social), el programa no "
            "lo resuelve por su cuenta: confirme el nombre vigente en el escrito de tutela o en el fallo y corríjalo en Documentos. "
        )
    texto += f"Queda {_citar(c.lista)} en el encabezado, el auto, el oficio y los correos. "
    return texto + f"Se conserva {origen}; verifique {'si faltan accionadas' if not c.sin_par else 'cuál es correcto'}."


def _abre_con_la_entidad(texto: str, entidad: str) -> bool:
    palabras = texto.split()[: VENTANA_APERTURA + len(entidad.split())]
    return apoderados.presencia(_nucleo(entidad), apoderados.plegar(" ".join(palabras))) >= apoderados.UMBRAL_PARTE


def nombrar_contestacion(c: Contestacion, conocidas: list[str]) -> Contestacion:
    """La contestación con el nombre de su entidad al inicio, si el texto no la nombra ya en sus primeras palabras.

    El nombre es el que figura entre las partes del caso (``conocidas``) cuando es la misma entidad y, si no, el que escribió el
    modelo, en mayúsculas. No se inventa nada: sin texto, sin nombre o con un «nombre» que es una frase, el texto queda como está.
    """
    texto = c.texto.lstrip()
    entidad = " ".join(c.entidad.split())
    if not texto or not _nucleo(entidad) or len(entidad.split()) > MAX_PALABRAS_NOMBRE or _abre_con_la_entidad(texto, entidad):
        return c
    nombre = next((" ".join(n.split()) for n in conocidas if misma_entidad(n, entidad)), entidad)
    return c.model_copy(update={"texto": f"{nombre.upper()}: {texto}"})


def nombrar_contestaciones(ap: AperturaLLM, conocidas: list[str]) -> AperturaLLM:
    contestaciones = [nombrar_contestacion(c, conocidas) for c in ap.contestaciones]
    return ap if contestaciones == ap.contestaciones else ap.model_copy(update={"contestaciones": contestaciones})
