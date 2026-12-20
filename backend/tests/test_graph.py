from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import types

import anthropic
import pytest

try:
    import httpx2 as httpx
except ImportError:
    import httpx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from corte_sintetica import csv_bytes
from test_apoderados import ABOGADA, CC_ABOGADA, CC_ABOGADA_PLANA, CONTESTACION as CONTESTACION_CON_ABOGADA, EPS, PODER, certificado
from test_citas import CUERPO_CERCANO, NEAR_77, NEAR_79, S_CORTA, S_GRAVE, S_INMINENTE, S_SIGUE, _pagina
from test_llm import sse
from tutela2 import api, apoderados, cli, contexto_documentos, eventos, graph, ingest, llm, prompts
from tutela2 import citas as citas_real
from tutela2.citas import cargar_dataset as cargar_dataset_real
from tutela2.config import ApoderadosConfig, Config, LLMConfig
from tutela2.llm import AnthropicClient, ErrorLLM, FakeClient
from tutela2.models import (
    AperturaLLM,
    ApoderadosLLM,
    Contestacion,
    CasoConcretoLLM,
    CitaVerificada,
    ConsideracionesLLM,
    Doc,
    Fechas,
    Identificacion,
    Ingesta,
    Metadatos,
    MetadatosLLM,
    Pagina,
)

ESCRITO = (
    "La accionante Marta Ejemplo presentó acción de tutela contra la Entidad Prestadora Uno por considerar vulnerados sus derechos "
    "fundamentales a la salud y a la vida digna. Afirma que la entidad no autorizó el procedimiento ordenado por su médico tratante "
    "desde hace varios meses y que su estado de salud empeora cada día. Solicita que se ordene la autorización inmediata del "
    "procedimiento y el suministro de los insumos requeridos para su recuperación."
)
ADMISORIO = (
    "El Juzgado Primero Municipal admitió la acción de tutela, ordenó notificar a la entidad accionada y vinculó a la Secretaría de "
    "Salud para que se pronunciara sobre los hechos y aportara las pruebas que tuviera en su poder dentro del término concedido."
)
CONTESTACION = (
    "La Entidad Prestadora Uno respondió que el procedimiento fue programado y que no existe vulneración alguna de los derechos de la "
    "accionante, por lo cual solicitó que se declare la improcedencia de la acción de tutela por carencia actual de objeto."
)
FALLO = (
    "El Juzgado Primero Municipal negó el amparo solicitado por considerar que la accionante dispone de otros mecanismos de defensa y "
    "que no se acreditó un perjuicio irremediable que habilitara la intervención del juez constitucional en este asunto."
)
IMPUGNACION_P1 = (
    "La accionante impugna el fallo porque el juez de primera instancia desconoció que el procedimiento ordenado por el médico tratante "
    "no ha sido autorizado y que cada día de espera agrava su condición de salud, de manera que existe un riesgo cierto para su vida."
)
IMPUGNACION_P2 = (
    "Además sostiene que el juez no valoró los conceptos médicos aportados con la tutela, en los cuales consta la urgencia del "
    "procedimiento, y pide que se revoque la decisión y se conceda el amparo de sus derechos fundamentales de manera inmediata."
)
CONCEDE = (
    "El Juzgado Primero Municipal concedió la impugnación presentada por la accionante y ordenó remitir el expediente al superior "
    "jerárquico para que se surta la segunda instancia conforme a lo dispuesto en el decreto reglamentario de la acción de tutela."
)
ACTA = (
    "Acta de reparto de la impugnación de tutela asignada al Juzgado Tercero Penal del Circuito. Accionante Marta Ejemplo. "
    "Accionado Entidad Prestadora Uno. Procedencia Juzgado Primero Municipal."
)


def _doc(instancia: str, i: int, rol: str, nombre: str, paginas: list[str]) -> Doc:
    return Doc(
        doc_id=f"{instancia}-{i:03d}",
        ruta=f"{instancia}/{nombre}",
        nombre=nombre,
        instancia=instancia,
        rol=rol,
        sha256=hashlib.sha256(nombre.encode()).hexdigest(),
        paginas=[Pagina(n=n, texto=t) for n, t in enumerate(paginas, 1)],
    )


def ingesta_sintetica(faltantes: list[str] | None = None) -> Ingesta:
    docs = [
        _doc("1a", 1, "escrito_tutela", "003EscritoTutela.pdf", [ESCRITO]),
        _doc("1a", 2, "auto_admisorio", "004AutoAdmision.pdf", [ADMISORIO]),
        _doc("1a", 3, "contestacion", "005RespuestaEntidadUno.pdf", [CONTESTACION]),
        _doc("1a", 4, "fallo_a_quo", "006FalloTutela.pdf", [FALLO]),
        _doc("1a", 5, "impugnacion", "008ImpugnacionTutela.pdf", [IMPUGNACION_P1, IMPUGNACION_P2]),
        _doc("1a", 6, "auto_concede_impugnacion", "009AutoConcedeImpugnacion.pdf", [CONCEDE]),
        _doc("2a", 7, "acta_reparto_2a", "001ActaRepartoSegunda.pdf", [ACTA]),
    ]
    return Ingesta(
        documentos=docs,
        faltantes=faltantes or [],
        metadatos=Metadatos(
            cui_1a="05001400900120260000100",
            cui_2a="05001400900120260000101",
            juzgado_a_quo="Juzgado Primero Municipal",
            accionante="Marta Ejemplo",
            accionadas=["Entidad Prestadora Uno"],
            fechas=Fechas(fallo_a_quo="2026-09-21", reparto_2a="2026-10-05"),
        ),
    )


PRINCIPAL = "02SegundaInstancia/C01Principal"
AUTO = f"{PRINCIPAL}/002AutoAsumeSegunda202600001.docx"
FALLO_DOCX = f"{PRINCIPAL}/003FalloSegunda202600001.docx"

DECISION = {
    "accion": "decidir",
    "resultado": "REVOCAR",
    "sustitutiva": "AMPARAR",
    "eje": "La entidad no acreditó la autorización del procedimiento y la demora compromete la salud de la accionante.",
    "por_reparo": [{"reparo_id": "R1", "disposicion": "ACOGE"}],
    "ordenes": [
        {
            "destinatario": "Entidad Prestadora Uno",
            "conducta": "autorice el procedimiento ordenado por el médico tratante",
        }
    ],
    "decidido_por": "Oficial Mayor",
}


class Verificador:
    def __init__(self, rechazar_c1_primeras: int = 0):
        self.rechazar = rechazar_c1_primeras
        self.llamadas = 0

    def __call__(self, propuestas, cfg, dataset):
        self.llamadas += 1
        salida = []
        for c in propuestas:
            tipo, numero, anio = citas_real.normalizar_sentencia(c.sentencia)
            rechazada = c.id == "c1" and self.llamadas <= self.rechazar
            salida.append(
                CitaVerificada(
                    id=c.id,
                    sentencia_original=c.sentencia,
                    sentencia_norm=citas_real.clave_dataset(tipo, numero, anio),
                    tipo=tipo,
                    numero=numero,
                    anio=anio,
                    texto_citado=c.texto_citado,
                    reparo_ids=c.reparo_ids,
                    en_dataset=True,
                    mp_dataset="José Fernando Reyes Cuartas",
                    url="https://www.corteconstitucional.gov.co/relatoria/2022/T-200-22.htm",
                    pagina_ok=not rechazada,
                    cobertura=0.1 if rechazada else 1.0,
                    estado="rechazada" if rechazada else "ok",
                    motivos=["El pasaje no se localizó en la sentencia."] if rechazada else [],
                )
            )
        return salida


class ClienteCorrupto:
    def __init__(self, base: FakeClient, veces: int = 1):
        self.base, self.veces, self.n = base, veces, 0

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "apertura" and self.n < self.veces:
            self.n += 1
            salida.cronologia[0].cita_literal = "frase que no figura en ningún documento del expediente de ejemplo"
        return salida, meta


class ClienteConEje:
    def __init__(self, base: FakeClient, eje: str):
        self.base, self.eje = base, eje

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "caso_concreto":
            salida.parrafos[0].texto += " " + self.eje
        return salida, meta


class ClienteSinReparos:
    def __init__(self, base: FakeClient):
        self.base = base

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "apertura":
            salida.reparos = []
        return salida, meta


class ClienteConEntidadesQueGuardanSilencio:
    ENTIDADES = ["La Secretaría Seccional de Salud de Antioquia", "El Hospital Mental de Antioquia", "La Superintendencia Nacional de Salud"]
    BASE = (
        "{}, debidamente notificada del auto admisorio mediante correo electrónico, guardó absoluto silencio dentro del "
        "término concedido para pronunciarse sobre los hechos y pretensiones de la acción."
    )

    def __init__(self, base: FakeClient, silencio: bool):
        self.base, self.silencio = base, silencio

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "apertura":
            salida.contestaciones = [
                *salida.contestaciones,
                *(Contestacion(entidad=e, silencio=self.silencio, texto=self.BASE.format(e)) for e in self.ENTIDADES),
            ]
        return salida, meta


class ClienteCaido:
    def __init__(self, base: FakeClient, nodo: str):
        self.base, self.nodo, self.activo = base, nodo, True

    def estructurado(self, nodo, system, user, schema, cfg):
        if self.activo and nodo == self.nodo:
            raise ErrorLLM("El modelo rechazó la solicitud (stop_reason=refusal).")
        return self.base.estructurado(nodo, system, user, schema, cfg)


@pytest.fixture
def cfg() -> Config:
    return Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)


@pytest.fixture(autouse=True)
def verificador(monkeypatch):
    v = Verificador()
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", v)
    return v


def hilo(nombre: str = "caso-1") -> dict:
    return {"configurable": {"thread_id": nombre}}


def pendientes(g, h) -> list:
    return [i.value for t in g.get_state(h).tasks for i in t.interrupts]


def arrancar(cfg, tmp_path, cliente=None, saver=None):
    cliente = cliente or FakeClient()
    g = graph.construir(cfg, cliente, saver or InMemorySaver())
    h = hilo()
    entrada = graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica())
    g.invoke(entrada, h, durability="sync")
    return g, h, cliente


def test_topologia_exacta(cfg, tmp_path):
    g = graph.construir(cfg, FakeClient(), InMemorySaver())
    aristas = {(e.source, e.target) for e in g.get_graph().edges}
    assert aristas == {
        ("__start__", "apertura"),
        ("apertura", "validar_apertura"),
        ("validar_apertura", "apertura"),
        ("validar_apertura", "apoderados"),
        ("apoderados", "consideraciones"),
        ("consideraciones", "verificar_consideraciones"),
        ("verificar_consideraciones", "consideraciones"),
        ("verificar_consideraciones", "decision"),
        ("decision", "apertura"),
        ("decision", "consideraciones"),
        ("decision", "caso_concreto"),
        ("decision", "restaurar_decision"),
        ("restaurar_decision", "decision"),
        ("caso_concreto", "validar_caso"),
        ("validar_caso", "caso_concreto"),
        ("validar_caso", "ensamblar"),
        ("ensamblar", "__end__"),
    }


