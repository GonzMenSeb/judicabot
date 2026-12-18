from __future__ import annotations

import pytest

from tutela2 import citas
from tutela2.config import Config
from tutela2.llm import CITAS_FAKE


def test_el_dataset_sintetico_cubre_las_citas_del_proveedor_falso(dataset_sintetico):
    dataset = citas.cargar_dataset(Config())
    assert citas.ruta_dataset(Config()) == dataset_sintetico
    claves = {citas.clave_dataset(*citas.normalizar_sentencia(sentencia)) for sentencia, _ in CITAS_FAKE.values()}
    assert claves <= set(dataset)
    assert all(dataset[c]["magistrado_a"] and dataset[c]["fecha_sentencia"] for c in claves)


def test_el_dataset_sintetico_queda_vigente_y_se_lee_sin_descargar(dataset_sintetico, monkeypatch):
    monkeypatch.setattr(citas, "_descargar_dataset", lambda *a: pytest.fail("no debe descargar con la caché vigente"))
    assert citas.dataset_vigente(Config())
    assert citas.cargar_dataset(Config())
