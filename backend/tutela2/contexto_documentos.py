from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

from tutela2.config import Config
from tutela2.models import Doc, Ingesta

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
    "acta_reparto_1a", "acta_reparto_2a", "auto_admisorio", "auto_vinculacion",
    "notificacion", "auto_concede_impugnacion", "indice",
}
_PRIORIDAD = ["fallo_a_quo", "impugnacion", "escrito_tutela", "contestacion", "memorial", "anexo"]
_ORDEN = {rol: i for i, rol in enumerate(_PRIORIDAD)}


@dataclass(frozen=True)
class Recorte:
    doc: Doc
    paginas: str = ""

    def aviso(self, *, caso: bool = False, previo: bool = False) -> str:
        d = self.doc
        etapa = "el caso concreto (sección VI)" if caso else "el borrador"
        verbo = ("" if self.paginas else "no ") + ("recibirá" if previo else "recibió")
        fuera = "quedará" if previo else "quedó"
        donde = "la página" if self.paginas.isdigit() else "las páginas"
        parte = f"solo una parte del texto ({fuera} fuera texto de {donde} {self.paginas})" if self.paginas else "ningún texto de este archivo"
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


@dataclass(frozen=True)
class _Fuente:
    doc: Doc
    encabezado: str
    cuerpo: str
    inicios: list[int]
    paginas: list[int]


def _fuentes(ing: Ingesta, roles: set[str] | None = None, *, caso: bool = False) -> list[_Fuente]:
    fuentes = []
    ajenos, revisar = set(ing.docs_ajenos), set(ing.docs_revisar)
    for d in ing.documentos:
        if d.ruido or d.doc_id in ajenos or d.rol == "producto_despacho" or (roles is not None and d.rol not in roles):
            continue
        if caso and d.rol in _ROLES_PROCESALES:
            continue
        rotulos, inicios, paginas = [], [], []
        pos = 0
        for p in d.paginas:
            if p.ruido or not p.texto:
                continue
            rotulo = f"[p. {p.n}]\n{p.texto}"
            inicios.append(pos)
            paginas.append(p.n)
            rotulos.append(rotulo)
            pos += len(rotulo) + 1
        if rotulos:
            aviso = f"{AVISO_REVISAR}\n" if d.doc_id in revisar else ""
            fuentes.append(_Fuente(d, f"### DOC {d.doc_id} | {d.rol} | {d.nombre}\n{aviso}", "\n".join(rotulos), inicios, paginas))
    return fuentes


def _rangos_paginas(paginas: list[int]) -> str:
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


def _seleccionar(f: _Fuente, cupo: int) -> tuple[str, Recorte | None]:
    cuerpo = f.cuerpo
    if len(cuerpo) <= cupo:
        return f.encabezado + cuerpo, None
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
    return f.encabezado + "".join(bloques), Recorte(f.doc, _rangos_paginas(paginas)) if paginas else None


def apertura(ing: Ingesta, max_chars: int, roles: set[str] | None = None) -> Contexto:
    seleccion = [_seleccionar(f, max_chars) for f in _fuentes(ing, roles)]
    recortes = [recorte for _, recorte in seleccion if recorte is not None]
    return Contexto(
        _SEPARADOR.join(texto for texto, _ in seleccion if texto),
        recortes,
        ", ".join(r.doc.doc_id for r in recortes if not r.paginas),
    )


def _seleccionar_caso(fuentes: list[_Fuente], por_documento: int, total: int) -> Contexto:
    bloques, recortes = [], []
    for f in fuentes:
        separador = len(_SEPARADOR) if bloques else 0
        cupo = total - len(f.encabezado) - separador
        texto, recorte = _seleccionar(f, min(por_documento, cupo))
        if texto:
            bloques.append(texto)
            total -= len(texto) + separador
        if recorte:
            recortes.append(recorte)
            if cupo < min(por_documento, len(f.cuerpo)):
                total = 0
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
    total = f"{faltan} archivos"
    return total if faltan and len(total) <= cupo else ""


def caso_concreto(ing: Ingesta, cfg: Config) -> Contexto:
    fuentes = sorted(_fuentes(ing, caso=True), key=lambda f: _ORDEN.get(f.doc.rol, len(_ORDEN)))
    total, individual = cfg.max_chars_documentos_caso, cfg.max_chars_documento
    plan = _seleccionar_caso(fuentes, individual, total)
    if all(r.paginas for r in plan.recortes):
        return plan
    encabezado = len(f"=== {TITULO_OMISIONES} ===\n\n") + 1
    max_reserva = min(total, max(40, total // 36))
    posible = _seleccionar_caso(fuentes, individual, total - max_reserva)
    ids_posibles = [r.doc.doc_id for r in posible.recortes if not r.paginas]
    reserva = min(max_reserva, encabezado + max(len(", ".join(ids_posibles)), len(f"{len(ids_posibles)} archivos")))
    plan = _seleccionar_caso(fuentes, individual, total - reserva)
    nota = _nota_omitidos([r.doc.doc_id for r in plan.recortes if not r.paginas], reserva - encabezado)
    return Contexto(plan.texto, plan.recortes, nota)
