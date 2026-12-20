from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, field

from tutela2.clasificar import plano
from tutela2.config import Config
from tutela2.cuentas import cuenta
from tutela2.models import Doc, Ingesta, Pagina

AVISO_REVISAR = "[AVISO: el encabezado de este documento pertenece a otro radicado; verifique antes de afirmar hechos]"
_TRUNCADO = "\n[... TRUNCADO ...]"
_SEPARADOR = "\n\n"
TITULO_OMISIONES = "DOCUMENTOS OMITIDOS"
_RESUELVE = re.compile(r"^[ \t]*(?:RESUELVE|FALLA)[ \t]*(?::|$)", re.I | re.M)
_REPAROS = re.compile(
    r"^[ \t]*(?:(?:[IVX\d]+[.)]|PRIMER|SEGUNDO|TERCER|CUARTO|QUINTO)\s+)?"
    r"(?:REPAROS?|PETICI[ÓO]N(?:ES)?|SOLICITUD(?:ES)?|MOTIVOS DE (?:LA )?IMPUGNACI[ÓO]N)\b[^\n]{0,70}$",
    re.I | re.M,
)
_ENCABEZADOS_DECISIVOS = {"fallo_a_quo": _RESUELVE, "impugnacion": _REPAROS}
_ROLES_PROCESALES = {
    "acta_reparto_1a", "acta_reparto_2a", "auto_admisorio", "auto_inadmisorio", "auto_vinculacion",
    "notificacion", "auto_concede_impugnacion", "indice",
}
_PRIORIDAD = ["fallo_a_quo", "impugnacion", "escrito_tutela", "contestacion", "subsanacion", "memorial", "anexo"]
_ORDEN = {rol: i for i, rol in enumerate(_PRIORIDAD)}
_ROLES_DECISIVOS = frozenset({"fallo_a_quo", "impugnacion", "escrito_tutela"})
_PISO_CONTESTACION = 6_000
_MINIMO_LEGIBLE = 2_000
_LINEAS_DE_TITULO = 4
_MAX_INICIO_NOTA = 120
_TITULO_ACCESORIO = re.compile(
    r"(?:poder\s+(?:especial|general|amplio)\b|poder\s*$|(?:otorgamiento|sustitucion|aceptacion|revocatoria)\s+(?:de(?:l)?\s+)?poder\b"
    r"|certificado\s+de\s+(?:existencia|representacion|vigencia|antecedentes|tradicion|inscripcion|matricula|idoneidad|cumplimiento)"
    r"|certificacion\b|certifica\b|camara\s+de\s+comercio|superintendencia\s+(?:financiera|de\s+sociedades|de\s+industria)"
    r"|escritura\s+publica|acta\s+de\s+posesion|tarjeta\s+profesional|registro\s+nacional\s+de\s+abogados"
    r"|registro\s+unico\s+tributario|cedula\s+de\s+ciudadania|republica\s+de\s+colombia\s+identificacion)"
)
_OTORGA_PODER = re.compile(r"\b(?:confiero|otorgo|otorgamos|conferimos)\s+(?:\w+\s+){0,2}?(?:poder|mandato)\b")
_ARRANQUE_DE_CUERPO = re.compile(
    r"(?:senor(?:a|es|as)?|doctor(?:a|es|as)?|honorable|e\.?\s?s\.?\s?d\b|ref(?:erencia)?\b|asunto\b|contestaci|respuesta"
    r"|descargos|hechos\b|pretensiones|fundamentos|peticion(?:es)?\b|solicitud|atentamente|cordialmente|respetad[oa]s?"
    r"|accionante|accionad[oa]s?|vinculad[oa]s?|radicado|rad\b|proceso|tutela|accion\b|juzgado|despacho|magistrad[oa])"
)


