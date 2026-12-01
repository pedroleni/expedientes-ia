"""Fixtures del gestor documental: clave de prueba, app y llamadas MCP por HTTP, sin red."""

from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from expedientes.gestor import repositorio
from expedientes.gestor.app import crear_app
from expedientes.identidad.tokens_entra import ValidadorEntra
from tests.identidad.claves_prueba import (
    CLIENTE_GESTOR,
    GRUPO_MERCANTIL,
    OID_ANA,
    TENANT,
    ClaveDePrueba,
    JWKSFalso,
)

from .apoyo import (
    AJUSTES,
    EXP_CONCURSO,
    EXP_LABORAL,
    EXP_NORDELIA,
    TEXTO_DEMANDA,
    URL_GESTOR,
    EmbebedorFalso,
    vector,
)


@pytest.fixture(scope="module")
def clave() -> ClaveDePrueba:
    return ClaveDePrueba()


@pytest.fixture
def validador(clave: ClaveDePrueba) -> ValidadorEntra:
    return ValidadorEntra(tenant_id=TENANT, audiencia=CLIENTE_GESTOR, jwks=JWKSFalso(clave))


@pytest.fixture
def embebedor() -> EmbebedorFalso:
    # La consulta se parece más al concurso (eje 1) que a Nordelia (eje 0).
    return EmbebedorFalso(vector(1))


@pytest.fixture
def nueva_app(pool, validador, embebedor):
    """Fábrica de apps del gestor con la base de test, la clave de prueba y Ollama falso."""

    def _nueva_app(**cambios: Any):
        opciones = {"ajustes": AJUSTES, "pool": pool, "validador": validador, "embeber_consulta": embebedor}
        opciones.update(cambios)
        return crear_app(**opciones)

    return _nueva_app


@pytest.fixture
def llamar(nueva_app):
    """Llama a una herramienta MCP por HTTP con el cliente oficial del SDK.

    Cada llamada arranca una app nueva con su lifespan (el gestor de sesiones de MCP
    solo se puede arrancar una vez) y le habla por el transporte ASGI, sin red.
    """

    async def _llamar(token: str, herramienta: str, argumentos: dict[str, Any], **cambios: Any):
        app = nueva_app(**cambios)
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url=URL_GESTOR,
                headers={"Authorization": f"Bearer {token}"},
            ) as http:
                transporte = streamable_http_client(f"{URL_GESTOR}/mcp", http_client=http)
                async with Client(transporte) as cliente:
                    return await cliente.call_tool(herramienta, argumentos)

    return _llamar


@pytest.fixture
async def datos(pool) -> dict[str, str]:
    """Tres expedientes y una demanda de Nordelia subida por Ana (grupo mercantil)."""
    await repositorio.insertar_expediente(pool, EXP_NORDELIA, vector(0))
    await repositorio.insertar_expediente(pool, EXP_CONCURSO, vector(1))
    await repositorio.insertar_expediente(pool, EXP_LABORAL, vector(1, 2))
    documento_id = await repositorio.guardar_documento(
        pool,
        nombre_archivo="demanda-nordelia.pdf",
        pdf=b"%PDF-1.4 ficticio",
        texto=TEXTO_DEMANDA,
        grupos_permitidos=[GRUPO_MERCANTIL],
        subido_por=OID_ANA,
    )
    return {"documento_id": documento_id}
