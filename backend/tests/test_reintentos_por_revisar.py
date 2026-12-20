"""Las consideraciones no repiten la llamada pagada si los pasajes «para revisar» bastan para cubrir el mínimo (judicabot#295).

Todo es sintético: sentencias, páginas de la relatoría y partes inventadas; el modelo es un fake con salidas escritas a mano y la
relatoría se instala en la caché (sin red). Reproduce la estructura de la corrida real de la beta: el intento 1 deja una cita verificada,
cinco pasajes «para revisar» (el sistema los eligió en la sentencia y quedaron bajo la barra del 75 %) y dos rechazadas, y el mínimo es 2.

Lo que estas pruebas no pueden decir: cuántos pasajes «para revisar» deja un modelo real con una relatoría real, ni si el juez los
confirma al leerlos. Eso solo lo muestra una corrida real.
"""

from __future__ import annotations

import logging
import re

import pytest
from test_confirmacion_citas import (  # noqa: F401  (fixtures)
    alertas_del_caso,
    caso,
    citas_del_caso,
    esperando,
    fallo_docx,
    marcas,
    sha,
)
from test_graph import DECISION, ingesta_sintetica
from test_integridad_citas import (  # noqa: F401  (fixtures)
    DOCTRINA,
    R_AJENA,
    R_PETICION,
    R_PRUEBA,
    R_SUBSIDIARIEDAD,
    SU082,
    SU712,
    T157,
    T200,
    T892,
    Modelo,
    alertas,
    cfg,
    correr,
    por_id,
    sin_red,
)

from tutela2 import api, confirmacion_citas, eventos, expediente, graph, ingest, lint, render
from tutela2.config import Config
from tutela2.models import CitaVerificada


def media(ident: str, parrafo: int) -> str:
    """Una regla con las primeras palabras de un párrafo de la sentencia y dos términos ajenos: el pasaje que el sistema elige se acerca a ella
    entre el 45 % y el 75 %, es decir, queda «para revisar»."""
    return " ".join(DOCTRINA[ident][parrafo].split()[:10]) + " pensiones arancel"


VERIFICADA = (T892, R_SUBSIDIARIEDAD, "")
OTRA_VERIFICADA = (SU082, R_PETICION, "")
TERCERA_VERIFICADA = (SU712, R_PRUEBA, "")
REVISAR = [
    (T200, media(T200, 0), ""),
    (T200, media(T200, 1), ""),
    (T200, media(T200, 2), ""),
    (SU082, media(SU082, 0), ""),
    (SU712, media(SU712, 0), ""),
]
RECHAZADAS = [(T157, R_AJENA, ""), (T157, R_AJENA, "")]
ESCENARIO = [VERIFICADA, *REVISAR, *RECHAZADAS]
CIERRE = re.compile(r"consideraciones: \d+ intentos?; citas: ")
RAZON = "los pasajes «para revisar» cubren el mínimo si el juez los confirma"


def estados(v: dict) -> dict[str, tuple[str, str | None]]:
    return {k: (c.estado, c.resolucion) for k, c in por_id(v).items()}


def minimo(v: dict) -> str:
    (msg,) = [m for m in alertas(v, "BLOQUEA:") if "se exigen al menos" in m]
    return msg


# --- el escenario sintético es el de la corrida real ------------------------------------------------------------------------------------


def test_el_escenario_sintetico_deja_una_verificada_cinco_para_revisar_y_dos_rechazadas(cfg, tmp_path):
    v = correr(cfg, tmp_path, Modelo(ESCENARIO))
    esperado = {"c1": ("ok", "sistema"), **{f"c{k}": ("alerta", "sistema_a_revisar") for k in range(2, 7)}}
    esperado |= {"c7": ("rechazada", "sin_relevancia"), "c8": ("rechazada", "sin_relevancia")}
    assert estados(v) == esperado
    for k in range(2, 7):
        cercania = int(re.search(r"cercanía léxica del (\d+)%", por_id(v)[f"c{k}"].motivos[0]).group(1))
        assert 45 <= cercania < 75


# --- #295: no se repite la llamada ----------------------------------------------------------------------------------------------------


