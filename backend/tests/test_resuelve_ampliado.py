"""#253: el RESUELVE con revocación parcial, pronunciamientos por entidad y confirmación. Partes y radicados sintéticos."""

from __future__ import annotations

import hashlib
import itertools
import json

import pytest
from test_api import _parrafos_fallo, caso, sin_red  # noqa: F401  (fixtures)
from test_graph import ingesta_sintetica

from tutela2 import api, decision_vista, formulas, ingest, lint
from tutela2.models import (
    CasoConcretoLLM,
    Compulsa,
    Decision,
    DisposicionDerecho,
    Fechas,
    Metadatos,
    Orden,
    ParrafoLLM,
)

EN_CUANTO = "declaró la configuración de la cosa juzgada respecto del derecho fundamental de petición"
PUNTOS = ["la desvinculación de la Entidad Delta", "la abstención de imponer sanciones derivadas de temeridad procesal"]


def md(**kw) -> Metadatos:
    base = dict(
        cui_2a="05001408801820260053001",
        accionante="Ana Ejemplo",
        accionadas=["Fuente Beta S.A.", "Operador Alfa S.A.", "Operador Gamma S.A."],
        vinculadas=["Entidad Delta"],
        accionante_tratamiento="la señora",
        accionante_identificacion="identificada con cédula de ciudadanía 1.111.111",
        juzgado_a_quo_numero=18,
        juzgado_a_quo_funcion="control_garantias",
        juzgado_a_quo_letras="Dieciocho",
        resultado_a_quo="declaró la cosa juzgada respecto del derecho de petición",
        derechos_invocados=["petición"],
        fechas=Fechas(fallo_a_quo="2026-10-06"),
    )
    base.update(kw)
    return Metadatos(**base)


def dec(**kw) -> Decision:
    base = dict(
        accion="decidir",
        resultado="REVOCAR",
        sustitutiva="NEGAR",
        eje="x",
        derechos=[DisposicionDerecho(derecho="petición", disposicion="NIEGA")],
        decidido_por="Oficial Mayor",
    )
    base.update(kw)
    return Decision(**base)


def textos(d: Decision, m: Metadatos | None = None) -> dict[str, str]:
    return {n.clave: n.texto for n in formulas.numerales(d, m or md())}


# --- compatibilidad: lo que ya existe no cambia ------------------------------------------------------------------------


def _matriz_legado() -> str:
    m = md(
        accionadas=["Banco Ejemplo S.A."],
        resultado_a_quo="declaró improcedente el amparo solicitado.",
        derechos_invocados=["mínimo vital", "vida digna"],
    )
    salida = []
    for res, sust, causal in itertools.product(
        ["CONFIRMAR", "REVOCAR", "MODIFICAR", None],
        [None, "AMPARAR", "NEGAR", "IMPROCEDENTE", "CARENCIA_HECHO_SUPERADO", "CARENCIA_DANO_CONSUMADO", "CARENCIA_SOBREVINIENTE"],
        [None, "COSA_JUZGADA", "SUBSIDIARIEDAD"],
    ):
        for derechos in (
            [],
            [DisposicionDerecho(derecho="mínimo vital"), DisposicionDerecho(derecho="vida digna", disposicion="NIEGA")],
            [DisposicionDerecho(derecho="el libre desarrollo", disposicion="NIEGA")],
        ):
            for extra in (
                {},
                {"desvincular": ["la ADRES"], "prevenir": ["el BANCO"], "compulsa": Compulsa(respecto_de="el funcionario X")},
                {"etiqueta_encabezado": "CONFIRMA CON MODIFICACIONES", "numerales_libres": ["CONFIRMAR en lo demás."], "orden_numerales": ["libre:0", "resultado"]},
            ):
                d = Decision(
                    accion="decidir", resultado=res, sustitutiva=sust, causal=causal, eje="x", derechos=derechos,
                    ordenes=[Orden(destinatario="el BANCO", conducta="pague")], **extra,
                )
                salida.append(
                    [formulas.encabezado_decision(d), [(n.clave, n.texto, n.negritas, n.literales) for n in formulas.numerales(d, m)], d.errores(), d.advertencias()]
                )
    return json.dumps(salida, ensure_ascii=False, sort_keys=True)


def test_las_decisiones_anteriores_dan_exactamente_el_mismo_resuelve_encabezado_y_avisos():
    """Huella del resultado de 756 decisiones sin campos nuevos calculada sobre main (ecbad48) antes de este cambio."""
    huella = hashlib.sha256(_matriz_legado().encode("utf-8")).hexdigest()
    assert huella == "87e8e162d23451293dba7921848c8a2dd3b3713240da015af48688a6bb3f58e4"


