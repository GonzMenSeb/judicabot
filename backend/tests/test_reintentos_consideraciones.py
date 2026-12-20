"""Reintentos pagados de las consideraciones (regresión de producción, 20 de diciembre de 2026).

Cada repetición del nodo de consideraciones es una llamada pagada al modelo. Aquí el modelo es un cliente fake con las citas
escritas a mano (sentencias, fragmentos y partes inventados) y la relatoría de la Corte es falsa: responde 200, 403 en
algunas páginas o 403 en todas. Se comprueba cuántas llamadas se hacen, cómo quedan las citas y qué queda dicho al juez.

Regla de producto: se repite la llamada solo si el modelo puede cambiar algo que arregle el problema (un fragmento que no
está en la sentencia, pocas citas propuestas); no se repite por citas que el servidor no pudo verificar (403, red), ni
cuando el intento anterior dejó exactamente los mismos errores bloqueantes.
"""

from __future__ import annotations

import logging
import re
import urllib.error
import urllib.request

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from test_citas import _Resp, _csv_bytes, _pagina
from test_graph import ingesta_sintetica
from tutela2 import citas, graph, lint, server
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient, leer_secciones
from tutela2.models import CitaPropuesta, CitaVerificada

IDENTS = ("T-200/22", "SU-082/95", "T-892/11", "SU-712/13", "T-157/14")
RATIO = {
    ident: (
        f"La regla {i} de la sentencia {ident} establece que la autoridad accionada debe resolver de fondo la solicitud "
        "del peticionario dentro del término legal, y que la respuesta debe ser clara, precisa y congruente con lo "
        f"pedido, sin que baste una comunicación evasiva o meramente formal número {i}."
    )
    for i, ident in enumerate(IDENTS, 1)
}
CIERRE = re.compile(r"consideraciones: \d+ intentos?; citas: ")
INVENTADA = (
    "Este pasaje jamás fue escrito por la Corte pero suena razonable porque habla de la autoridad que debe cumplir "
    "con sus deberes constitucionales frente a los ciudadanos que acuden a ella con confianza legítima y buena fe."
)


def _partes(ident: str) -> tuple[str, int, int]:
    tipo, resto = ident.split("-")
    numero, anio = resto.split("/")
    return tipo, int(numero), int(anio) + (1900 if int(anio) > 50 else 2000)


URL_A_IDENT = {citas.url_relatoria(*_partes(i)): i for i in IDENTS}


def literal(ident: str) -> tuple[str, str]:
    return ident, RATIO[ident]


def inventada(ident: str) -> tuple[str, str]:
    return ident, INVENTADA


class RelatoriaFalsa:
    def __init__(self, bloqueadas):
        self.bloqueadas, self.pedidas = bloqueadas, []

    def __call__(self, req, timeout=None):
        self.pedidas.append(req.full_url)
        ident = URL_A_IDENT[req.full_url]
        if self.bloqueadas == "todas" or ident in self.bloqueadas:
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        tipo, numero, anio = _partes(ident)
        return _Resp(_pagina(f"{tipo}-{numero:03d}-{anio % 100:02d}", f"<p class=MsoNormal>{RATIO[ident]}</p>"))


