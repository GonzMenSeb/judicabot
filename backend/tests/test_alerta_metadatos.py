"""#294: la alerta de metadatos («la ingesta extrajo X y el modelo leyó Y») solo avisa cuando las dos lecturas difieren en el contenido.

Partes, juzgados y radicados son inventados y las lecturas del modelo están escritas a mano: el proveedor fake no puede decir qué lee un
modelo real, así que aquí se prueba lo que el código sí decide con dos textos ya leídos."""

from __future__ import annotations

import pytest

from test_graph import ClienteCaso, arrancar, cfg, verificador  # noqa: F401  (fixtures)
from tutela2 import entidades, graph
from tutela2.llm import FakeClient
from tutela2.models import AperturaLLM, Ingesta, Metadatos, MetadatosLLM

CON_FUNCION = "Juzgado Cuarenta y Siete Penal Municipal con Función de Conocimiento de Medellín"
CON_FUNCIONES = "Juzgado Cuarenta y Siete Penal Municipal con Funciones de Conocimiento de Medellín"


def apertura(**metadatos) -> AperturaLLM:
    return AperturaLLM(
        metadatos=MetadatosLLM(**metadatos), cronologia=[], antecedentes_hechos="a", contestaciones=[], sentencia_impugnada="s", impugnacion="i", reparos=[]
    )


def alertas_de_metadatos(ingesta: dict, modelo: dict) -> list[str]:
    mensajes = graph._verificar_metadatos(apertura(**modelo), Ingesta(documentos=[], metadatos=Metadatos(**ingesta)))
    return [m for m in mensajes if "la ingesta extrajo" in m]


@pytest.mark.parametrize(
    ("ingesta", "modelo"),
    [
        pytest.param(CON_FUNCION, CON_FUNCIONES, id="numero-gramatical-funcion-funciones"),
        pytest.param(CON_FUNCIONES, CON_FUNCION, id="numero-gramatical-al-reves"),
        pytest.param("Juzgado Primero Municipal", "Juzgados Primero Municipales", id="numero-gramatical-de-varias-palabras"),
        pytest.param(CON_FUNCION.upper(), CON_FUNCIONES, id="mayusculas-y-numero"),
        pytest.param(CON_FUNCION, CON_FUNCION.replace("í", "i"), id="tildes"),
        pytest.param(CON_FUNCION, CON_FUNCION.replace(" con ", ", con ").replace("Medellín", "Medellín."), id="puntuacion"),
        pytest.param(CON_FUNCION, "  Juzgado   Cuarenta y Siete Penal Municipal con Función de Conocimiento de Medellín ", id="espacios"),
    ],
)
def test_el_juzgado_que_solo_difiere_en_la_forma_no_alerta(ingesta, modelo):
    assert alertas_de_metadatos({"juzgado_a_quo": ingesta}, {"juzgado_a_quo": modelo}) == []


@pytest.mark.parametrize(
    ("ingesta", "modelo"),
    [
        pytest.param("Juzgado Cuarenta y Siete Penal Municipal de Medellín", "Juzgado Cuarenta y Ocho Penal Municipal de Medellín", id="otro-numero-escrito"),
        pytest.param("Juzgado 47 Penal Municipal de Medellín", "Juzgado 48 Penal Municipal de Medellín", id="otro-numero-en-cifras"),
        pytest.param("Juzgado 1 Penal Municipal de Medellín", "Juzgado 10 Penal Municipal de Medellín", id="uno-y-diez"),
        pytest.param(CON_FUNCION, CON_FUNCION.replace("Medellín", "Bogotá"), id="otra-ciudad"),
        pytest.param("Juzgado Primero Penal Municipal de Medellín", "Juzgado Primero Civil Municipal de Medellín", id="otra-especialidad"),
        pytest.param("Juzgado Primero Penal Municipal de Medellín", "Juzgado Primero Penal del Circuito de Medellín", id="otra-categoria"),
        pytest.param(CON_FUNCION, CON_FUNCION.replace("Función de Conocimiento", "Función de Control de Garantías"), id="otra-funcion"),
        pytest.param("Juzgado Primero Penal Municipal de Medellín", "Juzgado Primero Penal Municipal de Medellín Antioquia", id="palabra-de-mas"),
        pytest.param("Juzgado Primero Penal Municipal de Medellín", "Juzgado Primero Penal Municipal", id="palabra-de-menos"),
    ],
)
def test_el_juzgado_que_difiere_en_el_contenido_sigue_alertando(ingesta, modelo):
    (alerta,) = alertas_de_metadatos({"juzgado_a_quo": ingesta}, {"juzgado_a_quo": modelo})
    assert alerta == (
        f"ALERTA: En metadatos, campo juzgado_a_quo, la ingesta extrajo {ingesta!r} y el modelo leyó {modelo!r}; "
        "se conserva el de la ingesta, verifique cuál es correcto."
    )


def test_la_alerta_nombra_las_dos_lecturas_tal_como_se_escribieron():
    (alerta,) = alertas_de_metadatos({"juzgado_a_quo": CON_FUNCION}, {"juzgado_a_quo": CON_FUNCION.replace("Siete", "Ocho")})
    assert repr(CON_FUNCION) in alerta and repr(CON_FUNCION.replace("Siete", "Ocho")) in alerta


