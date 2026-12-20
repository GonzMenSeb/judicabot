"""#251 y #252 con el proveedor fake: el modelo devuelve salidas escritas a mano con el defecto de cada issue y se comprueba lo que
el código hace con ellas. Partes, entidades, radicados y textos son inventados."""

from __future__ import annotations

import pytest
from docx import Document
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from test_graph import (
    AUTO,
    DECISION,
    FALLO_DOCX,
    ClienteCaso,
    _doc,
    cfg,  # noqa: F401  (fixture)
    hilo,
    ingesta_sintetica,
    verificador,  # noqa: F401  (fixture)
)
from tutela2 import api, entidades, graph, ingest, llm, prompts
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient
from tutela2.models import AperturaLLM, Contestacion, Ingesta, MetadatosLLM

ACCIONADA = "INDUSTRIAS COBALTO S.A.S."
OPERADOR_A = "TRANSPORTES LUMBRE S.A."
OPERADOR_B = "LOGÍSTICA ÁMBAR S.A.S."
ESCRITO_TRES = (
    "La accionante Marta Ejemplo presentó acción de tutela contra INDUSTRIAS COBALTO S.A.S., TRANSPORTES LUMBRE S.A. y LOGÍSTICA "
    "ÁMBAR S.A.S. por considerar vulnerados sus derechos fundamentales al mínimo vital y a la seguridad social. Afirma que las tres "
    "sociedades no le han pagado las prestaciones adeudadas desde hace varios meses y solicita que se ordene su pago inmediato."
)
ESCRITO_UNA = (
    "La accionante Marta Ejemplo presentó acción de tutela contra INDUSTRIAS COBALTO S.A.S. por considerar vulnerados sus derechos "
    "fundamentales al mínimo vital y a la seguridad social, pues la sociedad no le ha pagado las prestaciones adeudadas."
)
LEIDAS_POR_EL_MODELO = ["Industrias Cobalto S.A.S.", "Transportes Lumbre S.A.", "Logística Ámbar S.A.S."]


def ingesta_con(escrito: str = ESCRITO_TRES, accionadas: list[str] | None = None, **cambios) -> Ingesta:
    ing = ingesta_sintetica()
    ing.documentos[0] = _doc("1a", 1, "escrito_tutela", "003EscritoTutela.pdf", [escrito])
    ing.metadatos.accionadas = [ACCIONADA] if accionadas is None else accionadas
    return ing.model_copy(update=cambios)


def correr(cfg, tmp_path, ing: Ingesta, cliente=None, decidir: bool = False):
    g = graph.construir(cfg, cliente or FakeClient(), InMemorySaver())
    h = hilo()
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ing), h, durability="sync")
    if decidir:
        g.invoke(Command(resume=DECISION), h, durability="sync")
    return g.get_state(h).values


def alertas_de(valores: dict, campo: str) -> list[str]:
    return [m for m in valores["alertas"]["apertura"] if f"campo {campo}" in m]


def texto_de(ruta) -> str:
    doc = Document(str(ruta))
    celdas = [c.text for t in doc.tables for f in t.rows for c in f.cells]
    return "\n".join([*(p.text for p in doc.paragraphs), *celdas])


def salida(tmp_path, nombre: str) -> str:
    return texto_de(tmp_path / "caso-1" / "salidas" / nombre)


# --- #252: las accionadas del encabezado -------------------------------------------------------------------------------------