class ModeloConGuion:
    """FakeClient con las citas de consideraciones escritas a mano, por intento; el último guion se repite."""

    def __init__(self, *guiones: list[tuple[str, str]]):
        self.base, self.guiones, self.n = FakeClient(), list(guiones), 0

    @property
    def llamadas(self):
        return self.base.llamadas

    def pedidas(self) -> list[dict[str, str]]:
        return [leer_secciones(u) for n, u in self.llamadas if n == "consideraciones"]

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "consideraciones":
            guion = self.guiones[min(self.n, len(self.guiones) - 1)]
            self.n += 1
            reparos = salida.bloques[0].reparo_ids
            salida.citas = [
                CitaPropuesta(id=f"c{k}", sentencia=ident, texto_citado=texto, reparo_ids=reparos)
                for k, (ident, texto) in enumerate(guion, 1)
            ]
            marcadores = " ".join(
                f"En la [[CITA:c{k}]], la Corte Constitucional precisó el criterio aplicable." for k in range(1, len(guion) + 1)
            )
            salida.bloques[0].texto = (
                "La carencia actual de objeto por hecho superado se configura cuando desaparece la afectación que dio origen "
                "a la acción de tutela y la pretensión queda satisfecha. No obstante, si la afectación persiste, la regla no opera. "
                + marcadores
            )
            salida.bloques[1].texto = (
                "La Corte Constitucional ha entendido que, a falta de regulación legal expresa, corresponde al juez fijar un término "
                "razonable para la conservación de los datos negativos; salvo que exista una norma que lo disponga, caso en el cual se aplica."
            )
        return salida, meta


@pytest.fixture
def cfg(tmp_path) -> Config:
    c = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=True, cache_dir=str(tmp_path / "cache"))
    c.cache_path().mkdir(parents=True, exist_ok=True)
    (c.cache_path() / "cc_sentencias.csv").write_bytes(_csv_bytes())
    return c


def correr(cfg, tmp_path, monkeypatch, modelo: ModeloConGuion, bloqueadas=frozenset()):
    relatoria = RelatoriaFalsa(bloqueadas)
    monkeypatch.setattr(urllib.request, "urlopen", relatoria)
    g = graph.construir(cfg, modelo, InMemorySaver())
    h = {"configurable": {"thread_id": "caso-1"}}
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica()), h, durability="sync")
    return g.get_state(h).values, relatoria


def resumen(v: dict, modelo: ModeloConGuion) -> dict:
    estados = [c["estado"] for c in v["citas"]]
    alertas = v["alertas"]["consideraciones"]
    return {
        "llamadas": len(modelo.pedidas()),
        "ok": estados.count("ok"),
        "rechazadas": estados.count("rechazada"),
        "para_revisar": estados.count("alerta"),
        "bloqueo_del_minimo": any(m.startswith("BLOQUEA:") and "se exig" in m for m in alertas),
        "alerta_del_minimo": any(m.startswith("ALERTA:") and "el mínimo no se cumple" in m for m in alertas),
    }


P1 = [literal("T-200/22")]
P2 = [literal("T-200/22"), literal("SU-082/95")]
P3 = [literal("T-200/22"), inventada("SU-082/95")]
P4 = [literal("T-200/22"), literal("SU-082/95"), literal("T-892/11")]
P5 = [literal("T-200/22"), inventada("SU-082/95"), literal("T-892/11"), inventada("SU-712/13")]
P6 = [inventada("T-200/22"), inventada("SU-082/95")]

SIN_BLOQUEOS = {"bloqueo_del_minimo": False, "alerta_del_minimo": False}
SOLO_ALERTA = {"bloqueo_del_minimo": False, "alerta_del_minimo": True}
BLOQUEA_EL_MINIMO = {"bloqueo_del_minimo": True, "alerta_del_minimo": False}


def fila(llamadas, ok, rechazadas, para_revisar, cierre):
    return {"llamadas": llamadas, "ok": ok, "rechazadas": rechazadas, "para_revisar": para_revisar, **cierre}


# (relatoría, guiones del modelo por intento) -> lo esperado. Cuando el modelo «repite» el mismo guion en cada intento, la segunda
# llamada deja los mismos errores que la primera y no se paga una tercera.
RELATORIA_200 = frozenset()
SOLO_T892 = frozenset({"T-892/11"})
SOLO_SU082 = frozenset({"SU-082/95"})
TODAS = "todas"