@pytest.mark.parametrize(
    ("campo", "ingesta", "modelo"),
    [
        ("accionante", "MARTA EJEMPLÓ", "Marta Ejemplo"),
        ("accionante", "Marta Ejemplo Pérez", "marta ejemplo perez"),
        ("accionante", "EJEMPLO PÉREZ, MARTA", "Marta Ejemplo Pérez"),
        ("impugnante", "Industrias Cobalto S.A.S.", "INDUSTRIAS COBALTO SAS"),
        ("vinculadas", ["Secretaría de Salud de Medellín", "Nueva EPS S.A."], ["NUEVA EPS", "SECRETARIA DE SALUD DE MEDELLIN"]),
        ("impugnante_rol", "accionante", "accionante"),
    ],
)
def test_los_demas_campos_comparan_sin_tildes_mayusculas_ni_puntuacion(campo, ingesta, modelo):
    assert alertas_de_metadatos({campo: ingesta}, {campo: modelo}) == []


@pytest.mark.parametrize(
    ("campo", "ingesta", "modelo"),
    [
        ("accionante", "Marta Ejemplo", "Marta Ejemplar"),
        ("accionante", "Marcos Ejemplo", "Marco Ejemplo"),
        ("accionante", "Marta Ejemplo", "Marta Ejemplo Pérez"),
        ("impugnante", "Industrias Cobalto S.A.S.", "Industrias Ámbar S.A.S."),
        ("vinculadas", ["Secretaría de Salud de Medellín"], ["Secretaría de Salud de Medellín", "Nueva EPS S.A."]),
        ("vinculadas", ["Nueva EPS S.A.", "Secretaría de Salud de Medellín"], ["Nueva EPS S.A.", "Secretaría de Movilidad de Medellín"]),
        ("impugnante_rol", "accionante", "accionada"),
    ],
)
def test_los_demas_campos_siguen_alertando_cuando_el_contenido_difiere(campo, ingesta, modelo):
    (alerta,) = alertas_de_metadatos({campo: ingesta}, {campo: modelo})
    assert f"campo {campo}, la ingesta extrajo {ingesta!r} y el modelo leyó {modelo!r}" in alerta


def test_el_numero_gramatical_solo_se_tolera_en_el_juzgado_porque_en_un_nombre_propio_si_es_una_diferencia():
    assert alertas_de_metadatos({"accionante": "Marcos Ejemplo"}, {"accionante": "Marco Ejemplo"})
    assert alertas_de_metadatos({"vinculadas": ["Hermanos Reyes S.A.S."]}, {"vinculadas": ["Hermano Rey S.A.S."]})


def test_un_campo_vacio_en_alguna_de_las_dos_lecturas_no_alerta():
    assert alertas_de_metadatos({"juzgado_a_quo": CON_FUNCION}, {"juzgado_a_quo": ""}) == []
    assert alertas_de_metadatos({}, {"juzgado_a_quo": CON_FUNCIONES}) == []


def test_la_lectura_tolerante_no_cambia_la_regla_de_las_entidades():
    assert not entidades.misma_entidad("Juzgado Primero con Función", "Juzgado Primero con Funciones")
    assert not entidades.misma_lectura("Juzgado Primero con Función", "Juzgado Primero con Funciones")
    assert entidades.misma_lectura("Juzgado Primero con Función", "Juzgado Primero con Funciones", numero=True)
    assert entidades.misma_entidad("INDUSTRIAS COBALTO S.A.S.", "Industrias Cobalto SAS")
    assert entidades.misma_lectura("INDUSTRIAS COBALTO S.A.S.", "Industrias Cobalto SAS")


def test_una_lectura_sin_palabras_propias_se_compara_por_su_texto():
    assert entidades.misma_lectura("S.A.S.", "s.a.s.") and not entidades.misma_lectura("S.A.S.", "S.A.")
    assert not entidades.misma_lectura("S.A.S.", "Industrias Cobalto")


@pytest.mark.parametrize(
    ("singular", "plural"),
    [("funcion", "funciones"), ("municipal", "municipales"), ("juzgado", "juzgados"), ("garantia", "garantias"), ("juez", "jueces"), ("menor", "menores")],
)
def test_el_numero_gramatical_se_pliega_en_los_dos_sentidos(singular, plural):
    assert entidades._singular(singular) == entidades._singular(plural) == singular


@pytest.mark.parametrize("palabra", ["dos", "tres", "seis", "siete", "ocho", "cuarenta", "47", "medellin", "primero", "conocimiento"])
def test_las_palabras_que_no_son_plurales_no_se_tocan(palabra):
    assert entidades._singular(palabra) == palabra


def test_el_juzgado_de_la_ingesta_se_conserva_y_la_corrida_no_alerta_por_el_numero_gramatical(cfg, tmp_path):  # noqa: F811
    cliente = ClienteCaso(FakeClient(), juzgado_a_quo="Juzgado Primero Municipales")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert [m for m in v["alertas"]["apertura"] if "la ingesta extrajo" in m] == []
    assert v["metadatos"]["juzgado_a_quo"] == "Juzgado Primero Municipal"


def test_el_juzgado_distinto_alerta_en_la_corrida_y_se_conserva_el_de_la_ingesta(cfg, tmp_path):  # noqa: F811
    cliente = ClienteCaso(FakeClient(), juzgado_a_quo="Juzgado Segundo Municipal")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    (alerta,) = [m for m in v["alertas"]["apertura"] if "la ingesta extrajo" in m]
    assert "campo juzgado_a_quo" in alerta and "'Juzgado Primero Municipal'" in alerta and "'Juzgado Segundo Municipal'" in alerta
    assert v["metadatos"]["juzgado_a_quo"] == "Juzgado Primero Municipal"
