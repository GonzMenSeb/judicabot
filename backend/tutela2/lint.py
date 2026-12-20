from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from itertools import chain, combinations
from typing import Iterable

from tutela2 import hitos, lectura
from tutela2.cuentas import cuenta
from tutela2.letras import numero_a_letras
from tutela2.citas import PREFIJO_REGLA, UMBRAL_CUENTA, cobertura, medir_cobertura, normalizar_texto, sentencias_en_texto
from tutela2.models import (
    AperturaLLM,
    CasoConcretoLLM,
    CitaVerificada,
    ConsideracionesLLM,
    Decision,
    Ingesta,
    Metadatos,
    Plazo,
    Reparo,
)

BLOQUEA = "BLOQUEA: "
ALERTA = "ALERTA: "
NGRAMA_ANCLA = 6
COBERTURA_ANCLA = 0.8
MIN_PALABRAS_DUPLICADO = 8
MAX_PALABRAS_RESIDUO = 40
MAX_LINEAS_CITADAS = 5
NGRAMA_CONTENCION = 3
MIN_NGRAMAS_CONTENCION = 10
MAX_CHARS_CITA_EN_MINIMO = 1800
MIN_CHARS_MOTIVOS_EN_MINIMO = 300
_ESTADO_EN_MINIMO = {"rechazada": "rechazada", "alerta": "para revisar"}
UMBRAL_CONTENCION = 0.6
MIN_PALABRAS_PASAJE = NGRAMA_ANCLA
COBERTURA_PASAJE_CITA = 0.5

_VINETA = re.compile(r"^\s*(?:[-–—•·▪◦*]|\d+[.)])\s+\S")
_ENCABEZADO = re.compile(r"^\s{0,3}#{1,6}\s+\S")
_ROTULO = re.compile(
    r"^\s*((?i:argumento del despacho|hechos(?: relevantes)?|pretensiones|nota|borrador|problema jur[ií]dico|conclusi[oó]n|tesis"
    r"|antecedentes|asunto|consideraciones|fundamentos|caso concreto|decisi[oó]n|sentencia impugnada|impugnaci[oó]n)|TODO)\s*:"
)
_ENFASIS_MARKDOWN = re.compile(
    r"(?<![\w*])\*(?=[^\W_])[^*\n]{0,78}?(?<=[\w.,;:!?»”)])\*(?![\w*])|(?<!\w)_(?=[^\W_])[^_\n]{0,78}?(?<=[\w.,;:!?»”)])_(?!\w)"
)
_FORMATO_DE_BLOQUE = {
    "citas en bloque (>)": re.compile(r"^\s{0,3}>\s*\S"),
    "líneas divisorias (---)": re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$"),
    "tablas (|)": re.compile(r"^\s*\|"),
}
_TITULO_ROMANO = re.compile(r"^\s*[IVXLC]{1,6}[.)\-]\s+\S")
_CIERRE_DE_ORACION = ".;:,!?…"
MAX_PALABRAS_TITULO = 12
MIN_LETRAS_TITULO_EN_MAYUSCULAS = 5
_MARCADOR = re.compile(r"\[\[CITA:\s*([^\]\s]+)\s*\]\]")
_MARCADOR_LAXO = re.compile(r"\[\[\s*cita\b[^\]\n]{0,80}\]{0,2}|\[\s*cita\s*:[^\]\n]{0,80}\]{0,2}", re.IGNORECASE)
_MARCADOR_CUALQUIERA = re.compile(r"\[\[[^\]]*\]\]")
_INFINITIVO = re.compile(r"^([A-Za-zÁÉÍÓÚÑáéíóúñ]+(?:ar|er|ir))\b")
_NO_INFINITIVOS = {
    "primer", "tercer", "cualquier", "mujer", "lugar", "hogar", "taller", "ayer", "poder", "deber", "pesar",
}

_CUI = re.compile(r"(?<!\d)\d(?:[ \- ]?\d){22}(?!\d)")
_RESULTADO = {
    "CONFIRMAR": ["confirm"],
    "REVOCAR": ["revoc"],
    "MODIFICAR": ["modific"],
}
_RAIZ_CONCEDER = r"conced\w*\s+(?:la\s+)?(?:tutela|proteccion)"
_RAIZ_NEGAR = r"neg(?:ar(?:a|an|ia|ian|se|l[aeo]s?)?|o|aron|ando)\b"
# El tipo de carencia (#89), con sus variantes de número y escritura («hechos superados», «daño ya consumado», «dano», «situación
# sobrevenida»): nombrar el tipo decidido con otra grafía no es nombrar otro tipo.
_TIPO_DE_CARENCIA = {
    "CARENCIA_HECHO_SUPERADO": r"hechos?\s+(?:ya\s+)?superados?\b",
    "CARENCIA_DANO_CONSUMADO": r"da[ñn]os?\s+(?:ya\s+)?consumados?\b",
    "CARENCIA_SOBREVINIENTE": r"(?:sobrevinient|sobrevenid)",
}
# Lo que el mensaje muestra por cada raíz que no sea el prefijo literal.
_ETIQUETA_RAIZ = {
    _RAIZ_CONCEDER: ["conceder la tutela/protección…"],
    _RAIZ_NEGAR: ["negar", "negará", "negarán", "negaría", "negarían", "negó", "negaron", "negando"],
    _TIPO_DE_CARENCIA["CARENCIA_HECHO_SUPERADO"]: ["declarar la carencia actual de objeto por hecho superado"],
    _TIPO_DE_CARENCIA["CARENCIA_DANO_CONSUMADO"]: ["declarar la carencia actual de objeto por daño consumado"],
    _TIPO_DE_CARENCIA["CARENCIA_SOBREVINIENTE"]: ["declarar la carencia actual de objeto por situación sobreviniente"],
}
_SUSTITUTIVA = {
    "AMPARAR": ["ampar", r"tutel(?!as?\b)", _RAIZ_CONCEDER],
    "NEGAR": [_RAIZ_NEGAR, "nieg", "deneg"],
    "IMPROCEDENTE": ["improceden"],
    # La carencia sin el tipo decidido no basta (decisión del dueño: bloquea, con reintento del modelo).
    **{tipo: [patron] for tipo, patron in _TIPO_DE_CARENCIA.items()},
}


def contar_palabras(texto: str) -> int:
    return len(texto.split())


def _resumir(lineas: list[int]) -> str:
    vistas = ", ".join(str(n) for n in lineas[:MAX_LINEAS_CITADAS])
    return vistas + ("…" if len(lineas) > MAX_LINEAS_CITADAS else "")


def _titulos_en_texto_plano(lineas: list[str]) -> tuple[list[int], list[int]]:
    """Líneas que son un título suelto antes de un párrafo: (probables, posibles). Probable: en mayúsculas o con numeración
    romana; posible: una línea corta sin puntuación final, sola entre párrafos."""
    probables: list[int] = []
    posibles: list[int] = []
    for k, linea in enumerate(lineas):
        s = linea.strip()
        if not s or s[-1] in _CIERRE_DE_ORACION or len(s.split()) > MAX_PALABRAS_TITULO:
            continue
        if not any(resto.strip() for resto in lineas[k + 1 :]) or _ENCABEZADO.match(linea) or _ROTULO.match(linea):
            continue
        letras = [c for c in s if c.isalpha()]
        if (len(letras) >= MIN_LETRAS_TITULO_EN_MAYUSCULAS and s.upper() == s) or _TITULO_ROMANO.match(linea):
            probables.append(k + 1)
        elif (
            s[0].isupper()
            and not _VINETA.match(linea)
            and (k == 0 or not lineas[k - 1].strip())
            and (k + 1 < len(lineas) and not lineas[k + 1].strip())
        ):
            posibles.append(k + 1)
    return probables, posibles


def lint_prosa(texto: str, campo: str, permitir_listas: bool = False) -> list[str]:
    texto = _MARCADOR_CUALQUIERA.sub(" ", texto)
    lineas = texto.splitlines()
    encabezados: list[int] = []
    vinetas: list[int] = []
    rotulos: list[tuple[int, str]] = []
    formatos: dict[str, list[int]] = {}
    for n, linea in enumerate(lineas, 1):
        if _ENCABEZADO.match(linea):
            encabezados.append(n)
        elif m := _ROTULO.match(linea):
            rotulos.append((n, m.group(1)))
        elif _VINETA.match(linea):
            vinetas.append(n)
        for etiqueta, patron in _FORMATO_DE_BLOQUE.items():
            if patron.match(linea) and not _VINETA.match(linea):
                formatos.setdefault(etiqueta, []).append(n)
    msgs: list[str] = []
    if encabezados:
        msgs.append(f"{BLOQUEA}{campo}: contiene encabezados markdown (líneas {_resumir(encabezados)}); debe ser prosa corrida.")
    if "**" in texto:
        msgs.append(f"{BLOQUEA}{campo}: contiene marcas de negrita markdown (**); debe ser prosa corrida.")
    if enfasis := _ENFASIS_MARKDOWN.search(texto.replace("**", "")):
        msgs.append(
            f"{BLOQUEA}{campo}: contiene énfasis markdown («{enfasis.group()}»); escriba el texto sin asteriscos ni guiones "
            "bajos, como prosa corrida."
        )
    for etiqueta, numeros in formatos.items():
        msgs.append(f"{BLOQUEA}{campo}: contiene formato markdown, {etiqueta} (líneas {_resumir(numeros)}); debe ser prosa corrida.")
    for n, rotulo in rotulos[:MAX_LINEAS_CITADAS]:
        msgs.append(f"{BLOQUEA}{campo}: la línea {n} empieza con el rótulo «{rotulo}:»; debe ser prosa corrida.")
    probables, posibles = _titulos_en_texto_plano(lineas)
    if probables:
        msgs.append(
            f"{BLOQUEA}{campo}: contiene títulos de sección en texto plano (líneas {_resumir(probables)}); los títulos los "
            "pone la plantilla, escriba solo el cuerpo en prosa corrida."
        )
    if posibles:
        msgs.append(
            f"{ALERTA}{campo}: contiene líneas que parecen títulos sueltos (líneas {_resumir(posibles)}); se espera prosa "
            "corrida sin títulos."
        )
    if vinetas and not permitir_listas:
        msgs.append(f"{ALERTA}{campo}: contiene viñetas o numerales (líneas {_resumir(vinetas)}); se espera prosa corrida.")
    return msgs


def anclas_literales(apertura: AperturaLLM, ing: Ingesta) -> list[str]:
    docs = {d.doc_id: d for d in ing.documentos}
    textos: dict[str, str] = {}
    msgs: list[str] = []

    def revisar(etiqueta: str, doc_id: str, cita: str) -> None:
        doc = docs.get(doc_id)
        if doc is None:
            msgs.append(f"{BLOQUEA}{etiqueta}: el documento «{doc_id}» no existe en el expediente.")
            return
        if doc_id not in textos:
            textos[doc_id] = doc.texto()
        medida = medir_cobertura(cita, textos[doc_id], NGRAMA_ANCLA)
        if medida is None:
            msgs.append(f"{BLOQUEA}{etiqueta}: la cita literal está vacía.")
        elif medida.valor < COBERTURA_ANCLA and medida.causa and medida.ngramas >= COBERTURA_ANCLA:
            msgs.append(
                f"{BLOQUEA}{etiqueta}: la cita literal «{cita[:70]}» coincide en un {medida.ngramas:.0%} con el documento "
                f"{doc_id}, pero no se acepta: {medida.detalle}"
            )
        elif medida.valor < COBERTURA_ANCLA:
            msgs.append(
                f"{BLOQUEA}{etiqueta}: la cita literal «{cita[:70]}» no aparece en el documento {doc_id} "
                f"(cobertura {medida.ngramas if medida.causa else medida.valor:.0%}; se exige al menos {COBERTURA_ANCLA:.0%})."
            )

    for i, ev in enumerate(apertura.cronologia, 1):
        revisar(f"Cronología, evento {i}", ev.doc_id, ev.cita_literal)
    for r in apertura.reparos:
        revisar(f"Reparo {r.id}", r.doc_id, r.cita_literal)
    return msgs


_RAICES_DE_INADMISION = re.compile(r"\binadmit|\binadmisi")
_RAICES_DE_SUBSANACION = re.compile(r"\bsubsan|\bcorrig|\bcorreg|\bcomplet|\baclar")


def inadmision_en_antecedentes(apertura: AperturaLLM, ing: Ingesta) -> list[str]:
    """Avisa (no bloquea) si el expediente trae el auto que inadmitió la tutela o la subsanación del accionante y los
    antecedentes que escribió el modelo no cuentan la inadmisión ni su corrección: el juez debe saber que falta."""
    usados = [d for d in ing.documentos if not d.ruido and d.doc_id not in ing.docs_ajenos]
    texto = normalizar_texto(apertura.antecedentes_hechos, False)
    avisos = []
    for rol, raices, falta in (
        ("auto_inadmisorio", _RAICES_DE_INADMISION, "que el juzgado inadmitió la tutela"),
        ("subsanacion", _RAICES_DE_SUBSANACION, "que el accionante corrigió o completó la tutela"),
    ):
        docs = [d for d in usados if d.rol == rol]
        if docs and not raices.search(texto):
            etiqueta = "el auto inadmisorio" if rol == "auto_inadmisorio" else "la subsanación del accionante"
            nombres = ", ".join(d.nombre for d in docs)
            avisos.append(
                f"{ALERTA}El expediente trae {etiqueta} ({nombres}) y los antecedentes no cuentan {falta}; "
                "verifique el trámite de primera instancia."
            )
    return avisos


def _identificadores(
    texto: str, normas_del_caso: frozenset[tuple[str, str]] | None = None
) -> tuple[set[str], dict[str, bool], set[tuple[int, int, int]]]:
    """Radicados, números largos (con su carácter de monto) y fechas de un texto. Con `normas_del_caso` (el texto del modelo)
    se descartan antes las referencias a normas que los documentos no citan: su número y su fecha no son datos del caso."""
    texto = lectura.normalizar_miles(texto)
    if normas_del_caso is not None:
        texto = lectura.sin_normas(texto, normas_del_caso)
    cuis = {re.sub(r"\D", "", m) for m in _CUI.findall(texto)}
    resto = _CUI.sub(" ", texto)
    return cuis, lectura.numeros_largos(resto), lectura.fechas(resto)


def _fecha_valida(f: tuple[int, int, int]) -> bool:
    try:
        date(*f)
    except ValueError:
        return False
    return True


def _con_puntos(n: str) -> str:
    return f"{int(n):,}".replace(",", ".")


def datos_ajenos(texto: str, ing: Ingesta) -> list[str]:
    visibles = "\n\n".join(ing.textos_visibles())
    cuis_doc, nums_doc, fechas_doc = _identificadores(visibles)
    meta = ing.metadatos
    cuis_doc |= {re.sub(r"\D", "", c) for c in (meta.cui_1a, meta.cui_2a) if c}
    fechas_doc |= {
        tuple(int(x) for x in v[:10].split("-"))
        for v in meta.fechas.model_dump().values()
        if v and re.match(r"\d{4}-\d{2}-\d{2}", v)
    }

    cuis, nums, fechas = _identificadores(texto, lectura.normas_del_caso(visibles))
    msgs = [
        f"{BLOQUEA}El radicado {c} que aparece en el texto no figura en ningún documento del caso."
        for c in sorted(cuis - cuis_doc)
    ]
    for n in sorted(nums.keys() - nums_doc.keys()):
        if nums[n]:
            msgs.append(
                f"{BLOQUEA}La cifra ${_con_puntos(n)} que aparece en el texto no figura en ningún documento del caso; "
                "use las cifras del expediente tal cual, sin recalcularlas, o suprímala."
            )
        else:
            msgs.append(
                f"{BLOQUEA}El número {n} (cédula, NIT u otro identificador de 6 o más dígitos) que aparece en el texto "
                "no figura en ningún documento del caso."
            )
    for a, m, d in sorted(fechas - fechas_doc):
        if _fecha_valida((a, m, d)):
            msgs.append(f"{BLOQUEA}La fecha {d:02d}/{m:02d}/{a} que aparece en el texto no figura en ningún documento del caso.")
        else:
            msgs.append(f"{BLOQUEA}La fecha {d:02d}/{m:02d}/{a} que aparece en el texto no es una fecha válida.")
    return msgs


