from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import pytest
from rendimiento import escalar

from tutela2 import recursos
from tutela2.recursos import MIB, Limite

GIB = 1024 * MIB


@pytest.fixture
def equipo(tmp_path, monkeypatch):
    raiz = tmp_path / "cgroup"
    raiz.mkdir()
    proceso = tmp_path / "proc_cgroup"
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       16777216 kB\n", encoding="utf-8")
    monkeypatch.setattr(recursos, "RAIZ_CGROUP", raiz)
    monkeypatch.setattr(recursos, "PROCESO_CGROUP", proceso)
    monkeypatch.setattr(recursos, "MEMINFO", meminfo)
    monkeypatch.setattr(recursos.os, "sched_getaffinity", lambda pid: set(range(6)), raising=False)
    recursos.reiniciar_plan()
    yield raiz, proceso, meminfo
    recursos.reiniciar_plan()


def test_el_limite_es_el_de_memory_max_del_cgroup_v2(equipo):
    raiz, _, _ = equipo
    (raiz / "memory.max").write_text(f"{2 * GIB}\n", encoding="utf-8")
    assert recursos.leer_limite_memoria() == Limite(2 * GIB, "cgroup v2")


def test_sin_limite_en_el_cgroup_v2_el_limite_es_la_memoria_del_equipo(equipo):
    raiz, _, _ = equipo
    (raiz / "memory.max").write_text("max\n", encoding="utf-8")
    limite = recursos.leer_limite_memoria()
    assert limite.bytes == 16 * GIB and "sin límite" in limite.origen


def test_el_limite_mas_estricto_de_la_cadena_del_cgroup_es_el_que_manda(equipo):
    raiz, proceso, _ = equipo
    proceso.write_text("0::/docker/abc\n", encoding="utf-8")
    (raiz / "docker" / "abc").mkdir(parents=True)
    (raiz / "memory.max").write_text("max\n", encoding="utf-8")
    (raiz / "docker" / "memory.max").write_text(f"{3 * GIB}\n", encoding="utf-8")
    (raiz / "docker" / "abc" / "memory.max").write_text(f"{4 * GIB}\n", encoding="utf-8")
    assert recursos.leer_limite_memoria() == Limite(3 * GIB, "cgroup v2")


def test_el_limite_del_cgroup_v1_y_su_valor_de_sin_limite(equipo):
    raiz, _, _ = equipo
    (raiz / "memory").mkdir()
    (raiz / "memory" / "memory.limit_in_bytes").write_text("9223372036854771712\n", encoding="utf-8")
    assert "sin límite" in recursos.leer_limite_memoria().origen
    (raiz / "memory" / "memory.limit_in_bytes").write_text(f"{GIB}\n", encoding="utf-8")
    assert recursos.leer_limite_memoria() == Limite(GIB, "cgroup v1")


@pytest.mark.parametrize("contenido", ["", "basura", "-5", "0", "12abc"])
def test_un_memory_max_ilegible_no_rompe_la_lectura_del_limite(equipo, contenido):
    raiz, _, _ = equipo
    (raiz / "memory.max").write_text(contenido, encoding="utf-8")
    assert recursos.leer_limite_memoria().bytes == 16 * GIB


def test_sin_cgroup_ni_meminfo_el_limite_es_desconocido_y_el_plan_sigue_siendo_valido(equipo):
    _, _, meminfo = equipo
    meminfo.unlink()
    limite = recursos.leer_limite_memoria()
    assert limite == Limite(None, "desconocido")
    plan = recursos.calcular_plan(limite, 6)
    assert plan.trabajadores == recursos.SIN_LIMITE_TRABAJADORES and plan.pixeles_max > recursos.PIXELES_PAGINA_TIPICA
    assert "desconocido" in recursos.describir_plan(plan)[0][1]


def test_las_cpu_son_las_de_la_afinidad_recortadas_por_la_cuota_del_contenedor(equipo):
    raiz, _, _ = equipo
    assert recursos.cpus_disponibles() == 6
    (raiz / "cpu.max").write_text("max 100000\n", encoding="utf-8")
    assert recursos.cpus_disponibles() == 6
    (raiz / "cpu.max").write_text("250000 100000\n", encoding="utf-8")
    assert recursos.cpus_disponibles() == 3
    (raiz / "cpu.max").write_text("50000 100000\n", encoding="utf-8")
    assert recursos.cpus_disponibles() == 1
    (raiz / "cpu.max").unlink()
    (raiz / "cpu").mkdir()
    (raiz / "cpu" / "cpu.cfs_quota_us").write_text("200000\n", encoding="utf-8")
    (raiz / "cpu" / "cpu.cfs_period_us").write_text("100000\n", encoding="utf-8")
    assert recursos.cpus_disponibles() == 2


