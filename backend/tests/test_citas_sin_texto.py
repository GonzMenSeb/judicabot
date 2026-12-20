"""Consideraciones sin ninguna cita desde #257 (judicabot#269).

El contrato anterior le exigía al modelo recordar de memoria un fragmento literal por cita, y la lista vacía era la salida segura
de un modelo débil. Ahora el modelo nombra la sentencia y la regla que respalda, el texto es opcional, y el código toma el pasaje
literal de la propia sentencia (mayoría) cuando el modelo no lo entrega. Todo es sintético: sentencias, páginas y partes inventadas;
el modelo es un fake con salidas escritas a mano y la relatoría es falsa.

Lo que estas pruebas no pueden decir: si un modelo real nombra sentencias que existan y traten la regla en el primer intento.
"""

from __future__ import annotations

import json
import logging
import urllib.request
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from test_citas import FILAS, SHELL_ANGULAR, TEXTO_BASE, URL_T200, _csv_bytes, _extension, _pagina, _poner_pagina, _red, _red_bloqueada
from test_citas import cfg as cfg_citas  # noqa: F401  (fixture)
from test_graph import DECISION, ingesta_sintetica
from test_reintentos_consideraciones import IDENTS, RATIO, TODAS, RelatoriaFalsa, cfg, correr  # noqa: F401  (fixture cfg)
from tutela2 import citas, expediente, extension, graph, lint, render, vista
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient, esquema_gemini, leer_secciones
from tutela2.extension import Entrega
from tutela2.models import CitaPropuesta, CitaVerificada, ConsideracionesLLM

REGLA = (
    "La autoridad accionada debe resolver de fondo la solicitud del peticionario dentro del término legal, con una respuesta "
    "clara, precisa y congruente."
)
REGLA_AJENA = "El reporte negativo en la central de riesgo caduca y el titular puede exigir la actualización de su dato financiero."
T200, SU082, T892 = "T-200/22", "SU-082/95", "T-892/11"


class ModeloNombrando:
    """FakeClient con las citas de consideraciones escritas a mano, por intento, como ``(sentencia, regla, texto_citado)``."""

    def __init__(self, *guiones: list[tuple[str, str, str]]):
        self.base, self.guiones, self.n = FakeClient(), list(guiones), 0

    @property
    def llamadas(self):
        return self.base.llamadas

    def pedidas(self) -> list[dict[str, str]]:
        return [leer_secciones(u) for n, u in self.llamadas if n == "consideraciones"]

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "consideraciones":
            guion = self.guiones[min(self.n, len(self.guiones) - 1)]
            self.n += 1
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


SIN_TEXTO = [(T200, REGLA, ""), (SU082, REGLA, "")]
LITERALES = [(T200, REGLA, RATIO[T200]), (SU082, REGLA, RATIO[SU082])]


def _correr_hasta_el_fallo(cfg, tmp_path, monkeypatch, modelo, bloqueadas=frozenset()):
    monkeypatch.setattr(urllib.request, "urlopen", RelatoriaFalsa(bloqueadas))
    g = graph.construir(cfg, modelo, InMemorySaver())
    h = {"configurable": {"thread_id": "caso-1"}}
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica()), h, durability="sync")
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    ruta = tmp_path / "salida" / "fallo.docx"
    ruta.parent.mkdir()
    render.render_fallo(v, cfg, ruta)
    return v, ruta


def _texto(ruta: Path) -> str:
    from docx import Document

    return "\n".join(p.text for p in Document(str(ruta)).paragraphs)


# --- el modelo nombra la sentencia y no entrega el texto: el código toma el pasaje literal ---------------------------------------