def test_la_lista_del_modelo_que_amplia_la_de_la_ingesta_con_entidades_del_escrito_se_usa(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(), ClienteCaso(FakeClient(), accionadas=LEIDAS_POR_EL_MODELO), decidir=True)

    assert valores["metadatos"]["accionadas"] == [ACCIONADA, OPERADOR_A, OPERADOR_B]
    [alerta] = alertas_de(valores, "accionadas")
    assert alerta.startswith("ALERTA:") and "la ingesta extrajo «INDUSTRIAS COBALTO S.A.S.»" in alerta
    assert "«Transportes Lumbre S.A.» y «Logística Ámbar S.A.S.» no figuran en la lectura del expediente y constan en el escrito de tutela" in alerta
    assert "Se agregaron a las accionadas" in alerta and "se conserva" not in alerta.lower()
    assert not [m for m in valores["alertas"]["apertura"] if m.startswith("BLOQUEA:")]
    for nombre in (FALLO_DOCX, AUTO, "por_radicar/OficioRemiteCorteConstitucional.docx", "borradores_correo/NotificacionFalloPartes.docx"):
        texto = salida(tmp_path, nombre).upper()
        assert all(e in texto for e in (ACCIONADA, OPERADOR_A, OPERADOR_B)), nombre
    assert "Accionadas" in salida(tmp_path, FALLO_DOCX)


def test_la_entidad_de_mas_que_no_consta_en_el_escrito_no_se_agrega_y_la_alerta_dice_cual_es(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(escrito=ESCRITO_UNA), ClienteCaso(FakeClient(), accionadas=LEIDAS_POR_EL_MODELO))

    assert valores["metadatos"]["accionadas"] == [ACCIONADA]
    [alerta] = alertas_de(valores, "accionadas")
    assert "«Transportes Lumbre S.A.» y «Logística Ámbar S.A.S.» no figuran en la lectura del expediente y no constan en el escrito de tutela" in alerta
    assert alerta.endswith("Se conserva la lectura del expediente; verifique si faltan accionadas.")


def test_sin_escrito_de_tutela_legible_no_se_comprueba_nada_y_la_alerta_lo_dice(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(escrito=""), ClienteCaso(FakeClient(), accionadas=LEIDAS_POR_EL_MODELO))

    assert valores["metadatos"]["accionadas"] == [ACCIONADA]
    [alerta] = alertas_de(valores, "accionadas")
    assert "no se pudieron comprobar en el escrito de tutela, que no está entre los documentos o no tiene texto legible" in alerta


def test_lo_que_el_usuario_corrigio_en_documentos_no_se_amplia_aunque_conste_en_el_escrito(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(accionadas_corregidas=True), ClienteCaso(FakeClient(), accionadas=LEIDAS_POR_EL_MODELO))

    assert valores["metadatos"]["accionadas"] == [ACCIONADA]
    [alerta] = alertas_de(valores, "accionadas")
    assert "usted indicó en Documentos «INDUSTRIAS COBALTO S.A.S.»" in alerta and "constan en el escrito de tutela" in alerta
    assert alerta.endswith("Se conserva lo que usted indicó; verifique si faltan accionadas.")


@pytest.mark.parametrize(
    "ingesta,modelo",
    [
        ([ACCIONADA, OPERADOR_A], ["Industrias Cobalto S.A.S.", "Logística Ámbar S.A.S."]),
        (["DE ANTIOQUIA"], ["Secretaría Seccional de Salud y Protección Social de Antioquia"]),
        ([ACCIONADA], ["Logística Ámbar S.A.S."]),
    ],
)
def test_una_lista_del_modelo_que_solo_es_distinta_nunca_reemplaza_a_la_de_la_ingesta(cfg, tmp_path, ingesta, modelo):
    escrito = ESCRITO_TRES + " También se dirige contra la Secretaría Seccional de Salud y Protección Social de Antioquia."
    valores = correr(cfg, tmp_path, ingesta_con(escrito, ingesta), ClienteCaso(FakeClient(), accionadas=modelo))

    assert valores["metadatos"]["accionadas"] == ingesta
    [alerta] = alertas_de(valores, "accionadas")
    assert alerta.endswith("Se conserva la lectura del expediente; verifique cuál es correcto.")
    assert "no coincide con ninguna que leyó el modelo" in alerta


