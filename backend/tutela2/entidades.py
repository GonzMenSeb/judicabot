"""Las entidades del caso en los metadatos y en las contestaciones de la sección II.

Dos decisiones deterministas que no dependen de que el modelo acierte:

* ``cotejar_accionadas``: cuando el modelo lee más accionadas que las que extrajo la ingesta (el acta de reparto nombra una y la
  tutela se dirige contra tres), su lista solo se usa si contiene a todas las de la ingesta y las demás constan en el escrito de
  tutela. Una lista distinta, o con entidades que no se pueden comprobar, nunca reemplaza a la de la ingesta, y la que el usuario
  corrigió en Documentos nunca se amplía.
* ``nombrar_contestaciones``: cada contestación abre nombrando a su entidad. Si el modelo escribe «La sociedad, por medio de su
  representante legal…», el párrafo no dice de quién es.

Los nombres se comparan por sus palabras propias, sin tildes, mayúsculas, puntuación ni forma societaria (S.A.S., S.A., LTDA…):
dos nombres son la misma entidad solo si esas palabras son exactamente las mismas. Una sigla o un nombre abreviado que no
coincide no se empareja: se prefiere no reconocerla a confundir dos entidades.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tutela2 import apoderados, lint
from tutela2.models import AperturaLLM, Contestacion, Ingesta, MetadatosLLM

MIN_LETRAS_NOMBRE_UNICO = 6
MAX_PALABRAS_NOMBRE = 20
VENTANA_APERTURA = 30

_FORMAS_SOCIETARIAS = frozenset("sas sa ltda esp sca bic cia ltd".split())
_PALABRA = re.compile(r"[a-z0-9]+")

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

    @property
    def agregadas(self) -> list[str]:
        return self.lista[len(self.ingesta) :] if self.ampliada else []


def cotejar_accionadas(ing: Ingesta, modelo: MetadatosLLM) -> Cotejo:
    """Cotejo de dos listas de accionadas que difieren.

    ``ampliada`` solo si la del modelo contiene a todas las de la ingesta y cada entidad de más consta en el escrito de tutela y no
    es el accionante ni una vinculada; si el usuario corrigió la lista en Documentos no se amplía nunca.
    """
    md = ing.metadatos
    ingesta = list(md.accionadas)
    leidas = list(modelo.accionadas)
    emparejadas: list[int] = []
    sin_par = []
    for nombre in ingesta:
        j = next((j for j, m in enumerate(leidas) if j not in emparejadas and misma_entidad(nombre, m)), None)
        if j is None:
            sin_par.append(nombre)
        else:
            emparejadas.append(j)

    otras = [n for n in (md.accionante, md.agente_oficioso, modelo.accionante, *md.vinculadas, *modelo.vinculadas) if n]
    escrito = texto_del_escrito(ing)
    vistas = [leidas[j] for j in emparejadas]
    de_mas: list[tuple[str, str | None]] = []
    for j, nombre in enumerate(leidas):
        if j in emparejadas or any(misma_entidad(nombre, v) for v in vistas):
            continue
        vistas.append(nombre)
        if any(misma_entidad(nombre, o) for o in otras):
            motivo: str | None = OTRA_PARTE
        elif not escrito.strip():
            motivo = SIN_ESCRITO
        else:
            motivo = None if _consta_en(nombre, escrito) else NO_CONSTA
        de_mas.append((nombre, motivo))

    comprobadas = [n for n, motivo in de_mas if motivo is None]
    ampliada = bool(comprobadas) and not sin_par and not ing.accionadas_corregidas
    lista = ingesta
    if ampliada:
        en_mayuscula = all(n == n.upper() for n in ingesta)
        lista = [*ingesta, *((" ".join(n.split()).upper() if en_mayuscula else " ".join(n.split())) for n in comprobadas)]
    return Cotejo(ingesta, leidas, lista, ampliada, ing.accionadas_corregidas, sin_par, de_mas)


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


def mensaje_accionadas(c: Cotejo) -> str:
    """La alerta para el juez cuando las accionadas de la ingesta y las del modelo difieren: nombra la entidad que difiere, dice si
    consta en el escrito de tutela y qué se decidió, para que no tenga que comparar dos listas a ojo."""
    quien = "usted indicó en Documentos" if c.fijada else "la ingesta extrajo"
    origen = "lo que usted indicó" if c.fijada else "la lectura del expediente"
    diferencias = []
    if c.sin_par:
        diferencias.append(f"{_citar(c.sin_par)} {_n(c.sin_par, 'no coincide', 'no coinciden')} con ninguna que leyó el modelo")
    grupos: dict[str | None, list[str]] = {}
    for nombre, motivo in c.de_mas:
        grupos.setdefault(motivo, []).append(nombre)
    for motivo, nombres in grupos.items():
        diferencias.append(f"{_citar(nombres)} no {_n(nombres, 'figura', 'figuran')} en {origen} y {_n(nombres, *_MOTIVO[motivo])}")
    texto = (
        f"{lint.ALERTA}En metadatos, campo accionadas, {quien} {_citar(c.ingesta)} y el modelo leyó {_citar(c.modelo)}: "
        f"{'; '.join(diferencias)}. "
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
        return texto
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