def test_una_decision_anterior_se_lee_sin_los_campos_nuevos_y_no_los_vuelca():
    d = Decision.model_validate({"accion": "decidir", "resultado": "REVOCAR", "sustitutiva": "NEGAR", "eje": "x"})
    assert d.alcance.tipo == "TOTAL" and d.frente_a == [] and d.pronunciamientos == [] and d.confirmacion.vacia
    assert d.extensiones_vacias() == {"alcance", "frente_a", "pronunciamientos", "confirmacion"}
    volcado = d.model_dump(mode="json", exclude=d.extensiones_vacias())
    assert not {"alcance", "frente_a", "pronunciamientos", "confirmacion"} & set(volcado)
    assert not d.usa_resuelve_ampliado()


def test_los_campos_en_su_valor_vacio_no_cambian_nada():
    base = dec()
    vacia = dec(alcance={"tipo": "TOTAL"}, frente_a=[], pronunciamientos=[], confirmacion={"en_lo_demas": False, "puntos": []})
    assert textos(vacia) == textos(base)
    assert formulas.encabezado_decision(vacia) == formulas.encabezado_decision(base) == "REVOCA Y NIEGA"


# --- (1) revocación parcial -------------------------------------------------------------------------------------------


def test_revocar_parcialmente_un_numeral_con_su_alcance():
    d = dec(alcance={"tipo": "PARCIAL", "numeral": "primero", "en_cuanto": EN_CUANTO})
    assert textos(d)["resultado"] == (
        "REVOCAR PARCIALMENTE el numeral primero de la sentencia proferida el 6 de octubre de 2026 por el Juzgado Dieciocho (18) "
        f"Penal Municipal con Función de Control de Garantías de Medellín, exclusivamente en cuanto {EN_CUANTO}, de conformidad "
        "con lo expuesto en la parte motiva de este proveído."
    )
    assert formulas.numerales(d, md())[0].negritas == ["REVOCAR PARCIALMENTE"]


@pytest.mark.parametrize(
    "numeral,esperado",
    [
        ("primero", "el numeral primero"),
        ("el numeral primero", "el numeral primero"),
        ("Numeral segundo", "el numeral segundo"),
        ("primero y tercero", "los numerales primero y tercero"),
        ("los numerales primero y segundo", "los numerales primero y segundo"),
        ("segundo, tercero y cuarto", "los numerales segundo, tercero y cuarto"),
        ("primero al tercero", "los numerales primero al tercero"),
        ("2", "el numeral 2"),
        ("", None),
        ("  ", None),
    ],
)
def test_el_numeral_se_escribe_en_singular_o_plural(numeral, esperado):
    texto = textos(dec(alcance={"tipo": "PARCIAL", "numeral": numeral, "en_cuanto": "x"}))["resultado"]
    objeto = "REVOCAR PARCIALMENTE " + (f"{esperado} de la sentencia" if esperado else "la sentencia") + " proferida el 6 de octubre"
    assert texto.startswith(objeto)


def test_la_revocacion_parcial_sin_en_cuanto_marca_la_falta_y_no_se_puede_enviar():
    d = dec(alcance={"tipo": "PARCIAL", "numeral": "primero"})
    assert "⟦FALTA: alcance de la revocación⟧" in textos(d)["resultado"]
    assert any("alcance parcial" in e for e in d.errores())


def test_modificar_parcialmente_conserva_el_verbo():
    d = dec(resultado="MODIFICAR", alcance={"tipo": "PARCIAL", "numeral": "segundo", "en_cuanto": "ordenó entregar el medicamento"})
    assert textos(d)["resultado"].startswith("MODIFICAR el numeral segundo de la sentencia proferida el 6 de octubre de 2026")
    assert "exclusivamente en cuanto ordenó entregar el medicamento," in textos(d)["resultado"]


def test_el_alcance_total_es_el_numeral_de_siempre():
    d = dec(alcance={"tipo": "TOTAL", "numeral": "primero", "en_cuanto": "ignorado"})
    assert textos(d)["resultado"].startswith("REVOCAR la sentencia proferida el 6 de octubre de 2026")
    assert "exclusivamente" not in textos(d)["resultado"]


# --- (2) pronunciamientos por entidad ---------------------------------------------------------------------------------


def test_negar_frente_a_varias_entidades_solo_la_primera_contrae():
    d = dec(frente_a=["Fuente Beta S.A.", "el Operador Alfa S.A."])
    assert textos(d)["sustitutiva"] == (
        "NEGAR el amparo solicitado por la señora ANA EJEMPLO respecto del derecho fundamental a la petición "
        "frente a la Fuente Beta S.A. y el Operador Alfa S.A., por las razones expuestas en este proveído."
    )
    assert textos(dec(frente_a=["el Operador Alfa S.A.", "la Fuente Beta S.A."]))["sustitutiva"].endswith(
        "frente al Operador Alfa S.A. y la Fuente Beta S.A., por las razones expuestas en este proveído."
    )


