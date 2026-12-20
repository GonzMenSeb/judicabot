from __future__ import annotations

import json
import logging

import pytest
from test_arranque_y_entorno import arranque, casos, cliente, entorno_limpio  # noqa: F401

from tutela2 import recursos, server


def _registro(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records]


def test_el_arranque_registra_el_limite_de_memoria_y_los_trabajadores_del_ocr(arranque, caplog, monkeypatch, tmp_path):
    raiz = tmp_path / "cg"
    raiz.mkdir()
    (raiz / "memory.max").write_text(str(2 * 1024**3), encoding="utf-8")
    monkeypatch.setattr(recursos, "RAIZ_CGROUP", raiz)
    recursos.reiniciar_plan()
    with caplog.at_level(logging.INFO):
        server.main()
    [linea] = [m for m in _registro(caplog) if m.startswith("Memoria:")]
    assert "límite 2048 MiB (cgroup v2)" in linea and "OCR: 4 trabajadores a la vez (calculado)" in linea
    assert "36 millones de píxeles" in linea
    assert arranque, "uvicorn.run se sigue llamando"


def test_el_arranque_dice_cuando_los_trabajadores_vienen_de_la_variable(arranque, caplog, monkeypatch):
    monkeypatch.setenv("TUTELA2_OCR_WORKERS", "3")
    recursos.reiniciar_plan()
    with caplog.at_level(logging.INFO):
        server.main()
    [linea] = [m for m in _registro(caplog) if m.startswith("Memoria:")]
    assert "OCR: 3 trabajadores a la vez (TUTELA2_OCR_WORKERS)" in linea


def test_una_variable_de_trabajadores_invalida_no_impide_arrancar_y_queda_en_el_registro(arranque, caplog, monkeypatch):
    monkeypatch.setenv("TUTELA2_OCR_WORKERS", "muchos")
    recursos.reiniciar_plan()
    with caplog.at_level(logging.INFO):
        server.main()
    assert arranque
    assert any("TUTELA2_OCR_WORKERS='muchos'" in m and "se ignora" in m for m in _registro(caplog))


def test_el_primer_arranque_deja_la_huella_y_un_apagado_ordenado_la_cierra(arranque, caplog):
    with caplog.at_level(logging.INFO):
        server.main()
    marca = json.loads(server._ruta_arranque().read_text(encoding="utf-8"))
    assert marca["inicio"] and marca["apagado"] is None
    assert not any("apagado ordenado" in m for m in _registro(caplog))
    server._marcar_apagado()
    cerrada = json.loads(server._ruta_arranque().read_text(encoding="utf-8"))
    assert cerrada["apagado"] and cerrada["inicio"] == marca["inicio"]
    caplog.clear()
    with caplog.at_level(logging.INFO):
        server.main()
    assert not any("apagado ordenado" in m for m in _registro(caplog))


def test_si_el_servidor_anterior_no_se_apago_el_arranque_lo_dice_y_no_reanuda_nada(arranque, caplog):
    server.main()
    caplog.clear()
    with caplog.at_level(logging.INFO):
        server.main()
    [aviso] = [m for m in _registro(caplog) if "apagado ordenado" in m]
    assert "memoria (OOM)" in aviso and "«Continuar»" in aviso and "nada se reanuda solo" in aviso
    assert "/" not in aviso.replace("«Continuar»", "")
    assert server.JOBS == {} or all(j["estado"] != "corriendo" for j in server.JOBS.values())


@pytest.mark.parametrize("contenido", ["", "no es json", "[]", '{"inicio": null}', '{"apagado": "2026-01-01"}'])
def test_una_huella_ilegible_o_vacia_no_rompe_el_arranque_ni_avisa_de_mas(arranque, caplog, contenido):
    server._ruta_arranque().parent.mkdir(parents=True, exist_ok=True)
    server._ruta_arranque().write_text(contenido, encoding="utf-8")
    with caplog.at_level(logging.INFO):
        server.main()
    assert arranque and not any("apagado ordenado" in m for m in _registro(caplog))


def test_la_huella_va_en_la_carpeta_de_cache_y_no_entre_los_casos(arranque, casos, cliente):
    server.main()
    assert server._ruta_arranque().is_file() and server._ruta_arranque().parent != casos
    assert list(casos.iterdir()) == [] and cliente.get("/api/casos").json() == []


def test_marcar_el_apagado_sin_huella_previa_no_escribe_nada(casos):
    server._marcar_apagado()
    assert not server._ruta_arranque().exists()


def test_el_ciclo_de_vida_cierra_la_huella_al_apagar_con_orden(arranque):
    from fastapi.testclient import TestClient

    server.main()
    with TestClient(server.app, base_url="http://127.0.0.1"):
        assert json.loads(server._ruta_arranque().read_text(encoding="utf-8"))["apagado"] is None
    assert json.loads(server._ruta_arranque().read_text(encoding="utf-8"))["apagado"]