@dataclass(frozen=True)
class Recorte:
    doc: Doc
    paginas: str = ""
    resumidas: str = ""

    @property
    def omitido(self) -> bool:
        return not self.paginas and not self.resumidas

    def aviso(self, *, caso: bool = False, previo: bool = False) -> str:
        d = self.doc
        etapa = "el caso concreto (sección VI)" if caso else "el borrador"
        recibe = "recibirá" if previo else "recibió"
        fuera = "quedará" if previo else "quedó"
        donde = "la página" if self.paginas.isdigit() else "las páginas"
        una = self.resumidas.isdigit()
        notas = (
            f"la página {self.resumidas}, que parece un poder, un certificado u otro anexo"
            if una
            else f"las páginas {self.resumidas}, que parecen poderes, certificados u otros anexos"
        )
        if self.omitido:
            verbo, parte = "no " + recibe, "ningún texto de este archivo"
        elif self.paginas:
            extra = f"; de {notas}, solo {recibe} una nota" if self.resumidas else ""
            verbo, parte = recibe, f"solo una parte del texto ({fuera} fuera texto de {donde} {self.paginas}{extra})"
        else:
            verbo, parte = recibe, f"el texto del archivo salvo {notas} y de {'la que' if una else 'las que'} solo {recibe} una nota"
        accion = (
            "Compare la sección III y la decisión de primera instancia con el RESUELVE y la firma."
            if d.rol == "fallo_a_quo" else
            "Compare los reparos y las peticiones del escrito completo con los que figuran en el borrador."
            if d.rol == "impugnacion" else
            "Consulte el archivo completo antes de afirmar que un hecho o una prueba no consta."
        )
        return f"{d.doc_id} · {d.nombre}: para redactar {etapa}, el modelo {verbo} {parte} por el límite de lectura. {accion}"


@dataclass(frozen=True)
class Contexto:
    texto: str
    recortes: list[Recorte]
    omitidos: str = ""
    documentos: int = 0


@dataclass(frozen=True)
class _Fuente:
    doc: Doc
    encabezado: str
    cuerpo: str
    inicios: list[int]
    paginas: list[int]
    piezas: tuple[tuple[int, str, bool], ...] = ()
    resumen: dict[int, list[int]] = field(default_factory=dict)


def _armar(doc: Doc, encabezado: str, piezas: list[tuple[int, str, bool]], resumen: dict[int, list[int]] | None = None) -> _Fuente:
    rotulos, inicios, paginas = [], [], []
    pos = 0
    for n, texto, _ in piezas:
        rotulo = f"[p. {n}]\n{texto}"
        inicios.append(pos)
        paginas.append(n)
        rotulos.append(rotulo)
        pos += len(rotulo) + 1
    return _Fuente(doc, encabezado, "\n".join(rotulos), inicios, paginas, tuple(piezas), resumen or {})


def _accesorias(paginas: list[Pagina]) -> dict[int, bool]:
    """Qué páginas de un archivo parecen un poder, un certificado u otro anexo de la pieza y no su texto.

    Una página lo es si su encabezado (primeros renglones) lo titula («Poder especial», «Certificado de existencia…»,
    «Cámara de Comercio», cédula, tarjeta profesional…), si el código ya la descartó como certificado, o si sigue a una
    que lo es y no abre un escrito nuevo («Señor Juez», «Referencia», «Contestación»…): un certificado ocupa varias
    páginas y solo la primera lleva el título. La primera página con texto del archivo (el oficio o la contestación) nunca lo es."""
    marcas: dict[int, bool] = {}
    anterior = False
    primera = True
    for p in paginas:
        if p.ruido:
            marcas[p.n] = anterior = True
            primera = False
            continue
        if p.sin_texto or not p.texto.strip():
            continue
        lineas = [linea for linea in (" ".join(l.split()) for l in plano(p.texto[:800]).splitlines()) if linea][:_LINEAS_DE_TITULO]
        titulada = any(_TITULO_ACCESORIO.match(linea) for linea in lineas) or bool(_OTORGA_PODER.search(" ".join(lineas)))
        arranca = any(_ARRANQUE_DE_CUERPO.match(linea) for linea in lineas[:3])
        marcas[p.n] = anterior = not primera and (titulada or (anterior and not arranca))
        primera = False
    return marcas


