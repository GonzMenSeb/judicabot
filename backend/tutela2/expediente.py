from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from datetime import date
from pathlib import Path

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from pydantic import ValidationError

from tutela2 import agencia, almacenamiento, citas, fechas, radicado, relleno, render, salidas, termino, vista
from tutela2.config import Config
from tutela2.documentos import auto as doc_auto
from tutela2.documentos import correos, formato, oficio
from tutela2.festivos import siguiente_habil
from tutela2.letras import _a_fecha, fecha_corta
from tutela2.models import CitaVerificada, DatosAuto, Decision, Ingesta, Metadatos

log = logging.getLogger("tutela2.expediente")

_CORREO = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_REMITENTE = re.compile(r"^\s*(?:De|Desde)\s*:?(?:\s+|$)", re.IGNORECASE)
_FALTA = re.compile(r"⟦FALTA[^⟧]*⟧")
_PARTES_CON_TEXTO = (RT.HEADER, RT.FOOTER)


def numerados(nombres: list[str | None]) -> list[str]:
    return [f"{i:03d}{n}" for i, n in enumerate(nombres, 1) if n is not None]


_FECHAS_DEL_AUTO = ("fecha", "fecha_reparto")
CAMPOS_AUTO = DatosAuto.model_fields.keys() - {"accionada_revisada"}
CAMPOS_DE_AGENCIA = frozenset({"agente_oficioso", "agente_oficioso_genero"})


class AutoInvalido(ValueError):
    """Cambios al auto que no se pueden guardar; errores son {campo, mensaje} con el campo como «auto.fecha»."""

    def __init__(self, errores: list[dict[str, str]]):
        super().__init__(" ".join(e["mensaje"] for e in errores))
        self.errores = errores


class AutoIlegible(ValueError):
    def __init__(self, recuperado: DatosAuto):
        super().__init__(
            "No se pudieron leer todos los datos guardados del auto (auto.json). "
            "Si aún no inició la redacción, abra o recargue Documentos, revise los datos y pulse «Guardar datos recuperados del auto». "
            "Si la redacción ya inició, pida al administrador restaurar una copia válida de auto.json antes de generar documentos."
        )
        self.recuperado = recuperado


def leer_auto(caso_dir: Path) -> DatosAuto | None:
    """Lo guardado en auto.json, o None si no hay. Una fecha que no cumple la política (fechas.py) se descarta, como si faltara.

    Los archivos anteriores a la validación pueden traer un año 0026 o 2062 que se escribió sin que nadie lo revisara:
    el caso sigue abriendo y la fecha se vuelve a derivar del acta de reparto.
    """
    ruta = Path(caso_dir) / "auto.json"
    bruto = None
    try:
        bruto = json.loads(ruta.read_text(encoding="utf-8"))
        if isinstance(bruto, dict):
            for campo in _FECHAS_DEL_AUTO:
                valor = bruto.get(campo)
                texto = valor.strip() if isinstance(valor, str) else valor
                if texto not in (None, "") and fechas.error_de_fecha(texto, campo) is not None:
                    log.warning("%s: se ignora %s de auto.json (%r): no cumple la política de fechas", Path(caso_dir).name, campo, valor)
                    bruto[campo] = None
        return DatosAuto.model_validate(bruto)
    except FileNotFoundError:
        return None
    except ValueError as e:
        log.warning("%s: auto.json no se puede interpretar por completo (%s)", ruta.parent.name, type(e).__name__)
        recuperado = DatosAuto()
        if isinstance(bruto, dict) and isinstance(e, ValidationError):
            invalidos = {error["loc"][0] for error in e.errors() if error["loc"]}
            recuperado = DatosAuto.model_validate({k: v for k, v in bruto.items() if k in DatosAuto.model_fields and k not in invalidos})
        raise AutoIlegible(recuperado) from e


def campos_de_agencia_vacios(auto: DatosAuto) -> set[str]:
    """Los campos de la agencia oficiosa que no se escriben ni se muestran mientras no haya agencia: los casos de antes quedan como estaban."""
    return set() if auto.agente_oficioso else set(CAMPOS_DE_AGENCIA)


def _errores_de_agencia(auto: DatosAuto) -> list[dict[str, str]]:
    errores = []
    if not auto.accionante:
        errores.append({"campo": "auto.accionante", "mensaje": "Con agencia oficiosa, indique la titular de los derechos: es a quien se ampara."})
    elif agencia.misma_persona(auto.agente_oficioso, auto.accionante):
        errores.append({"campo": "auto.agente_oficioso", "mensaje": "El agente oficioso y la titular de los derechos deben ser personas distintas."})
    if auto.agente_oficioso_genero is None:
        errores.append({"campo": "auto.agente_oficioso_genero", "mensaje": "Indique si es agente oficiosa o agente oficioso."})
    return errores


