"""Lo que recibe y devuelve la API. Es el contrato que consume la interfaz web."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from expedientes.agente.modelos import Propuesta, TipoDocumento, Validacion

EstadoDocumento = Literal["procesando", "pendiente_revision", "archivado", "rechazado", "error"]


class Yo(BaseModel):
    """Claims ya validadas del token de quien llama. Nunca el token."""

    oid: str
    nombre: str | None
    roles: list[str]
    grupos: list[str]
    scopes: list[str]
    aud: str
    exp: int


class Subida(BaseModel):
    documento_id: str


class Evento(BaseModel):
    """Una fila de la auditoría del documento."""

    paso: str
    actor: str
    cuando: datetime
    detalle: dict[str, Any]


class CandidatoVista(BaseModel):
    """Expediente candidato tal como lo ve la persona: sin los NIF de las partes."""

    id: str
    numero_procedimiento: str
    titulo: str
    grupo: str
    puntuacion: float


class DocumentoVista(BaseModel):
    documento_id: str
    nombre_archivo: str
    estado: EstadoDocumento
    linea_tiempo: list[Evento]
    propuesta: Propuesta | None
    validacion: Validacion | None
    texto: str | None
    candidatos: list[CandidatoVista]
    puede_decidir: bool


class Pendiente(BaseModel):
    documento_id: str
    nombre_archivo: str
    estado: EstadoDocumento
    expediente_propuesto: str | None
    actualizado: datetime


class CuerpoDecision(BaseModel):
    """Decisión sobre un documento en revisión. Quién decide sale del token, nunca del cuerpo."""

    model_config = ConfigDict(extra="forbid")

    accion: Literal["aprobar", "corregir", "rechazar"]
    expediente_id: str | None = Field(default=None, max_length=100)
    tipo_documento: TipoDocumento | None = None
    comentario: str | None = Field(default=None, max_length=500)
