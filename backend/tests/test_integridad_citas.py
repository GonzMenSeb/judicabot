"""Integridad de las citas elegidas por el sistema y de los reintentos (judicabot#277, #278, #280, #281).

Todo es sintético: sentencias, páginas de la relatoría y partes inventadas; el modelo es un fake con salidas escritas a mano y la
relatoría se instala en la caché (sin red). Lo que estas pruebas no pueden decir: si un modelo real, ante el error nuevo, nombra otra
sentencia que sí trate la regla, ni cuántos pasajes de una relatoría real superan el 75 % de cercanía léxica.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from test_citas import _csv_bytes, _pagina, _poner_pagina
from test_graph import DECISION, ingesta_sintetica
from tutela2 import citas, graph, lint, render
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient, leer_secciones
from tutela2.models import CitaPropuesta, CitaVerificada

DOCTRINA = {
    "T-200/22": [
        "La carencia actual de objeto por hecho superado se configura cuando la entidad accionada satisface la pretensión durante el trámite de la tutela, de modo que cualquier orden del juez caería en el vacío y la acción pierde su razón de ser.",
        "La inmediatez exige que la acción de tutela se interponga dentro de un término razonable contado desde el hecho vulnerador; la Corte ha entendido que seis meses constituyen un plazo prudencial salvo circunstancias que justifiquen una demora mayor.",
        "La notificación personal de los actos administrativos garantiza el principio de publicidad y permite que los destinatarios ejerzan su derecho de defensa dentro de los términos señalados por la ley.",
    ],
    "SU-082/95": [
        "La autoridad accionada debe resolver de fondo la solicitud del peticionario dentro del término legal, con una respuesta clara, precisa y congruente con lo pedido, sin que baste una comunicación evasiva o meramente formal.",
        "El hábeas data protege la facultad de conocer, actualizar y rectificar la información que reposa en los bancos de datos, de modo que el dato negativo no puede permanecer indefinidamente en las centrales de riesgo.",
    ],
    "T-892/11": [
        "La subsidiariedad de la acción de tutela exige agotar los mecanismos ordinarios de defensa judicial antes de acudir al juez constitucional, salvo que estos no sean idóneos ni eficaces para evitar un perjuicio irremediable.",
        "La legitimación por activa en la tutela permite que el titular de los derechos fundamentales los reclame por sí mismo, por representante, por agente oficioso o por el Defensor del Pueblo cuando el titular no pueda hacerlo.",
    ],
    "SU-712/13": [
        "El debido proceso administrativo exige que la autoridad notifique al afectado de las decisiones que lo involucran, le conceda oportunidad razonable para ser oído y valore las pruebas que aporte antes de adoptar una determinación definitiva.",
        "La carga de la prueba corresponde en principio a quien afirma un hecho, aunque el juez de tutela puede decretar pruebas de oficio cuando lo requiera para establecer la verdad de lo ocurrido y proteger los derechos invocados.",
    ],
    "T-157/14": [
        "La protección del medio ambiente sano es un deber del Estado y de los particulares, que comprende la prevención del daño ecológico, la conservación de áreas de especial importancia y la sanción de quienes lo causen.",
    ],
}
T200, SU082, T892, SU712, T157 = "T-200/22", "SU-082/95", "T-892/11", "SU-712/13", "T-157/14"
P_INMEDIATEZ = DOCTRINA[T200][1]
P_PETICION = DOCTRINA[SU082][0]
P_SUBSIDIARIEDAD = DOCTRINA[T892][0]
P_PRUEBA = DOCTRINA[SU712][1]
P_DEBIDO_PROCESO = DOCTRINA[SU712][0]

R_ORIGINAL = (
    "La tutela debe interponerse en un plazo razonable y proporcionado desde el hecho que vulnera el derecho y el juez valora "
    "la idoneidad del medio ordinario."
)
R_A_LA_MEDIDA = "La acción de tutela se interpone en un término razonable contado desde el hecho vulnerador y seis meses es un plazo prudencial."
R_PETICION = "La autoridad debe resolver de fondo la solicitud del peticionario dentro del término legal con una respuesta clara, precisa y congruente."
R_SUBSIDIARIEDAD = (
    "La tutela exige agotar los mecanismos ordinarios de defensa judicial antes de acudir al juez salvo que no sean idóneos ni eficaces "
    "para evitar un perjuicio irremediable."
)
R_PRUEBA = "El juez de tutela decreta pruebas de oficio para establecer los hechos."
R_DEBIDO_PROCESO = "La autoridad administrativa debe notificar al afectado y darle oportunidad de defenderse y aportar pruebas dentro del proceso."
R_AJENA = "El reporte negativo caduca y el titular puede exigir la actualización de su dato financiero."

PASAJE_OFRECIDO = re.compile(r"dice textualmente: «(.+?)»", re.S)
IDENT = {T200: "T-200-22", SU082: "SU082-95", T892: "T-892-11", SU712: "SU712-13", T157: "T-157-14"}


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    def _falla(req, timeout=None):
        raise urllib.error.URLError("sin red en los tests")

    monkeypatch.setattr(urllib.request, "urlopen", _falla)


@pytest.fixture
def cfg(tmp_path) -> Config:
    c = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=True, cache_dir=str(tmp_path / "cache"))
    c.cache_path().mkdir(parents=True, exist_ok=True)
    (c.cache_path() / "cc_sentencias.csv").write_bytes(_csv_bytes())
    for ident, parrafos in DOCTRINA.items():
        _poner_pagina(c, f"{IDENT[ident]}.htm", _pagina(IDENT[ident], "".join(f"<p class=MsoNormal>{p}</p>" for p in parrafos)))
    return c


class Modelo:
    """FakeClient con las citas de consideraciones escritas a mano por intento. Un intento es una lista de ``(sentencia, regla, texto)``
    o una función de las secciones del mensaje (``ERRORES``, ...) a esa lista: así el modelo puede copiar lo que el error le ofrece."""

    def __init__(self, *intentos):
        self.base, self.intentos, self.n, self.mensajes = FakeClient(), list(intentos), 0, []

    @property
    def llamadas(self):
        return self.base.llamadas

    def pedidas(self) -> list[dict[str, str]]:
        return [leer_secciones(u) for n, u in self.llamadas if n == "consideraciones"]

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "consideraciones":
            intento = self.intentos[min(self.n, len(self.intentos) - 1)]
            self.n += 1
            guion = intento(leer_secciones(user)) if callable(intento) else intento
            reparos = salida.bloques[0].reparo_ids
            salida.citas = [
                CitaPropuesta(id=f"c{k}", sentencia=ident, regla=regla, texto_citado=texto, reparo_ids=reparos)
                for k, (ident, regla, texto) in enumerate(guion, 1)
            ]
            marcadores = " ".join(f"En la [[CITA:c{k}]], la Corte Constitucional reiteró la regla aplicable." for k in range(1, len(guion) + 1))
            salida.bloques[0].texto = (
                "La carencia actual de objeto por hecho superado se configura cuando desaparece la afectación que dio origen "
                "a la acción de tutela y la pretensión queda satisfecha. No obstante, si la afectación persiste, la regla no opera. "
                + marcadores
            )
            salida.bloques[1].texto = (
                "La Corte Constitucional ha entendido que, a falta de regulación legal expresa, corresponde al juez fijar un término "
                "razonable para la conservación de los datos negativos; salvo que exista una norma que lo disponga, caso en el cual se aplica."
            )
        return salida, meta


def copia_lo_que_el_error_ofrece(ident: str, regla: str, otro: tuple[str, str, str]):
    """El modelo del issue #277: si el error le ofrece un pasaje, lo copia y reescribe la regla a la medida; si no, no sabe qué copiar."""

    def intento(secciones: dict[str, str]):
        ofrecido = PASAJE_OFRECIDO.search(secciones.get("ERRORES", ""))
        return [(ident, regla, ofrecido.group(1) if ofrecido else ""), otro]

    return intento