def test_295_una_verificada_y_cinco_para_revisar_no_repiten_la_llamada_pagada(cfg, tmp_path, caplog):
    modelo = Modelo(ESCENARIO)
    token = graph.abrir_conteo_de_llamadas()
    try:
        with caplog.at_level(logging.INFO, logger="tutela2"):
            v = correr(cfg, tmp_path, modelo)
        llamadas = graph.llamadas_de_la_corrida()
    finally:
        graph.cerrar_conteo_de_llamadas(token)
    assert len(modelo.pedidas()) == 1 and v["intentos"]["consideraciones"] == 1 and llamadas["consideraciones"] == 1
    assert v["sin_reintento"] == {"consideraciones": graph.BASTAN_LAS_POR_REVISAR} and graph.BASTAN_LAS_POR_REVISAR == RAZON
    assert any(m.startswith("BLOQUEA:") for m in v["errores"]) and graph.reglas_sin_cumplir(v["alertas"])["consideraciones"]
    assert not graph._hay_reintento(v, cfg, "consideraciones")
    assert not any(r.getMessage().endswith("; se repite la llamada") for r in caplog.records)


def test_295_el_bloqueo_se_conserva_y_dice_cuantas_confirmaciones_faltan(cfg, tmp_path):
    v = correr(cfg, tmp_path, Modelo(ESCENARIO))
    msg = minimo(v)
    assert msg.startswith(
        "BLOQUEA: Las consideraciones tienen 1 cita verificada; se exigen al menos 2 (propuestas: 8; rechazadas: 2; para revisar: 5, que no cuentan). "
        "Falta 1 confirmación del juez: hay 5 pasajes «para revisar» que el sistema eligió en la sentencia y que el juez puede confirmar con un clic "
        "en la cita (c2, c3, c4, c5, c6)"
    )
    assert "No se repite la redacción" in msg
    assert "Cita c2 (T-200/22, para revisar)" in msg and "Sustituya" not in msg and "agregue" not in msg
    rechazadas = [m for m in alertas(v, "BLOQUEA:") if "fue rechazada" in m]
    assert len(rechazadas) == 2 and all("su detalle está en la lista de citas que no cuentan" in m for m in rechazadas)
    (cierre,) = [m for m in alertas(v, "ALERTA:") if m.startswith("ALERTA: El intento 1 de las consideraciones")]
    assert "quedó por debajo del mínimo de citas verificadas" in cierre and RAZON in cierre and "no se repitió la llamada al modelo" in cierre
    assert "Mientras el juez no confirme esos pasajes, quedan el bloqueo y la marca de falta en el documento." in cierre
    assert not any(ch in m for m in v["alertas"]["consideraciones"] for ch in "⟦⟧")


def test_295_la_linea_de_cierre_conserva_su_formato_y_agrega_el_motivo(cfg, tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="tutela2"):
        correr(cfg, tmp_path, Modelo(ESCENARIO))
    lineas = [r for r in caplog.records if CIERRE.match(r.getMessage())]
    assert len(lineas) == 1 and lineas[0].levelno == logging.WARNING
    assert re.fullmatch(
        r"consideraciones: 1 intento; citas: 1 verificada \(1 con el pasaje elegido por el sistema\), "
        r"2 rechazadas \(2 sin pasaje pertinente en la sentencia\), "
        r"5 para revisar \(5 pasajes del sistema bajo el 75% de cercanía\); "
        r"cierre: 3 errores bloqueantes; los pasajes «para revisar» cubren el mínimo si el juez los confirma: "
        r"falta 1 confirmación del juez \(no se repitió la llamada\)",
        lineas[0].getMessage(),
    ), lineas[0].getMessage()
    assert not any(ident in lineas[0].getMessage() for ident in ("T-200", "SU-082", "T-892", "SU-712", "T-157"))
    avisos = [r.getMessage() for r in caplog.records if r.getMessage().startswith("consideraciones: 3 errores bloqueantes")]
    assert avisos == [f"consideraciones: 3 errores bloqueantes; no se repite la llamada: {RAZON}"]


def test_295_el_evento_del_proceso_dice_que_queda_para_la_confirmacion_del_juez(cfg, tmp_path):
    buffer = eventos.Buffer()
    token = eventos.activar(buffer)
    try:
        correr(cfg, tmp_path, Modelo(ESCENARIO))
    finally:
        eventos.desactivar(token)
    textos = [e["texto"] for e in buffer.leer(0)[0] if "no se repite la llamada" in e["texto"]]
    assert textos == [f"3 errores bloqueantes; {RAZON}: no se repite la llamada y queda para su confirmación."]


