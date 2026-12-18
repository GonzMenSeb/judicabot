from __future__ import annotations

import json

import pytest

from tutela2 import fallos


def test_depurar_oculta_las_claves_del_servidor_y_las_que_tienen_forma_de_clave(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "clave-rara-de-un-gateway")
    monkeypatch.setenv("GEMINI_API_KEY", "corta")
    texto = (
        "x-api-key clave-rara-de-un-gateway; sk-ant-api03-ABCDEFGHIJ; AIzaSyD-1234567890abcdefGHIJ; "
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456; corta"
    )
    limpio = fallos.depurar(texto)
    for secreto in ("clave-rara-de-un-gateway", "sk-ant-api03", "AIzaSyD", "abcdefghijklmnopqrstuvwxyz0123456"):
        assert secreto not in limpio
    assert limpio.count("«clave oculta»") == 4 and "corta" in limpio


def test_registrar_depura_cada_texto_antes_de_escribirlo(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-SECRETO-DEL-SERVIDOR")
    fallos.registrar(tmp_path, {"nodo": "apertura", "error": "x", "detalle": "401 sk-ant-api03-SECRETO-DEL-SERVIDOR", "n": 3})
    crudo = (tmp_path / fallos.ARCHIVO).read_text(encoding="utf-8")
    assert "SECRETO" not in crudo
    assert json.loads(crudo)["n"] == 3 and fallos.leer(tmp_path)[0]["nodo"] == "apertura"


@pytest.mark.parametrize("familia", [f.clave for f in fallos.FAMILIAS])
def test_cada_familia_tiene_mensaje_en_espanol_sin_marcadores_sueltos(familia):
    texto = fallos.mensaje(
        familia, proveedor="Anthropic", modelo="claude-sonnet-5-5", max_tokens="30.000", razonamiento="el esfuerzo de razonamiento",
        ajuste="Suba «Máximo de tokens de salida»", variable="ANTHROPIC_API_KEY",
    )
    assert texto and "{" not in texto and "?" not in texto.replace("¿", "").replace("red?)", "red)")
    for jerga in ("llm.", "stop_reason", "Error code", "request_id", "401", "529", "ClientError"):
        assert jerga not in texto


@pytest.mark.parametrize(
    ("familia", "sin_coste"),
    [
        ("clave_ausente", True), ("clave_invalida", True), ("saldo", True), ("clave_gemini", True), ("credenciales", True),
        ("limite", True), ("servicio", True), ("conexion", True),
        ("conexion_indeterminada", False), ("tiempo_agotado", False), ("corte", False), ("rechazo", False), ("tokens", False),
        ("modelo", False), ("contexto", False), ("esquema", False), ("respuesta_alterada", False), ("repeticion", False),
        ("solicitud", False), ("desconocido", False),
    ],
)
def test_la_tabla_decide_que_fallos_no_cuentan_para_el_tope(familia, sin_coste):
    assert fallos.familia(familia).sin_coste is sin_coste


def test_las_lineas_antiguas_se_reconocen_por_su_texto_y_se_traducen():
    antigua = {
        "nodo": "apertura",
        "proveedor": "anthropic",
        "modelo_pedido": "claude-sonnet-5-5",
        "error": "Error del proveedor (OverloadedError): Error code: 529 - {'type': 'error'}",
    }
    assert fallos.clasificar(antigua).clave == "servicio"
    assert fallos.motivo(antigua) == "El servicio de Anthropic no responde o está saturado."
    assert fallos.mensaje_de(antigua).endswith("Intente de nuevo en unos minutos con «Continuar».")
    sin_proveedor = {"modelo_pedido": "gemini-4-argon", "error": "Error del proveedor (ClientError): 429 RESOURCE_EXHAUSTED."}
    assert fallos.clasificar(sin_proveedor).clave == "limite" and "Gemini" in fallos.motivo(sin_proveedor)


def test_una_linea_con_su_familia_conserva_el_mensaje_que_vio_el_usuario():
    nueva = {"familia": "saldo", "proveedor": "anthropic", "error": "La cuenta de Anthropic no tiene saldo suficiente. Recargue."}
    assert fallos.mensaje_de(nueva) == nueva["error"]
    assert fallos.motivo(nueva) == "La cuenta de Anthropic no tiene saldo suficiente."


def test_un_error_que_no_se_reconoce_no_enseña_texto_tecnico_en_el_motivo():
    rara = {"nodo": "apertura", "proveedor": "gemini", "tipo_error": "KeyError", "error": "'candidates' en /srv/app/x.py"}
    assert fallos.clasificar(rara).clave == "desconocido"
    assert fallos.motivo(rara) == "La llamada a Gemini falló por un motivo no previsto."
    assert "/srv" not in fallos.motivo(rara)


def test_el_motivo_de_los_tokens_lleva_el_tope_con_punto_de_miles():
    assert fallos.motivo({"familia": "tokens", "max_tokens": 64000}) == "La respuesta se cortó por el límite de salida (64.000 tokens)."


def test_sin_coste_prefiere_la_marca_guardada_y_si_no_la_de_la_familia():
    assert fallos.sin_coste({"familia": "servicio", "sin_coste": False}) is False
    assert fallos.sin_coste({"familia": "servicio"}) is True
    assert fallos.sin_coste({"familia": "esquema", "sin_coste": False}) is False
    assert fallos.sin_coste({"error": "Error del proveedor (RateLimitError): x"}) is True
    assert fallos.sin_coste({"error": "Error del proveedor (APIConnectionError): x", "sin_coste": True}) is False