@pytest.mark.parametrize(
    "entidad,esperado",
    [
        ("Operador Alfa S.A.", "el Operador Alfa S.A."),
        ("Fuente Beta S.A.", "la Fuente Beta S.A."),
        ("EPS SALUD UNO S.A.S.", "la EPS SALUD UNO S.A.S."),
        ("ADRES", "la ADRES"),
        ("Fiduciaria Ejemplo S.A.", "la Fiduciaria Ejemplo S.A."),
        ("Banco Ejemplo S.A.", "el Banco Ejemplo S.A."),
        ("el Banco Ejemplo S.A.", "el Banco Ejemplo S.A."),
        ("El Fondo Ejemplo", "el Fondo Ejemplo"),
        ("las Empresas Ejemplo", "las Empresas Ejemplo"),
    ],
)
def test_el_articulo_de_la_entidad(entidad, esperado):
    assert formulas.articulo_entidad(entidad) == esperado


def test_se_puede_corregir_el_articulo_escribiendolo():
    texto = textos(dec(frente_a=["la Fuente Beta S.A."]))["sustitutiva"]
    assert "frente a la Fuente Beta S.A.," in texto


def test_negar_sin_derechos_con_pronunciamiento_es_general_y_lleva_la_entidad():
    d = dec(derechos=[DisposicionDerecho(derecho="petición", disposicion="SIN_PRONUNCIAMIENTO")], frente_a=["Operador Alfa S.A."])
    assert textos(d)["sustitutiva"] == (
        "NEGAR el amparo solicitado por la señora ANA EJEMPLO frente al Operador Alfa S.A., por las razones expuestas en este proveído."
    )


def test_amparar_frente_a_una_entidad_va_antes_del_punto_y_tras_la_identificacion():
    d = dec(
        sustitutiva="AMPARAR",
        derechos=[DisposicionDerecho(derecho="petición")],
        frente_a=["Operador Alfa S.A."],
        ordenes=[Orden(destinatario="el Operador Alfa S.A.", conducta="responda")],
    )
    assert textos(d)["sustitutiva"] == (
        "AMPARAR el derecho fundamental a la petición de la señora ANA EJEMPLO, identificada con cédula de ciudadanía 1.111.111, "
        "frente al Operador Alfa S.A."
    )


def test_improcedente_y_carencia_frente_a_una_entidad():
    assert textos(dec(sustitutiva="IMPROCEDENTE", frente_a=["la EPS Épsilon"]))["sustitutiva"] == (
        "DECLARAR IMPROCEDENTE la acción de tutela promovida por la señora ANA EJEMPLO frente a la EPS Épsilon, "
        "por las razones expuestas en este proveído."
    )
    assert textos(dec(sustitutiva="IMPROCEDENTE", causal="SUBSIDIARIEDAD", frente_a=["la EPS Épsilon"]))["sustitutiva"].endswith(
        "frente a la EPS Épsilon, por no cumplirse el requisito de subsidiariedad."
    )
    assert textos(dec(sustitutiva="CARENCIA_HECHO_SUPERADO", frente_a=["Operador Alfa S.A."]))["sustitutiva"] == (
        "DECLARAR LA CARENCIA ACTUAL DE OBJETO POR HECHO SUPERADO en la acción de tutela promovida por la señora ANA EJEMPLO "
        "frente al Operador Alfa S.A., por las razones expuestas en este proveído."
    )


def test_otros_pronunciamientos_salen_tras_la_sustitutiva_y_antes_de_las_ordenes():
    d = dec(
        frente_a=["Fuente Beta S.A.", "Operador Alfa S.A."],
        pronunciamientos=[
            {"sentido": "NEGAR", "frente_a": ["Operador Gamma S.A."]},
            {"sentido": "IMPROCEDENTE", "frente_a": ["la EPS Épsilon"]},
        ],
        prevenir=["el BANCO"],
    )
    claves = [n.clave for n in formulas.numerales(d, md())]
    assert claves == ["resultado", "sustitutiva", "pronunciamiento:0", "pronunciamiento:1", "prevenir", "notificar", "remitir"]
    t = textos(d)
    assert t["pronunciamiento:0"] == (
        "NEGAR el amparo solicitado por la señora ANA EJEMPLO respecto del derecho fundamental a la petición "
        "frente al Operador Gamma S.A., por las razones expuestas en este proveído."
    )
    assert t["pronunciamiento:1"].startswith("DECLARAR IMPROCEDENTE la acción de tutela promovida por la señora ANA EJEMPLO frente a la EPS Épsilon,")