def test_pausa_antes_de_decidir(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    snap = g.get_state(h)
    assert snap.next == ("decision",)
    payload = pendientes(g, h)[0]
    assert [r["id"] for r in payload["reparos"]] == ["R1", "R2", "R3"]
    assert {c["id"] for c in payload["citas"]} == {"c1", "c2"}
    assert payload["errores"] == []
    assert payload["derechos_invocados"] == ["salud", "vida"]
    assert [n for n, _ in cliente.llamadas] == ["apertura", "apoderados", "consideraciones"]
    v = snap.values
    assert [b["nodo"] for b in v["bitacora"]] == ["apertura", "apoderados", "consideraciones"]
    assert v["bitacora"][0]["prompt_id"] == f"apertura@{prompts.version_default('apertura')}"
    assert (
        v["bitacora"][0]["sha256_instrucciones"]
        == hashlib.sha256(prompts.prompt_default("apertura").encode()).hexdigest()
    )
    assert v["metadatos"]["accionante"] == "Marta Ejemplo"
    assert v["metadatos"]["decision_a_quo"] == "negó el amparo solicitado"
    assert v["intentos"] == {"apertura": 1, "apoderados": 1, "consideraciones": 1}
    assert v["decisiones"] == [] and v["caso"] is None


def test_consideraciones_no_recibe_documentos(cfg, tmp_path):
    _, _, cliente = arrancar(cfg, tmp_path)
    user = dict(cliente.llamadas)["consideraciones"]
    assert "### DOC" not in user
    assert "R1" in user and "Máximo de bloques temáticos: 3" in user


def test_flujo_completo(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    salida = g.invoke(Command(resume=DECISION), h, durability="sync")
    assert "__interrupt__" not in salida
    snap = g.get_state(h)
    assert snap.next == ()
    v = snap.values
    assert [d["accion"] for d in v["decisiones"]] == ["decidir"]
    assert v["decisiones"][0]["fecha"]
    assert [b["nodo"] for b in v["bitacora"]] == ["apertura", "apoderados", "consideraciones", "caso_concreto"]
    assert "revocar" in v["caso"]["conclusion"] and "amparar" in v["caso"]["conclusion"]
    assert "[[CITA:" in " ".join(p["texto"] for p in v["caso"]["parrafos"])
    assert set(v["salidas"]) == {
        AUTO,
        FALLO_DOCX,
        "por_radicar/OficioRemiteCorteConstitucional.docx",
        "borradores_correo/NotificacionFalloPartes.docx",
        "trabajo/informe_verificacion.docx",
        "trabajo/declaracion_ia.docx",
    }
    for nombre, sha in v["salidas"].items():
        ruta = tmp_path / "caso-1" / "salidas" / nombre
        assert hashlib.sha256(ruta.read_bytes()).hexdigest() == sha
    user_caso = cliente.llamadas[-1][1]
    assert DECISION["eje"] in user_caso
    assert "Sentencia T-200 de 2022, con ponencia del Magistrado José Fernando Reyes Cuartas" in user_caso


def test_caso_concreto_solo_recibe_citas_aprobadas(cfg, tmp_path, verificador):
    verificador.rechazar = 99
    g, h, cliente = arrancar(cfg, tmp_path)
    assert pendientes(g, h)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    user_caso = [u for n, u in cliente.llamadas if n == "caso_concreto"][0]
    citas_json = json.loads(user_caso.split("=== CITAS ===\n")[1].split("\n=== ")[0])
    assert [c["id"] for c in citas_json] == ["c2"]


def test_caso_concreto_recibe_la_referencia_con_el_radicado_del_dataset(cfg, tmp_path, verificador, monkeypatch):
    def con_radicado(propuestas, cfg_, dataset):
        salida = verificador(propuestas, cfg_, dataset)
        for cv in salida:
            cv.radicado_dataset = "T-7493956"
        return salida

    monkeypatch.setattr(citas_real, "verificar_citas", con_radicado)
    g, h, cliente = arrancar(cfg, tmp_path)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    user_caso = [u for n, u in cliente.llamadas if n == "caso_concreto"][0]
    assert "Sentencia T-200 de 2022 (radicado T-7493956), con ponencia del Magistrado José Fernando Reyes Cuartas" in user_caso


def test_decision_invalida_reinterrumpe(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path)
    incompleta = {"accion": "decidir", "resultado": "REVOCAR"}
    out = g.invoke(Command(resume=incompleta), h, durability="sync")
    errores = out["__interrupt__"][0].value["errores"]
    assert any("sustitutiva" in e for e in errores) and any("eje" in e for e in errores)
    assert g.get_state(h).values["decisiones"] == []

    out = g.invoke(Command(resume={"accion": "inventada"}), h, durability="sync")
    errores = out["__interrupt__"][0].value["errores"]
    assert errores and any("accion" in e for e in errores)
    assert g.get_state(h).next == ("decision",)
    assert g.get_state(h).values["decisiones"] == []

    out = g.invoke(
        Command(resume={"accion": "decidir", "resultado": "REVOCAR", "sustitutiva": "AMPARAR", "eje": "x"}),
        h,
        durability="sync",
    )
    assert any("orden" in e for e in out["__interrupt__"][0].value["errores"])

    out = g.invoke(Command(resume=DECISION), h, durability="sync")
    assert "__interrupt__" not in out
    assert len(g.get_state(h).values["decisiones"]) == 1


def test_rehacer_consideraciones(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    rehacer = {"accion": "rehacer_consideraciones", "instruccion": "Enfócate en la subsidiariedad."}
    out = g.invoke(Command(resume=rehacer), h, durability="sync")
    assert out["__interrupt__"]
    llamadas = cliente.llamadas
    assert [n for n, _ in llamadas] == ["apertura", "apoderados", "consideraciones", "consideraciones"]
    assert "=== INSTRUCCION ===\nEnfócate en la subsidiariedad." in llamadas[3][1]
    assert "INSTRUCCION" not in llamadas[2][1]
    v = g.get_state(h).values
    assert v["intentos"] == {"apertura": 1, "apoderados": 1, "consideraciones": 1}
    assert [d["accion"] for d in v["decisiones"]] == ["rehacer_consideraciones"]

    g.invoke(Command(resume=DECISION), h, durability="sync")
    assert g.get_state(h).next == ()
    assert "INSTRUCCION" not in cliente.llamadas[-1][1]


def test_rehacer_apertura_reinicia_consideraciones(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    g.invoke(
        Command(resume={"accion": "rehacer_apertura", "instruccion": "Incluye la contestación."}), h, durability="sync"
    )
    assert [n for n, _ in cliente.llamadas] == ["apertura", "apoderados", "consideraciones", "apertura", "consideraciones"]
    assert "Incluye la contestación." in cliente.llamadas[3][1]
    assert "INSTRUCCION" not in cliente.llamadas[4][1]
    assert g.get_state(h).next == ("decision",)
    assert g.get_state(h).values["intentos"]["apertura"] == 1


def test_reintento_por_cita_literal_ajena(cfg, tmp_path):
    cliente = ClienteCorrupto(FakeClient(), veces=1)
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    apertura = [u for n, u in cliente.llamadas if n == "apertura"]
    assert len(apertura) == 2
    assert "=== ERRORES ===" not in apertura[0] and "=== ERRORES ===" in apertura[1]
    assert "SALIDA ANTERIOR" not in apertura[0]
    previa = json.loads(llm.leer_secciones(apertura[1])["SALIDA ANTERIOR"])
    assert previa["cronologia"][0]["cita_literal"].startswith("frase que no figura")
    assert apertura[1].index("=== SALIDA ANTERIOR ===") < apertura[1].index("=== ERRORES ===")
    v = g.get_state(h).values
    assert v["intentos"]["apertura"] == 2
    assert not [m for m in v["alertas"]["apertura"] if m.startswith("BLOQUEA:")]
    assert "Se agotaron" not in " ".join(v["alertas"]["apertura"])


def test_intentos_agotados_siguen_con_alertas(cfg, tmp_path):
    cliente = ClienteCorrupto(FakeClient(), veces=99)
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    assert len([n for n, _ in cliente.llamadas if n == "apertura"]) == cfg.max_intentos
    v = g.get_state(h).values
    assert g.get_state(h).next == ("decision",)
    assert any(m.startswith("BLOQUEA:") for m in v["alertas"]["apertura"])
    assert any("Se agotaron" in m for m in v["alertas"]["apertura"])
    consideraciones = [u for n, u in cliente.llamadas if n == "consideraciones"][0]
    assert "ERRORES" not in consideraciones


def test_cita_rechazada_vuelve_a_consideraciones(cfg, tmp_path, verificador):
    verificador.rechazar = 1
    g, h, cliente = arrancar(cfg, tmp_path)
    cons = [u for n, u in cliente.llamadas if n == "consideraciones"]
    assert len(cons) == 2
    assert "cambia la cita, nunca la tesis" in cons[1]
    assert "=== SALIDA ANTERIOR ===" not in cons[0]
    previa = llm.leer_secciones(cons[1])["SALIDA ANTERIOR"]
    assert json.loads(previa)["bloques"][0]["titulo"] == "La carencia actual de objeto por hecho superado"
    assert cons[1].index("=== SALIDA ANTERIOR ===") < cons[1].index("=== ERRORES ===")
    v = g.get_state(h).values
    assert v["intentos"]["consideraciones"] == 2
    assert {c["estado"] for c in v["citas"]} == {"ok"}
    assert v["errores"] == []


def test_reanudar_tras_error_del_modelo(cfg, tmp_path):
    ruta = tmp_path / "hilo.sqlite"

    def abrir(cliente):
        conexion = sqlite3.connect(ruta, check_same_thread=False)
        return conexion, graph.construir(cfg, cliente, SqliteSaver(conexion))

    caido = ClienteCaido(FakeClient(), "consideraciones")
    conexion, g = abrir(caido)
    entrada = graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica())
    with pytest.raises(ErrorLLM):
        g.invoke(entrada, hilo(), durability="sync")
    snap = g.get_state(hilo())
    assert snap.next == ("consideraciones",)
    assert "refusal" in str(snap.tasks[0].error)
    conexion.close()

    conexion, g = abrir(FakeClient())
    g.invoke(None, hilo(), durability="sync")
    assert g.get_state(hilo()).next == ("decision",)
    assert pendientes(g, hilo())
    conexion.close()

    conexion, g = abrir(FakeClient())
    g.invoke(Command(resume=DECISION), hilo(), durability="sync")
    assert g.get_state(hilo()).next == ()
    assert g.get_state(hilo()).values["salidas"]
    conexion.close()


def test_prompt_override_se_usa_y_queda_en_bitacora(tmp_path):
    cfg = Config(
        llm=LLMConfig(proveedor="fake"),
        verificar_relatoria=False,
        prompts_override={"apertura": "Instrucciones propias."},
    )
    g, h, _ = arrancar(cfg, tmp_path)
    primera = g.get_state(h).values["bitacora"][0]
    assert primera["prompt_id"] == "apertura@override"
    assert primera["sha256_instrucciones"] == hashlib.sha256(b"Instrucciones propias.").hexdigest()


@pytest.fixture
def caso(tmp_path, cfg, monkeypatch):
    carpeta = tmp_path / "casos" / "caso-api"
    (carpeta / "insumos").mkdir(parents=True)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    return carpeta


def test_api_incompleto(caso, monkeypatch):
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(["impugnacion"]), raising=False)
    r = api.nuevo(caso)
    assert r["ok"] and r["estado"] == "incompleto"
    assert r["resumen"]["faltantes"] == ["impugnacion"]
    assert {"trabajo/requerimiento.docx"} <= set(r["salidas"])
    assert not (caso / "hilo.sqlite").exists()
    assert (caso / "caso.json").exists()
    assert api.estado(caso)["estado"] == "incompleto"


def test_api_ciclo_completo(caso):
    assert api.estado(caso)["estado"] == "sin_iniciar"
    r = api.nuevo(caso)
    assert r["ok"] and r["estado"] == "revision", r["error"]
    assert Ingesta.model_validate_json((caso / "caso.json").read_text(encoding="utf-8")).completo
    assert r["salidas"] == [AUTO]
    assert api.estado(caso)["estado"] == "revision"
    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    assert {AUTO, "trabajo/previo.docx"} <= set(r["salidas"])
    assert r["payload"]["accionadas"] == ["Entidad Prestadora Uno"] and r["payload"]["fecha_hoy"]
    assert [x["id"] for x in r["payload"]["reparos"]] == ["R1", "R2", "R3"]
    assert [b["nodo"] for b in r["resumen"]["bitacora"]] == ["apertura", "apoderados", "consideraciones"]
    assert r["resumen"]["apertura"]["reparos"] and r["resumen"]["citas"]
    assert json.dumps(r)

    e = api.estado(caso)
    assert e["estado"] == "esperando_decision" and e["payload"] == r["payload"]

    previo = hashlib.sha256((caso / "salidas" / "trabajo" / "previo.docx").read_bytes()).hexdigest()
    r = api.decidir(caso, {"accion": "decidir", "resultado": "REVOCAR"})
    assert r["ok"] and r["estado"] == "esperando_decision"
    assert r["payload"]["errores"]
    assert hashlib.sha256((caso / "salidas" / "trabajo" / "previo.docx").read_bytes()).hexdigest() == previo

    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert {FALLO_DOCX, "trabajo/informe_verificacion.docx", "trabajo/declaracion_ia.docx", "trabajo/previo.docx", AUTO} <= set(
        r["salidas"]
    )
    guardada = json.loads((caso / "decision.json").read_text(encoding="utf-8"))
    assert guardada["resultado"] == "REVOCAR"
    registro = r["resumen"]["decision"]
    assert registro["previo_sha256"] == previo and registro["accion"] == "decidir"
    assert r["resumen"]["caso_concreto"]["conclusion"]

    assert api.estado(caso)["estado"] == "terminado"
    assert api.decidir(caso, DECISION)["ok"] is False
    assert api.continuar(caso)["estado"] == "terminado"


def test_api_rehacer_regenera_previo(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    previo = caso / "salidas" / "trabajo" / "previo.docx"
    previo.write_bytes(b"obsoleto")
    r = api.decidir(caso, {"accion": "rehacer_consideraciones", "instruccion": "Más breve."})
    assert r["estado"] == "esperando_decision"
    assert previo.read_bytes() != b"obsoleto"
    assert [b["nodo"] for b in r["resumen"]["bitacora"]] == ["apertura", "apoderados", "consideraciones", "consideraciones"]


def test_api_error_y_continuar(caso, monkeypatch):
    caido = ClienteCaido(FakeClient(), "consideraciones")
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: caido)
    api.nuevo(caso)
    r = api.iniciar(caso)
    assert not r["ok"] and r["estado"] == "error" and "refusal" in r["error"]
    e = api.estado(caso)
    assert e["estado"] == "error" and "consideraciones" in e["error"]

    caido.activo = False
    r = api.continuar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision"
    assert "trabajo/previo.docx" in r["salidas"]


def test_api_nuevo_reinicia_el_hilo(caso):
    api.nuevo(caso)
    api.iniciar(caso)
    api.decidir(caso, DECISION)
    assert (caso / "salidas" / FALLO_DOCX).exists() and (caso / "decision.json").exists()
    r = api.nuevo(caso, descartar=True)
    assert r["estado"] == "revision"
    assert r["salidas"] == [AUTO]
    assert not (caso / "decision.json").exists() and not (caso / "hilo.sqlite").exists()


def test_api_nuevo_incompleto_no_deja_salidas_viejas(caso, monkeypatch):
    api.nuevo(caso)
    api.iniciar(caso)
    api.decidir(caso, DECISION)
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(["impugnacion"]), raising=False)
    r = api.nuevo(caso, descartar=True)
    assert r["estado"] == "incompleto"
    assert set(r["salidas"]) == {AUTO, "trabajo/requerimiento.docx"}


def test_api_defaults():
    assert api.config_default() == Config().model_dump()
    assert set(api.prompts_default()) == {"apertura", "apoderados", "consideraciones", "caso_concreto"}
    assert all(api.prompts_default().values())


def test_cli(caso, capsys):
    assert cli.main(["config-default"]) == 0
    assert json.loads(capsys.readouterr().out)["max_intentos"] == 3
    assert cli.main(["nuevo", "--caso", str(caso)]) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "revision"
    assert cli.main(["revisar", "--caso", str(caso)]) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "revision"
    assert cli.main(["iniciar", "--caso", str(caso)]) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "esperando_decision"
    archivo = caso / "d.json"
    archivo.write_text(json.dumps(DECISION), encoding="utf-8")
    assert cli.main(["decidir", "--caso", str(caso), "--decision", str(archivo)]) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "terminado"
    assert cli.main(["estado", "--caso", str(caso)]) == 0
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cli.main(["nuevo"])


def test_cli_continuar_forzar(caso, monkeypatch, capsys):
    recibidos = []

    def espia(carpeta, forzar=False):
        recibidos.append(forzar)
        return {"ok": True, "estado": "esperando_decision"}

    monkeypatch.setattr(api, "continuar", espia)
    assert cli.main(["continuar", "--caso", str(caso), "--forzar"]) == 0
    assert cli.main(["continuar", "--caso", str(caso)]) == 0
    capsys.readouterr()
    assert recibidos == [True, False]


def test_cli_nuevo_se_niega_sobre_un_caso_con_trabajo_y_descartar_lo_confirma(caso, capsys):
    assert cli.main(["nuevo", "--caso", str(caso)]) == 0
    assert cli.main(["iniciar", "--caso", str(caso)]) == 0
    capsys.readouterr()
    assert cli.main(["nuevo", "--caso", str(caso)]) == 1
    salida = json.loads(capsys.readouterr().out)
    assert salida["ok"] is False and salida["trabajo_previo"] == ["el borrador"] and "--descartar" in salida["error"]
    assert (caso / "hilo.sqlite").exists() and not (caso.parent / ".papelera").exists()
    assert cli.main(["iniciar", "--caso", str(caso), "--descartar"]) == 1
    assert "ya se inició" in json.loads(capsys.readouterr().out)["error"]
    assert cli.main(["nuevo", "--caso", str(caso), "--descartar"]) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida["estado"] == "revision" and (caso.parent / ".papelera" / salida["papelera"] / "hilo.sqlite").exists()
    assert not (caso / "hilo.sqlite").exists()


class SDKFalso:
    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []
        self.messages = self
        self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(stream=self._stream_beta))

    def _stream_beta(self, **kwargs):
        return self.stream(**kwargs, _beta=True)

    def with_options(self, **opciones):
        return self

    def stream(self, **kwargs):
        self.llamadas.append(kwargs)
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return FlujoFalso(r)