def test_dos_sentencias_sin_texto_cuentan_con_el_pasaje_literal_de_la_sentencia_en_una_sola_llamada(cfg, tmp_path, monkeypatch, caplog):
    modelo = ModeloNombrando(SIN_TEXTO)
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    assert len(modelo.pedidas()) == 1 and v["errores"] == []
    c1, c2 = (CitaVerificada.model_validate(c) for c in v["citas"])
    assert (c1.estado, c2.estado) == ("ok", "ok")
    assert (c1.texto_citado, c2.texto_citado) == (RATIO[T200], RATIO[SU082])
    assert c1.pasaje_del_sistema and c2.pasaje_del_sistema and c1.cobertura == 1.0 and c1.seccion == "mayoria"
    assert c1.regla == REGLA
    avisos = [m for m in v["alertas"]["consideraciones"] if "requiere confirmación" in m]
    assert len(avisos) == 2 and all(m.startswith("ALERTA: ") and "Pasaje elegido por el sistema" in m for m in avisos)
    assert not [m for m in v["alertas"]["consideraciones"] if m.startswith("BLOQUEA:")]
    (cierre,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("consideraciones: 1 intento;")]
    assert "citas: 2 verificadas (2 con el pasaje elegido por el sistema), 0 rechazadas, 0 para revisar" in cierre


def test_el_pasaje_elegido_pasa_por_el_verificador_de_siempre(cfg, tmp_path, monkeypatch):
    """Lo que el código toma de la sentencia se contrasta con la relatoría igual que lo que escribe el modelo."""
    modelo = ModeloNombrando(SIN_TEXTO)
    v, relatoria = correr(cfg, tmp_path, monkeypatch, modelo)
    for c in map(CitaVerificada.model_validate, v["citas"]):
        verificada = citas.verificar_citas(
            [CitaPropuesta(id=c.id, sentencia=c.sentencia_original, texto_citado=c.texto_citado, reparo_ids=c.reparo_ids)],
            cfg,
            citas.cargar_dataset(cfg),
        )[0]
        assert (verificada.estado, verificada.cobertura, verificada.seccion) == ("ok", 1.0, "mayoria")
    assert len(relatoria.pedidas) == 2


def test_una_regla_que_la_sentencia_no_trata_no_cuenta_y_el_error_se_lo_dice_al_modelo(cfg, tmp_path, monkeypatch, caplog):
    modelo = ModeloNombrando([(T200, REGLA_AJENA, ""), (SU082, REGLA, "")], [(T200, REGLA, ""), (SU082, REGLA, "")])
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    primera, segunda = modelo.pedidas()
    assert "ERRORES" not in primera
    assert "Ningún pasaje de la decisión de la mayoría de la sentencia T-200/22 se acerca lo bastante a la regla" in segunda["ERRORES"]
    assert "se exige el 45%" in segunda["ERRORES"] and "la sentencia puede no tratar esa regla" in segunda["ERRORES"]
    assert len(modelo.pedidas()) == 2 and v["errores"] == []
    assert [CitaVerificada.model_validate(c).estado for c in v["citas"]] == ["ok", "ok"]


def test_si_ninguna_regla_se_parece_a_la_sentencia_no_se_elige_nada_y_se_dice_por_cada_cita(cfg, tmp_path, monkeypatch, caplog):
    modelo = ModeloNombrando([(T200, REGLA_AJENA, ""), (SU082, REGLA_AJENA, "")])
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    c1, c2 = (CitaVerificada.model_validate(c) for c in v["citas"])
    assert (c1.estado, c1.resolucion, c1.texto_citado) == ("rechazada", "sin_relevancia", "")
    assert not c1.pasaje_del_sistema and not c2.pasaje_del_sistema
    assert len(modelo.pedidas()) == 2
    assert any(m.startswith("BLOQUEA:") and "0 citas verificadas" in m for m in v["alertas"]["consideraciones"])
    (cierre,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("consideraciones: 2 intentos;")]
    assert "citas: 0 verificadas, 2 rechazadas (2 sin pasaje pertinente en la sentencia), 0 para revisar" in cierre


def test_un_texto_que_no_esta_en_la_sentencia_sigue_rechazado_y_no_se_reemplaza(cfg, tmp_path, monkeypatch):
    parafraseado = "La autoridad tiene el deber de contestar las peticiones con claridad y sin evasivas, según la Corte."
    modelo = ModeloNombrando([(T200, REGLA, parafraseado), (SU082, REGLA, parafraseado)])
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    for c in map(CitaVerificada.model_validate, v["citas"]):
        assert c.estado == "rechazada" and c.texto_citado == parafraseado and c.resolucion is None