def test_295_el_documento_conserva_la_marca_de_falta_y_los_conteos_coinciden(cfg, tmp_path):
    from docx import Document

    v = correr(cfg, tmp_path, Modelo(ESCENARIO), decidir=True)
    salida = tmp_path / "salida"
    salida.mkdir()
    ruta = salida / "fallo.docx"
    render.render_fallo(v, cfg, ruta)
    marca = "⟦FALTA: citas de jurisprudencia (hay 1 cita verificada y 0 por verificar y 5 con pasaje por confirmar; se exigen al menos 2)⟧"
    assert marca in expediente._faltas_en(ruta)
    assert lint.faltan_citas(por_id(v).values(), 2) == 1 and "Falta 1 confirmación del juez" in minimo(v)
    pendientes = expediente._calcular_pendientes(salida, ["fallo.docx"], expediente._pendientes_de_citas(v, salida))
    assert f"fallo.docx: {marca}" in pendientes
    informe = salida / "informe.docx"
    render.render_informe(v, cfg, informe, pendientes=pendientes)
    d = Document(str(informe))
    texto = "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
    assert "8 citas: 1 ok, 5 con alerta, 2 rechazadas." in texto and marca in texto


# --- cuando las confirmables no bastan, los reintentos siguen como hasta ahora ------------------------------------------------------


@pytest.mark.parametrize(
    "nombre, primero",
    [
        ("0 verificadas, 1 para revisar, 1 rechazada", [REVISAR[4], RECHAZADAS[0]]),
        ("1 verificada, 1 rechazada, ninguna para revisar", [VERIFICADA, RECHAZADAS[0]]),
        ("1 verificada y una sola propuesta", [VERIFICADA]),
        ("1 verificada y 2 rechazadas", [VERIFICADA, *RECHAZADAS]),
    ],
)
def test_295_si_las_confirmables_no_bastan_se_repite_la_llamada_como_siempre(cfg, tmp_path, nombre, primero):
    modelo = Modelo(primero, [VERIFICADA, OTRA_VERIFICADA])
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2 and v["intentos"]["consideraciones"] == 2, nombre
    assert v["errores"] == [] and v["sin_reintento"] == {} and graph.reglas_sin_cumplir(v["alertas"]) == {}
    assert "se exigen al menos 2" in modelo.pedidas()[1]["ERRORES"] and "confirmación del juez" not in modelo.pedidas()[1]["ERRORES"]


def test_295_si_las_confirmables_no_bastan_y_el_modelo_repite_lo_mismo_corta_como_en_272(cfg, tmp_path):
    modelo = Modelo([REVISAR[4], RECHAZADAS[0]])
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2
    assert v["sin_reintento"] == {"consideraciones": graph.IGUALES_AL_ANTERIOR}
    assert "se exigen al menos 2" in minimo(v) and "confirmación del juez" not in minimo(v)


def test_295_las_rechazadas_sin_pasaje_pertinente_no_se_cuentan_como_confirmables(cfg, tmp_path):
    modelo = Modelo([VERIFICADA, *RECHAZADAS])
    v = correr(cfg, tmp_path, modelo)
    assert {c.resolucion for c in por_id(v).values()} == {"sistema", "sin_relevancia"}
    assert len(modelo.pedidas()) == 2 and v["sin_reintento"] == {"consideraciones": graph.IGUALES_AL_ANTERIOR}


def test_295_con_otro_bloqueo_que_un_modelo_si_puede_arreglar_la_llamada_se_repite_aunque_las_confirmables_bastan(cfg, tmp_path):
    class ModeloQueDejaUnaSentenciaFueraDeUnMarcador(Modelo):
        def estructurado(self, nodo, system, user, schema, cfg):
            salida, meta = super().estructurado(nodo, system, user, schema, cfg)
            if nodo == "consideraciones" and self.n == 1:
                salida.bloques[1].texto += " La Corte lo precisó en la sentencia T-892 de 2011, sin marcador."
            return salida, meta

    modelo = ModeloQueDejaUnaSentenciaFueraDeUnMarcador(ESCENARIO, ESCENARIO)
    v = correr(cfg, tmp_path, modelo)
    assert len(modelo.pedidas()) == 2
    assert "se menciona fuera de un marcador" in modelo.pedidas()[1]["ERRORES"]
    assert v["sin_reintento"] == {"consideraciones": graph.BASTAN_LAS_POR_REVISAR} and v["intentos"]["consideraciones"] == 2


