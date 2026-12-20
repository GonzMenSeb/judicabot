"""El proceso de redacción no presenta como terminado un caso defectuoso ni se atasca con texto externo (JUDI-33).

#107 reglas de calidad agotadas, #104 caracteres de control, #30 errores bloqueantes en la redacción y #54 disposición de los reparos.
"""

from __future__ import annotations

import json
import re
import threading

import pytest
from docx import Document
from fastapi.testclient import TestClient
from test_graph import DECISION, FALLO_DOCX, ClienteConGuionDeCaso, ClienteCorrupto, Verificador, ingesta_sintetica
from rendimiento import escalar

from tutela2 import api, decision_vista, graph, ingest, jev, llm, render, server
from tutela2 import citas as citas_real
from tutela2.config import Config, LLMConfig
from tutela2.llm import FakeClient, leer_secciones
from tutela2.models import Decision, LlamadaIA, Metadatos, Pagina

CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())


@pytest.fixture
def caso(tmp_path, monkeypatch):
    carpeta = tmp_path / "caso-integridad"
    (carpeta / "insumos").mkdir(parents=True)
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    (carpeta / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
    return carpeta


def con_cliente(monkeypatch, cliente):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
    return cliente


def textos(ruta) -> str:
    doc = Document(ruta)
    celdas = [c.text for t in doc.tables for fila in t.rows for c in fila.cells]
    return "\n".join([p.text for p in doc.paragraphs] + celdas)


def llamadas(cliente, nodo: str) -> list[str]:
    return [u for n, u in cliente.llamadas if n == nodo]


class ClienteConVeneno:
    """Un modelo cuya salida trae un carácter de control en un campo de un nodo."""

    def __init__(self, nodo: str, campo: str, veneno: str):
        self.base, self.nodo, self.campo, self.veneno = FakeClient(), nodo, campo, veneno

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == self.nodo:
            setattr(salida, self.campo, getattr(salida, self.campo) + self.veneno)
        return salida, meta


class ClienteQueCorrigeElCasoAlRehacer(ClienteConGuionDeCaso):
    """Falla el caso concreto (sin marcador de cita) hasta que se le pide rehacerlo; entonces responde bien."""

    def __init__(self):
        super().__init__("sin_marcador")

    def corregir(self) -> None:
        self.guion, self.n = ["valido"], 0


# --- #104: un carácter de control en un texto externo no rompe los .docx ni deja el caso atascado -------------------------------


@pytest.mark.parametrize(
    "nodo, campo, veneno",
    [
        ("consideraciones", "procedibilidad", "\x07"),
        ("apertura", "antecedentes_hechos", "\x0b\x07\x00\x0c"),
        ("caso_concreto", "conclusion", "\x00\x1b\x0b"),
    ],
)
def test_un_caracter_de_control_en_la_salida_del_modelo_no_detiene_el_caso(caso, monkeypatch, nodo, campo, veneno):
    con_cliente(monkeypatch, ClienteConVeneno(nodo, campo, veneno))
    api.nuevo(caso)

    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    previo = caso / "salidas" / "trabajo" / "previo.docx"
    assert previo.is_file() and not CONTROL.search(textos(previo))

    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    fallo = caso / "salidas" / FALLO_DOCX
    assert fallo.is_file() and not CONTROL.search(textos(fallo))
    estado = json.dumps(api.estado(caso)["resumen"], ensure_ascii=False)
    assert not CONTROL.search(estado.replace("\\n", "").replace("\\t", "")) and not re.search(r"\\u00(0[0-8bcBC]|1[0-9a-fA-F])", estado)


def test_un_texto_envenenado_que_ya_quedo_en_el_hilo_deja_de_atascar_el_caso(caso, monkeypatch):
    """Los casos que se atascaron antes de este arreglo traen el carácter de control guardado en su checkpoint."""
    con_cliente(monkeypatch, FakeClient())
    api.nuevo(caso)
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    with api._grafo(caso, cfg) as (g, hilo):
        valores = g.get_state(hilo).values
        envenenada = {**valores["consideraciones"], "procedibilidad": valores["consideraciones"]["procedibilidad"] + "\x07"}
        g.update_state(hilo, {"consideraciones": envenenada}, as_node="verificar_consideraciones")
        g.invoke(None, hilo, durability="sync")
        assert "\x07" in g.get_state(hilo).values["consideraciones"]["procedibilidad"]

    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert not CONTROL.search(textos(caso / "salidas" / FALLO_DOCX))


def test_el_escritor_de_docx_no_se_rompe_con_controles_en_alertas_ni_en_la_bitacora(tmp_path):
    """Defensa en profundidad: lo que llegue a un .docx sin pasar por los modelos tampoco lo rompe."""
    envenenada = LlamadaIA.model_construct(
        nodo="jev", intento=1, proveedor="jev", modelo_pedido="jev-latest", modelo_efectivo="jev\x00-latest\x01",
        prompt_id="p", sha256_instrucciones="a" * 64, sha256_entrada="b" * 64, sha256_salida="c" * 64, fecha="2026-11-01T00:00:00+00:00",
        error="Jev respondió \x1f\x8b basura\x0b",
    ).model_dump(mode="json")
    estado = {
        "ingesta": ingesta_sintetica().model_dump(mode="json"),
        "alertas": {"apertura": ["ALERTA: Jev falló: \x00cuerpo\x07 binario"]},
        "errores": ["BLOQUEA: algo \x1b raro"],
        "bitacora": [envenenada],
    }
    cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
    informe = render.render_informe(estado, cfg, tmp_path / "informe.docx")
    texto = textos(informe)
    assert "Jev falló: cuerpo binario" in texto and "algo  raro" in texto
    assert not CONTROL.search(texto)


def test_el_nombre_del_modelo_que_devuelve_jev_se_limpia_al_leer_su_respuesta():
    crudo = json.dumps({"model": "jev\x00-latest\x01", "answers": {}, "usage": {}}).encode()
    resp = jev._interpretar(crudo)
    assert resp.modelo == "jev-latest"
    llamada = jev.llamada_ia("nodo", {}, {}, resp)
    assert llamada["modelo_efectivo"] == "jev-latest"
    assert LlamadaIA.model_validate({**llamada, "error": "falló \x07"}).error == "falló "


def test_el_texto_extraido_de_un_pdf_se_limpia_al_leer_y_conserva_saltos_y_tabuladores():
    assert Pagina(n=1, texto="Línea uno\x07\n\tLínea\x00 dos\x0b").texto == "Línea uno\n\tLínea dos"
    assert Metadatos(accionante="Marta\x07 Ejemplo", accionadas=["EPS\x00"]).accionadas == ["EPS"]
    assert Metadatos.model_validate({"accionante": "Marta\x07 Ejemplo"}).accionante == "Marta Ejemplo"


def test_continuar_regenera_el_borrador_previo_que_falta_en_vez_de_declararlo_listo(caso, monkeypatch):
    con_cliente(monkeypatch, FakeClient())
    api.nuevo(caso)
    assert api.iniciar(caso)["estado"] == "esperando_decision"
    previo = caso / "salidas" / "trabajo" / "previo.docx"
    previo.unlink()

    r = api.continuar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision", r["error"]
    assert previo.is_file()
    assert "trabajo/previo.docx" in r["salidas"]


# --- #107: las reglas de calidad agotadas no se presentan como un caso terminado sin más ----------------------------------------


def test_una_apertura_con_intentos_agotados_queda_registrada_como_regla_sin_cumplir(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, ClienteCorrupto(FakeClient(), veces=99))
    api.nuevo(caso)
    r = api.iniciar(caso)
    assert r["ok"] and r["estado"] == "esperando_decision"
    pendientes = r["resumen"]["reglas_sin_cumplir"]
    assert list(pendientes) == ["apertura"]
    assert pendientes["apertura"] and all(m.startswith("BLOQUEA:") for m in pendientes["apertura"])
    assert len(llamadas(cliente, "apertura")) == 3
    # Sigue ahí al volver a leer el caso, aunque el validador de la siguiente etapa ya limpió ``errores``.
    leido = api.estado(caso)
    assert leido["resumen"]["errores"] == [] and leido["resumen"]["reglas_sin_cumplir"] == pendientes


def test_un_caso_concreto_con_intentos_agotados_no_se_presenta_como_listo_y_no_gasta_llamadas_de_mas(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, ClienteQueCorrigeElCasoAlRehacer())
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.decidir(caso, DECISION)
    assert r["ok"] and r["estado"] == "terminado"
    pendientes = r["resumen"]["reglas_sin_cumplir"]
    assert list(pendientes) == ["caso_concreto"] and any("Ningún párrafo del caso concreto" in m for m in pendientes["caso_concreto"])
    assert (caso / "salidas" / FALLO_DOCX).is_file()
    gastadas = len(llamadas(cliente, "caso_concreto"))
    assert gastadas == 3

    # Mirar, reanudar o volver a pedir el estado nunca vuelve a llamar al proveedor por su cuenta.
    api.estado(caso)
    api.continuar(caso)
    api.estado(caso)
    assert len(llamadas(cliente, "caso_concreto")) == gastadas


def test_rehacer_el_caso_concreto_envia_el_caso_anterior_y_las_reglas_y_deja_el_caso_sin_pendientes(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, ClienteQueCorrigeElCasoAlRehacer())
    api.nuevo(caso)
    api.iniciar(caso)
    api.decidir(caso, DECISION)
    antes = (caso / "salidas" / FALLO_DOCX).read_bytes()
    cliente.corregir()

    r = api.rehacer_caso_concreto(caso)
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    assert r["resumen"]["reglas_sin_cumplir"] == {}
    nuevas = llamadas(cliente, "caso_concreto")[3:]
    assert len(nuevas) == 1
    secciones = leer_secciones(nuevas[0])
    assert json.loads(secciones["SALIDA ANTERIOR"])["parrafos"]
    assert secciones["ERRORES"].startswith("- BLOQUEA: Ningún párrafo del caso concreto")
    assert (caso / "salidas" / FALLO_DOCX).read_bytes() != antes
    assert api.estado(caso)["resumen"]["reglas_sin_cumplir"] == {}
    assert r["resumen"]["decision"]["accion"] == "decidir"


def test_rehacer_el_caso_concreto_vuelve_a_agotarse_y_sigue_marcado_si_el_modelo_no_corrige(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, ClienteQueCorrigeElCasoAlRehacer())
    api.nuevo(caso)
    api.iniciar(caso)
    api.decidir(caso, DECISION)
    r = api.rehacer_caso_concreto(caso)
    assert r["ok"] and r["estado"] == "terminado"
    assert list(r["resumen"]["reglas_sin_cumplir"]) == ["caso_concreto"]
    assert len(llamadas(cliente, "caso_concreto")) == 6


def test_rehacer_el_caso_concreto_solo_si_hay_un_fallo_con_reglas_sin_cumplir(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, FakeClient())
    assert api.rehacer_caso_concreto(caso)["estado"] == "sin_iniciar"
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.rehacer_caso_concreto(caso)
    assert not r["ok"] and r["estado"] == "esperando_decision" and "fallo ya generado" in r["error"]

    api.decidir(caso, DECISION)
    n = len(cliente.llamadas)
    r = api.rehacer_caso_concreto(caso)
    assert not r["ok"] and r["estado"] == "terminado" and "no tiene reglas de calidad sin cumplir" in r["error"]
    assert len(cliente.llamadas) == n


def test_la_ruta_run_rehace_el_caso_concreto_como_una_ejecucion_con_seguimiento(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, ClienteQueCorrigeElCasoAlRehacer())
    monkeypatch.setenv("CASOS_DIR", str(caso.parent))
    monkeypatch.setattr(server, "JOBS", {})
    fin = threading.Event()
    ejecutar = server._ejecutar

    def notificar_fin(*args):
        try:
            ejecutar(*args)
        finally:
            fin.set()

    monkeypatch.setattr(server, "_ejecutar", notificar_fin)
    api.nuevo(caso)
    api.iniciar(caso)
    api.decidir(caso, DECISION)
    cliente.corregir()
    http = TestClient(server.app, base_url="http://127.0.0.1")
    url = f"/api/casos/{caso.name}"

    r = http.post(f"{url}/run", json={"cmd": "rehacer_caso"})
    assert r.status_code == 200, r.text
    assert fin.wait(timeout=escalar(20))
    trabajo = http.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert trabajo["estado"] == "terminado", trabajo["error"]
    assert trabajo["cmd"] == "rehacer_caso"
    assert http.get(f"{url}/estado").json()["resumen"]["reglas_sin_cumplir"] == {}


# --- #30: al rehacer, el modelo recibe los errores bloqueantes que quedaron sin resolver ----------------------------------------


class ClienteConMarcadorRoto:
    """Consideraciones con un marcador de cita que no existe, hasta que se le avisa de corregirlo."""

    def __init__(self, corregido: bool = False):
        self.base, self.corregido = FakeClient(), corregido

    @property
    def llamadas(self):
        return self.base.llamadas

    def estructurado(self, nodo, system, user, schema, cfg):
        salida, meta = self.base.estructurado(nodo, system, user, schema, cfg)
        if nodo == "consideraciones" and not self.corregido:
            salida.bloques[0].texto += " Ver [[CITA:zz]]."
        return salida, meta


def test_al_rehacer_las_consideraciones_el_modelo_recibe_los_errores_que_quedaron_sin_resolver(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, ClienteConMarcadorRoto())
    api.nuevo(caso)
    r = api.iniciar(caso)
    assert r["estado"] == "esperando_decision" and list(r["resumen"]["reglas_sin_cumplir"]) == ["consideraciones"]
    antes = llamadas(cliente, "consideraciones")
    assert len(antes) == 2
    cliente.corregido = True

    r = api.decidir(caso, {"accion": "rehacer_consideraciones", "instruccion": "Quite la cita que no existe."})
    assert r["estado"] == "esperando_decision"
    rehecha = leer_secciones(llamadas(cliente, "consideraciones")[2])
    assert "[[CITA:zz]] no corresponde a ninguna cita" in rehecha["ERRORES"] and rehecha["ERRORES"].startswith("- BLOQUEA:")
    assert rehecha["INSTRUCCION"] == "Quite la cita que no existe."
    assert "SALIDA ANTERIOR" in rehecha
    assert r["resumen"]["reglas_sin_cumplir"] == {}


def test_al_rehacer_la_apertura_el_modelo_recibe_los_errores_que_quedaron_sin_resolver(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, ClienteCorrupto(FakeClient(), veces=3))
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.decidir(caso, {"accion": "rehacer_apertura", "instruccion": "Copie las citas literales del expediente."})
    assert r["estado"] == "esperando_decision"
    rehecha = leer_secciones(llamadas(cliente, "apertura")[3])
    assert "la cita literal" in rehecha["ERRORES"] and rehecha["INSTRUCCION"].startswith("Copie")
    assert r["resumen"]["reglas_sin_cumplir"] == {}


def test_al_rehacer_sin_reglas_pendientes_no_se_agrega_la_seccion_de_errores(caso, monkeypatch):
    cliente = con_cliente(monkeypatch, FakeClient())
    api.nuevo(caso)
    api.iniciar(caso)
    api.decidir(caso, {"accion": "rehacer_consideraciones", "instruccion": "Más breve."})
    assert "ERRORES" not in leer_secciones(llamadas(cliente, "consideraciones")[1])


def test_las_reglas_sin_cumplir_son_los_bloqueantes_de_cada_nodo_y_nada_mas():
    alertas = {
        "ingesta": ["BLOQUEA: no es de un nodo de redacción"],
        "apertura": ["ALERTA: algo menor", "BLOQUEA: uno", "BLOQUEA: uno"],
        "consideraciones": ["ALERTA: solo alertas"],
        "caso_concreto": ["BLOQUEA: dos"],
    }
    assert graph.reglas_sin_cumplir(alertas) == {"apertura": ["BLOQUEA: uno", "BLOQUEA: uno"], "caso_concreto": ["BLOQUEA: dos"]}
    assert graph.reglas_sin_cumplir(None) == {} and graph.reglas_sin_cumplir({}) == {}


# --- #54: la disposición de los reparos no contradice el sentido de la decisión sin avisar ----------------------------------------


def decision(resultado: str, *disposiciones: str, **extra) -> Decision:
    return Decision.model_validate(
        {
            "accion": "decidir", "resultado": resultado, "sustitutiva": "AMPARAR" if resultado != "CONFIRMAR" else None, "eje": "Porque sí.",
            "decidido_por": "Juez Real", "ordenes": [{"destinatario": "la EPS", "conducta": "autorice"}] if resultado != "CONFIRMAR" else [],
            "por_reparo": [{"reparo_id": f"R{i}", "disposicion": d} for i, d in enumerate(disposiciones, 1)], **extra,
        }
    )


def test_confirmar_con_reparos_acogidos_avisa_sin_bloquear():
    d = decision("CONFIRMAR", "ACOGE", "DESESTIMA", "ACOGE_PARCIAL")
    avisos = d.advertencias()
    assert len(avisos) == 1 and avisos[0].startswith("Con «Confirmar» la impugnación no prospera")
    assert "los reparos R1 y R3 están acogidos" in avisos[0] and "prosperan" in avisos[0]
    assert d.errores() == []
    uno = decision("CONFIRMAR", "ACOGE").advertencias()
    assert "el reparo R1 está acogido" in uno[0] and "prospera" in uno[0]


def test_revocar_con_todos_los_reparos_desestimados_avisa_y_lo_demas_no():
    d = decision("REVOCAR", "DESESTIMA", "DESESTIMA")
    assert d.advertencias()[0].startswith("Con «Revocar» la impugnación prospera") and "ninguno prospera" in d.advertencias()[0]
    assert "el único reparo (R1) está desestimado" in decision("REVOCAR", "DESESTIMA").advertencias()[0]
    assert decision("CONFIRMAR", "DESESTIMA", "ABSORBIDO").advertencias() == []
    assert decision("REVOCAR", "ACOGE", "DESESTIMA").advertencias() == []
    assert decision("MODIFICAR", "ACOGE").advertencias() == []
    assert decision("CONFIRMAR").advertencias() == []


def test_la_vista_previa_muestra_el_aviso_en_advertencias_y_no_como_error():
    vista = decision_vista.decision_vista(
        {"accion": "decidir", "resultado": "CONFIRMAR", "eje": "Porque sí.", "decidido_por": "Juez Real",
         "por_reparo": [{"reparo_id": "R1", "disposicion": "ACOGE", "nota": ""}]},
        Metadatos(),
    )
    assert [a["campo"] for a in vista["advertencias"]] == ["por_reparo"]
    assert vista["faltantes"] == [] and vista["errores"] == []
    assert decision_vista.faltantes_de({"accion": "decidir", "resultado": "CONFIRMAR", "eje": "Porque sí.", "decidido_por": "Juez Real",
                                       "por_reparo": [{"reparo_id": "R1", "disposicion": "ACOGE"}]}) == []


def test_el_fallo_enviado_con_un_reparo_acogido_al_confirmar_se_genera_y_deja_el_aviso_entre_los_pendientes(caso, monkeypatch):
    con_cliente(monkeypatch, FakeClient())
    api.nuevo(caso)
    api.iniciar(caso)
    r = api.decidir(caso, {"accion": "decidir", "resultado": "CONFIRMAR", "eje": "La decisión se ajusta a derecho.", "decidido_por": "Juez Real",
                           "por_reparo": [{"reparo_id": "R1", "disposicion": "ACOGE"}]})
    assert r["ok"] and r["estado"] == "terminado", r["error"]
    informe = textos(caso / "salidas" / "trabajo" / "informe_verificacion.docx")
    assert "Con «Confirmar» la impugnación no prospera" in informe
