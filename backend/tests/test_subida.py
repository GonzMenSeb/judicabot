from __future__ import annotations

import errno
import json
from datetime import datetime
from pathlib import Path

import pytest
from test_server import _entorno_intacto, _envelope, _subir, api, cliente  # noqa: F401

from tutela2 import ingest, resumen_caso, rutas_casos, server

REGLAS = json.loads((Path(__file__).parent / "fixtures" / "subida_reglas.json").read_text(encoding="utf-8"))


def _pipeline(nombres: list[str]) -> tuple[str | None, ingest.RutasClasificadas]:
    """Lo que hace POST /api/casos con los nombres de archivo antes de guardar nada: quitar ocultos y la carpeta raíz, y clasificar."""
    rutas = [r for r in map(server.sanear_ruta, nombres) if not server.es_oculta(r)]
    finales = server.quitar_carpeta_raiz(rutas)
    raiz = rutas[0][0] if len(finales[0]) != len(rutas[0]) else None
    return raiz, ingest.clasificar_rutas(finales)


@pytest.mark.parametrize("caso", REGLAS, ids=[c["nombre"] for c in REGLAS])
def test_las_reglas_de_la_subida_son_las_del_fixture_que_tambien_cumple_el_frontend(caso):
    raiz, clasificadas = _pipeline(caso["rutas"])
    assert raiz == caso["raiz"]
    assert ["/".join(r) for r in clasificadas.leidos] == caso["leidos"]
    assert ["/".join(r) for r in clasificadas.omitidos] == caso["omitidos"]
    assert clasificadas.ignorados == caso["ignorados"]


def test_recolectar_lee_el_disco_con_las_mismas_reglas(tmp_path):
    for caso in REGLAS:
        base = tmp_path / "insumos"
        raiz, _ = _pipeline(caso["rutas"])
        rutas = [r for r in map(server.sanear_ruta, caso["rutas"]) if not server.es_oculta(r)]
        for ruta in server.quitar_carpeta_raiz(rutas):
            destino = base.joinpath(*ruta)
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(b"x")
        archivos, alertas, ignorados = ingest._recolectar(base)
        assert [a.relative_to(base).as_posix() for a in archivos] == caso["leidos"]
        assert [a.split(": formato no soportado")[0] for a in alertas] == caso["omitidos"]
        assert ignorados == caso["ignorados"]
        import shutil

        shutil.rmtree(base)


def _post(cliente, nombres, nombre="x", contenido=b"%PDF"):
    files = [("files", (n, contenido, "application/octet-stream")) for n in nombres]
    return cliente.post("/api/casos", data={"nombre": nombre}, files=files)


def _sin_casos(cliente) -> bool:
    raiz = server.casos_dir()
    return not raiz.exists() or [p for p in raiz.iterdir() if not p.name.startswith(".")] == []


@pytest.mark.parametrize(
    "nombres",
    [
        ["zipdir/Tutela 2026-00412.zip"],
        ["sinpdf/leeme.rtf", "sinpdf/foto.jpg", "sinpdf/escrito.doc"],
        ["Caso/02SegundaInstancia/a.pdf"],
    ],
)
def test_una_subida_sin_ningun_documento_legible_es_400_y_no_crea_el_caso(cliente, nombres):
    r = _post(cliente, nombres)
    assert r.status_code == 400
    assert "ningún documento que el sistema pueda leer" in r.json()["detail"] or "carpetas de segunda instancia" in r.json()["detail"]
    assert _sin_casos(cliente)


def test_el_aviso_del_zip_dice_que_hay_que_descomprimirlo(cliente):
    detalle = _post(cliente, ["zipdir/a.zip"]).json()["detail"]
    assert ".zip" in detalle and "descomprímalo" in detalle and "01PrimeraInstancia" in detalle


def test_solo_segunda_instancia_lo_dice_con_la_carpeta(cliente):
    detalle = _post(cliente, ["Caso/02SegundaInstancia/a.pdf", "Caso/02SegundaInstancia/b.pdf"]).json()["detail"]
    assert "02SegundaInstancia" in detalle and "no se leen" in detalle


def test_un_zip_junto_a_un_pdf_se_acepta_y_el_zip_queda_en_las_alertas_de_la_ingesta(cliente):
    r = _post(cliente, ["Exp/Tutela.zip", "Exp/001.pdf"])
    assert r.status_code == 200 and r.json()["n_insumos"] == 2