def test_295_con_un_minimo_mayor_las_confirmables_deben_bastar_para_ese_minimo(cfg, tmp_path):
    cfg3 = cfg.model_copy(update={"min_citas_ok": 3})
    una_revisar = Modelo([VERIFICADA, REVISAR[0], RECHAZADAS[0]], [VERIFICADA, OTRA_VERIFICADA, TERCERA_VERIFICADA])
    v = correr(cfg3, tmp_path / "a", una_revisar)
    assert len(una_revisar.pedidas()) == 2 and v["errores"] == [] and v["sin_reintento"] == {}
    suficientes = Modelo([VERIFICADA, REVISAR[0], REVISAR[1], RECHAZADAS[0]])
    v = correr(cfg3, tmp_path / "b", suficientes)
    assert len(suficientes.pedidas()) == 1 and v["sin_reintento"] == {"consideraciones": graph.BASTAN_LAS_POR_REVISAR}
    assert "Faltan 2 confirmaciones del juez: hay 2 pasajes «para revisar»" in minimo(v)


def test_295_sin_verificar_relatoria_no_hay_minimo_ni_motivo_nuevo(cfg, tmp_path):
    modelo = Modelo(ESCENARIO)
    v = correr(cfg.model_copy(update={"verificar_relatoria": False}), tmp_path, modelo)
    assert len(modelo.pedidas()) == 1 and v["sin_reintento"] == {}
    assert not any("confirmación del juez" in m for m in v["alertas"]["consideraciones"])


# --- la regla de qué es confirmable y cuándo bastan -----------------------------------------------------------------------------------


def _cita(id_: str, estado: str = "alerta", resolucion: str | None = "sistema_a_revisar", texto: str | None = None, **extra) -> CitaVerificada:
    return CitaVerificada(
        id=id_, sentencia_original="T-200 de 2022", sentencia_norm="T-200/22", tipo="T", numero=200, anio=2022, estado=estado,
        resolucion=resolucion, texto_citado=texto if texto is not None else f"fragmento literal y propio de la cita número {id_}", **extra,
    )


OK = _cita("ok1", "ok", "sistema")
OK2 = _cita("ok2", "ok", "sistema", texto="otra cita verificada, distinta y de otro pasaje de la misma sentencia")


def REV(i: int) -> CitaVerificada:
    return _cita(f"r{i}")


NO_CONFIRMABLES = {
    "rechazada sin pasaje pertinente": _cita("x", "rechazada", "sin_relevancia"),
    "sin acceso a la relatoría": _cita("x", "alerta", None, relatoria="inaccesible"),
    "relatoría que aún no publica la sentencia": _cita("x", "alerta", None, relatoria="no_publicada"),
    "mayoría que no se pudo delimitar para elegir": _cita("x", "alerta", "sin_mayoria"),
    "pasaje del modelo que no se pudo ubicar en la mayoría": _cita("x", "alerta", None, seccion="desconocida", pagina_ok=True),
    "rechazada por un salvamento": _cita("x", "rechazada", None, seccion="salvamento"),
}


@pytest.mark.parametrize("nombre", NO_CONFIRMABLES)
def test_295_lo_que_no_tiene_pasaje_elegido_no_se_cuenta_como_confirmable(nombre):
    cita = NO_CONFIRMABLES[nombre]
    assert lint.por_confirmar([cita]) == []
    assert not lint.bastan_las_confirmaciones([OK, cita], 2)
    assert not lint.bastan_las_confirmaciones([cita, REV(1)], 3)
    assert all("confirmación del juez" not in m for m in lint.minimo_citas_ok([OK, cita], 2, 25))


@pytest.mark.parametrize(
    "citas_, minimo_, esperado",
    [
        ([OK, REV(1)], 2, True),
        ([REV(1), REV(2)], 2, True),
        ([OK], 2, False),
        ([OK, OK2], 2, False),
        ([REV(1)], 2, False),
        ([OK, REV(1)], 3, False),
        ([OK, REV(1), REV(2)], 3, True),
        ([OK, REV(1)], 0, False),
        ([], 2, False),
    ],
    ids=["ok+revisar", "dos_revisar", "solo_ok", "ya_cubierto", "solo_una_revisar", "minimo_3_con_una", "minimo_3_con_dos", "minimo_0", "vacio"],
)
def test_295_bastan_cuando_las_verificadas_mas_las_confirmables_alcanzan_el_minimo(citas_, minimo_, esperado):
    assert lint.bastan_las_confirmaciones(citas_, minimo_) is esperado