MATRIZ = {
    "200 | una cita literal | repite": (RELATORIA_200, [P1], fila(2, 1, 0, 0, BLOQUEA_EL_MINIMO)),
    "200 | dos literales": (RELATORIA_200, [P2], fila(1, 2, 0, 0, SIN_BLOQUEOS)),
    "200 | literal e inventada | repite": (RELATORIA_200, [P3], fila(2, 1, 1, 0, BLOQUEA_EL_MINIMO)),
    "200 | tres literales": (RELATORIA_200, [P4], fila(1, 3, 0, 0, SIN_BLOQUEOS)),
    "200 | cuatro, dos inventadas | el mínimo ya se cumple: no repite (#281)": (RELATORIA_200, [P5], fila(1, 2, 2, 0, SIN_BLOQUEOS)),
    "200 | dos inventadas | repite": (RELATORIA_200, [P6], fila(2, 0, 2, 0, BLOQUEA_EL_MINIMO)),
    "200 | una literal, luego dos": (RELATORIA_200, [P1, P2], fila(2, 2, 0, 0, SIN_BLOQUEOS)),
    "200 | literal e inventada, luego dos literales": (RELATORIA_200, [P3, [literal("T-200/22"), literal("T-892/11")]], fila(2, 2, 0, 0, SIN_BLOQUEOS)),
    "200 | dos inventadas, luego dos literales": (RELATORIA_200, [P6, P2], fila(2, 2, 0, 0, SIN_BLOQUEOS)),
    "403 en una | una literal | repite": (SOLO_T892, [P1], fila(2, 1, 0, 0, BLOQUEA_EL_MINIMO)),
    "403 en una | dos literales": (SOLO_T892, [P2], fila(1, 2, 0, 0, SIN_BLOQUEOS)),
    "403 en una | tres literales, una sin acceso": (SOLO_T892, [P4], fila(1, 2, 0, 1, SIN_BLOQUEOS)),
    "403 en una | cuatro, dos inventadas | repite": (SOLO_T892, [P5], fila(2, 1, 2, 1, SOLO_ALERTA)),
    "403 en una | dos inventadas | repite": (SOLO_T892, [P6], fila(2, 0, 2, 0, BLOQUEA_EL_MINIMO)),
    "403 en una | literal e inventada, luego con la 403": (SOLO_T892, [P3, [literal("T-200/22"), literal("T-892/11")]], fila(2, 1, 0, 1, SOLO_ALERTA)),
    "403 en la otra | dos literales: la 403 más la verificada bastan": (SOLO_SU082, [P2], fila(1, 1, 0, 1, SOLO_ALERTA)),
    "403 en la otra | literal e inventada que cae en la 403": (SOLO_SU082, [P3], fila(1, 1, 0, 1, SOLO_ALERTA)),
    "403 en la otra | una literal | repite": (SOLO_SU082, [P1], fila(2, 1, 0, 0, BLOQUEA_EL_MINIMO)),
    "403 en la otra | dos inventadas | repite": (SOLO_SU082, [P6], fila(2, 0, 1, 1, BLOQUEA_EL_MINIMO)),
    "403 en todas | una literal | repite": (TODAS, [P1], fila(2, 0, 0, 1, BLOQUEA_EL_MINIMO)),
    "403 en todas | una literal, luego dos": (TODAS, [P1, P2], fila(2, 0, 0, 2, SOLO_ALERTA)),
    "403 en todas | dos literales": (TODAS, [P2], fila(1, 0, 0, 2, SOLO_ALERTA)),
    "403 en todas | literal e inventada": (TODAS, [P3], fila(1, 0, 0, 2, SOLO_ALERTA)),
    "403 en todas | tres literales": (TODAS, [P4], fila(1, 0, 0, 3, SOLO_ALERTA)),
    "403 en todas | cuatro, dos inventadas": (TODAS, [P5], fila(1, 0, 0, 4, SOLO_ALERTA)),
    "403 en todas | dos inventadas": (TODAS, [P6], fila(1, 0, 0, 2, SOLO_ALERTA)),
}


@pytest.mark.parametrize("nombre", MATRIZ)
def test_matriz_de_relatoria_y_propuestas_cuantas_llamadas_se_pagan(cfg, tmp_path, monkeypatch, nombre):
    bloqueadas, guiones, esperado = MATRIZ[nombre]
    modelo = ModeloConGuion(*guiones)
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo, bloqueadas)
    assert resumen(v, modelo) == esperado
    assert v["intentos"]["consideraciones"] == esperado["llamadas"]


