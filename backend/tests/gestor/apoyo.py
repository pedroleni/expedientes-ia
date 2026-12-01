"""Datos ficticios, tokens de prueba y PDF para los tests del gestor documental."""

from typing import Any

from fpdf import FPDF

from expedientes.config import Ajustes
from tests.identidad.claves_prueba import (
    CLIENTE_API,
    CLIENTE_GESTOR,
    GRUPO_LABORAL,
    GRUPO_MERCANTIL,
    TENANT,
    ClaveDePrueba,
    claims_entra,
)

OID_LUIS = "88888888-8888-4888-8888-888888888888"
OID_AGENTE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CLIENTE_AJENO = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
URL_GESTOR = "http://localhost:8001"
DIMENSION = 768

AJUSTES = Ajustes(
    entra_tenant_id=TENANT,
    api_client_id=CLIENTE_API,
    gestor_client_id=CLIENTE_GESTOR,
)

# Dos expedientes mercantiles y uno laboral.
EXP_NORDELIA = {
    "id": "EXP-001",
    "numero_procedimiento": "214/2026",
    "titulo": "Nordelia S.L. contra Construcciones Albariza S.A.",
    "partes": [
        {"nombre": "Nordelia S.L.", "nif": "B-1234567-4"},
        {"nombre": "Construcciones Albariza S.A.", "nif": "A7654321C"},
    ],
    "grupo": GRUPO_MERCANTIL,
    "resumen": "Reclamación de cantidad por un suministro impagado.",
}
EXP_CONCURSO = {
    "id": "EXP-002",
    "numero_procedimiento": "318/2026",
    "titulo": "Concurso de Textiles Imaginarios S.L.",
    "partes": [{"nombre": "Textiles Imaginarios S.L.", "nif": "B9876543J"}],
    "grupo": GRUPO_MERCANTIL,
    "resumen": "Concurso voluntario de acreedores.",
}
EXP_LABORAL = {
    "id": "EXP-005",
    "numero_procedimiento": "77/2026",
    "titulo": "Marta Inventada contra Logística Ficticia S.L.",
    "partes": [
        {"nombre": "Marta Inventada", "nif": "12345678Z"},
        {"nombre": "Logística Ficticia S.L.", "nif": "B1111111H"},
    ],
    "grupo": GRUPO_LABORAL,
    "resumen": "Despido improcedente de una trabajadora.",
}

TEXTO_DEMANDA = (
    "AL JUZGADO DE LO MERCANTIL\n"
    "Procedimiento ordinario 214/2026.\n"
    "Nordelia S.L., con NIF B12345674, presenta demanda de reclamación de cantidad."
)


def vector(eje: int, otro: int | None = None) -> list[float]:
    """Vector de 768 posiciones que apunta a un eje, o a medio camino entre dos."""
    valores = [0.0] * DIMENSION
    valores[eje] = 1.0
    if otro is not None:
        valores[otro] = 1.0
    return valores


def token_agente(clave: ClaveDePrueba, **cambios: Any) -> str:
    """Token de aplicación de la API (client credentials) para el gestor."""
    claims = claims_entra(
        audiencia=CLIENTE_GESTOR,
        scp=None,
        roles=["Documentos.Leer"],
        oid=OID_AGENTE,
        nombre=None,
        azp=CLIENTE_API,
    )
    claims.update(cambios)
    return clave.firmar(claims)


def token_persona(clave: ClaveDePrueba, oid: str, grupos: list[str], **cambios: Any) -> str:
    """Token OBO delegado de una persona para el gestor."""
    claims = claims_entra(
        audiencia=CLIENTE_GESTOR,
        scp="Documentos.Gestionar",
        grupos=grupos,
        oid=oid,
        azp=CLIENTE_API,
    )
    claims.update(cambios)
    return clave.firmar(claims)


def pdf_con_texto(texto: str) -> bytes:
    """PDF de una página con el texto indicado."""
    documento = FPDF()
    documento.add_page()
    documento.set_font("Helvetica", size=12)
    documento.multi_cell(0, 8, texto)
    return bytes(documento.output())


def pdf_sin_texto() -> bytes:
    """PDF válido con una página en blanco: no hay texto que extraer."""
    documento = FPDF()
    documento.add_page()
    return bytes(documento.output())


class EmbebedorFalso:
    """Sustituye a Ollama: devuelve siempre el mismo vector y anota las consultas."""

    def __init__(self, resultado: list[float]) -> None:
        self.resultado = resultado
        self.consultas: list[str] = []

    async def __call__(self, texto: str) -> list[float]:
        self.consultas.append(texto)
        return self.resultado