def paginas_accesorias(doc: Doc) -> set[int]:
    """Los números de las páginas del archivo que parecen un poder, un certificado u otro anexo y no el texto de la pieza (ver ``_accesorias``)."""
    return {n for n, accesoria in _accesorias(doc.paginas).items() if accesoria}


def _fuentes(ing: Ingesta, roles: set[str] | None = None, *, caso: bool = False) -> list[_Fuente]:
    fuentes = []
    ajenos, revisar = set(ing.docs_ajenos), set(ing.docs_revisar)
    for d in ing.documentos:
        if d.ruido or d.doc_id in ajenos or d.rol == "producto_despacho" or (roles is not None and d.rol not in roles):
            continue
        if caso and d.rol in _ROLES_PROCESALES:
            continue
        accesorias = _accesorias(d.paginas) if d.rol == "contestacion" else {}
        piezas = [(p.n, p.texto, accesorias.get(p.n, False)) for p in d.paginas if not p.ruido and p.texto]
        if piezas:
            aviso = f"{AVISO_REVISAR}\n" if d.doc_id in revisar else ""
            fuentes.append(_armar(d, f"### DOC {d.doc_id} | {d.rol} | {d.nombre}\n{aviso}", piezas))
    return fuentes


def _nota_accesorias(corrida: list[tuple[int, str, bool]]) -> str:
    paginas = rangos_paginas([n for n, _, _ in corrida])
    inicio = " ".join(corrida[0][1].split())[:_MAX_INICIO_NOTA]
    sujeto = (
        f"La página {paginas} parece un poder, un certificado u otro anexo y se omitió"
        if len(corrida) == 1
        else f"Las páginas {paginas} parecen poderes, certificados u otros anexos y se omitieron"
    )
    return f"[... TRUNCADO ...] {sujeto} por el límite de lectura. Empiezan así: «{inicio}»"


def _reducida(f: _Fuente) -> _Fuente | None:
    """El mismo archivo con cada corrida de páginas accesorias (poderes, certificados, anexos) cambiada por una nota breve
    que dice cuáles son y cómo empiezan; None si no hay ninguna o la nota no ahorra nada."""
    piezas: list[tuple[int, str, bool]] = []
    resumen: dict[int, list[int]] = {}
    i = 0
    while i < len(f.piezas):
        if not f.piezas[i][2]:
            piezas.append(f.piezas[i])
            i += 1
            continue
        j = i
        while j < len(f.piezas) and f.piezas[j][2]:
            j += 1
        corrida = list(f.piezas[i:j])
        nota = _nota_accesorias(corrida)
        if sum(len(t) for _, t, _ in corrida) > 2 * len(nota):
            n = corrida[0][0]
            piezas.append((n, nota, False))
            resumen[n] = [n for n, _, _ in corrida]
        else:
            piezas.extend(corrida)
        i = j
    return _armar(f.doc, f.encabezado, piezas, resumen) if resumen else None


def rangos_paginas(paginas: list[int]) -> str:
    rangos: list[tuple[int, int]] = []
    for p in sorted(set(paginas)):
        if rangos and p == rangos[-1][1] + 1:
            rangos[-1] = (rangos[-1][0], p)
        else:
            rangos.append((p, p))
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in rangos)


