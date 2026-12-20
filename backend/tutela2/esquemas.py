from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from tutela2 import fechas
from tutela2.models import ResultadoDecision, SustitutivaDecision

# --- casos (B1) ---


class DatosSegunda(BaseModel):
    """Datos propios de la segunda instancia para filtrar la lista de casos (ver resumen_segunda)."""

    # Los cinco valores de jev_metadatos.SENTIDOS, en su orden (lo verifica test_resumen_segunda).
    decision_a_quo: Literal["ampara", "niega", "improcedente", "carencia_actual_de_objeto", "otro"] | None
    impugnante: Literal["accionante", "accionada", "vinculada", "otro", "varios"] | None
    resultado: ResultadoDecision | None
    sustitutiva: SustitutivaDecision | None
    derechos: list[str]
    pruebas_nuevas: bool | None
    n_citas_revisar: int | None
    jev_discrepa: bool | None


class Termino(BaseModel):
    """Término para fallar de un caso: el despacho recibió el expediente el día `inicio` y cuenta con `dias`.

    Los días se cuentan desde el día siguiente a `inicio`, en días hábiles (sin fines de semana ni festivos
    colombianos) o calendario (si vence en un día no hábil, pasa al siguiente hábil). Ver tutela2.termino.
    """

    inicio: str
    dias: Annotated[int, Field(ge=1, le=365, strict=True)]
    unidad: Literal["habiles", "calendario"]

    @field_validator("inicio")
    @classmethod
    def _inicio_valido(cls, v: str) -> str:
        motivo = fechas.error_de_fecha(v, fechas.RECIBIDO)
        if motivo is not None:
            raise PydanticCustomError("fecha_invalida", "{motivo}", {"motivo": motivo})
        return v


class TerminoRespuesta(BaseModel):
    """GET/PUT /api/casos/{id}/termino: el término vigente y su vencimiento calculado hoy.

    termino es el guardado o, si no hay, el que se propone a partir de la fecha de reparto (por_defecto True).
    Sin fecha de reparto ni término guardado, termino, vence y dias_restantes son None. vence y dias_restantes
    también son None si el caso ya terminó. dias_restantes: ver tutela2.termino.plazo.
    """

    termino: Termino | None
    por_defecto: bool
    fecha_reparto: str | None
    vence: str | None
    dias_restantes: int | None


class CasoRef(BaseModel):
    id: str
    nombre: str
    creado: str | None = Field(
        default=None,
        description="Cuándo se creó ese caso (ISO 8601), si se sabe: la lista lo usa para distinguir casos del mismo nombre.",
    )
    actualizado: str | None = Field(
        default=None, description="Su última actividad (ISO 8601): el respaldo de ``creado`` en los casos anteriores a ese dato."
    )


class CasoResumen(BaseModel):
    id: str
    nombre: str
    proceso: Literal["segunda"]
    radicado: str | None
    radicado_1a: str | None
    accionante: str | None
    accionadas: list[str]
    juzgado_a_quo: str | None
    estado: Literal["sin_iniciar", "revision", "incompleto", "esperando_decision", "terminado", "error", "corriendo"]
    etapa: Literal[0, 1, 2, 3, 4]
    siguiente_paso: str
    n_insumos: int
    n_alertas: int
    job_activo: str | None
    actualizado: str
    segunda: DatosSegunda | None
    creado: str | None
    termino: Termino | None
    vence: str | None
    dias_restantes: int | None
    mismo_radicado: list[CasoRef] = Field(
        default_factory=list,
        description="Los otros casos con el mismo radicado (el expediente se subió más de una vez). No se guarda con el resumen: se calcula al responder.",
    )


class CasoCreado(BaseModel):
    id: str
    n_insumos: int


class InsumosAgregados(BaseModel):
    """POST /api/casos/{id}/insumos: ``agregados`` se guardaron, ``repetidos`` ya estaban con el mismo contenido y no se guardaron otra vez,
    ``n_insumos`` son los archivos del caso ahora y ``sin_leer`` los que la lectura guardada no incluye (0 si el caso aún no se leyó).
    Agregar no lee ni llama a ningún modelo: leer es otro paso."""

    id: str
    agregados: int = Field(ge=0)
    repetidos: int = Field(ge=0)
    n_insumos: int = Field(ge=0)
    sin_leer: int = Field(ge=0)


class ArchivoPrevio(BaseModel):
    ruta: str
    tam: int = Field(ge=0)


class SubidaPrevia(BaseModel):
    """POST /api/casos/repetidos: lo que se va a subir (nombre y, de cada archivo, su ruta y tamaño), sin los archivos."""

    nombre: str | None = None
    archivos: list[ArchivoPrevio] = Field(max_length=1000)


class CasoRepetido(BaseModel):
    id: str
    nombre: str
    motivo: Literal["archivos", "nombre"]


class RepetidosRespuesta(BaseModel):
    repetidos: list[CasoRepetido]


class CasoEliminado(BaseModel):
    """DELETE /api/casos/{id}: papelera es la entrada <id>@<sello> de CASOS_DIR/.papelera que sirve para restaurarlo."""

    id: str
    papelera: str


class CasoRestaurado(BaseModel):
    id: str


class SalidasRespuesta(BaseModel):
    """GET /api/casos/{id}/salidas: los archivos generados y qué documentos .docx traen datos sin completar."""

    archivos: list[str]
    pendientes: dict[str, list[str]] = Field(
        description="Por cada .docx generado con marcadores ⟦FALTA: …⟧ (ruta dentro de salidas/), esos marcadores. "
        "No incluye el informe de verificación ni los borradores de trabajo, que los citan o no se firman.",
    )
    sin_revisar: list[str] = Field(
        description="Los .docx generados que no se pudieron abrir para buscar marcadores: no se sabe si tienen datos sin completar.",
    )


# --- vista del RESUELVE (B5) ---


class NumeralVista(BaseModel):
    clave: str
    texto: str
    negritas: list[str]


class FaltanteDecision(BaseModel):
    campo: str
    mensaje: str


class DecisionVistaRespuesta(BaseModel):
    numerales: list[NumeralVista]
    faltantes: list[FaltanteDecision]
    errores: list[str]
    advertencias: list[FaltanteDecision]
    encabezado: str
    fecha_fallo: str
    fecha_por_defecto: bool


# --- edición in situ del borrador ---


class PiezaEdicion(BaseModel):
    parrafos: list[str]
    editados: list[int]
    modificada: bool
    avisos: list[str]


class TrozoOk(BaseModel):
    tipo: Literal["ok"]
    parrafos: list[str]


class TrozoConflicto(BaseModel):
    tipo: Literal["conflicto"]
    mio: list[str]
    nuevo: list[str]
    mio_permitido: bool


class ConflictoEdicion(BaseModel):
    pieza: str
    etiqueta: str
    huerfana: bool
    trozos: list[Annotated[TrozoOk | TrozoConflicto, Field(discriminator="tipo")]]


class EdicionesRespuesta(BaseModel):
    editable: bool
    motivo: str | None
    piezas: dict[str, PiezaEdicion]
    conflictos: list[ConflictoEdicion]


class EdicionCuerpo(BaseModel):
    parrafo: int = Field(ge=0)
    original: str
    texto: str


class ResolverCuerpo(BaseModel):
    elecciones: list[Literal["mio", "nuevo"]]