def correr(cfg: Config, tmp_path: Path, modelo: Modelo, decidir: bool = False):
    g = graph.construir(cfg, modelo, InMemorySaver())
    h = {"configurable": {"thread_id": "caso-1"}}
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica()), h, durability="sync")
    if decidir:
        g.invoke(Command(resume=DECISION), h, durability="sync")
    return g.get_state(h).values


def por_id(v: dict) -> dict[str, CitaVerificada]:
    return {c["id"]: CitaVerificada.model_validate(c) for c in v["citas"]}


def alertas(v: dict, prefijo: str) -> list[str]:
    return [m for m in v["alertas"]["consideraciones"] if m.startswith(prefijo)]


# --- el escenario sintético tiene la cercanía léxica que dice -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ident, regla, esperada",
    [
        (T200, R_ORIGINAL, (0.30, 0.45)),
        (T200, R_A_LA_MEDIDA, (0.99, 1.01)),
        (SU082, R_PETICION, (0.75, 1.01)),
        (T892, R_SUBSIDIARIEDAD, (0.75, 1.01)),
        (SU712, R_DEBIDO_PROCESO, (0.45, 0.75)),
        (SU712, R_PRUEBA, (0.75, 1.01)),
    ],
)
def test_la_cercania_de_cada_escenario_sintetico(cfg, ident, regla, esperada):
    p = citas.identificar_sentencia(ident)
    texto = citas.consultar_relatoria(citas.url_relatoria(p[0], p[1], p[3], p[2]), cfg).texto
    mejor = citas.pasajes_candidatos(citas.separar_secciones(texto).mayoria, regla, cfg.min_palabras_cita)[0]
    assert esperada[0] <= mejor.relevancia < esperada[1]