def test_un_nombre_de_caso_demasiado_largo_es_400_sin_traceback(cliente):
    r = _post(cliente, ["R/a.pdf"], nombre="N" * (rutas_casos.MAX_NOMBRE_CASO + 1))
    assert r.status_code == 400
    assert r.json()["detail"] == f"El nombre del caso es demasiado largo ({rutas_casos.MAX_NOMBRE_CASO + 1} caracteres): use hasta {rutas_casos.MAX_NOMBRE_CASO}."
    assert _sin_casos(cliente)


def test_el_nombre_con_el_maximo_de_caracteres_se_acepta_y_el_id_se_acorta(cliente):
    nombre = "Tutela de MARTA INÉS QUINTERO BEDOYA " * 10
    nombre = nombre[: rutas_casos.MAX_NOMBRE_CASO]
    r = _post(cliente, ["R/a.pdf"], nombre=nombre)
    assert r.status_code == 200
    assert len(r.json()["id"]) <= server.MAX_SLUG
    [caso] = cliente.get("/api/casos").json()
    assert caso["nombre"] == nombre


def test_dos_nombres_largos_iguales_siguen_dando_ids_distintos(cliente):
    nombre = "x" * rutas_casos.MAX_NOMBRE_CASO
    a = _post(cliente, ["R/a.pdf"], nombre=nombre).json()["id"]
    b = _post(cliente, ["R/a.pdf"], nombre=nombre).json()["id"]
    assert a != b and len(b) <= server.MAX_SLUG + 3


def test_la_carpeta_raiz_con_nombre_largo_da_un_nombre_de_caso_acortado(cliente):
    raiz = "Carpeta " + "z" * 200
    r = _post(cliente, [f"{raiz}/a.pdf"], nombre="")
    assert r.status_code == 200
    [caso] = cliente.get("/api/casos").json()
    assert caso["nombre"] == raiz[: rutas_casos.MAX_NOMBRE_CASO].strip()


def test_un_nombre_de_archivo_de_mas_de_255_bytes_es_400_y_cuenta_bytes_no_letras(cliente):
    largo = "ñ" * 128 + ".pdf"
    assert len(largo) < 255 < len(largo.encode())
    r = _post(cliente, [f"R/{largo}"])
    assert r.status_code == 400 and "255 bytes" in r.json()["detail"] and "ñññ" in r.json()["detail"]
    assert _sin_casos(cliente)


def test_una_ruta_que_el_disco_no_guarda_por_larga_es_400_y_limpia(cliente, monkeypatch):
    def demasiado_larga(origen, destino, *args):
        raise OSError(errno.ENAMETOOLONG, "File name too long", "x")

    monkeypatch.setattr(rutas_casos.shutil, "copyfileobj", demasiado_larga)
    r = _post(cliente, ["R/carpeta/a.pdf"])
    assert r.status_code == 400 and "R/carpeta/a.pdf".replace("R/", "") in r.json()["detail"] and "demasiado larga" in r.json()["detail"]
    assert _sin_casos(cliente)


def test_mas_de_mil_archivos_es_400_en_espanol(cliente):
    files = [("files", (f"R/f{i}.txt", b"x", "text/plain")) for i in range(rutas_casos.MAX_ARCHIVOS + 1)]
    r = cliente.post("/api/casos", data={"nombre": "mil"}, files=files)
    assert r.status_code == 400
    detalle = r.json()["detail"]
    assert detalle.startswith("Son demasiados archivos: se admiten hasta 1000 por caso.")
    assert "Too many" not in detalle
    assert _sin_casos(cliente)


def test_mil_archivos_justos_se_aceptan(cliente):
    files = [("files", (f"R/f{i}.txt", b"x", "text/plain")) for i in range(rutas_casos.MAX_ARCHIVOS)]
    r = cliente.post("/api/casos", data={}, files=files)
    assert r.status_code == 200 and r.json()["n_insumos"] == rutas_casos.MAX_ARCHIVOS


@pytest.mark.parametrize(
    "ingles, espanol",
    [
        ("Too many fields. Maximum number of fields is 1000.", "Son demasiados archivos"),
        ("Field exceeded maximum size of 1024KB.", "Un dato del formulario pasa de 1024 KB"),
        ("Part exceeded maximum size of 1024KB.", "Un dato del formulario pasa de 1024 KB"),
        ("Invalid multipart data.", "La subida llegó incompleta o dañada"),
        ("Missing boundary in multipart.", "La subida llegó incompleta o dañada"),
        ('The Content-Disposition header field "name" must be provided.', "La subida llegó incompleta o dañada"),
    ],
)
def test_los_errores_del_formulario_de_starlette_salen_en_espanol(ingles, espanol):
    assert server._en_espanol(ingles).startswith(espanol)


