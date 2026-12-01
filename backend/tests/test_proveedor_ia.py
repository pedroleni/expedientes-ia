"""Proveedor de IA intercambiable: Ollama o Azure OpenAI con token de Entra. Sin red."""

import json
import time

import httpx
import pytest
import respx
from azure.core.credentials import AccessToken

from expedientes import embeddings, ia_azure
from expedientes.agente.modelos import Candidato
from expedientes.agente.proponedor import ErrorLLM, ProponedorAzureOpenAI, ProponedorOllama, crear_proponedor
from expedientes.config import Ajustes
from expedientes.ia_azure import ErrorConfiguracionIA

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


@pytest.mark.parametrize("variable", ["AZURE_OPENAI_API_KEY", "AZURE_OPENAI_AD_TOKEN"])
def test_fabrica_azure_falla_si_hay_clave_en_el_entorno(monkeypatch, variable):
    monkeypatch.setattr("expedientes.agente.proponedor.crear_proveedor_token", lambda ajustes: _token)
    monkeypatch.setenv(variable, "valor")

    with pytest.raises(ErrorConfiguracionIA, match=variable):
        crear_proponedor(_ajustes())


@pytest.mark.parametrize(
    "campo",
    ["azure_openai_endpoint", "azure_openai_despliegue_chat", "azure_openai_despliegue_embeddings"],
)
def test_fabrica_azure_falla_con_configuracion_incompleta(monkeypatch, campo):
    monkeypatch.setattr("expedientes.agente.proponedor.crear_proveedor_token", lambda ajustes: _token)
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_OPENAI_AD_TOKEN", raising=False)

    with pytest.raises(ErrorConfiguracionIA, match=campo):
        crear_proponedor(_ajustes(**{campo: ""}))


@respx.mock
async def test_dos_embeddings_crean_una_sola_credencial(monkeypatch):
    creadas = []

    class CredencialFalsa:
        def __init__(self, *args, **kwargs):
            creadas.append(1)

        def get_token(self, *ambitos, **kwargs):
            return AccessToken(TOKEN, int(time.time()) + 3600)

    ia_azure._proveedor_para.cache_clear()
    monkeypatch.setattr(ia_azure, "DefaultAzureCredential", CredencialFalsa)
    monkeypatch.setattr(embeddings, "obtener_ajustes", lambda: _ajustes())
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_OPENAI_AD_TOKEN", raising=False)
    respx.post(url__startswith=f"{ENDPOINT}/openai/deployments/emb-prueba/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.25] * 768}]})
    )

    await embeddings.embeber("uno", "search_query: ")
    await embeddings.embeber("dos", "search_query: ")

    ia_azure._proveedor_para.cache_clear()
    assert len(creadas) == 1


@pytest.mark.parametrize(
    ("proveedor", "evaluado", "juez"),
    [("ollama", "qwen2.5:7b", "gemma3:12b"), ("azure", "gpt-4.1-mini", "gpt-4.1")],
)
def test_el_modelo_evaluado_y_el_del_juez_dependen_del_proveedor(proveedor, evaluado, juez):
    ajustes = Ajustes(
        _env_file=None,
        proveedor_ia=proveedor,
        modelo_llm="qwen2.5:7b",
        modelo_juez="gemma3:12b",
        azure_openai_despliegue_chat="gpt-4.1-mini",
        azure_openai_despliegue_juez="gpt-4.1",
    )

    assert ajustes.modelo_evaluado == evaluado
    assert ajustes.modelo_del_juez == juez