def test_un_texto_literal_que_el_modelo_si_recuerda_se_conserva(cfg, tmp_path, monkeypatch):
    modelo = ModeloNombrando([(T200, REGLA, RATIO[T200]), (SU082, REGLA, "")])
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    c1, c2 = (CitaVerificada.model_validate(c) for c in v["citas"])
    assert (c1.estado, c1.resolucion, c1.texto_citado) == ("ok", None, RATIO[T200])
    assert (c2.estado, c2.resolucion) == ("ok", "sistema")
    assert len(modelo.pedidas()) == 1


def test_dos_citas_de_la_misma_sentencia_no_reciben_el_mismo_pasaje(cfg, tmp_path, monkeypatch):
    modelo = ModeloNombrando([(T200, REGLA, ""), (T200, REGLA, "")])
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    c1, c2 = (CitaVerificada.model_validate(c) for c in v["citas"])
    assert c1.texto_citado == RATIO[T200] and c2.estado != "ok"
    assert c2.texto_citado == ""


def test_sin_regla_la_oracion_que_invoca_la_cita_hace_de_consulta(cfg, tmp_path, monkeypatch):
    class Modelo(ModeloNombrando):
        def estructurado(self, nodo, system, user, schema, cfg):
            salida, meta = super().estructurado(nodo, system, user, schema, cfg)
            if nodo == "consideraciones":
                salida.bloques[0].texto = (
                    "La autoridad accionada debe resolver de fondo la solicitud del peticionario dentro del término legal con una "
                    "respuesta clara, precisa y congruente, según reiteró la Corte en la [[CITA:c1]] y en la [[CITA:c2]]."
                )
            return salida, meta

    modelo = Modelo([(T200, "", ""), (SU082, "", "")])
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    c1, c2 = (CitaVerificada.model_validate(c) for c in v["citas"])
    assert (c1.estado, c2.estado) == ("ok", "ok") and (c1.resolucion, c2.resolucion) == ("sistema", "sistema")
    assert c1.regla.startswith("La autoridad accionada debe resolver de fondo")


# --- sin acceso a la relatoría: sin texto no hay pasaje, y nunca se descarta en silencio ----------------------------------------


def test_con_403_en_todas_las_citas_sin_texto_quedan_para_revisar_con_la_regla_y_sin_repetir_la_llamada(cfg, tmp_path, monkeypatch):
    modelo = ModeloNombrando(SIN_TEXTO)
    v, relatoria = correr(cfg, tmp_path, monkeypatch, modelo, TODAS)
    assert len(modelo.pedidas()) == 1 and v["errores"] == []
    c1, c2 = (CitaVerificada.model_validate(c) for c in v["citas"])
    for c in (c1, c2):
        assert (c.estado, c.relatoria, c.texto_citado, c.resolucion) == ("alerta", "inaccesible", "", None)
        assert f"para la regla «{REGLA}»" in " ".join(c.motivos) and "no se pudo elegir ni comprobar ningún pasaje" in " ".join(c.motivos)
    (alerta,) = [m for m in v["alertas"]["consideraciones"] if "el mínimo no se cumple" in m]
    assert alerta.startswith("ALERTA: ") and "antes de firmar (2 por revisar)" in alerta
    assert len(relatoria.pedidas) == 2


def test_en_el_fallo_la_cita_sin_texto_y_sin_acceso_lleva_su_marcador_con_la_regla_y_no_una_cita_vacia(cfg, tmp_path, monkeypatch):
    v, ruta = _correr_hasta_el_fallo(cfg, tmp_path, monkeypatch, ModeloNombrando(SIN_TEXTO), TODAS)
    texto = _texto(ruta)
    marcas = expediente._faltas_en(ruta)
    sin_verificar = [m for m in marcas if m.startswith("⟦FALTA: cita sin verificar contra la relatoría")]
    assert len(sin_verificar) == 2 and all("no hay fragmento" in m and REGLA[:40] in m for m in sin_verificar)
    assert "“”" not in texto
    assert not any("citas de jurisprudencia" in m for m in marcas)


