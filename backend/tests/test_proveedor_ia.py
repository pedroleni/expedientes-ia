"""Proveedor de IA intercambiable: Ollama o Azure OpenAI con token de Entra. Sin red."""

import json

import httpx
import pytest
import respx

from expedientes import embeddings
from expedientes.agente.modelos import Candidato
from expedientes.agente.proponedor import ErrorLLM, ProponedorAzureOpenAI, ProponedorOllama, crear_proponedor
from expedientes.config import Ajustes

ENDPOINT = "https://prueba.openai.azure.com"
TOKEN = "token-falso-de-entra"
VALIDA = {
    "expediente_id": "EXP-001",
    "tipo_documento": "demanda",
    "confianza": 0.93,
    "motivo": "Coincide el número de procedimiento",
    "citas": ["Procedimiento 214/2026"],
}
CANDIDATOS = [
    Candidato(
        id="EXP-001",
        numero_procedimiento="214/2026",
        titulo="Caso de prueba",
        nifs=[],
        grupo="grupo-mercantil",
        puntuacion=1.0,
    )
]


def _ajustes(**extra) -> Ajustes:
    base = dict(
        proveedor_ia="azure",
        azure_openai_endpoint=ENDPOINT,
        azure_openai_despliegue_chat="chat-prueba",
        azure_openai_despliegue_embeddings="emb-prueba",
    )
    return Ajustes(_env_file=None, **{**base, **extra})


def _token() -> str:
    return TOKEN


def _respuesta_chat(contenido: str) -> httpx.Response:
    cuerpo = {
        "id": "x",
        "object": "chat.completion",
        "created": 1,
        "model": "gpt",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": contenido}}
        ],
    }
    return httpx.Response(200, json=cuerpo)


def test_fabrica_elige_ollama_por_defecto():
    assert isinstance(crear_proponedor(Ajustes(_env_file=None)), ProponedorOllama)


def test_fabrica_elige_azure(monkeypatch):
    monkeypatch.setattr("expedientes.agente.proponedor.crear_proveedor_token", lambda ajustes: _token)
    assert isinstance(crear_proponedor(_ajustes()), ProponedorAzureOpenAI)


@respx.mock
async def test_azure_envia_bearer_y_no_api_key():
    ruta = respx.post(url__startswith=f"{ENDPOINT}/openai/deployments/chat-prueba/chat/completions").mock(
        return_value=_respuesta_chat(json.dumps(VALIDA))
    )
    proponedor = ProponedorAzureOpenAI(ENDPOINT, "chat-prueba", "2024-10-21", _token)

    propuesta = await proponedor.proponer("Procedimiento 214/2026", CANDIDATOS)

    assert propuesta.expediente_id == "EXP-001"
    cabeceras = ruta.calls.last.request.headers
    assert cabeceras["authorization"] == f"Bearer {TOKEN}"
    assert "api-key" not in cabeceras


@respx.mock
async def test_embeddings_azure_768_sin_prefijo(monkeypatch):
    monkeypatch.setattr(embeddings, "obtener_ajustes", lambda: _ajustes())
    monkeypatch.setattr(embeddings, "crear_proveedor_token", lambda ajustes: _token)
    ruta = respx.post(url__startswith=f"{ENDPOINT}/openai/deployments/emb-prueba/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.25] * 768}]})
    )

    vector = await embeddings.embeber("reclamación", "search_document: ")

    assert vector == [0.25] * 768
    peticion = ruta.calls.last.request
    cuerpo = json.loads(peticion.content)
    assert cuerpo["input"] == "reclamación"
    assert cuerpo["dimensions"] == 768
    assert peticion.headers["authorization"] == f"Bearer {TOKEN}"
    assert "api-key" not in peticion.headers


@respx.mock
async def test_error_azure_da_error_llm():
    respx.post(url__startswith=ENDPOINT).mock(
        return_value=httpx.Response(500, json={"error": {"message": "secreto"}})
    )
    proponedor = ProponedorAzureOpenAI(ENDPOINT, "chat-prueba", "2024-10-21", _token)

    with pytest.raises(ErrorLLM) as info:
        await proponedor.proponer("texto", CANDIDATOS)
    assert "secreto" not in str(info.value)
