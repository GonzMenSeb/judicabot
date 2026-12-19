from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tutela2 import cli, proveedores, server
from tutela2 import preferencias as pref

ADMIN = "sk-ant-clave-de-la-administracion-0001"
PROPIA = "sk-ant-clave-propia-del-usuario-0003"
GEMINI_PROPIA = "AIza-clave-propia-del-usuario-0004"
JEV_ADMIN = "jev-clave-de-la-administracion-0005"
JEV_PROPIA = "jev-clave-propia-del-usuario-0006"
SECRETOS = (ADMIN, PROPIA, GEMINI_PROPIA, JEV_ADMIN, JEV_PROPIA)
VARIABLES = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_API_KEY_FILE",
    "GEMINI_API_KEY",
    "GEMINI_API_KEY_FILE",
    "JEV_API_KEY",
    "JEV_API_KEY_FILE",
    "ANTHROPIC_BASE_URL",
    "TUTELA2_PROVEEDORES_PROPIOS",
    "TUTELA2_JEV_MODELO",
    "TUTELA2_PROVEEDOR_LLM",
    "TUTELA2_MODELO",
    "TUTELA2_EFFORT",
    "TUTELA2_JEV_MODO",
    "TUTELA2_JEV_UMBRAL",
    "TUTELA2_MAX_TOKENS",
    "TUTELA2_MAX_RETRIES",
    "TUTELA2_GEMINI_MODELO",
    "TUTELA2_GEMINI_RAZONAMIENTO",
    "TUTELA2_MODELOS_PERMITIDOS",
    "TUTELA2_PROVEEDOR",
)


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    for variable in VARIABLES:
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(pref, "_APLICADAS", {})
    monkeypatch.setattr(pref, "_ORIGINALES", {})


