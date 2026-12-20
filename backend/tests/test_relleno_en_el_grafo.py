"""Texto de relleno del modelo y párrafos sin ``reparo_ids`` en el grafo (#270, hallazgo de QA del 20 de diciembre de 2026).

En la beta, con Sonnet 5.5, el caso concreto llegó al fallo con «… a la luz de los reparos. ARREGLO_PLACEHOLDER_NO_USAR» y
«… la inquietud del impugnante. ARREGLO_PLACEHOLDER_NO_USAR_2», sin ninguna alerta, y con los seis párrafos sin ``reparo_ids``:
seis alertas falsas de «el reparo Rn no se trata». El modelo aquí es el cliente fake con la salida de cada nodo retocada a
mano, intento por intento; las partes y el radicado son los inventados de ``test_graph``.

Reglas que se fijan: el marcador bloquea y repite el nodo con el marcador exacto; no se paga una llamada más cuando la lista de
bloqueos es la misma; en la última pasada el texto sale sin el marcador y el juez recibe una alerta que lo cita; y todos los
párrafos sin ``reparo_ids`` dan una sola alerta honesta, no una por reparo.
"""

from __future__ import annotations

import json
import re

import pytest
from docx import Document
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from test_graph import DECISION, Verificador, arrancar, hilo, ingesta_sintetica
from tutela2 import citas as citas_real
from tutela2 import graph, llm
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient

MARCA_1 = "ARREGLO_PLACEHOLDER_NO_USAR"
MARCA_2 = "ARREGLO_PLACEHOLDER_NO_USAR_2"
PRINCIPAL = "02SegundaInstancia/C01Principal"
FALLO_DOCX = f"{PRINCIPAL}/003FalloSegunda202600001.docx"
ETIQUETAR = "en reparo_ids los reparos que trata"


@pytest.fixture
def cfg() -> Config:
    return Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


class ModeloEscrito:
    """FakeClient con la salida de cada nodo retocada a mano; un retoque por intento y el último se repite."""

    def __init__(self, **guiones):
        self.base, self.guiones, self.n = FakeClient(), guiones, {}

    @property
    def llamadas(self):
        return self.base.llamadas

    def pedidas(self, nodo: str) -> list[dict[str, str]]:
        return [llm.leer_secciones(u) for n, u in self.base.llamadas if n == nodo]

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        guion = self.guiones.get(nodo)
        if guion:
            k = self.n[nodo] = self.n.get(nodo, 0) + 1
            retoque = guion[min(k, len(guion)) - 1]
            if retoque:
                retoque(salida)
        return salida, meta


def decidir(cfg, tmp_path, modelo):
    g, h, _ = arrancar(cfg, tmp_path, cliente=modelo)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    return g, h, g.get_state(h).values


def avisos(v: dict, nodo: str, prefijo: str = "ALERTA: ") -> list[str]:
    return [m for m in v["alertas"][nodo] if m.startswith(prefijo)]


def quitados(v: dict, nodo: str) -> list[str]:
    return [m for m in v["alertas"][nodo] if m.startswith("ALERTA: Se quitó el texto de relleno")]


def texto_del_docx(ruta) -> str:
    doc = Document(ruta)
    return "\n".join(p.text for p in doc.paragraphs)


def incidente(caso):
    caso.parrafos[0].texto += f" {MARCA_1}"
    caso.parrafos[1].texto += f" {MARCA_2}"
    for p in caso.parrafos:
        p.reparo_ids = []


def sin_etiquetas(caso):
    for p in caso.parrafos:
        p.reparo_ids = []


# --- el incidente tal como llegó ----------------------------------------------------------------------------------------------


