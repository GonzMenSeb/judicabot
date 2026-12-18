from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from tutela2 import fechas
from tutela2.esquemas import Termino
from tutela2.models import DatosAuto

CONTRATO = json.loads((Path(__file__).parent / "fixtures" / "fechas_mensajes.json").read_text(encoding="utf-8"))
ETIQUETAS = CONTRATO["etiquetas"]


def _dia(iso: str) -> date:
    return date.fromisoformat(iso)


def test_las_etiquetas_son_las_del_contrato_con_la_interfaz():
    assert ETIQUETAS == {
        "auto": fechas.AUTO,
        "reparto": fechas.REPARTO,
        "recibido": fechas.RECIBIDO,
        "fallo": fechas.FALLO,
        "oficio": fechas.OFICIO,
        "desde": "la fecha «Desde»",
        "hasta": "la fecha «Hasta»",
    }


@pytest.mark.parametrize("caso", CONTRATO["error_de_fecha"], ids=lambda c: f"{c['etiqueta']}:{c['valor']!r}")
def test_error_de_fecha(caso):
    assert fechas.error_de_fecha(caso["valor"], ETIQUETAS[caso["etiqueta"]]) == caso["mensaje"]


@pytest.mark.parametrize("valor", [None, 20261007, ["2026-10-07"], date(2026, 10, 7)])
def test_lo_que_no_es_texto_no_es_una_fecha(valor):
    assert fechas.error_de_fecha(valor, fechas.AUTO) == "La fecha del auto no es válida."
    assert fechas.dia(valor) is None


def test_los_limites_del_rango_son_el_primero_de_2000_y_el_ultimo_de_2100():
    assert (fechas.FECHA_MIN, fechas.FECHA_MAX) == (date(2000, 1, 1), date(2100, 12, 31))
    assert fechas.dia("2000-01-01") == date(2000, 1, 1) and fechas.dia("2100-12-31") == date(2100, 12, 31)
    assert fechas.dia("1999-12-31") is None and fechas.dia("2101-01-01") is None
    assert fechas.en_rango(date(2100, 12, 31)) == date(2100, 12, 31)
    assert fechas.en_rango(date(2101, 1, 1)) is None and fechas.en_rango(date(26, 10, 7)) is None and fechas.en_rango(None) is None


def test_mensajes_de_orden_y_de_aviso_compartidos_con_la_interfaz():
    for caso in CONTRATO["auto_anterior_al_reparto"]:
        assert fechas.msg_auto_anterior_al_reparto(_dia(caso["auto"]), _dia(caso["reparto"])) == caso["mensaje"]
    for caso in CONTRATO["posterior_a_hoy"]:
        assert fechas.msg_posterior_a_hoy(ETIQUETAS[caso["etiqueta"]], _dia(caso["dia"]), _dia(caso["hoy"])) == caso["mensaje"]


def test_termino_rechaza_con_el_mismo_texto_y_sin_prefijo_de_pydantic():
    with pytest.raises(ValueError) as e:
        Termino(inicio="0202-11-17", dias=20, unidad="habiles")
    [error] = e.value.errors()
    assert error["msg"] == "El año de la fecha «Recibido el» debe estar entre 2000 y 2100 (indicó 0202)."
    assert error["loc"] == ("inicio",)
    assert Termino(inicio="2026-10-07", dias=20, unidad="habiles").inicio == "2026-10-07"


def test_datos_del_auto_rechaza_con_el_texto_de_cada_campo_y_acepta_vacios():
    with pytest.raises(ValueError) as e:
        DatosAuto(fecha="0026-10-08", fecha_reparto="9999-12-31")
    assert {x["loc"][0]: x["msg"] for x in e.value.errors()} == {
        "fecha": "El año de la fecha del auto debe estar entre 2000 y 2100 (indicó 0026).",
        "fecha_reparto": "El año de la fecha de reparto debe estar entre 2000 y 2100 (indicó 9999).",
    }
    assert DatosAuto(fecha="  ", fecha_reparto=None).fecha is None
    assert DatosAuto(fecha=" 2026-10-08 ").fecha == "2026-10-08"


@pytest.mark.parametrize("valor", ["٢٠٢٦-١١-١٧", "２０２６-１１-１７", "२०२६-११-१७"])
def test_los_digitos_que_no_son_ascii_no_son_una_fecha_que_se_pueda_calcular(valor):
    assert fechas.dia(valor) is None
    with pytest.raises(ValueError, match="no es válida"):
        Termino(inicio=valor, dias=20, unidad="habiles")
    with pytest.raises(ValueError, match="no es válida"):
        DatosAuto(fecha=valor)
