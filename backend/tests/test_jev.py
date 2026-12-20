from __future__ import annotations

import errno
import hashlib
import http.client
import json
import socket
import threading
import time
import traceback
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import ValidationError
from rendimiento import escalar

from tutela2 import config as config_mod
from tutela2 import jev as jev_mod
from tutela2.config import Config, JevConfig
from tutela2.jev import (
    ErrorJev,
    FakeJev,
    HttpJev,
    RespuestaJev,
    clave_valida,
    cliente_jev,
    descripcion_error,
    llamada_fallida,
    llamada_ia,
    llamadas_de_consulta,
    transcribir_preguntas,
)
from tutela2.models import LlamadaIA

PREGUNTA_EJEMPLO = {
    "rol": {
        "type": "choice",
        "instructions": "¿Qué rol cumple el documento?",
        "criteria": {"fallo_a_quo": "Sentencia de primera instancia.", "otro": "Ninguno de los anteriores."},
    }
}

RESPUESTA_DOCUMENTADA = {
    "model": "jev-1.14.0",
    "answers": {
        "rol": {
            "type": "choice",
            "choice": "fallo_a_quo",
            "confidence": 0.93,
            "probabilities": {"fallo_a_quo": 0.93, "otro": 0.07},
        }
    },
    "usage": {"input_tokens": 434, "output_tokens": 12},
}

RESP = RespuestaJev(
    modelo="jev-1.14.0",
    respuestas=RESPUESTA_DOCUMENTADA["answers"],
    tokens_entrada=434,
    tokens_salida=12,
)