# --- si aun así faltan citas, el .docx lo dice ---------------------------------------------------------------------------------


def test_un_fallo_sin_ninguna_cita_lleva_el_marcador_de_citas_de_jurisprudencia_y_antes_de_firmar_lo_lista(cfg, tmp_path, monkeypatch):
    v, ruta = _correr_hasta_el_fallo(cfg, tmp_path, monkeypatch, ModeloNombrando([]))
    assert v["citas"] == []
    marcas = expediente._faltas_en(ruta)
    assert (
        "⟦FALTA: citas de jurisprudencia (hay 0 citas verificadas y 0 por verificar; se exigen al menos 2)⟧" in marcas
    )
    assert "citas de jurisprudencia" in _texto(ruta)
    pendientes = expediente._calcular_pendientes(ruta.parent, ["fallo.docx"], [])
    assert any(p.startswith("fallo.docx: ⟦FALTA: citas de jurisprudencia") for p in pendientes)


def test_el_borrador_previo_tambien_lleva_el_marcador(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", RelatoriaFalsa(frozenset()))
    g = graph.construir(cfg, ModeloNombrando([(T200, REGLA, RATIO[T200])]), InMemorySaver())
    h = {"configurable": {"thread_id": "c"}}
    g.invoke(graph.estado_inicial(tmp_path / "c", cfg, ingesta_sintetica()), h, durability="sync")
    ruta = tmp_path / "previo.docx"
    render.render_previo(g.get_state(h).values, cfg, ruta)
    assert any(m.startswith("⟦FALTA: citas de jurisprudencia (hay 1 cita verificada y 0 por verificar; se exigen al menos 2)") for m in expediente._faltas_en(ruta))


@pytest.mark.parametrize("guion", [LITERALES, SIN_TEXTO])
def test_con_el_minimo_cumplido_el_fallo_no_lleva_el_marcador(cfg, tmp_path, monkeypatch, guion):
    _, ruta = _correr_hasta_el_fallo(cfg, tmp_path, monkeypatch, ModeloNombrando(guion))
    assert not any("citas de jurisprudencia" in m for m in expediente._faltas_en(ruta))


def test_sin_verificar_la_relatoria_no_se_exige_el_minimo_ni_se_pone_el_marcador(cfg, tmp_path, monkeypatch):
    sin = cfg.model_copy(update={"verificar_relatoria": False})
    _, ruta = _correr_hasta_el_fallo(sin, tmp_path, monkeypatch, ModeloNombrando([]))
    assert not any("citas de jurisprudencia" in m for m in expediente._faltas_en(ruta))


def test_el_fallo_con_pasaje_elegido_cita_el_texto_de_la_sentencia_y_se_anuncia_para_confirmar(cfg, tmp_path, monkeypatch):
    v, ruta = _correr_hasta_el_fallo(cfg, tmp_path, monkeypatch, ModeloNombrando(SIN_TEXTO))
    assert RATIO[T200] in _texto(ruta) and RATIO[SU082] in _texto(ruta)
    datos = json.loads((ruta.parent / vista.ARCHIVOS["fallo"]).read_text(encoding="utf-8"))
    assert {c["id"]: c["estado"] for c in datos["citas"]} == {"c1": "revisar", "c2": "revisar"}
    lineas = expediente._pendientes_de_citas(v, ruta.parent)
    assert len(lineas) == 2 and all("Cita con pasaje elegido por el sistema" in x and REGLA in x for x in lineas)


def test_una_cita_con_texto_literal_sigue_saliendo_verificada_en_la_vista(cfg, tmp_path, monkeypatch):
    v, ruta = _correr_hasta_el_fallo(cfg, tmp_path, monkeypatch, ModeloNombrando(LITERALES))
    datos = json.loads((ruta.parent / vista.ARCHIVOS["fallo"]).read_text(encoding="utf-8"))
    assert {c["estado"] for c in datos["citas"]} == {"verificada"}
    assert expediente._pendientes_de_citas(v, ruta.parent) == []


# --- #272: los reintentos siguen las mismas reglas -----------------------------------------------------------------------------


def test_el_modelo_que_devuelve_la_lista_vacia_recibe_el_aviso_nuevo_y_no_se_paga_una_tercera_llamada(cfg, tmp_path, monkeypatch):
    modelo = ModeloNombrando([])
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    assert len(modelo.pedidas()) == 2 and v["intentos"]["consideraciones"] == 2
    assert "deje `texto_citado` vacío y escriba la `regla` que respalda" in modelo.pedidas()[1]["ERRORES"]
    assert "No se propuso ninguna cita: agregue 2 citas más" in modelo.pedidas()[1]["ERRORES"]
    alertas = v["alertas"]["consideraciones"]
    assert any(m.startswith("BLOQUEA:") and "0 citas verificadas" in m for m in alertas)
    assert any("mismos errores bloqueantes que el anterior" in m for m in alertas)


@pytest.mark.parametrize("k", range(0, 5))
def test_todas_las_citas_que_el_modelo_devuelve_llegan_al_conteo_sin_descartar_ninguna(cfg, tmp_path, monkeypatch, k):
    """«propuestas: N» es exactamente lo que devolvió el modelo: nada se filtra antes de contar."""
    guion = [(ident, REGLA, "") for ident in IDENTS[:k]]
    modelo = ModeloNombrando(guion)
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    assert [c["id"] for c in v["citas"]] == [f"c{i}" for i in range(1, k + 1)]
    if k < 2:
        (bloqueo,) = [m for m in v["alertas"]["consideraciones"] if m.startswith("BLOQUEA:") and "se exigen" in m]
        assert f"(propuestas: {k};" in bloqueo


def test_los_limites_y_el_prompt_piden_nombrar_la_sentencia_con_su_regla_y_dejan_el_texto_opcional(cfg, tmp_path, monkeypatch):
    from tutela2 import prompts

    modelo = ModeloNombrando(SIN_TEXTO)
    correr(cfg, tmp_path, monkeypatch, modelo)
    limites = modelo.pedidas()[0]["LIMITES"]
    assert "cada una con su `regla` y, solo si recuerdas el fragmento palabra por palabra, su `texto_citado`" in limites
    prompt = prompts.prompt_default("consideraciones")
    assert "`citas` nunca puede quedar vacío" in prompt and "no la propongas" not in prompt
    assert "déjalo vacío: el sistema toma de la sentencia el pasaje literal" in prompt
    assert "Nunca lo parafrasees ni lo completes de memoria" in prompt
    sin = cfg.model_copy(update={"verificar_relatoria": False})
    modelo2 = ModeloNombrando(LITERALES)
    correr(sin, tmp_path / "otro", monkeypatch, modelo2)
    assert "`texto_citado` debe ser un fragmento literal" in modelo2.pedidas()[0]["LIMITES"]


# --- el esquema: válido para los dos proveedores, con las citas primero y lo guardado antes todavía legible ----------------------


def test_el_esquema_de_anthropic_y_el_de_gemini_ponen_las_citas_primero_y_exigen_la_regla():
    from anthropic.lib._parse._transform import to_json_output_format

    anthropic = to_json_output_format(ConsideracionesLLM)["schema"]
    assert list(anthropic["properties"]) == ["citas", "procedibilidad", "bloques"]
    assert anthropic["required"] == ["citas", "procedibilidad", "bloques"]
    assert set(anthropic["$defs"]["CitaPropuesta"]["required"]) == {"id", "sentencia", "texto_citado", "regla"}
    gemini = esquema_gemini(ConsideracionesLLM)
    assert list(gemini["properties"]) == ["citas", "procedibilidad", "bloques"]
    assert set(gemini["properties"]["citas"]["items"]["required"]) == {"id", "sentencia", "texto_citado", "regla"}
    assert "regla" in gemini["properties"]["citas"]["items"]["properties"]


def test_lo_guardado_antes_de_la_regla_y_con_el_orden_anterior_sigue_siendo_legible():
    antes = {
        "procedibilidad": "Texto con la [[CITA:c1]].",
        "bloques": [{"titulo": "B", "reparo_ids": ["R1"], "texto": "Otro con la [[CITA:c1]]."}],
        "citas": [{"id": "c1", "sentencia": "T-200 de 2022", "texto_citado": "texto", "reparo_ids": ["R1"]}],
    }
    cons = ConsideracionesLLM.model_validate_json(json.dumps(antes))
    assert cons.citas[0].regla == "" and lint.marcadores_consideraciones(cons) == []
    assert list(json.loads(cons.model_dump_json())) == ["citas", "procedibilidad", "bloques"]
    viejo = CitaVerificada.model_validate({"id": "c1", "sentencia_original": "T-200/22", "texto_citado": "x", "estado": "ok"})
    assert (viejo.regla, viejo.resolucion, viejo.pasaje_del_sistema) == ("", None, False)


def test_los_marcadores_de_la_prosa_corresponden_a_las_citas_aunque_vengan_primero_en_el_esquema():
    cons = FakeClient()._consideraciones(
        {"REPAROS": json.dumps([{"id": "R1", "sintesis": "s"}]), "LIMITES": "Máximo de bloques temáticos: 3"}
    )
    assert lint.marcadores_consideraciones(cons) == []


# --- lint.faltan_citas y el contexto de la prosa ------------------------------------------------------------------------------


def _cv(id_: str, estado: str, texto: str = "", relatoria: str | None = None) -> CitaVerificada:
    return CitaVerificada(id=id_, sentencia_original=f"T-{id_[1:]}/22", texto_citado=texto, estado=estado, relatoria=relatoria)


@pytest.mark.parametrize(
    "lista,minimo,faltan",
    [
        ([], 2, 2),
        ([_cv("c1", "ok", "uno dos tres")], 2, 1),
        ([_cv("c1", "ok", "uno dos tres"), _cv("c2", "ok", "cuatro cinco seis")], 2, 0),
        ([_cv("c1", "ok", "uno dos tres"), _cv("c2", "ok", "uno dos tres cuatro")], 2, 1),
        ([_cv("c1", "ok", "uno"), _cv("c2", "alerta", "dos", "inaccesible")], 2, 0),
        ([_cv("c1", "alerta", "uno", "no_publicada"), _cv("c2", "rechazada")], 2, 2),
        ([], 0, 0),
    ],
)
def test_faltan_citas_cuenta_las_verificadas_distintas_y_las_que_solo_no_tuvieron_acceso(lista, minimo, faltan):
    assert lint.faltan_citas(lista, minimo) == faltan


def test_el_contexto_de_cada_cita_es_la_oracion_que_la_invoca_con_el_marcador_leido_como_la_sentencia_citada():
    cons = ConsideracionesLLM.model_validate(
        {
            "citas": [],
            "procedibilidad": "La tutela exige inmediatez. En la [[CITA:c1]], la Corte reiteró el plazo razonable.",
            "bloques": [{"titulo": "T", "texto": "Otra regla. Según la [[CITA:c2]] y la [[CITA:c1]], el término es razonable."}],
        }
    )
    assert lint.contexto_de_citas(cons) == {
        "c1": "En la sentencia citada, la Corte reiteró el plazo razonable. Según la sentencia citada y la sentencia citada, el término es razonable.",
        "c2": "Según la sentencia citada y la sentencia citada, el término es razonable.",
    }


# --- el recuperador de pasajes ------------------------------------------------------------------------------------------------

PARRAFO_INMEDIATEZ = (
    "El principio de inmediatez exige que la acción de tutela se interponga dentro de un plazo razonable y oportuno, contado desde el "
    "hecho que originó la vulneración. La razonabilidad del plazo la determina el juez en cada caso, según las circunstancias."
)
PARRAFO_PERJUICIO = (
    "El perjuicio irremediable debe ser inminente, grave y urgente, de modo que solo las medidas impostergables lo evitan. "
    "Quien lo alega debe demostrar la inminencia del daño con fundamentos empíricos verificables."
)
PARRAFO_RELLENO = "Corresponde entonces a la Sala decidir. " * 8
TEXTO = "\n".join([PARRAFO_RELLENO, PARRAFO_INMEDIATEZ, PARRAFO_RELLENO, PARRAFO_PERJUICIO])


def test_el_recuperador_ordena_por_cercania_con_la_regla_y_devuelve_pasajes_literales_de_la_sentencia():
    (primero, *_) = citas.pasajes_candidatos(TEXTO, "La tutela debe interponerse en un plazo razonable desde el hecho que vulnera el derecho.", 25)
    assert primero.texto in " ".join(TEXTO.split()) and primero.relevancia >= citas.UMBRAL_RELEVANCIA
    assert "inmediatez" in primero.texto or "plazo razonable" in primero.texto
    (otro, *_) = citas.pasajes_candidatos(TEXTO, "El daño debe ser inminente y grave para que haya perjuicio irremediable.", 25)
    assert "perjuicio irremediable" in otro.texto


def test_el_recuperador_da_poca_relevancia_a_una_regla_de_otro_tema():
    candidatos = citas.pasajes_candidatos(TEXTO, "El reporte negativo en la central de riesgo debe caducar y actualizarse.", 25)
    assert not candidatos or candidatos[0].relevancia < citas.UMBRAL_RELEVANCIA


def test_el_recuperador_respeta_el_minimo_de_palabras_y_los_pasajes_excluidos():
    regla = "plazo razonable inmediatez vulneración tutela"
    todos = citas.pasajes_candidatos(TEXTO, regla, 25)
    assert all(citas.contar_palabras(c.texto) >= 25 for c in todos)
    assert citas.pasajes_candidatos(TEXTO, regla, 500) == []
    sin_el_primero = citas.pasajes_candidatos(TEXTO, regla, 25, excluidos=[todos[0].texto])
    assert todos[0].texto not in [c.texto for c in sin_el_primero]


def test_las_raices_unen_las_formas_de_una_misma_palabra_y_dejan_fuera_las_vacias():
    assert citas._terminos("la razonabilidad del plazo razonable") == frozenset({"razona", "plazo"})
    assert citas._terminos("el de la y 2022") == frozenset()


# --- tope de sentencias por verificación -------------------------------------------------------------------------------------


def test_no_se_consultan_mas_de_ocho_sentencias_distintas_por_verificacion(tmp_path, monkeypatch):
    cfg = Config(llm=LLMConfig(proveedor="fake"), cache_dir=str(tmp_path / "cache"))
    cfg.cache_path().mkdir(parents=True, exist_ok=True)
    (cfg.cache_path() / "cc_sentencias.csv").write_bytes(_csv_bytes())
    propuestas = []
    (cfg.cache_path() / "relatoria").mkdir()
    for k, (clave, _, _) in enumerate(FILAS, 1):
        tipo, numero, sufijo, anio = citas.identificar_sentencia(clave)
        nombre = Path(citas.url_relatoria(tipo, numero, anio, sufijo)).name
        (cfg.cache_path() / "relatoria" / nombre).write_bytes(_pagina(nombre.removesuffix(".htm")))
        propuestas.append(CitaPropuesta(id=f"c{k}", sentencia=clave, texto_citado=TEXTO_BASE, reparo_ids=["R1"]))
    pedidas: list[str] = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: pedidas.append(req.full_url))
    verificadas = citas.verificar_citas(propuestas, cfg, citas.cargar_dataset(cfg))
    assert [cv.estado for cv in verificadas] == ["ok"] * 8 + ["rechazada"] * 2
    assert "Se propusieron más de 8 sentencias distintas" in verificadas[8].motivos[0]
    assert pedidas == []


