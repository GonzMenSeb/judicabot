"""Memoria y CPU que tiene el servidor, y cómo se reparten entre las lecturas con OCR.

El OCR es lo que más memoria usa: cada página en proceso ocupa un tesseract (unos 160 MiB con una página A4 a 300 dpi) más la
imagen renderizada en este proceso, y ambos crecen con los píxeles. Con un límite de memoria de contenedor (cgroup) basta una
lectura con varios trabajadores, o varios casos leyéndose a la vez, para que el sistema mate el proceso (OOM). Aquí se mide el
límite, se decide cuántas páginas pueden leerse a la vez y se reparte un presupuesto de memoria entre ellas, compartido por todos
los casos del proceso. Las constantes de costo salen de medir páginas sintéticas (ver el README, «Memoria y OCR»).
"""

from __future__ import annotations

import ctypes
import functools
import logging
import math
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("tutela2.recursos")

VARIABLE_TRABAJADORES = "TUTELA2_OCR_WORKERS"
MIB = 1 << 20
MAX_TRABAJADORES = 8
MAX_TRABAJADORES_AJUSTADO = 32
RESERVA_BASE = 512 * MIB
FRACCION_PRESUPUESTO = 0.8
COSTO_FIJO_PAGINA = 80 * MIB
BYTES_POR_PIXEL = 22
FRACCION_UNA_PAGINA = 0.7
PIXELES_PAGINA_TIPICA = 8_700_000
SIN_LIMITE_TRABAJADORES = 4
UMBRAL_MMAP = MIB
LIMITE_MINIMO_RECOMENDADO = 1024 * MIB

RAIZ_CGROUP = Path("/sys/fs/cgroup")
PROCESO_CGROUP = Path("/proc/self/cgroup")
MEMINFO = Path("/proc/meminfo")


@dataclass(frozen=True)
class Limite:
    bytes: int | None
    origen: str


@dataclass(frozen=True)
class PlanOcr:
    trabajadores: int
    origen: str
    presupuesto: int
    pixeles_max: int
    limite: Limite
    cpus: int
    aviso_variable: str | None = None


def _entero(ruta: Path) -> int | None:
    try:
        texto = ruta.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(texto) if texto.isascii() and texto.isdigit() else None


