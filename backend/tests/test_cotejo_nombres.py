"""#266 y #279: el cotejo de las accionadas cuando el nombre de la ingesta y el del modelo no son iguales pero se parecen.

Todo es sintético (partes, entidades y escritos inventados; los topónimos son los de la lista cerrada de departamentos y capitales).
El modelo no corre: se le escriben a mano las lecturas que exhiben cada caso.
"""

from __future__ import annotations

import pytest

from test_entidades import alertas_de, correr, ingesta_con, salida, texto_de  # noqa: F401
from test_graph import AUTO, FALLO_DOCX, ClienteCaso, cfg, verificador  # noqa: F401  (fixtures)
from tutela2 import entidades
from tutela2.llm import FakeClient
from tutela2.models import MetadatosLLM

SECRETARIA = "SECRETARIA DE FOMENTO DE MANIZALES CALDAS"
SECRETARIA_LEIDA = "Secretaría de Fomento de Manizales"
INSTITUTO = "Instituto Departamental de Aguas de Caldas"
FEDERACION = "Federación Nacional de Ejemplos - FENAEJ"
ESCRITO_TRES = (
    "La accionante Marta Ejemplo presentó acción de tutela contra la Secretaría de Fomento de Manizales, el Instituto Departamental de "
    "Aguas de Caldas y la Federación Nacional de Ejemplos - FENAEJ por considerar vulnerados sus derechos fundamentales al mínimo vital "
    "y a la seguridad social, pues las tres entidades no atendieron su solicitud de pago de la prestación reconocida."
)
LEIDAS = [SECRETARIA_LEIDA, INSTITUTO, FEDERACION]
DOCUMENTOS = (FALLO_DOCX, AUTO, "por_radicar/OficioRemiteCorteConstitucional.docx", "borradores_correo/NotificacionFalloPartes.docx")


def cotejar(ingesta: list[str], modelo: list[str], escrito: str = ESCRITO_TRES, **otros):
    return entidades.cotejar_accionadas(ingesta_con(escrito, ingesta), MetadatosLLM(accionadas=modelo, **otros))


# --- #279: el departamento de más -------------------------------------------------------------------------------------------


def test_el_nombre_de_la_ingesta_con_el_departamento_de_mas_es_la_misma_entidad_y_la_lista_se_amplia():
    cotejo = cotejar([SECRETARIA], LEIDAS)

    assert cotejo.sin_par == [] and cotejo.ampliada and not cotejo.reemplazada
    assert cotejo.lista == [SECRETARIA, INSTITUTO.upper(), FEDERACION.upper()]
    [par] = cotejo.parecidos
    assert (par.ingesta, par.modelo, par.relacion, par.toponimos, par.resuelto) == (SECRETARIA, SECRETARIA_LEIDA, entidades.CONTENIDO, True, True)
    mensaje = entidades.mensaje_accionadas(cotejo)
    assert f"«{SECRETARIA_LEIDA}» está contenido en «{SECRETARIA}», que solo añade el nombre de un departamento o de una capital" in mensaje
    assert "se tomaron como la misma entidad" in mensaje and "Se agregaron a las accionadas" in mensaje
    assert "no coincide con ninguna" not in mensaje and "Queda" not in mensaje


def test_las_tres_accionadas_llegan_al_encabezado_el_auto_el_oficio_y_los_correos(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(ESCRITO_TRES, [SECRETARIA]), ClienteCaso(FakeClient(), accionadas=LEIDAS), decidir=True)

    assert valores["metadatos"]["accionadas"] == [SECRETARIA, INSTITUTO.upper(), FEDERACION.upper()]
    [alerta] = alertas_de(valores, "accionadas")
    assert alerta.startswith("ALERTA:") and "no coincide con ninguna" not in alerta
    assert not [m for m in valores["alertas"]["apertura"] if m.startswith("BLOQUEA:")]
    for nombre in DOCUMENTOS:
        texto = salida(tmp_path, nombre).upper()
        assert all(e.upper() in texto for e in (SECRETARIA, INSTITUTO, FEDERACION)), nombre


