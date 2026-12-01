"""Embeddings con `nomic-embed-text` en Ollama o con Azure OpenAI (token de Entra, sin clave).

El modelo distingue lo que se indexa de lo que se busca por un prefijo en el texto:
`search_document: ` al indexar los resúmenes y `search_query: ` al buscar.
Con Azure OpenAI no se añade el prefijo, que es propio de nomic.
"""

import asyncio
from typing import Literal

import httpx

from expedientes.config import Ajustes, obtener_ajustes
from expedientes.ia_azure import comprobar_config_azure, crear_proveedor_token

Prefijo = Literal["search_document: ", "search_query: "]

DIMENSION = 768
TIMEOUT_SEGUNDOS = 30.0


async def embeber(texto: str, prefijo: Prefijo) -> list[float]:
    """Vector de 768 posiciones para el texto (con prefijo en Ollama, sin él en Azure).

    Lanza `httpx.HTTPError` si el proveedor no responde o devuelve un error, y
    `ValueError` si la respuesta no trae un vector de la dimensión esperada.
    """
    ajustes = obtener_ajustes()
    if ajustes.proveedor_ia == "azure":
        vector = await _vector_azure(ajustes, texto)
    else:
        vector = await _vector_ollama(ajustes, prefijo + texto)
    if len(vector) != DIMENSION:
        raise ValueError(f"El embedding tiene {len(vector)} posiciones y se esperaban {DIMENSION}")
    return [float(valor) for valor in vector]


async def _vector_ollama(ajustes: Ajustes, texto: str) -> list:
    async with httpx.AsyncClient(timeout=TIMEOUT_SEGUNDOS) as cliente:
        respuesta = await cliente.post(
            f"{ajustes.ollama_url}/api/embed",
            json={"model": ajustes.modelo_embeddings, "input": texto},
        )
        respuesta.raise_for_status()

    cuerpo = respuesta.json()
    vectores = cuerpo.get("embeddings") if isinstance(cuerpo, dict) else None
    if not isinstance(vectores, list) or not vectores or not isinstance(vectores[0], list):
        raise ValueError("Ollama no ha devuelto ningún embedding")
    return vectores[0]


async def _vector_azure(ajustes: Ajustes, texto: str) -> list:
    comprobar_config_azure(ajustes)
    # El token de Entra se obtiene fuera del bucle de eventos: la librería de identidad es síncrona.
    token = await asyncio.to_thread(crear_proveedor_token(ajustes))
    url = (
        f"{ajustes.azure_openai_endpoint.rstrip('/')}/openai/deployments/"
        f"{ajustes.azure_openai_despliegue_embeddings}/embeddings"
    )
    async with httpx.AsyncClient(timeout=TIMEOUT_SEGUNDOS) as cliente:
        respuesta = await cliente.post(
            url,
            params={"api-version": ajustes.azure_openai_api_version},
            headers={"Authorization": f"Bearer {token}"},
            json={"input": texto, "dimensions": DIMENSION},
        )
        respuesta.raise_for_status()

    cuerpo = respuesta.json()
    datos = cuerpo.get("data") if isinstance(cuerpo, dict) else None
    if not isinstance(datos, list) or not datos or not isinstance(datos[0].get("embedding"), list):
        raise ValueError("Azure OpenAI no ha devuelto ningún embedding")
    return datos[0]["embedding"]