def test_incidente_270_el_fallo_sale_sin_el_marcador_y_con_una_sola_alerta_de_etiquetas(cfg, tmp_path):
    modelo = ModeloEscrito(caso_concreto=[incidente])
    g, h, v = decidir(cfg, tmp_path, modelo)

    assert g.get_state(h).next == () and v["errores"] == []
    assert len(modelo.pedidas("caso_concreto")) == 2, "el segundo intento repite la misma lista de bloqueos: no hay tercero"
    assert "ARREGLO" not in json.dumps(v["caso"], ensure_ascii=False)

    alertas = v["alertas"]["caso_concreto"]
    assert not any(m.startswith("BLOQUEA:") for m in alertas)
    assert graph.reglas_sin_cumplir(v["alertas"]) == {}
    assert [re.search(r"«(\w+)»", m).group(1) for m in quitados(v, "caso_concreto")] == [MARCA_1, MARCA_2]
    assert "caso concreto, párrafo 1" in quitados(v, "caso_concreto")[0] and "caso concreto, párrafo 2" in quitados(v, "caso_concreto")[1]
    etiquetas = [m for m in alertas if ETIQUETAR in m]
    assert len(etiquetas) == 1 and etiquetas[0].startswith("ALERTA: Caso concreto: el modelo no etiquetó los párrafos")
    assert "ninguno de los 4 párrafos" in etiquetas[0]
    assert "parece tratar los reparos R1, R2 y R3" in etiquetas[0]
    assert not any("no se trata en ningún párrafo" in m for m in alertas)

    fallo = tmp_path / "caso-1" / "salidas" / FALLO_DOCX
    assert "ARREGLO" not in texto_del_docx(fallo)
    vista = (tmp_path / "caso-1" / "salidas" / PRINCIPAL / "fallo.vista.json").read_text(encoding="utf-8")
    assert "ARREGLO" not in vista and "PLACEHOLDER" not in vista


def test_el_reintento_recibe_el_marcador_exacto_la_salida_anterior_y_el_pedido_de_etiquetar(cfg, tmp_path):
    modelo = ModeloEscrito(caso_concreto=[incidente])
    decidir(cfg, tmp_path, modelo)
    primera, segunda = modelo.pedidas("caso_concreto")
    assert "ERRORES" not in primera
    errores = segunda["ERRORES"]
    assert f"«{MARCA_1}»" in errores and f"«{MARCA_2}»" in errores
    assert "caso concreto, párrafo 1" in errores and "caso concreto, párrafo 2" in errores
    assert f"ninguno de los 4 párrafos indica {ETIQUETAR}" in errores and "(R1, R2, R3)" in errores
    assert MARCA_1 in segunda["SALIDA ANTERIOR"]


def test_si_el_modelo_lo_corrige_en_el_reintento_no_queda_ni_rastro(cfg, tmp_path):
    modelo = ModeloEscrito(caso_concreto=[incidente, None])
    _, _, v = decidir(cfg, tmp_path, modelo)
    assert len(modelo.pedidas("caso_concreto")) == 2 and v["intentos"]["caso_concreto"] == 2
    assert not quitados(v, "caso_concreto")
    assert not any(ETIQUETAR in m or "relleno" in m for m in v["alertas"]["caso_concreto"])
    assert not any(m.startswith("BLOQUEA:") for m in v["alertas"]["caso_concreto"])


def test_marcadores_distintos_en_cada_intento_agotan_los_intentos_y_el_ultimo_se_quita_y_se_avisa(cfg, tmp_path):
    def marca(texto):
        return lambda caso: setattr(caso.parrafos[0], "texto", caso.parrafos[0].texto + f" {texto}")

    modelo = ModeloEscrito(caso_concreto=[marca("ARREGLO_UNO_A"), marca("ARREGLO_DOS_B"), marca("ARREGLO_TRES_C")])
    _, _, v = decidir(cfg, tmp_path, modelo)
    assert len(modelo.pedidas("caso_concreto")) == cfg.max_intentos == 3
    assert "ARREGLO" not in json.dumps(v["caso"])
    assert [re.search(r"«(\w+)»", m).group(1) for m in quitados(v, "caso_concreto")] == ["ARREGLO_TRES_C"]
    assert "Se agotaron" not in " ".join(v["alertas"]["caso_concreto"])


def test_otro_bloqueo_que_no_es_de_estos_sigue_repitiendo_hasta_el_tope_y_no_se_oculta(cfg, tmp_path):
    def con_dato_inventado_y_marcador(caso):
        caso.parrafos[0].texto += f" Pagó $9.876.543 el 07/07/2026. {MARCA_1}"

    modelo = ModeloEscrito(caso_concreto=[con_dato_inventado_y_marcador])
    _, _, v = decidir(cfg, tmp_path, modelo)
    assert len(modelo.pedidas("caso_concreto")) == cfg.max_intentos
    alertas = v["alertas"]["caso_concreto"]
    assert any(m.startswith("BLOQUEA:") and "$9.876.543" in m for m in alertas) and any("Se agotaron" in m for m in alertas)
    assert MARCA_1 not in json.dumps(v["caso"]) and quitados(v, "caso_concreto")