def test_la_relatoria_403_en_todas_no_cobra_ninguna_llamada_de_mas_si_se_propusieron_dos_citas(cfg, tmp_path, monkeypatch, caplog):
    modelo = ModeloConGuion(P2)
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v, relatoria = correr(cfg, tmp_path, monkeypatch, modelo, TODAS)
    assert len(modelo.pedidas()) == 1 and v["errores"] == []
    assert len(relatoria.pedidas) == 2
    (alerta,) = [m for m in v["alertas"]["consideraciones"] if "el mínimo no se cumple" in m]
    assert alerta.startswith("ALERTA: ") and "tienen 0 citas verificadas" in alerta and alerta.endswith("antes de firmar (2 por revisar).")
    assert "no repite la redacción" in alerta
    assert not any("se repite la llamada" in r.getMessage() for r in caplog.records)


def test_si_el_modelo_repite_los_mismos_errores_no_se_paga_una_tercera_llamada(cfg, tmp_path, monkeypatch, caplog):
    modelo = ModeloConGuion(P6)
    with caplog.at_level(logging.INFO, logger="tutela2"):
        v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    assert len(modelo.pedidas()) == 2 and v["intentos"]["consideraciones"] == 2
    alertas = v["alertas"]["consideraciones"]
    assert any(m.startswith("BLOQUEA:") and "se exigen al menos 2" in m for m in alertas)
    assert any(m.startswith("ALERTA: ") and "mismos errores bloqueantes que el anterior" in m for m in alertas)
    assert not any("Se agotaron" in m for m in alertas)
    assert graph.reglas_sin_cumplir(v["alertas"])["consideraciones"]
    assert v["sin_reintento"] == {"consideraciones": "mismos errores que el intento anterior"}
    assert any("no se repite la llamada: son los mismos del intento anterior" in r.getMessage() for r in caplog.records)


def test_si_cada_intento_gana_algo_se_repite_hasta_agotar_los_intentos(cfg, tmp_path, monkeypatch):
    """Cambiar de sentencia sin ganar citas verificadas ya no justifica otra llamada (#281); ganar una sí."""
    intento1 = [inventada("T-200/22"), inventada("SU-082/95")]
    intento2 = [literal("T-200/22"), inventada("T-892/11")]
    intento3 = [inventada("T-157/14"), inventada("T-200/22")]
    modelo = ModeloConGuion(intento1, intento2, intento3)
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    assert len(modelo.pedidas()) == 3 == cfg.max_intentos
    alertas = v["alertas"]["consideraciones"]
    assert any("Se agotaron los 3 intentos" in m for m in alertas)
    assert not any("mismos errores bloqueantes" in m for m in alertas)
    assert v["sin_reintento"] == {}


def test_un_intento_igual_al_de_dos_atras_pero_distinto_del_anterior_sigue_intentando(cfg, tmp_path, monkeypatch):
    modelo = ModeloConGuion(
        [inventada("T-200/22"), inventada("SU-082/95")],
        [literal("T-200/22"), inventada("SU-082/95")],
        [inventada("T-200/22"), inventada("SU-082/95")],
    )
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    assert len(modelo.pedidas()) == 3


def test_el_reintento_por_pocas_citas_le_dice_al_modelo_cuantas_agregar(cfg, tmp_path, monkeypatch):
    modelo = ModeloConGuion(P1, P2)
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    primera, segunda = modelo.pedidas()
    assert "ERRORES" not in primera
    assert "Se propuso solo 1: agregue 1 cita más, de sentencias distintas" in segunda["ERRORES"]
    assert "se exigen al menos 2 (propuestas: 1;" in segunda["ERRORES"]
    assert v["errores"] == [] and v["intentos"]["consideraciones"] == 2


