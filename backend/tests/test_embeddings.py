"""Cliente de embeddings de Ollama, con la red simulada por respx."""

import json

import httpx
import pytest
import respx

from expedientes.config import obtener_ajustes
from expedientes.embeddings import DIMENSION, embeber


def _ruta():
    return respx.post(f"{obtener_ajustes().ollama_url}/api/embed")


@respx.mock
async def test_embeber_manda_modelo_y_prefijo_y_devuelve_el_vector():
    ruta = _ruta().mock(return_value=httpx.Response(200, json={"embeddings": [[0.5] * DIMENSION]}))

    vector = await embeber("reclamación de cantidad", "search_document: ")

    assert vector == [0.5] * DIMENSION
    assert json.loads(ruta.calls.last.request.content) == {
        "model": obtener_ajustes().modelo_embeddings,
        "input": "search_document: reclamación de cantidad",
    }


@respx.mock
async def test_embeber_rechaza_un_vector_de_otra_dimension():
    _ruta().mock(return_value=httpx.Response(200, json={"embeddings": [[0.5] * 384]}))

    with pytest.raises(ValueError, match="768"):
        await embeber("texto", "search_query: ")


@respx.mock
async def test_embeber_rechaza_una_respuesta_sin_vectores():
    _ruta().mock(return_value=httpx.Response(200, json={"embeddings": []}))

    with pytest.raises(ValueError):
        await embeber("texto", "search_query: ")


@respx.mock
async def test_embeber_propaga_los_errores_de_ollama():
    _ruta().mock(return_value=httpx.Response(404, json={"error": "model not found"}))

    with pytest.raises(httpx.HTTPStatusError):
        await embeber("texto", "search_query: ")