_MARCA_DE_PARTE = re.compile(r"\b(?:accionad[oa]s?|vinculad[oa]s?|demandad[oa]s?|accionantes?|peticionari[oa]s?)\b")
_MARCA_DE_CASO = re.compile(
    r"\b(?:presente\s+(?:caso|asunto|proceso|tutela|accion)|este\s+(?:caso|asunto)|caso\s+(?:concreto|bajo\s+estudio|sub\s+examine)"
    r"|expediente)\b"
)
MAX_CHARS_ORACION_CITADA = 110


def _identifica_a_la_parte(norm: str, m: re.Match[str]) -> bool:
    cerca = " ".join([*norm[: m.start()].split()[-3:], *norm[m.end() :].split()[:4]])
    return bool(_MARCA_DE_PARTE.search(cerca) or _MARCA_DE_CASO.search(norm))


def _menciones_de_la_parte(campos: list[str], patron: re.Pattern[str]) -> list[tuple[str, bool]]:
    """Cada oración que nombra a la parte, con si alguna de sus apariciones del nombre identifica a la parte concreta."""
    menciones = []
    for campo in campos:
        for inicio, fin, _ in _oraciones(campo):
            oracion = campo[inicio:fin]
            norm = f" {normalizar_texto(oracion, False)} "
            apariciones = list(patron.finditer(norm))
            if apariciones:
                menciones.append((oracion, any(_identifica_a_la_parte(norm, m) for m in apariciones)))
    return menciones


def guardia_p3(consideraciones: ConsideracionesLLM, metadatos: Metadatos) -> list[str]:
    bloques = consideraciones.bloques
    campos = [consideraciones.procedibilidad, *(b.titulo for b in bloques), *(b.texto for b in bloques)]
    texto = "\n".join(campos)
    norm = f" {normalizar_texto(texto, False)} "
    partes = [("al accionante", metadatos.accionante), ("al agente oficioso", metadatos.agente_oficioso)]
    partes += [("a una accionada", n) for n in metadatos.accionadas]
    partes += [("a una vinculada", n) for n in metadatos.vinculadas]
    msgs: list[str] = []
    for rol, nombre in partes:
        patron = lectura.patron_de_nombre(nombre or "")
        if patron is None or not patron.search(norm):
            continue
        menciones = _menciones_de_la_parte(campos, patron)
        if menciones and lectura.es_institucion_nacional(nombre):
            menciones = [x for x in menciones if x[1]]
            if not menciones:
                continue
        frase = ""
        if menciones:
            frase = f" (en «{' '.join(menciones[0][0].split())[:MAX_CHARS_ORACION_CITADA]}»)"
        msgs.append(
            f"{BLOQUEA}Las consideraciones mencionan {rol} «{nombre}»{frase}; el análisis doctrinal no puede contener datos del caso."
        )
    cuis_caso = {re.sub(r"\D", "", c) for c in (metadatos.cui_1a, metadatos.cui_2a) if c}
    for c in sorted({re.sub(r"\D", "", m) for m in _CUI.findall(texto)} & cuis_caso):
        msgs.append(f"{BLOQUEA}Las consideraciones contienen el radicado del caso ({c}); no puede aparecer en el análisis doctrinal.")
    return msgs


def _marcadores_mal_formados(texto: str) -> list[str]:
    return [
        f"{BLOQUEA}Marcador de cita mal formado «{m}»; use exactamente [[CITA:id]]."
        for m in _MARCADOR_LAXO.findall(texto)
        if not _MARCADOR.fullmatch(m)
    ]


def _menciones_sueltas(texto: str) -> tuple[set[str], set[tuple[str, int]]]:
    fuera = _MARCADOR_CUALQUIERA.sub(" ", texto)
    return sentencias_en_texto(fuera), lectura.siglas_sin_anio(fuera)


def _texto_caso(caso: CasoConcretoLLM) -> str:
    return "\n\n".join([caso.problema_juridico, *(p.texto for p in caso.parrafos), caso.conclusion])


def subconjunto_citas(caso: CasoConcretoLLM, citas: list[CitaVerificada], ing: Ingesta | None = None) -> list[str]:
    texto = _texto_caso(caso)
    por_id = {c.id: c for c in citas}
    validas = [c for c in citas if c.estado in ("ok", "alerta")]
    claves = {c.sentencia_norm for c in validas if c.sentencia_norm}
    numeros = {(c.tipo, c.numero) for c in validas}
    msgs = _marcadores_mal_formados(texto)
    for id_ in dict.fromkeys(_MARCADOR.findall(texto)):
        cita = por_id.get(id_)
        if cita is None:
            msgs.append(f"{BLOQUEA}El marcador [[CITA:{id_}]] no corresponde a ninguna cita verificada.")
        elif cita.estado == "rechazada":
            msgs.append(f"{BLOQUEA}El marcador [[CITA:{id_}]] usa una cita rechazada ({cita.sentencia_original}).")
    completas, sin_anio = _menciones_sueltas(texto)
    codigos_del_caso = lectura.siglas_de_codigo("\n\n".join(ing.textos_visibles())) if ing is not None else set()
    codigos_del_caso -= lectura.siglas_presentadas_como_sentencia(texto)
    for clave in sorted(completas - claves):
        msgs.append(
            f"{BLOQUEA}La sentencia {clave} se menciona fuera de un marcador y no está entre las citas verificadas."
        )
    for tipo, numero in sorted(sin_anio - numeros - codigos_del_caso):
        msgs.append(
            f"{BLOQUEA}La sentencia {tipo}-{numero:03d} se menciona sin año y no está entre las citas verificadas."
        )
    return msgs


def cita_verificada_en_caso(caso: CasoConcretoLLM, citas: list[CitaVerificada], permitir_alerta: bool) -> list[str]:
    utilizables = [c for c in citas if c.estado == "ok" or (permitir_alerta and c.estado == "alerta")]
    if not utilizables:
        return [
            f"{ALERTA}No hay ninguna cita verificada utilizable para el caso concreto; esta sección queda sin "
            "jurisprudencia citada. Revise las citas de las consideraciones."
        ]
    ids = {c.id for c in utilizables}
    if ids & set(_MARCADOR.findall("\n".join(p.texto for p in caso.parrafos))):
        return []
    disponibles = ", ".join(f"[[CITA:{c.id}]] ({c.sentencia_original})" for c in utilizables)
    return [
        f"{BLOQUEA}Ningún párrafo del caso concreto contiene un marcador de una cita verificada. Regla: al menos un "
        "argumento de fondo debe cerrar con la regla jurisprudencial que lo respalda, citada solo con su marcador "
        "[[CITA:id]]; el sistema inserta el fragmento verificado, de modo que no lo transcriba ni lo ponga entre "
        f"comillas. Citas utilizables: {disponibles}."
    ]


_COMILLAS = re.compile(r"«([^»\n]+)»|“([^”\n]+)”|\"([^\"\n]+)\"")


def pasajes_entre_comillas(caso: CasoConcretoLLM, ing: Ingesta, citas: list[CitaVerificada]) -> list[str]:
    campos = {"problema jurídico": caso.problema_juridico}
    campos.update({f"párrafo {i}": p.texto for i, p in enumerate(caso.parrafos, 1)})
    campos["conclusión"] = caso.conclusion
    corpus: str | None = None
    msgs: list[str] = []
    for campo, texto in campos.items():
        for m in _COMILLAS.finditer(texto):
            pasaje = next(g for g in m.groups() if g is not None).strip()
            if contar_palabras(pasaje) < MIN_PALABRAS_PASAJE:
                continue
            if corpus is None:
                corpus = "\n\n".join(ing.textos_visibles())
            cob = cobertura(pasaje, corpus, NGRAMA_ANCLA)
            if cob is None or cob >= COBERTURA_ANCLA:
                continue
            inicio = " ".join(pasaje.split())[:70]
            origen = next(
                (c for c in citas if (cobertura(pasaje, c.texto_citado, NGRAMA_ANCLA) or 0) >= COBERTURA_PASAJE_CITA),
                None,
            )
            if origen is not None:
                msgs.append(
                    f"{BLOQUEA}Caso concreto, {campo}: el pasaje entre comillas «{inicio}» reproduce el texto de la cita "
                    f"{origen.id} ({origen.sentencia_original}). Regla: la jurisprudencia se cita solo con su marcador "
                    f"[[CITA:{origen.id}]]; el sistema inserta el fragmento verificado, así que no transcriba sentencias."
                )
            else:
                msgs.append(
                    f"{BLOQUEA}Caso concreto, {campo}: el pasaje entre comillas «{inicio}» no consta en el expediente ni "
                    "en la decisión. Regla: lo que va entre comillas debe copiarse literalmente de los documentos del "
                    "caso; la jurisprudencia se cita solo con [[CITA:id]], las normas por su número y año y lo demás se "
                    "formula sin comillas."
                )
    return msgs[:MAX_LINEAS_CITADAS]


_UNIDAD_PLAZO = {
    "horas_habiles": ("f", "hora", "hora hábil", "horas hábiles"),
    "horas": ("f", "hora", "hora", "horas"),
    "dias_habiles": ("m", "dia", "día hábil", "días hábiles"),
    "dias": ("m", "dia", "día", "días"),
}


def _menciona_plazo(norm: str, plazo: Plazo) -> bool:
    genero, raiz, *_ = _UNIDAD_PLAZO[plazo.unidad]
    formas = {str(plazo.n)}
    if 0 <= plazo.n < 1_000_000:
        formas.add(normalizar_texto(numero_a_letras(plazo.n, genero), False))
    if plazo.n == 1:
        formas |= {"un", "una", "uno"}
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(f)}(?:\s+\S+){{0,2}}?\s+{raiz}s?\b", norm) for f in formas
    )


def plazos_en_caso(caso: CasoConcretoLLM, decision: Decision) -> list[str]:
    norm = normalizar_texto("\n".join(p.texto for p in caso.parrafos), False)
    sin_mencion: dict[tuple[int, str], list[int]] = {}
    for i, o in enumerate(decision.ordenes, 1):
        if o.verbo == "ORDENAR" and not o.mismo_termino and not _menciona_plazo(norm, o.plazo):
            sin_mencion.setdefault((o.plazo.n, o.plazo.unidad), []).append(i)
    msgs = []
    for (n, unidad), numeros in sin_mencion.items():
        etiqueta = _UNIDAD_PLAZO[unidad][2] if n == 1 else _UNIDAD_PLAZO[unidad][3]
        orden = f"la orden {numeros[0]}" if len(numeros) == 1 else f"las órdenes {', '.join(map(str, numeros[:-1]))} y {numeros[-1]}"
        msgs.append(
            f"{ALERTA}El caso concreto no menciona el plazo de {n} {etiqueta} que la decisión fija en {orden}; la "
            "motivación debe reflejar el alcance y el plazo de las órdenes."
        )
    return msgs


def marcadores_consideraciones(cons: ConsideracionesLLM) -> list[str]:
    texto = "\n".join([cons.procedibilidad, *(f"{b.titulo}\n{b.texto}" for b in cons.bloques)])
    ids = [c.id for c in cons.citas]
    msgs = _marcadores_mal_formados(texto)
    for id_ in sorted({i for i in ids if ids.count(i) > 1}):
        msgs.append(f"{BLOQUEA}El id de cita «{id_}» está repetido.")
    usados = list(dict.fromkeys(_MARCADOR.findall(texto)))
    for id_ in usados:
        if id_ not in ids:
            msgs.append(f"{BLOQUEA}El marcador [[CITA:{id_}]] no corresponde a ninguna cita propuesta.")
    for c in cons.citas:
        if c.id not in usados:
            msgs.append(f"{BLOQUEA}La cita {c.id} ({c.sentencia}) no se usa en ningún marcador del texto.")
    completas, sin_anio = _menciones_sueltas(texto)
    for clave in sorted(completas):
        msgs.append(f"{BLOQUEA}La sentencia {clave} se menciona fuera de un marcador; use [[CITA:id]].")
    for tipo, numero in sorted(sin_anio):
        msgs.append(f"{BLOQUEA}La sentencia {tipo}-{numero:03d} se menciona fuera de un marcador; use [[CITA:id]].")
    return msgs


def _nombre_cita(c: CitaVerificada) -> str:
    if c.tipo and c.numero and c.anio:
        return f"{c.tipo}-{c.numero:03d} de {c.anio}"
    return c.sentencia_original


def _detalle_cita(c: CitaVerificada) -> str:
    motivos = [m for m in c.motivos if not m.startswith(PREFIJO_REGLA)]
    pasaje = [m for m in motivos if c.pasaje_cercano and c.pasaje_cercano in m]
    otros = " ".join(m for m in motivos if m not in pasaje)
    cupo = max(MIN_CHARS_MOTIVOS_EN_MINIMO, MAX_CHARS_CITA_EN_MINIMO - sum(map(len, pasaje)))
    if len(otros) > cupo:
        otros = otros[:cupo].rstrip() + "…"
    return " ".join(x for x in (otros, *pasaje) if x) or "sin detalle."


def _ids_repetidas(citas: list[CitaVerificada]) -> list[str]:
    textos = [f" {normalizar_texto(c.texto_citado)} " for c in citas]
    contadas: list[str] = []
    repetidas: set[int] = set()
    for k in sorted(range(len(citas)), key=lambda k: -len(textos[k])):
        if any(textos[k] in otra for otra in contadas):
            repetidas.add(k)
        else:
            contadas.append(textos[k])
    return [c.id for k, c in enumerate(citas) if k in repetidas]


def citas_sin_acceso(citas: Iterable[CitaVerificada]) -> list[CitaVerificada]:
    """Las que no se pudieron verificar porque el servidor no obtuvo la página de la relatoría (403, red, tiempo agotado,
    respuesta que no es la providencia): la causa no es su texto, así que repetir la redacción no las arregla."""
    return [c for c in citas if c.relatoria == "inaccesible" and c.estado == "alerta"]


def recuento_de_citas(citas: list[CitaVerificada]) -> tuple[int, list[str], list[CitaVerificada]]:
    """Las verificadas distintas, los ids de las repetidas o contenidas en otra y las que no se pudieron verificar por falta de acceso."""
    verificadas = [c for c in citas if c.estado == "ok"]
    repetidas = _ids_repetidas(verificadas)
    return len(verificadas) - len(repetidas), repetidas, citas_sin_acceso(citas)


def minimo_cumplido(citas: Iterable[CitaVerificada], minimo: int) -> bool:
    """Las verificadas distintas bastan para el mínimo (y son al menos una), sin el perdón de las que no se pudieron verificar por acceso."""
    return recuento_de_citas(list(citas))[0] >= max(minimo, 1)


def faltan_citas(citas: Iterable[CitaVerificada], minimo: int) -> int:
    """Cuántas citas de jurisprudencia faltan para el mínimo, contando las verificadas distintas y las que solo quedaron sin
    verificar porque la relatoría no respondió (esas ya llevan su propio marcador en el documento)."""
    ok, _, sin_acceso = recuento_de_citas(list(citas))
    return max(0, minimo - ok - len(sin_acceso))


def por_confirmar(citas: Iterable[CitaVerificada]) -> list[CitaVerificada]:
    """Las citas «para revisar» que el juez puede confirmar con un clic (judicabot#288): el código leyó la sentencia, el pasaje que eligió
    existe en la decisión de la mayoría y solo su cercanía con la regla quedó bajo la barra (``UMBRAL_CUENTA``). No lo son las rechazadas
    (ningún pasaje pertinente), las que no se pudieron verificar por falta de acceso ni las que no se pudieron ubicar en la mayoría:
    ahí no hay un pasaje elegido que confirmar."""
    return [c for c in citas if c.pasaje_del_sistema_a_revisar]


def bastan_las_confirmaciones(citas: Iterable[CitaVerificada], minimo: int) -> bool:
    """Las verificadas no alcanzan el mínimo, pero con la confirmación del juez de los pasajes que puede confirmar sí: el faltante se
    resuelve con una lectura suya, no con un modelo que busque otro pasaje. Cuenta como el mínimo (cita distinta, sin las repetidas o
    contenidas en otra) lo que contaría de estar confirmadas."""
    citas = list(citas)
    if minimo < 1 or recuento_de_citas(citas)[0] >= minimo:
        return False
    confirmadas = [c.model_copy(update={"estado": "ok"}) if c.pasaje_del_sistema_a_revisar else c for c in citas]
    return recuento_de_citas(confirmadas)[0] >= minimo