# --- cada forma de marcador en cada nodo (una sola pasada: max_intentos = 1) ------------------------------------------------------

FORMAS = [
    MARCA_1,
    MARCA_2,
    "FECHA_DE_LA_SENTENCIA",
    "NO_USAR",
    "TEXTO_AQUI",
    "PLACEHOLDER",
    "[TODO]",
    "TODO:",
    "XXX",
    "{{nombre_del_accionante}}",
    "<nombre del accionante>",
    "[NOMBRE DEL ACCIONANTE]",
    "lorem ipsum",
]


def _agregar(objeto, campo, forma):
    setattr(objeto, campo, f"{getattr(objeto, campo)} {forma}")


@pytest.mark.parametrize("forma", FORMAS)
@pytest.mark.parametrize("nodo", ["apertura", "consideraciones", "caso_concreto"])
def test_cada_forma_se_quita_y_se_avisa_en_cada_nodo(cfg, tmp_path, nodo, forma):
    cfg = cfg.model_copy(update={"max_intentos": 1})
    retoques = {
        "apertura": lambda s: _agregar(s, "antecedentes_hechos", forma),
        "consideraciones": lambda s: _agregar(s.bloques[0], "texto", forma),
        "caso_concreto": lambda s: _agregar(s.parrafos[0], "texto", forma),
    }
    modelo = ModeloEscrito(**{nodo: [retoques[nodo]]})
    _, _, v = decidir(cfg, tmp_path, modelo)

    pieza = {"apertura": "apertura", "consideraciones": "consideraciones", "caso_concreto": "caso"}[nodo]
    assert forma not in json.dumps(v[pieza], ensure_ascii=False)
    aviso = quitados(v, nodo)
    assert len(aviso) == 1 and f"«{forma}»" in aviso[0]
    assert not [m for m in v["alertas"][nodo] if m.startswith("BLOQUEA:")]
    assert v["errores"] == [] and v["intentos"][nodo] == 1


def test_apertura_con_marcadores_en_varios_campos_se_repite_una_vez_y_no_contamina_lo_siguiente(cfg, tmp_path):
    def marcas(ap):
        _agregar(ap, "impugnacion", MARCA_1)
        _agregar(ap, "antecedentes_hechos", "{{resumen}}")
        ap.metadatos.resultado_a_quo = "declaró improcedente la acción de tutela NO_USAR"
        ap.reparos[0].sintesis += f" {MARCA_2}"

    modelo = ModeloEscrito(apertura=[marcas])
    g, h, _ = arrancar(cfg, tmp_path, cliente=modelo)
    v = g.get_state(h).values
    assert len(modelo.pedidas("apertura")) == 2
    assert v["intentos"]["apertura"] == 2 and v["errores"] == []
    texto = json.dumps({"apertura": v["apertura"], "metadatos": v["metadatos"]}, ensure_ascii=False)
    for marca in (MARCA_1, MARCA_2, "{{resumen}}", "NO_USAR"):
        assert marca not in texto
    assert v["metadatos"]["resultado_a_quo"] == "declaró improcedente la acción de tutela"
    lugares = " ".join(quitados(v, "apertura"))
    for esperado in ("apertura, impugnación", "apertura, antecedentes", "metadatos, resultado_a_quo", "apertura, reparo 1, síntesis"):
        assert esperado in lugares
    siguiente = modelo.pedidas("consideraciones")[0]
    assert MARCA_1 not in siguiente["IMPUGNACION"] and MARCA_2 not in siguiente["REPAROS"]
    errores = modelo.pedidas("apertura")[1]["ERRORES"]
    assert f"«{MARCA_1}»" in errores and "«NO_USAR»" in errores and "«{{resumen}}»" in errores


