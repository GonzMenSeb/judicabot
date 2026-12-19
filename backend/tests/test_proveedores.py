from __future__ import annotations

import os
import types

import anthropic
import pytest

from tutela2 import config as cfgmod
from tutela2 import fallos, jev, llm, proveedores
from tutela2.config import Config, LLMConfig
from tutela2.llm import AnthropicClient, ErrorLLM, GeminiClient, cliente_para

ADMIN = "sk-ant-clave-de-la-administracion-0001"
OTRA = "sk-ant-clave-de-la-administracion-0002"
PROPIA = "sk-ant-clave-propia-del-usuario-0003"
VARIABLES = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_API_KEY_FILE",
    "GEMINI_API_KEY",
    "GEMINI_API_KEY_FILE",
    "JEV_API_KEY",
    "JEV_API_KEY_FILE",
    "ANTHROPIC_BASE_URL",
    "TUTELA2_PROVEEDORES_PROPIOS",
    "TUTELA2_JEV_MODELO",
    "TUTELA2_PROVEEDOR_LLM",
    "TUTELA2_MODELO",
    "TUTELA2_PROVEEDOR",
)


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    for variable in VARIABLES:
        monkeypatch.delenv(variable, raising=False)


@pytest.fixture
def secretos(tmp_path):
    carpeta = tmp_path / "secrets"
    carpeta.mkdir()
    return carpeta


def archivo_con(carpeta, nombre, contenido):
    ruta = carpeta / nombre
    ruta.write_bytes(contenido if isinstance(contenido, bytes) else contenido.encode("utf-8"))
    return ruta


class SDKEspia:
    instancias: list = []

    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs
        SDKEspia.instancias.append(self)


@pytest.fixture
def sdk(monkeypatch):
    SDKEspia.instancias = []
    monkeypatch.setattr(anthropic, "Anthropic", SDKEspia)
    return SDKEspia


def test_la_clave_de_la_administracion_sale_de_la_variable_y_se_normaliza(monkeypatch):
    assert proveedores.clave_admin("anthropic").estado == "sin_clave"
    monkeypatch.setenv("ANTHROPIC_API_KEY", f"  {ADMIN}\n")
    ca = proveedores.clave_admin("anthropic")
    assert (ca.estado, ca.fuente, ca.clave) == ("lista", "env", ADMIN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "con espacio dentro")
    assert proveedores.clave_admin("anthropic").estado == "invalida"


def test_un_archivo_de_clave_manda_sobre_la_variable(monkeypatch, secretos):
    monkeypatch.setenv("ANTHROPIC_API_KEY", OTRA)
    monkeypatch.setenv("ANTHROPIC_API_KEY_FILE", str(archivo_con(secretos, "anthropic_api_key", ADMIN + "\n")))
    ca = proveedores.clave_admin("anthropic")
    assert (ca.estado, ca.fuente, ca.clave) == ("lista", "archivo", ADMIN)


def test_un_archivo_que_no_existe_es_sin_clave_y_no_cae_en_la_variable(monkeypatch, secretos):
    monkeypatch.setenv("ANTHROPIC_API_KEY", OTRA)
    monkeypatch.setenv("ANTHROPIC_API_KEY_FILE", str(secretos / "no_existe"))
    ca = proveedores.clave_admin("anthropic")
    assert (ca.estado, ca.fuente, ca.clave) == ("sin_clave", "archivo", None)


@pytest.mark.parametrize(
    ("contenido", "estado"),
    [(b"", "ilegible"), (b" \n", "ilegible"), (b"\xff\xfe\x00x", "ilegible"), (b"a" * 5000, "ilegible"), (b"a" * 1025, "ilegible"), (b"dos palabras", "invalida"), ("ñandú".encode(), "invalida")],
)
def test_un_archivo_que_existe_pero_no_sirve_es_ilegible_o_invalido(monkeypatch, secretos, contenido, estado):
    monkeypatch.setenv("GEMINI_API_KEY_FILE", str(archivo_con(secretos, "gemini", contenido)))
    ca = proveedores.clave_admin("gemini")
    assert ca.estado == estado


def test_una_carpeta_en_lugar_del_archivo_es_ilegible(monkeypatch, secretos):
    monkeypatch.setenv("JEV_API_KEY_FILE", str(secretos))
    assert proveedores.clave_admin("jev").estado == "ilegible"