def test_un_pronunciamiento_negar_junto_a_un_amparo_solo_niega_los_derechos_marcados():
    d = dec(
        sustitutiva="AMPARAR",
        derechos=[DisposicionDerecho(derecho="salud"), DisposicionDerecho(derecho="vida digna", disposicion="AMPARA")],
        frente_a=["Operador Alfa S.A."],
        pronunciamientos=[{"sentido": "NEGAR", "frente_a": ["Operador Gamma S.A."]}],
        ordenes=[Orden(destinatario="el Operador Alfa S.A.", conducta="responda")],
    )
    texto = textos(d)["pronunciamiento:0"]
    assert texto == "NEGAR el amparo solicitado por la señora ANA EJEMPLO frente al Operador Gamma S.A., por las razones expuestas en este proveído."
    assert "salud" not in texto and "vida" not in texto


def test_negar_principal_con_un_amparo_adicional_no_niega_los_derechos_que_se_amparan():
    d = dec(
        derechos=[DisposicionDerecho(derecho="salud"), DisposicionDerecho(derecho="vida digna", disposicion="NIEGA")],
        frente_a=["Operador Gamma S.A."],
        pronunciamientos=[{"sentido": "AMPARAR", "frente_a": ["Operador Alfa S.A."]}],
        ordenes=[Orden(destinatario="el Operador Alfa S.A.", conducta="responda")],
    )
    t = textos(d)
    assert "vida digna" in t["sustitutiva"] and "salud" not in t["sustitutiva"]
    assert t["pronunciamiento:0"].startswith("AMPARAR el derecho fundamental a la salud de la señora ANA EJEMPLO")
    assert t["pronunciamiento:0"].endswith("frente al Operador Alfa S.A.")


def test_un_pronunciamiento_sin_sentido_marca_la_falta():
    d = dec(pronunciamientos=[{"frente_a": ["Operador Gamma S.A."]}])
    assert textos(d)["pronunciamiento:0"] == "⟦FALTA: decisión sustitutiva⟧"
    assert any("pronunciamiento 1 no indica qué se decide" in e for e in d.errores())


# --- (3) confirmación -------------------------------------------------------------------------------------------------


def test_confirmar_puntos_concretos_como_el_fallo_del_despacho():
    d = dec(confirmacion={"puntos": PUNTOS})
    assert textos(d)["confirmacion"] == (
        "CONFIRMAR la providencia impugnada, singularmente en lo relativo a la desvinculación de la Entidad Delta y a la abstención "
        "de imponer sanciones derivadas de temeridad procesal, de conformidad con lo expuesto en la parte motiva de este proveído."
    )
    assert formulas.numerales(d, md())[-3].negritas == ["CONFIRMAR"]


def test_confirmar_en_lo_demas_solo_y_con_puntos():
    solo = textos(dec(confirmacion={"en_lo_demas": True}))["confirmacion"]
    assert solo == "CONFIRMAR en lo demás la providencia impugnada, de conformidad con lo expuesto en la parte motiva de este proveído."
    ambos = textos(dec(confirmacion={"en_lo_demas": True, "puntos": PUNTOS[:1]}))["confirmacion"]
    assert ambos.startswith("CONFIRMAR en lo demás la providencia impugnada, singularmente en lo relativo a la desvinculación de la Entidad Delta,")


@pytest.mark.parametrize(
    "punto,esperado",
    [
        ("la desvinculación de X", "a la desvinculación de X"),
        ("el archivo de la actuación", "al archivo de la actuación"),
        ("a la temeridad", "a la temeridad"),
        ("al archivo", "al archivo"),
        ("las costas", "a las costas"),
        ("desvinculación de X", "a la desvinculación de X"),
    ],
)
def test_cada_punto_confirmado_lleva_su_a_o_al(punto, esperado):
    assert f"singularmente en lo relativo {esperado}," in textos(dec(confirmacion={"puntos": [punto]}))["confirmacion"]


def test_la_confirmacion_va_tras_las_ordenes_y_los_numerales_libres_y_antes_de_notificar():
    d = dec(
        sustitutiva="AMPARAR",
        derechos=[DisposicionDerecho(derecho="petición")],
        ordenes=[Orden(destinatario="el Operador Alfa S.A.", conducta="responda")],
        numerales_libres=["ADVERTIR a las partes que sí."],
        confirmacion={"en_lo_demas": True},
    )
    claves = [n.clave for n in formulas.numerales(d, md())]
    assert claves == ["resultado", "sustitutiva", "orden:0", "libre:0", "confirmacion", "notificar", "remitir"]


def test_los_numerales_nuevos_se_pueden_reordenar():
    d = dec(
        pronunciamientos=[{"sentido": "IMPROCEDENTE", "frente_a": ["la EPS Épsilon"]}],
        confirmacion={"en_lo_demas": True},
        orden_numerales=["resultado", "confirmacion", "pronunciamiento:0", "sustitutiva"],
    )
    claves = [n.clave for n in formulas.numerales(d, md())]
    assert claves == ["resultado", "confirmacion", "pronunciamiento:0", "sustitutiva", "notificar", "remitir"]
    assert not d.errores()