# --- #277: el reintento copia el pasaje que el sistema ofreció --------------------------------------------------------------------------


def test_277_el_reintento_no_convierte_un_pasaje_bajo_el_umbral_en_una_verificada_sin_marca(cfg, tmp_path):
    """Reproducción fiel del issue: intento 1, el código rechaza c1 (la mejor coincidencia queda bajo el umbral); intento 2, el modelo vuelve con
    esa sentencia, el pasaje copiado y la regla reescrita a la medida. Antes quedaba «verificada» sin marca y con el umbral sin efecto."""
    otro = (SU082, R_PETICION, "")
    modelo = Modelo([(T200, R_ORIGINAL, ""), otro], copia_lo_que_el_error_ofrece(T200, R_A_LA_MEDIDA, otro))
    v = correr(cfg, tmp_path, modelo)
    c = por_id(v)
    assert c["c1"].estado != "ok" or c["c1"].pasaje_del_sistema
    assert not (c["c1"].estado == "ok" and c["c1"].resolucion is None)


def test_277_el_error_del_reintento_no_ofrece_el_pasaje_y_dice_que_hacer(cfg, tmp_path):
    otro = (SU082, R_PETICION, "")
    modelo = Modelo([(T200, R_ORIGINAL, ""), otro], [(T200, R_ORIGINAL, ""), otro])
    v = correr(cfg, tmp_path, modelo)
    errores = modelo.pedidas()[1]["ERRORES"]
    assert "dice textualmente" not in errores and P_INMEDIATEZ not in errores and "cópielo" not in errores
    assert "T-200/22" in errores and "c1" in errores and "no reescriba la regla para ajustarla a un pasaje" in errores
    assert "Cambie de sentencia por otra que sí trate esa regla" in errores
    c1 = por_id(v)["c1"]
    assert c1.pasaje_cercano == P_INMEDIATEZ and c1.resolucion == "sin_relevancia"


def test_277_si_el_modelo_copia_el_pasaje_sin_que_se_lo_ofrezcan_se_trata_como_pasaje_del_sistema_contra_la_regla_original(cfg, tmp_path, caplog):
    otro = (SU082, R_PETICION, "")
    modelo = Modelo([(T200, R_ORIGINAL, ""), otro], [(T200, R_A_LA_MEDIDA, P_INMEDIATEZ), otro])
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v = correr(cfg, tmp_path, modelo)
    c1 = por_id(v)["c1"]
    assert c1.copiado_del_sistema and c1.regla_evaluada == R_ORIGINAL and c1.regla == R_A_LA_MEDIDA
    assert (c1.estado, c1.resolucion) == ("rechazada", "sin_relevancia")
    assert "que el sistema ya había propuesto para la regla" in " ".join(c1.motivos) and "copiarlo no lo vuelve pertinente" in " ".join(c1.motivos)
    assert [m for m in alertas(v, "BLOQUEA:") if "se exigen al menos 2" in m]
    assert any("copiados del sistema: 1" in r.getMessage() for r in caplog.records)


def test_277_la_copia_con_cercania_intermedia_queda_para_revisar_y_la_alta_cuenta_con_marca(cfg, tmp_path):
    medio = (SU712, R_DEBIDO_PROCESO, "")
    alto = (T892, R_SUBSIDIARIEDAD, "")
    modelo = Modelo([medio, alto], [(SU712, "La autoridad debe oír y notificar al afectado antes de decidir.", P_DEBIDO_PROCESO), (T892, "La subsidiariedad.", P_SUBSIDIARIEDAD)])
    v = correr(cfg.model_copy(update={"min_citas_ok": 3}), tmp_path, modelo)
    assert modelo.n >= 2
    c = por_id(v)
    assert (c["c1"].estado, c["c1"].resolucion, c["c1"].copiado_del_sistema) == ("alerta", "sistema_a_revisar", True)
    assert c["c1"].regla_evaluada == R_DEBIDO_PROCESO
    assert (c["c2"].estado, c["c2"].resolucion, c["c2"].copiado_del_sistema) == ("ok", "sistema", True)
    assert c["c2"].regla_evaluada == R_SUBSIDIARIEDAD and c["c2"].pasaje_del_sistema


