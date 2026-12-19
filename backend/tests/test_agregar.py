from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import pytest
from test_server import _entorno_intacto, _subir, api, caso, cliente  # noqa: F401

from tutela2 import agregar, descarte, papelera, resumen_caso, server


def _raiz(tmp_path: Path) -> Path:
    return tmp_path / "casos"


def _insumos(tmp_path: Path, caso_id: str) -> Path:
    return _raiz(tmp_path) / caso_id / "insumos"


def _agregar(cliente, caso_id: str, archivos: dict[str, bytes]):
    files = [("files", (ruta, contenido, "application/pdf")) for ruta, contenido in archivos.items()]
    return cliente.post(f"/api/casos/{caso_id}/insumos", files=files)


def _foto(raiz: Path) -> dict[str, tuple]:
    """Todo lo que hay bajo ``raiz`` sin seguir enlaces: ruta → (tipo, contenido o destino)."""
    foto: dict[str, tuple] = {}
    for carpeta, subcarpetas, nombres in os.walk(raiz, followlinks=False):
        subcarpetas[:] = [s for s in subcarpetas if s != agregar.CARPETA or Path(carpeta, s).is_symlink()]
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


def _sin_pasos(tmp_path: Path) -> bool:
    base = _raiz(tmp_path) / agregar.CARPETA
    return not base.exists() or list(base.iterdir()) == []


def test_agrega_archivos_nuevos_al_caso(cliente, caso, tmp_path):
    r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b", "C01Principal/c.pdf": b"%PDF-c"})
    assert r.status_code == 200
    assert r.json() == {"id": caso, "agregados": 2, "repetidos": 0, "n_insumos": 3, "sin_leer": 2}
    insumos = _insumos(tmp_path, caso)
    assert (insumos / "b.pdf").read_bytes() == b"%PDF-b"
    assert (insumos / "C01Principal" / "c.pdf").read_bytes() == b"%PDF-c"
    assert (insumos / "01PrimeraInstancia" / "a.pdf").read_bytes() == b"%PDF-a"
    assert sorted(agregar.pendientes(_raiz(tmp_path) / caso)) == ["C01Principal/c.pdf", "b.pdf"]
    assert _sin_pasos(tmp_path)


def test_el_resumen_del_caso_cuenta_los_archivos_agregados(cliente, caso, tmp_path):
    assert cliente.get(f"/api/casos/{caso}/resumen").json()["n_insumos"] == 1
    assert _agregar(cliente, caso, {"C01Principal/sub/b.pdf": b"%PDF-b"}).status_code == 200
    assert cliente.get(f"/api/casos/{caso}/resumen").json()["n_insumos"] == 2
    assert [c for c in cliente.get("/api/casos").json() if c["id"] == caso][0]["n_insumos"] == 2


def test_volver_a_subir_la_misma_carpeta_solo_agrega_lo_nuevo(cliente, caso, tmp_path):
    original = {"Raiz/01PrimeraInstancia/a.pdf": b"%PDF-a"}
    r = _agregar(cliente, caso, {**original, "Raiz/01PrimeraInstancia/b.pdf": b"%PDF-b"})
    assert r.json()["agregados"] == 1 and r.json()["repetidos"] == 1
    assert sorted(p.name for p in (_insumos(tmp_path, caso) / "01PrimeraInstancia").iterdir()) == ["a.pdf", "b.pdf"]
    r = _agregar(cliente, caso, {**original, "Raiz/01PrimeraInstancia/b.pdf": b"%PDF-b"})
    assert r.status_code == 200
    assert r.json() == {"id": caso, "agregados": 0, "repetidos": 2, "n_insumos": 2, "sin_leer": 1}


def test_un_archivo_ya_guardado_en_otra_ruta_no_se_duplica(cliente, caso, tmp_path):
    r = _agregar(cliente, caso, {"a.pdf": b"%PDF-a", "b.pdf": b"%PDF-b"})
    assert r.json()["agregados"] == 1 and r.json()["repetidos"] == 1
    assert not (_insumos(tmp_path, caso) / "a.pdf").exists()


