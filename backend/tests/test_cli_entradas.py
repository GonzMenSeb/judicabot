from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_graph import DECISION, Verificador, ingesta_sintetica
from rendimiento import escalar

from tutela2 import api, cli, ingest
from tutela2 import citas as citas_real
from tutela2.config import Config, LLMConfig

BACKEND = Path(__file__).resolve().parents[1]
INCOMPLETA = {"accion": "decidir", "resultado": "REVOCAR"}


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


@pytest.fixture
def caso(tmp_path, monkeypatch) -> Path:
    carpeta = tmp_path / "caso-cli"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    real = ingest.reaplicar
    monkeypatch.setattr(ingest, "reaplicar", lambda ing, roles: real(ing, roles).model_copy(update={"metadatos": ing.metadatos}))
    return carpeta


@pytest.fixture
def esperando_decision(caso) -> Path:
    assert api.nuevo(caso)["ok"]
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    return caso


def _rechazada(capsys, *args: str) -> str:
    with pytest.raises(SystemExit) as salida:
        cli.main(list(args))
    assert salida.value.code == 2
    leido = capsys.readouterr()
    assert leido.out == "" and "Traceback" not in leido.err
    return leido.err


def _ejecutada(capsys, *args: str) -> tuple[int, dict, str]:
    codigo = cli.main(list(args))
    leido = capsys.readouterr()
    assert "Traceback" not in leido.err
    return codigo, json.loads(leido.out), leido.err


def _archivo(carpeta: Path, nombre: str, contenido: bytes | str) -> Path:
    ruta = carpeta / nombre
    ruta.write_bytes(contenido if isinstance(contenido, bytes) else contenido.encode("utf-8"))
    return ruta


# --- --caso ---


@pytest.mark.parametrize("comando", ["estado", "iniciar", "nuevo", "revisar", "continuar"])
def test_una_carpeta_de_caso_que_no_existe_termina_con_exit_2_sin_escribir_nada(tmp_path, capsys, comando):
    inexistente = tmp_path / "no_existe"
    err = _rechazada(capsys, comando, "--caso", str(inexistente))
    assert f"No existe la carpeta del caso: {inexistente}" in err
    assert not inexistente.exists()


def test_decidir_sobre_un_caso_que_no_existe_no_lee_ni_la_decision(tmp_path, capsys):
    err = _rechazada(capsys, "decidir", "--caso", str(tmp_path / "no_existe"), "--decision", str(tmp_path / "tampoco.json"))
    assert "No existe la carpeta del caso" in err


@pytest.mark.parametrize("comando", ["estado", "iniciar", "nuevo", "revisar", "continuar"])
def test_un_archivo_como_caso_termina_con_exit_2(tmp_path, capsys, comando):
    archivo = _archivo(tmp_path, "archivo.txt", "hola")
    err = _rechazada(capsys, comando, "--caso", str(archivo))
    assert "debe ser la carpeta del caso, no un archivo" in err
    assert archivo.read_text(encoding="utf-8") == "hola"


def test_nuevo_sobre_una_carpeta_ajena_sin_insumos_no_escribe_nada(tmp_path, capsys):
    vacia = tmp_path / "vacia"
    vacia.mkdir()
    assert "no existe" in _rechazada(capsys, "nuevo", "--caso", str(vacia))
    assert list(vacia.iterdir()) == []


def test_nuevo_con_la_carpeta_de_primera_instancia_en_lugar_de_la_del_caso_no_la_contamina(tmp_path, capsys):
    solo_1a = tmp_path / "solo1a"
    (solo_1a / "01PrimeraInstancia").mkdir(parents=True)
    (solo_1a / "01PrimeraInstancia" / "001.pdf").write_bytes(b"%PDF-1.4")
    err = _rechazada(capsys, "nuevo", "--caso", str(solo_1a))
    assert "insumos" in err and "01PrimeraInstancia" in err
    assert sorted(p.name for p in solo_1a.iterdir()) == ["01PrimeraInstancia"]


def test_nuevo_con_insumos_vacios_avisa_pero_sigue(caso, capsys):
    codigo, resultado, err = _ejecutada(capsys, "nuevo", "--caso", str(caso))
    assert codigo == 0 and resultado["ok"]
    assert "Aviso" in err and "insumos" in err