def test_277_la_regla_original_se_arrastra_si_el_modelo_sigue_reescribiendola(cfg, tmp_path):
    otro = (SU082, R_PETICION, "")
    modelo = Modelo(
        [(T200, R_ORIGINAL, ""), otro],
        [(T200, R_A_LA_MEDIDA, P_INMEDIATEZ), (SU082, "Otra regla.", "")],
        [(T200, "Un término razonable y seis meses.", P_INMEDIATEZ), otro],
    )
    v = correr(cfg, tmp_path, modelo)
    c1 = por_id(v)["c1"]
    assert modelo.n >= 2 and c1.regla_evaluada == R_ORIGINAL and c1.estado == "rechazada"


@pytest.mark.parametrize(
    "texto, esperado",
    [
        (P_INMEDIATEZ, True),
        (P_INMEDIATEZ.upper().replace(",", " ;"), True),
        (P_INMEDIATEZ.replace("seis meses", "siete meses"), True),
        (" ".join(P_INMEDIATEZ.split()[5:]), True),
        (P_INMEDIATEZ + " " + P_PETICION, True),
        (P_PETICION, False),
        ("La inmediatez es un requisito.", False),
    ],
)
def test_277_coincidencia_con_un_pasaje_ofrecido(texto, esperado):
    assert citas.coincide_con_pasaje(texto, P_INMEDIATEZ) is esperado


def test_277_lo_que_el_modelo_recuerda_y_no_es_un_pasaje_ofrecido_sigue_verificandose_como_siempre(cfg, tmp_path):
    modelo = Modelo([(SU082, R_PETICION, P_PETICION), (T892, R_SUBSIDIARIEDAD, P_SUBSIDIARIEDAD)])
    v = correr(cfg, tmp_path, modelo)
    for c in por_id(v).values():
        assert (c.estado, c.resolucion, c.copiado_del_sistema, c.pasaje_del_sistema) == ("ok", None, False, False)


def test_277_la_ruta_de_casi_literal_de_231_no_cambia(cfg, tmp_path):
    """Un texto del modelo que casi es literal sigue recibiendo en el error el pasaje más cercano a lo que él escribió."""
    casi = P_PETICION.replace("clara, precisa y congruente", "clara y completa")
    modelo = Modelo([(SU082, R_PETICION, casi), (T892, R_SUBSIDIARIEDAD, P_SUBSIDIARIEDAD)], [(SU082, R_PETICION, casi), (T892, R_SUBSIDIARIEDAD, P_SUBSIDIARIEDAD)])
    correr(cfg, tmp_path, modelo)
    assert f"dice textualmente: «{P_PETICION}»" in modelo.pedidas()[1]["ERRORES"]


# --- #278: solo cuenta lo que supera la barra calibrada -----------------------------------------------------------------------------


def test_278_un_pasaje_entre_el_piso_y_la_barra_queda_para_revisar_y_no_cuenta_para_el_minimo(cfg, tmp_path):
    modelo = Modelo([(T892, R_SUBSIDIARIEDAD, ""), (SU712, R_DEBIDO_PROCESO, "")])
    v = correr(cfg, tmp_path, modelo)
    c = por_id(v)
    assert (c["c1"].estado, c["c1"].resolucion) == ("ok", "sistema")
    assert (c["c2"].estado, c["c2"].resolucion, c["c2"].pasaje_del_sistema) == ("alerta", "sistema_a_revisar", False)
    assert c["c2"].texto_citado == P_DEBIDO_PROCESO and c["c2"].cobertura == 1.0
    assert "se exige el 75% para contarlo como verificado" in c["c2"].motivos[0] and c["c2"].motivos[0].startswith("Pasaje propuesto por el sistema para revisar")
    assert lint.recuento_de_citas(list(c.values()))[0] == 1 and lint.faltan_citas(c.values(), 2) == 1
    (bloqueo,) = [m for m in alertas(v, "BLOQUEA:") if "se exigen al menos 2" in m]
    assert "tienen 1 cita verificada" in bloqueo and "para revisar: 1" in bloqueo and "no cuentan" in bloqueo
    assert [m for m in alertas(v, "ALERTA:") if m.startswith("ALERTA: La cita c2") and "requiere revisión" in m]


