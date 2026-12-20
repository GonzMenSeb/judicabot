from __future__ import annotations

import operator
from datetime import date
from typing import Annotated, Any, Literal, Optional, TypedDict, get_args

import re

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from tutela2 import fechas, marcadores_reparto

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")


def limpiar_control(v: Any) -> Any:
    if isinstance(v, str):
        return _CONTROL.sub("", v)
    if isinstance(v, dict):
        return {k: limpiar_control(x) for k, x in v.items()}
    if isinstance(v, list):
        return [limpiar_control(x) for x in v]
    return v


class _SinControl(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _sin_control(cls, v: Any) -> Any:
        return limpiar_control(v) if isinstance(v, dict) else v


Rol = Literal[
    "acta_reparto_1a",
    "acta_reparto_2a",
    "escrito_tutela",
    "subsanacion",
    "auto_admisorio",
    "auto_inadmisorio",
    "auto_vinculacion",
    "contestacion",
    "fallo_a_quo",
    "impugnacion",
    "auto_concede_impugnacion",
    "notificacion",
    "correo",
    "memorial",
    "indice",
    "anexo",
    "producto_despacho",
    "otro",
]


class Pagina(_SinControl):
    n: int
    texto: str
    ocr: bool = False
    sin_texto: bool = False
    ruido: bool = False


class Doc(BaseModel):
    doc_id: str
    ruta: str
    nombre: str
    instancia: Literal["1a", "2a"]
    rol: Rol
    sha256: str
    paginas: list[Pagina]
    ruido: bool = False
    motivo_ruido: str = ""
    cuis: list[str] = []
    evidencia: str = ""
    rol_origen: Literal["contenido", "usuario", "jev"] = "contenido"
    jev_rol: Optional[str] = None
    jev_confianza: Optional[float] = None
    jev_umbral: Optional[float] = None
    jev_probabilidades: dict[str, float] = {}
    motivo_ilegible: str = ""
    rol_si_es_del_caso: Optional[Rol] = None
    motivo_pertenencia: str = ""

    def texto(self) -> str:
        return "\n".join(p.texto for p in self.paginas)


class Fechas(BaseModel):
    admision: Optional[str] = None
    fallo_a_quo: Optional[str] = None
    notificacion_fallo: Optional[str] = None
    impugnacion: Optional[str] = None
    concesion_impugnacion: Optional[str] = None
    reparto_2a: Optional[str] = None


class Metadatos(_SinControl):
    cui_1a: Optional[str] = None
    cui_2a: Optional[str] = None
    juzgado_a_quo: Optional[str] = None
    accionante: Optional[str] = None
    accionadas: list[str] = []
    vinculadas: list[str] = []
    impugnante: Optional[str] = None
    impugnante_rol: Optional[Literal["accionante", "accionada", "vinculada", "otro"]] = None
    derechos_invocados: list[str] = []
    decision_a_quo: Optional[str] = None
    fechas: Fechas = Fechas()
    impugnantes: list[str] = []
    resultado_a_quo: Optional[str] = None
    resultado_a_quo_se: Optional[str] = None
    accionante_tratamiento: Optional[str] = None
    accionante_identificacion: Optional[str] = None
    juez_a_quo_nombres: Optional[str] = None
    juez_a_quo_apellidos: Optional[str] = None
    genero_accionadas: Optional[Literal["m", "f"]] = None
    genero_vinculadas: Optional[Literal["m", "f"]] = None
    juzgado_a_quo_numero: Optional[int] = None
    juzgado_a_quo_funcion: Optional[Literal["conocimiento", "control_garantias"]] = None
    juzgado_a_quo_letras: Optional[str] = None
    juzgado_a_quo_plural: bool = False
    juzgado_a_quo_derivado: bool = False
    accionantes: list[str] = []
    agente_oficioso: Optional[str] = None
    agente_oficioso_genero: Optional[Literal["f", "m"]] = None

    @field_validator("*", mode="before")
    @classmethod
    def _vacio_es_none(cls, v: Any, info: ValidationInfo) -> Any:
        if v == "" and cls.model_fields[info.field_name].default is None:
            return None
        return v

    @field_validator(*marcadores_reparto.CAMPOS_DE_UN_NOMBRE, *marcadores_reparto.CAMPOS_DE_VARIOS_NOMBRES, mode="before")
    @classmethod
    def _sin_marcadores_de_reparto(cls, v: Any, info: ValidationInfo) -> Any:
        """Los marcadores del sistema de reparto (#266) no son parte del nombre: los casos ya leídos se limpian al abrirlos, sin reescribir caso.json."""
        limpio = marcadores_reparto.limpiar_campo(v)
        if limpio == "" and cls.model_fields[info.field_name].default is None:
            return None
        return limpio

    def para_el_modelo(self) -> dict[str, Any]:
        """Los metadatos como los recibe el modelo: la agencia oficiosa solo viaja cuando el despacho la confirmó."""
        fuera = {"accionantes", *(() if self.agente_oficioso else ("agente_oficioso", "agente_oficioso_genero"))}
        return self.model_dump(mode="json", exclude=fuera)


class Ingesta(BaseModel):
    documentos: list[Doc]
    docs_ajenos: list[str] = []
    docs_revisar: list[str] = []
    faltantes: list[str] = []
    alertas: list[str] = []
    esperados_faltantes: list[str] = []
    alertas_lectura: list[str] = []
    alertas_servidor: list[str] = []
    ignorados: list[str] = []
    metadatos: Metadatos = Metadatos()
    llamadas_jev: list[dict] = []
    accionadas_corregidas: bool = False

    @property
    def completo(self) -> bool:
        return not self.faltantes

    def documentos_sin_lectura(self) -> list[Doc]:
        """Documentos recibidos que el modelo no podrá leer ni en parte y que ningún rol cubre: escaneados sin texto legible o dañados.

        Pueden ser la pieza que figura como faltante y el código no puede saberlo. Con un rol fijado por el usuario,
        o con uno de las piezas obligatorias, ya se tratan como parte del expediente (``obligatorios_sin_texto``)."""
        fuera = {*self.docs_ajenos, *self.docs_revisar}
        return [
            d
            for d in self.documentos
            if d.rol == "otro"
            and d.rol_origen != "usuario"
            and not d.ruido
            and d.doc_id not in fuera
            and not any(not p.sin_texto and p.texto.strip() for p in d.paginas)
        ]

    def textos_visibles(self) -> list[str]:
        return [
            p.texto
            for d in self.documentos
            if not (d.ruido or d.doc_id in self.docs_ajenos or d.rol == "producto_despacho")
            for p in d.paginas
            if not p.ruido
        ]


class Evento(BaseModel):
    fecha: Optional[str] = Field(None, description="Fecha ISO AAAA-MM-DD si consta")
    hecho: str
    doc_id: str
    cita_literal: str = Field(description="Fragmento literal copiado del documento fuente que respalda el hecho")


class Reparo(BaseModel):
    id: str = Field(description="Identificador corto: R1, R2, ...")
    sintesis: str
    doc_id: str
    cita_literal: str = Field(description="Fragmento literal del escrito de impugnación")


class Contestacion(BaseModel):
    entidad: str
    silencio: bool = False
    texto: str = Field(description="Párrafo en prosa corrida, tercera persona; cierra con la pretensión defensiva o con 'guardó absoluto silencio'")


def _todos_requeridos(schema: dict[str, Any]) -> None:
    schema["required"] = list(schema.get("properties", {}))


def _reparo_ids_requerido(schema: dict[str, Any]) -> None:
    """El campo conserva su valor por defecto al validar, pero el esquema que ve el modelo lo pide siempre: con un campo
    opcional, la salida estructurada puede omitirlo y todos los párrafos llegan sin los reparos que tratan."""
    schema["required"] = list(dict.fromkeys([*schema.get("required", []), "reparo_ids"]))


_DESCRIPCION_REPARO_IDS = (
    "Identificadores (R1, R2, ...) de los reparos que trata; vacío solo si no trata ninguno (por ejemplo, la procedibilidad)"
)


class MetadatosLLM(BaseModel):
    model_config = ConfigDict(json_schema_extra=_todos_requeridos)

    juzgado_a_quo: str = Field("", description="Nombre del juzgado de primera instancia; vacío si no consta")
    accionante: str = Field("", description="Nombre completo del accionante; vacío si no consta")
    accionadas: list[str] = Field([], description="Entidades o personas accionadas")
    vinculadas: list[str] = Field([], description="Entidades o personas vinculadas")
    impugnante: str = Field("", description="Quien interpuso la impugnación; vacío si no consta")
    impugnante_rol: Literal["accionante", "accionada", "vinculada", "otro", ""] = Field(
        "", description="Calidad del impugnante en el trámite; vacío si no consta"
    )
    derechos_invocados: list[str] = Field(
        [], description="Derechos fundamentales que invoca el escrito de tutela, nombres cortos en minúscula"
    )
    decision_a_quo: str = Field(
        "",
        description="Cláusula de máximo veinte palabras, en pasado, que completa 'mediante el cual ...' y empieza con "
        "el verbo de la decisión: 'amparó ...', 'negó el amparo ...', 'declaró improcedente ...'",
    )
    impugnantes: list[str] = Field(
        [],
        description="Una frase por impugnante con su calidad y documento de identificación tal como constan, p. ej. "
        "'la ciudadana Nombre Apellido identificada con C.C. 1.234.567'",
    )
    resultado_a_quo: str = Field(
        "",
        description="Decisión principal de primera instancia en voz activa, pasado y tercera persona del singular, "
        "para ir tras 'que' ('declaró improcedente la acción de tutela', 'amparó los derechos fundamentales al "
        "mínimo vital y a la salud'); sin órdenes; máximo treinta palabras",
    )
    resultado_a_quo_se: str = Field(
        "",
        description="La misma decisión como cláusula para ir tras 'se', en pasiva refleja que concuerda en número "
        "con su objeto ('ampararon los derechos fundamentales al mínimo vital y a la salud invocados por la "
        "accionante', 'declaró improcedente el amparo constitucional'); sin órdenes; máximo treinta palabras",
    )
    accionante_tratamiento: str = Field(
        "", description="Tratamiento del accionante con artículo, en minúscula: 'la señora', 'el señor', 'la sociedad'"
    )
    accionante_identificacion: str = Field(
        "",
        description="Identificación del accionante como consta, p. ej. 'identificada con cédula de ciudadanía "
        "1.000.000.000', concordando en género con el tratamiento; vacío si no consta",
    )
    juez_a_quo_nombres: str = Field("", description="Nombres de quien firma el fallo de primera instancia; vacío si no consta")
    juez_a_quo_apellidos: str = Field("", description="Apellidos de quien firma el fallo de primera instancia; vacío si no consta")
    genero_accionadas: Literal["m", "f", ""] = Field(
        "", description="Género gramatical con que el fallo se refiere a las accionadas; vacío si no se puede determinar"
    )
    genero_vinculadas: Literal["m", "f", ""] = Field(
        "", description="Género gramatical con que el fallo se refiere a las vinculadas; vacío si no se puede determinar"
    )

    @field_validator("*", mode="before")
    @classmethod
    def _normalizar(cls, v: Any, info: ValidationInfo) -> Any:
        if v is None:
            return [] if isinstance(cls.model_fields[info.field_name].default, list) else ""
        if info.field_name in ("impugnante_rol", "genero_accionadas", "genero_vinculadas") and isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("accionante", "accionadas", "vinculadas", mode="before")
    @classmethod
    def _sin_marcadores_de_reparto(cls, v: Any) -> Any:
        """Si el modelo copia el nombre del acta con los marcadores del sistema de reparto (#266), no llegan a los metadatos."""
        return marcadores_reparto.limpiar_campo(v)


class AperturaLLM(_SinControl):
    metadatos: MetadatosLLM
    cronologia: list[Evento]
    antecedentes_hechos: str = Field(description="Hechos y pretensiones en prosa corrida, tercera persona; párrafos separados por línea en blanco")
    contestaciones: list[Contestacion]
    sentencia_impugnada: str = Field(description="Decisión del a quo y su ratio, requisito por requisito, en prosa")
    impugnacion: str = Field(description="Un párrafo por reparo y cierre con la petición concreta")
    reparos: list[Reparo]
    pruebas_nuevas_2a: list[str] = []


class CitaPropuesta(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _sin_regla_en_lo_guardado(cls, v: Any) -> Any:
        """``regla`` es obligatoria en lo que se le pide al modelo, pero lo guardado antes de ella sigue siendo legible."""
        return {"regla": "", **v} if isinstance(v, dict) else v

    id: str = Field(description="Identificador del marcador: c1, c2, ...")
    sentencia: str = Field(description="Identificador de la sentencia de la Corte Constitucional, p. ej. 'T-200 de 2022' o 'SU-082/95'")
    regla: str = Field(
        description="La regla jurídica que esta sentencia respalda, en una sola oración con tus palabras (máximo cuarenta palabras); "
        "con ella el sistema ubica el pasaje en la sentencia"
    )
    texto_citado: str = Field(
        description="Fragmento literal de la sentencia, solo si lo recuerdas palabra por palabra; si no, déjalo vacío y el sistema "
        "lo toma de la sentencia. Nunca lo parafrasees"
    )
    reparo_ids: list[str] = []


class BloqueLLM(BaseModel):
    model_config = ConfigDict(json_schema_extra=_reparo_ids_requerido)

    titulo: str
    reparo_ids: list[str] = Field([], description=_DESCRIPCION_REPARO_IDS)
    texto: str = Field(description="Prosa doctrinal con marcadores [[CITA:id]] donde se invoca cada sentencia")
    banco_id: Optional[str] = None


class ConsideracionesLLM(_SinControl):
    citas: list[CitaPropuesta] = Field(
        description="Las sentencias que respaldan las reglas de los bloques, decididas antes de redactarlos: nunca vacío"
    )
    procedibilidad: str = Field(description="Marco doctrinal de procedibilidad elegido según los reparos, sin aplicarlo al caso")
    bloques: list[BloqueLLM]


class CitaVerificada(BaseModel):
    id: str
    sentencia_original: str
    sentencia_norm: Optional[str] = None
    tipo: Optional[str] = None
    numero: Optional[int] = None
    anio: Optional[int] = None
    texto_citado: str
    reparo_ids: list[str] = []
    en_dataset: bool = False
    mp_dataset: Optional[str] = None
    fecha_dataset: Optional[str] = None
    radicado_dataset: Optional[str] = None
    url: Optional[str] = None
    pagina_ok: bool = False
    relatoria: Optional[Literal["no_publicada", "inaccesible"]] = None
    cobertura: Optional[float] = None
    n_palabras: int = 0
    seccion: Optional[Literal["mayoria", "salvamento", "desconocida"]] = None
    estado: Literal["ok", "alerta", "rechazada"] = "rechazada"
    motivos: list[str] = []
    pasaje_cercano: Optional[str] = None
    regla: str = ""
    resolucion: Optional[Literal["sistema", "sistema_a_revisar", "confirmada", "sin_relevancia", "sin_mayoria"]] = None
    """Solo para las citas cuyo pasaje eligió el código (el modelo no entregó texto, o copió uno que el sistema ya había ofrecido):
    ``sistema`` si el pasaje se acerca a la regla lo bastante para contar, ``sistema_a_revisar`` si trata la regla pero no llega a esa
    barra (queda «para revisar» y no cuenta), ``confirmada`` si el juez confirmó ese pasaje (cuenta como verificada y sigue marcada),
    ``sin_relevancia`` si ninguno trataba la regla, ``sin_mayoria`` si no se pudo delimitar la decisión de la mayoría."""
    regla_evaluada: str = ""
    """La regla contra la que el sistema midió la cercanía del pasaje cuando no es ``regla``: si el modelo copió un pasaje que el
    sistema ya había ofrecido y reescribió la regla a su medida, aquí queda la regla original del intento anterior."""
    copiado_del_sistema: bool = False
    """El modelo entregó como texto un pasaje que el sistema ya había ofrecido o elegido en el intento anterior."""
    _cobertura_anulada: bool = PrivateAttr(default=False)

    @property
    def pasaje_del_sistema(self) -> bool:
        return self.resolucion == "sistema"

    @property
    def pasaje_del_sistema_a_revisar(self) -> bool:
        return self.resolucion == "sistema_a_revisar"

    @property
    def confirmada_por_el_juez(self) -> bool:
        return self.resolucion == "confirmada"


RolParte = Literal["accionante", "accionada", "vinculada", "otro"]
TipoPoder = Literal["poder", "sustitucion", "certificado_existencia"]
_ROLES_PARTE = get_args(RolParte)
_TIPOS_PODER = get_args(TipoPoder)


def _clave_enum(v: Any) -> Any:
    if not isinstance(v, str):
        return v
    return _SEPARADORES.sub("_", v.strip().lower().translate(_SIN_TILDES)).strip("_")


def _rol_parte(v: Any) -> Any:
    clave = _clave_enum(v)
    if isinstance(clave, str) and clave not in _ROLES_PARTE:
        singular = clave.rstrip("s")
        return singular if singular in _ROLES_PARTE else clave
    return clave


def _tipo_poder(v: Any) -> Any:
    clave = _clave_enum(v)
    if isinstance(clave, str) and clave not in _TIPOS_PODER:
        if clave.startswith("sustitu"):
            return "sustitucion"
        if clave.startswith("certificado"):
            return "certificado_existencia"
    return clave


_RolParteLLM = Annotated[RolParte, BeforeValidator(_rol_parte)]
_TipoPoderLLM = Annotated[TipoPoder, BeforeValidator(_tipo_poder)]


class EvidenciaDoc(BaseModel):
    """Fragmento del expediente que el código comprobó en una página concreta."""

    doc_id: str
    pagina: int
    cita: str
    cobertura: float = 0.0
    ocr: bool = False
    inicio: Optional[int] = None
    fin: Optional[int] = None


class Cadena(BaseModel):
    """Si quien otorgó el poder de una persona jurídica figura como su representante en el certificado de existencia."""

    estado: Literal["confirmada", "contradicha", "sin_certificado", "no_aplica"] = "no_aplica"
    otorgante: str = ""
    cargo: str = ""
    evidencia: Optional[EvidenciaDoc] = None


class Poder(BaseModel):
    tipo: TipoPoder
    evidencia: EvidenciaDoc
    otorgante: str = ""
    parte: str = ""
    cadena: Cadena = Field(default_factory=Cadena)


class Apoderado(BaseModel):
    """Abogado identificado en el expediente; cédula y tarjeta solo si constan tal cual en una página verificada."""

    id: str
    nombre: str
    parte: str
    rol_parte: RolParte = "otro"
    tipo_persona: Literal["natural", "juridica"] = "natural"
    cedula: Optional[str] = None
    tarjeta: Optional[str] = None
    cedula_fuente: Optional[EvidenciaDoc] = None
    menciones: list[EvidenciaDoc] = []
    poderes: list[Poder] = []
    ajenos: list[Poder] = []
    motivos: list[str] = []


class ParteSinApoderado(BaseModel):
    nombre: str
    rol_parte: RolParte = "otro"
    nota: str = ""


class Identificacion(BaseModel):
    """Resultado del nodo apoderados: lo que el código comprobó de la propuesta del modelo."""

    version: int = 1
    ingesta_sha: str = ""
    metadatos_sha: str = ""
    """Huella de las partes de los metadatos con que se cotejó (``apoderados.huella_partes``)."""
    apoderados: list[Apoderado] = []
    sin_apoderado: list[ParteSinApoderado] = []
    alertas: list[str] = []
    documentos_revisados: int = 0


class _EstrictoLLM(BaseModel):
    """Salida estricta del modelo: todos los campos son requeridos y un nulo pasa al valor vacío del campo."""

    model_config = ConfigDict(json_schema_extra=_todos_requeridos)

    @field_validator("*", mode="before")
    @classmethod
    def _sin_nulos(cls, v: Any, info: ValidationInfo) -> Any:
        if v is None:
            campo = cls.model_fields[info.field_name]
            return campo.get_default(call_default_factory=True)
        return v


class ParteLLM(_EstrictoLLM):
    nombre: str = Field("", description="Nombre de la parte tal como figura en METADATOS")
    rol_parte: _RolParteLLM = Field("otro", description="Calidad de la parte en el trámite de tutela")
    con_abogado: bool = Field(
        False, description="Verdadero si la parte actúa en el expediente por medio de abogado o apoderado judicial"
    )


class MencionLLM(_EstrictoLLM):
    doc_id: str = Field("", description="doc_id del documento donde actúa el abogado")
    pagina: int = Field(0, description="Número de la página, según el marcador [p. N]")
    cita: str = Field("", description="Fragmento literal de esa página, de 8 a 60 palabras, que contiene el nombre del abogado")


class PoderLLM(_EstrictoLLM):
    tipo: _TipoPoderLLM = Field(
        "poder",
        description="'poder' si la parte lo otorga al abogado, 'sustitucion' si otro abogado le sustituye el poder, "
        "'certificado_existencia' si el certificado de existencia y representación lo inscribe como apoderado",
    )
    doc_id: str = Field("", description="doc_id del documento que contiene el poder, la sustitución o el certificado")
    pagina: int = Field(0, description="Número de la página, según el marcador [p. N]")
    cita: str = Field(
        "", description="Fragmento literal de esa página, de 8 a 60 palabras, que contiene el nombre del abogado"
    )
    otorgante: str = Field("", description="Nombre de quien otorga o sustituye el poder, tal como consta; vacío si no consta")
    cargo_otorgante: str = Field(
        "",
        description="Calidad en que firma el otorgante ('representante legal', 'gerente', 'en nombre propio', "
        "'apoderado principal'); vacío si no consta",
    )
    certificado_doc_id: str = Field(
        "",
        description="Si la parte es una persona jurídica, doc_id del certificado de existencia y representación que "
        "nombra al otorgante; vacío si no hay",
    )
    certificado_pagina: int = Field(0, description="Página de ese certificado que nombra al otorgante; 0 si no hay")


class AbogadoLLM(_EstrictoLLM):
    nombre: str = Field("", description="Nombre completo del abogado tal como consta en el expediente")
    parte: str = Field("", description="Parte que representa, escrita exactamente como en METADATOS")
    cedula_texto: str = Field(
        "", description="Cédula de ciudadanía del abogado tal como está escrita, con sus puntos y espacios; vacío si no consta"
    )
    tarjeta_texto: str = Field(
        "", description="Número de tarjeta profesional tal como está escrito, sin el rótulo 'T.P.'; vacío si no consta"
    )
    menciones: list[MencionLLM] = Field([], description="Páginas donde el abogado actúa: escritos que firma o presenta")
    poderes: list[PoderLLM] = Field(
        [], description="Cada poder, sustitución o certificado que lo faculta para representar a la parte"
    )


class ApoderadosLLM(_EstrictoLLM):
    partes: list[ParteLLM] = Field([], description="Todas las partes del trámite, con o sin abogado")
    abogados: list[AbogadoLLM] = Field([], description="Un elemento por cada abogado y parte que representa")


class ParrafoLLM(BaseModel):
    model_config = ConfigDict(json_schema_extra=_reparo_ids_requerido)

    reparo_ids: list[str] = Field([], description=_DESCRIPCION_REPARO_IDS)
    texto: str = Field(description="Prosa argumentativa; solo puede citar con marcadores [[CITA:id]] de citas ya verificadas")


class CasoConcretoLLM(_SinControl):
    problema_juridico: str
    parrafos: list[ParrafoLLM]
    conclusion: str


class DisposicionReparo(BaseModel):
    reparo_id: str
    disposicion: Literal["ACOGE", "DESESTIMA", "ACOGE_PARCIAL", "REFORMULA", "ABSORBIDO"] = "ACOGE"
    nota: str = ""


class DisposicionDerecho(BaseModel):
    derecho: str
    disposicion: Literal["AMPARA", "NIEGA", "SIN_PRONUNCIAMIENTO"] = "AMPARA"


PLAZO_MAXIMO = 999_999  # ``letras.numero_a_letras`` no escribe 1.000.000 ni más


class Plazo(BaseModel):
    n: int = 48
    unidad: Literal["horas_habiles", "dias_habiles", "horas", "dias"] = "horas_habiles"


class Orden(BaseModel):
    verbo: Literal["ORDENAR", "PREVENIR", "ADVERTIR"] = "ORDENAR"
    destinatario: str
    via_representante: bool = True
    conducta: str
    plazo: Plazo = Plazo()
    condicion: str = ""
    literales: list[str] = []
    mismo_termino: bool = False


class Compulsa(BaseModel):
    organo: str = "Comisión Seccional de Disciplina Judicial de Antioquia"
    respecto_de: str
    hechos_ref: str = ""


class DatosAuto(_SinControl):
    fecha: Optional[str] = None
    fecha_reparto: Optional[str] = None
    accionante: Optional[str] = None
    accionada: Optional[str] = None
    firmante: Optional[str] = None
    cargo_firmante: Optional[str] = None
    accionada_revisada: bool = False
    agente_oficioso: Optional[str] = None
    agente_oficioso_genero: Optional[Literal["f", "m"]] = None

    @field_validator("accionante", "accionada", "firmante", "cargo_firmante", "agente_oficioso", "agente_oficioso_genero", mode="before")
    @classmethod
    def _texto_sin_espacios(cls, v: Any) -> Any:
        return (v.strip() or None) if isinstance(v, str) else v

    @field_validator("accionante", "agente_oficioso", mode="after")
    @classmethod
    def _nombre_sin_marcadores_de_reparto(cls, v: Optional[str]) -> Optional[str]:
        return (marcadores_reparto.limpiar_nombre(v) or None) if v else v

    @field_validator("accionada", mode="after")
    @classmethod
    def _accionadas_sin_marcadores_de_reparto(cls, v: Optional[str]) -> Optional[str]:
        return (marcadores_reparto.limpiar_lista_con_punto_y_coma(v) or None) if v else v

    @field_validator("fecha", "fecha_reparto", mode="before")
    @classmethod
    def _fecha_valida(cls, v: Any, info: ValidationInfo) -> Any:
        if isinstance(v, str):
            v = v.strip() or None
        if v is None:
            return None
        motivo = fechas.error_de_fecha(v, fechas.AUTO if info.field_name == "fecha" else fechas.REPARTO)
        if motivo is not None:
            raise PydanticCustomError("fecha_invalida", "{motivo}", {"motivo": motivo})
        return v


CLAVES_NUMERAL = ("resultado", "sustitutiva", "negacion", "prevenir", "desvincular", "compulsa", "confirmacion", "notificar", "remitir")


class NumeralesEstandar(BaseModel):
    notificar: bool = True
    remitir_corte: bool = True


_BLOQUE_CITADO = "▎"
_ESPACIOS = re.compile(r"\s+")
_SEPARADORES = re.compile(r"[\s_\-]+")
_SIN_TILDES = str.maketrans("áéíóúü", "aeiouu")
DECIDIDO_POR_PLACEHOLDERS = frozenset({"john doe", "prueba", "caso sintetico"})
MSG_DECIDIDO_POR_VACIO = "Decidido por está vacío: en la declaración de uso de IA constará «no consta»."
MSG_DECIDIDO_POR_PLACEHOLDER = "Decidido por parece un valor de prueba: confirme que sea el nombre de quien decide."
MSG_MISMO_TERMINO = (
    "«Mismo término» de la orden {n}: no hay una orden anterior con plazo a la que referirse. "
    "Desmárquelo y fije un plazo propio, o revise el orden de los numerales."
)
MSG_DERECHOS_AMPARAR = "Al amparar, deje al menos un derecho en «Ampara» (si no hay ninguno, agréguelo en «Otro derecho»)."
MSG_CONFIRMA_CON_REPAROS_ACOGIDOS = (
    "Con «Confirmar» la impugnación no prospera, pero {reparos} {estan} acogido{s} (disposición «Acoge» o «Acoge parcialmente»): "
    "el fallo diría que {prospera}. Cambie {cambie} o el resultado."
)
MSG_REVOCA_CON_TODOS_DESESTIMADOS = (
    "Con «Revocar» la impugnación prospera, pero {reparos} {estan} desestimado{s}: el fallo diría que {ninguno}. "
    "Revise las disposiciones o el resultado."
)
MSG_DERECHOS_NEGAR_AMPARA = (
    "Con «Negar el amparo» no aparecen en el RESUELVE los derechos en «Ampara»: {lista}. "
    "Para amparar unos derechos y negar otros, elija «Amparar» y marque «Niega» en los que se niegan."
)
MSG_ALCANCE_SIN_CUANTO = "Con un alcance parcial, complete «en cuanto…» con lo que se revoca o modifica de la sentencia."
MSG_CONFIRMAR_CON_AMPLIADO = (
    "Con «Confirmar» se confirma toda la sentencia: no admite alcance parcial, «frente a», otros pronunciamientos ni puntos "
    "confirmados. Elija «Revocar» o «Modificar», o quite esos campos."
)
MSG_PRONUNCIAMIENTO_SIN_SENTIDO = "El pronunciamiento {n} no indica qué se decide (AMPARAR, NEGAR, ...)."
MSG_PUNTO_VACIO = "Hay un punto a confirmar vacío."
MSG_EN_LO_DEMAS_TOTAL = (
    "Con «Revocar» toda la sentencia no queda nada que confirmar: elija «Solo un numeral o aspecto» en el alcance "
    "o quite la confirmación."
)
MSG_SIN_FRENTE_A = (
    "Hay varios pronunciamientos y {lista} no indica{n} frente a quién se decide: sin entidad, el numeral abarca a todas "
    "las partes. Indique a quién alcanza cada uno."
)
MSG_ENTIDAD_REPETIDA = "{entidad} aparece en más de un pronunciamiento."


def colapsar_texto(v: Any) -> Any:
    if not isinstance(v, str):
        return v
    return _ESPACIOS.sub(" ", limpiar_control(v).replace(_BLOQUE_CITADO, " ")).strip()


def _colapsar_en_listas(items: list[Any], clave: str) -> list[Any]:
    return [
        {**x, clave: [colapsar_texto(t) for t in x[clave]]} if isinstance(x, dict) and isinstance(x.get(clave), list) else x
        for x in items
    ]


def _colapsar_en(items: Any, clave: str) -> Any:
    if not isinstance(items, list):
        return items
    return [{**x, clave: colapsar_texto(x[clave])} if isinstance(x, dict) and clave in x else x for x in items]


def normalizar_decision(d: Any) -> Any:
    if not isinstance(d, dict):
        return d
    salida = limpiar_control(d)
    for campo in ("eje", "instruccion"):
        if campo in salida:
            salida[campo] = colapsar_texto(salida[campo])
    if isinstance(salida.get("numerales_libres"), list):
        salida["numerales_libres"] = [colapsar_texto(t) for t in salida["numerales_libres"]]
    for campo, clave in (("por_reparo", "nota"), ("ordenes", "conducta")):
        if campo in salida:
            salida[campo] = _colapsar_en(salida[campo], clave)
    if isinstance(salida.get("alcance"), dict):
        salida["alcance"] = {k: colapsar_texto(v) if k in ("numeral", "en_cuanto") else v for k, v in salida["alcance"].items()}
    if isinstance(salida.get("confirmacion"), dict) and isinstance(salida["confirmacion"].get("puntos"), list):
        salida["confirmacion"] = {**salida["confirmacion"], "puntos": [colapsar_texto(t) for t in salida["confirmacion"]["puntos"]]}
    if isinstance(salida.get("frente_a"), list):
        salida["frente_a"] = [colapsar_texto(t) for t in salida["frente_a"]]
    if isinstance(salida.get("pronunciamientos"), list):
        salida["pronunciamientos"] = _colapsar_en_listas(salida["pronunciamientos"], "frente_a")
    return salida


def _colapsado(item: Any, campo: str) -> Any:
    actual = getattr(item, campo)
    nuevo = colapsar_texto(actual)
    return item if nuevo == actual else item.model_copy(update={campo: nuevo})


ResultadoDecision = Literal["CONFIRMAR", "REVOCAR", "MODIFICAR"]
SustitutivaDecision = Literal[
    "AMPARAR",
    "NEGAR",
    "IMPROCEDENTE",
    "CARENCIA_HECHO_SUPERADO",
    "CARENCIA_DANO_CONSUMADO",
    "CARENCIA_SOBREVINIENTE",
]


class Alcance(BaseModel):
    """Qué parte de la sentencia de primera instancia revoca o modifica el Despacho; sin parcial, toda ella."""

    tipo: Literal["TOTAL", "PARCIAL"] = "TOTAL"
    numeral: str = ""
    en_cuanto: str = ""


class Pronunciamiento(BaseModel):
    """Otro pronunciamiento de la decisión, dirigido a las entidades de ``frente_a``."""

    sentido: Optional[SustitutivaDecision] = None
    frente_a: list[str] = []


class Confirmacion(BaseModel):
    """Lo que el Despacho confirma del a quo: «en lo demás» y/o puntos concretos (la desvinculación, la temeridad…)."""

    en_lo_demas: bool = False
    puntos: list[str] = []

    @property
    def vacia(self) -> bool:
        return not self.en_lo_demas and not any(p.strip() for p in self.puntos)


_EXTENSIONES_DEL_RESUELVE = ("alcance", "frente_a", "pronunciamientos", "confirmacion")


def con_texto(items: list[str]) -> list[str]:
    return [x.strip() for x in items if x.strip()]


def _sin_articulo_de_entidad(texto: str) -> str:
    return re.sub(r"^(?:el|la|los|las)\s+", "", _ESPACIOS.sub(" ", texto.strip()), flags=re.IGNORECASE).casefold()


def _lista_ids(ids: list[str]) -> str:
    return ", ".join(ids[:-1]) + f" y {ids[-1]}" if len(ids) > 1 else ids[0]


class Decision(_SinControl):
    accion: Literal["decidir", "rehacer_apertura", "rehacer_consideraciones"]
    instruccion: str = ""
    resultado: Optional[ResultadoDecision] = None
    alcance: Alcance = Alcance()
    sustitutiva: Optional[SustitutivaDecision] = None
    causal: Optional[str] = None
    frente_a: list[str] = []
    pronunciamientos: list[Pronunciamiento] = []
    eje: str = ""
    por_reparo: list[DisposicionReparo] = []
    derechos: list[DisposicionDerecho] = []
    ordenes: list[Orden] = []
    desvincular: list[str] = []
    prevenir: list[str] = []
    compulsa: Optional[Compulsa] = None
    confirmacion: Confirmacion = Confirmacion()
    numerales: NumeralesEstandar = NumeralesEstandar()
    decidido_por: str = ""
    previo_sha256: str = ""
    previo_verificado: bool | None = None
    numerales_libres: list[str] = []
    orden_numerales: list[str] = []
    generar_formato: bool = False
    fecha_fallo: Optional[str] = None
    fecha_oficio: Optional[str] = None
    etiqueta_encabezado: str = ""

    @model_validator(mode="after")
    def _normalizar_textos(self) -> Decision:
        for campo in ("eje", "instruccion"):
            actual = getattr(self, campo)
            nuevo = colapsar_texto(actual)
            if nuevo != actual:
                setattr(self, campo, nuevo)
        libres = [colapsar_texto(t) for t in self.numerales_libres]
        if libres != self.numerales_libres:
            self.numerales_libres = libres
        for campo, clave in (("ordenes", "conducta"), ("por_reparo", "nota")):
            vieja = getattr(self, campo)
            nueva = [_colapsado(x, clave) for x in vieja]
            if any(a is not b for a, b in zip(nueva, vieja)):
                setattr(self, campo, nueva)
        alcance = self.alcance.model_copy(
            update={"numeral": colapsar_texto(self.alcance.numeral), "en_cuanto": colapsar_texto(self.alcance.en_cuanto)}
        )
        if alcance != self.alcance:
            self.alcance = alcance
        frente = [colapsar_texto(t) for t in self.frente_a]
        if frente != self.frente_a:
            self.frente_a = frente
        puntos = [colapsar_texto(t) for t in self.confirmacion.puntos]
        if puntos != self.confirmacion.puntos:
            self.confirmacion = self.confirmacion.model_copy(update={"puntos": puntos})
        pronunciamientos = [
            p.model_copy(update={"frente_a": [colapsar_texto(t) for t in p.frente_a]}) if any(colapsar_texto(t) != t for t in p.frente_a) else p
            for p in self.pronunciamientos
        ]
        if any(a is not b for a, b in zip(pronunciamientos, self.pronunciamientos)):
            self.pronunciamientos = pronunciamientos
        return self

    @property
    def alcance_parcial(self) -> bool:
        return self.resultado in ("REVOCAR", "MODIFICAR") and self.alcance.tipo == "PARCIAL"

    def sentidos(self) -> list[str]:
        """Lo que el Despacho decide en lugar del a quo: la sustitutiva y el sentido de cada otro pronunciamiento, sin repetir."""
        return list(dict.fromkeys(s for s in (self.sustitutiva, *(p.sentido for p in self.pronunciamientos)) if s))

    def usa_resuelve_ampliado(self) -> bool:
        """¿Usa alguna de las extensiones del RESUELVE (alcance parcial, «frente a», otros pronunciamientos, confirmación)?"""
        if self.resultado in (None, "CONFIRMAR"):
            return False
        return self.alcance_parcial or bool(con_texto(self.frente_a) or self.pronunciamientos) or not self.confirmacion.vacia

    def extensiones_vacias(self) -> set[str]:
        """Los campos de las extensiones del RESUELVE que siguen en su valor por defecto: el modelo del caso concreto no los ve."""
        defecto = Decision(accion=self.accion)
        return {c for c in _EXTENSIONES_DEL_RESUELVE if getattr(self, c) == getattr(defecto, c)}

    def advertencias(self) -> list[str]:
        if self.accion != "decidir":
            return []
        avisos: list[str] = []
        nombre = self.decidido_por.strip()
        if not nombre:
            avisos.append(MSG_DECIDIDO_POR_VACIO)
        elif _SEPARADORES.sub(" ", nombre.lower().translate(_SIN_TILDES)).strip() in DECIDIDO_POR_PLACEHOLDERS:
            avisos.append(MSG_DECIDIDO_POR_PLACEHOLDER)
        if self.sustitutiva == "NEGAR" and self.resultado != "CONFIRMAR" and "AMPARAR" not in self.sentidos():
            amparados = [x.derecho for x in self.derechos if x.disposicion == "AMPARA"]
            if amparados and any(x.disposicion == "NIEGA" for x in self.derechos):
                avisos.append(MSG_DERECHOS_NEGAR_AMPARA.format(lista=", ".join(amparados)))
        avisos += self._reparos_contra_el_resultado()
        avisos += self._avisos_del_resuelve()
        return avisos

    def _avisos_del_resuelve(self) -> list[str]:
        if self.resultado in (None, "CONFIRMAR"):
            return []
        avisos: list[str] = []
        if self.resultado == "REVOCAR" and self.alcance.tipo == "TOTAL" and not self.confirmacion.vacia:
            avisos.append(MSG_EN_LO_DEMAS_TOTAL)
        grupos = [(f"«{self.sustitutiva}»" if self.sustitutiva else "el pronunciamiento principal", self.frente_a)]
        grupos += [(f"«{p.sentido}»" if p.sentido else "un pronunciamiento", p.frente_a) for p in self.pronunciamientos]
        if len(grupos) > 1 and self.pronunciamientos:
            sin = [nombre for nombre, entidades in grupos if not con_texto(entidades)]
            if sin:
                avisos.append(MSG_SIN_FRENTE_A.format(lista=" y ".join(dict.fromkeys(sin)), n="" if len(sin) == 1 else "n"))
        vistas: dict[str, list[str]] = {}
        for _, entidades in grupos:
            for e in dict.fromkeys(con_texto(entidades)):
                vistas.setdefault(_sin_articulo_de_entidad(e), []).append(e)
        repetidas = [nombres[0] for nombres in vistas.values() if len(nombres) > 1]
        avisos += [MSG_ENTIDAD_REPETIDA.format(entidad=e[0].upper() + e[1:]) for e in repetidas]
        return avisos

    def _reparos_contra_el_resultado(self) -> list[str]:
        """Avisa cuando la disposición de los reparos contradice el sentido de la decisión; el juez puede enviarla igual."""
        if self.resultado == "CONFIRMAR":
            acogidos = [x.reparo_id for x in self.por_reparo if x.disposicion in ("ACOGE", "ACOGE_PARCIAL")]
            if acogidos:
                uno = len(acogidos) == 1
                return [
                    MSG_CONFIRMA_CON_REPAROS_ACOGIDOS.format(
                        reparos=f"el reparo {acogidos[0]}" if uno else f"los reparos {_lista_ids(acogidos)}",
                        estan="está" if uno else "están",
                        s="" if uno else "s",
                        prospera="prospera" if uno else "prosperan",
                        cambie="su disposición" if uno else "sus disposiciones",
                    )
                ]
        if self.resultado == "REVOCAR" and self.por_reparo and all(x.disposicion == "DESESTIMA" for x in self.por_reparo):
            ids = [x.reparo_id for x in self.por_reparo]
            uno = len(ids) == 1
            return [
                MSG_REVOCA_CON_TODOS_DESESTIMADOS.format(
                    reparos=f"el único reparo ({ids[0]})" if uno else f"todos los reparos ({_lista_ids(ids)})",
                    estan="está" if uno else "están",
                    s="" if uno else "s",
                    ninguno="no prospera" if uno else "ninguno prospera",
                )
            ]
        return []

    def _clave_valida(self, k: str) -> bool:
        if k in CLAVES_NUMERAL:
            return True
        pref, _, i = k.partition(":")
        if not i.isdigit():
            return False
        n = {"orden": len(self.ordenes), "libre": len(self.numerales_libres), "pronunciamiento": len(self.pronunciamientos)}.get(pref)
        return n is not None and int(i) < n

    def errores(self) -> list[str]:
        e: list[str] = []
        if self.accion.startswith("rehacer") and not self.instruccion.strip():
            e.append("Para rehacer hay que escribir una instrucción.")
        if self.accion == "decidir":
            if not self.resultado:
                e.append("Falta el resultado (CONFIRMAR, REVOCAR o MODIFICAR).")
            if not self.sustitutiva and self.resultado != "CONFIRMAR":
                e.append("Falta la decisión sustitutiva (AMPARAR, NEGAR, ...).")
            if not self.eje.strip():
                e.append("Falta el eje: 2 a 5 líneas con el porqué de la decisión.")
            amparo = "AMPARAR" in self.sentidos()
            if amparo and not self.ordenes:
                e.append("Si se ampara, hay que indicar al menos una orden.")
            if (
                amparo
                and self.resultado != "CONFIRMAR"
                and self.derechos
                and not any(x.disposicion == "AMPARA" for x in self.derechos)
            ):
                # Sin derechos en la decisión el RESUELVE usa los invocados de los metadatos, que aquí no se conocen.
                e.append(MSG_DERECHOS_AMPARAR)
            if self.resultado == "CONFIRMAR" and (
                self.alcance.tipo == "PARCIAL" or con_texto(self.frente_a) or self.pronunciamientos or not self.confirmacion.vacia
            ):
                e.append(MSG_CONFIRMAR_CON_AMPLIADO)
            if self.alcance_parcial and not self.alcance.en_cuanto.strip():
                e.append(MSG_ALCANCE_SIN_CUANTO)
            e += [MSG_PRONUNCIAMIENTO_SIN_SENTIDO.format(n=i) for i, p in enumerate(self.pronunciamientos, 1) if not p.sentido]
            if any(not t.strip() for t in self.confirmacion.puntos):
                e.append(MSG_PUNTO_VACIO)
            por_clave = {f"orden:{i}": i for i in range(len(self.ordenes))}
            claves = dict.fromkeys([*self.orden_numerales, *por_clave])
            con_termino = False
            for clave in claves:
                if clave not in por_clave:
                    continue
                i = por_clave[clave]
                o = self.ordenes[i]
                if o.verbo != "ORDENAR":
                    con_termino = False
                    continue
                if o.mismo_termino:
                    if not con_termino:
                        e.append(MSG_MISMO_TERMINO.format(n=i + 1))
                    continue
                con_termino = 1 <= o.plazo.n <= PLAZO_MAXIMO
                if o.plazo.n < 1:
                    e.append(f"El plazo de la orden {i + 1} debe ser mayor que cero.")
                elif o.plazo.n > PLAZO_MAXIMO:
                    e.append(f"El plazo de la orden {i + 1} no puede superar {PLAZO_MAXIMO:,}.".replace(",", "."))
        for k in self.orden_numerales:
            if not self._clave_valida(k):
                e.append(f"Clave de numeral inválida en el orden: {k!r}.")
        if any(not t.strip() for t in self.numerales_libres):
            e.append("Hay un numeral libre vacío.")
        e += [m for _, m in self.errores_de_fechas()]
        return e

    def errores_de_fechas(self) -> list[tuple[str, str]]:
        """Las fechas del fallo y del oficio que no cumplen la política (fechas.py); una fecha por defecto no se revisa."""
        hallazgos = []
        for campo, etiqueta in (("fecha_fallo", fechas.FALLO), ("fecha_oficio", fechas.OFICIO)):
            v = getattr(self, campo)
            motivo = None if v is None else fechas.error_de_fecha(v, etiqueta)
            if motivo is not None:
                hallazgos.append((campo, motivo))
        return hallazgos

    def advertencias_de_fechas(self, md: Metadatos, hoy: date | None = None) -> list[tuple[str, str]]:
        """(campo, mensaje) de las fechas válidas pero dudosas frente a lo que se sabe del caso. No impiden enviar la decisión.

        Sin `hoy` no se compara con el día de hoy.
        """
        if self.accion != "decidir":
            return []
        avisos: list[tuple[str, str]] = []
        fallo = fechas.dia(self.fecha_fallo)
        oficio = fechas.dia(self.fecha_oficio)
        if fallo is not None:
            referencias = [
                (dia, nombre)
                for dia, nombre in (
                    (fechas.dia(str(md.fechas.reparto_2a)[:10]), "a la fecha de reparto"),
                    (fechas.dia(str(md.fechas.fallo_a_quo)[:10]), "al fallo de primera instancia"),
                )
                if dia is not None
            ]
            piso, nombre = max(referencias, key=lambda r: r[0], default=(None, ""))
            if piso is not None and fallo < piso:
                avisos.append(("fecha_fallo", fechas.msg_anterior_a(fechas.FALLO, fallo, nombre, piso)))
            elif hoy is not None and fallo > hoy:
                avisos.append(("fecha_fallo", fechas.msg_posterior_a_hoy(fechas.FALLO, fallo, hoy)))
        if oficio is not None:
            efectiva = fallo or hoy
            if efectiva is not None and oficio < efectiva:
                avisos.append(("fecha_oficio", fechas.msg_anterior_a(fechas.OFICIO, oficio, "a la fecha del fallo", efectiva)))
        return avisos


class LlamadaIA(_SinControl):
    nodo: str
    intento: int
    proveedor: str
    modelo_pedido: str
    modelo_efectivo: Optional[str] = None
    prompt_id: str
    sha256_instrucciones: str
    sha256_entrada: str
    sha256_salida: str
    instrucciones: Optional[str] = None
    fecha: str
    tokens_entrada: Optional[int] = None
    tokens_salida: Optional[int] = None
    error: Optional[str] = None


class Estado(TypedDict, total=False):
    caso_dir: str
    config: dict[str, Any]
    ingesta: dict[str, Any]
    metadatos: dict[str, Any]
    apertura: Optional[dict[str, Any]]
    consideraciones: Optional[dict[str, Any]]
    citas: list[dict[str, Any]]
    decisiones: Annotated[list[dict[str, Any]], operator.add]
    caso: Optional[dict[str, Any]]
    errores: list[str]
    alertas: dict[str, list[str]]
    intentos: dict[str, int]
    sin_reintento: dict[str, str]
    bitacora: Annotated[list[dict[str, Any]], operator.add]
    salidas: dict[str, str]
    jev_metadatos: Optional[dict[str, Any]]
    jev_fallo_apertura: Optional[str]
    apoderados: Optional[dict[str, Any]]
    ediciones_humanas: list[str]
    decision_previa_correccion: Optional[dict[str, Any]]
    restauracion_correccion: Optional[dict[str, Any]]
    rehacer_pedido: Optional[str]
    fallos_anteriores_al_descarte: int