def test_consideraciones_con_marcadores_se_repite_una_vez_y_conserva_los_marcadores_de_cita(cfg, tmp_path):
    def marcas(cons):
        _agregar(cons, "procedibilidad", MARCA_1)
        _agregar(cons.bloques[0], "titulo", "<fecha>")
        _agregar(cons.bloques[1], "texto", MARCA_2)

    modelo = ModeloEscrito(consideraciones=[marcas])
    g, h, _ = arrancar(cfg, tmp_path, cliente=modelo)
    v = g.get_state(h).values
    assert len(modelo.pedidas("consideraciones")) == 2 and v["errores"] == []
    texto = json.dumps(v["consideraciones"], ensure_ascii=False)
    assert MARCA_1 not in texto and MARCA_2 not in texto and "<fecha>" not in texto
    assert "[[CITA:c1]]" in v["consideraciones"]["bloques"][0]["texto"]
    assert v["consideraciones"]["bloques"][0]["titulo"] == "La carencia actual de objeto por hecho superado"
    assert len(quitados(v, "consideraciones")) == 3
    assert f"«{MARCA_2}»" in modelo.pedidas("consideraciones")[1]["ERRORES"]


def test_lo_que_consta_en_el_expediente_no_es_del_modelo_y_no_bloquea(cfg, tmp_path):
    ing = ingesta_sintetica()
    ing.documentos[0].nombre = "ANEXO_1_HISTORIA_CLINICA.pdf"
    ing.documentos[0].paginas[0].texto += " Se anexa el archivo ANEXO_1_HISTORIA_CLINICA.pdf al escrito."
    modelo = ModeloEscrito(apertura=[lambda ap: _agregar(ap, "antecedentes_hechos", "Aportó el archivo ANEXO_1_HISTORIA_CLINICA.pdf.")])
    g = graph.construir(cfg, modelo, InMemorySaver())
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ing), hilo(), durability="sync")
    v = g.get_state(hilo()).values
    assert len(modelo.pedidas("apertura")) == 1 and "ANEXO_1_HISTORIA_CLINICA.pdf" in v["apertura"]["antecedentes_hechos"]
    assert not quitados(v, "apertura") and not [m for m in v["alertas"]["apertura"] if "relleno" in m]


def test_siglas_nombres_de_archivo_y_radicados_entre_comillas_no_activan_nada_en_ningun_nodo(cfg, tmp_path):
    ing = ingesta_sintetica()
    ing.documentos[0].nombre = "ANEXO_1_HISTORIA_CLINICA.pdf"
    ing.documentos[0].paginas[0].texto += " Se anexa el archivo ANEXO_1_HISTORIA_CLINICA.pdf y la sigla ARL_EPS_AFP."
    texto = (
        " La sigla «ARL_EPS» y la sigla «ARL_EPS_AFP» constan en el escrito, junto con el archivo «ANEXO_1_HISTORIA_CLINICA.pdf» "
        "y el radicado 05001400900120260000101."
    )
    modelo = ModeloEscrito(
        apertura=[lambda s: _agregar(s, "antecedentes_hechos", texto)],
        consideraciones=[lambda s: _agregar(s, "procedibilidad", texto.split(", junto")[0] + ".")],
        caso_concreto=[lambda s: _agregar(s.parrafos[0], "texto", texto)],
    )
    g = graph.construir(cfg, modelo, InMemorySaver())
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ing), hilo(), durability="sync")
    g.invoke(Command(resume=DECISION), hilo(), durability="sync")
    v = g.get_state(hilo()).values
    assert all(len(modelo.pedidas(n)) == 1 for n in ("apertura", "consideraciones", "caso_concreto"))
    for nodo in ("apertura", "consideraciones", "caso_concreto"):
        assert not [m for m in v["alertas"][nodo] if "relleno" in m or m.startswith("BLOQUEA:")]
    assert "«ARL_EPS»" in v["apertura"]["antecedentes_hechos"] and "«ARL_EPS_AFP»" in v["caso"]["parrafos"][0]["texto"]


# --- párrafos sin reparo_ids ------------------------------------------------------------------------------------------------------


def test_todos_los_parrafos_sin_etiquetas_se_piden_otra_vez_y_si_la_segunda_sale_igual_no_hay_tercera(cfg, tmp_path):
    modelo = ModeloEscrito(caso_concreto=[sin_etiquetas])
    _, _, v = decidir(cfg, tmp_path, modelo)
    assert len(modelo.pedidas("caso_concreto")) == 2
    alertas = v["alertas"]["caso_concreto"]
    assert [m for m in alertas if ETIQUETAR in m and m.startswith("ALERTA: ")] and not any(m.startswith("BLOQUEA:") for m in alertas)
    assert not any("no se trata en ningún párrafo" in m for m in alertas)
    assert v["errores"] == []


