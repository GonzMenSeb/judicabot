from __future__ import annotations

import pytest

from tutela2.clasificar import extraer_cuis, radicados_cortos
from tutela2.menciones_radicado import menciones

CUI = "05001408803320270000100"


def vistas(texto: str) -> list[tuple[str, str, str]]:
    return [(m.forma, m.etiqueta, m.clave) for m in menciones(texto)]


@pytest.mark.parametrize(
    "texto,esperadas",
    [
        ("Rad. No 2026-00495", [("corto", "Rad. No", "2026-00495")]),
        ("Radicado: 2026-00495-00", [("corto", "Radicado", "2026-00495")]),
        ("RAD 2026/00495", [("corto", "RAD", "2026-00495")]),
        ("Expediente No. 2026 00495", [("corto", "Expediente No.", "2026-00495")]),
        ("Rad. 2027 - 00987-01", [("corto", "Rad.", "2027-00987")]),
        ("Ref. T-2026-00495", [("corto", "", "2026-00495")]),
        ("Radicado 05001 40 88 033 2026 00495 00", [("cui", "Radicado", "05001408803320260049500")]),
        ("05001-40-88-033-2026-00495-00", [("cui", "", "05001408803320260049500")]),
        ("CUI: 05001408803320260049500", [("cui", "CUI", "05001408803320260049500")]),
        (
            "05001408803320260049500 y 2026-00495",
            [("cui", "", "05001408803320260049500"), ("corto", "", "2026-00495")],
        ),
    ],
)
def test_reconoce_las_formas_de_un_radicado(texto, esperadas):
    assert vistas(texto) == esperadas


@pytest.mark.parametrize(
    "texto",
    [
        "Medellín, 2026-09-28",
        "Fecha 28/09/2026 8:12",
        "Lunes 2026 12345 de la lista",
        "Teléfono 3001234567 y cédula 12345678",
        "050014088034-2027-00456",
        "Radicado 2026-00495-0123",
    ],
)
def test_no_confunde_fechas_numeros_sueltos_ni_cuis_incompletos_con_un_radicado(texto):
    assert menciones(texto) == []


def test_los_digitos_de_un_cui_no_son_otro_radicado_corto():
    assert [m.forma for m in menciones("Radicado 05001 40 88 033 2026 00495 00")] == ["cui"]


def test_los_indices_son_del_texto_tal_cual_incluso_con_caracteres_de_ancho_cero():
    texto = "Asunto: Rad.\u200b No 2026-00495\u200b y 05001 40 88 033 2026 00495 00\u200b\u200b."
    ms = menciones(texto)
    assert [(m.forma, texto[m.inicio : m.fin]) for m in ms] == [
        ("corto", "2026-00495"),
        ("cui", "05001 40 88 033 2026 00495 00"),
    ]


def test_anio_y_consecutivo_une_el_cui_y_el_corto_del_mismo_proceso():
    a, b = menciones("05001408803320260049500 y Rad. 2026-00495")
    assert a.anio_y_consecutivo == b.anio_y_consecutivo == "2026-00495"


@pytest.mark.parametrize(
    "texto",
    [
        f"Radicado {CUI}",
        "Radicado 05001 40 88 033 2027 00001 00 y 05001408803320270000101",
        "12 050014088034-2027-00456-00",
        "050014088033202700123000",
        "0b7c1d44-5e21-4a9f-9c3d-12ab34cd56ef 7113920",
        "05001 40 09 035 2027 00789 00\u200b\u200b",
    ],
)
def test_los_cuis_coinciden_con_los_de_extraer_cuis(texto):
    assert [m.clave for m in menciones(texto) if m.forma == "cui"] == extraer_cuis(texto)


@pytest.mark.parametrize(
    "texto",
    ["Radicado 2027-00987 de la accionante", "2027/00987 y 2026-00412 y 2027-00987", "Rad. 2027 - 00987-01", f"CUI {CUI}"],
)
def test_los_cortos_coinciden_con_los_de_radicados_cortos(texto):
    vistos = list(dict.fromkeys(m.clave for m in menciones(texto) if m.forma == "corto"))
    assert vistos == radicados_cortos(texto)