def _tramos(f: _Fuente, cupo: int, rotulo: int) -> list[tuple[int, int]]:
    largo = len(f.cuerpo)
    patron = _ENCABEZADOS_DECISIVOS.get(f.doc.rol)
    disponible = cupo - len(_TRUNCADO)
    if patron is None or disponible < 2 * (rotulo + 1):
        return [(0, disponible)]
    disponible -= rotulo
    cola = disponible // 2
    inicio_cola = largo - cola
    inicio = disponible - cola
    ancla = None
    if inicio_cola > inicio:
        for m in patron.finditer(f.cuerpo, inicio, inicio_cola):
            ancla = m.start()
    if ancla is not None:
        if largo - ancla <= disponible * 3 // 4:
            return [(0, disponible - (largo - ancla)), (ancla, largo)]
        unico = len(_TRUNCADO) + rotulo
        if disponible // 4 > unico:
            centro = disponible // 4 - unico
            if ancla + centro <= inicio_cola:
                return [(0, inicio - disponible // 4), (ancla, ancla + centro), (inicio_cola, largo)]
    return [(0, inicio), (inicio_cola, largo)]


def _ajustar(f: _Fuente, cupo: int) -> _Fuente:
    """Si el archivo no cabe en su cupo, lo que se recorta primero son sus poderes, certificados y anexos."""
    if len(f.cuerpo) > cupo and any(accesoria for _, _, accesoria in f.piezas):
        if (reducida := _reducida(f)) is not None:
            return reducida
    return f


def _seleccionar(f: _Fuente, cupo: int) -> tuple[str, Recorte | None]:
    cuerpo = f.cuerpo
    resumidas = sorted(n for ns in f.resumen.values() for n in ns)
    if len(cuerpo) <= cupo:
        return f.encabezado + cuerpo, Recorte(f.doc, "", rangos_paginas(resumidas)) if resumidas else None
    if cupo <= len(_TRUNCADO) + len(f"[p. {f.paginas[0]}]\n"):
        return "", Recorte(f.doc)
    rotulo = max(len(f"\n[p. {p}]\n") for p in f.paginas)
    tramos = []
    for a, b in _tramos(f, cupo, rotulo):
        i = bisect_right(f.inicios, a) - 1
        j = bisect_right(f.inicios, b - 1) - 1
        if a - f.inicios[i] < len(f"[p. {f.paginas[i]}]\n"):
            a = f.inicios[i]
        if b - f.inicios[j] <= len(f"[p. {f.paginas[j]}]\n"):
            b = f.inicios[j] - 1
        if a < b:
            tramos.append((a, b))
    bloques, paginas = [], []
    pos = 0
    for a, b in [*tramos, (len(cuerpo), len(cuerpo))]:
        i = bisect_right(f.inicios, a) - 1
        etiqueta = f"[p. {f.paginas[i]}]\n"
        if a > pos:
            primer = bisect_right(f.inicios, pos) - 1
            ultimo = bisect_right(f.inicios, a - 1)
            for j in range(primer, ultimo):
                inicio_texto = f.inicios[j] + len(f"[p. {f.paginas[j]}]\n")
                fin_texto = f.inicios[j + 1] - 1 if j + 1 < len(f.inicios) else len(cuerpo)
                if max(pos, inicio_texto) < min(a, fin_texto):
                    paginas.append(f.paginas[j])
            bloques.append(_TRUNCADO)
            if a < b:
                bloques.append(f"\n{etiqueta}" if a != f.inicios[i] else "\n")
        if a < b:
            bloques.append(cuerpo[a:b])
        pos = b
    cortadas = [m for n in paginas for m in f.resumen.get(n, [n])]
    notas = sorted(set(resumidas) - set(cortadas))
    recorte = Recorte(f.doc, rangos_paginas(cortadas), rangos_paginas(notas)) if cortadas or notas else None
    return f.encabezado + "".join(bloques), recorte


def apertura(ing: Ingesta, max_chars: int, roles: set[str] | None = None) -> Contexto:
    seleccion = [_seleccionar(_ajustar(f, max_chars), max_chars) for f in _fuentes(ing, roles)]
    recortes = [recorte for _, recorte in seleccion if recorte is not None]
    return Contexto(
        _SEPARADOR.join(texto for texto, _ in seleccion if texto),
        recortes,
        ", ".join(r.doc.doc_id for r in recortes if r.omitido),
        sum(1 for texto, _ in seleccion if texto),
    )


def _nivel(demandas: list[int], disponible: int) -> int:
    """Tope parejo: lo más que puede tomar cada archivo para que sumen `disponible`; el que pide menos toma lo suyo y su
    sobrante pasa a los demás."""
    if sum(demandas) <= disponible:
        return max(demandas, default=0)
    acumulado = 0
    orden = sorted(demandas)
    for i, d in enumerate(orden):
        if acumulado + d * (len(orden) - i) > disponible:
            return max(0, (disponible - acumulado) // (len(orden) - i))
        acumulado += d
    return orden[-1]


def _protecciones(decisivas: list[_Fuente], contestaciones: list[_Fuente], por_documento: int, total: int) -> tuple[int, int]:
    """(lo que se le asegura a cada pieza decisiva y a cada contestación, lo que se reserva a las contestaciones).

    Lo decisivo (fallo, impugnación, tutela) manda sobre las contestaciones, pero no hasta dejarlas sin una página ni hasta
    dejar sin ella a la tutela porque el fallo y la impugnación llenaron el límite: a cada pieza se le asegura un mínimo
    de lectura (unas dos páginas) y a las contestaciones, en conjunto, una cuarta parte del total o ese mínimo por cada una si son muchas,
    sin pasar de lo que piden. Solo se aplica si a cada pieza le toca algo legible (`_MINIMO_LEGIBLE`): con un límite tan pequeño que ni
    eso cabe, el reparto no las haría legibles y se conserva el orden de prioridad."""
    n = len(decisivas) + len(contestaciones)
    if not contestaciones or n == 0:
        return 0, 0
    tope = total * 3 // 4
    piso = min(_PISO_CONTESTACION, tope // n)
    if piso < _MINIMO_LEGIBLE:
        return 0, 0
    deseo = sum(min(por_documento, len(f.cuerpo)) + len(f.encabezado) + len(_SEPARADOR) for f in contestaciones)
    reserva = min(deseo, max(total // 4, len(contestaciones) * piso), tope - len(decisivas) * piso)
    return piso, reserva


def _repartir_contestaciones(
    contestaciones: list[_Fuente], por_documento: int, disponible: int
) -> tuple[list[tuple[_Fuente, int]], bool] | None:
    """Reparte parejo `disponible` entre las contestaciones; las que no caben en su parte pierden primero sus poderes,
    certificados y anexos (una nota los reemplaza) y, si aún no caben, el final. Devuelve (archivo a leer, cupo) por
    contestación y si alguna quedó recortada por el reparto; None si la parte de cada una no llega a una página, caso en el
    que se llenan en orden como los demás archivos."""
    elegidas = list(contestaciones)
    demandas = [min(por_documento, len(f.cuerpo)) for f in elegidas]
    reducidas: set[int] = set()
    while True:
        nivel = _nivel(demandas, disponible)
        cambio = False
        for i, f in enumerate(elegidas):
            if i in reducidas or len(f.cuerpo) <= min(por_documento, nivel):
                continue
            reducidas.add(i)
            if (r := _reducida(f)) is not None and len(r.cuerpo) < len(f.cuerpo):
                elegidas[i] = r
                demandas[i] = min(por_documento, len(r.cuerpo))
                cambio = True
        if not cambio:
            break
    if nivel < _MINIMO_LEGIBLE and any(d > nivel for d in demandas):
        return None
    tope = min(por_documento, nivel)
    return [(f, tope) for f in elegidas], any(d > nivel for d in demandas)


def _seleccionar_caso(fuentes: list[_Fuente], por_documento: int, total: int) -> Contexto:
    """Llena el cupo en el orden de `_PRIORIDAD`, con una excepción: las contestaciones no compiten entre sí por orden de
    archivo ni quedan sin una página porque lo decisivo (fallo, impugnación, tutela) agotó el cupo; se reparten parejo lo que
    esos dejan, con una reserva que lo decisivo no puede tomar (ver `_protecciones`)."""
    decisivas = [f for f in fuentes if f.doc.rol in _ROLES_DECISIVOS]
    contestaciones = [f for f in fuentes if f.doc.rol == "contestacion"]
    piso, reserva = _protecciones(decisivas, contestaciones, por_documento, total)
    minimo = {f.doc.doc_id: min(piso, len(f.cuerpo)) + len(f.encabezado) + len(_SEPARADOR) for f in decisivas}
    repartidas: dict[str, tuple[_Fuente, int]] | None = None
    recortada = False
    bloques, recortes = [], []
    agotado = False
    for f in fuentes:
        separador = len(_SEPARADOR) if bloques else 0
        if f.doc.rol == "contestacion" and repartidas is None:
            disponible = total - sum(len(c.encabezado) for c in contestaciones) - len(_SEPARADOR) * (len(contestaciones) - (0 if bloques else 1))
            reparto = _repartir_contestaciones(contestaciones, por_documento, max(0, disponible))
            repartidas = {} if reparto is None else {c.doc.doc_id: r for c, r in zip(contestaciones, reparto[0])}
            recortada = reparto is not None and reparto[1]
        if f.doc.rol == "contestacion" and repartidas:
            elegida, tope = repartidas[f.doc.doc_id]
            texto, recorte = _seleccionar(elegida, min(tope, total - len(f.encabezado) - separador))
            if texto:
                bloques.append(texto)
                total -= len(texto) + separador
            if recorte:
                recortes.append(recorte)
            if f is contestaciones[-1] and recortada:
                agotado = True
            continue
        if piso and f.doc.rol in _ROLES_DECISIVOS:
            posteriores = sum(minimo[d.doc.doc_id] for d in decisivas[decisivas.index(f) + 1 :])
            presupuesto = total - reserva - posteriores
        else:
            presupuesto = 0 if agotado else total
        cupo = presupuesto - len(f.encabezado) - separador
        texto, recorte = _seleccionar(f, min(por_documento, cupo))
        if texto:
            bloques.append(texto)
            total -= len(texto) + separador
        if recorte:
            recortes.append(recorte)
            if cupo < min(por_documento, len(f.cuerpo)):
                agotado = True
    return Contexto(_SEPARADOR.join(bloques), recortes)


def _nota_omitidos(ids: list[str], cupo: int) -> str:
    elegidos: list[str] = []
    largo = 0
    for i, doc_id in enumerate(ids):
        restantes = len(ids) - i
        sufijo = f" y {restantes - 1} más" if restantes > 1 else ""
        extra = len(doc_id) + (2 if elegidos else 0)
        if largo + extra + len(sufijo) > cupo:
            break
        largo += extra
        elegidos.append(doc_id)
    faltan = len(ids) - len(elegidos)
    if elegidos:
        return ", ".join(elegidos) + (f" y {faltan} más" if faltan else "")
    total = cuenta(faltan, "archivo")
    return total if faltan and len(total) <= cupo else ""


def caso_concreto(ing: Ingesta, cfg: Config) -> Contexto:
    fuentes = sorted(_fuentes(ing, caso=True), key=lambda f: _ORDEN.get(f.doc.rol, len(_ORDEN)))
    total, individual = cfg.max_chars_documentos_caso, cfg.max_chars_documento
    plan = _seleccionar_caso(fuentes, individual, total)
    if not any(r.omitido for r in plan.recortes):
        return plan
    encabezado = len(f"=== {TITULO_OMISIONES} ===\n\n") + 1
    max_reserva = min(total, max(40, total // 36))
    posible = _seleccionar_caso(fuentes, individual, total - max_reserva)
    ids_posibles = [r.doc.doc_id for r in posible.recortes if r.omitido]
    reserva = min(max_reserva, encabezado + max(len(", ".join(ids_posibles)), len(cuenta(len(ids_posibles), "archivo"))))
    plan = _seleccionar_caso(fuentes, individual, total - reserva)
    nota = _nota_omitidos([r.doc.doc_id for r in plan.recortes if r.omitido], reserva - encabezado)
    return Contexto(plan.texto, plan.recortes, nota)