def frase_de_confirmaciones(citas: Iterable[CitaVerificada], minimo: int) -> str:
    """«falta 1 confirmación del juez» / «faltan 2 confirmaciones del juez»: las que faltan para cubrir el mínimo (la misma cuenta de
    ``faltan`` que devuelve la confirmación de una cita)."""
    n = max(0, minimo - recuento_de_citas(list(citas))[0])
    return "falta 1 confirmación del juez" if n == 1 else f"faltan {n} confirmaciones del juez"


def contexto_de_citas(cons: ConsideracionesLLM) -> dict[str, str]:
    """Por id de cita, las oraciones de V que la invocan sin el marcador: la regla que la prosa le atribuye."""
    contexto: dict[str, list[str]] = {}
    for texto in (cons.procedibilidad, *(b.texto for b in cons.bloques)):
        for oracion in _FIN_ORACION.split(texto):
            for id_ in dict.fromkeys(_MARCADOR.findall(oracion)):
                contexto.setdefault(id_, []).append(" ".join(_MARCADOR.sub("sentencia citada", oracion).split()))
    return {id_: " ".join(oraciones) for id_, oraciones in contexto.items()}


def minimo_citas_ok(citas: Iterable[CitaVerificada], minimo: int, min_palabras: int) -> list[str]:
    citas = list(citas)
    ok, repetidas, sin_acceso = recuento_de_citas(citas)
    if ok >= max(minimo, 1):
        return []
    if ok >= minimo:
        return [f"{ALERTA}Las consideraciones no tienen ninguna cita verificada; revise la jurisprudencia que las respalda."]
    if ok + len(sin_acceso) >= minimo:
        nombres = ", ".join(f"{c.id} ({_nombre_cita(c)})" for c in sin_acceso)
        no_se_pudo = "no se pudo verificar" if len(sin_acceso) == 1 else "no se pudieron verificar"
        return [
            f"{ALERTA}Las consideraciones tienen {ok} {'cita verificada' if ok == 1 else 'citas verificadas'} y "
            f"{'se exige' if minimo == 1 else 'se exigen'} al menos {minimo}: el mínimo no se cumple. "
            f"{'La cita' if len(sin_acceso) == 1 else 'Las citas'} {nombres} "
            f"{no_se_pudo} porque la relatoría de la Corte no respondió desde el servidor (no {'está rechazada' if len(sin_acceso) == 1 else 'están rechazadas'}; "
            "el sistema no repite la redacción, porque la causa es el acceso y no el texto). Verifique "
            f"{'esa cita' if len(sin_acceso) == 1 else 'esas citas'} en la relatoría antes de firmar ({len(sin_acceso)} por revisar)."
        ]
    rechazadas = sum(1 for c in citas if c.estado == "rechazada")
    para_revisar = sum(1 for c in citas if c.estado == "alerta")
    detalle = "".join(
        f"\n- Cita {c.id} ({c.sentencia_original}, {_ESTADO_EN_MINIMO[c.estado]}): {_detalle_cita(c)}"
        for c in citas
        if c.estado != "ok"
    )
    distintas = (" distinta" if ok == 1 else " distintas") if repetidas else ""
    contenidas = f"; repetidas o contenidas en otra cita verificada: {', '.join(repetidas)}" if repetidas else ""
    if bastan_las_confirmaciones(citas, minimo):
        pasajes = por_confirmar(citas)
        faltan_juez = frase_de_confirmaciones(citas, minimo)
        return [
            f"{BLOQUEA}Las consideraciones tienen {ok} {'cita verificada' if ok == 1 else 'citas verificadas'}{distintas}; "
            f"{'se exige' if minimo == 1 else 'se exigen'} al menos {minimo} (propuestas: {len(citas)}; rechazadas: {rechazadas}; "
            f"para revisar: {para_revisar}{contenidas}, que no cuentan). {faltan_juez[:1].upper()}{faltan_juez[1:]}: "
            f"hay {cuenta(len(pasajes), 'pasaje', 'pasajes')} «para revisar» que el sistema eligió en la sentencia y que el juez puede confirmar con "
            f"un clic en la cita ({', '.join(c.id for c in pasajes)}); el que lea y respalde su regla cuenta como verificado. "
            "No se repite la redacción: otra llamada al modelo no sustituye esa confirmación. Mientras no se confirmen, el documento "
            "conserva la marca de falta de citas de jurisprudencia y este bloqueo."
            + (f" Citas que no cuentan:{detalle}\n" if detalle else "")
        ]
    faltan = minimo - len(citas)
    propuestas = "No se propuso ninguna cita" if not citas else f"Se {'propuso' if len(citas) == 1 else 'propusieron'} solo {len(citas)}"
    agregar = (
        f" {propuestas}: agregue {cuenta(faltan, 'cita más', 'citas más')}, de sentencias distintas que conozca con certeza "
        "(si no recuerda el texto literal, deje `texto_citado` vacío y escriba la `regla` que respalda: el sistema toma el pasaje "
        f"de la propia sentencia y solo lo cuenta si su cercanía léxica con la regla llega al {UMBRAL_CUENTA:.0%}, así que enuncie la "
        "regla con los conceptos jurídicos concretos que esa sentencia desarrolla), sin inventar ni acortar fragmentos."
        if faltan > 0
        else ""
    )
    return [
        f"{BLOQUEA}Las consideraciones tienen {ok} {'cita verificada' if ok == 1 else 'citas verificadas'}{distintas}; "
        f"{'se exige' if minimo == 1 else 'se exigen'} al menos {minimo} (propuestas: {len(citas)}; rechazadas: {rechazadas}; para revisar: {para_revisar}"
        f"{contenidas}, que no cuentan)."
        + (f" Citas que no cuentan:{detalle}\n" if detalle else " ")
        + (agregar.lstrip() + " " if agregar else "")
        + "Regla: cada cita es un fragmento literal de la ratio decidendi de la sentencia, de una a tres "
        f"frases completas y de al menos {cuenta(min_palabras, 'palabra')}, tomado de la parte de la mayoría (no de un salvamento "
        "ni de una aclaración de voto) y que no sea texto de la Constitución, de un decreto ni de una ley. "
        "Sustituya las citas rechazadas o insuficientes por otras que cumplan la regla y no acorte el fragmento "
        "para que pase."
    ]


_JURISPRUDENCIA_HA = re.compile(
    r"\bla\s+jurisprudencia\b"
    r"(?:\s+(?:constitucional|pac[ií]fica|reiterada|uniforme|de\s+(?:la|esta)\s+corte(?:\s+constitucional)?|de\s+esta\s+corporaci[oó]n))*"
    r"[\s,]*(?:(?:de\s+(?:manera|forma|modo)\s+\w+|\w+mente)[\s,]*)*\bhan?\b",
    re.IGNORECASE,
)
_FIN_ORACION = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡«\"“])|\n+")


def jurisprudencia_sin_cita(texto: str, campo: str) -> list[str]:
    msgs: list[str] = []
    for oracion in _FIN_ORACION.split(texto):
        if _JURISPRUDENCIA_HA.search(oracion) and not _MARCADOR.search(oracion):
            inicio = " ".join(oracion.split())[:80]
            msgs.append(
                f"{ALERTA}{campo}: la oración «{inicio}» atribuye una regla a «la jurisprudencia» sin un marcador "
                "[[CITA:id]] en la misma oración; respáldela con una cita verificada o formúlela sin atribuirla."
            )
    return msgs[:MAX_LINEAS_CITADAS]


def _contiene_raiz(norm: str, patron: str) -> bool:
    return re.search(rf"(?<![a-zñ0-9]){patron}", norm) is not None


_NO_PRECEDE = r"(?<![a-zñáéíóú0-9])"
_NEGADOR_PREVIO = re.compile(
    r"\b(?:no|tampoco|ni|nunca|jam[aá]s|en\s+modo\s+alguno)(?:\s+(?:se|le|les|lo|la))*\s*$"
)
_CONDICIONAL_PREVIO = re.compile(
    r"(?:^|[,;:(«\"“—–-]\s*|[.!?]\s+|\b(?:y|e|o|pero|pues|porque|que|aun|aún|incluso|máxime|como"
    r"|es\s+decir)\s+)(?:solo\s+|sólo\s+)?si\b(?!\s+bien)[^.;]{0,80}$"
)


_CONDICIONAL_EXCEPTO = re.compile(
    r"\b(?:salvo(?:\s+que|\s+si)?|excepto(?:\s+que|\s+si)?|siempre\s+y\s+cuando|a\s+menos\s+que|con\s+tal\s+de\s+que"
    r"|(?:[uú]nicamente|solamente|s[oó]lo|solo)\s+(?:si|cuando|en\s+caso)"
    r"|caso\s+en\s+el\s+cual|en\s+cuyo\s+caso|en\s+tal\s+caso|en\s+ese\s+caso)\b[^.;!?]{0,80}$"
)
_HIPOTETICO_PREVIO = re.compile(
    r"(?<!dicho )(?<!expresado )(?<!decirlo )"
    r"\b(?:de\s+lo\s+contrario|en\s+caso\s+contrario|de\s+otro\s+modo|so\s+pena)\b[^.!?;]{0,60}$"
)
_SI_POSTERIOR = re.compile(
    r"[^.;!?]{0,60}?\b(?:(?:solo|s[oó]lo|[uú]nicamente|solamente)\s+si|siempre\s+(?:que|y\s+cuando)"
    r"|a\s+condici[oó]n\s+de\s+que|en\s+caso\s+de\s+que)\b"
)
_MARCA_PARCIAL = re.compile(r"\b(?:dem[aá]s|restantes)\b")
_CONCESION = re.compile(
    r"\b(?:ampar|tutel)(?:ar[aá]n?|ar[ií]an?|ar|ando)\b|\bampar(?:an?)\b"
    r"|\bconceder(?:[aá]n?)?\s+(?:la\s+|el\s+)?(?:tutela|protecci[oó]n|amparo)\b"
)
# Qué se niega. Si es el amparo mismo, la negación contradice AMPARAR; si es una pretensión accesoria («el tratamiento
# integral», «la exoneración de copagos»), es una negación parcial legítima.
# Eso se decide por el núcleo («amparo», «tutela», «acción»…), no por las palabras que lo preceden: tras el determinante caben
# hasta tres palabras sueltas («el citado amparo», «la presente acción de tutela», «cualquier tutela», «ahora el amparo») y, si
# tras ellas viene el núcleo, lo que se niega es el amparo mismo. Solo si antes del núcleo hay una preposición o una conjunción
# («el tratamiento integral de la tutela», «el transporte pues la tutela…»), o más de tres palabras, el núcleo es de otra frase y
# lo negado es una pretensión accesoria. Decidirlo por una lista de determinantes dejaba pasar la negación del amparo mismo con
# cada palabra que la lista no traía, y la lista no se acababa nunca.
# Cada palabra se lee de una sola forma (determinante, palabra suelta o corte): «la totalidad de» no absorbe el artículo que sigue
# (lo toma la iteración siguiente) y las palabras sueltas excluyen a los determinantes. Con alternativas solapadas bajo un
# cuantificador, un texto que no casa costaría 2^n pasos.
_DET_PALABRA = (
    r"(?:[a-zñáéíóú]+mente|también|además|asimismo|entonces|el|la|los|las|su|sus|un|una|todas?|todos?|tales"
    r"|dich[oa]s?|estas?|estos?|este|esas?|esos?|ese|aquel(?:l[ao]s?)?)"
)
_DETERMINANTE = rf"(?:(?:{_DET_PALABRA}|la\s+totalidad\s+del?)\s+)*"
# Las preposiciones y conjunciones de las que nace una frase nueva. `_SIN_COMPLEMENTO` (lo que sigue a «negará») y
# `_CORTE` (lo que corta las palabras sueltas) parten de la misma lista para no desalinearse. `_CORTE` añade los relativos y
# subordinantes («cuando», «cuyo», «donde»…) y los pronombres «se», «le», «les», que también abren una frase nueva.
_NEXO = r"por|en|con|pues|porque|ya|dado|sin|para|ante|al|a|y|e|o|que|como|aunque|pero|si"
_CORTE = (
    rf"(?:{_NEXO}|de|del|u|ni|se|le|les|respecto|sobre|contra|desde|hasta|entre|seg[uú]n|cuando|mientras|mediante|durante"
    r"|tras|bajo|hacia|salvo|excepto|donde|cual(?:es)?|quienes?|cuy[oa]s?)"
)
# Una palabra suelta no es determinante ni corte: así cada palabra tiene una sola lectura y las palabras sueltas son un `{0,3}`
# aparte, no una alternativa más del `(?:…)*`. Los determinantes que siguen a una palabra suelta («solo el amparo») no gastan
# ninguna de las tres.
_RELLENO = rf"(?:(?!{_DET_PALABRA}\b|{_CORTE}\b)[a-zñáéíóú]+\s+{_DETERMINANTE}){{0,3}}"
_PRETENSION_GENERICA = r"(?:pretensi[oó]n(?:es)?|s[uú]plicas?|solicitud(?:es)?|petici[oó]n(?:es)?|pedimentos?|reclamaci[oó]n(?:es)?|demanda)"
# «las pretensiones accesorias» no es el amparo mismo: la pretensión que el adjetivo califica de accesoria es la que se niega.
_ADJETIVO_ACCESORIO = r"(?:accesori|adicional|subsidiari|complementari)"
# Lo que sigue a «pretensiones de / solicitud de / petición de…» se lee con la misma regla que lo que sigue a «negará»: determinantes
# y hasta tres palabras sueltas («de la presente acción», «de esta acción», «del citado amparo») y, tras ellas, el núcleo
# («acción», «tutela», «amparo», «protección», o la parte: «accionante», «actor», «demandante», «peticionario», en plural también).
_AMPARO_COMO_OBJETO = (
    rf"{_DETERMINANTE}{_RELLENO}(?:amparos?|tutelas?|acci(?:[oó]n|ones)|protecci(?:[oó]n|ones)|accionantes?|actor(?:es|as?)?"
    r"|demandantes?|peticionari\w+)"
)
_ES_EL_AMPARO = re.compile(
    rf"\s*{_DETERMINANTE}{_RELLENO}(?:(?:amparos?|tutelas?|protecci(?:[oó]n|ones)|acci(?:[oó]n|ones)|derechos?)\b"
    rf"|{_PRETENSION_GENERICA}\b(?!\s+(?:de|del)\s+(?!{_AMPARO_COMO_OBJETO}\b))(?!\s+{_ADJETIVO_ACCESORIO})"
    r"|lo\s+(?:solicitado|pedido|pretendido|impetrado|reclamado|demandado))"
)
_SIN_COMPLEMENTO = re.compile(rf"\s*(?:$|[,.;:!?)»\"]|(?:{_NEXO}|toda\s+vez)\b)")
_PALABRA_SUSTANTIVA = re.compile(rf"\s*{_DETERMINANTE}(?:lo\s+)?[a-zñáéíóú]{{3,}}")


def _niega_pretension_accesoria(texto: str, m: re.Match[str]) -> bool:
    if _SIN_COMPLEMENTO.match(texto, m.end()) or _ES_EL_AMPARO.match(texto, m.end()):
        return False
    return _PALABRA_SUSTANTIVA.match(texto, m.end()) is not None


@lru_cache(maxsize=8)
def _hay_concesion(texto: str) -> bool:
    """¿La conclusión anuncia una concesión del amparo que no niega ni condiciona? Se calcula una vez por texto y no una vez
    por cada «negará», que la recorrería entera tantas veces como negaciones tenga."""
    return any(not _excusada(texto, g.start()) and not _SI_POSTERIOR.match(texto, g.end()) for g in _CONCESION.finditer(texto))


def _negacion_parcial(texto: str, m: re.Match[str], decision: Decision) -> bool:
    # Confirmar un amparo ya es conceder: no hace falta que la conclusión lo vuelva a anunciar.
    if decision.resultado != "CONFIRMAR" and not _hay_concesion(texto):
        return False
    if _niega_pretension_accesoria(texto, m):
        return True
    ini = max(texto.rfind(c, 0, m.start()) for c in ".;!?") + 1
    fins = [k for k in (texto.find(c, m.end()) for c in ".;!?") if k != -1]
    fin = min(fins) if fins else len(texto)
    return bool(_MARCA_PARCIAL.search(texto[max(ini, m.start() - 80) : min(fin, m.end() + 80)]))