def auto_con_cambios(caso_dir: Path, md: Metadatos, cambios: dict) -> DatosAuto:
    """Lo guardado más `cambios`, o AutoInvalido (sin tocar nada) si una fecha no cumple la política.

    La fecha del auto no puede ser anterior a la de reparto (la del auto, o si no la del acta): ambas se editan
    en el mismo formulario, así que se rechaza en vez de avisar.
    """
    try:
        guardado = leer_auto(caso_dir) or DatosAuto()
    except AutoIlegible:
        if not CAMPOS_AUTO - CAMPOS_DE_AGENCIA <= cambios.keys():
            raise
        guardado = DatosAuto()
    pedido = {**guardado.model_dump(), **{k: v for k, v in cambios.items() if k in CAMPOS_AUTO}}
    if "accionada" in cambios:
        valor = cambios["accionada"]
        pedido["accionada_revisada"] = isinstance(valor, str) and "," in valor and ";" not in valor
    try:
        nuevo = DatosAuto.model_validate(pedido)
        if not nuevo.agente_oficioso:
            nuevo = nuevo.model_copy(update={"agente_oficioso_genero": None})
        elif errores := _errores_de_agencia(nuevo):
            raise AutoInvalido(errores)
    except ValidationError as e:
        errores = [
            {"campo": f"auto.{x['loc'][0]}", "mensaje": x["msg"]}
            for x in e.errors()
            if x["type"] == "fecha_invalida" and x["loc"]
        ]
        if not errores:
            raise
        raise AutoInvalido(errores) from None
    reparto = _a_fecha(nuevo.fecha_reparto) if nuevo.fecha_reparto else fechas.en_rango(_a_fecha(md.fechas.reparto_2a))
    dia = _a_fecha(nuevo.fecha)
    if reparto is not None and dia is not None and dia < reparto:
        raise AutoInvalido([{"campo": "auto.fecha", "mensaje": fechas.msg_auto_anterior_al_reparto(dia, reparto)}])
    return nuevo


def accionada_anterior(guardado: DatosAuto | None) -> str | None:
    if guardado is not None and not guardado.accionada_revisada:
        valor = (guardado.accionada or "").strip()
        if "," in valor and ";" not in valor:
            return valor
    return None


def accionadas_corregidas(guardado: DatosAuto | None) -> list[str]:
    if guardado is None or accionada_anterior(guardado):
        return []
    return [n.strip() for n in (guardado.accionada or "").split(";") if n.strip()]


def metadatos_con_partes(md: Metadatos, guardado: DatosAuto | None) -> Metadatos:
    if guardado is None:
        return md
    accionante = (guardado.accionante or "").strip()
    accionadas = accionadas_corregidas(guardado)
    cambios = {"accionante": accionante or md.accionante, "accionadas": accionadas or md.accionadas}
    agente = (guardado.agente_oficioso or "").strip()
    if agente and accionante and not agencia.misma_persona(agente, accionante):
        cambios |= {"agente_oficioso": agente, "agente_oficioso_genero": guardado.agente_oficioso_genero}
    return md.model_copy(update=cambios)


def auto_efectivo(caso_dir: Path, md: Metadatos, guardado: DatosAuto | None = None) -> DatosAuto:
    if guardado is None:
        guardado = leer_auto(caso_dir)
    base = doc_auto.auto_por_defecto(metadatos_con_partes(md, guardado))
    if guardado is None:
        return base
    cambios = guardado.model_dump(exclude={"accionante", "accionada", "accionada_revisada", *CAMPOS_DE_AGENCIA}, exclude_none=True)
    efectivo = base.model_copy(update=cambios)
    if guardado.fecha is None and guardado.fecha_reparto:
        reparto = _a_fecha(guardado.fecha_reparto)
        if reparto:
            efectivo.fecha = siguiente_habil(reparto).isoformat()
    return efectivo


def _corto(md: Metadatos) -> str:
    return radicado.corto(md.cui_2a or md.cui_1a or "")


def _acta(caso_dir: Path, ing: Ingesta):
    for d in ing.documentos:
        if d.rol == "acta_reparto_2a" and correos.es_confiable(ing, d):
            origen = Path(caso_dir) / "insumos" / d.ruta
            if origen.is_file():
                return origen
    return None