# --- el pasaje se busca por el mismo camino que la verificación: caché, servidor y extensión ----------------------------------------

REGLA_SUBSIDIARIEDAD = "La subsidiariedad exige agotar los mecanismos ordinarios de defensa salvo que no sean idóneos ni eficaces o haya un perjuicio irremediable."


def _sin_texto(sentencia: str = "T-200 de 2022") -> CitaPropuesta:
    return CitaPropuesta(id="c1", sentencia=sentencia, regla=REGLA_SUBSIDIARIEDAD, texto_citado="", reparo_ids=["R1"])


def test_el_pasaje_se_toma_de_la_cache_sin_tocar_la_red_ni_la_extension(cfg_citas, monkeypatch):
    _poner_pagina(cfg_citas, "T-200-22.htm", _pagina("T-200-22"))
    pedidas = _red(monkeypatch, error=OSError("sin red"))
    llamadas = _extension(monkeypatch, extension.NO_CONECTADA)
    (cv,) = citas.verificar_citas([_sin_texto()], cfg_citas, citas.cargar_dataset(cfg_citas))
    assert (cv.estado, cv.resolucion, cv.seccion) == ("ok", "sistema", "mayoria")
    assert "subsidiariedad de la acción de tutela exige que el afectado agote" in cv.texto_citado
    assert pedidas == [] and llamadas == []