def test_278_por_encima_de_la_barra_el_pasaje_del_sistema_cuenta_y_sigue_marcado(cfg, tmp_path):
    modelo = Modelo([(T892, R_SUBSIDIARIEDAD, ""), (SU712, R_PRUEBA, "")])
    v = correr(cfg, tmp_path, modelo)
    c = por_id(v)
    assert all(x.estado == "ok" and x.pasaje_del_sistema for x in c.values())
    assert [m for m in alertas(v, "ALERTA:") if "requiere confirmación" in m and "Pasaje elegido por el sistema" in m] and not alertas(v, "BLOQUEA:")


def test_278_el_piso_de_0_45_sigue_rechazando_y_los_numeros_de_la_calibracion_sostienen_la_barra():
    import json

    pares = json.loads((Path(__file__).parent / "fixtures" / "calibracion_relevancia.json").read_text(encoding="utf-8"))["pares"]
    assert len(pares) >= 90 and len({p["sentencia"] for p in pares}) >= 15
    assert citas.UMBRAL_RELEVANCIA == 0.45 and citas.UMBRAL_CUENTA == 0.75

    def precision(desde: float):
        elegidos = [p for p in pares if p["relevancia"] >= desde]
        return len(elegidos), sum(p["etiqueta"] == "s" for p in elegidos) / len(elegidos), sum(p["etiqueta"] == "n" for p in elegidos)

    n_hoy, prec_hoy, sin_respaldo_hoy = precision(citas.UMBRAL_RELEVANCIA)
    n, prec, sin_respaldo = precision(citas.UMBRAL_CUENTA)
    assert prec_hoy < 0.7 and sin_respaldo_hoy >= 10
    assert n >= 15 and prec >= 0.8 and sin_respaldo == 0


def test_278_la_relevancia_de_un_pasaje_conocido_es_la_del_candidato(cfg):
    p = citas.identificar_sentencia(SU712)
    mayoria = citas.separar_secciones(citas.consultar_relatoria(citas.url_relatoria(p[0], p[1], p[3], p[2]), cfg).texto).mayoria
    for regla in (R_DEBIDO_PROCESO, R_PRUEBA):
        cand = citas.pasajes_candidatos(mayoria, regla, cfg.min_palabras_cita)[0]
        assert citas.relevancia_del_pasaje(mayoria, cand.texto, regla) == cand.relevancia
    assert citas.relevancia_del_pasaje(mayoria, P_PRUEBA, "") == 0.0


# --- #281: una rechazada no bloquea ni cuesta reintentos cuando el mínimo ya se cumple --------------------------------------------


MINIMO_CUBIERTO_CON_UNA_RECHAZADA = [(SU082, R_PETICION, ""), (T892, R_SUBSIDIARIEDAD, ""), (T157, R_AJENA, "")]


def test_281_una_rechazada_con_el_minimo_cubierto_es_una_alerta_y_no_gasta_reintentos(cfg, tmp_path, caplog):
    modelo = Modelo(MINIMO_CUBIERTO_CON_UNA_RECHAZADA)
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 1 and v["intentos"]["consideraciones"] == 1 and v["errores"] == []
    assert not alertas(v, "BLOQUEA:") and graph.reglas_sin_cumplir(v["alertas"]) == {}
    (alerta,) = [m for m in alertas(v, "ALERTA:") if "no se pudo respaldar con un pasaje de la sentencia" in m]
    assert alerta.startswith("ALERTA: La cita c3 (T-157/14)") and "el mínimo de citas verificadas ya se cumple" in alerta
    assert "⟦FALTA: cita rechazada" in alerta and "Regla de oro" not in alerta and "Regla de las citas" not in alerta
    (cierre,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("consideraciones: 1 intento;")]
    assert "2 verificadas (2 con el pasaje elegido por el sistema), 1 rechazada (1 sin pasaje pertinente en la sentencia; 1 sin bloquear porque el mínimo ya se cumple)" in cierre
    assert cierre.endswith("cierre: sin errores bloqueantes")


def test_281_en_el_documento_la_rechazada_queda_con_el_marcador_de_cita_rechazada_y_el_conteo_coincide(cfg, tmp_path):
    v = correr(cfg, tmp_path, Modelo(MINIMO_CUBIERTO_CON_UNA_RECHAZADA), decidir=True)
    ruta = tmp_path / "salida" / "fallo.docx"
    ruta.parent.mkdir()
    render.render_fallo(v, cfg, ruta)
    from tutela2 import expediente

    marcas = expediente._faltas_en(ruta)
    assert [m for m in marcas if m.startswith("⟦FALTA: cita rechazada T-157/14")]
    assert not [m for m in marcas if "citas de jurisprudencia" in m]
    pendientes = expediente._calcular_pendientes(ruta.parent, ["fallo.docx"], expediente._pendientes_de_citas(v, ruta.parent))
    assert any(p.startswith("fallo.docx: ⟦FALTA: cita rechazada T-157/14") for p in pendientes)