def hay_acta(caso_dir: Path, ing: Ingesta) -> bool:
    return _acta(Path(caso_dir), ing) is not None


def _nombres_previos(origen: Path | None, md: Metadatos) -> list[str | None]:
    acta = f"ActaRepartoSegunda{origen.suffix.lower()}" if origen is not None else None
    return [acta, f"AutoAsumeSegunda{_corto(md)}.docx"]


def generar_previos(caso_dir: Path, ing: Ingesta, cfg: Config, auto: DatosAuto, guardar_auto: DatosAuto | None = None) -> list[str]:
    caso_dir = Path(caso_dir)
    carpeta = salidas.principal(caso_dir)
    temporal = carpeta.with_name(carpeta.name + ".tmp")
    shutil.rmtree(temporal, ignore_errors=True)
    temporal.mkdir(parents=True)
    origen = _acta(caso_dir, ing)
    nombres = numerados(_nombres_previos(origen, ing.metadatos))
    try:
        if origen is not None:
            shutil.copyfile(origen, temporal / nombres[0])
        doc_auto.render_auto(ing.metadatos, auto, cfg, temporal / nombres[-1])
        if guardar_auto is not None:
            excluir = (set() if guardar_auto.accionada_revisada else {"accionada_revisada"}) | campos_de_agencia_vacios(guardar_auto)
            almacenamiento.escribir_atomico(caso_dir / "auto.json", guardar_auto.model_dump_json(indent=2, exclude=excluir))
    except Exception:
        shutil.rmtree(temporal, ignore_errors=True)
        raise
    shutil.rmtree(carpeta, ignore_errors=True)
    temporal.rename(carpeta)
    return [(carpeta / n).relative_to(salidas.raiz(caso_dir)).as_posix() for n in nombres]


def _buzon_juzgado(ing: Ingesta) -> str | None:
    docs = sorted(
        (d for d in ing.documentos if d.rol == "notificacion" and correos.es_confiable(ing, d)), key=lambda d: d.ruta
    )
    if not docs:
        return None
    lineas = docs[-1].texto().splitlines()
    for i, linea in enumerate(lineas):
        if _REMITENTE.match(linea):
            bloque = " ".join(lineas[i : i + 2])
            m = _CORREO.search(bloque)
            if m:
                return m.group(0)
    return None


