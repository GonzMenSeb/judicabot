from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_server import _entorno_intacto, _subir, api, caso, cliente  # noqa: F401

from tutela2 import papelera


def _raiz(tmp_path: Path) -> Path:
    return tmp_path / "casos"


def _foto(raiz: Path) -> dict[str, tuple]:
    foto: dict[str, tuple] = {}
    for carpeta, subcarpetas, nombres in os.walk(raiz, followlinks=False):
        for nombre in [*subcarpetas, *nombres]:
            ruta = Path(carpeta, nombre)
            clave = ruta.relative_to(raiz).as_posix()
            if ruta.is_symlink():
                foto[clave] = ("enlace", os.readlink(ruta))
            elif ruta.is_dir():
                foto[clave] = ("carpeta", None)
            else:
                foto[clave] = ("archivo", ruta.read_bytes())
    return foto


@pytest.fixture
def fuera(tmp_path) -> Path:
    carpeta = tmp_path / "fuera"
    (carpeta / "sub").mkdir(parents=True)
    (carpeta / "secreto.txt").write_text("secreto", encoding="utf-8")
    (carpeta / "sub" / "otro.txt").write_text("otro", encoding="utf-8")
    return carpeta


def test_eliminar_solo_mueve_la_carpeta_de_ese_caso(cliente, caso, tmp_path):
    otro = _subir(cliente, "Otro caso", {"R/01PrimeraInstancia/o.pdf": b"%PDF-o"}).json()["id"]
    raiz = _raiz(tmp_path)
    (raiz / ".preferencias.json").write_text('{"modelo": "x"}', encoding="utf-8")
    (raiz / ".cache").mkdir()
    (raiz / ".cache" / "ocr.txt").write_text("cache", encoding="utf-8")
    fuera_de_casos = _foto(tmp_path / "casos")
    ajenos = {k: v for k, v in fuera_de_casos.items() if not k.startswith(f"{caso}/") and k != caso}
    assert cliente.delete(f"/api/casos/{caso}").status_code == 200
    despues = _foto(raiz)
    assert {k: v for k, v in despues.items() if not k.startswith(".papelera") and k != ".papelera"} == ajenos
    assert [c["id"] for c in cliente.get("/api/casos").json()] == [otro]


def test_un_enlace_dentro_del_caso_no_se_sigue_al_eliminar_y_viaja_como_enlace(cliente, caso, tmp_path, fuera):
    insumos = _raiz(tmp_path) / caso / "insumos"
    (insumos / "enlace-carpeta").symlink_to(fuera, target_is_directory=True)
    (insumos / "enlace-archivo.pdf").symlink_to(fuera / "secreto.txt")
    (insumos / "roto.pdf").symlink_to(tmp_path / "no-existe")
    antes = _foto(fuera)
    entrada = cliente.delete(f"/api/casos/{caso}").json()["papelera"]
    assert _foto(fuera) == antes
    movido = _raiz(tmp_path) / ".papelera" / entrada / "insumos"
    assert movido.joinpath("enlace-carpeta").is_symlink() and os.readlink(movido / "enlace-carpeta") == str(fuera)
    assert movido.joinpath("enlace-archivo.pdf").is_symlink() and movido.joinpath("roto.pdf").is_symlink()
    assert cliente.post(f"/api/papelera/{entrada}/restaurar").status_code == 200
    assert _foto(fuera) == antes


def test_purgar_una_entrada_vencida_con_enlaces_no_borra_lo_que_apuntan(tmp_path, fuera):
    raiz = tmp_path / "casos"
    vieja = papelera.carpeta(raiz) / papelera.nombre_entrada("viejo", datetime.now(timezone.utc) - timedelta(days=45))
    (vieja / "insumos").mkdir(parents=True)
    (vieja / "insumos" / "carpeta").symlink_to(fuera, target_is_directory=True)
    (vieja / "insumos" / "archivo.pdf").symlink_to(fuera / "secreto.txt")
    antes = _foto(fuera)
    assert papelera.purgar(raiz) == [vieja.name]
    assert not vieja.exists()
    assert _foto(fuera) == antes


def test_una_entrada_vencida_que_es_un_enlace_se_quita_sin_tocar_su_destino(tmp_path, fuera):
    raiz = tmp_path / "casos"
    carpeta = papelera.carpeta(raiz)
    carpeta.mkdir(parents=True)
    entrada = carpeta / papelera.nombre_entrada("viejo", datetime.now(timezone.utc) - timedelta(days=45))
    entrada.symlink_to(fuera, target_is_directory=True)
    antes = _foto(fuera)
    papelera.purgar(raiz)
    assert not entrada.is_symlink() and _foto(fuera) == antes


