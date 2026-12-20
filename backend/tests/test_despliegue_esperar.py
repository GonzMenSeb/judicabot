"""``infra/jenkins/wait-for-idle.sh``: el despliegue espera a los trabajos en curso hasta 3 minutos y sigue pase lo que pase.

Se prueba con un ``docker`` y un ``sleep`` falsos en el PATH: el primero contesta lo que diga el guion de la prueba, el segundo no espera.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "infra" / "jenkins" / "wait-for-idle.sh"


@pytest.fixture
def entorno(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    cuenta = tmp_path / "llamadas"
    guion = tmp_path / "respuestas"
    (bin_ / "docker").write_text(
        '#!/bin/bash\n'
        f'echo "$*" >> "{cuenta}"\n'
        f'n=$(wc -l < "{cuenta}")\n'
        f'linea=$(sed -n "${{n}}p" "{guion}")\n'
        '[ -z "$linea" ] && linea=$(tail -n 1 "' + str(guion) + '")\n'
        'case "$linea" in\n'
        '  FALLA) exit 1 ;;\n'
        '  *) printf "%s\\n" "$linea" ;;\n'
        'esac\n',
        encoding="utf-8",
    )
    (bin_ / "sleep").write_text(f'#!/bin/bash\necho "$1" >> "{tmp_path / "esperas"}"\n', encoding="utf-8")
    for f in bin_.iterdir():
        f.chmod(0o755)

    def correr(*respuestas: str, **extra: str) -> subprocess.CompletedProcess:
        guion.write_text("\n".join(respuestas) + "\n", encoding="utf-8")
        cuenta.write_text("", encoding="utf-8")
        env = {"PATH": f"{bin_}:/usr/bin:/bin", **extra}
        return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)

    def llamadas() -> list[str]:
        return [l for l in cuenta.read_text(encoding="utf-8").splitlines() if l]

    def esperas() -> list[str]:
        ruta = tmp_path / "esperas"
        return ruta.read_text(encoding="utf-8").split() if ruta.exists() else []

    correr.llamadas, correr.esperas = llamadas, esperas
    return correr


def test_sin_trabajos_sigue_de_inmediato_y_sin_ruido(entorno):
    r = entorno("0")
    assert r.returncode == 0 and r.stdout == "" and entorno.esperas() == []
    assert entorno.llamadas() == ["exec judicabot python -c import json, urllib.request as u; print(json.load(u.urlopen(\"http://127.0.0.1:8000/healthz?trabajos=1\", timeout=4)).get(\"trabajos_activos\", \"\"))"]


def test_espera_a_que_terminen_los_trabajos_y_sigue(entorno):
    r = entorno("2", "1", "0")
    assert r.returncode == 0
    assert entorno.esperas() == ["5", "5"] and len(entorno.llamadas()) == 3
    assert "Waiting for 2 running job(s)" in r.stdout and "Waiting for 1 running job(s)" in r.stdout
    assert "No jobs running after 10 s" in r.stdout


def test_si_no_terminan_sigue_a_los_tres_minutos_y_lo_avisa(entorno):
    r = entorno("3")
    assert r.returncode == 0
    assert len(entorno.esperas()) == 36 and "WARNING: 3 job(s) still running after 180 s" in r.stdout


def test_el_tope_y_el_paso_se_pueden_cambiar(entorno):
    r = entorno("1", WAIT_MAX_S="20", WAIT_STEP_S="10")
    assert r.returncode == 0 and entorno.esperas() == ["10", "10"] and "after 20 s" in r.stdout


@pytest.mark.parametrize("respuesta", ["", "FALLA", "nada", "-1"])
def test_si_no_puede_saberlo_no_retrasa_el_despliegue(entorno, respuesta):
    r = entorno(respuesta)
    assert r.returncode == 0 and entorno.esperas() == [] and len(entorno.llamadas()) == 1 and "Waiting" not in r.stdout