@pytest.mark.parametrize(
    ("limite", "cpus", "esperados"),
    [(GIB, 6, 1), (3 * GIB // 2, 6, 3), (2 * GIB, 6, 4), (2 * GIB, 3, 3), (4 * GIB, 6, 6), (4 * GIB, 16, 8), (16 * GIB, 16, 8), (GIB // 2, 8, 1)],
)
def test_los_trabajadores_salen_del_limite_de_memoria_y_de_las_cpu(limite, cpus, esperados):
    plan = recursos.calcular_plan(Limite(limite, "prueba"), cpus)
    assert plan.trabajadores == esperados and plan.origen == "calculado"


@pytest.mark.parametrize("limite", [GIB // 2, GIB, 3 * GIB // 2, 2 * GIB, 4 * GIB, 8 * GIB, 64 * GIB])
def test_las_paginas_de_siempre_caben_y_el_tope_de_una_sola_nunca_pasa_del_70_por_ciento_del_presupuesto(limite):
    plan = recursos.calcular_plan(Limite(limite, "prueba"), 8)
    tipica = recursos.costo_pagina(recursos.PIXELES_PAGINA_TIPICA)
    assert plan.pixeles_max >= recursos.PIXELES_PAGINA_TIPICA
    assert recursos.costo_pagina(plan.pixeles_max) <= max(int(plan.presupuesto * 0.7), int(tipica * 1.2))
    assert plan.trabajadores * tipica <= max(plan.presupuesto, tipica)


def test_con_el_limite_de_la_produccion_las_paginas_grandes_se_reducen_antes_de_pasar_de_la_mitad_del_presupuesto():
    plan = recursos.calcular_plan(Limite(2 * GIB, "prueba"), 6)
    assert 30e6 < plan.pixeles_max < 40e6 and recursos.costo_pagina(plan.pixeles_max) < plan.presupuesto
    assert recursos.costo_pagina(100_000_000) > plan.presupuesto


def test_trabajadores_pedidos_con_la_variable_mandan_y_amplian_el_presupuesto(monkeypatch, equipo):
    raiz, _, _ = equipo
    (raiz / "memory.max").write_text(f"{2 * GIB}\n", encoding="utf-8")
    for valor, trabajadores in (("2", 2), (" 3 ", 3), ("12", 12)):
        monkeypatch.setenv(recursos.VARIABLE_TRABAJADORES, valor)
        recursos.reiniciar_plan()
        plan = recursos.plan_ocr()
        assert (plan.trabajadores, plan.origen) == (trabajadores, recursos.VARIABLE_TRABAJADORES) and plan.aviso_variable is None
        assert plan.presupuesto >= trabajadores * recursos.costo_pagina(recursos.PIXELES_PAGINA_TIPICA)


@pytest.mark.parametrize("valor", ["abc", "0", "-1", "33", "2.5", "٣", "1e1"])
def test_una_variable_de_trabajadores_invalida_se_ignora_y_se_avisa(monkeypatch, equipo, valor):
    raiz, _, _ = equipo
    (raiz / "memory.max").write_text(f"{2 * GIB}\n", encoding="utf-8")
    monkeypatch.setenv(recursos.VARIABLE_TRABAJADORES, valor)
    recursos.reiniciar_plan()
    plan = recursos.plan_ocr()
    assert plan.trabajadores == 4 and plan.origen == "calculado"
    assert recursos.VARIABLE_TRABAJADORES in plan.aviso_variable and "se ignora" in plan.aviso_variable
    assert any(nivel == logging.WARNING and "se ignora" in texto for nivel, texto in recursos.describir_plan(plan))


def test_el_registro_de_arranque_dice_el_limite_los_trabajadores_y_como_cambiarlos(equipo, caplog):
    raiz, _, _ = equipo
    (raiz / "memory.max").write_text(f"{2 * GIB}\n", encoding="utf-8")
    with caplog.at_level(logging.INFO, logger="tutela2.recursos"):
        recursos.registrar_plan(tope_pixeles=36_000_000)
    [linea] = [r.getMessage() for r in caplog.records]
    assert "límite 2048 MiB (cgroup v2)" in linea and "CPU disponibles: 6" in linea
    assert "4 trabajadores a la vez (calculado)" in linea and "compartidos por todos los casos" in linea
    assert recursos.VARIABLE_TRABAJADORES in linea and "36 millones de píxeles" in linea


def test_un_limite_menor_de_1_gib_se_avisa_al_arrancar(equipo, caplog):
    raiz, _, _ = equipo
    (raiz / "memory.max").write_text(f"{GIB // 2}\n", encoding="utf-8")
    with caplog.at_level(logging.INFO, logger="tutela2.recursos"):
        recursos.registrar_plan()
    avisos = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(avisos) == 1 and "512 MiB" in avisos[0] and "menor que 1 GiB" in avisos[0]


def test_el_registro_de_arranque_no_lleva_rutas_ni_variables_de_entorno_ajenas(equipo, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secreta-123")
    monkeypatch.setenv("JUDICABOT_PASSWORD", "clave-secreta")
    texto = " ".join(t for _, t in recursos.describir_plan())
    assert "secreta" not in texto and "sk-ant" not in texto and "/" not in texto


class _Plan:
    def __init__(self, presupuesto: int) -> None:
        self.presupuesto = presupuesto


def _correr(presupuesto: Path | int, costos: list[int], esperadas: int | None = None, pausa: float = 0.05) -> tuple[int, int]:
    """(máximo de páginas a la vez, máximo de memoria reservada a la vez) con un hilo por página.

    Con ``esperadas``, cada página retiene su reserva hasta que haya tantas activas a la vez: el máximo no depende de que los
    hilos arranquen antes de que la primera suelte. Sin ellas, retiene ``pausa`` segundos.
    """
    pres = recursos.Presupuesto()
    candado = threading.Lock()
    estado = {"activas": 0, "max_activas": 0, "max_usado": 0}
    completas = threading.Event()

    def pagina(costo: int) -> None:
        with pres.reservar(costo):
            with candado:
                estado["activas"] += 1
                estado["max_activas"] = max(estado["max_activas"], estado["activas"])
                estado["max_usado"] = max(estado["max_usado"], pres.usado)
                if esperadas is not None and estado["activas"] >= esperadas:
                    completas.set()
            if esperadas is None:
                time.sleep(pausa)
            else:
                completas.wait(escalar(10))
            with candado:
                estado["activas"] -= 1

    hilos = [threading.Thread(target=pagina, args=(c,)) for c in costos]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(escalar(10))
    assert not any(h.is_alive() for h in hilos)
    return estado["max_activas"], estado["max_usado"]


def test_el_presupuesto_deja_pasar_solo_las_paginas_que_caben_a_la_vez(monkeypatch):
    monkeypatch.setattr(recursos, "plan_ocr", lambda: _Plan(1000))
    activas, usado = _correr(1000, [400] * 8, esperadas=2)
    assert activas == 2 and usado <= 1000
    activas, usado = _correr(1000, [100] * 20, esperadas=10)
    assert activas == 10 and usado <= 1000


def test_una_pagina_mayor_que_el_presupuesto_entra_sola_y_no_se_queda_esperando(monkeypatch):
    monkeypatch.setattr(recursos, "plan_ocr", lambda: _Plan(1000))
    activas, _ = _correr(1000, [5000, 5000, 300, 300])
    assert activas <= 2


def test_el_presupuesto_se_libera_aunque_la_pagina_falle(monkeypatch):
    monkeypatch.setattr(recursos, "plan_ocr", lambda: _Plan(1000))
    pres = recursos.Presupuesto()
    with pytest.raises(RuntimeError):
        with pres.reservar(900):
            raise RuntimeError("tesseract murió")
    assert pres.usado == 0
    with pres.reservar(900):
        assert pres.usado == 900


def test_evitar_fragmentacion_es_idempotente_y_no_rompe_donde_no_hay_glibc(monkeypatch):
    monkeypatch.setattr(recursos, "_malloc_ajustado", False)
    primera = recursos.evitar_fragmentacion()
    assert recursos.evitar_fragmentacion() == primera
    monkeypatch.setattr(recursos, "_malloc_ajustado", False)
    monkeypatch.setattr(recursos, "_libc", lambda: None)
    assert recursos.evitar_fragmentacion() is False
    recursos.devolver_memoria()


def test_el_uso_de_memoria_para_el_registro_nunca_falla(equipo):
    assert "proceso" in recursos.uso_de_memoria() or recursos.uso_de_memoria() == ""
