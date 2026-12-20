"""Presupuestos de tiempo de las pruebas que no dependen de la máquina que las corre.

Un tope fijo en segundos mide la máquina, no el código: el agente de Jenkins (6 vCPU compartidas, ~2,2 veces más lento por hilo
que la máquina donde se calibraron los topes) falla pruebas que en un equipo rápido pasan con 30 veces de holgura. Tres piezas:

* ``escala()``: cuántas veces más lenta que la máquina de referencia es esta ahora (mínimo 1). Cronometra una carga fija de
  Python puro, se queda con la mejor de varias repeticiones (el ruido solo alarga) y la repite como mucho cada ``VIGENCIA_S``
  segundos, de modo que una carga que aparece a mitad de la sesión también ensancha los presupuestos.
* ``TUTELA2_PERF_FACTOR`` (decimal, 1 por defecto): multiplica la escala. El CI lo sube cuando su agente es más lento o va más
  cargado de lo que mide la calibración.
* ``mejor_de``: el menor de varias mediciones, con parada en cuanto una cabe en el límite. Una regresión algorítmica es lenta
  en todas las repeticiones; una pausa del planificador o del disco, solo en una.

``escalar(base)`` ensancha un tope (presupuesto, plazo de espera, margen de una prueba de temporizador) y es lo que llaman las pruebas.

Lo que cuesta CPU (una ruta, una expresión regular) se cronometra con ``time.process_time()``, no con el reloj: con la máquina
saturada el reloj de una petición del TestClient pasa de ~2 ms a 30-45 ms (el cruce de hilos espera turno) mientras que la CPU
pasa de ~2 a ~3,5 ms, y la calibración, que dura menos que un turno del planificador, no lo nota. El reloj se deja para lo que
mide un plazo de verdad (temporizadores, esperas), siempre con márgenes de ``escalar``.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import time
from collections.abc import Callable, Iterable

VARIABLE_FACTOR = "TUTELA2_PERF_FACTOR"
REFERENCIA_S = 0.0024
REPETICIONES_CALIBRACION = 5
VIGENCIA_S = 20.0

_PATRON = re.compile(r"(\d+)x*")
_medida: tuple[float, float] | None = None


def factor_entorno() -> float:
    crudo = os.environ.get(VARIABLE_FACTOR, "").strip()
    if not crudo:
        return 1.0
    try:
        factor = float(crudo)
    except ValueError:
        raise ValueError(f"{VARIABLE_FACTOR} debe ser un número positivo, no {crudo!r}") from None
    if not factor > 0 or factor == float("inf"):
        raise ValueError(f"{VARIABLE_FACTOR} debe ser un número positivo, no {crudo!r}")
    return factor


def carga_de_referencia() -> int:
    datos = {f"k{i}": [i, str(i) * 3, {"a": i, "b": "x" * (i % 7)}] for i in range(300)}
    for _ in range(4):
        datos = json.loads(json.dumps(datos))
    total = 0
    for i in range(6000):
        total += len(_PATRON.findall(f"{i}xx-{i * 3}"))
    return total + len(sorted(datos, key=lambda clave: len(datos[clave][1])))


def calibracion_s(repeticiones: int = REPETICIONES_CALIBRACION) -> float:
    """Lo que tarda ``carga_de_referencia`` en esta máquina ahora: la mejor de ``repeticiones``."""
    mejor = float("inf")
    for _ in range(repeticiones):
        inicio = time.perf_counter()
        carga_de_referencia()
        mejor = min(mejor, time.perf_counter() - inicio)
    return mejor


def lentitud() -> float:
    """Cuántas veces más lenta que la referencia es la máquina ahora, sin tope inferior ni el factor del entorno."""
    global _medida
    ahora = time.monotonic()
    if _medida is None or ahora - _medida[0] > VIGENCIA_S:
        _medida = (ahora, calibracion_s() / REFERENCIA_S)
    return _medida[1]


def escala() -> float:
    return max(1.0, lentitud()) * factor_entorno()


def escalar(base: float) -> float:
    return base * escala()


def mediana(muestras: Iterable[float]) -> float:
    return statistics.median(list(muestras))


def mejor_de(medir: Callable[[], float], limite: float, intentos: int = 3) -> float:
    """El menor de hasta ``intentos`` mediciones; para en cuanto una no pasa del ``limite``.

    ``medir`` debe dejar todo como lo encontró (caché incluida): si no, las repeticiones medirían otra cosa que la primera.
    """
    mejor = float("inf")
    for _ in range(intentos):
        mejor = min(mejor, medir())
        if mejor <= limite:
            break
    return mejor


def descripcion() -> str:
    lenta = lentitud()
    return (
        f"rendimiento: calibración {REFERENCIA_S * lenta * 1000:.2f} ms (referencia {REFERENCIA_S * 1000:.2f} ms), "
        f"escala {escala():.2f} ({VARIABLE_FACTOR}={factor_entorno():g})"
    )