def test_281_con_el_minimo_sin_cubrir_la_rechazada_sigue_bloqueando_y_repitiendo(cfg, tmp_path):
    modelo = Modelo([(SU082, R_PETICION, ""), (T157, R_AJENA, "")], [(SU082, R_PETICION, ""), (SU712, R_PRUEBA, "")])
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2 and v["errores"] == []
    primera = modelo.pedidas()[1]["ERRORES"]
    assert "La cita c2 (T-157/14) fue rechazada" in primera or "Cita c2 (T-157/14, rechazada)" in primera


def test_281_el_caso_del_issue_cambia_de_sentencia_en_cada_intento_sin_ganar_citas_y_se_corta_en_dos_llamadas(cfg, tmp_path, caplog):
    modelo = Modelo([(SU082, R_PETICION, ""), (T157, R_AJENA, "")], [(SU082, R_PETICION, ""), (T200, R_AJENA, "")], [(SU082, R_PETICION, ""), (SU712, R_AJENA, "")])
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2 and v["intentos"]["consideraciones"] == 2
    assert v["sin_reintento"] == {"consideraciones": graph.SIN_AVANCE_EN_CITAS}
    assert [m for m in alertas(v, "ALERTA:") if "no ganó citas verificadas y las citas sin respaldo cambiaron de sentencia" in m]
    assert graph.reglas_sin_cumplir(v["alertas"])["consideraciones"]
    (cierre,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("consideraciones: 2 intentos;")]
    assert "el último intento no ganó citas verificadas" in cierre and "no se repitió la llamada" in cierre


def test_281_si_el_conjunto_de_rechazadas_crece_sin_ganar_citas_tampoco_se_repite(cfg, tmp_path):
    modelo = Modelo([(SU082, R_PETICION, ""), (T157, R_AJENA, "")], [(SU082, R_PETICION, ""), (T157, R_AJENA, ""), (T200, R_AJENA, "")], [(SU082, R_PETICION, "")])
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2 and v["sin_reintento"] == {"consideraciones": graph.SIN_AVANCE_EN_CITAS}


def test_281_si_el_segundo_intento_gana_una_verificada_no_se_corta(cfg, tmp_path):
    modelo = Modelo([(SU082, R_PETICION, ""), (T157, R_AJENA, "")], [(SU082, R_PETICION, ""), (T892, R_SUBSIDIARIEDAD, "")])
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2 and v["errores"] == [] and not v["sin_reintento"]


def test_281_si_las_rechazadas_se_reducen_sin_ganar_citas_todavia_se_puede_reintentar(cfg, tmp_path):
    modelo = Modelo(
        [(SU082, R_PETICION, ""), (T157, R_AJENA, ""), (T200, R_AJENA, "")],
        [(SU082, R_PETICION, ""), (T157, R_AJENA, "")],
        [(SU082, R_PETICION, ""), (T892, R_SUBSIDIARIEDAD, "")],
    )
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 3 and v["errores"] == []


def test_281_los_errores_identicos_siguen_cortando_como_en_272(cfg, tmp_path):
    modelo = Modelo([(SU082, R_PETICION, ""), (T157, R_AJENA, "")])
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2 and v["sin_reintento"] == {"consideraciones": "mismos errores que el intento anterior"}


# --- la cuenta de «faltan» es una sola en el borrador, Fallo («Antes de firmar»), el informe y el .docx -------------------------------


def test_278_281_el_conteo_y_el_faltante_coinciden_en_el_borrador_el_fallo_el_informe_y_el_docx(cfg, tmp_path):
    from docx import Document

    from tutela2 import expediente, vista

    v = correr(cfg, tmp_path, Modelo([(T892, R_SUBSIDIARIEDAD, ""), (SU712, R_DEBIDO_PROCESO, "")]), decidir=True)
    salida = tmp_path / "salida"
    salida.mkdir()
    ruta = salida / "fallo.docx"
    render.render_fallo(v, cfg, ruta)
    marca = "⟦FALTA: citas de jurisprudencia (hay 1 cita verificada y 0 por verificar y 1 con pasaje por confirmar; se exigen al menos 2)⟧"
    assert marca in expediente._faltas_en(ruta)
    (bloqueo,) = [m for m in alertas(v, "BLOQUEA:") if "se exigen al menos 2" in m]
    assert "tienen 1 cita verificada" in bloqueo
    datos = json.loads((salida / vista.ARCHIVOS["fallo"]).read_text(encoding="utf-8"))
    assert {c["id"]: c["estado"] for c in datos["citas"]} == {"c1": "revisar", "c2": "revisar"}
    lineas = expediente._pendientes_de_citas(v, salida)
    assert len(lineas) == 2 and any("Cita con alerta, sin marca en los .docx" in x and "(c2)" in x for x in lineas)
    pendientes = expediente._calcular_pendientes(salida, ["fallo.docx"], lineas)
    assert f"fallo.docx: {marca}" in pendientes
    informe = salida / "informe.docx"
    render.render_informe(v, cfg, informe, pendientes=pendientes)
    d = Document(str(informe))
    texto = "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
    assert "2 citas: 1 ok, 1 con alerta, 0 rechazadas." in texto and marca in texto


