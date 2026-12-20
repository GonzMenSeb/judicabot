"""#250: una contestación que empieza con un oficio remisorio se clasifica como tal y llega al caso concreto.

Recorre la ingesta, la clasificación, el reparto del límite de lectura y el grafo con el proveedor falso, con partes y radicado
inventados. Que el modelo real redacte bien a partir de lo que recibe no se puede comprobar aquí: solo qué recibe y qué se avisa.
"""

from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from test_clasificar import PAGINAS_DE_CERTIFICADO, PAGINAS_DE_PODER, oficio_remisorio
from test_graph import DECISION, cfg, hilo, verificador  # noqa: F401  (fixtures)
from test_ingest import ESCRITO, FALLO, IMPUGNACION, P1, escribir

from tutela2 import api, contexto_documentos, graph
from tutela2.config import Config
from tutela2.ingest import ingerir
from tutela2.llm import FakeClient, leer_secciones


def pagina_larga(marca: str, n: int) -> str:
    return f"{marca}-P{n} " + "Texto sintético de la pieza. " * 90


def contestacion_larga(marca: str, paginas: int) -> str:
    return "\f".join([f"Contestación de la accionada {marca}. {marca}-OFICIO " + "Oficio. " * 80, *(pagina_larga(marca, n) for n in range(2, paginas + 1))])


def contestacion_con_oficio_remisorio() -> str:
    """Un oficio que dice «adjuntamos respuesta a la Tutela» tras el radicado, la respuesta propiamente dicha y sus anexos."""
    cuerpo = [f"OPERADOR-CUERPO{n} " + "La sociedad accionada atendió la solicitud. " * 60 for n in range(1, 9)]
    anexos = [*PAGINAS_DE_PODER, *PAGINAS_DE_CERTIFICADO, *(f"Continuación del certificado {n}. " + "Datos de la sociedad. " * 150 for n in range(24))]
    return "\f".join([oficio_remisorio().replace("Cordial saludo,", "OPERADOR-OFICIO\nCordial saludo,"), *cuerpo, *anexos])


@pytest.fixture
def caso_con_contestaciones(tmp_path):
    escribir(tmp_path, P1 + "002Escrito.txt", ESCRITO + "\f" + "\f".join(pagina_larga("TUTELA", n) for n in range(2, 9)))
    escribir(tmp_path, P1 + "004Fallo.txt", FALLO + "\f" + "\f".join(pagina_larga("FALLO", n) for n in range(2, 15)))
    escribir(tmp_path, P1 + "005Correo.txt", IMPUGNACION)
    escribir(tmp_path, P1 + "006RespuestaEntidadUno.txt", contestacion_larga("UNO", 30))
    escribir(tmp_path, P1 + "007RespuestaEntidadDos.txt", contestacion_larga("DOS", 30))
    escribir(tmp_path, P1 + "008_008RespuestaOperador.txt", contestacion_con_oficio_remisorio())
    escribir(tmp_path, P1 + "009Soporte.txt", "Soporte de la historia clínica. " + "dato " * 40 + "\f" + "\f".join(pagina_larga("SOPORTE", n) for n in range(2, 12)))
    return tmp_path


def test_la_contestacion_con_oficio_remisorio_se_clasifica_con_su_evidencia(caso_con_contestaciones):
    ing = ingerir(caso_con_contestaciones, Config())
    roles = {d.nombre: d for d in ing.documentos}
    operador = roles["008_008RespuestaOperador.txt"]
    assert operador.rol == "contestacion" and operador.rol_origen == "contenido"
    assert "adjuntamos respuesta a la Tutela" in operador.evidencia and "p. 1" in operador.evidencia
    assert "008_008RespuestaOperador.txt" in operador.evidencia
    assert [roles[n].rol for n in ("006RespuestaEntidadUno.txt", "007RespuestaEntidadDos.txt")] == ["contestacion"] * 2


def test_el_juez_ve_la_evidencia_de_la_contestacion_en_la_pantalla_de_documentos(caso_con_contestaciones):
    ing = ingerir(caso_con_contestaciones, Config())
    [fila] = [d for d in api._resumen_ingesta(caso_con_contestaciones, ing)["documentos"] if d["nombre"] == "008_008RespuestaOperador.txt"]
    assert fila["rol"] == "contestacion" and fila["rol_origen"] == "contenido"
    assert "«" in fila["evidencia"] and "adjuntamos respuesta a la Tutela" in fila["evidencia"] and "nombre del archivo" in fila["evidencia"]


def test_la_contestacion_de_una_accionada_nombrada_llega_al_caso_concreto_con_su_aviso(caso_con_contestaciones):
    ing = ingerir(caso_con_contestaciones, Config())
    cfg_corto = Config(max_chars_documentos_caso=150_000, max_chars_documento=100_000)
    plan = contexto_documentos.caso_concreto(ing, cfg_corto)
    texto_operador = next(b for b in plan.texto.split("\n\n### DOC ") if "008_008RespuestaOperador.txt" in b.split("\n", 1)[0])
    assert "OPERADOR-OFICIO" in texto_operador and "OPERADOR-CUERPO8" in texto_operador
    assert "OPERADOR-CUERPO8" in plan.texto
    for marca in ("UNO", "DOS"):
        assert f"{marca}-OFICIO" in plan.texto
    avisos = [r.aviso(caso=True) for r in plan.recortes]
    assert not any("ningún texto" in a and "Respuesta" in a for a in avisos)
    assert any("008_008RespuestaOperador.txt" in a and "parecen poderes, certificados u otros anexos" in a for a in avisos)
    assert any("009Soporte.txt" in a and "ningún texto" in a for a in avisos)


def test_el_caso_concreto_del_grafo_recibe_la_contestacion_y_alerta_lo_que_se_corto(caso_con_contestaciones, cfg, tmp_path):
    ing = ingerir(caso_con_contestaciones, Config())
    cfg = cfg.model_copy(update={"max_chars_documentos_caso": 150_000, "max_chars_documento": 100_000})
    cliente = _Captura()
    g = graph.construir(cfg, cliente, InMemorySaver())
    h = hilo()
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ing), h, durability="sync")
    g.invoke(Command(resume=DECISION), h, durability="sync")
    documentos = leer_secciones(dict(cliente.llamadas)["caso_concreto"])["DOCUMENTOS"]
    assert "OPERADOR-OFICIO" in documentos and "OPERADOR-CUERPO8" in documentos
    assert "OPERADOR-PODER" not in documentos
    alertas = g.get_state(h).values["alertas"]["documentos_caso"]
    assert any("008_008RespuestaOperador.txt" in a and "solo recibió una nota" in a for a in alertas)
    assert not any("008_008RespuestaOperador.txt" in a and "ningún texto" in a for a in alertas)


class _Captura(FakeClient):
    def __init__(self):
        super().__init__()
        self.llamadas: list[tuple[str, str]] = []

    def estructurado(self, nodo, system, user, schema, cfg):
        self.llamadas.append((nodo, user))
        return super().estructurado(nodo, system, user, schema, cfg)