def test_estado_de_una_carpeta_de_caso_existente_sigue_respondiendo_sin_iniciar(caso, capsys):
    codigo, resultado, _ = _ejecutada(capsys, "estado", "--caso", str(caso))
    assert codigo == 0 and resultado["estado"] == "sin_iniciar"


# --- --decision ---


@pytest.mark.parametrize(
    ("contenido", "mensaje"),
    [
        (None, "no existe el archivo"),
        (b"", "está vacío"),
        (b"  \n", "está vacío"),
        (b"{bad", "no es JSON válido (línea 1, columna 2)"),
        (b"[]", "debe contener un objeto JSON ({...}), no una lista"),
        (b"null", "no null"),
        (b'"hola"', "no un texto"),
        (b"3", "no un número"),
        (b"{}", "contiene un objeto vacío"),
        ("{\"eje\": \"Secretaría\"}".encode("cp1252"), "no está en UTF-8"),
    ],
)
def test_una_decision_ilegible_termina_con_exit_2_y_un_mensaje_de_una_linea(esperando_decision, tmp_path, capsys, contenido, mensaje):
    ruta = tmp_path / "decision.json"
    if contenido is not None:
        ruta.write_bytes(contenido)
    err = _rechazada(capsys, "decidir", "--caso", str(esperando_decision), "--decision", str(ruta))
    assert "--decision:" in err and mensaje in err
    assert not (esperando_decision / "decision.json").exists()
    assert api.estado(esperando_decision)["estado"] == "esperando_decision"


def test_una_decision_guardada_con_bom_se_acepta(esperando_decision, tmp_path, capsys):
    ruta = _archivo(tmp_path, "decision.json", b"\xef\xbb\xbf" + json.dumps(DECISION).encode("utf-8"))
    codigo, resultado, _ = _ejecutada(capsys, "decidir", "--caso", str(esperando_decision), "--decision", str(ruta))
    assert codigo == 0 and resultado["estado"] == "terminado"


def test_una_decision_con_tildes_en_utf8_se_acepta(esperando_decision, tmp_path, capsys):
    decision = {**DECISION, "eje": DECISION["eje"] + " La Secretaría debe notificar a la accionante."}
    ruta = _archivo(tmp_path, "decision.json", json.dumps(decision, ensure_ascii=False))
    codigo, resultado, _ = _ejecutada(capsys, "decidir", "--caso", str(esperando_decision), "--decision", str(ruta))
    assert codigo == 0 and resultado["estado"] == "terminado"


def test_decidir_sin_la_opcion_decision_sigue_siendo_un_error_de_uso(esperando_decision, capsys):
    assert "--decision es obligatorio" in _rechazada(capsys, "decidir", "--caso", str(esperando_decision))


# --- decisión rechazada por validación ---


def test_la_api_marca_la_decision_rechazada_sin_cambiar_su_contrato(esperando_decision):
    r = api.decidir(esperando_decision, INCOMPLETA)
    assert r["ok"] and r["estado"] == "esperando_decision" and r["decision_rechazada"] is True
    assert r["payload"]["errores"]
    assert not (esperando_decision / "decision.json").exists()


def test_una_decision_aceptada_no_lleva_la_marca_de_rechazo(esperando_decision):
    r = api.decidir(esperando_decision, DECISION)
    assert r["estado"] == "terminado" and "decision_rechazada" not in r
    assert json.loads((esperando_decision / "decision.json").read_text(encoding="utf-8"))["resultado"] == "REVOCAR"


def test_una_decision_rechazada_no_pisa_la_decision_ya_guardada(esperando_decision):
    guardada = json.dumps({"accion": "rehacer_apertura", "instruccion": "Aclare el reparo."}).encode("utf-8")
    (esperando_decision / "decision.json").write_bytes(guardada)
    assert api.decidir(esperando_decision, INCOMPLETA)["decision_rechazada"] is True
    assert (esperando_decision / "decision.json").read_bytes() == guardada