def test_la_alerta_de_listas_distintas_nombra_la_entidad_de_la_ingesta_que_el_modelo_no_leyo(cfg, tmp_path):
    ing = ingesta_con(accionadas=[ACCIONADA, OPERADOR_A])
    valores = correr(cfg, tmp_path, ing, ClienteCaso(FakeClient(), accionadas=["Logística Ámbar S.A.S.", "Industrias Cobalto S.A.S."]))

    [alerta] = alertas_de(valores, "accionadas")
    assert "«TRANSPORTES LUMBRE S.A.» no coincide con ninguna que leyó el modelo" in alerta
    assert "«Logística Ámbar S.A.S.» no figura en la lectura del expediente y consta en el escrito de tutela" in alerta
    assert valores["metadatos"]["accionadas"] == [ACCIONADA, OPERADOR_A]


@pytest.mark.parametrize("leidas", [["industrias cobalto s.a.s."], ["Industrias  Cobalto S.A.S."], ["INDUSTRIAS COBALTO S.A.S."]])
def test_la_misma_lista_con_otra_escritura_no_cambia_nada_ni_alerta(cfg, tmp_path, leidas):
    valores = correr(cfg, tmp_path, ingesta_con(), ClienteCaso(FakeClient(), accionadas=leidas))
    assert valores["metadatos"]["accionadas"] == [ACCIONADA] and alertas_de(valores, "accionadas") == []


def test_sin_accionadas_en_la_ingesta_se_usan_las_del_modelo_como_antes(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(accionadas=[]), ClienteCaso(FakeClient(), accionadas=LEIDAS_POR_EL_MODELO))
    assert valores["metadatos"]["accionadas"] == LEIDAS_POR_EL_MODELO and alertas_de(valores, "accionadas") == []


def test_las_demas_diferencias_de_metadatos_conservan_su_alerta_de_siempre(cfg, tmp_path):
    cliente = ClienteCaso(FakeClient(), accionante="MARTA EJEMPLAR", accionadas=LEIDAS_POR_EL_MODELO)
    valores = correr(cfg, tmp_path, ingesta_con(), cliente)
    [alerta] = alertas_de(valores, "accionante")
    assert alerta.endswith("se conserva el de la ingesta, verifique cuál es correcto.") and "'Marta Ejemplo'" in alerta


def cotejar(ingesta: list[str], modelo: list[str], escrito: str = ESCRITO_TRES, **otros):
    return entidades.cotejar_accionadas(ingesta_con(escrito, ingesta), MetadatosLLM(accionadas=modelo, **otros))


def test_una_entidad_de_mas_que_el_modelo_dejo_tambien_como_vinculada_o_accionante_no_se_agrega():
    cotejo = cotejar([ACCIONADA], LEIDAS_POR_EL_MODELO, vinculadas=["Transportes Lumbre S.A."])
    assert cotejo.ampliada and cotejo.lista == [ACCIONADA, OPERADOR_B]
    assert cotejo.de_mas == [("Transportes Lumbre S.A.", entidades.OTRA_PARTE), ("Logística Ámbar S.A.S.", None)]

    cotejo = cotejar([ACCIONADA], ["Industrias Cobalto S.A.S.", "Marta Ejemplo"], "Marta Ejemplo demandó a INDUSTRIAS COBALTO S.A.S.", accionante="Marta Ejemplo")
    assert not cotejo.ampliada and cotejo.lista == [ACCIONADA] and cotejo.de_mas == [("Marta Ejemplo", entidades.OTRA_PARTE)]


def test_con_dos_entidades_de_mas_solo_se_agrega_la_que_consta_en_el_escrito():
    escrito = ESCRITO_UNA + " Además se dirige contra TRANSPORTES LUMBRE S.A."
    cotejo = cotejar([ACCIONADA], LEIDAS_POR_EL_MODELO, escrito)
    assert cotejo.ampliada and cotejo.lista == [ACCIONADA, OPERADOR_A]
    assert cotejo.de_mas == [("Transportes Lumbre S.A.", None), ("Logística Ámbar S.A.S.", entidades.NO_CONSTA)]
    mensaje = entidades.mensaje_accionadas(cotejo)
    assert "Se agregó a las accionadas" in mensaje and mensaje.endswith("No se agregó «Logística Ámbar S.A.S.».")


