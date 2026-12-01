"""Modelos de datos del agente de archivo."""

from typing import Literal

from pydantic import BaseModel, Field

TipoDocumento = Literal[
    "demanda",
    "contestacion",
    "sentencia",
    "auto",
    "providencia",
    "diligencia",
    "escrito",
    "contrato",
    "otro",
]


class Candidato(BaseModel):
    """Expediente candidato recuperado para un documento."""

    id: str
    numero_procedimiento: str
    titulo: str
    nifs: list[str]
    grupo: str
    puntuacion: float


class RefCandidato(BaseModel):
    """Referencia mínima a un candidato (lo que ve el modelo)."""

    id: str
    grupo: str
    puntuacion: float


class PropuestaLLM(BaseModel):
    """Salida estructurada que propone el modelo de lenguaje."""

    expediente_id: str | None
    tipo_documento: TipoDocumento
    confianza: float = Field(ge=0, le=1)
    motivo: str = Field(max_length=280)
    citas: list[str] = Field(max_length=5)


class Tramo(BaseModel):
    """Tramo del texto, por posiciones de carácter."""

    inicio: int
    fin: int


class Propuesta(BaseModel):
    """Propuesta ya validada, con las citas localizadas en el texto."""

    expediente_id: str | None
    tipo_documento: TipoDocumento | None
    confianza: float
    motivo: str
    citas: list[Tramo]


class Validacion(BaseModel):
    """Resultado de las reglas deterministas."""

    ok: bool
    motivos: list[str]


class Decision(BaseModel):
    """Decisión de la persona revisora."""

    accion: Literal["aprobar", "corregir", "rechazar"]
    expediente_id: str | None = None
    tipo_documento: TipoDocumento | None = None
    comentario: str | None = Field(default=None, max_length=500)
    decidido_por: str