def test_la_misma_ruta_con_otro_contenido_se_rechaza_sin_guardar_nada(cliente, caso, tmp_path):
    antes = _foto(_raiz(tmp_path))
    r = _agregar(cliente, caso, {"Raiz/01PrimeraInstancia/a.pdf": b"%PDF-OTRO", "Raiz/01PrimeraInstancia/b.pdf": b"%PDF-b"})
    assert r.status_code == 400
    assert "01PrimeraInstancia/a.pdf" in r.json()["detail"] and "no se reemplazan" in r.json()["detail"]
    assert _foto(_raiz(tmp_path)) == antes
    assert _sin_pasos(tmp_path)


def test_un_archivo_no_choca_con_una_carpeta_ni_al_reves(cliente, caso, tmp_path):
    antes = _foto(_raiz(tmp_path))
    assert _agregar(cliente, caso, {"01PrimeraInstancia": b"%PDF-x"}).status_code == 400
    assert _agregar(cliente, caso, {"01PrimeraInstancia/a.pdf/x.pdf": b"%PDF-x", "otro.pdf": b"%PDF-o"}).status_code == 400
    assert _foto(_raiz(tmp_path)) == antes


def test_dos_rutas_de_la_misma_subida_que_chocan_no_dejan_nada(cliente, caso, tmp_path):
    antes = _foto(_raiz(tmp_path))
    r = _agregar(cliente, caso, {"x": b"%PDF-1", "x/y.pdf": b"%PDF-2"})
    assert r.status_code == 400 and "choca" in r.json()["detail"]
    assert _foto(_raiz(tmp_path)) == antes
    assert agregar.pendientes(_raiz(tmp_path) / caso) == []


@pytest.mark.parametrize("nombres", [["foto.jpg"], ["leeme.rtf", "x.zip"], ["Caso/02SegundaInstancia/a.pdf", "Caso/02SegundaInstancia/b.pdf"]])
def test_sin_ningun_documento_legible_es_400(cliente, caso, tmp_path, nombres):
    antes = _foto(_raiz(tmp_path))
    r = _agregar(cliente, caso, {n: b"x" for n in nombres})
    assert r.status_code == 400
    assert _foto(_raiz(tmp_path)) == antes


def test_un_nombre_demasiado_largo_es_400(cliente, caso, tmp_path):
    antes = _foto(_raiz(tmp_path))
    assert _agregar(cliente, caso, {"é" * 200 + ".pdf": b"%PDF"}).status_code == 400
    assert _foto(_raiz(tmp_path)) == antes


@pytest.mark.parametrize("malo", ["x", "nada", ".papelera", "%2e%2e", ".subidas"])
def test_un_caso_inexistente_o_con_id_raro_es_404(cliente, caso, tmp_path, malo):
    antes = _foto(_raiz(tmp_path))
    r = _agregar(cliente, malo, {"b.pdf": b"%PDF-b"})
    assert r.status_code == 404 and r.json()["detail"] == "Caso no encontrado."
    assert _foto(_raiz(tmp_path)) == antes


def test_con_un_job_corriendo_es_409_y_no_se_guarda_nada(cliente, caso, api, tmp_path):
    api.soltar.clear()
    cliente.post(f"/api/casos/{caso}/run", json={"cmd": "nuevo"})
    try:
        antes = _foto(_raiz(tmp_path))
        r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b"})
        assert r.status_code == 409
        assert r.json()["detail"] == "Hay una ejecución en curso para este caso. Espere a que termine para agregar documentos."
        assert _foto(_raiz(tmp_path)) == antes
    finally:
        api.soltar.set()