def _sha(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def _parrafos_de(ruta: Path):
    doc = Document(str(ruta))
    raices = [doc.element.body]
    raices += [r.target_part.element for r in doc.part.rels.values() if r.reltype in _PARTES_CON_TEXTO]
    return ("".join(t.text or "" for t in p.iter(qn("w:t"))) for raiz in raices for p in raiz.iter(qn("w:p")))


def _faltas_en(ruta: Path) -> list[str]:
    return list(dict.fromkeys(m for texto in _parrafos_de(ruta) for m in _FALTA.findall(texto)))


def _rellenos_en(ruta: Path, corpus: relleno.Corpus) -> list[str]:
    """Marcadores de relleno que quedaron a la vista en un .docx ya generado (las marcas ``⟦…⟧`` no cuentan)."""
    return list(dict.fromkeys(m for texto in _parrafos_de(ruta) for m in relleno.marcadores_en_texto(texto, corpus)))


DOCUMENTOS_DE_TRABAJO = frozenset({"informe_verificacion.docx", "previo.docx", "requerimiento.docx"})


def pendientes_por_documento(caso_dir: Path) -> tuple[dict[str, list[str]], list[str]]:
    """Los marcadores ``⟦FALTA: …⟧`` de cada .docx generado y los que no se pudieron abrir.

    El informe cita los marcadores de los demás documentos, y el borrador previo y el requerimiento no se firman ni se envían:
    ninguno de los tres cuenta como un documento con datos sin completar.
    """
    pendientes: dict[str, list[str]] = {}
    sin_revisar: list[str] = []
    for rel in salidas.listar(caso_dir):
        if not rel.endswith(".docx") or (rel.startswith("trabajo/") and rel.rpartition("/")[2] in DOCUMENTOS_DE_TRABAJO):
            continue
        try:
            marcas = _faltas_en(salidas.resolver(caso_dir, rel))
        except Exception:
            log.warning("No se pudo buscar marcadores en %s de %s", rel, Path(caso_dir).name, exc_info=True)
            sin_revisar.append(rel)
            continue
        if marcas:
            pendientes[rel] = marcas
    return pendientes, sin_revisar


def _pendientes_fijos(decision: Decision, ing: Ingesta, hay_acta: bool, fecha_fallo: str, hoy: date | None = None) -> list[str]:
    pendientes = []
    if not decision.fecha_fallo:
        linea = f"Fecha del fallo: no se indicó; se usó la fecha de hoy ({fecha_corta(fecha_fallo)})."
        if not decision.fecha_oficio:
            linea += " El oficio a la Corte Constitucional usa la misma fecha."
        pendientes.append(linea)
    if decision.generar_formato:
        pendientes.append("Formato de calidad: se generó sin puntajes ni motivación; los completa quien evalúa.")
    pendientes += decision.advertencias()
    pendientes += [m for _, m in decision.advertencias_de_fechas(ing.metadatos, hoy)]
    if agencia.confirmada(ing.metadatos):
        pendientes.append(agencia.pendiente_de_firma(ing.metadatos))
    if not hay_acta or "acta_reparto_2a" in ing.esperados_faltantes:
        pendientes.append(
            "Acta de reparto de segunda instancia: no se encontró; el expediente se generó sin ella "
            "y la numeración empieza en 002."
        )
    docs = {d.doc_id: d for d in ing.documentos}

    def nombre(doc_id: str) -> str:
        return docs[doc_id].nombre if doc_id in docs else doc_id

    for doc_id in ing.docs_revisar:
        d = docs.get(doc_id)
        if d is None or d.ruido or doc_id in ing.docs_ajenos or d.rol == "producto_despacho":
            pendientes.append(f"Documento para revisar excluido del análisis: {nombre(doc_id)}.")
        else:
            pendientes.append(
                f"Documento para revisar incluido en el análisis con una marca de advertencia: {nombre(doc_id)}."
            )
    pendientes += [f"Documento ajeno excluido del análisis: {nombre(doc_id)}." for doc_id in ing.docs_ajenos]
    return pendientes


MAX_CHARS_MOTIVO_ALERTA = 400


def _motivo_de_alerta(cv: CitaVerificada) -> str:
    """Lo que dijo la verificación, sin el pasaje más cercano de la sentencia ni la regla genérica (el informe ya los trae en su tabla)."""
    motivos = [m.strip() for m in cv.motivos if m.strip() and not m.startswith(("El pasaje más cercano", citas.PREFIJO_REGLA))]
    texto = " ".join(m if m.endswith((".", "!", "?")) else f"{m}." for m in motivos)
    return texto if len(texto) <= MAX_CHARS_MOTIVO_ALERTA else f"{texto[: MAX_CHARS_MOTIVO_ALERTA - 1].rstrip()}…"


def _pendientes_de_citas(estado: dict, carpeta: Path) -> list[str]:
    """Una línea por cada cita «con alerta» que el fallo cita y que no lleva marca en el cuerpo.

    La que no se pudo comprobar porque la relatoría no respondió ya lleva ``⟦FALTA⟧`` y sale entre los datos por completar.
    Las demás no la llevan (una página antigua cuya sección no se logra delimitar llenaría el fallo de marcas), así que se
    anuncian aquí y en «Antes de firmar» de Fallo, con el motivo, para que ninguna llegue sin aviso a la firma.
    Sin la vista del fallo (no se pudo escribir) no se sabe cuáles cita, y se listan todas las que están con alerta.
    """
    try:
        usadas: set[str] | None = vista.ids_citados(json.loads((carpeta / vista.ARCHIVOS["fallo"]).read_text(encoding="utf-8")))
    except (OSError, ValueError, AttributeError):
        usadas = None
    lineas = []
    for crudo in estado.get("citas") or []:
        cv = CitaVerificada.model_validate(crudo)
        if usadas is not None and cv.id not in usadas:
            continue
        if cv.pasaje_del_sistema:
            lineas.append(
                f"Cita con pasaje elegido por el sistema: {citas.formatear_referencia(cv)} ({cv.id}). El modelo no entregó el texto y el "
                f"código tomó el pasaje literal más cercano a la regla «{cv.regla}»: confirme en la relatoría ({cv.url}) que la respalda antes de firmar."
            )
            continue
        if cv.estado != "alerta" or cv.relatoria:
            continue
        motivo = _motivo_de_alerta(cv)
        enlace = f" Compárela con la relatoría ({cv.url}) antes de firmar." if cv.url else " Compárela con la relatoría antes de firmar."
        lineas.append(
            f"Cita con alerta, sin marca en los .docx: {citas.formatear_referencia(cv)} ({cv.id}).{f' {motivo}' if motivo else ''}{enlace}"
        )
    return lineas


def _calcular_pendientes(raiz: Path, generados: list[str], fijos: list[str], corpus: relleno.Corpus | None = None) -> list[str]:
    """Los pendientes fijos, los ``⟦FALTA⟧`` de cada .docx generado y, como última red, los marcadores de relleno que alguno
    conserve a la vista (por ejemplo, en un texto que escribió el despacho: el del modelo ya llega sin ellos)."""
    faltas = []
    rellenos = []
    for rel in generados:
        if not rel.endswith(".docx"):
            continue
        faltas += [f"{Path(rel).name}: {marca}" for marca in _faltas_en(raiz / rel)]
        if corpus is not None and not rel.startswith("trabajo/"):
            rellenos += [
                f"{Path(rel).name}: posible texto de relleno sin quitar «{marcador}». Revíselo antes de firmar o enviar."
                for marcador in _rellenos_en(raiz / rel, corpus)
            ]
    return list(dict.fromkeys([*fijos, *faltas, *rellenos]))


def generar_final(caso_dir: Path, estado: dict, cfg: Config) -> dict[str, str]:
    caso_dir = Path(caso_dir)
    raiz = salidas.raiz(caso_dir)
    ing = Ingesta.model_validate(estado["ingesta"])
    corpus = relleno.Corpus.de_ingesta(ing, (c.get("texto_citado", "") for c in estado.get("citas") or []))
    hallados = relleno.hallar_en_estado(estado, corpus)
    md = relleno.proteger(Metadatos.model_validate(estado["metadatos"]), corpus)
    ing = ing.model_copy(update={"metadatos": md})
    decision = None
    for item in reversed(estado.get("decisiones") or []):
        if item.get("accion") == "decidir":
            decision = Decision.model_validate(item)
            break
    if decision is None:
        raise ValueError("No hay una decisión registrada: no se puede ensamblar el expediente.")

    hoy = termino.hoy()
    fecha_fallo = decision.fecha_fallo or hoy.isoformat()
    generados = generar_previos(caso_dir, ing, cfg, auto_efectivo(caso_dir, md))
    origen = _acta(caso_dir, ing)
    corto = _corto(md)
    nombres = _nombres_previos(origen, md) + [f"FalloSegunda{corto}.docx"]
    if decision.generar_formato:
        nombres.append(f"FormatoCalificacion{corto}.docx")
    nombres = numerados(nombres)
    carpeta = salidas.principal(caso_dir)

    fallo = nombres[len(generados)]
    render.render_fallo(estado, cfg, carpeta / fallo, hoy=hoy)
    generados.append((carpeta / fallo).relative_to(raiz).as_posix())
    formato_nombre = None
    if decision.generar_formato:
        formato_nombre = nombres[-1]
        formato.render_formato(md, decision, cfg, carpeta / formato_nombre, hoy=hoy)
        generados.append((carpeta / formato_nombre).relative_to(raiz).as_posix())

    por_radicar = salidas.por_radicar(caso_dir)
    oficio.render_oficio(md, decision.fecha_oficio or fecha_fallo, cfg, por_radicar / "OficioRemiteCorteConstitucional.docx")
    generados.append("por_radicar/OficioRemiteCorteConstitucional.docx")

    borr = salidas.borradores(caso_dir)
    correos.render_notificacion(md, ing, cfg, fallo, borr / "NotificacionFalloPartes.docx")
    generados.append("borradores_correo/NotificacionFalloPartes.docx")
    if formato_nombre:
        correos.render_envio_formato(md, cfg, formato_nombre, borr / "EnvioFormatoCalidad.docx", para=_buzon_juzgado(ing))
        generados.append("borradores_correo/EnvioFormatoCalidad.docx")
    if decision.compulsa:
        correos.render_compulsa(md, decision, cfg, fallo, borr / "RemisionCompulsaCopias.docx")
        generados.append("borradores_correo/RemisionCompulsaCopias.docx")

    trabajo = salidas.trabajo(caso_dir)
    render.render_declaracion_ia(estado, cfg, trabajo / "declaracion_ia.docx", hoy=hoy)
    fijos = _pendientes_fijos(decision, ing, origen is not None, fecha_fallo, hoy)
    fijos += _pendientes_de_citas(estado, carpeta)
    fijos += relleno.pendientes_de_documentos(hallados)
    pendientes = _calcular_pendientes(raiz, [*generados, "trabajo/declaracion_ia.docx"], fijos, corpus)
    render.render_informe(estado, cfg, trabajo / "informe_verificacion.docx", pendientes=pendientes)
    generados += ["trabajo/informe_verificacion.docx", "trabajo/declaracion_ia.docx"]

    return {rel: _sha(raiz / rel) for rel in generados}