def test_las_claves_de_orden_de_los_numerales_nuevos_se_validan():
    d = dec(pronunciamientos=[{"sentido": "NEGAR"}], orden_numerales=["pronunciamiento:0", "pronunciamiento:1", "confirmacion"])
    assert d.errores() == ["Clave de numeral inválida en el orden: 'pronunciamiento:1'."]


def test_confirmar_la_sentencia_entera_no_admite_los_campos_nuevos():
    for extra in (
        {"alcance": {"tipo": "PARCIAL", "en_cuanto": "x"}},
        {"frente_a": ["Operador Alfa S.A."]},
        {"pronunciamientos": [{"sentido": "NEGAR"}]},
        {"confirmacion": {"en_lo_demas": True}},
    ):
        d = dec(resultado="CONFIRMAR", sustitutiva=None, **extra)
        assert any("se confirma toda la sentencia" in e for e in d.errores()), extra
    d = dec(resultado="CONFIRMAR", sustitutiva=None, alcance={"tipo": "PARCIAL"})
    assert "confirmacion" not in textos(d)
    assert textos(d)["resultado"].startswith("CONFIRMAR la sentencia proferida")


# --- (4) encabezado ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kw,esperado",
    [
        ({}, "REVOCA Y NIEGA"),
        ({"resultado": "CONFIRMAR", "sustitutiva": None}, "CONFIRMA"),
        ({"resultado": "MODIFICAR"}, "MODIFICA Y NIEGA"),
        ({"sustitutiva": "IMPROCEDENTE", "causal": "COSA_JUZGADA"}, "REVOCA Y DECLARA IMPROCEDENTE POR COSA JUZGADA"),
        ({"alcance": {"tipo": "PARCIAL", "numeral": "primero", "en_cuanto": "x"}}, "REVOCA PARCIALMENTE"),
        ({"alcance": {"tipo": "PARCIAL", "en_cuanto": "x"}, "pronunciamientos": [{"sentido": "NEGAR"}]}, "REVOCA PARCIALMENTE"),
        ({"alcance": {"tipo": "PARCIAL", "en_cuanto": "x"}, "confirmacion": {"en_lo_demas": True}}, "REVOCA PARCIALMENTE"),
        ({"frente_a": ["Operador Alfa S.A."]}, "REVOCA"),
        ({"pronunciamientos": [{"sentido": "IMPROCEDENTE", "frente_a": ["Operador Alfa S.A."]}]}, "REVOCA"),
        ({"confirmacion": {"puntos": ["la temeridad"]}}, "REVOCA"),
        ({"sustitutiva": "IMPROCEDENTE", "causal": "COSA_JUZGADA", "frente_a": ["la EPS Épsilon"]}, "REVOCA"),
        ({"resultado": "MODIFICAR", "alcance": {"tipo": "PARCIAL", "en_cuanto": "x"}}, "MODIFICA"),
        ({"resultado": "MODIFICAR", "frente_a": ["Operador Alfa S.A."]}, "MODIFICA"),
        ({"alcance": {"tipo": "PARCIAL", "en_cuanto": "x"}, "etiqueta_encabezado": "REVOCA"}, "REVOCA"),
    ],
)
def test_encabezado_de_la_decision(kw, esperado):
    assert formulas.encabezado_decision(dec(**kw)) == esperado


# --- el caso completo del issue, con partes inventadas ----------------------------------------------------------------


def test_el_resuelve_del_despacho_con_el_formulario():
    d = dec(
        alcance={"tipo": "PARCIAL", "numeral": "primero", "en_cuanto": EN_CUANTO},
        frente_a=["Fuente Beta S.A.", "el Operador Alfa S.A."],
        pronunciamientos=[
            {"sentido": "NEGAR", "frente_a": ["Operador Gamma S.A."]},
            {"sentido": "IMPROCEDENTE", "frente_a": ["la EPS Épsilon"]},
        ],
        confirmacion={"puntos": PUNTOS},
    )
    assert not d.errores() and [a for a in d.advertencias() if "pronunciamiento" in a] == []
    numerales = formulas.numerales(d, md())
    assert [n.texto.split(" ")[0] for n in numerales] == ["REVOCAR", "NEGAR", "NEGAR", "DECLARAR", "CONFIRMAR", "NOTIFICAR", "REMITIR"]
    assert numerales[0].texto.startswith("REVOCAR PARCIALMENTE el numeral primero de la sentencia proferida el 6 de octubre de 2026")
    assert "frente a la Fuente Beta S.A. y el Operador Alfa S.A.," in numerales[1].texto
    assert "frente al Operador Gamma S.A.," in numerales[2].texto
    assert numerales[4].texto.startswith("CONFIRMAR la providencia impugnada, singularmente en lo relativo a la desvinculación de la Entidad Delta y a la abstención")
    assert formulas.encabezado_decision(d) == "REVOCA PARCIALMENTE"


