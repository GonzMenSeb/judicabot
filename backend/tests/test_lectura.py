from __future__ import annotations

import pytest

from tutela2 import lectura

OCT5 = {(2026, 10, 5)}


@pytest.mark.parametrize(
    "texto",
    [
        "Medellín, 5 de octubre de 2026.",
        "Dado en Medellín, a los cinco (5) días del mes de octubre de dos mil veintiséis (2026).",
        "A los cinco días del mes de octubre de 2026 se radicó el escrito.",
        "Medellín, 5 de octubre, 2026.",
        "Medellín, octubre 5, 2026.",
        "Medellín, octubre 5 de 2026.",
        "Recibido el 05/10/26 en la secretaría.",
        "Recibido el 5/10/2026.",
        "Fecha: 05-oct-2026.",
        "Fecha: 05/oct/2026.",
        "Fecha: 05 oct. 2026.",
        "Fecha: 2026.10.05",
        "Fecha: 2026-10-05",
        "Fecha: 2026/10/05",
        "el día 5 de octubre del año 2026",
        "el cinco (5) de octubre de dos mil veintiséis",
        "el 5 de octubre de dos mil veintiséis",
        "el cinco de octubre de 2026",
        "el cinco de octubre de dos mil veintiséis",
        "Fecha de notificación: 5 de Octubre/2026",
        "EL 5 DE OCTUBRE DE 2026",
        "el 5º de octubre de 2.026",
        "el 5 de octubre de dos mil veintiséls (2026)",
    ],
)
def test_fechas_lee_la_misma_fecha_escrita_de_cualquier_forma(texto):
    assert lectura.fechas(texto) == OCT5


@pytest.mark.parametrize(
    "texto,esperada",
    [
        ("el treinta de octubre de 2026", (2026, 10, 30)),
        ("el treinta (30) de octubre de 2026", (2026, 10, 30)),
        ("el treinta y uno de diciembre de 2026", (2026, 12, 31)),
        ("el veintiuno de septiembre del 2026", (2026, 9, 21)),
        ("el primero de noviembre de 2026", (2026, 11, 1)),
        ("el 1º de noviembre de 2026", (2026, 11, 1)),
        ("el veintidós de marzo de dos mil diecinueve", (2019, 3, 22)),
        ("el 15/03/95", (1995, 3, 15)),
        ("el 15/03/26", (2026, 3, 15)),
        ("el 31 de septiembre de 2026", (2026, 9, 31)),
    ],
)
def test_fechas_lee_el_dia_en_letras_y_el_anio_en_cifras_o_en_letras(texto, esperada):
    assert lectura.fechas(texto) == {esperada}


@pytest.mark.parametrize(
    "texto",
    [
        "La Ley 100 de 1993 y el artículo 86 de la Constitución.",
        "Entre el 15 de junio y el 12 de septiembre las incapacidades no se pagaron.",
        "En octubre de 2026 la entidad respondió.",
        "El 5 de octubre la entidad respondió.",
        "Los 15 días de marzo de 2026 fueron hábiles.",
        "Teléfono 23-25-55 de la oficina.",
        "Decreto 780 de 2016, artículo 2.5.3.2.1.",
        "Radicado 05001-31-09-003-2023-00123-00.",
        "Código 2026.13.45 del formulario.",
        "El presupuesto fue de 1.800.000 pesos.",
    ],
)
def test_fechas_no_inventa_fechas_donde_no_las_hay(texto):
    assert lectura.fechas(texto) == set()


def test_fechas_separa_cada_fecha_de_la_siguiente():
    texto = "Se notificó el 3 de octubre de 2026 y se impugnó el 5 de noviembre de 2026; la audiencia fue el 12/12/26."
    assert lectura.fechas(texto) == {(2026, 10, 3), (2026, 11, 5), (2026, 12, 12)}


def test_fechas_devuelve_las_imposibles_para_que_el_llamador_las_reporte():
    assert lectura.fechas("el 31/09/2026 y el 30 de febrero de 2026") == {(2026, 9, 31), (2026, 2, 30)}