def test_una_entidad_se_comprueba_con_todas_sus_palabras_propias_y_juntas():
    escrito = "Contra INDUSTRIAS COBALTO S.A.S., que contrató con LOGÍSTICA ÁMBAR S.A.S. y con TRANSPORTES DEL NORTE S.A."
    cotejo = cotejar([ACCIONADA], ["Industrias Cobalto S.A.S.", "Transportes Ámbar S.A."], escrito)
    assert not cotejo.ampliada and cotejo.de_mas == [("Transportes Ámbar S.A.", entidades.NO_CONSTA)]


def test_un_nombre_de_una_sola_palabra_corta_no_se_puede_comprobar():
    cotejo = cotejar([ACCIONADA], ["Industrias Cobalto S.A.S.", "Banco"], ESCRITO_UNA + " El banco no respondió.")
    assert not cotejo.ampliada and cotejo.de_mas == [("Banco", entidades.NO_CONSTA)]


def test_la_entidad_de_mas_repetida_en_la_lista_del_modelo_se_agrega_una_sola_vez():
    cotejo = cotejar([ACCIONADA], ["Industrias Cobalto S.A.S.", "Transportes Lumbre S.A.", "Transportes Lumbre SAS", "transportes lumbre"])
    assert cotejo.ampliada and cotejo.lista == [ACCIONADA, OPERADOR_A]


def test_las_entidades_agregadas_conservan_la_escritura_del_modelo_si_la_ingesta_no_esta_en_mayusculas():
    cotejo = cotejar(["Industrias Cobalto S.A.S."], ["Industrias Cobalto S.A.S.", "Transportes   Lumbre S.A."])
    assert cotejo.ampliada and cotejo.lista == ["Industrias Cobalto S.A.S.", "Transportes Lumbre S.A."]


def test_las_entidades_se_emparejan_por_sus_palabras_propias_y_nada_mas():
    assert entidades.misma_entidad("INDUSTRIAS COBALTO S.A.S.", "Industrias Cobalto SAS")
    assert entidades.misma_entidad("Nueva EPS S.A.", "NUEVA EPS")
    assert entidades.misma_entidad("Logística Ámbar", "LOGISTICA AMBAR S.A.S.")
    assert not entidades.misma_entidad("Superintendencia Nacional de Salud", "Supersalud")
    assert not entidades.misma_entidad("SECRETARÍA SECCIONAL DE SALUD Y PROTECCIÓN SOCIAL DE ANTIOQUIA", "DE ANTIOQUIA")
    assert not entidades.misma_entidad("Transportes Lumbre S.A.", "Transportes Ámbar S.A.")
    assert not entidades.misma_entidad("S.A.S.", "S.A.S.") and not entidades.misma_entidad("", "")


def test_el_estado_marca_las_accionadas_que_el_usuario_corrigio(cfg, tmp_path):
    assert graph.estado_inicial(tmp_path, cfg, ingesta_con(accionadas_corregidas=True))["ingesta"]["accionadas_corregidas"] is True
    assert graph.estado_inicial(tmp_path, cfg, ingesta_con())["ingesta"]["accionadas_corregidas"] is False


@pytest.fixture
def caso(tmp_path, monkeypatch):
    carpeta = tmp_path / "caso-api"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_con(), raising=False)
    monkeypatch.setattr(llm, "cliente_para", lambda c: ClienteCaso(FakeClient(), accionadas=LEIDAS_POR_EL_MODELO))
    return carpeta


def test_iniciar_amplia_las_accionadas_y_el_fallo_terminado_las_muestra(caso):
    assert api.nuevo(caso)["ok"]
    resumen = api.iniciar(caso)["resumen"]
    assert resumen["metadatos"]["accionadas"] == [ACCIONADA, OPERADOR_A, OPERADOR_B]
    fin = api.decidir(caso, DECISION)
    assert fin["ok"] and fin["estado"] == "terminado", fin["error"]
    assert all(e in texto_de(caso / "salidas" / FALLO_DOCX).upper() for e in (OPERADOR_A, OPERADOR_B))


