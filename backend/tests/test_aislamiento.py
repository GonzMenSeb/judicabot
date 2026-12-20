"""El entorno del proceso no pasa de una prueba a la siguiente (conftest.entorno_restaurado).

La segunda prueba depende de que la primera haya corrido antes en el mismo proceso, que es lo que garantiza pytest dentro de un
archivo (y ``pytest -n --dist loadfile``, que reparte archivos enteros): sin la restauración del entorno, la segunda fallaría.
"""

from __future__ import annotations

import os

VARIABLE = "TUTELA2_PRUEBA_DE_FUGA"


def test_una_prueba_que_ensucia_el_entorno_no_usa_monkeypatch():
    assert VARIABLE not in os.environ
    os.environ[VARIABLE] = "apagado"
    os.environ["PATH"] += os.pathsep + "/fuga"


def test_la_siguiente_empieza_con_el_entorno_de_antes():
    assert VARIABLE not in os.environ
    assert not os.environ["PATH"].endswith("/fuga")
