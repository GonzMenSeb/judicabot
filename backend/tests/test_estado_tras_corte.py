"""Un corte del proceso en cualquier punto no deja un caso «terminado» sin decisión (#263).

LangGraph guarda lo que devuelve un nodo (``put_writes``) y, en otra transacción, el checkpoint del paso siguiente (``put``).
Si el proceso muere entre las dos, ``get_state`` no trae ``next`` y se ve igual que un grafo que llegó a su fin. Estas pruebas
graban un recorrido completo (``iniciar`` y ``decidir``) y fotografían la carpeta del caso justo antes y justo después de cada
escritura del checkpointer: cada fotografía es, byte por byte, lo que un SIGKILL en ese instante deja (SQLite confirma cada
transacción entera o ninguna). Los cortes reales con SIGKILL, en un proceso hijo, están en ``test_reinicio_interrumpido``.
"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.sqlite import SqliteSaver
from test_graph import DECISION, Verificador, ingesta_sintetica
from rendimiento import escalar

from tutela2 import api, ingest, llm, resumen_caso, salidas, server, termino
from tutela2 import citas as citas_real
from tutela2.config import Config, LLMConfig
from tutela2.esquemas import Termino
from tutela2.llm import FakeClient

TODOS_LOS_NODOS = {
    "apertura", "validar_apertura", "apoderados", "consideraciones", "verificar_consideraciones",
    "decision", "restaurar_decision", "caso_concreto", "validar_caso", "ensamblar",
}
FINAL_ESPERADO = {"iniciar": "esperando_decision", "decidir": "terminado", "corregir": "esperando_decision", "descartar": "esperando_decision"}
CORRECCION = {"accion": "rehacer_consideraciones", "instruccion": "Aclare la procedibilidad: el a quo declaró improcedente."}


class ClienteQueFalla(FakeClient):
    def estructurado(self, nodo, *args):
        raise llm.ErrorLLM(f"Fallo sintético en {nodo}.")


class ClienteContado(FakeClient):
    def __init__(self):
        super().__init__()
        self.nodos: list[str] = []

    def estructurado(self, nodo, system, user, schema, cfg):
        self.nodos.append(nodo)
        return super().estructurado(nodo, system, user, schema, cfg)


class ClienteProhibido(FakeClient):
    def estructurado(self, nodo, *args):
        pytest.fail(f"No debe llamar al modelo ({nodo}).")


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setattr(citas_real, "cargar_dataset", lambda cfg: {})
    monkeypatch.setattr(citas_real, "verificar_citas", Verificador())
    monkeypatch.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)


@dataclass(frozen=True)
class Punto:
    fase: str
    etiqueta: str
    carpeta: Path


@dataclass(frozen=True)
class Recorrido:
    puntos: list[Punto]
    final: Path
    salidas: frozenset[str]


def _fotografiar(caso: Path, destino: Path) -> None:
    shutil.copytree(caso, destino, ignore=shutil.ignore_patterns("hilo.sqlite*", ".resumen*"))
    origen, copia = sqlite3.connect(caso / "hilo.sqlite"), sqlite3.connect(destino / "hilo.sqlite")
    try:
        origen.backup(copia)
    finally:
        copia.close()
        origen.close()


def _copiar(origen: Path, destino: Path) -> Path:
    shutil.copytree(origen, destino)
    return destino


def _grabar_recorrido(tmp_path_factory) -> Recorrido:
    raiz = tmp_path_factory.mktemp("corte")
    puntos: list[Punto] = []
    candado = threading.Lock()
    activo: dict = {"caso": raiz / "caso-recorrido", "fase": "iniciar", "cuenta": 0}

    def tomar(etiqueta: str) -> None:
        carpeta = raiz / etiqueta.replace("/", "_")
        _fotografiar(activo["caso"], carpeta)
        puntos.append(Punto(activo["fase"], etiqueta, carpeta))

    def grabar(metodo: str):
        original = getattr(SqliteSaver, metodo)

        def escritura(self, *args, **kwargs):
            with candado:
                if activo["fase"] is None:
                    return original(self, *args, **kwargs)
                activo["cuenta"] += 1
                n = activo["cuenta"]
                tomar(f"{activo['fase']}/{n:02d}-{metodo}-antes")
                resultado = original(self, *args, **kwargs)
                tomar(f"{activo['fase']}/{n:02d}-{metodo}-despues")
                return resultado

        return escritura

    def en_fase(caso: Path, fase: str | None) -> None:
        activo.update(caso=caso, fase=fase, cuenta=0)

    caso = activo["caso"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(citas_real, "cargar_dataset", lambda cfg: {})
        mp.setattr(citas_real, "verificar_citas", Verificador())
        mp.setattr(ingest, "ingerir", lambda d, c: ingesta_sintetica(), raising=False)
        mp.setattr(llm, "cliente_para", lambda cfg: ClienteContado())
        (caso / "insumos").mkdir(parents=True)
        cfg = Config(llm=LLMConfig(proveedor="fake"), verificar_relatoria=False)
        (caso / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
        assert api.nuevo(caso)["estado"] == "revision"
        mp.setattr(SqliteSaver, "put", grabar("put"))
        mp.setattr(SqliteSaver, "put_writes", grabar("put_writes"))
        assert api.iniciar(caso)["estado"] == "esperando_decision"
        tras_iniciar = _copiar(caso, raiz / "tras-iniciar")

        en_fase(_copiar(tras_iniciar, raiz / "caso-corregir"), "corregir")
        assert api.decidir(activo["caso"], CORRECCION)["estado"] == "esperando_decision"

        descartar = _copiar(tras_iniciar, raiz / "caso-descartar")
        en_fase(descartar, None)
        mp.setattr(llm, "cliente_para", lambda cfg: ClienteQueFalla())
        assert not api.decidir(descartar, CORRECCION)["ok"]
        fallida = api.estado(descartar)
        assert fallida["estado"] == "error" and fallida["correccion_descartable"]
        mp.setattr(llm, "cliente_para", lambda cfg: ClienteContado())
        en_fase(descartar, "descartar")
        assert api.descartar_correccion(descartar, fallida["correccion_descartable"])["estado"] == "esperando_decision"

        en_fase(caso, "decidir")
        terminado = api.decidir(caso, DECISION)
        assert terminado["estado"] == "terminado", terminado["error"]
    final = _copiar(caso, raiz / "final")
    return Recorrido(puntos, final, frozenset(terminado["salidas"]))


INTENTOS_DEL_RECORRIDO = 4


@pytest.fixture(scope="module")
def recorrido(tmp_path_factory) -> Recorrido:
    """LangGraph lanza el ``put_writes`` de cada nodo y el ``put`` del checkpoint siguiente en hilos de fondo sin ordenarlos entre
    sí: con la máquina cargada el segundo gana la carrera y ese nodo no deja su hueco en el recorrido. Se vuelve a grabar, hasta
    ``INTENTOS_DEL_RECORRIDO`` veces, mientras falte algún nodo; la prueba de cobertura sigue exigiéndolos todos."""
    for _ in range(INTENTOS_DEL_RECORRIDO):
        grabado = _grabar_recorrido(tmp_path_factory)
        if TODOS_LOS_NODOS <= {nombre for p in grabado.puntos for nombre in _tareas_sin_cerrar(p.carpeta)}:
            break
    return grabado


def _tareas_sin_cerrar(carpeta: Path) -> list[str]:
    """Los pasos cuyo resultado ya está guardado sin que el checkpoint siguiente lo haya cerrado."""
    with api._grafo_de_lectura(carpeta) as (g, hilo):
        snap = g.get_state(hilo)
    return [t.name for t in snap.tasks] if not snap.next else []


def _decision_json_valida(carpeta: Path) -> bool:
    return api._decision_guardada(carpeta) is not None


def _violaciones(e: dict, carpeta: Path) -> list[str]:
    """Lo que un estado «terminado» no puede dejar de tener; vacío si el estado no es «terminado»."""
    if e["estado"] != "terminado":
        return []
    faltas = []
    if not _decision_json_valida(carpeta):
        faltas.append("sin decision.json válido")
    if not salidas.hay_fallo(e["salidas"]):
        faltas.append("sin el .docx del fallo")
    if set(e["resumen"]["salidas"]) - set(e["salidas"]):
        faltas.append("faltan salidas que el historial registra")
    if (e["resumen"]["decision"] or {}).get("accion") != "decidir":
        faltas.append("el historial no registra una decisión")
    if _tareas_sin_cerrar(carpeta) not in ([], ["ensamblar"]):
        faltas.append("un paso quedó sin cerrar")
    return faltas


def _tras_consideraciones(recorrido: Recorrido) -> Punto:
    return next(
        p for p in recorrido.puntos if p.fase == "iniciar" and p.etiqueta.endswith("put_writes-despues") and _tareas_sin_cerrar(p.carpeta) == ["consideraciones"]
    )


@pytest.mark.serie
def test_el_recorrido_grabado_cubre_cada_nodo_en_el_hueco_entre_el_resultado_y_el_checkpoint(recorrido):
    en_el_hueco = {nombre for p in recorrido.puntos for nombre in _tareas_sin_cerrar(p.carpeta)}
    assert TODOS_LOS_NODOS <= en_el_hueco, TODOS_LOS_NODOS - en_el_hueco
    assert {p.fase for p in recorrido.puntos} == set(FINAL_ESPERADO)
    assert len(recorrido.puntos) >= 70


def test_un_corte_en_cada_escritura_del_checkpoint_nunca_afirma_un_fallo_sin_decision(recorrido):
    mal = []
    for p in recorrido.puntos:
        e = api.estado(p.carpeta)
        if faltas := _violaciones(e, p.carpeta):
            mal.append(f"{p.etiqueta}: terminado {faltas}")
        if p.fase != "decidir" and e["estado"] not in ("revision", "error", "esperando_decision"):
            mal.append(f"{p.etiqueta}: {e['estado']} cuando el caso aún no tiene la decisión que decide")
        if p.fase == "decidir" and e["estado"] == "terminado" and not _decision_json_valida(p.carpeta):
            mal.append(f"{p.etiqueta}: terminado sin decision.json")
        if e["estado"] == "error" and (e.get("salidas_incompletas") or "«Continuar»" not in e["error"] or e["ok"] is not False):
            mal.append(f"{p.etiqueta}: error sin «Continuar»: {e['error']}")
    assert not mal, "\n".join(mal)


def test_un_paso_cuyo_resultado_se_guardo_sin_cerrarse_se_ve_como_interrumpido_y_no_como_terminado(recorrido):
    e = api.estado(_tras_consideraciones(recorrido).carpeta)
    assert e["estado"] == "error" and e["ok"] is False
    assert e["error"] == "El proceso quedó a medias al terminar las consideraciones. Use «Continuar» para reanudarlo."
    assert e["resumen"]["consideraciones"] is not None and e["resumen"]["decision"] is None and e["resumen"]["caso_concreto"] is None
    assert not salidas.hay_fallo(e["salidas"])


def test_continuar_desde_cada_corte_llega_al_mismo_final_sin_repetir_lo_ya_guardado(recorrido, tmp_path, monkeypatch):
    mal = []
    for i, p in enumerate(recorrido.puntos):
        if api.estado(p.carpeta)["estado"] != "error":
            continue
        carpeta = _copiar(p.carpeta, tmp_path / f"c{i}")
        guardados = set(_tareas_sin_cerrar(carpeta))
        cliente = ClienteContado()
        monkeypatch.setattr(llm, "cliente_para", lambda cfg: cliente)
        r = api.continuar(carpeta)
        esperado = FINAL_ESPERADO[p.fase]
        if r["estado"] != esperado or not r["ok"]:
            mal.append(f"{p.etiqueta}: continuar dejó {r['estado']} ({r['error']})")
            continue
        if repetidos := guardados & set(cliente.nodos):
            mal.append(f"{p.etiqueta}: volvió a pagar {sorted(repetidos)} que ya estaban guardados")
        if p.fase == "decidir" and (set(r["salidas"]) != recorrido.salidas or not _decision_json_valida(carpeta)):
            mal.append(f"{p.etiqueta}: el final difiere del recorrido sin cortes")
        if _violaciones(api.estado(carpeta), carpeta):
            mal.append(f"{p.etiqueta}: el final no cumple lo exigido a un caso terminado")
    assert not mal, "\n".join(mal)


def test_el_hueco_tras_ensamblar_ya_tiene_decision_y_archivos_y_es_un_fallo_terminado_que_se_puede_regenerar(recorrido, tmp_path, monkeypatch):
    p = next(p for p in recorrido.puntos if p.fase == "decidir" and _tareas_sin_cerrar(p.carpeta) == ["ensamblar"])
    e = api.estado(p.carpeta)
    assert e["estado"] == "terminado" and not _violaciones(e, p.carpeta)
    carpeta = _copiar(p.carpeta, tmp_path / "ensamblado")
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: ClienteProhibido())
    r = api.regenerar_fallo(carpeta)
    assert r["ok"] and r["estado"] == "terminado", r["error"]


def _caso_en_lista(raiz: Path, nombre: str, origen: Path) -> Path:
    destino = _copiar(origen, raiz / nombre)
    termino.guardar_termino(destino, Termino(inicio="2026-01-05", dias=20, unidad="habiles"))
    return destino


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("CASOS_DIR", str(tmp_path / "casos"))
    monkeypatch.delenv("JUDICABOT_PASSWORD", raising=False)
    server.JOBS.clear()
    (tmp_path / "casos").mkdir()
    yield TestClient(server.app, base_url="http://127.0.0.1"), tmp_path / "casos"
    server.JOBS.clear()


def _esperar_trabajos(timeout: float = 180) -> None:
    fin = time.monotonic() + escalar(timeout)
    while any(j["estado"] == "corriendo" for j in server.JOBS.values()):
        assert time.monotonic() < fin, "los trabajos no terminaron"
        time.sleep(0.1)


def test_varios_casos_cortados_a_la_vez_siguen_vencidos_y_se_reanudan_todos_con_continuar(recorrido, http, monkeypatch):
    cliente, casos = http
    ids = {}
    for i, p in enumerate(recorrido.puntos):
        ids[f"c{i:02d}"] = (p, _caso_en_lista(casos, f"c{i:02d}", p.carpeta))
    lista = {c["id"]: c for c in cliente.get("/api/casos").json()}
    assert set(lista) == set(ids)
    mal, a_reanudar = [], []
    for nombre, (p, carpeta) in ids.items():
        e = cliente.get(f"/api/casos/{nombre}/estado").json()
        fila = lista[nombre]
        if fila["estado"] != e["estado"]:
            mal.append(f"{p.etiqueta}: la lista dice {fila['estado']} y el estado {e['estado']}")
        if e["estado"] == "terminado":
            if _violaciones(e, carpeta) or fila["dias_restantes"] is not None:
                mal.append(f"{p.etiqueta}: terminado con {_violaciones(e, carpeta)} y plazo {fila['dias_restantes']}")
            continue
        if fila["dias_restantes"] is None or fila["dias_restantes"] >= 0 or fila["siguiente_paso"] == "Ver el fallo":
            mal.append(f"{p.etiqueta}: {e['estado']} dejó de contar en Vencidos u ofrece ver el fallo ({fila['dias_restantes']}, {fila['siguiente_paso']})")
        if e["estado"] == "error":
            a_reanudar.append(nombre)
    assert not mal, "\n".join(mal)
    assert len(a_reanudar) >= 40

    monkeypatch.setattr(llm, "cliente_para", lambda cfg: ClienteContado())
    for nombre in a_reanudar:
        r = cliente.post(f"/api/casos/{nombre}/run", json={"cmd": "continuar"})
        assert r.status_code == 200, (nombre, r.text)
    _esperar_trabajos()
    assert all(j["estado"] == "terminado" for j in server.JOBS.values()), [j["error"] for j in server.JOBS.values() if j["error"]]
    despues = {c["id"]: c for c in cliente.get("/api/casos").json()}
    for nombre in a_reanudar:
        p, carpeta = ids[nombre]
        esperado = FINAL_ESPERADO[p.fase]
        assert despues[nombre]["estado"] == esperado, (p.etiqueta, despues[nombre]["estado"])
        assert not _violaciones(api.estado(carpeta), carpeta)


def _sha(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def _huella_de_salidas(carpeta: Path) -> dict[str, str]:
    raiz = salidas.raiz(carpeta)
    return {rel: _sha(raiz / rel) for rel in salidas.listar(carpeta)}


def _sin_decision(recorrido: Recorrido, tmp_path: Path) -> dict[str, Path]:
    """Los tres casos en los que no hay una decisión que respalde un fallo: cortado tras las consideraciones, esperando y con la decisión borrada."""
    esperando = next(p for p in reversed(recorrido.puntos) if p.fase == "iniciar" and api.estado(p.carpeta)["estado"] == "esperando_decision")
    borrada = _copiar(recorrido.final, tmp_path / "decision-borrada")
    (borrada / "decision.json").unlink()
    return {
        "cortado tras las consideraciones": _copiar(_tras_consideraciones(recorrido).carpeta, tmp_path / "cortado"),
        "esperando la decisión": _copiar(esperando.carpeta, tmp_path / "esperando"),
        "decision.json borrado": borrada,
    }


@pytest.mark.parametrize("cmd,api_fn", [("regenerar_fallo", "regenerar_fallo"), ("rehacer_caso", "rehacer_caso_concreto")])
def test_regenerar_o_rehacer_sin_decision_se_rechaza_con_409_y_no_toca_ni_el_hilo_ni_las_salidas(recorrido, http, tmp_path, monkeypatch, cmd, api_fn):
    cliente, casos = http
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: ClienteProhibido())
    for descripcion, origen in _sin_decision(recorrido, tmp_path).items():
        carpeta = _copiar(origen, casos / "caso-a")
        antes = (_huella_de_salidas(carpeta), _sha(carpeta / "hilo.sqlite"))
        r = cliente.post("/api/casos/caso-a/run", json={"cmd": cmd})
        assert r.status_code == 409, (descripcion, r.text)
        detalle = r.json()["detail"]
        assert detalle["codigo"] == "caso_cambiado" and detalle["estado"] in ("error", "esperando_decision"), descripcion
        assert detalle["mensaje"].startswith("El caso ya cambió: "), descripcion
        assert not any(p in detalle["mensaje"] for p in ("estado:", "pestaña Ejecutar", "tutela2 continuar")), descripcion
        directo = getattr(api, api_fn)(carpeta)
        assert directo["ok"] is False and directo["estado"] == detalle["estado"], descripcion
        assert (_huella_de_salidas(carpeta), _sha(carpeta / "hilo.sqlite")) == antes, descripcion
        assert server.JOBS == {}, descripcion
        shutil.rmtree(carpeta)


def test_los_mensajes_de_rechazo_dicen_que_falta_y_como_seguir(recorrido, tmp_path):
    casos = _sin_decision(recorrido, tmp_path)
    cortado = api.cambio_del_caso(casos["cortado tras las consideraciones"], "regenerar_fallo")
    assert cortado["mensaje"] == (
        "El caso ya cambió: este caso todavía no tiene un fallo generado, así que no hay un fallo que regenerar. No se hizo nada. "
        "El proceso quedó a medias al terminar las consideraciones. Use «Continuar» para reanudarlo."
    )
    borrada = api.cambio_del_caso(casos["decision.json borrado"], "rehacer_caso")
    assert borrada["estado"] == "error" and api.SIN_DECISION in borrada["mensaje"]
    assert "no hay un caso concreto que rehacer. No se hizo nada." in borrada["mensaje"]
    esperando = api.cambio_del_caso(casos["esperando la decisión"], "regenerar_fallo")
    assert esperando["mensaje"] == "El caso ya cambió: solo se puede regenerar el fallo de un caso que ya lo tiene, y este caso ya no lo tiene."


def test_un_historial_terminado_sin_decision_guardada_no_es_terminado_y_continuar_no_lo_cambia(recorrido, tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "cliente_para", lambda cfg: ClienteProhibido())
    carpeta = _copiar(recorrido.final, tmp_path / "terminado")
    assert api.estado(carpeta)["estado"] == "terminado"
    guardada = (carpeta / "decision.json").read_bytes()
    variantes = {
        "borrada": None,
        "ilegible": b"{ no es json",
        "vacía": b"",
        "sin resultado ni eje": b'{"accion": "decidir"}',
        "de otra acción": json.dumps({**json.loads(guardada), "accion": "rehacer_consideraciones", "instruccion": "Aclare."}).encode(),
    }
    for nombre, contenido in variantes.items():
        if contenido is None:
            (carpeta / "decision.json").unlink(missing_ok=True)
        else:
            (carpeta / "decision.json").write_bytes(contenido)
        e = api.estado(carpeta)
        assert e["estado"] == "error" and e["ok"] is False and e["salidas_incompletas"] is True, nombre
        assert e["error"] == api.SIN_DECISION, nombre
        hilo = _sha(carpeta / "hilo.sqlite")
        r = api.continuar(carpeta)
        assert r["estado"] == "error" and r["error"] == api.SIN_DECISION and _sha(carpeta / "hilo.sqlite") == hilo, nombre
        assert api.cambio_del_caso(carpeta, "regenerar_fallo")["estado"] == "error", nombre
    (carpeta / "decision.json").write_bytes(guardada)
    assert api.estado(carpeta)["estado"] == "terminado"


def test_el_listado_de_un_caso_terminado_sin_decision_cuenta_en_vencidos(recorrido, http):
    cliente, casos = http
    carpeta = _caso_en_lista(casos, "caso-b", recorrido.final)
    assert cliente.get("/api/casos").json()[0]["estado"] == "terminado"
    (carpeta / "decision.json").unlink()
    fila = cliente.get("/api/casos").json()[0]
    assert fila["estado"] == "error" and fila["siguiente_paso"] == "Revisar el error" and fila["dias_restantes"] < 0


def test_el_resumen_guardado_por_la_version_anterior_no_se_sirve_tras_actualizar(recorrido, tmp_path):
    version_con_el_defecto = 4
    assert resumen_caso.VERSION > version_con_el_defecto
    carpeta = _copiar(_tras_consideraciones(recorrido).carpeta, tmp_path / "caso-cache")
    _, datos = resumen_caso.construir(carpeta)
    assert datos["estado"] == "error"
    viejo = {**datos, "estado": "terminado", "etapa": 4, "siguiente_paso": "Ver el fallo"}
    resumen_caso._escribir(carpeta, {"v": version_con_el_defecto, "firma": resumen_caso.firma(carpeta), "datos": viejo})
    leido = resumen_caso.leer(carpeta)
    assert leido["estado"] == "error" and leido["siguiente_paso"] == "Continuar la ejecución"


def test_la_propiedad_terminado_exige_checkpoint_cerrado_decision_y_archivos_sobre_carpetas_sinteticas(recorrido, http):
    """Subconjuntos al azar de artefactos (checkpoint, decision.json, fallo y demás salidas): ``terminado`` solo con todo, nunca por la ausencia de otra cosa."""
    cliente, casos = http
    azar = random.Random(263)
    finales = [p for p in recorrido.puntos if p.fase == "decidir"]
    cerrados = {p.etiqueta for p in finales[-2:]}
    guardada = (recorrido.final / "decision.json").read_bytes()
    completos = 0
    for i in range(120):
        punto = azar.choice(finales)
        carpeta = _copiar(recorrido.final, casos / f"p{i:03d}")
        for sufijo in ("", "-wal", "-shm"):
            (carpeta / f"hilo.sqlite{sufijo}").unlink(missing_ok=True)
        shutil.copyfile(punto.carpeta / "hilo.sqlite", carpeta / "hilo.sqlite")
        decision = azar.choice(["valida", "valida", "ausente", "ilegible", "rehacer"])
        if decision == "ausente":
            (carpeta / "decision.json").unlink()
        elif decision == "ilegible":
            (carpeta / "decision.json").write_bytes(guardada[: len(guardada) // 2])
        elif decision == "rehacer":
            (carpeta / "decision.json").write_text(json.dumps({**json.loads(guardada), "accion": "rehacer_apertura", "instruccion": "x"}), encoding="utf-8")
        quitadas = 0
        for rel in salidas.listar(carpeta):
            if azar.random() < 0.15:
                (salidas.raiz(carpeta) / rel).unlink()
                quitadas += 1
        e = api.estado(carpeta)
        fila = next(c for c in cliente.get("/api/casos").json() if c["id"] == carpeta.name)
        assert fila["estado"] == e["estado"], (i, punto.etiqueta)
        assert not _violaciones(e, carpeta), (i, punto.etiqueta, decision, quitadas, _violaciones(e, carpeta))
        assert (e["estado"] == "terminado") == (fila["dias_restantes"] is None), (i, punto.etiqueta, e["estado"], fila["dias_restantes"])
        if decision != "valida":
            assert e["estado"] != "terminado", (i, punto.etiqueta, decision)
        if decision == "valida" and quitadas == 0 and punto.etiqueta in cerrados:
            completos += 1
            assert e["estado"] == "terminado", (i, punto.etiqueta)
        if e["estado"] == "error" and not e.get("salidas_incompletas"):
            assert "«Continuar»" in e["error"], (i, e["error"])
        shutil.rmtree(carpeta)
    assert completos >= 1


def test_clasificar_distingue_un_grafo_cerrado_de_un_paso_con_su_resultado_guardado():
    def snap(*tareas, valores=None, siguiente=()):
        return SimpleNamespace(
            tasks=[SimpleNamespace(name=n, error=None, interrupts=[]) for n in tareas], next=siguiente, values={"x": 1} if valores is None else valores
        )

    assert api._clasificar(snap())[0] == "terminado"
    assert api._clasificar(snap(valores={}))[0] == "sin_iniciar"
    assert api._clasificar(snap("ensamblar"))[0] == "terminado"
    for nodo in TODOS_LOS_NODOS - {"ensamblar"}:
        estado, _, mensaje = api._clasificar(snap(nodo))
        assert estado == "error" and mensaje.startswith("El proceso quedó a medias al terminar ") and mensaje.endswith("Use «Continuar» para reanudarlo."), nodo
    assert api._clasificar(snap("__start__"))[2] == "El proceso quedó a medias al terminar el inicio de la redacción. Use «Continuar» para reanudarlo."
    assert api._clasificar(snap("consideraciones", siguiente=("verificar_consideraciones",)))[0] == "error"