@pytest.mark.parametrize(
    "ingesta,modelo",
    [
        ([SECRETARIA], ["Secretaría de Fomento de Pereira", INSTITUTO, FEDERACION]),
        (["SECRETARIA DE FOMENTO DE MANIZALES"], ["Secretaría de Fomento de Pereira", INSTITUTO, FEDERACION]),
        ([SECRETARIA], ["Secretaría de Salud de Manizales", INSTITUTO, FEDERACION]),
        (["INSTITUTO DEPARTAMENTAL DE AGUAS DE CALDAS"], ["Caldas", SECRETARIA_LEIDA, FEDERACION]),
        (["DE CALDAS"], [INSTITUTO, SECRETARIA_LEIDA, FEDERACION]),
        (["MANIZALES CALDAS"], [SECRETARIA_LEIDA, INSTITUTO, FEDERACION]),
    ],
)
def test_dos_entidades_distintas_con_un_departamento_o_una_ciudad_en_comun_no_se_emparejan(ingesta, modelo):
    escrito = ESCRITO_TRES + " También se dirige contra la Secretaría de Fomento de Pereira y la Secretaría de Salud de Manizales."
    cotejo = cotejar(ingesta, modelo, escrito)

    assert cotejo.parecidos == [] and cotejo.sin_par == ingesta
    assert not cotejo.ampliada and not cotejo.reemplazada and cotejo.lista == ingesta
    assert "no coincide con ninguna que leyó el modelo" in entidades.mensaje_accionadas(cotejo)


def test_el_nombre_corto_del_modelo_que_no_consta_en_el_escrito_no_se_empareja_y_la_alerta_nombra_los_dos():
    escrito = "La accionante Marta Ejemplo presentó acción de tutela contra la Secretaría de Fomento y el Instituto Departamental de Aguas de Caldas."
    cotejo = cotejar([SECRETARIA], [SECRETARIA_LEIDA, INSTITUTO], escrito)

    [par] = cotejo.parecidos
    assert not par.resuelto and par.motivo == entidades.NO_CONSTA
    assert cotejo.sin_par == [SECRETARIA] and not cotejo.ampliada and cotejo.lista == [SECRETARIA]
    mensaje = entidades.mensaje_accionadas(cotejo)
    assert f"«{SECRETARIA_LEIDA}» está contenido en «{SECRETARIA}», que solo añade el nombre de un departamento o de una capital, pero «{SECRETARIA_LEIDA}» no consta en el escrito de tutela" in mensaje
    assert mensaje.endswith("Queda «SECRETARIA DE FOMENTO DE MANIZALES CALDAS» en el encabezado, el auto, el oficio y los correos. Se conserva la lectura del expediente; verifique cuál es correcto.")


def test_las_palabras_de_mas_de_la_ingesta_que_no_son_un_departamento_ni_una_capital_no_se_dan_por_basura():
    ingesta = "GOBERNACION DE CALDAS DIRECCION JURIDICA"
    escrito = "La accionante Marta Ejemplo presentó acción de tutela contra la Gobernación de Caldas y el Instituto Departamental de Aguas de Caldas."
    cotejo = cotejar([ingesta], ["Gobernación de Caldas", INSTITUTO], escrito)

    [par] = cotejo.parecidos
    assert par.relacion == entidades.CONTENIDO and not par.toponimos and not par.resuelto
    assert not cotejo.ampliada and cotejo.lista == [ingesta]
    mensaje = entidades.mensaje_accionadas(cotejo)
    assert f"«Gobernación de Caldas» está contenido en «{ingesta}», que tiene palabras de más (no son un departamento ni una capital): no se tomaron como la misma entidad" in mensaje
    assert f"Queda «{ingesta}»" in mensaje


def test_si_el_modelo_lee_dos_entidades_que_contienen_el_mismo_nombre_no_se_elige_ninguna():
    escrito = ESCRITO_TRES + " También contra la Secretaría de Fomento de Manizales Sede Norte."
    cotejo = cotejar(["SECRETARIA DE FOMENTO"], ["Secretaría de Fomento de Manizales", "Secretaría de Fomento de Pereira"], escrito)
    assert cotejo.parecidos == [] and cotejo.sin_par == ["SECRETARIA DE FOMENTO"] and cotejo.lista == ["SECRETARIA DE FOMENTO"]

    cotejo = cotejar(["SECRETARIA DE FOMENTO", "SECRETARIA DE FOMENTO SEDE NORTE"], ["Secretaría de Fomento de Manizales Sede Norte"], escrito)
    assert cotejo.parecidos == [] and not cotejo.ampliada and not cotejo.reemplazada


# --- #266: el nombre de la ingesta es una parte del que lee el modelo ------------------------------------------------------------


def test_el_nombre_mas_completo_del_modelo_que_consta_en_el_escrito_reemplaza_al_de_la_ingesta():
    cotejo = cotejar(["FEDERACION NACIONAL DE EJEMPLOS"], [FEDERACION])

    [par] = cotejo.parecidos
    assert par.relacion == entidades.EXTIENDE and par.resuelto and par.reemplaza
    assert cotejo.reemplazada and not cotejo.ampliada and cotejo.sin_par == []
    assert cotejo.lista == [FEDERACION.upper()] and cotejo.aplicada
    mensaje = entidades.mensaje_accionadas(cotejo)
    assert f"«FEDERACION NACIONAL DE EJEMPLOS» es solo una parte del nombre «{FEDERACION}», que consta completo en el escrito de tutela" in mensaje
    assert f"se usó «{FEDERACION}» en lugar de «FEDERACION NACIONAL DE EJEMPLOS»; verifique que sea el nombre correcto." in mensaje
    assert mensaje.startswith("ALERTA:") and "Se conserva" not in mensaje