def test_si_el_servidor_no_puede_el_pasaje_sale_de_la_pagina_que_trae_la_extension(cfg_citas, monkeypatch):
    _red_bloqueada(monkeypatch)
    llamadas = _extension(monkeypatch, Entrega("ok", _pagina("T-200-22")))
    (cv,) = citas.verificar_citas([_sin_texto()], cfg_citas, citas.cargar_dataset(cfg_citas))
    assert (cv.estado, cv.resolucion) == ("ok", "sistema") and llamadas == [URL_T200]
    assert (cfg_citas.cache_path() / "relatoria" / "T-200-22.htm").is_file()


def test_si_ni_el_servidor_ni_la_extension_traen_la_pagina_la_cita_queda_para_revisar_con_su_regla(cfg_citas, monkeypatch):
    _red_bloqueada(monkeypatch)
    _extension(monkeypatch, extension.NO_CONECTADA)
    (cv,) = citas.verificar_citas([_sin_texto()], cfg_citas, citas.cargar_dataset(cfg_citas))
    assert (cv.estado, cv.relatoria, cv.texto_citado, cv.resolucion) == ("alerta", "inaccesible", "", None)
    assert REGLA_SUBSIDIARIEDAD in " ".join(cv.motivos) and cv.url == URL_T200
    assert [c.id for c in lint.citas_sin_acceso([cv])] == ["c1"]