def test_el_reintento_por_una_cita_rechazada_no_pide_agregar_si_ya_hay_suficientes_propuestas(cfg, tmp_path, monkeypatch):
    modelo = ModeloConGuion(P3, [literal("T-200/22"), literal("T-892/11")])
    v, _ = correr(cfg, tmp_path, monkeypatch, modelo)
    segunda = modelo.pedidas()[1]
    assert "agregue" not in segunda["ERRORES"] and "fue rechazada" in segunda["ERRORES"]
    assert "cambia la cita, nunca la tesis" in segunda["ERRORES"]
    assert v["errores"] == []


@pytest.mark.parametrize(
    "bloqueadas,guiones,esperado",
    [
        (RELATORIA_200, [P2], r"consideraciones: 1 intento; citas: 2 verificadas, 0 rechazadas, 0 para revisar; cierre: sin errores bloqueantes$"),
        (
            TODAS,
            [P2],
            r"consideraciones: 1 intento; citas: 0 verificadas, 0 rechazadas, 2 para revisar \(2 sin acceso a la relatoría\); "
            r"cierre: sin errores bloqueantes; el mínimo de citas verificadas queda sin cumplir solo por falta de acceso "
            r"a la relatoría \(alerta, sin repetir la llamada\)$",
        ),
        (
            RELATORIA_200,
            [P6],
            r"consideraciones: 2 intentos; citas: 0 verificadas, 2 rechazadas, 0 para revisar; cierre: 3 errores bloqueantes "
            r"iguales a los del intento anterior \(no se repitió la llamada\)$",
        ),
        (
            RELATORIA_200,
            [P6, [literal("T-200/22"), inventada("SU-082/95")], [inventada("T-892/11"), inventada("SU-712/13")]],
            r"consideraciones: 3 intentos; citas: 0 verificadas, 2 rechazadas, 0 para revisar; cierre: se agotaron los 3 intentos con 3 errores bloqueantes$",
        ),
        (RELATORIA_200, [P1, P2], r"consideraciones: 2 intentos; citas: 2 verificadas, 0 rechazadas, 0 para revisar; cierre: sin errores bloqueantes$"),
    ],
    ids=["un_intento_sin_errores", "solo_por_acceso", "mismos_errores", "intentos_agotados", "reintento_que_arregla"],
)
def test_una_sola_linea_de_cierre_por_corrida_con_intentos_citas_y_motivo(cfg, tmp_path, monkeypatch, caplog, bloqueadas, guiones, esperado):
    with caplog.at_level(logging.INFO, logger="tutela2"):
        correr(cfg, tmp_path, monkeypatch, ModeloConGuion(*guiones), bloqueadas)
    lineas = [r.getMessage() for r in caplog.records if CIERRE.match(r.getMessage())]
    assert len(lineas) == 1
    assert re.fullmatch(esperado, lineas[0]), lineas[0]
    assert not any(ident in lineas[0] for ident in IDENTS)


def test_la_linea_de_cierre_es_de_nivel_aviso_solo_si_quedan_errores_bloqueantes(cfg, tmp_path, monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger="tutela2"):
        correr(cfg, tmp_path, monkeypatch, ModeloConGuion(P6))
        correr(cfg, tmp_path, monkeypatch, ModeloConGuion(P2))
    niveles = [r.levelno for r in caplog.records if CIERRE.match(r.getMessage())]
    assert niveles == [logging.WARNING, logging.INFO]


def test_cada_llamada_al_modelo_se_cuenta_por_nodo_en_la_corrida(cfg, tmp_path, monkeypatch):
    token = graph.abrir_conteo_de_llamadas()
    try:
        correr(cfg, tmp_path, monkeypatch, ModeloConGuion(P6))
        durante = graph.llamadas_de_la_corrida()
    finally:
        cerrado = graph.cerrar_conteo_de_llamadas(token)
    assert cerrado == durante and durante["consideraciones"] == 2
    assert durante["apertura"] == 1 and sum(durante.values()) >= 3
    assert graph.llamadas_de_la_corrida() == {}