def test_cli_decidir_con_una_decision_rechazada_sale_con_1_y_explica_por_que(esperando_decision, tmp_path, capsys):
    ruta = _archivo(tmp_path, "incompleta.json", json.dumps(INCOMPLETA))
    codigo, resultado, err = _ejecutada(capsys, "decidir", "--caso", str(esperando_decision), "--decision", str(ruta))
    assert codigo == 1 and resultado["ok"] is False and resultado["estado"] == "esperando_decision"
    assert resultado["error"].startswith("Su decisión no se aplicó: ")
    assert "Falta la decisión sustitutiva" in resultado["error"] and resultado["error"] in err
    assert not (esperando_decision / "decision.json").exists()

    ruta = _archivo(tmp_path, "completa.json", json.dumps(DECISION))
    codigo, resultado, _ = _ejecutada(capsys, "decidir", "--caso", str(esperando_decision), "--decision", str(ruta))
    assert codigo == 0 and resultado["estado"] == "terminado"
    assert (esperando_decision / "decision.json").is_file()


@pytest.mark.parametrize("invalida", [[], None, "hola", {}, 7])
def test_la_api_rechaza_una_decision_que_no_es_un_objeto_con_campos(esperando_decision, invalida):
    r = api.decidir(esperando_decision, invalida)
    assert r["ok"] is False and r["estado"] == "esperando_decision"
    assert r["error"].startswith("Falta la decisión") and "attribute" not in r["error"]
    assert not (esperando_decision / "decision.json").exists()


# --- --roles ---


@pytest.mark.parametrize(
    ("contenido", "mensaje"),
    [
        (b"[]", "no una lista"),
        (b'"hola"', "no un texto"),
        (b"{}", "contiene un objeto vacío"),
        (b"", "está vacío"),
        (b'{"1a-001": 3}', "cada documento debe llevar su rol como texto"),
        (b'{"1a-001": ["fallo_a_quo"]}', "cada documento debe llevar su rol como texto"),
    ],
)
def test_roles_con_forma_equivocada_terminan_con_exit_2(caso, tmp_path, capsys, contenido, mensaje):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "roles.json", contenido)
    err = _rechazada(capsys, "revisar", "--caso", str(caso), "--roles", str(ruta))
    assert "--roles:" in err and mensaje in err


def test_roles_con_bom_y_un_documento_valido_se_aplican(caso, tmp_path, capsys):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "roles.json", b"\xef\xbb\xbf" + json.dumps({"1a-003": "contestacion"}).encode("utf-8"))
    codigo, resultado, _ = _ejecutada(capsys, "revisar", "--caso", str(caso), "--roles", str(ruta))
    assert codigo == 0 and resultado["ok"]


def test_roles_con_un_documento_inexistente_responde_ok_false_y_exit_1(caso, tmp_path, capsys):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "roles.json", json.dumps({"1a-999": "fallo_a_quo"}))
    codigo, resultado, _ = _ejecutada(capsys, "revisar", "--caso", str(caso), "--roles", str(ruta))
    assert codigo == 1 and resultado["ok"] is False and "1a-999=fallo_a_quo" in resultado["error"]


def test_roles_inexistente_termina_con_exit_2(caso, tmp_path, capsys):
    err = _rechazada(capsys, "revisar", "--caso", str(caso), "--roles", str(tmp_path / "no_existe.json"))
    assert "--roles: no existe el archivo" in err


# --- --auto ---


def test_una_clave_del_auto_mal_escrita_se_rechaza_con_las_validas_y_no_guarda_nada(caso, tmp_path, capsys):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "auto.json", json.dumps({"fecha_reparo": "2026-01-01", "accionante": "Fulano"}))
    codigo, resultado, _ = _ejecutada(capsys, "revisar", "--caso", str(caso), "--auto", str(ruta))
    assert codigo == 1 and resultado["ok"] is False and resultado["estado"] == "revision"
    assert "fecha_reparo" in resultado["error"] and "fecha_reparto" in resultado["error"]
    assert not (caso / "auto.json").exists()


def test_una_fecha_del_auto_invalida_se_explica_en_espanol_por_campo(caso, tmp_path, capsys):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "auto.json", json.dumps({"fecha": "mañana"}))
    codigo, resultado, _ = _ejecutada(capsys, "revisar", "--caso", str(caso), "--auto", str(ruta))
    assert codigo == 1 and resultado["ok"] is False and resultado["estado"] == "revision"
    assert resultado["error"] == "La fecha del auto no es válida."
    assert resultado["errores"] == [{"campo": "auto.fecha", "mensaje": "La fecha del auto no es válida."}]
    assert "pydantic" not in resultado["error"] and "validation error" not in resultado["error"]
    assert not (caso / "auto.json").exists()