# Cada excusa empieza como mucho ~100 caracteres antes de lo que excusa (su palabra clave y «[^.;]{0,80}$», sobre texto con
# los espacios ya normalizados): se busca solo en esa ventana y no desde el principio por cada coincidencia. Buscar con
# `pos`/`endpos` no es recortar: «^» sigue siendo el inicio real y «\b» y las búsquedas hacia atrás ven lo anterior.
_VENTANA_EXCUSA = 200


def _excusada(texto: str, inicio: int) -> bool:
    desde = max(0, inicio - _VENTANA_EXCUSA)
    return bool(
        _NEGADOR_PREVIO.search(texto[max(0, inicio - 40) : inicio])
        or _HIPOTETICO_PREVIO.search(texto, desde, inicio)
        or _CONDICIONAL_PREVIO.search(texto, desde, inicio)
        or _CONDICIONAL_EXCEPTO.search(texto, desde, inicio)
    )


# --- #89: tipo de carencia --------------------------------------------------------------------------------------------
# Entre «la carencia» y el tipo solo caben palabras de una lista cerrada («actual de objeto por», «al configurarse un») y comas:
# así, el tipo que se declara es, sin ambigüedad, el que sigue a esa fórmula. «…por situación sobreviniente, distinta del hecho
# superado» o «…por daño consumado, y no por hecho superado» no declaran el hecho superado: antes de él hay otro tipo, una
# negación o una palabra que no es de la fórmula. Cada palabra se lee de una sola forma («de» y «del», «a» y «al» se separan
# por el `\b`), así que el `{0,10}` no retrocede más que diez pasos.
_PALABRA_DE_LA_CARENCIA = (
    r"(?:actual|objeto|de|del|por|ante|tras|al|a|la|el|un|una|en|debido|raz[oó]n|situaci[oó]n|configurarse|configurad[oa]"
    r"|configuraci[oó]n|haberse|existir|existencia|presentarse|presentad[oa]|operad[oa]|acaecid[oa]|ocurrid[oa]|derivad[oa]"
    r"|originad[oa])"
)
_HUECO_CARENCIA = rf"(?:\s*,|\s+{_PALABRA_DE_LA_CARENCIA}\b){{0,10}}\s+"
_CARENCIA = r"declarar(?:á|án|ía|ían)\s+la\s+carencia" + _HUECO_CARENCIA
_CARENCIA_INF = r"declarar\s+la\s+carencia" + _HUECO_CARENCIA
_CLITICO = r"(?:l[aeo]s?)?"
_FUTURO_RESULTADO = {
    "CONFIRMAR": r"confirmar(?:á|án|ía|ían)\b",
    "REVOCAR": r"revocar(?:á|án|ía|ían)\b",
}
_FUTURO_SUSTITUTIVA = {
    "AMPARAR": r"(?:(?:ampar|tutel)ar(?:á|án|ía|ían)\b|conceder(?:á|án)\s+(?:la\s+|el\s+)?(?:tutela|protecci[oó]n|amparo))",
    "NEGAR": r"(?:neg|deneg)ar(?:á|án|ía|ían)\b",
    "IMPROCEDENTE": r"declarar(?:á|án|ía|ían)\s+(?:la\s+)?(?:acci[oó]n\s+(?:de\s+tutela\s+)?)?improcedente",
    **{tipo: _CARENCIA + patron for tipo, patron in _TIPO_DE_CARENCIA.items()},
}
# La misma familia en infinitivo, que es la forma que ordena el prompt («corresponde revocar y negar el amparo»). Se prueba solo
# donde empieza un infinitivo que anuncia el Despacho (`_infinitivos_anunciados`), nunca en cualquier punto del texto.
_INFINITIVO_RESULTADO = {
    "CONFIRMAR": re.compile(rf"confirmar{_CLITICO}\b"),
    "REVOCAR": re.compile(rf"revocar{_CLITICO}\b"),
}
_INFINITIVO_SUSTITUTIVA = {
    "AMPARAR": re.compile(rf"(?:(?:ampar|tutel)ar{_CLITICO}\b|conceder\s+(?:la\s+|el\s+)?(?:tutela|protecci[oó]n|amparo))"),
    "NEGAR": re.compile(rf"(?:neg|deneg)ar{_CLITICO}\b"),
    "IMPROCEDENTE": re.compile(r"declarar\s+(?:la\s+)?(?:acci[oó]n\s+(?:de\s+tutela\s+)?)?improcedente"),
    **{tipo: re.compile(_CARENCIA_INF + patron) for tipo, patron in _TIPO_DE_CARENCIA.items()},
}

# --- #89: cuándo un infinitivo es el resultado que anuncia el Despacho ----------------------------------------------------
# Un infinitivo puede ser lo que anuncia el Despacho («corresponde revocar y negar el amparo»), pero también lo que pide la EPS,
# lo que hizo el a quo o lo que debe hacer un tercero. Buscar a ese otro no converge: la lengua tiene infinitas formas de
# nombrarlo (cada ronda de revisión de esta regla encontró una nueva). Por eso se hace al revés: el infinitivo solo cuenta si la
# oración entera deja sin ambigüedad que lo anuncia el Despacho, y eso se comprueba con listas cerradas:
#   1. La apertura —todo lo que va del comienzo de la oración al disparador— es, entera, una de las formas de `_APERTURA`:
#      conectivos de una lista cerrada y, después, un impersonal («corresponde», «procede», «hay que»…), el dativo del Despacho
#      («a este Despacho le corresponde»), el Despacho como sujeto («el Despacho decide|debe», «el Despacho considera que
#      procede…»), una oración impersonal con «que» («es claro que procede…») o «deber» con el sujeto implícito tras un
#      conectivo («Por lo expuesto, debe…»). Cualquier otra palabra antes del disparador (un tercero, un dativo, una atribución,
#      un «que» de otro, una subordinada, una negación) deja la oración sin examinar.
#   2. El infinitivo sigue al disparador o va coordinado con otros infinitivos de decisión que lo siguen: entre ellos solo hay
#      sus complementos, sin puntuación ni palabras que abran otra cláusula (`_CORTA_LA_CADENA`), y los enlaces de `_ENLACE`.
#   3. El resto de la oración no atribuye nada a nadie (`_ATRIBUCION`: «…, según la EPS», «…, como lo pide la accionada»).
#   4. «Confirmar» y «revocar» recaen sobre una decisión judicial o no llevan objeto, y no son «confirmar que…»; el objeto
#      se reconoce con una forma cerrada (`_OBJETO_JUDICIAL`).
#   5. «Negar», «declarar improcedente» y «declarar la carencia» son enteros: el amparo mismo y, tras él, solo el fin de la oración
#      o una cola cerrada y los enlaces de `_cola_entera`. No se buscan las palabras que acotan una parte: no se acaban.
# Todo lo demás no se examina: es un falso negativo aceptado, porque un falso BLOQUEA detiene el borrador del juez.
#
# Las expresiones de abajo son alternativas de frases fijas. Ninguna frase de una lista es otra frase de la misma lista
# seguida de un separador (por eso no está «así pues», que ya es «así» + «pues»), de modo que cada texto se lee de una sola
# forma y los `(…)*` no retroceden de forma catastrófica.

