"""#266: el código del sistema de reparto («SIN DOCUMENTO- MIGRA SD…») dentro del nombre de la parte.

Todo es sintético: partes, radicados y textos inventados. Las pruebas de la limpieza usan nombres con palabras parecidas a los marcadores
(«Migraciones Colombia», «Sindicato…») para fijar que solo se quita el marcador completo.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_entidades import ACCIONADA, ESCRITO_UNA, ingesta_con
from test_graph import AUTO, DECISION, FALLO_DOCX, ClienteCaso, cfg, hilo, verificador  # noqa: F401  (fixtures)
from test_ingest import ACTA, P1, escribir, ingerir

from docx import Document
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tutela2 import api, expediente, graph, ingest, llm, render
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient
from tutela2.marcadores_reparto import limpiar_metadatos, limpiar_nombre, limpiar_nombres
from tutela2.models import DatosAuto, Ingesta, Metadatos, MetadatosLLM

LIMPIO = "EMPRESA FICTICIA S.A.S."
SUCIO = "SIN DOCUMENTO- MIGRA SD0000990108625 " + LIMPIO
MARCADORES = ("SIN DOCUMENTO", "MIGRA", "SD0000990108625")


@pytest.mark.parametrize(
    "sucio,limpio",
    [
        (SUCIO, LIMPIO),
        ("Sin Documento- Migra SD0000990108625 Empresa Ficticia S.A.S.", "Empresa Ficticia S.A.S."),
        ("SIN DOCUMENTO-MIGRA SD0000990108625 " + LIMPIO, LIMPIO),
        ("SIN DOCUMENTO – MIGRA  SD0000990108625   " + LIMPIO, LIMPIO),
        ("SIN DOCUMENTO: SD0000990108625 " + LIMPIO, LIMPIO),
        ("SIN DOCUMENTO MIGRA " + LIMPIO, LIMPIO),
        ("SIN DOCUMENTO " + LIMPIO, LIMPIO),
        ("MIGRA SD0000990108625 " + LIMPIO, LIMPIO),
        ("SD0000990108625 " + LIMPIO, LIMPIO),
        ("SD0000990108625 MIGRA " + LIMPIO, LIMPIO),
        ("SD0000990108625 SIN DOCUMENTO- MIGRA " + LIMPIO, LIMPIO),
        ("SD0000990108625" + LIMPIO, LIMPIO),
        (LIMPIO + " SD0000990108625", LIMPIO),
        ("EMPRESA SD0000990108625 FICTICIA S.A.S.", "EMPRESA FICTICIA S.A.S."),
        ("NIT 900.000.412-0 " + LIMPIO, LIMPIO),
        ("NIT: 900000412 - 0 " + LIMPIO, LIMPIO),
        ("N.I.T. 900000412 " + LIMPIO, LIMPIO),
        ("C.C. 43.999.101 ANA PRUEBA UNO", "ANA PRUEBA UNO"),
        ("CC 43999101 ANA PRUEBA UNO", "ANA PRUEBA UNO"),
        ("CÉDULA DE CIUDADANÍA No. 43.999.101 ANA PRUEBA UNO", "ANA PRUEBA UNO"),
        ("43.999.101 ANA PRUEBA UNO", "ANA PRUEBA UNO"),
        ("900000412-0 " + LIMPIO, LIMPIO),
        ("SIN DOCUMENTO- MIGRA SD0000990108625 NIT 900.000.412-0 " + LIMPIO, LIMPIO),
        ("   SIN DOCUMENTO- MIGRA SD0000990108625   " + LIMPIO + "  ", LIMPIO),
    ],
)
def test_los_marcadores_del_sistema_de_reparto_se_quitan_del_nombre(sucio, limpio):
    assert limpiar_nombre(sucio) == limpio
    assert limpiar_nombre(limpiar_nombre(sucio)) == limpiar_nombre(sucio)


@pytest.mark.parametrize(
    "nombre",
    [
        "Migraciones Colombia S.A.S.",
        "MIGRACIONES COLOMBIA",
        "Migración y Extranjería Ejemplo",
        "SINDICATO DE TRABAJADORES DE EJEMPLO",
        "Sindicato Sin Documento Ltda",
        "Sin Fronteras Fundación",
        "SIN FRONTERAS S.A.S.",
        "Documentos Seguros S.A.S.",
        "DOCUMENTO Y SERVICIOS S.A.",
        "SD Ingeniería S.A.S.",
        "SDS Ltda",
        "SD1234 Ingeniería",
        "Migra Tech SD1234 Ltda",
        "MIGRA S.A.S.",
        "Migra Ejemplo S.A.",
        "NIT Soluciones S.A.S.",
        "PASAPORTE AB1234567 ANA PRUEBA UNO",
        "NIT",
        "Nitrogenados de Ejemplo S.A.",
        "CC Electronics S.A.S.",
        "Centro CE de Ejemplo",
        "3M Colombia S.A.",
        "1.000 Ingenieros S.A.S.",
        "Grupo 24 Horas S.A.",
        "Compañía 2000 S.A.",
        "Industrias Cobalto SAS",
        "Industrias  Cobalto   S.A.S. ",
        "",
    ],
)
def test_un_nombre_con_palabras_parecidas_a_los_marcadores_no_se_toca(nombre):
    assert limpiar_nombre(nombre) == nombre


@pytest.mark.parametrize("solo_marcadores", ["SIN DOCUMENTO", "SIN DOCUMENTO- MIGRA SD0000990108625", "SD0000990108625", "NIT 900.000.412-0", "43.999.101"])
def test_si_solo_habia_marcadores_no_queda_nombre(solo_marcadores):
    assert limpiar_nombre(solo_marcadores) == ""
    assert limpiar_nombres([solo_marcadores, "OTRA S.A."]) == ["OTRA S.A."]


def test_una_lista_sin_marcadores_se_devuelve_tal_cual_y_con_ellos_se_limpia_sin_repetidos():
    lista = ["Industrias  Cobalto S.A.S.", "Industrias  Cobalto S.A.S."]
    assert limpiar_nombres(lista) is lista
    assert limpiar_nombres([SUCIO, LIMPIO, "OTRA S.A."]) == [LIMPIO, "OTRA S.A."]
    assert limpiar_nombres([{"no": "es un nombre"}]) == [{"no": "es un nombre"}]


def test_los_metadatos_crudos_se_limpian_en_una_copia_sin_tocar_lo_demas():
    crudo = {"accionante": "C.C. 43.999.101 ANA PRUEBA UNO", "accionadas": [SUCIO], "vinculadas": ["Migraciones Colombia"], "juzgado_a_quo": "SD0000990108625 X"}
    limpio = limpiar_metadatos(crudo)
    assert limpio == {"accionante": "ANA PRUEBA UNO", "accionadas": [LIMPIO], "vinculadas": ["Migraciones Colombia"], "juzgado_a_quo": "SD0000990108625 X"}
    assert crudo["accionadas"] == [SUCIO]
    ya_limpio = {"accionadas": [LIMPIO]}
    assert limpiar_metadatos(ya_limpio) is ya_limpio and limpiar_metadatos(None) is None and limpiar_metadatos("x") == "x"


# --- la lectura del acta de reparto ------------------------------------------------------------------------------------------


def linea(tipo="", identificacion="", nombre="", apellido="", parte=""):
    return f"{tipo:24}{identificacion:18}{nombre:22}{apellido:22}{parte}".rstrip()


def tabla(*filas: str) -> str:
    return "\n".join([linea("TIPO ID", "IDENTIFICACIÓN", "NOMBRE", "APELLIDO", "PARTE"), *filas, "GENERADO AUTOMÁTICAMENTE"])


ANA = linea("CÉDULA DE CIUDADANIA", "12345678", "ANA", "PRUEBA UNO", "DEMANDANTE/ACCIONANTE")


def fila_accionada(tipo, identificacion, nombre, apellido=""):
    return [linea(tipo, identificacion, nombre, apellido, "DEMANDADO/INDICIADO/CAUS"), linea(parte="ANTE")]


@pytest.mark.parametrize(
    "tipo,identificacion,nombre,apellido,esperada",
    [
        ("SIN DOCUMENTO- MIGRA", "SD0000990108625", "EMPRESA FICTICIA S.A.S.", "", LIMPIO),
        ("SIN DOCUMENTO-", "SD0000990108625", "EMPRESA FICTICIA", "DE EJEMPLO S.A.S.", "EMPRESA FICTICIA DE EJEMPLO S.A.S."),
        ("SIN DOCUMENTO", "SD0000990108625", "EMPRESA FICTICIA S.A.S.", "", LIMPIO),
        ("SIN DOCUMENTO", "", "SDEMPRESA FICTICIA S.A.S.", "", LIMPIO),
        ("NIT", "900000412", "MIGRACIONES COLOMBIA", "SINDICATO S.A.S.", "MIGRACIONES COLOMBIA SINDICATO S.A.S."),
        ("NIT", "900000412", "SD INGENIERIA S.A.S.", "", "SD INGENIERIA S.A.S."),
    ],
)
def test_el_acta_con_el_tipo_de_documento_del_sistema_de_reparto_no_deja_marcadores_en_la_accionada(tipo, identificacion, nombre, apellido, esperada):
    acc, dem = ingest._partes_tabla(tabla(ANA, *fila_accionada(tipo, identificacion, nombre, apellido)))
    assert acc == ["ANA PRUEBA UNO"] and dem == [esperada]


def test_el_acta_con_el_marcador_en_el_accionante_tampoco_lo_deja_en_el_nombre():
    texto = tabla(
        linea("SIN DOCUMENTO- MIGRA", "SD0000990108625", "ANA", "PRUEBA UNO", "DEMANDANTE/ACCIONANTE"),
        *fila_accionada("NIT", "900000412", "EMPRESA FICTICIA S.A.S."),
    )
    assert ingest._partes_tabla(texto) == (["ANA PRUEBA UNO"], [LIMPIO])


def test_el_marcador_pegado_al_nombre_en_una_sola_celda_se_quita():
    texto = "TIPO ID IDENTIFICACIÓN NOMBRE APELLIDO PARTE\n" + f"{SUCIO} DEMANDADO/INDICIADO/CAUSANTE\n"
    assert ingest._partes_tabla(texto) == ([], [LIMPIO])


def test_las_etiquetas_del_fallo_o_del_auto_tampoco_dejan_marcadores():
    texto = f"Accionante: ANA PRUEBA UNO\nAccionado: {SUCIO}\n"
    assert ingest._partes_etiquetas(texto) == (["ANA PRUEBA UNO"], [LIMPIO])
    assert ingest._partes_etiquetas("Accionado: SIN DOCUMENTO- MIGRA SD0000990108625\n") == ([], [])


def acta_con(*filas: str) -> str:
    cabecera = ACTA.split("        TIPO ID", 1)[0]
    return cabecera.format(rad="{rad}", clase="{clase}") + tabla(ANA, *filas) + "\n"


def caso_con_acta(base: Path, filas: list[str]) -> Ingesta:
    from test_ingest import CUI, ESCRITO, caso_sintetico

    caso_sintetico(base)
    acta = acta_con(*filas)
    escribir(base, P1 + "001ActaReparto.txt", acta.format(rad=CUI, clase="TUTELA"))
    escribir(base, P1 + "008Acta.txt", acta.format(rad=CUI[:21] + "01", clase="IMPUGNACIÓN TUTELA"))
    escribir(base, P1 + "002Escrito.txt", ESCRITO.replace("Accionante: MARIA PRUEBA", f"Accionante: ANA PRUEBA UNO\nAccionada: {LIMPIO}"))
    return ingerir(base, Config())


def test_la_ingesta_de_un_acta_con_el_marcador_da_la_accionada_limpia(tmp_path):
    ing = caso_con_acta(tmp_path, fila_accionada("SIN DOCUMENTO- MIGRA", "SD0000990108625", "EMPRESA FICTICIA S.A.S."))
    assert ing.metadatos.accionadas == [LIMPIO]
    assert ing.metadatos.accionante == "ANA PRUEBA UNO"
    assert not [a for a in ing.alertas if "nombre" in a and "acta" in a]
    assert not any(m in json.dumps(ing.model_dump(mode="json")["metadatos"], ensure_ascii=False) for m in MARCADORES)


# --- los modelos limpian al leer: los casos de antes no se reescriben ---------------------------------------------------------


def test_los_metadatos_que_se_leen_de_un_caso_anterior_salen_limpios():
    leido = Metadatos.model_validate({"accionante": "SIN DOCUMENTO- MIGRA SD0000990108625 ANA PRUEBA UNO", "accionadas": [SUCIO, "OTRA S.A."], "vinculadas": [SUCIO]})
    assert (leido.accionante, leido.accionadas, leido.vinculadas) == ("ANA PRUEBA UNO", [LIMPIO, "OTRA S.A."], [LIMPIO])
    assert Metadatos.model_validate({"accionante": "SD0000990108625"}).accionante is None
    assert Metadatos(accionadas=["Migraciones Colombia"]).accionadas == ["Migraciones Colombia"]


def test_el_modelo_que_copia_el_marcador_del_acta_no_lo_mete_en_los_metadatos():
    crudo = {"accionante": "", "accionadas": [SUCIO], "vinculadas": ["Migraciones Colombia"]}
    leido = MetadatosLLM.model_validate_json(json.dumps(crudo))
    assert leido.accionadas == [LIMPIO] and leido.vinculadas == ["Migraciones Colombia"]
    assert MetadatosLLM(accionadas=[SUCIO], accionante="SD0000990108625").model_dump()["accionante"] == ""


def test_el_auto_guardado_con_el_nombre_sucio_se_lee_limpio():
    leido = DatosAuto.model_validate({"accionada": f"{SUCIO}; OTRA S.A.", "accionante": "SIN DOCUMENTO- MIGRA SD0000990108625 ANA PRUEBA UNO"})
    assert leido.accionada == f"{LIMPIO}; OTRA S.A." and leido.accionante == "ANA PRUEBA UNO"
    assert DatosAuto.model_validate({"accionada": "Migraciones Colombia; Sindicato Ejemplo"}).accionada == "Migraciones Colombia; Sindicato Ejemplo"


def test_el_resumen_de_un_estado_anterior_muestra_el_nombre_limpio_sin_tocar_el_estado():
    valores = {"metadatos": {"accionante": "ANA PRUEBA UNO", "accionadas": [SUCIO]}, "alertas": {}}
    assert api._resumen(valores)["metadatos"]["accionadas"] == [LIMPIO]
    assert valores["metadatos"]["accionadas"] == [SUCIO]
    estado = {"metadatos": {"accionadas": [SUCIO], "vinculadas": []}, "apertura": {"reparos": []}}
    assert graph._payload_decision(estado)["accionadas"] == [LIMPIO]
    assert estado["metadatos"]["accionadas"] == [SUCIO]


# --- el encabezado, el auto, el oficio y los correos llevan el nombre limpio ---------------------------------------------------


def texto_de(ruta) -> str:
    doc = Document(str(ruta))
    return "\n".join([*(p.text for p in doc.paragraphs), *(c.text for t in doc.tables for f in t.rows for c in f.cells)])


DOCUMENTOS = (FALLO_DOCX, AUTO, "por_radicar/OficioRemiteCorteConstitucional.docx", "borradores_correo/NotificacionFalloPartes.docx")


def ingesta_de_un_caso_anterior() -> Ingesta:
    """Como la deja caso.json de un caso leído antes del arreglo: el nombre de la accionada trae el marcador del sistema de reparto."""
    ing = ingesta_con(ESCRITO_UNA.replace(ACCIONADA, LIMPIO), [LIMPIO])
    crudo = json.loads(ing.model_dump_json())
    crudo["metadatos"]["accionadas"] = [SUCIO]
    return Ingesta.model_validate_json(json.dumps(crudo))


def correr_hasta_el_fallo(cfg, tmp_path, ing, cliente):
    g = graph.construir(cfg, cliente, InMemorySaver())
    h = hilo()
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ing), h, durability="sync")
    g.invoke(Command(resume=DECISION), h, durability="sync")
    return g.get_state(h).values


def test_un_caso_con_el_marcador_en_caso_json_imprime_el_nombre_limpio_en_todos_los_documentos(cfg, tmp_path):
    ing = ingesta_de_un_caso_anterior()
    assert ing.metadatos.accionadas == [LIMPIO]
    valores = correr_hasta_el_fallo(cfg, tmp_path, ing, ClienteCaso(FakeClient(), accionadas=["Empresa Ficticia S.A.S."]))

    assert valores["metadatos"]["accionadas"] == [LIMPIO]
    assert not [m for m in valores["alertas"]["apertura"] if "campo accionadas" in m]
    for nombre in DOCUMENTOS:
        texto = texto_de(tmp_path / "caso-1" / "salidas" / nombre)
        assert LIMPIO in texto.upper(), nombre
        assert not any(m in texto.upper() for m in MARCADORES), nombre


def test_un_estado_anterior_con_el_marcador_regenera_el_fallo_con_el_nombre_limpio(cfg, tmp_path):
    ing = ingesta_con(ESCRITO_UNA.replace(ACCIONADA, LIMPIO), [LIMPIO])
    valores = correr_hasta_el_fallo(cfg, tmp_path, ing, ClienteCaso(FakeClient(), accionadas=["Empresa Ficticia S.A.S."]))
    sucio = {**valores, "metadatos": {**valores["metadatos"], "accionadas": [SUCIO]}}
    assert LIMPIO in render._leer(sucio).md.accionadas
    assert all(not any(m in a.upper() for m in MARCADORES) for a in render._leer(sucio).md.accionadas)


@pytest.fixture
def caso(tmp_path, monkeypatch):
    carpeta = tmp_path / "caso-api"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_con(ESCRITO_UNA.replace(ACCIONADA, LIMPIO), [LIMPIO]), raising=False)
    monkeypatch.setattr(llm, "cliente_para", lambda c: ClienteCaso(FakeClient(), accionadas=["Empresa Ficticia S.A.S."]))
    return carpeta


def ensuciar(archivo: Path, de: str, a: str) -> bytes:
    texto = archivo.read_text(encoding="utf-8")
    assert de in texto, archivo
    archivo.write_text(texto.replace(de, a), encoding="utf-8")
    return archivo.read_bytes()


def test_un_caso_con_archivos_sucios_se_lee_limpio_sin_reescribirlos(caso):
    assert api.nuevo(caso)["ok"]
    ensuciar(caso / "caso.json", f'"{LIMPIO}"', f'"{SUCIO}"')
    (caso / "auto.json").write_text(json.dumps({"accionante": "Marta Ejemplo", "accionada": f"{SUCIO}; OTRA S.A.", "accionada_revisada": True}), encoding="utf-8")
    antes = {n: (caso / n).read_bytes() for n in ("caso.json", "auto.json")}

    guardado = expediente.leer_auto(caso)
    assert guardado.accionada == f"{LIMPIO}; OTRA S.A."
    assert expediente.metadatos_con_partes(Ingesta.model_validate_json((caso / "caso.json").read_text(encoding="utf-8")).metadatos, guardado).accionadas == [LIMPIO, "OTRA S.A."]
    resumen = api._resumen_ingesta(caso, Ingesta.model_validate_json((caso / "caso.json").read_text(encoding="utf-8")))
    assert resumen["metadatos"]["accionadas"] == [LIMPIO, "OTRA S.A."]
    assert resumen["auto"]["accionada"] == f"{LIMPIO}; OTRA S.A."
    assert not any(m in json.dumps(resumen, ensure_ascii=False).upper() for m in MARCADORES)
    assert {n: (caso / n).read_bytes() for n in antes} == antes


def test_un_caso_sin_decidir_cuyo_caso_json_trae_el_marcador_termina_con_el_nombre_limpio_en_los_documentos(caso):
    assert api.nuevo(caso)["ok"]
    ensuciar(caso / "caso.json", f'"{LIMPIO}"', f'"{SUCIO}"')
    resumen = api.iniciar(caso)["resumen"]
    assert resumen["metadatos"]["accionadas"] == [LIMPIO]
    fin = api.decidir(caso, DECISION)
    assert fin["ok"] and fin["estado"] == "terminado", fin["error"]
    for nombre in DOCUMENTOS:
        texto = texto_de(caso / "salidas" / nombre).upper()
        assert LIMPIO in texto and not any(m in texto for m in MARCADORES), nombre