def test_el_resumen_de_la_corrida_dice_cuantas_llamadas_al_modelo_hizo(caplog):
    job = {"id": "j1", "caso": "caso-1", "cmd": "nuevo", "estado": "corriendo", "log": [], "resultado": None, "error": None}

    def corrida() -> dict:
        for nodo in ("apertura", "consideraciones", "consideraciones"):
            graph._contar_llamada(nodo)
        return {"ok": True}

    with caplog.at_level(logging.INFO, logger="tutela2"):
        server._ejecutar(job, corrida)
    assert job["estado"] == "terminado"
    assert any("Llamadas al modelo en nuevo: 3 (apertura 1, consideraciones 2)" in linea for linea in job["log"])
    assert job["log"][-1].endswith("Fin de nuevo: terminado")


def test_una_corrida_sin_llamadas_al_modelo_no_agrega_la_linea(caplog):
    job = {"id": "j2", "caso": "caso-1", "cmd": "estado", "estado": "corriendo", "log": [], "resultado": None, "error": None}
    server._ejecutar(job, lambda: {"ok": True})
    assert not any("Llamadas al modelo" in linea for linea in job["log"])


def test_el_conteo_de_llamadas_se_cierra_aunque_la_corrida_falle():
    job = {"id": "j3", "caso": "caso-1", "cmd": "nuevo", "estado": "corriendo", "log": [], "resultado": None, "error": None}

    def corrida() -> dict:
        graph._contar_llamada("apertura")
        raise RuntimeError("falla simulada")

    server._ejecutar(job, corrida)
    assert job["estado"] == "error"
    assert any("Llamadas al modelo en nuevo: 1 (apertura 1)" in linea for linea in job["log"])
    assert graph.llamadas_de_la_corrida() == {}


def test_un_estado_guardado_antes_de_este_cambio_sin_la_marca_se_reintenta_como_siempre():
    cfg = Config()
    estado = {"errores": ["BLOQUEA: algo"], "intentos": {"consideraciones": 1}}
    assert graph._hay_reintento(estado, cfg, "consideraciones")
    assert not graph._hay_reintento({**estado, "intentos": {"consideraciones": cfg.max_intentos}}, cfg, "consideraciones")
    assert not graph._hay_reintento({**estado, "sin_reintento": {"consideraciones": "iguales"}}, cfg, "consideraciones")
    assert not graph._hay_reintento({**estado, "errores": []}, cfg, "consideraciones")


# --- tabla de decisión del mínimo de citas verificadas ---


def _cita(id_: str, estado: str, relatoria: str | None = None) -> CitaVerificada:
    return CitaVerificada(
        id=id_, sentencia_original="T-200 de 2022", sentencia_norm="T-200/22", tipo="T", numero=200, anio=2022,
        texto_citado=f"fragmento literal propio de la cita {id_}", estado=estado, relatoria=relatoria,
    )


def _citas(*estados: str) -> list[CitaVerificada]:
    return [
        _cita(f"c{i}", e.split(":")[0], e.split(":")[1] if ":" in e else None) for i, e in enumerate(estados, 1)
    ]


ACCESO = "alerta:inaccesible"
NO_PUBLICADA = "alerta:no_publicada"