# --- avisos -----------------------------------------------------------------------------------------------------------


def test_aviso_de_confirmar_en_lo_demas_con_una_revocacion_total():
    avisos = dec(confirmacion={"en_lo_demas": True}).advertencias()
    assert any("no queda nada que confirmar" in a for a in avisos)
    assert not any("no queda nada que confirmar" in a for a in dec(alcance={"tipo": "PARCIAL", "en_cuanto": "x"}, confirmacion={"en_lo_demas": True}).advertencias())
    assert not any("no queda nada que confirmar" in a for a in dec(resultado="MODIFICAR", confirmacion={"en_lo_demas": True}).advertencias())


def test_aviso_de_pronunciamientos_sin_entidad_y_de_entidades_repetidas():
    sin = dec(pronunciamientos=[{"sentido": "IMPROCEDENTE", "frente_a": ["Operador Alfa S.A."]}]).advertencias()
    assert any(a.startswith("Hay varios pronunciamientos y «NEGAR» no indica frente a quién") for a in sin)
    ambos = dec(pronunciamientos=[{"sentido": "IMPROCEDENTE"}]).advertencias()
    assert any("«NEGAR» y «IMPROCEDENTE» no indican frente a quién" in a for a in ambos)
    completo = dec(frente_a=["Operador Alfa S.A."], pronunciamientos=[{"sentido": "IMPROCEDENTE", "frente_a": ["la EPS Épsilon"]}])
    assert not [a for a in completo.advertencias() if "frente a quién" in a or "más de un pronunciamiento" in a]
    repetida = dec(frente_a=["el Operador Alfa S.A."], pronunciamientos=[{"sentido": "IMPROCEDENTE", "frente_a": ["Operador Alfa S.A."]}])
    assert any(a == "El Operador Alfa S.A. aparece en más de un pronunciamiento." for a in repetida.advertencias())


def test_un_pronunciamiento_que_ampara_exige_orden_y_derecho_en_ampara():
    d = dec(pronunciamientos=[{"sentido": "AMPARAR", "frente_a": ["Operador Alfa S.A."]}])
    errores = d.errores()
    assert "Si se ampara, hay que indicar al menos una orden." in errores
    assert any(e.startswith("Al amparar, deje al menos un derecho") for e in errores)
    ok = dec(
        derechos=[DisposicionDerecho(derecho="petición"), DisposicionDerecho(derecho="salud", disposicion="NIEGA")],
        pronunciamientos=[{"sentido": "AMPARAR", "frente_a": ["Operador Alfa S.A."]}],
        ordenes=[Orden(destinatario="el Operador Alfa S.A.", conducta="responda")],
    )
    assert ok.errores() == []
    assert not [a for a in ok.advertencias() if a.startswith("Con «Negar el amparo»")]


# --- el servidor: vista previa y validación ---------------------------------------------------------------------------


CUERPO = {
    "accion": "decidir",
    "resultado": "REVOCAR",
    "alcance": {"tipo": "PARCIAL", "numeral": "primero", "en_cuanto": EN_CUANTO},
    "sustitutiva": "NEGAR",
    "eje": "El Despacho considera que no hubo cosa juzgada.",
    "derechos": [{"derecho": "petición", "disposicion": "NIEGA"}],
    "frente_a": ["Fuente Beta S.A.", "el Operador Alfa S.A."],
    "pronunciamientos": [{"sentido": "NEGAR", "frente_a": ["Operador Gamma S.A."]}],
    "confirmacion": {"en_lo_demas": True, "puntos": PUNTOS},
    "decidido_por": "Oficial Mayor",
}


def test_la_vista_previa_devuelve_los_numerales_y_el_encabezado_nuevos():
    vista = decision_vista.decision_vista(CUERPO, md())
    assert vista["faltantes"] == []
    assert [n["clave"] for n in vista["numerales"]] == ["resultado", "sustitutiva", "pronunciamiento:0", "confirmacion", "notificar", "remitir"]
    assert vista["encabezado"] == "REVOCA PARCIALMENTE"
    assert decision_vista.faltantes_de(CUERPO) == []


def test_la_vista_previa_marca_cada_campo_incompleto():
    cuerpo = {
        **CUERPO,
        "alcance": {"tipo": "PARCIAL", "en_cuanto": "  "},
        "pronunciamientos": [{"frente_a": ["Operador Gamma S.A."]}],
        "confirmacion": {"en_lo_demas": False, "puntos": ["la temeridad", "  "]},
    }
    campos = {f["campo"] for f in decision_vista.decision_vista(cuerpo, md())["faltantes"]}
    assert campos == {"alcance.en_cuanto", "pronunciamientos.0.sentido", "confirmacion.puntos.1"}
    assert {f["campo"] for f in decision_vista.faltantes_de(cuerpo)} == campos