# Fin de oración: «.», «;», «!» o «?». El punto de una sigla o abreviatura («S.A.», «E.P.S.», «Dr.») no la cierra. Los dos
# puntos tampoco: lo que sigue suele ser lo que dice otro («La EPS concluye: procede confirmar el fallo»).
_ABREVIATURAS = ("dr", "dra", "sr", "sra", "ltda", "cía", "inc")
_FIN_DE_ORACION = re.compile(r"[;!?]|(?<!\b[a-zñ])" + "".join(rf"(?<!\b{a})" for a in _ABREVIATURAS) + r"\.")
_SEP = r"(?:\s*,\s*|\s+)"
# Conectivos y locuciones con que el Despacho abre su conclusión. Solo palabras que no pueden nombrar a otro: nada de «su», de
# pronombres ni de partes; las provisionales («en principio», «a primera vista») tampoco, porque anuncian algo que se descarta.
_CONECTIVO = "(?:" + "|".join((
    r"por\s+(?:todo\s+)?lo\s+(?:expuesto|anterior|dicho|analizado|considerado|explicado|precedente|tanto)",
    r"por\s+(?:tanto|consiguiente|ende|ello|eso|esto)",
    r"por\s+(?:esta|esa)\s+raz[oó]n",
    r"por\s+(?:las\s+(?:anteriores\s+)?|estas\s+|esas\s+)razones(?:\s+(?:expuestas|anteriores|anotadas))?",
    r"en\s+(?:consecuencia|conclusi[oó]n|suma|s[ií]ntesis|definitiva|resumen|efecto)",
    r"en\s+(?:el\s+presente|este|el)\s+(?:caso|asunto)(?:\s+(?:concreto|bajo\s+(?:examen|estudio|an[aá]lisis)))?",
    r"en\s+(?:esta|la\s+presente)\s+(?:instancia|oportunidad)",
    r"en\s+todo\s+caso",
    r"as[ií]\s+las\s+cosas",
    r"as[ií]",
    r"siendo\s+as[ií]",
    r"de\s+(?:este|ese|tal)\s+modo",
    r"de\s+(?:esta|esa|tal)\s+(?:manera|forma|suerte)",
    r"en\s+(?:este|ese)\s+orden(?:\s+de\s+ideas)?",
    r"bajo\s+(?:este|ese)\s+(?:panorama|contexto|entendido)",
    r"bajo\s+(?:las|estas|esas)\s+circunstancias(?:\s+(?:descritas|expuestas|anotadas|anteriores|se[nñ]aladas))?",
    r"(?:conforme|de\s+acuerdo)\s+(?:a|con)\s+lo\s+(?:expuesto|anterior|dicho|analizado|probado|explicado)",
    r"(?:a\s+la\s+luz|en\s+(?:m[eé]rito|virtud|raz[oó]n))\s+de\s+lo\s+(?:expuesto|anterior|analizado|dicho|probado)",
    r"a\s+la\s+luz\s+de(?:l\s+(?:expediente|material\s+probatorio|acervo\s+probatorio)|\s+las\s+pruebas)",
    r"con\s+(?:base|fundamento)\s+en\s+(?:lo\s+(?:expuesto|anterior|analizado|dicho|probado)|el\s+(?:material|acervo)\s+probatorio"
    r"|las\s+pruebas)",
    r"(?:dado|visto)\s+lo\s+(?:anterior|expuesto)",
    r"de\s+lo\s+(?:anterior|expuesto|dicho)",
    r"(?:seg[uú]n|por)\s+lo\s+que\s+(?:consta|obra)\s+en\s+el\s+expediente",
    r"en\s+lo\s+que\s+(?:a\s+este\s+(?:caso|asunto)|al\s+caso\s+concreto)\s+(?:respecta|ata[nñ]e|concierne)",
    r"como\s+(?:ya\s+)?se\s+(?:dijo|expuso|explic[oó]|indic[oó]|anot[oó]|vio|advirti[oó]|se[nñ]al[oó]|analiz[oó]|precis[oó])"
    r"(?:\s+(?:antes|anteriormente|atr[aá]s|arriba|previamente|en\s+precedencia))?",
    r"a\s+esta\s+altura",
    r"entonces|pues|luego|ahora\s+bien|con\s+todo|sin\s+embargo|no\s+obstante|adem[aá]s|asimismo|igualmente|tambi[eé]n",
    r"finalmente|por\s+(?:[uú]ltimo|otra\s+parte)|de\s+otra\s+parte",
    # la opinión del propio Despacho
    r"(?:a\s+(?:juicio|criterio)|en\s+(?:criterio|concepto|opini[oó]n|(?:el\s+)?sentir))\s+(?:del\s+despacho"
    r"|de\s+(?:este\s+(?:despacho|juzgado)|esta\s+(?:sala|judicatura|instancia)|la\s+sala))",
    r"para\s+(?:(?:el|este)\s+despacho|este\s+juzgado|(?:la|esta)\s+sala|esta\s+judicatura)",
)) + ")"
# Tras el Despacho como sujeto («el Despacho considera que, a su juicio, …»), «su» solo puede ser el Despacho.
_CONECTIVO_DEL_DESPACHO = rf"(?:{_CONECTIVO}|(?:a|en)\s+su\s+(?:juicio|criterio|sentir|concepto|parecer|entender))"
_CONECTIVOS = rf"(?:(?:y\s+)?{_CONECTIVO}{_SEP})*"
_CONECTIVOS_DEL_DESPACHO = rf"(?:(?:y\s+)?{_CONECTIVO_DEL_DESPACHO}{_SEP})*"
# «Juzgado» a secas puede ser el a quo y «tribunal» el superior; solo «este Juzgado» es el Despacho.
_DESPACHO_SUJETO = (
    r"(?:(?:el|este)\s+despacho|este\s+juzgado|(?:la|esta)\s+sala|esta\s+(?:judicatura|instancia|agencia\s+judicial|sede)"
    r"|(?:el|la)\s+suscrit[oa])"
)
_DATIVO_DEL_DESPACHO = r"(?:a\s+(?:este\s+(?:despacho|juzgado)|esta\s+(?:sala|judicatura|instancia)|la\s+sala)|al\s+despacho)(?:\s+les?)?"
_IMPERSONAL = (
    r"(?:corresponde|procede(?!\s+a\b)|se\s+impone|hay\s+que|se\s+deben?"
    r"|es\s+(?:necesario|preciso|procedente|menester|imperativo|forzoso)|resulta\s+(?:necesario|preciso|procedente|imperativo|forzoso)"
    r"|lo\s+(?:procedente|que\s+procede|que\s+corresponde|pertinente)\s+es)"
)
_MODAL = r"(?:deber[aá]n?|deben?|(?:habr[aá]n?|han?)\s+de|proceder[aá]n?\s+a|procede\s+a)"
_DECIDE = r"(?:decide|decidir[aá]|resuelve|resolver[aá]|dispone|dispondr[aá])"
_OPINA = r"(?:considera|estima|concluye|entiende|encuentra|advierte|observa|colige|infiere|aprecia|constata|verifica|halla|juzga)"
_QUE_IMPERSONAL = (
    r"(?:se\s+(?:concluye|advierte|colige|observa|sigue|tiene|infiere|desprende|evidencia|constata|aprecia|verifica)"
    r"|(?:es|resulta|queda)\s+(?:claro|evidente|patente|manifiesto|notorio|indudable|innegable|incuestionable|cierto)"
    r"|no\s+cabe\s+duda\s+de)\s+que"
)
_APERTURA = re.compile(
    rf"\s*(?P<conectivos>{_CONECTIVOS})(?:"
    rf"{_IMPERSONAL}"
    rf"|(?P<despacho>{_DATIVO_DEL_DESPACHO}\s+{_IMPERSONAL}"
    rf"|{_DESPACHO_SUJETO}(?:\s*,\s*(?:{_CONECTIVO}\s*,\s*)+|\s+)(?:{_DECIDE}|{_MODAL}"
    rf"|{_OPINA}\s+que{_SEP}{_CONECTIVOS_DEL_DESPACHO}(?:{_IMPERSONAL}|{_MODAL})))"
    rf"|{_QUE_IMPERSONAL}{_SEP}{_CONECTIVOS}{_IMPERSONAL}"
    rf"|(?P<modal_implicito>{_MODAL})"
    r")\b"
)
# Entre el disparador y el primer infinitivo: un conectivo («corresponde, en consecuencia, revocar») o el dativo del Despacho
# («corresponde al Despacho revocar»). «Corresponde a la EPS…» o «debe la entidad…» no llegan a ningún infinitivo.
_RELLENO_TRAS_DISPARADOR = re.compile(
    rf"\s*,\s*(?:(?:y\s+)?{_CONECTIVO}\s*,\s*)+"
    rf"|\s+(?:(?:al\s+despacho|a\s+(?:este\s+(?:despacho|juzgado)|esta\s+(?:sala|judicatura)|la\s+sala))\s+)?(?:{_CONECTIVO}\s+)*"
)
_INFINITIVO_DE_DECISION = re.compile(
    r"(?:confirmar|revocar|modificar|amparar|tutelar|conceder|negar|denegar|declarar|desestimar|reponer|adicionar|aclarar"
    r"|anular|rechazar|acceder|dejar\s+sin\s+efectos?)(?:l[aeo]s?)?\b"
)
# Enlace entre dos infinitivos de decisión: «, », «y », «, y », «y, en su lugar, », «, además, »…
_CONECTIVO_DE_ENLACE = (
    r"(?:en\s+su\s+lugar|adem[aá]s|tambi[eé]n|asimismo|igualmente|por\s+(?:tanto|consiguiente|ende|otra\s+parte)"
    r"|en\s+consecuencia|consecuentemente|finalmente|a\s+su\s+vez|de\s+otra\s+parte)"
)
_ENLACE = re.compile(
    rf"(?:\s*,\s*(?:(?:y|e)(?:\s*,\s*|\s+))?|\s+(?:y|e)(?:\s*,\s*|\s+))(?:{_CONECTIVO_DE_ENLACE}(?:\s*,\s*|\s+))*"
)
# «Confirmar o revocar», «negar o declarar improcedente»: una disyunción no anuncia ninguno de los dos y deja la cadena sin examinar.
_DISYUNCION = re.compile(r"(?:\s*,\s*|\s+)(?:o|u)(?:\s*,\s*|\s+)(?:bien(?:\s*,\s*|\s+))?")
_PALABRA_DEL_COMPLEMENTO = re.compile(r"\s+([a-zñáéíóúü0-9]+)")
# Palabras que, dentro del complemento, abren otra cláusula o traen a otro actor: relativos y subordinantes, negaciones, otros
# verbos (infinitivo, gerundio, futuro, condicional, pretérito, un modal o una cópula conjugados) y pronombres átonos.
_CORTA_LA_CADENA = re.compile(
    r"(?:que|cual(?:es)?|quien(?:es)?|cuy[oa]s?|donde|cuando|mientras|porque|pues|aunque|si|sino|dado|puesto|toda|como"
    r"|seg[uú]n|conforme|salvo|excepto|no|ni|tampoco|se|le|les"
    r"|[a-zñáéíóúü]{2,}(?:ando|iendo|yendo)"
    r"|[a-zñáéíóúü]{3,}(?:ar|er|ir)(?:se|l[aeo]s?|les?)?|dar|ser|ver|ir"
    r"|[a-zñáéíóúü]+(?:ar|er|ir)(?:á|án|ía|ían)"
    r"|[a-zñáéíóúü]{2,}(?:ó|aron|ieron|ió)"
    r"|deb(?:e|en|[ií]a|[ií]an)|pued(?:e|en)|tiene|tienen|ha|han|hay|corresponde|compete|incumbe|obliga|queda|quedan"
    r"|es|son|est[aá]n?|fue|fueron|sea|sean|[oó]rdenes|orden|ordena)"
)
# Sustantivos y adjetivos corrientes que acaban en -ar, -er o -ir y no son verbos: no cortan la cadena.
_NO_ES_INFINITIVO = frozenset(
    "lugar lugares titular particular familiar similar regular popular militar singular vulgar hogar azar ejemplar estándar "
    "mujer primer tercer cualquier carácter alquiler auxiliar peculiar escolar".split()
)
_MAX_CADENA = 600  # caracteres desde el disparador: una cadena más larga ya no es un anuncio de una línea
# Lo que, en el resto de la oración, atribuye lo dicho a otro: «…, según la EPS», «…, a juicio de la accionada», «…, como lo
# pide la EPS», «…, sostiene la entidad», «…, para la EPS.». Es amplio a propósito: si aparece, la oración no se examina.
_VERBO_DE_DECIR = (
    r"(?:afirm|aleg|plante|se[nñ]al|indic|manifest|solicit|reclam|consider|estim|argument|reiter|asegur|opin|observ|explic"
    r"|precis|agreg|invoc|deprec|impetr|cuestion|reproch|replic|contest|insin[uú])(?:a|an|[oó]|aron)"
    r"|concept[uú](?:a|an|[oó]|aron)"
    r"|sostienen?|sostuvo|sostuvieron|aducen?|adujo|adujeron|insisten?|insisti[oó]|insistieron|sugieren?|sugiri[oó]|sugirieron"
    r"|exponen?|expuso|expusieron|proponen?|propuso|propusieron|dicen?|dijo|dijeron|creen?|crey[oó]|creyeron|entienden?"
    r"|entendi[oó]|entendieron|advierten?|advirti[oó]|advirtieron|concluyen?|concluy[oó]|concluyeron|arguyen?|arguy[oó]"
    r"|arguyeron|defienden?|defendi[oó]|defendieron|piden?|pidi[oó]|pidieron|pretenden?|pretendi[oó]|pretendieron|refieren?"
    r"|refiri[oó]|refirieron|a[nñ]aden?|a[nñ]adi[oó]|a[nñ]adieron"
)
_ATRIBUCION = re.compile(
    r"\b(?:seg[uú]n|juicio|criterio|opini[oó]n|sentir|parecer|entender|concepto|decir|palabras|voces|perspectiva|[oó]ptica"
    r"|punto\s+de\s+vista|tesis|postura|posici[oó]n|planteamiento|versi[oó]n|alegatos?|argumentos?|razonamiento"
    r"|como\s+(?:lo|la|los|las)|tal\s+(?:y\s+)?como"
    rf"|{_VERBO_DE_DECIR})\b"
    r"|\bpara\s+(?:el|la|los|las|este|esta|su|sus)\s+(?!(?:cual|que)\b)[a-zñáéíóúü]+(?:\s+[a-zñáéíóúü.]+){0,2}\s*(?:[,;!?)]|\.|$)"
)
# Lo que, en el resto de la oración, vuelve el anuncio condicional o hipotético («corresponde negar el amparo si la EPS…»).
_CONDICION = re.compile(
    r"\b(?:si|salvo|excepto|a\s+menos\s+que|siempre\s+(?:que|y\s+cuando)|en\s+caso\s+(?:de|contrario)|en\s+(?:el\s+)?evento"
    r"|cuando|de\s+lo\s+contrario|de\s+no\s+ser\s+as[ií]|so\s+pena)\b"
)
# Lo que puede seguir a un anuncio de negar, de declarar improcedente o de declarar la carencia para que cuente como entero. Estas
# decisiones pueden ser una parte de otra (se ampara un derecho y se niega otro; es improcedente frente a una entidad y se
# ampara frente a otra) y las palabras que acotan la parte no tienen fin («respecto de», «en el suministro de», «del reembolso»,
# «con el medicamento», «como mecanismo transitorio»…): una lista de ellas dejaba pasar la que no traía. Por eso se hace al
# revés, con una forma cerrada: tras el anuncio solo puede venir el fin de la oración o una cola de la lista cerrada de abajo (que
# no acota nada) seguida del fin, y, tras el fin o la cola, un enlace con otro infinitivo («y ordenar a la EPS…»), un gerundio de
# orden («, ordenando a la EPS…») o la razón («, toda vez que…»), que ya no son parte del anuncio. Cualquier otra cosa (un
# complemento, un adjetivo, un relativo, un «y» con un sustantivo) deja el anuncio sin examinar.
_PARTE_ACTORA = r"(?:la|el)\s+(?:accionante|actor|actora|demandante|peticionari[oa]|parte\s+(?:accionante|actora|demandante))"
_COLA_QUE_NO_ACOTA = (
    r"(?:(?:solicitad|pedid|invocad|impetrad|reclamad|formulad)[ao]s?(?:\s+por\s+" + _PARTE_ACTORA + r")?"
    r"|por\s+" + _PARTE_ACTORA +
    r"|por\s+(?:las?\s+)?(?:razones|motivos)\s+(?:ya\s+)?(?:expuest|anotad|indicad|se[nñ]alad)[ao]s"
    r"(?:\s+en\s+(?:la\s+parte\s+(?:motiva|considerativa)|esta\s+(?:providencia|sentencia)|este\s+proveído|las\s+consideraciones))?"
    r"|(?:por|conforme\s+(?:a|con)|de\s+acuerdo\s+(?:a|con))\s+lo\s+(?:expuesto|anterior)"
    r"|en\s+(?:el\s+presente|este)\s+(?:caso|asunto)|en\s+esta\s+(?:instancia|oportunidad)"
    # los motivos de improcedencia de la acción entera
    r"|por\s+(?:(?:la\s+)?(?:falta|ausencia)\s+de\s+)?(?:subsidiariedad|inmediatez|temeridad|cosa\s+juzgada"
    r"|legitimaci[oó]n(?:\s+en\s+la\s+causa)?(?:\s+por\s+(?:activa|pasiva))?)"
    r"|por\s+no\s+(?:cumplir|superar|satisfacer)\s+el\s+requisito\s+de\s+(?:subsidiariedad|inmediatez))"
)
# `[a-z]*`: lo que falta de la palabra si el anuncio acaba en una raíz («sobrevinient|e»). «de tutela» cierra «la acción».
_COLA_PREVIA = re.compile(rf"[a-zñáéíóúü]*(?:\s+de\s+tutela)?(?:(?:\s*,)?\s+{_COLA_QUE_NO_ACOTA})?")
_PALABRA_COMO_INFINITIVO = re.compile(r"[a-zñáéíóúü]+(?:ar|er|ir)(?:l[aeo]s?|les?|se)?\b")
# «…, ordenando a la EPS…» (el prompt permite aludir a las órdenes) y «…, toda vez que no se acreditó…»: el anuncio acaba donde
# empieza lo que ordena o lo que lo motiva. Los demás nexos («por cuanto», «por lo que», «en tanto», «en cuanto a») pueden acotar
# («por cuanto respecta a…», «por lo que hace a…», «en tanto pretende el reembolso») y no están.
_CIERRE_DEL_ANUNCIO = re.compile(
    r"\s*,?\s+(?:ordenando|disponiendo|exhortando|requiriendo|instando|advirtiendo|previniendo|notificando|comunicando"
    r"|porque|pues|puesto\s+que|ya\s+que|toda\s+vez\s+que|dado\s+que)\b"
)


def _cola_entera(texto: str, pos: int, fin: int) -> bool:
    """¿Lo que va de `pos` al fin de la oración es el fin, o un enlace con otro infinitivo, tras una cola que no acota nada?"""
    previa = _COLA_PREVIA.match(texto, pos, fin)
    if previa is None:
        return False
    if not texto[previa.end() : fin].strip() or _CIERRE_DEL_ANUNCIO.match(texto, previa.end(), fin):
        return True
    enlace = _ENLACE.match(texto, previa.end(), fin)
    verbo = _PALABRA_COMO_INFINITIVO.match(texto, enlace.end(), fin) if enlace else None
    return verbo is not None and verbo.group() not in _NO_ES_INFINITIVO


_FORMULA = {
    "CONFIRMAR": "confirmar",
    "REVOCAR": "revocar",
    "MODIFICAR": "modificar",
    "AMPARAR": "amparar",
    "NEGAR": "negar",
    "IMPROCEDENTE": "declarar improcedente",
    "CARENCIA_HECHO_SUPERADO": "declarar la carencia actual de objeto por hecho superado",
    "CARENCIA_DANO_CONSUMADO": "declarar la carencia actual de objeto por daño consumado",
    "CARENCIA_SOBREVINIENTE": "declarar la carencia actual de objeto por situación sobreviniente",
}
_ALCANCE_PARCIAL = ["parcial", "numeral", "en cuanto", "en parte"]
_PISTA_NEGACION_PARCIAL = (
    " Si solo niega una pretensión accesoria, nómbrela (por ejemplo, «negar el tratamiento integral») o diga «las demás pretensiones»."
)


def _oraciones(texto: str) -> list[tuple[int, int, bool]]:
    """(inicio, fin, abre) de cada tramo entre fines de oración; `abre` es falso si el tramo sigue a un «;» (es otra cláusula
    de la misma oración)."""
    tramos, inicio, abre = [], 0, True
    for f in _FIN_DE_ORACION.finditer(texto):
        tramos.append((inicio, f.start(), abre))
        inicio, abre = f.end(), f.group() != ";"
    tramos.append((inicio, len(texto), abre))
    return tramos


def _cadena_de_decision(texto: str, inicio: int, fin: int) -> list[int]:
    """Dónde empieza cada infinitivo de decisión de la cadena que arranca en `inicio`: el primero va justo ahí y cada uno de
    los siguientes va tras un enlace; entre ellos, solo palabras del complemento que no abren otra cláusula."""
    posiciones: list[int] = []
    verbo = _INFINITIVO_DE_DECISION.match(texto, inicio, fin)
    while verbo:
        posiciones.append(verbo.start())
        pos, verbo = verbo.end(), None
        while pos < fin:
            o = _DISYUNCION.match(texto, pos, fin)
            if o and _INFINITIVO_DE_DECISION.match(texto, o.end(), fin):
                return []
            enlace = _ENLACE.match(texto, pos, fin)
            if enlace and (verbo := _INFINITIVO_DE_DECISION.match(texto, enlace.end(), fin)):
                break
            palabra = _PALABRA_DEL_COMPLEMENTO.match(texto, pos, fin)
            if palabra is None:
                break
            p = palabra.group(1)
            # Un infinitivo de decisión sin enlace delante («la decisión de negar») es complemento de otra cosa.
            if _INFINITIVO_DE_DECISION.fullmatch(p) or (
                _CORTA_LA_CADENA.fullmatch(p) and p not in _NO_ES_INFINITIVO and not p.endswith("ular")
            ):
                break
            pos = palabra.end()
    return posiciones


def _infinitivos_anunciados(texto: str) -> list[tuple[int, int]]:
    """(inicio, fin de su oración) de cada infinitivo de decisión que anuncia el Despacho (ver el comentario de
    `_APERTURA`). Cada tramo se mira una vez y la cadena tiene un tope, así que el coste es lineal en el largo del texto."""
    anunciados: list[tuple[int, int]] = []
    # `limpia`: todo lo anterior de la oración (las cláusulas antes de un «;») es del Despacho y no atribuye nada a nadie.
    # `ajena_antes`: alguna oración anterior atribuye algo a otro («La EPS sostiene que no hay vulneración.»).
    limpia, ajena_antes, previa = True, False, (0, 0)
    for inicio, fin, abre in _oraciones(texto):
        if abre:
            ajena_antes = ajena_antes or bool(_ATRIBUCION.search(texto, *previa))
            limpia, previa = True, (inicio, fin)
        else:
            previa = (previa[0], fin)
        apertura = _APERTURA.match(texto, inicio, fin) if limpia else None
        if (
            apertura is None
            or "?" in texto[fin : fin + 1]
            or "¿" in texto[inicio:fin]
            or _ATRIBUCION.search(texto, apertura.end(), fin)
            or _CONDICION.search(texto, apertura.end(), fin)
        ):
            limpia = False
            continue
        # Después de atribuir algo a otro, un impersonal o un «deber» sin sujeto podrían seguir siendo lo que dice ese otro («La
        # EPS sostiene que no hay vulneración. Además, el servicio es estético. Por tanto, procede confirmar el fallo.»): solo
        # cuenta el anuncio que nombra al Despacho.
        if ajena_antes and not apertura.group("despacho"):
            continue
        # «Deber» sin sujeto: el sujeto implícito es el Despacho solo al empezar la conclusión o tras un conectivo de conclusión
        # («Por lo expuesto, debe…»); tras otra oración («La EPS incumplió. Debe…») podría ser el de esa oración.
        if apertura.group("modal_implicito") and not apertura.group("conectivos") and texto[:inicio].strip():
            continue
        relleno = _RELLENO_TRAS_DISPARADOR.match(texto, apertura.end(), fin)
        if relleno is not None:
            cadena = _cadena_de_decision(texto, relleno.end(), min(fin, apertura.end() + _MAX_CADENA))
            anunciados += [(p, fin) for p in cadena]
    return anunciados


