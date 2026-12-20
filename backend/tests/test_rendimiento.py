from __future__ import annotations

import pytest
import rendimiento


@pytest.fixture(autouse=True)
def _sin_medida_previa(monkeypatch):
    monkeypatch.setattr(rendimiento, "_medida", None)
    monkeypatch.delenv(rendimiento.VARIABLE_FACTOR, raising=False)


def _maquina_de(monkeypatch, veces: float) -> None:
    monkeypatch.setattr(rendimiento, "calibracion_s", lambda repeticiones=0: rendimiento.REFERENCIA_S * veces)


def test_sin_variable_el_factor_es_1(monkeypatch):
    assert rendimiento.factor_entorno() == 1.0
    monkeypatch.setenv(rendimiento.VARIABLE_FACTOR, "  ")
    assert rendimiento.factor_entorno() == 1.0


def test_la_variable_ensancha_los_topes(monkeypatch):
    _maquina_de(monkeypatch, 1.0)
    monkeypatch.setenv(rendimiento.VARIABLE_FACTOR, "2.5")
    assert rendimiento.factor_entorno() == 2.5
    assert rendimiento.escalar(0.2) == pytest.approx(0.5)


@pytest.mark.parametrize("valor", ["abc", "0", "-1", "nan", "inf", "1,5"])
def test_un_factor_que_no_es_un_numero_positivo_se_rechaza_con_su_nombre(monkeypatch, valor):
    monkeypatch.setenv(rendimiento.VARIABLE_FACTOR, valor)
    with pytest.raises(ValueError, match=rendimiento.VARIABLE_FACTOR):
        rendimiento.factor_entorno()


def test_una_maquina_mas_lenta_que_la_referencia_ensancha_el_tope_en_proporcion(monkeypatch):
    _maquina_de(monkeypatch, 2.2)
    assert rendimiento.escala() == pytest.approx(2.2)
    assert rendimiento.escalar(80) == pytest.approx(176)


def test_una_maquina_mas_rapida_que_la_referencia_no_estrecha_el_tope(monkeypatch):
    _maquina_de(monkeypatch, 0.4)
    assert rendimiento.escala() == 1.0
    assert rendimiento.escalar(80) == 80


def test_la_lentitud_se_mide_de_nuevo_cuando_vence_su_vigencia(monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(rendimiento.time, "monotonic", lambda: ahora[0])
    _maquina_de(monkeypatch, 1.0)
    assert rendimiento.escala() == 1.0
    _maquina_de(monkeypatch, 3.0)
    ahora[0] += rendimiento.VIGENCIA_S - 1
    assert rendimiento.escala() == 1.0
    ahora[0] += 2
    assert rendimiento.escala() == pytest.approx(3.0)


def test_la_calibracion_real_es_un_numero_finito_y_la_escala_no_baja_de_1():
    assert 0 < rendimiento.calibracion_s(repeticiones=2) < 60
    assert rendimiento.escala() >= 1.0


def _mediciones(*tiempos: float):
    pendientes = list(tiempos)
    vistas: list[float] = []

    def medir() -> float:
        vistas.append(pendientes.pop(0))
        return vistas[-1]

    return medir, vistas


def test_mejor_de_para_en_la_primera_medicion_que_cabe():
    medir, vistas = _mediciones(0.5, 9.0, 9.0)
    assert rendimiento.mejor_de(medir, limite=1.0) == 0.5
    assert vistas == [0.5]


def test_mejor_de_absorbe_una_pausa_aislada():
    medir, vistas = _mediciones(5.0, 0.4, 7.0)
    assert rendimiento.mejor_de(medir, limite=1.0) == 0.4
    assert vistas == [5.0, 0.4]


def test_mejor_de_no_perdona_una_regresion_que_alarga_todas_las_mediciones():
    medir, vistas = _mediciones(3.0, 2.5, 2.8)
    mejor = rendimiento.mejor_de(medir, limite=1.0)
    assert mejor == 2.5 and mejor > 1.0 and len(vistas) == 3


def test_mediana_ignora_las_pausas_que_solo_alargan_unas_pocas_muestras():
    muestras = [2.0] * 50 + [112.0, 122.0, 204.0, 206.0, 591.0]
    assert rendimiento.mediana(muestras) == 2.0