@pytest.mark.parametrize(
    "campo,valor,donde",
    [
        ("alcance", "parcial", "alcance"),
        ("alcance", {"tipo": "MEDIO"}, "alcance.tipo"),
        ("alcance", {"tipo": "PARCIAL", "en_cuanto": 3}, "alcance.en_cuanto"),
        ("frente_a", "Operador Alfa S.A.", "frente_a"),
        ("frente_a", [3], "frente_a.0"),
        ("pronunciamientos", {"sentido": "NEGAR"}, "pronunciamientos"),
        ("pronunciamientos", ["NEGAR"], "pronunciamientos.0"),
        ("pronunciamientos", [{"sentido": "TUTELAR"}], "pronunciamientos.0.sentido"),
        ("pronunciamientos", [{"sentido": "NEGAR", "frente_a": 5}], "pronunciamientos.0.frente_a"),
        ("confirmacion", [], "confirmacion"),
        ("confirmacion", {"en_lo_demas": "si"}, "confirmacion.en_lo_demas"),
        ("confirmacion", {"puntos": "la temeridad"}, "confirmacion.puntos"),
    ],
)
def test_los_campos_nuevos_mal_formados_se_marcan_sin_reventar(campo, valor, donde):
    cuerpo = {**CUERPO, campo: valor}
    campos = [f["campo"] for f in decision_vista.decision_vista(cuerpo, md())["faltantes"]]
    assert donde in campos
    assert donde in [f["campo"] for f in decision_vista.faltantes_de(cuerpo)]


def test_un_cuerpo_sin_los_campos_nuevos_no_los_exige():
    anterior = {k: v for k, v in CUERPO.items() if k not in ("alcance", "frente_a", "pronunciamientos", "confirmacion")}
    assert decision_vista.faltantes_de(anterior) == []
    assert decision_vista.decision_vista(anterior, md())["encabezado"] == "REVOCA Y NIEGA"


def test_el_servidor_limpia_los_espacios_de_los_textos_nuevos():
    d = Decision.model_validate(
        {
            **CUERPO,
            "alcance": {"tipo": "PARCIAL", "numeral": "  primero ▎", "en_cuanto": "declaró\n  la cosa   juzgada"},
            "frente_a": ["  Fuente   Beta S.A. "],
            "pronunciamientos": [{"sentido": "NEGAR", "frente_a": ["Operador\tGamma S.A."]}],
            "confirmacion": {"puntos": ["la   temeridad\n"]},
        }
    )
    assert (d.alcance.numeral, d.alcance.en_cuanto) == ("primero", "declaró la cosa juzgada")
    assert d.frente_a == ["Fuente Beta S.A."] and d.pronunciamientos[0].frente_a == ["Operador Gamma S.A."]
    assert d.confirmacion.puntos == ["la temeridad"]


# --- lint: la conclusión del caso concreto ----------------------------------------------------------------------------


def caso_con(conclusion: str) -> CasoConcretoLLM:
    return CasoConcretoLLM(problema_juridico="Corresponde al Despacho determinar si procede.", parrafos=[ParrafoLLM(reparo_ids=["R1"], texto="x")], conclusion=conclusion)


def bloqueos(conclusion: str, d: Decision) -> list[str]:
    return [m for m in lint.coherencia_decision(caso_con(conclusion), d) if m.startswith("BLOQUEA: ")]


PARCIAL = {"tipo": "PARCIAL", "numeral": "primero", "en_cuanto": EN_CUANTO}


@pytest.mark.parametrize(
    "conclusion",
    [
        "En consecuencia, el Despacho considera que debe revocar parcialmente el fallo de primera instancia y negar el amparo.",
        "Procede revocar el numeral primero de la sentencia y negar el amparo frente a las entidades accionadas.",
        "Se revocará en cuanto a la cosa juzgada y se negará el amparo.",
    ],
)
def test_una_conclusion_que_anuncia_la_revocacion_parcial_pasa(conclusion):
    assert bloqueos(conclusion, dec(alcance=PARCIAL)) == []


def test_una_conclusion_que_revoca_la_sentencia_entera_no_pasa_con_un_alcance_parcial():
    conclusion = "En consecuencia, el Despacho considera que debe revocar el fallo de primera instancia y negar el amparo."
    assert bloqueos(conclusion, dec()) == []
    msgs = bloqueos(conclusion, dec(alcance=PARCIAL))
    assert len(msgs) == 1 and "no anuncia que el alcance de la decisión es parcial (REVOCAR)" in msgs[0]


def test_confirmar_en_lo_demas_no_contradice_una_revocacion_parcial():
    conclusion = "El Despacho debe revocar parcialmente el fallo, confirmar en lo demás la providencia y negar el amparo."
    assert bloqueos(conclusion, dec(alcance=PARCIAL, confirmacion={"en_lo_demas": True})) == []
    sin_alcance = "El Despacho debe revocar el fallo, confirmar la providencia impugnada y negar el amparo."
    assert any("anuncia CONFIRMAR como el resultado" in m for m in bloqueos(sin_alcance, dec()))