def _memoria_del_equipo() -> int | None:
    try:
        for linea in MEMINFO.read_text(encoding="utf-8").splitlines():
            if linea.startswith("MemTotal:"):
                return int(linea.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _carpetas_cgroup_v2() -> list[Path]:
    """La carpeta del cgroup de este proceso y sus ancestros hasta la raíz: el límite que manda es el menor de toda la cadena."""
    carpetas = [RAIZ_CGROUP]
    try:
        for linea in PROCESO_CGROUP.read_text(encoding="utf-8").splitlines():
            if linea.startswith("0::"):
                actual = RAIZ_CGROUP
                for parte in [p for p in linea[3:].strip("/").split("/") if p]:
                    actual = actual / parte
                    carpetas.append(actual)
    except OSError:
        pass
    return carpetas


def leer_limite_memoria() -> Limite:
    """El límite de memoria del contenedor (cgroup v2 o v1); sin límite o sin cgroup, la memoria del equipo."""
    total = _memoria_del_equipo()
    v2 = [v for c in _carpetas_cgroup_v2() if (v := _entero(c / "memory.max")) is not None and v > 0]
    if v2 and (total is None or min(v2) < total):
        return Limite(min(v2), "cgroup v2")
    v1 = _entero(RAIZ_CGROUP / "memory" / "memory.limit_in_bytes")
    if v1 and (total is None or v1 < total):
        return Limite(v1, "cgroup v1")
    if total:
        return Limite(total, "memoria del equipo, sin límite de contenedor")
    return Limite(None, "desconocido")


def _cuota_cpu() -> float | None:
    for carpeta in reversed(_carpetas_cgroup_v2()):
        try:
            cuota, periodo = (carpeta / "cpu.max").read_text(encoding="utf-8").split()[:2]
        except (OSError, ValueError):
            continue
        if cuota.isdigit() and periodo.isdigit() and int(periodo) > 0 and int(cuota) > 0:
            return int(cuota) / int(periodo)
    cuota, periodo = _entero(RAIZ_CGROUP / "cpu" / "cpu.cfs_quota_us"), _entero(RAIZ_CGROUP / "cpu" / "cpu.cfs_period_us")
    return cuota / periodo if cuota and periodo else None


def cpus_disponibles() -> int:
    """CPU que puede usar este proceso: las de su afinidad, recortadas por la cuota del contenedor si la tiene."""
    try:
        n = len(os.sched_getaffinity(0))
    except AttributeError:
        n = os.cpu_count() or 1
    cuota = _cuota_cpu()
    if cuota:
        n = min(n, math.ceil(cuota))
    return max(1, n)


def costo_pagina(pixeles: float) -> int:
    """Memoria (bytes) que ocupa leer con OCR una página de ``pixeles`` píxeles: su tesseract más la imagen en este proceso."""
    return int(COSTO_FIJO_PAGINA + BYTES_POR_PIXEL * pixeles)


def _trabajadores_pedidos() -> tuple[int | None, str | None]:
    crudo = os.environ.get(VARIABLE_TRABAJADORES, "").strip()
    if not crudo:
        return None, None
    if crudo.isascii() and crudo.isdigit() and 1 <= int(crudo) <= MAX_TRABAJADORES_AJUSTADO:
        return int(crudo), None
    return None, (
        f"{VARIABLE_TRABAJADORES}={crudo[:20]!r} no es un entero entre 1 y {MAX_TRABAJADORES_AJUSTADO}: se ignora y se calcula "
        "según la memoria y las CPU."
    )


def calcular_plan(limite: Limite, cpus: int, pedidos: int | None = None, aviso: str | None = None) -> PlanOcr:
    tipica = costo_pagina(PIXELES_PAGINA_TIPICA)
    if limite.bytes is None:
        presupuesto = SIN_LIMITE_TRABAJADORES * tipica
    else:
        presupuesto = max(int((limite.bytes - RESERVA_BASE) * FRACCION_PRESUPUESTO), int(tipica * 1.25))
    por_memoria = max(1, presupuesto // tipica)
    calculados = max(1, min(cpus, MAX_TRABAJADORES, por_memoria))
    trabajadores, origen = (pedidos, VARIABLE_TRABAJADORES) if pedidos else (calculados, "calculado")
    if pedidos:
        presupuesto = max(presupuesto, pedidos * tipica)
    mayor_costo = max(int(presupuesto * FRACCION_UNA_PAGINA), int(tipica * 1.2))
    pixeles_max = int((mayor_costo - COSTO_FIJO_PAGINA) / BYTES_POR_PIXEL)
    return PlanOcr(trabajadores, origen, presupuesto, pixeles_max, limite, cpus, aviso)


@functools.cache
def plan_ocr() -> PlanOcr:
    pedidos, aviso = _trabajadores_pedidos()
    return calcular_plan(leer_limite_memoria(), cpus_disponibles(), pedidos, aviso)


def reiniciar_plan() -> None:
    plan_ocr.cache_clear()


def describir_plan(plan: PlanOcr | None = None, tope_pixeles: int | None = None) -> list[tuple[int, str]]:
    """Las líneas del registro de arranque como (nivel, texto): lo detectado y lo elegido, sin datos del caso ni claves.

    ``tope_pixeles`` es el máximo absoluto por página de quien renderiza; el que se informa es el menor de los dos."""
    plan = plan or plan_ocr()
    pixeles = min(plan.pixeles_max, tope_pixeles) if tope_pixeles else plan.pixeles_max
    limite = f"{plan.limite.bytes / MIB:.0f} MiB ({plan.limite.origen})" if plan.limite.bytes else plan.limite.origen
    lineas = [
        (
            logging.INFO,
            f"Memoria: límite {limite}; CPU disponibles: {plan.cpus}. OCR: {plan.trabajadores} "
            f"{'trabajador' if plan.trabajadores == 1 else 'trabajadores'} a la vez ({plan.origen}), compartidos por todos los casos; "
            f"presupuesto de memoria {plan.presupuesto // MIB} MiB, hasta {pixeles / 1e6:.0f} millones de píxeles por página. "
            f"Se puede fijar el número con {VARIABLE_TRABAJADORES}.",
        )
    ]
    if plan.aviso_variable:
        lineas.append((logging.WARNING, plan.aviso_variable))
    if plan.limite.bytes is not None and plan.limite.bytes < LIMITE_MINIMO_RECOMENDADO:
        lineas.append(
            (
                logging.WARNING,
                f"El límite de memoria ({plan.limite.bytes / MIB:.0f} MiB) es menor que 1 GiB: el OCR de expedientes escaneados puede "
                "quedarse sin memoria y el sistema cortar el servidor. Suba el límite del contenedor.",
            )
        )
    return lineas


def registrar_plan(plan: PlanOcr | None = None, tope_pixeles: int | None = None) -> None:
    for nivel, texto in describir_plan(plan, tope_pixeles):
        log.log(nivel, texto)


class Presupuesto:
    """Reparte el presupuesto de memoria del OCR entre las páginas en proceso de todos los casos.

    Una página entra cuando cabe; una sola página que por sí sola pasara del total entra igual cuando no hay otra en proceso,
    así que nada se queda esperando para siempre."""

    def __init__(self) -> None:
        self._condicion = threading.Condition()
        self._usado = 0

    @contextmanager
    def reservar(self, costo: int) -> Iterator[None]:
        with self._condicion:
            self._condicion.wait_for(lambda: self._usado == 0 or self._usado + costo <= plan_ocr().presupuesto)
            self._usado += costo
        try:
            yield
        finally:
            with self._condicion:
                self._usado -= costo
                self._condicion.notify_all()

    @property
    def usado(self) -> int:
        with self._condicion:
            return self._usado


PRESUPUESTO_OCR = Presupuesto()


@functools.cache
def _libc() -> ctypes.CDLL | None:
    try:
        return ctypes.CDLL("libc.so.6")
    except OSError:
        return None


_M_MMAP_THRESHOLD = -3
_malloc_ajustado = False
_candado_malloc = threading.Lock()


def evitar_fragmentacion() -> bool:
    """Fija el umbral de mmap de glibc en 1 MiB: las imágenes de las páginas (decenas de MiB) vuelven al sistema al liberarse.

    Con el umbral dinámico de glibc, tras liberar la primera imagen grande las siguientes salen del montón de cada hilo y ese
    espacio queda retenido en el proceso (medido: hasta 1 GiB de RSS en una lectura de 12 páginas A4 con 6 trabajadores)."""
    global _malloc_ajustado
    with _candado_malloc:
        if _malloc_ajustado:
            return True
        libc = _libc()
        if libc is None or not hasattr(libc, "mallopt"):
            return False
        _malloc_ajustado = bool(libc.mallopt(_M_MMAP_THRESHOLD, UMBRAL_MMAP))
        return _malloc_ajustado


def devolver_memoria() -> None:
    libc = _libc()
    if libc is not None and hasattr(libc, "malloc_trim"):
        libc.malloc_trim(0)


def uso_de_memoria() -> str:
    """«proceso 210 MiB; contenedor 380 MiB de 2048 MiB (pico 1190 MiB)» para el registro; vacío si el sistema no lo da."""
    partes = []
    try:
        for linea in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if linea.startswith("VmRSS:"):
                partes.append(f"proceso {int(linea.split()[1]) // 1024} MiB")
    except (OSError, ValueError):
        pass
    carpeta = _carpetas_cgroup_v2()[-1]
    actual, pico = _entero(carpeta / "memory.current"), _entero(carpeta / "memory.peak")
    if actual is not None:
        limite = leer_limite_memoria().bytes
        partes.append(
            f"contenedor {actual // MIB} MiB"
            + (f" de {limite // MIB} MiB" if limite else "")
            + (f" (pico {pico // MIB} MiB)" if pico else "")
        )
    return "; ".join(partes)
