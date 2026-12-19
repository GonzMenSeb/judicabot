from __future__ import annotations

import errno
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from corte_sintetica import csv_bytes
from fastapi.testclient import TestClient
from test_graph import ingesta_sintetica
from test_ingest import ESCRITO, P1, escribir, pdf_en_blanco

from tutela2 import acceso, almacenamiento, api, citas, ingest, llm, preferencias, resumen_caso, rutas_casos, server
from tutela2.config import VARIABLE_CACHE, Config, LLMConfig

BACKEND = Path(__file__).resolve().parents[1]
NO_ENCONTRADO = {"detail": "Caso no encontrado."}
IDENTIFICADORES_MALOS = ["a" * 300, "%00", "caso%00x", "a" * 256, "ñ" * 128]


@pytest.fixture(autouse=True)
def entorno_limpio(monkeypatch):
    for variable in ("PORT", "HOST", "JUDICABOT_PASSWORD"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(server, "_problema_de_casos", [None])


@pytest.fixture
def casos(tmp_path, monkeypatch) -> Path:
    raiz = tmp_path / "casos"
    raiz.mkdir()
    monkeypatch.setenv("CASOS_DIR", str(raiz))
    monkeypatch.setenv(VARIABLE_CACHE, str(tmp_path / "cache"))
    return raiz


@pytest.fixture
def cliente(casos) -> TestClient:
    return TestClient(server.app, base_url="http://127.0.0.1", raise_server_exceptions=False)


@pytest.fixture
def caso(casos, monkeypatch) -> Path:
    carpeta = casos / "caso-1"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    return carpeta


@pytest.fixture
def denegar(monkeypatch):
    """Simula un disco que no deja crear ni escribir bajo una carpeta (con ``root`` un chmod no lo conseguiría)."""
    crear, probar, acceso_os = Path.mkdir, tempfile.TemporaryFile, os.access

    def dentro(ruta, carpeta: Path) -> bool:
        ruta = Path(ruta)
        return ruta == carpeta or carpeta in ruta.parents

    def aplicar(carpeta: Path, codigo: int = errno.EACCES) -> None:
        def mkdir(self, *args, **kwargs):
            if dentro(self, carpeta):
                raise OSError(codigo, os.strerror(codigo), str(self))
            return crear(self, *args, **kwargs)

        def temporal(*args, dir=None, **kwargs):
            if dir is not None and dentro(dir, carpeta):
                raise OSError(codigo, os.strerror(codigo), str(dir))
            return probar(*args, dir=dir, **kwargs)

        monkeypatch.setattr(Path, "mkdir", mkdir)
        monkeypatch.setattr(tempfile, "TemporaryFile", temporal)
        monkeypatch.setattr(os, "access", lambda ruta, modo, *a, **k: False if dentro(ruta, carpeta) else acceso_os(ruta, modo, *a, **k))

    return aplicar


def _subida(nombre: str = "expediente") -> dict:
    return {"data": {"nombre": nombre}, "files": [("files", (f"{nombre}/a.pdf", b"%PDF-1.4", "application/pdf"))]}


# --- PORT y HOST ---


@pytest.fixture
def arranque(monkeypatch, casos):
    llamadas: list[dict] = []
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: llamadas.append(kwargs))
    return llamadas


@pytest.mark.parametrize("valor", ["abc", "80a0", "99999", "65536", "0", "-1", "1_000", "８０", "80.5", "0x50"])
def test_un_puerto_invalido_termina_con_exit_2_y_una_linea_clara(monkeypatch, arranque, capsys, valor):
    monkeypatch.setenv("PORT", valor)
    with pytest.raises(SystemExit) as salida:
        server.main()
    assert salida.value.code == 2 and arranque == []
    err = capsys.readouterr().err
    assert err.strip().splitlines()[-1] == f"tutela2-ui: error: PORT debe ser un entero entre 1 y 65535; valor recibido: {valor!r}."
    assert "Traceback" not in err


@pytest.mark.parametrize(("valor", "esperado"), [(None, 8000), ("", 8000), ("  ", 8000), ("8080", 8080), (" 65535 ", 65535), ("1", 1)])
def test_el_puerto_vacio_o_ausente_usa_el_de_siempre(monkeypatch, arranque, valor, esperado):
    if valor is not None:
        monkeypatch.setenv("PORT", valor)
    server.main()
    assert arranque == [{"host": "127.0.0.1", "port": esperado, "proxy_headers": False, "forwarded_allow_ips": []}]