def test_un_valor_del_auto_que_no_es_texto_se_explica_por_campo(caso, tmp_path, capsys):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "auto.json", json.dumps({"accionante": 5}))
    codigo, resultado, _ = _ejecutada(capsys, "revisar", "--caso", str(caso), "--auto", str(ruta))
    assert codigo == 1 and resultado["error"] == "Datos del auto no válidos: accionante: debe ser texto."


def test_un_auto_invalido_no_deja_aplicados_los_roles_del_mismo_comando(caso, tmp_path, capsys):
    api.nuevo(caso)
    antes = (caso / "caso.json").read_bytes()
    roles = _archivo(tmp_path, "roles.json", json.dumps({"1a-003": "contestacion"}))
    auto = _archivo(tmp_path, "auto.json", json.dumps({"fecha": "mañana"}))
    codigo, resultado, _ = _ejecutada(capsys, "revisar", "--caso", str(caso), "--roles", str(roles), "--auto", str(auto))
    assert codigo == 1 and resultado["ok"] is False
    assert (caso / "caso.json").read_bytes() == antes


def test_un_auto_valido_se_guarda(caso, tmp_path, capsys):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "auto.json", json.dumps({"fecha_reparto": "2026-10-05", "accionante": "Marta Ejemplo"}))
    codigo, resultado, _ = _ejecutada(capsys, "revisar", "--caso", str(caso), "--auto", str(ruta))
    assert codigo == 0 and resultado["ok"]
    guardado = json.loads((caso / "auto.json").read_text(encoding="utf-8"))
    assert guardado["fecha_reparto"] == "2026-10-05" and guardado["accionante"] == "Marta Ejemplo"


@pytest.mark.parametrize("contenido", [b"[]", b"null", b"{}", b"", b"{bad"])
def test_un_auto_que_no_es_un_objeto_con_campos_termina_con_exit_2(caso, tmp_path, capsys, contenido):
    api.nuevo(caso)
    ruta = _archivo(tmp_path, "auto.json", contenido)
    assert "--auto:" in _rechazada(capsys, "revisar", "--caso", str(caso), "--auto", str(ruta))


def test_la_api_rechaza_un_auto_que_no_es_un_objeto(caso):
    api.nuevo(caso)
    r = api.revisar(caso, None, ["fecha"])
    assert r["ok"] is False and r["estado"] == "revision" and "objeto" in r["error"]


# --- continuar --forzar ---


def test_continuar_forzar_sigue_llegando_a_la_api(caso, monkeypatch, capsys):
    recibidos = []

    def espia(carpeta, forzar=False):
        recibidos.append(forzar)
        return {"ok": True, "estado": "esperando_decision"}

    monkeypatch.setattr(api, "continuar", espia)
    assert cli.main(["continuar", "--caso", str(caso), "--forzar"]) == 0
    assert cli.main(["continuar", "--caso", str(caso)]) == 0
    capsys.readouterr()
    assert recibidos == [True, False]


# --- el proceso real: exit code y stderr ---


def _tutela2(*args: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tutela2.cli", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=escalar(120),
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "TUTELA2_PROVEEDOR": "fake", "PYTHONPATH": str(BACKEND)},
    )


def test_el_proceso_termina_con_exit_2_y_sin_traceback_ante_rutas_y_archivos_equivocados(tmp_path):
    inexistente = _tutela2("estado", "--caso", str(tmp_path / "no_existe"), tmp_path=tmp_path)
    assert inexistente.returncode == 2 and inexistente.stdout == ""
    assert "No existe la carpeta del caso" in inexistente.stderr and "Traceback" not in inexistente.stderr

    caso = tmp_path / "caso"
    (caso / "insumos").mkdir(parents=True)
    malo = _archivo(tmp_path, "malo.json", b"{bad")
    decision = _tutela2("decidir", "--caso", str(caso), "--decision", str(malo), tmp_path=tmp_path)
    assert decision.returncode == 2 and decision.stdout == ""
    assert "no es JSON válido (línea 1, columna 2)" in decision.stderr and "Traceback" not in decision.stderr