# «Confirmar» y «revocar» solo son el resultado si recaen sobre una decisión judicial o no llevan objeto («corresponde
# revocar y amparar…»). «Confirmar la cita» o «revocar la glosa» son actos de otro; si el objeto no se reconoce, o es un
# clítico sin antecedente a la vista («corresponde confirmarla»), no se examina.
# Reconocer el objeto es también una forma cerrada: el sustantivo («fallo», «sentencia», «decisión»…) y, justo después, el fin de
# la oración, una coma o un «y», o uno de los complementos de la lista que lo hacen del a quo o del Despacho («de primera
# instancia», «del a quo», «proferida por el Juzgado…», «impugnada», «en su integridad»). Cualquier otra cosa tras el sustantivo
# («la decisión médica de operar», «la decisión anterior de la EPS», «la decisión que ordenó la cirugía») deja la oración sin
# examinar: «decisión» o «auto» pueden ser de otro, y la lista de lo que no es del Despacho no se acababa.
_INSTANCIA_JUDICIAL = (
    r"(?:(?:primera|segunda|[uú]nica|instancia|a\s+quo|sala|juzgado|despacho|corte|tribunal|juez|jueza|tutela|amparo"
    r"|(?:este|esta|dicho|dicha)\s+(?:despacho|juzgado|sala|corte|tribunal|instancia|judicatura))\b)"
)
_ORDINAL = (
    r"(?:primer[oa]?|segund[oa]|tercer[oa]?|cuart[oa]|quint[oa]|sext[oa]|s[eé]ptim[oa]|octav[oa]|noven[oa]|d[eé]cim[oa]|[uú]nic[oa]|\d+)"
)
_COMPLEMENTO_JUDICIAL = (
    rf"(?:{_ORDINAL}|(?:de|del)\s+(?:(?:la|el)\s+)?{_INSTANCIA_JUDICIAL}"
    rf"|(?:adoptad|emitid|expedid|tomad|dictad|proferid)[ao]s?\s+por\s+(?:(?:la|el)\s+)?{_INSTANCIA_JUDICIAL}"
    r"|impugnad[ao]s?|apelad[ao]s?|recurrid[ao]s?|parcialmente|totalmente|[ií]ntegramente|integralmente"
    r"|en\s+(?:su\s+)?(?:integridad|totalidad)|en\s+lo\s+(?:dem[aá]s|restante)|por\s+(?:las?\s+)?(?:razones|motivos))\b"
)
_OBJETO_JUDICIAL = re.compile(
    r"\s*(?:$|[,.;:!?)»\"]|(?:y|e|parcialmente|totalmente|[ií]ntegramente|integralmente|solo|s[oó]lo|[uú]nicamente)\b"
    r"|en\s+(?:su\s+)?(?:integridad|totalidad)\b|en\s+lo\s+(?:dem[aá]s|restante)\b|por\s+(?:las?\s+)?(?:razones|motivos)\b"
    r"|(?:(?:el|la|los|las|lo|su|sus|dich[ao]s?|est[ae]|es[ae]|tal)\s+)*"
    r"(?:fallo|sentencia|decisi[oó]n|providencia|auto|determinaci[oó]n|proveído|pronunciamiento|numeral|numerales"
    r"|ordinal|ordinales|par[aá]grafo|literal|decidido|resuelto|dispuesto|impugnad[ao]s?|apelad[ao]s?|recurrid[ao]s?"
    r"|primera|segunda|instancia|a\s+quo|tutela|amparo|mism[ao]|restantes|dem[aá]s)\b"
    rf"(?=\s*(?:$|[,.;:!?)»\"]|(?:y|e)\b)|\s+{_COMPLEMENTO_JUDICIAL}))"
)
# En infinitivo, negar o declarar improcedente solo cuentan si lo que sigue, directamente, es el amparo mismo: su núcleo
# («el amparo», «la tutela», «la acción», «la protección»), «las pretensiones de la acción» o «lo solicitado». No basta con que no
# sea una pretensión accesoria reconocible, como en futuro: «negar, en cambio, el tratamiento integral», «negar las pretensiones
# adicionales» o «negar la solicitud o la pretensión relativa al transporte» son negaciones parciales que pueden convivir con el
# amparo. Lo que sigue al objeto lo decide `_cola_entera`; lo que lo precede, `_ANTES_DEL_AMPARO`.
# Entre el verbo y el núcleo solo caben palabras de una lista cerrada: artículos, demostrativos, «presente», «citado»…, y los
# cuantificadores y adverbios de la totalidad («toda», «totalmente», «en su totalidad»). Cualquier otra palabra, y sobre todo un
# adverbio que restringe («parcialmente», «solo», «únicamente», «tan solo», «exclusivamente»), deja el objeto sin examinar:
# «negar parcialmente el amparo» o «negar únicamente la tutela» no contradicen AMPARAR. No se reutilizan `_DETERMINANTE` ni
# `_RELLENO` (los de futuro): dejan pasar cualquier adverbio en «-mente» y hasta tres palabras sueltas.
_ANTES_DEL_AMPARO = (
    r"(?:(?:el|la|los|las|su|sus|un|una|este|esta|estos|estas|ese|esa|esos|esas|dich[oa]s?|presentes?|citad[oa]s?|referid[oa]s?"
    r"|mencionad[oa]s?|aludid[oa]s?|invocad[oa]s?|parte|todo|toda|todos|todas|totalmente|[ií]ntegramente|integralmente|completamente"
    r"|en\s+su\s+totalidad)\s+)*"
)
_EL_AMPARO_MISMO = re.compile(
    rf"\s+{_ANTES_DEL_AMPARO}(?:(?:amparos?|tutelas?|protecci(?:[oó]n|ones)|acci(?:[oó]n|ones))\b"
    rf"|{_PRETENSION_GENERICA}\s+(?:de|del)\s+{_ANTES_DEL_AMPARO}(?:amparos?|tutelas?|acci(?:[oó]n|ones)|protecci(?:[oó]n|ones)"
    r"|accionantes?|actor(?:es|as?)?|demandantes?|peticionari\w+)\b"
    r"|lo\s+(?:solicitado|pedido|pretendido|impetrado|reclamado|demandado)\b)"
)
_CLITICO_FINAL = re.compile(r"ar(?:l[aeo]s?)$")
_VERBO_DE_COMPROBACION = re.compile(r"\s*,?\s*(?:adem[aá]s\s*,?\s*)?que\b")


def _infinitivo_cuenta(texto: str, m: re.Match[str], fin: int, otro: str) -> bool:
    # «Confirmar que la EPS cumpla…» comprueba un hecho; no confirma ni revoca nada.
    if _VERBO_DE_COMPROBACION.match(texto, m.end()):
        return False
    if otro in ("CONFIRMAR", "REVOCAR"):
        return not _CLITICO_FINAL.search(m.group()) and _OBJETO_JUDICIAL.match(texto, m.end()) is not None
    if otro == "AMPARAR":
        return True
    # Negar, declarar improcedente o declarar la carencia pueden ser una parte de otra decisión (se ampara un derecho y se niega
    # otro; se niega frente a una entidad y es improcedente frente a otra). Solo cuentan si son enteros, y eso se reconoce por
    # una forma cerrada, no por las palabras que acotan (`_cola_entera`): el objeto es el amparo mismo (`_EL_AMPARO_MISMO`; no
    # «negar el tratamiento integral» ni «declarar improcedente la solicitud de reembolso») y, tras él (y tras el tipo de la
    # carencia), solo viene el fin de la oración, un enlace con otro infinitivo o una cola que no acota nada. Amparar, en
    # cambio, contradice cualquier otra sustitutiva aunque sea en parte.
    if otro in ("NEGAR", "IMPROCEDENTE"):
        if otro == "IMPROCEDENTE" and "acci" in m.group():  # «declarar la acción (de tutela) improcedente»: el objeto va antes
            return _cola_entera(texto, m.end(), fin)
        objeto = _EL_AMPARO_MISMO.match(texto, m.end())
        return objeto is not None and _cola_entera(texto, objeto.end(), fin)
    return _cola_entera(texto, m.end(), fin)


def _cuenta_como_contradiccion(texto: str, m: re.Match[str], otro: str, decidido: str, decision: Decision) -> bool:
    if _excusada(texto, m.start()):
        return False
    return not (otro == "NEGAR" and decidido == "AMPARAR" and _negacion_parcial(texto, m, decision))


def _resultados_contradictorios(texto: str, decision: Decision) -> list[tuple[str, str, str]]:
    """(familia, anunciado, decidido) por cada resultado o decisión sustitutiva que `texto` anuncia y la decisión del juez no es."""
    texto = " ".join(texto.lower().split())
    anunciados = _infinitivos_anunciados(texto)
    # Un derecho marcado «Niega» ya declara un amparo parcial: negar algo no contradice AMPARAR.
    niega_un_derecho = decision.sustitutiva == "AMPARAR" and any(d.disposicion == "NIEGA" for d in decision.derechos)
    hallados: list[tuple[str, str, str]] = []
    familias = (
        ("el resultado", decision.resultado, _FUTURO_RESULTADO, _INFINITIVO_RESULTADO),
        ("la decisión sustitutiva", decision.sustitutiva, _FUTURO_SUSTITUTIVA, _INFINITIVO_SUSTITUTIVA),
    )
    # Con un alcance parcial o puntos confirmados, REVOCAR también confirma una parte; y la sustitutiva puede ser varias, cada una
    # frente a sus entidades («negará frente a A y declarará improcedente frente a B»): lo que decidió el juez no es solo `sustitutiva`.
    confirma_una_parte = decision.alcance_parcial or not decision.confirmacion.vacia
    sentidos = set(decision.sentidos())
    for nombre, decidido, futuros, infinitivos in familias:
        # MODIFICAR confirma una parte y cambia otra: «en lo demás lo confirmará» o «revocará el numeral…» no contradicen.
        if not decidido or decidido == "MODIFICAR":
            continue
        permitidos = {decidido} | (sentidos if futuros is _FUTURO_SUSTITUTIVA else set())
        for otro, futuro in futuros.items():
            if otro in permitidos or (otro == "NEGAR" and niega_un_derecho) or (otro == "CONFIRMAR" and confirma_una_parte):
                continue
            en_futuro = re.finditer(_NO_PRECEDE + futuro, texto)
            en_infinitivo = (
                m for p, fin in anunciados if (m := infinitivos[otro].match(texto, p)) and _infinitivo_cuenta(texto, m, fin, otro)
            )
            if any(_cuenta_como_contradiccion(texto, m, otro, decidido, decision) for m in chain(en_futuro, en_infinitivo)):
                hallados.append((nombre, otro, decidido))
    return hallados


def _contradicciones(conclusion: str, decision: Decision) -> list[str]:
    msgs: list[str] = []
    for nombre, otro, decidido in _resultados_contradictorios(conclusion, decision):
        pista = _PISTA_NEGACION_PARCIAL if (otro, decidido) == ("NEGAR", "AMPARAR") else ""
        msgs.append(
            f"{BLOQUEA}La conclusión anuncia {otro} como {nombre}, pero el juez decidió {decidido}; "
            f"anuncie solo lo decidido («{_FORMULA[decidido]}») y, si menciona lo que resolvió el a quo, "
            f"escríbalo en pasado.{pista}"
        )
    return msgs


def coherencia_decision(caso: CasoConcretoLLM, decision: Decision) -> list[str]:
    if decision.accion != "decidir":
        return []
    norm = normalizar_texto(caso.conclusion, False)
    msgs: list[str] = _contradicciones(caso.conclusion, decision)
    if decision.resultado:
        raices = _RESULTADO[decision.resultado]
        if not any(_contiene_raiz(norm, r) for r in raices):
            msgs.append(
                f"{BLOQUEA}La conclusión no anuncia el resultado decidido ({decision.resultado}); "
                f"debe contener una expresión como «{raices[0]}…»."
            )
    for sentido in decision.sentidos():
        raices = _SUSTITUTIVA[sentido]
        if not any(_contiene_raiz(norm, r) for r in raices):
            esperadas = ", ".join(f"«{e}»" for r in raices for e in _ETIQUETA_RAIZ.get(r, [r.partition("(")[0] + "…"]))
            que = "la decisión sustitutiva" if sentido == decision.sustitutiva else "el pronunciamiento adicional"
            msgs.append(
                f"{BLOQUEA}La conclusión no anuncia {que} ({sentido}); debe contener alguna de estas expresiones: {esperadas}."
            )
    if decision.alcance_parcial and not any(_contiene_raiz(norm, r) for r in _ALCANCE_PARCIAL):
        msgs.append(
            f"{BLOQUEA}La conclusión no anuncia que el alcance de la decisión es parcial ({decision.resultado}); debe decir, "
            "por ejemplo, «revocar parcialmente» o «modificar el numeral…», no la sentencia entera."
        )
    return msgs


FRAGMENTO_SIN_ETIQUETAS = "en reparo_ids los reparos que trata"
"""Parte fija del mensaje que pide etiquetar los párrafos; graph la usa para no repetir la llamada con la misma lista."""

MIN_RAICES_REPARO = 3
UMBRAL_RAICES_REPARO = 0.5
_ORDINALES_DE_REPARO = {"primer": 1, "segund": 2, "tercer": 3, "cuart": 4, "quint": 5, "sext": 6, "septim": 7, "octav": 8, "noven": 9, "decim": 10}
_ORDINAL_DE_REPARO = re.compile(r"\b(primer|segund|tercer|cuart|quint|sext|septim|octav|noven|decim)(?:o|a|os|as)?\s+reparo")
_NUMERO_DE_REPARO = re.compile(r"\breparos?\s+(?:numero\s+)?(\d{1,2})\b")
_PALABRAS_COMUNES = frozenset(
    "reparo reparos impugnante impugnacion impugna fallo primera instancia decision tutela accion accionante accionada derecho "
    "derechos senala sostiene considera argumenta afirma alega manifiesta porque segun sobre cuando donde dicho dicha mismo "
    "misma tambien ademas pretende solicita juez despacho entonces tiene tienen debe deben ellos ellas esta esto estos estas".split()
)


def _raices_de_reparo(texto: str) -> set[str]:
    return {
        p[:6]
        for p in normalizar_texto(_MARCADOR_CUALQUIERA.sub(" ", texto), False).split()
        if len(p) >= 5 and p not in _PALABRAS_COMUNES
    }