def test_una_sentencia_que_no_esta_en_el_dataset_sigue_rechazada_aunque_se_proponga_sin_texto(cfg_citas, monkeypatch):
    pedidas = _red(monkeypatch, error=OSError("sin red"))
    (cv,) = citas.verificar_citas([_sin_texto("T-999 de 2022")], cfg_citas, citas.cargar_dataset(cfg_citas))
    assert cv.estado == "rechazada" and not cv.en_dataset and cv.texto_citado == "" and "no figura en el dataset" in cv.motivos[0]
    assert pedidas == []


def test_sin_texto_y_con_la_sentencia_aun_no_publicada_el_motivo_dice_la_causa_verdadera(cfg_citas):
    _poner_pagina(cfg_citas, "T-200-22.htm", SHELL_ANGULAR)
    (cv,) = citas.verificar_citas([_sin_texto()], cfg_citas, citas.cargar_dataset(cfg_citas))
    motivos = " ".join(cv.motivos)
    assert (cv.estado, cv.relatoria, cv.texto_citado) == ("alerta", "no_publicada", "")
    assert "aún no publica el texto de la sentencia" in motivos and "no respondió desde el servidor" not in motivos


def test_un_pasaje_mas_largo_con_mayor_relevancia_no_se_pierde_por_el_orden_de_los_candidatos():
    corto = "Plazo razonable inmediatez vulneración tutela. " + "Relleno sin relación alguna con el asunto. " * 4
    largo = (
        "El plazo razonable que exige la inmediatez se cuenta desde la vulneración, y la tutela debe interponerse dentro de él, de modo "
        "que el juez verifique la oportunidad de la solicitud de amparo en cada caso concreto sin fijar un término único. "
    ) * 1
    candidatos = citas.pasajes_candidatos("\n".join([corto, largo]), "plazo razonable inmediatez vulneración tutela interponerse", 25)
    assert [c.relevancia for c in candidatos] == sorted((c.relevancia for c in candidatos), reverse=True)
