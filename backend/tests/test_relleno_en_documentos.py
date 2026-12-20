"""Red de seguridad al generar los documentos (#270): un marcador de relleno que llegue al estado no llega a un .docx ni a la vista.

El estado guardado de un caso redactado antes de este arreglo (o un texto que no pasó por la validación) puede traer el
marcador. Al generar el borrador, el fallo y los documentos del expediente, el marcador pasa a una marca ⟦FALTA: …⟧ resaltada,
los pendientes del informe lo citan y la última revisión de los .docx lista lo que aún se vea. Las siglas y los nombres de
archivo del expediente no se tocan.
"""

from __future__ import annotations

import pytest
from docx import Document

from test_expediente import _parrafos, _seccion_pendientes_del_informe
from test_graph import Verificador
from test_render import construir_estado, lineas
from tutela2 import citas as citas_real
from tutela2 import expediente, relleno, render, salidas
from tutela2.config import Config

PRINCIPAL = "02SegundaInstancia/C01Principal"
MARCA = relleno.MARCA_EN_DOCUMENTO
TOKEN_CASO, TOKEN_APERTURA, TOKEN_CONS, TOKEN_MD = "ARREGLO_PLACEHOLDER_NO_USAR", "NO_USAR", "{{nombre_del_accionante}}", "PLACEHOLDER"


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


def estado_con_marcadores() -> dict:
    e = construir_estado()
    e["caso"]["parrafos"][0]["texto"] += f" {TOKEN_CASO}"
    e["caso"]["conclusion"] += f" {TOKEN_CASO}_2"
    e["apertura"]["impugnacion"] += f" {TOKEN_APERTURA}"
    e["consideraciones"]["bloques"][0]["texto"] += f" {TOKEN_CONS}"
    e["metadatos"]["resultado_a_quo"] += f" {TOKEN_MD}"
    return e


def todo_el_texto(carpeta) -> dict[str, str]:
    raiz = salidas.raiz(carpeta)
    return {rel: "\n".join(_parrafos(raiz / rel)) for rel in salidas.listar(carpeta) if rel.endswith(".docx")}


def el_fallo(textos: dict[str, str]) -> str:
    return next(t for rel, t in textos.items() if "/003Fallo" in rel)


def test_el_estado_con_marcadores_genera_documentos_y_vista_sin_ellos_y_con_marca_visible(tmp_path):
    expediente.generar_final(tmp_path, estado_con_marcadores(), Config())

    textos = todo_el_texto(tmp_path)
    firmables = {rel: t for rel, t in textos.items() if not rel.startswith("trabajo/")}
    assert len(firmables) >= 4
    for rel, t in firmables.items():
        for marcador in (TOKEN_CASO, TOKEN_APERTURA, TOKEN_CONS, TOKEN_MD):
            assert marcador not in t, f"{marcador} llegó a {rel}"
    fallo = el_fallo(textos)
    assert fallo.count(MARCA) >= 5, "una marca por cada lugar del fallo donde estaba un marcador"
    vista = (tmp_path / "salidas" / PRINCIPAL / "fallo.vista.json").read_text(encoding="utf-8")
    assert not any(m in vista for m in (TOKEN_CASO, TOKEN_CONS)) and "texto de relleno del modelo" in vista


def test_el_resaltado_de_la_marca_es_el_de_los_demas_datos_por_completar(tmp_path):
    from docx.enum.text import WD_COLOR_INDEX

    expediente.generar_final(tmp_path, estado_con_marcadores(), Config())
    fallo = next((tmp_path / "salidas" / PRINCIPAL).glob("003Fallo*.docx"))
    resaltadas = [r.text for p in Document(fallo).paragraphs for r in p.runs if r.font.highlight_color == WD_COLOR_INDEX.YELLOW]
    assert MARCA in resaltadas
    pendientes, sin_revisar = expediente.pendientes_por_documento(tmp_path)
    assert MARCA in pendientes[next(rel for rel in pendientes if "/003Fallo" in rel)] and sin_revisar == []