def test_un_detalle_que_no_es_de_starlette_no_se_toca():
    assert server._en_espanol("Caso no encontrado.") == "Caso no encontrado."
    assert server._en_espanol({"mensaje": "x"}) == {"mensaje": "x"}


def _con_radicado(api, radicados: dict[str, str | None]):
    """El estado de cada caso trae el radicado que diga ``radicados`` según el id de la carpeta."""

    def estado(caso_dir):
        cui = radicados.get(Path(caso_dir).name)
        return _envelope("revision", resumen={"metadatos": {"cui_2a": cui} if cui else {}})

    api.modulo.estado = estado


def _ids_repetidos(cliente) -> dict[str, list[str]]:
    return {c["id"]: [o["id"] for o in c["mismo_radicado"]] for c in cliente.get("/api/casos").json()}


def test_dos_casos_con_el_mismo_radicado_se_avisan_el_uno_al_otro(cliente, api):
    _con_radicado(api, {"uno": "05001408800920260041201", "uno-2": "05001-40-88-009-2026-00412-01", "otro": "05001408800920260099900", "sin-radicado": None})
    for nombre in ("Uno", "Uno", "Otro", "Sin radicado"):
        assert _subir(cliente, nombre, {"R/a.pdf": b"%PDF"}).status_code == 200
    assert _ids_repetidos(cliente) == {"otro": [], "sin-radicado": [], "uno": ["uno-2"], "uno-2": ["uno"]}
    [dos] = [c for c in cliente.get("/api/casos").json() if c["id"] == "uno-2"]
    [uno] = dos["mismo_radicado"]
    assert (uno["id"], uno["nombre"]) == ("uno", "Uno")
    assert datetime.fromisoformat(uno["creado"]) and datetime.fromisoformat(uno["actualizado"])
    [original] = [c for c in cliente.get("/api/casos").json() if c["id"] == "uno"]
    assert (uno["creado"], uno["actualizado"]) == (original["creado"], original["actualizado"])


def test_el_resumen_de_un_caso_trae_los_repetidos_sin_listar_los_demas(cliente, api):
    _con_radicado(api, {"uno": "05001408800920260041201", "uno-2": "05001408800920260041201", "otro": "05001408800920260099900"})
    for nombre in ("Uno", "Uno", "Otro"):
        _subir(cliente, nombre, {"R/a.pdf": b"%PDF"})
    [otro] = cliente.get("/api/casos/uno/resumen").json()["mismo_radicado"]
    assert (otro["id"], otro["nombre"]) == ("uno-2", "Uno")
    assert datetime.fromisoformat(otro["creado"]) and datetime.fromisoformat(otro["actualizado"])
    assert cliente.get("/api/casos/otro/resumen").json()["mismo_radicado"] == []


def test_un_caso_eliminado_deja_de_contar_como_repetido(cliente, api):
    _con_radicado(api, {"uno": "05001408800920260041201", "uno-2": "05001408800920260041201"})
    for nombre in ("Uno", "Uno"):
        _subir(cliente, nombre, {"R/a.pdf": b"%PDF"})
    assert cliente.delete("/api/casos/uno-2").status_code == 200
    assert _ids_repetidos(cliente) == {"uno": []}
    assert cliente.get("/api/casos/uno/resumen").json()["mismo_radicado"] == []


def test_el_aviso_de_repetido_no_se_guarda_en_el_resumen_cacheado(cliente, api, tmp_path):
    _con_radicado(api, {"uno": "05001408800920260041201", "uno-2": "05001408800920260041201"})
    for nombre in ("Uno", "Uno"):
        _subir(cliente, nombre, {"R/a.pdf": b"%PDF"})
    cliente.get("/api/casos")
    guardado = json.loads((tmp_path / "casos" / "uno" / ".resumen.json").read_text(encoding="utf-8"))
    assert "mismo_radicado" not in guardado["datos"]
    assert set(guardado["datos"]) == resumen_caso.CLAVES


def _previa(cliente, archivos: dict[str, int], nombre: str | None = None):
    cuerpo = {"nombre": nombre, "archivos": [{"ruta": r, "tam": t} for r, t in archivos.items()]}
    return cliente.post("/api/casos/repetidos", json=cuerpo)


