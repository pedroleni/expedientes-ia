"""Piezas comunes para arrancar la API y el worker con la configuración real."""

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from expedientes.agente.cliente_gestor import ClienteGestorMCP
from expedientes.agente.grafo import Servicios, preparar_checkpointer
from expedientes.agente.proponedor import ProponedorOllama
from expedientes.config import Ajustes
from expedientes.db import aplicar_esquema, cerrojo_de_arranque
from expedientes.identidad import ProveedorTokens
from expedientes.registro import RegistroPostgres

# Ruta del servidor MCP dentro del gestor documental.
RUTA_MCP = "/mcp"


async def preparar_persistencia(pool: AsyncConnectionPool) -> AsyncPostgresSaver:
    """Aplica el esquema y crea las tablas del checkpointer, de un proceso en un proceso."""
    async with cerrojo_de_arranque(pool):
        await aplicar_esquema(pool)
        return await preparar_checkpointer(pool)


def construir_servicios(ajustes: Ajustes, pool: AsyncConnectionPool, tokens: ProveedorTokens) -> Servicios:
    """Servicios reales del grafo: gestor por MCP, Ollama, tokens de Entra y registro en Postgres."""
    return Servicios(
        gestor=ClienteGestorMCP(ajustes.gestor_url.rstrip("/") + RUTA_MCP),
        proponedor=ProponedorOllama(ajustes.ollama_url, ajustes.modelo_llm),
        tokens=tokens,
        registro=RegistroPostgres(pool),
        umbral=ajustes.umbral_confianza,
    )