def test_un_caso_que_es_un_enlace_a_otro_caso_elimina_solo_el_enlace(cliente, caso, tmp_path):
    (_raiz(tmp_path) / "alias").symlink_to(_raiz(tmp_path) / caso, target_is_directory=True)
    antes = _foto(_raiz(tmp_path) / caso)
    r = cliente.delete("/api/casos/alias")
    assert r.status_code == 200
    assert _foto(_raiz(tmp_path) / caso) == antes
    assert not (_raiz(tmp_path) / "alias").exists() and not (_raiz(tmp_path) / "alias").is_symlink()
    assert [c["id"] for c in cliente.get("/api/casos").json()] == [caso]


def test_un_caso_que_es_un_enlace_a_una_carpeta_de_fuera_no_se_puede_eliminar(cliente, caso, tmp_path, fuera):
    (_raiz(tmp_path) / "intruso").symlink_to(fuera, target_is_directory=True)
    antes = _foto(fuera)
    r = cliente.delete("/api/casos/intruso")
    assert r.status_code == 404 and r.json()["detail"] == "Caso no encontrado."
    assert _foto(fuera) == antes
    assert (_raiz(tmp_path) / "intruso").is_symlink() and (_raiz(tmp_path) / caso).is_dir()


@pytest.mark.parametrize(
    "malo",
    ["..", "%2e%2e", "...", "%2e%2e%2f%2e%2e", "..%2f..%2ffuera", "caso-uno%2f..%2f..", "%2fetc", "caso-uno%00", ".papelera", ".subidas", ".cache", "lost+found"],
)
def test_ningun_id_raro_elimina_algo_fuera_de_un_caso(cliente, caso, tmp_path, fuera, malo):
    antes = _foto(tmp_path)
    r = cliente.delete(f"/api/casos/{malo}")
    assert r.status_code in (404, 405)
    assert _foto(tmp_path) == antes


def test_el_id_de_una_entrada_de_la_papelera_no_sirve_para_eliminar_ni_restaurar_fuera(cliente, caso, tmp_path, fuera):
    entrada = cliente.delete(f"/api/casos/{caso}").json()["papelera"]
    antes = _foto(tmp_path)
    for malo in (f"{entrada}%2f..%2f..%2ffuera", f"..%2f{entrada}", f"{entrada}/..", "%2e%2e%2ffuera%2fsub@20261117T150000000000Z"):
        assert cliente.post(f"/api/papelera/{malo}/restaurar").status_code == 404
    assert _foto(tmp_path) == antes


def test_si_la_papelera_es_un_enlace_no_se_mueve_ningun_caso_a_traves_de_el(cliente, caso, tmp_path, fuera):
    (_raiz(tmp_path) / ".papelera").symlink_to(fuera, target_is_directory=True)
    antes_fuera, antes = _foto(fuera), _foto(_raiz(tmp_path))
    r = cliente.delete(f"/api/casos/{caso}")
    assert r.status_code == 503 and "enlace simbólico" in r.json()["detail"]
    assert _foto(fuera) == antes_fuera and _foto(_raiz(tmp_path)) == antes
    assert (_raiz(tmp_path) / caso / "insumos").is_dir()


def test_si_la_papelera_es_un_enlace_no_se_restaura_ni_se_purga_a_traves_de_el(cliente, caso, tmp_path, fuera):
    entrada = papelera.nombre_entrada("de-fuera", datetime.now(timezone.utc) - timedelta(days=45))
    (fuera / entrada).mkdir()
    (fuera / entrada / "insumos").mkdir()
    reciente = papelera.nombre_entrada("reciente")
    (fuera / reciente).mkdir()
    (_raiz(tmp_path) / ".papelera").symlink_to(fuera, target_is_directory=True)
    antes = _foto(fuera)
    assert cliente.post(f"/api/papelera/{reciente}/restaurar").status_code == 404
    assert papelera.purgar(_raiz(tmp_path)) == []
    assert _foto(fuera) == antes
    assert not (_raiz(tmp_path) / "reciente").exists()


def test_la_copia_de_seguridad_tampoco_sale_de_la_papelera_si_es_un_enlace(caso, tmp_path, fuera):
    from tutela2 import descarte

    (_raiz(tmp_path) / ".papelera").symlink_to(fuera, target_is_directory=True)
    antes = _foto(fuera)
    with pytest.raises(descarte.ErrorRespaldo, match="enlace simbólico"):
        descarte.respaldar(_raiz(tmp_path) / caso)
    assert _foto(fuera) == antes