# --- #280: vigencia (neutral), edad en el reintento que ya ocurre y lista curada de hitos (vacía por defecto) ------------------------


@pytest.fixture
def hitos_en(tmp_path, monkeypatch):
    """Apunta la lista de hitos a un archivo de la prueba y vacía la caché de lectura al terminar."""
    from tutela2 import hitos

    def poner(contenido: str):
        ruta = tmp_path / "hitos.json"
        ruta.write_text(contenido, encoding="utf-8")
        monkeypatch.setattr(hitos, "RUTA", ruta)
        hitos.cargar.cache_clear()
        return hitos

    yield poner
    hitos.cargar.cache_clear()


def test_280_la_lista_de_hitos_viene_vacia_y_tiene_esquema():
    from tutela2 import hitos

    datos = json.loads(hitos.RUTA.read_text(encoding="utf-8"))
    assert datos == {"version": 1, "hitos": []}
    assert hitos.cargar() == () and not hitos.es_hito("SU-961/99") and hitos.seccion_para_el_modelo(["salud"]) == ""


def test_280_hitos_lee_las_entradas_validas_y_avisa_de_las_invalidas(hitos_en, caplog):
    contenido = json.dumps(
        {
            "version": 1,
            "hitos": [
                {"sentencia": "SU-961 de 1999", "requisitos": ["inmediatez"], "nota": "plazo razonable"},
                {"sentencia": "T-760/08", "derechos": ["Salud"]},
                {"sentencia": "T-100/20", "requisitos": ["no_existe"]},
                {"sentencia": "no es una sentencia", "derechos": ["x"]},
                {"sentencia": "T-101/20"},
                "texto suelto",
            ],
        }
    )
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        hitos = hitos_en(contenido)
        cargados = hitos.cargar()
    assert [h.sentencia for h in cargados] == ["SU-961/99", "T-760/08"]
    assert sum("Se ignora una entrada inválida" in r.getMessage() for r in caplog.records) == 4
    assert hitos.es_hito("SU-961/99") and hitos.es_hito("SU-961 de 1999") and not hitos.es_hito("T-100/20")
    assert [h.sentencia for h in hitos.para_el_caso(["derecho a la salud"])] == ["SU-961/99", "T-760/08"]
    assert [h.sentencia for h in hitos.para_el_caso(["vivienda digna"])] == ["SU-961/99"]
    seccion = hitos.seccion_para_el_modelo(["vivienda digna"])
    assert "SU-961/99 (inmediatez): plazo razonable" in seccion and "T-760/08" not in seccion and "no inventes" in seccion


def test_280_un_archivo_de_hitos_ilegible_no_interrumpe_la_corrida(hitos_en, caplog):
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        hitos = hitos_en("{no es json")
        assert hitos.cargar() == ()
    assert any("No se pudo leer la lista de sentencias hito" in r.getMessage() for r in caplog.records)


def test_280_con_hitos_cargados_el_prompt_los_ofrece(cfg, tmp_path, hitos_en):
    hitos_en(json.dumps({"version": 1, "hitos": [{"sentencia": "T-539A/93", "requisitos": ["subsidiariedad"], "nota": "hito"}]}))
    modelo = Modelo([(T892, R_SUBSIDIARIEDAD, "")])
    correr(cfg, tmp_path, modelo)
    assert "T-539A/93 (subsidiariedad): hito" in modelo.pedidas()[0]["SENTENCIAS HITO"]
    sin = Modelo([(T892, R_SUBSIDIARIEDAD, "")])
    hitos_en(json.dumps({"version": 1, "hitos": []}))
    correr(cfg, tmp_path / "otro", sin)
    assert "SENTENCIAS HITO" not in sin.pedidas()[0]