def test_el_nombre_mas_completo_se_usa_en_los_documentos_del_caso(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(ESCRITO_TRES, ["FEDERACION NACIONAL DE EJEMPLOS"]), ClienteCaso(FakeClient(), accionadas=[FEDERACION]), decidir=True)

    assert valores["metadatos"]["accionadas"] == [FEDERACION.upper()]
    [alerta] = alertas_de(valores, "accionadas")
    assert "se usó" in alerta and "Se conserva" not in alerta
    assert not [m for m in valores["alertas"]["apertura"] if m.startswith("BLOQUEA:")]
    for nombre in DOCUMENTOS:
        assert FEDERACION.upper() in salida(tmp_path, nombre).upper(), nombre


@pytest.mark.parametrize(
    "escrito,motivo,frase",
    [
        ("La accionante Marta Ejemplo presentó acción de tutela contra la Federación Nacional de Ejemplos.", entidades.NO_CONSTA, "no consta en el escrito de tutela"),
        ("La accionante Marta Ejemplo contra FENAEJ y la Federación Nacional.", entidades.NO_CONSTA, "no consta en el escrito de tutela"),
        ("", entidades.SIN_ESCRITO, "no se pudo comprobar en el escrito de tutela, que no está entre los documentos o no tiene texto legible"),
    ],
)
def test_el_nombre_mas_completo_que_no_se_puede_comprobar_no_reemplaza_y_la_alerta_nombra_los_dos(escrito, motivo, frase):
    cotejo = cotejar(["FEDERACION NACIONAL DE EJEMPLOS"], [FEDERACION], escrito)

    [par] = cotejo.parecidos
    assert par.relacion == entidades.EXTIENDE and par.motivo == motivo and not par.resuelto
    assert not cotejo.reemplazada and not cotejo.ampliada and cotejo.lista == ["FEDERACION NACIONAL DE EJEMPLOS"]
    mensaje = entidades.mensaje_accionadas(cotejo)
    assert f"«{FEDERACION}» tiene todas las palabras de «FEDERACION NACIONAL DE EJEMPLOS» y más, pero {frase}" in mensaje
    assert mensaje.endswith("Queda «FEDERACION NACIONAL DE EJEMPLOS» en el encabezado, el auto, el oficio y los correos. Se conserva la lectura del expediente; verifique cuál es correcto.")


def test_el_nombre_del_modelo_que_es_el_accionante_no_amplia_a_una_accionada():
    cotejo = cotejar(["FEDERACION NACIONAL"], [FEDERACION], accionante=FEDERACION)
    [par] = cotejo.parecidos
    assert par.motivo == entidades.OTRA_PARTE and not cotejo.reemplazada and cotejo.lista == ["FEDERACION NACIONAL"]


def test_lo_que_el_usuario_corrigio_en_documentos_ni_se_reemplaza_ni_se_amplia():
    ing = ingesta_con(ESCRITO_TRES, [SECRETARIA, "FEDERACION NACIONAL DE EJEMPLOS"], accionadas_corregidas=True)
    cotejo = entidades.cotejar_accionadas(ing, MetadatosLLM(accionadas=LEIDAS))
    assert cotejo.fijada and not cotejo.aplicada and cotejo.lista == [SECRETARIA, "FEDERACION NACIONAL DE EJEMPLOS"]
    assert "usted indicó en Documentos" in entidades.mensaje_accionadas(cotejo)


def test_si_otra_entidad_de_la_ingesta_no_tiene_par_no_se_cambia_ningun_nombre():
    cotejo = cotejar(["FEDERACION NACIONAL DE EJEMPLOS", "OTRA ENTIDAD SIN PAR S.A."], [FEDERACION, INSTITUTO])
    assert [p.resuelto for p in cotejo.parecidos] == [True]
    assert cotejo.sin_par == ["OTRA ENTIDAD SIN PAR S.A."] and not cotejo.aplicada
    assert cotejo.lista == ["FEDERACION NACIONAL DE EJEMPLOS", "OTRA ENTIDAD SIN PAR S.A."]


# --- el nombre comercial anterior y la razón social actual ---------------------------------------------------------------------


NOMBRE_ANTIGUO = "FINANCIERA AURORA"
RAZON_SOCIAL = "Préstamos del Sol Compañía de Financiamiento S.A."
ESCRITO_FINANCIERA = "La accionante Marta Ejemplo presentó acción de tutela contra Préstamos del Sol Compañía de Financiamiento S.A. por no entregar el paz y salvo."