class FlujoFalso:
    def __init__(self, final):
        self.final = final

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def text_stream(self):
        yield from (b.text for b in self.final.content if b.type == "text")

    def get_final_message(self):
        return self.final


def respuesta_sdk(parsed, stop="end_turn"):
    uso = types.SimpleNamespace(input_tokens=10, output_tokens=5)
    contenido = [types.SimpleNamespace(type="text", text=parsed.model_dump_json())] if parsed else []
    return types.SimpleNamespace(content=contenido, stop_reason=stop, model="claude-efectivo", usage=uso)


def error_400(mensaje):
    return anthropic.BadRequestError(
        mensaje, response=types.SimpleNamespace(status_code=400, headers={}, request=None), body=None
    )


CASO = CasoConcretoLLM(problema_juridico="p", parrafos=[], conclusion="c")


def test_anthropic_envia_los_parametros_del_contrato():
    sdk = SDKFalso(respuesta_sdk(CASO))
    cfg = Config(
        llm=LLMConfig(
            modelo="claude-opus-5-5",
            effort="high",
            effort_por_nodo={"caso_concreto": "max"},
            modelo_por_nodo={"apertura": "claude-sonnet-5-5"},
        )
    )
    salida, meta = AnthropicClient(sdk).estructurado("caso_concreto", "sistema", "usuario", CasoConcretoLLM, cfg)
    assert salida == CASO
    assert meta == {
        "modelo_efectivo": "claude-efectivo",
        "tokens_entrada": 10,
        "tokens_salida": 5,
        "stop_reason": "end_turn",
    }
    args = sdk.llamadas[0]
    assert args["model"] == "claude-opus-5-5" and args["output_config"]["effort"] == "max"
    assert args["output_config"]["format"]["type"] == "json_schema" and args["system"] == "sistema"
    assert args["messages"] == [{"role": "user", "content": "usuario"}]
    assert args["max_tokens"] == cfg.llm.max_tokens and args["timeout"] == cfg.llm.timeout_s
    assert "temperature" not in args and "thinking" not in args
    assert args["betas"] == ["server-side-fallback-2026-07-01"] and args["fallbacks"] == "default"
    sdk2 = SDKFalso(respuesta_sdk(CASO))
    AnthropicClient(sdk2).estructurado("apertura", "s", "u", CasoConcretoLLM, cfg)
    assert sdk2.llamadas[0]["model"] == "claude-sonnet-5-5"


def test_anthropic_sin_fallbacks_no_usa_el_stream_beta():
    sdk = SDKFalso(respuesta_sdk(CASO))
    cfg = Config(llm=LLMConfig(fallbacks_default=False))
    AnthropicClient(sdk).estructurado("apertura", "s", "u", CasoConcretoLLM, cfg)
    args = sdk.llamadas[0]
    assert "_beta" not in args and "betas" not in args and "fallbacks" not in args


def test_anthropic_reintenta_sin_fallbacks_si_la_api_los_rechaza():
    sdk = SDKFalso(error_400("Unknown parameter: fallbacks"), respuesta_sdk(CASO))
    AnthropicClient(sdk).estructurado("apertura", "s", "u", CasoConcretoLLM, Config())
    assert len(sdk.llamadas) == 2
    assert "fallbacks" in sdk.llamadas[0] and "fallbacks" not in sdk.llamadas[1]
    assert "_beta" in sdk.llamadas[0] and "_beta" not in sdk.llamadas[1]


def test_anthropic_no_reintenta_otros_400():
    sdk = SDKFalso(error_400("prompt demasiado largo"))
    with pytest.raises(ErrorLLM) as e:
        AnthropicClient(sdk).estructurado("apertura", "s", "u", CasoConcretoLLM, Config())
    assert e.value.familia == "solicitud" and "prompt demasiado largo" in e.value.detalle
    assert len(sdk.llamadas) == 1


@pytest.mark.parametrize(
    "respuesta, familia, detalle",
    [
        (respuesta_sdk(None, "refusal"), "rechazo", "rechazó"),
        (respuesta_sdk(None, "max_tokens"), "tokens", "límite de tokens"),
        (respuesta_sdk(None, "end_turn"), "respuesta_alterada", "salida estructurada"),
    ],
)
def test_anthropic_errores_claros(respuesta, familia, detalle):
    with pytest.raises(ErrorLLM) as e:
        AnthropicClient(SDKFalso(respuesta)).estructurado("apertura", "s", "u", CasoConcretoLLM, Config())
    assert e.value.familia == familia and detalle in e.value.detalle


class ClienteCaso:
    def __init__(self, base: FakeClient, **cambios):
        self.base, self.cambios = base, cambios

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "apertura":
            for k, v in self.cambios.items():
                setattr(salida.metadatos, k, v)
        return salida, meta


def test_caso_concreto_reintenta_con_su_salida_anterior(cfg, tmp_path):
    class Contradictorio:
        def __init__(self):
            self.base, self.n = FakeClient(), 0

        @property
        def llamadas(self):
            return self.base.llamadas

        def estructurado(self, nodo, system, user, schema, c):
            salida, meta = self.base.estructurado(nodo, system, user, schema, c)
            if nodo == "caso_concreto" and self.n == 0:
                self.n += 1
                salida.conclusion = "El Despacho revocará el fallo, que amparó, y en su lugar se negará el amparo."
            return salida, meta

    cliente = Contradictorio()
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    casos = [u for n, u in cliente.llamadas if n == "caso_concreto"]
    assert len(casos) == 2
    previa = json.loads(llm.leer_secciones(casos[1])["SALIDA ANTERIOR"])
    assert "se negará el amparo" in previa["conclusion"]
    assert "sustitutiva" in llm.leer_secciones(casos[1])["ERRORES"]
    assert g.get_state(h).values["intentos"]["caso_concreto"] == 2


def test_identificacion_nit_y_fecha_inventados_en_metadatos_bloquean(cfg, tmp_path):
    cliente = ClienteCaso(
        FakeClient(),
        accionante_identificacion="identificada con cédula de ciudadanía 98.765.432",
        impugnantes=["la sociedad Inventada S.A.S. con NIT 900.999.888-1"],
        resultado_a_quo="negó el amparo el 15/02/2026",
    )
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    msgs = [m for m in v["alertas"]["apertura"] if m.startswith("BLOQUEA:")]
    assert any("98765432" in m and "accionante_identificacion" in m for m in msgs)
    assert any("900999888" in m and "impugnantes" in m for m in msgs)
    assert any("15/02/2026" in m and "resultado_a_quo" in m for m in msgs)
    assert v["intentos"]["apertura"] == cfg.max_intentos


def test_identificacion_presente_en_los_documentos_no_bloquea(cfg, tmp_path):
    ing = ingesta_sintetica()
    ing.documentos[0].paginas[0].texto += " La accionante se identifica con la cédula de ciudadanía 43.123.456."
    cliente = ClienteCaso(FakeClient(), accionante_identificacion="identificada con cédula de ciudadanía 43.123.456")
    g = graph.construir(cfg, cliente, InMemorySaver())
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ing), hilo(), durability="sync")
    assert not [m for m in g.get_state(hilo()).values["alertas"]["apertura"] if m.startswith("BLOQUEA:")]


def test_metadatos_del_modelo_se_muestran_al_juez_en_la_decision(cfg, tmp_path):
    cliente = ClienteCaso(FakeClient(), accionante_tratamiento="la señora", resultado_a_quo="negó el amparo")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    payload = pendientes(g, h)[0]
    assert payload["accionante_tratamiento"] == "la señora" and payload["resultado_a_quo"] == "negó el amparo"
    assert payload["impugnantes"] and "accionante_identificacion" in payload


def test_diferencia_entre_ingesta_y_modelo_se_alerta(cfg, tmp_path):
    cliente = ClienteCaso(FakeClient(), accionante="MARTA EJEMPLAR", accionadas=["Entidad Prestadora Uno"])
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    alertas = [m for m in v["alertas"]["apertura"] if "la ingesta extrajo" in m]
    assert len(alertas) == 1 and "accionante" in alertas[0] and "'Marta Ejemplo'" in alertas[0]
    assert alertas[0].startswith("ALERTA:") and v["metadatos"]["accionante"] == "Marta Ejemplo"


def test_metadatos_vacios_del_modelo_no_pisan_ni_rompen_la_fusion():
    from tutela2.models import Metadatos, MetadatosLLM

    fusion = graph._fusionar_metadatos(Metadatos(accionante="A"), MetadatosLLM(impugnante_rol="Accionante", genero_accionadas="F"))
    assert fusion.accionante == "A" and fusion.impugnante is None and fusion.genero_vinculadas is None
    assert fusion.impugnante_rol == "accionante" and fusion.genero_accionadas == "f"