def reparos_tratados_en_el_texto(textos: Iterable[str], reparos: Iterable[Reparo | str]) -> set[str]:
    """Los reparos que algún texto trata, por lo que dice y no por las etiquetas: nombra su identificador («R3»), lo cita por su
    número o su ordinal («el tercer reparo»), o recoge al menos la mitad (y tres) de las raíces que distinguen su síntesis."""
    textos = list(textos)
    reparos = list(reparos)
    sintesis = {r.id: _raices_de_reparo(r.sintesis) for r in reparos if not isinstance(r, str)}
    frecuencia = {raiz: sum(raiz in s for s in sintesis.values()) for s in sintesis.values() for raiz in s}
    limite = max(1, len(sintesis) // 2)
    distintivas = {id_: {x for x in s if frecuencia[x] <= limite} for id_, s in sintesis.items()}
    numeros: set[int] = set()
    for texto in textos:
        plano = normalizar_texto(_MARCADOR_CUALQUIERA.sub(" ", texto), False)
        numeros |= {_ORDINALES_DE_REPARO[m] for m in _ORDINAL_DE_REPARO.findall(plano)}
        numeros |= {int(m) for m in _NUMERO_DE_REPARO.findall(plano)}
    raices = [_raices_de_reparo(t) for t in textos]
    tratados: set[str] = set()
    for r in reparos:
        id_ = r if isinstance(r, str) else r.id
        numero = int(id_[1:]) if re.fullmatch(r"R\d{1,2}", id_) else None
        if numero in numeros or any(re.search(rf"(?<![A-Za-z0-9]){re.escape(id_)}(?![0-9])", t) for t in textos):
            tratados.add(id_)
            continue
        propias = distintivas.get(id_) or set()
        minimo = min(MIN_RAICES_REPARO, len(propias))
        if propias and any(len(propias & g) >= max(minimo, UMBRAL_RAICES_REPARO * len(propias)) for g in raices):
            tratados.add(id_)
    return tratados


def _aviso_sin_etiquetas(
    n: int, donde: str, unidad: tuple[str, str], pendientes: list[str], tratados: set[str], exigir: bool
) -> str:
    sujeto = f"el único {unidad[0]} no indica" if n == 1 else f"ninguno de los {n} {unidad[1]} indica"
    if exigir:
        return (
            f"{BLOQUEA}{_mayuscula_inicial(donde)}: {sujeto} {FRAGMENTO_SIN_ETIQUETAS}. Indique en cada {unidad[0]}, en reparo_ids, los "
            f"reparos ({', '.join(pendientes)}) que resuelve; solo puede quedar vacío el {unidad[0]} que no resuelve ninguno (por "
            "ejemplo, el de procedibilidad o el del plazo de las órdenes)."
        )
    vistos = [r for r in pendientes if r in tratados]
    sin_rastro = [r for r in pendientes if r not in tratados]
    if not sin_rastro:
        por_texto = f"Por el texto, parece tratar {_lista_de_reparos(vistos)}; compruébelo antes de firmar."
    elif vistos:
        por_texto = (
            f"Por el texto, parece tratar {_lista_de_reparos(vistos)}, pero no se encontró ninguna referencia a "
            f"{_lista_de_reparos(sin_rastro)}: revise si falta antes de firmar."
        )
    else:
        por_texto = "Por el texto tampoco se encontró ninguna referencia a los reparos: revíselo antes de firmar."
    return (
        f"{ALERTA}{_mayuscula_inicial(donde)}: el modelo no etiquetó los {unidad[1]} ({sujeto} {FRAGMENTO_SIN_ETIQUETAS}), así que la "
        f"cobertura de los reparos y que cada argumento cierre con la regla de V que lo respalda no se pudieron comprobar con "
        f"las etiquetas. {por_texto}"
    )


def cobertura_reparos(
    parrafos_reparo_ids: Iterable[str | Iterable[str]],
    reparos: Iterable[Reparo | str],
    decision: Decision | None = None,
    *,
    textos: Iterable[str] | None = None,
    donde: str = "caso concreto",
    unidad: tuple[str, str] = ("párrafo", "párrafos"),
    exigir_etiquetas: bool = False,
) -> list[str]:
    """Los reparos que ningún párrafo ni bloque dice tratar, uno por uno.

    Con ``textos`` (el de cada párrafo, en el mismo orden) y todos los párrafos sin ``reparo_ids``, la salida está mal formada:
    no se dice que cada reparo falte, sino una sola vez que el modelo no etiquetó (y, por el texto, qué reparos parece tratar).
    Con ``exigir_etiquetas`` ese único mensaje bloquea, para pedirle al modelo que los etiquete."""
    grupos = [[item] if isinstance(item, str) else list(item) for item in parrafos_reparo_ids]
    reparos = list(reparos)
    absorbidos = {d.reparo_id for d in decision.por_reparo if d.disposicion == "ABSORBIDO"} if decision else set()
    pendientes = [r if isinstance(r, str) else r.id for r in reparos]
    pendientes = [id_ for id_ in pendientes if id_ not in absorbidos]
    if textos is not None and grupos and pendientes and not any(grupos):
        por_tratar = [r for r in reparos if (r if isinstance(r, str) else r.id) in pendientes]
        tratados = set() if exigir_etiquetas else reparos_tratados_en_el_texto(textos, por_tratar)
        return [_aviso_sin_etiquetas(len(grupos), donde, unidad, pendientes, tratados, exigir_etiquetas)]
    tratados = {id_ for grupo in grupos for id_ in grupo}
    return [f"{ALERTA}El reparo {id_} no se trata en ningún párrafo ni bloque." for id_ in pendientes if id_ not in tratados]


def extension(texto: str, rango: list[int] | tuple[int, int], campo: str) -> list[str]:
    n = contar_palabras(texto)
    minimo, maximo = rango
    if n < minimo:
        return [f"{ALERTA}{campo}: tiene {cuenta(n, 'palabra')}, por debajo del mínimo esperado ({minimo} a {maximo})."]
    if n > maximo:
        return [f"{ALERTA}{campo}: tiene {cuenta(n, 'palabra')}, por encima del máximo esperado ({minimo} a {maximo})."]
    return []


def _ngramas(texto: str) -> set[tuple[str, ...]]:
    palabras = normalizar_texto(texto, False).split()
    return {tuple(palabras[k : k + NGRAMA_CONTENCION]) for k in range(len(palabras) - NGRAMA_CONTENCION + 1)}


def _pares_similares(
    textos: list[str], umbral: float, contencion: float | None
) -> list[tuple[int, int, float, float | None]]:
    palabras = [set(normalizar_texto(t, False).split()) for t in textos]
    ngramas = [_ngramas(t) for t in textos] if contencion is not None else []
    pares = []
    for i, j in combinations(range(len(textos)), 2):
        a, b = palabras[i], palabras[j]
        if len(a) < MIN_PALABRAS_DUPLICADO or len(b) < MIN_PALABRAS_DUPLICADO:
            continue
        jaccard = len(a & b) / len(a | b)
        cont = None
        if contencion is not None and min(len(ngramas[i]), len(ngramas[j])) >= MIN_NGRAMAS_CONTENCION:
            cont = len(ngramas[i] & ngramas[j]) / min(len(ngramas[i]), len(ngramas[j]))
        if jaccard >= umbral or (cont is not None and cont >= contencion):
            pares.append((i, j, jaccard, cont))
    return pares


def _similitud(jaccard: float, cont: float | None) -> str:
    return f"similitud {jaccard:.0%}" + ("" if cont is None else f", contención {cont:.0%}")


def _mayuscula_inicial(texto: str) -> str:
    return texto[:1].upper() + texto[1:]


def _enumerar(nombres: list[str]) -> str:
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + f" y {nombres[-1]}"


def _conjuntos_de_similares(pares: list[tuple[int, int, float, float | None]]) -> list[list[tuple[int, int, float, float | None]]]:
    raiz: dict[int, int] = {}

    def buscar(x: int) -> int:
        raiz.setdefault(x, x)
        while raiz[x] != x:
            raiz[x] = raiz[raiz[x]]
            x = raiz[x]
        return x

    for i, j, *_ in pares:
        raiz[buscar(i)] = buscar(j)
    conjuntos: dict[int, list[tuple[int, int, float, float | None]]] = {}
    for par in pares:
        conjuntos.setdefault(buscar(par[0]), []).append(par)
    return sorted(conjuntos.values(), key=lambda c: min(p[0] for p in c))


def duplicados(
    parrafos: list[str],
    umbral: float,
    contencion: float | None = None,
    etiquetas: list[str] | None = None,
    grupos: list[str | None] | None = None,
) -> list[str]:
    """Un aviso por cada conjunto de textos casi idénticos (no por pareja). Los textos de un mismo grupo (`grupos`) se
    parecen por diseño y no se comparan entre sí; `etiquetas` nombra cada texto para que el juez lo ubique."""
    pares = _pares_similares(parrafos, umbral, contencion)
    if grupos:
        pares = [p for p in pares if grupos[p[0]] is None or grupos[p[0]] != grupos[p[1]]]
    msgs: list[str] = []
    for conjunto in _conjuntos_de_similares(pares):
        if len(conjunto) == 1:
            i, j, jaccard, cont = conjunto[0]
            similitud = _similitud(jaccard, cont)
            if etiquetas:
                msgs.append(f"{ALERTA}{_mayuscula_inicial(etiquetas[i])} y {etiquetas[j]} son casi idénticos ({similitud}).")
            else:
                msgs.append(f"{ALERTA}Los párrafos {i + 1} y {j + 1} son casi idénticos ({similitud}).")
            continue
        indices = sorted({x for i, j, *_ in conjunto for x in (i, j)})
        valores = [p[2] for p in conjunto]
        similitud = f"similitud entre {min(valores):.0%} y {max(valores):.0%}"
        if etiquetas:
            msgs.append(f"{ALERTA}{_mayuscula_inicial(_enumerar([etiquetas[x] for x in indices]))} son casi idénticos ({similitud}).")
        else:
            msgs.append(f"{ALERTA}Los párrafos {_enumerar([str(x + 1) for x in indices])} son casi idénticos ({similitud}).")
    return msgs


def _parrafos_etiquetados(fuentes: list[tuple[str, str, str | None]]) -> tuple[list[str], list[str], list[str | None]]:
    textos: list[str] = []
    etiquetas: list[str] = []
    grupos: list[str | None] = []
    for nombre, texto, grupo in fuentes:
        partes = [p for p in texto.split("\n\n") if p.strip()]
        for k, parte in enumerate(partes, 1):
            textos.append(parte)
            etiquetas.append(nombre if len(partes) == 1 else f"el párrafo {k} de {nombre}")
            grupos.append(grupo)
    return textos, etiquetas, grupos


def duplicados_apertura(apertura: AperturaLLM, umbral: float) -> list[str]:
    fuentes: list[tuple[str, str, str | None]] = [
        ("los antecedentes", apertura.antecedentes_hechos, None),
        ("la sentencia impugnada", apertura.sentencia_impugnada, None),
        ("la impugnación", apertura.impugnacion, None),
        *((f"la contestación de {c.entidad}", c.texto, "silencio" if c.silencio else None) for c in apertura.contestaciones),
    ]
    textos, etiquetas, grupos = _parrafos_etiquetados(fuentes)
    return duplicados(textos, umbral, etiquetas=etiquetas, grupos=grupos)


def duplicados_consideraciones(cons: ConsideracionesLLM, umbral: float) -> list[str]:
    fuentes: list[tuple[str, str, str | None]] = [
        ("la procedibilidad", cons.procedibilidad, None),
        *((f"el bloque {i}", b.texto, None) for i, b in enumerate(cons.bloques, 1)),
    ]
    textos, etiquetas, grupos = _parrafos_etiquetados(fuentes)
    return duplicados(textos, umbral, etiquetas=etiquetas, grupos=grupos)


def duplicados_caso(caso: CasoConcretoLLM, umbral: float, contencion: float = UMBRAL_CONTENCION) -> list[str]:
    etiquetas = ["el problema jurídico", *(f"el párrafo {i}" for i in range(1, len(caso.parrafos) + 1)), "la conclusión"]
    textos = [caso.problema_juridico, *(p.texto for p in caso.parrafos), caso.conclusion]
    ultimo, conclusion = len(textos) - 2, len(textos) - 1
    msgs: list[str] = []
    for i, j, jaccard, cont in _pares_similares(textos, umbral, contencion):
        similitud = _similitud(jaccard, cont)
        if j == conclusion and i == ultimo and caso.parrafos:
            msgs.append(
                f"{BLOQUEA}La conclusión repite el último párrafo (párrafo {i}; {similitud}). La conclusión va solo en el "
                f"campo conclusion: quite del párrafo {i} lo que ya dice la conclusión y no la reitere en ningún párrafo."
            )
        else:
            msgs.append(f"{ALERTA}En el caso concreto, {etiquetas[i]} y {etiquetas[j]} son casi idénticos ({similitud}).")
    return msgs


def residuos(texto: str) -> list[str]:
    msgs: list[str] = []
    n = 0
    for linea in texto.splitlines():
        p = _MARCADOR_CUALQUIERA.sub(" ", linea).strip()
        if not p:
            continue
        n += 1
        inicio = f"«{p[:60]}»"
        if p.startswith("[") or re.match(r"TODO\b|(?i:borrador)\b", p):
            msgs.append(f"{ALERTA}Posible residuo de borrador al inicio del párrafo {n}: {inicio}.")
            continue
        m = _INFINITIVO.match(p)
        if m and m.group(1).lower() not in _NO_INFINITIVOS and len(p.split()) < MAX_PALABRAS_RESIDUO:
            msgs.append(f"{ALERTA}El párrafo {n} es corto y empieza con un infinitivo, como una instrucción sin redactar: {inicio}.")
    return msgs


# --- Consideraciones (V) neutrales y citas con la jerarquía del despacho ---------------------------------------------------------
# V se redacta antes de la decisión y debe servir para decidir en cualquier sentido. Estas guardias son heurísticas sobre el texto:
# bloquean solo lo inequívoco (referirse al caso que se decide) y para lo demás avisan con la oración exacta, porque doctrina
# legítima puede usar las mismas palabras.

MAX_CHARS_ORACION_AVISADA = 170
MIN_PALABRAS_BLOQUE_SIN_CONTRAPESO = 80
MIN_ORACIONES_BLOQUE_SIN_CONTRAPESO = 3
ANIOS_CITA_ACTUAL = 15
MAX_PALABRAS_REPETIDAS = 10
_DISPOSICIONES_QUE_DEFINEN = ("ACOGE", "DESESTIMA")
_VERBO_DE_DISPOSICION = {"ACOGE": "acogió", "DESESTIMA": "desestimó"}

_REFERENCIA_AL_CASO = re.compile(
    r"\b(?:presente\s+(?:caso|asunto|proceso|controversia|litigio)|sub\s+(?:examine|lite|judice)"
    r"|(?:caso|asunto)\s+(?:bajo\s+(?:estudio|examen|analisis)|objeto\s+de\s+(?:estudio|analisis|revision)"
    r"|que\s+(?:nos\s+|ahora\s+)?ocupa))\b"
)
_PARTE_DEL_CASO = r"(?:el|la|los|las)\s+(?:accionantes?|impugnantes?|accionad[oa]s?|vinculad[oa]s?|peticionari[oa]s?|demandad[oa]s?|tutelante)"
_ACTUACION_DE_PARTE = re.compile(
    rf"\b{_PARTE_DEL_CASO}\s+(?:(?:no|tambien|ademas|solo|aun)\s+)?"
    r"(?:alega\w*|afirma\w*|sostien\w*|sostuv\w*|manifiest\w*|manifesto|aporto|allego|radico|envio|respondio|contesto|niega|nego"
    r"|guardo|reclamo|solicito|presento|omitio|incumplio)\b"
)
_HECHOS_DEL_CASO = re.compile(
    r"\bobra(?:n)?\s+en\s+(?:el\s+)?(?:expediente|plenario|proceso|tramite)\b"
    r"|\b(?:material|acervo)\s+probatorio\s+(?:allegado|aportado|obrante|del\s+(?:expediente|proceso))\b"
    r"|\bse\s+(?:acredito|probo|demostro|evidencio|constato|comprobo)\b"
    r"|\bqued(?:o|aron)\s+(?:plenamente\s+)?(?:acreditad|probad|demostrad|establecid)\w*"
)
_TOMA_PARTIDO = re.compile(
    r"\b(?:no\s+)?le\s+asiste\s+razon\b|\brazon\s+al\s+(?:impugnante|accionante|accionad)\w*"
    r"|\b(?:debe|deben|debera\w*|habra\s+de)\s+(?:confirmarse|revocarse|modificarse)\b"
    r"|\bse\s+(?:confirmara|revocara|modificara)\b|\bse\s+(?:amparara|negara)\s+(?:el|la|los|las)\b"
)
_CONDICIONAL_EN_ORACION = re.compile(
    r"\b(?:cuando|si|siempre\s+(?:que|y\s+cuando)|en\s+caso\s+de|una\s+vez|a\s+menos\s+que|en\s+la\s+medida\s+en\s+que)\b"
)
_CONTRAPESO = re.compile(
    r"\b(?:sin\s+embargo|no\s+obstante|por\s+el\s+contrario|en\s+cambio|ahora\s+bien|de\s+otra\s+parte|de\s+otro\s+lado"
    r"|por\s+otro\s+lado|por\s+su\s+parte|a\s+su\s+turno|en\s+sentido\s+contrario|contrario\s+sensu|salvo|excepto"
    r"|excepcion\w*|a\s+menos\s+que|siempre\s+(?:que|y\s+cuando)|unicamente\s+(?:cuando|si)|solo\s+(?:cuando|si)"
    r"|limit\w+|aun\s+(?:asi|cuando)|con\s+todo|pese\s+a\s+(?:ello|lo\s+anterior)|tambien\s+(?:ha|han)\s+(?:sostenido|advertido|precisado))\b"
)


def _citar_oracion(oracion: str) -> str:
    plano = " ".join(_MARCADOR.sub(lambda m: f"[{m.group(1)}]", oracion).split())
    return plano if len(plano) <= MAX_CHARS_ORACION_AVISADA else plano[:MAX_CHARS_ORACION_AVISADA].rsplit(" ", 1)[0] + "…"


def _oraciones_de(texto: str) -> list[str]:
    return [o.strip() for o in _FIN_ORACION.split(texto) if o.strip()]


def _posiciones_en_oracion(oracion: str) -> tuple[str, bool] | None:
    """(motivo, bloquea) si la oración de V se refiere al caso, a lo ocurrido o a su resultado; ninguno si es doctrina."""
    norm = lectura.plegar(oracion)
    con_cita = _MARCADOR.search(oracion) is not None
    if not con_cita and _REFERENCIA_AL_CASO.search(norm):
        return "se refiere al caso que se decide", True
    if not con_cita:
        for patron, motivo in (
            (_ACTUACION_DE_PARTE, "atribuye actuaciones o alegaciones a una parte del caso"),
            (_HECHOS_DEL_CASO, "da por probado o valora lo que consta en el expediente"),
        ):
            hallado = patron.search(norm)
            if hallado and not _CONDICIONAL_EN_ORACION.search(norm[: hallado.start()]):
                return motivo, False
    if _TOMA_PARTIDO.search(norm):
        return "anticipa el sentido de la decisión o da la razón a una parte", False
    return None


def _campos_de_consideraciones(cons: ConsideracionesLLM) -> list[tuple[str, str, int | None]]:
    return [
        ("procedibilidad", cons.procedibilidad, None),
        *((f"bloque {i} («{b.titulo}»)", b.texto, i - 1) for i, b in enumerate(cons.bloques, 1)),
    ]


def _bloque_sin_contrapeso(texto: str) -> bool:
    sin_marcas = _MARCADOR_CUALQUIERA.sub(" ", texto)
    return (
        contar_palabras(sin_marcas) >= MIN_PALABRAS_BLOQUE_SIN_CONTRAPESO
        and len(_oraciones_de(sin_marcas)) >= MIN_ORACIONES_BLOQUE_SIN_CONTRAPESO
        and not _CONTRAPESO.search(lectura.plegar(sin_marcas))
    )


def neutralidad_doctrinal(cons: ConsideracionesLLM) -> list[str]:
    """Avisa de lo que V no puede contener: referirse al caso, valorar lo ocurrido, anticipar el fallo o desarrollar una sola tesis.

    Solo bloquea la referencia inequívoca al caso («en el presente caso», «sub examine»); lo demás es un aviso con la oración."""
    bloqueos: list[str] = []
    avisos: list[str] = []
    for campo, texto, _ in _campos_de_consideraciones(cons):
        for oracion in _oraciones_de(texto):
            hallazgo = _posiciones_en_oracion(oracion)
            if hallazgo is None:
                continue
            motivo, bloquea = hallazgo
            if bloquea:
                bloqueos.append(
                    f"{BLOQUEA}Consideraciones, {campo}: la oración «{_citar_oracion(oracion)}» {motivo}. Regla: la sección V "
                    "solo expone el derecho aplicable, en abstracto; no la aplique ni se refiera al caso («en el presente "
                    "caso», «sub examine»). Reescriba la regla sin mencionarlo."
                )
            else:
                avisos.append(
                    f"{ALERTA}Consideraciones, {campo}: la oración «{_citar_oracion(oracion)}» {motivo}; la sección V solo "
                    "expone doctrina y debe servir para decidir en cualquier sentido. Reformúlela en abstracto o pida rehacer "
                    "las consideraciones."
                )
    for campo, texto, indice in _campos_de_consideraciones(cons):
        if indice is not None and _bloque_sin_contrapeso(texto):
            avisos.append(
                f"{ALERTA}Consideraciones, {campo}: no contiene ninguna salvedad, excepción ni regla en sentido contrario; V debe "
                "exponer las reglas que sostienen cada una de las tesis en disputa. Revise que el bloque no desarrolle solo la "
                "tesis de una parte."
            )
    return [*bloqueos, *avisos[: 2 * MAX_LINEAS_CITADAS]]


def _disposicion_efectiva(decision: Decision, reparo_id: str) -> str | None:
    for d in decision.por_reparo:
        if d.reparo_id == reparo_id:
            return d.disposicion
    return {"CONFIRMAR": "DESESTIMA", "REVOCAR": "ACOGE"}.get(decision.resultado or "")


def consideraciones_vs_decision(cons: ConsideracionesLLM, decision: Decision) -> list[str]:
    """Contrasta V, escrita antes de decidir, con la decisión del juez. Siempre avisos: V ya no se rehace desde el caso concreto.

    V se redacta a partir de los reparos, así que un bloque sin contrapeso sobre un reparo desestimado se presume inclinado
    hacia el impugnante; y toda oración que valora lo ocurrido o toma partido sobre un reparo ya decidido se vuelve a mostrar."""
    if decision.accion != "decidir":
        return []
    msgs: list[str] = []
    textos = _campos_de_consideraciones(cons)
    for campo, texto, _ in textos:
        for nombre, anunciado, decidido in _resultados_contradictorios(texto, decision):
            msgs.append(
                f"{ALERTA}Consideraciones (V), {campo}: anuncia {anunciado} como {nombre}, pero el juez decidió {decidido}. V se "
                "escribió antes de decidir y no puede contradecir el fallo; corríjala antes de firmar."
            )
    for campo, texto, indice in textos:
        if indice is None:
            continue
        reparos = [r for r in cons.bloques[indice].reparo_ids if _disposicion_efectiva(decision, r) in _DISPOSICIONES_QUE_DEFINEN]
        if not reparos:
            continue
        decididos = ", ".join(f"{r} (que el Despacho {_VERBO_DE_DISPOSICION[_disposicion_efectiva(decision, r) or '']})" for r in reparos)
        tomadas = [o for o in _oraciones_de(texto) if _posiciones_en_oracion(o) is not None]
        if tomadas:
            citadas = "; ".join(f"«{_citar_oracion(o)}»" for o in tomadas[:2])
            msgs.append(
                f"{ALERTA}Consideraciones (V), {campo}: desarrolla el reparo {decididos} y contiene oraciones que valoran lo "
                f"ocurrido o toman partido: {citadas}. Compruebe que no contradicen el sentido de la decisión antes de firmar."
            )
        elif any(_disposicion_efectiva(decision, r) == "DESESTIMA" for r in reparos) and _bloque_sin_contrapeso(texto):
            msgs.append(
                f"{ALERTA}Consideraciones (V), {campo}: desarrolla el reparo {decididos} sin ninguna salvedad ni regla en sentido "
                "contrario, y V se redactó a partir de los reparos: puede leerse como respaldo de la tesis que el Despacho no "
                "acogió. Revíselo antes de firmar."
            )
    return msgs


def _lista_de_reparos(ids: list[str]) -> str:
    return f"el reparo {ids[0]}" if len(ids) == 1 else f"los reparos {_enumerar(ids)}"


_SIN_VERIFICAR = {
    "sin_acceso": ("que no se pudieron consultar en la relatoría", "ábralas en la relatoría y verifíquelas a mano"),
    "barra": (
        f"cuyo pasaje no alcanzó la barra de relevancia ({UMBRAL_CUENTA:.0%}) y espera su confirmación",
        "lea el pasaje en el detalle de la cita y confírmelo si respalda la regla",
    ),
    "otra": ("que no se pudieron verificar contra la relatoría", "verifíquelas a mano"),
}
"""Por qué una cita en ``alerta`` no respalda un reparo, con lo que el juez puede hacer: no se obtuvo la página de la relatoría (se abre a mano),
el sistema eligió el pasaje y no llegó a la barra de relevancia (#287: se confirma, #288) o la página sí se consultó y la cita no quedó
comprobada por otra razón (el texto del modelo solo en parte, la mayoría sin delimitar)."""


def _causa_sin_verificar(c: CitaVerificada) -> str:
    if c.pasaje_del_sistema_a_revisar:
        return "barra"
    return "sin_acceso" if not c.pagina_ok else "otra"


def _reparos_sin_verificar(sin_verificar: dict[str, tuple[str, ...]]) -> str:
    """Una oración por cada grupo de reparos con las mismas causas, en un solo aviso."""
    grupos: dict[tuple[str, ...], list[str]] = {}
    for reparo, causas in sin_verificar.items():
        grupos.setdefault(causas, []).append(reparo)
    oraciones = []
    for causas, reparos in grupos.items():
        sujeto = f"{_lista_de_reparos(reparos)} {'solo cuenta' if len(reparos) == 1 else 'solo cuentan'}"
        if len(causas) == 1:
            que, hacer = _SIN_VERIFICAR[causas[0]]
            oraciones.append(f"{sujeto} con citas {que}; {hacer} antes de firmar.")
        else:
            partes = [f"con citas {_SIN_VERIFICAR[c][0]} ({_SIN_VERIFICAR[c][1]})" for c in causas]
            oraciones.append(f"{sujeto} {_enumerar(partes)}; resuélvalas antes de firmar.")
    return " ".join(o[:1].upper() + o[1:] if k else o for k, o in enumerate(oraciones))


def cobertura_citas_consideraciones(
    cons: ConsideracionesLLM, citas: list[CitaVerificada], reparos: Iterable[Reparo], anio_actual: int
) -> list[str]:
    """Avisa, sin bloquear, de lo que la jerarquía del despacho pide y V no cumple: una cita por reparo y por bloque, y sentencias
    actuales de unificación (SU) o de constitucionalidad (C) antes que las T. Lo que no se pueda cumplir queda dicho al juez."""
    utilizables = {c.id: c for c in citas if c.estado in ("ok", "alerta")}
    reparos = list(reparos)
    respaldo: dict[str, dict[str, CitaVerificada]] = {r.id: {} for r in reparos}
    for c in utilizables.values():
        for r in c.reparo_ids:
            if r in respaldo:
                respaldo[r][c.id] = c
    for b in cons.bloques:
        for id_ in dict.fromkeys(_MARCADOR.findall(b.texto)):
            if id_ in utilizables:
                for r in b.reparo_ids:
                    if r in respaldo:
                        respaldo[r].setdefault(id_, utilizables[id_])
    msgs: list[str] = []
    sin_cita = [r for r, ids in respaldo.items() if not ids]
    if sin_cita:
        msgs.append(
            f"{ALERTA}Jerarquía de citas: {_lista_de_reparos(sin_cita)} no cuenta{'' if len(sin_cita) == 1 else 'n'} con ninguna "
            "cita que respalde la regla que lo gobierna; el despacho pide citas que respondan exactamente a cada reparo. "
            "Pida rehacer las consideraciones indicando la sentencia que corresponde o agregue la jurisprudencia a mano "
            "antes de firmar."
        )
    sin_verificar = {
        r: tuple(causa for causa in _SIN_VERIFICAR if causa in {_causa_sin_verificar(x) for x in respaldo_r.values()})
        for r, respaldo_r in respaldo.items()
        if respaldo_r and all(x.estado == "alerta" for x in respaldo_r.values())
    }
    if sin_verificar:
        msgs.append(f"{ALERTA}Jerarquía de citas: {_reparos_sin_verificar(sin_verificar)}")
    sin_marcador = [f"{i} («{b.titulo}»)" for i, b in enumerate(cons.bloques, 1) if not _MARCADOR.search(b.texto)]
    if sin_marcador:
        msgs.append(
            f"{ALERTA}Jerarquía de citas: {'el bloque' if len(sin_marcador) == 1 else 'los bloques'} {_enumerar(sin_marcador)} "
            f"no {'cita' if len(sin_marcador) == 1 else 'citan'} ninguna sentencia; las reglas que desarrolla"
            f"{'' if len(sin_marcador) == 1 else 'n'} quedan sin respaldo jurisprudencial."
        )
    if utilizables:
        if not {c.tipo for c in utilizables.values()} & {"SU", "C"}:
            msgs.append(
                f"{ALERTA}Jerarquía de citas: ninguna de las sentencias citadas es de unificación (SU) ni de constitucionalidad "
                "(C); el despacho las prioriza sobre las T cuando existen. Verifique si una de ellas gobierna las reglas de V."
            )
        antiguas = [c for c in utilizables.values() if c.anio and anio_actual - c.anio > ANIOS_CITA_ACTUAL and not hitos.es_hito(c.sentencia_original)]
        if antiguas:
            msgs.append(
                f"{ALERTA}Jerarquía de citas: {_enumerar([_nombre_cita(c) for c in antiguas])} "
                f"{'es anterior' if len(antiguas) == 1 else 'son anteriores'} a {anio_actual - ANIOS_CITA_ACTUAL}; el despacho prioriza "
                "sentencias actuales. Verifique si una sentencia de unificación o una reiteración reciente sostiene la misma "
                "regla antes de firmar."
            )
    return msgs


def _ordenadas_por_estado(citas: Iterable[CitaVerificada]) -> list[CitaVerificada]:
    return sorted(citas, key=lambda c: c.estado != "ok")


def _describir_citas(citas: Iterable[CitaVerificada]) -> str:
    return ", ".join(f"[[CITA:{c.id}]] ({_nombre_cita(c)})" for c in citas)


def cita_por_argumento(caso: CasoConcretoLLM, citas: list[CitaVerificada], decision: Decision) -> list[str]:
    """Una regla de V por cada argumento de fondo de VI (los párrafos que resuelven reparos), sin repetir la misma en varios."""
    utilizables = _ordenadas_por_estado(c for c in citas if c.estado in ("ok", "alerta"))
    if not utilizables:
        return []
    por_id = {c.id: c for c in utilizables}
    absorbidos = {d.reparo_id for d in decision.por_reparo if d.disposicion == "ABSORBIDO"}
    msgs: list[str] = []
    usos: dict[str, list[int]] = {}
    de_fondo: list[tuple[int, list[str], list[str]]] = []
    for i, p in enumerate(caso.parrafos, 1):
        reparos = [r for r in p.reparo_ids if r not in absorbidos]
        if not reparos:
            continue
        marcadores = [m for m in dict.fromkeys(_MARCADOR.findall(p.texto)) if m in por_id]
        for m in marcadores:
            usos.setdefault(m, []).append(i)
        de_fondo.append((i, reparos, marcadores))
    for i, reparos, marcadores in de_fondo:
        propias = [c for c in utilizables if not c.reparo_ids or set(c.reparo_ids) & set(reparos)]
        que = f"que resuelve {_lista_de_reparos(reparos)}"
        if not marcadores and propias:
            msgs.append(
                f"{ALERTA}Caso concreto, párrafo {i}, {que}: no cierra con ninguna regla jurisprudencial de V. Regla: cada "
                f"argumento de fondo cierra con la cita de V que lo respalda; aquí aplican {_describir_citas(propias)}."
            )
        elif not marcadores:
            msgs.append(
                f"{ALERTA}Caso concreto, párrafo {i}, {que}: queda sin respaldo jurisprudencial, porque V no trae ninguna cita "
                "para ese reparo."
            )
        elif propias and not {c.id for c in propias} & set(marcadores):
            msgs.append(
                f"{ALERTA}Caso concreto, párrafo {i}, {que}: cierra con {_describir_citas(por_id[m] for m in marcadores)}, que "
                f"en V respalda otros reparos; las que respaldan este son {_describir_citas(propias)}."
            )
    for id_, parrafos in usos.items():
        if len(parrafos) < 2:
            continue
        otras = [
            c for c in utilizables
            if c.id not in usos and any(not c.reparo_ids or set(c.reparo_ids) & set(r) for i, r, _ in de_fondo if i in parrafos)
        ]
        if otras:
            msgs.append(
                f"{ALERTA}Caso concreto: la cita {id_} ({_nombre_cita(por_id[id_])}) cierra los párrafos {_enumerar(list(map(str, parrafos)))}; "
                f"el despacho pide una regla por argumento de fondo, y V trae además {_describir_citas(otras)}."
            )
    return msgs[: 2 * MAX_LINEAS_CITADAS]


def _tiras_de_palabras(texto: str, n: int = MAX_PALABRAS_REPETIDAS) -> set[tuple[str, ...]]:
    palabras = normalizar_texto(_MARCADOR_CUALQUIERA.sub(" ", texto), False).split()
    return {tuple(palabras[k : k + n]) for k in range(len(palabras) - n + 1)}


def repeticiones_en_caso(caso: CasoConcretoLLM, cons: ConsideracionesLLM, citas: list[CitaVerificada]) -> list[str]:
    """VI aplica la doctrina de V, no la repite: avisa de una oración que reproduce diez palabras seguidas de V o de una cita."""
    fuentes: list[tuple[str, set[tuple[str, ...]]]] = [
        ("las consideraciones (V)", _tiras_de_palabras("\n".join([cons.procedibilidad, *(b.texto for b in cons.bloques)])))
    ]
    fuentes += [
        (f"la cita {c.id} ({_nombre_cita(c)}), que el sistema ya inserta", _tiras_de_palabras(c.texto_citado))
        for c in citas
        if c.estado != "rechazada"
    ]
    msgs: list[str] = []
    for i, p in enumerate(caso.parrafos, 1):
        for oracion in _oraciones_de(p.texto):
            tiras = _tiras_de_palabras(oracion)
            origen = next((nombre for nombre, t in fuentes if tiras & t), None)
            if origen:
                msgs.append(
                    f"{ALERTA}Caso concreto, párrafo {i}: la oración «{_citar_oracion(oracion)}» repite literalmente un fragmento de "
                    f"{origen}. En VI aplique la regla a los hechos y remita a V con el marcador [[CITA:id]], sin transcribir lo ya "
                    "expuesto."
                )
                break
    return msgs[:MAX_LINEAS_CITADAS]