def test_el_informe_cita_lo_que_se_reemplazo_con_su_lugar_y_la_vista_previa_tampoco_los_trae(tmp_path):
    estado = estado_con_marcadores()
    expediente.generar_final(tmp_path, estado, Config())
    lineas_informe = _seccion_pendientes_del_informe(tmp_path)
    otras = [x for x in lineas_informe if x.startswith("Texto de relleno del modelo reemplazado")]
    assert any(f"«{TOKEN_CASO}»" in x and "caso concreto, párrafo 1" in x for x in otras)
    assert any(f"«{TOKEN_CASO}_2»" in x and "caso concreto, conclusión" in x for x in otras)
    assert any(f"«{TOKEN_CONS}»" in x and "consideraciones, bloque 1" in x for x in otras)
    assert any(f"«{TOKEN_MD}»" in x and "metadatos, resultado_a_quo" in x for x in otras)
    assert any(f"«{TOKEN_APERTURA}»" in x and "apertura, impugnación" in x for x in otras)

    previo = tmp_path / "previo.docx"
    render.render_previo(estado, Config(), previo)
    assert not any(t in "\n".join(lineas(previo)) for t in (TOKEN_APERTURA, TOKEN_CONS, TOKEN_MD))
    vista = (tmp_path / "previo.vista.json").read_text(encoding="utf-8")
    assert not any(t in vista for t in (TOKEN_APERTURA, TOKEN_CONS, TOKEN_MD)) and "texto de relleno del modelo" in vista


def test_un_caso_limpio_no_deja_ninguna_linea_de_relleno_en_los_pendientes(tmp_path):
    expediente.generar_final(tmp_path, construir_estado(), Config())
    assert not [x for x in _seccion_pendientes_del_informe(tmp_path) if "relleno" in x]
    pendientes, _ = expediente.pendientes_por_documento(tmp_path)
    assert not any("relleno" in m for marcas in pendientes.values() for m in marcas)


def test_las_siglas_y_los_nombres_de_archivo_del_expediente_pasan_intactos(tmp_path):
    estado = construir_estado()
    estado["ingesta"]["documentos"] = [
        {
            "doc_id": "1a-001", "ruta": "1a/ANEXO_1_HISTORIA_CLINICA.pdf", "nombre": "ANEXO_1_HISTORIA_CLINICA.pdf", "instancia": "1a",
            "rol": "anexo", "sha256": "e" * 64, "paginas": [{"n": 1, "texto": "Sigla de la ARL_EPS_AFP en el formulario."}],
        }
    ]
    estado["caso"]["parrafos"][0]["texto"] += " Aportó ANEXO_1_HISTORIA_CLINICA.pdf, y la sigla ARL_EPS_AFP, y la ARL_EPS."
    expediente.generar_final(tmp_path, estado, Config())
    fallo = el_fallo(todo_el_texto(tmp_path))
    assert "ANEXO_1_HISTORIA_CLINICA.pdf" in fallo and "ARL_EPS_AFP" in fallo and "ARL_EPS." in fallo and MARCA not in fallo


def test_la_ultima_revision_lista_el_marcador_que_encuentre_a_la_vista_en_un_docx(tmp_path):
    raiz = tmp_path / "salidas"
    (raiz / PRINCIPAL).mkdir(parents=True)
    (raiz / "trabajo").mkdir()
    for rel, textos in {
        f"{PRINCIPAL}/002AutoAsume.docx": ["Auto de ejemplo.", "El accionante ARREGLO_PLACEHOLDER_NO_USAR comparece.", f"Marca propia: {MARCA}"],
        "trabajo/informe_verificacion.docx": ["Cita la marca del fallo: ARREGLO_PLACEHOLDER_NO_USAR en un informe."],
        f"{PRINCIPAL}/003Fallo.docx": ["Todo correcto.", "La sigla ARL_EPS y el archivo ANEXO_1_HISTORIA_CLINICA.pdf constan en el expediente."],
    }.items():
        doc = Document()
        for t in textos:
            doc.add_paragraph(t)
        doc.save(raiz / rel)
    corpus = relleno.Corpus(["ANEXO_1_HISTORIA_CLINICA.pdf"])
    pendientes = expediente._calcular_pendientes(
        raiz, [f"{PRINCIPAL}/002AutoAsume.docx", f"{PRINCIPAL}/003Fallo.docx", "trabajo/informe_verificacion.docx"], ["fijo"], corpus
    )
    assert pendientes == [
        "fijo",
        f"002AutoAsume.docx: {MARCA}",
        "002AutoAsume.docx: posible texto de relleno sin quitar «ARREGLO_PLACEHOLDER_NO_USAR». Revíselo antes de firmar o enviar.",
    ]
    assert expediente._calcular_pendientes(raiz, [f"{PRINCIPAL}/002AutoAsume.docx"], []) == [f"002AutoAsume.docx: {MARCA}"]