def test_iniciar_respeta_la_accionada_que_el_usuario_escribio_en_documentos(caso):
    assert api.nuevo(caso)["ok"]
    assert api.revisar(caso, auto={"accionada": ACCIONADA})["ok"]
    resumen = api.iniciar(caso)["resumen"]
    assert resumen["metadatos"]["accionadas"] == [ACCIONADA]
    [alerta] = [m for m in resumen["alertas"]["apertura"] if "campo accionadas" in m]
    assert "usted indicó en Documentos" in alerta


# --- #251: cada contestación nombra a su entidad -----------------------------------------------------------------------------


class ClienteConContestaciones(ClienteCaso):
    def __init__(self, base, contestaciones: list[Contestacion]):
        super().__init__(base)
        self.contestaciones = contestaciones

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = super().estructurado(nodo, system, user, schema, cfg)
        if nodo == "apertura":
            salida.contestaciones = [c.model_copy() for c in self.contestaciones]
        return salida, meta


SIN_NOMBRE = [
    Contestacion(
        entidad="Industrias Cobalto S.A.S.",
        texto="La sociedad, por medio de su representante legal, indicó que no vulneró derecho alguno y solicitó negar el amparo.",
    ),
    Contestacion(
        entidad="Transportes Lumbre SA",
        texto="La sociedad, por medio de su apoderada general, explicó que pagó lo debido y solicitó que se la desvincule.",
    ),
    Contestacion(entidad="Logística Ámbar", silencio=True, texto="La entidad guardó absoluto silencio dentro del término concedido."),
]


def contestaciones_de(valores: dict) -> list[str]:
    return [c["texto"] for c in valores["apertura"]["contestaciones"]]


def test_las_contestaciones_sin_el_nombre_de_la_entidad_salen_nombradas_en_el_fallo(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(), ClienteConContestaciones(FakeClient(), SIN_NOMBRE), decidir=True)

    textos = contestaciones_de(valores)
    assert [t.split(":")[0] for t in textos] == [ACCIONADA, "TRANSPORTES LUMBRE SA", "LOGÍSTICA ÁMBAR"]
    assert textos[0] == f"{ACCIONADA}: {SIN_NOMBRE[0].texto}"
    parrafos = [p.text for p in Document(str(tmp_path / "caso-1" / "salidas" / FALLO_DOCX)).paragraphs]
    assert [p for p in parrafos if p in textos] == textos
    assert not [m for m in valores["alertas"]["apertura"] if m.startswith("BLOQUEA:")]
    assert valores["intentos"]["apertura"] == 1


def test_el_nombre_que_ya_trae_el_texto_no_se_repite_aunque_cambie_la_escritura(cfg, tmp_path):
    ya_nombradas = [
        Contestacion(entidad="Industrias Cobalto S.A.S.", texto="INDUSTRIAS COBALTO S.A.S., por conducto de su apoderada general, manifestó que no hay vulneración alguna."),
        Contestacion(entidad="Transportes Lumbre S.A.", texto="Transportes Lumbre, mediante su representante legal, informó que cumplió con lo ordenado."),
        Contestacion(entidad="Logística Ámbar S.A.S.", texto="La sociedad Logistica Ambar, por medio de su gerente, guardó absoluto silencio."),
    ]
    valores = correr(cfg, tmp_path, ingesta_con(), ClienteConContestaciones(FakeClient(), ya_nombradas))
    assert contestaciones_de(valores) == [c.texto for c in ya_nombradas]


def test_el_nombre_antepuesto_es_el_de_las_partes_del_caso_cuando_es_la_misma_entidad(cfg, tmp_path):
    otra = ingesta_con(accionadas=[ACCIONADA, OPERADOR_A])
    valores = correr(cfg, tmp_path, otra, ClienteConContestaciones(FakeClient(), SIN_NOMBRE[1:2]))
    assert contestaciones_de(valores)[0].startswith(f"{OPERADOR_A}: La sociedad, por medio de su apoderada general")
    valores = correr(cfg, tmp_path, ingesta_con(), ClienteConContestaciones(FakeClient(), SIN_NOMBRE[1:2]))
    assert contestaciones_de(valores)[0].startswith("TRANSPORTES LUMBRE SA: La sociedad")