def test_extension_de_antecedentes_se_mide_con_las_contestaciones(cfg, tmp_path):
    cfg = cfg.model_copy(update={"rango_palabras": {**cfg.rango_palabras, "antecedentes": [60, 400]}})
    ap = AperturaLLM(
        metadatos=MetadatosLLM(), cronologia=[], antecedentes_hechos=" ".join(["hecho"] * 30),
        contestaciones=[Contestacion(entidad="E", texto=" ".join(["respuesta"] * 40))],
        sentencia_impugnada="s", impugnacion="i", reparos=[],
    )
    estado = {"apertura": ap.model_dump(mode="json"), "ingesta": ingesta_sintetica().model_dump(mode="json"), "intentos": {}}
    alertas = graph.nodo_validar_apertura(estado, cfg)["alertas"]["apertura"]
    assert not [m for m in alertas if "antecedentes" in m and "palabras" in m]


def test_extension_enviada_al_modelo_explica_el_alcance(cfg, tmp_path):
    _, _, cliente = arrancar(cfg, tmp_path)
    ext = llm.leer_secciones(dict(cliente.llamadas)["apertura"])["EXTENSION"]
    assert "antecedentes (hechos y contestaciones sumados): entre 510 y 1140" in ext
    cons = llm.leer_secciones(dict(cliente.llamadas)["consideraciones"])["EXTENSION"]
    assert "entre 600 y 2050" in cons


