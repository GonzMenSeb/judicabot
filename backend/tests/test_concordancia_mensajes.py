"""Los mensajes que dicen cuántos hay concuerdan en número (#256): «1 cita», «1 no se pudo verificar», «se exige al menos 1».

Cada prueba llama a la función que redacta el mensaje con uno y con varios, sin proveedor ni red."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from test_apoderados import ABOGADA, EPS, abogado, doc, expediente, sin_red  # noqa: F401
from test_ingest import FALLO
from test_jev_ingesta import SOMBRA, carpeta_con, choice
from test_lint import _cv, _cvs, _sin_acceso
from test_render import estado_con_citas, lineas

from tutela2 import api, citas, contexto_documentos, ediciones, eventos, fallos, graph, ingest, lint, render
from tutela2.config import Config, LLMConfig
from tutela2.cuentas import cuenta
from tutela2.jev import FakeJev
from tutela2.llm import FakeClient
from tutela2.models import CitaPropuesta, Ingesta

UNO_EN_PLURAL = re.compile(r"(?<![\d.,])\b1 (?:no (?:se pudieron|están)\b|(?!más\b|menos\b)[a-záéíóúñ]+s\b)")


def sin_uno_en_plural(texto: str) -> None:
    assert not UNO_EN_PLURAL.search(texto), UNO_EN_PLURAL.search(texto).group()


def con_eventos(f) -> tuple[object, list[str]]:
    buffer = eventos.Buffer()
    token = eventos.activar(buffer)
    try:
        resultado = f()
    finally:
        eventos.desactivar(token)
    return resultado, [e["texto"] for e in buffer.leer(0)[0]]


def test_cuenta_concuerda_con_el_numero():
    assert cuenta(1, "cita") == "1 cita" and cuenta(0, "cita") == "0 citas" and cuenta(2, "cita") == "2 citas"
    assert cuenta(1, "error bloqueante", "errores bloqueantes") == "1 error bloqueante"
    assert cuenta(3, "error bloqueante", "errores bloqueantes") == "3 errores bloqueantes"


def test_la_guia_detecta_un_numero_uno_con_el_sustantivo_o_el_verbo_en_plural():
    for malo in ("1 citas", "pero 1 no se pudieron verificar", "tiene 1 palabras", "1 rechazadas", "1 errores bloqueantes", "1 no están rechazadas"):
        assert UNO_EN_PLURAL.search(malo), malo
    for bueno in ("1 cita", "y 1 más", "1 de 2 documentos", "p. 1.200 palabras", "tiene 21 citas", "1 no se pudo verificar"):
        assert not UNO_EN_PLURAL.search(bueno), bueno


# --- lint.py ---


def test_una_cita_sin_acceso_a_la_relatoria_concuerda_en_singular():
    (msg,) = lint.minimo_citas_ok(_sin_acceso("ok", "alerta"), 2, 25)
    assert msg.startswith("ALERTA: Las consideraciones tienen 1 cita verificada y se exigen al menos 2: ")
    assert "La cita c2 (T-200 de 2022) no se pudo verificar porque la relatoría" in msg
    assert "(no está rechazada;" in msg and "Verifique esa cita en la relatoría" in msg
    assert "no se pudieron" not in msg and "no están" not in msg
    sin_uno_en_plural(msg)


def test_varias_citas_sin_acceso_concuerdan_en_plural():
    (msg,) = lint.minimo_citas_ok(_sin_acceso("alerta", "alerta"), 2, 25)
    assert msg.startswith("ALERTA: Las consideraciones tienen 0 citas verificadas y se exigen al menos 2: ")
    assert "Las citas c1 (T-200 de 2022), c2 (T-200 de 2022) no se pudieron verificar" in msg
    assert "(no están rechazadas;" in msg and "Verifique esas citas en la relatoría" in msg


def test_si_solo_se_exige_una_cita_el_aviso_de_la_relatoria_dice_se_exige():
    (msg,) = lint.minimo_citas_ok(_sin_acceso("alerta"), 1, 25)
    assert msg.startswith("ALERTA: Las consideraciones tienen 0 citas verificadas y se exige al menos 1: el mínimo no se cumple. La cita c1 ")
    assert "se exigen al menos 1" not in msg


def test_el_bloqueo_por_el_minimo_concuerda_con_uno_y_con_varios():
    (uno,) = lint.minimo_citas_ok(_cvs("rechazada"), 1, 25)
    assert uno.startswith("BLOQUEA: Las consideraciones tienen 0 citas verificadas; se exige al menos 1 (propuestas: 1;")
    assert "de al menos 25 palabras" in uno
    (varios,) = lint.minimo_citas_ok(_cvs("ok", "rechazada"), 3, 1)
    assert varios.startswith("BLOQUEA: Las consideraciones tienen 1 cita verificada; se exigen al menos 3 (")
    assert "de al menos 1 palabra," in varios and "1 palabras" not in varios


def test_la_extension_de_un_texto_de_una_palabra_dice_una_palabra():
    (corto,) = lint.extension("Hola", [10, 20], "apertura")
    assert corto == "ALERTA: apertura: tiene 1 palabra, por debajo del mínimo esperado (10 a 20)."
    (largo,) = lint.extension("uno dos tres", [1, 2], "apertura")
    assert largo == "ALERTA: apertura: tiene 3 palabras, por encima del máximo esperado (1 a 2)."
    (uno,) = lint.extension("Hola", [0, 0], "apertura")
    assert "tiene 1 palabra," in uno


def test_la_regla_de_citas_con_un_minimo_de_una_palabra():
    assert ", con un mínimo de 1 palabra (" in citas.regla_de_citas(Config(min_palabras_cita=1))
    assert ", con un mínimo de 25 palabras (" in citas.regla_de_citas(Config(min_palabras_cita=25))


# --- graph.py ---


def test_el_cierre_de_la_validacion_concuerda_con_un_error_y_con_un_solo_intento():
    cfg = Config(llm=LLMConfig(proveedor="fake"), max_intentos=1)
    salida, textos = con_eventos(lambda: graph._cierre_validacion({"intentos": {"apertura": 1}}, cfg, "apertura", ["BLOQUEA: falta algo."]))
    assert textos == ["Se agotó el único intento con 1 error bloqueante sin resolver; queda para revisión manual."]
    assert salida["alertas"]["apertura"][-1] == "ALERTA: Se agotó el único intento de apertura sin resolver los errores bloqueantes; revise manualmente."


def test_el_cierre_de_la_validacion_con_varios_intentos_y_errores():
    cfg = Config(llm=LLMConfig(proveedor="fake"), max_intentos=3)
    salida, textos = con_eventos(
        lambda: graph._cierre_validacion({"intentos": {"apertura": 3}}, cfg, "apertura", ["BLOQUEA: uno.", "BLOQUEA: dos."])
    )
    assert textos == ["Se agotaron los 3 intentos con 2 errores bloqueantes sin resolver; queda para revisión manual."]
    assert salida["alertas"]["apertura"][-1] == "ALERTA: Se agotaron los 3 intentos de apertura sin resolver los errores bloqueantes; revise manualmente."
    _, textos = con_eventos(lambda: graph._cierre_validacion({"intentos": {"apertura": 1}}, cfg, "apertura", ["BLOQUEA: uno."]))
    assert textos == ["1 error bloqueante; se repite la llamada (intento 2 de 3)."]


def test_la_identificacion_de_apoderados_dice_cuantas_paginas_y_documentos_leyo(tmp_path):
    cfg = Config(llm=LLMConfig(proveedor="fake"))
    ing = expediente(doc("1a-001", "contestacion", ["Señor Juez. El apoderado judicial responde la tutela."]))
    estado = {"ingesta": ing.model_dump(mode="json"), "metadatos": ing.metadatos.model_dump(mode="json"), "caso_dir": str(tmp_path)}
    _, textos = con_eventos(lambda: graph.nodo_apoderados(estado, cfg, FakeClient()))
    assert textos[0] == "Identificación de apoderados: 1 página pertinente de 1 documento."
    otro = expediente(doc("1a-001", "contestacion", ["Señor Juez. El apoderado judicial.", "Atentamente, la apoderada."]), doc("1a-002", "memorial", ["El abogado."]))
    estado = {"ingesta": otro.model_dump(mode="json"), "metadatos": otro.metadatos.model_dump(mode="json"), "caso_dir": str(tmp_path)}
    _, textos = con_eventos(lambda: graph.nodo_apoderados(estado, cfg, FakeClient()))
    assert textos[0] == "Identificación de apoderados: 3 páginas pertinentes de 2 documentos."


def test_la_verificacion_de_citas_dice_cuantas_citas_lee():
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    una = [CitaPropuesta(id="c1", sentencia="T-200 de 2022", texto_citado="Un fragmento.")]
    _, textos = con_eventos(lambda: citas.verificar_citas(una, cfg, {}))
    assert textos[0] == "Verificación de 1 cita contra el dataset de la Corte Constitucional (0 sentencias)."
    _, textos = con_eventos(lambda: citas.verificar_citas(una * 2, cfg, {}))
    assert textos[0] == "Verificación de 2 citas contra el dataset de la Corte Constitucional (0 sentencias)."


# --- apoderados.py, ediciones.py, api.py, render.py, contexto_documentos.py ---


def test_no_se_hallo_poder_dice_en_cuantos_documentos():
    uno = verificar_sin_poder(expediente(doc("1a-001", "contestacion", ["Contestación sin poder. " + ABOGADA]))).motivos
    assert any(m.startswith(f"No se halló poder para {EPS} en el documento revisado.") for m in uno)
    dos = verificar_sin_poder(
        expediente(doc("1a-001", "contestacion", ["Contestación sin poder. " + ABOGADA]), doc("1a-002", "memorial", ["Otro escrito."]))
    ).motivos
    assert any(m.startswith(f"No se halló poder para {EPS} en los 2 documentos revisados.") for m in dos)


def verificar_sin_poder(ing: Ingesta):
    from test_apoderados import MencionLLM, verificar

    ab = abogado(poderes=[], menciones=[MencionLLM(doc_id="1a-001", pagina=1, cita=f"Contestación sin poder. {ABOGADA}")])
    return verificar(ing, ab).apoderados[0]


def test_elegir_la_version_de_un_unico_conflicto_se_dice_en_singular():
    conflicto = lambda n: {"huerfana": False, "ia": "", "trozos": [{"tipo": "conflicto", "mio": "a", "nuevo": "b"}] * n}  # noqa: E731
    for n, esperado in ((1, "Debe elegir una versión del conflicto."), (2, "Debe elegir una versión para cada uno de los 2 conflictos.")):
        with pytest.raises(ediciones.ErrorEdicion) as e:
            ediciones.resolver({}, {"conflictos": {"pieza": conflicto(n)}}, "pieza", [])
        assert (e.value.estado, e.value.mensaje) == (422, esperado)


def test_el_tope_de_reintentos_con_un_solo_intento_no_dice_una_vez_seguida(monkeypatch):
    snap = SimpleNamespace(next=("apertura",), values={})
    monkeypatch.setattr(api, "_fallos_consecutivos", lambda *a, **k: [{"error": "x"}])
    monkeypatch.setattr(fallos, "motivo", lambda registro: "El modelo no respondió.")
    uno = api._mensaje_tope(snap, Config(max_intentos=1), None)
    assert uno.startswith("La llamada a la IA falló en la apertura (último motivo: El modelo no respondió)")
    monkeypatch.setattr(api, "_fallos_consecutivos", lambda *a, **k: [{"error": "x"}] * 3)
    tres = api._mensaje_tope(snap, Config(max_intentos=3), None)
    assert tres.startswith("La llamada a la IA falló 3 veces seguidas en la apertura")


def test_el_informe_de_citas_del_fallo_concuerda_con_una_sola_cita(tmp_path):
    ruta = render.render_previo(estado_con_citas(_cv("c1", "T-200 de 2022", "ok")), Config(plantilla_gen="B"), tmp_path / "previo.docx")
    assert "1 cita: 1 ok, 0 con alerta, 0 rechazadas." in lineas(ruta)
    ruta = render.render_previo(estado_con_citas(_cv("c1", "T-200 de 2022", "rechazada")), Config(plantilla_gen="B"), tmp_path / "previo2.docx")
    assert "1 cita: 0 ok, 0 con alerta, 1 rechazada." in lineas(ruta)


def test_la_nota_de_documentos_omitidos_dice_un_archivo():
    assert contexto_documentos._nota_omitidos(["1a-001-con-un-nombre-largo"], 10) == "1 archivo"
    assert contexto_documentos._nota_omitidos(["1a-001-con-un-nombre-largo", "1a-002-con-un-nombre-largo"], 10) == "2 archivos"


# --- ingest.py y jev_roles.py ---


def test_leer_un_solo_archivo_se_dice_en_singular(tmp_path):
    carpeta_con(tmp_path, ("001.txt", FALLO))
    _, textos = con_eventos(lambda: ingest.ingerir(tmp_path, Config()))
    assert textos[0] == "Se lee 1 archivo de insumos (1 TXT)."
    assert [t for t in textos if UNO_EN_PLURAL.search(t)] == []


def test_la_segunda_opinion_de_jev_sobre_un_solo_documento_concuerda(tmp_path):
    carpeta_con(tmp_path, ("001.txt", FALLO))
    _, textos = con_eventos(lambda: ingest.ingerir(tmp_path, SOMBRA, jev=FakeJev(choice("impugnacion", 0.98))))
    assert any(t.startswith("Consultando la segunda opinión de Jev sobre 1 documento (espera máxima de ") for t in textos)
    assert any(re.fullmatch(r"Segunda opinión de Jev \(modo sombra\): 1 consulta, 1 de 1 documento con rol propuesto, 1 alerta\.", t) for t in textos)
    assert [t for t in textos if UNO_EN_PLURAL.search(t)] == []


def test_conservar_la_opinion_de_jev_de_un_solo_documento_concuerda(tmp_path):
    carpeta_con(tmp_path, ("001.txt", FALLO))
    primera = ingest.ingerir(tmp_path, SOMBRA, jev=FakeJev(choice("impugnacion", 0.98)))
    _, textos = con_eventos(lambda: ingest.ingerir(tmp_path, SOMBRA, jev=FakeJev(choice("impugnacion", 0.98)), previa=primera))
    assert "Se conserva la opinión de Jev sobre 1 de 1 documento ya leído; no queda ningún documento por consultar." in textos


def test_un_rol_fijado_por_el_usuario_se_dice_en_singular(tmp_path):
    carpeta_con(tmp_path, ("001.txt", FALLO))
    ing = ingest.ingerir(tmp_path, Config())
    _, textos = con_eventos(lambda: ingest.reaplicar(ing, {ing.documentos[0].doc_id: "impugnacion"}))
    assert "Se conserva 1 rol fijado por el usuario." in textos


def test_el_aviso_de_faltantes_cuenta_una_sola_alerta_en_singular():
    ing = Ingesta(documentos=[], alertas=["Una alerta."])
    _, textos = con_eventos(lambda: ingest._emitir_faltantes(ing))
    assert textos[0].endswith(" 1 alerta de ingesta.")
    _, textos = con_eventos(lambda: ingest._emitir_faltantes(Ingesta(documentos=[], alertas=["a", "b"])))
    assert textos[0].endswith(" 2 alertas de ingesta.")