@pytest.mark.parametrize(
    "texto,esperado",
    [
        ("dos mil veintiséis", 2026),
        ("mil novecientos noventa y uno", 1991),
        ("cuarenta y siete millones", 47_000_000),
        ("dos millones trescientos mil", 2_300_000),
        ("un millón", 1_000_000),
        ("mil", 1000),
        ("millones", None),
        ("casa grande", None),
        ("", None),
    ],
)
def test_entero_en_letras(texto, esperado):
    assert lectura.entero_en_letras(texto) == esperado


@pytest.mark.parametrize(
    "texto,esperado",
    [
        ("$1'800.000 y 1’020.304.050", "$1.800.000 y 1.020.304.050"),
        ("5'123", "5.123"),
        ("el 'tema' 800 y l'800", "el 'tema' 800 y l'800"),
        ("1'80", "1'80"),
        ("1'8000", "1'8000"),
    ],
)
def test_normalizar_miles_solo_toca_el_apostrofo_entre_cifras_de_miles(texto, esperado):
    assert lectura.normalizar_miles(texto) == esperado


def test_numeros_largos_unifica_el_formato_y_distingue_montos_de_identificadores():
    texto = "Su ingreso es de $1'800.000, cédula 1.020.304.050, NIT 890900123-4, 2.000.000 pesos y diez mil, 75.000 y 123456."
    assert lectura.numeros_largos(texto) == {
        "1800000": True,
        "1020304050": False,
        "890900123": False,
        "2000000": True,
        "123456": False,
    }


def test_numeros_largos_lee_los_montos_en_letras_y_un_numero_no_es_monto_por_estar_cerca_de_otro():
    assert lectura.numeros_largos("Debe cuarenta y siete millones de pesos.") == {"47000000": True}
    assert lectura.numeros_largos("Cédula 1020304050 y $ 1.500.000.") == {"1020304050": False, "1500000": True}
    assert lectura.numeros_largos("Pagó 1020304050 pesos.") == {"1020304050": True}


def test_normas_del_caso_son_los_actos_y_las_normas_que_el_texto_fecha_por_completo():
    texto = "El Decreto 2591 del 19 de noviembre de 1991 y la Resolución 000229 de 2020 rigen desde el 5 de octubre de 2026."
    assert lectura.normas_del_caso(texto) == {("decreto", "2591"), ("resolucion", "229")}
    assert lectura.normas_del_caso("El Decreto 2591 de 1991, la Ley 100 de 1993 y el Decreto 2591.") == frozenset()
    assert lectura.normas_del_caso("La Resolución 2481 de 2020 y la Circular Externa 003.") == {("resolucion", "2481"), ("circular", "3")}


@pytest.mark.parametrize(
    "fuente",
    [
        "Resolución 0452 del 5 de octubre de 2026",
        "Resolución 0452 del 05/10/2026",
        "Resolución No. 0452 de 05-10-2026",
        "Resolución 0452 de 05.10.2026",
        "Resolución 0452 de octubre 5 de 2026",
        "Resolución 0452 de 5 de Octubre/2026",
        "Decreto 0452 del 05/10/2026",
        "Ley 0452 del 5 de octubre de 2026",
    ],
)
def test_normas_del_caso_y_sin_normas_leen_la_fecha_de_la_norma_en_cualquier_formato(fuente):
    claves = lectura.normas_del_caso(fuente)
    assert len(claves) == 1 and next(iter(claves))[1] == "452"
    assert lectura.fechas(lectura.sin_normas(fuente)) == set()
    assert lectura.fechas(lectura.sin_normas(fuente, claves)) == OCT5


def test_sin_normas_recorta_el_numero_y_la_fecha_de_la_norma_y_deja_la_del_caso():
    texto = "El Decreto 2591 del 19 de noviembre de 1991 y la Resolución 000229 de 2020 rigen desde el 5 de octubre de 2026."
    recortado = lectura.sin_normas(texto)
    assert "1991" not in recortado and "000229" not in recortado
    assert lectura.fechas(recortado) == OCT5


def test_sin_normas_conserva_las_que_los_documentos_tambien_citan():
    texto = "La Resolución 0452 del 6 de octubre de 2026 y la Ley 1437 del 18 de enero de 2011."
    recortado = lectura.sin_normas(texto, {("resolucion", "452")})
    assert lectura.fechas(recortado) == {(2026, 10, 6)}
    assert "1437" not in recortado