def test_un_nombre_sin_ninguna_palabra_en_comun_no_se_resuelve_solo_y_la_alerta_nombra_los_dos():
    cotejo = cotejar([NOMBRE_ANTIGUO], [RAZON_SOCIAL], ESCRITO_FINANCIERA)

    assert cotejo.parecidos == [] and cotejo.sin_par == [NOMBRE_ANTIGUO]
    assert cotejo.de_mas == [(RAZON_SOCIAL, None)] and not cotejo.ampliada and cotejo.lista == [NOMBRE_ANTIGUO]
    mensaje = entidades.mensaje_accionadas(cotejo)
    assert f"«{NOMBRE_ANTIGUO}» no coincide con ninguna que leyó el modelo" in mensaje
    assert f"«{RAZON_SOCIAL}» no figura en la lectura del expediente y consta en el escrito de tutela" in mensaje
    assert "un nombre comercial anterior o un cambio de razón social" in mensaje and "el programa no lo resuelve por su cuenta" in mensaje
    assert mensaje.endswith(f"Queda «{NOMBRE_ANTIGUO}» en el encabezado, el auto, el oficio y los correos. Se conserva la lectura del expediente; verifique cuál es correcto.")


def test_la_razon_social_que_incluye_el_nombre_anterior_gana_solo_si_consta_completa_en_el_escrito():
    leida = "Financiera Aurora Compañía de Financiamiento S.A."
    confirmada = cotejar([NOMBRE_ANTIGUO], [leida], "La accionante Marta Ejemplo presentó tutela contra Financiera Aurora Compañía de Financiamiento S.A. por demora.")
    assert confirmada.reemplazada and confirmada.lista == [leida.upper()]

    sin_confirmar = cotejar([NOMBRE_ANTIGUO], [leida], "La accionante Marta Ejemplo presentó tutela contra Financiera Aurora por demora.")
    assert not sin_confirmar.reemplazada and sin_confirmar.lista == [NOMBRE_ANTIGUO]
    assert f"«{leida}» tiene todas las palabras de «{NOMBRE_ANTIGUO}» y más, pero no consta en el escrito de tutela" in entidades.mensaje_accionadas(sin_confirmar)


def test_la_alerta_de_un_nombre_ajeno_no_habla_de_razon_social_si_lo_que_difiere_es_el_accionante():
    cotejo = cotejar([NOMBRE_ANTIGUO], [RAZON_SOCIAL], ESCRITO_FINANCIERA, accionante=RAZON_SOCIAL)
    assert cotejo.de_mas == [(RAZON_SOCIAL, entidades.OTRA_PARTE)]
    assert "razón social" not in entidades.mensaje_accionadas(cotejo)


# --- lo que ya funcionaba y no cambia -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("leidas", [["Industrias Cobalto SAS"], ["INDUSTRIAS COBALTO S.A.S."], ["industrias   cobalto s.a.s"]])
def test_la_misma_entidad_escrita_de_otra_forma_no_es_una_diferencia(leidas):
    cotejo = cotejar(["INDUSTRIAS COBALTO S.A.S."], leidas)
    assert cotejo.parecidos == [] and not cotejo.con_diferencias and not cotejo.aplicada


def test_el_nombre_corto_del_modelo_con_el_departamento_de_la_ingesta_sin_entidades_de_mas_no_alerta_ni_cambia_nada(cfg, tmp_path):
    valores = correr(cfg, tmp_path, ingesta_con(ESCRITO_TRES, [SECRETARIA]), ClienteCaso(FakeClient(), accionadas=[SECRETARIA_LEIDA]))
    assert valores["metadatos"]["accionadas"] == [SECRETARIA]
    assert alertas_de(valores, "accionadas") == []


@pytest.mark.parametrize(
    "nombre,sobrantes,esperado",
    [
        ("Secretaría de Fomento de Manizales Caldas", {"caldas"}, True),
        ("Secretaría de Fomento de Bogotá D.C.", {"bogota", "dc"}, True),
        ("Secretaría de Fomento del Valle del Cauca", {"valle", "cauca"}, True),
        ("Secretaría de Fomento de Norte de Santander", {"norte", "santander"}, True),
        ("SECRETARIA DE FOMENTO DE SANTA MARTA MAGDALENA", {"santa", "marta", "magdalena"}, True),
        ("Clínica Santa María de Ejemplo", {"santa", "maria"}, False),
        ("Fundación Valle de Ejemplo", {"valle"}, False),
        ("Fundación Norte Sur", {"norte"}, False),
        ("Secretaría de Fomento de Manizales Caldas", {"fomento"}, False),
        ("Secretaría de Fomento de Manizales Caldas", set(), False),
    ],
)
def test_solo_los_nombres_de_departamento_y_de_capital_cuentan_como_toponimos(nombre, sobrantes, esperado):
    assert entidades._solo_toponimos(nombre, sobrantes) is esperado