TABLA_DEL_MINIMO = [
    # (citas, resultado, ¿vale la pena repetir la llamada?, texto que debe traer)
    ((), "BLOQUEA", True, "No se propuso ninguna cita: agregue 2 citas más"),
    (("ok",), "BLOQUEA", True, "Se propuso solo 1: agregue 1 cita más"),
    ((ACCESO,), "BLOQUEA", True, "Se propuso solo 1: agregue 1 cita más"),
    (("rechazada",), "BLOQUEA", True, "Se propuso solo 1: agregue 1 cita más"),
    (("ok", "ok"), None, False, ""),
    ((ACCESO, ACCESO), "ALERTA", False, "tienen 0 citas verificadas y se exigen al menos 2: el mínimo no se cumple. Las citas c1"),
    (("ok", ACCESO), "ALERTA", False, "tienen 1 cita verificada y se exigen al menos 2: el mínimo no se cumple. La cita c2"),
    (("ok", ACCESO, "rechazada"), "ALERTA", False, "no repite la redacción"),
    (("ok", "rechazada"), "BLOQUEA", True, "rechazadas: 1"),
    ((ACCESO, "rechazada"), "BLOQUEA", True, "rechazadas: 1; para revisar: 1"),
    (("rechazada", "rechazada"), "BLOQUEA", True, "rechazadas: 2"),
    (("alerta", "alerta"), "BLOQUEA", True, "para revisar: 2"),
    ((NO_PUBLICADA, NO_PUBLICADA), "BLOQUEA", True, "para revisar: 2"),
    (("ok", "alerta"), "BLOQUEA", True, "para revisar: 1"),
    ((ACCESO, ACCESO, ACCESO, ACCESO), "ALERTA", False, "antes de firmar (4 por revisar)."),
]


@pytest.mark.parametrize("estados,resultado,repetir,texto", TABLA_DEL_MINIMO)
def test_tabla_de_decision_del_minimo_de_citas_verificadas(estados, resultado, repetir, texto):
    msgs = lint.minimo_citas_ok(_citas(*estados), 2, 25)
    if resultado is None:
        assert msgs == []
        return
    (msg,) = msgs
    assert msg.startswith(f"{resultado}: ")
    assert (resultado == "BLOQUEA") is repetir
    assert texto in msg
    if resultado == "ALERTA":
        assert "BLOQUEA" not in msg


def test_el_aviso_por_falta_de_acceso_dice_cuantas_estan_verificadas_y_cuantas_quedan_por_revisar():
    (msg,) = lint.minimo_citas_ok(_citas("ok", ACCESO, ACCESO), 3, 25)
    assert msg.startswith("ALERTA: ") and "tienen 1 cita verificada y se exigen al menos 3" in msg and msg.endswith("antes de firmar (2 por revisar).")
    assert "c2 (T-200 de 2022), c3 (T-200 de 2022) no se pudieron verificar" in msg


# --- el primer intento: el prompt y los límites piden al menos el mínimo aunque haya un solo reparo ---


def test_los_limites_piden_al_menos_el_minimo_de_citas_aunque_haya_menos_reparos(cfg, tmp_path, monkeypatch):
    modelo = ModeloConGuion(P2)
    correr(cfg, tmp_path, monkeypatch, modelo, RELATORIA_200)
    limites = modelo.pedidas()[0]["LIMITES"]
    assert "Mínimo de citas verificadas: 2" in limites
    assert "Citas que debes proponer: al menos 2 sentencias distintas en total, aunque haya menos reparos que ese número (3)" in limites


def test_sin_verificar_relatoria_los_limites_no_piden_un_minimo_de_citas(cfg, tmp_path, monkeypatch):
    modelo = ModeloConGuion(P2)
    correr(cfg.model_copy(update={"verificar_relatoria": False}), tmp_path, monkeypatch, modelo, RELATORIA_200)
    assert "Citas que debes proponer" not in modelo.pedidas()[0]["LIMITES"]


def test_el_prompt_de_consideraciones_concilia_una_cita_por_reparo_con_el_minimo_de_citas_verificadas():
    from tutela2 import prompts

    prompt = prompts.prompt_default("consideraciones")
    assert "Una cita por reparo es el piso por reparo, no el total" in prompt
    assert "propón al menos ese número de sentencias distintas en total aunque haya un solo reparo" in prompt
    assert "Nunca inventes una cita para cumplir la cobertura ni el mínimo" in prompt
    assert "una T reiterada que sabes que existe y trata la regla vale más que una SU o una C de la que dudas" in prompt
    assert "no la propongas: enuncia la regla" not in prompt
    assert "cuando el mensaje dice cuántas se propusieron, agrega sentencias distintas hasta llegar al mínimo" in prompt