def test_los_sentidos_de_los_pronunciamientos_no_contradicen_y_deben_anunciarse():
    d = dec(frente_a=["Operador Alfa S.A."], pronunciamientos=[{"sentido": "IMPROCEDENTE", "frente_a": ["la EPS Épsilon"]}])
    bien = "El Despacho debe revocar el fallo, negar el amparo frente al operador y declarar improcedente la acción frente a la EPS."
    assert bloqueos(bien, d) == []
    mal = "El Despacho debe revocar el fallo y negar el amparo."
    msgs = bloqueos(mal, d)
    assert len(msgs) == 1 and "no anuncia el pronunciamiento adicional (IMPROCEDENTE)" in msgs[0]
    sin_pronunciamientos = "El Despacho debe revocar el fallo, negar el amparo y declarar improcedente la acción de tutela."
    assert any("anuncia IMPROCEDENTE" in m for m in bloqueos(sin_pronunciamientos, dec()))


def test_amparar_en_la_conclusion_sigue_contradiciendo_un_negar_sin_pronunciamiento_que_ampare():
    conclusion = "El Despacho debe revocar el fallo y amparar el derecho fundamental de petición."
    assert any("anuncia AMPARAR" in m for m in bloqueos(conclusion, dec(frente_a=["Operador Alfa S.A."])))
    d = dec(frente_a=["Operador Alfa S.A."], pronunciamientos=[{"sentido": "AMPARAR", "frente_a": ["Operador Gamma S.A."]}])
    assert bloqueos("El Despacho debe revocar el fallo, negar el amparo y amparar el derecho de petición.", d) == []


# --- el proveedor fake y el caso concreto ------------------------------------------------------------------------------


def test_el_texto_del_modelo_omite_las_extensiones_vacias_y_conserva_las_usadas():
    legado = dec()
    assert set(legado.model_dump(mode="json", exclude=legado.extensiones_vacias())) <= set(Decision.model_fields) - {
        "alcance", "frente_a", "pronunciamientos", "confirmacion"
    }
    nuevo = dec(frente_a=["Operador Alfa S.A."], pronunciamientos=[{"sentido": "IMPROCEDENTE", "frente_a": ["la EPS Épsilon"]}])
    volcado = nuevo.model_dump(mode="json", exclude=nuevo.extensiones_vacias())
    assert volcado["frente_a"] == ["Operador Alfa S.A."] and volcado["pronunciamientos"][0]["sentido"] == "IMPROCEDENTE"
    assert "alcance" not in volcado and "confirmacion" not in volcado


def _con_entidades(monkeypatch):
    base = ingesta_sintetica()
    ing = base.model_copy(
        update={
            "metadatos": base.metadatos.model_copy(
                update={
                    "accionadas": ["Fuente Beta S.A.", "Operador Alfa S.A.", "Operador Gamma S.A."],
                    "vinculadas": ["Entidad Delta"],
                }
            )
        }
    )
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ing, raising=False)


def test_decidir_de_extremo_a_extremo_con_el_proveedor_fake_escribe_el_fallo(caso, monkeypatch):  # noqa: F811
    _con_entidades(monkeypatch)
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.decidir(caso, {**CUERPO, "por_reparo": [{"reparo_id": "R1", "disposicion": "ACOGE"}]})
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    parrafos = _parrafos_fallo(caso)
    assert any(p.startswith("PRIMERO: REVOCAR PARCIALMENTE el numeral primero de la sentencia proferida el") and f"exclusivamente en cuanto {EN_CUANTO}," in p for p in parrafos)
    assert any(p.startswith("SEGUNDO: NEGAR el amparo solicitado por") and "frente a la Fuente Beta S.A. y el Operador Alfa S.A.," in p for p in parrafos)
    assert any(p.startswith("TERCERO: NEGAR el amparo solicitado por") and "frente al Operador Gamma S.A.," in p for p in parrafos)
    assert any(p.startswith("CUARTO: CONFIRMAR en lo demás la providencia impugnada, singularmente en lo relativo a la desvinculación de la Entidad Delta") for p in parrafos)
    from docx import Document

    from test_graph import FALLO_DOCX

    celdas = [c.text for t in Document(str(caso / "salidas" / FALLO_DOCX)).tables for fila in t.rows for c in fila.cells]
    assert "REVOCA PARCIALMENTE" in celdas and "REVOCA Y NIEGA" not in celdas
    guardada = json.loads((caso / "decision.json").read_text(encoding="utf-8"))
    assert guardada["alcance"] == CUERPO["alcance"] and guardada["pronunciamientos"] == CUERPO["pronunciamientos"]