def test_el_archivo_se_relee_y_un_reemplazo_atomico_se_ve_aunque_no_cambien_tamano_ni_fecha(monkeypatch, secretos):
    ruta = archivo_con(secretos, "anthropic_api_key", ADMIN)
    monkeypatch.setenv("ANTHROPIC_API_KEY_FILE", str(ruta))
    assert proveedores.clave_admin("anthropic").clave == ADMIN
    estampa = ruta.stat().st_mtime_ns
    nuevo = archivo_con(secretos, "nuevo", OTRA)
    assert len(OTRA) == len(ADMIN)
    os.utime(nuevo, ns=(estampa, estampa))
    os.replace(nuevo, ruta)
    assert ruta.stat().st_mtime_ns == estampa and ruta.stat().st_size == len(ADMIN)
    assert proveedores.clave_admin("anthropic").clave == OTRA


def test_el_estado_de_una_clave_rechazada_se_olvida_cuando_la_clave_cambia(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    assert proveedores.resolver("anthropic").estado == "lista"
    proveedores.registrar_rechazo("anthropic")
    r = proveedores.resolver("anthropic")
    assert r.estado == "rechazada" and r.usable
    monkeypatch.setenv("ANTHROPIC_API_KEY", OTRA)
    assert proveedores.resolver("anthropic").estado == "lista"


def test_un_proveedor_propio_manda_mientras_este_elegido_y_al_quitarlo_vuelve_la_administracion(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    propio = proveedores.agregar("anthropic", PROPIA, "Mi cuenta")
    r = proveedores.resolver("anthropic")
    assert (r.origen, r.clave, r.nombre, r.id) == ("propio", PROPIA, "Mi cuenta", propio.id)
    proveedores.elegir_administracion("redaccion")
    assert proveedores.resolver("anthropic").clave == ADMIN
    proveedores.elegir_propio(propio.id)
    proveedores.quitar(propio.id)
    r = proveedores.resolver("anthropic")
    assert (r.origen, r.clave) == ("administracion", ADMIN)


def test_el_proveedor_de_la_administracion_no_se_puede_quitar():
    for id_ in ("admin-anthropic", "admin-gemini", "admin-jev"):
        with pytest.raises(proveedores.ErrorProveedor) as e:
            proveedores.quitar(id_)
        assert e.value.estado == 403


def test_la_administracion_puede_bloquear_los_proveedores_propios(monkeypatch):
    monkeypatch.setenv("TUTELA2_PROVEEDORES_PROPIOS", "bloqueados")
    assert proveedores.propios_permitidos() is False
    with pytest.raises(proveedores.ErrorProveedor) as e:
        proveedores.agregar("anthropic", PROPIA)
    assert e.value.estado == 403 and proveedores.propios() == []
    monkeypatch.setenv("TUTELA2_PROVEEDORES_PROPIOS", "permitidos")
    assert proveedores.propios_permitidos() is True


def test_hay_un_tope_de_proveedores_propios():
    for n in range(proveedores.MAX_PROPIOS):
        proveedores.agregar("anthropic", f"sk-ant-clave-{n:04d}-de-prueba")
    with pytest.raises(proveedores.ErrorProveedor) as e:
        proveedores.agregar("anthropic", PROPIA)
    assert e.value.estado == 409


def test_una_clave_de_otro_tipo_o_un_modelo_ajeno_se_rechazan_sin_repetir_la_clave():
    for tipo, clave, texto in (
        ("anthropic", "AIzaSECRETO-no-es-de-anthropic", "sk-ant-"),
        ("anthropic", "sk-ant-SECRETO con espacio", "ASCII"),
        ("gemini", "AIza" + "x" * 2000, "demasiado larga"),
        ("gemini", "   ", "vacía"),
    ):
        with pytest.raises(proveedores.ErrorProveedor) as e:
            proveedores.agregar(tipo, clave)
        assert e.value.estado == 422 and texto in str(e.value) and "SECRETO" not in str(e.value) and "xxxx" not in str(e.value)
    with pytest.raises(proveedores.ErrorProveedor) as e:
        proveedores.agregar("anthropic", PROPIA, modelo="gemini-4-argon")
    assert "no permitido" in str(e.value) and PROPIA not in str(e.value)
    assert proveedores.propios() == []


def test_ninguna_clave_sale_en_los_repr_ni_en_el_texto_depurado(monkeypatch, secretos):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    monkeypatch.setenv("GEMINI_API_KEY_FILE", str(archivo_con(secretos, "g", "AIza-clave-de-archivo-de-la-administracion")))
    propio = proveedores.agregar("anthropic", PROPIA)
    for objeto in (propio, proveedores.resolver("anthropic"), proveedores.resolver("gemini"), proveedores.clave_admin("anthropic")):
        texto = repr(objeto)
        assert ADMIN not in texto and PROPIA not in texto and "AIza-clave" not in texto
    sucio = f"x-api-key {ADMIN}; Bearer {PROPIA}; ruta AIza-clave-de-archivo-de-la-administracion"
    limpio = fallos.depurar(sucio)
    assert ADMIN not in limpio and PROPIA not in limpio and "AIza-clave" not in limpio


def test_cliente_para_usa_la_clave_propia_elegida_y_no_la_del_entorno(monkeypatch, sdk):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    assert isinstance(cliente_para(Config()), AnthropicClient)
    assert sdk.instancias[-1].kwargs == {}
    proveedores.agregar("anthropic", PROPIA)
    assert isinstance(cliente_para(Config()), AnthropicClient)
    assert sdk.instancias[-1].kwargs == {"api_key": PROPIA}
    assert os.environ["ANTHROPIC_API_KEY"] == ADMIN


def test_cliente_para_usa_la_clave_de_un_archivo_de_la_administracion(monkeypatch, secretos, sdk):
    monkeypatch.setenv("ANTHROPIC_API_KEY_FILE", str(archivo_con(secretos, "k", ADMIN + "\n")))
    assert isinstance(cliente_para(Config()), AnthropicClient)
    assert sdk.instancias[-1].kwargs == {"api_key": ADMIN}
    archivo_con(secretos, "k", OTRA)
    cliente_para(Config())
    assert sdk.instancias[-1].kwargs == {"api_key": OTRA}


def test_cliente_para_gemini_recibe_la_clave_propia(monkeypatch):
    creados = []
    monkeypatch.setattr(llm, "GeminiClient", lambda **kw: creados.append(kw) or "gemini")
    proveedores.agregar("gemini", "AIza-clave-propia-de-gemini")
    cfg = Config(llm=LLMConfig(proveedor="gemini", modelo="gemini-4-argon"))
    assert cliente_para(cfg) == "gemini" and creados == [{"clave": "AIza-clave-propia-de-gemini"}]


def test_sin_clave_de_la_administracion_ni_propia_el_mensaje_de_siempre(sdk):
    with pytest.raises(ErrorLLM) as e:
        cliente_para(Config())
    assert "Falta la clave de la API de Anthropic (ANTHROPIC_API_KEY)" in str(e.value) and e.value.sin_coste is True
    assert sdk.instancias == []


def test_una_clave_propia_resuelve_la_falta_de_clave_de_la_administracion(sdk):
    proveedores.agregar("anthropic", PROPIA)
    assert isinstance(cliente_para(Config()), AnthropicClient)


def test_un_archivo_de_la_administracion_ilegible_da_un_mensaje_claro_sin_coste(monkeypatch, secretos, sdk):
    monkeypatch.setenv("ANTHROPIC_API_KEY_FILE", str(archivo_con(secretos, "k", b"")))
    with pytest.raises(ErrorLLM) as e:
        cliente_para(Config())
    assert e.value.familia == "clave_ilegible" and e.value.sin_coste is True
    assert "archivo que no se puede leer" in str(e.value) and "administrador" in str(e.value)
    assert sdk.instancias == []


def test_un_rechazo_del_proveedor_con_la_clave_de_la_administracion_dice_a_quien_avisar_y_no_la_repite(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    cfg = Config()
    error = llm._error_proveedor(_AutenticacionFalsa(f"x-api-key {ADMIN} rechazada"), cfg, "apertura")
    assert error.familia == "credenciales"
    assert "administrador del sistema" in str(error) and "Reemplácela en Inteligencia artificial" in str(error)
    assert ADMIN not in str(error) and ADMIN not in (error.detalle or "")
    assert proveedores.resolver("anthropic").estado == "rechazada"


def test_un_rechazo_con_una_clave_propia_la_marca_y_no_la_repite(monkeypatch):
    propio = proveedores.agregar("anthropic", PROPIA)
    error = llm._error_proveedor(_AutenticacionFalsa(f"Authorization: Bearer {PROPIA}"), Config(), "apertura")
    assert "administrador del sistema" not in str(error)
    assert PROPIA not in str(error) and PROPIA not in (error.detalle or "")
    assert proveedores.resolver("anthropic").estado == "rechazada"
    assert propio.estado == "rechazada"


class _AutenticacionFalsa(Exception):
    status_code = 401


def test_jev_usa_la_clave_propia_elegida_y_la_de_la_administracion_en_su_defecto(monkeypatch, secretos):
    cfg = Config()
    cfg.jev.modo = "sombra"
    assert jev.cliente_jev(cfg) is None
    monkeypatch.setenv("JEV_API_KEY_FILE", str(archivo_con(secretos, "j", "jev-clave-de-la-administracion")))
    assert jev.cliente_jev(cfg).clave == "jev-clave-de-la-administracion"
    proveedores.agregar("jev", "jev-clave-propia-del-usuario")
    assert jev.cliente_jev(cfg).clave == "jev-clave-propia-del-usuario"
    assert jev.estado_clave() == (True, False)
    cfg.jev.modo = "apagado"
    assert jev.cliente_jev(cfg) is None


def test_la_eleccion_de_jev_es_independiente_de_la_de_redaccion(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    monkeypatch.setenv("JEV_API_KEY", "jev-clave-de-la-administracion")
    proveedores.agregar("gemini", "AIza-clave-propia-de-gemini")
    assert proveedores.resolver("gemini").origen == "propio"
    assert proveedores.resolver("anthropic").origen == "administracion"
    assert proveedores.resolver("jev").origen == "administracion"


def test_un_rechazo_de_jev_con_su_clave_se_recuerda(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "jev-clave-de-la-administracion")
    cliente = jev.cliente_jev(types.SimpleNamespace(**{"jev": types.SimpleNamespace(modo="sombra", timeout_s=5)}))
    cliente.al_rechazar()
    assert proveedores.resolver("jev").estado == "rechazada"


def test_el_modelo_de_jev_lo_fija_la_administracion_o_el_proveedor_propio(monkeypatch, tmp_path):
    assert cfgmod.cargar(tmp_path).jev.modelo == "jev-latest"
    monkeypatch.setenv("TUTELA2_JEV_MODELO", "jev-2026-12")
    assert cfgmod.cargar(tmp_path).jev.modelo == "jev-2026-12"
    proveedores.agregar("jev", "jev-clave-propia-del-usuario", modelo="jev-propio")
    assert cfgmod.cargar(tmp_path).jev.modelo == "jev-propio"
    monkeypatch.setenv("TUTELA2_JEV_MODELO", "modelo con espacios")
    proveedores.elegir_administracion("jev")
    assert cfgmod.cargar(tmp_path).jev.modelo == "jev-latest"


def test_el_proveedor_propio_elegido_fija_el_tipo_y_el_modelo_de_la_redaccion(tmp_path):
    assert cfgmod.cargar(tmp_path).llm.proveedor == "anthropic"
    proveedores.agregar("gemini", "AIza-clave-propia-de-gemini", modelo="gemini-4-hydrogen")
    cfg = cfgmod.cargar(tmp_path)
    assert (cfg.llm.proveedor, cfg.llm.modelo) == ("gemini", "gemini-4-hydrogen")
    proveedores.agregar("anthropic", PROPIA, modelo="claude-opus-5-5")
    cfg = cfgmod.cargar(tmp_path)
    assert (cfg.llm.proveedor, cfg.llm.modelo) == ("anthropic", "claude-opus-5-5")
    proveedores.elegir_administracion("redaccion")
    assert cfgmod.cargar(tmp_path).llm.modelo == "claude-sonnet-5-5"


def test_el_proveedor_de_prueba_manda_sobre_cualquier_proveedor_propio(monkeypatch, tmp_path):
    monkeypatch.setenv("TUTELA2_PROVEEDOR", "fake")
    proveedores.agregar("gemini", "AIza-clave-propia-de-gemini")
    assert cfgmod.cargar(tmp_path).llm.proveedor == "fake"


def test_un_reinicio_olvida_los_propios_y_vuelve_la_administracion(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", ADMIN)
    proveedores.agregar("anthropic", PROPIA)
    proveedores.agregar("jev", "jev-clave-propia-del-usuario")
    proveedores.reiniciar()
    assert proveedores.propios() == [] and proveedores.resolver("anthropic").clave == ADMIN
    assert proveedores.activo("redaccion") is None and proveedores.activo("jev") is None