def test_un_host_vacio_cuenta_como_no_definido_y_no_abre_todas_las_interfaces(monkeypatch, arranque):
    monkeypatch.setenv("HOST", "")
    server.main()
    assert arranque[0]["host"] == "127.0.0.1"


def test_un_host_no_local_sin_contrasena_termina_con_exit_2_y_nombra_el_host(monkeypatch, arranque, capsys):
    monkeypatch.setenv("HOST", "0.0.0.0")
    with pytest.raises(SystemExit) as salida:
        server.main()
    assert salida.value.code == 2 and arranque == []
    assert "JUDICABOT_PASSWORD es obligatoria cuando HOST no es local (HOST=0.0.0.0)" in capsys.readouterr().err
    monkeypatch.setenv("JUDICABOT_PASSWORD", "clave")
    server.main()
    assert arranque[0]["host"] == "0.0.0.0"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_los_hosts_locales_no_piden_contrasena(monkeypatch, arranque, host):
    monkeypatch.setenv("HOST", host)
    server.main()
    assert arranque[0]["host"] == host


@pytest.mark.parametrize("host", ["[::1]:8000", "[::1]", "127.0.0.1:8000", "localhost"])
def test_ipv6_local_esta_entre_los_hosts_permitidos_por_defecto(cliente, host):
    assert cliente.get("/healthz", headers={"host": host}).status_code == 200