@pytest.fixture
def casos(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    return tmp_path / "casos"


@pytest.fixture
def archivo(casos):
    return casos / ".preferencias.json"


@pytest.fixture
def cliente(casos) -> TestClient:
    server.JOBS.clear()
    return TestClient(server.app, base_url="http://127.0.0.1")


@pytest.fixture
def administracion(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    monkeypatch.setenv("JEV_API_KEY", JEV_ADMIN)


def estado(cliente) -> dict:
    r = cliente.get("/api/ia/proveedores")
    assert r.status_code == 200, r.text
    return r.json()


def por_id(grupo: dict) -> dict:
    return {p["id"]: p for p in grupo["proveedores"]}


def agregar(cliente, tipo="anthropic", clave=PROPIA, **extra):
    return cliente.post("/api/ia/proveedores", json={"tipo": tipo, "clave": clave, **extra})


def sin_claves(texto: str) -> None:
    for secreto in SECRETOS:
        assert secreto not in texto


def test_con_la_administracion_lista_no_hay_nada_que_configurar(cliente, administracion):
    e = estado(cliente)
    assert e["redaccion"]["activo"] == e["redaccion"]["predeterminado"] == "admin-anthropic"
    assert e["jev"]["activo"] == e["jev"]["predeterminado"] == "admin-jev"
    [admin] = e["redaccion"]["proveedores"]
    assert admin == {
        "id": "admin-anthropic", "tipo": "anthropic", "nombre": "Anthropic", "origen": "administracion", "modelo": None,
        "estado": "lista", "mensaje": None, "predeterminado": True, "activo": True, "eliminable": False,
    }
    assert e["propios_permitidos"] is True and e["propios_persisten"] is False and e["ajustes_guardados"] == []
    servidor = cliente.get("/api/estado-servidor").json()
    assert servidor["api_key"] is True and servidor["clave_origen"] == "administracion" and servidor["clave_estado"] == "lista"
    sin_claves(json.dumps(e) + json.dumps(servidor) + cliente.get("/api/ia").text)


def test_sin_clave_de_la_administracion_el_predeterminado_sigue_en_la_lista_y_dice_quien_debe_arreglarlo(cliente):
    e = estado(cliente)
    [admin] = e["redaccion"]["proveedores"]
    assert admin["predeterminado"] and admin["estado"] == "sin_clave" and admin["eliminable"] is False
    assert "La administración todavía no configuró la clave de Anthropic" in admin["mensaje"] and "administrador del sistema" in admin["mensaje"]
    [jev] = e["jev"]["proveedores"]
    assert jev["estado"] == "sin_clave"
    assert cliente.get("/api/estado-servidor").json()["clave_estado"] == "sin_clave"


def test_una_clave_de_la_administracion_invalida_o_en_un_archivo_ilegible_se_informa_sin_repetirla(cliente, monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "clave-SECRETA con espacio")
    monkeypatch.setenv("JEV_API_KEY_FILE", str(tmp_path))
    e = estado(cliente)
    anthropic, jev = e["redaccion"]["proveedores"][0], e["jev"]["proveedores"][0]
    assert anthropic["estado"] == "invalida" and "no es válida" in anthropic["mensaje"] and "administrador del sistema" in anthropic["mensaje"]
    assert jev["estado"] == "ilegible" and "archivo que no se puede leer" in jev["mensaje"]
    assert "SECRETA" not in json.dumps(e) and "SECRETA" not in cliente.get("/api/estado-servidor").text
    assert cliente.get("/api/estado-servidor").json()["api_key"] is False


def test_agregar_un_proveedor_propio_lo_deja_en_uso_sin_devolver_nunca_la_clave(cliente, administracion):
    r = agregar(cliente, nombre="Mi cuenta", modelo="claude-opus-5-5")
    assert r.status_code == 201
    sin_claves(r.text)
    redaccion = r.json()["redaccion"]
    propio = por_id(redaccion)[redaccion["activo"]]
    assert propio["origen"] == "propio" and propio["nombre"] == "Mi cuenta" and propio["modelo"] == "claude-opus-5-5"
    assert propio["eliminable"] is True and propio["estado"] == "lista" and propio["predeterminado"] is False
    assert redaccion["predeterminado"] == "admin-anthropic" and por_id(redaccion)["admin-anthropic"]["activo"] is False
    servidor = cliente.get("/api/estado-servidor").json()
    assert servidor["clave_origen"] == "propio" and servidor["modelo"] == "claude-opus-5-5"
    ia = cliente.get("/api/ia").json()
    assert ia["modelo"] == "claude-sonnet-5-5"
    sin_claves(json.dumps(servidor) + json.dumps(ia) + estado(cliente).__repr__())


def test_con_una_clave_propia_ya_no_falta_la_clave_aunque_la_administracion_no_haya_puesto_ninguna(cliente):
    assert cliente.get("/api/estado-servidor").json()["api_key"] is False
    agregar(cliente)
    servidor = cliente.get("/api/estado-servidor").json()
    assert servidor["api_key"] is True and servidor["clave_estado"] == "lista" and servidor["clave_origen"] == "propio"


def test_elegir_la_administracion_y_volver_a_un_proveedor_propio(cliente, administracion):
    propio = agregar(cliente).json()["redaccion"]["activo"]
    r = cliente.put("/api/ia/proveedores/admin-anthropic/activo")
    assert r.status_code == 200 and r.json()["redaccion"]["activo"] == "admin-anthropic"
    assert cliente.get("/api/estado-servidor").json()["clave_origen"] == "administracion"
    r = cliente.put(f"/api/ia/proveedores/{propio}/activo")
    assert r.json()["redaccion"]["activo"] == propio
    assert cliente.put("/api/ia/proveedores/propio-inexistente/activo").status_code == 404


def test_quitar_un_proveedor_propio_en_uso_devuelve_el_de_la_administracion(cliente, administracion):
    propio = agregar(cliente).json()["redaccion"]["activo"]
    r = cliente.delete(f"/api/ia/proveedores/{propio}")
    assert r.status_code == 200
    assert r.json()["redaccion"]["activo"] == "admin-anthropic" and propio not in por_id(r.json()["redaccion"])
    assert proveedores.resolver("anthropic").clave == ADMIN
    assert cliente.delete(f"/api/ia/proveedores/{propio}").status_code == 404


def test_el_proveedor_de_la_administracion_no_se_puede_quitar_ni_reemplazar_desde_la_app(cliente, administracion):
    for id_ in ("admin-anthropic", "admin-jev"):
        r = cliente.delete(f"/api/ia/proveedores/{id_}")
        assert r.status_code == 403 and "administración" in r.json()["detail"]
    assert proveedores.resolver("anthropic").clave == ADMIN
    assert estado(cliente)["redaccion"]["proveedores"][0]["id"] == "admin-anthropic"


def test_las_rutas_de_siempre_para_guardar_una_clave_ya_no_pisan_la_de_la_administracion(cliente, administracion):
    import os

    assert cliente.post("/api/api-key", json={"key": f"  {PROPIA}  "}).json() == {"api_key": True}
    assert os.environ["ANTHROPIC_API_KEY"] == ADMIN
    e = estado(cliente)
    activo = por_id(e["redaccion"])[e["redaccion"]["activo"]]
    assert activo["origen"] == "propio" and activo["id"] == "propio-anthropic"
    cliente.post("/api/api-key", json={"key": "sk-ant-otra-clave-propia-del-usuario-9999"})
    assert len(proveedores.propios("redaccion")) == 1
    assert cliente.post("/api/jev-key", json={"key": JEV_PROPIA}).json() == {"jev_key": True}
    assert os.environ["JEV_API_KEY"] == JEV_ADMIN and estado(cliente)["jev"]["activo"] == "propio-jev"
    assert cliente.post("/api/gemini-key", json={"key": GEMINI_PROPIA}).json() == {"gemini_key": True}
    assert estado(cliente)["redaccion"]["activo"] == "propio-gemini"


def test_jev_se_elige_aparte_de_quien_redacta(cliente, administracion):
    agregar(cliente, tipo="gemini", clave=GEMINI_PROPIA)
    agregar(cliente, tipo="jev", clave=JEV_PROPIA, modelo="jev-propio")
    e = estado(cliente)
    assert por_id(e["redaccion"])[e["redaccion"]["activo"]]["tipo"] == "gemini"
    assert por_id(e["jev"])[e["jev"]["activo"]]["modelo"] == "jev-propio"
    assert cliente.put("/api/ia/proveedores/admin-jev/activo").json()["jev"]["activo"] == "admin-jev"
    assert estado(cliente)["redaccion"]["activo"] != "admin-anthropic"
    assert cliente.get("/api/estado-servidor").json()["jev_key"] is True


def test_las_claves_que_no_sirven_se_rechazan_sin_repetirlas(cliente, administracion):
    casos = [
        ({"tipo": "anthropic", "clave": "   "}, "no puede estar vacía"),
        ({"tipo": "anthropic", "clave": "AIzaSECRETO-no-es-de-anthropic"}, "«sk-ant-»"),
        ({"tipo": "gemini", "clave": "AIza SECRETO con espacio"}, "ASCII"),
        ({"tipo": "jev", "clave": "SECRETO" + "x" * 2000}, "demasiado larga"),
        ({"tipo": "anthropic", "clave": PROPIA, "modelo": "gpt-9"}, "Modelo no permitido"),
        ({"tipo": "anthropic", "clave": PROPIA, "nombre": "n" * 200}, "hasta 40"),
        ({"tipo": "jev", "clave": JEV_PROPIA, "modelo": "con espacios"}, "modelo de Jev"),
    ]
    for cuerpo, texto in casos:
        r = cliente.post("/api/ia/proveedores", json=cuerpo)
        assert r.status_code == 422 and texto in r.json()["detail"], cuerpo
        assert "SECRETO" not in r.text and PROPIA not in r.text
    assert proveedores.propios() == []
    r = cliente.post("/api/ia/proveedores", json={"tipo": "anthropic", "clave": ["SECRETO"]})
    assert r.status_code == 422 and "SECRETO" not in r.text


def test_hay_un_tope_de_proveedores_propios(cliente, administracion):
    for n in range(proveedores.MAX_PROPIOS):
        assert agregar(cliente, clave=f"sk-ant-clave-{n:04d}-de-prueba").status_code == 201
    r = agregar(cliente)
    assert r.status_code == 409 and "quite uno" in r.json()["detail"]


def test_si_la_administracion_no_permite_propios_no_se_agregan_y_el_estado_lo_dice(cliente, administracion, monkeypatch):
    monkeypatch.setenv("TUTELA2_PROVEEDORES_PROPIOS", "bloqueados")
    assert estado(cliente)["propios_permitidos"] is False
    r = agregar(cliente)
    assert r.status_code == 403 and "no permite" in r.json()["detail"]
    assert cliente.post("/api/api-key", json={"key": PROPIA}).status_code == 403
    assert proveedores.propios() == []


def test_un_reinicio_del_servidor_vuelve_a_la_administracion(cliente, administracion):
    agregar(cliente)
    proveedores.reiniciar()
    e = estado(cliente)
    assert e["redaccion"]["activo"] == "admin-anthropic" and len(e["redaccion"]["proveedores"]) == 1
    assert cliente.get("/api/estado-servidor").json()["clave_origen"] == "administracion"


def test_los_dos_proveedores_de_la_administracion_se_eligen_sin_pedir_claves(cliente, administracion, monkeypatch, archivo):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-clave-de-la-administracion")
    e = estado(cliente)
    assert [p["id"] for p in e["redaccion"]["proveedores"]] == ["admin-anthropic", "admin-gemini"]
    assert [p["predeterminado"] for p in e["redaccion"]["proveedores"]] == [True, False]
    r = cliente.put("/api/ia/proveedores/admin-gemini/activo")
    assert r.json()["redaccion"]["activo"] == "admin-gemini"
    assert cliente.get("/api/estado-servidor").json()["proveedor"] == "gemini"
    assert json.loads(archivo.read_text(encoding="utf-8")) == {"proveedor": "gemini"}
    cliente.put("/api/ia/proveedores/admin-anthropic/activo")
    assert not archivo.exists() or "proveedor" not in json.loads(archivo.read_text(encoding="utf-8"))
    assert cliente.get("/api/estado-servidor").json()["proveedor"] == "anthropic"


def test_elegir_el_predeterminado_es_seguir_a_la_administracion_y_un_cambio_en_la_consola_rige(cliente, administracion, monkeypatch, archivo):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-clave-de-la-administracion")
    monkeypatch.setenv("TUTELA2_PROVEEDOR_LLM", "gemini")
    cliente.put("/api/ia/proveedores/admin-gemini/activo")
    assert not archivo.exists() or "proveedor" not in json.loads(archivo.read_text(encoding="utf-8"))
    monkeypatch.setenv("TUTELA2_PROVEEDOR_LLM", "anthropic")
    assert cliente.get("/api/estado-servidor").json()["proveedor"] == "anthropic"


def test_un_ajuste_guardado_antes_no_tapa_lo_que_la_administracion_cambia_despues(cliente, administracion, archivo, monkeypatch):
    archivo.parent.mkdir(parents=True)
    archivo.write_text(json.dumps({"modelo": "claude-opus-5-5", "jev": {"modo": "apagado"}, "effort": "low"}), encoding="utf-8")
    assert cliente.get("/api/ia").json()["modelo"] == "claude-opus-5-5"
    assert estado(cliente)["ajustes_guardados"] == []
    monkeypatch.setenv("TUTELA2_MODELO", "claude-sonnet-5-5")
    monkeypatch.setenv("TUTELA2_JEV_MODO", "sombra")
    ia = cliente.get("/api/ia").json()
    assert ia["modelo"] == "claude-sonnet-5-5" and ia["jev"]["modo"] == "sombra" and ia["effort"] == "low"
    assert ia["origen"]["modelo"] == {"fuente": "entorno", "variable": "TUTELA2_MODELO"}
    assert ia["origen"]["effort"]["fuente"] == "guardado"
    assert cliente.get("/api/estado-servidor").json()["modelo"] == "claude-sonnet-5-5"
    ajustes = {a["campo"]: a for a in estado(cliente)["ajustes_guardados"]}
    assert set(ajustes) == {"modelo", "jev.modo"}
    assert ajustes["modelo"] == {
        "campo": "modelo", "etiqueta": "Modelo de Anthropic", "guardado": "claude-opus-5-5", "administracion": "claude-sonnet-5-5",
        "variable": "TUTELA2_MODELO", "rige": False,
    }


def test_un_ajuste_que_el_usuario_fija_a_proposito_si_rige_y_se_ve(cliente, administracion, archivo, monkeypatch):
    monkeypatch.setenv("TUTELA2_MODELO", "claude-sonnet-5-5")
    assert cliente.put("/api/ia", json={"modelo": "claude-haiku-5-5"}).status_code == 200
    assert json.loads(archivo.read_text(encoding="utf-8")) == {"modelo": "claude-haiku-5-5", "fijadas": ["modelo"]}
    assert cliente.get("/api/estado-servidor").json()["modelo"] == "claude-haiku-5-5"
    [ajuste] = estado(cliente)["ajustes_guardados"]
    assert ajuste["rige"] is True and ajuste["guardado"] == "claude-haiku-5-5" and ajuste["administracion"] == "claude-sonnet-5-5"


def test_guardar_algo_que_la_administracion_no_fija_no_lo_marca_y_si_despues_lo_fija_ya_no_rige(cliente, administracion, archivo, monkeypatch):
    assert cliente.put("/api/ia", json={"effort": "low"}).status_code == 200
    assert json.loads(archivo.read_text(encoding="utf-8")) == {"effort": "low"}
    monkeypatch.setenv("TUTELA2_EFFORT", "high")
    assert cliente.get("/api/ia").json()["effort"] == "high"
    assert [(a["campo"], a["rige"]) for a in estado(cliente)["ajustes_guardados"]] == [("effort", False)]


def test_restablecer_borra_lo_guardado_que_la_administracion_tambien_fija_y_deja_lo_demas(cliente, administracion, archivo, monkeypatch):
    archivo.parent.mkdir(parents=True)
    archivo.write_text(json.dumps({"modelo": "claude-opus-5-5", "effort": "low", "max_tokens": 8000, "fijadas": ["effort"]}), encoding="utf-8")
    monkeypatch.setenv("TUTELA2_MODELO", "claude-sonnet-5-5")
    monkeypatch.setenv("TUTELA2_EFFORT", "high")
    assert {a["campo"] for a in estado(cliente)["ajustes_guardados"]} == {"modelo", "effort"}
    r = cliente.post("/api/ia/restablecer")
    assert r.status_code == 200 and r.json()["ajustes_guardados"] == []
    assert json.loads(archivo.read_text(encoding="utf-8")) == {"max_tokens": 8000}
    ia = cliente.get("/api/ia").json()
    assert ia["modelo"] == "claude-sonnet-5-5" and ia["effort"] == "high" and ia["max_tokens"] == 8000


def test_sin_nada_guardado_restablecer_no_crea_el_archivo(cliente, administracion, archivo):
    assert cliente.post("/api/ia/restablecer").status_code == 200
    assert not archivo.exists()


def test_el_archivo_de_preferencias_sigue_siendo_valido_con_o_sin_la_anotacion(cliente, administracion, archivo, monkeypatch):
    monkeypatch.setenv("TUTELA2_MODELO", "claude-sonnet-5-5")
    cliente.put("/api/ia", json={"modelo": "claude-haiku-5-5"})
    assert cliente.get("/api/ia").json()["aviso"] is None
    archivo.write_text(json.dumps({"modelo": "claude-haiku-5-5", "fijadas": "no es una lista"}), encoding="utf-8")
    ia = cliente.get("/api/ia").json()
    assert ia["aviso"] is None and ia["modelo"] == "claude-sonnet-5-5"


def test_la_clave_nunca_llega_al_disco(cliente, administracion, tmp_path):
    agregar(cliente)
    agregar(cliente, tipo="jev", clave=JEV_PROPIA)
    cliente.put("/api/ia", json={"effort": "low"})
    for ruta in tmp_path.rglob("*"):
        if ruta.is_file():
            contenido = ruta.read_bytes()
            assert not any(secreto.encode() in contenido for secreto in SECRETOS), ruta


def test_el_registro_del_servidor_no_lleva_claves(cliente, administracion, caplog):
    import logging

    with caplog.at_level(logging.DEBUG):
        agregar(cliente)
        cliente.post("/api/ia/proveedores", json={"tipo": "anthropic", "clave": "SECRETO con espacio"})
        cliente.delete("/api/ia/proveedores/admin-anthropic")
        proveedores.registrar_arranque()
    sin_claves(caplog.text)
    assert "SECRETO" not in caplog.text
    assert "anthropic=lista" in caplog.text


def test_el_cli_dice_el_estado_de_la_administracion_sin_claves_y_sale_con_0_solo_si_el_predeterminado_esta_listo(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path))
    assert cli.main(["proveedores"]) == 1
    texto = capsys.readouterr().out
    assert "Anthropic (predeterminado): sin clave" in texto and "Jev (TypeSafe AI): sin clave" in texto
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    assert cli.main(["proveedores", "--json"]) == 0
    datos = json.loads(capsys.readouterr().out)
    assert datos["version"] == 1 and datos["redaccion"]["predeterminado"] == "admin-anthropic"
    assert datos["redaccion"]["proveedores"] == [{"id": "admin-anthropic", "tipo": "anthropic", "origen": "env", "estado": "lista", "predeterminado": True}]
    assert datos["jev"]["proveedores"][0]["estado"] == "sin_clave" and datos["propios_permitidos"] is True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "con espacio")
    assert cli.main(["proveedores", "--json"]) == 1
    assert "espacio" not in capsys.readouterr().out
    monkeypatch.setenv("TUTELA2_PROVEEDOR_LLM", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-clave-de-la-administracion")
    assert cli.main(["proveedores"]) == 0
    assert "AIza" not in capsys.readouterr().out


def test_el_cli_no_hace_llamadas_de_red_ni_lee_mas_que_el_entorno_los_archivos_y_las_preferencias(monkeypatch, tmp_path, red_bloqueada):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path))
    monkeypatch.setenv("JEV_API_KEY_FILE", str(tmp_path / "no_existe"))
    cli.main(["proveedores", "--json"])
    assert red_bloqueada == []


def test_guardar_el_mismo_valor_que_fija_la_administracion_no_es_un_ajuste_y_no_la_tapa_despues(cliente, administracion, archivo, monkeypatch):
    monkeypatch.setenv("TUTELA2_MODELO", "claude-sonnet-5-5")
    leido = cliente.get("/api/ia").json()
    assert cliente.put("/api/ia", json=leido).status_code == 200
    assert "fijadas" not in json.loads(archivo.read_text(encoding="utf-8"))
    monkeypatch.setenv("TUTELA2_MODELO", "claude-haiku-5-5")
    assert cliente.get("/api/estado-servidor").json()["modelo"] == "claude-haiku-5-5"
    cliente.put("/api/ia", json={"modelo": "claude-opus-5-5"})
    assert json.loads(archivo.read_text(encoding="utf-8"))["fijadas"] == ["modelo"]
    cliente.put("/api/ia", json={"modelo": "claude-haiku-5-5"})
    assert "fijadas" not in json.loads(archivo.read_text(encoding="utf-8"))