def test_el_nombre_antepuesto_cuenta_en_la_extension_de_antecedentes(cfg, tmp_path):
    entidad = "Secretaría Seccional de Salud y Protección Social de Antioquia"
    contestacion = Contestacion(entidad=entidad, texto="La entidad, por medio de su jefe jurídico, solicitó negar el amparo por improcedente.")
    valores = correr(cfg, tmp_path, ingesta_con(), ClienteConContestaciones(FakeClient(), [contestacion]))
    [texto] = contestaciones_de(valores)
    assert len(texto.split()) == len(contestacion.texto.split()) + len(entidad.split())

    ap = AperturaLLM.model_validate(valores["apertura"])
    total = len(ap.antecedentes_hechos.split()) + len(texto.split())
    cfg_estrecha = cfg.model_copy(update={"rango_palabras": {**cfg.rango_palabras, "antecedentes": [10, total - 1]}})
    valores = correr(cfg_estrecha, tmp_path, ingesta_con(), ClienteConContestaciones(FakeClient(), [contestacion]))
    assert any(f"antecedentes: tiene {total} palabras, por encima del máximo esperado" in m for m in valores["alertas"]["apertura"])


@pytest.mark.parametrize(
    "entidad,texto",
    [
        ("", "La sociedad, por medio de su representante legal, indicó que no vulneró derecho alguno."),
        ("   ", "La sociedad, por medio de su representante legal, indicó que no vulneró derecho alguno."),
        ("S.A.S.", "La sociedad, por medio de su representante legal, indicó que no vulneró derecho alguno."),
        ("Industrias Cobalto S.A.S.", ""),
        ("Industrias Cobalto S.A.S.", "   "),
        (" ".join(["Entidad"] * 25), "La sociedad, por medio de su representante legal, indicó que no vulneró derecho alguno."),
    ],
)
def test_sin_un_nombre_que_anteponer_el_texto_queda_como_lo_escribio_el_modelo(entidad, texto):
    c = Contestacion(entidad=entidad, texto=texto)
    assert entidades.nombrar_contestacion(c, [ACCIONADA]) == c


def test_nombrar_es_idempotente_y_solo_toca_el_primer_parrafo():
    c = Contestacion(entidad="Transportes Lumbre S.A.", texto="  La sociedad, por medio de su apoderada, indicó lo siguiente.\n\nAdemás solicitó negar el amparo.")
    una = entidades.nombrar_contestacion(c, [])
    assert una.texto == f"{OPERADOR_A}: La sociedad, por medio de su apoderada, indicó lo siguiente.\n\nAdemás solicitó negar el amparo."
    assert entidades.nombrar_contestacion(una, []) == una


def test_un_nombre_distinto_de_la_entidad_en_las_primeras_palabras_no_cuenta_como_nombrarla():
    c = Contestacion(entidad="Secretaría de Salud de Medellín", texto="La Secretaría de Salud de Antioquia, por medio de su jefe jurídico, informó que no le consta.")
    assert entidades.nombrar_contestacion(c, []).texto.startswith("SECRETARÍA DE SALUD DE MEDELLÍN: La Secretaría de Salud de Antioquia")


def test_el_fake_abre_cada_contestacion_con_su_entidad_como_pide_el_prompt(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_sintetica())
    [contestacion] = valores["apertura"]["contestaciones"]
    assert contestacion["texto"].startswith(contestacion["entidad"].upper())


def test_el_prompt_de_apertura_pide_el_nombre_en_mayusculas_y_todas_las_accionadas_del_escrito():
    prompt = prompts.prompt_default("apertura")
    assert "empieza con ese nombre en mayúsculas sostenidas" in prompt and "el nombre sustituye al sujeto genérico" in prompt
    assert "`accionadas` son todas las entidades o personas contra las que se dirige el escrito de tutela" in prompt