def test_caso_concreto_recibe_la_cita_literal_de_cada_evento(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    user = [u for n, u in cliente.llamadas if n == "caso_concreto"][0]
    evento = g.get_state(h).values["apertura"]["cronologia"][0]
    assert f"«{evento['cita_literal']}»" in llm.leer_secciones(user)["CRONOLOGIA"]


def test_bitacora_guarda_las_instrucciones_sin_documentos(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path)
    b = {x["nodo"]: x for x in g.get_state(h).values["bitacora"]}
    assert "=== EXTENSION ===" in b["apertura"]["instrucciones"] and "### DOC" not in b["apertura"]["instrucciones"]
    assert "=== LIMITES ===" in b["consideraciones"]["instrucciones"] and "REPAROS" not in b["consideraciones"]["instrucciones"]
    assert b["apoderados"]["instrucciones"] == ""


def test_datos_escritos_por_el_juez_no_son_ajenos(cfg, tmp_path):
    eje = "La accionante pagó $1.500.000 el 03/11/2026 según el comprobante que obra en la impugnación."
    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteConEje(FakeClient(), eje))
    g.invoke(Command(resume={**DECISION, "eje": eje}), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == 1
    assert not [m for m in v["alertas"]["caso_concreto"] if m.startswith("BLOQUEA:")]


def test_datos_inventados_en_el_caso_si_se_bloquean(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteConEje(FakeClient(), "Pagó $9.876.543 el 07/07/2026."))
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == cfg.max_intentos
    assert any("$9.876.543" in m and m.startswith("BLOQUEA:") for m in v["alertas"]["caso_concreto"])


def test_las_entidades_que_guardan_silencio_no_dejan_avisos_de_parrafos_casi_identicos(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteConEntidadesQueGuardanSilencio(FakeClient(), silencio=True))
    v = g.get_state(h).values
    assert v["intentos"]["apertura"] == 1
    assert not any("casi idénticos" in m for m in v["alertas"]["apertura"])


def test_varias_contestaciones_casi_identicas_que_no_son_silencio_dejan_un_solo_aviso_que_nombra_las_entidades(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteConEntidadesQueGuardanSilencio(FakeClient(), silencio=False))
    avisos = [m for m in g.get_state(h).values["alertas"]["apertura"] if "casi idénticos" in m]
    assert len(avisos) == 1 and avisos[0].startswith("ALERTA:") and "párrafo" not in avisos[0]
    for e in ClienteConEntidadesQueGuardanSilencio.ENTIDADES:
        assert f"contestación de {e}" in avisos[0]


def test_un_radicado_interno_con_forma_de_sigla_no_se_bloquea_como_sentencia_sin_anio(cfg, tmp_path):
    cliente = ClienteConEje(FakeClient(), "El radicado interno T-2026-00123 identifica el trámite administrativo.")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == 1
    assert not any("sin año" in m for m in v["alertas"]["caso_concreto"])


def test_una_sigla_que_no_consta_en_el_expediente_ni_es_una_sentencia_verificada_sigue_bloqueando(cfg, tmp_path):
    cliente = ClienteConEje(FakeClient(), "Según la T-300 la regla es clara.")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == cfg.max_intentos
    assert any("T-300" in m and "sin año" in m for m in v["alertas"]["caso_concreto"])


def test_sin_reparos_solo_alerta_y_no_reintenta(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path, cliente=ClienteSinReparos(FakeClient()))
    v = g.get_state(h).values
    assert v["intentos"]["apertura"] == 1 and v["errores"] == []
    assert any(m.startswith("ALERTA:") and "reparo" in m for m in v["alertas"]["apertura"])
    assert pendientes(g, h)[0]["reparos"] == []


@pytest.mark.parametrize(
    "schema, minimo",
    [
        (
            AperturaLLM,
            AperturaLLM(
                metadatos=MetadatosLLM(),
                cronologia=[],
                antecedentes_hechos="",
                contestaciones=[],
                sentencia_impugnada="",
                impugnacion="",
                reparos=[],
            ),
        ),
        (ConsideracionesLLM, ConsideracionesLLM(procedibilidad="", bloques=[], citas=[])),
        (CasoConcretoLLM, CASO),
        (ApoderadosLLM, ApoderadosLLM()),
    ],
)
def test_anthropic_sdk_real_con_transporte_simulado(schema, minimo):
    capturas = []

    def responder(request):
        capturas.append(request)
        return sse(minimo.model_dump_json())

    sdk = anthropic.Anthropic(
        api_key="clave", http_client=httpx.Client(transport=httpx.MockTransport(responder)), max_retries=0
    )
    salida, meta = AnthropicClient(sdk).estructurado("apertura", "sistema", "usuario", schema, Config())
    assert type(salida) is schema and meta["tokens_entrada"] == 3 and meta["modelo_efectivo"] == "claude-efectivo"
    peticion = capturas[0]
    cuerpo = json.loads(peticion.content)
    assert cuerpo["output_config"]["effort"] == "high" and "format" in cuerpo["output_config"]
    assert cuerpo["fallbacks"] == "default" and cuerpo["model"] == "claude-sonnet-5-5"
    assert peticion.headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(cuerpo)


@pytest.mark.parametrize("nodo", ["apertura", "consideraciones", "caso_concreto"])
def test_prompts_del_contrato(nodo):
    texto = prompts.prompt_default(nodo)
    assert len(texto.split()) > 200
    assert "```" not in texto
    if nodo != "apertura":
        assert "[[CITA:" in texto
    assert prompts.prompt_para(nodo, Config()) == (texto, f"{nodo}@{prompts.version_default(nodo)}")


def _user_caso(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    return [u for n, u in cliente.llamadas if n == "caso_concreto"][0]


def test_caso_concreto_recibe_documentos_de_roles_con_prueba(cfg, tmp_path):
    docs = llm.leer_secciones(_user_caso(cfg, tmp_path))["DOCUMENTOS"]
    for rol in ("escrito_tutela", "contestacion", "fallo_a_quo", "impugnacion"):
        assert f"| {rol} |" in docs
    for rol in ("auto_admisorio", "auto_concede_impugnacion", "acta_reparto_2a"):
        assert f"| {rol} |" not in docs


def test_caso_concreto_respeta_el_tope_de_documentos(cfg, tmp_path):
    cfg = cfg.model_copy(update={"max_chars_documentos_caso": 200})
    docs = llm.leer_secciones(_user_caso(cfg, tmp_path))["DOCUMENTOS"]
    assert "[... TRUNCADO ...]" in docs
    assert len(docs) < 400


def _ing_documentos(extra):
    ing = ingesta_sintetica()
    ing.documentos = extra + ing.documentos
    return ing


def test_documentos_caso_prioriza_fallo_e_impugnacion_y_avisa(cfg):
    relleno = [_doc("1a", 20 + i, "contestacion", f"R{i}.pdf", ["x" * 500]) for i in range(5)]
    cfg = cfg.model_copy(update={"max_chars_documentos_caso": 1500})
    plan = contexto_documentos.caso_concreto(_ing_documentos(relleno), cfg)
    texto = plan.texto
    assert "| fallo_a_quo |" in texto and "| impugnacion |" in texto
    assert texto.index("| fallo_a_quo |") < texto.index("| contestacion |")
    assert plan.recortes and all(r.doc.rol == "contestacion" for r in plan.recortes)


def test_documentos_caso_incluye_otro_y_correo_pero_no_roles_procesales(cfg):
    extra = [
        _doc("1a", 30, "otro", "Respuesta.pdf", ["respuesta sustantiva"]),
        _doc("1a", 31, "correo", "Correo.pdf", ["correo sustantivo"]),
    ]
    plan = contexto_documentos.caso_concreto(_ing_documentos(extra), cfg)
    texto = plan.texto
    assert "| otro |" in texto and "| correo |" in texto
    assert "| auto_admisorio |" not in texto and plan.recortes == []


def test_alerta_de_documentos_omitidos_llega_al_estado(cfg, tmp_path):
    cfg = cfg.model_copy(update={"max_chars_documentos_caso": 200})
    g, h, _ = arrancar(cfg, tmp_path)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    assert g.get_state(h).values["alertas"]["documentos_caso"]


def test_prompt_caso_concreto_menciona_documentos():
    assert "DOCUMENTOS" in prompts.prompt_default("caso_concreto")


MIN_PALABRAS = 25


class VerificadorPorLongitud:
    def __init__(self):
        self.llamadas = 0

    def __call__(self, propuestas, cfg, dataset):
        self.llamadas += 1
        salida = []
        for c in propuestas:
            tipo, numero, anio = citas_real.normalizar_sentencia(c.sentencia)
            corta = len(c.texto_citado.split()) < MIN_PALABRAS
            salida.append(
                CitaVerificada(
                    id=c.id,
                    sentencia_original=c.sentencia,
                    sentencia_norm=citas_real.clave_dataset(tipo, numero, anio),
                    tipo=tipo,
                    numero=numero,
                    anio=anio,
                    texto_citado=c.texto_citado,
                    reparo_ids=c.reparo_ids,
                    en_dataset=True,
                    mp_dataset="José Fernando Reyes Cuartas",
                    pagina_ok=True,
                    cobertura=1.0,
                    estado="rechazada" if corta else "ok",
                    motivos=[f"El pasaje tiene menos de {MIN_PALABRAS} palabras."] if corta else [],
                )
            )
        return salida


class ClienteConGuionDeCitas:
    def __init__(self, *guion: str):
        self.base, self.guion, self.n = FakeClient(), list(guion), 0

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo != "consideraciones":
            return salida, meta
        paso = self.guion[min(self.n, len(self.guion) - 1)]
        self.n += 1
        if paso == "sin_citas":
            for b in salida.bloques:
                b.texto = re.sub(r"En la \[\[CITA:\w+\]\], ", "Para este requisito, ", b.texto)
            salida.citas = []
        elif paso == "cortas":
            for c in salida.citas:
                c.texto_citado = "fragmento demasiado corto para ser la ratio"
        return salida, meta


@pytest.fixture
def cfg_relatoria(cfg, monkeypatch) -> Config:
    monkeypatch.setattr(citas_real, "verificar_citas", VerificadorPorLongitud())
    return cfg.model_copy(update={"verificar_relatoria": True, "min_palabras_cita": MIN_PALABRAS})


def test_cero_citas_luego_cortas_luego_validas_reintenta_con_la_regla(cfg_relatoria, tmp_path):
    cliente = ClienteConGuionDeCitas("sin_citas", "cortas", "validas")
    g, h, _ = arrancar(cfg_relatoria, tmp_path, cliente=cliente)
    cons = [llm.leer_secciones(u) for n, u in cliente.llamadas if n == "consideraciones"]
    assert len(cons) == 3
    assert "ERRORES" not in cons[0] and "SALIDA ANTERIOR" not in cons[0]
    assert "Mínimo de citas verificadas: 2" in cons[0]["LIMITES"]
    assert f"Mínimo de palabras por cita: {MIN_PALABRAS}" in cons[0]["LIMITES"]

    assert "Las consideraciones tienen 0 citas verificadas; se exigen al menos 2" in cons[1]["ERRORES"]
    assert "ratio decidendi" in cons[1]["ERRORES"] and "salvamento" in cons[1]["ERRORES"]
    assert json.loads(cons[1]["SALIDA ANTERIOR"])["citas"] == []

    assert "fue rechazada" in cons[2]["ERRORES"] and "menos de 25 palabras" in cons[2]["ERRORES"]
    assert "Las consideraciones tienen 0 citas verificadas" in cons[2]["ERRORES"]
    previa = json.loads(cons[2]["SALIDA ANTERIOR"])
    assert {c["texto_citado"] for c in previa["citas"]} == {"fragmento demasiado corto para ser la ratio"}

    v = g.get_state(h).values
    assert v["intentos"]["consideraciones"] == 3
    assert v["errores"] == []
    assert {c["estado"] for c in v["citas"]} == {"ok"} and len(v["citas"]) == 2
    assert not [m for m in v["alertas"]["consideraciones"] if m.startswith("BLOQUEA:")]
    assert g.get_state(h).next == ("decision",)


def test_nodos_directos_con_guion_cero_cortas_validas(cfg_relatoria, tmp_path):
    base = _estado_en_verificacion(cfg_relatoria, tmp_path)
    estado = {**base, "consideraciones": None, "citas": [], "errores": [], "decisiones": []}
    estado["intentos"] = {**base["intentos"], "consideraciones": 0}
    cliente = ClienteConGuionDeCitas("sin_citas", "cortas", "validas")
    errores_por_intento = []
    while True:
        estado.update(graph.nodo_consideraciones(estado, cfg_relatoria, cliente))
        estado.update(graph.nodo_verificar_consideraciones(estado, cfg_relatoria))
        errores_por_intento.append(list(estado["errores"]))
        if not estado["errores"] or estado["intentos"]["consideraciones"] >= cfg_relatoria.max_intentos:
            break
    assert estado["intentos"]["consideraciones"] == 3 and len(errores_por_intento) == 3
    assert len(errores_por_intento[0]) == 1 and "se exigen al menos 2" in errores_por_intento[0][0]
    assert any("fue rechazada" in e for e in errores_por_intento[1])
    assert any("se exigen al menos 2" in e for e in errores_por_intento[1])
    assert errores_por_intento[2] == []
    assert [c["estado"] for c in estado["citas"]] == ["ok", "ok"]
    assert not [m for m in estado["alertas"]["consideraciones"] if m.startswith("BLOQUEA:")]


def test_cero_citas_vuelve_a_pedir_y_cumple_a_la_segunda(cfg_relatoria, tmp_path):
    cliente = ClienteConGuionDeCitas("sin_citas", "validas")
    g, h, _ = arrancar(cfg_relatoria, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert v["intentos"]["consideraciones"] == 2 and v["errores"] == []
    assert len(v["citas"]) == 2


@pytest.mark.parametrize(
    "guion",
    [("sin_citas", "cortas", "sin_citas"), ("cortas", "sin_citas", "cortas")],
    ids=["sin_citas", "cortas"],
)
def test_invariante_sin_citas_ok_siempre_hay_bloqueo_visible(cfg_relatoria, tmp_path, guion):
    cliente = ClienteConGuionDeCitas(*guion)
    g, h, _ = arrancar(cfg_relatoria, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert g.get_state(h).next == ("decision",)
    assert v["intentos"]["consideraciones"] == cfg_relatoria.max_intentos
    assert not [c for c in v["citas"] if c["estado"] == "ok"]
    alertas = v["alertas"]["consideraciones"]
    assert any(m.startswith("BLOQUEA:") and "se exigen al menos 2" in m for m in alertas)
    assert any("Se agotaron" in m for m in alertas)
    assert v["errores"]


@pytest.mark.parametrize("paso", ["sin_citas", "cortas"])
def test_si_el_modelo_repite_lo_mismo_el_bloqueo_sigue_visible_y_no_se_cobra_otra_llamada(cfg_relatoria, tmp_path, paso):
    cliente = ClienteConGuionDeCitas(paso)
    g, h, _ = arrancar(cfg_relatoria, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert g.get_state(h).next == ("decision",)
    assert v["intentos"]["consideraciones"] == 2
    assert len([n for n, _ in cliente.llamadas if n == "consideraciones"]) == 2
    assert not [c for c in v["citas"] if c["estado"] == "ok"]
    alertas = v["alertas"]["consideraciones"]
    assert any(m.startswith("BLOQUEA:") and "se exigen al menos 2" in m for m in alertas)
    assert any(m.startswith("ALERTA:") and "mismos errores bloqueantes que el anterior" in m for m in alertas)
    assert not any("Se agotaron" in m for m in alertas)
    assert v["errores"] and graph.reglas_sin_cumplir(v["alertas"])["consideraciones"]


def test_con_las_citas_validas_no_hay_bloqueo_por_minimo(cfg_relatoria, tmp_path):
    g, h, cliente = arrancar(cfg_relatoria, tmp_path, cliente=ClienteConGuionDeCitas("validas"))
    v = g.get_state(h).values
    assert v["intentos"]["consideraciones"] == 1 and v["errores"] == []
    assert not [m for m in v["alertas"]["consideraciones"] if "se exigen al menos" in m]


class VerificadorSoloAlerta:
    def __call__(self, propuestas, cfg, dataset):
        return [
            CitaVerificada(
                id=c.id, sentencia_original=c.sentencia, texto_citado=c.texto_citado, reparo_ids=c.reparo_ids,
                estado="alerta", motivos=["No se verificó el texto en la relatoría (verificación desactivada)."],
            )
            for c in propuestas
        ]


def test_modo_sin_relatoria_no_exige_citas_ok(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(citas_real, "verificar_citas", VerificadorSoloAlerta())
    g, h, cliente = arrancar(cfg, tmp_path)
    v = g.get_state(h).values
    assert v["intentos"]["consideraciones"] == 1 and v["errores"] == []
    assert {c["estado"] for c in v["citas"]} == {"alerta"}
    assert not [m for m in v["alertas"]["consideraciones"] if "se exigen al menos" in m]
    limites = llm.leer_secciones(dict(cliente.llamadas)["consideraciones"])["LIMITES"]
    assert "Mínimo de citas" not in limites and "Máximo de bloques temáticos: 3" in limites


def _estado_en_verificacion(cfg, tmp_path):
    g, h, _ = arrancar(cfg, tmp_path)
    return dict(g.get_state(h).values)


def test_nodo_verificar_bloquea_con_menos_de_min_citas_ok(cfg_relatoria, tmp_path, monkeypatch):
    estado = _estado_en_verificacion(cfg_relatoria, tmp_path)
    cons = ConsideracionesLLM.model_validate(estado["consideraciones"])
    cons.citas[1].texto_citado = "corto"
    salida = graph.nodo_verificar_consideraciones({**estado, "consideraciones": cons.model_dump(mode="json")}, cfg_relatoria)
    mensajes = salida["alertas"]["consideraciones"]
    assert sum(1 for m in mensajes if "Las consideraciones tienen 1 cita verificada; se exigen al menos 2" in m) == 1
    assert any(m.startswith("BLOQUEA:") and "La cita c2" in m and "fue rechazada" in m for m in mensajes)
    assert salida["errores"] == [m for m in mensajes if m.startswith("BLOQUEA:")]


def test_nodo_verificar_respeta_min_citas_ok_configurado(cfg_relatoria, tmp_path):
    estado = _estado_en_verificacion(cfg_relatoria, tmp_path)
    exigente = cfg_relatoria.model_copy(update={"min_citas_ok": 3})
    mensajes = graph.nodo_verificar_consideraciones(estado, exigente)["alertas"]["consideraciones"]
    assert any(m.startswith("BLOQUEA:") and "se exigen al menos 3" in m for m in mensajes)
    flexible = cfg_relatoria.model_copy(update={"min_citas_ok": 1})
    assert not [m for m in graph.nodo_verificar_consideraciones(estado, flexible)["alertas"]["consideraciones"] if "se exigen" in m]


def test_nodo_verificar_alerta_la_jurisprudencia_sin_marcador(cfg, tmp_path):
    estado = _estado_en_verificacion(cfg, tmp_path)
    cons = ConsideracionesLLM.model_validate(estado["consideraciones"])
    cons.procedibilidad += "\n\nLa jurisprudencia constitucional ha decantado que el plazo debe ser razonable."
    salida = graph.nodo_verificar_consideraciones({**estado, "consideraciones": cons.model_dump(mode="json")}, cfg)
    mensajes = salida["alertas"]["consideraciones"]
    assert any(m.startswith("ALERTA:") and "la jurisprudencia" in m and "procedibilidad" in m for m in mensajes)
    assert salida["errores"] == []


def test_nodo_verificar_bloquea_un_marcador_de_cita_sin_cerrar(cfg, tmp_path):
    estado = _estado_en_verificacion(cfg, tmp_path)
    cons = ConsideracionesLLM.model_validate(estado["consideraciones"])
    cons.procedibilidad += " Véase [[CITA:c1]"
    salida = graph.nodo_verificar_consideraciones({**estado, "consideraciones": cons.model_dump(mode="json")}, cfg)
    rotos = [m for m in salida["alertas"]["consideraciones"] if "Marcador de cita mal formado" in m]
    assert len(rotos) == 1 and rotos[0].startswith("BLOQUEA:") and "use exactamente [[CITA:id]]" in rotos[0]
    assert rotos[0] in salida["errores"]


def test_nodo_verificar_no_alerta_el_texto_del_fake(cfg, tmp_path):
    mensajes = _estado_en_verificacion(cfg, tmp_path)["alertas"]["consideraciones"]
    assert not [m for m in mensajes if "jurisprudencia" in m]


def _estado_para_rehacer(cfg, tmp_path, accion: str, **extra):
    estado = _estado_en_verificacion(cfg, tmp_path)
    decision = {"accion": accion, "instruccion": "Enfócate en la subsidiariedad."}
    return {**estado, "decisiones": [decision], "intentos": {"apertura": 0, "consideraciones": 0}, "errores": [], **extra}


def test_rehacer_consideraciones_incluye_la_salida_anterior_y_la_instruccion(cfg, tmp_path):
    estado = _estado_para_rehacer(cfg, tmp_path, "rehacer_consideraciones")
    cliente = FakeClient()
    graph.nodo_consideraciones(estado, cfg, cliente)
    secs = llm.leer_secciones(cliente.llamadas[0][1])
    assert json.loads(secs["SALIDA ANTERIOR"]) == estado["consideraciones"]
    assert secs["INSTRUCCION"] == "Enfócate en la subsidiariedad."
    assert "ERRORES" not in secs
    user = cliente.llamadas[0][1]
    assert user.index("=== SALIDA ANTERIOR ===") < user.index("=== INSTRUCCION ===")


def test_rehacer_apertura_incluye_la_salida_anterior(cfg, tmp_path):
    estado = _estado_para_rehacer(cfg, tmp_path, "rehacer_apertura")
    cliente = FakeClient()
    graph.nodo_apertura(estado, cfg, cliente)
    secs = llm.leer_secciones(cliente.llamadas[0][1])
    assert json.loads(secs["SALIDA ANTERIOR"]) == estado["apertura"]
    assert secs["INSTRUCCION"] == "Enfócate en la subsidiariedad." and "ERRORES" not in secs


def test_rehacer_otro_nodo_no_arrastra_salida_ni_instruccion(cfg, tmp_path):
    estado = _estado_para_rehacer(cfg, tmp_path, "rehacer_apertura")
    cliente = FakeClient()
    graph.nodo_consideraciones(estado, cfg, cliente)
    secs = llm.leer_secciones(cliente.llamadas[0][1])
    assert not {"SALIDA ANTERIOR", "INSTRUCCION", "ERRORES"} & set(secs)


def test_reintento_automatico_tras_rehacer_no_duplica_la_salida_anterior(cfg, tmp_path):
    estado = _estado_para_rehacer(
        cfg, tmp_path, "rehacer_consideraciones", intentos={"consideraciones": 1}, errores=["BLOQUEA: algo."]
    )
    cliente = FakeClient()
    graph.nodo_consideraciones(estado, cfg, cliente)
    user = cliente.llamadas[0][1]
    assert user.count("=== SALIDA ANTERIOR ===") == 1
    secs = llm.leer_secciones(user)
    assert "- BLOQUEA: algo." in secs["ERRORES"] and "INSTRUCCION" in secs


def test_rehacer_por_el_grafo_envia_la_salida_anterior(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    primera = g.get_state(h).values["consideraciones"]
    g.invoke(Command(resume={"accion": "rehacer_consideraciones", "instruccion": "Más breve."}), h, durability="sync")
    secs = llm.leer_secciones([u for n, u in cliente.llamadas if n == "consideraciones"][1])
    assert json.loads(secs["SALIDA ANTERIOR"]) == primera and secs["INSTRUCCION"] == "Más breve."


class ClienteConGuionDeCaso:
    def __init__(self, *guion: str):
        self.base, self.guion, self.n = FakeClient(), list(guion), 0

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo != "caso_concreto":
            return salida, meta
        paso = self.guion[min(self.n, len(self.guion) - 1)]
        self.n += 1
        if paso == "sin_marcador":
            for p in salida.parrafos:
                p.texto = re.sub(r" Esto se apoya en la \[\[CITA:\w+\]\]\.", "", p.texto)
        elif paso == "transcribe":
            salida.parrafos[0].texto += f" Según la Corte, «{llm.CITAS_FAKE['c1'][1]}»."
        elif paso == "conclusion_repetida":
            salida.parrafos[-1].texto += " " + salida.conclusion
        elif paso == "sin_plazo":
            salida.parrafos = [p for p in salida.parrafos if not p.texto.startswith("Frente a las órdenes")]
        return salida, meta


def _estado_para_caso(cfg, tmp_path, decision: dict | None = None) -> dict:
    base = _estado_en_verificacion(cfg, tmp_path)
    return {
        **base,
        "decisiones": [{**(decision or DECISION), "fecha": "2026-11-04"}],
        "intentos": {**base["intentos"], "caso_concreto": 0},
        "errores": [],
    }


def _bloqueantes_caso(v: dict) -> list[str]:
    return [m for m in v["alertas"]["caso_concreto"] if m.startswith("BLOQUEA:")]


@pytest.mark.parametrize(
    "paso, regla",
    [
        ("sin_marcador", "Ningún párrafo del caso concreto contiene un marcador de una cita verificada"),
        ("transcribe", "reproduce el texto de la cita c1"),
        ("conclusion_repetida", "La conclusión repite el último párrafo"),
    ],
)
def test_caso_concreto_bloquea_cada_regla_nueva_y_reintenta_con_la_regla(cfg, tmp_path, paso, regla):
    cliente = ClienteConGuionDeCaso(paso, "valido")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    casos = [llm.leer_secciones(u) for n, u in cliente.llamadas if n == "caso_concreto"]
    assert len(casos) == 2
    assert "ERRORES" not in casos[0] and "SALIDA ANTERIOR" not in casos[0]
    assert regla in casos[1]["ERRORES"] and casos[1]["ERRORES"].startswith("- BLOQUEA:")
    previa = json.loads(casos[1]["SALIDA ANTERIOR"])
    assert previa["conclusion"] and previa["parrafos"]
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == 2 and v["errores"] == [] and g.get_state(h).next == ()
    assert not _bloqueantes_caso(v)


def test_caso_concreto_sin_marcador_la_salida_anterior_no_trae_marcadores(cfg, tmp_path):
    cliente = ClienteConGuionDeCaso("sin_marcador", "valido")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    segunda = llm.leer_secciones([u for n, u in cliente.llamadas if n == "caso_concreto"][1])
    assert "[[CITA:" not in segunda["SALIDA ANTERIOR"]
    assert "[[CITA:c1]]" in segunda["ERRORES"]
    assert "[[CITA:" in " ".join(p["texto"] for p in g.get_state(h).values["caso"]["parrafos"])


def test_nodos_directos_con_guion_de_caso_sin_marcador_transcrita_repetida_valida(cfg, tmp_path):
    cfg = cfg.model_copy(update={"max_intentos": 4})
    estado = _estado_para_caso(cfg, tmp_path)
    cliente = ClienteConGuionDeCaso("sin_marcador", "transcribe", "conclusion_repetida", "valido")
    errores_por_intento = []
    while True:
        estado.update(graph.nodo_caso_concreto(estado, cfg, cliente))
        estado.update(graph.nodo_validar_caso(estado, cfg))
        errores_por_intento.append(list(estado["errores"]))
        if not estado["errores"] or estado["intentos"]["caso_concreto"] >= cfg.max_intentos:
            break
    assert estado["intentos"]["caso_concreto"] == 4 and len(errores_por_intento) == 4
    assert len(errores_por_intento[0]) == 1 and "Ningún párrafo del caso concreto" in errores_por_intento[0][0]
    assert len(errores_por_intento[1]) == 1 and "reproduce el texto de la cita c1" in errores_por_intento[1][0]
    assert len(errores_por_intento[2]) == 1 and "repite el último párrafo" in errores_por_intento[2][0]
    assert errores_por_intento[3] == []
    assert not [m for m in estado["alertas"]["caso_concreto"] if m.startswith("BLOQUEA:")]


def test_caso_concreto_sin_marcador_agota_los_intentos_y_deja_el_bloqueo_visible(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path, cliente=ClienteConGuionDeCaso("sin_marcador"))
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == cfg.max_intentos
    assert any("Ningún párrafo del caso concreto" in m for m in _bloqueantes_caso(v))
    assert any("Se agotaron" in m for m in v["alertas"]["caso_concreto"])
    assert v["errores"] and g.get_state(h).next == ()
    assert set(v["salidas"])


class VerificadorRechazaTodo:
    def __call__(self, propuestas, cfg, dataset):
        return [
            CitaVerificada(
                id=c.id, sentencia_original=c.sentencia, texto_citado=c.texto_citado, reparo_ids=c.reparo_ids,
                estado="rechazada", motivos=["El pasaje no se localizó en la sentencia."],
            )
            for c in propuestas
        ]


def test_caso_concreto_sin_citas_utilizables_solo_alerta_y_no_gasta_reintentos(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(citas_real, "verificar_citas", VerificadorRechazaTodo())
    cliente = ClienteConGuionDeCaso("valido")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == 1 and v["errores"] == []
    assert any(m.startswith("ALERTA:") and "ninguna cita verificada utilizable" in m for m in v["alertas"]["caso_concreto"])
    assert not _bloqueantes_caso(v)
    assert any(m.startswith("BLOQUEA:") for m in v["alertas"]["consideraciones"])


def test_modo_sin_relatoria_acepta_marcadores_de_citas_en_alerta(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(citas_real, "verificar_citas", VerificadorSoloAlerta())
    g, h, _ = arrancar(cfg, tmp_path)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert {c["estado"] for c in v["citas"]} == {"alerta"}
    assert v["intentos"]["caso_concreto"] == 1 and v["errores"] == []
    assert not _bloqueantes_caso(v)
    assert "[[CITA:" in " ".join(p["texto"] for p in v["caso"]["parrafos"])


def test_con_relatoria_un_marcador_de_cita_en_alerta_no_basta(cfg_relatoria, tmp_path):
    estado = _estado_para_caso(cfg_relatoria, tmp_path)
    estado["citas"] = [{**c, "estado": "alerta" if c["id"] == "c1" else "ok"} for c in estado["citas"]]
    estado["caso"] = CasoConcretoLLM(
        problema_juridico="Corresponde al Despacho determinar si procede el amparo solicitado.",
        parrafos=[{"reparo_ids": ["R1"], "texto": "Argumento con [[CITA:c1]]."}],
        conclusion="El Despacho considera que debe revocar el fallo y amparar los derechos.",
    ).model_dump(mode="json")
    mensajes = graph.nodo_validar_caso(estado, cfg_relatoria)["alertas"]["caso_concreto"]
    regla = [m for m in mensajes if "Ningún párrafo del caso concreto" in m]
    assert len(regla) == 1 and regla[0].startswith("BLOQUEA:")
    assert "[[CITA:c2]]" in regla[0] and "[[CITA:c1]]" not in regla[0]


def test_nodo_validar_caso_bloquea_un_marcador_de_cita_sin_cerrar(cfg, tmp_path):
    estado = _estado_para_caso(cfg, tmp_path)
    estado["caso"] = CasoConcretoLLM(
        problema_juridico="Corresponde al Despacho determinar si procede el amparo solicitado.",
        parrafos=[{"reparo_ids": ["R1"], "texto": "Argumento con [[CITA:c1]] y con [CITA:c2."}],
        conclusion="El Despacho considera que debe revocar el fallo y amparar los derechos.",
    ).model_dump(mode="json")
    salida = graph.nodo_validar_caso(estado, cfg)
    rotos = [m for m in salida["alertas"]["caso_concreto"] if "Marcador de cita mal formado" in m]
    assert len(rotos) == 1 and rotos[0].startswith("BLOQUEA:") and "[CITA:c2" in rotos[0]
    assert rotos[0] in salida["errores"]


def _caso_fake_validado(cfg, tmp_path):
    g, h, cliente = arrancar(cfg, tmp_path)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    return g.get_state(h).values, cliente


def test_el_fake_cumple_las_reglas_nuevas_con_citas_en_alerta(cfg, tmp_path):
    v, _ = _caso_fake_validado(cfg, tmp_path)
    assert v["intentos"]["caso_concreto"] == 1
    assert not _bloqueantes_caso(v)
    assert not [m for m in v["alertas"]["caso_concreto"] if "plazo" in m or "marcador" in m or "comillas" in m]


def test_el_fake_cumple_las_reglas_nuevas_con_citas_ok(cfg_relatoria, tmp_path):
    v, _ = _caso_fake_validado(cfg_relatoria, tmp_path)
    assert {c["estado"] for c in v["citas"]} == {"ok"}
    assert v["intentos"]["caso_concreto"] == 1
    assert not _bloqueantes_caso(v)
    assert not [m for m in v["alertas"]["caso_concreto"] if "plazo" in m or "marcador" in m or "comillas" in m]


def test_sin_el_plazo_en_el_caso_solo_alerta_y_no_reintenta(cfg, tmp_path):
    cliente = ClienteConGuionDeCaso("sin_plazo")
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == 1 and v["errores"] == []
    alertas = [m for m in v["alertas"]["caso_concreto"] if "plazo" in m]
    assert len(alertas) == 1 and alertas[0].startswith("ALERTA:") and "48 horas hábiles" in alertas[0]


def test_caso_concreto_recibe_el_texto_renderizado_de_las_ordenes(cfg, tmp_path):
    ordenes = llm.leer_secciones(_user_caso(cfg, tmp_path))["ORDENES"]
    assert ordenes.startswith("- ORDENAR a Entidad Prestadora Uno")
    assert "dentro de las cuarenta y ocho (48) horas hábiles siguientes a la notificación de esta providencia" in ordenes
    assert "autorice el procedimiento ordenado por el médico tratante" in ordenes
    for ajeno in ("REVOCAR", "AMPARAR", "NOTIFICAR", "REMITIR"):
        assert ajeno not in ordenes


def test_ordenes_renderizadas_incluyen_literales_prevenir_y_numerales_libres(cfg, tmp_path):
    decision = {
        **DECISION,
        "ordenes": [{**DECISION["ordenes"][0], "literales": ["Entregar el insumo", "Informar al despacho"]}],
        "prevenir": ["la Secretaría de Salud"],
        "numerales_libres": ["ADVERTIR a la entidad que el incumplimiento acarrea desacato."],
    }
    estado = _estado_para_caso(cfg, tmp_path, decision)
    cliente = FakeClient()
    graph.nodo_caso_concreto(estado, cfg, cliente)
    ordenes = llm.leer_secciones(cliente.llamadas[0][1])["ORDENES"]
    assert "a. Entregar el insumo" in ordenes and "b. Informar al despacho" in ordenes
    assert "PREVENIR a la Secretaría de Salud" in ordenes and "desacato" in ordenes


def test_sin_ordenes_la_seccion_lo_dice(cfg, tmp_path):
    estado = _estado_para_caso(cfg, tmp_path, {**DECISION, "ordenes": []})
    cliente = FakeClient()
    graph.nodo_caso_concreto(estado, cfg, cliente)
    assert llm.leer_secciones(cliente.llamadas[0][1])["ORDENES"] == "Ninguna"


def test_el_juez_puede_citar_entre_comillas_su_propio_eje(cfg, tmp_path):
    class ClienteQueCitaElEje(ClienteConGuionDeCaso):
        def estructurado(self, nodo, system, user, schema, c):
            salida, meta = super().estructurado(nodo, system, user, schema, c)
            if nodo == "caso_concreto":
                salida.parrafos[0].texto += f" Para el Despacho, «{DECISION['eje']}»."
            return salida, meta

    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteQueCitaElEje("valido"))
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == 1 and not _bloqueantes_caso(v)


def test_se_puede_citar_entre_comillas_el_texto_renderizado_de_las_ordenes(cfg, tmp_path):
    frase = "dentro de las cuarenta y ocho (48) horas hábiles siguientes a la notificación de esta providencia"

    class ClienteQueCitaLaOrden(ClienteConGuionDeCaso):
        def estructurado(self, nodo, system, user, schema, c):
            salida, meta = super().estructurado(nodo, system, user, schema, c)
            if nodo == "caso_concreto":
                salida.parrafos[0].texto += f" La orden se cumplirá «{frase}»."
            return salida, meta

    g, h, _ = arrancar(cfg, tmp_path, cliente=ClienteQueCitaLaOrden("valido"))
    g.invoke(Command(resume=DECISION), h, durability="sync")
    v = g.get_state(h).values
    assert v["intentos"]["caso_concreto"] == 1 and not _bloqueantes_caso(v)


_VERIFICAR_REAL = citas_real.verificar_citas
DATASET_CERCANO = {
    "T-200/22": {"sentencia": "T-200/22", "magistrado_a": "José Fernando Reyes Cuartas", "fecha_sentencia": "2022-06-06T00:00:00.000"}
}


class VerificadorConMotivos:
    def __init__(self, estado: str, motivos: list[str]):
        self.estado, self.motivos = estado, motivos

    def __call__(self, propuestas, cfg, dataset):
        return [
            CitaVerificada(
                id=c.id, sentencia_original=c.sentencia, texto_citado=c.texto_citado, reparo_ids=c.reparo_ids,
                estado=self.estado, motivos=list(self.motivos),
            )
            for c in propuestas
        ]


def test_mensaje_de_cita_rechazada_une_los_motivos_sin_puntuacion_doble(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(citas_real, "verificar_citas", VerificadorConMotivos("rechazada", ["Primero.", "Segundo."]))
    estado = _estado_en_verificacion(cfg, tmp_path)
    mensajes = graph.nodo_verificar_consideraciones(estado, cfg)["alertas"]["consideraciones"]
    m = next(m for m in mensajes if m.startswith("BLOQUEA:") and "La cita c1" in m)
    assert m.endswith("fue rechazada: Primero. Segundo. Regla de oro: cambia la cita, nunca la tesis.")
    assert ".;" not in m and ".." not in m


def test_mensaje_de_cita_en_alerta_une_los_motivos_sin_puntuacion_doble(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(citas_real, "verificar_citas", VerificadorConMotivos("alerta", ["Primero.", "Segundo."]))
    estado = _estado_en_verificacion(cfg, tmp_path)
    mensajes = graph.nodo_verificar_consideraciones(estado, cfg)["alertas"]["consideraciones"]
    m = next(m for m in mensajes if m.startswith("ALERTA:") and "La cita c1" in m)
    assert m.endswith("requiere revisión: Primero. Segundo.")


def test_mensaje_de_cita_sin_motivos_dice_sin_detalle(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(citas_real, "verificar_citas", VerificadorConMotivos("rechazada", []))
    estado = _estado_en_verificacion(cfg, tmp_path)
    mensajes = graph.nodo_verificar_consideraciones(estado, cfg)["alertas"]["consideraciones"]
    m = next(m for m in mensajes if m.startswith("BLOQUEA:") and "La cita c1" in m)
    assert "fue rechazada: sin detalle. Regla de oro" in m


class ClienteQueCopiaElPasajeCercano:
    def __init__(self):
        self.base, self.n, self.errores = FakeClient(), 0, []

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo != "consideraciones":
            return salida, meta
        self.n += 1
        previos = {"c1": NEAR_77, "c2": NEAR_79}
        errores = llm.leer_secciones(user).get("ERRORES", "")
        self.errores.append(errores)
        for c in salida.citas:
            c.sentencia = "T-200 de 2022"
            copiado = re.search(rf"Cita {c.id}\b.*?dice textualmente: «(.+?)»", errores, re.S)
            c.texto_citado = copiado.group(1) if copiado else previos[c.id]
        return salida, meta


@pytest.fixture
def cfg_relatoria_real(tmp_path, monkeypatch) -> Config:
    cfg = Config(
        llm=LLMConfig(proveedor="fake"), verificar_relatoria=True, cache_dir=str(tmp_path / "cache"), min_palabras_cita=25
    )
    destino = cfg.cache_path() / "relatoria"
    destino.mkdir(parents=True)
    (destino / "T-200-22.htm").write_bytes(_pagina("T-200-22", CUERPO_CERCANO))
    monkeypatch.setattr(citas_real, "verificar_citas", _VERIFICAR_REAL)
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda c: DATASET_CERCANO)
    return cfg


def test_citas_near_miss_reciben_el_pasaje_en_el_reintento_lo_copian_y_pasan(cfg_relatoria_real, tmp_path):
    cliente = ClienteQueCopiaElPasajeCercano()
    g, h, _ = arrancar(cfg_relatoria_real, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert cliente.n == 2 and cliente.errores[0] == ""
    reintento = cliente.errores[1]
    assert f"dice textualmente: «{S_GRAVE}»" in reintento and f"dice textualmente: «{S_INMINENTE}»" in reintento
    assert reintento.count("cópielo sin ningún cambio y con al menos 25 palabras") == 2
    assert "Cita c1" in reintento and "Cita c2" in reintento and "se exigen al menos 2" in reintento
    assert v["intentos"]["consideraciones"] == 2 and v["errores"] == []
    assert [c["estado"] for c in v["citas"]] == ["ok", "ok"]
    assert [c["texto_citado"] for c in v["citas"]] == [S_GRAVE, S_INMINENTE]
    assert not [m for m in v["alertas"]["consideraciones"] if m.startswith("BLOQUEA:")]
    assert g.get_state(h).next == ("decision",)


def test_cita_en_alerta_sigue_sin_contar_como_ok_aunque_tenga_pasaje_cercano(cfg_relatoria_real, tmp_path):
    cliente = ClienteQueCopiaElPasajeCercano()
    g, h, _ = arrancar(cfg_relatoria_real.model_copy(update={"max_intentos": 1}), tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert [c["estado"] for c in v["citas"]] == ["alerta", "alerta"]
    assert all(c["pasaje_cercano"] for c in v["citas"])
    assert v["errores"] and any("se exigen al menos 2" in m for m in v["alertas"]["consideraciones"] if m.startswith("BLOQUEA:"))


def test_relatoria_inaccesible_no_gasta_reintentos_y_deja_las_citas_para_revisar(cfg_relatoria_real, tmp_path, monkeypatch):
    (cfg_relatoria_real.cache_path() / "relatoria" / "T-200-22.htm").unlink()
    monkeypatch.setattr(citas_real, "_bajar_pagina", lambda url: (None, "HTTP 403"))
    cliente = ClienteQueCopiaElPasajeCercano()
    g, h, _ = arrancar(cfg_relatoria_real, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert cliente.n == 1 and v["intentos"]["consideraciones"] == 1
    assert v["errores"] == []
    assert [c["estado"] for c in v["citas"]] == ["alerta", "alerta"]
    assert [c["relatoria"] for c in v["citas"]] == ["inaccesible", "inaccesible"]
    mensajes = v["alertas"]["consideraciones"]
    assert not [m for m in mensajes if m.startswith("BLOQUEA:")]
    assert any(m.startswith("ALERTA:") and "no respondió desde el servidor" in m for m in mensajes)
    (minimo,) = [m for m in mensajes if "se exigen al menos 2" in m]
    assert "el mínimo no se cumple" in minimo and "c1 (T-200 de 2022), c2 (T-200 de 2022)" in minimo
    assert "no repite la redacción" in minimo and "antes de firmar" in minimo
    assert not any("no se encontró" in m.lower() for m in mensajes)
    assert g.get_state(h).next == ("decision",)


def test_pagina_200_que_no_es_la_providencia_no_repite_la_llamada_y_deja_las_citas_para_revisar(
    cfg_relatoria_real, tmp_path, monkeypatch
):
    (cfg_relatoria_real.cache_path() / "relatoria" / "T-200-22.htm").unlink()
    bloqueo = b"<html><body>" + b"Su acceso ha sido bloqueado por el proxy institucional. " * 600 + b"</body></html>"
    monkeypatch.setattr(citas_real, "_bajar_pagina", lambda url: (bloqueo, ""))
    cliente = ClienteQueCopiaElPasajeCercano()
    g, h, _ = arrancar(cfg_relatoria_real, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert cliente.n == 1 and v["intentos"]["consideraciones"] == 1 and v["errores"] == []
    assert [c["estado"] for c in v["citas"]] == ["alerta", "alerta"]
    assert [c["relatoria"] for c in v["citas"]] == ["inaccesible", "inaccesible"]
    mensajes = v["alertas"]["consideraciones"]
    assert not [m for m in mensajes if m.startswith("BLOQUEA:") or "fue rechazada" in m]
    assert any(m.startswith("ALERTA:") and "no es la providencia T-200/22" in m for m in mensajes)
    assert g.get_state(h).next == ("decision",)


def test_relatoria_aun_no_publicada_si_reintenta_porque_otra_sentencia_si_puede_verificarse(
    cfg_relatoria_real, tmp_path, monkeypatch
):
    (cfg_relatoria_real.cache_path() / "relatoria" / "T-200-22.htm").unlink()
    shell = b'<!DOCTYPE html><html data-beasties-container><body><app-root></app-root></body></html>'
    monkeypatch.setattr(citas_real, "_bajar_pagina", lambda url: (shell, ""))
    cfg = cfg_relatoria_real.model_copy(update={"max_intentos": 2})
    cliente = ClienteQueCopiaElPasajeCercano()
    g, h, _ = arrancar(cfg, tmp_path, cliente=cliente)
    v = g.get_state(h).values
    assert cliente.n == 2 and v["errores"]
    assert [c["relatoria"] for c in v["citas"]] == ["no_publicada", "no_publicada"]
    assert any(m.startswith("BLOQUEA:") for m in v["alertas"]["consideraciones"])


def test_cita_rechazada_con_pasaje_cercano_aparece_una_sola_vez_en_los_errores(cfg_relatoria_real, tmp_path):
    estado = _estado_en_verificacion(cfg_relatoria_real, tmp_path)
    cons = ConsideracionesLLM.model_validate(estado["consideraciones"])
    corta = "La tutela es un mecanismo residual y subsidiario de protección constitucional."
    for c, texto in zip(cons.citas, (corta, NEAR_77)):
        c.sentencia, c.texto_citado = "T-200 de 2022", texto
    salida = graph.nodo_verificar_consideraciones({**estado, "consideraciones": cons.model_dump(mode="json")}, cfg_relatoria_real)
    errores = "\n".join(salida["errores"])
    assert [c["estado"] for c in salida["citas"]] == ["rechazada", "alerta"]
    assert errores.count(f"{S_CORTA} {S_SIGUE}") == 1 and errores.count(S_GRAVE) == 1
    assert errores.count("ratio decidendi") == 1 and "Regla de las citas:" not in errores
    assert any(e.startswith("BLOQUEA:") and "La cita c1" in e and "fue rechazada" in e for e in salida["errores"])
    assert any("Cita c1" in e and "Cita c2" in e and "se exigen al menos 2" in e for e in salida["errores"])


def test_cita_rechazada_conserva_su_detalle_completo_si_el_minimo_no_bloquea(cfg_relatoria_real, tmp_path):
    """Con el mínimo cubierto la rechazada ya no es un error bloqueante (#281): queda como alerta para el juez con el mismo detalle."""
    estado = _estado_en_verificacion(cfg_relatoria_real, tmp_path)
    cons = ConsideracionesLLM.model_validate(estado["consideraciones"])
    corta = "La tutela es un mecanismo residual y subsidiario de protección constitucional."
    cons.citas[0].sentencia, cons.citas[0].texto_citado = "T-200 de 2022", corta
    cons.citas[1].sentencia, cons.citas[1].texto_citado = "T-200 de 2022", S_GRAVE
    flexible = cfg_relatoria_real.model_copy(update={"min_citas_ok": 1})
    salida = graph.nodo_verificar_consideraciones({**estado, "consideraciones": cons.model_dump(mode="json")}, flexible)
    assert salida["errores"] == []
    (rechazo,) = [m for m in salida["alertas"]["consideraciones"] if "La cita c1" in m and "no se pudo respaldar" in m]
    assert rechazo.startswith("ALERTA: ") and f"dice textualmente: «{S_CORTA} {S_SIGUE}»" in rechazo and "ratio decidendi" in rechazo
    assert not any("se exigen al menos" in m for m in salida["alertas"]["consideraciones"])


# --- Nodo apoderados ---


def ingesta_con_abogada() -> Ingesta:
    ing = ingesta_sintetica()
    ing.metadatos.accionadas = [EPS]
    contestacion = _doc("1a", 3, "contestacion", "005RespuestaEntidadUno.pdf", [CONTESTACION_CON_ABOGADA, PODER, certificado()])
    contestacion.paginas[2].ruido = True
    ing.documentos[2] = contestacion
    return ing


def arrancar_con_abogada(cfg, tmp_path, cliente=None):
    cliente = cliente or FakeClient()
    g = graph.construir(cfg, cliente, InMemorySaver())
    h = hilo()
    g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_con_abogada()), h, durability="sync")
    return g, h, cliente


def test_apoderados_identifica_a_la_abogada_y_la_corrida_sigue(cfg, tmp_path):
    g, h, cliente = arrancar_con_abogada(cfg, tmp_path)
    assert g.get_state(h).next == ("decision",)
    v = g.get_state(h).values
    ident = Identificacion.model_validate(v["apoderados"])
    [ap] = ident.apoderados
    assert (ap.nombre, ap.parte, ap.cedula, ap.tarjeta) == (ABOGADA, EPS, CC_ABOGADA_PLANA, "287415")
    assert [p.cadena.estado for p in ap.poderes] == ["confirmada"]
    assert ident.ingesta_sha == apoderados.huella_ingesta(ingesta_con_abogada())
    assert v["alertas"]["apoderados"] == ident.alertas == []
    assert v["bitacora"][1]["nodo"] == "apoderados" and v["bitacora"][1]["prompt_id"].startswith("apoderados@")
    usuarios = dict(cliente.llamadas)
    assert "CÁMARA DE COMERCIO" not in usuarios["apertura"]
    assert f"[p. 3] {ingest.ETIQUETA_CERTIFICADO}\nCÁMARA DE COMERCIO" in usuarios["apoderados"]
    assert json.loads(llm.leer_secciones(usuarios["apoderados"])["METADATOS"])["accionadas"] == [EPS]
    contestacion = v["apertura"]["contestaciones"][0]["texto"]
    assert "la doctora Andrea Paola Giraldo Montoya" in contestacion


def test_apoderados_no_se_repite_con_la_misma_ingesta(cfg, tmp_path):
    g, h, cliente = arrancar_con_abogada(cfg, tmp_path)
    antes = g.get_state(h).values["apoderados"]
    g.invoke(Command(resume={"accion": "rehacer_apertura", "instruccion": "Más breve."}), h, durability="sync")
    assert [n for n, _ in cliente.llamadas].count("apoderados") == 1
    assert g.get_state(h).values["apoderados"] == antes

    estado = {**g.get_state(h).values}
    nuevo = FakeClient()
    assert graph.nodo_apoderados(estado, cfg, nuevo) == {} and nuevo.llamadas == []
    estado["apoderados"] = {**antes, "ingesta_sha": "otra"}
    assert graph.nodo_apoderados(estado, cfg, nuevo)["apoderados"]["ingesta_sha"] == antes["ingesta_sha"]
    assert [n for n, _ in nuevo.llamadas] == ["apoderados"]


def test_apoderados_se_rehace_si_cambian_las_partes_con_la_misma_ingesta(cfg, tmp_path):
    g, h, _ = arrancar_con_abogada(cfg, tmp_path)
    estado = {**g.get_state(h).values}
    antes = Identificacion.model_validate(estado["apoderados"])
    assert antes.metadatos_sha == apoderados.huella_partes(Metadatos.model_validate(estado["metadatos"]))
    assert [a.rol_parte for a in antes.apoderados] == ["accionada"]

    # Un campo que no es de partes no cambia nada.
    nuevo = FakeClient()
    otro = {**estado, "metadatos": {**estado["metadatos"], "derechos_invocados": ["salud", "vida digna"]}}
    assert graph.nodo_apoderados(otro, cfg, nuevo) == {} and nuevo.llamadas == []

    # rehacer_apertura corrigió las partes: la EPS era vinculada, no accionada.
    corregido = {**estado, "metadatos": {**estado["metadatos"], "accionadas": [], "vinculadas": [EPS]}}
    salida = graph.nodo_apoderados(corregido, cfg, nuevo)
    assert [n for n, _ in nuevo.llamadas] == ["apoderados"]
    despues = Identificacion.model_validate(salida["apoderados"])
    assert [a.rol_parte for a in despues.apoderados] == ["vinculada"]
    assert despues.metadatos_sha != antes.metadatos_sha and despues.ingesta_sha == antes.ingesta_sha


def test_apoderados_desactivado_no_llama_al_modelo(cfg, tmp_path):
    cfg = cfg.model_copy(update={"apoderados": ApoderadosConfig(activo=False)})
    g, h, cliente = arrancar_con_abogada(cfg, tmp_path)
    v = g.get_state(h).values
    assert "apoderados" not in [n for n, _ in cliente.llamadas]
    assert v["apoderados"] is None and "apoderados" not in v["alertas"]
    assert g.get_state(h).next == ("decision",)


def test_error_del_modelo_en_apoderados_deja_alerta_y_la_corrida_sigue(cfg, tmp_path):
    caido = ClienteCaido(FakeClient(), "apoderados")
    g, h, _ = arrancar_con_abogada(cfg, tmp_path, cliente=caido)
    assert g.get_state(h).next == ("decision",)
    v = g.get_state(h).values
    assert v["apoderados"]["apoderados"] == [] and v["apoderados"]["ingesta_sha"] == ""
    assert v["alertas"]["apoderados"] == v["apoderados"]["alertas"] == [apoderados.ALERTA_FALLA]
    assert [b["nodo"] for b in v["bitacora"]] == ["apertura", "consideraciones"]
    assert "apoderados" not in v["intentos"]
    assert pendientes(g, h)[0]["alertas"]["apoderados"] == [apoderados.ALERTA_FALLA]

    caido.activo = False
    g.invoke(Command(resume={"accion": "rehacer_apertura", "instruccion": "Revise de nuevo."}), h, durability="sync")
    v = g.get_state(h).values
    assert [a["nombre"] for a in v["apoderados"]["apoderados"]] == [ABOGADA]
    assert v["alertas"]["apoderados"] == [] and v["intentos"]["apoderados"] == 1


def test_error_en_la_verificacion_deja_alerta_sin_cedulas_en_el_registro(cfg, tmp_path, monkeypatch, caplog):
    def falla(propuesta, ing, md):
        raise ValueError(f"dato roto {CC_ABOGADA}")

    monkeypatch.setattr(apoderados, "verificar", falla)
    with caplog.at_level("INFO", logger="tutela2"):
        g, h, _ = arrancar_con_abogada(cfg, tmp_path)
    v = g.get_state(h).values
    assert v["alertas"]["apoderados"] == [apoderados.ALERTA_FALLA_VERIFICACION]
    assert g.get_state(h).next == ("decision",)
    assert "ValueError" in caplog.text and CC_ABOGADA not in caplog.text and CC_ABOGADA_PLANA not in caplog.text


def test_eventos_de_apoderados_van_en_apertura_y_sin_cedulas(cfg, tmp_path):
    g, h, _ = arrancar_con_abogada(cfg, tmp_path)
    estado = {**g.get_state(h).values, "apoderados": None}
    buffer = eventos.Buffer()
    token = eventos.activar(buffer)
    try:
        salida = graph.nodo_apoderados(estado, cfg, FakeClient())
    finally:
        eventos.desactivar(token)
    lista, _ = buffer.leer(0)
    assert lista and {e["etapa"] for e in lista} == {"apertura"}
    assert [e["tipo"] for e in lista] == ["lee", "lee", "escribe", "verifica"]
    assert lista[-1]["texto"] == "Apoderados: 1 identificado, 1 con poder hallado; 1 parte sin abogado."
    volcado = json.dumps(lista, ensure_ascii=False)
    assert CC_ABOGADA not in volcado and CC_ABOGADA_PLANA not in volcado
    assert salida["apoderados"]["apoderados"][0]["cedula"] == CC_ABOGADA_PLANA


def test_tope_de_paginas_para_apoderados_deja_alerta(cfg, tmp_path):
    cfg = cfg.model_copy(update={"apoderados": ApoderadosConfig(max_chars=600)})
    g, h, cliente = arrancar_con_abogada(cfg, tmp_path)
    v = g.get_state(h).values
    assert any(a.startswith("ALERTA: Identificación de apoderados") for a in v["alertas"]["apoderados"])
    assert len(llm.leer_secciones(dict(cliente.llamadas)["apoderados"])["DOCUMENTOS"]) <= 600


def test_la_identificacion_se_copia_al_registro_del_caso_y_se_renueva(cfg, tmp_path):
    from tutela2 import registro_apoderados

    caso_dir = tmp_path / "caso-1"
    caso_dir.mkdir()
    caido = ClienteCaido(FakeClient(), "apoderados")
    g, h, _ = arrancar_con_abogada(cfg, tmp_path, cliente=caido)
    reg = registro_apoderados.leer(caso_dir)
    assert reg.identificacion is not None and reg.identificacion.alertas == [apoderados.ALERTA_FALLA]

    caido.activo = False
    g.invoke(Command(resume={"accion": "rehacer_apertura", "instruccion": "Otra vez."}), h, durability="sync")
    reg = registro_apoderados.leer(caso_dir)
    assert reg.identificacion == Identificacion.model_validate(g.get_state(h).values["apoderados"])
    assert [a.nombre for a in reg.identificacion.apoderados] == [ABOGADA]


def test_un_registro_que_no_se_puede_escribir_no_detiene_la_corrida(cfg, tmp_path, monkeypatch, caplog):
    from tutela2 import registro_apoderados

    (tmp_path / "caso-1").mkdir()

    def falla(caso_dir, ident):
        raise OSError("disco lleno")

    monkeypatch.setattr(registro_apoderados, "espejar", falla)
    with caplog.at_level("WARNING", logger="tutela2"):
        g, h, _ = arrancar_con_abogada(cfg, tmp_path)
    assert g.get_state(h).next == ("decision",)
    assert g.get_state(h).values["apoderados"]["apoderados"]
    assert "no se pudo copiar la identificación" in caplog.text


# --- El dataset de sentencias se comprueba antes de pagar la redacción ---


def _cfg_pagada(tmp_path) -> Config:
    return Config(llm=LLMConfig(proveedor="anthropic"), verificar_relatoria=False, cache_dir=str(tmp_path / "cache"))


def _sin_dataset(monkeypatch, llamadas: list):
    def cargar(cfg):
        llamadas.append(cfg)
        raise citas_real.ErrorDataset(citas_real.MENSAJE_SIN_DATASET)

    monkeypatch.setattr(citas_real, "cargar_dataset", cargar)


def test_sin_dataset_la_redaccion_falla_antes_de_la_primera_llamada_al_modelo(tmp_path, monkeypatch):
    llamadas: list = []
    _sin_dataset(monkeypatch, llamadas)
    cfg = _cfg_pagada(tmp_path)
    cliente = FakeClient()
    g = graph.construir(cfg, cliente, InMemorySaver())
    with pytest.raises(citas_real.ErrorDataset) as e:
        g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica()), hilo(), durability="sync")
    assert str(e.value) == citas_real.MENSAJE_SIN_DATASET and "«Continuar»" in str(e.value)
    assert cliente.llamadas == [] and len(llamadas) == 1
    assert g.get_state(hilo()).next == ("apertura",)


def test_al_volver_el_dataset_continuar_retoma_la_redaccion_desde_el_mismo_paso(tmp_path, monkeypatch):
    llamadas: list = []
    _sin_dataset(monkeypatch, llamadas)
    cfg = _cfg_pagada(tmp_path)
    cliente = FakeClient()
    g = graph.construir(cfg, cliente, InMemorySaver())
    with pytest.raises(citas_real.ErrorDataset):
        g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica()), hilo(), durability="sync")
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda c: {})
    out = g.invoke(None, hilo(), durability="sync")
    assert out["__interrupt__"] and [n for n, _ in cliente.llamadas][:1] == ["apertura"]


def test_rehacer_las_consideraciones_tampoco_paga_si_el_dataset_desaparecio(tmp_path, monkeypatch):
    cfg = _cfg_pagada(tmp_path)
    g, h, cliente = arrancar(cfg, tmp_path)
    antes = len(cliente.llamadas)
    _sin_dataset(monkeypatch, [])
    with pytest.raises(citas_real.ErrorDataset):
        g.invoke(Command(resume={"accion": "rehacer_consideraciones", "instruccion": "Más breve."}), h, durability="sync")
    assert len(cliente.llamadas) == antes


def test_con_una_copia_reciente_pero_danada_la_redaccion_falla_antes_de_pagar_y_continuar_la_vuelve_a_descargar(tmp_path, monkeypatch):
    cfg = _cfg_pagada(tmp_path)
    ruta = cfg.cache_path() / "cc_sentencias.csv"
    ruta.write_bytes(b"proceso,expediente_tipo\nfoo")
    descargas: list = []

    def sin_red(url):
        descargas.append(url)
        raise OSError("sin red")

    monkeypatch.setattr(citas_real, "cargar_dataset", cargar_dataset_real)
    monkeypatch.setattr(citas_real, "_descargar_dataset", sin_red)
    cliente = FakeClient()
    g = graph.construir(cfg, cliente, InMemorySaver())
    with pytest.raises(citas_real.ErrorDataset) as e:
        g.invoke(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica()), hilo(), durability="sync")
    assert str(e.value) == citas_real.MENSAJE_DATASET_ILEGIBLE and cliente.llamadas == [] and len(descargas) == 1
    assert g.get_state(hilo()).next == ("apertura",)
    monkeypatch.setattr(citas_real, "_descargar_dataset", lambda url: csv_bytes())
    out = g.invoke(None, hilo(), durability="sync")
    assert out["__interrupt__"] and [n for n, _ in cliente.llamadas][:1] == ["apertura"]
    assert citas_real.dataset_vigente(cfg)


def test_con_dataset_vigente_no_se_vuelve_a_cargar_antes_de_cada_paso_pagado(tmp_path, monkeypatch):
    cfg = _cfg_pagada(tmp_path)
    cache = cfg.cache_path()
    (cache / "cc_sentencias.csv").write_bytes(csv_bytes())
    cargas: list = []
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda c: cargas.append(c) or {})
    cliente = FakeClient()
    estado = graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica())
    graph.nodo_apertura(estado, cfg, cliente)
    assert cargas == [] and len(cliente.llamadas) == 1


def test_el_proveedor_falso_no_comprueba_el_dataset_porque_no_paga_nada(tmp_path, monkeypatch):
    llamadas: list = []
    _sin_dataset(monkeypatch, llamadas)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False, cache_dir=str(tmp_path / "cache"))
    graph.nodo_apertura(graph.estado_inicial(tmp_path / "caso-1", cfg, ingesta_sintetica()), cfg, FakeClient())
    assert llamadas == []