def test_el_servidor_real_con_un_puerto_invalido_sale_con_2_sin_traceback(tmp_path):
    proceso = subprocess.run(
        [sys.executable, "-c", "from tutela2 import server; server.main()"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PORT": "80a0", "CASOS_DIR": str(tmp_path / "casos"), "PYTHONPATH": str(BACKEND)},
    )
    assert proceso.returncode == 2 and "Traceback" not in proceso.stderr
    assert "PORT debe ser un entero entre 1 y 65535; valor recibido: '80a0'" in proceso.stderr
    assert not (tmp_path / "casos").exists()


# --- comprobaciones de arranque: CASOS_DIR y caché ---


def test_el_arranque_crea_la_carpeta_de_casos_que_falta(monkeypatch, arranque, tmp_path):
    nueva = tmp_path / "datos" / "casos"
    monkeypatch.setenv("CASOS_DIR", str(nueva))
    server.main()
    assert nueva.is_dir() and list(nueva.iterdir()) == [] and len(arranque) == 1


def test_casos_dir_que_es_un_archivo_termina_con_exit_2_y_lo_dice(monkeypatch, arranque, capsys, tmp_path):
    archivo = tmp_path / "casos.txt"
    archivo.write_text("x", encoding="utf-8")
    monkeypatch.setenv("CASOS_DIR", str(archivo))
    with pytest.raises(SystemExit) as salida:
        server.main()
    assert salida.value.code == 2 and arranque == []
    assert f"CASOS_DIR={archivo} no es una carpeta" in capsys.readouterr().err


@pytest.mark.parametrize("existe", [True, False])
def test_casos_dir_sin_permiso_termina_con_exit_2_y_nombra_el_usuario(monkeypatch, arranque, capsys, casos, denegar, existe):
    if not existe:
        casos.rmdir()
    denegar(casos)
    with pytest.raises(SystemExit) as salida:
        server.main()
    assert salida.value.code == 2 and arranque == []
    err = capsys.readouterr().err
    assert f"CASOS_DIR={casos} no es escribible por uid={os.getuid()}" in err and "revise los permisos" in err
    assert "Traceback" not in err


def test_casos_dir_en_un_disco_de_solo_lectura_lo_dice(monkeypatch, arranque, capsys, casos, denegar):
    denegar(casos, errno.EROFS)
    with pytest.raises(SystemExit):
        server.main()
    assert "está en un disco de solo lectura" in capsys.readouterr().err


def test_una_cache_que_no_se_puede_escribir_avisa_y_el_servidor_arranca(monkeypatch, arranque, caplog, tmp_path, denegar):
    cache = tmp_path / "cache_mala"
    monkeypatch.setenv(VARIABLE_CACHE, str(cache))
    denegar(cache)
    with caplog.at_level(logging.WARNING, logger="tutela2.server"):
        server.main()
    assert len(arranque) == 1
    aviso = next(r.getMessage() for r in caplog.records if "TUTELA2_CACHE_DIR" in r.getMessage())
    assert str(cache) in aviso and "Se sigue sin caché" in aviso


def test_una_cache_sana_se_crea_al_arrancar(arranque, tmp_path):
    server.main()
    assert (tmp_path / "cache").is_dir()


# --- /healthz ---


def test_healthz_sano_sigue_respondiendo_lo_de_siempre(cliente, monkeypatch):
    monkeypatch.delenv("JUDICABOT_REVISION", raising=False)
    r = cliente.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_healthz_no_exige_que_la_carpeta_de_casos_exista_todavia(cliente, casos):
    casos.rmdir()
    assert cliente.get("/healthz").status_code == 200


def test_healthz_da_503_si_casos_dir_no_se_puede_escribir(cliente, casos, denegar):
    denegar(casos)
    r = cliente.get("/healthz")
    assert r.status_code == 503
    cuerpo = r.json()
    assert cuerpo["status"] == "error" and cuerpo["almacenamiento"].startswith(f"CASOS_DIR: {casos} no es escribible por uid=")


def test_healthz_registra_una_sola_linea_por_cambio_de_estado(cliente, casos, monkeypatch, caplog):
    escribible = {"si": False}
    real = os.access
    monkeypatch.setattr(os, "access", lambda ruta, modo, *a, **k: escribible["si"] if Path(ruta) == casos else real(ruta, modo, *a, **k))
    with caplog.at_level(logging.INFO, logger="tutela2.server"):
        assert [cliente.get("/healthz").status_code for _ in range(3)] == [503, 503, 503]
        escribible["si"] = True
        assert [cliente.get("/healthz").status_code for _ in range(2)] == [200, 200]
    mensajes = [r.getMessage() for r in caplog.records]
    assert len([m for m in mensajes if "CASOS_DIR no se puede usar" in m]) == 1
    assert mensajes.count("CASOS_DIR vuelve a poder escribirse.") == 1


def test_healthz_da_503_si_casos_dir_es_un_archivo(cliente, casos):
    casos.rmdir()
    casos.write_text("x", encoding="utf-8")
    r = cliente.get("/healthz")
    assert r.status_code == 503 and "no es una carpeta" in r.json()["almacenamiento"]


def test_healthz_con_contrasena_sigue_exento_aunque_falle_el_almacenamiento(cliente, casos, denegar, monkeypatch):
    monkeypatch.setenv("JUDICABOT_PASSWORD", "clave")
    acceso._fallos.clear()
    denegar(casos)
    assert cliente.get("/healthz", follow_redirects=False).status_code == 503


def test_healthz_avisa_de_una_cache_sin_permiso_pero_sigue_sano(cliente, tmp_path, denegar):
    cache = tmp_path / "cache"
    cache.mkdir()
    denegar(cache)
    r = cliente.get("/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok" and "no es escribible" in r.json()["cache"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora los permisos del sistema de archivos")
def test_healthz_con_un_chmod_real_da_503(cliente, casos):
    casos.chmod(0o555)
    try:
        assert cliente.get("/healthz").status_code == 503
        assert cliente.post("/api/casos", **_subida()).status_code == 503
    finally:
        casos.chmod(0o755)


# --- errores del disco en los endpoints que escriben ---


def test_crear_un_caso_sin_permiso_responde_503_en_espanol_y_json(cliente, casos, denegar):
    denegar(casos)
    r = cliente.post("/api/casos", **_subida())
    assert r.status_code == 503 and r.headers["content-type"] == "application/json"
    detalle = r.json()["detail"]
    assert str(casos) in detalle and f"uid={os.getuid()}" in detalle and "permiso" in detalle


def test_crear_un_caso_sin_espacio_responde_507_y_no_deja_la_carpeta_a_medias(cliente, casos, monkeypatch):
    def sin_espacio(origen, destino, *args):
        raise OSError(errno.ENOSPC, "No space left on device", str(destino.name))

    monkeypatch.setattr(rutas_casos.shutil, "copyfileobj", sin_espacio)
    r = cliente.post("/api/casos", **_subida())
    assert r.status_code == 507 and "No hay espacio libre en el disco" in r.json()["detail"]
    assert [p for p in casos.iterdir() if not p.name.startswith(".")] == []


def test_guardar_el_modelo_sin_permiso_responde_503(cliente, monkeypatch):
    def escribir_mal(archivo, datos):
        raise PermissionError(errno.EACCES, "Permission denied", str(archivo))

    monkeypatch.setattr(preferencias, "_escribir", escribir_mal)
    modelo = server.cfgmod.modelos_permitidos()[0]
    r = cliente.post("/api/modelo", json={"modelo": modelo})
    assert r.status_code == 503 and ".preferencias.json" in r.json()["detail"]


def test_un_oserror_que_no_es_del_almacenamiento_sigue_siendo_un_500(cliente, monkeypatch):
    def roto(archivo, datos):
        raise OSError(errno.EIO, "Input/output error", str(archivo))

    monkeypatch.setattr(preferencias, "_escribir", roto)
    modelo = server.cfgmod.modelos_permitidos()[0]
    assert cliente.post("/api/modelo", json={"modelo": modelo}).status_code == 500


def test_casos_dir_que_es_un_archivo_no_se_confunde_con_una_lista_vacia(cliente, casos):
    casos.rmdir()
    casos.write_text("x", encoding="utf-8")
    r = cliente.get("/api/casos")
    assert r.status_code == 503 and "no es una carpeta" in r.json()["detail"]


def test_los_errores_del_trabajo_nombran_el_problema_del_disco(caso, monkeypatch):
    def falla(carpeta, cfg):
        raise OSError(errno.ENOSPC, "No space left on device", str(carpeta / "caso.json"))

    monkeypatch.setattr(ingest, "ingerir", falla)
    r = api.nuevo(caso)
    assert r["ok"] is False and r["estado"] == "error"
    assert r["error"].startswith("No hay espacio libre en el disco para escribir en ") and "caso.json" in r["error"]


@pytest.mark.parametrize(
    ("codigo", "texto"),
    [
        (errno.EACCES, "no tiene permiso de acceso"),
        (errno.EROFS, "disco de solo lectura"),
        (errno.EDQUOT, "cuota de disco"),
        (errno.EFBIG, "excede el tamaño máximo"),
    ],
)
def test_describir_traduce_los_errores_del_disco(codigo, texto):
    mensaje = almacenamiento.describir(OSError(codigo, os.strerror(codigo), "/data/casos/x"), Path("/otro"))
    assert texto in mensaje and "/data/casos/x" in mensaje and "/otro" not in mensaje


@pytest.mark.parametrize(
    ("mensaje", "texto"),
    [
        ("database or disk is full", "No hay espacio libre en el disco"),
        ("disk I/O error", "Error de lectura o escritura en el disco"),
        ("attempt to write a readonly database", "no puede escribir el historial"),
    ],
)
def test_describir_traduce_los_errores_de_sqlite(mensaje, texto):
    assert texto in almacenamiento.describir(sqlite3.OperationalError(mensaje), Path("/data/casos/x"))
    assert almacenamiento.describir(sqlite3.OperationalError("database is locked")) is None


def test_describir_deja_pasar_lo_que_no_es_del_disco():
    assert almacenamiento.describir(ValueError("x")) is None
    assert almacenamiento.describir(FileNotFoundError(errno.ENOENT, "No such file", "/x")) is None
    assert almacenamiento.codigo_http(FileNotFoundError(errno.ENOENT, "No such file", "/x")) is None
    assert almacenamiento.codigo_http(OSError(errno.ENOSPC, "x")) == 507
    assert almacenamiento.codigo_http(PermissionError(errno.EACCES, "x", "/data/casos/y")) == 503


def test_un_error_de_permiso_sin_archivo_no_se_toma_por_un_problema_del_disco():
    sin_archivo = PermissionError(errno.EACCES, "Permission denied")
    assert almacenamiento.describir(sin_archivo, Path("/data/casos/x")) is None
    assert almacenamiento.codigo_http(sin_archivo) is None
    assert almacenamiento.codigo_http(OSError(errno.EPERM, "Operation not permitted")) is None
    assert almacenamiento.codigo_http(ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")) is None
    assert almacenamiento.codigo_http(OSError(errno.ENOSPC, "No space left on device")) == 507


def test_un_fallo_de_jev_conserva_su_texto_y_no_se_confunde_con_uno_del_disco(caso, monkeypatch):
    from tutela2.jev import ErrorJev

    def falla(carpeta, cfg):
        raise ErrorJev("Jev no respondió a tiempo.", causa="plazo")

    monkeypatch.setattr(ingest, "ingerir", falla)
    r = api.nuevo(caso)
    assert r["ok"] is False and r["error"] == "Jev no respondió a tiempo."


def test_un_oserror_de_red_sin_archivo_dentro_de_un_trabajo_no_se_presenta_como_del_disco(caso, monkeypatch):
    def falla(carpeta, cfg):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(ingest, "ingerir", falla)
    r = api.nuevo(caso)
    assert r["ok"] is False and "permiso de acceso" not in r["error"] and "Permission denied" in r["error"]


# --- identificadores de caso imposibles ---


@pytest.mark.parametrize("identificador", IDENTIFICADORES_MALOS)
@pytest.mark.parametrize("sufijo", ["estado", "zip", "vista/fallo", "salidas", "salidas/a/b.docx", "resumen", "config", "termino"])
def test_un_identificador_largo_o_con_byte_nulo_es_404_y_no_500(cliente, identificador, sufijo):
    r = cliente.get(f"/api/casos/{identificador}/{sufijo}")
    assert r.status_code == 404, r.text
    assert r.json() in (NO_ENCONTRADO, {"detail": "Archivo no encontrado."}), r.text


@pytest.mark.parametrize("identificador", IDENTIFICADORES_MALOS)
def test_cualquier_ruta_con_un_identificador_imposible_no_da_500(cliente, identificador):
    rutas = {ruta: metodos for ruta, metodos in server.app.openapi()["paths"].items() if "{caso_id}" in ruta}
    assert len(rutas) > 20
    for ruta, metodos in rutas.items():
        url = re.sub(r"\{(?!caso_id\})[^}]+\}", "x", ruta).replace("{caso_id}", identificador)
        for metodo in sorted(metodos):
            r = cliente.request(metodo.upper(), url, json={})
            assert r.status_code < 500, f"{metodo.upper()} {ruta}: {r.status_code} {r.text[:200]}"


def test_el_identificador_imposible_en_una_ejecucion_y_en_una_revision_es_404(cliente):
    largo = "a" * 300
    assert cliente.post(f"/api/casos/{largo}/run", json={"cmd": "nuevo"}).json() == NO_ENCONTRADO
    assert cliente.put(f"/api/casos/{largo}/revision", json={}).json() == NO_ENCONTRADO
    assert cliente.delete("/api/casos/caso%00x").json() == NO_ENCONTRADO


def test_un_identificador_de_255_bytes_que_no_existe_sigue_siendo_404_normal(cliente):
    assert cliente.get("/api/casos/" + "a" * 255 + "/estado").json() == NO_ENCONTRADO


def test_lost_found_de_un_volumen_nuevo_no_es_un_caso(cliente, casos, caso):
    (casos / "lost+found").mkdir()
    assert resumen_caso.nombres_de_casos(casos) == ["caso-1"]
    assert [c["nombre"] for c in cliente.get("/api/casos").json()] == ["caso-1"]
    assert cliente.get("/api/casos/lost%2Bfound/estado").json() == NO_ENCONTRADO


# --- PUT /revision: validación y códigos ---


def test_revision_con_una_fecha_invalida_responde_422_en_espanol(cliente, caso):
    assert api.nuevo(caso)["ok"]
    r = cliente.put("/api/casos/caso-1/revision", json={"auto": {"fecha": "mañana"}})
    assert r.status_code == 422
    motivo = "La fecha del auto no es válida."
    assert r.json()["detail"] == {"mensaje": motivo, "errores": [{"campo": "auto.fecha", "mensaje": motivo}]}
    assert not (caso / "auto.json").exists()


def test_revision_con_una_clave_del_auto_desconocida_responde_422_con_las_validas(cliente, caso):
    assert api.nuevo(caso)["ok"]
    r = cliente.put("/api/casos/caso-1/revision", json={"auto": {"fecha_reparo": "2026-01-01"}})
    assert r.status_code == 422
    assert "fecha_reparo" in r.json()["detail"] and "fecha_reparto" in r.json()["detail"]
    assert not (caso / "auto.json").exists()


def test_revision_con_un_auto_valido_sigue_respondiendo_200(cliente, caso):
    assert api.nuevo(caso)["ok"]
    r = cliente.put("/api/casos/caso-1/revision", json={"auto": {"fecha_reparto": "2026-10-05"}})
    assert r.status_code == 200 and (caso / "auto.json").is_file()


# --- carpeta de caché ---


def test_cache_path_sin_permiso_explica_que_carpeta_y_que_variable_revisar(tmp_path, monkeypatch, denegar):
    cache = tmp_path / "cache_mala"
    monkeypatch.setenv(VARIABLE_CACHE, str(cache))
    denegar(cache)
    with pytest.raises(almacenamiento.ErrorAlmacenamiento) as error:
        Config().cache_path()
    assert str(cache) in str(error.value) and f"Revise {VARIABLE_CACHE}." in str(error.value)
    monkeypatch.delenv(VARIABLE_CACHE)
    with pytest.raises(almacenamiento.ErrorAlmacenamiento, match="Revise cache_dir."):
        Config(cache_dir=str(cache)).cache_path()


def test_cache_dir_path_no_crea_nada(tmp_path):
    cfg = Config(cache_dir=str(tmp_path / "no" / "creada"))
    assert cfg.cache_dir_path() == tmp_path / "no" / "creada" and not cfg.cache_dir_path().exists()


def test_el_estado_del_dataset_con_la_cache_sin_permiso_es_503_en_espanol(cliente, tmp_path, denegar):
    cache = tmp_path / "cache"
    cache.mkdir()
    denegar(cache)
    r = cliente.get("/api/dataset")
    assert r.status_code == 503
    assert r.json()["detail"].startswith("No se puede guardar el dataset de sentencias: la carpeta de caché ")
    assert str(cache) in r.json()["detail"] and "no es escribible" in r.json()["detail"]


def test_el_estado_del_dataset_con_una_copia_vigente_no_exige_escribir(cliente, tmp_path, denegar):
    cache = tmp_path / "cache"
    citas.guardar_dataset(csv_bytes(), cache / "cc_sentencias.csv")
    denegar(cache)
    r = cliente.get("/api/dataset")
    assert r.status_code == 200 and r.json()["vigente"] is True


def test_el_estado_del_dataset_con_la_cache_sana_sigue_igual(cliente):
    r = cliente.get("/api/dataset")
    assert r.status_code == 200 and r.json()["vigente"] is False


def test_subir_el_dataset_con_la_cache_sin_permiso_es_503_y_no_500(cliente, tmp_path, denegar):
    denegar(tmp_path / "cache")
    r = cliente.put("/api/dataset", files={"archivo": ("cc_sentencias.csv", csv_bytes(), "text/csv")})
    assert r.status_code == 503
    assert str(tmp_path / "cache") in r.json()["detail"] and "Revise la carpeta de caché" in r.json()["detail"]


def test_subir_el_dataset_sin_espacio_en_disco_lo_dice(cliente, tmp_path, monkeypatch):
    def sin_espacio(self, datos):
        raise OSError(errno.ENOSPC, "No space left on device", str(self))

    monkeypatch.setattr(Path, "write_bytes", sin_espacio)
    r = cliente.put("/api/dataset", files={"archivo": ("cc_sentencias.csv", csv_bytes(), "text/csv")})
    assert r.status_code == 503 and "No hay espacio libre en el disco" in r.json()["detail"]


def test_cargar_el_dataset_sin_poder_guardarlo_ni_tener_copia_dice_que_es_la_cache(tmp_path, denegar, monkeypatch):
    cfg = Config(cache_dir=str(tmp_path / "cache"))
    denegar(tmp_path / "cache")
    monkeypatch.setattr(citas, "_descargar_dataset", lambda url, destino: citas.guardar_dataset(csv_bytes(), destino))
    with pytest.raises(citas.ErrorDataset) as error:
        citas.cargar_dataset(cfg)
    assert "No se pudo guardar el dataset de sentencias" in str(error.value) and "Revise la carpeta de caché" in str(error.value)


def test_cargar_el_dataset_con_una_copia_vieja_y_la_cache_sin_permiso_usa_la_copia(tmp_path, denegar, monkeypatch, caplog):
    cfg = Config(cache_dir=str(tmp_path / "cache"))
    ruta = citas.ruta_dataset(cfg)
    citas.guardar_dataset(csv_bytes(), ruta)
    vieja = time.time() - 40 * 24 * 3600
    os.utime(ruta, (vieja, vieja))
    denegar(tmp_path / "cache")
    monkeypatch.setattr(citas, "_descargar_dataset", lambda url, destino: citas.guardar_dataset(csv_bytes(), destino))
    with caplog.at_level(logging.WARNING, logger="tutela2"):
        assert "T-200/22" in citas.cargar_dataset(cfg)
    assert any("se usa la copia local" in r.getMessage() for r in caplog.records)


def test_iniciar_no_llama_a_la_ia_si_el_dataset_no_se_puede_guardar(caso, tmp_path, denegar, monkeypatch):
    assert api.nuevo(caso)["ok"]
    cache = tmp_path / "cache"
    cache.mkdir()
    denegar(cache)
    llamadas = []
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: llamadas.append(cfg))
    r = api.iniciar(caso)
    assert r["ok"] is False and r["estado"] == "revision"
    assert r["error"].startswith("No se puede guardar el dataset de sentencias: la carpeta de caché ") and str(cache) in r["error"]
    assert llamadas == [] and not (caso / "hilo.sqlite").exists()


def test_motivo_sin_dataset_solo_aparece_si_no_hay_ninguna_copia_y_la_cache_no_se_puede_escribir(tmp_path, denegar):
    cfg = Config(cache_dir=str(tmp_path / "cache"))
    assert citas.motivo_sin_dataset(cfg) is None
    citas.guardar_dataset(csv_bytes(), citas.ruta_dataset(cfg))
    vieja = time.time() - 40 * 24 * 3600
    os.utime(citas.ruta_dataset(cfg), (vieja, vieja))
    denegar(tmp_path / "cache")
    assert citas.motivo_sin_dataset(cfg) is None
    citas.ruta_dataset(cfg).unlink()
    assert "no es escribible" in citas.motivo_sin_dataset(cfg)


def test_la_ingesta_no_crea_la_carpeta_de_cache_si_ninguna_pagina_necesita_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    escribir(tmp_path, P1 + "030Nota.txt", ESCRITO)
    cache = tmp_path / "cache"
    ing = ingest.ingerir(tmp_path, Config(ocr=True, cache_dir=str(cache)))
    assert ing.documentos and not cache.exists()


def test_la_ingesta_sigue_leyendo_con_ocr_si_la_cache_no_es_escribible_y_lo_avisa(tmp_path, monkeypatch, denegar):
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004EscritoTutela.pdf", paginas=2)
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    monkeypatch.setattr(ingest, "_ocr_pagina", lambda pdf, n, sha, dir_cache: "texto leído por ocr " * 3)
    cache = tmp_path / "cache"
    cache.mkdir()
    denegar(cache)
    ing = ingest.ingerir(tmp_path, Config(ocr=True, cache_dir=str(cache)))
    assert all(p.ocr for p in ing.documentos[0].paginas)
    alerta = next(a for a in ing.alertas if "La caché del OCR no se puede escribir" in a)
    assert str(cache) in alerta and "revise la carpeta de caché" in alerta


def test_la_ingesta_con_la_cache_sana_no_avisa(tmp_path, monkeypatch):
    pdf_en_blanco(tmp_path / "insumos" / P1 / "004EscritoTutela.pdf", paginas=1)
    monkeypatch.setattr(ingest, "_ocr_disponible", lambda: True)
    monkeypatch.setattr(ingest, "_ocr_pagina", lambda pdf, n, sha, dir_cache: "texto leído por ocr " * 3)
    ing = ingest.ingerir(tmp_path, Config(ocr=True, cache_dir=str(tmp_path / "cache")))
    assert not any("caché" in a for a in ing.alertas)