def test_si_el_modelo_etiqueta_en_el_reintento_no_queda_ninguna_alerta_de_cobertura(cfg, tmp_path):
    modelo = ModeloEscrito(caso_concreto=[sin_etiquetas, None])
    _, _, v = decidir(cfg, tmp_path, modelo)
    assert len(modelo.pedidas("caso_concreto")) == 2
    assert not any(ETIQUETAR in m or "no se trata en ningún párrafo" in m for m in v["alertas"]["caso_concreto"])
    assert "reparo_ids" in modelo.pedidas("caso_concreto")[1]["ERRORES"]


def test_un_solo_parrafo_sin_etiquetas_dice_el_unico(cfg, tmp_path):
    def uno_solo(caso):
        caso.parrafos = caso.parrafos[:1]
        caso.parrafos[0].reparo_ids = []

    _, _, v = decidir(cfg, tmp_path, ModeloEscrito(caso_concreto=[uno_solo]))
    assert any("el único párrafo no indica" in m for m in v["alertas"]["caso_concreto"])


def test_con_etiquetas_a_medias_se_conserva_el_aviso_por_reparo(cfg, tmp_path):
    def a_medias(caso):
        caso.parrafos[1].reparo_ids = []
        caso.parrafos[2].reparo_ids = []

    modelo = ModeloEscrito(caso_concreto=[a_medias])
    _, _, v = decidir(cfg, tmp_path, modelo)
    assert len(modelo.pedidas("caso_concreto")) == 1
    alertas = v["alertas"]["caso_concreto"]
    assert "ALERTA: El reparo R2 no se trata en ningún párrafo ni bloque." in alertas
    assert "ALERTA: El reparo R3 no se trata en ningún párrafo ni bloque." in alertas
    assert not any(ETIQUETAR in m for m in alertas)


def test_consideraciones_sin_etiquetas_dan_una_sola_alerta_y_no_cuestan_otra_llamada(cfg, tmp_path):
    def sin_ids(cons):
        for b in cons.bloques:
            b.reparo_ids = []

    modelo = ModeloEscrito(consideraciones=[sin_ids])
    g, h, _ = arrancar(cfg, tmp_path, cliente=modelo)
    v = g.get_state(h).values
    assert len(modelo.pedidas("consideraciones")) == 1 and v["errores"] == []
    alertas = v["alertas"]["consideraciones"]
    assert len([m for m in alertas if ETIQUETAR in m]) == 1
    assert "el modelo no etiquetó los bloques" in " ".join(alertas)
    assert not any("no se trata en ningún párrafo" in m for m in alertas)


def test_el_esquema_que_ve_el_modelo_pide_reparo_ids_en_cada_parrafo_y_cada_bloque():
    from anthropic.lib._parse._transform import to_json_output_format

    from tutela2.models import CasoConcretoLLM, ConsideracionesLLM, ParrafoLLM

    parrafo = to_json_output_format(CasoConcretoLLM)["schema"]["$defs"]["ParrafoLLM"]
    bloque = to_json_output_format(ConsideracionesLLM)["schema"]["$defs"]["BloqueLLM"]
    assert "reparo_ids" in parrafo["required"] and "reparo_ids" in bloque["required"]
    assert ParrafoLLM(texto="t").reparo_ids == [], "al validar sigue siendo opcional: los casos guardados antes se leen igual"


def test_los_prompts_piden_texto_del_fallo_sin_marcas_y_reparo_ids_siempre():
    from tutela2.prompts import prompt_default

    for nodo in ("apertura", "consideraciones", "caso_concreto"):
        texto = prompt_default(nodo)
        assert "ningún identificador ni marca de control o de relleno" in texto
        assert not re.search(r"PLACEHOLDER|NO_USAR|TODO|XXX", texto), "el prompt no nombra los marcadores: nombrarlos los sugiere"
    assert "Cada párrafo trae siempre `reparo_ids`" in prompt_default("caso_concreto")