def test_280_el_tope_de_sentencias_por_verificacion_no_deja_fuera_a_un_hito(cfg, hitos_en):
    nueve = ["T-200/22", "SU-082/95", "T-892/11", "SU-712/13", "T-157/14", "C-252/94", "T-212/21", "C-681/03", "T-539A/93"]
    propuestas = [CitaPropuesta(id=f"c{i}", sentencia=s, regla=R_PETICION, texto_citado="") for i, s in enumerate(nueve, 1)]
    dataset = citas.cargar_dataset(cfg)
    sin_hitos = citas.verificar_citas(propuestas, cfg, dataset)
    assert any("Se propusieron más de 8 sentencias" in m for m in sin_hitos[-1].motivos)
    hitos_en(json.dumps({"version": 1, "hitos": [{"sentencia": "T-539A/93", "requisitos": ["inmediatez"]}]}))
    con_hitos = citas.verificar_citas(propuestas, cfg, dataset)
    assert [c.id for c in con_hitos] == [f"c{i}" for i in range(1, 10)]
    assert not any("Se propusieron más de 8 sentencias" in m for m in con_hitos[-1].motivos)
    assert any("Se propusieron más de 8 sentencias" in m for c in con_hitos[:-1] for m in c.motivos)


def test_280_el_aviso_de_sentencia_antigua_no_marca_a_un_hito(hitos_en):
    from tutela2.models import ConsideracionesLLM

    cons = ConsideracionesLLM.model_validate(
        {"citas": [], "procedibilidad": "x", "bloques": [{"titulo": "t", "texto": "Lo dijo la [[CITA:c1]] y la [[CITA:c2]].", "reparo_ids": ["r1"]}]}
    )
    antiguas = [
        CitaVerificada(id="c1", sentencia_original="SU-961/99", sentencia_norm="SU-961/99", tipo="SU", numero=961, anio=1999, texto_citado="x", estado="ok"),
        CitaVerificada(id="c2", sentencia_original="T-225/93", sentencia_norm="T-225/93", tipo="T", numero=225, anio=1993, texto_citado="x", estado="ok"),
    ]
    avisos = lint.cobertura_citas_consideraciones(cons, antiguas, [], 2026)
    assert any("SU-961 de 1999 y T-225 de 1993 son anteriores a 2011" in m for m in avisos)
    hitos_en(json.dumps({"version": 1, "hitos": [{"sentencia": "SU-961/99", "requisitos": ["inmediatez"]}]}))
    avisos = lint.cobertura_citas_consideraciones(cons, antiguas, [], 2026)
    aviso = next(m for m in avisos if "anterior" in m)
    assert "T-225 de 1993 es anterior a 2011" in aviso and "SU-961" not in aviso


def test_280_el_prompt_y_los_limites_piden_sentencias_posteriores_a_2011_sin_inventar(cfg, tmp_path):
    from tutela2 import prompts, termino

    modelo = Modelo([(SU082, R_PETICION, ""), (T892, R_SUBSIDIARIEDAD, "")])
    correr(cfg, tmp_path, modelo)
    corte = termino.hoy().year - lint.ANIOS_CITA_ACTUAL
    limites = modelo.pedidas()[0]["LIMITES"]
    assert f"Vigencia de las citas: prefiere sentencias de {corte} en adelante" in limites and "sin inventar" in limites
    prompt = prompts.prompt_default("consideraciones")
    assert "posteriores a 2011" in prompt and "ninguna sentencia posterior la modificó" in prompt


def test_280_en_un_reintento_que_ya_ocurre_el_mensaje_trae_la_edad_de_las_citas_y_no_hay_llamada_extra(cfg, tmp_path):
    modelo = Modelo([(SU082, R_PETICION, ""), (T157, R_AJENA, "")], [(SU082, R_PETICION, ""), (T892, R_SUBSIDIARIEDAD, "")])
    correr(cfg, tmp_path, modelo)
    primera, segunda = modelo.pedidas()
    assert "EDAD DE LAS CITAS" not in primera
    edad = segunda["EDAD DE LAS CITAS"]
    from tutela2 import termino

    hoy = termino.hoy().year
    assert f"SU-082/95 (1995, {hoy - 1995} años)" in edad and f"T-157/14 (2014, {hoy - 2014} años)" in edad
    assert f"1 de 2 son anteriores a {hoy - lint.ANIOS_CITA_ACTUAL}" in edad and "sin inventar" in edad
    assert len(modelo.pedidas()) == 2


def test_280_sin_reintento_no_se_arma_la_seccion_de_edad(cfg, tmp_path):
    modelo = Modelo([(SU082, R_PETICION, ""), (T892, R_SUBSIDIARIEDAD, "")])
    correr(cfg, tmp_path, modelo)
    assert "EDAD DE LAS CITAS" not in modelo.pedidas()[0]