def test_295_las_confirmables_se_cuentan_distintas_como_las_verificadas():
    larga = OK.model_copy(update={"texto_citado": "fragmento literal y propio de la cita número ok1 y algo más que lo contiene"})
    contenida = _cita("r1", texto="fragmento literal y propio de la cita número ok1")
    assert not lint.bastan_las_confirmaciones([larga, contenida], 2)
    iguales = [_cita("r1", texto="el mismo pasaje exacto de la sentencia citada dos veces"), _cita("r2", texto="el mismo pasaje exacto de la sentencia citada dos veces")]
    assert not lint.bastan_las_confirmaciones(iguales, 2)
    assert lint.bastan_las_confirmaciones([OK, *iguales], 2)


def test_295_el_conteo_de_faltantes_es_el_de_la_confirmacion_del_juez():
    citas_ = [OK, REV(1), REV(2), REV(3)]
    assert lint.frase_de_confirmaciones(citas_, 2) == "falta 1 confirmación del juez"
    assert lint.frase_de_confirmaciones(citas_, 4) == "faltan 3 confirmaciones del juez"
    (msg,) = lint.minimo_citas_ok(citas_, 4, 25)
    assert "se exigen al menos 4 (propuestas: 4;" in msg and "Faltan 3 confirmaciones del juez: hay 3 pasajes" in msg and "(r1, r2, r3)" in msg
    assert 4 - lint.recuento_de_citas(citas_)[0] == 3


def test_295_con_las_verificadas_a_secas_el_mensaje_del_minimo_no_cambia():
    (msg,) = lint.minimo_citas_ok([OK], 2, 25)
    assert msg.startswith("BLOQUEA: Las consideraciones tienen 1 cita verificada; se exigen al menos 2 (propuestas: 1;")
    assert "Se propuso solo 1: agregue 1 cita más" in msg and "confirmación" not in msg
    assert lint.minimo_citas_ok([OK, OK2], 2, 25) == []


# --- con #288: el juez confirma y todo se recalcula sin llamar al modelo -------------------------------------------------------------


def test_295_y_288_confirmar_un_pasaje_cubre_el_minimo_sin_llamar_al_modelo_y_limpia_el_aviso(caso, monkeypatch):
    modelo = esperando(caso, monkeypatch, ESCENARIO)
    llamadas = modelo.total
    assert len(modelo.pedidas()) == 1
    antes = alertas_del_caso(caso)
    assert any(m.startswith("BLOQUEA:") and "Falta 1 confirmación del juez" in m for m in antes)
    assert any(m.startswith("ALERTA: El intento 1 de las consideraciones") for m in antes)
    assert any("citas de jurisprudencia (hay 1 cita verificada y 0 por verificar y 5 con pasaje por confirmar" in m for m in marcas(caso))

    r = api.confirmar_cita(caso, "c2", sha(caso, "c2"), True)

    assert r == {"id": "c2", "confirmada": True, "verificadas": 2, "faltan": 0}
    assert modelo.total == llamadas
    despues = alertas_del_caso(caso)
    assert not [m for m in despues if m.startswith("BLOQUEA:")] and not [m for m in despues if m.startswith("ALERTA: El intento")]
    assert [m for m in despues if m.startswith("ALERTA: La cita c7") and "el mínimo de citas verificadas ya se cumple" in m]
    assert graph.reglas_sin_cumplir({"consideraciones": despues}) == {}
    assert not [m for m in marcas(caso) if "citas de jurisprudencia" in m]
    assert api.estado(caso)["estado"] == "esperando_decision"
    assert [c.resolucion for c in citas_del_caso(caso).values()].count("sistema_a_revisar") == 4