def test_el_job_que_empieza_durante_la_subida_gana_y_no_se_guarda_nada(cliente, caso, api, tmp_path, monkeypatch):
    original = agregar.guardar

    def guardar_y_empezar_un_job(paso, archivos):
        subidas = original(paso, archivos)
        api.soltar.clear()
        assert cliente.post(f"/api/casos/{caso}/run", json={"cmd": "nuevo"}).status_code == 200
        return subidas

    monkeypatch.setattr(agregar, "guardar", guardar_y_empezar_un_job)
    antes = _foto(_raiz(tmp_path))
    try:
        r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b"})
        assert r.status_code == 409
        assert _foto(_raiz(tmp_path)) == antes
        assert _sin_pasos(tmp_path)
    finally:
        api.soltar.set()


@pytest.mark.parametrize(
    "marca",
    [("decision.json", b"{}"), ("salidas/trabajo/previo.docx", b"docx"), ("salidas/por_radicar/fallo.docx", b"docx")],
    ids=["decision", "borrador", "fallo"],
)
def test_con_la_redaccion_iniciada_es_409_y_no_se_guarda_nada(cliente, caso, tmp_path, marca):
    ruta, contenido = marca
    destino = _raiz(tmp_path) / caso / ruta
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(contenido)
    antes = _foto(_raiz(tmp_path))
    r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b"})
    assert r.status_code == 409
    assert "ya inició" in r.json()["detail"] and "caso nuevo" in r.json()["detail"]
    assert _foto(_raiz(tmp_path)) == antes


def test_la_redaccion_que_inicia_durante_la_subida_gana(cliente, caso, tmp_path, monkeypatch):
    original = agregar.guardar

    def guardar_e_iniciar(paso, archivos):
        subidas = original(paso, archivos)
        (_raiz(tmp_path) / caso / "decision.json").write_text("{}", encoding="utf-8")
        return subidas

    monkeypatch.setattr(agregar, "guardar", guardar_e_iniciar)
    r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b"})
    assert r.status_code == 409
    assert not (_insumos(tmp_path, caso) / "b.pdf").exists()
    assert _sin_pasos(tmp_path)


@pytest.mark.parametrize("ruta", ["../fuera.pdf", "a/../../fuera.pdf", "/tmp/fuera.pdf", "..\\fuera.pdf", "a/..", "./", "a/../.."])
def test_una_ruta_que_sale_del_caso_es_400_y_no_toca_nada_fuera(cliente, caso, tmp_path, ruta):
    antes = _foto(tmp_path)
    r = _agregar(cliente, caso, {ruta: b"%PDF-x", "ok.pdf": b"%PDF-ok"})
    assert r.status_code == 400
    assert _foto(tmp_path) == antes
    assert _sin_pasos(tmp_path)


@pytest.mark.parametrize("ruta", ["C:\\fuera.pdf", "a\x00.pdf"])
def test_lo_que_el_transporte_deja_pasar_queda_dentro_de_insumos(cliente, caso, tmp_path, ruta):
    antes = _foto(tmp_path)
    r = _agregar(cliente, caso, {ruta: b"%PDF-x"})
    assert r.status_code in (200, 400)
    nuevos = set(_foto(tmp_path)) - set(antes)
    permitidos = (f"casos/{caso}/insumos/", f"casos/{caso}/{agregar.ARCHIVO}", f"casos/{caso}/.resumen.json")
    assert all(n.startswith(permitidos) for n in nuevos), nuevos
    assert not (tmp_path / "fuera.pdf").exists()


def test_dos_formas_de_la_misma_ruta_se_detectan_como_repetidas(cliente, caso, tmp_path):
    antes = _foto(tmp_path)
    r = cliente.post(
        f"/api/casos/{caso}/insumos",
        files=[("files", ("x/b.pdf", b"%PDF-1", "application/pdf")), ("files", ("x\\b.pdf", b"%PDF-2", "application/pdf"))],
    )
    assert r.status_code == 400 and "misma ruta" in r.json()["detail"]
    assert _foto(tmp_path) == antes