def test_sin_normas_no_toca_lo_que_no_es_una_norma_citada_con_su_anio():
    texto = "Resolución 000229 del Ministerio, cédula 000229, el 5 de octubre de 2026."
    assert lectura.sin_normas(texto) == texto


@pytest.mark.parametrize(
    "nombre,texto",
    [
        ("Ministerio de Salud y Protección Social", "al ministerio de salud y proteccion social le corresponde"),
        ("Ministerio de Salud y Protección Social", "el ministerio de salud proteccion social"),
        ("Juan C. Pérez", "el señor juan c perez"),
        ("Juan C. Pérez", "el señor juan perez"),
        ("COMUNICACION MOVIL S.A. E.S.P ANDA", "comunicacion movil anda respondio"),
        ("Nueva EPS S.A.", "la nueva eps no entrego"),
    ],
)
def test_patron_de_nombre_tolera_la_conjuncion_y_las_iniciales_en_el_texto(nombre, texto):
    assert lectura.patron_de_nombre(nombre).search(f" {texto} ")


@pytest.mark.parametrize(
    "nombre,texto",
    [
        ("Salud Total", "la salud y total no es un nombre"),
        ("Clínica del Norte", "la clinica del nortecito"),
        ("Clínica del Norte", "la clinica norte"),
        ("Ministerio de Salud y Protección Social", "el ministerio de hacienda y credito publico"),
    ],
)
def test_patron_de_nombre_no_une_palabras_que_el_nombre_no_une(nombre, texto):
    assert not lectura.patron_de_nombre(nombre).search(f" {texto} ")


@pytest.mark.parametrize("nombre", ["", "Colpensiones", "Juan", "J. Pérez", "Y SAS", "Nueva S.A."])
def test_patron_de_nombre_exige_dos_palabras_comparables(nombre):
    assert lectura.patron_de_nombre(nombre) is None


@pytest.mark.parametrize(
    "nombre",
    [
        "Superintendencia Nacional de Salud",
        "Fiscalía General de la Nación",
        "Defensoría del Pueblo",
        "Procuraduría General de la Nación",
        "Registraduría Nacional del Estado Civil",
        "Corte Suprema de Justicia",
        "Ministerio de Salud y Protección Social",
        "Instituto Nacional Penitenciario y Carcelario",
    ],
)
def test_instituciones_nacionales(nombre):
    assert lectura.es_institucion_nacional(nombre)


@pytest.mark.parametrize(
    "nombre",
    [
        "Nueva EPS S.A.",
        "Secretaría de Salud",
        "Secretaría Seccional de Salud de Antioquia",
        "Hospital Mental de Antioquia",
        "Marta Inés Quintero Bedoya",
        "Ministerio Público de Ejemplo S.A.S. Ltda.".replace("Ministerio", "Mi Ministerio"),
        "Superintendente Juan Pérez",
    ],
)
def test_no_son_instituciones_nacionales_las_territoriales_las_privadas_ni_las_personas(nombre):
    assert not lectura.es_institucion_nacional(nombre)


def test_siglas_sin_anio_ignora_los_codigos_mas_largos_y_las_sentencias_completas():
    texto = "Radicado T-2026-00123, C-349, SU-1234, T-1234567, T-200 de 2022, C-321/22, la T-300. Código XT-400 y A-C-500."
    assert lectura.siglas_sin_anio(texto) == {("C", 349), ("SU", 1234), ("T", 300)}


def test_siglas_de_codigo_excluye_las_que_el_documento_presenta_como_sentencia():
    texto = "Diagnóstico C-349. Formulario SU-1234. Según la sentencia T-760 y la Corte Constitucional, sentencias C-123 y T-300."
    assert lectura.siglas_de_codigo(texto) == {("C", 349), ("SU", 1234)}


def test_siglas_presentadas_como_sentencia_son_las_que_el_texto_introduce_como_tal():
    texto = "Diagnóstico C-349. Formulario SU-1234. Según la sentencia T-760, la C-123 y la corte constitucional en la T-300."
    assert lectura.siglas_presentadas_como_sentencia(texto) == {("T", 760), ("C", 123), ("T", 300)}
    assert lectura.siglas_presentadas_como_sentencia("Según la C-349 la regla es clara.") == {("C", 349)}
    assert lectura.siglas_presentadas_como_sentencia("El diagnóstico registrado es C-349 y el formulario SU-1234.") == set()