def test_subir_la_misma_carpeta_otra_vez_avisa_de_los_mismos_archivos(cliente):
    caso = _subir(cliente, "Tutela 1", {"Raiz/01PrimeraInstancia/a.pdf": b"%PDF-a", "Raiz/01PrimeraInstancia/b.pdf": b"%PDF-bb"}).json()["id"]
    r = _previa(cliente, {"Otra/01PrimeraInstancia/a.pdf": 6, "Otra/01PrimeraInstancia/b.pdf": 7})
    assert r.status_code == 200
    assert r.json() == {"repetidos": [{"id": caso, "nombre": "Tutela 1", "motivo": "archivos"}]}


def test_el_aviso_de_archivos_repetidos_no_depende_de_la_carpeta_raiz_ni_de_los_ocultos(cliente):
    caso = _subir(cliente, "Uno", {"A/x.pdf": b"%PDF"}).json()["id"]
    sin_raiz = _previa(cliente, {"x.pdf": 4, ".DS_Store": 10}).json()["repetidos"]
    assert [(r["id"], r["motivo"]) for r in sin_raiz] == [(caso, "archivos")]


def test_con_otro_tamano_o_otro_archivo_no_hay_aviso_de_archivos(cliente):
    _subir(cliente, "Uno", {"Raiz/a.pdf": b"%PDF-a", "Raiz/b.pdf": b"%PDF-b"})
    assert _previa(cliente, {"Raiz/a.pdf": 6, "Raiz/b.pdf": 99}).json() == {"repetidos": []}
    assert _previa(cliente, {"Raiz/a.pdf": 6}).json() == {"repetidos": []}
    assert _previa(cliente, {"Raiz/a.pdf": 6, "Raiz/b.pdf": 6, "Raiz/c.pdf": 6}).json() == {"repetidos": []}


def test_el_mismo_nombre_escrito_avisa_aunque_sean_otros_archivos(cliente):
    caso = _subir(cliente, "Tutela de Marta", {"R/a.pdf": b"%PDF"}).json()["id"]
    r = _previa(cliente, {"R/z.pdf": 1}, nombre="  tutela   DE marta ")
    assert r.json() == {"repetidos": [{"id": caso, "nombre": "Tutela de Marta", "motivo": "nombre"}]}
    assert _previa(cliente, {"R/z.pdf": 1}, nombre="Otra tutela").json() == {"repetidos": []}
    assert _previa(cliente, {"R/z.pdf": 1}).json() == {"repetidos": []}


def test_los_mismos_archivos_van_antes_que_el_mismo_nombre(cliente):
    por_nombre = _subir(cliente, "Igual", {"R/z.pdf": b"zz"}).json()["id"]
    por_archivos = _subir(cliente, "Distinto", {"R/a.pdf": b"%PDF"}).json()["id"]
    r = _previa(cliente, {"R/a.pdf": 4}, nombre="Igual").json()["repetidos"]
    assert [(x["id"], x["motivo"]) for x in r] == [(por_archivos, "archivos"), (por_nombre, "nombre")]


def test_entre_las_copias_con_los_mismos_archivos_se_prioriza_la_del_mismo_nombre(cliente):
    for i in range(rutas_casos.MAX_REPETIDOS):
        _subir(cliente, f"Copia {i}", {"R/a.pdf": b"%PDF"})
    original = _subir(cliente, "Expediente", {"R/a.pdf": b"%PDF"}).json()["id"]
    repetidos = _previa(cliente, {"R/a.pdf": 4}, nombre="Expediente").json()["repetidos"]
    assert len(repetidos) == rutas_casos.MAX_REPETIDOS
    assert repetidos[0]["id"] == original


def test_un_caso_eliminado_no_cuenta_como_repetido(cliente):
    caso = _subir(cliente, "Uno", {"R/a.pdf": b"%PDF"}).json()["id"]
    assert cliente.delete(f"/api/casos/{caso}").status_code == 200
    assert _previa(cliente, {"R/a.pdf": 4}, nombre="Uno").json() == {"repetidos": []}


def test_sin_casos_ni_carpeta_de_casos_no_hay_repetidos(cliente):
    assert _previa(cliente, {"R/a.pdf": 4}, nombre="Uno").json() == {"repetidos": []}


def test_las_rutas_invalidas_de_la_comprobacion_son_400(cliente):
    assert _previa(cliente, {"../a.pdf": 1}).status_code == 400


def test_comprobar_repetidos_no_crea_ni_toca_nada(cliente, tmp_path):
    _subir(cliente, "Uno", {"R/a.pdf": b"%PDF"})
    antes = sorted(p.name for p in (tmp_path / "casos").iterdir())
    _previa(cliente, {"R/a.pdf": 4}, nombre="Uno")
    assert sorted(p.name for p in (tmp_path / "casos").iterdir()) == antes
