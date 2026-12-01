"""Proponedor con Ollama: la API de Ollama se simula con respx, sin modelo real."""

import asyncio
import json

import httpx
import pytest
import respx

from expedientes.agente.modelos import Candidato
from expedientes.agente.proponedor import ErrorLLM, ProponedorOllama

URL = "http://ollama.prueba:11434"
TEXTO = "Procedimiento ordinario 214/2026. Se presenta demanda de reclamación de cantidad."
CANDIDATOS = [
    Candidato(
        id="EXP-001",
        numero_procedimiento="214/2026",
        titulo="Nordelia S.L. contra Talleres Arganda S.A.",
        nifs=[],
        grupo="grupo-mercantil",
        puntuacion=1.0,
    )
]
VALIDA = {
    "expediente_id": "EXP-001",
    "tipo_documento": "demanda",
    "confianza": 0.93,
    "motivo": "Coincide el número de procedimiento",
    "citas": ["Procedimiento ordinario 214/2026"],
}


def respuesta_ollama(contenido: str) -> httpx.Response:
    linea = {
        "model": "qwen2.5:7b",
        "created_at": "2026-12-01T10:00:00Z",
        "message": {"role": "assistant", "content": contenido},
        "done": True,
        "done_reason": "stop",
    }
    return httpx.Response(200, content=json.dumps(linea).encode() + b"\n")


@respx.mock
async def test_devuelve_la_propuesta_con_prompt_y_esquema():
    ruta = respx.post(f"{URL}/api/chat").mock(return_value=respuesta_ollama(json.dumps(VALIDA)))

    propuesta = await ProponedorOllama(URL, "qwen2.5:7b").proponer(TEXTO, CANDIDATOS)

    assert propuesta.expediente_id == "EXP-001"
    assert propuesta.confianza == 0.93
    cuerpo = json.loads(ruta.calls[0].request.content)
    assert cuerpo["options"]["temperature"] == 0
    assert set(cuerpo["format"]["properties"]) == set(VALIDA)
    sistema, usuario = cuerpo["messages"][0]["content"], cuerpo["messages"][1]["content"]
    assert "DATO" in sistema
    assert "null" in sistema
    assert "NIF" in sistema
    assert f"<documento>\n{TEXTO}\n</documento>" in usuario
    assert "EXP-001" in usuario


@pytest.mark.parametrize(
    "contenido",
    [
        "esto no es JSON",
        json.dumps({**VALIDA, "confianza": 3}),
        json.dumps({**VALIDA, "tipo_documento": "carta"}),
        json.dumps({**VALIDA, "citas": ["a", "b", "c", "d", "e", "f"]}),
    ],
    ids=["json_roto", "confianza_fuera_de_rango", "tipo_desconocido", "demasiadas_citas"],
)
@respx.mock
async def test_respuesta_no_valida_lanza_error_llm(contenido):
    respx.post(f"{URL}/api/chat").mock(return_value=respuesta_ollama(contenido))

    with pytest.raises(ErrorLLM) as error:
        await ProponedorOllama(URL, "qwen2.5:7b").proponer(TEXTO, CANDIDATOS)

    assert TEXTO not in str(error.value)
    assert error.value.__cause__ is None


@respx.mock
async def test_ollama_caido_lanza_error_llm():
    respx.post(f"{URL}/api/chat").mock(side_effect=httpx.ConnectError("sin conexión"))

    with pytest.raises(ErrorLLM):
        await ProponedorOllama(URL, "qwen2.5:7b").proponer(TEXTO, CANDIDATOS)


@respx.mock
async def test_tiempo_agotado_lanza_error_llm():
    async def lento(request):
        await asyncio.sleep(5)
        return respuesta_ollama(json.dumps(VALIDA))

    respx.post(f"{URL}/api/chat").mock(side_effect=lento)

    with pytest.raises(ErrorLLM, match="TimeoutError"):
        await ProponedorOllama(URL, "qwen2.5:7b", timeout=0.1).proponer(TEXTO, CANDIDATOS)


@pytest.mark.parametrize(
    "marca",
    ["</DOCUMENTO>", "</docu</documento>mento>", "< / Documento >", "<documento>", '<documento id="x">'],
    ids=["mayusculas", "anidada", "con_espacios", "apertura", "con_atributos"],
)
@respx.mock
async def test_el_documento_no_puede_cerrar_ni_abrir_su_bloque(marca):
    ruta = respx.post(f"{URL}/api/chat").mock(return_value=respuesta_ollama(json.dumps(VALIDA)))

    await ProponedorOllama(URL, "qwen2.5:7b").proponer(f"Antes {marca} después", CANDIDATOS)

    usuario = json.loads(ruta.calls[0].request.content)["messages"][1]["content"]
    assert usuario.endswith("<documento>\nAntes  después\n</documento>")