def test_295_y_288_quitar_la_confirmacion_devuelve_el_bloqueo_y_el_conteo_sin_otra_llamada(caso, monkeypatch):
    modelo = esperando(caso, monkeypatch, ESCENARIO)
    api.confirmar_cita(caso, "c2", sha(caso, "c2"), True)
    llamadas = modelo.total

    r = api.confirmar_cita(caso, "c2", None, False)

    assert r == {"id": "c2", "confirmada": False, "verificadas": 1, "faltan": 1}
    assert [m for m in alertas_del_caso(caso) if m.startswith("BLOQUEA:") and "Falta 1 confirmación del juez" in m]
    assert any("5 con pasaje por confirmar" in m for m in marcas(caso))
    assert modelo.total == llamadas and len(modelo.pedidas()) == 1
    with api._grafo(caso, api.cfgmod.cargar(caso)) as (g, hilo):
        assert g.get_state(hilo).values["sin_reintento"] == {"consideraciones": graph.BASTAN_LAS_POR_REVISAR}


@pytest.fixture
def caso_con_minimo_3(tmp_path, monkeypatch, cfg):  # noqa: F811
    carpeta = tmp_path / "caso-minimo-3"
    (carpeta / "insumos").mkdir(parents=True)
    cfg3 = cfg.model_copy(update={"min_citas_ok": 3})
    (carpeta / "config.json").write_text(Config.model_validate(cfg3.model_dump()).model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    return carpeta


def test_295_y_288_el_faltante_baja_con_cada_confirmacion_y_el_aviso_se_va_con_la_ultima(caso_con_minimo_3, monkeypatch):
    caso = caso_con_minimo_3
    modelo = esperando(caso, monkeypatch, ESCENARIO)
    llamadas = modelo.total
    assert len(modelo.pedidas()) == 1 and "se exigen al menos 3" in " ".join(alertas_del_caso(caso)) and "Faltan 2 confirmaciones del juez" in " ".join(alertas_del_caso(caso))

    r = api.confirmar_cita(caso, "c2", sha(caso, "c2"), True)
    assert r == {"id": "c2", "confirmada": True, "verificadas": 2, "faltan": 1}
    parciales = alertas_del_caso(caso)
    (bloqueo,) = [m for m in parciales if m.startswith("BLOQUEA:") and "se exigen al menos 3" in m]
    assert "Falta 1 confirmación del juez" in bloqueo and "Faltan 2" not in bloqueo and "(c3, c4, c5, c6)" in bloqueo
    assert [m for m in parciales if m.startswith("ALERTA: El intento 1 de las consideraciones")]

    r = api.confirmar_cita(caso, "c3", sha(caso, "c3"), True)
    assert r == {"id": "c3", "confirmada": True, "verificadas": 3, "faltan": 0}
    finales = alertas_del_caso(caso)
    assert not [m for m in finales if m.startswith("BLOQUEA:") or m.startswith("ALERTA: El intento")]
    assert modelo.total == llamadas and len(modelo.pedidas()) == 1


def test_295_y_288_con_el_fallo_hecho_los_conteos_del_informe_y_antes_de_firmar_siguen_a_las_confirmaciones(caso, monkeypatch):
    from docx import Document

    modelo = esperando(caso, monkeypatch, ESCENARIO)
    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    llamadas = modelo.total
    carpeta = fallo_docx(caso).parent

    def informe() -> str:
        d = Document(str(next((caso / "salidas").rglob("informe_verificacion.docx"))))
        return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r_ in t.rows for c in r_.cells])

    def antes_de_firmar() -> list[str]:
        return expediente._pendientes_de_citas({"citas": [c.model_dump(mode="json") for c in citas_del_caso(caso).values()]}, carpeta)

    assert "8 citas: 1 ok, 5 con alerta, 2 rechazadas." in informe() and len(antes_de_firmar()) == 6
    assert any("5 con pasaje por confirmar; se exigen al menos 2" in m for m in expediente._faltas_en(fallo_docx(caso)))
    assert api.estado(caso)["resumen"]["reglas_sin_cumplir"].get("consideraciones")

    assert api.confirmar_cita(caso, "c2", sha(caso, "c2"), True)["faltan"] == 0

    assert modelo.total == llamadas
    assert "8 citas: 2 ok, 4 con alerta, 2 rechazadas." in informe() and len(antes_de_firmar()) == 5
    assert not [m for m in expediente._faltas_en(fallo_docx(caso)) if "citas de jurisprudencia" in m]
    estado = api.estado(caso)
    assert estado["estado"] == "terminado" and not estado["resumen"]["reglas_sin_cumplir"].get("consideraciones")
    assert confirmacion_citas.leer(caso)[0]["sentencia"] == "T-200/22"