def test_no_escribe_a_traves_de_una_carpeta_que_es_un_enlace(cliente, caso, tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "secreto.txt").write_text("secreto", encoding="utf-8")
    (_insumos(tmp_path, caso) / "enlace").symlink_to(fuera, target_is_directory=True)
    antes = _foto(tmp_path)
    for ruta in ("enlace/b.pdf", "enlace/sub/b.pdf"):
        r = _agregar(cliente, caso, {ruta: b"%PDF-b", "otro.pdf": b"%PDF-o"})
        assert r.status_code == 400 and "enlace simbólico" in r.json()["detail"]
        assert _foto(tmp_path) == antes
    assert sorted(p.name for p in fuera.iterdir()) == ["secreto.txt"]


def test_no_escribe_a_traves_de_un_archivo_que_es_un_enlace(cliente, caso, tmp_path):
    fuera = tmp_path / "fuera.txt"
    fuera.write_text("secreto", encoding="utf-8")
    (_insumos(tmp_path, caso) / "enlace.pdf").symlink_to(fuera)
    antes = _foto(tmp_path)
    r = _agregar(cliente, caso, {"enlace.pdf": b"%PDF-nuevo"})
    assert r.status_code == 400 and "enlace simbólico" in r.json()["detail"]
    assert fuera.read_text(encoding="utf-8") == "secreto"
    assert _foto(tmp_path) == antes


def test_un_enlace_roto_tampoco_se_sigue(cliente, caso, tmp_path):
    (_insumos(tmp_path, caso) / "roto.pdf").symlink_to(tmp_path / "no-existe.pdf")
    antes = _foto(tmp_path)
    assert _agregar(cliente, caso, {"roto.pdf": b"%PDF-x"}).status_code == 400
    assert _foto(tmp_path) == antes
    assert not (tmp_path / "no-existe.pdf").exists()


def test_un_enlace_a_otro_archivo_no_cuenta_como_repetido(cliente, caso, tmp_path):
    fuera = tmp_path / "fuera.pdf"
    fuera.write_bytes(b"%PDF-igual")
    (_insumos(tmp_path, caso) / "enlace.pdf").symlink_to(fuera)
    r = _agregar(cliente, caso, {"b.pdf": b"%PDF-igual"})
    assert r.status_code == 200 and r.json()["agregados"] == 1
    assert (_insumos(tmp_path, caso) / "b.pdf").read_bytes() == b"%PDF-igual"


