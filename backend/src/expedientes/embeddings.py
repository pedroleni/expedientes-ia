"""Embeddings con `nomic-embed-text` en Ollama.

El modelo distingue lo que se indexa de lo que se busca por un prefijo en el texto:
`search_document: ` al indexar los resúmenes y `search_query: ` al buscar.
"""

from typing import Literal

import httpx

from expedientes.config import obtener_ajustes

Prefijo = Literal["search_document: ", "search_query: "]

DIMENSION = 768
TIMEOUT_SEGUNDOS = 30.0


async def embeber(texto: str, prefijo: Prefijo) -> list[float]:
    """Vector de 768 posiciones para `prefijo + texto`.

    Lanza `httpx.HTTPError` si Ollama no responde o devuelve un error, y
    `ValueError` si la respuesta no trae un vector de la dimensión esperada.
    """
    ajustes = obtener_ajustes()
    async with httpx.AsyncClient(timeout=TIMEOUT_SEGUNDOS) as cliente:
        respuesta = await cliente.post(
            f"{ajustes.ollama_url}/api/embed",
            json={"model": ajustes.modelo_embeddings, "input": prefijo + texto},
        )
        respuesta.raise_for_status()

    cuerpo = respuesta.json()
    vectores = cuerpo.get("embeddings") if isinstance(cuerpo, dict) else None
    if not isinstance(vectores, list) or not vectores or not isinstance(vectores[0], list):
        raise ValueError("Ollama no ha devuelto ningún embedding")
    vector = vectores[0]
    if len(vector) != DIMENSION:
        raise ValueError(f"El embedding tiene {len(vector)} posiciones y se esperaban {DIMENSION}")
    return [float(valor) for valor in vector]
