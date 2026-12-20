"""#249 y #254 de punta a punta con el proveedor fake: el grafo recibe salidas del modelo escritas a mano, con el defecto de cada
issue, y se comprueba lo que el código hace con ellas. Partes, entidades y radicados son inventados."""

from __future__ import annotations

from docx import Document
from langgraph.types import Command

from test_doctrina import EQUILIBRADA, UNILATERAL
from test_graph import DECISION, FALLO_DOCX, arrancar, cfg, ingesta_sintetica, verificador  # noqa: F401  (fixtures)
from tutela2 import graph
from tutela2.llm import CITAS_FAKE, FakeClient, leer_secciones

DECISION_CONTRA_EL_IMPUGNANTE = {
    **DECISION,
    "resultado": "CONFIRMAR",
    "sustitutiva": "NEGAR",
    "por_reparo": [{"reparo_id": r, "disposicion": "DESESTIMA"} for r in ("R1", "R2", "R3")],
    "ordenes": [],
}


class ClienteConDoctrina(FakeClient):
    """Escribe en cada intento el texto del primer bloque de V que le indiquen (el último se repite)."""

    def __init__(self, *textos: str):
        super().__init__()
        self.textos, self.n = list(textos), 0

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = super().estructurado(nodo, system, user, schema, cfg)
        if nodo == "consideraciones":
            texto = self.textos[min(self.n, len(self.textos) - 1)]
            self.n += 1
            salida.bloques[0].texto = f"{texto} En la [[CITA:c1]], la Corte Constitucional explicó los presupuestos de la figura."
        return salida, meta


def textos_del_docx(tmp_path) -> str:
    ruta = tmp_path / "caso-1" / "salidas" / FALLO_DOCX
    return "\n".join(p.text for p in Document(str(ruta)).paragraphs)


def test_consideraciones_recibe_las_defensas_de_las_accionadas_sin_nombres(cfg, tmp_path):
    _, _, cliente = arrancar(cfg, tmp_path)
    user = dict(cliente.llamadas)["consideraciones"]
    defensas = leer_secciones(user)["DEFENSAS"]
    assert "Lo que sostiene una de las" in defensas
    assert "Entidad Prestadora Uno" not in defensas and "Marta Ejemplo" not in defensas
    assert "### DOC" not in user and "Entidad Prestadora Uno" not in user.split("=== DEFENSAS ===")[1].split("=== LIMITES ===")[0]
    assert "Reparos que deben quedar respaldados por al menos una cita: R1, R2, R3" in leer_secciones(user)["LIMITES"]


def test_el_prompt_de_consideraciones_pide_neutralidad_y_la_jerarquia_de_citas():
    from tutela2 import prompts

    prompt = prompts.prompt_default("consideraciones")
    for frase in (
        "Tono neutral e imparcial",
        "las reglas y subreglas que sostienen cada una de las tesis en disputa",
        "No valores pruebas, hechos ni alegaciones",
        "cada reparo debe quedar respaldado por al menos una cita",
        "primero la sentencia de unificación (SU), luego la de constitucionalidad (C)",
        "No cites providencias de la Corte Suprema de Justicia ni del Consejo de Estado",
        "Nunca inventes una cita para cumplir la cobertura",
    ):
        assert frase in prompt
    caso = prompts.prompt_default("caso_concreto")
    assert "Un argumento de fondo, una regla" in caso and "No repitas lo que ya dicen las consideraciones" in caso


def test_v_de_una_sola_tesis_avisa_antes_de_decidir_y_se_vuelve_a_avisar_si_el_juez_decide_en_contra(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteConDoctrina(UNILATERAL))
    antes = g.get_state(h).values["alertas"]["consideraciones"]
    assert any(m.startswith("ALERTA: ") and "ninguna salvedad, excepción ni regla en sentido contrario" in m for m in antes)
    assert not [m for m in antes if m.startswith("BLOQUEA:")]

    g.invoke(Command(resume=DECISION_CONTRA_EL_IMPUGNANTE), h, durability="sync")
    despues = g.get_state(h).values["alertas"]["caso_concreto"]
    (aviso,) = [m for m in despues if "Consideraciones (V)" in m]
    assert aviso.startswith("ALERTA: ") and "desestimó" in aviso and "antes de firmar" in aviso


def test_v_equilibrada_no_deja_avisos_de_neutralidad_ni_antes_ni_despues_de_decidir(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteConDoctrina(EQUILIBRADA))
    g.invoke(Command(resume=DECISION_CONTRA_EL_IMPUGNANTE), h, durability="sync")
    alertas = g.get_state(h).values["alertas"]
    assert not [m for m in alertas["consideraciones"] if "salvedad" in m or "Consideraciones," in m]
    assert not [m for m in alertas["caso_concreto"] if "Consideraciones (V)" in m]


def test_una_referencia_al_caso_en_v_bloquea_y_el_modelo_recibe_la_oracion_para_corregirla(cfg, tmp_path):
    defectuosa = f"{EQUILIBRADA} En el presente caso la solicitud no llegó al canal oficial."
    cliente = ClienteConDoctrina(defectuosa, EQUILIBRADA)
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    consideraciones = [u for n, u in cliente.llamadas if n == "consideraciones"]
    reintento = leer_secciones(consideraciones[1])
    assert "«En el presente caso la solicitud no llegó al canal oficial.»" in reintento["ERRORES"]
    assert v["intentos"]["consideraciones"] == 2 and v["errores"] == []
    assert not [m for m in v["alertas"]["consideraciones"] if m.startswith("BLOQUEA:")]


def test_la_cita_de_v_no_se_transcribe_otra_vez_en_el_caso_concreto(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    texto = textos_del_docx(tmp_path)
    fragmento = CITAS_FAKE["c1"][1]
    assert "[[CITA:c1]]" in " ".join(p["texto"] for p in g.get_state(h).values["caso"]["parrafos"])
    assert texto.count(fragmento) == 1
    assert texto.index(fragmento) < texto.index("CASO CONCRETO")
    assert texto[texto.index("CASO CONCRETO") :].count("Sentencia T-200 de 2022") >= 1