def test_si_insumos_es_un_enlace_no_se_agrega_nada(cliente, caso, tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    insumos = _insumos(tmp_path, caso)
    for hijo in list(insumos.iterdir()):
        hijo.rename(fuera / hijo.name)
    insumos.rmdir()
    insumos.symlink_to(fuera, target_is_directory=True)
    antes = _foto(tmp_path)
    r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b"})
    assert r.status_code == 400 and "no es una carpeta normal" in r.json()["detail"]
    assert _foto(tmp_path) == antes


def test_un_caso_que_es_un_enlace_a_una_carpeta_de_fuera_es_404(cliente, caso, tmp_path):
    fuera = tmp_path / "fuera"
    (fuera / "insumos").mkdir(parents=True)
    (_raiz(tmp_path) / "intruso").symlink_to(fuera, target_is_directory=True)
    antes = _foto(tmp_path)
    r = _agregar(cliente, "intruso", {"b.pdf": b"%PDF-b"})
    assert r.status_code == 404
    assert _foto(tmp_path) == antes


def test_si_la_carpeta_de_paso_es_un_enlace_no_se_guarda_a_traves_de_ella(cliente, caso, tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (_raiz(tmp_path) / agregar.CARPETA).symlink_to(fuera, target_is_directory=True)
    antes = _foto(tmp_path)
    r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b"})
    assert r.status_code == 503 and "enlace simbólico" in r.json()["detail"]
    assert _foto(tmp_path) == antes
    assert list(fuera.iterdir()) == []


def test_un_fallo_a_mitad_de_mover_deja_el_caso_como_estaba(cliente, caso, tmp_path, monkeypatch):
    movidos = []
    original = os.rename

    def rename(origen, destino):
        if len(movidos) == 2:
            raise OSError(5, "fallo simulado")
        movidos.append(destino)
        return original(origen, destino)

    monkeypatch.setattr(agregar.os, "rename", rename)
    antes = _foto(_raiz(tmp_path))
    with pytest.raises(OSError, match="fallo simulado"):
        _agregar(cliente, caso, {"x/b.pdf": b"%PDF-b", "x/y/c.pdf": b"%PDF-c", "z/d.pdf": b"%PDF-d"})
    assert len(movidos) == 2
    assert _foto(_raiz(tmp_path)) == antes
    assert agregar.pendientes(_raiz(tmp_path) / caso) == []


def test_si_no_se_puede_anotar_lo_agregado_no_se_mueve_nada(cliente, caso, tmp_path, monkeypatch):
    def anotar(caso_dir, rutas):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(agregar, "_anotar", anotar)
    antes = _foto(_raiz(tmp_path))
    assert _agregar(cliente, caso, {"b.pdf": b"%PDF-b"}).status_code == 507
    assert _foto(_raiz(tmp_path)) == antes


def test_eliminar_el_caso_durante_la_subida_no_recrea_nada_ni_deja_restos(cliente, caso, tmp_path, monkeypatch):
    original = agregar.guardar

    def guardar_y_eliminar(paso, archivos):
        subidas = original(paso, archivos)
        papelera.mover(_raiz(tmp_path).resolve(), caso)
        return subidas

    monkeypatch.setattr(agregar, "guardar", guardar_y_eliminar)
    r = _agregar(cliente, caso, {"x/b.pdf": b"%PDF-b"})
    assert r.status_code == 404 and r.json()["detail"] == "Caso no encontrado."
    assert not (_raiz(tmp_path) / caso).exists()
    entrada = next((_raiz(tmp_path) / ".papelera").iterdir())
    assert [p.name for p in (entrada / "insumos").rglob("*") if p.is_file()] == ["a.pdf"]
    assert not any(p.name.startswith(".subida") for p in entrada.rglob("*"))
    assert _sin_pasos(tmp_path)


def test_los_pasos_de_subidas_viejas_se_limpian(cliente, caso, tmp_path):
    viejo = _raiz(tmp_path) / agregar.CARPETA / "viejo"
    viejo.mkdir(parents=True)
    (viejo / "0").write_bytes(b"x")
    hace_dos_dias = time.time() - 48 * 3600
    os.utime(viejo, (hace_dos_dias, hace_dos_dias))
    reciente = _raiz(tmp_path) / agregar.CARPETA / "reciente"
    reciente.mkdir()
    assert _agregar(cliente, caso, {"b.pdf": b"%PDF-b"}).status_code == 200
    assert not viejo.exists() and reciente.exists()


def test_la_carpeta_de_paso_no_cuenta_como_caso(cliente, caso, tmp_path):
    (_raiz(tmp_path) / agregar.CARPETA / "x").mkdir(parents=True)
    assert [c["id"] for c in cliente.get("/api/casos").json()] == [caso]
    assert cliente.get(f"/api/casos/{agregar.CARPETA}/resumen").status_code == 404


def test_el_contenido_se_compara_por_sha256_y_no_por_el_nombre(cliente, caso, tmp_path):
    contenido = b"%PDF-" + b"x" * 5000
    assert _agregar(cliente, caso, {"b.pdf": contenido}).json()["agregados"] == 1
    r = _agregar(cliente, caso, {"c.pdf": contenido, "d.pdf": contenido[:-1] + b"y"})
    assert r.json()["agregados"] == 1 and r.json()["repetidos"] == 1
    assert hashlib.sha256((_insumos(tmp_path, caso) / "d.pdf").read_bytes()).hexdigest() != hashlib.sha256(contenido).hexdigest()


def test_pendientes_ignora_lo_que_ya_no_existe_y_limpiar_las_borra(tmp_path):
    caso_dir = tmp_path / "caso"
    (caso_dir / "insumos").mkdir(parents=True)
    (caso_dir / "insumos" / "b.pdf").write_bytes(b"x")
    agregar._anotar(caso_dir, ["b.pdf", "fantasma.pdf"])
    assert agregar.pendientes(caso_dir) == ["b.pdf"]
    agregar.limpiar(caso_dir)
    assert agregar.pendientes(caso_dir) == []
    agregar.limpiar(caso_dir)


def test_una_lista_de_agregados_danada_no_rompe_el_caso(tmp_path):
    caso_dir = tmp_path / "caso"
    (caso_dir / "insumos").mkdir(parents=True)
    for texto in ("no es json", '{"rutas": "b.pdf"}', "[1, 2]", '{"rutas": [1, null]}'):
        (caso_dir / agregar.ARCHIVO).write_text(texto, encoding="utf-8")
        assert agregar.pendientes(caso_dir) == []


def test_el_aviso_dice_cuantos_y_cuales():
    assert agregar.aviso([]) is None
    assert agregar.aviso(["a.pdf"]).startswith("Hay 1 archivo agregado que la lectura del expediente no incluye («a.pdf»)")
    texto = agregar.aviso(["a.pdf", "b.pdf", "c.pdf", "d.pdf", "e.pdf"])
    assert texto.startswith("Hay 5 archivos agregados") and "«c.pdf» y 2 más" in texto and "antes de iniciar la redacción" in texto


def test_iniciar_con_archivos_agregados_sin_leer_es_422_y_no_crea_el_job(cliente, caso, api, tmp_path):
    assert _agregar(cliente, caso, {"b.pdf": b"%PDF-b"}).status_code == 200
    (_raiz(tmp_path) / caso / "caso.json").write_text("{}", encoding="utf-8")
    r = cliente.post(f"/api/casos/{caso}/run", json={"cmd": "iniciar"})
    assert r.status_code == 422
    assert r.json()["detail"]["codigo"] == "archivos_sin_leer" and "«b.pdf»" in r.json()["detail"]["mensaje"]
    assert server.JOBS == {} and api.llamadas == []


def test_nuevo_con_solo_agregados_llega_a_la_api(cliente, caso, api, monkeypatch):
    recibidos = []

    def nuevo(caso_dir, descartar=False, solo_agregados=False):
        recibidos.append((descartar, solo_agregados))
        return {"ok": True, "estado": "revision", "payload": None, "salidas": [], "resumen": {}, "error": None}

    monkeypatch.setattr(api.modulo, "nuevo", nuevo)
    job = cliente.post(f"/api/casos/{caso}/run", json={"cmd": "nuevo", "solo_agregados": True}).json()["job_id"]
    from test_server import _esperar

    assert _esperar(cliente, job)["estado"] == "terminado"
    assert recibidos == [(False, True)]


def test_la_papelera_conserva_la_lista_de_agregados_y_el_caso_eliminado_no_deja_pendientes(cliente, caso, tmp_path):
    assert _agregar(cliente, caso, {"b.pdf": b"%PDF-b"}).status_code == 200
    entrada = cliente.delete(f"/api/casos/{caso}").json()["papelera"]
    assert (_raiz(tmp_path) / ".papelera" / entrada / agregar.ARCHIVO).is_file()
    assert cliente.post(f"/api/papelera/{entrada}/restaurar").status_code == 200
    assert agregar.pendientes(_raiz(tmp_path) / caso) == ["b.pdf"]


def test_agregar_no_cambia_lo_que_el_caso_tenia_en_la_papelera_ni_otros_casos(cliente, caso, tmp_path):
    otro = _subir(cliente, "Otro", {"x/o.pdf": b"%PDF-o"}).json()["id"]
    (_raiz(tmp_path) / ".preferencias.json").write_text("{}", encoding="utf-8")
    antes = _foto(_raiz(tmp_path) / otro)
    prefs = (_raiz(tmp_path) / ".preferencias.json").read_bytes()
    assert _agregar(cliente, caso, {"b.pdf": b"%PDF-b"}).status_code == 200
    assert _foto(_raiz(tmp_path) / otro) == antes
    assert (_raiz(tmp_path) / ".preferencias.json").read_bytes() == prefs
    assert descarte.trabajo_previo(_raiz(tmp_path) / caso) == []
    assert resumen_caso.es_nombre_de_caso(caso)


def test_confirmar_sin_carpeta_de_insumos_no_la_recrea(tmp_path):
    caso_dir = tmp_path / "caso"
    caso_dir.mkdir()
    paso = agregar.preparar(tmp_path)
    subidas = agregar.guardar(paso, [(("b.pdf",), __import__("io").BytesIO(b"%PDF-b"))])
    with pytest.raises(agregar.ConflictoInsumos, match="no es una carpeta normal"):
        agregar.confirmar(caso_dir, subidas)
    assert list(caso_dir.iterdir()) == []
    agregar.descartar(paso)
    assert not paso.exists()


def test_una_copia_legible_de_lo_que_la_ingesta_ignora_si_se_agrega(cliente, tmp_path):
    caso = _subir(
        cliente, "Con segunda", {"Raiz/01PrimeraInstancia/a.pdf": b"%PDF-a", "Raiz/02SegundaInstancia/impugnacion.pdf": b"%PDF-imp", "Raiz/01PrimeraInstancia/foto.jpg": b"JPG-x"}
    ).json()["id"]
    r = _agregar(cliente, caso, {"impugnacion.pdf": b"%PDF-imp", "documento.pdf": b"JPG-x"})
    assert r.status_code == 200 and (r.json()["agregados"], r.json()["repetidos"]) == (2, 0)
    assert (_insumos(tmp_path, caso) / "impugnacion.pdf").read_bytes() == b"%PDF-imp"
    assert (_insumos(tmp_path, caso) / "02SegundaInstancia" / "impugnacion.pdf").is_file()
    r = _agregar(cliente, caso, {"otro.pdf": b"%PDF-a"})
    assert (r.json()["agregados"], r.json()["repetidos"]) == (0, 1)


def test_un_alias_de_otro_caso_no_recibe_archivos(cliente, caso, tmp_path):
    (_raiz(tmp_path) / "alias").symlink_to(_raiz(tmp_path) / caso, target_is_directory=True)
    antes = _foto(_raiz(tmp_path) / caso)
    r = _agregar(cliente, "alias", {"b.pdf": b"%PDF-b"})
    assert r.status_code == 404 and r.json()["detail"] == "Caso no encontrado."
    assert _foto(_raiz(tmp_path) / caso) == antes


def test_un_job_iniciado_por_un_alias_tambien_bloquea_agregar_al_caso_real(cliente, caso, api, tmp_path):
    (_raiz(tmp_path) / "alias").symlink_to(_raiz(tmp_path) / caso, target_is_directory=True)
    api.soltar.clear()
    assert cliente.post("/api/casos/alias/run", json={"cmd": "nuevo"}).status_code == 200
    try:
        antes = _foto(_raiz(tmp_path) / caso)
        r = _agregar(cliente, caso, {"b.pdf": b"%PDF-b"})
        assert r.status_code == 409 and "ejecución en curso" in r.json()["detail"]
        assert _foto(_raiz(tmp_path) / caso) == antes
    finally:
        api.soltar.set()