def test_un_texto_del_despacho_con_un_marcador_tampoco_pasa_sin_aviso(tmp_path):
    """No es del modelo (no se toca), pero si el .docx lo trae a la vista, el informe lo lista."""
    estado = construir_estado()
    estado["decisiones"][1]["ordenes"][0]["conducta"] = "valore los documentos de {{nombre_del_documento}} aportados"
    expediente.generar_final(tmp_path, estado, Config())
    fallo = el_fallo(todo_el_texto(tmp_path))
    assert "{{nombre_del_documento}}" in fallo
    assert any(": posible texto de relleno sin quitar «{{nombre_del_documento}}»" in x for x in _seccion_pendientes_del_informe(tmp_path))


def test_la_marca_de_citas_de_jurisprudencia_y_la_de_relleno_conviven_en_el_mismo_docx_y_en_antes_de_firmar(tmp_path):
    estado = estado_con_marcadores()
    estado["citas"] = [c for c in estado["citas"] if c["estado"] != "ok"]
    expediente.generar_final(tmp_path, estado, Config(verificar_relatoria=True, min_citas_ok=2))

    fallo = next((tmp_path / "salidas" / PRINCIPAL).glob("003Fallo*.docx"))
    marcas = expediente._faltas_en(fallo)
    assert any(m.startswith("⟦FALTA: citas de jurisprudencia") for m in marcas) and MARCA in marcas
    pendientes, _ = expediente.pendientes_por_documento(tmp_path)
    en_antes_de_firmar = pendientes[next(rel for rel in pendientes if "/003Fallo" in rel)]
    assert MARCA in en_antes_de_firmar and any(m.startswith("⟦FALTA: citas de jurisprudencia") for m in en_antes_de_firmar)
    vista = (tmp_path / "salidas" / PRINCIPAL / "fallo.vista.json").read_text(encoding="utf-8")
    assert "citas de jurisprudencia" in vista and "texto de relleno del modelo" in vista
    pendientes_informe = _seccion_pendientes_del_informe(tmp_path)
    assert any(x.startswith("003Fallo") and "citas de jurisprudencia" in x for x in pendientes_informe)
    assert any(x.startswith("Texto de relleno del modelo reemplazado") for x in pendientes_informe)


def test_el_pasaje_que_inserta_el_sistema_y_la_regla_de_la_cita_son_texto_legitimo_y_no_se_tocan(tmp_path):
    estado = construir_estado()
    estado["citas"][0]["texto_citado"] = "La Corte indicó que el formulario debe diligenciarse en el campo {nombre_del_campo} y el anexo NO_USAR_ESTE_FORMATO."
    estado["citas"][0]["regla"] = "La regla {{regla}} de la sentencia, en una oración."
    estado["consideraciones"]["citas"][0]["regla"] = "La regla NO_USAR_ESTO de la sentencia."
    expediente.generar_final(tmp_path, estado, Config())
    textos = todo_el_texto(tmp_path)
    fallo = el_fallo(textos)
    assert "{nombre_del_campo}" in fallo and "NO_USAR_ESTE_FORMATO" in fallo and MARCA not in fallo
    assert not [x for x in _seccion_pendientes_del_informe(tmp_path) if "relleno" in x]