class ServidorLocal:
    def __init__(self) -> None:
        self.peticiones: list[dict] = []
        self.guion: list[tuple[int, object, dict]] = [(200, RESPUESTA_DOCUMENTADA, {})]
        servidor = self

        class Manejador(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                largo = int(self.headers.get("Content-Length", 0))
                cuerpo = self.rfile.read(largo)
                servidor.peticiones.append(
                    {
                        "metodo": self.command,
                        "ruta": self.path,
                        "headers": dict(self.headers.items()),
                        "json": json.loads(cuerpo.decode("utf-8")),
                    }
                )
                indice = min(len(servidor.peticiones), len(servidor.guion)) - 1
                estado, cuerpo_resp, cabeceras = servidor.guion[indice]
                crudo = cuerpo_resp if isinstance(cuerpo_resp, str) else json.dumps(cuerpo_resp)
                datos = crudo.encode("utf-8")
                self.send_response(estado)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(datos)))
                for k, v in cabeceras.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(datos)

            def log_message(self, *args) -> None:
                pass

        class Servidor(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *args) -> None:
                pass

        self._httpd = Servidor(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._hilo = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self._hilo.start()

    @property
    def recibida(self) -> dict:
        return self.peticiones[-1]

    def responder(self, *guion: tuple[int, object] | tuple[int, object, dict]) -> None:
        self.guion = [(g[0], g[1], g[2] if len(g) > 2 else {}) for g in guion]

    def cerrar(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._hilo.join(timeout=escalar(5))


@pytest.fixture
def servidor_local(monkeypatch):
    for nombre in ("no_proxy", "NO_PROXY"):
        monkeypatch.setenv(nombre, "127.0.0.1,localhost")
    servidor = ServidorLocal()
    yield servidor
    servidor.cerrar()


@pytest.fixture
def sin_esperas(monkeypatch):
    esperas: list[float] = []
    monkeypatch.setattr(jev_mod.time, "sleep", esperas.append)
    return esperas


def _http(servidor: ServidorLocal, **kw) -> HttpJev:
    return HttpJev("k-secreta-xyz", kw.pop("timeout_s", 5), pausa_s=kw.pop("pausa_s", 0), base_url=servidor.url, **kw)


def test_cliente_jev_apagado_o_sin_clave_devuelve_none(monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    assert cliente_jev(Config()) is None
    assert cliente_jev(Config(jev=JevConfig(modo="sombra"))) is None
    monkeypatch.setenv("JEV_API_KEY", "x")
    assert cliente_jev(Config()) is None
    assert isinstance(cliente_jev(Config(jev=JevConfig(modo="sombra"))), HttpJev)
    assert isinstance(cliente_jev(Config(jev=JevConfig(modo="relleno"))), HttpJev)


def test_cliente_jev_trata_una_clave_en_blanco_como_ausente(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "  \n")
    assert cliente_jev(Config(jev=JevConfig(modo="sombra"))) is None


def test_cliente_jev_usa_el_timeout_de_la_configuracion(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "x")
    cliente = cliente_jev(Config(jev=JevConfig(modo="sombra", timeout_s=7.5)))
    assert cliente.timeout_s == 7.5


def test_http_jev_arma_la_peticion_y_lee_la_respuesta(servidor_local):
    r = _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    recibida = servidor_local.recibida
    assert recibida["metodo"] == "POST" and recibida["ruta"] == "/v1/systemone"
    assert recibida["headers"]["Authorization"] == "Bearer k-secreta-xyz"
    assert recibida["headers"]["Content-Type"].startswith("application/json")
    assert recibida["json"] == {"state": "hola", "model": "jev-latest", "questions": PREGUNTA_EJEMPLO}
    assert r.modelo == "jev-1.14.0" and r.tokens_entrada == 434 and r.tokens_salida == 12
    assert r.respuestas["rol"]["choice"] == "fallo_a_quo"
    assert r.respuestas["rol"]["confidence"] == 0.93
    assert len(servidor_local.peticiones) == 1


def test_http_jev_envia_el_estado_objeto_con_tildes_intactas(servidor_local):
    estado = {"clausula": "Ampárese el derecho de petición", "accionadas": ["Ñandú S.A."]}
    _http(servidor_local).preguntar(estado, PREGUNTA_EJEMPLO, "jev-latest")
    assert servidor_local.recibida["json"]["state"] == estado


def test_http_jev_conserva_el_orden_de_las_opciones(servidor_local):
    inversa = {
        "rol": {**PREGUNTA_EJEMPLO["rol"], "criteria": dict(reversed(PREGUNTA_EJEMPLO["rol"]["criteria"].items()))}
    }
    _http(servidor_local).preguntar("hola", inversa, "jev-latest")
    assert list(servidor_local.recibida["json"]["questions"]["rol"]["criteria"]) == ["otro", "fallo_a_quo"]


def test_http_jev_acepta_una_respuesta_sin_uso(servidor_local):
    servidor_local.responder((200, {"model": "jev-1.14.0", "answers": RESPUESTA_DOCUMENTADA["answers"]}))
    r = _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert (r.tokens_entrada, r.tokens_salida) == (0, 0)


@pytest.mark.parametrize("estado", [408, 429, 500, 502, 529])
def test_http_jev_reintenta_una_sola_vez_un_error_transitorio(servidor_local, sin_esperas, estado):
    servidor_local.responder((estado, {"error": "motivo"}))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 2 and len(sin_esperas) == 1
    assert str(estado) in str(e.value) and "k-secreta-xyz" not in str(e.value)


@pytest.mark.parametrize("estado", [400, 401, 403, 404, 422])
def test_http_jev_no_reintenta_un_rechazo_que_no_cambia(servidor_local, sin_esperas, estado):
    servidor_local.responder((estado, {"error": "motivo"}))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 1 and sin_esperas == []
    assert e.value.reintentable is False and e.value.enviada is True and str(estado) in str(e.value)


def test_http_jev_por_defecto_hace_un_solo_reintento(monkeypatch):
    assert HttpJev("k", 5).reintentos == 1
    monkeypatch.setenv("JEV_API_KEY", "x")
    assert cliente_jev(Config(jev=JevConfig(modo="sombra"))).reintentos == 1


def test_http_jev_se_recupera_con_el_unico_reintento(servidor_local, sin_esperas):
    servidor_local.responder((500, {"error": "transitorio"}), (200, RESPUESTA_DOCUMENTADA))
    r = _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 2 and r.modelo == "jev-1.14.0"


def test_http_jev_reintenta_una_respuesta_que_no_es_json(servidor_local, sin_esperas):
    servidor_local.responder((200, "esto no es json"), (200, RESPUESTA_DOCUMENTADA))
    r = _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 2 and r.modelo == "jev-1.14.0"


def test_http_jev_trunca_el_cuerpo_del_error(servidor_local):
    servidor_local.responder((422, "x" * 5000))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(str(e.value)) < 600


@pytest.mark.parametrize("estado", [429, 529])
def test_http_jev_reintenta_429_y_529_y_luego_falla(servidor_local, sin_esperas, estado):
    servidor_local.responder((estado, {"error": "saturado"}))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local, reintentos=3).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 4 and len(sin_esperas) == 3
    assert str(estado) in str(e.value)


def test_http_jev_se_recupera_si_un_reintento_tiene_exito(servidor_local, sin_esperas):
    servidor_local.responder((429, {}), (529, {}), (200, RESPUESTA_DOCUMENTADA))
    r = _http(servidor_local, reintentos=3).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 3 and r.modelo == "jev-1.14.0"


def test_http_jev_espera_con_backoff_exponencial(servidor_local, sin_esperas):
    servidor_local.responder((429, {}))
    with pytest.raises(ErrorJev):
        _http(servidor_local, reintentos=3, pausa_s=0.5).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert sin_esperas == [0.5, 1.0, 2.0]


def test_http_jev_con_cero_reintentos_hace_una_sola_peticion(servidor_local, sin_esperas):
    servidor_local.responder((429, {}))
    with pytest.raises(ErrorJev):
        _http(servidor_local, reintentos=0).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 1 and sin_esperas == []


def test_http_jev_reintenta_errores_de_conexion_y_luego_falla(sin_esperas, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    cliente = HttpJev("k", 1, reintentos=2, pausa_s=0, base_url=f"http://127.0.0.1:{puerto}")
    with pytest.raises(ErrorJev) as e:
        cliente.preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(sin_esperas) == 2 and "conexi" in str(e.value).lower()


def test_http_jev_no_reintenta_si_se_agota_el_tiempo_de_espera(sin_esperas, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(8)
        cliente = HttpJev("k", 0.2, pausa_s=1.0, base_url=f"http://127.0.0.1:{s.getsockname()[1]}")
        inicio = time.monotonic()
        with pytest.raises(ErrorJev) as e:
            cliente.preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
        assert time.monotonic() - inicio < escalar(1.0)
    assert sin_esperas == [] and e.value.enviada is True and e.value.causa == "tiempo_agotado"
    assert str(e.value) == "Jev no respondió en 0.2 s."


def test_http_jev_el_tiempo_agotado_durante_la_lectura_no_se_reintenta(servidor_local, sin_esperas, monkeypatch):
    def lee_con_demora(self, *args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(jev_mod.http.client.HTTPResponse, "read1", lee_con_demora)
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 1 and sin_esperas == []
    assert e.value.enviada is True and e.value.causa == "tiempo_agotado"


@pytest.mark.parametrize("clave", ["SECRETO-JEV\nx", "clave\u2013con-raya", "clave\u200bcon-cero", "con espacio"])
def test_http_jev_con_clave_no_valida_falla_sin_filtrar_la_clave(servidor_local, clave):
    cliente = HttpJev(clave, 5, pausa_s=0, base_url=servidor_local.url)
    with pytest.raises(ErrorJev) as e:
        cliente.preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    volcado = "".join(traceback.format_exception(e.value))
    assert servidor_local.peticiones == [] and e.value.enviada is False and e.value.reintentable is False
    assert clave not in volcado and "SECRETO" not in volcado and "raya" not in volcado


@pytest.mark.parametrize("timeout", [-1, 0])
def test_http_jev_con_tiempo_maximo_no_valido_falla_con_error_de_jev(servidor_local, timeout):
    cliente = HttpJev("k-secreta-xyz", timeout, pausa_s=0, base_url=servidor_local.url)
    with pytest.raises(ErrorJev) as e:
        cliente.preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert "k-secreta-xyz" not in "".join(traceback.format_exception(e.value))
    assert e.value.enviada is False and e.value.reintentable is False


def test_clave_valida_solo_acepta_ascii_visible_sin_espacios():
    assert clave_valida("sk-AbC_123.xyz~")
    for mala in ("", "a b", "a\nb", "a\tb", "ñ", "a\u2013b", "a\u200bb", "a\x7fb"):
        assert not clave_valida(mala)


@pytest.mark.parametrize("estado", [400, 401, 422, 500, 429, 529])
def test_error_http_de_jev_queda_marcado_como_enviado(servidor_local, sin_esperas, estado):
    servidor_local.responder((estado, {"error": "x"}))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.enviada is True


def test_error_de_conexion_no_se_marca_como_enviado(sin_esperas, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    with pytest.raises(ErrorJev) as e:
        HttpJev("k", 1, reintentos=1, pausa_s=0, base_url=f"http://127.0.0.1:{puerto}").preguntar(
            "hola", PREGUNTA_EJEMPLO, "jev-latest"
        )
    assert e.value.enviada is False


def test_error_jev_por_defecto_no_esta_enviado_y_es_reintentable():
    assert ErrorJev("x").enviada is False and ErrorJev("x").reintentable is True
    assert str(ErrorJev("x", enviada=True)) == "x"


def test_llamada_fallida_registra_el_error_sin_texto_ni_clave():
    d = llamada_fallida("roles", "texto secreto", PREGUNTA_EJEMPLO, "jev-latest", ErrorJev("Jev respondió 500: boom", enviada=True))
    LlamadaIA.model_validate(d)
    assert d["proveedor"] == "jev" and d["nodo"] == "roles" and d["prompt_id"] == "jev-roles-v1"
    assert d["error"] == "Jev respondió 500: boom" and d["modelo_pedido"] == "jev-latest" and d["modelo_efectivo"] is None
    assert d["sha256_entrada"] == hashlib.sha256("texto secreto".encode("utf-8")).hexdigest()
    assert "texto secreto" not in json.dumps(d)
    assert "¿Qué rol cumple el documento?" in d["instrucciones"] and "- otro: Ninguno de los anteriores." in d["instrucciones"]


def test_error_inesperado_se_describe_sin_el_mensaje_original_ni_el_nombre_de_la_excepcion():
    assert descripcion_error(ErrorJev("Jev respondió 500")) == "Jev respondió 500"
    d = descripcion_error(ValueError("Invalid header value b'Bearer SECRETO'"))
    assert d == "Ocurrió un error inesperado al consultar a Jev." and "SECRETO" not in d and "ValueError" not in d


@pytest.mark.parametrize(
    "cuerpo",
    [
        "esto no es json",
        "[]",
        json.dumps({"model": "jev-1.14.0"}),
        json.dumps({"answers": []}),
        json.dumps({"answers": {"rol": "fallo_a_quo"}}),
    ],
)
def test_http_jev_rechaza_una_respuesta_mal_formada(servidor_local, cuerpo):
    servidor_local.responder((200, cuerpo))
    with pytest.raises(ErrorJev):
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")


def test_http_jev_no_sigue_redirecciones_con_la_clave(servidor_local):
    servidor_local.responder((302, {}, {"Location": "/otra"}))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 1 and "302" in str(e.value)
    assert {p["ruta"] for p in servidor_local.peticiones} == {"/v1/systemone"}


def test_fake_jev_con_dict_responde_lo_mismo_y_registra_las_llamadas():
    fake = FakeJev(RESPUESTA_DOCUMENTADA["answers"])
    r1 = fake.preguntar("uno", PREGUNTA_EJEMPLO, "jev-latest")
    r2 = fake.preguntar({"dos": 2}, PREGUNTA_EJEMPLO, "jev-latest")
    assert isinstance(r1, RespuestaJev) and r1.respuestas == r2.respuestas == RESPUESTA_DOCUMENTADA["answers"]
    assert fake.llamadas == [("uno", PREGUNTA_EJEMPLO), ({"dos": 2}, PREGUNTA_EJEMPLO)]


def test_fake_jev_no_comparte_las_respuestas_entre_llamadas():
    fake = FakeJev({"rol": {"type": "choice", "choice": "otro", "confidence": 0.9, "probabilities": {}}})
    fake.preguntar("a", PREGUNTA_EJEMPLO, "jev-latest").respuestas["rol"]["choice"] = "alterado"
    assert fake.preguntar("b", PREGUNTA_EJEMPLO, "jev-latest").respuestas["rol"]["choice"] == "otro"


def test_fake_jev_con_callable_recibe_estado_y_preguntas():
    vistos = []

    def responder(estado, preguntas):
        vistos.append((estado, preguntas))
        return {"rol": {"type": "choice", "choice": "otro", "confidence": 0.5, "probabilities": {}}}

    r = FakeJev(responder).preguntar("texto", PREGUNTA_EJEMPLO, "jev-latest")
    assert vistos == [("texto", PREGUNTA_EJEMPLO)] and r.respuestas["rol"]["choice"] == "otro"


def test_fake_jev_propaga_el_error_del_callable_y_registra_la_llamada():
    def lanza(estado, preguntas):
        raise ErrorJev("429")

    fake = FakeJev(lanza)
    with pytest.raises(ErrorJev):
        fake.preguntar("texto", PREGUNTA_EJEMPLO, "jev-latest")
    assert fake.llamadas == [("texto", PREGUNTA_EJEMPLO)]


def test_llamada_ia_no_contiene_la_clave_ni_el_texto(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "k-secreta-xyz")
    d = llamada_ia("roles", "texto secreto", PREGUNTA_EJEMPLO, RESP)
    volcado = json.dumps(d, ensure_ascii=False)
    assert d["proveedor"] == "jev" and "texto secreto" not in volcado and "k-secreta-xyz" not in volcado
    assert d["instrucciones"] and "texto secreto" not in d["instrucciones"]


def test_llamada_ia_es_un_registro_valido_con_los_hashes_de_lo_enviado():
    d = llamada_ia("roles", "texto secreto", PREGUNTA_EJEMPLO, RESP)
    LlamadaIA.model_validate(d)
    assert d["nodo"] == "roles" and d["prompt_id"] == "jev-roles-v1" and d["intento"] == 1
    assert d["modelo_efectivo"] == "jev-1.14.0"
    assert (d["tokens_entrada"], d["tokens_salida"]) == (434, 12)
    assert d["sha256_entrada"] == hashlib.sha256("texto secreto".encode("utf-8")).hexdigest()
    assert (
        d["sha256_instrucciones"]
        == hashlib.sha256(json.dumps(PREGUNTA_EJEMPLO, ensure_ascii=False).encode("utf-8")).hexdigest()
    )
    assert (
        d["sha256_salida"]
        == hashlib.sha256(json.dumps(RESP.respuestas, ensure_ascii=False).encode("utf-8")).hexdigest()
    )
    assert d["error"] is None
    assert d["instrucciones"] == (
        "=== rol ===\n¿Qué rol cumple el documento?\nOpciones:\n"
        "- fallo_a_quo: Sentencia de primera instancia.\n- otro: Ninguno de los anteriores."
    )


def test_llamada_ia_hashea_el_estado_objeto_y_distingue_el_orden_de_las_opciones():
    directa = llamada_ia("metadatos", {"a": "ñ"}, PREGUNTA_EJEMPLO, RESP)
    assert (
        directa["sha256_entrada"]
        == hashlib.sha256(json.dumps({"a": "ñ"}, ensure_ascii=False).encode("utf-8")).hexdigest()
    )
    invertida = {
        "rol": {**PREGUNTA_EJEMPLO["rol"], "criteria": dict(reversed(PREGUNTA_EJEMPLO["rol"]["criteria"].items()))}
    }
    assert (
        llamada_ia("metadatos", {"a": "ñ"}, invertida, RESP)["sha256_instrucciones"] != directa["sha256_instrucciones"]
    )
    assert llamada_ia("metadatos", {"a": "ñ"}, invertida, RESP)["instrucciones"] != directa["instrucciones"]


def test_transcripcion_de_las_preguntas_incluye_cada_pregunta_con_sus_opciones_y_nunca_el_estado():
    preguntas = {
        "sentido": {"type": "choice", "instructions": "¿Qué decide el fallo?", "criteria": {"ampara": "Concede.", "niega": "Deniega."}},
        "rol": {"type": "choice", "instructions": "¿Quién impugna?", "criteria": {"accionante": "Quien tutela."}},
    }
    texto = transcribir_preguntas(preguntas)
    assert texto.split("\n\n") == [
        "=== sentido ===\n¿Qué decide el fallo?\nOpciones:\n- ampara: Concede.\n- niega: Deniega.",
        "=== rol ===\n¿Quién impugna?\nOpciones:\n- accionante: Quien tutela.",
    ]
    d = llamada_ia("roles", "texto secreto del expediente", preguntas, RESP)
    assert d["instrucciones"] == texto and "texto secreto" not in d["instrucciones"]


@pytest.mark.parametrize("pregunta", [{}, {"type": "choice"}, {"criteria": {}}, {"instructions": "Solo instrucción"}])
def test_transcripcion_tolera_preguntas_sin_instrucciones_o_sin_criterios(pregunta):
    texto = transcribir_preguntas({"p": pregunta})
    assert texto.startswith("=== p ===") and "Opciones:" not in texto
    assert transcribir_preguntas({}) == ""


def test_llamada_ia_acepta_el_modelo_pedido():
    assert llamada_ia("roles", "t", PREGUNTA_EJEMPLO, RESP)["modelo_pedido"] == "jev-1.14.0"
    assert llamada_ia("roles", "t", PREGUNTA_EJEMPLO, RESP, modelo_pedido="jev-latest")["modelo_pedido"] == "jev-latest"


def test_jev_config_arranca_apagado_con_los_valores_iniciales():
    cfg = Config()
    assert cfg.jev == JevConfig()
    assert cfg.jev.modo == "apagado" and cfg.jev.modelo == "jev-latest"
    assert cfg.jev.umbral_confianza == 0.9 and cfg.jev.timeout_s == 60.0
    assert (cfg.jev.max_chars_cabecera, cfg.jev.max_chars_sentido, cfg.jev.concurrencia) == (1500, 2500, 6)


def test_jev_config_rechaza_un_modo_desconocido():
    with pytest.raises(ValidationError):
        JevConfig(modo="siempre")


def test_jev_config_sobrevive_al_guardado_y_una_config_antigua_carga_apagada(tmp_path):
    antigua = Config().model_dump()
    antigua.pop("jev")
    (tmp_path / "config.json").write_text(json.dumps(antigua), encoding="utf-8")
    assert config_mod.cargar(tmp_path).jev.modo == "apagado"
    config_mod.guardar(tmp_path, Config(jev=JevConfig(modo="sombra", umbral_confianza=0.8)))
    cargada = config_mod.cargar(tmp_path)
    assert cargada.jev.modo == "sombra" and cargada.jev.umbral_confianza == 0.8


@pytest.mark.parametrize("umbral", [90, 1.01, -0.1, float("nan")])
def test_jev_config_rechaza_un_umbral_fuera_de_0_a_1(umbral):
    with pytest.raises(ValidationError):
        JevConfig(umbral_confianza=umbral)
    with pytest.raises(ValidationError):
        Config.model_validate({"jev": {"umbral_confianza": umbral}})


@pytest.mark.parametrize("umbral", [0, 0.5, 1])
def test_jev_config_acepta_los_extremos_del_umbral(umbral):
    assert JevConfig(umbral_confianza=umbral).umbral_confianza == umbral


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_jev_config_rechaza_un_tiempo_maximo_no_positivo_o_infinito(timeout):
    with pytest.raises(ValidationError):
        JevConfig(timeout_s=timeout)


class ServidorCrudo:
    def __init__(self, manejar) -> None:
        self.peticiones = 0
        self._manejar = manejar
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.url = f"http://127.0.0.1:{self._sock.getsockname()[1]}"
        self._abierto = True
        threading.Thread(target=self._aceptar, daemon=True).start()

    def _aceptar(self) -> None:
        while self._abierto:
            try:
                conexion, _ = self._sock.accept()
            except OSError:
                return
            self.peticiones += 1
            threading.Thread(target=self._atender, args=(conexion,), daemon=True).start()

    def _atender(self, conexion: socket.socket) -> None:
        try:
            _leer_peticion(conexion)
            self._manejar(conexion)
        except OSError:
            pass
        finally:
            conexion.close()

    def cerrar(self) -> None:
        self._abierto = False
        self._sock.close()


def _leer_peticion(conexion: socket.socket) -> None:
    datos = b""
    while b"\r\n\r\n" not in datos:
        trozo = conexion.recv(4096)
        if not trozo:
            return
        datos += trozo
    cabecera, _, resto = datos.partition(b"\r\n\r\n")
    largo = next((int(l.split(b":")[1]) for l in cabecera.split(b"\r\n") if l.lower().startswith(b"content-length")), 0)
    while len(resto) < largo:
        resto += conexion.recv(4096)


@pytest.fixture
def servidor_crudo(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    creados: list[ServidorCrudo] = []

    def crear(manejar) -> ServidorCrudo:
        servidor = ServidorCrudo(manejar)
        creados.append(servidor)
        return servidor

    yield crear
    for servidor in creados:
        servidor.cerrar()


def _crudo(cliente_url: str, **kw) -> HttpJev:
    return HttpJev("k-secreta-xyz", kw.pop("timeout_s", 5), pausa_s=kw.pop("pausa_s", 0), base_url=cliente_url, **kw)


@pytest.mark.parametrize("cuerpo", ["<html>Service Unavailable - maintenance</html>", "", "[1, 2, 3]", '{"model": "x"}'])
def test_una_respuesta_ilegible_queda_como_enviada_y_se_reintenta_una_vez(servidor_local, sin_esperas, cuerpo):
    servidor_local.responder((200, cuerpo))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 2 and len(e.value.fallos_previos) == 1
    assert e.value.enviada is True and e.value.causa == "ilegible"
    assert str(e.value) == "La respuesta de Jev no se pudo leer."


def test_una_respuesta_que_no_es_utf8_queda_como_enviada(servidor_crudo, sin_esperas):
    def manejar(conexion):
        conexion.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\nConnection: close\r\n\r\n\xff\xfe\xfd")

    servidor = servidor_crudo(manejar)
    with pytest.raises(ErrorJev) as e:
        _crudo(servidor.url).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.enviada is True and e.value.causa == "ilegible" and servidor.peticiones == 2


def test_una_respuesta_truncada_queda_como_enviada(servidor_crudo, sin_esperas):
    def manejar(conexion):
        conexion.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 500\r\nConnection: close\r\n\r\n{"model": "x", "answers": ')

    servidor = servidor_crudo(manejar)
    with pytest.raises(ErrorJev) as e:
        _crudo(servidor.url).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.enviada is True and "IncompleteRead" not in str(e.value) and servidor.peticiones == 2


def test_una_conexion_cortada_despues_de_recibir_la_peticion_queda_como_enviada(servidor_crudo, sin_esperas):
    servidor = servidor_crudo(lambda conexion: None)
    with pytest.raises(ErrorJev) as e:
        _crudo(servidor.url).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.enviada is True and e.value.causa == "conexion_cortada"
    assert servidor.peticiones == 2 and "RemoteDisconnected" not in str(e.value) and "Remote" not in str(e.value)


def test_una_conexion_reiniciada_queda_como_enviada(servidor_crudo, sin_esperas):
    def manejar(conexion):
        conexion.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")

    servidor = servidor_crudo(manejar)
    with pytest.raises(ErrorJev) as e:
        _crudo(servidor.url).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.enviada is True and "Errno" not in str(e.value)


def test_una_conexion_rechazada_no_se_marca_como_enviada_ni_muestra_el_repr_de_python(sin_esperas, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    with pytest.raises(ErrorJev) as e:
        _crudo(f"http://127.0.0.1:{puerto}", timeout_s=1).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.enviada is False and e.value.causa == "red"
    assert str(e.value) == "No se pudo establecer la conexión con Jev."
    assert "Errno" not in str(e.value) and "urlopen" not in str(e.value)


@pytest.mark.parametrize(
    "razon, enviada",
    [
        (ConnectionRefusedError(111, "Connection refused"), False),
        (socket.gaierror(-2, "Name or service not known"), False),
        (OSError(errno.ENETUNREACH, "Network is unreachable"), False),
        (OSError(errno.EHOSTUNREACH, "No route to host"), False),
        (ConnectionResetError(104, "Connection reset by peer"), True),
        (BrokenPipeError(32, "Broken pipe"), True),
        (OSError("otro"), True),
    ],
)
def test_solo_una_falla_antes_de_transmitir_deja_sin_enviar(razon, enviada):
    assert jev_mod._error_conexion(urllib.error.URLError(razon), 5).enviada is enviada


def test_una_falla_de_conexion_fuera_de_urllib_se_considera_enviada():
    assert jev_mod._error_conexion(ConnectionResetError(104, "reset"), 5).enviada is True
    assert jev_mod._error_conexion(http.client.IncompleteRead(b"x", 10), 5).enviada is True


def test_el_error_http_no_muestra_el_cuerpo_pero_lo_deja_en_el_log(servidor_local, sin_esperas, caplog):
    cuerpo = "<html><head><title>502 Error</title></head><body><center>nginx/1.18.0</center></body></html>"
    servidor_local.responder((502, cuerpo))
    with caplog.at_level("WARNING", logger="tutela2.jev"):
        with pytest.raises(ErrorJev) as e:
            _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert str(e.value) == "Jev no está disponible ahora (error 502)." and e.value.causa == "no_disponible"
    assert "nginx" not in str(e.value) and "<html" not in str(e.value)
    assert "nginx" in caplog.text and "k-secreta-xyz" not in caplog.text


@pytest.mark.parametrize(
    "estado, causa, texto",
    [
        (401, "clave_rechazada", "Jev rechazó la clave (error 401)."),
        (403, "clave_rechazada", "Jev rechazó la clave (error 403)."),
        (429, "saturado", "Jev está saturado en este momento (error 429)."),
        (422, "rechazada", "Jev no aceptó la consulta (error 422)."),
        (302, "redireccion", "Jev respondió con una redirección inesperada (error 302)."),
    ],
)
def test_cada_estado_http_tiene_un_texto_propio(servidor_local, sin_esperas, estado, causa, texto):
    servidor_local.responder((estado, {"error": {"type": "api_error", "message": "upstream connect error"}}))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert (e.value.causa, str(e.value)) == (causa, texto)
    assert "upstream" not in e.value.explicacion and "api_error" not in e.value.explicacion


def test_las_acciones_dicen_donde_corregir_la_clave():
    assert "JEV_API_KEY" in ErrorJev("x", causa="clave_invalida").accion
    assert "Configuración > Inteligencia artificial" in ErrorJev("x", causa="clave_invalida").accion
    assert "Configuración > Inteligencia artificial" in ErrorJev("x", causa="clave_rechazada").accion
    assert "conexión" in ErrorJev("x", causa="red").accion
    assert ErrorJev("Hola.", causa="omitida").explicacion == "Hola."
    assert ErrorJev("x").accion


def test_la_clave_no_valida_dice_donde_corregirla(servidor_local):
    with pytest.raises(ErrorJev) as e:
        HttpJev("clavé con espacio", 5, pausa_s=0, base_url=servidor_local.url).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.causa == "clave_invalida" and "JEV_API_KEY" in e.value.explicacion
    assert "clavé" not in e.value.explicacion and servidor_local.peticiones == []


def test_el_tiempo_maximo_acota_toda_la_consulta_aunque_la_respuesta_llegue_a_goteo(servidor_crudo, sin_esperas):
    def manejar(conexion):
        conexion.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
        for _ in range(400):
            conexion.sendall(b" ")
            threading.Event().wait(0.05)

    servidor = servidor_crudo(manejar)
    inicio = time.monotonic()
    with pytest.raises(ErrorJev) as e:
        _crudo(servidor.url, timeout_s=0.6).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert time.monotonic() - inicio < escalar(2.0)
    assert e.value.causa == "tiempo_agotado" and e.value.enviada is True and servidor.peticiones == 1 and sin_esperas == []


def test_el_tiempo_maximo_incluye_los_reintentos(servidor_local, sin_esperas):
    servidor_local.responder((500, {}))
    k = escalar(1.0)
    with pytest.raises(ErrorJev):
        _http(servidor_local, timeout_s=1.0 * k, reintentos=3, pausa_s=0.6 * k).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(servidor_local.peticiones) == 2 and sin_esperas == [0.6 * k]


def test_seguir_sin_jev_abandona_la_consulta_en_curso(servidor_crudo, sin_esperas):
    servidor = servidor_crudo(lambda conexion: threading.Event().wait(5))
    omitir = threading.Event()
    cliente = _crudo(servidor.url, timeout_s=30, omitir=omitir)
    resultado: dict = {}

    def consulta():
        try:
            cliente.preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
        except ErrorJev as e:
            resultado["error"] = e

    hilo = threading.Thread(target=consulta)
    hilo.start()
    threading.Event().wait(0.3)
    inicio = time.monotonic()
    omitir.set()
    hilo.join(timeout=escalar(3))
    assert not hilo.is_alive() and time.monotonic() - inicio < escalar(1.5)
    e = resultado["error"]
    assert e.causa == "omitida" and e.enviada is True and e.reintentable is False and sin_esperas == []
    assert str(e) == "Se siguió sin Jev por decisión del usuario." and e.accion == ""


def _peticiones_vivas() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "jev-peticion" and t.is_alive()]


def _esperar_sin_peticiones(segundos: float = 2.0) -> bool:
    limite = time.monotonic() + segundos
    while _peticiones_vivas() and time.monotonic() < limite:
        threading.Event().wait(0.02)
    return not _peticiones_vivas()


def test_al_agotarse_el_plazo_se_corta_la_conexion_aunque_el_error_llegue_a_goteo(servidor_crudo, sin_esperas):
    cortada = threading.Event()

    def manejar(conexion):
        conexion.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 100000\r\n\r\n")
        try:
            for _ in range(400):
                conexion.sendall(b"x")
                threading.Event().wait(0.05)
        except OSError:
            cortada.set()

    servidor = servidor_crudo(manejar)
    with pytest.raises(ErrorJev) as e:
        _crudo(servidor.url, timeout_s=0.6).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.causa == "tiempo_agotado" and servidor.peticiones == 1
    assert cortada.wait(escalar(2)) and _esperar_sin_peticiones(escalar(2))


def test_seguir_sin_jev_corta_la_conexion_y_no_deja_la_peticion_viva(servidor_crudo, sin_esperas):
    cortada = threading.Event()

    def manejar(conexion):
        if conexion.recv(1) == b"":
            cortada.set()

    servidor = servidor_crudo(manejar)
    omitir = threading.Event()
    cliente = _crudo(servidor.url, timeout_s=30, omitir=omitir)
    hilo = threading.Thread(target=lambda: pytest.raises(ErrorJev, cliente.preguntar, "hola", PREGUNTA_EJEMPLO, "jev-latest"))
    hilo.start()
    while servidor.peticiones == 0:
        threading.Event().wait(0.02)
    assert _peticiones_vivas()
    omitir.set()
    hilo.join(timeout=3)
    assert cortada.wait(escalar(2)) and _esperar_sin_peticiones(escalar(2))


def test_ninguna_operacion_del_socket_dura_mas_que_el_plazo_restante(servidor_crudo, sin_esperas):
    servidor = servidor_crudo(lambda conexion: threading.Event().wait(5))
    inicio = time.monotonic()
    with pytest.raises(ErrorJev) as e:
        _crudo(servidor.url, timeout_s=0.5, reintentos=3).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert e.value.causa == "tiempo_agotado" and servidor.peticiones == 1
    assert _esperar_sin_peticiones(escalar(1.5)) and time.monotonic() - inicio < min(escalar(2.5), 4.5)


def test_con_la_senal_activa_no_sale_ninguna_peticion(servidor_local):
    omitir = threading.Event()
    omitir.set()
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local, omitir=omitir).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    assert servidor_local.peticiones == [] and e.value.enviada is False and e.value.causa == "omitida"


def test_la_senal_de_omision_del_trabajo_llega_al_cliente_que_se_crea_en_su_contexto(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "x")
    cfg = Config(jev=JevConfig(modo="sombra"))
    assert cliente_jev(cfg).omitir is None
    senal, token = jev_mod.abrir_omision("job-1")
    try:
        assert cliente_jev(cfg).omitir is senal and not senal.is_set()
        assert jev_mod.omitir_jev("job-1") is True and senal.is_set()
        assert jev_mod.omitir_jev("otro") is False
    finally:
        jev_mod.cerrar_omision("job-1", token)
    assert jev_mod.omitir_jev("job-1") is False and cliente_jev(cfg).omitir is None


def test_estado_clave_distingue_ausente_valida_e_invalida(monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    assert jev_mod.estado_clave() == (False, False)
    monkeypatch.setenv("JEV_API_KEY", "  \n")
    assert jev_mod.estado_clave() == (False, False)
    monkeypatch.setenv("JEV_API_KEY", " sk-valida_123 \n")
    assert jev_mod.estado_clave() == (True, False)
    for mala in ("clavé con espacio", "con espacio", "raya\u2013tipografica"):
        monkeypatch.setenv("JEV_API_KEY", mala)
        assert jev_mod.estado_clave() == (False, True)


def test_cada_envio_que_pudo_llegar_queda_en_la_bitacora_con_su_intento(servidor_local, sin_esperas):
    servidor_local.responder((500, {}), (200, RESPUESTA_DOCUMENTADA))
    resp = _http(servidor_local).preguntar("texto secreto", PREGUNTA_EJEMPLO, "jev-latest")
    assert len(resp.fallos_previos) == 1
    llamadas = llamadas_de_consulta("roles", "texto secreto", PREGUNTA_EJEMPLO, "jev-latest", resp)
    assert [(l["intento"], l["error"]) for l in llamadas] == [(1, "Jev no está disponible ahora (error 500)."), (2, None)]
    assert all(LlamadaIA.model_validate(l) for l in llamadas) and "texto secreto" not in json.dumps(llamadas)


def test_una_consulta_que_falla_dos_veces_deja_dos_llamadas_fallidas(servidor_local, sin_esperas):
    servidor_local.responder((200, "<html>mantenimiento</html>"))
    with pytest.raises(ErrorJev) as e:
        _http(servidor_local).preguntar("hola", PREGUNTA_EJEMPLO, "jev-latest")
    llamadas = llamadas_de_consulta("roles", "hola", PREGUNTA_EJEMPLO, "jev-latest", e.value)
    assert [l["intento"] for l in llamadas] == [1, 2]
    assert {l["error"] for l in llamadas} == {"La respuesta de Jev no se pudo leer."}
    assert "mantenimiento" not in json.dumps(llamadas)


def test_lo_que_no_llego_a_transmitirse_no_queda_en_la_bitacora():
    assert llamadas_de_consulta("roles", "hola", PREGUNTA_EJEMPLO, "jev-latest", ErrorJev("sin red")) == []
    previo = ErrorJev("sin red")
    final = ErrorJev("falló", enviada=True)
    final.fallos_previos = [previo]
    llamadas = llamadas_de_consulta("roles", "hola", PREGUNTA_EJEMPLO, "jev-latest", final)
    assert [(l["intento"], l["error"]) for l in llamadas] == [(2, "falló")]
